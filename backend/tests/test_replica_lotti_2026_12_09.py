"""Job di replica con più VM (3.37.0, Riccardo 09/12/2026): regola, anteprima, stato."""

from types import SimpleNamespace as J

from services.replica_lotti import controlla, proponi, pulisci_nome, stato_lotto


def test_la_regola_propone_id_e_nome_e_la_riga_scritta_a_mano_vince():
    assert proponi({"vm_id": 103, "vm_name": "centralino V20"}, 20000, "-replica") == {
        "vm_id": 103, "vm_name": "centralino V20", "dest_vm_id": 20103, "dest_vm_name": "centralino-V20-replica"}
    r = proponi({"vm_id": 103, "vm_name": "centralino", "dest_vm_id": 555, "dest_vm_name": "mio"}, 20000, "-r")
    assert (r["dest_vm_id"], r["dest_vm_name"]) == (555, "mio")
    assert proponi({"vm_id": 7, "vm_name": None}, 0, "")["dest_vm_name"] == "vm-7"
    assert pulisci_nome("-a_b c.") == "a-b-c"


def _riga(vm_id, did, nome="ok", dischi=({"d": 1},)):
    return {"vm_id": vm_id, "dest_vm_id": did, "dest_vm_name": nome, "dischi": list(dischi) if dischi is not None else None}


def test_anteprima_blocca_i_casi_che_farebbero_danno():
    righe = [_riga(101, 20101), _riga(102, 20101), _riga(103, 500), _riga(104, 20104, nome="no buono"),
             _riga(105, 20105), _riga(106, 20106, dischi=()), _riga(107, 20107, dischi=None), _riga(108, 5)]
    e = {r["vm_id"]: r["problemi"] for r in controlla(righe, {500}, {105}, stesso_cluster=False)}
    assert e[101] == ["id_doppio"] and e[102] == ["id_doppio"]
    assert e[103] == ["id_occupato"]
    assert e[104] == ["nome_non_valido"]
    assert e[105] == ["gia_replicata"]
    assert e[106] == ["nessun_disco"]
    assert e[107] == ["dischi_non_letti"]
    assert e[108] == ["id_non_valido"]


def test_cluster_muto_e_un_avviso_non_un_via_libera_silenzioso():
    r = controlla([_riga(101, 20101)], None, set(), stesso_cluster=False)[0]
    assert r["problemi"] == [] and r["avvisi"] == ["id_non_verificato"]


def test_stesso_cluster_stesso_id_e_bloccato():
    assert "id_uguale_alla_sorgente" in controlla([_riga(101, 101)], set(), set(), True)[0]["problemi"]
    assert controlla([_riga(101, 101)], set(), set(), False)[0]["problemi"] == []


def _job(gruppo, vm, stato, corrente="idle"):
    return J(id=vm, vm_group_id=gruppo, vm_id=vm, vm_name=f"vm{vm}", dest_vm_id=None, is_active=True,
             last_status=stato, current_status=corrente, last_run=None)


def test_stato_del_lotto_una_vm_vale_quanto_il_suo_disco_peggiore():
    jobs = [_job("a", 1, "success"), _job("a", 1, "failed"), _job("b", 2, "success")]
    s = stato_lotto(jobs)
    assert (s["stato"], s["vm_totali"], s["riuscita"], s["fallita"]) == ("in_parte", 2, 1, 1)
    assert stato_lotto([_job("a", 1, "success")])["stato"] == "riuscito"
    assert stato_lotto([_job("a", 1, "failed")])["stato"] == "fallito"
    assert stato_lotto([_job("a", 1, None)])["stato"] == "mai"
    assert stato_lotto([_job("a", 1, "success"), _job("b", 2, None)])["stato"] == "in_parte"
    assert stato_lotto([_job("a", 1, "success"), _job("b", 2, "failed", "running")])["stato"] == "in_corso"
    assert stato_lotto([])["stato"] == "vuoto"


# ---- Le rotte, con nodi finti: dischi e cluster non passano da ssh

from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

import pytest

from database import Node, ReplicaLotto, SyncJob
from services.vm_locator import MappaCluster


