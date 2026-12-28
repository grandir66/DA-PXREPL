"""Operazioni che toccano i dischi: si leggono prima di farle.

Revisione di fine anno 2026. Ogni prova riproduce un caso in cui il comando
partiva sulla macchina sbagliata, a macchina accesa o senza sapere se sarebbe
riuscito.
"""

import asyncio
import json
import re
import shlex
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from database import JobLog, Node, NodeType, RecoveryJob, SyncJob
from services.cluster_service import cluster_service
from services.pbs_service import pbs_service
from services.proxmox_service import proxmox_service
from services.ssh_service import SSHResult, ssh_service


def ok(stdout=""):
    return SSHResult(success=True, stdout=stdout, stderr="", exit_code=0)


def ko(stderr="errore", codice=1, stdout=""):
    return SSHResult(success=False, stdout=stdout, stderr=stderr, exit_code=codice)


class Nodo:
    """Un nodo finto: risponde a ogni comando con la prima regola che combacia."""

    def __init__(self, *regole, altro=None):
        self.regole = [(re.compile(r), v) for r, v in regole]
        self.altro = altro or ok()
        self.comandi = []

    async def execute(self, *args, **kwargs):
        c = kwargs.get("command") or args[1]
        self.comandi.append(c)
        for modello, risposta in self.regole:
            if modello.search(c):
                return risposta(c) if callable(risposta) else risposta
        return self.altro

    def con(self, pezzo):
        return [c for c in self.comandi if pezzo in c]


@pytest.fixture
def nodo_finto(monkeypatch):
    def monta(*regole, **kw):
        n = Nodo(*regole, **kw)
        monkeypatch.setattr(ssh_service, "execute", n.execute)
        return n
    return monta


# ---- i dischi di una VM sono solo i suoi

def test_i_dischi_della_100_non_sono_quelli_della_1000(nodo_finto):
    tutti = [
        "rpool/data", "rpool/data/vm-100-disk-0", "rpool/data/vm-100-disk-1",
        "rpool/data/vm-1000-disk-0", "rpool/data/subvol-1001-disk-0", "rpool/data/subvol-100-disk-2",
        "rpool/data/vm-100-disk-0/figlio",
    ]

    def elenco(comando):
        modello = re.search(r"grep -E '([^']+)'", comando).group(1)
        return ok("\n".join(r for r in tutti if re.search(modello, r)))

    nodo_finto(
        (r"^(cat|qm config|pvesh).*100", ok("scsi0: local-zfs:vm-100-disk-0,size=10G\n")),
        (r"pvesm status", ok("local-zfs zfspool active 1 1 1 1%")),
        (r"pvesm path", ok("/dev/zvol/rpool/data/vm-100-disk-0")),
        (r"zfs list -r -H", elenco),
    )
    with patch.object(proxmox_service, "get_vm_config",
                      AsyncMock(return_value=(True, "scsi0: local-zfs:vm-100-disk-0,size=10G\n"))):
        trovati = asyncio.run(proxmox_service.find_vm_dataset("px", 100))
    assert sorted(trovati) == [
        "rpool/data/subvol-100-disk-2", "rpool/data/vm-100-disk-0", "rpool/data/vm-100-disk-1",
    ]


# ---- ritorno a uno snapshot: solo a macchina spenta

SNAP = "autosnap_2026-12-25_05:00:01_hourly"


@pytest.fixture
def due_dischi(monkeypatch):
    async def finto(*a, **k):
        return ["rpool/data/vm-100-disk-0", "rpool/data/vm-100-disk-1"]
    monkeypatch.setattr(proxmox_service, "find_vm_dataset", finto)


def _riporta_vm(client, auth_headers, nodo):
    return client.post(f"/api/vms/node/{nodo.id}/vm/100/zfs-restore", headers=auth_headers,
                       json={"snapshot_name": SNAP, "action": "rollback"})


