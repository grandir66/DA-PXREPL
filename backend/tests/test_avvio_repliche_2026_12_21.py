"""La replica si accende? (3.61.0). Caso vero: DTS, 21/12/2026, repliche UEFI senza disco EFI."""

from types import SimpleNamespace as R
from unittest.mock import AsyncMock, patch

import pytest

from database import Node, SyncJob
from services import avvio_repliche as ar

# Le righe che escono dai nodi di DTS: una VM UEFI e la sua replica.
ORIGINALE = """=== 101
bios: ovmf
boot: order=scsi0;net0
efidisk0: ZFS:vm-101-disk-0,efitype=4m,ms-cert=2023w,pre-enrolled-keys=1,size=1M
hotplug: disk,network,usb
machine: pc-q35-10.1
numa: 1
ostype: win11
scsi0: ZFS:vm-101-disk-1,discard=on,size=120G
scsihw: virtio-scsi-single
sata0: none,media=cdrom
"""
REPLICA = ORIGINALE.replace("=== 101", "=== 9101").replace("ZFS:", "ZFS-replica:") \
    .replace("hotplug: disk,network,usb", "hotplug: disk,network,usb,memory").replace("numa: 1", "numa: 0")


@pytest.fixture(autouse=True)
def _senza_memoria():
    ar.dimentica()
    yield
    ar.dimentica()


def test_leggi_avvio_distingue_i_casi_e_non_so_non_e_si():
    r = ar.leggi_avvio(
        "9101|255|timeout: no zvol device link for 'vm-101-disk-0' found\n"
        "9102|0|avviso qualunque\n9103|assente|\n9104|lxc|\n9105|124|\nriga estranea\n")
    assert r[9101] == ("no", "timeout: no zvol device link for 'vm-101-disk-0' found")
    assert [r[i][0] for i in (9102, 9103, 9104, 9105)] == ["si", "non_registrata", "non_verificabile", "non_so"]
    assert 9999 not in r


def test_dischi_scoperti_ed_scostamenti_sul_caso_di_dts():
    o, d = ar.leggi_config(ORIGINALE)[101], ar.leggi_config(REPLICA)[9101]
    assert ar.dischi_scoperti(o, ["ZFS/vm-101-disk-1"]) == ["efidisk0"]
    assert ar.dischi_scoperti(o, ["altro-pool/vm-101-disk-1", "ZFS/vm-101-disk-0"]) == []
    assert {s["voce"] for s in ar.scostamenti(o, d)} == {"numa", "hotplug"}


def test_predefiniti_e_ordine_non_sono_scostamenti():
    assert ar.scostamenti({"numa": "0", "hotplug": "usb,disk,network"}, {"bios": "seabios", "hotplug": "1"}) == []


def test_un_disco_aggiunto_dopo_manca_nella_replica():
    s = ar.scostamenti({"scsi3": "ZFS:vm-1-disk-9,size=1G"}, {})
    assert s == [{"voce": "scsi3", "originale": "presente", "replica": "assente"}]


def test_container_cartelle_montate_e_cdrom_non_sono_dischi():
    c = {"rootfs": "z:subvol-5-disk-0,size=8G", "mp0": "/mnt/dati,mp=/dati", "ide2": "local:iso/a.iso,media=cdrom"}
    assert ar.dischi_della_config(c) == {"rootfs": "subvol-5-disk-0"}


def test_i_comandi_prendono_solo_numeri():
    with pytest.raises(ValueError):
        ar.comando_avvio(["1; rm -rf /"])


