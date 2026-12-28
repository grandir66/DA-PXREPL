"""FallBCK, backup delle applicazioni (alpha, 3.56.0): rotte /api/fallbck.

Lettura per chi è collegato; «Esegui ora» per operatori; configurazione, gettoni di
registrazione e creazione/modifica/eliminazione dei job solo per gli amministratori. Ogni azione che
cambia qualcosa lascia una riga di audit, senza segreti. Logica in services/fallbck.py.
"""
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database import User, get_db
from routers.auth import get_current_user, log_audit, require_admin, require_operator
from services import fallbck

router = APIRouter()


def _audit(db, request: Request, user: User, azione: str, dettagli: str, status: str = "success"):
    log_audit(db, user.id, azione, "fallbck", None, dettagli,
              ip_address=request.client.host if request.client else None,
              status=status, username=user.username)


def _accesa(db: Session) -> None:
    if not fallbck.accesa(db):
        raise HTTPException(status_code=409, detail="FallBCK è spenta: la accende un amministratore")


async def _fai(coro):
    try:
        return await coro
    except fallbck.ErroreFallbck as e:
        raise HTTPException(status_code=502, detail=str(e)) from e


@router.get("/stato")
async def stato(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return await fallbck.stato(db)


class Impostazioni(BaseModel):
    accesa: Optional[bool] = None
    url: Optional[str] = None
    url_agenti: Optional[str] = None
    chiave: Optional[str] = None          # stringa vuota = togli la chiave
    togli_chiave: bool = False


@router.put("/impostazioni")
async def impostazioni(dati: Impostazioni, request: Request, db: Session = Depends(get_db),
                       user: User = Depends(require_admin)):
    cambi = []
    if dati.url is not None:
        try:
            fallbck.imposta_url(db, dati.url)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        cambi.append("indirizzo")
    if dati.url_agenti is not None:
        try:
            fallbck.imposta_url_agenti(db, dati.url_agenti)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        cambi.append("indirizzo per gli agenti")
    if dati.togli_chiave:
        fallbck.imposta_chiave(db, None)
        cambi.append("chiave tolta")
    elif dati.chiave:
        fallbck.imposta_chiave(db, dati.chiave.strip())
        cambi.append("chiave impostata")
    if dati.accesa is not None:
        fallbck.imposta(db, dati.accesa)
        cambi.append("accesa" if dati.accesa else "spenta")
    _audit(db, request, user, "fallbck_impostazioni", ", ".join(cambi) or "nessun cambio")
    return await fallbck.stato(db)


@router.get("/agenti")
async def agenti(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _accesa(db)
    return await _fai(fallbck.agenti(db))


@router.get("/destinazioni")
async def destinazioni(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _accesa(db)
    return await _fai(fallbck.targets(db))


@router.get("/job")
async def elenco_job(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _accesa(db)
    return await _fai(fallbck.jobs_con_ritardo(db, datetime.utcnow()))


@router.get("/corse")
async def elenco_corse(limite: int = 100, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _accesa(db)
    return await _fai(fallbck.corse(db, max(1, min(limite, 500))))


@router.get("/corse/{rid}")
async def dettaglio_corsa(rid: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _accesa(db)
    if not rid.replace("-", "").isalnum():
        raise HTTPException(status_code=400, detail="Identificativo non valido")
    return await _fai(fallbck.corsa(db, rid))


def _id_valido(x: str) -> str:
    if not x or not x.replace("-", "").isalnum() or len(x) > 64:
        raise HTTPException(status_code=400, detail="Identificativo non valido")
    return x


@router.post("/job/{job_id}/esegui")
async def esegui(job_id: str, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_operator)):
    _accesa(db)
    await _fai(fallbck.esegui(db, _id_valido(job_id)))
    _audit(db, request, user, "fallbck_esegui", f"job {job_id}")
    return {"avviato": True}


class NuovoJob(BaseModel):
    nome: str
    tipo: str
    agente_id: str
    target_id: str
    orario: str = ""
    motore: Optional[str] = None
    host: Optional[str] = None
    profilo: Optional[str] = None
    database: List[str] = []
    modo: Optional[str] = None
    copy_only: bool = True
    include_log: bool = False
    tls: Optional[str] = None
    cartelle: List[str] = []
    escludi: List[str] = []


@router.post("/job")
async def crea_job(dati: NuovoJob, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(require_admin)):
    _accesa(db)
    try:
        fallbck.corpo_job(dati.model_dump())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    job = await _fai(fallbck.crea_job(db, dati.model_dump()))
    _audit(db, request, user, "fallbck_job_creato", f"{dati.tipo} «{dati.nome}»")
    return job


class ModificaJob(BaseModel):
    nome: Optional[str] = None
    orario: Optional[str] = None
    acceso: Optional[bool] = None
    database: Optional[List[str]] = None
    cartelle: Optional[List[str]] = None
    escludi: Optional[List[str]] = None


@router.put("/job/{job_id}")
async def modifica_job(job_id: str, dati: ModificaJob, request: Request, db: Session = Depends(get_db),
                       user: User = Depends(require_admin)):
    """Cambia solo i campi dati; agente, destinazione e motore restano quelli del job."""
    _accesa(db)
    cambi = dati.model_dump(exclude_none=True)
    try:
        job = await _fai(fallbck.modifica_job(db, _id_valido(job_id), cambi))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    _audit(db, request, user, "fallbck_job_modificato", f"«{job.get('nome')}»: {', '.join(cambi) or 'nessun cambio'}")
    return job


@router.delete("/job/{job_id}")
async def elimina_job(job_id: str, request: Request, db: Session = Depends(get_db),
                      user: User = Depends(require_admin)):
    _accesa(db)
    await _fai(fallbck.elimina_job(db, _id_valido(job_id)))
    _audit(db, request, user, "fallbck_job_eliminato", f"job {job_id}")
    return {"eliminato": True}


class NuovoGettone(BaseModel):
    nome: str


@router.post("/gettoni")
async def nuovo_gettone(dati: NuovoGettone, request: Request, db: Session = Depends(get_db),
                        user: User = Depends(require_admin)):
    """Gettone d'uso singolo per registrare un agente: il valore si mostra una volta sola."""
    _accesa(db)
    nome = (dati.nome or "").strip()
    if not nome:
        raise HTTPException(status_code=400, detail="Dai un nome all'agente")
    r = await _fai(fallbck.nuovo_gettone(db, nome))
    _audit(db, request, user, "fallbck_gettone", f"agente «{nome}»")
    r["generato"] = datetime.utcnow().isoformat() + "Z"
    return r


@router.get("/ca", response_class=PlainTextResponse)
async def certificato(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Certificato pubblico della CA del proxy degli agenti (per --ca-cert)."""
    testo = fallbck.certificato_ca(db)
    if not testo:
        raise HTTPException(status_code=404, detail="Certificato della CA non trovato sul server")
    return PlainTextResponse(testo, headers={"Content-Disposition": "attachment; filename=fallbck-ca.crt"})
