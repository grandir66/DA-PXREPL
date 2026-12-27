<template>
 <AdminGate>
 <div class="updates-page">
 <PageHeader
 :title="t('aggiornamenti.titolo')"
 :subtitle="t('aggiornamenti.sottotitolo')"
 icon="package"
 />

 <!-- Stato Versione -->
 <div class="card version-card">
 <div class="card-header">
 <h3>{{ t('aggiornamenti.installata') }}</h3>
 <button class="btn btn-secondary" @click="checkForUpdates" :disabled="checking">
 {{ checking ? t('aggiornamenti.controllo') : t('aggiornamenti.verifica') }}
 </button>
 </div>
 <div class="card-body">
 <div class="version-info">
 <div class="version-current">
 <span class="label">{{ t('aggiornamenti.attuale') }}</span>
 <span class="version-number">{{ currentVersion || 'N/A' }}</span>
 </div>
 
 <div v-if="updateInfo" class="version-available" :class="{ 'has-update': updateInfo.update_available }">
 <span class="label">{{ t('aggiornamenti.ultima') }}</span>
 <span class="version-number">{{ updateInfo.available_version || 'N/A' }}</span>
 <span v-if="updateInfo.update_available" class="badge badge-success">{{ t('aggiornamenti.disponibile') }}</span>
 <span v-else-if="updateInfo.local_ahead" class="badge badge-warning" :title="t('aggiornamenti.piuRecenteAiuto')">{{ t('aggiornamenti.piuRecente') }}</span>
 <span v-else class="badge badge-secondary">{{ t('aggiornamenti.aggiornato') }}</span>
 </div>
 
 <div v-if="updateInfo?.last_check" class="last-check">
 <span class="text-secondary">{{ t('aggiornamenti.ultimoControllo', { quando: formatDate(updateInfo.last_check) }) }}</span>
 </div>
 </div>
 </div>
 </div>

 <!-- Changelog -->
 <div v-if="updateInfo?.changelog" class="card changelog-card">
 <div class="card-header">
 <h3>{{ t('aggiornamenti.note') }}</h3>
 <a v-if="updateInfo?.release_url" :href="updateInfo.release_url" target="_blank" class="btn btn-sm">
 <Icon name="link" :size="14" /> {{ t('aggiornamenti.github') }}
 </a>
 </div>
 <div class="card-body">
 <div v-if="updateInfo.release_date" class="release-date">
 <Icon name="calendar" :size="14" /> {{ formatDate(updateInfo.release_date) }}
 </div>
 <pre class="changelog-content">{{ updateInfo.changelog }}</pre>
 </div>
 </div>

 <!-- Storico CHANGELOG.md locale -->
 <div class="card history-card">
 <div class="card-header">
 <h3>{{ t('aggiornamenti.storico') }}</h3>
 <button class="btn btn-sm" @click="toggleHistory">
 {{ historyExpanded ? t('comune.nascondi') : t('comune.mostra') }}
 </button>
 </div>
 <div v-if="historyExpanded" class="card-body">
 <div v-if="historyLoading" class="loading-msg">{{ t('aggiornamenti.storicoCarico') }}</div>
 <div v-else-if="historyError" class="error-msg">{{ historyError }}</div>
 <pre v-else class="changelog-content history-content">{{ historyContent }}</pre>
 </div>
 </div>

 <!-- Azione Aggiornamento -->
 <div v-if="updateInfo?.update_available" class="card action-card">
 <div class="card-header">
 <h3>{{ t('aggiornamenti.esegui') }}</h3>
 </div>
 <div class="card-body">
 <div class="warning-box">
 <strong><Icon name="alert-triangle" :size="14" /> {{ t('vm.attenzione') }}</strong>
 <ul>
 <li>{{ t('aggiornamenti.avviso1') }}</li>
 <li>{{ t('aggiornamenti.avviso2') }}</li>
 <li>{{ t('aggiornamenti.avviso3') }}</li>
 </ul>
 </div>
 <div v-if="blocco" class="warning-box" role="alert">
 <strong><Icon name="alert-triangle" :size="14" /> {{ blocco.noto ? t('aggiornamenti.corseAperte') : t('aggiornamenti.corseIgnote') }}</strong>
 <ul v-if="blocco.aperte.length">
 <li v-for="(c, i) in blocco.aperte" :key="i">{{ descriviCorsa(c) }}</li>
 </ul>
 <p v-if="!blocco.noto && blocco.motivo">{{ blocco.motivo }}</p>
 <p>{{ blocco.noto ? t('aggiornamenti.corseNota') : t('aggiornamenti.corseIgnoteNota') }}</p>
 <div class="blocco-azioni">
 <button class="btn btn-secondary" @click="startUpdate(false)" :disabled="avvio">{{ t('aggiornamenti.corseRicontrolla') }}</button>
 <button class="btn btn-danger" @click="startUpdate(true)" :disabled="avvio">{{ t('aggiornamenti.corseProcedi') }}</button>
 </div>
 </div>
 <button
 v-else
 class="btn btn-success btn-lg" 
 @click="startUpdate(false)" 
 :disabled="avvio || updateStatus?.in_progress"
 >
 {{ updateStatus?.in_progress ? t('aggiornamenti.inCorso') : t('aggiornamenti.avvia') }}
 </button>
 </div>
 </div>

 <!-- Log Aggiornamento -->
 <div v-if="updateStatus && (updateStatus.in_progress || updateStatus.log.length > 0)" class="card log-card">
 <div class="card-header">
 <h3>{{ t('aggiornamenti.log') }}</h3>
 <span v-if="updateStatus.in_progress" class="badge badge-warning">{{ t('vm.inCorso') }}</span>
 <span v-else-if="updateStatus.error" class="badge badge-danger">{{ t('comune.errore') }}</span>
 <span v-else-if="updateStatus.success" class="badge badge-success">{{ t('comune.completato') }}</span>
 </div>
 <div class="card-body">
 <div class="log-output" ref="logOutput">
 <div v-for="(line, idx) in updateStatus.log" :key="idx" class="log-line">
 {{ line }}
 </div>
 </div>
 <div v-if="updateStatus.error" class="error-message">
 <Icon name="x-circle" :size="14" class="text-danger" /> {{ updateStatus.error }}
 </div>
 </div>
 </div>

 <!-- Alternative: Script da terminale -->
 <div class="card terminal-card">
 <div class="card-header">
 <h3>{{ t('aggiornamenti.terminale') }}</h3>
 </div>
 <div class="card-body">
 <p>{{ t('aggiornamenti.terminaleNota') }}</p>
 <div class="code-block">
 <code>/opt/dapx-unified/update.sh</code>
 <button class="btn-copy" @click="copyCommand" :title="t('comune.copia')"><Icon name="list" :size="14" /></button>
 </div>
 </div>
 </div>
 </div>
 </AdminGate>
