"""Engine rclone SMB↔SMB v2: output JSON strutturato, sorgente/destinazione generiche.

Usato quando il motore diretto non è disponibile (tipicamente sorgente Windows).
I dati transitano dal container dapx (limite noto e documentato).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import tempfile
from typing import Callable, Optional

from database import FileEndpoint, FileEndpointType
from services.file_replication.endpoint_crypto import decrypt_password
from services.file_replication.path_utils import parse_synology_share_path
from services.file_replication.s3_client import bucket_valido
from services.nas_sync.engine_direct_rsync import (
    EngineCancelled,
    EngineError,
    StepResult,
)
from services.nas_sync.events import SyncEvent, human_bytes

logger = logging.getLogger(__name__)


def _obscure(password: str) -> str:
    import subprocess

    proc = subprocess.run(
        ["rclone", "obscure", password], capture_output=True, text=True, check=False
    )
    if proc.returncode != 0:
        raise EngineError(f"rclone obscure fallito: {proc.stderr.strip()}")
    return proc.stdout.strip()


def build_rclone_config(source: FileEndpoint, dest: FileEndpoint) -> tuple[str, str, str]:
    spass = decrypt_password(source.password_enc or "")
    dpass = decrypt_password(dest.password_enc or "")
    if not spass or not dpass:
        raise EngineError("Password o chiave segreta mancante su endpoint sorgente o destinazione")

    fd, cfg_path = tempfile.mkstemp(prefix="dapx-nas2-rclone-", suffix=".conf")
    os.close(fd)
    os.chmod(cfg_path, 0o600)

    def _section(name: str, ep: FileEndpoint, password: str) -> str:
        if ep.endpoint_type == FileEndpointType.S3:
            extra = ep.extra_config or {}
            schema = "https" if extra.get("use_https", True) else "http"
            porta = int(ep.port or 443)
            host = ep.host if porta in (80, 443) else f"{ep.host}:{porta}"
            return "\n".join([
                f"[{name}]",
                "type = s3",
                "provider = Other",
                f"access_key_id = {ep.username}",
                f"secret_access_key = {password}",
                f"endpoint = {schema}://{host}",
                f"region = {extra.get('region') or 'us-east-1'}",
                "force_path_style = true",
                "no_check_bucket = true",
            ]) + "\n"
        lines = [
            f"[{name}]",
            "type = smb",
            f"host = {ep.host}",
            f"user = {ep.username}",
            f"pass = {_obscure(password)}",
            "use_signing = false",
            "use_server_modtime = true",
        ]
        if ep.endpoint_type == FileEndpointType.WINDOWS and ep.domain:
            lines.append(f"domain = {ep.domain}")
        return "\n".join(lines) + "\n"

    content = _section("nas2_source", source, spass) + "\n" + _section("nas2_dest", dest, dpass)
    with open(cfg_path, "w", encoding="utf-8") as fh:
        fh.write(content)
    return cfg_path, "nas2_source", "nas2_dest"


def build_rclone_cmd(
    src_remote_path: str,
    dest_remote_path: str,
    *,
    delete_on_dest: bool,
    size_only: bool,
    bandwidth_limit_kb: int | None,
    filter_file: str | None,
    extra_excludes: list[str] | None = None,
    verso_s3: bool = False,
) -> list[str]:
    cmd = [
        "rclone",
        "sync" if delete_on_dest else "copy",
        src_remote_path,
        dest_remote_path,
        "--modify-window", "2s",
        "--fast-list",
        "--use-json-log",
        "--stats", "5s",
        "-v",
    ]
    if not verso_s3:
        # In un bucket le cartelle vuote non esistono.
        cmd.insert(4, "--create-empty-src-dirs")
    else:
        # Blocchi brevi di S3 (10/12/2026): rclone riprova da solo prima di arrendersi;
        # quelli lunghi li gestisce l'attesa del job (services/nas_sync/attesa_s3.py).
        cmd.extend(["--retries", "3", "--retries-sleep", "20s", "--low-level-retries", "5"])
    if delete_on_dest:
        cmd.append("--delete-after")
    else:
        cmd.append("--no-traverse")
    if size_only:
        cmd.append("--size-only")
    if bandwidth_limit_kb:
        cmd.extend(["--bwlimit", f"{int(bandwidth_limit_kb)}K"])
    if filter_file:
        cmd.extend(["--filter-from", filter_file, "--ignore-case"])
    for name in extra_excludes or []:
        # Esclude cartella di 1° livello già gestita da uno step dedicato.
        cmd.extend(["--exclude", f"/{name}/**"])
        cmd.extend(["--exclude", f"/{name}"])
    return cmd


def parse_rclone_json_line(line: str) -> SyncEvent | None:
    text = line.strip()
    if not text.startswith("{"):
        return None
    try:
        obj = json.loads(text)
    except ValueError:
        return None

    msg = str(obj.get("msg") or "")
    target = obj.get("object")
    if target:
        if msg.startswith("Copied (new)"):
            return SyncEvent(phase="copying", files_new=1, last_file=str(target), raw_line=text)
        if msg.startswith("Copied"):
            return SyncEvent(phase="copying", files_replaced=1, last_file=str(target), raw_line=text)
        if msg.startswith("Unchanged skipping") or "Updated modification time" in msg:
            return SyncEvent(files_skipped=1, last_file=str(target), raw_line=text)
        if msg.startswith("Deleted"):
            return SyncEvent(files_deleted=1, last_file=str(target), raw_line=text)

    stats = obj.get("stats")
    if isinstance(stats, dict):
        bytes_done = int(stats.get("bytes") or 0)
        bytes_total = int(stats.get("totalBytes") or 0) or None
        percent = None
        if bytes_total:
            percent = min(100, int(bytes_done * 100 / bytes_total))
        speed = None
        if stats.get("speed"):
            speed = f"{human_bytes(int(float(stats['speed'])))}/s"
        eta = stats.get("eta")
        return SyncEvent(
            phase="copying" if bytes_done else "scanning",
            bytes_done=bytes_done or None,
            bytes_total=bytes_total,
            percent=percent,
            speed=speed,
            eta_seconds=int(eta) if eta is not None else None,
            raw_line=text,
        )
    return None


def cartella_non_letta(line: str) -> str | None:
    """«cartella — motivo» se rclone dice di non aver potuto leggere una cartella di origine."""
    try:
        obj = json.loads(line)
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    _, segno, motivo = str(obj.get("msg") or "").partition("error reading source directory:")
    return f"{obj.get('object') or '/'} — {motivo.strip()}" if segno else None


async def esegui_rclone(
    cmd: list[str],
    cfg_path: str,
    *,
    on_event: Optional[Callable[[SyncEvent], None]],
    cancel_check: Optional[Callable[[], bool]],
    process_registry: list,
) -> StepResult:
    """Lancia rclone, legge l'avanzamento riga per riga e toglie il file di configurazione alla fine."""
    env = {**os.environ, "RCLONE_CONFIG": cfg_path}

    result = StepResult()
    non_lette: list[str] = []
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=env,
            start_new_session=True,
        )
        process_registry.append(proc)
        assert proc.stdout is not None
        while True:
            if cancel_check and cancel_check():
                if proc.returncode is None and proc.pid:
                    try:
                        os.killpg(proc.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        proc.terminate()
                raise EngineCancelled("Step interrotto dall'utente")
            try:
                line_b = await asyncio.wait_for(proc.stdout.readline(), timeout=1.0)
            except asyncio.TimeoutError:
                if proc.returncode is not None:
                    break
                continue
            if not line_b:
                break
            line = line_b.decode(errors="replace")
            result.output_lines.append(line)
            if len(result.output_lines) > 6000:  # P-12: memoria limitata (si tiene la coda)
                del result.output_lines[:2000]
            chiusa = cartella_non_letta(line)
            if chiusa and chiusa not in non_lette and len(non_lette) < 100:
                non_lette.append(chiusa)
            event = parse_rclone_json_line(line)
            if event and on_event:
                on_event(event)
        await proc.wait()
        result.exit_code = proc.returncode or 0
        if result.exit_code != 0:
            tail = "".join(result.output_lines)[-1500:]
            testa = "Cartelle non lette sull'origine, NON copiate: " + "; ".join(non_lette) + "\n" if non_lette else ""
            raise EngineError(f"{testa}rclone exit {result.exit_code}: {tail}", exit_code=result.exit_code)
        return result
    finally:
        try:
            os.unlink(cfg_path)
        except OSError:
            pass


async def run_rclone_step(
    source: FileEndpoint,
    dest: FileEndpoint,
    src_path: str,
    dest_base_path: str,
    *,
    delete_on_dest: bool,
    size_only: bool,
    bandwidth_limit_kb: int | None,
    filter_file: str | None,
    on_event: Optional[Callable[[SyncEvent], None]],
    cancel_check: Optional[Callable[[], bool]],
    process_registry: list,
    extra_excludes: list[str] | None = None,
) -> StepResult:
    cfg_path, src_name, dest_name = build_rclone_config(source, dest)
    share, subpath = parse_synology_share_path(src_path)
    src_remote = f"{src_name}:{share}/{subpath}" if subpath else f"{src_name}:{share}"
    rel = src_path.strip("/")
    verso_s3 = dest.endpoint_type == FileEndpointType.S3
    if verso_s3:
        bucket = (dest.base_path or "").strip().strip("/")
        if not bucket_valido(bucket):
            raise EngineError("Endpoint S3 senza un nome di bucket valido")
        from services.nas_sync.attesa_s3 import s3_raggiungibile

        extra = dest.extra_config or {}
        porta = int(dest.port or (443 if extra.get("use_https", True) else 80))
        if not await s3_raggiungibile(dest.host, porta):
            # La frase «RequestError: send request failed» è quella di rclone: la
            # riconosce attesa_s3.e_blocco_s3 e il job va «in attesa di S3».
            raise EngineError(
                f"RequestError: send request failed — S3 {dest.host}:{porta} non raggiungibile"
            )
        dest_parts = [p for p in (dest_base_path.strip("/"), rel) if p]
        dest_remote = f"{dest_name}:{bucket}/" + "/".join(dest_parts)
    else:
        dest_share, dest_sub = parse_synology_share_path("/" + dest_base_path.strip("/"))
        dest_parts = [p for p in (dest_sub, rel) if p]
        dest_remote = f"{dest_name}:{dest_share}/" + "/".join(dest_parts)
    cmd = build_rclone_cmd(
        src_remote,
        dest_remote,
        delete_on_dest=delete_on_dest,
        size_only=size_only,
        bandwidth_limit_kb=bandwidth_limit_kb,
        filter_file=filter_file,
        extra_excludes=extra_excludes,
        verso_s3=verso_s3,
    )
    logger.info("nas_sync rclone: %s %s -> %s", cmd[1], src_remote, dest_remote)
    return await esegui_rclone(
        cmd, cfg_path, on_event=on_event, cancel_check=cancel_check, process_registry=process_registry
    )
