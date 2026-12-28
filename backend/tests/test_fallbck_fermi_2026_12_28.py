"""FallBCK: avvisi sui backup attesi e non arrivati, modifica dei job, ripristino di prova.

28/12/2026: gli avvisi partivano solo per le corse fallite; un job mai partito, un agente spento
o il server che non rispondeva restavano muti.
"""
import asyncio
from datetime import datetime, timedelta

import pytest

from services import fallbck, notification_service as ns

ADESSO = datetime(2026, 12, 28, 9, 0)            # UTC; il cron 30 1 * * * è alle 00:30 UTC


def _job(**k):
    j = {"id": "j1", "nome": "Postgres", "orario": "30 1 * * *", "acceso": True, "agente_id": "a1",
         "creato": "2026-12-13T10:00:00Z", "aggiornato": "2026-12-13T10:00:00Z"}
    return {**j, **k}


def _corsa(inizio, stato="completed", **k):
    return {"id": inizio, "job_id": "j1", "stato": stato, "inizio": inizio, "job": "Postgres", "agente": "db", **k}


OGGI, IERI = "2026-12-28T00:30:05Z", "2026-12-27T00:30:05Z"


def test_fermo_solo_se_manca_la_corsa_attesa():
    f = fallbck.job_fermo(_job(), [_corsa(IERI)], None, ADESSO)
    assert f["slot"] == datetime(2026, 12, 28, 0, 30) and f["ultima"] == datetime(2026, 12, 27, 0, 30, 5)
    assert fallbck.job_fermo(_job(), [], None, ADESSO)["ultima"] is None
    for stato in ("completed", "failed", "partial"):
        assert fallbck.job_fermo(_job(), [_corsa(OGGI, stato)], None, ADESSO) is None
    assert fallbck.job_fermo(_job(), [_corsa(IERI)], None, datetime(2026, 12, 28, 2, 0)) is None  # margine


@pytest.mark.parametrize("k", [{"acceso": False}, {"orario": ""}, {"orario": "boh"},
                               {"aggiornato": "2026-12-28T08:00:00Z"}])
def test_non_atteso(k):
    assert fallbck.job_fermo(_job(**k), [], None, ADESSO) is None


def test_corsa_in_corso_scusa_solo_per_un_giorno():
    assert fallbck.job_fermo(_job(), [_corsa(OGGI, "running")], None, ADESSO) is None
    assert fallbck.job_fermo(_job(), [_corsa("2026-12-26T00:30:00Z", "running")], None, ADESSO)


def test_elenco_troncato_non_grida():
    altre = [{"id": str(i), "job_id": "x", "stato": "completed", "inizio": "2026-12-28T05:00:00Z"} for i in range(50)]
    assert fallbck.job_fermo(_job(), altre, None, ADESSO) is None
    assert fallbck.job_fermo(_job(), altre, IERI, ADESSO)


def test_ogni_tante_ore():
    j = _job(orario="@every 6h")
    assert fallbck.job_fermo(j, [_corsa("2026-12-28T01:00:00Z")], None, ADESSO) is None
    assert fallbck.job_fermo(j, [_corsa("2026-12-27T20:00:00Z")], None, ADESSO)


class _Riga:
    def __init__(self, v):
        self.value = v


@pytest.fixture
def giro(monkeypatch):
    """Un giro intero con archivio e canale finti: g(adesso) manda e torna i titoli partiti."""
    class G:
        dati, mandati, consegna, giu = {}, [], True, False
        corse, job, agenti = [], [_job()], [{"id": "a1", "nome": "db", "ultimo_battito": None}]

        def __call__(self, adesso):
            self.mandati = []
            asyncio.run(fallbck.controlla_e_avvisa(None, adesso))
            return self.mandati
    g = G()
    g.dati = {}

    async def leggi(chi):
        if g.giu:
            raise fallbck.ErroreFallbck("FallBCK non risponde")
        return getattr(g, chi)
    monkeypatch.setattr(fallbck, "_riga", lambda db, k: _Riga(g.dati[k]) if k in g.dati else None)
    monkeypatch.setattr(fallbck, "_scrivi", lambda db, k, v, *a: g.dati.__setitem__(k, v))
    monkeypatch.setattr(fallbck, "corse", lambda db, n=0: leggi("corse"))
    monkeypatch.setattr(fallbck, "jobs", lambda db: leggi("job"))
    monkeypatch.setattr(fallbck, "agenti", lambda db: leggi("agenti"))

    async def manda(**k):
        g.mandati.append(k["job_name"] + "\n" + k["details"])
        return {}
    monkeypatch.setattr(ns.notification_service, "send_job_notification", manda)
    monkeypatch.setattr(ns, "avviso_partito", lambda e, c: g.consegna)
    return g


