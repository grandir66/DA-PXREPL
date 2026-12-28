<template>
  <div class="ps">
    <LoadingState v-if="caricamento && !stato" />

    <EmptyState v-else-if="stato && !stato.enabled" icon="database" :title="t('pbsStato.spenta')" :message="t('pbsStato.spentaNota')">
      <template v-if="auth.isAdmin" #actions>
        <button class="btn btn-primary" :disabled="occupato" @click="accendi(true)">{{ t('comune.accendi') }}</button>
      </template>
    </EmptyState>
    <section v-if="stato && !stato.enabled && nodoId != null" class="ps-inv">
      <h3>{{ t('pbsStato.vmProtette') }}</h3>
      <PBSInventoryPanel integrato :nodo-id="nodoId" @task-vm="filtraVm" />
    </section>

    <template v-if="stato && stato.enabled">
      <!-- 1. Barra in testa -->
      <div class="ps-testa">
        <select v-if="stato.nodes.length > 1" v-model="nodoId" class="form-select" :aria-label="t('pbsStato.nodo')">
          <option v-for="n in stato.nodes" :key="n.id" :value="n.id">{{ n.name }}</option>
        </select>
        <strong v-else-if="nodo">{{ nodo.name }}</strong>
        <span class="muted">{{ t('pbsStato.aggiornato', { quando: dataOra(stato.last_run.quando) }) }}</span>
        <span class="ps-spazio" />
        <button v-if="auth.isAdmin" class="btn btn-secondary btn-sm" :disabled="occupato" @click="accendi(false)">
          {{ t('pbsStato.spegni') }}
        </button>
        <button v-if="auth.isOperator" class="btn btn-secondary btn-sm" :disabled="occupato" @click="aggiornaOra">
          <Icon name="refresh" :size="14" /> {{ occupato ? t('comune.aggiornoInCorso') : t('pbsStato.aggiornaOra') }}
        </button>
      </div>
      <div v-if="erroreGiro" class="ps-avviso">
        <Icon name="alert-triangle" :size="16" /> {{ t('pbsStato.giroFallito', { motivo: erroreGiro }) }}
      </div>
      <div v-if="taskNonLetti" class="ps-avviso">
        <Icon name="alert-triangle" :size="16" /> {{ taskNonLetti }}
      </div>

      <EmptyState v-if="!datastore.length" icon="clock" :title="t('pbsStato.nessunDato')" :message="t('pbsStato.nessunDatoNota')" />

      <!-- 2. Datastore e 6. storico -->
      <section v-for="d in datastore" :key="d.datastore" class="card ps-ds">
        <header class="ps-ds-testa">
          <Icon name="hard-drive" :size="18" />
          <h3>{{ d.datastore }}</h3>
          <span class="muted">{{ d.node_name }}</span>
        </header>
        <div class="ps-barra" role="img" :aria-label="t('pbsStato.usatoPerc', { perc: numero(d.used_percent) })">
          <div class="ps-barra-piena" :style="{ width: (d.used_percent ?? 0) + '%' }" />
          <span class="ps-barra-testo">
            <Icon v-if="(d.used_percent ?? 0) >= 85" name="alert-triangle" :size="14" />
            {{ t('pbsStato.usatoPerc', { perc: numero(d.used_percent, { maximumFractionDigits: 1 }) }) }}
          </span>
        </div>
        <div class="ps-numeri">
          <div><span class="ps-etichetta">{{ t('pbsStato.usatoTotale') }}</span><span class="ps-valore">{{ byte(d.used) }} / {{ byte(d.total) }}</span></div>
          <div><span class="ps-etichetta">{{ t('pbsStato.libero') }}</span><span class="ps-valore">{{ byte(d.avail) }}</span></div>
          <div><span class="ps-etichetta">{{ t('pbsStato.deduplica') }}</span><span class="ps-valore">{{ d.dedup ? numero(d.dedup, { maximumFractionDigits: 1 }) + ' : 1' : '—' }}</span></div>
          <div><span class="ps-etichetta">{{ t('pbsStato.contenuto') }}</span><span class="ps-valore-p">{{ t('pbsStato.gruppiSnapshot', { gruppi: numero(d.groups), snapshot: numero(d.snapshots) }) }}</span></div>
          <div><span class="ps-etichetta">{{ t('pbsStato.pienoStimato') }}</span><span class="ps-valore-p">{{ d.estimated_full ? data(d.estimated_full) : t('pbsStato.nonStimabile') }}</span></div>
          <div>
            <span class="ps-etichetta">{{ t('pbsStato.gc') }}</span>
            <span class="ps-valore-p">
              <StatusPill v-if="d.gc.last_end" v-bind="pillStato(d.gc.last_state)" />
              {{ d.gc.last_end ? dataOra(d.gc.last_end) + ' · ' + durata(d.gc.duration_s) : t('comune.mai') }}
            </span>
            <span class="muted">{{ t('pbsStato.prossima', { quando: dataOra(d.gc.next_run) }) }}</span>
          </div>
        </div>

        <div class="ps-storico">
          <div class="ps-storico-testa">
            <h4>{{ t('pbsStato.storico') }}</h4>
            <div class="ps-periodi">
              <button v-for="p in PERIODI" :key="p" class="ps-periodo" :class="{ attivo: periodo === p }" @click="periodo = p">
                {{ t(`pbsStato.periodi.${p}`) }}
              </button>
            </div>
          </div>
          <p v-if="(storico[d.datastore] || []).length < 2" class="muted">{{ t('pbsStato.storicoVuoto') }}</p>
          <template v-else>
            <svg class="ps-grafico" :viewBox="`0 0 ${W} ${H}`" preserveAspectRatio="none" role="img" :aria-label="t('pbsStato.storico')">
              <line :x1="0" :x2="W" :y1="PAD" :y2="PAD" class="ps-g-totale" />
              <line :x1="0" :x2="W" :y1="H - PAD" :y2="H - PAD" class="ps-g-asse" />
              <polyline :points="linea(d.datastore, 'used')" class="ps-g-usato" />
              <polyline :points="linea(d.datastore, 'dedup')" class="ps-g-dedup" />
            </svg>
            <div class="ps-legenda">
              <span><i class="ps-l ps-l-usato" /> {{ t('pbsStato.legUsato') }}</span>
              <span><i class="ps-l ps-l-totale" /> {{ t('pbsStato.legTotale', { totale: byte(d.total) }) }}</span>
              <span><i class="ps-l ps-l-dedup" /> {{ t('pbsStato.legDedup', { max: numero(maxDedup(d.datastore), { maximumFractionDigits: 1 }) }) }}</span>
              <span class="muted">{{ estremi(d.datastore) }}</span>
            </div>
          </template>
        </div>
      </section>

      <section v-if="nodoId != null" class="ps-inv">
        <h3>{{ t('pbsStato.vmProtette') }}</h3>
        <PBSInventoryPanel integrato :nodo-id="nodoId" @task-vm="filtraVm" />
      </section>

      <!-- 3. Riepilogo 24 ore -->
      <section v-if="datastore.length" class="ps-riepilogo">
        <button
          v-for="r in riepilogo" :key="r.tipo" class="ps-casella" :class="{ attivo: filtri.gruppo === r.tipo }"
          @click="filtri.gruppo = filtri.gruppo === r.tipo ? '' : r.tipo">
          <span class="ps-casella-titolo">{{ t(`pbsStato.tipo.${r.tipo}`) }}</span>
          <span class="ps-conteggi">
            <span :class="{ zero: !r.success }"><Icon name="check" :size="14" /> {{ r.success }} <small>{{ t('pbsStato.riusciti') }}</small></span>
            <span :class="{ zero: !r.warning }"><Icon name="alert-triangle" :size="14" /> {{ r.warning }} <small>{{ t('pbsStato.avvisi') }}</small></span>
            <span :class="{ zero: !r.failed }"><Icon name="x" :size="14" /> {{ r.failed }} <small>{{ t('pbsStato.falliti') }}</small></span>
          </span>
        </button>
      </section>
      <p v-if="datastore.length" class="muted ps-nota">{{ t('pbsStato.riepilogoNota') }}</p>

      <!-- 4. Job pianificati -->
      <section v-if="datastore.length" class="card ps-blocco">
        <h3>{{ t('pbsStato.jobPianificati') }}</h3>
        <table class="data-table">
          <thead>
            <tr>
              <th>{{ t('comune.tipo') }}</th><th>{{ t('pbsStato.datastore') }}</th><th>{{ t('pbsStato.pianificazione') }}</th>
              <th>{{ t('pbsStato.ultima') }}</th><th>{{ t('pbsStato.regole') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="j in righeJob" :key="j.chiave">
              <td>{{ t(`pbsStato.tipo.${j.gruppo}`) }}</td>
              <td>{{ j.datastore || '—' }}</td>
              <td>{{ j.schedule || '—' }}</td>
              <td>
                <template v-if="j.ultimo">
                  <StatusPill v-bind="pillEsito(j.ultimo.esito)" /> {{ dataOra(j.ultimo.started_at) }}
                </template>
                <span v-else class="muted">{{ taskNonLetti ? t('pbsStato.taskNonLetti') : t('pbsStato.nonVista') }}</span>
              </td>
              <td>{{ j.regole || '—' }}</td>
            </tr>
            <tr v-if="!righeJob.length"><td colspan="5" class="empty-state-cell">{{ t('pbsStato.nessunJob') }}</td></tr>
          </tbody>
        </table>
      </section>

      <!-- 5. Task -->
      <section v-if="datastore.length" ref="bloccoTask" class="card ps-blocco">
        <h3>{{ t('pbsStato.task') }}</h3>
        <div class="ps-filtri">
          <select v-model="filtri.gruppo" class="form-select" :aria-label="t('comune.tipo')">
            <option value="">{{ t('pbsStato.tuttiTipi') }}</option>
            <option v-for="g in GRUPPI" :key="g" :value="g">{{ t(`pbsStato.tipo.${g}`) }}</option>
          </select>
          <select v-model="filtri.esito" class="form-select" :aria-label="t('comune.stato')">
            <option value="">{{ t('pbsStato.tuttiEsiti') }}</option>
            <option v-for="e in ESITI" :key="e" :value="e">{{ t(`pbsStato.esito.${e}`) }}</option>
          </select>
          <select v-model.number="filtri.giorni" class="form-select" :aria-label="t('pbsStato.periodo')">
            <option :value="1">{{ t('pbsStato.oggi') }}</option>
            <option v-for="g in [7, 30, 90]" :key="g" :value="g">{{ t('pbsStato.giorni', { n: g }) }}</option>
          </select>
          <button v-if="filtri.vmId != null" class="ps-chip" @click="filtri.vmId = null; filtri.vmNome = ''">
            {{ filtri.vmNome || 'VM' }} ({{ filtri.vmId }}) <Icon name="x" :size="12" />
          </button>
          <label class="ps-tutto"><input v-model="filtri.tutto" type="checkbox" /> {{ t('pbsStato.mostraTutto') }}</label>
          <span class="ps-spazio" />
          <span class="muted">{{ t('pbsStato.totale', { n: numero(totaleTask) }) }}</span>
        </div>
        <table class="data-table">
          <thead>
            <tr>
              <th>{{ t('pbsStato.inizio') }}</th><th>{{ t('comune.tipo') }}</th><th>{{ t('pbsStato.oggetto') }}</th><th>{{ t('pbsStato.nomeVm') }}</th>
              <th>{{ t('pbsStato.durata') }}</th><th>{{ t('comune.stato') }}</th>
            </tr>
          </thead>
          <tbody>
            <template v-for="k in task" :key="k.id">
              <tr :class="{ 'ps-apribile': k.esito !== 'success' && k.esito !== 'running' }" @click="apri(k)">
                <td>{{ dataOra(k.started_at) }}</td>
                <td>{{ te(`pbsStato.tipo.${k.worker_type}`) ? t(`pbsStato.tipo.${k.worker_type}`) : k.worker_type }}</td>
                <td>{{ oggetto(k) }}</td>
                <td>{{ k.vm_name || (k.vm_id != null ? t('pbsStato.nomeIgnoto') : '—') }}</td>
                <td>{{ durata(k.duration_s) }}</td>
                <td><StatusPill v-bind="pillEsito(k.esito)" /></td>
              </tr>
              <tr v-if="aperto === k.id">
                <td colspan="6">
                  <p class="ps-stato-testo">{{ k.status }}</p>
                  <pre v-if="logAperto" class="ps-log">{{ logAperto }}</pre>
                  <p v-else class="muted">{{ t('pbsStato.senzaLog') }}</p>
                </td>
              </tr>
            </template>
            <tr v-if="!task.length"><td colspan="6" class="empty-state-cell">{{ taskNonLetti || t('pbsStato.nessunTask') }}</td></tr>
          </tbody>
        </table>
        <div v-if="totaleTask > PAGINA" class="ps-pagine">
          <button class="btn btn-secondary btn-sm" :disabled="pagina === 0" @click="pagina--">{{ t('comune.indietro') }}</button>
          <span class="muted">{{ pagina + 1 }} / {{ Math.ceil(totaleTask / PAGINA) }}</span>
          <button class="btn btn-secondary btn-sm" :disabled="(pagina + 1) * PAGINA >= totaleTask" @click="pagina++">{{ t('comune.avanti') }}</button>
        </div>
      </section>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Icon from '../ui/Icon.vue'
import StatusPill, { type StatusTone } from '../ui/StatusPill.vue'
import EmptyState from '../ui/EmptyState.vue'
import LoadingState from '../ui/LoadingState.vue'
import PBSInventoryPanel from './PBSInventoryPanel.vue'
import pbsStato, { type EsitoTask, type PBSStato, type PBSStoricoPunto, type PBSTask } from '../../services/pbsStato'
import { useAuthStore } from '../../stores/auth'
import { useToast, errorMessage } from '../../stores/toast'
import { data, dataOra, numero } from '../../utils/formato'
import { traduciBackend } from '../../i18n/backend'

const { t, te } = useI18n()
const auth = useAuthStore()
const toast = useToast()

// Un «gruppo» è quello che l'utente chiama job: dentro ci sono più tipi di task del PBS.
const GRUPPI = ['backup', 'verify', 'prune', 'gc', 'sync'] as const
type Gruppo = typeof GRUPPI[number]
const TIPI: Record<Gruppo, { lavoro: string[]; tutti: string[] }> = {
  backup: { lavoro: ['backup'], tutti: ['backup'] },
  verify: { lavoro: ['verificationjob'], tutti: ['verificationjob', 'verify'] },
  prune: { lavoro: ['prunejob'], tutti: ['prunejob', 'prune'] },
  gc: { lavoro: ['garbage_collection'], tutti: ['garbage_collection'] },
  sync: { lavoro: ['syncjob'], tutti: ['syncjob', 'sync'] },
}
const ESITI: EsitoTask[] = ['success', 'warning', 'failed', 'running']
const PERIODI = [30, 90, 365, 730]
const PAGINA = 50
const W = 1000, H = 160, PAD = 12

const stato = ref<PBSStato | null>(null)
const caricamento = ref(false)
const occupato = ref(false)
const nodoId = ref<number | null>(null)
const periodo = ref(90)
const storico = ref<Record<string, PBSStoricoPunto[]>>({})
const task = ref<PBSTask[]>([])
const totaleTask = ref(0)
const pagina = ref(0)
const aperto = ref<number | null>(null)
const logAperto = ref<string | null>(null)
const ultimi = ref<Record<string, PBSTask>>({})
const filtri = reactive({ gruppo: '' as Gruppo | '', esito: '' as EsitoTask | '', giorni: 7, tutto: false, vmId: null as number | null, vmNome: '' })
const bloccoTask = ref<HTMLElement | null>(null)

function filtraVm(vmid: number, nome: string) {
  filtri.gruppo = ''
  filtri.giorni = 30
  filtri.vmNome = nome
  filtri.vmId = vmid
  bloccoTask.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

const nodo = computed(() => stato.value?.nodes.find(n => n.id === nodoId.value) || null)
const datastore = computed(() => (stato.value?.datastores || []).filter(d => d.node_id === nodoId.value))
const erroreGiro = computed(() => (nodo.value && stato.value?.last_run.nodi?.[nodo.value.name]?.errore) || '')

const taskNonLetti = computed(() => {
  const n = nodo.value
  if (!n?.tasks_error) return ''
  const motivo = traduciBackend(n.tasks_error)
  return n.tasks_read_at
    ? t('pbsStato.giroIncompleto', { motivo, quando: dataOra(n.tasks_read_at) })
    : t('pbsStato.giroIncompletoMai', { motivo })
})

const riepilogo = computed(() => GRUPPI.map(g => {
  const r = { tipo: g, success: 0, warning: 0, failed: 0 }
  for (const tipo of TIPI[g].lavoro) {
    const c = stato.value?.tasks_24h[tipo]
    if (c) { r.success += c.success || 0; r.warning += c.warning || 0; r.failed += c.failed || 0 }
  }
  return r
}))

function regole(tipo: string, c: Record<string, unknown> | null): string {
  if (!c) return ''
  if (tipo === 'prune') {
    return (['last', 'hourly', 'daily', 'weekly', 'monthly', 'yearly'] as const)
      .filter(k => c['keep-' + k] != null).map(k => t(`pbsStato.tieni.${k}`, { n: c['keep-' + k] as number })).join(', ')
  }
  if (tipo === 'verify' && c['outdated-after'] != null) return t('pbsStato.riverifica', { n: c['outdated-after'] as number })
  if (tipo === 'sync' && c.remote) return t('pbsStato.daRemoto', { remoto: String(c.remote) })
  return ''
}

const righeJob = computed(() => {
  const righe = (stato.value?.jobs || []).filter(j => j.node_id === nodoId.value).map(j => ({
    chiave: j.type + j.job_id, gruppo: j.type as Gruppo, datastore: j.datastore, schedule: j.schedule,
    regole: regole(j.type, j.config), ultimo: ultimi.value[TIPI[j.type as Gruppo].lavoro[0] + ':' + (j.datastore || '')],
  }))
  for (const d of datastore.value) {
    righe.push({ chiave: 'gc' + d.datastore, gruppo: 'gc', datastore: d.datastore, schedule: d.gc.schedule,
      regole: '', ultimo: ultimi.value['garbage_collection:' + d.datastore] })
  }
  return righe
})

function byte(v: number | null | undefined): string {
  if (v == null) return '—'
  const unita = ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB']
  let i = 0, n = v
  while (n >= 1024 && i < unita.length - 1) { n /= 1024; i++ }
  return numero(n, { maximumFractionDigits: n >= 100 ? 0 : 1 }) + ' ' + unita[i]
}

function durata(s: number | null | undefined): string {
  if (s == null) return '—'
  if (s < 60) return t('pbsStato.secondi', { n: s })
  if (s < 3600) return t('pbsStato.minuti', { m: Math.floor(s / 60), s: s % 60 })
  return t('pbsStato.ore', { h: Math.floor(s / 3600), m: Math.floor((s % 3600) / 60) })
}

function pillEsito(e: EsitoTask): { label: string; tone: StatusTone; icon: string; dot: boolean; pulse?: boolean } {
  const m: Record<EsitoTask, [StatusTone, string]> = {
    success: ['success', 'check'], warning: ['warning', 'alert-triangle'], failed: ['danger', 'x'], running: ['info', 'circle'],
  }
  return { label: t(`pbsStato.esito.${e}`), tone: m[e][0], icon: m[e][1], dot: false, pulse: e === 'running' }
}

function pillStato(s: string | null) {
  return pillEsito(s === 'OK' ? 'success' : (s || '').toUpperCase().startsWith('WARNINGS') ? 'warning' : 'failed')
}

function oggetto(k: PBSTask): string {
  const w = k.worker_id || ''
  const senza = k.datastore && w.startsWith(k.datastore) ? w.slice(k.datastore.length).replace(/^:+/, '') : w
  return senza || k.datastore || '—'
}

function valori(ds: string, campo: 'used' | 'dedup'): number[] {
  return (storico.value[ds] || []).map(p => p[campo] ?? 0)
}
function maxDedup(ds: string): number { return Math.max(0, ...valori(ds, 'dedup')) }
function linea(ds: string, campo: 'used' | 'dedup'): string {
  const punti = storico.value[ds] || []
  const v = valori(ds, campo)
  const max = campo === 'used' ? Math.max(1, ...punti.map(p => p.total ?? 0)) : Math.max(1, maxDedup(ds) * 1.4)  // la deduplica resta sotto la linea del totale
  return v.map((y, i) => `${(i * W / Math.max(1, v.length - 1)).toFixed(1)},${(H - PAD - (y / max) * (H - 2 * PAD)).toFixed(1)}`).join(' ')
}
function estremi(ds: string): string {
  const p = storico.value[ds] || []
  return p.length ? `${data(p[0]!.day)} → ${data(p[p.length - 1]!.day)}` : ''
}

async function caricaStato() {
  caricamento.value = true
  try {
    stato.value = (await pbsStato.stato()).data
    if (nodoId.value == null || !stato.value.nodes.some(n => n.id === nodoId.value)) {
      nodoId.value = stato.value.nodes[0]?.id ?? null
    }
  } catch (e) {
    toast.error(errorMessage(e))
  } finally {
    caricamento.value = false
  }
}

async function caricaStorico() {
  if (nodoId.value == null) return
  const nuovo: Record<string, PBSStoricoPunto[]> = {}
  for (const d of datastore.value) {
    try { nuovo[d.datastore] = (await pbsStato.storico(nodoId.value, d.datastore, periodo.value)).data } catch { nuovo[d.datastore] = [] }
  }
  storico.value = nuovo
}

async function caricaUltimi() {
  if (nodoId.value == null) return
  const nuovo: Record<string, PBSTask> = {}
  for (const tipo of ['verificationjob', 'prunejob', 'syncjob', 'garbage_collection']) {
    try {
      const r: { total: number; items: PBSTask[] } = (await pbsStato.tasks({ node_id: nodoId.value, worker_type: tipo, giorni: 30, limit: 20 })).data
      for (const k of r.items) {
        const chiave = tipo + ':' + (k.datastore || '')
        if (!nuovo[chiave]) nuovo[chiave] = k
      }
    } catch { /* la tabella dei job resta senza ultima esecuzione */ }
  }
  ultimi.value = nuovo
}

async function caricaTask() {
  if (nodoId.value == null || !stato.value?.enabled) return
  const g = filtri.gruppo
  // Con una VM scelta si vedono tutti i suoi task, anche prune e verify della singola VM.
  const largo = filtri.tutto || filtri.vmId != null
  const tipi = g ? (largo ? TIPI[g].tutti : TIPI[g].lavoro) : (largo ? (filtri.tutto ? [] : GRUPPI.flatMap(x => TIPI[x].tutti)) : GRUPPI.flatMap(x => TIPI[x].lavoro))
  try {
    const r = (await pbsStato.tasks({
      node_id: nodoId.value, giorni: filtri.giorni, limit: PAGINA, offset: pagina.value * PAGINA,
      esito: filtri.esito || undefined, vm_id: filtri.vmId ?? undefined, worker_types: tipi.length ? tipi.join(',') : undefined,
    })).data
    task.value = r.items
    totaleTask.value = r.total
  } catch (e) {
    toast.error(errorMessage(e))
  }
}

async function apri(k: PBSTask) {
  if (k.esito === 'success' || k.esito === 'running') return
  if (aperto.value === k.id) { aperto.value = null; return }
  logAperto.value = null
  aperto.value = k.id
  try { logAperto.value = (await pbsStato.task(k.id)).data.log || null } catch { logAperto.value = null }
}

async function accendi(acceso: boolean) {
  occupato.value = true
  try {
    await pbsStato.imposta(acceso)
    if (acceso) { try { await pbsStato.aggiorna() } catch { /* il primo giro lo rifà lo scheduler */ } }
    await tutto()
  } catch (e) {
    toast.error(errorMessage(e))
  } finally {
    occupato.value = false
  }
}

async function aggiornaOra() {
  occupato.value = true
  try {
    await pbsStato.aggiorna()
    await tutto()
  } catch (e) {
    toast.error(errorMessage(e))
  } finally {
    occupato.value = false
  }
}

async function tutto() {
  await caricaStato()
  await Promise.all([caricaStorico(), caricaUltimi(), caricaTask()])
}

watch(nodoId, (n, prima) => { if (prima != null && n !== prima) { pagina.value = 0; Promise.all([caricaStorico(), caricaUltimi(), caricaTask()]) } })
watch(periodo, caricaStorico)
watch(filtri, () => { pagina.value = 0; aperto.value = null; caricaTask() })
watch(pagina, caricaTask)
onMounted(tutto)
</script>

<style scoped>
.ps { display: flex; flex-direction: column; gap: var(--space-4); }
.ps-testa, .ps-filtri, .ps-pagine { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.ps-spazio { flex: 1; }
.ps-inv h3 { margin: 0 0 var(--space-3); font-size: 1rem; }
.ps-chip { display: inline-flex; align-items: center; gap: 6px; background: var(--color-bg-element); color: var(--color-text-primary); border: 1px solid var(--color-text-primary); border-radius: 999px; padding: 3px 10px; cursor: pointer; font-weight: 600; }
.muted { color: var(--color-text-secondary); }
.ps select { background: var(--color-bg-element); color: var(--color-text-primary); border: 1px solid var(--color-border); border-radius: var(--radius-md); padding: 6px 10px; }
.ps-avviso { display: flex; gap: var(--space-2); align-items: center; padding: var(--space-3); border: 1px solid var(--color-warning-fg); border-left-width: 4px; border-radius: var(--radius-md); color: var(--color-text-primary); }
.ps-ds-testa { display: flex; align-items: center; gap: var(--space-2); margin-bottom: var(--space-3); }
.ps-ds-testa h3, .ps-blocco h3 { margin: 0; font-size: 1rem; }
.ps-blocco h3 { margin-bottom: var(--space-3); }
/* Pieno chiaro su fondo scuro: la quota si legge per luminanza, non per tinta. */
.ps-barra { position: relative; height: 28px; background: var(--color-bg-body); border: 1px solid var(--color-border-hover); border-radius: var(--radius-md); overflow: hidden; }
.ps-barra-piena { height: 100%; background: var(--color-text-secondary); }
.ps-barra-testo { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; gap: 6px; font-weight: 600; color: var(--color-text-primary); text-shadow: 0 0 4px var(--color-bg-body), 0 0 2px var(--color-bg-body); }
.ps-numeri { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--space-4); margin-top: var(--space-4); }
.ps-numeri > div { display: flex; flex-direction: column; gap: 2px; }
.ps-etichetta { font-size: var(--t-small); color: var(--color-text-secondary); text-transform: uppercase; letter-spacing: 0.04em; }
.ps-valore { font-size: 1.5rem; font-weight: 600; }
.ps-valore-p { font-size: 0.95rem; display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; }
.ps-storico { margin-top: var(--space-5); border-top: 1px solid var(--color-border); padding-top: var(--space-4); }
.ps-storico-testa { display: flex; justify-content: space-between; align-items: center; margin-bottom: var(--space-2); }
.ps-storico-testa h4 { margin: 0; font-size: 0.9rem; }
.ps-periodi { display: flex; gap: 4px; }
.ps-periodo { background: none; border: 1px solid var(--color-border); color: var(--color-text-secondary); padding: 2px 10px; border-radius: var(--radius-md); cursor: pointer; }
.ps-periodo.attivo { border-color: var(--color-text-primary); color: var(--color-text-primary); font-weight: 600; }
.ps-grafico { width: 100%; height: 160px; display: block; }
.ps-g-asse { stroke: var(--color-border); stroke-width: 1; }
.ps-g-totale { stroke: var(--color-text-secondary); stroke-width: 1; stroke-dasharray: 8 6; vector-effect: non-scaling-stroke; }
.ps-g-usato { fill: none; stroke: var(--color-text-primary); stroke-width: 2.5; vector-effect: non-scaling-stroke; }
.ps-g-dedup { fill: none; stroke: var(--color-text-secondary); stroke-width: 1.5; stroke-dasharray: 2 4; vector-effect: non-scaling-stroke; }
.ps-legenda { display: flex; gap: var(--space-4); flex-wrap: wrap; font-size: var(--t-small); margin-top: var(--space-2); }
.ps-l { display: inline-block; width: 26px; height: 0; vertical-align: middle; border-top: 3px solid var(--color-text-primary); }
.ps-l-totale { border-top: 1px dashed var(--color-text-secondary); }
.ps-l-dedup { border-top: 2px dotted var(--color-text-secondary); }
.ps-riepilogo { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: var(--space-3); }
.ps-casella { text-align: left; background: var(--color-bg-surface); border: 1px solid var(--color-border); border-radius: var(--radius-md); padding: var(--space-3) var(--space-4); color: var(--color-text-primary); cursor: pointer; display: flex; flex-direction: column; gap: var(--space-2); }
.ps-casella.attivo { border-color: var(--color-text-primary); border-width: 2px; }
.ps-casella-titolo { font-size: var(--t-small); color: var(--color-text-secondary); text-transform: uppercase; letter-spacing: 0.04em; }
.ps-conteggi { display: flex; flex-direction: column; gap: 2px; }
.ps-conteggi > span { display: flex; align-items: center; gap: 6px; font-weight: 700; font-size: 1.05rem; }
.ps-conteggi small { font-weight: 400; font-size: var(--t-small); color: var(--color-text-secondary); }
.ps-conteggi > span.zero { font-weight: 400; color: var(--color-text-tertiary); }
.ps-nota { margin: calc(-1 * var(--space-2)) 0 0; font-size: var(--t-small); }
.ps-tutto { display: flex; align-items: center; gap: 6px; }
.ps-apribile { cursor: pointer; }
.ps-stato-testo { margin: 0 0 var(--space-2); font-weight: 600; }
.ps-log { margin: 0; padding: var(--space-3); background: var(--color-bg-body); border: 1px solid var(--color-border); border-radius: var(--radius-md); font-size: var(--t-small); white-space: pre-wrap; max-height: 320px; overflow: auto; }
.ps-pagine { justify-content: flex-end; margin-top: var(--space-3); }
@media (max-width: 1100px) { .ps-riepilogo { grid-template-columns: repeat(2, minmax(0, 1fr)); } .ps-numeri { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
</style>
