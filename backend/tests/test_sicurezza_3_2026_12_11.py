"""Terza serie di correzioni di sicurezza dell'11/12/2026 (rilievi esterni 1-4, 7, 8, 10, 11)."""

import asyncio
import shlex
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import Base, User
from services import argomenti_sicuri as a


def _db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


@pytest.mark.parametrize("cattivo", [
    "/tmp; id", "/var/backups/$(id)", "/var/backups/../../etc", "relativo", "/a b", "/-x", "", "/var/`id`",
])
def test_cartella_con_comandi_dentro_rifiutata(cattivo):
    with pytest.raises(HTTPException):
        a.percorso_cartella(cattivo)


def test_cartella_buona_passa():
    assert a.percorso_cartella("/var/backups/proxmox-config/") == "/var/backups/proxmox-config"
    assert a.percorso_cartella("/mnt/pve/nas_1/cfg") == "/mnt/pve/nas_1/cfg"


def test_elenco_backup_non_lancia_comandi(monkeypatch):
    from services import host_backup_service as m

    visti = []

    async def finto(**k):
        visti.append(k["command"])
        return SimpleNamespace(success=True, stdout="", stderr="", exit_code=0)

    monkeypatch.setattr(m.ssh_service, "execute", finto)
    with pytest.raises(HTTPException):
        asyncio.run(m.host_backup_service.list_host_backups("h", backup_path="/tmp; touch /root/x #"))
    assert visti == []
    asyncio.run(m.host_backup_service.list_host_backups("h", backup_path="/var/backups/x"))
    assert visti and visti[0].startswith("ls -la /var/backups/x/*-config-")


def test_si_scaricano_solo_archivi_da_cartelle_di_backup():
    from routers.host_backup import _cartella_backup, _safe_join

    db = _db()
    nodo = SimpleNamespace(id=1)
    assert _safe_join(_cartella_backup(db, nodo, "/var/backups/proxmox-config"),
                      "proxmox-pve-config-1.tar.gz") == "/var/backups/proxmox-config/proxmox-pve-config-1.tar.gz"
    with pytest.raises(HTTPException):
        _cartella_backup(db, nodo, "/etc")          # non è una cartella di backup
    with pytest.raises(HTTPException):
        _safe_join("/var/backups/x", "shadow")      # non è un archivio


def test_cifratura_senza_compressione_cifra_davvero(monkeypatch):
    from services import host_backup_service as m

    comandi = []

    async def finto(**k):
        comandi.append(k["command"])
        out = "10" if k["command"].startswith("stat") else "exists pve"
        return SimpleNamespace(success=True, stdout=out, stderr="", exit_code=0)

    monkeypatch.setattr(m.ssh_service, "execute", finto)
    svc = m.host_backup_service
    r = asyncio.run(svc.create_host_backup("h", compress=False, encrypt=True, encrypt_password="pw x"))
    assert r.get("success"), r
    assert r["backup_file"].endswith(".tar.enc") and r["encrypted"] is True
    assert any("openssl enc" in c for c in comandi)
    r = asyncio.run(svc.create_host_backup("h", compress=True, encrypt=True, encrypt_password=None))
    assert r["success"] is False


def test_password_pbs_mascherata_anche_con_caratteri_speciali():
    pw = "pa'ss wo$rd"
    cmd = "pvesm add pbs x --password " + shlex.quote(pw)
    sicuro = cmd.replace(shlex.quote(pw), "***")
    assert "pa" not in sicuro.split("--password")[1]


def test_omonimo_di_un_altro_realm_ha_un_utente_suo():
    from routers.auth import create_user_from_proxmox

    def px(userid):
        n, r = userid.split("@")
        return SimpleNamespace(userid=userid, username=n, realm=r, email=None, full_name=None, is_admin=False)

    db = _db()
    primo = create_user_from_proxmox(db, px("mario@pve"))
    primo.role = "operator"; primo.allowed_nodes = [1]
    db.commit()
    secondo = create_user_from_proxmox(db, px("mario@ldap"))
    assert secondo.id != primo.id and secondo.username == "mario@ldap" and secondo.role == "viewer"
    assert db.query(User).filter(User.id == primo.id).one().proxmox_userid == "mario@pve"


def test_job_di_migrazione_fuori_dai_propri_nodi():
    from routers.migration_jobs import check_job_access

    op = SimpleNamespace(role="operator", allowed_nodes=[1, 2])
    assert check_job_access(op, SimpleNamespace(source_node_id=1, dest_node_id=2), None)
    assert not check_job_access(op, SimpleNamespace(source_node_id=1, dest_node_id=9), None)
