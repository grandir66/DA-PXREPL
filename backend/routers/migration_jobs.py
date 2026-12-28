"""
Router per gestione Migration Jobs (migrazione/copia VM tra nodi Proxmox)
Usa funzionalità native di Proxmox (qm copy / pct copy)
"""

from fastapi import APIRouter, Depends, HTTPException, Query, Request, BackgroundTasks
from sqlalchemy.orm import Session
from typing import List, Literal, Optional
from datetime import datetime
from pydantic import BaseModel, Field, field_validator
import asyncio
import logging
import json
import threading

from database import (
    get_db, Node, MigrationJob, JobLog, User, 
    NodeType
)
from services import copia_segno
from services.migration_service import migration_service
from services.scheduler import scheduler_service
from services.proxmox_service import proxmox_service
from services.notification_service import notification_service
from routers.auth import get_current_user, require_operator, require_admin, log_audit

logger = logging.getLogger(__name__)
router = APIRouter()

# Corse in piedi: una corsa a orario e una a mano dello stesso job non devono
# lavorare insieme sulla stessa VM di destinazione.
_IN_CORSO = set()
_LOCK_CORSE = threading.Lock()


# ============== Schemas ==============

class MigrationJobCreate(BaseModel):
    name: str
    source_node_id: int
    vm_id: int
    vm_type: str = "qemu"  # qemu, lxc
    dest_node_id: int
    dest_vm_id: Optional[int] = Field(default=None, ge=100, le=999999999)
    dest_vm_name_suffix: Optional[str] = None
    
    migration_type: Literal["copy", "move"] = "copy"
    create_snapshot: bool = True
    keep_snapshots: int = Field(default=1, ge=0)
    start_after_migration: bool = False
    nuovi_mac: bool = False
    
    # Riconfigurazione hardware (JSON)
    hw_config: Optional[dict] = None  # {"memory": 4096, "cores": 2, "network": {...}, "storage": {...}}
    
    schedule: Optional[str] = None  # Cron format
    notify_mode: str = "daily"
    notify_subject: Optional[str] = None


class MigrationJobUpdate(BaseModel):
    name: Optional[str] = None
    source_node_id: Optional[int] = None
    vm_id: Optional[int] = None
    vm_type: Optional[str] = None
    dest_node_id: Optional[int] = None
    dest_vm_id: Optional[int] = Field(default=None, ge=100, le=999999999)
    dest_vm_name_suffix: Optional[str] = None
    
    migration_type: Optional[Literal["copy", "move"]] = None
    create_snapshot: Optional[bool] = None
    keep_snapshots: Optional[int] = Field(default=None, ge=0)
    start_after_migration: Optional[bool] = None
    nuovi_mac: Optional[bool] = None
    
    hw_config: Optional[dict] = None
    
    schedule: Optional[str] = None
    is_active: Optional[bool] = None
    notify_mode: Optional[str] = None
    notify_subject: Optional[str] = None


def _controlla_valori_job(dati) -> None:
    """Tipo di VM, suffisso e configurazione hardware entrano in comandi sui
    nodi: si accettano solo nella forma attesa (11/12/2026)."""
    from services import argomenti_sicuri
    if getattr(dati, "vm_type", None) is not None:
        argomenti_sicuri.tipo_vm(dati.vm_type)
    argomenti_sicuri.suffisso_nome_vm(getattr(dati, "dest_vm_name_suffix", None))
    argomenti_sicuri.config_hardware(getattr(dati, "hw_config", None))


def _controlla_spostamento(tipo: str, vm_id: int, dest_vm_id: Optional[int]) -> None:
    if tipo == "move" and dest_vm_id and dest_vm_id != vm_id:
        raise HTTPException(
            status_code=400,
            detail="Lo spostamento non può cambiare l'id della VM: togli l'id di destinazione o usa la copia")


