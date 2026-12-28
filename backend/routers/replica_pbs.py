"""Rotte della replica via PBS, senza ZFS (3.53.0, Riccardo 13/12/2026).

Il wizard crea un job per ogni VM scelta (stesso `gruppo`); ogni giro passa da
`services.replica_pbs.esecuzione.esegui_giro`.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from database import JobLog, Node, ReplicaPBSJob, User, get_db
from routers.auth import get_current_user, log_audit, require_operator
from services.argomenti_sicuri import id_storage
from services.replica_pbs import esecuzione as rp
from services.schedule_helpers import resolve_schedule_pair, schedule_config_coerente
from services.scheduler import scheduler_service

logger = logging.getLogger(__name__)
router = APIRouter()


class ReteMappa(BaseModel):
    bridge: Optional[str] = None
    vlan: Optional[int] = None


class VMScelta(BaseModel):
    vm_id: int = Field(..., ge=100, le=999999999)
    # Nodo dove sta la VM quando l'origine è un cluster (3.60.0); senza, vale quello comune.
    source_node_id: Optional[int] = None
    vm_name: Optional[str] = None
    dest_vm_id: int = Field(..., ge=100, le=999999999)
    dest_vm_name: Optional[str] = None
    dischi_storage: Dict[str, str] = Field(default_factory=dict)
    reti: Dict[str, ReteMappa] = Field(default_factory=dict)


class Comune(BaseModel):
    source_node_id: int
    pbs_node_id: int
    pbs_datastore: Optional[str] = None
    pbs_lettura_node_id: Optional[int] = None
    pbs_lettura_datastore: Optional[str] = None
    pbs_lettura_remote: Optional[str] = None
    pbs_lettura_remote_store: Optional[str] = None
    dest_node_id: int
    dest_storage: str
    rete_staccata: bool = True
    togli_cicustom: bool = True
    togli_hookscript: bool = True
    backup_mode: str = "snapshot"
    schedule: Optional[str] = None
    schedule_config: Optional[Dict[str, Any]] = None
    notify_mode: str = "daily"
    is_active: bool = True
    tieni: int = Field(rp.TIENI, ge=1, le=60)

    @field_validator("dest_storage", "pbs_datastore", "pbs_lettura_datastore", "pbs_lettura_remote_store")
    @classmethod
    def _storage(cls, v):
        return id_storage(v) if v else v

    @field_validator("backup_mode")
    @classmethod
    def _modo(cls, v):
        if v not in ("snapshot", "suspend", "stop"):
            raise ValueError("modo di backup non valido")
        return v


class CreaReplica(Comune):
    nome: str = Field(..., min_length=1, max_length=120)
    vms: List[VMScelta] = Field(..., min_length=1, max_length=50)


class ModificaReplica(BaseModel):
    name: Optional[str] = None
    dest_vm_name: Optional[str] = None
    dest_storage: Optional[str] = None
    dischi_storage: Optional[Dict[str, str]] = None
    reti: Optional[Dict[str, ReteMappa]] = None
    rete_staccata: Optional[bool] = None
    togli_cicustom: Optional[bool] = None
    togli_hookscript: Optional[bool] = None
    backup_mode: Optional[str] = None
    schedule: Optional[str] = None
    schedule_config: Optional[Dict[str, Any]] = None
    notify_mode: Optional[str] = None
    is_active: Optional[bool] = None
    tieni: Optional[int] = Field(None, ge=1, le=60)


class CampiGruppo(BaseModel):
    """Solo ciò che ha senso uguale per tutti. Origine, destinazione, storage, id e reti restano
    del singolo job: un campo sconosciuto qui è un errore, non si ignora."""
    model_config = {"extra": "forbid"}

    gruppo: Optional[str] = Field(None, min_length=1, max_length=120)
    schedule: Optional[str] = None
    schedule_config: Optional[Dict[str, Any]] = None
    notify_mode: Optional[Literal["daily", "always", "failure", "never"]] = None
    backup_mode: Optional[Literal["snapshot", "suspend", "stop"]] = None
    is_active: Optional[bool] = None
    tieni: Optional[int] = Field(None, ge=1, le=60)


class ModificaGruppo(BaseModel):
    ids: List[int] = Field(..., min_length=1, max_length=200)
    campi: CampiGruppo


def _nodo(db: Session, node_id: Optional[int], cosa: str, pbs: bool = False) -> Node:
    n = db.get(Node, node_id) if node_id else None
    if not n:
        raise HTTPException(400, f"{cosa}: nodo non trovato")
    if pbs and (n.node_type or "").lower() != "pbs":
        raise HTTPException(400, f"{cosa}: il nodo {n.name} non è un PBS")
    return n


def _vista(j: ReplicaPBSJob, nomi: Dict[int, str]) -> Dict[str, Any]:
    return {
        "id": j.id, "name": j.name, "gruppo": j.gruppo,
        "source_node_id": j.source_node_id, "source_node": nomi.get(j.source_node_id),
        "vm_id": j.vm_id, "vm_name": j.vm_name,
        "pbs_node_id": j.pbs_node_id, "pbs_node": nomi.get(j.pbs_node_id), "pbs_datastore": j.pbs_datastore,
        "pbs_lettura_node_id": j.pbs_lettura_node_id, "pbs_lettura_node": nomi.get(j.pbs_lettura_node_id),
        "pbs_lettura_datastore": j.pbs_lettura_datastore, "pbs_lettura_remote": j.pbs_lettura_remote,
        "pbs_lettura_remote_store": j.pbs_lettura_remote_store,
        "dest_node_id": j.dest_node_id, "dest_node": nomi.get(j.dest_node_id),
        "dest_vm_id": j.dest_vm_id, "dest_vm_name": j.dest_vm_name, "dest_storage": j.dest_storage,
        "dischi_storage": j.dischi_storage or {}, "reti": j.reti or {},
        "rete_staccata": j.rete_staccata, "togli_cicustom": j.togli_cicustom, "togli_hookscript": j.togli_hookscript,
        "backup_mode": j.backup_mode, "schedule": j.schedule, "schedule_config": schedule_config_coerente(j.schedule, j.schedule_config),
        "notify_mode": j.notify_mode, "is_active": j.is_active, "tieni": j.tieni or rp.TIENI,
        "current_status": j.current_status, "fase": j.fase,
        "primo_giro_fatto": j.primo_giro_fatto, "replica_coerente": j.replica_coerente,
        "ultimo_snapshot": j.ultimo_snapshot,
        "ultimo_backup_at": j.ultimo_backup_at.isoformat() if j.ultimo_backup_at else None,
        "last_run": j.last_run.isoformat() if j.last_run else None,
        "last_status": j.last_status, "last_error": j.last_error, "last_duration": j.last_duration,
        "last_blocchi": j.last_blocchi, "last_byte": j.last_byte,
        "run_count": j.run_count, "error_count": j.error_count, "consecutive_failures": j.consecutive_failures,
    }


def _nomi(db: Session) -> Dict[int, str]:
    return {n.id: n.name for n in db.query(Node.id, Node.name).all()}


def _job(db: Session, job_id: int) -> ReplicaPBSJob:
    j = db.get(ReplicaPBSJob, job_id)
    if not j:
        raise HTTPException(404, "Replica non trovata")
    return j


@router.get("")
async def elenco(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    nomi = _nomi(db)
    return [_vista(j, nomi) for j in db.query(ReplicaPBSJob).order_by(ReplicaPBSJob.gruppo, ReplicaPBSJob.vm_id).all()]


@router.post("")
async def crea(body: CreaReplica, request: Request, user: User = Depends(require_operator),
               db: Session = Depends(get_db)):
    _nodo(db, body.source_node_id, "nodo sorgente")
    for v in body.vms:
        if v.source_node_id:
            _nodo(db, v.source_node_id, f"nodo sorgente della VM {v.vm_id}")
    _nodo(db, body.dest_node_id, "nodo di destinazione")
    _nodo(db, body.pbs_node_id, "PBS", pbs=True)
    if body.pbs_lettura_node_id:
        _nodo(db, body.pbs_lettura_node_id, "PBS di destinazione", pbs=True)
        if not body.pbs_lettura_remote:
            raise HTTPException(400, "per leggere dal PBS di destinazione serve il remote configurato là")
    id_dest = [v.dest_vm_id for v in body.vms]
    if len(set(id_dest)) != len(id_dest):
        raise HTTPException(400, "due VM con lo stesso id di destinazione")
    usati = {r.dest_vm_id for r in db.query(ReplicaPBSJob).filter(
        ReplicaPBSJob.dest_node_id == body.dest_node_id).all()}
    doppi = sorted(set(id_dest) & usati)
    if doppi:
        raise HTTPException(400, f"id di destinazione già usati da un'altra replica: {doppi}")
    cron, cfg = resolve_schedule_pair(body.schedule, body.schedule_config)
    creati = []
    for v in body.vms:
        for st in v.dischi_storage.values():
            id_storage(st)
        j = ReplicaPBSJob(
            name=f"{body.nome} · {v.vm_name or v.vm_id}" if len(body.vms) > 1 else body.nome,
            gruppo=body.nome, source_node_id=v.source_node_id or body.source_node_id, vm_id=v.vm_id, vm_name=v.vm_name,
            pbs_node_id=body.pbs_node_id, pbs_datastore=body.pbs_datastore,
            pbs_lettura_node_id=body.pbs_lettura_node_id, pbs_lettura_datastore=body.pbs_lettura_datastore,
            pbs_lettura_remote=body.pbs_lettura_remote, pbs_lettura_remote_store=body.pbs_lettura_remote_store,
            dest_node_id=body.dest_node_id, dest_vm_id=v.dest_vm_id, dest_vm_name=v.dest_vm_name,
            dest_storage=body.dest_storage, dischi_storage=v.dischi_storage,
            reti={k: m.model_dump() for k, m in v.reti.items()},
            rete_staccata=body.rete_staccata, togli_cicustom=body.togli_cicustom,
            togli_hookscript=body.togli_hookscript, backup_mode=body.backup_mode,
            schedule=cron, schedule_config=cfg, notify_mode=body.notify_mode, is_active=body.is_active,
            tieni=body.tieni,
            created_by=user.id,
        )
        db.add(j)
        db.flush()
        creati.append(j)
    db.commit()
    for j in creati:
        scheduler_service.update_replica_pbs_schedule(j.id, j.schedule)
    log_audit(db, user.id, "replica_pbs_crea", "replica_pbs", None,
              json.dumps({"nome": body.nome, "vm": [v.vm_id for v in body.vms]}),
              request.client.host if request.client else None)
    nomi = _nomi(db)
    return [_vista(j, nomi) for j in creati]


@router.get("/vm-cluster")
async def vm_del_cluster(node_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Le VM di tutto il cluster di un nodo, per scegliere l'origine per cluster (Riccardo, 14/12:
    «dovrebbe essere possibile selezionare anche il cluster, non solo l'host»). Una lettura sola
    di /cluster/resources dal nodo indicato; ogni VM porta l'id del nodo registrato dove sta, o
    None se quel nodo non è registrato in DA-PXREPL (non si può replicare da lì)."""
    from services.proxmox_service import proxmox_service
    n = _nodo(db, node_id, "nodo sorgente")
    ok, risorse = await proxmox_service.get_cluster_resources_esito(
        hostname=n.hostname, port=n.ssh_port, username=n.ssh_user, key_path=n.ssh_key_path)
    if not ok:
        raise HTTPException(502, f"il nodo {n.name} non ha risposto")
    per_nome = {x.name: x.id for x in db.query(Node).all() if (x.node_type or "").lower() != "pbs"}
    vm = [{"vmid": int(r["vmid"]), "name": r.get("name") or "", "status": r.get("status") or "",
           "node": r.get("node") or "", "node_id": per_nome.get(r.get("node") or "")}
          for r in risorse if r.get("type") == "qemu" and r.get("vmid") is not None]
    return sorted(vm, key=lambda x: x["vmid"])


