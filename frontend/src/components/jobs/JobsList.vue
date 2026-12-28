<template>
  <div class="jobs-list">
    <div class="jl-toolbar">
      <input
        v-model="filter"
        type="text"
        class="form-input jl-search"
        :placeholder="t('elencoJob.filtro')"
      />
      <select v-model="statusFilter" class="form-input jl-status">
        <option value="all">{{ t('elencoJob.tuttiGliStati') }}</option>
        <option value="active">{{ t('elencoJob.soloAttivi') }}</option>
        <option value="paused">{{ t('elencoJob.disattivati') }}</option>
        <option value="failed">{{ t('elencoJob.falliti') }}</option>
        <option value="success">{{ t('elencoJob.riusciti') }}</option>
        <option value="running">{{ t('elencoJob.inCorso') }}</option>
      </select>
      <button
        class="btn btn-icon"
        :title="loading ? t('comune.aggiornoInCorso') : t('elencoJob.aggiorna')"
        :aria-label="t('elencoJob.aggiorna')"
        :disabled="loading"
        @click="$emit('refresh')"
      >
        <Icon name="refresh" :size="15" :class="{ spin: loading }" />
      </button>
    </div>

    <div v-if="loading && groups.length === 0" class="jl-empty">{{ t('comune.caricamento') }}</div>
    <div v-else-if="groups.length === 0" class="jl-empty">
      {{ t('elencoJob.nessuno') }}
    </div>

    <div v-else class="table-container">
    <table class="data-table jl-table">
      <thead>
        <tr>
          <th class="jl-col-vm">{{ t('elencoJob.vmJob') }}</th>
          <th class="jl-col-route">{{ t('elencoJob.percorso') }}</th>
          <th>{{ t('elencoJob.pianificazione') }}</th>
          <th>{{ t('elencoJob.ultima') }}</th>
          <th>{{ t('elencoJob.copie') }}</th>
          <th>{{ t('comune.stato') }}</th>
          <th class="actions">{{ t('comune.azioni') }}</th>
        </tr>
      </thead>
      <tbody>
        <template v-for="g in groups" :key="g.key">
          <tr
            class="jl-row jl-vm-row"
            :class="{ expanded: expanded.has(g.key) }"
            @click="toggle(g)"
          >
            <td>
              <button
                v-if="g.jobs.length > 1"
                class="jl-toggle"
                :aria-expanded="expanded.has(g.key)"
                @click.stop="toggle(g)"
              >
                <Icon :name="expanded.has(g.key) ? 'chevron-down' : 'chevron-right'" :size="14" />
              </button>
              <span v-else class="jl-toggle-spacer"></span>
              <div class="jl-vm-block">
                <span v-if="g.vm_id" class="jl-vm-id">#{{ g.vm_id }}</span>
                <span class="jl-vm-name">{{ g.vm_name || (g.primary.name) }}</span>
                <span
                  v-if="g.vm_type"
                  class="jl-vm-type"
                  :class="`type-${g.vm_type}`"
                >{{ g.vm_type }}</span>
                <span class="jl-job-count" v-if="g.jobs.length > 1">
                  {{ t('elencoJob.nJob', { n: g.jobs.length }) }}
                </span>
              </div>
            </td>
            <td>
              <div class="jl-route">
                <span class="jl-node">{{ routeSrc(g.primary) }}</span>
                <span class="jl-arrow">→</span>
                <span class="jl-node">{{ routeDst(g.primary) }}</span>
              </div>
              <div v-if="lottoDi(g)" class="jl-posizione">▣ {{ t('elencoJob.delLotto', { nome: lottoDi(g) }) }}</div>
              <div v-if="posizioneDi(g) && posizioneDi(g)!.esito === 'spostata'" class="jl-posizione">
                {{ t('elencoJob.oraSu', { nodo: posizioneDi(g)!.nodo }) }}
              </div>
              <div v-else-if="posizioneDi(g) && posizioneDi(g)!.esito === 'non_censito'" class="jl-posizione jl-posizione-guasta">
                ▲ {{ t('elencoJob.nodoNonCensito', { nodo: posizioneDi(g)!.nodo }) }}
              </div>
              <div v-else-if="posizioneDi(g) && posizioneDi(g)!.esito === 'sulla_destinazione'" class="jl-posizione jl-posizione-guasta">
                ▲ {{ t('elencoJob.sullaDestinazione', { nodo: posizioneDi(g)!.nodo }) }}
              </div>
              <div v-else-if="g.primary.raw?.nodo_precedente && g.primary.raw?.spostata_il" class="jl-posizione">
                {{ t('elencoJob.spostataIl', { data: soloData(g.primary.raw.spostata_il), nodo: g.primary.raw.nodo_precedente }) }}
              </div>
            </td>
            <td>
              <span class="jl-schedule">{{ humanSchedule(g.primary) }}</span>
            </td>
            <td>
              <span class="jl-run">{{ formatRun(g.primary.last_run) }}</span>
            </td>
            <td @click.stop>
              <button
                v-if="copieDi(g)"
                class="jl-copie"
                :class="{ 'jl-copie-zero': copieDi(g)!.copie === 0 }"
                :title="titoloCopie(g)"
                @click="$emit('show-copie', g.primary)"
              >
                <template v-if="copieDi(g)!.copie === null">?</template>
                <template v-else-if="copieDi(g)!.copie === 0">▲ 0</template>
                <template v-else>{{ copieDi(g)!.copie }}/{{ copieDi(g)!.da_tenere }}</template>
              </button>
              <span v-else class="jl-run subtle">—</span>
            </td>
            <td class="jl-stato">
              <div v-if="groupIsLive(g)" class="jl-progress-cell">
                <div class="jl-progress-row">
                  <StatusPill :label="t('elencoJob.stato.running')" tone="info" />
                  <span v-if="groupProgress(g)" class="jl-progress-pct">{{ groupProgress(g)!.percent.toFixed(1) }}%</span>
                  <span v-else-if="g.primary?.group_disks_total && g.primary.group_disks_total > 1" class="jl-progress-pct subtle">
                    {{ t('elencoJob.dischi', { fatti: g.jobs.filter(j => jobStatus(j) === 'success').length, totale: g.primary.group_disks_total }) }}
                  </span>
                </div>
                <div class="jl-progress-bar">
                  <div
                    class="jl-progress-fill"
                    :class="{ indeterminate: !groupProgress(g) }"
                    :style="groupProgress(g) ? { width: `${Math.min(100, Math.max(0, groupProgress(g)!.percent))}%` } : undefined"
                  />
                </div>
              </div>
              <template v-else>
                <StatusPill :label="statusLabel(groupStatus(g))" :tone="fermaDa(g) ? 'neutral' : toni[groupStatus(g)]" />
                <span v-if="fermaDa(g)" class="badge badge-warning" :title="t('elencoJob.fermaAiuto', { data: soloData(ultimaCorsa(g)) })">▲ {{ t('elencoJob.ferma', { n: fermaDa(g) }) }}</span>
                <span v-if="g.jobs.some(j => !j.is_active)" class="badge badge-outline">{{ t('elencoJob.disattivato') }}</span>
                <span v-if="g.jobs.some(j => j.raw?.richiede_replica_completa && j.raw?.da_riallineare)" class="badge badge-warning" :title="t('elencoJob.completaInCodaAiuto')">{{ t('elencoJob.completaInCoda') }}</span>
                <span v-else-if="g.jobs.some(j => j.raw?.richiede_replica_completa)" class="badge badge-warning" :title="t('elencoJob.completaRichiestaAiuto')">{{ t('elencoJob.completaRichiesta') }}</span>
                <span v-if="avvioDi(g.primary)?.avvio === 'no'" class="badge badge-warning" :title="t('elencoJob.nonParteAiuto', { motivo: avvioDi(g.primary)!.motivo || '—' })">▲ {{ t('elencoJob.nonParte') }}</span>
                <span v-if="avvioDi(g.primary)?.dischi_scoperti.length" class="badge badge-warning" :title="t('elencoJob.scopertiAiuto', { dischi: avvioDi(g.primary)!.dischi_scoperti.join(', ') })">{{ t('elencoJob.scoperti', { n: avvioDi(g.primary)!.dischi_scoperti.length }) }}</span>
                <span v-if="avvioDi(g.primary)?.scostamenti.length" class="badge badge-outline" :title="titoloScostamenti(g.primary)">{{ t('elencoJob.scostata') }}</span>
              </template>
            </td>
            <td class="actions" @click.stop>
              <div class="row-actions">
                <button
                  class="btn btn-sm btn-icon"
                  :title="g.jobs.length > 1 ? t('elencoJob.eseguiTutti', { n: g.jobs.length }) : t('elencoJob.eseguiOra')"
                  :aria-label="t('elencoJob.eseguiOra')"
                  @click="$emit('run', g.primary, g)"
                ><Icon name="play" :size="14" /></button>
                <button
                  v-if="g.primary.kind === 'syncoid' || g.primary.kind === 'pve_native'"
                  class="btn btn-sm btn-icon"
                  :title="t('elencoJob.logDalVivo')"
                  :aria-label="t('elencoJob.logDalVivo')"
                  @click="$emit('show-log', g.primary)"
                ><Icon name="scroll-text" :size="14" /></button>
                <button
                  class="btn btn-sm btn-icon"
                  :title="t('comune.modifica')"
                  :aria-label="t('comune.modifica')"
                  @click="$emit('edit', g.primary)"
                ><Icon name="pencil" :size="14" /></button>
                <RowMenu :items="vociMenu(g.primary)" />
              </div>
            </td>
          </tr>
          <template v-if="expanded.has(g.key) && g.jobs.length > 1">
            <tr v-for="j in g.jobs" :key="`${g.key}-${j.kind}-${j.id}`" class="jl-row jl-job-row">
              <td>
                <span class="jl-toggle-spacer"></span>
                <span class="jl-job-kind" :class="`kind-${j.kind}`">{{ kindShort(j.kind) }}</span>
                <span class="jl-job-name">{{ j.name }}</span>
              </td>
              <td>
                <div class="jl-route subtle">
                  <span>{{ j.source_dataset || j.source_storage || routeSrc(j) }}</span>
                  <span class="jl-arrow">→</span>
                  <span>{{ j.dest_dataset || j.pbs_datastore || routeDst(j) }}</span>
                </div>
              </td>
              <td><span class="jl-schedule subtle">{{ humanSchedule(j) }}</span></td>
              <td><span class="jl-run subtle">{{ formatRun(j.last_run) }}</span></td>
              <td></td>
              <td>
                <div v-if="jobIsLive(j)" class="jl-progress-cell">
                  <div class="jl-progress-row">
                    <StatusPill :label="t('elencoJob.stato.running')" tone="info" />
                    <span v-if="jobProgress(j)" class="jl-progress-pct">{{ jobProgress(j)!.percent.toFixed(1) }}%</span>
                  </div>
                  <div class="jl-progress-bar">
                    <div
                      class="jl-progress-fill"
                      :class="{ indeterminate: !jobProgress(j) }"
                      :style="jobProgress(j) ? { width: `${Math.min(100, Math.max(0, jobProgress(j)!.percent))}%` } : undefined"
                    />
                  </div>
                </div>
                <StatusPill v-else :label="statusLabel(jobStatus(j))" :tone="toni[jobStatus(j)]" />
              </td>
              <td class="actions">
                <div class="row-actions">
                  <button class="btn btn-sm btn-icon" :title="t('elencoJob.esegui')" :aria-label="t('elencoJob.esegui')" @click="$emit('run', j, g)"><Icon name="play" :size="14" /></button>
                  <button v-if="j.kind === 'syncoid' || j.kind === 'pve_native'" class="btn btn-sm btn-icon" :title="t('elencoJob.logDalVivo')" :aria-label="t('elencoJob.logDalVivo')" @click="$emit('show-log', j)"><Icon name="scroll-text" :size="14" /></button>
                  <button class="btn btn-sm btn-icon" :title="t('comune.modifica')" :aria-label="t('comune.modifica')" @click="$emit('edit', j)"><Icon name="pencil" :size="14" /></button>
                  <RowMenu :items="vociMenu(j)" />
                </div>
              </td>
            </tr>
          </template>
        </template>
      </tbody>
    </table>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import type { UnifiedJob, JobKind } from '../../stores/replication'
