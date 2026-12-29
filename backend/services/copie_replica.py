"""Copie della replica tenute sulla destinazione, e VM di prova da una copia.

Richiesta di Riccardo del 9 dicembre 2026: «mostrare sulla destinazione quante
repliche vengono mantenute, perché dovrebbe essere possibile recuperare ad una
replica specifica».

Le copie sono gli snapshot `backup_<data>_<ora>_<segno del job>` che la corsa
porta con sé dall'origine (`keep_snapshots`, vedi `conservazione_copie`); quelle
fino alla 3.71.0 non hanno il segno. Ogni disco di una VM è un job a sé: nelle
corse vecchie i nomi cambiano da un disco all'altro. Qui si raggruppano per corsa (vedi `raggruppa_copie`).

La VM di prova si fa con `zfs clone`: non tocca la replica né l'incrementale.
Finché la VM di prova esiste, la copia da cui nasce non si può cancellare (ZFS
rifiuta): la conservazione la salta e la toglie alla corsa dopo che la VM di
prova è stata eliminata.

Funzioni pure in alto (provate senza nodo), ssh in fondo.
"""

from __future__ import annotations

import logging
import re
import shlex
import time
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

from services import argomenti_sicuri

logger = logging.getLogger("dapx.copie_replica")

PREFISSO_COPIA = "backup_"
TTL_RIEPILOGO_S = 300

# hostname del nodo di destinazione → (istante, {dataset: [epoch, ...]})
_cache_riepilogo: Dict[str, Tuple[float, Dict[str, List[int]]]] = {}


def svuota_cache() -> None:
    _cache_riepilogo.clear()


# ---------------------------------------------------------------- funzioni pure

def leggi_elenco(stdout: str) -> List[Dict[str, Any]]:
    """Righe di `zfs list -H -p -t snapshot -o name,creation,used`.

    Ritorna [{dataset, snapshot, quando (epoch), occupato (byte)}], nell'ordine
    ricevuto. Le righe che non si leggono si saltano.
    """
    righe: List[Dict[str, Any]] = []
    for riga in (stdout or "").splitlines():
        parti = riga.split("\t")
        if len(parti) < 2 or "@" not in parti[0]:
            continue
        dataset, snap = parti[0].strip().split("@", 1)
        try:
            quando = int(parti[1].strip())
        except ValueError:
            continue
        try:
            occupato = int(parti[2].strip()) if len(parti) > 2 else 0
        except ValueError:
            occupato = 0
        righe.append({"dataset": dataset, "snapshot": snap, "quando": quando, "occupato": occupato})
    return righe


def famiglia(snapshot: str) -> str:
    """A quale famiglia appartiene uno snapshot della destinazione."""
    if snapshot.startswith(PREFISSO_COPIA):
        return "copia"
    if snapshot.startswith("syncoid_"):
        return "syncoid"
    if snapshot.startswith("autosnap_"):
        return "sanoid"
    if snapshot.startswith("__replicate_"):
        return "pvesr"
    return "altro"


