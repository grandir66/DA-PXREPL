"""Rotte del pannello nella UI di Proxmox (13/12/2026). Disegno in services/pannello_pve.py.

Due famiglie:
  - /api/pannello-pve/admin/*  : gestione da parte di un admin del prodotto (login normale);
  - /api/pannello-pve/vm/*     : chiamate dal servizio sul nodo Proxmox, con la chiave
                                  di servizio nell'intestazione X-DAPX-Pannello.
"""
from __future__ import annotations

import logging
import re
from typing import List

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Request
from sqlalchemy.orm import Session

from database import User, get_db
from routers.auth import log_audit, require_admin
from services import pannello_pve as pp

logger = logging.getLogger(__name__)
router = APIRouter()

RE_MEMBRO = re.compile(r"^[A-Za-z0-9.:-]{1,253}$")
RE_UTENTE_PVE = re.compile(r"^[A-Za-z0-9._@!-]{1,128}$")


# ------------------------------------------------------------------ admin

@router.get("/admin/stato")
def admin_stato(db: Session = Depends(get_db), user: User = Depends(require_admin)):
    return pp.stato(db)


@router.post("/admin/chiave")
def admin_crea_chiave(request: Request, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    """Crea (o rifà) la chiave e accende il pannello. La chiave si vede solo qui, una volta."""
    chiave = pp.crea_chiave(db, user.id)
    log_audit(db, user.id, "pannello_pve_chiave_creata", "pannello_pve", None,
              "chiave del pannello Proxmox creata (la precedente non vale più)",
              request.client.host if request.client else None)
    return {"chiave": chiave, **pp.stato(db)}


@router.post("/admin/spegni")
def admin_spegni(request: Request, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    pp.spegni(db)
    log_audit(db, user.id, "pannello_pve_spento", "pannello_pve", None, "pannello Proxmox spento, chiave tolta",
              request.client.host if request.client else None)
    return pp.stato(db)


# ------------------------------------------------------------------ dal nodo Proxmox

class Chiamata:
    """Chi chiama: la chiave è stata verificata; l'utente Proxmox lo dichiara il nodo."""

    def __init__(self, utente_pve: str, admin: User, ip: str | None):
        self.utente_pve = utente_pve
        self.admin = admin
        self.ip = ip


def dal_nodo(
    request: Request,
    x_dapx_pannello: str | None = Header(default=None),
    x_pve_utente: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> Chiamata:
    if not pp.chiave_valida(db, x_dapx_pannello):
        # Stessa risposta per «spento», «chiave sbagliata» e «manca»: niente indizi.
        raise HTTPException(status_code=401, detail="Pannello Proxmox non autorizzato")
    utente_pve = x_pve_utente or ""
    if not RE_UTENTE_PVE.match(utente_pve):
        raise HTTPException(status_code=400, detail="Utente Proxmox mancante o non valido")
    uid = pp.stato(db)["utente_id"]
    admin = db.query(User).filter(User.id == uid).first() if uid else None
    if not admin or not admin.is_active or admin.role != "admin":
        # L'admin che ha creato la chiave non c'è più o non è più admin: la chiave non vale.
        raise HTTPException(status_code=401, detail="Pannello Proxmox non autorizzato")
    return Chiamata(utente_pve, admin, request.client.host if request.client else None)


def _membri(membri: List[str]) -> List[str]:
    if not membri or len(membri) > 64 or not all(RE_MEMBRO.match(m) for m in membri):
        raise HTTPException(status_code=400, detail="Elenco dei nodi del cluster non valido")
    return membri


@router.get("/vm/{vmid}")
def job_della_vm(
    vmid: int,
    membri: List[str] = Query(...),
    chi: Chiamata = Depends(dal_nodo),
    db: Session = Depends(get_db),
):
    if not (1 <= vmid <= 999_999_999):
        raise HTTPException(status_code=400, detail="vmid non valido")
    return {"vmid": vmid, "job": pp.job_della_vm(db, vmid, _membri(membri))}


@router.post("/vm/{vmid}/avvia/{tipo}/{job_id}")
async def avvia(
    vmid: int,
    tipo: str,
    job_id: int,
    request: Request,
    background_tasks: BackgroundTasks,
    membri: List[str] = Query(...),
    chi: Chiamata = Depends(dal_nodo),
    db: Session = Depends(get_db),
):
    """Avvia un job che copre questa VM come sorgente. Il permesso VM.Backup sulla VM lo
    ha già verificato il nodo col ticket di Proxmox; qui si controlla che il job sia
    davvero di questa VM, poi si passa dalla rotta di avvio di quel tipo di job."""
    if tipo not in pp.TIPI_AVVIABILI:
        raise HTTPException(status_code=400, detail="Questo tipo di job non si avvia dal pannello")
    ammessi = [j for j in pp.job_della_vm(db, vmid, _membri(membri))
               if j["tipo"] == tipo and j["id"] == job_id and j["avviabile"]]
    if not ammessi:
        raise HTTPException(status_code=404, detail="Job non trovato per questa VM")

    log_audit(db, chi.admin.id, "pannello_pve_avvia", tipo, job_id,
              f"«Avvia ora» dalla UI di Proxmox, utente Proxmox {chi.utente_pve}, VM {vmid}",
              chi.ip, username=f"pve:{chi.utente_pve}")
    logger.info("pannello Proxmox: %s avvia %s %s (VM %s)", chi.utente_pve, tipo, job_id, vmid)

    if tipo == "replica":
        from routers.sync_jobs import run_sync_job  # noqa: PLC0415
        return await run_sync_job(job_id, request, background_tasks, False, chi.admin, db)
    if tipo == "backup_pbs":
        from routers.backup_jobs import run_backup_job  # noqa: PLC0415
        return await run_backup_job(job_id, background_tasks, chi.admin, db)
    if tipo == "snapshot_vm":
        from routers.vm_snapshot_jobs import run_job  # noqa: PLC0415
        return await run_job(job_id, db, chi.admin)
    from routers.replica_pbs import avvia as avvia_replica_pbs  # noqa: PLC0415
    return await avvia_replica_pbs(job_id, chi.admin, db)
