"""3.30.0 — Riccardo, 09/12/2026: job, esiti e spazi letti dal PBS e tenuti in cache.

Dati con la forma vera, presi da PBS-DA (PBS 4.2.15) il 09/12. Si guarda quello che si sbaglia
in silenzio: il comando di shell che deve dare JSON valido anche se un pezzo non risponde, il
primo giro che non deve rovesciare l'archivio sul collettore, un task in corso che poi finisce,
una lista di job non letta che non deve cancellare quella che c'era.
"""
import asyncio
import calendar
import json
import os
import stat
import subprocess
from datetime import datetime, timedelta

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


def _notifiche(monkeypatch, inviato=True):
    from services.notification_service import notification_service
    viste = []

    async def finta(**k):
        viste.append(k)
        return {"sent": inviato}
    monkeypatch.setattr(notification_service, "send_job_notification", finta)
    return viste


def test_avviso_unico_per_i_task_non_riusciti_e_niente_doppio_esito(db, monkeypatch, caplog):
    nodo = _nodo(db)
    monkeypatch.setattr("services.esiti_syslog.registra", lambda **k: True)
    viste = _notifiche(monkeypatch)
    _finto(monkeypatch, [_task(9, "prunejob", "Synology:p", 1796800000, 1796800006, "OK")])  # il primo giro deve vedere almeno un task
    asyncio.run(pbs_raccolta.raccogli_nodo(db, nodo, datetime(2026, 12, 9, 12, 0)))
    assert viste == []                                  # spazio al 57%, gc di oggi: nessun avviso
    _finto(monkeypatch, [
        _task(1, "backup", "Synology:vm/666", 1796814002, 1796814082, "backup failed"),
        _task(2, "backup", "Synology:vm/401", 1796814002, 1796814082, "WARNINGS: 1"),
        _task(3, "backup", "Synology:vm/422", 1796814002, 1796814082, "OK"),
        _task(4, "reader", "Synology:vm/422", 1796814002, 1796814003, "connection error"),
    ])
    with caplog.at_level("INFO", logger="services.pbs_raccolta"):
        r = asyncio.run(pbs_raccolta.raccogli_nodo(db, nodo, datetime(2026, 12, 9, 12, 15)))
    assert r["avvisi"] == 1 and len(viste) == 1
    v = viste[0]
    assert v["status"] == "failed" and "2 task non riusciti" in v["job_name"] and v["esito_registrato"] is True
    assert "vm/666" in v["details"] and "vm/401" in v["details"] and "vm/422" not in v["details"]
    livelli = sorted(rec.levelname for rec in caplog.records if "task backup" in rec.getMessage())
    assert livelli == ["ERROR", "INFO", "WARNING"]      # il reader non compare
    assert "TASK ERROR: boom" in next(rec.getMessage() for rec in caplog.records if rec.levelname == "ERROR")


def test_avvisi_di_stato_una_volta_e_poi_dopo_il_tempo_di_ripetizione(db, monkeypatch):
    nodo = _nodo(db)
    monkeypatch.setattr("services.esiti_syslog.registra", lambda **k: True)
    viste = _notifiche(monkeypatch)
    _finto(monkeypatch, [])
    monkeypatch.setattr(pbs_raccolta, "SOGLIA_SPAZIO_PERC", 50)      # il 57% vero diventa «quasi pieno»
    t0 = datetime(2026, 12, 20, 12, 0)                               # gc del 09/12: ferma da 11 giorni
    asyncio.run(pbs_raccolta.raccogli_nodo(db, nodo, t0))
    assert len(viste) == 1 and "2 avvisi" in viste[0]["job_name"]
    assert "57%" in viste[0]["details"] and "garbage collection" in viste[0]["details"]
    asyncio.run(pbs_raccolta.raccogli_nodo(db, nodo, datetime(2026, 12, 20, 12, 15)))
    assert len(viste) == 1                                           # non si ripete a ogni giro
    asyncio.run(pbs_raccolta.raccogli_nodo(db, nodo, datetime(2026, 12, 21, 12, 30)))
    assert len(viste) == 2 and "garbage collection" in viste[1]["job_name"]   # gc ogni giorno, spazio ogni 7


