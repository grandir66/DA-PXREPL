<template>
  <div class="schedule-editor">
    <div class="se-kind-grid">
      <button
        v-for="opt in kindOptions"
        :key="opt.value"
        type="button"
        class="se-kind-card"
        :class="{ active: model.kind === opt.value }"
        :title="t(`pianificazione.suggerimento.${opt.value}`)"
        @click="setKind(opt.value)"
      >
        <Icon :name="opt.icon" :size="14" />
        <span>{{ t(`pianificazione.tipo.${opt.value}`) }}</span>
      </button>
    </div>

    <div class="se-form" v-if="model.kind !== 'manual'">
      <!-- hourly / every_n_hours: minute -->
      <div class="se-row" v-if="model.kind === 'hourly' || model.kind === 'every_n_hours'">
        <label class="se-label">{{ t('pianificazione.minuto') }}</label>
        <input
          type="number"
          min="0"
          max="59"
          class="form-input se-input-sm"
          :value="model.minute ?? 0"
          @input="patch({ minute: clampInt(($event.target as any).value, 0, 59) })"
        />
        <span class="se-hint">{{ t('pianificazione.diOgniOra', { minuto: String(model.minute ?? 0).padStart(2, '0') }) }}</span>
      </div>
      <div class="se-row" v-if="model.kind === 'every_n_hours'">
        <label class="se-label">{{ t('pianificazione.ogni') }}</label>
        <input
          type="number"
          min="1"
          max="23"
          class="form-input se-input-sm"
          :value="model.hours ?? 4"
          @input="patch({ hours: clampInt(($event.target as any).value, 1, 23) })"
        />
        <span class="se-hint">{{ t('pianificazione.ore') }}</span>
      </div>

      <!-- daily / weekly / monthly / every_n_days: time -->
      <div
        class="se-row"
        v-if="['daily', 'weekly', 'monthly', 'every_n_days'].includes(model.kind)"
      >
        <label class="se-label">{{ t('pianificazione.orarioUtc') }}</label>
        <input
          type="time"
          class="form-input se-input-sm"
          :value="model.time || '02:00'"
          @input="patch({ time: ($event.target as any).value })"
        />
        <span class="se-hint">{{ t('pianificazione.oraLocaleServer') }}</span>
      </div>

      <!-- every_n_days: N -->
      <div class="se-row" v-if="model.kind === 'every_n_days'">
        <label class="se-label">{{ t('pianificazione.ogni') }}</label>
        <input
          type="number"
          min="1"
          max="30"
          class="form-input se-input-sm"
          :value="model.days ?? 2"
          @input="patch({ days: clampInt(($event.target as any).value, 1, 30) })"
        />
        <span class="se-hint">{{ t('pianificazione.giorni') }}</span>
      </div>

      <!-- weekly: weekdays -->
      <div class="se-row se-row-block" v-if="model.kind === 'weekly'">
        <label class="se-label">{{ t('pianificazione.giorniSettimana') }}</label>
        <div class="se-weekdays">
          <button
            v-for="d in WEEKDAYS_ORDER"
            :key="d"
            type="button"
            class="se-weekday"
            :class="{ active: (model.weekdays || []).includes(d) }"
            @click="toggleWeekday(d)"
          >
            {{ t(`giorni.brevi.${d}`) }}
          </button>
        </div>
      </div>

      <!-- monthly: day_of_month -->
      <div class="se-row" v-if="model.kind === 'monthly'">
        <label class="se-label">{{ t('pianificazione.giornoDelMese') }}</label>
        <input
          type="number"
          min="1"
          max="31"
          class="form-input se-input-sm"
          :value="model.day_of_month ?? 1"
          @input="patch({ day_of_month: clampInt(($event.target as any).value, 1, 31) })"
        />
      </div>

      <!-- advanced: cron raw -->
      <div class="se-row se-row-block" v-if="model.kind === 'advanced'">
        <label class="se-label">{{ t('pianificazione.espressioneCron') }}</label>
        <input
          type="text"
          class="form-input"
          :value="model.cron || ''"
          @input="patch({ cron: ($event.target as any).value })"
          :placeholder="t('pianificazione.segnapostoCron')"
        />
        <span class="se-hint">{{ t('pianificazione.esempio') }} <code>0 */4 * * *</code></span>
      </div>
    </div>

    <div class="se-preview">
      <span v-if="preview.error" class="se-preview-value is-error">✕ {{ preview.error }}</span>
      <span v-else class="se-preview-value">{{ preview.human || '—' }}</span>
      <code v-if="preview.cron" class="se-preview-cron" :title="t('pianificazione.cron')">{{ preview.cron }}</code>
      <span v-if="preview.next_runs.length" class="se-next">
        {{ t('pianificazione.prossimeEsecuzioni') }}: {{ preview.next_runs.slice(0, 3).map(formatRun).join(' · ') }}
      </span>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Icon from '../ui/Icon.vue'
import { dataOra } from '../../utils/formato'
import scheduleService, {
  WEEKDAYS_ORDER,
  type ScheduleConfig,
  type ScheduleKind,
  type WeekDay,
  type TranslateResponse,
} from '../../services/schedule'

const props = defineProps<{
  modelValue: ScheduleConfig | null | undefined
}>()
const emit = defineEmits<{
  (e: 'update:modelValue', value: ScheduleConfig): void
  (e: 'cron', value: string | null): void
}>()

const { t } = useI18n()

