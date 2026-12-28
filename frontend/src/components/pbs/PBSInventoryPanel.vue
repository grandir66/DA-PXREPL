<template>
  <div class="pbs-inv-panel">
    <div v-if="!integrato" class="info-banner mb-6">
      <div class="icon"><Icon name="box" :size="20" /></div>
      <div class="content">
        <strong>{{ t('pbsInv.pTitolo') }}</strong>
        <p>
          <i18n-t keypath="pbsInv.pNota" tag="span"><template #link><router-link :to="{ name: 'replication', query: { tab: 'recovery_pbs' } }">{{ t('pbs.linkRepliche') }}</router-link></template></i18n-t>
        </p>
      </div>
    </div>

    <div class="card mb-6">
      <div class="card-body filters-grid">
        <div v-if="!integrato" class="form-group">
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
            <option v-for="n in pveNodes" :key="n.id" :value="n.id">{{ n.name }}</option>
          </select>
        </div>
        <div class="form-group">
          <label>{{ t('pbs.storagePbs') }}</label>
          <input v-model="filters.pbsStorage" class="form-input" :placeholder="t('pbs.segnStorage')" />
        </div>
        <div class="form-group">
          <label>{{ t('pbs.filtraVmid') }}</label>
          <input v-model.number="filters.vmId" type="number" min="100" class="form-input" :placeholder="t('pbs.tutte')" />
        </div>
        <div class="form-group filter-actions">
          <label>&nbsp;</label>
          <button class="btn btn-primary" :disabled="!filters.pbsNodeId || loading" @click="loadBackups()">
            {{ loading ? t('comune.caricamento') : t('pbs.aggiornaElenco') }}
          </button>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-header flex justify-between items-center">
        <h3>
          {{ t('pbs.trovati') }}
          <span v-if="datastoreLabel" class="text-secondary text-sm font-normal"> — {{ datastoreLabel }}</span>
        </h3>
        <span class="badge badge-purple">{{ t('pbs.vmDate', { vm: filteredVmSummaries.length, date: totalVersions }) }}</span>
      </div>
      <div class="card-body">
        <p v-if="lettoIl" class="text-secondary text-sm">
          {{ t('pbs.elencoDelle', { quando: formatBackupTime(lettoIl) }) }}
          <strong v-if="inAggiornamento"> ↻ {{ t('pbs.staRileggendo') }}</strong>
        </p>
        <div v-if="!filters.pbsNodeId" class="empty-state">{{ t('pbsInv.pSelNodo') }}</div>
        <div v-else-if="loading" class="empty-state">{{ t('comune.caricamento') }}</div>
        <div v-else-if="error" class="alert alert-danger">{{ error }}</div>
        <div v-else-if="vmSummaries.length === 0 && hosts.length === 0" class="empty-state">{{ t('pbsInv.pNessuno') }}</div>
        <template v-else>
          <div class="mb-4">
            <input v-model="search" class="form-input" :placeholder="t('pbsInv.pCerca')" />
          </div>
          <div v-if="filteredVmSummaries.length === 0 && filteredHosts.length === 0" class="empty-state">{{ t('pbsInv.pNessunaCorr') }}</div>
          <div v-else class="vm-groups">
            <section
              v-for="group in filteredVmSummaries"
              :key="group.vmid"
              class="vm-group"
              :class="{ expanded: isVmExpanded(group.vmid) }"
            >
              <button type="button" class="vm-group-head" @click="toggleVm(group)">
                <span class="vm-group-chevron">{{ isVmExpanded(group.vmid) ? '▾' : '▸' }}</span>
                <div class="vm-group-summary">
                  <div class="vm-group-title">{{ group.vm_name }}</div>
                  <div class="vm-group-meta">
                    {{ group.vm_type === 'lxc' ? 'LXC' : 'QEMU' }} · VMID {{ group.vmid }} · {{ t('pbsInv.nBackup', { n: group.backup_count }) }}
                  </div>
                </div>
                <div v-if="statoVm[group.vmid]" class="vm-group-stato">
                  <StatusPill v-if="statoVm[group.vmid]!.backup" v-bind="pill(t('pbsStato.ultimoBackup'), statoVm[group.vmid]!.backup!.esito)" />
                  <StatusPill v-if="statoVm[group.vmid]!.verify" v-bind="pill(t('pbsStato.ultimoVerify'), statoVm[group.vmid]!.verify!.esito)" />
                  <span v-if="integrato" class="btn btn-xs btn-secondary" role="button" @click.stop="emit('task-vm', group.vmid, group.vm_name)">{{ t('pbsStato.vediTask') }}</span>
                </div>
                <div v-if="!isVmExpanded(group.vmid)" class="vm-group-latest">
                  <span class="text-secondary text-sm">{{ t('pbs.ultimo') }}</span>
                  <span>{{ formatBackupTime(group.latest_backup_time) }}</span>
                </div>
              </button>
              <div v-if="isVmExpanded(group.vmid)" class="date-chain-wrap">
                <div v-if="isVmLoading(group.vmid)" class="date-chain-loading">{{ t('comune.caricamento') }}</div>
                <div v-else-if="vmVersionsError(group.vmid)" class="date-chain-error">{{ vmVersionsError(group.vmid) }}</div>
                <ol v-else class="date-chain">
                  <li
                    v-for="(ver, idx) in getVmVersions(group.vmid)"
                    :key="backupKey(ver)"
                    class="date-chain-item"
                    :class="{ latest: idx === 0 }"
                  >
                    <div class="date-chain-when">
                      <span>{{ formatBackupTime(ver.backup_time) }}</span>
                      <span v-if="idx === 0" class="badge badge-success badge-xs">{{ t('pbs.piuRecente') }}</span>
                    </div>
                    <div class="date-chain-size">{{ formatSize(ver.size) }}</div>
                    <button class="btn btn-xs btn-primary" @click="openRestore(ver)">{{ t('pbs.ripristina') }}</button>
                  </li>
                </ol>
              </div>
            </section>
          </div>
          <section v-if="filteredHosts.length" class="host-sez">
            <h4>{{ t('pbsInv.hostTitolo') }}</h4>
            <p class="text-secondary text-sm">{{ t('pbsInv.hostNota') }}</p>
            <table class="data-table">
              <thead>
                <tr>
                  <th>{{ t('comune.nome') }}</th>
                  <th>{{ t('comune.tipo') }}</th>
                  <th>{{ t('pbs.ultimo') }}</th>
                  <th>{{ t('pbsInv.hostDimensione') }}</th>
                  <th>{{ t('pbsInv.hostVersioni') }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="h in filteredHosts" :key="h.host_id">
                  <td>{{ h.host_id }}</td>
                  <td><span class="badge badge-outline">{{ t('pbsInv.hostEtichetta') }}</span></td>
                  <td>{{ formatBackupTime(h.latest_backup_time) }}</td>
                  <td>{{ formatSize(h.latest_size) }}</td>
                  <td>{{ h.backup_count }}</td>
                </tr>
              </tbody>
            </table>
          </section>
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
          <div><strong>{{ t('pbsInv.pData') }}</strong> {{ formatBackupTime(restoreBackup.backup_time) }}</div>
        </div>
        <div class="form-group">
          <label>{{ t('pbs.nodoDest') }}</label>
          <select v-model.number="restoreForm.destNodeId" class="form-input" @change="loadStorages">
            <option :value="null" disabled>{{ t('comune.seleziona') }}</option>
            <option v-for="n in pveNodes" :key="n.id" :value="n.id">{{ n.name }}</option>
          </select>
        </div>
        <div class="grid-2 gap-4">
          <div class="form-group">
            <label>{{ t('pbs.vmidDest') }}</label>
            <input v-model.number="restoreForm.destVmid" type="number" min="100" class="form-input" />
          </div>
          <div class="form-group">
            <label>{{ t('pbsInv.pStorage') }}</label>
            <select v-model="restoreForm.destStorage" class="form-input">
              <option value="">{{ t('pbsInv.pDefault') }}</option>
              <option v-for="s in targetStorages" :key="s.name" :value="s.name">
                {{ s.name }} ({{ s.type }})
              </option>
            </select>
          </div>
        </div>
      </div>
      <template #footer>
        <button class="btn btn-secondary" @click="restoreVisible = false">{{ t('comune.annulla') }}</button>
        <button class="btn btn-primary" :disabled="restoring || !restoreForm.destNodeId" @click="executeRestore">
          {{ restoring ? t('pbs.ripristinoInCorso') : t('pbs.avviaRipristino') }}
        </button>
      </template>
    </ModalDialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import StatusPill, { type StatusTone } from '../ui/StatusPill.vue'
import pbsStato, { type EsitoTask } from '../../services/pbsStato'
import Icon from '../ui/Icon.vue'
import ModalDialog from '../ModalDialog.vue'
import nodesService, { type Node, type NodeStorage } from '../../services/nodes'
import pbsInventoryService, { type PBSBackupEntry, type PBSHostSummary, type PBSVmSummary } from '../../services/pbsInventory'
import { useToast, errorMessage } from '../../stores/toast'
import { confirmDangerous } from '../../stores/confirm'
import { useI18n } from 'vue-i18n'

const { t } = useI18n()

// Dentro la pagina unica «Stato e ripristino» il nodo lo sceglie la pagina, non questo pannello.
const props = withDefaults(defineProps<{ integrato?: boolean; nodoId?: number | null }>(), { integrato: false, nodoId: null })
const emit = defineEmits<{ (e: 'task-vm', vmid: number, nome: string): void }>()
type StatoVm = Record<number, { backup?: { esito: EsitoTask }; verify?: { esito: EsitoTask } }>
const statoVm = ref<StatoVm>({})

function pill(etichetta: string, e: EsitoTask): { label: string; tone: StatusTone; icon: string; dot: boolean } {
  const m: Record<EsitoTask, [StatusTone, string]> = {
    success: ['success', 'check'], warning: ['warning', 'alert-triangle'], failed: ['danger', 'x'], running: ['info', 'circle'],
  }
  return { label: `${etichetta}: ${t(`pbsStato.esito.${e}`)}`, tone: m[e][0], icon: m[e][1], dot: false }
}

async function loadStatoVm() {
  statoVm.value = {}
  if (!filters.pbsNodeId) return
  try { statoVm.value = (await pbsStato.vmStato(filters.pbsNodeId)).data } catch { /* senza lettura dai PBS resta vuoto */ }
}

const toast = useToast()
const pbsNodes = ref<Node[]>([])
const pveNodes = ref<Node[]>([])
const vmSummaries = ref<PBSVmSummary[]>([])
const hosts = ref<PBSHostSummary[]>([])
const vmVersions = ref<Record<number, PBSBackupEntry[]>>({})
const vmVersionsErrors = ref<Record<number, string>>({})
const loadingVmids = ref<Set<number>>(new Set())
const totalVersions = ref(0)
const datastoreLabel = ref('')
const lettoIl = ref<number | null>(null)
const inAggiornamento = ref(false)
let ritenta: ReturnType<typeof setTimeout> | null = null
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

const selectedPbs = computed(() => pbsNodes.value.find(n => n.id === filters.pbsNodeId) ?? null)

const filteredVmSummaries = computed(() => {
  const q = search.value.trim().toLowerCase()
  if (!q) return vmSummaries.value
  return vmSummaries.value.filter(v => {
    return (v.vm_name || '').toLowerCase().includes(q) || String(v.vmid ?? '').includes(q)
  })
})

const filteredHosts = computed(() => {
  const q = search.value.trim().toLowerCase()
  return q ? hosts.value.filter(h => h.host_id.toLowerCase().includes(q)) : hosts.value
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

async function usaNodo(id: number | null) {
  filters.pbsNodeId = id
  filters.datastore = ''
  onPbsChange()
  if (id) await loadBackups()
}
watch(() => props.nodoId, (id) => { if (props.integrato) usaNodo(id ?? null) })

onMounted(async () => {
  await loadNodes()
  if (props.integrato) {
    if (props.nodoId) await usaNodo(props.nodoId)
    return
  }
  if (pbsNodes.value.length === 1) {
    filters.pbsNodeId = pbsNodes.value[0]!.id
    if (pbsNodes.value[0]!.pbs_datastore) filters.datastore = pbsNodes.value[0]!.pbs_datastore
    await loadBackups()
  }
})

async function loadNodes() {
  const res = await nodesService.getNodes()
  const all = res.data || []
  pbsNodes.value = all.filter(n => n.node_type === 'pbs')
  pveNodes.value = all.filter(n => n.node_type !== 'pbs')
}

function onPbsChange() {
  const pbs = selectedPbs.value
  if (pbs?.pbs_datastore && !filters.datastore) filters.datastore = pbs.pbs_datastore
  vmSummaries.value = []
  hosts.value = []
  vmVersions.value = {}
  expandedVmids.value = new Set()
  totalVersions.value = 0
  error.value = ''
}

function isVmExpanded(vmid: number) { return expandedVmids.value.has(vmid) }
function isVmLoading(vmid: number) { return loadingVmids.value.has(vmid) }
function getVmVersions(vmid: number) { return vmVersions.value[vmid] || [] }
function vmVersionsError(vmid: number) { return vmVersionsErrors.value[vmid] || '' }

async function toggleVm(group: PBSVmSummary) {
  const vmid = group.vmid
  const next = new Set(expandedVmids.value)
  if (next.has(vmid)) { next.delete(vmid); expandedVmids.value = next; return }
  next.add(vmid)
  expandedVmids.value = next
  if (!vmVersions.value[vmid] && !loadingVmids.value.has(vmid)) await loadVmVersions(vmid)
}

async function loadVmVersions(vmid: number) {
  if (!filters.pbsNodeId) return
  const nodo = filters.pbsNodeId
  loadingVmids.value = new Set([...loadingVmids.value, vmid])
  delete vmVersionsErrors.value[vmid]
  try {
    const res = await pbsInventoryService.listVmVersions(filters.pbsNodeId, vmid, inventoryParams(false, datastoreLabel.value))
    if (nodo !== filters.pbsNodeId) return // nel frattempo si è passati a un altro PBS
    vmVersions.value = { ...vmVersions.value, [vmid]: (res.data.versions || []).map(v => ({ ...v, datastore: res.data.datastore })) }
  } catch (e) {
    vmVersionsErrors.value = { ...vmVersionsErrors.value, [vmid]: errorMessage(e) }
  } finally {
    const done = new Set(loadingVmids.value)
    done.delete(vmid)
    loadingVmids.value = done
  }
}

/** Il PBS può metterci minuti: il server dà subito l'ultimo elenco salvato e lo rilegge
 *  dietro le quinte; finché rilegge, si richiede ogni 15 secondi senza toccare la vista. */
async function loadBackups(silenzioso = false) {
  if (!filters.pbsNodeId) return
  if (ritenta) { clearTimeout(ritenta); ritenta = null }
  const nodo = filters.pbsNodeId
  if (!silenzioso) { loading.value = true; error.value = '' }
  try {
    const res = await pbsInventoryService.listVmSummaries(filters.pbsNodeId, silenzioso ? inventoryParams(false, datastoreLabel.value) : inventoryParams(true))
    if (nodo !== filters.pbsNodeId) return
    vmSummaries.value = res.data.vms || []
    hosts.value = res.data.hosts || []
    totalVersions.value = res.data.total_versions || 0
    datastoreLabel.value = res.data.datastore || filters.datastore || ''
    lettoIl.value = res.data.letto_il ?? null
    inAggiornamento.value = !!res.data.in_aggiornamento
    if (!silenzioso) {
      vmVersions.value = {}
      expandedVmids.value = new Set()
      loadStatoVm()
    }
    if (inAggiornamento.value) ritenta = setTimeout(() => loadBackups(true), 15000)
  } catch (e) {
    if (!silenzioso) { error.value = errorMessage(e); vmSummaries.value = []; hosts.value = [] }
  } finally {
    if (!silenzioso) loading.value = false
  }
}
onBeforeUnmount(() => { if (ritenta) clearTimeout(ritenta) })

function backupId(b: PBSBackupEntry) {
  return b.restore_path || b.backup_id || b['backup-id'] || b.volid || ''
}
function backupKey(b: PBSBackupEntry) { return `${backupId(b)}-${b.backup_time || 0}` }

function formatBackupTime(ts?: number) {
  if (!ts) return '—'
  const ms = ts > 1e12 ? ts : ts * 1000
  return new Date(ms).toLocaleString()
}

function formatSize(bytes?: number) {
  if (!bytes) return '—'
  const i = Math.floor(Math.log(bytes) / Math.log(1024))
  const sizes = ['B', 'KB', 'MB', 'GB', 'TB']
  return `${(bytes / 1024 ** i).toFixed(1)} ${sizes[i]}`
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
  if (!restoreForm.destNodeId) { targetStorages.value = []; return }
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
  if (!bid) { toast.error(t('pbs.idMancante')); return }
  if (!await confirmDangerous(t('pbs.confRipristino', { nome: restoreBackup.value.vm_name || bid }))) return
  restoring.value = true
  try {
    const richiesta = {
      pbs_node_id: filters.pbsNodeId,
      backup_id: bid,
      datastore: restoreBackup.value.datastore,
      dest_node_id: restoreForm.destNodeId,
      dest_vmid: restoreForm.destVmid || restoreBackup.value.vmid || undefined,
      dest_storage: restoreForm.destStorage || undefined,
      vm_type: restoreBackup.value.vm_type === 'lxc' ? 'lxc' as const : 'qemu' as const,
    }
    try {
      await pbsInventoryService.directRestore(richiesta)
    } catch (e) {
      // 409 = su quel nodo l'id è già di una macchina: il messaggio la nomina.
      if ((e as { response?: { status?: number } }).response?.status !== 409) throw e
      if (!await confirmDangerous(t('pbs.confSovrascrivi', { motivo: errorMessage(e) }))) return
      await pbsInventoryService.directRestore({ ...richiesta, sovrascrivi: true })
    }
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
.filter-actions .btn { width: 100%; }
.vm-groups { display: flex; flex-direction: column; gap: 1rem; }
.vm-group { border: 1px solid var(--color-border); border-radius: var(--radius-md); overflow: hidden; }
.vm-group-head {
  display: flex; align-items: center; gap: 0.75rem; width: 100%; padding: 0.75rem 1rem;
  background: var(--color-bg-element); border: none; color: inherit; cursor: pointer; text-align: left;
}
.vm-group-chevron { flex: 0 0 1rem; color: var(--color-text-secondary); }
.vm-group-summary { flex: 1; min-width: 0; }
.vm-group-title { font-weight: 600; }
.vm-group-meta { font-size: var(--t-small); color: var(--color-text-secondary); }
.date-chain { list-style: none; margin: 0; padding: 0; }
.date-chain-item {
  display: grid; grid-template-columns: 1fr auto auto; gap: 1rem; align-items: center;
  padding: 0.55rem 1rem; border-bottom: 1px solid var(--color-border);
}
.date-chain-item.latest { background: var(--color-success-dim); }
.restore-form .grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 1rem; }
.host-sez { margin-top: 1.5rem; }
.vm-group-stato { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-right: 16px; }
</style>
