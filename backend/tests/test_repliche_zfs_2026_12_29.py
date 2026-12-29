"""Copie tenute sulla destinazione, replica accesa, dischi di altre VM (29/12/2026).

Due nodi finti con lo stato dei loro snapshot. `syncoid` fa quello che fa quello
vero: crea il suo snapshot, manda tutti quelli dopo l'ultimo in comune, e
`zfs receive -F` distrugge sulla destinazione quelli più recenti di quello in
comune. È per quest'ultimo passo che di copie ne restava sempre una sola.
"""

from __future__ import annotations

import asyncio
import itertools
import re
from contextlib import ExitStack
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from database import JobLog, Node, SyncJob
from services.ssh_service import SSHResult
from services.vm_locator import Posizione
from tests.conftest import TestingSessionLocal

SRC, DST = "rpool/data/vm-101-disk-0", "tank/replica/vm-101-disk-0"


def _ok(testo=""):
    return SSHResult(success=True, stdout=testo, stderr="", exit_code=0)


def _no(testo, codice=1):
    return SSHResult(success=False, stdout="", stderr=testo, exit_code=codice)


class Mondo:
    def __init__(self):
        self.zfs = {"pve-a": {SRC: []}, "pve-b": {}}      # nodo -> dataset -> [(nome, guid, creato)]
        self.vm = {("pve-b", 9101): "stopped"}            # assente se non c'è
        self.conf = {("pve-b", 9101): f"scsi0: zfs-replica:{DST.rpartition('/')[2]},size=8G"}
        self.note = {}
        self.cloni, self.muti, self.comandi, self.senza_pve = set(), set(), [], set()
        self.niente_snapshot = False
        self.corse = 0
        self.guid = itertools.count(1)
        self.ora = itertools.count(1_000_000)

    def nomi(self, nodo, ds, prefisso="backup_"):
        return [n for n, _, _ in self.zfs[nodo].get(ds, []) if n.startswith(prefisso)]

    def aggiungi(self, nodo, ds, nome):
        self.zfs[nodo].setdefault(ds, []).append((nome, str(next(self.guid)), next(self.ora)))

    async def ssh(self, hostname, command, **k):
        self.comandi.append((hostname, command))
        if hostname in self.muti:
            return _no("timed out", -1)
        zfs = self.zfs[hostname]
        if command.startswith('echo "ORA'):
            ds = re.search(r"zfs list -H -o name (\S+)", command).group(1)
            righe = [f"ORA {next(self.ora)}"]
            if ds not in zfs:
                return _ok("\n".join(righe + ["ASSENTE", "FINE"]))
            righe += ["SNAPSHOT"] + [f"{ds}@{n}\t{g}\t{c}" for n, g, c in zfs[ds]] + ["RICEZIONI", f"{ds}\t-", "FINE"]
            return _ok("\n".join(righe))
        if m := re.match(r"zfs snapshot (?:-r )?'?([^@' ]+)@([^' ]+)", command):
            if self.niente_snapshot:
                return _no("cannot create snapshot: out of space")
            self.aggiungi(hostname, m.group(1), m.group(2))
            return _ok()
        if m := re.match(r"zfs destroy '?([^@' ]+)@([^' ]+)", command):
            if (m.group(1), m.group(2)) in self.cloni:
                return _no("snapshot has dependent clones")
            zfs[m.group(1)] = [s for s in zfs[m.group(1)] if s[0] != m.group(2).rstrip("'")]
            return _ok()
        if "zfs list -t snapshot -o name -s creation" in command:
            return _ok("\n".join(f"{DST}@{n}" for n in self.nomi(hostname, DST)))
        if m := re.match(r"(qm|pct) status (\d+)", command):
            if hostname in self.senza_pve:
                return SSHResult(success=False, stdout="bash: qm: command not found", stderr="", exit_code=127)
            stato = self.vm.get((hostname, int(m.group(2))))
            if stato and m.group(1) == "qm":
                return _ok(f"status: {stato}\n")
            return SSHResult(success=False, stdout="Configuration file does not exist", stderr="", exit_code=2)
        if "/etc/pve/qemu-server/*.conf" in command:
            if hostname in self.senza_pve:
                return _no("")
            foglia = re.search(r"(vm-\d+-disk-\d+)", command).group(1)
            return _ok("".join(
                f"/etc/pve/qemu-server/{v}.conf:{c}\n" for (n, v), c in self.conf.items() if n == hostname and foglia in c
            ) + "letto\n")
        if command.startswith("command -v qm"):
            return _ok("senza-pve\n" if hostname in self.senza_pve else "con-pve\n")
        if command.startswith("pvesm path"):
            return _ok(f"/dev/zvol/{DST}\n")
        if m := re.match(r"qm config (\d+)", command):
            if "sed" in command:
                return _ok("centralino\n")
            return _ok(self.note.get(int(m.group(1)), ""))
        if m := re.match(r"zfs list -H -o name (\S+)", command):
            return _ok(m.group(1)) if m.group(1) in zfs else _no("dataset does not exist")
        return _ok()

    async def syncoid(self, *, no_sync_snap=False, **k):
        self.corse += 1
        if not no_sync_snap:
            self.aggiungi("pve-a", SRC, f"syncoid_pve-a_{self.corse}")
        qua, la = self.zfs["pve-a"][SRC], self.zfs["pve-b"].get(DST)
        if la is not None:
            guid_qua = {s[1] for s in qua}
            comuni = [i for i, s in enumerate(la) if s[1] in guid_qua]
            if not comuni:
                return {"success": False, "duration": 1, "output": "", "command": "syncoid",
                        "error": f"CRITICAL ERROR: Target {DST} exists but has no snapshots matching with {SRC}!"}
            la = la[: comuni[-1] + 1]                       # receive -F
            dopo = next(i for i, s in enumerate(qua) if s[1] == la[-1][1])
            nuovi = la + qua[dopo + 1:]
        else:
            nuovi = list(qua)
        ultimo = qua[-1][0]
        tieni = lambda e: [s for s in e if not s[0].startswith("syncoid_") or s[0] == ultimo]  # noqa: E731
        self.zfs["pve-b"][DST], self.zfs["pve-a"][SRC] = tieni(nuovi), tieni(qua)
        return {"success": True, "duration": 1, "output": "ok", "transferred": "1G"}


