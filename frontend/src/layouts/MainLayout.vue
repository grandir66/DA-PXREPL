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
          <router-link :to="{ name: 'anomalie' }" class="nav-item" active-class="active">
            <Icon name="alert-triangle" :size="16" />
            <span>{{ t('menu.anomalie') }}</span>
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
          <div class="nav-group-title"><i class="fam-punto fam-replica"></i>{{ t('menu.gruppoReplicheVm') }}</div>
          <router-link :to="{ name: 'replication' }" class="nav-item nav-job" active-class="active">
            <IconaJob tipo="replica_zfs" :size="12" />
            <span>{{ t('menu.repliche') }}</span>
          </router-link>
          <router-link :to="{ name: 'replica-pbs' }" class="nav-item nav-job" active-class="active">
            <IconaJob tipo="replica_pbs" :size="12" />
            <span>{{ t('menu.replicaPbs') }}</span>
          </router-link>
        </div>

        <div class="nav-group">
          <div class="nav-group-title"><i class="fam-punto fam-replica"></i>{{ t('menu.gruppoReplicheDati') }}</div>
          <router-link :to="{ name: 'file-data-replication' }" class="nav-item nav-job" active-class="active">
            <IconaJob tipo="replica_dati" :size="12" />
            <span>{{ t('menu.replicheFileDati') }}</span>
          </router-link>
        </div>

        <div class="nav-group">
          <div class="nav-group-title"><i class="fam-punto fam-backup"></i>{{ t('menu.gruppoBackup') }}</div>
          <router-link :to="{ name: 'pbs-backup' }" class="nav-item nav-job" active-class="active">
            <IconaJob tipo="backup_pbs" :size="12" />
            <span>{{ t('menu.pbsBackup') }}</span>
          </router-link>
          <router-link :to="{ name: 'backup-pc' }" class="nav-item nav-job" active-class="active">
            <IconaJob tipo="backup_pc" :size="12" />
            <span>{{ t('menu.backupPc') }}</span>
          </router-link>
          <router-link :to="{ name: 'backup-applicazioni' }" class="nav-item nav-job" active-class="active">
            <IconaJob tipo="backup_app" :size="12" />
            <span>{{ t('menu.backupApplicazioni') }}</span>
          </router-link>
          <router-link :to="{ name: 'host-backup' }" class="nav-item nav-job" active-class="active">
            <IconaJob tipo="backup_host" :size="12" />
            <span>{{ t('menu.hostBackup') }}</span>
          </router-link>
        </div>

        <div class="nav-group">
          <div class="nav-group-title"><i class="fam-punto fam-migrazione"></i>{{ t('menu.gruppoMigrazioni') }}</div>
          <router-link :to="{ name: 'migration-jobs' }" class="nav-item nav-job" active-class="active">
            <IconaJob tipo="migrazione" :size="12" />
            <span>{{ t('menu.migrazioni') }}</span>
          </router-link>
        </div>

        <div class="nav-group">
          <div class="nav-group-title"><i class="fam-punto fam-snapshot"></i>{{ t('menu.gruppoSnapshot') }}</div>
          <router-link :to="{ name: 'vm-snapshots' }" class="nav-item nav-job" active-class="active">
            <IconaJob tipo="snapshot" :size="12" />
            <span>{{ t('menu.snapshotVm') }}</span>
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
          <router-link :to="{ name: 'sanoid-syncoid' }" class="nav-item" active-class="active">
            <Icon name="wrench" :size="16" />
            <span>{{ t('menu.sanoid') }}</span>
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
import IconaJob from '../components/ui/IconaJob.vue'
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
/* Barra laterale navy col logo bianco (marchio Domarc). */
.app-layout {
  display: flex;
  min-height: 100vh;
  background: var(--color-bg-body);
}
.sidebar {
  width: 208px;
  background: var(--color-navy);
  color: var(--color-navy-ink);
  display: flex;
  flex-direction: column;
  position: fixed;
  height: 100vh;
  z-index: 100;
}
.brand {
  height: 48px;
  padding: 0 var(--space-3);
  display: flex;
  align-items: center;
  gap: var(--space-2);
  border-bottom: 1px solid var(--color-navy-hover);
}
.brand-logo {
  height: 22px;
  width: auto;
}
.brand-text {
  display: flex;
  flex-direction: column;
}
.brand-name {
  font-weight: 600;
  font-size: var(--t-small);
  color: var(--color-navy-ink);
}
.nav {
  flex: 1;
  overflow-y: auto;
  padding: var(--space-2) var(--space-2);
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}
.nav-group {
  display: flex;
  flex-direction: column;
  gap: 1px;
}
.nav-group-title {
  font-size: var(--t-small);
  font-weight: 600;
  color: var(--color-navy-muted);
  padding: 4px 8px 2px;
}
.nav-item {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 30px;
  padding: 0 8px;
  border: 0;
  background: none;
  border-radius: var(--radius-sm);
  color: var(--color-navy-ink);
  cursor: pointer;
  font-family: inherit;
  font-weight: 400;
  font-size: var(--t-small);
  text-decoration: none;
  text-align: left;
  width: 100%;
}
.nav-item:hover:not(:disabled) {
  background: var(--color-navy-hover);
}
.nav-item.active {
  background: var(--color-navy-hover);
  box-shadow: inset 3px 0 0 var(--color-cian);
  font-weight: 600;
}
.nav-item :deep(svg) {
  flex-shrink: 0;
  color: var(--color-navy-muted);
}
.nav-item.active :deep(svg) {
  color: var(--color-cian);
}
.nav-job :deep(svg) { color: inherit; }
.nav-job.active :deep(.icona-job) { box-shadow: 0 0 0 1.5px var(--color-cian); }
.fam-punto {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 2px;
  margin-right: 6px;
  vertical-align: 0;
}
.fam-punto.fam-replica { background: var(--fam-replica); }
.fam-punto.fam-backup { background: var(--fam-backup); }
.fam-punto.fam-migrazione { background: var(--fam-migrazione); transform: rotate(45deg); }
.fam-punto.fam-snapshot { background: var(--fam-snapshot); }
.nav-item:disabled {
  opacity: 0.6;
  cursor: progress;
}
.sidebar-foot {
  padding: var(--space-2);
  border-top: 1px solid var(--color-navy-hover);
}
.lang-switch {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  margin-bottom: var(--space-2);
  font-size: var(--t-small);
  color: var(--color-navy-muted);
}
.lang-switch .lang-label {
  flex: 1;
}
.lang-switch select {
  background: var(--color-navy-hover);
  color: var(--color-navy-ink);
  border: 1px solid var(--color-navy-muted);
  border-radius: var(--radius-sm);
  padding: 2px 4px;
  font: inherit;
}
.user-chip {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  padding: 4px 6px;
  border-radius: var(--radius-sm);
}
.user-avatar {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background: var(--color-navy-hover);
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--color-navy-muted);
  flex-shrink: 0;
}
.user-meta {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.user-name {
  font-size: var(--t-small);
  color: var(--color-navy-ink);
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.user-role {
  font-size: var(--t-small);
  color: var(--color-navy-muted);
}
.user-logout {
  background: none;
  border: 0;
  color: var(--color-navy-muted);
  cursor: pointer;
  padding: 4px;
  border-radius: var(--radius-sm);
}
.user-logout:hover {
  color: var(--color-navy-ink);
  background: var(--color-navy-hover);
}
.main-content {
  flex: 1;
  min-width: 0;
  margin-left: 208px;
  padding: var(--space-3) var(--space-5);
  min-height: 100vh;
}
.spin {
  animation: spin 1s linear infinite;
}
@keyframes spin {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}
</style>
