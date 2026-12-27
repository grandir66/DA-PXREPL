"""Registrazione della replica: EFI su uno storage suo, reti diverse che si fondono.

Due rilievi del 21/12/2026: `register_vm` cambiava il nome di un solo storage nel
`.conf`; la replica del firewall aveva le schede esterne sulla rete interna."""
import asyncio
from unittest.mock import AsyncMock, patch

from database import Node, SyncJob
from services import avvio_repliche as ar
from services.proxmox_service import prepara_config_replica, proxmox_service
from services.ssh_service import SSHResult
from services.sync_job_execution import dischi_del_gruppo

CONF = """bios: ovmf
efidisk0: SSD:vm-101-disk-1,efitype=4m,size=1M
name: PROVA
net0: virtio=BC:24:11:00:00:01,bridge=vmbr0,tag=5
net1: virtio=BC:24:11:00:00:02,bridge=vmbr_ext
scsi0: ZFS:vm-101-disk-0,size=10G
scsi1: ZFS:vm-101-disk-10,size=10G
"""


def test_ogni_disco_va_sullo_storage_del_suo_job():
    conf, _ = prepara_config_replica(
        CONF, vmid=9101, source_storage="ZFS", effective_dest_storage="REPL",
        storage_dei_volumi={"vm-101-disk-0": "REPL", "vm-101-disk-1": "REPL-SSD"})
    assert "efidisk0: REPL-SSD:vm-101-disk-1,efitype=4m" in conf
    assert "scsi0: REPL:vm-101-disk-0,size" in conf and "scsi1: REPL:vm-101-disk-10,size" in conf


def test_registrazione_dai_job_del_gruppo(db):
    n = Node(name="A", hostname="a.x"); m = Node(name="B", hostname="b.x")
    db.add_all([n, m]); db.commit()
    for vol, st in (("ZFS/vm-101-disk-0", "ZFS"), ("ssd/vm-101-disk-1", "SSD")):
        db.add(SyncJob(name=vol, source_node_id=n.id, dest_node_id=m.id, source_dataset=vol, vm_id=101,
                       dest_dataset="tank/replica/" + vol.split("/")[1], source_storage=st, dest_storage="REPL",
                       vm_group_id="g"))
    db.commit()
    job = db.query(SyncJob).first()
    scritti = []

    async def ssh(hostname, command, **kw):
        if "VMCONF_EOF" in command:
            scritti.append(command)
        fatto = bool(scritti)
        return SSHResult(success=fatto or "status" not in command, stdout="1", stderr="", exit_code=0)

    with patch("services.proxmox_service.ssh_service.execute", AsyncMock(side_effect=ssh)), \
         patch.object(proxmox_service, "ensure_zfs_storage", AsyncMock(return_value=(True, ""))) as crea, \
         patch("services.proxmox_service.ensure_vm_replication_tag", AsyncMock(return_value=(True, ""))):
        ok, msg, _ = asyncio.run(proxmox_service.register_vm(
            hostname="b.x", vmid=9101, config_content=CONF, source_storage="ZFS", dest_storage="REPL",
            dest_zfs_pool="tank/replica", dischi_replicati=dischi_del_gruppo(db, job)))
    assert ok, msg
    atteso = proxmox_service.derive_zfs_storage_name("REPL", "tank/replica")
    assert f"efidisk0: {atteso}:vm-101-disk-1" in scritti[0] and f"scsi0: {atteso}:vm-101-disk-0" in scritti[0]
    assert crea.await_count == 1  # stesso dataset padre: uno storage solo


def test_reti_diverse_sullo_stesso_bridge_si_dicono():
    conf, avvisi = prepara_config_replica(CONF, vmid=9101, dest_bridge="vmbr0")
    assert "net1: virtio=BC:24:11:00:00:02,bridge=vmbr0" in conf  # comportamento di sempre, ma detto
    assert any("net1 era su vmbr_ext" in a for a in avvisi)
    _, zitto = prepara_config_replica(CONF.replace("vmbr_ext", "vmbr0"), vmid=9101, dest_bridge="vmbr1")
    assert not any("reti diverse" in a for a in zitto)


def test_il_controllo_periodico_vede_le_reti_fuse():
    def reti(*b):
        return {f"net{i}": f"virtio=AA,bridge={x}" for i, x in enumerate(b)}
    assert ar.scostamenti(reti("vmbr0", "ext", "ext"), reti("vmbr0", "vmbr0", "vmbr0")) == [
        {"voce": "net1", "originale": "ext", "replica": "vmbr0"},
        {"voce": "net2", "originale": "ext", "replica": "vmbr0"}]
    assert ar.scostamenti(reti("vmbr1", "ext"), reti("vmbr0", "vmbr9")) == []  # nomi diversi, reti ancora separate
    assert ar.scostamenti(reti("vmbr1", "vmbr1"), reti("vmbr0", "vmbr0")) == []
    assert "net[0-9]+" in ar.comando_config([101])
