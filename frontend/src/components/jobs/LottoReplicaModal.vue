<template>
  <ModalDialog :visible="visible" :title="lotto ? t('lotto.titoloAggiungi', { nome: lotto.name }) : t('lotto.titolo')" width="1040px" @update:visible="v => emit('update:visible', v)">
    <!-- Passo 1: destinazione, regola, pianificazione -->
    <section class="lr-blocco">
      <h3>1 · {{ lotto ? t('lotto.passoDelLotto') : t('lotto.passoDestinazione') }}</h3>
      <p v-if="lotto" class="lr-fisso">
        {{ t('lotto.fisso', { dove: `${nomeDest} · ${[f.dest_pool, f.dest_subfolder].filter(Boolean).join('/')}`, copie: f.keep_snapshots, quando: lotto.schedule ? cronToHuman(lotto.schedule) : t('lotto.aMano') }) }}
      </p>
      <div class="lr-griglia">
        <div v-if="!lotto" class="field">
          <label>{{ t('lotto.nome') }}</label>
          <input v-model="f.name" type="text" class="form-input" maxlength="120" />
        </div>
        <div v-if="!lotto" class="field">
          <label>{{ t('lotto.nodoDestinazione') }}</label>
          <select v-model.number="f.dest_node_id" class="form-input" @change="f.dest_pool = null; scaduta()">
            <option :value="null">{{ t('comune.seleziona') }}</option>
            <option v-for="n in store.pveNodes" :key="n.id" :value="n.id">{{ n.name }}</option>
          </select>
        </div>
        <div v-if="!lotto" class="field">
          <label>{{ t('jobModale.storageZfsDest') }}</label>
          <StoragePicker v-model="f.dest_pool" :node-id="f.dest_node_id" :node-name="nomeDest" type="zfs" />
        </div>
        <div v-if="!lotto" class="field">
          <label>{{ t('jobModale.sottocartella') }}</label>
          <input v-model="f.dest_subfolder" type="text" class="form-input" />
        </div>
        <div class="field">
          <label>{{ t('lotto.sommaId') }} <InfoTip :text="t('lotto.sommaIdAiuto', { esempio: 103 + (f.somma_id || 0) })" /></label>
          <input v-model.number="f.somma_id" type="number" min="0" class="form-input" @input="scaduta(true)" />
        </div>
        <div class="field">
          <label>{{ t('lotto.suffisso') }}</label>
          <input v-model="f.suffisso" type="text" class="form-input" maxlength="50" @input="scaduta(true)" />
        </div>
        <div v-if="!lotto" class="field">
          <label>{{ t('lotto.copie') }} <InfoTip :text="t('lotto.copieAiuto')" /></label>
          <input v-model.number="f.keep_snapshots" type="number" min="0" max="365" class="form-input" />
        </div>
        <div v-if="!lotto" class="field lr-spunta">
          <label class="checkbox-row"><input v-model="f.register_vm" type="checkbox" /> {{ t('lotto.registra') }}</label>
        </div>
      </div>
      <ScheduleEditor v-if="!lotto" v-model="f.schedule_config" @cron="f.schedule = $event" />
    </section>

    <!-- Passo 2: le VM -->
    <section class="lr-blocco">
      <h3>2 · {{ t('lotto.passoVm') }} <span class="lr-conta">{{ t('lotto.scelte', { n: scelte.size }) }}</span></h3>
      <div class="lr-riga-filtri">
        <input v-model="filtro" type="text" class="form-input" :placeholder="t('lotto.cerca')" />
        <button class="btn btn-secondary btn-sm" @click="tutteLeVisibili(true)">{{ t('lotto.tutte') }}</button>
        <button class="btn btn-secondary btn-sm" @click="tutteLeVisibili(false)">{{ t('lotto.nessuna') }}</button>
      </div>
      <div v-if="caricaVm" class="lr-vuoto">{{ t('comune.caricamento') }}</div>
      <div v-else class="lr-elenco">
        <label v-for="v in vmVisibili" :key="chiave(v)" class="lr-vm" :class="{ 'lr-vm-scelta': scelte.has(chiave(v)) }">
          <input type="checkbox" :checked="scelte.has(chiave(v))" @change="cambia(v)" />
          <span class="lr-mono">{{ v.vmid }}</span>
          <span class="lr-nome">{{ v.name }}</span>
          <span class="lr-dove">{{ v.node }}</span>
        </label>
        <div v-if="!vmVisibili.length" class="lr-vuoto">{{ t('lotto.nessunaVm') }}</div>
      </div>
    </section>

    <!-- Passo 3: anteprima, una riga per VM -->
    <section class="lr-blocco">
      <h3>3 · {{ t('lotto.passoAnteprima') }}</h3>
      <button class="btn btn-secondary btn-sm" :disabled="!pronto || lavora" @click="anteprima">
        <Icon :name="righe.length ? 'refresh-cw' : 'eye'" :size="14" />
        {{ righe.length ? t('lotto.ricontrolla') : t('lotto.mostraAnteprima') }}
      </button>
      <span v-if="vecchia && righe.length" class="lr-avviso"> ▲ {{ t('lotto.daRicontrollare') }}</span>
      <table v-if="righe.length" class="lr-tabella">
        <thead>
          <tr>
            <th>{{ t('lotto.colVm') }}</th>
            <th>{{ t('lotto.colNodo') }}</th>
            <th>{{ t('lotto.colDischi') }}</th>
            <th>{{ t('lotto.colIdDest') }}</th>
            <th>{{ t('lotto.colNomeDest') }}</th>
            <th>{{ t('lotto.colEsito') }}</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="r in righe" :key="r.vm_id" :class="{ 'lr-bloccata': r.problemi.length }">
            <td><span class="lr-mono">{{ r.vm_id }}</span> {{ r.vm_name }}</td>
            <td>{{ r.source_node_name }}</td>
            <td class="lr-mono">{{ r.dischi ? `${r.dischi.length} · ${dimensione(r.spazio)}` : '—' }}</td>
            <td><input v-model.number="r.dest_vm_id" type="number" class="form-input lr-id" @input="vecchia = true" /></td>
            <td><input v-model="r.dest_vm_name" type="text" class="form-input" @input="vecchia = true" /></td>
            <td>
              <span v-if="!r.problemi.length && !r.avvisi.length">● {{ t('lotto.aPosto') }}</span>
              <div v-for="p in r.problemi" :key="p" class="lr-problema">✕ {{ t(`lotto.problema.${p}`) }}</div>
              <div v-for="a in r.avvisi" :key="a" class="lr-avviso">▲ {{ t(`lotto.problema.${a}`) }}</div>
            </td>
            <td><button class="btn btn-secondary btn-sm btn-icon" :title="t('lotto.togli')" :aria-label="t('lotto.togli')" @click="togliRiga(r)"><Icon name="x" :size="14" /></button></td>
          </tr>
        </tbody>
      </table>
      <p v-if="righe.length" class="lr-somma">
        {{ t('lotto.somma', { vm: righe.length, dischi: totaleDischi, spazio: dimensione(totaleSpazio), dove: `${nomeDest} · ${[f.dest_pool, f.dest_subfolder].filter(Boolean).join('/')}` }) }}
        <strong v-if="bloccate"> ✕ {{ t('lotto.bloccate', { n: bloccate }) }}</strong>
      </p>
    </section>

    <template #footer>
      <button class="btn btn-secondary btn-sm" @click="emit('update:visible', false)">{{ t('comune.annulla') }}</button>
      <button class="btn btn-primary btn-sm" :disabled="!creabile || lavora" @click="crea">
        <Icon name="check" :size="14" />
        {{ lotto ? t('lotto.aggiungi', { n: righe.length }) : t('lotto.crea', { n: righe.length }) }}
      </button>
    </template>
  </ModalDialog>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import ModalDialog from '../ModalDialog.vue'
