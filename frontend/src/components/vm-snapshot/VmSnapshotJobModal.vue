<script setup lang="ts">
import axios from 'axios'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import Icon from '../ui/Icon.vue'
import {
  vmSnapshotsApi,
  type VmIndexEntry,
  type VmSnapshotJob,
  type VmTargetRef,
} from '../../services/vmSnapshots'
import { useI18n } from 'vue-i18n'
import ScheduleEditor from '../jobs/ScheduleEditor.vue'
import type { ScheduleConfig } from '../../services/schedule'
import { cronAConfig } from '../../utils/cronConfig'
import { cronToHuman } from '../../utils/cronHuman'

const { t } = useI18n()

const props = defineProps<{
  job?: VmSnapshotJob | null
  existingJobs?: VmSnapshotJob[]
}>()

const emit = defineEmits<{ saved: []; close: [] }>()

const isEdit = computed(() => !!props.job?.id)
const step = ref(1)
const saving = ref(false)
const errorMsg = ref('')

const vmIndex = ref<VmIndexEntry[]>([])
const indexLoading = ref(false)
const indexError = ref('')
const vmFilter = ref('')
const preview = ref<VmIndexEntry[]>([])
const previewLoading = ref(false)

const form = reactive({
  name: '',
  description: '',
  label: 'daily',
  keep: 7,
  include_vmstate: false,
  targets: [] as VmTargetRef[],
  sel_tags: [] as string[],
  sel_node_ids: [] as number[],
  sel_exclude: '',
  schedule: '0 3 * * *',
  is_active: true,
  notify_mode: 'failure' as 'never' | 'failure' | 'always' | 'daily',
  notify_subject: '',
})

// Stessi riquadri degli altri wizard; al server va sempre il cron (10/12/2026).
const scheduleConfig = ref<ScheduleConfig>(cronAConfig(form.schedule))

const labelValid = computed(() => /^[a-z][a-z0-9]{1,15}$/.test(form.label))
const labelConflict = computed(() => {
  // Due job con la stessa etichetta si pestano solo sulle VM in comune. Con un
  // selettore (tag, nodo) le VM cambiano da sole: lì l'avviso resta.
  const mie = new Set(form.targets.map(targetKey))
  const conSelettori = (s?: { tags?: string[]; node_ids?: number[] } | null) =>
    !!(s?.tags?.length || s?.node_ids?.length)
  const others = (props.existingJobs || []).filter(
    (j) =>
      j.label === form.label && j.is_active && j.id !== props.job?.id &&
      (conSelettori(j.selectors) || form.sel_tags.length > 0 || form.sel_node_ids.length > 0 ||
        (j.targets || []).some((x) => mie.has(targetKey(x)))),
  )
  return others.map((j) => j.name)
})

const allTags = computed(() => {
  const tags = new Set<string>()
  vmIndex.value.forEach((vm) => vm.tags.forEach((t) => tags.add(t)))
  return [...tags].sort()
})
const allNodes = computed(() => {
  const nodes = new Map<number, string>()
  vmIndex.value.forEach((vm) => nodes.set(vm.node_id, vm.node_name))
  return [...nodes.entries()].map(([id, name]) => ({ id, name }))
})
const vmsByNode = computed(() => {
  const filter = vmFilter.value.trim().toLowerCase()
  const groups = new Map<string, VmIndexEntry[]>()
  for (const vm of vmIndex.value) {
    if (
      filter &&
      !String(vm.vmid).includes(filter) &&
      !vm.name.toLowerCase().includes(filter) &&
      !vm.tags.some((t) => t.toLowerCase().includes(filter))
    )
      continue
    const list = groups.get(vm.node_name) || []
    list.push(vm)
    groups.set(vm.node_name, list)
  }
  return groups
})

function targetKey(vm: { node_id: number; vmid: number }) {
  return `${vm.node_id}:${vm.vmid}`
}
const selectedKeys = computed(() => new Set(form.targets.map(targetKey)))

function toggleTarget(vm: VmIndexEntry) {
  const key = targetKey(vm)
  if (selectedKeys.value.has(key)) {
    form.targets = form.targets.filter((t) => targetKey(t) !== key)
  } else {
    form.targets = [
      ...form.targets,
      { node_id: vm.node_id, vmid: vm.vmid, vm_type: vm.vm_type, name: vm.name, node_name: vm.node_name },
    ]
  }
}

// Repliche e template non si fotografano: uno snapshot sulla replica rompe la
// replica successiva (10/12/2026). Restano in elenco, segnati e non spuntabili.
function nonSceglibile(vm: VmIndexEntry) {
  return !!(vm.is_replica || vm.is_template)
}

