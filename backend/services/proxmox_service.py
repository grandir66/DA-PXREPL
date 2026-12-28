"""
Proxmox Service - Gestione VM e integrazione API Proxmox
"""

import asyncio
from typing import Optional, Dict, List, Tuple, Any
import logging
import json
import re
import shlex

from fastapi import HTTPException

from services.ssh_service import ssh_service, SSHResult
from services.pve_tags import ensure_vm_replication_tag, merge_tag_in_vm_config
from services.replica_identity import applica_identita_replica

logger = logging.getLogger(__name__)


def vm_disk_config_line(config: str, disk_name: str) -> Optional[str]:
    """Estrae la riga config Proxmox per un disco (es. ide2: local:iso/x.iso,media=cdrom)."""
    if not config or not disk_name:
        return None
    match = re.search(rf"^{re.escape(disk_name)}:\s*(.+)$", config, re.MULTILINE)
    if not match:
        return None
    return f"{disk_name}: {match.group(1)}"


def classify_vm_disk(
    disk_name: str,
    volume: str,
    config_line: Optional[str] = None,
) -> Dict[str, Any]:
    """Classifica un disco VM: replicabile ZFS vs ISO/cloudinit/vuoto."""
    vol_base = (volume or "").split(",")[0].strip().lower()
    line = (config_line or "").lower()

    if "cloudinit" in vol_base:
        return {"replicable": False, "is_iso": False, "kind": "cloudinit"}
    if vol_base in ("none", "") or vol_base.startswith("none/"):
        return {"replicable": False, "is_iso": False, "kind": "empty"}
    if "media=cdrom" in line:
        return {"replicable": False, "is_iso": True, "kind": "iso"}
    if vol_base.endswith(".iso") or vol_base.startswith("iso/") or "/iso/" in vol_base:
        return {"replicable": False, "is_iso": True, "kind": "iso"}

    return {"replicable": True, "is_iso": False, "kind": "disk"}


def disable_optical_media_in_config(config_content: str, vm_type: str = "qemu") -> str:
    """Svuota i drive CD-ROM/ISO nella config destinazione (none,media=cdrom)."""
    if vm_type != "qemu" or not config_content:
        return config_content

    def _blank_optical(match: re.Match) -> str:
        return f"{match.group(1)}: none,media=cdrom"

    updated = re.sub(
        r"^((?:ide|sata|scsi)\d+):\s*[^\n]*media=cdrom[^\n]*$",
        _blank_optical,
        config_content,
        flags=re.MULTILINE | re.IGNORECASE,
    )
    # Anche righe ISO senza media=cdrom esplicito nel parser ma con path .iso
    updated = re.sub(
        r"^((?:ide|sata|scsi)\d+):\s*[^\n]*\.iso[^\n]*$",
        _blank_optical,
        updated,
        flags=re.MULTILINE | re.IGNORECASE,
    )
    return updated


def prepara_config_replica(
    config_content: str,
    *,
    vmid: int,
    vm_type: str = "qemu",
    source_storage: Optional[str] = None,
    effective_dest_storage: Optional[str] = None,
    vm_name_suffix: Optional[str] = None,
    new_name: Optional[str] = None,
    force_cpu_host: bool = True,
    dest_node_bridges: Optional[List[str]] = None,
    dest_bridge: Optional[str] = None,
    dest_vlan: Optional[int] = None,
    source_hostname: Optional[str] = None,
    source_vmid: Optional[int] = None,
    storage_dei_volumi: Optional[Dict[str, str]] = None,
) -> Tuple[str, List[str]]:
    """Trasforma la config della VM sorgente in quella della replica.

    Funzione pura (nessun SSH): e' il pezzo di `register_vm` che decide COSA
    finisce nel `.conf` sul nodo di destinazione, estratto per poterlo provare
    senza un nodo. Ritorna (config, warnings).
    """
    warnings: List[str] = []

    # Identita' PRIMA di tutto: via le sezioni snapshot della sorgente (cosi'
    # i passi che seguono lavorano solo sulla sezione principale), uuid e
    # vmgenid derivati, onboot 0, originali nella description. Incidente DTS
    # 2026-09-21: repliche con lo stesso BIOS UUID della produzione, e Veeam
    # escludeva la produzione dal backup.
    config_content, _ = applica_identita_replica(
        config_content,
        vm_type=vm_type,
        source_hostname=source_hostname,
        source_vmid=source_vmid,
        vmid_replica=vmid,
    )

    config_content = disable_optical_media_in_config(config_content, vm_type)

    # Se abbiamo source_storage e dest_storage, sostituisci nella config
    if source_storage and effective_dest_storage and source_storage != effective_dest_storage:
        # Sostituisci il nome dello storage (es: zfs: -> ZFS-LARGE-replica:)
        config_content = config_content.replace(
            f"{source_storage}:", f"{effective_dest_storage}:"
        )

    # Dischi replicati: ognuno sullo storage dove il SUO job lo copia. La
    # sostituzione qui sopra conosce un nome solo, quello del primo disco.
    for volume, storage in (storage_dei_volumi or {}).items():
        config_content = re.sub(
            r"^((?:scsi|virtio|sata|ide|efidisk|tpmstate|mp)\d+|rootfs):(\s*)[^:,\s]+:"
            + re.escape(volume) + r"(?=,|\s|$)",
            lambda m, s=storage, v=volume: f"{m.group(1)}:{m.group(2)}{s}:{v}",
            config_content,
            flags=re.MULTILINE,
        )

    # Gestione Nome VM
    name_pattern = re.compile(r'^(name:\s*)(.+)$', re.MULTILINE)
    match = name_pattern.search(config_content)

    final_name = None
    original_name = None

    if match:
        original_name = match.group(2).strip()

    if new_name:
        final_name = new_name
    elif original_name and vm_name_suffix:
        # Original name exists, add suffix
        final_name = original_name + vm_name_suffix
    elif original_name:
        # Original name exists, no suffix requested
        final_name = original_name
    elif vm_name_suffix:
        # No original name found - this should not happen for valid VMs
        # Use a descriptive name instead of just ID
        final_name = f"replica-vm-{vmid}{vm_name_suffix}"
        warnings.append(f"Nome originale non trovato; assegnato nome: {final_name}")

    if final_name:
        # Sanitize name: replace underscores with dashes for compatibility
        final_name = final_name.replace('_', '-')

        if match:
            # Sostituisci linea esistente
            config_content = name_pattern.sub(f'name: {final_name}', config_content)
        else:
            # Aggiungi linea nome all'inizio
            config_content = f"name: {final_name}\n" + config_content

    # Forza CPU type a 'host' per compatibilità tra host diversi
    if force_cpu_host and vm_type == "qemu":
        cpu_pattern = re.compile(r'^cpu:\s*.+$', re.MULTILINE)
        if cpu_pattern.search(config_content):
            old_cpu = cpu_pattern.search(config_content).group(0)
            config_content = cpu_pattern.sub('cpu: host', config_content)
            warnings.append(f"CPU cambiata da '{old_cpu}' a 'cpu: host' per compatibilità")

    # Sostituzione bridge dest (se l'utente ha scelto un bridge
    # specifico nel wizard). Sostituisce TUTTE le occorrenze
    # di `bridge=...` nelle righe netN. Validato regex-safe.
    if dest_bridge:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.\-]*", dest_bridge):
            warnings.append(f"dest_bridge non valido, ignorato: {dest_bridge!r}")
        else:
            di_prima = dict(re.findall(r'^(net\d+):[^\n]*?\bbridge=([^,\s]+)', config_content, re.MULTILINE))
            if len(set(di_prima.values())) > 1:
                warnings.append(
                    "RETE: schede che erano su reti diverse finiscono tutte su "
                    f"'{dest_bridge}' ({', '.join(f'{n} era su {b}' for n, b in sorted(di_prima.items()))}): "
                    "da sistemare prima di accendere la replica"
                )
            config_content = re.sub(
                r'(^net\d+:[^\n]*?\bbridge=)[^,\s]+',
                rf'\g<1>{dest_bridge}',
                config_content,
                flags=re.MULTILINE,
            )

    # Sostituzione/aggiunta VLAN tag dest (se specificato).
    if dest_vlan is not None:
        try:
            vlan_int = int(dest_vlan)
            if not (1 <= vlan_int <= 4094):
                raise ValueError("vlan fuori range")
            def _apply_vlan(match: re.Match) -> str:
                line = match.group(0)
                if "tag=" in line:
                    return re.sub(r'\btag=\d+', f'tag={vlan_int}', line)
                return f"{line},tag={vlan_int}"
            config_content = re.sub(
                r'^net\d+:[^\n]+',
                _apply_vlan,
                config_content,
                flags=re.MULTILINE,
            )
        except Exception:
            warnings.append(f"dest_vlan non valido, ignorato: {dest_vlan!r}")

    config_content = merge_tag_in_vm_config(config_content)

    # Verifica bridge di rete (warning se non disponibile sul dest)
    if dest_node_bridges:
        net_pattern = re.compile(r'^(net\d+):.+bridge=([^,\s]+)', re.MULTILINE)
        for match in net_pattern.finditer(config_content):
            net_iface = match.group(1)
            bridge = match.group(2)
            if bridge not in dest_node_bridges:
                warnings.append(
                    f"RETE: {net_iface} usa bridge '{bridge}' "
                    f"che non esiste sul nodo destinazione. "
                    f"Bridge disponibili: {', '.join(dest_node_bridges)}"
                )
    return config_content, warnings


