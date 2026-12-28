"""Attesa dei job verso S3 quando il bucket non risponde (10/12/2026)."""
from datetime import datetime, timedelta

from services.nas_sync import attesa_s3 as a
from services.nas_sync.engine_rclone import build_rclone_cmd

T0 = datetime(2026, 12, 10, 8, 0)


def test_errori_di_rete_si_riprovano():
    # frase vera di rclone 1.60 container di prova, porta chiusa (10/12/2026)
    assert a.e_blocco_s3('Failed to copy: RequestError: send request failed\ncaused by: Get "http://192.168.50.197:9999/da-repl')
    assert a.e_blocco_s3("operation error S3: PutObject, StatusCode: 503, ServiceUnavailable")
    assert a.e_blocco_s3('Get "https://s3.local/x": context deadline exceeded', "s3.local")


def test_rete_del_nas_non_e_s3():
    assert not a.e_blocco_s3("dial tcp 172.20.0.10:445: connect: connection refused", "192.168.50.197")
    assert not a.e_blocco_s3("dial tcp 10.0.0.5:443: connection refused")


def test_errori_definitivi_no():
    assert not a.e_blocco_s3("AccessDenied: Access Denied status code: 403")
    assert not a.e_blocco_s3("InvalidAccessKeyId dial tcp")
    assert not a.e_blocco_s3("NT_STATUS_LOGON_FAILURE")
    assert not a.e_blocco_s3("file non trovato")


def test_attese_crescenti_e_avviso_una_volta(monkeypatch):
    monkeypatch.setenv("DAPX_ATTESA_S3_AVVISO_ORE", "6")
    s = a.entra_o_prosegui({"done": {"x": 1}}, "errore", T0)
    assert s["done"] == {"x": 1}
    assert s[a.CHIAVE]["prossimo"] == (T0 + timedelta(minutes=5)).isoformat()
    assert not a.scaduto(s, T0 + timedelta(minutes=4))
    assert a.scaduto(s, T0 + timedelta(minutes=5))
    for _ in range(5):
        s = a.entra_o_prosegui(s, "errore", T0)
    assert s[a.CHIAVE]["tentativi"] == 6
    assert s[a.CHIAVE]["prossimo"] == (T0 + timedelta(minutes=60)).isoformat()
    assert s[a.CHIAVE]["dal"] == T0.isoformat()
    assert not a.da_avvisare(s, T0 + timedelta(hours=5))
    assert a.da_avvisare(s, T0 + timedelta(hours=6))
    s = a.segna_avvisato(s)
    assert not a.da_avvisare(s, T0 + timedelta(hours=9))
    s, vecchia = a.esci(s)
    assert a.CHIAVE not in s and vecchia["avvisato"]


def test_ripetizioni_rclone_solo_verso_s3():
    kw = dict(delete_on_dest=False, size_only=False, bandwidth_limit_kb=None, filter_file=None)
    assert "--retries" in build_rclone_cmd("a:x", "b:y", verso_s3=True, **kw)
    assert "--retries" not in build_rclone_cmd("a:x", "b:y", verso_s3=False, **kw)


def test_s3_raggiungibile_porta_chiusa():
    import asyncio
    assert not asyncio.run(a.s3_raggiungibile("127.0.0.1", 9, 2))
    assert a.e_blocco_s3("RequestError: send request failed — S3 10.0.0.1:9000 non raggiungibile")
