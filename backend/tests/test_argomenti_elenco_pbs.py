"""Gli argomenti dell'elenco dei backup PBS si controllano prima di usarli."""

import asyncio
import shlex
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from services import pbs_service as modulo
from services.pbs_service import pbs_service
from tests.test_operazioni_distruttive_2026_12_26 import due_nodi, nodo_finto, ok  # noqa: F401

ROTTE = ["backups", "backups/vms", "backups/vms/100"]
STATO = "Name Type Status Total Used Available %\nPBS-BACK pbs active 1 1 1 1%\n"
NON_VALIDI = ["a b", "a;b", "$(a)", "a|b", "-a", "a/b", "a\n", "a'b"]


@pytest.fixture(autouse=True)
def senza_cache():
    with patch.dict(modulo._INVENTORY_CACHE, clear=True), \
         patch.object(modulo, "_carica_da_disco", lambda: None), patch.object(modulo, "_salva_su_disco", lambda: None):
        yield


def _chiedi(client, auth_headers, nodi, nodo_finto, rotta, **params):  # noqa: F811
    pve, pbs = nodi
    n = nodo_finto((r"^pvesm status", ok(STATO)), (r"^pvesh get", ok("[]")))
    r = client.get(f"/api/recovery-jobs/pbs-nodes/{pbs.id}/{rotta}", headers=auth_headers,
                   params={"pve_node_id": pve.id, **params})
    return r, n


@pytest.mark.parametrize("rotta", ROTTE)
@pytest.mark.parametrize("campo", ["pbs_storage", "datastore"])
@pytest.mark.parametrize("valore", NON_VALIDI)
def test_valore_non_valido_rifiutato(client, auth_headers, due_nodi, nodo_finto, rotta, campo, valore):  # noqa: F811
    r, n = _chiedi(client, auth_headers, due_nodi, nodo_finto, rotta, **{campo: valore})
    assert r.status_code == 400, r.text
    assert n.comandi == []


@pytest.mark.parametrize("rotta", ROTTE)
@pytest.mark.parametrize("params,atteso", [
    ({"pbs_storage": "PBS_2.a-b", "datastore": "2tb"}, "PBS_2.a-b"),
    ({"pbs_storage": "", "datastore": ""}, "PBS-BACK"),
    ({}, "PBS-BACK"),
])
def test_valore_valido_o_vuoto_accettato(client, auth_headers, due_nodi, nodo_finto, rotta, params, atteso):  # noqa: F811
    r, n = _chiedi(client, auth_headers, due_nodi, nodo_finto, rotta, **params)
    assert r.status_code == 200, r.text
    assert r.json()["datastore"] == (params.get("datastore") or "ds")
    assert f"/nodes/px/storage/{atteso}/content" in shlex.split(n.con("pvesh get")[0])


@pytest.mark.parametrize("vm_id", [None, 100])
def test_il_percorso_resta_un_argomento_solo(nodo_finto, vm_id):  # noqa: F811
    n = nodo_finto(altro=ok("[]"))
    pve = SimpleNamespace(name="px", hostname="px", ssh_port=22, ssh_user="root", ssh_key_path="k")
    asyncio.run(pbs_service.list_inventory_backups(SimpleNamespace(pbs_password=None), "ds", vm_id, pve, "a b"))
    assert shlex.split(n.comandi[0])[2] == "/nodes/px/storage/a b/content"
