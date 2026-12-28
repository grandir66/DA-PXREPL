"""«Nessun task» e «task non letti» sono due risposte diverse del PBS (28/12/2026).

Il comando di raccolta mette `null` dove un pezzo non risponde. Per i task quel `null` diventava
una lista vuota: il giro risultava riuscito, la data di lettura avanzava con gli spazi e un PC
che salvava regolarmente poteva risultare fermo.
"""
import asyncio
import json
from datetime import datetime, timedelta

import pytest

from database import Node, PBSDatastoreStato, PBSTask, SalvanzaCliente, SalvanzaPC
from services import pbs_raccolta
from services.client_salvanza import stato_backup

ORA = datetime(2026, 12, 28, 12, 0)
EPOCA = datetime(1970, 1, 1)


@pytest.fixture
def nodo(db):
    n = Node(name="PBS-PROVA", hostname="192.0.2.10", node_type="pbs", is_active=True, is_online=True)
    db.add(n)
    db.commit()
    pbs_raccolta.imposta(db, True)
    return n


@pytest.fixture
def mandati(monkeypatch):
    """Esiti passati al collettore; niente notifiche vere."""
    fuori = []
    monkeypatch.setattr("services.esiti_syslog.registra", lambda **k: fuori.append(k) or True)

    async def niente(*_a, **_k):
        return 0
    monkeypatch.setattr(pbs_raccolta, "manda_avvisi", niente)
    return fuori


def _risponde(monkeypatch, tasks, usato=50):
    async def esegui(_node, comando, timeout=90):
        if "/status --verbose" in comando:
            return True, "{}", ""
        return True, json.dumps({"usage": [{"store": "Synology", "total": 100, "used": usato, "avail": 100 - usato}],
                                 "gc": [], "sync": [], "verify": [], "prune": [], "tasks": tasks}), ""
    monkeypatch.setattr(pbs_raccolta, "_esegui", esegui)


def _backup(n, quando, utente="backup@pbs"):
    inizio = int((quando - EPOCA).total_seconds())
    return {"upid": f"UPID:pbs:000002AF:0000071C:{n:08X}:6B193502:backup:x:{utente}:", "worker_type": "backup",
            "worker_id": "Synology:host/x", "user": utente, "starttime": inizio, "endtime": inizio + 60, "status": "OK"}


def _giro(db, nodo, quando=ORA):
    return asyncio.run(pbs_raccolta.raccogli_nodo(db, nodo, quando))


def test_task_non_letti_il_giro_e_incompleto_ma_gli_spazi_si_salvano(db, nodo, mandati, monkeypatch):
    _risponde(monkeypatch, None, usato=61)
    r = _giro(db, nodo)
    assert db.query(PBSDatastoreStato).one().used == 61
    assert r.get("incompleto") == "il PBS non ha dato l'elenco dei task"
    assert r["task_letti"] is None                       # non zero: non si sa


def test_nessun_task_e_un_giro_completo(db, nodo, mandati, monkeypatch):
    _risponde(monkeypatch, [])
    r = _giro(db, nodo)
    assert not r.get("incompleto") and r["task_letti"] == 0


def test_un_pc_non_e_fermo_solo_perche_i_task_non_sono_stati_letti(db, nodo, mandati, monkeypatch):
    c = SalvanzaCliente(node_id=nodo.id, datastore="Synology", codice="pc", nome="x", namespace="pc",
                        utente_pbs="pc@pbs", chiave_cifrata="enc:v1:x")
    db.add(c)
    db.commit()
    p = SalvanzaPC(cliente_id=c.id, nome="PC-01", token_id="pc@pbs!PC-01", stato="attivo", creato=ORA - timedelta(days=10))
    db.add(p)
    db.commit()

    def esito():
        e = stato_backup.stati_pc(db, c, nodo, [p], ORA)
        return e["pc"][p.id]["stato"], e["lettura"]

    prima = ORA - timedelta(minutes=30)
    _risponde(monkeypatch, [_backup(1, ORA - timedelta(days=5), "pc@pbs!PC-01")])
    _giro(db, nodo, prima)
    _risponde(monkeypatch, None)
    _giro(db, nodo)
    stato, lettura = esito()
    assert stato == "non_letto"
    # La data mostrata è quella dell'ultima lettura dei task, non degli spazi.
    assert lettura == {"motivo": "task_non_letti", "quando": prima.isoformat() + "Z"}

    _risponde(monkeypatch, [])                           # il PBS risponde: di nuovo non c'è niente
    _giro(db, nodo)
    assert esito()[0] == "fermo"


def test_la_pagina_lo_sa_anche_dopo_un_riavvio(client, db, nodo, mandati, admin_token, monkeypatch):
    _risponde(monkeypatch, None)
    esiti = asyncio.run(pbs_raccolta.raccogli_tutti(db))
    assert "errore" not in esiti["PBS-PROVA"]            # la lettura c'è stata, è incompleta
    monkeypatch.setattr(pbs_raccolta, "_ultimo_giro", {"quando": None, "nodi": {}})
    h = {"Authorization": f"Bearer {admin_token}"}
    n = client.get("/api/pbs/stato", headers=h).json()["nodes"][0]
    assert n.get("tasks_error") == "il PBS non ha dato l'elenco dei task" and n["tasks_read_at"] is None
    _risponde(monkeypatch, [])
    asyncio.run(pbs_raccolta.raccogli_tutti(db))
    n = client.get("/api/pbs/stato", headers=h).json()["nodes"][0]
    assert n["tasks_error"] is None and n["tasks_read_at"]


def test_primo_giro_senza_task_non_rovescia_poi_l_archivio_sul_collettore(db, nodo, mandati, monkeypatch):
    _risponde(monkeypatch, None)
    _giro(db, nodo)
    _risponde(monkeypatch, [_backup(1, ORA - timedelta(days=3))])
    _giro(db, nodo, ORA + timedelta(minutes=15))
    assert db.query(PBSTask).count() == 1 and mandati == []
    _risponde(monkeypatch, [_backup(2, ORA + timedelta(minutes=20))])
    _giro(db, nodo, ORA + timedelta(minutes=30))
    assert len(mandati) == 1                             # da qui in poi gli esiti partono
