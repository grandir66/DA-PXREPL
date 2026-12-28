<template>
  <div class="fb">
    <!-- Stato e impostazioni -->
    <section class="card fb-blocco">
      <header class="fb-testa">
        <h3>{{ t('fallbck.titolo') }}</h3>
        <StatusPill :label="t('fallbck.alpha')" tone="warning" :dot="false" />
        <span class="fb-muted">{{ t('fallbck.nota') }}</span>
        <span class="fb-spazio" />
        <button class="btn btn-secondary btn-sm" :disabled="carico" @click="carica"><Icon name="refresh" :size="14" /> {{ t('comune.aggiorna') }}</button>
      </header>
      <div v-if="stato" class="fb-riga">
        <StatusPill v-if="!stato.accesa" :label="t('fallbck.spenta')" tone="neutral" icon="power" :dot="false" />
        <StatusPill v-else-if="stato.raggiungibile" :label="t('fallbck.raggiungibile', { v: stato.versione || '?' })" tone="success" icon="check" :dot="false" />
        <StatusPill v-else :label="t('fallbck.nonRisponde')" tone="danger" icon="alert-triangle" :dot="false" />
        <span v-if="stato.errore" class="fb-muted">{{ stato.errore }}</span>
        <span class="fb-spazio" />
        <template v-if="auth.isAdmin">
          <button class="btn btn-secondary btn-sm" @click="impVisibile = true"><Icon name="settings" :size="14" /> {{ t('fallbck.impostazioni') }}</button>
          <button class="btn btn-sm" :class="stato.accesa ? 'btn-secondary' : 'btn-primary'" :disabled="!!occupato" @click="accendi(!stato.accesa)">
            <Icon name="power" :size="14" /> {{ stato.accesa ? t('fallbck.spegni') : t('fallbck.accendi') }}
          </button>
        </template>
      </div>
    </section>

    <template v-if="stato?.accesa && stato.raggiungibile">
      <!-- Agenti -->
      <section class="card fb-blocco">
        <header class="fb-testa">
          <h3>{{ t('fallbck.agenti') }}</h3>
          <span class="fb-muted">{{ t('fallbck.agentiNota') }}</span>
          <span class="fb-spazio" />
          <button v-if="auth.isAdmin" class="btn btn-primary btn-sm" @click="apriGettone"><Icon name="plus" :size="14" /> {{ t('fallbck.registraAgente') }}</button>
        </header>
        <div v-if="!agenti.length" class="empty-state-cell">{{ t('fallbck.nessunAgente') }}</div>
        <table v-else class="data-table">
          <thead><tr><th>{{ t('fallbck.agente') }}</th><th>{{ t('comune.stato') }}</th><th>{{ t('fallbck.sistema') }}</th><th>{{ t('fallbck.versione') }}</th><th>{{ t('fallbck.ultimoBattito') }}</th></tr></thead>
          <tbody>
            <tr v-for="a in agenti" :key="a.id">
              <td><strong>{{ a.nome || a.id }}</strong></td>
              <td><StatusPill :label="a.stato || '—'" :tone="a.stato === 'online' ? 'success' : 'warning'" :dot="false" /></td>
              <td>{{ a.sistema || '—' }}</td>
              <td>{{ a.versione || '—' }}</td>
              <td>{{ dataOra(a.ultimo_battito) }}</td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- Job -->
      <section class="card fb-blocco">
        <header class="fb-testa">
          <h3>{{ t('fallbck.job') }}</h3>
          <span class="fb-muted">{{ t('fallbck.jobNota') }}</span>
          <span class="fb-spazio" />
          <button v-if="auth.isAdmin" class="btn btn-primary btn-sm" :disabled="!agenti.length || !destinazioni.length" @click="apriJob"><Icon name="plus" :size="14" /> {{ t('fallbck.nuovoJob') }}</button>
        </header>
        <div v-if="!job.length" class="empty-state-cell">{{ t('fallbck.nessunJob') }}</div>
        <table v-else class="data-table">
          <thead><tr><th>{{ t('fallbck.job') }}</th><th>{{ t('fallbck.cosa') }}</th><th>{{ t('fallbck.agente') }}</th><th>{{ t('fallbck.orario') }}</th><th>{{ t('fallbck.ultimaCorsa') }}</th><th></th></tr></thead>
          <tbody>
            <tr v-for="j in job" :key="j.id">
              <td>
                <strong>{{ j.nome }}</strong>
                <StatusPill v-if="!j.acceso" class="fb-pill" :label="t('fallbck.sospeso')" tone="neutral" icon="power" :dot="false" />
                <StatusPill v-else-if="j.in_ritardo" class="fb-pill" :label="t('fallbck.inRitardo')" tone="danger" icon="alert-triangle" :dot="false" />
              </td>
              <td>{{ descriviJob(j) }}</td>
              <td>{{ nomeAgente(j.agente_id) }}</td>
              <td>{{ j.orario || t('fallbck.soloAMano') }}</td>
              <td>
                <template v-if="ultima(j.id)">
                  <StatusPill :label="ultima(j.id)!.stato" :tone="tono(ultima(j.id)!.stato)" :dot="false" />
                  <span class="fb-muted"> {{ dataOra(ultima(j.id)!.inizio) }}</span>
                </template>
                <span v-else class="fb-muted">—</span>
              </td>
              <td class="fb-azioni">
                <button v-if="auth.isOperator" class="btn btn-secondary btn-sm" :disabled="occupato === j.id" @click="esegui(j)"><Icon name="play" :size="14" /> {{ t('fallbck.eseguiOra') }}</button>
                <button v-if="auth.isAdmin" class="btn btn-secondary btn-sm" :disabled="occupato === j.id" @click="sospendi(j)"><Icon name="power" :size="14" /> {{ j.acceso ? t('fallbck.sospendi') : t('fallbck.riprendi') }}</button>
                <button v-if="auth.isAdmin" class="btn btn-secondary btn-sm" @click="apriModifica(j)">{{ t('fallbck.modifica') }}</button>
                <button v-if="auth.isAdmin" class="btn btn-secondary btn-sm" @click="elimina(j)"><Icon name="trash" :size="14" /></button>
              </td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- Corse -->
      <section class="card fb-blocco">
        <header class="fb-testa">
          <h3>{{ t('fallbck.corse') }}</h3>
          <span class="fb-muted">{{ t('fallbck.corseNota') }}</span>
        </header>
        <div v-if="!corse.length" class="empty-state-cell">{{ t('fallbck.nessunaCorsa') }}</div>
        <table v-else class="data-table">
          <thead><tr><th>{{ t('fallbck.inizio') }}</th><th>{{ t('fallbck.job') }}</th><th>{{ t('fallbck.agente') }}</th><th>{{ t('comune.stato') }}</th><th>{{ t('fallbck.durata') }}</th><th>{{ t('fallbck.inviati') }}</th><th></th></tr></thead>
          <tbody>
            <tr v-for="c in corse.slice(0, 50)" :key="c.id">
              <td>{{ dataOra(c.inizio) }}</td>
              <td>{{ c.job || '—' }}</td>
              <td>{{ c.agente || '—' }}</td>
              <td><StatusPill :label="c.stato" :tone="tono(c.stato)" :dot="false" /><div v-if="c.errore" class="fb-muted fb-errore">{{ c.errore }}</div></td>
              <td>{{ c.durata_s != null ? t('fallbck.secondi', { s: c.durata_s }) : '—' }}</td>
              <td>{{ mb(c.inviati) }}</td>
              <td class="fb-azioni"><button class="btn btn-secondary btn-sm" @click="apriCorsa(c)">{{ t('fallbck.dettaglio') }}</button></td>
            </tr>
          </tbody>
        </table>
      </section>
    </template>

    <!-- Impostazioni -->
    <ModalDialog v-model:visible="impVisibile" :title="t('fallbck.impostazioni')" width="560px">
      <div class="form-group">
        <label>{{ t('fallbck.urlApi') }}</label>
        <input v-model="imp.url" class="form-input" placeholder="http://127.0.0.1:8080" />
        <small class="fb-muted">{{ t('fallbck.urlApiNota') }}</small>
      </div>
      <div class="form-group">
        <label>{{ t('fallbck.urlAgenti') }}</label>
        <input v-model="imp.url_agenti" class="form-input" placeholder="https://192.168.50.199:8443" />
        <small class="fb-muted">{{ t('fallbck.urlAgentiNota') }}</small>
      </div>
      <div class="form-group">
        <label>{{ t('fallbck.chiaveApi') }}</label>
        <input v-model="imp.chiave" type="password" class="form-input" autocomplete="off" :placeholder="stato?.ha_chiave ? t('fallbck.chiaveImpostata') : t('fallbck.chiaveNessuna')" />
      </div>
      <template #footer>
        <button class="btn btn-secondary" @click="impVisibile = false">{{ t('comune.annulla') }}</button>
        <button class="btn btn-primary" :disabled="!!occupato" @click="salvaImp">{{ t('comune.salva') }}</button>
      </template>
    </ModalDialog>

    <!-- Registrazione di un agente -->
    <ModalDialog v-model:visible="gettoneVisibile" :title="t('fallbck.registraAgente')" width="720px">
      <template v-if="!gettone">
        <p class="fb-muted">{{ t('fallbck.registraNota') }}</p>
        <div class="form-group">
          <label>{{ t('fallbck.nomeAgente') }}</label>
          <input v-model="nomeAgenteNuovo" class="form-input" placeholder="gestionale" />
        </div>
      </template>
      <template v-else>
        <p>{{ t('fallbck.gettoneUnaVolta', { scade: dataOra(gettone.scade) }) }}</p>
        <label>{{ t('fallbck.linux') }}</label>
        <pre class="fb-comando">{{ comandoLinux }}</pre>
        <label>{{ t('fallbck.windows') }}</label>
        <pre class="fb-comando">{{ comandoWindows }}</pre>
        <p class="fb-muted">{{ t('fallbck.caNota') }}</p>
        <button v-if="stato?.ha_ca" class="btn btn-secondary btn-sm" @click="scaricaCa"><Icon name="download" :size="14" /> {{ t('fallbck.scaricaCa') }}</button>
      </template>
      <template #footer>
        <button class="btn btn-secondary" @click="gettoneVisibile = false">{{ t('comune.chiudi') }}</button>
        <button v-if="!gettone" class="btn btn-primary" :disabled="!nomeAgenteNuovo || !!occupato" @click="creaGettone">{{ t('fallbck.creaGettone') }}</button>
      </template>
    </ModalDialog>

    <!-- Nuovo job -->
    <ModalDialog v-model:visible="jobVisibile" :title="t('fallbck.nuovoJob')" width="620px">
      <div class="form-group">
        <label>{{ t('fallbck.tipo') }}</label>
        <select v-model="nj.genere" class="form-input">
          <option value="mssql">SQL Server</option>
          <option value="postgres">PostgreSQL</option>
          <option value="mysql">MySQL / MariaDB</option>
          <option value="docker">{{ t('fallbck.hostDocker') }}</option>
        </select>
      </div>
      <div class="form-group"><label>{{ t('fallbck.nomeJob') }}</label><input v-model="nj.nome" class="form-input" /></div>
      <div class="form-group">
        <label>{{ t('fallbck.agente') }}</label>
        <select v-model="nj.agente_id" class="form-input"><option v-for="a in agenti" :key="a.id" :value="a.id">{{ a.nome || a.id }}</option></select>
      </div>
      <div class="form-group">
        <label>{{ t('fallbck.destinazione') }}</label>
        <select v-model="nj.target_id" class="form-input"><option v-for="d in destinazioni" :key="d.id" :value="d.id">{{ d.nome }} · {{ d.datastore }}/{{ d.namespace }}</option></select>
      </div>
      <template v-if="nj.genere !== 'docker'">
        <div class="form-group"><label>{{ t('fallbck.host') }}</label><input v-model="nj.host" class="form-input" placeholder="localhost" /></div>
        <div class="form-group"><label>{{ t('fallbck.profilo') }}</label><input v-model="nj.profilo" class="form-input" /><small class="fb-muted">{{ t('fallbck.profiloNota') }}</small></div>
        <div class="form-group"><label>{{ t('fallbck.database') }}</label><input v-model="nj.database" class="form-input" :placeholder="t('fallbck.databaseTutti')" /></div>
        <p v-if="nj.genere === 'mssql'" class="fb-muted">{{ t('fallbck.copyOnlyNota') }}</p>
      </template>
      <template v-else>
        <div class="form-group"><label>{{ t('fallbck.cartelle') }}</label><input v-model="nj.cartelle" class="form-input" placeholder="/srv/app, /opt/stack" /></div>
        <div class="form-group"><label>{{ t('fallbck.escludi') }}</label><input v-model="nj.escludi" class="form-input" /></div>
      </template>
      <div class="form-group"><label>{{ t('fallbck.orarioCron') }}</label><input v-model="nj.orario" class="form-input" placeholder="30 1 * * *" /><small class="fb-muted">{{ t('fallbck.orarioNota') }}</small></div>
      <template #footer>
        <button class="btn btn-secondary" @click="jobVisibile = false">{{ t('comune.annulla') }}</button>
        <button class="btn btn-primary" :disabled="!nj.nome || !nj.agente_id || !nj.target_id || !!occupato" @click="creaJob">{{ t('comune.salva') }}</button>
      </template>
    </ModalDialog>

    <!-- Modifica di un job -->
    <ModalDialog v-model:visible="modVisibile" :title="t('fallbck.modificaJob')" width="620px">
      <div class="form-group"><label>{{ t('fallbck.nomeJob') }}</label><input v-model="mj.nome" class="form-input" /></div>
      <div v-if="mj.tipo === 'database'" class="form-group"><label>{{ t('fallbck.database') }}</label><input v-model="mj.database" class="form-input" :placeholder="t('fallbck.databaseTutti')" /></div>
      <template v-if="mj.tipo === 'docker'">
        <div class="form-group"><label>{{ t('fallbck.cartelle') }}</label><input v-model="mj.cartelle" class="form-input" /></div>
        <div class="form-group"><label>{{ t('fallbck.escludi') }}</label><input v-model="mj.escludi" class="form-input" /></div>
      </template>
      <div class="form-group"><label>{{ t('fallbck.orarioCron') }}</label><input v-model="mj.orario" class="form-input" /><small class="fb-muted">{{ t('fallbck.orarioNota') }}</small></div>
      <p class="fb-muted">{{ t('fallbck.modificaNota') }}</p>
      <template #footer>
        <button class="btn btn-secondary" @click="modVisibile = false">{{ t('comune.annulla') }}</button>
        <button class="btn btn-primary" :disabled="!mj.nome || !!occupato" @click="salvaModifica">{{ t('comune.salva') }}</button>
      </template>
    </ModalDialog>

    <!-- Dettaglio di una corsa -->
    <ModalDialog v-model:visible="corsaVisibile" :title="t('fallbck.dettaglio')" width="820px">
      <template v-if="corsaScelta">
        <p><strong>{{ corsaScelta.job }}</strong> · {{ corsaScelta.agente }} · {{ dataOra(corsaScelta.inizio) }} · {{ corsaScelta.stato }}</p>
        <p v-if="corsaScelta.snapshot" class="fb-mono">{{ corsaScelta.snapshot }}</p>
        <p v-if="corsaScelta.errore" class="fb-errore">{{ corsaScelta.errore }}</p>
        <table v-if="corsaScelta.insiemi?.length" class="data-table">
          <thead><tr><th>{{ t('fallbck.database') }}</th><th>{{ t('fallbck.tipo') }}</th><th>{{ t('fallbck.motivo') }}</th></tr></thead>
          <tbody><tr v-for="(s, i) in corsaScelta.insiemi" :key="i"><td>{{ s.database }}</td><td>{{ s.tipo }}</td><td>{{ s.motivo || '—' }}</td></tr></tbody>
        </table>
        <table v-if="corsaScelta.file?.length" class="data-table fb-sopra">
          <thead><tr><th>{{ t('fallbck.file') }}</th><th>{{ t('fallbck.dimensione') }}</th></tr></thead>
          <tbody><tr v-for="f in corsaScelta.file" :key="f.percorso"><td class="fb-mono">{{ f.percorso }}</td><td>{{ mb(f.byte) }}</td></tr></tbody>
        </table>
        <template v-if="corsaScelta.ripristino?.length">
          <template v-if="corsaScelta.ripristino_prova?.length">
            <label class="fb-sopra">{{ t('fallbck.ripristinoProva') }}</label>
            <pre class="fb-comando">{{ corsaScelta.ripristino_prova.join('\n') }}</pre>
          </template>
          <label class="fb-sopra">{{ t('fallbck.comeRipristinare') }}</label>
          <p class="fb-errore"><Icon name="alert-triangle" :size="14" /> {{ t('fallbck.ripristinoAttenzione') }}</p>
          <pre class="fb-comando">{{ corsaScelta.ripristino.join('\n') }}</pre>
        </template>
      </template>
      <template #footer><button class="btn btn-secondary" @click="corsaVisibile = false">{{ t('comune.chiudi') }}</button></template>
    </ModalDialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Icon from '../ui/Icon.vue'
