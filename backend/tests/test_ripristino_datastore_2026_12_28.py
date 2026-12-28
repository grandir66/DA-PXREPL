"""Il ripristino da Backup PBS usa il datastore dell'elenco mostrato (28/12/2026).

La rotta ignorava la scelta e prendeva sempre il datastore predefinito del PBS; e
sul nodo Proxmox bastava uno storage di nome `pbs-<datastore>`, anche se puntava
a un altro server o a un altro datastore.
"""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from services.pbs_service import pbs_service
from tests.test_operazioni_distruttive_2026_12_26 import ASSENTE, due_nodi, ko, nodo_finto, ok  # noqa: F401

BACKUP = "vm/100/2026-12-26T01:12:56Z"


def _chiedi(client, auth_headers, nodi, nodo_finto, **corpo):  # noqa: F811
    pve, pbs = nodi
    nodo_finto((r"(qm|pct) status", ASSENTE))
    vero = AsyncMock(return_value={"success": True, "vm_id": 100})
    with patch.object(pbs_service, "run_restore", vero):
        r = client.post("/api/recovery-jobs/restore", headers=auth_headers, json={
            "pbs_node_id": pbs.id, "dest_node_id": pve.id, "backup_id": BACKUP, **corpo})
    return r, vero


# ---- la rotta

def test_il_datastore_scelto_arriva_al_ripristino(client, auth_headers, due_nodi, nodo_finto):  # noqa: F811
    r, vero = _chiedi(client, auth_headers, due_nodi, nodo_finto, datastore="secondo")
    assert r.status_code == 200, r.text
    assert vero.await_args.kwargs["datastore"] == "secondo"


@pytest.mark.parametrize("corpo", [{}, {"datastore": None}, {"datastore": ""}])
def test_senza_scelta_resta_il_predefinito(client, auth_headers, due_nodi, nodo_finto, corpo):  # noqa: F811
    r, vero = _chiedi(client, auth_headers, due_nodi, nodo_finto, **corpo)
    assert r.status_code == 200, r.text
    assert vero.await_args.kwargs["datastore"] == "ds"


@pytest.mark.parametrize("nome", ["a b", "-a", "a/b", "a;b", "$(a)", "a\n", "x" * 300])
def test_datastore_non_valido_rifiutato(client, auth_headers, due_nodi, nodo_finto, nome):  # noqa: F811
    r, vero = _chiedi(client, auth_headers, due_nodi, nodo_finto, datastore=nome)
    assert r.status_code == 400 and "datastore" in r.json()["detail"], r.text
    assert vero.await_count == 0


# ---- lo storage sul nodo Proxmox

def _pbs(nome, server, datastore, *altro):
    righe = [f"pbs: {nome}", f"\tdatastore {datastore}", f"\tserver {server}", "\tcontent backup", *altro]
    return "\n".join(righe) + "\n\n"


LOCALE = "dir: local\n\tpath /var/lib/vz\n\tcontent iso,backup\n\n"


def _storage_usato(nodo_finto, cfg, server="192.0.2.1", datastore="ds"):  # noqa: F811
    """Fa girare il ripristino vero su un nodo con quello `storage.cfg`: (storage, nodo)."""
    import re
    import subprocess
    import sys
    import tempfile

    with tempfile.NamedTemporaryFile("w", suffix=".cfg") as f:
        f.write(cfg)
        f.flush()

        def esegui(comando):
            c = comando.replace("/etc/pve/storage.cfg", f.name).replace("python3 ", f"{sys.executable} ", 1)
            p = subprocess.run(["bash", "-c", c], capture_output=True, text=True)
            return ok(p.stdout) if p.returncode == 0 else ko(p.stderr, p.returncode)

        def nello_stato(comando):
            nome = re.search(r"grep -q '\^(\S+) '", comando).group(1)
            return ok() if re.search(rf"^\w+: {re.escape(nome)}$", cfg, re.M) else ko()

        n = nodo_finto((r"^pvesm status", nello_stato), (r"storage\.cfg", esegui), (r"(qm|pct) status", ASSENTE))
        e = asyncio.run(pbs_service.run_restore(
            dest_node_hostname="px", vm_id=100, pbs_hostname=server, datastore=datastore, backup_id=BACKUP,
            pbs_user="backup@pbs", pbs_password="x", dest_vm_id=100))
    lanci = n.con("qmrestore ")
    return (re.search(r"qmrestore (\S+):backup/", lanci[0]).group(1) if lanci else None), n, e


