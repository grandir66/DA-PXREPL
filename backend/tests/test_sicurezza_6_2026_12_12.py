"""Quarta revisione del 12/12/2026 (sulla 3.50.0): pulizia del cluster,
archivio della migrazione, ordine di cancellazione, sorgente = destinazione."""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException


def _ris(ok=True, out=""):
    return SimpleNamespace(success=ok, stdout=out, stderr="" if ok else "errore", exit_code=0 if ok else 1)


def test_pulizia_rifiutata_se_il_nodo_e_ancora_membro(monkeypatch):
    from routers import ha

    nodo = SimpleNamespace(hostname="h", ssh_port=22, ssh_user="root", ssh_key_path="k")
    monkeypatch.setattr(ha, "_require_ha_node", lambda db, u, i: nodo)
    puliti = []

    async def membri(*a, **k):
        return [{"name": "pve1"}, {"name": "pve2"}]

    async def pulisci(**k):
        puliti.append(k["node_name"])
        return {}

    monkeypatch.setattr(ha.cluster_service, "get_cluster_nodes", membri)
    monkeypatch.setattr(ha.cluster_service, "clean_node_on_all_nodes", pulisci)
    monkeypatch.setattr(ha, "log_audit", lambda *a, **k: None)
    utente = SimpleNamespace(id=1)
    with pytest.raises(HTTPException) as e:
        asyncio.run(ha.clean_node_references(1, "PVE2", None, utente, None))
    assert e.value.status_code == 400 and puliti == []
    asyncio.run(ha.clean_node_references(1, "pve9", None, utente, None))
    assert puliti == ["pve9"]


def test_pulizia_rifiutata_se_i_membri_non_si_leggono(monkeypatch):
    from routers import ha

    nodo = SimpleNamespace(hostname="h", ssh_port=22, ssh_user="root", ssh_key_path="k")
    monkeypatch.setattr(ha, "_require_ha_node", lambda db, u, i: nodo)

    async def membri(*a, **k):
        return []

    monkeypatch.setattr(ha.cluster_service, "get_cluster_nodes", membri)
    with pytest.raises(HTTPException) as e:
        asyncio.run(ha.clean_node_references(1, "pve9", None, SimpleNamespace(id=1), None))
    assert e.value.status_code == 409


def _migra(monkeypatch, risposte, **extra):
    """Lancia migrate_vm con un ssh finto: `risposte(comando, host)` decide."""
    from services import migration_service as m

    visti = []

    async def execute(**k):
        visti.append((k["hostname"], k["command"]))
        return risposte(k["command"], k["hostname"])

    async def niente(*a, **k):
        return None

    monkeypatch.setattr(m.ssh_service, "execute", execute)
    monkeypatch.setattr(m.asyncio, "sleep", niente)
    dati = dict(source_hostname="sorg", dest_hostname="dest", vm_id=100, vm_type="qemu",
                migration_type="copy", create_snapshot=False)
    dati.update(extra)
    esito = asyncio.run(m.migration_service.migrate_vm(**dati))
    return esito, visti


def test_stesso_nodo_stessa_vm_non_cancella_la_sorgente(monkeypatch):
    esito, visti = _migra(monkeypatch, lambda c, h: _ris(True, "status: running"), dest_hostname="sorg")
    assert esito["success"] is False
    assert not any("destroy" in c for _, c in visti)


def test_backup_fallito_non_cancella_la_destinazione(monkeypatch):
    def risposte(c, h):
        if "DAPX_LOCALE" in c:
            return _ris(True, "DAPX_LOCALE nodes/dest\nDAPX_FINE\n")
        if c.startswith("vzdump"):
            return _ris(False)
        if "mktemp -d" in c:
            return _ris(True, "/var/lib/vz/dump/dapx-migr-Ab12Cd34\n")
        if " status " in c:
            return _ris(True, "status: running")
        return _ris(True, "900" if c.startswith("df ") else "10")

    esito, visti = _migra(monkeypatch, risposte)
    assert esito["success"] is False and esito["phase"] == "backup"
    assert not any("destroy" in c for _, c in visti)


def test_archivio_fuori_dalla_cartella_della_corsa_rifiutato(monkeypatch):
    def risposte(c, h):
        if "DAPX_LOCALE" in c:
            return _ris(True, "DAPX_LOCALE nodes/dest\nDAPX_FINE\n")
        if "mktemp -d" in c:
            return _ris(True, "/var/tmp/dapx-migr-Ab12Cd34\n")
        if c.startswith("ls -t"):
            return _ris(True, "/tmp/vzdump-qemu-100-2026_12_12-01_00_00.vma.zst; id\n")
        if " status " in c:
            return _ris(True, "")
        return _ris(True, "900" if c.startswith("df ") else "10")

    esito, visti = _migra(monkeypatch, risposte)
    assert esito["success"] is False and esito.get("phase") == "find_backup_file"
    assert not any("rsync" in c or "qmrestore" in c for _, c in visti)
    assert any(c.startswith("vzdump") and "--dumpdir /var/tmp/dapx-migr-Ab12Cd34" in c for _, c in visti)
