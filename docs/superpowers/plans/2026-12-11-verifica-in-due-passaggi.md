# Verifica in due passaggi (2FA) per entrare nell'interfaccia — piano

> **Stato: proposto, aspetta l'ok di Riccardo (11/12/2026).** Niente codice prima del sì.
> Livello di controllo: **completo** (zona rossa: autenticazione, sessione e gettoni, gestione dei segreti).
> Checklist e decisioni: `TASKS.md`, sezione «2026-12-11 — Verifica in due passaggi».

## Richiesta

Riccardo, 11/12: «prevedere, all'interno del sistema, un modulo per la two-factor authentication
all'applicativo, per evitare di far accedere all'interfaccia solo con la password di utenti:
un'opzione abilitabile utente per utente».

## Decisioni di Riccardo (11/12, risposte alle quattro domande)

1. **Secondo fattore: solo codice dall'app** (TOTP, 6 cifre ogni 30 secondi: Google o Microsoft
   Authenticator e simili). Niente codice per email.
2. **Recupero: tutte e tre le vie.** 10 codici di recupero monouso; l'admin azzera la 2FA di un altro
   utente; un comando da root sull'appliance per azzerarla quando l'unico admin resta chiuso fuori.
3. **Chi decide: utente e admin.** L'utente la accende e la spegne dal suo profilo; l'admin la può
   imporre a un utente (che la configura al prossimo accesso, prima di entrare) e la può azzerare.
4. **Obbligo generale: sì, di serie spento.** Impostazione «2FA obbligatoria per»: nessuno / admin e
   operator / tutti. Parte da «nessuno»; si accende sito per sito.

## Com'è oggi (letto nel codice l'11/12)

