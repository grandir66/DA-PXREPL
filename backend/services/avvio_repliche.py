"""La replica, in emergenza, si accende? (3.61.0)

DTS, 21 dicembre 2026: tre repliche di VM UEFI
risultavano riuscite da mesi e non potevano partire. Il `.conf` della replica
citava il disco EFI, nessun job lo copiava, e su una c'era `hotplug memory` con
`numa: 0`. Nessuno lo sapeva perché nessuno lo chiedeva a Proxmox.

Qui lo si chiede, senza accendere niente:
- `qm showcmd` sul nodo di destinazione costruisce il comando di avvio e si
  ferma: se manca un disco o la configurazione è incoerente, fallisce col motivo;
- i dischi della VM originale si confrontano coi job (`dischi_scoperti`);
- le voci del `.conf` che decidono l'avvio si confrontano fra originale e
  replica (`scostamenti`): la configurazione della replica resta quella del
  giorno della registrazione.

`avvio`: `si`, `no`, `non_registrata`, `non_verificabile` (container: Proxmox
non ha un comando equivalente), `non_so` (nodo muto o replica in corso). «Non
so» non è mai «sì». Dal `.conf` si leggono solo le chiavi in elenco: le
password di cloud-init non passano di qui.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger("dapx.avvio_repliche")

DURATA_CACHE_S = 15 * 60
VM_PER_COMANDO = 25
_CHIAVI = "bios|machine|scsihw|ostype|numa|hotplug|boot"
_DISCHI = r"(scsi|virtio|sata|ide|efidisk|tpmstate|mp)[0-9]+|rootfs"
_RE_DISCO = re.compile(rf"^({_DISCHI})$")
_PREDEFINITI = {"numa": "0", "bios": "seabios", "hotplug": "network,disk,usb"}

_cache: Dict[str, Any] = {"quando": 0.0, "righe": None}
_lucchetto = asyncio.Lock()


# ---------------------------------------------------------------- funzioni pure

def comando_avvio(vmids: Iterable[int]) -> str:
    """Una riga per VM: `vmid|esito|motivo`. Non accende e non scrive."""
    ids = " ".join(str(int(v)) for v in sorted(set(vmids)))
    return (
        f"for i in {ids}; do "
        "if [ -f /etc/pve/lxc/$i.conf ]; then echo \"$i|lxc|\"; "
        "elif [ ! -f /etc/pve/qemu-server/$i.conf ]; then echo \"$i|assente|\"; "
        "else e=$(timeout 20 qm showcmd $i 2>&1 >/dev/null); r=$?; "
        "echo \"$i|$r|$(echo \"$e\" | tr '\\n|' '  ' | cut -c1-300)\"; fi; done; true"
    )


def leggi_avvio(stdout: str) -> Dict[int, Tuple[str, str]]:
    out: Dict[int, Tuple[str, str]] = {}
    for riga in (stdout or "").splitlines():
        pezzi = riga.split("|", 2)
        if len(pezzi) != 3 or not pezzi[0].strip().isdigit():
            continue
        esito, motivo = pezzi[1].strip(), pezzi[2].strip()
        stato = {"0": "si", "assente": "non_registrata", "lxc": "non_verificabile", "124": "non_so"}.get(esito, "no")
        out[int(pezzi[0])] = (stato, motivo if stato == "no" else "")
    return out


def comando_config(vmids: Iterable[int]) -> str:
    """Le sole righe utili dei `.conf`, sezione principale, ovunque stia la VM nel cluster."""
    ids = " ".join(str(int(v)) for v in sorted(set(vmids)))
    return (
        f"for i in {ids}; do for f in /etc/pve/nodes/*/qemu-server/$i.conf /etc/pve/nodes/*/lxc/$i.conf; do "
        "[ -f \"$f\" ] || continue; echo \"=== $i\"; "
        f"awk '/^\\[/{{exit}} /^({_CHIAVI}|{_DISCHI}|net[0-9]+):/' \"$f\"; done; done; true"
    )


def leggi_config(stdout: str) -> Dict[int, Dict[str, str]]:
    out: Dict[int, Dict[str, str]] = {}
    corrente: Optional[Dict[str, str]] = None
    for riga in (stdout or "").splitlines():
        m = re.match(r"^=== (\d+)$", riga.strip())
        if m:
            corrente = out.setdefault(int(m.group(1)), {})
        elif corrente is not None and ":" in riga:
            chiave, valore = riga.split(":", 1)
            corrente[chiave.strip()] = valore.strip()
    return out


def dischi_della_config(config: Dict[str, str]) -> Dict[str, str]:
    """disco → nome del volume. Fuori CD, cloud-init, dischi vuoti e cartelle montate dal nodo."""
    out: Dict[str, str] = {}
    for chiave, valore in config.items():
        volume = valore.split(",", 1)[0].strip()
        if not _RE_DISCO.match(chiave) or ":" not in volume or volume.startswith("/"):
            continue
        if "media=cdrom" in valore or "cloudinit" in volume or volume.lower().endswith(".iso"):
            continue
        out[chiave] = volume.split(":", 1)[1].rpartition("/")[2]
    return out


def dischi_scoperti(config_originale: Dict[str, str], dataset_dei_job: Iterable[str]) -> List[str]:
    """I dischi dell'originale che nessun job copia (per nome del volume, non del pool)."""
    coperti = {(d or "").rpartition("/")[2] for d in dataset_dei_job}
    return sorted(k for k, v in dischi_della_config(config_originale).items() if v not in coperti)


