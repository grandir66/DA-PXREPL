"""Esiti delle repliche dopo un riavvio, processi ancora vivi e archivio di vzdump (29/12/2026)."""
import asyncio
import re
import subprocess
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from database import JobLog, Node, SyncJob
from services import sync_job_reconciliation as ric
from services.pve_native_replicate_service import pve_native_replicate_service as nativa
from services.scheduler import scheduler_service
from services.ssh_service import SSHResult, ssh_service
from tests.conftest import TestingSessionLocal

ORA = datetime.utcnow()


# ------------------------------------------------------------------ 16. registri di job diversi

@pytest.fixture()
def corse(db):
    db.add_all([Node(id=n, name=f"pve-{n}", hostname=f"192.0.2.{n}") for n in (1, 2)])
    for i, metodo, tipo in ((1, "syncoid", "sync"), (2, "btrfs_send", "sync_btrfs"), (3, "pve_native", "sync_pve_native")):
        db.add(SyncJob(id=i, name=metodo, source_node_id=1, dest_node_id=2, source_dataset="p/a", dest_dataset="p/b",
                       sync_method=metodo, last_status="running"))
        db.add(JobLog(job_type=tipo, job_id=i, status="started", started_at=ORA - timedelta(minutes=30), message="sua"))
        # un job di un altro tipo, con lo stesso numero, finito dopo
        db.add(JobLog(job_type="backup", job_id=i, status="success", started_at=ORA - timedelta(minutes=5),
                      completed_at=ORA, message="altrui"))
    db.commit()
    yield db
    for i in (1, 2, 3):
        scheduler_service.mark_done(f"sync_{i}")


def test_l_esito_non_viene_dal_registro_di_un_altro_job(corse):
    for i in (2, 3):
        scheduler_service.mark_running(f"sync_{i}")
    chiudi = AsyncMock()
    with patch("database.SessionLocal", side_effect=TestingSessionLocal), \
            patch.object(ric.syncoid_service, "stato_replica", AsyncMock(return_value=False)), \
            patch.object(ric, "_finalize_sync_job", chiudi):
        asyncio.run(ric._reconcile_running_sync_jobs_once())
    corse.expire_all()
    sua = corse.query(JobLog).filter(JobLog.job_type == "sync").one().id
    assert [c.args[:2] for c in chiudi.await_args_list] == [(1, sua)], "la replica ZFS finita si chiude"
    for i in (2, 3):
        assert corse.get(SyncJob, i).last_status == "running" and scheduler_service.is_running(f"sync_{i}")


def test_la_registrazione_della_vm_usa_il_registro_della_replica(corse):
    job = corse.get(SyncJob, 1)
    job.last_status, job.register_vm, job.vm_id = "success", True, 100
    corse.commit()
    registra = AsyncMock()
    manca = SSHResult(success=False, stdout="", stderr="", exit_code=1)
    with patch("database.SessionLocal", side_effect=TestingSessionLocal), \
            patch.object(ric, "_vm_group_sync_complete", return_value=True), \
            patch.object(ssh_service, "execute", AsyncMock(return_value=manca)), \
            patch.object(ric, "_try_register_vm_after_sync", registra):
        asyncio.run(ric.reconcile_pending_vm_registrations())
    assert registra.await_args.args == (1, corse.query(JobLog).filter(JobLog.job_type == "sync").one().id)


def test_un_registro_di_altro_tipo_non_prende_l_esito_della_replica(corse):
    corse.get(SyncJob, 1).last_status = "failed"
    corse.add(JobLog(job_type="backup", job_id=1, status="started", completed_at=ORA, message="suo"))
    corse.commit()
    ric.reconcile_stale_job_logs(corse)
    assert corse.query(JobLog).filter(JobLog.message.like("suo%")).one().status == "success"


def test_la_pagina_del_job_mostra_solo_i_suoi_registri(client, auth_headers, corse):
    corse.add(JobLog(job_type="activate_dr", job_id=3, status="success", started_at=ORA, message="a mano"))
    corse.commit()
    r = client.get("/api/sync-jobs/3/logs", headers=auth_headers)
    assert r.status_code == 200 and [x["message"] for x in r.json()] == ["a mano", "sua"]
    r = client.get("/api/sync-jobs/3/progress", headers=auth_headers)
    assert r.status_code == 200 and r.json()["log"]["message"] == "sua"


