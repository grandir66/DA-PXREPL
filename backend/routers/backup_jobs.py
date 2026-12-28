"""
Router per gestione Backup Jobs verso PBS
Solo backup, senza restore automatico
"""
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Request
from sqlalchemy.orm import Session
from sqlalchemy import desc
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field, field_validator
from datetime import datetime
import asyncio
import logging
import re
import shlex

from database import (
    get_db, Node, BackupJob, BackupJobStatus, JobLog, NodeType
)
from routers.auth import get_current_user, require_operator, User, log_audit
from services import posizione_backup, ssh_service
from services.pbs_raccolta import nomi_vm
from services.schedule_translator import to_cron as _sched_to_cron, from_cron as _sched_from_cron
from services.scheduler import scheduler_service
from services.schedule_helpers import schedule_config_coerente


def _resolve_schedule_pair(schedule: Optional[str], schedule_config: Optional[Dict[str, Any]]):
    """Allinea cron e schedule_config (vedi sync_jobs._resolve_schedule_pair)."""
    if schedule_config is not None:
        try:
            cron = _sched_to_cron(schedule_config)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"schedule_config non valido: {e}")
        return cron, schedule_config
    if schedule is not None:
        cron = schedule.strip() or None
        cfg = _sched_from_cron(cron) if cron else {"kind": "manual"}
        return cron, cfg
    return None, None

logger = logging.getLogger(__name__)
router = APIRouter()


# ============== SCHEMAS ==============

class BackupJobCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    source_node_id: int
    vm_id: int = Field(..., ge=100, le=999999999)
    vm_type: str = "qemu"
    vm_name: Optional[str] = None
    pbs_node_id: int
    pbs_datastore: Optional[str] = None
    pbs_storage_id: Optional[str] = None
    backup_mode: str = "snapshot"
    backup_compress: str = "zstd"
    include_all_disks: bool = True
    bandwidth_limit: Optional[int] = None
    keep_last: int = 3
    keep_daily: Optional[int] = None
    keep_weekly: Optional[int] = None
    keep_monthly: Optional[int] = None
    schedule: Optional[str] = None
    schedule_config: Optional[Dict[str, Any]] = None
    is_active: bool = True
    notify_on_each_run: bool = False
    notify_on_failure: bool = True
    
    @field_validator('backup_mode')
    @classmethod
    def validate_backup_mode(cls, v):
        if v not in ['snapshot', 'stop', 'suspend']:
            raise ValueError('backup_mode deve essere: snapshot, stop, suspend')
        return v
    
    @field_validator('backup_compress')
    @classmethod
    def validate_compress(cls, v):
        if v not in ['none', 'lzo', 'gzip', 'zstd']:
            raise ValueError('backup_compress deve essere: none, lzo, gzip, zstd')
        return v
    
    @field_validator('schedule')
    @classmethod
    def validate_schedule(cls, v):
        if v is None or v == '':
            return None
        # Valida formato cron base
        cron_pattern = r'^(\*|[0-9,\-\/]+)\s+(\*|[0-9,\-\/]+)\s+(\*|[0-9,\-\/]+)\s+(\*|[0-9,\-\/]+)\s+(\*|[0-9,\-\/]+)$'
        if not re.match(cron_pattern, v):
            raise ValueError('schedule deve essere in formato cron valido')
        return v


class BackupJobUpdate(BaseModel):
    name: Optional[str] = None
    pbs_datastore: Optional[str] = None
    pbs_storage_id: Optional[str] = None
    backup_mode: Optional[str] = None
    backup_compress: Optional[str] = None
    include_all_disks: Optional[bool] = None
    bandwidth_limit: Optional[int] = None
    keep_last: Optional[int] = None
    keep_daily: Optional[int] = None
    keep_weekly: Optional[int] = None
    keep_monthly: Optional[int] = None
    schedule: Optional[str] = None
    schedule_config: Optional[Dict[str, Any]] = None
    is_active: Optional[bool] = None
    notify_on_each_run: Optional[bool] = None
    notify_on_failure: Optional[bool] = None


