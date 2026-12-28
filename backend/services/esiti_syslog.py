"""Esiti dei lavori verso un collettore dei backup (Graylog di Domarc → modulo backup di Radar).

Riccardo, 09/12/2026: DA-REPL deve mandare a Graylog «oltre che al loro sistema» (il syslog
remoto, che va al Wazuh del cliente) e «anche gli eventi di successo». Il syslog remoto manda
il registro tecnico intero e una destinazione sola; questo manda UNA riga per ogni lavoro finito,
riuscito o no, nel formato di Proxreporter che Graylog e Radar leggono già:

    <pri>1 <ora UTC> <host> da-repl <pid> DAREPL_JOB_RESULT - {json}

(porta 4514 di Graylog, TCP). Il cliente non lo sa nessuno sull'appliance: si scrive nelle
impostazioni (codice del gestionale, stringa: gli zeri iniziali contano).

Nasce spento. L'invio non ferma mai il lavoro: gira in un thread, gli errori si contano e si
vedono in Impostazioni, non si scrivono nel log.
"""
from __future__ import annotations

import json
import os
import socket
import threading
from datetime import datetime, timezone
from typing import Any, Dict, Optional

TIPO = "DAREPL_JOB_RESULT"
APP = "da-repl"
_FACILITY_LOCAL0 = 16
_SEVERITA = {"success": 6, "warning": 4, "failed": 3}
_ESITI = {"success": "success", "ok": "success", "completed": "success",
          "warning": "warning", "partial": "warning",
          "failed": "failed", "error": "failed", "failure": "failed"}

_cfg: Dict[str, Any] = {"enabled": False}
_stato: Dict[str, Any] = {"inviati": 0, "errori": 0, "ultimo_errore": None, "ultimo_errore_quando": None}
_lock = threading.Lock()


def _versione() -> str:
    try:
        from main import app  # noqa: PLC0415
        return str(app.version)
    except Exception:  # noqa: BLE001 - la versione è un di più
        return ""


def esito(status: str) -> str:
    return _ESITI.get((status or "").strip().lower(), "warning")


def payload(dati: Dict[str, Any], cfg: Dict[str, Any], adesso: Optional[datetime] = None) -> Dict[str, Any]:
    adesso = adesso or datetime.now(timezone.utc)
    # Un lavoro letto dopo (i task del PBS) porta la sua ora di fine: UTC senza fuso.
    finito = dati.get("ended_at")
    if isinstance(finito, datetime):
        fine_dt = finito if finito.tzinfo else finito.replace(tzinfo=timezone.utc)
    else:
        fine_dt = adesso
    fine = fine_dt.isoformat()
    durata = dati.get("duration")
    inizio = None
    if isinstance(durata, (int, float)) and durata >= 0:
        inizio = datetime.fromtimestamp(fine_dt.timestamp() - durata, tz=timezone.utc).isoformat()
    job_id = dati.get("job_id")
    return {
        "message_type": TIPO,
        "version": _versione(),
        "timestamp": adesso.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
        "client": {"code": str(cfg.get("cliente_codice") or ""), "name": str(cfg.get("cliente_nome") or "")},
        "agent_hostname": socket.gethostname(),
        "status": esito(str(dati.get("status") or "")),
        "job_name": str(dati.get("job_name") or ""),
        "job_id": f"{dati.get('job_type') or 'job'}-{job_id}" if job_id is not None else "",
        "job_type": str(dati.get("job_type") or ""),
        "start_time": inizio,
        "end_time": fine,
        "duration_s": durata,
        # «source» lo usa Graylog per il mittente: qui si chiama job_source (3.29.1, in un'installazione il
        # mittente in Graylog era diventato «pve-a:ZFS/vm-103-disk-0»)
        "job_source": dati.get("source"),
        "job_destination": dati.get("destination"),
        "transferred": dati.get("transferred"),
        "vm_name": dati.get("vm_name"),
        "vm_id": dati.get("vm_id"),
        "error": (str(dati.get("error"))[:500] if dati.get("error") else None),
        "scheduled": bool(dati.get("is_scheduled")),
    }


