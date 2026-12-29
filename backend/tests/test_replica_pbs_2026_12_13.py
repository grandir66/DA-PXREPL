"""Replica via PBS (3.53.0): applicatore e mappatura.

Le prove su indici veri stanno in scripts/prove/replica-pbs/PROVA.md (VM 113 e VM 422, 13/12/2026);
qui si prova la logica pura con indici costruiti nel formato vero (.fidx, intestazione 4096 byte).
"""
import json
import time
import hashlib
import os
import struct

from types import SimpleNamespace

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

    censiti = {"pve-1": object(), "pve-3": object()}
    assert rp.nodo_della_vm({334: "pve-3"}, 334, "pve-3", censiti) == ("pve-3", None)
    assert rp.nodo_della_vm({334: "pve-1"}, 334, "pve-3", censiti) == ("pve-1", None)
    assert rp.nodo_della_vm(None, 334, "pve-3", censiti) == ("pve-3", None)
    nodo, err = rp.nodo_della_vm({1: "pve-1"}, 450, "pve-4", censiti)
    assert nodo is None and "non è più nel cluster" in err
    nodo, err = rp.nodo_della_vm({334: "ALTRO"}, 334, "pve-3", censiti)
    assert nodo is None and "non è censito" in err


# ------------------------------------------------------------------ 28/12/2026

def _nodo_finto(monkeypatch, tmp_path, vecchio, nuovo, disco, lock=None):
    """Applicatore coi suoi file veri; di finto ci sono solo PBS, `qm` e il `map`."""
    stato = {"lock": lock, "map_rotto_dopo": None, "task": []}
    nome = "drive-scsi0.img.fidx"
    if not (tmp_path / nome).exists():
        (tmp_path / nome).write_bytes(_indice(vecchio))
    if not (tmp_path / "snapshot").exists():
        (tmp_path / "snapshot").write_text("vm/1/2026-12-27T10:00:00Z")
    (tmp_path / "disco").write_bytes(disco)

    class PBSFinto:
        def __init__(self, st): pass
        def file_snapshot(self, *a): return [nome]
        def scarica(self, *a): return _indice(nuovo)

    def esegui(cmd, **k):
        if cmd[:2] == ["qm", "set"]:
            assert not stato["lock"], "Proxmox rifiuta qm set su una VM bloccata"
            stato["lock"] = "backup"
        elif cmd[:2] == ["qm", "unlock"]:
            stato["lock"] = None
        elif cmd[0] == "pvesh":
            return json.dumps(stato["task"])
        return ""

    def scrivi(pbs, snap, p, sd):
        with open(p["percorso"], "r+b") as f:
            for n, i in enumerate(p["blocchi"]):
                if stato["map_rotto_dopo"] is not None and n >= stato["map_rotto_dopo"]:
                    raise ap.Errore("rete caduta")
                f.seek(i * CHUNK)
                f.write(nuovo[i * CHUNK:(i + 1) * CHUNK])

    monkeypatch.setattr(ap, "PBS", PBSFinto)
    monkeypatch.setattr(ap, "leggi_storage", lambda s: {})
    monkeypatch.setattr(ap, "controlla_replica",
                        lambda v, j: {"scsi0": "loc:disco", **({"lock": stato["lock"]} if stato["lock"] else {})})
    monkeypatch.setattr(ap, "percorso_volume", lambda v: str(tmp_path / "disco"))
    monkeypatch.setattr(ap, "esegui", esegui)
    monkeypatch.setattr(ap, "scrivi_blocchi", scrivi)
    spec = {"storage": "x", "snapshot": "vm/1/2026-12-28T10:00:00Z", "vmid": 9001, "job_id": 1,
            "stato_dir": str(tmp_path), "applica": True}
    return stato, spec


def test_giro_interrotto_il_successivo_riscrive_anche_i_blocchi_tornati_uguali(tmp_path, monkeypatch):
    """Base S0; il giro S1 scrive il blocco 1 e muore; in S2 il blocco 1 è tornato come in S0. Dal solo
    confronto S0-S2 non risulta cambiato e la replica resterebbe col blocco di S1, data per buona."""
    s0 = os.urandom(CHUNK * 4)
    s1 = bytearray(s0)
    s1[CHUNK + 1] ^= 0xFF
    s1[CHUNK * 3 + 1] ^= 0xFF
    stato, spec = _nodo_finto(monkeypatch, tmp_path, s0, bytes(s1), s0)
    stato["map_rotto_dopo"] = 1
    with pytest.raises(ap.Errore, match="bloccata"):
        ap.comando_giro(spec)
    assert stato["lock"] == "backup"
    a_meta = (tmp_path / "disco").read_bytes()
    assert a_meta != s0

    s2 = bytearray(s0)
    s2[5] ^= 0xFF
    stato, spec = _nodo_finto(monkeypatch, tmp_path, s0, bytes(s2), a_meta, lock="backup")
    assert ap.comando_giro(spec)["ok"]
    assert (tmp_path / "disco").read_bytes() == bytes(s2)
    assert stato["lock"] is None and not list(tmp_path.glob("*.pendenti"))


