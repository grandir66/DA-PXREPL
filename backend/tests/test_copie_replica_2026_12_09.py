"""Copie della replica sulla destinazione e VM di prova (Riccardo, 09/12/2026).

Nomi nella forma vera: `backup_<data>_<ora>` coi secondi, diversi da un disco
all'altro della stessa corsa.
"""

from __future__ import annotations

from services.copie_replica import (
    config_vm_di_prova, famiglia, leggi_elenco, nome_volume_clonato,
    raggruppa_copie, riepilogo_gruppo, script_vm_di_prova,
)

ELENCO = (
    "ZFS/replica/vm-103-disk-0@syncoid_pve-a_2026-12-08:18:00:41-GMT01:00\t1796749241\t0\n"
    "ZFS/replica/vm-103-disk-0@backup_2026-12-07_17:05:00\t1796663100\t1048576\n"
    "ZFS/replica/vm-103-disk-0@backup_2026-12-08_17:05:02\t1796749502\t2097152\n"
    "riga rotta\n"
)

CONF = """#dapx-replica di VM 103 da px-up | smbios1 originale%3A uuid=aaaaaaaa-0000-0000-0000-000000000001
boot: order=scsi0
name: centralino-replica
net0: virtio=BC:24:11:AA:BB:CC,bridge=vmbr0,tag=17
onboot: 0
scsi0: ZFS-replica:vm-103-disk-0,size=40G
scsi1: ZFS-replica:vm-103-disk-1,size=100G
ide2: none,media=cdrom
smbios1: uuid=bbbbbbbb-0000-0000-0000-000000000002,manufacturer=x
vmgenid: cccccccc-0000-0000-0000-000000000003

[vecchio]
smbios1: uuid=aaaaaaaa-0000-0000-0000-000000000001
"""


def test_legge_elenco_e_famiglie():
    righe = leggi_elenco(ELENCO)
    assert [r["snapshot"] for r in righe][1:] == ["backup_2026-12-07_17:05:00", "backup_2026-12-08_17:05:02"]
    assert righe[2]["occupato"] == 2097152
    assert famiglia(righe[0]["snapshot"]) == "syncoid"
    assert famiglia("__replicate_115-0_1795539622__") == "pvesr"


def _c(ds, snap, quando):
    return {"dataset": ds, "snapshot": snap, "quando": quando, "occupato": 1}


def test_raggruppa_per_corsa_e_segna_le_parziali():
    per_disco = {
        1: [_c("p/vm-103-disk-0", "backup_a0", 100), _c("p/vm-103-disk-0", "backup_b0", 200), _c("p/vm-103-disk-0", "backup_c0", 300)],
        2: [_c("p/vm-103-disk-1", "backup_a1", 105), _c("p/vm-103-disk-1", "backup_c1", 320)],
    }
    corse = raggruppa_copie(per_disco)
    assert [c["completa"] for c in corse] == [True, False, True]
    assert [d["snapshot"] for d in corse[0]["dischi"]] == ["backup_c0", "backup_c1"]
    assert corse[0]["quando"] == 320


def test_riepilogo_conta_il_minimo_fra_i_dischi():
    r = riepilogo_gruppo(["a", "b"], {"a": [10, 20, 30], "b": [12, 22]})
    assert r == {"copie": 2, "piu_vecchia": 10, "piu_recente": 30}
    assert riepilogo_gruppo(["a"], {})["copie"] == 0


def test_config_della_vm_di_prova():
    conf, tolti = config_vm_di_prova(
        CONF, nuovo_nome="prova-centralino", volumi={"vm-103-disk-0": "vm-9903-disk-0"},
        rete_staccata=True, origine="prova",
    )
    assert "scsi0: ZFS-replica:vm-9903-disk-0,size=40G" in conf
    assert tolti == ["scsi1"] and "vm-103-disk-1" not in conf      # disco non clonato: via
    assert "ide2: none,media=cdrom" in conf
    assert "link_down=1" in conf and "name: prova-centralino" in conf and "onboot: 0" in conf
    assert "bbbbbbbb-0000" not in conf and "aaaaaaaa-0000" not in conf and "cccccccc-0000" not in conf
    assert "manufacturer=x" in conf and "[vecchio]" not in conf and "dapx-replica" not in conf


def test_script_e_nomi():
    assert nome_volume_clonato("ZFS/replica/vm-103-disk-0", 9903) == "ZFS/replica/vm-9903-disk-0"
    s = script_vm_di_prova(
        nuovo_vmid=9903,
        cloni=[("ZFS/replica/vm-103-disk-0@backup_2026-12-08_17:05:02", "ZFS/replica/vm-9903-disk-0")],
        config="name: x'; rm -rf /\n",
    )
    assert "zfs clone ZFS/replica/vm-103-disk-0@backup_2026-12-08_17:05:02 ZFS/replica/vm-9903-disk-0" in s
    assert "'\"'\"'" in s          # l'apice nella config resta dentro le virgolette
    assert s.index("nextid") < s.index("zfs clone") < s.index("9903.conf")


