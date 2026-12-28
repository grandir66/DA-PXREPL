"""Scrittura nel database che riprova se SQLite è occupato.

DTS, 26/12/2026: l'esito di una copia non è stato scritto («database is locked») e
il job è rimasto «in corso» per ore, senza avviso. Un `commit()` chiamato dal ciclo
asincrono ferma il ciclo mentre aspetta: se chi tiene il blocco è un'altra coroutine
non può andare avanti, e l'attesa di 30 s scade sempre. Qui il commit gira in un
thread e fra un tentativo e l'altro si aspetta senza fermare niente.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Callable, Optional

from sqlalchemy.exc import OperationalError

logger = logging.getLogger(__name__)

# Secondi fra un tentativo e il successivo (in più c'è il busy_timeout di ogni commit).
ATTESE_S = (1, 2, 5, 10, 20, 30, 60)


def e_occupato(exc: BaseException) -> bool:
    testo = str(exc).lower()
    return isinstance(exc, OperationalError) and ("locked" in testo or "busy" in testo)


async def scrivi(db, applica: Optional[Callable[[], None]] = None, *, cosa: str = "scrittura") -> None:
    """Esegue `applica()` e fa il commit; se il database è occupato riprova.

    `applica` si richiama a ogni tentativo, perché il rollback butta le modifiche:
    deve assegnare valori già calcolati, non accumulare. Finiti i tentativi, solleva.
    """
    for giro in range(len(ATTESE_S) + 1):
        try:
            if applica:
                applica()
            await asyncio.to_thread(db.commit)
            return
        except OperationalError as exc:
            db.rollback()
            if not e_occupato(exc) or giro == len(ATTESE_S):
                raise
            logger.warning("%s: database occupato, riprovo fra %s s", cosa, ATTESE_S[giro])
            await asyncio.sleep(ATTESE_S[giro])
