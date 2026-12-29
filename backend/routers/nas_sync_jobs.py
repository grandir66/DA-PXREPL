"""Router CRUD e azioni job Repliche dati v2 (/api/nas-sync)."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from database import FileEndpoint, FileEndpointType, JobLog, get_db
from routers.auth import User, get_current_user, require_operator
from services.file_replication.path_utils import compact_source_paths
from services.nas_sync.capabilities import ENGINE_RCLONE, ENGINE_RCLONE_S3, resolve_capabilities, resolve_engine
from services.nas_sync.destinazione import controlla_sovrapposte
from services.nas_sync.destinazione_s3 import cartella_dal_nome, controlla_destinazione
from services.nas_sync.diritti import controlla_diritti, mappa_origine
from services.nas_sync.du_catalog import (
    get_catalog_progress,
    refresh_job_du_catalog,
)
from services.nas_sync.execution import (
    execute_nas_sync_job,
    get_job_progress,
    is_job_busy,
    is_job_running,
    stop_nas_sync_job,
)
from services.nas_sync import attesa_s3
from services.nas_sync.models import NasSyncJob
from services.nas_sync.preflight import run_preflight
from services.nas_sync.schemas import DirittiRichiesta, NasSyncJobCreate, NasSyncJobOut, NasSyncJobUpdate
from services.nas_sync.state import assign_run_state, catalog_summary
from services.nas_sync.sudo_origine import CHIAVE as CHIAVE_SUDO, usa_sudo
from services.nas_sync.smb_origine import CHIAVE as CHIAVE_SENZA_SSH, senza_ssh
from services.scheduler import scheduler_service
from services.schedule_helpers import schedule_config_coerente

logger = logging.getLogger(__name__)
router = APIRouter()


def _latest_log_errors(db: Session, job_ids: list[int]) -> dict[int, str]:
    if not job_ids:
        return {}
    logs = (
        db.query(JobLog)
        .filter(JobLog.job_type == "nas_sync", JobLog.job_id.in_(job_ids))
        .order_by(JobLog.job_id, JobLog.id.desc())
        .all()
    )
    latest: dict[int, JobLog] = {}
    for log in logs:
        latest.setdefault(log.job_id, log)
    return {
        jid: (log.error or log.message or "")
        for jid, log in latest.items()
        if log.status == "failed"
    }


def _engine_info(db: Session, job: NasSyncJob) -> tuple[Optional[str], Optional[str]]:
    source = db.query(FileEndpoint).filter(FileEndpoint.id == job.source_endpoint_id).first()
    dest = db.query(FileEndpoint).filter(FileEndpoint.id == job.dest_endpoint_id).first()
    if not source or not dest:
        return None, None
    try:
        return resolve_engine(job.sync_method or "auto", source, dest)
    except ValueError as exc:
        return None, str(exc)


def _job_out(db: Session, job: NasSyncJob, last_run_error: Optional[str] = None) -> NasSyncJobOut:
    engine, reason = _engine_info(db, job)
    # «running» nel database senza una corsa viva: l'esito non si è potuto scrivere.
    stato = "failed" if job.current_status == "running" and not is_job_running(job.id) else job.current_status
    src = db.query(FileEndpoint).filter(FileEndpoint.id == job.source_endpoint_id).first()
    dst = db.query(FileEndpoint).filter(FileEndpoint.id == job.dest_endpoint_id).first()
    return NasSyncJobOut(
        id=job.id,
        name=job.name,
        description=job.description,
        source_endpoint_id=job.source_endpoint_id,
        dest_endpoint_id=job.dest_endpoint_id,
        source_paths=job.source_paths or [],
        dest_base_path=job.dest_base_path,
        sync_method=job.sync_method or "auto",
        resolved_engine=job.resolved_engine or engine,
        engine_reason=reason,
        delete_on_dest=bool(job.delete_on_dest),
        rclone_size_only=bool(job.rclone_size_only),
        exclude_presets=job.exclude_presets or [],
        exclude_patterns=job.exclude_patterns or [],
        bandwidth_limit_kb=job.bandwidth_limit_kb,
        snapshot_policy_hint=job.snapshot_policy_hint,
        schedule=job.schedule,
        schedule_config=schedule_config_coerente(job.schedule, job.schedule_config),
        is_active=bool(job.is_active),
        current_status=stato,
        last_run_at=job.last_run_at,
        last_run_status=job.last_run_status,
        last_run_duration_sec=job.last_run_duration_sec,
        last_bytes_transferred=job.last_bytes_transferred,
        last_files_transferred=job.last_files_transferred,
        next_run_at=job.next_run_at,
        notify_mode=job.notify_mode,
        notify_subject=job.notify_subject,
        source_endpoint_name=src.name if src else None,
        dest_endpoint_name=dst.name if dst else None,
        source_username=src.username if src else None,
        source_host=src.host if src else None,
        source_e_root=bool(src and src.username == "root"),
        source_con_sudo=bool(src and usa_sudo(src)) and job.resolved_engine not in (ENGINE_RCLONE, ENGINE_RCLONE_S3),
        last_run_error=last_run_error,
        **catalog_summary(job.run_state or {}),
    )


def _validate_endpoints(db: Session, source_id: int, dest_id: int) -> tuple[FileEndpoint, FileEndpoint]:
    source = db.query(FileEndpoint).filter(FileEndpoint.id == source_id).first()
    dest = db.query(FileEndpoint).filter(FileEndpoint.id == dest_id).first()
    if not source:
        raise HTTPException(status_code=400, detail="Endpoint sorgente non trovato")
    if not dest:
        raise HTTPException(status_code=400, detail="Endpoint destinazione non trovato")
    caps = resolve_capabilities(dest)
    if not caps["rsync_dest"] and not caps["smb"] and not caps["s3"]:
        raise HTTPException(
            status_code=400,
            detail="L'endpoint destinazione non ha capacità valide (né rsync, né SMB, né S3)",
        )
    return source, dest


@router.get("/stats/summary")
def stats_summary(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    total = db.query(NasSyncJob).count()
    active = db.query(NasSyncJob).filter(NasSyncJob.is_active == True).count()  # noqa: E712
    running = sum(is_job_running(i) for (i,) in db.query(NasSyncJob.id).all())
    paused = db.query(NasSyncJob).filter(NasSyncJob.current_status == "paused").count()
    failed = db.query(NasSyncJob).filter(NasSyncJob.last_run_status == "failed").count()
    return {"total": total, "active": active, "running": running, "paused": paused, "failed": failed}


@router.get("/endpoints/{endpoint_id}/capabilities")
def endpoint_capabilities(
    endpoint_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    ep = db.query(FileEndpoint).filter(FileEndpoint.id == endpoint_id).first()
    if not ep:
        raise HTTPException(status_code=404, detail="Endpoint non trovato")
    return resolve_capabilities(ep)


@router.get("/endpoints/{endpoint_id}/mappa")
async def mappa_endpoint(
    endpoint_id: int, db: Session = Depends(get_db), _user: User = Depends(require_operator),
):
    """Le cartelle del NAS: quali sono in un job, quali no, quali l'utente non legge."""
    ep = db.query(FileEndpoint).filter(FileEndpoint.id == endpoint_id).first()
    if not ep:
        raise HTTPException(status_code=404, detail="Endpoint non trovato")
    return await mappa_origine(db, ep)