import StatusPill from '../ui/StatusPill.vue'
import ModalDialog from '../ModalDialog.vue'
import fb, { type FallbckAgente, type FallbckCorsa, type FallbckDestinazione, type FallbckJob, type FallbckStato } from '../../services/fallbck'
import { useAuthStore } from '../../stores/auth'
import { confirmDangerous } from '../../stores/confirm'
import { useToast, errorMessage } from '../../stores/toast'
import { dataOra } from '../../utils/formato'

const { t } = useI18n()
const toast = useToast()
const auth = useAuthStore()

const stato = ref<FallbckStato | null>(null)
const agenti = ref<FallbckAgente[]>([])
const destinazioni = ref<FallbckDestinazione[]>([])
const job = ref<FallbckJob[]>([])
const corse = ref<FallbckCorsa[]>([])
const carico = ref(false)
const occupato = ref('')

const impVisibile = ref(false)
const imp = reactive({ url: '', url_agenti: '', chiave: '' })
const gettoneVisibile = ref(false)
const nomeAgenteNuovo = ref('')
const gettone = ref<{ gettone: string; scade: string | null } | null>(null)
const jobVisibile = ref(false)
const nj = reactive({ genere: 'mssql', nome: '', agente_id: '', target_id: '', host: 'localhost', profilo: '', database: '', cartelle: '', escludi: '', orario: '' })
const modVisibile = ref(false)
const mj = reactive({ id: '', tipo: '', nome: '', database: '', cartelle: '', escludi: '', orario: '' })
const corsaVisibile = ref(false)
const corsaScelta = ref<FallbckCorsa | null>(null)