def test_avviso_non_partito_si_riprova_al_giro_dopo(db, monkeypatch):
    nodo = _nodo(db)
    monkeypatch.setattr("services.esiti_syslog.registra", lambda **k: True)
    viste = _notifiche(monkeypatch, inviato=False)
    _finto(monkeypatch, [])
    monkeypatch.setattr(pbs_raccolta, "SOGLIA_SPAZIO_PERC", 50)
    for minuto in (0, 15):
        asyncio.run(pbs_raccolta.raccogli_nodo(db, nodo, datetime(2026, 12, 9, 12, minuto)))
    assert len(viste) == 2


def test_pbs_nuovo_senza_task_i_primi_backup_arrivano_al_collettore(db, monkeypatch):
    nodo = _nodo(db)
    mandati = []
    monkeypatch.setattr("services.esiti_syslog.registra", lambda **k: mandati.append(k) or True)
    _notifiche(monkeypatch)
    _finto(monkeypatch, [])
    assert asyncio.run(pbs_raccolta.raccogli_nodo(db, nodo, datetime(2026, 12, 9, 12, 0)))["primo_giro"]
    _finto(monkeypatch, [_task(1, "backup", "Synology:vm/100", 1796814002, 1796814082, "OK")])
    r = asyncio.run(pbs_raccolta.raccogli_nodo(db, nodo, datetime(2026, 12, 9, 12, 15)))
    assert not r["primo_giro"] and len(mandati) == 1


def test_il_nome_della_vm_accompagna_sempre_l_id(client, db, admin_user, monkeypatch):
    """Riccardo, 09/12: «aggiungere sempre una colonna con il nome della vm e non il solo id»."""
    from database import VirtualMachine
    # La rotta mostra solo gli ultimi 7 giorni: con una data fissa (09/12) la prova è diventata rossa da sola.
    adesso = datetime.utcnow().replace(microsecond=0)
    fine = calendar.timegm(adesso.timetuple()) - 60
    monkeypatch.setitem(GC_LISTA[0], "last-run-endtime", fine - 9000)   # se no parte anche l'avviso «gc ferma»
    nodo = _nodo(db)
    db.add(VirtualMachine(node_id=nodo.id, vmid=666, name="DA-GRAYLOG"))
    db.commit()
    assert pbs_raccolta.vm_del_task("Synology:vm/666/6B1934B5") == 666
    assert pbs_raccolta.vm_del_task("Synology::ct/124") == 124 and pbs_raccolta.vm_del_task("Synology") is None
    mandati = []
    monkeypatch.setattr("services.esiti_syslog.registra", lambda **k: mandati.append(k) or True)
    viste = _notifiche(monkeypatch)
    _finto(monkeypatch, [_task(9, "prunejob", "Synology:p", fine - 14000, fine - 13994, "OK")])
    asyncio.run(pbs_raccolta.raccogli_nodo(db, nodo, adesso - timedelta(minutes=15)))
    _finto(monkeypatch, [_task(1, "backup", "Synology:vm/666", fine - 80, fine, "backup failed")])
    asyncio.run(pbs_raccolta.raccogli_nodo(db, nodo, adesso))
    assert mandati[0]["vm_name"] == "DA-GRAYLOG" and mandati[0]["vm_id"] == 666 and "(DA-GRAYLOG)" in mandati[0]["job_name"]
    assert "vm/666 (DA-GRAYLOG)" in viste[0]["job_name"]
    r = client.post("/api/auth/login", json={"username": "admin", "password": "Admin123!"})
    righe = client.get("/api/pbs/tasks?esito=failed", headers={"Authorization": f"Bearer {r.json()['access_token']}"}).json()
    assert righe["items"][0]["vm_name"] == "DA-GRAYLOG" and righe["items"][0]["vm_id"] == 666


