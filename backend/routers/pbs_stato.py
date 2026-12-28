"""Stato dei PBS letto dalla cache: datastore, job pianificati, task e storico (3.30.0).

Sola lettura sul PBS. La raccolta nasce spenta: la accende un amministratore.
"""
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import or_
from sqlalchemy.orm import Session

from database import (get_db, Node, User, PBSTask, PBSDatastoreStato, PBSDatastoreStorico,
                      PBSJobPianificato)
from routers.auth import get_current_user, require_admin, require_role, log_audit
from routers.deps import check_node_access
from services import pbs_raccolta

router = APIRouter()


def _iso(d: Optional[datetime]) -> Optional[str]:
    return d.isoformat() + "Z" if d else None


def _nodi(db: Session, user: User) -> Dict[int, Node]:
    nodi = db.query(Node).filter(Node.node_type == "pbs", Node.is_active == True).all()  # noqa: E712
    return {n.id: n for n in nodi if check_node_access(user, n)}


def _task(t: PBSTask, nodi: Dict[int, Node], con_log: bool = False,
          nomi: Optional[Dict[int, str]] = None) -> Dict[str, Any]:
    vmid = pbs_raccolta.vm_del_task(t.worker_id)
    d = {
        "vm_id": vmid, "vm_name": (nomi or {}).get(vmid) if vmid is not None else None,
        "id": t.id, "node_id": t.node_id, "node_name": nodi[t.node_id].name, "upid": t.upid,
        "worker_type": t.worker_type, "worker_id": t.worker_id, "datastore": t.datastore,
        "user": t.utente, "started_at": _iso(t.started_at), "ended_at": _iso(t.ended_at),
        "duration_s": int((t.ended_at - t.started_at).total_seconds()) if t.ended_at else None,
        "status": t.status, "esito": t.esito, "has_log": bool(t.log_coda),
    }
    if con_log:
        d["log"] = t.log_coda
    return d


