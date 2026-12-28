<template>
  <ModalDialog :visible="visible" :title="job ? t('replicaPbs.titoloModifica', { nome: job.name }) : t('replicaPbs.titoloNuova')"
               width="1080px" @update:visible="v => emit('update:visible', v)">
    <nav v-if="!job" class="rp-passi">
      <button v-for="(p, i) in passi" :key="p" class="rp-passo" :class="{ attivo: passo === i, fatto: i < passo }"
              :disabled="i > passo && !passoValido(i - 1)" @click="vaiA(i)">
        {{ i + 1 }} · {{ t(`replicaPbs.passo.${p}`) }}
      </button>
    </nav>

    <!-- 1 · Origine -->
    <section v-if="passo === 0 && !job" class="rp-blocco">
      <div class="rp-griglia">
        <div class="field">
          <label>{{ t('replicaPbs.nome') }}</label>
          <input v-model="f.nome" type="text" class="form-input" maxlength="120" :placeholder="t('replicaPbs.nomeEsempio')" />
        </div>
        <div class="field">
          <label>{{ t('replicaPbs.origine') }}</label>
          <div class="rp-modo">
            <label><input v-model="modo" type="radio" value="nodo" @change="leggiVm" /> {{ t('replicaPbs.modoNodo') }}</label>
            <label><input v-model="modo" type="radio" value="cluster" @change="leggiVm" /> {{ t('replicaPbs.modoCluster') }}</label>
          </div>
        </div>
        <div class="field">
          <label>{{ modo === 'cluster' ? t('replicaPbs.nodoDelCluster') : t('replicaPbs.nodoSorgente') }}</label>
          <select v-model.number="f.source_node_id" class="form-input" @change="leggiVm">
            <option :value="null">{{ t('comune.seleziona') }}</option>
            <option v-for="n in store.pveNodes" :key="n.id" :value="Number(n.id)">{{ n.name }}</option>
          </select>
        </div>
        <div class="field rp-largo">
          <label>{{ t('replicaPbs.cercaVm') }}</label>
          <input v-model="filtro" type="text" class="form-input" />
        </div>
      </div>
      <div v-if="caricaVm" class="rp-vuoto">{{ t('comune.caricamento') }}</div>
      <div v-else-if="f.source_node_id" class="rp-elenco">
        <label v-for="v in vmVisibili" :key="v.vmid" class="rp-vm" :class="{ scelta: scelte.has(Number(v.vmid)) }"
               :title="modo === 'cluster' && !v.node_id ? t('replicaPbs.nodoNonRegistrato') : undefined">
          <input type="checkbox" :checked="scelte.has(Number(v.vmid))" :disabled="modo === 'cluster' && !v.node_id"
                 @change="cambia(Number(v.vmid))" />
          <span class="rp-mono">{{ v.vmid }}</span>
          <span class="rp-nome">{{ v.name }}</span>
          <span v-if="modo === 'cluster'" class="rp-dove">{{ v.node }}<template v-if="!v.node_id"> · {{ t('replicaPbs.nonRegistrato') }}</template></span>
          <span class="rp-dove">{{ v.status }}</span>
        </label>
        <div v-if="!vmVisibili.length" class="rp-vuoto">{{ t('replicaPbs.nessunaVm') }}</div>
      </div>
      <p class="rp-nota">{{ t('replicaPbs.notaLxc') }}</p>
    </section>

    <!-- 2 · Destinazione e PBS -->
    <section v-if="passo === 1 && !job" class="rp-blocco">
      <div class="rp-griglia">
        <div class="field">
          <label>{{ t('replicaPbs.nodoDestinazione') }}</label>
          <select v-model.number="f.dest_node_id" class="form-input">
            <option :value="null">{{ t('comune.seleziona') }}</option>
            <option v-for="n in store.pveNodes" :key="n.id" :value="Number(n.id)">{{ n.name }}</option>
          </select>
        </div>
        <div class="field">
          <label>{{ t('replicaPbs.storageDestinazione') }} <InfoTip :text="t('replicaPbs.storageAiuto')" /></label>
          <StoragePicker v-model="f.dest_storage" :node-id="f.dest_node_id" :node-name="nomeNodo(f.dest_node_id)" type="any" />
        </div>
        <div class="field">
          <label>{{ t('replicaPbs.pbsBackup') }} <InfoTip :text="t('replicaPbs.pbsBackupAiuto')" /></label>
          <select v-model.number="f.pbs_node_id" class="form-input" @change="f.pbs_datastore = dsDi(f.pbs_node_id)">
            <option :value="null">{{ t('comune.seleziona') }}</option>
            <option v-for="n in store.pbsNodes" :key="n.id" :value="Number(n.id)">{{ n.name }}</option>
          </select>
        </div>
        <div class="field">
          <label>{{ t('replicaPbs.datastore') }}</label>
          <input v-model="f.pbs_datastore" type="text" class="form-input" />
        </div>
      </div>
      <label class="checkbox-row"><input v-model="leggiDaDest" type="checkbox" /> {{ t('replicaPbs.leggiDaDest') }}</label>
      <p class="rp-nota">{{ t('replicaPbs.leggiDaDestAiuto') }}</p>
      <div v-if="leggiDaDest" class="rp-griglia">
        <div class="field">
          <label>{{ t('replicaPbs.pbsDest') }}</label>
          <select v-model.number="f.pbs_lettura_node_id" class="form-input"
                  @change="f.pbs_lettura_datastore = dsDi(f.pbs_lettura_node_id); leggiRemoti()">
            <option :value="null">{{ t('comune.seleziona') }}</option>
            <option v-for="n in store.pbsNodes.filter(n => Number(n.id) !== f.pbs_node_id)" :key="n.id" :value="Number(n.id)">{{ n.name }}</option>
          </select>
        </div>
        <div class="field">
          <label>{{ t('replicaPbs.datastore') }}</label>
          <input v-model="f.pbs_lettura_datastore" type="text" class="form-input" />
        </div>
        <div class="field">
          <label>{{ t('replicaPbs.remote') }} <InfoTip :text="t('replicaPbs.remoteAiuto')" /></label>
          <select v-model="f.pbs_lettura_remote" class="form-input">
            <option :value="null">{{ remoti.length ? t('comune.seleziona') : t('replicaPbs.nessunRemote') }}</option>
            <option v-for="r in remoti" :key="r.name" :value="r.name">{{ r.name }} ({{ r.host }})</option>
          </select>
        </div>
        <div class="field">
          <label>{{ t('replicaPbs.remoteStore') }}</label>
          <input v-model="f.pbs_lettura_remote_store" type="text" class="form-input" :placeholder="f.pbs_datastore || ''" />
        </div>
      </div>
    </section>

    <!-- 3 · Mappatura -->
    <section v-if="passo === 2" class="rp-blocco">
      <p v-if="job?.primo_giro_fatto" class="rp-nota">▲ {{ t('replicaPbs.notaMappatura') }}</p>
      <div class="rp-griglia">
        <div v-if="!job" class="field">
          <label>{{ t('replicaPbs.sommaId') }} <InfoTip :text="t('replicaPbs.sommaIdAiuto')" /></label>
          <input v-model.number="sommaId" type="number" min="0" class="form-input" @change="proponiId" />
        </div>
        <label class="checkbox-row rp-spunta"><input v-model="f.rete_staccata" type="checkbox" /> {{ t('replicaPbs.reteStaccata') }}</label>
        <label class="checkbox-row rp-spunta"><input v-model="f.togli_cicustom" type="checkbox" /> {{ t('replicaPbs.togliCicustom') }}</label>
        <label class="checkbox-row rp-spunta"><input v-model="f.togli_hookscript" type="checkbox" /> {{ t('replicaPbs.togliHookscript') }}</label>
      </div>
      <div v-if="caricaConfig" class="rp-vuoto">{{ t('comune.caricamento') }}</div>
      <div v-for="m in mappe" :key="m.vm_id" class="rp-mappa">
        <div class="rp-mappa-testa">
          <strong>{{ m.vm_id }} · {{ m.vm_name }}</strong>
          <span v-if="m.avvisi.length" class="rp-avviso">▲ {{ m.avvisi.join(' · ') }}</span>
        </div>
        <div class="rp-griglia">
          <div class="field">
            <label>{{ t('replicaPbs.idDest') }}</label>
            <input v-model.number="m.dest_vm_id" type="number" min="100" class="form-input" :disabled="!!job" />
          </div>
          <div class="field">
            <label>{{ t('replicaPbs.nomeDest') }}</label>
            <input v-model="m.dest_vm_name" type="text" class="form-input" maxlength="60" />
          </div>
        </div>
        <table class="rp-tabella">
          <thead><tr><th>{{ t('replicaPbs.colOggetto') }}</th><th>{{ t('replicaPbs.colOrigine') }}</th><th>{{ t('replicaPbs.colDestinazione') }}</th></tr></thead>
          <tbody>
            <tr v-for="d in m.dischi" :key="d.chiave">
              <td class="rp-mono">{{ d.chiave }}</td>
              <td class="rp-mono">{{ d.origine }}</td>
              <td><StoragePicker v-model="m.dischi_storage[d.chiave]" :node-id="destId" :node-name="nomeNodo(destId)" type="any" /></td>
            </tr>
            <tr v-for="r in m.schede" :key="r.chiave">
              <td class="rp-mono">{{ r.chiave }}</td>
              <td class="rp-mono">{{ r.origine }}</td>
              <td>
                <BridgeVlanPicker v-model="m.reti[r.chiave]" :node-id="destId" />
                <label v-if="/\btag=/.test(r.origine) && !m.reti[r.chiave]?.vlan" class="rp-senza-vlan">
                  <input v-model="m.senzaVlan[r.chiave]" type="checkbox" /> {{ t('replicaPbs.senzaVlan') }}
                </label>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 4 · Tempi e notifiche -->
    <section v-if="passo === 3" class="rp-blocco">
      <ScheduleEditor v-model="f.schedule_config" @cron="f.schedule = $event" />
      <div class="rp-griglia">
        <div class="field">
          <label>{{ t('replicaPbs.modoBackup') }}</label>
          <select v-model="f.backup_mode" class="form-input">
            <option value="snapshot">snapshot</option>
            <option value="suspend">suspend</option>
            <option value="stop">stop</option>
          </select>
        </div>
        <div class="field">
          <label>{{ t('replicaPbs.notifiche') }}</label>
          <select v-model="f.notify_mode" class="form-input">
            <option value="daily">{{ t('replicaPbs.notifica.daily') }}</option>
            <option value="always">{{ t('replicaPbs.notifica.always') }}</option>
            <option value="failure">{{ t('replicaPbs.notifica.failure') }}</option>
            <option value="never">{{ t('replicaPbs.notifica.never') }}</option>
          </select>
        </div>
        <div class="field">
          <label>{{ t('replicaPbs.tieni') }} <InfoTip :text="t('replicaPbs.tieniAiuto')" /></label>
          <input v-model.number="f.tieni" type="number" min="1" max="60" class="form-input" />
        </div>
      </div>
      <p class="rp-nota">{{ t('replicaPbs.notaEsiti') }}</p>
      <p v-if="!job" class="rp-riepilogo">{{ t('replicaPbs.riepilogo', { n: mappe.length, origine: modo === 'cluster' ? t('replicaPbs.clusterDi', { nodo: nomeNodo(f.source_node_id) }) : nomeNodo(f.source_node_id), dest: nomeNodo(f.dest_node_id), pbs: nomeNodo(f.pbs_node_id) }) }}</p>
    </section>

    <template #footer>
      <button class="btn btn-secondary" @click="emit('update:visible', false)">{{ t('comune.annulla') }}</button>
      <button v-if="passo > (job ? 2 : 0)" class="btn btn-secondary" @click="vaiA(passo - 1)">{{ t('comune.indietro') }}</button>
      <button v-if="passo < 3" class="btn btn-primary" :disabled="!passoValido(passo)" @click="vaiA(passo + 1)">{{ t('comune.avanti') }}</button>
      <button v-else class="btn btn-primary" :disabled="lavora || !passoValido(2) || !(f.tieni >= 1 && f.tieni <= 60)" @click="salva">
        {{ job ? t('comune.salvaModifiche') : t('replicaPbs.crea', { n: mappe.length }) }}
      </button>
    </template>
  </ModalDialog>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import ModalDialog from '../ModalDialog.vue'
