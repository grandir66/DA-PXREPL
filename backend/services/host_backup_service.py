"""
Host Backup Service - Backup configurazione host Proxmox PVE e PBS

Ispirato a ProxSave (https://github.com/tis24dev/proxsave)
Esegue il backup dei file di configurazione critici per il disaster recovery.
"""

import os
import re
import shlex
import tarfile
import tempfile
import logging
from datetime import datetime
from typing import List, Dict, Optional
from pathlib import Path

from services.ssh_service import ssh_service

from services import argomenti_sicuri

logger = logging.getLogger(__name__)

# Directory e file critici per PVE
PVE_BACKUP_PATHS = [
    "/etc/pve",                          # Configurazione Proxmox principale
    "/etc/network/interfaces",           # Configurazione di rete
    "/etc/network/interfaces.d",         # Configurazione di rete aggiuntiva
    "/etc/hosts",                         # Hosts file
    "/etc/hostname",                      # Hostname
    "/etc/resolv.conf",                   # DNS
    "/etc/apt/sources.list",              # Repository APT
    "/etc/apt/sources.list.d",            # Repository APT aggiuntivi
    "/etc/modprobe.d",                    # Moduli kernel
    "/etc/modules",                       # Moduli kernel
    "/etc/sysctl.conf",                   # Parametri kernel
    "/etc/sysctl.d",                      # Parametri kernel aggiuntivi
    "/root/.ssh",                         # Chiavi SSH root
    "/var/spool/cron/crontabs/root",     # Cron jobs root
    "/etc/cron.d",                        # Cron jobs di sistema
    "/etc/lvm/lvm.conf",                  # Configurazione LVM
    "/etc/vzdump.conf",                   # Configurazione vzdump
    "/etc/pve/corosync.conf",             # Configurazione cluster
    "/etc/pve/priv",                      # Chiavi private cluster
    "/etc/pve/firewall",                  # Regole firewall
    "/var/lib/pve-cluster",               # Database cluster
]

# Directory e file critici per PBS
PBS_BACKUP_PATHS = [
    "/etc/proxmox-backup",               # Configurazione PBS principale
    "/etc/network/interfaces",           # Configurazione di rete
    "/etc/network/interfaces.d",         # Configurazione di rete aggiuntiva
    "/etc/hosts",                         # Hosts file
    "/etc/hostname",                      # Hostname
    "/etc/resolv.conf",                   # DNS
    "/etc/apt/sources.list",              # Repository APT
    "/etc/apt/sources.list.d",            # Repository APT aggiuntivi
    "/root/.ssh",                         # Chiavi SSH root
    "/var/spool/cron/crontabs/root",     # Cron jobs root
    "/etc/cron.d",                        # Cron jobs di sistema
]


# «DA-PX-01-pve-config-20261227_000001.tar.gz»: nodo, tipo e ora li scrive create_host_backup.
# Fino al 27/12/2026 elenco e conservazione cercavano `proxmox-*`, il nome senza
# nodo: gli archivi col nome del nodo non si vedevano e non si toglievano mai.
_ARCHIVIO = re.compile(
    r"^(?P<nodo>[A-Za-z0-9][A-Za-z0-9_\-]*)-(?P<tipo>pve|pbs)-config-(?P<quando>\d{8}_\d{6})\.tar(\.gz)?(\.enc)?$"
)


def nome_nel_file(node_name: str) -> str:
    """Il nome del nodo come sta nel nome dell'archivio."""
    return "".join(c if (c.isascii() and c.isalnum()) or c in '-_' else '-' for c in node_name)


