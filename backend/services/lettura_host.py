"""Lettura leggera dello stato di un host Proxmox o PBS: pool ZFS, servizi, orologio.

Un comando ssh solo per host, tutto in lettura, con i nomi fissi scritti qui: nessuna parte viene
da fuori. Ogni pezzo ha il suo tetto, perché `zpool` può restare appeso quando un pool è sospeso.
Un pezzo che non risponde vale `None` («non letto»), mai una lista vuota.
"""
from __future__ import annotations

import logging
import re
import shlex
import time
from typing import Any, Dict, List, Optional

from services import pbs_raccolta
from services.cache_breve import con_cache

logger = logging.getLogger(__name__)

VITA_S = 300            # chi riapre la pagina entro cinque minuti riceve la stessa lettura
VITA_RILETTURA_S = 20   # anche col pulsante «Rileggi» non si torna sull'host prima di tanto
TETTO_S = 30            # tetto dell'intero comando
TETTO_PEZZO_S = 8       # tetto di ogni pezzo sull'host

SERVIZI = {
    "pve": ("pve-cluster", "pvedaemon", "pveproxy", "pvestatd", "pvescheduler"),
    "pbs": ("proxmox-backup", "proxmox-backup-proxy"),
}


def comando(tipo: str) -> str:
    servizi = " ".join(shlex.quote(s) for s in SERVIZI["pbs" if tipo == "pbs" else "pve"])
    tetto = f"timeout {TETTO_PEZZO_S}"
    return (
        "export LC_ALL=C; echo '@@ORA'; date +%s; "
        f"{tetto} timedatectl show -p NTPSynchronized --value 2>/dev/null; "
        "echo '@@POOL'; if command -v zpool >/dev/null 2>&1; then "
        f"{tetto} zpool list -H -p -o name,health,capacity 2>/dev/null && echo '@@POOL_OK'; "
        f"echo '@@ERRORI'; {tetto} zpool status -p 2>/dev/null && echo '@@ERRORI_OK'; "
        "else echo '@@SENZA_ZFS'; fi; "
        f"echo '@@SERVIZI'; {tetto} systemctl show -p Id,LoadState,ActiveState {servizi} 2>/dev/null; "
        "echo '@@FINE'"
    )


def _blocchi(uscita: str) -> Dict[str, List[str]]:
    blocchi: Dict[str, List[str]] = {}
    attuale: Optional[List[str]] = None
    for riga in uscita.splitlines():
        if riga.startswith("@@"):
            attuale = blocchi.setdefault(riga[2:].strip(), [])
        elif attuale is not None:
            attuale.append(riga)
    return blocchi


_CONTI = re.compile(r"^\s+(\S+)\s+([A-Z]+)\s+(\d+)\s+(\d+)\s+(\d+)(?:\s|$)")


def _errori_per_pool(righe: List[str]) -> Dict[str, Dict[str, Any]]:
    """Da `zpool status -p`: per pool, i dispositivi con errori e se ci sono dati rovinati."""
    pool: Dict[str, Dict[str, Any]] = {}
    attuale: Optional[Dict[str, Any]] = None
    for riga in righe:
        testa = re.match(r"^\s*pool:\s*(\S+)", riga)
        if testa:
            attuale = pool.setdefault(testa.group(1), {"dispositivi": [], "dati_rovinati": False})
            continue
        if attuale is None:
            continue
        if riga.startswith("errors:"):
            attuale["dati_rovinati"] = "No known data errors" not in riga
            continue
        m = _CONTI.match(riga)
        if m and any(int(m.group(i)) for i in (3, 4, 5)):
            attuale["dispositivi"].append(m.group(1))
    return pool


def _pool(blocchi: Dict[str, List[str]]) -> Optional[List[Dict[str, Any]]]:
    if "SENZA_ZFS" in blocchi:
        return []
    if "POOL_OK" not in blocchi:
        return None
    errori = _errori_per_pool(blocchi.get("ERRORI", [])) if "ERRORI_OK" in blocchi else {}
    fuori = []
    for riga in blocchi.get("POOL", []):
        parti = riga.split("\t")
        if len(parti) < 3:
            continue
        e = errori.get(parti[0])
        fuori.append({
            "nome": parti[0], "salute": parti[1],
            "pieno": int(parti[2]) if parti[2].isdigit() else None,
            # None = `zpool status` non letto: non è «nessun errore»
            "dispositivi_con_errori": e["dispositivi"] if e else None,
            "dati_rovinati": e["dati_rovinati"] if e else None,
        })
    return fuori


def _servizi(righe: List[str]) -> Optional[Dict[str, str]]:
    """{servizio: stato}. Un servizio che l'host non conosce vale «assente»."""
    fuori: Dict[str, str] = {}
    voce: Dict[str, str] = {}
    for riga in [*righe, ""]:
        if "=" in riga:
            chiave, _, valore = riga.partition("=")
            voce[chiave] = valore.strip()
        elif voce:
            nome = voce.get("Id", "").removesuffix(".service")
            if nome:
                fuori[nome] = "assente" if voce.get("LoadState") == "not-found" else voce.get("ActiveState", "")
            voce = {}
    return fuori or None


def analizza(uscita: str, chiesto: float, risposto: float) -> Dict[str, Any]:
    """`chiesto` e `risposto` sono l'ora dell'appliance prima e dopo la lettura.

    L'orologio dell'host si confronta con quell'intervallo: dentro, lo scarto è zero. Così
    un host lento a rispondere non sembra un host con l'ora sbagliata.
    """
    blocchi = _blocchi(uscita)
    if "FINE" not in blocchi:
        raise ValueError("lettura dell'host incompleta")
    ora = blocchi.get("ORA", [])
    scarto = None
    if ora and ora[0].strip().isdigit():
        host = int(ora[0])
        scarto = 0 if chiesto - 1 <= host <= risposto + 1 else round(host - (chiesto if host < chiesto else risposto))
    ntp = ora[1].strip() if len(ora) > 1 else ""
    return {
        "scarto_s": scarto,
        "ntp": {"yes": True, "no": False}.get(ntp),
        "pool": _pool(blocchi),
        "servizi": _servizi(blocchi.get("SERVIZI", [])),
    }


async def _leggi(node) -> Dict[str, Any]:
    chiesto = time.time()
    try:
        ok, uscita, errore = await pbs_raccolta._esegui(node, comando(node.node_type), timeout=TETTO_S)
        if not ok:
            raise RuntimeError(errore or "nessuna risposta")
        dati = analizza(uscita, chiesto, time.time())
    except Exception as e:  # noqa: BLE001 - un host muto non ferma la pagina: è «non letto»
        logger.warning(f"Stato dell'host {node.name} non letto: {e}")
        dati = None
    # Anche la mancata risposta si tiene per la vita della cache: riaprire la pagina non deve
    # rimettersi in coda per tutto il tetto su un host che non risponde.
    return {"letto": time.time(), "dati": dati}


async def leggi(node, rileggi: bool = False) -> Dict[str, Any]:
    """{'letto': epoch, 'dati': lettura oppure None se l'host non ha risposto}."""
    return await con_cache(f"lettura_host:{node.id}", VITA_RILETTURA_S if rileggi else VITA_S,
                           lambda: _leggi(node))