const kindOptions: Array<{
  value: ScheduleKind
  icon: string
}> = [
  { value: 'manual', icon: 'hand' },
  { value: 'hourly', icon: 'alarm-clock' },
  { value: 'every_n_hours', icon: 'clock' },
  { value: 'daily', icon: 'calendar' },
  { value: 'weekly', icon: 'calendar-days' },
  { value: 'every_n_days', icon: 'skip-forward' },
  { value: 'monthly', icon: 'calendar-range' },
  { value: 'advanced', icon: 'settings' },
]

const defaultsByKind: Record<ScheduleKind, ScheduleConfig> = {
  manual: { kind: 'manual' },
  hourly: { kind: 'hourly', minute: 0 },
  every_n_hours: { kind: 'every_n_hours', hours: 4, minute: 0 },
  daily: { kind: 'daily', time: '02:00' },
  weekly: { kind: 'weekly', time: '02:00', weekdays: ['mon'] },
  every_n_days: { kind: 'every_n_days', days: 2, time: '02:00' },
  monthly: { kind: 'monthly', day_of_month: 1, time: '02:00' },
  advanced: { kind: 'advanced', cron: '0 2 * * *' },
}

const model = ref<ScheduleConfig>(
  props.modelValue && props.modelValue.kind
    ? { ...props.modelValue }
    : { kind: 'manual' }
)

const preview = ref<TranslateResponse>({
  config: model.value,
  cron: null,
  human: '—',
  valid: true,
  next_runs: [],
})

watch(
  () => props.modelValue,
  v => {
    if (v && v.kind && JSON.stringify(v) !== JSON.stringify(model.value)) {
      model.value = { ...v }
    }
  },
  { deep: true }
)

watch(
  model,
  async v => {
    emit('update:modelValue', v)
    try {
      const r = await scheduleService.translate({ config: v })
      preview.value = r.data
      emit('cron', r.data.cron ?? null)
    } catch (e: any) {
      preview.value = {
        config: v,
        cron: null,
        human: '—',
        valid: false,
        error: e?.response?.data?.detail || e?.message || String(e),
        next_runs: [],
      }
      emit('cron', null)
    }
  },
  { deep: true, immediate: true }
)

function setKind(k: ScheduleKind) {
  // Mantieni i campi compatibili con il nuovo kind dove possibile
  const next: ScheduleConfig = { ...defaultsByKind[k] }
  if (model.value.time && (k === 'daily' || k === 'weekly' || k === 'monthly' || k === 'every_n_days'))
    next.time = model.value.time
  if (model.value.minute != null && (k === 'hourly' || k === 'every_n_hours'))
    next.minute = model.value.minute
  model.value = next
}

function patch(part: Partial<ScheduleConfig>) {
  model.value = { ...model.value, ...part }
}

function toggleWeekday(d: WeekDay) {
  const cur = new Set(model.value.weekdays || [])
  if (cur.has(d)) cur.delete(d)
  else cur.add(d)
  // mantieni ordine canonico
  patch({ weekdays: WEEKDAYS_ORDER.filter(w => cur.has(w)) })
}

function clampInt(v: any, min: number, max: number) {
  const n = parseInt(v, 10)
  if (Number.isNaN(n)) return min
  return Math.min(max, Math.max(min, n))
}

function formatRun(iso: string) {
  return dataOra(iso, { dateStyle: 'medium', timeStyle: 'short' }, iso)
}
</script>

<style scoped>
.schedule-editor { display: flex; flex-direction: column; gap: var(--space-2); }

/* Tipo di pianificazione: una fila di pulsanti, la spiegazione nel title (3.42.0) */
.se-kind-grid { display: flex; flex-wrap: wrap; gap: 4px; }
.se-kind-card {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 10px;
  background: var(--color-bg-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
  color: var(--color-text-primary);
  font-size: var(--t-small);
  cursor: pointer;
}
.se-kind-card:hover { background: var(--color-bg-hover); }
.se-kind-card.active {
  border-color: var(--color-primary);
  background: var(--color-primary-dim);
  font-weight: 600;
  box-shadow: inset 0 -2px 0 var(--color-primary);
}

.se-form {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2) var(--space-5);
  padding: var(--space-2) var(--space-3);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
}
.se-row { display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; }
.se-row-block { flex-basis: 100%; }
.se-label { font-size: var(--t-small); font-weight: 600; color: var(--color-text-secondary); }
.se-input-sm { max-width: 100px; }
.se-hint { font-size: var(--t-small); color: var(--color-text-secondary); }

.se-weekdays { display: flex; gap: 4px; flex-wrap: wrap; }
.se-weekday {
  height: 26px;
  padding: 0 10px;
  background: var(--color-bg-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
  color: var(--color-text-secondary);
  font-weight: 600;
  font-size: var(--t-small);
  cursor: pointer;
}
.se-weekday.active {
  background: var(--color-primary-dim);
  border-color: var(--color-primary);
  color: var(--color-text-primary);
}

.se-preview {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px var(--space-3);
  font-size: var(--t-small);
  color: var(--color-text-secondary);
}
.se-preview-value { color: var(--color-text-primary); font-weight: 600; }
.se-preview-value.is-error { color: var(--color-danger-fg); }
.se-preview-cron {
  font-family: var(--font-mono);
  background: var(--color-bg-element);
  padding: 0 6px;
  border-radius: var(--radius-sm);
}
</style>
