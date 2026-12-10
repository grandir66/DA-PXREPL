import type { ScheduleConfig, WeekDay } from '../services/schedule'

const GIORNI: WeekDay[] = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat']
const due = (n: string) => n.padStart(2, '0')

/** Da un cron salvato alla scelta a riquadri dell'editor dell'orario.
 *  Quello che i riquadri non sanno dire resta «Avanzato» col cron com'è. */
export function cronAConfig(cron?: string | null): ScheduleConfig {
  const c = (cron || '').trim()
  if (!c) return { kind: 'manual' }
  const p = c.split(/\s+/)
  if (p.length !== 5) return { kind: 'advanced', cron: c }
  const [min, ora, giorno, mese, sett] = p as [string, string, string, string, string]
  const num = (s: string) => /^\d+$/.test(s)
  if (mese !== '*' || !num(min)) return { kind: 'advanced', cron: c }
  if (ora === '*' && giorno === '*' && sett === '*') return { kind: 'hourly', minute: Number(min) }
  if (!num(ora)) return { kind: 'advanced', cron: c }
  const time = `${due(ora)}:${due(min)}`
  if (giorno === '*' && sett === '*') return { kind: 'daily', time }
  if (giorno === '*' && /^[0-7](,[0-7])*$/.test(sett)) {
    const weekdays = [...new Set(sett.split(',').map((d) => GIORNI[Number(d) % 7] as WeekDay))]
    return { kind: 'weekly', time, weekdays }
  }
  if (num(giorno) && sett === '*') return { kind: 'monthly', time, day_of_month: Number(giorno) }
  return { kind: 'advanced', cron: c }
}
