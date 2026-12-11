<template>
  <div class="login-wrapper">
    <div class="login-box card">
      <div class="brand-header">
        <img src="/images/domarc-logo.png" alt="Domarc" class="logo-img">
        <h1>DA-PXREPL</h1>
      </div>
      
      <p class="subtitle" v-if="setupRequired">{{ t('login.setupIniziale') }}</p>
      <p class="subtitle" v-else-if="passo === 'credenziali'">{{ t('login.sottotitolo') }}</p>
      <p class="subtitle" v-else>{{ t('dueFattori.titolo') }}</p>

      <div v-if="loginError" class="alert alert-danger">
        {{ loginError }}
      </div>
      
      <!-- SETUP FORM -->
      <form v-if="setupRequired" @submit.prevent="doSetup">
        <div class="form-group">
            <label>{{ t('login.utenteAdmin') }}</label>
            <input type="text" class="form-input" v-model="setupForm.username" placeholder="admin" required>
        </div>
        <div class="form-group">
            <label>{{ t('login.email') }}</label>
            <input type="email" class="form-input" v-model="setupForm.email" placeholder="admin@example.com" required>
        </div>
        <div class="form-group">
            <label>{{ t('login.password') }}</label>
            <input type="password" class="form-input" v-model="setupForm.password" placeholder="••••••••" required>
        </div>
        <div class="form-group">
            <label>{{ t('login.nomeCompleto') }}</label>
            <input type="text" class="form-input" v-model="setupForm.full_name" placeholder="Administrator">
        </div>
        <button type="submit" class="btn btn-primary w-full" :disabled="loading">
          {{ loading ? t('login.configurazioneInCorso') : t('login.creaAccount') }}
        </button>
      </form>

      <!-- LOGIN FORM -->
      <form v-else-if="passo === 'credenziali'" @submit.prevent="doLogin">
        <div class="form-group">
            <label>{{ t('login.utente') }}</label>
            <input type="text" class="form-input" v-model="loginForm.username" placeholder="admin" required>
        </div>
        <div class="form-group">
            <label>{{ t('login.password') }}</label>
            <input type="password" class="form-input" v-model="loginForm.password" placeholder="••••••••" required>
        </div>
        
        <div class="form-group" v-if="realms.length > 1">
            <label>{{ t('login.autenticazione') }}</label>
            <select class="form-input" v-model="loginForm.realm">
                <option v-for="r in realms" :key="r.realm" :value="r.realm">
                    {{ r.comment || r.realm }}
                </option>
            </select>
        </div>

        <button type="submit" class="btn btn-primary w-full" :disabled="loading">
            {{ loading ? t('login.accessoInCorso') : t('login.accedi') }}
        </button>
      </form>
      
      <!-- VERIFICA IN DUE PASSAGGI: codice dell'app o di recupero -->
      <form v-else-if="passo === 'codice'" @submit.prevent="inviaCodice">
        <p class="istruzione">{{ usaRecupero ? t('dueFattori.istruzioneRecupero') : t('dueFattori.istruzioneCodice') }}</p>
        <div class="form-group">
            <label for="campo-codice">{{ usaRecupero ? t('dueFattori.codiceRecupero') : t('dueFattori.codice') }}</label>
            <input
                id="campo-codice"
                ref="campoCodice"
                v-model="codice"
                type="text"
                class="form-input campo-codice"
                :inputmode="usaRecupero ? 'text' : 'numeric'"
                :autocomplete="usaRecupero ? 'off' : 'one-time-code'"
                :maxlength="usaRecupero ? 9 : 7"
                :placeholder="usaRecupero ? 'XXXX-XXXX' : '000000'"
                required
            >
        </div>
        <button type="submit" class="btn btn-primary w-full" :disabled="loading">
            {{ loading ? t('dueFattori.verificaInCorso') : t('dueFattori.verifica') }}
        </button>
        <div class="collegamenti">
            <button type="button" class="link-btn" @click="cambiaModoCodice">
                {{ usaRecupero ? t('dueFattori.usaApp') : t('dueFattori.usaRecupero') }}
            </button>
            <button type="button" class="link-btn" @click="tornaAlLogin">← {{ t('dueFattori.tornaLogin') }}</button>
        </div>
      </form>

      <!-- VERIFICA IN DUE PASSAGGI: configurazione obbligata -->
      <div v-else-if="passo === 'configura'">
        <p class="istruzione">{{ t('dueFattori.obbligatoriaLogin') }}</p>
        <ConfiguraDueFattori
            ref="configura"
            :configurazione="configurazione"
            :in-corso="loading"
            :etichetta="t('dueFattori.attivaEdEntra')"
            @conferma="confermaConfigurazione"
        />
        <div class="collegamenti">
            <button type="button" class="link-btn" @click="tornaAlLogin">← {{ t('dueFattori.tornaLogin') }}</button>
        </div>
      </div>

      <!-- VERIFICA IN DUE PASSAGGI: codici di recupero, una volta sola -->
      <CodiciRecupero
        v-else-if="passo === 'codici'"
        :codici="codiciRecupero"
        :utente="loginForm.username"
        @continua="entraDopoConfigurazione"
      />

      <div class="footer-info">
        v{{ appVersion }}
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, nextTick } from 'vue';
import { useRouter } from 'vue-router';
import { useAuthStore } from '../stores/auth';
import authService, {
    type ConfigurazioneDueFattori, type LoginResponse, type SecondoFattore,
} from '../services/auth';
import ConfiguraDueFattori from '../components/auth/ConfiguraDueFattori.vue';
import CodiciRecupero from '../components/auth/CodiciRecupero.vue';
import { useI18n } from 'vue-i18n';