def test_giro_rifiutato_se_bloccata_da_altri_o_se_un_giro_scrive_ancora(tmp_path, monkeypatch):
    s0 = os.urandom(CHUNK * 2)
    s1 = os.urandom(CHUNK * 2)
    for lock, frase in (("backup", "rifare il primo giro"), ("migrate", "altra operazione")):
        _, spec = _nodo_finto(monkeypatch, tmp_path, s0, s1, s0, lock=lock)
        with pytest.raises(ap.Errore, match=frase):
            ap.comando_giro(spec)
    _, spec = _nodo_finto(monkeypatch, tmp_path, s0, s1, s0)
    with ap.prendi_blocco(str(tmp_path)):
        with pytest.raises(ap.Errore, match="sta ancora scrivendo"):
            ap.comando_giro(spec)
    assert (tmp_path / "disco").read_bytes() == s0


@pytest.mark.parametrize("stato_vm, tolta", [("status: running", False), ("", False), ("status: stopped", True)])
def test_rifare_il_primo_giro_non_cancella_una_replica_accesa(monkeypatch, stato_vm, tolta):
    import asyncio
    from types import SimpleNamespace as NS

    comandi = []
    job = NS(id=1, vm_id=334, vm_name="DA-X", dest_vm_id=20334, dest_vm_name="DA-X-replica", dest_storage="zfs")

    async def ssh(nodo, cmd, timeout=600):
        comandi.append(cmd)
        if "qm destroy" in cmd:
            raise rp.ErroreGiro("fin qui")
        if cmd.startswith("qm config"):
            return NS(success=True, stdout=f"tags: {rp.TAG}\ndescription: {rp.descrizione(job)}\n", stderr="")
        if cmd.startswith("qm status"):
            return NS(success=bool(stato_vm), stdout=stato_vm, stderr="")
        return NS(success=True, stdout="", stderr="")

    monkeypatch.setattr(rp, "_ssh", ssh)
    with pytest.raises(rp.ErroreGiro, match="fin qui" if tolta else "20334 DA-X-replica.*non risulta spenta"):
        asyncio.run(rp.fase_primo_giro(job, NS(name="dst"), "st", "vm/334/x"))
    assert any("qm destroy" in c for c in comandi) is tolta
    assert not any("qm stop" in c for c in comandi)


def test_copie_da_tenere():
    assert rp.copie_da_tenere([]) == 3
    assert rp.copie_da_tenere([None]) == 3
    assert rp.copie_da_tenere([1]) == 1
    assert rp.copie_da_tenere([1, 7, None]) == 7


def _gruppo(db, nome="DR", n=2):
    from database import Node, ReplicaPBSJob
    nodo = Node(name=f"n-{nome}", hostname="192.0.2.9", node_type="pve")
    db.add(nodo)
    db.commit()
    jobs = [ReplicaPBSJob(name=f"{nome} · vm{i}", gruppo=nome, source_node_id=nodo.id, vm_id=100 + i,
                          pbs_node_id=nodo.id, dest_node_id=nodo.id, dest_vm_id=9100 + i, dest_storage="zfs",
                          schedule=f"{i} 2 * * *", notify_mode="daily") for i in range(n)]
    db.add_all(jobs)
    db.commit()
    return jobs


def test_prenota_giro_una_volta_sola(db):
    j = _gruppo(db, "PR", 1)[0]
    assert rp.prenota_giro(db, j.id) is True
    assert rp.prenota_giro(db, j.id) is False
    assert rp.prenota_giro(db, 999999) is False