async def _nome_vm(nodo: Node, vm_id: int) -> Optional[str]:
    try:
        for vm in await proxmox_service.get_all_guests(
            hostname=nodo.hostname, port=nodo.ssh_port, username=nodo.ssh_user, key_path=nodo.ssh_key_path
        ):
            if vm.get("vmid") == vm_id:
                return vm.get("name")
    except Exception as e:  # noqa: BLE001 - il nome è un di più, il job si salva lo stesso
        logger.warning(f"Nome della VM {vm_id} non letto da {nodo.name}: {e}")
    return None


def _segno_del_job(job: MigrationJob) -> Optional[str]:
    if not job.copia_gettone:
        return None
    return copia_segno.componi_segno(job.copia_gettone, job.vm_id, job.dest_vm_id or job.vm_id)


class MigrationJobResponse(BaseModel):
    id: int
    name: str
    source_node_id: int
    vm_id: int
    vm_type: str
    vm_name: Optional[str]
    dest_node_id: int
    dest_vm_id: Optional[int]
    dest_vm_name_suffix: Optional[str]
    
    migration_type: str
    create_snapshot: bool
    keep_snapshots: int
    start_after_migration: bool
    nuovi_mac: Optional[bool] = False
    
    hw_config: Optional[dict]
    
    schedule: Optional[str]
    is_active: bool
    notify_mode: str
    notify_subject: Optional[str]
    
    last_run: Optional[datetime]
    last_status: Optional[str]
    last_duration: Optional[int]
    last_transferred: Optional[str]
    last_error: Optional[str]
    run_count: int
    error_count: int
    consecutive_failures: int
    
    created_at: datetime
    updated_at: datetime
    
    class Config:
        from_attributes = True


class MigrationJobResponseWithNodes(MigrationJobResponse):
    source_node_name: Optional[str] = None
    dest_node_name: Optional[str] = None


# ============== Helper Functions ==============

def check_job_access(user: User, job: MigrationJob, db: Session) -> bool:
    """Verifica se l'utente ha accesso al job"""
    if user.role == "admin":
        return True
    
    if user.allowed_nodes is None:
        return True
    
    return (job.source_node_id in user.allowed_nodes and 
            job.dest_node_id in user.allowed_nodes)


# ============== Background Task ==============

async def execute_migration_job_task(job_id: int, triggered_by: Optional[int] = None,
                                     conferma: Optional[str] = None):
    """Esegue un job di migrazione, una corsa alla volta per job.

    `conferma` è l'impronta della VM sulla destinazione che una persona ha
    accettato di sostituire (services/copia_segno.py). Le corse a orario non ce
    l'hanno: sostituiscono solo la copia che porta il segno del job.
    """
    with _LOCK_CORSE:
        if job_id in _IN_CORSO:
            logger.warning(f"[MIGRATION JOB] Job {job_id} già in esecuzione: corsa saltata")
            return {"success": False, "message": "Job già in esecuzione"}
        _IN_CORSO.add(job_id)
    try:
        return await _esegui_job(job_id, triggered_by, conferma)
    finally:
        with _LOCK_CORSE:
            _IN_CORSO.discard(job_id)