import { useI18n } from 'vue-i18n'
import { aData, dataOra, data as soloData } from '../../utils/formato'
import { cronToHuman } from '../../utils/cronHuman'
import type { AvvioReplica, PosizioneVm, RiepilogoCopie } from '../../services/syncJobs'
import Icon from '../ui/Icon.vue'
import RowMenu, { type RowMenuItem } from '../ui/RowMenu.vue'
import StatusPill, { type StatusTone } from '../ui/StatusPill.vue'

interface JobGroup {
  key: string
  vm_id?: number | string
  vm_name?: string
  vm_type?: string
  jobs: UnifiedJob[]
  primary: UnifiedJob  // primo job del gruppo (sempre presente): evita jobs[0] possibly undefined
}

const { t, te, locale } = useI18n()

const props = withDefaults(
  defineProps<{
    jobs: UnifiedJob[]
    loading?: boolean
    /** copie sulla destinazione, per id del job (solo repliche ZFS) */
    copie?: Record<number, RiepilogoCopie>
    /** dove sta adesso la VM di ogni job di replica, per id del job */
    posizioni?: Record<number, PosizioneVm>
    /** se la replica si accenderebbe, per id del job */
    avvii?: Record<number, AvvioReplica>
    /** nome del lotto, per id del lotto */
    nomiLotto?: Record<number, string>
  }>(),
  {
    loading: false,
    copie: () => ({}),
    posizioni: () => ({}),
    avvii: () => ({}),
    nomiLotto: () => ({}),
  }
)

