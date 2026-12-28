<template>
  <div class="pp">
    <div class="pp-comandi">
      <button class="btn btn-primary" @click="emit('nuovo')"><Icon name="plus" :size="14" />{{ t('pbsBackup.nuovo') }}</button>
      <router-link :to="{ name: 'settings' }" class="btn btn-secondary">{{ t('pbsBackup.smtp') }}</router-link>
      <span class="pp-spazio" />
      <span v-if="stato?.last_run?.quando" class="pp-muted">{{ t('pbsStato.aggiornato', { quando: dataOra(stato.last_run.quando) }) }}</span>
    </div>

    <LoadingState v-if="carico && !stato" />

    <div v-else-if="stato && !stato.nodes.length" class="card pp-vuoto">{{ t('pbsStato.nessunPbs') }}</div>

    <template v-else-if="stato">
      <div v-if="!stato.enabled" class="pp-avviso">
        <Icon name="alert-triangle" :size="16" />
        <span>{{ t('pbsStato.panLetturaSpenta') }}</span>
        <button class="btn btn-secondary btn-sm" @click="emit('vai', 'pbs')">{{ t('pbsStato.scheda') }}</button>
      </div>

      <section v-for="n in stato.nodes" :key="n.id" class="card pp-pbs">
        <header class="pp-testa">
          <Icon name="database" :size="18" />
          <h3>{{ n.name }}</h3>
          <StatusPill :label="n.is_online ? t('pbsStato.inLinea') : t('pbsStato.fuoriLinea')" :tone="n.is_online ? 'success' : 'danger'" :icon="n.is_online ? 'check' : 'x'" :dot="false" />
          <span v-if="erroreNodo(n.name)" class="pp-muted">{{ erroreNodo(n.name) }}</span>
        </header>

        <div v-for="d in datastoreDi(n.id)" :key="d.datastore" class="pp-ds">
          <div class="pp-ds-nome"><strong>{{ d.datastore }}</strong></div>
          <div class="pp-barra" role="img" :aria-label="t('pbsStato.usatoPerc', { perc: numero(d.used_percent) })">
            <div class="pp-barra-piena" :style="{ width: (d.used_percent ?? 0) + '%' }" />
            <span class="pp-barra-testo">
              <Icon v-if="(d.used_percent ?? 0) >= 85" name="alert-triangle" :size="14" />
              {{ t('pbsStato.usatoPerc', { perc: numero(d.used_percent, { maximumFractionDigits: 1 }) }) }}
            </span>
          </div>
          <div class="pp-numeri">
            <div><span class="pp-etichetta">{{ t('pbsStato.usatoTotale') }}</span><span class="pp-valore">{{ byte(d.used) }} / {{ byte(d.total) }}</span></div>
            <div><span class="pp-etichetta">{{ t('pbsStato.libero') }}</span><span class="pp-valore">{{ byte(d.avail) }}</span></div>
            <div><span class="pp-etichetta">{{ t('pbsStato.deduplica') }}</span><span class="pp-valore">{{ d.dedup ? numero(d.dedup, { maximumFractionDigits: 2 }) + '×' : '—' }}</span></div>
            <div><span class="pp-etichetta">{{ t('pbsStato.panBackup') }}</span><span class="pp-valore">{{ d.snapshots ?? '—' }}<small v-if="d.groups != null"> · {{ t('pbsStato.panVm', { n: d.groups }) }}</small></span></div>
            <div><span class="pp-etichetta">{{ t('pbsStato.pienoStimato') }}</span><span class="pp-valore">{{ d.estimated_full ? dataOra(d.estimated_full).split(',')[0] : '—' }}</span></div>
          </div>
        </div>
        <p v-if="stato.enabled && !datastoreDi(n.id).length" class="pp-muted">{{ t('pbsStato.panNessunDato') }}</p>

        <div v-if="stato.enabled" class="pp-24h">
          <span class="pp-etichetta">{{ t('pbsStato.panUltime24') }}</span>
          <p v-if="n.tasks_error" class="pp-muted">
            ▲ {{ n.tasks_read_at
              ? t('pbsStato.giroIncompleto', { motivo: traduciBackend(n.tasks_error), quando: dataOra(n.tasks_read_at) })
              : t('pbsStato.giroIncompletoMai', { motivo: traduciBackend(n.tasks_error) }) }}
          </p>
          <div class="pp-gruppi">
            <div v-for="g in GRUPPI" :key="g" class="pp-gruppo">
              <span class="pp-gruppo-nome">{{ t(`pbsStato.tipo.${g}`) }}</span>
              <StatusPill v-bind="pillGruppo(n.id, g)" />
            </div>
          </div>
        </div>
      </section>

      <section class="card pp-job">
        <header class="pp-testa"><Icon name="clock" :size="18" /><h3>{{ t('pbsStato.panJob') }}</h3></header>
        <div class="pp-numeri pp-numeri-job">
          <div>
            <span class="pp-etichetta">{{ t('pbsStato.jobHost') }}</span>
            <span class="pp-valore">{{ host ? t('pbsStato.panAccesi', { n: host.jobs.filter(j => j.enabled).length, tot: host.jobs.length }) : '—' }}</span>
          </div>
          <div>
            <span class="pp-etichetta">{{ t('pbsStato.prossimaEsecuzione') }}</span>
            <span class="pp-valore">{{ prossima ? dataOra(new Date(prossima * 1000)) : '—' }}</span>
          </div>
          <div>
            <span class="pp-etichetta">{{ t('pbsStato.panEsecuzioniHost') }}</span>
            <span class="pp-valore"><StatusPill v-if="host" v-bind="pillConteggi(conteggiHost)" /><template v-else>—</template></span>
          </div>
          <div>
            <span class="pp-etichetta">{{ t('pbsStato.jobProdotto') }}</span>
            <span class="pp-valore">{{ t('pbsStato.panAccesi', { n: jobProdotto.attivi, tot: jobProdotto.totale }) }}<small v-if="jobProdotto.falliti"> · {{ t('pbsStato.panNonRiusciti', { n: jobProdotto.falliti }) }}</small></span>
          </div>
        </div>
        <button class="btn btn-secondary btn-sm" @click="emit('vai', 'jobs')">{{ t('pbsStato.panVediJob') }}</button>
      </section>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import Icon from '../ui/Icon.vue'
