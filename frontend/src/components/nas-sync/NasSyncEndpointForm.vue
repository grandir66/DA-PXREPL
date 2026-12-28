<script setup lang="ts">
import axios from 'axios'
import { computed, reactive, ref, watch } from 'vue'
import { fileEndpointsApi, type FileEndpoint } from '../../services/fileEndpoints'
import { nasSyncApi, type EndpointCapabilities } from '../../services/nasSync'
import { useI18n } from 'vue-i18n'

const { t } = useI18n()

const props = defineProps<{
  endpoint?: FileEndpoint | null
}>()

const emit = defineEmits<{ saved: [endpoint: FileEndpoint]; cancel: [] }>()

const isEdit = computed(() => !!props.endpoint?.id)

const form = reactive({
  name: '',
  endpoint_type: 'synology' as FileEndpoint['endpoint_type'],
  role: 'source',
  host: '',
  port: 5001,
  protocol: 'api',
  username: '',
  password: '',
  ssh_key_path: '',
  domain: '',
  base_path: '',
  verify_ssl: false,
  use_https: false,
  ssh_port: 22,
  leggi_con_sudo: false,
  senza_ssh: false,
  rsync_module: '',
  rsync_user: '',
  rsync_password: '',
  rsync_port: 873,
  region: '',
  blocco_modo: 'COMPLIANCE',
  blocco_giorni: 30,
  scadenza_giorni: 90,
})

const eS3 = computed(() => form.endpoint_type === 's3')
const bloccoInCorso = ref(false)

async function impostaScadenza() {
  const id = props.endpoint?.id
  if (!id) return
  const giorni = Number(form.scadenza_giorni) || 0
  const domanda = giorni
    ? t('nasEndpoint.s3ScadConferma', { giorni })
    : t('nasEndpoint.s3ScadTogli')
  if (!window.confirm(domanda)) return
  bloccoInCorso.value = true
  errorMsg.value = ''
  try {
    await fileEndpointsApi.impostaScadenzaS3(id, giorni)
    await testConnection()
  } catch (e: unknown) {
    if (axios.isAxiosError(e)) {
      const detail = e.response?.data?.detail
      errorMsg.value = typeof detail === 'string' ? detail : e.message
    } else {
      errorMsg.value = e instanceof Error ? e.message : t('endpoint.provaFallita')
    }
  } finally {
    bloccoInCorso.value = false
  }
}

async function impostaBlocco() {
  const id = props.endpoint?.id
  if (!id) return
  if (!window.confirm(t('nasEndpoint.s3Conferma', { modo: form.blocco_modo, giorni: form.blocco_giorni }))) return
  bloccoInCorso.value = true
  errorMsg.value = ''
  try {
    await fileEndpointsApi.impostaBloccoS3(id, form.blocco_modo, form.blocco_giorni)
    await testConnection()
  } catch (e: unknown) {
    if (axios.isAxiosError(e)) {
      const detail = e.response?.data?.detail
      errorMsg.value = typeof detail === 'string' ? detail : e.message
    } else {
      errorMsg.value = e instanceof Error ? e.message : t('endpoint.provaFallita')
    }
  } finally {
    bloccoInCorso.value = false
  }
}

const saving = ref(false)
const testing = ref(false)
const testMsg = ref('')
const testOk = ref<boolean | null>(null)
const errorMsg = ref('')
const caps = ref<EndpointCapabilities | null>(null)

function resetForm() {
  form.name = ''
  form.endpoint_type = 'synology'
  form.role = 'source'
  form.host = ''
  form.port = 5001
  form.protocol = 'api'
  form.username = ''
  form.password = ''
  form.ssh_key_path = ''
  form.domain = ''
  form.base_path = ''
  form.verify_ssl = false
  form.use_https = false
  form.ssh_port = 22
  form.leggi_con_sudo = false
  form.senza_ssh = false
  form.rsync_module = ''
  form.rsync_user = ''
  form.rsync_password = ''
  form.rsync_port = 873
  form.region = ''
  testMsg.value = ''
  testOk.value = null
  errorMsg.value = ''
  caps.value = null
}