import InfoTip from '../ui/InfoTip.vue'
import StoragePicker from '../jobs/StoragePicker.vue'
import BridgeVlanPicker, { type BridgeVlanValue } from '../jobs/BridgeVlanPicker.vue'
import ScheduleEditor from '../jobs/ScheduleEditor.vue'
import { useReplicationStore } from '../../stores/replication'
import vmsService, { type VM } from '../../services/vms'
import replicaPbs, { type ReplicaPbs } from '../../services/replicaPbs'
import type { ScheduleConfig } from '../../services/schedule'
import { useToast, errorMessage } from '../../stores/toast'

const props = defineProps<{ visible: boolean; job?: ReplicaPbs | null }>()
const emit = defineEmits<{ (e: 'update:visible', v: boolean): void; (e: 'salvato'): void }>()
const { t } = useI18n()
const toast = useToast()
const store = useReplicationStore()

const passi = ['origine', 'destinazione', 'mappatura', 'tempi'] as const

interface Mappa {
  vm_id: number
  source_node_id: number
  vm_name: string
  dest_vm_id: number
  dest_vm_name: string
  dischi: { chiave: string; origine: string }[]
  schede: { chiave: string; origine: string }[]
  dischi_storage: Record<string, string>
  reti: Record<string, BridgeVlanValue>
  senzaVlan: Record<string, boolean>
  avvisi: string[]
}