</template>

<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue';
import AdminGate from '../../components/ui/AdminGate.vue';
import Icon from '../../components/ui/Icon.vue';
import PageHeader from '../../components/ui/PageHeader.vue';
import updatesService from '../../services/updates';
import { errorMessage, useToast } from '../../stores/toast';
import { dataOra } from '../../utils/formato';
import type { CorsaAperta, CorseAperte, UpdateCheckResult, UpdateStatus } from '../../services/updates';
import { useI18n } from 'vue-i18n'

const { t } = useI18n()
const toast = useToast()

const currentVersion = ref<string>('');
const updateInfo = ref<UpdateCheckResult | null>(null);
const updateStatus = ref<UpdateStatus | null>(null);
const checking = ref(false);
const logOutput = ref<HTMLElement | null>(null);

const historyExpanded = ref(false);
const historyLoading = ref(false);
const historyError = ref<string | null>(null);
const historyContent = ref<string>('');
const historyLoaded = ref(false);

const toggleHistory = async () => {
 historyExpanded.value = !historyExpanded.value;
 if (historyExpanded.value) await loadChangelog();
};

const loadChangelog = async () => {
 if (historyLoaded.value) return;
 historyLoading.value = true;
 historyError.value = null;
 try {
 const res = await updatesService.getChangelog();
 historyContent.value = res.data.content;
 historyLoaded.value = true;
 } catch (e: any) {
 historyError.value = e?.response?.data?.detail || t('aggiornamenti.erroreStorico');
 } finally {
 historyLoading.value = false;
 }
};

