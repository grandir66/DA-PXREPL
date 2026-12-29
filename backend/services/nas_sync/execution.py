"""Orchestratore esecuzione job Repliche dati: engine-agnostico, stato, pausa, log."""

from __future__ import annotations

import logging
from datetime import datetime
from types import SimpleNamespace
from typing import Optional

from sqlalchemy.exc import OperationalError

from database import FileEndpoint, FileEndpointType, JobLog, SessionLocal
from services.file_replication.exclude_presets import (
    build_rclone_filter_lines,
    build_rsync_exclude_lines,
)
from services.file_replication.path_utils import sanitize_path
from services.nas_sync import attesa_s3
from services.nas_sync.capabilities import ENGINE_DIRECT, resolve_engine
from services.nas_sync.cartelle_sospette import frase as frase_sospette
from services.nas_sync.du_catalog import is_catalog_refresh_running
from services.nas_sync.engine_direct_rsync import (
    EngineCancelled,
    EngineError,
    StepResult,
    build_source_fs_path,
    kill_remote_rsync,
    run_direct_rsync,
)
from services.nas_sync.engine_rclone import run_rclone_step
from services.nas_sync.events import SyncEvent, apply_event, build_view, eta_human
from services.nas_sync.models import NasSyncJob
from services.nas_sync.notifications import notify_nas_sync_result
from services.nas_sync.resoconto import (
    cartelle_non_lette,
    componi,
    frase_breve,
    leggi_statistiche,
    manca_la_cartella,
    totali,
)
from services.nas_sync.state import (
    assign_run_state,
    cartelle_da_controllare,
    cartelle_gia_fatte,
    catalog_summary,
    clear_pause,
    folder_progress_fields,
    get_pause,
    get_run_state,
    mark_folder_done,
    pending_folders,
    reset_run_progress,
    save_pause,
    scarta_vecchie,
)
from services.scrittura_db import e_occupato, scrivi

logger = logging.getLogger(__name__)

_running: set[int] = set()
_cancel_requested: set[int] = set()
_processes: dict[int, list] = {}
_remote_pids: dict[int, tuple[int, int]] = {}  # job_id -> (source_endpoint_id, pid)
_progress: dict[int, dict] = {}


def is_job_running(job_id: int) -> bool:
    return job_id in _running


def is_job_busy(job_id: int) -> bool:
    return job_id in _running or is_catalog_refresh_running(job_id)


def get_job_progress(job_id: int) -> Optional[dict]:
    return _progress.get(job_id)


def chiudi_registri_interrotti(db, tipo: str, job_id: int) -> None:
    """Le righe di registro rimaste «started» dopo un riavvio: la corsa non c'è più."""
    for riga in db.query(JobLog).filter(
        JobLog.job_type == tipo, JobLog.job_id == job_id, JobLog.status == "started"
    ).all():
        riga.status = "failed"
        riga.error = "Corsa interrotta: il servizio si è riavviato prima della fine"
        riga.completed_at = datetime.utcnow()


def reconcile_stale_running_jobs() -> int:
    """All'avvio backend: job 'running' in DB senza run in memoria → paused."""
    db = SessionLocal()
    reset = 0
    try:
        jobs = db.query(NasSyncJob).filter(NasSyncJob.current_status == "running").all()
        for job in jobs:
            if job.id not in _running:
                job.current_status = "paused"
                job.last_run_status = "paused"
                chiudi_registri_interrotti(db, "nas_sync", job.id)
                reset += 1
        if reset:
            db.commit()
    finally:
        db.close()
    return reset


async def stop_nas_sync_job(job_id: int) -> dict:
    if job_id not in _running:
        return {"ok": False, "message": "Job non in esecuzione"}
    _cancel_requested.add(job_id)
    remote = _remote_pids.get(job_id)
    if remote:
        db = SessionLocal()
        try:
            source = db.query(FileEndpoint).filter(FileEndpoint.id == remote[0]).first()
            if source:
                await kill_remote_rsync(source, remote[1])
        finally:
            db.close()
    _progress[job_id] = {
        **(_progress.get(job_id) or {}),
        "status": "cancelling",
        "message": "Interruzione in corso…",
    }
    return {"ok": True, "message": "Interruzione richiesta"}


