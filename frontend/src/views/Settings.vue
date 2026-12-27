<template>
 <div class="settings-page">
 <PageHeader
 :title="t('menu.impostazioni')"
 :subtitle="t('impostazioni.sottotitolo')"
 icon="settings"
 />

 <div class="settings-layout">
 <!-- Sidebar Navigation -->
 <div class="settings-sidebar">
 <div class="nav-item" :class="{ active: activeTab === 'general' }" @click="activeTab = 'general'" v-if="isAdmin">
 <Icon name="wrench" :size="14" /> {{ t('impostazioni.sGenerale') }}
 </div>
 <div class="nav-item" :class="{ active: activeTab === 'notifications' }" @click="activeTab = 'notifications'" v-if="isAdmin">
 <Icon name="bell" :size="14" /> {{ t('impostazioni.sNotifiche') }}
 </div>
 <div class="nav-item" :class="{ active: activeTab === 'users' }" @click="activeTab = 'users'" v-if="isAdmin">
 <Icon name="users" :size="14" /> {{ t('impostazioni.sUtenti') }}
 </div>
 <div class="nav-item" :class="{ active: activeTab === 'accessi' }" @click="activeTab = 'accessi'" v-if="isAdmin">
 <Icon name="shield" :size="14" /> {{ t('impostazioni.sAccessi') }}
 </div>
 <div class="nav-item" :class="{ active: activeTab === 'profile' }" @click="activeTab = 'profile'">
 <Icon name="user" :size="14" /> {{ t('impostazioni.sProfilo') }}
 </div>
 <div class="nav-item" :class="{ active: activeTab === 'certs' }" @click="activeTab = 'certs'" v-if="isAdmin">
 <Icon name="lock" :size="14" /> {{ t('impostazioni.sCertificati') }}
 </div>
 <div class="nav-item" :class="{ active: activeTab === 'ssh' }" @click="activeTab = 'ssh'" v-if="isAdmin">
 <Icon name="key" :size="14" /> {{ t('impostazioni.sChiavi') }}
 </div>
 <div class="nav-item" :class="{ active: activeTab === 'syslog' }" @click="activeTab = 'syslog'" v-if="isAdmin">
 <Icon name="file-text" :size="14" /> {{ t('impostazioni.sSyslog') }}
 </div>
 </div>

 <!-- Content Area -->
 <div class="settings-content">
 <!-- GENERAL TAB -->
 <div v-if="activeTab === 'general' && isAdmin" class="card">
 <h3>{{ t('impostazioni.auth') }}</h3>
 <div class="card-body" v-if="authConfig">
 <div class="form-group">
 <label>{{ t('impostazioni.authMetodo') }}</label>
 <select v-model="authConfig.auth_method" class="form-input">
 <option value="proxmox">{{ t('impostazioni.authPve') }}</option>
 <option value="local">{{ t('impostazioni.authLocale') }}</option>
 </select>
 </div>
 <div class="form-group" v-if="isAdmin">
 <label for="obbligo-2fa">{{ t('dueFattori.obbligoGenerale') }}</label>
 <select id="obbligo-2fa" v-model="obbligoDueFattori" class="form-input">
 <option value="nessuno">{{ t('dueFattori.obbligoNessuno') }}</option>
 <option value="admin_operator">{{ t('dueFattori.obbligoAdminOperator') }}</option>
 <option value="tutti">{{ t('dueFattori.obbligoTutti') }}</option>
 </select>
 <p class="text-secondary text-sm mt-2">{{ t('dueFattori.obbligoNota') }}</p>
 </div>
 <button class="btn btn-primary btn-sm mt-2" @click="saveAuth">{{ t('impostazioni.authSalva') }}</button>
 </div>
 </div>

 <!-- SCHEDULER (nella scheda Generale) -->
 <div v-if="activeTab === 'general' && isAdmin" class="card" style="margin-top: 24px;">
 <h3>{{ t('impostazioni.scheduler') }}</h3>
 <div class="card-body">
 <label style="display: flex; gap: 8px; align-items: center;">
 <input type="checkbox" v-model="recuperoAvvio" @change="salvaRecupero" /> {{ t('impostazioni.recupero') }}
 </label>
 <p class="text-secondary text-sm mt-2">
 {{ t('impostazioni.recuperoNota') }}
 </p>
 </div>
 </div>

 <!-- NOTIFICATIONS TAB -->
 <div v-if="activeTab === 'notifications'" class="card">
 <div class="card-header">
 <h3>{{ t('impostazioni.notTitolo') }}</h3>
 <div style="display: flex; gap: 12px; align-items: center;">
 <button class="btn btn-secondary btn-sm" @click="testNotification('email')">{{ t('impostazioni.notProva') }}</button>
 <button class="btn btn-primary btn-sm" @click="saveNotifications" :disabled="saving">
 {{ saving ? t('comune.salvataggio') : t('impostazioni.notSalva') }}
 </button>
 </div>
 </div>
 <div class="card-body" v-if="notifications">
 
 <!-- SMTP Section -->
 <div class="form-section">
 <div class="section-title">
 <h4>{{ t('impostazioni.smtp') }}</h4>
 <label class="checkbox-label">
 <input type="checkbox" v-model="notifications.smtp_enabled"> {{ t('impostazioni.smtpAbilita') }}
 </label>
 </div>
 
 <div v-if="notifications.smtp_enabled" class="animate-fade">
 <div class="grid-2">
 <div class="form-group">
 <label>{{ t('impostazioni.smtpServer') }}</label>
 <input type="text" v-model="notifications.smtp_host" class="form-input" placeholder="smtp.example.com">
 </div>
 <div class="form-group">
 <label>{{ t('comune.porta') }}</label>
 <input type="number" v-model.number="notifications.smtp_port" class="form-input" placeholder="587">
 </div>
 </div>
 
 <div class="grid-2">
 <div class="form-group">
 <label>{{ t('impostazioni.smtpUtente') }}</label>
 <input type="text" v-model="notifications.smtp_user" class="form-input" placeholder="user@example.com">
 </div>
 <div class="form-group">
 <label>{{ t('impostazioni.smtpPassword') }}</label>
 <input type="password" v-model="notifications.smtp_password" class="form-input" placeholder="••••••••">
 </div>
 </div>

 <div class="form-group">
 <label class="checkbox-label">
 <input type="checkbox" v-model="notifications.smtp_tls"> {{ t('impostazioni.smtpTls') }}
 </label>
 <div class="help-text">
 {{ t('impostazioni.smtp25') }}<br>
 {{ t('impostazioni.smtp465') }}<br>
 {{ t('impostazioni.smtp587') }}
 </div>
 </div>

 <h4 class="mt-4">{{ t('impostazioni.mittDest') }}</h4>
 
 <div class="grid-2">
 <div class="form-group">
 <label>{{ t('impostazioni.mittente') }}</label>
 <input type="text" v-model="notifications.smtp_from" class="form-input" placeholder="noreply@example.com">
 </div>
 <div class="form-group">
 <label>{{ t('impostazioni.destinatari') }}</label>
 <input type="text" v-model="notifications.smtp_to" class="form-input" placeholder="proxmox@domarc.it">
 <span class="help-text">{{ t('impostazioni.destinatariNota') }}</span>
 </div>
 </div>

 <div class="form-group">
 <label>{{ t('impostazioni.prefisso') }}</label>
 <input type="text" v-model="notifications.smtp_subject_prefix" class="form-input" placeholder="[DAPX]">
 </div>

 </div>
 </div>

 <hr class="separator">

 <!-- Triggers Section -->
 <div class="form-section">
 <h4 class="trigger-title"><Icon name="alert-triangle" :size="20" /> {{ t('impostazioni.quando') }}</h4>
 <div class="triggers-grid">
 <label class="trigger-option error">
 <input type="checkbox" v-model="notifications.notify_on_failure">
 <span><Icon name="x-circle" :size="14" class="text-danger" /> {{ t('impostazioni.suErrori') }}</span>
 </label>
 <label class="trigger-option warning">
 <input type="checkbox" v-model="notifications.notify_on_warning">
 <span><Icon name="alert-triangle" :size="14" /> {{ t('impostazioni.suAvvisi') }}</span>
 </label>
 <label class="trigger-option success">
 <input type="checkbox" v-model="notifications.notify_on_success">
 <span><Icon name="check-circle" :size="14" class="text-success" /> {{ t('impostazioni.suSuccessi') }}</span>
 </label>
 </div>
 </div>

 <hr class="separator">

 <!-- Daily Summary Placeholder -->
 <div class="form-section">
 <div style="display: flex; justify-content: space-between; align-items: center;">
 <h4><Icon name="mail" :size="20" /> {{ t('impostazioni.riepilogo') }}</h4>
 <button class="btn btn-xs btn-secondary" @click="sendDailySummary">{{ t('impostazioni.riepilogoOra') }}</button>
 </div>
 <p class="text-secondary text-sm mb-2">{{ t('impostazioni.riepilogoNota') }}</p>
 </div>
 </div>
 <div v-else class="loading-state">{{ t('impostazioni.caricamento') }}</div>
 </div>

 <!-- USERS TAB -->
 <div v-if="activeTab === 'users'" class="card">
 <UserManagement />
 </div>

 <!-- ACCESSI TAB -->
 <div v-if="activeTab === 'accessi' && isAdmin" class="card">
 <RegistroAccessi />
 </div>

 <!-- PROFILE TAB -->
 <div v-if="activeTab === 'profile'" class="card">
 <UserProfile />
 </div>

 <!-- CERTS TAB -->
 <div v-if="activeTab === 'certs'" class="card">
 <Certificates />
 </div>

 <!-- SSH KEYS TAB -->
 <div v-if="activeTab === 'ssh'" class="card">
 <SSHKeys />
 </div>

 <!-- PANNELLO PROXMOX (admin) -->
 <div v-if="activeTab === 'general' && isAdmin" class="card" style="margin-top: 24px;">
 <PannelloProxmox />
 </div>

 <!-- SYSLOG TAB -->
 <div v-if="activeTab === 'syslog'" class="card">
 <SyslogRemoto />
 </div>
 <div v-if="activeTab === 'syslog'" class="card" style="margin-top: 16px;">
 <SyslogEsiti />
 </div>
 </div>
 </div>
 </div>
