# Client Salvanza per PBS preparati da DA-PXREPL — design

**Data:** 13/12/2026 · **Livello di controllo:** leggero (Riccardo, 13/12) · **Stato:** approvato il design in chat, spec da approvare

Riccardo, 13/12: «dovremmo pensare a come integrare la funzione in da-repl per semplificare
l'install e la config dei client»; poi «sarebbe quasi utile che fosse da-repl stesso a
scaricare i file, presentarli come download».

## Obiettivo

Da DA-PXREPL, con un pulsante per PC, ottenere un pacchetto che installa e configura il client
Salvanza su un computer di un cliente e lo fa salvare su un PBS gestito da noi, cifrato, nel
namespace del cliente, con un gettone suo che si può revocare.

## Cosa sappiamo di Salvanza (letto il 13/12 su `Salvanza/salvanza_client`, 2.1.0)

- Installer Windows `Salvanza-<versione>-windows-x64.msi`; installazione silenziosa
  `msiexec /i <msi> /qn CONFIGFILE="<percorso assoluto>"`. Il file è un'esportazione delle
  impostazioni (`bundleVersion: 1`, `config.pbs_servers`, `default_pbs_id`, `scheduledJobs`):
  l'installer la applica come SYSTEM prima che parta il servizio, cifra i segreti per il
  computer (DPAPI), non ne fa copie. Se il file non si legge l'installazione torna indietro
  (codice 1603). Rilanciare lo stesso comando riapplica il file. Esempio:
  `installer/deploy-settings.example.json`; guida: `installer/DEPLOYMENT.md`.
- Lo stesso lo fa il programma del servizio con l'argomento `-apply-settings <percorso>`
  (`gui/settings_deploy.go`).
- La chiave di cifratura **non** viaggia nel file: il server indica un percorso,
  `encryption_key_file`, e il file della chiave deve esistere lì. Formato della chiave: quello
  di `proxmox-backup-client key create`; senza passphrase (`"kdf": null`) non serve altro.
- Con `backupId` vuoto ogni computer salva sotto il proprio nome (`host/<nome>`).
- Impostazioni in `C:\ProgramData\Salvanza`, aperte solo ad amministratori e SYSTEM.
- Linux: pacchetti deb e rpm, servizio `salvanza.service`, impostazioni in
  `/var/lib/salvanza`. **Non verificato** come applicare lì un file preparato: si guarda
  nella tappa 2.
- L'MSI non è firmato; ogni rilascio pubblica `SHA256SUMS.txt` e un'attestazione di
  provenienza di GitHub.

Provato a mano il 13/12 sul PBS-DA dalla VM 117 DA-VDI-RG: connessione, primo backup
(2,0 GB), secondo backup incrementale (meno di 10 KB caricati); dettaglio in `TASKS.md`.

## Decisioni (Riccardo, 13/12)

1. **Un gettone per PC**, non uno per cliente: con un gettone condiviso ogni PC legge e
   ripristina i backup degli altri.
2. **File e comando**, niente accesso di DA-PXREPL ai PC: si scarica un pacchetto e lo si
   lancia sul PC.
3. **Una chiave di cifratura per cliente**, copia di sicurezza in `domarc.kdbx` a cura di
   Riccardo.
4. **DA-PXREPL scarica e tiene gli installer** e li offre come download, dentro il pacchetto.
5. **Windows prima, Linux dopo**; il sistema è un campo del PC fin dall'inizio.
6. Livello leggero.

## Cosa si costruisce

### Tappa 1 — Windows

**A. Installer in DA-PXREPL** (`backend/services/client_salvanza/installer.py`)

