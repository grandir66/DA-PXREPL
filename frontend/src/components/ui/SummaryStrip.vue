<template>
  <div class="summary-strip">
    <component
      :is="clickable && it.key ? 'button' : 'span'"
      v-for="it in items"
      :key="it.key ?? it.label"
      class="si"
      :class="[it.tone, { on: it.active }]"
      :type="clickable && it.key ? 'button' : undefined"
      :title="it.title"
      @click="clickable && it.key ? emit('select', it.key) : undefined"
    >
      <b>{{ it.value }}</b>{{ it.label }}
    </component>
  </div>
</template>

<script setup lang="ts">
// Riepilogo in una riga (al posto dei riquadri grandi): «14 job · 14 attivi · 0 falliti».
// Con `clickable` ogni voce con `key` diventa un filtro (evento «select»).
export interface SummaryItem {
  key?: string
  label: string
  value: string | number
  tone?: '' | 'ok' | 'warn' | 'err'
  active?: boolean
  title?: string
}

defineProps<{
  items: SummaryItem[]
  clickable?: boolean
}>()
const emit = defineEmits<{ (e: 'select', key: string): void }>()
</script>