function toggleNodeAll(tutte: VmIndexEntry[]) {
  const vms = tutte.filter((vm) => !nonSceglibile(vm))
  const allSelected = vms.every((vm) => selectedKeys.value.has(targetKey(vm)))
  if (allSelected) {
    const keys = new Set(vms.map(targetKey))
    form.targets = form.targets.filter((t) => !keys.has(targetKey(t)))
  } else {
    const missing = vms.filter((vm) => !selectedKeys.value.has(targetKey(vm)))
    form.targets = [
      ...form.targets,
      ...missing.map((vm) => ({
        node_id: vm.node_id, vmid: vm.vmid, vm_type: vm.vm_type,
        name: vm.name, node_name: vm.node_name,
      })),
    ]
  }
}

function buildSelectors() {
  return {
    tags: form.sel_tags,
    node_ids: form.sel_node_ids,
    exclude_vmids: form.sel_exclude
      .split(',')
      .map((s) => parseInt(s.trim(), 10))
      .filter((n) => !Number.isNaN(n)),
  }
}

const hasSelection = computed(
  () => form.targets.length > 0 || form.sel_tags.length > 0 || form.sel_node_ids.length > 0,
)

async function refreshPreview() {
  if (!hasSelection.value) {
    preview.value = []
    return
  }
  previewLoading.value = true
  try {
    const { data } = await vmSnapshotsApi.resolvePreview(form.targets, buildSelectors())
    preview.value = data
  } catch {
    preview.value = []
  } finally {
    previewLoading.value = false
  }
}

// P-16: debounce — le variazioni rapide (digitazione exclude, click multipli)
// non generano una chiamata API a ogni evento.
let previewDebounce: ReturnType<typeof setTimeout> | null = null
function schedulePreview() {
  if (previewDebounce) clearTimeout(previewDebounce)
  previewDebounce = setTimeout(() => { void refreshPreview() }, 350)
}

watch(
  () => [form.targets, form.sel_tags, form.sel_node_ids, form.sel_exclude],
  () => { schedulePreview() },
  { deep: true },
)

async function loadIndex() {
  indexLoading.value = true
  indexError.value = ''
  try {
    const { data } = await vmSnapshotsApi.vmIndex()
    vmIndex.value = data
  } catch (e: unknown) {
    indexError.value = axios.isAxiosError(e)
      ? String(e.response?.data?.detail || e.message)
      : t('snapJob.erroreVm')
  } finally {
    indexLoading.value = false
  }
}

function loadFromJob(job: VmSnapshotJob) {
  form.name = job.name
  form.description = job.description || ''
  form.label = job.label
  form.keep = job.keep
  form.include_vmstate = job.include_vmstate
  form.targets = [...(job.targets || [])]
  form.sel_tags = [...(job.selectors?.tags || [])]
  form.sel_node_ids = [...(job.selectors?.node_ids || [])]
  form.sel_exclude = (job.selectors?.exclude_vmids || []).join(', ')
  form.schedule = job.schedule || ''
  scheduleConfig.value = cronAConfig(form.schedule)
  form.is_active = job.is_active
  form.notify_mode = (job.notify_mode as typeof form.notify_mode) || 'failure'
  form.notify_subject = job.notify_subject || ''
  step.value = 1
  errorMsg.value = ''
}

function resetForm() {
  form.name = ''
  form.description = ''
  form.label = 'daily'
  form.keep = 7
  form.include_vmstate = false
  form.targets = []
  form.sel_tags = []
  form.sel_node_ids = []
  form.sel_exclude = ''
  form.schedule = '0 3 * * *'
  form.is_active = true
  form.notify_mode = 'failure'
  form.notify_subject = ''
  step.value = 1
  errorMsg.value = ''
  scheduleConfig.value = cronAConfig(form.schedule)
}

async function submit() {
  if (!form.name || !labelValid.value || !hasSelection.value) return
  saving.value = true
  errorMsg.value = ''
  try {
    const payload = {
      name: form.name,
      description: form.description || null,
      label: form.label,
      keep: form.keep,
      include_vmstate: form.include_vmstate,
      targets: form.targets,
      selectors: buildSelectors(),
      schedule: form.schedule || null,
      is_active: form.is_active,
      notify_mode: form.notify_mode,
      notify_subject: form.notify_subject.trim() || null,
    }
    if (isEdit.value && props.job) {
      await vmSnapshotsApi.update(props.job.id, payload)
    } else {
      await vmSnapshotsApi.create(payload)
    }
    emit('saved')
    if (!isEdit.value) resetForm()
  } catch (e: unknown) {
    if (axios.isAxiosError(e)) {
      const detail = e.response?.data?.detail
      errorMsg.value = typeof detail === 'string' ? detail : JSON.stringify(detail || e.message)
    } else {
      errorMsg.value = e instanceof Error ? e.message : t('snapJob.erroreSalva')
    }
  } finally {
    saving.value = false
  }
}

