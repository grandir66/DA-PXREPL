"""Job di backup configurati sugli host Proxmox (Datacenter → Backup), in sola lettura.

Riccardo, 09/12/2026: «la pagina job di backup dovrebbe avere i job configurati sugli host».
Sono i job `vzdump` del cluster (`pvesh get /cluster/backup`) e le loro ultime esecuzioni
(`pvesh get /cluster/tasks`). Proxmox non lega un'esecuzione al job che l'ha lanciata: le
esecuzioni si mostrano a parte, non come «ultimo esito» di un job.

Comandi fissi, nessun valore scelto dall'utente. Da qui non si modifica e non si lancia niente.
Risposta tenuta in memoria cinque minuti: una pagina aperta non fa un ssh per nodo a ogni clic.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

COMANDO = ("pvesh get /cluster/backup --output-format json 2>/dev/null || echo null; echo; echo @@@; "
           "pvesh get /cluster/tasks --output-format json 2>/dev/null || echo null")
CACHE_S = 300
MAX_ESECUZIONI = 30
_cache: Dict[str, Any] = {"quando": 0.0, "dati": None}


def _lista_id(v: Any) -> List[int]:
    return [int(x) for x in re.split(r"[,;\s]+", str(v or "")) if x.isdigit()]


def _con_nome(ids: List[int], nomi: Dict[int, str]) -> List[Dict[str, Any]]:
    return [{"id": i, "name": nomi.get(i)} for i in ids]


def _acceso(job: Dict[str, Any]) -> bool:
    if "enabled" in job:
        return bool(int(job.get("enabled") or 0))
    return not bool(int(job.get("disable") or 0))


def descrivi_job(job: Dict[str, Any], nomi: Dict[int, str], fonte: str) -> Dict[str, Any]:
    return {
        "id": str(job.get("id") or ""), "source_node": fonte, "enabled": _acceso(job),
        "schedule": job.get("schedule"), "storage": job.get("storage"), "mode": job.get("mode"),
        "all": bool(int(job.get("all") or 0)), "pool": job.get("pool") or None,
        "vms": _con_nome(_lista_id(job.get("vmid")), nomi),
        "exclude": _con_nome(_lista_id(job.get("exclude")), nomi),
        "node": job.get("node") or None, "retention": job.get("prune-backups") or None,
        "next_run": job.get("next-run"), "comment": (job.get("comment") or None),
    }


def descrivi_esecuzione(task: Dict[str, Any], nomi: Dict[int, str]) -> Dict[str, Any]:
    vmid = int(task["id"]) if str(task.get("id") or "").isdigit() else None
    stato = task.get("status")
    esito = "running" if not task.get("endtime") else (
        "success" if stato == "OK" else "warning" if str(stato or "").upper().startswith("WARNINGS") else "failed")
    return {
        "upid": task.get("upid"), "node": task.get("node"), "user": task.get("user"),
        "vm_id": vmid, "vm_name": nomi.get(vmid) if vmid is not None else None,
        "starttime": task.get("starttime"), "endtime": task.get("endtime"),
        "status": stato, "esito": esito,
    }


def leggi_risposta(testo: str) -> Tuple[Optional[list], Optional[list]]:
    """(job, task) dal testo del comando; None dove il nodo non ha risposto con una lista."""
    testa, _, coda = (testo or "").partition("@@@")
    fuori = []
    for pezzo in (testa, coda):
        try:
            v = json.loads(pezzo.strip() or "null")
        except json.JSONDecodeError:
            v = None
        fuori.append(v if isinstance(v, list) else None)
    return fuori[0], fuori[1]


async def _chiedi(node) -> Tuple[str, Optional[list], Optional[list], Optional[str]]:
    from services.ssh_service import ssh_service  # noqa: PLC0415
    try:
        r = await ssh_service.execute(hostname=node.hostname, command=COMANDO, port=node.ssh_port or 22,
                                      username=node.ssh_user or "root", key_path=node.ssh_key_path, timeout=40)
    except Exception as e:  # noqa: BLE001 - un nodo muto non ferma gli altri
        return node.name, None, None, str(e)[:200]
    if not r.success:
        return node.name, None, None, "il nodo non ha risposto"
    job, task = leggi_risposta(r.stdout)
    return node.name, job, task, None if job is not None else "risposta non leggibile"


async def leggi(db, forza: bool = False) -> Dict[str, Any]:
    """Job vzdump e ultime esecuzioni di tutti i nodi Proxmox in linea, senza doppioni."""
    if not forza and _cache["dati"] is not None and time.time() - _cache["quando"] < CACHE_S:
        return _cache["dati"]
    from database import Node  # noqa: PLC0415
    from services.pbs_raccolta import nomi_vm  # noqa: PLC0415

    nodi = db.query(Node).filter(Node.node_type == "pve", Node.is_active == True, Node.is_online == True).all()  # noqa: E712
    nomi = nomi_vm(db)
    risposte = await asyncio.gather(*[_chiedi(n) for n in nodi]) if nodi else []
    job: Dict[str, Dict[str, Any]] = {}
    esecuzioni: Dict[str, Dict[str, Any]] = {}
    errori: Dict[str, str] = {}
    for nome, lista_job, lista_task, errore in risposte:
        if errore:
            errori[nome] = errore
        for j in lista_job or []:
            if j.get("id") and str(j["id"]) not in job:
                job[str(j["id"])] = descrivi_job(j, nomi, nome)
        for t in lista_task or []:
            if t.get("type") == "vzdump" and t.get("upid") and t["upid"] not in esecuzioni:
                esecuzioni[t["upid"]] = descrivi_esecuzione(t, nomi)
    dati = {
        "jobs": sorted(job.values(), key=lambda j: (not j["enabled"], str(j["schedule"]))),
        "runs": sorted(esecuzioni.values(), key=lambda e: e["starttime"] or 0, reverse=True)[:MAX_ESECUZIONI],
        "nodes_asked": len(nodi), "errors": errori, "read_at": int(time.time()),
    }
    if nodi and len(errori) < len(nodi):
        _cache.update(quando=time.time(), dati=dati)
    return dati
