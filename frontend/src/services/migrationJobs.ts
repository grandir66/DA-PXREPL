import apiClient from './api'

export interface MigrationJob {
    id: string;
    name: string;
    source_node_id: string;
    source_node_name?: string;
    vm_id: string;
    vm_type: string;
    vm_name?: string;
    dest_node_id: string;
    dest_node_name?: string;
    dest_vm_id?: string;
    migration_type: string; // 'copy', 'move'
    schedule?: string;
    is_active: boolean;
    last_run?: string;
    last_status?: string;
    last_duration?: number;
    last_error?: string | null;
    nuovi_mac?: boolean | null;
    hw_config?: Record<string, unknown> | null;
}

/** La VM trovata sulla destinazione: si sostituisce solo rimandando `conferma`. */
export interface EsitoAvvio {
    success: boolean;
    message: string;
    requires_confirmation?: boolean;
    propria?: boolean;
    existing_vm_id?: number;
    existing_vm_name?: string;
    dest_node?: string;
    conferma?: string;
}

export default {
    getJobs() {
        return apiClient.get<MigrationJob[]>('/migration-jobs');
    },

    createJob(job: Partial<MigrationJob>) {
        return apiClient.post('/migration-jobs', job);
    },

    updateJob(id: string, job: Record<string, unknown>) {
        return apiClient.put(`/migration-jobs/${id}`, job);
    },

    deleteJob(id: string) {
        return apiClient.delete(`/migration-jobs/${id}`);
    },

    runJob(id: string, conferma?: string) {
        return apiClient.post<EsitoAvvio>(`/migration-jobs/${id}/run`, null, { params: conferma ? { conferma } : {} });
    },

    toggleJob(id: string) {
        return apiClient.post(`/migration-jobs/${id}/toggle`);
    }
}