function vuoto() {
  return {
    nome: '',
    source_node_id: null as number | null,
    dest_node_id: null as number | null,
    dest_storage: '',
    pbs_node_id: null as number | null,
    pbs_datastore: '' as string,
    pbs_lettura_node_id: null as number | null,
    pbs_lettura_datastore: '' as string,
    pbs_lettura_remote: null as string | null,
    pbs_lettura_remote_store: '' as string,
    rete_staccata: true,
    togli_cicustom: true,
    togli_hookscript: true,
    backup_mode: 'snapshot',
    schedule: null as string | null,
    schedule_config: null as ScheduleConfig | null,
    notify_mode: 'daily',
    tieni: 3,
  }
}

const f = ref(vuoto())
const passo = ref(0)
type VmOrigine = Pick<VM, 'vmid' | 'name' | 'status' | 'type'> & { node?: string; node_id?: number | null }
const modo = ref<'nodo' | 'cluster'>('nodo')
const vm = ref<VmOrigine[]>([])
const caricaVm = ref(false)
const caricaConfig = ref(false)
const filtro = ref('')
const scelte = ref(new Set<number>())
const mappe = ref<Mappa[]>([])
const sommaId = ref(20000)
const leggiDaDest = ref(false)
const remoti = ref<{ name: string; host: string }[]>([])
const lavora = ref(false)

