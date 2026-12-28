// Date e numeri nella lingua dell'interfaccia: una funzione sola al posto dei
// `toLocaleString()` sparsi (alcuni fissi su 'it-IT', altri sulla lingua del
// browser). Ogni vista passa di qui quando viene tradotta.
import { LOCALE_FORMATI, linguaCorrente } from '../i18n'

type Ingresso = string | number | Date | null | undefined

function locale(): string {
  return LOCALE_FORMATI[linguaCorrente()]
}

const SENZA_FUSO = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/

export function aData(v: Ingresso): Date | null {
  if (v === null || v === undefined || v === '') return null
  // Il backend salva in UTC e manda la data senza fuso («2026-12-10T00:30:40»):
  // letta così com'è il browser la prende per ora locale e la mostra un'ora
  // indietro (due d'estate) rispetto alla pianificazione, che è in ora locale.
  const testo = typeof v === 'string' && SENZA_FUSO.test(v) ? v.replace(' ', 'T') + 'Z' : v
  const d = testo instanceof Date ? testo : new Date(testo)
  return Number.isNaN(d.getTime()) ? null : d
}

/** Data e ora, es. «24/11/26, 19:33». Valore assente o illeggibile: `vuoto`. */
export function dataOra(
  v: Ingresso,
  opzioni: Intl.DateTimeFormatOptions = { dateStyle: 'short', timeStyle: 'short' },
  vuoto = '—',
): string {
  const d = aData(v)
  return d ? d.toLocaleString(locale(), opzioni) : vuoto
}

/** Solo la data. */
export function data(v: Ingresso, vuoto = '—'): string {
  const d = aData(v)
  return d ? d.toLocaleDateString(locale(), { dateStyle: 'short' }) : vuoto
}

/** Solo l'ora. */
export function ora(v: Ingresso, vuoto = '—'): string {
  const d = aData(v)
  return d ? d.toLocaleTimeString(locale(), { timeStyle: 'medium' }) : vuoto
}

/** Numero con i separatori della lingua. */
export function numero(v: number | null | undefined, opzioni?: Intl.NumberFormatOptions, vuoto = '—'): string {
  return typeof v === 'number' && Number.isFinite(v) ? v.toLocaleString(locale(), opzioni) : vuoto
}
