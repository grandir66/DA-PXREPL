"""Cifratura con password dell'export della configurazione.

Rilievo del 11/12/2026: l'export è un archivio con database, chiavi ssh private
e il file di configurazione (che contiene `DAPX_SECRET_KEY`, la chiave dei
segreti del database). Con una password l'archivio esce cifrato: chiave ricavata
dalla password con scrypt, contenuto cifrato e autenticato con Fernet.
Formato: MAGIA (8 byte) + sale (16 byte) + gettone Fernet.
"""

from __future__ import annotations

import base64
import os

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

MAGIA = b"DAPXENC1"
LUNGHEZZA_MINIMA = 10


class PasswordSbagliata(Exception):
    pass


def _chiave(password: str, sale: bytes) -> bytes:
    kdf = Scrypt(salt=sale, length=32, n=2 ** 15, r=8, p=1)
    return base64.urlsafe_b64encode(kdf.derive(password.encode("utf-8")))


def e_cifrato(dati: bytes) -> bool:
    return dati[: len(MAGIA)] == MAGIA


def cifra(dati: bytes, password: str) -> bytes:
    sale = os.urandom(16)
    return MAGIA + sale + Fernet(_chiave(password, sale)).encrypt(dati)


def decifra(dati: bytes, password: str) -> bytes:
    n = len(MAGIA)
    sale, gettone = dati[n:n + 16], dati[n + 16:]
    try:
        return Fernet(_chiave(password, sale)).decrypt(gettone)
    except InvalidToken as e:
        raise PasswordSbagliata() from e
