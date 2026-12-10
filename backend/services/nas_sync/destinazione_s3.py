"""Dove finiscono le copie verso S3: un bucket per NAS di origine, una cartella per job.

Deciso da Riccardo il 10/12/2026. Blocco e scadenza sono del bucket intero, quindi
due NAS nello stesso bucket avrebbero per forza la stessa conservazione e la stessa
chiave. La cartella la sceglie il prodotto dal nome del job e poi non cambia:
spostarla lascerebbe le copie vecchie, bloccate, sotto il nome di prima.
"""

from __future__ import annotations

import re
import unicodedata

from sqlalchemy.orm import Session

from database import FileEndpoint
from services.nas_sync.models import NasSyncJob


def cartella_dal_nome(nome: str) -> str:
    """«Ufficio Tecnico (dati)» → «ufficio-tecnico-dati». Solleva ValueError se non resta niente."""
    piatto = unicodedata.normalize("NFKD", nome or "").encode("ascii", "ignore").decode()
    cartella = re.sub(r"[^a-z0-9]+", "-", piatto.lower()).strip("-")[:60].strip("-")
    if not cartella:
        raise ValueError("Dal nome del job non si ricava una cartella: usa lettere o numeri")
    return cartella


def controlla_destinazione(db: Session, source_id: int, dest_id: int, cartella: str) -> None:
    """Un bucket serve un solo NAS, e due job non scrivono nella stessa cartella."""
    for altro in db.query(NasSyncJob).filter(NasSyncJob.dest_endpoint_id == dest_id).all():
        if altro.source_endpoint_id != source_id:
            nas = db.query(FileEndpoint).filter(FileEndpoint.id == altro.source_endpoint_id).first()
            nome = (nas.name or nas.host) if nas else f"endpoint {altro.source_endpoint_id}"
            raise ValueError(
                f"Questo bucket riceve già le copie di «{nome}»: ogni NAS ha il suo bucket"
            )
        if (altro.dest_base_path or "").strip("/") == cartella:
            raise ValueError(
                f"Nel bucket la cartella «{cartella}» è già del job «{altro.name}»: cambia il nome del job"
            )
