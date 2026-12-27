"""Sanoid e snapshot Proxmox sugli stessi dischi: cosa si può toccare e cosa no."""

import re
import subprocess

import pytest

from services import diagnosi_snapshot, sanoid_config_service as scs
from services.proxmox_service import proxmox_service
from services.snapshot_vm_zfs import nomi_da_config, piu_recenti
from services.ssh_service import SSHResult, ssh_service

D0, D1 = "rpool/data/vm-100-disk-0", "rpool/data/vm-100-disk-1"
CONF = "name: web01\nscsi0: local-zfs:vm-100-disk-0\nparent: autogiorno_20261226_010000\n\n[PENDING]\ncores: 2\n\n[autogiorno_20261226_010000]\nscsi0: local-zfs:vm-100-disk-0\nsnaptime: 1\n"
PVE = "autogiorno_20261226_010000"
VECCHIO = "autosnap_2026-12-25_00:00:01_daily"
NUOVO = "autosnap_2026-12-27_00:00:01_daily"
SANOID = "[template_production]\n    hourly = 24\n    daily = 14\n\n# scritta a mano\n[rpool/data/vm-200-disk-0]\n    use_template = production\n"


def ok(t=""):
    return SSHResult(success=True, stdout=t, stderr="", exit_code=0)


def ko(t="connessione persa", c=255):
    return SSHResult(success=False, stdout="", stderr=t, exit_code=c)


@pytest.fixture
def nodo(monkeypatch):
    """Nodo finto: `risposte` prima, poi i valori normali. Tiene i comandi."""
    comandi, risposte = [], []

    async def esegui(*a, **k):
        c = k.get("command") or a[1]
        comandi.append(c)
        for modello, r in risposte:
            if re.search(modello, c):
                return r
        if "qemu-server/100.conf" in c:
            return ok(CONF)
        if "name,creation,used" in c:
            disco = c.split()[-1]
            return ok("".join(f"{disco}@{n}\t{1000 + i}\t0\n" for i, n in enumerate([VECCHIO, "syncoid_x", PVE, NUOVO])))
        if "test ! -e" in c:
            return ok(SANOID)
        if "qm status" in c:
            return ok("status: stopped\n")
        return ok()

    async def dischi(*a, **k):
        return [D0, D1]

    monkeypatch.setattr(ssh_service, "execute", esegui)
    monkeypatch.setattr(proxmox_service, "find_vm_dataset", dischi)
    return type("N", (), {"comandi": comandi, "risposte": risposte,
                          "con": lambda self, p: [c for c in comandi if p in c]})()


def _elimina(client, h, n, nome):
    return client.request("DELETE", f"/api/vms/node/{n.id}/vm/100/zfs-snapshots", headers=h, json={"snapshot_name": nome})


def _torna(client, h, n, nome):
    return client.post(f"/api/vms/node/{n.id}/vm/100/zfs-restore", headers=h, json={"snapshot_name": nome, "action": "rollback"})


# ---- causa 1: lo snapshot Proxmox tolto dal solo disco

def test_uno_snapshot_proxmox_non_si_toglie_dal_disco(client, auth_headers, sample_node, nodo):
    assert _elimina(client, auth_headers, sample_node, PVE).status_code == 409
    assert nodo.con("zfs destroy") == []


def test_senza_la_configurazione_della_vm_non_si_toglie_niente(client, auth_headers, sample_node, nodo):
    nodo.risposte.append((r"100\.conf", ko()))
    assert _elimina(client, auth_headers, sample_node, NUOVO).status_code == 409
    assert _torna(client, auth_headers, sample_node, NUOVO).status_code == 409
    assert nodo.con("zfs destroy") == [] and nodo.con("zfs rollback") == []


def test_uno_di_sanoid_si_toglie_da_tutti_i_dischi(client, auth_headers, sample_node, nodo):
    assert _elimina(client, auth_headers, sample_node, NUOVO).status_code == 200
    assert nodo.con("zfs destroy") == [f"zfs destroy '{D0}@{NUOVO}'", f"zfs destroy '{D1}@{NUOVO}'"] or \
        nodo.con("zfs destroy") == [f"zfs destroy {D0}@{NUOVO}", f"zfs destroy {D1}@{NUOVO}"]


