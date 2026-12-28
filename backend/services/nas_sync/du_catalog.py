"""Catalogo dimensioni per-cartella (du -sb via SSH sulla sorgente) — job separato dalla replica."""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime

from database import FileEndpoint, SessionLocal
from services.file_replication.exclude_presets import build_exclude_lines
from services.file_replication.path_utils import sanitize_path
from services.nas_sync.capabilities import ENGINE_RCLONE, ENGINE_RCLONE_S3
from services.nas_sync.cartelle_sospette import MASSIMO_CHIUSE, da_ignorare, e_un_diritto, frase, leggi_errore
from services.nas_sync.engine_direct_rsync import build_source_fs_path, build_ssh_argv
from services.nas_sync.models import NasSyncJob
from services.nas_sync.smb_origine import ErroreSmb, elenca, remoto_origine
from services.nas_sync.sudo_origine import con_sudo
from services.scrittura_db import scrivi
from services.nas_sync.state import (
    assign_run_state,
    cartelle_da_controllare,
    folder_progress_fields,
    get_run_state,
    set_du_catalog,
)


logger = logging.getLogger(__name__)

_catalog_running: set[int] = set()
_catalog_progress: dict[int, dict] = {}


def is_catalog_refresh_running(job_id: int) -> bool:
    return job_id in _catalog_running


def get_catalog_progress(job_id: int) -> dict | None:
    return _catalog_progress.get(job_id)


def build_du_script(fs_root: str) -> str:
    root = fs_root.rstrip("/")
    return (
        f"du -sb '{root}' 2>/dev/null; "
        f"find '{root}' -mindepth 1 -maxdepth 1 -type d "
        "! -name '@*' ! -name '#*' ! -name '.*' -print0 2>/dev/null "
        # stderr di ogni cartella nello stesso flusso: «Permission denied» deve
        # arrivare a parse_du_output (28/12/2026).
        "| xargs -0 -r -n1 du -sb 2>&1"
    )


# Una cartella che l'utente dell'origine non legge passava per quasi vuota: in un'installazione
# (28/12/2026) `Laboratorio` risultava di 66 byte su 2,5 TB veri (`d---------+` per
# l'utente `backup`). du dice «Permission denied» su stderr: si legge e si segna.
_SOGLIA_RIDOTTA = 0.10          # meno del 10% del catalogo precedente
_MINIMO_RIDOTTA = 1024 ** 3     # solo cartelle che prima pesavano almeno 1 GiB


def _cartella_dell_errore(riga: str, root: str, nomi: list[str]) -> str | None:
    """La cartella di primo livello citata da una riga d'errore di du, se c'è."""
    for nome in sorted(nomi, key=len, reverse=True):
        base = f"{root}/{nome}"
        i = riga.find(base)
        while i >= 0:
            dopo = riga[i + len(base): i + len(base) + 1]
            if dopo in ("", "/", "'", "\u2019", "`", '"', ":"):
                return nome
            i = riga.find(base, i + 1)
    return None


def parse_du_output(
    text: str, fs_root: str, src_root: str, escludi: list[str] | None = None,
    massimo: int = MASSIMO_CHIUSE,
) -> tuple[list[dict], int]:
    """`escludi`: i nomi che la copia salta comunque; chiusi o no, non si segnalano."""
    root = fs_root.rstrip("/")
    logical_root = sanitize_path(src_root).rstrip("/")
    folders: list[dict] = []
    errori: list[str] = []
    total = 0
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) != 2:
            if line.strip():
                errori.append(line.strip())
            continue
        try:
            size = int(parts[0].strip())
        except ValueError:
            errori.append(line.strip())
            continue
        path = parts[1].strip().rstrip("/")
        if path == root:
            total = size
            continue
        if not path.startswith(root + "/"):
            continue
        rel = path[len(root) + 1 :]
        if "/" in rel:
            continue  # solo primo livello
        folders.append({"path": f"{logical_root}/{rel}", "name": rel, "bytes": size})
    if errori:
        per_nome = {f["name"]: f for f in folders}
        for riga in errori:
            nome = _cartella_dell_errore(riga, root, list(per_nome))
            if not nome:
                continue
            f = per_nome[nome]
            percorso, motivo = leggi_errore(riga, f["path"])
            percorso = percorso or f["path"]
            if da_ignorare(percorso, f["path"], motivo, escludi or []):
                continue
            if not e_un_diritto(motivo):
                f.setdefault("illeggibile", riga[:300])
                continue
            chiuse = f.setdefault("chiuse", [])
            if not chiuse:
                f["illeggibile"] = riga[:300]  # un diritto che manca conta più di un altro errore
            f["chiuse_totale"] = f.get("chiuse_totale", 0) + 1
            # La cartella intera non deve restare fuori dal tetto.
            if percorso == f["path"] or len(chiuse) < massimo:
                chiuse.append(percorso)
    return folders, total