def test_storage_col_nome_giusto_ma_altro_pbs_non_si_riusa(nodo_finto):  # noqa: F811
    nome, n, _ = _storage_usato(nodo_finto, LOCALE + _pbs("pbs-ds", "192.0.2.99", "ds"))
    assert nome == "pbs-ds-192-0-2-1"
    assert "pvesm add pbs pbs-ds-192-0-2-1 --server 192.0.2.1 --datastore ds " in n.con("pvesm add")[0]


def test_storage_col_nome_giusto_ma_altro_datastore_non_si_riusa(nodo_finto):  # noqa: F811
    assert _storage_usato(nodo_finto, _pbs("pbs-ds", "192.0.2.1", "altro"))[0] != "pbs-ds"


def test_indirizzo_che_comincia_uguale_e_un_altro_pbs(nodo_finto):  # noqa: F811
    assert _storage_usato(nodo_finto, _pbs("LONTANO", "192.0.2.11", "ds"))[0] == "pbs-ds"


def test_trova_lo_storage_giusto_fra_piu_pbs_e_non_ne_crea(nodo_finto):  # noqa: F811
    cfg = _pbs("PRIMO", "192.0.2.1", "ds") + _pbs("SECONDO", "192.0.2.1", "secondo") + LOCALE
    nome, n, _ = _storage_usato(nodo_finto, cfg, datastore="secondo")
    assert nome == "SECONDO" and n.con("pvesm add") == []


def test_storage_giusto_si_riusa(nodo_finto):  # noqa: F811
    nome, n, _ = _storage_usato(nodo_finto, _pbs("pbs-ds", "192.0.2.1", "ds"))
    assert nome == "pbs-ds" and n.con("pvesm add") == []


def test_nome_corto_e_nome_intero_sono_lo_stesso_pbs(nodo_finto):  # noqa: F811
    assert _storage_usato(nodo_finto, _pbs("B", "pbs01.example.test", "ds"), server="pbs01")[0] == "B"


def test_si_preferisce_lo_storage_senza_namespace(nodo_finto):  # noqa: F811
    cfg = _pbs("REPLICA", "192.0.2.1", "ds", "\tnamespace repliche") + _pbs("B", "192.0.2.1", "ds")
    assert _storage_usato(nodo_finto, cfg)[0] == "B"


def test_storage_creato_quando_manca(nodo_finto):  # noqa: F811
    nome, n, e = _storage_usato(nodo_finto, LOCALE)
    assert e["success"] and nome == "pbs-ds" and len(n.con("pvesm add")) == 1


def test_configurazione_illeggibile_non_ripristina(nodo_finto):  # noqa: F811
    n = nodo_finto((r"storage\.cfg", ko("persa", 255)), (r"(qm|pct) status", ASSENTE))
    e = asyncio.run(pbs_service.run_restore(
        dest_node_hostname="px", vm_id=100, pbs_hostname="192.0.2.1", datastore="ds", backup_id=BACKUP,
        pbs_user="backup@pbs", dest_vm_id=100))
    assert not e["success"] and n.con("qmrestore ") == []


def test_backup_col_nuovo_storage_parte_subito(nodo_finto):  # noqa: F811
    """Creato lo storage, al posto del nome tornava una frase e il primo backup si fermava."""
    n = nodo_finto((r"^pvesm status", ko()), (r"storage\.cfg", ok(LOCALE)))
    asyncio.run(pbs_service.run_backup(
        source_node_hostname="px", vm_id=100, pbs_hostname="192.0.2.1", datastore="ds",
        pbs_user="backup@pbs", pbs_password="x"))
    assert n.con("vzdump") and "pbs-ds" in n.con("vzdump")[0]
