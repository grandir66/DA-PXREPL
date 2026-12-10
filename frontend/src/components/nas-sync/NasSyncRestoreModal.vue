<script setup lang="ts">
import axios from 'axios'
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import BucketBrowser from './BucketBrowser.vue'
import FolderBrowser from '../file-replication/FolderBrowser.vue'
import { fileEndpointsApi, type FileEndpoint } from '../../services/fileEndpoints'
import { nasSyncApi, type NasSyncJob, type StatoRipristino } from '../../services/nasSync'

const { t } = useI18n()
const props = defineProps<{ job: NasSyncJob }>()
const emit = defineEmits<{ close: [] }>()

const oggi = new Date()
const dueCifre = (n: number) => String(n).padStart(2, '0')
const form = reactive({
  cartella: props.job.source_paths[0] || '',
  sottocartella: '',
  file: '',
  endpoint_id: props.job.source_endpoint_id as number | null,
  dest: [] as string[],
  nuova: `ripristino-${oggi.getFullYear()}${dueCifre(oggi.getMonth() + 1)}${dueCifre(oggi.getDate())}`,
  quando: 'adesso' as 'adesso' | 'data',
  data: '',
})
const nas = ref<FileEndpoint[]>([])
const stato = ref<StatoRipristino>({ status: 'idle', a_data_disponibile: false })
const errore = ref('')
const invio = ref(false)
let orologio: number | undefined

const inCorso = computed(() => stato.value.status === 'running')
const destinazione = computed(() => {
  const base = form.dest[0] || ''
  const nuova = form.nuova.trim().replace(/^\/+|\/+$/g, '')
  if (!base) return ''
  return nuova ? `${base.replace(/\/+$/, '')}/${nuova}` : base
})
const motivo = computed(() => {
  if (!form.cartella) return t('nasRipristino.serveCartella')
  if (!form.endpoint_id || !destinazione.value) return t('nasRipristino.serveDest')
  if (form.quando === 'data' && !form.data) return t('nasRipristino.serveData')
  return ''
})

async function leggiStato() {
  const { data } = await nasSyncApi.statoRipristino(props.job.id)
  stato.value = data
  if (data.status !== 'running' && orologio) {
    window.clearInterval(orologio)
    orologio = undefined
  }
}

function segui() {
  if (!orologio) orologio = window.setInterval(leggiStato, 3000)
}

async function avvia(provaAVuoto: boolean) {
  if (motivo.value) return
  if (!provaAVuoto && !window.confirm(t('nasRipristino.conferma', { dove: destinazione.value }))) return
  invio.value = true
  errore.value = ''
  try {
    await nasSyncApi.avviaRipristino(props.job.id, {
      cartella: form.cartella,
      sottocartella: form.sottocartella,
      file: form.file,
      endpoint_id: form.endpoint_id,
      dest_path: destinazione.value,
      alla_data: form.quando === 'data' ? new Date(form.data).toISOString() : null,
      prova_a_vuoto: provaAVuoto,
    })
    await leggiStato()
    segui()
  } catch (e: unknown) {
    if (axios.isAxiosError(e)) {
      const detail = e.response?.data?.detail
      errore.value = typeof detail === 'string' ? detail : e.message
    } else {
      errore.value = e instanceof Error ? e.message : String(e)
    }
  } finally {
    invio.value = false
  }
}

const cosa = computed(() => {
  const base = [form.cartella.replace(/\/+$/, ''), form.sottocartella].filter(Boolean).join('/')
  return form.file ? t('nasRipristino.cosaFile', { nome: `${base}/${form.file}` }) : t('nasRipristino.cosaCartella', { nome: base })
})

// Scelta di una versione dalla vista: ripristino «com'era a quella data».
function versioneScelta(iso: string) {
  if (!stato.value.a_data_disponibile) return
  const d = new Date(iso)
  form.quando = 'data'
  form.data = `${d.getFullYear()}-${dueCifre(d.getMonth() + 1)}-${dueCifre(d.getDate())}T${dueCifre(d.getHours())}:${dueCifre(d.getMinutes())}:${dueCifre(d.getSeconds())}`
}

async function ferma() {
  await nasSyncApi.fermaRipristino(props.job.id)
}

onMounted(async () => {
  const { data } = await fileEndpointsApi.list()
  nas.value = data.filter((e) => e.endpoint_type !== 's3' && e.endpoint_type !== 'linux')
  await leggiStato()
  if (inCorso.value) segui()
})
onBeforeUnmount(() => {
  if (orologio) window.clearInterval(orologio)
})
</script>

