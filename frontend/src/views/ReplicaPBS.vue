<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Icon from '../components/ui/Icon.vue'
import PageHeader from '../components/ui/PageHeader.vue'
import SummaryStrip from '../components/ui/SummaryStrip.vue'
import RowMenu from '../components/ui/RowMenu.vue'
import StatusPill, { type StatusTone } from '../components/ui/StatusPill.vue'
import ModalDialog from '../components/ModalDialog.vue'
import ReplicaPbsWizard from '../components/replica-pbs/ReplicaPbsWizard.vue'
import ReplicaPbsGruppoModal from '../components/replica-pbs/ReplicaPbsGruppoModal.vue'
import replicaPbs, { type Controllo, type ReplicaPbs, type RigaRegistro } from '../services/replicaPbs'
import { useReplicationStore } from '../stores/replication'
import { useToast, errorMessage } from '../stores/toast'
import { confirmDangerous } from '../stores/confirm'
import { dataOra } from '../utils/formato'
import { cronToHuman } from '../utils/cronHuman'

const { t } = useI18n()
const toast = useToast()
const store = useReplicationStore()

const jobs = ref<ReplicaPbs[]>([])
const loading = ref(false)
const wizard = ref(false)
const inModifica = ref<ReplicaPbs | null>(null)
const gruppoInModifica = ref<ReplicaPbs[]>([])
const registroDi = ref<ReplicaPbs | null>(null)
const registro = ref<RigaRegistro[]>([])
const provaDi = ref<ReplicaPbs | null>(null)
const controlli = ref<Controllo[]>([])
const provaInCorso = ref(false)
let timer: ReturnType<typeof setInterval> | null = null

const riepilogo = computed(() => ({
  totali: jobs.value.length,
  inCorso: jobs.value.filter(j => j.current_status === 'running').length,
  falliti: jobs.value.filter(j => j.last_status === 'failed').length,
  bloccate: jobs.value.filter(j => !j.replica_coerente).length,
}))

async function refresh(silenzioso = false) {
  if (!silenzioso) loading.value = true
  try {
    jobs.value = (await replicaPbs.elenco()).data
  } catch (e) {
    if (!silenzioso) toast.error(t('replicaPbs.erroreElenco'), errorMessage(e))
  } finally {
    loading.value = false
  }
}

function stato(j: ReplicaPbs): { label: string; tone: StatusTone } {
  if (j.current_status === 'running') return { label: t('replicaPbs.stato.inCorso', { fase: j.fase || '…' }), tone: 'info' }
  if (!j.replica_coerente) return { label: t('replicaPbs.stato.bloccata'), tone: 'danger' }
  if (j.last_status === 'failed') return { label: t('replicaPbs.stato.fallito'), tone: 'danger' }
  if (j.last_status === 'success') return { label: t('replicaPbs.stato.ok'), tone: 'success' }
  if (!j.primo_giro_fatto) return { label: t('replicaPbs.stato.primoGiro'), tone: 'warning' }
  return { label: t('replicaPbs.stato.inAttesa'), tone: 'neutral' }
}

function eta(iso: string | null) {
  if (!iso) return '—'
  const s = (Date.now() - new Date(iso.endsWith('Z') || iso.includes('+') ? iso : `${iso}Z`).getTime()) / 1000
  if (s < 3600) return t('replicaPbs.minuti', { n: Math.max(1, Math.round(s / 60)) })
  if (s < 172800) return t('replicaPbs.ore', { n: Math.round(s / 3600) })
  return t('replicaPbs.giorni', { n: Math.round(s / 86400) })
}

function byte(b: number | null) {
  if (!b) return '0'
  const u = ['B', 'K', 'M', 'G', 'T']
  let i = 0
  let v = b
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++ }
  return `${v >= 100 ? Math.round(v) : v.toFixed(1)} ${u[i]}`
}

function replica(j: ReplicaPbs) {
  return [j.dest_vm_id, j.dest_vm_name].filter(Boolean).join(' ')
}

function nuova() {
  inModifica.value = null
  wizard.value = true
}
function delGruppo(j: ReplicaPbs) {
  return j.gruppo ? jobs.value.filter(x => x.gruppo === j.gruppo) : [j]
}
function modifica(j: ReplicaPbs) {
  inModifica.value = j
  wizard.value = true
}

async function avvia(j: ReplicaPbs) {
  try {
    await replicaPbs.avvia(j.id)
    toast.success(t('replicaPbs.avviato', { nome: j.name }))
    setTimeout(() => refresh(true), 1500)
  } catch (e) {
    toast.error(t('replicaPbs.erroreAvvio'), errorMessage(e))
  }
}

async function prova(j: ReplicaPbs) {
  provaDi.value = j
  controlli.value = []
  provaInCorso.value = true
  try {
    controlli.value = (await replicaPbs.prova(j.id)).data.controlli
  } catch (e) {
    toast.error(t('replicaPbs.erroreProva'), errorMessage(e))
  } finally {
    provaInCorso.value = false
  }
}

