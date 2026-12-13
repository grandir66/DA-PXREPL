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
from typing import Any, Dict, List, Optional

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


# Un file del rilascio per sistema. Linux e macOS usano l'archivio del servizio (senza app):
# va su qualunque distribuzione e si configura con lo stesso file di impostazioni (Riccardo, 13/12).
SISTEMI = {
    "windows": "Salvanza-{v}-windows-x64.msi",
    "linux-x64": "salvanza-service-{v}-linux-x64.tar.gz",
    "linux-arm64": "salvanza-service-{v}-linux-arm64.tar.gz",
    "macos-arm64": "salvanza-service-{v}-macos-arm64.tar.gz",
    "macos-x64": "salvanza-service-{v}-macos-x64.tar.gz",
}


def nome_file(versione: str, sistema: str = "windows") -> str:
    if sistema not in SISTEMI:
        raise ErroreInstaller("sistema non previsto")
    return SISTEMI[sistema].format(v=nomi.versione(versione))


def nome_msi(versione: str) -> str:
    return nome_file(versione, "windows")


def sistema_del_file(versione: str, nome: str) -> str:
    for sis in SISTEMI:
        if nome_file(versione, sis) == nome:
            return sis
    raise ErroreInstaller("il file non è uno degli installer previsti per questa versione")


def _impronte(versione: str) -> Dict[str, str]:
    """Le impronte registrate della versione: {nome file: impronta}."""
    nota = os.path.join(cartella(versione), "impronta.txt")
    out: Dict[str, str] = {}
    if os.path.isfile(nota):
        with open(nota) as f:
            for riga in f:
                pezzi = riga.split()
                if len(pezzi) == 2:
                    out[pezzi[1]] = pezzi[0]
    return out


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


def _registra(versione: str, tmp: str, attesa: str, sistema: str = "windows") -> str:
    """Controlla l'impronta del file temporaneo e lo mette al suo posto, altrimenti lo scarta."""
    trovata = sha256_file(tmp)
    if trovata != attesa:
        os.unlink(tmp)
        raise ErroreInstaller("l'impronta del file non coincide con SHA256SUMS.txt: file scartato")
    dest = cartella(versione)
    os.makedirs(dest, exist_ok=True)
    nome = nome_file(versione, sistema)
    finale = os.path.join(dest, nome)
    os.replace(tmp, finale)
    impronte = _impronte(versione)
    impronte[nome] = attesa
    with open(os.path.join(dest, "impronta.txt"), "w") as f:
        for n in sorted(impronte, key=lambda x: (not x.endswith(".msi"), x)):
            f.write(f"{impronte[n]}  {n}\n")
    logger.info("client_salvanza: installer %s registrato, impronta %s", nome, attesa[:16])
    return finale


def _tmp() -> str:
    os.makedirs(cartella_base(), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".scarico-", dir=cartella_base())
    os.close(fd)
    return tmp


async def scarica(versione: str) -> str:
    """Scarica dal rilascio GitHub i file di tutti i sistemi e li controlla.

    Restituisce il percorso dell'MSI Windows. Se un file non c'è o non torna, errore: meglio
    saperlo subito che a «Nuovo PC».
    """
    import httpx  # noqa: PLC0415
    versione = nomi.versione(versione)
    base = f"{RILASCI}/v{versione}"
    async with httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(60.0, read=300.0)) as c:
        r = await c.get(f"{base}/SHA256SUMS.txt")
        if r.status_code != 200:
            raise ErroreInstaller(f"SHA256SUMS.txt della versione {versione} non trovato (HTTP {r.status_code})")
        sums = r.text
        for sistema in SISTEMI:
            nome = nome_file(versione, sistema)
            attesa = impronta_attesa(sums, nome)
            tmp = _tmp()
            try:
                dimensione = 0
                async with c.stream("GET", f"{base}/{nome}") as s:
                    if s.status_code != 200:
                        raise ErroreInstaller(f"{nome} non trovato (HTTP {s.status_code})")
                    with open(tmp, "wb") as f:
                        async for blocco in s.aiter_bytes(1024 * 1024):
                            dimensione += len(blocco)
                            if dimensione > MAX_BYTE:
                                raise ErroreInstaller("file troppo grande")
                            f.write(blocco)
                _registra(versione, tmp, attesa, sistema)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
    return os.path.join(cartella(versione), nome_msi(versione))


def carica(versione: str, contenuto: bytes, sums: str, nome: Optional[str] = None) -> str:
    """Caricamento a mano (appliance senza accesso a GitHub), stesso controllo dell'impronta.

    `nome` è il nome del file caricato: dice per quale sistema è (di serie l'MSI Windows).
    """
    versione = nomi.versione(versione)
    sistema = sistema_del_file(versione, nome) if nome else "windows"
    if len(contenuto) > MAX_BYTE:
        raise ErroreInstaller("file troppo grande")
    attesa = impronta_attesa(sums, nome_file(versione, sistema))
    tmp = _tmp()
    try:
        with open(tmp, "wb") as f:
            f.write(contenuto)
        return _registra(versione, tmp, attesa, sistema)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def file_pronto(versione: str, sistema: str = "windows") -> Optional[str]:
    """Percorso del file del sistema se c'è e la sua impronta coincide ancora con quella registrata."""
    try:
        nome = nome_file(versione, sistema)
        dest = cartella(versione)
    except Exception:  # versione o sistema non validi
        return None
    finale = os.path.join(dest, nome)
    attesa = _impronte(versione).get(nome)
    if not (attesa and os.path.isfile(finale)):
        return None
    return finale if sha256_file(finale) == attesa else None


def msi_pronto(versione: str) -> Optional[str]:
    return file_pronto(versione, "windows")


def sistemi_pronti(versione: str) -> List[str]:
    nomi_reg = _impronte(versione) if versione else {}
    return [s for s in SISTEMI if versione and nome_file(versione, s) in nomi_reg and file_pronto(versione, s)]


def versioni_presenti() -> List[Dict[str, Any]]:
    base = cartella_base()
    if not os.path.isdir(base):
        return []
    out = []
    for v in sorted(os.listdir(base)):
        if not os.path.isfile(os.path.join(base, v, "impronta.txt")):
            continue
        imp = _impronte(v)
        try:
            msi = nome_msi(v)
        except Exception:
            continue
        sistemi = [s for s in SISTEMI if nome_file(v, s) in imp]
        out.append({"versione": v, "impronta": imp.get(msi, ""), "sistemi": sistemi})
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