let statusInterval: number | null = null;

const checkForUpdates = async () => {
 checking.value = true;
 try {
 const res = await updatesService.checkForUpdates();
 updateInfo.value = res.data;
 currentVersion.value = res.data.current_version;
 } catch (error) {
 console.error('Errore verifica aggiornamenti:', error);
 } finally {
 checking.value = false;
 }
};

// Il riavvio tronca repliche e backup in corso: se ce ne sono, o se non si
// riesce a saperlo, si mostra l'elenco e serve un secondo gesto esplicito.
const blocco = ref<CorseAperte | null>(null);
const avvio = ref(false);

const startUpdate = async (ancheConCorseAperte: boolean) => {
 avvio.value = true;
 try {
 if (!ancheConCorseAperte) {
 const corse = (await updatesService.getCorseAperte()).data;
 blocco.value = !corse.noto || corse.aperte.length ? corse : null;
 if (blocco.value) return;
 }
 await updatesService.startUpdate(ancheConCorseAperte);
 blocco.value = null;
 // Avvia polling stato
 startStatusPolling();
 } catch (error) {
 toast.error(t('aggiornamenti.erroreAvvio'), errorMessage(error));
 } finally {
 avvio.value = false;
 }
};

const tipoCorsa = (tipo: string): string => {
 const nomi: Record<string, string> = {
 sync: t('aggiornamenti.cSync'),
 recovery: t('aggiornamenti.cRecovery'),
 backup: t('aggiornamenti.cBackup'),
 host_backup: t('aggiornamenti.cHost'),
 file_replication: t('aggiornamenti.cFile'),
 migration: t('aggiornamenti.cMigrazione'),
 nas_sync: t('aggiornamenti.cNas'),
 vm_snapshot: t('aggiornamenti.cSnapshot'),
 replica_pbs: t('aggiornamenti.cReplicaPbs'),
 restore: t('aggiornamenti.cRestore'),
 };
 return nomi[tipo] ?? tipo;
};

const descriviCorsa = (c: CorsaAperta): string => {
 let testo = tipoCorsa(c.tipo);
 if (c.nome) testo += `: ${c.nome}`;
 else if (c.nodo) testo += ` · ${c.nodo}`;
 if (c.vm_id) testo += ` — VM ${c.vm_nome || t('aggiornamenti.vmSenzaNome')} (${c.vm_id})`;
 if (c.inizio) testo += ` · ${dataOra(c.inizio)}`;
 return testo;
};

const fetchStatus = async () => {
 try {
 const res = await updatesService.getStatus();
 updateStatus.value = res.data;
 
 // Scroll to bottom del log
 if (logOutput.value) {
 logOutput.value.scrollTop = logOutput.value.scrollHeight;
 }
 
 // Ferma polling se completato
 if (!res.data.in_progress && statusInterval) {
 stopStatusPolling();
 // Refresh versione
 checkForUpdates();
 }
 } catch (error) {
 console.error('Errore fetch status:', error);
 }
};

const startStatusPolling = () => {
 fetchStatus();
 statusInterval = window.setInterval(fetchStatus, 2000);
};

const stopStatusPolling = () => {
 if (statusInterval) {
 clearInterval(statusInterval);
 statusInterval = null;
 }
};

const formatDate = (dateStr: string) => {
 if (!dateStr) return '';
 try {
 return new Date(dateStr).toLocaleString('it-IT');
 } catch {
 return dateStr;
 }
};

const copyCommand = () => {
 navigator.clipboard.writeText('/opt/dapx-unified/update.sh');
};