def test_tutti_non_comprende_proxmox_ne_la_base_della_replica(client, auth_headers, sample_node, nodo):
    assert _elimina(client, auth_headers, sample_node, "all").status_code == 200
    tolti = " ".join(nodo.con("zfs destroy"))
    assert VECCHIO in tolti and NUOVO in tolti
    assert PVE not in tolti and "syncoid_x" not in tolti


def test_una_cancellazione_fallita_si_dice(client, auth_headers, sample_node, nodo):
    nodo.risposte.append((r"zfs destroy", ko("dataset is busy", 1)))
    r = _elimina(client, auth_headers, sample_node, NUOVO)
    assert r.status_code == 500 and "busy" in r.text


def test_rotta_per_dataset_vuole_uno_snapshot(client, auth_headers, sample_node, nodo):
    r = client.delete(f"/api/snapshots/node/{sample_node.id}", headers=auth_headers, params={"full_name": D0})
    assert r.status_code == 400 and nodo.con("zfs destroy") == []


# ---- causa 2: rollback e snapshot più recenti

def test_il_rollback_zfs_non_cancella_quelli_di_proxmox(client, auth_headers, sample_node, nodo):
    r = _torna(client, auth_headers, sample_node, VECCHIO)
    assert r.status_code == 409 and PVE in r.text
    assert nodo.con("zfs rollback") == []


def test_il_rollback_zfs_senza_proxmox_dopo_passa(client, auth_headers, sample_node, nodo):
    assert _torna(client, auth_headers, sample_node, PVE).status_code == 200
    assert len(nodo.con("zfs rollback -r")) == 2


def test_il_rifiuto_di_proxmox_dice_chi_blocca(client, auth_headers, sample_node, nodo):
    nodo.risposte.append((r"qm rollback", ko("not most recent snapshot", 1)))
    r = client.post(f"/api/vms/node/{sample_node.id}/vm/100/snapshot/{PVE}/rollback", headers=auth_headers)
    assert r.status_code == 409 and NUOVO in r.text and "most recent" in r.text


def test_ordine_e_nomi():
    assert nomi_da_config(CONF) == {PVE}
    assert piu_recenti([{"nome": "a"}, {"nome": "b"}], "a") == ["b"]
    assert piu_recenti([{"nome": "a"}], "z") == []


# ---- le regole di Sanoid

REGOLA = {"enable": True, "template": "production", "autosnap": True, "autoprune": True,
          "hourly": 0, "daily": 7, "weekly": 0, "monthly": 0, "yearly": 0}


def _salva(client, h, n, **cambi):
    return client.post(f"/api/vms/node/{n.id}/vm/100/sanoid-config", headers=h, json={**REGOLA, **cambi})


def test_file_non_letto_non_si_riscrive(client, auth_headers, sample_node, nodo):
    nodo.risposte.append((r"test ! -e", ko()))
    assert _salva(client, auth_headers, sample_node).status_code == 502
    assert nodo.con("mktemp") == []
    r = client.get(f"/api/vms/node/{sample_node.id}/vm/100/sanoid-config", headers=auth_headers)
    assert r.status_code == 502


def test_conservazione_a_zero_si_rifiuta(client, auth_headers, sample_node, nodo):
    assert _salva(client, auth_headers, sample_node, daily=0).status_code == 400
    assert nodo.con("mktemp") == []


def test_due_dischi_una_scrittura_e_le_altre_regole_restano(client, auth_headers, sample_node, nodo):
    assert _salva(client, auth_headers, sample_node).status_code == 200
    (scrittura,) = nodo.con("mktemp")
    for pezzo in (f"[{D0}]", f"[{D1}]", "[rpool/data/vm-200-disk-0]", "# scritta a mano", "[template_production]"):
        assert pezzo in scrittura


