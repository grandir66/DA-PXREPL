"""Router CRUD endpoint replica file + browse + test."""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from database import FileEndpoint, FileEndpointRole, FileEndpointType, FileReplicationJob, get_db
from routers.auth import User, get_current_user, require_operator
from services.file_replication.browser_factory import default_port, default_protocol, get_browser
from services.file_replication.endpoint_crypto import encrypt_password
from services.file_replication.path_utils import sanitize_path
from services.file_replication.s3_client import MODI_BLOCCO, S3Browser, bucket_valido
from services.file_replication_schemas import (
    BrowseEntryOut,
    ConnectionTestResult,
    FileEndpointCreate,
    FileEndpointOut,
    FileEndpointUpdate,
)

logger = logging.getLogger(__name__)
router = APIRouter()


def _endpoint_out(ep: FileEndpoint) -> FileEndpointOut:
    return FileEndpointOut(
        id=ep.id,
        name=ep.name,
        endpoint_type=ep.endpoint_type.value if hasattr(ep.endpoint_type, "value") else str(ep.endpoint_type),
        role=ep.role.value if hasattr(ep.role, "value") else str(ep.role),
        host=ep.host,
        port=ep.port,
        protocol=ep.protocol,
        username=ep.username,
        ssh_key_path=ep.ssh_key_path,
        domain=ep.domain,
        base_path=ep.base_path,
        extra_config=ep.extra_config,
        last_test_at=ep.last_test_at,
        last_test_status=ep.last_test_status,
        last_test_message=ep.last_test_message,
        created_at=ep.created_at,
        updated_at=ep.updated_at,
    )


def _parse_endpoint_type(value: str) -> FileEndpointType:
    try:
        return FileEndpointType(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"endpoint_type invalido: {value}") from exc


_SENZA_SPAZI = re.compile(r"^[^\s]+$")


def _controlla_s3(host: str, chiave: str, bucket: str | None, extra: dict | None) -> None:
    """I campi di un endpoint S3 finiscono nella configurazione di rclone: niente spazi né a capo."""
    regione = str((extra or {}).get("region") or "us-east-1")
    if not all(_SENZA_SPAZI.match(v or "") for v in (host, chiave, regione)):
        raise HTTPException(status_code=400, detail="Indirizzo, chiave di accesso e regione non possono contenere spazi")
    if not bucket_valido((bucket or "").strip("/")):
        raise HTTPException(status_code=400, detail="Nome del bucket mancante o non valido")


def _parse_role(value: str) -> FileEndpointRole:
    try:
        return FileEndpointRole(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"role invalido: {value}") from exc


