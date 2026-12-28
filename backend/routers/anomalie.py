"""Anomalie delle destinazioni e degli host collegati: un elenco solo, in sola lettura."""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from database import Node, User, get_db
from routers.auth import get_current_user
from routers.deps import filter_nodes_for_user
from services import anomalie

router = APIRouter()


@router.get("/")
async def elenco(
    rileggi: bool = Query(False, description="Non usare la lettura degli host tenuta in memoria"),
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    nodi = db.query(Node).filter(Node.is_active == True).order_by(Node.name).all()  # noqa: E712
    return await anomalie.raccogli(db, filter_nodes_for_user(user, nodi), rileggi=rileggi)
