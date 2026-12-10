<template>
  <ModalDialog :visible="visible" :title="titolo" width="860px" @update:visible="v => emit('update:visible', v)">
    <div v-if="caricamento" class="cd-vuoto">{{ t('comune.caricamento') }}</div>
    <div v-else-if="errore" class="cd-errore">{{ errore }}</div>
    <template v-else-if="dati">
      <p class="cd-intro">
        {{ t('copie.intro', { tenute: dati.copie.length, daTenere: dati.da_tenere, nodo: dati.dest_node_name }) }}
        <strong v-if="dati.da_tenere === 0"> ▲ {{ t('copie.nessunaTenuta') }}</strong>
      </p>

      <table v-if="dati.copie.length" class="cd-tabella">
        <thead>
          <tr>
            <th>{{ t('copie.quando') }}</th>
            <th>{{ t('copie.dischi') }}</th>
            <th class="cd-num">{{ t('copie.spazio') }}</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="c in dati.copie" :key="c.quando">
            <td class="cd-mono">{{ dataOra(new Date(c.quando * 1000)) }}</td>
            <td>
              <span v-if="c.completa">● {{ t('copie.completa') }}</span>
              <span v-else class="cd-parziale">◐ {{ t('copie.parziale', { fatti: c.dischi.length, totale: dati.dischi.length }) }}</span>
            </td>
            <td class="cd-num cd-mono">{{ dimensione(c.occupato) }}</td>
            <td class="cd-azioni">
              <button
                class="btn btn-secondary btn-sm"
                :disabled="!c.completa || !puoClonare"
                :title="motivoNoClone(c)"
                @click="apriProva(c)"
              >{{ t('copie.avviaProva') }}</button>
              <button
                class="btn btn-danger btn-sm"
                :disabled="!c.completa"
                :title="c.completa ? '' : t('copie.noCloneParziale')"
                @click="apriRiporta(c)"
              >{{ t('copie.riporta') }}</button>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-else class="cd-vuoto">{{ t('copie.nessuna') }}</div>

      <form v-if="scelta" class="cd-prova" @submit.prevent="creaProva">
        <h4>{{ t('copie.provaTitolo', { quando: dataOra(new Date(scelta.quando * 1000)) }) }}</h4>
        <div class="cd-campi">
          <label>{{ t('copie.nuovoId') }}
            <input v-model.number="nuovoId" type="number" min="100" class="form-input" required />
          </label>
          <label>{{ t('copie.nuovoNome') }}
            <input v-model.trim="nuovoNome" type="text" class="form-input" maxlength="63" required pattern="[A-Za-z0-9]([A-Za-z0-9.\-]*[A-Za-z0-9])?" />
          </label>
          <label class="cd-casella">
            <input v-model="reteStaccata" type="checkbox" /> {{ t('copie.reteStaccata') }}
          </label>
        </div>
        <p class="cd-nota">{{ t('copie.provaNota') }}</p>
        <p v-if="!reteStaccata" class="cd-avviso">▲ {{ t('copie.reteAttaccataAvviso') }}</p>
        <div class="cd-bottoni">
          <button type="button" class="btn btn-secondary btn-sm" @click="scelta = null">{{ t('comune.annulla') }}</button>
          <button type="submit" class="btn btn-primary btn-sm" :disabled="creazione">
            {{ creazione ? t('copie.creazione') : t('copie.creaProva') }}
          </button>
        </div>
      </form>

      <form v-if="daRiportare" class="cd-prova" @submit.prevent="eseguiRiporta">
        <h4>▲ {{ t('copie.riportaTitolo', { quando: dataOra(new Date(daRiportare.quando * 1000)) }) }}</h4>
        <div v-if="anteprimaInCorso" class="cd-nota">{{ t('comune.caricamento') }}</div>
        <div v-else-if="anteprimaErrore" class="cd-avviso">{{ anteprimaErrore }}</div>
        <template v-else-if="siPerde">
          <p class="cd-nota">{{ t('copie.riportaSiPerde') }}</p>
          <ul class="cd-perde">
            <li v-for="(nomi, dataset) in siPerde" :key="dataset">
              <span class="cd-mono">{{ dataset }}</span>:
              <span v-if="nomi.length" class="cd-mono">{{ nomi.join(', ') }}</span>
              <span v-else>{{ t('copie.riportaNessunoSnapshot') }}</span>
            </li>
          </ul>
          <p class="cd-avviso">{{ t('copie.riportaAvviso') }}</p>
          <label class="cd-conferma">{{ t('copie.riportaScrivi') }}
            <input v-model.trim="conferma" type="text" class="form-input" autocomplete="off" />
          </label>
        </template>
        <div class="cd-bottoni">
          <button type="button" class="btn btn-secondary btn-sm" @click="daRiportare = null">{{ t('comune.annulla') }}</button>
          <button type="submit" class="btn btn-danger btn-sm" :disabled="!siPerde || conferma !== 'RIPORTA' || riportoInCorso">
            {{ riportoInCorso ? t('copie.riportoInCorso') : t('copie.riportaConferma') }}
          </button>
        </div>
      </form>

      <details v-if="altri.length" class="cd-altri">
        <summary>{{ t('copie.altriSnapshot') }}</summary>
        <ul>
          <li v-for="a in altri" :key="a.famiglia">{{ t(`copie.famiglia.${a.famiglia}`) }}: <span class="cd-mono">{{ a.quanti }}</span></li>
        </ul>
      </details>
    </template>
  </ModalDialog>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import ModalDialog from '../ModalDialog.vue'
