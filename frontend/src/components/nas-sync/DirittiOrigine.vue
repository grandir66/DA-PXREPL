<script setup lang="ts">
// Cosa non può leggere l'utente dell'origine, prima di salvare il job.
import axios from 'axios'
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { nasSyncApi, type EsitoDiritti } from '../../services/nasSync'
import Icon from '../ui/Icon.vue'

const props = defineProps<{
  endpointId: number | null
  percorsi: string[]
  excludePresets: string[]
  excludePatterns: string[]
  /** La copia legge dalla share (S3, rclone): sudo lì non vale. */
  viaSmb?: boolean
}>()

const { t } = useI18n()
const esito = ref<EsitoDiritti | null>(null)
const inCorso = ref(false)
const errore = ref('')

const totale = computed(() => (esito.value?.percorsi || []).reduce((n, p) => n + p.totale_chiuse, 0))
const chiuse = computed(() => (esito.value?.percorsi || []).flatMap((p) => p.chiuse))
const assenti = computed(() => (esito.value?.percorsi || []).filter((p) => !p.esiste).map((p) => p.percorso))
const tuttoBene = computed(
  () => !!esito.value?.completo && !esito.value.errore && !totale.value && !assenti.value.length,
)

// Cambia l'origine o la scelta: l'esito di prima non vale più.
watch(() => [props.endpointId, props.percorsi.join('\n'), props.viaSmb], () => { esito.value = null; errore.value = '' })

async function controlla(conSudo = false): Promise<void> {
  if (!props.endpointId || !props.percorsi.length || inCorso.value) return
  inCorso.value = true
  errore.value = ''
  const chiave = `${props.endpointId}|${props.percorsi.join('\n')}`
  try {
    const { data } = await nasSyncApi.diritti({
      source_endpoint_id: props.endpointId,
      source_paths: props.percorsi,
      exclude_presets: props.excludePresets,
      exclude_patterns: props.excludePatterns,
      con_sudo: conSudo,
      via_smb: !!props.viaSmb,
    })
    if (chiave === `${props.endpointId}|${props.percorsi.join('\n')}`) esito.value = data
  } catch (e: unknown) {
    const d = axios.isAxiosError(e) ? e.response?.data?.detail : null
    errore.value = typeof d === 'string' ? d : t('diritti.errore')
  } finally {
    inCorso.value = false
  }
}

/** Per chi salva: la domanda da fare, con nomi, utente e motivo. Vuota se non c'è niente da dire. */
async function domanda(): Promise<string> {
  if (!esito.value) await controlla()
  const e = esito.value
  if (e && !e.disponibile) return ''
  if (!e?.completo) return [t('diritti.confIgnoto'), e?.errore || errore.value].filter(Boolean).join('\n\n')
  const pezzi: string[] = []
  if (totale.value) {
    const righe = chiuse.value.slice(0, 8).map((c) => `• ${c.percorso}`)
    if (totale.value > righe.length) righe.push(t('diritti.altre', { n: totale.value - righe.length }))
    pezzi.push(t('diritti.confChiuse', { n: totale.value, utente: e.utente, host: e.host }) + '\n' + righe.join('\n'))
    pezzi.push(t('diritti.perche', { utente: e.utente }))
  }
  if (assenti.value.length) pezzi.push(t('diritti.assenti', { elenco: assenti.value.join(', ') }))
  if (pezzi.length) pezzi.push(t(e.dalla_share ? 'diritti.confSceltaSmb' : 'diritti.confScelta'))
  return pezzi.join('\n\n')
}
defineExpose({ domanda })
</script>

<template>
  <div class="diritti">
    <div class="diritti-testa">
      <strong>{{ t('diritti.titolo') }}</strong>
      <button type="button" class="btn btn-sm btn-secondary" :disabled="inCorso || !endpointId || !percorsi.length" @click="controlla()">
        <Icon name="refresh" :size="14" :class="{ spin: inCorso }" />
        {{ inCorso ? t('diritti.inCorso') : t('diritti.controlla') }}
      </button>
    </div>
    <p v-if="!esito && !errore" class="wiz-hint">{{ t('diritti.nota') }}</p>
    <p v-if="errore" class="rosso">{{ errore }}</p>
    <template v-if="esito">
      <p v-if="esito.e_root" class="giallo">⚠ {{ t('diritti.root', { host: esito.host }) }}</p>
      <p v-if="esito.errore" class="rosso">✗ {{ esito.errore }}</p>
      <p v-if="tuttoBene" class="verde">✓ {{ t(esito.con_sudo ? 'diritti.beneSudo' : 'diritti.bene', { utente: esito.utente, n: esito.profondita }) }}</p>
      <p v-if="esito.dalla_share" class="giallo">⚠ {{ t('diritti.nascoste') }}</p>
      <p v-if="assenti.length" class="rosso">✗ {{ t('diritti.assenti', { elenco: assenti.join(', ') }) }}</p>
      <template v-if="totale">
        <p class="rosso">✗ {{ t('diritti.chiuse', { n: totale, utente: esito.utente }) }}</p>
        <p>{{ t('diritti.perche', { utente: esito.utente }) }}</p>
        <div class="diritti-elenco">
          <table class="data-table">
            <thead>
              <tr><th>{{ t('diritti.cartella') }}</th><th>{{ t('diritti.proprietario') }}</th><th>{{ t('diritti.ammessi') }}</th></tr>
            </thead>
            <tbody>
              <tr v-for="c in chiuse" :key="c.percorso_nas">
                <td><code>{{ c.percorso }}</code></td>
                <td>{{ c.proprietario || '—' }}<span v-if="c.gruppo" class="muted"> · {{ c.gruppo }}</span></td>
                <td>{{ c.ammessi ? c.ammessi.join(', ') || t('diritti.nessuno') : '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-if="chiuse.length < totale" class="wiz-hint">{{ t('diritti.primi', { n: chiuse.length }) }}</p>
        <button v-if="!esito.regole_lette && !esito.dalla_share" type="button" class="btn btn-sm btn-secondary" :disabled="inCorso" @click="controlla(true)">
          {{ t('diritti.chiEntra') }}
        </button>
        <p v-if="!esito.regole_lette && !esito.dalla_share" class="wiz-hint">{{ t('diritti.sudoNota', { utente: esito.utente }) }}</p>
        <p class="wiz-hint">{{ t(viaSmb ? 'diritti.rimedioSmb' : 'diritti.rimedio') }}</p>
      </template>
    </template>
  </div>
</template>

<style scoped>
.diritti { margin-top: var(--space-3); padding: 10px 12px; border: 1px solid var(--color-border); border-radius: var(--radius-md); }
.diritti-testa { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.diritti p { margin: 6px 0; }
.diritti-elenco { max-height: 220px; overflow: auto; margin: 6px 0; }
.verde { color: var(--color-success-fg); }
.rosso { color: var(--color-danger-fg); }
.giallo { color: var(--color-warning-fg); }
.spin { animation: gira 1s linear infinite; }
@keyframes gira { to { transform: rotate(360deg); } }
</style>
