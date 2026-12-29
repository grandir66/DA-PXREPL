"""Copia file verso QNAP: niente cartelle mescolate, e un'origine vuota non svuota la copia.

29/12/2026. rsync è quello vero, su cartelle locali: di finto ci sono solo gli endpoint.
"""
import asyncio
import os
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from database import FileEndpoint, FileEndpointRole, FileEndpointType, FileReplicationJob, JobLog
from services.file_replication import file_replication_execution as esecuzione
from services.file_replication import file_sync_service, rclone_sync
from services.file_replication.file_sync_service import build_sync_plan

_AIUTO = subprocess.run(["rsync", "--help"], capture_output=True, text=True).stdout if shutil.which("rsync") else ""
serve_rsync = pytest.mark.skipif("--info" not in _AIUTO, reason="serve rsync 3.1+")


def _endpoint(db, tipo=FileEndpointType.LINUX):
    src = FileEndpoint(name="origine", endpoint_type=tipo, role=FileEndpointRole.SOURCE, host="192.0.2.10", port=22,
                       protocol="ssh", username="copia")
    dst = FileEndpoint(name="qnap", endpoint_type=FileEndpointType.QNAP, role=FileEndpointRole.DESTINATION,
                       host="192.0.2.20", port=22, protocol="ssh", username="copia")
    db.add_all([src, dst])
    db.commit()
    return src, dst


# ------------------------------------------------------------------ 9. origine vuota

@pytest.fixture()
def corsa(db, tmp_path, monkeypatch):
    src, dst = _endpoint(db)
    (tmp_path / "origine").mkdir()
    (tmp_path / "copia" / "origine").mkdir(parents=True)
    job = FileReplicationJob(name="j", source_endpoint_id=src.id, dest_endpoint_id=dst.id, delete_on_dest=True,
                             source_paths=[str(tmp_path / "origine")], dest_staging_path=str(tmp_path / "copia"))
    db.add(job)
    db.commit()
    numero = job.id
    avvisi = []

    async def avvisa(**dati):
        avvisi.append(dati)
    monkeypatch.setattr(file_sync_service, "_remote_spec", lambda ep, p: p.rstrip("/") + "/")
    monkeypatch.setattr(esecuzione, "SessionLocal", lambda: db)
    monkeypatch.setattr(esecuzione, "notify_file_replication_result", avvisa)
    monkeypatch.setattr(esecuzione, "decrypt_password", lambda p: "")

    def vai():
        asyncio.run(esecuzione.execute_file_replication_job(numero))
        log = db.query(JobLog).filter(JobLog.job_type == "file_replication").order_by(JobLog.id.desc()).first()
        assert db.get(FileReplicationJob, numero).last_run_status == log.status == avvisi[-1]["status"]
        return log
    return SimpleNamespace(vai=vai, origine=tmp_path / "origine", copia=tmp_path / "copia" / "origine")


@serve_rsync
def test_origine_vuota_non_svuota_la_copia(corsa):
    (corsa.copia / "importante.txt").write_text("x")
    log = corsa.vai()
    assert (corsa.copia / "importante.txt").exists()
    assert log.status == "warning" and "vuota sull'origine" in log.message and "vuota sull'origine" in log.output


@serve_rsync
def test_la_copia_speculare_cancella_fino_al_tetto(corsa, monkeypatch):
    monkeypatch.setattr(file_sync_service, "MAX_CANCELLAZIONI", 3)
    (corsa.origine / "resta").write_text("x")
    for i in range(5):
        (corsa.copia / f"via{i}").write_text("x")
    log = corsa.vai()
    assert len(os.listdir(corsa.copia)) == 3 and log.status == "warning" and "2 voci" in log.message
    log = corsa.vai()
    assert os.listdir(corsa.copia) == ["resta"] and log.status == "success"


