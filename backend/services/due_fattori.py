"""Verifica in due passaggi (TOTP, RFC 6238) per entrare nell'interfaccia.

Dal 11/12/2026, richiesta di Riccardo: «evitare di far accedere all'interfaccia
solo con la password di utenti: un'opzione abilitabile utente per utente».
Disegno e decisioni: docs/superpowers/plans/2026-12-11-verifica-in-due-passaggi.md.

Zona rossa (autenticazione e segreti). Regole che questo modulo tiene:
- il segreto TOTP sta nel database solo cifrato; se la cifratura non riesce non
  si salva niente (``services/secrets.encrypt_secret`` invece ripiega sul testo in
  chiaro, scelta voluta per SMTP e webhook ma non per questo);
- segreto, indirizzo ``otpauth://``, codici di recupero e sfide non vanno mai nei log;
- la «sfida» del secondo passo è una stringa casuale tenuta in memoria, non un JWT:
  così non vale come gettone da nessun'altra parte (il download dei backup di
  configurazione accetta qualsiasi JWT che porti ``sub``);
- calcolo TOTP con la libreria standard: nessuna dipendenza nuova da installare
  sulle appliance.

Le sfide stanno in memoria: va bene perché il servizio gira con un solo processo
(``--workers 1``). Un riavvio le perde e l'utente rifà il login.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import secrets
import struct
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Optional
from urllib.parse import quote

from database import CodiceRecupero2FA, UserSession, get_config_value
from services.secrets import decrypt_secret, encrypt_secret, is_encrypted

logger = logging.getLogger(__name__)

PASSO_SECONDI = 30
CIFRE = 6
FINESTRA_PASSI = 1  # ±30 secondi di tolleranza sull'orologio
EMITTENTE = "DA-PXREPL"

DURATA_SFIDA = 300  # secondi per scrivere il codice dopo la password
TENTATIVI_SFIDA = 5
DURATA_ATTESA_PROFILO = 600  # secondi per confermare la configurazione dal profilo
TENTATIVI_ATTESA_PROFILO = 5
MASSIMO_SFIDE = 2000  # tetto della memoria, contro chi riempie di login

NUMERO_CODICI_RECUPERO = 10
_ALFABETO_RECUPERO = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # senza 0, O, 1, I

CHIAVE_OBBLIGO = "auth_2fa_obbligo"
OBBLIGO_NESSUNO = "nessuno"
OBBLIGO_ADMIN_OPERATOR = "admin_operator"
OBBLIGO_TUTTI = "tutti"
VALORI_OBBLIGO = (OBBLIGO_NESSUNO, OBBLIGO_ADMIN_OPERATOR, OBBLIGO_TUTTI)

MODO_CODICE = "codice"
MODO_CONFIGURA = "configura"


class CifraturaNonDisponibile(Exception):
    """La cifratura del segreto non è riuscita: il segreto non va salvato."""


class SegretoIlleggibile(Exception):
    """Il segreto nel database non si decifra (chiave cambiata o valore rovinato)."""


# Limite per utente sui codici sbagliati (3.44.0, dopo la revisione): il limite
# per IP del login si azzera con un login riuscito qualsiasi dallo stesso IP,
# quindi da solo non mette un tetto ai tentativi sul codice di un utente.
LIMITE_ERRORI_UTENTE = 10
FINESTRA_ERRORI_UTENTE = 900  # secondi
_errori_utente: dict[int, list[float]] = {}


def _errori_recenti(user_id: int) -> list[float]:
    adesso = _adesso()
    recenti = [t for t in _errori_utente.get(user_id, []) if adesso - t < FINESTRA_ERRORI_UTENTE]
    if recenti:
        _errori_utente[user_id] = recenti
    else:
        _errori_utente.pop(user_id, None)
    return recenti


def utente_bloccato(user_id: int) -> int:
    """Secondi di attesa se l'utente ha troppi codici sbagliati recenti, altrimenti 0."""
    recenti = _errori_recenti(user_id)
    if len(recenti) < LIMITE_ERRORI_UTENTE:
        return 0
    return max(1, int(min(recenti) + FINESTRA_ERRORI_UTENTE - _adesso()))


def segna_errore_utente(user_id: int) -> None:
    _errori_recenti(user_id)
    _errori_utente.setdefault(user_id, []).append(_adesso())


