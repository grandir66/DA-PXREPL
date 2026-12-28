"""Quando una copia di VM può sostituire quella che trova sulla destinazione.

Fino alla 3.64.0 un job di copia cancellava qualunque VM trovasse con l'id di
destinazione, anche una VM estranea; e un controllo via ssh non riuscito valeva
«non c'è» (28/12/2026). Ora ogni job lascia un segno suo (un gettone casuale)
nelle note della VM che crea, e cancella solo una VM **spenta** che porta quel
segno. Senza segno serve la conferma di una persona, legata alla configurazione
della VM che ha visto: se nel frattempo la VM è cambiata, la conferma non vale.
Se la lettura non riesce non si cancella niente.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import shlex
from dataclasses import dataclass
from typing import Optional
from urllib.parse import quote, unquote

_SEGNO = re.compile(r"dapx-copia-[0-9a-f]{32}-[0-9]+-[0-9]+(?![0-9])")
_FILE = re.compile(r"/etc/pve/nodes/([^/\s]+)/(qemu-server|lxc)/[0-9]+\.conf")


class CopiaRifiutata(Exception):
    """La VM sulla destinazione non si può toccare."""


def nuovo_gettone() -> str:
    return secrets.token_hex(16)


def componi_segno(gettone: str, vm_origine: int, vm_destinazione: int) -> str:
    if not re.fullmatch(r"[0-9a-f]{32}", gettone or ""):
        raise ValueError("gettone della copia non valido")
    return f"dapx-copia-{gettone}-{int(vm_origine)}-{int(vm_destinazione)}"


@dataclass
class VmTrovata:
    vm_id: int
    nome: str
    stato: str
    impronta: str
    note: str

    @property
    def etichetta(self) -> str:
        return f"{self.vm_id} «{self.nome}»"

    def ha_segno(self, segno: Optional[str]) -> bool:
        return bool(segno) and segno in _SEGNO.findall(self.note)


async def leggi_vm(esegui, vm_id: int, vm_type: str) -> Optional[VmTrovata]:
    """La VM con quell'id sul nodo, None se l'id è libero.

    `esegui(comando)` lancia sul nodo. Ogni risposta incompleta alza
    `CopiaRifiutata`: «non so» non è «non c'è».
    """
    vm_id = int(vm_id)
    r = await esegui(
        "test -r /etc/pve/.version || exit 3; "
        f"for f in /etc/pve/nodes/*/qemu-server/{vm_id}.conf /etc/pve/nodes/*/lxc/{vm_id}.conf; do "
        "[ -e \"$f\" ] && echo \"DAPX_FILE $f\"; done; "
        "echo \"DAPX_LOCALE $(readlink /etc/pve/local)\"; echo DAPX_FINE"
    )
    righe = (r.stdout or "").strip().splitlines()
    locale = next((x.split("nodes/", 1)[1].strip() for x in righe
                   if x.startswith("DAPX_LOCALE ") and "nodes/" in x), "")
    if not r.success or not righe or righe[-1] != "DAPX_FINE" or not locale:
        raise CopiaRifiutata(
            f"Non riesco a leggere se sulla destinazione esiste già una VM con id {vm_id}: "
            f"copia fermata, niente è stato cancellato. {(r.stderr or '').strip()[:200]}".strip())
    trovati = [_FILE.search(x) for x in righe if x.startswith("DAPX_FILE ")]
    if not trovati:
        return None
    if any(m is None for m in trovati) or len(trovati) != 1:
        raise CopiaRifiutata(f"Lettura della VM {vm_id} sulla destinazione non chiara: copia fermata")
    nodo, cartella = trovati[0].groups()
    if nodo != locale:
        raise CopiaRifiutata(
            f"L'id {vm_id} è già usato da una VM sul nodo {nodo} dello stesso cluster: "
            "scegli un altro id di destinazione")
    if cartella != ("lxc" if vm_type == "lxc" else "qemu-server"):
        raise CopiaRifiutata(
            f"L'id {vm_id} sulla destinazione è di un altro tipo ({'container' if cartella == 'lxc' else 'VM'}): "
            "scegli un altro id di destinazione")

    cmd = "pct" if vm_type == "lxc" else "qm"
    r = await esegui(f"{cmd} status {vm_id} && echo DAPX_CONFIG && {cmd} config {vm_id} --current 1 && echo DAPX_FINE")
    testa, sep, coda = (r.stdout or "").partition("DAPX_CONFIG\n")
    stato = re.search(r"^status:\s*(\S+)", testa, re.M)
    if not r.success or not sep or not stato or not coda.rstrip().endswith("DAPX_FINE"):
        raise CopiaRifiutata(
            f"Sulla destinazione c'è già una VM con id {vm_id} ma non riesco a leggerla: "
            f"copia fermata, niente è stato cancellato. {(r.stderr or '').strip()[:200]}".strip())
    config = sorted(x.rstrip() for x in coda.rstrip()[:-len("DAPX_FINE")].splitlines() if x.strip())
    if not config:
        raise CopiaRifiutata(f"Configurazione della VM {vm_id} sulla destinazione vuota: copia fermata")
    campi = dict(x.split(":", 1) for x in config if ":" in x)
    return VmTrovata(
        vm_id=vm_id,
        nome=(campi.get("name") or campi.get("hostname") or "senza nome").strip(),
        stato=stato.group(1),
        impronta=hashlib.sha256("\n".join(config).encode()).hexdigest(),
        note=unquote((campi.get("description") or "").strip()),
    )


def controlla_sostituibile(vm: VmTrovata, segno: Optional[str], conferma: Optional[str] = None) -> None:
    """Alza `CopiaRifiutata` se la VM trovata non si può cancellare."""
    if vm.stato != "stopped":
        raise CopiaRifiutata(
            f"La VM {vm.etichetta} sulla destinazione non è spenta (stato: {vm.stato}): non la sostituisco. "
            "Spegnila, oppure scegli un altro id di destinazione")
    if conferma and conferma == vm.impronta:
        return
    if conferma:
        raise CopiaRifiutata(
            f"La VM {vm.etichetta} sulla destinazione è cambiata dopo la conferma: copia fermata, "
            "niente è stato cancellato")
    if not vm.ha_segno(segno):
        raise CopiaRifiutata(
            f"La VM {vm.etichetta} sulla destinazione non porta il segno di questo job: non la cancello. "
            "Se è una sua vecchia copia, avvia il job a mano dalla pagina Migrazioni e conferma la sostituzione")


async def lascia_segno(esegui, vm_id: int, vm_type: str, segno: str) -> bool:
    """Scrive il segno nelle note della VM appena creata, tenendo le note che ha."""
    try:
        vm = await leggi_vm(esegui, vm_id, vm_type)
    except CopiaRifiutata:
        return False
    if vm is None:
        return False
    # Le note arrivano dall'originale, che può essere a sua volta una copia.
    note = "\n".join(x for x in vm.note.splitlines() if not _SEGNO.search(x)).rstrip()
    testo = f"{note}\n\n{segno}" if note else segno
    cmd = "pct" if vm_type == "lxc" else "qm"
    r = await esegui(f"{cmd} set {int(vm_id)} --description {shlex.quote(testo)}")
    return bool(r.success)


def codifica_note(testo: str) -> str:
    """Come `qm config` stampa le note (serve alle prove)."""
    return quote(testo, safe=" -_.,;/()")
