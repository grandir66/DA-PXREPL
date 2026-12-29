<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import NasSyncEndpointForm from '../components/nas-sync/NasSyncEndpointForm.vue'
import NasSyncJobModal from '../components/nas-sync/NasSyncJobModal.vue'
import CartelleDaControllare from '../components/nas-sync/CartelleDaControllare.vue'
import MappaOrigineModal from '../components/nas-sync/MappaOrigineModal.vue'
import NasSyncLogModal from '../components/nas-sync/NasSyncLogModal.vue'
import NasSyncRestoreModal from '../components/nas-sync/NasSyncRestoreModal.vue'
import FileReplJobModal from '../components/file-replication/FileReplJobModal.vue'
import FileReplLogModal from '../components/file-replication/FileReplLogModal.vue'
import FileReplPathMapping from '../components/file-replication/FileReplPathMapping.vue'
import Icon from '../components/ui/Icon.vue'
import PageHeader from '../components/ui/PageHeader.vue'
import SummaryStrip from '../components/ui/SummaryStrip.vue'
import RowMenu from '../components/ui/RowMenu.vue'
import StatusPill, { type StatusTone } from '../components/ui/StatusPill.vue'
import { fileEndpointsApi, type FileEndpoint } from '../services/fileEndpoints'
import { nasSyncApi, type NasSyncJob, type EndpointCapabilities } from '../services/nasSync'
import { fileReplicationApi, type FileReplicationJob } from '../services/fileReplication'
import { formatFileReplProgress, type FileReplProgress } from '../utils/fileReplProgress'
import { cronToHuman } from '../utils/cronHuman'
import { useI18n } from 'vue-i18n'
import { dataOra } from '../utils/formato'

const { t, te } = useI18n()

type TabId = 'all' | 'nas' | 'worm'

const activeTab = ref<TabId>('all')

// --- stato NAS→NAS (nas-sync) ---
const nasJobs = ref<NasSyncJob[]>([])
const nasStats = ref({ total: 0, active: 0, running: 0, failed: 0 })
const endpointCaps = ref<Record<number, EndpointCapabilities>>({})
const nasProgress = ref<Record<number, FileReplProgress>>({})

// --- stato QNAP WORM (file-replication) ---
const wormJobs = ref<FileReplicationJob[]>([])
const wormStats = ref({ total: 0, active: 0, running: 0, failed: 0 })
const wormProgress = ref<Record<number, FileReplProgress>>({})

// --- comune ---
const endpoints = ref<FileEndpoint[]>([])
const loading = ref(false)
const runError = ref('')
const listError = ref('')

// modali
const showNasJobModal = ref(false)
const editingNasJob = ref<NasSyncJob | null>(null)
const showWormJobModal = ref(false)
const editingWormJob = ref<FileReplicationJob | null>(null)
const showLogModal = ref(false)
const logType = ref<'nas' | 'worm'>('nas')
const logNasJob = ref<NasSyncJob | null>(null)
const logWormJob = ref<FileReplicationJob | null>(null)
const showEndpointForm = ref(false)
const editingEndpoint = ref<FileEndpoint | null>(null)
const endpointError = ref('')
const showNewMenu = ref(false)

let pollTimer: ReturnType<typeof setInterval> | null = null

// --- stat aggregate ---
const totalCount = computed(() => nasStats.value.total + wormStats.value.total)
const activeCount = computed(() => nasStats.value.active + wormStats.value.active)
const runningCount = computed(() => nasStats.value.running + wormStats.value.running)
const failedCount = computed(() => nasStats.value.failed + wormStats.value.failed)

const showNas = computed(() => activeTab.value === 'all' || activeTab.value === 'nas')
const showWorm = computed(() => activeTab.value === 'all' || activeTab.value === 'worm')
const isEmpty = computed(() => nasJobs.value.length === 0 && wormJobs.value.length === 0)

const tabs = computed<{ id: TabId; label: string; count: number }[]>(() => [
  { id: 'all', label: t('comune.tutto'), count: nasJobs.value.length + wormJobs.value.length },
  { id: 'nas', label: 'NAS→NAS', count: nasJobs.value.length },
  { id: 'worm', label: 'QNAP WORM', count: wormJobs.value.length },
])

// --- caricamento ---
async function loadCapabilities(force = false) {
  await Promise.all(
    endpoints.value.map(async (ep) => {
      if (!force && endpointCaps.value[ep.id]) return
      try {
        const { data } = await nasSyncApi.capabilities(ep.id)
        endpointCaps.value[ep.id] = data
      } catch { /* ignore */ }
    }),
  )
}

