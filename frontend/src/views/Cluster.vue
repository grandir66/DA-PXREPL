<template>
  <div class="cluster-page">
    <PageHeader
        :title="t('cluster.titolo')"
        :subtitle="t('cluster.sottotitolo')"
        icon="cluster"
    >
      <template #actions>
        <div class="cluster-selector" v-if="clusters.length > 0">
          <select
            :value="selectedClusterId"
            @change="selectCluster(Number(($event.target as HTMLSelectElement).value))"
            class="form-input"
            style="min-width: 200px;"
          >
            <option v-for="c in clusters" :key="c.id" :value="c.id">
              {{ c.name }} {{ c.is_default ? `(${t('cluster.predefinito')})` : '' }}
            </option>
          </select>
        </div>
        <button class="btn btn-secondary btn-sm" @click="refreshAll" :disabled="loading">
          <Icon name="refresh" :size="14" :class="{ spin: loading }" />
          {{ loading ? t('comune.aggiornoInCorso') : t('comune.aggiorna') }}
        </button>
      </template>
    </PageHeader>

    <!-- Tabs -->
    <div class="tabs">
      <button 
        class="tab-btn" 
        :class="{ active: activeTab === 'config' }" 
        @click="activeTab = 'config'">
        <Icon name="settings" /> {{ t('cluster.tConfig') }}
      </button>
      <button 
        class="tab-btn" 
        :class="{ active: activeTab === 'monitor' }" 
        @click="activeTab = 'monitor'">
        <Icon name="monitor" /> {{ t('cluster.tMonitor') }}
      </button>
      <button 
        class="tab-btn" 
        :class="{ active: activeTab === 'ha' }" 
        @click="activeTab = 'ha'">
        <Icon name="shield" /> {{ t('cluster.tHa') }}
      </button>
      <button 
        class="tab-btn" 
        :class="{ active: activeTab === 'topology' }" 
        @click="activeTab = 'topology'">
        <Icon name="network" /> {{ t('cluster.tTopologia') }}
      </button>
      <button 
        class="tab-btn danger-tab" 
        :class="{ active: activeTab === 'dangerous' }" 
        @click="activeTab = 'dangerous'">
        <Icon name="alert-triangle" :size="14" /> {{ t('cluster.tPericolo') }}
      </button>
    </div>

    <div v-if="store.error" class="alert alert-danger mb-4" role="alert">✕ {{ t('cluster.erroreLettura', { motivo: store.error }) }}</div>

    <div class="tab-content">
      
      <!-- CONFIG TAB -->
      <div v-if="activeTab === 'config'" class="config-panel">
        
        <!-- Cluster Status Card -->
        <div class="card mb-4">
          <div class="flex justify-between items-center">
            <div>
              <h4><Icon name="activity" /> {{ t('cluster.stato') }}</h4>
              <p class="help-text">{{ t('cluster.statoNota') }}</p>
            </div>
            <div class="cluster-status-badge" :class="clusterStatusClass">
              {{ clusterStatusText }}
            </div>
          </div>
          <div v-if="store.clusterStatus" class="cluster-status-grid mt-4">
            <div class="status-item">
              <span class="label">{{ t('cluster.nome') }}</span>
              <strong>{{ store.clusterStatus.cluster_name || 'N/A' }}</strong>
            </div>
            <div class="status-item">
              <span class="label">Quorum</span>
              <strong :class="store.clusterStatus.quorum ? 'text-success' : 'text-danger'">
                {{ store.clusterStatus.quorum ? 'OK' : t('cluster.noQuorum') }}
              </strong>
            </div>
            <div class="status-item">
              <span class="label">{{ t('cluster.nodi') }}</span>
              <strong>{{ store.clusterNodes?.length || 0 }}</strong>
            </div>
            <div class="status-item">
              <span class="label">{{ t('cluster.voti') }}</span>
              <strong>{{ store.clusterStatus.total_votes || 0 }} / {{ store.clusterStatus.expected_votes || 0 }}</strong>
            </div>
          </div>
          <div v-else class="mt-4 text-secondary">
            <em><Icon name="alert-triangle" /> {{ t('cluster.nessunDato') }}</em>
          </div>
        </div>
        
        <!-- Multi-Cluster List View -->
        <div class="card" v-if="!isEditingCluster">
          <div class="flex justify-between items-center mb-4">
               <div>
                  <h4><Icon name="plug" /> {{ t('cluster.connessioni') }}</h4>
                  <p class="help-text">{{ t('cluster.connessioniNota') }}</p>
               </div>
               <button class="btn btn-primary btn-sm" @click="startEditCluster()"><Icon name="plus" /> {{ t('cluster.aggiungi') }}</button>
          </div>
          
          <div v-if="clusters.length === 0" class="text-center p-8 bg-custom-gray rounded text-secondary border border-dashed border-gray-600">
               {{ t('cluster.nessuno') }}
          </div>

          <div v-else class="cluster-list">
               <div v-for="cluster in clusters" :key="cluster.id" class="cluster-item p-4 border border-gray-700 rounded mb-2 flex justify-between items-center hover:bg-opacity-50 hover:bg-gray-800 transition-colors" :class="{'ring-2 ring-blue-500 bg-gray-800': selectedClusterId === cluster.id}">
                   <div class="flex items-center gap-3 cursor-pointer flex-grow" @click="selectCluster(cluster.id)">
                       <span class="status-dot" :class="selectedClusterId === cluster.id ? 'text-success' : 'text-secondary'" style="width: 10px; height: 10px; margin-right: 0;"></span>
                       <div>
                           <div class="font-bold flex items-center gap-2 text-lg">
                               {{ cluster.name || `Cluster (${cluster.hosts.split(',')[0]})` }}
                               <span v-if="cluster.is_default" class="px-2 py-0.5 text-xs bg-blue-900 text-blue-200 rounded">{{ t('cluster.predefinito') }}</span>
                               <span v-if="cluster.is_initialized" class="px-2 py-0.5 text-xs bg-green-900 text-green-200 rounded">{{ t('comune.inLinea') }}</span>
                               <span v-else class="px-2 py-0.5 text-xs bg-yellow-900 text-yellow-200 rounded">{{ t('comune.nonInLineaStato') }}</span>
                           </div>
                           <div class="text-xs text-secondary mt-1 font-mono">
                               {{ cluster.hosts }} • {{ cluster.api_user || 'Token' }}
                           </div>
                       </div>
                   </div>
                   <div class="flex gap-2">
                       <button class="btn btn-sm btn-secondary" @click.stop="startEditCluster(cluster)"><Icon name="pencil" :size="14" /> {{ t('comune.modifica') }}</button>
                       <button class="btn btn-sm btn-danger" @click.stop="deleteCluster(cluster.id)"><Icon name="trash" :size="14" /> {{ t('comune.elimina') }}</button>
                   </div>
               </div>
          </div>
        </div>

        <!-- Add/Edit Cluster Form -->
        <div class="card" v-if="isEditingCluster">
           <h4 class="mb-6 pb-2 border-b border-gray-700">{{ editingClusterId ? t('cluster.modifica') : t('cluster.nuova') }}</h4>
           
           <div class="form-grid">
             <div class="form-group">
               <label>{{ t('cluster.nomeBreve') }}</label>
               <input type="text" v-model="clusterConfig.name" class="form-input" :placeholder="t('cluster.segnNome')">
               <small class="text-secondary">{{ t('cluster.nomeBreveNota') }}</small>
             </div>
             <div class="form-group">
               <label>{{ t('cluster.host') }}</label>
               <input type="text" v-model="clusterConfig.hosts" class="form-input" placeholder="192.168.1.10, 192.168.1.11">
               <small class="text-secondary">{{ t('cluster.hostNota') }}</small>
             </div>
             <div class="form-group">
                 <label>{{ t('comune.utente') }}</label>
                 <input type="text" v-model="clusterConfig.user" class="form-input" placeholder="root@pam">
             </div>
             <div class="form-group">
                 <label>{{ t('cluster.token') }}</label>
                 <input type="password" v-model="clusterConfig.password" class="form-input" :placeholder="t('cluster.soloPerCambiare')">
             </div>
             <div class="form-group checkbox col-span-2 mt-2">
                  <label class="flex items-center gap-2 cursor-pointer">
                      <input type="checkbox" v-model="clusterConfig.verify_ssl">
                      {{ t('cluster.verifica') }}
                  </label>
             </div>
             <div class="form-group checkbox col-span-2">
                  <label class="flex items-center gap-2 cursor-pointer">
                      <input type="checkbox" v-model="clusterConfig.is_default">
                      {{ t('cluster.impostaPredefinito') }}
                  </label>
             </div>
           </div>
           
           <div class="mt-8 flex justify-end gap-2 border-t border-gray-700 pt-4">
               <button class="btn btn-secondary" @click="cancelEditCluster">{{ t('comune.annulla') }}</button>
               <button class="btn btn-primary" @click="saveCluster"><Icon name="download" :size="14" /> {{ editingClusterId ? t('cluster.aggiornaConn') : t('cluster.creaConn') }}</button>
           </div>
        </div>
      </div>

      <!-- TOPOLOGY TAB -->
      <div v-if="activeTab === 'topology'" class="topology-panel" style="animation: fadeIn 0.3s ease;">
          <div v-if="loadingTopology" style="display: flex; flex-direction: column; align-items: center; justify-content: center; padding: 80px 20px;">
             <div class="spinner-sm" style="width: 40px; height: 40px; border-width: 3px; margin-bottom: 16px;"></div>
             <h3 style="margin: 0 0 8px 0; font-size: 1.25rem;">{{ t('cluster.analisi') }}</h3>
             <p class="text-secondary" style="margin: 0;">{{ t('cluster.analisiNota') }}</p>
          </div>
          
          <div v-else-if="topologyData">
              <!-- Corosync Status -->
              <div class="card" style="margin-bottom: 24px;">
                  <div style="display: flex; align-items: center; gap: 10px; margin-bottom: 16px; padding-bottom: 12px; border-bottom: 1px solid var(--border-color);">
                       <Icon name="link" :size="20" />
                       <h4 style="margin: 0; font-size: 1.1rem;">{{ t('cluster.corosync') }}</h4>
                  </div>
                  <div class="table-container">
                      <table class="data-table">
                          <thead>
                              <tr>
                                  <th>{{ t('comune.nodo') }}</th>
                                  <th v-for="i in [0, 1]" :key="i" style="text-align: center;">{{ t('cluster.anello', { n: i }) }}</th>
                                  <th style="text-align: right;">{{ t('cluster.votiQuorum') }}</th>
                              </tr>
                          </thead>
                          <tbody>
                              <tr v-for="(ringNode, name) in (topologyData.corosync?.rings || {})" :key="name">
                                  <td style="font-weight: 600;">{{ name }}</td>
                                  <td style="text-align: center;">
                                      <span v-if="ringNode.ring0_addr" class="badge badge-success">
                                          {{ ringNode.ring0_addr }}
                                      </span>
                                      <span v-else class="text-secondary">-</span>
                                  </td>
                                  <td style="text-align: center;">
                                      <span v-if="ringNode.ring1_addr" class="badge badge-success">
                                          {{ ringNode.ring1_addr }}
                                      </span>
                                      <span v-else class="text-secondary">-</span>
                                  </td>
                                  <td style="text-align: right; font-family: monospace;">{{ ringNode.quorum_votes || 1 }}</td>
                              </tr>
                          </tbody>
                      </table>
                  </div>
              </div>

              <!-- Network Map -->
              <div>
                  <div style="display: flex; align-items: center; gap: 10px; margin-bottom: 16px;">
                      <Icon name="waypoints" :size="20" />
                      <h4 style="margin: 0; font-size: 1.1rem;">{{ t('cluster.mappa') }}</h4>
                  </div>
                  
                  <div class="topology-grid">
                      <!-- CARD PER OGNI NODO -->
                      <div v-for="(nodeData, nodeName) in topologyData.nodes" :key="nodeName" class="topology-node-card">
                          <!-- Header Host -->
                          <div class="topology-node-header">
                              <div style="display: flex; align-items: center; gap: 12px;">
                                  <div class="topology-node-icon"><Icon name="server" :size="20" /></div>
                                  <div>
                                      <h3 style="margin: 0; font-size: 1.1rem; cursor: pointer; color: var(--accent);" 
                                          @click="navigateToNode(String(nodeName))"
                                          :title="t('cluster.vediNodo')">{{ nodeName }}</h3>
                                      <span class="text-xs text-secondary">{{ t('cluster.nodoProxmox') }}</span>
                                  </div>
                              </div>
                              <span class="badge badge-success">{{ t('comune.inLinea') }}</span>
                          </div>
                          
                          <div class="topology-node-content">
                              <!-- Physical Ports -->
                              <div class="topology-section">
                                  <h5 class="topology-section-title"><Icon name="plug" :size="14" /> {{ t('cluster.fisiche') }}</h5>
                                  <div class="topology-iface-list">
                                      <div v-for="iface in (nodeData || []).filter((i: any) => i.type === 'eth' || i.type === 'bond')" 
                                           :key="iface.iface" 
                                           class="topology-iface-chip"
                                           :class="{ active: iface.active }">
                                          <span class="iface-dot" :class="{ active: iface.active }"></span>
                                          {{ iface.iface }}
                                      </div>
                                  </div>
                              </div>

                              <!-- Bridges -->
                              <div class="topology-section">
                                  <h5 class="topology-section-title"><Icon name="network" :size="14" /> {{ t('cluster.bridgeVm') }}</h5>
                                  <div class="topology-bridges-list">
                                      <div v-for="bridge in (nodeData || []).filter((i: any) => i.type === 'bridge')" 
                                           :key="bridge.iface" 
                                           class="topology-bridge-box">
                                          
                                          <!-- Bridge Header -->
                                          <div class="topology-bridge-header">
                                              <span class="bridge-name">{{ bridge.iface }}</span>
                                              <span class="bridge-cidr">{{ bridge.cidr || t('nodi.switchL2') }}</span>
                                          </div>
                                          
                                          <!-- Bridge Ports (Physical NICs) -->
                                          <div v-if="bridge.bridge_ports" class="bridge-ports-info">
                                              <span class="bridge-ports-label">{{ t('nodi.uplink') }}</span>
                                              <div class="bridge-ports-list">
                                                  <template v-for="port in bridge.bridge_ports.split(' ').filter((p: string) => p)" :key="port">
                                                      <div class="bridge-port-group">
                                                          <span class="bridge-port-chip" :class="{ bond: port.startsWith('bond') }">
                                                              {{ port }}
                                                              <span v-if="getBondMode(nodeData, port)" class="bond-mode-badge">
                                                                  {{ getBondMode(nodeData, port) }}
                                                              </span>
                                                          </span>
                                                          <!-- Show bond slaves if this is a bond -->
                                                          <div v-if="getBondSlaves(nodeData, port)" class="bond-slaves">
                                                              <span class="slaves-arrow">→</span>
                                                              <span v-for="slave in getBondSlaves(nodeData, port)" :key="slave" class="slave-nic">
                                                                  {{ slave }}
                                                              </span>
                                                          </div>
                                                      </div>
                                                  </template>
                                              </div>
                                          </div>

                                          <!-- Guests connected -->
                                          <div class="topology-guests">
                                              <div v-for="guest in getGuestsOnBridge(String(nodeName), bridge.iface)" 
                                                   :key="(guest as any).id" 
                                                   class="topology-guest-item clickable-guest"
                                                   :class="{ vm: (guest as any).type === 'vm', ct: (guest as any).type === 'ct' }"
                                                   @click="navigateToVM(guest)"
                                                   :title="t('cluster.vediVm')">
                                                  <span class="guest-icon"><Icon :name="(guest as any).type === 'vm' ? 'monitor' : 'box'" :size="14" /></span>
                                                  <div class="guest-info">
                                                      <strong style="color: var(--accent);">{{ (guest as any).name || (guest as any).id }}</strong>
                                                      <span class="guest-id">ID: {{ (guest as any).id }}</span>
                                                  </div>
                                                  <!-- VLAN tag -->
                                                  <span v-if="getGuestVlanOnBridge(guest, bridge.iface)" class="badge badge-purple" style="margin-left: auto; font-size: 0.7rem;">
                                                      VLAN {{ getGuestVlanOnBridge(guest, bridge.iface) }}
                                                  </span>
                                              </div>
                                              
                                              <div v-if="getGuestsOnBridge(String(nodeName), bridge.iface).length === 0" class="no-guests">
                                                  {{ t('nodi.nessunGuest') }}
                                              </div>
                                          </div>
                                      </div>
                                  </div>
                              </div>
                          </div>
                      </div>
                  </div>
              </div>
          </div>
      </div>

      <!-- CLUSTER MONITOR TAB -->
      <div v-if="activeTab === 'monitor'" class="monitor-panel">
         
         <div v-if="loading && !lastAnalysis" class="flex justify-center p-12">
             <span class="spinner-lg"></span>
         </div>
         
         <div v-else-if="lastAnalysis">
             <SummaryStrip class="mb-3" :items="riepilogoCluster" />

             <!-- Nodi: una riga per nodo, VM accese e topologia nella riga che si apre -->
             <div class="table-container">
             <table class="data-table">
               <thead>
                 <tr>
                   <th>{{ t('comune.nodo') }}</th>
                   <th>{{ t('comune.stato') }}</th>
                   <th class="num">{{ t('cluster.punteggioCol') }}</th>
                   <th>CPU</th>
                   <th>RAM</th>
                   <th class="num">{{ t('cluster.reteIn') }}</th>
                   <th class="num">{{ t('cluster.reteOut') }}</th>
                   <th class="num">VM</th>
                   <th class="num">CT</th>
                   <th class="actions"></th>
                 </tr>
               </thead>
               <tbody>
                 <template v-for="(node, nodeName) in lastAnalysis.nodes" :key="nodeName">
                   <tr class="cl-riga" @click="apriNodo(String(nodeName))">
                     <td>
                       <Icon :name="nodoAperto[nodeName] ? 'chevron-down' : 'chevron-right'" :size="14" class="text-muted cl-chevron" />
                       <button type="button" class="cl-nome" @click.stop="navigateToNode(String(nodeName))" :title="t('cluster.vediNodo')">{{ nodeName }}</button>
                     </td>
                     <td><StatusPill :label="getNodeStatus(node)" :tone="toneNodo(node)" /></td>
                     <td class="num">{{ node.pressure_score.toFixed(1) }}</td>
                     <td>
                       <span class="meter-cell">
                         <span class="meter"><span :class="livelloPerc(node.cpu_usage_percent)" :style="{ width: Math.min(100, node.cpu_usage_percent) + '%' }" /></span>
                         {{ formatPercentDirect(node.cpu_usage_percent) }}
                       </span>
                     </td>
                     <td>
                       <span class="meter-cell" :title="formatPercentDirect(node.memory_usage_percent)">
                         <span class="meter"><span :class="livelloPerc(node.memory_usage_percent)" :style="{ width: Math.min(100, node.memory_usage_percent) + '%' }" /></span>
                         {{ formatBytes(node.memory_used) }} / {{ formatBytes(node.memory_total) }}
                       </span>
                     </td>
                     <td class="num">{{ formatBytes(node.network_in || 0) }}/s</td>
                     <td class="num">{{ formatBytes(node.network_out || 0) }}/s</td>
                     <td class="num">{{ getGuestCount(String(nodeName), 'qemu') }}</td>
                     <td class="num">{{ getGuestCount(String(nodeName), 'lxc') }}</td>
                     <td class="actions" @click.stop>
                       <button class="btn btn-sm btn-icon" :class="{ 'btn-on': showTopology[nodeName] }" @click="toggleTopology(String(nodeName)); nodoAperto[nodeName] = true" :title="showTopology[nodeName] ? t('cluster.nascondiTopo') : t('cluster.mostraTopo')" :aria-label="t('cluster.mostraTopo')">
                         <Icon name="network" :size="14" />
                       </button>
                     </td>
                   </tr>
                   <tr v-if="nodoAperto[nodeName]" class="cl-dettaglio">
                     <td colspan="10" class="wrap">
                       <div class="cl-sottotitolo">{{ t('cluster.accese', { n: getGuestsForNode(String(nodeName)).length }) }}</div>
                       <div class="guest-chips-grid">
                         <button
                           v-for="guest in getGuestsForNode(String(nodeName))"
                           :key="guest.id"
                           type="button"
                           class="guest-chip"
                           :title="getGuestTooltip(guest)"
                           @click="navigateToVM(guest)"
                         >
                           <Icon :name="guest.type === 'vm' ? 'monitor' : 'box'" :size="13" />
                           {{ guest.name || guest.id }}
                         </button>
                       </div>
                       <div v-if="showTopology[nodeName]" class="network-topology">
                         <div class="cl-sottotitolo">{{ t('nodi.topologia') }}</div>
                         <div v-for="(bridge, bridgeName) in getNetworkTopology(String(nodeName))" :key="bridgeName" class="topology-bridge">
                           <div class="bridge-header"><Icon name="network" :size="14" /> {{ bridgeName }}</div>
                           <div v-for="(vlan, vlanId) in bridge" :key="vlanId" class="topology-vlan">
                             <div class="vlan-header"><Icon name="tag" :size="14" /> VLAN {{ vlanId === 'untagged' ? t('cluster.senzaTag') : vlanId }}</div>
                             <div class="vlan-guests">
                               <div v-for="guest in vlan" :key="guest.id" class="topology-guest" :class="guest.type">
                                 <Icon :name="guest.type === 'vm' ? 'monitor' : 'box'" :size="14" /> <strong>{{ guest.name || guest.id }}</strong> ({{ guest.iface }})
                               </div>
                             </div>
                           </div>
                         </div>
                       </div>
                     </td>
                   </tr>
                 </template>
               </tbody>
             </table>
             </div>
         </div>

         <!-- Add Node (Available if needed, or moved to Config) -->
         <details class="fold mt-3">
            <summary>{{ t('cluster.unisci') }}</summary>
            <div class="fold-body">
            <div class="form-grid">
                <div class="form-group">
                    <label>{{ t('cluster.ipNuovo') }}</label>
                    <input type="text" v-model="newNodeIP" class="form-input" placeholder="192.168.x.x">
                </div>
            </div>
            <div class="mt-3">
                <button class="btn btn-primary" @click="addNodeToCluster" :disabled="!newNodeIP || loading">
                    <Icon name="plus" /> {{ t('cluster.aggiungiNodo') }}
                </button>
            </div>
        </div>
         </details>
      </div>

      <!-- HA MANAGER TAB -->
      <div v-if="activeTab === 'ha'" class="ha-panel">
         <!-- HA Resources -->
         <div class="card mb-4">
            <h4>{{ t('cluster.haRisorse') }}</h4>
            <table class="data-table">
                <thead>
                    <tr>
                        <th>SID</th>
                        <th>{{ t('comune.tipo') }}</th>
                        <th>{{ t('cluster.haStato') }}</th>
                        <th>{{ t('cluster.gruppo') }}</th>
                        <th>{{ t('comune.azioni') }}</th>
                    </tr>
                </thead>
                <tbody>
                    <tr v-for="res in store.haResources" :key="res.sid">
                        <td>{{ nomeRisorsa(res) }}</td>
                        <td><span class="badge" :class="res.type === 'vm' ? 'badge-success' : 'badge-info'">{{ res.type }}</span></td>
                        <td><span :class="getHAStateClass(res.state)">{{ res.state }}</span></td>
                        <td>{{ res.group || '-' }}</td>
                        <td><button class="btn btn-xs btn-danger" @click="removeFromHA(res)">{{ t('cluster.rimuovi') }}</button></td>
                    </tr>
                    <tr v-if="store.haResources.length === 0"><td colspan="5" class="text-center p-4">{{ t('cluster.haNessuna') }}</td></tr>
                </tbody>
            </table>
         </div>

         <!-- Available Guests -->
         <div class="card mb-4">
            <div class="flex justify-between">
                <h4>{{ t('cluster.disponibili') }}</h4>
                <div class="flex gap-2">
                    <button class="btn btn-xs btn-secondary" @click="selectAllGuests">{{ t('cluster.selTutti') }}</button>
                    <button class="btn btn-xs btn-secondary" @click="selectedGuestsForHA = []">{{ t('cluster.pulisci') }}</button>
                </div>
            </div>
            <div class="table-scroll">
                <table class="data-table">
                    <thead><tr><th><input type="checkbox" :checked="allGuestsSelected" @change="toggleSelectAllGuests"></th><th>ID</th><th>{{ t('comune.nome') }}</th><th>{{ t('comune.nodo') }}</th><th>{{ t('comune.stato') }}</th></tr></thead>
                    <tbody>
                        <tr v-for="guest in store.availableGuests" :key="guest.vmid" :class="{'bg-highlight': selectedGuestsForHA.includes(guest.vmid), 'opacity-50': guest.in_ha}">
                            <td><input type="checkbox" :checked="selectedGuestsForHA.includes(guest.vmid)" @change="toggleGuestForHA(guest.vmid)" :disabled="guest.in_ha"></td>
                            <td>{{ guest.vmid }}</td>
                            <td>{{ guest.name }}</td>
                            <td>{{ guest.node }}</td>
                            <td><span v-if="guest.in_ha" class="text-success"><Icon name="check-circle" :size="14" /> {{ t('cluster.inHa') }}</span><span v-else>{{ guest.status }}</span></td>
                        </tr>
                    </tbody>
                </table>
            </div>
            
            <div v-if="selectedGuestsForHA.length > 0" class="mt-4 p-4 bg-dark-soft rounded border border-gray-700">
                <h5>{{ t('cluster.aggiungiNHa', { n: selectedGuestsForHA.length }) }}</h5>
                <div class="grid grid-cols-3 gap-4 mt-2">
                    <select v-model="newHAResource.group" class="form-input">
                        <option value="">{{ t('cluster.nessunGruppo') }}</option>
                        <option v-for="g in store.haGroups" :key="g.group" :value="g.group">{{ g.group }}</option>
                    </select>
                    <select v-model="newHAResource.state" class="form-input">
                        <option value="started">{{ t('cluster.avviata') }}</option>
                        <option value="stopped">{{ t('cluster.fermata') }}</option>
                    </select>
                    <button class="btn btn-primary" @click="addSelectedGuestsToHA">{{ t('cluster.aggiungiHa') }}</button>
                </div>
            </div>
         </div>

         <!-- HA Groups -->
         <div class="card">
            <h4>{{ t('cluster.haGruppi') }}</h4>
            <div class="grid grid-cols-2 gap-6">
                <div>
                     <table class="data-table">
                        <thead><tr><th>{{ t('cluster.gruppo') }}</th><th>{{ t('cluster.nodi') }}</th><th>{{ t('comune.azioni') }}</th></tr></thead>
                        <tbody>
                            <tr v-for="grp in store.haGroups" :key="grp.group">
                                <td>{{ grp.group }}</td>
                                <td>{{ grp.nodes }}</td>
                                <td><button class="btn btn-xs btn-danger" @click="deleteHAGroup(grp.group)">{{ t('comune.elimina') }}</button></td>
                            </tr>
                        </tbody>
                     </table>
                </div>
                <div class="p-4 bg-dark-soft rounded">
                    <h5>{{ t('cluster.creaGruppo') }}</h5>
                    <div class="space-y-3 mt-2">
                        <input type="text" v-model="newHAGroup.name" class="form-input" :placeholder="t('cluster.nomeGruppo')">
                        <div class="space-y-1 max-h-40 overflow-y-auto border border-gray-700 p-2 rounded">
                            <div v-for="node in store.clusterNodes" :key="node.name">
                                <label class="flex items-center gap-2">
                                    <input type="checkbox" :checked="selectedNodesForGroup.some(n => n.name === node.name)" @change="toggleNodeForGroup(node.name)"> 
                                    {{ node.name }}
                                </label>
                            </div>
                        </div>
                        <button class="btn btn-primary w-full" @click="createHAGroupFromSelection">{{ t('cluster.creaGruppo') }}</button>
                    </div>
                </div>
            </div>
         </div>
      </div>

      <!-- DANGEROUS OPS TAB -->
      <div v-if="activeTab === 'dangerous'" class="dangerous-panel">
          <div class="alert alert-danger mb-6 border-l-4 border-red-600">
              <h3 class="text-red-500 font-bold text-lg flex items-center gap-2">{{ t('cluster.pericolo') }}
              </h3>
              <p class="mt-2 text-primary">
                  {{ t('cluster.pericoloNota') }}
              </p>
              <p class="mt-2 font-bold">
                  <Icon name="shield" :size="14" /> {{ t('cluster.backupPrima') }}
              </p>
          </div>

          <div class="card border-red-900/30">
              <h4 class="text-red-400">{{ t('cluster.nodiMorti') }}</h4>
              <p class="mb-4 text-sm text-secondary">
                  {{ t('cluster.nodiMortiNota') }}
              </p>
              
              <table class="data-table">
                 <thead>
                    <tr>
                        <th>{{ t('cluster.nomeNodo') }}</th>
                        <th>{{ t('comune.stato') }}</th>
                        <th>{{ t('comune.azioni') }}</th>
                    </tr>
                 </thead>
                 <tbody>
                     <tr v-for="node in store.clusterNodes" :key="node.name">
                         <td class="font-bold">{{ node.name }}</td>
                         <td>
                             <span :class="node.status === 'online' ? 'badge-success' : 'badge-danger'">
                                 {{ node.status?.toUpperCase() }}
                             </span>
                         </td>
                         <td>
                            <div class="flex gap-2">
                                 <button class="btn btn-xs btn-warning" @click="cleanNodeReferences(node.name)" :title="t('cluster.pulisciRifAiuto')">
                                     <Icon name="eraser" :size="14" /> {{ t('cluster.pulisciRif') }}
                                 </button>
                                 <button class="btn btn-xs btn-danger" 
                                     @click="removeNodeFromCluster(node.name)" 
                                     :disabled="node.is_local || node.status === 'online'"
                                     :title="t('cluster.forzaAiuto')">
                                     <Icon name="trash" :size="14" /> {{ t('cluster.forza') }}
                                 </button>
                            </div>
                         </td>
                     </tr>
                 </tbody>
              </table>
          </div>
      </div>

    </div>
  </div>
