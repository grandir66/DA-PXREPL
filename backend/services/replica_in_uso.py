"""Prima di scrivere sulla destinazione: chi usa quel disco?

Una corsa riporta il disco della replica allo stato dell'origine (`zfs receive
-F`). Con la VM accesa glielo cambia sotto; se la replica lavora al posto
dell'originale si perde quello che ha scritto. Fino alla 3.71.0 fermava la
corsa solo un «Ritorno all'originale» aperto (29/12/2026).

Accesa o stato non letto: non si scrive. Un nodo muto non è una VM spenta.
"""

from __future__ import annotations

from typing import Optional, Set

from services.replica_identity import estrai_identita_da_descrizione, valore_config
from services.ssh_service import ssh_service
from services.stato_ospite import ASSENTE, SCONOSCIUTO, nome_ospite, ospite_del_nodo, vm_che_usano


def id_replica(job) -> Optional[int]:
    vmid = job.dest_vm_id or job.vm_id
    return int(vmid) if vmid else None


async def _senza_pve(nodo) -> bool:
    """True solo se il nodo risponde e non è un Proxmox: lì non ci sono VM.
    Un nodo muto, o un Proxmox con `/etc/pve` giù, resta «non so»."""
    esito = await ssh_service.execute(
        hostname=nodo.hostname, command="command -v qm >/dev/null 2>&1 && echo con-pve || echo senza-pve",
        port=nodo.ssh_port or 22, username=nodo.ssh_user or "root",
        key_path=nodo.ssh_key_path or "/root/.ssh/id_rsa", timeout=20,
    )
    return esito.success and (esito.stdout or "").strip() == "senza-pve"


async def _usano(job, dest_node) -> Optional[Set[int]]:
    """Le VM del nodo che hanno il disco di destinazione del job. None = non so."""
    if (job.sync_method or "syncoid") != "syncoid":
        # vzdump e BTRFS non hanno un dataset: conta la VM che verrebbe sostituita.
        return {id_replica(job)} if id_replica(job) else set()
    return await vm_che_usano(dest_node, job.dest_dataset)


async def motivo_non_scrivere(job, dest_node) -> Optional[str]:
    """Perché la corsa non deve scrivere sulla destinazione, o None se può."""
    usano = await _usano(job, dest_node)
    if usano is None:
        if await _senza_pve(dest_node):
            return None
        return f"Non si legge su {dest_node.name} quali VM usano {job.dest_dataset}: la corsa non parte, niente è stato toccato"
    for vmid in sorted(usano):
        ospite = await ospite_del_nodo(dest_node, vmid)
        if ospite.stato in ("stopped", ASSENTE):
            continue
        if ospite.stato == SCONOSCIUTO:
            if await _senza_pve(dest_node):
                return None
            return f"Non si legge lo stato della VM {vmid} su {dest_node.name}: la corsa non parte, niente è stato toccato"
        nome = await nome_ospite(dest_node, vmid, ospite.tipo)
        return (
            f"La VM {vmid} {nome}".rstrip() + f" su {dest_node.name} non è spenta ({ospite.stato}) e usa il disco di questa replica: "
            "la corsa le riporterebbe il disco indietro, quindi non parte. Se lavora al posto dell'originale usare "
            "«Ritorno all'originale»; altrimenti spegnerla"
        )
    return None


async def _e_replica_di(nodo, vmid: int, vmid_origine) -> bool:
    """La VM porta nelle note il segno di replica di quell'origine?"""
    esito = await ssh_service.execute(
        hostname=nodo.hostname, command=f"qm config {int(vmid)} 2>/dev/null", port=nodo.ssh_port or 22,
        username=nodo.ssh_user or "root", key_path=nodo.ssh_key_path or "/root/.ssh/id_rsa", timeout=20,
    )
    note = estrai_identita_da_descrizione(valore_config(esito.stdout or "", "description")) if esito.success else {}
    return bool(vmid_origine) and note.get("source_vmid") == int(vmid_origine)


async def disco_di_altri(nodo, dataset: str, *, vmid_replica, vmid_origine, solo_certo: bool = False) -> Optional[str]:
    """Il dataset è il disco di una VM che non è questa replica? Motivo, o None se è libero o nostro.

    `solo_certo` alla creazione del job, che non scrive niente: un nodo che non
    risponde non la ferma, si ricontrolla prima di sostituire il disco."""
    usano = await vm_che_usano(nodo, dataset)
    if usano is None:
        if solo_certo or await _senza_pve(nodo):
            return None
        return f"Non si legge su {nodo.name} quali VM usano {dataset}: niente è stato toccato"
    for vmid in sorted(usano - {int(vmid_replica or 0)}):
        if await _e_replica_di(nodo, vmid, vmid_origine):
            continue
        nome = await nome_ospite(nodo, vmid, None) or await nome_ospite(nodo, vmid, "lxc")
        return f"Su {nodo.name} {dataset} è un disco della VM {vmid} {nome}".rstrip() + ", che non è la replica di questo job: non si sostituisce"
    return None