@pytest.fixture
def nodi(db):
    a = Node(name="px-01", hostname="px-01", node_type="pve", is_active=True)
    b = Node(name="px-02", hostname="px-02", node_type="pve", is_active=True)
    nas = Node(name="nas", hostname="nas", node_type="pve", is_active=True)
    db.add_all([a, b, nas]); db.commit()
    return a.id, b.id, nas.id


def _finti(occupati=(), dischi=None):
    async def leggi(hostname, vmid, **k):
        if dischi is not None:
            return dischi(vmid)
        return [{"disk_name": "scsi0", "dataset": f"zfs/vm-{vmid}-disk-0", "size": "1G", "size_bytes": 2**30, "storage": "zfs"},
                {"disk_name": "efidisk0", "dataset": None, "replicable": False}]
    s = ExitStack()
    s.enter_context(patch("services.proxmox_service.proxmox_service.get_vm_disks_with_size", AsyncMock(side_effect=leggi)))
    s.enter_context(patch("services.vm_locator.mappa_cluster",
                          AsyncMock(return_value=MappaCluster(nodi=["nas"], vm={i: "nas" for i in occupati}))))
    return s


def _corpo(nodi, vm, **k):
    a, b, nas = nodi
    return {"name": "Lotto di prova", "dest_node_id": nas, "dest_pool": "ZFS-LARGE", "dest_subfolder": "replica",
            "somma_id": 20000, "suffisso": "-replica", "keep_snapshots": 3,
            "vm": [{"vm_id": i, "vm_name": f"srv{i}", "source_node_id": a if i % 2 else b} for i in vm], **k}


def test_anteprima_non_scrive_e_segnala(client, auth_headers, db, nodi):
    with _finti(occupati=[20102]):
        r = client.post("/api/replica-lotti/anteprima", json=_corpo(nodi, [101, 102]), headers=auth_headers)
    assert r.status_code == 200, r.text
    righe = {x["vm_id"]: x for x in r.json()["righe"]}
    assert righe[101]["dest_vm_id"] == 20101 and righe[101]["dest_vm_name"] == "srv101-replica"
    assert righe[101]["problemi"] == [] and len(righe[101]["dischi"]) == 1
    assert righe[102]["problemi"] == ["id_occupato"] and r.json()["bloccate"] == 1
    assert db.query(ReplicaLotto).count() == 0 and db.query(SyncJob).count() == 0


def test_crea_rifiuta_tutto_se_una_riga_ha_un_problema(client, auth_headers, db, nodi):
    with _finti(occupati=[20102]):
        r = client.post("/api/replica-lotti", json=_corpo(nodi, [101, 102]), headers=auth_headers)
    assert r.status_code == 409
    assert db.query(ReplicaLotto).count() == 0 and db.query(SyncJob).count() == 0


