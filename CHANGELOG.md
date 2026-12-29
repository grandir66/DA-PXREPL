# Changelog

Tutte le modifiche rilevanti a questo progetto vengono documentate in questo file.
Il formato è basato su [Keep a Changelog](https://keepachangelog.com/it/1.1.0/).

## [Unreleased]

### Aggiunto

- **Avviso quando un PBS non è raggiungibile**: con la lettura dai PBS accesa, un PBS spento restava solo nei
  registri. Ora parte un avviso sui canali di notifica, al massimo uno al giorno; alla prima lettura riuscita si
  azzera, così un nuovo guasto avvisa subito (`backend/services/pbs_raccolta.py`).
- **Pagina «Anomalie»**: un elenco solo di che cosa non va nelle destinazioni delle copie e negli host collegati,
  con gravità, da quando (se si sa) e che cosa guardare. Prima bisognava aprire nodi, PBS e copie dei file uno
  per uno. Controlla host che non rispondono, pool ZFS (stato, errori, spazio), servizi Proxmox, orologio,
  storage fermi o quasi pieni, datastore PBS (spazio, riempimento previsto, garbage collection), ultimo esito di
  verifiche, sincronizzazioni e pulizie del PBS, ultima copia verso NAS e bucket. Un dato mancante o vecchio
  compare come «non letto», mai fra quelli a posto. Sola lettura; sull'host parte un solo comando, tenuto in
  memoria cinque minuti. Provata con dati finti, non su host veri (`backend/services/anomalie.py`,
  `backend/services/lettura_host.py`, `backend/routers/anomalie.py`, `frontend/src/views/Anomalie.vue`).

### Modificato

- **Pagina di accesso con la grafica comune alle applicazioni Domarc**: logo su fondo scuro, nome del prodotto, campi e pulsante uguali
  alle altre. Cambia solo l'aspetto: verifica in due passaggi, codici di recupero e primo impianto funzionano come prima.

## [3.72.0] - 2026-12-29

Correzioni a repliche, copie dei NAS, recovery e avvisi: esiti che dicevano «riuscita» quando non lo era, copie che
non restavano, repliche accese riscritte. **Conviene aggiornare**, a corse ferme. Le repliche ZFS e via PBS sono state
provate su una VM di prova; le copie dei NAS, la copia verso QNAP e il recovery PBS no.

### Da sapere prima di aggiornare

- **Le copie delle repliche ZFS restano davvero**: se un job ne chiede più di una, sulla destinazione se ne accumulano
  fino a quel numero, una per corsa, e occupano i blocchi cambiati. Prima di aggiornare conviene guardare lo spazio.
- **Una replica accesa ferma la corsa**: il job risulta fallito e avvisa finché la replica non si spegne.
- **Una replica via PBS che è stata accesa** va rifatta con «Rifai»: il giro dopo si ferma senza scrivere.
- **File non copiati**: la corsa è «con avvisi», non più «riuscita», e manda un avviso anche con «solo errori».

### Modificato

- **Documenti, commenti e prove**: tolti o resi generici nomi di clienti e di macchine e indirizzi interni; alcune
  specifiche passano nel repository privato. Il comportamento non cambia; nell'interfaccia cambiano solo gli esempi
  dentro alcuni campi.
- **Note di lavoro fuori dal repository**: `CONTEXT.md` e `TASKS.md` passano in un repository privato, perché
  questo è pubblico. Nessun effetto sulle installazioni: né il programma né `update.sh` li usano (`AGENTS.md`,
  `.gitignore`).
- **Copia file verso QNAP**: nei job nuovi la cancellazione sulla destinazione nasce spenta.

### Corretto

- **Riepilogo giornaliero, repliche via PBS**: mancavano. Con gli avvisi su «solo nel riepilogo», che è la scelta di
  partenza, una replica via PBS fallita non si vedeva in nessuna mail. Ora hanno la loro sezione.
- **Riepilogo giornaliero senza repliche ZFS**: su un impianto di soli backup o sole copie di NAS non partiva. Se il
  riepilogo non si riesce a comporre, dopo l'ultimo tentativo arriva un avviso.
- **Avvisi «solo errori»**: una corsa finita «con avvisi» (per esempio cartelle non lette) non mandava niente; ora
  avvisa come una fallita. Nel riepilogo l'oggetto dice quanti job hanno avvisi, invece di «tutto regolare».
- **Repliche ZFS, copie tenute sulla destinazione**: qualunque numero si chiedesse, ne restava una sola. La copia si
  creava sulla destinazione dopo la corsa, e la corsa seguente la distruggeva insieme a tutto ciò che è più recente
  dell'ultimo snapshot in comune. Ora si crea sull'origine prima della corsa, arriva con la replica e sull'origine si
  toglie a corsa finita. Il numero chiesto si raggiunge dopo altrettante corse; ogni copia in più occupa sulla
  destinazione i blocchi cambiati. Si tolgono solo le copie di quel job (il nome porta il suo segno) e, sulla
  destinazione, quelle col nome di prima; gli altri snapshot non si toccano. Una copia che manca dà una corsa riuscita
  «con avvisi», non più una riga nel registro del servizio.
- **Repliche ZFS, corse chiuse in sottofondo** (oltre l'ora, o collegamento perso): non lasciavano nessuna copia. Ora
  la chiusura è la stessa delle altre.
- **Replica accesa**: la corsa pianificata le riscriveva il disco. Ora, prima di scrivere, si legge quali VM usano il
  disco di destinazione: se una è accesa, o lo stato non si legge, la corsa si ferma e avvisa. «Attiva DR» spegne i job
  verso quella replica; tornano con «Ritorno all'originale» o a mano. **Da sapere**: chi teneva accesa una replica per
  prova vedrà la corsa fallire finché non la spegne.
- **Replica su un disco di un'altra VM**: la replica completa lo rinominava e poi lo distruggeva. Ora si rifiuta, sia
  creando o modificando il job sia prima della replica completa.
- **Replica via PBS accesa e poi spenta**: il giro dopo scriveva i soli blocchi cambiati all'origine e lasciava quelli
  cambiati dalla replica, un disco misto dato per riuscito. Ora, se dopo l'ultimo giro la replica è stata accesa o
  riportata a uno snapshot, il giro si ferma senza scrivere e chiede «Rifai».
- **Replica via PBS su ZFS, giro ucciso a metà**: il giro dopo buttava lo snapshot dell'ultimo stato buono e
  fotografava il disco a metà. Ora lo tiene finché un giro non riesce, e se fallisce ancora ci torna e sblocca la VM.
- **Copie dei NAS, corsa dopo un errore**: saltava le cartelle finite prima dell'errore, anche se cambiate dopo, e
  diceva «riuscita». Ora la corsa all'orario ricontrolla tutto; quella lanciata a mano salta solo le cartelle finite
  nelle ultime 6 ore e lo scrive nel registro.
- **Copie dei NAS, file non copiati**: la corsa è «con avvisi», non «riuscita». Non contano i file spariti durante la
  copia.
- **Copie dei NAS, cartella scelta che non c'è più**: la corsa è «fallita», non «riuscita» con zero file. Le altre
  cartelle del job si copiano lo stesso.
- **Copie dei NAS, copia speculare**: se l'origine è vuota (per esempio un volume non montato) sulla copia non si
  cancella niente e la corsa è «con avvisi». Con rsync ogni passo cancella al massimo 1.000 voci
  (`DAPX_NAS_MAX_CANCELLAZIONI`); le altre restano, con un avviso.
- **Copie dei NAS, due job nella stessa cartella**: creando o spostando un job si rifiuta una destinazione uguale a
  quella di un altro, o una dentro l'altra. I job già sovrapposti restano come sono.
- **Copia file verso QNAP, copia speculare con origine vuota** (per esempio un volume non montato): sulla copia non si
  cancella niente e la corsa è «con avvisi». Con rsync ogni cartella ne cancella al massimo 1.000 voci per corsa
  (`DAPX_NAS_MAX_CANCELLAZIONI`); le altre restano, con un avviso.
- **Copia file verso QNAP, cartelle diverse nella stessa destinazione**: due cartelle con lo stesso ultimo nome
  finivano insieme, e con la copia speculare si cancellavano a vicenda. Ora si rifiutano, anche fra job diversi. Un job
  già fatto così fallisce e dice quali cartelle dividere.
- **Copia file verso QNAP, sottocartella di destinazione**: veniva tolta senza dirlo. Ora si tiene, tranne per le
  origini Synology, dove si ricrea la struttura sotto la condivisa. L'anteprima mostra il percorso vero.
- **Recovery PBS, ripristino di un backup vecchio**: se `vzdump` usciva bene senza copiare niente (per esempio la VM
  era passata a un altro nodo), il job ripristinava l'ultimo backup trovato e diceva «riuscito». Il backup appena
  fatto non veniva mai riconosciuto. Ora si ripristina solo quello; se non c'è, il job fallisce prima del ripristino.
- **Replica nativa (vzdump), archivio sbagliato**: con gzip, lzo o senza compressione prendeva un archivio `.zst`
  vecchio, lo ripristinava come nuovo e poi lo cancellava dall'origine. Ora usa solo l'archivio che `vzdump` dice di
  aver creato. Senza compressione `vzdump` rifiutava il comando: ora parte.
- **Repliche dopo un riavvio**: l'esito si leggeva anche dal registro di job di altro tipo con lo stesso numero. Una
  replica poteva restare «in corso» per sempre, o risultare riuscita mentre lavorava ancora. Lo stesso per il registro
  e l'avanzamento mostrati nella pagina.
- **Repliche native e BTRFS lunghe**: dopo 8 ore (3 per BTRFS) erano date per fallite anche se ancora al lavoro,
  perché il controllo dei processi scartava la propria risposta.

## [3.71.0] - 2026-12-28

Copie dei NAS: la riga del job dice quali cartelle hanno un problema, che effetto ha e cosa fare. Per le copie
verso S3 e via SMB il controllo passa dalla condivisa. Non provato su un NAS vero.

### Modificato

- **Copie dei NAS, cartelle segnalate nella riga del job**: una frase sola («illeggibili o molto più piccole»)
  copriva casi diversi e non diceva l'effetto. Ora sotto la riga ogni cartella ha il suo caso (chiusa, copiata
  in parte con le sottocartelle chiuse, errore di lettura, molto più piccola di prima), che cosa succede alla
  copia e cosa fare, con «Ricontrolla». Registro e avvisi usano le stesse distinzioni.
- **Copie dei NAS, stato «in attesa»**: sembrava un blocco; ora «in attesa dell'orario», o «fermo» se il job
  non ha un orario o è spento.

### Corretto

- **Catalogo delle copie dei NAS**: non segnala più le cartelle chiuse che la copia esclude comunque (cestino,
  snapshot) né i file spariti durante il conto.
- **Copie verso S3 e via SMB, cartelle chiuse**: il controllo dei diritti e il catalogo provavano da SSH, ma
  queste copie leggono dalla condivisa, dove i diritti possono essere altri: segnalavano come chiuse cartelle
  che la copia leggeva. Ora si prova dalla condivisa. Un avviso già a schermo sparisce con «Ricontrolla».

## [3.70.0] - 2026-12-28

Backup PBS: ripristino dal datastore scelto, letture incomplete dette per quello che sono, controlli di
sicurezza. **Conviene aggiornare.** Niente è stato provato su nodi, PBS o NAS veri.

### Sicurezza

- **Argomenti di Backup PBS e dei job di recovery**: storage e datastore PBS ricevuti dall'elenco dei backup e
  dai job di recovery ora sono controllati. Un job già salvato con un valore non valido si ferma prima di
  contattare i nodi e dice di correggerlo da «Modifica».

### Corretto

- **Lettura dai PBS: «nessun task» e «task non letti» sono due cose diverse**
  (`backend/services/pbs_raccolta.py`). Se il PBS non dava l'elenco dei task il giro risultava riuscito con
  zero task, e un PC che salvava poteva risultare «Fermo». Ora il giro salva gli spazi e risulta incompleto
  col motivo; «Stato e ripristino» e la panoramica scrivono «Task non letti», Backup dei PC «Non so: PBS non
  letto». Se i task mancano al primo giro, quello dopo non rovescia più l'archivio sul collettore.
- **Controllo di salute** (`/api/health`): «repliche_fallite» e «fallimenti_di_fila_max» contano anche le
  repliche via PBS attive. Prima guardavano solo quelle ZFS: a Domarc una replica via PBS falliva ogni sera
  e il conto diceva 0, quindi un controllo esterno non se ne accorgeva.
- **Ripristino da Backup PBS**: usa il datastore dell'elenco mostrato. Prima prendeva sempre quello predefinito
  del PBS, anche se in pagina ne era scelto un altro. Cambiare il campo dopo il caricamento non conta finché
  non si aggiorna l'elenco (`routers/recovery_jobs.py`, `PBSInventoryPanel.vue`).
- **Storage PBS sul nodo Proxmox**, per ripristini e backup: si riusa solo se punta a quel server e a quel
  datastore. Prima bastava il nome `pbs-<datastore>`, o un indirizzo che cominciava uguale, e con più storage
  PBS se ne vedeva solo il primo. Se il nome è già di un altro PBS se ne crea uno col nome del server in coda
  (`services/pbs_service.py`).
- **Primo backup verso un PBS nuovo**: creato lo storage, il backup si fermava con «Storage name non valido».
- **Copie dei NAS, albero di un'origine LINUX che è un Synology**: le cartelle interne di DSM (`@appstore`,
  `@database`, `@docker`, `@iSCSI` e simili) alla radice di un volume sono segnate «escluso», come `@eaDir`, e non si scelgono per
  sbaglio. Cambia solo l'albero: i job esistenti copiano quello che copiavano prima.

## [3.69.0] - 2026-12-28

Copie dei NAS: un utente dedicato con diritti minimi, senza SSH.

### Aggiunto

- **Utente dedicato con diritti minimi** (Synology e QNAP): sull'endpoint la scelta «Utente senza SSH: legge
  solo dalla condivisa». Basta un utente non amministratore in sola lettura. Prova di connessione, albero,
  «Cosa c'è», controllo dei diritti e copia passano dalla condivisa (SMB); i dati attraversano questo server.

### Modificato

- **Copie NAS→NAS via SMB, cartelle che l'origine non mostra più**: la copia non le cancella, nemmeno se
  speculare, e le elenca nel resoconto. Il NAS può nasconderle a chi non le legge, e da qui una cartella
  nascosta e una tolta sono uguali. Il confronto vale sui primi due livelli; se l'origine risulta vuota non
  si cancella niente. Una cartella nascosta mai copiata prima non si può scoprire: va spento in DSM
  «Nascondi sottocartelle e file agli utenti senza autorizzazione».
- **Cartelle chiuse nelle copie via SMB**: sono un avviso col nome, come con rsync, e il resto si copia.
  Prima fermavano la corsa. Gli altri errori restano un fallimento.
- **Diritti mancanti, detti per nome**: salvando un job la domanda elenca le cartelle chiuse, l'utente, il
  NAS e il motivo (permessi propri della cartella, che non ereditano quelli della condivisa).

### Corretto

- **Copia via SMB verso un QNAP**: con destinazione `/share/DATI` cercava una condivisa di nome `share`.
- **Diritti nelle copie verso S3 e SMB**: queste copie leggono dalla share e «Leggi con sudo» non vale;
  il controllo dei diritti ne teneva conto e avrebbe detto «legge tutto».

## [3.68.0] - 2026-12-28

Copie dei NAS: si vede cosa si copia, da dove a dove.

### Aggiunto

- **«Cosa si copia» nel job di replica dati.** Aprendo «Modifica» si vede subito, cartella per cartella,
  il percorso vero sul NAS di origine e quello di arrivo. Le voci si tolgono e si aggiungono anche
  scrivendo il percorso, senza cercarlo nell'albero.

### Modificato

- **Albero delle cartelle**: si apre da solo fino alle cartelle già scelte e segna «contiene cartelle
  scelte» su quelle che ne hanno una dentro.

## [3.67.0] - 2026-12-28

Copie dei NAS: lettura con sudo sull'endpoint di origine.

### Aggiunto

- **«Leggi con sudo» sull'endpoint di origine.** Si entra con l'utente di backup e solo la lettura passa
  da sudo: si copiano anche le cartelle con permessi propri, senza registrare root. Vale per la copia
  NAS→NAS, il catalogo, i diritti e «Cosa c'è»; non per S3 e SMB. La password va solo nello stdin;
  se sudo rifiuta, la copia fallisce dicendolo. Visibile su job ed endpoint.

## [3.66.0] - 2026-12-28

Copie dei NAS: si vede cosa c'è, cosa si copia e quali diritti bloccano; difetti delle repliche dati visti in un'installazione il 28/12.

**Da sapere prima di aggiornare**
- Dopo l'aggiornamento conviene rifare il catalogo du dei job NAS: solo il catalogo nuovo sa dire quali cartelle l'utente dell'origine non legge.
- Un giro con cartelle illeggibili nel catalogo finisce «avviso» e non più «riuscito»: possono arrivare avvisi nuovi.

### Aggiunto

