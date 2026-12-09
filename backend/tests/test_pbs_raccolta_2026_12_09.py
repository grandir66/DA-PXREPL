"""3.30.0 — Riccardo, 09/12/2026: job, esiti e spazi letti dal PBS e tenuti in cache.

Dati con la forma vera, presi da PBS-DA (PBS 4.2.15) il 09/12. Si guarda quello che si sbaglia
in silenzio: il comando di shell che deve dare JSON valido anche se un pezzo non risponde, il
primo giro che non deve rovesciare l'archivio sul collettore, un task in corso che poi finisce,
una lista di job non letta che non deve cancellare quella che c'era.
"""
import asyncio
import json
import os
import stat
import subprocess
from datetime import datetime

import pytest

from database import Node, PBSTask, PBSDatastoreStato, PBSDatastoreStorico, PBSJobPianificato
from services import pbs_raccolta

GC = {"disk-bytes": 18588749326675, "index-data-bytes": 750533267935900, "pending-bytes": 153996765750,
      "upid": "UPID:pbs:000002AF:0000071C:0000146F:6B18FC70:garbage_collection:Synology:root@pam:"}
USAGE = [{"avail": 14200526471168, "estimated-full-date": 1837450922, "gc-status": GC,
          "history": [None, 0.54], "store": "Synology", "total": 32985348833280, "used": 18784822362112}]
GC_LISTA = [{**GC, "duration": 5139, "last-run-endtime": 1796804739, "last-run-state": "OK",
             "next-run": 1796886000, "schedule": "08:00", "store": "Synology"}]
VERIFY = [{"id": "v-51b0d250-1c64", "schedule": "15:00", "store": "Synology", "outdated-after": 30}]
CONTEGGI = {"Synology": {"counts": {"ct": {"groups": 9, "snapshots": 330}, "host": None,
                                    "vm": {"groups": 106, "snapshots": 4259}}}}


def _task(n, tipo, wid, inizio, fine=None, stato=None):
    return {"upid": f"UPID:pbs:000002AF:0000071C:{n:08X}:6B193502:{tipo}:{wid}:backup@pbs:",
            "worker_type": tipo, "worker_id": wid, "user": "backup@pbs", "node": "localhost",
            "starttime": inizio, **({"endtime": fine, "status": stato} if fine else {})}


def _nodo(db, host="192.0.2.10"):
    n = Node(name="PBS-PROVA", hostname=host, node_type="pbs", is_active=True, is_online=True)
    db.add(n)
    db.commit()
    return n


def _finto(monkeypatch, tasks, sync=None, log="riga 1\nTASK ERROR: boom"):
    chiamate = []

    async def esegui(node, comando, timeout=90):
        chiamate.append(comando)
        if "task log" in comando:
            return True, log, ""
        if "/status --verbose" in comando:
            return True, json.dumps(CONTEGGI), ""
        return True, json.dumps({"usage": USAGE, "gc": GC_LISTA, "sync": sync, "verify": VERIFY,
                                 "prune": [], "tasks": tasks}), ""
    monkeypatch.setattr(pbs_raccolta, "_esegui", esegui)
    return chiamate


def test_il_comando_da_json_valido_anche_se_un_pezzo_non_risponde(tmp_path):
    for nome, corpo in (("proxmox-backup-debug", 'case "$*" in *admin/gc*) exit 1;; *) echo "[{\\"a\\":1}]";; esac'),
                        ("proxmox-backup-manager", 'echo "[]"')):
        f = tmp_path / nome
        f.write_text(f"#!/bin/sh\n{corpo}\n")
        f.chmod(f.stat().st_mode | stat.S_IEXEC)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"}
    out = subprocess.run(["/bin/sh", "-c", pbs_raccolta.comando_stato(1796000000)],
                         capture_output=True, text=True, env=env, check=True).stdout
    d = json.loads(out)
    assert d["gc"] is None and d["usage"] == [{"a": 1}] and d["sync"] == [] and d["tasks"] == [{"a": 1}]
    out = subprocess.run(["/bin/sh", "-c", pbs_raccolta.comando_conteggi(["Synology", "store-2"])],
                         capture_output=True, text=True, env=env, check=True).stdout
    assert set(json.loads(out)) == {"Synology", "store-2"}


def test_nomi_e_upid_non_portano_comandi():
    with pytest.raises(Exception):
        pbs_raccolta.comando_conteggi(["ok; reboot"])
    with pytest.raises(ValueError):
        pbs_raccolta.comando_log("UPID:pbs:x y; reboot")
    assert "'" in pbs_raccolta.comando_log("UPID:pbs:000002AF:$(reboot):verify:a:b@pbs:")  # citato


def test_esito_e_datastore_del_task():
    assert pbs_raccolta.esito_task({"starttime": 1}) == "running"
    assert pbs_raccolta.esito_task({"endtime": 2, "status": "OK"}) == "success"
    assert pbs_raccolta.esito_task({"endtime": 2, "status": "WARNINGS: 3"}) == "warning"
    assert pbs_raccolta.esito_task({"endtime": 2, "status": "connection error"}) == "failed"
    assert pbs_raccolta.datastore_del_task({"worker_id": "Synology::vm/423"}) == "Synology"
    assert pbs_raccolta.deduplica(GC) == "40.38" and pbs_raccolta.deduplica({"disk-bytes": 0}) is None