async function apriRegistro(j: ReplicaPbs) {
  registroDi.value = j
  registro.value = []
  try {
    registro.value = (await replicaPbs.registro(j.id)).data
  } catch (e) {
    toast.error(t('replicaPbs.erroreRegistro'), errorMessage(e))
  }
}

async function rifai(j: ReplicaPbs) {
  if (!await confirmDangerous(t('replicaPbs.rifaiTitolo'), t('replicaPbs.rifaiTesto', { id: replica(j), nodo: j.dest_node }))) return
  try {
    await replicaPbs.rifai(j.id)
    await refresh(true)
  } catch (e) {
    toast.error(t('replicaPbs.erroreSalva'), errorMessage(e))
  }
}

async function attiva(j: ReplicaPbs) {
  try {
    await replicaPbs.modifica(j.id, { is_active: !j.is_active })
    await refresh(true)
  } catch (e) {
    toast.error(t('replicaPbs.erroreSalva'), errorMessage(e))
  }
}

async function elimina(j: ReplicaPbs) {
  if (!await confirmDangerous(t('replicaPbs.eliminaTitolo'), t('replicaPbs.eliminaTesto', { id: replica(j), nodo: j.dest_node }), t('comune.elimina'))) return
  try {
    await replicaPbs.elimina(j.id)
    await refresh(true)
  } catch (e) {
    toast.error(t('comune.erroreEliminazione'), errorMessage(e))
  }
}

onMounted(async () => {
  if (!store.nodes.length) await store.fetchNodes()
  await refresh()
  timer = setInterval(() => refresh(true), 15000)
})
onUnmounted(() => { if (timer) clearInterval(timer) })
</script>

