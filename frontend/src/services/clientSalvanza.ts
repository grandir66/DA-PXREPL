import apiClient from './api'

export interface InstallerStato {
  versione_scelta: string | null
  pronta: boolean
  sistemi_pronti?: string[]
  versioni: { versione: string; impronta: string; sistemi?: string[] }[]
  fonte: string
}

export interface NodoPBS {
  id: number
  name: string
  hostname: string
  datastores: string[]
}

export type StatoBackupPC =
  'ok' | 'fermo' | 'fallito' | 'mai' | 'nessuno_visto' | 'non_letto' | 'in_attesa' | 'revocato'

export interface BackupPC {
  stato: StatoBackupPC
  ultimo: string | null
  giorni: number | null
  con_avvisi: boolean
  in_corso: boolean
  ultimo_errore: { quando: string | null; testo: string | null } | null
  visto_dal: string | null
}

export type Conservazione = Record<string, number>

export interface PrunePBS {
  job_id: string
  schedule: string | null
  tiene: Conservazione
  uguale: boolean | null
}

export interface PCSalvanza {
  backup: BackupPC
  id: number
  nome: string
  sistema: string
  token_id: string
  stato: 'attivo' | 'revocato' | 'in_attesa'
  creato: string | null
  creato_da: string | null
  ultimo_pacchetto: string | null
}

export interface ClienteSalvanza {
  id: number
  codice: string
  nome: string
  node_id: number
  node_name: string | null
  datastore: string
  namespace: string
  utente_pbs: string
  chiave_impronta: string | null
  cartelle: string[]
  orario: string
  esclusioni: string[]
  giorni_fermo: number
  conservazione: Conservazione
  prune_pbs: PrunePBS[]
  lettura: { motivo: 'nodo_assente' | 'spenta' | 'mai_letto' | 'vecchia' | 'task_non_letti' | null; quando: string | null }
  creato: string | null
  creato_da: string | null
  pc: PCSalvanza[]
}

export interface NuovoCliente {
  node_id: number
  datastore: string
  codice: string
  nome?: string
  cartelle?: string[]
  orario?: string
  esclusioni?: string[]
}

export const SISTEMI = ['windows', 'linux-x64', 'linux-arm64', 'macos-arm64', 'macos-x64'] as const

export interface LinkInstallazione { link: string; scade: string }

/** Salva un file arrivato dal backend col nome che il backend propone. */
export function salvaFile(dati: Blob, intestazione: string | undefined, ripiego: string) {
  const m = /filename="([^"]+)"/.exec(intestazione || '')
  const url = URL.createObjectURL(dati)
  const a = document.createElement('a')
  a.href = url
  a.download = m?.[1] || ripiego
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

const B = '/client-salvanza'

export default {
  installer: () => apiClient.get<InstallerStato>(`${B}/installer`),
  scaricaInstaller: (versione: string) => apiClient.post(`${B}/installer/scarica`, { versione }, { timeout: 600000 }),
  caricaInstaller: (versione: string, msi: File, sums: File) => {
    const f = new FormData()
    f.append('versione', versione)
    f.append('msi', msi)
    f.append('sums', sums)
    return apiClient.post(`${B}/installer/carica`, f, { headers: { 'Content-Type': 'multipart/form-data' }, timeout: 600000 })
  },
  scegliVersione: (versione: string) => apiClient.put(`${B}/installer/versione`, { versione }),
  nodi: () => apiClient.get<NodoPBS[]>(`${B}/nodi`),
  clienti: () => apiClient.get<ClienteSalvanza[]>(`${B}/clienti`),
  creaCliente: (c: NuovoCliente) => apiClient.post<ClienteSalvanza>(`${B}/clienti`, c, { timeout: 180000 }),
  impostaControllo: (id: number, giorni_fermo: number, conservazione: Conservazione) =>
    apiClient.put(`${B}/clienti/${id}/controllo`, { giorni_fermo, conservazione }),
  chiave: (id: number) => apiClient.get(`${B}/clienti/${id}/chiave`, { responseType: 'blob' }),
  nuovoPC: (clienteId: number, nome: string, sistema = 'windows') =>
    apiClient.post<LinkInstallazione>(`${B}/clienti/${clienteId}/pc`, { nome, sistema }),
  rifai: (pcId: number) => apiClient.post<LinkInstallazione>(`${B}/pc/${pcId}/rifai`, {}, { timeout: 180000 }),
  revoca: (pcId: number) => apiClient.post(`${B}/pc/${pcId}/revoca`, {}, { timeout: 180000 }),
}
