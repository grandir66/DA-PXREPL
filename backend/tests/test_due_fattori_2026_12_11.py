"""Verifica in due passaggi (TOTP) per entrare nell'interfaccia — 11/12/2026.

Richiesta di Riccardo: «evitare di far accedere all'interfaccia solo con la
password di utenti: un'opzione abilitabile utente per utente». Zona rossa
(autenticazione, gettoni, segreti). Decisioni e disegno in
docs/superpowers/plans/2026-12-11-verifica-in-due-passaggi.md.

Cosa proteggono queste prove:
- chi non ha la 2FA entra come prima (la risposta del login non cambia);
- chi ce l'ha non riceve gettoni finché non scrive un codice giusto;
- codice sbagliato, scaduto, riusato, sfida scaduta o esaurita: rifiutati;
- il segreto sta cifrato nel database e non finisce nei log;
- accendere, spegnere o azzerare la 2FA rende inutili i gettoni di prima
  (un gettone di rinnovo vale 7 giorni: senza revoca, chi è entrato con la
  sola password resterebbe dentro).
"""

import logging

import pytest
from sqlalchemy.orm import sessionmaker

from database import AuditLog, User, set_config_value
from services import due_fattori as df
from services.auth_service import auth_service

# RFC 6238, appendice B: segreto ASCII "12345678901234567890" in base32.
SEGRETO_RFC = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
ORA = 1_765_000_000.0  # un istante fisso, a metà di un passo da 30 s
ORA = ORA - (ORA % 30) + 10


@pytest.fixture(autouse=True)
def _pulizia(monkeypatch):
    """Limite per IP e sfide sono in memoria: ogni prova parte pulita."""
    from routers import auth as auth_router

    auth_router._LOGIN_FAIL.clear()
    df.sfide.svuota()
    df.attese_profilo.svuota()
    df._errori_utente.clear()
    monkeypatch.setattr(df, "_adesso", lambda: ORA)
    yield
    auth_router._LOGIN_FAIL.clear()
    df.sfide.svuota()
    df.attese_profilo.svuota()
    df._errori_utente.clear()


def _codice(segreto, delta_passi=0):
    return df.codice_al_passo(segreto, df.passo_corrente(ORA) + delta_passi)


def _accendi(db, user, segreto=None):
    """Accende la 2FA direttamente nel database (come dopo una configurazione)."""
    segreto = segreto or df.genera_segreto()
    user.totp_segreto = df.cifra_segreto(segreto)
    user.totp_attiva = True
    db.commit()
    return segreto


def _login(client, username="admin", password="Admin123!"):
    return client.post("/api/auth/login", json={"username": username, "password": password})


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------- TOTP