async def _esegui_job(job_id: int, triggered_by: Optional[int], conferma: Optional[str]):
    from database import SessionLocal
    
    db = SessionLocal()
    try:
        job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
        if not job:
            logger.error(f"[MIGRATION JOB] Job {job_id} non trovato nel database")
            return {"success": False, "message": f"Job {job_id} non trovato nel database"}
        
        source_node = db.query(Node).filter(Node.id == job.source_node_id).first()
        dest_node = db.query(Node).filter(Node.id == job.dest_node_id).first()
        
        if not source_node or not dest_node:
            missing = []
            if not source_node:
                missing.append(f"source_node_id={job.source_node_id}")
            if not dest_node:
                missing.append(f"dest_node_id={job.dest_node_id}")
            logger.error(f"[MIGRATION JOB] Nodi non trovati per job {job_id}: {', '.join(missing)}")
            logger.error(f"[MIGRATION JOB] Job: {job.name}, VM: {job.vm_id}")
            job.last_status = "failed"
            job.last_error = "Nodo di origine o di destinazione non più presente"
            db.commit()
            return {"success": False, "message": f"Nodi non trovati: {', '.join(missing)}"}
        
        # Log dettagliato inizio job
        logger.info(f"[MIGRATION JOB] ========== INIZIO JOB {job_id} ==========")
        logger.info(f"[MIGRATION JOB] Nome: {job.name}")
        logger.info(f"[MIGRATION JOB] VM: {job.vm_id} ({job.vm_type}) - {job.vm_name or 'nome non disponibile'}")
        logger.info(f"[MIGRATION JOB] Sorgente: {source_node.name} ({source_node.hostname}:{source_node.ssh_port})")
        logger.info(f"[MIGRATION JOB] Destinazione: {dest_node.name} ({dest_node.hostname}:{dest_node.ssh_port})")
        logger.info(f"[MIGRATION JOB] Tipo migrazione: {job.migration_type}")
        logger.info(f"[MIGRATION JOB] VMID destinazione: {job.dest_vm_id or job.vm_id}")
        logger.info(f"[MIGRATION JOB] Avviato da: {'scheduler' if triggered_by is None else f'utente ID {triggered_by}'}")
        if job.hw_config:
            logger.info(f"[MIGRATION JOB] HW Config: {json.dumps(job.hw_config)}")
        
        # Crea log entry con dettagli
        log_entry = JobLog(
            job_type="migration",
            job_id=job_id,
            node_name=f"{source_node.name} → {dest_node.name}",
            status="started",
            message=f"Migrazione VM {job.vm_id} ({job.vm_name or 'N/A'}) da {source_node.name} a {dest_node.name} [{job.migration_type}]",
            started_at=datetime.utcnow(),
            triggered_by=triggered_by
        )
        db.add(log_entry)
        db.commit()
        
        start_time = datetime.utcnow()
        
        try:
            job.last_status = "running"
            if job.migration_type == "copy" and not job.copia_gettone:
                job.copia_gettone = copia_segno.nuovo_gettone()
            # Salvato prima di creare la copia: il segno sulla VM deve
            # corrispondere a qualcosa anche se il servizio si ferma a metà.
            db.commit()

            # Esegui migrazione
            result = await migration_service.migrate_vm(
                source_hostname=source_node.hostname,
                dest_hostname=dest_node.hostname,
                vm_id=job.vm_id,
                vm_type=job.vm_type,
                dest_vm_id=job.dest_vm_id,
                dest_vm_name_suffix=job.dest_vm_name_suffix,
                migration_type=job.migration_type,
                create_snapshot=job.create_snapshot,
                keep_snapshots=job.keep_snapshots,
                start_after=job.start_after_migration,
                hw_config=job.hw_config,
                source_port=source_node.ssh_port,
                source_user=source_node.ssh_user,
                source_key=source_node.ssh_key_path,
                dest_port=dest_node.ssh_port,
                dest_user=dest_node.ssh_user,
                dest_key=dest_node.ssh_key_path,
                vm_name=job.vm_name,
                segno=_segno_del_job(job),
                conferma=conferma,
                nuovi_mac=bool(job.nuovi_mac)
            )
            
            duration = int((datetime.utcnow() - start_time).total_seconds())
            
            if result["success"]:
                job.last_status = "success"
                job.last_duration = duration
                job.last_transferred = result.get("transferred", "0B")
                job.last_run = datetime.utcnow()
                job.run_count += 1
                job.consecutive_failures = 0
                job.last_error = "; ".join(result.get("avvisi") or [])[:1000] or None
                
                log_entry.status = "success"
                log_entry.message = result["message"]
                log_entry.duration = duration
                log_entry.transferred = result.get("transferred", "0B")
                log_entry.completed_at = datetime.utcnow()
                
                logger.info(f"[MIGRATION JOB] ========== JOB {job_id} COMPLETATO ==========")
                logger.info(f"[MIGRATION JOB] VM: {job.vm_id} -> {result.get('vm_id', job.dest_vm_id or job.vm_id)}")
                logger.info(f"[MIGRATION JOB] Durata: {duration}s")
                logger.info(f"[MIGRATION JOB] Trasferiti: {result.get('transferred', 'N/A')}")
                
                # Notifica
                await notification_service.send_job_notification(
                    job_name=job.name,
                    status="success",
                    source=f"{source_node.name}:vm/{job.vm_id}",
                    destination=f"{dest_node.name}:vm/{result.get('vm_id', job.dest_vm_id or job.vm_id)}",
                    duration=duration,
                    transferred=result.get("transferred", "0B"),
                    details=f"Migrazione completata: {result['message']}",
                    job_id=job_id,
                    notify_mode=job.notify_mode,
                    is_scheduled=bool(job.schedule),
                    job_type="migration",
                    source_node_name=source_node.name,
                    dest_node_name=dest_node.name,
                    vm_name=job.vm_name,
                    vm_id=job.vm_id,
                    notify_subject=getattr(job, "notify_subject", None)
                )
            else:
                job.last_status = "failed"
                job.last_duration = duration
                
                # Costruisci messaggio di errore dettagliato
                error_details = []
                if result.get("phase"):
                    error_details.append(f"Fase: {result.get('phase')}")
                if result.get("exit_code"):
                    error_details.append(f"Exit code: {result.get('exit_code')}")
                if result.get("command"):
                    error_details.append(f"Comando: {result.get('command')[:200]}")
                if result.get("source_host"):
                    error_details.append(f"Source host: {result.get('source_host')}")
                if result.get("dest_host"):
                    error_details.append(f"Dest host: {result.get('dest_host')}")
                
                error_summary = result.get("error", result.get("message", "Errore sconosciuto"))
                if error_details:
                    error_summary = f"{error_summary}\n\nDettagli:\n" + "\n".join(error_details)
                
                job.last_error = error_summary[:1000]
                job.last_run = datetime.utcnow()
                job.run_count += 1
                job.error_count += 1
                job.consecutive_failures += 1
                
                # Log entry con output completo
                log_entry.status = "failed"
                log_entry.message = result.get("message", "Errore durante migrazione")
                
                # Includi full_output se disponibile
                full_error = result.get("error", "")
                if result.get("full_output"):
                    full_error = f"{full_error}\n\n=== OUTPUT COMPLETO ===\n{result.get('full_output')}"
                log_entry.error = full_error[:4000]  # Aumentato limite per più dettagli
                
                # Salva output separatamente se disponibile
                if result.get("full_output"):
                    log_entry.output = result.get("full_output")[:4000]
                
                log_entry.duration = duration
                log_entry.completed_at = datetime.utcnow()
                
                # Log più dettagliato
                logger.error(f"[MIGRATION JOB] Job {job_id} ({job.name}) FALLITO")
                logger.error(f"[MIGRATION JOB] VM: {job.vm_id} ({job.vm_type}) | {source_node.name} -> {dest_node.name}")
                if result.get("phase"):
                    logger.error(f"[MIGRATION JOB] Fase fallita: {result.get('phase')}")
                if result.get("command"):
                    logger.error(f"[MIGRATION JOB] Comando: {result.get('command')}")
                if result.get("exit_code"):
                    logger.error(f"[MIGRATION JOB] Exit code: {result.get('exit_code')}")
                logger.error(f"[MIGRATION JOB] Errore: {result.get('error', 'N/A')[:500]}")
                
                # Notifica errore
                await notification_service.send_job_notification(
                    job_name=job.name,
                    status="failed",
                    source=f"{source_node.name}:vm/{job.vm_id}",
                    destination=f"{dest_node.name}",
                    duration=duration,
                    error=result.get("error", result.get("message", "Errore sconosciuto")),
                    details="Migrazione fallita",
                    job_id=job_id,
                    notify_mode=job.notify_mode,
                    is_scheduled=bool(job.schedule),
                    job_type="migration",
                    source_node_name=source_node.name,
                    dest_node_name=dest_node.name,
                    vm_name=job.vm_name,
                    vm_id=job.vm_id,
                    notify_subject=getattr(job, "notify_subject", None)
                )
            
            db.commit()
            
        except Exception as e:
            import traceback
            stack_trace = traceback.format_exc()
            
            logger.error(f"[MIGRATION JOB] ECCEZIONE durante job {job_id}")
            logger.error(f"[MIGRATION JOB] Job: {job.name}")
            logger.error(f"[MIGRATION JOB] VM: {job.vm_id} ({job.vm_type})")
            logger.error(f"[MIGRATION JOB] Source: {source_node.name} ({source_node.hostname})")
            logger.error(f"[MIGRATION JOB] Dest: {dest_node.name} ({dest_node.hostname})")
            logger.error(f"[MIGRATION JOB] Eccezione: {type(e).__name__}: {str(e)}")
            logger.error(f"[MIGRATION JOB] Stack trace:\n{stack_trace}")
            
            job.last_status = "failed"
            job.last_run = datetime.utcnow()
            job.last_error = f"Eccezione {type(e).__name__}: {str(e)}"[:1000]
            job.error_count += 1
            job.consecutive_failures += 1
            
            log_entry.status = "failed"
            log_entry.message = f"Eccezione durante migrazione: {type(e).__name__}"
            log_entry.error = f"Errore: {str(e)}\n\nStack trace:\n{stack_trace}"[:4000]
            log_entry.completed_at = datetime.utcnow()
            
            db.commit()
            
    finally:
        db.close()


