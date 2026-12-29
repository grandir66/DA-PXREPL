"""Due copie di NAS non scrivono nella stessa cartella (29/12/2026).

Se una delle due è speculare, toglie i file dell'altra: a ogni giro le due copie si
cancellano a vicenda. Per i bucket S3 c'è già la regola di `destinazione_s3.py`.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from database import FileEndpoint, FileEndpointType
from services.nas_sync.capabilities import ENGINE_DIRECT
from services.nas_sync.engine_direct_rsync import build_dest_rsync_url
from services.nas_sync.models import NasSyncJob
from services.nas_sync.smb_origine import remoto_destinazione


def cartelle_finali(dest: FileEndpoint, engine: str | None, base: str, percorsi: list[str]) -> list[str]:
    """«host/condivisa/…» per ogni cartella scelta, uguale per rsync e SMB. Minuscole: via SMB non contano."""
    fuori = []
    for percorso in percorsi or []:
        try:
            if engine == ENGINE_DIRECT:
                fine = build_dest_rsync_url(dest, percorso, base or "").split("://", 1)[1].split("/", 1)[1]
            else:
                fine = remoto_destinazione(dest, base or "", percorso.strip("/"))
        except ValueError:
            continue  # destinazione incompleta: lo dice già la verifica del job
        fuori.append(f"{dest.host}/{fine.strip('/')}".lower())
    return fuori


def controlla_sovrapposte(
    db: Session, dest: FileEndpoint, engine: str | None, base: str, percorsi: list[str], escluso: int | None = None,
) -> None:
    """Solleva ValueError se un altro job scrive nella stessa cartella, o in una dentro l'altra."""
    if dest.endpoint_type == FileEndpointType.S3:
        return
    mie = cartelle_finali(dest, engine, base, percorsi)
    for altro in db.query(NasSyncJob).all():
        ep = db.query(FileEndpoint).filter(FileEndpoint.id == altro.dest_endpoint_id).first()
        if altro.id == escluso or not ep or ep.endpoint_type == FileEndpointType.S3:
            continue
        for sua in cartelle_finali(ep, altro.resolved_engine, altro.dest_base_path or "", altro.source_paths or []):
            for mia in mie:
                if (mia + "/").startswith(sua + "/") or (sua + "/").startswith(mia + "/"):
                    raise ValueError(
                        f"La copia finirebbe in «{mia}», dove scrive già il job «{altro.name}» («{sua}»): "
                        "scegli un'altra cartella di destinazione"
                    )
