"""Replica via PBS (3.53.0): applicatore e mappatura.

Le prove su indici veri stanno in scripts/prove/replica-pbs/PROVA.md (VM 113 e VM 422, 13/12/2026);
qui si prova la logica pura con indici costruiti nel formato vero (.fidx, intestazione 4096 byte).
"""
import hashlib
import os
import struct

import pytest

from services.replica_pbs import applicatore as ap
from services.replica_pbs import esecuzione as rp

CHUNK = 4096  # blocchi piccoli per la prova: il formato è lo stesso dei 4 MiB veri


def _indice(dati: bytes, chunk: int = CHUNK) -> bytes:
    n = (len(dati) + chunk - 1) // chunk
    testa = bytearray(ap.INTESTAZIONE)
    testa[:8] = ap.MAGIC
    struct.pack_into("<QQ", testa, 8 + 16 + 8 + 32, len(dati), chunk)
    impronte = b"".join(hashlib.sha256(dati[i * chunk:(i + 1) * chunk]).digest() for i in range(n))
    return bytes(testa) + impronte


def test_blocchi_cambiati_solo_quelli_diversi():
    vecchio = os.urandom(CHUNK * 5 + 100)
    nuovo = bytearray(vecchio)
    nuovo[CHUNK * 2 + 7] ^= 0xFF
    nuovo[-1] ^= 0xFF
    a, b = ap.Indice(_indice(vecchio)), ap.Indice(_indice(bytes(nuovo)))
    assert ap.blocchi_cambiati(a, b) == [2, 5]


def test_disco_cresciuto_riscrive_coda_e_blocchi_nuovi():
    vecchio = os.urandom(CHUNK * 3 + 10)
    nuovo = vecchio + os.urandom(CHUNK * 2)
    a, b = ap.Indice(_indice(vecchio)), ap.Indice(_indice(nuovo))
    # blocco 3 (parziale prima) cambia comunque; 4 e 5 sono nuovi
    assert ap.blocchi_cambiati(a, b) == [3, 4, 5]


def test_disco_rimpicciolito_rifiutato():
    a = ap.Indice(_indice(os.urandom(CHUNK * 3)))
    b = ap.Indice(_indice(os.urandom(CHUNK * 2)))
    with pytest.raises(ap.Errore, match="più piccolo"):
        ap.blocchi_cambiati(a, b)


def test_indice_tronco_rifiutato():
    dati = _indice(os.urandom(CHUNK * 3))
    with pytest.raises(ap.Errore):
        ap.Indice(dati[:-5])
    with pytest.raises(ap.Errore, match="magic"):
        ap.Indice(b"x" * len(dati))


def test_leggi_storage(tmp_path):
    cfg = tmp_path / "storage.cfg"
    cfg.write_text("dir: local\n\tpath /var/lib/vz\n\npbs: dapx-rpbs-3\n\tdatastore Synology\n"
                   "\tserver 192.0.2.10\n\tnamespace dapx-replica\n\tusername backup@pbs\n"
                   "\tfingerprint aa:bb\n\tcontent backup\n\npbs: altro\n\tserver x\n")
    (tmp_path / "priv").mkdir()
    (tmp_path / "priv" / "dapx-rpbs-3.pw").write_text("segreto\n")
    st = ap.leggi_storage("dapx-rpbs-3", str(cfg), str(tmp_path / "priv"))
    assert (st["server"], st["datastore"], st["namespace"], st["password"]) == \
        ("192.0.2.10", "Synology", "dapx-replica", "segreto")
    pbs = ap.PBS(st)
    assert pbs.env()["PBS_REPOSITORY"] == "backup@pbs@192.0.2.10:Synology"
    with pytest.raises(ap.Errore):
        ap.leggi_storage("local", str(cfg), str(tmp_path / "priv"))


def test_scrivi_blocchi_su_file(tmp_path, monkeypatch):
    """La scrittura vera: legge dal «loop» (qui un file), scrive solo i blocchi cambiati, verifica le impronte."""
    vecchio = os.urandom(CHUNK * 4)
    nuovo = bytearray(vecchio)
    nuovo[CHUNK + 1] ^= 1
    sorgente = tmp_path / "loop"
    sorgente.write_bytes(bytes(nuovo))
    replica = tmp_path / "replica.raw"
    replica.write_bytes(vecchio)
    idx_n = ap.Indice(_indice(bytes(nuovo)))
    p = {"nome": "drive-scsi0.img.fidx", "chiave": "scsi0", "percorso": str(replica),
         "nuovo": idx_n, "blocchi": ap.blocchi_cambiati(ap.Indice(_indice(vecchio)), idx_n)}

    chiamate = []

    class R:  # come proxmox-backup-client vero: il dispositivo arriva su stderr
        returncode, stdout, stderr = 0, "", "Image 'x' mapped on /dev/loop7\n"

    def finto_run(cmd, **k):
        chiamate.append(cmd)
        return R()

    real_open = os.open
    monkeypatch.setattr(ap.os, "open", lambda path, *a: real_open(str(sorgente) if path == "/dev/loop7" else path, *a))
    monkeypatch.setattr(ap.subprocess, "run", finto_run)
    pbs = ap.PBS({"server": "x", "datastore": "d", "username": "u@pbs", "password": "p", "namespace": "dapx-replica"})
    ap.scrivi_blocchi(pbs, "vm/1/2026-12-13T00:00:00Z", p, str(tmp_path))
    assert replica.read_bytes() == bytes(nuovo)
    assert chiamate[0][:4] == ["proxmox-backup-client", "map", "vm/1/2026-12-13T00:00:00Z", "drive-scsi0.img"]
    assert "--ns" in chiamate[0]


