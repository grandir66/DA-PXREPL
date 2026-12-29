"""Il recovery PBS ripristina il backup appena fatto, mai «l'ultimo» trovato (29/12/2026)."""
import asyncio
from unittest.mock import AsyncMock

import pytest

from database import RecoveryJob
from services.pbs_service import pbs_service
from tests.test_operazioni_distruttive_2026_12_26 import ASSENTE, due_nodi, ko, nodo_finto, ok  # noqa: F401
from tests.test_ripristino_datastore_2026_12_28 import LOCALE

FATTO = ("INFO: creating Proxmox Backup Server archive 'vm/100/2026-12-29T01:00:00Z'\n"
         "INFO: Finished Backup of VM 100 (00:01:00)\nINFO: Backup job finished successfully\n")
SENZA_NOME = "INFO: Finished Backup of VM 100 (00:01:00)\nINFO: Backup job finished successfully\n"
VECCHIO = "pbs-1:backup/vm/100/2026-01-01T01:00:00Z pbs-vm backup 100 100\n"


def _corsa(db, nodi, nodo_finto, monkeypatch, vzdump):  # noqa: F811
    import database
    from services import recovery_job_execution as modulo

    pve, pbs = nodi
    n = nodo_finto((r"^pvesm list", ok(VECCHIO)), (r"^pvesm status", ok()), (r"storage\.cfg", ok(LOCALE)),
                   (r"^vzdump", vzdump), (r"(qm|pct) status", ASSENTE))
    job = RecoveryJob(name="dr", source_node_id=pve.id, pbs_node_id=pbs.id, dest_node_id=pve.id, vm_id=100,
                      dest_vm_id=900, vm_type="qemu", notify_on_each_run=False)
    db.add(job)
    db.commit()
    jid = job.id
    monkeypatch.setattr(database, "SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)
    monkeypatch.setattr(modulo, "ensure_pbs_storage_registered", AsyncMock(return_value="pbs-1"))
    monkeypatch.setattr(pbs_service, "_ensure_pbs_storage", AsyncMock(return_value=(True, "pbs-1")))
    asyncio.run(modulo.execute_recovery_job_task(jid))
    return n, db.query(RecoveryJob).filter(RecoveryJob.id == jid).one()


def test_ripristina_il_backup_appena_fatto(db, due_nodi, nodo_finto, monkeypatch):  # noqa: F811
    n, job = _corsa(db, due_nodi, nodo_finto, monkeypatch, ok(FATTO))
    assert job.last_status == "success", job.last_error
    assert job.last_backup_id == "vm/100/2026-12-29T01:00:00Z"
    assert "pbs-1:backup/vm/100/2026-12-29T01:00:00Z 900" in n.con("qmrestore ")[0]
    assert n.con("vzdump")[0].endswith("2>&1"), "il registro di vzdump sta su stderr"


@pytest.mark.parametrize("vzdump,testo", [
    (ok(""), "non ha fatto il backup della VM 100"),
    (ok("INFO: Backup job finished successfully\n"), "non ha fatto il backup della VM 100"),
    (ok(SENZA_NOME), "non si legge quale backup"),
    (ko("ERROR: Backup of VM 100 failed - timeout"), "timeout"),
])
def test_senza_un_backup_suo_non_ripristina_niente(db, due_nodi, nodo_finto, monkeypatch, vzdump, testo):  # noqa: F811
    n, job = _corsa(db, due_nodi, nodo_finto, monkeypatch, vzdump)
    assert job.last_status == "failed" and testo in job.last_error
    assert n.con("qmrestore ") == []
