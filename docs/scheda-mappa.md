---
badge: Vivo
tono: ok
famiglia: 01-nucleo
ordine: 100
stato: manutenzione
prossimo: accendere il syslog verso Wazuh
applicazione: repl
---
cruscotto backup/replica Proxmox (ZFS Sanoid/Syncoid, PBS)

Otto tipologie di attività sotto un solo cruscotto: replica VM, snapshot,
replica dati, sync NAS, backup e recovery PBS, backup host, migrazione live.

**3.27.0**: «Ritorno all'originale», che riporta la produzione dalla replica
accesa alla VM originale con nome e impostazioni suoi (syncoid a ruoli
invertiti, due tempi, disco vecchio messo da parte). In esercizio in due siti.

**3.44.0**: verifica in due passaggi (codice dall'app) per entrare
nell'interfaccia, utente per utente, con codici di recupero e obbligo
generale facoltativo.

**3.62.0**: rollback, ripristini e recovery leggono prima lo stato della
macchina; se non si legge, non partono.

**3.63.0**: una replica è riuscita solo se il suo snapshot è arrivato; se
un nodo non risponde la corsa resta aperta.

**3.64.0**: la conservazione dei backup host lavora davvero (prima gli
archivi si accumulavano), un avviso non arrivato si ripete.

**3.70.0**: il ripristino da Backup PBS usa il datastore dell'elenco
mostrato; una lettura del PBS senza i task non passa più per riuscita.

**3.71.0**: copie dei NAS, ogni cartella segnalata dice il suo caso e cosa
fare; per S3 e SMB si prova dalla condivisa, non da SSH.

**3.72.0**: le copie delle repliche ZFS restano davvero; una replica accesa
non viene più riscritta; file non copiati = corsa «con avvisi».

**Trappola corrente**: il rilascio si fa solo da `main` e finisce alla
release di GitHub (`.claude/rules/rilascio.md`): l'8 settembre una versione
nata su un ramo 35 commit indietro non arrivò mai su `main`.
