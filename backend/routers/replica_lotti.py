"""Job di replica con più VM: rotte del lotto (3.37.0, Riccardo 09/12/2026).

La creazione dei job di ogni VM resta quella di `POST /api/sync-jobs/vm-replica`,
chiamata una VM alla volta: qui c'è solo ciò che sta sopra (anteprima con i
controlli, il lotto, l'esecuzione e la modifica di tutte le VM insieme).
"""

import asyncio
import json
import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database import Node, ReplicaLotto, SyncJob, User, get_db
from routers.auth import get_current_user, log_audit, require_operator
from routers.sync_jobs import check_job_access, create_vm_replica_jobs, run_vm_group_jobs
from services import replica_lotti as rl
from services.schedule_helpers import resolve_schedule_pair
from services.scheduler import scheduler_service
from services.sync_job_schemas import VMReplicaCreate

logger = logging.getLogger(__name__)
router = APIRouter()

MAX_VM = 200


class VmDelLotto(BaseModel):
    vm_id: int
    vm_name: Optional[str] = None
    vm_type: str = "qemu"
    source_node_id: int
    dest_vm_id: Optional[int] = None
    dest_vm_name: Optional[str] = None


class LottoRichiesta(BaseModel):
    name: str = Field("", max_length=120)
    lotto_id: Optional[int] = None          # per aggiungere VM a un lotto che c'è già
    dest_node_id: int
    dest_pool: Optional[str] = None
    dest_subfolder: str = "replica"
    dest_storage: Optional[str] = None
    somma_id: int = Field(0, ge=0, le=900_000_000)
    suffisso: Optional[str] = Field("-replica", max_length=50)
    schedule: Optional[str] = None
    schedule_config: Optional[Dict[str, Any]] = None
    keep_snapshots: int = Field(0, ge=0, le=365)
    register_vm: bool = True
    vm: List[VmDelLotto]


class LottoModifica(BaseModel):
    name: Optional[str] = Field(None, max_length=120)
    schedule: Optional[str] = None
    schedule_config: Optional[Dict[str, Any]] = None
    keep_snapshots: Optional[int] = Field(None, ge=0, le=365)
    cambia_pianificazione: bool = False


def _nodo(db: Session, user: User, node_id: int, quale: str) -> Node:
    nodo = db.query(Node).filter(Node.id == node_id).first()
    if not nodo:
        raise HTTPException(status_code=400, detail=f"Nodo {quale} non trovato")
    if user.allowed_nodes is not None and node_id not in user.allowed_nodes:
        raise HTTPException(status_code=403, detail=f"Accesso negato al nodo {quale}")
    return nodo


async def _righe(dati: LottoRichiesta, db: Session, user: User) -> List[Dict[str, Any]]:
    """Le righe dell'anteprima: regola applicata, dischi letti, controlli fatti."""
    from services.proxmox_service import proxmox_service
    from services.ssh_service import ssh_service
    from services.vm_locator import mappa_cluster

    if not dati.vm:
        raise HTTPException(status_code=400, detail="Nessuna VM scelta")
    if len(dati.vm) > MAX_VM:
        raise HTTPException(status_code=400, detail=f"Troppe VM in un lotto solo (al più {MAX_VM})")
    if len({v.vm_id for v in dati.vm}) != len(dati.vm):
        raise HTTPException(status_code=400, detail="La stessa VM è scelta due volte")
    dest = _nodo(db, user, dati.dest_node_id, "destinazione")
    sorgenti = {nid: _nodo(db, user, nid, "sorgente") for nid in {v.source_node_id for v in dati.vm}}

    tetto = asyncio.Semaphore(6)

    async def dischi(v: VmDelLotto):
        s = sorgenti[v.source_node_id]
        async with tetto:
            try:
                d = await proxmox_service.get_vm_disks_with_size(
                    hostname=s.hostname, vmid=v.vm_id, vm_type=v.vm_type,
                    port=s.ssh_port, username=s.ssh_user, key_path=s.ssh_key_path,
                )
            except Exception as e:
                logger.warning("lotto: dischi della VM %s su %s non letti: %s", v.vm_id, s.name, e)
                return None
        return [x for x in (d or []) if x.get("replicable", True) and x.get("dataset")]

    letti = await asyncio.gather(*(dischi(v) for v in dati.vm))

    try:
        mappa = await mappa_cluster(ssh_service, dest)
    except Exception as e:
        logger.warning("lotto: cluster di %s non letto: %s", dest.name, e)
        mappa = None
    occupati = set(mappa.vm.keys()) if mappa is not None else None
    stesso_cluster = bool(mappa is not None and any(mappa.conosce(s.name) for s in sorgenti.values()))
    if occupati is not None:
        # anche gli id che altre repliche si sono già prenotate senza averli ancora registrati
        occupati |= {j.dest_vm_id for j in db.query(SyncJob).filter(
            SyncJob.dest_node_id == dest.id, SyncJob.dest_vm_id.isnot(None)).all()}
    gia = {j.vm_id for j in db.query(SyncJob).filter(
        SyncJob.dest_node_id == dest.id, SyncJob.vm_id.in_([v.vm_id for v in dati.vm])).all()}

    righe = []
    for v, d in zip(dati.vm, letti):
        r = rl.proponi(v.model_dump(), dati.somma_id, dati.suffisso or "")
        r["source_node_name"] = sorgenti[v.source_node_id].name
        r["dischi"] = None if d is None else [
            {"disk_name": x.get("disk_name"), "dataset": x.get("dataset"), "size": x.get("size"),
             "size_bytes": x.get("size_bytes") or 0, "storage": x.get("storage")} for x in d]
        r["spazio"] = sum(x["size_bytes"] for x in (r["dischi"] or []))
        righe.append(r)
    return rl.controlla(righe, occupati, gia, stesso_cluster)


