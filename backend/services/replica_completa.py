"""Replica completa dopo uno spostamento, senza restare scoperti (3.36.0).

Riccardo, 9 dicembre 2026: il job si lega all'id della VM «anche a costo di
rigenerare la replica da zero». Rifare da zero con `syncoid --force-delete`
cancella la destinazione PRIMA di copiare: per tutta la durata della copia la
replica non esiste. Qui la destinazione vecchia si mette da parte con un altro
nome, si copia da capo, e la vecchia si toglie solo a copia riuscita; se la
copia fallisce torna al suo posto.

Una replica completa alla volta (`SEMAFORO_COMPLETE`): svuotare un nodo non
deve far partire dieci copie intere insieme sul collegamento.

Se sulla destinazione non c'è spazio per tenere la vecchia, si rifà sul posto
come prima, e lo si scrive nel registro della corsa.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shlex
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

from services import argomenti_sicuri

logger = logging.getLogger("dapx.replica_completa")

SEMAFORO_COMPLETE = asyncio.Semaphore(1)
MARGINE = 1.05
_VECCHIA = re.compile(r"-dapx-vecchio-\d{8}-\d{6}$")


def automatica_accesa() -> bool:
    """La replica completa dopo uno spostamento parte da sola (decisione di
    Riccardo del 09/12/2026). Si spegne con `DAPX_COMPLETA_AUTOMATICA=0`."""
    return os.environ.get("DAPX_COMPLETA_AUTOMATICA", "1").strip() not in ("0", "false", "no")


def nome_vecchia(dataset: str, adesso: Optional[datetime] = None) -> str:
    return f"{dataset}-dapx-vecchio-{(adesso or datetime.utcnow()).strftime('%Y%m%d-%H%M%S')}"


def e_vecchia(dataset: str) -> bool:
    return bool(_VECCHIA.search(dataset or ""))


def quando_vecchia(dataset: str) -> datetime:
    """L'ora (UTC) in cui è stata messa da parte, scritta nel suo nome."""
    return datetime.strptime(_VECCHIA.search(dataset).group(0), "-dapx-vecchio-%Y%m%d-%H%M%S")


def spazio_basta(libero: Optional[int], serve: Optional[int]) -> bool:
    """«Non so» non è «basta»."""
    if libero is None or serve is None:
        return False
    return libero >= serve * MARGINE


async def _ssh(ssh_service, nodo, comando: str, timeout: int = 60):
    return await ssh_service.execute(
        hostname=nodo.hostname,
        command=comando,
        port=nodo.ssh_port or 22,
        username=nodo.ssh_user or "root",
        key_path=nodo.ssh_key_path or "/root/.ssh/id_rsa",
        timeout=timeout,
    )


async def _numero(ssh_service, nodo, proprieta: str, dataset: str) -> Optional[int]:
    esito = await _ssh(ssh_service, nodo, f"zfs list -H -p -o {proprieta} {shlex.quote(dataset)}")
    try:
        return int((esito.stdout or "").strip().splitlines()[0]) if esito.success else None
    except (ValueError, IndexError):
        return None


async def _esiste(ssh_service, nodo, dataset: str) -> Optional[bool]:
    """True, False (solo exit 1), None se il nodo non ha dato una risposta."""
    esito = await _ssh(ssh_service, nodo, f"zfs list -H -o name {shlex.quote(dataset)}")
    if esito.success:
        return True
    return False if esito.exit_code == 1 else None


async def metti_da_parte(ssh_service, dest_node, source_node, source_dataset: str, dest_dataset: str) -> Dict[str, Any]:
    """Prima di una replica completa. Ritorna {esito, vecchia, motivo}:

    - `da_parte`: la destinazione è stata rinominata in `vecchia`;
    - `assente`: non c'era niente da tenere;
    - `sul_posto`: non c'è spazio per tenerla (o non si riesce a misurarlo):
      si rifà sul posto come prima;
    - `non_so`: il nodo non risponde o il rinomino è fallito: la corsa non parte.
    """
    argomenti_sicuri.nome_dataset(source_dataset)
    argomenti_sicuri.nome_dataset(dest_dataset)
    c_e = await _esiste(ssh_service, dest_node, dest_dataset)
    if c_e is None:
        return {"esito": "non_so", "vecchia": None, "motivo": f"{dest_node.name} non risponde su {dest_dataset}"}
    if c_e is False:
        return {"esito": "assente", "vecchia": None, "motivo": ""}
    serve = await _numero(ssh_service, source_node, "used", source_dataset)
    genitore = dest_dataset.rpartition("/")[0] or dest_dataset
    libero = await _numero(ssh_service, dest_node, "avail", genitore)
    if not spazio_basta(libero, serve):
        return {
            "esito": "sul_posto", "vecchia": None,
            "motivo": f"su {dest_node.name} non c'è spazio per tenere la replica vecchia durante la copia "
                      f"(libero {libero}, serve {serve}): la destinazione viene rifatta sul posto",
        }
    vecchia = nome_vecchia(dest_dataset)
    esito = await _ssh(ssh_service, dest_node, f"zfs rename {shlex.quote(dest_dataset)} {shlex.quote(vecchia)}")
    if not esito.success:
        return {
            "esito": "non_so", "vecchia": None,
            "motivo": f"non riesco a mettere da parte {dest_dataset} su {dest_node.name}: "
                      f"{(esito.stderr or esito.stdout or '').strip()[:200]}",
        }
    return {"esito": "da_parte", "vecchia": vecchia, "motivo": f"replica vecchia messa da parte come {vecchia}"}


async def chiudi(ssh_service, dest_node, dest_dataset: str, vecchia: str, *, riuscita: bool) -> Tuple[bool, str]:
    """Dopo la replica completa. Riuscita: si toglie la vecchia (mai `-R`: se
    ha un clone, una VM di prova, resta e lo si dice). Fallita: via la copia
    nuova a metà e la vecchia torna al suo posto."""
    if not e_vecchia(vecchia):
        raise ValueError(f"{vecchia} non è una replica messa da parte da DA-PXREPL")
    argomenti_sicuri.nome_dataset(dest_dataset)
    argomenti_sicuri.nome_dataset(vecchia)
    if riuscita:
        esito = await _ssh(ssh_service, dest_node, f"zfs destroy -r {shlex.quote(vecchia)}", timeout=600)
        if esito.success:
            return True, "replica vecchia tolta"
        return False, f"la replica vecchia resta come {vecchia}: {(esito.stderr or '').strip()[:200]}"
    c_e = await _esiste(ssh_service, dest_node, vecchia)
    if not c_e:
        return False, f"la replica vecchia {vecchia} non si trova: niente da rimettere"
    nuova = await _esiste(ssh_service, dest_node, dest_dataset)
    if nuova is None:
        return False, f"{dest_node.name} non risponde: la replica vecchia resta come {vecchia}"
    if nuova:
        tolta = await _ssh(ssh_service, dest_node, f"zfs destroy -r {shlex.quote(dest_dataset)}", timeout=600)
        if not tolta.success:
            return False, f"copia a metà non tolta, la replica vecchia resta come {vecchia}"
    esito = await _ssh(ssh_service, dest_node, f"zfs rename {shlex.quote(vecchia)} {shlex.quote(dest_dataset)}")
    if esito.success:
        return True, "copia non riuscita: la replica vecchia è tornata al suo posto"
    return False, f"la replica vecchia resta come {vecchia}"
