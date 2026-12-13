"""Esiti dei 14 giorni per la dashboard (3.43.0): job di ogni tipo + esecuzioni.

Il caso che conta: un ripristino via PBS scrive anche righe «backup» col PROPRIO
id (dataset «vm/<id>»); non devono finire sul job di backup che ha lo stesso id.
"""
from datetime import datetime, timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from database import Base, BackupJob, JobLog, Node, RecoveryJob, ReplicaPBSJob, SyncJob, get_db
from routers import host_info as host_info_router
from routers.auth import get_current_user
from services.nas_sync import models as _nas_models  # noqa: F401  (tabelle nel metadata)
from services.vm_snapshot import models as _snap_models  # noqa: F401


class _Utente:
    def __init__(self, role="admin", allowed_nodes=None):
        self.role = role
        self.allowed_nodes = allowed_nodes


def _app(utente):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    Sessione = sessionmaker(bind=engine)
    db = Sessione()
    ora = datetime.utcnow()
    db.add_all([
        Node(id=1, name="px1", hostname="px1", node_type="pve"),
        Node(id=2, name="px2", hostname="px2", node_type="pve"),
        Node(id=3, name="pbs", hostname="pbs", node_type="pbs"),
    ])
    db.flush()
    db.add_all([
        SyncJob(id=1, name="rep-web", source_node_id=1, dest_node_id=2, source_dataset="a", dest_dataset="b",
                vm_id=101, vm_name="web", is_active=True, schedule="0 2 * * *"),
        SyncJob(id=2, name="rep-db", source_node_id=2, dest_node_id=1, source_dataset="c", dest_dataset="d",
                vm_id=102, vm_name="db", is_active=True),
        BackupJob(id=5, name="bk-web", source_node_id=1, pbs_node_id=3, vm_id=101, is_active=True),
        RecoveryJob(id=5, name="dr-db", source_node_id=2, pbs_node_id=3, dest_node_id=1, vm_id=102, is_active=True),
        # stesso id 1 della replica ZFS: tipo diverso, non si confondono
        ReplicaPBSJob(id=1, name="rp-web", source_node_id=1, vm_id=101, vm_name="web", pbs_node_id=3,
                      dest_node_id=2, dest_vm_id=9101, dest_storage="local-lvm", is_active=True),
    ])
    db.add_all([
        JobLog(job_type="sync", job_id=1, status="success", started_at=ora - timedelta(days=1), duration=30),
        JobLog(job_type="sync", job_id=1, status="failed", started_at=ora, message="ssh: connessione rifiutata"),
        JobLog(job_type="sync", job_id=1, status="success", started_at=ora - timedelta(days=30)),  # fuori finestra
        JobLog(job_type="sync", job_id=99, status="success", started_at=ora),  # job cancellato
        JobLog(job_type="backup", job_id=5, status="success", started_at=ora),  # job di backup vero
        JobLog(job_type="backup", job_id=5, status="success", started_at=ora, dataset="vm/102"),  # fase del ripristino 5
        JobLog(job_type="recovery", job_id=5, status="success", started_at=ora),
        JobLog(job_type="sync", job_id=2, status="success", started_at=ora),
        JobLog(job_type="replica_pbs", job_id=1, status="success", started_at=ora, dataset="vm/101"),
    ])
    db.commit()
    db.close()

    app = FastAPI()
    app.include_router(host_info_router.router, prefix="/api")

    def _db():
        s = Sessione()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = lambda: utente
    return TestClient(app)


def test_esiti_admin_vede_tutto_e_scarta_le_fasi_del_ripristino():
    r = _app(_Utente()).get("/api/dashboard/esiti-recenti?giorni=14")
    assert r.status_code == 200, r.text
    corpo = r.json()
    chiavi = {(j["tipo"], j["id"]) for j in corpo["job"]}
    assert {("replica", 1), ("replica", 2), ("backup_pbs", 5), ("ripristino_pbs", 5)} <= chiavi

    es = corpo["esecuzioni"]
    rep1 = [e for e in es if e["tipo"] == "replica" and e["job_id"] == 1]
    assert len(rep1) == 2                                  # quella di 30 giorni fa resta fuori
    fallita = [e for e in rep1 if e["stato"] == "failed"][0]
    assert fallita["messaggio"] == "ssh: connessione rifiutata"
    assert fallita["inizio"].endswith("Z")                  # UTC marcato per il browser
    assert [e for e in rep1 if e["stato"] == "success"][0]["messaggio"] is None

    backup5 = [e for e in es if e["tipo"] == "backup_pbs" and e["job_id"] == 5]
    assert len(backup5) == 1                                # la fase «vm/102» del ripristino no
    assert not [e for e in es if e["job_id"] == 99]         # job cancellato: fuori

    rp = [j for j in corpo["job"] if j["tipo"] == "replica_pbs"]
    assert len(rp) == 1 and (rp[0]["dest_nodo_id"], rp[0]["dest_vm_id"]) == (2, 9101)
    assert len([e for e in es if e["tipo"] == "replica_pbs" and e["job_id"] == 1]) == 1
    assert len(rep1) == 2                                   # la corsa della replica PBS 1 non va sulla ZFS 1

    web = [j for j in corpo["job"] if j["tipo"] == "replica" and j["id"] == 1][0]
    assert web["vm_ids"] == [101] and web["vm_nome"] == "web" and web["pianificazione"] == "0 2 * * *"
    assert (web["dest_nodo_id"], web["dest_vm_id"]) == (2, 101)       # copia registrata: stesso vmid
    assert web["prossima"] and web["prossima"].endswith("Z")


def test_esiti_utente_limitato_vede_solo_i_suoi_nodi():
    r = _app(_Utente(role="operator", allowed_nodes=[1])).get("/api/dashboard/esiti-recenti")
    assert r.status_code == 200, r.text
    corpo = r.json()
    chiavi = {(j["tipo"], j["id"]) for j in corpo["job"]}
    assert ("replica", 1) in chiavi and ("backup_pbs", 5) in chiavi
    assert ("replica", 2) not in chiavi and ("ripristino_pbs", 5) not in chiavi
    assert not [e for e in corpo["esecuzioni"] if e["tipo"] == "replica" and e["job_id"] == 2]


def test_giorni_fuori_dai_limiti_rifiutati():
    assert _app(_Utente()).get("/api/dashboard/esiti-recenti?giorni=0").status_code == 422