</template>

<script setup lang="ts">
import { useToast, errorMessage } from '../stores/toast';
import { ref, onMounted, computed } from 'vue';
import settingsService, { type NotificationConfig, type AuthConfig } from '../services/settings';
import apiClient from '../services/api';
import authService, { type ObbligoDueFattori } from '../services/auth';
import PageHeader from '../components/ui/PageHeader.vue';
import Icon from '../components/ui/Icon.vue';
import UserManagement from './settings/UserManagement.vue';
import RegistroAccessi from './settings/RegistroAccessi.vue';
import UserProfile from './settings/UserProfile.vue';
import Certificates from './settings/Certificates.vue';
import SSHKeys from './settings/SSHKeys.vue';
import SyslogRemoto from './settings/SyslogRemoto.vue';
import SyslogEsiti from './settings/SyslogEsiti.vue';
import PannelloProxmox from './settings/PannelloProxmox.vue';
import { useI18n } from 'vue-i18n'

const { t } = useI18n()

const toast = useToast()

const activeTab = ref('general');
const notifications = ref<NotificationConfig | null>(null);
const authConfig = ref<AuthConfig | null>(null);
const saving = ref(false);
const currentUser = ref<any>(null);

const isAdmin = computed(() => currentUser.value?.role === 'admin');

