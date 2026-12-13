"""Pannello nella UI di Proxmox (13/12/2026).

Riccardo: «Collegamento e poi VM», poi «Sì, procedi» sul piano in TASKS.md. È zona rossa
(accesso): la chiave di servizio deve aprire solo i job di una VM e il loro avvio, nasce
spenta, non torna mai indietro e smette di valere se l'admin che l'ha creata non lo è più.
"""
import pytest

from database import Node, SyncJob
from services import pannello_pve as pp

MEMBRI = "membri=DA-PX-01&membri=192.168.40.1&membri=DA-PX-02&membri=192.168.40.2"


@pytest.fixture
def nodi(db):
    a = Node(name="DA-PX-01", hostname="192.168.40.1")
    b = Node(name="DA-PX-02", hostname="192.168.40.2")
    fuori = Node(name="DTS-PX-04", hostname="10.0.0.4")  # altro cluster, stesso vmid
    db.add_all([a, b, fuori])
    db.commit()
    db.add_all([
        SyncJob(name="replica-100", source_node_id=a.id, dest_node_id=b.id, vm_id=100, vm_name="web",
                source_dataset="rpool/data/vm-100-disk-0", dest_dataset="rpool/replica", schedule="0 2 * * *"),
        SyncJob(name="altra-vm", source_node_id=a.id, dest_node_id=b.id, vm_id=101,
                source_dataset="rpool/data/vm-101-disk-0", dest_dataset="rpool/replica"),
        SyncJob(name="dts-100", source_node_id=fuori.id, dest_node_id=fuori.id, vm_id=100,
                source_dataset="rpool/data/vm-100-disk-0", dest_dataset="rpool/replica"),
    ])
    db.commit()
    return a, b, fuori


def _chiave(client, admin_token):
    r = client.post("/api/pannello-pve/admin/chiave", headers={"Authorization": f"Bearer {admin_token}"})
    assert r.status_code == 200
    return r.json()["chiave"]


def _dal_nodo(chiave, utente="mario@pve"):
    return {"X-DAPX-Pannello": chiave, "X-PVE-Utente": utente}


def test_nasce_spento_e_senza_chiave_rifiuta(client, nodi):
    r = client.get(f"/api/pannello-pve/vm/100?{MEMBRI}", headers=_dal_nodo("dapxpve_qualsiasi"))
    assert r.status_code == 401
    r = client.get(f"/api/pannello-pve/vm/100?{MEMBRI}")
    assert r.status_code == 401


def test_solo_admin_crea_la_chiave(client, operator_token):
    r = client.post("/api/pannello-pve/admin/chiave", headers={"Authorization": f"Bearer {operator_token}"})
    assert r.status_code == 403


def test_chiave_giusta_vede_solo_i_job_della_vm_del_cluster(client, admin_token, nodi):
    chiave = _chiave(client, admin_token)
    r = client.get(f"/api/pannello-pve/vm/100?{MEMBRI}", headers=_dal_nodo(chiave))
    assert r.status_code == 200
    nomi = [j["nome"] for j in r.json()["job"]]
    assert nomi == ["replica-100"]  # né la VM 101 né la 100 dell'altro cluster
    assert r.json()["job"][0]["avviabile"] is True


def test_chiave_sbagliata_o_vecchia_rifiutata(client, admin_token, nodi):
    vecchia = _chiave(client, admin_token)
    _chiave(client, admin_token)  # rifatta: la vecchia non vale più
    assert client.get(f"/api/pannello-pve/vm/100?{MEMBRI}", headers=_dal_nodo(vecchia)).status_code == 401
    assert client.get(f"/api/pannello-pve/vm/100?{MEMBRI}", headers=_dal_nodo(vecchia + "x")).status_code == 401


def test_spento_rifiuta_anche_la_chiave_giusta(client, admin_token, nodi):
    chiave = _chiave(client, admin_token)
    client.post("/api/pannello-pve/admin/spegni", headers={"Authorization": f"Bearer {admin_token}"})
    assert client.get(f"/api/pannello-pve/vm/100?{MEMBRI}", headers=_dal_nodo(chiave)).status_code == 401


def test_admin_non_piu_admin_la_chiave_non_vale(client, db, admin_token, admin_user, nodi):
    chiave = _chiave(client, admin_token)
    admin_user.role = "operator"
    db.commit()
    assert client.get(f"/api/pannello-pve/vm/100?{MEMBRI}", headers=_dal_nodo(chiave)).status_code == 401


def test_la_chiave_non_apre_le_altre_rotte(client, admin_token, nodi):
    chiave = _chiave(client, admin_token)
    assert client.get("/api/sync-jobs", headers=_dal_nodo(chiave)).status_code == 401
    assert client.get("/api/sync-jobs", headers={"Authorization": f"Bearer {chiave}"}).status_code == 401


def test_la_chiave_non_si_rilegge(client, db, admin_token, nodi):
    chiave = _chiave(client, admin_token)
    r = client.get("/api/pannello-pve/admin/stato", headers={"Authorization": f"Bearer {admin_token}"})
    assert chiave not in r.text
    assert chiave not in str(pp._riga(db, pp.K_IMPRONTA).value)


@pytest.mark.parametrize("utente", ["", "mario pve", "x" * 200, "a;rm"])
def test_utente_proxmox_non_valido(client, admin_token, nodi, utente):
    chiave = _chiave(client, admin_token)
    assert client.get(f"/api/pannello-pve/vm/100?{MEMBRI}", headers=_dal_nodo(chiave, utente)).status_code == 400


def test_avvia_solo_un_job_di_quella_vm(client, admin_token, nodi, db):
    chiave = _chiave(client, admin_token)
    altra = db.query(SyncJob).filter(SyncJob.name == "altra-vm").first()
    r = client.post(f"/api/pannello-pve/vm/100/avvia/replica/{altra.id}?{MEMBRI}", headers=_dal_nodo(chiave))
    assert r.status_code == 404
    r = client.post(f"/api/pannello-pve/vm/100/avvia/nas/1?{MEMBRI}", headers=_dal_nodo(chiave))
    assert r.status_code == 400
