<template>
  <div class="repl-view">
    <PageHeader :title="t('repliche.titolo')" :subtitle="t('repliche.sottotitolo', { link: t('menu.pbsBackup'), replica: t('menu.replicaPbs') })">
      <template #summary>
        <SummaryStrip :items="riepilogo" />
      </template>
      <template #actions>
        <div class="repl-new-wrap" v-click-outside="closeNewMenu">
          <button class="btn btn-primary" @click="newMenuOpen = !newMenuOpen">
            <Icon name="plus" :size="14" />
            {{ t('repliche.nuovoJob') }}
            <Icon name="chevron-down" :size="14" />
          </button>
          <ul v-if="newMenuOpen" class="repl-new-menu">
            <li @click="openCreate('syncoid')">
              <span class="kind-sigla zfs">ZFS</span>
              <div>
                <strong>{{ t('repliche.zfs') }}</strong>
                <small>{{ t('repliche.zfsSotto') }}</small>
              </div>
            </li>
            <li @click="newMenuOpen = false; lottoVisibile = true">
              <span class="kind-sigla zfs">ZFS</span>
              <div>
                <strong>{{ t('lotto.voceMenu') }}</strong>
                <small>{{ t('lotto.voceMenuSotto') }}</small>
              </div>
            </li>
            <li @click="openCreate('pve_native')">
              <span class="kind-sigla zfs">PVE</span>
              <div>
                <strong>{{ t('repliche.pveNativa') }}</strong>
                <small>{{ t('repliche.pveNativaSotto') }}</small>
              </div>
            </li>
            <li class="repl-new-menu-sep" aria-hidden="true">{{ t('repliche.altrePagine') }}</li>
            <li class="repl-new-menu-link" @click="goReplicaPbs">
              <span class="kind-sigla pbs">PBS</span>
              <div>
                <strong>{{ t('repliche.viaPbs') }}</strong>
                <small>{{ t('repliche.viaPbsSotto') }}</small>
              </div>
            </li>
            <li class="repl-new-menu-link" @click="goPbsBackup">
              <span class="kind-sigla pbs">PBS</span>
              <div>
                <strong>{{ t('repliche.backupPbs') }}</strong>
                <small>{{ t('repliche.backupPbsSotto') }}</small>
              </div>
            </li>
          </ul>
        </div>
      </template>
    </PageHeader>

    <LottiReplica :lotti="lotti" @cambiato="dopoLotto" />

    <nav class="tabs">
      <button
        v-for="tab in tabs"
        :key="tab.id"
        class="tab-btn"
        :class="{ active: activeTab === tab.id }"
        @click="activeTab = tab.id"
      >
        {{ t(`repliche.scheda.${tab.id}`) }}
        <span v-if="tab.count != null" class="tab-count">{{ tab.count }}</span>
      </button>
    </nav>

    <div v-if="activeTab === 'recovery_pbs'" class="info-banner mb-4">
      <div class="icon"><Icon name="refresh" :size="20" /></div>
      <div class="content">
        <strong>{{ t('repliche.ripristinoCompleto') }}</strong>
        <i18n-t keypath="repliche.avvisoPbs" tag="p">
          <template #non><em>{{ t('repliche.non') }}</em></template>
          <template #scheda><strong>{{ t('repliche.scheda.syncoid') }}</strong></template>
        </i18n-t>
      </div>
    </div>

    <main class="repl-main">
      <!-- Tab "PVE Native" è read-only e usa la view legacy -->
      <PVELegacy v-if="activeTab === 'pve'" @import="onImportPvesr" />

      <JobsList
        v-else
        :jobs="filteredJobs"
        :loading="store.loadingJobs"
        :copie="copie"
        :posizioni="posizioni"
        :avvii="avvii"
        @aggiungi-dischi="onAggiungiDischi"
        :nomi-lotto="nomiLotto"
        @show-copie="onShowCopie"
        @refresh="reload"
        @edit="onEdit"
        @run="onRun"
        @delete="onDelete"
        @show-log="onShowLog"
        @toggle-active="onToggleActive"
      />
    </main>

    <JobModal
      v-model:visible="modalVisible"
      :mode="createKind"
      :job="editingJob"
      :preset-pvesr="presetPvesr"
      @saved="onSaved"
    />

    <LottoReplicaModal v-model:visible="lottoVisibile" @creato="dopoLotto" />
    <CopieDestinazione v-model:visible="copieVisibile" :job-id="copieJobId" @creata="dopoCopie" />

    <JobLogViewer
      v-model:visible="logVisible"
      :job-id="logJobId"
      :job-name="logJobName"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { confirmDangerous } from '../stores/confirm';
