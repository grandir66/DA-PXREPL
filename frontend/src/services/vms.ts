import apiClient from './api'

export interface VM {
    vmid: number | string;
    name: string;
    node: string;
    node_id?: number;
    status: string;
    type: string; // 'qemu' | 'lxc'

    // Resource metrics
    cpu?: number; // CPU usage 0-1 (e.g. 0.05 for 5%)
    cpu_percent?: number;
    maxcpu?: number;
    mem?: number; // Used bytes
    maxmem?: number; // Total bytes
    disk?: number; // Used bytes
    maxdisk?: number; // Total bytes
    uptime?: number;

    // Network
    net0_ip?: string;
    lock?: string;

    // UI helpers
    loading?: boolean;
    backupCount?: number;
}

export interface Snapshot {
    name: string;
    snaptime: number;
    description: string;
    parent: string;
    vmstate: number;
}

export interface Backup {
    volid: string; // e.g. "backup/vm/100/2024-01-01T00:00:00Z"
    "backup-time": number;
    "backup-type": string;
    size: number;
    files: string[];
    notes?: string;
    storage_id?: string;
}

export interface SanoidConfig {
    enable: boolean;
    template: string;
    autosnap: boolean;
    autoprune: boolean;
    hourly: number;
    daily: number;
    weekly: number;
    monthly: number;
    yearly: number;
    datasets: string[];
    dischi_senza_regola?: string[];
    regole_diverse?: boolean;
    regole_superiori?: string[];
}

export interface ZFSSnapshot {
    name: string;
    dataset: string;
    creation_ts?: number;
    used_bytes?: number | null;
    di_proxmox?: boolean | null; // null: la configurazione della VM non si è letta
    datasetsCount?: number; // Added for grouped snapshots
}

export interface RitornoStato {
    stato: 'nessuno' | 'preparazione' | 'pronto' | 'scambio' | 'completato' | 'fallito' | 'annullato';
    in_corso: boolean;
    interrotto: boolean;
    dettaglio: {
        messaggio?: string;
        errore?: string;
        fase?: string;
        avvisi?: string[];
        aggiornato?: string;
        dischi?: Record<string, { dataset: string; vecchio: string | null }>;
    };
    piano: {
        possibile: boolean;
        motivo: string;
        avvisi: string[];
        dischi: { job_id: number; disk_name: string | null; da: string; a: string; rinomina: boolean }[];
    };
    originale: { vmid: number; nodo: string; stato: string; nome: string | null };
    replica: { vmid: number; nodo: string; stato: string; nome: string | null };
    fotografia: { presente: boolean; del: string | null };
}

