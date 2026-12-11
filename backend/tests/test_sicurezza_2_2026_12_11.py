"""Seconda serie di correzioni di sicurezza dell'11/12/2026 (rilievi A4, A6, A9)."""

import paramiko
import pytest

from services import chiavi_nodi


@pytest.fixture
def file_chiavi(tmp_path, monkeypatch):
    f = tmp_path / "known_hosts_nodi"
    monkeypatch.setenv("DAPX_KNOWN_HOSTS", str(f))
    monkeypatch.setattr(chiavi_nodi, "_DI_SISTEMA", ())
    return f


def test_la_chiave_si_ricorda_al_primo_contatto_e_una_diversa_si_rifiuta(file_chiavi):
    vera = paramiko.RSAKey.generate(1024)
    falsa = paramiko.RSAKey.generate(1024)
    regola = chiavi_nodi.RicordaAlPrimoContatto()

    regola.missing_host_key(paramiko.SSHClient(), "10.0.0.7", vera)
    assert file_chiavi.exists() and (file_chiavi.stat().st_mode & 0o777) == 0o600

    # contatto successivo: la chiave nota è caricata nel client, paramiko la verifica
    client = paramiko.SSHClient()
    chiavi_nodi.prepara(client)
    assert client.get_host_keys().check("10.0.0.7", vera)
    assert not client.get_host_keys().check("10.0.0.7", falsa)
    with pytest.raises(paramiko.BadHostKeyException):
        regola.missing_host_key(paramiko.SSHClient(), "10.0.0.7", falsa)


def test_dimentica_toglie_solo_quel_nodo(file_chiavi, monkeypatch):
    monkeypatch.setattr(chiavi_nodi.subprocess, "run",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("niente ssh-keygen")))
    regola = chiavi_nodi.RicordaAlPrimoContatto()
    k1, k2 = paramiko.RSAKey.generate(1024), paramiko.RSAKey.generate(1024)
    regola.missing_host_key(paramiko.SSHClient(), "10.0.0.7", k1)
    regola.missing_host_key(paramiko.SSHClient(), "[10.0.0.8]:2222", k2)

    assert chiavi_nodi.dimentica("10.0.0.8", 2222) is True
    assert chiavi_nodi.dimentica("10.0.0.8", 2222) is False
    client = paramiko.SSHClient()
    chiavi_nodi.prepara(client)
    assert client.get_host_keys().check("10.0.0.7", k1)
    assert client.get_host_keys().lookup("[10.0.0.8]:2222") is None


def test_gettoni_con_pyjwt():
    from services.auth_service import auth_service
    import jwt

    assert jwt.__name__ == "jwt" and hasattr(jwt, "PyJWTError")
    t = auth_service.create_access_token({"sub": "7", "ver": 2})
    ok, dati = auth_service.verify_token(t)
    assert ok and dati["sub"] == "7" and dati["type"] == "access" and dati["ver"] == 2
    assert auth_service.verify_token(t[:-3] + "abc") == (False, None)
    assert auth_service.verify_token(jwt.encode({"sub": "7"}, "altra-chiave", algorithm="HS256")) == (False, None)


def test_il_download_non_accetta_il_gettone_nell_indirizzo():
    import inspect
    from routers import auth, config_backup

    assert "token" not in inspect.signature(config_backup.download_backup).parameters
    assert not hasattr(auth, "get_current_user_from_query")