</template>

<script setup lang="ts">
import { useToast, errorMessage } from '../stores/toast';
import { ref, reactive, onMounted, computed, watch } from 'vue';
import { confirmDangerous } from '../stores/confirm';
import Icon from '../components/ui/Icon.vue';
import PageHeader from '../components/ui/PageHeader.vue';
import SummaryStrip, { type SummaryItem } from '../components/ui/SummaryStrip.vue';
import StatusPill, { type StatusTone } from '../components/ui/StatusPill.vue';
import { useRouter } from 'vue-router';
import { useHAStore } from '../stores/ha_store';
import haService from '../services/ha';
import clustersService, { type ProxmoxCluster } from '../services/clusters';
import nodesService from '../services/nodes';
import { useI18n } from 'vue-i18n'

const { t } = useI18n()

const toast = useToast()

const store = useHAStore();
const router = useRouter();
const activeTab = ref('monitor'); // Start on Monitor
const loading = computed(() => store.loading);

// --- Cluster Management State ---
const clusters = ref<ProxmoxCluster[]>([]);
const selectedClusterId = ref<number | null>(null);
const isEditingCluster = ref(false);
const editingClusterId = ref<number | null>(null);

// API Config State for t('cluster.tConfig') tab (legacy + new form)
const clusterConfig = reactive({
    name: '',
    hosts: '',
    user: '',
    password: '',
    verify_ssl: false,
    is_default: false
});