- **Copie dei NAS: diritti di lettura prima di salvare.** Al passo 2 del job «Controlla i diritti»
  elenca le cartelle che l'utente dell'origine non legge (tre livelli) e, a richiesta, chi può
  entrarci (sudo dell'utente, sola lettura). Il controllo parte anche al salvataggio e nella verifica
  preliminare; se non riesce lo dice, non vale come «tutto leggibile».
- **«Cosa c'è» su ogni endpoint:** tutte le cartelle del NAS, quali sono copiate, da quale job e con
  che utente, quali restano fuori e quali sono chiuse; da lì si crea il job.
- **L'origine di un job si cambia dall'interfaccia.** Rifiutato a job in corso, e verso un altro NAS
  se la copia speculare è accesa (cancellerebbe i dati già copiati).
- **L'utente con cui si legge è visibile** su ogni job e su ogni endpoint, in evidenza se è root.

### Corretto
- Repliche dati (difetti visti in un'installazione il 28/12): un job con origine LINUX e `base_path` aperto mostra di nuovo le cartelle che copia (lo sfoglia partiva dalla radice del NAS) e il selettore le elenca per nome; la pianificazione mostrata e modificata viene dal cron quando `schedule_config` manca o dice altro (prima il modale rimetteva nel cron l'orario vecchio); il catalogo `du` segna le cartelle illeggibili per l'utente dell'origine o crollate rispetto al catalogo prima, lo dice in elenco, e il giro con cartelle illeggibili finisce «avviso». Prove in `backend/tests/test_difetti_2026_12_28.py`.

## [3.65.0] - 2026-12-28

Quarta parte della revisione di fine anno, sezione per sezione: chi cancella guarda prima che cosa cancella, un esito «riuscito» è dimostrato, e gli avvisi che non partivano ora partono.

**Da sapere prima di aggiornare**
- Possono arrivare avvisi nuovi: job di backup PBS che fallivano in silenzio, cartelle non lette nelle repliche dati, vecchie corse «partial» delle applicazioni.
- **Copia di una VM (Migrazioni)**: le copie già esistenti non hanno il segno del job. La prima volta il job va avviato a mano e confermato; a orario si rifiuta.
- **Backup host**: per i job esistenti la conservazione non toglie niente finché non la si conferma in pagina («Da confermare»). Sostituisce l'avvertenza della 3.64.0.
- L'aggiornamento verso questa versione usa ancora il controllo vecchio: le corse aperte vanno guardate a mano prima.

### Aggiunte
- Replica via PBS: «Modifica gruppo» cambia insieme nome, orario, stato, notifiche, modo del backup e copie da tenere delle repliche di un gruppo; i campi con valori diversi restano com'erano se non si toccano. Copie da tenere sul PBS impostabili per job (prima fisse a 3).
- Repliche VM: «Annulla ritorno» chiude un ritorno all'originale aperto o non riuscito e rimette i job com'erano, senza toccare VM né dischi. Con la replica accesa i job restano spenti, perché una corsa le riporterebbe il disco indietro (`POST /api/vms/node/{id}/vm/{vmid}/ritorno/annulla`).
- Backup dei PC: per ogni PC l'ultimo backup arrivato sul PBS e se è fermo, distinguendo «mai arrivato» da «PBS non letto»; soglia e conservazione voluta impostabili, confrontate col prune del PBS senza cancellare niente.
- Backup applicazioni: avviso, una volta per episodio, quando un backup atteso non arriva, un agente è spento o FallBCK non risponde. I job si modificano e si sospendono.
- Backup host: i job si modificano e si sospendono; pagina, registro e avvisi dicono se la copia sta solo sul nodo; spiegazione di come si recupera un archivio.
- Migrazioni: job modificabili, MAC nuovi a scelta, avviso se sul nodo manca il bridge.
- Sanoid / Syncoid → «Controllo degli snapshot»: in sola lettura, elenca per VM le anomalie tra Sanoid e gli snapshot di Proxmox.
- Impostazioni → Accessi: registro di chi è entrato e di chi ci ha provato (solo amministratori, sola lettura).

### Modifiche
- Copia di una VM: sostituisce solo la copia fatta dallo stesso job, riconosciuta da un segno nelle note, e solo se è spenta. Prima cancellava qualunque VM con quell'id.
- `update.sh` e la pagina Aggiornamenti elencano repliche e backup in corso e si fermano, anche quando non riescono a saperlo; per procedere c'è `--anche-con-corse-aperte` o «Aggiorna lo stesso». Prima li troncavano.
- Snapshot: uno snapshot Proxmox non si elimina più dal solo disco ZFS, e un rollback ZFS che lo cancellerebbe si ferma.
- Clone da snapshot ZFS: uuid nuovo, rete staccata e nome scelto; il MAC resta quello dell'originale.
- Job di backup PBS: riuscito solo se `vzdump` dichiara finita quella VM; segue la VM sui nodi censiti e distingue «VM non trovata» da «cluster non letto».
- Backup PBS: i backup di file di PC e server (`host/…`) hanno un elenco proprio e non si ripristinano come VM. Tolta `DELETE /api/backup-jobs/{id}/backups/{backup_id}`, mai funzionante.
- Cluster: senza copia della configurazione riuscita, nodi e riferimenti non si toccano.
- Elenco delle repliche: una replica riuscita che non gira più dice «ferma da N giorni». Schede di rete su reti diverse che nella replica finiscono sulla stessa: avviso.
- Migrazioni: colore lilla con un segno, distinto da quello degli avvisi.

### Correzioni
- «database is locked»: la raccolta dai PBS teneva bloccato il database mentre aspettava ssh e posta. Le repliche dati riprovano a scrivere l'esito, il job non resta «in corso» e l'avviso parte comunque; nell'avviso i percorsi delle cartelle non lette.
- Replica via PBS: dopo un giro interrotto a metà il successivo riscrive tutti i blocchi in sospeso (prima potevano restarne di vecchi in una replica data per buona); rifare il primo giro non cancella più una replica accesa; un solo giro per volta sulla stessa replica.
- Job di backup PBS: gli avvisi di fallimento non partivano mai.
- Backup host cifrato: un errore di `tar` risultava un backup riuscito. Ora fallisce, l'archivio incompleto si scarta e i vecchi restano. Un nodo che non risponde non risulta più «nessun backup»; niente più doppi avvisi.
- «Sposta» (Migrazioni): usa il nome del nodo nel cluster; prima passava `root@indirizzo`.
- Sanoid: `sanoid.conf` si riscrive solo se è stato letto, con copia di prima; una lettura fallita faceva perdere le regole delle altre VM. Conservazione a zero rifiutata.
- Job Snapshot VM: con la pulizia fallita o un nodo irraggiungibile risulta «parziale», non riuscito.
- Registrazione di una replica: ogni disco va sullo storage del suo job; prima un disco EFI su uno storage diverso restava col nome di quello d'origine.
- Ripristino dalla pagina VM: il nome scelto arriva al nodo; prima veniva ignorato senza dirlo.
- Cluster: «Togli» da HA funziona; errori di HA e dati non letti si vedono.
- Job rimasti «in corso» dopo un riavvio del servizio: migrazioni, repliche dati e repliche via PBS risultano fallite e si possono rilanciare.
- Ripristino da S3: il file temporaneo con le chiavi si toglie sempre.
- Backup dei PC: «Rifai pacchetto» toglie il gettone anche a un PC in attesa, che altrimenti restava bloccato.
- Backup applicazioni: comandi per provare il ripristino PostgreSQL in un database nuovo, e avvertimento su quelli che sovrascrivono.
- Impostazioni dava errore a chi non è amministratore.

## [3.64.0] - 2026-12-27

Terza parte della revisione di fine anno: la conservazione dei backup host lavora davvero, un avviso non arrivato si ripete, i comandi lunghi non fermano le pagine.

**Da sapere prima di aggiornare**: la conservazione dei backup host finora non vedeva gli archivi col nome del nodo e non li toglieva. Alla prima corsa dopo l'aggiornamento restano solo gli ultimi N previsti dal job («Mantieni ultimi»): se ne servono di più, il numero va alzato prima.

### Correzioni
- Backup della configurazione degli host: elenco e conservazione cercavano `proxmox-*`, mentre gli archivi si chiamano `<nodo>-pve-config-…`; sui nodi si accumulavano tutti. Ora si contano a parte PVE e PBS, e in una cartella condivisa ogni nodo vede e toglie solo i suoi. Un archivio che non si riesce a togliere si legge nel messaggio del job (`backend/services/host_backup_service.py`).
- Backup host con destinazione fuori da `/var/backups` (per esempio un NAS): gli archivi vecchi non si potevano cancellare, né dal job né a mano. Ora sì, solo se stanno nella cartella del job e hanno il nome di un nostro archivio.
- Avvisi: «mandato» vuol dire che almeno un canale l'ha preso. Con la posta giù gli avvisi (repliche in ritardo, UUID duplicati, VM spostate, avvio delle repliche, controllo bloccato, PBS, FallBCK) si segnavano come mandati e tacevano per un giorno; ora si riprovano al controllo successivo.
- «La replica sta ancora girando?»: si confrontano i nomi interi. Prima il disco 1 si confondeva col 10, e la copia della stessa sorgente verso un altro nodo faceva sembrare in corso una replica fallita.
- Un comando ssh che scrive più di 2 MB non finiva mai: l'uscita ora si legge mentre il comando lavora.

### Ottimizzazioni
- Repliche, vzdump, ripristini e migrazioni girano in un gruppo di thread loro: prima occupavano per ore quelli delle pagine e dei controlli.
- Durante l'aggiornamento dall'interfaccia l'applicazione continua a rispondere e lo scheduler a lavorare.

## [3.63.0] - 2026-12-26

Seconda parte della revisione di fine anno: una replica è riuscita se la copia è arrivata, e il ripristino dalla pagina VM guarda dove scrive.

### Modifiche
- Esito di una replica seguita in sottofondo (ssh caduto, tempo massimo superato, servizio riavviato): si legge se lo snapshot di quella corsa è arrivato a destinazione, confrontando il guid sui due nodi. Prima bastava che il dataset esistesse, quindi una corsa interrotta a metà risultava «Riuscita» (`backend/services/prova_replica.py`).
- Se un nodo non risponde l'esito non si deduce: la corsa resta aperta e si riprova, e dopo 12 ore si chiude come fallita con il motivo. Prima «non risponde» valeva «ha finito».
- Replica completa con la copia vecchia messa da parte: la vecchia si toglie solo dopo aver letto sui nodi che la nuova è arrivata. Se non si riesce a sapere, non si tocca nessuna delle due e il job lo dice.
- Una corsa in attesa del suo turno non viene più chiusa dal controllo periodico.
- Una replica chiusa in sottofondo come fallita manda l'avviso come le altre.
- Ripristino dalla pagina VM: legge com'è l'id di arrivo. Se è di un'altra macchina rifiuta; se è della macchina del backup chiede conferma nominandola, e solo a macchina spenta. L'esito va nel registro dei job (`POST /api/vms/node/{id}/vm/{vmid}/restore`).

### Correzioni
- Ripristino di una VM con «avvia dopo il ripristino»: `qmrestore` non ha l'opzione `--start` e si fermava senza ripristinare. Ora la VM si avvia dopo, con `qm start`; se non parte, il ripristino resta riuscito e lo si dice.
- Ripristino di un container dalla pagina VM: usava il comando delle VM e falliva sempre. Il tipo ora si legge dal backup.
- Una replica completa durata più del tempo massimo dell'ssh ripartiva da capo a ogni corsa.

## [3.62.0] - 2026-12-26

Revisione di fine anno: le operazioni che toccano i dischi leggono prima com'è la macchina, e un «non lo so» le ferma.

### Modifiche
- Ripristino da un backup PBS sopra un VMID occupato: la macchina che c'è non viene più eliminata prima. Si scrive sopra con `--force` solo se è spenta, è dello stesso tipo e il backup si legge; prima, se il ripristino falliva, non restava niente (`backend/services/pbs_service.py`). Dal pannello PBS, se l'id è occupato, la conferma dice quale macchina si sovrascrive e su quale nodo.
- Job di recovery (backup + restore): scrive sopra solo alla copia che ha creato lui. Alla prima corsa, o dopo aver cambiato la destinazione, un id occupato ferma il job con il motivo.
- Rollback ZFS (pagina VM, pagina Snapshot, copie di un job): parte solo se la macchina che usa il disco è spenta, riconosciuta dalla configurazione del nodo e non dal numero nel nome del disco. Se lo snapshot manca su un disco non se ne tocca nessuno; un disco che fallisce è un errore e non più «Rollback eseguito» (`backend/services/stato_ospite.py`).
- Rimozione di un nodo dal cluster: se le macchine del nodo o il suo stato non si leggono, il nodo non si toglie. La lettura non passa più da `jq`, che su un nodo può mancare e faceva risultare il nodo vuoto.

### Correzioni
- Elenco dei dischi ZFS di una VM: la VM 100 comprendeva anche i dischi della 1000, 1001… se stavano nello stesso pool. Riguardava snapshot, clone, rollback ed eliminazione degli snapshot.
- Job di recovery: non arrivava in fondo, mancavano degli import (`backend/services/recovery_job_execution.py`).
- Replica file con `rsync`: gli avanzamenti riempivano il tubo di uscita e la copia restava «in corso» per sempre. Ora si leggono mentre arrivano, e se `rsync` tace per due ore viene fermato (`DAPX_RSYNC_SILENZIO_S`).
- Job di replica: dataset e opzioni aggiuntive di `syncoid` si controllano quando il job si salva, con la frase che dice cosa non va, non alla prima corsa.

## [3.61.2] - 2026-12-25

### Correzioni
- Avviso «UUID SMBIOS duplicati»: le repliche fatte da Veeam Backup for Proxmox (riconosciute dalle sezioni `[VeeamRP-…]` nella configurazione) non contano più come doppioni. Veeam copia di proposito l'identità della sorgente nella sua replica spenta, e il `qm set` suggerito l'avrebbe rifatto Veeam al giro dopo (Domarc, 25/12: VM 108 «app-1-rp-veeam» su pve-dr con l'uuid della VM 423 «app-1»). Se lo stesso uuid lo porta anche un'altra VM vera, l'avviso resta (`backend/services/uuid_duplicati.py`, `backend/services/scheduler.py`).

## [3.61.1] - 2026-12-21

### Correzioni
- Elenco delle repliche: con più etichette sulla stessa riga («in coda per replica completa», «la replica non parte», «dischi non copiati») la tabella usciva dallo schermo anche a 1920 e il menu «⋯», dove sta «Aggiungi i dischi mancanti», finiva fuori. La colonna «Stato» ora va a capo (`frontend/src/components/jobs/JobsList.vue`).

## [3.61.0] - 2026-12-21

### Aggiunte
- Controllo «la replica si accende?»: per ogni replica registrata si chiede a Proxmox se accetterebbe l'avvio (`qm showcmd`, sola lettura), quali dischi della VM nessun job copia e dove la configurazione della replica si è scostata dall'originale. Etichette nell'elenco dei job e avviso ogni 6 ore: una replica che non parte si ripete ogni giorno, il resto si dice una volta finché non cambia (`backend/services/avvio_repliche.py`, `GET /api/sync-jobs/avvio/repliche`, `frontend/src/components/jobs/JobsList.vue`). I container non sono verificabili così e lo si dice.
- «Aggiungi i dischi mancanti» nel menu della riga: crea i job per i dischi scoperti con le impostazioni degli altri dischi della VM (`POST /api/sync-jobs/vm-group/{id}/aggiungi-dischi`). Un volume già presente sulla destinazione, copiato a mano, si mette da parte e si ricopia da solo alla prima corsa, senza toccare gli altri dischi.

### Correzioni
- Replica di VM UEFI: i dischi EFI e TPM entrano fra quelli replicati. Prima il `.conf` della replica li citava ma nessun job li copiava, e la replica non poteva partire pur risultando riuscita (`backend/services/proxmox_service.py`). Un disco EFI o TPM che non sta su ZFS resta fuori.

## [3.60.2] - 2026-12-20

### Correzioni
- Replica via PBS: il giro segue la VM. Se la VM è passata su un altro nodo censito, il backup parte da lì e il job si aggiorna; se è uscita dal cluster o è su un nodo non censito, il giro fallisce con una frase chiara. Prima `vzdump` lanciato sul nodo vecchio non faceva niente ed usciva 0, il giro ripiegava sull'ultimo backup del PBS e risultava «riuscito, 0 blocchi»: a Domarc il 20/12 le VM 334, 533 e 110 erano ferme da uno o due giorni senza un avviso (Riccardo aveva spostato VM fra gli host).
- Replica via PBS: un giro è riuscito solo se l'output di `vzdump` contiene «Finished Backup of VM N» e lo snapshot creato; niente più ripiego sull'ultimo backup trovato.
- Replica via PBS, prova a vuoto: dice dove sta la VM nel cluster e controlla il nodo dove sta davvero.

## [3.60.1] - 2026-12-14

### Correzioni
- Dashboard: il colore del giorno lo decide l'ultima corsa conclusa, non la peggiore (Riccardo, 14/12: con una replica via PBS ogni poche ore un solo errore teneva rosso tutto il giorno anche dopo giri riusciti). Gli errori precedenti restano nel titolo della casella. Vale per tutti i tipi di job.
- Replica via PBS: all'avvio del servizio i giri rimasti «started» (servizio riavviato o aggiornato a metà giro) diventano «failed» con «giro interrotto da un riavvio del servizio», e il job torna fermo. Prima restavano aperti per sempre e la dashboard li mostrava come corse mai concluse (`chiudi_giri_appesi`, `backend/main.py`).

## [3.60.0] - 2026-12-14

### Aggiunte
- Replica via PBS: come origine si può scegliere «Tutto il cluster» oltre a «Un nodo» (Riccardo, 14/12: «dovrebbe essere possibile selezionare anche il cluster, non solo l'host»). L'elenco mostra le VM di tutti i nodi del cluster con il nodo dove stanno, letto con una sola chiamata a `/cluster/resources`; ogni job tiene il nodo della sua VM. Una VM su un nodo non registrato in DA-PXREPL si vede ma non si sceglie (rotta `GET /api/replica-pbs/vm-cluster`, `VMScelta.source_node_id`, `ReplicaPbsWizard.vue`).

## [3.59.0] - 2026-12-14

### Modifiche
- Menu in cinque famiglie di job al posto di «Repliche & Backup»: Repliche VM, Repliche dati, Backup, Migrazioni, Snapshot (Riccardo, 14/12: «distinguiamo per colore le repliche dai backup e dalle migrazioni»). Ogni tipo di job ha un'icona sua e ogni famiglia un colore, distinti anche per luminanza: repliche ciano, backup chiaro con segno navy, migrazioni giallo, snapshot grigio (`frontend/src/utils/tipiJob.ts`, `frontend/src/components/ui/IconaJob.vue`, `frontend/src/layouts/MainLayout.vue`). Le stesse icone sono nei gruppi della dashboard. È la base per un elenco unico dei job.
- Backup delle applicazioni (FallBCK, alpha) è una pagina a sé, `/backup-applicazioni`, sotto Backup, e non più una scheda di Backup PBS (Riccardo, 14/12: «non deve essere dentro ai backup pbs standard»); il vecchio indirizzo della scheda porta alla pagina nuova (`frontend/src/views/BackupApplicazioni.vue`, `frontend/src/views/PBSBackup.vue`).

## [3.58.4] - 2026-12-13

### Correzioni
- Replica via PBS: se il servizio si riavviava a metà del primo giro (a Domarc il 13/12, durante gli aggiornamenti), sulla destinazione restava una VM col solo `lock: create` e da lì ogni giro falliva con «la VM esiste già e non è di questo job». Ora prima del ripristino il prodotto lascia un segno sul nodo (`/var/lib/dapx-replica-pbs/job-<id>/ripristino`) e un suo ripristino interrotto si toglie e si rifà; la «Prova a vuoto» lo dice. Il riconoscimento della replica è più severo: `job=<id>` esatto (prima `job=1` valeva anche per `job=12`) e stessa VM di origine (`backend/services/replica_pbs/`).

## [3.58.3] - 2026-12-13

### Correzioni
- FallBCK (alpha): i job di database creati dalla scheda «Applicazioni» con host locale ricevono un gruppo PBS col nome della macchina (`db-<motore>-<agente>`). Prima FallBCK li chiamava `db-<motore>-localhost`, e due server diversi finivano nello stesso gruppo su PBS, con la conservazione contata insieme (successo a Domarc fra .41 e .42) (`backend/services/fallbck.py`, `gruppo_pbs`).

## [3.58.2] - 2026-12-13

### Correzioni
- Dashboard: la replica via PBS nuova (3.54.0) non c'era. I suoi job e le sue corse (`job_type="replica_pbs"`) non entravano nel riquadro dei 14 giorni, e nella tabella delle VM una VM coperta solo da lei risultava senza replica. Ora ha un gruppo suo, «Replica via PBS», con «Apri» verso la sua pagina, e conta come replica (`backend/services/esiti_recenti.py`, `frontend/src/views/Dashboard.vue`).

## [3.58.1] - 2026-12-13

### Modifiche
- Menu laterale: «Sanoid / Syncoid» passa da «Repliche & Backup» a «Sistema», sotto «Impostazioni», perché è la configurazione dei nodi e non un tipo di job (Riccardo, 13/12); icona propria, prima era la stessa di «Aggiornamenti» (`frontend/src/layouts/MainLayout.vue`).
- Repliche, menu «Nuovo job»: «Replica via PBS» creava ancora il tipo vecchio (backup e ripristino completo a ogni giro) con lo stesso nome della replica PBS nuova, che dalla 3.54.0 ha una pagina sua. Ora la voce porta a quella pagina, sotto «In altre pagine» insieme a «Backup verso PBS»; il tipo vecchio si chiama «Ripristino completo via PBS» ovunque (scheda, finestra del job, dashboard) e la sua scheda compare solo se ci sono job di quel tipo (`frontend/src/views/Replication.vue`, `frontend/src/components/jobs/JobModal.vue`, locali).

### Correzioni
- `update_db_schema.py` lanciato da `update.sh` falliva con `NameError: cifra_segreti_in_chiaro` e annullava la migrazione (la rifaceva poi `main.py` all'avvio): il blocco `if __name__` stava prima della funzione, ora è in fondo. Visto aggiornando un'installazione alla 3.58.0 (`backend/update_db_schema.py`).

## [3.58.0] - 2026-12-13

### Aggiunte
- Pannello DA-PXREPL nella UI di Proxmox (Riccardo, 13/12: «Collegamento e poi VM»): voce «DA-PXREPL» nel menu di ogni VM e CT con i job che la coprono (replica ZFS, replica via PBS, backup PBS, snapshot; come sorgente o come copia), ultima corsa, esito, prossima corsa e «Avvia ora». Il browser parla solo con un servizio sul nodo Proxmox (`pve_ui/pannello_server.py`, porta 8009) che verifica il ticket di Proxmox e i permessi sulla VM (VM.Audit per vedere, VM.Backup per avviare), poi chiama le rotte nuove `/api/pannello-pve/*` con una chiave di servizio: il ticket non esce dal nodo (`backend/routers/pannello_pve.py`, `backend/services/pannello_pve.py`).
- La chiave del pannello: nasce spenta, la crea, rifà o revoca un admin da Impostazioni → Generale → «Pannello nella UI di Proxmox», si salva solo come impronta e si vede una volta; apre solo i job di una VM e il loro avvio, agisce a nome dell'admin che l'ha creata e smette di valere se quell'admin non lo è più. Login, 2FA e ruoli non cambiano (`frontend/src/views/settings/PannelloProxmox.vue`).
- Voce «DA-PXREPL» nel menu Datacenter della UI di Proxmox, che apre l'app in una scheda a parte col suo accesso; si installa nodo per nodo con `pve_ui/installa-ui.sh attiva <url>` e un hook di apt la rimette dopo gli aggiornamenti di pve-manager. È fuori dall'app: non serve un rilascio (`pve_ui/`).
- Disegno della replica di VM senza ZFS, su qualunque storage, in due strade: via PBS confrontando gli indici dei backup, oppure con un motore proprio sulle dirty bitmap di QEMU; serve ai clienti con LVM-thin, directory, NFS o Ceph, che oggi restano senza replica ([docs/replica-senza-zfs.md](docs/replica-senza-zfs.md)).
- Applicatore di prova: comando `verifica-disco`, che rilegge tutto il disco della replica e lo confronta con l'indice del backup; la prova in laboratorio (pve-4 → pve-dr) ha dato una replica identica allo snapshot nuovo (`scripts/prove/replica-pbs/PROVA.md`).
- Prova della strada via PBS, fuori dal prodotto: applicatore che scrive sul disco della replica solo i blocchi cambiati fra due snapshot, a vuoto di serie, e procedura di laboratorio (`scripts/prove/replica-pbs/`).

### Correzioni
- Replica via PBS: nell'elenco il gruppo e il dettaglio dell'ultimo giro finivano attaccati al nome invece che sotto (la classe `d-block` non esiste nel CSS del progetto) (`frontend/src/views/ReplicaPBS.vue`).


## [3.57.0] - 2026-12-13

### Aggiunte
- Backup dei PC anche per Linux (Intel/AMD e ARM) e macOS (Apple silicon e Intel), oltre a Windows (Riccardo, 13/12). «Scarica versione» prende anche gli archivi del servizio `salvanza-service-…` del rilascio, controllati con `SHA256SUMS.txt`; «Nuovo PC» chiede il sistema. Il pacchetto Linux/macOS è un `.tar.gz` con l'archivio, le impostazioni, la chiave e `installa.sh` (`sudo sh installa.sh`): installa il servizio, mette la chiave nella cartella delle impostazioni di Salvanza, applica le impostazioni con `salvanza-svc -apply-settings` e riavvia il servizio. Su quei sistemi salva `/home` e `/root` (Linux) o `/Users` (macOS); niente app, si controlla con `sudo salvanza-cli tui`. Non ancora provato su un computer Linux o Mac vero.

## [3.56.0] - 2026-12-13

### Aggiunte
- FallBCK, backup delle applicazioni verso PBS (**alpha**, spenta di serie): scheda «Applicazioni (alpha)» in Backup PBS con agenti, job, corse ed esiti, «Esegui ora», nuovo job (SQL Server, PostgreSQL, MySQL, host Docker), gettone d'uso singolo per registrare un agente e dettaglio della corsa con i comandi di ripristino. FallBCK resta un programma esterno (AGPL) comandato dalla sua API: il prodotto non ne copia codice (`backend/services/fallbck.py`, `backend/routers/fallbck.py`, `frontend/src/components/pbs/PBSFallbck.vue`).
- Job SQL Server creati dal prodotto sempre `copy_only`, così i piani di manutenzione già presenti sul server restano la catena di backup buona.
- Avvisi sulle corse di FallBCK non riuscite, una volta per corsa, sui canali di notifica del prodotto; all'accensione lo storico si segna senza avvisare (`services/scheduler.py`, `_check_fallbck`).
- Impostazioni: indirizzo dell'API, indirizzo per gli agenti (proxy TLS), chiave API cifrata nel database e mai restituita, certificato della CA del proxy scaricabile per gli agenti (`GET /api/fallbck/ca`).

## [3.55.1] - 2026-12-13

### Correzioni
- Replica via PBS, trovato nella prima prova vera a Domarc: il namespace sul PBS non si creava perché `proxmox-backup-debug` va in panico stampando la tabella (ora chiede l'uscita JSON, anche nella potatura); il secondo giro non trovava il disco montato perché `proxmox-backup-client map` scrive «mapped on /dev/loopN» su stderr, e lo lasciava montato (ora legge le due uscite e smonta sempre); dopo un rollback ZFS si toglie anche lo snapshot (`backend/services/replica_pbs/`).

## [3.55.0] - 2026-12-13

### Modifiche
- «Backup dei PC» è una pagina a sé (`/backup-pc`, `frontend/src/views/BackupPC.vue`) e non più una scheda di Backup PBS (Riccardo, 13/12: «senza riferimenti al resto di PBS»).

## [3.54.0] - 2026-12-13

### Aggiunte
- Replica via PBS, senza ZFS (menu «Repliche e backup» → «Replica via PBS»): wizard in quattro passi (origine con più VM, destinazione e PBS, mappatura di id, nome, storage per disco e bridge/VLAN per scheda, tempi e notifiche), un job per VM con lo stesso gruppo. Ogni giro fa un vzdump nel namespace `dapx-replica` del PBS (tiene le ultime 3 copie), opzionalmente un pull su un PBS vicino alla destinazione, e sulla destinazione scrive solo i blocchi cambiati confrontando gli indici `.fidx`; il primo giro ripristina la VM con `qmrestore`. Storage di destinazione: ZFS (snapshot prima del giro e rollback se fallisce), LVM, LVM-thin, directory, NFS, CIFS in formato raw; Ceph e LXC esclusi. Su storage non ZFS un giro interrotto lascia la replica bloccata (`lock: backup`) finché un giro non riesce. Esiti per la strada standard (`job_type="recovery"`: mail, riepilogo, riga syslog). Rotte `/api/replica-pbs`, tabella `replica_pbs_jobs`, `backend/services/replica_pbs/`, `frontend/src/views/ReplicaPBS.vue`, `frontend/src/components/replica-pbs/ReplicaPbsWizard.vue`.

## [3.53.1] - 2026-12-13

### Correzioni
- La 3.53.0 non partiva: nel suo commit era finita l'importazione di `routers/replica_pbs`, lavoro non ancora committato di un'altra sessione. Tolta la riga; la replica via PBS arriverà col suo rilascio.

## [3.53.0] - 2026-12-13

### Aggiunte
- Client Salvanza: «Nuovo PC» e «Rifai pacchetto» danno un link di installazione (con QR) da aprire nel browser del PC, senza accesso, invece di uno zip da portare a mano (Riccardo, 13/12: «così non devo copiare, incollare… impazzire»). Il link vale una volta e per 24 ore, si salva solo la sua impronta (tabella `salvanza_link`), e il gettone sul PBS nasce solo al download; link sbagliati, scaduti o già usati danno 404 e finiscono nel registro. La gestione resta solo per gli amministratori (`backend/routers/client_salvanza.py`, rotta pubblica `GET /api/client-salvanza/i/{codice}`).

## [3.52.1] - 2026-12-13

### Aggiunte
- Voce «Backup dei PC» nel menu a sinistra, che apre la scheda «Client» di Backup PBS: nascosta come scheda non la trovava nessuno (Riccardo, 13/12: «indispensabile») (`frontend/src/layouts/MainLayout.vue`).

## [3.52.0] - 2026-12-13

### Modifiche
- Client Salvanza: un'installazione di DA-PXREPL è di un cliente solo, con un PBS (Riccardo, 13/12), quindi la scheda «Client» ha una sola configurazione invece di un elenco di clienti: nodo PBS, datastore, namespace (di serie `pc`, senza prefisso `clienti/`), utente `<namespace>@pbs` e una chiave di cifratura; una seconda configurazione è rifiutata. I PC restano come prima: gettone per PC, pacchetto, revoca (`backend/services/client_salvanza/`, `backend/routers/client_salvanza.py`, `frontend/src/components/pbs/PBSClientSalvanza.vue`).

## [3.51.1] - 2026-12-13

### Correzioni
- «Nuovo PC» dei client Salvanza non creava il gettone: sul PBS `proxmox-backup-manager user generate-token` non accetta `--output-format` e stampa «Result: {…}» su più righe; ora si legge così (`backend/services/client_salvanza/pbs.py`). Visto alla prima prova a Domarc, provato sul pbs-1 con un PC di sonda: gettone, permesso e revoca.

## [3.51.0] - 2026-12-13

### Aggiunte
- Client Salvanza per PBS preparati da DA-PXREPL: nuova scheda «Client» in Backup PBS. Un amministratore sceglie la versione di Salvanza, che DA-PXREPL scarica dal rilascio di GitHub (o riceve a mano) e confronta con `SHA256SUMS.txt`; per ogni cliente crea sul PBS il namespace `clienti/<codice>`, l'utente e il permesso di solo backup, e una chiave di cifratura tenuta cifrata (da copiare in domarc.kdbx); per ogni PC crea un gettone suo e consegna uno zip con installer, impostazioni, chiave e `installa.cmd`, così l'installazione sul PC è un doppio clic. Revoca e «Rifai pacchetto» tolgono il gettone dal PBS. Serve a semplificare l'installazione dei client Windows (Riccardo, 13/12) ([spec](docs/superpowers/specs/2026-12-13-client-salvanza-design.md); `backend/services/client_salvanza/`, `backend/routers/client_salvanza.py`, `frontend/src/components/pbs/PBSClientSalvanza.vue`).
- Tabelle `salvanza_clienti` e `salvanza_pc`, create all'avvio. Il segreto del gettone non si salva mai: vive il tempo di comporre lo zip.

## [3.50.1] - 2026-12-12

### Sicurezza
Riccardo, 12/12: quarta revisione, sulla 3.50.0; quattro rilievi verificati nel codice e corretti.
- **Pulizia del cluster**: «Pulisci riferimenti» cancella `/etc/pve/nodes/<nome>` su tutti i membri, e si poteva chiedere anche per un nodo che del cluster faceva ancora parte. Ora si rifiuta se il nodo è fra i membri, e non si esegue se l'elenco dei membri non si legge (`backend/routers/ha.py`).
- **Archivio della copia di una VM**: il backup si scrive in una cartella creata per quella corsa (`dapx-migr-…`, solo di root) e non più direttamente in `/var/lib/vz/dump`, `/var/tmp` o `/tmp`, dove «l'archivio più recente» poteva non essere quello della corsa; il nome trovato deve avere la forma di un archivio di vzdump ed essere un file vero prima di entrare in un comando (`backend/services/migration_service.py`).

### Corretto
- **Copia di una VM con sovrascrittura**: la VM di destinazione si cancellava prima del backup; se il backup o il trasferimento non riuscivano, la destinazione restava senza VM. Ora si cancella solo quando la copia nuova è già sulla destinazione, subito prima del ripristino (`backend/services/migration_service.py`).
- **Sorgente e destinazione uguali**: il backend accettava lo stesso nodo come sorgente e destinazione (l'interfaccia no); con lo stesso id e la sovrascrittura accesa la copia avrebbe cancellato la VM sorgente. Ora la rotta rifiuta lo stesso nodo e l'esecuzione si ferma se nodo e id coincidono (`backend/routers/migration_jobs.py`).
- Prove in `backend/tests/test_sicurezza_6_2026_12_12.py`.

## [3.50.0] - 2026-12-11

### Sicurezza
Riccardo, 11/12: terza revisione, fatta sulla 3.49.0; undici rilievi verificati nel codice, nove corretti qui.
- **Comandi da HA e Cluster**: nomi dei gruppi HA, stati, tipo di risorsa, nodi del gruppo, nome del nodo da togliere o da ripulire e collegamenti del cluster entravano nei comandi sul nodo così com'erano, da rotte per «operator». Ora passano tutti da un controllo di forma (`backend/services/ha_service.py`, `backend/services/cluster_service.py`, `backend/services/argomenti_sicuri.py`).
- **Comandi dai job di migrazione**: tipo di VM, suffisso del nome e configurazione hardware finivano in `qm set` / `pct set` e in `ls`. Si accettano solo `qemu`/`lxc`, un suffisso semplice e una configurazione hardware con chiavi e valori senza spazi né metacaratteri; il controllo c'è alla rotta e di nuovo all'esecuzione, per i job già salvati. **Un job esistente con valori fuori forma si ferma con «Configurazione hardware non valida»** (`backend/routers/migration_jobs.py`, `backend/services/migration_service.py`).
- **2FA di Proxmox, seconda parte**: con la 2FA su Proxmox e il solo obbligo di configurare quella del prodotto, bastava la password per registrare un proprio autenticatore. Ora serve un autenticatore del prodotto già attivo (`backend/routers/auth.py`).
- **Obbligo generale della 2FA**: accenderlo chiude le sessioni di chi è obbligato e non ha ancora l'autenticatore (compreso chi lo accende, se è nel caso) (`backend/routers/due_fattori.py`).
- **Endpoint di replica file**: cambiando indirizzo, porta o protocollo va riscritta la password; prima quella salvata veniva usata verso l'host nuovo (`backend/routers/file_endpoints.py`).
- **Lotti di replica**: per modificare o avviare un lotto servono anche i nodi sorgente delle sue VM, non solo la destinazione (`backend/routers/replica_lotti.py`).
- **Download dei backup host**: ora solo admin (l'archivio contiene `/root/.ssh` e `/etc/pve/priv` del nodo), e si legge solo un file vero: niente link simbolici, né nel file né nella cartella (`backend/routers/host_backup.py`, `backend/services/ssh_service.py`).
- **Ripristino della configurazione**: un link fisico nell'archivio si controlla dalla radice dell'archivio, come lo risolve Python; dove c'è, si usa anche il filtro `data` di `tarfile` (`backend/routers/config_backup.py`).
- **Export della configurazione**: l'archivio in chiaro nasce in una cartella temporanea e arriva nella cartella dei backup già cifrato (`backend/routers/config_backup.py`).
- Non cambiati, perché accenderli alla cieca ferma i siti: verifica del certificato dei nodi Proxmox e dei PBS senza impronta, `DAPX_SSH_VERIFICA_NODI` spento di serie, password dell'export facoltativa.
- Prove in `backend/tests/test_sicurezza_5_2026_12_11.py`.

## [3.49.1] - 2026-12-11

### Correzioni
- **Repliche dati, cartelle non lette**: una cartella intera che rsync non riesce ad aprire sull'origine (in un'installazione 14 cartelle con «Permission denied») contava come «2 file non copiati» e la corsa chiudeva «riuscita». Ora il resoconto apre con «ATTENZIONE: N cartelle non lette, NON copiate» e il loro elenco, la corsa chiude «con avvisi» e manda l'avviso anche a chi ha scelto «solo sui fallimenti». Le cartelle che non esistono più sull'origine sono elencate a parte e non danno attenzione (`backend/services/nas_sync/resoconto.py`, `execution.py`, `notifications.py`).

## [3.49.0] - 2026-12-11

### Sicurezza
Riccardo, 11/12: i tre rilievi rimasti della seconda revisione, con la consegna «non rompiamo il funzionamento»: nessuno dei tre cambia il comportamento di un sito se non lo si chiede.
- **Export della configurazione cifrato con password**: l'archivio contiene database, chiavi ssh private e la chiave dei segreti, e usciva sempre in chiaro. Ora in «Backup configurazione» c'è il campo «Password di cifratura» (almeno 10 caratteri): con la password l'archivio esce cifrato (scrypt + Fernet, nome `…-cifrato.dapx-backup.tar.gz`) e il ripristino la chiede. Senza password tutto resta com'era. La password non si recupera. Il file sul disco ha ora permessi 600 (`backend/services/archivio_cifrato.py`, `backend/routers/config_backup.py`, `frontend/src/views/settings/ConfigBackup.vue`).
- **PBS: l'impronta si verifica sulla connessione vera**: con l'impronta configurata sul nodo PBS, il controllo avveniva su una connessione a parte e quella che mandava password e ticket restava senza verifica. Ora è la stessa connessione a essere verificata. Senza impronta configurata resta com'era (con l'avviso nel log) (`backend/services/pbs_service.py`).
- **ssh fra nodi con verifica, a interruttore**: migrazione, replica file, btrfs e replica nativa lanciano dai nodi un `ssh` verso la destinazione con `StrictHostKeyChecking=no`. Con `DAPX_SSH_VERIFICA_NODI=1` nel file di configurazione il nodo ricorda la chiave della destinazione al primo contatto (`accept-new`) e poi rifiuta una chiave diversa. **Di serie è spento**: acceso alla cieca fermerebbe le repliche verso un nodo reinstallato che il nodo sorgente ricorda con la chiave vecchia (`backend/services/chiavi_nodi.py` e i cinque servizi che compongono il comando).
- Non cambiato: la verifica del certificato dei nodi Proxmox resta spenta di serie (i nodi hanno certificati autofirmati); si accende nodo per nodo dove c'è un certificato valido.
- Prove in `backend/tests/test_sicurezza_4_2026_12_11.py`.

## [3.48.0] - 2026-12-11

### Sicurezza
Riccardo, 11/12: elenco di undici rilievi da una seconda revisione del codice; verificati uno per uno, qui gli otto corretti.
- **Un «viewer» poteva eseguire comandi su un nodo**: la cartella dei backup host arrivava dal client ed entrava così com'era in `ls`, `mkdir`, `rm` eseguiti sul nodo. Ora la cartella passa da un controllo (`argomenti_sicuri.percorso_cartella`) ed è sempre tra apici (`backend/services/host_backup_service.py`, `backend/services/argomenti_sicuri.py`).
- **Download dei backup host**: un «operator» sceglieva la cartella e scaricava dal nodo qualsiasi file leggibile da root. Ora si scaricano e si cancellano solo archivi (`*.tar`, `*.tar.gz`, `*.enc`) da `/var/backups/…` o dalla destinazione di un job di quel nodo (`backend/routers/host_backup.py`).
- **Il secondo fattore di Proxmox non si salta più**: quando Proxmox chiedeva il suo secondo fattore il prodotto trattava l'accesso come riuscito, e bastava la password. Ora un account con la 2FA di Proxmox entra solo se ha (o un admin gli ha imposto) la verifica in due passaggi del prodotto; altrimenti l'accesso è rifiutato con la spiegazione. **Attenzione prima di aggiornare**: chi entra con un account Proxmox che ha la 2FA su Proxmox deve prima attivare quella del prodotto dal profilo, o tenere pronto un utente locale (`backend/services/proxmox_auth_service.py`, `backend/routers/auth.py`).
- **Limiti per nodo nei job**: un «operator» limitato ad alcuni nodi poteva modificare, avviare, cancellare job di backup PBS di altri nodi, e spostare un job di migrazione su nodi non suoi. Ora si controllano anche i nodi nuovi (`backend/routers/backup_jobs.py`, `backend/routers/migration_jobs.py`).
- **Account Proxmox omonimi di realm diversi** (`mario@pve`, `mario@ldap`): il secondo prendeva ruolo e nodi del primo. Ora ha un utente suo, col nome completo, e nasce «viewer» (`backend/routers/auth.py`).
- **Cambio password e obbligo della 2FA chiudono le sessioni aperte**, gettoni di rinnovo compresi: dopo il cambio password si rientra con quella nuova (`backend/routers/auth.py`, `backend/routers/due_fattori.py`).
- **Backup host «cifrato» che non lo era**: con cifratura chiesta e compressione spenta usciva un `tar` in chiaro dichiarato cifrato. Ora viene cifrato (`.tar.enc`), e se manca la password il backup si ferma con un errore (`backend/services/host_backup_service.py`).
- **Password PBS nei log**: la maschera cercava la password com'era, ma nel comando era scritta tra apici; con certi caratteri restava leggibile. Ora si maschera la forma scritta nel comando (`backend/services/pbs_service.py`, `backend/services/recovery_job_helpers.py`).
- Prove in `backend/tests/test_sicurezza_3_2026_12_11.py`.

## [3.47.0] - 2026-12-11

### Sicurezza
Riccardo, 11/12: «continua con la soluzione di problemi di sicurezza» (rilievi della valutazione del 25/11).
- **Identità ssh dei nodi ricordata e verificata**: le connessioni ssh del prodotto accettavano qualunque chiave da un host mai visto e non la ricordavano, quindi una macchina messa al posto di un nodo non veniva notata. Ora la chiave vista al primo contatto si scrive in `known_hosts_nodi`, accanto al database, e da lì in poi una chiave diversa fa fallire la connessione. Vale anche per la distribuzione delle chiavi e la prova di connessione. **Un nodo reinstallato cambia chiave per davvero**: un admin la fa dimenticare con `POST /api/nodes/{id}/dimentica-chiave-ssh` (toglie anche la riga dal known_hosts dell'utente del servizio) e il contatto successivo ricorda quella nuova. Restano fuori i comandi `ssh` lanciati dai nodi verso altri nodi (syncoid, rsync, migrazione), che usano il known_hosts del nodo (`backend/services/chiavi_nodi.py`, `backend/services/ssh_service.py`, `backend/services/ssh_key_service.py`, `backend/routers/nodes.py`).
- **Il gettone non passa più nell'indirizzo**: il download del backup della configurazione accettava anche `?token=…`, che finisce nei log e nella cronologia del browser. L'interfaccia usava già l'intestazione; la via dell'indirizzo è tolta (`backend/routers/config_backup.py`, `backend/routers/auth.py`).
- **PyJWT al posto di python-jose** per i gettoni di accesso: python-jose è fermo e ha avvisi di sicurezza aperti. Stesso algoritmo e stessa chiave: i gettoni già emessi restano validi, nessuno deve rientrare. L'aggiornamento installa la libreria nuova (`backend/services/auth_service.py`, `backend/requirements.txt`).
- Prove in `backend/tests/test_sicurezza_2_2026_12_11.py`.

## [3.46.0] - 2026-12-11

### Sicurezza
Riccardo, 11/12: «procedi con altre correzioni di sicurezza» (rilievi della valutazione del 25/11).
- **Password e token cifrati nel database**: la password dei PBS, il token API dei nodi, token e password dei cluster e la password dei backup degli host si salvavano in chiaro. Ora sono cifrati con la chiave del prodotto (colonne di tipo `SegretoCifrato`); chi li usa continua a vederli in chiaro, niente è cambiato nei comandi. All'avvio i valori già salvati in chiaro vengono cifrati, compresa la password SMTP dove era rimasta in chiaro. Attenzione: cambiare `DAPX_SECRET_KEY` li rende illeggibili e vanno riscritti (`backend/database.py`, `backend/update_db_schema.py`).
- **L'uscita chiude davvero**: il gettone di rinnovo sopravviveva all'uscita per 7 giorni e un nuovo accesso ridava valore ai gettoni vecchi. Ora l'uscita fa scadere tutti i gettoni dell'utente, su tutti i dispositivi (`backend/routers/auth.py`, `revoca_sessioni`).
- **Accesso con account Proxmox**: un utente nuovo senza privilegi alti nasce «viewer» e non più «operator» (lo promuove un admin, e la promozione resta); chi esiste già tiene il suo ruolo; un admin che perde i privilegi alti su Proxmox scende a «viewer». Con i token API il solo permesso di lettura `Sys.Audit` non fa più un admin. Un account Proxmox con lo stesso nome di un utente locale non ne prende più il posto: l'accesso prosegue come utente locale, con la sua password (`backend/routers/auth.py`, `backend/services/proxmox_auth_service.py`).
- **Meno informazioni senza login**: `/api/auth/config` non dà più l'indirizzo del nodo Proxmox usato per l'accesso (`backend/routers/auth.py`).
- Prove in `backend/tests/test_sicurezza_2026_12_11.py`.

## [3.45.0] - 2026-12-11

### Novità
- **Registro degli accessi** (Riccardo, 11/12: «registrare in un archivio locale indirizzi IP, nome utente e MAC address della macchina vista, accessi falliti ed eseguiti»; ci si costruirà sopra il blocco automatico di chi prova a entrare). Ogni tentativo di accesso concluso lascia una riga nella tabella `accessi` del database: quando, esito (`riuscito` / `fallito`), nome utente come è stato scritto (anche se non esiste), indirizzo, MAC, motivo, programma usato. Contano la password e il codice del secondo passo. Si legge da `GET /api/auth/accessi` (solo admin; filtri `esito`, `ip`, `username`, `mac`, `limite`); la pagina nell'interfaccia non c'è ancora. Le righe si tengono un anno.
  - **Il MAC c'è solo per chi sta sulla stessa rete del CT**: si legge dalla tabella dei vicini del sistema (`ip neigh`). Di chi arriva passando da un router il sistema vede il router e non la macchina: il campo resta vuoto, non ci finisce il MAC del router.
  - Un guasto del registro non ferma un accesso: finisce nel log e basta (`backend/services/registro_accessi.py`, `backend/routers/accessi.py`, `backend/routers/auth.py` in `log_audit`, `backend/database.py`, `backend/update_db_schema.py`, `backend/main.py`, `backend/tests/test_registro_accessi_2026_12_11.py`).

### Modifiche
- **README**: la descrizione di cosa fa il prodotto era ferma alla 3.24. Riscritta per aree (VM, PBS, file dei NAS, host e cluster, esercizio e sicurezza), con i limiti noti; corretta la riga sulle credenziali (`README.md`).

## [3.44.0] - 2026-12-11

### Novità
- **Verifica in due passaggi (2FA) per entrare nell'interfaccia** (Riccardo, 11/12: la sola password non deve bastare, ma l'opzione si accende utente per utente). Il secondo passo è il codice di 6 cifre di un'app di autenticazione (TOTP, Google o Microsoft Authenticator); niente email. Chi non l'ha accesa entra come prima, e nessuno viene buttato fuori all'aggiornamento.
  - **Profilo → Verifica in due passaggi**: l'utente la attiva inquadrando un codice QR (o scrivendo la chiave) e confermando un codice; riceve 10 codici di recupero monouso, da copiare o scaricare, che non vedrà più. Può generarne di nuovi e spegnerla (con un codice), salvo quando è obbligatoria.
  - **Login**: dopo la password chi l'ha accesa scrive il codice dell'app o un codice di recupero (5 tentativi per sfida, sfida valida 5 minuti, più il limite di errori per indirizzo già in uso); chi deve averla e non l'ha ancora configurata la configura lì, prima di entrare.
  - **Impostazioni → Utenti**: colonna «2FA» (✓ Attiva, ▲ Da configurare, — Spenta) e i comandi «Imponi» / «Togli obbligo» e «Azzera 2FA» (non su sé stessi; chiude le sessioni aperte dell'utente). **Impostazioni → Generale → Autenticazione**: obbligo generale per nessuno (di serie), admin e operator, o tutti.
  - **Da shell sul CT**, se l'unico admin perde il telefono e i codici: `cd /opt/dapx-unified/backend && /opt/dapx-unified/venv/bin/python3 azzera_2fa.py <utente>` (`--elenca` mostra chi l'ha accesa).
  - Il segreto dell'app è cifrato nel database con la chiave del prodotto e non compare mai in log o risposte; i codici di recupero sono salvati solo come impronta. Un codice già usato non vale una seconda volta. Attivarla, spegnerla o azzerarla chiude le sessioni aperte prima: i gettoni già emessi non valgono più (colonna `users.versione_token`), e chi lo fa dal profilo riceve subito una sessione nuova. Testi in italiano e inglese (`backend/services/due_fattori.py`, `backend/routers/due_fattori.py`, `backend/routers/auth.py`, `backend/database.py`, `backend/update_db_schema.py`, `backend/azzera_2fa.py`, `frontend/src/views/Login.vue`, `frontend/src/components/auth/`, `frontend/src/views/settings/UserProfile.vue`, `UserManagement.vue`, `frontend/src/views/Settings.vue`, `backend/tests/test_due_fattori_2026_12_11.py`).
  - Dopo 10 codici sbagliati in 15 minuti per lo stesso utente (da qualunque indirizzo) il codice si blocca per un quarto d'ora. Dopo un azzeramento, e per chi deve averla e non l'ha ancora configurata, il primo accesso con la sola password registra il telefono: conviene farlo subito.
  - Attenzione: cambiare `DAPX_SECRET_KEY` rende illeggibili i segreti già salvati; chi l'aveva accesa va azzerato da shell. Il codice dipende dall'ora giusta sul CT.

### Sicurezza
- Il download dei backup di configurazione (che contengono segreti) accettava qualsiasi gettone firmato, anche di rinnovo o revocato; ora fa gli stessi controlli delle altre rotte (`backend/routers/config_backup.py`, `get_current_user_from_query` in `backend/routers/auth.py`). Trovato nella revisione del ramo della 2FA.

## [3.43.1] - 2026-12-11

### Correzioni
- Dashboard vista a Domarc: nella barra dei 14 giorni il numero di oggi era blu notte sulla testata blu notte e non si leggeva; ora i numeri prendono il colore della testata e oggi è sottolineato. Le righe dei job stanno su una riga sola (nome del job · VM), così il riquadro è più corto (`frontend/src/views/Dashboard.vue`).

## [3.43.0] - 2026-12-11

### Novità
- **Dashboard rifatta** (Riccardo, 10/12: esiti dei job dei 14 giorni con una barra per job, e i dati del menù Nodi, VM, storage e job sotto gli occhi). In testata i KPI su una riga: nodi in linea, VM accese, job attivi, esecuzioni riuscite e fallite in 14 giorni, repliche in ritardo, job in corso, storage oltre l'85%; un clic porta al riquadro. Sotto: **Job degli ultimi 14 giorni**, una riga per job raggruppata per tipo (repliche, repliche via PBS, backup PBS, snapshot, sync NAS/S3, repliche dati, backup degli host, migrazioni) con 14 caselle (✓ tutto riuscito, ✕ almeno una fallita, ▲ avviso o non conclusa, ● in corso, vuota se non è partito; il dettaglio passando sopra), ultima e prossima esecuzione e il filtro «Solo con problemi»; **Nodi** con stato, CPU e RAM di adesso, spazio, VM accese e versione; **Storage** dei nodi e datastore PBS dal più pieno (▲ oltre l'85%, ✕ oltre il 95%); **Macchine virtuali** con le colonne replica, backup e snapshot e il filtro «Solo non protette». Prende il posto dei riquadri «Salute delle repliche» e «Prestazioni». I dati dei job vengono da una rotta nuova in sola lettura, `GET /api/dashboard/esiti-recenti` (`backend/services/esiti_recenti.py`): elenca i job di ogni tipo con la prossima corsa e le esecuzioni dal registro, e scarta le righe «backup» che un ripristino via PBS scrive col proprio id, che altrimenti finirebbero sul job di backup con lo stesso numero. Un utente limitato a certi nodi vede solo i job di quei nodi. Testi in italiano e inglese (`frontend/src/views/Dashboard.vue`, `frontend/src/services/dashboard.ts`, `backend/routers/host_info.py`, `backend/tests/test_esiti_recenti.py`).

## [3.42.1] - 2026-12-10

### Correzioni
- Finestre dei job viste a Domarc: i passi degli snapshot e delle repliche file dati mostravano il numero due volte («1 1. Origine»), perché le etichette avevano già il numero davanti (`frontend/src/locales/it.json`, `en.json`); il pulsante che rilegge le VM e quello di ricontrollo del lotto mostravano un «?» al posto dell'icona, perché `refresh-cw` non è nella mappa delle icone (`JobModal.vue`, `LottoReplicaModal.vue`).

## [3.42.0] - 2026-12-10

### Modifiche
- **Finestre dei job più compatte e tutte uguali**: replica e backup PBS, snapshot VM, sincronizzazione NAS, replica file dati e lotto di repliche usano una cornice sola (titolo su una riga, passi numerati, campi su più colonne, pulsanti piccoli con freccia in basso a destra), al posto di cinque cornici diverse con margini e caratteri propri. Le spiegazioni dei campi stanno dietro la «ⓘ» (`InfoTip`); gli avvisi ▲ restano a vista. «Avanzate» e i selettori dinamici degli snapshot sono chiusi di base (le opzioni avanzate del ripristino da vzdump restano aperte, perché lì c'è la spunta che serve alle repliche pianificate). La pianificazione è una fila di pulsanti con riepilogo su una riga. Testi in italiano e inglese (`frontend/src/style.css`, `frontend/src/components/ui/InfoTip.vue`, `frontend/src/components/jobs/JobModal.vue`, `ScheduleEditor.vue`, `VMRegistrationFields.vue`, `LottoReplicaModal.vue`, `frontend/src/components/vm-snapshot/VmSnapshotJobModal.vue`, `frontend/src/components/nas-sync/NasSyncJobModal.vue`, `frontend/src/components/file-replication/FileReplJobModal.vue`, `frontend/src/components/ModalDialog.vue`).

## [3.41.1] - 2026-12-10

### Correzioni
- **Ritocchi dopo la prima occhiata a Domarc alla 3.41.0**: nel Cluster le intestazioni delle colonne numeriche erano allineate a sinistra e in grigio sulla fascia navy (regole locali della pagina che scavalcavano quelle comuni); nella panoramica PBS la percentuale dentro la barra dello spazio non si leggeva sul riempimento scuro; i pulsanti e i campi non ereditavano il font, e l'elenco delle VM nella finestra del job restava in Arial (`frontend/src/style.css`).
- Sanoid / Syncoid: riepilogo su una riga e stati con segno al posto dei quattro riquadri; margini più stretti in Aggiornamenti, Backup configurazione e nel corpo delle finestre.

## [3.41.0] - 2026-12-10

### Modifiche
- **Interfaccia chiara col marchio Domarc e più compatta, da lavoro.** Riccardo (10/12) la trovava troppo «giocosa»: troppo spazio, pulsanti con testi lunghi che andavano a capo, righe delle tabelle alte che allungavano le pagine. Fondo `#EDEDED`, font Signika (incluso nel pacchetto, niente richieste esterne), menu laterale navy più stretto, pulsante primario ciano con testo navy, testo a 13-14 px ovunque.
- **Stati con segno, non solo col colore** (Riccardo è daltonico): pastiglie piene ✓ riuscito, ▲ attenzione, ✕ fallito, ● neutro.
- **Tabelle basse**: righe da 32 px su una riga sola, intestazione navy che resta ferma scorrendo. I comandi della riga sono al massimo tre icone (con la descrizione al passaggio del mouse) più «⋯» per il resto, ed eliminare sta sempre lì dentro.
- **Riepiloghi su una riga** accanto al titolo al posto dei riquadri grandi (Repliche, VM, Nodi, Cluster, Snapshot VM, Repliche file dati, Backup PBS, Dashboard). In VM le cifre filtrano l'elenco e le macchine si possono raggruppare per nodo.
- **Più voci chiuse di base**: gli endpoint di Repliche file dati, «Crea un job» in Backup host, «Unisci un nodo» in Cluster, la spiegazione PBS/repliche in Backup PBS. La descrizione della pagina sta nella «ⓘ» accanto al titolo.
- Cluster: i nodi sono una tabella con CPU e RAM a barra, i dettagli si aprono sulla riga.
- Testi nuovi in italiano e in inglese.

## [3.40.1] - 2026-12-10

### Correzioni
- **Repliche dati verso S3 con S3 fermo**: rclone ritentava ogni file per oltre 9 minuti (provato a Domarc fermando RustFS) prima che il job entrasse in attesa. Ora prima di ogni passo si apre una connessione verso l'S3: se non risponde il job va «in attesa di S3» in pochi secondi. Ripetizioni di rclone ridotte (3 tentativi, 5 a basso livello) per i blocchi a metà corsa.

## [3.40.0] - 2026-12-10

### Aggiunte
- **Repliche dati verso S3: il job aspetta se S3 non risponde, invece di fallire.** Un blocco breve lo assorbe rclone, che riprova da solo (5 tentativi, 20 a basso livello). Se l'errore è di rete o del servizio S3 (non di credenziali né della sorgente), il job passa a «in attesa di S3» e lo scheduler lo rilancia dopo 5, 15, 30 e poi ogni 60 minuti. Alla ripresa manda solo quello che manca. Dopo 6 ore di attesa parte un avviso, una volta sola (`DAPX_ATTESA_S3_AVVISO_ORE` cambia la soglia), e un secondo avviso quando la copia è di nuovo in pari. Lo stato sta in `run_state` del job, nessuna colonna nuova (`backend/services/nas_sync/attesa_s3.py`).

## [3.39.8] - 2026-12-10

### Correzioni
- **Ripristino dal bucket di un file solo**: «a una data» non copiava niente e non dava errore, perché rclone 1.60 con `copyto` di un singolo file ignora la versione chiesta. Ora il file si prende con un filtro sulla sua cartella. Provato contro RustFS: torna la versione vecchia.

## [3.39.7] - 2026-12-10

### Aggiunte
- **Ripristino dal bucket, vista del bucket**: nella finestra «Ripristina» al posto della sottocartella scritta a mano c'è la vista di quello che il job ha nel bucket: si entra nelle cartelle, si vedono i file con dimensione e data, e per ogni file le versioni che il bucket tiene. Si ripristina la cartella in cui ci si trova oppure il solo file spuntato; «Ripristina questa» su una versione imposta il ripristino a quella data. La vista è in sola lettura e non esce dalle cartelle del job (`frontend/src/components/nas-sync/BucketBrowser.vue`, rotte `/api/nas-sync/{id}/bucket` e `/bucket/versioni`).

## [3.39.6] - 2026-12-10

### Aggiunte
- **Repliche file dati, voce «NAS→S3» nel menu «Nuovo job»**: la copia verso un bucket ha la sua voce, e il wizard propone come destinazione solo i bucket (se non ce n'è nessuno lo dice). La voce «NAS→NAS» non elenca più i bucket. In modifica non cambia niente.

## [3.39.5] - 2026-12-10

### Modifiche
- **Repliche verso S3, più job nello stesso bucket**: tolto il rifiuto della 3.39.4 che voleva un bucket per NAS. Su un bucket generale possono convergere più job, anche da NAS diversi, ognuno nella sua cartella (scelta dal nome del job, diversa per ogni job) e con la sua pianificazione. Blocco e scadenza restano del bucket e valgono per tutti i job che ci scrivono.

## [3.39.4] - 2026-12-10

### Modifiche
- **Repliche verso S3, un bucket per NAS**: un bucket riceve le copie di un solo NAS di origine, perché blocco, scadenza e chiavi sono del bucket intero; un job da un altro NAS verso lo stesso bucket viene rifiutato con il nome del NAS che lo usa già. La cartella dentro il bucket non si scrive più a mano: la sceglie il prodotto dal nome del job («Ufficio Tecnico» → `ufficio-tecnico`), deve essere diversa per ogni job e non cambia più, nemmeno rinominando il job, altrimenti le copie già fatte resterebbero sotto il nome di prima (`backend/services/nas_sync/destinazione_s3.py`).

## [3.39.3] - 2026-12-10

### Aggiunte
- **Bucket S3, scadenza delle versioni vecchie**: dall'endpoint si impostano i giorni dopo i quali il servizio toglie una versione sostituita o cancellata (regola `dapx-versioni-vecchie`; 0 la toglie). Senza, lo spazio nel bucket cresce sempre. La versione attuale di un file non scade mai. Se il bucket ha già regole di scadenza non nostre non si scrive niente, perché la nostra le cancellerebbe. «Prova» e i controlli preliminari del job dicono quale scadenza c'è. Provata contro RustFS 1.0.7.

## [3.39.2] - 2026-12-10

### Modifiche
- **Repliche dati, resoconto della corsa**: il registro di una corsa riuscita non è più l'uscita grezza di rsync ma un resoconto: file controllati e cartelle a tutti i livelli, file copiati con i byte, già uguali, non copiati con l'elenco, regole di esclusione, e una riga per ogni cartella di primo livello dove c'era qualcosa da copiare. I numeri vengono dalle statistiche di rsync (`--stats`), perché il contatore ricavato dalle righe dei file ne perdeva (65.980 contro 69.048 su una cartella di un cliente). Anche «file trasferiti» e «byte trasferiti» del job vengono da lì (`backend/services/nas_sync/resoconto.py`).

### Correzioni
- **Repliche dati**: nel passo finale le cartelle già copiate erano escluse per nome a qualunque livello; una sottocartella con lo stesso nome dentro una cartella nuova veniva saltata. Ora l'esclusione vale solo al primo livello.
- **Ripristino dal bucket**: le due scelte «com'è adesso» e «com'era a una data» stanno una sotto l'altra invece che attaccate all'etichetta.

## [3.39.1] - 2026-12-10

### Correzioni
- **Ripristino dal bucket**: il pulsante «Ripristina» della 3.39.0 era finito in una vista non più in uso e nella pagina Repliche file dati non compariva. Ora è nella riga dei job verso S3, che si riconoscono da «NAS→S3» e «rclone S3»; gli endpoint di tipo bucket mostrano «S3» fra le capacità.

## [3.39.0] - 2026-12-10

### Aggiunte
- **Repliche dati verso un bucket S3**: un endpoint può essere un bucket compatibile S3 (Wasabi, IDrive e2, MinIO, RustFS…), solo come destinazione. Il job copia le cartelle del NAS nel bucket con rclone; versioni e immutabilità le tiene il bucket, così una copia non si può cancellare nemmeno da un'appliance compromessa. «Prova» sull'endpoint dice se il bucket ha le versioni accese e quale blocco degli oggetti (Object Lock) ha; da lì si impostano modo e giorni del blocco predefinito. I controlli preliminari del job segnalano un bucket senza versioni o senza blocco. Il blocco lo tiene il bucket e non rclone: la versione 1.60 dei pacchetti Debian non sa metterlo per singolo file, e così vale anche se l'appliance è compromessa (`backend/services/file_replication/s3_client.py`, `backend/services/nas_sync/engine_rclone.py`). Provato il 10/12 contro un RustFS 1.0.7 di prova: carico con rclone 1.60.1 su un bucket col blocco, versioni tenute, cancellazione di una versione rifiutata dal servizio.
- **Ripristino dal bucket**: sui job verso S3 il pulsante «Ripristina» riporta una cartella del job, o una sua sottocartella, in una cartella scelta di un NAS. È sempre una copia: sul NAS non si cancella niente. Si può fare prima una prova a vuoto. Il ripristino «com'era a una data» legge le versioni del bucket e si accende solo se l'rclone dell'appliance conosce `--s3-version-at` (il 1.60.1 di Debian lo ha): se manca lo si dice, non si ripiega sulla versione di adesso (`backend/services/nas_sync/ripristino.py`, `frontend/src/components/nas-sync/NasSyncRestoreModal.vue`).

## [3.38.7] - 2026-12-10

### Modifiche
- **Snapshot VM, repliche e template**: nel wizard le VM che sono la replica di un job e i template restano in elenco, segnati, ma non si possono spuntare, e non entrano più da soli da un selettore per tag o per nodo. Uno snapshot Proxmox su una replica lascia sul disco di destinazione uno snapshot che la sorgente non ha, e la replica successiva si ferma. Un job esistente che le ha già scelte a mano non cambia (`backend/services/vm_snapshot/resolver.py`).
- **Migrazioni, storage di destinazione**: si sceglie dall'elenco degli storage del nodo di destinazione (facoltativo). Il server lo sapeva già usare, mancava nel modulo.

### Sicurezza
- **Migrazioni**: il nome dello storage di destinazione entrava com'era nel comando lanciato sul nodo. Ora passa dal controllo dei nomi di storage (`argomenti_sicuri.id_storage`), e nello spostamento vale anche un nome semplice, non solo la forma `storage:volume`.

## [3.38.6] - 2026-12-10

I difetti dei wizard rimasti dal giro a Domarc.

### Modifiche
- **Snapshot VM**: l'orario si sceglie coi riquadri degli altri wizard (a mano, ogni ora, giornaliero, settimanale, mensile, avanzato) al posto del cron scritto a mano; un job esistente si riapre sul riquadro giusto (`frontend/src/utils/cronConfig.ts`). Il riepilogo elenca le VM con id e nome e scrive l'orario per esteso; anche l'elenco dei job scrive «Giornaliero · 03:00» invece di `0 3 * * *`.
- **Wizard di replica e di backup PBS**: riepilogo prima di «Crea job» (tipo, VM e nodo, destinazione, orario); avviso se la VM ha già un job dello stesso tipo verso la stessa destinazione (non blocca); il campo del datastore propone quelli letti dal PBS; con un solo PBS registrato è già scelto.
- **Migrazioni**: orario coi riquadri; sotto il modulo è scritto perché «Crea job» è spento (nome, nodi, VM, origine e destinazione uguali).
- **Menu «Nuovo job» delle Repliche**: sigla ZFS, PVE o PBS al posto del pallino colorato, che da solo non si distingueva.

### Correzioni
- **Snapshot VM**: l'avviso «etichetta già usata» usciva anche quando i due job non avevano VM in comune.
- **Backup PBS**: i passi sono numerati 1-4 (dopo la 3.38.5 erano 1, 2, 4, 5); un disco di cui il nodo non dà la dimensione mostra «—» invece di «0 B».
- **Replica di file**: un endpoint senza nome compare col suo indirizzo, non come «—» o come riga vuota nel wizard.

## [3.38.5] - 2026-12-10

Giro sui wizard a Domarc (snapshot VM, backup PBS, migrazione, replica di file, lotto di repliche), percorsi fino all'ultimo passo senza creare job.

### Correzioni
- **Wizard di replica e di backup PBS, migrazioni**: l'elenco delle VM del nodo è in ordine di id (prima usciva nell'ordine in cui il nodo le restituiva: 101, 332, 514, 104…).
- **Backup verso PBS**: il passo «Registrazione VM» non compare più. Il solo backup non crea nessuna VM sulla destinazione, e il passo chiedeva id, nome, storage e rete di una replica che non esiste. L'etichetta dei dischi dice «Dischi da salvare» e il campo `keep_last` si chiama «Copie da tenere».
- **Snapshot VM, riepilogo**: mancava la parentesi di chiusura («1 VM scelte (1 esplicite»). Al primo passo «Avanti» resta a destra anche quando sparisce l'avviso (prima saltava a sinistra).
- **Replica di file (NAS→NAS e QNAP WORM)**: «Avanti» al primo passo si accende solo con nome ed endpoint di origine scelti; prima si arrivava al passo delle cartelle senza endpoint.

## [3.38.4] - 2026-12-10

Seguito del giro di verifica a Domarc: le letture dai nodi che rallentavano la pagina Repliche e il wizard degli snapshot.

### Prestazioni
- **Elenco dei job di replica**: lo stato dal vivo si chiede a tutti i job insieme invece che uno dopo l'altro, e il progresso di gruppo (una lettura ssh per ogni disco di ogni VM) si calcola solo per le VM con una corsa in atto, le sole per cui l'interfaccia lo mostra. A Domarc l'elenco costava circa 1 s ogni 10 secondi (`backend/routers/sync_jobs.py`).
- **Repliche `pvesr`**: le tre letture dal nodo (configurazione, stato, elenco delle VM) partono insieme e si tengono 20 secondi; elenco, riepilogo e scoperta, che la pagina chiede nello stesso momento, ne fanno una sola. Creare, togliere o lanciare un job `pvesr` butta il dato tenuto.
- **Snapshot VM, indice delle VM del wizard**: tenuto 30 secondi (erano 2,4 s di ssh a ogni apertura e a ogni anteprima). La corsa dei job continua a leggere dal vivo.
- Nuovo `backend/services/cache_breve.py`: cache in memoria a vita breve; chi chiede mentre la lettura è in corso aspetta quella, un errore non si tiene.

## [3.38.3] - 2026-12-10

Giro di verifica su tutte le pagine fatto a Domarc: orari, dati dei nodi e tempi di risposta.

### Correzioni
- **Orari un'ora indietro (due d'estate)**: il server salva in UTC e manda la data senza fuso, il browser la leggeva come ora locale. Un job delle 02:00 risultava eseguito alle 01:04. Ora `frontend/src/utils/formato.ts` tratta come UTC le date senza fuso, e le pagine che formattavano per conto loro (Snapshot VM, Host Backup, Migrazioni, registri PBS, repliche file) passano di lì. Tolta la scritta «(UTC)» dal selettore dell'orario e dalla dashboard: la pianificazione è in ora locale del server.
- **Wizard di replica, spazio libero della destinazione sbagliato**: dall'output di `pvesm status` si prendeva la colonna del totale al posto di quella dello spazio disponibile, e il valore in KiB veniva letto come byte. ZFS-LARGE su pve-dr mostrava «liberi 18 GiB» con 8,8 TiB liberi.
- **Dashboard, carico a 5 minuti sempre 0**: il comando spezzava male l'output di `uptime`, e nella colonna dei 15 minuti finiva il valore dei 5. Ora si legge `/proc/loadavg`.
- **Menu, «Dashboard» evidenziata su ogni pagina** insieme alla voce giusta.
- **Wizard di replica, passo Destinazione**: senza nodo scelto comparivano insieme «Scegli prima un nodo» e «Nessuno storage disponibile».
- **`/api/dashboard/overview` rispondeva 500** (leggeva un campo che i registri dei job non hanno). L'interfaccia non la usa.

### Prestazioni
- **Ogni chiamata all'API costava 0,18 s in più**: il controllo dell'utente calcolava un hash bcrypt del gettone e poi non lo usava, tenendo fermo il servizio per tutte le altre chiamate. Una pagina con otto chiamate le vedeva in coda (Repliche: 2,7 s). Tolto il calcolo; il controllo di revoca della sessione è invariato.

## [3.38.2] - 2026-12-10

### Correzioni
- **Backup PBS, elenco delle VM sparito con la 3.38.1**: la riga con l'ora dell'elenco era finita in mezzo alla catena che decide cosa mostrare, e le righe delle VM non comparivano più (restava solo «113 VM»). Spostata sopra (`frontend/src/components/pbs/PBSInventoryPanel.vue`).

## [3.38.1] - 2026-12-10

### Correzioni
- **Backup PBS, «Backup trovati» non si apriva**: la scheda aspettava il PBS a ogni apertura, e a Domarc il PBS ha impiegato 75 secondi a elencare i backup dalla sua API più 56 dal nodo. Ora il server dà subito l'ultimo elenco letto (tenuto anche su disco, in `pbs_inventario_cache.json` accanto al database, così sopravvive al riavvio) e lo rilegge dietro le quinte; la scheda scrive quando è stato letto e, mentre rilegge, lo dice e si aggiorna da sola. Solo la prima lettura in assoluto resta in attesa (`backend/services/pbs_service.py`, `frontend/src/components/pbs/PBSInventoryPanel.vue`).

## [3.38.0] - 2026-12-10

### Aggiunte
- **Lotti di replica, interfaccia completa**: dal riquadro dei lotti si aggiungono VM a un lotto che c'è («Aggiungi VM»: destinazione, copie e pianificazione restano quelle del lotto, anche lato server), si cambiano nome, copie e pianificazione («Modifica») e si toglie una VM dal lotto lasciando i suoi job (`DELETE /api/replica-lotti/{id}/vm/{gruppo}`). Nell'elenco dei job, sotto il percorso, compare il nome del lotto.

### Correzioni
- **Backup PBS, elenco «Backup trovati» fermo su «Caricamento…»**: ogni apertura della scheda rileggeva tutto dal PBS e dal nodo PVE, e la lettura dal nodo (`pvesh`), misurata a Domarc tra 3 e 38 secondi, poteva aspettare fino a 5 minuti. Ora ha un tetto di 45 secondi (se scade resta l'elenco letto dal PBS), un elenco più giovane di un minuto si riusa anche su «Aggiorna», e richieste uguali aspettano una sola lettura (`backend/services/pbs_service.py`).

## [3.37.1] - 2026-12-09

### Correzioni
- **Finestra «Replica di più VM»**: la colonna «Nome replica» dell'anteprima tagliava il nome, ora è più larga; la riga di somma dice anche su quale nodo e percorso si copia. Visto guardando la finestra a Domarc (`frontend/src/components/jobs/LottoReplicaModal.vue`).

## [3.37.0] - 2026-12-09

### Aggiunte
- **Replica di più VM in un colpo solo: il lotto** (Riccardo, 09/12: «un job di replica con più vm/id contemporaneamente fornendo la possibilità di assegnare nomi, e id specifici per ogni vm … senza dover fare 1000 job in config grandi»). Dal menu «Nuovo job» → «Replica di più VM»: destinazione, pianificazione e copie una volta sola; le VM si scelgono dall'elenco, anche di nodi diversi; id e nome di ogni replica nascono da una regola (id della VM + un numero, nome + suffisso) e si correggono riga per riga. L'anteprima blocca id doppi, id già usati sulla destinazione, VM già replicate verso quella destinazione e VM senza dischi replicabili. Sotto il lotto nascono i job di sempre, uno per disco: copie, VM di prova e «il job segue la VM» restano gli stessi. Ogni VM parte per conto suo e se una fallisce le altre proseguono; il lotto mostra «riuscito», «riuscito in parte», «fallito». Sciogliere il lotto lascia i job (`backend/routers/replica_lotti.py`, `backend/services/replica_lotti.py`, tabella `replica_lotti`, colonna `sync_jobs.lotto_id`, `frontend/src/components/jobs/LottoReplicaModal.vue`, `LottiReplica.vue`).

## [3.36.0] - 2026-12-09

### Aggiunte
- **Il job di replica è della VM, non dell'host** (Riccardo, 09/12: «dovrebbero basarsi sull'id della vm e non sull'host in cui si trova, anche a costo di rigenerare la replica da zero»). Se dopo uno spostamento il disco sta sotto un pool con un altro nome, il job lo ritrova per nome del volume e aggiorna il suo dataset invece di rifiutare la corsa; ricorda da quale nodo è arrivata la VM e quando (`backend/services/vm_locator.py`, quattro colonne nuove su `sync_jobs`).
- **Replica completa automatica dopo uno spostamento**: quando la destinazione non ha più snapshot in comune con la sorgente, la replica completa parte da sola alla corsa successiva (di norma la riprova di un'ora dopo), una VM alla volta. Si spegne con `DAPX_COMPLETA_AUTOMATICA=0` (`backend/services/replica_completa.py`).
- **Avviso prima che la corsa fallisca**: ogni sei ore si controlla se la VM di un job è finita su un nodo non censito o sul nodo di destinazione della sua replica (`backend/services/posizione_vm.py`, `_check_posizione_vm` nello scheduler). L'elenco dei job mostra «ora su <nodo>», «nodo non censito», «spostata il … da …» e «in coda per replica completa» (`GET /api/sync-jobs/posizioni/vm`, `frontend/src/components/jobs/JobsList.vue`).

### Modifiche
- **Durante una replica completa la destinazione di prima non si cancella subito**: viene messa da parte come `<dataset>-dapx-vecchio-<data>`, si toglie solo a copia riuscita e torna al suo posto se la copia fallisce. Vale anche per «Esegui con replica completa». Se sulla destinazione non c'è spazio per tenerla, si rifà sul posto come prima e la corsa lo scrive nel registro (`backend/services/sync_job_execution.py`).

## [3.35.0] - 2026-12-09

### Aggiunte
- **«Riporta la replica a qui»** nel pannello «Copie sulla destinazione»: riporta tutti i dischi della replica a una copia (`zfs rollback -r`). Prima una prova a vuoto elenca coi nomi gli snapshot che si perdono, poi serve la conferma scritta `RIPORTA`. Rifiuta se la replica è accesa, se c'è una corsa o un ritorno all'originale aperto, se uno snapshot più recente ha un clone (una VM di prova). I job di replica della VM vengono spenti e segnati «replica completa richiesta»: la corsa successiva rifarebbe la destinazione da zero, cancellando la copia a cui si è tornati (`POST /api/sync-jobs/{id}/copie/riporta`, `backend/services/copie_replica.py`, `frontend/src/components/jobs/CopieDestinazione.vue`).

### Modifiche
- **La copia di una corsa ha lo stesso nome su tutti i dischi della VM**: il nome `backup_<data>_<ora>` lo decide una volta la corsa della VM e lo passa a ogni disco; prima ogni disco se lo dava da solo, coi secondi diversi, e non si poteva dire «la VM com'era a quella corsa». Il pannello accoppia i dischi per nome; le copie già presenti restano accoppiate per ordine di tempo (`backend/services/vm_group_sync_service.py`, `backend/services/sync_job_execution.py`).

## [3.34.0] - 2026-12-09

### Aggiunte
- **Repliche, copie tenute sulla destinazione** (Riccardo, 09/12: «mostrare sulla destinazione quante repliche vengono mantenute, perché dovrebbe essere possibile recuperare ad una replica specifica»): nell'elenco dei job la colonna «Copie» dice quante copie `backup_*` restano sulla destinazione e da quando, con «solo ultimo stato» dove il job non ne tiene; dalla colonna si apre il pannello «Copie sulla destinazione» della VM, una riga per corsa con data, spazio e «completa» o «parziale» (`backend/services/copie_replica.py`, rotte `/api/sync-jobs/copie/riepilogo` e `/api/sync-jobs/{id}/copie`, `frontend/src/components/jobs/CopieDestinazione.vue`).
- **«Avvia VM di prova da qui»**: da una copia completa si crea sulla destinazione una VM clonata (`zfs clone`), con id e nome scelti, uuid nuovo, rete staccata e senza avvio automatico; la replica e le corse successive non vengono toccate e la VM non viene avviata (`POST /api/sync-jobs/{id}/copie/vm-di-prova`, ruolo operatore).

## [3.33.1] - 2026-12-09

### Modifiche
- **Backup PBS, caselle in testa con i numeri dei PBS** (Riccardo, 09/12: «le KPI completamente insensate»): PBS in linea, spazio usato sul totale dei datastore, backup riusciti e task non riusciti nelle ultime 24 ore, job di backup accesi (di Proxmox e di DA-PXREPL). Prima contavano solo i job di DA-PXREPL ed erano a zero dove i backup li fa Proxmox.

### Correzioni
- Nella panoramica i pulsanti «Job di backup», «Stato e ripristino» e «Avvisi e registri» ripetevano le schede appena sopra: restano solo «Nuovo backup PBS» e le notifiche.

## [3.33.0] - 2026-12-09

### Modifiche
- **Backup PBS, la panoramica riporta i dati generali dei PBS** (Riccardo, 09/12: «la home di accesso dovrebbe riportare tutti i dati generici dei pbs, spazio, stato dei job in generale, di uno o più pbs registrati, oltre ai comandi»). Un riquadro per ogni PBS registrato: in linea o no, per ogni datastore spazio usato e libero, deduplica, backup conservati, pieno stimato, e i task delle ultime 24 ore per tipo (backup, verify, prune, garbage collection, sync) con l'esito peggiore in evidenza. Sotto, il riepilogo dei job: quelli di Proxmox accesi, la prossima esecuzione, le esecuzioni sugli host nelle 24 ore, i job di DA-PXREPL. In alto i comandi: nuovo backup, job, stato e ripristino, avvisi e registri, notifiche. Dove la lettura dai PBS è spenta lo dice e porta alla scheda che la accende.
- Nelle caselle in testa alla pagina il numero sta sotto l'etichetta, non attaccato.

## [3.32.0] - 2026-12-09

Backup PBS: una pagina sola per stato e ripristino, e i job configurati sugli host.

### Aggiunte
- **Job di Proxmox nella scheda «Job di backup»**: i job `vzdump` configurati sugli host (Datacenter › Backup) con pianificazione, destinazione, VM incluse o escluse con nome e id, conservazione e prossima esecuzione, più le ultime esecuzioni sugli host. Sola lettura: dal prodotto non si modificano e non si lanciano. Riccardo, 09/12: «la pagina job di backup dovrebbe avere i job configurati sugli host». Proxmox non lega un'esecuzione al job che l'ha lanciata, quindi le esecuzioni stanno in un elenco a parte.
- Nell'elenco delle VM protette, accanto a ogni VM, l'esito dell'ultimo backup e dell'ultimo verify visti sul PBS, e il pulsante «Task» che filtra l'elenco dei task su quella VM.

### Modifiche
- **«Inventario e ripristino» e «Stato PBS» sono una scheda sola, «Stato e ripristino»** (Riccardo, 09/12: «dovrebbero essere un'unica cosa con le funzioni accorpate»): datastore, VM protette con le versioni e il ripristino, ultime 24 ore, job pianificati sul PBS, task. I vecchi indirizzi delle due schede portano a quella nuova. Dove la lettura dai PBS è spenta restano inventario e ripristino.

## [3.31.1] - 2026-12-09

### Modifiche
- **Stato PBS: il nome della VM accanto all'id.** Nell'elenco dei task c'è la colonna «Nome VM»; lo stesso nome compare negli avvisi, nelle righe del registro e negli esiti verso il collettore (`vm_name`, `vm_id`). Riccardo, 09/12: «aggiungere sempre una colonna con il nome della vm e non il solo id». Il nome viene dalla cache delle VM dei nodi: per una VM che non esiste più su nessun nodo si legge «nome non noto».

## [3.31.0] - 2026-12-09

Avvisi sui PBS e righe dei task nel registro, pronte per il syslog remoto.

### Aggiunte
- **Avvisi sui PBS** sui canali di notifica già configurati (e-mail, webhook, Telegram): task del PBS non riusciti o con avvisi, raccolti in un messaggio solo per giro con le ultime righe del log; datastore sopra l'85%; riempimento stimato entro 60 giorni; garbage collection pianificata ma non finita da più di 3 giorni. Gli avvisi di stato si ripetono dopo 7 giorni (spazio) o un giorno (garbage collection), non a ogni giro, e un avviso non partito si riprova al giro dopo. Partono solo dove la lettura dai PBS è accesa.
- **Una riga nel registro per ogni task del PBS finito** (riuscito a INFO, avvisi a WARNING, fallito a ERROR con la coda del log): con il syslog remoto acceso arriva a Wazuh insieme al resto del registro.

### Correzioni
- Un PBS appena aggiunto e ancora senza task restava «al primo giro» finché non ne compariva uno, e i suoi primi backup non andavano al collettore: ora il primo giro è solo quello di un nodo mai letto.

## [3.30.0] - 2026-12-09

Job, esiti e spazi del PBS dentro il prodotto: lettura in cache, scheda «Stato PBS», esiti al collettore.

### Aggiunte
- **Job, esiti e spazi letti dal PBS e tenuti in cache** (solo backend, l'interfaccia arriva dopo). Riccardo, 09/12: «poter vedere i JOB, gli esiti dei job … vedere gli spazi degli storage dei backup, info su spazi e deduplica, storici». Con l'accesso ssh che il prodotto ha già, ogni quarto d'ora si leggono dal nodo PBS i task (backup ricevuti, verify, prune, garbage collection, sync), i job pianificati e lo stato dei datastore (totale, usato, libero, deduplica, snapshot, riempimento stimato, ultima garbage collection); un campione al giorno fa lo storico, che sul PBS dura solo un mese. Non serve nessun gettone: sul PBS l'API risponde in locale. Tre tabelle di cache più lo storico, tutte nuove; rotte di sola lettura sotto `/api/pbs`. **Nasce spenta**: la accende un amministratore (`PUT /api/pbs/raccolta`). Sul PBS non si lancia niente.
- **Esiti dei job del PBS al collettore dei backup**: i task finiti passano dallo stesso canale degli esiti dei lavori (3.29.0), con l'ora di fine vera. Vanno tutti quelli non riusciti, con le ultime righe del log, e i riusciti uno per lavoro (backup, job di verify, di prune, di sync, garbage collection), non uno per VM. Il primo giro non rovescia l'archivio sul collettore. Le sessioni di lettura («reader») restano fuori: chiudono in errore decine di volte al giorno senza che sia un guasto.
- **Backup PBS › scheda «Stato PBS»**: per ogni datastore la barra dello spazio, usato e libero, deduplica, gruppi e snapshot, riempimento stimato, ultima e prossima garbage collection, e il grafico dell'andamento (30 giorni, 90 giorni, 1 o 2 anni); il riepilogo delle ultime 24 ore per tipo di lavoro; i job pianificati sul PBS con l'ultima esecuzione e le regole; l'elenco dei task con filtri, e il log di quelli non riusciti. Gli esiti si distinguono per icona e parola, non per colore. Da qui un amministratore accende e spegne la lettura; «Aggiorna ora» fa un giro subito.
- La raccolta funziona anche in locale, senza ssh, quando il nodo PBS è la macchina stessa: serve alle installazioni di solo backup col prodotto sul PBS.

## [3.29.1] - 2026-12-09

### Correzioni
- **Esiti dei lavori: sync dei file, sync NAS e snapshot VM non mandavano l'esito** se il job aveva le notifiche su «mai» (e i successi con «solo errori»): quei tre lavori filtrano per modalità di notifica prima di arrivare al punto che manda l'esito. Ora l'esito al collettore parte sempre, prima dei filtri della mail. Trovato alla prima prova di Riccardo su una sync dei file in un'installazione.
- **Il mittente in Graylog era sovrascritto** dalla sorgente del lavoro (in un'installazione «pve-a:ZFS/vm-103-disk-0» al posto di `dapx-repl`): nel JSON i campi si chiamano ora `job_source` e `job_destination`.

## [3.29.0] - 2026-12-09

L'esito di ogni lavoro, anche riuscito, al collettore dei backup di Domarc.

### Aggiunte
- **Impostazioni › Syslog › «Esiti dei lavori verso Domarc»**: una riga `DAREPL_JOB_RESULT` (JSON, formato di Proxreporter) per ogni lavoro finito — repliche, sincronizzazioni, backup, ripristini, snapshot, NAS — con cliente, job, tipo, esito, durata, dati trasferiti, sorgente e destinazione. Va al Graylog di Domarc (predefiniti porta 4514 TCP), dove il modulo backup di Radar la legge. È **indipendente** dal syslog remoto, che resta per il Wazuh del cliente: si accendono tutti e due. Nasce spento; per accenderlo servono indirizzo e codice cliente. Pulsante «Invia un esito di prova». Perché: Riccardo, 09/12, l'installazione di un cliente deve mandare a Domarc «oltre che al loro sistema» e «anche per gli eventi di successo»; fino a qui una sola destinazione syslog, e le repliche VM riuscite non lasciavano nessuna riga.

## [3.28.5] - 2026-11-26

Il ripristino dal pannello PBS funziona.

### Correzioni
- Il ripristino dal pannello PBS falliva sempre con «can't find file»: l'inventario dà il percorso del backup senza lo storage e `qmrestore` lo vuole col prefisso. Ora si usa lo storage PBS trovato sul nodo e si antepone il prefisso (`backend/services/pbs_service.py`).

## [3.28.4] - 2026-11-26

Un PBS che non risponde non resta più «in linea»; intestazioni di sicurezza e ruoli più stretti sulle prove di connessione.

### Correzioni
- Un nodo PBS che non risponde viene segnato non in linea dopo tre giri: prima il suo stato non lo aggiornava nessuno e restava «in linea» (`backend/services/cache_service.py`, `backend/services/host_info_service.py`).
- Un nodo già non in linea si riprova solo se la sua porta ssh risponde, senza più due errori nel registro a ogni giro; i dati host di un nodo muto restano gli ultimi buoni (`backend/services/cache_service.py`).

### Sicurezza
- Intestazioni di sicurezza su ogni risposta: `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Content-Security-Policy: frame-ancestors`, e `Strict-Transport-Security` in https (`backend/services/intestazioni.py`).
- Le prove di connessione ai nodi e ai PBS e l'anteprima degli snapshot VM chiedono il ruolo «operator»: prima un «viewer» poteva far partire connessioni ssh (`backend/routers/nodes.py`, `backend/routers/recovery_jobs.py`, `backend/routers/vm_snapshot_jobs.py`).
- All'aggiornamento il database e le sue copie diventano leggibili solo da root (`update.sh`).
- Dipendenze del frontend aggiornate con `npm audit fix`: da 17 segnalazioni a 1, in uno strumento di sviluppo (`frontend/package-lock.json`).

## [3.28.3] - 2026-11-25

Chiuso un difetto di sicurezza nelle rotte degli snapshot e del ripristino; errori del backend in inglese.

### Sicurezza
- I nomi che arrivano dall'utente non entrano più in un comando ssh senza controllo. Rollback, clone ed eliminazione degli snapshot ZFS, ripristino da backup, esecuzione ed eliminazione dei job `pvesr` componevano la riga di comando con un testo libero: un utente col ruolo «operator» poteva aggiungere un secondo comando, eseguito da root sul nodo (valutazione di sicurezza del 25/11/2026, rilievo A1, trovato leggendo il codice). Ora ogni valore è accettato solo se ha la forma attesa, altrimenti la rotta risponde 400 prima di contattare il nodo; gli argomenti di `qm rollback`, `qm delsnapshot`, `vzdump` e della creazione dei job `pvesr` sono citati (`backend/services/argomenti_sicuri.py`, `backend/routers/vms.py`, `backend/routers/snapshots.py`, `backend/routers/sync_jobs.py`, `backend/routers/pve_replication_jobs.py`, `backend/routers/backup_jobs.py`, `backend/services/proxmox_service.py`).

### Aggiunte
- Con l'interfaccia in inglese anche gli errori del backend a frase fissa («Nodo non trovato», «Accesso negato», «Job non trovato» e gli altri, 138 frasi) si leggono in inglese: li traduce il frontend in un punto solo, l'intercettore delle chiamate, senza toccare il backend. Una frase che non è nel dizionario si vede com'è. Il lint del frontend fallisce se nel backend compare una frase fissa senza traduzione (`frontend/src/i18n/backend.ts`, `frontend/src/locales/backend-en.json`, `frontend/scripts/controlla-backend.mjs`, `frontend/src/services/api.ts`).

## [3.28.2] - 2026-11-25

Gli snapshot della replica nativa di Proxmox non si accumulano più sulla destinazione.

### Correzioni
- Dopo una corsa riuscita si tolgono dalla destinazione gli snapshot `__replicate_*` che alla sorgente non esistono più. Dove gira anche `pvesr`, la sorgente ne tiene uno solo per disco e lo sostituisce a ogni giro; syncoid portava sulla destinazione quello del momento e lì nessuno lo toglieva: il 25/11/2026 su un'installazione erano 1142, e la replica di una sola VM tratteneva 4,4 T per 267 G di dati. Non si tocca nient'altro (`syncoid_*`, `backup_*`, Sanoid, manuali); se l'elenco della sorgente non si legge non si cancella niente; non vale per i job ricorsivi. Il registro della corsa dice quanti ne ha tolti (`backend/services/potatura_destinazione.py`, `backend/services/sync_job_execution.py`).

## [3.28.1] - 2026-11-25

L'app risponde solo alle reti ammesse.

### Sicurezza
- L'app accetta richieste solo dalle reti ammesse e rifiuta le altre con 403 prima di arrivare alle rotte: per impostazione, reti private, loopback e VPN (100.64.0.0/10). Il 25/11/2026 un'installazione su un Proxmox con IP pubblico rispondeva a chiunque, comprese le rotte senza login. Si regola con `DAPX_ALLOWED_NETS` in `/etc/dapx-unified/dapx-unified.env` (elenco di reti, oppure `*` per togliere il filtro) (`backend/services/reti_ammesse.py`, `backend/main.py`).
- L'indirizzo di ascolto è configurabile: `DAPX_HOST` ora viene rispettato dall'unità systemd, prima era scritto fisso a `0.0.0.0` (`backend/services/dapx_systemd.py`, `install.sh`).
- `/docs`, `/redoc` e `/openapi.json` sono spenti in esercizio; si accendono con `DAPX_DOCS=true` (`backend/main.py`).
- L'installer non apre più la porta in UFW da solo e avvisa se la macchina ha un indirizzo pubblico (`install.sh`).

## [3.28.0] - 2026-11-25

Interfaccia in italiano e in inglese.

### Aggiunte

- **Selettore di lingua** in fondo al menu laterale: italiano (predefinito) o inglese. La
  scelta vale per il browser in cui la fai. I messaggi che scrive il backend (errori, esiti,
  riepilogo della pianificazione) e le e-mail restano in italiano: arrivano in una versione
  successiva.

### Modifiche

- **Interfaccia in due lingue, seconda parte**: tradotte
  tutte le viste raggiungibili dal menu: Dashboard, Repliche, job, registri, Nodi, Macchine
  virtuali (con «Ritorno all'originale», «Riallinea identità» e «Attiva DR»), impostazioni,
  snapshot VM, PBS, backup host, repliche file dati, migrazioni, Sanoid e Cluster. La vista
  Cluster, che era tutta in inglese, ora in italiano è in italiano davvero. In italiano le
  varianti dello stesso termine diventano una forma sola, come da `docs/glossario-it-en.md`:
  «Ultimo run»/«Ultima run» → «Ultima esecuzione», «Sorgente» → «Origine», «Schedule» →
  «Pianificazione», «Successo» → «Riuscito», «System Logs» → «Registri di sistema».

## [3.27.0] - 2026-11-24

Ritorno all'originale dalla replica, e primo pezzo dell'interfaccia in due lingue.

### Aggiunte

- **Impianto per l'interfaccia in due lingue** (italiano e inglese; Riccardo, 24/11: «serve
  l'inglese»). Finora non esisteva nessun sistema di traduzione: ~2.400 testi scritti a mano
  nei componenti, un quarto dei quali già in inglese per caso. Entrano `vue-i18n`, i file
  `frontend/src/locales/{it,en}.json`, una funzione sola per date e numeri
  (`frontend/src/utils/formato.ts`) e un controllo, dentro `npm run lint`, che fallisce se
  una chiave manca in una delle due lingue. Italiano predefinito e di ripiego. Il selettore
  di lingua resta **nascosto** finché le viste non sono tradotte: per chi usa l'appliance
  non cambia quasi niente: `lang="it"` nella pagina (prima dichiarava inglese) e tre voci
  di menu uniformate all'italiano («Macchine virtuali», «Registri di sistema», «Backup
  configurazione»). Tradotti finora menu, accesso, finestre di conferma, notifiche ed
  editor della pianificazione; il glossario è in `docs/glossario-it-en.md`.

- **Ritorno all'originale** (scheda nel dettaglio VM della replica, sotto «Identità
  replica»). Quando una replica è stata accesa al posto dell'originale, il sistema riporta la
  produzione sulla VM originale coi dati aggiornati della replica, in due tempi:
  «Prepara» a replica accesa (disco vecchio dell'originale rinominato in
  `dapx-vecchio-…`, mai cancellato, e copia syncoid replica → origine) e «Completa»
  con fermo breve (spegnimento della replica, ultimo syncoid, configurazione
  dell'originale riscritta, accensione e controllo; se l'originale non risponde la
  si spegne e si riaccende la replica). In un'installazione il 24/11 il ritorno del centralino fatto a
  mano ha lasciato la VM isolata tre minuti, perché la configurazione della replica
  portava il bridge della destinazione: per questo a ogni corsa il job ora salva la
  configurazione dell'originale (nome, rete, onboot, tag, uuid) e al ritorno
  valgono quei valori. Con un ritorno aperto la replica normale di quella VM non
  parte: riporterebbe indietro il disco della replica che sta lavorando.

### Correzioni

- **«Attiva DR» ricodificava la descrizione della replica** a ogni attivazione
  (`%3A` diventava `%253A`): alla seconda volta l'identità non si leggeva più e la
  scheda «Identità replica» spariva. Trovato nella prova del ritorno a Domarc il
  24/11. Ora la descrizione si legge e si riscrive in chiaro.

## [3.26.0] - 2026-11-24

Migliorie dopo la verifica delle due installazioni del 24/11.

### Aggiunte

- **Recupero all'avvio delle corse saltate** (Impostazioni → Generale → Scheduler,
  spento di default). In un'installazione il container è rimasto spento dal 12 al 24/11: alla
  ripartenza ogni job ha aspettato il suo prossimo orario, quello settimanale
  un'altra settimana. Con l'opzione accesa, nei primi cinque minuti dopo l'avvio
  un job che ha saltato l'ultimo orario parte subito, una volta; un job mai
  partito no. Le repliche restano sotto il tetto di `DAPX_MAX_REPLICHE`.

### Correzioni

- **Un nodo che non risponde non svuota più la cache delle sue VM.** «Elenco
  vuoto» e «nessuna risposta» erano la stessa cosa, e le VM in cache venivano
  cancellate fino al giro dopo.
- **Lo stato «in linea» dei nodi lo aggiorna il giro periodico**: in linea alla
  prima risposta, non in linea dopo tre giri senza. Prima lo scriveva solo il
  «Test» a mano.
- **`update.sh` tiene le ultime 10 copie** del database e del file d'ambiente e
  limita il journal a 200 MB (a Domarc 36 copie, in un'installazione 502 MB di journal). La
  rotazione parte dall'aggiornamento successivo a questo.
- Frontend: `npm run lint` e `npm run build:check` di nuovo verdi.

## [3.25.0] - 2026-11-24

Richieste di Riccardo del 24/11 dopo la verifica delle due installazioni.

### Aggiunte

- **Syslog remoto** (Impostazioni → Syslog remoto, solo amministratori). Manda tutto
  il log tecnico a un collettore come Wazuh: indirizzo, porta, UDP o TCP, una riga
  JSON per evento. Nasce spento, si applica senza riavvio, e un collettore spento o
  lento non ferma il servizio: gli errori di invio si contano e si leggono nella
  stessa scheda. «Invia riga di prova» funziona anche prima di salvare.
- **«Riallinea identità»** nella scheda Info di una replica registrata prima della
  3.22.0. Quelle repliche hanno ancora l'UUID SMBIOS della sorgente (a Domarc 9 su
  9) e possono avere l'avvio automatico: il comando scrive UUID e vmgenid derivati,
  avvio automatico spento e gli originali nella descrizione. Solo a replica spenta e
  con il DR non attivato; se la sorgente non si legge non scrive niente.
- **Avviso «repliche con avvio automatico attivo»**, ogni 6 ore, una mail al giorno
  per le stesse VM. Una replica che parte da sola al riavvio del nodo sale con MAC
  e IP della produzione.

## [3.24.5] - 2026-11-24

Correzioni nate dalla verifica delle due installazioni del 24/11.

### Correzioni

- **Il backup della configurazione non fallisce più con un messaggio vuoto.** `tar`
  esce con 1 quando un file cambia mentre lo legge (capita con `/etc/pve`) e il suo
  stderr veniva buttato: a Domarc pve-4 ha dato tre «Errore creazione backup:» in
  14 giorni senza dire perché. Ora l'uscita 1 con archivio non vuoto è un avviso nel
  log; ogni altro errore riporta il codice di uscita e il messaggio del nodo.
- **La pulizia del registro di audit funziona.** Cancellava per una colonna
  `timestamp` che non esiste (è `created_at`): non ha mai tolto una riga.
- **I PBS non vengono più interrogati come nodi PVE.** L'aggiornamento della cache
  chiedeva loro l'elenco delle VM: circa 1900 avvisi a settimana a Domarc.
- **Un percorso illeggibile è un 404, non un 500.** Una scansione con byte nulli nel
  percorso produceva «Unhandled exception» con traceback.
- **`last_check` dei nodi si aggiorna a ogni giro riuscito**, non solo col «Test» a mano.

### Aggiunte

- **`/api/health` porta il conto dei job falliti** (`jobs`: repliche fallite, massimo
  di fallimenti di fila, ultima corsa riuscita). Lo stato non cambia: serve a chi
  controlla da fuori. A Domarc un job falliva da 50 giorni con «healthy».

## [3.24.4] - 2026-11-08

### Correzioni

- **Il riepilogo dice «Saltato: disco precedente fallito» invece di «Non partito».**
  I dischi di una VM si replicano in fila e la fila si ferma al primo fallito: in un'installazione
  il disco 0 della VM 114 è rimasto fermo dal 27/10 all'8/11 e il riepilogo lo
  chiamava «non partito», come un guasto dello scheduler.
- **«VMID già in uso» non è più «Registrazione VM fallita» se la VM è la replica.**
  Si legge la config della VM esistente: se contiene già il disco del job la nota è
  «già registrata», altrimenti «VMID occupato da un'altra VM».

## [3.24.3] - 2026-11-08

### Correzioni

- **Al massimo 4 repliche insieme, le altre in coda.** Ogni replica tiene una
  connessione al database per tutto il trasferimento: l'8/11 in un'installazione dodici VM
  rilanciate insieme hanno esaurito il pool (5 + 10), cinque non sono mai partite,
  il «Esegui» del backup config ha dato 500 e la registrazione della replica della
  VM 117 è saltata. Ora chi supera il tetto aspetta prima di aprire la connessione;
  `DAPX_MAX_REPLICHE` nel file d'ambiente lo cambia.
- **Una replica di gruppo che si interrompe lo dice nel log.** Prima moriva in
  silenzio: niente riga nel registro, niente errore nel journal.

## [3.24.2] - 2026-11-08

### Correzioni

- **Le chiavi SSH del cluster non si perdono più.** Il 06/11 in un'installazione il file
  `/etc/pve/priv/authorized_keys` (condiviso dai tre nodi) è rimasto senza la chiave
  dell'orchestratore e senza quella di pve-c: repliche e backup della configurazione
  fermi per due giorni. Ogni corsa di ogni job riscriveva l'intero file, con un tmp dal
  nome fisso e senza serializzazione; con più job insieme una corsa leggeva il file mentre
  un'altra lo troncava. Ora: se la chiave c'è già il file non si tocca, se manca si
  aggiunge in coda, si riscrive solo per togliere una voce vecchia e solo se il conteggio
  delle righe torna; tutte le modifiche passano da un lock unico.
- **Un errore SSH si chiama errore SSH.** Il controllo del dataset sorgente diceva
  «Dataset sorgente non trovato» e il backup config «Nessun file di configurazione
  trovato» anche quando il nodo non rispondeva per un accesso negato: ora il messaggio
  dice «Accesso SSH a <host> fallito».

## [3.24.1] - 2026-10-06

### Modifiche

- **Il destinatario predefinito delle notifiche e' `proxmox@domarc.it`.** Prima
  una installazione nuova partiva senza destinatario e le mail non partivano
  finche' qualcuno non lo scriveva; due installazioni erano finite su una
  casella sbagliata. Ora `smtp_to` nasce con il default (`DEFAULT_SMTP_TO`) e,
  all'avvio, viene riempito se e' vuoto. Un valore gia' impostato non si tocca
  mai. Il segnaposto del campo in Impostazioni mostra lo stesso indirizzo.
  Sostituisce la regola del 21/07 «nessun default committato» per i destinatari.

## [3.24.0] - 2026-09-22

### Correzioni

- **Lo scheduler non muore più in silenzio.** Su un'appliance il loop si è
  bloccato il 21/09 alle 15:52 dentro un SSH a un nodo (connessione mezza
  morta durante una tempesta di rete: `recv_exit_status()` non ha timeout) e
  per nove ore non ha fatto niente — niente corse, niente cache, niente
  errori — mentre `/api/health` diceva `scheduler: running`. Ora ogni check
  del giro ha un tetto (`SchedulerService.CHECKS`, `asyncio.wait_for`): se
  non finisce si logga `ERROR` e il giro prosegue; due scadenze di fila →
  `warning` sulle notifiche (uno al giorno per check). A fine giro un
  battito (`last_tick`, `SystemConfig scheduler_last_tick`); `/api/health`
  lo espone e risponde 503 `degraded` con `scheduler: stale (N min)` se ha
  più di dieci minuti. Documento: `docs/vita-dello-scheduler.md`.
- **Le connessioni SSH non restano appese.** Keepalive paramiko (30 s) e
  TCP (`SO_KEEPALIVE`, `TCP_USER_TIMEOUT` 120 s) al connect, `auth_timeout`
  30 s, e l'attesa dell'esito di un comando controlla a passi che il
  trasporto sia vivo: se è caduto il comando torna con errore di trasporto
  invece di bloccare il thread per sempre. Un comando lungo e vivo (una
  replica di ore) non viene toccato. (`services/ssh_service.py`)

## [3.23.1] - 2026-09-22

### Correzioni

- **Falso allarme «UUID SMBIOS duplicati» sulle repliche con sezioni
  snapshot.** Il controllo leggeva tutte le righe `smbios1:` di ogni `.conf`,
  comprese quelle dentro le sezioni `[snapshot]`: in una replica registrata
  prima della 3.22.0 e corretta a mano con `qm set` quelle sezioni portano
  ancora l'uuid della sorgente, e il primo giro in un'installazione ha segnalato due
  coppie (9104, 9115) che non lo erano — la sezione principale era a posto.
  Ora conta solo la prima riga per file (`grep -m1`, e il parser tiene la
  prima occorrenza), come fa Veeam. (`services/uuid_duplicati.py`,
  `services/replica_identity.py`)

## [3.23.0] - 2026-09-22

### Aggiunte

- **Il job segue la VM.** Un job di replica partiva sempre dal nodo
  registrato alla creazione; se la VM era migrata (a mano o per HA) cadeva
  su «dataset does not exist» senza dire perché. Ora prima di ogni corsa si
  chiede al cluster dove sta la VM (`services/vm_locator.py`, una chiamata
  per cluster al minuto) e, se il nodo nuovo è censito, raggiungibile e ha
  il dataset, si parte da lì e il job lo ricorda su tutti i dischi del
  gruppo. Se la VM sta dove non si può replicare (nodo non censito, dataset
  assente, nodo di destinazione) la corsa **non parte** e lo dice in chiaro;
  se il cluster non risponde si usa il nodo registrato e lo si scrive nel
  log. Vale anche per la registrazione post-sync. Documento:
  `docs/il-job-segue-la-vm.md`.
- **Replica completa dopo una migrazione live.** I dischi copiati con
  drive-mirror non portano gli snapshot ZFS: syncoid si rifiuta («no
  snapshots matching»). Di default la corsa fallisce con il motivo in chiaro
  e il job viene segnato (`sync_jobs.richiede_replica_completa`, badge
  «replica completa richiesta»); «Esegui» chiede conferma e lancia la corsa
  con `--force-delete` per quella volta sola (`?replica_completa=true` sulle
  rotte di run). Opzione per job `resync_dopo_migrazione` (spenta di
  default) per ripartire da soli. Migrazione in `update_db_schema.py`.

### Correzioni

- **Il JobLog di una corsa restava `started` e perdeva l'errore.** Dopo aver
  scritto `status`/`message`/`error`, `execute_sync_job_task` faceva
  `refresh(log_entry)` per rileggere l'output del callback di avanzamento;
  con `autoflush=False` il refresh scartava quelle modifiche. Il log veniva
  «corretto automaticamente» dalla riconciliazione al giro dopo, ma l'errore
  leggibile era perso — è il motivo per cui i fallimenti arrivavano
  criptici. Ora si flusha prima del refresh; prova di regressione in
  `tests/test_joblog_stato_sopravvive_al_refresh.py`.

## [3.22.0] - 2026-09-21

### Correzioni

- **La replica nasceva con lo stesso uuid SMBIOS della produzione, e Veeam
  escludeva la produzione dal backup.** `register_vm` copiava la config della
  sorgente cambiando solo nome, storage, CPU e rete: `smbios1`, `vmgenid`,
  `onboot` e le sezioni `[snapshot]` restavano identici. Veeam Backup for
  Proxmox riconosce le VM dal BIOS UUID e, trovandone due uguali, esclude la
  **sorgente** («Another VM in the cluster or node has the same BIOS ID»):
  su un cluster in esercizio erano fuori backup 12 VM di produzione, una per
  replica, e tre repliche con `onboot: 1` ereditato sarebbero partite da sole
  al riavvio del nodo DR con lo stesso MAC e IP. Ora la replica porta un uuid
  **derivato** dalla sorgente (`uuid5(orig, "dapx-replica")`, deterministico:
  ri-registrare dà lo stesso file), un `vmgenid` diverso, `onboot: 0` sempre,
  nessuna sezione snapshot, e gli originali nella `description` (`smbios1
  originale: uuid=…`). La trasformazione è una funzione pura
  (`prepara_config_replica`, `services/replica_identity.py`) con prove
  invarianti viste fallire sul codice vecchio
  (`tests/test_register_vm_identity.py`). Documento: `docs/identita-replica.md`.

### Aggiunte

- **«Attiva DR»** (`POST /api/vms/node/{node_id}/vm/{vmid}/activate-dr`,
  pulsante nel modale Info della replica): ripristina sulla replica l'uuid
  della sorgente prima di avviarla al suo posto. Chiede di scrivere `ATTIVA`,
  rifiuta se la sorgente risulta ancora accesa (salvo forza), **non avvia la
  VM**; l'originale si legge dalla description della replica — vale anche per
  le repliche corrette a mano prima di questa versione — e in seconda
  battuta dal job (`sync_jobs.source_smbios_uuid`, `source_vmgenid`,
  `replica_smbios_uuid`, colonne nuove in `update_db_schema.py`).
- **Controllo «UUID duplicati»** ogni 6 ore: una lettura per nodo Proxmox
  censito, alert `warning` sul canale di «replica in ritardo» con le coppie
  di VM che condividono l'uuid (cooldown 24 h, coppia nuova segnalata subito).
  `services/uuid_duplicati.py`, `SchedulerService._check_uuid_duplicati`.

## [3.21.3] - 2026-09-13

### Correzioni

- **La chiave dell'orchestratore spariva dal nodo di destinazione.** Per
  installare la chiave dell'executor, `syncoid_service` faceva
  `awk … > tmp && mv tmp ~/.ssh/authorized_keys`. Su Proxmox quel file è un
  **link simbolico** a `/etc/pve/priv/authorized_keys`, condiviso dal cluster:
  il `mv` lo sostituiva con un file normale, scollegato dal cluster, e da lì
  in poi il nodo non riconosceva più la chiave dell'appliance
  («Authentication failed», il nodo di destinazione di un cliente dal 9 settembre). Ora si scrive
  **attraverso** il link (`cat tmp > file`). Sul nodo colpito il link va
  ripristinato a mano: `ln -sf /etc/pve/priv/authorized_keys
  /root/.ssh/authorized_keys` (prima di farlo, verificare che il file
  staccato non contenga chiavi assenti nel cluster).
- **Backup della configurazione host che non partivano mai.** La pagina
  proponeva «Giornaliero» e «Settimanale» salvando le parole `daily` e
  `weekly` al posto di un cron; lo scheduler le scartava a ogni avvio
  («Cron non valido 'daily'») e il job restava fermo senza fallire — in un'installazione
  tre nodi con backup di luglio e agosto. Ora: la pagina manda cron veri
  (`0 1 * * *`, `0 1 * * 0`) e li mostra in chiaro; l'API rifiuta con 422
  una pianificazione che non sia un cron; la migrazione
  (`migra_schedule_legacy`) converte le parole già salvate, scaglionando i
  giornalieri di dieci minuti (01:00, 01:10, 01:20…).

### Note operative

- Sui nodi con OpenSSH ≥ 9.8 (Proxmox 9) è attivo `PerSourcePenalties`: una
  raffica di connessioni fallite mette la sorgente in penalità e `sshd`
  rifiuta anche quelle buone. Conviene esentare l'appliance con un drop-in
  `/etc/ssh/sshd_config.d/01-dapx-repl-exempt.conf` contenente
  `PerSourcePenaltyExemptList <ip-appliance>` (prefisso `01-`: in `sshd`
  vince la prima riga letta).

## [3.21.2] - 2026-09-13

### Correzioni

- **Tempesta SSH verso il nodo di destinazione, che faceva fallire le proprie
  repliche.** In un'installazione l'appliance apriva ~2.000 connessioni SSH fallite l'ora
  verso la destinazione: `sshd` raggiungeva `MaxStartups` e scartava a caso — le
  registrazioni delle VM replicate («Registrazione VM fallita: Error reading
  SSH protocol banner» su ogni run), i dischi successivi al primo fallito di
  un gruppo (VM-109 ferma dal 5/9), e perfino il proxy interno del cluster
  Proxmox verso quel nodo. Due cause, corrette entrambe:
  1. `reconcile_pending_vm_registrations` (ogni 2 min) faceva `test -f` sul
     conf della VM e leggeva lo **stdout vuoto di un comando fallito per
     trasporto** come «la VM non è registrata», lanciando una registrazione
     — decine di comandi SSH — a ogni giro. Adesso solo l'uscita `1` di
     `test -f` vale «manca»; tutto il resto è «non so» e si rimanda.
  2. `SSHService._get_client` lasciava che sei thread riaprissero **insieme**
     la stessa connessione caduta. Adesso la riconnessione è una per host
     (lock per host: gli altri aspettano e riusano) e dopo un connect fallito
     l'host resta in **quarantena 60 s**: le chiamate falliscono subito senza
     toccare la rete, e senza gridare nel log.
  Sei prove in `tests/test_ssh_storm_2026_09_13.py`, viste fallire prima.
- **Unit systemd**: le due `Environment="DAPX_*"` venivano accodate in fondo al
  file, cioè sotto `[Install]`, dove systemd le ignorava con un warning a ogni
  avvio; ora stanno in `[Service]`. E `StandardOutput=append:<file>` aveva
  prodotto un `dapx-unified.log` da **934 MB** che nessuno ruotava: stdout e
  stderr vanno al journal (anche in `install.sh`), che ruota da solo. I log
  applicativi (`dapx.log`, `dapx-errors.log`) restano dov'erano.
- La nota «Registrazione VM fallita» non si accoda più al messaggio del job a
  ogni tentativo di riconciliazione.

### Modifiche

- **Allarme «replica in ritardo» leggibile per i job che non girano ogni
  giorno.** Prima: «VM-109: 1 slot saltati, ritardo 189.6h, ultima run
  2026-09-05T17:02:59, prossima 2026-09-14T17:00:00» — orari UTC in ISO,
  nessuna cadenza, nessun disco. Ora, in ora locale: «VM-109 (VMID 109) —
  ogni lunedì, giovedì e sabato alle 19:00 · atteso sab 12/09 19:00 · 3 slot
  saltati · ultima replica sab 05/09 19:02 (7 giorni fa) · prossimo lun 14/09
  19:00 · dischi fermi: scsi2, scsi3». Il gruppo porta `expected_slot`,
  `overdue_disks` e `overdue_last_run`.
- Il ri-allarme per gli stessi gruppi passa da **ogni 6 ore a una volta al
  giorno** (un settimanale in ritardo mandava 28 mail prima del suo slot);
  un gruppo **nuovo** in ritardo si segnala subito, cooldown o no
  (`replication_overdue_last_alert_keys` in `system_config`).

## [3.21.1] - 2026-09-08

### Correzioni

- **«Aggiornamento disponibile» verso una versione più VECCHIA.** La pagina
  Aggiornamenti Sistema dell'appliance mostrava «Versione attuale 3.21.0 →
  Ultima versione 3.20.16» con il badge verde acceso. Nessuno dei due numeri
  era sbagliato: il confronto lo era. La riga diceva
  `update_available = current != available`, cioè **«diverso»** invece di
  **«più nuovo»**, quindi qualunque scarto accendeva l'invito ad aggiornare —
  compreso quello di un'installazione più avanti del pubblicato, e compresa la
  risposta `rate_limit` che GitHub manda quando l'API è satura (l'UI arrivava a
  proporre l'aggiornamento «alla versione rate_limit»). Adesso il confronto è
  numerico su `major.minor.patch`: aggiornamento **solo** se la pubblicata è
  maggiore. Il caso opposto ha un badge suo, ambra — *«Installata più recente
  della pubblicata»* — perché è il sintomo di un rilascio lasciato a metà, non
  di un aggiornamento. Tredici test lo tengono fermo, incidente in testa al
  file: `backend/tests/test_updates_version_compare.py`.
  Come stringhe, per inciso, `3.20.9` risultava più recente di `3.20.16`: lo
  stesso confronto avrebbe sbagliato anche nel verso giusto.

### Modifiche

- **Rilascio 3.21.0 chiuso davvero.** Il commit di release era su `main` ma il
  tag `v3.21.0` non esisteva e la GitHub Release non era mai stata creata: è
  per questo che l'appliance leggeva 3.20.16 come «ultima versione». Tag e
  release creati a posteriori sul commit `ef02b0a`. Allineate anche le due
  versioni rimaste indietro in quel rilascio — `backend/main.py` (FastAPI e
  `/api/health`) e `frontend/package.json`, ferme a 3.20.16 — che sono i punti
  3, 4 e 5 dei cinque elencati in `CLAUDE.md`.

## [3.21.0] - 2026-09-08

> Nota per chi rilascia: la versione vive in **due** file, `version.json`
> nella radice (quello che vince) e `backend/version.json`. Vanno aggiornati
> insieme, altrimenti l'API `/updates` può riportare una versione vecchia se
> il primo non è raggiungibile. Da unificare.

### Correzioni

- **Allarme falso: sei repliche puntuali dichiarate «non partite».** La regola
  introdotta lo stesso giorno diceva «pianificato + zero esecuzioni in 24 ore =
  fermo», e per un job **settimanale** è vera sei giorni su sette. Il primo
  riepilogo generato sui dati veri ha gridato al guasto su vm-a, vm-b,
  vm-c e vm-d — repliche del lunedì, del mercoledì e del venerdì, tutte
  arrivate sul loro slot. Adesso «fermo» lo decide `check_job_overdue`, che il
  progetto aveva già, usa il cron in **ora locale** e dice la cosa giusta:
  *in ritardo se l'ultima corsa è precedente all'ultimo slot atteso*. Due
  definizioni di «in ritardo» nello stesso applicativo prima o poi si
  contraddicono, e un test lo impedisce.

### Aggiunte

- **Una replica non è fallita al primo colpo: si riprova dopo un'ora.**
  `syncoid` cade anche per un «dataset is busy» o uno snapshot ancora in
  corso, cose che un'ora dopo non ci sono più. Ora un fallimento programma una
  **riprova automatica**, e il job si dichiara fallito — con mail e riga rossa
  nel riepilogo — solo se **non passa nemmeno alla riprova**. Se rientra, il
  riepilogo lo segna «Riuscita alla riprova»: non è un guasto, ma resta
  scritto, perché un job che ogni notte fallisce e rientra alla seconda è un
  problema che sta maturando.
  I tre campi che governano tutto questo — `retry_on_failure`, `max_retries`,
  `retry_delay_minutes` — erano nel database di ogni job e nelle API **dal
  primo giorno, e nessun servizio di esecuzione li leggeva**: configurazione
  promessa e mai applicata. Adesso li legge lo scheduler. I valori predefiniti
  passano da «15 minuti, 3 tentativi» a **«60 minuti, 1 tentativo»**; la
  migrazione aggiorna solo i job rimasti ai vecchi predefiniti, così chi ha
  scelto a mano un'attesa diversa se la tiene.
  Il numero di tentativo finisce in `JobLog.attempt_number` (colonna che
  c'era da sempre e nessuno valorizzava): è così che il riepilogo distingue
  una replica riuscita al primo colpo da una rimessa a posto dalla riprova,
  senza inventare un secondo posto dove tenere quello stato.
- **Backup della configurazione host: pianificato su tutti e quattro i nodi.**
  Non era rotto — non era **mai stato pianificato**: il job «Backup Config»
  esisteva dal 29 aprile con `schedule = None` ed era partito una volta sola,
  a mano, il 3 maggio. Copriva inoltre il solo pve-1, cioè un nodo su
  quattro. Creati i job per pve-2/3/4 e messo un orario notturno
  scaglionato di dieci minuti (01:00, 01:10, 01:20, 01:30), retention 7 come
  quello esistente. Verificato eseguendone uno davvero su pve-4: riuscito,
  239 KB, con la sua riga in `job_logs`.


- **Un SMTP giù alle 8:00 costava il riepilogo dell'intera giornata.** Lo
  scheduler segnava la giornata come «fatta» appena aveva *provato* a mandare
  il riepilogo: `send_daily_summary` restituisce `sent: True` non appena decide
  di provarci, e l'esito vero sta dentro `channels`. Finché i job mandavano
  posta per conto loro si sopravviveva; ora che il riepilogo è l'unico
  messaggio che arriva, perderlo vuol dire non sapere niente per 24 ore. Adesso
  la giornata si chiude solo se **almeno un canale** ha accettato il messaggio;
  altrimenti si riprova al giro dopo, fino a cinque volte, e poi si lascia un
  ERROR nel registro invece di tacere.
- **Il cancello dei test era rosso da settimane, per quattro motivi diversi**,
  e tutti e quattro erano **test rimasti indietro rispetto al prodotto**:
  - lo scheduler: il test pretendeva le 02:00 «giuste» mentre dalla 3.20.10 il
    cron si legge in ora locale e il valore restituito è UTC (d'estate,
    mezzanotte). L'attesa adesso si costruisce dal fuso invece di essere un
    numero scritto a mano, così resta vera anche d'inverno;
  - il piano di replica file: un test che pretendeva una tappa `rsync` **e**,
    tre righe sotto, che il piano fosse `rclone_sync` — aggiornamento lasciato
    a metà quando è entrato rclone. Diviso in due test, uno per strada;
  - la replica file in errore: il test faceva `db.refresh()` su una sessione
    che il codice, giustamente, chiude nel `finally`. Adesso rilegge dal
    database, che è anche una verifica più forte;
  - gli snapshot VM: il test pretendeva l'avviso `pvesr` che la 3.20.12 aveva
    tolto di proposito. Adesso tiene ferma la decisione (nessun avviso per
    esecuzione), così il rumore non rientra per sbaglio.

  Nessuno dei quattro nascondeva un difetto del prodotto, ma un cancello che si
  sa rosso smette di essere un cancello: erano rossi anche i test nuovi e
  nessuno se ne sarebbe accorto.
- **Con l'impostazione predefinita arrivava una mail per ogni job, non il riepilogo.**
  Il menu «Quando notificare» offriva «Riepilogo giornaliero» come opzione
  predefinita, ma il codice la trattava come «manda una mail subito per questo
  job, al massimo una al giorno se è andata bene». Siccome il riepilogo
  giornaliero partiva comunque, chi non aveva toccato niente riceveva **tutte
  e due le cose**: una mail per replica più il riepilogo. Adesso «solo nel
  riepilogo giornaliero» fa quello che dice — nessuna mail immediata, nemmeno
  per i fallimenti. Chi vuole l'avviso al volo su un guasto ha l'opzione
  «Riepilogo + mail subito se fallisce». L'unica notifica che continua a
  partire da sola è l'allarme «replica in ritardo», che segnala una replica
  **non avvenuta**: domattina sarebbe troppo tardi.
- **Un job pianificato che non partiva più risultava «tutto a posto».** Nel
  riepilogo lo stato veniva dall'ultima esecuzione: un job fermo da tre giorni
  mostrava l'esito (riuscito) di tre giorni prima, in verde. Per un impianto di
  backup è il guasto peggiore, perché non produce nessun errore da leggere.
  Adesso ha uno stato suo, **«Non partito»**, in ambra, e viene messo in cima
  alla sua sezione. I job manuali non sono toccati: nessuno si aspetta che
  partano da soli.
- **Notifiche dei job di recovery: errore a ogni invio.** Il codice leggeva
  `job.notify_mode` su `RecoveryJob`, che quella colonna non ce l'ha (ha
  `notify_on_each_run`): ogni recovery con la notifica accesa sollevava
  `AttributeError` invece di mandare la mail. Cinque punti corretti in
  `recovery_job_execution.py`.

### Modifiche

- **Le mail sono state rifatte perché si leggano sul telefono.** Erano una
  tabella a sei colonne (il riepilogo) e un fascicolo lungo con due riquadri
  affiancati (la notifica del singolo job); su uno schermo stretto entrambe si
  accartocciavano e le cose fondamentali — che cosa, quando, com'è finita —
  finivano annegate. Adesso ogni attività è **impilata**: una riga di
  intestazione e i dettagli sotto, mai in colonne.
- **Il riepilogo giornaliero è raggruppato per tipologia**, con le sigle
  dell'impianto: REPL-VM, SNAPSHOT, DATI, NAS, BACKUP, RECOVERY, HOST,
  MIGRAZIONE. In cima quattro numeri (esecuzioni, riuscite, fallite, durata)
  rispondono in due secondi; dentro ogni tipologia i guasti vengono per primi e
  la barra colorata a sinistra diventa rossa, così si trova il problema
  scorrendo il margine. Compaiono solo le tipologie che hanno job configurati.
  Una mail per installazione, col nome dell'impianto (`cluster_name`)
  nell'oggetto.
- **«Nessuna notifica» esclude il job anche dal riepilogo** — è quello che
  «Mai» promette. Il suo nome resta però in coda alla mail («1 job escluso
  dalle notifiche: …»): silenzioso non vuol dire invisibile.
- **Ogni mail viaggia anche in testo semplice** (multipart), per chi legge da
  orologio, da lettore di schermo o dall'archivio. Il messaggio Telegram del
  riepilogo usa gli stessi gruppi ma elenca **solo ciò che non va**: un elenco
  di trenta job su Telegram non lo legge nessuno.
- **Nuovo strumento `backend/scripts/notifiche_stato.py`** (sola lettura, si
  lancia su un impianto in esercizio): dice quali job mandano ancora una mail a
  ogni esecuzione — nessuna migrazione li tocca, è una scelta di chi li ha
  configurati — e quali sono esclusi da tutto, riepilogo compreso.
- **La mail di prova dell'SMTP ha la stessa veste delle altre**, così chi
  configura le notifiche vede subito che aspetto avranno davvero.


## [3.20.16] - 2026-07-30

### Correzioni
- **Replica diretta rsync in errore su trasferimenti grandi** ("Separator is not found, and chunk exceed the limit"): il motore `direct_rsync` leggeva l'output di rsync con `readline()` (limite 64KB dello StreamReader asyncio), ma `--info=progress2` aggiorna l'avanzamento con `\r` senza `\n`, accumulando byte tra due `\n` su file/cartelle grandi fino a superare il limite e far fallire il job (dopo ore di copia). Ora l'output è letto a **chunk** trattando `\r` e `\n` come fine-riga: nessun accumulo oltre il limite (`services/nas_sync/engine_direct_rsync.py`).

## [3.20.15] - 2026-07-30

### Correzioni
- **Falsi alert "Replica in ritardo"**: il check di salute replica valutava i cron in **UTC** mentre lo scheduler li valuta in **ora locale** (Europe/Rome, fix "ora locale") → lo slot atteso risultava sfasato di N ore e job regolarmente eseguiti venivano segnalati "in ritardo" (es. job `0 2` eseguito alle 02:00 locali = 00:00 UTC, ma il check si aspettava lo slot 02:00 UTC). Introdotto il modulo condiviso `cron_tz` per la valutazione cron in ora locale, usato dal health-check (`services/cron_tz.py`, `services/replication_health_service.py`); aggiornato il test relativo.

## [3.20.14] - 2026-07-29

### Correzioni
- **CRITICO — run di replica (nas-sync/file-replication) rotti da una regressione della 3.20.10**: il campo `JobLog.triggered_by` è un FK Integer a `users.id`, ma il fix "scheduled/manual" della 3.20.10 ci scriveva una stringa ("manual"/"scheduled") → l'INSERT del JobLog falliva con `FOREIGN KEY constraint failed`, l'handler d'errore andava in `PendingRollbackError` e lasciava il job con `current_status='running'` a vita (UI senza informazioni). Introdotta una colonna dedicata **`trigger_source`** (String) usata al posto del FK, con migrazione idempotente (`database.py`, `update_db_schema.py`, `services/nas_sync/execution.py`, `services/file_replication/file_replication_execution.py`).
- **Handler d'errore robusto**: aggiunto `db.rollback()` prima del reset di stato negli handler di errore di nas-sync e file-replication, così un flush fallito non lascia più il job bloccato su 'running'.

## [3.20.13] - 2026-07-29

### Correzioni
- **Job "Repliche file dati" (file-replication) bloccati su "running" dopo un riavvio**: se il servizio veniva riavviato mentre un job file-replication era in esecuzione (es. durante un update), il job restava con `current_status='running'` per sempre e l'UI non mostrava più alcuna informazione (né progresso né esito). Aggiunta la **riconciliazione allo startup** (`reconcile_stale_running_jobs`) che segna come `failed` i job "running" senza run in memoria — allineando file-replication a nas-sync e vm-snapshot che già la avevano (`services/file_replication/file_replication_execution.py`, `main.py`).

## [3.20.12] - 2026-07-29

### Aggiunte
- **Rollback snapshot VM: resync pvesr automatico.** Dopo un rollback su una VM con replica pvesr attiva, dapx forza subito il resync dei job pvesr del guest (`pvesr schedule-now` sul nodo sorgente), riportando valida la replica DR senza attendere lo slot successivo (`services/pve_sr_discovery.py::trigger_pvesr_resync`, `routers/vms.py`). Non-bloccante: se il resync non parte (es. job orfano), il rollback resta comunque eseguito e l'esito è riportato in UI (`components/vm-snapshot/VmSnapshotBrowserModal.vue`).

### Modifiche
- **Avviso pvesr più accurato e meno rumoroso** nel modulo Snapshot VM: rimosso il testo impreciso ("pvesr può rimuovere snapshot non suoi"); ora chiarisce che gli snapshot **convivono** con pvesr e che solo un eventuale **rollback** rifà la replica (resync automatico). Tolto l'avviso per-run alla creazione snapshot, che era solo rumore (`components/vm-snapshot/VmSnapshotJobModal.vue`, `services/vm_snapshot/execution.py`).

### Documentazione
- Spec della strategia coerente a 3 livelli (snapshot ZFS = recovery veloce · pvesr = DR · PBS = archivio) (`docs/superpowers/specs/2026-07-29-snapshot-pvesr-coerenza-design.md`).

## [3.20.11] - 2026-07-29

### Modifiche
- **Creazione job replica: pianificazione in formato umano.** I modali "Nuovo job" di *Repliche file dati* (NAS→NAS e QNAP WORM) ora usano l'editor di schedulazione amichevole — preset **Manuale / Orario / Ogni N ore / Giornaliero / Settimanale / Ogni N giorni / Mensile / Avanzato** con anteprima delle prossime esecuzioni in ora locale — al posto del campo **cron grezzo** (`components/nas-sync/NasSyncJobModal.vue`, `components/file-replication/FileReplJobModal.vue`). Il cron viene generato automaticamente; i job esistenti salvati solo come cron si aprono in modalità "Avanzato" preservando l'orario impostato.

## [3.20.10] - 2026-07-29

### Correzioni
- **Schedulazione job di replica (rsync/file) — affidabilità e visibilità**:
  - I cron sono ora valutati in **ORA LOCALE** (default `Europe/Rome`, override con `DAPX_SCHEDULER_TZ`) invece che in UTC: un job impostato alle "02:00" parte alle 02:00 locali (prima partiva alle 02:00 UTC = 04:00 locali). Storage e confronti interni restano in UTC (`services/scheduler.py`).
  - `next_run_at` viene ora **persistito nel DB** per i job nas-sync e file-replication, così l'UI mostra il prossimo run (prima era sempre vuoto → sembrava "non schedulato") (`services/scheduler.py`).
  - `triggered_by` (scheduled/manual) valorizzato nei `JobLog` così l'UI distingue i run schedulati da quelli manuali (`services/nas_sync/execution.py`, `services/file_replication/file_replication_execution.py`).
  - **du iniziale automatico** alla creazione di un job nas-sync con sorgente SSH: dimensioni cartelle e progresso reale al primo sync senza cliccare "Catalogo du" (`routers/nas_sync_jobs.py`).
  - Un cron **non valido** non manda più in errore lo scheduler a ogni tick (validazione difensiva, il job viene "parcheggiato" con un solo warning) — risolve lo spam di log su HostBackupJob (`services/scheduler.py`).

### Modifiche
- **UI scheduling più leggibile (formato umano)**: lo schedule è mostrato in linguaggio naturale ("Ogni giorno alle 02:00", "Ogni lunedì alle 19:00") oltre al cron; colonna **"Prossimo run"**; stato **disattivato** evidenziato; timestamp mostrati nell'ora locale corretta (`utils/cronHuman.ts`, `views/FileDataReplication.vue`). Anteprima "prossime esecuzioni" coerente con l'ora locale dei fire reali (`routers/schedule.py`, `components/jobs/ScheduleEditor.vue`).

## [3.20.9] - 2026-07-26

### Modifiche
- **Default HTTPS su porta 443 per le NUOVE installazioni**: `install.sh`, su installazione realmente nuova (rilevata dall'assenza di unit systemd, `server_config.json` e DB), genera un certificato **self-signed valido 2 anni** (730 giorni, via `backend/scripts/generate_cert.py` con SAN su IP/hostname), abilita HTTPS e configura il servizio sulla porta standard **443**, scrivendo `server_config.json` persistente (`install.sh`, `deploy_lxc.sh`, `README.md`). Le installazioni **esistenti e gli upgrade non vengono toccati** (mantengono porta/SSL correnti, es. 8420). Fallback automatico e trasparente a HTTP/8420 se la generazione del certificato fallisce. Il `DEFAULT_PORT` del backend resta 8420 (nessun impatto su chi non ha `server_config.json`).

## [3.20.8] - 2026-07-26

### Modifiche
- **Unificazione "Repliche file dati"**: le due voci di menu sovrapposte — "Replica file NAS" (file-replication/QNAP-WORM) e "Repliche dati" (nas-sync) — sono state fuse in **un'unica voce e vista** `Repliche file dati` (`views/FileDataReplication.vue`). Vista con anagrafica endpoint condivisa, stat aggregate, lista job unica con tab `Tutti / NAS→NAS / QNAP WORM` e azioni instradate al backend corretto per tipo. I due backend, tabelle (`nas_sync_jobs`, `file_replication_jobs`) e API restano invariati: nessuna migrazione dati, i job esistenti continuano a funzionare. Le vecchie route `nas-sync` e `file-replication` reindirizzano alla nuova (link/bookmark preservati). Le viste precedenti restano nel repo come fallback. Spec: `docs/superpowers/specs/2026-07-26-unify-file-replication-design.md`.

## [3.20.7] - 2026-07-26

### Modifiche
- **Restyle UI business-oriented — Fasi 3-4 (componenti + motion)**: badge con angoli squadrati (`--radius-sm`) al posto delle pill arrotondate, per un aspetto più da console dati; tabelle più compatte (padding riga 12px → 8px) per maggiore densità e lettura veloce; card senza ombra (solo bordo 1px) per un look più sobrio; raggio `--radius-xl` 12px → 10px e ombra `--shadow-lg` ammorbidita. Aggiunto blocco `@media (prefers-reduced-motion: reduce)` che riduce animazioni/transizioni per chi lo preferisce (accessibilità). Tutto in `style.css` a livello di token/classi condivise; tema dark e colori invariati; nessun cambio di comportamento.

## [3.20.6] - 2026-07-26

### Modifiche
- **Restyle UI business-oriented — Fase 2 (fan-out icone)**: sostituite ~100 emoji pittografiche con il componente `<Icon>` (lucide) su tutte le viste rimanenti — ConfigBackup, VMs, Nodes, HostBackupView, Settings, Certificates, Updates, VmSnapshots, PBS, Replication, form nas-sync/file-replication e i modali vm-snapshot. Selettore schedulazione (`ScheduleEditor.vue`) migrato da emoji a icone (manuale/orario/giornaliero/settimanale/…). Stati positivi/negativi con icone sobrie (check-circle/x-circle) al posto di ✅/❌. Lasciati intenzionalmente i simboli tipografici monocromatici (→ ↑ ↓ ✓ ✗ ✕) già adatti a un'UI business. Tema dark e token colore invariati; nessun cambio di comportamento a runtime.

## [3.20.5] - 2026-07-26

### Modifiche
- **Restyle UI business-oriented — Fase 1 (fondamenta + vista pilota)**: introdotto il sistema icone unificato su `lucide-vue-next` dietro l'API `<Icon>` esistente, retro-compatibile (i 19 file che già la usavano non cambiano; ~80 icone mappate, tree-shakeable). Convertita la vista **Cluster** come pilota: rimosse tutte le 32 emoji e sostituite da icone sobrie; indicatore di cluster selezionato con pallino di stato colorato al posto di 🟢/⚪; stato "In HA" con icona invece di ✅ (`components/ui/Icon.vue`, `views/Cluster.vue`). Tema dark e token colore invariati. Spec: `docs/superpowers/specs/2026-07-26-ui-restyle-business-design.md`.

### Aggiunte
- Dipendenza `lucide-vue-next` per il set icone del restyle (`frontend/package.json`).

## [3.20.4] - 2026-07-25

### Correzioni
- **Type-safety frontend (C-04)**: azzerati i ~130 errori di `vue-tsc` accumulati (il build Vite non esegue il type-check). Aggiunte le interfacce `HostInfo`/`HostInfoStorageItem` (`services/nodes.ts`), tipizzato `JobGroup.primary`, `User.id`, `FileReplicationJob.notify_subject`; guardie su accessi ad array/indice (`noUncheckedIndexedAccess`) in `Cluster.vue`, `NasSync.vue`, viste PBS, log modal e utils; coercizioni `String(...)` coerenti con la convenzione esistente; rimosso dead code non referenziato (`deleteCert`, `openZFSSection`, `currentCluster`). Nessun cambiamento di comportamento a runtime.

### Sicurezza
- **Hardening dipendenze di build (S-11)**: `npm audit fix` non-breaking porta le vulnerabilità note da 13 a 5 aggiornando dipendenze transitive di sole toolchain di build (`vite` 7.3.6, `rollup` 4.62.2, `postcss` 8.5.23, `picomatch` 4.0.5, `immutable` 5.1.9). Nessuna dipendenza runtime coinvolta (il bundle non ne è toccato); le 5 residue riguardano la catena `eslint` (dev-only) e richiederebbero un bump major breaking, quindi rimandate (`package-lock.json`).

## [3.20.3] - 2026-07-24

### Ottimizzazioni
- **Polling frontend (P-09/P-10/P-17)**: rimosso il doppio meccanismo di poll in Replica file (loop 2s×90 parallelo all'interval 3s); intervallo log viewer 1.5s → 3s; capacità endpoint in Repliche dati non più ricalcolate a ogni ciclo di poll (cache, refetch solo su refresh manuale o endpoint nuovo) (`FileReplication.vue`, `JobLogViewer.vue`, `NasSync.vue`).

## [3.20.2] - 2026-07-24

### Sicurezza
- **Limiti su upload e query (S-13)**: tetto di 100 MiB sull'upload di ripristino config (413 se superato); `limit`/`days` degli endpoint log ora hanno massimi (`config_backup.py`, `routers/logs.py`).

### Ottimizzazioni
- **Memoria output limitata (P-12)**: l'output di rsync/rclone tenuto in memoria durante job lunghi/verbosi è ora limitato (deque/trim) mantenendo comunque la coda per il log finale (`file_replication_execution.py`, `nas_sync/engine_direct_rsync.py`, `nas_sync/engine_rclone.py`).

### Correzioni
- **Variabile DAPX_TOKEN_EXPIRE (Q-12)**: ora effettivamente letta (prima solo il nome legacy `SANOID_MANAGER_TOKEN_EXPIRE` aveva effetto) (`auth_service.py`).

## [3.20.1] - 2026-07-24

### Sicurezza
- **Cifratura segreti notifiche a riposo (S-06)**: `smtp_password`, `webhook_secret` e `telegram_bot_token` vengono ora cifrati nel DB (Fernet, chiave `DAPX_SECRET_KEY`). Implementazione **non-breaking con fallback trasparente**: i valori già salvati in chiaro continuano a funzionare (letti tali e quali), le nuove scritture vengono cifrate, la cifratura è idempotente. Nuovo `services/secrets.py`; punti di lettura decifrati (`notification_service.py`, `settings.py`). PBS/cluster restano in chiaro per ora (troppi punti di lettura: rinviati a un passaggio dedicato).

## [3.20.0] - 2026-07-24

Remediation non-breaking a tappeto: N+1, sicurezza log, Docker. Deploy solo sull'installazione di sviluppo.

### Ottimizzazioni
- **Query N+1 nelle liste (P-04)**: le liste job Backup PBS, Recovery, Host Backup e Migration precaricano i nodi una volta sola invece di 1-2 query per job; Recovery usa una query unica per le durate ultime fasi (`backup_jobs.py`, `recovery_jobs.py`, `host_backup.py`, `migration_jobs.py`).

### Sicurezza
- **Log filtrati per allowed_nodes (S-14)**: un utente non-admin con `allowed_nodes` vede in `/api/logs` solo i log dei propri nodi (più quelli non legati a un nodo) (`routers/logs.py`).

### Correzioni
- **Immagine Docker avviabile (Q-07)**: `WORKDIR /app/backend` + `PYTHONPATH` corretto e `uvicorn main:app`, così gli import assoluti del backend si risolvono (prima `ModuleNotFoundError: database`) (`Dockerfile`).
- **Binari runtime nel container (Q-11)**: aggiunti `rsync`, `sshpass`, `rclone`, `cifs-utils` (File Replication / Repliche dati) (`Dockerfile`).
- **docker-compose interpretabile (Q-08)**: `environment` in forma mapping YAML con secret quotato (`docker-compose.yml`).
- **Build più pulita (Q-14, Q-03)**: aggiunto `.dockerignore`; `APP_VERSION` allineato (`Dockerfile`, `.dockerignore`).

## [3.19.0] - 2026-07-24

Remediation Wave 2 (performance). Deploy solo sull'installazione di sviluppo.

### Ottimizzazioni
- **Event loop non più bloccato (P-09/P7)**: invio email SMTP (bloccante) spostato in thread (`asyncio.to_thread`) in notifiche job, riepilogo giornaliero e test email (`notification_service.py`, `settings.py`).
- **Subprocess non bloccanti (P-08)**: `tail`/`journalctl` negli endpoint log ora eseguiti in thread (`routers/logs.py`).
- **Statistiche log via SQL (P-06/P11)**: `/api/logs/stats` usa `COUNT`/`SUM`/`AVG` invece di caricare l'intera finestra in Python; solo i valori `transferred` (stringhe) vengono letti (`routers/logs.py`).
- **Indici JobLog (P-07)**: aggiunti `(job_type, job_id, started_at)` e `(started_at, status)` per liste e statistiche (`update_db_schema.py`).
- **Pool SSH sicuro (P-14/B11)**: accesso al pool connessioni protetto da lock (niente race Paramiko / connessioni duplicate); `close_all()` allo shutdown chiude tutte le socket (`ssh_service.py`, `main.py`).
- **Processi du non orfani (P-18)**: al timeout del catalogo `du` viene terminato il process group remoto invece di lasciarlo attivo (`nas_sync/du_catalog.py`).
- **Anteprima wizard con debounce (P-16)**: la selezione VM del wizard Snapshot non genera più una chiamata API a ogni tasto (`VmSnapshotJobModal.vue`).

## [3.18.1] - 2026-07-24

Remediation Wave 3 (robustezza e bug residui). Deploy solo sull'installazione di sviluppo.

### Correzioni
- **Migrazioni schema (C-09)**: un errore di `update_db_schema` allo startup non è più silenziato a warning — ora log a livello ERROR con stacktrace e stato riportato in `/api/health` (`checks.schema`), così un endpoint che fallisce per colonna mancante è correlabile subito (`main.py`).
- **update.sh anti-downtime (C-12)**: trap che, se l'aggiornamento fallisce dopo l'arresto del servizio (git/pip/npm/migrazione), riavvia il servizio invece di lasciarlo spento fino a intervento manuale (`update.sh`).
- **Refresh token frontend (C-13)**: le richieste in coda durante un refresh non restano più appese fino al timeout se il refresh fallisce — vengono rigettate subito (`api.ts`).
- **Snapshot VM — validazioni (B8/B9)**: la modifica job rifiuta una selezione vuota (come la creazione); l'eliminazione rifiuta un job in esecuzione (409) (`vm_snapshot_jobs.py`).
- **Snapshot VM — dati (B7/B19)**: `next_run_at` esposto dal registry dello scheduler; `GET /{id}` include `last_run_error` come la lista (`vm_snapshot_jobs.py`, `scheduler.py`).
- **Pulizia**: rimosso `return` irraggiungibile nell'endpoint rollback (`vms.py`, B16); `/api/health` `features` include `nas-sync` e `vm-snapshots` (`main.py`, B20).

## [3.18.0] - 2026-07-23

Remediation Wave 0 + sicurezza non-breaking (audit 2026-07-23). Backup DB pre-release effettuato.

### Correzioni
- **Scheduler doppio (C-01/B1)**: `main.py` avviava una seconda istanza `SchedulerService()` diversa dal singleton usato da router/servizi — cron modificati non venivano applicati fino a riavvio e i lock erano incoerenti. Ora una sola istanza condivisa (`main.py`).
- **Retention snapshot VM (C-07/B4)**: un errore nel listing snapshot veniva scambiato per "nessuno snapshot" e la retention non potava (crescita illimitata). Ora il listing fallito salta il pruning con avviso, senza cancellare al buio (`proxmox_service.py`, `vm_snapshot/retention.py`).
- **Rollback/delete snapshot LXC (C-08/B2)**: il frontend non passava `vm_type`, così i container usavano `qm` invece di `pct`. Propagato `vm_type` end-to-end (`vms.ts`, `VmSnapshotBrowserModal.vue`).
- **Avvio VM dopo rollback (C-08/B3)**: l'endpoint rollback non dichiarava `start_vm`; il toggle UI era ignorato. Ora rispettato (`routers/vms.py`).
- **Host backup bloccato «running» (C-10/B12)**: dopo un crash il job restava running per sempre. Ora stato `failed` nell'except e riconciliazione allo startup (`scheduler.py`).
- **Notifiche giornaliere collidenti (C-11/B6)**: job di tipo diverso con stesso id numerico si sopprimevano a vicenda. Chiave dedupe `(job_type, job_id)` (`notification_service.py`).
- **Bug UI aggiorna Sanoid (C-02)**: `confirmDangerous` non importato in `updateSanoid` causava ReferenceError al click (`Nodes.vue`).
- **Bug UI log viewer (C-05)**: rimossa riga no-op nel cambio job (`JobLogViewer.vue`).

### Sicurezza
- **Command injection (S-01/S-02/S-04/S-12)**: quoting robusto (`shlex.quote`) su description snapshot, password di cifratura host backup, password/fingerprint PBS e path — nessun breakout via metacaratteri (`proxmox_service.py`, `host_backup_service.py`, `pbs_service.py`, `recovery_job_helpers.py`).
- **Tar traversal restore config (S-03/S5)**: estrazione con validazione membri (rifiuta `..`, path assoluti, symlink/device fuori cartella) (`config_backup.py`).
- **Path traversal SPA (S-05/S11)**: il catch-all verifica che il file risolto stia sotto `frontend/dist` (`main.py`).
- **SSRF webhook (S-12/S6)**: URL webhook validato (solo http/https, blocco loopback/link-local/metadata `169.254.169.254`) prima dell'invio (`services/url_guard.py`, `notification_service.py`, `settings.py`).
- **allowed_nodes su Snapshot VM (S-10)**: indice VM, anteprima e creazione job filtrati/limitati ai nodi consentiti all'utente (`vm_snapshot_jobs.py`).
- **Ruoli Proxmox (S-08)**: `Sys.Audit` (sola lettura) non promuove più ad admin; il ruolo è risincronizzato a ogni login (`proxmox_auth_service.py`, `auth.py`).
- **Revoca sessione (S-09/Q-04)**: l'errore nel controllo di revoca non è più silenziato (log a warning) (`auth.py`).

## [3.17.37] - 2026-07-23

### Correzioni
- **Notifiche — audit di coerenza su tutti i moduli**: Host Backup non inviava MAI email pur salvando notify_mode/subject (ora notifica da run manuale e schedulato); oggetto email personalizzato ora rispettato anche per job Sync e Migration; dettagli email Backup PBS con VM/storage/nodo; email Repliche dati con report multiriga (fasi, contatori, byte) invece della sola riga di sintesi; etichetta modulo «🛡️ Host Backup» (`notification_service.py`, `host_backup_service.py`, `sync_job_execution.py`, `backup_jobs.py`, `migration_jobs.py`, `nas_sync/notifications.py`, `email_service.py`).
- **Riepilogo giornaliero esteso a tutti i moduli**: ora include anche Backup PBS, Host Backup, Migration, Repliche dati e Snapshot VM (prima solo Sync/Recovery/Replica file), con nome VM, esiti 24h, dimensioni e ultima esecuzione per riga (`notification_service.py`).

## [3.17.36] - 2026-07-23

### Correzioni
- **Riepilogo giornaliero**: le righe dei job di replica ZFS ora mostrano nome e ID della VM (email e Telegram), come già per i job Recovery — prima compariva solo il dataset con il VMID (`notification_service.py`).

## [3.17.35] - 2026-07-22

### Correzioni
- **Snapshot VM**: email di notifica con report per-VM completo (esito, nodo, snapshot potati, avvisi) al posto della singola riga di sintesi; etichette modulo «Snapshot VM» e «Repliche dati» nel template email (`vm_snapshot/notifications.py`, `email_service.py`).

## [3.17.34] - 2026-07-22

### Correzioni
- **Notifiche email**: un host SMTP con spazio iniziale/finale (es. incollato) causava «[Errno -2] Name or service not known»; ora host/utente/mittente vengono ripuliti in `email_service.configure()` (`backend/services/email_service.py`).
- **Notifiche email job replica**: l'email di riepilogo non riportava VM né dimensioni — ora include nome/ID VM e dati trasferiti (passati dal run o recuperati dal job) e mostra l'ora locale invece di UTC (`sync_job_execution.py`, `notification_service.py`, `email_service.py`).

## [3.17.33] - 2026-07-22

### Correzioni
- **Snapshot VM**: wizard nuovo job — il pulsante «Avanti» restava disabilitato senza spiegazione se mancava il Nome job; ora un hint accanto al pulsante indica cosa manca (nome e/o selezione VM) e il campo Nome è marcato obbligatorio (`VmSnapshotJobModal.vue`).

## [3.17.32] - 2026-07-22

### Aggiunte
- **Snapshot VM**: nuovo modulo per snapshot nativi Proxmox (`qm`/`pct`) schedulati con retention label+keep (stile cv4pve-autosnap): selezione multi-VM cross-nodo con checkbox e selettori dinamici per tag/nodo (con esclusioni), opzione RAM/vmstate per job (default off, solo qemu), esiti per-VM, browser snapshot con rollback/delete dalla UI, avviso per VM con replica pvesr. Prefisso `auto{label}_` distinto da `autosnap_` di Sanoid: la retention non tocca mai snapshot manuali o di altri strumenti. Nuova voce menù «Snapshot VM», API `/api/vm-snapshots`, tabella `vm_snapshot_jobs` (`backend/services/vm_snapshot/`, `backend/routers/vm_snapshot_jobs.py`, `VmSnapshots.vue`).

## [3.17.31] - 2026-07-20

### Modifiche
- **Repliche dati**: in lavorazione mostra il path completo reale (es. `/FTP_BACKUP/DITTE`), non solo il nome leaf.

## [3.17.30] - 2026-07-20

### Modifiche
- **Repliche dati**: nel Log del catalogo/avanzamento mostra la cartella superiore (es. `/FTP_BACKUP`) a cui si riferisce l’elenco di 1° livello.

## [3.17.29] - 2026-07-20

### Modifiche
- **Repliche dati**: nel Log, catalogo du mostra «N cartelle catalogate» (non 0/N completate); durante la copia «N/M replicate».

## [3.17.28] - 2026-07-20

### Modifiche
- **Repliche dati**: dopo un catalogo du riuscito non mostrare più lo stato/errore del sync precedente fallito.

## [3.17.27] - 2026-07-20

### Correzioni
- **Repliche dati (rsync diretto)**: creazione path destinazione multi-livello sotto il modulo (`--mkpath` + step preliminare); evita `mkdir … failed: No such file or directory` su QNAP.

## [3.17.26] - 2026-07-20

### Modifiche
- **Repliche dati**: stato in tabella sintetico (cartella N/M · % · ETA); lista cartelle dettagliata solo nel modale Log; tipografia più compatta.

## [3.17.25] - 2026-07-20

### Aggiunte
- **Repliche dati**: UI «Catalogo du» (pulsante + lista cartelle 1° livello con dimensioni); progresso per-cartella, % complessivo ed ETA stimata dai byte del catalogo.

### Correzioni
- **Repliche dati**: con catalogo attivo, dopo le cartelle viene eseguito anche uno step root che copia i file sciolti (e cartelle nuove), escludendo le directory già catalogate.

## [3.17.24] - 2026-07-20

### Correzioni
- **Repliche dati (motore diretto)**: fix path destinazione rsync — non ripetere `/share/DATI` dentro il modulo; fix `--out-format` quotato (evita errore `%n` / `link_stat`).

## [3.17.23] - 2026-07-20

### Correzioni
- **Sicurezza replica file**: password SSH non più in argv (`sshpass -p`) — passaggio a `sshpass -e` + env `SSHPASS` in rsync e stream tar (`file_sync_service.py`, `direct_stream.py`, `file_replication_execution.py`).

## [3.17.22] - 2026-07-20

### Aggiunte
- **Repliche dati (v2)**: nuovo modulo parallelo con motore diretto rsync NAS→NAS (dati senza transito da dapx) e fallback rclone SMB; matrice capacità endpoint, preflight prerequisiti, pausa/riprendi, catalogo du generico; nuova voce menù, API `/api/nas-sync`, tabella `nas_sync_jobs` (`backend/services/nas_sync/`, `backend/routers/nas_sync_jobs.py`, `NasSync.vue`). Il modulo «Replica file» esistente resta invariato.

## [3.17.21] - 2026-07-18

### Aggiunte
- Hub **PBS Backup** (`PBSBackup.vue`): tab Panoramica, Job backup, Inventario & restore, Alert & log; route `pbs-backup` (redirect da `pbs-inventory`).
- Scheduler: esecuzione automatica job `BackupJob` e `RecoveryJob` PBS (`scheduler.py`).
- **Replica Proxmox (pvesr)**: discovery job cluster con merge stato `pvesr status`, collegamento job dapx e import wizard Syncoid (`pve_sr_discovery.py`, `PVEReplicationJobs.vue`).

### Modifiche
- **Repliche**: menu unificato per Syncoid, PVE-native e **Replica via PBS** (senza job backup PBS); hint storage ZFS vs non-ZFS nel wizard (`JobModal.vue`, `Replication.vue`).
- Job backup PBS spostati in PBS Backup; `backup-jobs` legacy redirect al nuovo hub.

### Correzioni
- Replica file rclone: esclusione `#snapshot` — righe filter `#…` erano commenti rclone; uso `--filter-from` (`exclude_presets.py`, `rclone_sync.py`).

## [3.17.20] - 2026-07-18

### Modifiche
- Replica file: **report sync** strutturato (log + modale) e **notifiche email** con riepilogo copiati/saltati/dimensione; opzioni notifica per job; inclusione nel riepilogo giornaliero (`file_replication_report.py`, `notification_service.py`).
- Replica file: esclusione **obbligatoria** di `#snapshot`, `@Snapshot`, `#recycle`, `@eaDir` e cartelle di sistema; nessuno storico sorgente — versioning solo snapshot QNAP (`exclude_presets.py`).
- UI replica file: visualizzazione **compatta** origine → destinazione (una riga per cartella, senza tabella estesa).
- Replica file Synology → QNAP: destinazione limitata alla **share QNAP** (es. `/share/DATI`); la sottostruttura Synology viene ereditata senza annidamenti extra (`normalize_qnap_dest_share`, `FolderBrowser` share-only).
- Replica file Synology → QNAP: ogni sorgente mantiene la **struttura share** su DATI (`/Comune/foo` → `DATI/Comune/foo`, `/Disegni` → `DATI/Disegni`) invece di finire tutte sotto la stessa sottocartella staging (`path_utils.py`, `file_sync_service.py`).
- UI job replica: **browser cartelle QNAP** per path staging destinazione (come sorgente); normalizzazione `/DATI` → `/share/DATI` (`FolderBrowser.vue`, `FileReplJobModal.vue`, `path_utils.py`).
- Browse Synology: cache sessione condivisa, SynoToken e retry automatico su errori 106/107/119 (`synology_client.py`).

### Correzioni
- Modifica job replica file: fix errore 500 su PUT (loop `setattr` rotto in `file_replication_jobs.py`).
- Selezione cartelle sorgente: scelta del padre include automaticamente i figli (path compattati, badge «inclusa» in browse).
- Avanzamento replica file: parsing output rclone corretto (formato `--stats-one-line` e righe `Checks:`); contatori **copiati / saltati / controllati** e dimensione trasferita in UI e messaggio log (`rclone_sync.py`, `fileReplProgress.ts`, `FileReplLogModal.vue`).
- Synology → QNAP rclone: destinazione **SMB** (non SFTP) e path corretto `DATI/...` invece di `share/DATI/...` relativo — i file finiscono nella share DATI visibile in File Station (`rclone_sync.py`, `path_utils.py`).
- Avanzamento replica file: progresso **live** con dati/file trasferiti (non percentuale 0% fittizia); aggiornamento durante sync rclone (`rclone_sync.py`, `FileReplLogModal.vue`, `FileReplication.vue`).
- rclone: creazione cartelle **vuote** su QNAP (`--create-empty-src-dirs` + `mkdir` destinazione) (`rclone_sync.py`).

## [3.17.19] - 2026-07-17

### Modifiche
- Synology → QNAP: sync **incrementale** con **rclone** (SMB→SFTP): trasferisce solo delta; opzione **Elimina su destinazione** allinea lo staging (`rclone_sync.py`). Versioning delegato agli snapshot QNAP.

## [3.17.18] - 2026-07-17

### Correzioni
- Synology → QNAP: sync **diretto in stream** (tar pipe SSH), senza staging locale su dapx — adatto a volumi TB (`direct_stream.py`).

## [3.17.17] - 2026-07-17

### Correzioni
- Synology SMB pull con **smbclient** (no mount CIFS): compatibile con **LXC unprivileged** Proxmox (`synology_smb.py`).

## [3.17.16] - 2026-07-17

### Correzioni
- Sorgente Synology: pull via **SMB/CIFS** invece di rsync SSH (fix permanente `module is write only` su DSM); push QNAP resta rsync SSH (`synology_smb.py`, `file_sync_service.py`).

### Modifiche
- `install.sh` / `update.sh`: pacchetto `cifs-utils` per mount Synology.

## [3.17.15] - 2026-07-17

### Correzioni
- Synology rsync SSH: path browse `/DATI/...` convertito in `/volume1/DATI/...`; fix errore `module is write only` (`path_utils.py`, `file_sync_service.py`).

## [3.17.14] - 2026-07-17

### Correzioni
- Replica file rsync: SSH usa porta **22** su endpoint Synology/QNAP (porta API 5001/443/8080 resta solo per browse/test); fix `rsync exit 255` su porta 5001 (`file_sync_service.py`).

### Modifiche
- UI replica file: pulsante **Log**, anteprima errore in tabella, polling dopo Run (`FileReplLogModal.vue`, `FileReplication.vue`).
- Preflight e messaggi chiari se mancano `rsync`/`sshpass`; log fallimento sempre scritto in `job_logs` (`file_replication_execution.py`).
- `install.sh` / `update.sh`: installazione automatica `rsync`, `sshpass`, `openssh-client`.

## [3.17.13] - 2026-07-17

### Modifiche
- UI replica file: **modifica job** esistenti (wizard con dati salvati, PUT `/api/file-replication/{id}`); hint path staging QNAP `/share/...` per rsync SSH (`FileReplJobModal.vue`, `FileReplication.vue`).

## [3.17.12] - 2026-07-17

### Correzioni
- HTTPS/UI certificati: `ExecStart` systemd usa `venv/bin/uvicorn` (non `/usr/bin/python3`); `update.sh` ripara l'unit a ogni update; config server persistita in `/var/lib/dapx-unified/server_config.json` (`dapx_systemd.py`, `repair_systemd_unit.py`, `settings.py`).

## [3.17.11] - 2026-07-17

### Correzioni
- QNAP File Station: parsing `get_tree` quando la risposta è un array JSON (non oggetto con `status`/`datas`); parametri `is_iso` e `list_mode` per browse share/cartelle (`qnap_client.py`).

## [3.17.10] - 2026-07-17

### Correzioni
- QNAP File Station: password inviata in base64 su `authLogin.cgi` come da API ufficiale; messaggi errore espliciti per credenziali errate e 2FA (`qnap_client.py`).

## [3.17.9] - 2026-07-17

### Correzioni
- Allineamento versione su `/api/health` e sui 5 punti di versione del progetto (`backend/main.py`, `version.json`).

### Note rilascio
- Include fix Synology (certificati auto-firmati, v3.17.7) e QNAP (HTTPS/443, fallback da :8080, v3.17.8) per replica file NAS.

## [3.17.8] - 2026-07-17

### Correzioni
- QNAP File Station: supporto HTTPS (porta 443 / stunnel), `verify_ssl=false` di default, fallback automatico HTTP:8080 → HTTPS:443, messaggi errore chiari (`qnap_client.py`, `FileEndpointForm.vue`).

## [3.17.7] - 2026-07-17

### Correzioni
- Synology File Station: default `verify_ssl=false` per certificati auto-firmati; HTTPS su porta 5001 indipendente dalla verifica SSL; messaggio errore esplicito su certificato (`synology_client.py`, `browser_factory.py`).

## [3.17.6] - 2026-07-17

### Correzioni
- Browse Synology/QNAP: messaggi errore espliciti su timeout/rete irraggiungibile e dettaglio API mostrato in UI (`connection_errors.py`, `FolderBrowser.vue`).
- Certificato SSL auto-firmato: accetta body JSON dalla UI, hostname IP spostato nei SAN, certificati in `/var/lib/dapx-unified/certs` (`settings.py`, `generate_cert.py`).

### Modifiche
- UI replica file: gestione completa endpoint (crea, modifica, elimina, test connessione) in tabella dedicata (`FileReplication.vue`, `FileEndpointForm.vue`).
- Replica syncoid: normalizzazione centralizzata pool/subfolder/storage ZFS per evitare nomi ridondanti tipo `*-replica-replica` (`zfs_naming.py`, `zfsNaming.ts`, `JobModal.vue`).
- VM replicate: tag Proxmox **REPL** creato/assegnato automaticamente su registrazione syncoid e replica pve_native (`pve_tags.py`, `proxmox_service.py`, `pve_native_replicate_service.py`).

## [3.17.5] - 2026-07-17

### Aggiunte
- Modulo **replica file monodirezionale** verso QNAP QuTS hero h6.0: endpoint Synology/QNAP/Linux/Windows, browse cartelle, job rsync schedulati, hint snapshot immutabili (`backend/routers/file_endpoints.py`, `backend/routers/file_replication_jobs.py`, `frontend/src/views/FileReplication.vue`).
- Documentazione design e setup QNAP h6.0 (`docs/superpowers/specs/2026-07-17-nas-worm-replication-design.md`, `docs/file-replication-setup-qnap-h6.md`).

### Fix
- **Wizard replica (syncoid → pve-dr)**: caricamento nodi all'apertura modale, dropdown storage ZFS, auto-selezione `ZFS-LARGE/replica` (`JobModal.vue`, `StoragePicker.vue`).
- **Dischi ISO/CD-ROM**: esclusi dalla replica syncoid per default; checkbox disabilitati nel wizard; config VM destinazione senza ISO montate (`proxmox_service.py`, `JobModal.vue`, `sync_jobs.py`).
- **Wizard replica (pve_native)**: storage destinazione visibile nello step Destinazione; risolto blocco con "Avanti" disabilitato senza picker (`JobModal.vue`, `StoragePicker.vue`). monitor syncoid segna `failed` dopo timeout (~6h); reconcile PVE native/BTRFS; correzione automatica log con `completed_at` ma status `started`/`running` (`sync_job_execution.py`, `sync_job_reconciliation.py`, `scripts/db_maintenance.py`).
- **Schema DB**: migrazioni per `sync_jobs.force_cpu_host`, `recovery_jobs.notify_on_each_run`, `backup_jobs.notify_on_each_run` (`update_db_schema.py`).
- **ha_store**: fetch HA/nodi via `apiClient` (JWT refresh) invece di `fetch` raw (`frontend/src/stores/ha_store.ts`).
- **VM → Backup PBS**: elenco backup dalla view Virtual Machines allineato all'inventario PBS (API + pvesh); corretto bug `storage_id` nel fallback e formato timestamp per la UI.
- **Tabella VM**: rimossa colonna "Backup PBS" sempre in *Checking…* (conteggio non caricato per performance); backup accessibili dal pulsante **Backup PBS** nella riga.

### Refactor
- **Rimozione Load Balancer (ProxLB)**: funzionalità obsoleta (Proxmox integra il bilanciamento nativo). Eliminati view, API, `proxlb_lib`, modalità `DAPX_MODE=lb`; backup cluster spostato su `/api/ha/cluster/backup-config`; redirect `/load-balancer` → Cluster & HA.
- **Cluster.vue → apiClient**: nuovo `clusters.ts`, esteso `ha.ts` (monitor, topology, HA/cluster ops); rimossi `fetch`/`axios` diretti dalla view.
- **recovery_jobs split**: estratti `recovery_job_schemas.py`, `recovery_job_helpers.py`, `recovery_job_execution.py`, `recovery_pbs_inventory.py`; router ridotto (~1800 → ~1090 righe).
- **sync_jobs split**: estratti `sync_job_schemas.py`, `sync_job_execution.py`, `sync_job_reconciliation.py`; router ridotto (~2900 → ~1500 righe).

### Rimozioni (pulizia codice morto)
- **Frontend services**: rimossi metodi API mai chiamati (loadBalancer, syncJobs, backupJobs, logs, updates, pbsInventory, auth, sshKeys, vms, pveReplication).
- **Asset Vite** `frontend/src/assets/vue.svg`, script obsoleto `deploy_beta.sh`, commenti/import morti.
- **`services/__init__.py`**: eliminati re-export inutilizzati (resta solo `ssh_service`).

### Aggiunte
- **Layout repository**: `scripts/README.md`, `scripts/dev/run_dev.py`; rimossi progetti/script obsoleti annidati.
- **Stato live sync**: modulo `sync_job_live_state.py` estratto da `sync_jobs.py`.
- **Dashboard replica in corso**: elenco job `running` nel widget salute replica.
- **Test VM group + reconcile scheduler**: `test_vm_group_sync.py`, `test_job_log_lifecycle.py`.

### Rimozioni
- Documentazione obsoleta (`gemini.md`, template Vite), script debug one-off (`scripts/debug/`), componenti Vue orfani, CLI standalone ProxLB non usata, workflow agent `.agent/`.

### Correzioni
- **Scheduler reconcile**: import errato `_reconcile_pending_vm_registrations` → `reconcile_pending_vm_registrations`.
- **catchup_vm_groups.py**: import da `vm_group_sync_service` (non più da `sync_jobs`).

### Aggiunte (precedenti)
- **Alert replica in ritardo**: notifica proattiva email/Telegram/webhook quando VM/gruppi schedulati saltano slot cron (`notification_service`, `scheduler`, cooldown 6h).
- **Dashboard pianificazione**: widget salute replica con prossima run, slot saltati e tabella VM/gruppi collassabile (`Dashboard.vue`, `replication_health_service`).
- **Script cleanup produzione**: `scripts/cleanup_production_layout.sh` archivia file legacy non tracciati nel container di prova.
- **Test salute replica**: copertura slot cron, aggregazione gruppi VM e alert (`test_replication_health.py`).
- **CI GitHub Actions**: pytest backend + build frontend su push/PR (`/.github/workflows/ci.yml`).
- **Salute replica in dashboard**: widget job schedulati in ritardo vs ultimo slot cron (`/api/dashboard/replication-health`, `Dashboard.vue`).
- **Inventario PBS lazy-load**: API riepilogo VM + date on-demand con cache TTL 5 min (`/pbs-nodes/{id}/backups/vms`, `/backups/vms/{vmid}`).

### Correzioni
- **Datastore PBS in elenco nodi**: `GET /pbs-nodes/` popola `datastores` via SSH/API PBS (`pbs_service.list_datastore_names`).
- **Statistiche log**: `total_transferred` calcolato sommando i campi `transferred` dei job log (`size_utils`, `logs.py`).
- **Sanoid template**: `add_dataset_config` rispetta `use_template` scelto in UI VM (`sanoid_config_service`, `vms.py`).
- **Env legacy**: fallback `DAPX_CORS_ORIGINS`, `DAPX_PORT`, `SANOID_MANAGER_DB` accanto a variabili storiche.
- **Schedule editor**: chiarito UTC vs ora locale nelle prossime esecuzioni.

### Miglioramenti
- **Refresh token JWT**: rinnovo automatico su 401 con coda richieste parallele (`frontend/src/services/api.ts`).
- **ESLint + Prettier**: configurazione frontend con script `npm run lint` / `format`.
- **Refactor sync VM group**: logica catena multi-disco in `services/vm_group_sync_service.py`; schedule condiviso in `schedule_helpers.py`.
- **CI GitHub Actions**: workflow pytest + build + lint (file in `.github/workflows/ci.yml`).
- **Replica schedulata non rieseguita**: `execute_vm_group_sync_task` saltava i dischi con `last_status=success`, quindi dopo la prima run riuscita lo scheduler non lanciava più syncoid. Run schedulata/manuale ora usa `force_rerun=True` (`backend/routers/sync_jobs.py`, `backend/services/scheduler.py`).
- **Burst di job al restart di mezzanotte**: logrotate faceva `systemctl reload` (restart del servizio); init cron usava `last_run` vecchio e sparava tutti i gruppi arretrati. Nuovo `compute_initial_next_run()` + logrotate con `copytruncate` senza reload (`install.sh`, `backend/services/scheduler.py`).
- **Scheduler in-memory con chiavi errate**: `update_job_schedule`/`remove_job` usavano `job_id` intero invece di `sync_{id}` / `vmgroup_{uuid}` — modifiche schedule da UI non applicate fino al restart (`backend/services/scheduler.py`, `backend/routers/sync_jobs.py`).
- **`update.sh` ignorava commit nuovi a parità di version.json**: ora rileva `HEAD` ≠ `origin/main` e procede con l'aggiornamento codice (`update.sh`).
- **Doppia replica con `force_rerun`**: run schedulata non attendeva dischi già `running`/`started` — rischio syncoid duplicato (`backend/routers/sync_jobs.py`).
- **Slot cron persi se job lungo**: lo scheduler avanzava `next_run` anche quando il fire veniva saltato (lock o disco busy) (`backend/services/scheduler.py`).
- **SyncJob standalone legacy**: `_execute_job` non gestiva `still_running` da syncoid — job marcati failed con replica ancora attiva; ora usa `execute_sync_job_task` (`backend/services/scheduler.py`).
- **Registrazione VM bloccata da dischi disattivati**: `_vm_group_sync_complete` contava sibling `is_active=false` (`backend/routers/sync_jobs.py`).
- **`db_maintenance.py` durante catch-up**: reset cieco di job `running` — ora richiede `--force` se ci sono job attivi (`scripts/db_maintenance.py`).
- **Inventario PBS**: nuova pagina per esplorare backup esistenti su PBS e avviare restore diretto (`frontend/src/views/PBSInventory.vue`, API `/recovery-jobs/pbs-nodes/{id}/backups`).
- **Inventario PBS — tutte le versioni**: listing via API PBS con path restore univoco per ogni snapshot (`vm/100/2024-…`); UI con toggle opzionale “solo ultima versione” (`backend/services/pbs_service.py`).

- Audit massivo bug UI/API: auth su cluster e SSH keys; fix pulizia log (`DELETE /logs/cleanup`); fix delete host backup; route logs riordinate; log di sistema allineati a `dapx-unified` (`backend/routers/clusters.py`, `ssh_keys.py`, `logs.py`, `nodes.py`, `settings.py`, `frontend/src/services/logs.ts`, `HostBackupView.vue`, `Logs.vue`, `MainLayout.vue`).
- Rimozione viste legacy duplicate: redirect `/sync-jobs`, `/backup-jobs`, `/recovery-jobs` → `/replication`; eliminati componenti orfani (`frontend/src/router/index.ts`, viste `jobs/*` e `replication/*` obsolete).
- Script debug spostati in `scripts/debug/` (fuori dal path backend produzione).
- Endpoint `POST /nodes/{id}/update-sanoid`; fix `toggleJob` sync; toast al posto di alert su Logs/Nodes/Replication (`backend/routers/nodes.py`, `frontend/src/services/syncJobs.ts`, viste correlate).

### Correzioni (fase 3 — audit profondo)
- Rimosso endpoint duplicato e rotto `POST /api/nodes/{id}/diagnostic` da `host_info.py` (shadowing di `nodes.py`).
- Fix parsing storage in restore VM (`VMs.vue`: `res.data.storages`, campi `storage`/`avail`).
- Route statiche `recovery_jobs` (`/pbs-nodes/`, `/restore`, `/node/...`) spostate prima di `/{job_id}`.
- Path frontend produzione `/opt/dapx-unified/frontend/dist` in `main.py`; host backup create richiede `require_operator`.
- Rimossi relitti `HelloWorld.vue`, `views/components/JobLogViewer.vue` duplicato; `print()` startup in `database.py` → logger.
- Migrazione completa `alert()` → toast in tutte le viste (`scripts/migrate_alerts_to_toast.py`, 12 file Vue).
- Guard admin: componente `AdminGate`, meta router `requiresAdmin`, voci menu Updates/Load Balancer visibili solo ad admin (`frontend/src/components/ui/AdminGate.vue`, `router/index.ts`, `MainLayout.vue`, `Updates.vue`, `LoadBalancer.vue`).
- Auth store: getter `isAdmin` / `isOperator`; route `/sync-jobs/stats/summary` spostata prima di `/{job_id}` (`backend/routers/sync_jobs.py`, `frontend/src/stores/auth.ts`).

### Ottimizzazioni (fase 4)
- Gate modalità `DAPX_MODE`: route full-only (`vms`, `replication`, `host-backup`, `migration-jobs`) bloccate in modalità LB; nav Cluster visibile anche in LB; sync mode da `/api/health` (`frontend/src/utils/appMode.ts`, `router/index.ts`, `MainLayout.vue`).
- Interfacce TypeScript allineate ai modelli backend per sync/backup/recovery jobs; pulizia metodi morti in `nodes.ts` e `dashboard.ts`.
- Hardening API updates: `/updates/version` espone solo `{version}`; `/updates/changelog` richiede admin (`backend/routers/updates.py`).
- Rimosso `getDownloadUrl()` con token in query string; relitti import duplicati in `config_backup.py`.
- UI Chiavi SSH in Impostazioni (admin): genera, distribuisci, test connessioni (`frontend/src/views/settings/SSHKeys.vue`, `services/sshKeys.ts`).
- Branding docstring `DAPX-Unified` in `main.py`, `database.py`, `updates.py`; config-backup e menu visibili solo ad admin.

### Correzioni (fase 5 — sicurezza + UI)
- Host backup: mutazioni con `require_operator` + `check_node_access` su job e nodi (`backend/routers/host_backup.py`, `routers/deps.py`).
- HA e recovery: scoping nodi per operatori con `allowed_nodes` su tutti gli endpoint node-scoped e job (`backend/routers/ha.py`, `recovery_jobs.py`).
- Migrazioni: modal creazione job funzionante; icona toggle corretta (`frontend/src/views/jobs/MigrationJobs.vue`).
- Repliche: pulsante attiva/disattiva job in `JobsList` (`Replication.vue`, `JobsList.vue`).

### Correzioni
- Fix aggiornamento Sanoid/Syncoid: con `force=True` bypass apt (pacchetto distro obsoleto), clone tag GitHub release e verifica post-install (`backend/services/sanoid_service.py`, `sanoid_version_service.py`, `routers/nodes.py`).
- `apt-get update` non blocca più l'installazione se un repo terze parti è rotto (es. Docker Ubuntu su nodo Debian/Proxmox).
- Fix pagina Migrazioni (e backup jobs): route lista/creazione senza trailing slash, allineate a `sync-jobs` (`backend/routers/migration_jobs.py`, `backup_jobs.py`).
- `get_current_user` accetta `sub` numerico o username (token legacy) senza HTTP 500 (`backend/routers/auth.py`).
- UI aggiornamento: feedback errori HTTP, bulk include nodi mancanti (`frontend/src/views/SanoidSyncoid.vue`).
- Fix parser `pvecm status` per formato PVE moderno (`Name:` invece di `Cluster Name:`) in `cluster_service.py`.
- Nuovo endpoint `GET /api/ha/cluster-entry` per scegliere il nodo PVE entry point del cluster (esclude standalone come pve-dr).

### Aggiunte
- Verifica versioni Sanoid/Syncoid sui nodi PVE vs ultima release GitHub (`backend/services/sanoid_version_service.py`, `ssh_service.check_syncoid_installed`).
- API `GET /api/nodes/sanoid-syncoid/status`, `POST /api/nodes/sanoid-syncoid/update-outdated`; fix update singolo con `force=True` (`backend/routers/nodes.py`).
- Pannello Sanoid/Syncoid in pagina Nodi con confronto upstream, badge stato e aggiornamento bulk (`frontend/src/views/Nodes.vue`, `services/nodes.ts`).
- Pagina dedicata **Sanoid / Syncoid** nel menu (Repliche & Backup) con verifica automatica all'apertura (`frontend/src/views/SanoidSyncoid.vue`, `router/index.ts`, `MainLayout.vue`).
- Fix `clusters.py` test connessione: usa `cluster_service` al posto di metodo inesistente su `proxmox_service`.
- Frontend HA/Cluster usa entry point intelligente (`ha_store.ts`, `services/ha.ts`, `Cluster.vue`).

### Correzioni (replica — sessione precedente)
- Fix run manuale sync job: `BackgroundTasks` non eseguiva `execute_sync_job_task` (coroutine non awaited); il lock scheduler veniva rilasciato subito e in UI non partiva alcun log (`backend/routers/sync_jobs.py`).
- Fix stato UI job sync: `SyncJobResponse` ora espone `current_status`; lista replica e log viewer trattano `last_status=running` / log `started` come *in esecuzione* (`backend/routers/sync_jobs.py`, `frontend/src/components/jobs/JobsList.vue`, `JobLogViewer.vue`, `Replication.vue`).
- Fix falso *fallito* su sync: se syncoid/zfs receive e' ancora attivo sui nodi (timeout SSH, receive gia' in corso), lo stato resta *running* con monitor in background invece di `failed` (`backend/services/syncoid_service.py`, `backend/routers/sync_jobs.py`).
- Avanzamento replica syncoid: polling ogni 30s confronto `refer` sorgente vs `used` destinazione (ZFS), percentuale in `/progress`, log e barra nel viewer job (`backend/services/syncoid_service.py`, `backend/routers/sync_jobs.py`, `frontend/src/components/jobs/JobLogViewer.vue`).
- Fix falso *Fallito* dopo restart backend: i SyncJob non vengono più marcati `failed` allo startup se syncoid/receive e' ancora attivo sui nodi; riconciliazione async + monitor riavviato (`backend/services/scheduler.py`, `backend/routers/sync_jobs.py`).
- Fix job bloccati al 100%: `is_replication_active` non matcha più il comando diagnostico `pgrep` (falso positivo); chiusura automatica quando i processi sono terminati e reconcile periodico ogni 2 min (`backend/services/syncoid_service.py`, `backend/routers/sync_jobs.py`, `backend/services/scheduler.py`).
- Fix registrazione VM post-replica: eseguita anche al completamento via monitor; storage Proxmox derivato per sottocartella (`ZFS-LARGE/replica` → storage `ZFS-LARGE-replica`); registrazione differita fino al sync di tutti i dischi del gruppo VM (`backend/services/proxmox_service.py`, `backend/routers/sync_jobs.py`).
- Fix rilevamento storage ZFS esistente: lettura da `/etc/pve/storage.cfg` al posto di `pvesm config` (non disponibile su alcune versioni PVE); gestione errore "already defined" in creazione storage (`backend/services/proxmox_service.py`).
- Replica multi-disco: esecuzione **sequenziale automatica** di tutti i dischi del gruppo VM (run manuale, schedulato e al completamento di ogni disco); progresso **cumulativo** sulla riga VM (`backend/routers/sync_jobs.py`, `backend/services/scheduler.py`, `frontend/src/components/jobs/JobsList.vue`, `frontend/src/stores/replication.ts`, `frontend/src/views/Replication.vue`).
- Fix stato UI gruppo multi-disco: solo la riga VM e il disco attivo mostrano *In esecuzione*; dischi completati o mai avviati conservano il proprio stato (`backend/routers/sync_jobs.py`, `frontend/src/stores/replication.ts`, `frontend/src/components/jobs/JobsList.vue`).
- Fix replica iniziale su dataset placeholder vuoto: rimozione automatica del dataset dest senza snapshot (<64MB) prima di syncoid, con retry (`backend/services/syncoid_service.py`).
- Lista job replica: barra avanzamento percentuale in colonna stato quando la replica e' attiva; API `GET /sync-jobs/` espone `is_replicating` e `transfer_progress` (`backend/routers/sync_jobs.py`, `frontend/src/components/jobs/JobsList.vue`, `frontend/src/stores/replication.ts`).
## [3.17.4] - 2026-05-04

### Modifiche — Layout deterministico per install/update

Refactoring strutturale di `install.sh` e `update.sh` per eliminare alla radice
il bug di "shadowing legacy" che ha portato all'incidente del 4/5/2026 (route
nuove non visibili dopo update apparentemente riusciti, schema DB disallineato,
9 sync_jobs invisibili in UI).

- **Layout deterministico**: il backend va in `/opt/dapx-unified/backend/`,
  non più spalmato in `/opt/dapx-unified/`. `WorkingDirectory` del systemd
  unit punta a `/opt/dapx-unified/backend`.
- **install.sh**: cambia `cp -r backend/* $INSTALL_DIR/` in
  `cp -r backend/ $INSTALL_DIR/backend/`. Su upgrade da installazioni
  legacy, sposta automaticamente `main.py`/`database.py`/`update_db_schema.py`/
  `routers/`/`services/` dalla root in `_legacy_backup_TIMESTAMP/`.
- **update.sh**:
  - rileva il layout legacy **prima** del `git reset --hard` e lo sposta
    in backup (i file legacy non sono tracked dal git, quindi un reset
    non li toccherebbe);
  - se trova `WorkingDirectory=$INSTALL_DIR` nel unit, lo aggiorna a
    `WorkingDirectory=$INSTALL_DIR/backend` con `sed`;
  - esegue esplicitamente `update_db_schema.py` per allineare lo schema
    DB anche se main.py non riesce a partire (es. shadowing pre-fix).
  - pulisce `__pycache__` dopo il reset per evitare moduli stale.

### Correzioni

- **`update_db_schema.py`**: incompatibilità con SQLAlchemy 2.x.
  `engine.connect()` ora ha autobegin, `conn.begin()` esplicito causava
  `InvalidRequestError`. Sostituito con `conn.commit()`/`conn.rollback()`
  diretti sulla connection autobeginnata.

### Documentazione

- **CLAUDE.md**: nuova sezione "Layout deterministico, install.sh,
  update.sh" con regole, errori da non ripetere, checklist post-update
  deterministica e procedura di fix manuale per installazioni rotte.

## [3.17.3] - 2026-05-04

### Aggiunte

- **Storico CHANGELOG consultabile dall'UI** — la pagina
  "Aggiornamenti Sistema" ora mostra una nuova card "Storico
  Modifiche (CHANGELOG)" con bottone Mostra/Nascondi. Espandendola,
  l'app fa fetch su `GET /api/updates/changelog` e renderizza il
  contenuto raw di `CHANGELOG.md` (markdown, monospace, scroll
  fino a 600px).
  - Backend: nuovo endpoint pubblico in
    [`backend/routers/updates.py`](backend/routers/updates.py)
    che cerca `CHANGELOG.md` in più path candidati (install dir,
    layout repo, cwd) per essere robusto in dev e prod.
  - Frontend: card aggiunta in
    [`frontend/src/views/settings/Updates.vue`](frontend/src/views/settings/Updates.vue),
    metodo `getChangelog()` nel service
    [`frontend/src/services/updates.ts`](frontend/src/services/updates.ts).
    Lazy load: il fetch parte solo al primo Mostra.

### Correzioni

- **Cache browser bloccata sul vecchio `index.html`** — dopo un update
  via `update.sh` o "Aggiorna" UI, alcuni browser continuavano a
  servire la versione precedente dell'app (testi vecchi, dialog
  obsoleti come `Annulla/Annulla` corretto in v3.17.2) finché
  l'utente non faceva un hard-refresh manuale.

  Causa: il backend serviva `index.html` (e gli altri file non
  hashati del frontend) senza header `Cache-Control`, quindi il
  browser applicava la sua euristica di cache standard.

  Fix in [`backend/main.py`](backend/main.py): aggiunti header
  `Cache-Control: no-cache, no-store, must-revalidate` +
  `Pragma: no-cache` + `Expires: 0` su:
  - `GET /` (root → `index.html`)
  - `GET /{full_path:path}` (catch-all per file non `/assets/*`)

  `/assets/*` (chunk Vite con hash nel nome, immutabili) resta
  cachable a lungo come prima — quello è l'unico modo sano per
  avere update istantanei senza perdere il vantaggio della cache
  sui chunk hashati.

## [3.17.2] - 2026-05-04

### Correzioni

- **Wizard JobModal — dialog "Uscire?" con due bottoni "Annulla"**
  ambigui. Su Esc o click fuori il dialog di conferma mostrava
  `Annulla / Annulla` (entrambi con la stessa label perché avevo
  passato "Annulla" come `confirmText` mentre `cancelText` era
  "Annulla" di default). Ora il dialog ha:
  - **Continua a modificare** (cancel — torna al wizard)
  - **Esci e scarta** (confirm danger — chiude e perde le modifiche)

  Titolo cambiato in `Uscire dalla creazione?` / `Uscire dalla
  modifica?` per coerenza.

## [3.17.1] - 2026-05-04

### Correzioni — gestione log dei job di replica

Bug rilevato: durante una run lunga (vzdump 10 min, qmrestore, syncoid…)
il viewer log mostrava sempre **"Nessun log"** anche se il job stava
lavorando regolarmente. Causa: `JobLog.output` veniva scritto **solo a
fine esecuzione**, e per i job `pve_native` la `log_cb` di progresso
non veniva mai passata dal router al servizio.

Fix:

- **Header iniziale in `JobLog.output`** all'avvio di ogni run sync
  (timestamp + metodo + source/dest), così il viewer mostra subito
  qualcosa anche prima che il comando produca output.
- **Streaming via DB per `pve_native`**: il router ora costruisce un
  `log_cb` che ad ogni progress message del servizio
  (`Pre-flight…`, `vzdump in corso…`, `scp…`, `qmrestore…`,
  `Override config…`, `Replica completata in Ns`) appende una riga
  con timestamp a `JobLog.output` e committa. Il viewer (polling
  1.5s) vede l'avanzamento in tempo reale.
  - Sessione DB dedicata per il callback (no race con la transazione
    principale del task in background).
- **Append-only output finale**: il `result.output` finale del
  servizio viene ora **appeso** al log (con un separatore
  `--- output ---`) invece che sovrascriverlo, così i progress
  message scritti durante la run non vengono persi.
- `current_status='running'` viene settato esplicitamente all'avvio
  (oltre a `last_status`), mantenendo coerenza con `BackupJob` /
  `RecoveryJob`.

### Note

- Per Syncoid/BTRFS lo streaming live non è ancora attivo (i comandi
  via `ssh_service.execute` sono bloccanti, non sono streamati per
  riga). L'header iniziale però rende il viewer non più "vuoto".
  Streaming reale richiederà una variante di `ssh_service.execute`
  con callback per linea — backlog.

## [3.17.0] - 2026-05-04

### Aggiunte

- **Nuova modalità di replica VM `pve_native`** — funziona su
  **qualunque storage** (LVM-thin, qcow2-su-dir, NFS/CIFS qcow2, ZFS,
  BTRFS, RBD/Ceph) **senza richiedere ZFS, BTRFS o un PBS server**.
  Sfrutta il meccanismo Proxmox di snapshot consistente disponibile
  nelle versioni recenti.

  Pipeline orchestrata via SSH (executor = nodo source):
  1. **Pre-flight** sul source: `pveversion`, `qm/pct config`,
     `pvesm status`, spazio sufficiente in `dump_dir`.
  2. **Pre-flight** sul dest: storage attivo, VMID dest libero o
     `replace_existing` abilitato.
  3. **`vzdump --mode snapshot --compress <X> --dumpdir <DIR>
     [--bwlimit <kb>]`** sul source.
  4. **`scp`** dell'archivio al dest.
  5. (se `replace_existing`) **`qm stop` + `qm destroy --purge`** sul dest.
  6. **`qmrestore`** (o `pct restore`) **`--storage <X> --unique`** sul dest.
  7. **Override config** (nome / bridge / VLAN / CPU host / suffix) via
     `qm set` riusando le primitive del `proxmox_service` (regex-safe).
  8. **Cleanup** archivio sul dest (sempre) e sul source (se `cleanup_after`).

  ⚠️ **Non è incrementale**: ogni run trasferisce l'archivio completo.
  Per replica con incremento di banda usare `recovery_pbs` (PBS dirty
  bitmap).

- **Nuovo enum `SyncMethod.PVE_NATIVE = "pve_native"`** + 5 colonne
  nuove su `SyncJob` (con migration idempotente):
  - `dump_dir` (default runtime `/var/lib/vz/dump`)
  - `bandwidth_limit_kb` (vzdump `--bwlimit`)
  - `pve_compress` (`zstd|lzo|gzip|none`, default `zstd`)
  - `cleanup_after` (default `True`)
  - `replace_existing` (default `False`)

- **`backend/services/pve_native_replicate_service.py`** (nuovo,
  ~500 righe): orchestratore della pipeline con validazioni
  regex-safe su tutti gli input passati a SSH (no command injection),
  pre-flight robusto, cleanup parziale in caso di failure scp.

- **Frontend wizard JobModal**: nuovo `kind: 'pve_native'` accanto a
  Syncoid/Backup-PBS/Replica-PBS. Step "Avanzate" mostra blocco
  dedicato con `dump_dir`, `bandwidth_limit_kb`, `pve_compress`,
  `cleanup_after`, `replace_existing` + warning chiaro
  "replica completa ad ogni run". Tab dedicato in `Replication.vue`.

- **Endpoint `POST /api/sync-jobs/vm-replica`**: accetta
  `sync_method=pve_native` con early-return — crea **un solo `SyncJob`
  per VM** (vzdump dumpa l'intera VM in un colpo) invece di un job
  per disco come per syncoid/btrfs.

### Note di compatibilità

- I job esistenti `syncoid`/`btrfs_send`/PBS non sono toccati.
- Su nodi con backend non riavviato dopo l'update, l'opzione
  `pve_native` nel wizard è visibile ma `POST` ritornerà 422 finché
  il servizio non viene riavviato (caricamento route nuovi).

### Backlog dichiarato

- `qm remote-migrate` (PVE 8.2+) come quinta modalità: replica live
  cross-cluster con ottimizzazione disco gestita da Proxmox. Richiede
  registrazione `RemoteCluster` (API token) — fuori scope qui.
- Streaming `vzdump --stdout | ssh dest qmrestore -` (no scratch space):
  ottimizzazione opt-in futura.

## [3.16.5] - 2026-05-04

### Correzioni critiche su registrazione VM dopo replica

- **BUG GRAVE — VMID destinazione ignorato** (`services/scheduler.py`):
  `_register_vm_after_sync` chiamava `proxmox_service.register_vm` con
  `vmid=job.vm_id` (il VMID **sorgente**), ignorando completamente
  `job.dest_vm_id`. Risultato: la VM replicata veniva sempre registrata
  con il VMID del sorgente — l'utente vedeva la VM con l'ID di origine
  invece di quello scelto nel wizard, e poteva sembrare di averne due
  (una pre-esistente + una "duplicata"). Ora il scheduler usa
  `job.dest_vm_id or job.vm_id`.
- **BUG — parametri di registrazione persi**: lo stesso scheduler
  passava SOLO `hostname/vmid/vm_type/config_content` al `register_vm`,
  ignorando `dest_storage`, `vm_name_suffix`, `dest_vm_name`,
  `force_cpu_host`, `dest_node_bridges`. Tutte le scelte del wizard
  (override nome, force CPU host, mapping storage, ecc.) erano
  effettivamente no-op nelle run schedulate. Ora vengono passati tutti.

### Aggiunte (parametri rete destinazione)

- **`dest_bridge` + `dest_vlan`** sul modello `SyncJob` + migration
  idempotente. Quando impostati, il `register_vm` sostituisce le
  occorrenze di `bridge=...` (e aggiunge/sostituisce `tag=NN`) nelle
  righe `netN` del config replicato, validati con regex.
- **`dest_vm_name`** override completo del nome (precede il suffisso)
  sul modello `SyncJob`.
- **Wizard JobModal**: i campi `bridge` / `vlan` / `dest_vm_name` del
  passo "Registrazione VM" ora vengono effettivamente trasmessi al
  backend (prima erano popolati nel form ma scartati nel payload).
- **`POST /api/sync-jobs/vm-replica`**: i nuovi campi
  `dest_bridge` / `dest_vlan` / `dest_vm_name` / `force_cpu_host` sono
  validati (regex/range) e persistiti in `SyncJob`.
- **`POST /api/sync-jobs/{id}/register-vm`** (registrazione manuale):
  passa anche bridge/VLAN/nome custom al servizio.

## [3.16.4] - 2026-05-04

### Correzioni

- **JobLogViewer: fallback automatico all'endpoint legacy `/logs`** se
  `/progress` ritorna 404. Su container con backend non riavviato dopo
  l'update (o versione installata < 3.13.0), il viewer non resta più
  bloccato sul placeholder "endpoint non disponibile" — ricostruisce il
  payload combinando `GET /sync-jobs/{id}/logs?limit=1` (per output e
  ultima esecuzione) e `GET /sync-jobs/{id}` (per le metadata). Il
  polling rallenta automaticamente a 5s perché il legacy non offre
  aggiornamento live. Toast informativo "Modalità log compatibile".

## [3.16.3] - 2026-05-04

### Correzioni

- **Pulsante "Esegui" sulla riga VM ora forza la replica di tutti i
  dischi**. Su una VM con piu' dischi (piu' disk-job raggruppati per
  `vm_group_id`), il bottone ▶ era **disabilitato** sulla riga
  aggregata: cliccando non partiva nulla. Risultato: l'utente percepiva
  che "il pulsante non fa niente" e poteva eseguire solo via cron.
  - JobsList: bottone ▶ del gruppo ora attivo, con tooltip che indica
    quanti job verranno avviati.
  - Replication.vue: se il click avviene su un gruppo con piu' job
    Syncoid, chiama il nuovo endpoint dedicato che li avvia in
    parallelo.
  - Backend `POST /api/sync-jobs/vm-group/{id}/run`: forza l'esecuzione
    di TUTTI i disk-job del gruppo (anche se non schedulati), saltando
    solo i job disattivati o gia' in esecuzione (con report
    `jobs_started` / `jobs_skipped` / `skipped_reasons`). Acquisisce
    correttamente il lock `mark_running` per ciascun job per evitare
    double-fire.

## [3.16.2] - 2026-05-04

### Correzioni

- **JobLogViewer**: gestione robusta dell'errore quando l'endpoint
  `GET /api/sync-jobs/{id}/progress` ritorna 404 (es. backend non ancora
  riavviato dopo l'update, o versione installata < 3.13.0). Prima il
  componente generava un toast `"Impossibile leggere il log — API
  endpoint not found"` ad **ogni tick di polling** (1.5s) accumulando
  decine di toast a cascata; ora:
  - su 404/405 il polling si **ferma** subito
  - il toast d'errore si mostra **una sola volta**
  - nel viewer compare un placeholder informativo con la causa
    probabile e l'indicazione di riavviare il servizio
- **JobLogViewer "aggiornato Ns fa"** mostrava un valore epoch
  (~1.7 miliardi) prima della prima risposta perché `lastFetchedAt`
  partiva a `0`. Ora viene inizializzato a `Date.now()` allo start del
  polling, così il piedino mostra `0s` finché non arriva la risposta.

## [3.16.1] - 2026-05-03

### Correzioni

- **Wizard creazione job: storage destinazione non più duplicato**.
  Allo step "Destinazione" il pool ZFS (`dest_pool`) appariva, e poi
  allo step "Registrazione VM" appariva di nuovo lo "Storage destinazione
  (per i dischi)" con praticamente la stessa funzione. Ora per i job
  Syncoid il secondo selettore è nascosto e il backend usa
  automaticamente `dest_pool` come storage Proxmox di destinazione (lo
  step Registrazione VM mostra solo i campi che cambiano: VMID, nome,
  bridge/VLAN, force-cpu).
- **Errore "dataset does not exist" più parlante**.
  `syncoid_service.run_sync` ora fa un **pre-flight check**: prima di
  lanciare syncoid verifica che `source_dataset` esista realmente sul
  nodo executor. Se non esiste, l'errore restituito è
  *"Dataset sorgente 'dev/pve/vm-686-disk-0' non trovato su <host>.
  Verifica che lo storage Proxmox punti al pool ZFS corretto"*
  invece del vecchio output criptico di syncoid (che parlava di lz4 +
  ZFS resume + dataset mancante in mezzo a un blob di stderr).

## [3.16.0] - 2026-05-03

### Coerenza UI (round 2)

- **77 button con emoji** in 18 viste → `<Icon name="..." :size="14" />`
  (Heroicons inline, set unico). Coerenza visiva delle azioni
  ovunque: nelle tabelle, nei toolbar, nelle modali. Nessuna
  ridipendenza, nessun fallback unicode.
- **Modali resistenti al click accidentale**: `JobModal` (wizard
  creazione/modifica replica) e `JobLogViewer` non chiudono piu' per
  click fuori dal modale. La chiusura va fatta esplicitamente con
  "Annulla" / X / **Esc**. Su Esc/Annulla, se il form e' "sporco"
  (step > 0, VM gia' selezionata, modalita' edit) appare un dialog
  di conferma "I dati inseriti andranno persi".

### Note

- `ConfirmDialog` continua a chiudersi per click fuori — è
  intenzionale, è un dialog di sola conferma, nessun dato viene perso.

## [3.15.0] - 2026-05-03

### Coerenza UI

Audit dedicato + tre sprint mirati per uniformare l'interfaccia.

**Foundation aggiunta**:

- `components/ui/ActionButton.vue` — bottone azione standardizzato
  (run/pause/stop/edit/delete/view/logs/info/refresh/download/upload/
  add/copy/restore/test/lock/unlock) con toni semantici hover.
- `stores/confirm.ts` — helper `confirmDelete(name, what)` e
  `confirmDangerous(title, message, confirmText)` per dialoghi
  promise-based standardizzati.
- `style.css` — utility `.h1` / `.h2` / `.h3` per la tipografia,
  `.modal-sm` / `-md` / `-lg` / `-xl` / `-full` per le dimensioni dei
  modali (z-index 1000 unificato), classe globale `.empty-state-cell`
  rifinita.
- `.data-table thead th` ora è **sticky** di default (la tabella deve
  stare in `.table-container`, gia' presente ovunque).

**Sprint 1 — visibilità**:

- `<PageHeader>` applicato a 11 viste (Nodes, VMs, Cluster, LoadBalancer,
  Logs, Settings, HostBackup, Updates, ConfigBackup, BackupJobs,
  RecoveryJobs, MigrationJobs, SyncJobs). Ogni pagina ora ha titolo +
  sottotitolo + icona Heroicons coerente, con slot `#actions` per i
  bottoni di pagina.
- 30+ `confirm()` nativi migrati a `confirmDangerous` /
  `confirmDelete` async — nessun più popup browser, dialog stilato
  promise-based ovunque.

**Sprint 3 — token migration**:

- 19 colori bianchi hardcoded (`color: #fff`, `white`, `#FFFFFF`)
  sostituiti con `var(--color-text-primary)` / `var(--color-bg-surface)`
  in 7 file (LoadBalancer, ReplicationWizard, Nodes, BackupJobs,
  Login, ecc.) — dark theme integrity migliorata.

### Backlog dichiarato

- Migrazione completa di `padding`/`margin` px → `var(--space-*)`
  (~221 occorrenze): non chiusa, basso ROI vs rischio regressioni.
- Sostituzione completa dei badge legacy con `<StatusPill>`: classi
  `.badge-*` esistenti sono già allineate alla stessa palette di
  StatusPill — migrazione cosmetica, non funzionale.
- `<EmptyState>` component nelle tabelle al posto di
  `.empty-state-cell`: richiede wrap `v-if/v-else` attorno alla table,
  più sicuro lasciare la classe stilizzata.
- Breadcrumb su rotte annidate (`settings/*`).

## [3.14.1] - 2026-05-03

### Correzioni

- **`update.sh` Node 18 → niente piu' errore di Vite**:
  rilevamento preventivo di Node < 20.19 piu' robusto + nuovo flag
  `--upgrade-node` che installa Node 20 LTS via NodeSource. In modalita'
  interattiva chiede conferma; in modalita' non interattiva (`-y` /
  `--yes`) procede automatico. Se l'utente rifiuta, il fallback sul
  `frontend/dist` precompilato avviene in silenzio (no piu' "crypto.hash
  is not a function" nello stdout). Il log della build fallita viene
  comunque salvato in `/tmp/dapx-vite-build.log`.
- **`backend/routers/updates.py` (UI updater)**: stessa logica — su
  build fallita scrive un log compatto e ricade sul dist precompilato
  invece di mostrare lo stack trace di Vite.

## [3.14.0] - 2026-05-03

### Sicurezza

- **PBS run_backup / run_restore — input sanitization completa**
  (`backend/services/pbs_service.py`): validazione regex/whitelist su
  hostname, datastore, vmid, mode, compress, vm_type, pbs_user,
  pbs_storage_id, dest_storage, backup_id (sia formato `vm/123/<ts>`
  sia volid `<storage>:backup/...`), dest_vm_name_suffix, fingerprint.
  Chiude potenziale RCE via parametri da DB controllabili.
- **PBS pct restore per LXC** (`run_restore`): scelta corretta del
  tool in base a `vm_type` (qmrestore per qemu, pct restore per lxc).
- **Login rate-limit** (`backend/routers/auth.py`): finestra rolling
  15 min, max 10 tentativi falliti per IP, ritorno 429 con Retry-After.
  Reset al primo login andato a buon fine.
- **Logout server-side effettivo** (`get_current_user`): se l'utente
  ha fatto logout (UserSession.is_active=False) il token JWT residuo
  viene rifiutato anche se non scaduto.
- **Path traversal fix** (`routers/host_backup.py`,
  `routers/config_backup.py`): helper `_safe_join` + check realpath
  contro la directory base; rifiuta nomi contenenti `/`, `\`, `.`,
  `..` o che escono dalla directory autorizzata.
- **Visibilità BackupJob filtrata** (`routers/backup_jobs.py`):
  utenti con `allowed_nodes` ristretto vedono solo job che toccano i
  loro nodi (sorgente o PBS). 403 sull'accesso diretto a job non
  visibili.
- **vm-replica payload sanitization** (`routers/sync_jobs.py`):
  `dest_pool` / `dest_subfolder` / `dest_storage` validati con regex
  ZFS-safe; `dest_vm_name_suffix` whitelisted a 50 caratteri DNS-safe.

### Stabilità / Production-readiness

- **SQLite WAL + foreign_keys + busy_timeout**
  (`backend/database.py`): event listener `connect` che attiva
  `journal_mode=WAL`, `synchronous=NORMAL`, `foreign_keys=ON`,
  `busy_timeout=30000`, `temp_store=MEMORY`. Risolve "database is
  locked" sotto contesa (scheduler + API + UI polling).
- **Schema migrations transazionali**
  (`backend/update_db_schema.py`): wrap BEGIN/COMMIT con rollback su
  errore (no schema parzialmente migrato).
- **Cleanup automatico log** (`update_db_schema.cleanup_old_logs` +
  `services/scheduler._daily_log_cleanup`): JobLog > 30gg e
  AuditLog > 90gg eliminati ogni giorno alle 03:30 UTC. Evita la
  crescita illimitata del DB.
- **Health endpoint reale** (`backend/main.py`): `/api/health` ora
  verifica DB ping e scheduler vivo; ritorna 503 se uno dei due
  fallisce. Pronto per liveness probe / monitoring esterno.
- **Exception handler env-driven**: `DAPX_ENV=development` espone il
  tipo di eccezione nel body 500; in produzione resta nascosto, lo
  stack trace va sempre nei log.
- **update.sh + UI updates.py**: rilevamento preventivo di Node <
  20.19 → skip diretto al fallback su `frontend/dist` precompilato,
  niente più output di errore Vite "crypto.hash is not a function".

### Note

- Lavori posticipati al prossimo ciclo di hardening:
  - cascade `Node → Job` da `CASCADE` a `SET NULL` (cambio schema
    invasivo, richiede pianificazione migration)
  - rollback parziale automatico della replica (cleanup snapshot/
    dataset dest se `register_vm` fallisce)
  - cifratura at-rest dei secrets in DB (Fernet con chiave da env)

## [3.13.0] - 2026-05-03

### Sicurezza / Correttezza (audit completo)

- **Scheduler hardening** (`backend/services/scheduler.py`):
  reset all'avvio dei job rimasti in stato `running` da un crash; lock
  in-memory per chiave job (no double-fire / dataset locked); `last_run`
  settato all'avvio del run (non a fine: un crash non fa più re-fire
  immediato); wrapper `_guarded_execute` che rilascia sempre il lock.
- **`SyncJob.current_status`** aggiunto (allineato a BackupJob /
  RecoveryJob); migrazione idempotente in `update_db_schema.py`.
- **Run manuale anti double-fire** (`POST /sync-jobs/{id}/run`):
  ritorna `409 Conflict` se il job e' gia' in esecuzione.
- **PBS TLS pinning** (`services/pbs_service.py`): `_get_ticket()` e
  `list_backups_api()` accettano `pbs_fingerprint` e verificano lo
  SHA-256 del cert peer prima di trasmettere le credenziali. Se il
  fingerprint non corrisponde la chiamata viene abortita.
- **SSH `authorized_keys` safe-append** (`services/ssh_key_service.py`,
  `services/syncoid_service.py`): encoding base64 della pubkey lato
  remoto. Niente piu' shell-injection con apici/backtick/newline nella
  pubkey, niente piu' "salto" su pubkey con apostrofi.
- **Syncoid input sanitization** (`services/syncoid_service.py`):
  validazione regex su dataset/host/user, whitelist `compress`, regex
  `mbuffer_size`, blacklist metacaratteri shell in `extra_args`.
- **`register_vm` race fix** (`services/proxmox_service.py`):
  validazione VMID + check combinato status/conf-file (rifiuta
  sovrascrittura silenziosa), warning su storage dest mancante.

### Aggiunte

- **Endpoint live-progress** `GET /api/sync-jobs/{id}/progress?tail=200`:
  stato corrente + tail dell'ultimo log; polling-friendly (no WebSocket).
- **Componente `JobLogViewer.vue`**: visualizzatore log full-screen con
  auto-scroll, copia, status pill animata. Integrato nella `JobsList`
  come azione "…" sui job Syncoid.

### Note

- L'endpoint `/progress` per ora esiste solo per i job Syncoid; PBS
  arrivera' nella prossima minor.
- Info-leak su `JobLog` cross-nodo (utenti con `allowed_nodes`
  ristretto): non chiuso in questa release.

## [3.12.3] - 2026-04-30

### Correzioni
- **JobModal · Destinazione**: lo storage ZFS (es. `rpool`) non compariva nella destinazione di una replica. Cause: (1) `pvesm status` ritorna i pool ZFS come `zfspool` mentre il filtro frontend cercava solo `zfs`; (2) i pool ZFS raw non registrati come storage Proxmox (tipico caso di `rpool`) non venivano elencati. Ora il backend aggiunge i pool ZFS via `zpool list` come tipo `zfs`, e il frontend tratta `zfs` e `zfspool` come equivalenti (`backend/routers/nodes.py`, `frontend/src/components/jobs/StoragePicker.vue`).

## [3.12.2] - 2026-04-30

### Correzioni
- **`update.sh`**: il CDN di `raw.githubusercontent.com` ignorava `Cache-Control` e cache-buster query, restituendo per ~5 minuti dopo un push una versione obsoleta (es. `3.12.0` mentre la release era `3.12.1`). Ora lo script usa **GitHub Releases API** (`/releases/latest`) come sorgente primaria — sempre fresca — con il raw `version.json` come fallback.

## [3.12.1] - 2026-04-30

### Correzioni
- **`update.sh`**: lo script si chiudeva silenziosamente subito dopo "Versione disponibile" senza chiedere conferma e senza aggiornare. Causa: `compare_versions` ritorna 1/2 per indicare maggiore/minore e con `set -e` attivo questo abortiva lo script prima del prompt. Ora il return code viene catturato senza far scattare `set -e`.

### Aggiunte
- **`update.sh --yes` / `-y`**: modalità non interattiva per esecuzione tramite `pct exec`, cron, pipe. Lo script rileva anche automaticamente l'assenza di TTY su stdin e assume `yes`.

## [3.12.0] - 2026-04-30

### Aggiunte
- **Sistema notifiche globale** (`stores/toast.ts` + `components/ui/ToastContainer.vue`):
  toast non bloccanti per success/error/warning/info, sostituiscono i
  blocking `alert()` nativi. Override globale di `window.alert` in
  `main.ts` instrada automaticamente i `alert()` legacy verso i toast
  senza modificare le viste esistenti.
- **Dialog di conferma promise-based** (`stores/confirm.ts` +
  `components/ui/ConfirmDialog.vue`): per nuove viste, `confirm()`
  asincrono con titolo/messaggio/danger; quello nativo resta come
  fallback dove ancora usato.
- **Libreria UI condivisa** in `components/ui/`:
  - `Icon.vue` — set Heroicons inline (50+ icone), wrapper unico per
    sostituire gli SVG ad-hoc sparsi nelle viste.
  - `PageHeader.vue` — header coerente (titolo, sottotitolo, icona,
    slot azioni).
  - `StatusPill.vue` — pill di stato unificata
    (success/danger/warning/info/zfs/pbs/neutral) con dot/icon/pulse.
  - `EmptyState.vue`, `LoadingState.vue`, `ErrorState.vue` —
    placeholder coerenti per le tabelle e le sezioni dati.
  - `DataTable.vue` — tabella enterprise riusabile: sticky header,
    sortable per colonna, filtro di testo, paginazione, colonne
    `numeric/mono`, slot `cell-<key>` e `actions`.

### Modifiche
- **`MainLayout.vue` ridisegnato**: sidebar 240px piu' densa, navigazione
  raggruppata (Operativo / Cluster / Repliche & Backup / Sistema),
  icone via componente `Icon`, footer utente con chip + logout. I
  componenti globali `ToastContainer` e `ConfirmDialog` sono montati
  qui per essere disponibili in tutte le viste.
- **`Dashboard.vue` riscritta**: header standardizzato, KPI grid con
  icona tonale (zfs/pbs/info/neutral), tabella metriche con barre di
  progresso ed empty/loading state coerenti.
- **Pulizia emoji nei titoli** delle pagine principali (Nodi, VM, Logs,
  Cluster, Load Balancer, Host Backup, Updates, Config Backup,
  Settings, BackupJobs/RecoveryJobs/MigrationJobs/SyncJobs).
- **`main.ts`**: monta Pinia, intercetta `window.alert` e lo instrada
  al toast store (con fallback nativo se l'override fallisce).

### Note
- Le viste pesanti (LoadBalancer ~3.3k LOC, Cluster ~1.7k, Nodes ~1.1k)
  beneficiano automaticamente del nuovo `alert→toast` ma non sono state
  riscritte: il refactor incrementale puo' procedere usando i componenti
  in `components/ui/` (DataTable, PageHeader, StatusPill).

## [3.11.4] - 2026-04-30

### Correzioni
- **JobModal**: dopo aver scelto l'host sorgente, le VM ora compaiono
  correttamente. L'endpoint `/nodes/{id}/vms` non includeva `node_id` nel
  payload e il getter `vmsByNode()` dello store le filtrava tutte fuori
  (`frontend/src/components/jobs/JobModal.vue`).
- **VMs view**: il pulsante "Configura Replica" sulla riga della VM ora
  apre il nuovo `JobModal` unificato (con preset della VM) invece del
  vecchio `ReplicationWizard` (`frontend/src/views/VMs.vue`).

### Modifiche
- Aggiunta prop `presetVm` a `JobModal` per pre-compilare lo step
  "Origine" quando il modale viene aperto da una vista VM-centrica.

## [3.11.3] - 2026-04-30

### Correzioni
- Allineato `version.json` di root (rimasto a `3.10.17`) alla versione effettiva
  del backend/frontend: ora `update.sh` rileva correttamente le nuove release.
- Sincronizzato l'endpoint `/api/health` (`backend/main.py`) che restituiva una
  versione hardcoded obsoleta (`3.10.12`).


### Aggiunte
- **Modulo unificato Repliche & Backup** (`frontend/src/views/Replication.vue`):
  hub VM-centrico con tab (Tutti / Repliche ZFS / Backup PBS / Replica PBS / PVE
  nativa), KPI in alto, dropdown "+ Nuovo job" che apre il modale unificato
  per Syncoid e PBS.
- **Modale unificato `JobModal`** (`frontend/src/components/jobs/JobModal.vue`):
  wizard a 5 step (Origine VM, Destinazione, Registrazione VM, Pianificazione,
  Avanzate/Notifiche) con stessa esperienza per repliche ZFS e backup/replica
  PBS; modalità edit usa lo stesso layout con campi non modificabili in
  read-only.
- **Componenti riusabili** (`frontend/src/components/jobs/`):
  - `ScheduleEditor.vue` — pianificazione "human-readable"
    (manuale / orario / ogni N ore / giornaliero / ogni N giorni / settimanale
    con giorni multipli / mensile / cron avanzato) con preview live di cron
    e prossime esecuzioni.
  - `StoragePicker.vue` — selettore storage del nodo con rescan e tipizzazione
    (zfs / pbs / any).
  - `BridgeVlanPicker.vue` — bridge dropdown con flag vlan-aware e VLAN tag,
    suggerisce le VLAN già osservate nei config VM.
  - `VMRegistrationFields.vue` — blocco riusabile per la registrazione VM su
    nodo destinazione (VMID, suffisso/nome, storage, bridge+VLAN, force-cpu,
    overwrite, start-vm); registrazione abilitata di default.
  - `JobsList.vue` — tabella enterprise con righe VM espandibili (raggruppa
    job-per-disco di una stessa VM), filtri per stato/testo, polling
    automatico ogni 10s.
- **Pinia store `replicationStore`** (`frontend/src/stores/replication.ts`):
  fonte unica di nodi, VM e job (sync + backup PBS + recovery PBS) mergati
  in un modello `UnifiedJob`.
- **Endpoint `/api/schedule/translate`** (`backend/routers/schedule.py`):
  round-trip `ScheduleConfig` ↔ cron + 5 prossime esecuzioni di anteprima.
- **Endpoint `/api/nodes/{id}/network-config`** (`backend/routers/nodes.py`):
  bridges con flag `vlan_aware` e VLAN già osservate dai config VM, usato dal
  modale di registrazione.
- **Servizio `schedule_translator`** (`backend/services/schedule_translator.py`):
  validazione, conversione e humanize della struttura `ScheduleConfig`
  (manual / hourly / every_n_hours / daily / every_n_days / weekly / monthly /
  advanced).
- **Colonna `schedule_config` JSON** su `sync_jobs`, `backup_jobs`,
  `recovery_jobs`, `host_backup_jobs` (`backend/database.py`,
  `backend/update_db_schema.py`): persistenza della struttura "human"
  accanto al cron raw, retro-compatibile.

### Modifiche
- **`backend/main.py`**: aggancia `update_db_schema()` al lifespan startup
  per applicare le ALTER TABLE idempotenti senza intervento manuale; monta
  il nuovo router `/api/schedule`.
- **Router `sync_jobs.py` / `backup_jobs.py` / `recovery_jobs.py`**:
  i Pydantic Create/Update/Response accettano e ritornano `schedule_config`;
  un helper `_resolve_schedule_pair` allinea cron e config in modo coerente
  alla create, update e bulk vm-replica.
- **`backend/services/syncoid_service.py`**: auto-recovery del lock di
  `zfs receive` orfano sulla destinazione (uccide solo i processi con
  PPID=1, abort di un eventuale resume token, retry una volta) per evitare
  errori "is already target of a zfs receive process" da job invisibili.

### Note
- I job di replica per VM con più dischi ora vengono mostrati come una
  singola riga VM espandibile (raggruppata via `vm_group_id`), mantenendo
  invariata la persistenza per-disco lato DB.
- Il cron raw è ancora editabile dalla modalità "Avanzato" del nuovo
  `ScheduleEditor` per casi non rappresentabili dai preset.