@router.get("", response_model=list[FileEndpointOut])
def list_endpoints(
    role: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    q = db.query(FileEndpoint).order_by(FileEndpoint.name)
    if role:
        q = q.filter(FileEndpoint.role == _parse_role(role))
    return [_endpoint_out(ep) for ep in q.all()]


@router.post("", response_model=FileEndpointOut)
def create_endpoint(
    body: FileEndpointCreate,
    db: Session = Depends(get_db),
    _user: User = Depends(require_operator),
):
    et = _parse_endpoint_type(body.endpoint_type)
    if et == FileEndpointType.S3:
        _controlla_s3(body.host, body.username, body.base_path, body.extra_config)
        if not body.password or "\n" in body.password or "\r" in body.password:
            raise HTTPException(status_code=400, detail="Chiave segreta mancante o non valida")
        body.role = "destination"
    ep = FileEndpoint(
        name=body.name,
        endpoint_type=et,
        role=_parse_role(body.role),
        host=body.host,
        port=body.port or default_port(et),
        protocol=body.protocol or default_protocol(et),
        username=body.username,
        password_enc=encrypt_password(body.password) if body.password else None,
        ssh_key_path=body.ssh_key_path,
        domain=body.domain,
        base_path=body.base_path,
        extra_config=body.extra_config or {},
    )
    db.add(ep)
    db.commit()
    db.refresh(ep)
    return _endpoint_out(ep)


@router.get("/{endpoint_id}", response_model=FileEndpointOut)
def get_endpoint(
    endpoint_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    ep = db.query(FileEndpoint).filter(FileEndpoint.id == endpoint_id).first()
    if not ep:
        raise HTTPException(status_code=404, detail="Endpoint non trovato")
    return _endpoint_out(ep)


@router.put("/{endpoint_id}", response_model=FileEndpointOut)
def update_endpoint(
    endpoint_id: int,
    body: FileEndpointUpdate,
    db: Session = Depends(get_db),
    _user: User = Depends(require_operator),
):
    ep = db.query(FileEndpoint).filter(FileEndpoint.id == endpoint_id).first()
    if not ep:
        raise HTTPException(status_code=404, detail="Endpoint non trovato")

    data = body.model_dump(exclude_unset=True)
    # Indirizzo cambiato senza riscrivere la password: la password salvata non
    # si manda a un host diverso da quello per cui era stata data (11/12/2026).
    cambia_indirizzo = any(
        k in data and data[k] is not None and data[k] != getattr(ep, k)
        for k in ("host", "port", "protocol")
    )
    if cambia_indirizzo and ep.password_enc and not data.get("password"):
        raise HTTPException(
            status_code=400,
            detail="Cambiando indirizzo, porta o protocollo va riscritta la password",
        )
    if "password" in data:
        pwd = data.pop("password")
        if pwd:
            if "\n" in pwd or "\r" in pwd:
                raise HTTPException(status_code=400, detail="Password non valida")
            ep.password_enc = encrypt_password(pwd)
    if ep.endpoint_type == FileEndpointType.S3:
        _controlla_s3(
            data.get("host") or ep.host,
            data.get("username") or ep.username,
            data.get("base_path") if "base_path" in data else ep.base_path,
            data.get("extra_config") if "extra_config" in data else ep.extra_config,
        )
        data["role"] = "destination"
    if "role" in data and data["role"] is not None:
        ep.role = _parse_role(data.pop("role"))
    for key, value in data.items():
        setattr(ep, key, value)
    ep.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(ep)
    return _endpoint_out(ep)


@router.delete("/{endpoint_id}")
def delete_endpoint(
    endpoint_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(require_operator),
):
    ep = db.query(FileEndpoint).filter(FileEndpoint.id == endpoint_id).first()
    if not ep:
        raise HTTPException(status_code=404, detail="Endpoint non trovato")
    in_use = db.query(FileReplicationJob).filter(
        (FileReplicationJob.source_endpoint_id == endpoint_id)
        | (FileReplicationJob.dest_endpoint_id == endpoint_id)
    ).count()
    if in_use:
        raise HTTPException(status_code=409, detail="Endpoint usato da job replica file")
    db.delete(ep)
    db.commit()
    return {"ok": True}


@router.post("/{endpoint_id}/test", response_model=ConnectionTestResult)
async def test_endpoint(
    endpoint_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(require_operator),
):
    ep = db.query(FileEndpoint).filter(FileEndpoint.id == endpoint_id).first()
    if not ep:
        raise HTTPException(status_code=404, detail="Endpoint non trovato")
    browser = get_browser(ep)
    result = await browser.test_connection()
    ep.last_test_at = datetime.utcnow()
    ep.last_test_status = "success" if result.success else "failed"
    ep.last_test_message = result.message
    db.commit()
    return result


@router.put("/{endpoint_id}/s3-blocco")
async def imposta_blocco_s3(
    endpoint_id: int,
    body: dict,
    db: Session = Depends(get_db),
    _user: User = Depends(require_operator),
):
    """Blocco predefinito del bucket (Object Lock): modo e giorni, per gli oggetti nuovi."""
    ep = db.query(FileEndpoint).filter(FileEndpoint.id == endpoint_id).first()
    if not ep:
        raise HTTPException(status_code=404, detail="Endpoint non trovato")
    if ep.endpoint_type != FileEndpointType.S3:
        raise HTTPException(status_code=400, detail="L'endpoint non è un bucket S3")
    modo = str(body.get("modo") or "").upper()
    try:
        giorni = int(body.get("giorni") or 0)
    except (TypeError, ValueError):
        giorni = 0
    if modo not in MODI_BLOCCO or not 1 <= giorni <= 36500:
        raise HTTPException(status_code=400, detail="Modo o giorni del blocco non validi")
    browser = get_browser(ep)
    assert isinstance(browser, S3Browser)
    try:
        await browser.imposta_blocco(modo, giorni)
        stato = await browser.stato_bucket()
    except Exception as exc:
        logger.warning("blocco S3 endpoint %s non impostato: %s", endpoint_id, exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    logger.info("endpoint %s: blocco del bucket impostato a %s per %s giorni", endpoint_id, modo, giorni)
    return stato


@router.put("/{endpoint_id}/s3-scadenza")
async def imposta_scadenza_s3(
    endpoint_id: int,
    body: dict,
    db: Session = Depends(get_db),
    _user: User = Depends(require_operator),
):
    """Scadenza delle versioni vecchie del bucket: giorni, 0 per toglierla."""
    ep = db.query(FileEndpoint).filter(FileEndpoint.id == endpoint_id).first()
    if not ep:
        raise HTTPException(status_code=404, detail="Endpoint non trovato")
    if ep.endpoint_type != FileEndpointType.S3:
        raise HTTPException(status_code=400, detail="L'endpoint non è un bucket S3")
    try:
        giorni = int(body.get("giorni"))
    except (TypeError, ValueError):
        giorni = -1
    if not 0 <= giorni <= 36500:
        raise HTTPException(status_code=400, detail="Giorni della scadenza non validi")
    browser = get_browser(ep)
    assert isinstance(browser, S3Browser)
    try:
        await browser.imposta_scadenza(giorni)
        stato = await browser.stato_bucket()
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("scadenza S3 endpoint %s non impostata: %s", endpoint_id, exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    logger.info("endpoint %s: scadenza delle versioni vecchie a %s giorni", endpoint_id, giorni)
    return stato


@router.get("/{endpoint_id}/browse", response_model=list[BrowseEntryOut])
async def browse_endpoint(
    endpoint_id: int,
    path: str = Query("/"),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    ep = db.query(FileEndpoint).filter(FileEndpoint.id == endpoint_id).first()
    if not ep:
        raise HTTPException(status_code=404, detail="Endpoint non trovato")
    try:
        safe_path = sanitize_path(path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    browser = get_browser(ep)
    try:
        return await browser.list_children(safe_path)
    except Exception as exc:
        logger.warning("browse endpoint %s failed: %s", endpoint_id, exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
