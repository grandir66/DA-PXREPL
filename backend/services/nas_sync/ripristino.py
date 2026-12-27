"""Ripristino dal bucket S3 verso un NAS: sempre una copia, mai una cancellazione.

Si riporta una cartella di un job «rclone_s3» in una cartella scelta di un NAS
(via SMB), com'è adesso oppure com'era a una data. Il ripristino a una data
legge le versioni del bucket e vuole un rclone che conosca `--s3-version-at`
(il 1.60 dei pacchetti Debian non lo ha): se manca lo si dice, non si ripiega.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import subprocess
from datetime import datetime, timezone
from functools import lru_cache
from typing import Optional

from database import FileEndpoint, FileEndpointType, JobLog, SessionLocal
from services.file_replication.path_utils import parse_synology_share_path, sanitize_path
from services.file_replication.s3_client import bucket_valido
from services.nas_sync.capabilities import resolve_capabilities
from services.nas_sync.engine_direct_rsync import EngineCancelled
from services.nas_sync.engine_rclone import build_rclone_config, esegui_rclone
from services.nas_sync.events import SyncEvent
from services.nas_sync.models import NasSyncJob
from services.scrittura_db import scrivi

logger = logging.getLogger(__name__)

# Caratteri che in un filtro di rclone hanno un significato.
_RE_GLOB = re.compile(r"[\\*?\[\]{}]")

_stato: dict[int, dict] = {}
_ferma: set[int] = set()
_processi: dict[int, list] = {}


@lru_cache(maxsize=1)
def rclone_sa_la_data() -> bool:
    try:
        out = subprocess.run(
            ["rclone", "help", "flags"], capture_output=True, text=True, check=False, timeout=15
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return "--s3-version-at" in out


def in_corso(job_id: int) -> bool:
    return _stato.get(job_id, {}).get("status") == "running"


def stato(job_id: int) -> dict:
    return {**_stato.get(job_id, {"status": "idle"}), "a_data_disponibile": rclone_sa_la_data()}


def ferma(job_id: int) -> None:
    _ferma.add(job_id)


def _pulito(percorso: str) -> str:
    """Percorso relativo senza «..» né barre ai bordi; vuoto se non c'è."""
    testo = (percorso or "").strip().strip("/")
    return sanitize_path("/" + testo).strip("/") if testo else ""


def percorso_nel_bucket(job: NasSyncJob, cartella: str, sotto: str = "") -> str:
    """Chiave, dentro il bucket, di una cartella del job o di qualcosa che ci sta sotto."""
    if cartella not in (job.source_paths or []):
        raise ValueError("La cartella non è fra quelle del job")
    parti = [p for p in ((job.dest_base_path or "").strip("/"), cartella.strip("/"), _pulito(sotto)) if p]
    return "/".join(parti)


def prepara(
    job: NasSyncJob,
    bucket_ep: FileEndpoint,
    nas: FileEndpoint,
    *,
    cartella: str,
    sottocartella: str,
    dest_path: str,
    alla_data: Optional[datetime],
    prova_a_vuoto: bool,
    file: str = "",
) -> tuple[list[str], str, str]:
    """Controlla la richiesta e compone il comando. Solleva ValueError con una frase da mostrare."""
    if bucket_ep.endpoint_type != FileEndpointType.S3:
        raise ValueError("Il job non scrive su un bucket S3")
    if not resolve_capabilities(nas)["smb"]:
        raise ValueError("Il ripristino scrive via SMB: l'endpoint scelto non ha share SMB")
    if cartella not in (job.source_paths or []):
        raise ValueError("La cartella da ripristinare non è fra quelle del job")
    bucket = (bucket_ep.base_path or "").strip().strip("/")
    if not bucket_valido(bucket):
        raise ValueError("Endpoint S3 senza un nome di bucket valido")
    dest = _pulito(dest_path)
    if not dest:
        raise ValueError("Scegli la cartella del NAS in cui ripristinare")
    if alla_data is not None and not rclone_sa_la_data():
        raise ValueError(
            "Il ripristino a una data richiede un rclone più recente di quello installato sull'appliance"
        )

    da = f"{bucket}/" + percorso_nel_bucket(job, cartella, sottocartella)
    # Un file solo (Riccardo, 10/12/2026: «il restore di singoli file o di singole cartelle»).
    nome_file = (file or "").strip()
    if nome_file and ("/" in nome_file or nome_file in (".", "..")):
        raise ValueError("Nome del file da ripristinare non valido")
    share, sub = parse_synology_share_path("/" + dest)
    verso = f"{share}/{sub}" if sub else share

    # build_rclone_config dà i nomi «sorgente» al NAS e «destinazione» al bucket: qui si copia al contrario.
    cfg_path, nome_nas, nome_bucket = build_rclone_config(nas, bucket_ep)
    cmd = [
        "rclone", "copy", f"{nome_bucket}:{da}", f"{nome_nas}:{verso}",
        "--create-empty-src-dirs", "--modify-window", "2s",
        "--use-json-log", "--stats", "5s", "-v",
    ]
    if nome_file:
        # Un file solo si prende con un filtro sulla sua cartella, non con `copyto`:
        # con rclone 1.60 `copyto` di un file «a una data» non copia niente e non dà
        # errore (misurato il 10/12/2026 contro RustFS).
        cmd.extend(["--include", "/" + _RE_GLOB.sub(r"\\\g<0>", nome_file)])
    if alla_data is not None:
        quando = alla_data.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        cmd.extend(["--s3-version-at", quando])
    if prova_a_vuoto:
        cmd.append("--dry-run")
    return cmd, cfg_path, f"{da} → {nas.name}:{verso}"


