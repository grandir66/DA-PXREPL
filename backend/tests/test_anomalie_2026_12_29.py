"""Elenco delle anomalie: destinazioni e host, con «non letto» distinto da «a posto»."""
import asyncio
import time
from datetime import datetime, timedelta

import pytest

from database import FileEndpoint, Node, PBSDatastoreStato, PBSJobPianificato, PBSTask, User
from services import anomalie, cache_breve, lettura_host, pbs_raccolta
from services.auth_service import auth_service
from services.nas_sync.models import NasSyncJob

ORA = datetime.utcnow().replace(microsecond=0)
STATUS = """  pool: tank
 state: DEGRADED
config:

\tNAME        STATE     READ WRITE CKSUM
\ttank        DEGRADED     0     0     0
\t  mirror-0  DEGRADED     0     0     0
\t    sda     ONLINE       0     0     7
\t    sdb     UNAVAIL      0     0     0  cannot open

errors: No known data errors
"""


def _uscita(ora=None, ntp="yes", pool="tank\tONLINE\t40\n@@POOL_OK", status="@@ERRORI_OK", servizi=None, tipo="pve"):
    righe = "\n\n".join(f"Id={s}.service\nLoadState=loaded\nActiveState={(servizi or {}).get(s, 'active')}"
                        for s in lettura_host.SERVIZI[tipo])
    return (f"@@ORA\n{ora or int(time.time())}\n{ntp}\n@@POOL\n{pool}\n@@ERRORI\n{status}\n"
            f"@@SERVIZI\n{righe}\n@@FINE\n")


SANO = "  pool: tank\n state: ONLINE\nerrors: No known data errors\n@@ERRORI_OK"


@pytest.fixture(autouse=True)
def pulita():
    cache_breve.dimentica()
    yield
    cache_breve.dimentica()


@pytest.fixture
def host(monkeypatch):
    """Risposte finte per nome del nodo; chi non c'è non risponde."""
    risposte, chiesti = {}, []

    async def esegui(node, comando, timeout=90):
        chiesti.append(node.name)
        return (True, risposte[node.name], "") if node.name in risposte else (False, "", "tempo scaduto")
    monkeypatch.setattr(pbs_raccolta, "_esegui", esegui)
    risposte["_chiesti"] = chiesti
    return risposte


def _nodo(db, nome="pve-a", tipo="pve", storage=None, **k):
    campi = dict(is_online=True, last_check=ORA, host_info_updated_at=ORA, host_info={"storage": storage or [
        {"name": "local", "type": "dir", "status": "active", "total_gb": 100, "used_percent": 20}]})
    n = Node(name=nome, hostname="192.0.2.10", node_type=tipo, is_active=True, **{**campi, **k})
    db.add(n)
    db.commit()
    return n


def _voci(db, *nodi, **k):
    r = asyncio.run(anomalie.raccogli(db, list(nodi), adesso=ORA, **k))
    return r, {(v["codice"], v["oggetto"]): v for v in r["voci"]}


def test_tutto_letto_e_sano(db, host):
    host["pve-a"] = _uscita(status=SANO)
    r, _ = _voci(db, _nodo(db))
    assert r["conteggi"] == {"critico": 0, "avviso": 0, "non_letto": 0, "ok": 6}


def test_host_non_in_linea_controlli_non_letti_e_nessuna_connessione(db, host):
    n = _nodo(db, is_online=False, last_check=ORA - timedelta(days=2), host_info_updated_at=ORA - timedelta(days=2))
    r, v = _voci(db, n)
    assert v["host_muto", "pve-a"]["esito"] == "critico" and v["host_muto", "pve-a"]["da"]
    assert v["host_controlli_non_letti", "pve-a"]["esito"] == "non_letto"
    assert v["storage_non_letti", "pve-a"]["esito"] == "non_letto"
    assert r["conteggi"]["ok"] == 0
    assert host["_chiesti"] == []


def test_host_che_non_risponde_ora_e_non_letto_e_si_tiene_in_cache(db, host):
    n = _nodo(db)
    _, v = _voci(db, n)
    assert ("host_controlli_non_letti", "pve-a") in v and ("pool_ok", "tank") not in v
    _voci(db, n)
    assert host["_chiesti"] == ["pve-a"]


def test_un_host_muto_non_nasconde_gli_altri(db, host):
    host["pve-b"] = _uscita(status=SANO)
    _, v = _voci(db, _nodo(db), _nodo(db, "pve-b"))
    assert ("host_controlli_non_letti", "pve-a") in v and ("servizi_ok", "pve-b") in v


