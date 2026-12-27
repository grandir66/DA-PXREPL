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


# Filesystem che stanno su un'altra macchina: solo lì l'archivio sopravvive al nodo.
_FS_DI_RETE = {
    "nfs", "nfs4", "cifs", "smb3", "smbfs", "ceph", "glusterfs",
    "fuse.sshfs", "fuse.glusterfs", "fuse.ceph", "fuse.rclone",
}


class ElencoNonLetto(Exception):
    """Il nodo non ha risposto: non vuol dire che non ci sono archivi."""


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
        if host_type not in ("pve", "pbs"):
            return {"success": False, "error": f"{hostname}: non riconosciuto né come PVE né come PBS"}
        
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
            if check_result.exit_code == -1:
                # Nodo muto a metà: il percorso saltato mancherebbe dall'archivio
                # senza che nessuno lo dica.
                return {
                    "success": False,
                    "error": f"Accesso SSH a {hostname} caduto leggendo {path}: "
                             f"{(check_result.stderr or '').strip()[:200]}"
                }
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
        backup_file = f"{dest_path}/{backup_name}.tar{'.gz' if compress else ''}{'.enc' if encrypt else ''}"
        result = await ssh_service.execute(
            hostname=hostname,
            command=self._comando_archivio(paths_str, backup_file, compress, encrypt_password if encrypt else None),
            port=port,
            username=username,
            key_path=key_path
        )
        dettaglio = "\n".join(
            r for r in (result.stderr or result.stdout or "").splitlines()
            if "Removing leading" not in r
        ).strip()[-500:]

        # tar esce con 1 quando un file cambia mentre lo legge (succede con
        # /etc/pve): l'archivio c'e' ed e' buono (DA-PX-04, 24/11/2026). Ogni
        # altro errore, di tar o di openssl, esce con un codice diverso.
        if not result.success and result.exit_code == 1:
            logger.warning(
                f"Backup config {hostname}: tar ha segnalato file cambiati durante "
                f"la lettura: {dettaglio[:300]}"
            )
        elif not result.success:
            return {
                "success": False,
                "error": f"Errore creazione backup (uscita {result.exit_code}): "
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

        if size == 0:
            return {
                "success": False,
                "error": "Errore creazione backup: archivio vuoto, assente o non verificabile sul nodo"
            }

        solo_sul_nodo = await self.solo_sul_nodo(
            hostname=hostname, cartella=dest_path, port=port, username=username, key_path=key_path)
        
        return {
            "success": True,
            "backup_file": backup_file,
            "backup_name": backup_name,
            "size": size,
            "size_human": self._format_size(size),
            "paths_backed_up": len(existing_paths),
            "encrypted": backup_file.endswith(".enc"),
            "compressed": compress,
            "solo_sul_nodo": solo_sul_nodo,
            "timestamp": timestamp
        }

    @staticmethod
    def _comando_archivio(paths_str: str, backup_file: str, compress: bool, password: Optional[str]) -> str:
        """Il comando che scrive l'archivio.

        Si scrive su `….parziale` e si rinomina solo se è venuto bene: un
        archivio a metà non prende mai il nome di uno buono e la conservazione
        non lo conta. Con la cifratura si guarda l'uscita di tar e quella di
        openssl (28/12/2026: prima contava solo openssl, e un errore di tar
        risultava un backup riuscito). Uscite: 0 bene, 1 file cambiati durante
        la lettura, 2 errore. La password resta visibile in `ps` sul nodo
        (residuo noto), ma non è iniettabile.
        """
        parziale, finale = shlex.quote(f"{backup_file}.parziale"), shlex.quote(backup_file)
        tar = "tar czf" if compress else "tar cf"
        if password:
            crea = (
                f"{tar} - {paths_str} | openssl enc -aes-256-cbc -salt -pbkdf2 "
                f"-pass pass:{shlex.quote(password)} -out {parziale}"
            )
        else:
            crea = f"{tar} {parziale} {paths_str}"
        script = (
            f'{crea}; s=("${{PIPESTATUS[@]}}"); '
            f'if [ "${{s[0]}}" -gt 1 ] || [ "${{s[1]:-0}}" -ne 0 ] || [ ! -s {parziale} ]; then '
            f'rm -f {parziale}; echo "archivio scartato: tar ${{s[0]}}, openssl ${{s[1]:-0}}" >&2; exit 2; fi; '
            f'mv -f {parziale} {finale} || {{ rm -f {parziale}; exit 2; }}; exit "${{s[0]}}"'
        )
        return f"bash -c {shlex.quote(script)}"

    async def solo_sul_nodo(
        self,
        hostname: str,
        cartella: str,
        port: int = 22,
        username: str = "root",
        key_path: Optional[str] = None
    ) -> Optional[bool]:
        """True se la cartella sta sui dischi del nodo, False se sta su un altro
        (NAS montato), None se non si riesce a sapere. Un NAS non montato dà
        True, ed è giusto: in quel momento l'archivio è finito sul nodo."""
        r = await ssh_service.execute(
            hostname=hostname,
            command=f"findmnt -n -o FSTYPE -T {shlex.quote(argomenti_sicuri.percorso_cartella(cartella))}",
            port=port, username=username, key_path=key_path,
        )
        righe = (r.stdout or "").split() if r.success else []
        return righe[-1].lower() not in _FS_DI_RETE if righe else None

    @staticmethod
    def frase_posizione(solo_sul_nodo: Optional[bool], node_name: str) -> str:
        """In coda al messaggio: dove sta l'archivio, se non è al sicuro altrove."""
        if solo_sul_nodo is False:
            return ""
        if solo_sul_nodo is None:
            return f" — non verificato se la copia sta fuori da {node_name}"
        return f" — ATTENZIONE: la copia è solo su {node_name}, se il nodo si guasta si perde anche lei"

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
        
        if not result.success:
            raise ElencoNonLetto(
                f"Archivi in {backup_path} non letti da {hostname}: "
                f"{(result.stderr or '').strip()[:200] or 'il nodo non ha risposto'}")

        backups = []
        if result.stdout:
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
                                "created_at": self._data_iso(archivio["quando"]),
                                "cartella": backup_path,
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
    def _data_iso(quando: str) -> Optional[str]:
        """L'ora nel nome è quella locale del server: si manda col suo fuso."""
        try:
            return datetime.strptime(quando, "%Y%m%d_%H%M%S").astimezone().isoformat()
        except ValueError:
            return None

    @staticmethod
    def frase_conservazione(esito: Optional[Dict]) -> str:
        """In coda al messaggio del job: solo se qualche archivio vecchio è rimasto."""
        if (esito or {}).get("in_attesa"):
            return (f" — conservazione in attesa di conferma nella pagina Backup host "
                    f"(job «{esito['in_attesa_job']}»): {esito['in_attesa']} archivi vecchi non toccati")
        errori = (esito or {}).get("errors") or []
        return f" — conservazione: {len(errori)} archivi non cancellati ({errori[0]})" if errori else ""

    async def piano_conservazione(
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
        Quali archivi si terrebbero e quali si toglierebbero, senza toccare niente.

        Si contano a parte PVE e PBS, e a parte gli archivi col nome del nodo e
        quelli senza (`proxmox-…`); questi si tolgono solo sotto /var/backups,
        perché in una cartella condivisa possono essere di un altro nodo.
        """
        backups = await self.list_host_backups(
            hostname=hostname, port=port, username=username, key_path=key_path,
            backup_path=backup_path, node_name=node_name
        )
        tenuti, da_togliere = [], []
        visti: Dict[tuple, int] = {}
        for backup in backups:
            gruppo = (backup['nodo'], backup['host_type'])
            posto = visti[gruppo] = visti.get(gruppo, 0) + 1
            incerto = backup['nodo'] == "proxmox" and not backup['path'].startswith('/var/backups/')
            (tenuti if posto <= keep_last or incerto else da_togliere).append(backup)
        return {"tenuti": tenuti, "da_togliere": da_togliere}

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
        """Applica la conservazione: toglie gli archivi di `piano_conservazione`."""
        deleted = []
        kept = []
        errori = []
        try:
            piano = await self.piano_conservazione(
                hostname=hostname, port=port, username=username, key_path=key_path,
                backup_path=backup_path, keep_last=keep_last, node_name=node_name)
            kept = [b['filename'] for b in piano["tenuti"]]
        except ElencoNonLetto as e:
            piano = {"da_togliere": []}
            errori.append(str(e))

        for backup in piano["da_togliere"]:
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
    note: str = "",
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
                + "".join(f"\n{n}" for n in note.split(" — ") if n)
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
