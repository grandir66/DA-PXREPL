<template>
  <div class="migration-jobs-page">
    <PageHeader :title="t('menu.migrazioni')" :subtitle="t('migrazioni.sottotitolo')" icon="arrow-right-left">
      <template #actions>
        <button class="btn btn-secondary btn-sm" @click="loadJobs" :disabled="loading">
          <span v-if="loading" class="spinner-sm"></span>
          <span v-else>{{ t('comune.aggiorna') }}</span>
        </button>
        <button class="btn btn-primary btn-sm" @click="openCreateModal">
          <Icon name="plus" :size="14" />{{ t('migrazioni.nuovaBtn') }}
        </button>
      </template>
    </PageHeader>

    <div class="card">
      <div class="table-container">
        <table class="data-table">
          <thead>
            <tr>
              <th>{{ t('comune.nome') }}</th>
              <th>VM</th>
              <th>{{ t('migrazioni.percorso') }}</th>
              <th>{{ t('comune.tipo') }}</th>
              <th>{{ t('migrazioni.pianificazione') }}</th>
              <th>{{ t('comune.stato') }}</th>
              <th>{{ t('comune.azioni') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="job in jobs" :key="job.id">
              <td><strong>{{ job.name }}</strong></td>
              <td>
                <span class="badge badge-info">{{ job.vm_type }} {{ job.vm_id }}</span>
                <div class="text-xs mt-1">{{ job.vm_name }}</div>
              </td>
              <td class="text-sm">
                {{ job.source_node_name || job.source_node_id }}
                <span>→</span>
                {{ job.dest_node_name || job.dest_node_id }}
                <div v-if="job.dest_vm_id" class="text-xs text-secondary">{{ t('migrazioni.nuovoId', { id: job.dest_vm_id }) }}</div>
              </td>
              <td>
                <span class="badge badge-primary">
                  {{ job.migration_type === 'move' ? '⇢ ' + t('migrazioni.tipoSposta') : '⧉ ' + t('migrazioni.tipoCopia') }}
                </span>
              </td>
              <td>
                <span v-if="job.schedule">{{ cronToHuman(job.schedule) }}</span>
                <span v-else class="text-secondary">-</span>
              </td>
              <td>
                <span class="badge" :class="getStatusClass(job.last_status)">
                  {{ testoStato(job.last_status) }}
                </span>
                <div v-if="job.last_error" class="text-xs mt-1 mig-nota">
                  {{ job.last_status === 'success' ? '⚠ ' : '' }}{{ job.last_error }}
                </div>
                <div v-if="job.last_run" class="text-xs text-secondary mt-1">{{ formatDate(job.last_run) }}</div>
              </td>
              <td>
                <div class="btn-group">
                  <button class="btn btn-primary btn-xs" @click="runJob(job)" :disabled="job.last_status === 'running'">
                    <Icon name="play" :size="14" /> {{ t('migrazioni.esegui') }}
                  </button>
                  <button class="btn btn-secondary btn-xs" @click="toggleJob(job)" :title="job.is_active ? t('comune.disattiva') : t('comune.attiva')">
                    {{ job.is_active ? '⏸' : '▶' }}
                  </button>
                  <button class="btn btn-secondary btn-xs" @click="openEditModal(job)" :disabled="job.last_status === 'running'" :title="t('comune.modifica')" :aria-label="t('comune.modifica')">
                    <Icon name="pencil" :size="14" />
                  </button>
                  <button class="btn btn-danger btn-xs" @click="deleteJob(job)"><Icon name="trash" :size="14" /></button>
                </div>
              </td>
            </tr>
            <tr v-if="jobs.length === 0 && !loading">
              <td colspan="7" class="empty-state-cell">{{ t('migrazioni.nessuno') }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <ModalDialog
      :visible="showCreateModal"
      :title="inModifica ? t('migrazioni.modificaTitolo') : t('migrazioni.nuova')"
      width="640px"
      @update:visible="showCreateModal = $event"
      @close="showCreateModal = false"
    >
      <div class="form-group">
        <label>{{ t('migrazioni.nomeJob') }}</label>
        <input v-model="form.name" class="form-input" :placeholder="t('migrazioni.segnNome')" />
      </div>
      <div class="grid-2">
        <div class="form-group">
          <label>{{ t('migrazioni.nodoOrigine') }}</label>
          <select v-model.number="form.source_node_id" class="form-input" @change="onSourceChange">
            <option :value="0" disabled>{{ t('comune.selezionaPunti') }}</option>
            <option v-for="n in pveNodes" :key="n.id" :value="n.id">{{ n.name }}</option>
          </select>
        </div>
        <div class="form-group">
          <label>{{ t('migrazioni.nodoDest') }}</label>
          <select v-model.number="form.dest_node_id" class="form-input">
            <option :value="0" disabled>{{ t('comune.selezionaPunti') }}</option>
            <option v-for="n in pveNodes" :key="n.id" :value="n.id">{{ n.name }}</option>
          </select>
        </div>
      </div>
      <div class="grid-2">
        <div class="form-group">
          <label>VM</label>
          <select v-model.number="form.vm_id" class="form-input" :disabled="!form.source_node_id || vmsLoading">
            <option :value="0" disabled>{{ vmsLoading ? t('comune.caricamento') : t('migrazioni.selVm') }}</option>
            <option v-for="vm in sourceVms" :key="vm.vmid" :value="vm.vmid">
              {{ vm.type }} {{ vm.vmid }} — {{ vm.name }}
            </option>
          </select>
        </div>
        <div class="form-group">
          <label>{{ t('migrazioni.tipo') }}</label>
          <select v-model="form.migration_type" class="form-input">
            <option value="copy">{{ t('migrazioni.copy') }}</option>
            <option value="move">{{ t('migrazioni.move') }}</option>
          </select>
        </div>
      </div>
      <div class="grid-2">
        <div v-if="form.migration_type === 'copy'" class="form-group">
          <label>{{ t('migrazioni.vmidDest') }}</label>
          <input v-model.number="form.dest_vm_id" type="number" class="form-input" :placeholder="t('migrazioni.auto')" min="100" />
        </div>
      </div>
      <div class="form-group">
        <label>{{ t('migrazioni.storageDest') }}</label>
        <StoragePicker
          v-model="form.dest_storage"
          :node-id="form.dest_node_id || null"
          :node-name="pveNodes.find(n => n.id === form.dest_node_id)?.name"
          type="any"
        />
        <small class="text-muted">{{ t('migrazioni.storageDestNota') }}</small>
      </div>
      <div v-if="form.migration_type === 'copy'" class="form-group">
        <label class="mig-spunta"><input v-model="form.nuovi_mac" type="checkbox" /> {{ t('migrazioni.nuoviMac') }}</label>
        <small class="text-muted">{{ t('migrazioni.nuoviMacNota') }}</small>
      </div>
      <div class="form-group">
        <label>{{ t('migrazioni.quando') }}</label>
        <p v-if="form.migration_type === 'copy'" class="text-xs text-secondary">{{ t('migrazioni.notaSostituzione') }}</p>
        <ScheduleEditor v-model="scheduleConfig" @cron="form.schedule = $event || ''" />
      </div>
      <p v-if="motivoBlocco" class="mig-blocco">{{ motivoBlocco }}</p>
      <template #footer>
        <button class="btn btn-secondary btn-sm" @click="showCreateModal = false">{{ t('comune.annulla') }}</button>
        <button class="btn btn-primary btn-sm" @click="submitCreate" :disabled="saving || !canSubmit">
          {{ saving ? t('comune.salvataggio') : inModifica ? t('comune.salva') : t('migrazioni.crea') }}
        </button>
      </template>
    </ModalDialog>
  </div>
</template>

<script setup lang="ts">
import { dataOra } from '../../utils/formato'
import { computed, ref, onMounted, watch } from 'vue'
import { useToast, errorMessage } from '../../stores/toast'
import Icon from '../../components/ui/Icon.vue'
import { confirmDangerous, confirmDelete } from '../../stores/confirm'
import PageHeader from '../../components/ui/PageHeader.vue'
import ModalDialog from '../../components/ModalDialog.vue'
import migrationJobsService, { type MigrationJob } from '../../services/migrationJobs'
import nodesService, { type Node } from '../../services/nodes'
import vmsService, { type VM } from '../../services/vms'
import { useI18n } from 'vue-i18n'
import ScheduleEditor from '../../components/jobs/ScheduleEditor.vue'
import StoragePicker from '../../components/jobs/StoragePicker.vue'
import scheduleService, { type ScheduleConfig } from '../../services/schedule'
import { cronToHuman } from '../../utils/cronHuman'

const { t, te } = useI18n()

const toast = useToast()

const jobs = ref<MigrationJob[]>([])
const loading = ref(false)
const showCreateModal = ref(false)
const saving = ref(false)
// Il job aperto in modifica; null = se ne crea uno nuovo.
const inModifica = ref<MigrationJob | null>(null)
const pveNodes = ref<Node[]>([])
const sourceVms = ref<{ vmid: number; name: string; type: string }[]>([])
const vmsLoading = ref(false)

const form = ref({
  name: '',
  source_node_id: 0,
  dest_node_id: 0,
  vm_id: 0,
  vm_type: 'qemu',
  migration_type: 'copy',
  dest_vm_id: undefined as number | undefined,
  schedule: '',
  dest_storage: '' as string | null,
  nuovi_mac: true,
})

const scheduleConfig = ref<ScheduleConfig>({ kind: 'manual' })

// Perché «Crea job» è spento: prima non lo diceva (10/12/2026).
const motivoBlocco = computed(() => {
  const f = form.value
  if (f.source_node_id > 0 && f.source_node_id === f.dest_node_id) return t('migrazioni.stessoNodo')
  if (!f.name.trim()) return t('migrazioni.serveNome')
  if (!f.source_node_id || !f.dest_node_id) return t('migrazioni.serveNodi')
  if (!f.vm_id) return t('migrazioni.serveVm')
  // Senza questo un orario non letto si salverebbe come «a mano».
  if (scheduleConfig.value.kind !== 'manual' && !f.schedule) return t('migrazioni.serveOrario')
  return ''
})

const canSubmit = computed(() => !motivoBlocco.value)

onMounted(() => {
  loadJobs()
  loadNodes()
})

watch(() => form.value.vm_id, (id) => {
  const vm = sourceVms.value.find(v => v.vmid === id)
  if (vm) form.value.vm_type = vm.type === 'lxc' ? 'lxc' : 'qemu'
})

async function loadNodes() {
  try {
    const res = await nodesService.getNodes()
    pveNodes.value = (res.data || []).filter(n => n.node_type === 'pve' || !n.node_type)
  } catch (e) {
    toast.error(t('migrazioni.erroreNodi'), errorMessage(e))
  }
}

async function onSourceChange() {
  form.value.vm_id = 0
  await caricaVm()
}

async function caricaVm() {
  sourceVms.value = []
  if (!form.value.source_node_id) return
  vmsLoading.value = true
  try {
    const res = await vmsService.getNodeVMs(form.value.source_node_id)
    const list = Array.isArray(res.data) ? res.data : []
    sourceVms.value = list.map((v: VM) => ({
      vmid: Number(v.vmid),
      name: v.name || `VM-${v.vmid}`,
      type: v.type || 'qemu',
    })).sort((a, b) => a.vmid - b.vmid)
  } catch (e) {
    toast.error(t('migrazioni.erroreVm'), errorMessage(e))
  } finally {
    // In modifica la VM del job resta scelta anche se il nodo non risponde.
    const j = inModifica.value
    if (j && Number(j.vm_id) === form.value.vm_id && !sourceVms.value.some(v => v.vmid === form.value.vm_id)) {
      sourceVms.value.unshift({ vmid: Number(j.vm_id), name: j.vm_name || `VM-${j.vm_id}`, type: j.vm_type })
    }
    vmsLoading.value = false
  }
}

async function openEditModal(job: MigrationJob) {
  let config: ScheduleConfig = { kind: 'manual' }
  if (job.schedule) {
    config = { kind: 'advanced', cron: job.schedule }
    try {
      const r = await scheduleService.translate({ cron: job.schedule })
      if (r.data.valid && r.data.config?.kind && r.data.config.kind !== 'manual') config = r.data.config
    } catch { /* resta l'espressione cron com'è */ }
  }
  const storage = (job.hw_config?.storage || {}) as Record<string, string>
  inModifica.value = job
  form.value = {
    name: job.name,
    source_node_id: Number(job.source_node_id),
    dest_node_id: Number(job.dest_node_id),
    vm_id: Number(job.vm_id),
    vm_type: job.vm_type,
    migration_type: job.migration_type,
    dest_vm_id: job.dest_vm_id ? Number(job.dest_vm_id) : undefined,
    schedule: job.schedule || '',
    dest_storage: storage.tutti || '',
    nuovi_mac: !!job.nuovi_mac,
  }
  scheduleConfig.value = config
  showCreateModal.value = true
  await caricaVm()
}

/** La configurazione hardware del job con lo storage scelto; il resto non si tocca. */
function hwConfig(): Record<string, unknown> | null {
  const hw: Record<string, unknown> = { ...(inModifica.value?.hw_config || {}) }
  const storage = { ...((hw.storage || {}) as Record<string, string>) }
  delete storage.tutti
  const scelto = form.value.dest_storage?.trim()
  // Il server usa il primo della lista: quello scelto qui va davanti.
  const nuovo = scelto ? { tutti: scelto, ...storage } : storage
  if (Object.keys(nuovo).length) hw.storage = nuovo
  else delete hw.storage
  return Object.keys(hw).length ? hw : null
}

function openCreateModal() {
  inModifica.value = null
  form.value = {
    name: '',
    source_node_id: 0,
    dest_node_id: 0,
    vm_id: 0,
    vm_type: 'qemu',
    migration_type: 'copy',
    dest_vm_id: undefined,
    schedule: '',
    dest_storage: '',
    nuovi_mac: true,
  }
  scheduleConfig.value = { kind: 'manual' }
  sourceVms.value = []
  showCreateModal.value = true
}

async function submitCreate() {
  if (!canSubmit.value) return
  saving.value = true
  try {
    const payload: Record<string, unknown> = {
      name: form.value.name.trim(),
      source_node_id: form.value.source_node_id,
      dest_node_id: form.value.dest_node_id,
      vm_id: form.value.vm_id,
      vm_type: form.value.vm_type,
      migration_type: form.value.migration_type,
      dest_vm_id: (form.value.migration_type === 'copy' && form.value.dest_vm_id) || null,
      hw_config: hwConfig(),
      schedule: form.value.schedule?.trim() || null,
      nuovi_mac: form.value.nuovi_mac,
    }
    if (inModifica.value) {
      await migrationJobsService.updateJob(inModifica.value.id, payload)
      toast.success(t('migrazioni.salvato'))
    } else {
      await migrationJobsService.createJob(payload)
      toast.success(t('migrazioni.creato'))
    }
    showCreateModal.value = false
    await loadJobs()
  } catch (e) {
    toast.error(t(inModifica.value ? 'migrazioni.erroreSalva' : 'migrazioni.erroreCrea'), errorMessage(e))
  } finally {
    saving.value = false
  }
}

async function loadJobs() {
  loading.value = true
  try {
    const res = await migrationJobsService.getJobs()
    jobs.value = res.data
  } catch (e) {
    toast.error(t('migrazioni.erroreCarico'), errorMessage(e))
  } finally {
    loading.value = false
  }
}

async function runJob(job: MigrationJob) {
  if (!await confirmDangerous(t('migrazioni.confAvvia', { nome: job.name }))) return
  try {
    const res = await migrationJobsService.runJob(job.id)
    const v = res.data
    if (v.requires_confirmation && v.conferma) {
      const quale = { id: v.existing_vm_id, nome: v.existing_vm_name, nodo: v.dest_node }
      if (await confirmDangerous(
        t('migrazioni.sostTitolo', quale),
        t(v.propria ? 'migrazioni.sostPropria' : 'migrazioni.sostEstranea', quale),
        t('migrazioni.sostConferma', quale)
      )) {
        await migrationJobsService.runJob(job.id, v.conferma)
      }
    }
    loadJobs()
  } catch (e) {
    toast.error(t('migrazioni.erroreAvvio'), errorMessage(e))
  }
}

async function toggleJob(job: MigrationJob) {
  try {
    await migrationJobsService.toggleJob(job.id)
    job.is_active = !job.is_active
    toast.success(job.is_active ? t('migrazioni.attivato') : t('migrazioni.disattivato'))
  } catch (e) {
    toast.error(t('migrazioni.erroreStato'), errorMessage(e))
  }
}

async function deleteJob(job: MigrationJob) {
  if (!await confirmDelete(job.name, t('migrazioni.ilJob'))) return
  try {
    await migrationJobsService.deleteJob(job.id)
    loadJobs()
  } catch (e) {
    toast.error(t('migrazioni.erroreElimina'), errorMessage(e))
  }
}

function formatDate(dateStr: string) {
  return dataOra(dateStr, { dateStyle: 'short', timeStyle: 'medium' })
}

function testoStato(stato?: string) {
  if (!stato) return t('comune.mai')
  const segno = stato === 'success' ? '✓ ' : stato === 'failed' ? '✕ ' : stato === 'running' ? '⟳ ' : ''
  return segno + (te(`stato.${stato}`) ? t(`stato.${stato}`) : stato)
}

function getStatusClass(status?: string) {
  if (status === 'success' || status === 'OK') return 'badge-success'
  if (status === 'error' || status === 'failed') return 'badge-danger'
  if (status === 'running') return 'badge-info'
  return 'badge-secondary'
}
</script>

<style scoped>
.text-xs { font-size: var(--t-small); }
.mt-1 { margin-top: 4px; }
.text-sm { font-size: 0.85em; }
.badge-info { background: var(--color-info-dim); color: var(--color-info-fg); }
.badge-success { background: var(--color-info-dim); color: var(--color-info-fg); }
.badge-danger { background: var(--color-danger-dim); color: var(--color-danger-fg); }
.badge-primary { background: var(--color-info-dim); color: var(--color-info-fg); }
.empty-state-cell { text-align: center; padding: 20px; color: var(--text-secondary); }
.spinner-sm {
  display: inline-block;
  width: 12px; height: 12px;
  border: 2px solid currentColor;
  border-top-color: transparent;
  border-radius: 50%;
  animation: spin 1s linear infinite;
}
.grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
.form-group { margin-bottom: 12px; }
.form-group label { display: block; margin-bottom: 4px; font-size: 0.85rem; color: var(--text-secondary); }
@media (max-width: 640px) { .grid-2 { grid-template-columns: 1fr; } }
.mig-nota { max-width: 340px; white-space: pre-line; max-height: 6em; overflow: auto; }
.mig-spunta { display: flex !important; align-items: center; gap: 6px; }
.mig-blocco { margin: 8px 0 0; font-size: .85rem; color: var(--color-warning-fg, #f1c40f); }
</style>