@pytest.mark.parametrize("stato,atteso", [
    (ok("status: running\n"), 409),
    (ko("connessione persa", 255), 409),
    (ok(""), 409),
    (ok("status: paused\n"), 409),
])
def test_vm_accesa_o_illeggibile_non_si_riporta(client, auth_headers, sample_node, due_dischi, nodo_finto, stato, atteso):
    n = nodo_finto((r"qm status", stato))
    r = _riporta_vm(client, auth_headers, sample_node)
    assert r.status_code == atteso, r.text
    assert n.con("zfs rollback") == []


def test_container_acceso_non_si_riporta(client, auth_headers, sample_node, due_dischi, nodo_finto):
    n = nodo_finto(
        (r"qm status", ko(codice=2, stdout="Configuration file 'nodes/px/qemu-server/100.conf' does not exist")),
        (r"pct status", ok("status: running\n")),
    )
    assert _riporta_vm(client, auth_headers, sample_node).status_code == 409
    assert n.con("zfs rollback") == []


def test_un_disco_senza_snapshot_ferma_tutto_prima(client, auth_headers, sample_node, due_dischi, nodo_finto):
    n = nodo_finto(
        (r"qemu-server/100.conf", ok("name: web01\nscsi0: local-zfs:vm-100-disk-0\n")),
        (r"qm status", ok("status: stopped\n")),
        (r"zfs list .*disk-1@", ko("dataset does not exist")),
    )
    r = _riporta_vm(client, auth_headers, sample_node)
    assert r.status_code == 409 and "vm-100-disk-1" in r.text
    assert n.con("zfs rollback") == []


def test_disco_che_fallisce_e_un_errore(client, auth_headers, sample_node, due_dischi, nodo_finto):
    nodo_finto(
        (r"qemu-server/100.conf", ok("name: web01\nscsi0: local-zfs:vm-100-disk-0\n")),
        (r"qm status", ok("status: stopped\n")),
        (r"zfs rollback .*disk-1@", ko("dataset is busy")),
    )
    r = _riporta_vm(client, auth_headers, sample_node)
    assert r.status_code == 500
    assert "vm-100-disk-1" in r.text and "dataset is busy" in r.text


def test_nessun_disco_e_un_errore(client, auth_headers, sample_node, nodo_finto, monkeypatch):
    monkeypatch.setattr(proxmox_service, "find_vm_dataset", AsyncMock(return_value=[]))
    nodo_finto((r"qm status", ok("status: stopped\n")))
    assert _riporta_vm(client, auth_headers, sample_node).status_code == 404


def test_vm_spenta_si_riporta_su_tutti_i_dischi(client, auth_headers, sample_node, due_dischi, nodo_finto):
    n = nodo_finto(
        (r"qm status", ok("status: stopped\n")),
        (r"qemu-server/100.conf", ok("name: web01\nscsi0: local-zfs:vm-100-disk-0\n")),
    )
    r = _riporta_vm(client, auth_headers, sample_node)
    assert r.status_code == 200, r.text
    assert n.con("zfs rollback") == [
        f"zfs rollback -r rpool/data/vm-100-disk-{i}@{SNAP}" for i in (0, 1)
    ]


def test_dalla_pagina_snapshot_la_vm_si_ricava_dal_disco(client, auth_headers, sample_node, nodo_finto):
    n = nodo_finto(
        (r"grep -HsE", ok("/etc/pve/qemu-server/100.conf:scsi0: local-zfs:vm-100-disk-0,size=10G\nletto\n")),
        (r"pvesm path local-zfs:vm-100-disk-0", ok("/dev/zvol/rpool/data/vm-100-disk-0\n")),
        (r"qm status 100", ok("status: running\n")),
    )
    r = client.post(f"/api/snapshots/node/{sample_node.id}/rollback", headers=auth_headers,
                    params={"full_name": f"rpool/data/vm-100-disk-0@{SNAP}"})
    assert r.status_code == 409, r.text
    assert n.con("zfs rollback") == []


