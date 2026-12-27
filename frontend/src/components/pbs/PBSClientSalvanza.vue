<template>
  <div class="cs">
    <AdminGate>
      <!-- Installer -->
      <section class="card cs-blocco">
        <header class="cs-testa">
          <h3>{{ t('clientSalvanza.installer') }}</h3>
          <span class="cs-muted">{{ t('clientSalvanza.installerNota') }}</span>
          <span class="cs-spazio" />
          <button class="btn btn-secondary btn-sm" :disabled="carico" @click="carica"><Icon name="refresh" :size="14" /> {{ t('comune.aggiorna') }}</button>
        </header>
        <div class="cs-riga">
          <StatusPill v-if="inst" :label="inst.pronta ? t('clientSalvanza.pronto', { v: inst.versione_scelta }) : t('clientSalvanza.nonPronto')"
                      :tone="inst.pronta ? 'success' : 'warning'" :icon="inst.pronta ? 'check' : 'alert-triangle'" :dot="false" />
          <select v-if="inst && inst.versioni.length > 1" v-model="versioneScelta" class="form-input cs-stretto" @change="scegli">
            <option v-for="v in inst.versioni" :key="v.versione" :value="v.versione">{{ v.versione }}</option>
          </select>
          <span class="cs-spazio" />
          <input v-model="versioneNuova" class="form-input cs-stretto" placeholder="2.1.0" />
          <button class="btn btn-primary btn-sm" :disabled="!!occupato || !versioneNuova" @click="scarica">
            <Icon name="download" :size="14" /> {{ occupato === 'scarico' ? t('clientSalvanza.scaricoInCorso') : t('clientSalvanza.scaricaVersione') }}
          </button>
          <button class="btn btn-secondary btn-sm" :disabled="!!occupato" @click="manoVisibile = true">{{ t('clientSalvanza.caricaAMano') }}</button>
        </div>
        <table v-if="inst && inst.versioni.length" class="data-table cs-tabella">
          <thead><tr><th>{{ t('clientSalvanza.versione') }}</th><th>{{ t('clientSalvanza.impronta') }}</th></tr></thead>
          <tbody>
            <tr v-for="v in inst.versioni" :key="v.versione">
              <td><strong>{{ v.versione }}</strong><span v-if="v.versione === inst.versione_scelta" class="cs-muted"> · {{ t('clientSalvanza.inUso') }}</span></td>
              <td class="cs-mono">{{ v.impronta }}</td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- Clienti -->
      <section class="card cs-blocco">
        <header class="cs-testa">
          <h3>{{ t('clientSalvanza.clienti') }}</h3>
          <span class="cs-muted">{{ t('clientSalvanza.clientiNota') }}</span>
          <span class="cs-spazio" />
          <button v-if="!carico && !clienti.length" class="btn btn-primary btn-sm" @click="apriNuovoCliente"><Icon name="settings" :size="14" /> {{ t('clientSalvanza.nuovoCliente') }}</button>
        </header>
        <div v-if="!carico && !clienti.length" class="empty-state-cell">{{ t('clientSalvanza.nessunCliente') }}</div>
        <article v-for="c in clienti" :key="c.id" class="cs-cliente">
          <div class="cs-riga">
            <strong>{{ c.node_name }} / {{ c.datastore }}</strong>
            <span class="cs-muted">{{ t('clientSalvanza.namespaceUtente', { ns: c.namespace, utente: c.utente_pbs }) }}</span>
            <span class="cs-spazio" />
            <button class="btn btn-secondary btn-sm" @click="scaricaChiave(c)"><Icon name="key" :size="14" /> {{ t('clientSalvanza.scaricaChiave') }}</button>
            <button class="btn btn-primary btn-sm" :disabled="!inst?.pronta || !!occupato" @click="apriNuovoPC(c)"><Icon name="plus" :size="14" /> {{ t('clientSalvanza.nuovoPC') }}</button>
          </div>
          <div class="cs-muted cs-piccolo">
            {{ t('clientSalvanza.chiaveImpronta', { f: c.chiave_impronta || '—' }) }} ·
            {{ t('clientSalvanza.cosaSalva', { cartelle: c.cartelle.join(', '), orario: c.orario }) }}
          </div>
          <p v-if="c.lettura.motivo" class="cs-avviso">
            ▲ {{ t(`clientSalvanza.lettura.${c.lettura.motivo}`) }}
            <template v-if="c.lettura.quando">{{ t('clientSalvanza.lettura.ultima', { quando: dataOra(c.lettura.quando) }) }}</template>
          </p>
          <p v-else-if="daGuardare(c).length" class="cs-avviso">
            ✕ {{ t('clientSalvanza.daGuardare', { pc: daGuardare(c).map(p => p.nome).join(', ') }) }}
          </p>
          <div class="cs-riga cs-piccolo">
            <span>{{ t('clientSalvanza.fermoDopo', { n: c.giorni_fermo }) }} · {{ t('clientSalvanza.conservazione') }}:
              <strong>{{ testoConservazione(c.conservazione) || t('clientSalvanza.nonDecisa') }}</strong></span>
            <button class="btn btn-secondary btn-sm" @click="apriControllo(c)"><Icon name="settings" :size="14" /> {{ t('comune.modifica') }}</button>
          </div>
          <div class="cs-muted cs-piccolo">
            <template v-if="c.lettura.motivo === 'mai_letto'">{{ t('clientSalvanza.pruneNonLetto') }}</template>
            <template v-else-if="!c.prune_pbs.length">{{ t('clientSalvanza.pruneNessuno') }}</template>
            <div v-for="j in c.prune_pbs" :key="j.job_id">
              {{ t('clientSalvanza.pruneJob', { job: j.job_id, tiene: testoConservazione(j.tiene) || t('clientSalvanza.tuttiBackup') }) }}
              <strong v-if="j.uguale === true">✓ {{ t('clientSalvanza.pruneUguale') }}</strong>
              <strong v-else-if="j.uguale === false">▲ {{ t('clientSalvanza.pruneDiverso') }}</strong>
            </div>
          </div>
          <table class="data-table cs-tabella">
            <thead><tr><th>{{ t('clientSalvanza.pc') }}</th><th>{{ t('clientSalvanza.ultimoBackup') }}</th><th>{{ t('clientSalvanza.installazione') }}</th><th>{{ t('clientSalvanza.gettone') }}</th><th>{{ t('clientSalvanza.ultimoPacchetto') }}</th><th></th></tr></thead>
            <tbody>
              <tr v-for="p in c.pc" :key="p.id">
                <td><strong>{{ p.nome }}</strong> <span class="cs-muted">{{ nomeSistema(p.sistema || 'windows') }}</span></td>
                <td>
                  <StatusPill v-bind="segnoBackup(p.backup)" :dot="false" />
                  <div v-if="p.backup.ultimo" class="cs-piccolo">{{ dataOra(p.backup.ultimo) }}<template v-if="p.backup.con_avvisi"> · ▲ {{ t('clientSalvanza.conAvvisi') }}</template></div>
                  <div v-if="p.backup.visto_dal" class="cs-muted">{{ t('clientSalvanza.vistoDal', { quando: dataOra(p.backup.visto_dal) }) }}</div>
                  <div v-if="p.backup.in_corso" class="cs-muted">● {{ t('clientSalvanza.inCorso') }}</div>
                  <div v-if="p.backup.ultimo_errore" class="cs-muted">✕ {{ t('clientSalvanza.ultimoErrore', { quando: dataOra(p.backup.ultimo_errore.quando), testo: p.backup.ultimo_errore.testo || '—' }) }}</div>
                </td>
                <td><StatusPill :label="p.stato === 'attivo' ? t('clientSalvanza.attivo') : p.stato === 'in_attesa' ? t('clientSalvanza.inAttesa') : t('clientSalvanza.revocato')"
                                :tone="p.stato === 'attivo' ? 'success' : p.stato === 'in_attesa' ? 'warning' : 'neutral'"
                                :icon="p.stato === 'attivo' ? 'check' : p.stato === 'in_attesa' ? 'alert-triangle' : 'x'" :dot="false" /></td>
                <td class="cs-mono">{{ p.token_id }}</td>
                <td>{{ p.ultimo_pacchetto ? dataOra(p.ultimo_pacchetto) : '—' }}</td>
                <td class="cs-azioni">
                  <button class="btn btn-secondary btn-sm" :disabled="!inst?.pronta || !!occupato" @click="rifai(c, p)">{{ t('clientSalvanza.rifai') }}</button>
                  <button v-if="p.stato !== 'revocato'" class="btn btn-danger btn-sm" :disabled="!!occupato" @click="revoca(p)">{{ t('clientSalvanza.revoca') }}</button>
                </td>
              </tr>
              <tr v-if="!c.pc.length"><td colspan="6" class="empty-state-cell">{{ t('clientSalvanza.nessunPC') }}</td></tr>
            </tbody>
          </table>
        </article>
      </section>
    </AdminGate>

    <!-- Nuovo cliente -->
    <ModalDialog v-model:visible="clienteVisibile" :title="t('clientSalvanza.nuovoCliente')" width="560px">
      <p class="cs-muted">{{ t('clientSalvanza.nuovoClienteNota') }}</p>
      <div class="form-group">
        <label>{{ t('clientSalvanza.nodoPbs') }}</label>
        <select v-model.number="nc.node_id" class="form-input" @change="nc.datastore = ''">
          <option v-for="n in nodi" :key="n.id" :value="n.id">{{ n.name }} ({{ n.hostname }})</option>
        </select>
      </div>
      <div class="form-group">
        <label>{{ t('clientSalvanza.datastore') }}</label>
        <select v-model="nc.datastore" class="form-input">
          <option v-for="d in datastoreDelNodo" :key="d" :value="d">{{ d }}</option>
        </select>
      </div>
      <div class="form-group">
        <label>{{ t('clientSalvanza.codice') }}</label>
        <input v-model="nc.codice" class="form-input cs-stretto" placeholder="pc" />
        <small class="cs-muted">{{ t('clientSalvanza.codiceNota') }}</small>
      </div>
      <div class="form-group">
        <label>{{ t('clientSalvanza.cartelle') }}</label>
        <input v-model="nc.cartelle" class="form-input" />
      </div>
      <div class="form-group">
        <label>{{ t('clientSalvanza.esclusioni') }}</label>
        <input v-model="nc.esclusioni" class="form-input" />
      </div>
      <div class="form-group">
        <label>{{ t('clientSalvanza.orario') }}</label>
        <input v-model="nc.orario" class="form-input cs-stretto" placeholder="12:30" />
      </div>
      <template #footer>
        <button class="btn btn-secondary" @click="clienteVisibile = false">{{ t('comune.annulla') }}</button>
        <button class="btn btn-primary" :disabled="!!occupato || !nc.node_id || !nc.datastore || !nc.codice" @click="creaCliente">
          {{ occupato === 'cliente' ? t('clientSalvanza.creoInCorso') : t('clientSalvanza.crea') }}
        </button>
      </template>
    </ModalDialog>

    <!-- Controllo e conservazione -->
    <ModalDialog v-model:visible="controlloVisibile" :title="t('clientSalvanza.controlloTitolo')" width="520px">
      <div class="form-group">
        <label>{{ t('clientSalvanza.giorniFermo') }}</label>
        <input v-model.number="ctl.giorni" type="number" min="1" max="60" class="form-input cs-stretto" />
      </div>
      <p class="cs-avviso">▲ {{ t('clientSalvanza.conservazioneNota') }}</p>
      <div v-for="k in CAMPI" :key="k" class="form-group">
        <label>{{ t(`clientSalvanza.keep.${k}`) }}</label>
        <input v-model.number="ctl.tiene[k]" type="number" min="0" max="1000" class="form-input cs-stretto" />
      </div>
      <template #footer>
        <button class="btn btn-secondary" @click="controlloVisibile = false">{{ t('comune.annulla') }}</button>
        <button class="btn btn-primary" :disabled="!!occupato || !ctl.giorni" @click="salvaControllo">{{ t('comune.salva') }}</button>
      </template>
    </ModalDialog>

    <!-- Nuovo PC -->
    <ModalDialog v-model:visible="pcVisibile" :title="t('clientSalvanza.nuovoPC')" width="520px">
      <p class="cs-muted">{{ t('clientSalvanza.nuovoPCNota') }}</p>
      <div class="form-group">
        <label>{{ t('clientSalvanza.nomePC') }}</label>
        <input v-model="nomePC" class="form-input" placeholder="PC-AMMINISTRAZIONE" />
      </div>
      <div class="form-group">
        <label>{{ t('clientSalvanza.sistema') }}</label>
        <select v-model="sistemaPC" class="form-input">
          <option v-for="s in SISTEMI" :key="s" :value="s" :disabled="!(inst?.sistemi_pronti || ['windows']).includes(s)">{{ nomeSistema(s) }}</option>
        </select>
        <small v-if="sistemaPC !== 'windows'" class="cs-muted">{{ t('clientSalvanza.sistemaUnixNota') }}</small>
      </div>
      <template #footer>
        <button class="btn btn-secondary" @click="pcVisibile = false">{{ t('comune.annulla') }}</button>
        <button class="btn btn-primary" :disabled="!!occupato || !nomePC" @click="creaPC">
          <Icon name="download" :size="14" /> {{ occupato === 'pc' ? t('clientSalvanza.preparoInCorso') : t('clientSalvanza.preparaPacchetto') }}
        </button>
      </template>
    </ModalDialog>

    <!-- Link di installazione -->
    <ModalDialog v-model:visible="linkVisibile" :title="t('clientSalvanza.linkTitolo', { pc: linkPC })" width="560px">
      <p>{{ t('clientSalvanza.linkNota') }}</p>
      <div class="cs-link">
        <input class="form-input" readonly :value="linkUrl" @focus="($event.target as HTMLInputElement).select()" />
        <button class="btn btn-primary btn-sm" @click="copiaLink">{{ t('clientSalvanza.copia') }}</button>
      </div>
      <img v-if="linkQr" :src="linkQr" alt="QR" class="cs-qr" />
      <p class="cs-muted">{{ t('clientSalvanza.linkScade', { quando: dataOra(linkScade) }) }}</p>
      <template #footer>
        <button class="btn btn-secondary" @click="linkVisibile = false">{{ t('comune.chiudi') }}</button>
      </template>
    </ModalDialog>

    <!-- Caricamento a mano -->
    <ModalDialog v-model:visible="manoVisibile" :title="t('clientSalvanza.caricaAMano')" width="520px">
      <p class="cs-muted">{{ t('clientSalvanza.caricaAManoNota') }}</p>
      <div class="form-group">
        <label>{{ t('clientSalvanza.versione') }}</label>
        <input v-model="mano.versione" class="form-input cs-stretto" placeholder="2.1.0" />
      </div>
      <div class="form-group">
        <label>MSI</label>
        <input type="file" accept=".msi,.gz" class="form-input" @change="mano.msi = fileDa($event)" />
      </div>
      <div class="form-group">
        <label>SHA256SUMS.txt</label>
        <input type="file" accept=".txt" class="form-input" @change="mano.sums = fileDa($event)" />
      </div>
      <template #footer>
        <button class="btn btn-secondary" @click="manoVisibile = false">{{ t('comune.annulla') }}</button>
        <button class="btn btn-primary" :disabled="!!occupato || !mano.versione || !mano.msi || !mano.sums" @click="caricaAMano">{{ t('clientSalvanza.carica') }}</button>
      </template>
    </ModalDialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Icon from '../ui/Icon.vue'
