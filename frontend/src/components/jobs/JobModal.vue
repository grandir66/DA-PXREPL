<template>
  <div v-if="visible" class="wiz-overlay">
    <div class="wiz jm-modal">
      <header class="wiz-head">
        <span class="jm-mode" :class="`jm-mode-${form.kind}`">{{ modeLabel }}</span>
        <h2>{{ isEdit ? t('jobModale.modifica', { cosa: kindLabel }) : t('jobModale.nuovo', { cosa: kindLabel }) }}</h2>
        <button class="btn btn-sm btn-icon" @click="onClose" :title="t('comune.chiudi')" :aria-label="t('comune.chiudi')"><Icon name="x" :size="16" /></button>
      </header>

      <nav class="wiz-steps">
        <button
          v-for="(s, i) in steps"
          :key="s.id"
          type="button"
          class="wiz-step"
          :class="{ active: currentStep === i, done: i < currentStep }"
          @click="goTo(i)"
          :disabled="!canJumpTo(i)"
          v-show="!passoSaltato(i)"
        >
          <span class="wiz-step-num">{{ numeroPasso(i) }}</span>
          <span class="wiz-step-label">{{ t(`jobModale.passo.${s.id}`) }}</span>
        </button>
      </nav>

      <section class="wiz-body">
        <!-- ===== Step 1: Identità & sorgente ===== -->
        <div v-show="currentStep === 0" class="jm-section">
          <h3>{{ t('jobModale.origine') }}</h3>
          <div v-if="presetPvesr && !isEdit" class="wiz-warn mb-3">
            <i18n-t keypath="jobModale.importPvesr" tag="span">
              <template #id><code>{{ presetPvesr.id }}</code></template>
            </i18n-t>
          </div>

          <div class="wiz-grid">
            <div class="field">
              <label>{{ t('jobModale.nomeJob') }}</label>
              <input
                v-model="form.name"
                type="text"
                class="form-input"
                :placeholder="t('jobModale.nomeAuto')"
                :disabled="isEdit && lockSource"
              />
            </div>

            <div class="field" v-if="!isEdit">
              <label>{{ t('jobModale.modalita') }}</label>
              <select v-model="form.kind" class="form-input" :disabled="isEdit">
                <option value="syncoid">{{ t('jobModale.optSyncoid') }}</option>
                <option value="pve_native">{{ t('jobModale.optPveNative') }}</option>
                <option value="backup_pbs">{{ t('jobModale.optBackupPbs') }}</option>
                <option value="recovery_pbs">{{ t('jobModale.optRecoveryPbs') }}</option>
              </select>
              <small v-if="form.kind === 'pve_native'" class="wiz-warn">
                <Icon name="alert-triangle" :size="14" />
                <i18n-t keypath="jobModale.notaPveNative" tag="span">
                  <template #completa><strong>{{ t('jobModale.completaOgniVolta') }}</strong></template>
                  <template #viaPbs><em>{{ t('jobModale.tipoBreve.recovery_pbs') }}</em></template>
                </i18n-t>
              </small>
            </div>

            <div class="field">
              <label>{{ t('jobModale.nodoOrigine') }}</label>
              <select
                v-model.number="form.source_node_id"
                class="form-input"
                :disabled="isEdit && lockSource"
                @change="onSourceNodeChange"
              >
                <option :value="null">{{ t('comune.seleziona') }}</option>
                <option v-for="n in store.pveNodes" :key="n.id" :value="n.id">
                  {{ n.name }} <span v-if="!n.is_online">{{ t('comune.nonInLinea') }}</span>
                </option>
              </select>
            </div>

            <div class="field field-full">
              <label>{{ t('jobModale.vm') }}</label>
              <div class="jm-vm-pick">
                <input
                  v-model="vmFilter"
                  type="text"
                  class="form-input"
                  :placeholder="t('jobModale.cercaVm')"
                  :disabled="isEdit && lockSource"
                />
                <button
                  type="button"
                  class="btn btn-secondary btn-icon"
                  @click="reloadVMs"
                  :disabled="!form.source_node_id"
                  :title="t('jobModale.aggiorna')"
                  :aria-label="t('jobModale.aggiorna')"
                >
                  <Icon name="refresh-cw" :size="15" />
                </button>
              </div>

              <div class="jm-vm-list" v-if="filteredVMs.length">
                <button
                  v-for="vm in filteredVMs"
                  :key="String(vm.vmid)"
                  type="button"
                  class="jm-vm-item"
                  :class="{ active: String(form.vm_id) === String(vm.vmid) }"
                  @click="selectVM(vm)"
                  :disabled="isEdit && lockSource"
                >
                  <span class="jm-vm-id">#{{ vm.vmid }}</span>
                  <span class="jm-vm-name">{{ vm.name }}</span>
                  <span class="jm-vm-type" :class="`type-${vm.type}`">{{ vm.type }}</span>
                  <span class="jm-vm-status" :class="`s-${vm.status}`">{{ vm.status }}</span>
                </button>
              </div>
              <div v-else-if="form.source_node_id && !loadingDisks" class="jm-empty">
                {{ t('jobModale.nessunaVm') }}
              </div>
            </div>

            <div class="field field-full" v-if="form.vm_id">
              <label>
                {{ form.kind === 'backup_pbs' ? t('jobModale.dischiBackup') : t('jobModale.dischi') }}
                <InfoTip v-if="form.kind === 'syncoid'" :text="t('jobModale.isoEsclusi')" />
              </label>
              <div v-if="loadingDisks" class="jm-empty">{{ t('jobModale.caricoDischi') }}</div>
              <table v-else-if="vmDisks.length" class="jm-disks">
                <thead>
                  <tr>
                    <th class="jm-disk-check"></th>
                    <th>{{ t('jobModale.disco') }}</th>
                    <th>Storage</th>
                    <th>{{ t('jobModale.datasetVolume') }}</th>
                    <th class="num">{{ t('jobModale.dimensione') }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="d in vmDisks"
                    :key="d.disk_name"
                    :class="{ 'jm-disk-aux': d.replicable === false }"
                  >
                    <td class="jm-disk-check">
                      <input
                        type="checkbox"
                        :checked="selectedDisks.has(d.disk_name)"
                        :disabled="d.replicable === false || !d.dataset"
                        :title="diskSelectTitle(d)"
                        @change="toggleDisk(d.disk_name, ($event.target as HTMLInputElement).checked)"
                      />
                    </td>
                    <td>
                      <code>{{ d.disk_name }}</code>
                      <span v-if="d.is_iso" class="badge badge-outline jm-badge-iso">ISO/CD-ROM</span>
                      <span v-else-if="d.kind === 'cloudinit'" class="badge badge-outline">cloud-init</span>
                    </td>
                    <td>
                      <span class="badge badge-outline">{{ d.storage || '—' }}</span>
                    </td>
                    <td><code class="muted">{{ d.dataset || d.volume || '—' }}</code></td>
                    <td class="num">{{ d.size_bytes ? humanBytes(d.size_bytes) : '—' }}</td>
                  </tr>
                </tbody>
              </table>
              <div v-else class="jm-empty">{{ t('jobModale.nessunDisco') }}</div>
              <div
                v-if="replicationStorageHint && !isEdit"
                class="wiz-warn jm-storage-hint"
              >
                {{ replicationStorageHint.message }}
                <button
                  v-if="replicationStorageHint.suggestKind && replicationStorageHint.suggestKind !== form.kind"
                  type="button"
                  class="btn btn-xs btn-secondary ml-2"
                  @click="form.kind = replicationStorageHint.suggestKind!"
                >
                  {{ t('jobModale.passaA', { tipo: kindShortLabel(replicationStorageHint.suggestKind) }) }}
                </button>
              </div>
            </div>
          </div>
        </div>

        <!-- ===== Step 2: Destinazione ===== -->
        <div v-show="currentStep === 1" class="jm-section">
          <h3>{{ t('jobModale.destinazione') }}</h3>
          <div class="wiz-grid">
            <div class="field" v-if="form.kind !== 'backup_pbs'">
              <label>{{ t('jobModale.nodoDest') }}</label>
              <select
                v-model.number="form.dest_node_id"
                class="form-input"
                @change="onDestNodeChange"
              >
                <option :value="null">{{ t('comune.seleziona') }}</option>
                <option
                  v-for="n in pveDestNodes"
                  :key="n.id"
                  :value="n.id"
                >
                  {{ n.name }}
                </option>
              </select>
            </div>

            <div class="field" v-if="form.kind === 'backup_pbs' || form.kind === 'recovery_pbs'">
              <label>{{ t('jobModale.serverPbs') }}</label>
              <select v-model.number="form.pbs_node_id" class="form-input">
                <option :value="null">{{ t('comune.seleziona') }}</option>
                <option v-for="n in store.pbsNodes" :key="n.id" :value="n.id">
                  {{ n.name }}
                </option>
              </select>
            </div>

            <div class="field" v-if="form.kind === 'syncoid'">
              <label>{{ t('jobModale.storageZfsDest') }}</label>
              <StoragePicker
                v-model="form.dest_pool"
                :node-id="form.dest_node_id"
                :node-name="destNodeName"
                type="zfs"
                @loaded="onDestStoragesLoaded"
              />
            </div>

            <div class="field" v-if="form.kind === 'syncoid'">
              <label>{{ t('jobModale.sottocartella') }}</label>
              <input
                v-model="form.dest_subfolder"
                type="text"
                class="form-input"
                placeholder="replica"
              />
              <small>
                <i18n-t keypath="jobModale.anteprimaDest" tag="span">
                  <template #dataset><code>{{ syncoidDestPreview.zfsPath }}/vm-XXX-disk-N</code></template>
                  <template #storage><code>{{ syncoidDestPreview.storageName }}</code></template>
                </i18n-t>
              </small>
            </div>

            <div class="field field-full" v-if="form.kind === 'backup_pbs' || form.kind === 'recovery_pbs'">
              <label>{{ t('jobModale.datastorePbs') }}</label>
              <input
                v-model="form.pbs_datastore"
                type="text"
                class="form-input"
                list="jm-datastore-pbs"
                :placeholder="t('jobModale.datastoreVuoto')"
              />
              <datalist id="jm-datastore-pbs">
                <option v-for="d in datastoreNoti" :key="d" :value="d" />
              </datalist>
              <small v-if="datastoreNoti.length">{{ t('jobModale.datastoreNoti', { elenco: datastoreNoti.join(', ') }) }}</small>
            </div>

            <div class="field field-full" v-if="form.kind === 'pve_native'">
              <label>{{ t('jobModale.storageDestRipristino') }} <InfoTip :text="t('jobModale.storageDestNota')" /></label>
              <StoragePicker
                :model-value="form.registration.dest_storage"
                :node-id="form.dest_node_id"
                :node-name="destNodeName"
                type="any"
                @update:model-value="(v: string) => { form.registration.dest_storage = v || null }"
              />
            </div>

            <!-- recovery_pbs: anche storage di restore lato dest PVE -->
            <div class="field field-full" v-if="form.kind === 'recovery_pbs'">
              <label>{{ t('jobModale.storageRipristino') }} <InfoTip :text="t('jobModale.storageRipristinoNota')" /></label>
              <StoragePicker
                v-model="form.restore_storage"
                :node-id="form.dest_node_id"
                :node-name="destNodeName"
                type="any"
              />
            </div>
          </div>
        </div>

        <!-- ===== Step 3: Registrazione VM ===== -->
        <div v-show="currentStep === 2" class="jm-section">
          <h3>{{ t('jobModale.registrazione') }} <InfoTip :text="t('jobModale.registrazioneAiuto', { attivo: t('jobModale.attivo') })" /></h3>
          <VMRegistrationFields
            v-model="form.registration"
            :dest-node-id="form.dest_node_id"
            :dest-node-name="destNodeName"
            :source-vmid="form.vm_id"
            :source-vm-name="form.vm_name"
            :storage-type="form.kind === 'syncoid' ? 'zfs' : 'any'"
            :hide-storage="form.kind === 'syncoid' || form.kind === 'pve_native'"
            :show-start-vm="form.kind === 'recovery_pbs'"
            :show-overwrite="form.kind === 'recovery_pbs'"
          />
        </div>

        <p v-if="currentStep === 1 && doppioni.length" class="wiz-warn">
          <Icon name="alert-triangle" :size="14" /> {{ t('jobModale.doppione', { job: doppioni.join(', ') }) }}
        </p>

        <!-- ===== Step 4: Pianificazione ===== -->
        <div v-show="currentStep === 3" class="jm-section">
          <h3>{{ t('jobModale.pianificazione') }}</h3>
          <ScheduleEditor v-model="form.schedule_config" @cron="form.schedule = $event" />
        </div>

        <!-- ===== Step 5: Avanzate & Notifiche ===== -->
        <div v-show="currentStep === 4" class="jm-section">
          <dl class="wiz-riep">
            <dt>{{ t('jobModale.riepTipo') }}</dt><dd>{{ kindLabel }}</dd>
            <dt>{{ t('jobModale.riepVm') }}</dt><dd>#{{ form.vm_id }} {{ form.vm_name || '' }} · {{ store.nodeById(form.source_node_id || undefined)?.name || '—' }}</dd>
            <dt>{{ t('jobModale.riepDest') }}</dt><dd>{{ riepilogoDestinazione }}</dd>
            <dt>{{ t('jobModale.riepPianificazione') }}</dt><dd>{{ cronToHuman(form.schedule) }}</dd>
          </dl>
          <h3>{{ t('jobModale.notifiche') }}</h3>
          <div class="wiz-grid">
            <div class="field">
              <label>{{ t('jobModale.quando') }}</label>
              <select v-model="form.notify_mode" class="form-input">
                <option value="daily">{{ t('jobModale.nDaily') }}</option>
                <option value="failure">{{ t('jobModale.nFailure') }}</option>
                <option value="always">{{ t('jobModale.nAlways') }}</option>
                <option value="never">{{ t('jobModale.nNever') }}</option>
              </select>
            </div>
            <div class="field">
              <label>{{ t('jobModale.oggetto') }}</label>
              <input v-model="form.notify_subject" type="text" class="form-input" />
            </div>
          </div>

          <details class="fold" :open="form.kind === 'pve_native'">
          <summary>{{ t('jobModale.avanzate') }}</summary>
          <div class="fold-body wiz-grid">
            <template v-if="form.kind === 'syncoid'">
              <div class="field">
                <label>{{ t('jobModale.compressione') }}</label>
                <select v-model="form.compress" class="form-input">
                  <option value="lz4">lz4 ({{ t('comune.consigliato') }})</option>
                  <option value="zstd">zstd</option>
                  <option value="gzip">gzip</option>
                  <option value="none">{{ t('comune.nessuna') }}</option>
                </select>
              </div>
              <div class="field">
                <label>mbuffer</label>
                <input v-model="form.mbuffer_size" class="form-input" placeholder="128M" />
              </div>
              <div class="field">
                <label>{{ t('jobModale.snapshotDaTenere') }} <InfoTip :text="t('jobModale.soloUltima')" /></label>
                <input
                  v-model.number="form.keep_snapshots"
                  type="number"
                  min="0"
                  max="365"
                  class="form-input"
                />
              </div>
              <div class="field-full wiz-checks">
                <label class="checkbox-row">
                  <input type="checkbox" v-model="form.recursive" />
                  <span>{{ t('jobModale.ricorsiva') }}</span>
                </label>
                <label class="checkbox-row">
                  <input type="checkbox" v-model="form.resync_dopo_migrazione" />
                  <span>{{ t('jobModale.resync') }}</span>
                  <InfoTip :text="t('jobModale.resyncNota', { live: t('jobModale.live') })" />
                </label>
              </div>
            </template>

            <template v-if="form.kind === 'pve_native'">
              <div class="field">
                <label>{{ t('jobModale.compressioneVzdump') }}</label>
                <select v-model="form.pve_compress" class="form-input">
                  <option value="zstd">zstd ({{ t('comune.consigliato') }})</option>
                  <option value="lzo">lzo ({{ t('jobModale.veloce') }})</option>
                  <option value="gzip">gzip</option>
                  <option value="none">{{ t('comune.nessuna') }}</option>
                </select>
              </div>
              <div class="field">
                <label>{{ t('jobModale.cartellaDump') }} <InfoTip :text="t('jobModale.cartellaDumpNota')" /></label>
                <input v-model="form.dump_dir" class="form-input" placeholder="/var/lib/vz/dump" />
              </div>
              <div class="field">
                <label>{{ t('jobModale.limiteBanda') }}</label>
                <input
                  v-model.number="form.bandwidth_limit_kb"
                  type="number"
                  min="0"
                  class="form-input"
                  :placeholder="t('jobModale.nessunLimite')"
                />
              </div>
              <div class="field-full wiz-checks">
                <label class="checkbox-row">
                  <input type="checkbox" v-model="form.replace_existing" />
                  <span>{{ t('jobModale.sovrascrivi') }}</span>
                  <InfoTip :text="t('jobModale.sovrascriviNota')" />
                </label>
                <label class="checkbox-row">
                  <input type="checkbox" v-model="form.cleanup_after" />
                  <span>{{ t('jobModale.rimuoviArchivio') }}</span>
                </label>
              </div>
              <div class="field field-full">
                <small class="wiz-warn">
                  <Icon name="alert-triangle" :size="14" />
                  <i18n-t keypath="jobModale.notaCompleta" tag="span">
                    <template #titolo><strong>{{ t('jobModale.notaCompletaTitolo') }}</strong></template>
                  </i18n-t>
                </small>
              </div>
            </template>

            <template v-if="form.kind === 'backup_pbs' || form.kind === 'recovery_pbs'">
              <div class="field">
                <label>{{ t('jobModale.modoBackup') }}</label>
                <select v-model="form.backup_mode" class="form-input">
                  <option value="snapshot">{{ t('jobModale.aCaldo') }}</option>
                  <option value="suspend">suspend</option>
                  <option value="stop">stop</option>
                </select>
              </div>
              <div class="field">
                <label>{{ t('jobModale.compressioneBackup') }}</label>
                <select v-model="form.backup_compress" class="form-input">
                  <option value="zstd">zstd</option>
                  <option value="lzo">lzo</option>
                  <option value="gzip">gzip</option>
                  <option value="none">{{ t('comune.nessuna') }}</option>
                </select>
              </div>
              <div class="field">
                <label>{{ t('jobModale.copieDaTenere') }}</label>
                <input v-model.number="form.keep_last" type="number" min="1" class="form-input" />
              </div>
            </template>
          </div>
          </details>
        </div>
      </section>

      <div v-if="submitError" class="wiz-error">
        {{ submitError }}
      </div>

      <footer class="wiz-foot">
        <span v-if="!canAdvance && advanceBlockReason" class="wiz-foot-hint is-warn">▲ {{ advanceBlockReason }}</span>
        <span v-else-if="form.vm_id" class="wiz-foot-hint">
          #{{ form.vm_id }} {{ form.vm_name || '' }}<template v-if="form.schedule"> · {{ cronToHuman(form.schedule) }}</template>
        </span>
        <button class="btn btn-secondary btn-sm" @click="onClose">{{ t('comune.annulla') }}</button>
        <button class="btn btn-secondary btn-sm" :disabled="currentStep === 0" @click="prev">
          <Icon name="chevron-left" :size="14" /> {{ t('comune.indietro') }}
        </button>
        <button
          v-if="currentStep < steps.length - 1"
          class="btn btn-primary btn-sm"
          :disabled="!canAdvance"
          @click="next"
        >
          {{ t('comune.avanti') }} <Icon name="chevron-right" :size="14" />
        </button>
        <button v-else class="btn btn-primary btn-sm" :disabled="!canSubmit || saving" @click="submit">
          <Icon name="check" :size="14" />
          <span v-if="saving">{{ t('comune.salvataggio') }}</span>
          <span v-else>{{ isEdit ? t('jobModale.salvaModifiche') : t('jobModale.creaJob') }}</span>
        </button>
      </footer>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useReplicationStore, type JobKind, type UnifiedJob } from '../../stores/replication'
