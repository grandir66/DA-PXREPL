import apiClient from './api'

/** Allineato a SyncJobResponse (backend/routers/sync_jobs.py) */
export interface SyncJob {
  id: number
  name: string
  sync_method?: string
  source_node_id: number
  source_dataset: string
  dest_node_id: number
  dest_dataset: string
  dest_subfolder?: string
  recursive: boolean
  compress?: string
  schedule?: string
  schedule_config?: Record<string, unknown>
  is_active: boolean
  register_vm?: boolean
  resync_dopo_migrazione?: boolean
  richiede_replica_completa?: boolean
  nodo_precedente?: string
  spostata_il?: string
  da_riallineare?: boolean
  vm_id?: number
  dest_vm_id?: number
  vm_type?: string
  vm_name?: string
  vm_group_id?: string
  lotto_id?: number | null
  disk_name?: string
  source_storage?: string
  dest_storage?: string
  last_run?: string
  last_status?: string
  current_status?: string
  last_duration?: number
  last_transferred?: string
  run_count?: number
  error_count?: number
  source_node_name?: string
  dest_node_name?: string
}

export interface PosizioneVm {
  job_id: number
  vm_id: number
  vm_name?: string
  nodo_registrato: string
  esito: 'a_posto' | 'spostata' | 'non_censito' | 'sulla_destinazione' | 'non_so'
  nodo: string | null
}

/** La replica si accenderebbe? (GET /sync-jobs/avvio/repliche) */
export interface AvvioReplica {
  gruppo: string
  job_ids: number[]
  vm_id: number
  vm_name?: string
  vmid_replica: number
  nodo: string | null
  avvio: 'si' | 'no' | 'non_registrata' | 'non_verificabile' | 'non_so'
  motivo: string
  dischi_scoperti: string[]
  scostamenti: { voce: string; originale: string; replica: string }[]
}

export interface RiepilogoCopie {
  job_id: number
  da_tenere: number
  /** null = il nodo di destinazione non ha risposto */
  copie: number | null
  piu_vecchia: number | null
  piu_recente: number | null
}

export interface CopiaVm {
  quando: number
  occupato: number
  completa: boolean
  dischi: { job_id: number; snapshot: string; dataset: string; quando: number; occupato: number }[]
}

export interface CopieVm {
  vm_id?: number
  vm_name?: string
  vm_type?: string
  dest_vm_id?: number
  dest_node_id: number
  dest_node_name: string
  registrata: boolean
  da_tenere: number
  dischi: { job_id: number; disco?: string; dataset: string }[]
  copie: CopiaVm[]
  altri_snapshot: Record<string, number>
}

export default {
  posizioniVm() {
    return apiClient.get<PosizioneVm[]>('/sync-jobs/posizioni/vm')
  },

  avvioRepliche() {
    return apiClient.get<AvvioReplica[]>('/sync-jobs/avvio/repliche', { timeout: 180000 })
  },

  aggiungiDischi(gruppo: string) {
    return apiClient.post<{ aggiunti: string[]; non_zfs: string[] }>(
      `/sync-jobs/vm-group/${encodeURIComponent(gruppo)}/aggiungi-dischi`)
  },

  copieRiepilogo() {
    return apiClient.get<RiepilogoCopie[]>('/sync-jobs/copie/riepilogo')
  },

  copieVm(id: number | string) {
    return apiClient.get<CopieVm>(`/sync-jobs/${id}/copie`)
  },

  riportaACopia(id: number | string, dati: { snapshot: Record<number, string>; prova: boolean; conferma?: string }) {
    return apiClient.post<{ prova: boolean; si_perde?: Record<string, string[]>; stato_replica?: string | null; riportati?: number; copia?: string }>(
      `/sync-jobs/${id}/copie/riporta`, dati)
  },

  vmDiProva(id: number | string, dati: { nuovo_vmid: number; nuovo_nome: string; rete_staccata: boolean; snapshot: Record<number, string> }) {
    return apiClient.post(`/sync-jobs/${id}/copie/vm-di-prova`, dati)
  },

  getJobs() {
    return apiClient.get<SyncJob[]>('/sync-jobs')
  },

  updateJob(id: number | string, job: Record<string, unknown>) {
    return apiClient.put(`/sync-jobs/${id}`, job)
  },

  deleteJob(id: number | string) {
    return apiClient.delete(`/sync-jobs/${id}`)
  },

  // replicaCompleta (3.23.0): syncoid con --force-delete per QUESTA corsa —
  // ricrea la destinazione se non ha snapshot in comune (dopo una migrazione live).
  runJob(id: number | string, replicaCompleta = false) {
    return apiClient.post(`/sync-jobs/${id}/run${replicaCompleta ? '?replica_completa=true' : ''}`)
  },

  runVmGroup(groupId: string, replicaCompleta = false) {
    return apiClient.post(`/sync-jobs/vm-group/${groupId}/run${replicaCompleta ? '?replica_completa=true' : ''}`)
  },

  toggleJob(id: number | string) {
    return apiClient.post(`/sync-jobs/${id}/toggle`)
  },

  createVMReplica(data: Record<string, unknown>) {
    return apiClient.post('/sync-jobs/vm-replica', data)
  },
}
