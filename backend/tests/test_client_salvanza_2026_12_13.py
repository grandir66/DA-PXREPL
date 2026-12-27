"""Client Salvanza preparati da DA-PXREPL (3.51.0).

Riccardo, 13/12/2026: «semplificare l'install e la config dei client». Il segreto del gettone
non deve mai entrare nel database né nei log; una chiave che non si decifra non deve finire in
un pacchetto (backup illeggibili); i nomi che entrano nei comandi sul PBS sono controllati.
"""
import io
import json
import logging
import zipfile
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from services.client_salvanza import installer, nomi, pacchetto
from services.client_salvanza import pbs as pbs_cs

SEGRETO = "segreto-di-prova-1234567890"
CHIAVE = {"kdf": None, "created": "2026-12-13T00:00:00+01:00", "modified": "2026-12-13T00:00:00+01:00",
          "data": "QUJD", "fingerprint": "aa:bb:cc"}


# ------------------------------------------------------------- nomi e comandi

@pytest.mark.parametrize("cattivo", ["a;rm -rf /", "ACME$(x)", "", "-x", "a b", "a/b", "x" * 40])
def test_codice_cliente_rifiuta_ciò_che_non_è_previsto(cattivo):
    with pytest.raises(HTTPException):
        nomi.codice_cliente(cattivo)


def test_codice_cliente_minuscolo_e_nomi_derivati():
    c = nomi.codice_cliente(" Acme-01 ")
    assert c == "acme-01"
    assert nomi.namespace(c) == "acme-01"
    assert nomi.gettone(c, "PC-01") == "acme-01@pbs!PC-01"


@pytest.mark.parametrize("cattivo", ["pc;id", "pc 1", "-pc", "pc$x", ""])
def test_nome_pc_rifiuta(cattivo):
    with pytest.raises(HTTPException):
        nomi.nome_pc(cattivo)


def test_comando_cliente_ha_i_passi_e_il_permesso_su_utente():
    cmd = pbs_cs.comando_cliente("Synology", "acme", "Acme Srl")
    assert "set -e" in cmd
    assert "namespace --name acme" in cmd and "--parent" not in cmd
    assert "acl update /datastore/Synology/acme DatastoreBackup --auth-id acme@pbs" in cmd
    assert "key create \"$T/chiave.json\" --kdf none" in cmd
    # il namespace si rilegge dopo la creazione, perché l'esito di api create non vale
    assert cmd.count("namespace --output-format json") >= 2


def test_comando_pc_dà_il_permesso_al_gettone_e_lo_toglie_se_fallisce():
    cmd = pbs_cs.comando_pc("Synology", "acme", "PC-01")
    assert "generate-token acme@pbs PC-01" in cmd
    assert "--auth-id 'acme@pbs!PC-01'" in cmd
    assert "delete-token acme@pbs PC-01" in cmd


def test_comando_revoca_toglie_permesso_e_gettone_e_ricontrolla():
    cmd = pbs_cs.comando_revoca("Synology", "acme", "PC-01")
    assert "--delete" in cmd and "delete-token acme@pbs PC-01" in cmd
    assert "gettone ancora presente" in cmd


def test_leggi_esito_prende_l_ultima_riga():
    out = "rumore\nDAPX-ESITO:{\"tokenid\": \"x\", \"value\": \"y\"}\n"
    assert pbs_cs.leggi_esito(out) == {"tokenid": "x", "value": "y"}
    with pytest.raises(pbs_cs.ErrorePBS):
        pbs_cs.leggi_esito("niente")


def test_errore_del_pbs_non_mostra_righe_strane():
    assert pbs_cs._errore_leggibile("a\nnamespace del cliente non creato") == "namespace del cliente non creato"
    assert pbs_cs._errore_leggibile('{"value": "segreto"}') == "errore sul PBS"


# ------------------------------------------------------------- pacchetto

def _imp():
    return pacchetto.impostazioni(codice="acme", nome_cliente="Acme Srl", host_pbs="192.168.16.123",
                                  impronta_cert="77:e4", tokenid="acme@pbs!PC-01", segreto=SEGRETO,
                                  datastore="Synology")


