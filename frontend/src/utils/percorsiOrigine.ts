// Stesse regole di build_source_fs_path (engine_direct_rsync.py): il percorso del job
// è relativo al volume (Synology), a /share (QNAP) o a base_path (Linux).
import type { FileEndpoint } from '../services/fileEndpoints'
import { normalizeBrowsePath } from './pathSelection'

function radice(ep: FileEndpoint | null): string {
  if (!ep) return ''
  const extra = (ep.extra_config || {}) as { synology_volume?: string; ssh_volume?: string }
  if (ep.endpoint_type === 'synology')
    return `/${(extra.synology_volume || extra.ssh_volume || 'volume1').replace(/^\/+|\/+$/g, '')}`
  if (ep.endpoint_type === 'qnap') return '/share'
  if (ep.endpoint_type === 'linux') return (ep.base_path || '').trim().replace(/\/+$/, '')
  return ''
}

export function percorsoSulNas(ep: FileEndpoint | null, percorso: string): string {
  const p = normalizeBrowsePath(percorso)
  if (ep?.endpoint_type === 'synology' && p.startsWith('/volume')) return p
  return radice(ep) + p
}

/** Da quello che si scrive a mano (anche il percorso intero sul NAS) al percorso del job. */
export function percorsoDelJob(
  ep: FileEndpoint | null, scritto: string,
): { percorso: string } | { errore: 'nonValido' | 'altroVolume' } {
  let p = normalizeBrowsePath(scritto.replace(/\/{2,}/g, '/'))
  if (p.split('/').some((s) => s === '..' || s === '.')) return { errore: 'nonValido' }
  const r = radice(ep)
  if (r && (p === r || p.startsWith(`${r}/`))) p = p.slice(r.length) || '/'
  else if (ep?.endpoint_type === 'synology' && /^\/volume\d+(\/|$)/.test(p)) return { errore: 'altroVolume' }
  return p === '/' ? { errore: 'nonValido' } : { percorso: p }
}