<template>
  <div class="modal-overlay" @click.self="emit('close')">
    <div class="modal-card">
      <header class="modal-head">
        <h2>{{ t('nasRipristino.titolo', { nome: job.name }) }}</h2>
        <button type="button" class="btn btn-sm" @click="emit('close')">✕</button>
      </header>
      <div class="modal-body">
        <p class="text-muted">{{ t('nasRipristino.intro') }}</p>
        <div class="form-group">
          <label>{{ t('nasRipristino.cartella') }}</label>
          <select v-model="form.cartella" class="form-input" @change="form.sottocartella = ''; form.file = ''">
            <option v-for="p in job.source_paths" :key="p" :value="p">{{ p }}</option>
          </select>
        </div>
        <div class="form-group">
          <label>{{ t('nasRipristino.sfoglia') }}</label>
          <BucketBrowser
            v-model:sotto="form.sottocartella"
            v-model:file="form.file"
            :job-id="job.id"
            :cartella="form.cartella"
            @versione="versioneScelta"
          />
          <small class="text-muted">{{ t('nasRipristino.sfogliaNota') }}</small>
          <p class="riepilogo"><strong>{{ cosa }}</strong></p>
        </div>
        <div class="form-group">
          <label>{{ t('nasRipristino.quando') }}</label>
          <label class="checkbox-label scelta">
            <input v-model="form.quando" type="radio" value="adesso" />
            {{ t('nasRipristino.adesso') }}
          </label>
          <label class="checkbox-label scelta" :class="{ spento: !stato.a_data_disponibile }">
            <input v-model="form.quando" type="radio" value="data" :disabled="!stato.a_data_disponibile" />
            {{ t('nasRipristino.aData') }}
          </label>
          <input
            v-if="form.quando === 'data'"
            v-model="form.data"
            type="datetime-local"
            step="1"
            class="form-input mt-2"
          />
          <small v-if="!stato.a_data_disponibile" class="text-muted">{{ t('nasRipristino.aDataManca') }}</small>
        </div>
        <div class="form-group">
          <label>{{ t('nasRipristino.nas') }}</label>
          <select v-model="form.endpoint_id" class="form-input" @change="form.dest = []">
            <option v-for="ep in nas" :key="ep.id" :value="ep.id">{{ ep.name || ep.host }}</option>
          </select>
        </div>
        <div class="form-group">
          <label>{{ t('nasRipristino.dove') }}</label>
          <FolderBrowser
            v-model="form.dest"
            :endpoint-id="form.endpoint_id"
            mode="single"
            normalize-qnap-paths
          />
        </div>
        <div class="form-group">
          <label>{{ t('nasRipristino.nuova') }}</label>
          <input v-model="form.nuova" class="form-input" />
          <small class="text-muted">{{ t('nasRipristino.nuovaNota') }}</small>
        </div>
        <p v-if="destinazione" class="riepilogo">
          {{ t('nasRipristino.riepilogo') }} <strong>{{ destinazione }}</strong>
        </p>

        <div v-if="stato.status !== 'idle'" class="esito" :class="`esito-${stato.status}`">
          <strong>
            {{ stato.prova_a_vuoto ? t('nasRipristino.prova') : t('nasRipristino.ripristino') }}:
            {{ t(`nasRipristino.s_${stato.status}`) }}
          </strong>
          <span v-if="stato.descrizione"> — {{ stato.descrizione }}</span>
          <div>
            {{ t('nasRipristino.file', { n: stato.file ?? 0 }) }}
            <span v-if="stato.percent != null"> · {{ stato.percent }}%</span>
          </div>
          <div v-if="stato.ultimo_file" class="text-muted ultimo">{{ stato.ultimo_file }}</div>
          <pre v-if="stato.errore" class="errore">{{ stato.errore }}</pre>
        </div>
        <p v-if="errore" class="text-danger">{{ errore }}</p>
      </div>
      <footer class="modal-foot">
        <span v-if="motivo" class="text-muted motivo">{{ motivo }}</span>
        <button v-if="inCorso" class="btn btn-danger" @click="ferma">{{ t('nasRipristino.ferma') }}</button>
        <button class="btn btn-secondary" :disabled="!!motivo || inCorso || invio" @click="avvia(true)">
          {{ t('nasRipristino.provaAVuoto') }}
        </button>
        <button class="btn btn-primary" :disabled="!!motivo || inCorso || invio" @click="avvia(false)">
          {{ t('nasRipristino.avvia') }}
        </button>
      </footer>
    </div>
  </div>
</template>

<style scoped>
.modal-overlay { position: fixed; inset: 0; background: rgba(0, 0, 0, .55); display: flex; align-items: center; justify-content: center; z-index: 1000; }
.modal-card { background: var(--bg-card, #1e2430); border-radius: 10px; width: min(760px, 94vw); max-height: 90vh; display: flex; flex-direction: column; }
.modal-head, .modal-foot { display: flex; align-items: center; gap: 8px; padding: 14px 18px; }
.modal-head { justify-content: space-between; border-bottom: 1px solid var(--border-color, #333); }
.modal-foot { justify-content: flex-end; border-top: 1px solid var(--border-color, #333); }
.modal-body { padding: 16px 18px; overflow-y: auto; }
.motivo { margin-right: auto; }
.spento { opacity: .55; }
.scelta { display: flex; align-items: center; gap: 8px; margin: 4px 0; font-weight: 400; }
.form-group { margin-bottom: 14px; }
.riepilogo { margin-top: 8px; }
.esito { margin-top: 12px; padding: 10px 12px; border-radius: 8px; border: 1px solid var(--border-color, #333); border-left-width: 6px; }
.esito-failed { border-left-style: double; }
.esito-running { border-left-style: dashed; }
.ultimo { word-break: break-all; font-size: .85em; }
.errore { white-space: pre-wrap; margin: 8px 0 0; font-size: .82em; max-height: 180px; overflow: auto; }
</style>
