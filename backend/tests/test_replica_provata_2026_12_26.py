"""Una replica è riuscita se lo snapshot è arrivato, non se il dataset esiste.

Revisione di fine anno (26/12/2026). I comandi girano davvero in bash con uno
`zfs` finto che risponde come quello vero, letto sui nodi di Domarc.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from database import JobLog, Node, SyncJob
from services import prova_replica as pr
from services.pbs_service import pbs_service
from services.scheduler import scheduler_service
from services.ssh_service import SSHResult, ssh_service
from services.syncoid_service import syncoid_service
from tests.conftest import TestingSessionLocal

ZFS = '''#!%s
import json, os, sys
stato = json.load(open(os.environ["STATO"]))
a = sys.argv[1:]
ds = a[-1]
if stato.get("rotto"):
    sys.exit("cannot open: I/O error")
if ds not in stato["dataset"]:
    sys.exit(f"cannot open '{ds}': dataset does not exist")
suoi = [d for d in stato["dataset"] if d == ds or ("-r" in a and d.startswith(ds + "/"))]
if a[0] == "get":
    for d in suoi:
        print(d, stato["dataset"][d].get("token", "-"), sep="\\t")
elif "snapshot" in a:
    for d in suoi:
        for nome, guid, quando in stato["dataset"][d]["snap"]:
            print(f"{d}@{nome}", guid, quando, sep="\\t")
else:
    print(ds)
''' % sys.executable


@pytest.fixture
def nodi(tmp_path):
    """Due nodi finti: `stato[nome]` è quello che il loro zfs risponde, `muti` chi non risponde, `processi` il loro ps."""
    b = tmp_path / "bin"
    b.mkdir()
    for nome, testo in (("zfs", ZFS), ("ps", '#!/bin/sh\ncat "$PROCESSI" 2>/dev/null; exit 0\n')):
        (b / nome).write_text(testo)
        (b / nome).chmod(0o755)
    finti = SimpleNamespace(stato={"src": {"dataset": {}}, "dst": {"dataset": {}}}, muti=set(), processi={}, comandi=[])

    async def esegui(hostname, command, **k):
        finti.comandi.append((hostname, command))
        if hostname in finti.muti:
            return SSHResult(success=False, stdout="", stderr="timed out", exit_code=-1)
        if command.startswith(("zfs destroy", "zfs rename")):
            return SSHResult(success=True, stdout="", stderr="", exit_code=0)
        (tmp_path / f"{hostname}.json").write_text(json.dumps(finti.stato[hostname]))
        (tmp_path / f"{hostname}.ps").write_text(finti.processi.get(hostname, ""))
        e = subprocess.run(["bash", "-c", command], capture_output=True, text=True, env={
            "PATH": f"{b}:{os.environ['PATH']}", "STATO": str(tmp_path / f"{hostname}.json"),
            "PROCESSI": str(tmp_path / f"{hostname}.ps")})
        return SSHResult(success=e.returncode == 0, stdout=e.stdout, stderr=e.stderr, exit_code=e.returncode)

    with patch.object(ssh_service, "execute", side_effect=esegui):
        yield finti


SRC = SimpleNamespace(name="px-01", hostname="src", ssh_port=22, ssh_user="root", ssh_key_path="/k")
DST = SimpleNamespace(name="px-04", hostname="dst", ssh_port=22, ssh_user="root", ssh_key_path="/k")
ORA = int(time.time())
IERI = ("syncoid_px-01_ieri", "11", ORA - 86400)
OGGI = ("syncoid_px-01_oggi", "22", ORA - 60)
PARTITA = datetime.utcfromtimestamp(ORA - 120)


def _prova(**k):
    return asyncio.run(pr.prova_replica(SRC, DST, "s/d", "r/d", avviata=PARTITA, **k))


def _metti(nodi, qua, la, **meta):
    nodi.stato["src"]["dataset"] = {"s/d": {"snap": qua}}
    nodi.stato["dst"]["dataset"] = {"r/d": {"snap": la, **meta}}


def test_arrivato_lo_snapshot_di_questa_corsa(nodi):
    _metti(nodi, [OGGI], [OGGI])
    assert _prova().riuscita is True


def test_syncoid_morto_a_meta_non_e_riuscita(nodi):
    """Il dataset c'è dalla corsa di ieri: era questo a farla passare per buona."""
    _metti(nodi, [IERI, OGGI], [IERI])
    p = _prova()
    assert p.riuscita is False and "oggi" in p.motivo


