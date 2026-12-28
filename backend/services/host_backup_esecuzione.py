"""Corsa di un job di backup della configurazione di un host.

Una sola per il comando dalla pagina e per lo scheduler (28/12/2026): prima
erano due copie, e quella a mano contava due errori per un solo fallimento,
quella dello scheduler mandava due avvisi per la stessa corsa.
"""

import logging
from datetime import datetime
from typing import Dict, Optional

from sqlalchemy.orm import Session

from database import HostBackupJob, JobLog, Node
from services.host_backup_service import (
    ElencoNonLetto, host_backup_service, notify_host_backup_result,
)

logger = logging.getLogger(__name__)


def _cartella(job: HostBackupJob) -> str:
    return (job.dest_path or "").rstrip("/")


def job_che_ferma_la_pulizia(db: Session, job: HostBackupJob) -> Optional[HostBackupJob]:
    """Il job (questo, o un altro sulla stessa cartella dello stesso nodo) la cui
    conservazione non è ancora stata confermata. Gli archivi non dicono di quale
    job sono: basta un job in attesa perché quella cartella non si tocchi."""
    if not job.conservazione_confermata:
        return job
    for altro in db.query(HostBackupJob).filter(HostBackupJob.node_id == job.node_id).all():
        if altro.id != job.id and _cartella(altro) == _cartella(job) and not altro.conservazione_confermata:
            return altro
    return None


async def _conserva(db: Session, job: HostBackupJob, collegamento: Dict, node: Node, primo: bool) -> Dict:
    """Toglie gli archivi vecchi, o dice quanti ne toglierebbe se manca la conferma."""
    dove = dict(collegamento, backup_path=job.dest_path, keep_last=job.keep_last, node_name=node.name)
    try:
        piano = await host_backup_service.piano_conservazione(**dove)
    except ElencoNonLetto as e:
        return {"errors": [str(e)], "deleted_count": 0}
    # Alla prima corsa un job ne trova al massimo uno di troppo se la cartella
    # era in ordine: se sono di più sono archivi di prima, e si chiede.
    if primo and job.conservazione_confermata and len(piano["da_togliere"]) > 1:
        job.conservazione_confermata = False
    fermo = job_che_ferma_la_pulizia(db, job)
    if fermo is not None:
        return {
            "errors": [], "deleted_count": 0,
            "in_attesa": len(piano["da_togliere"]), "in_attesa_job": fermo.name,
        }
    return await host_backup_service.apply_retention(**dove)


async def esegui_job(
    db: Session,
    job: HostBackupJob,
    node: Node,
    *,
    triggered_by: Optional[int] = None,
    is_scheduled: bool = False,
) -> Dict:
    """Esegue il job, scrive registro e stato, avvisa. Non solleva: un errore
    torna come `{"success": False, "error": …}`."""
    collegamento = dict(
        hostname=node.hostname, port=node.ssh_port,
        username=node.ssh_user, key_path=node.ssh_key_path,
    )
    inizio = datetime.utcnow()
    primo = job.last_backup_time is None
    log = JobLog(
        job_type="host_backup", job_id=job.id, node_name=node.name, dataset="config",
        status="running", message=f"Avvio backup configurazione su {node.name}",
        triggered_by=triggered_by,
    )
    db.add(log)
    job.current_status = "running"
    job.run_count = (job.run_count or 0) + 1
    db.commit()

    host_type = "unknown"
    conservazione: Dict = {}
    try:
        host_type = await host_backup_service.detect_host_type(**collegamento)
        log.dataset = f"config-{host_type}"
        result = await host_backup_service.create_host_backup(
            **collegamento, host_type=host_type, dest_path=job.dest_path,
            compress=job.compress, encrypt=job.encrypt,
            encrypt_password=job.encrypt_password, node_name=node.name,
        )
    except Exception as e:  # noqa: BLE001 — la corsa va chiusa comunque
        logger.error("Backup host %s (%s): %s", job.name, node.name, e)
        result = {"success": False, "error": str(getattr(e, "detail", None) or e)[:1000]}

    # Si pulisce solo dopo un archivio buono: con un backup fallito i vecchi
    # sono gli unici che restano.
    if result["success"]:
        try:
            conservazione = await _conserva(db, job, collegamento, node, primo)
        except Exception as e:  # noqa: BLE001 — l'archivio c'è: la pulizia mancata si dice, non fa fallire
            logger.error("Conservazione del backup host %s (%s): %s", job.name, node.name, e)
            conservazione = {"errors": [str(getattr(e, "detail", None) or e)[:200]]}

    fine = datetime.utcnow()
    durata = int((fine - inizio).total_seconds())
    esito = "success" if result["success"] else "failed"
    job.current_status = "completed" if result["success"] else "failed"
    job.last_status = esito
    job.last_run = fine
    job.last_duration = durata
    log.status = esito
    log.completed_at = fine
    log.duration = durata
    note = ""
    if result["success"]:
        note = (
            host_backup_service.frase_posizione(result.get("solo_sul_nodo"), node.name)
            + host_backup_service.frase_conservazione(conservazione)
        )
        job.last_backup_time = fine
        job.last_backup_file = result.get("backup_file")
        job.last_backup_size = result.get("size", 0)
        job.last_solo_sul_nodo = result.get("solo_sul_nodo")
        job.last_error = None
        log.message = f"Backup {host_type.upper()} completato: {result['backup_name']} ({result['size_human']}){note}"
    else:
        job.last_error = result.get("error")
        job.error_count = (job.error_count or 0) + 1
        log.error = result.get("error")
        log.message = f"Backup {host_type.upper()} fallito"
    db.commit()

    await notify_host_backup_result(
        job, node, status=esito, duration=durata,
        backup_name=result.get("backup_name"), size_human=result.get("size_human"),
        error=result.get("error"), is_scheduled=is_scheduled, note=note,
    )
    return {**result, "host_type": host_type, "conservazione": conservazione}
