<script setup lang="ts">
import axios from 'axios'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import FolderBrowser from '../file-replication/FolderBrowser.vue'
import FileReplPathMapping from '../file-replication/FileReplPathMapping.vue'
import QnapImmutabilityHint from '../file-replication/QnapImmutabilityHint.vue'
import CosaSiCopia from './CosaSiCopia.vue'
import DirittiOrigine from './DirittiOrigine.vue'
import ScheduleEditor from '../jobs/ScheduleEditor.vue'
import type { ScheduleConfig } from '../../services/schedule'
import { fileEndpointsApi, type FileEndpoint } from '../../services/fileEndpoints'
import {
  nasSyncApi,
  type EndpointCapabilities,
  type NasSyncJob,
  type PreflightCheck,
} from '../../services/nasSync'
import { normalizeQnapDestShare, normalizeQnapStagingPath } from '../../utils/qnapPath'
import { compactSourcePaths } from '../../utils/pathSelection'
import { useI18n } from 'vue-i18n'
import Icon from '../ui/Icon.vue'
import InfoTip from '../ui/InfoTip.vue'

const { t } = useI18n()

const props = defineProps<{
  job?: NasSyncJob | null
  // Aperto dalla voce «NAS→S3» del menu: la destinazione è solo un bucket.
  soloS3?: boolean
  // Dalla mappa del NAS: origine e cartelle già scelte.
  iniziale?: { endpointId: number; percorsi: string[] } | null
}>()

const emit = defineEmits<{ saved: []; close: [] }>()

const isEdit = computed(() => !!props.job?.id)

const step = ref(1)
const endpoints = ref<FileEndpoint[]>([])
const endpointCaps = ref<Record<number, EndpointCapabilities>>({})
const saving = ref(false)
const errorMsg = ref('')

const preflightChecks = ref<PreflightCheck[]>([])
const preflightRunning = ref(false)
const diritti = ref<InstanceType<typeof DirittiOrigine> | null>(null)
const inCorso = computed(() => props.job?.current_status === 'running')

const form = reactive({
  name: '',
  source_endpoint_id: null as number | null,
  dest_endpoint_id: null as number | null,
  source_paths: [] as string[],
  dest_base_path: '/share/DATI',
  sync_method: 'auto' as 'auto' | 'direct_rsync' | 'rclone_smb',
  delete_on_dest: false,
  rclone_size_only: false,
  exclude_presets: ['nas_snapshots', 'system_files'] as string[],
  exclude_patterns: '',
  bandwidth_limit_kb: null as number | null,
  schedule: '0 2 * * *' as string | null,
  schedule_config: { kind: 'daily', time: '02:00' } as ScheduleConfig,
  snapshot_schedule: '0 3 * * *',
  expiration_days: 30,
  max_snapshots: 10,
  notify_mode: 'daily' as 'daily' | 'always' | 'failure' | 'never',
  notify_subject: '',
})

// In modifica l'origine del job si vede sempre, anche se il suo ruolo è un altro
// (job spostati a mano su un'altra origine: DTS, 28/12/2026).
const sourceEndpoints = computed(() =>
  endpoints.value.filter(
    (e) => e.role === 'source' || e.role === 'both' || (isEdit.value && e.id === form.source_endpoint_id),
  ),
)
const destEndpoints = computed(() =>
  endpoints.value.filter((e) => {
    if (e.role !== 'destination' && e.role !== 'both') return false
    const caps = endpointCaps.value[e.id]
    if (!caps) return false
    // In creazione ogni voce del menu ha le sue destinazioni; in modifica si vedono tutte.
    if (!isEdit.value) return props.soloS3 ? !!caps.s3 : !caps.s3 && (caps.rsync_dest || caps.smb)
    return caps.rsync_dest || caps.smb || !!caps.s3
  }),
)

const sourceEndpoint = computed(() => endpoints.value.find((e) => e.id === form.source_endpoint_id) || null)
const destEndpoint = computed(() => endpoints.value.find((e) => e.id === form.dest_endpoint_id) || null)
const patterns = computed(() => form.exclude_patterns.split('\n').map((s) => s.trim()).filter(Boolean))

const destShare = computed(() => normalizeQnapDestShare(form.dest_base_path))

const sourceEndpointName = computed(
  () => sourceEndpoints.value.find((e) => e.id === form.source_endpoint_id)?.name || null,
)
const destEndpointName = computed(
  () => destEndpoints.value.find((e) => e.id === form.dest_endpoint_id)?.name || null,
)
const destEndpointType = computed(
  () => endpoints.value.find((e) => e.id === form.dest_endpoint_id)?.endpoint_type || null,
)

