"""Esito di una copia con il database occupato (DTS, 26/12/2026).

Il NasSyncJob «Funzione» è fallito per «database is locked», l'esito non è stato
scritto, il job è rimasto «running» e l'avviso non è partito. Qui SQLite è un file
vero, con un secondo collegamento che tiene la scrittura.
"""

import asyncio
import sqlite3
from datetime import datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import (
    Base, FileEndpoint, FileEndpointType, FileReplicationJob, JobLog, Node, PBSTask,
)
from services import esiti_syslog, pbs_raccolta, scrittura_db
from services.file_replication import file_replication_execution as worm
from services.nas_sync import execution, ripristino
from services.nas_sync.engine_direct_rsync import StepResult
from services.nas_sync.engine_rclone import cartella_non_letta
from services.nas_sync.models import NasSyncJob
from services.nas_sync.resoconto import cartelle_non_lette, totali


@pytest.fixture()
def ambiente(tmp_path, monkeypatch):
    percorso = tmp_path / "prova.db"
    engine = create_engine(
        f"sqlite:///{percorso}", connect_args={"check_same_thread": False, "timeout": 0.1}
    )
    with engine.connect() as c:
        c.exec_driver_sql("PRAGMA journal_mode=WAL")
    Base.metadata.create_all(bind=engine)
    Sessione = sessionmaker(bind=engine, autoflush=False)
    for modulo in (execution, worm, ripristino):
        monkeypatch.setattr(modulo, "SessionLocal", Sessione)
    monkeypatch.setattr(scrittura_db, "ATTESE_S", (0.1, 0.2, 0.3, 0.5))
    avvisi = []

    async def _nas(job, source, dest, **dati):
        avvisi.append((dati["status"], source.name, dati.get("error"), dati.get("progress")))

    async def _worm(**dati):
        avvisi.append((dati["status"], dati["source"].name, dati.get("error"), None))

    monkeypatch.setattr(execution, "notify_nas_sync_result", _nas)
    monkeypatch.setattr(worm, "notify_file_replication_result", _worm)
    db = Sessione()
    db.add_all([
        FileEndpoint(id=1, name="s", endpoint_type=FileEndpointType.SYNOLOGY, host="1", port=1,
                     protocol="api", username="u", password_enc="x", extra_config={}),
        FileEndpoint(id=2, name="d", endpoint_type=FileEndpointType.QNAP, host="2", port=1,
                     protocol="api", username="u", password_enc="x",
                     extra_config={"rsync_module": "DATI", "rsync_password_enc": "x"}),
        NasSyncJob(id=1, name="j", source_endpoint_id=1, dest_endpoint_id=2, source_paths=["/C/docs"],
                   dest_base_path="", sync_method="auto", notify_mode="failure"),
        FileReplicationJob(id=1, name="w", source_endpoint_id=1, dest_endpoint_id=2,
                           source_paths=["/C"], dest_staging_path="/share/DATI", last_run_status="success"),
    ])
    db.commit()
    db.close()
    yield percorso, Sessione, avvisi
    engine.dispose()


def _blocca(percorso):
    con = sqlite3.connect(percorso, isolation_level=None)
    con.execute("BEGIN IMMEDIATE")
    return con


def _corsa(percorso, motore, sblocca_dopo):
    """Lancia il job; `motore` blocca il database, che si libera (o no) dopo un po'."""
    async def _tutto():
        tenuti = []

        async def _motore(_ctx):
            tenuti.append(_blocca(percorso))
            if sblocca_dopo is not None:
                asyncio.get_running_loop().call_later(sblocca_dopo, tenuti[0].rollback)
            return motore()

        await execution.execute_nas_sync_job(1, _engine_runner=_motore)
        for t in tenuti:
            t.close()

    asyncio.run(_tutto())


def _stato(Sessione):
    db = Sessione()
    try:
        job = db.get(NasSyncJob, 1)
        return job.current_status, job.last_run_status, [r.status for r in db.query(JobLog).all()]
    finally:
        db.close()


def test_il_fallimento_si_scrive_appena_il_database_si_libera(ambiente):
    percorso, Sessione, avvisi = ambiente

    def _rotto():
        raise RuntimeError("boom")

    _corsa(percorso, _rotto, 0.5)
    assert _stato(Sessione) == ("failed", "failed", ["failed"])
    assert [a[0] for a in avvisi] == ["failed"]


def test_una_copia_riuscita_resta_riuscita(ambiente):
    percorso, Sessione, avvisi = ambiente
    _corsa(percorso, StepResult, 0.5)
    assert _stato(Sessione) == ("idle", "success", ["success"])
    assert [a[0] for a in avvisi] == ["success"]


def test_database_mai_libero_l_avviso_parte_lo_stesso(ambiente):
    percorso, _Sessione, avvisi = ambiente
    _corsa(percorso, StepResult, None)
    assert [a[0] for a in avvisi] == ["failed"]
    assert "locked" in avvisi[0][2]
    assert not execution.is_job_running(1)


def test_origine_mancante_avvisa(ambiente):
    _percorso, Sessione, avvisi = ambiente
    db = Sessione()
    db.query(FileEndpoint).filter(FileEndpoint.id == 1).delete()
    db.commit()
    db.close()
    asyncio.run(execution.execute_nas_sync_job(1))
    asyncio.run(worm.execute_file_replication_job(1))
    assert [a[0] for a in avvisi] == ["failed", "failed"]