class BackupJobResponse(BaseModel):
    id: int
    name: str
    source_node_id: int
    source_node_name: Optional[str] = None
    vm_id: int
    vm_type: str
    vm_name: Optional[str] = None
    pbs_node_id: int
    pbs_node_name: Optional[str] = None
    pbs_datastore: Optional[str] = None
    pbs_storage_id: Optional[str] = None
    backup_mode: str
    backup_compress: str
    include_all_disks: bool
    bandwidth_limit: Optional[int] = None
    keep_last: int
    keep_daily: Optional[int] = None
    keep_weekly: Optional[int] = None
    keep_monthly: Optional[int] = None
    schedule: Optional[str] = None
    schedule_config: Optional[Dict[str, Any]] = None
    is_active: bool
    current_status: str
    last_backup_time: Optional[datetime] = None
    last_backup_id: Optional[str] = None
    last_backup_size: Optional[int] = None
    last_run: Optional[datetime] = None
    last_status: Optional[str] = None
    last_duration: Optional[int] = None
    last_error: Optional[str] = None
    run_count: int
    error_count: int
    notify_on_each_run: bool
    notify_on_failure: bool
    created_at: datetime
    
    class Config:
        from_attributes = True


# ============== HELPER FUNCTIONS ==============

def job_to_response(job: BackupJob, db: Session, nodes_by_id: dict = None, nomi: dict = None) -> BackupJobResponse:
    """Converte BackupJob in response con nomi nodi.

    P-04: se `nodes_by_id` è fornito (dalla lista, precaricato una volta) evita le
    due query Node per job."""
    if nodes_by_id is not None:
        source_node = nodes_by_id.get(job.source_node_id)
        pbs_node = nodes_by_id.get(job.pbs_node_id)
    else:
        source_node = db.query(Node).filter(Node.id == job.source_node_id).first()
        pbs_node = db.query(Node).filter(Node.id == job.pbs_node_id).first()
    
    return BackupJobResponse(
        id=job.id,
        name=job.name,
        source_node_id=job.source_node_id,
        source_node_name=source_node.name if source_node else None,
        vm_id=job.vm_id,
        vm_type=job.vm_type,
        vm_name=job.vm_name or (nomi or {}).get(job.vm_id),
        pbs_node_id=job.pbs_node_id,
        pbs_node_name=pbs_node.name if pbs_node else None,
        pbs_datastore=job.pbs_datastore,
        pbs_storage_id=job.pbs_storage_id,
        backup_mode=job.backup_mode,
        backup_compress=job.backup_compress,
        include_all_disks=job.include_all_disks,
        bandwidth_limit=job.bandwidth_limit,
        keep_last=job.keep_last,
        keep_daily=job.keep_daily,
        keep_weekly=job.keep_weekly,
        keep_monthly=job.keep_monthly,
        schedule=job.schedule,
        schedule_config=schedule_config_coerente(job.schedule, job.schedule_config),
        is_active=job.is_active,
        current_status=job.current_status,
        last_backup_time=job.last_backup_time,
        last_backup_id=job.last_backup_id,
        last_backup_size=job.last_backup_size,
        last_run=job.last_run,
        last_status=job.last_status,
        last_duration=job.last_duration,
        last_error=job.last_error,
        run_count=job.run_count,
        error_count=job.error_count,
        notify_on_each_run=job.notify_on_each_run,
        notify_on_failure=job.notify_on_failure,
        created_at=job.created_at
    )


# ============== CRUD ENDPOINTS ==============

def _job_visible_to(user: User, job: BackupJob) -> bool:
    """Filtra orizzontale: utenti con `allowed_nodes` ristretto vedono
    solo job che toccano i loro nodi (sorgente o PBS)."""
    if user.allowed_nodes is None:
        return True
    allowed = set(user.allowed_nodes)
    if job.source_node_id and job.source_node_id not in allowed:
        return False
    if job.pbs_node_id and job.pbs_node_id not in allowed:
        return False
    return True