- Impostazione `client_salvanza_versione` (vuota all'inizio): la sceglie un amministratore.
  Nessun aggiornamento automatico.
- «Scarica versione»: legge il rilascio `v<versione>` dall'API pubblica di GitHub, scarica
  `SHA256SUMS.txt` e l'MSI Windows x64, confronta l'impronta. Se non coincide il file si
  cancella e l'errore si vede a schermo. File in
  `/var/lib/dapx-unified/client-salvanza/<versione>/`, insieme a un `impronta.txt`.
- «Carica a mano» per le appliance senza accesso a GitHub: l'amministratore carica MSI e
  `SHA256SUMS.txt`, stesso controllo.
- L'attestazione di provenienza si valuta nel piano: entra solo se si verifica senza
  programmi in più sull'appliance; altrimenti la si dichiara non fatta.

**B. Clienti e PC sul PBS** (`backend/services/client_salvanza/pbs.py`)

Tutto passa dall'ssh verso il nodo PBS che DA-PXREPL usa già (`ssh_service.execute`, come
`pbs_raccolta.py`). Nomi controllati con `argomenti_sicuri` e citati con `shlex.quote`.

- **Nuovo cliente** (nodo PBS, datastore, codice cliente del CRM, nome):
  - namespace `clienti/<codice>` (crea anche `clienti` se manca);
  - utente `cl-<codice>@pbs`, senza password, commento «creato da DA-PXREPL»;
  - permesso DatastoreBackup all'utente su `/datastore/<ds>/clienti/<codice>`;
  - chiave di cifratura creata sul PBS con
    `proxmox-backup-client key create <tmp> --kdf none`, letta e cancellata nello stesso
    comando; in DA-PXREPL la si salva con `encrypt_secret`. Si mostra una volta la sua
    impronta e il pulsante «Scarica chiave» per la copia in `domarc.kdbx`.
  - Il namespace già creato si riusa, non è un errore (trappola del 13/12:
    `proxmox-backup-debug api create …/namespace` crea e poi esce con 101; si usa
    `proxmox-backup-manager` dove c'è e si rilegge sempre l'elenco).
- **Nuovo PC** (cliente, nome del PC, sistema = `windows`):
  - gettone `cl-<codice>@pbs!<nome-pc>` con `proxmox-backup-manager user generate-token`;
  - permesso DatastoreBackup anche al gettone, stesso percorso (sul PBS il gettone ha
    permessi suoi);
  - il segreto resta in memoria il tempo di comporre il pacchetto: **mai nel database, mai
    nei log**.
- **Revoca PC**: toglie gettone e suo permesso; il PC resta in elenco come «revocato».
- **Rifai pacchetto**: toglie il gettone e ne crea uno nuovo (per un pacchetto perso).

**C. Pacchetto del PC** (`backend/services/client_salvanza/pacchetto.py`)

Uno zip, prodotto al volo e servito una volta, che contiene:

| File | Contenuto |
|---|---|
| `Salvanza-<versione>-windows-x64.msi` | dalla cartella dell'installer |
| `impostazioni.json` | esportazione Salvanza: un server (`baseurl` `https://<pbs>:8007`, `certfingerprint` letto con `proxmox-backup-manager cert info`, `authid`, `secret`, `datastore`, `namespace`, `encryption_key_file`), un insieme di backup predefinito (sotto) |
| `chiave-<codice>.json` | la chiave del cliente |
| `installa.cmd` | lo script, sotto |
| `LEGGIMI.txt` | tre righe: estrarre, tasto destro su `installa.cmd` → Esegui come amministratore, cancellare la cartella dopo |

Percorso della chiave sul PC: `C:\ProgramData\Salvanza\chiavi\chiave-<codice>.json`
(uguale su tutti i PC del cliente).

`installa.cmd` (da eseguire come amministratore):

1. controlla di essere amministratore, altrimenti si ferma con un messaggio;
2. crea `C:\ProgramData\Salvanza\chiavi`, ci copia la chiave e la apre solo ad
   Administrators e SYSTEM (`icacls`);
3. `msiexec /i "%~dp0Salvanza-….msi" /qn CONFIGFILE="%~dp0impostazioni.json" /l*v "%TEMP%\salvanza-install.log"`;
4. cancella `impostazioni.json` in ogni caso, poi dice se l'installazione è riuscita
   (codice di `msiexec`) e dove sta il log.

