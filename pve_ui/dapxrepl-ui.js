/*
 * DA-PXREPL — voce nel menu Datacenter della UI di Proxmox VE (13/12/2026).
 *
 * Tappa 1: collegamento. La voce apre DA-PXREPL in una scheda nuova, col suo login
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
        if (typeof PVE === 'undefined' || !PVE.dc || !PVE.dc.Config
            || typeof PVE.dc.Config.prototype.initComponent !== 'function') {
            throw new Error('PVE.dc.Config non disponibile');
        }
        var proto = PVE.dc.Config.prototype;
        if (proto.dapxreplMenuPatched) { return; }
        var orig = proto.initComponent;
        proto.initComponent = function () {
            orig.apply(this, arguments);
            try { inietta(this); } catch (e) { warn('menu non iniettato: ' + (e && e.message)); }
        };
        proto.dapxreplMenuPatched = true;
    } catch (e) {
        warn('patch disattivata: ' + (e && e.message));
    }
})();
