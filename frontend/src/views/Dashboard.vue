<template>
  <div class="dashboard">
    <PageHeader
      :title="t('cruscotto.titolo')"
      :subtitle="t('cruscotto.sottotitolo')"
      icon="home"
    >
      <template #summary>
        <SummaryStrip :items="kpi" clickable @select="vaiA" />
      </template>
      <template #actions>
        <button class="btn btn-sm btn-icon" :disabled="loading" @click="refreshData()" :title="loading ? t('comune.aggiornoInCorso') : t('comune.aggiorna')" :aria-label="t('comune.aggiorna')">
          <Icon name="refresh" :size="14" :class="{ spin: loading }" />
        </button>
      </template>
    </PageHeader>

    <LoadingState v-if="loading && !caricato" />

    <template v-else>
      <!-- Job degli ultimi 14 giorni: una riga per job, una casella per giorno -->
      <section id="cr-job" class="card">
        <div class="card-head">
          <div class="head-t">
            <h2 class="card-title">{{ t('cruscotto.job.titolo') }}</h2>
            <InfoTip :text="t('cruscotto.job.sotto')" />
          </div>
          <div class="head-r">
            <span class="legenda" aria-hidden="true">
              <span><i class="g g-ok">✓</i>{{ t('cruscotto.esito.ok') }}</span>
              <span><i class="g g-err">✕</i>{{ t('cruscotto.esito.err') }}</span>
              <span><i class="g g-warn">▲</i>{{ t('cruscotto.esito.warn') }}</span>
              <span><i class="g g-run">●</i>{{ t('cruscotto.esito.run') }}</span>
              <span><i class="g g-none"></i>{{ t('cruscotto.esito.none') }}</span>
            </span>
            <label class="filtro">
              <input v-model="soloProblemi" type="checkbox" />
              {{ t('cruscotto.job.soloProblemi') }}
            </label>
          </div>
        </div>

        <EmptyState
          v-if="!righeJob.length"
          icon="list"
          :title="t('cruscotto.job.nessuno')"
          :message="t('cruscotto.job.nessunoMsg')"
        />
        <p v-else-if="!gruppiJob.length" class="vuoto">✓ {{ t('cruscotto.job.nessunProblema') }}</p>
        <div v-else class="table-container">
          <table class="data-table job-14">
            <thead>
              <tr>
                <th>{{ t('cruscotto.job.colJob') }}</th>
                <th>{{ t('comune.nodo') }}</th>
                <th class="col-giorni">
                  <div class="giorni testa">
                    <span v-for="g in giorni" :key="g.chiave" :class="{ oggi: g.oggi }" :title="g.etichetta">{{ g.numero }}</span>
                  </div>
                </th>
                <th>{{ t('cruscotto.job.ultima') }}</th>
                <th>{{ t('cruscotto.job.prossima') }}</th>
              </tr>
            </thead>
            <tbody v-for="gr in gruppiJob" :key="gr.tipo">
              <tr class="riga-gruppo">
                <th colspan="5">
                  <IconaJob :tipo="ICONA[gr.tipo]" :size="11" class="ic-gruppo" />
                  {{ t(`cruscotto.tipo.${gr.tipo}`) }}
                  <span class="n">{{ gr.righe.length }}</span>
                  <RouterLink :to="LINK[gr.tipo]" class="link-gruppo">{{ t('cruscotto.job.apri') }}</RouterLink>
                </th>
              </tr>
              <tr v-for="r in gr.righe" :key="r.chiave" :class="{ spento: !r.job.attivo }">
                <td class="col-nome">
                  <span class="nome">{{ r.job.nome }}</span>
                  <span v-if="r.vm" class="sotto"> · {{ r.vm }}</span>
                </td>
                <td>{{ nomeNodo(r.job.nodo_id) }}</td>
                <td class="col-giorni">
                  <div class="giorni">
                    <span
                      v-for="c in r.caselle"
                      :key="c.chiave"
                      class="g"
                      :class="`g-${c.esito}`"
                      :title="c.titolo"
                      :aria-label="c.titolo"
                      role="img"
                    >{{ SEGNO[c.esito] }}</span>
                  </div>
                </td>
                <td class="quando">
                  <template v-if="r.job.ultima">
                    <b v-if="segnoEsito(r.job.ultimo_esito)" class="segno" :class="`s-${esitoStato(r.job.ultimo_esito)}`">{{ segnoEsito(r.job.ultimo_esito) }}</b>
                    {{ breve(r.job.ultima) }}
                  </template>
                  <span v-else class="faint">{{ t('comune.mai') }}</span>
                </td>
                <td class="quando">
                  <span v-if="!r.job.attivo" class="faint">● {{ t('cruscotto.job.spento') }}</span>
                  <template v-else>
                    <b v-if="r.inRitardo" class="segno s-warn" :title="t('cruscotto.kpi.ritardo')">▲</b>
                    {{ r.job.prossima ? breve(r.job.prossima) : '—' }}
                  </template>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <div class="due">
        <!-- Nodi -->
        <section id="cr-nodi" class="card">
          <div class="card-head">
            <div class="head-t">
              <h2 class="card-title">{{ t('cruscotto.nodi.titolo') }}</h2>
              <InfoTip :text="t('cruscotto.nodi.sotto')" />
            </div>
            <RouterLink to="/nodes" class="link-gruppo">{{ t('cruscotto.job.apri') }}</RouterLink>
          </div>
          <EmptyState v-if="!nodes.length" icon="server" :title="t('cruscotto.nodi.nessuno')" :message="t('cruscotto.nodi.nessunoMsg')" />
          <div v-else class="table-container corta">
            <table class="data-table">
              <thead>
                <tr>
                  <th>{{ t('comune.nodo') }}</th>
                  <th>{{ t('comune.stato') }}</th>
                  <th>{{ t('cruscotto.nodi.cpu') }}</th>
                  <th>{{ t('cruscotto.nodi.ram') }}</th>
                  <th>{{ t('cruscotto.nodi.storage') }}</th>
                  <th class="num">{{ t('cruscotto.nodi.vm') }}</th>
                  <th>{{ t('cruscotto.nodi.versione') }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="n in righeNodi" :key="n.id">
                  <td><span class="nome">{{ n.nome }}</span> <span class="sotto">{{ n.tipo }}</span></td>
                  <td><StatusPill :tone="n.inLinea ? 'success' : 'danger'" :label="n.inLinea ? t('comune.inLinea') : t('comune.nonInLineaStato')" /></td>
                  <td>
                    <span v-if="n.cpu != null" class="meter-cell" :title="n.carico">
                      <span class="meter"><span :class="livello(n.cpu, 80, 90)" :style="{ width: n.cpu + '%' }"></span></span>{{ n.cpu.toFixed(0) }}%
                    </span>
                    <span v-else class="faint">{{ metricheLette || !n.inLinea ? '—' : '…' }}</span>
                  </td>
                  <td>
                    <span v-if="n.ram != null" class="meter-cell" :title="n.ramTesto">
                      <span class="meter"><span :class="livello(n.ram, 80, 90)" :style="{ width: n.ram + '%' }"></span></span>{{ n.ram.toFixed(0) }}%
                    </span>
                    <span v-else class="faint">—</span>
                  </td>
                  <td>
                    <span v-if="n.disco != null" class="meter-cell" :title="n.discoTesto">
                      <span class="meter"><span :class="livello(n.disco, 85, 95)" :style="{ width: n.disco + '%' }"></span></span>{{ n.disco.toFixed(0) }}%
                    </span>
                    <span v-else class="faint">—</span>
                  </td>
                  <td class="num">{{ n.vm }}</td>
                  <td :title="n.versioneIntera">{{ n.versione }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <!-- Storage dei nodi e datastore PBS, dal più pieno -->
        <section id="cr-storage" class="card">
          <div class="card-head">
            <div class="head-t">
              <h2 class="card-title">{{ t('cruscotto.storage.titolo') }}</h2>
              <InfoTip :text="t('cruscotto.storage.sotto')" />
            </div>
            <span v-if="erroreDatastore" class="avviso">▲ {{ t('cruscotto.storage.pbsNonLetti') }}</span>
          </div>
          <EmptyState v-if="!righeStorage.length" icon="database" :title="t('cruscotto.storage.nessuno')" />
          <div v-else class="table-container corta">
            <table class="data-table">
              <thead>
                <tr>
                  <th>{{ t('cruscotto.storage.colStorage') }}</th>
                  <th>{{ t('comune.nodo') }}</th>
                  <th>{{ t('comune.tipo') }}</th>
                  <th>{{ t('cruscotto.storage.colOccupazione') }}</th>
                  <th class="num">{{ t('cruscotto.storage.colSpazio') }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="s in righeStorage" :key="s.chiave">
                  <td class="nome">{{ s.nome }}</td>
                  <td>{{ s.nodo }}</td>
                  <td class="sotto">{{ s.tipo }}</td>
                  <td>
                    <span class="meter-cell">
                      <span class="meter lunga"><span :class="livello(s.perc, 85, 95)" :style="{ width: s.perc + '%' }"></span></span>
                      <b v-if="s.perc >= 95" class="segno s-err">✕</b>
                      <b v-else-if="s.perc >= 85" class="segno s-warn">▲</b>
                      {{ s.perc.toFixed(0) }}%
                    </span>
                  </td>
                  <td class="num">{{ gb(s.usato) }} / {{ gb(s.totale) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      </div>

      <!-- Macchine virtuali e loro protezioni -->
      <section id="cr-vm" class="card">
        <div class="card-head">
          <div class="head-t">
            <h2 class="card-title">{{ t('cruscotto.vm.titolo') }}</h2>
            <InfoTip :text="t('cruscotto.vm.sotto')" />
            <span class="conteggio">{{ t('cruscotto.vm.conteggio', { n: righeVm.length, m: vmNonProtette }) }}</span>
          </div>
          <div class="head-r">
            <span v-if="erroriPbs.length" class="avviso">▲ {{ t('cruscotto.vm.pbsNonLetti', { nodi: erroriPbs.join(', ') }) }}</span>
            <label class="filtro">
              <input v-model="soloNonProtette" type="checkbox" />
              {{ t('cruscotto.vm.soloNonProtette') }}
            </label>
          </div>
        </div>
        <EmptyState v-if="!righeVm.length" icon="monitor" :title="t('cruscotto.vm.nessuna')" />
        <p v-else-if="!vmVisibili.length" class="vuoto">✓ {{ t('cruscotto.vm.tutteProtette') }}</p>
        <div v-else class="table-container vm-scroll">
          <table class="data-table">
            <thead>
              <tr>
                <th>{{ t('cruscotto.vm.colVm') }}</th>
                <th>{{ t('comune.nodo') }}</th>
                <th>{{ t('comune.stato') }}</th>
                <th class="c">{{ t('cruscotto.vm.colReplica') }}</th>
                <th class="c">{{ t('cruscotto.vm.colBackup') }}</th>
                <th class="c">{{ t('cruscotto.vm.colSnapshot') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="v in vmVisibili" :key="v.chiave">
                <td><span class="vmid">{{ v.vmid }}</span> · {{ v.nome }}</td>
                <td>{{ v.nodo }}</td>
                <td><StatusPill :tone="v.accesa ? 'success' : 'neutral'" :label="v.stato" /></td>
                <td v-for="p in [v.replica, v.backup, v.snapshot]" :key="p.col" class="c">
                  <span class="prot" :class="`p-${p.esito}`" :title="p.titolo">{{ p.testo }}</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>
  </div>
</template>

<script setup lang="ts">
import IconaJob from '../components/ui/IconaJob.vue'
import type { TipoJob } from '../utils/tipiJob'
// Dashboard (3.43.0): KPI, esiti dei job degli ultimi 14 giorni, nodi, storage
// e VM con le loro protezioni. Tutto in sola lettura: i dati vengono dalle
// cache del backend (nodi, VM, PBS) e dal registro delle esecuzioni; solo le
// metriche di CPU e RAM sono lette in questo momento dai nodi, a parte.
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import dashboardService, {
  type EsecuzioneCruscotto,
  type EsitiRecenti,
  type JobCruscotto,
  type NodeMetrics,
  type ReplicationHealth,
  type TipoJobCruscotto,
} from '../services/dashboard'
import nodesService, { type Node } from '../services/nodes'
import vmsService, { type VM } from '../services/vms'
import pbsStatoService, { type PBSDatastore } from '../services/pbsStato'
import { useToast, errorMessage } from '../stores/toast'
import PageHeader from '../components/ui/PageHeader.vue'
import Icon from '../components/ui/Icon.vue'
import InfoTip from '../components/ui/InfoTip.vue'
import LoadingState from '../components/ui/LoadingState.vue'
import EmptyState from '../components/ui/EmptyState.vue'
import SummaryStrip, { type SummaryItem } from '../components/ui/SummaryStrip.vue'
import StatusPill from '../components/ui/StatusPill.vue'
import { dataOra, numero } from '../utils/formato'

const { t, te, locale } = useI18n()
const toast = useToast()

const GIORNI = 14
const ORDINE: TipoJobCruscotto[] = ['replica', 'replica_pbs', 'ripristino_pbs', 'backup_pbs', 'snapshot_vm', 'nas', 'file', 'host', 'migrazione']
const ICONA: Record<TipoJobCruscotto, TipoJob> = {
  replica: 'replica_zfs',
  replica_pbs: 'replica_pbs',
  ripristino_pbs: 'ripristino_pbs',
  backup_pbs: 'backup_pbs',
  snapshot_vm: 'snapshot',
  nas: 'replica_dati',
  file: 'replica_dati',
  host: 'backup_host',
  migrazione: 'migrazione',
}

const LINK: Record<TipoJobCruscotto, string | { name: string; query?: Record<string, string> }> = {
  replica: '/replication',
  replica_pbs: '/replica-pbs',
  ripristino_pbs: '/replication',
  backup_pbs: { name: 'pbs-backup', query: { tab: 'jobs' } },
  snapshot_vm: '/vm-snapshots',
  nas: '/file-data-replication',
  file: '/file-data-replication',
  host: '/host-backup',
  migrazione: '/migration-jobs',
}

type Esito = 'ok' | 'err' | 'warn' | 'run' | 'none'
const SEGNO: Record<Esito, string> = { ok: '✓', err: '✕', warn: '▲', run: '●', none: '' }
const FALLITI = new Set(['failed', 'error', 'timeout'])
const AVVISI = new Set(['warning', 'partial', 'cancelled', 'canceled'])
const IN_CORSO = new Set(['started', 'running', 'waiting_s3', 'pending', 'queued'])

const loading = ref(false)
const caricato = ref(false)
const esiti = ref<EsitiRecenti | null>(null)
const nodes = ref<Node[]>([])
const metriche = ref<NodeMetrics[]>([])
const metricheLette = ref(false)
const salute = ref<ReplicationHealth | null>(null)
const vms = ref<VM[]>([])
const datastore = ref<PBSDatastore[]>([])
const erroreDatastore = ref(false)
const backupPbs = ref<Record<number, 'ok' | 'err'>>({})
const erroriPbs = ref<string[]>([])
const soloProblemi = ref(false)
const soloNonProtette = ref(false)

onMounted(refreshData)

async function refreshData() {
  loading.value = true
  loadMetriche()
  try {
    await Promise.all([loadEsiti(), loadNodi(), loadVm(), loadSalute(), loadDatastore()])
    await loadBackupPbs()
  } finally {
    loading.value = false
    caricato.value = true
  }
}

async function loadEsiti() {
  try {
    esiti.value = (await dashboardService.getEsitiRecenti(GIORNI)).data
  } catch (e) {
    toast.error(t('cruscotto.erroreEsiti'), errorMessage(e))
  }
}
async function loadNodi() {
  try {
    nodes.value = (await nodesService.getNodes()).data
  } catch (e) {
    toast.error(t('cruscotto.erroreNodi'), errorMessage(e))
  }
}
async function loadVm() {
  try {
    vms.value = (await vmsService.getVMs()).data
  } catch (e) {
    toast.error(t('cruscotto.erroreVm'), errorMessage(e))
  }
}
async function loadSalute() {
  try {
    salute.value = (await dashboardService.getReplicationHealth()).data
  } catch (e) {
    toast.error(t('cruscotto.erroreSalute'), errorMessage(e))
  }
}
async function loadMetriche() {
  try {
    metriche.value = (await dashboardService.getNodesMetrics()).data
  } catch (e) {
    toast.error(t('cruscotto.erroreMetriche'), errorMessage(e))
  } finally {
    metricheLette.value = true
  }
}
async function loadDatastore() {
  try {
    const r = (await pbsStatoService.stato()).data
    datastore.value = r.datastores || []
    erroreDatastore.value = false
  } catch {
    // Si dice nel riquadro dello storage, senza fermare il resto della pagina.
    datastore.value = []
    erroreDatastore.value = true
  }
}
// Ultimo backup su PBS per id VM (14 giorni). Il PBS conosce solo l'id: due
// cluster con lo stesso id si confondono, per questo il titolo lo dice.
async function loadBackupPbs() {
  const pbs = nodes.value.filter(n => n.node_type === 'pbs' && n.is_online)
  const fuori: Record<number, 'ok' | 'err'> = {}
  const errori: string[] = []
  await Promise.all(pbs.map(async n => {
    try {
      const r = (await pbsStatoService.vmStato(n.id)).data || {}
      for (const [vmid, s] of Object.entries(r)) {
        const id = Number(vmid)
        const es = s?.backup?.esito
        if (!es) continue
        if (es === 'success') fuori[id] = 'ok'
        else if (fuori[id] !== 'ok') fuori[id] = 'err'
      }
    } catch {
      errori.push(n.name)
    }
  }))
  backupPbs.value = fuori
  erroriPbs.value = errori
}

// ── Giorni della barra: gli ultimi 14 nel fuso di chi guarda, oggi a destra ──
function chiaveGiorno(d: Date) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
const giorni = computed(() => {
  const oggi = new Date()
  oggi.setHours(12, 0, 0, 0)
  const out: { chiave: string; numero: number; etichetta: string; oggi: boolean }[] = []
  for (let i = GIORNI - 1; i >= 0; i--) {
    const d = new Date(oggi)
    d.setDate(oggi.getDate() - i)
    out.push({
      chiave: chiaveGiorno(d),
      numero: d.getDate(),
      etichetta: d.toLocaleDateString(locale.value, { weekday: 'short', day: 'numeric', month: 'short' }),
      oggi: i === 0,
    })
  }
  return out
})
const inizioFinestra = computed(() => {
  const d = new Date()
  d.setHours(0, 0, 0, 0)
  d.setDate(d.getDate() - (GIORNI - 1))
  return d.getTime()
})

// Esecuzioni nella finestra, per job e per giorno
const esecuzioniPerJob = computed(() => {
  const m = new Map<string, Map<string, EsecuzioneCruscotto[]>>()
  for (const e of esiti.value?.esecuzioni || []) {
    const d = new Date(e.inizio)
    if (Number.isNaN(d.getTime()) || d.getTime() < inizioFinestra.value) continue
    const k = `${e.tipo}:${e.job_id}`
    if (!m.has(k)) m.set(k, new Map())
    const g = m.get(k)!
    const gk = chiaveGiorno(d)
    if (!g.has(gk)) g.set(gk, [])
    g.get(gk)!.push(e)
  }
  return m
})

// Il giorno lo decide l'ULTIMA corsa conclusa (Riccardo, 14/12: con una replica ogni poche
// ore un solo errore del mattino colorava di rosso tutto il giorno anche dopo giri riusciti).
// Gli errori di prima restano nel titolo della casella (✕ n).
function esitoGiorno(es: EsecuzioneCruscotto[], oggi: boolean): Esito {
  if (!es.length) return 'none'
  const ordinate = [...es].sort((a, b) => String(a.inizio).localeCompare(String(b.inizio)))
  const recente = ordinate[ordinate.length - 1]
  if (oggi && recente && IN_CORSO.has(recente.stato)) return 'run'
  const concluse = ordinate.filter(e => !IN_CORSO.has(e.stato))
  const ultima = concluse[concluse.length - 1]
  if (!ultima) return 'warn' // partita e mai conclusa
  if (FALLITI.has(ultima.stato)) return 'err'
  if (ultima.stato === 'success') return 'ok'
  return 'warn'
}

function titoloGiorno(etichetta: string, es: EsecuzioneCruscotto[]): string {
  if (!es.length) return `${etichetta} — ${t('cruscotto.job.nessunaEsecuzione')}`
  const n = (s: Set<string> | string) => es.filter(e => (typeof s === 'string' ? e.stato === s : s.has(e.stato))).length
  const parti = [
    ['✓', n('success')], ['✕', n(FALLITI)], ['▲', n(AVVISI)], ['●', n(IN_CORSO)],
  ].filter(([, c]) => c).map(([s, c]) => `${s} ${c}`)
  let testo = `${etichetta} — ${t('cruscotto.job.esecuzioni', { n: es.length })}: ${parti.join(' · ')}`
  const errore = es.find(e => FALLITI.has(e.stato) && e.messaggio)
  if (errore) testo += `\n${errore.messaggio}`
  return testo
}

const jobInRitardo = computed(() => new Set((salute.value?.jobs || []).filter(j => j.overdue).map(j => j.id)))

function vmDelJob(j: JobCruscotto): string {
  if (!j.vm_ids.length) return ''
  if (j.vm_ids.length > 1) return t('cruscotto.job.vmPiu', { n: j.vm_ids.length })
  return j.vm_nome ? t('cruscotto.job.vm', { id: j.vm_ids[0], nome: j.vm_nome }) : t('cruscotto.job.vmSoloId', { id: j.vm_ids[0] })
}

const righeJob = computed(() => {
  const perJob = esecuzioniPerJob.value
  return (esiti.value?.job || [])
    .map(j => {
      const chiave = `${j.tipo}:${j.id}`
      const g = perJob.get(chiave)
      const caselle = giorni.value.map(d => {
        const es = g?.get(d.chiave) || []
        return { chiave: d.chiave, esito: esitoGiorno(es, d.oggi), titolo: titoloGiorno(d.etichetta, es) }
      })
      const inRitardo = j.tipo === 'replica' && jobInRitardo.value.has(j.id)
      const problemi = inRitardo || caselle.some(c => c.esito === 'err' || c.esito === 'warn')
        || (j.attivo && esitoStato(j.ultimo_esito) === 'err')
      return { chiave, job: j, vm: vmDelJob(j), caselle, inRitardo, problemi, corse: !!g }
    })
    // un job spento resta in vista solo se ha girato nei 14 giorni
    .filter(r => r.job.attivo || r.corse)
})

const gruppiJob = computed(() => {
  const righe = soloProblemi.value ? righeJob.value.filter(r => r.problemi) : righeJob.value
  return ORDINE
    .map(tipo => ({
      tipo,
      righe: righe.filter(r => r.job.tipo === tipo).sort((a, b) => a.job.nome.localeCompare(b.job.nome)),
    }))
    .filter(g => g.righe.length)
})

function esitoStato(s?: string | null): Esito {
  if (!s) return 'none'
  if (s === 'success' || s === 'completed') return 'ok'
  if (FALLITI.has(s)) return 'err'
  if (IN_CORSO.has(s)) return 'run'
  return 'warn'
}
function segnoEsito(s?: string | null): string {
  return SEGNO[esitoStato(s)]
}
function breve(iso: string): string {
  return dataOra(iso, { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })
}

// ── Nodi ──
const nodoPerId = computed(() => new Map(nodes.value.map(n => [n.id, n])))
function nomeNodo(id: number | null | undefined): string {
  if (id == null) return '—'
  return nodoPerId.value.get(id)?.name || `#${id}`
}
function perc(usato?: number | null, totale?: number | null): number | null {
  if (!totale) return null
  return Math.min(100, Math.max(0, ((usato || 0) / totale) * 100))
}
function livello(p: number, medio: number, alto: number): string {
  return p >= alto ? 'alto' : p >= medio ? 'medio' : ''
}
function gb(v?: number | null): string {
  if (v == null) return '—'
  return v >= 1000 ? `${numero(v / 1024, { maximumFractionDigits: 1 })} TB` : `${numero(v, { maximumFractionDigits: 0 })} GB`
}

const righeNodi = computed(() => {
  const perNodo = new Map(metriche.value.map(m => [String(m.node_id), m]))
  return [...nodes.value]
    .sort((a, b) => (a.node_type || 'pve').localeCompare(b.node_type || 'pve') || a.name.localeCompare(b.name))
    .map(n => {
      const m = perNodo.get(String(n.id))
      const ramUsata = m?.memory?.used_gb ?? n.memory?.used_gb
      const ramTot = m?.memory?.total_gb ?? n.memory?.total_gb
      const versioneIntera = n.proxmox_version || n.pbs_version || ''
      const pbs = n.node_type === 'pbs'
      return {
        id: n.id,
        nome: n.name,
        tipo: (n.node_type || 'pve').toUpperCase(),
        inLinea: n.is_online,
        cpu: m?.cpu?.usage_percent ?? null,
        carico: m?.cpu ? t('cruscotto.nodi.carico', { c: [m.cpu.load_1min, m.cpu.load_5min, m.cpu.load_15min].map(x => numero(x, { maximumFractionDigits: 2 })).join(' / ') }) : '',
        ram: perc(ramUsata, ramTot),
        ramTesto: `${gb(ramUsata)} / ${gb(ramTot)}`,
        disco: perc(n.storage_used_gb, n.storage_total_gb),
        discoTesto: `${gb(n.storage_used_gb)} / ${gb(n.storage_total_gb)}`,
        vm: pbs ? '—' : `${n.running_vm_count ?? 0} / ${n.vm_count ?? 0}`,
        versione: versioneIntera.match(/\d+\.\d+(\.\d+)?/)?.[0] || '—',
        versioneIntera,
      }
    })
})

// ── Storage: quelli dei nodi (ultima lettura salvata) e i datastore PBS ──
const righeStorage = computed(() => {
  const fuori = new Map<string, { chiave: string; nome: string; nodo: string; tipo: string; usato: number; totale: number; perc: number }>()
  const conDatastore = datastore.value.length > 0
  for (const n of nodes.value) {
    if (conDatastore && n.node_type === 'pbs') continue
    for (const s of n.host_info?.storage || []) {
      const tot = s.total_gb || 0
      if (!s.name || tot <= 0) continue
      // Lo storage PBS visto dal nodo è lo stesso datastore che leggiamo dal PBS
      if (conDatastore && s.type === 'pbs') continue
      const condiviso = !!s.shared
      const chiave = condiviso ? `condiviso:${s.name}` : `${n.id}:${s.name}`
      if (fuori.has(chiave)) continue
      const usato = s.used_gb || 0
      fuori.set(chiave, {
        chiave,
        nome: s.name,
        nodo: condiviso ? t('cruscotto.storage.condiviso') : n.name,
        tipo: s.type || '',
        usato,
        totale: tot,
        perc: perc(usato, tot) || 0,
      })
    }
  }
  const GIB = 1024 ** 3
  for (const d of datastore.value) {
    if (!d.total) continue
    const usato = (d.used || 0) / GIB
    const totale = d.total / GIB
    fuori.set(`pbs:${d.node_id}:${d.datastore}`, {
      chiave: `pbs:${d.node_id}:${d.datastore}`,
      nome: d.datastore,
      nodo: d.node_name,
      tipo: 'PBS',
      usato,
      totale,
      perc: d.used_percent ?? perc(usato, totale) ?? 0,
    })
  }
  return [...fuori.values()].sort((a, b) => b.perc - a.perc)
})

// ── VM e protezioni ──
type Prot = { col: string; esito: 'ok' | 'warn' | 'copia' | 'no'; testo: string; titolo: string }

const indice = computed(() => {
  const per = { replica: new Map<string, JobCruscotto>(), backup: new Map<string, JobCruscotto>(), snapshot: new Map<string, JobCruscotto>(), copia: new Map<string, JobCruscotto>() }
  for (const j of esiti.value?.job || []) {
    if (!j.attivo) continue
    const dove = j.tipo === 'replica' || j.tipo === 'replica_pbs' || j.tipo === 'ripristino_pbs' ? per.replica
      : j.tipo === 'backup_pbs' ? per.backup
      : j.tipo === 'snapshot_vm' ? per.snapshot : null
    if (!dove) continue
    for (const id of j.vm_ids) dove.set(`${j.nodo_id ?? '*'}:${id}`, j)
    if (j.dest_nodo_id != null && j.dest_vm_id != null) per.copia.set(`${j.dest_nodo_id}:${j.dest_vm_id}`, j)
  }
  return per
})
function trova(m: Map<string, JobCruscotto>, nodo: number | undefined, vmid: number): JobCruscotto | undefined {
  return m.get(`${nodo ?? '*'}:${vmid}`) || m.get(`*:${vmid}`)
}
const NO = (col: string): Prot => ({ col, esito: 'no', testo: '—', titolo: '' })

const righeVm = computed(() => {
  const ix = indice.value
  return vms.value
    .map(v => {
      const vmid = Number(v.vmid)
      const nodo = v.node_id
      const rep = trova(ix.replica, nodo, vmid)
      const copia = nodo != null ? ix.copia.get(`${nodo}:${vmid}`) : undefined
      const bk = trova(ix.backup, nodo, vmid)
      const snap = trova(ix.snapshot, nodo, vmid)
      const pbs = backupPbs.value[vmid]

      let replica: Prot = NO('r')
      if (rep) replica = { col: 'r', esito: 'ok', testo: '✓', titolo: t('cruscotto.vm.jobReplica', { nome: rep.nome }) }
      else if (copia) replica = { col: 'r', esito: 'copia', testo: `● ${t('cruscotto.vm.copia')}`, titolo: t('cruscotto.vm.copiaTitolo', { nodo: nomeNodo(copia.nodo_id) }) }

      let backup: Prot = NO('b')
      if (bk) backup = { col: 'b', esito: 'ok', testo: '✓', titolo: t('cruscotto.vm.jobBackup', { nome: bk.nome }) }
      else if (pbs === 'ok') backup = { col: 'b', esito: 'ok', testo: '✓', titolo: t('cruscotto.vm.backupPbs', { id: vmid }) }
      else if (pbs === 'err') backup = { col: 'b', esito: 'warn', testo: '▲', titolo: t('cruscotto.vm.backupFallito', { id: vmid }) }

      const snapshot: Prot = snap ? { col: 's', esito: 'ok', testo: '✓', titolo: t('cruscotto.vm.jobSnapshot', { nome: snap.nome }) } : NO('s')

      const accesa = v.status === 'running'
      return {
        chiave: `${nodo ?? v.node}:${vmid}`,
        vmid,
        nome: v.name || '—',
        nodo: v.node || nomeNodo(nodo),
        accesa,
        stato: te(`vm.statoVm.${v.status}`) ? t(`vm.statoVm.${v.status}`) : (v.status || '—'),
        replica,
        backup,
        snapshot,
        protetta: replica.esito !== 'no' || backup.esito === 'ok' || snapshot.esito !== 'no',
      }
    })
    .sort((a, b) => a.nodo.localeCompare(b.nodo) || a.vmid - b.vmid)
})
const vmNonProtette = computed(() => righeVm.value.filter(v => !v.protetta).length)
const vmVisibili = computed(() => (soloNonProtette.value ? righeVm.value.filter(v => !v.protetta) : righeVm.value))

// ── KPI in testata ──
const kpi = computed<SummaryItem[]>(() => {
  const inLinea = nodes.value.filter(n => n.is_online).length
  const accese = vms.value.filter(v => v.status === 'running').length
  const attivi = (esiti.value?.job || []).filter(j => j.attivo).length
  const nellaFinestra = (esiti.value?.esecuzioni || []).filter(e => new Date(e.inizio).getTime() >= inizioFinestra.value)
  const riuscite = nellaFinestra.filter(e => e.stato === 'success').length
  const fallite = nellaFinestra.filter(e => FALLITI.has(e.stato)).length
  const ritardo = salute.value?.overdue_group_count || salute.value?.overdue_count || 0
  const inCorso = Math.max(
    righeJob.value.filter(r => r.caselle[r.caselle.length - 1]?.esito === 'run').length,
    salute.value?.running_count || 0,
  )
  const pieni = righeStorage.value.filter(s => s.perc >= 85)
  return [
    { key: 'nodi', value: `${inLinea}/${nodes.value.length}`, label: t('cruscotto.kpi.nodi'), tone: inLinea < nodes.value.length ? 'err' : '' },
    { key: 'vm', value: `${accese}/${vms.value.length}`, label: t('cruscotto.kpi.vm') },
    { key: 'job', value: attivi, label: t('cruscotto.kpi.job') },
    { key: 'ok', value: `✓ ${riuscite}`, label: t('cruscotto.kpi.riuscite'), tone: riuscite ? 'ok' : '' },
    { key: 'ko', value: `✕ ${fallite}`, label: t('cruscotto.kpi.fallite'), tone: fallite ? 'err' : '' },
    { key: 'ritardo', value: ritardo, label: t('cruscotto.kpi.ritardo'), tone: ritardo ? 'warn' : '' },
    { key: 'corso', value: inCorso, label: t('cruscotto.kpi.inCorso') },
    { key: 'storage', value: pieni.length, label: t('cruscotto.kpi.storage'), tone: pieni.some(s => s.perc >= 95) ? 'err' : pieni.length ? 'warn' : '' },
  ]
})

function vaiA(key: string) {
  if (key === 'ko' || key === 'ritardo') soloProblemi.value = true
  const id = ({ nodi: 'cr-nodi', vm: 'cr-vm', storage: 'cr-storage' } as Record<string, string>)[key] || 'cr-job'
  document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}
</script>

<style scoped>
.dashboard {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}
.card {
  background: var(--color-bg-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
  overflow: hidden;
  scroll-margin-top: var(--space-3);
}
.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: var(--space-2) var(--space-3);
  border-bottom: 1px solid var(--color-border);
  background: var(--color-bg-body);
  flex-wrap: wrap;
}
.head-t,
.head-r {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-wrap: wrap;
}
.head-r {
  gap: var(--space-3);
}
.card-title {
  margin: 0;
  font-size: 0.95rem;
  font-weight: 600;
  color: var(--color-text-primary);
}
.conteggio,
.sotto {
  font-size: var(--t-small);
  color: var(--color-text-secondary);
}
.faint {
  color: var(--color-text-tertiary);
}
.vuoto {
  margin: 0;
  padding: var(--space-3);
  font-size: var(--t-small);
  color: var(--color-text-secondary);
}
.avviso {
  font-size: var(--t-small);
  color: var(--color-warning-fg);
}
.filtro {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--t-small);
  color: var(--color-text-primary);
  cursor: pointer;
  white-space: nowrap;
}
.link-gruppo {
  margin-left: var(--space-2);
  font-size: var(--t-small);
  font-weight: 400;
  color: var(--color-info-fg);
}
.nome {
  font-weight: 600;
  color: var(--color-text-primary);
}
.vmid {
  font-variant-numeric: tabular-nums;
  font-weight: 600;
}
.c {
  text-align: center;
}
.segno {
  font-weight: 700;
}
.s-ok { color: var(--color-success-fg); }
.s-err { color: var(--color-danger-fg); }
.s-warn { color: var(--color-warning-fg); }
.s-run,
.s-none { color: var(--color-info-fg); }

/* Barra dei 14 giorni */
.giorni {
  display: grid;
  grid-template-columns: repeat(14, 20px);
  gap: 3px;
}
/* La testata della tabella è scura: i numeri ne prendono il colore */
.giorni.testa span {
  font-size: var(--t-small);
  font-weight: 400;
  text-align: center;
  color: inherit;
  opacity: 0.75;
}
.giorni.testa span.oggi {
  font-weight: 700;
  opacity: 1;
  text-decoration: underline;
  text-underline-offset: 3px;
}
.g {
  display: inline-block;
  width: 20px;
  height: 20px;
  border-radius: 3px;
  font-size: 13px;
  font-style: normal;
  font-weight: 700;
  line-height: 20px;
  text-align: center;
}
.g-ok { background: var(--color-success); color: #fff; }
.g-err { background: var(--color-danger); color: #fff; }
.g-warn { background: var(--color-warning); color: var(--color-navy); }
.g-run { background: var(--color-info); color: #fff; }
.g-none { background: var(--color-bg-body); border: 1px dashed var(--color-border); }
.legenda {
  display: inline-flex;
  gap: var(--space-3);
  font-size: var(--t-small);
  color: var(--color-text-secondary);
}
.legenda > span {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.legenda .g {
  width: 16px;
  height: 16px;
  line-height: 16px;
  font-size: 11px;
}
.job-14 .col-giorni {
  width: 1%;
}
.job-14 .col-nome {
  min-width: 220px;
}
.job-14 td {
  padding-top: 4px;
  padding-bottom: 4px;
}
.job-14 .quando {
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
.job-14 tr.spento td {
  opacity: 0.6;
}
.ic-gruppo { margin-right: 6px; vertical-align: -3px; }
.riga-gruppo th {
  position: static;
  background: var(--color-bg-body);
  font-size: var(--t-small);
  font-weight: 600;
  text-align: left;
  color: var(--color-text-primary);
}
.riga-gruppo .n {
  margin-left: 4px;
  font-weight: 400;
  color: var(--color-text-secondary);
}

/* Nodi e storage affiancati */
.due {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--space-3);
}
@media (max-width: 1280px) {
  .due { grid-template-columns: 1fr; }
}
.corta {
  max-height: 360px;
}
.meter.lunga {
  width: 90px;
}

/* VM */
.vm-scroll {
  max-height: 460px;
}
.prot {
  font-weight: 700;
}
.p-ok { color: var(--color-success-fg); }
.p-warn { color: var(--color-warning-fg); }
.p-copia { font-weight: 400; color: var(--color-text-secondary); }
.p-no { font-weight: 400; color: var(--color-text-tertiary); }
</style>
