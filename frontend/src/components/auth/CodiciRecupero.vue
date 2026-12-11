<template>
  <div class="codici-recupero">
    <div class="avviso-codici">▲ {{ t('dueFattori.salvaliAdesso') }}</div>
    <ol class="griglia-codici">
      <li v-for="c in codici" :key="c"><code class="font-mono">{{ c }}</code></li>
    </ol>
    <div class="azioni">
      <button type="button" class="btn btn-secondary btn-sm" @click="copia">
        <Icon name="copy" :size="14" />{{ t('comune.copia') }}
      </button>
      <button type="button" class="btn btn-secondary btn-sm" @click="scarica">
        <Icon name="download" :size="14" />{{ t('dueFattori.scaricaTxt') }}
      </button>
    </div>
    <label class="casella">
      <input v-model="salvati" type="checkbox"> {{ t('dueFattori.liHoSalvati') }}
    </label>
    <button type="button" class="btn btn-primary w-full" :disabled="!salvati" @click="emit('continua')">
      {{ t('dueFattori.continua') }}
    </button>
  </div>
</template>

<script setup lang="ts">
// Codici di recupero appena creati: si vedono una volta sola. «Continua» si
// sblocca solo dopo aver detto di averli salvati.
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Icon from '../ui/Icon.vue'
import { useToast } from '../../stores/toast'

const props = defineProps<{ codici: string[]; utente: string }>()
const emit = defineEmits<{ continua: [] }>()

const { t } = useI18n()
const toast = useToast()
const salvati = ref(false)

const testo = () =>
  [
    t('dueFattori.fileTitolo', { utente: props.utente, sito: window.location.host }),
    '',
    ...props.codici,
    '',
    t('dueFattori.fileNota'),
    '',
  ].join('\n')

const copia = async () => {
  try {
    await navigator.clipboard.writeText(testo())
    toast.success(t('dueFattori.codiciCopiati'))
  } catch {
    toast.warning(t('dueFattori.copiaNonRiuscita'))
  }
}

const scarica = () => {
  const url = URL.createObjectURL(new Blob([testo()], { type: 'text/plain;charset=utf-8' }))
  const a = document.createElement('a')
  a.href = url
  a.download = `da-pxrepl-codici-recupero-${props.utente}.txt`
  a.click()
  URL.revokeObjectURL(url)
}
</script>

<style scoped>
.codici-recupero { display: flex; flex-direction: column; gap: 12px; }
.avviso-codici {
  padding: 10px 12px; border-radius: var(--radius-md); font-size: 0.875rem;
  background: var(--color-warning-dim); color: var(--color-warning-fg); border: 1px solid var(--color-border);
}
.griglia-codici {
  display: grid; grid-template-columns: 1fr 1fr; gap: 6px 16px; margin: 0; padding: 10px 12px 10px 32px;
  border-radius: var(--radius-md); background: var(--color-bg-element); border: 1px solid var(--color-border);
}
.griglia-codici code { font-size: 0.95rem; letter-spacing: 0.06em; }
.azioni { display: flex; gap: 8px; }
.casella { display: flex; align-items: center; gap: 8px; font-size: 0.875rem; cursor: pointer; }
</style>
