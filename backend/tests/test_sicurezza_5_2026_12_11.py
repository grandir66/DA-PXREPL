"""Terza revisione dell'11/12/2026 (sulla 3.49.0): rilievi 1-7, 10, 11."""

import asyncio
import io
import os
import tarfile
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from services import argomenti_sicuri as a


def _finto(visti):
    async def execute(**k):
        visti.append(k["command"])
        return SimpleNamespace(success=True, stdout="", stderr="", exit_code=0)
    return execute


def test_ha_non_lancia_comandi_aggiunti(monkeypatch):
    from services import ha_service as m

    visti = []
    monkeypatch.setattr(m.ssh_service, "execute", _finto(visti))
    svc = m.ha_service
    for chiamata in (
        lambda: svc.add_resource_to_ha("h", 100, group="g; id"),
        lambda: svc.add_resource_to_ha("h", 100, state="started; id"),
        lambda: svc.add_resource_to_ha("h", 100, vm_type="vm; id"),
        lambda: svc.set_resource_state("h", 100, state="$(id)"),
        lambda: svc.create_ha_group("h", "g", ["n1; id"]),
        lambda: svc.create_ha_group("h", "g`id`", ["n1"]),
        lambda: svc.delete_ha_group("h", "g; id"),
    ):
        with pytest.raises(HTTPException):
            asyncio.run(chiamata())
    assert visti == []
    asyncio.run(svc.create_ha_group("h", "gruppo-1", ["pve1:100", "pve2"]))
    assert visti[-1].startswith("ha-manager groupadd gruppo-1 --nodes pve1:100,pve2")


def test_pulizia_cluster_rifiuta_un_nome_con_comandi(monkeypatch):
    from services import cluster_service as m

    visti = []
    monkeypatch.setattr(m.ssh_service, "execute", _finto(visti))
    with pytest.raises(HTTPException):
        asyncio.run(m.cluster_service.clean_node_references("h", "x' ; rm -rf / #"))
    assert visti == []


@pytest.mark.parametrize("cattivo", [
    {"memory": "4096; id"}, {"network": {"net0": "virtio,bridge=vmbr0 $(id)"}},
    {"a b": 1}, {"x": ["ok", "`id`"]}, {"name": "a'b"},
])
def test_configurazione_hardware_con_comandi_rifiutata(cattivo):
    with pytest.raises(HTTPException):
        a.config_hardware(cattivo)


def test_configurazione_hardware_vera_passa():
    buona = {"memory": 4096, "cores": 2, "cpu": "host",
             "network": {"net0": "virtio=AA:BB:CC:DD:EE:FF,bridge=vmbr0,tag=10"},
             "storage": {"local-lvm": "zfs-pool"}}
    assert a.config_hardware(buona) == buona
    assert a.tipo_vm("lxc") == "lxc"
    with pytest.raises(HTTPException):
        a.tipo_vm("qemu-1-*; id #")
    with pytest.raises(HTTPException):
        a.suffisso_nome_vm("-copia'; id")


def test_link_fisico_che_esce_dall_archivio_rifiutato(tmp_path):
    from routers.config_backup import _safe_extractall

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        d = tarfile.TarInfo("sub/dir"); d.type = tarfile.DIRTYPE; tar.addfile(d)
        l = tarfile.TarInfo("sub/dir/collegato"); l.type = tarfile.LNKTYPE
        l.linkname = "../fuori"          # dalla radice dell'archivio esce
        tar.addfile(l)
    buf.seek(0)
    dest = tmp_path / "estratto"; dest.mkdir()
    with tarfile.open(fileobj=buf, mode="r:gz") as tar:
        with pytest.raises(HTTPException):
            _safe_extractall(tar, str(dest))


def test_lotto_chiede_anche_i_nodi_sorgente():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from database import Base, ReplicaLotto, SyncJob
    from routers.replica_lotti import _lotto

    engine = create_engine("sqlite://"); Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    lotto = ReplicaLotto(name="l", dest_node_id=2); db.add(lotto); db.commit()
    db.add(SyncJob(name="j", source_node_id=9, dest_node_id=2, source_dataset="a/b",
                   dest_dataset="c/d", lotto_id=lotto.id)); db.commit()
    with pytest.raises(HTTPException) as e:
        _lotto(db, SimpleNamespace(role="operator", allowed_nodes=[2]), lotto.id)
    assert e.value.status_code == 403
    assert _lotto(db, SimpleNamespace(role="operator", allowed_nodes=[2, 9]), lotto.id).id == lotto.id
