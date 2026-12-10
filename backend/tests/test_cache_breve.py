"""Cache breve delle letture dai nodi (3.38.4).

Incidente del 10/12/2026: la pagina Repliche lanciava tre rotte che rifacevano
ognuna le stesse letture ssh. Chiamate insieme devono leggere una volta sola.
"""

import asyncio

from services import cache_breve


def test_chiamate_insieme_leggono_una_volta():
    cache_breve.dimentica()
    letture = 0

    async def leggi():
        nonlocal letture
        letture += 1
        await asyncio.sleep(0.01)
        return letture

    async def giro():
        return await asyncio.gather(*[cache_breve.con_cache("k", 60, leggi) for _ in range(3)])

    assert asyncio.run(giro()) == [1, 1, 1]


def test_scaduta_e_dimenticata_rileggono_e_l_errore_non_si_tiene():
    cache_breve.dimentica()
    esiti = iter([RuntimeError("giu'"), "a", "b", "c"])

    async def leggi():
        v = next(esiti)
        if isinstance(v, Exception):
            raise v
        return v

    async def giro():
        try:
            await cache_breve.con_cache("k", 60, leggi)
        except RuntimeError:
            pass
        primo = await cache_breve.con_cache("k", 60, leggi)
        stesso = await cache_breve.con_cache("k", 60, leggi)
        scaduto = await cache_breve.con_cache("k", 0, leggi)
        cache_breve.dimentica("k")
        dopo = await cache_breve.con_cache("k", 60, leggi)
        return primo, stesso, scaduto, dopo

    assert asyncio.run(giro()) == ("a", "a", "b", "c")
