"""Stato di una VM o di un container letto prima di toccarne i dischi.

Riportare un disco a uno snapshot, o ripristinarci sopra un backup, con la
macchina accesa la rovina. Le rotte lo facevano senza guardare (revisione di
fine anno, 26/12/2026). Qui lo stato ha tre esiti: spenta o assente si può,
accesa no, **non letto nemmeno**: un errore di trasporto non è «spenta».
"""

from __future__ import annotations

import re
import shlex
from typing import List, NamedTuple, Optional, Set

from fastapi import HTTPException

from services.ssh_service import ssh_service

ASSENTE = "assente"
SCONOSCIUTO = "sconosciuto"

_DISCO_DI_VM = re.compile(r"^(?:vm|subvol|base)-\d+-")
_RIGA_CONF = re.compile(r"^/etc/pve/(?:qemu-server|lxc)/(\d+)\.conf:\s*\w+:\s*([^,\s]+)")


class Ospite(NamedTuple):
    tipo: Optional[str]  # "qemu", "lxc" o None
    stato: str  # "running", "stopped", altro stato di qm/pct, ASSENTE, SCONOSCIUTO


def _accesso(nodo) -> dict:
    return {
        "hostname": nodo.hostname,
        "port": nodo.ssh_port or 22,
        "username": nodo.ssh_user or "root",
        "key_path": nodo.ssh_key_path or "/root/.ssh/id_rsa",
    }


async def leggi_ospite(vmid: int, **accesso) -> Ospite:
    """Chi ha questo id sul nodo, e com'è. `accesso`: hostname, port, username, key_path."""
    for tipo, strumento in (("qemu", "qm"), ("lxc", "pct")):
        esito = await ssh_service.execute(command=f"{strumento} status {int(vmid)} 2>&1", timeout=20, **accesso)
        trovato = re.search(r"status:\s*(\S+)", esito.stdout or "")
        if esito.success and trovato:
            return Ospite(tipo, trovato.group(1))
        testo = f"{esito.stdout or ''} {esito.stderr or ''}"
        if esito.exit_code in (-1, 255) or "does not exist" not in testo:
            return Ospite(None, SCONOSCIUTO)
    return Ospite(None, ASSENTE)


async def ospite_del_nodo(nodo, vmid: int) -> Ospite:
    return await leggi_ospite(vmid, **_accesso(nodo))


async def nome_ospite(nodo, vmid: int, tipo: Optional[str]) -> str:
    """Il nome della macchina, vuoto se non si legge."""
    strumento, campo = ("pct", "hostname") if tipo == "lxc" else ("qm", "name")
    esito = await ssh_service.execute(
        command=f"{strumento} config {int(vmid)} 2>/dev/null | sed -n 's/^{campo}: //p' | head -1",
        timeout=20, **_accesso(nodo),
    )
    return (esito.stdout or "").strip() if esito.success else ""


async def vm_che_usano(nodo, dataset: str) -> Optional[Set[int]]:
    """Gli id del nodo che hanno questo dataset fra i dischi. None = non so.

    Il numero nel nome non basta: una replica può essere registrata con un id
    diverso e tenere il disco `vm-100-…` nella VM 900."""
    foglia = dataset.rpartition("/")[2]
    if not _DISCO_DI_VM.match(foglia):
        return set()
    modello = shlex.quote("[:/]" + foglia.replace(".", "[.]") + "(,|$)")
    esito = await ssh_service.execute(
        command=(
            f"test -d /etc/pve/qemu-server && {{ grep -HsE {modello} "
            "/etc/pve/qemu-server/*.conf /etc/pve/lxc/*.conf; echo letto; }"
        ),
        timeout=20, **_accesso(nodo),
    )
    if "letto" not in (esito.stdout or "").splitlines():
        return None
    usano: Set[int] = set()
    for riga in (esito.stdout or "").splitlines():
        trovata = _RIGA_CONF.match(riga)
        if not trovata or int(trovata.group(1)) in usano:
            continue
        percorso = await ssh_service.execute(
            command=f"pvesm path {shlex.quote(trovata.group(2))} 2>/dev/null", timeout=20, **_accesso(nodo),
        )
        letto = (percorso.stdout or "").strip()
        # Stesso nome su un altro pool: non è questo disco. Lo dice con certezza
        # solo /dev/zvol; una cartella può essere montata ovunque, e un percorso
        # non letto non dice niente: in quei casi si considera suo.
        if not percorso.success or not letto.startswith("/dev/zvol/") or letto == f"/dev/zvol/{dataset}":
            usano.add(int(trovata.group(1)))
    return usano


async def esigi_spente(nodo, ids) -> None:
    """409 se una di queste macchine è accesa sul nodo o se il suo stato non si legge."""
    for vmid in sorted({int(i) for i in ids if i}):
        ospite = await ospite_del_nodo(nodo, vmid)
        if ospite.stato in ("stopped", ASSENTE):
            continue
        if ospite.stato == SCONOSCIUTO:
            raise HTTPException(
                status_code=409,
                detail=f"Non riesco a leggere lo stato della VM {vmid} su {nodo.name}: nessun disco è stato toccato",
            )
        raise HTTPException(
            status_code=409,
            detail=f"La VM {vmid} su {nodo.name} non è spenta ({ospite.stato}): va spenta prima di riportare i dischi indietro",
        )


async def esigi_dataset_fermo(nodo, dataset: str, *altri_id) -> None:
    """Come `esigi_spente`, per chi usa questo dataset sul nodo."""
    usano = await vm_che_usano(nodo, dataset)
    if usano is None:
        raise HTTPException(
            status_code=409,
            detail=f"Non riesco a leggere su {nodo.name} chi usa {dataset}: nessun disco è stato toccato",
        )
    await esigi_spente(nodo, usano | set(altri_id))


async def riporta_dischi(nodo, dischi: List[str], snapshot: str) -> List[str]:
    """`zfs rollback -r` su tutti i dischi di una VM già accertata spenta.

    Prima si controlla che lo snapshot ci sia su ognuno: tornare indietro su
    un disco sì e su uno no lascia la macchina con i dischi di due momenti."""
    accesso = _accesso(nodo)
    if not dischi:
        raise HTTPException(status_code=404, detail="Nessun disco ZFS trovato per questa VM")
    for disco in dischi:
        c_e = await ssh_service.execute(
            command=f"zfs list -H -o name -t snapshot {shlex.quote(f'{disco}@{snapshot}')}", timeout=30, **accesso,
        )
        if not c_e.success:
            raise HTTPException(
                status_code=409,
                detail=f"Lo snapshot {snapshot} non c'è su {disco}, o il nodo non risponde: nessun disco è stato toccato",
            )
    fatti: List[str] = []
    for disco in dischi:
        esito = await ssh_service.execute(
            command=f"zfs rollback -r {shlex.quote(f'{disco}@{snapshot}')}", timeout=300, **accesso,
        )
        if not esito.success:
            errore = (esito.stderr or esito.stdout or "nessuna risposta").strip()
            tornati = f"già riportati: {', '.join(fatti)}" if fatti else "nessun disco riportato"
            raise HTTPException(status_code=500, detail=f"Rollback non riuscito su {disco}: {errore} ({tornati})")
        fatti.append(disco)
    return [f"{d}: OK" for d in fatti]