import apiClient from '../../services/api'
import syncJobsService, { type CopiaVm, type CopieVm } from '../../services/syncJobs'
import { dataOra, numero } from '../../utils/formato'
import { useToast, errorMessage } from '../../stores/toast'

const props = defineProps<{ visible: boolean; jobId: number | string | null }>()
const emit = defineEmits<{ (e: 'update:visible', v: boolean): void; (e: 'creata'): void }>()

const { t } = useI18n()
const toast = useToast()

const dati = ref<CopieVm | null>(null)
const caricamento = ref(false)
const errore = ref('')
const scelta = ref<CopiaVm | null>(null)
const nuovoId = ref<number | null>(null)
const nuovoNome = ref('')
const reteStaccata = ref(true)
const creazione = ref(false)

const titolo = computed(() =>
  dati.value
    ? t('copie.titolo', { id: dati.value.vm_id ?? '—', nome: dati.value.vm_name || '', nodo: dati.value.dest_node_name })
    : t('copie.titoloBreve')
)
const puoClonare = computed(() => !!dati.value?.registrata && (dati.value?.vm_type || 'qemu') === 'qemu')
const altri = computed(() =>
  Object.entries(dati.value?.altri_snapshot || {}).map(([famiglia, quanti]) => ({ famiglia, quanti }))
)

function motivoNoClone(c: CopiaVm): string {
  if (!puoClonare.value) return t('copie.noCloneNonRegistrata')
  if (!c.completa) return t('copie.noCloneParziale')
  return ''
}

function dimensione(byte: number): string {
  if (!byte) return '0'
  const unita = ['B', 'K', 'M', 'G', 'T']
  let v = byte
  let i = 0
  while (v >= 1024 && i < unita.length - 1) { v /= 1024; i++ }
  return `${numero(v, { maximumFractionDigits: v < 10 ? 1 : 0 })} ${unita[i]}`
}

async function carica() {
  if (props.jobId == null) return
  caricamento.value = true
  errore.value = ''
  scelta.value = null
  daRiportare.value = null
  try {
    dati.value = (await syncJobsService.copieVm(props.jobId)).data
  } catch (e) {
    dati.value = null
    errore.value = errorMessage(e)
  } finally {
    caricamento.value = false
  }
}

async function apriProva(c: CopiaVm) {
  daRiportare.value = null
  scelta.value = c
  reteStaccata.value = true
  nuovoNome.value = `prova-${(dati.value?.vm_name || String(dati.value?.vm_id || 'vm')).replace(/[^A-Za-z0-9.-]/g, '-')}`.slice(0, 63)
  nuovoId.value = null
  try {
    const r = await apiClient.get(`/vms/node/${dati.value!.dest_node_id}/next-vmid`)
    nuovoId.value = Number(r.data?.next_vmid ?? r.data?.vmid ?? r.data) || null
  } catch {
    /* l'id lo scrive la persona */
  }
}

const daRiportare = ref<CopiaVm | null>(null)
const siPerde = ref<Record<string, string[]> | null>(null)
const anteprimaInCorso = ref(false)
const anteprimaErrore = ref('')
const conferma = ref('')
const riportoInCorso = ref(false)

function sceltaDi(c: CopiaVm): Record<number, string> {
  const snapshot: Record<number, string> = {}
  for (const d of c.dischi) snapshot[d.job_id] = d.snapshot
  return snapshot
}

