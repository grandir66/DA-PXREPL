<template>
  <div class="configura-2fa">
    <p class="passo"><span class="numero">1</span>{{ t('dueFattori.inquadra') }}</p>
    <div class="qr-riquadro">
      <img v-if="qr" :src="qr" :alt="t('dueFattori.qrAlt')" width="180" height="180">
      <span v-else class="text-secondary">{{ t('dueFattori.qrInCorso') }}</span>
    </div>
    <p class="text-secondary nota">{{ t('dueFattori.nonInquadri') }}</p>
    <div class="chiave-riga">
      <code class="chiave font-mono">{{ chiaveAGruppi }}</code>
      <button type="button" class="btn btn-secondary btn-xs" :disabled="!configurazione" @click="copia">
        <Icon name="copy" :size="14" />{{ t('comune.copia') }}
      </button>
    </div>
    <p class="passo"><span class="numero">2</span>{{ t('dueFattori.scriviCodice') }}</p>
    <form class="riga-codice" @submit.prevent="invia">
      <input
        ref="campo"
        v-model="codice"
        class="form-input campo-codice font-mono"
        inputmode="numeric"
        autocomplete="one-time-code"
        maxlength="7"
        placeholder="000000"
        :aria-label="t('dueFattori.codice')"
        required
      >
      <button type="submit" class="btn btn-primary" :disabled="inCorso || !configurazione || pulito.length !== 6">
        {{ inCorso ? t('dueFattori.verificaInCorso') : etichetta }}
      </button>
    </form>
  </div>
</template>

<script setup lang="ts">
// Configurazione della verifica in due passaggi: codice QR, chiave da scrivere a
// mano, primo codice di conferma. La usano il login (configurazione obbligata)
// e il profilo. Il QR si disegna qui, nel browser: il segreto non va altrove.
import { computed, ref, watch } from 'vue'
import QRCode from 'qrcode'
import { useI18n } from 'vue-i18n'
import Icon from '../ui/Icon.vue'
import { useToast } from '../../stores/toast'
import type { ConfigurazioneDueFattori } from '../../services/auth'

const props = defineProps<{
  configurazione: ConfigurazioneDueFattori | null
  inCorso: boolean
  etichetta: string
}>()
const emit = defineEmits<{ conferma: [codice: string] }>()

const { t } = useI18n()
const toast = useToast()
const qr = ref('')
const codice = ref('')
const campo = ref<HTMLInputElement | null>(null)

const pulito = computed(() => codice.value.replace(/\D/g, ''))
const chiaveAGruppi = computed(() => (props.configurazione?.segreto || '').replace(/(.{4})/g, '$1 ').trim())

watch(
  () => props.configurazione?.uri,
  async (uri) => {
    qr.value = ''
    if (!uri) return
    try {
      qr.value = await QRCode.toDataURL(uri, {
        width: 180, margin: 1, errorCorrectionLevel: 'M', color: { dark: '#000000', light: '#ffffff' },
      })
    } catch {
      qr.value = ''
    }
    campo.value?.focus()
  },
  { immediate: true },
)

const copia = async () => {
  try {
    await navigator.clipboard.writeText(props.configurazione?.segreto || '')
    toast.success(t('dueFattori.chiaveCopiata'))
  } catch {
    toast.warning(t('dueFattori.copiaNonRiuscita'))
  }
}

const invia = () => {
  if (pulito.value.length === 6) emit('conferma', pulito.value)
}

defineExpose({ svuota: () => { codice.value = ''; campo.value?.focus() } })
</script>

<style scoped>
.configura-2fa { display: flex; flex-direction: column; gap: 10px; }
.passo { display: flex; align-items: center; gap: 8px; margin: 4px 0 0; font-weight: 500; color: var(--color-text-primary); }
.numero {
  display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0;
  width: 22px; height: 22px; border-radius: 50%;
  background: var(--color-info-dim); color: var(--color-info-fg); font-size: 0.8rem; font-weight: 600;
}
.qr-riquadro {
  align-self: center; display: flex; align-items: center; justify-content: center;
  width: 196px; height: 196px; padding: 8px; border-radius: var(--radius-md);
  background: #ffffff; border: 1px solid var(--color-border);
}
.nota { margin: 0; font-size: 0.85rem; }
.chiave-riga { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.chiave {
  padding: 6px 8px; border-radius: var(--radius-md); background: var(--color-bg-element);
  border: 1px solid var(--color-border); font-size: 0.85rem; letter-spacing: 0.04em; word-break: break-all;
}
.riga-codice { display: flex; gap: 8px; }
.campo-codice { flex: 1; min-width: 0; font-size: 1.25rem; letter-spacing: 0.2em; text-align: center; }
</style>