import Icon from '../ui/Icon.vue'
import InfoTip from '../ui/InfoTip.vue'
import StoragePicker from './StoragePicker.vue'
import ScheduleEditor from './ScheduleEditor.vue'
import { useReplicationStore } from '../../stores/replication'
import vmsService, { type VM } from '../../services/vms'
import lottiService, { type Lotto, type LottoRichiesta, type RigaLotto } from '../../services/replicaLotti'
import type { ScheduleConfig } from '../../services/schedule'
import { cronToHuman } from '../../utils/cronHuman'
import { useToast, errorMessage } from '../../stores/toast'

/** lotto: se c'è, la finestra aggiunge VM a quel lotto e la destinazione è la sua */
const props = defineProps<{ visible: boolean; lotto?: Lotto | null }>()
const emit = defineEmits<{ (e: 'update:visible', v: boolean): void; (e: 'creato'): void }>()

const { t } = useI18n()
const toast = useToast()
const store = useReplicationStore()

type VmNodo = VM & { _nodo: number }

function vuoto() {
  return {
    name: '',
    dest_node_id: null as number | null,
    dest_pool: null as string | null,
    dest_subfolder: 'replica',
    somma_id: 20000,
    suffisso: '-replica',
    keep_snapshots: 0,
    register_vm: true,
    schedule: null as string | null,
    schedule_config: null as ScheduleConfig | null,
  }
}

