"""Correzioni della 3.64.0: stato delle repliche, conservazione, avvisi, comandi lunghi, aggiornamento."""

from __future__ import annotations

import asyncio
import subprocess
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from services import host_backup_service as hb
from services import scheduler as sch
from services.ssh_service import SSHResult, SSHService
from services.syncoid_service import syncoid_service

SYNCOID = "/usr/bin/perl /usr/sbin/syncoid --sshkey=/root/.ssh/id_rsa {src} root@{host}:{dst}"


# ---- replica ancora attiva: la nostra, non quella di un altro job

def _stato(esecutore: str, arrivo: str = "", src="rpool/data/vm-100-disk-1", dst="tank/r/vm-100-disk-1"):
    async def finto(hostname, command, **_k):
        return SSHResult(True, esecutore if hostname == "px1" else arrivo, "", 0)

    with patch("services.syncoid_service.ssh_service.execute", side_effect=finto):
        return asyncio.run(syncoid_service.stato_replica(
            executor_host="px1", executor_port=22, executor_user="root", executor_key="/k", source_dataset=src,
            dest_host="px2", dest_port=22, dest_user="root", dest_key="/k", dest_dataset=dst))


def test_la_stessa_sorgente_verso_un_altro_nodo_non_e_la_nostra():
    altra = SYNCOID.format(src="rpool/data/vm-100-disk-1", host="px3", dst="tank/r/vm-100-disk-1")
    invio = "zfs send -I rpool/data/vm-100-disk-1@a rpool/data/vm-100-disk-1@b"
    assert _stato(f"{altra}\n{invio}\n") is False


def test_il_disco_10_non_e_il_disco_1():
    dieci = SYNCOID.format(src="rpool/data/vm-100-disk-10", host="px2", dst="tank/r/vm-100-disk-10")
    assert _stato(dieci + "\n", "zfs receive -s -F tank/r/vm-100-disk-10\n") is False


@pytest.mark.parametrize("riga", [
    SYNCOID.format(src="rpool/data/vm-100-disk-1", host="px2", dst="tank/r/vm-100-disk-1"),
    "bash -c syncoid 'rpool/data/vm-100-disk-1' 'root@px2:tank/r/vm-100-disk-1'",
    "/usr/bin/perl /usr/sbin/syncoid rpool/data/vm-100-disk-1 tank/r/vm-100-disk-1",
])
def test_la_nostra_si_riconosce(riga):
    assert _stato(riga + "\n") is True


def test_la_ricezione_rimasta_si_vede_anche_su_un_figlio():
    assert _stato("", "sh -c zfs receive -s -F 'tank/r/vm-100-disk-1'\n") is True
    assert _stato("", "zfs receive -s -F tank/r/vm-100-disk-1/figlio\n") is True


# ---- conservazione dei backup host

def _nodo(archivi: list[str], cartella: str, rifiuta=()):
    presenti = [f"{cartella}/{a}" for a in archivi]
    chiesti = []

    async def finto(hostname, command, **_k):
        if command.startswith("ls "):
            import fnmatch, shlex
            modello = shlex.split(command.split(" 2>")[0])[-1]
            righe = [f"100 Dec 27 00:00 {p}" for p in presenti if fnmatch.fnmatch(p, modello)]
            return SSHResult(True, "\n".join(righe), "", 0)
        percorso = command.removeprefix("rm -f ")
        chiesti.append(percorso)
        if percorso.rsplit("/", 1)[1] in rifiuta:
            return SSHResult(False, "", "Read-only file system", 1)
        presenti.remove(percorso)
        return SSHResult(True, "", "", 0)

    return presenti, chiesti, patch.object(hb.ssh_service, "execute", side_effect=finto)


def _archivi(nodo: str, n: int, tipo: str = "pve") -> list[str]:
    return [f"{nodo}-{tipo}-config-202612{g:02d}_000001.tar.gz" for g in range(1, n + 1)]


def test_la_conservazione_vede_gli_archivi_col_nome_del_nodo():
    presenti, _, finto = _nodo(_archivi("PX-01", 10) + _archivi("PX-01", 3, "pbs"), "/var/backups/proxmox-config")
    with finto:
        r = asyncio.run(hb.host_backup_service.apply_retention("h", keep_last=7, node_name="PX-01"))
    assert r["success"] is True and r["deleted_count"] == 3
    assert sorted(p.rsplit("/", 1)[1] for p in presenti) == sorted(_archivi("PX-01", 10)[3:] + _archivi("PX-01", 3, "pbs"))


def test_in_una_cartella_condivisa_si_toccano_solo_i_propri():
    suoi, altrui, vecchi = _archivi("PX-01", 9), _archivi("PX-02", 9), _archivi("proxmox", 9)
    presenti, _, finto = _nodo(suoi + altrui + vecchi, "/mnt/pve/nas/config")
    with finto:
        r = asyncio.run(hb.host_backup_service.apply_retention(
            "h", backup_path="/mnt/pve/nas/config", keep_last=2, node_name="PX-01"))
    nomi = {p.rsplit("/", 1)[1] for p in presenti}
    assert r["success"] is True and r["deleted_count"] == 7
    assert set(altrui) <= nomi and set(vecchi) <= nomi and nomi & set(suoi) == set(suoi[-2:])


def test_un_archivio_che_non_si_cancella_si_dice():
    archivi = _archivi("PX-01", 4)
    _, _, finto = _nodo(archivi, "/mnt/nas/config", rifiuta={archivi[0]})
    with finto:
        r = asyncio.run(hb.host_backup_service.apply_retention(
            "h", backup_path="/mnt/nas/config", keep_last=2, node_name="PX-01"))
    assert r["success"] is False and r["deleted_count"] == 1 and "Read-only" in r["errors"][0]
    assert "1 archivi non cancellati" in hb.host_backup_service.frase_conservazione(r)
    assert hb.host_backup_service.frase_conservazione({"errors": []}) == ""