// --- Existing Monitor State ---
const showTopology = ref<Record<string, boolean>>({});
// Righe dei nodi chiuse di base: si aprono per vedere VM accese e topologia.
const nodoAperto = ref<Record<string, boolean>>({});
const apriNodo = (nome: string) => { nodoAperto.value[nome] = !nodoAperto.value[nome]; };
const toneNodo = (node: any): StatusTone =>
    node.pressure_score > 50 ? 'danger' : node.pressure_score > 20 ? 'warning' : 'success';
const livelloPerc = (p: number) => (p >= 90 ? 'alto' : p >= 80 ? 'medio' : '');
const riepilogoCluster = computed<SummaryItem[]>(() => {
    const voci: SummaryItem[] = [
        { label: t('cluster.nodi'), value: Object.keys(lastAnalysis.value?.nodes || {}).length },
        { label: 'VM', value: totalVMs.value },
        { label: 'CT', value: totalCTs.value },
    ];
    if (store.clusterStatus) {
        voci.push({ label: 'Quorum', value: store.clusterStatus.quorum ? '✓ OK' : '✕ NO', tone: store.clusterStatus.quorum ? 'ok' : 'err' });
    }
    return voci;
});

// New Node State
const newNodeIP = ref('');

// HA Form State
const newHAResource = reactive({
    group: '',
    state: 'started',
    max_restart: 1,
    max_relocate: 1
});
const selectedGuestsForHA = ref<number[]>([]);
const newHAGroup = reactive({
    name: '',
    restricted: false,
    nofailback: false
});
const selectedNodesForGroup = ref<{name: string, priority: number}[]>([]);