async def esegui(job_id: int, cmd: list[str], cfg_path: str, descrizione: str, prova_a_vuoto: bool) -> None:
    _ferma.discard(job_id)
    _processi[job_id] = []
    vista = {
        "status": "running", "descrizione": descrizione, "prova_a_vuoto": prova_a_vuoto,
        "file": 0, "percent": None, "ultimo_file": None, "errore": None,
        "iniziato": datetime.utcnow().isoformat(),
    }
    _stato[job_id] = vista
    inizio = datetime.utcnow()
    db = SessionLocal()
    riga: Optional[JobLog] = None
    esito_riga: dict = {}

    def _scrivi_avvio() -> None:
        nonlocal riga
        riga = JobLog(
            job_type="nas_sync", job_id=job_id, dataset=descrizione, status="started",
            message=("Prova a vuoto del ripristino: " if prova_a_vuoto else "Ripristino dal bucket: ") + descrizione,
            trigger_source="manual",
        )
        db.add(riga)

    def _scrivi_esito() -> None:
        for campo, valore in esito_riga.items():
            setattr(riga, campo, valore)

    def su_evento(ev: SyncEvent) -> None:
        vista["file"] += (ev.files_new or 0) + (ev.files_replaced or 0)
        if ev.last_file:
            vista["ultimo_file"] = ev.last_file
        if ev.percent is not None:
            vista["percent"] = ev.percent

    try:
        await scrivi(db, _scrivi_avvio, cosa=f"Ripristino del job {job_id}: avvio")
        esito = await esegui_rclone(
            cmd, cfg_path, on_event=su_evento,
            cancel_check=lambda: job_id in _ferma, process_registry=_processi[job_id],
        )
        vista["status"] = "success"
        esito_riga["status"] = "success"
        esito_riga["message"] = (
            ("Prova a vuoto: " if prova_a_vuoto else "Ripristino riuscito: ")
            + f"{vista['file']} file, {descrizione}"
        )
        esito_riga["output"] = "".join(esito.output_lines)[-45000:]
    except EngineCancelled:
        vista["status"] = "cancelled"
        esito_riga["status"] = "cancelled"
        esito_riga["message"] = "Ripristino fermato dall'utente: " + descrizione
    except Exception as exc:  # il motivo resta a schermo e nel registro
        logger.error("ripristino del job %s non riuscito: %s", job_id, exc)
        vista["status"] = "failed"
        vista["errore"] = str(exc)[-1500:]
        esito_riga["status"] = "failed"
        esito_riga["error"] = str(exc)[-4000:]
    finally:
        # Prima il file con le chiavi: non deve restare se la scrittura fallisce.
        if os.path.exists(cfg_path):
            os.unlink(cfg_path)
        _processi.pop(job_id, None)
        _ferma.discard(job_id)
        esito_riga["duration"] = int((datetime.utcnow() - inizio).total_seconds())
        esito_riga["completed_at"] = datetime.utcnow()
        try:
            if riga is not None and riga.id is not None:
                await scrivi(db, _scrivi_esito, cosa=f"Ripristino del job {job_id}: esito")
        except Exception as exc:  # noqa: BLE001 — l'esito resta comunque a schermo
            logger.error("ripristino del job %s: esito non scritto nel registro: %s", job_id, exc)
        finally:
            db.close()


def avvia(job_id: int, cmd: list[str], cfg_path: str, descrizione: str, prova_a_vuoto: bool) -> None:
    asyncio.create_task(esegui(job_id, cmd, cfg_path, descrizione, prova_a_vuoto))