onMounted(() => {
 checkForUpdates();
 fetchStatus();
});

onUnmounted(() => {
 stopStatusPolling();
});
</script>

<style scoped>
.updates-page {
 max-width: 900px;
}

.page-header {
 margin-bottom: var(--space-3);
}

.page-header h2 {
 margin: 0 0 0.5rem 0;
}

.card {
 background: var(--bg-surface);
 border: 1px solid var(--border-color);
 border-radius: 8px;
 margin-bottom: var(--space-4);
}

.card-header {
 padding: 1rem 1.5rem;
 border-bottom: 1px solid var(--border-color);
 display: flex;
 justify-content: space-between;
 align-items: center;
}

.card-header h3 {
 margin: 0;
 font-size: 1.1rem;
}

.card-body {
 padding: var(--space-4);
}

.version-info {
 display: flex;
 flex-direction: column;
 gap: 1rem;
}

.version-current, .version-available {
 display: flex;
 align-items: center;
 gap: 1rem;
}

.label {
 color: var(--text-secondary);
 min-width: 140px;
}

.version-number {
 font-size: 1.5rem;
 font-weight: 600;
 font-family: monospace;
}

.has-update .version-number {
 color: var(--color-success);
}

.last-check {
 margin-top: 0.5rem;
 font-size: 0.85rem;
}

.changelog-content {
 background: var(--bg-secondary);
 padding: 1rem;
 border-radius: 4px;
 white-space: pre-wrap;
 font-family: monospace;
 font-size: 0.9rem;
 max-height: 300px;
 overflow: auto;
}

.history-content {
 max-height: 600px;
}

.loading-msg, .error-msg {
 color: var(--text-secondary);
 font-style: italic;
}

.error-msg {
 color: var(--error-color, #d33);
 font-style: normal;
}

.release-date {
 margin-bottom: 1rem;
 color: var(--text-secondary);
}

.warning-box {
 background: var(--color-warning-dim);
 border: 1px solid var(--color-warning-fg);
 border-radius: 4px;
 padding: 1rem;
 margin-bottom: var(--space-4);
}

.warning-box ul {
 margin: 0.5rem 0 0 1.5rem;
 padding: 0;
}

.blocco-azioni {
 display: flex;
 flex-wrap: wrap;
 gap: 12px;
 margin-top: 1rem;
}

.btn-lg {
 padding: 1rem 2rem;
 font-size: 1.1rem;
}

.log-output {
 background: var(--bg-dark, #1a1a2e);
 color: var(--text-primary);
 padding: 1rem;
 border-radius: 4px;
 font-family: monospace;
 font-size: 0.85rem;
 max-height: 400px;
 overflow: auto;
}

.log-line {
 padding: 2px 0;
}

.error-message {
 margin-top: 1rem;
 padding: 1rem;
 background: var(--color-danger-dim);
 border: 1px solid var(--color-danger-fg);
 border-radius: 4px;
 color: var(--color-error);
}

.code-block {
 display: flex;
 align-items: center;
 gap: 1rem;
 background: var(--bg-secondary);
 padding: 1rem;
 border-radius: 4px;
 margin-top: 1rem;
}

.code-block code {
 flex: 1;
 font-family: monospace;
 font-size: 1rem;
}

.btn-copy {
 background: none;
 border: none;
 cursor: pointer;
 padding: 0.5rem;
 font-size: 1.2rem;
}

.btn-copy:hover {
 opacity: 0.7;
}

.badge {
 padding: 0.25rem 0.75rem;
 border-radius: 4px;
 font-size: 0.85rem;
 font-weight: 500;
}

.badge-success {
 background: var(--color-success-dim);
 color: var(--color-success);
}

.badge-secondary {
 background: var(--color-bg-element);
 color: var(--text-secondary);
}

.badge-warning {
 background: var(--color-warning-dim);
 color: var(--color-warning-fg);
}

.badge-danger {
 background: var(--color-danger-dim);
 color: var(--color-error);
}
</style>