MASSIMO_PROVE_SMB = 100


async def prova_dalla_share(source: FileEndpoint, folders: list[dict]) -> list[dict]:
    """Per le copie via SMB: delle cartelle chiuse in SSH restano quelle chiuse anche da lì.

    Le due porte danno diritti diversi: il 28/12/2026 due cartelle negate in SSH
    all'utente della copia si aprivano dalla condivisa, e l'avviso era falso.
    """
    out = []
    for f in folders:
        f = dict(f)
        out.append(f)
        if not f.get("chiuse"):
            continue
        f["peso_incerto"] = True  # du non ha contato quello che in SSH non vede
        restano: list[str] = []
        try:
            for p in f["chiuse"]:
                _, errori = await elenca(source, remoto_origine(p), profondita=2, attesa=60)
                restano += [f"{p}/{c}" if c else p for c, _ in errori]
        except ErroreSmb as exc:
            logger.warning("Cartelle chiuse non riprovate dalla condivisa: %s", exc)
            f["chiuse"] = f["chiuse"][:MASSIMO_CHIUSE]
            continue
        totale = len(restano) + f["chiuse_totale"] - len(f["chiuse"])
        if totale:
            prima = (restano or f["chiuse"])[0]
            f.update(chiuse=restano[:MASSIMO_CHIUSE], chiuse_totale=totale,
                     illeggibile=f"smb: {prima}: Permission denied")
        else:
            for chiave in ("illeggibile", "chiuse", "chiuse_totale"):
                f.pop(chiave, None)
    return out


def confronta_con_precedente(folders: list[dict], precedente: dict | None) -> list[dict]:
    """Segna le cartelle molto più piccole dell'ultimo catalogo (illeggibili da poco?)."""
    prima = {f.get("path"): int(f.get("bytes") or 0) for f in ((precedente or {}).get("folders") or [])}
    out = []
    for f in folders:
        f = dict(f)
        vecchio = None if f.get("peso_incerto") else prima.get(f.get("path"))
        if vecchio and vecchio >= _MINIMO_RIDOTTA and int(f.get("bytes") or 0) < vecchio * _SOGLIA_RIDOTTA:
            f["ridotta_da"] = vecchio
        out.append(f)
    return out