def azzera_errori_utente(user_id: int) -> None:
    _errori_utente.pop(user_id, None)


def _adesso() -> float:
    """Ora corrente in secondi; le prove la sostituiscono."""
    return time.time()


# ---------------------------------------------------------------- TOTP


def genera_segreto() -> str:
    """160 bit casuali in base32 (32 caratteri, senza '=')."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _chiave(segreto: str) -> bytes:
    pulito = segreto.replace(" ", "").upper()
    return base64.b32decode(pulito + "=" * (-len(pulito) % 8))


def passo_corrente(ora: Optional[float] = None) -> int:
    return int((_adesso() if ora is None else ora) // PASSO_SECONDI)


def codice_al_passo(segreto: str, passo: int, cifre: int = CIFRE) -> str:
    """HOTP sul numero del passo (RFC 4226 / 6238, SHA-1)."""
    digest = hmac.new(_chiave(segreto), struct.pack(">Q", passo), hashlib.sha1).digest()
    inizio = digest[-1] & 0x0F
    numero = (struct.unpack(">I", digest[inizio:inizio + 4])[0] & 0x7FFFFFFF) % (10 ** cifre)
    return str(numero).zfill(cifre)


def _normalizza_totp(codice: Optional[str]) -> Optional[str]:
    if not isinstance(codice, str):
        return None
    pulito = codice.replace(" ", "").replace("-", "")
    if len(pulito) != CIFRE or not pulito.isdigit():
        return None
    return pulito


def verifica_codice(
    segreto: str, codice: Optional[str], ultimo_passo: Optional[int] = None
) -> Optional[int]:
    """Restituisce il passo del codice se è giusto e non già usato, altrimenti None."""
    pulito = _normalizza_totp(codice)
    if pulito is None:
        return None
    attuale = passo_corrente()
    for delta in [0] + [d for k in range(1, FINESTRA_PASSI + 1) for d in (-k, k)]:
        passo = attuale + delta
        if ultimo_passo is not None and passo <= ultimo_passo:
            continue
        if hmac.compare_digest(codice_al_passo(segreto, passo), pulito):
            return passo
    return None


def uri_otpauth(segreto: str, utente: str, sito: Optional[str]) -> str:
    """Indirizzo da mettere nel codice QR. Il sito distingue Domarc da DTS nell'app."""
    account = f"{utente}@{sito}" if sito else utente
    etichetta = f"{quote(EMITTENTE)}:{quote(account, safe='')}"
    return (
        f"otpauth://totp/{etichetta}?secret={segreto}&issuer={quote(EMITTENTE)}"
        f"&algorithm=SHA1&digits={CIFRE}&period={PASSO_SECONDI}"
    )


# ---------------------------------------------------------------- segreto


def cifra_segreto(segreto: str) -> str:
    valore = encrypt_secret(segreto)
    if not is_encrypted(valore):
        logger.error("Verifica in due passaggi: cifratura non disponibile, segreto non salvato")
        raise CifraturaNonDisponibile()
    return valore


def decifra_segreto(valore: Optional[str]) -> str:
    if not is_encrypted(valore):
        raise SegretoIlleggibile()
    try:
        chiaro = decrypt_secret(valore)
    except Exception:  # noqa: BLE001 — chiave assente o altro: è comunque illeggibile
        raise SegretoIlleggibile() from None
    # decrypt_secret restituisce il valore com'è se non lo decifra
    if not chiaro or is_encrypted(chiaro):
        raise SegretoIlleggibile()
    return chiaro


# ---------------------------------------------------------------- codici di recupero


def _chiave_impronte() -> bytes:
    segreto = os.environ.get("DAPX_SECRET_KEY") or os.environ.get("SANOID_MANAGER_SECRET_KEY")
    if not segreto:
        raise CifraturaNonDisponibile()
    return segreto.encode()


def normalizza_codice_recupero(codice: Optional[str]) -> Optional[str]:
    if not isinstance(codice, str):
        return None
    pulito = codice.replace("-", "").replace(" ", "").upper()
    if len(pulito) != 8 or any(c not in _ALFABETO_RECUPERO for c in pulito):
        return None
    return pulito


def sembra_codice_recupero(codice: Optional[str]) -> bool:
    return normalizza_codice_recupero(codice) is not None