Insieme di backup predefinito, modificabile per cliente (campi del cliente):
`C:\Users`, ogni giorno alle 12:30, VSS acceso, esclusi `*\Downloads`,
`*\AppData\Local\Temp`, `*.iso`, `backupId` vuoto.

**D. Dati** (migrazione nel modo del repo: `backend/update_db_schema.py`)

- `salvanza_clienti`: id, node_id, datastore, namespace, codice, nome, utente_pbs,
  chiave_cifrata, chiave_impronta, cartelle, orario, esclusioni, creato, creato_da.
- `salvanza_pc`: id, cliente_id, nome, sistema, token_id, stato (`attivo` | `revocato`),
  creato, creato_da, ultimo_pacchetto.

**E. Rotte** (`backend/routers/client_salvanza.py`), tutte riservate agli amministratori,
ognuna con una riga nel registro degli accessi (`registro_accessi`), senza segreti:
installer (stato, scarica, carica), clienti (elenco, crea, scarica chiave), PC (elenco, crea
con pacchetto, rifai pacchetto, revoca).

**F. Interfaccia**: scheda «Client» in Backup PBS. Si propone oggetto per oggetto prima di
scriverla (regola grafica). Oggetti previsti: riquadro «Installer» (versione, impronta,
«Scarica versione», «Carica a mano»), elenco clienti con «Nuovo cliente», elenco PC del
cliente con «Nuovo PC», «Rifai pacchetto», «Revoca».

### Tappa 2 — Linux (dopo)

Pacchetto con deb e rpm e uno `installa.sh`. Da verificare prima: come si applica un file di
impostazioni su Linux (`-apply-settings` del servizio?) e dove va la chiave.

### Tappa 3 — Vista dei PC (dopo, è la strada A)

In «Stato e ripristino» i gruppi `host/…` dei namespace `clienti/…`: ultimo backup, età,
esito, avviso se un PC non salva da N giorni. Da correggere insieme: `pbs_service.py` tratta
come VM tutto ciò che non è `ct`.

## Errori e casi limite

- Nodo PBS non raggiungibile o comando fallito: si dice quale passo, niente viene registrato
  in DA-PXREPL; i passi già fatti sul PBS si rileggono e si riusano al tentativo dopo.
- Gettone creato ma pacchetto non composto (installer mancante): si toglie il gettone.
- Chiave cifrata che non si decifra (`decrypt_secret` la restituisce com'è): si rifiuta il
  pacchetto con errore, mai un pacchetto con una chiave sbagliata.
- Nome PC già usato nel cliente: errore, si propone «Rifai pacchetto».
- Installer della versione scelta non scaricato: «Nuovo PC» resta disattivato.

## Come si verifica

- Prove mirate (`backend/tests/test_client_salvanza.py`): i comandi composti per il PBS
  (nomi citati, nessun valore dell'utente non controllato), il contenuto dello zip e
  dell'`impostazioni.json`, il segreto assente dal database e dai log, il rifiuto con chiave
  non decifrabile, il controllo dell'impronta dell'installer.
- Prova sul PBS-DA con un cliente di prova: Riccardo lancia il pacchetto sulla VM 117
  DA-VDI-RG; il backup deve riuscire e risultare cifrato sul PBS; dopo «Revoca» il backup
  successivo deve essere rifiutato.
- Interfaccia: una schermata a 1920 della scheda.

## Cosa non fa

Non installa sui PC da remoto, non aggiorna Salvanza sui PC già installati (si rilancia un
pacchetto nuovo), non cancella backup né namespace, non gestisce la conservazione (resta ai
prune job del PBS), non tocca l'appliance di DTS finché Riccardo non lo dice.

## Cosa diventa difficile in futuro

Le chiavi dei clienti stanno in DA-PXREPL, cifrate con `DAPX_SECRET_KEY`: perdere quella
chiave o il database senza la copia in `domarc.kdbx` rende illeggibili i backup dei PC.
Cambiare il percorso della chiave sui PC dopo il rilascio richiede di rilanciare il pacchetto
su ogni PC.