def raggruppa_copie(per_disco: Dict[int, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Mette insieme, corsa per corsa, le copie dei dischi di una VM.

    `per_disco`: id del job (un disco) → copie di quel disco.
    Si scorrono tutte in ordine di tempo: una copia apre una corsa nuova quando
    il suo disco è già nella corsa aperta. Una corsa a cui manca un disco è
    «parziale». Ritorna le corse dalla più recente.
    """
    totale_dischi = len(per_disco)
    # Prima per NOME: dalla 3.35.0 la corsa di una VM dà lo stesso nome a tutti
    # i dischi. Un nome presente su più dischi è una corsa, senza dubbi.
    dove: Dict[str, int] = {}
    for copie in per_disco.values():
        for nome in {c["snapshot"] for c in copie}:
            dove[nome] = dove.get(nome, 0) + 1
    comuni = {n for n, quanti in dove.items() if quanti > 1}
    per_nome: Dict[str, Dict[int, Dict[str, Any]]] = {}
    resto: List[Tuple[int, int, Dict[str, Any]]] = []
    for job_id, copie in per_disco.items():
        for c in copie:
            if c["snapshot"] in comuni:
                per_nome.setdefault(c["snapshot"], {})[job_id] = c
            else:
                resto.append((c["quando"], job_id, c))
    corse: List[Dict[int, Dict[str, Any]]] = list(per_nome.values())
    # Poi le copie di prima (nome diverso per disco): per ordine di tempo.
    aperta: Optional[Dict[int, Dict[str, Any]]] = None
    for _, job_id, copia in sorted(resto, key=lambda x: (x[0], x[1])):
        if aperta is None or job_id in aperta:
            aperta = {}
            corse.append(aperta)
        aperta[job_id] = copia
    esito = []
    for corsa in corse:
        dischi = [
            {"job_id": j, "snapshot": c["snapshot"], "dataset": c["dataset"],
             "quando": c["quando"], "occupato": c["occupato"]}
            for j, c in sorted(corsa.items())
        ]
        esito.append({
            "quando": max(d["quando"] for d in dischi),
            "occupato": sum(d["occupato"] for d in dischi),
            "dischi": dischi,
            "completa": len(dischi) == totale_dischi,
        })
    esito.sort(key=lambda c: c["quando"], reverse=True)
    return esito


def nome_copia_adesso() -> str:
    """Il nome della copia di una corsa: lo stesso per tutti i dischi della VM
    (tappa B, 09/12/2026). Forma di sempre, ora UTC."""
    from datetime import datetime
    return PREFISSO_COPIA + datetime.utcnow().strftime("%Y-%m-%d_%H:%M:%S")


def piano_riporta(
    snapshot_per_dataset: Dict[str, List[Dict[str, Any]]],
    scelta: Dict[str, str],
) -> Dict[str, Any]:
    """Cosa farebbe «Riporta la replica a questa copia», senza farlo.

    `snapshot_per_dataset`: dataset → snapshot in ordine di creazione, ognuno
    {snapshot, quando, cloni}. `scelta`: dataset → nome della copia.
    Ritorna {rifiuto, si_perde: dataset → nomi, comandi}. Con un rifiuto i
    comandi sono vuoti: o si riportano tutti i dischi o nessuno.
    Un clone su uno snapshot PIU' RECENTE della copia blocca (`zfs rollback -r`
    fallirebbe, e `-R` distruggerebbe la VM di prova: non si usa mai).
    """
    si_perde: Dict[str, List[str]] = {}
    comandi: List[str] = []
    for dataset, nome in scelta.items():
        elenco = snapshot_per_dataset.get(dataset) or []
        nomi = [x["snapshot"] for x in elenco]
        if nome not in nomi:
            return {"rifiuto": f"La copia {nome} non esiste più su {dataset}", "si_perde": {}, "comandi": []}
        dopo = elenco[nomi.index(nome) + 1:]
        for x in dopo:
            cloni = (x.get("cloni") or "").strip()
            if cloni and cloni != "-":
                return {
                    "rifiuto": f"Lo snapshot {x['snapshot']} di {dataset} ha un clone ({cloni}): "
                               "va tolta prima la VM di prova che lo usa",
                    "si_perde": {}, "comandi": [],
                }
        si_perde[dataset] = [x["snapshot"] for x in dopo]
        completo = argomenti_sicuri.snapshot_completo(f"{dataset}@{nome}")
        comandi.append(f"zfs rollback -r {shlex.quote(completo)}")
    return {"rifiuto": None, "si_perde": si_perde, "comandi": comandi}


def riepilogo_gruppo(datasets: Iterable[str], per_dataset: Dict[str, List[int]]) -> Dict[str, Any]:
    """Quante copie ha una VM: il MINIMO fra i suoi dischi (le copie che valgono
    per la VM intera), con la più vecchia e la più recente."""
    conteggi = []
    momenti: List[int] = []
    for ds in datasets:
        m = per_dataset.get(ds, [])
        conteggi.append(len(m))
        momenti.extend(m)
    return {
        "copie": min(conteggi) if conteggi else 0,
        "piu_vecchia": min(momenti) if momenti else None,
        "piu_recente": max(momenti) if momenti else None,
    }


_DISCO = re.compile(r"^(scsi|virtio|sata|ide|efidisk|tpmstate|unused)\d+$")
_RETE = re.compile(r"^(net\d+:\s*)(.+)$")


def config_vm_di_prova(
    config_replica: str,
    *,
    nuovo_nome: str,
    volumi: Dict[str, str],
    rete_staccata: bool,
    origine: str,
) -> Tuple[str, List[str]]:
    """La config della VM di prova a partire da quella della replica.

    `volumi`: nome del volume della replica → nome del volume clonato (solo la
    parte dopo lo storage, es. `vm-103-disk-0` → `vm-9903-disk-0`).
    Solo la sezione principale (niente `[snapshot]`); uuid e vmgenid nuovi (due
    VM con lo stesso uuid nel cluster: Veeam esclude la produzione dal backup,
    incidente 21/09/2026); `onboot 0`; schede di rete col cavo staccato.
    Un disco della replica che non è fra i clonati si TOGLIE dalla config: due
    VM sullo stesso volume lo rovinerebbero. Ritorna (config, dischi tolti).
    """
    principale = config_replica.split("\n[", 1)[0]
    uscita: List[str] = [f"#dapx-prova%3A {origine}"]
    tolti: List[str] = []
    clonati = set(volumi.values())
    visto_uuid = False
    for riga in principale.splitlines():
        if riga.startswith("#") or not riga.strip():
            continue
        chiave = riga.split(":", 1)[0].strip()
        if chiave in ("name", "onboot", "vmgenid", "description", "lock", "parent", "snaptime", "vmstate"):
            continue
        if chiave == "smbios1":
            nuovo = f"uuid={uuid.uuid4()}"
            if "uuid=" in riga:
                riga = re.sub(r"uuid=[0-9A-Fa-f-]+", nuovo, riga)
            else:
                riga = riga.rstrip() + "," + nuovo
            visto_uuid = True
        m = _RETE.match(riga)
        if m and rete_staccata:
            valore = re.sub(r",?link_down=[01]", "", m.group(2))
            riga = f"{m.group(1)}{valore},link_down=1"
        for vecchio, nuovo_vol in volumi.items():
            riga = re.sub(rf"(:){re.escape(vecchio)}(?=[,\s]|$)", rf"\g<1>{nuovo_vol}", riga)
        if _DISCO.match(chiave) and "media=cdrom" not in riga:
            volume = riga.split(":", 1)[1].strip().split(",", 1)[0]
            if volume != "none" and volume.rpartition(":")[2] not in clonati:
                tolti.append(chiave)
                continue
        uscita.append(riga)
    if not visto_uuid:
        uscita.append(f"smbios1: uuid={uuid.uuid4()}")
    uscita.append(f"name: {nuovo_nome}")
    uscita.append("onboot: 0")
    uscita.append(f"vmgenid: {uuid.uuid4()}")
    return "\n".join(uscita) + "\n", tolti


def nome_volume_clonato(dataset: str, nuovo_vmid: int) -> str:
    """`pool/replica/vm-103-disk-0` → `pool/replica/vm-9903-disk-0`."""
    genitore, _, foglia = dataset.rpartition("/")
    m = re.match(r"^(vm|subvol|base)-\d+-(.+)$", foglia)
    nuova = f"{m.group(1)}-{nuovo_vmid}-{m.group(2)}" if m else f"vm-{nuovo_vmid}-{foglia}"
    return f"{genitore}/{nuova}" if genitore else nuova


_NOME_VM = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.\-]{0,61}[A-Za-z0-9])?$")


def script_vm_di_prova(
    *,
    nuovo_vmid: int,
    cloni: List[Tuple[str, str]],
    config: str,
) -> str:
    """Lo script che gira sul nodo di destinazione. `cloni`: (snapshot completo,
    dataset nuovo). Se un passo fallisce si tolgono i cloni appena creati: sono
    nomi che prima non esistevano (lo script lo controlla), nient'altro."""
    conf = f"/etc/pve/qemu-server/{int(nuovo_vmid)}.conf"
    nuovi = " ".join(shlex.quote(d) for _, d in cloni)
    righe = [
        "set -e",
        f"pvesh get /cluster/nextid --vmid {int(nuovo_vmid)} >/dev/null 2>&1 || {{ echo 'ID_OCCUPATO'; exit 3; }}",
        f"for d in {nuovi}; do if zfs list -H -o name \"$d\" >/dev/null 2>&1; then echo \"ESISTE $d\"; exit 4; fi; done",
        f"trap 'for d in {nuovi}; do zfs destroy \"$d\" 2>/dev/null || true; done' ERR",
    ]
    for snap, nuovo in cloni:
        righe.append(f"zfs clone {shlex.quote(snap)} {shlex.quote(nuovo)}")
    righe.append(f"printf %s {shlex.quote(config)} > {conf}")
    righe.append("echo FATTO")
    return "\n".join(righe)


# ------------------------------------------------------------------------- ssh

async def _ssh(ssh_service, nodo, comando: str, timeout: int = 60):
    return await ssh_service.execute(
        hostname=nodo.hostname,
        command=comando,
        port=nodo.ssh_port or 22,
        username=nodo.ssh_user or "root",
        key_path=nodo.ssh_key_path or "/root/.ssh/id_rsa",
        timeout=timeout,
    )


async def copie_per_dataset(ssh_service, nodo, *, usa_cache: bool = True) -> Optional[Dict[str, List[int]]]:
    """Tutte le copie `backup_*` del nodo, una chiamata sola. None = non so."""
    chiave = nodo.hostname or ""
    adesso = time.monotonic()
    if usa_cache and chiave in _cache_riepilogo:
        quando, dati = _cache_riepilogo[chiave]
        if adesso - quando < TTL_RIEPILOGO_S:
            return dati
    esito = await _ssh(
        ssh_service, nodo,
        "zfs list -H -p -t snapshot -o name,creation 2>/dev/null | grep '@backup_' || true",
        timeout=90,
    )
    if not esito.success:
        return None
    dati: Dict[str, List[int]] = {}
    for r in leggi_elenco(esito.stdout):
        dati.setdefault(r["dataset"], []).append(r["quando"])
    _cache_riepilogo[chiave] = (adesso, dati)
    return dati


async def snapshot_del_dataset(ssh_service, nodo, dataset: str) -> Optional[List[Dict[str, Any]]]:
    """Tutti gli snapshot di un dataset di destinazione. None = non so."""
    ds = shlex.quote(argomenti_sicuri.nome_dataset(dataset))
    esito = await _ssh(
        ssh_service, nodo,
        f"zfs list -H -p -t snapshot -o name,creation,used -s creation {ds}",
    )
    if not esito.success:
        return None
    return leggi_elenco(esito.stdout)


async def crea_vm_di_prova(
    ssh_service,
    nodo,
    *,
    vmid_replica: int,
    nuovo_vmid: int,
    nuovo_nome: str,
    dischi: List[Tuple[str, str]],
    rete_staccata: bool,
    origine: str,
) -> Tuple[bool, str, List[str]]:
    """`dischi`: (dataset di destinazione, nome dello snapshot) per ogni disco.
    Ritorna (riuscita, motivo, dischi della replica lasciati fuori)."""
    if not _NOME_VM.match(nuovo_nome or ""):
        return False, "Nome della VM non valido", []
    if not (100 <= int(nuovo_vmid) <= 999999999):
        return False, "Id della VM non valido", []
    letta = await _ssh(ssh_service, nodo, f"cat /etc/pve/qemu-server/{int(vmid_replica)}.conf")
    if not letta.success or not (letta.stdout or "").strip():
        return False, "La replica non è registrata sul nodo di destinazione", []
    cloni: List[Tuple[str, str]] = []
    volumi: Dict[str, str] = {}
    for dataset, snap in dischi:
        completo = argomenti_sicuri.snapshot_completo(f"{dataset}@{snap}")
        nuovo = nome_volume_clonato(dataset, int(nuovo_vmid))
        cloni.append((completo, nuovo))
        volumi[dataset.rpartition("/")[2]] = nuovo.rpartition("/")[2]
    config, tolti = config_vm_di_prova(
        letta.stdout, nuovo_nome=nuovo_nome, volumi=volumi,
        rete_staccata=rete_staccata, origine=origine,
    )
    esito = await _ssh(
        ssh_service, nodo,
        "bash -c " + shlex.quote(script_vm_di_prova(nuovo_vmid=int(nuovo_vmid), cloni=cloni, config=config)),
        timeout=300,
    )
    uscita = (esito.stdout or "")
    if esito.success and "FATTO" in uscita:
        return True, "", tolti
    if "ID_OCCUPATO" in uscita:
        return False, "Id della VM già in uso", []
    if "ESISTE " in uscita:
        return False, "Esiste già un disco con quel nome sulla destinazione", []
    logger.warning("VM di prova %s su %s: %s", nuovo_vmid, nodo.name, (esito.stderr or uscita)[:300])
    return False, "Creazione della VM di prova non riuscita", []


async def snapshot_con_cloni(ssh_service, nodo, dataset: str) -> Optional[List[Dict[str, Any]]]:
    """Gli snapshot di un dataset in ordine di creazione, coi cloni. None = non so."""
    ds = shlex.quote(argomenti_sicuri.nome_dataset(dataset))
    esito = await _ssh(
        ssh_service, nodo,
        f"zfs list -H -p -t snapshot -o name,creation,clones -s creation {ds}",
    )
    if not esito.success:
        return None
    righe: List[Dict[str, Any]] = []
    for riga in (esito.stdout or "").splitlines():
        parti = riga.split("\t")
        if len(parti) < 2 or "@" not in parti[0]:
            continue
        try:
            quando = int(parti[1].strip())
        except ValueError:
            continue
        righe.append({
            "snapshot": parti[0].strip().split("@", 1)[1],
            "quando": quando,
            "cloni": parti[2].strip() if len(parti) > 2 else "",
        })
    return righe


async def stato_replica(ssh_service, nodo, vmid: int) -> str:
    """`running`, `stopped`, altro stato di qm, `assente`, `sconosciuto`.
    Tre esiti, non due: un errore di trasporto non è «spenta»."""
    esito = await _ssh(ssh_service, nodo, f"qm status {int(vmid)} 2>&1", timeout=20)
    m = re.search(r"status:\s*(\S+)", esito.stdout or "")
    if esito.success and m:
        return m.group(1)
    testo = (esito.stdout or "") + " " + (esito.stderr or "")
    if esito.exit_code not in (-1, 255) and "does not exist" in testo:
        return "assente"
    return "sconosciuto"


async def prepara_riporta(ssh_service, nodo, scelta: Dict[str, str]) -> Dict[str, Any]:
    """Legge gli snapshot dei dischi e costruisce il piano. Se un dataset non
    si legge è un rifiuto («non so» non è «si può»)."""
    letti: Dict[str, List[Dict[str, Any]]] = {}
    for dataset in scelta:
        righe = await snapshot_con_cloni(ssh_service, nodo, dataset)
        if righe is None:
            return {"rifiuto": f"Il nodo di destinazione non ha risposto su {dataset}", "si_perde": {}, "comandi": []}
        letti[dataset] = righe
    return piano_riporta(letti, scelta)


async def esegui_riporta(ssh_service, nodo, comandi: List[str]) -> Tuple[List[str], Optional[str]]:
    """Esegue i rollback uno alla volta. Ritorna (comandi riusciti, errore)."""
    fatti: List[str] = []
    for comando in comandi:
        esito = await _ssh(ssh_service, nodo, comando, timeout=300)
        if not esito.success:
            logger.error("riporta a copia su %s: %s -> %s", nodo.name, comando, (esito.stderr or esito.stdout or "")[:300])
            return fatti, comando
        fatti.append(comando)
    return fatti, None