@router.get("/remoti")
async def remoti(pbs_node_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """I remote configurati su un PBS (per leggere dal PBS di destinazione)."""
    pbs = _nodo(db, pbs_node_id, "PBS", pbs=True)
    r = await rp._ssh(pbs, "proxmox-backup-manager remote list --output-format json 2>&1", 60)
    if not r.success:
        raise HTTPException(502, f"remote di {pbs.name} non letti: {(r.stdout or r.stderr)[:200]}")
    try:
        dati = json.loads(r.stdout or "[]")
    except ValueError:
        raise HTTPException(502, "risposta del PBS non leggibile")
    return [{"name": x.get("name"), "host": x.get("host")} for x in dati]


@router.get("/{job_id}")
async def dettaglio(job_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _vista(_job(db, job_id), _nomi(db))


@router.put("/gruppo")
async def modifica_gruppo(body: ModificaGruppo, request: Request,
                          user: User = Depends(require_operator), db: Session = Depends(get_db)):
    """Cambia insieme i job di un gruppo (Riccardo, 14/12). Tocca solo i campi mandati; o tutti i job
    o nessuno. Vale anche con un giro in corso: sono campi che contano dal giro dopo."""
    ids = sorted(set(body.ids))
    jobs = db.query(ReplicaPBSJob).filter(ReplicaPBSJob.id.in_(ids)).order_by(ReplicaPBSJob.id).all()
    if len(jobs) != len(ids):
        raise HTTPException(status_code=409, detail="Il gruppo è cambiato nel frattempo: ricarica l'elenco e riprova")
    gruppi = {j.gruppo for j in jobs}
    if len(gruppi) != 1 or None in gruppi:
        raise HTTPException(status_code=400, detail="Le repliche scelte non sono dello stesso gruppo")
    vecchio = gruppi.pop()
    dati = body.campi.model_dump(exclude_unset=True)
    for k in ("gruppo", "notify_mode", "backup_mode", "is_active", "tieni"):
        if k in dati and dati[k] is None:
            del dati[k]
    orario = "schedule" in dati or "schedule_config" in dati
    if orario:
        dati["schedule"], dati["schedule_config"] = resolve_schedule_pair(dati.get("schedule"), dati.get("schedule_config"))
    if "gruppo" in dati:
        nuovo = dati["gruppo"].strip()
        if not nuovo:
            raise HTTPException(status_code=400, detail="Il nome del gruppo non può essere vuoto")
        if nuovo != vecchio and db.query(ReplicaPBSJob.id).filter(ReplicaPBSJob.gruppo == nuovo).first():
            raise HTTPException(status_code=400, detail="C'è già un gruppo con questo nome")
        dati["gruppo"] = nuovo
        for j in jobs:  # il nome del job comincia col nome del gruppo: si aggiorna solo quel pezzo
            if j.name == vecchio:
                j.name = nuovo
            elif j.name.startswith(f"{vecchio} · "):
                j.name = f"{nuovo}{j.name[len(vecchio):]}"[:200]
    if not dati:
        raise HTTPException(status_code=400, detail="Nessun campo da cambiare")
    for j in jobs:
        for k, v in dati.items():
            setattr(j, k, v)
    db.commit()
    if orario or "is_active" in dati:
        for j in jobs:
            scheduler_service.update_replica_pbs_schedule(j.id, j.schedule if j.is_active else None, j.last_run)
    log_audit(db, user.id, "replica_pbs_modifica_gruppo", "replica_pbs", None,
              json.dumps({"gruppo": vecchio, "job": ids, "campi": sorted(dati)}),
              request.client.host if request.client else None)
    nomi = _nomi(db)
    return [_vista(j, nomi) for j in jobs]


@router.put("/{job_id}")
async def modifica(job_id: int, body: ModificaReplica, request: Request,
                   user: User = Depends(require_operator), db: Session = Depends(get_db)):
    j = _job(db, job_id)
    if j.current_status == "running":
        raise HTTPException(409, "giro in corso: riprova quando finisce")
    dati = body.model_dump(exclude_unset=True)
    if "dest_storage" in dati and dati["dest_storage"]:
        dati["dest_storage"] = id_storage(dati["dest_storage"])
    for st in (dati.get("dischi_storage") or {}).values():
        id_storage(st)
    if "backup_mode" in dati and dati["backup_mode"] not in ("snapshot", "suspend", "stop"):
        raise HTTPException(400, "modo di backup non valido")
    if "schedule" in dati or "schedule_config" in dati:
        dati["schedule"], dati["schedule_config"] = resolve_schedule_pair(dati.get("schedule"), dati.get("schedule_config"))
    for k, v in dati.items():
        setattr(j, k, v)
    db.commit()
    scheduler_service.update_replica_pbs_schedule(j.id, j.schedule if j.is_active else None, j.last_run)
    log_audit(db, user.id, "replica_pbs_modifica", "replica_pbs", j.id, json.dumps(list(dati)),
              request.client.host if request.client else None)
    return _vista(j, _nomi(db))


@router.delete("/{job_id}")
async def elimina(job_id: int, request: Request, user: User = Depends(require_operator),
                  db: Session = Depends(get_db)):
    """Toglie il job. La VM di replica resta sulla destinazione: la si toglie da Proxmox se serve."""
    j = _job(db, job_id)
    if j.current_status == "running":
        raise HTTPException(409, "giro in corso: riprova quando finisce")
    db.delete(j)
    db.commit()
    scheduler_service.remove_replica_pbs_schedule(job_id)
    log_audit(db, user.id, "replica_pbs_elimina", "replica_pbs", job_id, None,
              request.client.host if request.client else None)
    return {"ok": True}


@router.post("/{job_id}/run")
async def avvia(job_id: int, user: User = Depends(require_operator), db: Session = Depends(get_db)):
    j = _job(db, job_id)
    if j.current_status == "running":
        raise HTTPException(409, "giro già in corso")
    asyncio.create_task(rp.esegui_giro(j.id, triggered_by=user.id, manuale=True))
    return {"ok": True, "message": "Giro avviato"}


@router.post("/{job_id}/prova")
async def prova(job_id: int, user: User = Depends(require_operator), db: Session = Depends(get_db)):
    return {"controlli": await rp.prova(_job(db, job_id), db)}


@router.post("/{job_id}/rifai")
async def rifai(job_id: int, request: Request, user: User = Depends(require_operator),
                db: Session = Depends(get_db)):
    """Il prossimo giro rifà il primo: toglie la replica di questo job e ripristina tutto da capo."""
    j = _job(db, job_id)
    if j.current_status == "running":
        raise HTTPException(409, "giro in corso: riprova quando finisce")
    j.primo_giro_fatto = False
    db.commit()
    log_audit(db, user.id, "replica_pbs_rifai", "replica_pbs", j.id, None,
              request.client.host if request.client else None)
    return _vista(j, _nomi(db))


@router.get("/{job_id}/log")
async def registro(job_id: int, limite: int = 50, user: User = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    righe = (db.query(JobLog).filter(JobLog.job_type == "replica_pbs", JobLog.job_id == job_id)
             .order_by(JobLog.started_at.desc()).limit(min(max(limite, 1), 500)).all())
    return [{"id": r.id, "status": r.status, "message": r.message, "error": r.error, "duration": r.duration,
             "transferred": r.transferred, "snapshot": r.backup_id, "trigger_source": r.trigger_source,
             "started_at": r.started_at.isoformat() if r.started_at else None,
             "completed_at": r.completed_at.isoformat() if r.completed_at else None} for r in righe]
