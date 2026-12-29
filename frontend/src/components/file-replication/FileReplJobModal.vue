<script setup lang="ts">
import axios from 'axios'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import FolderBrowser from './FolderBrowser.vue'
import FileReplPathMapping from './FileReplPathMapping.vue'
import QnapImmutabilityHint from './QnapImmutabilityHint.vue'
import ScheduleEditor from '../jobs/ScheduleEditor.vue'
import type { ScheduleConfig } from '../../services/schedule'
import { fileEndpointsApi, type FileEndpoint } from '../../services/fileEndpoints'
import { fileReplicationApi, type FileReplicationJob } from '../../services/fileReplication'
import { normalizeQnapDestShare, normalizeQnapStagingPath } from '../../utils/qnapPath'
import { compactSourcePaths } from '../../utils/pathSelection'
import { useI18n } from 'vue-i18n'
import Icon from '../ui/Icon.vue'
import InfoTip from '../ui/InfoTip.vue'

const { t } = useI18n()

const props = defineProps<{
  job?: FileReplicationJob | null
}>()

const emit = defineEmits<{ saved: []; close: [] }>()

const isEdit = computed(() => !!props.job?.id)

const step = ref(1)
const endpoints = ref<FileEndpoint[]>([])
const saving = ref(false)
const errorMsg = ref('')

const form = reactive({
  name: '',
  source_endpoint_id: null as number | null,
  dest_endpoint_id: null as number | null,
  source_paths: [] as string[],
  dest_staging_path: '/share/DATI',
  delete_on_dest: false,
  exclude_presets: ['nas_snapshots', 'system_files'] as string[],
  exclude_patterns: '',
  schedule: '0 2 * * *' as string | null,
  schedule_config: { kind: 'daily', time: '02:00' } as ScheduleConfig,
  snapshot_schedule: '0 3 * * *',
  expiration_days: 30,
  max_snapshots: 10,
  notify_mode: 'daily' as 'daily' | 'always' | 'failure' | 'never',
  notify_subject: '',
})

const sourceEndpoints = computed(() =>
  endpoints.value.filter((e) => e.role === 'source' || e.role === 'both'),
)
const destEndpoints = computed(() =>
  endpoints.value.filter(
    (e) => (e.role === 'destination' || e.role === 'both') && e.endpoint_type === 'qnap',
  ),
)

// Da un Synology si ricrea la struttura sotto la condivisa; dalle altre origini vale anche una sottocartella.
const soloNome = computed(() => {
  const origine = endpoints.value.find((e) => e.id === form.source_endpoint_id)
  return !!origine && origine.endpoint_type !== 'synology'
})
const destinazione = (p: string) => (soloNome.value ? normalizeQnapStagingPath(p) : normalizeQnapDestShare(p))

const sourceEndpointName = computed(
  () => sourceEndpoints.value.find((e) => e.id === form.source_endpoint_id)?.name || null,
)
const destEndpointName = computed(
  () => destEndpoints.value.find((e) => e.id === form.dest_endpoint_id)?.name || null,
)

const destStagingPaths = computed({
  get: () => (form.dest_staging_path ? [form.dest_staging_path] : []),
  set: (paths: string[]) => {
    form.dest_staging_path = paths[0] ? destinazione(paths[0]) : '/share/DATI'
  },
})

function resetForm() {
  form.name = ''
  form.source_endpoint_id = null
  form.dest_endpoint_id = null
  form.source_paths = []
  form.dest_staging_path = '/share/DATI'
  form.delete_on_dest = false
  form.exclude_presets = ['nas_snapshots', 'system_files']
  form.exclude_patterns = ''
  form.schedule = '0 2 * * *'
  form.schedule_config = { kind: 'daily', time: '02:00' }
  form.snapshot_schedule = '0 3 * * *'
  form.expiration_days = 30
  form.max_snapshots = 10
  form.notify_mode = 'daily'
  form.notify_subject = ''
  step.value = 1
  errorMsg.value = ''
}

function loadFromJob(job: FileReplicationJob) {
  const hint = (job.snapshot_policy_hint || {}) as Record<string, unknown>
  form.name = job.name
  form.source_endpoint_id = job.source_endpoint_id
  form.dest_endpoint_id = job.dest_endpoint_id
  form.source_paths = compactSourcePaths([...(job.source_paths || [])])
  form.dest_staging_path = job.dest_staging_path
  form.delete_on_dest = job.delete_on_dest
  form.exclude_presets = [...(job.exclude_presets || ['nas_snapshots', 'system_files'])]
  form.exclude_patterns = (job.exclude_patterns || []).join('\n')
  form.schedule = job.schedule || ''
  const jcfg = (job as any).schedule_config
  form.schedule_config =
    jcfg && jcfg.kind
      ? (jcfg as ScheduleConfig)
      : job.schedule
        ? { kind: 'advanced', cron: job.schedule }
        : { kind: 'manual' }
  form.snapshot_schedule = String(hint.schedule || '0 3 * * *')
  form.expiration_days = Number(hint.expiration_days || 30)
  form.max_snapshots = Number(hint.max_snapshots || 10)
  form.notify_mode = (job.notify_mode as typeof form.notify_mode) || 'daily'
  form.notify_subject = job.notify_subject || ''
  step.value = 1
  errorMsg.value = ''
}

