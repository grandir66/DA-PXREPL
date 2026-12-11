"""Rilievi 5, 6, 9 dell'11/12/2026: scelte che non cambiano il comportamento se non richiesto."""

import pytest

from services import archivio_cifrato as ac
from services import chiavi_nodi


def test_export_cifrato_si_apre_solo_con_la_password():
    dati = b"\x1f\x8b" + b"contenuto" * 100
    cifrato = ac.cifra(dati, "una password lunga")
    assert ac.e_cifrato(cifrato) and not ac.e_cifrato(dati) and b"contenuto" not in cifrato
    assert ac.decifra(cifrato, "una password lunga") == dati
    with pytest.raises(ac.PasswordSbagliata):
        ac.decifra(cifrato, "un'altra password")


def test_ssh_fra_nodi_di_serie_resta_com_era(monkeypatch):
    monkeypatch.delenv("DAPX_SSH_VERIFICA_NODI", raising=False)
    assert chiavi_nodi.opz_controllo() == "StrictHostKeyChecking=no"
    assert chiavi_nodi.opz_file_noti() == "UserKnownHostsFile=/dev/null"
    monkeypatch.setenv("DAPX_SSH_VERIFICA_NODI", "1")
    assert chiavi_nodi.opz_controllo() == "StrictHostKeyChecking=accept-new"
    assert "/dev/null" not in chiavi_nodi.opz_file_noti()


def test_comando_ssh_della_replica_file(monkeypatch):
    from services.file_replication import direct_stream

    monkeypatch.delenv("DAPX_SSH_VERIFICA_NODI", raising=False)
    import inspect
    assert "chiavi_nodi.opz_controllo()" in inspect.getsource(direct_stream)


def test_pbs_impronta_sulla_connessione_vera():
    import aiohttp
    from services.pbs_service import pbs_service

    fp = ":".join(["ab"] * 32)
    assert isinstance(pbs_service._ssl_per(fp), aiohttp.Fingerprint)
    assert not isinstance(pbs_service._ssl_per(None), aiohttp.Fingerprint)   # senza impronta: come prima
    assert not isinstance(pbs_service._ssl_per("non-una-impronta"), aiohttp.Fingerprint)
