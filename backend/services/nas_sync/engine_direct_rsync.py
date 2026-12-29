"""Motore diretto: rsync eseguito via SSH sulla sorgente, push verso rsyncd destinazione.

I dati viaggiano sorgente→destinazione senza transitare da dapx.
Sicurezza: password SSH via env SSHPASS (sshpass -e); password modulo rsync
via stdin remoto → RSYNC_PASSWORD. Mai credenziali in argv o nei log.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shlex
import signal
from dataclasses import dataclass, field
from typing import Callable, Optional

from database import FileEndpoint, FileEndpointType
from services.nas_sync.resoconto import righe_problema
from services.file_replication.endpoint_crypto import decrypt_password
from services.file_replication.path_utils import normalize_synology_ssh_path, sanitize_path
from services.nas_sync.events import SyncEvent
from services.nas_sync.sudo_origine import con_sudo, usa_sudo

logger = logging.getLogger(__name__)

_PID_MARKER = "__DAPX_PID__"
_VUOTA_MARKER = "__DAPX_VUOTA__"

# Copia speculare: quante voci può togliere un passo. Oltre, rsync si ferma e la corsa è «con avvisi».
MAX_CANCELLAZIONI = int(os.environ.get("DAPX_NAS_MAX_CANCELLAZIONI") or 1000)
_RE_FERMATE = re.compile(r"Deletions stopped due to --max-delete limit \((\d+) skipped\)")
RSYNC_EXIT_FERMATE = 25

RSYNC_WARNING_EXITS = (23, 24)
RSYNC_EXIT_HINTS: dict[int, str] = {
    1: "Errore di sintassi rsync (bug interno: aprire un issue).",
    5: "Autenticazione al modulo rsync fallita: verifica utente/password del servizio rsync sul NAS di destinazione.",
    10: "Errore socket verso il demone rsync di destinazione: verifica che il servizio rsync sia attivo e la porta raggiungibile.",
    11: "Errore I/O sulla destinazione: spazio disco, permessi, o cartelle intermedie mancanti sotto il modulo rsync (path multi-livello).",
    12: "Errore di protocollo rsync: versioni rsync incompatibili tra sorgente e destinazione.",
    30: "Timeout di rete durante il trasferimento.",
    35: "Timeout in attesa del demone rsync di destinazione.",
    255: "Connessione SSH alla sorgente fallita: verifica host, porta, credenziali SSH.",
}

_PROGRESS2_RE = re.compile(
    r"^\s*([\d,]+)\s+(\d+)%\s+([\d.]+\s?[KMGT]?B/s)\s+(\d+):(\d{2}):(\d{2})"
)
_ITEMIZE_RE = re.compile(r"^([<>ch.*][fdLDS])([+.cstTpoguax?]{7,10})\s(.+)$")
_DELETING_RE = re.compile(r"^\*deleting\s+(.+)$")


def _ssh_port(ep: FileEndpoint) -> int:
    extra = ep.extra_config or {}
    if extra.get("ssh_port") is not None:
        return int(extra["ssh_port"])
    if ep.protocol == "ssh":
        return ep.port or 22
    return 22


def build_source_fs_path(source: FileEndpoint, src_path: str) -> str:
    """Path filesystem del percorso sorgente, visto da shell SSH sulla sorgente."""
    clean = sanitize_path(src_path)
    if source.endpoint_type == FileEndpointType.SYNOLOGY:
        extra = source.extra_config or {}
        vol = extra.get("synology_volume") or extra.get("ssh_volume") or "volume1"
        return normalize_synology_ssh_path(clean, vol).rstrip("/") + "/"
    if source.endpoint_type == FileEndpointType.QNAP:
        return f"/share{clean}".rstrip("/") + "/"
    base = (source.base_path or "").rstrip("/")
    return f"{base}{clean}".rstrip("/") + "/"


def _rel_under_rsync_module(module: str, dest_subpath: str) -> str:
    """Path relativo alla root del modulo rsyncd.

    UI usa path filesystem tipo ``/share/DATI`` o ``/share/DATI/subdir``, ma
    con modulo ``DATI`` la root rsync è già quella share: non ripetere
    ``share/DATI`` nell'URL (altrimenti mkdir fallisce sul receiver).
    """
    parts = [p for p in dest_subpath.strip().strip("/").split("/") if p]
    if parts and parts[0] == "share":
        parts = parts[1:]
    if parts and parts[0] == module:
        parts = parts[1:]
    return "/".join(parts)


def build_dest_rsync_url(dest: FileEndpoint, src_path: str, dest_subpath: str) -> str:
    """URL rsyncd destinazione: rsync://user@host:port/MODULE/[subpath/]<struttura sorgente>/"""
    extra = dest.extra_config or {}
    module = str(extra.get("rsync_module") or "").strip("/")
    if not module:
        raise ValueError("Endpoint destinazione senza rsync_module configurato")
    user = str(extra.get("rsync_user") or dest.username)
    port = int(extra.get("rsync_port") or 873)
    rel = sanitize_path(src_path).strip("/")
    base_rel = _rel_under_rsync_module(module, dest_subpath or "")
    parts = [p for p in (base_rel, rel) if p]
    sub = "/".join(parts)
    return f"rsync://{user}@{dest.host}:{port}/{module}/{sub}/"


