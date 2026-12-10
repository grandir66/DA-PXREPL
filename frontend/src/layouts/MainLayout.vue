<template>
  <div class="app-layout">
    <aside class="sidebar">
      <div class="brand">
        <img src="/images/domarc-logo.png" alt="Domarc" class="brand-logo" />
        <div class="brand-text">
          <span class="brand-name">DA-PXREPL</span>
        </div>
      </div>

      <nav class="nav">
        <div class="nav-group">
          <div class="nav-group-title">{{ t('menu.operativo') }}</div>
          <router-link :to="{ name: 'dashboard' }" class="nav-item" active-class="" exact-active-class="active">
            <Icon name="home" :size="16" />
            <span>{{ t('menu.dashboard') }}</span>
          </router-link>
          <router-link :to="{ name: 'nodes' }" class="nav-item" active-class="active">
            <Icon name="server" :size="16" />
            <span>{{ t('menu.nodi') }}</span>
          </router-link>
          <router-link :to="{ name: 'vms' }" class="nav-item" active-class="active">
            <Icon name="monitor" :size="16" />
            <span>{{ t('menu.vm') }}</span>
          </router-link>
        </div>

        <div class="nav-group">
          <div class="nav-group-title">{{ t('menu.cluster') }}</div>
          <router-link :to="{ name: 'cluster' }" class="nav-item" active-class="active">
            <Icon name="cluster" :size="16" />
            <span>{{ t('menu.clusterHa') }}</span>
          </router-link>
        </div>

        <div class="nav-group">
          <div class="nav-group-title">{{ t('menu.replicheBackup') }}</div>
          <router-link :to="{ name: 'replication' }" class="nav-item" active-class="active">
            <Icon name="archive" :size="16" />
            <span>{{ t('menu.repliche') }}</span>
          </router-link>
          <router-link :to="{ name: 'file-data-replication' }" class="nav-item" active-class="active">
            <Icon name="folder" :size="16" />
            <span>{{ t('menu.replicheFileDati') }}</span>
          </router-link>
          <router-link :to="{ name: 'vm-snapshots' }" class="nav-item" active-class="active">
            <Icon name="copy" :size="16" />
            <span>{{ t('menu.snapshotVm') }}</span>
          </router-link>
          <router-link :to="{ name: 'pbs-backup' }" class="nav-item" active-class="active">
            <Icon name="database" :size="16" />
            <span>{{ t('menu.pbsBackup') }}</span>
          </router-link>
          <router-link :to="{ name: 'sanoid-syncoid' }" class="nav-item" active-class="active">
            <Icon name="package" :size="16" />
            <span>{{ t('menu.sanoid') }}</span>
          </router-link>
          <router-link :to="{ name: 'migration-jobs' }" class="nav-item" active-class="active">
            <Icon name="arrow-right-left" :size="16" />
            <span>{{ t('menu.migrazioni') }}</span>
          </router-link>
          <router-link :to="{ name: 'host-backup' }" class="nav-item" active-class="active">
            <Icon name="shield" :size="16" />
            <span>{{ t('menu.hostBackup') }}</span>
          </router-link>
        </div>

        <div class="nav-group">
          <div class="nav-group-title">{{ t('menu.sistema') }}</div>
          <button type="button" class="nav-item" @click="refreshData" :disabled="refreshing">
            <Icon name="refresh" :size="16" :class="{ 'spin': refreshing }" />
            <span>{{ refreshing ? t('menu.aggiornamentoInCorso') : t('menu.aggiornaDati') }}</span>
          </button>
          <router-link :to="{ name: 'logs' }" class="nav-item" active-class="active">
            <Icon name="file-text" :size="16" />
            <span>{{ t('menu.registri') }}</span>
          </router-link>
          <router-link :to="{ name: 'settings' }" class="nav-item" active-class="active">
            <Icon name="settings" :size="16" />
            <span>{{ t('menu.impostazioni') }}</span>
          </router-link>
          <router-link v-if="authStore.isAdmin" :to="{ name: 'updates' }" class="nav-item" active-class="active">
            <Icon name="package" :size="16" />
            <span>{{ t('menu.aggiornamenti') }}</span>
          </router-link>
          <router-link v-if="authStore.isAdmin" :to="{ name: 'config-backup' }" class="nav-item" active-class="active">
            <Icon name="download" :size="16" />
            <span>{{ t('menu.backupConfig') }}</span>
          </router-link>
        </div>
      </nav>

      <div class="sidebar-foot">
        <label v-if="SELETTORE_VISIBILE" class="lang-switch">
          <Icon name="globe" :size="14" />
          <span class="lang-label">{{ t('lingua.etichetta') }}</span>
          <select :value="locale" @change="cambiaLingua" :aria-label="t('lingua.etichetta')">
            <option v-for="l in LINGUE" :key="l" :value="l">{{ t(`lingua.${l}`) }}</option>
          </select>
        </label>
        <div class="user-chip" v-if="authStore.user">
          <div class="user-avatar">
            <Icon name="user" :size="14" />
          </div>
          <div class="user-meta">
            <span class="user-name">{{ authStore.user.username }}</span>
            <span class="user-role">{{ authStore.user.role || '' }}</span>
          </div>
          <button class="user-logout" @click="logout" :title="t('menu.esci')">
            <Icon name="log-out" :size="14" />
          </button>
        </div>
      </div>
    </aside>

    <main class="main-content">
      <router-view />
    </main>

    <ToastContainer />
    <ConfirmDialog />
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import nodesService from '../services/nodes'
import Icon from '../components/ui/Icon.vue'
import ToastContainer from '../components/ui/ToastContainer.vue'
import ConfirmDialog from '../components/ui/ConfirmDialog.vue'
import { useToast, errorMessage } from '../stores/toast'
import { useI18n } from 'vue-i18n'
import { LINGUE, SELETTORE_VISIBILE, impostaLingua, type Lingua } from '../i18n'

