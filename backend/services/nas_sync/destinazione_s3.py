"""Dove finiscono le copie verso S3: una cartella per job dentro il bucket.

Riccardo, 10/12/2026: su un bucket generale convergono più job, anche da NAS
diversi, ognuno nella sua cartella e con la sua pianificazione. (La regola «un
bucket per NAS» della 3.39.4 è durata un'ora: non reggeva all'uso vero.) Blocco
e scadenza restano del bucket intero, quindi valgono per tutti i job che ci
scrivono. La cartella la sceglie il prodotto dal nome del job e poi non cambia:
spostarla lascerebbe le copie vecchie, bloccate, sotto il nome di prima.
"""

from __future__ import annotations

import re
import unicodedata

from sqlalchemy.orm import Session

from services.nas_sync.models import NasSyncJob


def cartella_dal_nome(nome: str) -> str:
    """«Ufficio Tecnico (dati)» → «ufficio-tecnico-dati». Solleva ValueError se non resta niente."""
    piatto = unicodedata.normalize("NFKD", nome or "").encode("ascii", "ignore").decode()
    cartella = re.sub(r"[^a-z0-9]+", "-", piatto.lower()).strip("-")[:60].strip("-")
    if not cartella:
        raise ValueError("Dal nome del job non si ricava una cartella: usa lettere o numeri")
    return cartella


def controlla_destinazione(db: Session, dest_id: int, cartella: str) -> None:
    """Due job non scrivono nella stessa cartella dello stesso bucket."""
    for altro in db.query(NasSyncJob).filter(NasSyncJob.dest_endpoint_id == dest_id).all():
        if (altro.dest_base_path or "").strip("/") == cartella:
            raise ValueError(
                f"Nel bucket la cartella «{cartella}» è già del job «{altro.name}»: cambia il nome del job"
            )