def test_pool_degradato_errori_e_pieno(db, host):
    host["pve-a"] = _uscita(pool="tank\tDEGRADED\t96\n@@POOL_OK", status=STATUS + "@@ERRORI_OK")
    _, v = _voci(db, _nodo(db))
    assert v["pool_salute", "tank"]["dati"] == {"stato": "DEGRADED"}
    assert v["pool_errori", "tank"]["dati"] == {"dischi": "sda"}
    assert v["spazio", "tank"]["esito"] == "critico"
    assert ("pool_ok", "tank") not in v


def test_dati_rovinati(db, host):
    host["pve-a"] = _uscita(status="  pool: tank\nerrors: 2 data errors, use '-v' for a list\n@@ERRORI_OK")
    _, v = _voci(db, _nodo(db))
    assert v["pool_dati_rovinati", "tank"]["esito"] == "critico"


@pytest.mark.parametrize("pool,status,codice", [
    ("", "", "pool_non_letti"),                                  # `zpool list` appeso
    ("tank\tONLINE\t40\n@@POOL_OK", "", "pool_errori_non_letti"),  # `zpool status` appeso
])
def test_pezzo_appeso_e_non_letto(db, host, pool, status, codice):
    host["pve-a"] = _uscita(pool=pool, status=status)
    _, v = _voci(db, _nodo(db))
    assert codice in {c for c, _ in v} and ("pool_ok", "tank") not in v


def test_senza_zfs_non_e_un_anomalia(db, host):
    host["pve-a"] = _uscita(pool="@@SENZA_ZFS")
    r, _ = _voci(db, _nodo(db))
    assert not [v for v in r["voci"] if v["tipo"] == "pool"]


def test_uscita_a_meta_e_non_letta(db, host):
    host["pve-a"] = _uscita().replace("@@FINE\n", "")
    _, v = _voci(db, _nodo(db))
    assert ("host_controlli_non_letti", "pve-a") in v


def test_servizi_fermi_e_ignoti(db, host):
    host["pve-a"] = _uscita(status=SANO, servizi={"pveproxy": "failed", "pvestatd": "inactive"}).replace(
        "Id=pvescheduler.service\nLoadState=loaded", "Id=pvescheduler.service\nLoadState=not-found")
    _, v = _voci(db, _nodo(db))
    assert v["servizi_fermi", "pve-a"]["dati"] == {"servizi": "pveproxy, pvestatd"}
    assert v["servizi_ignoti", "pve-a"]["dati"] == {"servizi": "pvescheduler"}


@pytest.mark.parametrize("scarto,ntp,codice,esito", [
    (0, "yes", "orologio_ok", "ok"), (0, "no", "orologio_non_sincronizzato", "avviso"),
    (-120, "yes", "orologio_sfasato", "avviso"), (900, "yes", "orologio_sfasato", "critico"),
])
def test_orologio(db, host, scarto, ntp, codice, esito):
    host["pve-a"] = _uscita(ora=int(time.time()) + scarto, ntp=ntp, status=SANO)
    _, v = _voci(db, _nodo(db))
    assert v[codice, "pve-a"]["esito"] == esito


def test_host_lento_non_sembra_sfasato():
    assert lettura_host.analizza(_uscita(ora=1010), 1000, 1025)["scarto_s"] == 0


def test_storage_fermo_spento_e_condiviso(db, host):
    nas = {"name": "nas-a", "type": "nfs", "status": "active", "total_gb": 100, "used_percent": 91.0, "shared": True}
    storage = [nas, {"name": "nas-b", "type": "nfs", "status": "inactive"},
               {"name": "vecchio", "type": "dir", "status": "disabled"}]
    host["pve-a"] = host["pve-b"] = _uscita(status=SANO)
    r, v = _voci(db, _nodo(db, storage=storage), _nodo(db, "pve-b", storage=[nas]))
    assert v["spazio", "nas-a"]["nodo"] == "pve-a, pve-b" and v["spazio", "nas-a"]["esito"] == "avviso"
    assert v["storage_non_attivo", "nas-b"]["esito"] == "critico"
    assert "vecchio" not in {x["oggetto"] for x in r["voci"]}


