"""10/12/2026, Domarc: la scheda dei backup PBS restava su «Caricamento…» perché ogni
apertura aspettava il PBS (75 s dalla sua API, 56 s da pvesh). L'elenco già letto si
serve subito, anche vecchio, e si rilegge dietro le quinte."""
import asyncio
import time
from types import SimpleNamespace

import services.pbs_service as ps


def _prepara(monkeypatch, tmp_path, lente):
    monkeypatch.setattr(ps, "_file_inventario", lambda: str(tmp_path / "inv.json"))
    monkeypatch.setattr(ps, "_INVENTORY_CACHE", {})
    monkeypatch.setattr(ps, "_INVENTORY_DISCO_LETTO", False)
    chiamate = []

    async def finta(self, **k):
        chiamate.append(k)
        await asyncio.sleep(lente)
        return [{"vmid": 101, "backup_time": len(chiamate), "restore_path": f"p{len(chiamate)}"}]

    monkeypatch.setattr(ps.PBSService, "list_inventory_backups", finta)
    return chiamate


def test_elenco_vecchio_servito_subito_e_riletto_in_fondo(monkeypatch, tmp_path):
    chiamate = _prepara(monkeypatch, tmp_path, lente=0.3)
    pbs = SimpleNamespace(id=6, name="PBS", hostname="h", pbs_username="u", pbs_password="x", pbs_fingerprint=None)

    async def giro():
        s = ps.pbs_service
        primo = await s.get_cached_inventory_entries(pbs, "ds")            # mai letto: si aspetta
        assert primo[0]["restore_path"] == "p1" and len(chiamate) == 1
        ts, e = ps._INVENTORY_CACHE["6:ds::"]
        ps._INVENTORY_CACHE["6:ds::"] = (ts - 4000, e)                     # ora è vecchio
        t = time.time()
        secondo = await s.get_cached_inventory_entries(pbs, "ds", force_refresh=True)
        assert time.time() - t < 0.1 and secondo[0]["restore_path"] == "p1"   # subito, quello vecchio
        assert s.inventory_info(pbs, "ds")["in_aggiornamento"] is True
        await s.get_cached_inventory_entries(pbs, "ds", force_refresh=True)   # non parte una seconda lettura
        await asyncio.sleep(0.5)
        assert len(chiamate) == 2
        info = s.inventory_info(pbs, "ds")
        assert info["in_aggiornamento"] is False and info["letto_il"] >= int(t)
        assert (await s.get_cached_inventory_entries(pbs, "ds"))[0]["restore_path"] == "p2"

    asyncio.run(giro())
    # dopo un riavvio l'elenco torna dal disco, senza chiedere al PBS
    monkeypatch.setattr(ps, "_INVENTORY_CACHE", {})
    monkeypatch.setattr(ps, "_INVENTORY_DISCO_LETTO", False)
    r = asyncio.run(ps.pbs_service.get_cached_inventory_entries(pbs, "ds"))
    assert r[0]["restore_path"] == "p2" and len(chiamate) == 2
