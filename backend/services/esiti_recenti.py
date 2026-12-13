"""Esiti degli ultimi giorni per job, per la dashboard (3.43.0).

Una sola lettura: l'elenco dei job di ogni tipo (nome, VM coperte, nodo,
pianificazione, ultimo esito) e le loro esecuzioni prese da `job_logs`, con i
soli campi che servono alla barra dei 14 giorni. Il raggruppamento per giorno
lo fa il browser, nel fuso di chi guarda: le date del database sono UTC.

Sola lettura, nessuna scrittura e nessun comando sui nodi.
"""
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from database import (
    BackupJob,
    FileReplicationJob,
    HostBackupJob,
    JobLog,
    MigrationJob,
    RecoveryJob,
    ReplicaPBSJob,
    SyncJob,
)
from services.nas_sync.models import NasSyncJob
from services.replication_health_service import compute_next_run
from services.vm_snapshot.models import VmSnapshotJob

# job_type scritto nel registro -> tipo mostrato nella dashboard
TIPO_DA_LOG = {
    "sync": "replica",
    "sync_btrfs": "replica",
    "sync_pve_native": "replica",
    "recovery": "ripristino_pbs",
    "replica_pbs": "replica_pbs",  # replica via PBS senza ZFS (3.54.0), id propri
    "backup": "backup_pbs",
    "vm_snapshot": "snapshot_vm",
    "nas_sync": "nas",
    "file_replication": "file",
    "host_backup": "host",
    "migration": "migrazione",
}
MAX_ESECUZIONI = 5000
STATI_OK = {"success"}


def _iso(d: Optional[datetime]) -> Optional[str]:
    """Date naive del database = UTC: si marcano con la Z per il browser."""
    if not d:
        return None
    return d.isoformat() if d.tzinfo else d.isoformat() + "Z"


def _prossima(j: Any) -> Optional[str]:
    """Prossima corsa dal cron del job (stesso calcolo della salute delle repliche)."""
    sched = getattr(j, "schedule", None)
    if not j.is_active or not sched:
        return None
    try:
        return _iso(compute_next_run(sched))
    except Exception:  # cron scritto male: la casella resta vuota, il job si vede lo stesso
        return None


def _job(tipo: str, j: Any, *, vm_ids: Iterable[int] = (), vm_nome: Optional[str] = None,
         nodo_id: Optional[int] = None, ultima: Optional[datetime] = None,
         esito: Optional[str] = None, metodo: Optional[str] = None,
         dest: Optional[Tuple[Optional[int], Optional[int]]] = None) -> Dict[str, Any]:
    # dest = (nodo, vmid) della copia registrata sulla destinazione: la dashboard
    # la riconosce come replica e non la conta tra le VM senza protezione.
    return {
        "tipo": tipo,
        "id": j.id,
        "nome": j.name,
        "vm_ids": [int(v) for v in vm_ids if v is not None],
        "vm_nome": vm_nome,
        "nodo_id": nodo_id,
        "attivo": bool(j.is_active),
        "pianificazione": getattr(j, "schedule", None),
        "prossima": _prossima(j),
        "ultima": _iso(ultima),
        "ultimo_esito": esito,
        "metodo": metodo,
        "dest_nodo_id": dest[0] if dest else None,
        "dest_vm_id": dest[1] if dest else None,
    }


