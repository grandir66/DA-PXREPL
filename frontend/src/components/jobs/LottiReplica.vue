<template>
  <section v-if="lotti.length" class="lt-riquadro">
    <h3>{{ t('lotto.riquadro') }}</h3>
    <div v-for="l in lotti" :key="l.id" class="lt-lotto">
      <div class="lt-testa" @click="aperto = aperto === l.id ? null : l.id">
        <span class="lt-freccia">{{ aperto === l.id ? '▾' : '▸' }}</span>
        <strong>{{ l.name }}</strong>
        <span class="lt-dove">→ {{ l.dest_node_name }}</span>
        <span class="lt-stato">{{ segno(l.stato) }} {{ t(`lotto.stato.${l.stato}`) }}</span>
        <span class="lt-conti">{{ t('lotto.conti', { tot: l.vm_totali, ok: l.riuscita, ko: l.fallita, mai: l.mai }) }}</span>
        <span class="lt-quando">{{ l.schedule ? cronToHuman(l.schedule) : t('lotto.aMano') }}</span>
        <span class="lt-azioni" @click.stop>
          <button class="btn btn-secondary btn-sm" :disabled="l.stato === 'in_corso' || !l.vm_totali" @click="esegui(l)">{{ t('lotto.esegui') }}</button>
          <button class="btn btn-secondary btn-sm" @click="daAggiungere = l; aggiungiVisibile = true">{{ t('lotto.aggiungiVm') }}</button>
          <button class="btn btn-secondary btn-sm" @click="apriModifica(l)">{{ t('lotto.modifica') }}</button>
          <button class="btn btn-secondary btn-sm" @click="sciogli(l)">{{ t('lotto.sciogli') }}</button>
        </span>
      </div>
      <table v-if="aperto === l.id" class="lt-tabella">
        <tbody>
          <tr v-for="v in l.vm" :key="v.vm_group_id">
            <td class="lt-mono">{{ v.vm_id }}</td>
            <td>{{ v.vm_name }}</td>
            <td class="lt-mono">→ {{ v.dest_vm_id }}</td>
            <td>{{ t('lotto.dischiN', { n: v.dischi }) }}</td>
            <td>{{ segnoVm(v.stato) }} {{ t(`lotto.statoVm.${v.stato}`) }}</td>
            <td>{{ v.ultima ? dataOra(new Date(v.ultima + 'Z')) : '—' }}</td>
            <td class="lt-fine"><button class="btn btn-secondary btn-sm" @click="stacca(l, v)">{{ t('lotto.staccaVm') }}</button></td>
          </tr>
          <tr v-if="!l.vm.length"><td colspan="7">{{ t('lotto.stato.vuoto') }}</td></tr>
        </tbody>
      </table>
    </div>

    <LottoReplicaModal v-model:visible="aggiungiVisibile" :lotto="daAggiungere" @creato="emit('cambiato')" />

    <ModalDialog v-model:visible="modificaVisibile" :title="t('lotto.titoloModifica', { nome: inModifica?.name || '' })" width="760px">
      <div class="lt-campi">
        <div class="field">
          <label>{{ t('lotto.nome') }}</label>
          <input v-model="m.name" type="text" class="form-input" maxlength="120" />
        </div>
        <div class="field">
          <label>{{ t('lotto.copie') }}</label>
          <input v-model.number="m.keep_snapshots" type="number" min="0" max="365" class="form-input" />
          <small>{{ t('lotto.copieAiuto') }}</small>
        </div>
      </div>
      <label class="lt-spunta"><input v-model="m.cambia" type="checkbox" /> {{ t('lotto.cambiaPianificazione') }}</label>
      <ScheduleEditor v-if="m.cambia" v-model="m.schedule_config" @cron="m.schedule = $event" />
      <p class="lt-nota">{{ t('lotto.modificaNota', { n: inModifica?.vm_totali || 0 }) }}</p>
      <template #footer>
        <button class="btn btn-secondary" @click="modificaVisibile = false">{{ t('comune.annulla') }}</button>
        <button class="btn btn-primary" :disabled="!m.name.trim() || lavora" @click="salva">{{ t('comune.salva') }}</button>
      </template>
    </ModalDialog>
  </section>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import lottiService, { type Lotto, type VmNelLotto } from '../../services/replicaLotti'
import type { ScheduleConfig } from '../../services/schedule'
import ModalDialog from '../ModalDialog.vue'
import ScheduleEditor from './ScheduleEditor.vue'
import LottoReplicaModal from './LottoReplicaModal.vue'
import { cronToHuman } from '../../utils/cronHuman'
import { dataOra } from '../../utils/formato'
import { useToast, errorMessage } from '../../stores/toast'

