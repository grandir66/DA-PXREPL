"""Albero di un'origine LINUX che è un Synology: le cartelle interne di DSM sono segnate escluse.

Solo nell'albero: i preset si ricalcolano a ogni corsa, quindi un nome nuovo lì
smetterebbe di copiare quella cartella nei job già attivi.
"""

import asyncio

import pytest
from services.file_replication.exclude_presets import (
    build_exclude_lines,
    build_rclone_filter_lines,
)
from services.file_replication.linux_browser import LinuxSshBrowser
from services.nas_sync.diritti import script_diritti
from services.ssh_service import SSHResult


def _voci(monkeypatch, nomi, *, base_path, path="/"):
    b = LinuxSshBrowser("nas.example", 22, "utente", "", "/chiave", base_path=base_path)

    async def _execute(cmd):
        return SSHResult(success=True, stdout="".join(f"d\t{n}\t0\n" for n in nomi), stderr="", exit_code=0)

    monkeypatch.setattr(b, "_execute", _execute)
    return {v.name: v for v in asyncio.run(b.list_children(path))}


@pytest.mark.parametrize("base_path,path", [("/volume2", "/"), (None, "/volume1")])
def test_cartelle_interne_escluse_alla_radice_del_volume(monkeypatch, base_path, path):
    voci = _voci(monkeypatch, ["@appstore", "@database", "@docker", "@iSCSI", "@eaDir", "Comune"], base_path=base_path, path=path)
    for nome in ("@appstore", "@database", "@docker", "@iSCSI", "@eaDir"):
        assert voci[nome].is_excluded and not voci[nome].selectable, nome
    assert voci["Comune"].selectable


def test_cartelle_utente_con_la_chiocciola_restano_sceglibili(monkeypatch):
    voci = _voci(monkeypatch, ["@Clienti", "@appstore vecchio"], base_path="/volume1")
    assert all(v.selectable for v in voci.values())


@pytest.mark.parametrize("base_path,path", [("/volume1", "/Comune"), ("/srv/dati", "/"), (None, "/")])
def test_stesso_nome_fuori_dalla_radice_del_volume_resta_sceglibile(monkeypatch, base_path, path):
    assert _voci(monkeypatch, ["@database"], base_path=base_path, path=path)["@database"].selectable


def test_le_corse_dei_job_non_cambiano():
    """Quello che un job copia e controlla resta com'era: i nomi nuovi non arrivano ai motori."""
    testo = "\n".join([*build_exclude_lines([], []), *build_rclone_filter_lines([], []), script_diritti(["/volume1/x"])])
    assert "@eaDir" in testo
    for nome in ("@appstore", "@database", "@docker", "@iSCSI"):
        assert nome not in testo