def _valore(config: Dict[str, str], chiave: str) -> str:
    v = config.get(chiave, _PREDEFINITI.get(chiave, ""))
    if chiave == "hotplug":
        v = _PREDEFINITI["hotplug"] if v == "1" else v
        v = ",".join(sorted(x.strip() for x in v.split(",") if x.strip()))
    return v


def _reti(config: Dict[str, str]) -> Dict[str, str]:
    """scheda → bridge."""
    out = {}
    for chiave, valore in config.items():
        m = re.search(r"(?:^|,)bridge=([^,\s]+)", valore)
        if re.match(r"^net\d+$", chiave) and m:
            out[chiave] = m.group(1)
    return out


def reti_fuse(originale: Dict[str, str], replica: Dict[str, str]) -> List[Dict[str, Any]]:
    """Schede su reti diverse nell'originale e sulla stessa rete nella replica.

    Il bridge diverso da solo è normale (l'altro nodo ha altri nomi). Due reti
    che diventano una no: a Domarc la replica del firewall avrebbe avuto le
    schede esterne nella rete interna (21/12/2026)."""
    di_qua, di_la = _reti(originale), _reti(replica)
    comuni = sorted(set(di_qua) & set(di_la), key=lambda n: int(n[3:]))
    out: List[Dict[str, Any]] = []
    prima: Dict[str, str] = {}
    for scheda in comuni:
        # Stesso bridge con VLAN diverse resta separato: conta anche il tag.
        tag = re.search(r"(?:^|,)tag=(\d+)", replica[scheda])
        rete = f"{di_la[scheda]}/{tag.group(1) if tag else ''}"
        if prima.setdefault(rete, di_qua[scheda]) != di_qua[scheda]:
            out.append({"voce": scheda, "originale": di_qua[scheda], "replica": di_la[scheda]})
    return out


def scostamenti(originale: Dict[str, str], replica: Dict[str, str]) -> List[Dict[str, Any]]:
    """Voci che decidono l'avvio, diverse fra originale e replica."""
    out: List[Dict[str, Any]] = []
    for chiave in _CHIAVI.split("|"):
        a, b = _valore(originale, chiave), _valore(replica, chiave)
        if a != b:
            out.append({"voce": chiave, "originale": a, "replica": b})
    di_la = dischi_della_config(replica)
    for disco in sorted(set(dischi_della_config(originale)) - set(di_la)):
        out.append({"voce": disco, "originale": "presente", "replica": "assente"})
    return out + reti_fuse(originale, replica)


def serve_avviso(r: Dict[str, Any]) -> bool:
    return r["avvio"] == "no" or bool(r["dischi_scoperti"]) or bool(r["scostamenti"])


def chiave_avviso(righe: Iterable[Dict[str, Any]]) -> str:
    return ";".join(sorted(
        f"{r['gruppo']}:{r['avvio']}:{','.join(r['dischi_scoperti'])}:"
        f"{','.join(s['voce'] for s in r['scostamenti'])}" for r in righe
    ))


def frase(r: Dict[str, Any]) -> str:
    chi = f"VM {r['vm_id']} {r['vm_name'] or ''}".strip()
    pezzi = []
    if r["avvio"] == "no":
        pezzi.append(f"la replica {r['vmid_replica']} su {r['nodo']} NON PUÒ PARTIRE: {r['motivo'] or 'motivo non dato da Proxmox'}")
    if r["dischi_scoperti"]:
        pezzi.append(f"dischi che nessun job copia: {', '.join(r['dischi_scoperti'])} (menu del job, «Aggiungi i dischi mancanti»)")
    if r["scostamenti"]:
        pezzi.append("configurazione della replica diversa dall'originale: " + ", ".join(
            f"{s['voce']} {s['originale'] or '—'} → {s['replica'] or '—'}" for s in r["scostamenti"]))
    return f"- {chi}: " + "; ".join(pezzi)