const destId = computed(() => props.job ? props.job.dest_node_id : f.value.dest_node_id)
const vmVisibili = computed(() => {
  const q = filtro.value.trim().toLowerCase()
  return vm.value.filter(v => v.type !== 'lxc' &&
    (!q || String(v.vmid).includes(q) || (v.name || '').toLowerCase().includes(q)))
})

function nomeNodo(id: number | null | undefined) {
  return store.nodes.find(n => Number(n.id) === Number(id))?.name || ''
}
function dsDi(id: number | null) {
  return (store.pbsNodes.find(n => Number(n.id) === Number(id))?.pbs_datastore as string) || ''
}

function passoValido(i: number): boolean {
  const v = f.value
  if (props.job) return mappe.value.length > 0
  if (i === 0) return !!v.nome.trim() && !!v.source_node_id && scelte.value.size > 0
  if (i === 1) {
    const base = !!v.dest_node_id && !!v.dest_storage && !!v.pbs_node_id
    return base && (!leggiDaDest.value || (!!v.pbs_lettura_node_id && !!v.pbs_lettura_remote))
  }
  if (i === 2) {
    const id = mappe.value.map(m => m.dest_vm_id)
    return mappe.value.length > 0 && id.every(x => x >= 100) && new Set(id).size === id.length
  }
  return true
}

