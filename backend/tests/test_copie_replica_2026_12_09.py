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
    "ZFS/replica/vm-103-disk-0@syncoid_DTS-PX-UP_2026-12-08:18:00:41-GMT01:00\t1796749241\t0\n"
    "ZFS/replica/vm-103-disk-0@backup_2026-12-07_17:05:00\t1796663100\t1048576\n"
    "ZFS/replica/vm-103-disk-0@backup_2026-12-08_17:05:02\t1796749502\t2097152\n"
    "riga rotta\n"
)

CONF = """#dapx-replica di VM 103 da px-up | smbios1 originale%3A uuid=aaaaaaaa-0000-0000-0000-000000000001
boot: order=scsi0
name: 3CX-V20-replica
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
        CONF, nuovo_nome="prova-3cx", volumi={"vm-103-disk-0": "vm-9903-disk-0"},
        rete_staccata=True, origine="prova",
    )
    assert "scsi0: ZFS-replica:vm-9903-disk-0,size=40G" in conf
    assert tolti == ["scsi1"] and "vm-103-disk-1" not in conf      # disco non clonato: via
    assert "ide2: none,media=cdrom" in conf
    assert "link_down=1" in conf and "name: prova-3cx" in conf and "onboot: 0" in conf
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
