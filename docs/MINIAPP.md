# Mini App Telegram — la plancia mobile

La Mini App è il pannello di controllo di vps1777 **dentro Telegram**: si apre
dal bot (bottone **Pannello** accanto al campo di testo, o quello che manda `/start`) e non
chiede password — l'identità arriva da Telegram, verificata dal server.

## Divisione delle superfici (perché non è un doppione)

| Superficie | Ruolo |
|---|---|
| **`/admin`** (web) | desktop: setup, upload profilo nlm, operazioni pesanti |
| **Mini App** | mobile: azioni frequenti, auth trasparente, un tap dalla chat |
| **bot** | notifiche (col bottone «✓ Fatto» del promemoria) e launcher della Mini App: un comando solo, `/start` (dalla 0.86.0) |

La Mini App è *thin*: chiama endpoint JSON del gateway che riusano la stessa
logica di `/admin` (stessi file di stato, stessi upstream MCP) — zero logica
duplicata da mantenere.

## Cosa fa

- **Stato** — gateway online, versione in esecuzione (badge se c'è una release
  più nuova), connettori MCP con l'URL **mascherato** di default: quello vero
  (da incollare in claude.ai → Settings → Connectors) contiene il
  `gateway_secret`, e si scopre o si copia con un tap esplicito, un connettore
  per volta, che resta nell'audit (H26); riassunto scadenze secret.
- **Notebook** — lista dei notebook NotebookLM; tap su uno → domanda RAG
  direttamente dal telefono (le query lunghe mostrano il tempo trascorso). Dalla
  0.75.0 la risposta porta le **fonti** (numero, titolo, anteprima del passo citato) e
  dice quanti paragrafi **non hanno citazioni** (generati dal modello, non letti dalle
  fonti). La domanda **si ritrova**: se il telefono va in tasca a metà, riaprendo la Mini
  App la riprende, e l'ultima risposta resta in cima alla lista.
- **Archivio** — ricerca **per parole** (FTS5) o **per senso** (`search_ibrida`, dalla
  0.75.0) nell'archivio personale: senza scegliere un DB cerca nel perimetro di default
  (primari e non dichiarati, mai i riservati), o in un DB specifico; snippet evidenziati,
  e per le righe trovate per senso il pezzo che ha colpito. Su ogni risultato
  **contesto** apre i messaggi attorno (`get_context`, tre prima e tre dopo) e **copia
  rif.** copia `db·uuid·ts`, il riferimento da citare in una chat. **Lista dei DB caricati** con scheda
  (messaggi, etichette principali, dimensione, ultimo aggiornamento) ed
  **eliminazione** con conferma (irreversibile; per resettare un archivio:
  elimina e ricarica la fonte con lo stesso nome).
- **Sistema** — scadenze secret in dettaglio, con **«Posticipa il promemoria di 7
  giorni»** quando un secret è da ruotare (e **annulla** finché il rinvio è attivo; dalla
  0.83.0), **update a un tap** (stesso meccanismo del pulsante admin: intent + CLI host,
  con conferma e progress in tempo reale), ultimi eventi audit.

La pagina si può aprire su una scheda precisa con `?vista=stato|notebook|archivio|sistema|conferme`
(nella query, non nel fragment, che Telegram usa per l'`initData`): è quello che fa il
bottone della notifica dei secret, che apre **Sistema**.

## Autenticazione — initData HMAC + owner-only

1. Telegram inietta nella webview `initData`: i dati dell'utente **firmati
   HMAC-SHA256** con una chiave derivata dal token del bot,
   `HMAC_SHA256("WebAppData", token)`.
2. Il frontend la POSTa a `/app/auth`; il server ricalcola l'HMAC
   (`miniapp_core.verify_init_data`, spec Telegram), scarta initData più
   vecchie di 12h (H27), e verifica che l'utente sia **l'owner**
   (`TELEGRAM_OWNER_ID`): chiunque altro riceve 403, anche con initData valida.
   Un rifiuto della firma ha due risposte, perché i rimedi sono opposti:
   **401 `init_data_expired`** se la firma è giusta e l'initData è solo
   vecchia (si riapre il pannello dal bot), **401 `invalid_init_data`** se la
   firma non torna con la chiave del gateway (di solito la chiave è rimasta
   quella di un token vecchio: `tools/rotate-secret.sh telegram_bot_token`).
   Il pannello legge il campo `error` e dice la causa.
   Il gateway **non ha il token** (H54): ha solo la chiave derivata, dal secret
   `telegram_webapp_secret` (`TELEGRAM_WEBAPP_SECRET_FILE`). La derivazione è a
   senso unico — chi ha la chiave può verificare le firme di questa Mini App ma
   non risalire al token, quindi non può parlare come il bot. Se non c'è né la
   chiave né il token, `/app/auth` risponde **503 `bot_token_not_configured`**.
   L'endpoint `/app/auth` è **rate-limited** (20 richieste / 5 min per-IP, dal
   v0.25.0): oltre la soglia risponde 429.
