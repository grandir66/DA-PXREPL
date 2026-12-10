<template>
  <header class="page-header">
    <div class="page-title-row">
      <Icon v-if="icon" :name="icon" :size="18" class="page-icon" />
      <h1 class="page-title">{{ title }}</h1>
      <span v-if="subtitle" class="page-info" :title="subtitle" :aria-label="subtitle" tabindex="0">
        <Icon name="info" :size="14" />
      </span>
      <slot name="badge" />
      <div v-if="$slots.summary" class="page-summary">
        <slot name="summary" />
      </div>
    </div>
    <div class="page-actions" v-if="$slots.actions">
      <slot name="actions" />
    </div>
  </header>
</template>

<script setup lang="ts">
// Intestazione di pagina su una riga: titolo, descrizione dietro la ⓘ,
// riepilogo (slot «summary») e comandi a destra.
import Icon from './Icon.vue'

defineProps<{
  title: string
  subtitle?: string
  icon?: string
}>()
</script>

<style scoped>
.page-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  min-height: 34px;
  margin-bottom: var(--space-3);
}
.page-title-row {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  min-width: 0;
  flex-wrap: wrap;
}
.page-icon {
  color: var(--color-primary);
}
.page-title {
  margin: 0;
  font-size: 1.2rem;
  font-weight: 600;
  color: var(--color-text-primary);
  white-space: nowrap;
}
.page-info {
  display: inline-flex;
  color: var(--color-text-tertiary);
  cursor: help;
}
.page-info:hover,
.page-info:focus {
  color: var(--color-primary);
}
.page-summary {
  margin-left: var(--space-3);
}
.page-actions {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-shrink: 0;
}
</style>