// Computed
// Computed
const lastAnalysis = computed(() => store.lastAnalysis);

const totalVMs = computed(() => {
    if (!lastAnalysis.value || !lastAnalysis.value.guests) return 0;
    return Object.values(lastAnalysis.value.guests).filter((g: any) => g.type === 'vm' || g.type === 'qemu').length;
});

const totalCTs = computed(() => {
    if (!lastAnalysis.value || !lastAnalysis.value.guests) return 0;
    return Object.values(lastAnalysis.value.guests).filter((g: any) => g.type === 'ct' || g.type === 'lxc').length;
});

// Cluster status computed properties
const clusterStatusText = computed(() => {
    if (!store.clusterStatus) return t('cluster.sNonConfigurato');
    if (store.clusterStatus.quorum) return t('cluster.sInizializzato');
    return t('cluster.sNoQuorum');
});

const clusterStatusClass = computed(() => {
    if (!store.clusterStatus) return 'status-not-configured';
    if (store.clusterStatus.quorum) return 'status-initialized';
    return 'status-warning';
});

const allGuestsSelected = computed(() => {
    const selectable = store.availableGuests.filter(g => !g.in_ha);
    return selectable.length > 0 && selectedGuestsForHA.value.length === selectable.length;
});

// --- Topology State ---
const topologyData = ref<any>(null);
const loadingTopology = ref(false);