3. Se ok, emette un **JWT `typ=miniapp`** (1h) che il frontend usa come Bearer
   su `/app/api/*`. Alla scadenza la pagina si ri-autentica da sola (initData
   vale 12h; oltre, bisogna riaprire il pannello dal bot).
4. Su **ogni** richiesta `/app/api/*` il server riverifica che il `sub` del
   token sia ancora l'owner configurato (H27): la firma prova solo che il token
   è stato emesso, non che l'owner sia lo stesso. Se l'owner cambia o viene
   tolto dal `.env`, i token già emessi smettono di valere subito (401, con un
   evento `miniapp_bearer_not_owner` nell'audit), senza aspettare la scadenza.

Perché è solido:
- l'HMAC non è forgiabile senza la chiave derivata dal token del bot; il
  server non si fida di `initDataUnsafe` (dati lato client) ma solo della firma
  verificata;
- l'owner-check è **server-side**, all'emissione e a ogni richiesta: il bot
  mostra il bottone solo all'owner, ma non ci si fida del client (difesa in
  profondità);
- l'owner-gating è **fail-closed** (dal v0.22.0): se `TELEGRAM_OWNER_ID` manca o
  è malformato (→ 0), `/app/auth` risponde **503 `owner_not_configured`** e NEGA
  tutti — non lascia più passare chiunque abbia una initData valida
  (`is_owner` ritorna False quando l'owner non è configurato);
- niente CSRF necessario: gli endpoint usano il Bearer header, mai cookie —
  un form cross-origin non può forgiarlo;
- `typ=miniapp` è un boundary separato: quel token non vale né come `access`
  (proxy MCP) né come `admin` (pannello web).

## La conferma per entrare nel pannello

Si accende da `/admin/accesso`. Da lì in poi la password da sola non apre il pannello:

1. dopo la password la pagina mostra un numero di due cifre;
2. il bot manda un messaggio con un bottone, che apre la Mini App su `?vista=conferme`;
3. la Mini App dice da quale indirizzo arriva la richiesta e che browser dichiara di essere, e mostra tre
   numeri: si tocca quello visto sull'altro schermo. Un numero sbagliato, o «Non sono io», annulla la richiesta;
4. il pannello si apre da solo.

La richiesta vive tre minuti. Dopo due rifiuti in un quarto d'ora non ne partono altre per un quarto d'ora.

**Anche per i connettori.** Con la conferma accesa, «Autorizza» sulla pagina di consenso di un connettore nuovo
mostra un altro numero: la Mini App dice come si presenta l'applicazione, dove va il permesso, quale servizio e che
cosa potrà fare. Il sì vale solo per quella combinazione. I connettori già collegati non la chiedono per lavorare; se
l'applicazione rifà il collegamento da capo, sì.

**Che cosa la tiene su.** Il gateway verifica la firma Ed25519 che Telegram mette in `initData` (campo
`signature`), con la chiave pubblica di Telegram e l'id del bot con cui la conferma è stata accesa. L'HMAC delle
altre rotte si calcola dal token del bot; questa firma no, quindi chi avesse il token non potrebbe confermare. La
firma deve essere nata dopo la richiesta e conferma una volta sola: se la Mini App era già aperta, si chiude e si
riapre dal messaggio.

**Se il telefono o il bot non funzionano**: `vps1777 login-codice` sul server ([CLI.md](CLI.md#vps1777-login-codice)).
Il codice si scrive nella pagina della conferma, dopo la password.

**Se cambi bot** (un bot nuovo, non un token nuovo dello stesso): entra col codice, spegni la conferma da
`/admin/accesso`, configura il bot e riaccendila. Con la conferma accesa `/admin/setup` non cambia il bot, il
proprietario e l'indirizzo pubblico.

**Limiti**: tornando a una versione che non la conosce si rientra con la sola password, e se si perde il volume
del gateway rinasce spenta (la pagina Setup lo dice). Accenderla chiude le altre sessioni del pannello, non i
connettori già autorizzati: quelli si revocano da `/admin/connettori`.

## Endpoint

| Endpoint | Metodo | Auth | Cosa fa |
|---|---|---|---|
| `/app` | GET | — | la pagina (CSP con nonce per-risposta) |
| `/app/auth` | POST | initData | valida + emette JWT miniapp |
| `/app/api/overview` | GET | Bearer | versione, upstreams, riassunto secret |
| `/app/api/plugins` | GET | Bearer | connettori MCP con URL **mascherato** di default; l'URL vero solo con `?reveal=<nome>` e un tap esplicito (H26) |
| `/app/api/notebooks` | GET | Bearer | lista notebook (via nb1777-mcp) |
| `/app/api/ask` | POST | Bearer | domanda RAG su un notebook: un giro aspetta al massimo 20 s e risponde `{stato: "in_corso"}` o `{stato: "pronta", answer, fonti, senza_citazioni?, nota?}`; la pagina rilancia con `ripresa: true` (nb1777 si aggancia alla query in corso, nessuna riga d'audit nuova) e il gateway tiene la risposta pronta 30 minuti |
| `/app/api/archive/dbs` | GET | Bearer | DB dell'archivio con scheda (righe, etichette, top, dimensione, mtime) |
| `/app/api/archive/db/delete` | POST | Bearer | elimina un DB (irreversibile, con audit) |
| `/app/api/archive/search` | POST | Bearer | ricerca per parole (`modo: "parole"`, FTS5, default) o per senso (`modo: "senso"`, `search_ibrida`, timeout 120 s per il primo caricamento del modello); `{results, modo, saltati?, solo_parole?}` (`solo_parole`: i DB in cui «per senso» non si è potuto cercare) |
| `/app/api/archive/context` | POST | Bearer | i messaggi attorno a un risultato `{db, uuid}` (`get_context`, 3+3, righe troncate a 2000 caratteri) |
| `/app/api/secrets` | GET | Bearer | scadenze secret (da `secrets_status.json`) e, dalla 0.83.0, `posticipato_fino_a` |
| `/app/api/secrets/posticipa` | POST | Bearer | `{giorni}` (1-30, 0 annulla): il promemoria quotidiano di `secrets-status` tace fino a quella data; scrive `onboarding/secrets_posticipa.json`, audit `secrets_posticipa` (P18) |
| `/app/api/audit` | GET | Bearer | ultimi eventi audit |
| `/app/api/conferme` | GET | Bearer | le richieste di entrare nel pannello ancora vive: tre numeri fra cui scegliere, mai quello giusto |
| `/app/api/conferme/rispondi` | POST | Bearer + `init_data` nuova | `{id, numero, init_data}` (`numero` null = «non sono io»); 403 `init_data_vecchia` se la firma di Telegram non è di adesso |
| `/app/api/update/state` | GET | Bearer | running vs latest + progress updater |
| `/app/api/update` | POST | Bearer | richiede l'update (intent → CLI host); rifiuta i downgrade |

Tutte le risposte `/app/auth` e `/app/api/*` escono con `Cache-Control:
no-store` (middleware, path-based). Gli endpoint parlano con gli upstream MCP
chiamandoli per nome (`nb1777`, `archive` — i nomi di default in
`GATEWAY_UPSTREAMS`): se un'installazione li rinomina, rispondono 503 con
messaggio chiaro.

## Configurazione

- **`TELEGRAM_OWNER_ID`** in `.env` (lo stesso usato dal bot): il gateway lo
  riceve via compose e limita `/app/auth` a quell'utente. Se è vuoto/0 (o
  malformato) la Mini App **non si apre a nessuno**: `/app/auth` risponde 503
  (`owner_not_configured`) e nega tutti — fail-closed dal v0.22.0. Configuralo
  comunque sempre in produzione, o il pannello resta inaccessibile.
- **`secrets/telegram_webapp_secret.txt`**: la chiave derivata dal token con
  cui il gateway verifica `initData`. La scrivono `setup.sh` (a ogni lancio), `deploy.sh` (anche con
  `--apply`, quando il pannello gli passa il token), l'installer e
  `tools/rotate-secret.sh telegram_bot_token`; la CLI
  `vps1777` la ricalcola dal token prima dei suoi `compose up`, così segue
  anche una rotazione del token. Senza, `/app/auth` risponde 503
  `bot_token_not_configured`.
- **HTTPS obbligatorio**: Telegram apre le Mini App solo su URL https con
  certificato valido. Con `PUBLIC_BASE` non-https il bot non mostra il bottone
  (e `/start` spiega il perché).
- Il **menu button** del bot viene impostato automaticamente all'avvio del bot
  (`set_chat_menu_button` → "Pannello" → `PUBLIC_BASE/app`). Non serve
  configurare nulla in BotFather; se in BotFather esiste una *Main Mini App* o
  un menu button legacy con un URL vecchio, quello **vince sul client** finché
  non lo aggiorni/disabiliti lì (Bot Settings → Configure Mini App).

## Limiti noti

- La domanda in corso e l'ultima risposta stanno nel `localStorage` della webview, solo
  su quel telefono; il gateway tiene le risposte pronte in memoria per 30 minuti, quindi
  un riavvio del gateway le perde (riaprendo, la Mini App rifà la domanda). Oltre i 30
  minuti anche nb1777 dimentica la query, e la domanda riparte da capo.
- `Same-Origin Restriction` di Telegram (auto-on da luglio 2026) è già
  rispettata: la pagina chiama solo il proprio origin.
- Il token miniapp dura 1h e non è revocabile singolarmente prima della
  scadenza (ruotare `oauth_signing_secret` invalida tutto).
