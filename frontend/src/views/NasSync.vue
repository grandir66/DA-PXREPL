<script setup lang="ts">
import { dataOra } from '../utils/formato'
import { computed, onMounted, onUnmounted, ref } from 'vue'
import NasSyncEndpointForm from '../components/nas-sync/NasSyncEndpointForm.vue'
import NasSyncJobModal from '../components/nas-sync/NasSyncJobModal.vue'
import NasSyncLogModal from '../components/nas-sync/NasSyncLogModal.vue'
import FileReplPathMapping from '../components/file-replication/FileReplPathMapping.vue'
import { fileEndpointsApi, type FileEndpoint } from '../services/fileEndpoints'
import { nasSyncApi, type NasSyncJob } from '../services/nasSync'
import type { EndpointCapabilities } from '../services/nasSync'
import type { FileReplProgress } from '../utils/fileReplProgress'

const jobs = ref<NasSyncJob[]>([])
const endpoints = ref<FileEndpoint[]>([])
const endpointCaps = ref<Record<number, EndpointCapabilities>>({})
const stats = ref({ total: 0, active: 0, running: 0, failed: 0 })
const showJobModal = ref(false)
const editingJob = ref<NasSyncJob | null>(null)
const showLogModal = ref(false)
const logJob = ref<NasSyncJob | null>(null)
const runError = ref('')
const showEndpointForm = ref(false)
const editingEndpoint = ref<FileEndpoint | null>(null)
const endpointError = ref('')
const loading = ref(false)
const progressByJob = ref<Record<number, FileReplProgress>>({})
let pollTimer: ReturnType<typeof setInterval> | null = null

const activeCount = computed(() => stats.value.active)
const runningCount = computed(() => stats.value.running)
const failedCount = computed(() => stats.value.failed)

async function loadCapabilities(force = false) {
  // P-17: durante il poll live (force=false) non ricalcolare le capacità di ogni
  // endpoint a ogni ciclo — solo quelle non ancora in cache. Sul refresh manuale
  // (force=true) o per un endpoint nuovo si rifà.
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
  try {
    const [j, e, s] = await Promise.all([
      nasSyncApi.list(),
      fileEndpointsApi.list(),
      nasSyncApi.stats(),
    ])
    jobs.value = j.data
    endpoints.value = e.data
    stats.value = s.data
  } finally {
    if (!silent) loading.value = false
  }
  await loadCapabilities(!silent)
}

function jobIsRunning(job: NasSyncJob) {
  if (job.current_status === 'running') return true
  const prog = progressByJob.value[job.id]
  return prog?.status === 'running' || prog?.status === 'cancelling'
}

function jobIsCatalogRefreshing(job: NasSyncJob) {
  return progressByJob.value[job.id]?.status === 'catalog_refresh'
}

function jobIsBusy(job: NasSyncJob) {
  return jobIsRunning(job) || jobIsCatalogRefreshing(job)
}

function sourceHasSsh(job: NasSyncJob) {
  const caps = endpointCaps.value[job.source_endpoint_id]
  return Boolean(caps?.rsync_source)
}

async function refreshProgressForRunning() {
  const toPoll = jobs.value.filter(
    (j) =>
      j.current_status === 'running' ||
      progressByJob.value[j.id]?.status === 'running' ||
      progressByJob.value[j.id]?.status === 'cancelling' ||
      progressByJob.value[j.id]?.status === 'catalog_refresh',
  )
  await Promise.all(
    toPoll.map(async (j) => {
      try {
        const { data } = await nasSyncApi.progress(j.id)
        const status = data.status as string | undefined
        if (status === 'running' || status === 'cancelling' || status === 'catalog_refresh') {
          progressByJob.value[j.id] = data as FileReplProgress
        } else if (status === 'success' || status === 'failed' || status === 'cancelled') {
          if (progressByJob.value[j.id]?.status === 'catalog_refresh') {
            await refresh(true)
          }
          delete progressByJob.value[j.id]
        } else {
          delete progressByJob.value[j.id]
        }
      } catch {
        /* ignore transient progress errors */
      }
    }),
  )
}

