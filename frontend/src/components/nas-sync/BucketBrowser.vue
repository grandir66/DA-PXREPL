<script setup lang="ts">
// Vista del bucket di un job: cartelle, file e versioni di un file (sola lettura).
// Riccardo, 10/12/2026: serve per ripristinare una singola cartella o un singolo file.
import axios from 'axios'
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { nasSyncApi, type FileBucket, type VersioneBucket } from '../../services/nasSync'
import { dataOra } from '../../utils/formato'

const { t } = useI18n()
const props = defineProps<{ jobId: number; cartella: string; sotto: string; file: string }>()
const emit = defineEmits<{ 'update:sotto': [string]; 'update:file': [string]; versione: [string] }>()

const cartelle = ref<string[]>([])
const file = ref<FileBucket[]>([])
const continua = ref<string | null>(null)
const carico = ref(false)
const errore = ref('')
const versioniDi = ref('')
const versioni = ref<VersioneBucket[]>([])
const caricoVersioni = ref(false)

const briciole = computed(() => (props.sotto ? props.sotto.split('/') : []))

function byte(n: number): string {
  if (!n) return '0 B'
  const unita = ['B', 'KiB', 'MiB', 'GiB', 'TiB']
  const i = Math.min(Math.floor(Math.log(n) / Math.log(1024)), unita.length - 1)
  return `${(n / 1024 ** i).toFixed(i ? 1 : 0)} ${unita[i]}`
}

function messaggio(e: unknown): string {
  if (axios.isAxiosError(e)) {
    const d = e.response?.data?.detail
    return typeof d === 'string' ? d : e.message
  }
  return e instanceof Error ? e.message : String(e)
}

async function leggi(aggiungi = false) {
  if (!props.cartella) return
  carico.value = true
  errore.value = ''
  try {
    const { data } = await nasSyncApi.sfogliaBucket(props.jobId, {
      cartella: props.cartella,
      sotto: props.sotto,
      continua: aggiungi ? continua.value : null,
    })
    cartelle.value = aggiungi ? [...cartelle.value, ...data.cartelle] : data.cartelle
    file.value = aggiungi ? [...file.value, ...data.file] : data.file
    continua.value = data.continua
  } catch (e) {
    errore.value = messaggio(e)
    if (!aggiungi) {
      cartelle.value = []
      file.value = []
    }
  } finally {
    carico.value = false
  }
}

function vai(percorso: string) {
  versioniDi.value = ''
  emit('update:file', '')
  emit('update:sotto', percorso)
}

function scegli(nome: string) {
  emit('update:file', props.file === nome ? '' : nome)
}

async function apriVersioni(nome: string) {
  if (versioniDi.value === nome) {
    versioniDi.value = ''
    return
  }
  versioniDi.value = nome
  versioni.value = []
  caricoVersioni.value = true
  try {
    const { data } = await nasSyncApi.versioniBucket(props.jobId, {
      cartella: props.cartella,
      sotto: props.sotto,
      file: nome,
    })
    versioni.value = data
  } catch (e) {
    errore.value = messaggio(e)
  } finally {
    caricoVersioni.value = false
  }
}

function usaVersione(nome: string, v: VersioneBucket) {
  if (!v.modificato) return
  emit('update:file', nome)
  // Un secondo dopo la data della versione: «com'era a quella data» la comprende.
  emit('versione', new Date(new Date(v.modificato).getTime() + 1000).toISOString())
}

watch(() => [props.cartella, props.sotto], () => leggi(), { immediate: true })
</script>