onMounted(async () => {
 try {
 // Load user info for permissions
 const userRes = await authService.getMe();
 currentUser.value = userRes.data;
 // Notifiche e accesso li legge solo un admin: agli altri resta il profilo.
 if (!isAdmin.value) {
 activeTab.value = 'profile';
 return;
 }

 // Load settings
 const [notifRes, authRes] = await Promise.all([
 settingsService.getNotificationConfig(),
 settingsService.getAuthConfig()
 ]);
 notifications.value = notifRes.data;
 authConfig.value = authRes.data;
 await Promise.all([caricaRecupero(), caricaObbligo()]);
 } catch (e) {
 toast.error(t('impostazioni.erroreCarico'), errorMessage(e));
 }
});

const saveNotifications = async () => {
 if (!notifications.value) return;
 saving.value = true;
 try {
 await settingsService.updateNotificationConfig(notifications.value);
 toast.success(t('impostazioni.salvate'));
 } catch (e) {
 toast.error(t('comune.erroreSalvataggio'));
 } finally {
 saving.value = false;
 }
};

const recuperoAvvio = ref(false);
const caricaRecupero = async () => {
 try {
 const r = await apiClient.get('/settings/system/scheduler_recupero_avvio');
 recuperoAvvio.value = String(r.data.value).toLowerCase() === 'true';
 } catch (e) {
 recuperoAvvio.value = false; // impostazione non ancora creata: spento
 }
};
const salvaRecupero = async () => {
 try {
 await apiClient.put('/settings/system/scheduler_recupero_avvio', { value: recuperoAvvio.value ? 'true' : 'false' });
 toast.success(recuperoAvvio.value ? t('impostazioni.recuperoAcceso') : t('impostazioni.recuperoSpento'));
 } catch (e) {
 recuperoAvvio.value = !recuperoAvvio.value;
 toast.error(t('comune.erroreSalvataggio'), errorMessage(e));
 }
};