function lottoDi(g: JobGroup): string | undefined {
  const id = (g.primary.raw as { lotto_id?: number | null } | undefined)?.lotto_id
  return id ? props.nomiLotto[id] : undefined
}

function posizioneDi(g: JobGroup): PosizioneVm | undefined {
  if (g.primary.kind !== 'syncoid' && g.primary.kind !== 'pve_native') return undefined
  return props.posizioni[Number(g.primary.id)]
}

function copieDi(g: JobGroup): RiepilogoCopie | undefined {
  if (g.primary.kind !== 'syncoid') return undefined
  return props.copie[Number(g.primary.id)]
}

function dataBreve(epoch: number | null): string {
  return epoch ? soloData(new Date(epoch * 1000)) : '—'
}

const toni: Record<'success' | 'failed' | 'running' | 'idle', StatusTone> = {
  success: 'success', failed: 'danger', running: 'info', idle: 'neutral',
}

function titoloCopie(g: JobGroup): string {
  const c = copieDi(g)
  if (!c) return t('elencoJob.copieApri')
  if (c.copie === null) return `${t('elencoJob.copieNonSo')} · ${t('elencoJob.copieApri')}`
  if (c.copie === 0) return `${t('elencoJob.copieZero')} · ${t('elencoJob.copieApri')}`
  return `${t('elencoJob.copieDi', { n: c.copie, tot: c.da_tenere })} ${t('elencoJob.copieDal', { data: dataBreve(c.piu_vecchia) })} · ${t('elencoJob.copieApri')}`
}

