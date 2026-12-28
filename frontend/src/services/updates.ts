import apiClient from './api';

export interface UpdateCheckResult {
    current_version: string;
    available_version: string | null;
    update_available: boolean;
    /** installata piu' recente della pubblicata: non e' un aggiornamento */
    local_ahead?: boolean;
    last_check: string | null;
    changelog?: string;
    release_date?: string;
    release_url?: string;
}

export interface UpdateStatus {
    in_progress: boolean;
    last_update: string | null;
    log: string[];
    error: string | null;
    success?: boolean;
}

export interface CorsaAperta {
    tipo: string;
    job_id: number | null;
    nome: string | null;
    vm_id: number | null;
    vm_nome: string | null;
    inizio: string | null;
    nodo: string | null;
}

export interface CorseAperte {
    /** false: non si riesce a sapere se ci sono corse aperte */
    noto: boolean;
    motivo: string | null;
    aperte: CorsaAperta[];
    residue: CorsaAperta[];
}

export default {
    checkForUpdates() {
        return apiClient.get<UpdateCheckResult>('/updates/check');
    },

    getStatus() {
        return apiClient.get<UpdateStatus>('/updates/status');
    },

    getCorseAperte() {
        return apiClient.get<CorseAperte>('/updates/corse-aperte');
    },

    startUpdate(ancheConCorseAperte = false) {
        return apiClient.post<{ success: boolean; message: string }>('/updates/start', null, {
            params: { anche_con_corse_aperte: ancheConCorseAperte },
        });
    },

    getChangelog() {
        return apiClient.get<{ path: string; content: string; size: number }>('/updates/changelog');
    }
};
