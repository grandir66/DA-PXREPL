<template>
  <ul v-if="righe.length" class="pos-job">
    <li v-for="r in righe" :key="r.job_id">
      <strong>{{ SEGNI[r.esito] }} {{ t(ETICHETTE[r.esito]!) }}</strong>
      · {{ nomeJob(r.job_id) }} · {{ r.vm_name || t('pbsBackup.nomeIgnoto') }} (VM {{ r.vm_id }}):
      {{ t(FRASI[r.esito]!, { nodo: r.nodo, registrato: r.nodo_registrato }) }}
    </li>
  </ul>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { BackupJob, PosizioneBackup } from '../../services/backupJobs'

const props = defineProps<{ posizioni: PosizioneBackup[]; jobs: BackupJob[] }>()
const { t } = useI18n()

// Segno e parola, mai il solo colore.
const SEGNI: Record<string, string> = { assente: '✕', non_censito: '▲', non_letto: '?', spostata: '→' }
const ETICHETTE: Record<string, string> = {
  assente: 'pbsBackup.posVmAssente', non_censito: 'pbsBackup.posOraAltrove',
  non_letto: 'pbsBackup.posNonSo', spostata: 'pbsBackup.posOraAltrove',
}
const FRASI: Record<string, string> = {
  assente: 'pbsBackup.posAssente', non_censito: 'pbsBackup.posNonCensito',
  non_letto: 'pbsBackup.posNonLetto', spostata: 'pbsBackup.posSpostata',
}
const righe = computed(() => props.posizioni.filter(p => p.esito in FRASI))
function nomeJob(id: number) { return props.jobs.find(j => j.id === id)?.name || `#${id}` }
</script>

<style scoped>
.pos-job {
  list-style: none; margin: 0 0 1rem; padding: 0.6rem 1rem;
  border: 1px solid var(--color-border); border-left-width: 4px; border-radius: var(--radius-md);
}
.pos-job li + li { margin-top: 0.4rem; }
</style>
