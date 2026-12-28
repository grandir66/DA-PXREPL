"""Controllo dei valori che arrivano da fuori prima di metterli in un comando ssh.

Rilievo A1 della valutazione di sicurezza del 25/11/2026: più rotte per
«operator» componevano una riga di comando (`zfs rollback`, `zfs destroy`,
`qmrestore`, `pvesh delete`) con un testo scelto dall'utente; un nome con `;`
aggiungeva un secondo comando, eseguito da root sul nodo.

Ogni funzione restituisce il valore se è nella forma attesa, altrimenti
risponde 400. Si accetta per elenco di caratteri ammessi, non per elenco di
caratteri vietati: ciò che non è previsto è rifiutato.
"""

from __future__ import annotations

import re
import shlex
from typing import List, Optional

from fastapi import HTTPException

# Può cominciare con `_` (gli snapshot `__replicate_*` di pvesr), mai con `-`.
_PEZZO = r"[A-Za-z0-9_][A-Za-z0-9_.:\-]*"
_SNAPSHOT = re.compile(rf"^{_PEZZO}$")
_DATASET = re.compile(rf"^{_PEZZO}(/{_PEZZO})*$")
_STORAGE = re.compile(r"^[A-Za-z][A-Za-z0-9_.\-]*$")
_DATASTORE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]*$")
_VOLUME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_./:\-]*$")
_JOB_PVESR = re.compile(r"^[0-9]{1,9}-[0-9]{1,4}$")
_NODO = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9\-]{0,61}[A-Za-z0-9])?$")

_CARTELLA = re.compile(r"^(/[A-Za-z0-9_][A-Za-z0-9_.\-]*)+$")
_FILE_BACKUP = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]*\.tar(\.gz)?(\.enc)?$")

_MAX = 255


def _controlla(valore, modello: re.Pattern, messaggio: str) -> str:
    if not isinstance(valore, str) or not valore or len(valore) > _MAX or not modello.fullmatch(valore):
        raise HTTPException(status_code=400, detail=messaggio)
    return valore


def nome_snapshot(valore) -> str:
    """Il solo nome dello snapshot, senza dataset e senza `@`."""
    return _controlla(valore, _SNAPSHOT, "Nome snapshot non valido")


def nome_dataset(valore) -> str:
    return _controlla(valore, _DATASET, "Nome dataset non valido")


def snapshot_completo(valore) -> str:
    """`pool/dataset@snapshot`."""
    if not isinstance(valore, str) or valore.count("@") != 1:
        raise HTTPException(status_code=400, detail="Nome snapshot non valido")
    dataset, snap = valore.split("@")
    nome_dataset(dataset)
    nome_snapshot(snap)
    return valore


def id_storage(valore) -> str:
    return _controlla(valore, _STORAGE, "Storage non valido")


def nome_datastore(valore) -> str:
    """Datastore di un PBS: a differenza di uno storage può cominciare con una cifra."""
    return _controlla(valore, _DATASTORE, "Nome del datastore non valido")


def campi_job_recovery(campi: dict) -> None:
    """Storage e datastore PBS di un job di recovery. 400 se uno non va; vuoto = automatico."""
    if campi.get("pbs_storage_id"):
        id_storage(campi["pbs_storage_id"])
    if campi.get("pbs_datastore"):
        nome_datastore(campi["pbs_datastore"])


def volume_backup(valore) -> str:
    v = _controlla(valore, _VOLUME, "Identificativo del backup non valido")
    if ".." in v:
        raise HTTPException(status_code=400, detail="Identificativo del backup non valido")
    return v


def id_job_pvesr(valore) -> str:
    """`<vmid>-<numero>`, come li numera Proxmox."""
    return _controlla(valore, _JOB_PVESR, "Identificativo del job non valido")


def nome_nodo(valore) -> str:
    return _controlla(valore, _NODO, "Nome nodo non valido")


def percorso_cartella(valore) -> str:
    """Cartella assoluta sul nodo (11/12/2026: la cartella dei backup host
    entrava così com'era in `ls`, `mkdir` e `rm` eseguiti sul nodo, anche da un
    «viewer»). Niente spazi, `..`, metacaratteri; la barra finale si toglie."""
    if isinstance(valore, str) and len(valore) > 1:
        valore = valore.rstrip("/")
    if isinstance(valore, str) and ".." in valore.split("/"):
        raise HTTPException(status_code=400, detail="Percorso non valido")
    return _controlla(valore, _CARTELLA, "Percorso non valido")


def nome_file_backup(valore) -> str:
    """Nome di un archivio di backup host: solo `*.tar`, `*.tar.gz`, `*.tar.gz.enc`."""
    return _controlla(valore, _FILE_BACKUP, "Nome file non valido")


# ---- HA, cluster, migrazioni (11/12/2026, terza revisione): gruppi, stati,
# tipi e valori di configurazione entravano nei comandi così com'erano.

_GRUPPO_HA = re.compile(r"^[A-Za-z][A-Za-z0-9_\-]{0,63}$")
_NODO_PRIO = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9\-]{0,61}[A-Za-z0-9])?(:[0-9]{1,4})?$")
_INDIRIZZO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.:\-]{0,253}$")
_COLLEGAMENTO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.:,=\-]{0,120}$")
_SUFFISSO = re.compile(r"^[A-Za-z0-9._\-]{0,40}$")
_CHIAVE_HW = re.compile(r"^[A-Za-z0-9_\-]{1,40}$")
_VALORE_HW = re.compile(r"^[A-Za-z0-9_.:,=/@+\-]{0,200}$")


