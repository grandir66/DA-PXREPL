"""Lettura dell'origine con sudo, dichiarata sull'endpoint (`leggi_con_sudo`).

Riccardo, 28/12/2026: le copie usano gli utenti di backup, non root. Dove le
cartelle hanno permessi propri l'utente non arriva: con questa scelta si entra
sempre con lui, e solo la lettura passa da sudo. Vale per la copia NAS→NAS, il
catalogo, i diritti e la mappa; non per le copie via SMB né per quelle verso S3.
"""

from __future__ import annotations

import shlex

from database import FileEndpoint, FileEndpointType
from services.file_replication.endpoint_crypto import decrypt_password

CHIAVE = "leggi_con_sudo"
_INIZIO = "__DAPX_INIZIO__"
_TIPI = (FileEndpointType.SYNOLOGY, FileEndpointType.QNAP, FileEndpointType.LINUX)


def usa_sudo(source: FileEndpoint) -> bool:
    return (
        source.endpoint_type in _TIPI
        and source.username != "root"
        and bool((source.extra_config or {}).get(CHIAVE))
    )


def con_sudo(source: FileEndpoint, script: str, stdin: str | None = None) -> tuple[str, str | None]:
    """(script, stdin) da mandare al NAS. Senza la scelta tornano com'erano.

    La password va solo nello stdin. Se sudo non la chiede (NOPASSWD) resterebbe
    da leggere allo script, che la userebbe come password del modulo rsync: perciò
    lo script scarta tutto fino alla riga di inizio.
    """
    if not usa_sudo(source):
        return script, stdin
    password = decrypt_password(source.password_enc or "")
    # -k: sudo ignora un'autorizzazione già in memoria, quindi il percorso è sempre lo stesso.
    comando = "sudo -k -S -p ''" if password else "sudo -n"
    dentro = f'while IFS= read -r DAPX_R; do [ "$DAPX_R" = {_INIZIO} ] && break; done; unset DAPX_R; {script}'
    dati = (f"{password}\n" if password else "") + f"{_INIZIO}\n" + (stdin or "")
    return f"{comando} sh -c {shlex.quote(dentro)}", dati