def impronta_codice_recupero(codice: str) -> str:
    pulito = normalizza_codice_recupero(codice) or ""
    return hmac.new(_chiave_impronte(), f"dapx-2fa-recupero:{pulito}".encode(), hashlib.sha256).hexdigest()


def genera_codici_recupero(numero: int = NUMERO_CODICI_RECUPERO) -> list[str]:
    codici = []
    for _ in range(numero):
        c = "".join(secrets.choice(_ALFABETO_RECUPERO) for _ in range(8))
        codici.append(f"{c[:4]}-{c[4:]}")
    return codici


def sostituisci_codici_recupero(db, user) -> list[str]:
    """Toglie i codici di prima e ne crea di nuovi. Il commit lo fa chi chiama."""
    db.query(CodiceRecupero2FA).filter(CodiceRecupero2FA.user_id == user.id).delete()
    codici = genera_codici_recupero()
    for c in codici:
        db.add(CodiceRecupero2FA(user_id=user.id, impronta=impronta_codice_recupero(c)))
    return codici


def usa_codice_recupero(db, user, codice: str) -> bool:
    """Segna usato il codice se è valido e non ancora usato. Il commit lo fa chi chiama."""
    if not sembra_codice_recupero(codice):
        return False
    riga = (
        db.query(CodiceRecupero2FA)
        .filter(
            CodiceRecupero2FA.user_id == user.id,
            CodiceRecupero2FA.impronta == impronta_codice_recupero(codice),
            CodiceRecupero2FA.usato_il.is_(None),
        )
        .first()
    )
    if not riga:
        return False
    riga.usato_il = datetime.utcnow()
    db.flush()
    return True


def codici_rimasti(db, user) -> int:
    return (
        db.query(CodiceRecupero2FA)
        .filter(CodiceRecupero2FA.user_id == user.id, CodiceRecupero2FA.usato_il.is_(None))
        .count()
    )


# ---------------------------------------------------------------- stato dell'utente


def verifica_codice_utente(db, user, codice: Optional[str]) -> Optional[str]:
    """Codice dell'app o di recupero per un utente con la 2FA attiva.

    Restituisce ``"totp"`` o ``"recupero"`` se è giusto, None se no.
    Solleva SegretoIlleggibile se il segreto non si decifra.
    """
    if sembra_codice_recupero(codice):
        return "recupero" if usa_codice_recupero(db, user, codice) else None
    segreto = decifra_segreto(user.totp_segreto)
    passo = verifica_codice(segreto, codice, user.totp_ultimo_passo)
    if passo is None:
        return None
    user.totp_ultimo_passo = passo
    return "totp"


def accendi(db, user, segreto: str, passo: int) -> list[str]:
    """Salva il segreto cifrato, accende la 2FA, crea i codici, chiude le sessioni.

    Solleva CifraturaNonDisponibile prima di toccare l'utente. Il commit lo fa chi chiama.
    """
    cifrato = cifra_segreto(segreto)
    user.totp_segreto = cifrato
    user.totp_attiva = True
    user.totp_attivata_il = datetime.utcnow()
    user.totp_ultimo_passo = passo
    codici = sostituisci_codici_recupero(db, user)
    revoca_sessioni(db, user)
    return codici


def azzera(db, user) -> None:
    """Toglie segreto e codici, chiude le sessioni. L'obbligo imposto resta. Commit a chi chiama."""
    user.totp_segreto = None
    user.totp_attiva = False
    user.totp_attivata_il = None
    user.totp_ultimo_passo = None
    db.query(CodiceRecupero2FA).filter(CodiceRecupero2FA.user_id == user.id).delete()
    revoca_sessioni(db, user)


def revoca_sessioni(db, user) -> None:
    """I gettoni emessi finora non valgono più (anche quelli di rinnovo)."""
    user.versione_token = (user.versione_token or 0) + 1
    db.query(UserSession).filter(
        UserSession.user_id == user.id, UserSession.is_active == True  # noqa: E712
    ).update({"is_active": False})


def gettone_revocato(user, payload: dict) -> bool:
    """Vero se il gettone è stato emesso prima dell'ultima revoca dell'utente.

    I gettoni di prima della 3.44.0 non portano ``ver``: valgono come versione 0,
    quindi l'aggiornamento non butta fuori nessuno.
    """
    try:
        versione = int(payload.get("ver", 0) or 0)
    except (TypeError, ValueError):
        return True
    return versione != (user.versione_token or 0)


