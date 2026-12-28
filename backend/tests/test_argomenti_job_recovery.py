"""Storage e datastore PBS dei job di recovery si controllano al salvataggio e prima della corsa."""

import asyncio
import shlex
from types import SimpleNamespace

import pytest

from database import JobLog, Node, NodeType, RecoveryJob
from services import recovery_job_execution as esecuzione
from services import recovery_job_helpers as aiuti
from tests.test_operazioni_distruttive_2026_12_26 import due_nodi, ko, nodo_finto  # noqa: F401

NON_VALIDI = ["a b", "a;b", "$(a)", "-a", "a/b", "a\n"]
CAMPI = ["pbs_storage_id", "pbs_datastore"]


@pytest.fixture
def nodi(db, due_nodi):  # noqa: F811
    pve, pbs = due_nodi
    altro = Node(name="px2", hostname="192.0.2.12", node_type=NodeType.PVE.value, ssh_port=22, ssh_user="root",
                 ssh_key_path="/root/.ssh/id_rsa", is_active=True)
    db.add(altro)
    db.commit()
    return pve, pbs, altro


def _job(db, nodi, **kw):
    pve, pbs, altro = nodi
    j = RecoveryJob(name="dr", source_node_id=pve.id, pbs_node_id=pbs.id, dest_node_id=altro.id, vm_id=100,
                    dest_vm_id=900, vm_type="qemu", notify_on_each_run=False, **kw)
    db.add(j)
    db.commit()
    return j


def _corpo(nodi, **kw):
    pve, pbs, altro = nodi
    return {"name": "dr", "source_node_id": pve.id, "pbs_node_id": pbs.id, "dest_node_id": altro.id, "vm_id": 100, **kw}


@pytest.mark.parametrize("campo", CAMPI)
@pytest.mark.parametrize("valore", NON_VALIDI)
def test_non_valido_non_si_salva(client, auth_headers, db, nodi, campo, valore):
    r = client.post("/api/recovery-jobs/", headers=auth_headers, json=_corpo(nodi, **{campo: valore}))
    assert r.status_code == 400 and db.query(RecoveryJob).count() == 0, r.text
    j = _job(db, nodi, **{campo: "buono"})
    r = client.put(f"/api/recovery-jobs/{j.id}", headers=auth_headers, json={campo: valore})
    db.refresh(j)
    assert r.status_code == 400 and getattr(j, campo) == "buono", r.text


@pytest.mark.parametrize("valore", [None, "", "PBS_2.a-b"])
def test_valido_o_vuoto_si_salva(client, auth_headers, db, nodi, valore):
    r = client.post("/api/recovery-jobs/", headers=auth_headers, json=_corpo(nodi, pbs_storage_id=valore))
    assert r.status_code == 200, r.text
    r = client.put(f"/api/recovery-jobs/{r.json()['id']}", headers=auth_headers, json={"pbs_storage_id": valore})
    assert r.status_code == 200 and r.json()["pbs_storage_id"] == valore, r.text


@pytest.mark.parametrize("campo", CAMPI)
def test_job_gia_salvato_si_ferma_prima_del_nodo(db, nodi, nodo_finto, monkeypatch, campo):  # noqa: F811
    import database

    jid = _job(db, nodi, **{campo: "a b"}).id
    monkeypatch.setattr(database, "SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)
    n = nodo_finto()
    asyncio.run(esecuzione.execute_recovery_job_task(jid))
    j = db.query(RecoveryJob).filter(RecoveryJob.id == jid).one()
    assert n.comandi == []
    assert j.last_status == "failed" and "non valido" in j.last_error and "Modifica" in j.last_error
    assert {(r.job_type, r.status) for r in db.query(JobLog).all()} == {("recovery", "failed"), ("backup", "failed")}


def test_registrazione_rifiuta_senza_comandi(nodi, nodo_finto):  # noqa: F811
    pve, pbs, _ = nodi
    n = nodo_finto()
    with pytest.raises(Exception, match="non valido"):
        asyncio.run(aiuti.ensure_pbs_storage_registered(pve, "a b", pbs, "ds"))
    assert n.comandi == []


def test_valori_validi_arrivano_interi(nodi, nodo_finto):  # noqa: F811
    pve, pbs, _ = nodi
    n = nodo_finto((r"^pvesm status", ko()))
    assert asyncio.run(aiuti.ensure_pbs_storage_registered(pve, "PBS-A", pbs, "ds")) == "PBS-A"
    assert shlex.split(n.con("pvesm add")[0])[:9] == [
        "pvesm", "add", "pbs", "PBS-A", "--server", pbs.hostname, "--datastore", "ds", "--username"]
    assert asyncio.run(aiuti.ensure_pbs_storage_registered(pve, None, pbs, "ds")) == "pbs-backup"


def test_lo_storage_resta_un_argomento_solo(nodo_finto):  # noqa: F811
    n = nodo_finto()
    nodo = SimpleNamespace(hostname="px", ssh_port=22, ssh_user="root", ssh_key_path="k")
    asyncio.run(aiuti.storage_exists(nodo, "a b"))
    assert shlex.split(n.comandi[0])[2] == "a b"
