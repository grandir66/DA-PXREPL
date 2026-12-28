"""FallBCK nel DA-PXREPL (alpha, 3.56.0).

Riccardo, 13/12/2026: «abilitiamo la funzione e la usiamo per domarc ... alpha per gli altri».
Il backup SQL di gestionale deve essere copy_only (i piani di manutenzione esistenti restano la
catena buona); le corse non riuscite si avvisano una volta sola e l'accensione non manda lo storico.
"""
import pytest

from services import fallbck


def _base(**k):
    d = {"nome": "sql", "tipo": "database", "agente_id": "a1", "target_id": "t1", "motore": "mssql",
         "database": ["DOMARC", " "]}
    d.update(k)
    return d


def test_sql_server_copy_only_di_serie():
    c = fallbck.corpo_job(_base())
    assert c["job_type"] == "database"
    assert c["db_config"]["mssql"]["copy_only"] is True
    assert c["db_config"]["mssql"]["mode"] == "full"
    assert c["db_config"]["databases"] == ["DOMARC"]


def test_docker_porta_cartelle_ed_esclusioni():
    c = fallbck.corpo_job({"nome": "dock", "tipo": "docker", "agente_id": "a", "target_id": "t",
                           "cartelle": ["/srv/app", ""], "escludi": ["mssql"]})
    assert c["docker_config"] == {"host_paths": ["/srv/app"], "exclude_containers": ["mssql"]}


@pytest.mark.parametrize("cattivo", [
    {"nome": ""}, {"tipo": "m365"}, {"agente_id": ""}, {"motore": "oracle"},
])
def test_modulo_rifiuta_ciò_che_non_è_previsto(cattivo):
    with pytest.raises(ValueError):
        fallbck.corpo_job(_base(**cattivo))


def test_corse_avvisate_una_volta():
    righe = [{"id": "1", "stato": "failed"}, {"id": "2", "stato": "completed"},
             {"id": "3", "stato": "running"}, {"id": "4", "stato": "canceled"}]
    assert [r["id"] for r in fallbck.corse_da_avvisare(righe, {})] == ["1", "4"]
    assert [r["id"] for r in fallbck.corse_da_avvisare(righe, {"1": "x"})] == ["4"]


def test_corsa_json_durata_e_campi():
    r = fallbck.corsa_json({"id": "x", "status": "completed", "start_time": "2026-12-13T17:40:10.37Z",
                            "end_time": "2026-12-13T17:40:56.21Z", "bytes_uploaded": 10, "error_message": ""})
    assert r["durata_s"] == 45 and r["errore"] is None and r["inviati"] == 10


def test_indirizzo_validato():
    class Finto:
        pass
    with pytest.raises(ValueError):
        fallbck.imposta_url(Finto(), "ftp://x")
    with pytest.raises(ValueError):
        fallbck.imposta_url(Finto(), "http://a b")


def test_gruppo_pbs_col_nome_della_macchina():
    """13/12: .41 e .42 con host localhost finivano entrambe in db-postgres-localhost."""
    base = {"nome": "x", "tipo": "database", "agente_id": "a", "target_id": "t", "motore": "postgres"}
    assert fallbck.corpo_job(base, "app-1-dev.domarc.it")["db_config"]["backup_id"] == "db-postgres-app-1-dev"
    assert fallbck.corpo_job(base, "gestionale")["db_config"]["backup_id"] == "db-postgres-gestionale"
    remoto = dict(base, host="db1.lan")
    assert "backup_id" not in fallbck.corpo_job(remoto, "app-1")["db_config"]
