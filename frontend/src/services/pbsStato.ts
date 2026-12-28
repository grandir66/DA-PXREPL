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
  /** `tasks_error`: l'ultimo giro ha letto gli spazi ma non i task. «Non letti» non è «nessuno». */
  nodes: { id: number; name: string; is_online: boolean; tasks_error: string | null; tasks_read_at: string | null }[]
  last_run: { quando: string | null; nodi: Record<string, { errore?: string }> }
  datastores: PBSDatastore[]
  jobs: PBSJobPianificato[]
  tasks_24h: Record<string, Record<EsitoTask, number>>
  tasks_24h_by_node: Record<number, Record<string, Record<EsitoTask, number>>>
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

export interface VmRif { id: number; name: string | null }
export interface PBSJobHost {
  id: string; source_node: string; enabled: boolean; schedule: string | null; storage: string | null
  mode: string | null; all: boolean; pool: string | null; vms: VmRif[]; exclude: VmRif[]
  node: string | null; retention: Record<string, string | number> | string | null; next_run: number | null; comment: string | null
}
export interface PBSEsecuzioneHost {
  upid: string; node: string | null; user: string | null; vm_id: number | null; vm_name: string | null
  starttime: number | null; endtime: number | null; status: string | null; esito: EsitoTask
}
export interface PBSJobHostRisposta {
  jobs: PBSJobHost[]; runs: PBSEsecuzioneHost[]; nodes_asked: number; errors: Record<string, string>; read_at: number
}

export default {
  stato: () => apiClient.get<PBSStato>('/pbs/stato'),
  tasks: (params: Record<string, string | number | boolean | undefined>) =>
    apiClient.get<{ total: number; items: PBSTask[] }>('/pbs/tasks', { params }),
  task: (id: number) => apiClient.get<PBSTask>(`/pbs/tasks/${id}`),
  storico: (node_id: number, datastore: string, giorni: number) =>
    apiClient.get<PBSStoricoPunto[]>('/pbs/storico', { params: { node_id, datastore, giorni } }),
  vmStato: (node_id: number) =>
    apiClient.get<Record<number, { backup?: { esito: EsitoTask }; verify?: { esito: EsitoTask } }>>('/pbs/vm-stato', { params: { node_id } }),
  jobHost: (aggiorna = false) => apiClient.get<PBSJobHostRisposta>('/pbs/job-host', { params: aggiorna ? { aggiorna: true } : {} }),
  imposta: (enabled: boolean) => apiClient.put<{ enabled: boolean }>('/pbs/raccolta', { enabled }),
  aggiorna: () => apiClient.post('/pbs/aggiorna'),
}
