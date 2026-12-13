<template>
 <div>
 <div class="card-header">
 <h3>{{ t('pannelloPve.titolo') }}</h3>
 <div style="display: flex; gap: 12px; align-items: center;">
 <button class="btn btn-secondary btn-sm" @click="spegni" :disabled="busy || !stato?.attivo">{{ t('pannelloPve.spegni') }}</button>
 <button class="btn btn-primary btn-sm" @click="crea" :disabled="busy">
 {{ stato?.chiave_impostata ? t('pannelloPve.rifai') : t('pannelloPve.crea') }}
 </button>
 </div>
 </div>
 <div class="card-body" v-if="stato">
 <p class="text-secondary text-sm mb-2">{{ t('pannelloPve.aiuto') }}</p>
 <div class="text-sm">
 <StatusPill :tone="stato.attivo ? 'success' : 'neutral'" :label="stato.attivo ? t('pannelloPve.acceso') : t('pannelloPve.spento')" />
 </div>
 <div v-if="chiave" class="form-group" style="margin-top: 12px;">
 <label>{{ t('pannelloPve.chiaveNuova') }}</label>
 <div style="display: flex; gap: 8px;">
 <input class="form-input" :value="chiave" readonly style="font-family: monospace;" />
 <button class="btn btn-secondary btn-sm" @click="copia">{{ t('pannelloPve.copia') }}</button>
 </div>
 <p class="text-sm text-danger" style="margin-top: 6px;">{{ t('pannelloPve.unaVolta') }}</p>
 </div>
 </div>
 <div v-else class="loading-state">{{ t('comune.caricamento') }}</div>
 </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue';
import apiClient from '../../services/api';
import { useToast, errorMessage } from '../../stores/toast';
import StatusPill from '../../components/ui/StatusPill.vue';
import { useI18n } from 'vue-i18n'

const { t } = useI18n()
const toast = useToast();
const stato = ref<{ attivo: boolean; chiave_impostata: boolean } | null>(null);
const chiave = ref('');
const busy = ref(false);

onMounted(async () => {
 try {
 stato.value = (await apiClient.get('/pannello-pve/admin/stato')).data;
 } catch (e) {
 toast.error(t('pannelloPve.erroreCarico'), errorMessage(e));
 }
});

const crea = async () => {
 if (stato.value?.chiave_impostata && !window.confirm(t('pannelloPve.confermaRifai'))) return;
 busy.value = true;
 try {
 const d = (await apiClient.post('/pannello-pve/admin/chiave')).data;
 chiave.value = d.chiave;
 stato.value = { attivo: d.attivo, chiave_impostata: d.chiave_impostata };
 } catch (e) {
 toast.error(t('pannelloPve.erroreCrea'), errorMessage(e));
 } finally {
 busy.value = false;
 }
};

const spegni = async () => {
 if (!window.confirm(t('pannelloPve.confermaSpegni'))) return;
 busy.value = true;
 try {
 stato.value = (await apiClient.post('/pannello-pve/admin/spegni')).data;
 chiave.value = '';
 } catch (e) {
 toast.error(t('pannelloPve.erroreSpegni'), errorMessage(e));
 } finally {
 busy.value = false;
 }
};

const copia = async () => {
 try {
 await navigator.clipboard.writeText(chiave.value);
 toast.success(t('pannelloPve.copiata'));
 } catch {
 toast.error(t('pannelloPve.erroreCopia'));
 }
};
</script>