defineProps<{ lotti: Lotto[] }>()
const emit = defineEmits<{ (e: 'cambiato'): void }>()

const { t } = useI18n()
const toast = useToast()
const aperto = ref<number | null>(null)

const SEGNI: Record<string, string> = { riuscito: '●', in_parte: '◐', fallito: '✖', in_corso: '↻', mai: '○', vuoto: '○' }
const segno = (s: string) => SEGNI[s] || ''
const segnoVm = (s: string) => ({ riuscita: '●', fallita: '✖', in_corso: '↻', mai: '○' } as Record<string, string>)[s] || ''

async function esegui(l: Lotto) {
  try {
    const r = await lottiService.esegui(l.id)
    toast.success(t('lotto.avviate', { n: r.data.avviate, saltate: r.data.saltate.length }))
    emit('cambiato')
  } catch (e) {
    toast.error(t('lotto.erroreEsegui'), errorMessage(e))
  }
}

const aggiungiVisibile = ref(false)
const daAggiungere = ref<Lotto | null>(null)
const modificaVisibile = ref(false)
const inModifica = ref<Lotto | null>(null)
const lavora = ref(false)
const m = ref({ name: '', keep_snapshots: 0, cambia: false, schedule: null as string | null, schedule_config: null as ScheduleConfig | null })

function apriModifica(l: Lotto) {
  inModifica.value = l
  m.value = { name: l.name, keep_snapshots: l.keep_snapshots || 0, cambia: false, schedule: l.schedule, schedule_config: l.schedule_config || null }
  modificaVisibile.value = true
}

async function salva() {
  if (!inModifica.value) return
  lavora.value = true
  try {
    await lottiService.modifica(inModifica.value.id, {
      name: m.value.name.trim(),
      keep_snapshots: m.value.keep_snapshots || 0,
      cambia_pianificazione: m.value.cambia,
      ...(m.value.cambia ? { schedule: m.value.schedule, schedule_config: m.value.schedule_config } : {}),
    })
    modificaVisibile.value = false
    emit('cambiato')
  } catch (e) {
    toast.error(t('lotto.erroreModifica'), errorMessage(e))
  } finally {
    lavora.value = false
  }
}

async function stacca(l: Lotto, v: VmNelLotto) {
  if (!window.confirm(t('lotto.confermaStacca', { id: v.vm_id, nome: v.vm_name || '', lotto: l.name }))) return
  try {
    await lottiService.staccaVm(l.id, v.vm_group_id)
    emit('cambiato')
  } catch (e) {
    toast.error(t('lotto.erroreModifica'), errorMessage(e))
  }
}

async function sciogli(l: Lotto) {
  if (!window.confirm(t('lotto.confermaSciogli', { nome: l.name, n: l.vm_totali }))) return
  try {
    await lottiService.sciogli(l.id)
    emit('cambiato')
  } catch (e) {
    toast.error(t('lotto.erroreSciogli'), errorMessage(e))
  }
}
</script>

<style scoped>
.lt-riquadro { border: 1px solid var(--color-border); border-radius: 8px; padding: 0.6rem 0.9rem; margin-bottom: 1rem; }
.lt-riquadro h3 { font-size: 0.9rem; margin: 0 0 0.4rem; }
.lt-lotto + .lt-lotto { border-top: 1px solid var(--color-border); }
.lt-testa { display: flex; align-items: center; gap: 0.9rem; padding: 0.4rem 0; cursor: pointer; font-size: 0.86rem; }
.lt-dove, .lt-conti, .lt-quando { color: var(--color-text-secondary); }
.lt-stato { font-weight: 700; }
.lt-azioni { margin-left: auto; display: flex; gap: 0.4rem; }
.lt-tabella { width: 100%; font-size: var(--t-small); margin: 0 0 0.5rem 1.4rem; border-collapse: collapse; }
.lt-tabella td { padding: 4px 10px; }
.lt-fine { text-align: right; }
.lt-campi { display: grid; grid-template-columns: 2fr 1fr; gap: 0.75rem; margin-bottom: 0.75rem; }
.lt-campi small, .lt-nota { color: var(--color-text-secondary); font-size: var(--t-small); }
.lt-spunta { display: block; margin-bottom: 0.6rem; font-size: 0.86rem; }
.lt-mono { font-family: var(--font-mono, monospace); }
</style>
