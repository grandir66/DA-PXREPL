"""
Router per gestione VM Proxmox
Con autenticazione
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from typing import List, Optional
from pydantic import BaseModel, Field
import json # Missing import
import asyncio
import logging
import re
import shlex
from datetime import datetime

from database import get_db, JobLog, Node, VMRegistry, User, NodeType
from services.proxmox_service import proxmox_service
from services.ssh_service import ssh_service
from services import argomenti_sicuri, copie_replica, snapshot_vm_zfs, stato_ospite
from services.pbs_service import pbs_service
from services.sanoid_config_service import (
    SanoidNonLeggibile,
    regola_superiore,
    sanoid_config_service,
    valori_effettivi,
)
from services.replica_identity import (
    estrai_identita_da_descrizione,
    identita_replica_da_config_viva,
    uuid_da_smbios1,
    valore_config,
)
from routers.auth import get_current_user, require_operator, log_audit

router = APIRouter()
logger = logging.getLogger(__name__)


# ============== Schemas ==============

class VMResponse(BaseModel):
    vmid: int
    name: str
    type: str  # qemu o lxc
    status: str


class VMDatasetResponse(BaseModel):
    vmid: int
    datasets: List[str]


class ActivateDRRequest(BaseModel):
    confirm: str = ""
    force: bool = False
    ripristina_vmgenid: bool = False
    vm_type: str = "qemu"


class VMRegisterRequest(BaseModel):
    vmid: int
    vm_type: str = "qemu"
    config_content: Optional[str] = None

class SanoidConfig(BaseModel):
    enable: bool
    template: str
    autosnap: bool
    autoprune: bool
    hourly: int = Field(ge=0)
    daily: int = Field(ge=0)
    weekly: int = Field(ge=0)
    monthly: int = Field(ge=0)
    yearly: int = Field(ge=0)

class ZFSRestoreRequest(BaseModel):
    snapshot_name: str
    action: str # "rollback" or "clone"
    new_vmid: Optional[int] = None # For clone action
    new_name: Optional[str] = None  # nome del clone; vuoto = quello dell'originale

class RestoreRequest(BaseModel):
    backup_id: str
    pbs_storage: str # Nome storage PBS sul nodo
    dest_storage: Optional[str] = None
    start_vm: bool = False
    target_node_id: Optional[int] = None # New for cross-node restore
    new_name: Optional[str] = None  # vuoto = resta il nome che è nel backup
    sovrascrivi: bool = False  # il sì a perdere la macchina che ha già questo id


# ============== Helper Functions ==============

def check_node_access(user: User, node: Node) -> bool:
    """Verifica se l'utente ha accesso al nodo"""
    if user.role == "admin":
        return True
    if user.allowed_nodes is None:
        return True
    return node.id in user.allowed_nodes


# ============== Endpoints ==============