watch(
  () => props.job,
  (job) => {
    if (job) loadFromJob(job)
    else resetForm()
    void refreshPreview()
  },
  { immediate: true },
)

onMounted(loadIndex)
</script>

<template>
  <div class="modal-overlay" @click.self="$emit('close')">
    <div class="modal-card">
      <header class="modal-head">
        <h2>{{ isEdit ? t('snapJob.modifica') : t('snapJob.nuovo') }}</h2>
        <button type="button" class="btn btn-sm" @click="$emit('close')">✕</button>
      </header>

      <nav class="steps">
        <span :class="{ active: step === 1 }">{{ t('snapJob.p1') }}</span>
        <span :class="{ active: step === 2 }">{{ t('snapJob.p2') }}</span>
        <span :class="{ active: step === 3 }">{{ t('snapJob.p3') }}</span>
        <span :class="{ active: step === 4 }">{{ t('snapJob.p4') }}</span>
      </nav>

      <div v-show="step === 1" class="modal-body">
        <div class="form-group">
          <label>{{ t('snapJob.nome') }} <span class="req">*</span></label>
          <input v-model="form.name" class="form-input" :placeholder="t('snapJob.segnNome')" />
        </div>

        <p v-if="indexError" class="text-danger">{{ indexError }}</p>
        <p v-else-if="indexLoading" class="text-muted">{{ t('snapJob.caricoVm') }}</p>

        <div class="form-group">
          <label>{{ t('snapJob.cerca') }}</label>
          <input v-model="vmFilter" class="form-input" placeholder="filtra…" />
        </div>

        <div class="vm-picker">
          <div v-for="[nodeName, vms] in vmsByNode" :key="nodeName" class="vm-node-group">
            <div class="vm-node-head">
              <label class="checkbox-label">
                <input
                  type="checkbox"
                  :checked="vms.some((vm) => !nonSceglibile(vm)) && vms.filter((vm) => !nonSceglibile(vm)).every((vm) => selectedKeys.has(`${vm.node_id}:${vm.vmid}`))"
                  @change="toggleNodeAll(vms)"
                />
                <strong>{{ nodeName }}</strong> ({{ t('snapJob.nVm', { n: vms.length }) }})
              </label>
            </div>
            <label
              v-for="vm in vms"
              :key="`${vm.node_id}:${vm.vmid}`"
              class="checkbox-label vm-row"
            >
              <input
                type="checkbox"
                :checked="selectedKeys.has(`${vm.node_id}:${vm.vmid}`)"
                :disabled="nonSceglibile(vm) && !selectedKeys.has(`${vm.node_id}:${vm.vmid}`)"
                @change="toggleTarget(vm)"
              />
              <code>{{ vm.vmid }}</code> {{ vm.name }}
              <span class="badge vm-type">{{ vm.vm_type === 'lxc' ? 'CT' : 'VM' }}</span>
              <span v-if="vm.is_replica" class="badge badge-off" :title="t('snapJob.replicaAiuto')">{{ t('snapJob.replica') }}</span>
              <span v-if="vm.is_template" class="badge badge-off" :title="t('snapJob.templateAiuto')">template</span>
              <span class="badge" :class="vm.status === 'running' ? 'badge-ok' : 'badge-off'">
                {{ vm.status }}
              </span>
              <span v-for="tag in vm.tags" :key="tag" class="badge badge-tag">{{ tag }}</span>
              <span
                v-if="vm.has_pvesr"
                class="badge badge-warn"
                :title="t('snapJob.pvesrAiuto')"
              ><Icon name="alert-triangle" :size="14" /> pvesr</span>
            </label>
          </div>
        </div>

        <fieldset class="sel-box">
          <legend>{{ t('snapJob.selettori') }}</legend>
          <div class="grid-2">
            <div class="form-group">
              <label>{{ t('snapJob.perTag') }}</label>
              <select v-model="form.sel_tags" multiple class="form-input" size="4">
                <option v-for="tag in allTags" :key="tag" :value="tag">{{ tag }}</option>
              </select>
            </div>
            <div class="form-group">
              <label>{{ t('snapJob.perNodo') }}</label>
              <select v-model="form.sel_node_ids" multiple class="form-input" size="4">
                <option v-for="node in allNodes" :key="node.id" :value="node.id">{{ node.name }}</option>
              </select>
            </div>
          </div>
          <div class="form-group">
            <label>{{ t('snapJob.escludi') }}</label>
            <input v-model="form.sel_exclude" class="form-input" placeholder="105, 210" />
          </div>
        </fieldset>

        <p class="text-muted preview-line">
          <template v-if="previewLoading">{{ t('snapJob.anteprima') }}</template>
          <template v-else-if="hasSelection">
            <i18n-t keypath="snapJob.processate" tag="span"><template #n><strong>{{ preview.length }}</strong></template></i18n-t>
            <span v-if="preview.some((vm) => vm.warning === 'not_found')" class="text-danger">
              {{ t('snapJob.sparite') }}
            </span>
          </template>
          <template v-else>{{ t('snapJob.scegli') }}</template>
        </p>
      </div>

      <div v-show="step === 2" class="modal-body">
        <div class="grid-2">
          <div class="form-group">
            <label>{{ t('snapJob.label') }}</label>
            <input v-model="form.label" class="form-input" placeholder="daily" />
            <small class="text-muted">
              <i18n-t keypath="snapJob.labelNota" tag="span"><template #nome><code>auto{{ labelValid ? form.label : '…' }}_AAAAMMGG_HHMMSS</code></template></i18n-t>
            </small>
            <small v-if="form.label && !labelValid" class="text-danger d-block">{{ t('snapJob.labelNo') }}</small>
            <small v-if="labelConflict.length" class="text-warning d-block">
              <Icon name="alert-triangle" :size="14" /> {{ t('snapJob.labelConflitto', { job: labelConflict.join(', ') }) }}
            </small>
          </div>
          <div class="form-group">
            <label>{{ t('snapJob.keep') }}</label>
            <input v-model.number="form.keep" type="number" min="1" max="100" class="form-input" />
            <small class="text-muted">
              <i18n-t keypath="snapJob.keepNota" tag="span"><template #modello><code>auto{{ form.label }}_*</code></template><template #n>{{ form.keep }}</template></i18n-t>
            </small>
          </div>
        </div>
        <label class="checkbox-label mt-2">
          <input v-model="form.include_vmstate" type="checkbox" />
          {{ t('snapJob.ram') }}
        </label>
        <p class="text-muted">
          {{ t('snapJob.ramNota') }}
        </p>
        <div class="form-group mt-2">
          <label>{{ t('snapJob.descr') }}</label>
          <input v-model="form.description" class="form-input" />
        </div>
      </div>

      <div v-show="step === 3" class="modal-body">
        <ScheduleEditor v-model="scheduleConfig" @cron="form.schedule = $event || ''" />
        <div class="form-group mt-3">
          <label>{{ t('snapJob.notifiche') }}</label>
          <select v-model="form.notify_mode" class="form-input">
            <option value="failure">{{ t('snapJob.nFail') }}</option>
            <option value="daily">{{ t('snapJob.nDaily') }}</option>
            <option value="always">{{ t('snapJob.nAlways') }}</option>
            <option value="never">{{ t('comune.mai') }}</option>
          </select>
        </div>
        <div class="form-group">
          <label>{{ t('snapJob.oggetto') }}</label>
          <input v-model="form.notify_subject" class="form-input" :placeholder="t('snapJob.segnOggetto')" />
        </div>
      </div>

      <div v-show="step === 4" class="modal-body">
        <ul class="summary-list">
          <li><strong>{{ preview.length }}</strong> {{ t('snapJob.rSelezionate', { n: form.targets.length }) }}<span v-if="form.sel_tags.length || form.sel_node_ids.length"> {{ t('snapJob.rSelettori') }} {{ form.sel_tags.length ? 'tag: ' + form.sel_tags.join(', ') : '' }} {{ form.sel_node_ids.length ? t('snapJob.rNodi') : '' }}</span>)
            <div v-if="preview.length" class="riep-vm">
              <span v-for="vm in preview.slice(0, 24)" :key="targetKey(vm)" class="riep-vm-voce"><span class="vmid">{{ vm.vmid }}</span> {{ vm.name }}</span>
              <span v-if="preview.length > 24" class="text-muted">{{ t('snapJob.rAltre', { n: preview.length - 24 }) }}</span>
            </div>
          </li>
          <li><i18n-t keypath="snapJob.rLabel" tag="span"><template #label><code>{{ form.label }}</code></template><template #n><strong>{{ form.keep }}</strong></template></i18n-t></li>
          <li>RAM/vmstate: <strong>{{ form.include_vmstate ? t('snapJob.siQemu') : 'No' }}</strong></li>
          <li>{{ t('snapJob.rPianificazione') }} <strong>{{ cronToHuman(form.schedule) }}</strong></li>
          <li v-if="preview.some((vm) => vm.has_pvesr)" class="text-warning">
            <Icon name="alert-triangle" :size="14" /> {{ t('snapJob.rPvesr', { n: preview.filter((vm) => vm.has_pvesr).length }) }}
          </li>
        </ul>
        <p class="text-muted">
          <i18n-t keypath="snapJob.rNota" tag="span"><template #a><code>auto{{ form.label }}_</code></template><template #b><code>autosnap_</code></template></i18n-t>
        </p>
      </div>

      <p v-if="errorMsg" class="modal-error">{{ errorMsg }}</p>

      <footer class="modal-foot">
        <small v-if="step === 1 && (!form.name || !hasSelection)" class="foot-hint">
          {{ !form.name && !hasSelection ? t('snapJob.serveEntrambi') : (!form.name ? t('snapJob.serveNome') : t('snapJob.serveVm')) }}
        </small>
        <button v-if="step > 1" type="button" class="btn btn-secondary" @click="step--">{{ t('comune.indietro') }}</button>
        <button
          v-if="step < 4"
          type="button"
          class="btn btn-primary"
          :disabled="step === 1 && (!form.name || !hasSelection)"
          @click="step++"
        >{{ t('comune.avanti') }}</button>
        <button
          v-else
          type="button"
          class="btn btn-primary"
          :disabled="saving || !form.name || !labelValid || !hasSelection"
          @click="submit"
        >
          {{ saving ? t('comune.salvataggio') : isEdit ? t('comune.salvaModifiche') : t('snapJob.crea') }}
        </button>
      </footer>
    </div>
  </div>
