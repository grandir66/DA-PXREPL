#!/usr/bin/env python3
"""Per `update.sh`: ci sono corse che il riavvio interromperebbe?

Codice di uscita: 0 nessuna, 10 ce ne sono, 20 non si riesce a saperlo.
Qualunque altro codice (un errore di Python) `update.sh` lo tratta come 20.
"""

from __future__ import annotations

import argparse
import importlib.util
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

# Il modulo si carica dal file: `import services` tirerebbe dentro le librerie
# ssh, e questo controllo deve funzionare anche con un venv rotto.
_spec = importlib.util.spec_from_file_location(
    "corse_aperte_servizio", Path(__file__).resolve().parent.parent / "services" / "corse_aperte.py"
)
_modulo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_modulo)
StatoIgnoto, leggi = _modulo.StatoIgnoto, _modulo.leggi

TIPI = {
    "sync": "Replica VM", "recovery": "Ripristino via PBS", "backup": "Backup PBS",
    "host_backup": "Backup host", "file_replication": "Replica file", "migration": "Migrazione",
    "nas_sync": "Copia NAS", "vm_snapshot": "Snapshot VM", "replica_pbs": "Replica via PBS",
    "restore": "Ripristino",
}


def stato_servizio(nome: str):
    """(attivo, avvio in UTC); None dove systemd non risponde."""
    try:
        esito = subprocess.run(
            ["systemctl", "show", nome, "--timestamp=unix", "-p", "ActiveState", "-p", "ActiveEnterTimestamp"],
            capture_output=True, text=True, timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None, None
    valori = dict(r.split("=", 1) for r in esito.stdout.splitlines() if "=" in r)
    stato = valori.get("ActiveState")
    avvio = None
    testo = valori.get("ActiveEnterTimestamp", "")
    if testo.startswith("@") and testo[1:].isdigit():
        avvio = datetime.fromtimestamp(int(testo[1:]), timezone.utc).replace(tzinfo=None)
    if esito.returncode != 0 or not stato:
        return None, None
    return stato in ("active", "activating", "reloading", "deactivating"), avvio


def ora_locale(valore) -> str:
    try:
        d = datetime.fromisoformat(str(valore)[:19]).replace(tzinfo=timezone.utc)
        return d.astimezone().strftime("%d/%m/%Y %H:%M")
    except ValueError:
        return "ora ignota"


def riga(corsa: dict) -> str:
    testo = f"  - {TIPI.get(corsa['tipo'], corsa['tipo'])}"
    if corsa["nome"]:
        testo += f": {corsa['nome']}"
    elif corsa["nodo"]:
        testo += f" sul nodo {corsa['nodo']}"
    if corsa["vm_id"]:
        testo += f" — VM {corsa['vm_nome'] or 'senza nome'} ({corsa['vm_id']})"
    return testo + (f", dal {ora_locale(corsa['inizio'])}" if corsa["inizio"] else "")


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--db", default="/var/lib/dapx-unified/dapx.db")
    p.add_argument("--servizio", default="dapx-unified")
    a = p.parse_args()

    attivo, avvio = stato_servizio(a.servizio)
    if attivo is False:
        print("Servizio fermo: nessuna corsa da interrompere.")
        return 0
    try:
        esito = leggi(a.db, avvio)
    except StatoIgnoto as e:
        print(f"Motivo: {e}")
        return 20
    if esito["residue"]:
        print("Righe del registro rimaste aperte da prima dell'ultimo avvio (non fermano):")
        print("\n".join(riga(c) for c in esito["residue"]))
    if esito["aperte"]:
        print("Corse aperte:")
        print("\n".join(riga(c) for c in esito["aperte"]))
        return 10
    print("Nessuna corsa aperta.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