def build_remote_rsync_script(
    fs_src: str,
    dest_url: str,
    *,
    exclude_lines: list[str],
    delete_on_dest: bool,
    bandwidth_limit_kb: int | None,
    ensure_dest_only: bool = False,
) -> str:
    """Script eseguito via SSH sulla sorgente. Legge da stdin la password modulo.

    ``ensure_dest_only``: crea solo il path destinazione (esclude tutto il contenuto),
    utile prima degli step per-cartella quando sotto il modulo mancano i padri.
    """
    parts = [
        "rsync",
        "-a",
        "--info=progress2",
        # Statistiche finali: sono la fonte dei numeri del resoconto.
        "--stats",
        # Quotare: altrimenti la shell spezza su spazio e `%n` diventa un path arg.
        "--out-format='%i %n'",
        "--partial-dir=.dapx-partial",
    ]
    # Crea componenti mancanti del path destinazione (rsync ≥ 3.2.3).
    # Senza questo, mkdir di ``padre/figlio`` sotto il modulo fallisce se ``padre`` non esiste.
    parts.append("$DAPX_MKPATH")
    if ensure_dest_only:
        # Solo mkdir del path dest: nessun file/dir di contenuto.
        parts.extend(["--exclude", "'*'"])
    for pattern in exclude_lines:
        escaped = pattern.replace("'", "'\\''")
        parts.extend(["--exclude", f"'{escaped}'"])
    if bandwidth_limit_kb and not ensure_dest_only:
        parts.append(f"--bwlimit={int(bandwidth_limit_kb)}")
    if delete_on_dest and not ensure_dest_only:
        parts.extend(["--delete-after", "$DAPX_DEL"])
    parts.append(shlex.quote(fs_src))
    parts.append(shlex.quote(dest_url))
    rsync_cmd = " ".join(parts)
    # Un volume non montato è una cartella vuota: la copia speculare svuoterebbe la destinazione
    # (29/12/2026). Con 0 rsync non toglie niente e dice quante voci avrebbe tolto.
    vuota = "" if ensure_dest_only else (
        f"DAPX_DEL=--max-delete={MAX_CANCELLAZIONI}; "
        f"if DAPX_V=$(ls -A {shlex.quote(fs_src)} 2>/dev/null) && [ -z \"$DAPX_V\" ]; "
        f"then echo {_VUOTA_MARKER}; DAPX_DEL=--max-delete=0; fi; "
    )
    return (
        "IFS= read -r RSYNC_PASSWORD; export RSYNC_PASSWORD; "
        'echo "__DAPX_PID__$$"; '
        # Abilita --mkpath solo se il rsync della sorgente lo supporta.
        'DAPX_MKPATH=; rsync --help 2>&1 | grep -q -- "--mkpath" && DAPX_MKPATH=--mkpath; '
        f"{vuota}"
        f"exec {rsync_cmd}"
    )


def build_ssh_argv(source: FileEndpoint) -> tuple[list[str], dict]:
    """argv per la sessione SSH dapx→sorgente + env extra. Mai password in argv."""
    port = _ssh_port(source)
    argv = ["ssh", "-p", str(port), "-o", "StrictHostKeyChecking=accept-new"]
    env: dict = {}
    if source.ssh_key_path:
        argv.extend(["-i", source.ssh_key_path, "-o", "BatchMode=yes"])
    else:
        password = decrypt_password(source.password_enc or "")
        if password:
            argv = ["sshpass", "-e", *argv]
            env["SSHPASS"] = password
    argv.append(f"{source.username}@{source.host}")
    return argv, env


