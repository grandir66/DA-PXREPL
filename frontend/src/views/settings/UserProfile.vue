<template>
    <div class="user-profile">
        <h3>{{ t('profilo.titolo') }}</h3>
        
        <div class="card-section mt-4">
            <h4>{{ t('profilo.cambia') }}</h4>
            <div class="form-group">
                <label>{{ t('profilo.attuale') }}</label>
                <input v-model="form.current_password" type="password" class="form-input">
            </div>
            <div class="form-group">
                <label>{{ t('profilo.nuova') }}</label>
                <input v-model="form.new_password" type="password" class="form-input">
            </div>
            <div class="form-group">
                <label>{{ t('profilo.conferma') }}</label>
                <input v-model="form.confirm_password" type="password" class="form-input">
            </div>
            
            <div class="mt-4">
                <button class="btn btn-primary" @click="updatePassword" :disabled="loading">
                    {{ loading ? t('comune.salvataggio') : t('profilo.aggiorna') }}
                </button>
            </div>
        </div>
            <!-- Verifica in due passaggi (3.44.0) -->
        <div class="card-section mt-4">
            <h4>{{ t('dueFattori.titolo') }}</h4>
            <template v-if="stato">
                <p class="stato-riga">
                    <span v-if="stato.attiva" class="badge badge-success">✓ {{ t('dueFattori.statoAttiva') }}</span>
                    <span v-else class="badge badge-neutro">● {{ t('dueFattori.statoSpenta') }}</span>
                    <span v-if="stato.attiva" class="text-secondary">
                        {{ t('dueFattori.attivaDal', { data: data(stato.attivata_il) }) }}
                        · {{ t('dueFattori.codiciRimasti', { n: stato.codici_rimasti }) }}
                    </span>
                    <span v-if="stato.obbligatoria" class="text-secondary">· {{ t('dueFattori.obbligatoria') }}</span>
                </p>

                <CodiciRecupero
                    v-if="codiciNuovi.length"
                    class="riquadro-stretto"
                    :codici="codiciNuovi"
                    :utente="nomeUtente"
                    @continua="codiciNuovi = []"
                />

                <div v-else-if="configurazione" class="riquadro-stretto">
                    <ConfiguraDueFattori
                        ref="configura"
                        :configurazione="configurazione"
                        :in-corso="inCorso"
                        :etichetta="t('dueFattori.attiva')"
                        @conferma="conferma"
                    />
                    <button class="btn btn-secondary btn-sm mt-4" @click="configurazione = null">{{ t('comune.annulla') }}</button>
                </div>

                <template v-else-if="!stato.attiva">
                    <p class="text-secondary spiegazione">{{ t('dueFattori.spiegazione') }}</p>
                    <button class="btn btn-primary" :disabled="inCorso" @click="inizia">
                        <Icon name="shield" :size="14" />{{ t('dueFattori.attiva') }}
                    </button>
                </template>

                <div v-else class="azioni">
                    <button class="btn btn-secondary btn-sm" @click="apriModale('codici')">
                        <Icon name="key" :size="14" />{{ t('dueFattori.nuoviCodici') }}
                    </button>
                    <button v-if="!stato.obbligatoria" class="btn btn-danger btn-sm" @click="apriModale('disattiva')">
                        {{ t('dueFattori.disattiva') }}
                    </button>
                    <span v-else class="text-secondary">{{ t('dueFattori.impostaNonSpegnere') }}</span>
                </div>
            </template>
        </div>

        <ModalDialog
            :visible="!!modale"
            :title="modale === 'disattiva' ? t('dueFattori.disattivaTitolo') : t('dueFattori.nuoviCodiciTitolo')"
            width="440px"
            @close="modale = null"
        >
            <form id="form-codice-2fa" @submit.prevent="confermaModale">
                <p class="text-secondary spiegazione">{{ t('dueFattori.chiediCodice') }}</p>
                <input
                    ref="campoModale"
                    v-model="codiceModale"
                    class="form-input campo-codice"
                    autocomplete="one-time-code"
                    maxlength="9"
                    placeholder="000000"
                    :aria-label="t('dueFattori.codice')"
                    required
                >
            </form>
            <template #footer>
                <button type="button" class="btn btn-secondary" @click="modale = null">{{ t('comune.annulla') }}</button>
                <button
                    type="submit"
                    form="form-codice-2fa"
                    :class="['btn', modale === 'disattiva' ? 'btn-danger' : 'btn-primary']"
                    :disabled="inCorso || !codiceModale.trim()"
                >
                    {{ modale === 'disattiva' ? t('dueFattori.disattiva') : t('dueFattori.generaCodici') }}
                </button>
            </template>
        </ModalDialog>
    </div>
</template>

