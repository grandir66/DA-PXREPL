import apiClient from './api'

export type EsitoControllo = 'critico' | 'avviso' | 'non_letto' | 'ok'
export type TipoOggetto = 'host' | 'pool' | 'storage' | 'datastore' | 'task' | 'copia'

export interface Voce {
  /** Quale controllo: la frase e la guida stanno nei file delle lingue. */
  codice: string
  esito: EsitoControllo
  tipo: TipoOggetto
  oggetto: string
  nodo: string | null
  dati: Record<string, string | number | null>
  da: string | null
  letto: string | null
}

export interface Anomalie {
  letto: string
  conteggi: Record<EsitoControllo, number>
  voci: Voce[]
}

export default {
  leggi: (rileggi = false) => apiClient.get<Anomalie>('/anomalie/', { params: { rileggi } }),
}
