<script setup lang="ts">
// Cosa c'è sul NAS, cosa si copia, cosa l'utente non legge.
import axios from 'axios'
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { nasSyncApi, type CartellaMappa, type MappaOrigine } from '../../services/nasSync'
import type { FileEndpoint } from '../../services/fileEndpoints'
import StatusPill, { type StatusTone } from '../ui/StatusPill.vue'
import Icon from '../ui/Icon.vue'

const props = defineProps<{ endpoint: FileEndpoint }>()
const emit = defineEmits<{ close: []; crea: [percorsi: string[]] }>()

const { t } = useI18n()
const mappa = ref<MappaOrigine | null>(null)
const errore = ref('')
const scelte = ref<string[]>([])

const conteggi = computed(() => {
  const c = mappa.value?.cartelle || []
  return {
    tutte: c.length,
    fuori: c.filter((x) => x.stato !== 'copiata').length,
    chiuse: c.filter((x) => !x.leggibile || x.sottocartelle_chiuse.length).length,
  }
})
const TONI: Record<CartellaMappa['stato'], StatusTone> = {
  copiata: 'success', parziale: 'warning', ferma: 'warning', no: 'danger',
}

async function carica() {
  mappa.value = null
  errore.value = ''
  try {
    mappa.value = (await nasSyncApi.mappa(props.endpoint.id)).data
  } catch (e: unknown) {
    const d = axios.isAxiosError(e) ? e.response?.data?.detail : null
    errore.value = typeof d === 'string' ? d : t('mappaNas.errore')
  }
}
onMounted(carica)
</script>

<template>
  <div class="wiz-overlay" @click.self="emit('close')">
    <div class="wiz mappa-nas">
      <header class="wiz-head">
        <h2>{{ t('mappaNas.titolo', { nome: endpoint.name || endpoint.host }) }}</h2>
        <button type="button" class="btn btn-sm btn-icon" :title="t('comune.chiudi')" :aria-label="t('comune.chiudi')" @click="emit('close')"><Icon name="x" :size="16" /></button>
      </header>
      <div class="wiz-body">
        <p>
          {{ t('mappaNas.utente') }} <strong>{{ endpoint.username }}</strong><template v-if="mappa?.con_sudo"> {{ t('mappaNas.conSudo') }}</template> · {{ endpoint.host }}
          <span v-if="mappa?.completo"> · {{ t('mappaNas.riepilogo', conteggi) }}</span>
        </p>
        <p v-if="errore || mappa?.errore" class="rosso">✗ {{ errore || mappa?.errore }}</p>
        <p v-else-if="!mappa" class="muted">{{ t('mappaNas.lettura') }}</p>
        <table v-if="mappa?.cartelle.length" class="data-table">
          <thead>
            <tr><th></th><th>{{ t('diritti.cartella') }}</th><th>{{ t('mappaNas.copia') }}</th><th>{{ t('mappaNas.lavori') }}</th><th>{{ t('mappaNas.diritti') }}</th></tr>
          </thead>
          <tbody>
            <tr v-for="c in mappa.cartelle" :key="c.percorso_nas">
              <td>
                <input
                  v-if="c.percorso" v-model="scelte" type="checkbox" :value="c.percorso"
                  :aria-label="t('mappaNas.scegli', { nome: c.nome })"
                />
              </td>
              <td>
                <strong>{{ c.nome }}</strong>
                <small v-if="!c.percorso" class="muted riga">{{ t('mappaNas.altroVolume', { percorso: c.percorso_nas }) }}</small>
              </td>
              <td><StatusPill :label="t(`mappaNas.s_${c.stato}`)" :tone="TONI[c.stato]" /></td>
              <td>
                <div v-for="j in c.job" :key="j.tipo + j.id">
                  {{ j.nome }} → {{ j.destinazione || '—' }}
                  <span class="muted">({{ t('mappaNas.come', { utente: j.utente }) }}<template v-if="!j.attivo">, {{ t('mappaNas.nonAttivo') }}</template>)</span>
                </div>
                <span v-if="!c.job.length" class="muted">—</span>
              </td>
              <td>
                <span v-if="!c.leggibile" class="rosso">✗ {{ t('mappaNas.chiusa') }}</span>
                <span v-else-if="c.sottocartelle_chiuse.length" class="rosso" :title="c.sottocartelle_chiuse.join(', ')">
                  ✗ {{ t('mappaNas.sotto', { n: c.sottocartelle_chiuse.length }) }}
                  <small class="muted riga">{{ c.sottocartelle_chiuse.slice(0, 4).join(', ') }}<template v-if="c.sottocartelle_chiuse.length > 4">…</template></small>
                </span>
                <span v-else class="verde">✓ {{ t('mappaNas.legge') }}</span>
              </td>
            </tr>
          </tbody>
        </table>
        <p v-if="mappa?.cartelle.length" class="wiz-hint">{{ t('mappaNas.nota') }}</p>
        <p v-if="mappa?.dalla_share" class="wiz-hint">⚠ {{ t('diritti.nascoste') }}</p>
      </div>
      <footer class="wiz-foot">
        <button type="button" class="btn btn-secondary btn-sm" @click="emit('close')">{{ t('comune.chiudi') }}</button>
        <button type="button" class="btn btn-primary btn-sm" :disabled="!scelte.length" @click="emit('crea', scelte)">
          <Icon name="plus" :size="14" /> {{ t('mappaNas.crea', { n: scelte.length }) }}
        </button>
      </footer>
    </div>
  </div>
</template>

<style scoped>
.mappa-nas { --wiz-w: 1080px; }
.riga { display: block; }
.verde { color: var(--color-success-fg); }
.rosso { color: var(--color-danger-fg); }
</style>