async def refresh_job_du_catalog(job_id: int) -> None:
    if job_id in _catalog_running:
        return
    _catalog_running.add(job_id)
    _catalog_progress[job_id] = {
        "status": "catalog_refresh",
        "phase": "starting",
        "phase_label": "Catalogo du sorgente",
        "message": "Catalogo du in corso…",
    }
    db = SessionLocal()
    try:
        job = db.query(NasSyncJob).filter(NasSyncJob.id == job_id).first()
        if not job:
            return
        source = db.query(FileEndpoint).filter(FileEndpoint.id == job.source_endpoint_id).first()
        if not source:
            _catalog_progress[job_id] = {"status": "failed", "error": "Endpoint sorgente mancante"}
            return
        state = get_run_state(job)
        argv, env = build_ssh_argv(source)
        for src_path in job.source_paths or []:
            fs_root = build_source_fs_path(source, src_path)
            script, dati = build_du_script(fs_root), None
            via_smb = job.resolved_engine in (ENGINE_RCLONE, ENGINE_RCLONE_S3)
            if not via_smb:
                # Queste due leggono via SMB, dove sudo non arriva: col sudo il catalogo
                # direbbe leggibili cartelle che la copia non apre.
                script, dati = con_sudo(source, script)
            _catalog_progress[job_id] = {
                "status": "catalog_refresh",
                "phase": "starting",
                "phase_label": "Catalogo du sorgente",
                "message": f"du {src_path}…",
                **folder_progress_fields(state, activity="catalog"),
            }
            proc = await asyncio.create_subprocess_exec(
                *argv,
                script,
                stdin=asyncio.subprocess.PIPE if dati is not None else None,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env={**os.environ, **env},
                start_new_session=True,  # process group proprio → kill pulito al timeout
            )
            try:
                out_b, _ = await asyncio.wait_for(
                    proc.communicate(dati.encode() if dati is not None else None), timeout=3600)
            except asyncio.TimeoutError:
                # P-18: al timeout applicativo termina il process group (ssh+du),
                # altrimenti resta orfano a consumare CPU/IO/connessioni.
                import signal
                if proc.returncode is None and proc.pid:
                    try:
                        os.killpg(proc.pid, signal.SIGTERM)
                    except (ProcessLookupError, PermissionError):
                        proc.terminate()
                    try:
                        await asyncio.wait_for(proc.wait(), timeout=5)
                    except asyncio.TimeoutError:
                        try:
                            os.killpg(proc.pid, signal.SIGKILL)
                        except (ProcessLookupError, PermissionError):
                            proc.kill()
                raise
            folders, total = parse_du_output(
                out_b.decode(errors="replace"), fs_root, src_path,
                build_exclude_lines(job.exclude_presets or [], job.exclude_patterns or []),
                MASSIMO_PROVE_SMB if via_smb else MASSIMO_CHIUSE,
            )
            if via_smb:
                folders = await prova_dalla_share(source, folders)
            precedente = (state.get("catalog") or {}).get(sanitize_path(src_path))
            folders = confronta_con_precedente(folders, precedente)
            state = set_du_catalog(
                state, sanitize_path(src_path), folders, total, None,
                datetime.utcnow().isoformat(timespec="seconds"),
            )
            _catalog_progress[job_id] = {
                "status": "catalog_refresh",
                "phase": "starting",
                "phase_label": "Catalogo du sorgente",
                "message": f"Catalogo aggiornato: {src_path} ({len(folders)} cartelle)",
                **folder_progress_fields(state, activity="catalog"),
            }

        def _scrivi_catalogo() -> None:
            assign_run_state(job, state)
            # Dopo un du riuscito non tenere «failed» in evidenza (era dell'ultimo sync).
            if job.current_status == "failed":
                job.current_status = "idle"

        await scrivi(db, _scrivi_catalogo, cosa=f"NasSyncJob {job_id}: catalogo")
        sospette = cartelle_da_controllare(state)
        messaggio = "Catalogo du aggiornato"
        if sospette:
            messaggio = frase(sospette, source.username, massimo=5)
            logger.warning("NasSyncJob %s: %s", job_id, messaggio)
        _catalog_progress[job_id] = {
            "status": "success",
            "phase": "done",
            "phase_label": "Catalogo du completato",
            "message": messaggio,
            "cartelle_da_controllare": sospette,
            **folder_progress_fields(state, activity="catalog"),
        }
    except Exception as exc:  # noqa: BLE001 — task fire-and-forget, errore in progress
        logger.error("nas_sync du catalog %s fallito: %s", job_id, exc, exc_info=True)
        _catalog_progress[job_id] = {"status": "failed", "error": str(exc)}
    finally:
        _catalog_running.discard(job_id)
        db.close()