def tipo_ha(valore) -> str:
    if valore not in ("vm", "ct"):
        raise HTTPException(status_code=400, detail="Tipo di risorsa non valido")
    return valore


def stato_ha(valore) -> str:
    if valore not in ("started", "stopped", "enabled", "disabled", "ignored"):
        raise HTTPException(status_code=400, detail="Stato HA non valido")
    return valore


def nome_gruppo_ha(valore) -> str:
    return _controlla(valore, _GRUPPO_HA, "Nome del gruppo HA non valido")


def nodo_con_priorita(valore) -> str:
    return _controlla(valore, _NODO_PRIO, "Nodo del gruppo HA non valido")


def indirizzo_host(valore) -> str:
    return _controlla(valore, _INDIRIZZO, "Indirizzo non valido")


def collegamento_cluster(valore) -> str:
    return _controlla(valore, _COLLEGAMENTO, "Collegamento del cluster non valido")


def tipo_vm(valore) -> str:
    if valore not in ("qemu", "lxc"):
        raise HTTPException(status_code=400, detail="Tipo di VM non valido")
    return valore


def suffisso_nome_vm(valore):
    if valore is None:
        return None
    if not isinstance(valore, str) or not _SUFFISSO.match(valore):
        raise HTTPException(status_code=400, detail="Suffisso del nome non valido")
    return valore


_NOME_VM = re.compile(r"[A-Za-z0-9]([A-Za-z0-9\-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9\-]*[A-Za-z0-9])?)*")


def nome_vm(valore) -> Optional[str]:
    """Nome di una VM o di un container, nella forma che accetta Proxmox (DNS).
    Vuoto o assente = nessun nome chiesto."""
    if valore is None or (isinstance(valore, str) and not valore.strip()):
        return None
    messaggio = "Nome della VM non valido: solo lettere, cifre, trattini e punti, al massimo 63 caratteri"
    if not isinstance(valore, str) or len(valore.strip()) > 63:
        raise HTTPException(status_code=400, detail=messaggio)
    return _controlla(valore.strip(), _NOME_VM, messaggio)


def config_hardware(valore, _livello: int = 0):
    """Riconfigurazione hardware di una migrazione: chiavi e valori semplici,
    niente spazi né metacaratteri (finiscono in `qm set` / `pct set`)."""
    errore = HTTPException(status_code=400, detail="Configurazione hardware non valida")
    if valore is None:
        return None
    if _livello > 4:
        raise errore
    if isinstance(valore, dict):
        for k, v in valore.items():
            if not isinstance(k, str) or not _CHIAVE_HW.match(k):
                raise errore
            config_hardware(v, _livello + 1)
        return valore
    if isinstance(valore, (list, tuple)):
        for v in valore:
            config_hardware(v, _livello + 1)
        return valore
    if isinstance(valore, (bool, int, float)):
        return valore
    if isinstance(valore, str) and _VALORE_HW.match(valore):
        return valore
    raise errore


# ---- job di replica (26/12/2026): dataset e opzioni aggiuntive di syncoid si
# controllano quando il job si salva, non alla prima corsa.

# Opzioni che un job può aggiungere. Fuori di proposito `--sshoption`,
# `--sshconfig`, `--sshkey` e `--sshcmd`: fanno eseguire altro.
_OPZIONI_SYNCOID = {
    "--no-stream", "--skip-parent", "--no-resume", "--no-clone-handling", "--no-privilege-elevation",
    "--no-rollback", "--create-bookmark", "--use-hold", "--preserve-recordsize", "--preserve-properties",
    "--delete-target-snapshots", "--keep-sync-snap", "--no-sync-snap", "--quiet", "--debug", "--dumpsnaps",
}
_OPZIONI_SYNCOID_CON_VALORE = {
    "--source-bwlimit", "--target-bwlimit", "--sendoptions", "--recvoptions", "--identifier", "--pv-options",
    "--exclude", "--exclude-datasets", "--exclude-snaps", "--include-snaps", "--mbuffer-size", "--compress",
}
_VALORE_OPZIONE = re.compile(r"^[A-Za-z0-9_.:,=/%+@^\- ]{1,120}$")


def opzioni_syncoid(testo: Optional[str]) -> List[str]:
    """Le opzioni aggiuntive di un job, una per elemento. ValueError se una non è ammessa."""
    try:
        pezzi = shlex.split(testo or "")
    except ValueError:
        raise ValueError("extra_args non leggibile: virgolette non chiuse") from None
    for pezzo in pezzi:
        nome, uguale, valore = pezzo.partition("=")
        ammessa = (not uguale and nome in _OPZIONI_SYNCOID) or (
            nome in _OPZIONI_SYNCOID_CON_VALORE and _VALORE_OPZIONE.fullmatch(valore)
        )
        if not ammessa:
            raise ValueError(f"extra_args: opzione non ammessa {nome!r}")
    return pezzi


def campi_job_replica(campi: dict) -> None:
    """I campi di un job di replica che finiscono in un comando. 400 se uno non va."""
    for nome in ("source_dataset", "dest_dataset"):
        valore = campi.get(nome)
        if valore is None:
            continue
        # I job BTRFS indicano una cartella, quelli ZFS un dataset.
        (percorso_cartella if str(valore).startswith("/") else nome_dataset)(valore)
    if campi.get("extra_args"):
        try:
            opzioni_syncoid(campi["extra_args"])
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from None