/** Una riga sintetica per la tabella; il dettaglio cartelle è nel modale Log. */
function statusSummary(job: NasSyncJob): string {
  const p = progressByJob.value[job.id]
  if (jobIsCatalogRefreshing(job)) {
    return p?.message || 'Catalogo du in corso…'
  }
    if (jobIsRunning(job) && p) {
    const parts: string[] = []
    if (p.current_folder_index && p.current_folder_total) {
      parts.push(`${p.current_folder_index}/${p.current_folder_total}`)
    } else if (p.folders_done != null && p.current_folder_total) {
      parts.push(`${p.folders_done}/${p.current_folder_total}`)
    }
    // Path completo (es. /FTP_BACKUP/DITTE), non solo il leaf
    const folderRef = p.current_folder_path || p.current_folder_name
    if (folderRef) {
      const shown =
        folderRef.length > 40 ? `…${folderRef.slice(-39)}` : folderRef
      parts.push(shown)
    }
    const pct = p.progress_percent || p.percent
    if (pct && pct !== '-' && pct !== '-%') parts.push(String(pct))
    const eta = p.eta || p.eta_human
    if (eta && eta !== '-') parts.push(`ETA ${eta}`)
    if (!parts.length && p.phase_label) return p.phase_label
    if (!parts.length && p.message) return p.message
    return parts.join(' · ')
  }
  if (job.catalog_has_du && job.catalog_bytes_est) {
    return `du ${job.catalog_folder_count || '?'} cart. · ${formatBytes(job.catalog_bytes_est)}`
  }
  if (sourceHasSsh(job)) return 'Catalogo du assente'
  return ''
}

/** Catalogo du più recente dell'ultimo sync → non mostrare failed/errore obsoleti. */
function catalogFresherThanLastRun(job: NasSyncJob): boolean {
  if (!job.catalog_updated_at || !job.last_run_at) return Boolean(job.catalog_updated_at)
  return new Date(job.catalog_updated_at).getTime() >= new Date(job.last_run_at).getTime()
}

function displayStatus(job: NasSyncJob): string {
  if (jobIsCatalogRefreshing(job)) return 'catalogo'
  if (jobIsRunning(job)) return 'running'
  if (job.current_status === 'failed' && catalogFresherThanLastRun(job)) return 'idle'
  if (job.current_status && job.current_status !== 'idle') return job.current_status
  if (job.last_run_status === 'failed' && catalogFresherThanLastRun(job)) return 'idle'
  return job.current_status || job.last_run_status || 'idle'
}

/** S3 non raggiungibile: il job riprova da solo (backend nas_sync/attesa_s3.py). */
function statusLabel(job: NasSyncJob): string {
  const s = displayStatus(job)
  return s === 'waiting_s3' ? 'in attesa di S3' : s
}

function statusToneClass(job: NasSyncJob): string {
  const s = displayStatus(job)
  if (s === 'running' || s === 'catalogo' || s === 'cancelling') return 'text-warning'
  if (s === 'failed') return 'text-danger'
  if (s === 'waiting_s3') return 'text-warning'
  if (s === 'success') return 'text-success'
  return ''
}

function showLastRunError(job: NasSyncJob): boolean {
  if (!job.last_run_error || jobIsBusy(job)) return false
  if (catalogFresherThanLastRun(job)) return false
  return (
    job.current_status === 'failed' ||
    job.last_run_status === 'failed' ||
    job.current_status === 'waiting_s3'
  )
}

function startLivePoll() {
  if (pollTimer) return
  pollTimer = setInterval(async () => {
    await refresh(true)
    await refreshProgressForRunning()
    const anyRunning =
      stats.value.running > 0 ||
      jobs.value.some((j) => jobIsRunning(j) || jobIsCatalogRefreshing(j)) ||
      Object.values(progressByJob.value).some(
        (p) =>
          p?.status === 'running' ||
          p?.status === 'cancelling' ||
          p?.status === 'catalog_refresh',
      )
    if (!anyRunning) stopLivePoll()
  }, 3000)
}

function stopLivePoll() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