import vmsService, { type VM } from '../../services/vms'
import apiClient from '../../services/api'
import syncJobsService from '../../services/syncJobs'
import recoveryJobsService from '../../services/recoveryJobs'
import type { ScheduleConfig } from '../../services/schedule'
import Icon from '../ui/Icon.vue'
import InfoTip from '../ui/InfoTip.vue'
import StoragePicker from './StoragePicker.vue'
import VMRegistrationFields, { type VMRegistration } from './VMRegistrationFields.vue'
import ScheduleEditor from './ScheduleEditor.vue'
import { useI18n } from 'vue-i18n'
import { normalizeZfsReplicaDest } from '../../utils/zfsNaming'
import { cronToHuman } from '../../utils/cronHuman'
import pbsStatoService from '../../services/pbsStato'

interface DiskInfo {
  disk_name: string
  storage?: string
  dataset?: string
  volume?: string
  size_bytes?: number
  replicable?: boolean
  is_iso?: boolean
  kind?: string
}

interface FormState {
  kind: JobKind
  name: string
  source_node_id: number | null
  vm_id: number | null
  vm_name: string | null
  vm_type: 'qemu' | 'lxc'

  dest_node_id: number | null
  pbs_node_id: number | null
  dest_pool: string | null         // syncoid
  dest_subfolder: string | null    // syncoid
  pbs_datastore: string | null     // backup/recovery
  restore_storage: string | null   // recovery_pbs