class TestTotp:
    def test_vettori_rfc6238(self):
        attesi = {
            59: "94287082",
            1111111109: "07081804",
            1111111111: "14050471",
            1234567890: "89005924",
            2000000000: "69279037",
            20000000000: "65353130",
        }
        for t, codice in attesi.items():
            assert df.codice_al_passo(SEGRETO_RFC, t // 30, cifre=8) == codice

    def test_finestra_30_secondi_si_60_no(self):
        s = df.genera_segreto()
        assert df.verifica_codice(s, _codice(s, -1)) is not None
        assert df.verifica_codice(s, _codice(s, +1)) is not None
        assert df.verifica_codice(s, _codice(s, -2)) is None
        assert df.verifica_codice(s, _codice(s, +2)) is None

    def test_stesso_codice_due_volte_rifiutato(self):
        s = df.genera_segreto()
        passo = df.verifica_codice(s, _codice(s))
        assert passo is not None
        assert df.verifica_codice(s, _codice(s), ultimo_passo=passo) is None

    def test_codice_malformato(self):
        s = df.genera_segreto()
        for c in ("", "12345", "1234567", "abcdef", None):
            assert df.verifica_codice(s, c) is None

    def test_uri_otpauth(self):
        uri = df.uri_otpauth("ABC", "mario", "192.168.0.1")
        assert uri.startswith("otpauth://totp/DA-PXREPL:mario%40192.168.0.1?")
        assert "secret=ABC" in uri and "issuer=DA-PXREPL" in uri


# ---------------------------------------------------------------- segreto


class TestSegreto:
    def test_cifrato_e_decifrato(self):
        s = df.genera_segreto()
        cifrato = df.cifra_segreto(s)
        assert cifrato.startswith("enc:v1:") and s not in cifrato
        assert df.decifra_segreto(cifrato) == s

    def test_cifratura_guasta_non_salva_in_chiaro(self, monkeypatch):
        monkeypatch.setattr(df, "encrypt_secret", lambda v: v)  # il ripiego di secrets.py
        with pytest.raises(df.CifraturaNonDisponibile):
            df.cifra_segreto("SEGRETO")

    def test_valore_in_chiaro_o_rovinato_illeggibile(self):
        with pytest.raises(df.SegretoIlleggibile):
            df.decifra_segreto("SEGRETOINCHIARO")
        with pytest.raises(df.SegretoIlleggibile):
            df.decifra_segreto("enc:v1:rovinato")


# ---------------------------------------------------------------- login


class TestLogin:
    def test_senza_2fa_entra_come_oggi(self, client, admin_user):
        r = _login(client)
        assert r.status_code == 200
        dati = r.json()
        assert dati["access_token"] and dati["refresh_token"]
        assert "secondo_fattore" not in dati

    def test_con_2fa_niente_gettoni_al_primo_passo(self, client, db, admin_user):
        _accendi(db, admin_user)
        r = _login(client)
        assert r.status_code == 200
        dati = r.json()
        assert dati["secondo_fattore"] == "codice"
        assert dati["sfida"] and dati["scade_tra"] == 300
        assert "access_token" not in dati and "refresh_token" not in dati

    def test_password_sbagliata_resta_come_oggi(self, client, db, admin_user):
        _accendi(db, admin_user)
        assert _login(client, password="Sbagliata1!").status_code == 401

    def test_codice_giusto_entra(self, client, db, admin_user):
        s = _accendi(db, admin_user)
        sfida = _login(client).json()["sfida"]
        r = client.post("/api/auth/login/codice", json={"sfida": sfida, "codice": _codice(s)})
        assert r.status_code == 200, r.text
        token = r.json()["access_token"]
        assert client.get("/api/auth/me", headers=_bearer(token)).status_code == 200
        # la sfida vale una volta sola
        r2 = client.post("/api/auth/login/codice", json={"sfida": sfida, "codice": _codice(s, 1)})
        assert r2.status_code == 401

    def test_codice_sbagliato(self, client, db, admin_user):
        s = _accendi(db, admin_user)
        sfida = _login(client).json()["sfida"]
        sbagliato = "000000" if _codice(s) != "000000" else "111111"
        r = client.post("/api/auth/login/codice", json={"sfida": sfida, "codice": sbagliato})
        assert r.status_code == 401
        assert r.json()["detail"] == "Codice non valido"
        assert r.headers["X-Tentativi-Rimasti"] == "4"
        assert db.query(AuditLog).filter(AuditLog.action == "login_2fa_failed").count() == 1

    def test_cinque_sbagliati_sfida_morta(self, client, db, admin_user):
        s = _accendi(db, admin_user)
        sfida = _login(client).json()["sfida"]
        giusto = _codice(s)
        sbagliato = "000000" if giusto != "000000" else "111111"
        for _ in range(5):
            r = client.post("/api/auth/login/codice", json={"sfida": sfida, "codice": sbagliato})
        assert r.status_code == 401
        r = client.post("/api/auth/login/codice", json={"sfida": sfida, "codice": giusto})
        assert r.status_code == 401
        assert r.json()["detail"] == "Verifica scaduta: rifai il login"

    def test_sfida_scaduta(self, client, db, admin_user, monkeypatch):
        s = _accendi(db, admin_user)
        sfida = _login(client).json()["sfida"]
        monkeypatch.setattr(df, "_adesso", lambda: ORA + 301)
        codice = df.codice_al_passo(s, df.passo_corrente(ORA + 301))
        r = client.post("/api/auth/login/codice", json={"sfida": sfida, "codice": codice})
        assert r.status_code == 401
        assert r.json()["detail"] == "Verifica scaduta: rifai il login"

    def test_codice_scaduto(self, client, db, admin_user):
        s = _accendi(db, admin_user)
        sfida = _login(client).json()["sfida"]
        r = client.post("/api/auth/login/codice", json={"sfida": sfida, "codice": _codice(s, -3)})
        assert r.status_code == 401
        assert r.json()["detail"] == "Codice non valido"

    def test_codice_gia_usato_rifiutato(self, client, db, admin_user):
        s = _accendi(db, admin_user)
        sfida = _login(client).json()["sfida"]
        assert client.post("/api/auth/login/codice", json={"sfida": sfida, "codice": _codice(s)}).status_code == 200
        sfida2 = _login(client).json()["sfida"]
        r = client.post("/api/auth/login/codice", json={"sfida": sfida2, "codice": _codice(s)})
        assert r.status_code == 401

    def test_codice_di_recupero_vale_una_volta(self, client, db, admin_user):
        _accendi(db, admin_user)
        codici = df.sostituisci_codici_recupero(db, admin_user)
        db.commit()
        assert len(codici) == 10
        sfida = _login(client).json()["sfida"]
        r = client.post("/api/auth/login/codice", json={"sfida": sfida, "codice": codici[0].lower()})
        assert r.status_code == 200, r.text
        assert df.codici_rimasti(db, admin_user) == 9
        sfida2 = _login(client).json()["sfida"]
        r = client.post("/api/auth/login/codice", json={"sfida": sfida2, "codice": codici[0]})
        assert r.status_code == 401

    def test_sfida_non_vale_come_gettone(self, client, db, admin_user):
        _accendi(db, admin_user)
        sfida = _login(client).json()["sfida"]
        assert client.get("/api/auth/me", headers=_bearer(sfida)).status_code == 401
        assert client.post("/api/auth/refresh", headers=_bearer(sfida)).status_code == 401

    def test_segreto_illeggibile_ferma_il_login(self, client, db, admin_user):
        admin_user.totp_segreto = "enc:v1:rovinato"
        admin_user.totp_attiva = True
        db.commit()
        sfida = _login(client).json()["sfida"]
        r = client.post("/api/auth/login/codice", json={"sfida": sfida, "codice": "123456"})
        assert r.status_code == 403
        assert "illeggibile" in r.json()["detail"]


# ---------------------------------------------------------------- obbligo


class TestObbligo:
    def _configura(self, client, sfida):
        r = client.post("/api/auth/login/configura", json={"sfida": sfida})
        assert r.status_code == 200, r.text
        dati = r.json()
        assert dati["uri"].startswith("otpauth://totp/")
        return dati["segreto"]

    def test_utente_imposto_deve_configurare(self, client, db, admin_user):
        admin_user.totp_imposta = True
        db.commit()
        dati = _login(client).json()
        assert dati["secondo_fattore"] == "configura"
        assert "access_token" not in dati
        segreto = self._configura(client, dati["sfida"])
        r = client.post(
            "/api/auth/login/configura/conferma",
            json={"sfida": dati["sfida"], "codice": _codice(segreto)},
        )
        assert r.status_code == 200, r.text
        risposta = r.json()
        assert risposta["access_token"] and len(risposta["codici_recupero"]) == 10
        db.refresh(admin_user)
        assert admin_user.totp_attiva is True
        assert admin_user.totp_segreto.startswith("enc:v1:")
        assert segreto not in admin_user.totp_segreto

    def test_configura_codice_sbagliato_non_accende(self, client, db, admin_user):
        admin_user.totp_imposta = True
        db.commit()
        sfida = _login(client).json()["sfida"]
        segreto = self._configura(client, sfida)
        sbagliato = "000000" if _codice(segreto) != "000000" else "111111"
        r = client.post("/api/auth/login/configura/conferma", json={"sfida": sfida, "codice": sbagliato})
        assert r.status_code == 401
        db.refresh(admin_user)
        assert not admin_user.totp_attiva and admin_user.totp_segreto is None

    def test_cifratura_guasta_non_accende(self, client, db, admin_user, monkeypatch):
        admin_user.totp_imposta = True
        db.commit()
        sfida = _login(client).json()["sfida"]
        segreto = self._configura(client, sfida)
        monkeypatch.setattr(df, "encrypt_secret", lambda v: v)
        r = client.post("/api/auth/login/configura/conferma", json={"sfida": sfida, "codice": _codice(segreto)})
        assert r.status_code == 500
        db.refresh(admin_user)
        assert admin_user.totp_segreto is None and not admin_user.totp_attiva

    def test_obbligo_admin_operator(self, client, db, operator_user, viewer_user):
        set_config_value(db, df.CHIAVE_OBBLIGO, df.OBBLIGO_ADMIN_OPERATOR)
        assert _login(client, "operator", "Operator123!").json().get("secondo_fattore") == "configura"
        assert "access_token" in _login(client, "viewer", "Viewer123!").json()

    def test_obbligo_tutti(self, client, db, viewer_user):
        set_config_value(db, df.CHIAVE_OBBLIGO, df.OBBLIGO_TUTTI)
        assert _login(client, "viewer", "Viewer123!").json().get("secondo_fattore") == "configura"

    def test_valore_sconosciuto_vale_come_tutti(self, db, viewer_user):
        set_config_value(db, df.CHIAVE_OBBLIGO, "qualcosa")
        assert df.leggi_obbligo(db) == df.OBBLIGO_TUTTI
        assert df.obbligata(db, viewer_user) is True

    def test_obbligo_generale_rotta_admin(self, client, db, admin_user, admin_token, viewer_token):
        assert client.get("/api/auth/2fa/obbligo", headers=_bearer(admin_token)).json() == {"valore": "nessuno"}
        r = client.put("/api/auth/2fa/obbligo", json={"valore": "sbagliato"}, headers=_bearer(admin_token))
        assert r.status_code == 400
        r = client.put("/api/auth/2fa/obbligo", json={"valore": "tutti"}, headers=_bearer(admin_token))
        assert r.status_code == 200
        assert df.leggi_obbligo(db) == "tutti"
        # Dalla 3.50.0 l'obbligo generale revoca le sessioni di chi non ha ancora
        # l'autenticatore: il gettone del viewer non vale più (prima: 403).
        r = client.put("/api/auth/2fa/obbligo", json={"valore": "nessuno"}, headers=_bearer(viewer_token))
        assert r.status_code == 401


# ---------------------------------------------------------------- profilo


class TestProfilo:
    def _attiva(self, client, token):
        r = client.post("/api/auth/me/2fa/configura", headers=_bearer(token))
        assert r.status_code == 200, r.text
        segreto = r.json()["segreto"]
        r = client.post("/api/auth/me/2fa/conferma", json={"codice": _codice(segreto)}, headers=_bearer(token))
        assert r.status_code == 200, r.text
        return segreto, r.json()

    def test_stato_iniziale(self, client, admin_user, admin_token):
        r = client.get("/api/auth/me/2fa", headers=_bearer(admin_token))
        assert r.status_code == 200
        assert r.json()["attiva"] is False and r.json()["codici_rimasti"] == 0

    def test_attiva_dal_profilo_revoca_i_gettoni_vecchi(self, client, db, admin_user, admin_token):
        _segreto, dati = self._attiva(client, admin_token)
        assert len(dati["codici_recupero"]) == 10
        assert client.get("/api/auth/me", headers=_bearer(admin_token)).status_code == 401
        nuovo = dati["access_token"]
        stato = client.get("/api/auth/me/2fa", headers=_bearer(nuovo)).json()
        assert stato["attiva"] is True and stato["codici_rimasti"] == 10

    def test_disattiva_chiede_codice_valido(self, client, db, admin_user, admin_token):
        segreto, dati = self._attiva(client, admin_token)
        token = dati["access_token"]
        sbagliato = "000000" if _codice(segreto, 1) != "000000" else "111111"
        r = client.post("/api/auth/me/2fa/disattiva", json={"codice": sbagliato}, headers=_bearer(token))
        assert r.status_code == 400
        r = client.post("/api/auth/me/2fa/disattiva", json={"codice": _codice(segreto, 1)}, headers=_bearer(token))
        assert r.status_code == 200, r.text
        db.refresh(admin_user)
        assert not admin_user.totp_attiva and admin_user.totp_segreto is None
        assert df.codici_rimasti(db, admin_user) == 0

    def test_disattiva_rifiutata_se_imposta(self, client, db, admin_user, admin_token):
        segreto, dati = self._attiva(client, admin_token)
        admin_user.totp_imposta = True
        db.commit()
        r = client.post(
            "/api/auth/me/2fa/disattiva", json={"codice": _codice(segreto, 1)}, headers=_bearer(dati["access_token"])
        )
        assert r.status_code == 403
        db.refresh(admin_user)
        assert admin_user.totp_attiva

    def test_nuovi_codici_di_recupero(self, client, db, admin_user, admin_token):
        segreto, dati = self._attiva(client, admin_token)
        vecchi = dati["codici_recupero"]
        r = client.post(
            "/api/auth/me/2fa/codici-recupero", json={"codice": _codice(segreto, 1)},
            headers=_bearer(dati["access_token"]),
        )
        assert r.status_code == 200, r.text
        nuovi = r.json()["codici_recupero"]
        assert len(nuovi) == 10 and not set(nuovi) & set(vecchi)
        assert not df.usa_codice_recupero(db, admin_user, vecchi[0])


# ---------------------------------------------------------------- admin


class TestAdmin:
    def test_azzera_altro_utente_e_rinnovo_vecchio_non_vale(self, client, db, admin_token, operator_user):
        _accendi(db, operator_user)
        df.sostituisci_codici_recupero(db, operator_user)
        db.commit()
        rinnovo = auth_service.create_refresh_token(data={"sub": str(operator_user.id)})
        assert client.post("/api/auth/refresh", headers=_bearer(rinnovo)).status_code == 200
        r = client.post(f"/api/auth/users/{operator_user.id}/2fa/azzera", headers=_bearer(admin_token))
        assert r.status_code == 200, r.text
        db.refresh(operator_user)
        assert not operator_user.totp_attiva and operator_user.totp_segreto is None
        assert df.codici_rimasti(db, operator_user) == 0
        assert client.post("/api/auth/refresh", headers=_bearer(rinnovo)).status_code == 401
        # rientra con la sola password
        assert "access_token" in _login(client, "operator", "Operator123!").json()

    def test_non_azzera_se_stesso(self, client, db, admin_user, admin_token):
        _accendi(db, admin_user)
        r = client.post(f"/api/auth/users/{admin_user.id}/2fa/azzera", headers=_bearer(admin_token))
        assert r.status_code == 400
        db.refresh(admin_user)
        assert admin_user.totp_attiva

    def test_viewer_non_puo(self, client, db, admin_user, viewer_token):
        r = client.post(f"/api/auth/users/{admin_user.id}/2fa/azzera", headers=_bearer(viewer_token))
        assert r.status_code == 403
        r = client.put(f"/api/auth/users/{admin_user.id}/2fa", json={"imposta": True}, headers=_bearer(viewer_token))
        assert r.status_code == 403

    def test_imponi_e_togli(self, client, db, admin_token, operator_user):
        r = client.put(f"/api/auth/users/{operator_user.id}/2fa", json={"imposta": True}, headers=_bearer(admin_token))
        assert r.status_code == 200, r.text
        assert r.json()["totp_imposta"] is True and r.json()["totp_attiva"] is False
        assert _login(client, "operator", "Operator123!").json()["secondo_fattore"] == "configura"
        r = client.put(f"/api/auth/users/{operator_user.id}/2fa", json={"imposta": False}, headers=_bearer(admin_token))
        assert r.json()["totp_imposta"] is False
        assert "access_token" in _login(client, "operator", "Operator123!").json()

    def test_elenco_utenti_mostra_lo_stato(self, client, db, admin_user, admin_token, operator_user):
        _accendi(db, operator_user)
        utenti = {u["username"]: u for u in client.get("/api/auth/users", headers=_bearer(admin_token)).json()}
        assert utenti["operator"]["totp_attiva"] is True
        assert utenti["admin"]["totp_attiva"] is False
        assert "totp_segreto" not in utenti["operator"]


# ---------------------------------------------------------------- log


class TestNienteSegretiNeiLog:
    def test_attivazione_e_login(self, client, db, admin_user, caplog):
        caplog.set_level(logging.DEBUG)
        admin_user.totp_imposta = True
        db.commit()
        sfida = _login(client).json()["sfida"]
        r = client.post("/api/auth/login/configura", json={"sfida": sfida})
        segreto, uri = r.json()["segreto"], r.json()["uri"]
        r = client.post("/api/auth/login/configura/conferma", json={"sfida": sfida, "codice": _codice(segreto)})
        codici = r.json()["codici_recupero"]
        sfida2 = _login(client).json()["sfida"]
        client.post("/api/auth/login/codice", json={"sfida": sfida2, "codice": codici[0]})
        testo = caplog.text
        for vietato in [segreto, uri, "otpauth", *codici, sfida, sfida2]:
            assert vietato not in testo
        dettagli = " ".join(a.details or "" for a in db.query(AuditLog).all())
        for vietato in [segreto, *codici, sfida]:
            assert vietato not in dettagli


# ---------------------------------------------------------------- shell


class TestComandoShell:
    def _sessioni(self, monkeypatch, db):
        import database

        monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=db.get_bind()))

    def test_azzera_da_shell(self, monkeypatch, db, admin_user, capsys):
        import azzera_2fa

        _accendi(db, admin_user)
        df.sostituisci_codici_recupero(db, admin_user)
        db.commit()
        self._sessioni(monkeypatch, db)
        assert azzera_2fa.main(["admin"]) == 0
        db.expire_all()
        utente = db.query(User).filter(User.username == "admin").first()
        assert not utente.totp_attiva and utente.totp_segreto is None
        assert df.codici_rimasti(db, utente) == 0
        assert db.query(AuditLog).filter(AuditLog.action == "2fa_azzerata_da_shell").count() == 1
        assert "azzerata" in capsys.readouterr().out

    def test_utente_sconosciuto(self, monkeypatch, db, admin_user):
        import azzera_2fa

        self._sessioni(monkeypatch, db)
        assert azzera_2fa.main(["nessuno"]) == 1

    def test_elenca(self, monkeypatch, db, admin_user, operator_user, capsys):
        import azzera_2fa

        _accendi(db, operator_user)
        self._sessioni(monkeypatch, db)
        assert azzera_2fa.main(["--elenca"]) == 0
        uscita = capsys.readouterr().out
        assert "operator" in uscita and "admin" in uscita


