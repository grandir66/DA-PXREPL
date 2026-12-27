"""Un aggiornamento non interrompe le corse aperte senza dirlo (28/12/2026)."""

import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import services.nas_sync.models  # noqa: F401 — tabelle nella Base
import services.vm_snapshot.models  # noqa: F401
from database import AccessoRegistrato, Base, JobLog, RecoveryJob, ReplicaPBSJob
from routers import updates
from services import corse_aperte

RADICE = Path(__file__).resolve().parents[2]
AVVIO = datetime(2026, 12, 28, 10, 0, 0)


@pytest.fixture
def base(tmp_path):
    percorso = tmp_path / "dapx.db"
    engine = create_engine(f"sqlite:///{percorso}")
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine)()
    yield str(percorso), s
    s.close()
    engine.dispose()


def _log(s, tipo, job_id, inizio, stato="started", fine=None):
    s.add(JobLog(job_type=tipo, job_id=job_id, status=stato, started_at=inizio, completed_at=fine))
    s.commit()


def _replica_pbs(s, stato):
    colonne = {c.name: 1 for c in ReplicaPBSJob.__table__.columns
               if not c.nullable and not c.primary_key and c.default is None}
    colonne.update(name="Notte", vm_id=101, vm_name="gestionale", current_status=stato)
    j = ReplicaPBSJob(**colonne)
    s.add(j)
    s.commit()
    return j.id


def test_nessuna_corsa(base):
    percorso, s = base
    _log(s, "backup", 1, AVVIO + timedelta(hours=1), "success", AVVIO + timedelta(hours=2))
    _log(s, "nas_sync", 1, AVVIO + timedelta(hours=1), "running", AVVIO + timedelta(hours=2))
    assert corse_aperte.leggi(percorso, AVVIO) == {"aperte": [], "residue": []}


def test_corsa_aperta_con_nome_e_vm_una_volta_sola(base):
    percorso, s = base
    jid = _replica_pbs(s, "running")
    _log(s, "replica_pbs", jid, AVVIO + timedelta(minutes=5))
    aperte = corse_aperte.leggi(percorso, AVVIO)["aperte"]
    assert [(c["tipo"], c["nome"], c["vm_id"], c["vm_nome"]) for c in aperte] == [
        ("replica_pbs", "Notte", 101, "gestionale")]


def test_job_in_corso_senza_riga_nel_registro(base):
    percorso, s = base
    _replica_pbs(s, "running")
    assert len(corse_aperte.leggi(percorso, AVVIO)["aperte"]) == 1


def test_riga_rimasta_aperta_da_prima_dell_avvio(base):
    percorso, s = base
    jid = _replica_pbs(s, "idle")
    _log(s, "replica_pbs", jid, AVVIO - timedelta(days=3))
    _log(s, "sync", 7, AVVIO - timedelta(hours=1))  # syncoid prosegue sui nodi
    esito = corse_aperte.leggi(percorso, AVVIO)
    assert [c["tipo"] for c in esito["residue"]] == ["replica_pbs"]
    assert [c["tipo"] for c in esito["aperte"]] == ["sync"]
    # Senza l'ora di avvio non si scarta niente.
    assert len(corse_aperte.leggi(percorso, None)["aperte"]) == 2


def test_passo_di_un_ripristino_non_prende_il_nome_di_un_backup(base):
    percorso, s = base
    colonne = {c.name: 1 for c in RecoveryJob.__table__.columns
               if not c.nullable and not c.primary_key and c.default is None}
    colonne.update(name="Recupero", current_status="restoring")
    j = RecoveryJob(**colonne)
    s.add(j)
    s.commit()
    _log(s, "backup", j.id, AVVIO + timedelta(minutes=1))
    aperte = corse_aperte.leggi(percorso, AVVIO)["aperte"]
    assert [(c["tipo"], c["nome"]) for c in aperte] == [("recovery", "Recupero")]


def test_database_illeggibile_non_e_nessuna_corsa(tmp_path):
    with pytest.raises(corse_aperte.StatoIgnoto):
        corse_aperte.leggi(str(tmp_path / "manca.db"))
    rotto = tmp_path / "rotto.db"
    rotto.write_text("questo non è un database")
    with pytest.raises(corse_aperte.StatoIgnoto):
        corse_aperte.leggi(str(rotto))


