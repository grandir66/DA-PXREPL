"""Migrazioni, 28/12/2026: la copia cancella solo la copia fatta da quel job,
«Sposta» passa il nome del nodo, i job si modificano."""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from services import copia_segno
from services import migration_service as m

GETTONE = "ab" * 16
SEGNO = copia_segno.componi_segno(GETTONE, 100, 200)
ARCHIVIO = "/var/lib/vz/dump/dapx-migr-Ab12Cd34/vzdump-qemu-100-2026_12_28-01_00_00.vma.zst"


def _ris(ok=True, out="", err=None):
    return SimpleNamespace(success=ok, stdout=out, stderr=err if err is not None else ("" if ok else "errore"),
                           exit_code=0 if ok else 1)


class Nodi:
    """Due nodi finti: la destinazione ha una VM 200 che cambia coi comandi."""

    def __init__(self, vm=None, **guasti):
        self.vm, self.guasti, self.visti, self.letture = vm, guasti, [], 0

    async def execute(self, **k):
        c, h = k["command"], k["hostname"]
        self.visti.append((h, c))
        for pezzo, esito in self.guasti.items():
            if pezzo in c:
                return esito
        if "DAPX_LOCALE" in c:
            self.letture += 1
            if self.vm and self.vm.get("dopo") and self.letture == 2:
                self.vm.update(self.vm["dopo"])
            riga = f"DAPX_FILE /etc/pve/nodes/{self.vm.get('nodo', 'pve2')}/{self.vm.get('cartella', 'qemu-server')}/200.conf\n" if self.vm else ""
            return _ris(True, riga + "DAPX_LOCALE nodes/pve2\nDAPX_FINE\n")
        if "DAPX_CONFIG" in c:
            return _ris(True, f"status: {self.vm['stato']}\nDAPX_CONFIG\ncores: 2\n"
                              f"description: {copia_segno.codifica_note(self.vm['note'])}\n"
                              f"name: {self.vm['nome']}\nDAPX_FINE\n")
        if c.startswith("qm destroy"):
            self.vm = None
        if c.startswith("qmrestore"):
            self.vm = dict(stato="stopped", nome="web", note="note dell'originale")
        if "mktemp -d" in c:
            return _ris(True, "/var/lib/vz/dump/dapx-migr-Ab12Cd34\n")
        if c.startswith("ls -t"):
            return _ris(True, ARCHIVIO + "\n")
        if c.startswith("test -f"):
            return _ris(True, "ok\n")
        if c.startswith("df "):
            return _ris(True, "900")
        if c.startswith("pvesm status --storage"):
            return _ris(True, "Name Type Status Total\nlocal-zfs zfspool active 1 1 1 1%\n")
        if c.startswith("pvesm status"):
            return _ris(True, "local-zfs\n")
        if c.startswith("ls /sys/class/net"):
            return _ris(True, "lo\nvmbr0\nDAPX_FINE\n")
        if c == "qm config 200":
            return _ris(True, "name: web\nnet0: virtio=AA:BB:CC:DD:EE:FF,bridge=vmbr_int\n")
        return _ris(True, "status: running" if " status " in c else "10G")

    def comandi(self, inizio):
        return [c for _, c in self.visti if c.startswith(inizio)]


def _copia(monkeypatch, nodi, **extra):
    monkeypatch.setattr(m.ssh_service, "execute", nodi.execute)
    dati = dict(source_hostname="sorg", dest_hostname="dest", vm_id=100, vm_name="web", vm_type="qemu",
                dest_vm_id=200, migration_type="copy", create_snapshot=False, keep_snapshots=0, segno=SEGNO)
    dati.update(extra)
    return asyncio.run(m.migration_service.migrate_vm(**dati))


def _vm(**k):
    return {**dict(stato="stopped", nome="contabilita", note="gestionale"), **k}


def test_id_libero_copia_e_lascia_il_segno(monkeypatch):
    n = Nodi()
    e = _copia(monkeypatch, n)
    assert e["success"], e
    assert not n.comandi("qm destroy") and not n.comandi("qm stop")
    [segno] = n.comandi("qm set 200 --description")
    assert SEGNO in segno and "note dell" in segno
    assert "vmbr_int" in e["message"]