const tono = (s: string) => {
  const v = (s || '').toLowerCase()
  if (v === 'completed' || v === 'success') return 'success'
  if (['running', 'pending', 'queued', 'scheduled'].includes(v)) return 'info'
  return 'danger'
}
const mb = (b: number | null | undefined) => (b == null ? '—' : `${(b / 1048576).toLocaleString('it-IT', { maximumFractionDigits: 0 })} MB`)
const nomeAgente = (id: string) => agenti.value.find(a => a.id === id)?.nome || id
const ultima = (jobId: string) => corse.value.find(c => c.job_id === jobId) || null
const lista = (s: string) => s.split(',').map(x => x.trim()).filter(Boolean)
const descriviJob = (j: FallbckJob) =>
  j.tipo === 'docker' ? t('fallbck.hostDocker')
    : `${j.motore || ''} · ${j.host || ''}${j.database.length ? ' · ' + j.database.join(', ') : ''}`

const comandoLinux = computed(() => gettone.value
  ? `apt install ./fallbck_agent_Linux_amd64.deb\nfallbck-agent enroll --server ${stato.value?.url_agenti || '<indirizzo>'} --ca-cert /etc/fallbck/fallbck-ca.crt --token ${gettone.value.gettone}\nsystemctl enable --now fallbck-agent`
  : '')