const f = ref(vuoto())
const vm = ref<VmNodo[]>([])
const caricaVm = ref(false)
const filtro = ref('')
const scelte = ref(new Set<string>())
const righe = ref<RigaLotto[]>([])
const vecchia = ref(false)
const lavora = ref(false)

const nomeDest = computed(() => store.pveNodes.find(n => n.id === f.value.dest_node_id)?.name || '')
const chiave = (v: VmNodo) => `${v._nodo}:${v.vmid}`

const vmVisibili = computed(() => {
  const q = filtro.value.trim().toLowerCase()
  return vm.value.filter(v =>
    v._nodo !== f.value.dest_node_id &&
    (!q || String(v.vmid).includes(q) || (v.name || '').toLowerCase().includes(q) || (v.node || '').toLowerCase().includes(q))
  )
})

const pronto = computed(() => !!f.value.dest_node_id && !!f.value.dest_pool && scelte.value.size > 0)
const bloccate = computed(() => righe.value.filter(r => r.problemi.length).length)
const totaleDischi = computed(() => righe.value.reduce((s, r) => s + (r.dischi?.length || 0), 0))
const totaleSpazio = computed(() => righe.value.reduce((s, r) => s + (r.spazio || 0), 0))
const creabile = computed(() => (!!props.lotto || !!f.value.name.trim()) && righe.value.length > 0 && !vecchia.value && bloccate.value === 0)

function dimensione(b: number) {
  if (!b) return '0'
  const u = ['B', 'K', 'M', 'G', 'T']
  let i = 0
  let v = b
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++ }
  return `${v >= 100 ? Math.round(v) : v.toFixed(1)} ${u[i]}`
}

/** rigenera = la regola è cambiata: id e nomi proposti vanno ricalcolati dal server */
function scaduta(rigenera = false) {
  vecchia.value = true
  if (rigenera) righe.value = []
}

function cambia(v: VmNodo) {
  const k = chiave(v)
  const s = new Set(scelte.value)
  if (s.has(k)) s.delete(k)
  else s.add(k)
  scelte.value = s
  vecchia.value = true
}

function tutteLeVisibili(si: boolean) {
  const s = new Set(scelte.value)
  for (const v of vmVisibili.value) {
    if (si) s.add(chiave(v))
    else s.delete(chiave(v))
  }
  scelte.value = s
  vecchia.value = true
}

function togliRiga(r: RigaLotto) {
  righe.value = righe.value.filter(x => x.vm_id !== r.vm_id)
  const s = new Set(scelte.value)
  s.delete(`${r.source_node_id}:${r.vm_id}`)
  scelte.value = s
  vecchia.value = true
}

function richiesta(): LottoRichiesta {
  const scritte = new Map(righe.value.map(r => [`${r.source_node_id}:${r.vm_id}`, r]))
  return {
    name: f.value.name.trim(),
    lotto_id: props.lotto?.id ?? null,
    dest_node_id: f.value.dest_node_id!,
    dest_pool: f.value.dest_pool,
    dest_subfolder: f.value.dest_subfolder || '',
    somma_id: f.value.somma_id || 0,
    suffisso: f.value.suffisso || '',
    schedule: f.value.schedule,
    schedule_config: f.value.schedule_config,
    keep_snapshots: f.value.keep_snapshots || 0,
    register_vm: f.value.register_vm,
    vm: vm.value.filter(v => scelte.value.has(chiave(v))).map(v => {
      const r = scritte.get(chiave(v))
      return {
        vm_id: Number(v.vmid),
        vm_name: v.name,
        vm_type: v.type || 'qemu',
        source_node_id: v._nodo,
        dest_vm_id: r?.dest_vm_id || null,
        dest_vm_name: r?.dest_vm_name || null,
      }
    }),
  }
}

async function anteprima() {
  lavora.value = true
  try {
    const r = await lottiService.anteprima(richiesta())
    righe.value = r.data.righe
    vecchia.value = false
  } catch (e) {
    toast.error(t('lotto.erroreAnteprima'), errorMessage(e))
  } finally {
    lavora.value = false
  }
}