function avvioDi(j: UnifiedJob): AvvioReplica | undefined {
  return j.kind === 'syncoid' ? props.avvii[Number(j.id)] : undefined
}

function titoloScostamenti(j: UnifiedJob): string {
  const voci = (avvioDi(j)?.scostamenti ?? []).map(s => `${s.voce}: ${s.originale || '—'} → ${s.replica || '—'}`)
  return `${t('elencoJob.scostataAiuto')}\n${voci.join('\n')}`
}

function vociMenu(j: UnifiedJob): RowMenuItem[] {
  const attivo = j.is_active !== false
  const scoperti = avvioDi(j)?.dischi_scoperti ?? []
  const aggiungi: RowMenuItem[] = scoperti.length && j.raw?.vm_group_id
    ? [{ label: t('elencoJob.aggiungiDischi', { dischi: scoperti.join(', ') }), icon: 'plus', action: () => emit('aggiungi-dischi', j) }]
    : []
  return [
    ...aggiungi,
    {
      label: attivo ? t('elencoJob.disattivaJob') : t('elencoJob.attivaJob'),
      icon: attivo ? 'pause' : 'power',
      action: () => emit('toggle-active', j),
    },
    { separator: true },
    { label: t('comune.elimina'), icon: 'trash', danger: true, action: () => emit('delete', j) },
  ]
}