const { t } = useI18n();

// State
const setupRequired = ref(false);
const loginError = ref('');
const loading = ref(false);
const appVersion = ref('3.10.10');
const realms = ref([{ realm: 'pam', comment: 'Linux PAM' }]);

const setupForm = ref({ username: '', email: '', password: '', full_name: '' });
const loginForm = ref({ username: '', password: '', realm: 'pam' });

const router = useRouter();
const authStore = useAuthStore();

onMounted(async () => {
    // Check auth, maybe redirect if already logged in?
    if (authStore.isAuthenticated) {
        router.push({ name: 'dashboard' });
        return;
    }

  try {
      const cfg = await authService.getConfig();
      setupRequired.value = !!cfg.data?.setup_required;
      if (Array.isArray(cfg.data?.realms) && cfg.data.realms.length > 0) {
          realms.value = cfg.data.realms;
          const pam = realms.value.find(r => r.realm === 'pam');
          loginForm.value.realm = pam ? pam.realm : (realms.value[0]?.realm || 'pam');
      }
  } catch (e) {
      console.warn("Could not fetch auth config", e);
  }
  
  // Fetch version
  try {
      const res = await fetch('/api/health');
      if (res.ok) {
          const data = await res.json();
          if (data.version) appVersion.value = data.version;
      }
  } catch (e) {
      console.warn("Could not fetch version", e);
  }
});

// Verifica in due passaggi (3.44.0): dopo la password può servire un codice
// (passo «codice») o la configurazione obbligata («configura», poi «codici»).
type Passo = 'credenziali' | 'codice' | 'configura' | 'codici';
const passo = ref<Passo>('credenziali');
const sfida = ref('');
const codice = ref('');
const usaRecupero = ref(false);
const configurazione = ref<ConfigurazioneDueFattori | null>(null);
const codiciRecupero = ref<string[]>([]);
const campoCodice = ref<HTMLInputElement | null>(null);
const configura = ref<InstanceType<typeof ConfiguraDueFattori> | null>(null);
let gettoniInAttesa: LoginResponse | null = null;

const vaiAvanti = async (esito: SecondoFattore | null) => {
    if (!esito) {
        router.push({ name: 'dashboard' });
        return;
    }
    sfida.value = esito.sfida;
    codice.value = '';
    usaRecupero.value = false;
    if (esito.secondo_fattore === 'codice') {
        passo.value = 'codice';
        await nextTick();
        campoCodice.value?.focus();
        return;
    }
    passo.value = 'configura';
    configurazione.value = null;
    configurazione.value = (await authService.loginConfigura(esito.sfida)).data;
};

const tornaAlLogin = () => {
    passo.value = 'credenziali';
    sfida.value = '';
    codice.value = '';
    configurazione.value = null;
    codiciRecupero.value = [];
    gettoniInAttesa = null;
    loginForm.value.password = '';
};

const cambiaModoCodice = async () => {
    usaRecupero.value = !usaRecupero.value;
    codice.value = '';
    await nextTick();
    campoCodice.value?.focus();
};

// Codice sbagliato: resta qui coi tentativi rimasti; sfida scaduta o esaurita
// (401 senza tentativi): si torna alla password.
const erroreSecondoPasso = (e: any) => {
    const dettaglio = e.response?.data?.detail || t('login.credenzialiNonValide');
    const rimasti = e.response?.headers?.['x-tentativi-rimasti'];
    if (rimasti) {
        loginError.value = `✕ ${dettaglio} · ${t('dueFattori.tentativiRimasti', { n: rimasti })}`;
        return;
    }
    if (e.response?.status === 401) tornaAlLogin();
    loginError.value = `✕ ${dettaglio}`;
};