  registration: VMRegistration
  schedule_config: ScheduleConfig | null
  schedule: string | null

  // syncoid advanced
  compress: string
  mbuffer_size: string
  recursive: boolean
  resync_dopo_migrazione: boolean
  keep_snapshots: number

  // pbs advanced
  backup_mode: 'snapshot' | 'stop' | 'suspend'
  backup_compress: 'zstd' | 'lzo' | 'gzip' | 'none'
  keep_last: number

  // notifiche
  notify_mode: 'daily' | 'always' | 'failure' | 'never'
  notify_subject: string | null

  // pve_native advanced
  dump_dir: string
  bandwidth_limit_kb: number | null
  pve_compress: 'zstd' | 'lzo' | 'gzip' | 'none'
  cleanup_after: boolean
  replace_existing: boolean
}

interface PresetVm {
  vmid: number | string
  name?: string | null
  type?: 'qemu' | 'lxc' | string
  node_id?: number | string
}

interface PresetPvesr {
  vm: number | null
  vm_name?: string | null
  vm_type?: string | null
  source_node_id?: number | null
  target_node_id?: number | null
  schedule?: string | null
  comment?: string | null
  id?: string
}

const props = withDefaults(
  defineProps<{
    visible: boolean
    mode?: JobKind
    job?: UnifiedJob | null
    presetVm?: PresetVm | null
    presetPvesr?: PresetPvesr | null
  }>(),
  {
    mode: 'syncoid',
    job: null,
    presetVm: null,
    presetPvesr: null,
  }
)
const emit = defineEmits<{
  (e: 'update:visible', v: boolean): void
  (e: 'saved', job: any): void
}>()

