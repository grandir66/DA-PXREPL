import apiClient from './api'

export interface User {
    id: number;
    username: string;
    email?: string;
    full_name?: string;
    role?: string;
    is_active?: boolean;
    totp_attiva?: boolean;
    totp_imposta?: boolean;
}

export interface Accesso {
    id: number;
    quando: string | null;
    esito: 'riuscito' | 'fallito';
    username: string | null;
    ip: string | null;
    mac: string | null;
    motivo: string | null;
    user_agent: string | null;
}

export interface LoginResponse {
    access_token: string;
    refresh_token: string;
    token_type: string;
    expires_in: number;
    user: User;
}

// Verifica in due passaggi (3.44.0): dopo la password, chi ha la 2FA riceve
// una sfida al posto dei gettoni.
export interface SecondoFattore {
    secondo_fattore: 'codice' | 'configura';
    sfida: string;
    scade_tra: number;
}

export interface ConfigurazioneDueFattori {
    segreto: string;
    uri: string;
}

export interface LoginConCodici extends LoginResponse {
    codici_recupero: string[];
}

export interface StatoDueFattori {
    attiva: boolean;
    attivata_il: string | null;
    imposta: boolean;
    obbligatoria: boolean;
    codici_rimasti: number;
}

export type ObbligoDueFattori = 'nessuno' | 'admin_operator' | 'tutti'

export function eSecondoFattore(dati: unknown): dati is SecondoFattore {
    return !!dati && typeof dati === 'object' && 'secondo_fattore' in dati
}

export default {
    login(credentials: any) {
        return apiClient.post<LoginResponse | SecondoFattore>('/auth/login', {
            username: credentials.username,
            password: credentials.password,
            realm: credentials.realm
        });
    },

    getMe() {
        return apiClient.get<User>('/auth/me');
    },

    getRealms() {
        return apiClient.get('/auth/realms');
    },

    getConfig() {
        return apiClient.get('/auth/config');
    },

    setup(data: any) {
        return apiClient.post('/auth/setup', data);
    },

    // Admin User Management
    getUsers() {
        return apiClient.get<User[]>('/auth/users');
    },

    createUser(data: any) {
        return apiClient.post<User>('/auth/users', data);
    },

    deleteUser(id: number | string) {
        return apiClient.delete(`/auth/users/${id}`);
    },

    // Password Management
    changePassword(data: any) {
        return apiClient.put('/auth/me/password', data);
    },

    // Verifica in due passaggi: secondo passo del login
    loginCodice(sfida: string, codice: string) {
        return apiClient.post<LoginResponse>('/auth/login/codice', { sfida, codice });
    },
    loginConfigura(sfida: string) {
        return apiClient.post<ConfigurazioneDueFattori>('/auth/login/configura', { sfida });
    },
    loginConfiguraConferma(sfida: string, codice: string) {
        return apiClient.post<LoginConCodici>('/auth/login/configura/conferma', { sfida, codice });
    },

    // Verifica in due passaggi: profilo
    statoDueFattori() {
        return apiClient.get<StatoDueFattori>('/auth/me/2fa');
    },
    configuraDueFattori() {
        return apiClient.post<ConfigurazioneDueFattori>('/auth/me/2fa/configura');
    },
    confermaDueFattori(codice: string) {
        return apiClient.post<LoginConCodici>('/auth/me/2fa/conferma', { codice });
    },
    disattivaDueFattori(codice: string) {
        return apiClient.post<LoginResponse>('/auth/me/2fa/disattiva', { codice });
    },
    nuoviCodiciRecupero(codice: string) {
        return apiClient.post<{ codici_recupero: string[] }>('/auth/me/2fa/codici-recupero', { codice });
    },

    // Verifica in due passaggi: amministrazione
    imponiDueFattori(id: number, imposta: boolean) {
        return apiClient.put<User>(`/auth/users/${id}/2fa`, { imposta });
    },
    azzeraDueFattori(id: number) {
        return apiClient.post(`/auth/users/${id}/2fa/azzera`);
    },
    leggiObbligoDueFattori() {
        return apiClient.get<{ valore: ObbligoDueFattori }>('/auth/2fa/obbligo');
    },
    scriviObbligoDueFattori(valore: ObbligoDueFattori) {
        return apiClient.put<{ valore: ObbligoDueFattori }>('/auth/2fa/obbligo', { valore });
    },

    // Registro degli accessi (solo admin, sola lettura)
    registroAccessi(params: { esito?: string; username?: string; ip?: string; limite?: number }) {
        return apiClient.get<Accesso[]>('/auth/accessi', { params });
    }
}
