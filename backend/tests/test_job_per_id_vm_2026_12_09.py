"""Il job di replica si lega all'id della VM, non all'host (Riccardo, 09/12/2026).

«i JOB di creazione delle repliche se siamo in un cluster dovrebbero basarsi
sull'id della vm e non sull'host in cui si trova, anche a costo di rigenerare
la replica da zero».
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace

import pytest

from services.vm_locator import confronta_dischi, ricolloca_dataset
from services import replica_completa as rc


def test_dataset_ritrovato_su_un_pool_con_altro_nome():
    nuovi = ["rpool/data/vm-103-disk-0", "rpool/data/vm-103-disk-1"]
    assert ricolloca_dataset("ZFS/vm-103-disk-1", nuovi) == "rpool/data/vm-103-disk-1"
    assert ricolloca_dataset("ZFS/vm-103-disk-7", nuovi) is None
    # due volumi con lo stesso nome su pool diversi: non si sceglie a caso
    assert ricolloca_dataset("ZFS/vm-103-disk-0", ["a/vm-103-disk-0", "b/vm-103-disk-0"]) is None


def test_confronto_dischi_dice_cosa_manca():
    senza_job, spariti = confronta_dischi(
        ["ZFS/vm-402-disk-1", "ZFS/vm-402-disk-9"],
        ["rpool/vm-402-disk-0", "rpool/vm-402-disk-1"],
    )
    assert senza_job == ["vm-402-disk-0"] and spariti == ["vm-402-disk-9"]


def test_nome_della_vecchia_e_riconoscimento():
    nome = rc.nome_vecchia("ZFS-LARGE/replica/vm-402-disk-1", datetime(2026, 12, 9, 18, 5, 7))
    assert nome == "ZFS-LARGE/replica/vm-402-disk-1-dapx-vecchio-20261209-180507"
    assert rc.e_vecchia(nome) and not rc.e_vecchia("ZFS-LARGE/replica/vm-402-disk-1")


def test_spazio_con_margine():
    assert rc.spazio_basta(libero=106, serve=100)
    assert not rc.spazio_basta(libero=100, serve=100)
    assert not rc.spazio_basta(libero=None, serve=100)      # non so non è «basta»


class FintoSSH:
    """Risponde per sottostringa del comando; registra cosa gli è stato chiesto."""
    def __init__(self, risposte):
        self.risposte, self.comandi = risposte, []

    async def execute(self, hostname, command, **k):
        self.comandi.append(command)
        for chiave, (ok, out, rc_) in self.risposte:
            if chiave in command:
                return SimpleNamespace(success=ok, stdout=out, stderr="", exit_code=rc_)
        return SimpleNamespace(success=True, stdout="", stderr="", exit_code=0)


NODO = SimpleNamespace(hostname="h", name="pve-dr", ssh_port=22, ssh_user="root", ssh_key_path="/k")


def test_mette_da_parte_la_vecchia_se_c_e_spazio():
    asyncio.run(_mette_da_parte_la_vecchia_se_c_e_spazio())


async def _mette_da_parte_la_vecchia_se_c_e_spazio():
    ssh = FintoSSH([("-o used", (True, "1000\n", 0)), ("-o avail", (True, "5000\n", 0)), ("-o name", (True, "p/r/d\n", 0))])
    esito = await rc.metti_da_parte(ssh, NODO, NODO, "s/d", "p/r/d")
    assert esito["esito"] == "da_parte" and rc.e_vecchia(esito["vecchia"])
    assert any(c.startswith("zfs rename p/r/d p/r/d-dapx-vecchio-") for c in ssh.comandi)


def test_senza_spazio_si_rifa_sul_posto_e_non_rinomina():
    asyncio.run(_senza_spazio_si_rifa_sul_posto_e_non_rinomina())


async def _senza_spazio_si_rifa_sul_posto_e_non_rinomina():
    ssh = FintoSSH([("-o used", (True, "9000\n", 0)), ("-o avail", (True, "5000\n", 0)), ("-o name", (True, "p/r/d\n", 0))])
    esito = await rc.metti_da_parte(ssh, NODO, NODO, "s/d", "p/r/d")
    assert esito["esito"] == "sul_posto" and not any("rename" in c for c in ssh.comandi)


def test_destinazione_assente_e_nodo_muto_sono_due_cose():
    asyncio.run(_destinazione_assente_e_nodo_muto_sono_due_cose())


async def _destinazione_assente_e_nodo_muto_sono_due_cose():
    assente = await rc.metti_da_parte(FintoSSH([("-o name", (False, "", 1))]), NODO, NODO, "s/d", "p/r/d")
    muto = await rc.metti_da_parte(FintoSSH([("-o name", (False, "", 255))]), NODO, NODO, "s/d", "p/r/d")
    assert assente["esito"] == "assente" and muto["esito"] == "non_so"


def test_chiusura_riuscita_toglie_solo_la_vecchia():
    asyncio.run(_chiusura_riuscita_toglie_solo_la_vecchia())


async def _chiusura_riuscita_toglie_solo_la_vecchia():
    ssh = FintoSSH([])
    ok, _ = await rc.chiudi(ssh, NODO, "p/r/d", "p/r/d-dapx-vecchio-20261209-180507", riuscita=True)
    assert ok and ssh.comandi == ["zfs destroy -r p/r/d-dapx-vecchio-20261209-180507"]
    with pytest.raises(ValueError):
        await rc.chiudi(ssh, NODO, "p/r/d", "p/r/altro", riuscita=True)


def test_chiusura_fallita_rimette_la_vecchia_al_suo_posto():
    asyncio.run(_chiusura_fallita_rimette_la_vecchia_al_suo_posto())


async def _chiusura_fallita_rimette_la_vecchia_al_suo_posto():
    ssh = FintoSSH([("-o name", (True, "x\n", 0))])
    ok, _ = await rc.chiudi(ssh, NODO, "p/r/d", "p/r/d-dapx-vecchio-20261209-180507", riuscita=False)
    assert ok and ssh.comandi[-2:] == ["zfs destroy -r p/r/d", "zfs rename p/r/d-dapx-vecchio-20261209-180507 p/r/d"]


def test_chiusura_fallita_senza_la_vecchia_non_tocca_niente():
    asyncio.run(_chiusura_fallita_senza_la_vecchia_non_tocca_niente())


async def _chiusura_fallita_senza_la_vecchia_non_tocca_niente():
    ssh = FintoSSH([("-dapx-vecchio-", (False, "", 1))])
    ok, _ = await rc.chiudi(ssh, NODO, "p/r/d", "p/r/d-dapx-vecchio-20261209-180507", riuscita=False)
    assert not ok and not any("destroy" in c or "rename" in c for c in ssh.comandi)


# ---- Dentro la corsa vera (stesso impianto di test_job_segue_la_vm)

from unittest.mock import AsyncMock, patch

from database import JobLog, SyncJob
from tests.test_job_segue_la_vm import (  # noqa: F401  (scenario è una fixture)
    _corsa, _posizione, _syncoid_ok, _syncoid_senza_snapshot, scenario,
)


def test_lo_spostamento_si_ricorda_e_ricolloca_i_dischi(db, scenario):
    from services.vm_locator import persisti_spostamento
    n1, n2, n4, jobs = scenario
    n = persisti_spostamento(
        db, jobs[0], n2, nodo_di_prima="px-01",
        dataset_vm=["tank/vm-101-scsi0", "tank/vm-101-scsi1"],
    )
    assert n == 2
    for j in jobs:
        assert j.source_node_id == n2.id and j.nodo_precedente == "px-01"
        assert j.da_riallineare is True and j.spostata_il is not None
    assert [j.source_dataset for j in jobs] == ["tank/vm-101-scsi0", "tank/vm-101-scsi1"]


def _segna_spostata(db, job):
    job.da_riallineare = True
    job.richiede_replica_completa = True
    db.commit()


def test_dopo_lo_spostamento_la_completa_parte_da_sola(db, scenario):
    asyncio.run(_completa_da_sola(db, scenario))


async def _completa_da_sola(db, scenario):
    n1, n2, n4, jobs = scenario
    from services.sync_job_execution import execute_sync_job_task
    jid, n1_id = jobs[0].id, n1.id
    _segna_spostata(db, jobs[0])
    run = _syncoid_ok()
    with _corsa(db, _posizione(db, "uguale", n1_id, "px-01", ""), run):
        await execute_sync_job_task(jid)          # nessuno ha chiesto la completa
    # l'ssh finto non dà numeri: «non so quanto spazio c'è» → rifatta sul posto
    assert run.await_args.kwargs["force_delete"] is True
    j = db.get(SyncJob, jid)
    assert j.da_riallineare is False and j.richiede_replica_completa is False
    log = db.query(JobLog).filter(JobLog.job_id == jid).one()
    assert "parte da sola la replica completa" in log.output and "rifatta sul posto" in log.output


def test_con_l_interruttore_spento_non_parte(db, scenario, monkeypatch):
    monkeypatch.setenv("DAPX_COMPLETA_AUTOMATICA", "0")
    asyncio.run(_interruttore_spento(db, scenario))


async def _interruttore_spento(db, scenario):
    n1, n2, n4, jobs = scenario
    from services.sync_job_execution import execute_sync_job_task
    jid, n1_id = jobs[0].id, n1.id
    _segna_spostata(db, jobs[0])
    run = _syncoid_ok()
    with _corsa(db, _posizione(db, "uguale", n1_id, "px-01", ""), run):
        await execute_sync_job_task(jid)
    assert run.await_args.kwargs["force_delete"] is False


def test_la_vecchia_va_da_parte_e_si_toglie_a_copia_riuscita(db, scenario):
    asyncio.run(_da_parte(db, scenario, riuscita=True))


def test_se_la_copia_fallisce_la_vecchia_torna(db, scenario):
    asyncio.run(_da_parte(db, scenario, riuscita=False))


async def _da_parte(db, scenario, riuscita):
    n1, n2, n4, jobs = scenario
    from services.sync_job_execution import execute_sync_job_task
    jid, n1_id = jobs[0].id, n1.id
    vecchia = "ZFS/replica/vm-101-scsi0-dapx-vecchio-20261209-180507"
    run = _syncoid_ok() if riuscita else _syncoid_senza_snapshot()
    prima = AsyncMock(return_value={"esito": "da_parte", "vecchia": vecchia, "motivo": "messa da parte"})
    chiudi = AsyncMock(return_value=(True, "fatto"))
    with _corsa(db, _posizione(db, "uguale", n1_id, "px-01", ""), run), \
            patch("services.replica_completa.metti_da_parte", prima), \
            patch("services.replica_completa.chiudi", chiudi):
        await execute_sync_job_task(jid, replica_completa=True)
    assert run.await_args.kwargs["force_delete"] is False      # la destinazione non c'è più: niente da forzare
    assert chiudi.await_args.args[3] == vecchia and chiudi.await_args.kwargs["riuscita"] is riuscita
    assert db.get(SyncJob, jid).dest_vecchia is None


def test_se_il_nodo_non_risponde_la_completa_non_parte(db, scenario):
    asyncio.run(_non_so(db, scenario))


async def _non_so(db, scenario):
    n1, n2, n4, jobs = scenario
    from services.sync_job_execution import execute_sync_job_task
    jid, n1_id = jobs[0].id, n1.id
    run = _syncoid_ok()
    prima = AsyncMock(return_value={"esito": "non_so", "vecchia": None, "motivo": "px-04 non risponde"})
    with _corsa(db, _posizione(db, "uguale", n1_id, "px-01", ""), run), \
            patch("services.replica_completa.metti_da_parte", prima):
        await execute_sync_job_task(jid, replica_completa=True)
    assert run.await_count == 0
    assert db.get(SyncJob, jid).last_status == "failed"
    assert "px-04 non risponde" in db.query(JobLog).filter(JobLog.job_id == jid).one().error


def test_la_vecchia_rimasta_da_una_corsa_interrotta_si_chiude_alla_successiva(db, scenario):
    asyncio.run(_rimasta(db, scenario))


async def _rimasta(db, scenario):
    n1, n2, n4, jobs = scenario
    from services.sync_job_execution import execute_sync_job_task
    jid, n1_id = jobs[0].id, n1.id
    vecchia = "ZFS/replica/vm-101-scsi0-dapx-vecchio-20261209-180507"
    jobs[0].dest_vecchia = vecchia
    jobs[0].last_status = "success"
    db.commit()
    chiudi = AsyncMock(return_value=(True, "replica vecchia tolta"))
    # Dal 26/12/2026 non basta lo stato scritto: la copia nuova si legge sui nodi.
    arrivata = AsyncMock(return_value=SimpleNamespace(riuscita=True, motivo=""))
    with _corsa(db, _posizione(db, "uguale", n1_id, "px-01", ""), _syncoid_ok()), \
            patch("services.syncoid_service.syncoid_service.stato_replica", AsyncMock(return_value=False)), \
            patch("services.prova_replica.prova_replica", arrivata), \
            patch("services.replica_completa.chiudi", chiudi):
        await execute_sync_job_task(jid)
    assert chiudi.await_args.kwargs["riuscita"] is True
    assert db.get(SyncJob, jid).dest_vecchia is None


# ---- Dove sta la VM, visto dall'elenco e dal controllo delle sei ore

from services.posizione_vm import frase, valuta


def test_posizione_i_cinque_esiti():
    censiti = {"px-01", "px-02", "px-04"}
    vm = {101: "px-01", 102: "px-02", 103: "px-05", 104: "px-04"}
    assert valuta(101, "px-01", "px-04", vm, censiti)["esito"] == "a_posto"
    assert valuta(102, "px-01", "px-04", vm, censiti) == {"esito": "spostata", "nodo": "px-02"}
    assert valuta(103, "px-01", "px-04", vm, censiti)["esito"] == "non_censito"
    assert valuta(104, "px-01", "px-04", vm, censiti)["esito"] == "sulla_destinazione"
    assert valuta(999, "px-01", "px-04", vm, censiti)["esito"] == "non_so"      # non elencata
    assert valuta(101, "px-01", "px-04", None, censiti)["esito"] == "non_so"    # cluster muto


def test_la_frase_porta_nome_e_id():
    assert "VM 103 centralino" in frase(103, "centralino", "non_censito", "px-05", "px-01")
