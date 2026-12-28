import apiClient from './api'
import type { ScheduleConfig } from './schedule'

/** Replica via PBS, senza ZFS (3.53.0). Rotte in backend/routers/replica_pbs.py */

export interface ReteMappa { bridge?: string | null; vlan?: number | null }

export interface ReplicaPbs {
  id: number
  name: string
  gruppo: string | null
  source_node_id: number
  source_node: string | null
  vm_id: number
  vm_name: string | null
  pbs_node_id: number
  pbs_node: string | null
  pbs_datastore: string | null
  pbs_lettura_node_id: number | null
  pbs_lettura_node: string | null
  pbs_lettura_remote: string | null
  dest_node_id: number
  dest_node: string | null
  dest_vm_id: number
  dest_vm_name: string | null
  dest_storage: string
  dischi_storage: Record<string, string>
  reti: Record<string, ReteMappa>
  rete_staccata: boolean
  togli_cicustom: boolean
  togli_hookscript: boolean
  backup_mode: string
  schedule: string | null
  schedule_config: ScheduleConfig | null
  notify_mode: string
  is_active: boolean
  tieni: number
  current_status: string
  fase: string | null
  primo_giro_fatto: boolean
  replica_coerente: boolean
  ultimo_snapshot: string | null
  ultimo_backup_at: string | null
  last_run: string | null
  last_status: string | null
  last_error: string | null
  last_duration: number | null
  last_blocchi: number | null
  last_byte: number | null
  run_count: number
  error_count: number
  consecutive_failures: number
}

export interface VmCluster { vmid: number; name: string; status: string; node: string; node_id: number | null }

export interface VmScelta {
  vm_id: number
  source_node_id?: number | null
  vm_name?: string | null
  dest_vm_id: number
  dest_vm_name?: string | null
  dischi_storage: Record<string, string>
  reti: Record<string, ReteMappa>
}

export interface CreaReplicaPbs {
  nome: string
  source_node_id: number
  pbs_node_id: number
  pbs_datastore?: string | null
  pbs_lettura_node_id?: number | null
  pbs_lettura_datastore?: string | null
  pbs_lettura_remote?: string | null
  pbs_lettura_remote_store?: string | null
  dest_node_id: number
  dest_storage: string
  rete_staccata: boolean
  togli_cicustom: boolean
  togli_hookscript: boolean
  backup_mode: string
  schedule: string | null
  schedule_config: ScheduleConfig | null
  notify_mode: string
  tieni: number
  vms: VmScelta[]
}

/** Campi uguali per tutto il gruppo: si mandano solo quelli toccati. */
export interface CampiGruppo {
  gruppo?: string
  schedule_config?: ScheduleConfig
  notify_mode?: string
  backup_mode?: string
  is_active?: boolean
  tieni?: number
}

export interface Controllo { controllo: string; ok: boolean; dettaglio: string }

export interface RigaRegistro {
  id: number
  status: string
  message: string | null
  error: string | null
  duration: number | null
  transferred: string | null
  snapshot: string | null
  trigger_source: string | null
  started_at: string | null
  completed_at: string | null
}

export default {
  elenco: () => apiClient.get<ReplicaPbs[]>('/replica-pbs'),
  crea: (b: CreaReplicaPbs) => apiClient.post<ReplicaPbs[]>('/replica-pbs', b),
  modifica: (id: number, b: Partial<ReplicaPbs>) => apiClient.put<ReplicaPbs>(`/replica-pbs/${id}`, b),
  modificaGruppo: (ids: number[], campi: CampiGruppo) => apiClient.put<ReplicaPbs[]>('/replica-pbs/gruppo', { ids, campi }),
  elimina: (id: number) => apiClient.delete(`/replica-pbs/${id}`),
  avvia: (id: number) => apiClient.post(`/replica-pbs/${id}/run`),
  prova: (id: number) => apiClient.post<{ controlli: Controllo[] }>(`/replica-pbs/${id}/prova`, {}, { timeout: 300000 }),
  rifai: (id: number) => apiClient.post<ReplicaPbs>(`/replica-pbs/${id}/rifai`),
  registro: (id: number) => apiClient.get<RigaRegistro[]>(`/replica-pbs/${id}/log`),
  vmCluster: (nodeId: number) => apiClient.get<VmCluster[]>(`/replica-pbs/vm-cluster?node_id=${nodeId}`),
  remoti: (pbsNodeId: number) => apiClient.get<{ name: string; host: string }[]>(`/replica-pbs/remoti?pbs_node_id=${pbsNodeId}`),
}