def test_impostazioni_nel_formato_di_salvanza():
    imp = _imp()
    s = imp["config"]["pbs_servers"]["domarc"]
    assert imp["bundleVersion"] == 1 and imp["config"]["default_pbs_id"] == "domarc"
    assert s["baseurl"] == "https://192.168.16.123:8007"
    assert s["namespace"] == "acme" and s["authid"] == "acme@pbs!PC-01"
    assert s["encryption_key_file"] == r"C:\ProgramData\Salvanza\chiavi\chiave-acme.json"
    job = imp["scheduledJobs"][0]
    assert job["backupId"] == "" and job["pbsServerId"] == "domarc"
    assert job["backupDirs"] == ["C:\\Users"] and "*\\Downloads" in job["excludeList"]


def test_installa_cmd_copia_la_chiave_installa_e_cancella_le_impostazioni():
    cmd = pacchetto.installa_cmd("acme", "Salvanza-2.1.0-windows-x64.msi")
    assert "\r\n" in cmd
    i_copia = cmd.index("copy /y")
    i_msi = cmd.index("msiexec /i")
    i_del = cmd.index('del /f /q "%DIR%impostazioni.json"')
    assert i_copia < i_msi < i_del
    assert 'CONFIGFILE="%DIR%impostazioni.json"' in cmd
    assert "net session" in cmd


def test_zip_contiene_i_cinque_file(tmp_path):
    msi = tmp_path / "Salvanza-2.1.0-windows-x64.msi"
    msi.write_bytes(b"MSI")
    dati = pacchetto.componi_zip(codice="acme", pc="PC-01", versione="2.1.0", percorso_msi=str(msi),
                                 imp=_imp(), chiave=CHIAVE)
    z = zipfile.ZipFile(io.BytesIO(dati))
    assert sorted(z.namelist()) == sorted(["Salvanza-2.1.0-windows-x64.msi", "impostazioni.json",
                                           "chiave-acme.json", "installa.cmd", "LEGGIMI.txt"])
    assert json.loads(z.read("chiave-acme.json")) == CHIAVE


# ------------------------------------------------------------- installer

def test_impronta_attesa_da_sha256sums():
    sums = "abc  altro\n" + "a" * 64 + "  Salvanza-2.1.0-windows-x64.msi\n"
    assert installer.impronta_attesa(sums, "Salvanza-2.1.0-windows-x64.msi") == "a" * 64
    with pytest.raises(installer.ErroreInstaller):
        installer.impronta_attesa(sums, "Salvanza-9.9.9-windows-x64.msi")


def test_carica_a_mano_scarta_un_file_con_impronta_sbagliata(tmp_path):
    import hashlib
    with patch.object(installer, "cartella_base", return_value=str(tmp_path)):
        sums_bad = "0" * 64 + "  Salvanza-2.1.0-windows-x64.msi\n"
        with pytest.raises(installer.ErroreInstaller):
            installer.carica("2.1.0", b"contenuto", sums_bad)
        assert installer.msi_pronto("2.1.0") is None
        assert not [f for f in tmp_path.rglob("*") if f.is_file()]
        buono = hashlib.sha256(b"contenuto").hexdigest() + "  Salvanza-2.1.0-windows-x64.msi\n"
        percorso = installer.carica("2.1.0", b"contenuto", buono)
        assert installer.msi_pronto("2.1.0") == percorso
        (tmp_path / "2.1.0" / "Salvanza-2.1.0-windows-x64.msi").write_bytes(b"manomesso")
        assert installer.msi_pronto("2.1.0") is None


# ------------------------------------------------------------- rotte

@pytest.fixture
def pbs_node(db):
    from database import Node
    n = Node(name="PBS-DA", hostname="192.168.16.123", node_type="pbs", is_active=True)
    db.add(n)
    db.commit()
    db.refresh(n)
    return n


def _h(token):
    return {"Authorization": f"Bearer {token}"}


def test_rotte_solo_per_amministratori(client, operator_token):
    r = client.get("/api/client-salvanza/clienti", headers=_h(operator_token))
    assert r.status_code == 403


