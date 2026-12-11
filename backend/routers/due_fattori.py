"""Rotte della verifica in due passaggi (TOTP): secondo passo del login, profilo, admin.

Montato su ``/api/auth`` in ``main.py``. La logica sta in ``services/due_fattori.py``;
disegno e decisioni di Riccardo (11/12/2026) in
``docs/superpowers/plans/2026-12-11-verifica-in-due-passaggi.md``.

Zona rossa: ogni rotta che accetta un codice passa dal limite per IP del login
(``_login_rate_limit_check``), e ogni codice sbagliato conta lì. Le rotte che
controllano il segreto già salvato (login, disattiva, nuovi codici) passano anche
dal limite per utente (``df.utente_bloccato``), che un login riuscito di un altro
account dallo stesso IP non azzera.
"""

import logging
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database import User, get_db, set_config_value
from routers.auth import (
    TokenConCodiciResponse,
    TokenResponse,
    UserResponse,
    _login_rate_limit_check,
    _login_record_failure,
    emetti_sessione,
    get_current_user,
    log_audit,
    require_admin,
)
from services import due_fattori as df

logger = logging.getLogger(__name__)
router = APIRouter()


class CodiceSfida(BaseModel):
    sfida: str
    codice: str = ""


class SoloSfida(BaseModel):
    sfida: str


class SoloCodice(BaseModel):
    codice: str = ""


class Imposta(BaseModel):
    imposta: bool


class Obbligo(BaseModel):
    valore: str


class ConfigurazioneResponse(BaseModel):
    segreto: str
    uri: str


class StatoResponse(BaseModel):
    attiva: bool
    attivata_il: Optional[datetime] = None
    imposta: bool
    obbligatoria: bool
    codici_rimasti: int


class CodiciResponse(BaseModel):
    codici_recupero: List[str]


def _ip(request: Request) -> Optional[str]:
    return request.client.host if request.client else None


def _sito(request: Request) -> Optional[str]:
    """Indirizzo con cui si è aperta la pagina: nell'app distingue Domarc da DTS."""
    return request.url.hostname


def _gettoni_con_codici(gettoni: TokenResponse, codici: List[str]) -> TokenConCodiciResponse:
    return TokenConCodiciResponse(**gettoni.model_dump(), codici_recupero=codici)


def _segreto_illeggibile(db: Session, request: Request, user: User) -> HTTPException:
    logger.error("Verifica in due passaggi: segreto illeggibile per l'utente %s", user.username)
    log_audit(db, user.id, "login_2fa_failed", "auth", details="Segreto illeggibile",
              ip_address=_ip(request), status="failed")
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Segreto della verifica in due passaggi illeggibile: chiedi all'amministratore di azzerarla",
    )


# ---------------------------------------------------------------- secondo passo del login


def _sfida_valida(db: Session, chiave: str, modo: str):
    """La sfida, se è ancora buona per questo modo e lo stato dell'utente non è cambiato.

    Una sfida «configura» non vale più se intanto l'utente ha acceso la 2FA (chi
    ha solo la password non deve poter sovrascrivere il segreto vero col suo), e
    una sfida «codice» non vale più se intanto è stata spenta o azzerata.
    """
    sfida = df.sfide.prendi(chiave)
    if sfida is None or sfida.modo != modo:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Verifica scaduta: rifai il login")
    user = db.query(User).filter(User.id == sfida.user_id).first()
    attiva = bool(user and user.totp_attiva)
    if not user or not user.is_active or attiva != (modo == df.MODO_CODICE):
        df.sfide.chiudi(chiave)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Verifica scaduta: rifai il login")
    return sfida, user


def _controlla_blocco_utente(user: User) -> None:
    attesa = df.utente_bloccato(user.id)
    if attesa:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Troppi codici sbagliati per questo utente: riprova fra un quarto d'ora",
            headers={"Retry-After": str(attesa)},
        )


def _codice_sbagliato_al_login(db: Session, request: Request, chiave: str, user: User) -> None:
    rimasti = df.sfide.errore(chiave)
    log_audit(db, user.id, "login_2fa_failed", "auth", details="Codice non valido",
              ip_address=_ip(request), status="failed")
    _login_record_failure(_ip(request))
    if rimasti <= 0:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Troppi codici sbagliati: rifai il login"
        )
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Codice non valido",
        headers={"X-Tentativi-Rimasti": str(rimasti)},
    )