async function vaiA(i: number) {
  if (i === 2 && !props.job && mappe.value.map(m => m.vm_id).join() !== [...scelte.value].sort((a, b) => a - b).join()) {
    await preparaMappe()
  }
  passo.value = i
}

async function leggiVm() {
  vm.value = []
  scelte.value = new Set()
  if (!f.value.source_node_id) return
  caricaVm.value = true
  try {
    if (modo.value === 'cluster') {
      vm.value = (await replicaPbs.vmCluster(f.value.source_node_id)).data.map(v => ({ ...v, type: 'qemu' }))
    } else {
      const r = await vmsService.getNodeVMs(f.value.source_node_id)
      vm.value = (r.data as VM[]).sort((a, b) => Number(a.vmid) - Number(b.vmid))
    }
  } catch (e) {
    toast.error(t('replicaPbs.erroreVm'), errorMessage(e))
  } finally {
    caricaVm.value = false
  }
}

async function leggiRemoti() {
  remoti.value = []
  if (!f.value.pbs_lettura_node_id) return
  try {
    remoti.value = (await replicaPbs.remoti(f.value.pbs_lettura_node_id)).data
  } catch (e) {
    toast.error(t('replicaPbs.erroreRemoti'), errorMessage(e))
  }
}

function cambia(id: number) {
  const s = new Set(scelte.value)
  if (s.has(id)) s.delete(id)
  else s.add(id)
  scelte.value = s
}

const DISCO = /^(scsi|virtio|sata|ide|efidisk|tpmstate)\d+$/

function daConfig(vmId: number, nome: string, cfg: Record<string, string>, nodo: number): Mappa {
  const dischi = Object.entries(cfg)
    .filter(([k, v]) => DISCO.test(k) && !String(v).includes('media=cdrom'))
    .map(([k, v]) => ({ chiave: k, origine: String(v).split(',')[0] || '' }))
  const schede = Object.entries(cfg).filter(([k]) => /^net\d+$/.test(k))
    .map(([k, v]) => ({ chiave: k, origine: String(v).split(',').filter(p => /^(bridge|tag)=/.test(p)).join(' ') }))
  const avvisi: string[] = []
  if (cfg.cicustom) avvisi.push(t('replicaPbs.haCicustom'))
  if (cfg.hookscript) avvisi.push(t('replicaPbs.haHookscript'))
  if (dischi.some(d => d.origine.startsWith('none'))) avvisi.push(t('replicaPbs.discoVuoto'))
  return {
    vm_id: vmId, source_node_id: nodo, vm_name: nome, dest_vm_id: vmId + (sommaId.value || 0), dest_vm_name: `${nome}-replica`,
    dischi, schede, avvisi,
    dischi_storage: Object.fromEntries(dischi.map(d => [d.chiave, ''])),
    reti: Object.fromEntries(schede.map(s => [s.chiave, { bridge: null, vlan: null }])),
    senzaVlan: {},
  }
}

async function preparaMappe() {
  caricaConfig.value = true
  const scelteVm = vm.value.filter(v => scelte.value.has(Number(v.vmid)))
  const nuove: Mappa[] = []
  await Promise.all(scelteVm.map(async v => {
    try {
      const nodo = (modo.value === 'cluster' ? v.node_id : f.value.source_node_id) as number
      const r = await vmsService.getVMDetails(nodo, v.vmid)
      nuove.push(daConfig(Number(v.vmid), v.name, (r.data?.config || {}) as Record<string, string>, nodo))
    } catch (e) {
      toast.error(t('replicaPbs.erroreConfig', { vm: `${v.vmid} ${v.name || ''}`.trim() }), errorMessage(e))
    }
  }))
  mappe.value = nuove.sort((a, b) => a.vm_id - b.vm_id)
  caricaConfig.value = false
}