@pytest.mark.parametrize("percorso,atteso", [
    (ok("/dev/zvol/altro/vm-100-disk-0\n"), 200),  # stesso nome su un altro pool: è un altro disco
    (ko(""), 409),                                   # non si sa: vale come suo
])
def test_disco_con_lo_stesso_nome_su_un_altro_pool(client, auth_headers, sample_node, nodo_finto, percorso, atteso):
    n = nodo_finto(
        (r"grep -HsE", ok("/etc/pve/qemu-server/100.conf:scsi0: altro:vm-100-disk-0,size=10G\nletto\n")),
        (r"pvesm path", percorso), (r"qm status 100", ok("status: running\n")),
    )
    r = client.post(f"/api/snapshots/node/{sample_node.id}/rollback", headers=auth_headers,
                    params={"full_name": f"rpool/data/vm-100-disk-0@{SNAP}"})
    assert r.status_code == atteso, r.text
    assert len(n.con("zfs rollback")) == (1 if atteso == 200 else 0)


def test_se_non_si_sa_chi_usa_il_disco_non_si_riporta(client, auth_headers, sample_node, nodo_finto):
    n = nodo_finto((r"grep -HsE", ok("")))
    r = client.post(f"/api/snapshots/node/{sample_node.id}/rollback", headers=auth_headers,
                    params={"full_name": f"rpool/data/vm-100-disk-0@{SNAP}"})
    assert r.status_code == 409, r.text
    assert n.con("zfs rollback") == []


def test_un_dataset_che_non_e_di_una_vm_si_riporta(client, auth_headers, sample_node, nodo_finto):
    n = nodo_finto()
    r = client.post(f"/api/snapshots/node/{sample_node.id}/rollback", headers=auth_headers,
                    params={"full_name": f"rpool/archivio@{SNAP}"})
    assert r.status_code == 200 and r.json()["success"], r.text
    assert n.con(" status ") == [] and len(n.con("zfs rollback")) == 1


def test_replica_registrata_con_un_altro_id(client, auth_headers, sample_node, db, nodo_finto):
    """Il disco si chiama vm-100 ma sulla destinazione lo usa la VM 900."""
    job = SyncJob(name="r", source_node_id=sample_node.id, source_dataset="rpool/data/vm-100-disk-0",
                  dest_node_id=sample_node.id, dest_dataset="rpool/replica/vm-100-disk-0", vm_id=100, dest_vm_id=900)
    db.add(job)
    db.commit()
    n = nodo_finto(
        (r"grep -HsE", ok("/etc/pve/qemu-server/900.conf:scsi0: repl:vm-100-disk-0,size=10G\nletto\n")),
        (r"pvesm path", ok("/dev/zvol/rpool/replica/vm-100-disk-0\n")),
        (r"qm status 900", ok("status: running\n")),
        (r"(qm|pct) status 100", ko(codice=2, stdout="100.conf' does not exist")),
        (r"zfs list", ok("EXISTS")),
    )
    r = client.post(f"/api/sync-jobs/{job.id}/snapshots/{SNAP}/rollback", headers=auth_headers)
    assert r.status_code == 409, r.text
    assert n.con("zfs rollback") == []


# ---- ripristino da PBS: la VM che c'è non si distrugge prima

def _ripristina(**kw):
    dati = dict(dest_node_hostname="px", vm_id=100, pbs_hostname="192.0.2.1", datastore="ds",
                backup_id="vm/100/2026-12-26T01:12:56Z", pbs_user="backup@pbs", pbs_password="x",
                dest_vm_id=100, vm_type="qemu", overwrite=True, unique=False)
    dati.update(kw)
    with patch.object(pbs_service, "_ensure_pbs_storage", AsyncMock(return_value=(True, "PBS-BACK"))):
        return asyncio.run(pbs_service.run_restore(**dati))


