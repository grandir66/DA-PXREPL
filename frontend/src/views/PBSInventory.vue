<template>
  <div class="pbs-inventory-page">
    <PageHeader
      :title="t('pbsInv.titolo')"
      :subtitle="t('pbsInv.sottotitolo')"
      icon="database"
    />

    <div class="info-banner mb-6">
      <div class="icon"><Icon name="box" :size="20" /></div>
      <div class="content">
        <strong>{{ t('pbsInv.esplora') }}</strong>
        <p>
          {{ t('pbsInv.esploraNota') }}
        </p>
      </div>
    </div>

    <div class="card mb-6">
      <div class="card-body filters-grid">
        <div class="form-group">
          <label>{{ t('pbs.nodoPbs') }}</label>
          <select v-model.number="filters.pbsNodeId" class="form-input" @change="onPbsChange">
            <option :value="null" disabled>{{ t('pbs.selPbs') }}</option>
            <option v-for="n in pbsNodes" :key="n.id" :value="n.id">
              {{ n.name }} ({{ n.hostname }})
            </option>
          </select>
        </div>
        <div class="form-group">
          <label>{{ t('pbsInv.datastore') }}</label>
          <input
            v-model="filters.datastore"
            class="form-input"
            :placeholder="selectedPbs?.pbs_datastore || 'datastore1'"
          />
        </div>
        <div class="form-group">
          <label>{{ t('pbs.nodoPve') }}</label>
          <select v-model.number="filters.pveNodeId" class="form-input">
            <option :value="null">{{ t('pbs.auto') }}</option>
            <option v-for="n in pveNodes" :key="n.id" :value="n.id">
              {{ n.name }}
            </option>
          </select>
        </div>
        <div class="form-group">
          <label>{{ t('pbs.storagePbs') }}</label>
          <input v-model="filters.pbsStorage" class="form-input" :placeholder="t('pbs.segnStorage')" />
        </div>
        <div class="form-group">
          <label>{{ t('pbs.filtraVmid') }}</label>
          <input
            v-model.number="filters.vmId"
            type="number"
            min="100"
            class="form-input"
            :placeholder="t('pbs.tutte')"
          />
        </div>
        <div class="form-group filter-actions">
          <label>&nbsp;</label>
          <button class="btn btn-primary" :disabled="!filters.pbsNodeId || loading" @click="loadBackups">
            {{ loading ? t('comune.caricamento') : t('pbs.aggiornaElenco') }}
          </button>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-header flex justify-between items-center">
        <h3>
          {{ t('pbs.trovati') }}
          <span v-if="datastoreLabel" class="text-secondary text-sm font-normal">
            — datastore {{ datastoreLabel }}
          </span>
        </h3>
        <span class="badge badge-purple">
          {{ t('pbs.vmDate', { vm: filteredVmSummaries.length, date: totalVersions }) }}
        </span>
      </div>

      <div class="card-body">
        <div v-if="!filters.pbsNodeId" class="empty-state">
          {{ t('pbsInv.selNodo') }}
        </div>
        <div v-else-if="loading" class="empty-state">{{ t('pbsInv.carico') }}</div>
        <div v-else-if="error" class="alert alert-danger">{{ error }}</div>
        <div v-else-if="vmSummaries.length === 0" class="empty-state">
          {{ t('pbsInv.nessuno') }}
        </div>
        <template v-else>
          <div class="mb-4">
            <input
              v-model="search"
              class="form-input"
              :placeholder="t('pbsInv.cerca')"
            />
          </div>

          <div v-if="filteredVmSummaries.length === 0" class="empty-state">
            {{ t('pbsInv.nessunaCorr') }}
          </div>

          <div v-else class="vm-groups">
            <section
              v-for="group in filteredVmSummaries"
              :key="group.vmid"
              class="vm-group"
              :class="{ expanded: isVmExpanded(group.vmid) }"
            >
              <button
                type="button"
                class="vm-group-head"
                :aria-expanded="isVmExpanded(group.vmid)"
                @click="toggleVm(group)"
              >
                <span class="vm-group-chevron" aria-hidden="true">
                  {{ isVmExpanded(group.vmid) ? '▾' : '▸' }}
                </span>
                <div class="vm-group-summary">
                  <div class="vm-group-title">{{ group.vm_name }}</div>
                  <div class="vm-group-meta">
                    {{ group.vm_type === 'lxc' ? 'LXC' : 'QEMU' }}
                    · VMID {{ group.vmid }}
                    · {{ group.backup_count }} backup
                  </div>
                </div>
                <div v-if="!isVmExpanded(group.vmid)" class="vm-group-latest">
                  <span class="text-secondary text-sm">{{ t('pbs.ultimo') }}</span>
                  <span class="date-label">{{ formatBackupTime(group.latest_backup_time) }}</span>
                </div>
              </button>

              <div v-if="isVmExpanded(group.vmid)" class="date-chain-wrap">
                <div v-if="isVmLoading(group.vmid)" class="date-chain-loading">
                  {{ t('pbsInv.caricoDate') }}
                </div>
                <div v-else-if="vmVersionsError(group.vmid)" class="date-chain-error">
                  {{ vmVersionsError(group.vmid) }}
                </div>
                <ol v-else class="date-chain">
                  <li
                    v-for="(ver, idx) in getVmVersions(group.vmid)"
                    :key="backupKey(ver)"
                    class="date-chain-item"
                    :class="{ latest: idx === 0 }"
                  >
                    <div class="date-chain-when">
                      <span class="date-label">{{ formatBackupTime(ver.backup_time) }}</span>
                      <span v-if="idx === 0" class="badge badge-success badge-xs">{{ t('pbs.piuRecente') }}</span>
                    </div>
                    <div class="date-chain-size">{{ formatSize(ver.size) }}</div>
                    <button class="btn btn-xs btn-primary" @click="openRestore(ver)">
                      {{ t('pbs.ripristina') }}
                    </button>
                  </li>
                </ol>
              </div>
            </section>
          </div>
        </template>
      </div>
    </div>

    <ModalDialog
      v-model:visible="restoreVisible"
      :title="t('pbs.titoloRipristino', { nome: restoreBackup?.vm_name || restoreBackup?.vmid || '' })"
      width="720px"
    >
      <div v-if="restoreBackup" class="restore-form space-y-4">
        <div class="p-3 bg-dark-soft rounded text-sm">
          <div><strong>{{ t('pbsInv.dataBackup') }}</strong> {{ formatBackupTime(restoreBackup.backup_time) }}</div>
          <div class="text-xs text-secondary break-all mt-1">{{ backupId(restoreBackup) }}</div>
        </div>

        <div class="form-group">
          <label>{{ t('pbs.nodoDest') }}</label>
          <select v-model.number="restoreForm.destNodeId" class="form-input" @change="loadStorages">
            <option :value="null" disabled>{{ t('pbsInv.selNodoDest') }}</option>
            <option v-for="n in pveNodes" :key="n.id" :value="n.id">{{ n.name }}</option>
          </select>
        </div>

        <div class="grid-2 gap-4">
          <div class="form-group">
            <label>{{ t('pbs.vmidDest') }}</label>
            <input
              v-model.number="restoreForm.destVmid"
              type="number"
              min="100"
              class="form-input"
              :placeholder="String(restoreBackup.vmid || '')"
            />
          </div>
          <div class="form-group">
            <label>{{ t('pbsInv.storageDest') }}</label>
            <select v-model="restoreForm.destStorage" class="form-input">
              <option value="">{{ t('pbsInv.defaultNodo') }}</option>
              <option v-for="s in targetStorages" :key="s.name" :value="s.name">
                {{ s.name }} ({{ s.type }})
              </option>
            </select>
          </div>
        </div>

        <div class="alert alert-warning text-sm">
          {{ t('pbsInv.sovrascrive') }}
        </div>
      </div>

      <template #footer>
        <button class="btn btn-secondary" @click="restoreVisible = false">{{ t('comune.annulla') }}</button>
        <button
          class="btn btn-primary"
          :disabled="restoring || !restoreForm.destNodeId"
          @click="executeRestore"
        >
          {{ restoring ? t('pbs.ripristinoInCorso') : t('pbs.avviaRipristino') }}
        </button>
      </template>
    </ModalDialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import PageHeader from '../components/ui/PageHeader.vue'