def elenco_job(db: Session, nodi_ammessi: Optional[Set[int]] = None) -> List[Dict[str, Any]]:
    """Tutti i job di tutti i tipi. Con `nodi_ammessi` (utente limitato a
    certi nodi) restano i job legati a quei nodi e quelli senza nodo (NAS, file),
    come fa già l'elenco dei registri."""
    def ammesso(nodo_id: Optional[int]) -> bool:
        return nodi_ammessi is None or nodo_id is None or nodo_id in nodi_ammessi

    fuori: List[Dict[str, Any]] = []
    for j in db.query(SyncJob).all():
        if ammesso(j.source_node_id):
            fuori.append(_job("replica", j, vm_ids=[j.vm_id], vm_nome=j.vm_name, nodo_id=j.source_node_id,
                              ultima=j.last_run, esito=j.last_status, metodo=j.sync_method,
                              dest=(j.dest_node_id, j.dest_vm_id or j.vm_id)))
    for j in db.query(RecoveryJob).all():
        if ammesso(j.source_node_id):
            fuori.append(_job("ripristino_pbs", j, vm_ids=[j.vm_id], vm_nome=j.vm_name, nodo_id=j.source_node_id,
                              ultima=j.last_run, esito=j.last_status,
                              dest=(j.dest_node_id, j.dest_vm_id or j.vm_id)))
    for j in db.query(ReplicaPBSJob).all():
        if ammesso(j.source_node_id):
            fuori.append(_job("replica_pbs", j, vm_ids=[j.vm_id], vm_nome=j.vm_name, nodo_id=j.source_node_id,
                              ultima=j.last_run, esito=j.last_status,
                              dest=(j.dest_node_id, j.dest_vm_id)))
    for j in db.query(BackupJob).all():
        if ammesso(j.source_node_id):
            fuori.append(_job("backup_pbs", j, vm_ids=[j.vm_id], vm_nome=j.vm_name, nodo_id=j.source_node_id,
                              ultima=j.last_run, esito=j.last_status))
    for j in db.query(VmSnapshotJob).all():
        bersagli = [t for t in (j.targets or []) if isinstance(t, dict)]
        nodi = {t.get("node_id") for t in bersagli}
        if nodi_ammessi is not None and nodi and not (nodi & nodi_ammessi):
            continue
        fuori.append(_job("snapshot_vm", j, vm_ids=[t.get("vmid") for t in bersagli],
                          ultima=j.last_run_at, esito=j.last_run_status))
    for j in db.query(NasSyncJob).all():
        fuori.append(_job("nas", j, ultima=j.last_run_at, esito=j.last_run_status))
    for j in db.query(FileReplicationJob).all():
        fuori.append(_job("file", j, ultima=j.last_run_at, esito=j.last_run_status))
    for j in db.query(HostBackupJob).all():
        if ammesso(j.node_id):
            fuori.append(_job("host", j, nodo_id=j.node_id, ultima=j.last_run, esito=j.last_status))
    for j in db.query(MigrationJob).all():
        if ammesso(j.source_node_id):
            fuori.append(_job("migrazione", j, vm_ids=[j.vm_id], vm_nome=j.vm_name, nodo_id=j.source_node_id,
                              ultima=j.last_run, esito=j.last_status))
    return fuori


def esecuzioni(db: Session, giorni: int, job_noti: Set[Tuple[str, int]]) -> List[Dict[str, Any]]:
    """Le esecuzioni dei job noti negli ultimi `giorni` (più uno di margine per il fuso)."""
    dal = datetime.utcnow() - timedelta(days=giorni + 1)
    righe = (
        db.query(JobLog.job_type, JobLog.job_id, JobLog.status, JobLog.started_at,
                 JobLog.duration, JobLog.message, JobLog.dataset)
        .filter(JobLog.started_at >= dal, JobLog.job_id.isnot(None),
                JobLog.job_type.in_(list(TIPO_DA_LOG)))
        .order_by(JobLog.started_at.desc())
        .limit(MAX_ESECUZIONI)
        .all()
    )
    fuori: List[Dict[str, Any]] = []
    for job_type, job_id, stato, inizio, durata, messaggio, dataset in righe:
        # Un ripristino via PBS scrive anche una riga «backup» col proprio id e
        # dataset «vm/<id>»: è una fase del ripristino, non un job di backup.
        if job_type == "backup" and (dataset or "").startswith("vm/"):
            continue
        tipo = TIPO_DA_LOG[job_type]
        if (tipo, job_id) not in job_noti:
            continue
        fuori.append({
            "tipo": tipo,
            "job_id": job_id,
            "stato": stato,
            "inizio": _iso(inizio),
            "durata": durata,
            "messaggio": (messaggio or "")[:200] if stato not in STATI_OK else None,
        })
    return fuori


def esiti_recenti(db: Session, giorni: int = 14, nodi_ammessi: Optional[Set[int]] = None) -> Dict[str, Any]:
    job = elenco_job(db, nodi_ammessi)
    noti = {(j["tipo"], j["id"]) for j in job}
    return {"giorni": giorni, "job": job, "esecuzioni": esecuzioni(db, giorni, noti)}
