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
      <button class="btn btn-secondary btn-sm" @click="$emit('refresh')" :disabled="loading">
        <span v-if="loading">{{ t('comune.aggiornoInCorso') }}</span>
        <span v-else>{{ t('elencoJob.aggiorna') }}</span>
      </button>
    </div>

    <div v-if="loading && groups.length === 0" class="jl-empty">{{ t('comune.caricamento') }}</div>
    <div v-else-if="groups.length === 0" class="jl-empty">
      {{ t('elencoJob.nessuno') }}
    </div>

    <table v-else class="jl-table">
      <thead>
        <tr>
          <th class="jl-col-vm">{{ t('elencoJob.vmJob') }}</th>
          <th class="jl-col-route">{{ t('elencoJob.percorso') }}</th>
          <th>{{ t('elencoJob.pianificazione') }}</th>
          <th>{{ t('elencoJob.ultima') }}</th>
          <th>{{ t('elencoJob.copie') }}</th>
          <th>{{ t('comune.stato') }}</th>
          <th class="jl-col-actions">{{ t('comune.azioni') }}</th>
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
                {{ expanded.has(g.key) ? '▾' : '▸' }}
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
                :title="t('elencoJob.copieApri')"
                @click="$emit('show-copie', g.primary)"
              >
                <template v-if="copieDi(g)!.copie === null">? {{ t('elencoJob.copieNonSo') }}</template>
                <template v-else-if="copieDi(g)!.copie === 0">▲ {{ t('elencoJob.copieZero') }}</template>
                <template v-else>
                  {{ t('elencoJob.copieDi', { n: copieDi(g)!.copie, tot: copieDi(g)!.da_tenere }) }}
                  <span class="jl-copie-data">{{ t('elencoJob.copieDal', { data: dataBreve(copieDi(g)!.piu_vecchia) }) }}</span>
                </template>
              </button>
              <span v-else class="jl-run subtle">—</span>
            </td>
            <td>
              <div v-if="groupIsLive(g)" class="jl-progress-cell">
                <div class="jl-progress-row">
                  <span class="jl-status s-running">
                    <span class="status-dot" /> {{ t('elencoJob.stato.running') }}
                  </span>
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
                <span class="jl-status" :class="`s-${groupStatus(g)}`">
                  <span class="status-dot" /> {{ statusLabel(groupStatus(g)) }}
                </span>
                <span v-if="g.jobs.some(j => !j.is_active)" class="badge badge-outline">{{ t('elencoJob.disattivato') }}</span>
                <span v-if="g.jobs.some(j => j.raw?.richiede_replica_completa && j.raw?.da_riallineare)" class="badge badge-warning" :title="t('elencoJob.completaInCodaAiuto')">{{ t('elencoJob.completaInCoda') }}</span>
                <span v-else-if="g.jobs.some(j => j.raw?.richiede_replica_completa)" class="badge badge-warning" :title="t('elencoJob.completaRichiestaAiuto')">{{ t('elencoJob.completaRichiesta') }}</span>
              </template>
            </td>
            <td class="jl-actions" @click.stop>
              <button
                class="btn btn-secondary btn-sm"
                :title="g.primary.is_active ? t('elencoJob.disattivaJob') : t('elencoJob.attivaJob')"
                @click="$emit('toggle-active', g.primary)"
              >{{ g.primary.is_active !== false ? '⏸' : '▶' }}</button>
              <button
                class="btn btn-secondary btn-sm"
                @click="$emit('run', g.primary, g)"
                :title="g.jobs.length > 1 ? t('elencoJob.eseguiTutti', { n: g.jobs.length }) : t('elencoJob.eseguiOra')"
              >▶</button>
              <button
                v-if="g.primary.kind === 'syncoid' || g.primary.kind === 'pve_native'"
                class="btn btn-secondary btn-sm"
                @click="$emit('show-log', g.primary)"
                :title="t('elencoJob.logDalVivo')"
              >…</button>
              <button
                class="btn btn-secondary btn-sm"
                @click="$emit('edit', g.primary)"
                :title="t('comune.modifica')"
              >✎</button>
              <button
                class="btn btn-danger btn-sm"
                @click="$emit('delete', g.primary)"
                :title="t('comune.elimina')"
              >×</button>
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
                    <span class="jl-status s-running">
                      <span class="status-dot" /> {{ t('elencoJob.stato.running') }}
                    </span>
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
                <span v-else class="jl-status" :class="`s-${jobStatus(j)}`">
                  <span class="status-dot" /> {{ statusLabel(jobStatus(j)) }}
                </span>
              </td>
              <td class="jl-actions">
                <button
                  class="btn btn-secondary btn-sm"
                  :title="j.is_active ? t('elencoJob.disattivaJob') : t('elencoJob.attivaJob')"
                  @click="$emit('toggle-active', j)"
                >{{ j.is_active !== false ? '⏸' : '▶' }}</button>
                <button class="btn btn-secondary btn-sm" @click="$emit('run', j, g)" :title="t('elencoJob.esegui')">▶</button>
                <button v-if="j.kind === 'syncoid' || j.kind === 'pve_native'" class="btn btn-secondary btn-sm" @click="$emit('show-log', j)" :title="t('elencoJob.logDalVivo')">…</button>
                <button class="btn btn-secondary btn-sm" @click="$emit('edit', j)" :title="t('comune.modifica')">✎</button>
                <button class="btn btn-danger btn-sm" @click="$emit('delete', j)" :title="t('comune.elimina')">×</button>
              </td>
            </tr>
          </template>
        </template>
      </tbody>
    </table>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import type { UnifiedJob, JobKind } from '../../stores/replication'
