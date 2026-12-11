"""Registro degli accessi all'interfaccia (tabella `accessi`).

Riccardo, 11/12/2026: «registrare in un archivio locale indirizzi IP, nome
utente e MAC address della macchina vista, accessi falliti ed eseguiti»; ci si
costruira' sopra il blocco automatico di chi prova a entrare.

Una riga per tentativo concluso: `riuscito` quando si apre la sessione,
`fallito` per password o codice sbagliati. Lo chiama `log_audit` in
`routers/auth.py`, da cui passano gia' tutti gli esiti.

Il MAC si legge dalla tabella dei vicini del sistema (`ip neigh`): c'e' solo
per chi sta sulla stessa rete del CT. Per chi arriva da un'altra rete il
sistema vede il router, non la macchina: il campo resta vuoto, non si scrive
il MAC del router al posto suo.

Il registro non deve mai far fallire un accesso: ogni errore qui finisce nel
log e basta.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
import subprocess
from typing import Optional

from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# azione di audit -> esito nel registro
RIUSCITI = {"login_success", "login_2fa_success"}
FALLITI = {"login_failed", "login_2fa_failed"}

_MAC = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")


def mac_di(ip: Optional[str]) -> Optional[str]:
    """MAC dell'indirizzo, se e' un vicino diretto; altrimenti None."""
    if not ip:
        return None
    try:
        indirizzo = ipaddress.ip_address(ip.split("%", 1)[0])
    except ValueError:
        return None
    mappato = getattr(indirizzo, "ipv4_mapped", None)
    if mappato is not None:
        indirizzo = mappato
    if indirizzo.is_loopback:
        return None
    try:
        esito = subprocess.run(
            ["ip", "-j", "neigh", "show", str(indirizzo)],
            capture_output=True, text=True, timeout=2,
        )
        if esito.returncode != 0 or not esito.stdout.strip():
            return None
        for voce in json.loads(esito.stdout):
            mac = str(voce.get("lladdr") or "").lower()
            if _MAC.match(mac):
                return mac
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        logger.debug("MAC di %s non letto: %s", ip, exc)
    return None


def registra(
    db: Session,
    esito: str,
    username: Optional[str],
    ip: Optional[str],
    motivo: Optional[str] = None,
    user_id: Optional[int] = None,
    user_agent: Optional[str] = None,
) -> None:
    from database import AccessoRegistrato

    try:
        riga = AccessoRegistrato(
            esito=esito,
            username=(username or "")[:150] or None,
            user_id=user_id,
            ip=ip,
            mac=mac_di(ip),
            motivo=(motivo or "")[:200] or None,
            user_agent=(user_agent or "")[:300] or None,
        )
        # Punto di salvataggio: se la riga non entra, la sessione del login
        # resta buona e l'accesso prosegue.
        with db.begin_nested():
            db.add(riga)
    except Exception as exc:  # noqa: BLE001 — vedi la nota in testa al file
        logger.error("Registro accessi: riga non scritta (%s da %s): %s", esito, ip, exc)


def da_audit(
    db: Session,
    azione: str,
    user_id: Optional[int],
    username: Optional[str],
    ip: Optional[str],
    dettagli: Optional[str],
    user_agent: Optional[str] = None,
) -> None:
    """Chiamata da `log_audit`: scrive solo per gli esiti di accesso."""
    if azione in RIUSCITI:
        esito = "riuscito"
    elif azione in FALLITI:
        esito = "fallito"
    else:
        return
    if not username and user_id is not None:
        try:
            from database import User
            utente = db.query(User).filter(User.id == user_id).first()
            username = utente.username if utente else None
        except Exception as exc:  # noqa: BLE001
            logger.debug("Registro accessi: utente %s non letto: %s", user_id, exc)
    registra(db, esito, username, ip, motivo=dettagli, user_id=user_id, user_agent=user_agent)
