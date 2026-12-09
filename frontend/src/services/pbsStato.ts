import apiClient from './api'

export type EsitoTask = 'running' | 'success' | 'warning' | 'failed'

export interface PBSDatastore {
  node_id: number
  node_name: string
  datastore: string
  total: number | null
  used: number | null
  avail: number | null
  used_percent: number | null
  dedup: number | null
  groups: number | null
  snapshots: number | null
  estimated_full: string | null
  gc: { schedule: string | null; last_end: string | null; last_state: string | null; duration_s: number | null; next_run: string | null }
  updated_at: string | null
}

export interface PBSJobPianificato {
  node_id: number
  node_name: string
  type: 'sync' | 'verify' | 'prune'
  job_id: string
  datastore: string | null
  schedule: string | null
  config: Record<string, unknown> | null
}

export interface PBSStato {
  enabled: boolean
  nodes: { id: number; name: string; is_online: boolean }[]
  last_run: { quando: string | null; nodi: Record<string, { errore?: string }> }
  datastores: PBSDatastore[]
  jobs: PBSJobPianificato[]
  tasks_24h: Record<string, Record<EsitoTask, number>>
}

export interface PBSTask {
  id: number
  node_id: number
  node_name: string
  worker_type: string
  worker_id: string | null
  vm_id: number | null
  vm_name: string | null
  datastore: string | null
  started_at: string
  ended_at: string | null
  duration_s: number | null
  status: string | null
  esito: EsitoTask
  has_log: boolean
  log?: string | null
}

export interface PBSStoricoPunto {
  day: string
  total: number | null
  used: number | null
  dedup: number | null
  snapshots: number | null
}

export default {
  stato: () => apiClient.get<PBSStato>('/pbs/stato'),
  tasks: (params: Record<string, string | number | boolean | undefined>) =>
    apiClient.get<{ total: number; items: PBSTask[] }>('/pbs/tasks', { params }),
  task: (id: number) => apiClient.get<PBSTask>(`/pbs/tasks/${id}`),
  storico: (node_id: number, datastore: string, giorni: number) =>
    apiClient.get<PBSStoricoPunto[]>('/pbs/storico', { params: { node_id, datastore, giorni } }),
  imposta: (enabled: boolean) => apiClient.put<{ enabled: boolean }>('/pbs/raccolta', { enabled }),
  aggiorna: () => apiClient.post('/pbs/aggiorna'),
}
