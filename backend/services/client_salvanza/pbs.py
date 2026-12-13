"""Operazioni sul nodo PBS per i client Salvanza: namespace, utente, permessi, gettoni, chiave.

Passa dall'accesso che DA-PXREPL ha già sul PBS (ssh, o locale se il prodotto gira sul PBS),
lo stesso di `pbs_raccolta`. Ogni valore variabile è controllato in `nomi` e citato con
`shlex.quote`. Ogni comando stampa alla fine una riga JSON che si legge qui.

Trappole viste sul PBS-DA il 13/12/2026:
- `proxmox-backup-debug api create …/namespace` crea il namespace e poi esce con 101 nel
  mostrare la risposta: l'esito non vale, si rilegge sempre l'elenco dei namespace;
- su PBS un gettone ha permessi suoi: il ruolo va dato al gettone oltre che all'utente;
- `proxmox-backup-manager` non ha comandi per i namespace;
- `user generate-token` non accetta `--output-format` e stampa «Result: {…}» su più righe.

Lo stdout di questi comandi può contenere il segreto di un gettone o la chiave di un cliente:
non si scrive mai nei log.
"""
from __future__ import annotations

import json
import logging
import re
import shlex
from typing import Any, Dict, Optional, Tuple

from services.client_salvanza import nomi

logger = logging.getLogger(__name__)

RUOLO = "DatastoreBackup"
_FINE = "DAPX-ESITO:"


class ErrorePBS(Exception):
    """Un passo sul PBS non è riuscito: il messaggio dice quale, mai un segreto."""


def _q(v: str) -> str:
    return shlex.quote(v)


def _controllo_ns(ds: str, ns: str) -> str:
    """Comando shell che riesce se il namespace esiste (rileggendo l'elenco)."""
    py = ("import sys,json; d=json.load(sys.stdin); "
          f"sys.exit(0 if any(x.get('ns')=={ns!r} for x in d) else 1)")
    return (f"proxmox-backup-debug api get /admin/datastore/{_q(ds)}/namespace --output-format json"
            f" | python3 -c {_q(py)}")


def comando_cliente(ds: str, codice: str, nome: str) -> str:
    """Crea (o ritrova) namespace e utente del cliente, dà il permesso, crea la chiave.

    Stampa in fondo `DAPX-ESITO:{"chiave": {...}, "impronta_cert": "..."}`.
    """
    ds, codice = nomi.datastore(ds), nomi.codice_cliente(codice)
    ns = nomi.namespace(codice)
    utente = nomi.utente_pbs(codice)
    commento = f"Client Salvanza del cliente {codice}, creato da DA-PXREPL"
    percorso = f"/datastore/{ds}/{ns}"
    py_utente = ("import sys,json; d=json.load(sys.stdin); "
                 f"sys.exit(0 if any(x.get('userid')=={utente!r} for x in d) else 1)")
    py_fine = (
        "import sys,json,re; k=json.load(open(sys.argv[1])); "
        "c=open(sys.argv[2]).read(); m=re.search(r'Fingerprint \\(sha256\\):\\s*(\\S+)', c); "
        f"print({_FINE!r}+json.dumps({{'chiave':k,'impronta_cert':m.group(1) if m else None}}))"
    )
    righe = [
        "set -e",
        "T=$(mktemp -d); trap 'rm -rf \"$T\"' EXIT",
        f"{_controllo_ns(ds, 'clienti')} || {{ proxmox-backup-debug api create /admin/datastore/{_q(ds)}/namespace --name clienti >/dev/null 2>&1 || true; }}",
        f"{_controllo_ns(ds, 'clienti')} || {{ echo 'namespace clienti non creato' >&2; exit 2; }}",
        f"{_controllo_ns(ds, ns)} || {{ proxmox-backup-debug api create /admin/datastore/{_q(ds)}/namespace --parent clienti --name {_q(codice)} >/dev/null 2>&1 || true; }}",
        f"{_controllo_ns(ds, ns)} || {{ echo 'namespace del cliente non creato' >&2; exit 3; }}",
        f"proxmox-backup-manager user list --output-format json | python3 -c {_q(py_utente)}"
        f" || proxmox-backup-manager user create {_q(utente)} --comment {_q(commento)} >/dev/null",
        f"proxmox-backup-manager acl update {_q(percorso)} {RUOLO} --auth-id {_q(utente)}",
        "proxmox-backup-client key create \"$T/chiave.json\" --kdf none >/dev/null",
        "proxmox-backup-manager cert info > \"$T/cert.txt\"",
        f"python3 -c {_q(py_fine)} \"$T/chiave.json\" \"$T/cert.txt\"",
    ]
    return "\n".join(righe)


