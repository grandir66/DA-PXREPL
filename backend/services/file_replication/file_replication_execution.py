"""Esecuzione job replica file."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import tempfile
from collections import deque
from datetime import datetime
from types import SimpleNamespace
from typing import Optional

from database import FileEndpoint, FileEndpointType, FileReplicationJob, JobLog, SessionLocal
from services.file_replication.endpoint_crypto import decrypt_password
from services.file_replication.exclude_presets import (
    build_rclone_filter_lines,
    build_rsync_exclude_lines,
)
from services.file_replication.file_sync_service import build_sync_plan
from services.file_replication.file_replication_notifications import notify_file_replication_result
from services.file_replication.file_replication_report import (
    build_file_replication_report,
    report_transferred_human,
)
from services.file_replication.rclone_sync import (
    AVVISO_VUOTA,
    format_rclone_progress_summary,
    merge_rclone_progress,
    parse_rclone_progress,
    preflight_rclone,
    rclone_sync_synology_to_qnap,
    summarize_rclone_output,
)
from services.file_replication.rsync_processo import esegui_rsync
from services.scrittura_db import scrivi
from services.size_utils import parse_transfer_size_to_bytes

logger = logging.getLogger(__name__)

_RE_FERMATE = re.compile(r"Deletions stopped due to --max-delete limit \((\d+) skipped\)")
RSYNC_EXIT_FERMATE = 25

_running: set[int] = set()
_progress: dict[int, dict] = {}


def _preflight_rsync_tools(source: FileEndpoint, dest: FileEndpoint) -> None:
    if not shutil.which("rsync"):
        raise RuntimeError(
            "rsync non installato sul server dapx. Installare con: apt install rsync openssh-client"
        )

    def _needs_sshpass(ep: FileEndpoint) -> bool:
        if ep.ssh_key_path:
            return False
        return bool(decrypt_password(ep.password_enc or ""))

    if _needs_sshpass(source) or _needs_sshpass(dest):
        if not shutil.which("sshpass"):
            raise RuntimeError(
                "sshpass non installato sul server dapx (password SSH sugli endpoint). "
                "Installare con: apt install sshpass"
            )


def _write_failure_log(
    db,
    *,
    job_id: int,
    log_row: Optional[JobLog],
    job: Optional[FileReplicationJob],
    dest: Optional[FileEndpoint],
    error: str,
    duration: int,
) -> None:
    if log_row:
        log_row.status = "failed"
        log_row.error = error
        log_row.duration = duration
        log_row.completed_at = datetime.utcnow()
        return
    if not job:
        return
    db.add(
        JobLog(
            job_type="file_replication",
            job_id=job_id,
            node_name=dest.name if dest else None,
            dataset=job.dest_staging_path,
            status="failed",
            message=f"Replica fallita: {job.name}",
            error=error,
            duration=duration,
            completed_at=datetime.utcnow(),
        )
    )


def is_job_running(job_id: int) -> bool:
    return job_id in _running


def reconcile_stale_running_jobs() -> int:
    """All'avvio backend: job file_replication con current_status='running' nel DB ma
    senza run in memoria (es. servizio riavviato durante un run) → li segna 'failed'.
    Senza questo, un job interrotto resta 'running' per sempre e l'UI non mostra dati."""
    db = SessionLocal()
    reset = 0
    try:
        jobs = db.query(FileReplicationJob).filter(FileReplicationJob.current_status == "running").all()
        for job in jobs:
            if job.id not in _running:
                job.current_status = "failed"
                # La corsa interrotta è l'ultima: lasciare «success» nascondeva il guasto.
                job.last_run_status = "failed"
                for riga in db.query(JobLog).filter(
                    JobLog.job_type == "file_replication",
                    JobLog.job_id == job.id,
                    JobLog.status == "started",
                ).all():
                    riga.status = "failed"
                    riga.error = "Corsa interrotta: il servizio si è riavviato prima della fine"
                    riga.completed_at = datetime.utcnow()
                reset += 1
        if reset:
            db.commit()
    finally:
        db.close()
    return reset