import StatusPill from '../ui/StatusPill.vue'
import AdminGate from '../ui/AdminGate.vue'
import ModalDialog from '../ModalDialog.vue'
import QRCode from 'qrcode'
import cs, { SISTEMI, salvaFile, type BackupPC, type ClienteSalvanza, type Conservazione, type InstallerStato, type NodoPBS, type PCSalvanza } from '../../services/clientSalvanza'
import { confirmDangerous } from '../../stores/confirm'
import { useToast, errorMessage } from '../../stores/toast'
import { dataOra } from '../../utils/formato'

const { t } = useI18n()
const toast = useToast()

const inst = ref<InstallerStato | null>(null)
const clienti = ref<ClienteSalvanza[]>([])
const nodi = ref<NodoPBS[]>([])
const carico = ref(false)
const occupato = ref<'' | 'scarico' | 'cliente' | 'pc' | 'altro'>('')
const versioneNuova = ref('')
const versioneScelta = ref('')

const clienteVisibile = ref(false)
const nc = reactive({ node_id: 0, datastore: '', codice: 'pc', nome: '', cartelle: 'C:\\Users', esclusioni: '*\\Downloads, *\\AppData\\Local\\Temp, *.iso', orario: '12:30' })
const datastoreDelNodo = computed(() => nodi.value.find(n => n.id === nc.node_id)?.datastores || [])

