"""Lettura di un nodo per dire quali anomalie fra Sanoid e Proxmox ci sono davvero.

Riccardo, 14/12/2026: «ci sono alcune anomalie tra sanoid e snap proxmox». Dal
codice si vede che possono succedere, non se sono successe: lo dice questo
controllo. Un comando ssh solo, tutto in lettura.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from services.sanoid_config_service import SANOID_CONF_PATH, regola_superiore, sezioni, tiene_qualcosa, valori_effettivi
from services.snapshot_vm_zfs import piu_recenti
from services.vm_snapshot.naming import parse_snapshot_name

COMANDO = (
    "echo '@@CONF'; grep -Hs '' /etc/pve/qemu-server/*.conf /etc/pve/lxc/*.conf"
    " | grep -E '\\.conf:(\\[|(name|hostname|rootfs|(scsi|sata|virtio|ide|efidisk|tpmstate|mp)[0-9]+):)'; "
    "echo '@@STORAGE'; cat /etc/pve/storage.cfg || exit 1; "
    f"echo '@@SANOID'; if [ -e {SANOID_CONF_PATH} ]; then cat {SANOID_CONF_PATH} || exit 1; fi; "
    "echo; echo '@@ZFS'; zfs list -H -p -t snapshot -o name,creation -s createtxg || exit 1; echo '@@FINE'"
)
_CONF = re.compile(r"^/etc/pve/(qemu-server|lxc)/(\d+)\.conf:(.*)$")


def _blocchi(uscita: str) -> Dict[str, List[str]]:
    blocchi: Dict[str, List[str]] = {}
    attuale = None
    for riga in uscita.splitlines():
        if riga.startswith("@@"):
            attuale = riga[2:].strip()
            blocchi[attuale] = []
        elif attuale:
            blocchi[attuale].append(riga)
    return blocchi


def _pool_degli_storage(righe: List[str]) -> Dict[str, str]:
    pool: Dict[str, str] = {}
    storage = None
    for riga in righe:
        testa = re.match(r"^(\w+):\s*(\S+)", riga)
        if testa:
            storage = testa.group(2) if testa.group(1) == "zfspool" else None
        elif storage and re.match(r"^\s+pool\s+\S", riga):
            pool[storage] = riga.split()[1]
    return pool


def _disco(riga: str, pool: Dict[str, str]) -> Optional[str]:
    if "media=cdrom" in riga:
        return None
    volume = riga.split(":", 1)[1].strip().split(",", 1)[0]
    storage, _, nome = volume.partition(":")
    # Un disco di un clone collegato è scritto `base-9-disk-0/vm-100-disk-0`.
    return f"{pool[storage]}/{nome.rpartition('/')[2]}" if storage in pool and nome else None


def analizza(uscita: str) -> dict:
    blocchi = _blocchi(uscita)
    if "FINE" not in blocchi:
        raise ValueError("lettura del nodo incompleta")
    pool = _pool_degli_storage(blocchi["STORAGE"])
    sanoid = "\n".join(blocchi["SANOID"])
    su_disco: Dict[str, List[dict]] = {}
    for riga in blocchi["ZFS"]:
        nome, _, _creato = riga.partition("\t")
        if "@" in nome:
            disco, snap = nome.split("@", 1)
            su_disco.setdefault(disco, []).append({"nome": snap})

    vm: Dict[Tuple[str, int], dict] = {}
    for riga in blocchi["CONF"]:
        m = _CONF.match(riga)
        if not m:
            continue
        chiave = (m.group(1), int(m.group(2)))
        v = vm.setdefault(chiave, {"nome": "", "sezione": "", "dischi": {}})
        testo = m.group(3)
        if testo.startswith("["):
            v["sezione"] = testo.strip()[1:].split("]")[0]
            if v["sezione"] != "PENDING" and ":" not in v["sezione"]:
                v["dischi"].setdefault(v["sezione"], [])
            continue
        if testo.startswith(("name:", "hostname:")):
            v["nome"] = v["nome"] or testo.split(":", 1)[1].strip()
            continue
        disco = _disco(testo, pool)
        if disco and (v["sezione"] in v["dischi"] or v["sezione"] == ""):
            v["dischi"].setdefault(v["sezione"], []).append(disco)

    righe = []
    for (cartella, vmid), v in sorted(vm.items(), key=lambda x: x[0][1]):
        attuali = v["dischi"].pop("", [])
        orfane, bloccati = [], []
        for snap, dischi in v["dischi"].items():
            mancano = [d for d in dischi if snap not in {s["nome"] for s in su_disco.get(d, [])}]
            if mancano:
                orfane.append({"snapshot": snap, "dischi": mancano})
            dopo = {
                n for d in dischi for n in piu_recenti(su_disco.get(d, []), snap)
                if n not in v["dischi"] and not n.startswith("__replicate_")
            }
            if dopo:
                bloccati.append({"snapshot": snap, "piu_recenti": len(dopo)})
        regole = {d: valori_effettivi(sanoid, d) for d in attuali}
        con_sanoid = [d for d, r in regole.items() if (r and r["autosnap"]) or (r is None and regola_superiore(sanoid, d))]
        righe.append({
            "vmid": vmid,
            "nome": v["nome"],
            "tipo": "lxc" if cartella == "lxc" else "qemu",
            "snapshot_proxmox": len(v["dischi"]),
            "voci_senza_disco": orfane,
            "ritorno_bloccato": bloccati,
            "doppia_conservazione": bool(con_sanoid) and any(parse_snapshot_name(n) for n in v["dischi"]),
            "regola_a_zero": any(r and (r["autosnap"] or r["autoprune"]) and not tiene_qualcosa(r) for r in regole.values()),
            "dischi_senza_regola": len(attuali) - len(con_sanoid) if con_sanoid else 0,
        })
    avvisi = ("voci_senza_disco", "ritorno_bloccato", "doppia_conservazione", "regola_a_zero", "dischi_senza_regola")
    dischi_sul_nodo = {riga.split("@", 1)[0] for riga in blocchi["ZFS"] if "@" in riga}
    return {
        "vm_lette": len(righe),
        "regole_sanoid": len([s for s in sezioni(sanoid) if not s.startswith("template_")]),
        "dischi_con_snapshot": len(dischi_sul_nodo),
        "conteggi": {a: sum(1 for r in righe if r[a]) for a in avvisi},
        "vm": [r for r in righe if any(r[a] for a in avvisi)],
    }