async function refresh(silent = false) {
  if (!silent) loading.value = true
  listError.value = ''
  const results = await Promise.allSettled([
    nasSyncApi.list(),
    nasSyncApi.stats(),
    fileReplicationApi.list(),
    fileReplicationApi.stats(),
    fileEndpointsApi.list(),
  ])
  const [nasL, nasS, wormL, wormS, eps] = results
  if (nasL.status === 'fulfilled') nasJobs.value = nasL.value.data
  if (nasS.status === 'fulfilled') nasStats.value = nasS.value.data
  if (wormL.status === 'fulfilled') wormJobs.value = wormL.value.data
  if (wormS.status === 'fulfilled') wormStats.value = wormS.value.data
  if (eps.status === 'fulfilled') endpoints.value = eps.value.data
  const failed = results.some((r) => r.status === 'rejected')
  if (failed) listError.value = t('fileDati.parziale')
  if (!silent) loading.value = false
  await loadCapabilities(!silent)
}

// --- NAS: stato/running (logica ricca del modulo nas-sync) ---
function nasIsRunning(job: NasSyncJob) {
  if (job.current_status === 'running') return true
  const prog = nasProgress.value[job.id]
  return prog?.status === 'running' || prog?.status === 'cancelling'
}
function nasIsCatalogRefreshing(job: NasSyncJob) {
  return nasProgress.value[job.id]?.status === 'catalog_refresh'
}
function nasIsBusy(job: NasSyncJob) {
  return nasIsRunning(job) || nasIsCatalogRefreshing(job)
}
function sourceHasSsh(job: NasSyncJob) {
  return Boolean(endpointCaps.value[job.source_endpoint_id]?.rsync_source)
}
function catalogFresherThanLastRun(job: NasSyncJob): boolean {
  if (!job.catalog_updated_at || !job.last_run_at) return Boolean(job.catalog_updated_at)
  return new Date(job.catalog_updated_at).getTime() >= new Date(job.last_run_at).getTime()
}
function nasDisplayStatus(job: NasSyncJob): string {
  if (nasIsCatalogRefreshing(job)) return 'catalogo'
  if (nasIsRunning(job)) return 'running'
  if (job.current_status === 'failed' && catalogFresherThanLastRun(job)) return 'idle'
  if (job.current_status && job.current_status !== 'idle') return job.current_status
  if (job.last_run_status === 'failed' && catalogFresherThanLastRun(job)) return 'idle'
  return job.current_status || job.last_run_status || 'idle'
}
function toneDa(cls: string): StatusTone {
  return cls === 'text-danger' ? 'danger' : cls === 'text-success' ? 'success' : cls === 'text-warning' ? 'warning' : 'neutral'
}
function etichettaStato(s: string): string {
  return te(`stato.${s}`) ? t(`stato.${s}`) : s
}
function nasStatusTone(job: NasSyncJob): string {
  const s = nasDisplayStatus(job)
  if (s === 'running' || s === 'catalogo' || s === 'cancelling') return 'text-warning'
  if (s === 'failed') return 'text-danger'
  if (s === 'waiting_s3' || s === 'warning') return 'text-warning'
  if (s === 'success') return 'text-success'
  return ''
}
/** S3 non raggiungibile: il job riprova da solo (backend nas_sync/attesa_s3.py). */
function nasStatusLabel(job: NasSyncJob): string {
  const s = nasDisplayStatus(job)
  if (s === 'waiting_s3') return t('fileDati.attesaS3')
  // «In attesa» da solo sembra un blocco: il job è fermo e riparte al suo orario.
  if (s === 'idle') return t(job.is_active && job.schedule ? 'fileDati.attesaOrario' : 'fileDati.fermo')
  return s
}
function nasStatusSummary(job: NasSyncJob): string {
  const p = nasProgress.value[job.id]
  if (nasIsCatalogRefreshing(job)) return p?.message || t('fileDati.catCorso')
  if (nasIsRunning(job) && p) {
    const parts: string[] = []
    if (p.current_folder_index && p.current_folder_total) parts.push(`${p.current_folder_index}/${p.current_folder_total}`)
    else if (p.folders_done != null && p.current_folder_total) parts.push(`${p.folders_done}/${p.current_folder_total}`)
    const folderRef = p.current_folder_path || p.current_folder_name
    if (folderRef) parts.push(folderRef.length > 40 ? `…${folderRef.slice(-39)}` : folderRef)
    const pct = p.progress_percent || p.percent
    if (pct && pct !== '-' && pct !== '-%') parts.push(String(pct))
    const eta = p.eta || p.eta_human
    if (eta && eta !== '-') parts.push(`ETA ${eta}`)
    if (!parts.length && p.phase_label) return p.phase_label
    if (!parts.length && p.message) return p.message
    return parts.join(' · ')
  }
  if (job.catalog_has_du && job.catalog_bytes_est) {
    return t('fileDati.catRiepilogo', { n: job.catalog_folder_count || '?', q: formatBytes(job.catalog_bytes_est) })
  }
  if (sourceHasSsh(job)) return t('fileDati.catAssente')
  return ''
}
function nasShowLastRunError(job: NasSyncJob): boolean {
  if (!job.last_run_error || nasIsBusy(job)) return false
  if (job.current_status === 'waiting_s3') return true
  if (catalogFresherThanLastRun(job)) return false
  return job.current_status === 'failed' || job.last_run_status === 'failed'
}

