"""Installer di Salvanza tenuti da DA-PXREPL e offerti come download.

La versione la sceglie un amministratore (`client_salvanza_versione`); nessun aggiornamento
automatico. Il file si prende dal rilascio di `Salvanza/salvanza_client` su GitHub, oppure si
carica a mano, e in entrambi i casi si confronta con l'impronta di `SHA256SUMS.txt` dello stesso
rilascio. Se non coincide il file si scarta.

Limite dichiarato: l'impronta viene dallo stesso rilascio del file. Protegge da un download
rovinato, non da un rilascio manomesso alla fonte. L'attestazione di provenienza di GitHub non
si verifica qui (servirebbe un programma in più sull'appliance).
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import tempfile
from typing import Dict, List, Optional

from services.client_salvanza import nomi

logger = logging.getLogger(__name__)

RILASCI = "https://github.com/Salvanza/salvanza_client/releases/download"
CHIAVE_VERSIONE = "client_salvanza_versione"
MAX_BYTE = 300 * 1024 * 1024
_HEX = re.compile(r"^[0-9a-f]{64}$")


class ErroreInstaller(Exception):
    pass


def cartella_base() -> str:
    from database import get_default_db_path  # noqa: PLC0415
    return os.path.join(os.path.dirname(get_default_db_path()), "client-salvanza")


def nome_msi(versione: str) -> str:
    return f"Salvanza-{nomi.versione(versione)}-windows-x64.msi"


def cartella(versione: str) -> str:
    return os.path.join(cartella_base(), nomi.versione(versione))


def impronta_attesa(sums: str, nome_file: str) -> str:
    """L'impronta del file da `SHA256SUMS.txt` (righe «<hex>  <nome>», anche «*<nome>»)."""
    for riga in (sums or "").splitlines():
        pezzi = riga.strip().split()
        if len(pezzi) == 2 and pezzi[1].lstrip("*") == nome_file and _HEX.match(pezzi[0].lower()):
            return pezzi[0].lower()
    raise ErroreInstaller(f"{nome_file} non è elencato in SHA256SUMS.txt")


def sha256_file(percorso: str) -> str:
    h = hashlib.sha256()
    with open(percorso, "rb") as f:
        for blocco in iter(lambda: f.read(1024 * 1024), b""):
            h.update(blocco)
    return h.hexdigest()


def _registra(versione: str, tmp: str, attesa: str) -> str:
    """Controlla l'impronta del file temporaneo e lo mette al suo posto, altrimenti lo scarta."""
    trovata = sha256_file(tmp)
    if trovata != attesa:
        os.unlink(tmp)
        raise ErroreInstaller("l'impronta del file non coincide con SHA256SUMS.txt: file scartato")
    dest = cartella(versione)
    os.makedirs(dest, exist_ok=True)
    finale = os.path.join(dest, nome_msi(versione))
    os.replace(tmp, finale)
    with open(os.path.join(dest, "impronta.txt"), "w") as f:
        f.write(f"{attesa}  {nome_msi(versione)}\n")
    logger.info("client_salvanza: installer %s registrato, impronta %s", nome_msi(versione), attesa[:16])
    return finale


def _tmp() -> str:
    os.makedirs(cartella_base(), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".scarico-", dir=cartella_base())
    os.close(fd)
    return tmp


async def scarica(versione: str) -> str:
    """Scarica dal rilascio GitHub l'MSI Windows x64 e lo controlla. Restituisce il percorso."""
    import httpx  # noqa: PLC0415
    versione = nomi.versione(versione)
    base = f"{RILASCI}/v{versione}"
    async with httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(60.0, read=300.0)) as c:
        r = await c.get(f"{base}/SHA256SUMS.txt")
        if r.status_code != 200:
            raise ErroreInstaller(f"SHA256SUMS.txt della versione {versione} non trovato (HTTP {r.status_code})")
        attesa = impronta_attesa(r.text, nome_msi(versione))
        tmp = _tmp()
        try:
            dimensione = 0
            async with c.stream("GET", f"{base}/{nome_msi(versione)}") as s:
                if s.status_code != 200:
                    raise ErroreInstaller(f"{nome_msi(versione)} non trovato (HTTP {s.status_code})")
                with open(tmp, "wb") as f:
                    async for blocco in s.aiter_bytes(1024 * 1024):
                        dimensione += len(blocco)
                        if dimensione > MAX_BYTE:
                            raise ErroreInstaller("file troppo grande")
                        f.write(blocco)
            return _registra(versione, tmp, attesa)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)


def carica(versione: str, contenuto_msi: bytes, sums: str) -> str:
    """Caricamento a mano (appliance senza accesso a GitHub), stesso controllo dell'impronta."""
    versione = nomi.versione(versione)
    if len(contenuto_msi) > MAX_BYTE:
        raise ErroreInstaller("file troppo grande")
    attesa = impronta_attesa(sums, nome_msi(versione))
    tmp = _tmp()
    try:
        with open(tmp, "wb") as f:
            f.write(contenuto_msi)
        return _registra(versione, tmp, attesa)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def msi_pronto(versione: str) -> Optional[str]:
    """Percorso dell'MSI se c'è e la sua impronta coincide ancora con quella registrata."""
    try:
        dest = cartella(versione)
    except Exception:  # versione non valida
        return None
    finale = os.path.join(dest, nome_msi(versione))
    nota = os.path.join(dest, "impronta.txt")
    if not (os.path.isfile(finale) and os.path.isfile(nota)):
        return None
    with open(nota) as f:
        attesa = (f.read().split() or [""])[0]
    return finale if sha256_file(finale) == attesa else None


def versioni_presenti() -> List[Dict[str, str]]:
    base = cartella_base()
    if not os.path.isdir(base):
        return []
    out = []
    for v in sorted(os.listdir(base)):
        nota = os.path.join(base, v, "impronta.txt")
        if os.path.isfile(nota):
            with open(nota) as f:
                out.append({"versione": v, "impronta": (f.read().split() or [""])[0]})
    return out


def versione_scelta(db) -> Optional[str]:
    from database import SystemConfig  # noqa: PLC0415
    riga = db.query(SystemConfig).filter(SystemConfig.key == CHIAVE_VERSIONE).first()
    return (riga.value or None) if riga else None


def scegli_versione(db, versione: str) -> None:
    from database import SystemConfig  # noqa: PLC0415
    versione = nomi.versione(versione)
    riga = db.query(SystemConfig).filter(SystemConfig.key == CHIAVE_VERSIONE).first()
    if not riga:
        riga = SystemConfig(key=CHIAVE_VERSIONE, value_type="string", category="pbs",
                            description="Versione di Salvanza messa nei pacchetti dei PC")
        db.add(riga)
    riga.value = versione
    db.commit()
