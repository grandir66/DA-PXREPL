<template>
  <span class="info-tip" :title="text" :aria-label="text" role="note" tabindex="0">
    <Icon name="info" :size="13" />
  </span>
</template>

<script setup lang="ts">
// Spiegazione di un campo dietro la ⓘ: si legge passandoci sopra o col tasto Tab.
// Gli avvisi (▲) restano a vista, qui va solo il «come funziona» (3.42.0).
import Icon from './Icon.vue'

defineProps<{ text: string }>()
</script>
