"""Backup PBS: VM che non c'è, cluster non letto, PC che non sono VM (28/12/2026)."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from database import BackupJob, JobLog, Node
from services import posizione_backup, vm_locator
from services.notification_service import notification_service
from services.pbs_service import (
    normalize_pbs_api_snapshot, normalize_pvesh_backup_entry, pbs_service, summarize_host_entries,
    summarize_inventory_entries,
)

FATTO = ("INFO: creating Proxmox Backup Server archive 'vm/450/2026-12-28T01:00:00Z'\n"
         "INFO: transferred 2.00 GiB in 60 seconds\nINFO: Finished Backup of VM 450 (00:01:00)\n")


def _r(stdout="", ok=True, stderr=""):
    return SimpleNamespace(success=ok, stdout=stdout, stderr=stderr, exit_code=0 if ok else 255)


@pytest.fixture
def scena(db, monkeypatch):
    import database
    from routers import backup_jobs as bj

    px1 = Node(name="PX-01", hostname="px1", node_type="pve", is_active=True)
    px2 = Node(name="PX-02", hostname="px2", node_type="pve", is_active=True)
    pbs = Node(name="PBS-T", hostname="pbs", node_type="pbs", is_active=True)
    db.add_all([px1, px2, pbs])
    db.commit()
    job = BackupJob(name="notte", source_node_id=px1.id, vm_id=450, vm_name="PROVA", pbs_node_id=pbs.id,
                    pbs_storage_id="PBS")
    db.add(job)
    db.commit()
    s = SimpleNamespace(db=db, job_id=job.id, px2=px2.id, dove="PX-01", vzdump=_r(FATTO), lanci=[], avvisi=[])

    async def esegui(hostname, command, **_):
        if "cluster/resources" in command:
            if s.dove is None:
                return _r(ok=False, stderr="timeout")
            righe = [{"type": "node", "node": n} for n in ("PX-01", "PX-02", "PX-09")]
            righe.append({"type": "qemu", "vmid": 100, "node": "PX-01"})
            if s.dove:
                righe.append({"type": "qemu", "vmid": 450, "node": s.dove})
            return _r(json.dumps(righe))
        s.lanci.append((hostname, command))
        return s.vzdump

    async def avvisa(**k):
        s.avvisi.append(k)
        return {}

    monkeypatch.setattr(bj.ssh_service, "execute", esegui)
    monkeypatch.setattr(notification_service, "send_job_notification", avvisa)
    monkeypatch.setattr(database, "SessionLocal", lambda: type(db)(bind=db.get_bind()))
    vm_locator.svuota_cache()

    def corri():
        asyncio.run(bj.execute_backup_task(s.job_id, ""))
        db.expire_all()
        return db.get(BackupJob, s.job_id), db.query(JobLog).one()
    s.corri = corri
    yield s
    vm_locator.svuota_cache()


def test_backup_riuscito(scena):
    job, log = scena.corri()
    assert (job.last_status, log.status, job.last_error) == ("success", "success", None)
    assert job.last_backup_id == "vm/450/2026-12-28T01:00:00Z"
    assert job.last_backup_size == 2 * 1024 ** 3
    assert scena.avvisi[0]["notify_mode"] == "failure"


def test_vm_assente_non_lancia_e_avvisa(scena):
    scena.dove = ""
    job, log = scena.corri()
    assert scena.lanci == []
    assert job.last_status == log.status == "failed"
    assert "non è più nel cluster" in job.last_error and "PROVA" in job.last_error
    assert scena.avvisi[0]["status"] == "failed" and scena.avvisi[0]["error"] == job.last_error


def test_vzdump_muto_non_e_riuscito(scena):
    scena.vzdump = _r("")
    job, _ = scena.corri()
    assert job.last_status == "failed" and "non ha fatto il backup" in job.last_error


def test_cluster_non_letto_non_dice_che_la_vm_manca(scena):
    scena.dove = None
    scena.vzdump = _r("", ok=False, stderr="connessione rifiutata")
    job, _ = scena.corri()
    assert len(scena.lanci) == 1
    assert "Non sono riuscito a leggere il cluster" in job.last_error
    assert "non è più nel cluster" not in job.last_error


def test_cluster_non_letto_ma_backup_fatto(scena):
    scena.dove = None
    assert scena.corri()[0].last_status == "success"


def test_vm_spostata_parte_dal_nodo_nuovo(scena):
    scena.dove = "PX-02"
    job, _ = scena.corri()
    assert scena.lanci[0][0] == "px2" and job.source_node_id == scena.px2


def test_nodo_non_censito_si_ferma(scena):
    scena.dove = "PX-09"
    job, _ = scena.corri()
    assert scena.lanci == [] and "non è censito" in job.last_error


def test_corsa_interrotta_chiude_il_registro(scena, monkeypatch):
    async def rotto(*a, **k):
        raise RuntimeError("guasto")
    monkeypatch.setattr(posizione_backup, "nodo_del_backup", rotto)
    job, log = scena.corri()
    assert (job.current_status, log.status, log.error) == ("failed", "failed", "guasto")
    assert log.completed_at and scena.avvisi


@pytest.mark.parametrize("dove,esito", [("PX-01", "a_posto"), ("PX-02", "spostata"), ("PX-09", "non_censito"),
                                        ("", "assente"), (None, "non_letto")])
def test_posizioni_in_pagina(scena, client, auth_headers, dove, esito):
    scena.dove = dove
    r = client.get("/api/backup-jobs/posizioni", headers=auth_headers)
    assert r.status_code == 200 and r.json()[0]["esito"] == esito


def test_un_pc_non_e_una_vm():
    # un PC può chiamarsi come il numero di una VM
    voci = [normalize_pbs_api_snapshot({"backup-type": t, "backup-id": i, "backup-time": 1766880000, "size": 5})
            for t, i in (("host", "PC-01"), ("host", "100"), ("vm", "100"))]
    voci.append(normalize_pvesh_backup_entry({"volid": "PBS:backup/host/PC-01/2026-12-27T00:00:00Z", "ctime": 5}))
    assert voci[0]["restore_path"].startswith("host/PC-01/") and voci[0]["vmid"] is None
    vm = summarize_inventory_entries(voci)
    assert [(v["vmid"], v["backup_count"]) for v in vm] == [(100, 1)]
    assert {h["host_id"]: h["backup_count"] for h in summarize_host_entries(voci)} == {"PC-01": 2, "100": 1}


def test_container_da_pvesh_resta_container():
    assert normalize_pvesh_backup_entry({"volid": "PBS:backup/ct/101/2026-12-27T00:00:00Z"})["vm_type"] == "lxc"


@pytest.mark.parametrize("backup_id", ["host/100/2026-12-27T00:00:00Z", "PBS:backup/host/PC-01/2026-12-27T00:00:00Z"])
def test_ripristino_di_un_pc_rifiutato(scena, client, auth_headers, backup_id):
    pbs = scena.db.query(Node).filter(Node.node_type == "pbs").one()
    r = client.post("/api/recovery-jobs/restore", headers=auth_headers, json={
        "pbs_node_id": pbs.id, "backup_id": backup_id, "dest_node_id": scena.px2, "dest_vmid": 900})
    assert r.status_code == 400 and "non di una VM" in r.json()["detail"]
    e = asyncio.run(pbs_service.run_restore(dest_node_hostname="px2", vm_id=900, pbs_hostname="pbs",
                                            datastore="d", backup_id=backup_id))
    assert not e["success"] and scena.lanci == []
