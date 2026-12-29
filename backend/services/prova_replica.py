"""La copia è arrivata? Si guarda lo snapshot, non se il dataset esiste.

Fino alla 3.62.0 una replica di cui si era perso il filo (ssh caduto, tempo
scaduto, servizio riavviato) risultava riuscita se a destinazione c'era il
dataset. Dopo la prima corsa c'è sempre, anche se syncoid è morto a metà; e su
quel «riuscita» la corsa dopo cancellava la copia vecchia messa da parte
(revisione di fine anno, 26/12/2026).

Qui l'esito ha tre valori: True, l'ultimo snapshot di questa corsa è a
destinazione (stesso guid) e nessuna ricezione è rimasta a metà; False, non è
arrivato; None, uno dei due nodi non ha risposto e quindi non si sa.
"""

from __future__ import annotations

import shlex
import time
from datetime import datetime, timezone
from typing import Dict, List, NamedTuple, Optional, Tuple

from services import argomenti_sicuri
from services.ssh_service import ssh_service


class Prova(NamedTuple):
    riuscita: Optional[bool]
    motivo: str


class _Snap(NamedTuple):
    nome: str
    guid: str
    creato: int


async def _snapshot(nodo, dataset: str, ricorsivo: bool) -> Optional[Tuple[int, Dict[str, List[_Snap]], List[str]]]:
    """(ora del nodo, snapshot per dataset, dataset con una ricezione a metà). None = il nodo non ha risposto.

    Un dataset che non c'è è una risposta: nessuno snapshot. Per saperlo si
    chiede a parte, così un errore di `zfs` non passa per «vuoto»."""
    ds = shlex.quote(argomenti_sicuri.nome_dataset(dataset))
    profondita = "-r" if ricorsivo else "-d 1"
    esito = await ssh_service.execute(
        hostname=nodo.hostname, port=nodo.ssh_port or 22, username=nodo.ssh_user or "root",
        key_path=nodo.ssh_key_path or "/root/.ssh/id_rsa", timeout=60,
        command=(
            'echo "ORA $(date +%s)"; '
            f"C=$(zfs list -H -o name {ds} 2>&1); R=$?; "
            'if [ $R -ne 0 ]; then case "$C" in *"does not exist"*) echo ASSENTE; echo FINE; exit 0;; *) echo "$C" >&2; exit 3;; esac; fi; '
            f"S=$(zfs list -H -p -t snapshot -o name,guid,creation -s creation {profondita} {ds}) || exit 3; "
            f"M=$(zfs get -H -o name,value {'-r ' if ricorsivo else ''}-t filesystem,volume receive_resume_token {ds}) || exit 3; "
            "printf 'SNAPSHOT\\n%s\\nRICEZIONI\\n%s\\nFINE\\n' \"$S\" \"$M\""
        ),
    )
    righe = (esito.stdout or "").splitlines()
    if not esito.success or not righe or righe[-1].strip() != "FINE" or not righe[0].startswith("ORA "):
        return None
    snap: Dict[str, List[_Snap]] = {}
    a_meta: List[str] = []
    try:
        ora = int(righe[0].split()[1])
        parte = ""
        for riga in righe[1:-1]:
            if riga in ("SNAPSHOT", "RICEZIONI", "ASSENTE"):
                parte = riga
                continue
            if not riga.strip():
                continue
            campi = riga.split("\t")
            if parte == "SNAPSHOT":
                di_chi, _, nome = campi[0].partition("@")
                snap.setdefault(di_chi, []).append(_Snap(nome, campi[1], int(campi[2])))
            elif parte == "RICEZIONI":
                snap.setdefault(campi[0], [])
                if campi[1].strip() not in ("-", ""):
                    a_meta.append(campi[0])
    except (IndexError, ValueError):
        return None
    return ora, snap, a_meta


# Lo stesso elenco serve a chi tiene le copie (`conservazione_copie`).
leggi_snapshot = _snapshot


async def prova_replica(
    sorgente, destinazione, dataset_sorgente: str, dataset_destinazione: str, *,
    avviata: Optional[datetime] = None, ricorsivo: bool = False, senza_snapshot_suo: bool = False,
) -> Prova:
    """La copia di questa corsa è a destinazione?

    `avviata` (UTC, l'ora del registro) dice quale snapshot deve esserci:
    quello che syncoid ha fatto DOPO la partenza. Senza, ne basta uno suo.
    `senza_snapshot_suo` è il job con `--no-sync-snap`: syncoid manda l'ultimo
    snapshot che trova, quindi si cerca l'ultimo fatto prima della partenza."""
    prima = await _snapshot(sorgente, dataset_sorgente, ricorsivo)
    adesso = time.time()
    if prima is None:
        return Prova(None, f"{sorgente.name} non risponde su {dataset_sorgente}")
    dopo = await _snapshot(destinazione, dataset_destinazione, ricorsivo)
    if dopo is None:
        return Prova(None, f"{destinazione.name} non risponde su {dataset_destinazione}")
    ora_nodo, di_qua, _ = prima
    _, di_la, a_meta = dopo
    if a_meta:
        return Prova(False, f"su {destinazione.name} la copia di {a_meta[0]} è rimasta a metà")
    soglia = None
    if avviata is not None:
        # L'orologio del nodo può essere diverso dal nostro: si confronta col suo.
        partita = avviata.replace(tzinfo=avviata.tzinfo or timezone.utc).timestamp()
        soglia = int(partita + (ora_nodo - adesso)) - 1
    if dataset_sorgente not in di_qua:
        return Prova(False, f"su {sorgente.name} {dataset_sorgente} non c'è")

    for dataset, elenco in sorted(di_qua.items()):
        if senza_snapshot_suo:
            fatti_prima = [s for s in elenco if soglia is None or s.creato <= soglia][-1:]
            validi = fatti_prima + [s for s in elenco if soglia is not None and s.creato > soglia]
        else:
            validi = [s for s in elenco if s.nome.startswith("syncoid_") and (soglia is None or s.creato >= soglia)]
        if not validi:
            return Prova(False, f"su {sorgente.name} manca lo snapshot di questa corsa per {dataset}")
        # Ne basta uno: la stessa sorgente può avere un altro job verso un'altra
        # destinazione, e gli snapshot di quello qui non arriveranno mai.
        gemello = dataset_destinazione + dataset[len(dataset_sorgente):]
        if not {s.guid for s in validi} & {s.guid for s in di_la.get(gemello, [])}:
            return Prova(False, f"{dataset}@{validi[-1].nome} non è arrivato su {destinazione.name}")
    return Prova(True, "l'ultimo snapshot è a destinazione")
