# CONTEXT.md — DA-PXREPL

> Bozza del 20/10/2026 ricavata dalla scheda del censimento (`docs/scheda-mappa.md`)
> nel lavoro `riorg-contesto-agenti`: chi lavora qui la completa sul modello
> `~/Progetti/_template/CONTEXT-TEMPLATE.md` (architettura, trappole, decisioni).

## 1. Cos'è e perché esiste

cruscotto backup/replica Proxmox (ZFS Sanoid/Syncoid, PBS)

Otto tipologie di attività sotto un solo cruscotto: replica VM, snapshot,
replica dati, sync NAS, backup e recovery PBS, backup host, migrazione live.

**3.24.1 rilasciata il 6 ottobre**: destinatario predefinito delle notifiche
`proxmox@domarc.it` (solo dove è vuoto). In esercizio: **DTS alla 3.26.0 dal 24 novembre** (chiavi SSH del cluster sparite il 06/11, vedi TASKS.md); prima 3.24.0 dal 22
settembre (scheduler con battito, il job segue la VM), Domarc alla 3.26.0 dal 24 novembre.

**Verifica del 24/11** (dettaglio in TASKS.md): l'LXC 124 di DTS è rimasto spento dal 12/11 al 24/11 dopo un riavvio di DTS-PX-04, 12 giorni senza repliche e senza avvisi; Domarc è stata portata alla 3.24.5 (rilasciata il 24/11) e il job 6 ripuntato sul firewall nuovo (VM 699): la prima corsa è da leggere. Anche DTS è alla 3.24.5 dal 24/11; le sue repliche, ferme dal 12/11, ripartono ai loro orari: da leggere.

**3.25.0 (24/11)**: syslog remoto (spento, aspetta indirizzo e porta di Wazuh), «Riallinea identità» (usato sulle 9 repliche di Domarc), avviso sulle repliche con avvio automatico. Il ritorno dalla replica all'originale come funzione del prodotto resta da progettare a livello completo (a DTS è stato fatto a mano il 24/11, vedi sotto). Anche DTS è alla 3.25.0 dal 24/11.

**3.26.0 (24/11)**: recupero all'avvio delle corse saltate (spento di default, acceso sui due siti dal 24/11), cache VM e stato dei nodi, rotazione delle copie in `update.sh`. Domarc e DTS sono alla 3.26.0. Su DA-Zabbix c'è il controllo esterno delle due appliance; in DA-Wazuh il modulo `da-pxrepl` (UDP 5517) è pronto ma non rilasciato, e il syslog è spento.

**3.27.0 (24/11 sera)**: «Ritorno all'originale» (scheda nel dettaglio VM della replica: «Prepara» a replica accesa, «Completa» con fermo breve; disco vecchio rinominato `dapx-vecchio-…` e mai cancellato; se l'originale non parte la replica si riaccende da sola), provato a Domarc su una VM di test; primo pezzo dell'interfaccia in due lingue, selettore nascosto. Domarc è alla 3.27.0 dal 24/11, DTS dal 25/11. Come funziona: `docs/identita-replica.md`; piano chiuso in `docs/superpowers/plans/2026-11-24-ritorno-all-originale.md`. Trappola: con un ritorno aperto (anche «non riuscito») i job di quella VM restano spenti e la corsa normale non parte; non c'è ancora un «Annulla ritorno».

**3.28.3 (25/11)**: i nomi scelti dall'utente (snapshot, dataset, storage, backup, job `pvesr`) passano da `backend/services/argomenti_sicuri.py` prima di entrare in un comando ssh (prima un «operator» poteva aggiungere un comando eseguito da root sul nodo); errori del backend a frase fissa tradotti in inglese dal frontend (`frontend/src/locales/backend-en.json`: una frase nuova nel backend va aggiunta lì, altrimenti il lint si ferma). **Domarc e DTS sono alla 3.28.3.** La valutazione di sicurezza del 25/11 sta fuori dal repo, nell'area clienti del MacBook (percorso in TASKS.md). Chi compone un comando ssh nuovo usa quei controlli o `shlex.quote`.