import { useToast, errorMessage } from '../stores/toast'
import { useReplicationStore, type UnifiedJob, type JobKind } from '../stores/replication'
import JobsList from '../components/jobs/JobsList.vue'
import JobModal from '../components/jobs/JobModal.vue'
import JobLogViewer from '../components/jobs/JobLogViewer.vue'
import CopieDestinazione from '../components/jobs/CopieDestinazione.vue'
import LottoReplicaModal from '../components/jobs/LottoReplicaModal.vue'
import LottiReplica from '../components/jobs/LottiReplica.vue'
import lottiService, { type Lotto } from '../services/replicaLotti'
import type { AvvioReplica, PosizioneVm, RiepilogoCopie } from '../services/syncJobs'
import PVELegacy from './replication/PVEReplicationJobs.vue'
import syncJobsService from '../services/syncJobs'
import recoveryJobsService from '../services/recoveryJobs'
import { pveReplicationService, type PVEReplicationJob, type PVEReplicationSummary } from '../services/pveReplication'
import Icon from '../components/ui/Icon.vue'
import PageHeader from '../components/ui/PageHeader.vue'
import SummaryStrip, { type SummaryItem } from '../components/ui/SummaryStrip.vue'
import { useI18n } from 'vue-i18n'

const store = useReplicationStore()
const toast = useToast()
const { t } = useI18n()
const route = useRoute()
const router = useRouter()

const activeTab = ref<'all' | 'syncoid' | 'pve_native' | 'recovery_pbs' | 'pve'>('all')
const newMenuOpen = ref(false)

const modalVisible = ref(false)
const editingJob = ref<UnifiedJob | null>(null)
const createKind = ref<JobKind>('syncoid')

const logVisible = ref(false)
const logJobId = ref<number | string | null>(null)
const logJobName = ref<string>('')

const pvesrSummary = ref<PVEReplicationSummary | null>(null)
const presetPvesr = ref<PVEReplicationJob | null>(null)

const replicationJobs = computed(() => store.jobs.filter(j => j.kind !== 'backup_pbs'))

type SchedaRepliche = { id: 'all' | 'syncoid' | 'pve_native' | 'recovery_pbs' | 'pve'; count: number | null }
const tabs = computed<SchedaRepliche[]>(() => ([
  { id: 'all', count: replicationJobs.value.length },
  { id: 'syncoid', count: replicationJobs.value.filter(j => j.kind === 'syncoid').length },
  { id: 'pve_native', count: replicationJobs.value.filter(j => j.kind === 'pve_native').length },
  { id: 'recovery_pbs', count: replicationJobs.value.filter(j => j.kind === 'recovery_pbs').length },
  { id: 'pve', count: pvesrSummary.value?.total ?? null },
// Il ripristino completo via PBS è il tipo vecchio: la scheda resta solo per chi ne ha ancora
] as SchedaRepliche[]).filter(tab => tab.id !== 'recovery_pbs' || (tab.count ?? 0) > 0 || activeTab.value === 'recovery_pbs'))

const filteredJobs = computed(() => {
  if (activeTab.value === 'all') return replicationJobs.value
  if (activeTab.value === 'pve') return []
  return replicationJobs.value.filter(j => j.kind === activeTab.value)
})

const activeCount = computed(() => replicationJobs.value.filter(j => j.is_active !== false).length)
function isJobRunning(j: UnifiedJob): boolean {
  const cur = (j.current_status || '').toLowerCase()
  if (['running', 'backing_up', 'restoring', 'registering'].includes(cur)) return true
  const last = (j.last_status || '').toLowerCase()
  return last === 'running' || last === 'started'
}
const runningCount = computed(() => replicationJobs.value.filter(isJobRunning).length)
const failedCount = computed(() =>
  replicationJobs.value.filter(j => ['error', 'failed'].includes((j.last_status || '').toLowerCase())).length
)