class ProxmoxService:
    """Servizio per integrazione con Proxmox VE"""
    
    async def get_vm_list(
        self,
        hostname: str,
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> List[Dict]:
        """Ottiene la lista delle VM (qemu) sul nodo"""
        
        result = await ssh_service.execute(
            hostname=hostname,
            command="qm list 2>/dev/null | tail -n +2",
            port=port,
            username=username,
            key_path=key_path
        )
        
        vms = []
        if result.success:
            for line in result.stdout.strip().split('\n'):
                if line:
                    # Format: VMID NAME STATUS MEM BOOTDISK PID
                    parts = line.split()
                    if len(parts) >= 3:
                        vms.append({
                            "vmid": int(parts[0]),
                            "name": parts[1],
                            "status": parts[2],
                            "type": "qemu"
                        })
        
        return vms
    
    async def get_container_list(
        self,
        hostname: str,
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> List[Dict]:
        """Ottiene la lista dei container LXC sul nodo"""
        
        result = await ssh_service.execute(
            hostname=hostname,
            command="pct list 2>/dev/null | tail -n +2",
            port=port,
            username=username,
            key_path=key_path
        )
        
        containers = []
        if result.success:
            for line in result.stdout.strip().split('\n'):
                if line:
                    # Format: VMID STATUS LOCK NAME
                    parts = line.split()
                    if len(parts) >= 2:
                        containers.append({
                            "vmid": int(parts[0]),
                            "status": parts[1],
                            "name": parts[3] if len(parts) >= 4 else f"CT{parts[0]}",
                            "type": "lxc"
                        })
        
        return containers
    
    async def get_all_guests(
        self,
        hostname: str,
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> List[Dict]:
        """Ottiene tutte le VM e i container"""
        vms = await self.get_vm_list(hostname, port, username, key_path)
        containers = await self.get_container_list(hostname, port, username, key_path)
        return vms + containers
    
    async def get_vm_config(
        self,
        hostname: str,
        vmid: int,
        vm_type: str = "qemu",
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> Tuple[bool, str]:
        cmd = "qm" if vm_type == "qemu" else "pct"
        
        result = await ssh_service.execute(
            hostname=hostname,
            command=f"{cmd} config {vmid}",
            port=port,
            username=username,
            key_path=key_path
        )
        
        return result.success, result.stdout

    async def get_snapshots(
        self,
        hostname: str,
        vmid: int,
        vm_type: str = "qemu",
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa",
        raise_on_error: bool = False,
    ) -> List[Dict]:
        """Ottiene lista snapshot VM.

        Con ``raise_on_error=True`` (usato dalla retention) un fallimento del
        comando di listing solleva RuntimeError invece di ritornare ``[]`` — così
        un errore non viene scambiato per "nessuno snapshot" (bug C-07/B4)."""
        cmd_base = "qm" if vm_type == "qemu" else "pct"
        # qm listsnapshot <vmid> non ha output json nativo facile, ma proviamo a parsarle
        # Output tipico:
        # parent        pre-suspend     2023-01-01 10:00:00   description
        # current                                             
        
        # Purtroppo 'qm listsnapshot' è ostico da parsare.
        # Meglio usare config file parsing se possibile, ma qm listsnapshot mostra la struttura ad albero.
        # Per semplicità V2, usiamo lista piatta dai config o qm listsnapshot.
        
        # Usiamo pvesh che ha output json
        # pvesh get /nodes/{node}/qemu/{vmid}/snapshot --output-format json
        
        # Bisogna prima trovare il node name dal hostname?
        # get_snapshot usa SSH, pvesh richiede node name, non hostname (hostname network).
        # Se siamo su hostname, possiamo usare 'hostname' command per sapere il nome nodo, oppure assumiamo hostname ~= nodename
        # Oppure usiamo qm listsnapshot e parsiamo le righe.
        
        # Tentativo con pvesh assumendo esecuzione locale o che hostname corrisponda
        # Ma ssh_service esegue su 'hostname'.
        # Usiamo qm listsnapshot
        
        result = await ssh_service.execute(
            hostname=hostname,
            command=f"{cmd_base} listsnapshot {vmid}",
            port=port,
            username=username,
            key_path=key_path
        )
        
        snapshots = []
        if result.success:
            lines = result.stdout.strip().split('\n')
            # Skip header? qm listsnapshot header: "`name` `date/time` `parent` `description`?" NO
            # It prints a tree.
            # `current` line is the current state.
            
            for line in lines:
                if "`->`" in line or "current" in line:
                    # Tree view visualization characters handling might be complex
                    pass
                
                parts = line.split()
                if len(parts) >= 2:
                    # Very basic parsing
                    name = parts[0]
                    if name == "current": continue
                    
                    # Try to finding date info?
                    # This is unreliable. 
                    pass
        
        # Better approach: pvesh via SSH
        # We need the local nodename. 'uname -n' or 'hostname'.
        node_name_res = await ssh_service.execute(hostname, "hostname", port, username, key_path)
        node_name = node_name_res.stdout.strip() if node_name_res.success else "localhost"
        
        pvesh_cmd = f"pvesh get /nodes/{node_name}/{'qemu' if vm_type == 'qemu' else 'lxc'}/{vmid}/snapshot --output-format json"
        res = await ssh_service.execute(hostname, pvesh_cmd, port, username, key_path)

        if not res.success:
            if raise_on_error:
                raise RuntimeError(
                    f"Listing snapshot fallito per VM {vmid} su {hostname}: "
                    f"{(res.stderr or res.stdout or 'errore sconosciuto').strip()[:300]}"
                )
            return snapshots

        if res.stdout.strip():
            try:
                snapshots = json.loads(res.stdout)
                # Filter 'current' entry usually returned
                snapshots = [s for s in snapshots if s.get('name') != 'current']
            except Exception as exc:
                if raise_on_error:
                    raise RuntimeError(
                        f"Output listing snapshot non interpretabile per VM {vmid}: {exc}"
                    )

        return snapshots

    
    async def get_vm_config_file(
        self,
        hostname: str,
        vmid: int,
        vm_type: str = "qemu",
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> Tuple[bool, str]:
        """Ottiene il file di configurazione raw della VM"""
        
        if vm_type == "qemu":
            config_path = f"/etc/pve/qemu-server/{vmid}.conf"
        else:
            config_path = f"/etc/pve/lxc/{vmid}.conf"
        
        result = await ssh_service.execute(
            hostname=hostname,
            command=f"cat {config_path}",
            port=port,
            username=username,
            key_path=key_path
        )
        
        return result.success, result.stdout
    
    async def get_vm_disks_with_size(
        self,
        hostname: str,
        vmid: int,
        vm_type: str = "qemu",
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> List[Dict]:
        """
        Ottiene tutti i dischi di una VM con dimensioni e dataset ZFS.
        Ritorna lista di dict con: disk_name, storage, volume, dataset, size, size_bytes
        """
        
        success, config = await self.get_vm_config(hostname, vmid, vm_type, port, username, key_path)
        
        if not success:
            return []
        
        # Pattern per dischi QEMU: scsi0: local-zfs:vm-100-disk-0,size=32G
        # Pattern per dischi LXC: mp0: local-zfs:subvol-100-disk-0,mp=/mnt/data,size=8G
        if vm_type == "qemu":
            # efidisk/tpmstate: senza, la replica di una VM UEFI non parte (DTS, 21/12/2026)
            disk_pattern = r'((?:scsi|sata|virtio|ide|efidisk|tpmstate)\d+):\s*(\S+?):(\S+?)(?:,|$)'
        else:
            disk_pattern = r'((?:rootfs|mp)\d*):\s*(\S+?):(\S+?)(?:,|$)'
        
        matches = re.findall(disk_pattern, config)
        disks = []
        
        for disk_name, storage, volume in matches:
            line = vm_disk_config_line(config, disk_name)
            meta = classify_vm_disk(disk_name, volume, line)
            if not meta["replicable"]:
                disks.append(
                    {
                        "disk_name": disk_name,
                        "storage": storage,
                        "volume": volume.split(",")[0],
                        "dataset": None,
                        "size": "N/A",
                        "size_bytes": 0,
                        **meta,
                    }
                )
                continue
            
            disk_info = {
                "disk_name": disk_name,
                "storage": storage,
                "volume": volume,
                "dataset": None,
                "size": "N/A",
                "size_bytes": 0,
                **meta,
            }
            
            # Ottieni il path ZFS dello storage
            storage_result = await ssh_service.execute(
                hostname=hostname,
                command=f"pvesm path {storage}:{volume} 2>/dev/null",
                port=port,
                username=username,
                key_path=key_path
            )
            
            if storage_result.success and storage_result.stdout.strip():
                # Il path è tipo /dev/zvol/poolname/data/vm-100-disk-0
                # o /poolname/data/subvol-100-disk-0 per LXC
                path = storage_result.stdout.strip()
                
                # Estrai il dataset ZFS dal path
                if path.startswith('/dev/zvol/'):
                    dataset = path.replace('/dev/zvol/', '')
                elif disk_name.startswith(("efidisk", "tpmstate")):
                    # Su LVM o file non è replicabile: un job con un dataset
                    # inventato fallirebbe e fermerebbe gli altri dischi.
                    dataset = None
                elif path.startswith('/'):
                    # Per subvol LXC, cerca il dataset
                    dataset = path.lstrip('/')
                else:
                    dataset = None
                
                if dataset:
                    disk_info["dataset"] = dataset
                    
                    # Ottieni la dimensione del dataset/zvol
                    size_result = await ssh_service.execute(
                        hostname=hostname,
                        command=f"zfs get -Hp -o value used,volsize,referenced {dataset} 2>/dev/null | head -1",
                        port=port,
                        username=username,
                        key_path=key_path
                    )
                    
                    if size_result.success and size_result.stdout.strip():
                        try:
                            size_bytes = int(size_result.stdout.strip().split()[0])
                            disk_info["size_bytes"] = size_bytes
                            disk_info["size"] = self._format_size(size_bytes)
                        except:
                            pass
            
            disks.append(disk_info)
        
        return disks
    
    def _format_size(self, size_bytes: int) -> str:
        """Formatta dimensione in formato human-readable"""
        for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
            if size_bytes < 1024:
                return f"{size_bytes:.1f} {unit}"
            size_bytes /= 1024
        return f"{size_bytes:.1f} PB"

    async def get_node_bridges(
        self,
        hostname: str,
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> List[str]:
        """Ottiene la lista dei bridge di rete disponibili sul nodo"""
        
        result = await ssh_service.execute(
            hostname=hostname,
            command="ip link show type bridge | grep -oP '(?<=: )vmbr[^:@]+' | sort -u",
            port=port,
            username=username,
            key_path=key_path
        )
        
        bridges = []
        if result.success and result.stdout.strip():
            bridges = [b.strip() for b in result.stdout.strip().split('\n') if b.strip()]
        
        return bridges

    async def get_node_cpu_info(
        self,
        hostname: str,
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> Dict:
        """Ottiene informazioni sulla CPU del nodo"""
        
        result = await ssh_service.execute(
            hostname=hostname,
            command="lscpu | grep -E 'Model name|Flags' | head -2",
            port=port,
            username=username,
            key_path=key_path
        )
        
        cpu_info = {
            "model": "Unknown",
            "supports_avx512": False,
            "supports_avx2": False
        }
        
        if result.success and result.stdout.strip():
            for line in result.stdout.strip().split('\n'):
                if 'Model name' in line:
                    cpu_info["model"] = line.split(':')[1].strip() if ':' in line else "Unknown"
                if 'Flags' in line:
                    flags = line.lower()
                    cpu_info["supports_avx512"] = 'avx512' in flags
                    cpu_info["supports_avx2"] = 'avx2' in flags
        
        return cpu_info

    async def get_vm_network_bridges(
        self,
        hostname: str,
        vmid: int,
        vm_type: str = "qemu",
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> List[str]:
        """Ottiene i bridge di rete usati da una VM"""
        
        success, config = await self.get_vm_config(hostname, vmid, vm_type, port, username, key_path)
        
        if not success:
            return []
        
        # Cerca pattern: net0: virtio=...,bridge=vmbr0,...
        bridge_pattern = r'bridge=([^,\s]+)'
        bridges = re.findall(bridge_pattern, config)
        
        return list(set(bridges))

    async def get_vm_cpu_type(
        self,
        hostname: str,
        vmid: int,
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> str:
        """Ottiene il tipo di CPU configurato per una VM"""
        
        success, config = await self.get_vm_config(hostname, vmid, "qemu", port, username, key_path)
        
        if not success:
            return "host"
        
        # Cerca pattern: cpu: x86-64-v4
        cpu_pattern = r'^cpu:\s*(.+)$'
        match = re.search(cpu_pattern, config, re.MULTILINE)
        
        return match.group(1).strip() if match else "host"

    async def find_vm_dataset(
        self,
        hostname: str,
        vmid: int,
        vm_type: str = "qemu",
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa",
        solo_certi: bool = False,
    ) -> List[str]:
        """Trova i dataset ZFS associati a una VM.

        `solo_certi`, per chi poi scrive: se un disco si trova solo per nome e
        quel nome sta su più pool (l'originale e la sua replica), ci si ferma."""
        
        # Prima ottieni la config per trovare gli storage
        success, config = await self.get_vm_config(hostname, vmid, vm_type, port, username, key_path)
        
        if not success:
            return []
        
        # Cerca pattern disco (es: scsi0: local-zfs:vm-100-disk-0,size=10241M)
        disk_pattern = r'((?:scsi|sata|virtio|ide|efidisk|tpmstate|mp)\d+):\s*(\S+):(\S+)'
        disk_matches = re.findall(disk_pattern, config)
        
        datasets = []
        
        for disk_name, storage, disk_name_raw in disk_matches:
            vol = disk_name_raw.split(",")[0]
            line = vm_disk_config_line(config, disk_name)
            if not classify_vm_disk(disk_name, vol, line)["replicable"]:
                continue
            disk_name = vol
            dataset_found = False
            
            # Trova il path ZFS dello storage
            result = await ssh_service.execute(
                hostname=hostname,
                command=f"pvesm status -storage {storage} 2>/dev/null | grep -E 'zfspool|dir'",
                port=port,
                username=username,
                key_path=key_path
            )
            
            if result.success and "zfspool" in result.stdout:
                # È uno storage ZFS, trova il dataset
                result2 = await ssh_service.execute(
                    hostname=hostname,
                    command=f"pvesm path {storage}:{disk_name} 2>/dev/null",
                    port=port,
                    username=username,
                    key_path=key_path
                )
                
                if result2.success:
                    # Output format: /dev/zvol/rpool/data/vm-100-disk-0
                    path = result2.stdout.strip()
                    if path.startswith("/dev/zvol/"):
                        dataset = path.replace("/dev/zvol/", "")
                        datasets.append(dataset)
                        dataset_found = True
                    elif path.startswith("/"):
                        # Potrebbe essere un dataset montato
                        result3 = await ssh_service.execute(
                            hostname=hostname,
                            command=f"zfs list -H -o name {path} 2>/dev/null",
                            port=port,
                            username=username,
                            key_path=key_path
                        )
                        if result3.success:
                            datasets.append(result3.stdout.strip())
                            dataset_found = True
            
            # Fallback: se lo storage non è registrato o non trovato, cerca direttamente il dataset ZFS
            if not dataset_found:
                # Cerca dataset che corrispondono al nome del disco (es: vm-667-disk-0)
                result_fallback = await ssh_service.execute(
                    hostname=hostname,
                    command=f"zfs list -H -o name 2>/dev/null | grep -E '{disk_name}$|/{disk_name}$' | head -5",
                    port=port,
                    username=username,
                    key_path=key_path
                )
                if solo_certi and len((result_fallback.stdout or "").split()) > 1:
                    raise HTTPException(
                        status_code=409,
                        detail=f"Il disco {disk_name} della VM {vmid} ha lo stesso nome su più pool: niente è stato toccato",
                    )
                if result_fallback.success and result_fallback.stdout.strip():
                    for line in result_fallback.stdout.strip().split('\n'):
                        if line.strip() and line.strip() not in datasets:
                            datasets.append(line.strip())
        
        # Aggiungi anche il parent dataset se esiste (es: rpool/data)
        if datasets:
            parent = "/".join(datasets[0].split("/")[:-1])
            if parent and parent not in datasets:
                # Verifica se il parent contiene subvol per la VM
                result = await ssh_service.execute(
                    hostname=hostname,
                    # Il trattino dopo l'id e la fine della riga servono: senza, la
                    # VM 100 prendeva anche i dischi della 1000 (26/12/2026).
                    command=f"zfs list -r -H -o name {parent} 2>/dev/null | grep -E '/(vm|subvol|base)-{int(vmid)}-[^/]*$'",
                    port=port,
                    username=username,
                    key_path=key_path
                )
                if result.success:
                    for line in result.stdout.strip().split('\n'):
                        if re.search(rf"/(vm|subvol|base)-{int(vmid)}-[^/]*$", line) and line not in datasets:
                            datasets.append(line)
        
        return sorted(set(datasets))
    
    @staticmethod
    def derive_zfs_storage_name(storage_name: Optional[str], zfs_pool: str) -> str:
        """Nome storage Proxmox coerente con il dataset ZFS usato dalla replica."""
        from services.zfs_naming import derive_zfs_storage_name as _derive

        return _derive(storage_name, zfs_pool)

    async def get_storage_zfs_pool(
        self,
        hostname: str,
        storage_name: str,
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa",
    ) -> Optional[str]:
        """Legge il pool/dataset ZFS configurato per uno storage Proxmox."""
        # pvesm config non esiste su tutte le versioni PVE; storage.cfg è l'API stabile.
        safe_name = storage_name.replace("'", "'\\''")
        result = await ssh_service.execute(
            hostname=hostname,
            command=(
                f"grep -A8 '^zfspool: {safe_name}$' /etc/pve/storage.cfg 2>/dev/null "
                f"| awk '/^\\tpool /{{print $2; exit}}'"
            ),
            port=port,
            username=username,
            key_path=key_path,
            timeout=15,
        )
        pool = (result.stdout or "").strip()
        return pool or None

    async def ensure_zfs_storage(
        self,
        hostname: str,
        storage_name: str,
        zfs_pool: str,
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> Tuple[bool, str]:
        """
        Verifica/crea uno storage ZFS in Proxmox.
        Necessario per registrare VM con dischi in dataset personalizzati.
        """
        existing_pool = await self.get_storage_zfs_pool(
            hostname, storage_name, port, username, key_path
        )
        if existing_pool:
            if existing_pool == zfs_pool:
                return True, f"Storage {storage_name} già configurato su {zfs_pool}"
            return False, (
                f"Storage '{storage_name}' punta a '{existing_pool}' ma servirebbe "
                f"'{zfs_pool}'. Usare storage '{self.derive_zfs_storage_name(storage_name, zfs_pool)}'."
            )
        
        # Crea lo storage ZFS
        # Il formato del pool può essere "pool" o "pool/dataset"
        create_cmd = f"pvesm add zfspool {storage_name} --pool {zfs_pool} --content images,rootdir --sparse 1"
        result = await ssh_service.execute(
            hostname=hostname,
            command=create_cmd,
            port=port,
            username=username,
            key_path=key_path
        )
        
        err = (result.stderr or "") + (result.stdout or "")
        if result.success or "already exists" in err or "already defined" in err:
            existing_pool = await self.get_storage_zfs_pool(
                hostname, storage_name, port, username, key_path
            )
            if existing_pool == zfs_pool:
                return True, f"Storage {storage_name} già configurato su {zfs_pool}"
            if existing_pool:
                return False, (
                    f"Storage '{storage_name}' punta a '{existing_pool}' ma servirebbe "
                    f"'{zfs_pool}'"
                )
            return True, f"Storage {storage_name} creato/verificato"
        return False, f"Errore creazione storage: {result.stderr}"

    async def register_vm(
        self,
        hostname: str,
        vmid: int,
        vm_type: str = "qemu",
        config_content: Optional[str] = None,
        source_storage: Optional[str] = None,
        dest_storage: Optional[str] = None,
        dest_zfs_pool: Optional[str] = None,
        vm_name_suffix: Optional[str] = None,
        new_name: Optional[str] = None,  # Override completo del nome
        force_cpu_host: bool = True,
        dest_node_bridges: Optional[List[str]] = None,
        dest_bridge: Optional[str] = None,    # Override bridge per TUTTE le netN
        dest_vlan: Optional[int] = None,      # Override VLAN tag (None = invariato)
        source_hostname: Optional[str] = None,  # Nodo sorgente (per la description della replica)
        source_vmid: Optional[int] = None,      # VMID sorgente (idem)
        dischi_replicati: Optional[List[Tuple[str, Optional[str], str]]] = None,  # (volume, storage, dataset padre) per disco
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> Tuple[bool, str, List[str]]:
        """
        Registra una VM replicata su Proxmox
        
        Se config_content è fornito, crea il file di configurazione.
        Se dest_storage è specificato, sostituisce lo storage nella config.
        Se dest_zfs_pool è specificato, crea lo storage se non esiste.
        Se vm_name_suffix è specificato, aggiunge il suffisso al nome della VM.
        Se new_name è specificato, imposta il nome della VM (sovrascrive suffix).
        Se force_cpu_host è True, cambia il tipo CPU a 'host'.
        
        Ritorna: (success, message, warnings)
        """
        warnings = []
        
        if vm_type == "qemu":
            config_path = f"/etc/pve/qemu-server/{vmid}.conf"
        else:
            config_path = f"/etc/pve/lxc/{vmid}.conf"
        
        # Validazione difensiva del VMID (no shell injection)
        try:
            vmid_int = int(vmid)
        except (TypeError, ValueError):
            return False, f"VMID non valido: {vmid!r}", []
        if vmid_int < 100 or vmid_int > 999999999:
            return False, f"VMID fuori range: {vmid_int}", []

        # Verifica esistenza VMID + presenza file config in un'unica
        # call. La presenza di un .conf gia' esistente blocca la
        # scrittura (evita sovrascritture mute).
        check_cmd = (
            f"qm status {vmid_int} 2>/dev/null; "
            f"pct status {vmid_int} 2>/dev/null; "
            f"test -f /etc/pve/qemu-server/{vmid_int}.conf "
            f"  -o -f /etc/pve/lxc/{vmid_int}.conf "
            f"&& echo existing-config"
        )
        result = await ssh_service.execute(
            hostname=hostname,
            command=check_cmd,
            port=port,
            username=username,
            key_path=key_path
        )

        if result.success and (
            "status:" in result.stdout
            or "running" in result.stdout
            or "stopped" in result.stdout
            or "existing-config" in result.stdout
        ):
            return False, f"VMID {vmid_int} già in uso su questo nodo", []

        # Verifica esistenza dello storage destinazione: evita config
        # orphan. Se abbiamo dest_zfs_pool proviamo a crearlo nello step
        # successivo (ensure_zfs_storage), altrimenti warning.
        if dest_storage:
            stor_check = await ssh_service.execute(
                hostname=hostname,
                command=f"pvesm status --storage {dest_storage} 2>/dev/null | tail -n +2 | wc -l",
                port=port, username=username, key_path=key_path,
            )
            count = (stor_check.stdout or "0").strip()
            if not stor_check.success or count == "0":
                if not dest_zfs_pool:
                    warnings.append(
                        f"Storage destinazione '{dest_storage}' non trovato sul nodo (creare prima della replica)"
                    )
        
        # Se abbiamo un dest_storage e dest_zfs_pool, creiamo/verifichiamo lo storage
        effective_dest_storage = dest_storage
        if dest_storage and dest_zfs_pool:
            effective_dest_storage = self.derive_zfs_storage_name(dest_storage, dest_zfs_pool)

        if effective_dest_storage and dest_zfs_pool:
            storage_ok, storage_msg = await self.ensure_zfs_storage(
                hostname=hostname,
                storage_name=effective_dest_storage,
                zfs_pool=dest_zfs_pool,
                port=port,
                username=username,
                key_path=key_path
            )
            if not storage_ok:
                return False, f"Errore storage: {storage_msg}", []
        
        storage_dei_volumi: Dict[str, str] = {}
        gia_pronti = {(effective_dest_storage, dest_zfs_pool)}
        for volume, storage, pool in dischi_replicati or []:
            if not (volume and storage and pool and dest_zfs_pool):
                continue
            nome_storage = self.derive_zfs_storage_name(storage, pool)
            if (nome_storage, pool) not in gia_pronti:
                pronto, nota = await self.ensure_zfs_storage(
                    hostname=hostname, storage_name=nome_storage, zfs_pool=pool,
                    port=port, username=username, key_path=key_path,
                )
                if not pronto:
                    return False, f"Errore storage: {nota}", []
                gia_pronti.add((nome_storage, pool))
            storage_dei_volumi[volume] = nome_storage

        if config_content:
            config_content, warnings_config = prepara_config_replica(
                config_content,
                vmid=vmid,
                vm_type=vm_type,
                source_storage=source_storage,
                effective_dest_storage=effective_dest_storage,
                vm_name_suffix=vm_name_suffix,
                new_name=new_name,
                force_cpu_host=force_cpu_host,
                dest_node_bridges=dest_node_bridges,
                dest_bridge=dest_bridge,
                dest_vlan=dest_vlan,
                source_hostname=source_hostname,
                source_vmid=source_vmid,
                storage_dei_volumi=storage_dei_volumi,
            )
            warnings.extend(warnings_config)

            # Crea il file di configurazione
            cmd = f"""
mkdir -p $(dirname {config_path})
cat > {config_path} << 'VMCONF_EOF'
{config_content}
VMCONF_EOF
echo "Configuration created"
"""
            result = await ssh_service.execute(
                hostname=hostname,
                command=cmd,
                port=port,
                username=username,
                key_path=key_path
            )
            
            if not result.success:
                return False, f"Errore creazione config: {result.stderr}", warnings
        
        # Verifica registrazione
        verify_cmd = f"{'qm' if vm_type == 'qemu' else 'pct'} status {vmid}"
        result = await ssh_service.execute(
            hostname=hostname,
            command=verify_cmd,
            port=port,
            username=username,
            key_path=key_path
        )
        
        if result.success:
            tag_ok, tag_msg = await ensure_vm_replication_tag(
                ssh_service,
                hostname=hostname,
                vmid=vmid_int,
                vm_type=vm_type,
                port=port,
                username=username,
                key_path=key_path,
            )
            if not tag_ok:
                warnings.append(tag_msg)
            return True, f"VM {vmid} registrata con successo", warnings
        else:
            return False, f"Verifica fallita: {result.stderr}", warnings
    
    async def unregister_vm(
        self,
        hostname: str,
        vmid: int,
        vm_type: str = "qemu",
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> Tuple[bool, str]:
        """
        Rimuove la registrazione di una VM (senza eliminare i dati)
        """
        
        # Prima verifica che sia spenta
        cmd = "qm" if vm_type == "qemu" else "pct"
        
        result = await ssh_service.execute(
            hostname=hostname,
            command=f"{cmd} status {vmid}",
            port=port,
            username=username,
            key_path=key_path
        )
        
        if "running" in result.stdout:
            return False, "La VM deve essere spenta prima della rimozione"
        
        # Rimuovi solo il file config (non i dati)
        if vm_type == "qemu":
            config_path = f"/etc/pve/qemu-server/{vmid}.conf"
        else:
            config_path = f"/etc/pve/lxc/{vmid}.conf"
        
        result = await ssh_service.execute(
            hostname=hostname,
            command=f"rm -f {config_path}",
            port=port,
            username=username,
            key_path=key_path
        )
        
        if result.success:
            return True, f"VM {vmid} deregistrata (dati mantenuti)"
        return False, result.stderr
    
    async def unlock_guest(
        self,
        hostname: str,
        vmid: int,
        vm_type: str = "qemu",
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> Tuple[bool, str]:
        """
        Sblocca una VM/CT bloccata.
        Utile dopo operazioni fallite (backup, migration, snapshot).
        Port of ProxmoxScripts/VirtualMachines/Operations/BulkUnlock.sh
        """
        cmd = "qm" if vm_type == "qemu" else "pct"
        
        # Prima verifica lo stato di lock
        check_result = await ssh_service.execute(
            hostname=hostname,
            command=f"{cmd} config {vmid} 2>/dev/null | grep -E '^lock:'",
            port=port,
            username=username,
            key_path=key_path
        )
        
        if check_result.success and check_result.stdout.strip():
            lock_type = check_result.stdout.strip().split(':')[1].strip() if ':' in check_result.stdout else "unknown"
            logger.info(f"VM {vmid} is locked with: {lock_type}")
        else:
            return True, f"VM {vmid} non è bloccata"
        
        # Esegui unlock
        result = await ssh_service.execute(
            hostname=hostname,
            command=f"{cmd} unlock {vmid}",
            port=port,
            username=username,
            key_path=key_path
        )
        
        if result.success:
            return True, f"VM {vmid} sbloccata (era: {lock_type})"
        else:
            return False, f"Errore unlock: {result.stderr}"

    async def bulk_unlock_guests(
        self,
        hostname: str,
        guest_ids: list,
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> Dict[str, Any]:
        """
        Sblocca multiple VM/CT in bulk.
        Ritorna risultato aggregato.
        """
        results = {
            "success": [],
            "failed": [],
            "skipped": [],
            "total": len(guest_ids)
        }
        
        for guest_id in guest_ids:
            # Determina tipo (VM o CT)
            vmid = int(guest_id) if isinstance(guest_id, str) else guest_id
            
            # Prova prima come VM
            vm_type = "qemu"
            check = await ssh_service.execute(
                hostname=hostname,
                command=f"qm status {vmid} 2>/dev/null",
                port=port,
                username=username,
                key_path=key_path
            )
            
            if not check.success or "does not exist" in check.stderr:
                # Prova come CT
                vm_type = "lxc"
                check = await ssh_service.execute(
                    hostname=hostname,
                    command=f"pct status {vmid} 2>/dev/null",
                    port=port,
                    username=username,
                    key_path=key_path
                )
            
            if not check.success:
                results["skipped"].append({"id": vmid, "reason": "Guest not found"})
                continue
            
            success, message = await self.unlock_guest(
                hostname=hostname,
                vmid=vmid,
                vm_type=vm_type,
                port=port,
                username=username,
                key_path=key_path
            )
            
            if success:
                results["success"].append({"id": vmid, "message": message})
            else:
                results["failed"].append({"id": vmid, "error": message})
        
        return results
    
    async def get_next_vmid(
        self,
        hostname: str,
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> int:
        """Ottiene il prossimo VMID disponibile"""
        
        result = await ssh_service.execute(
            hostname=hostname,
            command="pvesh get /cluster/nextid",
            port=port,
            username=username,
            key_path=key_path
        )
        
        if result.success:
            try:
                return int(result.stdout.strip())
            except ValueError:
                pass
        
        # Fallback: trova manualmente
        result = await ssh_service.execute(
            hostname=hostname,
            command="(qm list 2>/dev/null; pct list 2>/dev/null) | awk '{print $1}' | sort -n | tail -1",
            port=port,
            username=username,
            key_path=key_path
        )
        
        if result.success and result.stdout.strip():
            try:
                return int(result.stdout.strip()) + 1
            except ValueError:
                pass
        
        return 100  # Default
    
    async def get_vm_full_details(
        self,
        hostname: str,
        node_name: Optional[str] = None,
        vmid: int = 0,
        vm_type: str = "qemu",
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> Dict[str, Any]:
        """
        Raccolta dettagli completi VM usando pvesh.
        Include: config, status, agent data, snapshots, IP addresses.
        Ispirato a Proxreporter.
        """
        result = {
            "vmid": vmid,
            "name": f"VM-{vmid}",
            "vm_type": vm_type,
            "status": "unknown",
            "config": {},
            "runtime": {},
            "disks": [],
            "networks": [],
            "ip_addresses": {"ipv4": [], "ipv6": [], "all": []},
            "snapshots": {"count": 0, "list": []},
            "agent": {"enabled": False, "version": None}
        }
        
        # Ottieni node name se non fornito
        if not node_name:
            cmd = "hostname"
            hostname_result = await ssh_service.execute(hostname, cmd, port, username, key_path)
            node_name = hostname_result.stdout.strip() if hostname_result.success else hostname
        
        # Config via pvesh
        cmd = f"pvesh get /nodes/{node_name}/{vm_type}/{vmid}/config --output-format json 2>/dev/null"
        config_result = await ssh_service.execute(hostname, cmd, port, username, key_path)
        
        if config_result.success and config_result.stdout.strip():
            try:
                config_data = json.loads(config_result.stdout)
                result["config"] = config_data
                result["name"] = config_data.get("name", f"VM-{vmid}")
            except json.JSONDecodeError:
                logger.warning(f"Errore parsing config JSON per VM {vmid}")
        
        # Status via pvesh
        cmd = f"pvesh get /nodes/{node_name}/{vm_type}/{vmid}/status/current --output-format json 2>/dev/null"
        status_result = await ssh_service.execute(hostname, cmd, port, username, key_path)
        
        if status_result.success and status_result.stdout.strip():
            try:
                status_data = json.loads(status_result.stdout)
                result["status"] = status_data.get("status", "unknown")
                result["runtime"] = {
                    "cpu": status_data.get("cpu", 0),
                    "cpu_percent": status_data.get("cpu", 0),
                    "mem": status_data.get("mem", 0),
                    "mem_used_mb": status_data.get("mem", 0) / (1024 * 1024) if status_data.get("mem") else 0,
                    "maxmem": status_data.get("maxmem", 0),
                    "mem_total_mb": status_data.get("maxmem", 0) / (1024 * 1024) if status_data.get("maxmem") else 0,
                    "uptime": status_data.get("uptime", 0),
                    "uptime_seconds": status_data.get("uptime", 0),
                    "diskread": status_data.get("diskread", 0),
                    "diskread_bytes": status_data.get("diskread", 0),
                    "diskwrite": status_data.get("diskwrite", 0),
                    "diskwrite_bytes": status_data.get("diskwrite", 0),
                    "netin": status_data.get("netin", 0),
                    "netin_bytes": status_data.get("netin", 0),
                    "netout": status_data.get("netout", 0),
                    "netout_bytes": status_data.get("netout", 0),
                    "balloon": status_data.get("balloon", 0),
                    "balloon_mb": status_data.get("balloon", 0) / (1024 * 1024) if status_data.get("balloon") else 0,
                    "pid": status_data.get("pid"),
                    "qmpstatus": status_data.get("qmpstatus"),
                    "ha_state": status_data.get("ha", {}).get("state") if isinstance(status_data.get("ha"), dict) else None
                }
                
                # Agent info - può essere int (1/0), bool, o dict
                agent_data = status_data.get("agent")
                if agent_data:
                    if isinstance(agent_data, dict):
                        result["agent"] = {
                            "enabled": True,
                            "version": agent_data.get("version"),
                            "status": agent_data.get("status")
                        }
                    else:
                        # agent è un int o bool
                        result["agent"] = {
                            "enabled": bool(agent_data),
                            "version": None
                        }
            except json.JSONDecodeError:
                logger.warning(f"Errore parsing status JSON per VM {vmid}")
        
        # Controlla anche dalla config se agent è abilitato
        if result["config"].get("agent") and not result["agent"].get("enabled"):
            agent_config = result["config"].get("agent", "0")
            result["agent"]["enabled"] = str(agent_config).startswith("1")
        
        # Agent network (se running e agent abilitato)
        if result["status"] == "running" and result["agent"].get("enabled"):
            cmd = f"pvesh get /nodes/{node_name}/{vm_type}/{vmid}/agent/network-get-interfaces --output-format json 2>/dev/null"
            agent_network_result = await ssh_service.execute(hostname, cmd, port, username, key_path)
            
            if agent_network_result.success and agent_network_result.stdout.strip():
                try:
                    agent_network_data = json.loads(agent_network_result.stdout)
                    interfaces = agent_network_data.get("result", []) if isinstance(agent_network_data, dict) else agent_network_data
                    
                    ipv4_list = []
                    ipv6_list = []
                    all_ips = []
                    
                    for iface in interfaces if isinstance(interfaces, list) else []:
                        ip_addresses = iface.get("ip-addresses", []) or iface.get("ip_addresses", [])
                        for ip_entry in ip_addresses:
                            if isinstance(ip_entry, dict):
                                ip_value = ip_entry.get("ip-address") or ip_entry.get("ip") or ""
                                if ip_value and ip_value not in ["127.0.0.1", "::1"]:
                                    all_ips.append(ip_value)
                                    if ":" in ip_value:
                                        ipv6_list.append(ip_value)
                                    else:
                                        ipv4_list.append(ip_value)
                    
                    result["ip_addresses"] = {
                        "ipv4": sorted(set(ipv4_list)),
                        "ipv6": sorted(set(ipv6_list)),
                        "all": sorted(set(all_ips))
                    }
                except json.JSONDecodeError:
                    logger.warning(f"Errore parsing agent network JSON per VM {vmid}")
        
        # Snapshots via pvesh
        cmd = f"pvesh get /nodes/{node_name}/{vm_type}/{vmid}/snapshot --output-format json 2>/dev/null"
        snapshots_result = await ssh_service.execute(hostname, cmd, port, username, key_path)
        
        if snapshots_result.success and snapshots_result.stdout.strip():
            try:
                snapshots_data = json.loads(snapshots_result.stdout)
                snapshots_list = snapshots_data.get("data", []) if isinstance(snapshots_data, dict) else snapshots_data
                
                snapshots = []
                for snap in snapshots_list if isinstance(snapshots_list, list) else []:
                    if isinstance(snap, dict):
                        snapshots.append({
                            "name": snap.get("name"),
                            "snaptime": snap.get("snaptime"),
                            "description": snap.get("description"),
                            "parent": snap.get("parent"),
                            "vmstate": snap.get("vmstate")
                        })
                
                result["snapshots"] = {
                    "count": len(snapshots),
                    "list": snapshots
                }
            except json.JSONDecodeError:
                logger.warning(f"Errore parsing snapshots JSON per VM {vmid}")
        
        # Networks dalla config
        if result["config"]:
            networks = []
            for key, value in result["config"].items():
                if key.startswith("net") and isinstance(value, str):
                    # Parse network config: model=XX,bridge=vmbr0,...
                    net_info = {"id": key, "raw": value}
                    for part in value.split(","):
                        if "=" in part:
                            param, param_value = part.split("=", 1)
                            net_info[param.strip()] = param_value.strip()
                    networks.append(net_info)
            result["networks"] = networks
        
        # Dischi (usa metodo esistente e arricchisci con info dalla config)
        disks = await self.get_vm_disks_with_size(
            hostname=hostname,
            vmid=vmid,
            vm_type=vm_type,
            port=port,
            username=username,
            key_path=key_path
        )
        
        # Arricchisci dischi con info dalla config
        if result["config"]:
            for disk in disks:
                disk_id = disk.get("disk_name", "").replace(":", "")
                # Cerca nella config per questo disco
                for key, value in result["config"].items():
                    if key == disk_id or key.startswith(disk_id + ":"):
                        # Parse parametri aggiuntivi
                        if isinstance(value, str):
                            for param in value.split(","):
                                if "=" in param:
                                    param_name, param_value = param.split("=", 1)
                                    param_name = param_name.strip()
                                    param_value = param_value.strip()
                                    
                                    if param_name == "discard":
                                        disk["discard"] = param_value
                                    elif param_name == "iothread":
                                        disk["iothread"] = param_value
                                    elif param_name == "media":
                                        disk["media"] = param_value
                                    elif param_name == "size":
                                        disk["size_config"] = param_value
                
                # Imposta tipo e ID
                disk["id"] = disk.get("disk_name", "").replace(":", "")
                disk["type"] = "disk"
                if not disk.get("volume"):
                    disk["volume"] = disk.get("dataset", "none")
        
        result["disks"] = disks
        
        # Parse config per info aggiuntive
        if result["config"]:
            # CPU info
            cores = result["config"].get("cores")
            sockets = result["config"].get("sockets")
            if cores and sockets:
                result["config"]["maxcpu"] = int(cores) * int(sockets)
            
            # Memory info
            memory = result["config"].get("memory")
            if memory:
                try:
                    result["config"]["memory_mb"] = int(memory)
                    result["config"]["memory_gb"] = round(int(memory) / 1024, 2)
                except (ValueError, TypeError):
                    pass
            
            # Estrai info aggiuntive dalla config
            result["bios"] = result["config"].get("bios", "seabios")
            result["ostype"] = result["config"].get("ostype", "l26")
            result["boot"] = result["config"].get("boot", "")
            
            # Agent info - converti in dizionario per compatibilità con il modello
            agent_config = result["config"].get("agent", "0")
            agent_enabled = agent_config == "1" or str(agent_config).startswith("1")
            result["agent"] = {
                "enabled": agent_enabled,
                "version": None
            }
            result["agent_enabled"] = agent_enabled
            result["tags"] = result["config"].get("tags", "")
            
            # Primary bridge (prima interfaccia di rete)
            if result["networks"] and len(result["networks"]) > 0:
                primary_net = result["networks"][0]
                result["primary_bridge"] = primary_net.get("bridge", "")
            else:
                result["primary_bridge"] = ""
            
            # Primary IP (dal runtime se disponibile)
            if result["ip_addresses"] and result["ip_addresses"].get("ipv4"):
                result["primary_ip"] = result["ip_addresses"]["ipv4"][0]
            else:
                result["primary_ip"] = ""
        
        return result


    async def get_cluster_resources(
        self,
        hostname: str,
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> List[Dict]:
        """
        Ottiene risorse cluster (VM, CT) con dettagli su nodo e stato.
        Usa pvesh per ottenere dati aggregati dal cluster.
        """
        _, resources = await self.get_cluster_resources_esito(hostname, port, username, key_path)
        return resources

    async def get_cluster_resources_esito(
        self,
        hostname: str,
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> Tuple[bool, List[Dict]]:
        """Come `get_cluster_resources`, ma dice anche se il nodo ha risposto.

        «Elenco vuoto» e «non ha risposto» non sono la stessa cosa: chi poi
        cancella le VM che non vede piu' deve saperlo (3.26.0).
        """
        result = await ssh_service.execute(
            hostname=hostname,
            command="pvesh get /cluster/resources --output-format json 2>/dev/null",
            port=port,
            username=username,
            key_path=key_path
        )
        
        resources = []
        ok = False
        if result.success and result.stdout.strip():
            try:
                resources = json.loads(result.stdout)
                ok = True
            except json.JSONDecodeError:
                logger.error(f"Errore parsing cluster resources da {hostname}")
        
        return ok, resources

    async def vm_lifecycle_action(
        self,
        hostname: str,
        vmid: int,
        action: str,  # start, stop, shutdown, reboot, resume, suspend
        vm_type: str = "qemu",
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> Tuple[bool, str]:
        """Esegue azione lifecycle su VM"""
        
        cmd_base = "qm" if vm_type == "qemu" else "pct"
        cmd = f"{cmd_base} {action} {vmid}"
        
        # Per stop forzato, aggiungi extra flags se necessario, ma qm stop è safe
        # Per reboot qemu potrebbe servire --timeout
        
        result = await ssh_service.execute(
            hostname=hostname,
            command=cmd,
            port=port,
            username=username,
            key_path=key_path,
            timeout=120
        )
        
        if result.success:
            return True, f"Azione {action} su VM {vmid} avviata"
        else:
            return False, f"Errore {action}: {result.stderr}"

    async def create_snapshot(
        self,
        hostname: str,
        vmid: int,
        snapname: str,
        description: str = "",
        vmstate: bool = False,
        vm_type: str = "qemu",
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> Tuple[bool, str]:
        """Crea snapshot VM"""
        
        cmd_base = "qm" if vm_type == "qemu" else "pct"
        cmd = f"{cmd_base} snapshot {int(vmid)} {shlex.quote(str(snapname))}"
        if description:
            # shlex.quote: description contiene job_name user-controlled → no shell injection
            cmd += f" --description {shlex.quote(str(description))}"
        if vmstate and vm_type == "qemu":
            cmd += " --vmstate 1"
            
        result = await ssh_service.execute(
            hostname=hostname,
            command=cmd,
            port=port,
            username=username,
            key_path=key_path,
            timeout=300
        )
        
        if result.success:
            return True, "Snapshot creato con successo"
        else:
            return False, f"Errore snapshot: {result.stderr}"

    async def rollback_snapshot(
        self,
        hostname: str,
        vmid: int,
        snapname: str,
        start_vm: bool = False,
        vm_type: str = "qemu",
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> Tuple[bool, str]:
        """Rollback snapshot VM"""
        
        cmd_base = "qm" if vm_type == "qemu" else "pct"
        cmd = f"{cmd_base} rollback {int(vmid)} {shlex.quote(str(snapname))}"
        if start_vm:
            cmd += " --start 1"
            
        result = await ssh_service.execute(
            hostname=hostname,
            command=cmd,
            port=port,
            username=username,
            key_path=key_path,
            timeout=300
        )
        
        if result.success:
            return True, "Rollback completato"
        else:
            return False, f"Errore rollback: {result.stderr}"

    async def delete_snapshot(
        self,
        hostname: str,
        vmid: int,
        snapname: str,
        vm_type: str = "qemu",
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> Tuple[bool, str]:
        """Elimina snapshot VM"""
        
        cmd_base = "qm" if vm_type == "qemu" else "pct"
        cmd = f"{cmd_base} delsnapshot {int(vmid)} {shlex.quote(str(snapname))}"
            
        result = await ssh_service.execute(
            hostname=hostname,
            command=cmd,
            port=port,
            username=username,
            key_path=key_path,
            timeout=300
        )
        
        if result.success:
            return True, "Snapshot eliminato"
        else:
            return False, f"Errore eliminazione: {result.stderr}"

    async def clone_vm_from_zfs_snapshot(
        self,
        hostname: str,
        source_vmid: int,
        new_vmid: int,
        snapshot_name: str,
        datasets: List[str],
        vm_type: str = "qemu",
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa",
        new_name: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """
        Clona una VM da snapshot ZFS creando una nuova VM indipendente.
        """
        # 1. Verifica disponibilità ID
        check_cmd = f"qm status {new_vmid} 2>/dev/null || pct status {new_vmid} 2>/dev/null"
        res = await ssh_service.execute(hostname, check_cmd, port, username, key_path)
        if "running" in res.stdout or "stopped" in res.stdout or "unknown" in res.stdout:
             # "unknown" in output often means "qm: VM 100 not running" but exits 0 or similar.
             # Better check: if output contains "status:", it exists.
             if "status:" in res.stdout:
                 return False, f"VMID {new_vmid} già esistente"

        # 2. Costruisci script di cloning
        # Logica: 
        # - Leggi config originale
        # - Per ogni dataset ZFS, esegui clone
        # - Crea nuova config con path aggiornati
        
        config_path_src = f"/etc/pve/qemu-server/{source_vmid}.conf" if vm_type == "qemu" else f"/etc/pve/lxc/{source_vmid}.conf"
        config_path_dst = f"/etc/pve/qemu-server/{new_vmid}.conf" if vm_type == "qemu" else f"/etc/pve/lxc/{new_vmid}.conf"
        
        # Script bash complesso
        script = f"""
set -e

# 1. Verification
if [ -f "{config_path_dst}" ]; then
    echo "Error: Config {config_path_dst} already exists"
    exit 1
fi

# 2. Clone Datasets
"""
        
        # Mappa dataset src -> dst
        cloned_disks = []
        
        for ds in datasets:
            # Assumiamo naming convention standard: .../vm-SOURCEID-disk-X
            # Sostituiamo SOURCEID con NEWID
            if str(source_vmid) in ds:
                new_ds = ds.replace(str(source_vmid), str(new_vmid))
                # Comando clone
                script += f"echo 'Cloning {ds}@{snapshot_name} to {new_ds}...'\n"
                script += f"zfs clone -p {ds}@{snapshot_name} {new_ds}\n"
                cloned_disks.append((ds, new_ds))
            else:
                # Fallback: appendi NEWID
                new_ds = f"{ds}-clone-{new_vmid}"
                script += f"echo 'Cloning {ds}@{snapshot_name} to {new_ds} (fallback name)...'\n"
                script += f"zfs clone -p {ds}@{snapshot_name} {new_ds}\n"
                cloned_disks.append((ds, new_ds))

        # 3. Clone Config
        # Leggi config src, sostituisci ID nei path dei dischi
        script += f"""
echo 'Generating config...'
cat {config_path_src} > {config_path_dst}.tmp

# Rimuovi righe lock, parent, snaptime
sed -i '/^lock:/d' {config_path_dst}.tmp
sed -i '/^parent:/d' {config_path_dst}.tmp
sed -i '/^snaptime:/d' {config_path_dst}.tmp
sed -i '/^vmstate:/d' {config_path_dst}.tmp

# Sostituisci i dataset paths
"""
        for src, dst in cloned_disks:
            # Escape slashes per sed
            src_esc = src.replace('/', '\\/')
            dst_esc = dst.replace('/', '\\/')
            # Per i volumi ZFS, Proxmox usa storage:vm-ID-disk-X
            # Ma nella config sottostante il path potrebbe non apparire esplicitamente se usa storage plugin.
            # Tuttavia, se è ZFS, il nome volume cambia da vm-OLD-disk-X a vm-NEW-disk-X
            # Basta sostituire vm-OLD-disk con vm-NEW-disk globalmente?
            # Sì, di solito safe.
            pass
            
        # Sostituzione generica ID
        script += f"sed -i 's/vm-{source_vmid}-/vm-{new_vmid}-/g' {config_path_dst}.tmp\n"
        script += f"sed -i 's/subvol-{source_vmid}-/subvol-{new_vmid}-/g' {config_path_dst}.tmp\n"
        
        # Rigenera MAC address per evitare conflitti
        # Rimuovi le righe net per semplicità o prova a rigenerare?
        # Meglio lasciare net ma cambiare MAC. 
        # Sed regex per mac: XX:XX:XX...
        # Semplice: rimuovi net config? No, l'utente perde la rete.
        # Lasciamo MAC uguale? No, conflitto.
        # Soluzione: Rimuovi parametru mac=... dalla riga net?
        script += "sed -i -E 's/mac=[0-9A-Fa-f:]+,?//g' " + f"{config_path_dst}.tmp\n"
        
        # Nome del clone (già controllato da `argomenti_sicuri.nome_vm`): solo la
        # parte corrente della configurazione, non le sezioni degli snapshot.
        if new_name:
            campo = "name" if vm_type == "qemu" else "hostname"
            script += f"sed -i '1,/^\\[/{{/^{campo}:/d}}' {config_path_dst}.tmp\n"
            script += f"sed -i '1i {campo}: {new_name}' {config_path_dst}.tmp\n"

        # Sposta config finale
        script += f"mv {config_path_dst}.tmp {config_path_dst}\n"
        script += "echo 'Done.'\n"
        
        # Execute
        res = await ssh_service.execute(hostname, script, port, username, key_path, timeout=300)
        
        if res.success:
            return True, f"Clone creato con successo: VM {new_vmid}"
        else:
            return False, f"Errore durant cloning: {res.stderr}"

# Singleton
proxmox_service = ProxmoxService()