const loadTopology = async () => {
    loadingTopology.value = true;
    try {
        const nodeId = await getFirstPVENodeId();
        if (!nodeId) return;

        const res = await haService.getTopology(nodeId);
        topologyData.value = res.data;
    } catch (e) {
        console.error("Topology load failed", e);
    } finally {
        loadingTopology.value = false;
    }
};

watch(activeTab, (val) => {
    if (val === 'topology' && (!topologyData.value || clusters.value.length > 0)) {
        loadTopology();
    }
    if (val === 'monitor') loadMonitorData();
});

// Helper to get guests for a bridge on a specific node
const getGuestsOnBridge = (nodeName: string, bridge: string) => {
    if (!topologyData.value || !topologyData.value.guests) return [];
    
    // Normalize bridge name
    const targetBridge = bridge ? bridge.trim() : '';
    
    return Object.values(topologyData.value.guests).filter((g: any) => {
        if (!g.networks) return false;
        return g.node === nodeName && g.networks.some((n: any) => (n.bridge && n.bridge.trim()) === targetBridge);
    });
};

// Helper to get VLAN tag for a guest on a specific bridge
const getGuestVlanOnBridge = (guest: any, bridge: string) => {
    if (!guest || !guest.networks) return null;
    const targetBridge = bridge ? bridge.trim() : '';
    const netEntry = guest.networks.find((n: any) => n.bridge && n.bridge.trim() === targetBridge);
    return netEntry?.tag || null;
};

// Navigation: Click on node name -> open Node Info modal
const navigateToNode = (nodeName: string) => {
    router.push({ path: '/nodes', query: { openInfo: nodeName } });
};

// Navigation: Click on VM/CT -> open VM details modal
const navigateToVM = (guest: any) => {
    if (!guest) return;
    const vmid = guest.id || guest.vmid;
    const vmType = guest.type === 'ct' || guest.type === 'lxc' ? 'lxc' : 'qemu';
    router.push({ path: '/vms', query: { openVm: String(vmid), type: vmType } });
};

// Helper to get bond mode for a port (if it's a bond interface)
const getBondMode = (nodeInterfaces: any[], portName: string) => {
    if (!nodeInterfaces || !portName.startsWith('bond')) return null;
    
    const bondIface = nodeInterfaces.find((i: any) => i.iface === portName && i.type === 'bond');
    if (!bondIface || !bondIface.bond_mode) return null;
    
    // Map bond mode to human-readable name
    const modeMap: Record<string, string> = {
        'balance-rr': 'RR',
        'active-backup': 'Active-Backup',
        'balance-xor': 'XOR',
        'broadcast': 'Broadcast', 
        '802.3ad': 'LACP',
        'balance-tlb': 'TLB',
        'balance-alb': 'ALB'
    };
    
    return modeMap[bondIface.bond_mode] || bondIface.bond_mode;
};

// Helper to get bond slave interfaces
const getBondSlaves = (nodeInterfaces: any[], portName: string): string[] | null => {
    if (!nodeInterfaces || !portName.startsWith('bond')) return null;
    
    const bondIface = nodeInterfaces.find((i: any) => i.iface === portName && i.type === 'bond');
    if (!bondIface) return null;
    
    // Proxmox uses 'slaves' field for bond interfaces
    if (bondIface.slaves) {
        return bondIface.slaves.split(' ').filter((s: string) => s.trim());
    }
    
    // Alternative: bond_slaves or bond-slaves
    if (bondIface.bond_slaves) {
        return bondIface.bond_slaves.split(' ').filter((s: string) => s.trim());
    }
    
    return null;
};

// Implementation
const loadMonitorData = async () => {
    try {
        const nodeId = await getFirstPVENodeId();
        if (!nodeId) return;

        const res = await haService.getMonitor(nodeId);
        store.setAnalysisResult(res.data);
    } catch (e) {
        console.error('Error loading monitor data', e);
    }
};

// --- Cluster Management Functions ---

const fetchClusters = async () => {
    try {
        const res = await clustersService.list();
        clusters.value = res.data;
        
        // Auto-select logic
        if (clusters.value.length > 0) {
            // Check if current selection is still valid
            const exists = selectedClusterId.value && clusters.value.find(c => c.id === selectedClusterId.value);
            
            if (!exists) {
                // Select default or first
                const def = clusters.value.find(c => c.is_default);
                selectedClusterId.value = def ? def.id : clusters.value[0]!.id;
            }
        } else {
            selectedClusterId.value = null;
        }
    } catch (e) {
        console.error("Failed to fetch clusters", e);
    }
};

const selectCluster = (id: number) => {
    selectedClusterId.value = id;
    // Tell store to use this cluster context
    // We assume the store has been updated to accept cluster ID, or we pass it
    // For now, we set a property on the store instance if possible, or just rely on backend using default if not passed
    // Ideally: store.setClusterId(id);
    refreshAll();
};

const startEditCluster = (cluster?: ProxmoxCluster) => {
    if (cluster) {
        editingClusterId.value = cluster.id;
        clusterConfig.name = cluster.name;
        clusterConfig.hosts = cluster.hosts;
        clusterConfig.user = cluster.api_user || '';
        clusterConfig.password = ''; // Don't show password
        clusterConfig.verify_ssl = cluster.verify_ssl;
        clusterConfig.is_default = cluster.is_default;
        isEditingCluster.value = true;
    } else {
        editingClusterId.value = null;
        clusterConfig.name = '';
        clusterConfig.hosts = '';
        clusterConfig.user = 'root@pam';
        clusterConfig.password = '';
        clusterConfig.verify_ssl = false;
        clusterConfig.is_default = clusters.value.length === 0;
        isEditingCluster.value = true;
    }
};

const cancelEditCluster = () => {
    isEditingCluster.value = false;
    editingClusterId.value = null;
};