def test_syncoid_morto_prima_dello_snapshot_non_e_riuscita(nodi):
    _metti(nodi, [IERI], [IERI])
    assert _prova().riuscita is False


def test_ricezione_rimasta_a_meta(nodi):
    _metti(nodi, [IERI, OGGI], [IERI], token="1-abc")
    p = _prova()
    assert p.riuscita is False and "a metà" in p.motivo


def test_destinazione_che_non_c_e_e_nodo_muto_sono_due_cose(nodi):
    _metti(nodi, [OGGI], [])
    nodi.stato["dst"]["dataset"] = {}
    assert _prova().riuscita is False
    nodi.muti = {"dst"}
    assert _prova().riuscita is None
    nodi.muti = {"src"}
    assert _prova().riuscita is None
    nodi.muti = set()
    nodi.stato["dst"]["rotto"] = True
    assert _prova().riuscita is None


def test_un_altro_job_sulla_stessa_sorgente_non_disturba(nodi):
    altro = ("syncoid_px-01_verso_altrove", "33", ORA - 5)
    _metti(nodi, [OGGI, altro], [IERI, OGGI])
    assert _prova().riuscita is True


def test_senza_lo_snapshot_di_syncoid_si_guarda_l_ultimo_di_prima(nodi):
    prima, dopo = ("autosnap_prima", "44", ORA - 600), ("autosnap_dopo", "55", ORA - 10)
    _metti(nodi, [IERI, prima, dopo], [IERI, prima])
    assert _prova(senza_snapshot_suo=True).riuscita is True
    _metti(nodi, [IERI, prima, dopo], [IERI])
    assert _prova(senza_snapshot_suo=True).riuscita is False


def test_ricorsiva_ogni_figlio_deve_arrivare(nodi):
    nodi.stato["src"]["dataset"] = {"s/d": {"snap": [OGGI]}, "s/d/f": {"snap": [("syncoid_px-01_f", "77", ORA - 50)]}}
    nodi.stato["dst"]["dataset"] = {"r/d": {"snap": [OGGI]}, "r/d/f": {"snap": []}}
    assert _prova(ricorsivo=True).riuscita is False
    nodi.stato["dst"]["dataset"]["r/d/f"]["snap"] = [("syncoid_px-01_f", "77", ORA - 50)]
    assert _prova(ricorsivo=True).riuscita is True


# ---- «non risponde» non è «finita»

def _stato():
    return asyncio.run(syncoid_service.stato_replica(
        executor_host="src", executor_port=22, executor_user="root", executor_key="/k", source_dataset="s/d",
        dest_host="dst", dest_port=22, dest_user="root", dest_key="/k", dest_dataset="r/d"))


def test_stato_replica_ha_tre_esiti(nodi):
    assert _stato() is False
    nodi.processi["dst"] = "zfs receive -s -F r/d\n"
    assert _stato() is True
    nodi.muti = {"src"}
    assert _stato() is True
    nodi.processi = {}
    assert _stato() is None


# ---- la chiusura della corsa

VECCHIA = "r/d-dapx-vecchio-" + (PARTITA - timedelta(seconds=30)).strftime("%Y%m%d-%H%M%S")


