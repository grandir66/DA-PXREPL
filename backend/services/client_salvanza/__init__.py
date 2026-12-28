"""Client Salvanza per PBS preparati da DA-PXREPL (3.51.0).

Spec: 2026-12-13-client-salvanza-design.md, nel repository privato DA-PXREPL-note.
Riccardo, 13/12/2026: «semplificare l'install e la config dei client»; «che fosse da-repl
stesso a scaricare i file, presentarli come download».

- `installer`: scarica e controlla gli installer di Salvanza, li tiene accanto al database.
- `pbs`: crea sul nodo PBS namespace, utente, permessi, gettoni e chiave del cliente.
- `pacchetto`: compone lo zip del PC (installer, impostazioni, chiave, installa.cmd).

Il segreto di un gettone non entra mai nel database né nei log: vive il tempo di comporre lo zip.
"""