BACKUP_C_E = (r"pvesm extractconfig PBS-BACK:backup/(vm|ct)/100/2026-12-26T01:12:56Z", ok("cores: 2\nmemory: 2048\n"))
ASSENTE = ko(codice=2, stdout="Configuration file 'nodes/px/qemu-server/100.conf' does not exist")


def test_ripristino_sopra_una_vm_spenta_non_la_distrugge_prima(nodo_finto):
    n = nodo_finto((r"qm status", ok("status: stopped\n")), BACKUP_C_E, (r"^qmrestore PBS", ko("storage pieno")))
    esito = _ripristina()
    assert not esito["success"]
    assert n.con("destroy") == [] and n.con("qm stop") == []
    assert " --force 1" in n.con("qmrestore PBS-BACK")[0]


@pytest.mark.parametrize("stato", [ok("status: running\n"), ko("persa", 255), ok("")])
def test_ripristino_sopra_una_vm_accesa_o_illeggibile_non_parte(nodo_finto, stato):
    n = nodo_finto((r"qm status", stato), BACKUP_C_E)
    esito = _ripristina()
    assert not esito["success"] and "100" in esito["error"]
    assert n.con("destroy") == [] and n.con("qmrestore") == []


def test_ripristino_sopra_una_vm_senza_il_backup_non_parte(nodo_finto):
    n = nodo_finto((r"qm status", ok("status: stopped\n")), (r"pvesm extractconfig", ko("non trovato")))
    assert not _ripristina()["success"]
    assert n.con("qmrestore") == []


def test_id_occupato_senza_permesso_di_sovrascrivere(nodo_finto):
    n = nodo_finto((r"qm status", ok("status: stopped\n")), BACKUP_C_E)
    assert not _ripristina(overwrite=False)["success"]
    assert n.con("qmrestore") == []


def test_id_di_un_container_non_si_sovrascrive_con_una_vm(nodo_finto):
    n = nodo_finto((r"qm status", ASSENTE), (r"pct status", ok("status: stopped\n")), BACKUP_C_E)
    assert not _ripristina()["success"]
    assert n.con("qmrestore") == []


@pytest.mark.parametrize("sa,atteso", [(ok("1\n"), True), (ko("", 1, stdout="0\n"), False)])
def test_identita_dichiarata_solo_dove_proxmox_la_conosce(nodo_finto, sa, atteso):
    n = nodo_finto((r"qm status", ok("status: stopped\n")), (r"qmrestore help", sa), BACKUP_C_E)
    assert _ripristina()["success"]
    finale = [c for c in n.con("qmrestore") if "help" not in c][0]
    assert ("--allow-identity-mismatch 1" in finale) is atteso


def test_il_job_non_scrive_sopra_a_una_macchina_non_sua():
    from services.recovery_job_execution import puo_sovrascrivere

    assert not puo_sovrascrivere(SimpleNamespace(overwrite_existing=True, last_restore_time=None))
    assert puo_sovrascrivere(SimpleNamespace(overwrite_existing=True, last_restore_time="2026-12-25"))
    assert not puo_sovrascrivere(SimpleNamespace(overwrite_existing=False, last_restore_time="2026-12-25"))


def test_id_libero_si_ripristina_senza_force(nodo_finto):
    n = nodo_finto((r"(qm|pct) status", ASSENTE))
    assert _ripristina()["success"]
    assert "--force" not in n.con("qmrestore")[0]


def test_container_si_ripristina_con_pct(nodo_finto):
    n = nodo_finto((r"pct status", ok("status: stopped\n")), (r"qm status", ASSENTE), BACKUP_C_E)
    assert _ripristina(vm_type="lxc", backup_id="ct/100/2026-12-26T01:12:56Z")["success"]
    assert n.con("pct restore 100 PBS-BACK:backup/ct/100/2026-12-26T01:12:56Z")[0].count("--force 1") == 1