const comandoWindows = computed(() => gettone.value
  ? `msiexec /i fallbck-agent_Windows_x86_64.msi /qn\n"C:\\Program Files\\FallBCK\\fallbck-agent.exe" enroll --server ${stato.value?.url_agenti || '<indirizzo>'} --ca-cert C:\\ProgramData\\fallbck\\fallbck-ca.crt --token ${gettone.value.gettone}`
  : '')

async function carica() {
  carico.value = true
  try {
    stato.value = await fb.stato()
    imp.url = stato.value.url
    imp.url_agenti = stato.value.url_agenti
    if (stato.value.accesa && stato.value.raggiungibile) {
      const [a, d, j, c] = await Promise.all([fb.agenti(), fb.destinazioni(), fb.job(), fb.corse(200)])
      agenti.value = a; destinazioni.value = d; job.value = j; corse.value = c
    }
  } catch (e) {
    toast.error(errorMessage(e))
  } finally {
    carico.value = false
  }
}

async function accendi(acceso: boolean) {
  occupato.value = 'stato'
  try { stato.value = await fb.impostazioni({ accesa: acceso }); await carica() } catch (e) { toast.error(errorMessage(e)) } finally { occupato.value = '' }
}

async function salvaImp() {
  occupato.value = 'imp'
  try {
    await fb.impostazioni({ url: imp.url, url_agenti: imp.url_agenti, ...(imp.chiave ? { chiave: imp.chiave } : {}) })
    imp.chiave = ''
    impVisibile.value = false
    await carica()
  } catch (e) { toast.error(errorMessage(e)) } finally { occupato.value = '' }
}