function proponiId() {
  for (const m of mappe.value) m.dest_vm_id = m.vm_id + (sommaId.value || 0)
}

function pulite(m: Mappa) {
  const dischi = Object.fromEntries(Object.entries(m.dischi_storage).filter(([, s]) => s && s !== f.value.dest_storage))
  // vlan 0 = togli quella dell'origine; null = tienila
  const reti = Object.fromEntries(Object.entries(m.reti).filter(([k, r]) => r && (r.bridge || r.vlan || m.senzaVlan[k]))
    .map(([k, r]) => [k, { bridge: r.bridge || null, vlan: r.vlan || (m.senzaVlan[k] ? 0 : null) }]))
  return { dischi, reti }
}

async function salva() {
  lavora.value = true
  try {
    if (props.job) {
      const m = mappe.value[0]
      if (!m) return
      const { dischi, reti } = pulite(m)
      await replicaPbs.modifica(props.job.id, {
        dest_vm_name: m.dest_vm_name, dischi_storage: dischi, reti,
        rete_staccata: f.value.rete_staccata, togli_cicustom: f.value.togli_cicustom,
        togli_hookscript: f.value.togli_hookscript, backup_mode: f.value.backup_mode,
        schedule: f.value.schedule, schedule_config: f.value.schedule_config, notify_mode: f.value.notify_mode,
        tieni: f.value.tieni,
      } as Partial<ReplicaPbs>)
      toast.success(t('replicaPbs.salvata'))
    } else {
      const v = f.value
      await replicaPbs.crea({
        nome: v.nome.trim(), source_node_id: v.source_node_id as number, pbs_node_id: v.pbs_node_id as number,
        pbs_datastore: v.pbs_datastore || null,
        pbs_lettura_node_id: leggiDaDest.value ? v.pbs_lettura_node_id : null,
        pbs_lettura_datastore: leggiDaDest.value ? v.pbs_lettura_datastore || null : null,
        pbs_lettura_remote: leggiDaDest.value ? v.pbs_lettura_remote : null,
        pbs_lettura_remote_store: leggiDaDest.value ? v.pbs_lettura_remote_store || null : null,
        dest_node_id: v.dest_node_id as number, dest_storage: v.dest_storage,
        rete_staccata: v.rete_staccata, togli_cicustom: v.togli_cicustom, togli_hookscript: v.togli_hookscript,
        backup_mode: v.backup_mode, schedule: v.schedule, schedule_config: v.schedule_config, notify_mode: v.notify_mode, tieni: v.tieni,
        vms: mappe.value.map(m => {
          const { dischi, reti } = pulite(m)
          return { vm_id: m.vm_id, source_node_id: m.source_node_id, vm_name: m.vm_name, dest_vm_id: m.dest_vm_id, dest_vm_name: m.dest_vm_name,
                   dischi_storage: dischi, reti }
        }),
      })
      toast.success(t('replicaPbs.create', { n: mappe.value.length }))
    }
    emit('salvato')
    emit('update:visible', false)
  } catch (e) {
    toast.error(t('replicaPbs.erroreSalva'), errorMessage(e))
  } finally {
    lavora.value = false
  }
}

