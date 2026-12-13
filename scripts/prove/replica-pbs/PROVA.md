# Prova della replica via PBS (strada 1)

Disegno e motivi: [`docs/replica-senza-zfs.md`](../../../docs/replica-senza-zfs.md). Questa cartella è una
**prova**: lo script non fa parte del prodotto, non è chiamato dal backend e non va sulle appliance.

## Cosa si vuole sapere

1. Il formato del `.fidx` è quello supposto (intestazione di 4096 byte, poi un'impronta di 32 byte per
   blocco) e l'impronta è lo SHA-256 del blocco in chiaro. Lo dicono `confronta` (si ferma se la lunghezza
   non torna) e `applica --verifica` (si ferma al primo blocco che non torna).
2. La replica aggiornata così si accende e ha i dati dello snapshot nuovo.
3. Quanto dura un giro (confronto + scrittura) per qualche GB di modifiche, e a che velocità legge
   `proxmox-backup-client map`.
4. RPO reale con un backup ogni 10-15 minuti su una VM che scrive.

## Cosa serve (da scegliere prima di partire)

- Un nodo Proxmox di laboratorio con storage **non ZFS** (LVM-thin, o una directory con dischi raw) che
  faccia da nodo DR, e una VM di prova piccola (Debian, 8-16 GB) da proteggere, su qualunque nodo.
- Un PBS raggiungibile da tutti e due, con un datastore di prova e un token che abbia solo
  `DatastoreBackup` sul datastore. Per la prova non serve il secondo PBS né il sync job.
- Accesso root al PBS (per copiare i `.fidx` dal datastore) e al nodo DR.
- Mai una VM o un datastore di un cliente; mai la 192.168.4.42.

Le credenziali del token si prendono dal kdbx (`domarc.kdbx` su DA-Link) e vanno solo nelle variabili
d'ambiente di `proxmox-backup-client` (`PBS_REPOSITORY`, `PBS_PASSWORD`, `PBS_FINGERPRINT`), mai in un file.

## Passi

Le righe con `<…>` vanno riempite coi nomi veri scelti sopra. I comandi girano sul **nodo DR** salvo dove
è scritto altrimenti.

1. **Due backup della VM di prova** sul datastore di prova, a 15 minuti uno dall'altro, mentre la VM
   scrive (per esempio `dd if=/dev/urandom of=/root/prova bs=1M count=500` dentro la VM fra il primo e il
   secondo). Dal nodo dove gira la VM:

   ```bash
   vzdump <vmid> --storage <storage-pbs-di-prova> --mode snapshot
   ```

2. **Primo giro = ripristino completo** del primo backup come VM di replica, con disco raw sullo storage
   non ZFS:

   ```bash
   qmrestore <storage-pbs-di-prova>:backup/vm/<vmid>/<data-primo-backup> <vmid-replica> --storage <storage-non-zfs> --unique 1
   ```

   `--unique 1` cambia MAC e identità: la replica non deve mai accendersi sulla stessa rete con gli
   stessi indirizzi della VM vera.

3. **Copiare i due indici** dal PBS (sul PBS, percorso del datastore dalla sua configurazione):

   ```bash
   scp root@<pbs>:<percorso-datastore>/vm/<vmid>/<data-primo-backup>/drive-scsi0.img.fidx /root/prova-replica/vecchio.fidx
   scp root@<pbs>:<percorso-datastore>/vm/<vmid>/<data-secondo-backup>/drive-scsi0.img.fidx /root/prova-replica/nuovo.fidx
   ```

4. **Confronto** (legge solo i due file):

   ```bash
   cd /root/prova-replica && python3 applica_delta.py confronta vecchio.fidx nuovo.fidx
   ```

5. **Montare lo snapshot nuovo** in sola lettura:

   ```bash
   proxmox-backup-client map vm/<vmid>/<data-secondo-backup> drive-scsi0.img
   ```

   Stampa il dispositivo (`/dev/loopN`).

6. **A vuoto, con verifica** (non scrive niente):

   ```bash
   cd /root/prova-replica && python3 applica_delta.py applica vecchio.fidx nuovo.fidx --sorgente /dev/loopN --destinazione <disco-della-replica> --vmid <vmid-replica> --verifica
   ```

   `<disco-della-replica>` per LVM-thin è `/dev/<vg>/vm-<vmid-replica>-disk-0` (`pvesm path <storage>:vm-<vmid-replica>-disk-0`
   lo dice per qualunque storage). Se la verifica si ferma, il formato non è quello supposto: ci si ferma e
   si guarda il sorgente di PBS prima di andare avanti.