def _eta_to_seconds(h: str, m: str, s: str) -> int:
    return int(h) * 3600 + int(m) * 60 + int(s)


def parse_rsync_line(line: str) -> SyncEvent | None:
    """Parsa una riga di output rsync (progress2, itemize %i %n, *deleting)."""
    text = line.rstrip("\r\n")
    if not text.strip():
        return None

    deleting = _DELETING_RE.match(text.strip())
    if deleting:
        return SyncEvent(files_deleted=1, last_file=deleting.group(1).strip(), raw_line=text)

    progress = _PROGRESS2_RE.match(text)
    if progress:
        return SyncEvent(
            phase="copying",
            bytes_done=int(progress.group(1).replace(",", "")),
            percent=int(progress.group(2)),
            speed=progress.group(3).replace(" ", ""),
            eta_seconds=_eta_to_seconds(progress.group(4), progress.group(5), progress.group(6)),
            raw_line=text,
        )

    itemize = _ITEMIZE_RE.match(text)
    if itemize:
        kind = itemize.group(1)
        flags = itemize.group(2)
        name = itemize.group(3).strip()
        if kind[1] != "f":  # directory, symlink, device: non contati
            return None
        if kind[0] not in "<>":
            return None
        if "+" in flags:
            return SyncEvent(phase="copying", files_new=1, last_file=name, raw_line=text)
        return SyncEvent(phase="copying", files_replaced=1, last_file=name, raw_line=text)

    return None


class EngineError(RuntimeError):
    """Errore fatale engine (exit code rsync mappato in RSYNC_EXIT_HINTS)."""

    def __init__(self, message: str, exit_code: int | None = None):
        super().__init__(message)
        self.exit_code = exit_code


class EngineCancelled(Exception):
    """Step interrotto su richiesta utente."""


@dataclass
class StepResult:
    output_lines: list[str] = field(default_factory=list)
    exit_code: int = 0
    warnings: list[str] = field(default_factory=list)
    remote_pid: int | None = None
    # Per il resoconto: non passano dal taglio di output_lines.
    stats_lines: list[str] = field(default_factory=list)
    problem_lines: list[str] = field(default_factory=list)
    origine_vuota: bool = False
    cancellazioni_ferme: int = 0


def _module_password(dest: FileEndpoint) -> str:
    extra = dest.extra_config or {}
    enc = extra.get("rsync_password_enc") or ""
    if enc:
        return decrypt_password(enc)
    return ""


async def kill_remote_rsync(source: FileEndpoint, pid: int) -> bool:
    """Termina il process group rsync sulla sorgente via SSH. Best effort."""
    argv, env = build_ssh_argv(source)
    # Con sudo rsync gira come root: l'utente da solo non può fermarlo.
    script, dati = con_sudo(
        source, f"kill -TERM -- -{pid} 2>/dev/null || kill -TERM {pid} 2>/dev/null || true")
    cmd = argv + [script]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE if dati is not None else None,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            env={**os.environ, **env},
        )
        await asyncio.wait_for(proc.communicate(dati.encode() if dati is not None else None), timeout=15)
        return proc.returncode == 0
    except (OSError, asyncio.TimeoutError):
        return False


