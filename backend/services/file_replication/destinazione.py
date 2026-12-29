"""Dove finisce ogni cartella di una copia verso QNAP, e chi ci scrive già (29/12/2026).

Da un Synology si ricrea la struttura sotto la condivisa; dalle altre origini ogni cartella va
in quella scelta, col suo ultimo nome. Due origini nella stessa cartella si mescolano, e con la
copia speculare si cancellano a vicenda: si rifiutano.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from database import FileEndpoint, FileEndpointType, FileReplicationJob
from services.file_replication.path_utils import (
    normalize_qnap_dest_share,
    normalize_qnap_staging_path,
    synology_to_qnap_dest_path,
)


def base_destinazione(source: FileEndpoint, percorso: str) -> str:
    """La sottocartella scelta si tiene; da un Synology conta solo la condivisa."""
    if source.endpoint_type == FileEndpointType.SYNOLOGY:
        return normalize_qnap_dest_share(percorso)
    return normalize_qnap_staging_path(percorso)


def cartella_finale(source: FileEndpoint, src_path: str, base: str) -> str:
    base = base.rstrip("/")
    if source.endpoint_type == FileEndpointType.SYNOLOGY:
        return synology_to_qnap_dest_path(src_path, base)
    return f"{base}/{src_path.strip('/').split('/')[-1] or 'data'}/"


def _sovrapposte(a: str, b: str) -> bool:
    a, b = a.lower(), b.lower()
    return a.startswith(b) or b.startswith(a)


def controlla_nel_job(source: FileEndpoint, base: str, percorsi: list[str]) -> list[tuple[str, str]]:
    """(origine, destinazione) per ogni cartella; ValueError se due finiscono insieme."""
    viste: list[tuple[str, str]] = []
    for percorso in percorsi or []:
        fine = cartella_finale(source, percorso, base)
        for altro, sua in viste:
            if _sovrapposte(fine, sua):
                raise ValueError(
                    f"Le cartelle «{altro}» e «{percorso}» finirebbero insieme in «{fine}»: "
                    "mettile in due job con destinazioni diverse"
                )
        viste.append((percorso, fine))
    return viste


def controlla_destinazioni(
    db: Session, source: FileEndpoint, dest: FileEndpoint, base: str, percorsi: list[str], escluso: int | None = None,
) -> None:
    """ValueError se due cartelle finiscono insieme, nel job o con un altro job sullo stesso QNAP."""
    mie = controlla_nel_job(source, base, percorsi)
    for altro in db.query(FileReplicationJob).all():
        ep = db.query(FileEndpoint).filter(FileEndpoint.id == altro.dest_endpoint_id).first()
        origine = db.query(FileEndpoint).filter(FileEndpoint.id == altro.source_endpoint_id).first()
        if altro.id == escluso or not ep or not origine or ep.host.lower() != dest.host.lower():
            continue
        for percorso in altro.source_paths or []:
            sua = cartella_finale(origine, percorso, altro.dest_staging_path)
            for _, mia in mie:
                if _sovrapposte(mia, sua):
                    raise ValueError(
                        f"La copia finirebbe in «{mia}», dove scrive già il job «{altro.name}» («{sua}»): "
                        "scegli un'altra cartella di destinazione"
                    )
