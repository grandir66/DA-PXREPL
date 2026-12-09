import apiClient from './api'
import type { ScheduleConfig } from './schedule'

export interface VmDelLotto {
  vm_id: number
  vm_name?: string | null
  vm_type?: string
  source_node_id: number
  dest_vm_id?: number | null
  dest_vm_name?: string | null
}

export interface RigaLotto extends VmDelLotto {
  source_node_name: string
  dischi: Array<{ disk_name: string; dataset: string; size?: string; size_bytes: number }> | null
  spazio: number
  problemi: string[]
  avvisi: string[]
}

export interface LottoRichiesta {
  name: string
  lotto_id?: number | null
  dest_node_id: number
  dest_pool: string | null
  dest_subfolder: string
  somma_id: number
  suffisso: string
  schedule: string | null
  schedule_config: ScheduleConfig | null
  keep_snapshots: number
  register_vm: boolean
  vm: VmDelLotto[]
}

export interface VmNelLotto {
  vm_group_id: string
  vm_id: number
  vm_name?: string
  dest_vm_id: number
  dischi: number
  attiva: boolean
  stato: 'riuscita' | 'fallita' | 'in_corso' | 'mai'
  ultima: string | null
}

export interface Lotto {
  id: number
  name: string
  dest_node_id: number
  dest_node_name?: string
  dest_pool?: string
  dest_subfolder?: string
  somma_id: number
  suffisso?: string
  schedule: string | null
  schedule_config?: ScheduleConfig | null
  register_vm?: boolean
  keep_snapshots: number
  stato: 'riuscito' | 'in_parte' | 'fallito' | 'in_corso' | 'mai' | 'vuoto'
  vm_totali: number
  riuscita: number
  fallita: number
  in_corso: number
  mai: number
  vm: VmNelLotto[]
}

export default {
  elenco() {
    return apiClient.get<Lotto[]>('/replica-lotti')
  },
  anteprima(dati: LottoRichiesta) {
    return apiClient.post<{ righe: RigaLotto[]; bloccate: number; spazio: number }>('/replica-lotti/anteprima', dati)
  },
  crea(dati: LottoRichiesta) {
    return apiClient.post<{ lotto_id: number; create: number; non_create: number; vm: Array<{ vm_id: number; creata: boolean; motivo?: string }> }>('/replica-lotti', dati)
  },
  esegui(id: number) {
    return apiClient.post<{ avviate: number; saltate: Array<{ vm_group_id: string; motivo: string }> }>(`/replica-lotti/${id}/run`)
  },
  modifica(id: number, dati: { name?: string; keep_snapshots?: number; schedule?: string | null; schedule_config?: ScheduleConfig | null; cambia_pianificazione?: boolean }) {
    return apiClient.put<{ success: boolean }>(`/replica-lotti/${id}`, dati)
  },
  staccaVm(id: number, vmGroupId: string) {
    return apiClient.delete<{ job_lasciati: number }>(`/replica-lotti/${id}/vm/${encodeURIComponent(vmGroupId)}`)
  },
  sciogli(id: number) {
    return apiClient.delete<{ job_lasciati: number }>(`/replica-lotti/${id}`)
  },
}