const emit = defineEmits<{
  (e: 'edit', j: UnifiedJob): void
  /** Run del singolo job; il secondo argomento (gruppo opzionale) e'
   *  presente quando il click avviene sulla riga aggregata di una VM
   *  con piu' disk-job: in tal caso il consumer dovrebbe far partire
   *  TUTTI i job del gruppo via /vm-group/{id}/run. */
  (e: 'run', j: UnifiedJob, group?: { jobs: UnifiedJob[] }): void
  (e: 'delete', j: UnifiedJob): void
  (e: 'refresh'): void
  (e: 'show-log', j: UnifiedJob): void
  (e: 'show-copie', j: UnifiedJob): void
  (e: 'aggiungi-dischi', j: UnifiedJob): void
  (e: 'toggle-active', j: UnifiedJob): void
}>()

const filter = ref('')
const statusFilter = ref<'all' | 'active' | 'paused' | 'failed' | 'success' | 'running'>('all')
const expanded = ref<Set<string>>(new Set())

const groups = computed<JobGroup[]>(() => {
  const q = filter.value.trim().toLowerCase()
  const filtered = props.jobs.filter(j => {
    if (q) {
      const hay = [
        j.name,
        j.vm_name,
        String(j.vm_id ?? ''),
        j.source_node_name,
        j.dest_node_name,
        j.pbs_node_name,
      ]
        .filter(Boolean)
        .join(' ')
        .toLowerCase()
      if (!hay.includes(q)) return false
    }
    if (statusFilter.value !== 'all') {
      const s = jobStatus(j)
      if (statusFilter.value === 'active' && j.is_active === false) return false
      if (statusFilter.value === 'paused' && j.is_active !== false) return false
      if (
        ['failed', 'success', 'running'].includes(statusFilter.value) &&
        s !== statusFilter.value
      )
        return false
    }
    return true
  })

  const out: JobGroup[] = []
  const idx = new Map<string, JobGroup>()
  for (const j of filtered) {
    const key =
      j.vm_id != null
        ? `vm:${j.vm_id}:${(j.kind === 'syncoid' || j.kind === 'pve_native') && j.raw?.vm_group_id ? j.raw.vm_group_id : 'all'}`
        : `solo:${j.kind}:${j.id}`
    let g = idx.get(key)
    if (!g) {
      g = { key, vm_id: j.vm_id, vm_name: j.vm_name, vm_type: j.vm_type, jobs: [], primary: j }
      idx.set(key, g)
      out.push(g)
    }
    g.jobs.push(j)
  }
  return out
})

function toggle(g: JobGroup) {
  if (g.jobs.length === 1) return
  if (expanded.value.has(g.key)) expanded.value.delete(g.key)
  else expanded.value.add(g.key)
  // forza reattività
  expanded.value = new Set(expanded.value)
}