def test_worm_fallimento_col_database_occupato(ambiente, monkeypatch):
    percorso, Sessione, avvisi = ambiente

    async def _tutto():
        tenuto = []

        def _rotto(*_a, **_k):
            tenuto.append(_blocca(percorso))
            asyncio.get_running_loop().call_later(0.5, tenuto[0].rollback)
            raise RuntimeError("boom")

        monkeypatch.setattr(worm, "_preflight_rsync_tools", lambda *_: None)
        monkeypatch.setattr(worm, "preflight_rclone", lambda: None)
        monkeypatch.setattr(worm, "build_sync_plan", _rotto)
        await worm.execute_file_replication_job(1)
        tenuto[0].close()

    asyncio.run(_tutto())
    db = Sessione()
    assert db.get(FileReplicationJob, 1).current_status == "failed"
    assert [r.status for r in db.query(JobLog).all()] == ["failed"]
    db.close()
    assert [a[0] for a in avvisi] == ["failed"]


def test_riavvio_chiude_job_e_registro(ambiente):
    _percorso, Sessione, _avvisi = ambiente
    db = Sessione()
    db.get(NasSyncJob, 1).current_status = "running"
    db.get(FileReplicationJob, 1).current_status = "running"
    db.add_all([JobLog(job_type="nas_sync", job_id=1, status="started"),
                JobLog(job_type="file_replication", job_id=1, status="started")])
    db.commit()
    db.close()
    assert execution.reconcile_stale_running_jobs() == 1
    assert worm.reconcile_stale_running_jobs() == 1
    db = Sessione()
    assert [r.status for r in db.query(JobLog).all()] == ["failed", "failed"]
    assert db.get(FileReplicationJob, 1).last_run_status == "failed"
    db.close()


def test_ripristino_toglie_le_chiavi_anche_senza_database(ambiente, tmp_path, monkeypatch):
    percorso, _Sessione, _avvisi = ambiente
    cfg = tmp_path / "rclone.conf"
    cfg.write_text("chiavi")

    async def _finto(*_a, **_k):
        return StepResult()

    monkeypatch.setattr(ripristino, "esegui_rclone", _finto)
    tenuto = _blocca(percorso)
    asyncio.run(ripristino.esegui(1, [], str(cfg), "x", False))
    tenuto.close()
    assert not cfg.exists()
    assert ripristino.stato(1)["status"] == "failed"


def test_la_raccolta_pbs_non_tiene_il_database_mentre_aspetta(ambiente, monkeypatch):
    """La causa: DELETE e flush, poi ssh e posta, e il commit solo alla fine."""
    percorso, Sessione, _avvisi = ambiente
    upid = "UPID:pbs:0000A1B2:00C3D4E5:00000001:675A0000:verificationjob:ds:root@pam:"
    inizio = int((datetime(2026, 12, 26, 0, 30) - datetime(1970, 1, 1)).total_seconds())
    risposta = (
        '{"usage":[{"store":"ds","total":100,"used":95,"avail":5}],"sync":[],"verify":[],"prune":[],"tasks":['
        f'{{"upid":"{upid}","worker_type":"verificationjob","worker_id":"ds","starttime":{inizio},'
        f'"endtime":{inizio + 60},"status":"errore"}}]}}'
    )
    liberi = []

    def _prova_a_scrivere(dove):
        con = sqlite3.connect(percorso, timeout=0, isolation_level=None)
        try:
            con.execute("BEGIN IMMEDIATE")
            con.execute("ROLLBACK")
            liberi.append((dove, True))
        except sqlite3.OperationalError:
            liberi.append((dove, False))
        finally:
            con.close()

    async def _esegui(_node, comando, timeout=90):
        _prova_a_scrivere("log" if "task log" in comando else "lettura")
        return True, ("riga" if "task log" in comando else risposta if "tasks" in comando else "{}"), ""

    async def _avvisi_finti(*_a, **_k):
        _prova_a_scrivere("avvisi")
        return 0

    monkeypatch.setattr(pbs_raccolta, "_esegui", _esegui)
    monkeypatch.setattr(pbs_raccolta, "manda_avvisi", _avvisi_finti)
    monkeypatch.setattr(esiti_syslog, "registra", lambda **_k: False)
    db = Sessione()
    nodo = Node(name="pbs", hostname="10.0.0.9", node_type="pbs")
    db.add(nodo)
    db.commit()
    db.add(PBSTask(node_id=nodo.id, upid="vecchio", worker_type="x", started_at=datetime(2026, 12, 26), inviato=True))
    db.commit()
    asyncio.run(pbs_raccolta.raccogli_nodo(db, nodo, datetime(2026, 12, 26, 1, 0)))
    db.close()
    assert {d for d, _ in liberi} == {"lettura", "log", "avvisi"}
    assert all(ok for _, ok in liberi), liberi


def test_cartelle_non_lette_anche_dentro_e_con_rclone():
    passi = [{"etichetta": "/F", "problemi": [
        'rsync: [sender] opendir "/volume1/F/Acquisti/2026" failed: Permission denied (13)',
        'rsync: [sender] change_dir "/volume1/F/IT" failed: Permission denied (13)',
    ]}]
    assert [c["percorso"] for c in cartelle_non_lette(passi)] == ["/volume1/F/Acquisti/2026", "/volume1/F/IT"]
    assert totali(passi)["non_lette"] == 2 and totali(passi)["saltati"] == 0
    riga = '{"level":"error","msg":"error reading source directory: permission denied","object":"IT"}'
    assert cartella_non_letta(riga) == "IT — permission denied"
    assert cartella_non_letta("testo") is None