@router.post("/diritti")
async def diritti(
    body: DirittiRichiesta, db: Session = Depends(get_db), _user: User = Depends(require_operator),
):
    """Le cartelle che l'utente dell'origine non legge. Vale anche per un job non ancora salvato."""
    ep = db.query(FileEndpoint).filter(FileEndpoint.id == body.source_endpoint_id).first()
    if not ep:
        raise HTTPException(status_code=404, detail="Endpoint non trovato")
    return await controlla_diritti(
        ep, compact_source_paths(body.source_paths), profondita=body.profondita,
        presets=body.exclude_presets, patterns=body.exclude_patterns, con_sudo=body.con_sudo, via_smb=body.via_smb,
    )


@router.put("/endpoints/{endpoint_id}/rsync-config")
async def set_endpoint_rsync_config(
    endpoint_id: int,
    body: dict,
    db: Session = Depends(get_db),
    _user: User = Depends(require_operator),
):
    """Salva config servizio rsync dell'endpoint (password cifrata, mai in chiaro)."""
    from services.file_replication.endpoint_crypto import encrypt_password

    ep = db.query(FileEndpoint).filter(FileEndpoint.id == endpoint_id).first()
    if not ep:
        raise HTTPException(status_code=404, detail="Endpoint non trovato")
    extra = dict(ep.extra_config or {})
    for key in ("ssh_port", "rsync_module", "rsync_user", "rsync_port"):
        if key in body and body[key] not in (None, ""):
            extra[key] = body[key]
        elif key in body:
            extra.pop(key, None)
    if body.get("rsync_password"):
        extra["rsync_password_enc"] = encrypt_password(str(body["rsync_password"]))
    sudo_prima = usa_sudo(ep)
    if CHIAVE_SUDO in body:
        extra[CHIAVE_SUDO] = bool(body[CHIAVE_SUDO])
    ssh_prima = senza_ssh(ep)
    if CHIAVE_SENZA_SSH in body:
        extra[CHIAVE_SENZA_SSH] = bool(body[CHIAVE_SENZA_SSH]) and ep.endpoint_type in (
            FileEndpointType.SYNOLOGY, FileEndpointType.QNAP)
    if extra.get(CHIAVE_SENZA_SSH):
        extra[CHIAVE_SUDO] = False  # sudo passa da SSH
    ep.extra_config = extra
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(ep, "extra_config")
    ep.updated_at = datetime.utcnow()
    if senza_ssh(ep) != ssh_prima:
        for job in db.query(NasSyncJob).filter(NasSyncJob.source_endpoint_id == ep.id).all():
            dest = db.query(FileEndpoint).filter(FileEndpoint.id == job.dest_endpoint_id).first()
            try:
                job.resolved_engine = resolve_engine(job.sync_method or "auto", ep, dest)[0] if dest else None
            except ValueError as exc:
                logger.warning("NasSyncJob %s: %s", job.id, exc)
    db.commit()
    if usa_sudo(ep) != sudo_prima and not senza_ssh(ep):
        # Il catalogo diceva cosa si leggeva prima: «illeggibile» non vale più.
        for job in db.query(NasSyncJob).filter(NasSyncJob.source_endpoint_id == ep.id).all():
            if job.resolved_engine == "direct_rsync" and not is_job_busy(job.id):
                asyncio.create_task(refresh_job_du_catalog(job.id))
    from services.nas_sync.capabilities import resolve_capabilities as _caps
    return _caps(ep)