import Icon from '../components/ui/Icon.vue'
import ModalDialog from '../components/ModalDialog.vue'
import nodesService, { type Node, type NodeStorage } from '../services/nodes'
import pbsInventoryService, {
  type PBSBackupEntry,
  type PBSVmSummary,
} from '../services/pbsInventory'
import { useToast, errorMessage } from '../stores/toast'
import { confirmDangerous } from '../stores/confirm'
import { useI18n } from 'vue-i18n'

const { t } = useI18n()

const toast = useToast()

const pbsNodes = ref<Node[]>([])
const pveNodes = ref<Node[]>([])
const vmSummaries = ref<PBSVmSummary[]>([])
const vmVersions = ref<Record<number, PBSBackupEntry[]>>({})
const vmVersionsErrors = ref<Record<number, string>>({})
const loadingVmids = ref<Set<number>>(new Set())
const totalVersions = ref(0)
const datastoreLabel = ref('')
const loading = ref(false)
const error = ref('')
const search = ref('')
const expandedVmids = ref<Set<number>>(new Set())

const filters = reactive({
  pbsNodeId: null as number | null,
  datastore: '',
  pveNodeId: null as number | null,
  pbsStorage: '',
  vmId: null as number | null,
})

const restoreVisible = ref(false)
const restoreBackup = ref<PBSBackupEntry | null>(null)
const restoring = ref(false)
const targetStorages = ref<NodeStorage[]>([])
const restoreForm = reactive({
  destNodeId: null as number | null,
  destVmid: null as number | null,
  destStorage: '',
})