@pytest.fixture
def mondo(db):
    m = Mondo()
    a = Node(name="pve-a", hostname="pve-a", node_type="pve", is_active=True, is_online=True)
    b = Node(name="pve-b", hostname="pve-b", node_type="pve", is_active=True, is_online=True)
    db.add_all([a, b])
    db.commit()
    m.a, m.b = a.id, b.id
    m.avvisi = AsyncMock()

    async def qui(*x, **k):
        return Posizione("uguale", db.get(Node, m.a), "pve-a", "")

    with ExitStack() as s:
        s.enter_context(patch("database.SessionLocal", side_effect=lambda: TestingSessionLocal(autoflush=True)))
        s.enter_context(patch("services.ssh_service.ssh_service.execute", side_effect=m.ssh))
        s.enter_context(patch("services.syncoid_service.syncoid_service.run_sync", side_effect=m.syncoid))
        s.enter_context(patch("services.vm_locator.risolvi_nodo_sorgente", side_effect=qui))
        s.enter_context(patch("services.sync_job_execution._poll_sync_progress", AsyncMock()))
        s.enter_context(patch("services.sync_job_execution.send_job_notification_helper", m.avvisi))
        s.enter_context(patch("services.sync_job_execution._try_register_vm_after_sync", AsyncMock()))
        yield m


