<template>
  <div v-if="visible" class="modal-overlay" @click.self="close">
    <div class="modal-container" :style="{ maxWidth: width || '600px' }">
      <div class="modal-header">
        <h3>{{ title }}</h3>
        <button type="button" class="btn btn-sm btn-icon" :title="t('comune.chiudi')" :aria-label="t('comune.chiudi')" @click="close"><Icon name="x" :size="16" /></button>
      </div>
      <div class="modal-body">
        <slot></slot>
      </div>
      <div class="modal-footer" v-if="$slots.footer">
        <slot name="footer"></slot>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import Icon from './ui/Icon.vue'

const { t } = useI18n()

const props = defineProps<{
  visible: boolean;
  title: string;
  width?: string;
}>();

const emit = defineEmits(['update:visible', 'close']);

function close() {
  emit('update:visible', false);
  emit('close');
}
</script>

<style scoped>
.modal-overlay {
  position: fixed;
  top: 0;
  left: 0;
  width: 100%;
  height: 100%;
  background: var(--velo);
  backdrop-filter: blur(4px);
  display: flex;
  justify-content: center;
  align-items: center;
  z-index: 1000;
  animation: fadeIn 0.2s ease-out;
}

.modal-container {
  background: var(--bg-surface);
  border: 1px solid var(--border-color);
  border-radius: 8px;
  box-shadow: var(--shadow-lg);
  width: 90%;
  max-height: 90vh;
  display: flex;
  flex-direction: column;
  animation: slideUp 0.3s ease-out;
}

/* Stessa testa e stesso piede delle finestre a passi (.wiz-*, 3.42.0) */
.modal-header {
  min-height: 40px;
  padding: 0 var(--space-2) 0 var(--space-4);
  border-bottom: 1px solid var(--border-color);
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: var(--space-2);
}

.modal-header h3 {
  margin: 0;
  font-size: 15px;
  font-weight: 700;
  color: var(--text-primary);
}

.modal-body {
  padding: var(--space-3) var(--space-4);
  overflow-y: auto;
}

.modal-footer {
  padding: var(--space-2) var(--space-4);
  border-top: 1px solid var(--border-color);
  display: flex;
  justify-content: flex-end;
  align-items: center;
  gap: var(--space-2);
}

@keyframes fadeIn {
  from { opacity: 0; }
  to { opacity: 1; }
}

@keyframes slideUp {
  from { transform: translateY(20px); opacity: 0; }
  to { transform: translateY(0); opacity: 1; }
}
</style>