def test_vm_estranea_non_si_cancella(monkeypatch):
    n = Nodi(_vm())
    e = _copia(monkeypatch, n)
    assert not e["success"] and "200 «contabilita»" in e["message"]
    assert not n.comandi("qm destroy") and not n.comandi("vzdump")


@pytest.mark.parametrize("note", [
    copia_segno.componi_segno("cd" * 16, 100, 200),  # copia di un altro job
    copia_segno.componi_segno(GETTONE, 100, 201),    # clonata su un altro id
    copia_segno.componi_segno(GETTONE, 101, 200),    # copia di un'altra VM
    SEGNO + "9",
])
def test_segno_di_altri_non_vale(monkeypatch, note):
    n = Nodi(_vm(note=note))
    assert not _copia(monkeypatch, n)["success"]
    assert not n.comandi("qm destroy")


def test_copia_propria_si_sostituisce_dopo_il_trasferimento(monkeypatch):
    n = Nodi(_vm(nome="web", note=f"note\n\n{SEGNO}"))
    assert _copia(monkeypatch, n)["success"]
    ordine = [c.split()[0] + " " + c.split()[1] for _, c in n.visti]
    assert n.comandi("qm destroy") == ["qm destroy 200 --purge"]
    assert ordine.index("rsync -avz") < ordine.index("qm destroy") < ordine.index("qmrestore /var/tmp/" + ARCHIVIO.split("/")[-1])


@pytest.mark.parametrize("stato", ["running", "paused"])
def test_vm_non_spenta_mai_neanche_propria_o_confermata(monkeypatch, stato):
    n = Nodi(_vm(stato=stato, note=SEGNO))
    vm = asyncio.run(copia_segno.leggi_vm(lambda c: n.execute(command=c, hostname="dest"), 200, "qemu"))
    for conferma in (None, vm.impronta):
        assert not _copia(monkeypatch, n, conferma=conferma)["success"]
    assert not n.comandi("qm destroy") and not n.comandi("qm stop")


@pytest.mark.parametrize("dopo", [dict(stato="running"), dict(note="tolto il segno")])
def test_cambiata_durante_il_backup_non_si_cancella(monkeypatch, dopo):
    n = Nodi(_vm(note=SEGNO, dopo=dopo))
    assert not _copia(monkeypatch, n)["success"]
    assert n.comandi("vzdump") and not n.comandi("qm destroy") and not n.comandi("qmrestore")
    assert n.comandi("rm -f /var/tmp/") and n.comandi("rm -rf /var/lib/vz/dump/dapx-migr-")


@pytest.mark.parametrize("guasto", [
    {"DAPX_LOCALE": _ris(False)}, {"DAPX_LOCALE": _ris(True, "")},
    {"DAPX_CONFIG": _ris(False)}, {"DAPX_CONFIG": _ris(True, "status: stopped\nDAPX_CONFIG\nname: web\n")},
])
def test_lettura_fallita_ferma_tutto(monkeypatch, guasto):
    n = Nodi(_vm(note=SEGNO), **guasto)
    e = _copia(monkeypatch, n)
    assert not e["success"] and e["phase"] == "check_dest_vm"
    assert not n.comandi("qm destroy") and not n.comandi("vzdump")


def test_id_usato_altrove_nel_cluster_o_da_un_container(monkeypatch):
    for vm in (_vm(nodo="pve1", note=SEGNO), _vm(cartella="lxc", note=SEGNO)):
        n = Nodi(vm)
        assert not _copia(monkeypatch, n)["success"]
        assert not n.comandi("qm destroy")


def test_conferma_vale_solo_per_la_vm_vista(monkeypatch):
    n = Nodi(_vm())
    assert not _copia(monkeypatch, n, conferma="0" * 64)["success"]
    assert not n.comandi("qm destroy")
    vm = asyncio.run(copia_segno.leggi_vm(lambda c: n.execute(command=c, hostname="dest"), 200, "qemu"))
    assert _copia(monkeypatch, n, conferma=vm.impronta)["success"]
    assert n.comandi("qm destroy")