async def _terminate_local(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is None and proc.pid:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            proc.terminate()
        await asyncio.sleep(0.5)
        if proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()


async def run_direct_rsync(
    source: FileEndpoint,
    dest: FileEndpoint,
    src_path: str,
    dest_subpath: str,
    *,
    exclude_lines: list[str],
    delete_on_dest: bool,
    bandwidth_limit_kb: int | None,
    on_event: Optional[Callable[[SyncEvent], None]],
    cancel_check: Optional[Callable[[], bool]],
    process_registry: list,
    argv_override: list[str] | None = None,
    ensure_dest_only: bool = False,
) -> StepResult:
    """Esegue rsync sulla sorgente via SSH; stdout/stderr → SyncEvent via on_event."""
    fs_src = build_source_fs_path(source, src_path)
    dest_url = build_dest_rsync_url(dest, src_path, dest_subpath)
    script = build_remote_rsync_script(
        fs_src,
        dest_url,
        exclude_lines=exclude_lines,
        delete_on_dest=delete_on_dest,
        bandwidth_limit_kb=bandwidth_limit_kb,
        ensure_dest_only=ensure_dest_only,
    )
    if argv_override is not None:
        argv, env = list(argv_override), {}
    else:
        argv, env = build_ssh_argv(source)
    script, dati = con_sudo(source, script, _module_password(dest) + "\n")
    cmd = argv + [script]
    logger.info(
        "nas_sync direct: rsync %s -> %s (via ssh %s)%s",
        fs_src, dest_url, source.host,
        (" [sudo]" if usa_sudo(source) else "") + (" [ensure-dest]" if ensure_dest_only else ""),
    )

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        env={**os.environ, **env},
        start_new_session=True,
    )
    process_registry.append(proc)
    assert proc.stdin is not None and proc.stdout is not None
    try:
        proc.stdin.write((dati or "\n").encode())
        await proc.stdin.drain()
        proc.stdin.close()
    except (BrokenPipeError, ConnectionResetError):
        pass

    result = StepResult()
    cancelled = False
    buf = ""

    def _consume(line: str) -> None:
        result.output_lines.append(line)
        if len(result.output_lines) > 6000:  # P-12: memoria limitata (si tiene la coda)
            del result.output_lines[:2000]
        stripped = line.strip()
        if stripped.startswith(("Number of ", "Total file size", "Total transferred file size")):
            result.stats_lines.append(stripped)
        elif righe_problema([stripped]) and len(result.problem_lines) < 1000:
            result.problem_lines.append(stripped)
        fermate = _RE_FERMATE.search(stripped)
        if fermate:
            result.cancellazioni_ferme += int(fermate.group(1))
        if stripped == _VUOTA_MARKER:
            result.origine_vuota = True
            return
        if stripped.startswith(_PID_MARKER):
            try:
                result.remote_pid = int(stripped[len(_PID_MARKER):])
            except ValueError:
                pass
            return
        event = parse_rsync_line(line)
        if event and on_event:
            on_event(event)

    while True:
        if cancel_check and cancel_check() and not cancelled:
            cancelled = True
            if result.remote_pid:
                await kill_remote_rsync(source, result.remote_pid)
            await _terminate_local(proc)
            raise EngineCancelled("Step interrotto dall'utente")
        try:
            # Lettura a CHUNK (non readline): `rsync --info=progress2` aggiorna il
            # progresso con `\r` senza `\n`, accumulando byte tra due `\n`; su file
            # grandi readline() supererebbe il limite 64KB dello StreamReader
            # ("Separator is not found, and chunk exceed the limit"). read(n) no.
            chunk_b = await asyncio.wait_for(proc.stdout.read(65536), timeout=1.0)
        except asyncio.TimeoutError:
            if proc.returncode is not None:
                break
            continue
        if not chunk_b:
            break
        buf += chunk_b.decode(errors="replace")
        # `\r` (avanzamento progress2) e `\n` trattati entrambi come fine-riga.
        buf = buf.replace("\r", "\n")
        pieces = buf.split("\n")
        buf = pieces.pop()  # ultimo frammento incompleto: resta nel buffer
        for piece in pieces:
            if piece:
                _consume(piece)
    if buf.strip():
        _consume(buf)

    await proc.wait()
    result.exit_code = proc.returncode or 0

    if result.exit_code == RSYNC_EXIT_FERMATE:
        result.cancellazioni_ferme = result.cancellazioni_ferme or 1
        return result
    if result.exit_code in RSYNC_WARNING_EXITS:
        result.warnings.append(
            "rsync ha segnalato file saltati o spariti durante la copia "
            f"(exit {result.exit_code}): controllare il log per l'elenco."
        )
        return result
    if result.exit_code not in (0, 255) and result.remote_pid is None and usa_sudo(source):
        motivo = " ".join(result.output_lines)[-500:].strip()
        raise EngineError(
            f"«{source.username}» non può usare sudo su {source.host}: controlla che sia fra gli "
            f"amministratori del NAS e che la password sia giusta, o spegni «Leggi con sudo».\n{motivo}",
            exit_code=result.exit_code,
        )
    if result.exit_code != 0:
        hint = RSYNC_EXIT_HINTS.get(
            result.exit_code, f"rsync terminato con codice {result.exit_code}."
        )
        tail = "".join(result.output_lines)[-1500:]
        raise EngineError(f"{hint}\n{tail}", exit_code=result.exit_code)
    return result
