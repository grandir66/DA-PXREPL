/*
 * DA-PXREPL — voce nel menu Datacenter della UI di Proxmox VE (13/12/2026).
 *
 * Tappa 1: collegamento nel menu Datacenter. Tappa 2: voce «DA-PXREPL» nel menu di
 * ogni VM e CT con i suoi job e «Avvia ora» (servizio sul nodo, pannello_server.py).
 *
 * Collegamento: La voce apre DA-PXREPL in una scheda nuova, col suo login
 * e la sua 2FA: l'app vieta di essere incorniciata (frame-ancestors 'none', 3.28.4)
 * e non si allenta. Tappa 2 (pannelli sulla VM, accesso col ticket di Proxmox) è
 * a livello completo: piano in TASKS.md.
 *
 * Tecnica presa da ANAS e già usata da ProxReporter: patch di initComponent (mai
 * Ext.override), gruppo aggiunto allo store e ai savedItems, tutto in try/catch.
 */
(function () {
    'use strict';

    // L'installatore scrive qui l'indirizzo dell'app del sito.
    var URL_APP = '__DAPXREPL_URL__';
    // Pannelli sulla VM: li accende l'installatore quando il servizio del nodo è configurato.
    var PANNELLI_VM = '__PANNELLI_VM__' === 'si';

    function warn(msg) {
        try { console.warn('[DA-PXREPL] ' + msg); } catch (e) { /* niente */ }
    }

    function apri() {
        window.open(URL_APP, 'dapxrepl');
    }

    function carta() {
        var enc = Ext.String.htmlEncode;
        return {
            xtype: 'panel',
            itemId: 'dapxrepl',
            title: 'DA-PXREPL',
            iconCls: 'fa fa-clone',
            bodyPadding: 20,
            scrollable: true,
            tbar: [{ text: 'Apri DA-PXREPL', iconCls: 'fa fa-external-link', handler: apri }],
            html: '<h2><i class="fa fa-clone"></i> DA-PXREPL</h2>' +
                '<p>Repliche, snapshot, backup e ripristino PBS, sync NAS e migrazioni del cluster.</p>' +
                '<p>Si apre in una scheda a parte, con il suo accesso: <a href="' + enc(URL_APP) +
                '" target="dapxrepl">' + enc(URL_APP) + '</a></p>',
        };
    }


    // ---------------------------------------------------------- VM e CT --
    // Tappa 2: i job DA-PXREPL della VM. Il browser parla solo con il servizio
    // sul nodo (porta 8009), che verifica il ticket e chiama il DA-PXREPL con la
    // sua chiave: qui non passa nessuna credenziale.

    var PORTA = 8009;
    var TIPI = {
        replica: 'Replica ZFS', replica_pbs: 'Replica via PBS', backup_pbs: 'Backup PBS',
        snapshot_vm: 'Snapshot', ripristino_pbs: 'Ripristino PBS', migrazione: 'Migrazione',
    };

    function servizio(vmid, coda) {
        return 'https://' + window.location.hostname + ':' + PORTA + '/vm/' + vmid + (coda || '');
    }

    function avvisoCertificato() {
        var b = 'https://' + window.location.hostname + ':' + PORTA + '/';
        return '<i class="fa fa-exclamation-triangle warning"></i> Il servizio DA-PXREPL del nodo non risponde. ' +
            'Se è la prima volta da questo browser apri <a href="' + Ext.String.htmlEncode(b) + '" target="_blank">' +
            Ext.String.htmlEncode(b) + '</a>, accetta il certificato (è quello di Proxmox) e premi «Aggiorna».';
    }

    function chiama(vmid, coda, metodo) {
        var opz = { method: metodo || 'GET', credentials: 'include', headers: {} };
        if (metodo === 'POST') { opz.headers['X-DAPXREPL'] = '1'; }
        return fetch(servizio(vmid, coda), opz).then(function (r) {
            return r.json().then(function (j) {
                return { ok: r.ok, dati: j, errore: j && (j.errore || j.detail) };
            }, function () { return { ok: false, errore: 'Risposta non leggibile (' + r.status + ')' }; });
        }, function () { return { ok: false, rete: true }; });
    }

    function quando(iso) {
        if (!iso) { return '—'; }
        var d = new Date(iso);
        return isNaN(d) ? Ext.String.htmlEncode(iso) : d.toLocaleString('it-IT', { dateStyle: 'short', timeStyle: 'short' });
    }

    function esito(v) {
        if (!v) { return '—'; }
        var s = String(v).toLowerCase();
        var i = s === 'success' ? 'fa-check-circle good'
            : (s === 'running' ? 'fa-refresh fa-spin'
                : (s === 'warning' || s === 'partial' ? 'fa-exclamation-triangle warning' : 'fa-times-circle critical'));
        return '<i class="fa ' + i + '"></i> ' + Ext.String.htmlEncode(v);
    }

    function pannelloVm(vmid) {
        var store = Ext.create('Ext.data.Store', {
            fields: ['tipo', 'id', 'nome', 'ruolo', 'attivo', 'pianificazione', 'prossima', 'ultima',
                'ultimo_esito', 'nodo', 'destinazione', 'avviabile'],
        });
        var grid;
        var messaggio = function (html) { grid.down('#messaggio').setHtml(html || ''); };
        var carica = function () {
            chiama(vmid).then(function (r) {
                if (!grid || grid.isDestroyed) { return; }
                if (!r.ok) {
                    store.removeAll();
                    messaggio(r.rete ? avvisoCertificato()
                        : '<i class="fa fa-times-circle critical"></i> ' + Ext.String.htmlEncode(r.errore || 'Errore'));
                    return;
                }
                store.loadData(r.dati.job || []);
                messaggio(r.dati.job && r.dati.job.length ? ''
                    : '<i class="fa fa-info-circle"></i> Nessun job DA-PXREPL copre questa VM.');
            });
        };
        var avvia = function (rec) {
            Ext.Msg.confirm('Avvia ora', 'Avviare adesso «' + Ext.String.htmlEncode(rec.get('nome')) + '» (' +
                Ext.String.htmlEncode(TIPI[rec.get('tipo')] || rec.get('tipo')) + ')?', function (b) {
                if (b !== 'yes') { return; }
                chiama(vmid, '/avvia/' + rec.get('tipo') + '/' + rec.get('id'), 'POST').then(function (r) {
                    Ext.Msg.alert('Avvia ora', r.ok ? Ext.String.htmlEncode((r.dati && r.dati.message) || 'Avviato.')
                        : (r.rete ? avvisoCertificato() : Ext.String.htmlEncode(r.errore || 'Non avviato.')));
                    setTimeout(carica, 1500);
                });
            });
        };
        grid = Ext.create('Ext.grid.Panel', {
            store: store,
            emptyText: '',
            tbar: [
                { text: 'Aggiorna', iconCls: 'fa fa-refresh', handler: function () { carica(); } },
                { text: 'Apri in DA-PXREPL', iconCls: 'fa fa-external-link', handler: apri },
                { xtype: 'box', itemId: 'messaggio', margin: '0 0 0 10' },
            ],
            columns: [
                { text: 'Tipo', dataIndex: 'tipo', width: 140, renderer: function (v) { return Ext.String.htmlEncode(TIPI[v] || v); } },
                { text: 'Job', dataIndex: 'nome', flex: 1, renderer: function (v, m, rec) {
                    var t = Ext.String.htmlEncode(v || '');
                    if (rec.get('ruolo') === 'copia') { t += ' <span style="opacity:.7">(questa VM è la copia)</span>'; }
                    if (!rec.get('attivo')) { t += ' <span style="opacity:.7">· spento</span>'; }
                    return t;
                } },
                { text: 'Da → a', width: 190, renderer: function (v, m, rec) {
                    return Ext.String.htmlEncode((rec.get('nodo') || '—') + (rec.get('destinazione') ? ' → ' + rec.get('destinazione') : ''));
                } },
                { text: 'Ultima corsa', dataIndex: 'ultima', width: 130, renderer: quando },
                { text: 'Esito', dataIndex: 'ultimo_esito', width: 120, renderer: esito },
                { text: 'Prossima', dataIndex: 'prossima', width: 130, renderer: quando },
                {
                    xtype: 'actioncolumn', width: 40, align: 'center',
                    items: [{
                        iconCls: 'fa fa-play', tooltip: 'Avvia ora',
                        isActionDisabled: function (v, r, c, item, rec) { return !rec.get('avviabile'); },
                        handler: function (g, r, c, item, e, rec) { avvia(rec); },
                    }],
                },
            ],
            listeners: { afterrender: carica },
        });
        return grid;
    }

    function iniettaVm(cfg) {
        var store = cfg && cfg.store;
        var saved = cfg && cfg.savedItems;
        var vmid = cfg && cfg.pveSelNode && cfg.pveSelNode.data && cfg.pveSelNode.data.vmid;
        if (!store || typeof store.getRoot !== 'function' || !saved || !vmid) {
            throw new Error('struttura del pannello della VM non riconosciuta');
        }
        var root = store.getRoot();
        if (root.findChild('id', 'dapxrepl-vm', false)) { return; }
        saved['dapxrepl-vm'] = {
            xtype: 'panel', itemId: 'dapxrepl-vm', title: 'DA-PXREPL', iconCls: 'fa fa-clone',
            layout: 'fit', border: 0,
            listeners: { afterrender: function (c) { if (!c.items.getCount()) { c.add(pannelloVm(vmid)); } } },
        };
        root.appendChild(Ext.create('Ext.data.TreeModel', {
            id: 'dapxrepl-vm', text: 'DA-PXREPL', iconCls: 'fa fa-clone', leaf: true,
        }));
    }

    function patch(classe, segno, fn) {
        if (!classe || typeof classe.prototype.initComponent !== 'function' || classe.prototype[segno]) { return; }
        var orig = classe.prototype.initComponent;
        classe.prototype.initComponent = function () {
            orig.apply(this, arguments);
            try { fn(this); } catch (e) { warn('menu non iniettato: ' + (e && e.message)); }
        };
        classe.prototype[segno] = true;
    }

    function inietta(cfg) {
        var store = cfg && cfg.store;
        var saved = cfg && cfg.savedItems;
        if (!store || typeof store.getRoot !== 'function' || !saved) {
            throw new Error('struttura del pannello Datacenter non riconosciuta');
        }
        var root = store.getRoot();
        if (root.findChild('id', 'dapxrepl', false)) { return; }
        var c = carta();
        saved[c.itemId] = c;
        root.appendChild(Ext.create('Ext.data.TreeModel', {
            id: c.itemId, text: 'DA-PXREPL', iconCls: c.iconCls, leaf: true,
        }));
    }

    try {
        if (URL_APP.indexOf('__') === 0) {
            throw new Error('indirizzo dell\'app non impostato dall\'installatore');
        }
        if (typeof PVE === 'undefined') { throw new Error('PVE non disponibile'); }
        patch(PVE.dc && PVE.dc.Config, 'dapxreplMenuPatched', inietta);
        if (PANNELLI_VM) {
            patch(PVE.qemu && PVE.qemu.Config, 'dapxreplVmPatched', iniettaVm);
            patch(PVE.lxc && PVE.lxc.Config, 'dapxreplVmPatched', iniettaVm);
        }
    } catch (e) {
        warn('patch disattivata: ' + (e && e.message));
    }
})();