# ---- Tappa B (09/12/2026): nome comune ai dischi e «Riporta a questa copia»

from services.copie_replica import nome_copia_adesso, piano_riporta


def test_stesso_nome_vince_sull_ordine_di_tempo():
    # Corsa «x»: disco 1 alle 100, disco 2 alle 900 (disco grosso). Nel mezzo il
    # disco 1 ha una copia vecchio stile alle 500. Per ordine di tempo x0 si
    # accoppierebbe male; col nome comune no.
    per_disco = {
        1: [_c("p/vm-1-disk-0", "backup_x", 100), _c("p/vm-1-disk-0", "backup_solo", 500)],
        2: [_c("p/vm-1-disk-1", "backup_x", 900)],
    }
    corse = raggruppa_copie(per_disco)
    complete = [c for c in corse if c["completa"]]
    assert len(complete) == 1
    assert {d["snapshot"] for d in complete[0]["dischi"]} == {"backup_x"}
    assert [c["dischi"][0]["snapshot"] for c in corse if not c["completa"]] == ["backup_solo"]


def test_nome_copia_ha_la_forma_di_sempre():
    import re
    assert re.match(r"^backup_\d{4}-\d{2}-\d{2}_\d{2}:\d{2}:\d{2}$", nome_copia_adesso())


def _s(nome, quando, cloni=""):
    return {"snapshot": nome, "quando": quando, "cloni": cloni}


def test_piano_riporta_elenca_cosa_si_perde():
    piano = piano_riporta(
        {"p/d0": [_s("backup_a", 10), _s("syncoid_h_1", 20), _s("backup_b", 30)]},
        {"p/d0": "backup_a"},
    )
    assert piano["rifiuto"] is None
    assert piano["si_perde"] == {"p/d0": ["syncoid_h_1", "backup_b"]}
    assert piano["comandi"] == ["zfs rollback -r p/d0@backup_a"]


def test_piano_riporta_rifiuta_clone_e_copia_assente():
    con_clone = piano_riporta(
        {"p/d0": [_s("backup_a", 10), _s("backup_b", 30, "p/vm-9903-disk-0")]}, {"p/d0": "backup_a"})
    assert "p/vm-9903-disk-0" in con_clone["rifiuto"] and con_clone["comandi"] == []
    assente = piano_riporta({"p/d0": [_s("backup_b", 30)]}, {"p/d0": "backup_a"})
    assert assente["rifiuto"] and assente["comandi"] == []
    # un clone sulla copia SCELTA non blocca: il rollback non la tocca
    ok = piano_riporta({"p/d0": [_s("backup_a", 10, "p/vm-9903-disk-0"), _s("backup_b", 30)]}, {"p/d0": "backup_a"})
    assert ok["rifiuto"] is None


def test_la_corsa_della_vm_passa_lo_stesso_nome_a_ogni_disco(monkeypatch):
    """B1: il gruppo decide il nome una volta e lo dà a tutti i dischi."""
    import asyncio
    from types import SimpleNamespace
    import services.vm_group_sync_service as g
    import services.sync_job_execution as ex
    import services.sync_job_reconciliation as rec
    import database

    jobs = [SimpleNamespace(id=1, last_status="success"), SimpleNamespace(id=2, last_status="success")]

    class Q:
        def __init__(self, righe): self.righe = righe
        def filter(self, *a, **k): return self
        def order_by(self, *a, **k): return self
        def all(self): return self.righe
        def first(self): return self.righe[0]

    class DB:
        def query(self, *a): return Q(jobs)
        def close(self): pass

    nomi = []

    async def finta(job_id, utente=None, replica_completa=False, nome_copia=None):
        nomi.append(nome_copia)
        return False

    async def niente(): return None

    monkeypatch.setattr(database, "SessionLocal", lambda: DB())
    monkeypatch.setattr(ex, "execute_sync_job_task", finta)
    monkeypatch.setattr(rec, "reconcile_pending_vm_registrations", niente)
    monkeypatch.setattr(g.scheduler_service, "is_running", lambda k: False)
    monkeypatch.setattr(g.scheduler_service, "mark_running", lambda k: True)
    monkeypatch.setattr(g.scheduler_service, "mark_done", lambda k: None)
    asyncio.run(g.execute_vm_group_sync_task("gruppo", force_rerun=True))
    assert len(nomi) == 2 and nomi[0] == nomi[1] and nomi[0].startswith("backup_")