def _catalog_dir_names(run_state: dict, root: str) -> list[str]:
    entry = (run_state.get("catalog") or {}).get(root) or {}
    names: list[str] = []
    for folder in entry.get("folders") or []:
        name = folder.get("name") or (folder.get("path") or "").rsplit("/", 1)[-1]
        if name:
            names.append(name)
    return names


def _build_steps(job: NasSyncJob, run_state: dict) -> list[dict]:
    """Step: ensure root dest, poi per-cartella se c'è catalogo, poi root (file sciolti)."""
    steps: list[dict] = []
    for src_path in job.source_paths or []:
        root = sanitize_path(src_path)
        catalog_entry = (run_state.get("catalog") or {}).get(root)
        if catalog_entry is not None:
            # Crea prima la cartella destinazione della root (es. DATI/FTP_BACKUP/)
            # altrimenti gli step per-cartella falliscono su mkdir multi-livello.
            steps.append({
                "src_path": root,
                "root": root,
                "folder_path": None,
                "ensure_dest_only": True,
            })
            for folder in pending_folders(run_state, root):
                steps.append({
                    "src_path": folder["path"],
                    "root": root,
                    "folder_path": folder["path"],
                })
            # Sempre uno step root che esclude le cartelle già catalogate:
            # copre file sciolti e directory apparse dopo il du.
            steps.append({
                "src_path": root,
                "root": root,
                "folder_path": None,
                "exclude_dirs": _catalog_dir_names(run_state, root),
            })
        else:
            steps.append({"src_path": root, "root": root, "folder_path": None})
    return steps


def _step_exclude_lines(base: list[str], step: dict) -> list[str]:
    extra = list(base)
    for name in step.get("exclude_dirs") or []:
        # Esclude la directory di 1° livello (rsync e rclone accettano il nome).
        # Con la `/` iniziale: solo al primo livello. Senza, una sottocartella
        # con lo stesso nome dentro una cartella nuova veniva saltata (10/12/2026).
        extra.append(f"/{name}/")
        extra.append(f"/{name}")
    return extra


async def _run_engine_step(
    engine: str,
    job: NasSyncJob,
    source: FileEndpoint,
    dest: FileEndpoint,
    step: dict,
    exclude_lines: list[str],
    filter_file: str | None,
    on_event,
    job_id: int,
) -> StepResult:
    step_excludes = _step_exclude_lines(exclude_lines, step)
    ensure_dest_only = bool(step.get("ensure_dest_only"))
    if engine == ENGINE_DIRECT:
        result = await run_direct_rsync(
            source,
            dest,
            step["src_path"],
            (job.dest_base_path or "").strip(),
            exclude_lines=step_excludes,
            delete_on_dest=bool(job.delete_on_dest) and not ensure_dest_only,
            bandwidth_limit_kb=None if ensure_dest_only else job.bandwidth_limit_kb,
            on_event=on_event,
            cancel_check=lambda: job_id in _cancel_requested,
            process_registry=_processes[job_id],
            ensure_dest_only=ensure_dest_only,
        )
        if result.remote_pid:
            _remote_pids[job_id] = (source.id, result.remote_pid)
        return result
    if ensure_dest_only:
        return StepResult(output_lines=["[ensure-dest skipped for rclone]"], exit_code=0)
    return await run_rclone_step(
        source,
        dest,
        step["src_path"],
        job.dest_base_path or "",
        delete_on_dest=bool(job.delete_on_dest),
        size_only=bool(job.rclone_size_only),
        bandwidth_limit_kb=job.bandwidth_limit_kb,
        filter_file=filter_file,
        extra_excludes=list(step.get("exclude_dirs") or []),
        on_event=on_event,
        cancel_check=lambda: job_id in _cancel_requested,
        process_registry=_processes[job_id],
    )


