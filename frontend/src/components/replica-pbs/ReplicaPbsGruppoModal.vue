<template>
  <ModalDialog :visible="jobs.length > 0" :title="t('replicaPbs.gruppo.titolo', { nome: jobs[0]?.gruppo || '' })" width="820px" @update:visible="v => { if (!v) emit('chiudi') }">
    <p class="rpg-nota">{{ t('replicaPbs.gruppo.vm', { n: jobs.length, elenco: elencoVm }) }}</p>
    <p class="rpg-nota">{{ t('replicaPbs.gruppo.nota') }}</p>
    <div class="rpg-griglia">
      <div class="field">
        <label>{{ t('replicaPbs.gruppo.nome') }}</label>
        <input v-model="f.gruppo" type="text" class="form-input" maxlength="120" />
      </div>
      <div class="field">
        <label>{{ t('comune.stato') }}</label>
        <select v-model="f.attivo" class="form-input">
          <option v-if="iniziali.attivo === ''" value="">{{ t('replicaPbs.gruppo.diversi') }}</option>
          <option value="si">{{ t('replicaPbs.gruppo.attivo') }}</option>
          <option value="no">{{ t('replicaPbs.gruppo.spento') }}</option>
        </select>
      </div>
      <div class="field">
        <label>{{ t('replicaPbs.notifiche') }}</label>
        <select v-model="f.notify_mode" class="form-input">
          <option v-if="iniziali.notify_mode === ''" value="">{{ t('replicaPbs.gruppo.diversi') }}</option>
          <option v-for="k in ['daily', 'always', 'failure', 'never']" :key="k" :value="k">{{ t(`replicaPbs.notifica.${k}`) }}</option>
        </select>
      </div>
      <div class="field">
        <label>{{ t('replicaPbs.modoBackup') }}</label>
        <select v-model="f.backup_mode" class="form-input">
          <option v-if="iniziali.backup_mode === ''" value="">{{ t('replicaPbs.gruppo.diversi') }}</option>
          <option v-for="k in ['snapshot', 'suspend', 'stop']" :key="k" :value="k">{{ k }}</option>
        </select>
      </div>
      <div class="field">
        <label>{{ t('replicaPbs.tieni') }} <InfoTip :text="t('replicaPbs.tieniAiuto')" /></label>
        <input v-model="f.tieni" type="number" min="1" max="60" class="form-input" :placeholder="iniziali.tieni === '' ? t('replicaPbs.gruppo.diversi') : ''" />
      </div>
    </div>
    <div class="field">
      <label>{{ t('replicaPbs.colQuando') }}</label>
      <div class="rpg-quando">
        <span>{{ orarioComune === undefined ? t('replicaPbs.gruppo.diversi') : orarioComune ? cronToHuman(orarioComune) : t('replicaPbs.aMano') }}</span>
        <label class="checkbox-row"><input v-model="cambiaOrario" type="checkbox" /> {{ t('replicaPbs.gruppo.cambiaOrario') }}</label>
      </div>
      <ScheduleEditor v-if="cambiaOrario" v-model="orario" />
    </div>
    <template #footer>
      <button class="btn btn-secondary" @click="emit('chiudi')">{{ t('comune.annulla') }}</button>
      <button class="btn btn-primary" :disabled="lavora || !valido || !Object.keys(campi).length" @click="salva">{{ t('comune.salvaModifiche') }}</button>
    </template>
  </ModalDialog>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import ModalDialog from '../ModalDialog.vue'
import InfoTip from '../ui/InfoTip.vue'
import ScheduleEditor from '../jobs/ScheduleEditor.vue'
import replicaPbs, { type CampiGruppo, type ReplicaPbs } from '../../services/replicaPbs'
import type { ScheduleConfig } from '../../services/schedule'
import { useToast, errorMessage } from '../../stores/toast'
import { cronToHuman } from '../../utils/cronHuman'

/** «Modifica gruppo» (Riccardo, 14/12): un campo con valori diversi resta com'è se non lo si tocca. */
const props = defineProps<{ jobs: ReplicaPbs[] }>()
const emit = defineEmits<{ (e: 'chiudi'): void; (e: 'salvato'): void }>()
const { t } = useI18n()
const toast = useToast()

// '' = valori diversi fra i job
const vuoti = () => ({ gruppo: '', attivo: '', notify_mode: '', backup_mode: '', tieni: '' as string | number })
const iniziali = ref(vuoti())
const f = ref(vuoti())
const cambiaOrario = ref(false)
const orario = ref<ScheduleConfig>({ kind: 'manual' })
const lavora = ref(false)

const elencoVm = computed(() => props.jobs.map(j => `${j.vm_id} ${j.vm_name || ''}`.trim()).join(', '))

/** Il valore comune a tutti i job, o undefined se ce n'è più di uno. */
function comune<T>(leggi: (j: ReplicaPbs) => T): T | undefined {
  const valori = new Set(props.jobs.map(leggi))
  return valori.size === 1 ? [...valori][0] : undefined
}
const orarioComune = computed(() => comune(j => j.schedule || ''))

const campi = computed<CampiGruppo>(() => {
  const c: CampiGruppo = {}
  const v = f.value
  const i = iniziali.value
  if (v.gruppo.trim() !== i.gruppo) c.gruppo = v.gruppo.trim()
  if (v.attivo !== i.attivo) c.is_active = v.attivo === 'si'
  if (v.notify_mode !== i.notify_mode) c.notify_mode = v.notify_mode
  if (v.backup_mode !== i.backup_mode) c.backup_mode = v.backup_mode
  if (String(v.tieni) !== String(i.tieni)) c.tieni = Number(v.tieni)
  if (cambiaOrario.value) c.schedule_config = orario.value
  return c
})
const valido = computed(() => {
  const n = campi.value.tieni
  return !!f.value.gruppo.trim() && (n === undefined || (Number.isInteger(n) && n >= 1 && n <= 60))
})

// si guarda chi sono i job, non l'array: l'elenco dietro si rilegge ogni 15 secondi
watch(() => props.jobs.map(j => j.id).join(), () => {
  const attivo = comune(j => j.is_active)
  iniziali.value = {
    gruppo: props.jobs[0]?.gruppo || '',
    attivo: attivo === undefined ? '' : attivo ? 'si' : 'no',
    notify_mode: comune(j => j.notify_mode) ?? '',
    backup_mode: comune(j => j.backup_mode) ?? '',
    tieni: comune(j => j.tieni) ?? '',
  }
  f.value = { ...iniziali.value }
  cambiaOrario.value = false
  const base = orarioComune.value === undefined ? null : props.jobs[0]?.schedule_config
  orario.value = base ? { ...base } : { kind: 'daily', time: '02:00' }
}, { immediate: true })

async function salva() {
  lavora.value = true
  try {
    await replicaPbs.modificaGruppo(props.jobs.map(j => j.id), campi.value)
    toast.success(t('replicaPbs.gruppo.salvato', { n: props.jobs.length }))
    emit('salvato')
    emit('chiudi')
  } catch (e) {
    toast.error(t('replicaPbs.erroreSalva'), errorMessage(e))
  } finally {
    lavora.value = false
  }
}
</script>

<style scoped>
.rpg-nota { color: var(--color-text-secondary); margin: 0 0 var(--space-2); }
.rpg-griglia { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: var(--space-3); margin-bottom: var(--space-3); }
.rpg-quando { display: flex; gap: var(--space-3); align-items: center; flex-wrap: wrap; margin-bottom: var(--space-2); }
</style>