@pytest.mark.parametrize("elenco,comando", [(b"", "copy"), (b"a.txt\n", "sync")])
def test_da_synology_origine_vuota_non_si_specchia(monkeypatch, elenco, comando):
    visti = []

    class Processo:
        returncode = 0

        def __init__(self, uscita):
            self.uscita, self.stdout = uscita, self

        async def communicate(self):
            return self.uscita, b""

        async def readline(self):
            return b""

        async def wait(self):
            return 0

    async def avvia(*cmd, **k):
        visti.append(cmd)
        return Processo(elenco if cmd[1] == "lsf" else b"")
    monkeypatch.setattr(rclone_sync.asyncio, "create_subprocess_exec", avvia)
    monkeypatch.setattr(rclone_sync, "_build_rclone_config", lambda s, d: ("/nonesiste", "a", "b"))
    avvisi = []
    asyncio.run(rclone_sync.rclone_sync_synology_to_qnap(None, None, "/Comune", "/share/DATI/Comune", delete_on_dest=True,
                                                         avvisi=avvisi))
    assert visti[-1][1] == comando and ("--delete-after" in visti[-1]) is (comando == "sync")
    assert bool(avvisi) is (comando == "copy")


# ------------------------------------------------------------------ 11. cartelle diverse, stessa destinazione

def _crea(client, headers, src, dst, nome, percorsi, base="/share/DATI", **altro):
    return client.post("/api/file-replication", headers=headers, json={
        "name": nome, "source_endpoint_id": src.id, "dest_endpoint_id": dst.id, "source_paths": percorsi,
        "dest_staging_path": base, **altro})


def test_due_cartelle_con_lo_stesso_nome_si_rifiutano(client, auth_headers, db):
    src, dst = _endpoint(db)
    r = _crea(client, auth_headers, src, dst, "j", ["/srv/a/docs", "/srv/b/docs"])
    assert r.status_code == 400 and "/srv/a/docs" in r.json()["detail"] and "/srv/b/docs" in r.json()["detail"]
    primo = _crea(client, auth_headers, src, dst, "primo", ["/srv/a/docs"])
    assert primo.status_code == 200
    r = _crea(client, auth_headers, src, dst, "secondo", ["/srv/b/docs"])
    assert r.status_code == 400 and "«primo»" in r.json()["detail"]
    # con un'altra sottocartella va bene, e la sottocartella resta quella scelta
    altro = _crea(client, auth_headers, src, dst, "altro", ["/srv/b/docs"], "/share/DATI/altro")
    assert altro.status_code == 200 and altro.json()["dest_staging_path"] == "/share/DATI/altro"
    r = client.put(f"/api/file-replication/{altro.json()['id']}", headers=auth_headers, json={"dest_staging_path": "/share/DATI"})
    assert r.status_code == 400 and "«primo»" in r.json()["detail"]
    r = client.put(f"/api/file-replication/{primo.json()['id']}", headers=auth_headers, json={"delete_on_dest": True})
    assert r.status_code == 200


def test_la_cancellazione_nasce_spenta(client, auth_headers, db):
    src, dst = _endpoint(db)
    assert _crea(client, auth_headers, src, dst, "j", ["/srv/a"]).json()["delete_on_dest"] is False


def test_da_synology_vale_la_condivisa(client, auth_headers, db):
    src, dst = _endpoint(db, FileEndpointType.SYNOLOGY)
    r = _crea(client, auth_headers, src, dst, "j", ["/Comune/a", "/Disegni/a"], "/share/DATI/Comune")
    assert r.status_code == 200 and r.json()["dest_staging_path"] == "/share/DATI"


def test_un_job_gia_sovrapposto_fallisce_e_lo_dice(db):
    src, dst = _endpoint(db)
    job = FileReplicationJob(name="j", source_paths=["/srv/a/docs", "/srv/b/docs"], dest_staging_path="/share/DATI")
    with pytest.raises(ValueError, match="finirebbero insieme"):
        build_sync_plan(job, src, dst, "/tmp/e", "/tmp/s")


def test_le_cartelle_di_passaggio_non_si_mescolano(db):
    src, dst = _endpoint(db)
    job = FileReplicationJob(name="j", source_paths=["/a/b", "/a_b"], dest_staging_path="/share/DATI")
    passaggi = [p["cmd"][-1] for p in build_sync_plan(job, src, dst, "/tmp/e", "/tmp/s")[::2]]
    assert len(set(passaggi)) == 2
