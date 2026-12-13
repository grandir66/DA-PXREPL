<template>
  <div class="backup-applicazioni">
    <PageHeader :title="t('menu.backupApplicazioni')" icon="database" />
    <PBSFallbck />
  </div>
</template>

<script setup lang="ts">
// Pagina a sé dei backup delle applicazioni (FallBCK). Riccardo, 14/12/2026: «la pagina
// dei backup degli applicativi non deve essere dentro ai backup pbs standard».
import { useI18n } from 'vue-i18n'
import PageHeader from '../components/ui/PageHeader.vue'
import PBSFallbck from '../components/pbs/PBSFallbck.vue'

const { t } = useI18n()
</script>
