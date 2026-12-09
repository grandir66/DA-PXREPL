"""Job di replica con più VM: il lotto (3.37.0).

Riccardo, 9 dicembre 2026: «prevedere la generazione di un job di replica con
più vm/id contemporaneamente fornendo la possibilità di assegnare nomi, e id
specifici per ogni vm … senza dover fare 1000 job in config grandi».

Il lotto non è un motore nuovo: tiene le scelte comuni (destinazione, regola,
pianificazione, copie) e sotto di sé i job di sempre, uno per disco, legati
alla VM da `vm_group_id`. Qui stanno le funzioni pure: la regola di id e
nomi, i controlli dell'anteprima, lo stato calcolato del lotto.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Set

NOME_VM = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]{0,62}$")
ID_MIN, ID_MAX = 100, 999_999_999


def proponi(vm: Dict[str, Any], somma_id: int, suffisso: str) -> Dict[str, Any]:
    """Id e nome di destinazione dalla regola; ciò che la riga porta già scritto vince."""
    riga = dict(vm)
    if not riga.get("dest_vm_id"):
        riga["dest_vm_id"] = int(vm["vm_id"]) + int(somma_id or 0)
    if not riga.get("dest_vm_name"):
        base = (vm.get("vm_name") or f"vm-{vm['vm_id']}").strip()
        riga["dest_vm_name"] = pulisci_nome(f"{base}{suffisso or ''}")
    return riga


def pulisci_nome(nome: str) -> str:
    """Un nome che Proxmox accetta: lettere, cifre, punto e trattino."""
    n = re.sub(r"[^A-Za-z0-9.\-]", "-", nome or "").strip("-.")
    return n[:63]


def controlla(
    righe: List[Dict[str, Any]],
    id_occupati: Optional[Set[int]],
    gia_replicate: Set[int],
    stesso_cluster: bool,
) -> List[Dict[str, Any]]:
    """Aggiunge a ogni riga `problemi` (bloccano) e `avvisi` (si può proseguire).

    `id_occupati`: gli id delle VM sul cluster di destinazione, None = il
    cluster non ha risposto (non so: avviso, non «libero»).
    `gia_replicate`: le VM che hanno già un job verso quella destinazione.
    """
    quante: Dict[int, int] = {}
    for r in righe:
        if r.get("dest_vm_id"):
            quante[int(r["dest_vm_id"])] = quante.get(int(r["dest_vm_id"]), 0) + 1
    esito = []
    for r in righe:
        problemi: List[str] = []
        avvisi: List[str] = []
        vm_id = int(r["vm_id"])
        did = r.get("dest_vm_id")
        if not isinstance(did, int) or not (ID_MIN <= did <= ID_MAX):
            problemi.append("id_non_valido")
        else:
            if quante.get(did, 0) > 1:
                problemi.append("id_doppio")
            if id_occupati is None:
                avvisi.append("id_non_verificato")
            elif did in id_occupati:
                problemi.append("id_occupato")
            if stesso_cluster and did == vm_id:
                problemi.append("id_uguale_alla_sorgente")
        if not NOME_VM.match(r.get("dest_vm_name") or ""):
            problemi.append("nome_non_valido")
        if vm_id in gia_replicate:
            problemi.append("gia_replicata")
        if r.get("dischi") is None:
            problemi.append("dischi_non_letti")
        elif not r["dischi"]:
            problemi.append("nessun_disco")
        esito.append({**r, "problemi": problemi, "avvisi": avvisi})
    return esito


def _stato_vm(stati: Iterable[Optional[str]], in_corso: bool) -> str:
    stati = [(s or "").lower() for s in stati]
    if in_corso or any(s in ("running", "started") for s in stati):
        return "in_corso"
    if any(s == "failed" for s in stati):
        return "fallita"
    if stati and all(s == "success" for s in stati):
        return "riuscita"
    return "mai"


def stato_lotto(jobs: Iterable[Any]) -> Dict[str, Any]:
    """Lo stato del lotto dai suoi job: una VM vale quanto il peggiore dei suoi dischi."""
    per_vm: Dict[str, List[Any]] = {}
    for j in jobs:
        per_vm.setdefault(j.vm_group_id or f"job-{j.id}", []).append(j)
    vm = []
    for gruppo, js in per_vm.items():
        primo = js[0]
        vm.append({
            "vm_group_id": gruppo,
            "vm_id": primo.vm_id,
            "vm_name": primo.vm_name,
            "dest_vm_id": primo.dest_vm_id or primo.vm_id,
            "dischi": len(js),
            "attiva": any(j.is_active for j in js),
            "stato": _stato_vm(
                [j.last_status for j in js],
                any((getattr(j, "current_status", "") or "") == "running" for j in js),
            ),
            "ultima": max((j.last_run for j in js if j.last_run), default=None),
        })
    conta = {k: sum(1 for v in vm if v["stato"] == k) for k in ("riuscita", "fallita", "in_corso", "mai")}
    if not vm:
        stato = "vuoto"
    elif conta["in_corso"]:
        stato = "in_corso"
    elif conta["fallita"] and conta["riuscita"]:
        stato = "in_parte"
    elif conta["fallita"]:
        stato = "fallito"
    elif conta["riuscita"] == len(vm):
        stato = "riuscito"
    elif conta["riuscita"]:
        stato = "in_parte"
    else:
        stato = "mai"
    return {"stato": stato, "vm_totali": len(vm), **conta, "vm": sorted(vm, key=lambda v: v["vm_id"] or 0)}