@router.get("/node/{node_id}", response_model=List[VMResponse])
async def get_node_vms(
    node_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Ottiene tutte le VM e container di un nodo"""
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    
    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato a questo nodo")
    
    guests = await proxmox_service.get_all_guests(
        hostname=node.hostname,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )
    
    return [VMResponse(**g) for g in guests]


@router.get("/node/{node_id}/vm/{vmid}")
async def get_vm_details(
    node_id: int,
    vmid: int,
    vm_type: str = "qemu",
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Ottiene i dettagli di una VM specifica"""
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    
    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato a questo nodo")
    
    success, config = await proxmox_service.get_vm_config(
        hostname=node.hostname,
        vmid=vmid,
        vm_type=vm_type,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )
    
    if not success:
        raise HTTPException(status_code=404, detail="VM non trovata")

    # Fetch snapshots
    snapshots = await proxmox_service.get_snapshots(
        hostname=node.hostname,
        vmid=vmid,
        vm_type=vm_type,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )
    
    return {
        "vmid": vmid,
        "type": vm_type,
        "config": config,
        "snapshots": {"list": snapshots}
    }


@router.get("/node/{node_id}/vm/{vmid}/datasets", response_model=VMDatasetResponse)
async def get_vm_datasets(
    node_id: int,
    vmid: int,
    vm_type: str = "qemu",
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Trova i dataset ZFS associati a una VM"""
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    
    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato a questo nodo")
    
    datasets = await proxmox_service.find_vm_dataset(
        hostname=node.hostname,
        vmid=vmid,
        vm_type=vm_type,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )
    
    return VMDatasetResponse(vmid=vmid, datasets=datasets)


@router.get("/node/{node_id}/vm/{vmid}/disks")
async def get_vm_disks(
    node_id: int,
    vmid: int,
    vm_type: str = "qemu",
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Ottiene tutti i dischi di una VM con dimensioni e dataset ZFS.
    Usato per la creazione di job di replica VM-centrici.
    """
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    
    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato a questo nodo")
    
    disks = await proxmox_service.get_vm_disks_with_size(
        hostname=node.hostname,
        vmid=vmid,
        vm_type=vm_type,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )
    
    # Calcola dimensione totale
    total_size = sum(d.get("size_bytes", 0) for d in disks)
    
    return {
        "vmid": vmid,
        "vm_type": vm_type,
        "disks": disks,
        "total_disks": len(disks),
        "total_size_bytes": total_size,
        "total_size": proxmox_service._format_size(total_size)
    }


@router.post("/node/{node_id}/register")
async def register_vm(
    node_id: int,
    vm_data: VMRegisterRequest,
    request: Request,
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Registra una VM su un nodo (dopo replica)"""
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    
    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato a questo nodo")
    
    success, message, warnings = await proxmox_service.register_vm(
        hostname=node.hostname,
        vmid=vm_data.vmid,
        vm_type=vm_data.vm_type,
        config_content=vm_data.config_content,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )
    
    if success:
        log_audit(
            db, user.id, "vm_registered", "vm",
            resource_id=vm_data.vmid,
            details=f"Registered VM {vm_data.vmid} on {node.name}",
            ip_address=request.client.host if request.client else None
        )
    
    return {"success": success, "message": message, "warnings": warnings}


@router.delete("/node/{node_id}/unregister/{vmid}")
async def unregister_vm(
    node_id: int,
    vmid: int,
    vm_type: str = "qemu",
    request: Request = None,
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Rimuove la registrazione di una VM (senza eliminare i dati)"""
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    
    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato a questo nodo")
    
    success, message = await proxmox_service.unregister_vm(
        hostname=node.hostname,
        vmid=vmid,
        vm_type=vm_type,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )
    
    if success:
        log_audit(
            db, user.id, "vm_unregistered", "vm",
            resource_id=vmid,
            details=f"Unregistered VM {vmid} on {node.name}",
            ip_address=request.client.host if request.client else None
        )
    
    return {"success": success, "message": message}


@router.get("/node/{node_id}/next-vmid")
async def get_next_vmid(
    node_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Ottiene il prossimo VMID disponibile"""
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    
    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato a questo nodo")
    
    vmid = await proxmox_service.get_next_vmid(
        hostname=node.hostname,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )
    
    return {"next_vmid": vmid}


# ============== VM Registry ==============

@router.get("/registry")
async def list_vm_registry(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Lista le VM registrate nel sistema"""
    vms = db.query(VMRegistry).all()
    return vms


@router.get("/registry/{vm_id}")
async def get_vm_registry(
    vm_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Ottiene info di una VM dal registro"""
    vm = db.query(VMRegistry).filter(VMRegistry.vm_id == vm_id).first()
    if not vm:
        raise HTTPException(status_code=404, detail="VM non trovata nel registro")
    return vm


# ============== Advanced VM Management ==============

class VMActionRequest(BaseModel):
    action: str # start, stop, shutdown, reboot

class SnapshotCreateRequest(BaseModel):
    snapname: str
    description: Optional[str] = ""
    vmstate: bool = False

@router.post("/node/{node_id}/vm/{vmid}/status/{action}")
async def manage_vm_lifecycle(
    node_id: int,
    vmid: int,
    action: str,
    vm_type: str = "qemu",
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Gestisce stato VM (start, stop, etc)"""
    if action not in ["start", "stop", "shutdown", "reboot", "suspend", "resume"]:
        raise HTTPException(status_code=400, detail="Azione non valida")

    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    
    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato")

    success, msg = await proxmox_service.vm_lifecycle_action(
        hostname=node.hostname,
        vmid=vmid,
        action=action,
        vm_type=vm_type,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )
    
    if not success:
        raise HTTPException(status_code=500, detail=msg)
    
    log_audit(db, user.id, f"vm_{action}", "vm", resource_id=vmid, details=f"{action} VM {vmid} on {node.name}")
    return {"message": msg}


class BulkUnlockRequest(BaseModel):
    guest_ids: List[int]


@router.post("/node/{node_id}/vm/{vmid}/unlock")
async def unlock_vm(
    node_id: int,
    vmid: int,
    vm_type: str = "qemu",
    request: Request = None,
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """
    Sblocca una VM/CT bloccata.
    Utile per sbloccare VM dopo operazioni fallite (backup, migration, snapshot).
    Port of ProxmoxScripts/VirtualMachines/Operations/BulkUnlock.sh
    """
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    
    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato")

    success, msg = await proxmox_service.unlock_guest(
        hostname=node.hostname,
        vmid=vmid,
        vm_type=vm_type,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )
    
    if success:
        log_audit(
            db, user.id, "vm_unlock", "vm",
            resource_id=vmid,
            details=f"Unlocked VM {vmid} on {node.name}",
            ip_address=request.client.host if request and request.client else None
        )
    
    return {"success": success, "message": msg}


@router.post("/node/{node_id}/bulk-unlock")
async def bulk_unlock_vms(
    node_id: int,
    data: BulkUnlockRequest,
    request: Request = None,
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """
    Sblocca multiple VM/CT in bulk su un nodo.
    Port of ProxmoxScripts/VirtualMachines/Operations/BulkUnlock.sh
    """
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    
    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato")

    results = await proxmox_service.bulk_unlock_guests(
        hostname=node.hostname,
        guest_ids=data.guest_ids,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )
    
    log_audit(
        db, user.id, "vm_bulk_unlock", "vm",
        details=f"Bulk unlock {len(data.guest_ids)} guests on {node.name}: {len(results['success'])} OK, {len(results['failed'])} failed",
        ip_address=request.client.host if request and request.client else None
    )
    
    return results

@router.get("/node/{node_id}/vm/{vmid}/full-details")
async def get_vm_full_details_endpoint(
    node_id: int,
    vmid: int,
    vm_type: str = "qemu",
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Ottiene dettagli completi VM (inclusi snapshot, IP, config)"""
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    
    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato")

    details = await proxmox_service.get_vm_full_details(
        hostname=node.hostname,
        node_name=node.name, # Passiamo il nome nodo (non hostname) per pvesh
        vmid=vmid,
        vm_type=vm_type,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )
    # Identita' della replica (3.22.0): letta dalla description che
    # register_vm scrive; la UI mostra «Attiva DR» solo se c'e'.
    try:
        details["replica_identity"] = identita_replica_da_config_viva(details.get("config") or {})
    except Exception:
        details["replica_identity"] = {"is_replica": False}
    # Replica registrata prima della 3.22.0: nessuna description, quindi la
    # scheda non comparirebbe. La riconosce il job che la alimenta (3.25.0).
    if not details["replica_identity"].get("is_replica"):
        try:
            job = _job_della_replica(db, node.id, vmid)
            if job:
                details["replica_identity"] = {
                    "is_replica": False, "da_riallineare": True, "source_vmid": job.vm_id,
                }
        except Exception:
            pass
    return details


def _job_della_replica(db: Session, node_id: int, vmid: int):
    """Il job di replica che ha questa VM come destinazione, o None."""
    from sqlalchemy import or_, and_
    from database import SyncJob
    return (
        db.query(SyncJob)
        .filter(
            SyncJob.dest_node_id == node_id,
            SyncJob.register_vm == True,  # noqa: E712
            or_(SyncJob.dest_vm_id == vmid, and_(SyncJob.dest_vm_id.is_(None), SyncJob.vm_id == vmid)),
        )
        .first()
    )


@router.post("/node/{node_id}/vm/{vmid}/riallinea-identita")
async def riallinea_identita(
    node_id: int,
    vmid: int,
    request: Request,
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Porta una replica gia' registrata all'identita' che avrebbe se nascesse oggi.

    Le repliche registrate prima della 3.22.0 hanno ancora l'uuid SMBIOS della
    sorgente (a Domarc 9 su 9, misurato il 24/11/2026) e possono avere
    `onboot: 1`. Qui: uuid e vmgenid derivati, onboot 0, originali nella
    description. Solo su una replica SPENTA e con il DR non attivato; la
    sorgente si legge dal suo nodo, e se non si legge non si scrive niente.
    """
    import shlex
    from datetime import datetime
    from database import SyncJob, JobLog
    from services.replica_identity import identita_replica, descrizione_replica

    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato a questo nodo")
    job = _job_della_replica(db, node.id, vmid)
    if not job:
        raise HTTPException(status_code=404, detail=f"VM {vmid} non e' la destinazione di un job di replica con «Registra VM»")
    if (job.vm_type or "qemu") != "qemu":
        raise HTTPException(status_code=400, detail="Solo le VM qemu hanno un uuid SMBIOS")
    source_node = db.query(Node).filter(Node.id == job.source_node_id).first()
    if not source_node:
        raise HTTPException(status_code=409, detail="Il job non ha un nodo sorgente")

    conn = dict(port=node.ssh_port, username=node.ssh_user, key_path=node.ssh_key_path)
    stato = await ssh_service.execute(hostname=node.hostname, command=f"qm status {int(vmid)} 2>&1", timeout=15, **conn)
    if not stato.success:
        raise HTTPException(status_code=502, detail=f"Stato della VM {vmid} non leggibile su {node.name}")
    if "stopped" not in (stato.stdout or ""):
        raise HTTPException(status_code=409, detail=f"La VM {vmid} non e' spenta: l'identita' si cambia solo a replica ferma")

    ok, config_txt = await proxmox_service.get_vm_config(hostname=node.hostname, vmid=vmid, vm_type="qemu", **conn)
    if not ok or not (config_txt or "").strip():
        raise HTTPException(status_code=502, detail=f"Config della VM {vmid} non leggibile su {node.name}")
    descr = valore_config(config_txt, "description") or ""
    if "DR ATTIVATO" in descr:
        raise HTTPException(status_code=409, detail=f"Sulla VM {vmid} il DR e' stato attivato: sta al posto della sorgente, non si tocca")

    ok, config_src = await proxmox_service.get_vm_config(
        hostname=source_node.hostname, vmid=int(job.vm_id), vm_type="qemu",
        port=source_node.ssh_port, username=source_node.ssh_user, key_path=source_node.ssh_key_path,
    )
    if not ok or not (config_src or "").strip():
        raise HTTPException(
            status_code=502,
            detail=f"Config della sorgente VM {job.vm_id} non leggibile su {source_node.name}: niente da cui derivare, non scrivo niente",
        )
    ident = identita_replica(config_src, source_hostname=source_node.hostname, source_vmid=job.vm_id, vmid_replica=vmid)

    smbios_attuale = valore_config(config_txt, "smbios1") or ""
    uuid_attuale = uuid_da_smbios1(smbios_attuale)
    onboot_attuale = (valore_config(config_txt, "onboot") or "0").strip()
    if uuid_attuale == ident["replica_smbios_uuid"] and onboot_attuale == "0" and "dapx-replica" in descr:
        return {"success": True, "cambiato": False, "vmid": vmid, "messaggio": "Identita' gia' allineata"}

    if uuid_attuale:
        smbios_nuovo = smbios_attuale.replace(f"uuid={uuid_attuale}", f"uuid={ident['replica_smbios_uuid']}", 1)
    else:
        smbios_nuovo = f"uuid={ident['replica_smbios_uuid']}"
    descr_nuova = descrizione_replica(
        source_vmid=job.vm_id, source_hostname=source_node.hostname,
        source_smbios_uuid=ident["source_smbios_uuid"], source_vmgenid=ident["source_vmgenid"],
    )
    if descr and "dapx-replica" not in descr:
        descr_nuova = f"{descr_nuova} | {descr}"
    cmd = (
        f"qm set {int(vmid)} --smbios1 {shlex.quote(smbios_nuovo)} "
        f"--vmgenid {shlex.quote(ident['replica_vmgenid'])} --onboot 0 "
        f"--description {shlex.quote(descr_nuova)}"
    )
    esito = await ssh_service.execute(hostname=node.hostname, command=cmd, timeout=30, **conn)
    if not esito.success:
        raise HTTPException(status_code=502, detail=f"qm set fallito: {(esito.stderr or esito.stdout or '').strip()[:300]}")

    gruppo = db.query(SyncJob).filter(SyncJob.vm_group_id == job.vm_group_id).all() if job.vm_group_id else [job]
    for j in gruppo:
        j.source_smbios_uuid = ident["source_smbios_uuid"]
        j.source_vmgenid = ident["source_vmgenid"]
        j.replica_smbios_uuid = ident["replica_smbios_uuid"]
    messaggio = (
        f"Riallinea identita' su VM {vmid} ({node.name}), replica di VM {job.vm_id}: "
        f"uuid {uuid_attuale} -> {ident['replica_smbios_uuid']}, onboot {onboot_attuale} -> 0"
    )
    adesso = datetime.utcnow()
    db.add(JobLog(
        job_type="riallinea_identita", job_id=job.id, node_name=node.name,
        status="success", message=messaggio, output=(esito.stdout or "")[:2000],
        started_at=adesso, completed_at=adesso, triggered_by=user.id, trigger_source="manual",
    ))
    log_audit(
        db, user.id, "vm_identita_riallineata", "vm", resource_id=vmid, details=messaggio,
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    logger.info(messaggio)
    return {
        "success": True, "cambiato": True, "vmid": vmid,
        "uuid_prima": uuid_attuale, "uuid_dopo": ident["replica_smbios_uuid"],
        "onboot_prima": onboot_attuale, "messaggio": messaggio,
    }


@router.post("/node/{node_id}/vm/{vmid}/activate-dr")
async def activate_dr(
    node_id: int,
    vmid: int,
    body: ActivateDRRequest,
    request: Request,
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Ripristina sulla replica l'uuid SMBIOS della sorgente, per avviarla al posto suo.

    Non avvia la VM: lo start resta un'azione separata. Si rifiuta se la
    sorgente risulta ancora accesa (salvo `force`). L'originale si legge
    dalla `description` della replica — vale anche per le repliche corrette
    a mano prima della 3.22.0, che nel DB non hanno niente — e in seconda
    battuta dal job di replica.
    """
    import shlex
    from datetime import datetime
    from sqlalchemy import or_, and_
    from database import SyncJob, JobLog

    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato a questo nodo")
    if body.confirm != "ATTIVA":
        raise HTTPException(status_code=400, detail="Conferma mancante: scrivere ATTIVA")
    if body.vm_type != "qemu":
        raise HTTPException(status_code=400, detail="Solo le VM qemu hanno un uuid SMBIOS da ripristinare")

    ok, config_txt = await proxmox_service.get_vm_config(
        hostname=node.hostname, vmid=vmid, vm_type="qemu",
        port=node.ssh_port, username=node.ssh_user, key_path=node.ssh_key_path,
    )
    if not ok or not (config_txt or "").strip():
        raise HTTPException(status_code=502, detail=f"Config della VM {vmid} non leggibile su {node.name}")

    job = (
        db.query(SyncJob)
        .filter(
            SyncJob.dest_node_id == node.id,
            or_(SyncJob.dest_vm_id == vmid, and_(SyncJob.dest_vm_id.is_(None), SyncJob.vm_id == vmid)),
        )
        .first()
    )
    ident = estrai_identita_da_descrizione(valore_config(config_txt, "description"))
    source_uuid = ident.get("source_smbios_uuid") or (job.source_smbios_uuid if job else None)
    source_vmgenid = ident.get("source_vmgenid") or (job.source_vmgenid if job else None)
    if not source_uuid:
        raise HTTPException(
            status_code=404,
            detail=f"VM {vmid} non e' una replica registrata da DA-PXREPL: nessun uuid originale da ripristinare",
        )

    smbios_attuale = valore_config(config_txt, "smbios1") or ""
    uuid_attuale = uuid_da_smbios1(smbios_attuale)
    if uuid_attuale == source_uuid:
        raise HTTPException(status_code=409, detail=f"VM {vmid} porta gia' l'uuid della sorgente: DR gia' attivato")

    # La sorgente e' ancora viva? Si chiede al SUO nodo; se il nodo non
    # risponde e' lo scenario del DR, e si procede.
    stato_sorgente = "sconosciuto"
    if job:
        source_node = db.query(Node).filter(Node.id == job.source_node_id).first()
        if source_node:
            esito = await ssh_service.execute(
                hostname=source_node.hostname,
                command=f"qm status {int(job.vm_id)} 2>&1",
                port=source_node.ssh_port, username=source_node.ssh_user,
                key_path=source_node.ssh_key_path, timeout=15,
            )
            if esito.success and "running" in (esito.stdout or ""):
                stato_sorgente = "running"
            elif esito.success:
                stato_sorgente = (esito.stdout or "").strip().replace("status: ", "") or "sconosciuto"
            else:
                stato_sorgente = "irraggiungibile"
    if stato_sorgente == "running" and not body.force:
        raise HTTPException(
            status_code=409,
            detail=f"La VM sorgente {job.vm_id} risulta ancora accesa su {source_node.name}: "
                   f"attivare il DR ora produrrebbe due VM con lo stesso uuid. Usare force solo se e' voluto.",
        )
    if not job and not body.force:
        raise HTTPException(
            status_code=409,
            detail="Nessun job di replica collegato: impossibile verificare se la sorgente e' accesa. "
                   "Usare force per procedere comunque.",
        )

    if uuid_attuale:
        smbios_nuovo = smbios_attuale.replace(f"uuid={uuid_attuale}", f"uuid={source_uuid}", 1)
    else:
        smbios_nuovo = f"uuid={source_uuid}"
    cmd = f"qm set {int(vmid)} --smbios1 {shlex.quote(smbios_nuovo)}"
    vmgenid_ripristinato = False
    if body.ripristina_vmgenid and source_vmgenid:
        cmd += f" --vmgenid {shlex.quote(source_vmgenid)}"
        vmgenid_ripristinato = True
    quando = datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")
    # In chiaro e su una riga: riscritta codificata, `qm set` la ricodifica.
    from services.replica_identity import descrizione_in_chiaro
    descr = descrizione_in_chiaro(valore_config(config_txt, "description")).replace("\n", " | ")
    descr_nuova = f"{descr} | DR ATTIVATO {quando} da {user.username}" if descr else f"DR ATTIVATO {quando} da {user.username}"
    cmd += f" --description {shlex.quote(descr_nuova)}"

    esito = await ssh_service.execute(
        hostname=node.hostname, command=cmd,
        port=node.ssh_port, username=node.ssh_user, key_path=node.ssh_key_path, timeout=30,
    )
    if not esito.success:
        raise HTTPException(status_code=502, detail=f"qm set fallito: {(esito.stderr or esito.stdout or '').strip()[:300]}")

    # La replica sta per lavorare al posto dell'originale: una corsa le
    # riporterebbe il disco indietro. Si riaccendono col «Ritorno all'originale» o a mano.
    from services.scheduler import scheduler_service
    gruppo = []
    if job:
        gruppo = db.query(SyncJob).filter(SyncJob.vm_group_id == job.vm_group_id).all() if job.vm_group_id else [job]
    spenti = [j.id for j in gruppo if j.is_active]
    for j in gruppo:
        j.is_active = False
    db.commit()
    for j in gruppo:
        scheduler_service.remove_job(j.id, j.vm_group_id)
    if job and job.vm_group_id:
        scheduler_service.remove_vm_group_schedule(job.vm_group_id)

    messaggio = (
        f"Attiva DR su VM {vmid} ({node.name}): smbios1 {smbios_attuale!r} -> {smbios_nuovo!r}"
        + (f"; vmgenid -> {source_vmgenid}" if vmgenid_ripristinato else "")
        + f"; sorgente {stato_sorgente}" + ("; FORZATO" if body.force else "")
        + ". La VM NON e' stata avviata."
        + (f" Job di replica spenti: {len(spenti)}." if spenti else "")
    )
    adesso = datetime.utcnow()
    db.add(JobLog(
        job_type="activate_dr", job_id=job.id if job else None, node_name=node.name,
        status="success", message=messaggio, output=(esito.stdout or "")[:2000],
        started_at=adesso, completed_at=adesso, triggered_by=user.id, trigger_source="manual",
    ))
    log_audit(
        db, user.id, "vm_dr_activated", "vm", resource_id=vmid, details=messaggio,
        ip_address=request.client.host if request.client else None,
    )
    return {
        "success": True,
        "vmid": vmid,
        "smbios1_prima": smbios_attuale,
        "smbios1_dopo": smbios_nuovo,
        "vmgenid_ripristinato": vmgenid_ripristinato,
        "stato_sorgente": stato_sorgente,
        "job_spenti": spenti,
        "forzato": body.force,
        "avviso": "La VM non e' stata avviata: lo start e' un'azione separata."
                  + (" I job di replica di questa VM sono stati spenti." if spenti else ""),
    }


# ── Ritorno all'originale (3.27.0): due tempi, sempre con syncoid ──

class RitornoRequest(BaseModel):
    confirm: str = ""
    attesa_avvio_s: int = 180


def _contesto_ritorno(db: Session, user: User, node_id: int, vmid: int):
    """Nodo della replica, job del gruppo, nodo d'origine; permessi su tutti e due."""
    from services import ritorno_originale

    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato a questo nodo")
    jobs = ritorno_originale.jobs_del_ritorno(db, node.id, vmid)
    if not jobs:
        raise HTTPException(status_code=404, detail=f"VM {vmid} non e' la destinazione di un job di replica")
    origine = db.query(Node).filter(Node.id == jobs[0].source_node_id).first()
    if not origine:
        raise HTTPException(status_code=409, detail="Il job non ha un nodo sorgente")
    if not check_node_access(user, origine):
        raise HTTPException(status_code=403, detail=f"Accesso negato al nodo d'origine {origine.name}")
    return node, jobs, origine


@router.get("/node/{node_id}/vm/{vmid}/ritorno")
async def ritorno_stato(
    node_id: int,
    vmid: int,
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Stato del ritorno all'originale e piano di cosa farebbe. Non scrive niente."""
    from services import ritorno_originale

    node, jobs, origine = _contesto_ritorno(db, user, node_id, vmid)
    return await ritorno_originale.stato_ritorno(db, jobs, origine, node)


@router.post("/node/{node_id}/vm/{vmid}/ritorno/prepara")
async def ritorno_prepara(
    node_id: int,
    vmid: int,
    body: RitornoRequest,
    request: Request,
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Primo tempo, a replica accesa: disco vecchio dell'originale da parte
    (rinominato, mai cancellato) e copia syncoid replica -> origine. Parte in
    sottofondo; lo stato si legge da GET .../ritorno."""
    from services import ritorno_originale

    node, jobs, origine = _contesto_ritorno(db, user, node_id, vmid)
    if body.confirm != "RITORNA":
        raise HTTPException(status_code=400, detail="Conferma mancante: scrivere RITORNA")
    stato = await ritorno_originale.stato_ritorno(db, jobs, origine, node)
    if stato["in_corso"]:
        raise HTTPException(status_code=409, detail="Un ritorno per questa VM e' gia' in corso")
    if not stato["piano"]["possibile"]:
        raise HTTPException(status_code=409, detail=stato["piano"]["motivo"])
    log_audit(
        db, user.id, "vm_ritorno_prepara", "vm", resource_id=vmid,
        details=f"Prepara ritorno: replica {vmid} ({node.name}) -> originale {jobs[0].vm_id} ({origine.name})",
        ip_address=request.client.host if request.client else None,
    )
    asyncio.create_task(ritorno_originale.prepara([j.id for j in jobs], user.id, user.username))
    return {"success": True, "stato": "preparazione", "messaggio": "Preparazione avviata"}


@router.post("/node/{node_id}/vm/{vmid}/ritorno/completa")
async def ritorno_completa(
    node_id: int,
    vmid: int,
    body: RitornoRequest,
    request: Request,
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Secondo tempo, con fermo breve: spegne la replica, ultimo syncoid,
    riscrive la conf dell'originale e la accende. Se non risponde, la spegne
    e riaccende la replica."""
    from services import ritorno_originale

    node, jobs, origine = _contesto_ritorno(db, user, node_id, vmid)
    if body.confirm != "RITORNA":
        raise HTTPException(status_code=400, detail="Conferma mancante: scrivere RITORNA")
    if not 30 <= body.attesa_avvio_s <= 1800:
        raise HTTPException(status_code=400, detail="attesa_avvio_s deve stare tra 30 e 1800 secondi")
    if (jobs[0].ritorno_stato or "nessuno") != "pronto":
        raise HTTPException(
            status_code=409,
            detail=f"Il ritorno non e' pronto (stato: {jobs[0].ritorno_stato or 'nessuno'}): prima «Prepara ritorno»",
        )
    stato = await ritorno_originale.stato_ritorno(db, jobs, origine, node)
    if stato["in_corso"]:
        raise HTTPException(status_code=409, detail="Un ritorno per questa VM e' gia' in corso")
    if stato["originale"]["stato"] not in ("stopped", "assente"):
        raise HTTPException(
            status_code=409,
            detail=f"La VM originale {jobs[0].vm_id} e' in stato «{stato['originale']['stato']}»: deve essere spenta",
        )
    log_audit(
        db, user.id, "vm_ritorno_completa", "vm", resource_id=vmid,
        details=f"Completa ritorno: replica {vmid} ({node.name}) -> originale {jobs[0].vm_id} ({origine.name})",
        ip_address=request.client.host if request.client else None,
    )
    asyncio.create_task(
        ritorno_originale.completa([j.id for j in jobs], user.id, user.username, attesa_avvio_s=body.attesa_avvio_s)
    )
    return {"success": True, "stato": "scambio", "messaggio": "Scambio avviato"}


@router.post("/node/{node_id}/vm/{vmid}/ritorno/annulla")
async def ritorno_annulla(
    node_id: int,
    vmid: int,
    body: RitornoRequest,
    request: Request,
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Chiude un ritorno aperto o non riuscito e rimette i job com'erano.
    Non accende, non spegne e non tocca nessun disco."""
    from services import ritorno_originale

    node, jobs, origine = _contesto_ritorno(db, user, node_id, vmid)
    if body.confirm != "ANNULLA":
        raise HTTPException(status_code=400, detail="Conferma mancante: scrivere ANNULLA")
    try:
        esito = await ritorno_originale.annulla(db, jobs, origine, node, user.id, user.username)
    except ritorno_originale.Fermo as e:
        raise HTTPException(status_code=409, detail=str(e))
    log_audit(
        db, user.id, "vm_ritorno_annulla", "vm", resource_id=vmid,
        details=f"Annulla ritorno: replica {vmid} ({node.name}), originale {jobs[0].vm_id} ({origine.name})",
        ip_address=request.client.host if request.client else None,
    )
    return {"success": True, "stato": "annullato", **esito}


@router.post("/node/{node_id}/vm/{vmid}/snapshot")
async def create_vm_snapshot(
    node_id: int,
    vmid: int,
    data: SnapshotCreateRequest,
    vm_type: str = "qemu",
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Crea snapshot VM"""
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    
    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato")

    success, msg = await proxmox_service.create_snapshot(
        hostname=node.hostname,
        vmid=vmid,
        snapname=data.snapname,
        description=data.description,
        vmstate=data.vmstate,
        vm_type=vm_type,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )
    
    if not success:
        raise HTTPException(status_code=500, detail=msg)
        
    log_audit(db, user.id, "vm_snapshot_create", "vm", resource_id=vmid, details=f"Created snapshot {data.snapname}")
    return {"message": msg}

@router.delete("/node/{node_id}/vm/{vmid}/snapshot/{snapname}")
async def delete_vm_snapshot(
    node_id: int,
    vmid: int,
    snapname: str,
    vm_type: str = "qemu",
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Elimina snapshot VM"""
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    
    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato")

    success, msg = await proxmox_service.delete_snapshot(
        hostname=node.hostname,
        vmid=vmid,
        snapname=snapname,
        vm_type=vm_type,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )
    
    if not success:
        raise HTTPException(status_code=500, detail=msg)
        
    log_audit(db, user.id, "vm_snapshot_delete", "vm", resource_id=vmid, details=f"Deleted snapshot {snapname}")
    return {"message": msg}

@router.post("/node/{node_id}/vm/{vmid}/snapshot/{snapname}/rollback")
async def rollback_vm_snapshot(
    node_id: int,
    vmid: int,
    snapname: str,
    vm_type: str = "qemu",
    start_vm: bool = False,
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Rollback snapshot VM"""
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")

    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato")

    success, msg = await proxmox_service.rollback_snapshot(
        hostname=node.hostname,
        vmid=vmid,
        snapname=snapname,
        start_vm=start_vm,
        vm_type=vm_type,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )
    
    if not success:
        try:
            dischi = await proxmox_service.find_vm_dataset(
                hostname=node.hostname, vmid=vmid, vm_type=vm_type,
                port=node.ssh_port, username=node.ssh_user, key_path=node.ssh_key_path,
            )
            perche = await snapshot_vm_zfs.perche_non_torna(node, vmid, dischi, snapname)
        except Exception as exc:  # noqa: BLE001 — la spiegazione non copre l'errore vero
            logger.warning("motivo del rollback rifiutato non letto (vmid %s): %s", vmid, exc)
            perche = ""
        raise HTTPException(status_code=409 if perche else 500, detail=f"{perche}. {msg}" if perche else msg)

    # Il rollback ZFS distrugge gli snapshot più recenti, incluso il "base" di pvesr:
    # la replica va rifatta. Forziamo subito il resync dei job pvesr del guest così la
    # DR torna valida senza aspettare lo slot successivo (non-bloccante: se fallisce,
    # il rollback resta comunque eseguito e lo segnaliamo nella risposta).
    pvesr_resync: list = []
    try:
        from services.pve_sr_discovery import trigger_pvesr_resync
        pvesr_resync = await trigger_pvesr_resync(node, db, vmid)
    except Exception as exc:  # noqa: BLE001
        logger.warning("resync pvesr post-rollback non eseguito (vmid %s): %s", vmid, exc)
        pvesr_resync = [{"id": None, "ok": False, "message": f"resync non eseguito: {exc}"}]

    log_audit(db, user.id, "vm_snapshot_rollback", "vm", resource_id=vmid, details=f"Rollback to snapshot {snapname}")
    return {"message": msg, "pvesr_resync": pvesr_resync}


# Proposta per una VM senza regola. Era tutta a zero: accendere e salvare
# scriveva «non tenere niente» (28/12/2026).
SANOID_SPENTO = {
    "template": "production", "autosnap": True, "autoprune": True,
    "hourly": 0, "daily": 7, "weekly": 4, "monthly": 3, "yearly": 0,
    "dischi_senza_regola": [], "regole_diverse": False, "regole_superiori": [],
}


@router.get("/node/{node_id}/vm/{vmid}/sanoid-config")
async def get_vm_sanoid_config(
    node_id: int,
    vmid: int,
    vm_type: str = "qemu",
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Ottiene configurazione Sanoid per la VM (assume configurazione uniforme sui dischi)"""
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    
    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato")

    # 1. Trova dataset
    datasets = await proxmox_service.find_vm_dataset(
        hostname=node.hostname,
        vmid=vmid,
        vm_type=vm_type,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )
    
    if not datasets:
        # Nessun dataset ZFS trovato
        return {**SANOID_SPENTO, "enable": False, "datasets": []}

    # 2. Le regole di tutti i dischi: si mostrano i valori del primo che ne ha una
    try:
        testo = await sanoid_config_service.get_config(
            hostname=node.hostname,
            port=node.ssh_port,
            username=node.ssh_user,
            key_path=node.ssh_key_path
        )
    except SanoidNonLeggibile as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    regole = {ds: valori_effettivi(testo, ds) for ds in datasets}
    con_regola = [r for r in regole.values() if r]
    superiori = sorted({p for ds, r in regole.items() if not r and (p := regola_superiore(testo, ds))})
    return {
        **SANOID_SPENTO,
        **(con_regola[0] if con_regola else {}),
        "enable": bool(con_regola),
        "datasets": datasets,
        "dischi_senza_regola": [ds for ds, r in regole.items() if not r] if con_regola else [],
        "regole_diverse": any(r != con_regola[0] for r in con_regola),
        "regole_superiori": superiori,
    }


@router.post("/node/{node_id}/vm/{vmid}/sanoid-config")
async def update_vm_sanoid_config(
    node_id: int,
    vmid: int,
    config: SanoidConfig,
    vm_type: str = "qemu",
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Aggiorna configurazione Sanoid per TUTTI i dataset della VM"""
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    
    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato")

    datasets = await proxmox_service.find_vm_dataset(
        hostname=node.hostname,
        vmid=vmid,
        vm_type=vm_type,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path,
        solo_certi=True,
    )
    
    if not datasets:
        raise HTTPException(status_code=400, detail="Nessun dataset ZFS trovato per questa VM")

    valori = config.model_dump(exclude={"enable"})
    try:
        success, msg = await sanoid_config_service.applica(
            hostname=node.hostname,
            metti={ds: valori for ds in datasets} if config.enable else None,
            togli=None if config.enable else datasets,
            port=node.ssh_port,
            username=node.ssh_user,
            key_path=node.ssh_key_path
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not success:
        raise HTTPException(status_code=502, detail=msg)

    log_audit(db, user.id, "vm_sanoid_config", "vm", resource_id=vmid, details=f"Update sanoid config enable={config.enable}")
    return {"message": msg, "details": datasets}


@router.get("/node/{node_id}/vm/{vmid}/zfs-snapshots")
async def get_vm_zfs_snapshots(
    node_id: int,
    vmid: int,
    vm_type: str = "qemu",
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Ottiene snapshot ZFS per tutti i dischi della VM"""
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    
    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato")

    datasets = await proxmox_service.find_vm_dataset(
        hostname=node.hostname,
        vmid=vmid,
        vm_type=vm_type,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path
    )
    
    if vm_type == "lxc":
        # `find_vm_dataset` non guarda `rootfs`: qui si legge soltanto, e serve.
        dischi = await proxmox_service.get_vm_disks_with_size(
            hostname=node.hostname, vmid=vmid, vm_type="lxc",
            port=node.ssh_port, username=node.ssh_user, key_path=node.ssh_key_path,
        )
        radice = [d["dataset"] for d in dischi if d.get("disk_name") == "rootfs" and d.get("dataset")]
        if radice and radice[0] not in datasets:
            esiste = await ssh_service.execute(
                node.hostname, f"zfs list -H -o name {shlex.quote(radice[0])}",
                node.ssh_port, node.ssh_user, node.ssh_key_path)
            datasets = [*radice[:1], *datasets] if esiste.success else datasets

    per_disco = await snapshot_vm_zfs.leggi_dischi(node, datasets)
    di_proxmox = await snapshot_vm_zfs.nomi_proxmox(node, vmid)
    return [
        {
            "name": s["nome"],
            "dataset": ds,
            "creation_ts": s["creato"],
            "used_bytes": s["usato"],
            # None: la configurazione della VM non si è letta
            "di_proxmox": None if di_proxmox is None else s["nome"] in di_proxmox,
        }
        for ds, elenco in per_disco.items() for s in elenco
    ]


@router.post("/node/{node_id}/vm/{vmid}/zfs-restore")
async def restore_zfs_snapshot(
    node_id: int,
    vmid: int,
    data: ZFSRestoreRequest,
    vm_type: str = "qemu",
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Esegue rollback o clone di snapshot ZFS"""
    argomenti_sicuri.nome_snapshot(data.snapshot_name)
    nuovo_nome = argomenti_sicuri.nome_vm(data.new_name)
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    
    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato")

    if data.action == "rollback":
        # Prima si guarda la macchina, poi si cercano i dischi: accesa o
        # illeggibile, non parte niente. Il tipo lo dice il nodo.
        await stato_ospite.esigi_spente(node, [vmid])
        vm_type = (await stato_ospite.ospite_del_nodo(node, vmid)).tipo or vm_type

    datasets = await proxmox_service.find_vm_dataset(
        hostname=node.hostname,
        vmid=vmid,
        vm_type=vm_type,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path,
        solo_certi=True,
    )

    if data.action == "rollback":
        await snapshot_vm_zfs.esigi_rollback_innocuo(node, vmid, datasets, data.snapshot_name)
        results = await stato_ospite.riporta_dischi(node, datasets, data.snapshot_name)
        log_audit(db, user.id, "vm_zfs_rollback", "vm", resource_id=vmid, details=f"Rollback to {data.snapshot_name}")
        return {"message": "Rollback eseguito", "details": results}
        
    elif data.action == "clone":
        if not data.new_vmid:
            raise HTTPException(status_code=400, detail="New VMID required for clone")

        if vm_type == "qemu":
            # La strada di prima ricopiava anche gli snapshot Proxmox (che sul
            # clone non esistono), l'uuid e gli indirizzi MAC dell'originale.
            per_disco = await snapshot_vm_zfs.leggi_dischi(node, datasets)
            dischi = [(ds, data.snapshot_name) for ds, elenco in per_disco.items()
                      if data.snapshot_name in {s["nome"] for s in elenco}]
            if not dischi:
                raise HTTPException(status_code=404, detail=f"Lo snapshot {data.snapshot_name} non c'è su nessun disco della VM")
            riuscita, motivo, tolti = await copie_replica.crea_vm_di_prova(
                ssh_service, node, vmid_replica=vmid, nuovo_vmid=data.new_vmid,
                nuovo_nome=nuovo_nome or f"clone-{vmid}-{data.new_vmid}", dischi=dischi,
                rete_staccata=True, origine=f"clone della VM {vmid} da {data.snapshot_name}",
            )
            if not riuscita:
                raise HTTPException(status_code=409, detail=f"Clone non creato: {motivo.replace('La replica', 'La VM')}")
            log_audit(db, user.id, "vm_zfs_clone", "vm", resource_id=vmid, details=f"Cloned directly to VM {data.new_vmid}")
            return {"message": f"Clone creato: VM {data.new_vmid}, con la rete staccata",
                    "new_vmid": data.new_vmid, "dischi_lasciati_fuori": tolti}

        success, msg = await proxmox_service.clone_vm_from_zfs_snapshot(
            hostname=node.hostname,
            source_vmid=vmid,
            new_vmid=data.new_vmid,
            snapshot_name=data.snapshot_name,
            datasets=datasets,
            vm_type=vm_type,
            new_name=nuovo_nome,
            port=node.ssh_port,
            username=node.ssh_user,
            key_path=node.ssh_key_path
        )
        
        if success:
             log_audit(db, user.id, "vm_zfs_clone", "vm", resource_id=vmid, details=f"Cloned directly to VM {data.new_vmid}")
             return {"message": msg, "new_vmid": data.new_vmid}
        else:
             raise HTTPException(status_code=500, detail=msg)
    else:
        raise HTTPException(status_code=400, detail="Invalid action")


class ZFSDeleteRequest(BaseModel):
    snapshot_name: str  # Can be a single name or 'all' to delete all


@router.delete("/node/{node_id}/vm/{vmid}/zfs-snapshots")
async def delete_zfs_snapshots(
    node_id: int,
    vmid: int,
    data: ZFSDeleteRequest,
    vm_type: str = "qemu",
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Elimina snapshot ZFS per una VM"""
    if data.snapshot_name != 'all':
        argomenti_sicuri.nome_snapshot(data.snapshot_name)
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    
    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato")

    datasets = await proxmox_service.find_vm_dataset(
        hostname=node.hostname,
        vmid=vmid,
        vm_type=vm_type,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path,
        solo_certi=True,
    )

    results = await snapshot_vm_zfs.elimina(node, vmid, datasets, data.snapshot_name)

    log_audit(db, user.id, "vm_zfs_delete_snapshot", "vm", resource_id=vmid, details=f"Deleted snapshot(s) {data.snapshot_name}")
    return {"message": "Snapshot eliminati", "details": results}


@router.post("/node/{node_id}/vm/{vmid}/snapshot-now")
async def create_zfs_snapshot_now(
    node_id: int,
    vmid: int,
    vm_type: str = "qemu",
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Crea uno snapshot ZFS immediato (manuale) per la VM"""
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")
    
    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato")

    datasets = await proxmox_service.find_vm_dataset(
        hostname=node.hostname,
        vmid=vmid,
        vm_type=vm_type,
        port=node.ssh_port,
        username=node.ssh_user,
        key_path=node.ssh_key_path,
        solo_certi=True,
    )

    if not datasets:
        raise HTTPException(status_code=404, detail="Nessun disco ZFS trovato per questa VM")

    from datetime import datetime
    timestamp = datetime.now().strftime("%Y-%m-%d_%H:%M:%S")
    snapshot_name = f"manual_{timestamp}"
    
    # Un comando solo: i dischi restano allo stesso istante, o non parte nessuno.
    dischi = " ".join(shlex.quote(f"{ds}@{snapshot_name}") for ds in datasets)
    res = await ssh_service.execute(node.hostname, f"zfs snapshot {dischi}", node.ssh_port, node.ssh_user, node.ssh_key_path)
    if not res.success:
        raise HTTPException(status_code=502, detail=f"Snapshot non creato: {(res.stderr or 'nessuna risposta').strip()[:300]}")
    results = [f"{ds}: OK" for ds in datasets]

    log_audit(db, user.id, "vm_zfs_snapshot_now", "vm", resource_id=vmid, details=f"Created manual snapshot {snapshot_name}")
    return {"message": "Snapshot manuale creato", "snapshot_name": snapshot_name, "details": results}


async def _list_pbs_storages_on_pve(pve_node: Node) -> list[str]:
    """Elenco storage PBS attivi sul nodo PVE."""
    result = await ssh_service.execute(
        hostname=pve_node.hostname,
        command="pvesm status 2>/dev/null",
        port=pve_node.ssh_port,
        username=pve_node.ssh_user,
        key_path=pve_node.ssh_key_path,
    )
    if not result.success or not result.stdout:
        return []
    storages: list[str] = []
    for line in result.stdout.strip().split("\n")[1:]:
        parts = line.split()
        if len(parts) >= 3 and parts[1] == "pbs" and parts[2] == "active":
            storages.append(parts[0])
    return storages


def _vm_backup_from_inventory_entry(entry: dict, storage_id: Optional[str] = None) -> dict:
    """Adatta un entry inventario PBS al formato atteso dalla UI Virtual Machines."""
    btime_ms = int(entry.get("backup_time") or 0)
    if btime_ms > 1_000_000_000_000:
        btime_sec = btime_ms // 1000
    else:
        btime_sec = btime_ms or int(entry.get("backup-time") or 0)

    volid = entry.get("volid") or entry.get("restore_path") or entry.get("backup-id") or entry.get("backup_id")
    vm_type = entry.get("vm_type") or entry.get("backup-type") or "qemu"

    return {
        "volid": volid,
        "backup-time": btime_sec,
        "backup-type": "lxc" if vm_type in ("lxc", "ct") else "vm",
        "size": entry.get("size", 0),
        "storage_id": storage_id or entry.get("storage_id"),
        "pbs_node": entry.get("pbs_node"),
        "restore_path": entry.get("restore_path") or entry.get("backup_id") or entry.get("backup-id"),
    }


@router.get("/node/{node_id}/vm/{vmid}/backups")
async def get_vm_backups(
    node_id: int,
    vmid: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Elenco backup PBS per una VM/CT.

    Usa la stessa logica dell'inventario PBS (API + pvesh) così da includere
    backup nativi Proxmox, manuali e creati da dapx.
    """
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo non trovato")

    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato")

    pbs_storages = await _list_pbs_storages_on_pve(node)
    all_backups: list[dict] = []
    seen: set[str] = set()

    pbs_nodes = db.query(Node).filter(
        Node.node_type == NodeType.PBS.value,
        Node.is_active == True,
    ).all()

    storage_candidates = pbs_storages or [None]

    for pbs_node in pbs_nodes:
        if not check_node_access(user, pbs_node):
            continue
        datastore = pbs_node.pbs_datastore or "datastore1"
        for pbs_storage in storage_candidates:
            try:
                entries = await pbs_service.list_inventory_backups(
                    pbs_node=pbs_node,
                    datastore=datastore,
                    vm_id=vmid,
                    pve_node=node,
                    pbs_storage=pbs_storage,
                )
            except Exception as e:
                logger.warning(
                    f"Errore listing backup PBS per VM {vmid} su {pbs_node.name}"
                    f"{f' storage {pbs_storage}' if pbs_storage else ''}: {e}"
                )
                continue

            for entry in entries:
                key = entry.get("restore_path") or entry.get("backup_id") or entry.get("volid")
                if not key or key in seen:
                    continue
                seen.add(key)
                row = _vm_backup_from_inventory_entry(entry, pbs_storage)
                row["pbs_node"] = pbs_node.name
                all_backups.append(row)

    all_backups.sort(key=lambda x: x.get("backup-time", 0), reverse=True)
    return all_backups

_PERCORSO_BACKUP = re.compile(r"^(?:([A-Za-z][A-Za-z0-9_.\-]*):)?(?:backup/)?((vm|ct)/(\d+)/[0-9TZ:.\-]+)$")
_ripristini: set = set()  # i compiti in corso: senza un riferimento il giro degli eventi può scartarli


@router.post("/node/{node_id}/vm/{vmid}/restore")
async def restore_vm_backup(
    node_id: int,
    vmid: int,
    data: RestoreRequest,
    request: Request,
    user: User = Depends(require_operator),
    db: Session = Depends(get_db)
):
    """Ripristina un backup PBS su `vmid`, che può essere l'id del backup o uno nuovo.

    Un id diverso da quello del backup deve essere libero. Lo stesso id può
    essere occupato: serve la macchina spenta e un sì esplicito (`sovrascrivi`,
    altrimenti 409 col nome di chi si perde). L'esito va nel registro dei job:
    fino alla 3.62.0 si scriveva sopra a qualunque id senza guardare e la
    risposta era «avviato» anche per ciò che falliva (i container sempre)."""
    argomenti_sicuri.id_storage(data.pbs_storage)
    argomenti_sicuri.volume_backup(data.backup_id)
    if data.dest_storage:
        argomenti_sicuri.id_storage(data.dest_storage)
    nuovo_nome = argomenti_sicuri.nome_vm(data.new_name)
    pezzi = _PERCORSO_BACKUP.match(data.backup_id)
    if not pezzi:
        raise HTTPException(status_code=400, detail="Identificativo del backup non valido")
    storage_pbs = pezzi.group(1) or data.pbs_storage
    tipo = "lxc" if pezzi.group(3) == "ct" else "qemu"
    stesso_id = int(pezzi.group(4)) == int(vmid)

    node = db.query(Node).filter(Node.id == (data.target_node_id or node_id)).first()
    if not node:
        raise HTTPException(status_code=404, detail="Nodo target non trovato")
    if not check_node_access(user, node):
        raise HTTPException(status_code=403, detail="Accesso negato al nodo target")

    ospite = await stato_ospite.ospite_del_nodo(node, vmid)
    if ospite.stato == stato_ospite.SCONOSCIUTO:
        raise HTTPException(status_code=502, detail=f"Il nodo {node.name} non risponde: niente è stato ripristinato")
    occupato = ospite.stato != stato_ospite.ASSENTE
    if occupato:
        nome = await stato_ospite.nome_ospite(node, vmid, ospite.tipo)
        chi = f"{vmid} «{nome}»" if nome else str(vmid)
        if not stesso_id:
            raise HTTPException(
                status_code=400,
                detail=f"Su {node.name} il VMID {chi} è già di un'altra macchina: scegliere un id libero",
            )
        if ospite.tipo != tipo:
            raise HTTPException(
                status_code=400,
                detail=f"Su {node.name} la macchina {chi} è di un altro tipo ({ospite.tipo}) rispetto al backup ({tipo})",
            )
        if ospite.stato != "stopped":
            raise HTTPException(
                status_code=400,
                detail=f"Su {node.name} la macchina {chi} non è spenta: va spenta prima, oppure si sceglie un altro VMID",
            )
        if not data.sovrascrivi:
            raise HTTPException(
                status_code=409,
                detail=f"Su {node.name} c'è già la macchina {chi}, spenta. Il ripristino la sovrascrive e i suoi dischi attuali si perdono",
            )

    registro = JobLog(
        job_type="restore", node_name=node.name, status="running",
        message=f"Ripristino di {pezzi.group(2)} come {vmid} su {node.name}",
        started_at=datetime.utcnow(), triggered_by=user.id, trigger_source="manual",
    )
    db.add(registro)
    db.commit()
    db.refresh(registro)
    log_audit(
        db, user.id, "vm_restore", "vm", resource_id=vmid,
        details=f"Ripristino di {data.backup_id} su {node.name} avviato",
        ip_address=request.client.host if request.client else None,
    )
    compito = asyncio.create_task(_ripristina_e_registra(
        registro.id,
        dest_node_hostname=node.hostname,
        vm_id=int(pezzi.group(4)),
        # Lo storage c'è già sul nodo: server e datastore servono solo per crearne uno.
        pbs_hostname="non-serve", datastore="non-serve",
        pbs_storage_id=storage_pbs,
        backup_id=f"{storage_pbs}:backup/{pezzi.group(2)}",
        dest_vm_id=int(vmid),
        dest_vm_name=nuovo_nome,
        dest_storage=data.dest_storage,
        vm_type=tipo,
        start_vm=data.start_vm,
        # Una copia accanto all'originale non può tenerne gli indirizzi di rete.
        unique=not stesso_id,
        overwrite=occupato,
        dest_node_port=node.ssh_port,
        dest_node_user=node.ssh_user,
        dest_node_key=node.ssh_key_path or "/root/.ssh/id_rsa",
    ))
    _ripristini.add(compito)
    compito.add_done_callback(_ripristini.discard)
    return {
        "message": "Ripristino avviato: l'esito compare nel registro dei job",
        "log_id": registro.id,
    }


async def _ripristina_e_registra(log_id: int, **argomenti) -> None:
    """Il ripristino vero, fino in fondo, con l'esito scritto nel registro."""
    import database

    inizio = datetime.utcnow()
    try:
        esito = await pbs_service.run_restore(**argomenti)
    except Exception as e:
        logger.error("Ripristino %s interrotto", log_id, exc_info=True)
        esito = {"success": False, "error": str(e)}
    db = database.SessionLocal()
    try:
        registro = db.query(JobLog).filter(JobLog.id == log_id).first()
        if not registro:
            return
        fine = datetime.utcnow()
        registro.status = "success" if esito.get("success") else "failed"
        registro.message = f"{registro.message}: {'completato' if esito.get('success') else 'fallito'}"
        if esito.get("avviso"):
            registro.message += f", {esito['avviso']}"
        registro.output = (esito.get("output") or "")[-20000:]
        if not esito.get("success"):
            registro.error = (esito.get("error") or esito.get("message") or "Errore sconosciuto")[-4000:]
        registro.completed_at = fine
        registro.duration = int((fine - inizio).total_seconds())
        db.commit()
    finally:
        db.close()