function apriGettone() { gettone.value = null; nomeAgenteNuovo.value = ''; gettoneVisibile.value = true }
async function creaGettone() {
  occupato.value = 'gettone'
  try { gettone.value = await fb.gettone(nomeAgenteNuovo.value) } catch (e) { toast.error(errorMessage(e)) } finally { occupato.value = '' }
}
async function scaricaCa() {
  try {
    const testo = await fb.ca()
    const a = document.createElement('a')
    a.href = URL.createObjectURL(new Blob([testo], { type: 'application/x-x509-ca-cert' }))
    a.download = 'fallbck-ca.crt'
    a.click()
    URL.revokeObjectURL(a.href)
  } catch (e) { toast.error(errorMessage(e)) }
}

function apriJob() {
  Object.assign(nj, { genere: 'mssql', nome: '', agente_id: agenti.value[0]?.id || '', target_id: destinazioni.value[0]?.id || '', host: 'localhost', profilo: '', database: '', cartelle: '', escludi: '', orario: '' })
  jobVisibile.value = true
}
async function creaJob() {
  occupato.value = 'job'
  try {
    const comune = { nome: nj.nome, agente_id: nj.agente_id, target_id: nj.target_id, orario: nj.orario }
    await fb.creaJob(nj.genere === 'docker'
      ? { ...comune, tipo: 'docker', cartelle: lista(nj.cartelle), escludi: lista(nj.escludi) }
      : { ...comune, tipo: 'database', motore: nj.genere, host: nj.host, profilo: nj.profilo, database: lista(nj.database), copy_only: true })
    jobVisibile.value = false
    toast.success(t('fallbck.jobCreato'))
    await carica()
  } catch (e) { toast.error(errorMessage(e)) } finally { occupato.value = '' }
}