def get_job_progress(job_id: int) -> Optional[dict]:
    return _progress.get(job_id)


async def _avvisa(**dati) -> None:
    """L'avviso non cambia l'esito di una corsa già scritta."""
    try:
        await notify_file_replication_result(**dati)
    except Exception as exc:  # noqa: BLE001
        logger.error("FileReplicationJob %s: avviso non mandato: %s", dati["job"].id, exc, exc_info=True)


async def execute_file_replication_job(job_id: int, *, triggered_by: str = "manual") -> None:
    if job_id in _running:
        logger.warning("FileReplicationJob %s già in esecuzione", job_id)
        return

    _running.add(job_id)
    _progress[job_id] = {
        "status": "running",
        "transferred_human": "0 B",
        "files_copied": 0,
        "files_skipped": 0,
        "files_done": 0,
    }
    db = SessionLocal()
    log_row: Optional[JobLog] = None
    started = datetime.utcnow()
    exclude_path: Optional[str] = None
    filter_path: Optional[str] = None
    staging_dir: Optional[str] = None
    source: Optional[FileEndpoint] = None
    dest: Optional[FileEndpoint] = None

    try:
        job = db.query(FileReplicationJob).filter(FileReplicationJob.id == job_id).first()
        if not job:
            logger.error("FileReplicationJob %s non trovato", job_id)
            return

        source = db.query(FileEndpoint).filter(FileEndpoint.id == job.source_endpoint_id).first()
        dest = db.query(FileEndpoint).filter(FileEndpoint.id == job.dest_endpoint_id).first()
        if not source or not dest:
            raise RuntimeError("Endpoint sorgente o destinazione mancante")
        if dest.endpoint_type != FileEndpointType.QNAP:
            raise RuntimeError("La destinazione deve essere un endpoint QNAP")

        _preflight_rsync_tools(source, dest)
        if (
            source.endpoint_type == FileEndpointType.SYNOLOGY
            and dest.endpoint_type == FileEndpointType.QNAP
        ):
            preflight_rclone()

        def _scrivi_avvio() -> None:
            nonlocal log_row
            job.current_status = "running"
            log_row = JobLog(
                job_type="file_replication",
                job_id=job.id,
                node_name=dest.name,
                dataset=job.dest_staging_path,
                status="started",
                message=f"Avvio replica file: {job.name}",
                trigger_source=triggered_by,
            )
            db.add(log_row)

        try:
            await scrivi(db, _scrivi_avvio, cosa=f"FileReplicationJob {job_id}: avvio")
        except Exception:
            log_row = None  # mai arrivata nel database: il fallimento ne crea una sua
            raise

        exclude_lines = build_rsync_exclude_lines(
            job.exclude_presets or [], job.exclude_patterns or []
        )
        filter_lines = build_rclone_filter_lines(
            job.exclude_presets or [], job.exclude_patterns or []
        )
        fd, exclude_path = tempfile.mkstemp(prefix="dapx-fr-exclude-", suffix=".txt")
        with os.fdopen(fd, "w") as fh:
            fh.write("\n".join(exclude_lines) + "\n")

        fd2, filter_path = tempfile.mkstemp(prefix="dapx-fr-rclone-filter-", suffix=".txt")
        with os.fdopen(fd2, "w") as fh:
            fh.write("\n".join(filter_lines) + "\n")

        staging_dir = tempfile.mkdtemp(prefix=f"dapx-fr-{job_id}-")
        sync_plan = build_sync_plan(
            job,
            source,
            dest,
            exclude_path,
            staging_dir,
            filter_file=filter_path,
        )
        # P-12: memoria limitata su job lunghi/verbosi (il log finale prende
        # comunque solo la coda). deque supporta append/extend/join.
        combined_stdout: "deque[str]" = deque(maxlen=20000)
        combined_stderr: "deque[str]" = deque(maxlen=20000)
        total_bytes = 0
        avvisi: list[str] = []

        async def _run_rsync(cmd: list[str], env_extra: dict | None = None) -> int:
            """Ritorna quante cancellazioni rsync ha lasciato indietro."""
            # Log solo argv senza password: SSHPASS resta in env, non in cmd.
            logger.info("FileReplicationJob %s rsync: %s", job_id, " ".join(cmd[:8]))
            run_env = None
            if env_extra:
                run_env = {**os.environ, **env_extra}

            def _su_avanzamento(prog: dict) -> None:
                nonlocal total_bytes
                if prog.get("bytes_transferred"):
                    total_bytes = max(total_bytes, prog["bytes_transferred"])
                _progress[job_id] = {
                    "status": "running",
                    "percent": prog.get("percent", _progress[job_id].get("percent")),
                    "bytes_transferred": total_bytes,
                    "speed": prog.get("speed"),
                }

            try:
                codice, righe = await esegui_rsync(cmd, env=run_env, su_avanzamento=_su_avanzamento)
            except FileNotFoundError as exc:
                missing = cmd[0] if cmd else "rsync"
                raise RuntimeError(
                    f"'{missing}' non trovato sul server dapx. "
                    "Installare con: apt install rsync openssh-client sshpass cifs-utils"
                ) from exc
            combined_stdout.extend(righe)
            if codice not in (0, RSYNC_EXIT_FERMATE):
                raise RuntimeError(f"rsync exit {codice}: " + "".join(righe)[-2000:])
            ferme = sum(int(m.group(1)) for m in map(_RE_FERMATE.search, righe) if m)
            return ferme or int(codice == RSYNC_EXIT_FERMATE)

        for step in sync_plan:
            if step["type"] == "rclone_sync":
                step_msg = f"rclone {step['src_path']}"
                rclone_state: dict = dict(_progress.get(job_id) or {})

                def _on_rclone_line(line: str, _msg: str = step_msg) -> None:
                    patch = parse_rclone_progress(line)
                    if not patch:
                        return
                    nonlocal rclone_state
                    rclone_state = merge_rclone_progress(rclone_state, patch)
                    _progress[job_id] = {
                        **rclone_state,
                        "status": "running",
                        "message": _msg,
                    }

                out, err = await rclone_sync_synology_to_qnap(
                    source,
                    dest,
                    step["src_path"],
                    step["dest_dir"],
                    delete_on_dest=bool(step.get("delete_on_dest")),
                    filter_file=step.get("filter_file"),
                    bandwidth_limit_kb=step.get("bandwidth_limit_kb"),
                    on_line=_on_rclone_line,
                    avvisi=avvisi,
                )
                combined_stdout.extend(out)
                combined_stderr.extend(err)
                step_summary = summarize_rclone_output(out)
                if step_summary:
                    rclone_state = merge_rclone_progress(rclone_state, step_summary)
                    _progress[job_id] = {
                        **rclone_state,
                        "status": "running",
                        "message": step_msg,
                    }
            elif step["type"] == "rsync":
                cmd = step["cmd"]
                passaggio = step.get("controlla_vuota")
                vuota = bool(passaggio) and not (os.path.isdir(passaggio) and os.listdir(passaggio))
                if vuota:
                    cmd = [*cmd[:-2], "--max-delete=0", *cmd[-2:]]
                ferme = await _run_rsync(cmd, step.get("env") or None)
                if vuota:
                    avvisi.append(AVVISO_VUOTA.format(step["src_path"]))
                elif ferme:
                    avvisi.append(
                        f"Copia speculare di «{step['src_path']}»: {ferme} voci in più sulla copia NON cancellate, "
                        "perché sono troppe in una volta"
                    )

        duration = int((datetime.utcnow() - started).total_seconds())
        final_progress = dict(_progress.get(job_id) or {})
        progress_summary = format_rclone_progress_summary(final_progress)
        esito = "warning" if avvisi else "success"
        if avvisi:
            progress_summary = "; ".join(avvisi) + (f" — {progress_summary}" if progress_summary else "")
            final_progress["summary"] = progress_summary
        if not total_bytes and final_progress.get("transferred_human"):
            total_bytes = parse_transfer_size_to_bytes(final_progress["transferred_human"])
        transferred_label = report_transferred_human(final_progress, total_bytes)
        files_copied = int(final_progress.get("files_copied") or final_progress.get("files_done") or 0)
        report_text = build_file_replication_report(
            job=job,
            source=source,
            dest=dest,
            duration_sec=duration,
            progress={**final_progress, "summary": progress_summary},
            total_bytes=total_bytes,
        )

        fine = datetime.utcnow()

        def _scrivi_esito() -> None:
            # Job e registro nello stesso commit: o tutti e due o nessuno.
            job.last_run_at = fine
            job.last_run_status = esito
            job.last_run_duration_sec = duration
            job.last_bytes_transferred = total_bytes
            job.last_files_transferred = files_copied
            job.current_status = "idle"
            log_row.status = esito
            log_row.message = report_text.split("\n")[0] if report_text else f"Replica completata in {duration}s"
            if progress_summary:
                log_row.message = f"Replica completata in {duration}s — {progress_summary}"
            log_row.output = report_text + "\n\n--- rclone/rsync ---\n" + "".join(combined_stdout)[-45000:]
            log_row.duration = duration
            log_row.transferred = transferred_label
            log_row.completed_at = fine

        await scrivi(db, _scrivi_esito, cosa=f"FileReplicationJob {job_id}: esito")

        _progress[job_id] = {
            **final_progress,
            "status": "success",
            "summary": progress_summary,
            "report": report_text,
            "warnings": avvisi,
        }

        await _avvisa(
            job=job,
            source=source,
            dest=dest,
            status=esito,
            error="; ".join(avvisi) or None,
            duration=duration,
            progress=final_progress,
            total_bytes=total_bytes,
            is_scheduled=bool(job.schedule),
        )

    except Exception as exc:
        logger.error("FileReplicationJob %s fallito: %s", job_id, exc, exc_info=True)
        # La sessione può essere in stato inconsistente dopo un flush fallito
        # (es. errore su INSERT): senza rollback la re-query sotto fallirebbe e
        # current_status resterebbe 'running' per sempre.
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        duration = int((datetime.utcnow() - started).total_seconds())
        err_text = str(exc)
        job = db.query(FileReplicationJob).filter(FileReplicationJob.id == job_id).first()
        fine = datetime.utcnow()

        def _scrivi_fallimento() -> None:
            if job:
                job.last_run_at = fine
                job.last_run_status = "failed"
                job.last_run_duration_sec = duration
                job.current_status = "failed"
            _write_failure_log(
                db,
                job_id=job_id,
                log_row=log_row,
                job=job,
                dest=dest,
                error=err_text,
                duration=duration,
            )
            if log_row and job and source and dest:
                log_row.output = err_text

        _progress[job_id] = {"status": "failed", "error": err_text}
        try:
            await scrivi(db, _scrivi_fallimento, cosa=f"FileReplicationJob {job_id}: fallimento")
        except Exception as exc_db:  # noqa: BLE001 — l'avviso deve partire lo stesso
            logger.error("FileReplicationJob %s: fallimento non scritto nel database: %s", job_id, exc_db)
            db.rollback()
        if job:
            manca = SimpleNamespace(name="endpoint mancante", host="—")
            await _avvisa(
                job=job,
                source=source or manca,
                dest=dest or manca,
                status="failed",
                duration=duration,
                error=err_text,
                is_scheduled=bool(job.schedule),
            )
    finally:
        if exclude_path and os.path.exists(exclude_path):
            try:
                os.unlink(exclude_path)
            except OSError:
                pass
        if filter_path and os.path.exists(filter_path):
            try:
                os.unlink(filter_path)
            except OSError:
                pass
        if staging_dir and os.path.isdir(staging_dir):
            shutil.rmtree(staging_dir, ignore_errors=True)
        _running.discard(job_id)
        db.close()