function jobStatus(j: UnifiedJob): 'success' | 'failed' | 'running' | 'idle' {
  if (j.is_replicating) return 'running'
  const cur = (j.current_status || '').toLowerCase()
  if (['running', 'backing_up', 'restoring', 'registering'].includes(cur)) return 'running'
  const last = (j.last_status || '').toLowerCase()
  if (last === 'running' || last === 'started') return 'running'
  if (['success', 'completed', 'ok'].includes(last)) return 'success'
  if (['error', 'failed'].includes(last)) return 'failed'
  return 'idle'
}

function jobProgress(j: UnifiedJob) {
  return j.transfer_progress ?? j.raw?.transfer_progress ?? null
}

function jobIsLive(j: UnifiedJob) {
  return !!j.is_replicating
}

function groupIsLive(g: JobGroup) {
  if (g.jobs.some(j => j.group_is_running)) return true
  return g.jobs.some(j => jobStatus(j) === 'running')
}

function groupProgress(g: JobGroup) {
  if (!groupIsLive(g)) return null
  const p = g.primary?.group_transfer_progress ?? g.primary?.raw?.group_transfer_progress
  if (p && typeof p.percent === 'number') return p
  return null
}

function groupStatus(g: JobGroup): 'success' | 'failed' | 'running' | 'idle' {
  if (g.jobs.some(j => jobStatus(j) === 'running')) return 'running'
  if (g.jobs.some(j => jobStatus(j) === 'failed')) return 'failed'
  if (g.jobs.every(j => jobStatus(j) === 'success')) return 'success'
  return 'idle'
}

/** La corsa più vecchia fra i dischi del gruppo: la VM è aggiornata quanto il disco più indietro. */
function ultimaCorsa(g: JobGroup): Date | null {
  const date = g.jobs.map(j => aData(j.last_run)).filter((d): d is Date => d !== null)
  return date.length ? new Date(Math.min(...date.map(d => d.getTime()))) : null
}

/** Ogni quanti giorni la replica dovrebbe girare. A mano o spenta: una settimana. */
function giorniAttesi(j: UnifiedJob): number {
  const cfg = j.schedule_config
  if (j.is_active === false) return 7
  if (!cfg?.kind) return j.schedule ? 31 : 7
  switch (cfg.kind) {
    case 'hourly':
    case 'every_n_hours':
    case 'daily': return 1
    case 'every_n_days': return Number(cfg.days) || 1
    case 'manual':
    case 'weekly': return 7
    default: return 31
  }
}

/** Da quanti giorni una replica «Riuscita» non gira più, oltre il doppio del suo
 *  passo: «Riuscito» in verde diceva a posto una copia vecchia di settimane. */
function fermaDa(g: JobGroup): number {
  if (g.primary.kind !== 'syncoid' && g.primary.kind !== 'pve_native') return 0
  if (groupStatus(g) !== 'success') return 0
  const ultima = ultimaCorsa(g)
  if (!ultima) return 0
  const giorni = Math.floor((Date.now() - ultima.getTime()) / 86_400_000)
  const aMano = g.primary.is_active === false || g.primary.schedule_config?.kind === 'manual'
    || (!g.primary.schedule_config?.kind && !g.primary.schedule)
  return giorni >= giorniAttesi(g.primary) * (aMano ? 1 : 2) ? giorni : 0
}

function statusLabel(s: string): string {
  return te(`elencoJob.stato.${s}`) ? t(`elencoJob.stato.${s}`) : s
}

const humanCache = new Map<string, string>()
function humanSchedule(j: UnifiedJob) {
  const cfg = j.schedule_config
  if (cfg && cfg.kind) {
    const key = locale.value + JSON.stringify(cfg)
    if (humanCache.has(key)) return humanCache.get(key)!
    // best-effort sincrono: uso una traduzione locale leggera
    const out = humanizeLocal(cfg)
    humanCache.set(key, out)
    return out
  }
  // Senza config l'etichetta viene dal cron, che è quello che lo scheduler esegue.
  if (j.schedule) return cronToHuman(j.schedule)
  return t('elencoJob.pian.manuale')
}