const versoS3 = computed(() => destEndpointType.value === 's3')
// Stessa regola del server (destinazione_s3.py): la cartella nel bucket viene dal nome del job.
const cartellaBucket = computed(() => {
  if (isEdit.value) return form.dest_base_path.replace(/^\/+/, '')
  return form.name
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 60)
    .replace(/-+$/g, '')
})
watch(versoS3, (s3, prima) => {
  if (isEdit.value) return
  if (s3) form.dest_base_path = '/'
  else if (prima) form.dest_base_path = '/share/DATI'
})

const destBasePaths = computed({
  get: () => (form.dest_base_path ? [form.dest_base_path] : []),
  set: (paths: string[]) => {
    form.dest_base_path = paths[0] ? normalizeQnapStagingPath(paths[0]) : '/share/DATI'
  },
})

const engineHint = computed(() => {
  const src = endpointCaps.value[form.source_endpoint_id ?? -1]
  const dst = endpointCaps.value[form.dest_endpoint_id ?? -1]
  if (!src || !dst) return ''
  if (dst.s3) return t('nasJob.usaS3')
  if (form.sync_method === 'auto') {
    if (src.rsync_source && dst.rsync_dest)
      return t('nasJob.usaRsync')
    return (
      t('nasJob.usaRclone') + ' ' +
      (src.reasons.rsync_source || dst.reasons.rsync_dest || '')
    )
  }
  return ''
})

function resetForm() {
  form.name = ''
  form.source_endpoint_id = null
  form.dest_endpoint_id = null
  form.source_paths = []
  form.dest_base_path = '/share/DATI'
  form.sync_method = 'auto'
  form.delete_on_dest = false
  form.rclone_size_only = false
  form.exclude_presets = ['nas_snapshots', 'system_files']
  form.exclude_patterns = ''
  form.bandwidth_limit_kb = null
  form.schedule = '0 2 * * *'
  form.schedule_config = { kind: 'daily', time: '02:00' }
  form.snapshot_schedule = '0 3 * * *'
  form.expiration_days = 30
  form.max_snapshots = 10
  form.notify_mode = 'daily'
  form.notify_subject = ''
  step.value = 1
  errorMsg.value = ''
  preflightChecks.value = []
}

function loadFromJob(job: NasSyncJob) {
  const hint = (job.snapshot_policy_hint || {}) as Record<string, unknown>
  form.name = job.name
  form.source_endpoint_id = job.source_endpoint_id
  form.dest_endpoint_id = job.dest_endpoint_id
  form.source_paths = compactSourcePaths([...(job.source_paths || [])])
  form.dest_base_path =
    job.resolved_engine === 'rclone_s3' ? job.dest_base_path : normalizeQnapStagingPath(job.dest_base_path)
  form.sync_method = job.sync_method || 'auto'
  form.delete_on_dest = job.delete_on_dest
  form.rclone_size_only = Boolean(job.rclone_size_only)
  form.exclude_presets = [...(job.exclude_presets || ['nas_snapshots', 'system_files'])]
  form.exclude_patterns = (job.exclude_patterns || []).join('\n')
  form.bandwidth_limit_kb = job.bandwidth_limit_kb ?? null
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
  preflightChecks.value = []
}