<script setup lang="ts">
import { useToast, errorMessage } from '../../stores/toast';
import { computed, nextTick, onMounted, reactive, ref } from 'vue';
import authService, { type ConfigurazioneDueFattori, type StatoDueFattori } from '../../services/auth';
import { useAuthStore } from '../../stores/auth';
import { data } from '../../utils/formato';
import Icon from '../../components/ui/Icon.vue';
import ModalDialog from '../../components/ModalDialog.vue';
import ConfiguraDueFattori from '../../components/auth/ConfiguraDueFattori.vue';
import CodiciRecupero from '../../components/auth/CodiciRecupero.vue';
import { useI18n } from 'vue-i18n'

const { t } = useI18n()

const toast = useToast()

const loading = ref(false);
const form = reactive({
    current_password: '',
    new_password: '',
    confirm_password: ''
});

const updatePassword = async () => {
    if (form.new_password !== form.confirm_password) {
        toast.warning(t('profilo.nonCoincidono'));
        return;
    }
    
    loading.value = true;
    try {
        await authService.changePassword({
            current_password: form.current_password,
            new_password: form.new_password
        });
        toast.success(t('profilo.aggiornata'));
        form.current_password = '';
        form.new_password = '';
        form.confirm_password = '';
    } catch (e: any) {
        toast.error(t('comune.errore'), errorMessage(e));
    } finally {
        loading.value = false;
    }
};
// Verifica in due passaggi: accendere e spegnere chiedono un codice dell'app;
// il backend chiude le altre sessioni e restituisce gettoni nuovi, da salvare.
const authStore = useAuthStore();
const nomeUtente = computed(() => authStore.user?.username || '');
const stato = ref<StatoDueFattori | null>(null);
const configurazione = ref<ConfigurazioneDueFattori | null>(null);
const configura = ref<InstanceType<typeof ConfiguraDueFattori> | null>(null);
const codiciNuovi = ref<string[]>([]);
const inCorso = ref(false);
const modale = ref<null | 'disattiva' | 'codici'>(null);
const codiceModale = ref('');
const campoModale = ref<HTMLInputElement | null>(null);

const caricaStato = async () => {
    try {
        stato.value = (await authService.statoDueFattori()).data;
    } catch (e: any) {
        toast.error(t('comune.errore'), errorMessage(e));
    }
};
onMounted(caricaStato);

const inizia = async () => {
    inCorso.value = true;
    try {
        configurazione.value = (await authService.configuraDueFattori()).data;
    } catch (e: any) {
        toast.error(t('comune.errore'), errorMessage(e));
    } finally {
        inCorso.value = false;
    }
};

const conferma = async (codice: string) => {
    inCorso.value = true;
    try {
        const r = await authService.confermaDueFattori(codice);
        await authStore.salvaGettoni(r.data);
        codiciNuovi.value = r.data.codici_recupero;
        configurazione.value = null;
        toast.success(t('dueFattori.attivata'));
        await caricaStato();
    } catch (e: any) {
        toast.error(t('dueFattori.erroreCodice'), errorMessage(e));
        configura.value?.svuota();
    } finally {
        inCorso.value = false;
    }
};

const apriModale = async (tipo: 'disattiva' | 'codici') => {
    modale.value = tipo;
    codiceModale.value = '';
    await nextTick();
    campoModale.value?.focus();
};

const confermaModale = async () => {
    inCorso.value = true;
    try {
        if (modale.value === 'disattiva') {
            const r = await authService.disattivaDueFattori(codiceModale.value.trim());
            await authStore.salvaGettoni(r.data);
            toast.success(t('dueFattori.disattivata'));
        } else {
            const r = await authService.nuoviCodiciRecupero(codiceModale.value.trim());
            codiciNuovi.value = r.data.codici_recupero;
        }
        modale.value = null;
        await caricaStato();
    } catch (e: any) {
        toast.error(t('dueFattori.erroreCodice'), errorMessage(e));
        codiceModale.value = '';
    } finally {
        inCorso.value = false;
    }
};
</script>

<style scoped>
.mt-4 { margin-top: 16px; }
.form-group { margin-bottom: 12px; display: flex; flex-direction: column; gap: 6px; }
.form-input { padding: 8px; border-radius: 4px; background: var(--bg-input); border: 1px solid var(--border-color); color: var(--text-primary); width: 100%; max-width: 400px; }
.card-section { padding: 16px; background: var(--color-bg-element); border-radius: 8px; }
.stato-riga { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin: 8px 0 12px; }
.badge-neutro { background: var(--color-bg-card, var(--bg-card)); color: var(--text-secondary); border: 1px solid var(--border-color); }
.spiegazione { margin: 0 0 12px; max-width: 560px; }
.riquadro-stretto { max-width: 400px; }
.azioni { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.campo-codice { font-family: var(--font-mono); font-size: 1.15rem; letter-spacing: 0.15em; text-align: center; }
</style>