@router.post("/anteprima")
async def anteprima(dati: LottoRichiesta, user: User = Depends(require_operator), db: Session = Depends(get_db)):
    """Cosa nascerebbe: una riga per VM con id e nome proposti, dischi, problemi e avvisi. Non scrive."""
    righe = await _righe(dati, db, user)
    return {
        "righe": righe,
        "bloccate": sum(1 for r in righe if r["problemi"]),
        "spazio": sum(r["spazio"] for r in righe),
    }


@router.post("")
async def crea(dati: LottoRichiesta, request: Request, user: User = Depends(require_operator), db: Session = Depends(get_db)):
    """Crea il lotto e i job di ogni VM. Rifiuta tutto se una riga ha un problema."""
    lotto = None
    if dati.lotto_id:
        # aggiunta a un lotto che c'è: destinazione, copie e pianificazione sono le sue
        lotto = db.query(ReplicaLotto).filter(ReplicaLotto.id == dati.lotto_id).first()
        if not lotto:
            raise HTTPException(status_code=404, detail="Lotto non trovato")
        if lotto.dest_node_id != dati.dest_node_id:
            raise HTTPException(status_code=400, detail="Il lotto ha un'altra destinazione")
        dati = dati.model_copy(update={
            "dest_pool": lotto.dest_pool, "dest_subfolder": lotto.dest_subfolder or "",
            "dest_storage": lotto.dest_storage, "keep_snapshots": lotto.keep_snapshots or 0,
            "register_vm": bool(lotto.register_vm), "schedule": lotto.schedule,
            "schedule_config": json.loads(lotto.schedule_config) if lotto.schedule_config else None,
        })
    righe = await _righe(dati, db, user)
    bloccate = [r for r in righe if r["problemi"]]
    if bloccate:
        raise HTTPException(status_code=409, detail={
            "messaggio": "Alcune VM hanno un problema: correggere o toglierle dal lotto",
            "righe": [{"vm_id": r["vm_id"], "problemi": r["problemi"]} for r in bloccate],
        })
    try:
        cron, cfg = resolve_schedule_pair(dati.schedule, dati.schedule_config)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"schedule_config non valido: {e}")

    if lotto is None:
        if not dati.name.strip():
            raise HTTPException(status_code=400, detail="Il lotto deve avere un nome")
        lotto = ReplicaLotto(
            name=dati.name.strip(), dest_node_id=dati.dest_node_id, dest_pool=dati.dest_pool,
            dest_subfolder=dati.dest_subfolder, dest_storage=dati.dest_storage,
            somma_id=dati.somma_id, suffisso=dati.suffisso, schedule=cron,
            schedule_config=json.dumps(cfg) if cfg is not None else None,
            keep_snapshots=dati.keep_snapshots, register_vm=dati.register_vm, created_by=user.id,
        )
        db.add(lotto)
        db.commit()
        db.refresh(lotto)
    lotto_id = lotto.id

    esiti = []
    for r in righe:
        try:
            fatto = await create_vm_replica_jobs(
                VMReplicaCreate(
                    vm_id=r["vm_id"], vm_type=r.get("vm_type") or "qemu", vm_name=r.get("vm_name"),
                    source_node_id=r["source_node_id"], dest_node_id=dati.dest_node_id,
                    dest_pool=dati.dest_pool, dest_subfolder=dati.dest_subfolder, dest_storage=dati.dest_storage,
                    dest_vm_id=r["dest_vm_id"], dest_vm_name=r["dest_vm_name"],
                    schedule=dati.schedule, schedule_config=dati.schedule_config,
                    keep_snapshots=dati.keep_snapshots, register_vm=dati.register_vm,
                    disks=[{**d, "replicable": True} for d in r["dischi"]],
                ),
                request, user, db,
            )
            db.query(SyncJob).filter(SyncJob.vm_group_id == fatto["vm_group_id"]).update(
                {SyncJob.lotto_id: lotto_id}, synchronize_session=False)
            db.commit()
            esiti.append({"vm_id": r["vm_id"], "creata": True, "vm_group_id": fatto["vm_group_id"]})
        except HTTPException as e:
            db.rollback()
            esiti.append({"vm_id": r["vm_id"], "creata": False, "motivo": str(e.detail)})
        except Exception as e:
            db.rollback()
            logger.error("lotto %s: VM %s non creata: %s", lotto_id, r["vm_id"], e)
            esiti.append({"vm_id": r["vm_id"], "creata": False, "motivo": "errore interno, vedere il registro"})
    create = sum(1 for e in esiti if e["creata"])
    log_audit(
        db, user.id, "replica_lotto_created", "sync_job",
        details=f"Lotto {lotto_id}: {create} VM su {len(esiti)}",
        ip_address=request.client.host if request.client else None,
    )
    return {"lotto_id": lotto_id, "create": create, "non_create": len(esiti) - create, "vm": esiti}