// --- WORM: stato/running ---
function wormIsRunning(job: FileReplicationJob) {
  return job.current_status === 'running'
}
function wormProgressLabel(jobId: number) {
  return formatFileReplProgress(wormProgress.value[jobId])
}

// --- polling unificato ---
async function refreshProgress() {
  const nasToPoll = nasJobs.value.filter(
    (j) => j.current_status === 'running' ||
      ['running', 'cancelling', 'catalog_refresh'].includes(nasProgress.value[j.id]?.status || ''),
  )
  const wormToPoll = wormJobs.value.filter((j) => wormIsRunning(j))
  await Promise.all([
    ...nasToPoll.map(async (j) => {
      try {
        const { data } = await nasSyncApi.progress(j.id)
        const status = data.status as string | undefined
        if (status === 'running' || status === 'cancelling' || status === 'catalog_refresh') {
          nasProgress.value[j.id] = data as FileReplProgress
        } else {
          if (nasProgress.value[j.id]?.status === 'catalog_refresh') await refresh(true)
          delete nasProgress.value[j.id]
        }
      } catch { /* ignore */ }
    }),
    ...wormToPoll.map(async (j) => {
      try {
        const { data } = await fileReplicationApi.progress(j.id)
        if (data.status === 'running') wormProgress.value[j.id] = data as FileReplProgress
        else delete wormProgress.value[j.id]
      } catch { /* ignore */ }
    }),
  ])
}

function anyRunning(): boolean {
  return (
    nasStats.value.running > 0 || wormStats.value.running > 0 ||
    nasJobs.value.some((j) => nasIsBusy(j)) ||
    wormJobs.value.some((j) => wormIsRunning(j)) ||
    Object.values(nasProgress.value).some((p) => ['running', 'cancelling', 'catalog_refresh'].includes(p?.status || '')) ||
    Object.values(wormProgress.value).some((p) => p?.status === 'running')
  )
}

function startLivePoll() {
  if (pollTimer) return
  pollTimer = setInterval(async () => {
    await refresh(true)
    await refreshProgress()
    if (!anyRunning()) stopLivePoll()
  }, 3000)
}
function stopLivePoll() {
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
}

function errMsg(e: unknown, fallback: string): string {
  if (typeof e === 'object' && e !== null && 'response' in e) {
    const d = (e as { response?: { data?: { detail?: string } } }).response?.data?.detail
    if (typeof d === 'string') return d
  }
  return e instanceof Error ? e.message : fallback
}

// --- azioni NAS ---
async function nasRun(job: NasSyncJob) {
  runError.value = ''
  try {
    await nasSyncApi.run(job.id)
    nasProgress.value[job.id] = { status: 'running', message: t('fileDati.avvio') }
    openNasLogs(job)
    await refresh()
    await refreshProgress()
    startLivePoll()
  } catch (e) { runError.value = errMsg(e, t('fileDati.erroreAvvio')) }
}
async function nasStop(job: NasSyncJob) {
  runError.value = ''
  if (!confirm(t('fileDati.confPausa', { nome: job.name }))) return
  try { await nasSyncApi.stop(job.id); await refresh(); await refreshProgress() }
  catch (e) { runError.value = errMsg(e, 'Stop job fallito') }
}
async function nasRefreshCatalog(job: NasSyncJob) {
  runError.value = ''
  if (!confirm(t('fileDati.confCatalogo', { nome: job.name }))) return
  try {
    await nasSyncApi.refreshCatalog(job.id)
    nasProgress.value[job.id] = { status: 'catalog_refresh', phase_label: t('fileDati.catOrigine'), message: t('fileDati.avvio') }
    startLivePoll()
  } catch (e) { runError.value = errMsg(e, t('fileDati.erroreCat')) }
}
async function nasToggle(id: number) { await nasSyncApi.toggle(id); await refresh() }
async function nasDelete(id: number) { if (!confirm(t('comune.elimJob'))) return; await nasSyncApi.delete(id); await refresh() }
const nasVersoS3 = ref(false)
const mappaEndpoint = ref<FileEndpoint | null>(null)
const nasIniziale = ref<{ endpointId: number; percorsi: string[] } | null>(null)
function creaDaMappa(percorsi: string[]) {
  const ep = mappaEndpoint.value
  if (!ep) return
  mappaEndpoint.value = null
  openNasNew()
  nasIniziale.value = { endpointId: ep.id, percorsi }
}
function openNasNew(versoS3 = false) { nasIniziale.value = null; nasVersoS3.value = versoS3; editingNasJob.value = null; showNasJobModal.value = true; showNewMenu.value = false }
function openNasEdit(job: NasSyncJob) { nasVersoS3.value = false; editingNasJob.value = job; showNasJobModal.value = true }
function closeNasJobModal() { showNasJobModal.value = false; editingNasJob.value = null }
function onNasSaved() { closeNasJobModal(); refresh() }
const restoreJob = ref<NasSyncJob | null>(null)

