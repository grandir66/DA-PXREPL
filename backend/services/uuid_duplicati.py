"""Controllo periodico «UUID SMBIOS duplicati» sui nodi Proxmox censiti.

Due VM con lo stesso `smbios1 uuid` nello stesso cluster sono un guasto
silenzioso: Veeam esclude la sorgente dal backup («same BIOS ID») e non lo
dice a nessuno (DTS, 2026-09-21: 12 VM di produzione fuori backup per
settimane). Qui si legge una riga per VM da ogni nodo e si segnalano le
coppie; l'alert viaggia sul canale di «replica in ritardo».
"""

from __future__ import annotations

import logging
import re
from typing import Dict, Iterable, List, Set, Tuple

from services.replica_identity import righe_smbios_da_grep, trova_uuid_duplicati

logger = logging.getLogger(__name__)

# Un comando per nodo: `/etc/pve/nodes/*` e' l'intero cluster (pmxcfs), quindi
# ogni nodo dello stesso cluster risponde lo stesso insieme — le righe si
# fondono per (nodo, vmid) e la ripetizione non costa niente.
# `-m1`: la PRIMA riga per file, cioè la sezione principale. Le sezioni
# `[snapshot]` che seguono portano l'uuid di quando lo snapshot fu preso — in
# una replica registrata prima della 3.22.0 è quello della SORGENTE — e Veeam
# non le guarda (falso allarme DTS 2026-09-22: 9115 con 11 sezioni).
COMANDO_SMBIOS = "grep -H -m1 '^smbios1:' /etc/pve/nodes/*/qemu-server/*.conf 2>/dev/null || true"


async def raccogli_smbios(ssh_service, nodi: Iterable) -> Tuple[List[Tuple[str, int, str]], List[str]]:
    """(righe (nodo, vmid, uuid) senza doppioni, nodi che non hanno risposto)."""
    per_vm: Dict[Tuple[str, int], str] = {}
    muti: List[str] = []
    for nodo in nodi:
        try:
            esito = await ssh_service.execute(
                hostname=nodo.hostname,
                command=COMANDO_SMBIOS,
                port=nodo.ssh_port,
                username=nodo.ssh_user,
                key_path=nodo.ssh_key_path,
                timeout=20,
            )
        except Exception as e:  # pragma: no cover - difensivo
            logger.debug("uuid duplicati: %s non risponde (%s)", nodo.hostname, e)
            muti.append(nodo.name)
            continue
        if not esito.success:
            muti.append(nodo.name)
            continue
        for pve_node, vmid, u in righe_smbios_da_grep(esito.stdout):
            per_vm[(pve_node, vmid)] = u
    righe = [(n, v, u) for (n, v), u in sorted(per_vm.items())]
    return righe, muti


# Repliche fatte da Veeam Backup for Proxmox: Veeam copia di proposito l'identità
# della sorgente nella replica (spenta) e ne tiene i punti di ripristino come
# sezioni `[VeeamRP-AAAAMMGG-hhmmss]`. Non è un nostro guasto e un `qm set` lo
# rifarebbe Veeam al giro dopo (Domarc, 25/12/2026: VM 108 «DA-SNS-rp-veeam» su
# PX-NAS con l'uuid della VM 423 «DA-MANAGER»; Riccardo: «deve essere gestito»).
COMANDO_VEEAM = "grep -l '^\\[VeeamRP-' /etc/pve/nodes/*/qemu-server/*.conf 2>/dev/null || true"
_PAT_CONF = re.compile(r"^/etc/pve/nodes/([^/]+)/qemu-server/(\d+)\.conf$")


async def raccogli_repliche_veeam(ssh_service, nodi: Iterable) -> Set[Tuple[str, int]]:
    """(nodo, vmid) delle VM che sono repliche di Veeam. Un nodo muto non toglie niente
    (resta l'avviso): meglio un avviso in più che uno perso."""
    fuori: Set[Tuple[str, int]] = set()
    for nodo in nodi:
        try:
            esito = await ssh_service.execute(
                hostname=nodo.hostname, command=COMANDO_VEEAM, port=nodo.ssh_port,
                username=nodo.ssh_user, key_path=nodo.ssh_key_path, timeout=20,
            )
        except Exception as e:  # pragma: no cover - difensivo
            logger.debug("repliche Veeam: %s non risponde (%s)", nodo.hostname, e)
            continue
        if not esito.success:
            continue
        for riga in (esito.stdout or "").splitlines():
            m = _PAT_CONF.match(riga.strip())
            if m:
                fuori.add((m.group(1), int(m.group(2))))
    return fuori


def togli_repliche_veeam(duplicati: List[Dict[str, object]],
                         veeam: Set[Tuple[str, int]]) -> List[Dict[str, object]]:
    """Toglie dai gruppi le repliche di Veeam; resta un gruppo solo se ha ancora
    almeno due VM che non lo sono (allora il doppione è vero)."""
    out = []
    for d in duplicati:
        vere = [v for v in d["vms"] if tuple(v) not in veeam]  # type: ignore[union-attr]
        if len(vere) > 1:
            out.append({**d, "vms": vere})
    return out


def descrivi_duplicati(duplicati: List[Dict[str, object]]) -> str:
    """Testo dell'alert: una riga per uuid condiviso, con le VM che lo portano."""
    righe = []
    for d in duplicati:
        vms = ", ".join(f"VM {vmid} su {nodo}" for nodo, vmid in d["vms"])  # type: ignore[union-attr]
        righe.append(f"- uuid {d['uuid']}: {vms}")
    righe.append("")
    righe.append(
        "Veeam Backup for Proxmox esclude dal backup le VM con BIOS ID duplicato. "
        "Se una delle due e' una replica registrata prima della 3.22.0: "
        "qm set <vmid replica> --smbios1 uuid=<uuid derivato> (vedi docs/identita-replica.md)."
    )
    return "\n".join(righe)


def chiavi_duplicati(duplicati: List[Dict[str, object]]) -> List[str]:
    return sorted(str(d["uuid"]) for d in duplicati)


__all__ = [
    "COMANDO_SMBIOS",
    "raccogli_smbios",
    "trova_uuid_duplicati",
    "descrivi_duplicati",
    "raccogli_repliche_veeam",
    "togli_repliche_veeam",
    "chiavi_duplicati",
]
