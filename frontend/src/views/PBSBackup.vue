<template>
  <div class="pbs-hub">
    <PageHeader
      :title="t('menu.pbsBackup')"
      :subtitle="t('pbsBackup.sottotitolo')"
      icon="database"
    >
      <template #summary>
        <SummaryStrip :items="kpi.map(k => ({
          key: k.id,
          label: k.etichetta,
          value: (k.icona === 'alert-triangle' ? '▲ ' : k.icona === 'x' ? '✕ ' : '') + k.valore,
          title: k.nota,
          tone: k.icona === 'alert-triangle' ? 'warn' : k.icona === 'x' ? 'err' : '',
        }))" />
      </template>
    </PageHeader>

    <nav class="tabs">
      <button
        v-for="tab in tabs" :key="tab.id" class="tab-btn" :class="{ active: activeTab === tab.id }" @click="activeTab = tab.id">
        {{ tab.label }}
        <span v-if="tab.count != null" class="tab-count">{{ tab.count }}</span>
      </button>
    </nav>

    <main class="pbs-main">
      <div v-if="activeTab === 'overview'" class="pbs-overview">
        <PBSPanoramica
          class="mb-4"
          :job-prodotto="{ totale: stats.total, attivi: stats.active, falliti: stats.failed }"
          :stato="statoPbs"
          :host="jobHost"
          :carico="caricoPbs"
          @nuovo="openCreateJob"
          @vai="activeTab = $event"
        />
        <details class="fold mb-3">
          <summary>{{ t('pbsBackup.vs') }}</summary>
          <div class="fold-body">
            <i18n-t keypath="pbsBackup.vsNota" tag="p"><template #link><router-link :to="{ name: 'replication', query: { tab: 'recovery_pbs' } }">{{ t('pbs.linkRepliche') }}</router-link></template></i18n-t>
          </div>
        </details>
        <PBSPosizioneJob :posizioni="posizioni" :jobs="backupJobsRaw" />
        <div v-if="failedJobs.length" class="alert alert-danger mt-4">
          <strong>{{ t('pbsBackup.nFalliti', { n: failedJobs.length }) }}</strong>
          <ul class="mt-2 mb-0">
            <li v-for="j in failedJobs.slice(0, 5)" :key="j.id">
              {{ j.name }} · {{ j.vm_name || t('pbsBackup.nomeIgnoto') }} (VM {{ j.vm_id }})
              <button class="btn btn-xs btn-secondary ml-2" @click="onEdit(j)">{{ t('pbsBackup.apri') }}</button>
              <div v-if="j.raw?.last_error" class="muted">{{ j.raw.last_error }}</div>
            </li>
          </ul>
        </div>
      </div>

      <div v-else-if="activeTab === 'jobs'">
        <PBSJobHost />
        <h3 class="pbs-sez">{{ t('pbsStato.jobProdotto') }}</h3>
        <div class="flex justify-between items-center mb-4">
          <p class="muted mb-0">{{ t('pbsBackup.jobNota') }}</p>
          <button class="btn btn-primary" @click="openCreateJob"><Icon name="plus" :size="14" />{{ t('pbsBackup.nuovoJob') }}</button>
        </div>
        <PBSPosizioneJob :posizioni="posizioni" :jobs="backupJobsRaw" />
        <JobsList
          :jobs="backupJobs"
          :loading="loadingJobs"
          @refresh="reloadJobs"
          @edit="onEdit"
          @run="onRun"
          @delete="onDelete"
          @show-log="onShowLog"
          @toggle-active="onToggleActive"
        />
      </div>

      <PBSStatoPanel v-else-if="activeTab === 'pbs'" />

      <div v-else-if="activeTab === 'logs'">
        <p class="muted mb-4">{{ t('pbsBackup.logNota') }}</p>
        <div v-if="loadingLogs" class="empty-state">{{ t('pbsBackup.logCarico') }}</div>
        <table v-else class="data-table">
          <thead>
            <tr>
              <th>{{ t('comune.data') }}</th>
              <th>{{ t('comune.tipo') }}</th>
              <th>{{ t('comune.stato') }}</th>
              <th>{{ t('comune.messaggio') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="log in logs" :key="log.id">
              <td>{{ formatDate(log.started_at) }}</td>
              <td><span class="badge badge-outline">{{ log.job_type }}</span></td>
              <td>
                <span class="badge" :class="statusBadge(log.status)">{{ log.status }}</span>
              </td>
              <td class="log-msg">{{ log.message }}</td>
            </tr>
          </tbody>
        </table>
        <p v-if="!loadingLogs && logs.length === 0" class="empty-state">{{ t('pbsBackup.logNessuno') }}</p>
      </div>
    </main>

    <JobModal
      v-model:visible="modalVisible"
      mode="backup_pbs"
      :job="editingJob"
      @saved="onSaved"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import PageHeader from '../components/ui/PageHeader.vue'
import Icon from '../components/ui/Icon.vue'
import SummaryStrip from '../components/ui/SummaryStrip.vue'
import JobsList from '../components/jobs/JobsList.vue'
import JobModal from '../components/jobs/JobModal.vue'
import PBSPosizioneJob from '../components/pbs/PBSPosizioneJob.vue'
import PBSJobHost from '../components/pbs/PBSJobHost.vue'
import PBSPanoramica from '../components/pbs/PBSPanoramica.vue'
import PBSStatoPanel from '../components/pbs/PBSStatoPanel.vue'
import pbsStato, { type PBSJobHostRisposta, type PBSStato } from '../services/pbsStato'
import { numero, dataOra } from '../utils/formato'
import backupJobsService, { type BackupJob, type PosizioneBackup } from '../services/backupJobs'
import logsService, { type JobLog } from '../services/logs'
import { useReplicationStore, type UnifiedJob } from '../stores/replication'
import { confirmDangerous } from '../stores/confirm'
import { useToast, errorMessage } from '../stores/toast'
import { useI18n } from 'vue-i18n'

const { t } = useI18n()

const route = useRoute()
const router = useRouter()
const toast = useToast()
const store = useReplicationStore()

type TabId = 'overview' | 'jobs' | 'pbs' | 'logs'
const activeTab = ref<TabId>('overview')
const stats = ref({ total: 0, active: 0, running: 0, failed: 0, scheduled: 0 })
const backupJobsRaw = ref<BackupJob[]>([])
const posizioni = ref<PosizioneBackup[]>([])
// Caselle in testa: numeri dei PBS, non dei soli job di DA-PXREPL (Riccardo, 09/12: «KPI completamente insensate»).
const statoPbs = ref<PBSStato | null>(null)
const jobHost = ref<PBSJobHostRisposta | null>(null)
const caricoPbs = ref(false)

async function caricaPbs() {
  caricoPbs.value = true
  await Promise.all([
    pbsStato.stato().then(r => { statoPbs.value = r.data }).catch(() => { statoPbs.value = null }),
    pbsStato.jobHost().then(r => { jobHost.value = r.data }).catch(() => { jobHost.value = null }),
  ])
  caricoPbs.value = false
}

function byteBreve(v: number): string {
  const unita = ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB']
  let i = 0, n = v
  while (n >= 1024 && i < unita.length - 1) { n /= 1024; i++ }
  return numero(n, { maximumFractionDigits: n >= 100 ? 0 : 1 }) + ' ' + unita[i]
}

const kpi = computed(() => {
  const s = statoPbs.value
  const letto = !!s?.enabled
  const nodi = s?.nodes || []
  const ds = s?.datastores || []
  const usato = ds.reduce((a, d) => a + (d.used || 0), 0)
  const totale = ds.reduce((a, d) => a + (d.total || 0), 0)
  let riusciti = 0, rotti = 0, avvisi = 0
  for (const [tipo, c] of Object.entries(s?.tasks_24h || {})) {
    if (tipo === 'reader') continue
    if (tipo === 'backup') riusciti += c.success || 0
    rotti += c.failed || 0
    avvisi += c.warning || 0
  }
  const host = jobHost.value?.jobs || []
  const spento = t('pbsStato.kpiLetturaSpenta')
  // Con un PBS di cui non si sono letti i task i due conteggi sono parziali: lo dice la nota.
  const parziale = nodi.some(n => n.tasks_error) ? ' · ' + t('pbsStato.kpiTaskNonLetti') : ''
  return [
    { id: 'pbs', etichetta: t('pbsStato.kpiPbs'), valore: s ? `${nodi.filter(n => n.is_online).length} / ${nodi.length}` : '—',
      nota: t('pbsStato.kpiPbsNota'), icona: nodi.some(n => !n.is_online) ? 'alert-triangle' : '' },
    { id: 'spazio', etichetta: t('pbsStato.kpiSpazio'), valore: letto && totale ? `${numero(usato * 100 / totale, { maximumFractionDigits: 0 })}%` : '—',
      nota: letto && totale ? `${byteBreve(usato)} / ${byteBreve(totale)}` : spento, icona: letto && totale && usato / totale >= 0.85 ? 'alert-triangle' : '' },
    { id: 'backup', etichetta: t('pbsStato.kpiBackup'), valore: letto ? String(riusciti) : '—', nota: letto ? t('pbsStato.kpi24') + parziale : spento, icona: '' },
    { id: 'rotti', etichetta: t('pbsStato.kpiRotti'), valore: letto ? String(rotti) : '—',
      nota: letto ? t('pbsStato.kpiAvvisi', { n: avvisi }) + parziale : spento, icona: letto && rotti ? 'x' : '' },
    { id: 'job', etichetta: t('pbsStato.kpiJob'), valore: String(host.filter(j => j.enabled).length + stats.value.active),
      nota: t('pbsStato.kpiJobNota', { host: host.filter(j => j.enabled).length, prodotto: stats.value.active }), icona: '' },
  ]
})

const loadingJobs = ref(false)
const logs = ref<JobLog[]>([])
const loadingLogs = ref(false)
const modalVisible = ref(false)
const editingJob = ref<UnifiedJob | null>(null)

const tabs = computed(() => [
  { id: 'overview' as TabId, label: t('pbsBackup.tPanoramica'), count: null },
  { id: 'jobs' as TabId, label: t('pbsBackup.jobBackup'), count: stats.value.total },
  { id: 'pbs' as TabId, label: t('pbsStato.scheda'), count: null },
  { id: 'logs' as TabId, label: t('pbsBackup.tLog'), count: null },
])

const backupJobs = computed<UnifiedJob[]>(() =>
  backupJobsRaw.value.map(j => ({
    kind: 'backup_pbs' as const,
    id: j.id,
    name: j.name,
    vm_id: j.vm_id,
    vm_name: j.vm_name,
    vm_type: j.vm_type,
    source_node_id: j.source_node_id,
    source_node_name: j.source_node_name,
    pbs_node_id: j.pbs_node_id,
    pbs_node_name: j.pbs_node_name,
    pbs_datastore: j.pbs_datastore,
    schedule: j.schedule,
    schedule_config: j.schedule_config,
    is_active: j.is_active,
    last_run: j.last_run,
    last_status: j.last_status,
    current_status: j.current_status,
    raw: j,
  }) as UnifiedJob),
)

const failedJobs = computed(() =>
  backupJobs.value.filter(j => ['failed', 'error'].includes((j.last_status || '').toLowerCase())),
)

function applyRouteQuery() {
  const tab = route.query.tab as string
  if (tab === 'fallbck') {
    router.replace({ name: 'backup-applicazioni' })   // dal 14/12 è una pagina a sé
    return
  }
  if (tab === 'inventory' || tab === 'stato') {
    activeTab.value = 'pbs'   // le due schede di prima sono una sola
  } else if (tab === 'jobs' || tab === 'pbs' || tab === 'logs' || tab === 'overview') {
    activeTab.value = tab
  }
  if (route.query.action === 'create') {
    openCreateJob()
    router.replace({ query: { tab: activeTab.value } })
  }
}

watch(activeTab, (tab) => {
  router.replace({ query: { ...route.query, tab } })
  if (tab === 'logs') loadLogs()
})

async function reloadStats() {
  try {
    const { data } = await backupJobsService.getStats()
    stats.value = data
  } catch {
    /* ignore */
  }
}

async function reloadJobs() {
  loadingJobs.value = true
  try {
    const { data } = await backupJobsService.getJobs()
    backupJobsRaw.value = data
    // In fondo: legge i cluster via ssh, la pagina non lo aspetta.
    backupJobsService.getPosizioni().then(r => { posizioni.value = r.data }).catch(() => { posizioni.value = [] })
    await reloadStats()
  } finally {
    loadingJobs.value = false
  }
}

async function loadLogs() {
  loadingLogs.value = true
  try {
    const types = ['backup', 'restore', 'recovery']
    const results = await Promise.all(
      types.map(t => logsService.getLogs({ job_type: t, limit: 20 }).catch(() => ({ data: [] }))),
    )
    const merged = results.flatMap(r => r.data as JobLog[])
    merged.sort((a, b) => {
      const ta = new Date(a.started_at || 0).getTime()
      const tb = new Date(b.started_at || 0).getTime()
      return tb - ta
    })
    logs.value = merged.slice(0, 50)
  } finally {
    loadingLogs.value = false
  }
}

function openCreateJob() {
  editingJob.value = null
  modalVisible.value = true
  activeTab.value = 'jobs'
}

function onEdit(j: UnifiedJob) {
  editingJob.value = j
  modalVisible.value = true
}

async function onRun(j: UnifiedJob) {
  try {
    await backupJobsService.runJob(String(j.id))
    toast.success(t('pbsBackup.avviato'))
    setTimeout(reloadJobs, 800)
  } catch (e) {
    toast.error(t('pbsBackup.erroreAvvio'), errorMessage(e))
  }
}

async function onToggleActive(j: UnifiedJob) {
  const newActive = j.is_active === false
  if (!await confirmDangerous(newActive ? t('repliche.attivare', { nome: j.name }) : t('repliche.disattivare', { nome: j.name }))) return
  try {
    await backupJobsService.updateJob(String(j.id), { is_active: newActive })
    await reloadJobs()
  } catch (e) {
    toast.error(t('comune.errore'), errorMessage(e))
  }
}

async function onDelete(j: UnifiedJob) {
  if (!await confirmDangerous(t('repliche.eliminare', { nome: j.name }))) return
  try {
    await backupJobsService.deleteJob(String(j.id))
    await reloadJobs()
  } catch (e) {
    toast.error(t('comune.erroreEliminazione'), errorMessage(e))
  }
}

function onShowLog() {
  activeTab.value = 'logs'
  loadLogs()
}

function onSaved() {
  modalVisible.value = false
  reloadJobs()
}

function formatDate(v?: string | null) {
  if (!v) return '—'
  return dataOra(v, { dateStyle: 'short', timeStyle: 'medium' })
}

function statusBadge(s?: string) {
  const x = (s || '').toLowerCase()
  if (x === 'success' || x === 'completed') return 'badge-success'
  if (x === 'failed' || x === 'error') return 'badge-danger'
  if (x === 'running' || x === 'started') return 'badge-warning'
  return 'badge-outline'
}

onMounted(async () => {
  caricaPbs()
  await store.fetchNodes()
  applyRouteQuery()
  await reloadJobs()
  if (activeTab.value === 'logs') loadLogs()
})
</script>

<style scoped>
.pbs-hub {
  display: flex;
  flex-direction: column;
  gap: var(--space-5);
  padding: var(--space-5);
}
.pbs-stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
  gap: var(--space-3);
}
.pbs-stat {
  display: flex;
  flex-direction: column;
  gap: 2px;
  background: var(--color-bg-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
  padding: var(--space-3);
}
.pbs-stat-label {
  font-size: var(--t-small);
  color: var(--color-text-secondary);
  text-transform: uppercase;
}
.pbs-stat-nota {
  font-size: var(--t-small);
  color: var(--color-text-secondary);
}
.pbs-stat-val {
  font-size: 1.5rem;
  font-weight: 700;
  display: flex;
  align-items: center;
  gap: 6px;
}
.pbs-main {
  background: var(--color-bg-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  padding: var(--space-4);
}
.pbs-quick-actions {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-3);
}
.log-msg {
  max-width: 420px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.text-success { color: var(--color-success-fg); }
.text-warning { color: var(--color-warning-fg); }
.text-danger { color: var(--color-danger-fg); }
.pbs-sez { margin: 0 0 var(--space-3); font-size: 1rem; }
</style>