const store = useReplicationStore()

const isEdit = computed(() => !!props.job)
const presetPvesr = computed(() => props.presetPvesr)
const lockSource = computed(() => isEdit.value)

const { t } = useI18n()

const steps = [{ id: 'source' }, { id: 'dest' }, { id: 'reg' }, { id: 'sched' }, { id: 'adv' }]
const currentStep = ref(0)

const form = ref<FormState>(emptyForm(props.mode))

const vmFilter = ref('')
const vmDisks = ref<DiskInfo[]>([])
const selectedDisks = ref<Set<string>>(new Set())
const loadingDisks = ref(false)

const replicationStorageHint = computed(() => {
  if (isEdit.value || !vmDisks.value.length) return null
  if (!['syncoid', 'recovery_pbs', 'pve_native'].includes(form.value.kind)) return null
  const disks = vmDisks.value.filter(
    d => d.replicable !== false && !d.is_iso && d.kind !== 'cloudinit',
  )
  if (!disks.length) return null
  const zfsDisks = disks.filter(d => !!d.dataset)
  const nonZfs = disks.length - zfsDisks.length
  if (nonZfs > 0 && form.value.kind === 'syncoid') {
    return {
      message:
        t('jobModale.suggNonZfs'),
      suggestKind: 'recovery_pbs' as JobKind,
    }
  }
  if (zfsDisks.length === disks.length && disks.length > 0 && form.value.kind === 'recovery_pbs') {
    return {
      message:
        t('jobModale.suggTuttoZfs'),
      suggestKind: 'syncoid' as JobKind,
    }
  }
  if (nonZfs > 0 && form.value.kind === 'pve_native') {
    return {
      message:
        t('jobModale.suggPveNonZfs'),
      suggestKind: 'recovery_pbs' as JobKind,
    }
  }
  return null
})

function kindShortLabel(k: JobKind): string {
  return t(`jobModale.tipoBreve.${k}`)
}

const saving = ref(false)
const submitError = ref<string | null>(null)

function emptyForm(kind: JobKind): FormState {
  return {
    kind,
    name: '',
    source_node_id: null,
    vm_id: null,
    vm_name: null,
    vm_type: 'qemu',
    dest_node_id: null,
    pbs_node_id: null,
    dest_pool: null,
    dest_subfolder: 'replica',
    pbs_datastore: null,
    restore_storage: null,
    registration: {
      register_vm: true,
      dest_vm_id: null,
      dest_vm_name: null,
      dest_vm_name_suffix: null,
      dest_storage: null,
      bridge: null,
      vlan: null,
      force_cpu_host: true,
      start_vm: false,
      overwrite_existing: true,
    },
    schedule_config: { kind: 'manual' },
    schedule: null,
    compress: 'lz4',
    mbuffer_size: '128M',
    recursive: false,
    resync_dopo_migrazione: false,
    keep_snapshots: 0,
    backup_mode: 'snapshot',
    backup_compress: 'zstd',
    keep_last: 7,
    notify_mode: 'daily',
    notify_subject: null,
    // pve_native
    dump_dir: '/var/lib/vz/dump',
    bandwidth_limit_kb: null,
    pve_compress: 'zstd',
    cleanup_after: true,
    replace_existing: false,
  }
}

function hydrateFromJob(j: UnifiedJob) {
  const f = emptyForm(j.kind)
  f.name = j.name || ''
  f.source_node_id = (j.source_node_id ?? null) as any
  f.vm_id = (j.vm_id == null ? null : Number(j.vm_id)) as any
  f.vm_name = j.vm_name || null
  f.vm_type = (j.vm_type as any) || 'qemu'
  f.dest_node_id = (j.dest_node_id ?? null) as any
  f.pbs_node_id = (j.pbs_node_id ?? null) as any
  f.pbs_datastore = j.pbs_datastore ?? null

  // Da raw, gli specifici per tipo
  const r = j.raw || {}
  if (j.kind === 'syncoid') {
    f.dest_pool = r.dest_dataset?.split('/')[0] || null
    f.dest_subfolder = r.dest_subfolder || null
    f.compress = r.compress || 'lz4'
    f.mbuffer_size = r.mbuffer_size || '128M'
    f.recursive = !!r.recursive
    f.resync_dopo_migrazione = !!r.resync_dopo_migrazione
    f.keep_snapshots = r.keep_snapshots ?? 0
    f.registration.dest_storage = r.dest_storage ?? null
    f.registration.dest_vm_id = r.dest_vm_id ?? null
    f.registration.dest_vm_name = r.dest_vm_name ?? null
    f.registration.dest_vm_name_suffix = r.dest_vm_name_suffix ?? null
    f.registration.bridge = r.dest_bridge ?? null
    f.registration.vlan = r.dest_vlan ?? null
    f.registration.register_vm = r.register_vm ?? true
    f.registration.force_cpu_host = r.force_cpu_host ?? true
  } else if (j.kind === 'backup_pbs') {
    f.backup_mode = r.backup_mode || 'snapshot'
    f.backup_compress = r.backup_compress || 'zstd'
    f.keep_last = r.keep_last ?? 7
  } else if (j.kind === 'recovery_pbs') {
    f.backup_mode = r.backup_mode || 'snapshot'
    f.backup_compress = r.backup_compress || 'zstd'
    f.restore_storage = r.dest_storage ?? null
    f.registration.dest_vm_id = r.dest_vm_id ?? null
    f.registration.dest_vm_name_suffix = r.dest_vm_name_suffix ?? null
    f.registration.start_vm = !!r.restore_start_vm
    f.registration.overwrite_existing = r.overwrite_existing !== false
  } else if (j.kind === 'pve_native') {
    f.dump_dir = r.dump_dir || '/var/lib/vz/dump'
    f.bandwidth_limit_kb = r.bandwidth_limit_kb ?? null
    f.pve_compress = (r.pve_compress as any) || 'zstd'
    f.cleanup_after = r.cleanup_after !== false
    f.replace_existing = !!r.replace_existing
    f.registration.dest_storage = r.dest_storage ?? null
    f.registration.dest_vm_id = r.dest_vm_id ?? null
    f.registration.dest_vm_name = r.dest_vm_name ?? null
    f.registration.dest_vm_name_suffix = r.dest_vm_name_suffix ?? null
    f.registration.bridge = r.dest_bridge ?? null
    f.registration.vlan = r.dest_vlan ?? null
    f.registration.register_vm = r.register_vm ?? true
    f.registration.force_cpu_host = r.force_cpu_host ?? true
  }

  f.schedule = j.schedule ?? null
  f.schedule_config =
    j.schedule_config && j.schedule_config.kind
      ? (j.schedule_config as ScheduleConfig)
      : { kind: 'manual' }
  f.notify_mode = r.notify_mode || 'daily'
  f.notify_subject = r.notify_subject ?? null
  return f
}