def test_scrivi_blocchi_ferma_se_impronta_non_torna(tmp_path, monkeypatch):
    dati = os.urandom(CHUNK * 2)
    sorgente = tmp_path / "loop"
    sorgente.write_bytes(os.urandom(CHUNK * 2))  # contenuto diverso dall'indice
    replica = tmp_path / "replica.raw"
    replica.write_bytes(dati)
    idx = ap.Indice(_indice(dati))
    p = {"nome": "drive-scsi0.img.fidx", "chiave": "scsi0", "percorso": str(replica), "nuovo": idx, "blocchi": [0]}
    class R:
        returncode, stdout, stderr = 0, "", "mapped on /dev/loop3"

    real_open = os.open
    monkeypatch.setattr(ap.os, "open", lambda path, *a: real_open(str(sorgente) if path == "/dev/loop3" else path, *a))
    monkeypatch.setattr(ap.subprocess, "run", lambda *a, **k: R())
    pbs = ap.PBS({"server": "x", "datastore": "d", "username": "u@pbs", "password": "p"})
    with pytest.raises(ap.Errore, match="impronta"):
        ap.scrivi_blocchi(pbs, "vm/1/2026-12-13T00:00:00Z", p, str(tmp_path))
    assert replica.read_bytes() == dati  # niente scritto


def test_controlla_replica_rifiuta_vm_non_nostra(monkeypatch):
    monkeypatch.setattr(ap, "config_vm", lambda vmid: {"tags": "altro", "description": "job=7"})
    with pytest.raises(ap.Errore, match="non è la replica"):
        ap.controlla_replica(9422, 7)
    monkeypatch.setattr(ap, "config_vm", lambda vmid: {"tags": "dapx-replica-pbs", "description": "dapx-replica-pbs job=7"})
    monkeypatch.setattr(ap, "esegui", lambda cmd, **k: "status: running\n")
    with pytest.raises(ap.Errore, match="non è ferma"):
        ap.controlla_replica(9422, 7)
    monkeypatch.setattr(ap, "esegui", lambda cmd, **k: "status: stopped\n")
    assert ap.controlla_replica(9422, 7)["tags"] == "dapx-replica-pbs"


def test_rimappa_rete():
    v = "virtio=BC:24:11:00:00:01,bridge=vmbr_int,firewall=1,tag=30"
    assert rp.rimappa_rete(v, "vmbr0", 20, True) == "virtio=BC:24:11:00:00:01,firewall=1,bridge=vmbr0,tag=20,link_down=1"
    assert rp.rimappa_rete(v, None, None, False) == "virtio=BC:24:11:00:00:01,bridge=vmbr_int,firewall=1,tag=30"
    assert rp.rimappa_rete(v + ",link_down=1", None, None, False).endswith("tag=30")
    with pytest.raises(rp.ErroreGiro):
        rp.rimappa_rete(v, "vmbr0;rm -rf /", None, True)
    with pytest.raises(rp.ErroreGiro):
        rp.rimappa_rete(v, None, 5000, True)


def test_snapshot_da_output():
    out = ("INFO: creating Proxmox Backup Server archive 'vm/422/2026-12-13T16:30:39Z'\n"
           "INFO: vm/4220/2026-12-14T00:00:00Z altro\n")
    assert rp.snapshot_da_output(out, 422) == "vm/422/2026-12-13T16:30:39Z"
    assert rp.snapshot_da_output("niente", 422) is None


def test_esito_applicatore_e_comando():
    assert rp.esito_applicatore('rumore\nRISULTATO {"ok": true, "dischi": []}\n') == {"ok": True, "dischi": []}
    assert rp.esito_applicatore("Traceback")["ok"] is False
    cmd = rp.comando_applicatore("giro", {"vmid": 1})
    assert "base64 -d" in cmd and cmd.endswith(cmd.split()[-1]) and "python3 /var/lib/dapx-replica-pbs/applicatore.py giro" in cmd