def test_scrittura_rifiutata_non_e_salvata(client, auth_headers, sample_node, nodo):
    nodo.risposte.append((r"mktemp", ko("disco pieno", 1)))
    assert _salva(client, auth_headers, sample_node).status_code == 502


def test_i_valori_mancanti_vengono_dal_modello():
    v = scs.valori_effettivi(SANOID, "rpool/data/vm-200-disk-0")
    assert (v["hourly"], v["daily"], v["monthly"]) == (24, 14, 6)
    assert v["autosnap"] and v["autoprune"]
    assert scs.valori_effettivi(SANOID, D0) is None


def test_le_voci_a_mano_sopravvivono():
    testo = scs.metti_regola("[a/b]\nrecursive = yes\ndaily = 1\n[c]\ndaily = 2\n", "a/b", {"daily": 5})
    s = scs.sezioni(testo)
    assert s["a/b"]["recursive"] == "yes" and s["a/b"]["daily"] == "5" and s["c"] == {"daily": "2"}
    assert scs.regola_superiore(testo, "a/b/vm-1-disk-0") == "a/b"


def test_la_scrittura_vera_tiene_la_copia_di_prima(tmp_path, monkeypatch):
    f = tmp_path / "sanoid.conf"
    f.write_text("prima\n")
    monkeypatch.setattr(scs, "SANOID_CONF_PATH", str(f))
    comando = scs.comando_scrittura("dopo 'x' $HOME\n").replace("mkdir -p /etc/sanoid; ", "")
    subprocess.run(["bash", "-c", comando], check=True)
    assert f.read_text() == "dopo 'x' $HOME\n"
    assert (tmp_path / "sanoid.conf.dapx-prima").read_text() == "prima\n"
    assert len(list(tmp_path.iterdir())) == 2


def test_applica_tutto_il_nodo_non_perde_regole(client, auth_headers, sample_node, nodo):
    r = client.post(f"/api/snapshots/node/{sample_node.id}/apply-config", headers=auth_headers)
    assert r.status_code == 409 and "vm-200-disk-0" in r.text
    assert nodo.con("mktemp") == []


# ---- la lettura che dice quale causa è vera

def _uscita(zfs):
    p = "/etc/pve/qemu-server/100.conf:"
    conf = "".join(p + r + "\n" for r in ["name: web01", "scsi0: local-zfs:vm-100-disk-0,size=1G", f"[{PVE}]", "scsi0: local-zfs:vm-100-disk-0,size=1G"])
    return (f"@@CONF\n{conf}@@STORAGE\nzfspool: local-zfs\n\tpool rpool/data\n\ndir: local\n\tpath /x\n"
            f"@@SANOID\n[{D0}]\ndaily = 7\n\n@@ZFS\n" + "".join(f"{D0}@{n}\t1\n" for n in zfs) + "@@FINE\n")


def test_diagnosi():
    pulita = diagnosi_snapshot.analizza(_uscita([PVE]))
    assert pulita["conteggi"]["voci_senza_disco"] == 0 and pulita["conteggi"]["ritorno_bloccato"] == 0
    assert pulita["conteggi"]["doppia_conservazione"] == 1
    bloccata = diagnosi_snapshot.analizza(_uscita([PVE, NUOVO, "__replicate_100-0_1__"]))
    assert bloccata["vm"][0]["ritorno_bloccato"] == [{"snapshot": PVE, "piu_recenti": 1}]
    assert bloccata["vm"][0]["nome"] == "web01"
    orfana = diagnosi_snapshot.analizza(_uscita([NUOVO]))
    assert orfana["vm"][0]["voci_senza_disco"] == [{"snapshot": PVE, "dischi": [D0]}]
    with pytest.raises(ValueError):
        diagnosi_snapshot.analizza("@@CONF\n")


def test_la_diagnosi_legge_soltanto():
    assert not re.search(r"zfs (destroy|rollback|snapshot)|\brm\b|\bmv\b|[^2]>(?!&)", diagnosi_snapshot.COMANDO)
