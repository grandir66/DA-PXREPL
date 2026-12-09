"""Dove sta ADESSO la VM di ogni job di replica, vista dall'elenco (3.36.0).

Riccardo, 9 dicembre 2026: il job è della VM, non dell'host. La corsa lo sa
già (`vm_locator`); qui lo stesso sguardo serve PRIMA della corsa: all'elenco
dei job («ora su DTS-PX-UP», «nodo non censito») e al controllo delle sei ore,
che avvisa finché c'è tempo di censire il nodo o riportare la VM.

Esiti, mai confusi: `a_posto`, `spostata` (su un nodo censito: la corsa la
segue da sola), `non_censito`, `sulla_destinazione`, `non_so`.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List, Optional, Set

logger = logging.getLogger("dapx.posizione_vm")

DA_AVVISARE = ("non_censito", "sulla_destinazione")


def valuta(
    vm_id: Optional[int],
    nodo_registrato: Optional[str],
    nodo_destinazione: Optional[str],
    vm_del_cluster: Optional[Dict[int, str]],
    nodi_censiti: Set[str],
) -> Dict[str, Any]:
    """Funzione pura. `vm_del_cluster`: vmid → nome del nodo, None = il cluster non risponde."""
    if not vm_id or vm_del_cluster is None:
        return {"esito": "non_so", "nodo": None}
    nodo = vm_del_cluster.get(int(vm_id))
    if nodo is None:
        return {"esito": "non_so", "nodo": None}
    if nodo == nodo_registrato:
        return {"esito": "a_posto", "nodo": nodo}
    if nodo_destinazione and nodo == nodo_destinazione:
        return {"esito": "sulla_destinazione", "nodo": nodo}
    if nodo not in nodi_censiti:
        return {"esito": "non_censito", "nodo": nodo}
    return {"esito": "spostata", "nodo": nodo}


def frase(vm_id: int, vm_name: Optional[str], esito: str, nodo: Optional[str], registrato: Optional[str]) -> str:
    chi = f"VM {vm_id} {vm_name or ''}".strip()
    if esito == "non_censito":
        return (f"- {chi}: ora è su {nodo}, che non è censito in DA-PXREPL (era su {registrato}). "
                f"La replica fallirà finché il nodo non viene censito col suo nome Proxmox o la VM non torna indietro.")
    if esito == "sulla_destinazione":
        return (f"- {chi}: ora è su {nodo}, che è il nodo di destinazione della sua replica. "
                f"La replica non può partire: riportare la VM su un altro nodo o rivedere il job.")
    return f"- {chi}: {esito} ({nodo})"


async def posizioni(db, ssh_service, jobs: Iterable[Any]) -> List[Dict[str, Any]]:
    """Una riga per job. Una chiamata al cluster per nodo sorgente (in memoria 60 s)."""
    from database import Node
    from services.vm_locator import _mappa_del_cluster_di

    nodi = {n.id: n for n in db.query(Node).all()}
    censiti = {n.name for n in nodi.values() if n.is_active and n.node_type == "pve"}
    mappe: Dict[int, Optional[Dict[int, str]]] = {}
    esito: List[Dict[str, Any]] = []
    for j in jobs:
        sorgente = nodi.get(j.source_node_id)
        destinazione = nodi.get(j.dest_node_id)
        if not j.vm_id or sorgente is None:
            continue
        if sorgente.id not in mappe:
            try:
                m = await _mappa_del_cluster_di(ssh_service, db, sorgente)
            except Exception as e:  # pragma: no cover - difensivo
                logger.debug("posizione VM, cluster di %s: %s", sorgente.name, e)
                m = None
            mappe[sorgente.id] = m.vm if m is not None else None
        v = valuta(j.vm_id, sorgente.name, destinazione.name if destinazione else None, mappe[sorgente.id], censiti)
        esito.append({
            "job_id": j.id, "vm_id": j.vm_id, "vm_name": j.vm_name,
            "nodo_registrato": sorgente.name, **v,
        })
    return esito