7. **Davvero**, con la replica spenta:

   ```bash
   cd /root/prova-replica && python3 applica_delta.py applica vecchio.fidx nuovo.fidx --sorgente /dev/loopN --destinazione <disco-della-replica> --vmid <vmid-replica> --verifica --applica
   proxmox-backup-client unmap /dev/loopN
   ```

8. **Controllo**: si accende la replica su una rete isolata (bridge senza uscita) e si guarda che
   `/root/prova` esista con la dimensione giusta. Se c'è, la strada 1 regge.

9. **Misure** da scrivere nel `TASKS.md`: blocchi cambiati e MiB, durata e MiB/s dell'applicatore, durata
   del secondo backup. Poi lo stesso con un backup ogni 10 minuti per un'ora, per l'RPO reale.

## Pulizia a fine prova

Si spengono e si tolgono la VM di replica e la VM di prova (`qm destroy`), e si potano i backup di prova
dal datastore di prova. Il nodo e il PBS restano com'erano.

## Prova già fatta sul Mac (13/12/2026)

Dischi finti nello scratchpad, indici costruiti con lo stesso formato supposto, blocchi da 64 KiB:
`confronta` trova i 3 blocchi cambiati (compreso l'ultimo, parziale); `applica` a vuoto non tocca la
replica; con `--applica` senza `qm` rifiuta; con un `qm` finto che dice «stopped» scrive e la replica
diventa uguale allo snapshot nuovo (`cmp`); un indice tronco viene rifiutato. **Non provato con un
`.fidx` vero**: è il passo 4 di sopra.

## Prova in laboratorio (13/12/2026, Riccardo: «puoi provare una qualunque vm del cluster domarc 40.1,2,3,4 vs il nodo 99.1»)

- **Sorgente**: VM 113 DA-COLLECTOR-PX04 (DA-PX-04), due backup giornalieri già presenti su PBS-BACK
  (192.168.16.123, datastore Synology, non cifrati): 07/12 18:02 e 08/12 18:02. Nessun backup nuovo, la VM
  vera non è stata toccata.
- **Destinazione**: PX-NAS (192.168.99.1), che raggiunge PBS-BACK sulla 8007. Storage di prova `prova-replica`
  di tipo **directory** con dischi raw (su un dataset ZFS-LARGE, ma per Proxmox è una directory: è il caso
  NFS/directory, non LVM-thin). Storage PBS di prova `PBS-PROVA` verso lo stesso PBS-BACK. Il PBS di
  destinazione (VM 201 RG-PBS4) **non è stato usato**: niente sync job.
- **Esiti**:
  - formato del `.fidx` confermato: 69.632 byte = 4096 + 2048 impronte, 2048 blocchi da 4 MiB per 8 GiB;
  - `qmrestore` del backup vecchio: 39 s (230 MB/s); `verifica-disco` contro l'indice vecchio: 0 blocchi
    diversi su 2048 (11,2 s). Quindi l'impronta è proprio lo SHA-256 del blocco in chiaro;
  - un giorno di modifiche = **23 blocchi, 92 MiB**. A vuoto con verifica 1,3 s (lettura dallo snapshot
    montato con `map`, 68 MiB/s); scrittura vera 0,2 s;
  - `verifica-disco` contro l'indice nuovo: **0 blocchi diversi**: la replica è identica allo snapshot nuovo;
  - accesa con la scheda scollegata (`link_down=1`): il guest agent risponde dopo 80 s, filesystem `/` montato.
- **Trovato**: la prima accensione è fallita perché la configurazione ripristinata richiama cose che esistono
  solo nel sito d'origine: lo snippet `cicustom` e lo `hookscript` in `local:snippets/`, e il bridge
  `vmbr_int`. Serve un passo di **mappatura** (bridge, VLAN, snippet, hookscript) prima del primo avvio: è la
  «mappatura delle reti» del disegno, e va fatta per ogni VM.
- **Non provato**: sync verso il PBS di destinazione; RPO con backup ogni 10-15 minuti; LVM-thin come
  destinazione (sul PX-NAS `local-lvm` ha 11 GB liberi, troppo pochi); dischi cifrati; LXC; VM con più dischi.
- **Pulizia fatta**: VM 9113, storage `PBS-PROVA` e `prova-replica`, dataset `ZFS-LARGE/prova-replica`,
  cartella `/root/prova-replica` e copia della password del PBS (con `shred`) tolti dal PX-NAS.