const pcVisibile = ref(false)
const clientePC = ref<ClienteSalvanza | null>(null)
const nomePC = ref('')
const sistemaPC = ref<string>('windows')

function nomeSistema(s: string): string {
  const nomi: Record<string, string> = {
    windows: t('clientSalvanza.sis.windows'),
    'linux-x64': t('clientSalvanza.sis.linux_x64'),
    'linux-arm64': t('clientSalvanza.sis.linux_arm64'),
    'macos-arm64': t('clientSalvanza.sis.macos_arm64'),
    'macos-x64': t('clientSalvanza.sis.macos_x64'),
  }
  return nomi[s] || s
}

const CAMPI = ['last', 'daily', 'weekly', 'monthly', 'yearly'] as const
const controlloVisibile = ref(false)
const ctl = reactive<{ id: number; giorni: number; tiene: Record<string, number> }>({ id: 0, giorni: 4, tiene: {} })

/** Parola e segno per lo stato del backup: mai solo il colore. */
function segnoBackup(b: BackupPC): { label: string; tone: 'success' | 'warning' | 'danger' | 'neutral'; icon: string } {
  const label = t(`clientSalvanza.backup.${b.stato}`, { n: b.giorni ?? 0 })
  if (b.stato === 'ok') return { label, tone: 'success', icon: 'check' }
  if (b.stato === 'fermo' || b.stato === 'fallito') return { label, tone: 'danger', icon: 'x' }
  if (b.stato === 'revocato' || b.stato === 'in_attesa') return { label, tone: 'neutral', icon: 'minus' }
  return { label, tone: 'warning', icon: 'alert-triangle' }
}