import { useI18n } from 'vue-i18n'
import { dataOra, data as soloData } from '../../utils/formato'
import type { PosizioneVm, RiepilogoCopie } from '../../services/syncJobs'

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
    /** nome del lotto, per id del lotto */
    nomiLotto?: Record<number, string>
  }>(),
  {
    loading: false,
    copie: () => ({}),
    posizioni: () => ({}),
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

defineEmits<{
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
  if (j.schedule) return j.schedule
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

.jl-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.86rem;
  background: var(--color-bg-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
  overflow: hidden;
}
.jl-table thead th {
  text-align: left;
  background: var(--color-bg-body);
  color: var(--color-text-secondary);
  font-weight: 600;
  font-size: 0.72rem;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  padding: 10px 12px;
  border-bottom: 1px solid var(--color-border);
  position: sticky;
  top: 0;
  z-index: 1;
}
.jl-row td {
  padding: 10px 12px;
  border-bottom: 1px solid var(--color-border);
  vertical-align: middle;
}
.jl-row:last-child td {
  border-bottom: 0;
}
.jl-vm-row {
  cursor: pointer;
  transition: background 0.12s;
}
.jl-vm-row:hover {
  background: var(--color-bg-hover);
}
.jl-vm-row.expanded {
  background: var(--color-primary-dim);
}
.jl-job-row td {
  background: var(--color-bg-body);
  font-size: 0.8rem;
  color: var(--color-text-secondary);
}
.jl-job-row td:first-child {
  padding-left: 40px;
}

.jl-toggle {
  background: none;
  border: 0;
  color: var(--color-text-secondary);
  font-size: 0.9rem;
  cursor: pointer;
  margin-right: 6px;
  width: 18px;
  display: inline-block;
}
.jl-toggle-spacer {
  display: inline-block;
  width: 24px;
}
.jl-vm-block {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
}
.jl-vm-id {
  font-family: var(--font-mono);
  color: var(--color-text-secondary);
  font-size: 0.8rem;
}
.jl-vm-name {
  font-weight: 600;
  color: var(--color-text-primary);
}
.jl-vm-type {
  font-size: 0.65rem;
  text-transform: uppercase;
  padding: 1px 6px;
  border: 1px solid var(--color-border);
  border-radius: 999px;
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
  font-size: 0.7rem;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--color-bg-element);
  color: var(--color-text-secondary);
}

.jl-job-kind {
  font-family: var(--font-mono);
  font-size: 0.7rem;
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
  font-size: 0.85rem;
}
.jl-route.subtle {
  font-family: var(--font-mono);
  font-size: 0.75rem;
}
.jl-arrow {
  color: var(--color-text-tertiary);
}
.jl-node {
  color: var(--color-text-primary);
}

.jl-schedule {
  font-size: 0.82rem;
}
.jl-schedule.subtle {
  color: var(--color-text-secondary);
}
.jl-posizione {
  font-size: 0.72rem;
  color: var(--color-text-secondary);
  margin-top: 0.15rem;
}
.jl-posizione-guasta {
  font-weight: 700;
  color: inherit;
}
.jl-copie {
  background: none;
  border: 1px solid var(--border-color);
  border-radius: 4px;
  padding: 0.15rem 0.45rem;
  color: inherit;
  font-size: 0.78rem;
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
.jl-copie-data {
  display: block;
  color: var(--color-text-secondary);
  font-size: 0.72rem;
}
.jl-run {
  color: var(--color-text-secondary);
  font-family: var(--font-mono);
  font-size: 0.78rem;
}

.jl-status {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 0.78rem;
  text-transform: capitalize;
}
.jl-status .status-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: currentColor;
  display: inline-block;
}
.jl-status.s-success {
  color: var(--color-success-fg);
}
.jl-status.s-failed {
  color: var(--color-danger-fg);
}
.jl-status.s-running {
  color: var(--color-warning-fg);
  animation: pulse 1.4s ease-in-out infinite;
}
.jl-status.s-idle {
  color: var(--color-text-secondary);
}

@keyframes pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.55; }
}

.jl-progress-pct.subtle {
  font-weight: 500;
  color: var(--color-text-secondary);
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
  font-size: 0.75rem;
  font-weight: 600;
  color: var(--color-text-primary);
}
.jl-progress-bar {
  height: 6px;
  background: rgba(255, 255, 255, 0.08);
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