function openNasLogs(job: NasSyncJob) {
  logType.value = 'nas'; logNasJob.value = job; showLogModal.value = true
  if (nasIsBusy(job)) { void refreshProgress(); startLivePoll() }
}

// --- azioni WORM ---
async function wormRun(job: FileReplicationJob) {
  runError.value = ''
  try {
    await fileReplicationApi.run(job.id)
    openWormLogs(job)
    await refresh()
    startLivePoll()
  } catch (e) { runError.value = errMsg(e, t('fileDati.erroreAvvio')) }
}
async function wormToggle(id: number) { await fileReplicationApi.toggle(id); await refresh() }
async function wormDelete(id: number) { if (!confirm(t('comune.elimJob'))) return; await fileReplicationApi.delete(id); await refresh() }
function openWormNew() { editingWormJob.value = null; showWormJobModal.value = true; showNewMenu.value = false }
function openWormEdit(job: FileReplicationJob) { editingWormJob.value = job; showWormJobModal.value = true }
function closeWormJobModal() { showWormJobModal.value = false; editingWormJob.value = null }
function onWormSaved() { closeWormJobModal(); refresh() }
function openWormLogs(job: FileReplicationJob) {
  logType.value = 'worm'; logWormJob.value = job; showLogModal.value = true
  if (wormIsRunning(job)) { void refreshProgress(); startLivePoll() }
}

function closeLogModal() { showLogModal.value = false; logNasJob.value = null; logWormJob.value = null }

// --- endpoint (condivisi) ---
function openNewEndpoint() { editingEndpoint.value = null; showEndpointForm.value = true; endpointError.value = '' }
function openEditEndpoint(ep: FileEndpoint) { editingEndpoint.value = ep; showEndpointForm.value = true; endpointError.value = '' }
function closeEndpointForm() { showEndpointForm.value = false; editingEndpoint.value = null; endpointError.value = '' }
function onEndpointSaved() { closeEndpointForm(); refresh() }
async function testEndpoint(id: number) {
  endpointError.value = ''
  try { const { data } = await fileEndpointsApi.test(id); await refresh(); alert(data.success ? `OK: ${data.message}` : `${t('comune.fallito')}: ${data.message}`) }
  catch (e) { endpointError.value = errMsg(e, 'Test fallito') }
}
async function deleteEndpoint(ep: FileEndpoint) {
  if (!confirm(t('fileDati.confEliminaEndpoint', { nome: ep.name || ep.host }))) return
  endpointError.value = ''
  try {
    await fileEndpointsApi.delete(ep.id)
    if (editingEndpoint.value?.id === ep.id) closeEndpointForm()
    await refresh()
  } catch (e) { endpointError.value = errMsg(e, t('fileDati.erroreElimina')) }
}

function toLocalDate(v?: string | null): Date | null {
  if (!v) return null
  // Il backend invia timestamp naive in UTC (senza timezone). Trattali come UTC
  // così toLocaleString() li converte nell'ora locale corretta.
  const hasTz = /[zZ]|[+-]\d\d:?\d\d$/.test(v)
  const iso = hasTz ? v : v.replace(' ', 'T') + 'Z'
  const d = new Date(iso)
  return isNaN(d.getTime()) ? null : d
}
function formatDate(v?: string | null) { const d = toLocalDate(v); return d ? dataOra(d, { dateStyle: 'short', timeStyle: 'medium' }) : '—' }
function formatBytes(n?: number | null) {
  if (!n) return ''
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let v = n, i = 0
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++ }
  return `${v.toFixed(i === 0 ? 0 : 1)} ${units[i]}`
}

onMounted(async () => {
  await refresh()
  if (anyRunning()) { await refreshProgress(); startLivePoll() }
})
onUnmounted(stopLivePoll)

// Direttiva locale per chiudere il dropdown al click esterno (come Replication.vue)
const vClickOutside = {
  mounted(el: any, binding: any) {
    el.__co = (e: MouseEvent) => {
      if (!(el === e.target || el.contains(e.target))) binding.value?.()
    }
    document.addEventListener('mousedown', el.__co)
  },
  unmounted(el: any) {
    document.removeEventListener('mousedown', el.__co)
  },
}
</script>