@pytest.fixture
def due_nodi(db):
    pve = Node(name="px", hostname="192.0.2.10", node_type=NodeType.PVE.value, ssh_port=22, ssh_user="root",
               ssh_key_path="/root/.ssh/id_rsa", is_active=True)
    pbs = Node(name="pbs", hostname="192.0.2.11", node_type=NodeType.PBS.value, ssh_port=22, ssh_user="root",
               ssh_key_path="/root/.ssh/id_rsa", is_active=True, pbs_datastore="ds")
    db.add_all([pve, pbs])
    db.commit()
    return pve, pbs


def test_ripristino_diretto_sopra_una_vm_chiede_prima(client, auth_headers, due_nodi, nodo_finto):
    pve, pbs = due_nodi
    corpo = {"pbs_node_id": pbs.id, "dest_node_id": pve.id, "backup_id": "vm/100/2026-12-26T01:12:56Z"}
    nodo_finto((r"qm status", ok("status: stopped\n")), (r"qm config 100", ok("server-paghe\n")))
    vero = AsyncMock(return_value={"success": True, "vm_id": 100})
    with patch.object(pbs_service, "run_restore", vero):
        r = client.post("/api/recovery-jobs/restore", headers=auth_headers, json=corpo)
        assert r.status_code == 409, r.text
        assert "100" in r.text and "server-paghe" in r.text
        assert vero.await_count == 0
        r = client.post("/api/recovery-jobs/restore", headers=auth_headers, json={**corpo, "sovrascrivi": True})
        assert r.status_code == 200, r.text
        assert vero.await_args.kwargs["overwrite"] is True


def test_ripristino_diretto_su_id_libero_non_sovrascrive(client, auth_headers, due_nodi, nodo_finto):
    pve, pbs = due_nodi
    nodo_finto((r"(qm|pct) status", ASSENTE))
    vero = AsyncMock(return_value={"success": True, "vm_id": 100})
    with patch.object(pbs_service, "run_restore", vero):
        r = client.post("/api/recovery-jobs/restore", headers=auth_headers, json={
            "pbs_node_id": pbs.id, "dest_node_id": pve.id, "backup_id": "vm/100/2026-12-26T01:12:56Z"})
    assert r.status_code == 200, r.text
    assert vero.await_args.kwargs["overwrite"] is False


# ---- il job di recovery gira davvero

