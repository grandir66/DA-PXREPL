"""Endpoint S3 e copia NAS → bucket: firma, motore, configurazione e comando di rclone."""

import datetime as dt

import pytest

from database import FileEndpoint, FileEndpointRole, FileEndpointType
from services.file_replication.endpoint_crypto import encrypt_password
from services.file_replication.s3_client import S3Browser, bucket_valido, firma_v4
from services.nas_sync import engine_rclone
from services.nas_sync.capabilities import ENGINE_RCLONE_S3, resolve_engine


def _nas():
    return FileEndpoint(
        name="nas", endpoint_type=FileEndpointType.QNAP, role=FileEndpointRole.SOURCE,
        host="10.0.0.1", port=8080, protocol="api", username="u",
        password_enc=encrypt_password("pw"),
    )


def _s3():
    return FileEndpoint(
        name="b", endpoint_type=FileEndpointType.S3, role=FileEndpointRole.DESTINATION,
        host="s3.example.net", port=443, protocol="s3", username="AK",
        password_enc=encrypt_password("SK"), base_path="copie-nas",
        extra_config={"region": "eu-central-1"},
    )


def test_firma_v4_esempio_della_documentazione_aws():
    # Esempio «GET Bucket Lifecycle» della documentazione di SigV4 per S3.
    h = firma_v4(
        "GET", "examplebucket.s3.amazonaws.com", "/", {"lifecycle": ""}, b"",
        chiave="AKIAIOSFODNN7EXAMPLE", segreto="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        regione="us-east-1", adesso=dt.datetime(2013, 5, 24, tzinfo=dt.timezone.utc),
    )
    assert h["authorization"].endswith(
        "Signature=fea454ca298b7da1c68078a5d1bdbfbbe0d65c699e0f91ac7a200a0136783543"
    )


def test_bucket_valido():
    assert bucket_valido("copie-nas")
    assert not bucket_valido("Copie Nas")
    assert not bucket_valido("a/b")


def test_verso_s3_un_solo_motore_e_mai_origine():
    assert resolve_engine("auto", _nas(), _s3())[0] == ENGINE_RCLONE_S3
    assert resolve_engine("direct_rsync", _nas(), _s3())[0] == ENGINE_RCLONE_S3
    with pytest.raises(ValueError):
        resolve_engine("auto", _s3(), _nas())


def test_configurazione_rclone_per_s3(monkeypatch, tmp_path):
    monkeypatch.setattr(engine_rclone, "_obscure", lambda p: "OSC")
    cfg, _, dest = engine_rclone.build_rclone_config(_nas(), _s3())
    try:
        testo = open(cfg).read()
    finally:
        import os
        os.unlink(cfg)
    sezione = testo.split(f"[{dest}]")[1]
    assert "type = s3" in sezione
    assert "endpoint = https://s3.example.net\n" in sezione
    assert "region = eu-central-1" in sezione
    assert "secret_access_key = SK" in sezione


def test_comando_rclone_verso_s3_senza_cartelle_vuote():
    cmd = engine_rclone.build_rclone_cmd(
        "a:x", "b:y", delete_on_dest=False, size_only=False,
        bandwidth_limit_kb=None, filter_file=None, verso_s3=True,
    )
    assert "--create-empty-src-dirs" not in cmd
    cmd = engine_rclone.build_rclone_cmd(
        "a:x", "b:y", delete_on_dest=False, size_only=False,
        bandwidth_limit_kb=None, filter_file=None,
    )
    assert cmd[4] == "--create-empty-src-dirs"


def test_descrizione_dello_stato():
    assert "COMPLIANCE di 30 giorni" in S3Browser.descrivi(
        {"versioni": "attive", "blocco": True, "modo": "COMPLIANCE", "giorni": 30}
    )
    assert "nessun blocco" in S3Browser.descrivi(
        {"versioni": "off", "blocco": False, "modo": None, "giorni": None}
    )


# ---- ripristino dal bucket

from datetime import datetime, timezone  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from services.nas_sync import ripristino  # noqa: E402


def _job():
    return SimpleNamespace(source_paths=["/Dati/Ufficio"], dest_base_path="/nas-ufficio")


def _prepara(monkeypatch, **kw):
    monkeypatch.setattr(engine_rclone, "_obscure", lambda p: "OSC")
    argomenti = dict(
        cartella="/Dati/Ufficio", sottocartella="", dest_path="/Dati/ripristino-20261210",
        alla_data=None, prova_a_vuoto=False,
    )
    argomenti.update(kw)
    cmd, cfg, descrizione = ripristino.prepara(_job(), _s3(), _nas(), **argomenti)
    import os
    os.unlink(cfg)
    return cmd, descrizione


def test_ripristino_copia_dal_bucket_al_nas_e_non_cancella(monkeypatch):
    cmd, _ = _prepara(monkeypatch, sottocartella="Contratti")
    assert cmd[:2] == ["rclone", "copy"]  # mai «sync»: sul NAS non si cancella niente
    assert cmd[2] == "nas2_dest:copie-nas/nas-ufficio/Dati/Ufficio/Contratti"
    assert cmd[3] == "nas2_source:Dati/ripristino-20261210"
    assert "--dry-run" not in cmd and "--delete-after" not in cmd