@pytest.fixture
def replica(db):
    a = Node(name="px-up", hostname="px-up", node_type="pve", is_active=True)
    b = Node(name="px-04", hostname="px-04", node_type="pve", is_active=True)
    db.add_all([a, b]); db.commit()
    j = SyncJob(name="VM-101 scsi0", source_node_id=a.id, dest_node_id=b.id, source_dataset="ZFS/vm-101-disk-1",
                dest_dataset="ZFS/replica/vm-101-disk-1", vm_id=101, dest_vm_id=9101, vm_type="qemu", vm_name="srv-prova",
                vm_group_id="g1", disk_name="scsi0", register_vm=True, is_active=True, keep_snapshots=3,
                schedule="0 19 * * *", last_status="success", run_count=40, source_storage="ZFS", dest_storage="ZFS-replica")
    db.add(j); db.commit()
    return j.id


def _nodi_finti(esito="255|no zvol device link", c_e=True):
    async def esegui(hostname, command, **k):
        if "qm showcmd" in command:
            return R(success=True, stdout=f"9101|{esito}\n", stderr="", exit_code=0)
        if "/etc/pve/nodes" in command:
            return R(success=True, stdout=REPLICA if "9101" in command else ORIGINALE, stderr="", exit_code=0)
        if command.startswith("zfs list"):
            return R(success=c_e, stdout="", stderr="", exit_code=0 if c_e else 1)
        return R(success=False, stdout="", stderr="", exit_code=255)
    return patch("services.ssh_service.ssh_service.execute", AsyncMock(side_effect=esegui))


def _dischi(efi="ZFS/vm-101-disk-0"):
    return patch("services.proxmox_service.proxmox_service.get_vm_disks_with_size", AsyncMock(return_value=[
        {"disk_name": "efidisk0", "storage": "ZFS", "volume": "vm-101-disk-0", "dataset": efi, "replicable": True},
        {"disk_name": "scsi0", "storage": "ZFS", "volume": "vm-101-disk-1", "dataset": "ZFS/vm-101-disk-1", "replicable": True},
        {"disk_name": "sata0", "storage": "none", "volume": "none", "dataset": None, "replicable": False}]))


def test_la_rotta_dice_che_non_parte_e_perche(client, auth_headers, replica):
    with _nodi_finti():
        r = client.get("/api/sync-jobs/avvio/repliche", headers=auth_headers)
    assert r.status_code == 200, r.text
    x = r.json()[0]
    assert (x["avvio"], x["dischi_scoperti"], x["nodo"]) == ("no", ["efidisk0"], "px-04")
    assert "NON PUÒ PARTIRE" in ar.frase(x) and "efidisk0" in ar.frase(x)


def test_nodo_muto_o_corsa_in_atto_non_gridano_al_guasto(client, auth_headers, db, replica):
    muto = AsyncMock(return_value=R(success=False, stdout="", stderr="", exit_code=255))
    with patch("services.ssh_service.ssh_service.execute", muto):
        x = client.get("/api/sync-jobs/avvio/repliche", headers=auth_headers).json()[0]
    assert x["avvio"] == "non_so" and not ar.serve_avviso(x)
    ar.dimentica()
    db.get(SyncJob, replica).last_status = "running"; db.commit()
    with _nodi_finti():
        assert client.get("/api/sync-jobs/avvio/repliche", headers=auth_headers).json()[0]["avvio"] == "non_so"