async function refreshCatalogJob(job: NasSyncJob) {
  runError.value = ''
  if (
    !confirm(
      `Aggiornare catalogo du per "${job.name}"?\n\nScansione SSH sulla sorgente (1° livello) per dimensioni cartelle e stima tempi. Non avvia la copia.`,
    )
  ) {
    return
  }
  try {
    await nasSyncApi.refreshCatalog(job.id)
    progressByJob.value[job.id] = {
      status: 'catalog_refresh',
      phase_label: 'Catalogo du sorgente',
      message: 'Avvio…',
    }
    startLivePoll()
  } catch (e: unknown) {
    const msg =
      typeof e === 'object' &&
      e !== null &&
      'response' in e &&
      typeof (e as { response?: { data?: { detail?: string } } }).response?.data?.detail === 'string'
        ? (e as { response: { data: { detail: string } } }).response.data.detail
        : e instanceof Error
          ? e.message
          : 'Aggiornamento catalogo fallito'
    runError.value = msg
  }
}

async function runJob(job: NasSyncJob) {
  runError.value = ''
  try {
    await nasSyncApi.run(job.id)
    progressByJob.value[job.id] = { status: 'running', message: 'Avvio…' }
    logJob.value = job
    showLogModal.value = true
    await refresh()
    await refreshProgressForRunning()
    startLivePoll()
  } catch (e: unknown) {
    const msg =
      typeof e === 'object' &&
      e !== null &&
      'response' in e &&
      typeof (e as { response?: { data?: { detail?: string } } }).response?.data?.detail === 'string'
        ? (e as { response: { data: { detail: string } } }).response.data.detail
        : e instanceof Error
          ? e.message
          : 'Avvio job fallito'
    runError.value = msg
  }
}

async function stopJob(job: NasSyncJob) {
  runError.value = ''
  if (!confirm(`Mettere in pausa il job "${job.name}"?`)) return
  try {
    await nasSyncApi.stop(job.id)
    await refresh()
    await refreshProgressForRunning()
  } catch (e: unknown) {
    const msg =
      typeof e === 'object' &&
      e !== null &&
      'response' in e &&
      typeof (e as { response?: { data?: { detail?: string } } }).response?.data?.detail === 'string'
        ? (e as { response: { data: { detail: string } } }).response.data.detail
        : e instanceof Error
          ? e.message
          : 'Stop job fallito'
    runError.value = msg
  }
}

function openJobLogs(job: NasSyncJob) {
  logJob.value = job
  showLogModal.value = true
  if (jobIsRunning(job) || jobIsCatalogRefreshing(job)) {
    void refreshProgressForRunning()
    startLivePoll()
  }
}

function closeLogModal() {
  showLogModal.value = false
  logJob.value = null
}

async function toggleJob(id: number) {
  await nasSyncApi.toggle(id)
  await refresh()
}

async function deleteJob(id: number) {
  if (!confirm('Eliminare il job?')) return
  await nasSyncApi.delete(id)
  await refresh()
}

function onJobSaved() {
  showJobModal.value = false
  editingJob.value = null
  refresh()
}

function openNewJob() {
  editingJob.value = null
  showJobModal.value = true
}

function openEditJob(job: NasSyncJob) {
  editingJob.value = job
  showJobModal.value = true
}

function closeJobModal() {
  showJobModal.value = false
  editingJob.value = null
}

function openNewEndpoint() {
  editingEndpoint.value = null
  showEndpointForm.value = true
  endpointError.value = ''
}

function openEditEndpoint(ep: FileEndpoint) {
  editingEndpoint.value = ep
  showEndpointForm.value = true
  endpointError.value = ''
}

function closeEndpointForm() {
  showEndpointForm.value = false
  editingEndpoint.value = null
  endpointError.value = ''
}

async function testEndpoint(id: number) {
  endpointError.value = ''
  try {
    const { data } = await fileEndpointsApi.test(id)
    await refresh()
    alert(data.success ? `OK: ${data.message}` : `Fallito: ${data.message}`)
  } catch (e: unknown) {
    endpointError.value = e instanceof Error ? e.message : 'Test fallito'
  }
}