const saveCluster = async () => {
    const payload: any = {
        name: clusterConfig.name,
        hosts: clusterConfig.hosts,
        api_user: clusterConfig.user,
        verify_ssl: clusterConfig.verify_ssl,
        is_default: clusterConfig.is_default
    };
    
    if (clusterConfig.password) {
        payload.api_password = clusterConfig.password;
    }
    
    try {
        if (editingClusterId.value) {
            await clustersService.update(editingClusterId.value, payload);
        } else {
            await clustersService.create(payload);
        }
        await fetchClusters();
        isEditingCluster.value = false;
        editingClusterId.value = null;
    } catch (e: any) {
        console.error("Failed to save cluster", e);
        const msg = e.response?.data?.detail || e.message;
        toast.error(t('cluster.erroreSalva'), msg);
    }
};

const deleteCluster = async (id: number) => {
    if (!await confirmDangerous(t('cluster.confElimina'))) return;
    try {
        await clustersService.delete(id);
        await fetchClusters();
    } catch (e) {
        console.error("Failed to delete cluster", e);
    }
};

// --- CONFIG ACTIONS REPLACED BY MULTI-CLUSTER ---
// Old loadClusterConfig/saveClusterConfig removed.

const refreshAll = async () => {
    // If we have selected cluster, we might want to pass it
    await store.fetchHAData(true);
    if(activeTab.value === 'config') {
        await fetchClusters();
    }
    if(activeTab.value === 'monitor') await loadMonitorData();
};

onMounted(async () => {
    await fetchClusters();
    store.fetchHAData();
    loadMonitorData();
    store.startBackgroundRefresh();
});

// Helper to get node ID — preferisce membro cluster pvecm
const getFirstPVENodeId = async () => {
    try {
        const res = await haService.getClusterEntry();
        if (res.data.entry_node_id) return res.data.entry_node_id;
    } catch (e) {
        toast.error(t('cluster.erroreRileva'), errorMessage(e));
    }
    try {
        const nodesRes = await nodesService.getNodes();
        const nodes = nodesRes.data;
        const pve = nodes.find((n) => n.node_type === 'pve' || !n.node_type);
        if (pve) return pve.id;
        if (nodes.length > 0) return nodes[0]!.id;
    } catch {
        /* ignore */
    }
    return null;
};

// --- CONFIG ACTIONS ---
// Falso = copia non riuscita: chi la chiede si ferma, la pagina promette
// che la copia c'è prima di ogni operazione.
const triggerClusterBackup = async (): Promise<boolean> => {
    try {
        await haService.backupClusterConfig();
        return true;
    } catch (e) {
        toast.error(t('cluster.erroreBackup'), errorMessage(e));
        return false;
    }
};
const addNodeToCluster = async () => {
   if(!await confirmDangerous(t('cluster.confAggiungiNodo', { ip: newNodeIP.value }))) return;
   const nodeId = await getFirstPVENodeId();
   if (!nodeId) return;

   try {
       const res = await haService.addClusterNode(nodeId, newNodeIP.value);
       const d = res.data;
       if (d.success) { toast.success(t('cluster.nodoAggiunto')); refreshAll(); }
       else toast.error(t('comune.errore'), d.message);
   } catch(e) { toast.error(t('comune.errore'), errorMessage(e)); }
};

// --- HA ACTIONS ---
const getHAStateClass = (state: string) => {
    if(state === 'started') return 'badge-success';
    if(state === 'stopped') return 'badge-secondary';
    return 'badge-warning';
};

// `sid` è «vm:100» o «ct:101»: accanto va il nome della macchina.
const nomeRisorsa = (res: any) => {
    const nome = store.availableGuests.find(g => g.sid === res.sid)?.name;
    return nome ? `${res.sid} · ${nome}` : res.sid;
};

// Le rotte HA rispondono 200 anche quando il nodo rifiuta: l'esito è in `success`.
const esigiRiuscita = (d: { success: boolean; message: string }) => {
    if (!d.success) throw new Error(d.message);
};

const removeFromHA = async (res: any) => {
    if(!await confirmDangerous(t('cluster.confRisorsa', { nome: nomeRisorsa(res) }))) return;
    const nodeId = await getFirstPVENodeId();
    if (!nodeId) return;
    try {
        const [tipo, vmid] = String(res.sid).split(':');
        esigiRiuscita((await haService.removeResource(nodeId, vmid!, tipo!)).data);
        refreshAll();
    } catch(e) { toast.error(t('comune.errore'), errorMessage(e)); }
};

const deleteHAGroup = async (groupName: string) => {
     if(!await confirmDangerous(t('cluster.confGruppo', { nome: groupName }))) return;
     const nodeId = await getFirstPVENodeId();
     if (!nodeId) return;
     try {
         esigiRiuscita((await haService.deleteGroup(nodeId, groupName)).data);
         refreshAll();
     } catch(e) { toast.error(t('comune.errore'), errorMessage(e)); }
};

const toggleGuestForHA = (vmid: number) => {
    const idx = selectedGuestsForHA.value.indexOf(vmid);
    if(idx === -1) selectedGuestsForHA.value.push(vmid);
    else selectedGuestsForHA.value.splice(idx,1);
};

const toggleSelectAllGuests = () => {
    if(allGuestsSelected.value) selectedGuestsForHA.value = [];
    else selectedGuestsForHA.value = store.availableGuests.filter(g => !g.in_ha).map(g => g.vmid);
};

const selectAllGuests = () => toggleSelectAllGuests();

const addSelectedGuestsToHA = async () => {
    const nodeId = await getFirstPVENodeId();
    if (!nodeId) return;

    const nonRiuscite: number[] = [];
    for (const vmid of selectedGuestsForHA.value) {
        const guest = store.availableGuests.find(g => g.vmid === vmid);
        if (!guest) continue;

        try {
            esigiRiuscita((await haService.addResource(nodeId, {
                vmid,
                vm_type: guest.type,
                group: newHAResource.group || null,
                state: newHAResource.state,
                max_restart: 1,
                max_relocate: 1,
            })).data);
        } catch(e) {
            nonRiuscite.push(vmid);
            toast.error(t('cluster.erroreAggiungiHa', { nome: `${vmid} · ${guest.name}` }), errorMessage(e));
        }
    }
    // Restano scelte solo quelle non entrate, per riprovare.
    selectedGuestsForHA.value = nonRiuscite;
    refreshAll();
};

const toggleNodeForGroup = (name: string) => {
    const idx = selectedNodesForGroup.value.findIndex(n => n.name === name);
    if(idx === -1) selectedNodesForGroup.value.push({name, priority: 1});
    else selectedNodesForGroup.value.splice(idx, 1);
};

const createHAGroupFromSelection = async () => {
    if(!newHAGroup.name) return;
    const nodeId = await getFirstPVENodeId();
    if (!nodeId) return;

    const nodes = selectedNodesForGroup.value.map(n => n.name);

    try {
        esigiRiuscita((await haService.createGroup(nodeId, {
            name: newHAGroup.name,
            nodes,
            restricted: false,
            nofailback: false,
        })).data);
    } catch(e) { toast.error(t('comune.errore'), errorMessage(e)); return; }
    newHAGroup.name = '';
    selectedNodesForGroup.value = [];
    refreshAll();
};

// --- DANGEROUS OPS ---
const removeNodeFromCluster = async (name: string) => {
    if(!await confirmDangerous(t('cluster.confTogli', { nome: name }))) return;
    if(!await confirmDangerous(t('cluster.confTogli2'))) return;

    if (!await triggerClusterBackup()) return;

    const nodeId = await getFirstPVENodeId();
    if (!nodeId) return;
    try {
        const res = await haService.removeClusterNode(nodeId, name);
        const d = res.data;
        if (d.success) { toast.success(t('cluster.rimosso')); refreshAll(); }
        else toast.error(t('comune.errore'), d.message);
    } catch(e) { toast.error(t('comune.errore'), errorMessage(e)); }
};

const cleanNodeReferences = async (name: string) => {
    if(!await confirmDangerous(t('cluster.confPulisci', { nome: name }))) return;

    if (!await triggerClusterBackup()) return;

    const nodeId = await getFirstPVENodeId();
    if (!nodeId) return;
    try {
        await haService.cleanClusterNode(nodeId, name);
        toast.success(t('cluster.pulito'));
    } catch(e) { toast.error(t('comune.errore'), errorMessage(e)); }
};
// --- HELPER FUNCTIONS ---

