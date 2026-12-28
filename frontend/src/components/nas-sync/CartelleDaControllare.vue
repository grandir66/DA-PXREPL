<script setup lang="ts">
// Sotto la riga di un job: quali cartelle, che cosa hanno, che effetto fa sulla copia, cosa fare.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { CartellaSospetta, NasSyncJob } from '../../services/nasSync'
import { dataOra } from '../../utils/formato'
import Icon from '../ui/Icon.vue'

const props = defineProps<{
  job: NasSyncJob
  /** Il catalogo è più recente dell'ultima corsa: l'effetto si vedrà alla prossima. */
  primaDellaCopia: boolean
  peso: (n?: number | null) => string
}>()
defineEmits<{ ricontrolla: []; apri: [] }>()

const { t } = useI18n()
const voci = computed(() => props.job.catalog_da_controllare || [])
const nonLette = computed(() => voci.value.filter((v) => v.caso !== 'ridotta'))
const conDiritti = computed(() => voci.value.some((v) => v.caso === 'chiusa' || v.caso === 'parziale'))
const ridotte = computed(() => voci.value.some((v) => v.caso === 'ridotta'))
const errori = computed(() => voci.value.some((v) => v.caso === 'errore'))

const titolo = computed(() => {
  if (!nonLette.value.length) return t('sospette.titoloRidotte', { n: voci.value.length })
  return t(props.primaDellaCopia ? 'sospette.titoloProssima' : 'sospette.titoloUltima', { n: nonLette.value.length })
})

function effetto(v: CartellaSospetta): string {
  if (v.caso === 'chiusa') return t('sospette.chiusa', { utente: props.job.source_username })
  if (v.caso === 'errore') return t('sospette.errore', { motivo: v.motivo })
  if (v.caso === 'ridotta') {
    return t(props.job.delete_on_dest ? 'sospette.ridottaSpeculare' : 'sospette.ridotta', { prima: props.peso(v.ridotta_da), ora: props.peso(v.bytes) })
  }
  const quante = v.chiuse_totale == null ? t('sospette.almenoUna') : String(v.chiuse_totale)
  return t('sospette.parziale', { utente: props.job.source_username, n: quante, resto: props.peso(v.bytes) })
}
const altre = (v: CartellaSospetta) => Math.max(0, (v.chiuse_totale || 0) - v.chiuse.length)
</script>

<template>
  <div class="sospette">
    <p class="sospette-titolo"><Icon name="alert-triangle" :size="14" /> <strong>{{ titolo }}</strong></p>
    <ul>
      <li v-for="v in voci" :key="v.path">
        <code>{{ v.path }}</code> — {{ effetto(v) }}
        <ul v-if="v.chiuse.length">
          <li v-for="c in v.chiuse" :key="c"><code>{{ c }}</code></li>
          <li v-if="altre(v)">{{ t('sospette.altre', { n: altre(v) }) }}</li>
        </ul>
      </li>
    </ul>
    <p v-if="conDiritti">
      <strong>{{ t('sospette.cosaFare') }}</strong>
      {{ t('sospette.fareDiritti', { utente: job.source_username, host: job.source_host }) }}
    </p>
    <p v-if="errori"><strong>{{ t('sospette.cosaFare') }}</strong> {{ t('sospette.fareErrore') }}</p>
    <p v-if="ridotte"><strong>{{ t('sospette.cosaFare') }}</strong> {{ t('sospette.fareRidotta') }}</p>
    <p class="sospette-azioni">
      <button type="button" class="btn btn-sm btn-secondary" @click="$emit('ricontrolla')">{{ t('sospette.ricontrolla') }}</button>
      <button v-if="conDiritti" type="button" class="btn btn-sm btn-secondary" @click="$emit('apri')">{{ t('sospette.chiEntra') }}</button>
      <span class="muted">{{ t('sospette.del', { quando: dataOra(job.catalog_updated_at) }) }}</span>
    </p>
  </div>
</template>

<style scoped>
.sospette { padding: 8px 12px; border-left: 3px solid var(--color-warning-fg); font-size: var(--t-small); line-height: 1.5; white-space: normal; }
.sospette p { margin: 4px 0; }
.sospette-titolo { color: var(--color-warning-fg); }
.sospette ul { margin: 2px 0; padding-left: 20px; }
.sospette code { overflow-wrap: anywhere; }
.sospette-azioni { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.muted { opacity: 0.65; }
</style>