const riepilogo = computed<SummaryItem[]>(() => [
  { label: t('repliche.jobTotali'), value: replicationJobs.value.length },
  { label: t('comune.attivi'), value: activeCount.value },
  { label: t('repliche.inEsecuzione'), value: runningCount.value },
  { label: t('repliche.falliti'), value: failedCount.value, tone: failedCount.value > 0 ? 'err' : '' },
])

let pollHandle: number | null = null

async function reload() {
  await store.fetchAll()
  try {
    pvesrSummary.value = await pveReplicationService.getSummary()
  } catch {
    pvesrSummary.value = null
  }
}

function onImportPvesr(job: PVEReplicationJob) {
  presetPvesr.value = job
  createKind.value = 'syncoid'
  editingJob.value = null
  modalVisible.value = true
}

onMounted(() => {
  caricaCopie()
  caricaPosizioni()
  caricaAvvii()
  caricaLotti()
  const qtab = route.query.tab as string
  if (['all', 'syncoid', 'pve_native', 'recovery_pbs', 'pve'].includes(qtab)) {
    activeTab.value = qtab as typeof activeTab.value
  }
  reload()
  pollHandle = window.setInterval(() => store.fetchJobs().catch(() => {}), 10_000)
})

watch(activeTab, tab => {
  if (tab !== 'pve') router.replace({ query: { tab } })
})
onUnmounted(() => {
  if (pollHandle) window.clearInterval(pollHandle)
})

function goReplicaPbs() {
  newMenuOpen.value = false
  router.push({ name: 'replica-pbs' })
}

function goPbsBackup() {
  newMenuOpen.value = false
  router.push({ name: 'pbs-backup', query: { tab: 'jobs', action: 'create' } })
}

function openCreate(k: JobKind) {
  if (k === 'backup_pbs') {
    goPbsBackup()
    return
  }
  createKind.value = k
  editingJob.value = null
  newMenuOpen.value = false
  modalVisible.value = true
}

function onEdit(j: UnifiedJob) {
  if (j.kind === 'backup_pbs') {
    router.push({ name: 'pbs-backup', query: { tab: 'jobs' } })
    return
  }
  editingJob.value = j
  createKind.value = j.kind
  modalVisible.value = true
}

const copie = ref<Record<number, RiepilogoCopie>>({})
const copieVisibile = ref(false)
const copieJobId = ref<number | string | null>(null)

const posizioni = ref<Record<number, PosizioneVm>>({})

async function caricaPosizioni() {
  try {
    const r = await syncJobsService.posizioniVm()
    posizioni.value = Object.fromEntries(r.data.map(p => [p.job_id, p]))
  } catch {
    /* senza posizioni l'elenco mostra il nodo registrato, come prima */
  }
}

const avvii = ref<Record<number, AvvioReplica>>({})

async function caricaAvvii() {
  try {
    const r = await syncJobsService.avvioRepliche()
    avvii.value = Object.fromEntries(r.data.flatMap(a => a.job_ids.map(id => [id, a])))
  } catch {
    /* senza questa lettura l'elenco resta com'era: nessuna etichetta, nessun «a posto» */
  }
}

async function onAggiungiDischi(j: UnifiedJob) {
  const dischi = avvii.value[Number(j.id)]?.dischi_scoperti.join(', ') ?? ''
  if (!await confirmDangerous(
    t('repliche.aggiungiDischi', { nome: j.vm_name || j.name, dischi }), undefined, t('repliche.aggiungi')
  )) return
  try {
    const { data } = await syncJobsService.aggiungiDischi(String(j.raw?.vm_group_id))
    if (data.aggiunti.length) toast.success(t('repliche.dischiAggiunti', { dischi: data.aggiunti.join(', ') }))
    if (data.non_zfs.length) toast.error(t('repliche.dischiNonZfs', { dischi: data.non_zfs.join(', ') }))
    await reload()
    caricaAvvii()
  } catch (e) {
    toast.error(t('repliche.erroreDischi'), errorMessage(e))
  }
}