def test_un_avviso_per_episodio_e_si_riarma(giro):
    giro.corse = [_corsa(IERI)]
    giro.consegna = False
    assert len(giro(ADESSO)) == 1
    giro.consegna = True                                 # canale giù: si riprova
    assert "Postgres su db" in giro(ADESSO)[0]
    assert giro(ADESSO + timedelta(minutes=15)) == []
    assert giro(ADESSO + timedelta(days=1)) == []        # stesso episodio
    giro.corse = [_corsa("2026-12-29T09:30:00Z")]
    assert giro(datetime(2026, 12, 29, 10, 0)) == []     # tornato
    assert len(giro(datetime(2026, 12, 30, 9, 0))) == 1  # fermo di nuovo


def test_server_muto_dopo_mezz_ora_una_volta(giro):
    giro.corse = [_corsa(OGGI)]
    giro.giu = True
    assert giro(ADESSO) == [] and giro(ADESSO + timedelta(minutes=15)) == []
    assert "non risponde" in giro(ADESSO + timedelta(minutes=30))[0]
    assert giro(ADESSO + timedelta(minutes=45)) == []


def test_agente_spento(giro):
    giro.corse = [_corsa(OGGI)]
    giro.agenti = [{"id": "a1", "nome": "db", "ultimo_battito": "2026-12-28T07:00:00Z"},
                   {"id": "a2", "nome": "senza-job", "ultimo_battito": "2026-12-01T07:00:00Z"}]
    m = giro(ADESSO)
    assert len(m) == 1 and "agente db spento" in m[0] and "senza-job" not in m[0]


def test_primo_giro_tace_sullo_storico_ma_non_su_chi_era_in_corso(giro):
    giro.corse = [_corsa(OGGI, "running", id="r"), _corsa(IERI, "failed", id="v")]
    assert giro(ADESSO) == []
    giro.corse = [_corsa(OGGI, "partial", id="r"), _corsa(IERI, "failed", id="v")]
    assert len(giro(ADESSO + timedelta(minutes=15))) == 1


def test_modifica_tiene_quello_che_non_si_tocca():
    vero = {"id": "j", "name": "x", "job_type": "database", "enabled": True, "schedule_cron": "0 1 * * *",
            "labels": {"team": "db"}, "agent_name": "db",
            "db_config": {"engine": "mssql", "backup_id": "db-mssql-x", "databases": ["A"], "mssql": {"copy_only": True}}}
    c = fallbck.corpo_modifica(vero, {"acceso": False, "database": ["A", " B "]})
    assert c["enabled"] is False and c["schedule_cron"] == "0 1 * * *" and c["labels"] == {"team": "db"}
    assert c["db_config"] == {**vero["db_config"], "databases": ["A", "B"]}
    assert vero["enabled"] is True
    with pytest.raises(ValueError):
        fallbck.corpo_modifica(vero, {"nome": " "})


def test_ripristino_di_prova_non_tocca_il_database_vero():
    c = fallbck.comandi_di_prova([
        "psql --dbname=postgres --file=postgres/globals.sql",
        "pg_restore --create --clean --if-exists --dbname=postgres --jobs=4 postgres/solution.dump"])
    assert c == ["createdb prova_solution", "pg_restore --dbname=prova_solution --jobs=4 postgres/solution.dump"]
    assert fallbck.comandi_di_prova(["RESTORE DATABASE [x]"]) == []


def test_ultimo_contatto_dell_agente():
    assert fallbck.agente_json({"id": "a", "last_seen_at": "2026-12-28T07:00:00Z"})["ultimo_battito"]