def _pbs(db, host, **ds):
    host["pbs-a"] = _uscita(tipo="pbs", pool="@@SENZA_ZFS")
    n = _nodo(db, "pbs-a", "pbs")
    pbs_raccolta.imposta(db, True)
    db.add(PBSDatastoreStato(node_id=n.id, datastore="archivio", **{**dict(
        total=1000, used=500, avail=500, gc_schedule="daily", gc_ultima_fine=ORA, aggiornato=ORA), **ds}))
    pbs_raccolta._segna_lettura_task(db, n.id, True, ORA)
    db.commit()
    return n


def _task(db, n, i, tipo, wid, esito, ore):
    db.add(PBSTask(node_id=n.id, upid=f"UPID:{i}", worker_type=tipo, worker_id=wid, esito=esito,
                   status="OK" if esito == "success" else "verification failed", started_at=ORA - timedelta(hours=ore)))
    db.commit()


def test_verifica_fallita_da_quando_e_quante_volte(db, host):
    n = _pbs(db, host)
    db.add(PBSJobPianificato(node_id=n.id, tipo="verify", job_id="v-1"))
    for i, (esito, ore) in enumerate([("failed", 1), ("failed", 25), ("success", 49), ("failed", 73)]):
        _task(db, n, i, "verificationjob", "archivio:v-1", esito, ore)
    _task(db, n, 9, "verificationjob", "archivio:v-tolto", "failed", 5)
    _, v = _voci(db, n)
    t = v["task_non_riuscito", "archivio:v-1"]
    assert t["esito"] == "critico" and t["dati"]["volte"] == 2
    assert t["da"] == (ORA - timedelta(hours=25)).isoformat() + "Z"
    assert ("task_non_riuscito", "archivio:v-tolto") not in v


def test_datastore_pieno_e_garbage_collection_ferma(db, host):
    n = _pbs(db, host, used=880, avail=120, gc_ultima_fine=ORA - timedelta(days=9))
    _, v = _voci(db, n)
    assert v["spazio", "archivio"]["esito"] == "avviso" and v["gc_ferma", "archivio"]["da"]


def test_pbs_vecchio_spento_o_mai_letto_non_e_a_posto(db, host):
    n = _pbs(db, host, aggiornato=ORA - timedelta(days=1))
    pbs_raccolta._segna_lettura_task(db, n.id, False, ORA)
    db.commit()
    _, v = _voci(db, n)
    assert v["datastore_vecchio", "archivio"]["esito"] == "non_letto" and ("spazio", "archivio") not in v
    db.query(PBSDatastoreStato).delete()
    db.commit()
    assert _voci(db, n)[1]["pbs_mai_letto", "PBS"]["esito"] == "non_letto"
    pbs_raccolta.imposta(db, False)
    assert _voci(db, n)[1]["pbs_lettura_spenta", "PBS"]["esito"] == "non_letto"


def test_task_non_letti(db, host):
    n = _pbs(db, host)
    pbs_raccolta._segna_lettura_task(db, n.id, True, ORA - timedelta(days=1))
    db.commit()
    assert ("task_non_letti", "PBS") in _voci(db, n)[1]


@pytest.mark.parametrize("stato,giorni,codice,esito", [
    ("success", 0, "copia_ok", "ok"), ("failed", 0, "copia_fallita", "critico"),
    ("warning", 0, "copia_con_avvisi", "avviso"), ("waiting_s3", 0, "copia_in_attesa", "avviso"),
    ("success", 5, "copia_in_ritardo", "avviso"), (None, None, "copia_mai", "non_letto"),
    ("paused", 0, "copia_senza_esito", "non_letto"),
])
def test_copie_verso_nas_e_bucket(db, host, stato, giorni, codice, esito):
    e = FileEndpoint(name="nas-copie", endpoint_type="linux", role="destination", host="192.0.2.20", username="u")
    db.add(e)
    db.commit()
    db.add(NasSyncJob(name="documenti", source_endpoint_id=e.id, dest_endpoint_id=e.id, dest_base_path="/x",
                      schedule="0 1 * * *", is_active=True, last_run_status=stato,
                      last_run_at=None if giorni is None else ORA - timedelta(days=giorni)))
    db.commit()
    _, v = _voci(db)
    assert v[codice, "nas-copie"]["esito"] == esito


