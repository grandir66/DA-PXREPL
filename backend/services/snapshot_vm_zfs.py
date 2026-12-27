"""Gli snapshot ZFS dei dischi di una VM, distinti da quelli di Proxmox.

Uno snapshot fatto da Proxmox su ZFS è *anche* uno snapshot ZFS del disco: lo
stesso nome sta sul disco e nella configurazione della VM. Toglierlo dal solo
disco (`zfs destroy`, o un `zfs rollback -r` a uno più vecchio) lascia nella
configurazione una voce che non torna più indietro e non si cancella. Qui si
legge a chi appartiene ogni snapshot prima di toccarlo; se non si legge, ci si
ferma (28/12/2026).
"""

from __future__ import annotations

import re
import shlex
from typing import Dict, Iterable, List, Optional, Set

from fastapi import HTTPException

from services import stato_ospite
from services.ssh_service import ssh_service

_SEZIONE = re.compile(r"^\[([^\]]+)\]\s*$")
# Quelli che «elimina tutti» può togliere. Gli `syncoid_` no: sono la base
# comune della replica, senza la quale la corsa dopo riparte da zero.
_DI_SERVIZIO = re.compile(r"^(autosnap|manual)_")


def nomi_da_config(testo: str) -> Set[str]:
    """I nomi degli snapshot scritti nella configurazione di una VM."""
    trovati = (_SEZIONE.match(r) for r in (testo or "").splitlines())
    nomi = {m.group(1) for m in trovati if m}
    return {n for n in nomi if n != "PENDING" and ":" not in n}


async def nomi_proxmox(nodo, vmid: int) -> Optional[Set[str]]:
    """Gli snapshot che Proxmox conosce per questa VM. None = non so."""
    vmid = int(vmid)
    esito = await ssh_service.execute(
        command=(
            f"cat /etc/pve/qemu-server/{vmid}.conf 2>/dev/null || cat /etc/pve/lxc/{vmid}.conf"
        ),
        timeout=20, **stato_ospite._accesso(nodo),
    )
    if not esito.success or not (esito.stdout or "").strip():
        return None
    return nomi_da_config(esito.stdout)


async def esigi_nomi_proxmox(nodo, vmid: int) -> Set[str]:
    nomi = await nomi_proxmox(nodo, vmid)
    if nomi is None:
        raise HTTPException(
            status_code=409,
            detail=f"Non riesco a leggere su {nodo.name} gli snapshot Proxmox della VM {vmid}: niente è stato toccato",
        )
    return nomi


async def leggi_dischi(nodo, dischi: Iterable[str]) -> Dict[str, List[dict]]:
    """Gli snapshot di ogni disco dal più vecchio al più nuovo: `nome`, `creato` (epoch), `usato`."""
    esiti: Dict[str, List[dict]] = {}
    for disco in dischi:
        letto = await ssh_service.execute(
            command=f"zfs list -H -p -t snapshot -o name,creation,used -s createtxg {shlex.quote(disco)}",
            timeout=60, **stato_ospite._accesso(nodo),
        )
        if not letto.success:
            motivo = (letto.stderr or "nessuna risposta").strip()[:200]
            raise HTTPException(
                status_code=502, detail=f"Snapshot di {disco} non leggibili su {nodo.name}: {motivo}",
            )
        righe = [r.split("\t") for r in (letto.stdout or "").splitlines() if "@" in r]
        esiti[disco] = [
            {"nome": r[0].split("@", 1)[1], "creato": int(r[1]), "usato": int(r[2]) if r[2].isdigit() else None}
            for r in righe if len(r) >= 3 and r[1].isdigit()
        ]
    return esiti


def piu_recenti(snapshot_disco: List[dict], nome: str) -> List[str]:
    """I nomi venuti dopo `nome` sullo stesso disco; vuoto se `nome` non c'è."""
    nomi = [s["nome"] for s in snapshot_disco]
    return nomi[nomi.index(nome) + 1:] if nome in nomi else []


