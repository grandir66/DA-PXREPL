<template>
  <div class="anomalie-page">
    <PageHeader :title="t('anomalie.titolo')" :subtitle="t('anomalie.sottotitolo')" icon="alert-triangle">
      <template v-if="dati" #summary>
        <SummaryStrip :items="riepilogo" clickable @select="scegli" />
      </template>
      <template #actions>
        <span v-if="dati" class="text-secondary text-sm">{{ t('anomalie.letto', { quando: dataOra(dati.letto) }) }}</span>
        <button class="btn btn-secondary btn-sm" :disabled="leggendo" @click="carica(true)">
          <Icon name="refresh" :size="14" :class="{ spin: leggendo }" />
          {{ leggendo ? t('anomalie.lettura') : t('anomalie.rileggi') }}
        </button>
      </template>
    </PageHeader>

    <div v-if="errore" class="card"><div class="card-body">
      <Icon name="x-circle" :size="14" /> {{ t('anomalie.errore') }}: {{ errore }}
    </div></div>
    <LoadingState v-if="leggendo && !dati" :message="t('anomalie.lettura')" />

    <div v-else-if="dati" class="card">
      <EmptyState v-if="!righe.length" :title="vuoto" :icon="filtro || !dati.voci.length ? 'info' : 'check-circle'"
        :message="!filtro && dati.conteggi.ok ? t('anomalie.nienteSotto', { n: dati.conteggi.ok }) : undefined" />
      <div v-else class="table-container">
        <table class="data-table">
          <thead>
            <tr>
              <th>{{ t('anomalie.gravita') }}</th>
              <th>{{ t('anomalie.oggetto') }}</th>
              <th>{{ t('comune.nodo') }}</th>
              <th>{{ t('anomalie.problema') }}</th>
              <th>{{ t('anomalie.da') }}</th>
              <th>{{ t('anomalie.guarda') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(v, i) in righe" :key="i">
              <td><StatusPill v-bind="PILLOLA[v.esito]" :label="t(`anomalie.esito.${v.esito}`)" /></td>
              <td><strong>{{ v.oggetto }}</strong><span class="text-secondary tipo">{{ t(`anomalie.tipo.${v.tipo}`) }}</span></td>
              <td>{{ v.nodo || '—' }}</td>
              <td class="testo">{{ frase(v) }}</td>
              <td class="quando">{{ dataOra(v.da) }}</td>
              <td class="testo">
                {{ v.esito === 'ok' ? '' : t(`anomalie.guida.${v.codice}`) }}
                <router-link v-if="v.esito !== 'ok'" :to="{ name: PAGINA[v.tipo] }">{{ t('anomalie.apri', { pagina: t(NOME_PAGINA[v.tipo]) }) }}</router-link>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
// Un elenco solo di che cosa non va in destinazioni e host. «Non letto» è uno
// stato a sé, con la sua parola e il suo segno: non si confonde con «a posto».
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import PageHeader from '../components/ui/PageHeader.vue'
import SummaryStrip from '../components/ui/SummaryStrip.vue'
import StatusPill, { type StatusTone } from '../components/ui/StatusPill.vue'
import EmptyState from '../components/ui/EmptyState.vue'
import LoadingState from '../components/ui/LoadingState.vue'
import Icon from '../components/ui/Icon.vue'
import anomalieService, { type Anomalie, type EsitoControllo, type TipoOggetto, type Voce } from '../services/anomalie'
import { errorMessage } from '../stores/toast'
import { data, dataOra } from '../utils/formato'

const { t } = useI18n()

const PILLOLA: Record<EsitoControllo, { tone: StatusTone; icon: string }> = {
  critico: { tone: 'danger', icon: 'x' },
  avviso: { tone: 'warning', icon: 'alert-triangle' },
  non_letto: { tone: 'neutral', icon: 'help-circle' },
  ok: { tone: 'success', icon: 'check' },
}
const TONO = { critico: 'err', avviso: 'warn', non_letto: '', ok: 'ok' } as const
const ESITI = Object.keys(PILLOLA) as EsitoControllo[]
const PAGINA: Record<TipoOggetto, string> = {
  host: 'nodes', pool: 'nodes', storage: 'nodes', datastore: 'pbs-backup', task: 'pbs-backup', copia: 'file-data-replication',
}
const NOME_PAGINA: Record<TipoOggetto, string> = {
  host: 'menu.nodi', pool: 'menu.nodi', storage: 'menu.nodi', datastore: 'menu.pbsBackup', task: 'menu.pbsBackup', copia: 'menu.replicheFileDati',
}

const dati = ref<Anomalie | null>(null)
const leggendo = ref(false)
const errore = ref('')
const filtro = ref<EsitoControllo | null>(null)

const riepilogo = computed(() => ESITI.map(e => ({
  key: e, label: t(`anomalie.conta.${e}`), value: dati.value?.conteggi[e] ?? 0,
  tone: dati.value?.conteggi[e] ? TONO[e] : '' as const, active: filtro.value === e,
})))
// Senza filtro si vede tutto quello che non è a posto, compreso il non letto.
const righe = computed(() => (dati.value?.voci ?? []).filter(v => filtro.value ? v.esito === filtro.value : v.esito !== 'ok'))
const vuoto = computed(() => filtro.value ? t('anomalie.nienteFiltro')
  : dati.value?.voci.length ? t('anomalie.niente') : t('anomalie.senzaNodi'))

function scegli(chiave: string) {
  filtro.value = filtro.value === chiave ? null : chiave as EsitoControllo
}

function frase(v: Voce): string {
  const d = { ...v.dati }
  if (d.lavoro) d.lavoro = t(`anomalie.lavoro.${d.lavoro}`)
  if (d.giorno) d.giorno = data(d.giorno)
  return t(`anomalie.frase.${v.codice}`, d)
}

async function carica(rileggi = false) {
  leggendo.value = true
  errore.value = ''
  try {
    dati.value = (await anomalieService.leggi(rileggi)).data
  } catch (e) {
    errore.value = errorMessage(e)
  } finally {
    leggendo.value = false
  }
}
onMounted(() => carica())
</script>

<style scoped>
.testo { white-space: normal; min-width: 220px; }
.tipo { display: block; font-size: var(--t-small); }
.quando { white-space: nowrap; }
</style>
