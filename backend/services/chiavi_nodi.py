"""Identità ssh dei nodi: ricordata al primo contatto, verificata dopo.

Valutazione di sicurezza del 25/11/2026 (A6): le connessioni ssh del prodotto
accettavano qualunque chiave da un host mai visto e non la ricordavano, quindi
chi si metteva al posto di un nodo non veniva notato. Ora la chiave vista la
prima volta si scrive in un file del prodotto, accanto al database; da lì in
poi una chiave diversa fa fallire la connessione (`BadHostKeyException`).

Un nodo reinstallato cambia chiave per davvero: un admin la fa dimenticare con
`POST /api/nodes/{id}/dimentica-chiave-ssh` e il contatto successivo ricorda
quella nuova.

Fuori da qui restano i comandi `ssh` lanciati DAI nodi verso altri nodi
(syncoid, rsync, migrazione), che usano il known_hosts del nodo.
"""

from __future__ import annotations

import logging
import os
import subprocess
import threading

import paramiko

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_DI_SISTEMA = ("~/.ssh/known_hosts", "/etc/ssh/ssh_known_hosts")


def percorso() -> str:
    scelto = os.environ.get("DAPX_KNOWN_HOSTS")
    if scelto:
        return scelto
    from database import DATABASE_PATH
    return os.path.join(os.path.dirname(os.path.abspath(DATABASE_PATH)), "known_hosts_nodi")


def nome_host(hostname: str, port: int = 22) -> str:
    """Il nome con cui paramiko e OpenSSH scrivono un host nel known_hosts."""
    return hostname if int(port or 22) == 22 else f"[{hostname}]:{int(port)}"


def _leggi(file: str) -> paramiko.HostKeys:
    chiavi = paramiko.HostKeys()
    if os.path.exists(file):
        chiavi.load(file)
    return chiavi


def _scrivi(chiavi: paramiko.HostKeys, file: str) -> None:
    provvisorio = f"{file}.tmp"
    chiavi.save(provvisorio)
    os.chmod(provvisorio, 0o600)
    os.replace(provvisorio, file)


class RicordaAlPrimoContatto(paramiko.MissingHostKeyPolicy):
    """Host mai visto: la chiave si ricorda. Host già visto con chiave diversa: no."""

    def missing_host_key(self, client, hostname, key):
        file = percorso()
        with _LOCK:
            chiavi = _leggi(file)
            nota = (chiavi.lookup(hostname) or {}).get(key.get_name())
            if nota is not None and nota != key:
                raise paramiko.BadHostKeyException(hostname, key, nota)
            if nota is None:
                chiavi.add(hostname, key.get_name(), key)
                _scrivi(chiavi, file)
                logger.warning(
                    "Chiave ssh di %s (%s) vista per la prima volta e ricordata in %s",
                    hostname, key.get_name(), file,
                )
        client.get_host_keys().add(hostname, key.get_name(), key)


def prepara(client: paramiko.SSHClient) -> None:
    """Carica le chiavi note (di sistema e del prodotto) e mette la regola sopra."""
    for p in _DI_SISTEMA:
        p = os.path.expanduser(p)
        if os.path.exists(p):
            try:
                client.load_system_host_keys(p)
            except Exception as e:  # noqa: BLE001
                logger.warning("known_hosts %s non letto: %s", p, e)
    file = percorso()
    if os.path.exists(file):
        try:
            client.get_host_keys().update(_leggi(file))
        except Exception as e:  # noqa: BLE001
            logger.warning("known_hosts del prodotto %s non letto: %s", file, e)
    client.set_missing_host_key_policy(RicordaAlPrimoContatto())


def dimentica(hostname: str, port: int = 22) -> bool:
    """Toglie la chiave ricordata di un host (nodo reinstallato). True se c'era."""
    nome = nome_host(hostname, port)
    file = percorso()
    tolta = False
    with _LOCK:
        chiavi = _leggi(file)
        if chiavi.lookup(nome) is not None:
            nuove = paramiko.HostKeys()
            for voce in chiavi._entries:  # paramiko non ha una rimozione pubblica
                if nome not in voce.hostnames:
                    nuove._entries.append(voce)
            _scrivi(nuove, file)
            tolta = True
    # Anche dal known_hosts dell'utente del servizio, dove la scrive ssh.
    try:
        esito = subprocess.run(
            ["ssh-keygen", "-R", nome], capture_output=True, text=True, timeout=10,
        )
        tolta = tolta or (esito.returncode == 0 and "updated" in (esito.stdout + esito.stderr))
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning("ssh-keygen -R %s non riuscito: %s", nome, e)
    return tolta


# ---- ssh lanciato DAI nodi verso altri nodi (migrazione, replica file, btrfs,
# replica nativa). Di serie resta com'era (`StrictHostKeyChecking=no`): cambiare
# la regola su repliche in esercizio senza guardare i nodi può fermarle. Con
# DAPX_SSH_VERIFICA_NODI=1 il nodo ricorda la chiave della destinazione al primo
# contatto (`accept-new`) e da lì in poi rifiuta una chiave diversa. 11/12/2026.

def verifica_fra_nodi() -> bool:
    return os.environ.get("DAPX_SSH_VERIFICA_NODI", "").strip().lower() in ("1", "true", "si", "sì", "yes")


def opz_controllo() -> str:
    return "StrictHostKeyChecking=accept-new" if verifica_fra_nodi() else "StrictHostKeyChecking=no"


def opz_file_noti() -> str:
    return "UserKnownHostsFile=~/.ssh/known_hosts" if verifica_fra_nodi() else "UserKnownHostsFile=/dev/null"