async function deleteEndpoint(ep: FileEndpoint) {
  if (!confirm(`Eliminare l'endpoint "${ep.name || ep.host}"?`)) return
  endpointError.value = ''
  try {
    await fileEndpointsApi.delete(ep.id)
    if (editingEndpoint.value?.id === ep.id) closeEndpointForm()
    await refresh()
  } catch (e: unknown) {
    const msg =
      typeof e === 'object' &&
      e !== null &&
      'response' in e &&
      typeof (e as { response?: { data?: { detail?: string } } }).response?.data?.detail === 'string'
        ? (e as { response: { data: { detail: string } } }).response.data.detail
        : e instanceof Error
          ? e.message
          : 'Eliminazione fallita'
    endpointError.value = msg
  }
}

function onEndpointSaved() {
  closeEndpointForm()
  refresh()
}

function formatDate(v?: string | null) {
  if (!v) return '—'
  return dataOra(v, { dateStyle: 'short', timeStyle: 'medium' })
}

function formatBytes(n?: number | null) {
  if (!n) return ''
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let v = n
  let i = 0
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024
    i++
  }
  return `${v.toFixed(i === 0 ? 0 : 1)} ${units[i]}`
}

onMounted(async () => {
  await refresh()
  if (
    stats.value.running > 0 ||
    jobs.value.some((j) => jobIsRunning(j) || jobIsCatalogRefreshing(j))
  ) {
    await refreshProgressForRunning()
    startLivePoll()
  }
})

onUnmounted(stopLivePoll)
</script>