def test_modifica_gruppo(client, db, admin_token):
    h = {"Authorization": f"Bearer {admin_token}"}
    jobs = _gruppo(db)
    altro = _gruppo(db, "ALTRO", 1)[0]
    ids = [j.id for j in jobs]

    def manda(campi, i=ids):
        return client.put("/api/replica-pbs/gruppo", json={"ids": i, "campi": campi}, headers=h)

    r = manda({"notify_mode": "failure", "tieni": 7, "gruppo": "DR nuovo"})
    assert r.status_code == 200, r.text
    assert [(j["name"], j["gruppo"], j["tieni"], j["notify_mode"]) for j in r.json()] == [
        ("DR nuovo · vm0", "DR nuovo", 7, "failure"), ("DR nuovo · vm1", "DR nuovo", 7, "failure")]
    assert [j["schedule"] for j in r.json()] == ["0 2 * * *", "1 2 * * *"]  # non toccato: resta diverso
    r = manda({"schedule_config": {"kind": "daily", "time": "04:30"}, "is_active": False})
    assert {j["schedule"] for j in r.json()} == {"30 4 * * *"} and not any(j["is_active"] for j in r.json())
    # mai destinazione, storage o id; mai gruppi mescolati, nomi già presi, zero copie, job spariti
    for campi in ({"dest_storage": "x"}, {"dest_vm_id": 1}, {"source_node_id": 1}, {"tieni": 0}, {"notify_mode": "boh"}):
        assert manda(campi).status_code == 422, campi
    assert manda({"tieni": 2}, ids + [altro.id]).status_code == 400
    assert manda({"gruppo": "ALTRO"}).status_code == 400
    assert manda({}).status_code == 400
    assert manda({"tieni": 2}, ids + [999999]).status_code == 409
    assert client.put("/api/replica-pbs/gruppo", json={"ids": ids, "campi": {"tieni": 2}}).status_code in (401, 403)
    assert {j["tieni"] for j in client.get("/api/replica-pbs", headers=h).json() if j["id"] in ids} == {7}


# ------------------------------------------------------------------ 29/12/2026

@pytest.mark.parametrize("tipo,frase", [("qmstart", "accesa"), ("qmrollback", "riportata a uno snapshot")])
def test_replica_accesa_dopo_l_ultimo_giro_non_si_scrive(tmp_path, monkeypatch, tipo, frase):
    """Accesa per una prova e poi spenta: i suoi blocchi restavano in mezzo a quelli dell'originale."""
    s0, s1 = os.urandom(CHUNK * 3), os.urandom(CHUNK * 3)
    accesa = bytearray(s0)
    accesa[CHUNK + 1] ^= 0xFF
    stato, spec = _nodo_finto(monkeypatch, tmp_path, s0, s1, bytes(accesa))
    fine = int((tmp_path / "snapshot").stat().st_mtime)
    stato["task"] = [{"type": tipo, "starttime": fine + 60, "status": "OK"}]
    with pytest.raises(ap.Errore, match=frase) as e:
        ap.comando_giro(spec)
    assert "Rifai" in str(e.value) and "bloccata" not in str(e.value)
    assert (tmp_path / "disco").read_bytes() == bytes(accesa) and stato["lock"] is None
    # un avvio di prima dell'ultimo giro, o un backup della replica, non contano
    stato["task"] = [{"type": tipo, "starttime": fine - 60}, {"type": "vzdump", "starttime": fine + 60}]
    assert ap.comando_giro(spec)["ok"]
    assert (tmp_path / "disco").read_bytes() == s1


def test_avvii_non_letti_non_si_scrive(tmp_path, monkeypatch):
    s0, s1 = os.urandom(CHUNK * 2), os.urandom(CHUNK * 2)
    _, spec = _nodo_finto(monkeypatch, tmp_path, s0, s1, s0)
    vero = ap.esegui

    def esegui(cmd, **k):
        if cmd[0] == "pvesh":
            raise ap.Errore("`pvesh get` uscito 255")
        return vero(cmd, **k)
    monkeypatch.setattr(ap, "esegui", esegui)
    with pytest.raises(ap.Errore, match="pvesh"):
        ap.comando_giro(spec)
    (tmp_path / "snapshot").unlink()
    with pytest.raises(ap.Errore, match="rifare il primo giro"):
        ap.comando_giro(spec)
    assert (tmp_path / "disco").read_bytes() == s0


