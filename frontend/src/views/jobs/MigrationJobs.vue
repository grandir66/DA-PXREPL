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
                <span class="badge" :class="job.migration_type === 'move' ? 'badge-warning' : 'badge-primary'">
                  {{ job.migration_type }}
                </span>
              </td>
              <td>
                <span v-if="job.schedule">{{ cronToHuman(job.schedule) }}</span>
                <span v-else class="text-secondary">-</span>
              </td>
              <td>
                <span class="badge" :class="getStatusClass(job.last_status)">
                  {{ job.last_status || t('comune.mai') }}
                </span>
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
      :title="t('migrazioni.nuova')"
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
        <div class="form-group">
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
      <div class="form-group">
        <label>{{ t('migrazioni.quando') }}</label>
        <ScheduleEditor v-model="scheduleConfig" @cron="form.schedule = $event || ''" />
      </div>
      <p v-if="motivoBlocco" class="mig-blocco">{{ motivoBlocco }}</p>
      <template #footer>
        <button class="btn btn-secondary btn-sm" @click="showCreateModal = false">{{ t('comune.annulla') }}</button>
        <button class="btn btn-primary btn-sm" @click="submitCreate" :disabled="saving || !canSubmit">
          {{ saving ? t('comune.salvataggio') : t('migrazioni.crea') }}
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
import type { ScheduleConfig } from '../../services/schedule'
import { cronToHuman } from '../../utils/cronHuman'

const { t } = useI18n()

const toast = useToast()

const jobs = ref<MigrationJob[]>([])
const loading = ref(false)
const showCreateModal = ref(false)
const saving = ref(false)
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
})

const scheduleConfig = ref<ScheduleConfig>({ kind: 'manual' })

// Perché «Crea job» è spento: prima non lo diceva (10/12/2026).
const motivoBlocco = computed(() => {
  const f = form.value
  if (f.source_node_id > 0 && f.source_node_id === f.dest_node_id) return t('migrazioni.stessoNodo')
  if (!f.name.trim()) return t('migrazioni.serveNome')
  if (!f.source_node_id || !f.dest_node_id) return t('migrazioni.serveNodi')
  if (!f.vm_id) return t('migrazioni.serveVm')
  return ''
})

const canSubmit = computed(() =>
  form.value.name.trim() &&
  form.value.source_node_id > 0 &&
  form.value.dest_node_id > 0 &&
  form.value.vm_id > 0 &&
  form.value.source_node_id !== form.value.dest_node_id
)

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
    vmsLoading.value = false
  }
}

function openCreateModal() {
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
    }
    if (form.value.dest_vm_id) payload.dest_vm_id = form.value.dest_vm_id
    if (form.value.dest_storage?.trim()) payload.hw_config = { storage: { tutti: form.value.dest_storage.trim() } }
    if (form.value.schedule?.trim()) payload.schedule = form.value.schedule.trim()
    await migrationJobsService.createJob(payload)
    toast.success(t('migrazioni.creato'))
    showCreateModal.value = false
    await loadJobs()
  } catch (e) {
    toast.error(t('migrazioni.erroreCrea'), errorMessage(e))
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
    if (res.data.requires_confirmation) {
      if (await confirmDangerous(res.data.message, undefined, t('migrazioni.forza'))) {
        await migrationJobsService.runJob(job.id, true)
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

function getStatusClass(status?: string) {
  if (status === 'success' || status === 'OK') return 'badge-success'
  if (status === 'error' || status === 'failed') return 'badge-danger'
  if (status === 'running') return 'badge-warning'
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
.badge-warning { background: var(--color-warning-dim); color: var(--color-warning-fg); }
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
.mig-blocco { margin: 8px 0 0; font-size: .85rem; color: var(--color-warning-fg, #f1c40f); }
</style>