def test_nuovo_pc_segreto_mai_in_db_né_nei_log(client, db, admin_token, pbs_node, tmp_path, caplog):
    from database import SalvanzaCliente, SalvanzaPC, AuditLog
    import hashlib
    with patch.object(installer, "cartella_base", return_value=str(tmp_path)):
        installer.carica("2.1.0", b"MSI", hashlib.sha256(b"MSI").hexdigest() + "  Salvanza-2.1.0-windows-x64.msi\n")
        installer.scegli_versione(db, "2.1.0")
        with patch.object(pbs_cs, "crea_cliente", AsyncMock(return_value=(CHIAVE, "77:e4"))):
            r = client.post("/api/client-salvanza/clienti", headers=_h(admin_token),
                            json={"node_id": pbs_node.id, "datastore": "Synology", "codice": "acme", "nome": "Acme Srl"})
        assert r.status_code == 200, r.text
        cid = r.json()["id"]
        caplog.set_level(logging.DEBUG)
        crea = AsyncMock(return_value=("acme@pbs!PC-01", SEGRETO, "77:e4"))
        with patch.object(pbs_cs, "crea_pc", crea):
            r = client.post(f"/api/client-salvanza/clienti/{cid}/pc", headers=_h(admin_token), json={"nome": "PC-01"})
            assert r.status_code == 200, r.text
            assert not crea.called  # il gettone nasce al download, non alla creazione del link
            via = r.json()["link"].split("://", 1)[1].split("/", 1)[1]
            r = client.get("/" + via)  # senza accesso
            assert crea.call_count == 1
            # monouso: la seconda volta niente, e niente gettone nuovo
            assert client.get("/" + via).status_code == 404 and crea.call_count == 1
    assert r.status_code == 200, r.text
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert json.loads(z.read("impostazioni.json"))["config"]["pbs_servers"]["domarc"]["secret"] == SEGRETO
    # nel database niente segreto e niente chiave in chiaro
    for riga in db.query(SalvanzaPC).all() + db.query(SalvanzaCliente).all() + db.query(AuditLog).all():
        testo = json.dumps({k: str(v) for k, v in vars(riga).items() if not k.startswith("_")})
        assert SEGRETO not in testo and CHIAVE["data"] + '"' not in testo
    assert SEGRETO not in caplog.text
    c = db.query(SalvanzaCliente).first()
    assert c.chiave_cifrata.startswith("enc:v1:")


def test_chiave_che_non_si_decifra_blocca_il_pacchetto(client, db, admin_token, pbs_node):
    from database import SalvanzaCliente
    c = SalvanzaCliente(node_id=pbs_node.id, datastore="Synology", codice="acme", nome="Acme",
                        namespace="acme", utente_pbs="acme@pbs", chiave_cifrata="enc:v1:rotto")
    db.add(c)
    db.commit()
    r = client.get(f"/api/client-salvanza/clienti/{c.id}/chiave", headers=_h(admin_token))
    assert r.status_code == 500


def test_una_sola_configurazione_per_installazione(client, db, admin_token, pbs_node):
    """Riccardo, 13/12/2026: un'installazione è di un cliente solo, con un PBS."""
    with patch.object(pbs_cs, "crea_cliente", AsyncMock(return_value=(CHIAVE, "77:e4"))):
        r1 = client.post("/api/client-salvanza/clienti", headers=_h(admin_token),
                         json={"node_id": pbs_node.id, "datastore": "Synology", "codice": "pc"})
        r2 = client.post("/api/client-salvanza/clienti", headers=_h(admin_token),
                         json={"node_id": pbs_node.id, "datastore": "Synology", "codice": "altro"})
    assert r1.status_code == 200 and r1.json()["namespace"] == "pc" and r1.json()["utente_pbs"] == "pc@pbs"
    assert r2.status_code == 409


def test_link_sbagliato_o_scaduto_rifiutato(client, db, admin_token, pbs_node):
    """Rotta pubblica: link inventati o scaduti danno 404 e non toccano il PBS."""
    from database import SalvanzaCliente, SalvanzaPC, SalvanzaLink
    from routers import client_salvanza as rcs
    from datetime import datetime, timedelta
    c = SalvanzaCliente(node_id=pbs_node.id, datastore="Synology", codice="pc", nome="x",
                        namespace="pc", utente_pbs="pc@pbs", chiave_cifrata="enc:v1:x")
    db.add(c); db.commit()
    p = SalvanzaPC(cliente_id=c.id, nome="PC-02", token_id="pc@pbs!PC-02", stato="in_attesa")
    db.add(p); db.commit()
    db.add(SalvanzaLink(pc_id=p.id, impronta=rcs._impronta_link("vecchio-codice-123"),
                        scade=datetime.utcnow() - timedelta(minutes=1)))
    db.commit()
    crea = AsyncMock()
    with patch.object(pbs_cs, "crea_pc", crea):
        assert client.get("/api/client-salvanza/i/vecchio-codice-123").status_code == 404
        assert client.get("/api/client-salvanza/i/inventato-a-caso-99").status_code == 404
    assert not crea.called


