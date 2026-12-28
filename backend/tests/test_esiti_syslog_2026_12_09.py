"""3.29.0 — Riccardo, 09/12/2026: DA-REPL manda l'esito di OGNI lavoro (anche riuscito) al
collettore dei backup di Domarc, oltre al syslog remoto verso il Wazuh del cliente.

Si guarda quello che si sbaglia in silenzio: un successo «solo riepilogo» che non parte (era il
buco: le repliche VM riuscite non scrivevano niente), il codice cliente che perde gli zeri, e la
forma della riga, che deve restare quella di Proxreporter perché Graylog e Radar la leggano.
"""
import asyncio
import json
import socket

from services import esiti_syslog
from services.notification_service import notification_service


def _ricevitore():
    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv.bind(("127.0.0.1", 0))
    srv.settimeout(3)
    return srv


def _cfg(porta, **kw):
    return {"enabled": True, "host": "127.0.0.1", "port": porta, "protocol": "udp",
            "cliente_codice": "01234", "cliente_nome": "Cliente Prova", **kw}


def test_riga_nel_formato_di_proxreporter():
    p = esiti_syslog.payload({"job_name": "VM-101 → NAS", "status": "success", "job_type": "sync",
                              "job_id": 7, "duration": 120}, _cfg(1))
    testa, _, corpo = esiti_syslog.riga(p).decode().partition(" DAREPL_JOB_RESULT - ")
    assert testa.startswith("<134>1 ") and " da-repl " in testa  # local0.info
    d = json.loads(corpo)
    assert d["message_type"] == "DAREPL_JOB_RESULT" and d["status"] == "success"
    assert d["client"] == {"code": "01234", "name": "Cliente Prova"}  # stringa, zeri intatti
    assert d["job_id"] == "sync-7" and d["start_time"] < d["end_time"]


def test_esiti_normalizzati():
    assert [esiti_syslog.esito(s) for s in ("completed", "ERROR", "warning", "boh")] == [
        "success", "failed", "warning", "warning"]


def test_il_successo_solo_riepilogo_parte_lo_stesso():
    srv = _ricevitore()
    try:
        esiti_syslog.applica(_cfg(srv.getsockname()[1]))
        asyncio.run(notification_service.send_job_notification(
            job_name="VM-101 → NAS", status="success", source="px-01", destination="nas",
            job_id=3, notify_mode="daily", job_type="sync", vm_name="VM-101", vm_id=101))
        d = json.loads(srv.recv(65535).decode().partition(" - ")[2])
    finally:
        esiti_syslog.applica({"enabled": False})
        srv.close()
    assert (d["status"], d["job_type"], d["vm_id"]) == ("success", "sync", 101)


def test_spento_non_manda_niente_e_collettore_spento_si_conta():
    assert esiti_syslog.applica({"enabled": False}) is False
    assert esiti_syslog.registra(job_name="x", status="success") is False
    libero = socket.socket()
    libero.bind(("127.0.0.1", 0))
    porta = libero.getsockname()[1]
    libero.close()
    prima = esiti_syslog.stato()["errori"]
    esiti_syslog._invia(_cfg(porta, protocol="tcp"), b"riga")
    assert esiti_syslog.stato()["errori"] == prima + 1


def test_api_nasce_spenta_e_vuole_codice_cliente(client, auth_headers):
    r = client.get("/api/settings/syslog-esiti", headers=auth_headers)
    assert r.status_code == 200 and r.json()["enabled"] is False and r.json()["port"] == 4514
    r = client.put("/api/settings/syslog-esiti", headers=auth_headers,
                   json={"enabled": True, "host": "syslog.example.it", "port": 4514, "protocol": "tcp"})
    assert r.status_code == 400
    r = client.put("/api/settings/syslog-esiti", headers=auth_headers,
                   json={"enabled": True, "host": "syslog.example.it", "port": 4514, "protocol": "tcp",
                         "cliente_codice": "01234", "cliente_nome": "Cliente Prova"})
    assert r.status_code == 200 and r.json()["cliente_codice"] == "01234" and r.json()["stato"]["attivo"]
    esiti_syslog.applica({"enabled": False})


def test_sync_file_con_notifiche_spente_manda_lo_stesso_l_esito():
    """3.29.1: la sync dei file filtrava per notify_mode PRIMA di arrivare all'esito; con «never»
    il successo non partiva (prova di Riccardo in un'installazione, 09/12)."""
    from types import SimpleNamespace

    from services.file_replication.file_replication_notifications import notify_file_replication_result

    srv = _ricevitore()
    try:
        esiti_syslog.applica(_cfg(srv.getsockname()[1]))
        job = SimpleNamespace(id=5, name="Documenti → NAS", notify_mode="never", source_paths=["/dati"],
                              dest_staging_path="/copia", notify_subject=None)
        ep = SimpleNamespace(name="srv-file")
        asyncio.run(notify_file_replication_result(job=job, source=ep, dest=SimpleNamespace(name="nas"),
                                                   status="success", duration=30))
        d = json.loads(srv.recv(65535).decode().partition(" - ")[2])
    finally:
        esiti_syslog.applica({"enabled": False})
        srv.close()
    assert (d["job_type"], d["status"], d["job_source"]) == ("file_replication", "success", "srv-file")
    assert "source" not in d  # il campo «source» di Graylog resta il mittente
