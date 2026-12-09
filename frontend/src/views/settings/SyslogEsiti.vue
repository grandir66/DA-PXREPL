<template>
 <div>
 <div class="card-header">
 <h3>{{ t('esiti.titolo') }}</h3>
 <div style="display: flex; gap: 12px; align-items: center;">
 <button class="btn btn-secondary btn-sm" @click="prova" :disabled="busy || !cfg.host">{{ t('esiti.prova') }}</button>
 <button class="btn btn-primary btn-sm" @click="salva" :disabled="busy">{{ busy ? t('comune.salvataggio') : t('comune.salva') }}</button>
 </div>
 </div>
 <div class="card-body" v-if="caricato">
 <p class="text-secondary text-sm mb-2">
 {{ t('esiti.aiuto') }}
 </p>
 <div class="form-group">
 <label style="display: flex; gap: 8px; align-items: center;">
 <input type="checkbox" v-model="cfg.enabled" /> {{ t('esiti.attivo') }}
 </label>
 </div>
 <div class="form-group">
 <label>{{ t('esiti.indirizzo') }}</label>
 <input v-model.trim="cfg.host" class="form-input" :placeholder="t('esiti.segnaposto')" />
 </div>
 <div style="display: flex; gap: 16px;">
 <div class="form-group" style="flex: 1;">
 <label>{{ t('comune.porta') }}</label>
 <input v-model.number="cfg.port" type="number" min="1" max="65535" class="form-input" />
 </div>
 <div class="form-group" style="flex: 1;">
 <label>{{ t('syslog.protocollo') }}</label>
 <select v-model="cfg.protocol" class="form-input">
 <option value="udp">UDP</option>
 <option value="tcp">TCP</option>
 </select>
 </div>
 </div>
 <div style="display: flex; gap: 16px;">
 <div class="form-group" style="flex: 1;">
 <label>{{ t('esiti.codice') }}</label>
 <input v-model.trim="cfg.cliente_codice" class="form-input" :placeholder="t('esiti.codiceSegnaposto')" />
 </div>
 <div class="form-group" style="flex: 2;">
 <label>{{ t('esiti.nome') }}</label>
 <input v-model.trim="cfg.cliente_nome" class="form-input" />
 </div>
 </div>
 <div class="form-group" v-if="stato">
 <label>{{ t('comune.stato') }}</label>
 <div class="text-sm">
 <strong>{{ stato.attivo ? t('syslog.statoAttivo') : t('syslog.statoSpento') }}</strong>
 <span v-if="stato.attivo"> {{ t('esiti.conteggi', { inviati: stato.inviati, errori: stato.errori }) }}</span>
 </div>
 <div class="text-sm text-danger" v-if="stato.ultimo_errore">
 {{ t('syslog.ultimoErrore', { quando: stato.ultimo_errore_quando, errore: stato.ultimo_errore }) }}
 </div>
 </div>
 </div>
 <div v-else class="loading-state">{{ t('comune.caricamento') }}</div>
 </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue';
import apiClient from '../../services/api';
import { useToast, errorMessage } from '../../stores/toast';
import { useI18n } from 'vue-i18n'

const { t } = useI18n()

const toast = useToast();
const cfg = ref({ enabled: false, host: '', port: 4514, protocol: 'tcp', cliente_codice: '', cliente_nome: '' });
const stato = ref<any>(null);
const caricato = ref(false);
const busy = ref(false);

const applica = (d: any) => {
 cfg.value = { enabled: d.enabled, host: d.host, port: d.port, protocol: d.protocol, cliente_codice: d.cliente_codice, cliente_nome: d.cliente_nome };
 stato.value = d.stato;
};

onMounted(async () => {
 try {
 applica((await apiClient.get('/settings/syslog-esiti')).data);
 } catch (e) {
 toast.error(t('esiti.erroreCarico'), errorMessage(e));
 } finally {
 caricato.value = true;
 }
});

const salva = async () => {
 busy.value = true;
 try {
 applica((await apiClient.put('/settings/syslog-esiti', cfg.value)).data);
 toast.success(cfg.value.enabled ? t('esiti.acceso') : t('esiti.spento'));
 } catch (e) {
 toast.error(t('comune.erroreSalvataggio'), errorMessage(e));
 } finally {
 busy.value = false;
 }
};

const prova = async () => {
 busy.value = true;
 try {
 const r = await apiClient.post('/settings/syslog-esiti/test', cfg.value);
 toast.success(t('esiti.provaFatta'), r.data.message);
 } catch (e) {
 toast.error(t('syslog.provaFallita'), errorMessage(e));
 } finally {
 busy.value = false;
 }
};
</script>