<template>
  <div class="rpv-view">
    <PageHeader :title="t('menu.replicaPbs')" :subtitle="t('replicaPbs.sottotitolo')" icon="copy">
      <template #summary>
        <SummaryStrip :items="[
          { label: t('replicaPbs.totali'), value: riepilogo.totali },
          { label: t('replicaPbs.inCorso'), value: riepilogo.inCorso },
          { label: t('replicaPbs.falliti'), value: riepilogo.falliti, tone: riepilogo.falliti ? 'err' : '' },
          { label: t('replicaPbs.bloccate'), value: riepilogo.bloccate, tone: riepilogo.bloccate ? 'err' : '' },
        ]" />
      </template>
      <template #actions>
        <button class="btn btn-sm btn-icon" :disabled="loading" :title="t('comune.aggiorna')" :aria-label="t('comune.aggiorna')" @click="refresh()"><Icon name="refresh" :size="14" :class="{ spin: loading }" /></button>
        <button class="btn btn-primary btn-sm" @click="nuova"><Icon name="plus" :size="14" />{{ t('replicaPbs.nuova') }}</button>
      </template>
    </PageHeader>

    <div class="table-container">
      <table v-if="jobs.length" class="data-table">
        <thead>
          <tr>
            <th>{{ t('replicaPbs.colVm') }}</th>
            <th>{{ t('replicaPbs.colPercorso') }}</th>
            <th>{{ t('replicaPbs.colReplica') }}</th>
            <th>{{ t('replicaPbs.colQuando') }}</th>
            <th>{{ t('replicaPbs.colEta') }}</th>
            <th>{{ t('replicaPbs.colUltimo') }}</th>
            <th>{{ t('comune.stato') }}</th>
            <th>{{ t('comune.azioni') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="j in jobs" :key="j.id" :class="{ 'rpv-spento': !j.is_active }">
            <td>
              <strong>{{ j.vm_id }} · {{ j.vm_name || '—' }}</strong>
              <small class="rpv-sotto">{{ j.gruppo }}</small>
            </td>
            <td>
              {{ j.source_node }} → {{ j.pbs_node }}<template v-if="j.pbs_lettura_node"> → {{ j.pbs_lettura_node }}</template> → {{ j.dest_node }}
              <small class="rpv-sotto">{{ j.dest_storage }}</small>
            </td>
            <td><strong>{{ j.dest_vm_id }}</strong> {{ j.dest_vm_name }}</td>
            <td>{{ j.schedule ? cronToHuman(j.schedule) : t('replicaPbs.aMano') }}</td>
            <td :title="j.ultimo_snapshot || ''">{{ eta(j.ultimo_backup_at) }}</td>
            <td>
              {{ dataOra(j.last_run) }}
              <small v-if="j.last_status === 'success'" class="rpv-sotto">
                {{ j.last_blocchi === null ? t('replicaPbs.ripristinoCompleto') : t('replicaPbs.blocchi', { n: j.last_blocchi, dim: byte(j.last_byte) }) }}<template v-if="j.last_duration"> · {{ Math.round(j.last_duration) }}s</template>
              </small>
              <small v-else-if="j.last_error" class="rpv-sotto text-danger rpv-errore" :title="j.last_error">{{ j.last_error }}</small>
            </td>
            <td><StatusPill :label="stato(j).label" :tone="stato(j).tone" /></td>
            <td class="actions">
              <div class="row-actions">
                <button class="btn btn-sm btn-icon" :disabled="j.current_status === 'running'" :title="t('replicaPbs.avviaOra')" :aria-label="t('replicaPbs.avviaOra')" @click="avvia(j)"><Icon name="play" :size="14" /></button>
                <button class="btn btn-sm btn-icon" :title="t('replicaPbs.provaVuoto')" :aria-label="t('replicaPbs.provaVuoto')" @click="prova(j)"><Icon name="eye" :size="14" /></button>
                <button class="btn btn-sm btn-icon" :disabled="j.current_status === 'running'" :title="t('comune.modifica')" :aria-label="t('comune.modifica')" @click="modifica(j)"><Icon name="pencil" :size="14" /></button>
                <RowMenu :items="[
                  { label: t('comune.registro'), icon: 'scroll-text', action: () => apriRegistro(j) },
                  { label: j.is_active ? t('comune.disattiva') : t('comune.attiva'), icon: j.is_active ? 'pause' : 'power', action: () => attiva(j) },
                  ...(delGruppo(j).length > 1 ? [{ label: t('replicaPbs.gruppo.voce', { n: delGruppo(j).length }), icon: 'pencil', action: () => { gruppoInModifica = delGruppo(j) } }] : []),
                  { label: t('replicaPbs.rifai'), icon: 'refresh', action: () => rifai(j) },
                  { separator: true },
                  { label: t('comune.elimina'), icon: 'trash', danger: true, action: () => elimina(j) },
                ]" />
              </div>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-else-if="!loading" class="rpv-vuoto">
        <p>{{ t('replicaPbs.vuoto') }}</p>
        <button class="btn btn-primary btn-sm" @click="nuova"><Icon name="plus" :size="14" />{{ t('replicaPbs.nuova') }}</button>
      </div>
    </div>

    <ReplicaPbsWizard v-model:visible="wizard" :job="inModifica" @salvato="refresh(true)" />
    <ReplicaPbsGruppoModal :jobs="gruppoInModifica" @chiudi="gruppoInModifica = []" @salvato="refresh(true)" />

    <ModalDialog :visible="!!provaDi" :title="t('replicaPbs.provaTitolo', { nome: provaDi?.name || '' })" width="760px" @update:visible="v => { if (!v) provaDi = null }">
      <p v-if="provaInCorso" class="muted">{{ t('replicaPbs.provaInCorso') }}</p>
      <ul v-else class="rpv-controlli">
        <li v-for="c in controlli" :key="c.controllo">
          <StatusPill :label="c.ok ? '✓' : '✕'" :tone="c.ok ? 'success' : 'danger'" />
          <strong>{{ c.controllo }}</strong>
          <span class="muted">{{ c.dettaglio }}</span>
        </li>
      </ul>
    </ModalDialog>

    <ModalDialog :visible="!!registroDi" :title="t('replicaPbs.registroTitolo', { nome: registroDi?.name || '' })" width="980px" @update:visible="v => { if (!v) registroDi = null }">
      <table v-if="registro.length" class="data-table">
        <thead><tr><th>{{ t('replicaPbs.colInizio') }}</th><th>{{ t('comune.stato') }}</th><th>{{ t('comune.messaggio') }}</th><th>{{ t('replicaPbs.colDurata') }}</th></tr></thead>
        <tbody>
          <tr v-for="r in registro" :key="r.id">
            <td>{{ dataOra(r.started_at) }}<small class="rpv-sotto">{{ r.trigger_source }}</small></td>
            <td><StatusPill :label="r.status" :tone="r.status === 'success' ? 'success' : r.status === 'failed' ? 'danger' : 'info'" /></td>
            <td>{{ r.message }}<small v-if="r.error" class="rpv-sotto text-danger">{{ r.error }}</small><small v-if="r.snapshot" class="rpv-sotto">{{ r.snapshot }}</small></td>
            <td>{{ r.duration ? `${Math.round(r.duration)}s` : '—' }}</td>
          </tr>
        </tbody>
      </table>
      <p v-else class="muted">{{ t('replicaPbs.registroVuoto') }}</p>
    </ModalDialog>
  </div>
</template>

<style scoped>
.rpv-spento { opacity: 0.6; }
.rpv-sotto { display: block; font-size: var(--t-small); color: var(--color-text-secondary); }
.rpv-sotto.text-danger { color: var(--color-danger); }
.rpv-errore { max-width: 320px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rpv-vuoto { padding: 2rem; text-align: center; color: var(--color-text-secondary); }
.rpv-controlli { list-style: none; padding: 0; margin: 0; }
.rpv-controlli li { display: flex; gap: 0.6rem; align-items: baseline; padding: 4px 0; border-bottom: 1px solid var(--color-border); }
</style>
