"""Controllo dei nomi che entrano nei comandi sul PBS e nei file del pacchetto.

Si accetta per elenco di caratteri ammessi (come `argomenti_sicuri`): ciò che non è previsto
è rifiutato. Su ogni valore si usa comunque anche `shlex.quote` quando entra in un comando.
"""
from __future__ import annotations

import re

from fastapi import HTTPException

_CODICE = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}$")
_PC = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,40}$")
_DATASTORE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_VERSIONE = re.compile(r"^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$")


def codice_cliente(valore) -> str:
    """Nome del namespace dei PC (di serie `pc`), minuscolo: diventa anche l'utente PBS.

    Un'installazione di DA-PXREPL è di un cliente solo, con un PBS (Riccardo, 13/12/2026):
    il nome si chiama ancora «codice» nel codice, ma è il namespace dell'installazione.
    """
    v = (valore or "").strip().lower() if isinstance(valore, str) else ""
    if not _CODICE.match(v):
        raise HTTPException(status_code=400, detail="Namespace non valido: lettere minuscole, cifre e trattino, al massimo 31")
    return v


def nome_pc(valore) -> str:
    v = (valore or "").strip() if isinstance(valore, str) else ""
    if not _PC.match(v):
        raise HTTPException(status_code=400, detail="Nome del PC non valido: lettere, cifre, trattino e trattino basso, al massimo 41")
    return v


def datastore(valore) -> str:
    v = (valore or "").strip() if isinstance(valore, str) else ""
    if not _DATASTORE.match(v):
        raise HTTPException(status_code=400, detail="Nome del datastore non valido")
    return v


def versione(valore) -> str:
    v = (valore or "").strip().lstrip("v") if isinstance(valore, str) else ""
    if not _VERSIONE.match(v):
        raise HTTPException(status_code=400, detail="Versione non valida: serve la forma 2.1.0")
    return v


def namespace(codice: str) -> str:
    return codice


def utente_pbs(codice: str) -> str:
    return f"{codice}@pbs"


def gettone(codice: str, pc: str) -> str:
    return f"{utente_pbs(codice)}!{pc}"