@pytest.fixture
def corsa(db, nodi):
    n1 = Node(name="px-01", hostname="src", node_type="pve", is_active=True, ssh_port=22, ssh_user="root", ssh_key_path="/k")
    n2 = Node(name="px-04", hostname="dst", node_type="pve", is_active=True, ssh_port=22, ssh_user="root", ssh_key_path="/k")
    db.add_all([n1, n2])
    db.flush()
    job = SyncJob(name="j", source_node_id=n1.id, dest_node_id=n2.id, source_dataset="s/d", dest_dataset="r/d",
                  last_status="running", dest_vecchia=VECCHIA, richiede_replica_completa=True, da_riallineare=True)
    db.add(job)
    db.flush()
    log = JobLog(job_type="sync", job_id=job.id, status="started", started_at=PARTITA, message="")
    db.add(log)
    db.commit()
    avvisi = AsyncMock()
    with patch("database.SessionLocal", side_effect=TestingSessionLocal), \
            patch("services.sync_job_execution.send_job_notification_helper", avvisi), \
            patch("services.sync_job_execution._try_register_vm_after_sync", AsyncMock()):
        yield SimpleNamespace(job=job.id, log=log.id, avvisi=avvisi)


def _riconcilia(db):
    from services.sync_job_reconciliation import _reconcile_running_sync_jobs_once
    asyncio.run(_reconcile_running_sync_jobs_once())
    db.expire_all()


def _distrutti(nodi):
    return [c for _, c in nodi.comandi if c.startswith("zfs destroy")]


def test_corsa_interrotta_e_fallita_e_la_vecchia_torna(db, nodi, corsa):
    """Prima: «success», e la corsa dopo cancellava la vecchia, unica copia buona."""
    _metti(nodi, [OGGI], [])
    nodi.stato["dst"]["dataset"][VECCHIA] = {"snap": [IERI]}
    _riconcilia(db)
    j, l = db.get(SyncJob, corsa.job), db.get(JobLog, corsa.log)
    assert (j.last_status, l.status) == ("failed", "failed") and "non è arrivato" in l.error
    assert _distrutti(nodi) == ["zfs destroy -r r/d"]
    assert ("dst", f"zfs rename {VECCHIA} r/d") in nodi.comandi and j.dest_vecchia is None
    assert corsa.avvisi.await_args.kwargs["status"] == "failed"


def test_corsa_finita_in_sottofondo_e_riuscita_e_non_riparte_da_capo(db, nodi, corsa):
    _metti(nodi, [OGGI], [OGGI])
    _riconcilia(db)
    j = db.get(SyncJob, corsa.job)
    assert j.last_status == "success" and _distrutti(nodi) == [f"zfs destroy -r {VECCHIA}"]
    assert j.dest_vecchia is None and not j.richiede_replica_completa and not j.da_riallineare


@pytest.mark.parametrize("muto", ["src", "dst"])
def test_nodo_muto_lascia_la_corsa_aperta(db, nodi, corsa, muto):
    _metti(nodi, [OGGI], [OGGI])
    nodi.muti = {muto}
    _riconcilia(db)
    j, l = db.get(SyncJob, corsa.job), db.get(JobLog, corsa.log)
    assert j.last_status == "running" and l.completed_at is None
    assert _distrutti(nodi) == [] and j.dest_vecchia == VECCHIA


def test_nodo_muto_per_sempre_chiude_come_fallita_senza_toccare_le_copie(db, nodi, corsa):
    db.get(JobLog, corsa.log).started_at = datetime.utcnow() - timedelta(hours=13)
    db.commit()
    nodi.muti = {"dst"}
    _riconcilia(db)
    j = db.get(SyncJob, corsa.job)
    assert j.last_status == "failed" and _distrutti(nodi) == [] and j.dest_vecchia == VECCHIA


def test_una_corsa_seguita_da_noi_non_si_chiude_da_fuori(db, nodi, corsa):
    """Mentre aspetta il turno per la replica completa syncoid non c'è ancora."""
    _metti(nodi, [IERI], [IERI])
    chiave = f"sync_{corsa.job}"
    scheduler_service.mark_running(chiave)
    try:
        _riconcilia(db)
    finally:
        scheduler_service.mark_done(chiave)
    assert db.get(SyncJob, corsa.job).last_status == "running"


# ---- ripristino dalla pagina VM

COPIA = "backup/vm/100/2026-12-26T01:12:56Z"


@pytest.fixture
def pve(db):
    n = Node(name="px", hostname="192.0.2.10", node_type="pve", is_active=True, ssh_port=22, ssh_user="root", ssh_key_path="/k")
    db.add(n)
    db.commit()
    return n


