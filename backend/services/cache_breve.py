"""Cache in memoria a vita breve per le letture dai nodi (3.38.4).

Il 10/12/2026 a Domarc la pagina Repliche lanciava tre rotte che rifacevano
ognuna le stesse tre letture ssh (1,7 s l'una, con un solo worker). Qui la
lettura si fa una volta: chi arriva mentre e' in corso aspetta quella, chi
arriva entro `vita` secondi riceve il dato gia' letto.

Un errore non si tiene: la chiamata dopo riprova.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Awaitable, Callable, Dict, Tuple

_dati: Dict[str, Tuple[float, Any]] = {}
_serrature: Dict[str, asyncio.Lock] = {}


async def con_cache(chiave: str, vita: float, leggi: Callable[[], Awaitable[Any]]) -> Any:
    """Dato di `chiave` se letto da meno di `vita` secondi, altrimenti `leggi()`."""
    voce = _dati.get(chiave)
    if voce and time.monotonic() - voce[0] < vita:
        return voce[1]
    serratura = _serrature.setdefault(chiave, asyncio.Lock())
    async with serratura:
        voce = _dati.get(chiave)
        if voce and time.monotonic() - voce[0] < vita:
            return voce[1]
        valore = await leggi()
        _dati[chiave] = (time.monotonic(), valore)
        return valore


def dimentica(prefisso: str = "") -> None:
    """Butta le voci la cui chiave comincia con `prefisso` (tutte se vuoto)."""
    for chiave in [c for c in _dati if c.startswith(prefisso)]:
        _dati.pop(chiave, None)