import LoadingState from '../ui/LoadingState.vue'
import StatusPill, { type StatusTone } from '../ui/StatusPill.vue'
import { type EsitoTask, type PBSJobHostRisposta, type PBSStato } from '../../services/pbsStato'
import { dataOra, numero } from '../../utils/formato'
import { traduciBackend } from '../../i18n/backend'

// Riccardo, 09/12: la pagina d'ingresso riporta i dati generali di tutti i PBS registrati
// (spazio, stato dei job) e i comandi, non solo i pulsanti.
const props = defineProps<{
  jobProdotto: { totale: number; attivi: number; falliti: number }
  stato: PBSStato | null; host: PBSJobHostRisposta | null; carico: boolean
}>()
const stato = computed(() => props.stato)
const host = computed(() => props.host)
const carico = computed(() => props.carico)
const emit = defineEmits<{ (e: 'nuovo'): void; (e: 'vai', scheda: 'jobs' | 'pbs' | 'logs'): void }>()
const { t } = useI18n()

const GRUPPI = ['backup', 'verify', 'prune', 'gc', 'sync'] as const
const TIPI: Record<typeof GRUPPI[number], string[]> = {
  backup: ['backup'], verify: ['verificationjob', 'verify'], prune: ['prunejob', 'prune'],
  gc: ['garbage_collection'], sync: ['syncjob', 'sync'],
}
type Conteggi = Record<EsitoTask, number>


const datastoreDi = (id: number) => (stato.value?.datastores || []).filter(d => d.node_id === id)
const erroreNodo = (nome: string) => stato.value?.last_run?.nodi?.[nome]?.errore || ''
const prossima = computed(() => {
  const v = (host.value?.jobs || []).filter(j => j.enabled && j.next_run).map(j => j.next_run as number)
  return v.length ? Math.min(...v) : null
})
const conteggiHost = computed<Conteggi>(() => {
  const c: Conteggi = { success: 0, warning: 0, failed: 0, running: 0 }
  const da = Date.now() / 1000 - 86400
  for (const e of host.value?.runs || []) if ((e.starttime || 0) >= da) c[e.esito]++
  return c
})

function conteggi(nodo: number, g: typeof GRUPPI[number]): Conteggi {
  const c: Conteggi = { success: 0, warning: 0, failed: 0, running: 0 }
  const righe = stato.value?.tasks_24h_by_node?.[nodo] || {}
  for (const tipo of TIPI[g]) for (const e of Object.keys(c) as EsitoTask[]) c[e] += righe[tipo]?.[e] || 0
  return c
}