/** Prima la prova a vuoto: il server dice cosa si perderebbe, senza toccare niente. */
async function apriRiporta(c: CopiaVm) {
  if (props.jobId == null) return
  scelta.value = null
  daRiportare.value = c
  siPerde.value = null
  conferma.value = ''
  anteprimaErrore.value = ''
  anteprimaInCorso.value = true
  try {
    const r = await syncJobsService.riportaACopia(props.jobId, { snapshot: sceltaDi(c), prova: true })
    siPerde.value = r.data.si_perde || {}
  } catch (e) {
    anteprimaErrore.value = errorMessage(e)
  } finally {
    anteprimaInCorso.value = false
  }
}

async function eseguiRiporta() {
  if (!daRiportare.value || conferma.value !== 'RIPORTA' || props.jobId == null) return
  riportoInCorso.value = true
  try {
    await syncJobsService.riportaACopia(props.jobId, { snapshot: sceltaDi(daRiportare.value), prova: false, conferma: 'RIPORTA' })
    toast.success(t('copie.riportata'), t('copie.riportataDett'))
    daRiportare.value = null
    emit('creata')
    await carica()
  } catch (e) {
    toast.error(t('copie.riportaErrore'), errorMessage(e))
  } finally {
    riportoInCorso.value = false
  }
}

async function creaProva() {
  if (!scelta.value || !nuovoId.value || props.jobId == null) return
  creazione.value = true
  try {
    const snapshot: Record<number, string> = {}
    for (const d of scelta.value.dischi) snapshot[d.job_id] = d.snapshot
    const r = await syncJobsService.vmDiProva(props.jobId, {
      nuovo_vmid: nuovoId.value,
      nuovo_nome: nuovoNome.value,
      rete_staccata: reteStaccata.value,
      snapshot,
    })
    const esclusi: string[] = r.data?.dischi_esclusi || []
    toast.success(
      t('copie.provaCreata', { id: nuovoId.value, nome: nuovoNome.value, nodo: r.data?.nodo || '' }),
      esclusi.length ? t('copie.dischiEsclusi', { dischi: esclusi.join(', ') }) : undefined
    )
    scelta.value = null
    emit('creata')
  } catch (e) {
    toast.error(t('copie.provaErrore'), errorMessage(e))
  } finally {
    creazione.value = false
  }
}

watch(() => [props.visible, props.jobId], ([v]) => { if (v) carica() }, { immediate: true })
</script>

<style scoped>
.cd-intro { margin: 0 0 0.75rem; color: var(--color-text-secondary); }
.cd-intro strong { color: var(--color-text-primary, inherit); }
.cd-tabella { width: 100%; border-collapse: collapse; font-size: 0.85rem; }
.cd-tabella th, .cd-tabella td { padding: 4px 10px; border-bottom: 1px solid var(--border-color); text-align: left; }
.cd-num { text-align: right !important; }
.cd-mono { font-family: var(--font-mono); font-size: var(--t-small); }
.cd-azioni { text-align: right !important; white-space: nowrap; }
.cd-parziale, .cd-avviso { font-weight: 600; }
.cd-vuoto, .cd-errore { padding: 1.5rem; text-align: center; color: var(--color-text-secondary); }
.cd-prova { margin-top: 1rem; padding: 0.9rem; border: 1px solid var(--border-color); border-radius: 6px; }
.cd-prova h4 { margin: 0 0 0.6rem; font-size: 0.95rem; }
.cd-campi { display: flex; flex-wrap: wrap; gap: 0.9rem; align-items: flex-end; }
.cd-campi label { display: flex; flex-direction: column; gap: 0.25rem; font-size: var(--t-small); }
.cd-campi .cd-casella { flex-direction: row; align-items: center; gap: 0.4rem; padding-bottom: 0.4rem; }
.cd-nota { margin: 0.6rem 0 0; font-size: var(--t-small); color: var(--color-text-secondary); }
.cd-bottoni { display: flex; justify-content: flex-end; gap: 0.5rem; margin-top: 0.7rem; }
.cd-perde { margin: 0.4rem 0 0.6rem 1.1rem; padding: 0; font-size: var(--t-small); word-break: break-all; }
.cd-conferma { display: flex; flex-direction: column; gap: 0.25rem; font-size: var(--t-small); max-width: 16rem; }
.cd-azioni .btn + .btn { margin-left: 0.35rem; }
.cd-altri { margin-top: 1rem; font-size: 0.82rem; color: var(--color-text-secondary); }
.cd-altri ul { margin: 0.4rem 0 0 1.1rem; padding: 0; }
</style>
