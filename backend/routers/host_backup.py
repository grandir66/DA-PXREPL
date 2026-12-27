"""
Router per Host Backup - Backup configurazione host Proxmox PVE e PBS

Ispirato a ProxSave (https://github.com/tis24dev/proxsave)
"""

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session
from pydantic import BaseModel, Field, field_validator
from croniter import croniter
from typing import Optional, List
from datetime import datetime

from database import get_db, Node, JobLog, HostBackupJob
from routers.auth import get_current_user, require_operator, require_admin, User
from routers.deps import assert_node_access, check_node_access
from services.host_backup_service import ElencoNonLetto, host_backup_service
from services.host_backup_esecuzione import esegui_job, job_che_ferma_la_pulizia
from services import argomenti_sicuri

import logging

logger = logging.getLogger(__name__)

router = APIRouter()

CARTELLA_PREDEFINITA = "/var/backups/proxmox-config"


def _get_node_or_404(db: Session, node_id: int) -> Node:
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    return node


def _require_node(db: Session, user: User, node_id: int) -> Node:
    node = _get_node_or_404(db, node_id)
    assert_node_access(user, node)
    return node


def _require_job_node(db: Session, user: User, job: HostBackupJob) -> Node:
    node = _get_node_or_404(db, job.node_id)
    assert_node_access(user, node)
    return node


# ============== SCHEMAS ==============

def _cron_o_niente(v):
    """Vuoto → nessuna pianificazione. Tutto il resto deve essere un cron vero:
    una parola come `daily` passava, lo scheduler la scartava, e il job non
    partiva mai senza dirlo a nessuno."""
    if v is None or not str(v).strip():
        return None
    v = str(v).strip()
    if not croniter.is_valid(v):
        raise ValueError(
            f"pianificazione '{v}' non valida: serve un cron a 5 campi (es. '0 1 * * *')"
        )
    return v


_MODI_AVVISO = "^(daily|always|failure|never)$"


def _cartella_o_niente(v):
    return v if v is None else argomenti_sicuri.percorso_cartella(v)


class HostBackupJobCreate(BaseModel):
    """Schema per creazione job host backup."""
    name: str = Field(min_length=1, max_length=200)
    node_id: int
    dest_path: str = "/var/backups/proxmox-config"
    compress: bool = True
    encrypt: bool = False
    encrypt_password: Optional[str] = None
    keep_last: int = Field(default=7, ge=1, le=100)
    schedule: Optional[str] = None
    is_active: bool = True
    notify_mode: str = Field(default="daily", pattern=_MODI_AVVISO)
    notify_subject: Optional[str] = None

    _valida_schedule = field_validator("schedule")(classmethod(lambda cls, v: _cron_o_niente(v)))
    _valida_cartella = field_validator("dest_path")(classmethod(lambda cls, v: _cartella_o_niente(v)))


class HostBackupJobUpdate(BaseModel):
    """Schema per modifica job host backup."""
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    dest_path: Optional[str] = None
    compress: Optional[bool] = None
    encrypt: Optional[bool] = None
    encrypt_password: Optional[str] = None
    keep_last: Optional[int] = Field(default=None, ge=1, le=100)
    schedule: Optional[str] = None
    is_active: Optional[bool] = None
    notify_mode: Optional[str] = Field(default=None, pattern=_MODI_AVVISO)
    notify_subject: Optional[str] = None

    _valida_schedule = field_validator("schedule")(classmethod(lambda cls, v: _cron_o_niente(v)))
    _valida_cartella = field_validator("dest_path")(classmethod(lambda cls, v: _cartella_o_niente(v)))


class ManualBackupRequest(BaseModel):
    """Schema per backup manuale."""
    compress: bool = True
    encrypt: bool = False
    encrypt_password: Optional[str] = None
    dest_path: str = "/var/backups/proxmox-config"


class RetentionPolicy(BaseModel):
    """Schema per retention policy."""
    keep_last: int = Field(default=7, ge=1, le=100)


class ConfermaConservazione(BaseModel):
    """Quello che l'utente ha letto prima di dire sì."""
    keep_last: int = Field(ge=1, le=100)
    da_togliere: int = Field(ge=0)