// Verifica in due passaggi: per chi vale l'obbligo generale (3.44.0).
const obbligoDueFattori = ref<ObbligoDueFattori>('nessuno');
const caricaObbligo = async () => {
 try {
 obbligoDueFattori.value = (await authService.leggiObbligoDueFattori()).data.valore;
 } catch (e) {
 toast.error(t('impostazioni.erroreCarico'), errorMessage(e));
 }
};

const saveAuth = async () => {
 if (!authConfig.value) return;
 try {
 await settingsService.updateAuthConfig(authConfig.value);
 if (isAdmin.value) await authService.scriviObbligoDueFattori(obbligoDueFattori.value);
 toast.success(t('impostazioni.authSalvate'));
 } catch (e) {
 toast.error(t('comune.erroreSalvataggio'));
 }
};

const testNotification = async (channel: string) => {
 try {
 await settingsService.testNotification(channel);
 toast.success(t('impostazioni.provaInviata', { canale: channel }));
 } catch (e: any) {
 toast.error(t('impostazioni.erroreProva'), errorMessage(e));
 }
}

const sendDailySummary = async () => {
 try {
 await apiClient.post('/settings/notifications/send-daily-summary');
 toast.success(t('impostazioni.riepilogoInviato'));
 } catch (e: any) {
 toast.error(t('impostazioni.erroreRiepilogo'), errorMessage(e));
 }
};
</script>

<style scoped>
.settings-layout { display: flex; gap: 16px; align-items: flex-start; }
.settings-sidebar { width: 220px; flex-shrink: 0; background: var(--bg-card); border-radius: 8px; border: 1px solid var(--border-color); overflow: hidden; }
.nav-item { padding: 12px 16px; cursor: pointer; transition: background 0.2s; color: var(--text-secondary); border-left: 3px solid transparent; }
.nav-item:hover { background: var(--color-bg-element); color: var(--text-primary); }
.nav-item.active { background: var(--color-info-dim); color: var(--color-info-fg); border-left-color: var(--color-info); font-weight: 600; }

.settings-content { flex: 1; min-width: 0; }
.form-section { margin-bottom: 16px; }
.section-title { margin-bottom: 16px; display: flex; justify-content: space-between; align-items: center; }
.form-group { margin-bottom: 16px; }
.grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; margin-bottom: 16px; }
.loading-state { padding: 20px; text-align: center; color: var(--text-secondary); }
.help-text { font-size: var(--t-small); color: var(--text-secondary); margin-top: 4px; line-height: 1.4; }
.checkbox-label { display: flex; align-items: center; gap: 8px; cursor: pointer; user-select: none; }
.separator { border: 0; border-top: 1px solid var(--border-color); margin: 16px 0; }
.mt-4 { margin-top: 16px; }
.mt-2 { margin-top: 8px; }

/* Triggers */
.triggers-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 16px; margin-top: 12px; }
.trigger-option { 
 display: flex; align-items: center; gap: 8px; padding: 12px; 
 border-radius: 8px; border: 1px solid var(--border-color);
 cursor: pointer; transition: all 0.2s;
}
.trigger-option:hover { background: var(--color-bg-element); }
.trigger-option.error span { color: var(--color-danger-fg); font-weight: 500; }
.trigger-option.warning span { color: var(--color-warning-fg); font-weight: 500; }
.trigger-option.success span { color: var(--color-info-fg); font-weight: 500; }

.animate-fade {
 animation: fadeIn 0.3s ease-out;
}
@keyframes fadeIn {
 from { opacity: 0; transform: translateY(-5px); }
 to { opacity: 1; transform: translateY(0); }
}

@media (max-width: 768px) {
 .settings-layout { flex-direction: column; }
 .settings-sidebar { width: 100%; display: flex; overflow-x: auto; gap: 4px; padding-bottom: 8px; border: none; background: transparent; }
 .nav-item { border-radius: 4px; border-left: none; border-bottom: 2px solid transparent; white-space: nowrap; }
 .nav-item.active { border-left: none; border-bottom-color: var(--color-info); }
 .grid-2 { grid-template-columns: 1fr; }
}
</style>