function humanizeLocal(cfg: any): string {
  switch (cfg.kind) {
    case 'manual':
      return t('elencoJob.pian.manuale')
    case 'hourly':
      return t('elencoJob.pian.ogniOra', { mm: String(cfg.minute ?? 0).padStart(2, '0') })
    case 'every_n_hours':
      return t('elencoJob.pian.ogniNOre', { n: cfg.hours, mm: String(cfg.minute ?? 0).padStart(2, '0') })
    case 'daily':
      return t('elencoJob.pian.giornaliero', { ora: cfg.time })
    case 'every_n_days':
      return t('elencoJob.pian.ogniNGiorni', { n: cfg.days, ora: cfg.time })
    case 'weekly': {
      const days = (cfg.weekdays || []).map((d: string) => (te(`giorni.brevi.${d}`) ? t(`giorni.brevi.${d}`) : d)).join(', ')
      return t('elencoJob.pian.settimanale', { giorni: days, ora: cfg.time })
    }
    case 'monthly':
      return t('elencoJob.pian.mensile', { giorno: cfg.day_of_month, ora: cfg.time })
    case 'advanced':
      return t('elencoJob.pian.avanzato', { cron: cfg.cron })
  }
  return cfg.cron || '—'
}

function formatRun(iso?: string | null) {
  if (!iso) return t('comune.maiMinuscolo')
  return dataOra(iso, { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }, iso)
}

function routeSrc(j: UnifiedJob) {
  if (j.kind === 'syncoid' || j.kind === 'pve_native') return j.source_node_name || '?'
  if (j.kind === 'backup_pbs') return j.source_node_name || '?'
  if (j.kind === 'recovery_pbs') return `${j.source_node_name || '?'} → ${j.pbs_node_name || 'PBS'}`
  return '?'
}
function routeDst(j: UnifiedJob) {
  if (j.kind === 'syncoid' || j.kind === 'pve_native') return j.dest_node_name || '?'
  if (j.kind === 'backup_pbs') return `${j.pbs_node_name || 'PBS'}/${j.pbs_datastore || ''}`
  if (j.kind === 'recovery_pbs') return j.dest_node_name || '?'
  return '?'
}

function kindShort(k: JobKind) {
  if (k === 'syncoid') return 'ZFS'
  if (k === 'pve_native') return 'PVE'
  if (k === 'backup_pbs') return 'PBS-B'
  return 'PBS-R'
}
</script>

<style scoped>
.jobs-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}
.jl-toolbar {
  display: flex;
  gap: var(--space-2);
  align-items: center;
}
.jl-search {
  flex: 1;
  min-width: 200px;
}
.jl-status {
  max-width: 200px;
}
.jl-empty {
  padding: var(--space-5);
  text-align: center;
  color: var(--color-text-secondary);
  border: 1px dashed var(--color-border);
  border-radius: var(--radius-md);
}

.jl-vm-row {
  cursor: pointer;
  transition: background 0.12s;
}
.jl-vm-row.expanded td {
  background: var(--color-primary-dim);
}
.jl-job-row td {
  background: var(--color-bg-element);
  color: var(--color-text-secondary);
}
.jl-job-row td:first-child {
  padding-left: 16px;
}

.jl-toggle {
  background: none;
  border: 0;
  color: var(--color-text-secondary);
  cursor: pointer;
  margin-right: 2px;
  width: 18px;
  display: inline-flex;
  vertical-align: middle;
  padding: 0;
}
.jl-toggle-spacer {
  display: inline-block;
  width: 20px;
}
.jl-vm-block {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
}
.jl-vm-id {
  font-family: var(--font-mono);
  color: var(--color-text-secondary);
  font-size: var(--t-small);
}
.jl-vm-name {
  font-weight: 600;
  color: var(--color-text-primary);
}
.jl-vm-type {
  font-size: var(--t-small);
  padding: 0 5px;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
  color: var(--color-text-secondary);
}
.jl-vm-type.type-qemu {
  border-color: var(--color-info-fg);
  color: var(--color-info-fg);
}
.jl-vm-type.type-lxc {
  border-color: var(--color-zfs);
  color: var(--color-zfs);
}
.jl-job-count {
  font-size: var(--t-small);
  padding: 0 5px;
  border-radius: var(--radius-sm);
  background: var(--color-bg-element);
  color: var(--color-text-secondary);
}