# ============== Endpoints ==============

@router.get("", response_model=List[MigrationJobResponseWithNodes])
async def list_migration_jobs(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Lista tutti i job di migrazione"""
    jobs = db.query(MigrationJob).all()
    nodes_by_id = {n.id: n for n in db.query(Node).all()}  # P-04: preload

    result = []
    for job in jobs:
        if not check_job_access(user, job, db):
            continue

        job_dict = MigrationJobResponse.model_validate(job).model_dump()

        source_node = nodes_by_id.get(job.source_node_id)
        dest_node = nodes_by_id.get(job.dest_node_id)

        job_dict["source_node_name"] = source_node.name if source_node else None
        job_dict["dest_node_name"] = dest_node.name if dest_node else None
        
        result.append(MigrationJobResponseWithNodes(**job_dict))
    
    return result


@router.post("", response_model=MigrationJobResponse)
async def create_migration_job(
    job: MigrationJobCreate,
    request: Request,
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Crea un nuovo job di migrazione"""
    _controlla_valori_job(job)
    
    source_node = db.query(Node).filter(Node.id == job.source_node_id).first()
    dest_node = db.query(Node).filter(Node.id == job.dest_node_id).first()
    
    if not source_node or not dest_node:
        raise HTTPException(status_code=400, detail="Nodi non trovati")
    if job.source_node_id == job.dest_node_id:
        raise HTTPException(status_code=400, detail="Sorgente e destinazione devono essere nodi diversi")
    
    _controlla_spostamento(job.migration_type, job.vm_id, job.dest_vm_id)
    
    # Verifica accesso
    if user.allowed_nodes is not None:
        if job.source_node_id not in user.allowed_nodes:
            raise HTTPException(status_code=403, detail="Accesso negato al nodo sorgente")
        if job.dest_node_id not in user.allowed_nodes:
            raise HTTPException(status_code=403, detail="Accesso negato al nodo destinazione")
    
    vm_name = await _nome_vm(source_node, job.vm_id)
    
    # Crea job
    db_job = MigrationJob(
        name=job.name,
        source_node_id=job.source_node_id,
        vm_id=job.vm_id,
        vm_type=job.vm_type,
        vm_name=vm_name,
        dest_node_id=job.dest_node_id,
        dest_vm_id=job.dest_vm_id,
        dest_vm_name_suffix=job.dest_vm_name_suffix,
        migration_type=job.migration_type,
        create_snapshot=job.create_snapshot,
        keep_snapshots=job.keep_snapshots,
        start_after_migration=job.start_after_migration,
        nuovi_mac=job.nuovi_mac,
        hw_config=job.hw_config,
        schedule=job.schedule,
        notify_mode=job.notify_mode,
        notify_subject=job.notify_subject,
        created_by=user.id
    )
    
    db.add(db_job)
    
    log_audit(
        db, user.id, "migration_job_created", "migration_job",
        resource_id=db_job.id,
        details=f"Created migration job: {job.name}",
        ip_address=request.client.host if request.client else None
    )
    
    db.commit()
    db.refresh(db_job)
    
    return db_job


@router.put("/{job_id}", response_model=MigrationJobResponse)
async def update_migration_job(
    job_id: int,
    update: MigrationJobUpdate,
    request: Request,
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Aggiorna un job di migrazione"""
    _controlla_valori_job(update)
    
    job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job non trovato")
    
    if not check_job_access(user, job, db):
        raise HTTPException(status_code=403, detail="Accesso negato")
    _nuova_sorgente = update.source_node_id if update.source_node_id is not None else job.source_node_id
    _nuova_dest = update.dest_node_id if update.dest_node_id is not None else job.dest_node_id
    if _nuova_sorgente == _nuova_dest:
        raise HTTPException(status_code=400, detail="Sorgente e destinazione devono essere nodi diversi")
    
    if job.last_status == "running" or job_id in _IN_CORSO:
        raise HTTPException(status_code=409, detail="Il job è in esecuzione: aspetta che finisca")

    # Si possono svuotare solo questi campi; un null sugli altri non cambia niente.
    svuotabili = {"dest_vm_id", "dest_vm_name_suffix", "hw_config", "schedule", "notify_subject"}
    nuovi = {k: v for k, v in update.model_dump(exclude_unset=True).items() if v is not None or k in svuotabili}
    # Cambiata la VM o un nodo, la copia lasciata prima non è più «di questo
    # job»: col gettone nuovo non verrà cancellata senza una conferma.
    altra_vm = any(k in nuovi and nuovi[k] != getattr(job, k) for k in ("source_node_id", "vm_id", "vm_type"))
    altra_copia = altra_vm or ("dest_node_id" in nuovi and nuovi["dest_node_id"] != job.dest_node_id)
    orario = job.schedule
    for key, value in nuovi.items():
        setattr(job, key, value)
    if altra_copia:
        job.copia_gettone = None
    # Anche i nodi NUOVI devono essere fra quelli dell'utente (11/12/2026):
    # prima si controllavano solo quelli già salvati.
    if not check_job_access(user, job, db):
        db.rollback()
        raise HTTPException(status_code=403, detail="Accesso negato")

    try:
        _controlla_spostamento(job.migration_type, job.vm_id, job.dest_vm_id)
        nodi = {n.id: n for n in db.query(Node).filter(Node.id.in_([_nuova_sorgente, _nuova_dest])).all()}
        if len(nodi) != 2:
            raise HTTPException(status_code=400, detail="Nodi non trovati")
    except HTTPException:
        db.rollback()
        raise
    if altra_vm:
        job.vm_name = await _nome_vm(nodi[_nuova_sorgente], job.vm_id)

    job.updated_at = datetime.utcnow()
    
    log_audit(
        db, user.id, "migration_job_updated", "migration_job",
        resource_id=job_id,
        details=f"Updated migration job: {job.name}",
        ip_address=request.client.host if request.client else None
    )
    
    db.commit()
    db.refresh(job)
    if job.schedule != orario:
        # Dall'orario nuovo in poi: cambiare il job non deve farlo partire subito.
        scheduler_service.update_migration_schedule(job.id, job.schedule, datetime.utcnow())
    
    return job


@router.delete("/{job_id}")
async def delete_migration_job(
    job_id: int,
    request: Request,
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Elimina un job di migrazione"""
    
    job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job non trovato")
    
    if not check_job_access(user, job, db):
        raise HTTPException(status_code=403, detail="Accesso negato")
    
    if job.last_status == "running" or job_id in _IN_CORSO:
        raise HTTPException(status_code=409, detail="Il job è in esecuzione: aspetta che finisca")
    
    log_audit(
        db, user.id, "migration_job_deleted", "migration_job",
        resource_id=job_id,
        details=f"Deleted migration job: {job.name}",
        ip_address=request.client.host if request.client else None
    )
    
    db.delete(job)
    db.commit()
    scheduler_service.update_migration_schedule(job_id, None)
    
    return {"success": True, "message": "Job eliminato"}


@router.post("/{job_id}/run")
async def run_migration_job(
    job_id: int,
    background_tasks: BackgroundTasks,
    request: Request,
    conferma: Optional[str] = Query(default=None, pattern="^[0-9a-f]{64}$"),
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Esegue a mano un job di migrazione.
    
    Se sulla destinazione c'è già una VM con quell'id, la risposta dice quale
    (id e nome) e ne dà l'impronta: per sostituirla si richiama con
    `conferma=<impronta>`. L'esecuzione la ricontrolla prima di cancellare.
    """
    
    job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job non trovato")
    
    if not check_job_access(user, job, db):
        raise HTTPException(status_code=403, detail="Accesso negato")
    
    if job.last_status == "running" or job_id in _IN_CORSO:
        raise HTTPException(status_code=400, detail="Job già in esecuzione")
    
    # Lo spostamento non cancella mai niente sulla destinazione.
    if job.migration_type == "copy" and not conferma:
        dest_node = db.query(Node).filter(Node.id == job.dest_node_id).first()
        if not dest_node:
            raise HTTPException(status_code=400, detail="Nodi non trovati")
        from services.ssh_service import ssh_service

        async def su_dest(comando: str):
            return await ssh_service.execute(
                hostname=dest_node.hostname, command=comando, port=dest_node.ssh_port,
                username=dest_node.ssh_user, key_path=dest_node.ssh_key_path, timeout=30)

        try:
            vm = await copia_segno.leggi_vm(su_dest, job.dest_vm_id or job.vm_id, job.vm_type)
            if vm:
                propria = vm.ha_segno(_segno_del_job(job))
                # Accesa o non spenta: nessuna conferma la rende sostituibile.
                copia_segno.controlla_sostituibile(vm, None, vm.impronta)
                return {
                    "success": False,
                    "requires_confirmation": True,
                    "message": f"Sulla destinazione {dest_node.name} c'è già la VM {vm.etichetta}: "
                               "per procedere va cancellata",
                    "propria": propria,
                    "existing_vm_id": vm.vm_id,
                    "existing_vm_name": vm.nome,
                    "conferma": vm.impronta,
                    "dest_node": dest_node.name,
                }
        except copia_segno.CopiaRifiutata as e:
            raise HTTPException(status_code=409, detail=str(e))
    
    job.last_status = "running"
    db.commit()
    
    background_tasks.add_task(execute_migration_job_task, job_id, user.id, conferma)
    
    log_audit(
        db, user.id, "migration_job_run", "migration_job",
        resource_id=job_id,
        details=f"Manually triggered migration job: {job.name}" + (" (sostituzione della VM di destinazione confermata)" if conferma else ""),
        ip_address=request.client.host if request.client else None
    )
    
    return {"success": True, "message": "Migrazione avviata"}


@router.post("/{job_id}/toggle")
async def toggle_migration_job(
    job_id: int,
    request: Request,
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Attiva/disattiva un job di migrazione"""
    
    job = db.query(MigrationJob).filter(MigrationJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job non trovato")
    
    if not check_job_access(user, job, db):
        raise HTTPException(status_code=403, detail="Accesso negato")
    
    job.is_active = not job.is_active
    db.commit()
    
    return {"success": True, "is_active": job.is_active}