const authStore = useAuthStore()
const router = useRouter()
const toast = useToast()
const refreshing = ref(false)
const { t, locale } = useI18n()

function cambiaLingua(e: Event) {
  impostaLingua((e.target as HTMLSelectElement).value as Lingua)
}

async function refreshData() {
  if (refreshing.value) return
  refreshing.value = true
  try {
    await nodesService.refreshAllCache()
    toast.success(t('menu.cacheAggiornata'), t('menu.cacheAggiornataDettaglio'))
  } catch (e) {
    toast.error(t('menu.erroreAggiornamento'), errorMessage(e))
  } finally {
    refreshing.value = false
  }
}

function logout() {
  authStore.logout()
  router.push('/login')
}

onMounted(async () => {
  if (authStore.isAuthenticated && !authStore.user?.role) {
    await authStore.fetchUser()
  }
})
</script>

<style scoped>
.app-layout {
  display: flex;
  min-height: 100vh;
  background: var(--color-bg-body);
}

.sidebar {
  width: 240px;
  background: var(--color-bg-surface);
  border-right: 1px solid var(--color-border);
  display: flex;
  flex-direction: column;
  position: fixed;
  height: 100vh;
  z-index: 100;
}

.brand {
  padding: var(--space-4) var(--space-4);
  display: flex;
  align-items: center;
  gap: var(--space-2);
  border-bottom: 1px solid var(--color-border);
}
.brand-logo {
  height: 28px;
  width: auto;
  border-radius: var(--radius-sm);
}
.brand-text {
  display: flex;
  flex-direction: column;
}
.brand-name {
  font-weight: 700;
  font-size: 0.95rem;
  letter-spacing: -0.01em;
  color: var(--color-text-primary);
}
.brand-tag {
  font-size: 0.65rem;
  color: var(--color-text-secondary);
  text-transform: uppercase;
  letter-spacing: 0.08em;
}

.nav {
  flex: 1;
  overflow-y: auto;
  padding: var(--space-3) var(--space-2);
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.nav-group {
  display: flex;
  flex-direction: column;
  gap: 1px;
}
.nav-group-title {
  text-transform: uppercase;
  font-size: 0.65rem;
  font-weight: 600;
  letter-spacing: 0.08em;
  color: var(--color-text-tertiary);
  padding: var(--space-2) var(--space-2) 6px;
}

.nav-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 7px 10px;
  border: 0;
  background: none;
  border-radius: var(--radius-sm);
  color: var(--color-text-secondary);
  cursor: pointer;
  font-weight: 500;
  font-size: 0.84rem;
  text-decoration: none;
  text-align: left;
  width: 100%;
  transition: background 0.12s, color 0.12s;
}
.nav-item:hover:not(:disabled) {
  background: var(--color-bg-hover);
  color: var(--color-text-primary);
}
.nav-item.active {
  background: var(--color-primary-dim);
  color: var(--color-primary);
  font-weight: 600;
}
.nav-item :deep(svg) {
  flex-shrink: 0;
}
.nav-item:disabled {
  opacity: 0.6;
  cursor: progress;
}

.sidebar-foot {
  padding: var(--space-2);
  border-top: 1px solid var(--color-border);
}
.lang-switch {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  margin-bottom: var(--space-2);
  font-size: 0.75rem;
  color: var(--color-text-secondary);
}
.lang-switch .lang-label {
  flex: 1;
}
.lang-switch select {
  background: var(--color-bg-element);
  color: var(--color-text-primary);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
  padding: 2px 4px;
  font: inherit;
}
.user-chip {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  padding: 6px;
  background: var(--color-bg-element);
  border-radius: var(--radius-sm);
}
.user-avatar {
  width: 28px;
  height: 28px;
  border-radius: 50%;
  background: var(--color-bg-hover);
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--color-text-secondary);
  flex-shrink: 0;
}
.user-meta {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.user-name {
  font-size: 0.82rem;
  color: var(--color-text-primary);
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.user-role {
  font-size: 0.68rem;
  color: var(--color-text-secondary);
  text-transform: uppercase;
  letter-spacing: 0.06em;
}
.user-logout {
  background: none;
  border: 0;
  color: var(--color-text-secondary);
  cursor: pointer;
  padding: 4px;
  border-radius: var(--radius-sm);
}
.user-logout:hover {
  color: var(--color-danger-fg);
  background: var(--color-bg-hover);
}

.main-content {
  flex: 1;
  margin-left: 240px;
  padding: var(--space-5);
  min-height: 100vh;
}

.spin {
  animation: spin 1s linear infinite;
}
@keyframes spin {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}

@media (max-width: 768px) {
  .sidebar {
    width: 220px;
  }
  .main-content {
    margin-left: 220px;
    padding: var(--space-4);
  }
}
</style>