.jl-job-kind {
  font-family: var(--font-mono);
  font-size: var(--t-small);
  padding: 1px 6px;
  border-radius: var(--radius-sm);
  background: var(--color-bg-element);
  color: var(--color-text-secondary);
  margin-right: 6px;
}
.jl-job-kind.kind-syncoid {
  color: var(--color-zfs);
  border: 1px solid var(--color-zfs);
}
.jl-job-kind.kind-pve_native {
  color: var(--color-info-fg);
  border: 1px solid var(--color-info-fg);
}
.jl-job-kind.kind-backup_pbs,
.jl-job-kind.kind-recovery_pbs {
  color: var(--color-pbs);
  border: 1px solid var(--color-pbs);
}
.jl-job-name {
  font-weight: 500;
}

.jl-route {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  font-size: var(--t-small);
}
.jl-route.subtle {
  font-family: var(--font-mono);
  font-size: var(--t-small);
}
.jl-arrow {
  color: var(--color-text-tertiary);
}
.jl-node {
  color: var(--color-text-primary);
}

.jl-schedule {
  font-size: var(--t-small);
}
.jl-schedule.subtle {
  color: var(--color-text-secondary);
}
.jl-posizione {
  display: inline;
  margin-left: 8px;
  font-size: var(--t-small);
  color: var(--color-text-secondary);
}
.jl-posizione-guasta {
  font-weight: 700;
  color: inherit;
}
.jl-copie {
  background: none;
  border: 1px solid var(--border-color);
  border-radius: 4px;
  padding: 0 6px;
  height: 22px;
  font-variant-numeric: tabular-nums;
  color: inherit;
  font-size: var(--t-small);
  cursor: pointer;
  text-align: left;
  white-space: nowrap;
}
.jl-copie:hover {
  border-color: var(--color-text-secondary);
}
.jl-copie-zero {
  font-weight: 700;
  border-style: dashed;
}
.jl-run {
  color: var(--color-text-secondary);
  font-family: var(--font-mono);
  font-size: var(--t-small);
}

.jl-status {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: var(--t-small);
  text-transform: capitalize;
}

.jl-progress-pct.subtle {
  font-weight: 500;
  color: var(--color-text-secondary);
}

/* Fino a cinque etichette: vanno a capo, se no il menu della riga esce dallo schermo. */
.data-table td.jl-stato {
  white-space: normal;
  width: 34%;
  min-width: 260px;
}

.jl-progress-cell {
  min-width: 140px;
  max-width: 220px;
}
.jl-progress-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  margin-bottom: 4px;
}
.jl-progress-pct {
  font-family: var(--font-mono);
  font-size: var(--t-small);
  font-weight: 600;
  color: var(--color-text-primary);
}
.jl-progress-bar {
  height: 6px;
  background: var(--color-bg-element);
  border-radius: 999px;
  overflow: hidden;
}
.jl-progress-fill {
  height: 100%;
  background: linear-gradient(90deg, var(--color-warning-fg), var(--color-primary));
  border-radius: 999px;
  transition: width 0.4s ease;
}
.jl-progress-fill.indeterminate {
  width: 35% !important;
  animation: jl-indeterminate 1.2s ease-in-out infinite;
}
@keyframes jl-indeterminate {
  0% { transform: translateX(-100%); }
  100% { transform: translateX(300%); }
}

.jl-actions {
  display: flex;
  gap: 4px;
  justify-content: flex-end;
}
.jl-col-vm {
  width: 28%;
}
.jl-col-route {
  width: 26%;
}
.jl-col-actions {
  width: 130px;
  text-align: right;
}
</style>