def test_il_job_di_recovery_arriva_in_fondo(db, due_nodi, monkeypatch):
    """La funzione usava nomi mai importati: ogni corsa moriva alla prima riga."""
    import database
    from services import recovery_job_execution as modulo

    pve, pbs = due_nodi
    job = RecoveryJob(name="dr", source_node_id=pve.id, pbs_node_id=pbs.id, dest_node_id=pve.id, vm_id=100,
                      dest_vm_id=900, vm_type="qemu", notify_on_each_run=False)
    db.add(job)
    db.commit()
    jid = job.id
    monkeypatch.setattr(database, "SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)
    monkeypatch.setattr(modulo, "ensure_pbs_storage_registered", AsyncMock(return_value="PBS-BACK"))
    with patch.object(pbs_service, "run_backup", AsyncMock(return_value={"success": True, "backup_id": "vm/100/x"})), \
         patch.object(pbs_service, "run_restore", AsyncMock(return_value={"success": True, "vm_id": 900})):
        asyncio.run(modulo.execute_recovery_job_task(jid))
    job = db.query(RecoveryJob).filter(RecoveryJob.id == jid).one()
    assert (job.last_status, job.last_error) == ("success", None)
    assert {r.job_type for r in db.query(JobLog).all()} == {"recovery", "backup", "restore"}


# ---- togliere un nodo dal cluster

RISORSE = json.dumps([{"type": "qemu", "vmid": 100, "node": "px2"}, {"type": "lxc", "vmid": 200, "node": "px1"}])
STATO = json.dumps([{"type": "cluster", "name": "c"}, {"type": "node", "name": "px2", "ip": "192.0.2.2", "online": 0}])


def _togli(**kw):
    return asyncio.run(cluster_service.remove_node_from_cluster("px1", "px2", **kw))


def _pvesh(testo):
    """Come un nodo senza `jq`: la pipe verso jq non dà niente ed esce 127."""
    return lambda c: ko("jq: command not found", 127) if "jq" in c else ok(testo)


def test_nodo_con_macchine_non_si_toglie_anche_senza_jq(nodo_finto):
    n = nodo_finto((r"/cluster/resources", _pvesh(RISORSE)), (r"/cluster/status", _pvesh(STATO)), (r"^ping", ok("OFFLINE")))
    fatto, messaggio = _togli()
    assert not fatto and "1 VM/CT" in messaggio
    assert n.con("delnode") == []


@pytest.mark.parametrize("risorse,stato", [
    (ko("persa", 255), ok(STATO)), (ok("non json"), ok(STATO)), (ok("[]"), ko("persa", 255)), (ok("[]"), ok("")),
])
def test_se_il_cluster_non_si_legge_non_si_toglie(nodo_finto, risorse, stato):
    n = nodo_finto((r"/cluster/resources", risorse), (r"/cluster/status", stato), (r"^ping", ok("OFFLINE")))
    assert not _togli()[0]
    assert n.con("delnode") == []


@pytest.mark.parametrize("ping,online", [(ok("ONLINE"), 0), (ko("persa", 255), 0), (ok("OFFLINE"), 1)])
def test_nodo_acceso_o_incerto_non_si_toglie(nodo_finto, ping, online):
    stato = json.dumps([{"type": "node", "name": "px2", "ip": "192.0.2.2", "online": online}])
    n = nodo_finto((r"/cluster/resources", ok("[]")), (r"/cluster/status", ok(stato)), (r"^ping", ping))
    assert not _togli(force=True)[0]
    assert n.con("delnode") == []


def test_nodo_vuoto_e_spento_si_toglie(nodo_finto):
    n = nodo_finto((r"/cluster/resources", ok("[]")), (r"/cluster/status", ok(STATO)), (r"^ping", ok("OFFLINE")))
    assert _togli()[0]
    assert n.con("pvecm delnode px2")


# ---- i valori di un job di replica

CATTIVO = "rpool/data; touch /tmp/presa"


@pytest.mark.parametrize("campi", [
    {"source_dataset": CATTIVO}, {"dest_dataset": CATTIVO}, {"dest_dataset": "rpool/$(id)/x"},
    {"extra_args": "--sshoption=ProxyCommand=sh"}, {"extra_args": "--quiet rpool/altro"}, {"extra_args": "--exclude='x"},
])
def test_job_con_valori_ostili_non_si_salva(client, auth_headers, sample_node, db, campi):
    base = {"name": "j", "source_node_id": sample_node.id, "dest_node_id": sample_node.id,
            "source_dataset": "rpool/data/vm-100-disk-0", "dest_dataset": "rpool/replica/vm-100-disk-0"}
    r = client.post("/api/sync-jobs", headers=auth_headers, json={**base, **campi}, follow_redirects=True)
    assert r.status_code == 400, r.text
    job = SyncJob(**base)
    db.add(job)
    db.commit()
    r = client.put(f"/api/sync-jobs/{job.id}", headers=auth_headers, json=campi)
    assert r.status_code == 400, r.text


def test_job_con_opzioni_ammesse_si_salva(client, auth_headers, sample_node):
    r = client.post("/api/sync-jobs", headers=auth_headers, follow_redirects=True, json={
        "name": "j", "source_node_id": sample_node.id, "dest_node_id": sample_node.id,
        "source_dataset": "rpool/data/vm-100-disk-0", "dest_dataset": "rpool/replica/vm-100-disk-0",
        "extra_args": "--no-stream --source-bwlimit=50M --sendoptions='L c'"})
    assert r.status_code == 200, r.text


def test_il_comando_syncoid_protegge_le_opzioni():
    from services.syncoid_service import syncoid_service

    base = dict(source_host=None, source_dataset="rpool/a", dest_host="px2", dest_dataset="rpool/b")
    comando = syncoid_service.build_syncoid_command(**base, extra_args="--no-stream --sendoptions='L c'")
    assert "--sendoptions=L c" in shlex.split(comando) and "--no-stream" in shlex.split(comando)
    for brutto in ("--sshoption=ProxyCommand=sh", "rpool/altro", "--exclude=(a", "-o x"):
        with pytest.raises(ValueError):
            syncoid_service.build_syncoid_command(**base, extra_args=brutto)


# ---- replica file con rsync

def test_rsync_che_scrive_molto_non_si_blocca():
    """--info=progress2 scrive su stdout: a tubo pieno (64 KB) rsync si fermava."""
    from services.file_replication.rsync_processo import esegui_rsync

    finto = (
        "import sys\n"
        "for i in range(4000):\n"
        "    sys.stdout.write('\\r  %d,000  %d%%   10.00MB/s    0:00:01' % (i, i // 40))\n"
        "    sys.stdout.flush()\n"
        "print('\\nfinito'); sys.stderr.write('avviso\\n')\n"
    )
    avanzamenti = []
    codice, righe = asyncio.run(asyncio.wait_for(
        esegui_rsync([sys.executable, "-c", finto], su_avanzamento=avanzamenti.append), 30))
    assert codice == 0
    assert any("finito" in r for r in righe) and any("avviso" in r for r in righe)
    assert avanzamenti[-1]["percent"] == "99%"
    assert len(righe) < 50, "gli avanzamenti non devono riempire il registro"


def test_rsync_una_riga_vera_di_avanzamento_e_un_errore_in_coda():
    from services.file_replication.rsync_processo import esegui_rsync

    riga = "\\r  1,238,099  45%  146.38kB/s    0:00:08 (xfr#5, to-chk=169/396)rsync: opendir failed: Permission denied (13)\\n"
    avanzamenti = []
    codice, righe = asyncio.run(esegui_rsync(
        [sys.executable, "-c", f"import sys; sys.stdout.write('{riga}'); sys.exit(23)"], su_avanzamento=avanzamenti.append))
    assert codice == 23
    assert avanzamenti == [{"bytes_transferred": 1238099, "percent": "45%", "speed": "146.38kB/s"}]
    assert righe == ["rsync: opendir failed: Permission denied (13)\n"]


def test_rsync_muto_si_ferma_da_solo():
    from services.file_replication.rsync_processo import esegui_rsync

    with pytest.raises(RuntimeError, match="nessuna risposta"):
        asyncio.run(asyncio.wait_for(
            esegui_rsync([sys.executable, "-c", "import time; time.sleep(60)"], silenzio_s=0.5), 20))


def test_cambiata_la_destinazione_il_job_non_scrive_piu_sopra(client, auth_headers, db, due_nodi):
    from datetime import datetime

    pve, pbs = due_nodi
    job = RecoveryJob(name="dr", source_node_id=pve.id, pbs_node_id=pbs.id, dest_node_id=pve.id, vm_id=100,
                      dest_vm_id=900, vm_type="qemu", last_restore_time=datetime(2026, 12, 25))
    db.add(job)
    db.commit()
    for campi, resta in (({"name": "dr2"}, True), ({"dest_vm_id": 900}, True), ({"dest_vm_id": 901}, False)):
        r = client.put(f"/api/recovery-jobs/{job.id}", headers=auth_headers, json=campi)
        assert r.status_code == 200, r.text
        db.refresh(job)
        assert (job.last_restore_time is not None) is resta, campi