# ------------------------------------------------------------------ 17. processi ancora vivi

VIVI = {
    "pve_native": ["/usr/bin/perl /usr/bin/vzdump 100 --mode snapshot", "qmrestore /d/vzdump-qemu-100-x.vma.zst 900",
                   "pct restore 900 /d/a.tar.zst", "scp -i /k /d/vzdump-qemu-100-x.vma root@192.0.2.2:/d/"],
    "btrfs_send": ["btrfs send -p /m/a /m/b", "btrfs receive /m/c"],
}


def _attiva(metodo, processi):
    """Fa quello che fa pgrep -af: trova anche la shell che lo ha lanciato."""
    async def esegui(command, **k):
        schema = re.search(r"pgrep -af '(.+?)'", command).group(1)
        righe = [f"{n} {p}" for n, p in enumerate([*processi, f"bash -c {command}"], 10)]
        r = subprocess.run(["grep", "-E", schema], input="\n".join(righe) + "\n", capture_output=True, text=True)
        return SSHResult(success=True, stdout=r.stdout, stderr="", exit_code=0)
    nodo = SimpleNamespace(hostname="h", ssh_port=22, ssh_user="u", ssh_key_path="k")
    with patch.object(ssh_service, "execute", side_effect=esegui):
        return asyncio.run(ric._is_direct_sync_process_active(SimpleNamespace(sync_method=metodo), nodo, nodo))


@pytest.mark.parametrize("metodo,processo", [(m, p) for m, pp in VIVI.items() for p in pp])
def test_un_processo_vivo_si_vede(metodo, processo):
    assert _attiva(metodo, [processo]) is True


@pytest.mark.parametrize("metodo", VIVI)
def test_senza_processi_non_trova_se_stesso(metodo):
    assert _attiva(metodo, ["/usr/sbin/sshd -D"]) is False


# ------------------------------------------------------------------ 15. archivio di vzdump

VECCHIO = "/d/vzdump-qemu-100-2026_01_01-01_00_00.vma.zst"


def _replica(compress, uscita):
    comandi = []

    async def esegui(command, **k):
        comandi.append(command)
        fuori = {"vzdump": uscita, "ls -t": VECCHIO}.get(next((x for x in ("vzdump", "ls -t") if command.startswith(x)), ""), "")
        return SSHResult(success=True, stdout=fuori, stderr="", exit_code=0)
    with patch.object(ssh_service, "execute", side_effect=esegui), \
            patch.object(nativa, "_preflight_source", AsyncMock()), patch.object(nativa, "_preflight_dest", AsyncMock()):
        esito = asyncio.run(nativa.run(
            source_host="192.0.2.1", source_port=22, source_user="root", source_key="/k", dest_host="192.0.2.2", dest_port=22,
            dest_user="root", dest_key="/k", vm_id=100, dest_vm_id=900, dump_dir="/d", compress=compress))
    return esito, comandi


@pytest.mark.parametrize("compress,coda", [("zstd", ".zst"), ("gzip", ".gz"), ("lzo", ".lzo"), ("none", "")])
def test_usa_l_archivio_appena_fatto(compress, coda):
    nuovo = f"/d/vzdump-qemu-100-2026_12_29-01_00_00.vma{coda}"
    esito, comandi = _replica(compress, f"INFO: creating vzdump archive '{nuovo}'\nINFO: Finished Backup of VM 100 (00:00:09)\n")
    assert esito["success"], esito["error"]
    assert esito["archive_source"] == nuovo and not any(VECCHIO in c for c in comandi)
    assert f"--compress {'0' if compress == 'none' else compress} " in comandi[0] and comandi[0].endswith("2>&1")


@pytest.mark.parametrize("uscita", ["", "INFO: creating vzdump archive '/d/vzdump-qemu-101-2026_12_29-01_00_00.vma.zst'\n"])
def test_senza_un_archivio_suo_si_ferma(uscita):
    esito, comandi = _replica("zstd", uscita)
    assert not esito["success"] and esito["phase"] == "find_archive"
    assert not any(c.startswith(("scp", "rm", "qmrestore", "qm ")) for c in comandi)
