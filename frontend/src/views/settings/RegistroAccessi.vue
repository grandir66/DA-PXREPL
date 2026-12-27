<template>
 <div>
 <div class="card-header">
 <h3>{{ t('accessi.titolo') }}</h3>
 <button class="btn btn-secondary btn-sm" @click="carica" :disabled="carico">
 <Icon name="refresh" :size="14" /> {{ carico ? t('comune.aggiornoInCorso') : t('comune.aggiorna') }}
 </button>
 </div>
 <div class="card-body">
 <p class="text-secondary text-sm mb-2">{{ t('accessi.aiuto') }}</p>

 <form class="filtri" @submit.prevent="carica">
 <div class="form-group">
 <label for="acc-esito">{{ t('accessi.esito') }}</label>
 <select id="acc-esito" v-model="esito" class="form-input" @change="carica">
 <option value="">{{ t('comune.tutto') }}</option>
 <option value="riuscito">{{ t('accessi.riusciti') }}</option>
 <option value="fallito">{{ t('accessi.falliti') }}</option>
 </select>
 </div>
 <div class="form-group">
 <label for="acc-utente">{{ t('comune.utente') }}</label>
 <input id="acc-utente" v-model.trim="username" class="form-input" maxlength="150" autocomplete="off" :placeholder="t('accessi.valoreIntero')" />
 </div>
 <div class="form-group">
 <label for="acc-ip">{{ t('accessi.ip') }}</label>
 <input id="acc-ip" v-model.trim="ip" class="form-input" maxlength="45" autocomplete="off" :placeholder="t('accessi.valoreIntero')" />
 </div>
 <div class="form-group">
 <label for="acc-limite">{{ t('accessi.quanti') }}</label>
 <select id="acc-limite" v-model.number="limite" class="form-input" @change="carica">
 <option :value="200">200</option>
 <option :value="500">500</option>
 <option :value="2000">2000</option>
 </select>
 </div>
 <button type="submit" class="btn btn-primary btn-sm" :disabled="carico">{{ t('accessi.filtra') }}</button>
 </form>

 <p v-if="errore" class="text-danger" role="alert">✕ {{ t('accessi.erroreCarico') }}: {{ errore }}</p>
 <div v-else-if="!righe" class="loading-state">{{ t('comune.caricamento') }}</div>
 <EmptyState v-else-if="!righe.length" icon="lock" :title="t('accessi.vuoto')" />
 <template v-else>
 <p class="text-secondary text-sm mb-2">
 {{ righe.length >= limiteCaricato ? t('accessi.contoTetto', { n: righe.length }) : t('accessi.conto', { n: righe.length }) }}
 </p>
 <div class="table-container">
 <table class="data-table">
 <thead>
 <tr>
 <th>{{ t('accessi.quando') }}</th>
 <th>{{ t('accessi.esito') }}</th>
 <th>{{ t('comune.utente') }}</th>
 <th>{{ t('accessi.ip') }}</th>
 <th>{{ t('accessi.mac') }}</th>
 <th>{{ t('accessi.motivo') }}</th>
 <th>{{ t('accessi.programma') }}</th>
 </tr>
 </thead>
 <tbody>
 <tr v-for="r in righe" :key="r.id">
 <td class="text-sm font-mono whitespace-nowrap">{{ dataOra(r.quando, { dateStyle: 'short', timeStyle: 'medium' }) }}</td>
 <td>
 <StatusPill
 :tone="r.esito === 'riuscito' ? 'success' : 'danger'"
 :label="r.esito === 'riuscito' ? t('accessi.riuscito') : t('accessi.fallito')"
 />
 </td>
 <td>{{ r.username || '—' }}</td>
 <td class="font-mono text-sm">{{ r.ip || '—' }}</td>
 <td class="font-mono text-sm">{{ r.mac || '—' }}</td>
 <td class="text-sm">{{ motivo(r.motivo) }}</td>
 <td class="text-sm programma" :title="r.user_agent || ''">{{ r.user_agent || '—' }}</td>
 </tr>
 </tbody>
 </table>
 </div>
 </template>
 </div>
 </div>
</template>

<script setup lang="ts">
// Registro degli accessi, sola lettura. Il controllo vero sta sul server
// (`require_admin` in `routers/accessi.py`); qui la scheda non si mostra e basta.
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import authService, { type Accesso } from '../../services/auth'
import { errorMessage } from '../../stores/toast'
import { dataOra } from '../../utils/formato'
import EmptyState from '../../components/ui/EmptyState.vue'
import Icon from '../../components/ui/Icon.vue'
import StatusPill from '../../components/ui/StatusPill.vue'

const { t } = useI18n()

const righe = ref<Accesso[] | null>(null)
const carico = ref(false)
const errore = ref('')
const esito = ref<'' | 'riuscito' | 'fallito'>('')
const username = ref('')
const ip = ref('')
const limite = ref(200)
const limiteCaricato = ref(200)

let richiesta = 0
const carica = async () => {
 const mia = ++richiesta
 const quanti = limite.value
 carico.value = true
 try {
 const r = await authService.registroAccessi({
 esito: esito.value || undefined,
 username: username.value || undefined,
 ip: ip.value || undefined,
 limite: quanti,
 })
 if (mia !== richiesta) return
 righe.value = r.data
 limiteCaricato.value = quanti
 errore.value = ''
 } catch (e) {
 if (mia === richiesta) errore.value = errorMessage(e)
 } finally {
 if (mia === richiesta) carico.value = false
 }
}

// Il backend scrive il motivo con frasi fisse, in parte in inglese: quelle note
// si dicono nella lingua dell'interfaccia, le altre si mostrano come sono.
const motivo = (m: string | null): string => {
 if (!m) return '—'
 if (m.startsWith('Method: ')) return t('accessi.mMetodo', { metodo: m.slice(8) })
 if (m.startsWith('Invalid password')) return t('accessi.mPassword')
 if (m.startsWith('User not found')) return t('accessi.mUtente')
 if (m.startsWith('Proxmox auth failed')) return t('accessi.mProxmox')
 if (m.startsWith('Codice non valido')) return t('accessi.mCodice')
 return m
}

onMounted(carica)
</script>

<style scoped>
.filtri { display: flex; flex-wrap: wrap; gap: 12px; align-items: flex-end; margin-bottom: 16px; }
.filtri .form-group { margin: 0; min-width: 150px; }
.programma { max-width: 260px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.loading-state { padding: 20px; text-align: center; color: var(--text-secondary); }
</style>