watch(
  () => props.visible,
  async v => {
    if (!v) return
    submitError.value = null
    currentStep.value = 0
    await store.fetchNodes(true)
    if (props.job) {
      form.value = hydrateFromJob(props.job)
    } else {
      form.value = emptyForm(props.mode)
      if (props.presetVm && props.presetVm.node_id != null && props.presetVm.vmid != null) {
        form.value.source_node_id = Number(props.presetVm.node_id) as any
        form.value.vm_id = Number(props.presetVm.vmid) as any
        form.value.vm_name = props.presetVm.name || null
        form.value.vm_type = (props.presetVm.type as any) || 'qemu'
      } else if (props.presetPvesr?.vm && props.presetPvesr.source_node_id) {
        form.value.kind = 'syncoid'
        form.value.source_node_id = props.presetPvesr.source_node_id
        form.value.vm_id = props.presetPvesr.vm
        form.value.vm_name = props.presetPvesr.vm_name || null
        form.value.vm_type = (props.presetPvesr.vm_type as any) || 'qemu'
        form.value.dest_node_id = props.presetPvesr.target_node_id ?? null
        form.value.schedule = props.presetPvesr.schedule || null
        form.value.name =
          props.presetPvesr.comment?.trim() ||
          `VM-${props.presetPvesr.vm} (da pvesr ${props.presetPvesr.id || ''})`.trim()
      }
    }
    if (form.value.source_node_id) reloadVMs()
    if (!form.value.pbs_node_id && store.pbsNodes.length === 1 && (form.value.kind === 'backup_pbs' || form.value.kind === 'recovery_pbs')) {
      form.value.pbs_node_id = store.pbsNodes[0]!.id as any
    }
    void caricaDatastore()
    if (form.value.vm_id && form.value.source_node_id) loadDisks()
  }
)

function onDestNodeChange() {
  form.value.dest_pool = null
  form.value.registration.dest_storage = null
  form.value.restore_storage = null
}

function onDestStoragesLoaded(storages: Array<{ storage?: string; type?: string }>) {
  if (form.value.kind !== 'syncoid' || form.value.dest_pool) return
  const zfs = storages
    .filter(s => ['zfs', 'zfspool'].includes((s.type || '').toLowerCase()))
    .map(s => s.storage)
    .filter(Boolean) as string[]
  if (zfs.includes('ZFS-LARGE')) {
    form.value.dest_pool = 'ZFS-LARGE'
    if (!form.value.dest_subfolder) form.value.dest_subfolder = 'replica'
    return
  }
  if (zfs.length === 1) form.value.dest_pool = zfs[0]!
}

/** Allinea pool/subfolder evitando nomi ridondanti (es. ZFS-LARGE-replica + replica). */
function applySyncoidDestNormalization() {
  if (form.value.kind !== 'syncoid' || !form.value.dest_pool) return
  const n = normalizeZfsReplicaDest(
    form.value.dest_pool,
    form.value.dest_subfolder,
    form.value.registration.dest_storage,
  )
  form.value.dest_pool = n.pool
  form.value.dest_subfolder = n.subfolder || ''
}

watch(
  () => [form.value.dest_pool, form.value.dest_subfolder] as const,
  () => applySyncoidDestNormalization(),
)

const syncoidDestPreview = computed(() => {
  if (form.value.kind !== 'syncoid') {
    return { zfsPath: '', storageName: '' }
  }
  const n = normalizeZfsReplicaDest(
    form.value.dest_pool,
    form.value.dest_subfolder,
    form.value.registration.dest_storage || form.value.dest_pool,
  )
  return { zfsPath: n.zfsPath || '<pool>', storageName: n.storageName || '—' }
})

const filteredVMs = computed(() => {
  const list = (form.value.source_node_id
    ? store.vmsByNode(form.value.source_node_id)
    : []
  ).slice().sort((a, b) => Number(a.vmid) - Number(b.vmid))
  const q = vmFilter.value.trim().toLowerCase()
  if (!q) return list.slice(0, 50)
  return list
    .filter(
      v =>
        String(v.vmid).includes(q) ||
        (v.name || '').toLowerCase().includes(q)
    )
    .slice(0, 50)
})

const pveDestNodes = computed(() =>
  store.pveNodes.filter(n => n.id !== form.value.source_node_id)
)
const destNodeName = computed(
  () => store.nodeById(form.value.dest_node_id || undefined)?.name || ''
)

const modeLabel = computed(() => {
  switch (form.value.kind) {
    case 'syncoid':
    case 'pve_native':
    case 'backup_pbs':
    case 'recovery_pbs':
      return t(`jobModale.modo.${form.value.kind}`)
  }
})
const kindLabel = computed(() => {
  switch (form.value.kind) {
    case 'syncoid':
    case 'pve_native':
    case 'backup_pbs':
    case 'recovery_pbs':
      return t(`jobModale.tipo.${form.value.kind}`)
  }
})

// Numero mostrato: i passi saltati non lasciano buchi (1, 2, 3, 4).
function numeroPasso(i: number) {
  return steps.slice(0, i + 1).filter((_, k) => !passoSaltato(k)).length
}

// Datastore letti dai PBS (se la lettura è accesa): si offrono, il campo resta libero.
const datastorePerPbs = ref<Record<number, string[]>>({})
async function caricaDatastore() {
  try {
    const r = await pbsStatoService.stato()
    const m: Record<number, string[]> = {}
    for (const d of r.data.datastores || []) (m[d.node_id] ||= []).push(d.datastore)
    datastorePerPbs.value = m
  } catch {
    datastorePerPbs.value = {}
  }
}
const datastoreNoti = computed(() => datastorePerPbs.value[form.value.pbs_node_id || 0] || [])

