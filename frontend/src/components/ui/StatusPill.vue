<template>
  <span class="pill" :class="`pill-${tone}`">
    <Icon v-if="iconName" :name="iconName" :size="12" class="pill-icon" />
    <span v-else-if="dot" class="pill-sign" aria-hidden="true">{{ segno }}</span>
    <span class="pill-text">{{ label }}</span>
  </span>
</template>

<script setup lang="ts">
// Stato a tinta piena con il segno (✓ ▲ ✕ ●): Riccardo distingue per segno e
// luminanza, non per tinta. `dot` resta per compatibilita': ora mostra il segno.
import { computed } from 'vue'
import Icon from './Icon.vue'

export type StatusTone = 'success' | 'danger' | 'warning' | 'info' | 'neutral' | 'zfs' | 'pbs'

const props = withDefaults(
  defineProps<{
    label: string
    tone?: StatusTone
    icon?: string
    dot?: boolean
    pulse?: boolean
  }>(),
  {
    tone: 'neutral',
    dot: true,
    pulse: false,
  }
)

const SEGNI: Record<StatusTone, string> = {
  success: '✓', danger: '✕', warning: '▲', info: '●', neutral: '●', zfs: '●', pbs: '●',
}
const segno = computed(() => SEGNI[props.tone] ?? '●')
const iconName = computed(() => props.icon)
</script>

<style scoped>
.pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 20px;
  padding: 0 7px;
  font-size: var(--t-small);
  font-weight: 600;
  border-radius: var(--radius-sm);
  white-space: nowrap;
  line-height: 1;
}
.pill-sign {
  font-size: var(--t-small);
  line-height: 1;
}
.pill-icon {
  width: 12px;
  height: 12px;
}
.pill-success { background: var(--color-success); color: #ffffff; }
.pill-danger { background: var(--color-danger); color: #ffffff; }
.pill-warning { background: var(--color-warning); color: var(--color-navy); }
.pill-info { background: var(--color-navy); color: #ffffff; }
.pill-neutral { background: var(--color-neutral); color: #ffffff; }
.pill-zfs,
.pill-pbs { background: var(--color-bg-element); color: var(--color-text-primary); border: 1px solid var(--color-border); }
</style>
