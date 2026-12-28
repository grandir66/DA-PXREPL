"""
SSH Service - Gestione connessioni SSH ai nodi Proxmox
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor

import paramiko
import socket
import threading
import time
from typing import Optional, Tuple, List, Dict
import logging
import os
from dataclasses import dataclass

logger = logging.getLogger(__name__)

import re

def sanitize_zfs_name(name: str) -> str:
    """Validate and sanitize a ZFS dataset/snapshot name to prevent command injection.
    ZFS names can contain alphanumeric, '/', '-', '_', '.', ':' and '@' characters."""
    if not name:
        raise ValueError("ZFS name cannot be empty")
    if not re.match(r'^[a-zA-Z0-9/_\-.:@]+$', name):
        raise ValueError(f"Invalid ZFS name: {name}")
    # Block shell metacharacters
    dangerous = [';', '|', '&', '`', '$', '(', ')', '{', '}', '<', '>', '\n', '\r']
    for char in dangerous:
        if char in name:
            raise ValueError(f"Invalid character in ZFS name: {repr(char)}")
    return name


class HostInQuarantena(ConnectionError):
    """L'host ha appena rifiutato un connect: si aspetta, non si riprova."""


@dataclass
class SSHResult:
    """Risultato di un comando SSH"""
    success: bool
    stdout: str
    stderr: str
    exit_code: int


from pathlib import Path