<template>
  <div class="repl-view">
    <header class="repl-head">
      <div class="repl-head-left">
        <h1>Repliche dati</h1>
        <p class="repl-sub">
          Replica cartelle NAS→NAS: motore diretto rsync (i dati non passano dal server dapx)
          o rclone SMB come fallback. Sorgenti Synology, QNAP, Linux, Windows; destinazioni QNAP e Synology.
          Usa «Catalogo du» per dimensioni e stima tempi più affidabile.
        </p>
      </div>
      <div class="repl-head-actions">
        <button class="btn btn-secondary mr-2" @click="openNewEndpoint">
          + Endpoint
        </button>
        <button class="btn btn-primary" @click="openNewJob">+ Nuovo job</button>
      </div>
    </header>

    <section class="repl-stats">
      <div class="repl-stat">
        <span class="repl-stat-label">Job totali</span>
        <span class="repl-stat-val">{{ stats.total }}</span>
      </div>
      <div class="repl-stat">
        <span class="repl-stat-label">Attivi</span>
        <span class="repl-stat-val text-success">{{ activeCount }}</span>
      </div>
      <div class="repl-stat">
        <span class="repl-stat-label">In esecuzione</span>
        <span class="repl-stat-val text-warning">{{ runningCount }}</span>
      </div>
      <div class="repl-stat">
        <span class="repl-stat-label">Falliti</span>
        <span class="repl-stat-val text-danger">{{ failedCount }}</span>
      </div>
    </section>

    <NasSyncEndpointForm
      v-if="showEndpointForm"
      :endpoint="editingEndpoint"
      @saved="onEndpointSaved"
      @cancel="closeEndpointForm"
    />

    <div class="card mb-4">
      <div class="card-header">
        <h3>Endpoint registrati ({{ endpoints.length }})</h3>
        <button class="btn btn-sm btn-secondary" :disabled="loading" @click="refresh()">Aggiorna</button>
      </div>
      <div class="card-body p-0">
        <p v-if="endpointError" class="p-3 text-danger">{{ endpointError }}</p>
        <table class="data-table" v-if="endpoints.length">
          <thead>
            <tr>
              <th>Nome</th>
              <th>Tipo</th>
              <th>Ruolo</th>
              <th>Capacità</th>
              <th>Host</th>
              <th>Ultimo test</th>
              <th>Azioni</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="ep in endpoints" :key="ep.id">
              <td><strong>{{ ep.name || '—' }}</strong></td>
              <td><span class="badge">{{ ep.endpoint_type }}</span></td>
              <td>{{ ep.role }}</td>
              <td class="caps-cell">
                <template v-if="endpointCaps[ep.id]">
                  <span class="badge" :class="endpointCaps[ep.id]?.rsync_source ? 'badge-ok' : 'badge-off'">SSH</span>
                  <span class="badge" :class="endpointCaps[ep.id]?.rsync_dest ? 'badge-ok' : 'badge-off'">rsync</span>
                  <span class="badge" :class="endpointCaps[ep.id]?.smb ? 'badge-ok' : 'badge-off'">SMB</span>
                </template>
                <span v-else class="muted">—</span>
              </td>
              <td><code>{{ ep.host }}:{{ ep.port }}</code></td>
              <td>
                <span
                  v-if="ep.last_test_status"
                  :class="ep.last_test_status === 'success' ? 'text-success' : 'text-danger'"
                  :title="ep.last_test_message || ''"
                >
                  {{ ep.last_test_status }}
                </span>
                <small v-if="ep.last_test_message" class="muted d-block">{{ ep.last_test_message }}</small>
                <span v-else-if="!ep.last_test_status" class="muted">—</span>
              </td>
              <td class="actions">
                <button class="btn btn-sm btn-secondary" @click="openEditEndpoint(ep)">Modifica</button>
                <button class="btn btn-sm btn-primary" @click="testEndpoint(ep.id)">Test</button>
                <button class="btn btn-sm btn-danger" @click="deleteEndpoint(ep)">Elimina</button>
              </td>
            </tr>
          </tbody>
        </table>
        <p v-else class="p-4">Nessun endpoint. Clicca <strong>+ Endpoint</strong> per registrarne uno.</p>
      </div>
    </div>

    <div class="card">
      <div class="card-header">
        <h3>Job configurati</h3>
        <button class="btn btn-sm btn-secondary" :disabled="loading" @click="refresh()">Aggiorna</button>
      </div>
      <div class="card-body p-0">
        <p v-if="runError" class="p-3 text-danger">{{ runError }}</p>
        <table class="data-table" v-if="jobs.length">
          <thead>
            <tr>
              <th>Nome</th>
              <th>Replica</th>
              <th>Schedule</th>
              <th>Ultimo run</th>
              <th>Stato</th>
              <th>Azioni</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="job in jobs" :key="job.id">
              <td>{{ job.name }}</td>
              <td class="fr-job-structure">
                <span class="engine-chip" :class="job.resolved_engine === 'direct_rsync' ? 'engine-direct' : 'engine-rclone'">
                  {{ job.resolved_engine === 'direct_rsync' ? 'rsync diretto' : 'rclone SMB' }}
                </span>
                <FileReplPathMapping
                  compact
                  :max-rows="2"
                  :source-paths="job.source_paths || []"
                  :dest-share-path="job.dest_base_path"
                  :source-label="job.source_endpoint_name"
                  :dest-label="job.dest_endpoint_name"
                />
              </td>
              <td><code>{{ job.schedule || 'manuale' }}</code></td>
              <td>
                {{ formatDate(job.last_run_at) }}
                <small v-if="job.last_run_duration_sec" class="muted d-block">
                  {{ job.last_run_duration_sec }}s
                  <span v-if="job.last_bytes_transferred"> · {{ formatBytes(job.last_bytes_transferred) }}</span>
                </small>
              </td>
              <td class="fr-job-status">
                <span
                  class="fr-status-badge"
                  :class="statusToneClass(job)"
                >
                  {{ statusLabel(job) }}
                </span>
                <span
                  v-if="statusSummary(job)"
                  class="fr-status-line"
                  :class="{
                    'text-warning': !job.catalog_has_du && sourceHasSsh(job) && !jobIsBusy(job),
                  }"
                  :title="statusSummary(job)"
                >
                  {{ statusSummary(job) }}
                </span>
                <span
                  v-if="jobIsRunning(job) || jobIsCatalogRefreshing(job)"
                  class="fr-status-hint"
                >
                  Dettaglio in Log
                </span>
                <span
                  v-if="showLastRunError(job)"
                  class="fr-status-err"
                  :title="job.last_run_error || ''"
                >
                  {{
                    (job.last_run_error || '').length > 80
                      ? (job.last_run_error || '').slice(0, 80) + '…'
                      : job.last_run_error
                  }}
                </span>
              </td>
              <td class="actions">
                <button
                  v-if="jobIsRunning(job)"
                  class="btn btn-sm btn-warning"
                  @click="stopJob(job)"
                >
                  Pausa
                </button>
                <button
                  v-else
                  class="btn btn-sm btn-primary"
                  :disabled="jobIsBusy(job)"
                  @click="runJob(job)"
                >
                  Run
                </button>
                <button
                  class="btn btn-sm btn-secondary"
                  :disabled="jobIsBusy(job) || !sourceHasSsh(job)"
                  title="Scansione du SSH per dimensioni cartelle e stima tempi"
                  @click="refreshCatalogJob(job)"
                >
                  {{ jobIsCatalogRefreshing(job) ? 'Catalogo…' : 'Catalogo du' }}
                </button>
                <button class="btn btn-sm btn-secondary" @click="openEditJob(job)">Modifica</button>
                <button class="btn btn-sm btn-secondary" @click="openJobLogs(job)">Log</button>
                <button class="btn btn-sm btn-secondary" @click="toggleJob(job.id)">
                  {{ job.is_active ? 'Off' : 'On' }}
                </button>
                <button class="btn btn-sm btn-danger" @click="deleteJob(job.id)">Del</button>
              </td>
            </tr>
          </tbody>
        </table>
        <p v-else class="p-4">Nessun job. Crea un endpoint e un job per iniziare.</p>
      </div>
    </div>

    <NasSyncLogModal
      v-if="showLogModal && logJob"
      :job-id="logJob.id"
      :job-name="logJob.name"
      :job="logJob"
      @close="closeLogModal"
    />

    <NasSyncJobModal
      v-if="showJobModal"
      :job="editingJob"
      @close="closeJobModal"
      @saved="onJobSaved"
    />
  </div>