const selectedPbs = computed(() =>
  pbsNodes.value.find(n => n.id === filters.pbsNodeId) ?? null
)

const filteredVmSummaries = computed(() => {
  const q = search.value.trim().toLowerCase()
  if (!q) return vmSummaries.value
  return vmSummaries.value.filter(v => {
    const name = (v.vm_name || '').toLowerCase()
    const vmid = String(v.vmid ?? '')
    return name.includes(q) || vmid.includes(q)
  })
})

/** Dopo il caricamento vale il datastore dell'elenco mostrato, non il campo, che può essere cambiato. */
function inventoryParams(forceRefresh = false, datastore = filters.datastore.trim()): Record<string, string | number | boolean> {
  const params: Record<string, string | number | boolean> = {}
  if (datastore) params.datastore = datastore
  if (filters.pveNodeId) params.pve_node_id = filters.pveNodeId
  if (filters.pbsStorage.trim()) params.pbs_storage = filters.pbsStorage.trim()
  if (filters.vmId) params.vm_id = filters.vmId
  if (forceRefresh) params.force_refresh = true
  return params
}

onMounted(async () => {
  await loadNodes()
  if (pbsNodes.value.length === 1) {
    filters.pbsNodeId = pbsNodes.value[0]!.id
    if (pbsNodes.value[0]!.pbs_datastore) {
      filters.datastore = pbsNodes.value[0]!.pbs_datastore
    }
    await loadBackups()
  }
})

async function loadNodes() {
  try {
    const res = await nodesService.getNodes()
    const all = res.data || []
    pbsNodes.value = all.filter(n => n.node_type === 'pbs')
    pveNodes.value = all.filter(n => n.node_type !== 'pbs')
  } catch (e) {
    toast.error(t('pbsInv.erroreNodi'), errorMessage(e))
  }
}

function onPbsChange() {
  const pbs = selectedPbs.value
  if (pbs?.pbs_datastore && !filters.datastore) {
    filters.datastore = pbs.pbs_datastore
  }
  vmSummaries.value = []
  vmVersions.value = {}
  vmVersionsErrors.value = {}
  expandedVmids.value = new Set()
  totalVersions.value = 0
  error.value = ''
}