def _zfs_finto(monkeypatch, tmp_path, stato):
    """Gli snapshot ZFS tengono davvero il contenuto del disco. `snap`: nome -> (contenuto, nascita)."""
    disco, snap = tmp_path / "disco", stato.setdefault("snap", {})
    percorso = "/dev/zvol/rpool/data/vm-9001-disk-0"
    qm, scrivi = ap.esegui, ap.scrivi_blocchi

    def esegui(cmd, **k):
        if cmd[:2] == ["zfs", "snapshot"]:
            assert cmd[2] not in snap
            snap[cmd[2]] = (disco.read_bytes(), int(time.time()) + 60)
        return qm(cmd, **k)

    def run(cmd, **k):
        esito, uscita = 0, ""
        if cmd[:2] == ["zfs", "destroy"]:
            esito = 0 if snap.pop(cmd[-1], None) else 1
        elif cmd[:2] == ["zfs", "rollback"]:
            stato.setdefault("rollback", []).append(cmd)
            disco.write_bytes(snap[cmd[-1]][0])
        elif cmd[:2] == ["zfs", "get"]:
            esito, uscita = (0, f"{snap[cmd[-1]][1]}\n") if cmd[-1] in snap else (1, "")
        elif cmd[:2] == ["qm", "unlock"]:
            stato["lock"] = None
        return SimpleNamespace(returncode=esito, stdout=uscita, stderr="")
    monkeypatch.setattr(ap, "esegui", esegui)
    monkeypatch.setattr(ap, "percorso_volume", lambda v: percorso)
    monkeypatch.setattr(ap, "dimensione", lambda p: disco.stat().st_size)
    monkeypatch.setattr(ap, "scrivi_blocchi", lambda pbs, s, p, sd: scrivi(pbs, s, {**p, "percorso": str(disco)}, sd))
    monkeypatch.setattr(ap.subprocess, "run", run)
    return percorso[len("/dev/zvol/"):] + "@" + ap.SNAP_ZFS


def _giro_ucciso(tmp_path, monkeypatch, s0, s1):
    """Il processo muore dopo un blocco: niente ritorno, restano lo snapshot, il blocco e i pendenti."""
    stato, spec = _nodo_finto(monkeypatch, tmp_path, s0, s1, s0)
    nome = _zfs_finto(monkeypatch, tmp_path, stato)

    def ucciso(pbs, s, p, sd):
        with open(tmp_path / "disco", "r+b") as f:
            f.write(s1[:CHUNK])
        raise SystemExit("kill")
    with monkeypatch.context() as m:
        m.setattr(ap, "scrivi_blocchi", ucciso)
        with pytest.raises(SystemExit):
            ap.comando_giro(spec)
    assert (tmp_path / "disco").read_bytes() not in (s0, s1) and stato["snap"][nome][0] == s0
    return stato, spec, nome


def test_dopo_un_giro_ucciso_si_torna_all_ultimo_stato_buono(tmp_path, monkeypatch):
    s0, s1 = os.urandom(CHUNK * 3), os.urandom(CHUNK * 3)
    stato, spec, nome = _giro_ucciso(tmp_path, monkeypatch, s0, s1)
    stato["map_rotto_dopo"] = 1
    with pytest.raises(ap.Errore, match="rete caduta"):
        ap.comando_giro(spec)
    assert (tmp_path / "disco").read_bytes() == s0 and stato["lock"] is None
    assert all("-r" not in c for c in stato["rollback"]), "toglierebbe gli snapshot nati nel frattempo"
    stato["map_rotto_dopo"] = None
    assert ap.comando_giro(spec)["ok"]
    assert (tmp_path / "disco").read_bytes() == s1 and not stato["snap"] and not list(tmp_path.glob("*.pendenti"))


@pytest.mark.parametrize("avanzo", [None, "vecchio"])
def test_senza_lo_stato_buono_la_meta_non_si_fotografa(tmp_path, monkeypatch, avanzo):
    s0, s1 = os.urandom(CHUNK * 3), os.urandom(CHUNK * 3)
    stato, spec, nome = _giro_ucciso(tmp_path, monkeypatch, s0, s1)
    stato["snap"].clear()
    if avanzo:
        stato["snap"][nome] = (os.urandom(CHUNK * 3), 1)
    stato["map_rotto_dopo"] = 1
    with pytest.raises(ap.Errore, match="bloccata"):
        ap.comando_giro(spec)
    assert stato["lock"] == "backup" and "rollback" not in stato and list(tmp_path.glob("*.pendenti"))
    assert len(stato["snap"]) == (1 if avanzo else 0)
    stato["map_rotto_dopo"] = None
    assert ap.comando_giro(spec)["ok"]
    assert (tmp_path / "disco").read_bytes() == s1 and stato["lock"] is None and not stato["snap"]
