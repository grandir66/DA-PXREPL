<template>
  <div class="backup-pc">
    <PageHeader :title="t('menu.backupPc')" :subtitle="t('clientSalvanza.sottotitolo')" icon="download" />
    <PBSClientSalvanza />
  </div>
</template>

<script setup lang="ts">
// Pagina a sé dei backup dei PC (Riccardo, 13/12/2026: «senza riferimenti al resto di PBS»).
import { useI18n } from 'vue-i18n'
import PageHeader from '../components/ui/PageHeader.vue'
import PBSClientSalvanza from '../components/pbs/PBSClientSalvanza.vue'

const { t } = useI18n()
</script>