export default {
    getVMs(forceRefresh: boolean = false) {
        return apiClient.get<VM[]>(`/dashboard/vms${forceRefresh ? '?force_refresh=true' : ''}`);
    },

    getVMDetails(node: number | string, vmid: number | string, vm_type: string = 'qemu') {
        return apiClient.get(`/vms/node/${node}/vm/${vmid}/full-details?vm_type=${vm_type}`);
    },

    // Identita' della replica (3.22.0): ripristina l'uuid SMBIOS della sorgente. Non avvia la VM.
    activateDR(node: number | string, vmid: number | string, body: { confirm: string; force?: boolean; ripristina_vmgenid?: boolean; vm_type?: string }) {
        return apiClient.post(`/vms/node/${node}/vm/${vmid}/activate-dr`, body);
    },

    // Ritorno all'originale (3.27.0): dalla replica accesa alla VM originale, in due tempi.
    getRitorno(node: number | string, vmid: number | string) {
        return apiClient.get<RitornoStato>(`/vms/node/${node}/vm/${vmid}/ritorno`);
    },

    preparaRitorno(node: number | string, vmid: number | string) {
        return apiClient.post(`/vms/node/${node}/vm/${vmid}/ritorno/prepara`, { confirm: 'RITORNA' });
    },

    completaRitorno(node: number | string, vmid: number | string, attesa_avvio_s: number = 180) {
        return apiClient.post(`/vms/node/${node}/vm/${vmid}/ritorno/completa`, { confirm: 'RITORNA', attesa_avvio_s });
    },

    // Chiude un ritorno aperto o non riuscito: i job tornano com'erano, nessun disco toccato.
    annullaRitorno(node: number | string, vmid: number | string) {
        return apiClient.post<{ messaggio: string; avvisi: string[]; job_riaccesi: number[] }>(
            `/vms/node/${node}/vm/${vmid}/ritorno/annulla`, { confirm: 'ANNULLA' });
    },

    // Lifecycle
    manageState(node: number | string, vmid: number | string, action: 'start' | 'stop' | 'shutdown' | 'reboot' | 'suspend' | 'resume') {
        return apiClient.post(`/vms/node/${node}/vm/${vmid}/status/${action}`);
    },

    // Snapshots
    createSnapshot(node: number | string, vmid: number | string, snapname: string, description: string = '', vmstate: boolean = false, vm_type: string = 'qemu') {
        return apiClient.post(`/vms/node/${node}/vm/${vmid}/snapshot?vm_type=${vm_type}`, { snapname, description, vmstate });
    },

    rollbackSnapshot(node: number | string, vmid: number | string, snapname: string, start_vm: boolean = false, vm_type: string = 'qemu') {
        return apiClient.post(`/vms/node/${node}/vm/${vmid}/snapshot/${snapname}/rollback?start_vm=${start_vm}&vm_type=${vm_type}`);
    },

    deleteSnapshot(node: number | string, vmid: number | string, snapname: string, vm_type: string = 'qemu') {
        return apiClient.delete(`/vms/node/${node}/vm/${vmid}/snapshot/${snapname}?vm_type=${vm_type}`);
    },

    // Sanoid & ZFS
    getSanoidConfig(node: number | string, vmid: number | string) {
        return apiClient.get<SanoidConfig>(`/vms/node/${node}/vm/${vmid}/sanoid-config`);
    },

    updateSanoidConfig(node: number | string, vmid: number | string, config: SanoidConfig) {
        return apiClient.post(`/vms/node/${node}/vm/${vmid}/sanoid-config`, config);
    },

    getZFSSnapshots(node: number | string, vmid: number | string, vm_type: string = 'qemu') {
        return apiClient.get<ZFSSnapshot[]>(`/vms/node/${node}/vm/${vmid}/zfs-snapshots?vm_type=${vm_type}`);
    },

    restoreZFSSnapshot(node: number | string, vmid: number | string, snapshot_name: string, action: 'rollback' | 'clone', new_vmid?: number, new_name: string | null = null) {
        return apiClient.post(`/vms/node/${node}/vm/${vmid}/zfs-restore`, { snapshot_name, action, new_vmid, new_name });
    },

    deleteZfsSnapshot(node: number | string, vmid: number | string, snapshot_name: string) {
        return apiClient.delete(`/vms/node/${node}/vm/${vmid}/zfs-snapshots`, { data: { snapshot_name } });
    },

    snapshotNow(node: number | string, vmid: number | string) {
        return apiClient.post<{ message: string, snapshot_name: string }>(`/vms/node/${node}/vm/${vmid}/snapshot-now`);
    },

    // Backups
    getBackups(node: number | string, vmid: number | string) {
        return apiClient.get<Backup[]>(`/vms/node/${node}/vm/${vmid}/backups`);
    },

    restoreBackup(node: number, vmid: number, backup_id: string, pbs_storage: string, dest_storage: string | null = null, start_vm: boolean = false, target_node_id: number | null = null, sovrascrivi = false, new_name: string | null = null) {
        return apiClient.post(`/vms/node/${node}/vm/${vmid}/restore`, {
            backup_id,
            pbs_storage,
            dest_storage,
            start_vm,
            target_node_id,
            sovrascrivi,
            new_name
        });
    },

    // Get VMs on a specific node
    getNodeVMs(nodeId: number | string) {
        return apiClient.get<VM[]>(`/nodes/${nodeId}/vms`);
    },
}