</template>

<style scoped>
.modal-overlay {
  position: fixed; inset: 0; background: var(--velo);
  display: flex; align-items: center; justify-content: center; z-index: 1000;
}
.modal-card {
  background: var(--bg-primary, #111); border-radius: 12px;
  width: min(760px, 94vw); max-height: 90vh; overflow: auto;
}
.modal-head, .modal-foot { display: flex; justify-content: space-between; align-items: center; padding: 16px 14px; gap: 12px; }
.riep-vm { display: flex; flex-wrap: wrap; gap: 4px 14px; margin: 6px 0 2px; font-size: .85rem; }
.riep-vm-voce .vmid { font-family: var(--font-mono, monospace); opacity: .75; }
.foot-hint { color: var(--color-warning-fg); font-size: var(--t-small); margin-right: auto; }
.modal-foot .btn-primary:only-child, .modal-foot .btn-primary:first-child { margin-left: auto; }
.req { color: var(--color-danger-fg); }
.modal-body { padding: 0 14px 16px; }
.modal-error { padding: 0 14px 12px; color: var(--danger, #e74c3c); font-size: .875rem; }
.steps { display: flex; gap: 12px; padding: 0 14px 12px; font-size: .85rem; opacity: .7; }
.steps .active { opacity: 1; font-weight: 600; }
.vm-picker { max-height: 260px; overflow-y: auto; border: 1px solid var(--border-color, #333); border-radius: 8px; padding: 8px 12px; margin-bottom: 12px; }
.vm-node-group { margin-bottom: 8px; }
.vm-node-head { border-bottom: 1px solid var(--border-color, #333); padding-bottom: 4px; margin-bottom: 4px; }
.vm-row { display: flex; align-items: center; gap: 6px; padding: 2px 0 2px 18px; flex-wrap: wrap; }
.sel-box { border: 1px solid var(--border-color, #333); border-radius: 8px; padding: 10px 14px; margin-bottom: 8px; }
.badge { font-size: var(--t-small); padding: 1px 7px; border-radius: 10px; background: var(--color-bg-element); }
.badge-ok { background: var(--color-success-dim); color: var(--color-success-fg); }
.badge-off { opacity: .6; }
.badge-tag { background: var(--color-info-dim); color: var(--color-info-fg); }
.badge-warn { background: var(--color-warning-dim); color: var(--color-warning-fg); }
.vm-type { background: var(--color-bg-element); color: var(--color-text-secondary); }
.preview-line { margin-top: 4px; }
.preset-row { display: flex; gap: 8px; flex-wrap: wrap; }
.summary-list { list-style: none; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.mt-2 { margin-top: 8px; }
.mt-3 { margin-top: 12px; }
.d-block { display: block; }
.text-muted { opacity: .75; font-size: .85rem; display: block; margin-top: 4px; }
.text-warning { color: var(--color-warning-fg); }
</style>