# ---------------------------------------------------------------- lettura dai nodi

async def _leggi(ssh_service, nodo, comando_di, vmids, interprete) -> Dict[int, Any]:
    """A blocchi. Le VM di un blocco senza risposta mancano dal risultato: `non_so`."""
    esito: Dict[int, Any] = {}
    ids = sorted(set(vmids))
    for i in range(0, len(ids), VM_PER_COMANDO):
        try:
            r = await ssh_service.execute(
                hostname=nodo.hostname, command=comando_di(ids[i:i + VM_PER_COMANDO]),
                port=nodo.ssh_port or 22, username=nodo.ssh_user or "root",
                key_path=nodo.ssh_key_path or "/root/.ssh/id_rsa", timeout=120,
            )
        except Exception as e:
            logger.warning("avvio repliche: %s non letto: %s", nodo.name, e)
            continue
        if r.success:
            esito.update(interprete(r.stdout))
        else:
            logger.debug("avvio repliche: %s non risponde", nodo.name)
    return esito


async def controlla(db, ssh_service, jobs: Iterable[Any]) -> List[Dict[str, Any]]:
    """Una riga per replica registrata (gruppo di job della stessa VM). Sola lettura."""
    from database import Node

    gruppi: Dict[str, List[Any]] = {}
    for j in jobs:
        if j.vm_id and j.register_vm and (j.sync_method or "syncoid") == "syncoid":
            gruppi.setdefault(j.vm_group_id or f"job-{j.id}", []).append(j)
    nodi = {n.id: n for n in db.query(Node).all()}
    da_avviare: Dict[int, set] = {}
    da_leggere: Dict[int, set] = {}
    for js in gruppi.values():
        j = js[0]
        replica = int(j.dest_vm_id or j.vm_id)
        da_avviare.setdefault(j.dest_node_id, set()).add(replica)
        da_leggere.setdefault(j.source_node_id, set()).add(int(j.vm_id))

    # Gli id vengono dal database PRIMA delle attese: niente query in mezzo.
    avvii, originali, repliche = {}, {}, {}
    for nid, ids in da_avviare.items():
        if nid in nodi:
            avvii[nid] = await _leggi(ssh_service, nodi[nid], comando_avvio, ids, leggi_avvio)
            repliche[nid] = await _leggi(ssh_service, nodi[nid], comando_config, ids, leggi_config)
    for nid, ids in da_leggere.items():
        if nid in nodi:
            originali[nid] = await _leggi(ssh_service, nodi[nid], comando_config, ids, leggi_config)

    righe = []
    for gruppo, js in gruppi.items():
        j = js[0]
        replica = int(j.dest_vm_id or j.vm_id)
        stato, motivo = avvii.get(j.dest_node_id, {}).get(replica, ("non_so", ""))
        # durante una corsa un disco può essere messo da parte: non è un guasto
        if stato == "no" and any(
            (x.last_status or "") in ("running", "started") or (x.current_status or "") == "running" for x in js
        ):
            stato, motivo = "non_so", ""
        originale = originali.get(j.source_node_id, {}).get(int(j.vm_id)) or {}
        di_la = repliche.get(j.dest_node_id, {}).get(replica) or {}
        righe.append({
            "gruppo": gruppo, "job_ids": [x.id for x in js], "vm_id": int(j.vm_id), "vm_name": j.vm_name,
            "vmid_replica": replica, "nodo": nodi[j.dest_node_id].name if j.dest_node_id in nodi else None,
            "avvio": stato, "motivo": motivo,
            "dischi_scoperti": dischi_scoperti(originale, [x.source_dataset for x in js]),
            "scostamenti": scostamenti(originale, di_la) if originale and di_la else [],
        })
    return righe


async def stato(db, ssh_service, rileggi: bool = False) -> List[Dict[str, Any]]:
    """L'ultima lettura se è fresca, altrimenti si rilegge: circa un secondo per VM."""
    from database import SyncJob

    async with _lucchetto:
        if not rileggi and _cache["righe"] is not None and time.monotonic() - _cache["quando"] < DURATA_CACHE_S:
            return _cache["righe"]
        jobs = db.query(SyncJob).filter(SyncJob.is_active == True, SyncJob.vm_id.isnot(None)).order_by(SyncJob.id).all()  # noqa: E712
        righe = await controlla(db, ssh_service, jobs)
        _cache.update(quando=time.monotonic(), righe=righe)
        return righe


def dimentica() -> None:
    _cache.update(quando=0.0, righe=None)