// Stessa VM, stesso tipo, stessa destinazione: quasi sempre è una svista.
const doppioni = computed(() => {
  if (isEdit.value || !form.value.vm_id) return []
  const f = form.value
  const dest = f.kind === 'backup_pbs' ? f.pbs_node_id : f.dest_node_id
  if (!dest) return []
  return store.jobs
    .filter(j =>
      j.kind === f.kind && Number(j.vm_id) === Number(f.vm_id) &&
      Number(j.source_node_id) === Number(f.source_node_id) &&
      Number(f.kind === 'backup_pbs' ? j.pbs_node_id : j.dest_node_id) === Number(dest))
    .map(j => j.name)
    .filter((n, i, a) => a.indexOf(n) === i)
})

const riepilogoDestinazione = computed(() => {
  const f = form.value
  const pbs = store.nodeById(f.pbs_node_id || undefined)?.name
  const nodo = store.nodeById(f.dest_node_id || undefined)?.name
  if (f.kind === 'backup_pbs') return [pbs, f.pbs_datastore].filter(Boolean).join(' · ') || '—'
  if (f.kind === 'recovery_pbs') return [nodo, pbs && `PBS ${pbs}`, f.restore_storage].filter(Boolean).join(' · ') || '—'
  if (f.kind === 'syncoid') return [nodo, syncoidDestPreview.value.zfsPath].filter(Boolean).join(' · ') || '—'
  return [nodo, f.registration.dest_storage].filter(Boolean).join(' · ') || '—'
})

const canAdvance = computed(() => {
  if (currentStep.value === 0) {
    if (!form.value.source_node_id || !form.value.vm_id) return false
    if (form.value.kind === 'syncoid' && vmDisks.value.length && !loadingDisks.value) {
      const selected = vmDisks.value.filter(
        d => selectedDisks.value.has(d.disk_name) && d.dataset && d.replicable !== false
      )
      if (!selected.length) return false
    }
    return true
  }
  if (currentStep.value === 1) {
    if (form.value.kind === 'syncoid')
      return !!(form.value.dest_node_id && form.value.dest_pool)
    if (form.value.kind === 'pve_native')
      return !!(form.value.dest_node_id && form.value.registration.dest_storage)
    if (form.value.kind === 'backup_pbs') return !!form.value.pbs_node_id
    if (form.value.kind === 'recovery_pbs')
      return !!(form.value.dest_node_id && form.value.pbs_node_id)
  }
  return true
})

const advanceBlockReason = computed(() => {
  if (canAdvance.value) return null
  if (currentStep.value === 0) {
    if (!form.value.source_node_id) return t('jobModale.selNodoOrigine')
    if (!form.value.vm_id) return t('jobModale.selVm')
    if (form.value.kind === 'syncoid' && vmDisks.value.length && !loadingDisks.value) {
      const selected = vmDisks.value.filter(
        d => selectedDisks.value.has(d.disk_name) && d.dataset && d.replicable !== false
      )
      if (!selected.length) return t('jobModale.selDisco')
    }
    return null
  }
  if (currentStep.value === 1) {
    if (form.value.kind === 'backup_pbs') {
      return form.value.pbs_node_id ? null : t('jobModale.selPbs')
    }
    if (!form.value.dest_node_id) return t('jobModale.selNodoDest')
    if (form.value.kind === 'syncoid' && !form.value.dest_pool) {
      return t('jobModale.selStorageZfs')
    }
    if (form.value.kind === 'pve_native' && !form.value.registration.dest_storage) {
      return t('jobModale.selStorageRipristino')
    }
    if (form.value.kind === 'recovery_pbs' && !form.value.pbs_node_id) {
      return t('jobModale.selPbs')
    }
  }
  return null
})
const canSubmit = computed(() => canAdvance.value && !!form.value.vm_id)

function canJumpTo(i: number) {
  if (i <= currentStep.value) return true
  // permetti di saltare avanti solo se i step precedenti sono validi
  return canAdvance.value
}

// Il solo backup verso PBS non crea nessuna VM sulla destinazione: il passo
// «Registrazione VM» non lo riguarda e si salta (10/12/2026).
function passoSaltato(i: number) {
  return steps[i]?.id === 'reg' && form.value.kind === 'backup_pbs'
}
function next() {
  if (!canAdvance.value) return
  let i = Math.min(steps.length - 1, currentStep.value + 1)
  if (passoSaltato(i)) i += 1
  currentStep.value = i
}
function prev() {
  let i = Math.max(0, currentStep.value - 1)
  if (passoSaltato(i)) i -= 1
  currentStep.value = i
}
function goTo(i: number) {
  if (canJumpTo(i) && !passoSaltato(i)) currentStep.value = i
}

async function reloadVMs() {
  if (!form.value.source_node_id) return
  try {
    await store.fetchNodes()
    const r = await vmsService.getNodeVMs(form.value.source_node_id)
    // L'endpoint /nodes/{id}/vms NON include node_id nel payload — va aggiunto
    // qui altrimenti vmsByNode() del store le scarta tutte (filtra per node_id).
    const nodeId = Number(form.value.source_node_id)
    const fresh = (r.data as VM[]).map(v => ({ ...v, node_id: nodeId }))
    const others = store.vms.filter(v => Number(v.node_id || 0) !== nodeId)
    store.$patch({ vms: [...others, ...fresh] })
  } catch (e) {
    // ignore: il filtro mostrerà semplicemente lista vuota
  }
}

function selectVM(vm: VM) {
  form.value.vm_id = Number(vm.vmid)
  form.value.vm_name = vm.name || null
  form.value.vm_type = (vm.type as any) || 'qemu'
  loadDisks()
}

async function loadDisks() {
  if (!form.value.source_node_id || !form.value.vm_id) return
  loadingDisks.value = true
  try {
    const r = await apiClient.get(
      `/vms/node/${form.value.source_node_id}/vm/${form.value.vm_id}/full-details?vm_type=${form.value.vm_type}`
    )
    const data: any = r.data || {}
    const disks: DiskInfo[] = (data.disks || data.disks_info || []).map((d: any) => ({
      disk_name: d.disk_name || d.name || d.disk,
      storage: d.storage,
      dataset: d.dataset,
      volume: d.volume,
      size_bytes: d.size_bytes ?? d.size,
      replicable: d.replicable !== false,
      is_iso: !!d.is_iso,
      kind: d.kind,
    }))
    vmDisks.value = disks
    initDiskSelection(disks)
  } catch {
    vmDisks.value = []
    selectedDisks.value = new Set()
  } finally {
    loadingDisks.value = false
  }
}

function initDiskSelection(disks: DiskInfo[]) {
  selectedDisks.value = new Set(
    disks
      .filter(d => d.replicable !== false && d.dataset)
      .map(d => d.disk_name)
  )
}

function toggleDisk(name: string, checked: boolean) {
  const next = new Set(selectedDisks.value)
  if (checked) next.add(name)
  else next.delete(name)
  selectedDisks.value = next
}

