"""Pannello nella UI di Proxmox: i job di una VM e «Avvia ora» (13/12/2026).

Il browser non parla mai con il DA-PXREPL. Sul nodo Proxmox gira un piccolo servizio
(`pve_ui/pannello_server.py`) che verifica il ticket di Proxmox dell'utente e i suoi
permessi sulla VM, poi chiama le rotte `/api/pannello-pve/*` con una **chiave di servizio**.
La chiave:
  - nasce spenta (`pannello_pve_attivo`), la crea e la revoca un admin;
  - si salva solo come impronta SHA-256 (`pannello_pve_chiave_sha256`): non torna mai indietro;
  - apre due sole cose: leggere i job di una VM e avviare uno di quei job;
  - agisce a nome dell'admin che l'ha creata (`pannello_pve_utente_id`), così le
    rotte di avvio esistenti fanno i loro controlli; nel registro resta anche
    l'utente Proxmox dichiarato dal nodo.
Login, 2FA e ruoli del prodotto non cambiano.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Any, Dict, Iterable, List, Optional, Set

from sqlalchemy.orm import Session

CATEGORIA = "pannello_pve"
K_ATTIVO = "pannello_pve_attivo"
K_IMPRONTA = "pannello_pve_chiave_sha256"
K_UTENTE = "pannello_pve_utente_id"
PREFISSO = "dapxpve_"

# Tipi di job che il pannello mostra e sa avviare (gli altri si aprono nel prodotto).
TIPI_AVVIABILI = ("replica", "backup_pbs", "snapshot_vm", "replica_pbs")


# ------------------------------------------------------------------ configurazione

def _riga(db: Session, chiave: str):
    from database import SystemConfig  # noqa: PLC0415
    return db.query(SystemConfig).filter(SystemConfig.key == chiave).first()


def _scrivi(db: Session, chiave: str, valore: str, tipo: str, descrizione: str, segreto: bool = False) -> None:
    from database import SystemConfig  # noqa: PLC0415
    riga = _riga(db, chiave)
    if not riga:
        riga = SystemConfig(key=chiave, value_type=tipo, category=CATEGORIA, description=descrizione,
                            is_secret=segreto)
        db.add(riga)
    riga.value = valore
    db.commit()


def _impronta(chiave: str) -> str:
    return hashlib.sha256(chiave.encode("utf-8")).hexdigest()


def stato(db: Session) -> Dict[str, Any]:
    attivo = _riga(db, K_ATTIVO)
    imp = _riga(db, K_IMPRONTA)
    ut = _riga(db, K_UTENTE)
    return {
        "attivo": bool(attivo and str(attivo.value).lower() == "true"),
        "chiave_impostata": bool(imp and imp.value),
        "utente_id": int(ut.value) if ut and ut.value and str(ut.value).isdigit() else None,
    }


def crea_chiave(db: Session, utente_id: int) -> str:
    """Nuova chiave (la vecchia smette di valere). Si restituisce una volta sola."""
    chiave = PREFISSO + secrets.token_urlsafe(32)
    _scrivi(db, K_IMPRONTA, _impronta(chiave), "secret", "Impronta della chiave del pannello Proxmox", True)
    _scrivi(db, K_UTENTE, str(int(utente_id)), "int", "Admin a nome del quale agisce il pannello Proxmox")
    _scrivi(db, K_ATTIVO, "true", "bool", "Pannello nella UI di Proxmox acceso")
    return chiave


def spegni(db: Session) -> None:
    """Spento e chiave tolta: per riaccendere serve una chiave nuova."""
    _scrivi(db, K_ATTIVO, "false", "bool", "Pannello nella UI di Proxmox acceso")
    _scrivi(db, K_IMPRONTA, "", "secret", "Impronta della chiave del pannello Proxmox", True)


def chiave_valida(db: Session, chiave: Optional[str]) -> bool:
    """Vero solo se acceso, con una chiave impostata e uguale (confronto a tempo costante)."""
    if not chiave or not chiave.startswith(PREFISSO):
        return False
    s = stato(db)
    if not s["attivo"] or not s["chiave_impostata"]:
        return False
    return hmac.compare_digest(_riga(db, K_IMPRONTA).value, _impronta(chiave))


# ------------------------------------------------------------------ job della VM

def _nodi_del_cluster(db: Session, membri: Iterable[str]) -> Set[int]:
    """Gli id dei nodi del prodotto che corrispondono, per nome o indirizzo, ai membri
    del cluster Proxmox da cui arriva la richiesta (il nodo li legge da /etc/pve/.members)."""
    from database import Node  # noqa: PLC0415
    voci = {str(m).strip().lower() for m in membri if str(m).strip()}
    fuori: Set[int] = set()
    for n in db.query(Node).all():
        nomi = {(n.name or "").lower(), (n.hostname or "").lower(), (n.hostname or "").lower().split(".")[0]}
        if nomi & voci:
            fuori.add(n.id)
    return fuori


def _nomi_nodi(db: Session) -> Dict[int, str]:
    from database import Node  # noqa: PLC0415
    return {n.id: n.name for n in db.query(Node).all()}


def _replica_pbs(db: Session) -> List[Dict[str, Any]]:
    from database import ReplicaPBSJob  # noqa: PLC0415
    from services.esiti_recenti import _iso, _prossima  # noqa: PLC0415
    fuori = []
    for j in db.query(ReplicaPBSJob).all():
        fuori.append({
            "tipo": "replica_pbs", "id": j.id, "nome": j.name, "vm_ids": [int(j.vm_id)],
            "vm_nome": j.vm_name, "nodo_id": j.source_node_id, "attivo": bool(j.is_active),
            "pianificazione": getattr(j, "schedule", None), "prossima": _prossima(j),
            "ultima": _iso(getattr(j, "last_run", None)), "ultimo_esito": getattr(j, "last_status", None),
            "dest_nodo_id": j.dest_node_id, "dest_vm_id": j.dest_vm_id,
            "in_corso": getattr(j, "current_status", None) == "running",
        })
    return fuori


def job_della_vm(db: Session, vmid: int, membri: Iterable[str]) -> List[Dict[str, Any]]:
    """I job che coprono la VM `vmid` di questo cluster Proxmox, sorgente o copia.

    Un job senza nodo (NAS, file) non riguarda una VM e non compare. Un job su un
    nodo che non è di questo cluster non compare: lo stesso vmid in un altro cluster
    è un'altra macchina.
    """
    from services.esiti_recenti import elenco_job  # noqa: PLC0415
    nodi = _nodi_del_cluster(db, membri)
    if not nodi:
        return []
    nomi = _nomi_nodi(db)
    fuori: List[Dict[str, Any]] = []
    for j in elenco_job(db) + _replica_pbs(db):
        sorgente = vmid in j.get("vm_ids", []) and (j.get("nodo_id") in nodi or (
            j["tipo"] == "snapshot_vm"))  # i bersagli dello snapshot portano il nodo: filtrati sotto
        copia = j.get("dest_vm_id") == vmid and j.get("dest_nodo_id") in nodi
        if j["tipo"] == "snapshot_vm" and sorgente and not _snapshot_su(db, j["id"], vmid, nodi):
            sorgente = False
        if not (sorgente or copia):
            continue
        fuori.append({
            **{k: j.get(k) for k in ("tipo", "id", "nome", "attivo", "pianificazione", "prossima",
                                     "ultima", "ultimo_esito", "vm_nome")},
            "ruolo": "sorgente" if sorgente else "copia",
            "nodo": nomi.get(j.get("nodo_id")),
            "destinazione": nomi.get(j.get("dest_nodo_id")),
            "avviabile": sorgente and j["tipo"] in TIPI_AVVIABILI,
        })
    fuori.sort(key=lambda x: (x["ruolo"] != "sorgente", x["tipo"], x["nome"] or ""))
    return fuori


def _snapshot_su(db: Session, job_id: int, vmid: int, nodi: Set[int]) -> bool:
    from services.vm_snapshot.models import VmSnapshotJob  # noqa: PLC0415
    j = db.query(VmSnapshotJob).filter(VmSnapshotJob.id == job_id).first()
    for t in (j.targets or []) if j else []:
        if isinstance(t, dict) and t.get("vmid") == vmid and t.get("node_id") in nodi:
            return True
    return False