def test_ripristino_a_una_data_solo_se_rclone_lo_sa(monkeypatch):
    quando = datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(ripristino, "rclone_sa_la_data", lambda: False)
    with pytest.raises(ValueError, match="rclone più recente"):
        _prepara(monkeypatch, alla_data=quando)
    monkeypatch.setattr(ripristino, "rclone_sa_la_data", lambda: True)
    cmd, _ = _prepara(monkeypatch, alla_data=quando, prova_a_vuoto=True)
    assert cmd[cmd.index("--s3-version-at") + 1] == "2026-12-01T08:00:00Z"
    assert cmd[-1] == "--dry-run"


def test_ripristino_rifiuta_cartelle_estranee_e_percorsi_che_escono(monkeypatch):
    with pytest.raises(ValueError):
        _prepara(monkeypatch, cartella="/Altro")
    with pytest.raises(ValueError):
        _prepara(monkeypatch, dest_path="")
    with pytest.raises(ValueError):
        _prepara(monkeypatch, sottocartella="../../etc")


# ---- scadenza delle versioni vecchie

import asyncio  # noqa: E402


class _Risposta:
    def __init__(self, codice, testo=""):
        self.status_code, self.text = codice, testo


def _browser_finto(monkeypatch, lifecycle_xml):
    b = S3Browser("s3.example.net", 443, "AK", "SK", "copie-nas")
    chiamate = []

    async def _chiama(metodo, query, corpo=b"", intestazioni_extra=None):
        chiamate.append((metodo, tuple(query), corpo))
        if metodo == "GET" and "lifecycle" in query:
            return _Risposta(200, lifecycle_xml) if lifecycle_xml else _Risposta(404)
        return _Risposta(200)

    monkeypatch.setattr(b, "_chiama", _chiama)
    return b, chiamate


def test_scadenza_scrive_la_nostra_regola(monkeypatch):
    b, chiamate = _browser_finto(monkeypatch, None)
    asyncio.run(b.imposta_scadenza(90))
    metodo, query, corpo = chiamate[-1]
    assert (metodo, query) == ("PUT", ("lifecycle",))
    assert b"<ID>dapx-versioni-vecchie</ID>" in corpo
    assert b"<NoncurrentDays>90</NoncurrentDays>" in corpo


def test_scadenza_non_sovrascrive_le_regole_altrui(monkeypatch):
    xml = (
        '<LifecycleConfiguration xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
        "<Rule><ID>del-fornitore</ID><Status>Enabled</Status></Rule></LifecycleConfiguration>"
    )
    b, chiamate = _browser_finto(monkeypatch, xml)
    with pytest.raises(ValueError, match="del-fornitore"):
        asyncio.run(b.imposta_scadenza(90))
    assert all(m == "GET" for m, _, _ in chiamate)  # niente è stato scritto


def test_scadenza_letta_e_tolta(monkeypatch):
    xml = (
        '<LifecycleConfiguration xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><Rule>'
        "<ID>dapx-versioni-vecchie</ID><NoncurrentVersionExpiration><NoncurrentDays>45</NoncurrentDays>"
        "</NoncurrentVersionExpiration></Rule></LifecycleConfiguration>"
    )
    b, chiamate = _browser_finto(monkeypatch, xml)
    assert asyncio.run(b._regole_scadenza()) == (45, [])
    asyncio.run(b.imposta_scadenza(0))
    assert chiamate[-1][0] == "DELETE"


# ---- un bucket per NAS, una cartella per job

from services.nas_sync.destinazione_s3 import cartella_dal_nome, controlla_destinazione  # noqa: E402


def test_cartella_dal_nome_del_job():
    assert cartella_dal_nome("Ufficio Tecnico (dati)") == "ufficio-tecnico-dati"
    assert cartella_dal_nome("Contabilità 2026") == "contabilita-2026"
    with pytest.raises(ValueError):
        cartella_dal_nome("—")


class _Db:
    """Sessione finta: restituisce i job dati per NasSyncJob e un NAS per FileEndpoint."""

    def __init__(self, job):
        self._job = job

    def query(self, modello):
        righe = self._job if modello.__name__ == "NasSyncJob" else [SimpleNamespace(name="NAS vecchio", host="h")]
        return SimpleNamespace(filter=lambda *a: SimpleNamespace(all=lambda: righe, first=lambda: righe[0]))


def test_un_bucket_serve_un_solo_nas_e_una_cartella_un_solo_job():
    esistente = SimpleNamespace(source_endpoint_id=1, dest_base_path="/ufficio", name="Ufficio")
    controlla_destinazione(_Db([esistente]), 1, 9, "contabilita")  # stesso NAS, altra cartella: va bene
    with pytest.raises(ValueError, match="ogni NAS ha il suo bucket"):
        controlla_destinazione(_Db([esistente]), 2, 9, "contabilita")
    with pytest.raises(ValueError, match="già del job «Ufficio»"):
        controlla_destinazione(_Db([esistente]), 1, 9, "ufficio")