def _job(db, m, **k):
    j = SyncJob(**{**dict(
        name="VM 101", source_node_id=m.a, dest_node_id=m.b, source_dataset=SRC, dest_dataset=DST, vm_id=101,
        dest_vm_id=9101, vm_group_id="grp-101", sync_method="syncoid", is_active=True, keep_snapshots=3), **k})
    db.add(j)
    db.commit()
    return j.id


def _corri(db, jid, n=1, **k):
    from services.sync_job_execution import execute_sync_job_task
    for i in range(n):
        nome = k.pop("nome_copia", None) or f"backup_2026-12-{next(_giorni):02d}_10:00:00"
        asyncio.run(execute_sync_job_task(jid, nome_copia=nome, **k))
    db.expire_all()
    return db.query(JobLog).filter(JobLog.job_id == jid).order_by(JobLog.id.desc()).first()


@pytest.fixture(autouse=True)
def _date():
    global _giorni
    _giorni = itertools.count(1)


# ---- 1: le copie chieste ci sono davvero

def test_restano_tante_copie_quante_chieste(db, mondo):
    log = _corri(db, _job(db, mondo), 5)
    assert log.status == "success", log.error
    copie = mondo.nomi("pve-b", DST)
    assert [c[:17] for c in copie] == ["backup_2026-12-03", "backup_2026-12-04", "backup_2026-12-05"]
    assert "3" in log.message


def test_sull_origine_non_resta_nessuna_copia(db, mondo):
    _corri(db, _job(db, mondo), 4)
    assert mondo.nomi("pve-a", SRC) == [] and len(mondo.nomi("pve-a", SRC, "syncoid_")) == 1


def test_senza_snapshot_di_syncoid_resta_solo_la_base(db, mondo):
    """`--no-sync-snap`: la copia è l'unico snapshot in comune, toglierla romperebbe la corsa dopo."""
    async def senza(**k):
        return await mondo.syncoid(**{**k, "no_sync_snap": True})
    jid = _job(db, mondo, extra_args="--no-sync-snap")
    with patch("services.syncoid_service.syncoid_service.run_sync", side_effect=senza):
        log = _corri(db, jid, 5)
    assert log.status == "success", log.error
    assert len(mondo.nomi("pve-a", SRC)) == 1 and len(mondo.nomi("pve-b", DST)) == 3


def test_si_tolgono_solo_le_copie_di_questo_job(db, mondo):
    altrui = ["autosnap_2026-12-01_00:00:00_daily", "prima-del-lavoro", "__replicate_101-0_1__",
              "backup_2026-11-01_10:00:00_galtro", "backup_a_mano"]
    for n in altrui + ["backup_2026-11-01_10:00:00"]:       # l'ultimo l'ha fatto una persona sull'origine
        mondo.aggiungi("pve-a", SRC, n)
    _corri(db, _job(db, mondo, keep_snapshots=1), 4)
    rimasti = [s[0] for s in mondo.zfs["pve-a"][SRC]]
    assert set(altrui + ["backup_2026-11-01_10:00:00"]) <= set(rimasti)
    assert set(altrui) - {"__replicate_101-0_1__"} <= {s[0] for s in mondo.zfs["pve-b"][DST]}


def test_senza_copie_da_tenere_non_si_crea_niente(db, mondo):
    log = _corri(db, _job(db, mondo, keep_snapshots=0), 2)
    assert log.status == "success" and mondo.nomi("pve-a", SRC) == mondo.nomi("pve-b", DST) == []


def test_corse_fallite_non_accumulano_copie_sull_origine(db, mondo):
    jid = _job(db, mondo)
    _corri(db, jid)
    giu = AsyncMock(return_value={"success": False, "duration": 1, "error": "connection lost", "output": "", "command": "x"})
    with patch("services.syncoid_service.syncoid_service.run_sync", giu):
        _corri(db, jid, 4)
    assert len(mondo.nomi("pve-a", SRC)) == 1 and len(mondo.nomi("pve-b", DST)) == 1
    _corri(db, jid)
    assert mondo.nomi("pve-a", SRC) == []


