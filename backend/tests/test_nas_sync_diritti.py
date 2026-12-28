"""Diritti dell'utente dell'origine, mappa del NAS, cambio dell'origine di un job."""

import asyncio
import os
import subprocess

import pytest

from database import FileEndpoint, FileEndpointType
from routers import nas_sync_jobs
from services.nas_sync import diritti
from services.nas_sync.models import NasSyncJob
from tests.test_nas_sync_preflight import _enc, _pin_secret_key  # noqa: F401
from tests.test_nas_sync_router import client  # noqa: F401 — fixture condivisa


def _origine(base, utente="backsync", **kw):
    return FileEndpoint(
        id=kw.pop("id", 1), name="nas", endpoint_type=FileEndpointType.LINUX, host=kw.pop("host", "10.0.0.1"),
        port=22, protocol="ssh", username=utente, password_enc=_enc(), base_path=str(base), extra_config={},
    )


async def _shell(argv, env, script, timeout, stdin_data=None):
    """Lo script vero, eseguito qui invece che sul NAS."""
    r = subprocess.run(["sh", "-c", script], capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout + r.stderr


@pytest.fixture()
def albero(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root legge tutto")
    for d in ("Archivio/Laboratorio/dentro", "Archivio/Comune/a b/c", "Archivio/#recycle", "Users/mario", "Libera/x"):
        (tmp_path / d).mkdir(parents=True)
    chiuse = [tmp_path / "Archivio/Laboratorio", tmp_path / "Archivio/Comune/a b", tmp_path / "Archivio/#recycle"]
    for d in chiuse:
        d.chmod(0)
    yield tmp_path
    for d in chiuse:
        d.chmod(0o755)


def test_elenca_le_cartelle_chiuse(albero):
    e = asyncio.run(diritti.controlla_diritti(_origine(albero), ["/Archivio", "/Libera", "/NonCe"], ssh_runner=_shell))
    assert e["completo"] and e["errore"] is None and e["utente"] == "backsync" and not e["e_root"]
    fq, libera, assente = e["percorsi"]
    # Il cestino è escluso dalla copia: non si segnala. Gli spazi nei nomi reggono.
    assert sorted(c["percorso"] for c in fq["chiuse"]) == ["/Archivio/Comune/a b", "/Archivio/Laboratorio"]
    assert libera["totale_chiuse"] == 0 and libera["esiste"]
    assert not assente["esiste"]


def test_la_cartella_scelta_e_chiusa_lei_stessa(albero):
    e = asyncio.run(diritti.controlla_diritti(_origine(albero), ["/Archivio/Laboratorio"], ssh_runner=_shell))
    assert [c["percorso"] for c in e["percorsi"][0]["chiuse"]] == ["/Archivio/Laboratorio"]


def test_senza_risposta_non_dice_che_va_bene():
    async def rotto(*a, **k):
        return 255, "Permission denied"
    e = asyncio.run(diritti.controlla_diritti(_origine("/v"), ["/Archivio"], ssh_runner=rotto))
    assert not e["completo"] and "Permission denied" in e["errore"]


def test_ricerca_mai_partita_non_vale_come_tutto_leggibile(albero):
    """28/12, sul Synology vero: `find` falliva e l'esito era «nessuna cartella chiusa»."""
    async def senza_find(argv, env, script, timeout, stdin_data=None):
        return await _shell(argv, env, "find() { return 1; }; " + script, timeout)
    e = asyncio.run(diritti.controlla_diritti(_origine(albero), ["/Archivio"], ssh_runner=senza_find))
    assert not e["completo"] and e["errore"]


def test_regole_synology():
    testo = (
        "@@\t/volume2/Archivio/Laboratorio\nACL version: 1\nOwner: [admin(user)]\n"
        "\t [0] group:AZIENDA\\Qualita:allow:rwxpdDaARWc--:fd-- (level:0)\n"
        "\t [1] user::allow:rwxpdDaARWc--:fd-- (level:0)\n"
        "\t [2] user:solo_scrive:allow:-w-----------:fd-- (level:0)\nFINE\n"
    )
    assert diritti.leggi_regole(testo) == {
        "/volume2/Archivio/Laboratorio": ["gruppo AZIENDA\\Qualita", "utente sconosciuto a questo NAS"]
    }


def test_sudo_solo_se_richiesto_e_password_fuori_dagli_argomenti(albero):
    visti = []

    async def runner(argv, env, script, timeout, stdin_data=None):
        if "sudo -S" in script:
            visti.append((script, stdin_data))
            return 0, "FINE\n"
        return await _shell(argv, env, script, timeout)

    asyncio.run(diritti.controlla_diritti(_origine(albero), ["/Archivio"], ssh_runner=runner))
    assert not visti
    e = asyncio.run(diritti.controlla_diritti(_origine(albero), ["/Archivio"], con_sudo=True, ssh_runner=runner))
    assert e["regole_lette"] and visti[0][1] == "test\n" and "test" not in visti[0][0].split()


def test_mappa_dice_cosa_si_copia_e_cosa_no(albero, client):  # noqa: F811
    c, src_id, dst_id = client
    db = next(c.app.dependency_overrides[nas_sync_jobs.get_db]())
    ep = db.get(FileEndpoint, src_id)
    altro = _origine(albero, "root", id=50)
    ep.endpoint_type, ep.host, ep.base_path, ep.password_enc = FileEndpointType.LINUX, "10.0.0.1", str(albero), _enc()
    db.add(altro)
    # Un job di un altro utente sullo stesso NAS conta: la cartella è copiata lo stesso.
    db.add_all([
        NasSyncJob(name="fq", source_endpoint_id=50, dest_endpoint_id=dst_id, source_paths=["/Archivio"],
                   dest_base_path="", schedule="0 2 * * *", is_active=True),
        NasSyncJob(name="uno", source_endpoint_id=src_id, dest_endpoint_id=dst_id, source_paths=["/Users/mario"],
                   dest_base_path="", schedule="0 2 * * *", is_active=True),
    ])
    db.commit()
    m = asyncio.run(diritti.mappa_origine(db, ep, ssh_runner=_shell))
    per = {x["nome"]: x for x in m["cartelle"]}
    assert m["completo"] and set(per) == {"Archivio", "Users", "Libera"}
    assert per["Archivio"]["stato"] == "copiata" and per["Archivio"]["job"][0]["utente"] == "root"
    assert per["Archivio"]["sottocartelle_chiuse"] == ["Laboratorio"] and per["Archivio"]["percorso"] == "/Archivio"
    assert per["Users"]["stato"] == "parziale" and per["Libera"]["stato"] == "no"


def _nuovo_job(c, src_id, dst_id, monkeypatch, **altro):
    async def niente(_id):
        return None
    monkeypatch.setattr(nas_sync_jobs, "refresh_job_du_catalog", niente)
    r = c.post("/api/nas-sync", json={
        "name": "j", "source_endpoint_id": src_id, "dest_endpoint_id": dst_id,
        "source_paths": ["/Archivio"], "dest_base_path": "/share/DATI", **altro})
    assert r.status_code == 200, r.text
    return r.json()


def _altra_origine(c, host, utente):
    db = next(c.app.dependency_overrides[nas_sync_jobs.get_db]())
    ep = FileEndpoint(name="altra", endpoint_type=FileEndpointType.SYNOLOGY, host=host, port=1, protocol="api",
                      username=utente, password_enc="x", extra_config={})
    db.add(ep)
    db.commit()
    return ep.id


def test_cambio_origine_dall_interfaccia(client, monkeypatch):  # noqa: F811
    c, src_id, dst_id = client
    job = _nuovo_job(c, src_id, dst_id, monkeypatch, delete_on_dest=True)
    assert job["source_username"] == "u" and job["source_e_root"] is False
    # Stesso NAS, altro utente: si può anche con la copia speculare.
    nuovo = _altra_origine(c, "1", "root")
    r = c.put(f"/api/nas-sync/{job['id']}", json={"source_endpoint_id": nuovo})
    assert r.status_code == 200, r.text
    assert r.json()["source_endpoint_id"] == nuovo and r.json()["source_e_root"] is True


def test_cambio_origine_rifiutato_se_in_corso_o_se_cancellerebbe(client, monkeypatch):  # noqa: F811
    c, src_id, dst_id = client
    job = _nuovo_job(c, src_id, dst_id, monkeypatch, delete_on_dest=True)
    altro_nas = _altra_origine(c, "9", "backsync")
    r = c.put(f"/api/nas-sync/{job['id']}", json={"source_endpoint_id": altro_nas})
    assert r.status_code == 409 and "speculare" in r.json()["detail"]
    monkeypatch.setattr(nas_sync_jobs, "is_job_busy", lambda _i: True)
    r = c.put(f"/api/nas-sync/{job['id']}", json={"source_endpoint_id": altro_nas, "delete_on_dest": False})
    assert r.status_code == 409 and "in corso" in r.json()["detail"]
    assert c.get(f"/api/nas-sync/{job['id']}").json()["source_endpoint_id"] == src_id