def test_aggiungi_dischi_eredita_dal_gemello_e_non_si_ripete(client, auth_headers, db, replica):
    with _nodi_finti(c_e=True), _dischi():
        r = client.post("/api/sync-jobs/vm-group/g1/aggiungi-dischi", headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json() == {"aggiunti": ["efidisk0"], "non_zfs": []}
        assert client.post("/api/sync-jobs/vm-group/g1/aggiungi-dischi", headers=auth_headers).json()["aggiunti"] == []
    db.expire_all()
    vecchio, nuovo = db.query(SyncJob).order_by(SyncJob.id).all()
    assert (nuovo.source_dataset, nuovo.dest_dataset) == ("ZFS/vm-101-disk-0", "ZFS/replica/vm-101-disk-0")
    assert (nuovo.vm_group_id, nuovo.schedule, nuovo.keep_snapshots, nuovo.dest_vm_id) == ("g1", "0 19 * * *", 3, 9101)
    assert (nuovo.last_status, nuovo.run_count or 0) == (None, 0)
    # il volume copiato a mano si rifà da solo, e solo quello
    assert nuovo.richiede_replica_completa and nuovo.da_riallineare
    assert not vecchio.richiede_replica_completa and not vecchio.da_riallineare


def test_senza_volume_di_la_niente_replica_completa(client, auth_headers, db, replica):
    with _nodi_finti(c_e=False), _dischi():
        client.post("/api/sync-jobs/vm-group/g1/aggiungi-dischi", headers=auth_headers)
    db.expire_all()
    assert not db.query(SyncJob).filter(SyncJob.disk_name == "efidisk0").one().richiede_replica_completa


def test_efi_non_su_zfs_si_dice_e_non_crea_job(client, auth_headers, db, replica):
    with _nodi_finti(), _dischi(efi=None):
        r = client.post("/api/sync-jobs/vm-group/g1/aggiungi-dischi", headers=auth_headers)
    assert r.json() == {"aggiunti": [], "non_zfs": ["efidisk0"]} and db.query(SyncJob).count() == 1


def test_chi_solo_guarda_non_aggiunge(client, viewer_token, replica):
    r = client.post("/api/sync-jobs/vm-group/g1/aggiungi-dischi", headers={"Authorization": f"Bearer {viewer_token}"})
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_il_lettore_dei_dischi_vede_efi_e_tpm_e_scarta_lvm():
    from services.proxmox_service import proxmox_service
    config = ("efidisk0: ZFS:vm-101-disk-0,efitype=4m,size=1M\nscsi0: ZFS:vm-101-disk-1,size=120G\n"
              "tpmstate0: local-lvm:vm-101-disk-2,size=4M,version=v2.0\n")

    async def esegui(hostname, command, **k):
        if "pvesm path local-lvm" in command:
            return R(success=True, stdout="/dev/pve/vm-101-disk-2\n", stderr="", exit_code=0)
        if "pvesm path" in command:
            return R(success=True, stdout="/dev/zvol/ZFS/" + command.split(":")[1].split()[0] + "\n", stderr="", exit_code=0)
        return R(success=True, stdout="1048576\n", stderr="", exit_code=0)

    with patch.object(proxmox_service, "get_vm_config", AsyncMock(return_value=(True, config))), \
            patch("services.proxmox_service.ssh_service.execute", AsyncMock(side_effect=esegui)):
        d = {x["disk_name"]: x["dataset"] for x in await proxmox_service.get_vm_disks_with_size("px", 101)}
    assert d == {"efidisk0": "ZFS/vm-101-disk-0", "scsi0": "ZFS/vm-101-disk-1", "tpmstate0": None}


@pytest.mark.asyncio
async def test_avviso_ogni_giorno_solo_se_non_parte(db, replica, monkeypatch):
    from services import scheduler as sch
    invio = AsyncMock(return_value={"sent": True})
    monkeypatch.setattr(sch.notification_service, "send_job_notification", invio)
    monkeypatch.setattr(sch, "SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)
    s = sch.scheduler_service

    async def giro():
        s._last_avvio_check = None
        await s._check_avvio_repliche()

    def invecchia():
        from database import SystemConfig
        from datetime import datetime, timedelta
        c = db.query(SystemConfig).filter(SystemConfig.key == "avvio_repliche_last_alert").one()
        c.value = (datetime.utcnow() - timedelta(hours=25)).isoformat() + "|" + c.value.partition("|")[2]
        db.commit()

    with _nodi_finti():
        await giro(); await giro()
        assert invio.await_count == 1
        invecchia(); await giro()
        assert invio.await_count == 2            # non parte: si ripete dopo un giorno
    with _nodi_finti(esito="0|"):
        await giro()
        assert invio.await_count == 3            # cambiato: parte, ma un disco resta scoperto
        invecchia(); await giro()
        assert invio.await_count == 3            # può essere una scelta: una volta sola
