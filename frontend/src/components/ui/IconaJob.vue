<template>
  <span :class="['icona-job', `fam-${info.famiglia}`]" :style="{ width: lato, height: lato }" :title="titolo">
    <Icon :name="info.icona" :size="size" />
  </span>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import Icon from './Icon.vue'
import { TIPI_JOB, type TipoJob } from '../../utils/tipiJob'

const props = withDefaults(defineProps<{ tipo: TipoJob; size?: number; titolo?: string }>(), { size: 13 })
const info = computed(() => TIPI_JOB[props.tipo])
const lato = computed(() => `${props.size + 9}px`)
</script>

<style scoped>
.icona-job {
  display: inline-grid;
  place-items: center;
  flex-shrink: 0;
  border-radius: 5px;
}
.icona-job :deep(svg) { color: inherit !important; }
.fam-replica { background: var(--fam-replica); color: var(--color-navy); }
.fam-backup { background: var(--fam-backup); color: var(--color-navy); box-shadow: inset 0 0 0 1.5px var(--color-navy); }
.fam-migrazione { background: var(--fam-migrazione); color: var(--color-navy); }
.fam-snapshot { background: var(--fam-snapshot); color: #fff; }
</style>
