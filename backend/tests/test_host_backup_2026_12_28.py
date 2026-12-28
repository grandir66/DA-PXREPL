"""Backup host: archivio incompleto, conferma della conservazione, modifica dei job (28/12/2026)."""

from __future__ import annotations

import asyncio
import re
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

import update_db_schema
from database import Base, HostBackupJob, JobLog, Node
from routers import host_backup as r
from services import host_backup_esecuzione as es
from services import host_backup_service as hb
from services.ssh_service import SSHResult

SVC = hb.host_backup_service
CARTELLA = "/var/backups/proxmox-config"
ADMIN = SimpleNamespace(id=1, role="admin", allowed_nodes=None, username="prova")


# ---- il comando vero, eseguito con bash, tar e openssl

def _esegui(tmp_path, sorgenti, *, compress=True, password=None):
    fine = tmp_path / "PX-pve-config-20261228_010000.tar"
    cmd = SVC._comando_archivio(" ".join(str(s) for s in sorgenti), str(fine), compress, password)
    p = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    return p, fine


@pytest.mark.parametrize("compress", [True, False])
@pytest.mark.parametrize("password", [None, "pa'ss wo$rd"])
def test_un_errore_di_tar_fa_fallire_e_non_lascia_archivi(tmp_path, compress, password):
    (tmp_path / "buono").write_text("x")
    # GNU tar esce con 2, quello di macOS con 1: si finge il codice di GNU.
    finto = tmp_path / "bin"
    finto.mkdir()
    (finto / "tar").write_text("#!/bin/bash\n[ \"$2\" = - ] && echo meta || echo meta > \"$2\"\necho 'tar: rotto' >&2\nexit 2\n")
    (finto / "tar").chmod(0o755)
    with patch.dict("os.environ", {"PATH": f"{finto}:/usr/bin:/bin"}):
        p, fine = _esegui(tmp_path, [tmp_path / "buono"], compress=compress, password=password)
    assert p.returncode == 2 and "tar 2" in p.stderr and "rotto" in p.stderr
    assert not fine.exists() and not list(tmp_path.glob("*.parziale"))


def test_l_archivio_cifrato_buono_si_riapre_come_dice_la_pagina(tmp_path):
    (tmp_path / "buono").write_text("contenuto")
    p, fine = _esegui(tmp_path, [tmp_path / "buono"], password="pa'ss wo$rd")
    assert p.returncode == 0, p.stderr
    chiaro = tmp_path / "chiaro.tar.gz"
    subprocess.run(["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-in", str(fine), "-out", str(chiaro),
                    "-pass", "pass:pa'ss wo$rd"], check=True)
    assert "buono" in subprocess.run(["tar", "tzf", str(chiaro)], capture_output=True, text=True, check=True).stdout


def test_openssl_che_fallisce_fa_fallire(tmp_path):
    (tmp_path / "buono").write_text("x")
    finto = tmp_path / "bin"
    finto.mkdir()
    (finto / "openssl").write_text("#!/bin/bash\ncat > /dev/null\nexit 1\n")
    (finto / "openssl").chmod(0o755)
    with patch.dict("os.environ", {"PATH": f"{finto}:/usr/bin:/bin"}):
        p, fine = _esegui(tmp_path, [tmp_path / "buono"], password="x")
    assert p.returncode == 2 and not fine.exists()


# ---- un nodo finto

class Nodo:
    def __init__(self, archivi=0, uscita=0, fs="ext4", muto=False):
        self.file = [f"{CARTELLA}/PX-01-pve-config-202611{g:02d}_010000.tar.gz" for g in range(1, archivi + 1)]
        self.uscita, self.fs, self.muto = uscita, fs, muto

    async def __call__(self, hostname, command, **_k):
        if self.muto and command.startswith("ls "):
            return SSHResult(False, "", "timeout", -1)
        if command.startswith("bash -c"):
            if self.uscita in (0, 1):
                self.file.append(re.search(r"mv -f \S+ (\S+?\.tar\.gz) ", command.replace("'\"'\"'", "")).group(1))
            return SSHResult(self.uscita == 0, "", "tar: x", self.uscita)
        if command.startswith("ls "):
            return SSHResult(True, "\n".join(f"100 Dec 28 01:00 {f}" for f in self.file if f.startswith(command.split()[2].split("/*")[0])), "", 0)
        if command.startswith("rm -f "):
            self.file.remove(command.removeprefix("rm -f "))
            return SSHResult(True, "", "", 0)
        if command.startswith("findmnt"):
            return SSHResult(bool(self.fs), self.fs + "\n", "", 0 if self.fs else 1)
        if command.startswith("stat"):
            return SSHResult(True, "100\n", "", 0)
        return SSHResult(True, "exists pve", "", 0)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine)()
    s.add(Node(id=1, name="PX-01", hostname="px1", node_type="pve"))
    s.commit()
    yield s
    s.close()


def _job(db, **k):
    dati = dict(name="Config", node_id=1, dest_path=CARTELLA, keep_last=7, conservazione_confermata=None,
                last_backup_time=hb.datetime(2026, 12, 27))
    job = HostBackupJob(**{**dati, **k})
    db.add(job)
    db.commit()
    return job


def _corri(db, job, nodo):
    with patch.object(hb.ssh_service, "execute", nodo), \
         patch.object(es, "notify_host_backup_result", AsyncMock()) as avviso:
        esito = asyncio.run(es.esegui_job(db, job, db.get(Node, 1)))
    assert avviso.await_count == 1
    return esito, db.query(JobLog).order_by(JobLog.id.desc()).first(), avviso