function isVmExpanded(vmid: number): boolean {
  return expandedVmids.value.has(vmid)
}

function isVmLoading(vmid: number): boolean {
  return loadingVmids.value.has(vmid)
}

function getVmVersions(vmid: number): PBSBackupEntry[] {
  return vmVersions.value[vmid] || []
}

function vmVersionsError(vmid: number): string {
  return vmVersionsErrors.value[vmid] || ''
}

async function toggleVm(group: PBSVmSummary) {
  const vmid = group.vmid
  const next = new Set(expandedVmids.value)
  if (next.has(vmid)) {
    next.delete(vmid)
    expandedVmids.value = next
    return
  }
  next.add(vmid)
  expandedVmids.value = next
  if (!vmVersions.value[vmid] && !loadingVmids.value.has(vmid)) {
    await loadVmVersions(vmid)
  }
}

async function loadVmVersions(vmid: number) {
  if (!filters.pbsNodeId) return
  const loading = new Set(loadingVmids.value)
  loading.add(vmid)
  loadingVmids.value = loading
  delete vmVersionsErrors.value[vmid]
  vmVersionsErrors.value = { ...vmVersionsErrors.value }

  try {
    const res = await pbsInventoryService.listVmVersions(
      filters.pbsNodeId,
      vmid,
      inventoryParams(false, datastoreLabel.value),
    )
    vmVersions.value = { ...vmVersions.value, [vmid]: (res.data.versions || []).map(v => ({ ...v, datastore: res.data.datastore })) }
  } catch (e) {
    vmVersionsErrors.value = {
      ...vmVersionsErrors.value,
      [vmid]: errorMessage(e),
    }
  } finally {
    const done = new Set(loadingVmids.value)
    done.delete(vmid)
    loadingVmids.value = done
  }
}

async function loadBackups() {
  if (!filters.pbsNodeId) return
  loading.value = true
  error.value = ''
  try {
    const res = await pbsInventoryService.listVmSummaries(
      filters.pbsNodeId,
      inventoryParams(true),
    )
    vmSummaries.value = res.data.vms || []
    totalVersions.value = res.data.total_versions || 0
    datastoreLabel.value = res.data.datastore || filters.datastore || ''
    vmVersions.value = {}
    vmVersionsErrors.value = {}
    expandedVmids.value = new Set()
  } catch (e) {
    error.value = errorMessage(e)
    vmSummaries.value = []
    totalVersions.value = 0
  } finally {
    loading.value = false
  }
}

function backupId(b: PBSBackupEntry): string {
  return b.restore_path || b.backup_id || b['backup-id'] || b.volid || ''
}

function backupKey(b: PBSBackupEntry): string {
  return `${backupId(b)}-${b.backup_time || 0}`
}

function formatBackupTime(ts?: number): string {
  if (!ts) return '—'
  const ms = ts > 1e12 ? ts : ts * 1000
  return new Date(ms).toLocaleString()
}

function formatSize(bytes?: number): string {
  if (!bytes) return '—'
  const k = 1024
  const sizes = ['B', 'KB', 'MB', 'GB', 'TB']
  const i = Math.floor(Math.log(bytes) / Math.log(k))
  return `${parseFloat((bytes / Math.pow(k, i)).toFixed(1))} ${sizes[i]}`
}

function openRestore(bak: PBSBackupEntry) {
  restoreBackup.value = bak
  restoreForm.destNodeId = pveNodes.value[0]?.id ?? null
  restoreForm.destVmid = bak.vmid ?? null
  restoreForm.destStorage = ''
  restoreVisible.value = true
  if (restoreForm.destNodeId) loadStorages()
}

async function loadStorages() {
  if (!restoreForm.destNodeId) {
    targetStorages.value = []
    return
  }
  try {
    const res = await nodesService.getStorages(restoreForm.destNodeId)
    targetStorages.value = res.data?.storages || []
  } catch {
    targetStorages.value = []
  }
}

