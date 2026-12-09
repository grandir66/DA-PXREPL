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
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import lottiService, { type Lotto } from '../../services/replicaLotti'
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
.lt-tabella { width: 100%; font-size: 0.8rem; margin: 0 0 0.5rem 1.4rem; border-collapse: collapse; }
.lt-tabella td { padding: 0.2rem 0.6rem; }
.lt-mono { font-family: var(--font-mono, monospace); }
</style>