function loadFromEndpoint(ep: FileEndpoint) {
  form.name = ep.name
  form.endpoint_type = ep.endpoint_type
  form.role = ep.role
  form.host = ep.host
  form.port = ep.port
  form.protocol = ep.protocol
  form.username = ep.username
  form.password = ''
  form.ssh_key_path = ep.ssh_key_path || ''
  form.domain = ep.domain || ''
  form.base_path = ep.base_path || ''
  const extra = (ep.extra_config || {}) as {
    verify_ssl?: boolean
    use_https?: boolean
    ssh_port?: number
    leggi_con_sudo?: boolean
    senza_ssh?: boolean
    rsync_module?: string
    rsync_user?: string
    rsync_port?: number
    region?: string
  }
  form.verify_ssl = Boolean(extra.verify_ssl)
  form.use_https = Boolean(extra.use_https)
  form.ssh_port = extra.ssh_port ?? 22
  form.leggi_con_sudo = Boolean(extra.leggi_con_sudo)
  form.senza_ssh = Boolean(extra.senza_ssh)
  form.rsync_module = extra.rsync_module ?? ''
  form.rsync_user = extra.rsync_user ?? ''
  form.rsync_port = extra.rsync_port ?? 873
  form.rsync_password = ''
  form.region = extra.region ?? ''
  testMsg.value = ep.last_test_message || ''
  testOk.value = ep.last_test_status === 'success' ? true : ep.last_test_status === 'failed' ? false : null
  errorMsg.value = ''
}

async function loadCaps(id: number) {
  const { data } = await nasSyncApi.capabilities(id)
  caps.value = data
}

watch(
  () => props.endpoint,
  (ep) => {
    if (ep) {
      loadFromEndpoint(ep)
      if (ep.id) loadCaps(ep.id)
    } else {
      resetForm()
    }
  },
  { immediate: true },
)

function onTypeChange() {
  if (isEdit.value) return
  const defaults: Record<string, { port: number; protocol: string }> = {
    synology: { port: 5001, protocol: 'api' },
    qnap: { port: 8080, protocol: 'api' },
    linux: { port: 22, protocol: 'ssh' },
    windows: { port: 445, protocol: 'smb' },
    s3: { port: 443, protocol: 's3' },
  }
  const d = defaults[form.endpoint_type]!
  form.port = d.port
  form.protocol = d.protocol
  if (eS3.value) form.role = 'destination'
}