function buildPayload(): Record<string, unknown> {
  return {
    name: form.name,
    source_paths: compactSourcePaths(form.source_paths),
    dest_staging_path: form.dest_staging_path,
    delete_on_dest: form.delete_on_dest,
    exclude_presets: form.exclude_presets,
    exclude_patterns: form.exclude_patterns
      .split('\n')
      .map((s) => s.trim())
      .filter(Boolean),
    schedule: form.schedule || null,
    schedule_config: form.schedule_config,
    notify_mode: form.notify_mode,
    notify_subject: form.notify_subject.trim() || null,
    snapshot_policy_hint: {
      schedule: form.snapshot_schedule,
      expiration_days: form.expiration_days,
      max_snapshots: form.max_snapshots,
      only_if_modified: true,
      protection: 'prohibit_recycle_and_delete_until_expired',
      retention_mode: 'smart_versioning',
    },
  }
}

async function loadEndpoints() {
  const { data } = await fileEndpointsApi.list()
  endpoints.value = data
}

async function submit() {
  if (!form.source_endpoint_id || !form.dest_endpoint_id || !form.source_paths.length) return
  saving.value = true
  errorMsg.value = ''
  try {
    const payload = buildPayload()
    if (isEdit.value && props.job) {
      await fileReplicationApi.update(props.job.id, payload)
    } else {
      await fileReplicationApi.create({
        ...payload,
        source_endpoint_id: form.source_endpoint_id,
        dest_endpoint_id: form.dest_endpoint_id,
      })
    }
    emit('saved')
    if (!isEdit.value) resetForm()
  } catch (e: unknown) {
    if (axios.isAxiosError(e)) {
      const detail = e.response?.data?.detail
      errorMsg.value = typeof detail === 'string' ? detail : e.message
    } else {
      errorMsg.value = e instanceof Error ? e.message : t('fileJob.erroreSalva')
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
  },
  { immediate: true },
)

onMounted(loadEndpoints)
</script>

<template>
  <div class="wiz-overlay" @click.self="$emit('close')">
    <div class="wiz fr-wiz">
      <header class="wiz-head">
        <h2>{{ isEdit ? t('fileJob.modifica') : t('fileJob.nuovo') }}</h2>
        <button type="button" class="btn btn-sm btn-icon" :title="t('comune.chiudi')" :aria-label="t('comune.chiudi')" @click="$emit('close')"><Icon name="x" :size="16" /></button>
      </header>

      <nav class="wiz-steps">
        <span v-for="n in 4" :key="n" class="wiz-step" :class="{ active: step === n, done: step > n }">
          <span class="wiz-step-num">{{ n }}</span>
          <span class="wiz-step-label">{{ t(`fileJob.p${n}`) }}</span>
        </span>
      </nav>

      <div v-show="step === 1" class="wiz-body">
        <div class="wiz-grid">
        <div class="form-group">
          <label>{{ t('fileJob.nome') }}</label>
          <input v-model="form.name" class="form-input" />
        </div>
        <div class="form-group">
          <label>{{ t('fileJob.epOrigine') }}</label>
          <select v-model="form.source_endpoint_id" class="form-input" :disabled="isEdit">
            <option :value="null" disabled>{{ t('comune.seleziona') }}</option>
            <option v-for="ep in sourceEndpoints" :key="ep.id" :value="ep.id">
              {{ ep.name || ep.host }} ({{ ep.endpoint_type }})
            </option>
          </select>
          <small v-if="isEdit" class="wiz-hint">{{ t('fileJob.epOrigineFisso') }}</small>
        </div>
        </div>
      </div>

      <div v-show="step === 2" class="wiz-body">
        <FolderBrowser
          v-model="form.source_paths"
          :endpoint-id="form.source_endpoint_id"
          :exclude-presets="form.exclude_presets"
        />
        <p class="wiz-hint mt-2">
          <i18n-t keypath="fileJob.cartelleNota" tag="span"><template #a><strong>#snapshot</strong></template><template #b><strong>@Snapshot</strong></template><template #c><strong>#recycle</strong></template></i18n-t>
        </p>
      </div>

      <div v-show="step === 3" class="wiz-body">
        <div class="form-group">
          <label>{{ t('fileJob.epDest') }}</label>
          <select v-model="form.dest_endpoint_id" class="form-input" :disabled="isEdit">
            <option :value="null" disabled>{{ t('comune.seleziona') }}</option>
            <option v-for="ep in destEndpoints" :key="ep.id" :value="ep.id">
              {{ ep.name || ep.host }}
            </option>
          </select>
          <small v-if="isEdit" class="wiz-hint">{{ t('fileJob.epDestFisso') }}</small>
        </div>
        <div class="form-group">
          <label>{{ t('fileJob.shareDest') }}</label>
          <FolderBrowser
            v-model="destStagingPaths"
            :endpoint-id="form.dest_endpoint_id"
            :exclude-presets="form.exclude_presets"
            mode="single"
            normalize-qnap-paths
            :share-only="!soloNome"
            :hint="t(soloNome ? 'fileJob.cartellaAiuto' : 'fileJob.shareAiuto')"
          />
          <small class="wiz-hint">
            {{ t(soloNome ? 'fileJob.cartellaAiuto' : 'fileJob.shareNota') }}
          </small>
        </div>
        <FileReplPathMapping
          v-if="form.source_paths.length"
          class="mt-2"
          show-header
          :source-paths="form.source_paths"
          :dest-share-path="form.dest_staging_path"
          :solo-nome="soloNome"
          :source-label="sourceEndpointName"
          :dest-label="destEndpointName"
        />
      </div>

      <div v-show="step === 4" class="wiz-body">
        <FileReplPathMapping
          v-if="form.source_paths.length"
          class="mb-2"
          compact
          show-header
          :source-paths="form.source_paths"
          :dest-share-path="form.dest_staging_path"
          :solo-nome="soloNome"
          :source-label="sourceEndpointName"
          :dest-label="destEndpointName"
        />
        <div class="wiz-checks">
        <label class="checkbox-label">
          <input v-model="form.delete_on_dest" type="checkbox" />
          {{ t('fileJob.mirror') }}
          <InfoTip :text="t('fileJob.esclusioniNota', { elenco: '#snapshot, @Snapshot, #recycle, @eaDir' })" />
        </label>
        </div>
        <div class="form-group mt-3">
          <label>{{ t('fileJob.quando') }}</label>
          <ScheduleEditor v-model="form.schedule_config" @cron="form.schedule = $event" />
        </div>
        <div class="wiz-grid">
        <div class="form-group">
          <label>{{ t('fileJob.notifiche') }} <InfoTip :text="t('fileJob.notNota')" /></label>
          <select v-model="form.notify_mode" class="form-input">
            <option value="daily">{{ t('fileJob.nDaily') }}</option>
            <option value="failure">{{ t('fileJob.nFailure') }}</option>
            <option value="always">{{ t('fileJob.nAlways') }}</option>
            <option value="never">{{ t('fileJob.nNever') }}</option>
          </select>
        </div>
        <div class="form-group">
          <label>{{ t('fileJob.oggetto') }}</label>
          <input v-model="form.notify_subject" type="text" class="form-input" :placeholder="t('fileJob.segnOggetto')" />
        </div>
        </div>
        <details class="fold">
          <summary>{{ t('jobModale.avanzate') }}</summary>
          <div class="fold-body">
            <div class="form-group">
              <label>{{ t('fileJob.escludi') }}</label>
              <textarea v-model="form.exclude_patterns" class="form-input" rows="3" />
            </div>
          </div>
        </details>

        <QnapImmutabilityHint
          :snapshot-schedule="form.snapshot_schedule"
          :expiration-days="form.expiration_days"
          :max-snapshots="form.max_snapshots"
        />
      </div>

      <p v-if="errorMsg" class="wiz-error">{{ errorMsg }}</p>

      <footer class="wiz-foot">
        <button type="button" class="btn btn-secondary btn-sm" @click="$emit('close')">{{ t('comune.annulla') }}</button>
        <button type="button" class="btn btn-secondary btn-sm" :disabled="step === 1" @click="step--">
          <Icon name="chevron-left" :size="14" /> {{ t('comune.indietro') }}
        </button>
        <button v-if="step < 4" type="button" class="btn btn-primary btn-sm" :disabled="step === 1 && (!form.name.trim() || !form.source_endpoint_id)" @click="step++">
          {{ t('comune.avanti') }} <Icon name="chevron-right" :size="14" />
        </button>
        <button
          v-else
          type="button"
          class="btn btn-primary btn-sm"
          :disabled="saving || !form.name || !form.source_paths.length"
          @click="submit"
        >
          <Icon name="check" :size="14" />
          {{ saving ? t('comune.salvataggio') : isEdit ? t('comune.salvaModifiche') : t('fileJob.crea') }}
        </button>
      </footer>
    </div>
  </div>
</template>

<style scoped>
/* Cornice, passi, campi e piede stanno in style.css (.wiz-*, 3.42.0). */
.fr-wiz { --wiz-w: 760px; }
.mt-2 { margin-top: var(--space-2); }
.mt-3 { margin-top: var(--space-3); }
.mb-2 { margin-bottom: var(--space-2); }
.d-block { display: block; }
.wiz-hint { display: block; margin-top: 2px; }
</style>