def _vista(lotto: ReplicaLotto, jobs: List[SyncJob], nodi: Dict[int, str]) -> Dict[str, Any]:
    return {
        "id": lotto.id, "name": lotto.name,
        "dest_node_id": lotto.dest_node_id, "dest_node_name": nodi.get(lotto.dest_node_id),
        "dest_pool": lotto.dest_pool, "dest_subfolder": lotto.dest_subfolder, "dest_storage": lotto.dest_storage,
        "somma_id": lotto.somma_id, "suffisso": lotto.suffisso,
        "schedule": lotto.schedule,
        "schedule_config": json.loads(lotto.schedule_config) if lotto.schedule_config else None,
        "keep_snapshots": lotto.keep_snapshots, "register_vm": lotto.register_vm,
        **rl.stato_lotto(jobs),
    }


@router.get("")
async def elenco(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    nodi = {n.id: n.name for n in db.query(Node).all()}
    per_lotto: Dict[int, List[SyncJob]] = {}
    for j in db.query(SyncJob).filter(SyncJob.lotto_id.isnot(None)).all():
        if check_job_access(user, j, db):
            per_lotto.setdefault(j.lotto_id, []).append(j)
    esito = []
    for lotto in db.query(ReplicaLotto).order_by(ReplicaLotto.id).all():
        if user.role != "admin" and user.allowed_nodes is not None and lotto.dest_node_id not in user.allowed_nodes:
            continue
        esito.append(_vista(lotto, per_lotto.get(lotto.id, []), nodi))
    return esito


def _lotto(db: Session, user: User, lotto_id: int) -> ReplicaLotto:
    lotto = db.query(ReplicaLotto).filter(ReplicaLotto.id == lotto_id).first()
    if not lotto:
        raise HTTPException(status_code=404, detail="Lotto non trovato")
    if user.role != "admin" and user.allowed_nodes is not None:
        if lotto.dest_node_id not in user.allowed_nodes:
            raise HTTPException(status_code=403, detail="Accesso negato al nodo destinazione")
        # Anche tutti i nodi sorgente delle VM del lotto (11/12/2026): prima
        # bastava la destinazione per cambiare pianificazione e copie.
        sorgenti = {j.source_node_id for j in db.query(SyncJob).filter(SyncJob.lotto_id == lotto.id).all()}
        if not sorgenti <= set(user.allowed_nodes):
            raise HTTPException(status_code=403, detail="Accesso negato al nodo sorgente")
    return lotto


@router.post("/{lotto_id}/run")
async def esegui(lotto_id: int, request: Request, background_tasks: BackgroundTasks,
                 user: User = Depends(require_operator), db: Session = Depends(get_db)):
    """Avvia tutte le VM del lotto: ognuna per conto suo, al più DAPX_MAX_REPLICHE insieme."""
    _lotto(db, user, lotto_id)
    gruppi = sorted({j.vm_group_id for j in db.query(SyncJob).filter(
        SyncJob.lotto_id == lotto_id, SyncJob.is_active == True).all() if j.vm_group_id})  # noqa: E712
    avviate, saltate = 0, []
    for g in gruppi:
        try:
            await run_vm_group_jobs(g, request, background_tasks, False, user, db)
            avviate += 1
        except HTTPException as e:
            saltate.append({"vm_group_id": g, "motivo": str(e.detail)})
    return {"avviate": avviate, "saltate": saltate}


@router.put("/{lotto_id}")
async def modifica(lotto_id: int, dati: LottoModifica, request: Request,
                   user: User = Depends(require_operator), db: Session = Depends(get_db)):
    """Nome, pianificazione e copie del lotto, portate su tutte le sue VM."""
    lotto = _lotto(db, user, lotto_id)
    jobs = db.query(SyncJob).filter(SyncJob.lotto_id == lotto_id).all()
    if dati.name is not None and dati.name.strip():
        lotto.name = dati.name.strip()
    if dati.keep_snapshots is not None:
        lotto.keep_snapshots = dati.keep_snapshots
        for j in jobs:
            j.keep_snapshots = dati.keep_snapshots
    if dati.cambia_pianificazione:
        try:
            cron, cfg = resolve_schedule_pair(dati.schedule, dati.schedule_config)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"schedule_config non valido: {e}")
        lotto.schedule = cron
        lotto.schedule_config = json.dumps(cfg) if cfg is not None else None
        for j in jobs:
            j.schedule = cron
            j.schedule_config = cfg
        db.commit()
        for g in {j.vm_group_id for j in jobs if j.vm_group_id}:
            if cron:
                scheduler_service.update_vm_group_schedule(g, cron)
            else:
                scheduler_service.remove_vm_group_schedule(g)
    db.commit()
    log_audit(db, user.id, "replica_lotto_updated", "sync_job", details=f"Lotto {lotto_id}",
              ip_address=request.client.host if request.client else None)
    return {"success": True}


