"""Esecuzione di un rsync leggendo la sua uscita mentre lavora.

`--info=progress2` scrive su stdout, separando gli avanzamenti con `\\r`. Prima
si leggeva solo stderr fino alla fine: a tubo pieno (64 KB) rsync si fermava e
il job restava «in corso» per sempre (revisione di fine anno, 26/12/2026).
Qui stderr entra nello stesso flusso, che si legge a blocchi, e se rsync tace
troppo a lungo viene fermato.
"""

from __future__ import annotations

import asyncio
import os
import re
from collections import deque
from typing import Callable, Optional

from services.file_replication.file_sync_service import parse_rsync_progress

# Una riga di `--info=progress2`. Quello che segue sulla stessa riga è un
# messaggio di rsync (gli errori arrivano senza andare a capo) e va tenuto.
_AVANZAMENTO = re.compile(
    r"^\s*[\d,.]+\s+\d+%\s+[\d.]+\w*/s\s+\d+:\d{2}:\d{2}(?:\s+\(xfr#\d+, \w+-chk=\d+/\d+\))?"
)

# Su alberi grandi rsync può stare zitto a lungo mentre costruisce l'elenco.
SILENZIO_S = float(os.environ.get("DAPX_RSYNC_SILENZIO_S", 2 * 3600))


async def esegui_rsync(
    cmd: list[str],
    env: Optional[dict] = None,
    su_avanzamento: Optional[Callable[[dict], None]] = None,
    silenzio_s: float = SILENZIO_S,
) -> tuple[int, list[str]]:
    """Ritorna (codice di uscita, righe). Gli avanzamenti non entrano nelle righe."""
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env=env,
    )
    assert proc.stdout is not None
    righe: deque[str] = deque(maxlen=20000)
    resto = ""

    def _riga(testo: str) -> None:
        trovato = _AVANZAMENTO.match(testo)
        if trovato:
            avanzamento = parse_rsync_progress(trovato.group(0))
            if avanzamento and su_avanzamento:
                su_avanzamento(avanzamento)
            testo = testo[trovato.end():]
        if testo.strip():
            righe.append(testo.strip() + "\n")

    try:
        while True:
            try:
                blocco = await asyncio.wait_for(proc.stdout.read(65536), silenzio_s)
            except asyncio.TimeoutError:
                raise RuntimeError(
                    f"rsync fermato: nessuna risposta da {int(silenzio_s // 60)} minuti. " + "".join(righe)[-1500:]
                ) from None
            if not blocco:
                break
            *intere, resto = re.split(r"[\r\n]", resto + blocco.decode(errors="replace"))
            for testo in intere:
                _riga(testo)
        _riga(resto)
        return await proc.wait(), list(righe)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