const lottoVisibile = ref(false)
const lotti = ref<Lotto[]>([])
const nomiLotto = computed(() => Object.fromEntries(lotti.value.map(l => [l.id, l.name])))

async function caricaLotti() {
  try {
    lotti.value = (await lottiService.elenco()).data
  } catch {
    /* senza lotti l'elenco dei job resta quello di sempre */
  }
}

function dopoLotto() {
  store.fetchJobs().catch(() => {})
  caricaLotti()
}

async function caricaCopie() {
  try {
    const r = await syncJobsService.copieRiepilogo()
    copie.value = Object.fromEntries(r.data.map(c => [c.job_id, c]))
  } catch {
    /* la colonna resta vuota: l'elenco dei job non dipende da questa lettura */
  }
}

function dopoCopie() {
  store.fetchJobs().catch(() => {})
  caricaCopie()
}

function onShowCopie(j: UnifiedJob) {
  copieJobId.value = j.id
  copieVisibile.value = true
}

function onShowLog(j: UnifiedJob) {
  if (j.kind === 'backup_pbs' || j.kind === 'recovery_pbs') {
    toast.info(t('repliche.logPbs'), t('repliche.logPbsDett'))
    return
  }
  if (j.kind !== 'syncoid' && j.kind !== 'pve_native') return
  logJobId.value = j.id
  logJobName.value = j.name
  logVisible.value = true
}

async function onRun(j: UnifiedJob, group?: { jobs: UnifiedJob[] }) {
  // Dopo una migrazione live la destinazione non ha snapshot in comune e
  // syncoid si rifiuta: il job lo segna e qui si chiede se ricreare la
  // destinazione da zero (replica completa) per questa corsa soltanto.
  // Un disco appena aggiunto (mai corso) si rifà da solo: chiederlo qui
  // rifarebbe da zero TUTTI i dischi della VM.
  const chiedeCompleta = [j, ...(group?.jobs ?? [])].some(
    x => x.raw?.richiede_replica_completa && !(x.raw?.da_riallineare && !x.raw?.last_run)
  )
  let replicaCompleta = false
  if (chiedeCompleta && (j.kind === 'syncoid' || j.kind === 'pve_native')) {
    replicaCompleta = await confirmDangerous(
      t('repliche.chiedeCompleta', { nome: j.name }),
      undefined,
      t('repliche.replicaCompleta')
    )
    if (!replicaCompleta) return
  }
  try {
    if (
      (j.kind === 'syncoid' || j.kind === 'pve_native') &&
      j.raw?.vm_group_id
    ) {
      await syncJobsService.runVmGroup(String(j.raw.vm_group_id), replicaCompleta)
    } else if (j.kind === 'syncoid' || j.kind === 'pve_native') {
      // pve_native vive nello stesso endpoint /api/sync-jobs
      await syncJobsService.runJob(String(j.id), replicaCompleta)
    } else if (j.kind === 'recovery_pbs') {
      await recoveryJobsService.runJob(String(j.id))
    }
    setTimeout(reload, 800)
  } catch (e) {
    const msg = (e as any)?.response?.data?.detail || (e as any)?.message
    ;(window as any).alert?.(t('repliche.erroreAvvio', { msg }))
  }
}

async function onToggleActive(j: UnifiedJob) {
  const newActive = j.is_active === false
  if (!await confirmDangerous(
    newActive ? t('repliche.attivare', { nome: j.name }) : t('repliche.disattivare', { nome: j.name }),
    undefined,
    newActive ? t('comune.attiva') : t('comune.disattiva')
  )) return
  try {
    if (j.kind === 'syncoid' || j.kind === 'pve_native') {
      await syncJobsService.toggleJob(String(j.id))
    } else if (j.kind === 'recovery_pbs') {
      await recoveryJobsService.updateJob(String(j.id), { is_active: newActive })
    }
    toast.success(newActive ? t('repliche.attivato') : t('repliche.disattivato'))
    await reload()
  } catch (e) {
    toast.error(t('repliche.erroreStato'), errorMessage(e))
  }
}