function daGuardare(c: ClienteSalvanza): PCSalvanza[] {
  return c.pc.filter(p => ['fermo', 'fallito', 'mai', 'nessuno_visto'].includes(p.backup.stato))
}

function testoConservazione(v: Conservazione): string {
  return Object.entries(v).filter(([, n]) => n)
    .map(([k, n]) => t(`clientSalvanza.keepBreve.${k.replace('keep-', '')}`, { n })).join(', ')
}

function apriControllo(c: ClienteSalvanza) {
  ctl.id = c.id
  ctl.giorni = c.giorni_fermo
  ctl.tiene = Object.fromEntries(CAMPI.map(k => [k, c.conservazione['keep-' + k] || 0]))
  controlloVisibile.value = true
}

async function salvaControllo() {
  occupato.value = 'altro'
  try {
    // Un campo svuotato arriva come stringa vuota: vale zero, cioè «non impostato».
    await cs.impostaControllo(ctl.id, ctl.giorni, Object.fromEntries(CAMPI.map(k => ['keep-' + k, Number(ctl.tiene[k]) || 0])))
    toast.success(t('clientSalvanza.controlloSalvato'))
    controlloVisibile.value = false
    await carica()
  } catch (e) { toast.error(errorMessage(e)) } finally { occupato.value = '' }
}