- Login in `backend/routers/auth.py` (`POST /api/auth/login`): prima Proxmox (se `auth_method=proxmox` e
  c'è un nodo), poi locale. Alla fine emette un gettone di accesso (8 ore) e uno di rinnovo (7 giorni),
  JWT HS256 firmati con `DAPX_SECRET_KEY` (`services/auth_service.py`), con `iat`.
- `POST /api/auth/refresh` **non guarda le sessioni**: un gettone di rinnovo vale 7 giorni anche dopo il logout.
  `get_current_user` controlla la revoca in modo grossolano (basta una sessione attiva qualsiasi dell'utente).
- Chi entra con un account Proxmox valido viene creato al volo in `users` come `operator` (`admin` con privilegi alti).
- **Gettoni API: non ci sono.** La tabella `api_keys` esiste in `database.py`, ma nessuna rotta la usa:
  tutto passa dal login. La 2FA quindi copre ogni accesso all'interfaccia e all'API.
- Il download dei backup di configurazione (`routers/config_backup.py`) accetta un gettone qualsiasi che
  porti `sub`, anche di rinnovo (già nella valutazione di sicurezza del 25/11). Per questo la «sfida» del
  secondo passo **non sarà un JWT**: sarà una stringa casuale tenuta solo in memoria, inutilizzabile altrove.
- `services/secrets.py` cifra con Fernet ma, se la cifratura fallisce, **salva in chiaro** (scelta voluta
  per SMTP e webhook). Per il segreto TOTP non va bene: serve un involucro che fallisce chiuso.
- Un solo processo uvicorn (`--workers 1` in `install.sh`, e lo stesso nel `docker-compose.yml`): le sfide
  in memoria bastano; un riavvio le perde e l'utente rifà il login.
- Domarc oggi: **un solo utente, `admin` locale**; `auth_method=proxmox` ma nessun nodo di
  autenticazione impostato.

## Come funziona dopo

### Login

1. `POST /api/auth/login` come oggi (password locale o Proxmox, stesse regole, stesso limite di 10 errori
   per IP in 15 minuti). Poi:
   - utente **senza 2FA e senza obbligo** → risposta identica a oggi (gettoni subito);
   - utente **con 2FA attiva** → `{"secondo_fattore": "codice", "sfida": "...", "scade_tra": 300}`, nessun gettone;
   - utente **con obbligo** (imposta dall'admin, o per l'impostazione generale) ma senza 2FA →
     `{"secondo_fattore": "configura", ...}`.
2. `POST /api/auth/login/codice {sfida, codice}`: codice dell'app (finestra di ±30 secondi) oppure codice di
   recupero (`XXXX-XXXX`, vale una volta). Giusto → gettoni e sessione, come oggi. Sbagliato → 401 e conta nel
   limite per IP; dopo **5 errori la sfida muore** e si rifà il login. La sfida scade dopo **5 minuti**.
   Lo stesso codice non vale due volte (si ricorda l'ultimo passo usato: `totp_ultimo_passo`).
3. Configurazione obbligata: `POST /api/auth/login/configura {sfida}` genera il segreto (resta nella sfida,
   in memoria), `POST /api/auth/login/configura/conferma {sfida, codice}` lo salva cifrato, accende la 2FA,
   restituisce i gettoni **e i 10 codici di recupero** (mostrati una volta sola).
4. `last_login` e la riga di registro `login_success` si scrivono solo a secondo passo superato.
   Chi entra con Proxmox fa il secondo passo uguale: il segreto sta sulla sua riga in `users`.

### Profilo (l'utente su di sé)

- `GET /api/auth/me/2fa` → stato (attiva, da quando, imposta, codici rimasti).
- `POST /api/auth/me/2fa/configura` → segreto in attesa (in memoria, 10 minuti) e indirizzo `otpauth://`.
- `POST /api/auth/me/2fa/conferma {codice}` → accende, dà i codici di recupero, chiude le altre sessioni
  e restituisce gettoni nuovi.
- `POST /api/auth/me/2fa/disattiva {codice}` → spegne; **rifiutata se è imposta** (dall'admin o dall'obbligo).
- `POST /api/auth/me/2fa/codici-recupero {codice}` → 10 codici nuovi, i vecchi non valgono più.
- Si conferma col **codice dell'app** (o di recupero), non con la password: così vale anche per chi entra
  con Proxmox, che in `users` non ha password.

### Admin

- `PUT /api/auth/users/{id}/2fa {imposta}` → impone o toglie l'obbligo a quell'utente.
- `POST /api/auth/users/{id}/2fa/azzera` → toglie segreto e codici, chiude le sue sessioni. Non su se stesso
  (per sé si passa dal profilo, col codice).
- `GET`/`PUT /api/auth/2fa/obbligo` → `nessuno` | `admin_operator` | `tutti` (chiave `auth_2fa_obbligo` in
  `system_config`, rotta dedicata che controlla il valore). Un valore sconosciuto letto dal database vale
  come `tutti` e scrive un avviso nel registro: un obbligo in più non chiude fuori nessuno, uno in meno sì.
- `UserResponse` guadagna `totp_attiva` e `totp_imposta`.

### Comando sull'appliance (ultima risorsa)

`backend/azzera_2fa.py`, lanciato come `update_db_schema.py`:

```bash
cd /opt/dapx-unified/backend && /opt/dapx-unified/venv/bin/python3 azzera_2fa.py <utente>
```

`--elenca` mostra chi ha la 2FA (solo nomi e stato). Azzera segreto e codici, chiude le sessioni, scrive
`2fa_azzerata_da_shell` nel registro. Non serve `DAPX_SECRET_KEY`.

### Revoca dei gettoni quando la 2FA cambia

Nuova colonna `users.token_validi_dal`. Accendere, spegnere o azzerare la 2FA la mette all'ora attuale e
chiude le sessioni; `get_current_user` e `/refresh` rifiutano un gettone con `iat` precedente
(«Sessione revocata, effettua nuovamente il login», frase che esiste già). Senza questo, chi avesse già un
gettone di rinnovo preso con la sola password continuerebbe a entrare per 7 giorni.

### Segreto e codici

- Segreto TOTP: 160 bit casuali (`secrets`), salvato con `services/secrets.encrypt_secret` (Fernet, prefisso
  `enc:v1:`) dentro un involucro **che fallisce chiuso**: se la cifratura non riesce non salva niente; se la
  decifratura non riesce il login si ferma con «Segreto della verifica in due passaggi illeggibile: chiedi
  all'amministratore di azzerarla» e una riga di registro, senza il valore.
- Calcolo TOTP con la libreria standard (`hmac`, `hashlib`, `struct`: RFC 6238, SHA-1, 6 cifre, 30 s),
  provato coi vettori dell'RFC. **Nessuna dipendenza nuova nel backend**, quindi niente da installare con pip
  sulle appliance.
- Codici di recupero: 10, alfabeto senza caratteri ambigui, salvati come HMAC-SHA256 con `DAPX_SECRET_KEY`
  in una tabella nuova `codici_recupero_2fa` (utente, impronta, usato_il). HMAC e non bcrypt: dieci bcrypt a
  ogni tentativo costerebbero 2-3 secondi.
- Mai nei log né nelle risposte d'errore: segreto, indirizzo `otpauth://`, codici. Registro (`audit_logs`):
  `2fa_attivata`, `2fa_disattivata`, `2fa_imposta`, `2fa_obbligo_tolto`, `2fa_azzerata` (con chi l'ha fatto),
  `2fa_azzerata_da_shell`, `login_2fa_failed`, `codice_recupero_usato`, `codici_recupero_rigenerati`,
  `2fa_obbligo_generale`.

### Codice QR

Nel frontend con la libreria `qrcode` (npm, MIT): finisce nel bundle compilato sul Mac, le appliance non
installano niente. Il QR si disegna nel browser dall'indirizzo `otpauth://`; emittente `DA-PXREPL`, nome
dell'account `<utente>@<indirizzo della pagina>`, così nell'app si distinguono Domarc e DTS.

## Migrazione dello schema

- `users`: `totp_segreto VARCHAR(255)`, `totp_attiva BOOLEAN DEFAULT 0`, `totp_attivata_il DATETIME`,
  `totp_imposta BOOLEAN DEFAULT 0`, `totp_ultimo_passo INTEGER`, `token_validi_dal DATETIME`.
  Colonne nel modello `User` e `_ensure_column` in `backend/update_db_schema.py` (idempotente; `update.sh`
  lo esegue già a ogni aggiornamento).
- Tabella nuova `codici_recupero_2fa`: la crea `create_all`.
- Tutte nullable o con default: gli utenti di oggi restano senza 2FA ed entrano come prima.
- Prima dell'aggiornamento a Domarc: snapshot del CT 332 (`pct snapshot 332 pre-2fa-20261211` sul nodo
  che ospita il CT, indirizzo in `ACCESSI.md`) e copia di `dapx.db`.

## Interfaccia, riquadro per riquadro

Componenti esistenti: `card`, `form-group`, `form-input`, `btn`, `alert alert-danger`, `badge badge-*`,
`data-table`, `modal`, `confirmDangerous`, `Icon`. All'`Icon` mancano tre simboli lucide (già nel progetto):
`shield-check`, `copy`, `download`: si aggiungono alla sua mappa. Stati sempre con segno e testo (✓ ▲ ✕ ●).

1. **Login, passo «Codice»** (stessa scheda del login, 400 px): sottotitolo «Verifica in due passaggi»;
   frase «Apri l'app di autenticazione e scrivi il codice di 6 cifre di DA-PXREPL»; un campo grande a
   caratteri fissi (`inputmode=numeric`, `autocomplete=one-time-code`, fuoco già dentro, accetta l'incolla);
   pulsante «Verifica» a tutta larghezza; sotto, due collegamenti: «Usa un codice di recupero» (il campo
   passa a `XXXX-XXXX`) e «← Torna al login». Errori nell'`alert-danger` di oggi: «✕ Codice non valido,
   tentativi rimasti: 3»; «✕ Tempo scaduto, rifai il login» (e si torna al passo 1).
2. **Login, passo «Configura»** (obbligo): frase «Per questo utente la verifica in due passaggi è
   obbligatoria: configurala per entrare»; 1. «Inquadra il codice QR con Google Authenticator, Microsoft
   Authenticator o un'app simile» e QR da 180 px su fondo bianco; «Non riesci a inquadrarlo? Scrivi questa
   chiave:» chiave a gruppi di 4 a caratteri fissi e pulsante «Copia»; 2. «Scrivi il codice di 6 cifre che
   mostra l'app», campo e pulsante «Attiva ed entra».
3. **Riquadro «Codici di recupero»** (dopo ogni attivazione e rigenerazione, nel login e nel profilo):
   avviso «▲ Salvali adesso: non li vedrai più. Ognuno vale una volta sola, se perdi il telefono»; griglia
   di 10 codici su due colonne a caratteri fissi; pulsanti «Copia» e «Scarica .txt»; casella «Li ho salvati
   in un posto sicuro», che sblocca «Continua».
4. **Impostazioni → Profilo**, scheda nuova sotto «Cambia password», titolo «Verifica in due passaggi»:
   stato «● Spenta» oppure «✓ Attiva dal 11/12/2026 · 8 codici di recupero rimasti», più «obbligatoria»
   se imposta. Spenta: due righe di spiegazione e pulsante «Attiva», che apre nella scheda gli stessi pezzi
   del riquadro 2 e poi il 3. Attiva: «Nuovi codici di recupero» e «Disattiva», tutti e due chiedono il
   codice attuale in un `modal` piccolo; se è imposta, al posto di «Disattiva» la nota «Imposta
   dall'amministratore: non la puoi spegnere».
5. **Impostazioni → Utenti**, tabella: colonna nuova «2FA» fra «Auth» e «Azioni»: `badge-success`
   «✓ Attiva», `badge-warning` «▲ Da configurare» (imposta ma non ancora fatta), `badge-secondary`
   «— Spenta»; accanto, «obbligatoria» in piccolo se imposta. Azioni: pulsante piccolo «Imponi 2FA» /
   «Togli obbligo» (icona `shield-check`) e «Azzera 2FA» (icona `rotate-ccw`, rosso, solo se attiva e non
   su se stessi) con `confirmDangerous`: «Azzerare la 2FA di <utente>? Al prossimo accesso entrerà con la sola
   password, o dovrà riconfigurarla se è obbligatoria. Le sue sessioni aperte vengono chiuse.»
6. **Impostazioni → Generale**, scheda «Autenticazione» di oggi: sotto il metodo, campo «Verifica in due
   passaggi obbligatoria per» con tre voci: «Nessuno (decide il singolo utente)», «Admin e operator»,
   «Tutti gli utenti»; nota «Chi non l'ha ancora configurata la configura al prossimo accesso, prima di
   entrare». Si salva col pulsante che c'è già.

Testi nuovi in `frontend/src/locales/it.json` e `en.json`; le frasi fisse d'errore del backend anche in
`frontend/src/locales/backend-en.json`.

## File toccati

| File | Cosa |
| --- | --- |
| `backend/services/due_fattori.py` (nuovo) | TOTP, segreto cifrato che fallisce chiuso, codici di recupero, sfide in memoria, regola dell'obbligo |
| `backend/routers/due_fattori.py` (nuovo) | rotte del secondo passo, del profilo, dell'admin e dell'obbligo; montato su `/api/auth` in `main.py` |
| `backend/routers/auth.py` (**zona rossa**) | il blocco «genera token» diventa una funzione riusata dal secondo passo; il login devia verso la sfida; controllo `token_validi_dal` in `get_current_user` e `/refresh`; due campi in `UserResponse` |
| `backend/database.py` (gialla) | colonne in `User`, tabella `CodiceRecupero2FA` |
| `backend/update_db_schema.py` | sei `_ensure_column` |
| `backend/azzera_2fa.py` (nuovo) | comando da shell |
| `backend/main.py` (gialla) | una riga: il router nuovo |
| `backend/tests/test_due_fattori_2026_12_11.py` (nuovo) | prove |
| `frontend/src/views/Login.vue`, `stores/auth.ts`, `services/auth.ts` | i due passi del login |
| `frontend/src/components/auth/` (nuovi) | `ConfiguraDueFattori.vue` (QR, chiave, codice), `CodiciRecupero.vue` |
| `frontend/src/views/settings/UserProfile.vue`, `UserManagement.vue`, `views/Settings.vue` | riquadri 4, 5, 6 |
| `frontend/src/components/ui/Icon.vue` | tre simboli |
| `frontend/package.json` | `qrcode` |
| locali, `CHANGELOG.md`, 5 file di versione, `frontend/dist/` | rilascio 3.44.0 |

## Rischi

1. **Chiusi fuori.** A Domarc c'è un solo admin. Difese: codici di recupero, `azzera_2fa.py`, e
   l'obbligo che parte spento. Il comando si prova a Domarc con `--elenca` subito dopo l'aggiornamento.
2. **`DAPX_SECRET_KEY` cambiata** → segreti illeggibili → login fermo con la frase chiara, poi azzeramento
   da shell. Va scritto in `CONTEXT.md`, fra le trappole.
3. **Orologio del CT spostato** → codici rifiutati. La finestra è ±30 s; all'aggiornamento si confronta l'ora
   del CT con quella del nodo.
4. **Cambio del login in zona rossa.** Per chi non ha la 2FA la risposta resta identica: le prove di
   `test_auth.py` di oggi devono restare verdi senza toccarle.
5. **Riga Proxmox cancellata** → al prossimo login Proxmox l'utente rinasce senza 2FA. L'obbligo generale lo copre.
6. **Browser con il JS vecchio dopo l'aggiornamento**: tocca solo chi ha la 2FA, e all'aggiornamento non ce
   l'ha nessuno.

## Prove (backend, pytest; scritte prima e viste fallire, perché è zona rossa)

- TOTP: vettori dell'RFC 6238; codice di ±30 s accettato, di ±60 s rifiutato; stesso codice due volte rifiutato.
- Utente senza 2FA: login identico a oggi (gettoni subito).
- Utente con 2FA: niente gettoni al primo passo; **codice giusto** → gettoni; **sbagliato** → 401 e
  tentativi che scendono; 5 sbagliati → sfida morta; **sfida scaduta** (orologio spostato) → 401; **codice
  scaduto** (passo fuori finestra) → 401.
- Codice di recupero: vale una volta, la seconda no; il conteggio scende.
- Obbligo: utente imposto → `configura`; conferma col codice giusto → gettoni e 10 codici; obbligo generale
  `admin_operator` vale per operator e non per viewer; valore sconosciuto → vale come `tutti`.
- Profilo: disattivare chiede un codice valido ed è rifiutato se imposta.
- Admin: azzera un altro utente (e il suo vecchio gettone di rinnovo non vale più); non può azzerare se
  stesso; un viewer riceve 403.
- Segreto: nel database comincia con `enc:v1:`; con la cifratura guasta l'attivazione fallisce e non salva in
  chiaro; in tutti i log catturati durante attivazione e login non compaiono il segreto, i codici, l'indirizzo
  `otpauth://`.
- `azzera_2fa.py` su un database di prova: azzera e scrive il registro.
- Frontend: `npm run lint`, `npm run build:check`. Una schermata a 1920 di ognuno dei riquadri 1-6 sui
  server di prova di `.claude/launch.json`, col giro completo nel browser (codici calcolati dal segreto di prova).

## Passi

- [x] 1. Prove del backend (falliscono) — `backend/tests/test_due_fattori_2026_12_11.py`
- [x] 2. Servizio `due_fattori.py` e colonne (prove del servizio verdi)
- [x] 3. Rotte e modifica del login — 73 verdi con `test_auth.py`
- [x] 4. `azzera_2fa.py` — 3 prove verdi (`TestComandoShell`)
- [x] 5. Frontend: login, profilo, utenti, impostazioni, testi in due lingue — `npm run lint` e `npm run build:check` esito 0
- [x] 6. Giro nel browser in locale a 1920 (database usa e getta): i sei riquadri visti, codici calcolati dal segreto di prova
- [x] 7. Revisione del ramo (`reviewer`): 4 difetti da correggere, corretti con 4 prove viste fallire (commit `15520b3`)
- [x] 8. Rilascio 3.44.0 da `main` — commit `8928dff`, tag e release `v3.44.0` («Latest»), `version.json` su `main` = 3.44.0; cancello del backend 738 verdi
- [ ] 9. Domarc (aspetta l'ok di Riccardo): snapshot del CT 332, aggiornamento, verifica (rotte nuove in `/openapi.json`, colonne,
      ora del CT, `azzera_2fa.py --elenca`, log senza segreti); poi Riccardo accende la 2FA sul suo utente col telefono
- [x] 10. `CONTEXT.md`, `docs/scheda-mappa.md`, consuntivo qui

Lavoro su un ramo `feature/due-fattori`, fuso in `main` al rilascio. DTS non si tocca.

## Fuori da questo lavoro (da proporre a parte)

- ~~Download dei backup di configurazione: accetta gettoni di rinnovo e non guarda la revoca~~: corretto
  nella 3.44.0 dopo la revisione. Resta il `?token=` nell'indirizzo (finisce nei log del proxy), da togliere a parte.
- Ruolo predefinito `viewer` per chi entra con Proxmox, o login Proxmox spento dove non serve (valutazione del 25/11).
- `/refresh` che controlla anche le sessioni chiuse col logout, non solo `token_validi_dal`.

## Consuntivo (11/12/2026)

**Fatto.** Verifica in due passaggi con codice dall'app (TOTP), accesa utente per utente; recupero con 10 codici
monouso, azzeramento da parte dell'admin e `azzera_2fa.py` da shell; obbligo imposto dall'admin al singolo utente
e obbligo generale (nessuno / admin e operator / tutti, di serie nessuno). Rilasciata come 3.44.0.

**Mancante.** Domarc non è ancora aggiornata: aspetta il sì di Riccardo, poi snapshot del CT 332 e copia di
`dapx.db`. DTS non si tocca finché non lo dice lui.

**Scostamenti dal piano.**
- Revoca dei gettoni con un contatore (`users.versione_token`, claim `ver`) al posto di `token_validi_dal`: con
  una data, un gettone emesso nello stesso secondo della revoca restava valido.
- Nessuna icona nuova: `shield`, `key` e `rotate-ccw` c'erano già.
- Dopo la revisione: limite per utente sui codici sbagliati (10 in 15 minuti), che il piano non prevedeva; il
  download dei backup di configurazione, messo «fuori da questo lavoro», è stato corretto qui perché la revoca
  dichiarata dalla 2FA lì non valeva.

**Consigli.**
- Accendere la 2FA dal profilo chiedendo anche la password attuale (minore della revisione: con un gettone
  rubato si può chiudere fuori il titolare).
- Il cambio password potrebbe revocare i gettoni con `versione_token`, dando un gettone nuovo alla sessione
  corrente come fa già la 2FA.
- La pagina Impostazioni aperta da un operator chiede una rotta solo admin (`/api/settings/auth/config`) e
  mostra un errore: difetto vecchio, visto durante il giro nel browser.