<template>
  <div class="bb">
    <div class="bb-briciole">
      <button type="button" class="btn btn-sm" :disabled="!sotto" @click="vai('')">{{ cartella }}</button>
      <template v-for="(nome, i) in briciole" :key="i">
        <span class="bb-sep">›</span>
        <button
          type="button"
          class="btn btn-sm"
          :disabled="i === briciole.length - 1"
          @click="vai(briciole.slice(0, i + 1).join('/'))"
        >
          {{ nome }}
        </button>
      </template>
    </div>
    <p v-if="errore" class="text-danger">{{ errore }}</p>
    <p v-else-if="carico && !cartelle.length && !file.length" class="text-muted">{{ t('bucket.carico') }}</p>
    <p v-else-if="!cartelle.length && !file.length" class="text-muted">{{ t('bucket.vuoto') }}</p>
    <ul v-else class="bb-elenco">
      <li v-for="nome in cartelle" :key="`c-${nome}`" class="bb-riga">
        <button type="button" class="bb-cartella" @click="vai(sotto ? `${sotto}/${nome}` : nome)">
          <span class="bb-segno">▸</span> {{ nome }}/
        </button>
      </li>
      <template v-for="f in file" :key="`f-${f.nome}`">
        <li class="bb-riga" :class="{ 'bb-scelto': props.file === f.nome }">
          <label class="bb-file">
            <input type="checkbox" :checked="props.file === f.nome" @change="scegli(f.nome)" />
            <span class="bb-nome">{{ f.nome }}</span>
          </label>
          <span class="bb-dato">{{ byte(f.byte) }}</span>
          <span class="bb-dato">{{ dataOra(f.modificato, { dateStyle: 'short', timeStyle: 'short' }) }}</span>
          <button type="button" class="btn btn-sm" @click="apriVersioni(f.nome)">
            {{ versioniDi === f.nome ? t('bucket.chiudiVersioni') : t('bucket.versioni') }}
          </button>
        </li>
        <li v-if="versioniDi === f.nome" class="bb-versioni">
          <p v-if="caricoVersioni" class="text-muted">{{ t('bucket.carico') }}</p>
          <p v-else-if="versioni.length <= 1" class="text-muted">{{ t('bucket.unaVersione') }}</p>
          <ul v-else>
            <li v-for="v in versioni" :key="v.id + (v.modificato || '')" class="bb-versione">
              <span>{{ dataOra(v.modificato, { dateStyle: 'short', timeStyle: 'medium' }) }}</span>
              <span class="bb-dato">{{ v.cancellato ? t('bucket.cancellato') : byte(v.byte) }}</span>
              <span v-if="v.attuale" class="badge">{{ t('bucket.attuale') }}</span>
              <button
                v-if="!v.cancellato && !v.attuale"
                type="button"
                class="btn btn-sm"
                @click="usaVersione(f.nome, v)"
              >
                {{ t('bucket.usaVersione') }}
              </button>
            </li>
          </ul>
        </li>
      </template>
    </ul>
    <button v-if="continua" type="button" class="btn btn-sm" :disabled="carico" @click="leggi(true)">
      {{ t('bucket.altri') }}
    </button>
  </div>
</template>


<style scoped>
.bb { border: 1px solid var(--border-color, #333); border-radius: 8px; padding: 10px; }
.bb-briciole { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; margin-bottom: 8px; }
.bb-sep { opacity: .6; }
.bb-elenco, .bb-versioni ul { list-style: none; margin: 0; padding: 0; }
.bb-elenco { max-height: 280px; overflow-y: auto; }
.bb-riga { display: flex; align-items: center; gap: 10px; padding: 3px 4px; border-bottom: 1px solid var(--border-color, #2a2f3a); }
.bb-scelto { outline: 2px solid currentColor; outline-offset: -2px; font-weight: 600; }
.bb-cartella { background: none; border: 0; color: inherit; cursor: pointer; padding: 2px 0; font-weight: 600; text-align: left; }
.bb-segno { display: inline-block; width: 1em; }
.bb-file { display: flex; align-items: center; gap: 8px; flex: 1; min-width: 0; font-weight: inherit; margin: 0; }
.bb-nome { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bb-dato { white-space: nowrap; font-size: .85em; opacity: .8; }
.bb-versioni { padding: 4px 4px 8px 30px; }
.bb-versione { display: flex; align-items: center; gap: 12px; padding: 2px 0; font-size: .9em; }
</style>
