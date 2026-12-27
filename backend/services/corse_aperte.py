"""Corse aperte: che cosa interromperebbe adesso un riavvio del servizio.

Le corse (repliche, backup, copie file, ripristini) girano dentro il servizio:
fermarlo per un aggiornamento le tronca a metà. `update.sh` (via
`scripts/corse_aperte.py`) e la pagina Aggiornamenti chiedono qui prima di
partire.

Si legge il database in sola lettura e con la sola libreria standard, perché
`update.sh` deve poterlo fare anche con un venv rotto. Se il database non si
legge si solleva `StatoIgnoto`: «non lo so» non è «nessuna corsa».
"""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

IN_CORSO = ("started", "running", "backing_up", "restoring", "registering")

# job_type del registro -> tabella del job, da cui prendere nome e VM.
TABELLA_DI = {
    "sync": "sync_jobs",
    "recovery": "recovery_jobs",
    "backup": "backup_jobs",
    "host_backup": "host_backup_jobs",
    "file_replication": "file_replication_jobs",
    "migration": "migration_jobs",
    "nas_sync": "nas_sync_jobs",
    "vm_snapshot": "vm_snapshot_jobs",
    "replica_pbs": "replica_pbs_jobs",
}
TIPO_DI = {tabella: tipo for tipo, tabella in TABELLA_DI.items()}


class StatoIgnoto(RuntimeError):
    """Non si riesce a sapere se ci sono corse aperte."""


def _colonne(con: sqlite3.Connection, tabella: str) -> set:
    return {r[1] for r in con.execute(f'PRAGMA table_info("{tabella}")')}


def _descrivi(con, tabelle: Dict[str, set], tipo: str, job_id: Optional[int]) -> Dict[str, Any]:
    """Nome del job e della VM; vuoti se il job non c'è più."""
    tabella = TABELLA_DI.get(tipo)
    if not tabella or tabella not in tabelle or job_id is None:
        return {"nome": None, "vm_id": None, "vm_nome": None}
    colonne = tabelle[tabella]
    scelte = [c if c in colonne else f"NULL AS {c}" for c in ("name", "vm_id", "vm_name")]
    riga = con.execute(
        f'SELECT {", ".join(scelte)} FROM "{tabella}" WHERE id = ?', (job_id,)
    ).fetchone()
    nome, vm_id, vm_nome = riga or (None, None, None)
    return {"nome": nome, "vm_id": vm_id, "vm_nome": vm_nome}


def leggi(percorso_db: str, avvio_servizio: Optional[datetime] = None) -> Dict[str, List[Dict[str, Any]]]:
    """`aperte`: corse che un riavvio interromperebbe. `residue`: righe del
    registro rimaste aperte da prima dell'ultimo avvio, che nessuno segue più.

    `avvio_servizio` è in UTC, come le date del database. Senza, tutto ciò che
    è aperto conta come in corso. Le repliche fra nodi restano «aperte» anche
    se più vecchie: syncoid prosegue sui nodi e il servizio le riprende.
    """
    if not os.path.isfile(percorso_db):
        raise StatoIgnoto(f"database non trovato: {percorso_db}")
    segni = ",".join("?" * len(IN_CORSO))
    limite = avvio_servizio.strftime("%Y-%m-%d %H:%M:%S") if avvio_servizio else None
    aperte: List[Dict[str, Any]] = []
    residue: List[Dict[str, Any]] = []
    try:
        con = sqlite3.connect(Path(percorso_db).resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
        try:
            tabelle = {
                r[0]: _colonne(con, r[0])
                for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
            }
            if "job_logs" not in tabelle:
                raise StatoIgnoto("nel database manca il registro delle corse (job_logs)")

            in_corso_per_job = set()
            for tabella, tipo in TIPO_DI.items():
                if "current_status" in tabelle.get(tabella, ()):
                    for (job_id,) in con.execute(
                        f'SELECT id FROM "{tabella}" WHERE lower(current_status) IN ({segni})', IN_CORSO
                    ).fetchall():
                        in_corso_per_job.add((tipo, job_id))

            viste = set()
            for tipo, job_id, inizio, nodo in con.execute(
                "SELECT job_type, job_id, started_at, node_name FROM job_logs "
                f"WHERE lower(status) IN ({segni}) AND completed_at IS NULL "
                "ORDER BY started_at DESC, id DESC", IN_CORSO,
            ).fetchall():
                # I passi di un ripristino via PBS si registrano come «backup» e
                # «restore» con l'id del ripristino, non di un job di backup.
                if tipo in ("backup", "restore") and (tipo, job_id) not in in_corso_per_job:
                    if ("recovery", job_id) in in_corso_per_job:
                        tipo = "recovery"
                    else:
                        job_id = None  # non si sa di chi è l'id: niente nome sbagliato
                chiave = (tipo, job_id)
                if job_id is not None and chiave in viste:
                    continue
                viste.add(chiave)
                corsa = {"tipo": tipo, "job_id": job_id, "inizio": inizio, "nodo": nodo,
                         **_descrivi(con, tabelle, tipo, job_id)}
                vecchia = bool(limite and inizio and str(inizio)[:19].replace("T", " ") < limite)
                if vecchia and tipo != "sync" and chiave not in in_corso_per_job:
                    residue.append(corsa)
                else:
                    aperte.append(corsa)

            # Un job segnato in corso senza la sua riga nel registro.
            for tipo, job_id in sorted(in_corso_per_job - viste):
                aperte.append({"tipo": tipo, "job_id": job_id, "inizio": None, "nodo": None,
                               **_descrivi(con, tabelle, tipo, job_id)})
        finally:
            con.close()
    except sqlite3.Error as e:
        raise StatoIgnoto(f"database non leggibile: {e}") from e
    return {"aperte": aperte, "residue": residue}