def test_crea_il_lotto_coi_job_di_sempre_e_la_riga_corretta_a_mano(client, auth_headers, db, nodi):
    corpo = _corpo(nodi, [101, 102, 103])
    corpo["vm"][1].update(dest_vm_id=777, dest_vm_name="a-mano")
    with _finti():
        r = client.post("/api/replica-lotti", json=corpo, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["create"] == 3 and r.json()["non_create"] == 0
    jobs = db.query(SyncJob).order_by(SyncJob.vm_id).all()
    assert [j.vm_id for j in jobs] == [101, 102, 103]
    assert len({j.vm_group_id for j in jobs}) == 3 and {j.lotto_id for j in jobs} == {r.json()["lotto_id"]}
    assert [(j.dest_vm_id, j.dest_vm_name) for j in jobs] == [(20101, "srv101-replica"), (777, "a-mano"), (20103, "srv103-replica")]
    assert jobs[0].dest_dataset == "ZFS-LARGE/replica/vm-101-disk-0" and jobs[0].keep_snapshots == 3
    assert jobs[0].source_node_id != jobs[1].source_node_id       # VM di nodi diversi nello stesso lotto

    elenco = client.get("/api/replica-lotti", headers=auth_headers).json()
    assert elenco[0]["stato"] == "mai" and elenco[0]["vm_totali"] == 3

    # una seconda volta le stesse VM: già replicate, niente doppioni
    with _finti():
        r2 = client.post("/api/replica-lotti", json=_corpo(nodi, [101]), headers=auth_headers)
    assert r2.status_code == 409 and db.query(SyncJob).count() == 3


def test_modifica_porta_le_copie_su_tutte_le_vm_e_togliere_il_lotto_lascia_i_job(client, auth_headers, db, nodi):
    with _finti():
        lid = client.post("/api/replica-lotti", json=_corpo(nodi, [101, 102]), headers=auth_headers).json()["lotto_id"]
    r = client.put(f"/api/replica-lotti/{lid}", json={"keep_snapshots": 7, "name": "Nuovo nome"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    db.expire_all()
    assert {j.keep_snapshots for j in db.query(SyncJob).all()} == {7}
    assert db.get(ReplicaLotto, lid).name == "Nuovo nome"
    r = client.delete(f"/api/replica-lotti/{lid}", headers=auth_headers)
    assert r.json()["job_lasciati"] == 2
    db.expire_all()
    assert db.query(SyncJob).count() == 2 and {j.lotto_id for j in db.query(SyncJob).all()} == {None}


def test_chi_solo_guarda_non_crea(client, viewer_token, nodi):
    with _finti():
        r = client.post("/api/replica-lotti", json=_corpo(nodi, [101]), headers={"Authorization": f"Bearer {viewer_token}"})
    assert r.status_code == 403


def test_esegui_avvia_ogni_vm_e_una_gia_in_corso_non_ferma_le_altre(client, auth_headers, db, nodi):
    from fastapi import HTTPException
    with _finti():
        lid = client.post("/api/replica-lotti", json=_corpo(nodi, [101, 102, 103]), headers=auth_headers).json()["lotto_id"]
    chiamate = []

    async def avvia(gruppo, *a, **k):
        chiamate.append(gruppo)
        if len(chiamate) == 2:
            raise HTTPException(status_code=409, detail="Replica VM già in esecuzione")
        return {"success": True}

    with patch("routers.replica_lotti.run_vm_group_jobs", AsyncMock(side_effect=avvia)):
        r = client.post(f"/api/replica-lotti/{lid}/run", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert len(chiamate) == 3 and r.json()["avviate"] == 2 and len(r.json()["saltate"]) == 1


def test_aggiungere_a_un_lotto_prende_le_sue_scelte_e_una_vm_si_puo_togliere(client, auth_headers, db, nodi):
    """09/12/2026: l'interfaccia aggiunge VM a un lotto che c'è. Copie e destinazione sono
    quelle del lotto, non quelle che arrivano nella richiesta."""
    with _finti():
        lid = client.post("/api/replica-lotti", json=_corpo(nodi, [101]), headers=auth_headers).json()["lotto_id"]
        r = client.post("/api/replica-lotti", headers=auth_headers,
                        json=_corpo(nodi, [102], lotto_id=lid, keep_snapshots=9, dest_subfolder="altrove", name=""))
    assert r.status_code == 200, r.text
    assert r.json()["lotto_id"] == lid and r.json()["create"] == 1
    db.expire_all()
    jobs = db.query(SyncJob).all()
    assert {j.lotto_id for j in jobs} == {lid} and {j.keep_snapshots for j in jobs} == {3}
    assert all("altrove" not in (j.dest_dataset or "") for j in jobs)
    assert db.query(ReplicaLotto).count() == 1
    g = next(j.vm_group_id for j in jobs if j.vm_id == 102)
    r = client.delete(f"/api/replica-lotti/{lid}/vm/{g}", headers=auth_headers)
    assert r.status_code == 200 and r.json()["job_lasciati"] == 1
    db.expire_all()
    assert {j.vm_id: j.lotto_id for j in db.query(SyncJob).all()} == {101: lid, 102: None}
    assert client.delete(f"/api/replica-lotti/{lid}/vm/{g}", headers=auth_headers).status_code == 404