function buildPayload(): Record<string, unknown> {
  return {
    name: form.name,
    source_paths: compactSourcePaths(form.source_paths),
    dest_base_path: form.dest_base_path,
    sync_method: form.sync_method,
    delete_on_dest: form.delete_on_dest,
    rclone_size_only: form.rclone_size_only,
    exclude_presets: form.exclude_presets,
    exclude_patterns: patterns.value,
    bandwidth_limit_kb: form.bandwidth_limit_kb,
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
  await Promise.all(
    data.map(async (ep) => {
      try {
        const { data: caps } = await nasSyncApi.capabilities(ep.id)
        endpointCaps.value[ep.id] = caps
      } catch {
        /* endpoint senza capacità: escluso dai filtri */
      }
    }),
  )
}

async function runPreflight() {
  if (!props.job?.id) return
  preflightRunning.value = true
  try {
    const { data } = await nasSyncApi.preflight(props.job.id)
    preflightChecks.value = data
  } finally {
    preflightRunning.value = false
  }
}

async function submit() {
  if (!form.source_endpoint_id || !form.dest_endpoint_id || !form.source_paths.length) return
  saving.value = true
  errorMsg.value = ''
  try {
    // Prima di salvare si guarda se l'utente legge davvero quello che si vuole copiare.
    const cambiata = !isEdit.value || form.source_endpoint_id !== props.job?.source_endpoint_id ||
      form.source_paths.join('\n') !== compactSourcePaths([...(props.job?.source_paths || [])]).join('\n')
    if (cambiata && diritti.value) {
      const fuori = await diritti.value.riepilogo()
      const domanda = fuori === null ? t('diritti.confIgnoto') : fuori > 0 ? t('diritti.confChiuse', { n: fuori }) : ''
      if (domanda && !confirm(domanda)) { step.value = 2; return }
    }
    const payload = buildPayload()
    if (isEdit.value && props.job) {
      if (form.source_endpoint_id !== props.job.source_endpoint_id) payload.source_endpoint_id = form.source_endpoint_id
      await nasSyncApi.update(props.job.id, payload)
    } else {
      await nasSyncApi.create({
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
    else {
      resetForm()
      if (props.iniziale) {
        form.source_endpoint_id = props.iniziale.endpointId
        form.source_paths = compactSourcePaths([...props.iniziale.percorsi])
      }
    }
  },
  { immediate: true },
)

onMounted(loadEndpoints)
</script>

<template>
  <div class="wiz-overlay" @click.self="$emit('close')">
    <div class="wiz ns-wiz">
      <header class="wiz-head">
        <h2>{{ isEdit ? t('nasJob.modifica') : soloS3 ? t('nasJob.nuovoS3') : t('nasJob.nuovo') }}</h2>
        <button type="button" class="btn btn-sm btn-icon" :title="t('comune.chiudi')" :aria-label="t('comune.chiudi')" @click="$emit('close')"><Icon name="x" :size="16" /></button>
      </header>

      <nav class="wiz-steps">
        <span v-for="n in 4" :key="n" class="wiz-step" :class="{ active: step === n, done: step > n }">
          <span class="wiz-step-num">{{ n }}</span>
          <span class="wiz-step-label">{{ t(`fileJob.p${n}`) }}</span>
        </span>
      </nav>

      <div v-show="step === 1" class="wiz-body">
        <!-- In modifica si vede subito cosa si copia, senza cercarlo nei passi. -->
        <CosaSiCopia
          v-if="isEdit"
          v-model="form.source_paths"
          :origine="sourceEndpoint"
          :destinazione="destEndpoint"
          :base="versoS3 ? cartellaBucket : form.dest_base_path"
        />
        <div class="wiz-grid">
        <div class="form-group">
          <label>{{ t('fileJob.nome') }}</label>
          <input v-model="form.name" class="form-input" />
        </div>
        <div class="form-group">
          <label>{{ t('fileJob.epOrigine') }}</label>
          <select v-model="form.source_endpoint_id" class="form-input" :disabled="inCorso">
            <option :value="null" disabled>{{ t('comune.seleziona') }}</option>
            <option v-for="ep in sourceEndpoints" :key="ep.id" :value="ep.id">
              {{ ep.name || ep.host }} — {{ ep.username }}@{{ ep.host }}
            </option>
          </select>
          <small v-if="inCorso" class="wiz-hint">{{ t('nasJob.origineInCorso') }}</small>
          <small v-else-if="isEdit" class="wiz-hint">{{ t('nasJob.origineCambia') }}</small>
          <p v-if="sourceEndpoint?.username === 'root'" class="text-warning">⚠ {{ t('diritti.root', { host: sourceEndpoint.host }) }}</p>
        </div>
        </div>
      </div>

      <div v-show="step === 2" class="wiz-body">
        <CosaSiCopia
          v-model="form.source_paths"
          :origine="sourceEndpoint"
          :destinazione="destEndpoint"
          :base="versoS3 ? cartellaBucket : form.dest_base_path"
        />
        <FolderBrowser
          v-model="form.source_paths"
          :endpoint-id="form.source_endpoint_id"
          :exclude-presets="form.exclude_presets"
        />
        <DirittiOrigine
          ref="diritti"
          :endpoint-id="form.source_endpoint_id"
          :percorsi="form.source_paths"
          :exclude-presets="form.exclude_presets"
          :exclude-patterns="patterns"
        />
        <p class="wiz-hint mt-2">
          <i18n-t keypath="nasJob.cartelleNota" tag="span"><template #a><strong>#snapshot</strong></template><template #b><strong>@Snapshot</strong></template><template #c><strong>#recycle</strong></template></i18n-t>
        </p>
        <p class="wiz-hint">
          {{ t('nasJob.nonDoppio') }}
        </p>
      </div>

      <div v-show="step === 3" class="wiz-body">
        <div class="form-group">
          <label>{{ t('nasJob.epDest') }}</label>
          <select v-model="form.dest_endpoint_id" class="form-input" :disabled="isEdit">
            <option :value="null" disabled>{{ t('comune.seleziona') }}</option>
            <option v-for="ep in destEndpoints" :key="ep.id" :value="ep.id">
              {{ ep.name || ep.host }}
            </option>
          </select>
          <small v-if="isEdit" class="wiz-hint">{{ t('fileJob.epDestFisso') }}</small>
          <small v-else-if="soloS3 && !destEndpoints.length" class="wiz-hint">{{ t('nasJob.nessunBucket') }}</small>
        </div>
        <div v-if="versoS3" class="form-group">
          <label>{{ t('nasJob.cartellaBucket') }}</label>
          <input :value="cartellaBucket || '—'" class="form-input" readonly />
          <small class="wiz-hint">{{ t('nasJob.cartellaBucketNota') }}</small>
        </div>
        <div v-else class="form-group">
          <label>{{ t('nasJob.percorsoBase') }}</label>
          <FolderBrowser
            v-model="destBasePaths"
            :endpoint-id="form.dest_endpoint_id"
            :exclude-presets="form.exclude_presets"
            mode="single"
            normalize-qnap-paths
            share-only
            :hint="t('nasJob.shareAiuto')"
          />
          <small class="wiz-hint">
            {{ t('nasJob.shareNota') }}
          </small>
        </div>
        <FileReplPathMapping
          v-if="form.source_paths.length && !versoS3"
          class="mt-2"
          show-header
          :source-paths="form.source_paths"
          :dest-share-path="destShare"
          :source-label="sourceEndpointName"
          :dest-label="destEndpointName"
        />
      </div>

      <div v-show="step === 4" class="wiz-body">
        <div class="engine-panel">
          <label class="ns-label">{{ t('nasJob.motore') }}</label>
          <select v-if="!versoS3" v-model="form.sync_method" class="form-input">
            <option value="auto">{{ t('nasJob.mAuto') }}</option>
            <option value="direct_rsync">{{ t('nasJob.mRsync') }}</option>
            <option value="rclone_smb">{{ t('nasJob.mRclone') }}</option>
          </select>
          <p v-if="engineHint" class="wiz-hint">{{ engineHint }}</p>
          <button
            v-if="isEdit"
            type="button"
            class="btn btn-sm btn-secondary mt-2"
            :disabled="preflightRunning"
            @click="runPreflight"
          >
            {{ preflightRunning ? t('nasJob.verificaInCorso') : t('nasJob.verifica') }}
          </button>
          <ul v-if="preflightChecks.length" class="preflight-list">
            <li v-for="c in preflightChecks" :key="c.check"
                :class="c.ok ? 'text-success' : 'text-danger'">
              {{ c.ok ? '✓' : '✗' }} {{ c.message }}
              <small v-if="c.hint" class="d-block text-muted">{{ c.hint }}</small>
            </li>
          </ul>
        </div>

        <FileReplPathMapping
          v-if="form.source_paths.length"
          class="mb-2"
          compact
          show-header
          :source-paths="form.source_paths"
          :dest-share-path="destShare"
          :source-label="sourceEndpointName"
          :dest-label="destEndpointName"
        />
        <div class="wiz-checks">
        <label class="checkbox-label">
          <input v-model="form.delete_on_dest" type="checkbox" />
          {{ t('nasJob.mirror') }}
          <InfoTip :text="t('nasJob.esclusioniNota', { elenco: '#snapshot, @Snapshot, #recycle, @eaDir' })" />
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
          <input v-model="form.notify_subject" type="text" class="form-input" :placeholder="t('nasJob.segnOggetto')" />
        </div>
        </div>
        <details class="fold">
          <summary>{{ t('jobModale.avanzate') }}</summary>
          <div class="fold-body">
            <label v-if="form.sync_method !== 'direct_rsync'" class="checkbox-label mb-2">
              <input v-model="form.rclone_size_only" type="checkbox" />
              {{ t('nasJob.sizeOnly') }}
              <InfoTip :text="t('nasJob.rcloneNota', { a: '--no-traverse', b: '--fast-list' })" />
            </label>
            <div class="wiz-grid">
              <div class="form-group">
                <label>{{ t('nasJob.banda') }}</label>
                <input v-model.number="form.bandwidth_limit_kb" type="number" class="form-input" />
              </div>
              <div class="form-group field-full">
                <label>{{ t('fileJob.escludi') }}</label>
                <textarea v-model="form.exclude_patterns" class="form-input" rows="3" />
              </div>
            </div>
          </div>
        </details>

        <QnapImmutabilityHint
          v-if="destEndpointType === 'qnap'"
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
.ns-wiz { --wiz-w: 760px; }
.mt-2 { margin-top: var(--space-2); }
.mt-3 { margin-top: var(--space-3); }
.mb-2 { margin-bottom: var(--space-2); }
.d-block { display: block; }
.wiz-hint { display: block; margin-top: 2px; }
.engine-panel { margin-bottom: var(--space-3); }
.ns-label { display: block; margin-bottom: 3px; font-size: var(--t-small); font-weight: 600; color: var(--color-text-secondary); }
.preflight-list { list-style: none; padding: 6px 0 0; margin: 0; font-size: var(--t-small); }
.text-success { color: var(--color-success-fg); }
.text-danger { color: var(--color-danger-fg); }
.text-warning { color: var(--color-warning-fg); margin: 6px 0 0; }
</style>