def test_storage_non_attivo_non_cancella(monkeypatch):
    n = Nodi(_vm(note=SEGNO), **{"pvesm status --storage": _ris(True, "Name\nlocal-zfs zfspool inactive 0\n")})
    assert not _copia(monkeypatch, n)["success"]
    assert not n.comandi("qm destroy")


def test_ripristino_fallito_dopo_la_cancellazione_tiene_l_archivio(monkeypatch):
    n = Nodi(_vm(note=SEGNO), qmrestore=_ris(False))
    e = _copia(monkeypatch, n)
    assert not e["success"] and "/var/tmp/vzdump-qemu-100" in e["message"]
    assert not n.comandi("rm -f /var/tmp/")


def test_mac_nuovi_solo_se_chiesti(monkeypatch):
    for nuovi in (False, True):
        n = Nodi()
        _copia(monkeypatch, n, nuovi_mac=nuovi)
        assert ("--unique 1" in n.comandi("qmrestore")[0]) is nuovi


# ---- Sposta

def _sposta(monkeypatch, stato="stopped", cluster=("a" * 64, "a" * 64), **extra):
    visti = []

    async def execute(**k):
        c = k["command"]
        visti.append((k["hostname"], c))
        if c.startswith("hostname"):
            i = 0 if k["hostname"] == "10.0.0.1" else 1
            return _ris(True, f"pve{i + 1}\n{cluster[i]}\n")
        return _ris(True, f"status: {stato}")

    monkeypatch.setattr(m.ssh_service, "execute", execute)
    dati = dict(source_hostname="10.0.0.1", dest_hostname="10.0.0.2", vm_id=100, vm_name="web",
                vm_type="qemu", migration_type="move")
    dati.update(extra)
    return asyncio.run(m.migration_service.migrate_vm(**dati)), [c for _, c in visti if " migrate " in c]


def test_sposta_passa_il_nome_del_nodo(monkeypatch):
    e, comandi = _sposta(monkeypatch)
    assert e["success"] and comandi == ["qm migrate 100 pve2"]


def test_sposta_accesa_con_storage(monkeypatch):
    _, comandi = _sposta(monkeypatch, "running", hw_config={"storage": {"tutti": "local-zfs"}})
    assert comandi == ["qm migrate 100 pve2 --online 1 --with-local-disks 1 --targetstorage local-zfs"]


def test_sposta_container(monkeypatch):
    _, comandi = _sposta(monkeypatch, vm_type="lxc", hw_config={"storage": {"tutti": "local-zfs"}})
    assert comandi == ["pct migrate 100 pve2 --target-storage local-zfs"]
    e, comandi = _sposta(monkeypatch, "running", vm_type="lxc")
    assert not e["success"] and comandi == []


@pytest.mark.parametrize("extra", [dict(cluster=("a" * 64, "b" * 64)), dict(cluster=("a" * 64, "")), dict(dest_vm_id=200)])
def test_sposta_rifiutato(monkeypatch, extra):
    e, comandi = _sposta(monkeypatch, **extra)
    assert not e["success"] and comandi == []


# ---- rotte

@pytest.fixture
def db():
    from database import Base, MigrationJob, Node
    motore = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(motore)
    s = sessionmaker(bind=motore)()
    for i in (1, 2, 3):
        s.add(Node(id=i, name=f"pve{i}", hostname=f"h{i}"))
    s.add(MigrationJob(id=1, name="j", source_node_id=1, dest_node_id=2, vm_id=100, vm_name="web", vm_type="qemu",
                       dest_vm_id=200, migration_type="copy", copia_gettone=GETTONE, schedule="0 2 * * *",
                       hw_config={"memory": 1024}))
    s.commit()
    yield s
    s.close()