@router.get("/stato")
async def stato(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Datastore, job pianificati e riepilogo dei task delle ultime 24 ore, per nodo PBS."""
    nodi = _nodi(db, user)
    ids = list(nodi) or [-1]
    da = datetime.utcnow() - timedelta(hours=24)
    datastore = [{
        "node_id": r.node_id, "node_name": nodi[r.node_id].name, "datastore": r.datastore,
        "total": r.total, "used": r.used, "avail": r.avail,
        "used_percent": round(r.used * 100 / r.total, 1) if r.total and r.used is not None else None,
        "dedup": float(r.dedup) if r.dedup else None,
        "disk_bytes": r.disk_bytes, "index_data_bytes": r.index_data_bytes, "pending_bytes": r.pending_bytes,
        "groups": r.gruppi, "snapshots": r.snapshot, "estimated_full": _iso(r.stima_pieno),
        "gc": {"schedule": r.gc_schedule, "last_end": _iso(r.gc_ultima_fine), "last_state": r.gc_ultimo_stato,
               "duration_s": r.gc_durata_s, "next_run": _iso(r.gc_prossima)},
        "updated_at": _iso(r.aggiornato),
    } for r in db.query(PBSDatastoreStato).filter(PBSDatastoreStato.node_id.in_(ids))
        .order_by(PBSDatastoreStato.node_id, PBSDatastoreStato.datastore).all()]
    jobs = [{
        "node_id": j.node_id, "node_name": nodi[j.node_id].name, "type": j.tipo, "job_id": j.job_id,
        "datastore": j.datastore, "schedule": j.schedule, "config": j.config,
    } for j in db.query(PBSJobPianificato).filter(PBSJobPianificato.node_id.in_(ids))
        .order_by(PBSJobPianificato.node_id, PBSJobPianificato.tipo).all()]
    riepilogo: Dict[str, Dict[str, int]] = {}
    per_nodo: Dict[int, Dict[str, Dict[str, int]]] = {}   # la panoramica mostra un riquadro per PBS
    for nodo_id, tipo, esito in db.query(PBSTask.node_id, PBSTask.worker_type, PBSTask.esito).filter(
            PBSTask.node_id.in_(ids), PBSTask.started_at >= da).all():
        for dove in (riepilogo, per_nodo.setdefault(nodo_id, {})):
            riga = dove.setdefault(tipo, {"success": 0, "warning": 0, "failed": 0, "running": 0})
            riga[esito] = riga.get(esito, 0) + 1
    giro = pbs_raccolta.ultimo_giro()
    giro["nodi"] = {k: v for k, v in giro.get("nodi", {}).items() if k in {n.name for n in nodi.values()}}
    letture = {i: pbs_raccolta.lettura_task(db, i) for i in nodi}
    return {
        "enabled": pbs_raccolta.accesa(db),
        "nodes": [{"id": n.id, "name": n.name, "is_online": bool(n.is_online),
                   "tasks_error": letture[n.id].get("errore"),
                   "tasks_read_at": letture[n.id]["ok"] + "Z" if letture[n.id].get("ok") else None}
                  for n in nodi.values()],
        "last_run": giro, "datastores": datastore, "jobs": jobs, "tasks_24h": riepilogo, "tasks_24h_by_node": per_nodo,
    }


@router.get("/tasks")
async def tasks(
    node_id: Optional[int] = None,
    worker_type: Optional[str] = Query(None, max_length=50),
    worker_types: Optional[str] = Query(None, max_length=300),  # più tipi, separati da virgola
    esito: Optional[str] = Query(None, pattern="^(running|success|warning|failed)$"),
    datastore: Optional[str] = Query(None, max_length=100),
    vm_id: Optional[int] = Query(None, ge=1, le=999_999_999),
    giorni: int = Query(7, ge=1, le=pbs_raccolta.TASK_GIORNI),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    nodi = _nodi(db, user)
    ids = [node_id] if node_id in nodi else ([] if node_id is not None else list(nodi))
    q = db.query(PBSTask).filter(PBSTask.node_id.in_(ids or [-1]),
                                 PBSTask.started_at >= datetime.utcnow() - timedelta(days=giorni))
    if worker_type:
        q = q.filter(PBSTask.worker_type == worker_type)
    if worker_types:
        q = q.filter(PBSTask.worker_type.in_([x for x in worker_types.split(",") if x][:20]))
    if esito:
        q = q.filter(PBSTask.esito == esito)
    if datastore:
        q = q.filter(PBSTask.datastore == datastore)
    if vm_id is not None:
        q = q.filter(or_(*[PBSTask.worker_id.like(m) for tipo in ("vm", "ct")
                           for m in (f"%{tipo}/{vm_id}", f"%{tipo}/{vm_id}/%")]))
    totale = q.count()
    righe = q.order_by(PBSTask.started_at.desc(), PBSTask.id.desc()).offset(offset).limit(limit).all()
    nomi = pbs_raccolta.nomi_vm(db)
    return {"total": totale, "items": [_task(t, nodi, nomi=nomi) for t in righe]}


@router.get("/tasks/{task_id}")
async def task(task_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    nodi = _nodi(db, user)
    t = db.query(PBSTask).filter(PBSTask.id == task_id).first()
    if not t or t.node_id not in nodi:
        raise HTTPException(status_code=404, detail="Task non trovato")
    return _task(t, nodi, con_log=True, nomi=pbs_raccolta.nomi_vm(db))


@router.get("/storico")
async def storico(
    node_id: int, datastore: str = Query(..., max_length=100),
    giorni: int = Query(90, ge=1, le=pbs_raccolta.STORICO_GIORNI),
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    if node_id not in _nodi(db, user):
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    da = (datetime.utcnow() - timedelta(days=giorni)).strftime("%Y-%m-%d")
    righe = db.query(PBSDatastoreStorico).filter(
        PBSDatastoreStorico.node_id == node_id, PBSDatastoreStorico.datastore == datastore,
        PBSDatastoreStorico.giorno >= da).order_by(PBSDatastoreStorico.giorno).all()
    return [{"day": r.giorno, "total": r.total, "used": r.used, "avail": r.avail,
             "dedup": float(r.dedup) if r.dedup else None, "snapshots": r.snapshot} for r in righe]


@router.get("/vm-stato")
async def vm_stato(node_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Per ogni VM: ultimo backup e ultimo verify visti sul PBS negli ultimi 14 giorni."""
    if node_id not in _nodi(db, user):
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    fuori: Dict[int, Dict[str, Any]] = {}
    righe = db.query(PBSTask).filter(
        PBSTask.node_id == node_id, PBSTask.worker_type.in_(["backup", "verify"]),
        PBSTask.started_at >= datetime.utcnow() - timedelta(days=14)).order_by(PBSTask.started_at.desc()).all()
    for t in righe:
        vmid = pbs_raccolta.vm_del_task(t.worker_id)
        if vmid is None:
            continue
        voce = fuori.setdefault(vmid, {})
        if t.worker_type not in voce:
            voce[t.worker_type] = {"esito": t.esito, "started_at": _iso(t.started_at), "status": t.status}
    return fuori


@router.get("/job-host")
async def job_host(aggiorna: bool = False, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Job di backup configurati sugli host Proxmox e loro ultime esecuzioni (sola lettura)."""
    from services import pve_job_backup
    return await pve_job_backup.leggi(db, forza=aggiorna and user.role in ("admin", "operator"))


class RaccoltaConfig(BaseModel):
    enabled: bool


@router.put("/raccolta")
async def imposta_raccolta(cfg: RaccoltaConfig, request: Request,
                           user: User = Depends(require_admin), db: Session = Depends(get_db)):
    pbs_raccolta.imposta(db, cfg.enabled)
    log_audit(db, user.id, "pbs_raccolta_updated", "settings",
              details=f"enabled={cfg.enabled}", ip_address=request.client.host if request.client else None)
    return {"enabled": pbs_raccolta.accesa(db)}


@router.post("/aggiorna")
async def aggiorna(user: User = Depends(require_role(["admin", "operator"])), db: Session = Depends(get_db)):
    """Un giro subito, senza aspettare il quarto d'ora."""
    if not pbs_raccolta.accesa(db):
        raise HTTPException(status_code=400, detail="La lettura dai PBS è spenta")
    return await pbs_raccolta.raccogli_tutti(db)