def riga(p: Dict[str, Any]) -> bytes:
    pri = _FACILITY_LOCAL0 * 8 + _SEVERITA.get(p["status"], 4)
    corpo = json.dumps(p, separators=(",", ":"), default=str)
    return f"<{pri}>1 {p['timestamp']} {p['agent_hostname']} {APP} {os.getpid()} {TIPO} - {corpo}".encode(
        "utf-8", "replace")


def spedisci(host: str, port: int, protocollo: str, dati: bytes) -> None:
    """Invia o solleva OSError (lo usa anche «Prova»)."""
    if protocollo == "tcp":
        with socket.create_connection((host, int(port)), timeout=5) as s:
            s.sendall(dati + b"\n")
    else:
        famiglia = socket.getaddrinfo(host, int(port), type=socket.SOCK_DGRAM)[0][0]
        with socket.socket(famiglia, socket.SOCK_DGRAM) as s:
            s.settimeout(5)
            s.sendto(dati[:60000], (host, int(port)))


def _invia(cfg: Dict[str, Any], dati: bytes) -> None:
    try:
        spedisci(cfg["host"], cfg["port"], cfg["protocol"], dati)
        with _lock:
            _stato["inviati"] += 1
    except Exception as e:  # noqa: BLE001 - un esito non spedito non rompe il lavoro
        with _lock:
            _stato["errori"] += 1
            _stato["ultimo_errore"] = f"{type(e).__name__}: {e}"[:200]
            _stato["ultimo_errore_quando"] = datetime.utcnow().isoformat() + "Z"


def registra(**dati: Any) -> bool:
    """Chiamato a fine di ogni lavoro (da `send_job_notification`). True se è partito."""
    cfg = dict(_cfg)
    if not cfg.get("enabled") or not cfg.get("host"):
        return False
    try:
        corpo = riga(payload(dati, cfg))
    except Exception as e:  # noqa: BLE001
        with _lock:
            _stato["errori"] += 1
            _stato["ultimo_errore"] = f"{type(e).__name__}: {e}"[:200]
        return False
    threading.Thread(target=_invia, args=(cfg, corpo), daemon=True, name="esiti-syslog").start()
    return True


def applica(cfg: Dict[str, Any]) -> bool:
    global _cfg
    _cfg = dict(cfg)
    return bool(_cfg.get("enabled") and _cfg.get("host"))


CHIAVI = {
    "enabled": ("syslog_esiti_enabled", "false"),
    "host": ("syslog_esiti_host", ""),
    "port": ("syslog_esiti_port", "4514"),
    "protocol": ("syslog_esiti_protocol", "tcp"),
    "cliente_codice": ("syslog_esiti_cliente_codice", ""),
    "cliente_nome": ("syslog_esiti_cliente_nome", ""),
}


def leggi_config(db) -> Dict[str, Any]:
    from database import SystemConfig

    righe = {c.key: c.value for c in db.query(SystemConfig).filter(SystemConfig.category == "syslog").all()}
    v = {k: (righe.get(chiave) or predefinito) for k, (chiave, predefinito) in CHIAVI.items()}
    try:
        porta = int(v["port"])
    except ValueError:
        porta = 4514
    protocollo = str(v["protocol"]).lower()
    return {
        "enabled": str(v["enabled"]).lower() == "true",
        "host": str(v["host"]).strip(),
        "port": porta,
        "protocol": protocollo if protocollo in ("udp", "tcp") else "tcp",
        "cliente_codice": str(v["cliente_codice"]).strip(),
        "cliente_nome": str(v["cliente_nome"]).strip(),
    }


def applica_da_db(db) -> bool:
    return applica(leggi_config(db))


def stato() -> Dict[str, Any]:
    with _lock:
        return {"attivo": bool(_cfg.get("enabled") and _cfg.get("host")), **_stato}


def prova(cfg: Dict[str, Any]) -> None:
    p = payload({"job_name": "Prova DA-REPL", "status": "success", "job_type": "prova"}, cfg)
    spedisci(cfg["host"], cfg["port"], cfg["protocol"], riga(p))
