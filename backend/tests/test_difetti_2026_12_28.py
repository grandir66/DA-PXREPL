"""Difetti visti in un'installazione il 28/12/2026 nelle repliche dati (3.63.0).

1. Origine LINUX con base_path: lo sfoglia partiva dalla radice del NAS e le
   cartelle del job non comparivano.
2. Pianificazione: schedule_config vecchia o assente contro il cron vero.
3. Catalogo du: una cartella illeggibile passava per quasi vuota.
"""

import asyncio

from database import FileEndpoint, FileEndpointType
from services.file_replication.browser_factory import get_browser
from services.file_replication.linux_browser import LinuxSshBrowser
from services.nas_sync import execution
from services.nas_sync.du_catalog import build_du_script, confronta_con_precedente, parse_du_output
from services.nas_sync.engine_direct_rsync import StepResult
from services.nas_sync.models import NasSyncJob
from services.nas_sync.state import catalog_summary, set_du_catalog
from services.schedule_helpers import schedule_config_coerente
from services.ssh_service import SSHResult
from tests.test_nas_sync_execution import db_session  # noqa: F401 — fixture condivisa


# ── 1. sfoglia LINUX relativo a base_path ───────────────────────────────────

def _browser_finto(base_path, monkeypatch):
    b = LinuxSshBrowser("172.20.0.123", 22, "root", "", "/chiave", base_path=base_path)
    comandi = []

    async def _execute(cmd):
        comandi.append(cmd)
        return SSHResult(success=True, stdout="d\tArchivio\t0\nd\tLaboratorio\t0\n", stderr="", exit_code=0)

    monkeypatch.setattr(b, "_execute", _execute)
    return b, comandi


def test_sfoglia_linux_parte_da_base_path(monkeypatch):
    b, comandi = _browser_finto("/volume2", monkeypatch)
    voci = asyncio.run(b.list_children("/"))
    assert comandi[0].startswith("find /volume2 ")
    # I percorsi restano quelli del job (relativi a base_path), come li usa il motore.
    assert [v.path for v in voci] == ["/Archivio", "/Laboratorio"]


def test_sfoglia_linux_sottocartella(monkeypatch):
    b, comandi = _browser_finto("/volume2/", monkeypatch)
    voci = asyncio.run(b.list_children("/Archivio"))
    assert comandi[0].startswith("find /volume2/Archivio ")
    assert voci[0].path == "/Archivio/Archivio"


def test_sfoglia_linux_senza_base_path_invariato(monkeypatch):
    b, comandi = _browser_finto(None, monkeypatch)
    asyncio.run(b.list_children("/"))
    assert comandi[0].startswith("find / ")


def test_fabbrica_passa_base_path():
    ep = FileEndpoint(name="Synology-NAS2-root", endpoint_type=FileEndpointType.LINUX, host="h",
                      port=22, protocol="ssh", username="root", password_enc="",
                      ssh_key_path="/chiave", base_path="/volume2")
    assert get_browser(ep).fs_path("/Archivio") == "/volume2/Archivio"


# ── 2. la pianificazione mostrata viene dal cron ────────────────────────────

def test_config_assente_ricavata_dal_cron():
    assert schedule_config_coerente("0 2 * * *", None) == {"kind": "daily", "time": "02:00"}


def test_config_vecchia_cede_al_cron():
    # copia-1 in un'installazione: cron spostato a mano alle 02:00, config ancora alle 23:00.
    vecchia = {"kind": "daily", "time": "23:00"}
    assert schedule_config_coerente("0 2 * * *", vecchia) == {"kind": "daily", "time": "02:00"}


def test_config_coerente_resta_com_e():
    cfg = {"kind": "weekly", "time": "01:30", "weekdays": ["mon", "thu"]}
    from services.schedule_translator import to_cron
    assert schedule_config_coerente(to_cron(cfg), cfg) is cfg


def test_senza_cron_manuale():
    assert schedule_config_coerente(None, None) == {"kind": "manual"}
    assert schedule_config_coerente("", {"kind": "daily", "time": "02:00"}) == {"kind": "manual"}


# ── 3. catalogo du: cartelle illeggibili o crollate ─────────────────────────

_DU_VERO = (
    "2748779069440\t/volume2/Archivio\n"
    "du: cannot read directory '/volume2/Archivio/Laboratorio': Permission denied\n"
    "66\t/volume2/Archivio/Laboratorio\n"
    "1073741824\t/volume2/Archivio/Laboratorio2\n"
    "du: cannot read directory '/volume2/Archivio/Uffici/Riservato': Permission denied\n"
    "524288000\t/volume2/Archivio/Uffici\n"
)


def test_script_du_tiene_gli_errori_delle_cartelle():
    script = build_du_script("/volume2/Archivio/")
    assert "xargs -0 -r -n1 du -sb 2>&1" in script


def test_du_segna_le_cartelle_illeggibili():
    folders, total = parse_du_output(_DU_VERO, "/volume2/Archivio/", "/Archivio")
    per_nome = {f["name"]: f for f in folders}
    assert total == 2748779069440
    assert per_nome["Laboratorio"]["bytes"] == 66
    assert "Permission denied" in per_nome["Laboratorio"]["illeggibile"]
    assert "illeggibile" not in per_nome["Laboratorio2"]  # nome che comincia uguale
    assert "Riservato" in per_nome["Uffici"]["illeggibile"]  # sottocartella chiusa


def test_du_cartella_crollata_rispetto_a_prima():
    prima = {"folders": [{"path": "/Archivio/Laboratorio", "bytes": 2_500_000_000_000},
                         {"path": "/Archivio/Piccola", "bytes": 1000}]}
    ora = [{"path": "/Archivio/Laboratorio", "name": "Laboratorio", "bytes": 66},
           {"path": "/Archivio/Piccola", "name": "Piccola", "bytes": 10}]
    out = {f["name"]: f for f in confronta_con_precedente(ora, prima)}
    assert out["Laboratorio"]["ridotta_da"] == 2_500_000_000_000
    assert "ridotta_da" not in out["Piccola"]  # sotto 1 GiB non si avvisa


def test_riepilogo_catalogo_elenca_le_cartelle_da_controllare():
    folders, total = parse_du_output(_DU_VERO, "/volume2/Archivio/", "/Archivio")
    state = set_du_catalog({}, "/Archivio", folders, total, None, "2026-12-28T10:00:00")
    sospette = catalog_summary(state)["catalog_da_controllare"]
    assert sorted(f["path"] for f in sospette) == ["/Archivio/Laboratorio", "/Archivio/Uffici"]
    assert catalog_summary({})["catalog_da_controllare"] == []


def test_giro_con_cartella_illeggibile_non_e_riuscito(db_session):  # noqa: F811
    db, TestSession, job_id = db_session
    job = db.query(NasSyncJob).get(job_id)
    folders = [{"path": "/Condivisa/docs/Laboratorio", "name": "Laboratorio", "bytes": 66,
                "illeggibile": "du: cannot read directory '…/Laboratorio': Permission denied"}]
    job.run_state = set_du_catalog({}, "/Condivisa/docs", folders, 66, None, "2026-12-28T10:00:00")
    db.commit()

    async def fake_engine(step_ctx):
        return StepResult(output_lines=["x"], exit_code=0)

    asyncio.run(execution.execute_nas_sync_job(job_id, _engine_runner=fake_engine))
    check = TestSession()
    assert check.query(NasSyncJob).get(job_id).last_run_status == "warning"
    check.close()