def test_rotte_registrate_e_creazione(client, db, admin_token):
    """Le rotte esistono e una creazione con due VM fa due job dello stesso gruppo."""
    from database import Node
    import main

    main.app.openapi_schema = None
    percorsi = set(main.app.openapi()["paths"])
    assert {"/api/replica-pbs", "/api/replica-pbs/{job_id}/run", "/api/replica-pbs/{job_id}/prova"} <= percorsi
    src = Node(name="rp-src", hostname="192.0.2.1", node_type="pve")
    dst = Node(name="rp-dst", hostname="192.0.2.2", node_type="pve")
    pbs = Node(name="rp-pbs", hostname="192.0.2.3", node_type="pbs", pbs_datastore="ds")
    db.add_all([src, dst, pbs])
    db.commit()
    h = {"Authorization": f"Bearer {admin_token}"}
    corpo = {"nome": "DR prova", "source_node_id": src.id, "dest_node_id": dst.id, "pbs_node_id": pbs.id,
             "dest_storage": "local-zfs", "vms": [
                 {"vm_id": 101, "dest_vm_id": 9101, "reti": {"net0": {"bridge": "vmbr0", "vlan": 20}}},
                 {"vm_id": 102, "dest_vm_id": 9102, "dischi_storage": {"scsi1": "lento"}}]}
    r = client.post("/api/replica-pbs", json=corpo, headers=h)
    assert r.status_code == 200, r.text
    assert [j["gruppo"] for j in r.json()] == ["DR prova", "DR prova"]
    # stesso id di destinazione: rifiutato
    assert client.post("/api/replica-pbs", json={**corpo, "vms": [{"vm_id": 103, "dest_vm_id": 9101}]},
                       headers=h).status_code == 400
    # PBS che non è un PBS: rifiutato
    assert client.post("/api/replica-pbs", json={**corpo, "pbs_node_id": src.id,
                       "vms": [{"vm_id": 104, "dest_vm_id": 9104}]}, headers=h).status_code == 400
    # storage con caratteri strani: rifiutato
    assert client.post("/api/replica-pbs", json={**corpo, "dest_storage": "x; rm",
                       "vms": [{"vm_id": 105, "dest_vm_id": 9105}]}, headers=h).status_code in (400, 422)
    assert {j["dest_vm_id"] for j in client.get("/api/replica-pbs", headers=h).json()} == {9101, 9102}
    # senza accesso: niente
    assert client.get("/api/replica-pbs").status_code in (401, 403)


def test_replica_del_job_e_ripristino_interrotto():
    """13/12, Domarc: un riavvio del servizio a metà di qmrestore ha lasciato la VM 20334 col solo `lock: create`,
    e ogni giro dopo falliva con «esiste già e non è di questo job»."""
    class J:
        id, vm_id = 1, 334
    buona = "tags: dapx-replica-pbs\ndescription: dapx-replica-pbs job=1 sorgente=vm/334 x\n"
    assert rp.replica_del_job(buona, J)
    assert not rp.replica_del_job(buona.replace("job=1 ", "job=12 "), J)
    assert not rp.replica_del_job(buona.replace("vm/334", "vm/3340"), J)
    assert not rp.replica_del_job("tags: altro\ndescription: dapx-replica-pbs job=1 sorgente=vm/334\n", J)
    assert rp.ripristino_interrotto("lock: create\n", "20334\n", 20334)
    assert not rp.ripristino_interrotto("lock: create\n", "", 20334)          # senza segno: non è nostra
    assert not rp.ripristino_interrotto("lock: create\n", "20335", 20334)
    assert not rp.ripristino_interrotto("name: altra\nlock: backup\n", "20334", 20334)


def test_backup_senza_vm_non_e_riuscito_e_il_job_segue_la_vm():
    """20/12/2026: VM spostate da Riccardo, vzdump sul nodo vecchio non stampava niente ed usciva 0,
    il giro ripiegava sull'ultimo backup e risultava «riuscito, 0 blocchi» senza copiare niente."""
    vero = ("INFO: Starting Backup of VM 334 (qemu)\n"
            "INFO: creating Proxmox Backup Server archive 'vm/334/2026-12-20T15:34:48Z'\n"
            "INFO: Finished Backup of VM 334 (00:00:38)\n")
    assert rp.snapshot_del_backup(vero, 334) == "vm/334/2026-12-20T15:34:48Z"
    assert rp.snapshot_del_backup("", 334) is None
    assert rp.snapshot_del_backup(vero.replace("Finished", "Failed"), 334) is None
    assert rp.snapshot_del_backup(vero, 33) is None

    censiti = {"DA-PX-01": object(), "DA-PX-03": object()}
    assert rp.nodo_della_vm({334: "DA-PX-03"}, 334, "DA-PX-03", censiti) == ("DA-PX-03", None)
    assert rp.nodo_della_vm({334: "DA-PX-01"}, 334, "DA-PX-03", censiti) == ("DA-PX-01", None)
    assert rp.nodo_della_vm(None, 334, "DA-PX-03", censiti) == ("DA-PX-03", None)
    nodo, err = rp.nodo_della_vm({1: "DA-PX-01"}, 450, "DA-PX-04", censiti)
    assert nodo is None and "non è più nel cluster" in err
    nodo, err = rp.nodo_della_vm({334: "ALTRO"}, 334, "DA-PX-03", censiti)
    assert nodo is None and "non è censito" in err