async function onDelete(j: UnifiedJob) {
  if (!await confirmDangerous(t('repliche.eliminare', { nome: j.name }))) return
  try {
    if (j.kind === 'syncoid' || j.kind === 'pve_native') await syncJobsService.deleteJob(String(j.id))
    else if (j.kind === 'recovery_pbs') await recoveryJobsService.deleteJob(String(j.id))
    await reload()
  } catch (e) {
    toast.error(t('comune.erroreEliminazione'), errorMessage(e))
  }
}

function onSaved() {
  modalVisible.value = false
  presetPvesr.value = null
  reload()
}

function closeNewMenu() {
  newMenuOpen.value = false
}

// Direttiva minimale per chiudere il dropdown click-outside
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

<style scoped>
.repl-view {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.repl-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--space-3);
}
.repl-head h1 {
  margin: 0;
  font-size: 1.4rem;
  color: var(--color-text-primary);
}
.repl-sub {
  margin: 4px 0 0;
  color: var(--color-text-secondary);
  font-size: 0.85rem;
}

.repl-new-wrap {
  position: relative;
}
.caret {
  margin-left: 6px;
  font-size: var(--t-small);
  opacity: 0.7;
}
.repl-new-menu {
  position: absolute;
  right: 0;
  top: calc(100% + 6px);
  min-width: 280px;
  background: var(--color-bg-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-md);
  list-style: none;
  margin: 0;
  padding: 4px;
  z-index: 50;
}
.repl-new-menu li {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  padding: var(--space-2) var(--space-3);
  border-radius: var(--radius-sm);
  cursor: pointer;
}
.repl-new-menu li:hover {
  background: var(--color-bg-hover);
}
.repl-new-menu li.repl-new-menu-sep {
  cursor: default;
  margin-top: 4px;
  padding-top: var(--space-2);
  border-top: 1px solid var(--color-border);
  border-radius: 0;
  font-size: var(--t-small);
  color: var(--color-text-secondary);
}
.repl-new-menu li.repl-new-menu-sep:hover {
  background: none;
}
.repl-new-menu strong {
  display: block;
  font-size: 0.85rem;
  color: var(--color-text-primary);
}
.repl-new-menu small {
  display: block;
  font-size: var(--t-small);
  color: var(--color-text-secondary);
}
.kind-sigla {
  flex-shrink: 0;
  min-width: 34px;
  padding: 1px 5px;
  border: 1px solid currentColor;
  border-radius: 4px;
  font-size: var(--t-small);
  font-weight: 700;
  letter-spacing: 0.04em;
  text-align: center;
}
.kind-sigla.zfs { color: var(--color-zfs); }
.kind-sigla.pbs { color: var(--color-pbs); border-style: dashed; }
.kind-dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  flex-shrink: 0;
}
.kind-dot.zfs {
  background: var(--color-zfs);
}
.kind-dot.pbs {
  background: var(--color-pbs);
}

.repl-stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: var(--space-3);
}
.repl-stat {
  background: var(--color-bg-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
  padding: var(--space-3) var(--space-4);
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.repl-stat-label {
  font-size: var(--t-small);
  color: var(--color-text-secondary);
  text-transform: uppercase;
  letter-spacing: 0.06em;
}
.repl-stat-val {
  font-size: 1.6rem;
  font-weight: 700;
  color: var(--color-text-primary);
  font-family: var(--font-mono);
}
.text-success {
  color: var(--color-success-fg) !important;
}
.text-warning {
  color: var(--color-warning-fg) !important;
}
.text-danger {
  color: var(--color-danger-fg) !important;
}


.repl-main {
  min-width: 0;
}

.info-banner {
  display: flex;
  gap: var(--space-3);
  padding: var(--space-3) var(--space-4);
  background: var(--color-bg-element);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
}
.info-banner .icon { font-size: 1.5rem; }
.info-banner p { margin: 0.25rem 0 0; font-size: 0.9rem; color: var(--color-text-secondary); }
</style>