def _chiedi(client, auth_headers, pve, vmid, stato, **corpo):
    """(risposta, run_restore finto) con sul nodo una macchina `vmid` nello stato dato."""
    from services import stato_ospite as so
    vero = AsyncMock(return_value={"success": False, "error": "disco pieno", "output": "…"})
    with patch.object(so, "ospite_del_nodo", AsyncMock(return_value=so.Ospite(*stato))), \
            patch.object(so, "nome_ospite", AsyncMock(return_value="server-paghe")), \
            patch.object(pbs_service, "run_restore", vero), \
            patch("database.SessionLocal", side_effect=TestingSessionLocal):
        r = client.post(f"/api/vms/node/{pve.id}/vm/{vmid}/restore", headers=auth_headers,
                        json={"backup_id": COPIA, "pbs_storage": "PBS-BACK", **corpo})
        for _ in range(50):
            if r.status_code != 200 or vero.await_count:
                break
            client.get("/api/health")
            time.sleep(0.02)
    return r, vero


def test_id_di_un_altra_macchina_rifiutato_anche_col_si(client, auth_headers, pve):
    for si in (False, True):
        r, vero = _chiedi(client, auth_headers, pve, 200, ("qemu", "stopped"), sovrascrivi=si)
        assert r.status_code == 400 and "server-paghe" in r.text and vero.await_count == 0


def test_stesso_id_spento_chiede_e_acceso_rifiuta(client, auth_headers, pve):
    r, vero = _chiedi(client, auth_headers, pve, 100, ("qemu", "stopped"))
    assert r.status_code == 409 and "server-paghe" in r.text and vero.await_count == 0
    r, vero = _chiedi(client, auth_headers, pve, 100, ("qemu", "running"), sovrascrivi=True)
    assert r.status_code == 400 and vero.await_count == 0
    r, vero = _chiedi(client, auth_headers, pve, 100, (None, "sconosciuto"), sovrascrivi=True)
    assert r.status_code == 502 and vero.await_count == 0


def test_tipo_e_volume_vengono_dal_backup(client, auth_headers, pve):
    r, vero = _chiedi(client, auth_headers, pve, 900, (None, "assente"), backup_id="ct/101/2026-12-26T01:12:56Z")
    assert r.status_code == 200, r.text
    k = vero.await_args.kwargs
    assert k["vm_type"] == "lxc" and k["backup_id"] == "PBS-BACK:backup/ct/101/2026-12-26T01:12:56Z"
    assert k["unique"] is True and k["overwrite"] is False and k["dest_vm_id"] == 900


def test_l_esito_finisce_nel_registro(db, client, auth_headers, pve):
    from routers import vms
    log = JobLog(job_type="restore", status="running", message="Ripristino", started_at=datetime.utcnow())
    db.add(log)
    db.commit()
    with patch.object(pbs_service, "run_restore", AsyncMock(return_value={"success": False, "error": "disco pieno"})), \
            patch("database.SessionLocal", side_effect=TestingSessionLocal):
        asyncio.run(vms._ripristina_e_registra(log.id))
    db.expire_all()
    l = db.get(JobLog, log.id)
    assert l.status == "failed" and l.error == "disco pieno" and l.completed_at


def test_qmrestore_non_ha_start(nodi):
    """`qmrestore --start` non esiste: il ripristino si fermava su «Unknown option»."""
    comandi = []

    async def esegui(hostname, command, **k):
        comandi.append(command)
        if "status" in command and "pvesm" not in command:
            return SSHResult(success=False, stdout="Configuration file 'x' does not exist", stderr="", exit_code=2)
        return SSHResult(success=True, stdout="", stderr="", exit_code=0)

    with patch.object(ssh_service, "execute", side_effect=esegui):
        e = asyncio.run(pbs_service.run_restore(
            dest_node_hostname="px", vm_id=100, pbs_hostname="non-serve", datastore="non-serve",
            pbs_storage_id="PBS-BACK", backup_id="PBS-BACK:" + COPIA, start_vm=True))
    assert e["success"], e
    assert not any("--start" in c for c in comandi) and comandi[-1].startswith("qm start 100")