def test_pacchetto_linux_e_macos(tmp_path):
    """Riccardo, 13/12/2026: anche Linux e macOS, con l'archivio del servizio e -apply-settings."""
    import tarfile
    arch = tmp_path / "salvanza-service-2.1.0-linux-x64.tar.gz"
    arch.write_bytes(b"finto")
    imp = pacchetto.impostazioni(codice="pc", nome_cliente="x", host_pbs="pbs", impronta_cert="77",
                                 tokenid="pc@pbs!SRV", segreto=SEGRETO, datastore="Synology",
                                 cartelle=["C:\\Users"], sistema="linux-x64")
    s = imp["config"]["pbs_servers"]["domarc"]
    assert s["encryption_key_file"] == "/var/lib/salvanza/chiavi/chiave-pc.json"
    job = imp["scheduledJobs"][0]
    assert job["backupDirs"] == ["/home", "/root"] and job["useVSS"] is False
    dati = pacchetto.componi_tar(codice="pc", pc="SRV", versione="2.1.0", sistema="linux-x64",
                                 percorso_archivio=str(arch), imp=imp, chiave=CHIAVE)
    t = tarfile.open(fileobj=io.BytesIO(dati))
    nomi_f = sorted(n.split("/", 1)[1] for n in t.getnames())
    assert nomi_f == ["LEGGIMI.txt", "chiave-pc.json", "impostazioni.json", "installa.sh", arch.name]
    sh = t.extractfile([m for m in t.getmembers() if m.name.endswith("installa.sh")][0]).read().decode()
    assert sh.index("sh install.sh") < sh.index("-apply-settings") < sh.index('rm -f "$DIR/impostazioni.json"')
    assert "/usr/libexec/salvanza/salvanza-svc" in sh
    mac = pacchetto.installa_sh("pc", "macos-arm64", "salvanza-service-2.1.0-macos-arm64.tar.gz")
    assert "/usr/local/libexec/salvanza/salvanza-svc" in mac and "launchctl kickstart" in mac


def test_carica_a_mano_riconosce_il_sistema(tmp_path):
    import hashlib
    nome = "salvanza-service-2.1.0-macos-arm64.tar.gz"
    with patch.object(installer, "cartella_base", return_value=str(tmp_path)):
        installer.carica("2.1.0", b"TAR", hashlib.sha256(b"TAR").hexdigest() + "  " + nome + "\n", nome)
        assert installer.file_pronto("2.1.0", "macos-arm64")
        assert not installer.file_pronto("2.1.0", "windows")
        with pytest.raises(installer.ErroreInstaller):
            installer.carica("2.1.0", b"X", "", "altro.exe")


# ---------------------------------------------------- ultimo backup e conservazione (28/12/2026)

from datetime import datetime, timedelta  # noqa: E402

ORA = datetime(2026, 12, 28, 12, 0)


def _parco(db, nodo, *, creato=ORA - timedelta(days=10), letto=ORA - timedelta(minutes=10), accesa=True,
           stato="attivo", task=()):
    """Un PC, la lettura del PBS e i task `(giorni fa, esito)`; un task altrui dà la copertura."""
    from database import PBSDatastoreStato, PBSTask, SalvanzaCliente, SalvanzaPC
    from services import pbs_raccolta
    pbs_raccolta.imposta(db, accesa)
    c = SalvanzaCliente(node_id=nodo.id, datastore="Synology", codice="pc", nome="x", namespace="pc",
                        utente_pbs="pc@pbs", chiave_cifrata="enc:v1:x")
    db.add(c); db.commit()
    p = SalvanzaPC(cliente_id=c.id, nome="PC-01", token_id="pc@pbs!PC-01", stato=stato, creato=creato)
    db.add(p)
    if letto:
        db.add(PBSDatastoreStato(node_id=nodo.id, datastore="Synology", aggiornato=letto))
    righe = [(20, "success", "altro@pbs")] + [(g, e, "pc@pbs!PC-01") for g, e in task]
    for i, (g, e, chi) in enumerate(righe):
        quando = ORA - timedelta(days=g)
        db.add(PBSTask(node_id=nodo.id, upid=f"UPID:{i}", worker_type="backup", datastore="Synology", utente=chi,
                       worker_id="Synology:pc:host/x", started_at=quando, esito=e,
                       ended_at=None if e == "running" else quando, status="OK" if e == "success" else e))
    db.commit()
    return c, p