async def _metti_in_attesa_s3(db, job, source, dest, log_row, err_text: str, duration: int) -> None:
    """S3 non risponde: il job aspetta e lo scheduler lo rilancia (attesa_s3.py)."""
    adesso = datetime.utcnow()
    run_state = attesa_s3.entra_o_prosegui(get_run_state(job), err_text, adesso)
    a = run_state[attesa_s3.CHIAVE]
    avvisare = attesa_s3.da_avvisare(run_state, adesso)
    if avvisare:
        run_state = attesa_s3.segna_avvisato(run_state)
    messaggio = (
        f"S3 non raggiungibile da {attesa_s3.durata_testo(a['dal'], adesso)}: "
        f"tentativo {a['tentativi']}, prossimo alle {a['prossimo'][11:16]} UTC"
    )

    def _scrivi_attesa() -> None:
        assign_run_state(job, run_state)
        job.last_run_at = adesso
        job.last_run_status = attesa_s3.STATO
        job.last_run_duration_sec = duration
        job.current_status = attesa_s3.STATO
        if log_row:
            log_row.status = attesa_s3.STATO
            log_row.message = messaggio
            log_row.error = err_text
            log_row.duration = duration
            log_row.completed_at = adesso

    await scrivi(db, _scrivi_attesa, cosa=f"NasSyncJob {job.id}: attesa di S3")
    logger.warning("NasSyncJob %s in attesa di S3: %s", job.id, messaggio)
    _progress[job.id] = {"status": attesa_s3.STATO, "message": messaggio, "error": err_text}
    if avvisare:
        await _avvisa(
            job, source, dest, status="failed", duration=duration,
            error=messaggio + ". La copia riprenderà da sola quando S3 torna raggiungibile.",
            is_scheduled=bool(job.schedule), forza=True,
        )


async def _avvisa(job, source, dest, **dati) -> None:
    """L'avviso non cambia l'esito di una corsa già scritta."""
    try:
        await notify_nas_sync_result(job, source, dest, **dati)
    except Exception as exc:  # noqa: BLE001
        logger.error("NasSyncJob %s: avviso non mandato: %s", job.id, exc, exc_info=True)