async function save() {
  saving.value = true
  errorMsg.value = ''
  try {
    const payload: Record<string, unknown> = {
      name: form.name,
      role: form.role,
      host: form.host,
      port: form.port,
      protocol: form.protocol,
      username: form.username,
      ssh_key_path: form.ssh_key_path || null,
      domain: form.domain || null,
      base_path: form.base_path || null,
    }
    if (form.endpoint_type === 'synology' || form.endpoint_type === 'qnap') {
      const existingExtra =
        isEdit.value && props.endpoint ? { ...(props.endpoint.extra_config || {}) } : {}
      payload.extra_config = {
        ...existingExtra,
        verify_ssl: form.verify_ssl,
        ...(form.endpoint_type === 'qnap' ? { use_https: form.use_https } : {}),
      }
    }
    if (eS3.value) {
      const existingExtra =
        isEdit.value && props.endpoint ? { ...(props.endpoint.extra_config || {}) } : {}
      payload.extra_config = { ...existingExtra, region: form.region.trim() || 'us-east-1' }
      payload.base_path = form.base_path.trim()
      payload.host = form.host.trim().replace(/^https?:\/\//, '').replace(/\/+$/, '')
      payload.role = 'destination'
    }
    if (form.password) payload.password = form.password

    let data: FileEndpoint
    if (isEdit.value && props.endpoint) {
      ;({ data } = await fileEndpointsApi.update(props.endpoint.id, payload))
    } else {
      payload.endpoint_type = form.endpoint_type
      if (!form.password) {
        errorMsg.value = t('endpoint.servePassword')
        return
      }
      payload.password = form.password
      ;({ data } = await fileEndpointsApi.create(payload))
    }
    if (form.endpoint_type !== 'windows' && !eS3.value) {
      await nasSyncApi.setRsyncConfig(data.id, {
        ssh_port: form.ssh_port || null,
        leggi_con_sudo: form.leggi_con_sudo && !form.senza_ssh && form.username !== 'root',
        senza_ssh: form.senza_ssh && form.endpoint_type !== 'linux',
        rsync_module: form.rsync_module || null,
        rsync_user: form.rsync_user || null,
        rsync_password: form.rsync_password || null,
        rsync_port: form.rsync_port || null,
      })
    }
    await loadCaps(data.id)
    emit('saved', data)
    if (!isEdit.value) resetForm()
  } catch (e: unknown) {
    if (axios.isAxiosError(e)) {
      const detail = e.response?.data?.detail
      errorMsg.value = typeof detail === 'string' ? detail : e.message
    } else {
      errorMsg.value = e instanceof Error ? e.message : t('comune.erroreSalvataggio')
    }
  } finally {
    saving.value = false
  }
}

async function testConnection() {
  const id = props.endpoint?.id
  if (!id) {
    errorMsg.value = t('endpoint.primaSalva')
    return
  }
  testing.value = true
  testMsg.value = ''
  errorMsg.value = ''
  try {
    const { data } = await fileEndpointsApi.test(id)
    testOk.value = data.success
    testMsg.value = data.message
  } catch (e: unknown) {
    testOk.value = false
    if (axios.isAxiosError(e)) {
      const detail = e.response?.data?.detail
      testMsg.value = typeof detail === 'string' ? detail : e.message
    } else {
      testMsg.value = e instanceof Error ? e.message : t('endpoint.provaFallita')
    }
  } finally {
    testing.value = false
  }
}
</script>

<template>
  <div class="card mb-4">
    <div class="card-header ep-header">
      <h3>{{ isEdit ? t('endpoint.modifica') : t('endpoint.nuovo') }}</h3>
      <button type="button" class="btn btn-sm btn-secondary" @click="emit('cancel')">{{ t('comune.chiudi') }}</button>
    </div>
    <div class="card-body grid-2">
      <div class="form-group">
        <label>{{ t('comune.nome') }}</label>
        <input v-model="form.name" class="form-input" required />
      </div>
      <div class="form-group">
        <label>{{ t('comune.tipo') }}</label>
        <select
          v-model="form.endpoint_type"
          class="form-input"
          :disabled="isEdit"
          @change="onTypeChange"
        >
          <option value="synology">Synology DSM</option>
          <option value="qnap">QNAP QuTS hero</option>
          <option value="linux">{{ t('endpoint.linux') }}</option>
          <option value="windows">Windows (SMB)</option>
          <option value="s3">{{ t('nasEndpoint.s3Tipo') }}</option>
        </select>
      </div>
      <div class="form-group">
        <label>{{ t('comune.ruolo') }}</label>
        <select v-model="form.role" class="form-input" :disabled="eS3">
          <option value="source">{{ t('endpoint.rOrigine') }}</option>
          <option value="destination">{{ t('nasEndpoint.rDest') }}</option>
          <option value="both">{{ t('endpoint.rEntrambi') }}</option>
        </select>
      </div>
      <div class="form-group">
        <label>{{ eS3 ? t('nasEndpoint.s3Servizio') : t('comune.host') }}</label>
        <input v-model="form.host" class="form-input" :placeholder="eS3 ? 's3.eu-central-1.wasabisys.com' : '192.168.1.10'" required />
        <small class="text-muted">{{ eS3 ? t('nasEndpoint.s3ServizioNota') : t('endpoint.hostNota') }}</small>
      </div>
      <div class="form-group">
        <label>{{ t('comune.porta') }}</label>
        <input v-model.number="form.port" type="number" class="form-input" />
        <small v-if="form.endpoint_type === 'qnap'" class="text-muted">
          {{ t('endpoint.portaQnap') }}
        </small>
        <small v-else-if="form.endpoint_type === 'synology'" class="text-muted">
          {{ t('endpoint.portaDsm') }}
        </small>
      </div>
      <div class="form-group">
        <label>{{ eS3 ? t('nasEndpoint.s3Chiave') : t('endpoint.utente') }}</label>
        <input v-model="form.username" class="form-input" required />
      </div>
      <div class="form-group">
        <label>{{ eS3 ? t('nasEndpoint.s3Segreto') : t('comune.password') }}</label>
        <input
          v-model="form.password"
          type="password"
          class="form-input"
          :placeholder="isEdit ? t('endpoint.nonCambiare') : ''"
        />
      </div>
      <template v-if="eS3">
        <div class="form-group">
          <label>{{ t('nasEndpoint.s3Bucket') }}</label>
          <input v-model="form.base_path" class="form-input" placeholder="copie-nas" required />
          <small class="text-muted">{{ t('nasEndpoint.s3BucketNota') }}</small>
        </div>
        <div class="form-group">
          <label>{{ t('nasEndpoint.s3Regione') }}</label>
          <input v-model="form.region" class="form-input" placeholder="us-east-1" />
        </div>
        <fieldset v-if="isEdit" class="span-2 caps-box">
          <legend>{{ t('nasEndpoint.s3Blocco') }}</legend>
          <div class="grid-2">
            <div class="form-group">
              <label>{{ t('nasEndpoint.s3Modo') }}</label>
              <select v-model="form.blocco_modo" class="form-input">
                <option value="COMPLIANCE">{{ t('nasEndpoint.s3Compliance') }}</option>
                <option value="GOVERNANCE">{{ t('nasEndpoint.s3Governance') }}</option>
              </select>
            </div>
            <div class="form-group">
              <label>{{ t('nasEndpoint.s3Giorni') }}</label>
              <input v-model.number="form.blocco_giorni" type="number" min="1" max="36500" class="form-input" />
            </div>
          </div>
          <small class="text-muted">{{ t('nasEndpoint.s3BloccoNota') }}</small>
          <div class="mt-2">
            <button type="button" class="btn btn-secondary" :disabled="bloccoInCorso" @click="impostaBlocco">
              {{ t('nasEndpoint.s3Imposta') }}
            </button>
          </div>
        </fieldset>
        <fieldset v-if="isEdit" class="span-2 caps-box">
          <legend>{{ t('nasEndpoint.s3Scad') }}</legend>
          <div class="form-group">
            <label>{{ t('nasEndpoint.s3ScadGiorni') }}</label>
            <input v-model.number="form.scadenza_giorni" type="number" min="0" max="36500" class="form-input" />
            <small class="text-muted">{{ t('nasEndpoint.s3ScadNota') }}</small>
          </div>
          <p v-if="form.scadenza_giorni > 0 && form.scadenza_giorni < form.blocco_giorni" class="text-muted">
            ⚠ {{ t('nasEndpoint.s3ScadCorta') }}
          </p>
          <button type="button" class="btn btn-secondary" :disabled="bloccoInCorso" @click="impostaScadenza">
            {{ t('nasEndpoint.s3ScadImposta') }}
          </button>
        </fieldset>
      </template>
      <fieldset v-if="form.endpoint_type !== 'windows' && !eS3" class="span-2 caps-box">
        <legend>{{ t('nasEndpoint.ssh') }}</legend>
        <div class="form-group">
          <label>{{ t('nasEndpoint.portaSsh') }}</label>
          <input v-model.number="form.ssh_port" type="number" class="form-input" placeholder="22" />
          <small class="text-muted">{{ t('nasEndpoint.sshNota') }}</small>
        </div>
        <div v-if="form.endpoint_type !== 'linux' && form.username !== 'root'" class="form-group">
          <label class="checkbox-label">
            <input v-model="form.senza_ssh" type="checkbox" />
            {{ t('nasEndpoint.senzaSsh') }}
          </label>
          <small class="text-muted">{{ t('nasEndpoint.senzaSshNota') }}</small>
        </div>
        <div v-if="form.username !== 'root' && !form.senza_ssh" class="form-group">
          <label class="checkbox-label">
            <input v-model="form.leggi_con_sudo" type="checkbox" />
            {{ t('nasEndpoint.sudo') }}
          </label>
          <small class="text-muted">{{ t('nasEndpoint.sudoNota') }}</small>
        </div>
      </fieldset>
      <fieldset v-if="form.role !== 'source' && !eS3" class="span-2 caps-box">
        <legend>{{ t('nasEndpoint.rsync') }}</legend>
        <div class="grid-2">
          <div class="form-group">
            <label>{{ t('nasEndpoint.modulo') }}</label>
            <input v-model="form.rsync_module" class="form-input" placeholder="DATI" />
            <small class="text-muted">
              {{ t('nasEndpoint.moduloNota') }}
            </small>
          </div>
          <div class="form-group">
            <label>{{ t('comune.porta') }}</label>
            <input v-model.number="form.rsync_port" type="number" class="form-input" placeholder="873" />
          </div>
          <div class="form-group">
            <label>{{ t('nasEndpoint.utenteRsync') }}</label>
            <input v-model="form.rsync_user" class="form-input" />
          </div>
          <div class="form-group">
            <label>{{ t('nasEndpoint.passwordRsync') }}</label>
            <input v-model="form.rsync_password" type="password" class="form-input"
                   :placeholder="isEdit ? t('endpoint.nonCambiare') : ''" />
          </div>
        </div>
      </fieldset>
      <div v-if="form.endpoint_type === 'qnap'" class="form-group span-2">
        <label class="checkbox-label">
          <input v-model="form.use_https" type="checkbox" />
          {{ t('endpoint.https') }}
        </label>
      </div>
      <div v-if="form.endpoint_type === 'synology' || form.endpoint_type === 'qnap'" class="form-group span-2">
        <label class="checkbox-label">
          <input v-model="form.verify_ssl" type="checkbox" />
          {{ t('endpoint.verifica') }}
        </label>
      </div>
      <div v-if="form.endpoint_type === 'linux'" class="form-group">
        <label>{{ t('endpoint.chiave') }}</label>
        <input v-model="form.ssh_key_path" class="form-input" placeholder="/root/.ssh/id_rsa" />
      </div>
      <div v-if="form.endpoint_type === 'windows'" class="form-group">
        <label>{{ t('endpoint.dominio') }}</label>
        <input v-model="form.domain" class="form-input" />
      </div>
      <div class="form-group span-2 ep-actions">
        <button class="btn btn-primary" :disabled="saving" @click="save">
          {{ saving ? t('comune.salvataggio') : isEdit ? t('comune.salvaModifiche') : t('endpoint.salva') }}
        </button>
        <button
          v-if="isEdit"
          class="btn btn-secondary"
          type="button"
          :disabled="testing"
          @click="testConnection"
        >
          {{ testing ? t('endpoint.provaInCorso') : t('endpoint.prova') }}
        </button>
      </div>
      <p v-if="caps && !eS3" class="span-2 caps-badges">
        <span class="badge" :class="caps.rsync_source ? 'badge-ok' : 'badge-off'"
              :title="caps.reasons.rsync_source || ''">{{ t('nasEndpoint.rsyncOrigine') }} {{ caps.rsync_source ? '✓' : '✗' }}</span>
        <span class="badge" :class="caps.rsync_dest ? 'badge-ok' : 'badge-off'"
              :title="caps.reasons.rsync_dest || ''">{{ t('nasEndpoint.rsyncDest') }} {{ caps.rsync_dest ? '✓' : '✗' }}</span>
        <span class="badge" :class="caps.smb ? 'badge-ok' : 'badge-off'">SMB {{ caps.smb ? '✓' : '✗' }}</span>
      </p>
      <p v-if="errorMsg" class="span-2 text-danger">{{ errorMsg }}</p>
      <p v-if="testMsg" class="span-2" :class="testOk ? 'text-success' : 'text-danger'">{{ testMsg }}</p>
    </div>
  </div>
</template>

<style scoped>
.span-2 { grid-column: 1 / -1; }
.ep-header { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.ep-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.caps-box { border: 1px solid var(--border-color, #333); border-radius: 8px; padding: 10px 14px; }
.caps-badges { display: flex; gap: 8px; }
.caps-box .checkbox-label + small { display: block; }
.badge-ok { background: var(--color-success-dim); color: var(--color-success-fg); }
.badge-off { background: var(--color-bg-element); opacity: .6; }
</style>