function diskSelectTitle(d: DiskInfo): string {
  if (d.is_iso) return t('jobModale.discoIso')
  if (d.kind === 'cloudinit') return t('jobModale.discoCloudinit')
  if (!d.dataset) return t('jobModale.discoNoZfs')
  return t('jobModale.discoIncludi')
}

function onSourceNodeChange() {
  form.value.vm_id = null
  form.value.vm_name = null
  vmDisks.value = []
  selectedDisks.value = new Set()
  reloadVMs()
}

function humanBytes(v: any) {
  if (v == null) return '—'
  const n = Number(v)
  if (!Number.isFinite(n)) return String(v)
  const u = ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB']
  let i = 0
  let x = n
  while (x >= 1024 && i < u.length - 1) {
    x /= 1024
    i++
  }
  return `${x.toFixed(x < 10 && i > 0 ? 1 : 0)} ${u[i]}`
}

function buildSyncoidPayload() {
  const normalized = normalizeZfsReplicaDest(
    form.value.dest_pool,
    form.value.dest_subfolder,
    form.value.registration.dest_storage || form.value.dest_pool,
  )
  const selected = vmDisks.value.filter(
    d => selectedDisks.value.has(d.disk_name) && d.dataset && d.replicable !== false
  )
  const payload: Record<string, unknown> = {
    vm_id: form.value.vm_id,
    vm_type: form.value.vm_type,
    vm_name: form.value.vm_name,
    source_node_id: form.value.source_node_id,
    dest_node_id: form.value.dest_node_id,
    dest_pool: normalized.pool,
    dest_subfolder: normalized.subfolder || '',
    dest_storage: normalized.storageName,
    dest_vm_id: form.value.registration.dest_vm_id,
    dest_vm_name: form.value.registration.dest_vm_name,
    dest_vm_name_suffix: form.value.registration.dest_vm_name_suffix,
    dest_bridge: form.value.registration.bridge,
    dest_vlan: form.value.registration.vlan,
    force_cpu_host: form.value.registration.force_cpu_host !== false,
    schedule: form.value.schedule,
    schedule_config: form.value.schedule_config,
    compress: form.value.compress,
    recursive: form.value.recursive,
    resync_dopo_migrazione: form.value.resync_dopo_migrazione,
    register_vm: form.value.registration.register_vm,
    keep_snapshots: form.value.keep_snapshots,
    sync_method: 'syncoid',
  }
  if (selected.length) {
    payload.disks = selected.map(d => ({
      disk_name: d.disk_name,
      storage: d.storage,
      volume: d.volume,
      dataset: d.dataset,
      size_bytes: d.size_bytes,
      replicable: true,
    }))
  }
  return payload
}

function buildPveNativePayload() {
  return {
    vm_id: form.value.vm_id,
    vm_type: form.value.vm_type,
    vm_name: form.value.vm_name,
    source_node_id: form.value.source_node_id,
    dest_node_id: form.value.dest_node_id,
    // ZFS-specific: ignorato per pve_native, mandiamo None
    dest_pool: null,
    dest_subfolder: '',
    dest_storage: form.value.registration.dest_storage,
    dest_vm_id: form.value.registration.dest_vm_id,
    dest_vm_name: form.value.registration.dest_vm_name,
    dest_vm_name_suffix: form.value.registration.dest_vm_name_suffix,
    dest_bridge: form.value.registration.bridge,
    dest_vlan: form.value.registration.vlan,
    force_cpu_host: form.value.registration.force_cpu_host !== false,
    schedule: form.value.schedule,
    schedule_config: form.value.schedule_config,
    register_vm: form.value.registration.register_vm,
    keep_snapshots: 0,
    sync_method: 'pve_native',
    // pve_native specific
    dump_dir: form.value.dump_dir || null,
    bandwidth_limit_kb: form.value.bandwidth_limit_kb,
    pve_compress: form.value.pve_compress,
    cleanup_after: form.value.cleanup_after,
    replace_existing: form.value.replace_existing,
  }
}

function buildBackupPayload() {
  return {
    name: form.value.name || `backup-${form.value.vm_id}`,
    source_node_id: form.value.source_node_id,
    vm_id: form.value.vm_id,
    vm_type: form.value.vm_type,
    vm_name: form.value.vm_name,
    pbs_node_id: form.value.pbs_node_id,
    pbs_datastore: form.value.pbs_datastore,
    backup_mode: form.value.backup_mode,
    backup_compress: form.value.backup_compress,
    include_all_disks: true,
    keep_last: form.value.keep_last,
    schedule: form.value.schedule,
    schedule_config: form.value.schedule_config,
    is_active: true,
    notify_on_each_run: form.value.notify_mode === 'always',
    notify_on_failure: form.value.notify_mode !== 'never',
  }
}

function buildRecoveryPayload() {
  return {
    name: form.value.name || `recovery-${form.value.vm_id}`,
    source_node_id: form.value.source_node_id,
    vm_id: form.value.vm_id,
    vm_type: form.value.vm_type,
    vm_name: form.value.vm_name,
    pbs_node_id: form.value.pbs_node_id,
    pbs_datastore: form.value.pbs_datastore,
    dest_node_id: form.value.dest_node_id,
    dest_vm_id: form.value.registration.dest_vm_id,
    dest_vm_name_suffix: form.value.registration.dest_vm_name_suffix,
    dest_storage: form.value.restore_storage,
    backup_mode: form.value.backup_mode,
    backup_compress: form.value.backup_compress,
    include_all_disks: true,
    restore_start_vm: !!form.value.registration.start_vm,
    restore_unique: true,
    overwrite_existing: form.value.registration.overwrite_existing !== false,
    schedule: form.value.schedule,
    schedule_config: form.value.schedule_config,
    is_active: true,
    notify_on_each_run: form.value.notify_mode === 'always',
  }
}

