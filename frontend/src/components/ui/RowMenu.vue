<template>
  <span class="row-menu">
    <button
      ref="bottone"
      type="button"
      class="btn btn-sm btn-icon"
      :title="t('comune.altreAzioni')"
      :aria-label="t('comune.altreAzioni')"
      aria-haspopup="menu"
      :aria-expanded="aperto"
      @click.stop="apriChiudi"
    >
      <Icon name="more" :size="15" />
    </button>
    <Teleport to="body">
      <div
        v-if="aperto"
        ref="menu"
        class="row-menu-list"
        role="menu"
        :style="{ top: `${pos.top}px`, left: `${pos.left}px` }"
        @keydown.esc="chiudi"
      >
        <template v-for="(v, i) in visibili" :key="i">
          <div v-if="v.separator" class="row-menu-sep" role="separator" />
          <button
            v-else
            type="button"
            role="menuitem"
            class="row-menu-item"
            :class="{ danger: v.danger }"
            :disabled="v.disabled"
            :title="v.title"
            @click="scegli(v)"
          >
            <Icon v-if="v.icon" :name="v.icon" :size="14" />
            <span>{{ v.label }}</span>
          </button>
        </template>
      </div>
    </Teleport>
  </span>
</template>

<script setup lang="ts">
// Menu «⋯» per i comandi meno usati di una riga. Si apre sopra la pagina
// (Teleport), cosi' una tabella con scorrimento non lo taglia.
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Icon from './Icon.vue'

export interface RowMenuItem {
  label?: string
  icon?: string
  danger?: boolean
  disabled?: boolean
  hidden?: boolean
  separator?: boolean
  title?: string
  action?: () => void
}

const props = defineProps<{ items: RowMenuItem[] }>()
const { t } = useI18n()

const aperto = ref(false)
const bottone = ref<HTMLElement | null>(null)
const menu = ref<HTMLElement | null>(null)
const pos = ref({ top: 0, left: 0 })
const visibili = computed(() => props.items.filter((v) => !v.hidden))

function fuori(e: MouseEvent) {
  const el = e.target as Node
  if (menu.value?.contains(el) || bottone.value?.contains(el)) return
  chiudi()
}
function tasto(e: KeyboardEvent) {
  if (e.key === 'Escape') chiudi()
}
function chiudi() {
  aperto.value = false
  document.removeEventListener('mousedown', fuori)
  document.removeEventListener('keydown', tasto)
  window.removeEventListener('scroll', chiudi, true)
}
async function apriChiudi() {
  if (aperto.value) return chiudi()
  aperto.value = true
  await nextTick()
  const r = bottone.value!.getBoundingClientRect()
  const larghezza = menu.value?.offsetWidth ?? 180
  const altezza = menu.value?.offsetHeight ?? 0
  const sotto = r.bottom + 4 + altezza < window.innerHeight
  pos.value = {
    top: sotto ? r.bottom + 4 : Math.max(4, r.top - 4 - altezza),
    left: Math.max(4, r.right - larghezza),
  }
  document.addEventListener('mousedown', fuori)
  document.addEventListener('keydown', tasto)
  window.addEventListener('scroll', chiudi, true)
}
function scegli(v: RowMenuItem) {
  chiudi()
  v.action?.()
}
onBeforeUnmount(chiudi)
</script>

<style scoped>
.row-menu {
  display: inline-flex;
}
.row-menu-list {
  position: fixed;
  z-index: 1100;
  min-width: 170px;
  padding: 4px 0;
  background: var(--color-bg-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-md);
}
.row-menu-item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  height: 30px;
  padding: 0 12px;
  border: 0;
  background: none;
  font: inherit;
  font-size: var(--t-small);
  color: var(--color-text-primary);
  text-align: left;
  cursor: pointer;
  white-space: nowrap;
}
.row-menu-item:hover:not(:disabled) {
  background: var(--color-bg-element);
}
.row-menu-item:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.row-menu-item.danger {
  color: var(--color-danger-fg);
}
.row-menu-item :deep(svg) {
  color: var(--color-text-secondary);
}
.row-menu-item.danger :deep(svg) {
  color: var(--color-danger-fg);
}
.row-menu-sep {
  height: 1px;
  margin: 4px 0;
  background: var(--color-border);
}
</style>