async function apriModifica(j: ReplicaPbs) {
  Object.assign(f.value, {
    rete_staccata: j.rete_staccata, togli_cicustom: j.togli_cicustom, togli_hookscript: j.togli_hookscript,
    backup_mode: j.backup_mode, schedule: j.schedule, schedule_config: j.schedule_config, notify_mode: j.notify_mode,
    tieni: j.tieni,
  })
  passo.value = 2
  caricaConfig.value = true
  try {
    const r = await vmsService.getVMDetails(j.source_node_id, j.vm_id)
    const m = daConfig(j.vm_id, j.vm_name || String(j.vm_id), (r.data?.config || {}) as Record<string, string>, j.source_node_id)
    m.dest_vm_id = j.dest_vm_id
    m.dest_vm_name = j.dest_vm_name || m.dest_vm_name
    for (const [k, s] of Object.entries(j.dischi_storage || {})) m.dischi_storage[k] = s
    for (const [k, r2] of Object.entries(j.reti || {})) {
      m.reti[k] = { bridge: r2.bridge || null, vlan: r2.vlan || null }
      m.senzaVlan[k] = r2.vlan === 0
    }
    mappe.value = [m]
  } catch (e) {
    toast.error(t('replicaPbs.erroreConfig', { vm: `${j.vm_id} ${j.vm_name || ''}`.trim() }), errorMessage(e))
  } finally {
    caricaConfig.value = false
  }
}

watch(() => props.visible, v => {
  if (!v) return
  f.value = vuoto()
  passo.value = 0
  scelte.value = new Set()
  mappe.value = []
  vm.value = []
  leggiDaDest.value = false
  remoti.value = []
  filtro.value = ''
  if (props.job) apriModifica(props.job)
})
</script>

<style scoped>
.rp-senza-vlan { display: flex; gap: 6px; align-items: center; margin-top: 4px; font-weight: 400; }
.rp-modo { display: flex; gap: 14px; align-items: center; min-height: 32px; }
.rp-modo label { display: flex; gap: 5px; align-items: center; font-weight: 400; }
.rp-passi { display: flex; gap: 0.25rem; margin-bottom: var(--space-3); border-bottom: 1px solid var(--color-border); }
.rp-passo { background: none; border: none; border-bottom: 3px solid transparent; padding: 6px 12px; cursor: pointer;
  color: var(--color-text-secondary); font-size: var(--t-base); }
.rp-passo.attivo { border-bottom-color: currentColor; color: var(--color-text); font-weight: 700; }
.rp-passo.fatto { color: var(--color-text); }
.rp-passo:disabled { cursor: not-allowed; opacity: 0.5; }
.rp-blocco { margin-bottom: var(--space-3); }
.rp-griglia { display: grid; grid-template-columns: repeat(4, 1fr); gap: var(--space-2) var(--space-3); margin-bottom: var(--space-2); }
.rp-largo { grid-column: span 2; }
.rp-spunta { align-self: end; }
.rp-elenco { max-height: 300px; overflow: auto; border: 1px solid var(--color-border); border-radius: 6px;
  display: grid; grid-template-columns: repeat(3, 1fr); }
.rp-vm { display: flex; gap: 0.5rem; align-items: center; padding: 2px 10px; min-height: 26px; cursor: pointer; }
.rp-vm.scelta { font-weight: 700; }
.rp-nome { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rp-dove { color: var(--color-text-secondary); font-size: var(--t-small); }
.rp-mono { font-family: var(--font-mono, monospace); }
.rp-vuoto { padding: 1rem; color: var(--color-text-secondary); }
.rp-nota { font-size: var(--t-small); color: var(--color-text-secondary); margin: 0.4rem 0; }
.rp-mappa { border: 1px solid var(--color-border); border-radius: 6px; padding: var(--space-2) var(--space-3); margin-bottom: var(--space-2); }
.rp-mappa-testa { display: flex; gap: 1rem; align-items: baseline; margin-bottom: var(--space-2); }
.rp-avviso { font-style: italic; font-size: var(--t-small); }
.rp-tabella { width: 100%; border-collapse: collapse; font-size: var(--t-small); }
.rp-tabella th, .rp-tabella td { text-align: left; padding: 3px 8px; border-bottom: 1px solid var(--color-border); vertical-align: middle; }
.rp-tabella td:first-child { width: 90px; }
.rp-tabella td:nth-child(3) { width: 45%; }
.rp-riepilogo { font-weight: 600; margin-top: var(--space-2); }
</style>