**3.30.0 (09/12)**: il prodotto legge dai nodi PBS job, task e spazi dei datastore ogni 15 minuti (`backend/services/pbs_raccolta.py`, rotte `/api/pbs`, quattro tabelle `pbs_*`), tiene lo storico giornaliero, li mostra nella scheda «Stato PBS» di Backup PBS (`frontend/src/components/pbs/PBSStatoPanel.vue`) e passa gli esiti dei task al collettore dei backup. Sola lettura sul PBS, nessun gettone: sul PBS l'API risponde in locale con `proxmox-backup-debug api get`. Nasce spenta, la accende un amministratore dalla scheda. **Domarc e DTS sono alla 3.30.0 dal 09/12; la lettura dai PBS è accesa a Domarc e, dal 09/12, anche a DTS (l'ha accesa Riccardo).** **3.31.0 (09/12)**: avvisi sui PBS (task non riusciti, datastore sopra l'85%, pieno stimato entro 60 giorni, garbage collection ferma) e una riga di registro per task finito, che col syslog remoto acceso va a Wazuh; **3.32.0 (09/12)**: nome della VM accanto all'id (dalla 3.31.1), scheda unica «Stato e ripristino» al posto di «Inventario e ripristino» e «Stato PBS», e in «Job di backup» i job `vzdump` degli host in sola lettura (`backend/services/pve_job_backup.py`, `frontend/src/components/pbs/PBSJobHost.vue`); **3.33.0 (09/12)**: la panoramica di Backup PBS mostra un riquadro per PBS con spazio e task delle 24 ore, più il riepilogo dei job (`PBSPanoramica.vue`); **Domarc alla 3.33.1 (poi 3.34.0, vedi sotto), DTS alla 3.33.0; DTS non si aggiorna fino al 11/12 compreso (Riccardo, 09/12), poi solo quando lo dice lui**; le due schede nuove non sono ancora state guardate a schermo. Manca il prodotto installato sul PBS (serve un PBS di prova). Deciso da Riccardo: il prodotto intero sul PBS serve per le installazioni di solo backup fornite da noi (la raccolta gira già anche in locale; l'installazione sul PBS è da fare). Piano e aperti in TASKS.md, sezione del 09/12.

**3.34.0 (09/12)**: repliche, colonna «Copie» nell'elenco dei job (quante copie `backup_*` restano sulla destinazione), pannello «Copie sulla destinazione» per VM e «Avvia VM di prova da qui» (clone, uuid nuovo, rete staccata; `backend/services/copie_replica.py`, `frontend/src/components/jobs/CopieDestinazione.vue`). **3.35.0 (09/12)**: stesso nome di copia su tutti i dischi della VM e «Riporta la replica a qui» (prova a vuoto, conferma `RIPORTA`, job della VM spenti dopo il ritorno). **3.36.0 (09/12)**: il job di replica è della VM (disco ritrovato anche sotto un altro pool, replica completa automatica dopo uno spostamento con la vecchia tenuta da parte, `DAPX_COMPLETA_AUTOMATICA=0` la spegne; `backend/services/replica_completa.py`, `posizione_vm.py`), provata a Domarc spostando una VM di test. **Domarc alla 3.36.0, DTS alla 3.33.0.** Resta la tappa D (job con più VM). La 3.34.0 è la tappa A di quattro sulle repliche (Riccardo, 09/12: copie sulla destinazione, job per id VM, job con più VM); le tappe B, C, D sono a livello completo e stanno in TASKS.md, sezione «2026-12-09 — Repliche». Non vista a schermo.

**3.28.5 (26/11)**: il ripristino dal pannello PBS antepone lo storage al percorso del backup (prima falliva sempre). **Domarc e DTS sono alla 3.28.5.** Le righe sotto che dicono «DTS alla 3.28.3» o «non rilasciato» sono superate.

**3.28.4 (26/11)**: un PBS che non risponde va fuori linea dopo tre giri e non viene riprovato a vuoto (a DTS il nodo DTS2-PBS aveva cambiato rete, indirizzo corretto a `192.168.17.99`); intestazioni di sicurezza; «operator» sulle prove di connessione. **Domarc è alla 3.28.4, DTS alla 3.28.3.** ProxMenux Monitor spento su DA-PX-04. Prova dal vivo delle funzioni fatta il 26/11 a Domarc (replica, snapshot, backup e ripristino PBS, snapshot VM, migrazione in copia): trovato e corretto il ripristino dal pannello PBS, che falliva sempre (`dbfab60`, su Domarc, non rilasciato: a DTS manca). Non provati replica dati e sync NAS. Piano dei rimedi in cinque tappe in TASKS.md: la prossima è la zona rossa del prodotto.

**3.28.2 (25/11)**: dopo ogni corsa riuscita si tolgono dalla destinazione gli snapshot `__replicate_*` di `pvesr` spariti dalla sorgente (su DTS-PX-04 erano 1142, bonificati a mano lo stesso giorno); Domarc e DTS sono alla 3.28.2. Da leggere la corsa delle 18:00 di DTS. Lo stesso giorno su DA-PX-OVH tolto `data/zd0` da Sanoid (riempiva il pool `data`); dettaglio in TASKS.md.

**3.28.1 (25/11)**: l'app risponde solo alle reti ammesse (`DAPX_ALLOWED_NETS`, per impostazione reti private e VPN; chi arriva da un indirizzo pubblico prende 403), `DAPX_HOST` rispettato dall'unità, `/docs` spento. Domarc e DTS sono alla 3.28.1. Su DA-PX-OVH DA-PXREPL non gira: lì la porta aperta senza login è la 8008 di ProxMenux Monitor (dettaglio in TASKS.md).

**Ritorno del 3CX di DTS (24/11, 19:33-19:44)**: la 103 «3CX-V20» è di nuovo in produzione su DTS-PX-UP, ripristinata dal backup da spenta della 9103; la 9103 è spenta su DTS-PX-04 e intatta. Job 2 spento finché non si rifà la replica; disco vecchio da parte in `ZFS/vecchio-3cx-103-disk-0-20261124`. Trappola: la conf della replica porta il bridge della destinazione, al ritorno va rimesso quello dell'originale (dettaglio in TASKS.md).

**Interfaccia in due lingue (3.28.0 del 25/11, Domarc e DTS aggiornate)**: `vue-i18n`, `frontend/src/locales/{it,en}.json` (1.596 chiavi), glossario in `docs/glossario-it-en.md`, date e numeri da `frontend/src/utils/formato.ts`, controllo delle chiavi dentro `npm run lint`. Tutte le viste del menu sono tradotte; Riccardo l'ha guardata sulla `.199` il 25/11 («visto, molto bene»); il selettore di lingua è in fondo al menu laterale, visibile a tutti dalla 3.28.0. In italiano cambiano molte etichette (glossario: «Ultima esecuzione», «Origine», «Pianificazione»). Restano: lingua sul profilo utente (zona rossa), messaggi del backend, e-mail; piano in TASKS.md, sezione «traduzione inglese della UI». Un testo nuovo va messo nei due file di lingua, mai scritto a mano nel componente.

**Trappola corrente**: il rilascio si fa solo da `main` e finisce alla
release di GitHub (`.claude/rules/rilascio.md`): l'8 settembre una versione
nata su un ramo 35 commit indietro non arrivò mai su `main`.

## 2. Stato — dal censimento, 2026-10-20

- Stato: **manutenzione**.
- Prossimo passo (25/11): lavorare gli altri rimedi della valutazione di sicurezza; leggere la corsa delle 18:00 di DTS (potatura dei `__replicate_` della 3.28.2 mai vista girare); rifare la replica 103 → 9103 del 3CX e riaccendere il job 2; accendere il syslog verso Wazuh dopo il rilascio del modulo `da-pxrepl`; traduzione: backend (P6), e-mail (P7), rilettura a schermo (P8). Elenco completo in `TASKS.md`.