@router.get("", response_model=List[BackupJobResponse])
async def list_backup_jobs(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Lista i backup jobs visibili all'utente (filtrati per allowed_nodes)."""
    jobs = db.query(BackupJob).order_by(desc(BackupJob.created_at)).all()
    nodes_by_id = {n.id: n for n in db.query(Node).all()}
    nomi = nomi_vm(db)
    return [job_to_response(job, db, nodes_by_id, nomi) for job in jobs if _job_visible_to(user, job)]


@router.get("/stats")
async def backup_job_stats(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Statistiche job backup PBS per hub UI."""
    jobs = db.query(BackupJob).all()
    visible = [j for j in jobs if _job_visible_to(user, j)]
    running = sum(
        1 for j in visible if (j.current_status or "").lower() in ("running",)
    )
    failed = sum(
        1 for j in visible if (j.last_status or "").lower() in ("failed", "error")
    )
    scheduled = sum(1 for j in visible if j.is_active and j.schedule)
    return {
        "total": len(visible),
        "active": sum(1 for j in visible if j.is_active),
        "running": running,
        "failed": failed,
        "scheduled": scheduled,
    }


@router.get("/posizioni")
async def posizioni_backup_jobs(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Dove sta adesso la VM di ogni job: «non c'è» e «cluster non letto» sono esiti diversi."""
    jobs = [j for j in db.query(BackupJob).all() if _job_visible_to(user, j)]
    return await posizione_backup.posizioni(db, ssh_service, jobs)


@router.get("/{job_id}", response_model=BackupJobResponse)
async def get_backup_job(
    job_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Ottiene dettagli di un backup job"""
    job = db.query(BackupJob).filter(BackupJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Backup job non trovato")
    if not _job_visible_to(user, job):
        raise HTTPException(status_code=403, detail="Accesso negato")
    return job_to_response(job, db)


@router.post("", response_model=BackupJobResponse)
async def create_backup_job(
    job_data: BackupJobCreate,
    request: Request,
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Crea un nuovo backup job"""
    # Verifica nodi
    source_node = db.query(Node).filter(Node.id == job_data.source_node_id).first()
    if not source_node or source_node.node_type != NodeType.PVE.value:
        raise HTTPException(status_code=400, detail="Nodo sorgente non valido (deve essere PVE)")
    
    pbs_node = db.query(Node).filter(Node.id == job_data.pbs_node_id).first()
    if not pbs_node or pbs_node.node_type != NodeType.PBS.value:
        raise HTTPException(status_code=400, detail="Nodo PBS non valido")

    if user.allowed_nodes is not None and not (
        source_node.id in user.allowed_nodes and pbs_node.id in user.allowed_nodes
    ):
        raise HTTPException(status_code=403, detail="Accesso negato")

    cron, cfg = _resolve_schedule_pair(job_data.schedule, job_data.schedule_config)

    # Crea job
    job = BackupJob(
        name=job_data.name,
        source_node_id=job_data.source_node_id,
        vm_id=job_data.vm_id,
        vm_type=job_data.vm_type,
        vm_name=job_data.vm_name,
        pbs_node_id=job_data.pbs_node_id,
        pbs_datastore=job_data.pbs_datastore or pbs_node.pbs_datastore,
        pbs_storage_id=job_data.pbs_storage_id,
        backup_mode=job_data.backup_mode,
        backup_compress=job_data.backup_compress,
        include_all_disks=job_data.include_all_disks,
        bandwidth_limit=job_data.bandwidth_limit,
        keep_last=job_data.keep_last,
        keep_daily=job_data.keep_daily,
        keep_weekly=job_data.keep_weekly,
        keep_monthly=job_data.keep_monthly,
        schedule=cron,
        schedule_config=cfg,
        is_active=job_data.is_active,
        notify_on_each_run=job_data.notify_on_each_run,
        notify_on_failure=job_data.notify_on_failure,
        created_by=user.id
    )
    
    db.add(job)
    db.commit()
    db.refresh(job)
    
    log_audit(db, user.id, "backup_job_created", "backup_job", 
              resource_id=job.id, details=f"Created backup job: {job.name}")
    
    if job.is_active and job.schedule:
        scheduler_service.update_backup_pbs_schedule(job.id, job.schedule, job.last_run)

    return job_to_response(job, db)


@router.put("/{job_id}", response_model=BackupJobResponse)
async def update_backup_job(
    job_id: int,
    job_data: BackupJobUpdate,
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Aggiorna un backup job"""
    job = db.query(BackupJob).filter(BackupJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Backup job non trovato")
    if not _job_visible_to(user, job):
        raise HTTPException(status_code=403, detail="Accesso negato")
    
    update_data = job_data.model_dump(exclude_unset=True)
    if "schedule" in update_data or "schedule_config" in update_data:
        new_cron, new_cfg = _resolve_schedule_pair(
            update_data.get("schedule", job.schedule),
            update_data.get("schedule_config", job.schedule_config),
        )
        update_data["schedule"] = new_cron
        update_data["schedule_config"] = new_cfg
    for key, value in update_data.items():
        setattr(job, key, value)
    # Anche i nodi NUOVI devono essere fra quelli dell'utente (11/12/2026).
    if not _job_visible_to(user, job):
        db.rollback()
        raise HTTPException(status_code=403, detail="Accesso negato")

    job.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(job)

    log_audit(db, user.id, "backup_job_updated", "backup_job",
              resource_id=job.id, details=f"Updated backup job: {job.name}")
    
    if job.is_active and job.schedule:
        scheduler_service.update_backup_pbs_schedule(job.id, job.schedule, job.last_run)
    else:
        scheduler_service.remove_backup_pbs_schedule(job.id)

    return job_to_response(job, db)


@router.delete("/{job_id}")
async def delete_backup_job(
    job_id: int,
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Elimina un backup job"""
    job = db.query(BackupJob).filter(BackupJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Backup job non trovato")
    if not _job_visible_to(user, job):
        raise HTTPException(status_code=403, detail="Accesso negato")
    
    job_name = job.name
    scheduler_service.remove_backup_pbs_schedule(job_id)
    db.delete(job)
    db.commit()
    
    log_audit(db, user.id, "backup_job_deleted", "backup_job",
              resource_id=job_id, details=f"Deleted backup job: {job_name}")
    
    return {"status": "success", "message": f"Backup job '{job_name}' eliminato"}


# ============== EXECUTION ==============

async def execute_backup_task(job_id: int, db_path: str):
    """Task asincrono per eseguire il backup"""
    from database import SessionLocal
    db = SessionLocal()
    job = None
    log = None
    start_time = datetime.utcnow()

    try:
        job = db.query(BackupJob).filter(BackupJob.id == job_id).first()
        if not job:
            logger.error(f"Backup job {job_id} non trovato")
            return

        job.current_status = BackupJobStatus.RUNNING.value
        job.last_run = start_time
        db.commit()

        source_node = db.query(Node).filter(Node.id == job.source_node_id).first()
        pbs_node = db.query(Node).filter(Node.id == job.pbs_node_id).first()
        chi = posizione_backup.nome_vm(job.vm_id, job.vm_name)

        log = JobLog(
            job_type="backup",
            job_id=job.id,
            node_name=source_node.name if source_node else None,
            status="running",
            message=f"Avvio backup {chi} ({job.name}) verso PBS {pbs_node.name if pbs_node else '?'}",
            started_at=start_time
        )
        db.add(log)
        db.commit()

        if not source_node or not pbs_node:
            raise RuntimeError("Nodi non trovati")

        output, error = await _lancia_backup(db, job, source_node)
        _registra_esito(db, job, log, start_time, output, error)
        await _notifica_esito(job, db, log.duration, error)
    except Exception as e:
        logger.exception(f"Errore esecuzione backup job {job_id}")
        db.rollback()
        if job:
            _registra_esito(db, job, log, start_time, "", str(e) or type(e).__name__)
            await _notifica_esito(job, db, job.last_duration, job.last_error)
    finally:
        db.close()


async def _lancia_backup(db: Session, job: BackupJob, registrato: Node):
    """(output, errore). `errore` None solo se vzdump dice di aver finito QUESTA VM."""
    esito, nodo, frase = await posizione_backup.nodo_del_backup(db, ssh_service, job, registrato)
    if nodo is None:
        return "", frase
    if frase:
        logger.warning("Backup job %s: %s", job.id, frase)

    storage_id = await _resolve_backup_storage(nodo, job.pbs_storage_id)
    backup_cmd = (
        f"vzdump {int(job.vm_id)} --storage {shlex.quote(str(storage_id))} "
        f"--mode {shlex.quote(str(job.backup_mode))} --compress {shlex.quote(str(job.backup_compress))}"
    )
    if job.bandwidth_limit:
        backup_cmd += f" --bwlimit {int(job.bandwidth_limit)}"
    if not job.include_all_disks:
        backup_cmd += " --exclude-path /tmp"

    logger.info(f"Esecuzione backup: {backup_cmd}")
    result = await ssh_service.execute(
        hostname=nodo.hostname,
        command=f"{backup_cmd} 2>&1",
        port=nodo.ssh_port,
        username=nodo.ssh_user,
        key_path=nodo.ssh_key_path or "/root/.ssh/id_rsa",
        timeout=7200  # 2 ore timeout per backup grandi
    )
    output = result.stdout or ""
    if result.success and posizione_backup.snapshot_fatto(output, job.vm_id)[0]:
        if esito == "spostata":
            job.source_node_id = nodo.id
        return f"{frase}\n{output}" if frase else output, None

    chi = posizione_backup.nome_vm(job.vm_id, job.vm_name)
    coda = " | ".join(output.strip().splitlines()[-4:])
    dettaglio = (result.stderr or "").strip() or coda or "nessun output"
    if result.success:
        errore = f"vzdump su {nodo.name} è uscito senza errori ma non ha fatto il backup della {chi}: {dettaglio}"
    else:
        errore = f"Backup della {chi} non riuscito su {nodo.name}: {dettaglio}"
    return output, f"{errore}. {frase}" if esito == "non_letto" else errore


def _registra_esito(db: Session, job: BackupJob, log: Optional[JobLog], inizio: datetime,
                    output: str, errore: Optional[str]) -> None:
    """Scrive l'esito sul job e chiude la riga del registro, anche quando la corsa si interrompe."""
    fine = datetime.utcnow()
    durata = int((fine - inizio).total_seconds())
    if errore is None:
        job.current_status = BackupJobStatus.COMPLETED.value
        job.last_status = "success"
        job.last_backup_time = fine
        job.last_backup_id = posizione_backup.snapshot_fatto(output, job.vm_id)[1]
        job.last_backup_size = _byte_trasferiti(output)
        job.run_count = (job.run_count or 0) + 1
        job.consecutive_failures = 0
        job.last_error = None
        logger.info(f"Backup job {job.id} completato con successo")
    else:
        job.current_status = BackupJobStatus.FAILED.value
        job.last_status = "failed"
        job.error_count = (job.error_count or 0) + 1
        job.consecutive_failures = (job.consecutive_failures or 0) + 1
        job.last_error = errore[:1000]
        logger.error(f"Backup job {job.id} fallito: {errore}")
    job.last_duration = durata
    if log is not None:
        log.status = job.last_status
        log.message = f"Backup completato in {durata}s" if errore is None else f"Backup fallito: {errore[:500]}"
        log.output = output[-5000:] or None
        log.error = errore[:5000] if errore else None
        log.completed_at = fine
        log.duration = durata
    db.commit()


def _byte_trasferiti(output: str) -> Optional[int]:
    m = re.search(r"transferred (\d+(?:\.\d+)?)\s*([KMGT]?)i?B", output or "")
    if not m:
        return None
    return int(float(m.group(1)) * 1024 ** " KMGT".index(m.group(2) or " "))


async def _notifica_esito(job: BackupJob, db: Session, durata: Optional[int], errore: Optional[str]) -> None:
    """L'esito va sempre a chi lo distribuisce; se parte anche un avviso lo dicono le due caselle del job.

    Fino alla 3.64.0 qui si leggeva `job.notify_mode`, che questa tabella non ha:
    l'eccezione finiva nel log e nessun backup fallito ha mai mandato un avviso.
    """
    fallito = job.last_status == "failed"
    if job.notify_on_each_run:
        modo = "always"
    else:
        modo = "failure" if job.notify_on_failure else "never"
    try:
        from services.notification_service import notification_service

        sorgente = db.query(Node).filter(Node.id == job.source_node_id).first()
        pbs = db.query(Node).filter(Node.id == job.pbs_node_id).first()
        nome_sorgente = sorgente.name if sorgente else "?"
        nome_pbs = pbs.name if pbs else "?"
        await notification_service.send_job_notification(
            job_type="backup",
            job_name=job.name,
            status=job.last_status,
            source=f"{nome_sorgente}:vm/{job.vm_id}",
            destination=f"{nome_pbs}:{job.pbs_storage_id or job.pbs_datastore or ''}",
            duration=durata,
            error=errore if fallito else None,
            details=(
                f"VM: {job.vm_name or '—'} (ID {job.vm_id})\n"
                f"Storage PBS: {job.pbs_storage_id}\n"
                f"Nodo sorgente: {nome_sorgente}"
            ),
            job_id=job.id,
            is_scheduled=bool(job.schedule),
            notify_mode=modo,
            source_node_name=nome_sorgente,
            dest_node_name=nome_pbs,
            vm_name=job.vm_name,
            vm_id=job.vm_id
        )
    except Exception as e:
        logger.warning(f"Errore invio notifica: {e}")


@router.post("/{job_id}/run")
async def run_backup_job(
    job_id: int,
    background_tasks: BackgroundTasks,
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Esegue manualmente un backup job"""
    job = db.query(BackupJob).filter(BackupJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Backup job non trovato")
    if not _job_visible_to(user, job):
        raise HTTPException(status_code=403, detail="Accesso negato")
    
    if job.current_status == BackupJobStatus.RUNNING.value:
        raise HTTPException(status_code=400, detail="Backup già in esecuzione")
    
    log_audit(db, user.id, "backup_job_manual_run", "backup_job",
              resource_id=job.id, details=f"Manual run: {job.name}")
    
    # Avvia in background
    background_tasks.add_task(execute_backup_task, job_id, "")
    
    return {
        "status": "started",
        "message": f"Backup job '{job.name}' avviato",
        "job_id": job.id
    }


# ============== BACKUP LIST FROM PBS ==============

@router.get("/{job_id}/backups")
async def list_job_backups(
    job_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Lista i backup disponibili per questo job su PBS"""
    job = db.query(BackupJob).filter(BackupJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Backup job non trovato")
    if not _job_visible_to(user, job):
        raise HTTPException(status_code=403, detail="Accesso negato")
    
    pbs_node = db.query(Node).filter(Node.id == job.pbs_node_id).first()
    if not pbs_node:
        raise HTTPException(status_code=404, detail="Nodo PBS non trovato")
    
    try:
        from services.pbs_service import pbs_service
        backups = await pbs_service.list_vm_backups(
            pbs_node=pbs_node,
            vm_id=job.vm_id,
            vm_type=job.vm_type,
            datastore=job.pbs_datastore
        )
        return {"backups": backups}
    except Exception as e:
        logger.error(f"Errore listing backups: {e}")
        raise HTTPException(status_code=500, detail=str(e))


async def _resolve_backup_storage(node: Node, preferred: Optional[str]) -> str:
    """Determina lo storage PBS da usare per il backup."""
    if preferred:
        return preferred

    result = await ssh_service.execute(
        hostname=node.hostname,
        command="pvesm status 2>/dev/null",
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )

    if result.success and result.stdout:
        lines = result.stdout.strip().splitlines()
        for line in lines[1:]:
            parts = line.split()
            if len(parts) >= 3:
                st_name, st_type, st_status = parts[0], parts[1], parts[2]
                if st_type == "pbs" and st_status == "active":
                    return st_name

    return "pbs-backup"