@router.post("/login/codice", response_model=TokenResponse)
async def login_codice(body: CodiceSfida, request: Request, db: Session = Depends(get_db)):
    """Secondo passo: codice dell'app o codice di recupero."""
    _login_rate_limit_check(_ip(request))
    sfida, user = _sfida_valida(db, body.sfida, df.MODO_CODICE)
    _controlla_blocco_utente(user)
    try:
        esito = df.verifica_codice_utente(db, user, body.codice)
    except (df.SegretoIlleggibile, df.CifraturaNonDisponibile):
        df.sfide.chiudi(body.sfida)
        raise _segreto_illeggibile(db, request, user) from None
    if esito is None:
        df.segna_errore_utente(user.id)
        _codice_sbagliato_al_login(db, request, body.sfida, user)
    df.sfide.chiudi(body.sfida)
    df.azzera_errori_utente(user.id)
    if esito == "recupero":
        log_audit(db, user.id, "codice_recupero_usato", "auth",
                  details=f"Codici rimasti: {df.codici_rimasti(db, user)}", ip_address=_ip(request))
    return emetti_sessione(db, user, request, sfida.proxmox_ticket, sfida.proxmox_csrf)


@router.post("/login/configura", response_model=ConfigurazioneResponse)
async def login_configura(body: SoloSfida, request: Request, db: Session = Depends(get_db)):
    """Configurazione obbligata: genera il segreto, che resta nella sfida finché non è confermato."""
    _login_rate_limit_check(_ip(request))
    sfida, user = _sfida_valida(db, body.sfida, df.MODO_CONFIGURA)
    if not sfida.segreto_in_attesa:
        sfida.segreto_in_attesa = df.genera_segreto()
    segreto = sfida.segreto_in_attesa
    return ConfigurazioneResponse(segreto=segreto, uri=df.uri_otpauth(segreto, user.username, _sito(request)))


@router.post("/login/configura/conferma", response_model=TokenConCodiciResponse)
async def login_configura_conferma(body: CodiceSfida, request: Request, db: Session = Depends(get_db)):
    """Codice giusto: salva il segreto cifrato, accende la 2FA, entra e mostra i codici di recupero."""
    _login_rate_limit_check(_ip(request))
    sfida, user = _sfida_valida(db, body.sfida, df.MODO_CONFIGURA)
    if not sfida.segreto_in_attesa:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Configurazione scaduta: ricomincia")
    passo = df.verifica_codice(sfida.segreto_in_attesa, body.codice)
    if passo is None:
        _codice_sbagliato_al_login(db, request, body.sfida, user)
    try:
        codici = df.accendi(db, user, sfida.segreto_in_attesa, passo)
    except df.CifraturaNonDisponibile:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Cifratura non disponibile: verifica in due passaggi non attivata",
        ) from None
    df.sfide.chiudi(body.sfida)
    log_audit(db, user.id, "2fa_attivata", "auth", details="Al login, per obbligo", ip_address=_ip(request))
    gettoni = emetti_sessione(db, user, request, sfida.proxmox_ticket, sfida.proxmox_csrf)
    return _gettoni_con_codici(gettoni, codici)


# ---------------------------------------------------------------- profilo


def _codice_dal_profilo(db: Session, request: Request, user: User, codice: str) -> str:
    _controlla_blocco_utente(user)
    try:
        esito = df.verifica_codice_utente(db, user, codice)
    except (df.SegretoIlleggibile, df.CifraturaNonDisponibile):
        raise _segreto_illeggibile(db, request, user) from None
    if esito is None:
        df.segna_errore_utente(user.id)
        _login_record_failure(_ip(request))
        log_audit(db, user.id, "2fa_codice_errato", "auth", details="Dal profilo",
                  ip_address=_ip(request), status="failed")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Codice non valido")
    df.azzera_errori_utente(user.id)
    return esito


@router.get("/me/2fa", response_model=StatoResponse)
async def stato(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return StatoResponse(
        attiva=bool(user.totp_attiva),
        attivata_il=user.totp_attivata_il,
        imposta=bool(user.totp_imposta),
        obbligatoria=df.obbligata(db, user),
        codici_rimasti=df.codici_rimasti(db, user) if user.totp_attiva else 0,
    )


@router.post("/me/2fa/configura", response_model=ConfigurazioneResponse)
async def profilo_configura(request: Request, user: User = Depends(get_current_user)):
    """Propone un segreto nuovo; vale 10 minuti, finché non si conferma con un codice."""
    if user.totp_attiva:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="La verifica in due passaggi è già attiva")
    segreto = df.genera_segreto()
    df.apri_attesa_profilo(user.id, segreto)
    return ConfigurazioneResponse(segreto=segreto, uri=df.uri_otpauth(segreto, user.username, _sito(request)))