const formatBytes = (bytes: number) => {
    if (!bytes || isNaN(bytes)) return 'N/A';
    const gb = bytes / (1024 * 1024 * 1024);
    if (gb >= 1) return gb.toFixed(1) + ' GB';
    const mb = bytes / (1024 * 1024);
    return mb.toFixed(0) + ' MB';
};

const formatPercentDirect = (val: number) => {
    if (val === undefined || val === null || isNaN(val)) return 'N/A';
    return val.toFixed(1) + '%';
};

const getGuestsForNode = (nodeName: string) => {
    if (!lastAnalysis.value || !lastAnalysis.value.guests) return [];
    const guests = lastAnalysis.value.guests;
    const nodeGuests = [];
    for (const id in guests) {
        const guest = guests[id];
        if (guest.node_current === nodeName) {
            nodeGuests.push({ ...guest, id });
        }
    }
    return nodeGuests.sort((a, b) => (a.name || a.id).localeCompare(b.name || b.id));
};

const getGuestCount = (nodeName: string, guestType: 'qemu' | 'lxc') => {
    if (!lastAnalysis.value || !lastAnalysis.value.guests) return 0;
    const guests = lastAnalysis.value.guests;
    let count = 0;
    const proxlbType = guestType === 'qemu' ? 'vm' : 'ct';
    for (const id in guests) {
        const guest = guests[id];
        if (guest.node_current === nodeName && guest.type === proxlbType) {
            count++;
        }
    }
    return count;
};

const getNodeStatus = (node: any) => {
    if (node.pressure_score > 50) return t('cluster.sCritico');
    if (node.pressure_score > 20) return t('cluster.sAttenzione');
    return t('cluster.sSano');
};





const getGuestTooltip = (guest: any) => {
    const name = guest.name || guest.id;
    const type = guest.type === 'vm' ? 'VM' : 'Container';
    const cpu = guest.cpu_used ? (guest.cpu_used * 100).toFixed(1) + '%' : 'N/A';
    const mem = guest.memory_used ? formatBytes(guest.memory_used) : 'N/A';
    const disk = guest.disk_used ? formatBytes(guest.disk_used) : 'N/A';
    const netIn = guest.network_in ? formatBytes(guest.network_in) : '0 B';
    const netOut = guest.network_out ? formatBytes(guest.network_out) : '0 B';
    return `${type}: ${name} (ID: ${guest.id})\nCPU: ${cpu}\nMem: ${mem}\nDisk: ${disk}\nNet In: ${netIn}/s\nNet Out: ${netOut}/s`;
};

const toggleTopology = (nodeName: string) => {
    showTopology.value[nodeName] = !showTopology.value[nodeName];
};

const getNetworkTopology = (nodeName: string) => {
    const topology: Record<string, Record<string, any[]>> = {};
    const guests = getGuestsForNode(String(nodeName));
    
    guests.forEach(g => {
        const networks = g.networks || [];
        if (networks.length === 0) return;

        networks.forEach((net: any) => {
            const bridge = net.bridge || 'Unknown';
            const vlan = net.tag || 'untagged';
            
            if (!topology[bridge]) topology[bridge] = {};
            if (!topology[bridge][vlan]) topology[bridge][vlan] = [];
            
            topology[bridge][vlan].push({
                id: g.id,
                type: g.type,
                iface: net.id || net.ifname || 'net?'
            });
        });
    });
    
    // Sort keys
    const sortedTopology: Record<string, any> = {};
    Object.keys(topology).sort().forEach(bridge => {
        sortedTopology[bridge] = {};
        Object.keys(topology[bridge] || {}).sort((a, b) => {
            if (a === 'untagged') return -1;
            if (b === 'untagged') return 1;
            return parseInt(a) - parseInt(b);
        }).forEach(vlan => {
            sortedTopology[bridge]![vlan] = topology[bridge]![vlan];
        });
    });
    
    return sortedTopology;
};
</script>

<style scoped>
.cluster-page { }
.page-header { display: flex; justify-content: space-between; margin-bottom: 16px; }
.page-title { font-size: 1.8rem; font-weight: bold; margin: 0; }
.page-subtitle { color: var(--text-secondary); margin: 4px 0 0 0; }
.tab-btn.danger-tab:hover { color: var(--color-danger-fg); }
.tab-btn.danger-tab.active { color: var(--color-danger-fg); border-bottom-color: var(--color-danger-fg); }

.card { margin-bottom: var(--space-3); }
.form-grid { display: grid; gap: 16px; max-width: 600px; }
.form-grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
.full-width { grid-column: 1 / -1; }
.form-input { width: 100%; background: var(--bg-secondary); border: 1px solid var(--border-color); color: var(--text-primary); padding: 8px 12px; border-radius: 6px; }
.form-group label { display: block; margin-bottom: 6px; color: var(--text-secondary); font-size: 0.9rem; }
.badge { padding: 2px 8px; border-radius: 4px; font-size: var(--t-small); font-weight: 600; text-transform: uppercase; }
.badge-success { background: var(--color-success-dim); color: var(--color-success-fg); }
.badge-danger { background: var(--color-danger-dim); color: var(--color-danger-fg); }
.badge-info { background: var(--color-info-dim); color: var(--color-info-fg); }

/* Cluster Status Badge */
.cluster-status-badge { padding: 6px 16px; border-radius: 20px; font-size: 0.85rem; font-weight: 600; text-transform: uppercase; }
.cluster-status-badge.status-initialized { background: var(--color-success-dim); color: var(--color-success-fg); border: 1px solid var(--color-success); }
.cluster-status-badge.status-warning { background: var(--color-warning-dim); color: var(--color-warning-fg); border: 1px solid var(--color-warning-fg); }
.cluster-status-badge.status-not-configured { background: var(--color-bg-element); color: var(--color-info-fg); border: 1px solid var(--color-border); }
.cluster-status-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 16px; margin-top: 16px; }
.status-item { display: flex; flex-direction: column; background: var(--bg-secondary); padding: 12px; border-radius: 6px; }
.status-item .label { font-size: var(--t-small); color: var(--text-secondary); text-transform: uppercase; }
.status-item strong { font-size: 1.2rem; margin-top: 4px; }
.spinner-sm { display: inline-block; width: 12px; height: 12px; border: 2px solid currentColor; border-top-color: transparent; border-radius: 50%; animation: spin 1s linear infinite; }
@keyframes spin { 0% { transform: rotate(0deg); } 100% { transform: rotate(360deg); } }
.text-xs { font-size: var(--t-small); }
.text-sm { font-size: 0.875rem; }
.font-mono { font-family: monospace; }
/* Monitor Styles */
.monitor-panel { animation: fadeIn 0.3s ease; }
.monitor-summary { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 16px; }
.summary-card { background: var(--bg-surface); border: 1px solid var(--border-color); padding: 16px; border-radius: 8px; display: flex; flex-direction: column; align-items: center; }
.summary-label { font-size: var(--t-small); text-transform: uppercase; color: var(--text-secondary); margin-bottom: 4px; }
.summary-value { font-size: 1.8rem; font-weight: bold; }
.text-success { color: var(--color-success-fg); }
.text-danger { color: var(--color-danger-fg); }

.nodes-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(350px, 1fr)); gap: 14px; }
.node-card { background: var(--bg-surface); border: 1px solid var(--border-color); border-radius: 8px; padding: 16px; transition: transform 0.2s, box-shadow 0.2s; }
.node-card:hover { box-shadow: var(--shadow-sm); }
.node-card.status-critical { border-color: var(--color-danger-fg); box-shadow: inset 4px 0 0 var(--color-danger); }
.node-card.status-warning { border-color: var(--color-warning-fg); }

.node-header { display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 16px; padding-bottom: 12px; border-bottom: 1px solid var(--border-color); }
.node-title h3 { margin: 0 0 4px 0; font-size: 1.1rem; }
.node-status { font-size: var(--t-small); padding: 2px 6px; border-radius: 4px; font-weight: 600; text-transform: uppercase; }
.node-status.status-healthy { background: var(--color-success-dim); color: var(--color-success-fg); }
.node-status.status-warning { background: var(--color-warning-dim); color: var(--color-warning-fg); }
.node-status.status-critical { background: var(--color-danger-dim); color: var(--color-danger-fg); }