async def esigi_rollback_innocuo(nodo, vmid: int, dischi: List[str], nome: str) -> None:
    """`zfs rollback -r` distrugge gli snapshot più recenti: non quelli di Proxmox."""
    if not dischi:
        return  # lo dice `riporta_dischi`
    di_proxmox = await esigi_nomi_proxmox(nodo, vmid)
    per_disco = await leggi_dischi(nodo, dischi)
    persi = sorted({n for s in per_disco.values() for n in piu_recenti(s, nome)} & di_proxmox)
    if persi:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Tornare a {nome} cancellerebbe dal disco gli snapshot Proxmox più recenti: {', '.join(persi)}. "
                "Vanno eliminati prima dall'elenco Proxmox: nessun disco è stato toccato"
            ),
        )


async def esigi_dataset_senza_proxmox(nodo, dataset: str, nomi: Iterable[str]) -> None:
    """Per le rotte che lavorano su un dataset: `nomi` non devono essere di Proxmox."""
    usano = await stato_ospite.vm_che_usano(nodo, dataset)
    if usano is None:
        raise HTTPException(
            status_code=409, detail=f"Non riesco a leggere su {nodo.name} chi usa {dataset}: niente è stato toccato",
        )
    for vmid in sorted(usano):
        suoi = sorted(set(nomi) & await esigi_nomi_proxmox(nodo, vmid))
        if suoi:
            raise HTTPException(
                status_code=409,
                detail=f"Snapshot di Proxmox della VM {vmid}: {', '.join(suoi)}. Si eliminano dall'elenco Proxmox: niente è stato toccato",
            )


async def elimina(nodo, vmid: int, dischi: List[str], nome: str) -> List[str]:
    """Toglie lo snapshot `nome` (o tutti quelli di Sanoid e manuali con `all`)."""
    if not dischi:
        raise HTTPException(status_code=404, detail="Nessun disco ZFS trovato per questa VM")
    di_proxmox = await esigi_nomi_proxmox(nodo, vmid)
    if nome in di_proxmox:
        raise HTTPException(
            status_code=409,
            detail=f"{nome} è uno snapshot di Proxmox: si elimina dall'elenco Proxmox, altrimenti resta nella configurazione della VM",
        )
    per_disco = await leggi_dischi(nodo, dischi)
    da_togliere = [
        (disco, s["nome"]) for disco, elenco in per_disco.items() for s in elenco
        if s["nome"] not in di_proxmox
        and (_DI_SERVIZIO.match(s["nome"]) if nome == "all" else s["nome"] == nome)
    ]
    if not da_togliere and nome != "all":
        raise HTTPException(status_code=404, detail=f"Lo snapshot {nome} non c'è su nessun disco della VM")
    fatti, errori = [], []
    for disco, snap in da_togliere:
        esito = await ssh_service.execute(
            command=f"zfs destroy {shlex.quote(f'{disco}@{snap}')}", timeout=120, **stato_ospite._accesso(nodo),
        )
        if esito.success:
            fatti.append(f"{disco}@{snap}")
        else:
            errori.append(f"{disco}@{snap}: {(esito.stderr or 'nessuna risposta').strip()[:200]}")
    if errori:
        raise HTTPException(
            status_code=500,
            detail=f"Eliminati {len(fatti)} su {len(da_togliere)}. Non riusciti: {'; '.join(errori[:5])}",
        )
    return [f"{f}: OK" for f in fatti]


async def perche_non_torna(nodo, vmid: int, dischi: List[str], nome: str) -> str:
    """Dopo un rollback Proxmox rifiutato: gli snapshot più recenti che lo bloccano.

    Proxmox su ZFS torna solo all'ultimo snapshot del disco; quelli di Sanoid o
    della replica fatti dopo lo fermano, e il suo messaggio non dice quali."""
    di_proxmox = await nomi_proxmox(nodo, vmid) or set()
    dopo = {n for s in (await leggi_dischi(nodo, dischi)).values() for n in piu_recenti(s, nome)}
    altri = sorted(n for n in dopo if not n.startswith("__replicate_"))
    if not altri:
        return ""
    suoi = [n for n in altri if n in di_proxmox]
    mostra = ", ".join(altri[:4]) + (f" e altri {len(altri) - 4}" if len(altri) > 4 else "")
    return (
        f"Sul disco ci sono {len(altri)} snapshot più recenti ({len(suoi)} di Proxmox): {mostra}. "
        "Proxmox torna solo all'ultimo: la VM non è cambiata"
    )