@router.post("/me/2fa/conferma", response_model=TokenConCodiciResponse)
async def profilo_conferma(
    body: SoloCodice, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """Accende la 2FA; le altre sessioni si chiudono e questa riceve gettoni nuovi."""
    _login_rate_limit_check(_ip(request))
    if user.totp_attiva:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="La verifica in due passaggi è già attiva")
    chiave = str(user.id)
    attesa = df.attese_profilo.prendi(chiave)
    if attesa is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Configurazione scaduta: ricomincia")
    passo = df.verifica_codice(attesa.segreto_in_attesa, body.codice)
    if passo is None:
        rimasti = df.attese_profilo.errore(chiave)
        _login_record_failure(_ip(request))
        if rimasti <= 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Troppi codici sbagliati: ricomincia")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Codice non valido",
            headers={"X-Tentativi-Rimasti": str(rimasti)},
        )
    try:
        codici = df.accendi(db, user, attesa.segreto_in_attesa, passo)
    except df.CifraturaNonDisponibile:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Cifratura non disponibile: verifica in due passaggi non attivata",
        ) from None
    df.attese_profilo.chiudi(chiave)
    log_audit(db, user.id, "2fa_attivata", "auth", details="Dal profilo", ip_address=_ip(request))
    gettoni = emetti_sessione(db, user, request, azione_audit="sessione_nuova_2fa")
    return _gettoni_con_codici(gettoni, codici)


@router.post("/me/2fa/disattiva", response_model=TokenResponse)
async def profilo_disattiva(
    body: SoloCodice, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """Spegne la 2FA col codice attuale; rifiutata se è imposta (admin o obbligo generale)."""
    _login_rate_limit_check(_ip(request))
    if not user.totp_attiva:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="La verifica in due passaggi non è attiva")
    if df.obbligata(db, user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Verifica in due passaggi obbligatoria: non la puoi spegnere",
        )
    _codice_dal_profilo(db, request, user, body.codice)
    df.azzera(db, user)
    log_audit(db, user.id, "2fa_disattivata", "auth", details="Dal profilo", ip_address=_ip(request))
    return emetti_sessione(db, user, request, azione_audit="sessione_nuova_2fa")


@router.post("/me/2fa/codici-recupero", response_model=CodiciResponse)
async def profilo_codici(
    body: SoloCodice, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """Dieci codici nuovi; quelli di prima non valgono più."""
    _login_rate_limit_check(_ip(request))
    if not user.totp_attiva:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="La verifica in due passaggi non è attiva")
    _codice_dal_profilo(db, request, user, body.codice)
    codici = df.sostituisci_codici_recupero(db, user)
    log_audit(db, user.id, "codici_recupero_rigenerati", "auth", ip_address=_ip(request))
    return CodiciResponse(codici_recupero=codici)


# ---------------------------------------------------------------- admin


def _utente(db: Session, user_id: int) -> User:
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="Utente non trovato")
    return target


@router.put("/users/{user_id}/2fa", response_model=UserResponse)
async def imponi(
    user_id: int, body: Imposta, request: Request,
    admin: User = Depends(require_admin), db: Session = Depends(get_db),
):
    """Impone la 2FA a un utente (la configura al prossimo accesso) o toglie l'obbligo."""
    target = _utente(db, user_id)
    target.totp_imposta = body.imposta
    if body.imposta and not target.totp_attiva:
        # Le sessioni aperte con la sola password non valgono più (11/12/2026).
        df.revoca_sessioni(db, target)
    log_audit(db, admin.id, "2fa_imposta" if body.imposta else "2fa_obbligo_tolto", "user",
              resource_id=target.id, details=f"Utente: {target.username}", ip_address=_ip(request))
    db.refresh(target)
    return target


@router.post("/users/{user_id}/2fa/azzera")
async def azzera_utente(
    user_id: int, request: Request,
    admin: User = Depends(require_admin), db: Session = Depends(get_db),
):
    """Toglie segreto e codici a un altro utente e chiude le sue sessioni."""
    if user_id == admin.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Per la tua verifica in due passaggi usa il profilo",
        )
    target = _utente(db, user_id)
    df.azzera(db, target)
    log_audit(db, admin.id, "2fa_azzerata", "user", resource_id=target.id,
              details=f"Azzerata da {admin.username} per {target.username}", ip_address=_ip(request))
    return {"message": "Verifica in due passaggi azzerata"}


@router.get("/2fa/obbligo")
async def leggi_obbligo(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    return {"valore": df.leggi_obbligo(db)}


@router.put("/2fa/obbligo")
async def scrivi_obbligo(
    body: Obbligo, request: Request,
    admin: User = Depends(require_admin), db: Session = Depends(get_db),
):
    if body.valore not in df.VALORI_OBBLIGO:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Valore non valido per l'obbligo della verifica in due passaggi",
        )
    set_config_value(db, df.CHIAVE_OBBLIGO, body.valore)
    # Chi ora è obbligato e non ha ancora l'autenticatore perde le sessioni
    # aperte con la sola password (11/12/2026): al rientro lo configura.
    from database import User as _User
    for u in db.query(_User).filter(_User.is_active == True).all():  # noqa: E712
        if not u.totp_attiva and df.obbligata(db, u):
            df.revoca_sessioni(db, u)
    log_audit(db, admin.id, "2fa_obbligo_generale", "settings", details=f"Valore: {body.valore}",
              ip_address=_ip(request))
    return {"valore": body.valore}