# --- update.sh: si esegue la funzione vera, tolta dal file ------------------

def _controllo(tmp_path, dati, opzione=0):
    testo = (RADICE / "update.sh").read_text()
    funzione = testo[testo.index("controlla_corse_aperte() {"):testo.index('echo -e "\\n${BOLD}Corse aperte')]
    installazione = tmp_path / "inst"
    if not installazione.exists():
        (installazione / "backend" / "scripts").mkdir(parents=True)
        (installazione / "backend" / "services").mkdir()
        (installazione / "venv" / "bin").mkdir(parents=True)
        os.symlink(sys.executable, installazione / "venv" / "bin" / "python3")
        for f in ("scripts/corse_aperte.py", "services/corse_aperte.py"):
            shutil.copy(RADICE / "backend" / f, installazione / "backend" / f)
    script = f"""set -e
INSTALL_DIR='{installazione}'; DATA_DIR='{dati}'; ANCHE_CON_CORSE={opzione}
log_warn() {{ echo "$1"; }}; log_error() {{ echo "$1"; }}
{funzione}
controlla_corse_aperte || exit $?
echo PROSEGUE
"""
    # Senza systemctl l'ora di avvio non c'è: tutto ciò che è aperto ferma.
    finti = tmp_path / "bin"
    finti.mkdir(exist_ok=True)
    (finti / "systemctl").write_text("#!/bin/sh\nexit 1\n")
    (finti / "systemctl").chmod(0o755)
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                          env={**os.environ, "PATH": f"{finti}:{os.environ['PATH']}"})


def test_update_sh_si_ferma_e_l_opzione_lo_fa_passare(base, tmp_path):
    percorso, s = base
    dati = Path(percorso).parent
    assert "PROSEGUE" in _controllo(tmp_path, dati).stdout

    _replica_pbs(s, "running")
    r = _controllo(tmp_path, dati)
    assert r.returncode == 3 and "PROSEGUE" not in r.stdout
    assert "gestionale (101)" in r.stdout and "--anche-con-corse-aperte" in r.stdout
    assert "PROSEGUE" in _controllo(tmp_path, dati, opzione=1).stdout


def test_update_sh_dice_quando_non_lo_sa(tmp_path):
    r = _controllo(tmp_path, tmp_path / "vuota")
    assert r.returncode == 3 and "Non riesco a sapere" in r.stdout


def test_update_sh_controlla_prima_di_fermare_il_servizio():
    testo = (RADICE / "update.sh").read_text()
    assert testo.index("controlla_corse_aperte || exit") < testo.index("systemctl stop dapx-unified")


# --- pagina Aggiornamenti e registro degli accessi --------------------------

def test_avvio_dalla_pagina_rifiutato_con_corse_aperte(client, auth_headers, base, monkeypatch):
    percorso, s = base
    partiti = []

    async def finto():
        partiti.append(1)

    monkeypatch.setattr(updates, "run_update_process", finto)
    monkeypatch.setattr(updates, "DATABASE_PATH", percorso)
    _replica_pbs(s, "running")
    assert client.post("/api/updates/start", headers=auth_headers).status_code == 409
    monkeypatch.setattr(updates, "DATABASE_PATH", percorso + ".manca")
    assert client.post("/api/updates/start", headers=auth_headers).status_code == 409
    assert client.get("/api/updates/corse-aperte", headers=auth_headers).json()["noto"] is False
    assert partiti == []
    r = client.post("/api/updates/start?anche_con_corse_aperte=true", headers=auth_headers)
    assert r.status_code == 200 and partiti == [1]


def test_registro_accessi_solo_admin(client, db, admin_user, auth_headers):
    db.add(AccessoRegistrato(esito="fallito", username="pippo", ip="203.0.113.9"))
    db.commit()
    assert client.get("/api/auth/accessi").status_code in (401, 403)
    r = client.get("/api/auth/accessi?esito=fallito", headers=auth_headers)
    assert r.status_code == 200 and r.json()[0]["username"] == "pippo"
    admin_user.role = "operator"
    db.commit()
    assert client.get("/api/auth/accessi", headers=auth_headers).status_code == 403
    assert client.get("/api/updates/corse-aperte", headers=auth_headers).status_code == 403