@pytest.mark.parametrize("dati,atteso", [
    ({"task": [(1, "success")]}, "ok"),
    ({"task": [(1, "warning")]}, "ok"),
    ({"task": [(5, "success")]}, "fermo"),
    ({"task": [(5, "success"), (1, "failed")]}, "fermo"),
    ({"task": [(2, "success"), (1, "failed")]}, "fallito"),
    ({"task": [(2, "failed"), (1, "success")]}, "ok"),
    ({}, "mai"),
    ({"task": [(1, "failed")]}, "mai"),
    ({"creato": ORA - timedelta(days=100)}, "nessuno_visto"),
    ({"stato": "in_attesa"}, "in_attesa"),
    ({"stato": "revocato", "task": [(9, "success")]}, "revocato"),
    ({"task": [(5, "success")], "letto": ORA - timedelta(hours=3)}, "non_letto"),
    ({"letto": None}, "non_letto"),
    ({"accesa": False}, "non_letto"),
])
def test_stato_del_backup_di_un_pc(db, pbs_node, dati, atteso):
    """«Mai arrivato» e «non riesco a leggere il PBS» sono cose diverse."""
    from services.client_salvanza import stato_backup
    c, p = _parco(db, pbs_node, **dati)
    assert stato_backup.stati_pc(db, c, pbs_node, [p], ORA)["pc"][p.id]["stato"] == atteso


def test_conservazione_si_scrive_e_non_tocca_il_pbs(client, db, admin_token, operator_token, pbs_node):
    from database import PBSJobPianificato
    from services import pbs_raccolta
    c, _ = _parco(db, pbs_node)
    for jid, conf in [("suo", {"ns": "pc", "keep-daily": 14}), ("radice", {"keep-last": 3}),
                      ("solo-radice", {"max-depth": 0, "keep-last": 1}), ("altro", {"ns": "vm", "keep-last": 1}),
                      ("spento", {"ns": "pc", "disable": True, "keep-last": 1})]:
        db.add(PBSJobPianificato(node_id=pbs_node.id, tipo="prune", job_id=jid, datastore="Synology", config=conf))
    db.commit()
    via = f"/api/client-salvanza/clienti/{c.id}/controllo"
    corpo = {"giorni_fermo": 7, "conservazione": {"keep-daily": 14, "keep-weekly": 0}}
    with patch.object(pbs_raccolta, "_esegui", AsyncMock()) as sul_pbs:
        assert client.put(via, headers=_h(operator_token), json=corpo).status_code == 403
        assert client.put(via, headers=_h(admin_token), json=corpo).status_code == 200
        for no in ({"keep-daily": -1}, {"keep-daily": "3"}, {"delete": 1}):
            assert client.put(via, headers=_h(admin_token), json={"giorni_fermo": 7, "conservazione": no}).status_code == 400
        assert client.put(via, headers=_h(admin_token), json={"giorni_fermo": 0}).status_code == 400
        j = client.get("/api/client-salvanza/clienti", headers=_h(admin_token)).json()[0]
    assert not sul_pbs.called
    assert j["giorni_fermo"] == 7 and j["conservazione"] == {"keep-daily": 14}
    assert {x["job_id"]: x["uguale"] for x in j["prune_pbs"]} == {"suo": True, "radice": False}


def test_rifai_toglie_il_gettone_anche_a_un_pc_in_attesa(client, db, admin_token, pbs_node):
    """Gettone creato sul PBS ma risposta persa: senza revoca ogni nuovo link fallirebbe."""
    _, p = _parco(db, pbs_node, stato="in_attesa")
    with patch.object(pbs_cs, "revoca_pc", AsyncMock()) as revoca:
        assert client.post(f"/api/client-salvanza/pc/{p.id}/rifai", headers=_h(admin_token)).status_code == 200
    assert revoca.call_count == 1