# ============== JOB MANAGEMENT ==============

def _job_dict(job: HostBackupJob, node: Optional[Node]) -> dict:
    campi = (
        "id", "name", "node_id", "dest_path", "compress", "encrypt", "keep_last",
        "schedule", "is_active", "notify_mode", "notify_subject", "current_status",
        "last_backup_time", "last_backup_file", "last_backup_size", "last_run",
        "last_status", "last_duration", "last_error", "run_count", "error_count",
        "created_at", "last_solo_sul_nodo",
    )
    riga = {}
    for c in campi:
        v = getattr(job, c)
        riga[c] = v.isoformat() if isinstance(v, datetime) else v
    riga["node_name"] = node.name if node else "N/A"
    riga["node_type"] = node.node_type if node else "N/A"
    riga["conservazione_confermata"] = bool(job.conservazione_confermata)
    return riga


def _collegamento(node: Node) -> dict:
    return dict(hostname=node.hostname, port=node.ssh_port, username=node.ssh_user, key_path=node.ssh_key_path)


@router.get("/jobs")
async def list_host_backup_jobs(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user)
):
    """Elenca tutti i job di host backup."""
    jobs = db.query(HostBackupJob).all()
    if user.role != "admin" and user.allowed_nodes is not None:
        allowed = set(user.allowed_nodes)
        jobs = [j for j in jobs if j.node_id in allowed]
    
    nodes_by_id = {n.id: n for n in db.query(Node).all()}  # P-04: preload
    result = [_job_dict(job, nodes_by_id.get(job.node_id)) for job in jobs]

    return {"jobs": result, "count": len(result)}


