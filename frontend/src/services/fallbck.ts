import apiClient from './api'

export interface FallbckStato {
  accesa: boolean
  url: string
  url_agenti: string
  ha_chiave: boolean
  ha_ca: boolean
  raggiungibile: boolean
  versione: string | null
  errore: string | null
}

export interface FallbckAgente {
  id: string
  nome: string | null
  stato: string | null
  sistema: string | null
  versione: string | null
  ultimo_battito: string | null
}

export interface FallbckDestinazione {
  id: string
  nome: string
  datastore: string
  namespace: string
  endpoint: string
  token: string | null
}

export interface FallbckJob {
  id: string
  nome: string
  tipo: string
  agente_id: string
  target_id: string
  orario: string
  acceso: boolean
  motore: string | null
  host: string | null
  database: string[]
  modo: string | null
  cartelle: string[]
  escludi: string[]
  in_ritardo?: boolean
}

export interface FallbckCorsa {
  id: string
  job_id: string
  job: string | null
  agente: string | null
  stato: string
  inizio: string | null
  fine: string | null
  durata_s: number | null
  letti: number | null
  inviati: number | null
  snapshot: string | null
  errore: string | null
  file?: { percorso: string; byte: number }[]
  ripristino?: string[]
  ripristino_prova?: string[]
  insiemi?: { tipo: string; database: string; motivo: string | null }[]
}

export interface FallbckNuovoJob {
  nome: string
  tipo: 'database' | 'docker'
  agente_id: string
  target_id: string
  orario: string
  motore?: string
  host?: string
  profilo?: string
  database?: string[]
  modo?: string
  copy_only?: boolean
  include_log?: boolean
  cartelle?: string[]
  escludi?: string[]
}

export interface FallbckModificaJob {
  nome?: string
  orario?: string
  acceso?: boolean
  database?: string[]
  cartelle?: string[]
  escludi?: string[]
}

const fallbck = {
  stato: () => apiClient.get<FallbckStato>('/fallbck/stato').then(r => r.data),
  impostazioni: (d: { accesa?: boolean; url?: string; url_agenti?: string; chiave?: string; togli_chiave?: boolean }) =>
    apiClient.put<FallbckStato>('/fallbck/impostazioni', d).then(r => r.data),
  agenti: () => apiClient.get<FallbckAgente[]>('/fallbck/agenti').then(r => r.data),
  destinazioni: () => apiClient.get<FallbckDestinazione[]>('/fallbck/destinazioni').then(r => r.data),
  job: () => apiClient.get<FallbckJob[]>('/fallbck/job').then(r => r.data),
  corse: (limite = 100) => apiClient.get<FallbckCorsa[]>('/fallbck/corse', { params: { limite } }).then(r => r.data),
  corsa: (id: string) => apiClient.get<FallbckCorsa>(`/fallbck/corse/${id}`).then(r => r.data),
  esegui: (id: string) => apiClient.post(`/fallbck/job/${id}/esegui`).then(r => r.data),
  creaJob: (d: FallbckNuovoJob) => apiClient.post<FallbckJob>('/fallbck/job', d).then(r => r.data),
  modificaJob: (id: string, d: FallbckModificaJob) => apiClient.put<FallbckJob>(`/fallbck/job/${id}`, d).then(r => r.data),
  eliminaJob: (id: string) => apiClient.delete(`/fallbck/job/${id}`).then(r => r.data),
  gettone: (nome: string) =>
    apiClient.post<{ gettone: string; scade: string | null }>('/fallbck/gettoni', { nome }).then(r => r.data),
  ca: () => apiClient.get<string>('/fallbck/ca', { responseType: 'text' }).then(r => r.data),
}

export default fallbck