async function executeRestore() {
  if (!restoreBackup.value || !filters.pbsNodeId || !restoreForm.destNodeId) return
  const bid = backupId(restoreBackup.value)
  if (!bid) {
    toast.error(t('pbs.idMancante'))
    return
  }
  const when = formatBackupTime(restoreBackup.value.backup_time)
  if (!await confirmDangerous(
    t('pbs.confRipristinoDel', { nome: restoreBackup.value.vm_name || bid, quando: when })
  )) return

  restoring.value = true
  try {
    await pbsInventoryService.directRestore({
      pbs_node_id: filters.pbsNodeId,
      backup_id: bid,
      datastore: restoreBackup.value.datastore,
      dest_node_id: restoreForm.destNodeId,
      dest_vmid: restoreForm.destVmid || restoreBackup.value.vmid || undefined,
      dest_storage: restoreForm.destStorage || undefined,
      vm_type: (restoreBackup.value.vm_type === 'lxc' ? 'lxc' : 'qemu'),
    })
    toast.success(t('pbs.ripristinoFatto'))
    restoreVisible.value = false
  } catch (e) {
    toast.error(t('pbs.ripristinoFallito'), errorMessage(e))
  } finally {
    restoring.value = false
  }
}
</script>

<style scoped>
.filters-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  gap: 1rem;
  align-items: end;
}

.filter-actions .btn {
  width: 100%;
}

.vm-groups {
  display: flex;
  flex-direction: column;
  gap: 1.25rem;
}

.vm-group {
  border: 1px solid var(--border-color, rgba(255, 255, 255, 0.08));
  border-radius: 8px;
  overflow: hidden;
}

.vm-group-head {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  width: 100%;
  padding: 0.75rem 1rem;
  background: var(--color-bg-element);
  border: none;
  border-bottom: 1px solid var(--border-color, rgba(255, 255, 255, 0.06));
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
  user-select: none;
}

.vm-group-head:hover {
  background: var(--color-bg-element);
}

.vm-group.expanded .vm-group-head {
  border-bottom-color: var(--border-color, rgba(255, 255, 255, 0.06));
}

.vm-group:not(.expanded) .vm-group-head {
  border-bottom: none;
}

.vm-group-chevron {
  flex: 0 0 1rem;
  font-size: 0.85rem;
  color: var(--text-secondary, #9ca3af);
}

.vm-group-summary {
  flex: 1;
  min-width: 0;
}

.vm-group-latest {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  flex-shrink: 0;
}

.vm-group-title {
  font-weight: 600;
  font-size: 1rem;
}

.vm-group-meta {
  font-size: var(--t-small);
  color: var(--text-secondary, #9ca3af);
  margin-top: 0.15rem;
}

.date-chain-wrap {
  min-height: 0;
}

.date-chain-loading,
.date-chain-error {
  padding: 0.75rem 1rem;
  font-size: 0.85rem;
  color: var(--text-secondary, #9ca3af);
}

.date-chain-error {
  color: var(--color-danger-fg, #f87171);
}

.date-chain {
  list-style: none;
  margin: 0;
  padding: 0;
}

.date-chain-item {
  display: grid;
  grid-template-columns: 1fr auto auto;
  gap: 1rem;
  align-items: center;
  padding: 0.55rem 1rem;
  border-bottom: 1px solid var(--border-color, rgba(255, 255, 255, 0.04));
}

.date-chain-item:last-child {
  border-bottom: none;
}

.date-chain-item.latest {
  background: var(--color-success-dim);
}

.date-chain-when {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  flex-wrap: wrap;
}

.date-label {
  font-variant-numeric: tabular-nums;
}

.date-chain-size {
  font-size: 0.85rem;
  color: var(--text-secondary, #9ca3af);
  white-space: nowrap;
}

.badge-xs {
  font-size: var(--t-small);
  padding: 0.1rem 0.35rem;
}

.restore-form .grid-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 1rem;
}

@media (max-width: 640px) {
  .date-chain-item {
    grid-template-columns: 1fr;
    gap: 0.35rem;
  }

  .restore-form .grid-2 {
    grid-template-columns: 1fr;
  }
}
</style>
