<template>
  <section class="card jh">
    <header class="jh-testa">
      <h3>{{ t('pbsStato.jobHost') }}</h3>
      <span class="jh-muted">{{ t('pbsStato.jobHostNota') }}</span>
      <span class="jh-spazio" />
      <button class="btn btn-secondary btn-sm" :disabled="carico" @click="carica(true)">
        <Icon name="refresh" :size="14" /> {{ carico ? t('comune.aggiornoInCorso') : t('comune.aggiorna') }}
      </button>
    </header>
    <div v-if="errori.length" class="jh-avviso"><Icon name="alert-triangle" :size="16" /> {{ t('pbsStato.jobHostErrori', { nodi: errori.join(', ') }) }}</div>
    <table class="data-table">
      <thead>
        <tr>
          <th>{{ t('comune.stato') }}</th><th>{{ t('pbsStato.pianificazione') }}</th><th>{{ t('pbsStato.destinazione') }}</th>
          <th>{{ t('pbsStato.vmDelJob') }}</th><th>{{ t('pbsStato.conservazione') }}</th><th>{{ t('pbsStato.prossimaEsecuzione') }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="j in dati?.jobs || []" :key="j.id">
          <td><StatusPill :label="j.enabled ? t('pbsStato.acceso') : t('pbsStato.spento')" :tone="j.enabled ? 'success' : 'neutral'" :icon="j.enabled ? 'check' : 'pause'" :dot="false" /></td>
          <td><strong>{{ j.schedule || '—' }}</strong><div v-if="j.comment" class="jh-muted">{{ j.comment }}</div></td>
          <td>{{ j.storage || '—' }}<div class="jh-muted">{{ j.mode }}</div></td>
          <td class="jh-vm">
            <template v-if="j.all">
              <strong>{{ t('pbsStato.tutteLeVm') }}</strong>
              <div v-if="j.exclude.length" class="jh-muted">{{ t('pbsStato.escluse', { n: j.exclude.length }) }} {{ elenco(j.exclude) }}</div>
            </template>
            <template v-else-if="j.pool">{{ t('pbsStato.pool', { pool: j.pool }) }}</template>
            <template v-else>{{ elenco(j.vms) }}</template>
          </td>
          <td>{{ conservazione(j.retention) }}</td>
          <td>{{ j.enabled && j.next_run ? dataOra(new Date(j.next_run * 1000)) : '—' }}</td>
        </tr>
        <tr v-if="!carico && !(dati?.jobs || []).length"><td colspan="6" class="empty-state-cell">{{ t('pbsStato.nessunJobHost') }}</td></tr>
      </tbody>
    </table>

    <h4>{{ t('pbsStato.ultimeEsecuzioni') }}</h4>
    <p class="jh-muted">{{ t('pbsStato.ultimeEsecuzioniNota') }}</p>
    <table class="data-table">
      <thead>
        <tr>
          <th>{{ t('pbsStato.inizio') }}</th><th>{{ t('comune.nodo') }}</th><th>{{ t('pbsStato.oggetto') }}</th>
          <th>{{ t('pbsStato.nomeVm') }}</th><th>{{ t('pbsStato.durata') }}</th><th>{{ t('comune.stato') }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="e in dati?.runs || []" :key="e.upid">
          <td>{{ e.starttime ? dataOra(new Date(e.starttime * 1000)) : '—' }}</td>
          <td>{{ e.node || '—' }}</td>
          <td>{{ e.vm_id != null ? 'VM ' + e.vm_id : t('pbsStato.jobIntero') }}</td>
          <td>{{ e.vm_name || (e.vm_id != null ? t('pbsStato.nomeIgnoto') : '—') }}</td>
          <td>{{ e.endtime && e.starttime ? minuti(e.endtime - e.starttime) : '—' }}</td>
          <td><StatusPill v-bind="pill(e.esito)" /><span v-if="e.esito === 'failed' || e.esito === 'warning'" class="jh-muted"> {{ e.status }}</span></td>
        </tr>
        <tr v-if="!carico && !(dati?.runs || []).length"><td colspan="6" class="empty-state-cell">{{ t('pbsStato.nessunaEsecuzione') }}</td></tr>
      </tbody>
    </table>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Icon from '../ui/Icon.vue'
import StatusPill, { type StatusTone } from '../ui/StatusPill.vue'
import pbsStato, { type EsitoTask, type PBSJobHostRisposta, type VmRif } from '../../services/pbsStato'
import { useToast, errorMessage } from '../../stores/toast'
import { dataOra } from '../../utils/formato'

const { t } = useI18n()
const toast = useToast()
const dati = ref<PBSJobHostRisposta | null>(null)
const carico = ref(false)
const errori = computed(() => Object.keys(dati.value?.errors || {}))

function elenco(vm: VmRif[]): string {
  return vm.map(v => (v.name ? `${v.name} (${v.id})` : String(v.id))).join(', ') || '—'
}

function conservazione(r: PBSJobHostRisposta['jobs'][number]['retention']): string {
  if (!r) return '—'
  if (typeof r === 'string') return r
  if (r['keep-all']) return t('pbsStato.tieniTutto')
  return (['last', 'hourly', 'daily', 'weekly', 'monthly', 'yearly'] as const)
    .filter(k => r['keep-' + k] != null).map(k => t(`pbsStato.tieni.${k}`, { n: r['keep-' + k] })).join(', ') || '—'
}

function minuti(s: number): string {
  return s < 60 ? t('pbsStato.secondi', { n: s }) : s < 3600
    ? t('pbsStato.minuti', { m: Math.floor(s / 60), s: s % 60 }) : t('pbsStato.ore', { h: Math.floor(s / 3600), m: Math.floor((s % 3600) / 60) })
}

function pill(e: EsitoTask): { label: string; tone: StatusTone; icon: string; dot: boolean } {
  const m: Record<EsitoTask, [StatusTone, string]> = {
    success: ['success', 'check'], warning: ['warning', 'alert-triangle'], failed: ['danger', 'x'], running: ['info', 'circle'],
  }
  return { label: t(`pbsStato.esito.${e}`), tone: m[e][0], icon: m[e][1], dot: false }
}

async function carica(forza = false) {
  carico.value = true
  try { dati.value = (await pbsStato.jobHost(forza)).data } catch (e) { toast.error(errorMessage(e)) } finally { carico.value = false }
}
onMounted(() => carica())
</script>

<style scoped>
.jh { margin-bottom: var(--space-5); }
.jh-testa { display: flex; align-items: center; gap: var(--space-3); margin-bottom: var(--space-3); flex-wrap: wrap; }
.jh-testa h3 { margin: 0; font-size: 1rem; }
.jh h4 { margin: var(--space-5) 0 2px; font-size: 0.9rem; }
.jh-spazio { flex: 1; }
.jh-muted { color: var(--color-text-secondary); font-size: 0.82rem; }
.jh-vm { max-width: 520px; }
.jh-avviso { display: flex; gap: var(--space-2); align-items: center; padding: var(--space-2) var(--space-3); border: 1px solid var(--color-warning-fg); border-left-width: 4px; border-radius: var(--radius-md); margin-bottom: var(--space-3); }
</style>