async function submit() {
  saving.value = true
  submitError.value = null
  try {
    if (!isEdit.value) {
      // CREATE
      let r: any
      if (form.value.kind === 'syncoid') {
        r = await syncJobsService.createVMReplica(buildSyncoidPayload())
      } else if (form.value.kind === 'pve_native') {
        r = await syncJobsService.createVMReplica(buildPveNativePayload() as any)
      } else if (form.value.kind === 'backup_pbs') {
        r = await apiClient.post('/backup-jobs', buildBackupPayload())
      } else {
        r = await recoveryJobsService.createJob(buildRecoveryPayload() as any)
      }
      emit('saved', r?.data)
    } else {
      // UPDATE
      const id = props.job!.id
      let r: any
      if (form.value.kind === 'syncoid') {
        // Edit del singolo job: aggiorna i campi modificabili.
        r = await syncJobsService.updateJob(String(id), {
          name: form.value.name,
          schedule: form.value.schedule,
          schedule_config: form.value.schedule_config,
          compress: form.value.compress,
          recursive: form.value.recursive,
          resync_dopo_migrazione: form.value.resync_dopo_migrazione,
          keep_snapshots: form.value.keep_snapshots,
          register_vm: form.value.registration.register_vm,
          dest_vm_id: form.value.registration.dest_vm_id,
          dest_vm_name: form.value.registration.dest_vm_name,
          dest_vm_name_suffix: form.value.registration.dest_vm_name_suffix,
          dest_bridge: form.value.registration.bridge,
          dest_vlan: form.value.registration.vlan,
          dest_storage: form.value.registration.dest_storage,
          force_cpu_host: form.value.registration.force_cpu_host,
          notify_mode: form.value.notify_mode,
          notify_subject: form.value.notify_subject,
        } as any)
      } else if (form.value.kind === 'pve_native') {
        r = await syncJobsService.updateJob(String(id), {
          name: form.value.name,
          schedule: form.value.schedule,
          schedule_config: form.value.schedule_config,
          register_vm: form.value.registration.register_vm,
          dest_vm_id: form.value.registration.dest_vm_id,
          dest_vm_name: form.value.registration.dest_vm_name,
          dest_vm_name_suffix: form.value.registration.dest_vm_name_suffix,
          dest_bridge: form.value.registration.bridge,
          dest_vlan: form.value.registration.vlan,
          dest_storage: form.value.registration.dest_storage,
          force_cpu_host: form.value.registration.force_cpu_host,
          dump_dir: form.value.dump_dir || null,
          bandwidth_limit_kb: form.value.bandwidth_limit_kb,
          pve_compress: form.value.pve_compress,
          cleanup_after: form.value.cleanup_after,
          replace_existing: form.value.replace_existing,
          notify_mode: form.value.notify_mode,
          notify_subject: form.value.notify_subject,
        } as any)
      } else if (form.value.kind === 'backup_pbs') {
        r = await apiClient.put(`/backup-jobs/${id}`, {
          name: form.value.name,
          schedule: form.value.schedule,
          schedule_config: form.value.schedule_config,
          backup_mode: form.value.backup_mode,
          backup_compress: form.value.backup_compress,
          keep_last: form.value.keep_last,
          notify_on_each_run: form.value.notify_mode === 'always',
          notify_on_failure: form.value.notify_mode !== 'never',
        })
      } else {
        r = await recoveryJobsService.updateJob(String(id), {
          name: form.value.name,
          schedule: form.value.schedule,
          schedule_config: form.value.schedule_config,
          backup_mode: form.value.backup_mode,
          backup_compress: form.value.backup_compress,
          dest_storage: form.value.restore_storage,
          dest_vm_id: form.value.registration.dest_vm_id,
          dest_vm_name_suffix: form.value.registration.dest_vm_name_suffix,
          restore_start_vm: !!form.value.registration.start_vm,
          overwrite_existing: form.value.registration.overwrite_existing !== false,
        } as any)
      }
      emit('saved', r?.data)
    }
    // Aggiorna lo store e chiudi
    await store.fetchJobs()
    onClose()
  } catch (e: any) {
    submitError.value =
      e?.response?.data?.detail || e?.message || t('jobModale.erroreSalvataggio')
  } finally {
    saving.value = false
  }
}

async function onClose() {
  // Se l'utente ha toccato il form (vm selezionata o step > 0) chiediamo
  // conferma prima di chiudere — un Esc accidentale non deve perdere il
  // lavoro. In modalita' edit chiediamo sempre conferma.
  const dirty = isEdit.value || currentStep.value > 0 || !!form.value.vm_id
  if (dirty) {
    const { useConfirm } = await import('../../stores/confirm')
    const ok = await useConfirm().ask({
      title: isEdit.value ? t('jobModale.uscireModifica') : t('jobModale.uscireCreazione'),
      message: t('jobModale.datiPersi'),
      confirmText: t('jobModale.esciScarta'),
      cancelText: t('jobModale.continua'),
      danger: true,
    })
    if (!ok) return
  }
  emit('update:visible', false)
}

// Esc per chiudere (con conferma se ci sono dati).
function onKeydown(e: KeyboardEvent) {
  if (!props.visible) return
  if (e.key === 'Escape') {
    e.preventDefault()
    onClose()
  }
}
import { onMounted, onUnmounted } from 'vue'
onMounted(() => window.addEventListener('keydown', onKeydown))
onUnmounted(() => window.removeEventListener('keydown', onKeydown))
</script>

<style scoped>
/* Cornice, passi, campi e piede stanno in style.css (.wiz-*, 3.42.0). */
.jm-modal { --wiz-w: 960px; }
.jm-mode {
  flex-shrink: 0;
  padding: 1px 8px;
  border: 1px solid var(--color-border);
  border-radius: 999px;
  font-size: var(--t-small);
  color: var(--color-text-secondary);
}
.jm-mode-syncoid { border-color: var(--color-zfs); color: var(--color-zfs); }
.jm-mode-backup_pbs,
.jm-mode-recovery_pbs { border-color: var(--color-pbs); color: var(--color-pbs); }

.jm-vm-pick { display: flex; gap: var(--space-2); }
.jm-vm-list {
  margin-top: var(--space-1);
  max-height: 220px;
  overflow-y: auto;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
}
.jm-vm-item {
  display: grid;
  grid-template-columns: 64px 1fr 56px 80px;
  gap: var(--space-2);
  align-items: center;
  width: 100%;
  min-height: 28px;
  padding: 2px var(--space-3);
  border: 0;
  border-bottom: 1px solid var(--color-border);
  background: transparent;
  color: var(--color-text-primary);
  text-align: left;
  cursor: pointer;
}
.jm-vm-item:last-child { border-bottom: 0; }
.jm-vm-item:hover { background: var(--color-bg-hover); }
.jm-vm-item.active { background: var(--color-primary-dim); box-shadow: inset 3px 0 0 var(--color-primary); }
.jm-vm-id { font-family: var(--font-mono); font-size: var(--t-small); color: var(--color-text-secondary); }
.jm-vm-name { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.jm-vm-type,
.jm-vm-status { font-size: var(--t-small); color: var(--color-text-secondary); }
.jm-vm-status { text-align: right; }
.jm-vm-status.s-running { color: var(--color-success-fg); }
.jm-vm-status.s-running::before { content: '● '; }

.jm-disks { width: 100%; border-collapse: collapse; }
.jm-disks th,
.jm-disks td {
  padding: 3px 8px;
  border-bottom: 1px solid var(--color-border);
  text-align: left;
  font-size: var(--t-small);
}
.jm-disks th { color: var(--color-text-secondary); font-weight: 600; }
.jm-disks td.num,
.jm-disks th.num { text-align: right; font-family: var(--font-mono); }
.jm-disks code { font-family: var(--font-mono); }
.jm-disks code.muted { color: var(--color-text-secondary); }
.jm-disk-check { width: 2rem; text-align: center !important; }
.jm-disk-aux { opacity: 0.65; }
.jm-badge-iso { margin-left: 6px; }

.jm-empty {
  padding: var(--space-2);
  border: 1px dashed var(--color-border);
  border-radius: var(--radius-md);
  color: var(--color-text-secondary);
  font-size: var(--t-small);
  text-align: center;
}

@media (max-width: 720px) {
  .jm-vm-item { grid-template-columns: 56px 1fr 56px; }
  .jm-vm-status { display: none; }
}
</style>