class HostBackupService:
    """Servizio per il backup della configurazione host Proxmox."""

    async def detect_host_type(
        self,
        hostname: str,
        port: int = 22,
        username: str = "root",
        key_path: Optional[str] = None
    ) -> str:
        """
        Rileva il tipo di host Proxmox (pve o pbs).
        
        Returns:
            'pve' per Proxmox VE
            'pbs' per Proxmox Backup Server
            'unknown' se non riconosciuto
        """
        # Check per PVE
        result = await ssh_service.execute(
            hostname=hostname,
            command="test -d /etc/pve && echo 'pve'",
            port=port,
            username=username,
            key_path=key_path
        )
        if result.success and result.stdout and 'pve' in result.stdout:
            return 'pve'
        
        # Check per PBS
        result = await ssh_service.execute(
            hostname=hostname,
            command="test -d /etc/proxmox-backup && echo 'pbs'",
            port=port,
            username=username,
            key_path=key_path
        )
        if result.success and result.stdout and 'pbs' in result.stdout:
            return 'pbs'
        
        return 'unknown'

    async def list_backup_paths(
        self,
        hostname: str,
        host_type: str = 'pve',
        port: int = 22,
        username: str = "root",
        key_path: Optional[str] = None
    ) -> List[Dict]:
        """
        Elenca i percorsi di backup con dimensioni e stato.
        """
        paths = PVE_BACKUP_PATHS if host_type == 'pve' else PBS_BACKUP_PATHS
        result_paths = []
        
        for path in paths:
            cmd = f"if [ -e '{path}' ]; then du -sb '{path}' 2>/dev/null | cut -f1; else echo 'NOT_FOUND'; fi"
            result = await ssh_service.execute(
                hostname=hostname,
                command=cmd,
                port=port,
                username=username,
                key_path=key_path
            )
            
            size = 0
            exists = False
            if result.success and result.stdout:
                output = result.stdout.strip()
                if output != 'NOT_FOUND':
                    try:
                        size = int(output)
                        exists = True
                    except ValueError:
                        pass
            
            result_paths.append({
                "path": path,
                "exists": exists,
                "size": size,
                "size_human": self._format_size(size)
            })
        
        return result_paths

    async def create_host_backup(
        self,
        hostname: str,
        host_type: str = 'pve',
        port: int = 22,
        username: str = "root",
        key_path: Optional[str] = None,
        dest_path: str = "/var/backups/proxmox-config",
        compress: bool = True,
        encrypt: bool = False,
        encrypt_password: Optional[str] = None,
        node_name: Optional[str] = None
    ) -> Dict:
        """
        Crea un backup della configurazione host.
        
        Args:
            hostname: Host da backuppare
            host_type: 'pve' o 'pbs'
            dest_path: Percorso di destinazione sul host
            compress: Comprime con gzip
            encrypt: Cripta con openssl (richiede encrypt_password)
            encrypt_password: Password per cifratura
            node_name: Nome del nodo da includere nel filename
            
        Returns:
            Dict con risultato operazione
        """
        dest_path = argomenti_sicuri.percorso_cartella(dest_path)
        paths = PVE_BACKUP_PATHS if host_type == 'pve' else PBS_BACKUP_PATHS
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        
        # Include node name in filename if provided, sanitize for filesystem
        if node_name:
            # Sanitize node name for safe filename
            safe_node_name = nome_nel_file(node_name)
            backup_name = f"{safe_node_name}-{host_type}-config-{timestamp}"
        else:
            backup_name = f"proxmox-{host_type}-config-{timestamp}"
        
        # Crea directory destinazione
        mk = await ssh_service.execute(
            hostname=hostname,
            command=f"mkdir -p {shlex.quote(dest_path)}",
            port=port,
            username=username,
            key_path=key_path
        )
        if mk.exit_code == -1:
            # Trasporto SSH fallito: senza questo controllo ogni `test -e`
            # successivo falliva in silenzio e l'errore diventava «Nessun file
            # di configurazione trovato» (DTS 06-08/11/2026, chiavi sparite).
            return {
                "success": False,
                "error": f"Accesso SSH a {hostname} fallito: {(mk.stderr or '').strip()[:200]}"
            }
        
        # Costruisci lista file esistenti
        existing_paths = []
        for path in paths:
            check_result = await ssh_service.execute(
                hostname=hostname,
                command=f"test -e '{path}' && echo 'exists'",
                port=port,
                username=username,
                key_path=key_path
            )
            if check_result.success and check_result.stdout and 'exists' in check_result.stdout:
                existing_paths.append(path)
        
        if not existing_paths:
            return {
                "success": False,
                "error": "Nessun file di configurazione trovato da backuppare"
            }
        
        # Crea il tar — shlex.quote su ogni path/segreto (no shell injection)
        paths_str = " ".join(shlex.quote(p) for p in existing_paths)

        # Cifratura chiesta ma impossibile da fare: ci si ferma (11/12/2026).
        # Prima senza compressione usciva un tar in chiaro dichiarato cifrato,
        # e senza password un archivio in chiaro senza dirlo.
        if encrypt and not encrypt_password:
            return {"success": False,
                    "error": "Cifratura richiesta ma manca la password di cifratura"}
        if encrypt and not compress:
            backup_file = f"{dest_path}/{backup_name}.tar.enc"
            cmd = (
                f"tar cf - {paths_str} 2>/dev/null | "
                f"openssl enc -aes-256-cbc -salt -pbkdf2 "
                f"-pass pass:{shlex.quote(encrypt_password)} -out {shlex.quote(backup_file)}"
            )
        elif compress and encrypt and encrypt_password:
            # Tar + gzip + openssl. La password resta visibile in `ps` sul nodo
            # remoto (residuo noto), ma non è più iniettabile.
            backup_file = f"{dest_path}/{backup_name}.tar.gz.enc"
            cmd = (
                f"tar czf - {paths_str} 2>/dev/null | "
                f"openssl enc -aes-256-cbc -salt -pbkdf2 "
                f"-pass pass:{shlex.quote(encrypt_password)} -out {shlex.quote(backup_file)}"
            )
        elif compress:
            # Solo tar + gzip
            backup_file = f"{dest_path}/{backup_name}.tar.gz"
            cmd = f"tar czf {shlex.quote(backup_file)} {paths_str}"
        else:
            # Solo tar
            backup_file = f"{dest_path}/{backup_name}.tar"
            cmd = f"tar cf {shlex.quote(backup_file)} {paths_str}"
        
        result = await ssh_service.execute(
            hostname=hostname,
            command=cmd,
            port=port,
            username=username,
            key_path=key_path
        )
        
        # tar esce con 1 quando un file cambia mentre lo legge (succede con
        # /etc/pve): l'archivio c'e' ed e' buono. Prima lo stderr era buttato e
        # il job falliva con un messaggio vuoto (DA-PX-04, 3 volte in 14 giorni,
        # 24/11/2026). Con la cifratura lo stato e' quello di openssl.
        solo_avviso = (
            not result.success
            and result.exit_code == 1
            and not (encrypt and encrypt_password)
        )
        if solo_avviso:
            logger.warning(
                f"Backup config {hostname}: tar ha segnalato file cambiati durante "
                f"la lettura: {(result.stderr or '').strip()[:300]}"
            )
        elif not result.success:
            dettaglio = (result.stderr or result.stdout or "").strip()
            return {
                "success": False,
                "error": f"Errore creazione backup (tar uscito con {result.exit_code}): "
                         f"{dettaglio or 'nessun messaggio dal nodo'}"
            }
        
        # Verifica dimensione file creato
        size_result = await ssh_service.execute(
            hostname=hostname,
            command=f"stat -c %s {shlex.quote(backup_file)} 2>/dev/null || echo '0'",
            port=port,
            username=username,
            key_path=key_path
        )
        
        size = 0
        if size_result.success and size_result.stdout:
            try:
                size = int(size_result.stdout.strip())
            except ValueError:
                pass

        if solo_avviso and size == 0:
            return {
                "success": False,
                "error": "Errore creazione backup: tar uscito con 1 e archivio vuoto o assente"
            }
        
        return {
            "success": True,
            "backup_file": backup_file,
            "backup_name": backup_name,
            "size": size,
            "size_human": self._format_size(size),
            "paths_backed_up": len(existing_paths),
            "encrypted": backup_file.endswith(".enc"),
            "compressed": compress,
            "timestamp": timestamp
        }

    async def list_host_backups(
        self,
        hostname: str,
        port: int = 22,
        username: str = "root",
        key_path: Optional[str] = None,
        backup_path: str = "/var/backups/proxmox-config",
        node_name: Optional[str] = None
    ) -> List[Dict]:
        """
        Elenca i backup esistenti sull'host: quelli col nome del nodo e quelli
        di prima, senza nome (`proxmox-…`). In una cartella condivisa gli
        archivi degli altri nodi restano fuori.
        """
        backup_path = argomenti_sicuri.percorso_cartella(backup_path)
        cmd = f"ls -la {shlex.quote(backup_path)}/*-config-*.tar* 2>/dev/null | awk '{{print $5, $6, $7, $8, $9}}'"
        result = await ssh_service.execute(
            hostname=hostname,
            command=cmd,
            port=port,
            username=username,
            key_path=key_path
        )
        
        backups = []
        if result.success and result.stdout:
            for line in result.stdout.strip().split('\n'):
                if line:
                    parts = line.split()
                    if len(parts) >= 5:
                        archivio = _ARCHIVIO.match(os.path.basename(parts[-1]))
                        if not archivio or archivio["nodo"] not in ("proxmox", nome_nel_file(node_name or "")):
                            continue
                        try:
                            size = int(parts[0])
                            filename = parts[-1]
                            date_str = " ".join(parts[1:-1])
                            
                            backups.append({
                                "filename": os.path.basename(filename),
                                "path": filename,
                                "size": size,
                                "size_human": self._format_size(size),
                                "date": date_str,
                                "nodo": archivio["nodo"],
                                "host_type": archivio["tipo"],
                                "quando": archivio["quando"],
                                "encrypted": filename.endswith('.enc')
                            })
                        except (ValueError, IndexError):
                            pass
        
        return sorted(backups, key=lambda x: (x['quando'], x['filename']), reverse=True)

    async def delete_host_backup(
        self,
        hostname: str,
        backup_path: str,
        port: int = 22,
        username: str = "root",
        key_path: Optional[str] = None,
        cartella: Optional[str] = None
    ) -> Dict:
        """
        Elimina un backup esistente: sotto /var/backups, oppure un archivio
        che sta proprio in `cartella` (la destinazione del job, già verificata
        da chi chiama).
        """
        sotto_backup = backup_path.startswith('/var/backups/') and '..' not in backup_path
        in_cartella = (
            cartella is not None
            and os.path.dirname(backup_path) == argomenti_sicuri.percorso_cartella(cartella)
            and _ARCHIVIO.match(os.path.basename(backup_path)) is not None
        )
        if not (sotto_backup or in_cartella):
            return {"success": False, "error": "Percorso non valido"}
        
        result = await ssh_service.execute(
            hostname=hostname,
            command=f"rm -f {shlex.quote(backup_path)}",
            port=port,
            username=username,
            key_path=key_path
        )
        
        return {
            "success": result.success,
            "error": result.stderr if not result.success else None
        }

    @staticmethod
    def frase_conservazione(esito: Optional[Dict]) -> str:
        """In coda al messaggio del job: solo se qualche archivio vecchio è rimasto."""
        errori = (esito or {}).get("errors") or []
        return f" — conservazione: {len(errori)} archivi non cancellati ({errori[0]})" if errori else ""

    async def apply_retention(
        self,
        hostname: str,
        port: int = 22,
        username: str = "root",
        key_path: Optional[str] = None,
        backup_path: str = "/var/backups/proxmox-config",
        keep_last: int = 7,
        node_name: Optional[str] = None
    ) -> Dict:
        """
        Applica retention policy eliminando backup vecchi.

        Si contano a parte PVE e PBS, e a parte gli archivi col nome del nodo e
        quelli senza (`proxmox-…`); questi si tolgono solo sotto /var/backups,
        perché in una cartella condivisa possono essere di un altro nodo.
        """
        backups = await self.list_host_backups(
            hostname=hostname,
            port=port,
            username=username,
            key_path=key_path,
            backup_path=backup_path,
            node_name=node_name
        )
        
        deleted = []
        kept = []
        errori = []
        visti: Dict[tuple, int] = {}
        
        for backup in backups:
            gruppo = (backup['nodo'], backup['host_type'])
            posto = visti[gruppo] = visti.get(gruppo, 0) + 1
            incerto = backup['nodo'] == "proxmox" and not backup['path'].startswith('/var/backups/')
            if posto <= keep_last or incerto:
                kept.append(backup['filename'])
            else:
                result = await self.delete_host_backup(
                    hostname=hostname,
                    backup_path=backup['path'],
                    port=port,
                    username=username,
                    key_path=key_path,
                    cartella=backup_path
                )
                if result['success']:
                    deleted.append(backup['filename'])
                else:
                    errori.append(f"{backup['filename']}: {(result.get('error') or 'non riuscito').strip()[:200]}")
        
        if errori:
            logger.warning(
                "Conservazione dei backup di %s in %s: %s archivi non cancellati (%s)",
                hostname, backup_path, len(errori), errori[0],
            )
        return {
            "success": not errori,
            "errors": errori,
            "kept": kept,
            "deleted": deleted,
            "kept_count": len(kept),
            "deleted_count": len(deleted)
        }

    async def get_backup_file(
        self,
        hostname: str,
        backup_path: str,
        port: int = 22,
        username: str = "root",
        key_path: Optional[str] = None
    ) -> Optional[bytes]:
        """Recupera il contenuto di un file di backup."""
        return await ssh_service.read_remote_file(
            solo_file_vero=True,
            hostname=hostname,
            remote_path=backup_path,
            port=port,
            username=username,
            key_path=key_path
        )

    def _format_size(self, size: int) -> str:
        """Formatta dimensione in formato leggibile."""
        for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
            if size < 1024:
                return f"{size:.1f} {unit}"
            size /= 1024
        return f"{size:.1f} PB"