async def execute_nas_sync_job(job_id: int, *, fresh: bool = False, _engine_runner=None, triggered_by: str = "manual") -> None:
    if job_id in _running:
        logger.warning("NasSyncJob %s già in esecuzione", job_id)
        return
    _running.add(job_id)
    _cancel_requested.discard(job_id)
    _processes[job_id] = []
    _progress[job_id] = build_view({"status": "running", "phase": "starting"})
    started = datetime.utcnow()
    db = SessionLocal()
    log_row: Optional[JobLog] = None
    source: Optional[FileEndpoint] = None
    dest: Optional[FileEndpoint] = None
    current_step: dict = {}
    progress_state: dict = {}
    warnings: list[str] = []
    output_tail: list[str] = []
    filter_path: Optional[str] = None

    try:
        job = db.query(NasSyncJob).filter(NasSyncJob.id == job_id).first()
        if not job:
            logger.error("NasSyncJob %s non trovato", job_id)
            return
        source = db.query(FileEndpoint).filter(FileEndpoint.id == job.source_endpoint_id).first()
        dest = db.query(FileEndpoint).filter(FileEndpoint.id == job.dest_endpoint_id).first()
        if not source or not dest:
            raise RuntimeError("Endpoint sorgente o destinazione mancante")

        era_in_attesa = job.current_status == attesa_s3.STATO
        engine, reason = resolve_engine(job.sync_method or "auto", source, dest)

        def _scrivi_avvio() -> None:
            nonlocal log_row
            job.resolved_engine = engine
            job.current_status = "running"
            log_row = JobLog(
                job_type="nas_sync",
                job_id=job.id,
                node_name=dest.name,
                dataset=job.dest_base_path,
                status="started",
                message=f"Avvio replica dati: {job.name} [{engine}]",
                trigger_source=triggered_by,
            )
            db.add(log_row)

        try:
            await scrivi(db, _scrivi_avvio, cosa=f"NasSyncJob {job_id}: avvio")
        except Exception:
            log_row = None  # mai arrivata nel database: il fallimento ne crea una sua
            raise

        exclude_lines = build_rsync_exclude_lines(
            job.exclude_presets or [], job.exclude_patterns or []
        )
        if engine != ENGINE_DIRECT:
            import os
            import tempfile

            filter_lines = build_rclone_filter_lines(
                job.exclude_presets or [], job.exclude_patterns or []
            )
            fd, filter_path = tempfile.mkstemp(prefix="dapx-nas2-filter-", suffix=".txt")
            with os.fdopen(fd, "w") as fh:
                fh.write("\n".join(filter_lines) + "\n")

        run_state = get_run_state(job)
        prima = run_state
        # La corsa all'orario ricontrolla tutto: saltare le cartelle finite prima di un errore
        # lasciava vecchie quelle cambiate dopo, con esito «riuscita» (29/12/2026). Riprende solo
        # chi la lancia a mano, o l'attesa di S3 che è la stessa corsa che continua.
        if fresh or (triggered_by == "scheduled" and not era_in_attesa):
            run_state = reset_run_progress(run_state)
        else:
            run_state = scarta_vecchie(run_state, started)
        riprese = cartelle_gia_fatte(run_state)
        if run_state != prima:
            await scrivi(db, lambda: assign_run_state(job, run_state), cosa=f"NasSyncJob {job_id}: ripartenza")
        run_state = clear_pause(run_state)

        def on_event(ev: SyncEvent) -> None:
            nonlocal progress_state
            progress_state = apply_event(progress_state, ev)
            view = build_view(progress_state)
            view["status"] = "running"
            view.update(catalog_summary(run_state))
            folder_fields = folder_progress_fields(
                run_state,
                current_step.get("folder_path"),
                step_percent=progress_state.get("percent"),
                step_eta_seconds=progress_state.get("eta_seconds"),
                activity=(
                    "ensure"
                    if current_step.get("ensure_dest_only")
                    else (
                        "root_loose"
                        if current_step.get("folder_path") is None
                        and current_step.get("exclude_dirs") is not None
                        else None
                    )
                ),
            )
            view.update(folder_fields)
            if current_step.get("ensure_dest_only"):
                view["folder_activity_label"] = "Preparazione path destinazione…"
                view["phase_label"] = "Preparazione destinazione"
            # Alias UI (formatFileReplProgress legge eta / percent stringa)
            if folder_fields.get("percent"):
                view["percent"] = folder_fields["percent"]
            elif view.get("progress_percent"):
                view["percent"] = view["progress_percent"]
            eta_overall = folder_fields.get("eta_seconds_overall")
            if eta_overall:
                human = eta_human(int(eta_overall))
                if human:
                    view["eta_human"] = human
                    view["eta"] = human
            elif view.get("eta_human"):
                view["eta"] = view["eta_human"]
            if current_step.get("folder_path") and not view.get("current_folder_path"):
                view["current_folder_path"] = current_step["folder_path"]
                view["current_folder_name"] = current_step["folder_path"].rsplit("/", 1)[-1]
            _progress[job_id] = view

        steps = _build_steps(job, run_state)
        passi_resoconto: list[dict] = []
        radici_sparite: list[str] = []
        radici_vuote: list[str] = []
        cancellazioni_ferme = 0
        # Vista iniziale con catalogo (ETA/% più accurati dopo il du)
        _progress[job_id] = {
            **build_view({"status": "running", "phase": "starting"}),
            "status": "running",
            **catalog_summary(run_state),
            **folder_progress_fields(run_state, activity="ensure"),
            "folder_activity_label": "Avvio replica…",
        }
        for step in steps:
            if step["root"] in radici_sparite:
                continue
            current_step.clear()
            current_step.update(step)
            step_activity = (
                "ensure"
                if step.get("ensure_dest_only")
                else (
                    "root_loose"
                    if step.get("folder_path") is None and step.get("exclude_dirs") is not None
                    else None
                )
            )
            _progress[job_id] = {
                **(_progress.get(job_id) or {}),
                **folder_progress_fields(
                    run_state, step.get("folder_path"), activity=step_activity,
                ),
                "status": "running",
            }
            if step.get("ensure_dest_only"):
                _progress[job_id]["folder_activity_label"] = "Preparazione path destinazione…"
            if job_id in _cancel_requested:
                raise EngineCancelled("Interrotto dall'utente")
            if _engine_runner is not None:
                result = await _engine_runner(
                    {"engine": engine, "src_path": step["src_path"],
                     "folder_path": step["folder_path"],
                     "dest_subpath": job.dest_base_path or "",
                     "exclude_dirs": step.get("exclude_dirs") or []}
                )
            else:
                result = await _run_engine_step(
                    engine, job, source, dest, step, exclude_lines, filter_path,
                    on_event, job_id,
                )
            warnings.extend(result.warnings)
            output_tail.extend(result.output_lines[-200:])
            cancellazioni_ferme += int(getattr(result, "cancellazioni_ferme", 0) or 0)
            if step["folder_path"] is None:
                problemi = list(getattr(result, "problem_lines", None) or [])
                if manca_la_cartella(problemi, {step["root"], build_source_fs_path(source, step["root"])}):
                    radici_sparite.append(step["root"])
                    continue
                if getattr(result, "origine_vuota", False):
                    radici_vuote.append(step["root"])
            if not step.get("ensure_dest_only"):
                passi_resoconto.append({
                    "etichetta": (
                        step["folder_path"]
                        or f"{step['root']} (file sciolti e cartelle nuove)"
                    ),
                    "statistiche": leggi_statistiche(getattr(result, "stats_lines", None) or []),
                    "problemi": list(getattr(result, "problem_lines", None) or []),
                })
            if step["folder_path"]:
                run_state = mark_folder_done(run_state, step["root"], step["folder_path"])
                try:
                    await scrivi(db, lambda: assign_run_state(job, run_state), cosa=f"NasSyncJob {job_id}: avanzamento")
                except OperationalError as exc:
                    # Il punto di ripresa è un di più: la copia va avanti.
                    if not e_occupato(exc):
                        raise
                    logger.warning("NasSyncJob %s: punto di ripresa non scritto, database occupato", job_id)
                _progress[job_id] = {
                    **(_progress.get(job_id) or {}),
                    **folder_progress_fields(run_state),
                    "status": "running",
                }

        duration = int((datetime.utcnow() - started).total_seconds())
        final_view = build_view(progress_state)
        tot = totali(passi_resoconto)
        # Cartelle intere non lette: la corsa non è «riuscita» (11/12/2026).
        # Così anche se il catalogo du le ha trovate illeggibili (28/12/2026).
        sospette = cartelle_da_controllare(run_state)
        illeggibili = [f for f in sospette if f.get("illeggibile")]
        note: list[str] = []
        if radici_sparite:
            note.append(f"Cartelle scelte che non ci sono più sull'origine, NON copiate: {', '.join(radici_sparite)}")
        if radici_vuote:
            note.append(f"Cartelle scelte vuote sull'origine: {', '.join(radici_vuote)}. Volume non montato? "
                        "Sulla copia non è stato cancellato niente")
        if cancellazioni_ferme:
            note.append(f"Copia speculare: {cancellazioni_ferme} voci in più sulla copia NON cancellate, "
                        "perché l'origine è vuota o sono troppe in una volta")
        if tot["in_errore"]:
            note.append(f"{tot['in_errore']} file non copiati: l'elenco è nel registro della corsa")
        avvisi_corsa = bool(note)
        if riprese:
            note.append(f"Ripresa: {riprese} cartelle finite poco prima, non ricontrollate")
        if radici_sparite:
            esito = "failed"
        else:
            esito = "warning" if tot["non_lette"] or illeggibili or avvisi_corsa else "success"
        errore_corsa = note[0] if radici_sparite else None
        run_state = reset_run_progress(run_state)
        run_state, attesa_finita = attesa_s3.esci(run_state)
        summary = frase_breve(passi_resoconto, int(progress_state.get("files_copied") or 0))
        if warnings and not tot["saltati"]:
            summary += " — con avvisi"
        if illeggibili and not tot["non_lette"]:
            summary = f"ATTENZIONE: {len(illeggibili)} cartelle illeggibili nel catalogo du — {summary}"
        if note:
            summary = "; ".join(note) + " — " + summary
        testo = componi(
            nome_job=job.name,
            origine=source.name or source.host,
            destinazione=f"{dest.name or dest.host} {job.dest_base_path or ''}".strip(),
            percorsi=list(job.source_paths or []),
            durata_sec=duration,
            passi=passi_resoconto,
            esclusioni=list(exclude_lines),
            nuovi=int(progress_state.get("files_new") or 0),
            aggiornati=int(progress_state.get("files_replaced") or 0),
            cancellati=int(progress_state.get("files_deleted") or 0),
            note=note,
            fallita=bool(radici_sparite),
        )[:45000]
        fine = datetime.utcnow()

        def _scrivi_esito() -> None:
            # Job e registro nello stesso commit: o tutti e due o nessuno.
            job.last_run_at = fine
            job.last_run_status = esito
            job.last_run_duration_sec = duration
            job.last_bytes_transferred = (
                tot["byte_copiati"] if tot["con_numeri"] else int(progress_state.get("bytes_done") or 0)
            )
            job.last_files_transferred = (
                tot["copiati"] if tot["con_numeri"] else int(progress_state.get("files_copied") or 0)
            )
            job.current_status = "failed" if errore_corsa else "idle"
            assign_run_state(job, run_state)
            log_row.status = esito
            log_row.message = summary
            log_row.error = errore_corsa
            log_row.output = testo
            log_row.duration = duration
            log_row.completed_at = fine

        await scrivi(db, _scrivi_esito, cosa=f"NasSyncJob {job_id}: esito")

        elenco_non_lette: list[str] = list(note)
        if note:
            warnings.extend(note)
            final_view = {**final_view, "hint": note[0]}
        if tot["non_lette"]:
            avviso = (
                f"ATTENZIONE: {tot['non_lette']} cartelle non lette sull'origine, non copiate. "
                "Elenco nel registro della corsa."
            )
            warnings.append(avviso)
            final_view = {**final_view, "hint": avviso}
            chiuse = [c for c in cartelle_non_lette(passi_resoconto) if not c["assente"]]
            elenco_non_lette += [f"NON LETTA: {c['percorso']} — {c['motivo']}" for c in chiuse[:30]]
            if len(chiuse) > 30:
                elenco_non_lette.append(f"… e altre {len(chiuse) - 30}, nel registro della corsa")
        if sospette:
            avviso_cat = frase_sospette(sospette, source.username)
            warnings.append(avviso_cat)
            final_view = {**final_view, "hint": final_view.get("hint") or avviso_cat}
        _progress[job_id] = {**final_view, "status": "failed" if errore_corsa else "success", "warnings": warnings}
        if errore_corsa:
            _progress[job_id]["error"] = errore_corsa
        rientro = bool(attesa_finita and attesa_finita.get("avvisato"))
        if rientro:
            final_view = {
                **final_view,
                "hint": "S3 di nuovo raggiungibile dopo "
                + attesa_s3.durata_testo(attesa_finita["dal"], datetime.utcnow())
                + ": copia di nuovo in pari.",
            }
        if elenco_non_lette:
            # In testa: il testo della mail è tagliato a 4000 caratteri.
            final_view = {
                **final_view,
                "detail_lines": elenco_non_lette + list(final_view.get("detail_lines") or []),
            }
        await _avvisa(
            job, source, dest, status=esito, duration=duration,
            progress=final_view, error=errore_corsa, is_scheduled=bool(job.schedule), forza=rientro,
        )

    except EngineCancelled:
        duration = int((datetime.utcnow() - started).total_seconds())
        job = db.query(NasSyncJob).filter(NasSyncJob.id == job_id).first()
        fine = datetime.utcnow()

        def _scrivi_pausa() -> None:
            if job:
                assign_run_state(job, save_pause(
                    get_run_state(job),
                    current_step.get("root") or (job.source_paths or [""])[0],
                    current_step.get("folder_path"),
                    progress_state.get("last_file"),
                ))
                job.last_run_at = fine
                job.last_run_status = "paused"
                job.last_run_duration_sec = duration
                job.current_status = "paused"
            if log_row:
                log_row.status = "cancelled"
                log_row.message = "Replica messa in pausa dall'utente"
                log_row.duration = duration
                log_row.completed_at = fine

        try:
            await scrivi(db, _scrivi_pausa, cosa=f"NasSyncJob {job_id}: pausa")
        except Exception as exc_db:  # noqa: BLE001 — la corsa è comunque ferma
            logger.error("NasSyncJob %s: pausa non scritta nel database: %s", job_id, exc_db)
        _progress[job_id] = {
            **build_view(progress_state),
            "status": "paused",
            "message": "In pausa — riprendi dal checkpoint salvato",
        }
    except Exception as exc:  # noqa: BLE001 — qualunque errore chiude il run come failed
        logger.error("NasSyncJob %s fallito: %s", job_id, exc, exc_info=True)
        try:
            db.rollback()  # sessione inconsistente dopo un flush fallito → altrimenti resta 'running'
        except Exception:  # noqa: BLE001
            pass
        duration = int((datetime.utcnow() - started).total_seconds())
        err_text = str(exc)
        job = db.query(NasSyncJob).filter(NasSyncJob.id == job_id).first()
        if job and dest and dest.endpoint_type == FileEndpointType.S3 and attesa_s3.e_blocco_s3(err_text, dest.host):
            try:
                await _metti_in_attesa_s3(db, job, source, dest, log_row, err_text, duration)
                return
            except Exception as exc_db:  # noqa: BLE001 — attesa non scritta: si chiude come fallita, con l'avviso
                logger.error("NasSyncJob %s: attesa di S3 non scritta: %s", job_id, exc_db)
                db.rollback()
        fine = datetime.utcnow()

        def _scrivi_fallimento() -> None:
            if job:
                stato_corsa, _ = attesa_s3.esci(get_run_state(job))
                assign_run_state(job, stato_corsa)
                job.last_run_at = fine
                job.last_run_status = "failed"
                job.last_run_duration_sec = duration
                job.current_status = "failed"
            if log_row:
                log_row.status = "failed"
                log_row.error = err_text
                log_row.duration = duration
                log_row.completed_at = fine
            elif job:
                db.add(JobLog(
                    job_type="nas_sync", job_id=job_id,
                    node_name=dest.name if dest else None,
                    dataset=job.dest_base_path, status="failed",
                    message=f"Replica fallita: {job.name}", error=err_text,
                    duration=duration, completed_at=fine,
                ))

        _progress[job_id] = {"status": "failed", "error": err_text}
        try:
            await scrivi(db, _scrivi_fallimento, cosa=f"NasSyncJob {job_id}: fallimento")
        except Exception as exc_db:  # noqa: BLE001 — l'avviso deve partire lo stesso
            logger.error("NasSyncJob %s: fallimento non scritto nel database: %s", job_id, exc_db)
            db.rollback()
            err_text += f"\n(Esito non scritto nel database: {exc_db})"
        if job:
            await _avvisa(
                job,
                source or SimpleNamespace(name="origine mancante"),
                dest or SimpleNamespace(name="destinazione mancante"),
                status="failed", duration=duration,
                error=err_text, is_scheduled=bool(job.schedule),
            )
    finally:
        import os as _os

        _cancel_requested.discard(job_id)
        _processes.pop(job_id, None)
        _remote_pids.pop(job_id, None)
        if filter_path:
            try:
                _os.unlink(filter_path)
            except OSError:
                pass
        _running.discard(job_id)
        db.close()