def leggi_obbligo(db) -> str:
    valore = get_config_value(db, CHIAVE_OBBLIGO, OBBLIGO_NESSUNO)
    if valore in VALORI_OBBLIGO:
        return valore
    # Un obbligo in più non chiude fuori nessuno (si configura al login), uno in meno sì.
    logger.warning("Valore sconosciuto per %s: vale come «%s»", CHIAVE_OBBLIGO, OBBLIGO_TUTTI)
    return OBBLIGO_TUTTI


def obbligata(db, user) -> bool:
    if user.totp_imposta:
        return True
    obbligo = leggi_obbligo(db)
    if obbligo == OBBLIGO_TUTTI:
        return True
    return obbligo == OBBLIGO_ADMIN_OPERATOR and user.role in ("admin", "operator")


def passo_successivo(db, user) -> Optional[str]:
    """Cosa chiedere dopo la password: None (si entra), «codice» o «configura»."""
    if user.totp_attiva:
        return MODO_CODICE
    if obbligata(db, user):
        return MODO_CONFIGURA
    return None


# ---------------------------------------------------------------- sfide in memoria


@dataclass
class Sfida:
    user_id: int
    modo: str
    scade: float
    tentativi_rimasti: int
    proxmox_ticket: Optional[str] = None
    proxmox_csrf: Optional[str] = None
    segreto_in_attesa: Optional[str] = None


class _Sfide:
    """Sfide del secondo passo del login, per chiave casuale."""

    def __init__(self, durata: int, tentativi: int):
        self._durata = durata
        self._tentativi = tentativi
        self._dati: dict[str, Sfida] = {}
        self._lock = threading.Lock()

    def _pulisci(self, ora: float) -> None:
        for chiave in [k for k, s in self._dati.items() if s.scade <= ora]:
            del self._dati[chiave]
        while len(self._dati) >= MASSIMO_SFIDE:
            piu_vecchia = min(self._dati, key=lambda k: self._dati[k].scade)
            del self._dati[piu_vecchia]

    def crea(self, user_id: int, modo: str, **extra) -> str:
        chiave = secrets.token_urlsafe(32)
        with self._lock:
            ora = _adesso()
            self._pulisci(ora)
            self._dati[chiave] = Sfida(
                user_id=user_id, modo=modo, scade=ora + self._durata,
                tentativi_rimasti=self._tentativi, **extra,
            )
        return chiave

    def prendi(self, chiave: Optional[str]) -> Optional[Sfida]:
        if not chiave:
            return None
        with self._lock:
            sfida = self._dati.get(chiave)
            if sfida is None:
                return None
            if sfida.scade <= _adesso():
                del self._dati[chiave]
                return None
            return sfida

    def metti(self, chiave: str, user_id: int, modo: str, **extra) -> None:
        """Come crea, ma con una chiave scelta (sostituisce quella che c'era)."""
        with self._lock:
            ora = _adesso()
            self._pulisci(ora)
            self._dati[chiave] = Sfida(
                user_id=user_id, modo=modo, scade=ora + self._durata,
                tentativi_rimasti=self._tentativi, **extra,
            )

    def errore(self, chiave: str) -> int:
        """Conta un codice sbagliato; a zero la sfida muore. Restituisce i tentativi rimasti."""
        with self._lock:
            sfida = self._dati.get(chiave)
            if sfida is None:
                return 0
            sfida.tentativi_rimasti -= 1
            if sfida.tentativi_rimasti <= 0:
                del self._dati[chiave]
                return 0
            return sfida.tentativi_rimasti

    def chiudi(self, chiave: str) -> None:
        with self._lock:
            self._dati.pop(chiave, None)

    def svuota(self) -> None:
        with self._lock:
            self._dati.clear()


# Login: chiave casuale → sfida. Profilo: id dell'utente (in testo) → segreto in attesa.
sfide = _Sfide(DURATA_SFIDA, TENTATIVI_SFIDA)
attese_profilo = _Sfide(DURATA_ATTESA_PROFILO, TENTATIVI_ATTESA_PROFILO)


def apri_attesa_profilo(user_id: int, segreto: str) -> None:
    """Il segreto proposto dal profilo aspetta la conferma, una sola attesa per utente."""
    attese_profilo.metti(str(user_id), user_id, MODO_CONFIGURA, segreto_in_attesa=segreto)