# Singleton
host_backup_service = HostBackupService()






async def notify_host_backup_result(
    job,
    node,
    *,
    status: str,
    duration: int,
    backup_name: Optional[str] = None,
    size_human: Optional[str] = None,
    error: Optional[str] = None,
    is_scheduled: bool = False,
) -> None:
    """Notifica esito job host backup secondo job.notify_mode (never|failure|always|daily)."""
    try:
        from services.notification_service import notification_service

        details = None
        if backup_name:
            details = (
                f"File: {backup_name}\n"
                f"Dimensione: {size_human or '—'}\n"
                f"Destinazione: {job.dest_path}\n"
                f"Retention: ultimi {job.keep_last} backup"
            )
        await notification_service.send_job_notification(
            job_name=job.name,
            status=status,
            source=f"{node.name}: configurazione host",
            destination=f"{node.name}:{job.dest_path}",
            duration=duration,
            error=error,
            details=details,
            job_id=job.id,
            is_scheduled=is_scheduled,
            notify_mode=job.notify_mode or "daily",
            transferred=size_human,
            job_type="host_backup",
            source_node_name=node.name,
            dest_node_name=node.name,
            notify_subject=job.notify_subject,
        )
    except Exception as exc:  # noqa: BLE001 — la notifica non deve rompere il run
        logger.warning("Notifica host_backup %s non inviata: %s", getattr(job, "id", "?"), exc)