def test_rotta_chiede_accesso_e_filtra_i_nodi(client, db, host):
    assert client.get("/api/anomalie/").status_code in (401, 403)
    a = _nodo(db)
    _nodo(db, "pve-b")
    u = User(username="limitato", role="viewer", auth_method="local", allowed_nodes=[a.id],
             password_hash=auth_service.get_password_hash("Prova123!"))
    db.add(u)
    db.commit()
    token = auth_service.create_access_token(
        data={"sub": str(u.id), "username": u.username, "role": u.role, "auth_method": "local"})
    r = client.get("/api/anomalie/", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    assert {v["nodo"] for v in r.json()["voci"]} == {"pve-a"}
    assert host["_chiesti"] == ["pve-a"]


def test_il_comando_e_shell_valida():
    import subprocess
    for tipo in ("pve", "pbs"):
        assert subprocess.run(["sh", "-n", "-c", lettura_host.comando(tipo)]).returncode == 0


# --- PBS spento: pagina e avviso

def test_pbs_spento_da_poco_non_mostra_dati_vecchi_come_buoni(db, host):
    n = _pbs(db, host)
    n.is_online, n.last_check = False, ORA - timedelta(minutes=20)
    db.commit()
    r, v = _voci(db, n)
    assert v["host_muto", "pbs-a"]["esito"] == "critico"
    assert v["datastore_vecchio", "archivio"]["esito"] == "non_letto"
    assert v["task_non_letti", "PBS"]["esito"] == "non_letto"
    assert r["conteggi"]["ok"] == 0


def test_nodo_pve_che_non_risponde_adesso_ha_gli_storage_non_letti(db, host):
    _, v = _voci(db, _nodo(db))
    assert v["storage_non_letti", "pve-a"]["esito"] == "non_letto" and ("spazio", "local") not in v


@pytest.fixture
def avvisi(monkeypatch):
    from services import notification_service as ns
    mandati, esito = [], {"sent": True}

    async def manda(**k):
        mandati.append(k["job_name"])
        return esito
    monkeypatch.setattr(ns.notification_service, "send_job_notification", manda)
    monkeypatch.setattr(ns, "avviso_partito", lambda r, _cosa: r["sent"])
    return mandati, esito


def _risposta_pbs(monkeypatch, viva):
    async def esegui(_node, comando, timeout=90):
        if not viva["si"]:
            return False, "", "tempo scaduto"
        if "/status --verbose" in comando:
            return True, "{}", ""
        return True, ('{"usage":[{"store":"archivio","total":100,"used":10,"avail":90}],"gc":[],"sync":[],'
                      '"verify":[],"prune":[],"tasks":[]}'), ""
    monkeypatch.setattr(pbs_raccolta, "_esegui", esegui)


def _giro(db):
    asyncio.run(pbs_raccolta.raccogli_tutti(db))


def test_pbs_spento_un_avviso_solo_poi_torna_e_riavvisa(db, host, avvisi, monkeypatch):
    mandati, _ = avvisi
    viva = {"si": False}
    n = _pbs(db, host)
    _risposta_pbs(monkeypatch, viva)
    n.is_online = False
    db.commit()
    _giro(db)
    _giro(db)
    assert mandati == ["PBS pbs-a non raggiungibile"]        # il secondo giro tace
    n.is_online, viva["si"] = True, True
    db.commit()
    _giro(db)
    assert len(mandati) == 1                                  # tornato: nessun avviso
    n.is_online = False
    db.commit()
    _giro(db)
    assert len(mandati) == 2                                  # nuovo guasto: avvisa subito


def test_il_giorno_dopo_l_avviso_si_ripete(db, host, avvisi):
    mandati, _ = avvisi
    n = _pbs(db, host, aggiornato=ORA - timedelta(days=3))
    for ore in (0, 23, 25):
        asyncio.run(pbs_raccolta.avvisa_muto(db, n, "prova", ORA + timedelta(hours=ore)))
    assert len(mandati) == 2


def test_una_lettura_saltata_non_avvisa_un_ora_senza_dati_si(db, host, avvisi, monkeypatch):
    mandati, _ = avvisi
    _pbs(db, host, aggiornato=datetime.utcnow() - timedelta(minutes=15))
    _risposta_pbs(monkeypatch, {"si": False})
    _giro(db)
    assert mandati == []
    db.query(PBSDatastoreStato).update({"aggiornato": datetime.utcnow() - timedelta(minutes=70)})
    db.commit()
    _giro(db)
    assert len(mandati) == 1


def test_avviso_non_partito_si_riprova(db, host, avvisi):
    mandati, esito = avvisi
    n = _pbs(db, host, aggiornato=ORA - timedelta(days=3))
    esito["sent"] = False
    asyncio.run(pbs_raccolta.avvisa_muto(db, n, "prova", ORA))
    esito["sent"] = True
    asyncio.run(pbs_raccolta.avvisa_muto(db, n, "prova", ORA))
    assert len(mandati) == 2