def _modifica(monkeypatch, db, **campi):
    from routers import migration_jobs as r

    async def nome(nodo, vm_id):
        return f"vm{vm_id}"

    monkeypatch.setattr(r, "_nome_vm", nome)
    monkeypatch.setattr(r, "log_audit", lambda *a, **k: None)
    utente = SimpleNamespace(id=1, role="admin", allowed_nodes=None)
    return asyncio.run(r.update_migration_job(1, r.MigrationJobUpdate(**campi), SimpleNamespace(client=None), utente, db))


def test_modifica_tiene_il_segno_se_la_vm_e_la_stessa(monkeypatch, db):
    j = _modifica(monkeypatch, db, name="nuovo", schedule=None, vm_id=100, migration_type=None)
    assert (j.name, j.schedule, j.copia_gettone, j.vm_name, j.migration_type) == ("nuovo", None, GETTONE, "web", "copy")


@pytest.mark.parametrize("campi", [dict(vm_id=101), dict(dest_node_id=3), dict(source_node_id=3)])
def test_modifica_di_vm_o_nodo_azzera_il_segno(monkeypatch, db, campi):
    assert _modifica(monkeypatch, db, **campi).copia_gettone is None


def test_modifica_rifiutata(monkeypatch, db):
    from database import MigrationJob
    for campi in (dict(migration_type="move"), dict(dest_node_id=1), dict(dest_node_id=99)):
        with pytest.raises(HTTPException) as e:
            _modifica(monkeypatch, db, **campi)
        assert e.value.status_code == 400
    db.query(MigrationJob).update({"last_status": "running"})
    db.commit()
    with pytest.raises(HTTPException) as e:
        _modifica(monkeypatch, db, name="x")
    assert e.value.status_code == 409


def _avvia(monkeypatch, db, nodi):
    from routers import migration_jobs as r
    from services.ssh_service import ssh_service
    monkeypatch.setattr(ssh_service, "execute", nodi.execute)
    monkeypatch.setattr(r, "log_audit", lambda *a, **k: None)
    avviati = []
    coda = SimpleNamespace(add_task=lambda f, *a: avviati.append(a))
    utente = SimpleNamespace(id=1, role="admin", allowed_nodes=None)
    esito = asyncio.run(r.run_migration_job(1, coda, SimpleNamespace(client=None), None, utente, db))
    return esito, avviati


def test_avvio_a_mano_chiede_conferma_con_nome_e_id(monkeypatch, db):
    for note, propria in (("gestionale", False), (SEGNO, True)):
        esito, avviati = _avvia(monkeypatch, db, Nodi(_vm(note=note)))
        assert esito["requires_confirmation"] and esito["propria"] is propria and not avviati
        assert (esito["existing_vm_id"], esito["existing_vm_name"]) == (200, "contabilita")
        assert len(esito["conferma"]) == 64


def test_avvio_a_mano_rifiutato_se_accesa_o_illeggibile(monkeypatch, db):
    for nodi in (Nodi(_vm(stato="running", note=SEGNO)), Nodi(DAPX_LOCALE=_ris(False))):
        with pytest.raises(HTTPException) as e:
            _avvia(monkeypatch, db, nodi)
        assert e.value.status_code == 409


def test_corsa_a_orario_crea_il_gettone_e_non_porta_conferme(monkeypatch, db):
    import database
    from database import MigrationJob
    from routers import migration_jobs as r
    db.query(MigrationJob).update({"copia_gettone": None})
    db.commit()
    visti = []

    async def migra(**k):
        visti.append(k)
        assert (await r.execute_migration_job_task(1))["message"] == "Job già in esecuzione"
        return {"success": True, "message": "ok", "avvisi": ["bridge"]}

    async def notifica(**k):
        return None

    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=db.get_bind()))
    monkeypatch.setattr(r.migration_service, "migrate_vm", migra)
    monkeypatch.setattr(r.notification_service, "send_job_notification", notifica)
    asyncio.run(r.execute_migration_job_task(1))
    db.expire_all()
    j = db.get(MigrationJob, 1)
    assert len(visti) == 1 and visti[0]["conferma"] is None
    assert visti[0]["segno"] == copia_segno.componi_segno(j.copia_gettone, 100, 200)
    assert (j.last_status, j.last_error) == ("success", "bridge")