const inviaCodice = async () => {
    loading.value = true;
    loginError.value = '';
    try {
        const r = await authService.loginCodice(sfida.value, codice.value.trim());
        await authStore.salvaGettoni(r.data);
        router.push({ name: 'dashboard' });
    } catch (e: any) {
        erroreSecondoPasso(e);
        codice.value = '';
        await nextTick();
        campoCodice.value?.focus();
    } finally {
        loading.value = false;
    }
};

const confermaConfigurazione = async (primoCodice: string) => {
    loading.value = true;
    loginError.value = '';
    try {
        const r = await authService.loginConfiguraConferma(sfida.value, primoCodice);
        gettoniInAttesa = r.data;
        codiciRecupero.value = r.data.codici_recupero;
        passo.value = 'codici';
    } catch (e: any) {
        erroreSecondoPasso(e);
        configura.value?.svuota();
    } finally {
        loading.value = false;
    }
};

const entraDopoConfigurazione = async () => {
    if (!gettoniInAttesa) return tornaAlLogin();
    await authStore.salvaGettoni(gettoniInAttesa);
    gettoniInAttesa = null;
    router.push({ name: 'dashboard' });
};

// Actions
const doLogin = async () => {
    loading.value = true;
    loginError.value = '';
    try {
        await vaiAvanti(await authStore.login(loginForm.value));
    } catch (e: any) {
        console.error(e);
        loginError.value = e.response?.data?.detail || t('login.credenzialiNonValide');
    } finally {
        loading.value = false;
    }
};

const doSetup = async () => {
    loading.value = true;
    loginError.value = '';
    try {
        await authService.setup(setupForm.value);
        // Auto-login con le credenziali appena create
        await vaiAvanti(await authStore.login({
            username: setupForm.value.username,
            password: setupForm.value.password,
            realm: 'pam',
        }));
        setupRequired.value = false;
    } catch (e: any) {
        console.error(e);
        loginError.value = e.response?.data?.detail || t('login.erroreSetup');
    } finally {
        loading.value = false;
    }
};
</script>

<style scoped>
.login-wrapper {
    display: flex;
    align-items: center;
    justify-content: center;
    min-height: 100vh;
    background-color: var(--color-bg-body);
    background-image: 
        radial-gradient(at 0% 0%, var(--color-info-dim) 0px, transparent 50%), 
        radial-gradient(at 100% 100%, var(--color-success-dim) 0px, transparent 50%);
}

.login-box {
    width: 100%;
    max-width: 400px;
    padding: 3rem 2.5rem;
    border-color: var(--color-border);
    background: var(--color-bg-element); /* surface color with opacity */
    backdrop-filter: blur(10px);
}

.brand-header {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 12px;
    margin-bottom: 0.5rem;
}

.logo-img {
    height: 48px;
    width: auto;
    border-radius: 4px;
}

.brand-header h1 {
    font-size: 1.5rem;
    margin: 0;
    color: var(--color-text-primary);
}

.subtitle {
    text-align: center;
    color: var(--color-text-secondary);
    margin-bottom: 2rem;
    font-size: 0.875rem;
}

.form-group {
    margin-bottom: 1.25rem;
}

.form-group label {
    display: block;
    margin-bottom: 0.5rem;
    font-size: 0.875rem;
    font-weight: 500;
    color: var(--color-text-secondary);
}

.footer-info {
    margin-top: 2rem;
    text-align: center;
    font-size: 0.75rem;
    color: var(--color-text-tertiary);
}

.alert {
    padding: 12px;
    border-radius: var(--radius-md);
    margin-bottom: 1.5rem;
    font-size: 0.875rem;
}
.istruzione {
    margin: 0 0 1rem;
    font-size: 0.875rem;
    color: var(--color-text-secondary);
}
.campo-codice {
    font-family: var(--font-mono);
    font-size: 1.25rem;
    letter-spacing: 0.2em;
    text-align: center;
}
.collegamenti {
    display: flex;
    justify-content: space-between;
    gap: 8px;
    margin-top: 1rem;
}
.link-btn {
    background: none;
    border: none;
    padding: 0;
    cursor: pointer;
    font-size: 0.875rem;
    color: var(--color-info-fg);
    text-decoration: underline;
}
.alert-danger {
    background: var(--color-danger-dim);
    color: var(--color-danger-fg);
    border: 1px solid var(--color-border);
}
</style>
