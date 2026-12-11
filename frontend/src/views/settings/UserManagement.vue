<template>
    <div class="user-management">
        <div class="header-actions">
            <h3>{{ t('utenti.titolo') }}</h3>
            <button class="btn btn-primary btn-sm" @click="openCreateModal">
                <Icon name="plus" :size="14" />{{ t('utenti.nuovoBtn') }}
            </button>
        </div>

        <div class="table-container mt-4">
            <table class="data-table">
                <thead>
                    <tr>
                        <th>{{ t('comune.utente') }}</th>
                        <th>{{ t('comune.nome') }}</th>
                        <th>{{ t('comune.email') }}</th>
                        <th>{{ t('comune.ruolo') }}</th>
                        <th>{{ t('utenti.auth') }}</th>
                        <th>{{ t('dueFattori.colonna') }}</th>
                        <th>{{ t('comune.azioni') }}</th>
                    </tr>
                </thead>
                <tbody>
                    <tr v-for="user in users" :key="user.id">
                        <td>{{ user.username }}</td>
                        <td>{{ user.full_name || '-' }}</td>
                        <td>{{ user.email || '-' }}</td>
                        <td>
                            <span class="badge" :class="getRoleClass(user.role)">{{ user.role }}</span>
                        </td>
                        <td>
                            <span class="badge badge-secondary">{{ user.auth_method }}</span>
                        </td>
                        <td class="cella-2fa">
                            <span v-if="user.totp_attiva" class="badge badge-success">✓ {{ t('dueFattori.statoAttiva') }}</span>
                            <span v-else-if="user.totp_imposta" class="badge badge-warning">▲ {{ t('dueFattori.daConfigurare') }}</span>
                            <span v-else class="badge badge-secondary">— {{ t('dueFattori.statoSpenta') }}</span>
                            <small v-if="user.totp_imposta" class="text-secondary">{{ t('dueFattori.obbligatoria') }}</small>
                        </td>
                        <td>
                             <div class="btn-group">
                                <button
                                    class="btn btn-secondary btn-xs"
                                    :title="user.totp_imposta ? t('dueFattori.togliObbligoTitolo') : t('dueFattori.imponiTitolo')"
                                    @click="imponi(user, !user.totp_imposta)"
                                >
                                    <Icon name="shield" :size="14" />{{ user.totp_imposta ? t('dueFattori.togliObbligo') : t('dueFattori.imponi') }}
                                </button>
                                <button
                                    v-if="user.totp_attiva && user.id !== currentUserId"
                                    class="btn btn-danger btn-xs"
                                    :title="t('dueFattori.azzeraTitolo')"
                                    @click="azzera(user)"
                                >
                                    <Icon name="rotate-ccw" :size="14" />{{ t('dueFattori.azzera') }}
                                </button>
                                <button class="btn btn-danger btn-xs" @click="deleteUser(user)" v-if="user.id !== currentUserId" :title="t('comune.elimina')">
                                    <Icon name="trash" :size="14" />
                                </button>
                            </div>
                        </td>
                    </tr>
                </tbody>
            </table>
        </div>

        <!-- Create Modal -->
        <div v-if="showModal" class="modal-overlay">
            <div class="modal">
                <div class="modal-header">
                    <h3>{{ t('utenti.nuovo') }}</h3>
                    <button class="close-btn" @click="showModal = false">×</button>
                </div>
                <div class="modal-body">
                    <div class="form-group">
                        <label>{{ t('comune.utente') }}</label>
                        <input v-model="form.username" type="text" class="form-input" required>
                    </div>
                    <div class="form-group">
                        <label>{{ t('comune.password') }}</label>
                        <input v-model="form.password" type="password" class="form-input" required>
                    </div>
                    <div class="form-group">
                        <label>{{ t('utenti.nomeCompleto') }}</label>
                        <input v-model="form.full_name" type="text" class="form-input">
                    </div>
                    <div class="form-group">
                        <label>{{ t('comune.email') }}</label>
                        <input v-model="form.email" type="email" class="form-input">
                    </div>
                    <div class="form-group">
                        <label>{{ t('comune.ruolo') }}</label>
                        <select v-model="form.role" class="form-input">
                            <option value="viewer">{{ t('utenti.rViewer') }}</option>
                            <option value="operator">{{ t('utenti.rOperator') }}</option>
                            <option value="admin">{{ t('utenti.rAdmin') }}</option>
                        </select>
                    </div>
                    <div class="form-group">
                         <label>{{ t('utenti.metodo') }}</label>
                         <select v-model="form.auth_method" class="form-input">
                             <option value="local">{{ t('utenti.locale') }}</option>
                             <option value="proxmox">Proxmox</option>
                         </select>
                    </div>
                </div>
                <div class="modal-footer">
                    <button class="btn btn-secondary" @click="showModal = false">{{ t('comune.annulla') }}</button>
                    <button class="btn btn-primary" @click="submitUser" :disabled="saving">
                        {{ saving ? t('comune.salvataggio') : t('utenti.crea') }}
                    </button>
                </div>
            </div>
        </div>
    </div>