def test_un_job_di_prima_non_cancella_finche_non_si_conferma(db):
    nodo, job = Nodo(archivi=20), _job(db)
    _, log, avviso = _corri(db, job, nodo)
    assert len(nodo.file) == 21 and "14 archivi vecchi non toccati" in log.message
    assert "solo su PX-01" in log.message and "solo su PX-01" in avviso.call_args.kwargs["note"]
    assert job.last_solo_sul_nodo is True

    with patch.object(hb.ssh_service, "execute", nodo):
        a = asyncio.run(r.anteprima_conservazione(job.id, db, ADMIN))
        assert len(a["da_togliere"]) == 14 and a["tenuti"] == 7 and not a["confermata"]
        with pytest.raises(HTTPException) as e:     # ha letto un numero più basso di quello vero
            asyncio.run(r.conferma_conservazione(job.id, r.ConfermaConservazione(keep_last=7, da_togliere=3), db, ADMIN))
        assert e.value.status_code == 409 and not job.conservazione_confermata
        asyncio.run(r.conferma_conservazione(job.id, r.ConfermaConservazione(keep_last=7, da_togliere=14), db, ADMIN))
    assert len(nodo.file) == 21                    # la conferma da sola non toglie niente
    _corri(db, job, nodo)
    assert len(nodo.file) == 7


def test_un_backup_fallito_non_tocca_i_vecchi(db):
    nodo, job = Nodo(archivi=20, uscita=2), _job(db, conservazione_confermata=True)
    esito, log, _ = _corri(db, job, nodo)
    assert esito["success"] is False and log.status == "failed" and len(nodo.file) == 20
    assert job.last_status == "failed" and job.error_count == 1


def test_il_job_nuovo_conserva_ma_chiede_se_trova_archivi_di_prima(db):
    nodo, job = Nodo(archivi=7), _job(db, conservazione_confermata=True, last_backup_time=None)
    _corri(db, job, nodo)
    assert len(nodo.file) == 7 and job.conservazione_confermata is True
    nodo, job = Nodo(archivi=50), _job(db, conservazione_confermata=True, last_backup_time=None, name="Bis")
    _corri(db, job, nodo)
    assert len(nodo.file) == 51 and job.conservazione_confermata is False


def test_un_job_in_attesa_ferma_anche_l_altro_sulla_stessa_cartella(db):
    _job(db, name="Vecchio", dest_path=CARTELLA + "/")
    nodo, job = Nodo(archivi=20), _job(db, conservazione_confermata=True)
    _, log, _ = _corri(db, job, nodo)
    assert len(nodo.file) == 21 and "«Vecchio»" in log.message


def test_nodo_muto_non_vuol_dire_zero_archivi(db):
    job = _job(db)
    with patch.object(hb.ssh_service, "execute", Nodo(archivi=20, muto=True)):
        for chiamata in (r.anteprima_conservazione(job.id, db, ADMIN), r.list_node_backups(1, None, db, ADMIN)):
            with pytest.raises(HTTPException) as e:
                asyncio.run(chiamata)
            assert e.value.status_code == 502


@pytest.mark.parametrize("fs,atteso", [("ext4", True), ("zfs", True), ("nfs4", False), ("cifs", False), ("", None)])
def test_dove_sta_la_copia(fs, atteso):
    with patch.object(hb.ssh_service, "execute", Nodo(fs=fs)):
        assert asyncio.run(SVC.solo_sul_nodo("h", CARTELLA)) is atteso


def test_elenco_con_data_e_cartelle_dei_job(db):
    _job(db, dest_path="/mnt/nas/config")
    nodo = Nodo(archivi=1)
    nodo.file.append("/mnt/nas/config/PX-01-pve-config-20261201_010000.tar.gz")
    with patch.object(hb.ssh_service, "execute", nodo):
        e = asyncio.run(r.list_node_backups(1, None, db, ADMIN))
    assert [b["cartella"] for b in e["backups"]] == ["/mnt/nas/config", CARTELLA]
    assert re.match(r"2026-12-01T01:00:00[+-]\d\d:\d\d$", e["backups"][0]["created_at"])


def test_modifica(db):
    job = _job(db, conservazione_confermata=True, schedule="0 1 * * *", encrypt=True, encrypt_password="vecchia")

    def salva(**k):
        return asyncio.run(r.update_host_backup_job(job.id, r.HostBackupJobUpdate(**k), db, ADMIN))

    assert salva(schedule=None, encrypt_password="", keep_last=10)["conservazione_confermata"] is True
    assert job.schedule is None and job.encrypt_password == "vecchia" and job.keep_last == 10
    assert salva(name="Nuovo")["conservazione_confermata"] is True
    assert salva(keep_last=3)["conservazione_confermata"] is False       # ne toglierebbe di più
    job.conservazione_confermata = True
    assert salva(dest_path="/mnt/nas/x")["conservazione_confermata"] is False
    job.encrypt, job.encrypt_password = False, None
    with pytest.raises(HTTPException):
        salva(encrypt=True)


def test_la_migrazione_lascia_i_job_di_prima_da_confermare(tmp_path, monkeypatch):
    percorso = tmp_path / "t.db"
    engine = create_engine(f"sqlite:///{percorso}")
    Base.metadata.create_all(engine)
    with engine.begin() as c:
        for colonna in ("conservazione_confermata", "last_solo_sul_nodo"):
            c.execute(text(f"ALTER TABLE host_backup_jobs DROP COLUMN {colonna}"))
        c.execute(text("INSERT INTO host_backup_jobs (id, name, node_id, keep_last) VALUES (1, 'a', 1, 7)"))
    monkeypatch.setattr(update_db_schema, "DATABASE_PATH", str(percorso))
    update_db_schema.update_schema()
    with engine.connect() as c:
        assert c.execute(text("SELECT conservazione_confermata, keep_last FROM host_backup_jobs")).one() == (None, 7)