function pillConteggi(c: Conteggi): { label: string; tone: StatusTone; icon: string; dot: boolean } {
  const tot = c.success + c.warning + c.failed + c.running
  if (!tot) return { label: t('pbsStato.panNessuno'), tone: 'neutral', icon: 'minus', dot: false }
  if (c.failed) return { label: t('pbsStato.panNonRiuscitiSu', { n: c.failed, tot }), tone: 'danger', icon: 'x', dot: false }
  if (c.warning) return { label: t('pbsStato.panAvvisiSu', { n: c.warning, tot }), tone: 'warning', icon: 'alert-triangle', dot: false }
  return { label: t('pbsStato.panRiusciti', { n: c.success }), tone: 'success', icon: 'check', dot: false }
}
function pillGruppo(nodo: number, g: typeof GRUPPI[number]): { label: string; tone: StatusTone; icon: string; dot: boolean } {
  const c = conteggi(nodo, g)
  const nonLetti = !!stato.value?.nodes.find(n => n.id === nodo)?.tasks_error
  if (nonLetti && !(c.success + c.warning + c.failed + c.running)) {
    return { label: t('pbsStato.taskNonLetti'), tone: 'warning', icon: 'alert-triangle', dot: false }
  }
  return pillConteggi(c)
}

function byte(v: number | null | undefined): string {
  if (v == null) return '—'
  const unita = ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB']
  let i = 0, n = v
  while (n >= 1024 && i < unita.length - 1) { n /= 1024; i++ }
  return numero(n, { maximumFractionDigits: n >= 100 ? 0 : 1 }) + ' ' + unita[i]
}

</script>

<style scoped>
.pp { display: flex; flex-direction: column; gap: var(--space-4); }
.pp-comandi { display: flex; gap: var(--space-2); flex-wrap: wrap; align-items: center; }
.pp-spazio { flex: 1; }
.pp-muted { color: var(--color-text-secondary); font-size: 0.85rem; }
.pp-vuoto { padding: var(--space-5); color: var(--color-text-secondary); }
.pp-avviso { display: flex; gap: var(--space-3); align-items: center; padding: var(--space-3); border: 1px solid var(--color-warning-fg); border-left-width: 4px; border-radius: var(--radius-md); flex-wrap: wrap; }
.pp-testa { display: flex; align-items: center; gap: var(--space-3); margin-bottom: var(--space-4); flex-wrap: wrap; }
.pp-testa h3 { margin: 0; font-size: 1.1rem; }
.pp-ds { display: grid; grid-template-columns: 160px minmax(180px, 320px) 1fr; gap: var(--space-4); align-items: center; padding: var(--space-3) 0; border-top: 1px solid var(--color-border); }
.pp-barra { position: relative; height: 26px; background: var(--color-bg-body); border: 1px solid var(--color-border-hover); border-radius: var(--radius-md); overflow: hidden; }
.pp-barra-piena { height: 100%; background: var(--color-navy-muted); }
.pp-barra-testo { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; gap: 6px; font-weight: 600; text-shadow: 0 0 4px var(--color-bg-body), 0 0 2px var(--color-bg-body); }
.pp-numeri { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: var(--space-4); }
.pp-numeri-job { grid-template-columns: repeat(4, minmax(0, 1fr)); margin-bottom: var(--space-4); }
.pp-numeri > div { display: flex; flex-direction: column; gap: 2px; }
.pp-etichetta { font-size: var(--t-small); color: var(--color-text-secondary); text-transform: uppercase; letter-spacing: 0.04em; }
.pp-valore { font-size: 1.05rem; font-weight: 600; }
.pp-valore small { font-weight: 400; color: var(--color-text-secondary); }
.pp-24h { border-top: 1px solid var(--color-border); padding-top: var(--space-3); margin-top: var(--space-2); }
.pp-gruppi { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: var(--space-4); margin-top: var(--space-2); }
.pp-gruppo { display: flex; flex-direction: column; gap: 4px; align-items: flex-start; }
.pp-gruppo-nome { font-weight: 600; }
@media (max-width: 1100px) { .pp-ds { grid-template-columns: 1fr; } .pp-numeri, .pp-gruppi { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
</style>