const manoVisibile = ref(false)
const mano = reactive<{ versione: string; msi: File | null; sums: File | null }>({ versione: '', msi: null, sums: null })

function fileDa(e: Event): File | null {
  return (e.target as HTMLInputElement).files?.[0] || null
}

/** Gli errori di una richiesta «blob» arrivano come Blob: se ne legge il testo. */
async function errore(e: unknown): Promise<string> {
  const dati = (e as { response?: { data?: unknown } })?.response?.data
  if (dati instanceof Blob) {
    try { const j = JSON.parse(await dati.text()); if (j?.detail) return String(j.detail) } catch { /* sotto */ }
  }
  return errorMessage(e)
}

function elenco(s: string): string[] {
  return s.split(',').map(x => x.trim()).filter(Boolean)
}

async function carica() {
  carico.value = true
  try {
    const [a, b, n] = await Promise.all([cs.installer(), cs.clienti(), cs.nodi()])
    inst.value = a.data
    versioneScelta.value = a.data.versione_scelta || ''
    clienti.value = b.data
    nodi.value = n.data
  } catch (e) { toast.error(errorMessage(e)) } finally { carico.value = false }
}

async function scarica() {
  occupato.value = 'scarico'
  try {
    await cs.scaricaInstaller(versioneNuova.value.trim())
    toast.success(t('clientSalvanza.scaricato', { v: versioneNuova.value.trim() }))
    versioneNuova.value = ''
    await carica()
  } catch (e) { toast.error(errorMessage(e)) } finally { occupato.value = '' }
}

async function caricaAMano() {
  if (!mano.msi || !mano.sums) return
  occupato.value = 'altro'
  try {
    await cs.caricaInstaller(mano.versione.trim(), mano.msi, mano.sums)
    toast.success(t('clientSalvanza.scaricato', { v: mano.versione.trim() }))
    manoVisibile.value = false
    await carica()
  } catch (e) { toast.error(errorMessage(e)) } finally { occupato.value = '' }
}

async function scegli() {
  try { await cs.scegliVersione(versioneScelta.value); await carica() } catch (e) { toast.error(errorMessage(e)) }
}