@pytest.mark.parametrize("percorso", [
    "/etc/passwd", "/mnt/nas/config/../x/PX-01-pve-config-20261201_000001.tar", "/mnt/nas/config/note.tar",
    "/mnt/nas/altro/PX-01-pve-config-20261201_000001.tar",
])
def test_si_cancella_solo_un_archivio_della_cartella(percorso):
    with patch.object(hb.ssh_service, "execute", AsyncMock()) as ssh:
        r = asyncio.run(hb.host_backup_service.delete_host_backup("h", percorso, cartella="/mnt/nas/config"))
    assert r["success"] is False and not ssh.called


# ---- avvisi: mandato vuol dire arrivato

def test_un_avviso_che_nessun_canale_prende_non_e_mandato(caplog):
    giu = {"sent": True, "channels": {"email": {"success": False, "message": "timeout"}}}
    meta = {"sent": True, "channels": {"email": {"success": False}, "telegram": {"success": True}}}
    assert sch.avviso_partito(giu, "Prova") is False and "riprovo" in caplog.text
    assert sch.avviso_partito(meta, "Prova") is True
    assert sch.avviso_partito({"sent": True, "channels": {}}, "Prova") is True      # nessun canale acceso
    assert sch.avviso_partito({"sent": False, "reason": "spente"}, "Prova") is False


def test_con_la_posta_giu_il_check_bloccato_si_riavvisa():
    s = sch.SchedulerService()
    giu = AsyncMock(return_value={"sent": True, "channels": {"email": {"success": False}}})
    with patch.object(sch.notification_service, "send_job_notification", giu):
        asyncio.run(s._avvisa_check_bloccato("prova", 10, 3))
    assert giu.called and not s._ultimo_avviso_check


# ---- comandi lunghi

class _Canale:
    """Come un canale SSH: il comando si ferma finché la finestra è piena e nessuno legge."""

    FINESTRA = 100_000

    def __init__(self, byte: int):
        self.status_event = threading.Event()
        self._resta, self._pronti, self._blocco = byte, b"", threading.Lock()
        self._riempi()

    def _riempi(self):
        n = min(self._resta, self.FINESTRA - len(self._pronti))
        self._pronti += b"x" * n
        self._resta -= n
        if not self._resta:
            self.status_event.set()

    def recv_ready(self):
        return bool(self._pronti)

    def recv_stderr_ready(self):
        return False

    def recv(self, n):
        with self._blocco:
            dato, self._pronti = self._pronti[:n], self._pronti[n:]
            self._riempi()
        return dato

    def recv_exit_status(self):
        return 0

    def get_transport(self):
        return SimpleNamespace(is_active=lambda: True)


def _servizio(byte: int):
    svc = SSHService()
    canale = _Canale(byte)

    def leggi():
        fuori = b""
        while canale.recv_ready():
            fuori += canale.recv(65536)
        return fuori

    client = MagicMock()
    client.exec_command.return_value = (
        MagicMock(), SimpleNamespace(channel=canale, read=leggi), SimpleNamespace(read=lambda: b""))
    return svc, patch.object(svc, "_get_client", return_value=client)


def test_un_comando_che_scrive_molto_finisce():
    svc, finto = _servizio(1_000_000)
    esito = []

    def corri():
        with finto:
            esito.append(asyncio.run(svc.execute("h", "x", key_path="/k")))

    t = threading.Thread(target=corri, daemon=True)
    t.start()
    t.join(5)
    assert esito and esito[0].success and len(esito[0].stdout) == 1_000_000


def test_i_comandi_lunghi_hanno_il_loro_pool():
    visti = {}

    async def prova(timeout):
        svc = SSHService()
        with patch.object(svc, "_get_client", side_effect=lambda *a: visti.setdefault(timeout, threading.current_thread().name) and 1 / 0):
            await svc.execute("h", "x", key_path="/k", timeout=timeout)

    asyncio.run(prova(7200))
    asyncio.run(prova(300))
    assert visti[7200].startswith("ssh-lungo") and not visti[300].startswith("ssh-lungo")


# ---- aggiornamento dall'interfaccia

def test_durante_l_aggiornamento_l_applicazione_risponde(tmp_path, monkeypatch):
    from routers import updates

    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(updates, "INSTALL_DIR", str(tmp_path))
    monkeypatch.setattr(updates.os, "makedirs", lambda *a, **k: None)
    monkeypatch.setattr(updates, "get_current_version", lambda: "0.0.0")

    def lento(argomenti, **_k):
        time.sleep(0.15)
        return subprocess.CompletedProcess(argomenti, 0, "", "")

    monkeypatch.setattr(updates.subprocess, "run", lento)
    monkeypatch.setattr(updates.shutil, "which", lambda _n: None)
    buchi = []

    async def scenario():
        async def battito():
            prima = time.monotonic()
            while True:
                await asyncio.sleep(0.01)
                ora = time.monotonic()
                buchi.append(ora - prima)
                prima = ora

        b = asyncio.create_task(battito())
        await asyncio.sleep(0.02)       # il battito parte prima dell'aggiornamento…
        await updates.run_update_process()
        await asyncio.sleep(0.02)       # …e fa in tempo a misurare l'ultimo buco
        b.cancel()

    asyncio.run(scenario())
    assert updates.update_status["error"] is None
    assert max(buchi) < 0.12