def test_una_copia_con_una_vm_di_prova_resta(db, mondo):
    jid = _job(db, mondo, keep_snapshots=1)
    _corri(db, jid)
    prima = mondo.nomi("pve-b", DST)[0]
    mondo.cloni.add((DST, prima))
    log = _corri(db, jid, 2)
    assert log.status == "success" and prima in mondo.nomi("pve-b", DST)


def test_nodo_muto_a_fine_corsa_non_fa_togliere_niente(db, mondo):
    jid = _job(db, mondo, keep_snapshots=1)
    _corri(db, jid)
    mondo.comandi.clear()

    async def poi_muto(**k):
        r = await mondo.syncoid(**k)
        mondo.muti.add("pve-b")
        return r
    with patch("services.syncoid_service.syncoid_service.run_sync", side_effect=poi_muto):
        log = _corri(db, jid)
    assert log.status == "success" and not [c for _, c in mondo.comandi if "destroy" in c]
    assert "non risponde" in log.message and mondo.avvisi.await_args.kwargs["status"] == "warning"


def test_copia_non_creata_si_vede(db, mondo):
    mondo.niente_snapshot = True
    log = _corri(db, _job(db, mondo))
    assert log.status == "success" and "out of space" in log.message
    assert mondo.avvisi.await_args.kwargs["status"] == "warning"


# ---- 5: anche la corsa finita in sottofondo lascia la copia

def test_la_corsa_chiusa_in_sottofondo_lascia_la_copia(db, mondo):
    from services.sync_job_execution import _finalize_sync_job
    from services.prova_replica import Prova
    jid = _job(db, mondo, keep_snapshots=2)
    _corri(db, jid, 2)

    async def persa(**k):
        await mondo.syncoid(**k)
        return {"success": False, "still_running": True, "duration": 3600, "error": "timeout", "output": "", "command": "x"}
    with patch("services.syncoid_service.syncoid_service.run_sync", side_effect=persa), \
            patch("services.sync_job_execution._monitor_sync_job_completion", AsyncMock()):
        log = _corri(db, jid)
    with patch("services.prova_replica.prova_replica", AsyncMock(return_value=Prova(True, ""))):
        assert asyncio.run(_finalize_sync_job(
            jid, log.id, db.get(Node, mondo.b), DST, f"sync_{jid}")) is True
    db.expire_all()
    copie = mondo.nomi("pve-b", DST)
    assert [c[:17] for c in copie] == ["backup_2026-12-02", "backup_2026-12-03"]
    assert mondo.nomi("pve-a", SRC) == []


# ---- 6: replica accesa

@pytest.mark.parametrize("stato", ["running", "paused"])
def test_replica_accesa_non_si_scrive(db, mondo, stato):
    mondo.vm[("pve-b", 9101)] = stato
    log = _corri(db, _job(db, mondo))
    assert mondo.corse == 0 and log.status == "failed"
    assert "9101 centralino" in log.error and "Ritorno all'originale" in log.error
    assert mondo.avvisi.await_args.kwargs["status"] == "failed"
    assert mondo.nomi("pve-a", SRC) == []


def test_stato_non_letto_non_si_scrive(db, mondo):
    mondo.muti.add("pve-b")
    log = _corri(db, _job(db, mondo))
    assert mondo.corse == 0 and log.status == "failed" and "Non si legge" in log.error


def test_conta_chi_usa_il_disco_non_solo_l_id_del_job(db, mondo):
    mondo.conf[("pve-b", 777)] = "scsi0: zfs-replica:vm-101-disk-0"
    mondo.vm[("pve-b", 777)] = "running"
    log = _corri(db, _job(db, mondo))
    assert mondo.corse == 0 and "VM 777" in log.error


def test_destinazione_che_non_e_un_proxmox_non_si_ferma(db, mondo):
    mondo.senza_pve.add("pve-b")
    assert _corri(db, _job(db, mondo)).status == "success"


