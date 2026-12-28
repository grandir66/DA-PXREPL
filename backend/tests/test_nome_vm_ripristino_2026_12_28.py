"""Il nome scelto nel ripristino e nel clone arriva fino al nodo (28/12/2026).

Il pannello chiedeva «Nome della VM» e non lo mandava: la macchina nasceva col
nome del backup, senza dirlo.
"""

import asyncio
import subprocess
import sys
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from services import argomenti_sicuri
from services.pbs_service import pbs_service
from services.proxmox_service import proxmox_service
from services.ssh_service import ssh_service
from tests.test_operazioni_distruttive_2026_12_26 import Nodo, ko, ok
from tests.test_replica_provata_2026_12_26 import _chiedi, pve  # noqa: F401

ASSENTE = ko(codice=2, stdout="Configuration file 'x' does not exist")


def _ripristina(nodo, tipo="qemu", **kw):
    dove = "ct" if tipo == "lxc" else "vm"
    with patch.object(ssh_service, "execute", nodo.execute):
        return asyncio.run(pbs_service.run_restore(
            dest_node_hostname="px", vm_id=100, pbs_hostname="non-serve", datastore="non-serve",
            pbs_storage_id="PBS-BACK", backup_id=f"PBS-BACK:backup/{dove}/100/2026-12-26T01:12:56Z",
            dest_vm_id=900, vm_type=tipo, start_vm=True, **kw))


def test_la_rotta_passa_il_nome(client, auth_headers, pve):  # noqa: F811
    r, vero = _chiedi(client, auth_headers, pve, 900, (None, "assente"), new_name=" srv-prova ")
    assert r.status_code == 200, r.text
    assert vero.await_args.kwargs["dest_vm_name"] == "srv-prova"
    r, vero = _chiedi(client, auth_headers, pve, 900, (None, "assente"), new_name="")
    assert r.status_code == 200 and vero.await_args.kwargs["dest_vm_name"] is None


def test_nome_non_valido_non_ripristina(client, auth_headers, pve):  # noqa: F811
    r, vero = _chiedi(client, auth_headers, pve, 900, (None, "assente"), new_name="x; reboot")
    assert r.status_code == 400 and vero.await_count == 0


@pytest.mark.parametrize("nome", ["a b", "-a", "a-", "a..b", "a'b", "a_b", "x" * 64, "a\nb", 5])
def test_nomi_rifiutati(nome):
    with pytest.raises(HTTPException):
        argomenti_sicuri.nome_vm(nome)


@pytest.mark.parametrize("tipo,imposta,avvia", [
    ("qemu", "qm set 900 --name srv-prova", "qm start 900"),
    ("lxc", "pct set 900 --hostname srv-prova", "pct start 900"),
])
def test_nome_messo_prima_dell_avvio(tipo, imposta, avvia):
    n = Nodo((r"^(qm|pct) status|status 900", ASSENTE))
    e = _ripristina(n, tipo, dest_vm_name="srv-prova")
    assert e["success"] and e["vm_name"] == "srv-prova" and not e["avviso"], e
    assert n.con("--start") == []
    ordine = [next(i for i, c in enumerate(n.comandi) if c.startswith(x)) for x in (imposta, avvia)]
    assert ordine == sorted(ordine)


def test_nome_non_cambiato_si_dice():
    n = Nodo((r"status 900", ASSENTE), (r"^qm set", ko(stdout="nome rifiutato")))
    e = _ripristina(n, dest_vm_name="srv-prova")
    assert e["success"] and "nome rifiutato" in e["avviso"]


def test_senza_nome_il_container_parte_come_prima():
    n = Nodo((r"status 900", ASSENTE))
    assert _ripristina(n, "lxc")["success"]
    assert " --start" in n.con("pct restore")[0] and n.con("pct set") == []


def test_clone_col_nome_nuovo(tmp_path):
    n = Nodo((r"^qm status", ASSENTE))
    with patch.object(ssh_service, "execute", n.execute):
        fatto, _ = asyncio.run(proxmox_service.clone_vm_from_zfs_snapshot(
            "px", 100, 900, "s1", ["rpool/vm-100-disk-0"], new_name="srv-clone"))
    assert fatto
    righe = [r for r in n.comandi[-1].splitlines() if "name:" in r]
    assert len(righe) == 2
    if sys.platform == "darwin":
        return  # `sed -i` di macOS ha un'altra forma: il risultato si prova su Linux
    conf = tmp_path / "900.conf.tmp"
    conf.write_text("cores: 2\nname: vecchio\n[s1]\nname: vecchio\n")
    subprocess.run("\n".join(righe).replace("/etc/pve/qemu-server/900.conf.tmp", str(conf)), shell=True, check=True)
    assert conf.read_text() == "name: srv-clone\ncores: 2\n[s1]\nname: vecchio\n"
