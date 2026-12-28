"""«Leggi con sudo»: password nello stdin, script sempre allineato, errore chiaro se sudo rifiuta."""

import asyncio
import subprocess

import pytest

from services.nas_sync import diritti
from services.nas_sync.engine_direct_rsync import EngineError, kill_remote_rsync, run_direct_rsync
from services.nas_sync.sudo_origine import con_sudo, usa_sudo
from tests.test_nas_sync_preflight import _dst, _pin_secret_key, _src  # noqa: F401
from tests.test_nas_sync_router import client  # noqa: F401

# La password dell'utente nei dati di prova è «test», quella del modulo anche.
SUDO = {
    "password": 'IFS= read -r p; [ "$p" = test ] || { echo "sudo: 1 incorrect password attempt"; exit 1; }',
    "nopasswd": ":",
    "rifiuta": 'IFS= read -r p; echo "u is not in the sudoers file."; exit 1',
}


def _origine(**extra):
    ep = _src()
    ep.username = "backsync"
    ep.extra_config = {"leggi_con_sudo": True, **extra}
    return ep


def _nas(tmp_path, tipo):
    """Un «ssh» che esegue qui, con un sudo e un rsync finti davanti nel PATH."""
    b = tmp_path / "bin"
    b.mkdir()
    (b / "sudo").write_text(
        '#!/bin/sh\nwhile [ "$1" != sh ]; do [ "$1" = -p ] && shift; shift; done\n'
        f'{SUDO[tipo]}\nexport DA_SUDO=si; exec "$@"\n')
    (b / "rsync").write_text('#!/bin/sh\necho "DA_SUDO=$DA_SUDO MODULO=[$RSYNC_PASSWORD]"\n')
    for f in b.iterdir():
        f.chmod(0o755)
    return ["sh", "-c", f'PATH="{b}:$PATH"; export PATH; eval "$1"', "nas"]


def _copia(ep, argv):
    return asyncio.run(run_direct_rsync(
        ep, _dst(), "/Condivisa/docs", "", exclude_lines=["~$*", "#recycle"], delete_on_dest=False,
        bandwidth_limit_kb=None, on_event=None, cancel_check=None, process_registry=[], argv_override=argv))


@pytest.mark.parametrize("tipo", ["password", "nopasswd"])
def test_copia_con_sudo(tmp_path, tipo):
    r = _copia(_origine(), _nas(tmp_path, tipo))
    # Anche se sudo non chiede la password, rsync riceve solo quella del modulo.
    assert r.exit_code == 0 and r.remote_pid
    assert "DA_SUDO=si MODULO=[test]" in r.output_lines


def test_sudo_rifiutato_non_e_un_errore_di_sintassi(tmp_path):
    with pytest.raises(EngineError, match="non può usare sudo") as e:
        _copia(_origine(), _nas(tmp_path, "rifiuta"))
    assert "sudoers" in str(e.value)


def test_senza_la_scelta_non_cambia_niente(tmp_path):
    ep = _src()
    assert con_sudo(ep, "echo", "x\n") == ("echo", "x\n")
    assert "DA_SUDO= MODULO=[test]" in _copia(ep, _nas(tmp_path, "rifiuta")).output_lines
    root = _origine()
    root.username = "root"
    assert not usa_sudo(root)


def test_password_mai_negli_argomenti():
    ep = _origine()
    script, dati = con_sudo(ep, "true")
    assert dati.startswith("test\n") and "test" not in script
    ep.password_enc = None
    script, dati = con_sudo(ep, "true")
    assert script.startswith("sudo -n ") and dati.count("\n") == 1


def test_diritti_e_fermata_passano_da_sudo(tmp_path, monkeypatch):
    nas = _nas(tmp_path, "password")
    visti = []

    async def runner(argv, env, script, timeout, stdin_data=None):
        visti.append(script)
        r = subprocess.run([*nas, script], input=stdin_data, capture_output=True, text=True, timeout=20)
        return r.returncode, r.stdout + r.stderr

    e = asyncio.run(diritti.controlla_diritti(_origine(), ["/NonCe"], ssh_runner=runner))
    assert e["con_sudo"] and e["completo"] and visti[0].startswith("sudo ")
    # Verso S3 si legge dalla share: sudo non vale e il controllo non deve contarlo.
    async def dalla_share(_s, percorsi, **_k):
        return [{"percorso": p, "esiste": True, "chiuse": [], "totale_chiuse": 0} for p, _ in percorsi], None
    monkeypatch.setattr(diritti, "diritti_smb", dalla_share)
    e = asyncio.run(diritti.controlla_diritti(_origine(), ["/NonCe"], via_smb=True, ssh_runner=runner))
    assert not e["con_sudo"] and e["dalla_share"] and len(visti) == 1  # niente SSH
    monkeypatch.setattr("services.nas_sync.engine_direct_rsync.build_ssh_argv", lambda _s: (nas, {}))
    p = subprocess.Popen(["sleep", "30"], start_new_session=True)
    try:
        assert asyncio.run(kill_remote_rsync(_origine(), p.pid))
        assert p.wait(timeout=5) != 0
    finally:
        p.kill()


def test_si_accende_dalla_configurazione_dell_endpoint(client):  # noqa: F811
    c, src_id, dst_id = client
    j = c.post("/api/nas-sync", json={
        "name": "s", "source_endpoint_id": src_id, "dest_endpoint_id": dst_id, "source_paths": ["/Archivio"],
        "dest_base_path": "/share/DATI", "sync_method": "direct_rsync"}).json()
    assert j["source_con_sudo"] is False
    from routers import nas_sync_jobs
    rifatti = []

    async def catalogo(i):
        rifatti.append(i)
    nas_sync_jobs.refresh_job_du_catalog, vero = catalogo, nas_sync_jobs.refresh_job_du_catalog
    try:
        assert c.put(f"/api/nas-sync/endpoints/{src_id}/rsync-config", json={"leggi_con_sudo": True}).status_code == 200
        # Un salvataggio che non ne parla non la spegne.
        assert c.put(f"/api/nas-sync/endpoints/{src_id}/rsync-config", json={"ssh_port": 22}).status_code == 200
    finally:
        nas_sync_jobs.refresh_job_du_catalog = vero
    assert c.get(f"/api/nas-sync/{j['id']}").json()["source_con_sudo"] is True
    assert rifatti == [j["id"]]