@router.delete("/{lotto_id}/vm/{vm_group_id}")
async def stacca_vm(lotto_id: int, vm_group_id: str, request: Request,
                    user: User = Depends(require_operator), db: Session = Depends(get_db)):
    """Toglie una VM dal lotto: i suoi job restano, per conto loro."""
    _lotto(db, user, lotto_id)
    n = db.query(SyncJob).filter(SyncJob.lotto_id == lotto_id, SyncJob.vm_group_id == vm_group_id).update(
        {SyncJob.lotto_id: None}, synchronize_session=False)
    if not n:
        raise HTTPException(status_code=404, detail="VM non trovata nel lotto")
    db.commit()
    log_audit(db, user.id, "replica_lotto_updated", "sync_job",
              details=f"Lotto {lotto_id}: tolta la VM del gruppo {vm_group_id}, {n} job lasciati",
              ip_address=request.client.host if request.client else None)
    return {"job_lasciati": n}


@router.delete("/{lotto_id}")
async def togli(lotto_id: int, request: Request, user: User = Depends(require_operator), db: Session = Depends(get_db)):
    """Scioglie il lotto. I job delle VM restano, ognuno per conto suo: non si cancella nessuna replica."""
    lotto = _lotto(db, user, lotto_id)
    n = db.query(SyncJob).filter(SyncJob.lotto_id == lotto_id).update({SyncJob.lotto_id: None}, synchronize_session=False)
    db.delete(lotto)
    db.commit()
    log_audit(db, user.id, "replica_lotto_deleted", "sync_job", details=f"Lotto {lotto_id}, {n} job lasciati",
              ip_address=request.client.host if request.client else None)
    return {"success": True, "job_lasciati": n}