@router.get("", response_model=list[NasSyncJobOut])
def list_jobs(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    jobs = db.query(NasSyncJob).order_by(NasSyncJob.name).all()
    errors = _latest_log_errors(db, [j.id for j in jobs])
    out = []
    for j in jobs:
        # Mostra errore solo se lo stato corrente è ancora failed (non dopo un du successivo).
        err = errors.get(j.id) if j.current_status == "failed" else None
        if j.current_status == "running" and not is_job_running(j.id):
            err = "Esito dell'ultima corsa non registrato: controllare il registro e rilanciare il job."
        if j.current_status == attesa_s3.STATO:
            a = attesa_s3.attesa(j.run_state or {}) or {}
            err = (
                f"S3 non raggiungibile dal {str(a.get('dal', ''))[:16].replace('T', ' ')} UTC, "
                f"{a.get('tentativi', 0)} tentativi; riprova da solo alle "
                f"{str(a.get('prossimo', ''))[11:16]} UTC. Ultimo errore: {a.get('ultimo_errore', '')[-300:]}"
            )
        out.append(_job_out(db, j, err))
    return out


@router.post("", response_model=NasSyncJobOut)
async def create_job(
    body: NasSyncJobCreate,
    db: Session = Depends(get_db),
    _user: User = Depends(require_operator),
):
    source, dest = _validate_endpoints(db, body.source_endpoint_id, body.dest_endpoint_id)
    try:
        engine, _ = resolve_engine(body.sync_method, source, dest)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    dest_base_path = body.dest_base_path.strip() or "/"
    if engine == ENGINE_RCLONE_S3:
        # Una cartella per job, scelta dal nome: vedi destinazione_s3.py.
        try:
            cartella = cartella_dal_nome(body.name)
            controlla_destinazione(db, dest.id, cartella)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        dest_base_path = "/" + cartella
    try:
        controlla_sovrapposte(db, dest, engine, dest_base_path, compact_source_paths(body.source_paths))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    job = NasSyncJob(
        name=body.name,
        description=body.description,
        source_endpoint_id=body.source_endpoint_id,
        dest_endpoint_id=body.dest_endpoint_id,
        source_paths=compact_source_paths(body.source_paths),
        dest_base_path=dest_base_path,
        sync_method=body.sync_method,
        resolved_engine=engine,
        delete_on_dest=body.delete_on_dest,
        rclone_size_only=body.rclone_size_only,
        exclude_presets=body.exclude_presets,
        exclude_patterns=body.exclude_patterns,
        bandwidth_limit_kb=body.bandwidth_limit_kb,
        snapshot_policy_hint=body.snapshot_policy_hint or {},
        schedule=body.schedule,
        schedule_config=body.schedule_config,
        is_active=body.is_active,
        notify_mode=body.notify_mode,
        notify_subject=body.notify_subject,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    if job.schedule and job.is_active:
        scheduler_service.update_nas_sync_schedule(job.id, job.schedule)
    # du iniziale automatico in background: popola le dimensioni delle cartelle
    # e abilita il progresso reale al primo sync, senza click manuale su "Catalogo du".
    # Ha senso solo con sorgente SSH (engine diretto rsync); rclone/SMB non fa du.
    if engine == "direct_rsync":
        asyncio.create_task(refresh_job_du_catalog(job.id))
    return _job_out(db, job)


@router.get("/{job_id}", response_model=NasSyncJobOut)
def get_job(job_id: int, db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    job = db.query(NasSyncJob).filter(NasSyncJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job non trovato")
    return _job_out(db, job)


def _cambia_origine(db: Session, job: NasSyncJob, nuovo_id: int, data: dict) -> None:
    """Sposta il job su un'altra origine (di norma: lo stesso NAS con un altro utente)."""
    if is_job_busy(job.id):
        raise HTTPException(status_code=409, detail="Il job è in corso: fermalo prima di cambiare l'origine")
    vecchia = db.query(FileEndpoint).filter(FileEndpoint.id == job.source_endpoint_id).first()
    source, dest = _validate_endpoints(db, nuovo_id, job.dest_endpoint_id)
    try:
        engine, _ = resolve_engine(data.get("sync_method") or job.sync_method or "auto", source, dest)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    speculare = data.get("delete_on_dest")
    if speculare is None:
        speculare = job.delete_on_dest
    if speculare and (not vecchia or vecchia.host != source.host):
        # Con la copia speculare un altro NAS cancellerebbe sulla destinazione i dati del primo.
        raise HTTPException(
            status_code=409,
            detail="La nuova origine è un altro NAS e la copia speculare cancellerebbe i dati già copiati: spegnila o crea un job nuovo",
        )
    job.source_endpoint_id = source.id
    job.resolved_engine = engine
    # Catalogo e punto di ripresa erano visti dall'utente di prima.
    assign_run_state(job, {})
    if job.current_status == "paused":
        job.current_status = "idle"


@router.put("/{job_id}", response_model=NasSyncJobOut)
async def update_job(
    job_id: int,
    body: NasSyncJobUpdate,
    db: Session = Depends(get_db),
    _user: User = Depends(require_operator),
):
    job = db.query(NasSyncJob).filter(NasSyncJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job non trovato")
    data = body.model_dump(exclude_unset=True)
    if data.get("source_paths") is not None:
        data["source_paths"] = compact_source_paths(data["source_paths"])
    nuova_origine = data.pop("source_endpoint_id", None)
    origine_cambiata = nuova_origine is not None and nuova_origine != job.source_endpoint_id
    if origine_cambiata:
        _cambia_origine(db, job, nuova_origine, data)
    if job.resolved_engine == ENGINE_RCLONE_S3:
        # La cartella nel bucket non si sposta: le copie già fatte resterebbero sotto il nome di prima.
        data.pop("dest_base_path", None)
    # Solo se cambia dove scrive o diventa speculare: un job già sovrapposto deve restare modificabile.
    if any(data.get(k) is not None and data[k] != getattr(job, k) for k in ("source_paths", "dest_base_path")) or (
        data.get("delete_on_dest") and not job.delete_on_dest
    ):
        dest = db.query(FileEndpoint).filter(FileEndpoint.id == job.dest_endpoint_id).first()
        try:
            if dest:
                controlla_sovrapposte(db, dest, job.resolved_engine, data.get("dest_base_path") or job.dest_base_path,
                                      data.get("source_paths") or job.source_paths or [], escluso=job.id)
        except ValueError as exc:
            db.rollback()
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    for key, value in data.items():
        setattr(job, key, value)
    job.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(job)
    if job.schedule and job.is_active:
        scheduler_service.update_nas_sync_schedule(job.id, job.schedule)
    else:
        scheduler_service.remove_nas_sync_schedule(job.id)
    if origine_cambiata and job.resolved_engine == "direct_rsync":
        asyncio.create_task(refresh_job_du_catalog(job.id))
    return _job_out(db, job)


@router.delete("/{job_id}")
def delete_job(job_id: int, db: Session = Depends(get_db), _user: User = Depends(require_operator)):
    job = db.query(NasSyncJob).filter(NasSyncJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job non trovato")
    scheduler_service.remove_nas_sync_schedule(job.id)
    db.delete(job)
    db.commit()
    return {"ok": True}


@router.post("/{job_id}/run")
async def run_job(
    job_id: int,
    fresh: bool = Query(False, description="Ignora checkpoint e riparti da capo"),
    db: Session = Depends(get_db),
    _user: User = Depends(require_operator),
):
    job = db.query(NasSyncJob).filter(NasSyncJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job non trovato")
    # Conta solo la corsa viva: uno stato «running» rimasto nel database impediva il rilancio.
    if is_job_busy(job_id):
        raise HTTPException(status_code=409, detail="Job già in esecuzione o catalogo in aggiornamento")
    asyncio.create_task(execute_nas_sync_job(job_id, fresh=fresh))
    if fresh:
        message = "Esecuzione avviata da capo"
    elif job.current_status == "paused":
        message = "Ripresa esecuzione dal checkpoint"
    else:
        message = "Esecuzione avviata"
    return {"ok": True, "message": message}


@router.post("/{job_id}/stop")
async def stop_job(job_id: int, db: Session = Depends(get_db), _user: User = Depends(require_operator)):
    job = db.query(NasSyncJob).filter(NasSyncJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job non trovato")
    result = await stop_nas_sync_job(job_id)
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result.get("message", "Job non in esecuzione"))
    return result


@router.post("/{job_id}/toggle", response_model=NasSyncJobOut)
def toggle_job(job_id: int, db: Session = Depends(get_db), _user: User = Depends(require_operator)):
    job = db.query(NasSyncJob).filter(NasSyncJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job non trovato")
    job.is_active = not job.is_active
    db.commit()
    db.refresh(job)
    if job.is_active and job.schedule:
        scheduler_service.update_nas_sync_schedule(job.id, job.schedule)
    else:
        scheduler_service.remove_nas_sync_schedule(job.id)
    return _job_out(db, job)


@router.post("/{job_id}/refresh-catalog")
async def refresh_catalog(job_id: int, db: Session = Depends(get_db), _user: User = Depends(require_operator)):
    job = db.query(NasSyncJob).filter(NasSyncJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job non trovato")
    if is_job_busy(job_id):
        raise HTTPException(status_code=409, detail="Replica o catalogo già in corso")
    source = db.query(FileEndpoint).filter(FileEndpoint.id == job.source_endpoint_id).first()
    if not source:
        raise HTTPException(status_code=400, detail="Endpoint sorgente mancante")
    caps = resolve_capabilities(source)
    if not caps["rsync_source"]:
        raise HTTPException(
            status_code=400,
            detail="Il catalogo du richiede SSH sulla sorgente (non disponibile per questo endpoint)",
        )
    asyncio.create_task(refresh_job_du_catalog(job_id))
    return {"ok": True, "message": "Aggiornamento catalogo du avviato"}


@router.post("/{job_id}/preflight")
async def preflight(job_id: int, db: Session = Depends(get_db), _user: User = Depends(require_operator)):
    job = db.query(NasSyncJob).filter(NasSyncJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job non trovato")
    source = db.query(FileEndpoint).filter(FileEndpoint.id == job.source_endpoint_id).first()
    dest = db.query(FileEndpoint).filter(FileEndpoint.id == job.dest_endpoint_id).first()
    if not source or not dest:
        raise HTTPException(status_code=400, detail="Endpoint mancante")
    return await run_preflight(job, source, dest)


@router.get("/{job_id}/logs")
def job_logs(job_id: int, db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    logs = (
        db.query(JobLog)
        .filter(JobLog.job_type == "nas_sync", JobLog.job_id == job_id)
        .order_by(JobLog.id.desc())
        .limit(50)
        .all()
    )
    return [
        {
            "id": log.id,
            "status": log.status,
            "message": log.message,
            "output": log.output,
            "error": log.error,
            "duration": log.duration,
            "transferred": log.transferred,
            "created_at": log.started_at,
            "completed_at": log.completed_at,
        }
        for log in logs
    ]


@router.get("/{job_id}/progress")
def job_progress(job_id: int, _user: User = Depends(get_current_user)):
    prog = get_job_progress(job_id)
    if prog:
        return prog
    cat = get_catalog_progress(job_id)
    if cat:
        return cat
    return {"status": "idle"}


@router.get("/{job_id}/ripristino")
def stato_ripristino(job_id: int, _user: User = Depends(get_current_user)):
    from services.nas_sync import ripristino

    return ripristino.stato(job_id)


@router.post("/{job_id}/ripristino")
async def avvia_ripristino(
    job_id: int, body: dict, db: Session = Depends(get_db), _user: User = Depends(require_operator)
):
    """Riporta una cartella dal bucket S3 a un NAS: copia soltanto, non cancella niente."""
    from datetime import datetime as _dt

    from services.nas_sync import ripristino

    job = db.query(NasSyncJob).filter(NasSyncJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job non trovato")
    if is_job_busy(job_id) or ripristino.in_corso(job_id):
        raise HTTPException(status_code=409, detail="Replica o ripristino già in corso")
    bucket_ep = db.query(FileEndpoint).filter(FileEndpoint.id == job.dest_endpoint_id).first()
    nas = db.query(FileEndpoint).filter(FileEndpoint.id == body.get("endpoint_id")).first()
    if not bucket_ep or not nas:
        raise HTTPException(status_code=400, detail="Endpoint del ripristino non trovato")
    alla_data = None
    if body.get("alla_data"):
        try:
            alla_data = _dt.fromisoformat(str(body["alla_data"]).replace("Z", "+00:00"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Data del ripristino non valida") from exc
        if alla_data.tzinfo is None:
            raise HTTPException(status_code=400, detail="Data del ripristino non valida")
    prova = bool(body.get("prova_a_vuoto"))
    try:
        cmd, cfg_path, descrizione = ripristino.prepara(
            job, bucket_ep, nas,
            cartella=str(body.get("cartella") or ""),
            sottocartella=str(body.get("sottocartella") or ""),
            file=str(body.get("file") or ""),
            dest_path=str(body.get("dest_path") or ""),
            alla_data=alla_data,
            prova_a_vuoto=prova,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    ripristino.avvia(job_id, cmd, cfg_path, descrizione, prova)
    return {"ok": True, "descrizione": descrizione}


def _bucket_del_job(db: Session, job_id: int):
    from services.file_replication.browser_factory import get_browser

    job = db.query(NasSyncJob).filter(NasSyncJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job non trovato")
    ep = db.query(FileEndpoint).filter(FileEndpoint.id == job.dest_endpoint_id).first()
    if not ep or ep.endpoint_type != FileEndpointType.S3:
        raise HTTPException(status_code=400, detail="Il job non scrive su un bucket S3")
    return job, get_browser(ep)


@router.get("/{job_id}/bucket")
async def sfoglia_bucket(
    job_id: int,
    cartella: str,
    sotto: str = "",
    continua: Optional[str] = None,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Cartelle e file che il job ha nel bucket, sotto una sua cartella. Sola lettura."""
    from services.nas_sync import ripristino

    job, browser = _bucket_del_job(db, job_id)
    try:
        prefisso = ripristino.percorso_nel_bucket(job, cartella, sotto)
        return await browser.elenca(prefisso, continua)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 — il motivo del servizio va a schermo
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/{job_id}/bucket/versioni")
async def versioni_nel_bucket(
    job_id: int,
    cartella: str,
    file: str,
    sotto: str = "",
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Le versioni che il bucket tiene di un file. Sola lettura."""
    from services.nas_sync import ripristino

    job, browser = _bucket_del_job(db, job_id)
    if not file or "/" in file:
        raise HTTPException(status_code=400, detail="Nome del file non valido")
    try:
        chiave = ripristino.percorso_nel_bucket(job, cartella, sotto) + "/" + file
        return await browser.versioni_file(chiave)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/{job_id}/ripristino/ferma")
def ferma_ripristino(job_id: int, _user: User = Depends(require_operator)):
    from services.nas_sync import ripristino

    ripristino.ferma(job_id)
    return {"ok": True}
