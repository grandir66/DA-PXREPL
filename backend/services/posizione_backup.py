"""Dove sta ADESSO la VM di un job di backup PBS.

20/12/2026, Domarc: `vzdump` lanciato su un nodo dove la VM non c'è più non
stampa niente ed esce 0, e il giro risultava riuscito senza aver copiato nulla.
Qui «la VM non c'è» e «non ho letto il cluster» restano due esiti diversi:

- `a_posto`      sta sul nodo registrato;
- `spostata`     sta su un altro nodo censito: il backup parte da lì;
- `non_censito`  sta su un nodo che DA-PXREPL non conosce;
- `assente`      il cluster ha risposto e la VM non c'è;
- `non_letto`    il cluster non ha risposto: della VM non si sa niente.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

DA_FERMARE = ("assente", "non_censito")
_SNAPSHOT = r"\b((?:vm|ct)/{vmid}/\d{{4}}-\d\d-\d\dT\d\d:\d\d:\d\dZ)"


def nome_vm(vm_id: int, vm_name: Optional[str]) -> str:
    return f"VM {vm_id} ({vm_name or 'nome non noto'})"


def valuta(vm_id: int, registrato: str, vm_del_cluster: Optional[Dict[int, str]],
           censiti: Iterable[str]) -> Tuple[str, Optional[str]]:
    """(esito, nodo). `vm_del_cluster`: vmid → nodo, None se il cluster non ha risposto."""
    if vm_del_cluster is None:
        return "non_letto", None
    nodo = vm_del_cluster.get(int(vm_id))
    if nodo is None:
        return "assente", None
    if nodo == registrato:
        return "a_posto", nodo
    return ("spostata" if nodo in censiti else "non_censito"), nodo


def frase(esito: str, vm_id: int, vm_name: Optional[str], registrato: str, nodo: Optional[str]) -> str:
    chi = nome_vm(vm_id, vm_name)
    if esito == "assente":
        return (f"La {chi} non è più nel cluster di {registrato} (spostata fuori o cancellata): "
                f"backup non fatto. Rivedere o spegnere il job")
    if esito == "non_censito":
        return (f"La {chi} ora è su {nodo}, che non è censito in DA-PXREPL: backup non fatto. "
                f"Censire il nodo col suo nome Proxmox o riportare la VM")
    if esito == "non_letto":
        return f"Non sono riuscito a leggere il cluster di {registrato}: non so dove sia la {chi}"
    if esito == "spostata":
        return f"La {chi} ora è su {nodo} (era registrata su {registrato}): il backup parte da {nodo}"
    return ""


def snapshot_fatto(output: str, vm_id: int) -> Tuple[bool, Optional[str]]:
    """(vzdump dice di aver finito questa VM, percorso dello snapshot se si legge)."""
    testo = output or ""
    if not re.search(rf"Finished Backup of VM {int(vm_id)}\b", testo):
        return False, None
    trovati = re.findall(_SNAPSHOT.format(vmid=int(vm_id)), testo)
    return True, max(trovati) if trovati else None


def _censiti(db) -> Dict[str, Any]:
    from database import Node

    return {n.name: n for n in db.query(Node).filter(Node.is_active == True,  # noqa: E712
                                                     Node.node_type == "pve").all()}


async def _vm_del_cluster(db, ssh_service, nodo) -> Optional[Dict[int, str]]:
    from services import vm_locator

    mappa = await vm_locator._mappa_del_cluster_di(ssh_service, db, nodo)
    return mappa.vm if mappa is not None else None


async def nodo_del_backup(db, ssh_service, job, registrato) -> Tuple[str, Any, str]:
    """(esito, Node da cui lanciare il backup o None, frase)."""
    from services import vm_locator

    censiti = _censiti(db)
    vm = await _vm_del_cluster(db, ssh_service, registrato)
    if vm is not None and int(job.vm_id) not in vm:
        # L'elenco può avere fino a un minuto: prima di dire «non c'è» lo si rilegge.
        vm_locator.svuota_cache()
        vm = await _vm_del_cluster(db, ssh_service, registrato)
    esito, nome = valuta(job.vm_id, registrato.name, vm, censiti)
    testo = frase(esito, job.vm_id, job.vm_name, registrato.name, nome)
    if esito in DA_FERMARE:
        return esito, None, testo
    return esito, (censiti[nome] if esito == "spostata" else registrato), testo


async def posizioni(db, ssh_service, jobs: Iterable[Any]) -> List[Dict[str, Any]]:
    """Una riga per job, per la pagina. Un nodo sorgente si legge una volta sola."""
    from database import Node

    nodi = {n.id: n for n in db.query(Node).all()}
    censiti = _censiti(db)
    lette: Dict[int, Optional[Dict[int, str]]] = {}
    righe: List[Dict[str, Any]] = []
    for job in jobs:
        nodo = nodi.get(job.source_node_id)
        if nodo is None:
            continue
        if nodo.id not in lette:
            lette[nodo.id] = await _vm_del_cluster(db, ssh_service, nodo)
        esito, dove = valuta(job.vm_id, nodo.name, lette[nodo.id], censiti)
        righe.append({"job_id": job.id, "vm_id": job.vm_id, "vm_name": job.vm_name,
                      "esito": esito, "nodo": dove, "nodo_registrato": nodo.name})
    return righe