</template>

<style scoped>
.repl-view { padding: 0; }
.repl-head { display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 16px; gap: 16px; }
.repl-sub { opacity: 0.75; margin-top: 4px; max-width: 640px; }
.repl-stats { display: flex; gap: 16px; margin-bottom: 16px; flex-wrap: wrap; }
.repl-stat { background: var(--bg-secondary, #1a1a2e); padding: 12px 14px; border-radius: 8px; min-width: 120px; }
.repl-stat-label { display: block; font-size: var(--t-small); opacity: 0.7; }
.repl-stat-val { font-size: 1.5rem; font-weight: 700; }
.actions { display: flex; gap: 6px; flex-wrap: wrap; }
.fr-job-structure { min-width: 240px; max-width: 380px; vertical-align: top; }
.fr-job-status {
  min-width: 160px;
  max-width: 240px;
  vertical-align: top;
  font-size: var(--t-small);
  line-height: 1.35;
}
.fr-status-badge {
  display: inline-block;
  font-weight: 600;
  font-size: var(--t-small);
}
.fr-status-line {
  display: block;
  margin-top: 2px;
  opacity: 0.72;
  font-size: var(--t-small);
  max-width: 230px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.fr-status-hint {
  display: block;
  margin-top: 1px;
  font-size: var(--t-small);
  opacity: 0.45;
}
.fr-status-err {
  display: block;
  margin-top: 2px;
  font-size: var(--t-small);
  color: var(--color-danger-fg);
  max-width: 230px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.badge { font-size: var(--t-small); background: var(--color-bg-element); padding: 2px 8px; border-radius: 4px; }
.muted { opacity: 0.65; font-size: 0.85rem; }
.d-block { display: block; margin-top: 2px; max-width: 320px; }
.mr-2 { margin-right: 8px; }
.mt-4 { margin-top: 16px; }
.p-4 { padding: 16px; }
.engine-chip { display: inline-block; font-size: var(--t-small); padding: 1px 8px; border-radius: 10px; margin-bottom: 4px; }
.engine-direct { background: var(--color-success-dim); color: var(--color-success-fg); }
.engine-rclone { background: var(--color-warning-dim); color: var(--color-warning-fg); }
.caps-cell .badge { margin-right: 4px; font-size: var(--t-small); }
.badge-ok { background: var(--color-success-dim); color: var(--color-success-fg); }
.badge-off { background: var(--color-bg-element); opacity: .55; }
</style>