def test_anche_la_replica_nativa_si_ferma(db, mondo):
    mondo.vm[("pve-b", 9101)] = "running"
    log = _corri(db, _job(db, mondo, sync_method="pve_native", source_dataset="vm:101", dest_dataset="vm:101", keep_snapshots=0))
    assert log.status == "failed" and "non è spenta" in log.error


# ---- 14: il disco di un'altra VM non si sostituisce

def _di_un_altra(mondo):
    mondo.conf[("pve-b", 555)] = "scsi0: zfs-replica:vm-101-disk-0"
    mondo.vm[("pve-b", 555)] = "stopped"
    mondo.zfs["pve-b"][DST] = [("suo", "999", 1)]


def test_replica_completa_non_tocca_il_disco_di_un_altra_vm(db, mondo):
    _di_un_altra(mondo)
    log = _corri(db, _job(db, mondo), replica_completa=True)
    assert log.status == "failed" and "VM 555" in log.error and mondo.corse == 0
    assert not [c for _, c in mondo.comandi if "rename" in c or "destroy" in c]


def test_la_replica_registrata_con_un_altro_id_resta_sua(db, mondo):
    _di_un_altra(mondo)
    mondo.note[555] = "description: dapx-replica di VM 101 da pve-a | smbios1 originale%3A uuid=x\n"
    log = _corri(db, _job(db, mondo), replica_completa=True)
    assert "VM 555" not in (log.error or "") and mondo.corse == 1


def _crea(client, h, m):
    return client.post("/api/sync-jobs/vm-replica", headers=h, json={
        "vm_id": 101, "source_node_id": m.a, "dest_node_id": m.b, "dest_pool": "tank", "dest_subfolder": "replica",
        "dest_vm_id": 9101, "disks": [{"disk_name": "scsi0", "dataset": SRC, "storage": "local-zfs", "replicable": True}]})


def test_creazione_rifiutata_sul_disco_di_un_altra_vm(client, auth_headers, db, mondo):
    _di_un_altra(mondo)
    r = _crea(client, auth_headers, mondo)
    assert r.status_code == 409 and "VM 555" in r.text and db.query(SyncJob).count() == 0
    del mondo.conf[("pve-b", 555)]
    assert _crea(client, auth_headers, mondo).status_code == 200


def test_creazione_e_modifica_del_singolo_job(client, auth_headers, db, mondo):
    base = {"source_node_id": mondo.a, "source_dataset": SRC, "dest_node_id": mondo.b, "dest_dataset": DST, "vm_id": 101}
    jid = _job(db, mondo, dest_dataset="tank/altro/vm-101-disk-0")
    _di_un_altra(mondo)
    assert client.post("/api/sync-jobs", headers=auth_headers, json=base).status_code == 409
    assert client.put(f"/api/sync-jobs/{jid}", headers=auth_headers, json={"dest_dataset": DST}).status_code == 409
    assert client.put(f"/api/sync-jobs/{jid}", headers=auth_headers, json={"compress": "zstd"}).status_code == 200


# ---- regole di potatura, a parte

def test_quali_copie_si_tolgono():
    from services.conservazione_copie import da_togliere_all_origine as qua, da_togliere_alla_destinazione as la

    def s(nome, guid):
        return SimpleNamespace(nome=nome, guid=guid)
    a, b, c = (s(f"backup_2026-12-0{i}_10:00:00_gx", str(i)) for i in (1, 2, 3))
    assert qua([a, b, c], [a], "gx") == [b.nome]             # base in comune e ultima non arrivata restano
    assert la([a], [a, b, c], "gx", 1) == [b.nome]           # la base in comune non si toglie mai
    vecchia = s("backup_2026-11-30_10:00:00", "0")
    assert la([c], [vecchia, a, b, c], "gx", 2) == [vecchia.nome, a.nome]
    assert la([c], [vecchia, a, b], "gx", 0) == [a.nome, b.nome]
