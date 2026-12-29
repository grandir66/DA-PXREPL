<script setup lang="ts">
import { computed } from 'vue'
import { buildFileReplMappings, formatDestShareLabel } from '../../utils/fileReplPaths'
import { normalizeQnapDestShare } from '../../utils/qnapPath'
import { useI18n } from 'vue-i18n'

const { t } = useI18n()

const props = withDefaults(
  defineProps<{
    sourcePaths: string[]
    destSharePath: string
    sourceLabel?: string | null
    destLabel?: string | null
    /** Vista minima (tabella job, log) */
    compact?: boolean
    /** Una riga di contesto endpoint/share */
    showHeader?: boolean
    maxRows?: number
    /** Copia verso QNAP da un'origine non Synology */
    soloNome?: boolean
  }>(),
  {
    compact: false,
    showHeader: false,
    maxRows: 0,
    soloNome: false,
  },
)

const destShare = computed(() => normalizeQnapDestShare(props.destSharePath))
const shareLabel = computed(() => formatDestShareLabel(destShare.value))

const rows = computed(() => buildFileReplMappings(props.sourcePaths, props.destSharePath, props.soloNome))

const visibleRows = computed(() => {
  if (!props.maxRows || props.maxRows <= 0) return rows.value
  return rows.value.slice(0, props.maxRows)
})

const hiddenCount = computed(() => {
  if (!props.maxRows || props.maxRows <= 0) return 0
  return Math.max(0, rows.value.length - props.maxRows)
})

function shortPath(path: string) {
  return path.replace(/^\/+/, '').replace(/\/+$/, '')
}
</script>

<template>
  <div class="frpm" :class="{ 'frpm-compact': compact }">
    <p v-if="showHeader && rows.length" class="frpm-head">
      <span>{{ sourceLabel || 'Synology' }}</span>
      <span class="frpm-arr">→</span>
      <span>{{ destLabel || 'QNAP' }}/<code>{{ shareLabel }}</code></span>
    </p>

    <p v-if="!rows.length" class="frpm-empty">{{ t('mappa.nessuna') }}</p>

    <ul v-else class="frpm-list">
      <li v-for="row in visibleRows" :key="row.sourcePath" class="frpm-row">
        <code>{{ shortPath(row.sourcePath) }}</code>
        <span class="frpm-arr">→</span>
        <code>{{ shortPath(row.destPath) }}</code>
      </li>
    </ul>

    <p v-if="hiddenCount > 0" class="frpm-more">{{ t('mappa.altre', { n: hiddenCount }) }}</p>
  </div>
</template>

<style scoped>
.frpm {
  font-size: 0.82rem;
  line-height: 1.35;
}
.frpm-head {
  margin: 0 0 4px;
  opacity: 0.75;
  font-size: var(--t-small);
}
.frpm-list {
  list-style: none;
  margin: 0;
  padding: 0;
}
.frpm-row {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px;
  padding: 1px 0;
}
.frpm-arr {
  opacity: 0.45;
  flex-shrink: 0;
}
.frpm-row code,
.frpm-head code {
  font-size: var(--t-small);
  word-break: break-all;
}
.frpm-empty,
.frpm-more {
  margin: 0;
  opacity: 0.6;
  font-size: var(--t-small);
}
.frpm-compact {
  font-size: var(--t-small);
}
.frpm-compact .frpm-row {
  gap: 4px;
}
</style>