@router.post("/jobs")
async def create_host_backup_job(
    job_data: HostBackupJobCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    """Crea un nuovo job di host backup schedulato."""
    # Verifica nodo
    node = db.query(Node).filter(Node.id == job_data.node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    
    if node.node_type not in ['pve', 'pbs']:
        raise HTTPException(status_code=400, detail="Il nodo deve essere PVE o PBS")
    assert_node_access(user, node)
    
    if job_data.encrypt and not job_data.encrypt_password:
        raise HTTPException(status_code=400, detail="Per cifrare serve una password")

    # Crea job
    job = HostBackupJob(
        name=job_data.name,
        node_id=job_data.node_id,
        dest_path=job_data.dest_path,
        compress=job_data.compress,
        encrypt=job_data.encrypt,
        encrypt_password=job_data.encrypt_password if job_data.encrypt else None,
        keep_last=job_data.keep_last,
        conservazione_confermata=True,
        schedule=job_data.schedule if job_data.schedule else None,
        is_active=job_data.is_active,
        notify_mode=job_data.notify_mode,
        notify_subject=job_data.notify_subject,
        created_by=user.id
    )
    
    db.add(job)
    db.commit()
    db.refresh(job)
    
    return {
        "success": True,
        "job_id": job.id,
        "message": f"Job '{job.name}' creato con successo"
    }


@router.get("/jobs/{job_id}")
async def get_host_backup_job(
    job_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user)
):
    """Ottiene dettagli di un job."""
    job = db.query(HostBackupJob).filter(HostBackupJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job non trovato")
    _require_job_node(db, user, job)
    
    node = db.query(Node).filter(Node.id == job.node_id).first()
    
    return _job_dict(job, node)


@router.put("/jobs/{job_id}")
async def update_host_backup_job(
    job_id: int,
    job_data: HostBackupJobUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    """Aggiorna un job esistente."""
    job = db.query(HostBackupJob).filter(HostBackupJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job non trovato")
    _require_job_node(db, user, job)
    
    # Aggiorna solo i campi forniti. Pianificazione e oggetto si possono svuotare
    # (tornare «a mano»); negli altri un vuoto vuol dire «lascia com'è», e la
    # password vuota non cancella quella salvata.
    update_data = {
        k: v for k, v in job_data.model_dump(exclude_unset=True).items()
        if v is not None or k in ("schedule", "notify_subject")
    }
    if not update_data.get("encrypt_password"):
        update_data.pop("encrypt_password", None)
    if update_data.get("encrypt", job.encrypt) and not (update_data.get("encrypt_password") or job.encrypt_password):
        raise HTTPException(status_code=400, detail="Per cifrare serve una password")

    # Meno copie o un'altra cartella: quello che si toglierebbe cambia, si richiede il sì.
    if (
        (update_data.get("keep_last") or 0) < (job.keep_last or 0) and "keep_last" in update_data
        or (update_data.get("dest_path") or job.dest_path or "").rstrip("/") != (job.dest_path or "").rstrip("/")
    ):
        job.conservazione_confermata = False
    for key, value in update_data.items():
        setattr(job, key, value)
    
    job.updated_at = datetime.utcnow()
    db.commit()
    
    return {
        "success": True,
        "message": "Job aggiornato",
        "conservazione_confermata": bool(job.conservazione_confermata),
    }


async def _piano(job: HostBackupJob, node: Node) -> dict:
    try:
        return await host_backup_service.piano_conservazione(
            **_collegamento(node), backup_path=job.dest_path,
            keep_last=job.keep_last, node_name=node.name)
    except ElencoNonLetto as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.get("/jobs/{job_id}/conservazione")
async def anteprima_conservazione(
    job_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Quanti archivi toglierebbe la conservazione del job. Non tocca niente."""
    job = db.query(HostBackupJob).filter(HostBackupJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job non trovato")
    node = _require_job_node(db, user, job)
    piano = await _piano(job, node)
    fermo = job_che_ferma_la_pulizia(db, job)
    return {
        "job_id": job.id,
        "node_name": node.name,
        "dest_path": job.dest_path,
        "keep_last": job.keep_last,
        "confermata": bool(job.conservazione_confermata),
        "altro_job_in_attesa": fermo.name if fermo is not None and fermo.id != job.id else None,
        "tenuti": len(piano["tenuti"]),
        "da_togliere": [b["filename"] for b in piano["da_togliere"]],
    }


@router.post("/jobs/{job_id}/conservazione/conferma")
async def conferma_conservazione(
    job_id: int,
    letto: ConfermaConservazione,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    """Dà il via alla conservazione. Qui non si cancella niente: gli archivi
    vecchi si tolgono alla prossima corsa riuscita, dopo che ce n'è uno nuovo."""
    job = db.query(HostBackupJob).filter(HostBackupJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job non trovato")
    node = _require_job_node(db, user, job)
    piano = await _piano(job, node)
    if letto.keep_last != job.keep_last or len(piano["da_togliere"]) > letto.da_togliere:
        raise HTTPException(status_code=409, detail="Gli archivi da togliere sono cambiati: rileggi il numero e conferma di nuovo")
    job.conservazione_confermata = True
    db.commit()
    logger.info("Conservazione confermata da %s: job %s, %s archivi da togliere",
                user.username, job.name, len(piano["da_togliere"]))
    return {"success": True, "da_togliere": len(piano["da_togliere"])}


@router.delete("/jobs/{job_id}")
async def delete_host_backup_job(
    job_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    """Elimina un job."""
    job = db.query(HostBackupJob).filter(HostBackupJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job non trovato")
    _require_job_node(db, user, job)
    
    db.delete(job)
    db.commit()
    
    return {"success": True, "message": "Job eliminato"}


@router.post("/jobs/{job_id}/run")
async def run_host_backup_job(
    job_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    """Esegue un job di host backup manualmente."""
    job = db.query(HostBackupJob).filter(HostBackupJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job non trovato")
    
    node = _require_job_node(db, user, job)
    
    result = await esegui_job(db, job, node, triggered_by=user.id)
    if not result["success"]:
        raise HTTPException(status_code=500, detail=result.get("error") or "Backup non riuscito")
    return {"job_id": job.id, "node_name": node.name, **result}


# ============== NODE OPERATIONS (manual/one-time) ==============

@router.get("/nodes/{node_id}/host-type")
async def detect_host_type(
    node_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user)
):
    """Rileva il tipo di host (pve/pbs)."""
    node = _require_node(db, user, node_id)
    
    host_type = await host_backup_service.detect_host_type(
        hostname=node.hostname,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )
    
    return {
        "node_id": node_id,
        "node_name": node.name,
        "host_type": host_type,
        "detected": host_type != 'unknown'
    }


@router.get("/nodes/{node_id}/backup-paths")
async def list_backup_paths(
    node_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user)
):
    """Elenca i percorsi di configurazione con dimensioni."""
    node = _require_node(db, user, node_id)
    
    host_type = await host_backup_service.detect_host_type(
        hostname=node.hostname,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )
    
    paths = await host_backup_service.list_backup_paths(
        hostname=node.hostname,
        host_type=host_type,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )
    
    total_size = sum(p['size'] for p in paths if p['exists'])
    existing_count = sum(1 for p in paths if p['exists'])
    
    return {
        "node_id": node_id,
        "node_name": node.name,
        "host_type": host_type,
        "paths": paths,
        "total_size": total_size,
        "total_size_human": host_backup_service._format_size(total_size),
        "existing_paths": existing_count,
        "total_paths": len(paths)
    }


@router.post("/nodes/{node_id}/backup")
async def create_manual_backup(
    node_id: int,
    config: ManualBackupRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    """Crea un backup manuale (one-time)."""
    node = _require_node(db, user, node_id)
    
    host_type = await host_backup_service.detect_host_type(
        hostname=node.hostname,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )
    
    if host_type == 'unknown':
        raise HTTPException(status_code=400, detail="Tipo host non riconosciuto")
    
    log = JobLog(
        job_type="host_backup",
        node_name=node.name,
        dataset=f"config-{host_type}",
        status="running",
        message=f"Backup manuale configurazione {host_type.upper()} su {node.name}",
        triggered_by=user.id
    )
    db.add(log)
    db.commit()
    
    start_time = datetime.utcnow()
    
    try:
        result = await host_backup_service.create_host_backup(
            hostname=node.hostname,
            host_type=host_type,
            port=node.ssh_port,
            username=node.ssh_user,
            key_path=node.ssh_key_path,
            dest_path=config.dest_path,
            compress=config.compress,
            encrypt=config.encrypt,
            encrypt_password=config.encrypt_password,
            node_name=node.name
        )
        
        end_time = datetime.utcnow()
        duration = int((end_time - start_time).total_seconds())
        
        if result['success']:
            log.status = "success"
            log.message = (
                f"Backup {host_type.upper()} completato: {result['backup_name']} ({result['size_human']})"
                + host_backup_service.frase_posizione(result.get("solo_sul_nodo"), node.name)
            )
            log.completed_at = end_time
            log.duration = duration
            db.commit()
            
            return {"success": True, "node_name": node.name, "host_type": host_type, **result}
        else:
            log.status = "failed"
            log.error = result.get('error')
            log.completed_at = end_time
            log.duration = duration
            db.commit()
            raise HTTPException(status_code=500, detail=result.get('error'))
            
    except HTTPException as e:
        if log.status == "running":
            log.status = "failed"
            log.error = str(e.detail)
            log.completed_at = datetime.utcnow()
            db.commit()
        raise
    except Exception as e:
        log.status = "failed"
        log.error = str(e)
        log.completed_at = datetime.utcnow()
        db.commit()
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/nodes/{node_id}/backups")
async def list_node_backups(
    node_id: int,
    backup_path: Optional[str] = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user)
):
    """Elenca i backup esistenti su un nodo: nella cartella indicata, o in
    quella predefinita e in quelle dei job del nodo."""
    node = _require_node(db, user, node_id)

    if backup_path:
        cartelle = [_cartella_backup(db, node, backup_path)]
    else:
        cartelle = list(dict.fromkeys([CARTELLA_PREDEFINITA] + [
            j.dest_path.rstrip("/")
            for j in db.query(HostBackupJob).filter(HostBackupJob.node_id == node.id).all() if j.dest_path
        ]))

    backups, errori = [], []
    for cartella in cartelle:
        try:
            backups += await host_backup_service.list_host_backups(
                **_collegamento(node), backup_path=cartella, node_name=node.name)
        except ElencoNonLetto as e:
            errori.append(str(e))
        except HTTPException as e:
            errori.append(f"{cartella}: {e.detail}")
    if errori and len(errori) == len(cartelle):
        raise HTTPException(status_code=502, detail='; '.join(errori))
    backups.sort(key=lambda b: (b["quando"], b["filename"]), reverse=True)

    return {
        "node_id": node_id,
        "node_name": node.name,
        "cartelle": cartelle,
        "backups": backups,
        "errori": errori,
        "count": len(backups)
    }


def _cartella_backup(db: Session, node: Node, backup_path: str) -> str:
    """La cartella da cui si scarica o si cancella deve essere una cartella di
    backup: sotto /var/backups, o la destinazione di un job di quel nodo
    (11/12/2026: prima un «operator» sceglieva una cartella qualunque e
    scaricava dal nodo qualsiasi file leggibile da root)."""
    backup_path = argomenti_sicuri.percorso_cartella(backup_path)
    if backup_path.startswith("/var/backups/"):
        return backup_path
    ammesse = {
        (j.dest_path or "").rstrip("/")
        for j in db.query(HostBackupJob).filter(HostBackupJob.node_id == node.id).all()
    }
    if backup_path not in ammesse:
        raise HTTPException(status_code=400, detail="Percorso non valido")
    return backup_path


def _safe_join(base: str, name: str) -> str:
    """Concatena base+name e VERIFICA che il risultato resti dentro
    `base` (no path traversal). Solleva HTTPException 400 altrimenti.
    """
    import posixpath
    if "/" in name or "\\" in name or name in ("", ".", ".."):
        raise HTTPException(status_code=400, detail="Nome file non valido")
    argomenti_sicuri.nome_file_backup(name)
    full = posixpath.normpath(posixpath.join(base, name))
    if not full.startswith(posixpath.normpath(base) + "/"):
        raise HTTPException(status_code=400, detail="Path non valido (traversal rilevato)")
    return full


@router.get("/nodes/{node_id}/backups/{backup_file}/download")
async def download_node_backup(
    node_id: int,
    backup_file: str,
    backup_path: str = "/var/backups/proxmox-config",
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    """Scarica un backup da un nodo. Solo admin (11/12/2026): l'archivio
    contiene `/root/.ssh` e `/etc/pve/priv` del nodo."""
    node = _require_node(db, user, node_id)

    full_path = _safe_join(_cartella_backup(db, node, backup_path), backup_file)
    
    content = await host_backup_service.get_backup_file(
        hostname=node.hostname,
        backup_path=full_path,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )
    
    if content is None:
        raise HTTPException(status_code=500, detail="Errore recupero file (file non trovato o errore connessione)")
    
    return Response(
        content=content,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename={backup_file}"
        }
    )


@router.delete("/nodes/{node_id}/backups")
async def delete_node_backup(
    node_id: int,
    backup_file: str,
    backup_path: str = "/var/backups/proxmox-config",
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    """Elimina un backup da un nodo."""
    node = _require_node(db, user, node_id)

    cartella = _cartella_backup(db, node, backup_path)
    full_path = _safe_join(cartella, backup_file)
    
    result = await host_backup_service.delete_host_backup(
        hostname=node.hostname,
        backup_path=full_path,
        cartella=cartella,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )
    
    if not result['success']:
        raise HTTPException(status_code=500, detail=result.get('error'))

    return {"success": True, "deleted": backup_file, "node_name": node.name}


@router.post("/nodes/{node_id}/backups/retention")
async def apply_node_retention(
    node_id: int,
    policy: RetentionPolicy,
    backup_path: str = "/var/backups/proxmox-config",
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    """Applica retention policy ai backup di un nodo."""
    node = _require_node(db, user, node_id)
    backup_path = _cartella_backup(db, node, backup_path)

    result = await host_backup_service.apply_retention(
        hostname=node.hostname,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path,
        backup_path=backup_path,
        keep_last=policy.keep_last,
        node_name=node.name
    )
    
    return {"node_name": node.name, **result}
