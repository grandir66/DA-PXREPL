<script setup lang="ts">
// Da dove a dove: ogni cartella del job col percorso vero sui due lati. Si toglie e si aggiunge
// anche senza passare dall'albero, che può non rispondere o non mostrare una cartella chiusa.
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { FileEndpoint } from '../../services/fileEndpoints'
import { compactSourcePaths, isPathAncestor } from '../../utils/pathSelection'
import { percorsoDelJob, percorsoSulNas } from '../../utils/percorsiOrigine'
import { normalizeQnapStagingPath } from '../../utils/qnapPath'
import Icon from '../ui/Icon.vue'

const props = defineProps<{
  modelValue: string[]
  origine: FileEndpoint | null
  destinazione: FileEndpoint | null
  /** Cartella di partenza sulla destinazione; per S3 la cartella nel bucket. */
  base: string
}>()
const emit = defineEmits<{ 'update:modelValue': [percorsi: string[]] }>()

const { t } = useI18n()
const nuovo = ref('')
const avviso = ref('')

const righe = computed(() =>
  props.modelValue.map((p) => ({
    percorso: p,
    da: percorsoSulNas(props.origine, p),
    a: !props.destinazione
      ? ''
      : props.destinazione.endpoint_type === 's3'
        ? [props.destinazione.base_path, props.base, p].map((x) => (x || '').replace(/^\/+|\/+$/g, '')).filter(Boolean).join('/')
        : normalizeQnapStagingPath(props.base) + p,
  })),
)
const nomeDi = (e: FileEndpoint | null) => (e ? `${e.name || e.host} (${e.host})` : '—')

function aggiungi() {
  avviso.value = ''
  const esito = percorsoDelJob(props.origine, nuovo.value)
  if ('errore' in esito) {
    avviso.value = t(`cosaCopia.${esito.errore}`, { percorso: nuovo.value.trim() })
    return
  }
  const padre = props.modelValue.find((p) => isPathAncestor(p, esito.percorso))
  if (padre) {
    avviso.value = t('cosaCopia.giaCompresa', { percorso: padre })
    return
  }
  emit('update:modelValue', compactSourcePaths([...props.modelValue, esito.percorso]))
  nuovo.value = ''
}
function togli(p: string) {
  emit('update:modelValue', props.modelValue.filter((x) => x !== p))
}
</script>

<template>
  <div class="cosa">
    <strong>{{ t('cosaCopia.titolo', { n: modelValue.length }) }}</strong>
    <table class="data-table">
      <thead>
        <tr>
          <th>{{ t('cosaCopia.da', { nome: nomeDi(origine) }) }}</th>
          <th>{{ t('cosaCopia.a', { nome: nomeDi(destinazione) }) }}</th>
          <th></th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="r in righe" :key="r.percorso">
          <td><code>{{ r.da }}</code></td>
          <td><code v-if="r.a">{{ r.a }}</code><span v-else class="muted">{{ t('cosaCopia.passo3') }}</span></td>
          <td class="cosa-azione">
            <button type="button" class="btn btn-sm btn-icon" :title="t('cosaCopia.togli', { percorso: r.percorso })" :aria-label="t('cosaCopia.togli', { percorso: r.percorso })" @click="togli(r.percorso)"><Icon name="x" :size="14" /></button>
          </td>
        </tr>
        <tr v-if="!righe.length"><td colspan="3" class="muted">{{ t('cosaCopia.vuoto') }}</td></tr>
      </tbody>
    </table>
    <div class="cosa-nuovo">
      <input
        v-model="nuovo" class="form-input" :disabled="!origine" :placeholder="t('cosaCopia.esempio')"
        :aria-label="t('cosaCopia.aggiungi')" @keydown.enter.prevent="aggiungi"
      />
      <button type="button" class="btn btn-sm btn-secondary" :disabled="!origine || !nuovo.trim()" @click="aggiungi">
        <Icon name="plus" :size="14" /> {{ t('cosaCopia.aggiungi') }}
      </button>
    </div>
    <p v-if="avviso" class="rosso">{{ avviso }}</p>
    <p class="wiz-hint">{{ t('cosaCopia.nota') }}</p>
  </div>
</template>

<style scoped>
.cosa { margin-bottom: var(--space-3); }
.cosa table { margin: 6px 0; width: 100%; table-layout: fixed; }
.cosa th, .cosa td { white-space: normal; overflow-wrap: anywhere; }
.cosa code { white-space: normal; word-break: break-all; }
.cosa th:last-child { width: 48px; }
.cosa-azione { text-align: right; }
.cosa-nuovo { display: flex; gap: 8px; align-items: center; }
.cosa-nuovo .form-input { flex: 1; }
.cosa-nuovo .btn { white-space: nowrap; }
.rosso { color: var(--color-danger-fg); margin: 6px 0 0; }
</style>
