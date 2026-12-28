<template>
  <div class="sanoid-syncoid-page">
    <PageHeader
      :title="t('menu.sanoid')"
      :subtitle="t('sanoid.sottotitolo')"
      icon="archive"
    >
      <template v-if="toolStatus" #summary>
        <SummaryStrip :items="[
          { label: t('sanoid.aggiornati'), value: toolStatus.summary.ok },
          { label: t('sanoid.obsoleti'), value: toolStatus.summary.outdated, tone: toolStatus.summary.outdated > 0 ? 'warn' : '' },
          { label: t('sanoid.mancanti'), value: toolStatus.summary.missing, tone: toolStatus.summary.missing > 0 ? 'err' : '' },
          { label: t('sanoid.offline'), value: toolStatus.summary.offline, tone: toolStatus.summary.offline > 0 ? 'warn' : '' },
        ]" />
      </template>
      <template #actions>
        <button class="btn btn-secondary btn-sm" @click="loadToolStatus(true)" :disabled="toolsLoading">
          <Icon name="refresh" :size="14" :class="{ spin: toolsLoading }" />
          {{ toolsLoading ? t('sanoid.verificaInCorso') : t('sanoid.verifica') }}
        </button>
        <button
          v-if="authStore.isOperator && toolStatus && (toolStatus.summary.outdated + toolStatus.summary.missing) > 0"
          class="btn btn-primary btn-sm"
          @click="updateAllOutdated"
          :disabled="bulkUpdating"
        >
          {{ bulkUpdating ? t('sanoid.aggInCorso') : t('sanoid.aggiornaTutti', { n: toolStatus.summary.outdated + toolStatus.summary.missing }) }}
        </button>
      </template>
    </PageHeader>

    <div class="card upstream-card">
      <div class="card-header">
        <h3>{{ t('sanoid.upstream') }}</h3>
      </div>
      <div class="card-body">
        <div v-if="toolsLoading && !toolStatus" class="loading-msg">{{ t('sanoid.recupero') }}</div>
        <div v-else-if="toolStatus?.upstream?.version" class="upstream-info">
          <div>
            <span class="label">{{ t('sanoid.ultima') }}</span>
            <a :href="toolStatus.upstream.release_url" target="_blank" rel="noopener" class="version-link">
              v{{ toolStatus.upstream.version }}
            </a>
          </div>
          <div class="text-secondary text-sm">
            {{ t('sanoid.repo') }}
            <a :href="toolStatus.upstream.source_url" target="_blank" rel="noopener">jimsalterjrs/sanoid</a>
            {{ t('sanoid.lettoIl', { quando: formatUpstreamTime(toolStatus.upstream.fetched_at) }) }}
          </div>
        </div>
        <div v-else-if="toolStatus?.upstream?.error" class="error-msg">{{ toolStatus.upstream.error }}</div>
        <div v-else class="text-secondary">{{ t('sanoid.premi') }}</div>
      </div>
    </div>

    <div class="card" v-if="toolStatus">
      <div class="card-header">
        <h3>{{ t('sanoid.nodi') }}</h3>
      </div>
      <div class="table-container">
        <table class="data-table">
          <thead>
            <tr>
              <th>{{ t('comune.nodo') }}</th>
              <th>Hostname</th>
              <th>Sanoid</th>
              <th>Syncoid</th>
              <th>{{ t('comune.stato') }}</th>
              <th v-if="authStore.isOperator">{{ t('comune.azioni') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in toolStatus.nodes" :key="row.node_id">
              <td><strong>{{ row.node_name }}</strong></td>
              <td>{{ row.hostname }}</td>
              <td>{{ formatToolVersion(row.sanoid_installed, row.sanoid_version) }}</td>
              <td>{{ formatToolVersion(row.syncoid_installed, row.syncoid_version) }}</td>
              <td>
                <StatusPill :label="toolStatusLabel(row.status)" :tone="toolStatusTone(row.status)" />
                <span v-if="row.error" class="text-secondary text-xs block">{{ row.error }}</span>
              </td>
              <td v-if="authStore.isOperator">
                <button
                  v-if="row.status === 'outdated' || row.status === 'missing'"
                  class="btn btn-warning btn-sm"
                  @click="updateNodeTools(row.node_id)"
                  :disabled="updatingNodeId === row.node_id"
                >
                  {{ updatingNodeId === row.node_id ? '…' : (row.status === 'missing' ? t('comune.installa') : t('comune.aggiorna')) }}
                </button>
                <span v-else class="text-secondary">—</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="card">
      <div class="card-header">
        <h3>{{ t('sanoid.dTitolo') }}</h3>
        <button class="btn btn-secondary btn-sm" :disabled="controllo || !toolStatus" @click="controllaSnapshot">
          <Icon name="search" :size="14" />
          {{ controllo ? t('sanoid.dLettura') : t('sanoid.dControlla') }}
        </button>
      </div>
      <div class="card-body">
        <p class="text-secondary">{{ t('sanoid.dSotto') }}</p>
        <p v-for="r in diagnosiRighe" :key="r.testo"><Icon :name="r.icona" :size="14" /> {{ r.testo }}</p>
        <div v-if="diagnosiVm.length" class="table-container">
          <table class="data-table">
            <thead>
              <tr>
                <th>{{ t('comune.nodo') }}</th>
                <th>{{ t('sanoid.dMacchina') }}</th>
                <th>{{ t('sanoid.dTrovato') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="v in diagnosiVm" :key="v.nodo + v.vmid">
                <td>{{ v.nodo }}</td>
                <td><strong>{{ v.nome || '?' }}</strong> ({{ v.vmid }})</td>
                <td>
                  <span v-for="f in v.trovati" :key="f" class="block"><Icon name="alert-triangle" :size="14" /> {{ f }}</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import PageHeader from '../components/ui/PageHeader.vue'
import SummaryStrip from '../components/ui/SummaryStrip.vue'
import StatusPill, { type StatusTone } from '../components/ui/StatusPill.vue'
import Icon from '../components/ui/Icon.vue'
import nodesService, { type DiagnosiVm, type SanoidSyncoidStatusResponse } from '../services/nodes'
import { useAuthStore } from '../stores/auth'
import { useToast, errorMessage } from '../stores/toast'
import { useI18n } from 'vue-i18n'

const { t } = useI18n()

const authStore = useAuthStore()
const toast = useToast()

const toolStatus = ref<SanoidSyncoidStatusResponse | null>(null)
const toolsLoading = ref(false)
const bulkUpdating = ref(false)
const updatingNodeId = ref<number | null>(null)

onMounted(() => loadToolStatus(false))

const loadToolStatus = async (refresh = false) => {
  toolsLoading.value = true
  try {
    const res = await nodesService.getSanoidSyncoidStatus(refresh)
    toolStatus.value = res.data
  } catch (e) {
    toast.error(t('sanoid.erroreVerifica'), errorMessage(e))
  } finally {
    toolsLoading.value = false
  }
}

// --- Controllo degli snapshot: sola lettura, un nodo alla volta ---
const controllo = ref(false)
const diagnosiRighe = ref<{ icona: string; testo: string }[]>([])
const diagnosiVm = ref<{ nodo: string; vmid: number; nome: string; trovati: string[] }[]>([])

const trovatiDi = (v: DiagnosiVm): string[] => [
  ...(v.voci_senza_disco.length ? [t('sanoid.dVoci', { elenco: v.voci_senza_disco.map(x => x.snapshot).join(', ') })] : []),
  ...(v.ritorno_bloccato.length ? [t('sanoid.dBloccato', { elenco: v.ritorno_bloccato.map(x => x.snapshot).join(', ') })] : []),
  ...(v.doppia_conservazione ? [t('sanoid.dDoppia')] : []),
  ...(v.regola_a_zero ? [t('sanoid.dZero')] : []),
  ...(v.dischi_senza_regola ? [t('sanoid.dFuori', { n: v.dischi_senza_regola })] : []),
]

const controllaSnapshot = async () => {
  controllo.value = true
  diagnosiRighe.value = []
  diagnosiVm.value = []
  for (const nodo of toolStatus.value?.nodes || []) {
    if (nodo.status === 'skipped') continue
    try {
      const { data } = await nodesService.diagnosiSnapshot(nodo.node_id)
      if (!data.vm.length) diagnosiRighe.value.push({ icona: 'check', testo: t('sanoid.dPulito', { nodo: nodo.node_name, n: data.vm_lette }) })
      diagnosiVm.value.push(...data.vm.map(v => ({ nodo: nodo.node_name, vmid: v.vmid, nome: v.nome, trovati: trovatiDi(v) })))
    } catch (e) {
      diagnosiRighe.value.push({ icona: 'alert-triangle', testo: t('sanoid.dErrore', { nodo: nodo.node_name, motivo: errorMessage(e) }) })
    }
  }
  controllo.value = false
}

const formatToolVersion = (installed: boolean, version: string | null) => {
  if (!installed) return '—'
  return version || 'installato'
}

const formatUpstreamTime = (iso: string) => {
  if (!iso) return ''
  try {
    return new Date(iso).toLocaleString('it-IT', { dateStyle: 'short', timeStyle: 'short' })
  } catch {
    return ''
  }
}

const toolStatusTone = (status: string): StatusTone => {
  switch (status) {
    case 'ok': return 'success'
    case 'outdated': return 'warning'
    case 'missing': return 'danger'
    case 'error': return 'danger'
    default: return 'neutral'
  }
}

const toolStatusLabel = (status: string) => {
  const labels: Record<string, string> = {
    ok: t('sanoid.sOk'),
    outdated: t('sanoid.sOutdated'),
    missing: t('sanoid.sMissing'),
    offline: t('sanoid.offline'),
    error: t('comune.errore'),
    skipped: 'N/A',
  }
  return labels[status] || status
}

const updateNodeTools = async (nodeId: number) => {
  updatingNodeId.value = nodeId
  toast.info(t('sanoid.inCorso'), t('sanoid.minuti'))
  try {
    const res = await nodesService.updateSanoid(nodeId)
    const v = res.data.sanoid_version || res.data.target_version
    toast.success(v ? t('sanoid.aggiornatoA', { v }) : t('sanoid.fatto'))
    await loadToolStatus(true)
  } catch (e) {
    toast.error(t('sanoid.erroreAgg'), errorMessage(e))
  } finally {
    updatingNodeId.value = null
  }
}

const updateAllOutdated = async () => {
  const n = (toolStatus.value?.summary.outdated || 0) + (toolStatus.value?.summary.missing || 0)
  if (!n) return
  bulkUpdating.value = true
  toast.info(t('sanoid.tuttiAvviato'), t('sanoid.diversiMinuti'))
  try {
    const res = await nodesService.updateOutdatedSanoidSyncoid()
    const ok = res.data.updated
    const failed = res.data.results.filter(r => !r.success)
    if (ok > 0) {
      toast.success(t('sanoid.nAggiornati', { n: ok }))
    }
    if (failed.length) {
      toast.error(t('sanoid.nFalliti', { n: failed.length }), failed.map(f => f.node_name).join(', '))
    }
    if (!ok && !failed.length) {
      toast.warning(t('sanoid.niente'))
    }
    await loadToolStatus(true)
  } catch (e) {
    toast.error(t('sanoid.erroreTutti'), errorMessage(e))
  } finally {
    bulkUpdating.value = false
  }
}
</script>

<style scoped>
.upstream-card .card-body {
  padding: 1rem 1.25rem;
}

.upstream-info {
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
}

.label {
  color: var(--text-secondary);
  margin-right: 0.5rem;
}

.version-link {
  font-weight: 600;
  font-size: 1.1rem;
}

.summary-grid {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 0.75rem;
  margin-bottom: 1rem;
}

.summary-card {
  background: var(--bg-card);
  border: 1px solid var(--border-color);
  border-radius: 8px;
  padding: 0.75rem 1rem;
  display: flex;
  flex-direction: column;
  align-items: center;
}

.summary-card .num {
  font-size: 1.5rem;
  font-weight: 700;
}

.summary-card .lbl {
  font-size: var(--t-small);
  color: var(--text-secondary);
}

.summary-card.ok .num { color: var(--color-info-fg); }
.summary-card.warn .num { color: var(--color-warning-fg); }
.summary-card.danger .num { color: var(--color-danger-fg); }
.summary-card.muted .num { color: var(--text-secondary); }

.loading-msg {
  color: var(--text-secondary);
}

.error-msg {
  color: var(--color-danger-fg);
}

.text-xs { font-size: var(--t-small); }
.block { display: block; margin-top: 0.25rem; }

@media (max-width: 768px) {
  .summary-grid {
    grid-template-columns: repeat(2, 1fr);
  }
}
</style>