<template>
  <div class="repl-view">
    <PageHeader :title="t('menu.replicheFileDati')" :subtitle="t('fileDati.sottotitolo')" icon="folder">
      <template #summary>
        <SummaryStrip :items="[
          { label: t('fileDati.totali'), value: totalCount },
          { label: t('comune.attivi'), value: activeCount },
          { label: t('fileDati.inCorso'), value: runningCount },
          { label: t('fileDati.falliti'), value: failedCount, tone: failedCount > 0 ? 'err' : '' },
        ]" />
      </template>
      <template #actions>
        <button class="btn btn-sm btn-icon" :disabled="loading" @click="refresh()" :title="t('comune.aggiorna')" :aria-label="t('comune.aggiorna')"><Icon name="refresh" :size="14" :class="{ spin: loading }" /></button>
        <button class="btn btn-sm" @click="openNewEndpoint">
          <Icon name="plus" :size="14" /> {{ t('fileDati.endpoint') }}
        </button>
        <div class="new-wrap" v-click-outside="() => (showNewMenu = false)">
          <button class="btn btn-primary btn-sm" @click="showNewMenu = !showNewMenu">
            <Icon name="plus" :size="14" /> {{ t('fileDati.nuovo') }} <Icon name="chevron-down" :size="14" />
          </button>
          <ul v-if="showNewMenu" class="new-menu">
            <li @click="openNasNew()">
              <strong>{{ t('fileDati.nasNas') }}</strong>
              <small>{{ t('fileDati.nasNasSotto') }}</small>
            </li>
            <li @click="openNasNew(true)">
              <strong>{{ t('fileDati.nasS3') }}</strong>
              <small>{{ t('fileDati.nasS3Sotto') }}</small>
            </li>
            <li @click="openWormNew()">
              <strong>{{ t('fileDati.worm') }}</strong>
              <small>{{ t('fileDati.wormSotto') }}</small>
            </li>
          </ul>
        </div>
      </template>
    </PageHeader>

    <NasSyncEndpointForm
      v-if="showEndpointForm"
      :endpoint="editingEndpoint"
      @saved="onEndpointSaved"
      @cancel="closeEndpointForm"
    />

    <details class="fold mb-3" :open="endpoints.length === 0 || !!endpointError">
      <summary>{{ t('fileDati.registrati', { n: endpoints.length }) }}</summary>
      <div>
        <p v-if="endpointError" class="p-3 text-danger">{{ endpointError }}</p>
        <table class="data-table" v-if="endpoints.length">
          <thead>
            <tr>
              <th>{{ t('comune.nome') }}</th><th>{{ t('comune.tipo') }}</th><th>{{ t('comune.ruolo') }}</th><th>{{ t('fileDati.capacita') }}</th><th>{{ t('comune.host') }}</th><th>{{ t('mappaNas.colUtente') }}</th><th>{{ t('fileDati.ultimaProva') }}</th><th>{{ t('comune.azioni') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="ep in endpoints" :key="ep.id">
              <td><strong>{{ ep.name || ep.host }}</strong></td>
              <td><span class="badge">{{ ep.endpoint_type }}</span></td>
              <td>{{ ep.role }}</td>
              <td class="caps-cell">
                <template v-if="endpointCaps[ep.id]">
                  <span class="badge" :class="endpointCaps[ep.id]?.rsync_source ? 'badge-ok' : 'badge-off'">SSH</span>
                  <span class="badge" :class="endpointCaps[ep.id]?.rsync_dest ? 'badge-ok' : 'badge-off'">rsync</span>
                  <span class="badge" :class="endpointCaps[ep.id]?.smb ? 'badge-ok' : 'badge-off'">SMB</span>
                  <span v-if="endpointCaps[ep.id]?.s3" class="badge badge-ok">S3</span>
                </template>
                <span v-else class="muted">—</span>
              </td>
              <td><code>{{ ep.host }}:{{ ep.port }}</code></td>
              <td>
                <template v-if="ep.username !== 'root'">{{ ep.endpoint_type === 's3' ? '—' : ep.username }}</template>
                <span v-else class="badge badge-root" :title="t('diritti.root', { host: ep.host })">root</span>
                <span v-if="ep.extra_config?.leggi_con_sudo && ep.username !== 'root'" class="badge badge-root" :title="t('nasEndpoint.sudoNota')">sudo</span>
              </td>
              <td>
                <StatusPill
                  v-if="ep.last_test_status"
                  :label="ep.last_test_status === 'success' ? t('comune.ok') : t('comune.fallito')"
                  :tone="ep.last_test_status === 'success' ? 'success' : 'danger'"
                />
                <span v-if="ep.last_test_message" class="cell-ellipsis muted ep-msg" :title="ep.last_test_message">{{ ep.last_test_message }}</span>
                <span v-else-if="!ep.last_test_status" class="muted">—</span>
              </td>
              <td class="actions">
                <div class="row-actions">
                  <button v-if="endpointCaps[ep.id]?.rsync_source || ep.extra_config?.senza_ssh" class="btn btn-sm" @click="mappaEndpoint = ep" :title="t('mappaNas.aiuto')"><Icon name="folder" :size="14" /> {{ t('mappaNas.apri') }}</button>
                  <button class="btn btn-sm btn-icon" @click="testEndpoint(ep.id)" :title="t('comune.prova')" :aria-label="t('comune.prova')"><Icon name="plug" :size="14" /></button>
                  <button class="btn btn-sm btn-icon" @click="openEditEndpoint(ep)" :title="t('comune.modifica')" :aria-label="t('comune.modifica')"><Icon name="pencil" :size="14" /></button>
                  <RowMenu :items="[{ label: t('comune.elimina'), icon: 'trash', danger: true, action: () => deleteEndpoint(ep) }]" />
                </div>
              </td>
            </tr>
          </tbody>
        </table>
        <p v-else class="p-4"><i18n-t keypath="fileDati.nessunEndpoint" tag="span"><template #bottone><strong>{{ t('fileDati.endpoint') }}</strong></template></i18n-t></p>
      </div>
    </details>

    <div class="card">
      <div class="card-header">
        <div class="tabs">
          <button
            v-for="tab in tabs"
            :key="tab.id"
            class="tab-btn"
            :class="{ active: activeTab === tab.id }"
            @click="activeTab = tab.id"
          >
            {{ tab.label }} <span class="tab-count">{{ tab.count }}</span>
          </button>
        </div>
      </div>
      <div class="card-body p-0">
        <p v-if="listError" class="p-3 text-warning">{{ listError }}</p>
        <p v-if="runError" class="p-3 text-danger">{{ runError }}</p>
        <table class="data-table" v-if="!isEmpty">
          <thead>
            <tr>
              <th>{{ t('comune.tipo') }}</th><th>{{ t('comune.nome') }}</th><th>{{ t('fileDati.replica') }}</th><th>{{ t('fileDati.pianificazione') }}</th><th>{{ t('fileDati.ultima') }}</th><th>{{ t('comune.stato') }}</th><th>{{ t('comune.azioni') }}</th>
            </tr>
          </thead>
          <tbody>
            <!-- Righe NAS→NAS -->
            <template v-if="showNas">
              <template v-for="job in nasJobs" :key="'nas-' + job.id">
              <tr>
                <td><span class="type-badge type-nas">{{ job.resolved_engine === 'rclone_s3' ? 'NAS→S3' : 'NAS→NAS' }}</span></td>
                <td>{{ job.name }}</td>
                <td class="fr-job-structure">
                  <span class="engine-chip" :class="job.resolved_engine === 'direct_rsync' ? 'engine-direct' : 'engine-rclone'">
                    {{ job.resolved_engine === 'direct_rsync' ? t('fileDati.rsync') : job.resolved_engine === 'rclone_s3' ? 'rclone S3' : 'rclone SMB' }}
                  </span>
                  <FileReplPathMapping
                    compact :max-rows="2"
                    :source-paths="job.source_paths || []"
                    :dest-share-path="job.dest_base_path"
                    :source-label="job.source_endpoint_name"
                    :dest-label="job.dest_endpoint_name"
                  />
                  <small v-if="job.source_username" class="muted d-block">
                    {{ t('mappaNas.legge_come', { utente: job.source_username, host: job.source_host }) }}
                    <span v-if="job.source_e_root" class="badge badge-root" :title="t('diritti.root', { host: job.source_host })">root</span>
                    <span v-if="job.source_con_sudo" class="badge badge-root" :title="t('nasEndpoint.sudoNota')">sudo</span>
                  </small>
                </td>
                <td class="sched-cell">
                  <div class="sched-human">{{ cronToHuman(job.schedule) }}</div>
                  <small v-if="!job.is_active" class="sched-off">{{ t('elencoJob.disattivato') }}</small>
                  <small v-else-if="job.next_run_at" class="muted d-block">{{ t('fileDati.prossima', { quando: formatDate(job.next_run_at) }) }}</small>
                </td>
                <td>
                  {{ formatDate(job.last_run_at) }}
                  <small v-if="job.last_run_duration_sec" class="muted d-block">
                    {{ job.last_run_duration_sec }}s
                    <span v-if="job.last_bytes_transferred"> · {{ formatBytes(job.last_bytes_transferred) }}</span>
                  </small>
                </td>
                <td class="fr-job-status">
                  <StatusPill :label="etichettaStato(nasStatusLabel(job))" :tone="toneDa(nasStatusTone(job))" />
                  <span
                    v-if="nasStatusSummary(job)" class="fr-status-line"
                    :class="{ 'text-warning': !nasIsBusy(job) && !job.catalog_has_du && sourceHasSsh(job) }"
                    :title="nasStatusSummary(job)"
                  >{{ nasStatusSummary(job) }}</span>
                  <span v-if="nasIsBusy(job)" class="fr-status-hint">{{ t('fileDati.dettLog') }}</span>
                  <span
                    v-if="nasShowLastRunError(job)" class="fr-status-err" :title="job.last_run_error || ''"
                  >{{ (job.last_run_error || '').length > 80 ? (job.last_run_error || '').slice(0, 80) + '…' : job.last_run_error }}</span>
                </td>
                <td class="actions">
                  <div class="row-actions">
                    <button v-if="nasIsRunning(job)" class="btn btn-sm btn-icon" @click="nasStop(job)" :title="t('fileDati.pausa')" :aria-label="t('fileDati.pausa')"><Icon name="pause" :size="14" /></button>
                    <button v-else class="btn btn-sm btn-icon" :disabled="nasIsBusy(job)" @click="nasRun(job)" :title="t('comune.esegui')" :aria-label="t('comune.esegui')"><Icon name="play" :size="14" /></button>
                    <button class="btn btn-sm btn-icon" @click="openNasLogs(job)" :title="t('comune.registro')" :aria-label="t('comune.registro')"><Icon name="scroll-text" :size="14" /></button>
                    <button class="btn btn-sm btn-icon" @click="openNasEdit(job)" :title="t('comune.modifica')" :aria-label="t('comune.modifica')"><Icon name="pencil" :size="14" /></button>
                    <RowMenu :items="[
                      { label: nasIsCatalogRefreshing(job) ? t('fileDati.catInCorso') : t('fileDati.catalogo'), icon: 'folder', title: t('fileDati.catAiuto'), disabled: nasIsBusy(job) || !sourceHasSsh(job), action: () => nasRefreshCatalog(job) },
                      { label: t('nasRipristino.avvia'), icon: 'rotate-ccw', hidden: job.resolved_engine !== 'rclone_s3', action: () => { restoreJob = job } },
                      { label: job.is_active ? t('comune.spegni') : t('comune.accendi'), icon: job.is_active ? 'pause' : 'power', action: () => nasToggle(job.id) },
                      { separator: true },
                      { label: t('comune.elimina'), icon: 'trash', danger: true, action: () => nasDelete(job.id) },
                    ]" />
                  </div>
                </td>
              </tr>
              <tr v-if="job.catalog_da_controllare?.length && !nasIsBusy(job)">
                <td colspan="7">
                  <CartelleDaControllare
                    :job="job" :prima-della-copia="catalogFresherThanLastRun(job)" :peso="formatBytes"
                    @ricontrolla="nasRefreshCatalog(job)" @apri="openNasEdit(job)"
                  />
                </td>
              </tr>
              </template>
            </template>
            <!-- Righe QNAP WORM -->
            <template v-if="showWorm">
              <tr v-for="job in wormJobs" :key="'worm-' + job.id">
                <td><span class="type-badge type-worm">QNAP WORM</span></td>
                <td>{{ job.name }}</td>
                <td class="fr-job-structure">
                  <FileReplPathMapping
                    compact :max-rows="2"
                    :source-paths="job.source_paths || []"
                    :dest-share-path="job.dest_staging_path"
                    :solo-nome="job.source_endpoint_type !== 'synology'"
                    :source-label="job.source_endpoint_name"
                    :dest-label="job.dest_endpoint_name"
                  />
                </td>
                <td class="sched-cell">
                  <div class="sched-human">{{ cronToHuman(job.schedule) }}</div>
                  <small v-if="!job.is_active" class="sched-off">{{ t('elencoJob.disattivato') }}</small>
                  <small v-else-if="job.next_run_at" class="muted d-block">{{ t('fileDati.prossima', { quando: formatDate(job.next_run_at) }) }}</small>
                </td>
                <td>
                  {{ formatDate(job.last_run_at) }}
                  <small v-if="job.last_run_duration_sec" class="muted d-block">
                    {{ job.last_run_duration_sec }}s
                    <span v-if="job.last_bytes_transferred"> · {{ formatBytes(job.last_bytes_transferred) }}</span>
                  </small>
                </td>
                <td>
                  <StatusPill
                    :label="etichettaStato(wormIsRunning(job) ? 'running' : job.current_status || job.last_run_status || 'idle')"
                    :tone="wormIsRunning(job) ? 'info' : (job.current_status === 'failed' || job.last_run_status === 'failed') ? 'danger' : job.last_run_status === 'success' ? 'success' : 'neutral'"
                  />
                  <small v-if="wormIsRunning(job) && wormProgressLabel(job.id)" class="muted d-block">{{ wormProgressLabel(job.id) }}</small>
                  <small v-if="job.last_run_error" class="muted d-block text-danger" :title="job.last_run_error">
                    {{ job.last_run_error.length > 120 ? job.last_run_error.slice(0, 120) + '…' : job.last_run_error }}
                  </small>
                </td>
                <td class="actions">
                  <div class="row-actions">
                    <button class="btn btn-sm btn-icon" @click="wormRun(job)" :title="t('comune.esegui')" :aria-label="t('comune.esegui')"><Icon name="play" :size="14" /></button>
                    <button class="btn btn-sm btn-icon" @click="openWormLogs(job)" :title="t('comune.registro')" :aria-label="t('comune.registro')"><Icon name="scroll-text" :size="14" /></button>
                    <button class="btn btn-sm btn-icon" @click="openWormEdit(job)" :title="t('comune.modifica')" :aria-label="t('comune.modifica')"><Icon name="pencil" :size="14" /></button>
                    <RowMenu :items="[
                      { label: job.is_active ? t('comune.spegni') : t('comune.accendi'), icon: job.is_active ? 'pause' : 'power', action: () => wormToggle(job.id) },
                      { separator: true },
                      { label: t('comune.elimina'), icon: 'trash', danger: true, action: () => wormDelete(job.id) },
                    ]" />
                  </div>
                </td>
              </tr>
            </template>
          </tbody>
        </table>
        <p v-else class="p-4">{{ t('fileDati.nessuno') }}</p>
      </div>
    </div>

    <!-- Log modali (per tipo) -->
    <NasSyncRestoreModal v-if="restoreJob" :job="restoreJob" @close="restoreJob = null" />
    <NasSyncLogModal
      v-if="showLogModal && logType === 'nas' && logNasJob"
      :job-id="logNasJob.id" :job-name="logNasJob.name" :job="logNasJob" @close="closeLogModal"
    />
    <FileReplLogModal
      v-if="showLogModal && logType === 'worm' && logWormJob"
      :job-id="logWormJob.id" :job-name="logWormJob.name" :job="logWormJob" @close="closeLogModal"
    />

    <MappaOrigineModal v-if="mappaEndpoint" :endpoint="mappaEndpoint" @close="mappaEndpoint = null" @crea="creaDaMappa" />

    <!-- Job modali (per tipo) -->
    <NasSyncJobModal v-if="showNasJobModal" :job="editingNasJob" :solo-s3="nasVersoS3" :iniziale="nasIniziale" @close="closeNasJobModal" @saved="onNasSaved" />
    <FileReplJobModal v-if="showWormJobModal" :job="editingWormJob" @close="closeWormJobModal" @saved="onWormSaved" />
  </div>