async function esegui(j: FallbckJob) {
  occupato.value = j.id
  try { await fb.esegui(j.id); toast.success(t('fallbck.avviato', { n: j.nome })); await carica() } catch (e) { toast.error(errorMessage(e)) } finally { occupato.value = '' }
}

function apriModifica(j: FallbckJob) {
  Object.assign(mj, { id: j.id, tipo: j.tipo, nome: j.nome, database: j.database.join(', '), cartelle: j.cartelle.join(', '), escludi: j.escludi.join(', '), orario: j.orario })
  modVisibile.value = true
}
async function salvaModifica() {
  occupato.value = mj.id
  try {
    await fb.modificaJob(mj.id, {
      nome: mj.nome, orario: mj.orario,
      ...(mj.tipo === 'database' ? { database: lista(mj.database) } : {}),
      ...(mj.tipo === 'docker' ? { cartelle: lista(mj.cartelle), escludi: lista(mj.escludi) } : {}),
    })
    modVisibile.value = false
    toast.success(t('fallbck.jobModificato'))
    await carica()
  } catch (e) { toast.error(errorMessage(e)) } finally { occupato.value = '' }
}
async function sospendi(j: FallbckJob) {
  occupato.value = j.id
  try { await fb.modificaJob(j.id, { acceso: !j.acceso }); await carica() } catch (e) { toast.error(errorMessage(e)) } finally { occupato.value = '' }
}

async function elimina(j: FallbckJob) {
  if (!(await confirmDangerous(t('fallbck.eliminaTitolo'), t('fallbck.eliminaTesto', { n: j.nome })))) return
  try { await fb.eliminaJob(j.id); await carica() } catch (e) { toast.error(errorMessage(e)) }
}

async function apriCorsa(c: FallbckCorsa) {
  corsaScelta.value = c
  corsaVisibile.value = true
  try { corsaScelta.value = await fb.corsa(c.id) } catch (e) { toast.error(errorMessage(e)) }
}

onMounted(carica)
</script>

<style scoped>
.fb-blocco { margin-bottom: var(--space-5); }
.fb-testa { display: flex; align-items: baseline; gap: var(--space-3); flex-wrap: wrap; margin-bottom: var(--space-3); }
.fb-testa h3 { margin: 0; }
.fb-riga { display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; }
.fb-spazio { flex: 1; }
.fb-muted { color: var(--color-text-muted); font-size: var(--font-size-sm); }
.fb-mono { font-family: var(--font-mono, monospace); font-size: var(--font-size-sm); word-break: break-all; }
.fb-errore { color: var(--color-danger); font-size: var(--font-size-sm); }
.fb-azioni { white-space: nowrap; text-align: right; }
.fb-azioni .btn + .btn { margin-left: var(--space-2); }
.fb-comando { font-family: var(--font-mono, monospace); font-size: var(--font-size-sm); background: var(--color-bg-subtle, #f4f4f4); padding: var(--space-2); white-space: pre-wrap; word-break: break-all; }
.fb-pill { margin-left: var(--space-2); }
.fb-sopra { margin-top: var(--space-3); display: block; }
</style>
