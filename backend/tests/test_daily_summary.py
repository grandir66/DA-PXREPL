"""Test riepilogo giornaliero esteso a tutti i moduli."""

import asyncio
from datetime import datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from database import Base, FileEndpoint, FileEndpointType, HostBackupJob, Node, SyncJob
from services import notification_service as ns_module
from services.nas_sync.models import NasSyncJob
from services.notification_service import notification_service
from services.vm_snapshot.models import VmSnapshotJob


class _StubConfig:
    smtp_enabled = True
    webhook_enabled = False
    telegram_enabled = False


@pytest.fixture()
def env(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(bind=engine)
    TestSession = sessionmaker(bind=engine)
    monkeypatch.setattr(ns_module, "SessionLocal", TestSession)
    monkeypatch.setattr(notification_service, "_load_config", lambda: _StubConfig())
    monkeypatch.setattr(notification_service, "_configure_email_service", lambda cfg: None)
    captured: dict = {}

    def _capture(summary):
        captured.update(summary)
        return True, "ok"

    monkeypatch.setattr(notification_service, "_send_daily_summary_email", _capture)

    db = TestSession()
    node = Node(name="px1", hostname="10.0.0.1")
    db.add(node)
    db.commit()
    db.add_all([
        SyncJob(name="replica-web", source_node_id=node.id, dest_node_id=node.id,
                source_dataset="rpool/data/vm-100-disk-0", dest_dataset="rpool/replica",
                vm_id=100, vm_name="web01"),
        HostBackupJob(name="hostbk-px1", node_id=node.id, dest_path="/var/backups/x",
                      last_backup_size=2048),
        NasSyncJob(name="nas-docs", source_endpoint_id=1, dest_endpoint_id=2,
                   source_paths=["/Condivisa/docs"], dest_base_path="/share/DATI",
                   last_run_status="success", last_run_at=datetime(2026, 7, 23, 3, 0)),
        VmSnapshotJob(name="snap-daily", label="daily", keep=7,
                      run_state={"results": [{"vmid": 100}], "summary": {"pruned_total": 2}},
                      last_run_status="success", last_run_at=datetime(2026, 7, 23, 3, 5)),
        FileEndpoint(name="syno", endpoint_type=FileEndpointType.SYNOLOGY, host="1",
                     port=1, protocol="api", username="u"),
        FileEndpoint(name="qnap", endpoint_type=FileEndpointType.QNAP, host="2",
                     port=1, protocol="api", username="u"),
    ])
    db.commit()
    db.close()
    return captured


def test_daily_summary_covers_all_modules(env):
    captured = env
    result = asyncio.run(notification_service.send_daily_summary())
    assert result["sent"] is True
    jobs = captured["jobs"]
    types = {j["type"] for j in jobs}
    assert types == {"sync", "host_backup", "nas_sync", "vm_snapshot"}
    assert captured["total_jobs"] == 4

    by_type = {j["type"]: j for j in jobs}
    assert by_type["sync"]["vm_name"] == "web01"
    assert by_type["sync"]["vm_id"] == 100
    assert by_type["host_backup"]["last_transferred"] == "2.0 KB"
    assert by_type["nas_sync"]["source_node"] == "syno"
    assert by_type["nas_sync"]["dest_node"] == "qnap"
    assert by_type["vm_snapshot"]["source_dataset"] == "label daily"
    assert "keep 7" in by_type["vm_snapshot"]["dest_dataset"]


def _solo(monkeypatch, *righe):
    """Un impianto che ha soltanto questi job; ritorna il riepilogo composto."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    sessione = sessionmaker(bind=engine)
    monkeypatch.setattr(ns_module, "SessionLocal", sessione)
    monkeypatch.setattr(notification_service, "_load_config", lambda: _StubConfig())
    monkeypatch.setattr(notification_service, "_configure_email_service", lambda cfg: None)
    preso: dict = {}
    monkeypatch.setattr(notification_service, "_send_daily_summary_email", lambda s: (preso.update(s), (True, "ok"))[1])
    db = sessione()
    db.add_all([Node(id=1, name="pve-a", hostname="192.0.2.10"), Node(id=2, name="pve-b", hostname="192.0.2.11"), *righe])
    db.commit()
    db.close()
    assert asyncio.run(notification_service.send_daily_summary())["sent"] is True
    return preso


def test_un_impianto_di_soli_backup_riceve_il_riepilogo(monkeypatch):
    """Senza repliche il riepilogo si fermava su `job_logs` non definita (29/12/2026)."""
    from database import JobLog
    s = _solo(monkeypatch, HostBackupJob(id=1, name="h", node_id=1, dest_path="/x"),
              JobLog(job_type="host_backup", job_id=1, status="failed", error="disco pieno", started_at=datetime.utcnow()))
    assert s["failed"] == 1 and s["jobs"][0]["esito_finale"] == "failed" and s["jobs"][0]["last_error"] == "disco pieno"


def test_la_replica_via_pbs_e_nel_riepilogo(monkeypatch):
    """«Solo nel riepilogo» voleva dire da nessuna parte: i suoi errori non arrivavano (29/12/2026)."""
    from database import JobLog, ReplicaPBSJob
    from services import notification_summary as ns
    s = _solo(
        monkeypatch,
        ReplicaPBSJob(id=1, name="r", source_node_id=1, vm_id=101, vm_name="centralino", pbs_node_id=1, dest_node_id=2,
                      dest_vm_id=9101, dest_storage="thin", last_status="failed", last_run=datetime.utcnow()),
        JobLog(job_type="replica_pbs", job_id=1, status="failed", error="backup non riuscito", started_at=datetime.utcnow()),
        JobLog(job_type="sync", job_id=1, status="success", started_at=datetime.utcnow()),
    )
    assert (s["total_runs"], s["failed"]) == (1, 1)
    testo = ns.render_testo(s, impianto="prova")
    assert "REPL-PBS" in testo and "centralino (101)" in testo and "backup non riuscito" in testo
    assert ns.oggetto_mail(s, impianto="prova").startswith("❌")


def test_ogni_tipo_di_job_con_avvisi_e_nel_riepilogo():
    """Un tipo di job nuovo che si dichiara «solo nel riepilogo» deve esserci davvero."""
    import inspect

    import services.nas_sync.models  # noqa: F401
    import services.vm_snapshot.models  # noqa: F401
    testo = inspect.getsource(ns_module.NotificationService.send_daily_summary)
    con_avvisi = [m.class_.__name__ for m in Base.registry.mappers
                  if {"notify_mode", "is_active"} <= set(m.columns.keys())]
    assert "ReplicaPBSJob" in con_avvisi
    assert [n for n in con_avvisi if f"db.query({n})" not in testo] == []


def test_con_avvisi_non_e_tutto_regolare(monkeypatch):
    from database import JobLog
    from services import notification_summary as ns
    s = _solo(monkeypatch, NasSyncJob(id=1, name="n", source_endpoint_id=1, dest_endpoint_id=2, source_paths=["/a"],
                                     dest_base_path="/b", last_run_status="warning", last_run_at=datetime.utcnow()),
              JobLog(job_type="nas_sync", job_id=1, status="warning", error="2 cartelle non lette", started_at=datetime.utcnow()))
    assert "1 job con avvisi" in ns.oggetto_mail(s, impianto="prova")
    assert "2 cartelle non lette" in ns.render_testo(s, impianto="prova")
    assert "nessun guasto" not in ns.render_html(s, impianto="prova")