function apriNuovoCliente() {
  if (nodi.value.length === 1 && nodi.value[0]) nc.node_id = nodi.value[0].id
  clienteVisibile.value = true
}

async function creaCliente() {
  occupato.value = 'cliente'
  try {
    await cs.creaCliente({ node_id: nc.node_id, datastore: nc.datastore, codice: nc.codice.trim(),
      cartelle: elenco(nc.cartelle), esclusioni: elenco(nc.esclusioni), orario: nc.orario.trim() || undefined })
    toast.success(t('clientSalvanza.clienteCreato'))
    clienteVisibile.value = false
    await carica()
  } catch (e) { toast.error(errorMessage(e)) } finally { occupato.value = '' }
}

async function scaricaChiave(c: ClienteSalvanza) {
  try {
    const r = await cs.chiave(c.id)
    salvaFile(r.data, r.headers['content-disposition'], `chiave-${c.codice}.json`)
    toast.success(t('clientSalvanza.chiaveScaricata'))
  } catch (e) { toast.error(await errore(e)) }
}

function apriNuovoPC(c: ClienteSalvanza) {
  clientePC.value = c
  nomePC.value = ''
  pcVisibile.value = true
}

const linkVisibile = ref(false)
const linkPC = ref('')
const linkUrl = ref('')
const linkScade = ref('')
const linkQr = ref('')

async function mostraLink(pc: string, l: { link: string; scade: string }) {
  linkPC.value = pc
  linkUrl.value = l.link
  linkScade.value = l.scade
  linkQr.value = await QRCode.toDataURL(l.link, { margin: 1, width: 200 }).catch(() => '')
  linkVisibile.value = true
}

async function copiaLink() {
  try { await navigator.clipboard.writeText(linkUrl.value); toast.success(t('clientSalvanza.copiato')) } catch { /* il campo resta selezionabile */ }
}

async function creaPC() {
  if (!clientePC.value) return
  occupato.value = 'pc'
  try {
    const r = await cs.nuovoPC(clientePC.value.id, nomePC.value.trim(), sistemaPC.value)
    pcVisibile.value = false
    await mostraLink(nomePC.value.trim(), r.data)
    await carica()
  } catch (e) { toast.error(await errore(e)) } finally { occupato.value = '' }
}

async function rifai(c: ClienteSalvanza, p: PCSalvanza) {
  if (!await confirmDangerous(t('clientSalvanza.rifaiTitolo', { pc: p.nome }), t('clientSalvanza.rifaiMessaggio'))) return
  occupato.value = 'altro'
  try {
    const r = await cs.rifai(p.id)
    await mostraLink(p.nome, r.data)
    await carica()
  } catch (e) { toast.error(await errore(e)) } finally { occupato.value = '' }
  void c
}

async function revoca(p: PCSalvanza) {
  if (!await confirmDangerous(t('clientSalvanza.revocaTitolo', { pc: p.nome }), t('clientSalvanza.revocaMessaggio'))) return
  occupato.value = 'altro'
  try {
    await cs.revoca(p.id)
    toast.success(t('clientSalvanza.revocato'))
    await carica()
  } catch (e) { toast.error(errorMessage(e)) } finally { occupato.value = '' }
}

onMounted(carica)
</script>

<style scoped>
.cs-blocco { margin-bottom: var(--space-5); }
.cs-testa { display: flex; align-items: baseline; gap: var(--space-3); flex-wrap: wrap; margin-bottom: var(--space-3); }
.cs-testa h3 { margin: 0; }
.cs-riga { display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; }
.cs-spazio { flex: 1; }
.cs-muted { color: var(--color-text-muted); font-size: var(--font-size-sm); }
.cs-piccolo { margin: var(--space-1) 0 var(--space-2); }
.cs-avviso { margin: var(--space-2) 0; font-weight: 600; }
.cs-stretto { width: 8rem; }
.cs-mono { font-family: var(--font-mono, monospace); font-size: var(--font-size-sm); word-break: break-all; }
.cs-tabella { margin-top: var(--space-3); }
.cs-cliente { border-top: 1px solid var(--color-border); padding-top: var(--space-3); margin-top: var(--space-3); }
.cs-azioni { white-space: nowrap; text-align: right; }
.cs-azioni .btn + .btn { margin-left: var(--space-2); }
.cs-link { display: flex; gap: 8px; margin: 12px 0; }
.cs-link input { flex: 1; font-family: monospace; }
.cs-qr { display: block; margin: 8px auto; width: 200px; height: 200px; }
</style>