class SSHService:
    """Servizio per eseguire comandi via SSH sui nodi Proxmox"""
    
    DEFAULT_KEY_PATH = str(Path.home() / ".ssh" / "id_rsa")

    # Dopo un connect fallito l'host resta in quarantena per questi secondi:
    # ogni chiamata nel frattempo fallisce subito, senza toccare la rete.
    # Nato il 2026-09-13 in un'installazione: senza, ogni `execute` di ogni thread riapriva
    # una connessione verso un nodo che le scartava (`MaxStartups`), e la
    # tempesta — ~2.000 connect falliti l'ora — teneva il nodo scartante.
    QUARANTENA_SEC = 60

    # Sopra questo tempo massimo un comando è «lungo» (repliche, vzdump,
    # ripristini, migrazioni: 3600 e 7200 s) e gira in un pool suo. Nel pool
    # predefinito, min(32, CPU+4) thread, quattro corse di ore lasciavano in
    # coda le chiamate delle pagine e i controlli dello scheduler.
    COMANDO_LUNGO_S = 900
    COMANDI_LUNGHI_INSIEME = 24

    def __init__(self):
        self._connections: Dict[str, paramiko.SSHClient] = {}
        # P-14/B11: il pool è letto/scritto da thread diversi (run_in_executor).
        # Il lock protegge SOLO le mutazioni dei dict; le connect (lente) stanno
        # sotto un lock PER HOST, così host diversi non si serializzano ma sei
        # thread verso lo stesso host aprono UNA connessione e la condividono.
        self._lock = threading.Lock()
        self._host_locks: Dict[str, threading.Lock] = {}
        self._quarantena: Dict[str, tuple] = {}  # key -> (scade_a, ultimo errore)
        self._pool_lunghi = ThreadPoolExecutor(
            max_workers=self.COMANDI_LUNGHI_INSIEME, thread_name_prefix="ssh-lungo")
        # Override se siamo root
        if os.geteuid() == 0:
            self.DEFAULT_KEY_PATH = "/root/.ssh/id_rsa"
    
    def _get_client(
        self, 
        hostname: str, 
        port: int = 22,
        username: str = "root",
        key_path: str = None
    ) -> paramiko.SSHClient:
        """Ottiene o crea una connessione SSH"""
        key_path = key_path or self.DEFAULT_KEY_PATH
        key = f"{username}@{hostname}:{port}"

        client = self._client_attivo(key)
        if client is not None:
            return client

        with self._lock:
            host_lock = self._host_locks.setdefault(key, threading.Lock())

        # Una riconnessione alla volta per host: chi arriva mentre un altro
        # thread sta già connettendo aspetta e poi riusa la sua connessione.
        with host_lock:
            client = self._client_attivo(key)
            if client is not None:
                return client
            self._alza_se_in_quarantena(key, hostname)
            try:
                return self._connetti(key, hostname, port, username, key_path)
            except Exception as e:
                with self._lock:
                    self._quarantena[key] = (time.monotonic() + self.QUARANTENA_SEC, str(e))
                raise

    def _client_attivo(self, key: str) -> Optional[paramiko.SSHClient]:
        """La connessione in pool, se c'è ed è viva; altrimenti la scarta."""
        with self._lock:
            client = self._connections.get(key)
        if client is None:
            return None
        try:
            transport = client.get_transport()
            if transport and transport.is_active():
                return client
        except Exception:
            pass
        with self._lock:
            stale = self._connections.pop(key, None)
        if stale is not None:
            try:
                stale.close()
            except Exception:
                pass
        return None

    def _alza_se_in_quarantena(self, key: str, hostname: str) -> None:
        with self._lock:
            voce = self._quarantena.get(key)
            if voce is None:
                return
            scade_a, errore = voce
            if time.monotonic() >= scade_a:
                self._quarantena.pop(key, None)
                return
            resta = int(scade_a - time.monotonic())
        raise HostInQuarantena(
            f"{hostname} in quarantena SSH per altri {resta}s dopo: {errore}"
        )

    def _connetti(
        self, key: str, hostname: str, port: int, username: str, key_path: str
    ) -> paramiko.SSHClient:
        """Apre la connessione e la mette in pool. Chiamata sotto il lock dell'host."""
        client = paramiko.SSHClient()
        # Chiave del nodo ricordata al primo contatto e verificata dopo
        # (services/chiavi_nodi.py, 11/12/2026): prima un host mai visto si
        # accettava ogni volta senza ricordarlo.
        from services import chiavi_nodi
        chiavi_nodi.prepara(client)
        
        try:
            client.connect(
                hostname=hostname,
                port=port,
                username=username,
                key_filename=key_path,
                timeout=10,
                banner_timeout=10,
                auth_timeout=30,
            )
            self._arma_keepalive(client, hostname)
            with self._lock:
                self._connections[key] = client
                self._quarantena.pop(key, None)
            return client
        except Exception as e:
            logger.error(f"Errore connessione SSH a {hostname}: {e}")
            raise
    
    # Keepalive: una connessione mezza morta (nodo spento col tasto, tempesta
    # L2) restava «active» per il pool e ogni comando su di lei si bloccava
    # in `recv_exit_status()` — per sempre, senza timeout, fermando lo
    # scheduler intero (appliance, 21/09/2026, nove ore). Con il keepalive di
    # paramiko e il TCP_USER_TIMEOUT del kernel il trasporto si accorge in
    # ~2 minuti che dall'altra parte non c'e' piu' nessuno e si chiude.
    KEEPALIVE_S = 30
    TCP_USER_TIMEOUT_MS = 120_000
    ATTESA_ESITO_PASSO_S = 30

    def _arma_keepalive(self, client, hostname: str) -> None:
        try:
            transport = client.get_transport()
            if transport is None:
                return
            transport.set_keepalive(self.KEEPALIVE_S)
            sock = getattr(transport, "sock", None)
            if sock is None:
                return
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            if hasattr(socket, "TCP_KEEPIDLE"):
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 30)
            if hasattr(socket, "TCP_KEEPINTVL"):
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 10)
            if hasattr(socket, "TCP_KEEPCNT"):
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 6)
            if hasattr(socket, "TCP_USER_TIMEOUT"):
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT, self.TCP_USER_TIMEOUT_MS)
        except Exception as e:  # pragma: no cover - dipende dal sistema
            logger.debug("keepalive non impostato verso %s: %s", hostname, e)

    def _attendi_esito(self, channel, hostname: str) -> int:
        """L'exit status del comando, senza aspettare per sempre.

        `recv_exit_status()` non ha timeout: se il trasporto muore mentre il
        comando gira, paramiko chiude il canale e l'evento scatta; ma finche'
        il TCP non se ne accorge si resta appesi. Qui si aspetta a passi e a
        ogni passo si guarda se il trasporto e' ancora vivo. Un comando lungo
        e vivo (una replica di ore) non viene toccato.
        """
        while not channel.status_event.wait(self.ATTESA_ESITO_PASSO_S):
            self._alza_se_caduta(channel, hostname)
        return channel.recv_exit_status()

    @staticmethod
    def _alza_se_caduta(channel, hostname: str) -> None:
        transport = channel.get_transport() if hasattr(channel, "get_transport") else None
        if transport is not None and not transport.is_active():
            raise ConnectionError(f"connessione SSH verso {hostname} caduta durante il comando")

    def _leggi_mentre_gira(self, channel, hostname: str) -> Tuple[bytes, bytes]:
        """Quello che il comando scrive, letto mentre gira, fino al suo esito.

        Leggendo solo dopo l'esito, un comando che scrive più della finestra
        SSH (2 MB) si fermava ad aspettare noi e noi lui: non finiva mai.
        Nessun tempo massimo, come in `_attendi_esito`: un comando lungo e muto
        non viene toccato, uno col trasporto morto sì.
        """
        uscita, errori = bytearray(), bytearray()
        passo, controllo = 0.005, time.monotonic()
        while not channel.status_event.is_set():
            letto = False
            while channel.recv_ready():
                uscita += channel.recv(65536)
                letto = True
            while channel.recv_stderr_ready():
                errori += channel.recv_stderr(65536)
                letto = True
            if letto:
                passo = 0.005
                continue
            if time.monotonic() - controllo >= self.ATTESA_ESITO_PASSO_S:
                self._alza_se_caduta(channel, hostname)
                controllo = time.monotonic()
            channel.status_event.wait(passo)
            passo = min(passo * 2, 0.25)
        return bytes(uscita), bytes(errori)

    def _esegui(self, client, command: str, timeout: int, hostname: str) -> SSHResult:
        stdin, stdout, stderr = client.exec_command(command, timeout=timeout)
        uscita, errori = self._leggi_mentre_gira(stdout.channel, hostname)
        exit_code = self._attendi_esito(stdout.channel, hostname)
        uscita += stdout.read()          # quel che resta dopo l'esito, fino alla chiusura
        errori += stderr.read()
        return SSHResult(
            success=(exit_code == 0),
            stdout=uscita.decode('utf-8', errors='replace'),
            stderr=errori.decode('utf-8', errors='replace'),
            exit_code=exit_code
        )

    def _pool(self, timeout: Optional[int]) -> Optional[ThreadPoolExecutor]:
        return self._pool_lunghi if timeout and timeout > self.COMANDO_LUNGO_S else None

    async def execute(
        self,
        hostname: str,
        command: str,
        port: int = 22,
        username: str = "root",
        key_path: str = None,
        timeout: int = 300
    ) -> SSHResult:
        """Esegue un comando su un nodo remoto"""
        key_path = key_path or self.DEFAULT_KEY_PATH
        def _execute():
            try:
                client = self._get_client(hostname, port, username, key_path)
                return self._esegui(client, command, timeout, hostname)
            except HostInQuarantena as e:
                # Già loggato il connect che l'ha causata: qui non si grida.
                logger.debug(str(e))
                return SSHResult(success=False, stdout="", stderr=str(e), exit_code=-1)
            except Exception as e:
                logger.error(f"Errore esecuzione comando su {hostname}: {e}")
                return SSHResult(
                    success=False,
                    stdout="",
                    stderr=str(e),
                    exit_code=-1
                )
        
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(self._pool(timeout), _execute)
    
    async def execute_script_from_content(
        self,
        hostname: str,
        script_content: str,
        port: int = 22,
        username: str = "root",
        key_path: str = None,
        timeout: int = 300
    ) -> SSHResult:
        """Esegue uno script dal contenuto fornito"""
        key_path = key_path or self.DEFAULT_KEY_PATH
        remote_tmp_path = f"/tmp/diagnostic_{os.urandom(4).hex()}.sh"
        
        def _execute_script():
            client = None
            sftp = None
            try:
                # 1. Upload script
                client = self._get_client(hostname, port, username, key_path)
                sftp = client.open_sftp()
                with sftp.file(remote_tmp_path, 'w') as f:
                    f.write(script_content)
                sftp.chmod(remote_tmp_path, 0o755)
                
                # 2. Execute script
                esito = self._esegui(client, remote_tmp_path, timeout, hostname)
                
                # 3. Cleanup
                try:
                    sftp.remove(remote_tmp_path)
                except:
                    pass
                
                return esito
            except HostInQuarantena as e:
                logger.debug(str(e))
                return SSHResult(success=False, stdout="", stderr=str(e), exit_code=-1)
            except Exception as e:
                logger.error(f"Errore esecuzione script su {hostname}: {e}")
                # Try cleanup in case of error
                try:
                    if sftp: sftp.remove(remote_tmp_path)
                except:
                    pass
                    
                return SSHResult(
                    success=False,
                    stdout="",
                    stderr=str(e),
                    exit_code=-1
                )
            finally:
                if sftp: sftp.close()

        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(self._pool(timeout), _execute_script)
    
    async def test_connection(
        self,
        hostname: str,
        port: int = 22,
        username: str = "root",
        key_path: str = None
    ) -> Tuple[bool, str]:
        """Testa la connessione a un nodo"""
        key_path = key_path or self.DEFAULT_KEY_PATH
        result = await self.execute(
            hostname=hostname,
            command="echo 'OK' && hostname",
            port=port,
            username=username,
            key_path=key_path,
            timeout=10
        )
        
        if result.success:
            return True, result.stdout.strip()
        return False, result.stderr
    
    async def check_sanoid_installed(
        self,
        hostname: str,
        port: int = 22,
        username: str = "root",
        key_path: str = None
    ) -> Tuple[bool, Optional[str]]:
        """Verifica se Sanoid è installato"""
        key_path = key_path or self.DEFAULT_KEY_PATH
        # Check in common paths in case it's not in PATH
        # Redirect output of version to stdout
        cmd = "export PATH=$PATH:/usr/sbin:/usr/local/sbin:/sbin; if which sanoid >/dev/null; then sanoid --version 2>&1; else echo 'not found'; fi"
        
        result = await self.execute(
            hostname=hostname,
            command=cmd,
            port=port,
            username=username,
            key_path=key_path
        )
        
        if result.success and "not found" not in result.stdout:
            output = result.stdout.strip()
            if output:
                lines = output.split('\n')
                version = "Installed"
                
                # Scan lines for "sanoid version X.Y.Z"
                import re
                for line in lines:
                    # Skip lines that look like Perl module versions (e.g. "(Getopt::Long...)")
                    if line.strip().startswith('(') or 'Perl version' in line:
                        continue
                        
                    match = re.search(r'sanoid version\s+v?([0-9.]+)', line, re.IGNORECASE)
                    if match:
                        version = match.group(1)
                        break
                else:
                    # Fallback: take the first valid-looking line if regex fails
                    for line in lines:
                        if line.strip() and not line.strip().startswith('(') and 'Perl version' not in line:
                             version = line.strip()
                             break
                        
                return True, version
            return True, "Installed"
        return False, None

    async def check_syncoid_installed(
        self,
        hostname: str,
        port: int = 22,
        username: str = "root",
        key_path: str = None,
    ) -> Tuple[bool, Optional[str]]:
        """Verifica se Syncoid è installato e legge la versione."""
        key_path = key_path or self.DEFAULT_KEY_PATH
        cmd = (
            "export PATH=$PATH:/usr/sbin:/usr/local/sbin:/sbin; "
            "if which syncoid >/dev/null; then syncoid --version 2>&1; else echo 'not found'; fi"
        )
        result = await self.execute(
            hostname=hostname,
            command=cmd,
            port=port,
            username=username,
            key_path=key_path,
        )
        if result.success and "not found" not in result.stdout:
            output = result.stdout.strip()
            if not output:
                return True, "Installed"
            import re

            for line in output.split("\n"):
                if line.strip().startswith("(") or "Perl version" in line:
                    continue
                match = re.search(r"syncoid version\s+v?([0-9.]+)", line, re.IGNORECASE)
                if match:
                    return True, match.group(1)
                match = re.search(r"sanoid version\s+v?([0-9.]+)", line, re.IGNORECASE)
                if match:
                    return True, match.group(1)
            for line in output.split("\n"):
                if line.strip() and not line.strip().startswith("("):
                    return True, line.strip()
            return True, "Installed"
        return False, None
    
    async def get_zfs_datasets(
        self,
        hostname: str,
        port: int = 22,
        username: str = "root",
        key_path: str = None
    ) -> List[Dict]:
        """Ottiene la lista dei dataset ZFS"""
        key_path = key_path or self.DEFAULT_KEY_PATH
        result = await self.execute(
            hostname=hostname,
            command="zfs list -H -o name,used,avail,mountpoint -t filesystem,volume",
            port=port,
            username=username,
            key_path=key_path
        )
        
        datasets = []
        if result.success:
            for line in result.stdout.strip().split('\n'):
                if line:
                    parts = line.split('\t')
                    if len(parts) >= 4:
                        datasets.append({
                            "name": parts[0],
                            "used": parts[1],
                            "available": parts[2],
                            "mountpoint": parts[3] if parts[3] != "-" else None
                        })
        return datasets
    
    async def get_snapshots(
        self,
        hostname: str,
        dataset: Optional[str] = None,
        port: int = 22,
        username: str = "root",
        key_path: str = None
    ) -> List[Dict]:
        """Ottiene la lista degli snapshot ZFS"""
        key_path = key_path or self.DEFAULT_KEY_PATH
        cmd = "zfs list -H -t snapshot -o name,used,creation -s creation"
        if dataset:
            dataset = sanitize_zfs_name(dataset)
            cmd += f" -r {dataset}"
        
        result = await self.execute(
            hostname=hostname,
            command=cmd,
            port=port,
            username=username,
            key_path=key_path
        )
        
        snapshots = []
        if result.success:
            for line in result.stdout.strip().split('\n'):
                if line:
                    parts = line.split('\t')
                    if len(parts) >= 3:
                        name_parts = parts[0].split('@')
                        snapshots.append({
                            "full_name": parts[0],
                            "dataset": name_parts[0] if len(name_parts) > 0 else "",
                            "snapshot": name_parts[1] if len(name_parts) > 1 else "",
                            "used": parts[1],
                            "creation": parts[2]
                        })
        return snapshots
    
    async def create_snapshot(
        self,
        hostname: str,
        dataset: str,
        snapshot_name: str,
        recursive: bool = False,
        port: int = 22,
        username: str = "root",
        key_path: str = None
    ) -> SSHResult:
        """Crea uno snapshot manuale"""
        key_path = key_path or self.DEFAULT_KEY_PATH
        dataset = sanitize_zfs_name(dataset)
        snapshot_name = sanitize_zfs_name(snapshot_name)
        r_flag = "-r" if recursive else ""
        cmd = f"zfs snapshot {r_flag} {dataset}@{snapshot_name}"
        
        return await self.execute(
            hostname=hostname,
            command=cmd,
            port=port,
            username=username,
            key_path=key_path
        )
    
    async def delete_snapshot(
        self,
        hostname: str,
        full_snapshot_name: str,
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> SSHResult:
        """Elimina uno snapshot"""
        full_snapshot_name = sanitize_zfs_name(full_snapshot_name)
        cmd = f"zfs destroy {full_snapshot_name}"
        
        return await self.execute(
            hostname=hostname,
            command=cmd,
            port=port,
            username=username,
            key_path=key_path
        )
    
    async def read_remote_file(
        self,
        hostname: str,
        remote_path: str,
        port: int = 22,
        username: str = "root",
        key_path: str = None,
        solo_file_vero: bool = False,
    ) -> Optional[bytes]:
        """Legge un file remoto in binario usando SFTP"""
        key_path = key_path or self.DEFAULT_KEY_PATH
        
        def _read():
            client = None
            sftp = None
            try:
                client = self._get_client(hostname, port, username, key_path)
                sftp = client.open_sftp()
                if solo_file_vero:
                    # Niente link simbolici, né nel file né nella cartella
                    # (11/12/2026): un link in una cartella di backup portava
                    # a scaricare un file qualunque del nodo.
                    import stat as _stat
                    if not _stat.S_ISREG(sftp.lstat(remote_path).st_mode) \
                            or sftp.normalize(remote_path) != remote_path:
                        logger.error(f"Lettura rifiutata, non è un file vero: {hostname}:{remote_path}")
                        return None
                with sftp.open(remote_path, 'rb') as f:
                    return f.read()
            except Exception as e:
                logger.error(f"Errore lettura file remoto {hostname}:{remote_path}: {e}")
                return None
            finally:
                if sftp:
                    sftp.close()
                # Non chiudiamo il client perché è gestito dal pool _connections
        
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, _read)

    
    def close_all(self):
        """Chiude tutte le connessioni (chiamato allo shutdown dell'app)."""
        with self._lock:
            clients = list(self._connections.values())
            self._connections.clear()
        for client in clients:
            try:
                client.close()
            except Exception:
                pass


# Singleton instance
ssh_service = SSHService()
