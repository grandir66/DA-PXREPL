# Replica di VM senza ZFS — disegno

> 13/12/2026, Riccardo: «potresti immaginare come gestire la replica di vm in proxmox senza zfs come fa
> Asternodis» → «Sì, salva e prepara». **Stato (13/12): il cuore della strada 1 è provato in laboratorio**
> (DA-PX-04 → PX-NAS, replica identica allo snapshot nuovo, accesa senza rete); dettaglio ed elenco di cosa
> non è provato in [`scripts/prove/replica-pbs/PROVA.md`](../scripts/prove/replica-pbs/PROVA.md).

## Perché

`pvesr` e il nostro syncoid replicano solo da ZFS a ZFS, perché si appoggiano agli snapshot di ZFS.
I clienti con LVM-thin, directory, NFS o Ceph restano senza replica. Asternodis
(asternodis.com, commerciale, da 99 $/anno) lo fa su qualunque storage, con copie ogni 1-10 minuti,
prove di ripristino e ritorno all'originale che manda solo i blocchi cambiati. Come funzioni dentro non
lo pubblica: quello che segue è un disegno nostro, non una copia.

L'idea comune alle due strade: non chiedere allo storage cosa è cambiato, ma a QEMU (o a PBS, che
usa la stessa informazione di QEMU).

## Strada 1 — replica che passa da PBS (RPO 10-15 minuti, poco codice)

1. **Sito principale**: backup su PBS ogni 10-15 minuti delle VM protette, col guest agent che congela
   il filesystem. Con la VM accesa QEMU tiene la mappa dei blocchi cambiati (dirty bitmap): il backup
   legge solo quelli.
2. **Verso il DR**: sync job di PBS dal PBS principale al PBS del secondo sito (manda solo i pezzi nuovi).
3. **Nodo DR**: la VM di replica è spenta, disco **raw** su qualunque storage. Il primo giro è un
   `qmrestore` normale. Dal secondo in poi l'**applicatore** confronta l'indice (`.fidx`) dell'ultimo
   snapshot applicato con quello nuovo: l'indice elenca l'impronta di ogni blocco da 4 MiB, e dove
   l'impronta cambia il blocco si legge dallo snapshot (`proxmox-backup-client map`) e si scrive sul
   disco della replica. La replica resta pronta da accendere.
4. **Punti nel tempo**: gli snapshot di PBS, con la sua rotazione. Tornare indietro = applicare lo
   snapshot vecchio (stesso confronto, in senso inverso).
5. **Prova di ripristino**: clone della replica acceso su rete isolata (voce già in `TASKS.md`).

6. **Mappatura prima del primo avvio** (trovato nella prova): la configurazione ripristinata richiama bridge,
   VLAN, snippet `cicustom` e `hookscript` del sito d'origine, e la VM non parte finché non si rimappano.

Pro: DA-PXREPL legge già PBS (3.30.0); dedup, cifratura e verifica le fa PBS; il nostro codice è
l'applicatore più il cruscotto.
Contro: RPO non sotto i 10 minuti; il ritorno all'originale è un giro inverso, non istantaneo.

**Da verificare con la prova** (è lo scopo di `scripts/prove/replica-pbs/`):
- il formato del `.fidx` (intestazione di 4096 byte, poi un'impronta SHA-256 di 32 byte per blocco)
  e che l'impronta sia lo SHA-256 del blocco in chiaro per i backup non cifrati: l'applicatore lo
  controlla da solo con `--verifica`;
- che `proxmox-backup-client map` legga gli snapshot alla velocità che serve;
- quanto dura un giro (confronto + scrittura) per 1 GB di modifiche;
- che la dirty bitmap sopravviva a migrazione e riavvio; dove no, il backup rilegge tutto il disco
  (lento) ma manda comunque solo i pezzi cambiati.

## Strada 2 — motore proprio sui blocchi cambiati (RPO 1-5 minuti, mesi di lavoro)

1. **Prima copia**: dal socket QMP della VM, in una transazione sola, si aggiunge una dirty bitmap e
   si apre una vista congelata del disco (fleecing, `blockdev-backup sync=none` su un'immagine
   temporanea); la vista si esporta in NBD e si copia tutta sul nodo DR.
2. **Ogni pochi minuti**: stessa transazione con una bitmap nuova; alla vecchia si chiedono gli
   intervalli cambiati (NBD block status, contesto `qemu:dirty-bitmap:<nome>`), si leggono dalla vista
   congelata e si mandano al DR su una porta sola, cifrata. Riuscito → la bitmap vecchia si butta;
   fallito → si fonde con la nuova, non si perde niente.
3. **Punti nel tempo sul DR**: snapshot dello storage dove esistono (LVM-thin, Ceph, ZFS); altrove un
   diario inverso (prima di sovrascrivere un blocco se ne salva la versione vecchia).
4. **Failover**: piano con ordine di avvio, cambio di IP, mappatura delle reti. Da lì anche la replica
   tiene una bitmap.
5. **Ritorno all'originale**: con quella bitmap tornano a casa solo i blocchi toccati durante il
   failover.

Trappole note: il socket QMP è anche di `qm` e vzdump (la nostra bitmap non deve scontrarsi con
quella dei backup PBS); su dischi raw la bitmap sparisce a VM spenta o migrata (ripiego: rilettura con
confronto delle impronte); LXC non ha QEMU (snapshot dello storage o rsync); Windows va congelato
con VSS tramite il guest agent.

## Scartate

- **Ceph RBD mirroring**: solo con Ceph su entrambi i siti.
- **DRBD/LINSTOR**: quasi sincrono, pesante da gestire.
- **Proxmox Datacenter Manager**: sposta VM fra cluster, non fa DR.

## Ordine proposto

Prima la prova della strada 1. Se 10-15 minuti di RPO bastano ai clienti, ci si ferma lì e la si porta
nel cruscotto come nuova tipologia di job. Se non bastano, la strada 2 riusa il cruscotto e la parte DR
della strada 1.