.node-score { font-size: var(--t-small); font-weight: bold; padding: 4px 8px; border-radius: 4px; background: var(--color-bg-element); }
.score-healthy { color: var(--color-success-fg); }
.score-warning { color: var(--color-warning-fg); }
.score-critical { color: var(--color-danger-fg); }

.metrics-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.metric-item { background: var(--bg-secondary); padding: 8px 12px; border-radius: 6px; }
.metric-label { display: flex; justify-content: space-between; font-size: var(--t-small); color: var(--text-secondary); margin-bottom: 4px; }
.metric-value { color: var(--text-primary); font-weight: 600; }
.progress-bar { height: 4px; background: var(--color-bg-element); border-radius: 2px; overflow: hidden; margin-top: 4px; }
.progress-fill { height: 100%; border-radius: 2px; transition: width 0.3s ease; background: var(--color-info); }
.bg-success { background: var(--color-success); }
.bg-warning { background: var(--color-warning); }
.bg-danger { background: var(--color-danger); }
.metric-subtext { font-size: var(--t-small); color: var(--text-disabled); margin-top: 2px; text-align: right; }

/* Guest Indicators */
.guest-indicators { margin-top: 16px; background: var(--bg-secondary); padding: 10px; border-radius: 8px; }
.guest-indicators-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }
.indicator-title { font-size: var(--t-small); font-weight: 600; color: var(--text-secondary); }
.guest-chips-grid { display: flex; flex-wrap: wrap; gap: 4px; }
.guest-chip { display: inline-flex; align-items: center; gap: 4px; height: 22px; padding: 0 6px; border-radius: 4px; font: inherit; font-size: var(--t-small); cursor: pointer; background: var(--color-bg-surface); color: var(--color-text-primary); border: 1px solid var(--color-border); }
.guest-chip.vm { background: var(--color-info-dim); color: var(--color-info-fg); border-color: var(--color-border); }
.guest-chip.ct { background: var(--color-bg-element); color: var(--color-text-secondary); border-color: var(--color-border); }
.guest-chip:hover { border-color: var(--color-primary); color: var(--color-primary); }
.cl-riga { cursor: pointer; }
.cl-chevron { vertical-align: -2px; margin-right: 4px; }
.cl-nome { background: none; border: 0; padding: 0; font: inherit; font-weight: 600; color: var(--color-text-primary); cursor: pointer; }
.cl-nome:hover { color: var(--color-primary); text-decoration: underline; }
.cl-dettaglio td { background: var(--color-bg-element); padding: 4px 10px; }
.cl-sottotitolo { font-size: var(--t-small); color: var(--color-text-secondary); margin: 2px 0 6px; }
.btn-text { background: none; border: none; padding: 0; color: var(--accent-primary); cursor: pointer; font-size: var(--t-small); text-decoration: underline; }

/* Network Topology - New Styles */
.topology-panel { padding: 16px; }

.topology-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(340px, 1fr));
    gap: 14px;
}

.topology-node-card {
    background: var(--bg-surface);
    border: 1px solid var(--border-color);
    border-radius: 8px;
    overflow: hidden;
    display: flex;
    flex-direction: column;
}

.topology-node-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 16px;
    background: var(--bg-secondary);
    border-bottom: 1px solid var(--border-color);
}

.topology-node-icon {
    width: 40px;
    height: 40px;
    border-radius: 8px;
    background: var(--color-info-dim);
    border: 1px solid var(--color-border);
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 1.25rem;
}

.topology-node-content {
    padding: 16px;
    display: flex;
    flex-direction: column;
    gap: 14px;
}

.topology-section {}

.topology-section-title {
    font-size: var(--t-small);
    text-transform: uppercase;
    color: var(--text-secondary);
    font-weight: 600;
    margin: 0 0 12px 0;
    letter-spacing: 0.05em;
}

.topology-iface-list {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
}

.topology-iface-chip {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 4px 10px;
    background: var(--bg-secondary);
    border: 1px solid var(--border-color);
    border-radius: 4px;
    font-size: var(--t-small);
    font-family: var(--font-mono);
}

.topology-iface-chip.active {
    background: var(--color-success-dim);
    border-color: var(--color-success);
    color: var(--color-success-fg);
}

.iface-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--text-tertiary);
}

.iface-dot.active {
    background: var(--color-success);
    box-shadow: none;
}

.topology-bridges-list {
    display: flex;
    flex-direction: column;
    gap: 12px;
}

.topology-bridge-box {
    background: var(--bg-secondary);
    border: 1px solid var(--border-color);
    border-radius: 6px;
    overflow: hidden;
}

.topology-bridge-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 10px 12px;
    background: var(--color-bg-element);
    border-bottom: 1px solid var(--border-color);
}

.bridge-name {
    font-family: var(--font-mono);
    font-weight: 600;
    font-size: 0.9rem;
    color: var(--color-warning-fg);
}

.bridge-cidr {
    font-size: var(--t-small);
    padding: 2px 6px;
    background: var(--bg-body);
    border-radius: 4px;
    border: 1px solid var(--border-color);
    color: var(--text-secondary);
}

.bridge-ports-info {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 12px;
    background: var(--color-bg-element);
    border-bottom: 1px solid var(--border-color);
    flex-wrap: wrap;
}

.bridge-ports-label {
    font-size: var(--t-small);
    color: var(--text-tertiary);
    text-transform: uppercase;
    font-weight: 600;
}

.bridge-ports-list {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
}

.bridge-port-chip {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 2px 8px;
    font-size: var(--t-small);
    font-family: var(--font-mono);
    background: var(--bg-body);
    border: 1px solid var(--border-color);
    border-radius: 4px;
    color: var(--text-secondary);
}

.bridge-port-chip.bond {
    background: var(--color-info-dim);
    border-color: var(--color-info);
    color: var(--color-info-fg);
}

.bond-mode-badge {
    font-size: var(--t-small);
    padding: 1px 4px;
    background: var(--color-success-dim);
    color: var(--color-success-fg);
    border-radius: 3px;
    font-weight: 600;
    text-transform: uppercase;
}

.bridge-port-group {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 4px;
}

.bond-slaves {
    display: flex;
    align-items: center;
    gap: 4px;
    flex-wrap: wrap;
}

.slaves-arrow {
    color: var(--text-tertiary);
    font-size: var(--t-small);
    margin: 0 2px;
}

.slave-nic {
    font-size: var(--t-small);
    font-family: var(--font-mono);
    padding: 1px 6px;
    background: var(--color-bg-element);
    border: 1px solid var(--color-border);
    border-radius: 3px;
    color: var(--color-text-secondary);
}

.topology-guests {
    padding: 8px;
    display: flex;
    flex-direction: column;
    gap: 6px;
}

.topology-guest-item {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 8px 10px;
    background: var(--bg-body);
    border: 1px solid var(--border-color);
    border-radius: 4px;
    font-size: var(--t-small);
    transition: border-color 0.2s;
}

.topology-guest-item:hover {
    border-color: var(--accent-primary);
}

.topology-guest-item.vm { border-left: 3px solid var(--color-info); }
.topology-guest-item.ct { border-left: 3px solid var(--color-border); }

.guest-icon {
    font-size: 1rem;
    opacity: 0.8;
}

.guest-info {
    display: flex;
    flex-direction: column;
    gap: 2px;
    flex: 1;
    min-width: 0;
}

.guest-info strong {
    font-size: 0.85rem;
    color: var(--text-primary);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}

.guest-id {
    font-size: var(--t-small);
    color: var(--text-tertiary);
}

.no-guests {
    font-size: var(--t-small);
    color: var(--text-tertiary);
    text-align: center;
    padding: 12px;
    font-style: italic;
}

.node-footer { margin-top: 12px; border-top: 1px solid var(--border-color); padding-top: 12px; display: flex; justify-content: space-between; align-items: center; font-size: var(--t-small); color: var(--text-secondary); }
.guest-counts { display: flex; gap: 8px; }
.guest-badge { padding: 2px 6px; border-radius: 4px; background: var(--bg-secondary); border: 1px solid var(--border-color); }
.guest-badge.vm { color: var(--color-info-fg); }
.guest-badge.ct { color: var(--color-text-secondary); }
</style>