# ---------------------------------------------------------------- dopo la revisione del ramo (11/12)


class TestDopoRevisione:
    """Quattro difetti trovati dal reviewer prima del rilascio 3.44.0."""

    def _sbagliato(self, s):
        return "000000" if _codice(s) != "000000" else "111111"

    def test_download_backup_rifiuta_gettoni_revocati_e_di_rinnovo(self, client, db, admin_user, admin_token):
        """Il download dei backup di configurazione (che contengono segreti) accettava
        qualsiasi JWT con «sub»: un gettone revocato o di rinnovo passava."""
        via = "/api/config-backup/download/nessuno.dapx-backup.tar.gz"
        # gettone buono: arriva fino al file (che non c'è)
        assert client.get(via, headers=_bearer(admin_token)).status_code == 404
        rinnovo = auth_service.create_refresh_token(data={"sub": str(admin_user.id)})
        assert client.get(via, headers=_bearer(rinnovo)).status_code == 401
        assert client.get(via, params={"token": rinnovo}).status_code == 401
        df.revoca_sessioni(db, admin_user)
        db.commit()
        assert client.get(via, headers=_bearer(admin_token)).status_code == 401
        assert client.get(via, params={"token": admin_token}).status_code == 401

    def test_limite_per_utente_resiste_al_login_di_un_altro(self, client, db, admin_user, operator_user):
        """Un login riuscito dallo stesso IP azzerava il contatore: i tentativi sul
        codice di un utente non avevano tetto."""
        s = _accendi(db, admin_user)
        for _ in range(2):
            sfida = _login(client).json()["sfida"]
            for _ in range(5):
                client.post("/api/auth/login/codice", json={"sfida": sfida, "codice": self._sbagliato(s)})
            assert "access_token" in _login(client, "operator", "Operator123!").json()
        sfida = _login(client).json()["sfida"]
        r = client.post("/api/auth/login/codice", json={"sfida": sfida, "codice": _codice(s)})
        assert r.status_code == 429
        assert r.json()["detail"] == "Troppi codici sbagliati per questo utente: riprova fra un quarto d'ora"
        # passato il quarto d'ora si entra
        df._errori_utente[admin_user.id] = [t - 901 for t in df._errori_utente[admin_user.id]]
        sfida = _login(client).json()["sfida"]
        r = client.post("/api/auth/login/codice", json={"sfida": sfida, "codice": _codice(s, 1)})
        assert r.status_code == 200, r.text

    def test_codice_di_recupero_senza_chiave_non_da_500(self, client, db, admin_user, monkeypatch):
        _accendi(db, admin_user)
        sfida = _login(client).json()["sfida"]
        monkeypatch.delenv("DAPX_SECRET_KEY", raising=False)
        monkeypatch.delenv("SANOID_MANAGER_SECRET_KEY", raising=False)
        r = client.post("/api/auth/login/codice", json={"sfida": sfida, "codice": "ABCD-EFGH"})
        assert r.status_code == 403
        assert "illeggibile" in r.json()["detail"]

    def test_configura_al_login_rifiutata_se_l_utente_l_ha_gia_accesa(self, client, db, admin_user):
        """Chi aveva la password ed era fermo a «configura» poteva sovrascrivere il segreto
        appena acceso dall'utente vero col proprio."""
        admin_user.totp_imposta = True
        db.commit()
        sfida = _login(client).json()["sfida"]
        r = client.post("/api/auth/login/configura", json={"sfida": sfida})
        segreto_intruso = r.json()["segreto"]
        segreto_vero = _accendi(db, admin_user)  # intanto l'utente vero la accende
        r = client.post("/api/auth/login/configura/conferma",
                        json={"sfida": sfida, "codice": _codice(segreto_intruso)})
        assert r.status_code == 401
        db.refresh(admin_user)
        assert df.decifra_segreto(admin_user.totp_segreto) == segreto_vero