def test_primo_giro_scrive_tutto_e_non_manda_niente(db, monkeypatch):
    nodo = _nodo(db)
    mandati = []
    monkeypatch.setattr("services.esiti_syslog.registra", lambda **k: mandati.append(k) or True)
    _finto(monkeypatch, [_task(1, "backup", "Synology:vm/422", 1796814005, 1796814082, "OK"),
                         _task(2, "verify", "Synology:vm/422/6B1934B5", 1796814082)])
    r = asyncio.run(pbs_raccolta.raccogli_nodo(db, nodo, datetime(2026, 12, 9, 12, 0)))
    assert r["primo_giro"] and r["task_nuovi"] == 2 and mandati == []
    ds = db.query(PBSDatastoreStato).one()
    assert (ds.total, ds.dedup, ds.gruppi, ds.snapshot) == (32985348833280, "40.38", 115, 4589)
    assert ds.gc_ultimo_stato == "OK" and ds.gc_durata_s == 5139 and ds.stima_pieno.year == 2028
    assert db.query(PBSDatastoreStorico).one().giorno == "2026-12-09"
    assert db.query(PBSJobPianificato).one().tipo == "verify"
    assert {t.esito for t in db.query(PBSTask).all()} == {"success", "running"}


def test_secondo_giro_chiude_il_task_in_corso_e_manda_solo_quello_che_serve(db, monkeypatch):
    nodo = _nodo(db)
    mandati = []
    monkeypatch.setattr("services.esiti_syslog.registra", lambda **k: mandati.append(k) or True)
    _finto(monkeypatch, [_task(2, "verificationjob", "Synology:v-51b0", 1796814082)])
    asyncio.run(pbs_raccolta.raccogli_nodo(db, nodo, datetime(2026, 12, 9, 12, 0)))
    chiamate = _finto(monkeypatch, [
        _task(2, "verificationjob", "Synology:v-51b0", 1796814082, 1796814439, "verification failed"),
        _task(3, "prune", "Synology::vm/423", 1796814083, 1796814083, "OK"),       # riuscito, per VM: non parte
        _task(4, "backup", "Synology:vm/423", 1796814002, 1796814082, "OK"),
        _task(5, "reader", "Synology:vm/423", 1796814002, 1796814003, "connection error: closed"),  # rumore
    ], sync=None)
    r = asyncio.run(pbs_raccolta.raccogli_nodo(db, nodo, datetime(2026, 12, 9, 12, 15)))
    assert r["task_finiti"] == 4 and r["esiti_mandati"] == 2
    per_tipo = {m["job_type"]: m for m in mandati}
    assert set(per_tipo) == {"pbs-verificationjob", "pbs-backup"}
    fallito = per_tipo["pbs-verificationjob"]
    assert fallito["status"] == "failed" and "TASK ERROR: boom" in fallito["error"]
    assert fallito["duration"] == 357 and fallito["ended_at"] == datetime.utcfromtimestamp(1796814439)
    assert sum("task log" in c for c in chiamate) == 1                    # il log solo del fallito
    assert db.query(PBSTask).filter_by(inviato=False).count() == 0
    # terzo giro, stessi task: niente doppioni, niente rinvii; la lista sync non letta non cancella il verify
    asyncio.run(pbs_raccolta.raccogli_nodo(db, nodo, datetime(2026, 12, 9, 12, 30)))
    assert len(mandati) == 2 and db.query(PBSTask).count() == 4
    assert db.query(PBSJobPianificato).count() == 1 and db.query(PBSDatastoreStorico).count() == 1


def test_un_pbs_che_risponde_male_non_scrive_e_non_ferma_gli_altri(db, monkeypatch):
    _nodo(db)

    async def muto(node, comando, timeout=90):
        return True, "non è json", ""
    monkeypatch.setattr(pbs_raccolta, "_esegui", muto)
    esiti = asyncio.run(pbs_raccolta.raccogli_tutti(db))
    assert "errore" in esiti["PBS-PROVA"] and db.query(PBSDatastoreStato).count() == 0


def test_ora_di_fine_vera_nella_riga_per_il_collettore():
    from services import esiti_syslog
    p = esiti_syslog.payload({"status": "success", "duration": 77, "ended_at": datetime(2026, 12, 9, 11, 1, 22)},
                             {"cliente_codice": "01234"})
    assert p["end_time"].startswith("2026-12-09T11:01:22") and p["start_time"].startswith("2026-12-09T11:00:05")


def test_rotte_spenta_di_default_e_solo_admin_la_accende(client, db, admin_user, viewer_user):
    def gettone(nome, parola):
        r = client.post("/api/auth/login", json={"username": nome, "password": parola})
        return {"Authorization": f"Bearer {r.json()['access_token']}"}
    admin, viewer = gettone("admin", "Admin123!"), gettone("viewer", "Viewer123!")
    assert client.get("/api/pbs/stato").status_code in (401, 403)
    assert client.get("/api/pbs/stato", headers=viewer).json()["enabled"] is False
    assert client.put("/api/pbs/raccolta", json={"enabled": True}, headers=viewer).status_code == 403
    assert client.post("/api/pbs/aggiorna", headers=admin).status_code == 400
    assert client.put("/api/pbs/raccolta", json={"enabled": True}, headers=admin).json() == {"enabled": True}
    nodo = _nodo(db)
    db.add(PBSTask(node_id=nodo.id, upid="UPID:x", worker_type="backup", started_at=datetime.utcnow(),
                   esito="failed", log_coda="TASK ERROR"))
    db.commit()
    elenco = client.get("/api/pbs/tasks?esito=failed", headers=viewer).json()
    assert elenco["total"] == 1 and "log" not in elenco["items"][0]
    assert client.get(f"/api/pbs/tasks/{elenco['items'][0]['id']}", headers=viewer).json()["log"] == "TASK ERROR"
    assert client.get(f"/api/pbs/storico?node_id={nodo.id}&datastore=Synology", headers=viewer).json() == []