def test_job_degli_host_con_i_nomi_e_senza_doppioni(client, db, admin_user, monkeypatch):
    """Riccardo, 09/12: «la pagina job di backup dovrebbe avere i job configurati sugli host».
    Forma vera di `pvesh get /cluster/backup` e `/cluster/tasks` (DA-PX-04, 09/12)."""
    from database import VirtualMachine
    from services import pve_job_backup
    for nome in ("DA-PX-03", "DA-PX-04"):
        db.add(Node(name=nome, hostname=f"{nome}.test", node_type="pve", is_active=True, is_online=True))
    db.commit()
    db.add(VirtualMachine(node_id=1, vmid=422, name="DA-AUTH"))
    db.commit()
    job = [{"all": 1, "enabled": 1, "exclude": "341,422", "id": "backup-430bc919-eb24", "mode": "snapshot",
            "next-run": 1796839200, "prune-backups": {"keep-all": 1}, "schedule": "19:00", "storage": "PBS-BACK", "type": "vzdump"},
           {"enabled": 0, "id": "backup-499b6244-a024", "schedule": "*/4:00", "storage": "PBS-BACK", "vmid": "422,423",
            "prune-backups": {"keep-daily": "12", "keep-last": "48"}}]
    task = [{"upid": "UPID:DA-PX-04:1:2:3:vzdump:422:root@pam:", "type": "vzdump", "id": "422", "node": "DA-PX-04",
             "user": "root@pam", "starttime": 1796814000, "endtime": 1796814090, "status": "OK"},
            {"upid": "UPID:DA-PX-04:1:2:4:qmstart:422:root@pam:", "type": "qmstart", "id": "422", "starttime": 1796814100}]

    class R:
        success = True
        stdout = json.dumps(job) + "\n@@@\n" + json.dumps(task)

    async def esegui(**k):
        assert k["command"] == pve_job_backup.COMANDO
        return R()
    from services.ssh_service import ssh_service
    monkeypatch.setattr(ssh_service, "execute", esegui)
    pve_job_backup._cache.update(quando=0.0, dati=None)
    r = client.post("/api/auth/login", json={"username": "admin", "password": "Admin123!"})
    d = client.get("/api/pbs/job-host", headers={"Authorization": f"Bearer {r.json()['access_token']}"}).json()
    assert [j["id"] for j in d["jobs"]] == ["backup-430bc919-eb24", "backup-499b6244-a024"]   # due nodi, un job solo ciascuno
    assert d["jobs"][0]["all"] and {"id": 422, "name": "DA-AUTH"} in d["jobs"][0]["exclude"]
    assert d["jobs"][1]["enabled"] is False and d["jobs"][1]["vms"] == [{"id": 422, "name": "DA-AUTH"}, {"id": 423, "name": None}]
    assert len(d["runs"]) == 1 and d["runs"][0]["vm_name"] == "DA-AUTH" and d["runs"][0]["esito"] == "success"
    assert pve_job_backup.leggi_risposta("non json @@@ null") == (None, None)


def test_stato_per_vm_e_filtro_dei_task_per_vm(client, db, admin_user):
    nodo = _nodo(db)
    adesso = datetime.utcnow()
    for i, (tipo, wid, esito) in enumerate([("backup", "Synology:vm/422", "failed"), ("verify", "Synology:vm/422/6B19", "success"),
                                            ("backup", "Synology:vm/4220", "success"), ("prune", "Synology::vm/422", "success")]):
        db.add(PBSTask(node_id=nodo.id, upid=f"UPID:{i}", worker_type=tipo, worker_id=wid, started_at=adesso, esito=esito))
    db.commit()
    r = client.post("/api/auth/login", json={"username": "admin", "password": "Admin123!"})
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    s = client.get(f"/api/pbs/vm-stato?node_id={nodo.id}", headers=h).json()
    assert s["422"]["backup"]["esito"] == "failed" and s["422"]["verify"]["esito"] == "success" and "4220" in s
    per_nodo = client.get("/api/pbs/stato", headers=h).json()["tasks_24h_by_node"]   # panoramica: un riquadro per PBS
    assert per_nodo[str(nodo.id)]["backup"] == {"success": 1, "warning": 0, "failed": 1, "running": 0}
    righe = client.get("/api/pbs/tasks?vm_id=422", headers=h).json()
    assert righe["total"] == 3                                       # non prende la 4220
