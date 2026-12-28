"""Utente senza SSH: si legge dalla condivisa, e la copia non cancella ciò che il NAS nasconde."""

import asyncio
import json
import os

import pytest

from database import FileEndpoint, FileEndpointType
from services.file_replication.browser_factory import get_browser
from services.nas_sync import engine_rclone, smb_origine as so
from services.nas_sync.capabilities import resolve_engine
from services.nas_sync.diritti import controlla_diritti
from services.nas_sync.resoconto import totali
from tests.test_nas_sync_preflight import _dst, _pin_secret_key, _src  # noqa: F401
from tests.test_nas_sync_router import client  # noqa: F401


def _origine():
    ep = _src()
    ep.endpoint_type = FileEndpointType.SYNOLOGY
    ep.username = "copia"
    ep.extra_config = {"senza_ssh": True, "synology_volume": "volume2"}
    return ep


def _rclone(tmp_path, monkeypatch, corpo):
    """Un rclone finto nel PATH: `obscure` funziona, il resto lo decide la prova."""
    f = tmp_path / "rclone"
    f.write_text(f'#!/bin/sh\necho "$@" >> {tmp_path}/chiamate\n[ "$1" = obscure ] && {{ echo x; exit 0; }}\n{corpo}\n')
    f.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")


def _riga(msg, oggetto="", livello="error"):
    return json.dumps({"level": livello, "msg": msg, "object": oggetto})


def test_sceglie_smb_e_non_prova_mai_ssh(tmp_path, monkeypatch):
    assert resolve_engine("auto", _origine(), _dst())[0] == "rclone_smb"
    with pytest.raises(ValueError, match="non entra in SSH"):
        resolve_engine("direct_rsync", _origine(), _dst())
    assert isinstance(get_browser(_origine()), so.SfogliaSmb)
    _rclone(tmp_path, monkeypatch, f"echo Aperta/; echo '{_riga('error listing: open Chiusa: permission denied', 'Chiusa')}' >&2; exit 1")

    async def mai(*_a, **_k):
        raise AssertionError("SSH non va usato")

    e = asyncio.run(controlla_diritti(_origine(), ["/Dati"], ssh_runner=mai))
    assert e["completo"] and e["dalla_share"]
    assert [c["percorso_nas"] for c in e["percorsi"][0]["chiuse"]] == ["/volume2/Dati/Chiusa"]


def test_password_sbagliata_non_vale_come_tutto_leggibile(tmp_path, monkeypatch):
    _rclone(tmp_path, monkeypatch, f"echo '{_riga('error listing: The attempted logon is invalid.')}' >&2; exit 1")
    e = asyncio.run(controlla_diritti(_origine(), ["/Dati"]))
    assert not e["completo"] and "password" in e["errore"]


def test_condivisa_vera_sul_qnap():
    d = _dst()
    assert d.endpoint_type == FileEndpointType.QNAP
    assert so.remoto_destinazione(d, "/share/DATI", "/Archivio") == "DATI/Archivio"
    s = FileEndpoint(endpoint_type=FileEndpointType.SYNOLOGY)
    assert so.remoto_destinazione(s, "/volume1/Copie", "/Archivio") == "Copie/Archivio"


def _copia(monkeypatch, da, a, *, mirror=True, src="/Archivio"):
    async def elenca(ep, _remoto, **_k):
        return da if ep.username == "copia" else (a, [])

    monkeypatch.setattr(so, "elenca", elenca)
    return asyncio.run(engine_rclone.run_rclone_step(
        _origine(), _dst(), src, "/share/DATI", delete_on_dest=mirror, size_only=False, bandwidth_limit_kb=None,
        filter_file=None, on_event=None, cancel_check=None, process_registry=[]))


def test_cartella_nascosta_non_si_cancella_e_si_dice(tmp_path, monkeypatch):
    _rclone(tmp_path, monkeypatch, "exit 0")
    r = _copia(monkeypatch, (["Comune/"], []), ["Comune/", "Lab [1]/", "Lab [1]/x/"])
    comando = (tmp_path / "chiamate").read_text().splitlines()[-1]
    assert comando.startswith("sync ") and "--exclude /Lab \\[1\\]/**" in comando
    assert totali([{"etichetta": "", "problemi": r.problem_lines, "statistiche": {}}])["non_lette"] == 1


def test_origine_vuota_non_svuota_la_copia(tmp_path, monkeypatch):
    _rclone(tmp_path, monkeypatch, "exit 0")
    _copia(monkeypatch, ([], []), ["Comune/"])
    assert (tmp_path / "chiamate").read_text().splitlines()[-1].startswith("copy ")


def test_cartella_chiusa_avviso_ma_altri_errori_no(tmp_path, monkeypatch):
    chiusa = _riga("error reading source directory: open Chiusa: permission denied", "Chiusa")
    _rclone(tmp_path, monkeypatch, f"echo '{chiusa}'; exit 1")
    r = _copia(monkeypatch, (["Chiusa/"], [("Chiusa", "permission denied")]), [])
    assert r.problem_lines == ['rclone: opendir "/Archivio/Chiusa" failed: open Chiusa: permission denied']
    _rclone(tmp_path, monkeypatch, f"echo '{chiusa}'; echo '{_riga('Failed to copy: disk full', 'a.txt')}'; exit 1")
    with pytest.raises(engine_rclone.EngineError):
        _copia(monkeypatch, (["Chiusa/"], []), [])


def test_si_accende_dall_endpoint(client, monkeypatch):  # noqa: F811
    c, src_id, _ = client
    caps = c.put(f"/api/nas-sync/endpoints/{src_id}/rsync-config", json={"senza_ssh": True, "leggi_con_sudo": True}).json()
    assert not caps["rsync_source"] and caps["smb"]
