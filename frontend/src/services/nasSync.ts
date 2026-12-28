import apiClient from './api'

export interface NasSyncJob {
  id: number
  name: string
  description?: string | null
  source_endpoint_id: number
  dest_endpoint_id: number
  source_paths: string[]
  dest_base_path: string
  sync_method: 'auto' | 'direct_rsync' | 'rclone_smb'
  resolved_engine?: 'direct_rsync' | 'rclone_smb' | 'rclone_s3' | null
  engine_reason?: string | null
  delete_on_dest: boolean
  rclone_size_only?: boolean
  exclude_presets: string[]
  exclude_patterns: string[]
  bandwidth_limit_kb?: number | null
  snapshot_policy_hint?: Record<string, unknown> | null
  schedule?: string | null
  is_active: boolean
  current_status?: string | null
  last_run_at?: string | null
  last_run_status?: string | null
  last_run_duration_sec?: number | null
  last_bytes_transferred?: number | null
  last_files_transferred?: number | null
  next_run_at?: string | null
  notify_mode?: string | null
  notify_subject?: string | null
  source_endpoint_name?: string | null
  dest_endpoint_name?: string | null
  last_run_error?: string | null
  catalog_bytes_est?: number | null
  catalog_files_est?: number | null
  catalog_updated_at?: string | null
  catalog_folder_count?: number | null
  catalog_has_du?: boolean | null
  catalog_da_controllare?: { path: string; bytes?: number | null; illeggibile?: string | null; ridotta_da?: number | null }[]
}

export interface PreflightCheck {
  check: string
  ok: boolean
  message: string
  hint?: string | null
}

export interface EndpointCapabilities {
  rsync_source: boolean
  rsync_dest: boolean
  smb: boolean
  s3?: boolean
  reasons: Record<string, string>
}

export interface StatoRipristino {
  status: 'idle' | 'running' | 'success' | 'failed' | 'cancelled'
  a_data_disponibile: boolean
  descrizione?: string
  prova_a_vuoto?: boolean
  file?: number
  percent?: number | null
  ultimo_file?: string | null
  errore?: string | null
}

export interface FileBucket {
  nome: string
  byte: number
  modificato: string | null
}

export interface ElencoBucket {
  cartelle: string[]
  file: FileBucket[]
  continua: string | null
}

export interface VersioneBucket {
  id: string
  attuale: boolean
  cancellato: boolean
  byte: number
  modificato: string | null
}

export interface NasSyncStats {
  total: number
  active: number
  running: number
  paused: number
  failed: number
}

export const nasSyncApi = {
  list: () => apiClient.get<NasSyncJob[]>('/nas-sync'),
  get: (id: number) => apiClient.get<NasSyncJob>(`/nas-sync/${id}`),
  create: (data: Record<string, unknown>) => apiClient.post<NasSyncJob>('/nas-sync', data),
  update: (id: number, data: Record<string, unknown>) =>
    apiClient.put<NasSyncJob>(`/nas-sync/${id}`, data),
  delete: (id: number) => apiClient.delete(`/nas-sync/${id}`),
  run: (id: number, fresh = false) =>
    apiClient.post(`/nas-sync/${id}/run`, null, { params: fresh ? { fresh: true } : {} }),
  stop: (id: number) => apiClient.post(`/nas-sync/${id}/stop`),
  toggle: (id: number) => apiClient.post<NasSyncJob>(`/nas-sync/${id}/toggle`),
  logs: (id: number) => apiClient.get(`/nas-sync/${id}/logs`),
  progress: (id: number) => apiClient.get(`/nas-sync/${id}/progress`),
  stats: () => apiClient.get<NasSyncStats>('/nas-sync/stats/summary'),
  refreshCatalog: (id: number) => apiClient.post(`/nas-sync/${id}/refresh-catalog`),
  preflight: (id: number) => apiClient.post<PreflightCheck[]>(`/nas-sync/${id}/preflight`),
  statoRipristino: (id: number) => apiClient.get<StatoRipristino>(`/nas-sync/${id}/ripristino`),
  avviaRipristino: (id: number, data: Record<string, unknown>) =>
    apiClient.post(`/nas-sync/${id}/ripristino`, data),
  sfogliaBucket: (id: number, params: { cartella: string; sotto: string; continua?: string | null }) =>
    apiClient.get<ElencoBucket>(`/nas-sync/${id}/bucket`, { params }),
  versioniBucket: (id: number, params: { cartella: string; sotto: string; file: string }) =>
    apiClient.get<VersioneBucket[]>(`/nas-sync/${id}/bucket/versioni`, { params }),
  fermaRipristino: (id: number) => apiClient.post(`/nas-sync/${id}/ripristino/ferma`),
  capabilities: (endpointId: number) =>
    apiClient.get<EndpointCapabilities>(`/nas-sync/endpoints/${endpointId}/capabilities`),
  setRsyncConfig: (endpointId: number, data: Record<string, unknown>) =>
    apiClient.put(`/nas-sync/endpoints/${endpointId}/rsync-config`, data),
}