</template>

<style scoped>
.repl-view { padding: 0; }
.badge-root { color: var(--color-warning-fg); border: 1px solid currentColor; }
.ep-msg { max-width: 360px; margin-left: 6px; }
.repl-sub { opacity: 0.75; margin-top: 4px; max-width: 680px; }
.repl-head-actions { display: flex; align-items: flex-start; }
.new-wrap { position: relative; }
.new-menu {
  position: absolute; right: 0; top: calc(100% + 4px); z-index: 20; list-style: none; margin: 0; padding: 4px;
  min-width: 280px; background: var(--color-bg-surface); border: 1px solid var(--color-border);
  border-radius: var(--radius-md); box-shadow: var(--shadow-lg);
}
.new-menu li { padding: 8px 10px; border-radius: var(--radius-sm); cursor: pointer; }
.new-menu li:hover { background: var(--color-bg-hover); }
.new-menu li strong { display: block; font-size: 0.85rem; }
.new-menu li small { opacity: 0.7; font-size: var(--t-small); }
.repl-stats { display: flex; gap: 16px; margin-bottom: 16px; flex-wrap: wrap; }
.repl-stat { background: var(--bg-secondary, #1a1a2e); padding: 12px 14px; border-radius: 8px; min-width: 120px; }
.repl-stat-label { display: block; font-size: var(--t-small); opacity: 0.7; }
.repl-stat-val { font-size: 1.5rem; font-weight: 700; }
.type-badge { font-size: var(--t-small); padding: 2px 8px; border-radius: var(--radius-sm); white-space: nowrap; }
.type-nas { background: var(--color-success-dim); color: var(--color-success-fg); }
.type-worm { background: var(--color-info-dim); color: var(--color-info-fg); }
.sched-cell { min-width: 180px; }
.sched-human { font-size: 0.85rem; }
.sched-off { display: block; margin-top: 2px; font-size: var(--t-small); color: var(--color-warning-fg, #d29922); }
.fr-job-structure { min-width: 240px; max-width: 380px; vertical-align: top; }
.fr-job-status { min-width: 160px; max-width: 240px; vertical-align: top; font-size: var(--t-small); line-height: 1.35; }
.fr-status-badge { display: inline-block; font-weight: 600; font-size: var(--t-small); }
.fr-status-line { display: block; margin-top: 2px; opacity: 0.72; font-size: var(--t-small); max-width: 230px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.fr-status-hint { display: block; margin-top: 1px; font-size: var(--t-small); opacity: 0.45; }
.fr-status-err { display: block; margin-top: 2px; font-size: var(--t-small); color: var(--color-danger-fg); max-width: 230px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.badge { font-size: var(--t-small); background: var(--color-bg-element); padding: 2px 8px; border-radius: 4px; }
.muted { opacity: 0.65; font-size: 0.85rem; }
.d-block { display: block; margin-top: 2px; max-width: 320px; }
.mr-2 { margin-right: 8px; }
.p-4 { padding: 16px; }
.engine-chip { display: inline-block; font-size: var(--t-small); padding: 1px 8px; border-radius: 10px; margin-bottom: 4px; }
.engine-direct { background: var(--color-success-dim); color: var(--color-success-fg); }
.engine-rclone { background: var(--color-warning-dim); color: var(--color-warning-fg); }
.caps-cell .badge { margin-right: 4px; font-size: var(--t-small); }
.badge-ok { background: var(--color-success-dim); color: var(--color-success-fg); }
.badge-off { background: var(--color-bg-element); opacity: .55; }
</style>
