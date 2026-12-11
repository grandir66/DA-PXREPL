"""Lettura del registro degli accessi (solo admin). Scrive `services/registro_accessi.py`."""

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from database import AccessoRegistrato, User, get_db
from routers.auth import require_admin

router = APIRouter()


@router.get("/accessi")
async def elenco_accessi(
    esito: Optional[str] = Query(None, pattern="^(riuscito|fallito)$"),
    ip: Optional[str] = Query(None, max_length=45),
    username: Optional[str] = Query(None, max_length=150),
    mac: Optional[str] = Query(None, max_length=17),
    limite: int = Query(200, ge=1, le=2000),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Gli ultimi accessi, i più recenti in testa."""
    q = db.query(AccessoRegistrato)
    if esito:
        q = q.filter(AccessoRegistrato.esito == esito)
    if ip:
        q = q.filter(AccessoRegistrato.ip == ip)
    if username:
        q = q.filter(AccessoRegistrato.username == username)
    if mac:
        q = q.filter(AccessoRegistrato.mac == mac.lower())
    righe = q.order_by(AccessoRegistrato.quando.desc(), AccessoRegistrato.id.desc()).limit(limite).all()
    return [
        {
            "id": r.id,
            "quando": r.quando.isoformat() + "Z" if r.quando else None,
            "esito": r.esito,
            "username": r.username,
            "ip": r.ip,
            "mac": r.mac,
            "motivo": r.motivo,
            "user_agent": r.user_agent,
        }
        for r in righe
    ]