</template>

<script setup lang="ts">
import { useToast, errorMessage } from '../../stores/toast';
import { ref, onMounted, reactive } from 'vue';
import Icon from '../../components/ui/Icon.vue';
import { confirmDangerous } from '../../stores/confirm';
import authService from '../../services/auth';
import { useI18n } from 'vue-i18n'

const { t } = useI18n()

const toast = useToast()

const users = ref<any[]>([]);
const showModal = ref(false);
const saving = ref(false);
const currentUserId = ref<number | null>(null);

const form = reactive({
    username: '',
    password: '',
    full_name: '',
    email: '',
    role: 'operator',
    auth_method: 'local'
});

onMounted(async () => {
    loadUsers();
    try {
        const me = await authService.getMe();
        currentUserId.value = me.data.id;
    } catch (e) {}
});

const loadUsers = async () => {
    try {
        const res = await authService.getUsers();
        users.value = res.data;
    } catch (e) {
        console.error("Error loading users", e);
    }
};

const openCreateModal = () => {
    Object.assign(form, {
        username: '',
        password: '',
        full_name: '',
        email: '',
        role: 'operator',
        auth_method: 'local'
    });
    showModal.value = true;
};

const submitUser = async () => {
    saving.value = true;
    try {
        await authService.createUser(form);
        showModal.value = false;
        loadUsers();
    } catch (e: any) {
        toast.error(t('utenti.erroreCrea'), errorMessage(e));
    } finally {
        saving.value = false;
    }
};

const deleteUser = async (user: any) => {
    if (!await confirmDangerous(`Eliminare utente ${user.username}?`)) return;
    try {
        await authService.deleteUser(user.id);
        loadUsers();
    } catch (e) {
        toast.error(t('comune.erroreEliminazione'));
    }
};

// Verifica in due passaggi: l'admin la impone (configurazione al prossimo
// accesso) o la azzera a un altro utente; per sé si passa dal profilo.
const imponi = async (user: any, imposta: boolean) => {
    try {
        await authService.imponiDueFattori(user.id, imposta);
        toast.success(imposta ? t('dueFattori.impostaOk', { utente: user.username }) : t('dueFattori.obbligoTolto', { utente: user.username }));
        loadUsers();
    } catch (e: any) {
        toast.error(t('comune.erroreSalvataggio'), errorMessage(e));
    }
};

const azzera = async (user: any) => {
    const ok = await confirmDangerous(
        t('dueFattori.azzeraDomanda', { utente: user.username }),
        t('dueFattori.azzeraSpiegazione'),
        t('dueFattori.azzera'),
    );
    if (!ok) return;
    try {
        await authService.azzeraDueFattori(user.id);
        toast.success(t('dueFattori.azzerataOk', { utente: user.username }));
        loadUsers();
    } catch (e: any) {
        toast.error(t('comune.errore'), errorMessage(e));
    }
};

const getRoleClass = (role: string) => {
    if (role === 'admin') return 'badge-danger';
    if (role === 'operator') return 'badge-warning';
    return 'badge-info';
};
</script>

<style scoped>
.header-actions { display: flex; justify-content: space-between; align-items: center; }
.mt-4 { margin-top: 16px; }
.badge-danger { background: var(--color-danger-dim); color: var(--color-danger-fg); }
.badge-warning { background: var(--color-warning-dim); color: var(--color-warning-fg); }
.badge-info { background: var(--color-info-dim); color: var(--color-info-fg); }
.badge-secondary { background: var(--color-bg-element); color: var(--text-secondary); }
.cella-2fa { white-space: nowrap; }
.cella-2fa small { margin-left: 6px; }

/* Modal Styles */
.modal-overlay {
    position: fixed; top: 0; left: 0; right: 0; bottom: 0;
    background: var(--velo);
    display: flex; justify-content: center; align-items: center; z-index: 1000;
}
.modal {
    background: var(--bg-card); padding: 16px; border-radius: 12px;
    width: 100%; max-width: 500px; border: 1px solid var(--border-color);
}
.modal-header { display: flex; justify-content: space-between; margin-bottom: 14px; }
.modal-body { display: flex; flex-direction: column; gap: 16px; }
.modal-footer { display: flex; justify-content: flex-end; gap: 12px; margin-top: 16px; }
.form-group { display: flex; flex-direction: column; gap: 6px; }
.form-input { padding: 8px; border-radius: 4px; background: var(--bg-input); border: 1px solid var(--border-color); color: var(--text-primary); }
.close-btn { background: none; border: none; font-size: 24px; cursor: pointer; color: var(--text-secondary); }
</style>