def comando_pc(ds: str, codice: str, pc: str) -> str:
    """Crea il gettone del PC e gli dà il permesso; se il permesso fallisce toglie il gettone.

    Stampa in fondo `DAPX-ESITO:{"tokenid": "...", "value": "<segreto>", "impronta_cert": "..."}`.
    """
    ds, codice, pc = nomi.datastore(ds), nomi.codice_cliente(codice), nomi.nome_pc(pc)
    utente = nomi.utente_pbs(codice)
    gettone = nomi.gettone(codice, pc)
    percorso = f"/datastore/{ds}/{nomi.namespace(codice)}"
    py_fine = (
        "import sys,json,re; t=open(sys.argv[1]).read(); g=json.loads(t[t.index('{'):]); "
        "c=open(sys.argv[2]).read(); m=re.search(r'Fingerprint \\(sha256\\):\\s*(\\S+)', c); "
        f"print({_FINE!r}+json.dumps({{'tokenid':g.get('tokenid'),'value':g.get('value'),"
        "'impronta_cert':m.group(1) if m else None}))"
    )
    righe = [
        "set -e",
        "T=$(mktemp -d); trap 'rm -rf \"$T\"' EXIT",
        f"proxmox-backup-manager user generate-token {_q(utente)} {_q(pc)} > \"$T/g.json\"",
        f"proxmox-backup-manager acl update {_q(percorso)} {RUOLO} --auth-id {_q(gettone)}"
        f" || {{ proxmox-backup-manager user delete-token {_q(utente)} {_q(pc)} >/dev/null 2>&1; echo 'permesso del gettone non dato' >&2; exit 4; }}",
        "proxmox-backup-manager cert info > \"$T/cert.txt\"",
        f"python3 -c {_q(py_fine)} \"$T/g.json\" \"$T/cert.txt\"",
    ]
    return "\n".join(righe)


def comando_revoca(ds: str, codice: str, pc: str) -> str:
    """Toglie permesso e gettone del PC. Un gettone già assente non è un errore."""
    ds, codice, pc = nomi.datastore(ds), nomi.codice_cliente(codice), nomi.nome_pc(pc)
    utente = nomi.utente_pbs(codice)
    gettone = nomi.gettone(codice, pc)
    percorso = f"/datastore/{ds}/{nomi.namespace(codice)}"
    py_c = ("import sys,json; d=json.load(sys.stdin); "
            f"sys.exit(0 if any(x.get('tokenid')=={gettone!r} for x in d) else 1)")
    elenco = f"proxmox-backup-manager user list-tokens {_q(utente)} --output-format json"
    return "\n".join([
        f"proxmox-backup-manager acl update {_q(percorso)} {RUOLO} --auth-id {_q(gettone)} --delete >/dev/null 2>&1 || true",
        f"if {elenco} | python3 -c {_q(py_c)}; then proxmox-backup-manager user delete-token {_q(utente)} {_q(pc)}; fi",
        f"if {elenco} | python3 -c {_q(py_c)}; then echo 'gettone ancora presente' >&2; exit 5; fi",
        f"echo {_q(_FINE + '{}')}",
    ])


def leggi_esito(stdout: str) -> Dict[str, Any]:
    """Prende la riga `DAPX-ESITO:` dallo stdout. Errore se manca o non è JSON."""
    for riga in reversed((stdout or "").splitlines()):
        if riga.startswith(_FINE):
            try:
                return json.loads(riga[len(_FINE):])
            except ValueError as e:
                raise ErrorePBS("risposta del PBS non leggibile") from e
    raise ErrorePBS("il PBS non ha dato l'esito atteso")


_RIGA_SICURA = re.compile(r"^[A-Za-z0-9 _.,:'/()-]{1,200}$")


def _errore_leggibile(err: str) -> str:
    """Solo l'ultima riga d'errore, e solo se fatta di caratteri innocui (mai segreti)."""
    righe = [r.strip() for r in (err or "").splitlines() if r.strip()]
    ultima = righe[-1] if righe else ""
    return ultima if _RIGA_SICURA.match(ultima) else "errore sul PBS"


async def esegui(node, comando: str, passo: str, timeout: int = 120) -> Dict[str, Any]:
    """Esegue il comando sul nodo PBS e restituisce l'esito; ErrorePBS col nome del passo."""
    from services.pbs_raccolta import _esegui  # noqa: PLC0415
    ok, out, err = await _esegui(node, comando, timeout=timeout)
    if not ok:
        motivo = _errore_leggibile(err)
        logger.warning("client_salvanza: passo «%s» non riuscito sul nodo %s: %s", passo, node.name, motivo)
        raise ErrorePBS(f"{passo}: {motivo}")
    return leggi_esito(out)


async def crea_cliente(node, ds: str, codice: str, nome: str) -> Tuple[Dict[str, Any], Optional[str]]:
    """(chiave come dict, impronta del certificato del PBS)."""
    esito = await esegui(node, comando_cliente(ds, codice, nome), "preparazione del cliente sul PBS")
    chiave = esito.get("chiave")
    if not isinstance(chiave, dict) or not chiave.get("data"):
        raise ErrorePBS("preparazione del cliente sul PBS: chiave non creata")
    return chiave, esito.get("impronta_cert")


async def crea_pc(node, ds: str, codice: str, pc: str) -> Tuple[str, str, Optional[str]]:
    """(id del gettone, segreto, impronta del certificato). Il segreto non va salvato."""
    esito = await esegui(node, comando_pc(ds, codice, pc), "gettone del PC sul PBS")
    if not esito.get("tokenid") or not esito.get("value"):
        raise ErrorePBS("gettone del PC sul PBS: gettone non creato")
    return esito["tokenid"], esito["value"], esito.get("impronta_cert")


async def revoca_pc(node, ds: str, codice: str, pc: str) -> None:
    await esegui(node, comando_revoca(ds, codice, pc), "revoca del gettone sul PBS")