async function crea() {
  lavora.value = true
  try {
    const r = await lottiService.crea(richiesta())
    if (r.data.non_create) {
      const quali = r.data.vm.filter(v => !v.creata).map(v => `${v.vm_id}: ${v.motivo}`).join(' · ')
      toast.error(t('lotto.creatoInParte', { fatte: r.data.create, no: r.data.non_create }), quali)
    } else {
      toast.success(t('lotto.creato', { n: r.data.create }))
    }
    emit('creato')
    emit('update:visible', false)
  } catch (e) {
    toast.error(t('lotto.erroreCrea'), errorMessage(e))
    anteprima()
  } finally {
    lavora.value = false
  }
}

async function leggiVm() {
  caricaVm.value = true
  const tutte: VmNodo[] = []
  await Promise.all(store.pveNodes.map(async n => {
    try {
      const r = await vmsService.getNodeVMs(n.id)
      for (const v of r.data) tutte.push({ ...v, node: v.node || n.name, _nodo: Number(n.id) })
    } catch {
      /* un nodo che non risponde non ferma l'elenco degli altri */
    }
  }))
  vm.value = tutte.sort((a, b) => Number(a.vmid) - Number(b.vmid))
  caricaVm.value = false
}

watch(() => props.visible, v => {
  if (!v) return
  f.value = vuoto()
  const l = props.lotto
  if (l) {
    Object.assign(f.value, {
      name: l.name, dest_node_id: l.dest_node_id, dest_pool: l.dest_pool || null,
      dest_subfolder: l.dest_subfolder || '', somma_id: l.somma_id, suffisso: l.suffisso || '',
      keep_snapshots: l.keep_snapshots, register_vm: l.register_vm !== false,
      schedule: l.schedule, schedule_config: l.schedule_config || null,
    })
  }
  scelte.value = new Set()
  righe.value = []
  vecchia.value = false
  filtro.value = ''
  leggiVm()
})
</script>

<style scoped>
.lr-blocco { margin-bottom: var(--space-4); }
.lr-blocco h3 { font-size: var(--t-base); font-weight: 600; margin: 0 0 var(--space-2); }
.lr-conta { font-weight: 400; color: var(--color-text-secondary); margin-left: 0.5rem; }
.lr-griglia { display: grid; grid-template-columns: repeat(4, 1fr); gap: var(--space-2) var(--space-3); margin-bottom: var(--space-2); }
.lr-griglia small { color: var(--color-text-secondary); font-size: var(--t-small); }
.lr-spunta { align-self: end; }
.lr-riga-filtri { display: flex; gap: 0.5rem; margin-bottom: 0.5rem; }
.lr-riga-filtri .form-input { max-width: 320px; }
.lr-elenco { max-height: 230px; overflow: auto; border: 1px solid var(--color-border); border-radius: 6px;
  display: grid; grid-template-columns: repeat(3, 1fr); }
.lr-vm { display: flex; gap: 0.5rem; align-items: center; padding: 2px 10px; min-height: 26px; cursor: pointer; }
.lr-vm-scelta { font-weight: 700; }
.lr-nome { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.lr-dove { color: var(--color-text-secondary); font-size: var(--t-small); }
.lr-mono { font-family: var(--font-mono, monospace); }
.lr-vuoto { padding: 1rem; color: var(--color-text-secondary); }
.lr-tabella { width: 100%; border-collapse: collapse; margin-top: var(--space-2); font-size: var(--t-small); }
.lr-tabella th, .lr-tabella td { text-align: left; padding: 3px 8px; border-bottom: 1px solid var(--color-border); vertical-align: top; }
.lr-id { width: 110px; }
.lr-tabella th:nth-child(5), .lr-tabella td:nth-child(5) { width: 30%; }
.lr-tabella td:nth-child(5) .form-input { width: 100%; min-width: 220px; }
.lr-tabella td:nth-child(2), .lr-tabella td:nth-child(3) { white-space: nowrap; }
.lr-bloccata td:first-child { border-left: 4px solid currentColor; }
.lr-problema { font-weight: 700; }
.lr-avviso { font-style: italic; }
.lr-fisso { font-size: 0.85rem; color: var(--color-text-secondary); margin: 0 0 0.6rem; }
.lr-somma { margin-top: 0.6rem; font-size: 0.85rem; }
</style>
