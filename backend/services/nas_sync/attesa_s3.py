"""Job verso S3 in attesa quando il bucket non risponde (Riccardo, 10/12/2026, tappa 1).

Un `rclone copy` riprende da solo da dove si era fermato, perché manda solo i file
che mancano nel bucket: per resistere a un blocco di S3 basta riprovare. Se
l'errore è di rete o del servizio S3 (non di credenziali, non della sorgente) il
job non va in «failed» ma in «waiting_s3», e lo scheduler lo rilancia con attese
crescenti. Lo stato sta in `run_state["attesa_s3"]`: nessuna colonna nuova.

Avviso una volta sola dopo DAPX_ATTESA_S3_AVVISO_ORE ore (predefinito 6), e un
avviso di ritorno in pari quando una corsa riesce dopo un'attesa avvisata.
"""

from __future__ import annotations

import asyncio
import copy
import os
from datetime import datetime, timedelta

STATO = "waiting_s3"
CHIAVE = "attesa_s3"

# Attese fra un tentativo e il successivo, in minuti; dopo l'ultima si resta lì.
ATTESE_MIN = (5, 15, 30, 60)

# Frasi della libreria S3 di rclone: vengono solo dal lato S3. Provato il 10/12 nel container di prova
# di Domarc con porta chiusa, host spento e nome inesistente: sempre «RequestError: send request failed».
_SEGNI_S3 = (
    "requesterror: send request failed",
    "serviceunavailable",
    "slowdown",
    "requesttimeout",
    "internalerror",
)

# Errori di rete generici: valgono solo se nel testo c'è l'indirizzo dell'S3, perché
# gli stessi errori li dà anche un NAS sorgente spento.
_SEGNI_RETE = (
    "dial tcp",
    "connection refused",
    "connection reset",
    "no such host",
    "i/o timeout",
    "tls handshake timeout",
    "context deadline exceeded",
    "network is unreachable",
    "no route to host",
    "status code: 502",
    "status code: 503",
    "status code: 504",
)

# Errori che riprovare non sistema: si va in «failed» come prima.
_SEGNI_DEFINITIVI = (
    "accessdenied",
    "access denied",
    "invalidaccesskeyid",
    "signaturedoesnotmatch",
    "nosuchbucket",
    "status code: 403",
    "status code: 404",
    "nt_status",          # errori SMB della sorgente
    "password o chiave segreta mancante",
)


def ore_avviso() -> float:
    try:
        return max(0.5, float(os.environ.get("DAPX_ATTESA_S3_AVVISO_ORE", "6")))
    except ValueError:
        return 6.0


def e_blocco_s3(testo_errore: str, host_s3: str | None = None) -> bool:
    """True se l'errore è di rete o del servizio S3 e conviene riprovare."""
    t = (testo_errore or "").lower()
    if any(s in t for s in _SEGNI_DEFINITIVI):
        return False
    if any(s in t for s in _SEGNI_S3):
        return True
    host = (host_s3 or "").strip().lower()
    return bool(host) and host in t and any(s in t for s in _SEGNI_RETE)


def attesa(run_state: dict) -> dict | None:
    return (run_state or {}).get(CHIAVE)


def entra_o_prosegui(run_state: dict, errore: str, adesso: datetime) -> dict:
    """Registra un tentativo non riuscito; ritorna il run_state nuovo."""
    s = copy.deepcopy(run_state or {})
    a = dict(s.get(CHIAVE) or {})
    if not a.get("dal"):
        a["dal"] = adesso.isoformat()
        a["tentativi"] = 0
        a["avvisato"] = False
    a["tentativi"] = int(a.get("tentativi") or 0) + 1
    minuti = ATTESE_MIN[min(a["tentativi"] - 1, len(ATTESE_MIN) - 1)]
    a["prossimo"] = (adesso + timedelta(minutes=minuti)).isoformat()
    a["ultimo_errore"] = (errore or "")[-500:]
    s[CHIAVE] = a
    return s


def da_avvisare(run_state: dict, adesso: datetime) -> bool:
    a = attesa(run_state)
    if not a or a.get("avvisato"):
        return False
    return adesso - datetime.fromisoformat(a["dal"]) >= timedelta(hours=ore_avviso())


def segna_avvisato(run_state: dict) -> dict:
    s = copy.deepcopy(run_state or {})
    if CHIAVE in s:
        s[CHIAVE] = {**s[CHIAVE], "avvisato": True}
    return s


def esci(run_state: dict) -> tuple[dict, dict | None]:
    """Toglie l'attesa; ritorna (run_state nuovo, attesa com'era o None)."""
    s = copy.deepcopy(run_state or {})
    return s, s.pop(CHIAVE, None)


def scaduto(run_state: dict, adesso: datetime) -> bool:
    """True se è ora di riprovare."""
    a = attesa(run_state)
    if not a or not a.get("prossimo"):
        return False
    return adesso >= datetime.fromisoformat(a["prossimo"])


def durata_testo(dal_iso: str, adesso: datetime) -> str:
    minuti = int((adesso - datetime.fromisoformat(dal_iso)).total_seconds() // 60)
    if minuti < 60:
        return f"{minuti} min"
    return f"{minuti // 60} h {minuti % 60:02d} min"


async def s3_raggiungibile(host: str, porta: int, attesa_sec: float = 10.0) -> bool:
    """Apre e chiude una connessione TCP verso l'S3.

    Prova del 10/12 a Domarc: con RustFS fermo rclone ritentava ogni file per oltre
    9 minuti prima di arrendersi; il controllo prima di ogni passo fa entrare il job
    in attesa in pochi secondi.
    """
    try:
        _, scrittore = await asyncio.wait_for(asyncio.open_connection(host, porta), attesa_sec)
    except (OSError, asyncio.TimeoutError):
        return False
    scrittore.close()
    try:
        await scrittore.wait_closed()
    except OSError:
        pass
    return True
