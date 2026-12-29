"""Copie dei NAS: l'esito dice quello che è successo davvero, e la copia speculare non svuota la copia.

29/12/2026. rsync è quello vero, sul disco locale; di finto c'è solo il NAS.
"""
import asyncio
import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from database import Base, FileEndpoint, FileEndpointType, JobLog
from services.nas_sync import attesa_s3, engine_direct_rsync, engine_rclone, execution
from services.nas_sync.engine_direct_rsync import StepResult, build_remote_rsync_script, run_direct_rsync
from services.nas_sync.models import NasSyncJob
from services.nas_sync.state import assign_run_state, set_du_catalog

_AIUTO = subprocess.run(["rsync", "--help"], capture_output=True, text=True).stdout if shutil.which("rsync") else ""
serve_rsync = pytest.mark.skipif("--info" not in _AIUTO or os.geteuid() == 0, reason="serve rsync 3.1+ e un utente normale")


@pytest.fixture()
def nas(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    sessione = sessionmaker(bind=engine)
    monkeypatch.setattr(execution, "SessionLocal", sessione)
    avvisi = []

    async def avvisa(job, s, d, **dati):
        avvisi.append(dati)
    monkeypatch.setattr(execution, "notify_nas_sync_result", avvisa)
    db = sessione()
    db.add_all([
        FileEndpoint(id=1, name="nas-a", endpoint_type=FileEndpointType.SYNOLOGY, host="192.0.2.10", port=1, protocol="api",
                     username="copia", password_enc="x", extra_config={}),
        FileEndpoint(id=2, name="nas-b", endpoint_type=FileEndpointType.QNAP, host="192.0.2.20", port=1, protocol="api",
                     username="copia", password_enc="x", extra_config={"rsync_module": "DATI"}),
        NasSyncJob(id=1, name="ufficio", source_endpoint_id=1, dest_endpoint_id=2, source_paths=["/Dati"],
                   dest_base_path="", sync_method="auto", notify_mode="always"),
    ])
    db.commit()

    class Nas:
        def catalogo(self, *nomi):
            job = db.get(NasSyncJob, 1)
            voci = [{"path": f"/Dati/{n}", "name": n, "bytes": 1} for n in nomi]
            assign_run_state(job, set_du_catalog({}, "/Dati", voci, len(voci), None, "x"))
            db.commit()

        def corsa(self, passo=None, **k):
            visti = []

            async def motore(c):
                visti.append(c["folder_path"] or c["src_path"])
                r = passo(c) if passo else StepResult()
                return await r if asyncio.iscoroutine(r) else r
            asyncio.run(execution.execute_nas_sync_job(1, _engine_runner=motore, **k))
            db.expire_all()
            log = db.query(JobLog).order_by(JobLog.id.desc()).first()
            return visti, db.get(NasSyncJob, 1), log
    n = Nas()
    n.db, n.avvisi = db, avvisi
    return n


def _guasto_su(cartella):
    def passo(c):
        if c["folder_path"] == cartella:
            raise RuntimeError("rete caduta")
        return StepResult()
    return passo


# ------------------------------------------------------------------ 3. ripresa

def test_la_corsa_all_orario_ricontrolla_tutto(nas):
    nas.catalogo("a", "b", "c")
    nas.corsa(_guasto_su("/Dati/c"), triggered_by="scheduled")
    visti, job, log = nas.corsa(triggered_by="scheduled")
    assert visti == ["/Dati", "/Dati/a", "/Dati/b", "/Dati/c", "/Dati"]
    assert log.status == "success" and "ipresa" not in log.message


def test_la_ripresa_a_mano_lo_dice_e_scade(nas):
    nas.catalogo("a", "b", "c")
    nas.corsa(_guasto_su("/Dati/c"))
    job = nas.db.get(NasSyncJob, 1)
    stato = json.loads(json.dumps(job.run_state))
    stato["done_at"]["/Dati/a"] = (datetime.utcnow() - timedelta(hours=7)).isoformat()
    assign_run_state(job, stato)
    nas.db.commit()
    visti, _, log = nas.corsa()
    assert visti == ["/Dati", "/Dati/a", "/Dati/c", "/Dati"]
    assert "Ripresa: 1 cartelle" in log.message and "Ripresa: 1 cartelle" in log.output


def test_dopo_l_attesa_di_s3_riprende(nas):
    nas.catalogo("a", "b")
    nas.corsa(_guasto_su("/Dati/b"))
    nas.db.get(NasSyncJob, 1).current_status = attesa_s3.STATO
    nas.db.commit()
    assert nas.corsa(triggered_by="scheduled")[0] == ["/Dati", "/Dati/b", "/Dati"]


# ------------------------------------------------------------------ 4. file non copiati

NEGATO = 'rsync: [sender] send_files failed to open "/volume1/Dati/a.xls": Permission denied (13)'


@pytest.mark.parametrize("righe,esito", [
    ([NEGATO], "warning"),
    (["file has vanished: /volume1/Dati/~tmp"], "success"),
    (['skipping non-regular file "presa.sock"'], "success"),
])
def test_file_non_copiati_e_con_avvisi(nas, righe, esito):
    _, job, log = nas.corsa(lambda c: StepResult(exit_code=23, problem_lines=righe))
    assert (job.last_run_status, log.status, nas.avvisi[-1]["status"]) == (esito,) * 3
    if esito == "warning":
        assert "1 file non copiati" in log.message and "Esito: con avvisi" in log.output
        assert "1 file non copiati" in nas.avvisi[-1]["progress"]["hint"]


# ------------------------------------------------------------------ 12. cartella sparita, 9. origine vuota

def _rsync_vero(origine, copia, speculare=False):
    """Lo script che gira sul NAS, su due cartelle locali, letto dal motore vero."""
    script = build_remote_rsync_script(f"{origine}/", f"{copia}/", exclude_lines=[], delete_on_dest=speculare,
                                       bandwidth_limit_kb=None)

    async def passo():
        return await run_direct_rsync(
            FileEndpoint(name="a", endpoint_type=FileEndpointType.SYNOLOGY, host="h", port=1, protocol="api", username="u"),
            FileEndpoint(name="b", endpoint_type=FileEndpointType.QNAP, host="h", port=1, protocol="api", username="u",
                         extra_config={"rsync_module": "DATI"}),
            "/Dati", "", exclude_lines=[], delete_on_dest=speculare, bandwidth_limit_kb=None, on_event=None,
            cancel_check=None, process_registry=[], argv_override=["sh", "-c", script, "ssh"])
    return passo()


@serve_rsync
def test_cartella_scelta_sparita_e_fallita(nas, tmp_path, monkeypatch):
    monkeypatch.setattr(execution, "build_source_fs_path", lambda s, p: f"{tmp_path}{p}/")
    _, job, log = nas.corsa(lambda c: _rsync_vero(tmp_path / "Dati", tmp_path / "copia"))
    assert (job.last_run_status, job.current_status, log.status) == ("failed",) * 3
    assert "non ci sono più sull'origine" in log.error and "/Dati" in log.error and "FALLITA" in log.output
    assert nas.avvisi[-1]["status"] == "failed" and nas.avvisi[-1]["error"] == log.error


def test_se_ne_manca_una_le_altre_si_copiano_lo_stesso(nas):
    nas.db.get(NasSyncJob, 1).source_paths = ["/Dati", "/Foto"]
    nas.db.commit()
    nas.catalogo("a")

    def passo(c):
        if c["src_path"].startswith("/Dati"):
            return StepResult(exit_code=23, problem_lines=[
                f'rsync: [sender] change_dir "/volume1{c["src_path"]}" failed: No such file or directory (2)'])
        return StepResult()
    visti, _, log = nas.corsa(passo)
    assert visti == ["/Dati", "/Foto"] and log.status == "failed"


def test_una_sottocartella_sparita_resta_una_voce_vecchia(nas):
    nas.catalogo("a", "b")
    _, _, log = nas.corsa(lambda c: StepResult(exit_code=23, problem_lines=[
        'rsync: [sender] change_dir "/volume1/Dati/a" failed: No such file or directory (2)'])
        if c["folder_path"] == "/Dati/a" else StepResult())
    assert log.status == "success"


@serve_rsync
def test_origine_vuota_non_svuota_la_copia(nas, tmp_path):
    (tmp_path / "Dati").mkdir()
    (tmp_path / "copia").mkdir()
    (tmp_path / "copia" / "importante.txt").write_text("x")
    _, _, log = nas.corsa(lambda c: _rsync_vero(tmp_path / "Dati", tmp_path / "copia", True))
    assert (tmp_path / "copia" / "importante.txt").exists()
    assert log.status == "warning" and "vuote sull'origine" in log.message and "1 voci" in log.message


@serve_rsync
def test_tetto_alle_cancellazioni(nas, tmp_path, monkeypatch):
    monkeypatch.setattr(engine_direct_rsync, "MAX_CANCELLAZIONI", 3)
    for d in ("Dati", "copia"):
        (tmp_path / d).mkdir()
        (tmp_path / d / "resta").write_text("x")
    for i in range(5):
        (tmp_path / "copia" / f"via{i}").write_text("x")
    _, _, log = nas.corsa(lambda c: _rsync_vero(tmp_path / "Dati", tmp_path / "copia", True))
    assert len(list((tmp_path / "copia").iterdir())) == 3 and (tmp_path / "copia" / "resta").exists()
    assert log.status == "warning" and "2 voci" in log.message
    _, _, log = nas.corsa(lambda c: _rsync_vero(tmp_path / "Dati", tmp_path / "copia", True))
    assert log.status == "success" and [p.name for p in (tmp_path / "copia").iterdir()] == ["resta"]


@pytest.mark.parametrize("voci,comando", [([], "copy"), (["a.txt"], "sync")])
def test_origine_windows_vuota_non_si_specchia(monkeypatch, voci, comando):
    visti = []

    async def elenca(ep, remoto, **k):
        return voci, []

    async def esegui(cmd, cfg, **k):
        visti.append(cmd[1])
        return StepResult()
    monkeypatch.setattr(engine_rclone, "elenca", elenca)
    monkeypatch.setattr(engine_rclone, "esegui_rclone", esegui)
    monkeypatch.setattr(engine_rclone, "build_rclone_config", lambda s, d: ("cfg", None, None))
    r = asyncio.run(engine_rclone.run_rclone_step(
        FileEndpoint(name="w", endpoint_type=FileEndpointType.WINDOWS, host="h", username="u"),
        FileEndpoint(name="q", endpoint_type=FileEndpointType.QNAP, host="k", username="u"),
        "/Dati/a", "/share/DATI", delete_on_dest=True, size_only=False, bandwidth_limit_kb=None, filter_file=None,
        on_event=None, cancel_check=None, process_registry=[]))
    assert visti == [comando] and r.origine_vuota is (not voci)
