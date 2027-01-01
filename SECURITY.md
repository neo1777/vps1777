# Security Policy

> **English overview.** vps1777 is a self-hosted OAuth 2.1 gateway for MCP servers.
> Security posture in brief: only the gateway faces the network (backend on
> `internal:true` Docker networks, one per service, shared only with the gateway: `H117`); non-root containers with `cap_drop: ALL` (exceptions:
> the backup job, root with only three capabilities, no network and the repo read-only, `H82`; the optional Caddy
> proxy, root with `NET_BIND_SERVICE` only (plus `DAC_OVERRIDE` with the `caddy-dns01` feature, to read its token); the optional Portainer, root with the Docker socket, loopback-only);
> secrets via Docker `secrets:` (files mounted read-only in `/run/secrets/`), never env vars; releases are
> cosign-signed and verified **fail-closed**, images pinned by digest from the first
> update on (a fresh install runs by tag until then, `H22`); age-encrypted
> two-tier backups with the private key off the VPS; pre-update snapshots with
> automatic rollback; per-IP rate limiting and proxy-only `X-Forwarded-For` trust;
> weekly Trivy scans (actionable-only) plus a monthly workflow that recounts the fixable CVEs on the published images and opens an issue;
> among the running services, the NotebookLM Google-session volume is mounted only
> by `nb1777-mcp` (the backup job reads it solely to encrypt it).
> **Reporting a vulnerability**: please do **not** open a public issue. Open a private
> GitHub Security Advisory on this repository
> (see *Reporting a Vulnerability* below) — never post exploit details publicly. The rest of this document is in Italian (the project's
> native language — see the README's language policy): it is the full defensive
> review of July 2026, the threat model, the third-party data flows and the known
> residuals, and it is kept current release by release.


## Supported Versions

Pre-1.0: solo l'ultima `main` riceve security fix.

## Reporting a Vulnerability

**Non** aprire una issue pubblica.

Apri una *GitHub Security Advisory* privata sul repo (scheda *Security* → *Report a
vulnerability*: la vede solo il manutentore) con:
- Descrizione della vuln
- Step di riproduzione (PoC se possibile)
- Impatto stimato
- Tuo nome/handle per il credit (se desideri)

Mi impegno a:
- Confermare ricezione entro **48h**
- Valutare e rispondere con un piano entro **7 giorni**
- Patchare e disclosure coordinata: 90 giorni se la severity lo richiede, prima se è semplice

I tempi si registrano in [`security/tempi-segnalazioni.yml`](security/tempi-segnalazioni.yml): per
ogni segnalazione, quando è arrivata e quando è stata confermata (solo l'id dell'advisory, niente
del suo contenuto). Una conferma oltre le 48 ore, o che manca da più di 48 ore, fa diventare rossa
la CI (`tools/tests/test_tempi_segnalazioni.py`).

## Security model

vps1777 espone su Internet **solo** il gateway (porta 443 via Tailscale Funnel / Caddy /
Cloudflared; col profilo Caddy è pubblicata anche la 80) — rimisurabile con `tools/tests/test_porte_con_bind.py` (nessuna porta
pubblicata nuda nei compose) e con `tools/tests/test-onboarding-8080-bind.sh` (la
finestra 8080 dell'onboarding, l'eccezione nota di questa riga).

> ⚠️ **CINQUE PERCORSI CAMBIANO QUESTA RIGA, e NESSUNO chiede il permesso.** Quando il
> Funnel non risponde, l'installazione scrive `GATEWAY_BIND=0.0.0.0` nel `.env` e il
> gateway finisce in ascolto **su tutte le interfacce, sulla 8080 in HTTP** — non più solo
> sulla 443 via tunnel.
>
> | dove | quando scatta |
> |---|---|
> | [`deploy.sh`](deploy.sh) ramo `TS_FALLBACK` | il Funnel è configurato ma **non risponde da questo PC** — ed è `deploy.sh` stesso a mettere `TS_FALLBACK=1`, non l'operatore |
> | [`deploy.sh`](deploy.sh), percorso principale (dal 22/11/2026) | il Funnel è stato acceso ma la **conferma da questo PC** non riesce: lo script apre la 8080 come ripiego, senza passare da `TS_FALLBACK` |
> | [`installer/engine.py`](installer/engine.py) | il **login Tailscale** non si completa entro 90s |
> | idem | il Funnel risulta attivo sulla VPS ma **non raggiungibile dal PC** |
> | idem | il Funnel **non è confermato** (MagicDNS/HTTPS o `nodeAttr funnel` mancanti) |
>
> ⚠️ **`TS_FALLBACK` non è un interruttore da attivare: è una variabile interna** che lo
> script si imposta da solo. Chi cerca «come si abilita» non trova niente da abilitare —
> il fallback **è già automatico**, e scatta proprio quando il Funnel fallisce, cioè nel
> momento in cui chi installa sta guardando un messaggio d'errore e non un `.env`.
>
> Il *soggetto* della garanzia resta vero (è sempre e solo il gateway); cambiano **la porta
> e il canale**, e passare da HTTPS-via-Funnel a HTTP-in-chiaro sull'indirizzo pubblico è
> precisamente la proprietà che questa riga promette.
>
> Non è un difetto dell'installer: l'alternativa (una VPS irraggiungibile, e dire
> all'utente «entra e sistema» dopo avergli detto che non serviva) è peggiore. **È un
> difetto della frase**, che descrive lo stato normale e tace su quello d'eccezione — e chi
> legge un modello di sicurezza sta leggendo proprio per sapere quando la garanzia non vale.
>
> 🔎 Come si controlla, su una macchina qualsiasi: `grep ^GATEWAY_BIND= ~/vps1777/.env`
> (`0.0.0.0` = il fallback è attivo) e `ss -tlnp | grep :8080`.
>
> 🔒 **Chi la richiude (26/12/2026).** Prima nessuno: quando l'indirizzo HTTPS cominciava a funzionare la
> porta restava aperta, e niente lo diceva. Ora `vps1777 check` la guarda ogni giorno, la pagina Salute la
> mostra e parte un avviso su Telegram; `vps1777 porta --chiudi` la chiude, e torna indietro da sola se
> l'HTTPS non risponde.

> **La porta del pannello di setup: dalla 0.41.0 è sul loopback su tutti e tre i profili.**
> `compose.onboarding.yaml` pubblica il pannello su **`${ONBOARDING_BIND:-127.0.0.1}:8080`**: raggiungibile dalla macchina, non dalla rete. **Con `caddy` e `cloudflared` al pannello si arriva dal dominio HTTPS del proxy**, che è servito dal primo avvio perché la destinazione è configurata prima — `CADDY_DOMAIN` è obbligatorio in `.env` ([`compose.ingress.caddy.yaml`](compose.ingress.caddy.yaml), `CADDY_DOMAIN: ${CADDY_DOMAIN:?…}`), e per cloudflared il tunnel è pre-creato con l'hostname che punta a `http://gateway:8080` e il token in `secrets/cloudflared_token.txt`. **In ogni caso, e per `tailscale` prima che il tunnel esista, resta la via del tunnel SSH**: `ssh -L 8080:127.0.0.1:8080 <utente>@<vps>`, poi `http://127.0.0.1:8080/admin/setup` dal proprio computer.
>
> | profilo | l'overlay onboarding | la 8080, per default | chi la lega al loopback |
> |---|---|---|---|
> | `tailscale` | **escluso** da `deploy.sh` | **loopback** | `${GATEWAY_BIND:-127.0.0.1}` sul gateway |
> | `caddy` | **incluso** | **loopback** | `${ONBOARDING_BIND:-127.0.0.1}` nell'overlay |
> | `cloudflared` | **incluso** | **loopback** | idem |
>
> **La porta sull'host non serve ai due proxy**: `ingress/Caddyfile` fa `reverse_proxy gateway:8080` **per nome**, e `cloudflared` sta sulla rete `ingress` — entrambi raggiungono il gateway dalla rete Docker. Il chicken-and-egg che l'aveva motivata è di **tailscale**, dove l'authkey si mette dal pannello e quindi prima del pannello non c'è tunnel.
>
> Il ramo è in [`deploy.sh`](deploy.sh) (`if [ "$INGRESS" = "tailscale" ]`): per tailscale l'esposizione la gestisce `GATEWAY_BIND` e l'overlay pubblicherebbe una seconda porta in conflitto; per gli altri due l'overlay resta nel comando di avvio. **Il risultato è lo stesso — loopback — ma per due vie diverse: chi tocca una delle due non ha toccato l'altra.**
>
> **`ONBOARDING_BIND=0.0.0.0` rimette la porta su tutte le interfacce**, ed è un tradeoff dichiarato, non una scorciatoia: il form di primo setup chiede `tailscale_authkey`, `telegram_bot_token`, `telegram_owner_id`, `public_base` ([`onboarding.py`](services/gateway/app/onboarding.py)), e il login admin viaggia in HTTP — con `PUBLIC_BASE` non ancora `https` il cookie di sessione **non è `Secure`** ([`admin.py`](services/gateway/app/admin.py), il `secure=` del cookie admin), quindi password e sessione passano in chiaro sulla rete. Serve davvero in un caso: **il certificato ACME che non arriva** (DNS non propagato, porta 80 chiusa), in cui il pannello non è raggiungibile via HTTPS. Chi lo usa richiude rilanciando senza quella variabile.
>
> 🔴 **Questa garanzia vale dalla `0.41.0` in avanti, e non è retroattiva.** Una macchina installata con una versione precedente e **non ancora aggiornata** ha la 8080 su `0.0.0.0` come prima: il default sta nel `compose.onboarding.yaml` che ha sul disco, non in questo documento. Chi vuole sapere se la propria è esposta guarda lì, non qui. *E chi aggiorna deve saperlo prima: se accedeva al pannello via `http://<IP>:8080`, dopo l'aggiornamento non ci arriva più — serve l'HTTPS del proxy o il tunnel SSH (vedi [`CHANGELOG.md`](CHANGELOG.md), 0.41.0).*
>
> 🖐️ *Perché questo blocco è cambiato tre volte in ventiquattro ore (02→03/08): prima diceva che l'eccezione «dura quanto il primo setup» — falso, `deploy.sh` includeva l'overlay in base al **profilo**, non allo stato dell'onboarding; poi è stato corretto in «stato di esercizio» — vero fino alla 0.41.0; ora il default è cambiato e quella riga sarebbe falsa dall'altro verso. **Se tocchi il bind della 8080, questo paragrafo fa parte della modifica.***
>
> 🖐️ *Il pannello resta dietro autenticazione: `setup_view` chiama `_require_admin` come prima istruzione — non c'è una finestra in cui chiunque arrivi possa configurarlo.*

Threat model dichiarato:
- Backend (archive-mcp, nb1777-mcp, bot, ocr e il lavoro a profilo `ingest`) su reti Docker `internal: true`, **una per servizio** e condivisa col solo gateway (l'OCR anche con `ingest`, `H117`) — non raggiungibili dall'esterno, e un contenitore compromesso non vede gli altri; il job `indice-notturno` gira senza rete (`network_mode: none`) (nb1777-mcp e bot hanno anche un'uscita ciascuno, senza porte pubblicate: possono uscire, e dalla rete non si raggiungono — [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)). **Chi può già eseguire comandi sull'host**, con qualunque utente, raggiunge invece ogni servizio su ogni rete Docker, anche `internal`: fra l'host e i contenitori non c'è un confine, e la seconda difesa (un segreto che il servizio verifica) è la parte di `H117` ancora da fare; nessun servizio pubblica `ports` in `compose.yaml` (`H48`)
- OAuth 2.1 + DCR + PKCE per i client OAuth (claude.ai e gli altri client MCP). La Mini App di Telegram **non** passa da OAuth: verifica la firma dell'`initData` di Telegram, controlla che sia il proprietario e gli dà un suo gettone di un'ora
- La DCR è aperta (claude.ai registra un client a ogni connettore), quindi il consenso è la difesa: accetta solo
  redirect_uri https, loopback o schemi privati (RFC 8252), dice a quale host va il permesso e, se non è
  claude.ai, claude.com o il loopback, chiede una conferma in più; le registrazioni mai autorizzate scadono in 24 h: dopo, la pagina di consenso le rifiuta e le toglie (`H84`; fino alla 0.98.45 venivano tolte solo all'arrivo di una registrazione nuova, e nel frattempo restavano autorizzabili).
  A ogni autorizzazione viene messo in coda un avviso per Telegram con nome e destinazione (arriva se il bot è configurato e raggiungibile: la coda tiene 50 avvisi e ne scarta uno dopo 30 tentativi), e `/admin/connettori` elenca i client e li
  revoca: da quel momento si rifiutano sia il rinnovo sia i gettoni d'accesso già emessi (`H109`; fino alla 0.98.41 questi restavano buoni fino a 15 minuti), una richiesta di cui il gateway sta ancora aspettando il corpo non parte più (fino alla 0.98.45 partiva), e una risposta in streaming già aperta si chiude al primo dato che passa (fino alla 0.98.44 continuava). Se il disco non salva la revoca, il pannello lo dice: vale finché il gateway resta acceso, e al riavvio il connettore tornerebbe. Si ferma ciò che torna al client: un'operazione che il servizio ha già cominciato (una scrittura, un caricamento) va avanti. In una frase: la revoca vale dalla richiesta successiva e ferma le risposte in corso; una richiesta già in partenza verso il servizio (il gateway sta aprendo la connessione, al più 5 secondi) parte. La scadenza del gettone invece non si riguarda né dopo l'attesa del corpo (al più 120 secondi) né a risposta aperta, e un flusso aperto non ha una durata massima
- JWT con `typ` separati: access_token (15min), refresh_token (30gg), admin (8h), miniapp (1h), attesa (15min: il browser che aspetta la conferma, non è una sessione)
- I permessi `mcp:read` e `mcp:write` sono **annunciati** nella discovery (alcuni client li vogliono
  vedere) ma non sono ciò che decide: non sono scritti nel gettone, e ciò che un client chiede
  nello `scope` non concede niente. Decide la scelta del proprietario sulla pagina di consenso
- **Leggere, chiedere, scrivere** (dalla 0.98.45). Accanto al servizio, la scheda di ogni
  connettore porta un permesso, scelto sulla pagina di consenso (dove niente è già segnato) e non
  più modificabile: `lettura`, `domande` (solo per i notebook: una domanda resta nella cronologia
  del notebook e consuma quota, quindi non è lettura) o `scrittura`. Per un connettore limitato
  il proxy applica tre elenchi **chiusi**: raggiunge solo l'endpoint MCP del servizio (nessun
  altro percorso, solo POST, GET e DELETE); manda solo i metodi del protocollo che il gateway
  conosce e che non cambiano niente; chiama solo gli strumenti scritti, identici, nell'elenco di
  chi legge o chiede (`services/gateway/app/permessi.py`). Uno strumento o un metodo nuovo è
  scrittura finché qualcuno non lo mette in elenco, e una prova tiene gli elenchi mai più larghi
  di ciò che i due servizi dichiarano (`readOnlyHint`). All'upstream arriva il corpo **letto e
  riscritto dal gateway**, non i byte ricevuti, e un corpo con una chiave doppia o che non si
  dichiara JSON è rifiutato: gateway e servizio non possono leggere due cose diverse. Il rifiuto
  è un errore JSON-RPC, non un invito a riautorizzare. Che cosa **non** fa: `tools/list` non è
  filtrato (un connettore limitato vede anche gli strumenti che non può chiamare); il gateway
  guarda il nome dello strumento, non i suoi argomenti; non lega la sessione MCP al connettore
  (la risposta di un client a una richiesta del server passa senza essere giudicata), e non
  giudica la query né le intestazioni della richiesta; e contro
  un connettore di sola lettura che tiene occupato il servizio con letture lunghe l'unica difesa
  è il tetto di richieste contemporanee per servizio; un servizio aggiunto da chi installa,
  di cui il gateway non ha elenchi, si concede solo per intero; i connettori collegati prima
  della 0.98.45 hanno `scrittura`, che è ciò che la pagina aveva concesso
- **Un connettore, un servizio** (dalla 0.98.44). Sulla pagina di consenso il proprietario sceglie
  per quale servizio vale il permesso (l'archivio o i notebook) e con quale livello; il servizio si scrive nella scheda
  del client quando il codice viene scambiato, non cambia più, e il proxy lo ricontrolla a ogni
  chiamata: sugli altri servizi il connettore riceve un 404. Un client senza servizio nella scheda
  non passa. `/admin/connettori` mostra il servizio di ognuno e come l'ha avuto. I connettori
  collegati prima della 0.98.44 si legano una volta, al primo avvio, al solo servizio che avevano
  chiamato fin lì (letto dal registro di audit); chi non ne aveva chiamato nessuno, o ne aveva
  chiamati due, va ricollegato (se l'audit era stato potato, un connettore che ne aveva chiamati due
  può risultare con uno solo, ed è legato a quello): il suo rinnovo riceve `invalid_grant` e il client riparte dalla
  pagina di consenso. Che cosa **non** è: il gettone non porta il servizio (il suo `aud`
  resta il `client_id`), e i server dietro il gateway continuano a non validarlo in proprio
- **La pagina di consenso offre il solo servizio nominato** (dalla versione che segue la 0.98.51).
  Ogni connettore ha il suo documento di scoperta
  (`/.well-known/oauth-protected-resource/<segreto>/<servizio>/mcp`, RFC 9728), che risponde solo
  a chi manda il segreto giusto e un servizio vero; ogni altro caso riceve lo stesso 404 che
  riceve un percorso qualunque. Come indizio sul segreto non aggiunge niente al proxy, che al
  segreto giusto risponde già in un altro modo. Quando la richiesta nomina così un servizio, la
  pagina mostra solo i suoi permessi; se non ne nomina nessuno li mostra tutti, per gruppi.
  **Restringere non concede niente:** il nome lo dichiara il client, e un client che nomina un
  servizio e poi ne chiama un altro è rifiutato dal proxy come prima. `/token` risponde
  `invalid_target` se `resource` nomina un servizio diverso da quello del connettore. L'indirizzo
  del connettore contiene il segreto del gateway: non viene riproposto nel modulo, non viaggia
  verso il login (ci va il solo nome del servizio) e non entra nell'audit, dove di `resource` si
  scrive la forma. **Accettato:** la richiesta di consenso si apre nel browser del proprietario,
  quindi quell'indirizzo passa dalla barra degli indirizzi e dalla cronologia di quel browser
- Path namespacing via `GATEWAY_SECRET`: l'URL contiene un segreto rotabile (se compromesso, rota e cambi URL)
- Bcrypt rounds=12 per password admin (file `secrets/admin_password_bcrypt.txt`)
- **L'installatore grafico lavora solo per chi ha scritto il codice del terminale.** `127.0.0.1` è di tutti gli
  utenti del PC. Il codice vale una volta e non sta mai in un indirizzo; la pagina riceve in cambio una chiave, che
  viaggia in un'intestazione e non in un cookie. Cosa **non** copre: chi ha i tuoi stessi permessi sul PC, o root. Provato in `tools/tests/test_installer_altri_utenti.py`.
- **Il login del pannello non dice l'email e non occupa il gateway**: dietro un rifiuto c'è lo stesso lavoro con
  qualunque email; si guardano al più 10 accessi insieme, 2 per sorgente, e una sorgente bloccata riceve risposta
  subito. Dove non si sa ancora chi è (login, OAuth, Mini App) il corpo può essere di 256 KB. Cosa **non** copre: chi
  ha molte sorgenti può tenere pieni i dieci posti, e non è caro: in IPv6 una sorgente è una /64, e una sola /48 ne
  contiene 65.536. Un browser che è già entrato una volta ha due posti suoi e un conto suo dei tentativi (un cookie
  firmato, che da solo non apre niente); da un browser mai visto, finché dura, si resta fuori dal pannello. La Mini
  App e il terminale del server non passano da lì. Provato in
  `services/gateway/tests_runtime/test_login_blocco_per_rete.py`.
- Pannello admin: token **CSRF** (synchronizer, verificato centralmente su ogni POST),
  **CSP** con nonce per-risposta, lockout per-IP sul login, `Cache-Control: no-store`
- Pannello admin, a scelta: **conferma su Telegram** dopo la password (`/admin/accesso`). Decide la firma
  Ed25519 di Telegram, che il gateway verifica con la chiave pubblica di Telegram: il token del bot da solo
  non basta a confermare. La richiesta vive tre minuti, vale una volta e per quel browser. Con la conferma
  accesa la chiede anche un connettore nuovo, sulla pagina di consenso
- Mini App: `initData` Telegram **verificata server-side** (HMAC con la chiave derivata
  dal token, `telegram_webapp_secret` — `H54` —, finestra di 12 ore) + **owner-only**
  (`TELEGRAM_OWNER_ID`); API dietro Bearer `typ=miniapp`
  — vedi [docs/MINIAPP.md](docs/MINIAPP.md)
- Container dei servizi di `compose.yaml` non-root (UID 1000 `app`), `cap_drop: ALL`, `no-new-privileges`,
  rootfs read-only. **Eccezione**: il container `backup` (`compose.ops.backup.yaml`, acceso per
  default) gira come root, perché crond lo vuole e i volumi che legge sono di utenti diversi.
  Dalla 0.89.0 (`H82`) ha `no-new-privileges`, `cap_drop: ALL` e tre sole capability misurate
  (`DAC_OVERRIDE` per leggere i volumi e scrivere in `backups/`, `SETUID` e `SETGID` per crond), e
  monta il repo in **sola lettura** (`.:/vps1777:ro`: legge `secrets/` e `.env` per il core, non li
  può cambiare). Dal 22/12/2026 la sua immagine è del progetto, con gli strumenti già dentro: nessuna
  rete e rootfs in sola lettura. I dump in chiaro, prima della cifratura, stanno nel volume
  `backup-tmp`, svuotato a ogni avvio e a ogni giro. Fra i container accesi per default resta il più privilegiato dopo l'host; con la
  feature opzionale `portainer` lo supera Portainer, che monta il socket Docker (equivale a root
  sull'host) ed è pubblicato solo sul loopback (`H47`)
- Il gateway (unico servizio esposto) non ha accesso al Docker socket né al filesystem dell'host,
  **salvo la cartella `onboarding/`** (bind-mount `:rw`): ci scrive gli intent che le path unit
  `vps1777-update.path` e `vps1777-ingest.path` portano alla CLI host, che li rivalida (`H44`);
  vede i 5 secret Docker a lui assegnati (fra cui `telegram_webapp_secret`, la chiave derivata con cui
  verifica la Mini App: dal 27/08 il token del bot lo monta solo `nb1777-bot` — vedi
  [docs/SECRETS.md](docs/SECRETS.md))
- `archive-data` è condiviso: `archive-mcp` lo monta `:ro` (`H46`), il gateway `:rw` — privilegio
  funzionale (`/admin/archive` ci mette in coda i file caricati, in `coda/`, scrive i `.db`
  drop-in e cancella i DB), tracciato invece di taciuto — e `:rw` anche il job `indice-notturno`,
  che aggiorna gli indici `.vec.db` (senza rete, con un tetto di memoria; vedi
  [docs/RICERCA-IBRIDA.md](docs/RICERCA-IBRIDA.md)), e dalla `0.84.0` il lavoro `ingest`, che
  indicizza i file in coda e scrive i `.db` (rete `interna-ocr` solo per l'OCR, nessun secret,
  `mem_limit` 2g; vedi *Canale di aggiornamento*, la coda d'indicizzazione)
- Hardening host automatico all'install, nel suo perimetro: `unattended-upgrades` + `fail2ban` con la
  jail `sshd` (`H45`). I tre installer **non** toccano `sshd_config` (login con password e di root
  restano come li trovi) e **non** configurano un firewall: quelli restano all'operatore
- Strumenti di management (Portainer) mai esposti: solo loopback + tunnel SSH (vedi [docs/OPS.md](docs/OPS.md)) (`H47`). Fino alla 0.98.45 il tunnel non trovava niente: Portainer stava solo sulla rete interna, da cui Docker non pubblica le porte; ora ha anche una rete ponte senza uscita. Non riprovato con Portainer vero su una macchina

## Rassegna difensiva — l'hardening applicato

Il modello sopra è il design; questa sezione è **cosa è stato reso fail-closed
per costruzione**, dopo una review difensiva a tappeto (luglio 2026) registrata
voce per voce in `security/findings.yml`. Il pattern ricorrente che la review ha
trovato — e chiuso, con l'evidenza di ogni chiusura verificata a ogni PR da
`security/check_findings.py` — è *un default o un residuo che degrada in
silenzio verso l'aperto*: il disegno era già fail-closed, non lo erano
tutti i default. Ogni voce cita la versione in cui è entrata.

### Autenticazione & accesso (i due punti critici)

- **Owner-gating fail-closed** (`v0.22.0`, critico). Con `TELEGRAM_OWNER_ID`
  assente o malformato la Mini App ora **nega tutti** (`/app/auth` → 503), invece
  di lasciar passare chiunque apra il bot. `is_owner` ritorna `False` se l'owner
  non è configurato; il bot applica `owner_only` allo stesso modo; warning
  esplicito all'avvio se manca.
- **Token del proxy legato al proprietario** (`v0.25.0`; rinominata nel vaglio
  del 03/09/2026 — prima questa voce diceva «audience verificata», che
  prometteva più di ciò che il codice fa). Un access token valido non basta: il
  suo `sub` deve essere fra le email ammesse (`OAUTH_ALLOWED_EMAILS`),
  altrimenti il proxy MCP rifiuta. Un token emesso per un altro soggetto non
  raggiunge gli upstream. L'**audience nel senso di RFC 8707** (aud = singolo
  resource server, scritta nel gettone) invece **non è implementata**: dalla
  0.98.44 il servizio è legato al connettore nella sua scheda e il proxy lo
  controlla a ogni chiamata, che chiude lo stesso buco per un'altra strada. Che
  cosa resta fuori è dichiarato in
  [§Postilla](#postilla--lhardening-che-faremo-al-100-più-avanti).
- **Audit della chiamata proxata con `sub` e `client_id`** (`v0.45.0`, dal
  vaglio corso1777). Ogni riga `proxy_request` ora dice CHI (l'utente, `sub`) e
  CON QUALE AGENTE (`client_id`, l'identità DCR del client): da un accesso
  sospetto si risale all'agente, non solo all'utente. Nota di classe del dato:
  un identificativo di persona entra in un log che prima non ne aveva — la
  retention resta quella dell'audit (`AUDIT_RETENTION_DAYS`, default 90 giorni)
  e il log vive nel volume dati, dentro il backup cifrato.
- **Una riga per ogni chiamata a un tool**, fino a 20 per richiesta (`proxy_tool`, dalla 0.74.0, S11; un batch più lungo ha le prime 20 e una riga che dice quante altre ce n'erano): nome del
  tool, millisecondi, esito (`ok`, `errore_tool`, `timeout`, `interrotto` quando il client
  chiude prima della fine, `errore_stream` se si rompe lo stream dall'upstream, `502`) e status, scritta a fine stream. Degli argomenti
  **niente**: possono essere testo personale, e dal corpo JSON-RPC si legge solo
  `params.name`. Anche il nome lo sceglie il client, quindi nel registro non entra com'è: di
  `archive` e `nb1777` si scrive solo se è uno strumento vero del servizio, di un upstream
  aggiunto da chi installa solo se ha la forma di un nome (lettere, cifre, `_ . - /`, fino a 80
  caratteri); altrimenti la riga dice `sconosciuto`. Per quell'upstream non è un nome
  verificato: un client autorizzato può ancora scriverci una stringa opaca con quella forma.
  Compare in `/admin/audit`, che come la mini app neutralizza ciò che mostra.
- **Il bearer si ferma al gateway** (`v0.45.0`, dal vaglio corso1777). Prima
  l'header `Authorization` del client attraversava il proxy fino al backend —
  che non lo legge, ma lo riceveva (token passthrough). Ora viene rimosso dopo
  la verifica: un token non viaggia dove non serve.
- **Rate-limit sugli endpoint auth pubblici** (`v0.25.0`). Finestra scorrevole
  per-IP (in-memory, stdlib): `/register` 10/5min, `/token` 60/min, `/app/auth`
  20/5min — sopra al lockout del login admin. Ferma la raffica da singola sorgente.
  Per IPv6 la «sorgente» è la rete /64, non il singolo indirizzo: chi ha una rete intera non
  aggira il limite cambiando indirizzo a ogni richiesta. Dal 20/12/2026 conta così anche il
  blocco del login del pannello (prima contava l'indirizzo esatto), e la verifica bcrypt del
  login gira fuori dal ciclo del gateway, al più due alla volta e al più dieci in attesa,
  contando per ogni sorgente anche i tentativi in corso.
- **Quick-wins OAuth/admin** (`v0.21.0`): `code_challenge` vuoto → 400 (niente
  PKCE aggirabile); `state` url-encoded; redirect `next` con `//` o `/\` rifiutati
  (no open-redirect); CORS senza wildcard (fail-closed, default `https://claude.ai`,
  non `*`); header `Permissions-Policy` + `Cross-Origin-Opener-Policy`; il login
  fallito logga un booleano `email_known`, non l'email.
- **Link firmati per gli artefatti** (`v0.75.0`, P15). `studio_download` ritorna anche
  un link pubblico `/scarica/<nome>?t=<scade>.<firma>`, riusabile per **30 minuti**, che
  apre il file senza la password del pannello. È una capacità che può trapelare, quindi
  è stretta da quattro lati: ① la firma è un HMAC su nome e scadenza con una chiave
  **nata col processo di nb1777-mcp** e che il gateway **non conosce** (un
  `gateway_secret` trapelato non basta a forgiarla; un riavvio di nb1777 invalida i link
  aperti); ② nb1777 verifica il gettone **prima** di guardare se il file esiste, quindi
  senza un gettone valido un nome vero e uno inventato danno lo stesso 403; ③ la rotta
  è limitata a 30 richieste ogni 5 minuti per IP, risponde `no-store` e `no-referrer`, e
  ogni apertura lascia una riga `link_scarica` nell'audit; ④ l'access-log di Caddy redige
  il gettone (`?t=***`, misurato con caddy:2.11). Chi riceve il link può scaricare quel
  file, e solo quello, finché scade: trattalo come un allegato, non come una pagina.
  Un artefatto scaricato con lo stesso nome di uno che c'è già lo sostituisce: il nome lo sceglie chi chiama,
  e il link dato per il primo smette di valere (`H134`).
- **Caricamento monouso** (`v0.77.0`, P15). `source_upload_link` apre `/carica/<gettone>`:
  chi ha il link può aggiungere **un** file come fonte di **un** notebook, entro 15 minuti.
  Il gettone è casuale (192 bit) e il registro sta solo nella memoria di nb1777-mcp, legato
  al notebook e al titolo scelti da chi apre il link; si consuma prima di leggere il file, e
  un secondo uso è rifiutato. Il file passa in streaming (il gateway non lo tiene), nb1777
  lo scrive con un tetto di 200 MB e un margine di disco, e lo cancella dopo averlo
  aggiunto. La rotta è limitata a 20 richieste ogni 5 minuti per IP, la pagina ha una CSP
  `default-src 'none'` con nonce, ogni tentativo lascia `link_carica` nell'audit, e il
  gettone nel path è redatto dall'access-log di Caddy (ramo di H79).
  Cosa **non** copre: i link aperti insieme sono al più 50, per tutti. Un connettore autorizzato che ne apre 50
  impedisce di aprirne altri finché non scadono, un quarto d'ora.

### Rete — l'IP client non è più falsificabile

- **`forwarded_allow_ips` ristretto** (`v0.28.0`). uvicorn girava con `"*"`:
  si fidava dell'header `X-Forwarded-For` da **qualunque** peer, quindi l'IP
  client era spoofabile → rate-limit e lockout evadibili, audit avvelenabile.
  Ora `GATEWAY_FORWARDED_ALLOW_IPS` (default `127.0.0.1,10.0.0.0/8,172.16.0.0/12,
  192.168.0.0/16`) si fida dell'XFF **solo** dai range privati + loopback, **mai**
  da un IP pubblico. Il reverse-proxy (tailscale sull'host, caddy/cloudflared in
  container) arriva sempre da una bridge Docker privata; un client pubblico
  diretto non è fidato e il suo XFF viene ignorato. Verificato sul campo: un
  `X-Forwarded-For` iniettato dal client viene scartato, resta il vero IP.

### Segreti — mai in chiaro dove non serve

- **`GATEWAY_SECRET` redatto dai log** (`v0.24.0`). Il secret vive nel path del
  proxy MCP (`/<SECRET>/<service>/mcp`) e finiva negli access-log di uvicorn. Un
  filtro di logging lo maschera (`/***/…/mcp`) prima che qualunque riga sia
  scritta.
- **Segreti fuori dall'argv nel deploy** (`v0.29.0`). `deploy.sh` passava i
  segreti (tailscale authkey, bot token, password) nell'argv di comandi remoti,
  visibili via `ps`. Ora lo script viaggia nello STDIN di `bash -s`; `set_kv`
  scrive con builtin (niente valore all'argv di `sed`); bcrypt legge da stdin;
  `tailscale up` usa `--authkey=file:`.
- **Chiave age fuori dalla VPS** (`v0.26.0`). Il backup si cifra con la sola
  chiave **pubblica** (recipient, da `tools/age-recipients.txt` — `tools/backup.sh`
  non nomina mai una chiave privata); la privata vive sul PC dell'owner e serve solo
  al restore. `backup.sh` non genera più la coppia sulla VPS (che avrebbe messo
  la privata sullo stesso disco dei backup). Vedi [docs/BACKUP-RESTORE.md](docs/BACKUP-RESTORE.md).
- **Secrets sempre file-mounted** (baseline, `H68`): password, signing key, token via
  Docker `secrets:` in `/run/secrets/` (file in sola lettura: con compose è un bind-mount del file
  dell'host, non una tmpfs): i file compose del prodotto non li passano **mai** in env var — un env
  var lo mostra `docker inspect` e lo ereditano tutti i processi figli. Il codice del gateway
  accetta anche la variabile senza `_FILE` (serve allo sviluppo in locale, per esempio
  `tools/schermate/avvia.sh`): la garanzia è di come il prodotto viene avviato, non del codice. Vedi [docs/SECRETS.md](docs/SECRETS.md).
  ⚠️ **Quanto ne è PRESIDIATO, perché la promessa è più larga della copertura:**
  `tools/tests/test_secrets_file_mounted.py` aggancia la variabile al segreto **per
  nome** (`GATEWAY_SECRET_FILE` ↔ `gateway_secret`), quindi verifica «mai in env var
  **col nome che lo rende riconoscibile**». Un segreto passato sotto un nome scollegato
  (`BOT_TOKEN` per `telegram_bot_token`) **esce verde**: misurato col gruppo di
  controllo il 10/08, stesso valore e stessa posizione, cambia solo il nome.
  Non è curato di proposito — riconoscere per FORMA del nome (`*TOKEN*`, `*SECRET*`)
  griderebbe su `OAUTH_ACCESS_TOKEN_LIFETIME: "900"`, che è una durata, *e un guardiano
  che grida viene spento*. Il legame nome↔segreto regge per **convenzione**, e la
  convenzione non è presidiata: chi aggiunge un segreto tenga il nome della variabile
  uguale a quello del secret. Residuo completo in `security/findings.yml`, voce `H68`.
- **Il repo è pubblico, e un gate lo tratta come tale** (`security/check_no_leaks.py`,
  in CI a ogni PR). Fa fallire la build se entra un **export di sessione** (il `.txt`
  di `/export`: nome innocuo, dentro il detto-e-fatto di una sessione di lavoro) o del
  materiale credenziale vero — distinguendolo dai segnaposto della doc, perché un gate
  che grida al lupo viene disattivato e allora non protegge più niente. Riporta *dove*,
  mai *cosa* — la promessa è scritta in testa a `security/check_no_leaks.py`,
  dove chi lo modifica se la ritrova davanti: i log della CI di un repo
  pubblico sono pubblici. Il `.gitignore` da solo
  non basta — non ferma `git add -f` e non fa nulla per un file già tracciato. Regola
  che il gate ricorda a chi lo incontra: **un segreto passato non si toglie, si ruota.**
  Lo stesso gate si può usare **da un altro repository**, a una versione fissata
  (`.github/actions/anti-leak`): lì le eccezioni le dichiara il repo ospite, e su una pull
  request si leggono dalla base, non dalla pull request. Non cerca dati personali: quelli
  li guarda il controllo qui sotto.
- **Niente dati personali, e un controllo che ne riconosce la forma**
  (`security/check_dati_personali.py`, in CI a ogni PR): email, telefoni, profili di persone,
  codici fiscali e IBAN, anche dentro i documenti compressi e nei nomi dei file. Su una pull
  request guarda le righe aggiunte, con le eccezioni lette dalla base; non stampa mai il dato
  intero. **Non vede i nomi di persone né le storie**, e non legge PDF e immagini (lo dice a
  ogni corsa): lì resta la rilettura di chi unisce. Anche questo si può usare da un altro
  repository (`.github/actions/dati-personali`).

### Contenimento dei container

- **Il gateway non tocca i cookie Google** (`v0.30.0`). Era l'ultimo finding
  aperto. Il gateway — l'unico servizio esposto su Internet — montava in
  **scrittura** il volume `nlm-auth` (i cookie di sessione Google di NotebookLM),
  perché `/admin/nlm` ci estraeva dentro il profilo caricato: compromettere il
  gateway voleva dire leggerli **e** riscriverli. Ora, **fra i servizi in
  esercizio, quel volume lo monta solo `nb1777-mcp`** (in lettura-scrittura): è
  il servizio che quei cookie li usa davvero, e non è esposto. Ma «solo lui» vale
  per i servizi, non per il sistema: due lavori **a tempo** lo montano in **sola
  lettura**, e vanno contati nel modello di minaccia —
  - il **backup** (container `backup` con la feature omonima, attiva per
    impostazione predefinita, oppure `tools/backup.sh` sull'host): dumpa il
    volume dentro l'archivio cifrato con la sola chiave pubblica `age`. È anche
    il motivo per cui `nlm-auth` è **escluso dallo snapshot pre-update**, che
    invece è in chiaro: nel backup la protezione dei cookie non è l'assenza, è la
    cifratura — chi ha la chiave privata `age` e accesso agli archivi li vede;
  - il **check giornaliero delle scadenze** (`vps1777 secrets-status`, unit
    `vps1777-secrets-check`, giornaliero dal 03/08, prima settimanale): monta il volume in un `busybox` con `--network
    none` e ne legge **solo l'mtime** del file dei cookie, mai il contenuto. Dalla
    0.74.0 è la via di riserva: prima chiede a nb1777-mcp (`python -m
    app.stato_sessione`) la nascita della sessione e l'ultimo refresh, solo date.

  Gateway e bot hanno **accesso zero** — né lettura né scrittura — e gli
  chiedono su rete interna, il bot passando dal gateway (H117) (`/internal/nlm/status` dice solo *se* c'è un profilo,
  mai il contenuto; `/internal/nlm/profile` riceve il tar e lo installa),
  autenticandosi con un segreto condiviso e fail-closed.
  - **Il proxy non attraversa `internal/`**: il reverse proxy MCP è un catch-all,
    quindi senza un blocco esplicito quegli endpoint sarebbero stati raggiungibili
    da Internet via `/<SECRET>/<service>/internal/…` — proprio la via di scrittura
    che il fix chiude. Ogni sotto-path `internal/` è rifiutato con 404 **prima di
    ogni altro controllo**, per **tutti** gli upstream: un prefisso riservato di
    cui i plugin possono fidarsi.
  - **Upload non distruttivo**: staging → validazione → swap con rollback. Un tar
    sbagliato non ti scollega da NotebookLM.
- **`docker.sock` rimosso dal container di backup** (`v0.29.0`). Montare il
  socket dà al container il controllo root-equivalente dell'host. Il container
  `ops.backup` ora monta i volumi dati **direttamente in sola lettura** e li tara
  da lì — niente `docker.sock`, niente `docker-cli`.
- Container dei servizi **non-root** (UID 1000), `cap_drop: ALL`, `no-new-privileges`
  (il container `backup` gira come root, senza rete, con `no-new-privileges` e tre sole capability: vedi *Threat model dichiarato*), backend su reti
  `internal: true`, una per servizio, gateway senza accesso al socket Docker né al filesystem
  dell'host salvo `onboarding/`, dove scrive gli intent (baseline). I 5 secret Docker assegnati al gateway, però,
  lui li **vede** — fra cui `telegram_webapp_secret`, la chiave derivata che verifica
  (e quindi può forgiare) l'`initData` della Mini App; il token del bot non più, dal
  27/08 lo monta solo `nb1777-bot` (H54): la superficie reale di un gateway
  compromesso è quella (`docs/SECRETS.md`).

### Supply-chain & aggiornamenti

- **Scansione vulnerabilità delle immagini** (`v0.44.2`): Trivy ogni lunedì
  sulle 7 immagini **pubblicate** (le 5 dello stack, `backup` e `caddy-dns01`: ciò che
  gli utenti eseguono, non un build
  ad-hoc), con `--ignore-unfixed`: in pagina Security va **solo ciò su cui si
  può agire** — le CVE con una versione corretta pubblicata. Le CVE senza fix
  (il rumore di fondo di ogni immagine Debian: al 01/09/2026 erano ~1.400
  alert, critical comprese, tutte non azionabili) non fanno pagina: si
  assorbono quando Debian pubblica il fix, alla ricostruzione successiva.
  **Il 3 di ogni mese** `rebuild-mensile.yml` riconta le CVE con fix sulle immagini
  pubblicate e, se ce ne sono, apre una issue con i pacchetti da aggiornare. Ricostruire
  non basta: la base è fissata per digest e le librerie dal lock, quindi il rimedio è
  una PR che sposta il digest della base e rigenera i lock, poi una release (così è
  stata chiusa la #404 nella `0.95.1`). Il workflow non crea tag e non usa secret: fino
  al 21/11/2026 prevedeva un tag automatico con `RELEASE_PAT`, tolto perché il tag
  sarebbe finito su un `main` con `VERSION` ferma (e avrebbe riaperto `H24`).
- **Firma cosign obbligatoria di default** (`v0.23.0`, critico). Il self-update
  verifica la firma keyless del bundle di release **fail-closed**: se la verifica
  non passa (o `cosign` manca e non si installa), l'update si ferma. La via
  d'emergenza è esplicita e rumorosa: `VPS1777_REQUIRE_COSIGN=0` /
  `--no-require-cosign`. (Prima la verifica era opt-in e saltata in silenzio.)
- **GitHub Actions pinnate a SHA** (`v0.27.0`). Ogni action è pinnata al commit
  SHA (non al tag mobile): un tag ripuntato a monte non può iniettare codice (`H65`).
  `Dependabot` (github-actions + docker + `uv` per i lock dei servizi) tiene freschi gli
  SHA, i digest e le dipendenze. Permessi `least-privilege` per-job in `release.yml`. Le
  immagini di terzi nei compose sono digest-pinnate (`H66`): il blocco `docker-compose` di Dependabot non le
  ha mai viste, perché la sua regex ammette un solo segmento dopo «compose.» e gli overlay
  sono `compose.ingress.*`/`compose.ops.*`. Dal 21/12/2026 le guarda ogni lunedì
  `immagini-di-terzi.yml`: oltre 30 giorni di ritardo sul registro apre una issue, e
  l'aggiornamento si fa a mano. **Fino a quel giorno questa pagina diceva che le aggiornava
  Renovate, e non era vero**: la configurazione c'è (`.github/renovate.json`, dalla 0.67.0), ma
  l'app non è mai stata installata e in 80 giorni non ha aperto una PR. Un test tiene coperto
  ogni overlay.
- **Immagini base fissate col digest** (`v0.61.0`, Scorecard Pinned-Dependencies):
  `FROM python:3.12-slim@sha256:…` e `COPY --from=ghcr.io/astral-sh/uv:0.5.18@sha256:…`
  nei cinque servizi. La base fresca non arriva più «da sola» a ogni build: arriva con la
  PR settimanale di Dependabot (ecosistema `docker`, una cartella per servizio), che si
  guarda. Il controllo mensile non ricostruisce: conta le CVE con fix e apre una issue; le
  correzioni delle CVE della base passano da quella PR e da una release. `uv` è fissato alla sua versione (0.5.18):
  Dependabot legge solo i `FROM`, e il digest di un tag di versione non ha ragioni di
  cambiare. I plugin di esempio restano col tag, perché sono punti di partenza fuori da
  Dependabot.
- **CI obbligatoria su `main`** (27/09/2026, decisione dell'owner): gli 11 job della CI
  (lint, contract, verify-features, chiusura-issue, le 7 build) sono *required status
  checks* con `enforce_admins`, quindi nessun commit entra in `main` senza CI verde,
  nemmeno quelli dell'owner: anche il commit che apre una versione passa da una PR.
  Prima «merge solo dopo la CI verde» era tenuta dalla disciplina, non da un blocco.
- **Immutable releases accese** (27/09/2026, impostazione del repo, decisione dell'owner):
  gli asset di una release pubblicata (bundle, `SHA256SUMS`, firma e certificato cosign) e
  il suo tag non si possono più cambiare né togliere. Restano modificabili titolo, note e il
  flag prerelease: il ritiro di una release sbagliata durante la quarantena dell'auto-update
  funziona come prima. `release.yml` pubblica con `action-gh-release` 3.x, che crea la
  release in bozza, carica gli asset e solo dopo la pubblica. **I tag git non si firmano**
  (decisione dello stesso giorno): la firma che protegge chi aggiorna è quella cosign del
  bundle, legata al workflow. Chi installa da zero non la verifica ancora: gli installer
  scaricano per tag (`H22`, parziale), e la catena verificata comincia dal primo update.
- **Permessi dei workflow nel job** (`v0.61.0`, Scorecard Token-Permissions): nessun
  workflow dichiara scritture a livello di workflow. `rebuild-mensile.yml` e `trivy.yml`
  le avevano in cima, e ora le dichiara il job che le usa.
- **Digest immutabili** (baseline): le immagini si pullano da GHCR e si verificano
  contro `images.lock` del bundle; nessun build-in-place. Dalla `v0.59.0` il digest
  verificato vive anche nel compose (`H22`): la CLI lo scrive nel `.env` insieme al tag, e
  ogni immagine vps1777 è `…:${VPS1777_TAG:-dev}${VPS1777_DIGEST_<SVC>:+@…}`: dopo il primo
  update anche un `docker compose pull && up` lanciato a mano gira il digest verificato.
  Il digest è **facoltativo** nella forma: un'installazione nuova non lo ha finché non fa
  il primo update (è il residuo di `H22`, sotto).

### Privacy & osservabilità

- **Retention dell'audit** (`v0.24.0`): `AUDIT_RETENTION_DAYS` (default 90). La potatura
  per età si fa al primo evento dopo l'avvio e poi ogni 24 ore, e in più quando il file
  cresce — l'audit non cresce all'infinito, e una riga resta oltre la retention al più un giorno
  (di più se il gateway resta acceso senza eventi).
- **Niente comandi RAG nel bot** (dalla `v0.86.0`; prima, dalla `v0.24.0`, erano
  disattivabili con `BOT_RAG_COMMANDS=0`): `/lista` e `/chiedi`, che facevano passare
  titoli e risposte dai server di Telegram, sono tolti. Il bot ha solo `/start`; i
  notebook si interrogano dalla Mini App, che non li fa transitare da terzi — vedi la
  tabella *Flussi di dati verso terzi*.

### Canale di aggiornamento

L'aggiornamento (`vps1777 update` / pulsante admin) è progettato attorno allo
stesso invariante: **il gateway non esegue nulla di privilegiato**.

- **Collect→apply disaccoppiato**: il pulsante admin scrive solo un *intent file*
  in `onboarding/` (bind-mount); l'update vero lo esegue la CLI host via systemd
  path unit. Il gateway non tocca mai Docker (`H67`) — né montandone il socket, né
  parlandogli via `DOCKER_HOST`, né con una SDK nel proprio codice.
- **Intent validato e consumato**: schema, SemVer, TTL 10 min, nonce anti-replay,
  e cancellazione **prima** di agire (nessun loop di ri-trigger) — i controlli
  FERMANO invece di spegnersi quando il dato manca, provato in
  `tools/tests/test_intent_fail_closed.py`.
- **La coda d'indicizzazione usa lo stesso disegno** (dalla `0.84.0`, con
  `ARCHIVE_INGEST_CODA` acceso in `compose.yaml`): `/admin/archive` non indicizza più
  dentro il gateway. Mette il file in `archive-data/coda/` e scrive un intent in
  `onboarding/ingest_coda/` (0640); `vps1777-ingest.path` lancia `vps1777 ingest-coda`
  sull'host, che **non si fida dell'intent** — lo scrive il servizio esposto: id, nome
  DB e formato sono rivalidati con regex proprie (`valida_intent_ingest`), progetto e
  descrizione hanno un tetto di lunghezza — lo consuma prima di agire e fa girare il
  servizio `ingest` con `docker compose run`: immagine del gateway, `cap_drop: ALL`,
  rootfs read-only, `mem_limit` 2g, `pids_limit` 256, una CPU, solo rete `interna-ocr`,
  nessun secret, solo il volume dell'archivio. Un gateway compromesso può accodare
  lavori d'indicizzazione su file suoi, non scegliere il comando. Cosa **non** copre: la
  unit gira come l'operatore, con `NoNewPrivileges` e `ProtectHome=read-only` ma
  scrittura sul repo, e l'operatore resta root-equivalente via il gruppo `docker`
  (`H12`); e il contenuto dei file in coda lo legge l'indicizzatore, quindi un file
  ostile arriva a lui — chiuso nel suo container, non nel gateway.
- **Anti-downgrade**: dal pulsante il target non può essere una versione più
  vecchia di quella in esecuzione (version-floor SemVer, provato nei due versi
  da `tools/tests/test_version_floor_non_confrontabile.py` che cita questa
  riga) — così un gateway compromesso non può forzare un downgrade a una
  release con vuln nota. Il
  downgrade intenzionale resta possibile solo da terminale, con
  `vps1777 update --version` esplicito (chi ha la shell ha già ogni privilegio). **E se la versione in esecuzione non è confrontabile**
  (`VPS1777_TAG` vuoto o non SemVer) **il pulsante viene rifiutato**: una
  versione illeggibile non è «più vecchia» né «più nuova», e una guardia che
  promette *non può* deve negare quando non sa.
- **La versione la sceglie l'host, non il pannello**: dal pulsante si installa solo l'ultima release che GitHub, o
  il canale firmato, dicono all'host in quel momento; mai una prerelease o una ritirata. E una versione che su quella
  macchina è tornata indietro dal pulsante si riprova al più una volta al giorno. Cosa **non** copre: la
  quarantena di 48 ore vale per il timer e non per il pulsante, che installa l'ultima anche se è uscita da
  un'ora; il pulsante lo può premere anche chi avesse preso il gateway. Provato in
  `tools/tests/test_pulsante_sceglie_l_host.py`.
- **Supply-chain**: le immagini si pullano da GHCR e si verificano contro
  `images.lock` (digest immutabili) del runtime bundle di release; il bundle è
  legato per sha256 a `SHA256SUMS`, e `SHA256SUMS` è firmato (`cosign sign-blob` keyless, identità: il
  workflow `release.yml` di questo repo); la verifica è **obbligatoria di default**
  (`VPS1777_REQUIRE_COSIGN=0` la disattiva solo come via d'emergenza esplicita).
  Il bundle si può ricostruire: `tools/assembla-pacchetto.sh` dà lo stesso file, byte per
  byte, dagli stessi sorgenti, dallo stesso `images.lock` e dalla stessa data (la CI lo
  costruisce due volte e confronta). Le immagini no, per scelta: prendono gli aggiornamenti
  di sicurezza al momento della build e sono uguali solo a parità di giorno.
  Nessun aggiornamento build-in-place — nessun compose di esercizio porta una
  chiave `build:`, e `tools/tests/test_nessun_build_in_place.py` lo verifica
  su tutti i compose del repo, eccezioni dichiarate una per una.
- **Reversibilità**: backup age + snapshot locale prima di ogni update;
  auto-rollback se lo stack non torna healthy. Nessuna finestra in cui i dati
  restano senza rete di sicurezza — misurata dal vivo da
  `tools/prove-empiriche/prova-9-il-fail-closed-torna-indietro-davvero.sh`,
  che sabota il health-check di un update reale e verifica che il rollback
  riporti la versione di partenza (prima esecuzione verde al collaudo del
  27/08/2026, sul salto reale 0.43.1→0.43.2).
- **Zero telemetria di vps1777**: vps1777 non ti traccia; il check versione è una
  GET non autenticata a GitHub. Ma **per funzionare, alcuni dati escono verso
  servizi terzi** — vedi la sezione seguente: non è telemetria, è il servizio che
  usi, e va saputo.
  La libreria che calcola la ricerca per senso, onnxruntime, ha invece una telemetria sua verso Microsoft, e qui è spenta
  **prima** che la libreria si carichi. È presente almeno dalla 1.29, cioè da vps1777 0.48.0; dalla 0.95.3 la spegnevamo, ma
  dopo il caricamento, e non bastava. Dalla VPS non è uscito niente: in ogni rilascio il contenitore che la usa sta su una rete
  senza Internet, e quello che costruisce gli indici è senza rete. Da un **PC** su cui si sono costruiti gli indici fra la 0.48.0
  e la 0.98.71 la libreria può essersi collegata a Microsoft: il collegamento l'abbiamo visto con la 1.32. In un evento
  rimasto in coda c'erano, fra l'altro, il modello del processore, il sistema, un identificativo del dispositivo e il percorso di
  Python, che può contenere il nome utente. Nessun messaggio dell'archivio, in quello; gli altri non li abbiamo visti.

Dettaglio completo: [docs/UPDATE.md](docs/UPDATE.md) e [docs/SELF_UPDATE_PLAN.md](docs/SELF_UPDATE_PLAN.md).

## Flussi di dati verso terzi

vps1777 non è un'isola: per erogare le sue funzioni fa transitare dati verso due
servizi esterni (tre, se l'ingresso è `cloudflared`). Nessuno è telemetria, ma è bene
sapere **cosa esce verso chi** — e il confine che lo applica, fra i servizi di
`compose.yaml`, sono le due reti d'uscita (`uscita-notebook`, `uscita-bot`): fra loro chi non ci sta sopra non esce. Il confine
non copre tutto: escono anche i proxy `caddy` e `cloudflared` (rete `ingress`) e, con quei
due ingressi, il gateway stesso (`H50`, parziale). La tabella dice cosa esce *per
funzionamento*; quelle uscite sono la superficie di chi riuscisse a prendere uno di
quei container.

| Quando | Cosa esce | Verso | Note |
|---|---|---|---|
| Domanda RAG, aggiunta fonte, OCR (nb1777) | domande, contenuto delle fonti, documenti | **Google (NotebookLM)** | l'OCR manda il documento intero; è il funzionamento di NotebookLM |
| Comandi **testuali** del bot | — | — | tolti dalla v0.86.0 (prima `/lista` e `/chiedi` facevano passare titoli e risposte da **Telegram**, che non è E2E) |
| Ogni richiesta, solo col profilo `cloudflared` | tutto il traffico del gateway in chiaro: il path col `gateway_secret`, i token OAuth, le risposte MCP (contenuti di archivio e notebook), la Mini App | **Cloudflare** | il tunnel termina il TLS sul bordo di Cloudflare ([docs/SECRETS.md](docs/SECRETS.md)); con `caddy` il TLS termina sulla VPS, e con `tailscale` il Funnel lo inoltra cifrato fino alla VPS. Rischio accettato per costruzione (`H83`): i tre installer lo dicono al momento della scelta |
| Mini App (`/app/*`) | — | **nessun terzo** (con `cloudflared`: Cloudflare, vedi sopra) | parla solo col tuo gateway: è la superficie più privata |
| Avvisi operativi (accesi per default se ci sono il token del bot e `TELEGRAM_OWNER_ID`) | nuova versione disponibile (con un estratto delle note di rilascio), esito di update e rollback, servizio giù/su con la durata, copertura dei backup, esito del backup notturno (fallito o tornato riuscito), copia fuori macchina, Portainer che non risponde (solo con la feature), disco, secret da ruotare (solo i nomi), unit systemd fallite, un comando della CLI uscito in errore (con la sua riga di comando); dal bot: sessione Google scaduta, promemoria del canonico, e con la conferma d'ingresso accesa che qualcuno ha messo la password giusta (senza numero, indirizzo o browser: quelli li mostra la Mini App) | **Telegram** | i timer spediti passano `--notify` e gli altri avvisi non chiedono flag; il testo della CLI passa dalla redazione dei secret (`_redigi`), che toglie i valori dei secret, non ogni dato: l'esito di un update fallito porta l'uscita del comando. Senza token o owner non parte niente |
| Check versione | — | GitHub | GET pubblica, nessun dato personale |

**Massima privacy** è il default dalla v0.86.0: i notebook si interrogano solo dalla Mini
App (non fa passare nulla da Telegram); l'archivio (`archive1777`) e il gateway restano
interamente sulla VPS. Con l'ingresso `cloudflared` restano sulla VPS i dati, non il
transito: le risposte passano in chiaro dal bordo di Cloudflare (la riga in tabella).

## Residui noti — cosa NON è ancora chiuso

> **Questo conteggio è verificato dalla CI.** I 155 rilievi vivono in
> [`security/findings.yml`](security/findings.yml): ognuno con il suo stato e, se
> chiuso, con l'**evidenza puntuale** nel codice.
> [`security/check_findings.py`](security/check_findings.py) gira a ogni PR e
> **fallisce** se l'evidenza di una voce chiusa è sparita, se un residuo non
> dichiara cosa manca, o se i numeri qui sotto non combaciano col registro.
> Un limite, detto in chiaro: quanti rilievi vengono dalla review di luglio lo
> dice il registro, e il controllo lo confronta con questa pagina; a quale giro
> appartenga un rilievo nato **dopo** lo dice solo questa pagina. Spostarne uno
> nel gruppo accanto correggendo i due numeri resta verde: lo vede chi rilegge.
>
> **Una voce aperta alta o critica ferma il rilascio**, finché non è chiusa, parziale (con
> scritto che cosa resta) o accettata: da chi, dove l'ha deciso, e con una data entro cui rivederla;
> passata la data, torna a fermarlo (dal 27/12/2026 vale per ogni voce accettata con una data, di qualunque gravità). Le alte e critiche che escono non chiuse, il controllo le nomina. Una voce aperta media o bassa lo lascia uscire. Lo stesso controllo
> lo chiede due volte: sulla pull request che cambia `VERSION` e sul tag, prima di costruire.
>
> Esiste perché questa sezione, una volta, ha dichiarato «nessun rilievo è rimasto
> aperto» quando i chiusi erano 8 su 43. Un claim senza coordinata è
> infalsificabile: marcisce in silenzio. Ora non può più.

Il registro conta **155 voci** (2 critiche, 20 alte, 78 medie, 55 basse): 43 dalla
campagna originaria (`v0.19.1 → v0.33.0`, affrontate tutte), 7 (`H44`-`H50`) dal
ciclo di audit con misure sul sistema vivo culminato nella `v0.40.3`, 4 che non
vengono da una review ma da quello che è successo dopo (`H51` da un guasto in
produzione, `H52` e `H54` da un'analisi esterna, `H53` dall'aver misurato la
copertura dei controlli invece di leggerla) — 10 (`H55`-`H64`) dal loop di audit
in corso, che è la fonte più produttiva delle quattro, e 4 (`H65`-`H68`) da una
quinta fonte aperta il 10/08: **rileggere le garanzie scritte in prosa in questi
documenti e chiedersi chi le tiene**. Le prime due erano vere e senza alcun presidio;
la terza era vera, presidiata, e il presidio non copriva tutte le forme
dell'oggetto — che è l'esito meno visibile dei tre, perché somiglia a un verde.
Due (`H69`, `H70`) vengono dal collaudo su macchina vergine del 27/08: il primo
azzeramento vero ha esercitato per la prima volta rami che stavano in produzione
da settimane senza che nessuno li attraversasse (la consent OAuth col bottone;
il «Ricontrolla» che sovrascriveva un verdetto sano). E una (`H71`) inaugura la
settima fonte, il **collaudo da-utente** del 05/09: agenti che usano il sistema
come utenti, non come sviluppatori — il filtro «chi ha scritto» rispondeva zero,
senza errore, su un archivio dove la risposta era 194. Due (`H72`, `H73`) vengono
dall'**audit del determinismo** del 07/09, che per ogni promessa chiede chi la fa scattare
e cosa si vede se non scatta: un restore che dichiarava un esito senza averlo verificato, e
un backup acceso di default su un'installazione che non armava mai la chiave. E una
(`H74`, 27/09) dall'**audit della documentazione**: la redazione prometteva di coprire le
credenziali in ogni risposta, ma guardava il testo intero, e lo snippet è un ritaglio.
E una (`H75`, 28/09) dalla misura di quella stessa cura sugli snippet veri: nell'archivio
c'era una password admin che `setup.sh` aveva stampato davanti a un agente.
E una (`H76`, 30/09) da una raccolta interna di materiale del progetto: le righe
`RESULT_SECRET=…` dell'installer e l'URL del connettore portavano in chiaro il
`gateway_secret` in uso, perché non hanno un prefisso di fornitore. E una (`H77`, 01/10)
dalla preparazione della sua rotazione: `rotate-secret.sh` e `deploy.sh` lo stampavano
anche davanti a un agente, come la password di H75. E una (`H78`, 01/10) da un censimento
interno: l'access-log di Caddy scriveva l'URI col segreto. E una (`H79`, 04/10)
dalla lettura della specifica MCP 2026-07-28: lo stesso log lo scriveva ancora quando il
segreto non apriva il path, ma stava nel `resource` dell'autorizzazione OAuth. E una (`H80`,
04/10) ancora dal censimento di Sagoma: cosign, che verifica la firma di ogni aggiornamento,
si installava senza che nessuno ne verificasse l'impronta. E una (`H81`, 11/10, alta) dalla
lettura del log del bot dopo un aggiornamento: httpx scriveva a ogni richiesta l'URL della Bot
API, che contiene il token, una riga ogni dieci secondi. E due (`H82`, `H83`, 13/10) dalla
rilettura di tutta la documentazione contro il codice: il container di backup girava root con
tutte le capability e il repo in scrittura (ora stretto, e il resto è scritto), e col profilo
`cloudflared` Cloudflare vede in chiaro tutto il traffico (accettato, e detto a chi sceglie).
E una (`H84`, 16/10) dalla decisione sul consenso OAuth dal telefono: con la registrazione
dinamica aperta, chiunque poteva preparare un link di consenso verso un indirizzo suo, e la
pagina non diceva dove andava il permesso (ora lo dice, e chiede una conferma in più).
E tre (`H85`-`H87`, 21/11) da un **giro di revisione dell'intero codice** con un modello nuovo, un
revisore per area: il blocco di `internal/` nel proxy si aggirava con un segmento `..`, il tipo
del messaggio delle pagine admin entrava nell'HTML senza escape, e un backup usciva 0 anche
quando un volume non si era salvato.
E sei (`H88`-`H93`, 21/11) sono i rilievi di sicurezza dello stesso giro rimasti aperti dopo la prima
release, chiusi insieme prima di far leggere il repo a un revisore esterno.
E sette (`H94`-`H100`, 21 e 22/11) vengono da quella lettura esterna: gateway, CLI e installatori
riletti applicando un catalogo di requisiti con due modelli diversi. La rotazione di un refresh
proseguiva anche quando la revoca di quello usato non era arrivata su disco; l'elenco delle
sessioni admin chiuse, se non si leggeva, valeva «nessuna revoca»; uno snapshot pre-update
interrotto restava «il più recente», pronto per un rollback coi dati; i valori che
`deploy.sh --apply` legge dal pannello erano controllati riga per riga, e un a-capo li faceva
entrare in uno script eseguito sulla macchina; l'installer locale rispondeva a qualunque
pagina aperta nel browser; gli installatori accettavano qualunque chiave SSH della macchina,
anche se cambiata dall'ultima volta; e un database riservato entrava nelle ricerche se il suo
ruolo non si leggeva alla prima lettura.
E una (`H101`, 23/11) da una seconda prova di revisione, su una copia del gateway senza guasti
piantati: i gettoni dei link firmati finivano in chiaro nel log degli accessi.
E due (`H102`, `H103`, 22-24/11): la prima da un'installazione su una macchina con l'uid 1000 già
occupato, che moriva al primo avvio (rimedio provvisorio, parziale); la seconda dal catalogo dei
requisiti: «qual è l'ultima release» non era firmato né aveva una scadenza (chiusa col canale
firmato, 0.98.13).
E una (`H104`, 26/11) dalla rilettura di una funzione del gate anti-leak mentre la si spezzava:
dopo la parola «password», una parola seguita da una-tre cifre passava per nome di pacchetto.
E una (`H105`, 28/11) da una misura fatta sullo stesso gate da un'altra sessione di lavoro: non
riconosceva i token dei fornitori comuni (GitHub, Anthropic, AWS e altri).
E una (`H106`, 01/12) dalla rilettura periodica dei documenti contro il codice: la cura di `H100`
non copriva il caso che descriveva, perché l'errore di un database bloccato veniva inghiottito un
piano più giù di dove era stato messo il ramo che chiude.
E una (`H107`, 03/12) da una prova dal vivo dopo un rilascio: `get_session` e `get_stirpe`, senza
il nome di un archivio, cercavano la sessione anche negli archivi riservati.
E una (`H108`, 03/12) dalla rilettura di quella cura prima del merge: anche le tre letture per
uuid, senza un nome, leggevano dai riservati, e molti uuid si calcolano da fuori.
E una (`H109`, 04/12) dalla ricognizione del login: un connettore revocato funzionava ancora
fino alla scadenza del gettone d'accesso.
E una (`H110`, 04/12) dalla stessa ricognizione: le sessioni del pannello sopravvivevano al cambio
di password.
E due (`H111` e `H112`, 04/12) da un revisore esterno che ha confrontato README e SECURITY col
codice: due scadenze dichiarate (le registrazioni mai autorizzate, la conservazione dell'audit) che
il codice applicava solo quando succedeva qualcos'altro.
E una (`H113`, 06/12) da una lista di controlli sulla catena di fornitura arrivata da una
ricerca esterna: due installatori mettono Tailscale sulla VPS con lo script del fornitore preso
com'è al momento, eseguito da root.
È stata nel registro come aperta prima della cura; ora gli installatori usano il repository apt
firmato del fornitore, con la chiave fissata (`tools/tailscale-installa.sh`).
E una (`H114`, 12/12) dall'aver visto per la prima volta, nei registri di una macchina di prova,
che cosa chiede un client quando collega un connettore: il segreto del gateway, arrivato in un
percorso fuori dal suo posto, finiva in chiaro nel registro di audit. Ora l'audit riceve la forma
di ciò che arriva e non il testo, toglie i segreti che conosce da ogni valore, e all'avvio
ripulisce le righe già scritte; il rimedio completo per ciò che è finito nei backup è ruotare il
segreto.
E una (`H115`, 13/12) dall'aver riletto con lo stesso metodo i registri di logging del gateway: il
filtro che toglie i segreti riscriveva il messaggio di ogni riga e non la traccia di un'eccezione,
e un gettone di caricamento con un «a capo» finiva nel testo di un errore scritto nei registri.
Ora la traccia passa dalla stessa redazione, e un gettone senza la forma di un gettone è
rifiutato prima di partire.
E una (`H116`, 20/12) da una raccolta di fatti sul codice per il modello delle minacce: la
verifica della Mini App confrontava due stringhe con `hmac.compare_digest`, che su un carattere non
ASCII solleva un'eccezione, e il campo `hash` lo sceglie chiunque: un 500 a richiesta invece del
rifiuto. Era la stessa cura fatta sei volte, un posto alla volta; ora una prova le cerca tutte.
E una (`H117`, 20/12, **parziale**) scrivendo il modello delle minacce: archivio, notebook, OCR,
`ingest` e il bot stavano sulla stessa rete interna, e i servizi non controllano chi li chiama.
Ora ognuno ha una rete sua col solo gateway, e le uscite su Internet non sono più condivise;
resta da aggiungere la seconda difesa, un segreto per destinazione.
E una (`H118`, 20/12) dalla prima campagna di ricerca alla cieca: il login del pannello, la Mini
App, la registrazione aperta dei client e i link firmati scrivevano una riga di audit a richiesta
senza il tetto degli eventi anonimi, e con IPv6 il freno per indirizzo non frena: si poteva
spingere fuori dal registro la storia vecchia. Ora ogni evento di audit è classificato, frenato o
con credenziali, e uno nuovo non classificato è un rosso.
E una (`H119`, 24/12) dalla stessa campagna: cento richieste col corpo che non arriva, senza
credenziali e da un solo indirizzo, occupavano tutto il gateway, che rispondeva 503 a chiunque. Ora il
corpo ha una scadenza, chi lo aspetta occupa pochi posti contati per sorgente, e chi riceve una risposta
senza aver finito di mandare viene chiuso.
E una (`H120`, 26/12) dalla rilettura di un'altra cura: la ripulitura dei registri e il controllo dei
percorsi del proxy lavoravano, su un testo fatto apposta, col quadrato della sua lunghezza. Il percorso lo
sceglie chiunque: una richiesta di 64.000 byte senza credenziali fermava il gateway per tre secondi. Ora
il lavoro cresce con la lunghezza e basta, e una prova confronta i tempi a una lunghezza e al quadruplo.
E quattro (`H121`-`H124`, 26/12) dalla prima campagna di ricerca alla cieca: la porta 8080 di ripiego che
nessuno richiudeva; gli snapshot in una cartella che il contenitore dei backup poteva scrivere; `deploy.sh
--apply` che non mostrava ciò che il pannello aveva salvato; e i backup, che non dicono chi li ha fatti
(quest'ultima è curata a metà: l'impronta c'è, la firma no).
E cinque (`H125`-`H129`, 26/12) dalla seconda campagna alla cieca: la CLI che seguiva i collegamenti nella cartella
condivisa col gateway, e da lì si usciva sulla macchina; il pulsante che si fidava della versione annotata dal pannello;
la maschera dell'archivio che rileggeva il testo da ogni inizio; il token nei registri del bot d'esempio; e la pagina
dell'installatore che eseguiva ciò che la macchina dichiarava di essere.
Altre quattordici (`H130`-`H143`, 26/12) dalle stesse due campagne. La più seria: senza password si poteva tenere
occupato il gateway. Le altre: il login che diceva l'email dai tempi, la registrazione di un connettore che si poteva
sfrattare, il limitatore pieno che chiudeva fuori gli indirizzi nuovi, `internal/` scritto con le codifiche, il token dei
moduli valido nella sessione dopo; la maschera dei nomi spenta da un errore di lettura; i tetti che mancavano a nb1777,
all'archivio e all'OCR; la password SSH e il `.env` durante l'installazione; il registro delle migrazioni.
E cinque (`H144`-`H148`, 27/12), le ultime di quella campagna che si potevano curare subito: il segreto e il codice OAuth
nei registri di Caddy; i clienti IPv6 che dietro Caddy sembravano interni (`H145`, **parziale**: il conto per indirizzo vuole
un'impostazione); l'installatore grafico aperto a ogni utente del PC; il pacchetto di root da un nome fisso in `/tmp`; il
promemoria sulle credenziali che si zittiva per sempre.
E sei (`H149`-`H154`, 27/12), dalle stesse due campagne. Tre curate: Portainer sulla rete del gateway e dei plugin; un
ripristino che riporta in vita i connettori revocati dopo la copia, e ora lo dice; la pagina di consenso verso una
destinazione nota. Tre **accettate fino al 31/01/2027**, perché dipendono da una regola ancora da decidere su tutto ciò che si
scarica quando si installa. `H152`: le librerie Python prese da PyPI senza versione né impronta. `H153`: il passaggio di
un'installazione vecchia al canale degli aggiornamenti, che controlla l'impronta e non la firma. `H154`: i modelli di plugin,
che non fissano immagini né dipendenze. Una segnalazione della prima campagna, di impatto basso, manca ancora: entra nel
registro con la sua cura.
E una (`H155`, 27/12) dall'aver guardato con `strace` una riga di registro: onnxruntime si collega a Microsoft quando si
carica, e noi la spegnevamo dopo. Dalla VPS non è uscito niente; da un PC che ha costruito gli indici può essere uscito
qualche dato tecnico sul computer (che cosa, lo dice la voce «Zero telemetria» più sopra).
Nessuna è aperta. Il conteggio, verificato contro il codice dal gate in CI:

| | |
|---|---|
| **chiusi** | 135 |
| **parziali** | 13 |
| **accettati** | 7 |
| **aperti** | 0 |

I due **critici** — owner-gating fail-closed (`H1`) e verifica cosign obbligatoria
(`H2`) — sono chiusi e verificati in produzione. Della fascia alta restano **parziali**
`H4`, `H5`, `H50` e `H51`, ognuno col suo residuo scritto nel registro.

I quattro **accettati** sono decisioni, non dimenticanze. Il secondo fattore sul pannello admin
(`H28`) c'è, la [conferma su Telegram](docs/MINIAPP.md#la-conferma-per-entrare-nel-pannello), ma nasce
spento: il bot è facoltativo e un aggiornamento non deve chiudere fuori nessuno. Chi non lo accende ha
password bcrypt-12, lockout per-IP, CSRF e revoca reale della sessione, e chi gli rubasse la password
entrerebbe. (Fino al 23/12/2026 la decisione, del 14/07, era «niente 2FA».) E lo snapshot pre-update con l'archivio in
chiaro (`H56`, deciso il 23/08 al format: la storia più sotto). E il gate umano sulla
creazione dei tag (`H24`, 27/09): con un solo account non sarebbe un confine, e il rischio
lo copre la quarantena di 48 ore dell'auto-update (la postilla più sotto). E il TLS terminato
da Cloudflare col profilo `cloudflared` (`H83`, 13/10): è il funzionamento del tunnel, e i tre
installer lo dicono al momento della scelta.

`H50` è il primo trovato da una **misura** invece che da una lettura: il gateway — il servizio esposto, quello che monta i secret — aveva
un'uscita verso qualunque host su Internet. Ora è **chiusa in produzione**, e non
per un commit: l'aggiornamento automatico ha installato il fix di `H50` da sé e
`tools/prove-empiriche/prova-1-gateway-non-esce.sh` è passata da FAIL a PASS
senza che nessuno toccasse la macchina, con la
controprova che dallo stesso momento un altro container esce regolarmente (senza
quella, un timeout non distingue un blocco mirato da una rete guasta). Chiusa il
**27/08** per il profilo Tailscale, su due misure in produzione (la voce le porta). Negli
altri due profili d'ingresso (caddy, cloudflared) il gateway riprende la rete condivisa col
proxy e lì l'uscita resta aperta: per questo la voce è **parziale** (lo stato lo dice dal
01/10; prima diceva `closed` e solo il testo raccontava il residuo), e si chiude quando
anche quelli avranno una via d'ingresso senza uscita — o quando la si accetterà con una
motivazione scritta.

`H51` non viene da un audit: viene da un **guasto vero**. Quel fix di
`H50`, applicato, ha reso il servizio irraggiungibile da Internet per un'ora e
ventotto minuti — misurati fra i due istanti, non stimati fra due orari comodi —
il gateway era rimasto solo su una rete interna, e **da una rete interna
una porta non si può pubblicare**: Docker accetta l'istruzione e non la esegue,
senza dirlo. La parte che conta non è l'errore, è che **tre controlli indipendenti
hanno dato verde mentre il servizio era giù**: il controllo di salute del container
(che interroga sé stesso dall'interno, dove la porta risponde sempre), il comando
che mostra la configurazione (che dice cosa è *dichiarato*, non cosa Docker riesce
ad applicare) e il cancello dell'aggiornamento automatico — che per questo **non ha
fatto marcia indietro**. Se ne è accorta una persona, aprendo l'indirizzo. Ora esiste
una prova che guarda la porta **da fuori** del container, ed è stata verificata sui
due esiti: verde sul servizio sano, rossa su uno rotto apposta. **Il cancello
dell'aggiornamento ora la esegue** — è `prova-7-porta-pubblicata-davvero.sh`, e lo
stesso guasto di `H51` farebbe tornare indietro l'aggiornamento da sé — e da oggi la
stessa domanda viene fatta anche **una volta al
giorno**, quando non si sta aggiornando niente: se il servizio smette di rispondere
arriva un avviso, e quando torna su arriva la **durata misurata fra i due istanti**,
che è precisamente il numero che quel giorno nessuno aveva. E il controllo giornaliero non si ferma
alla porta sulla macchina: **esce su Internet e rientra dall'indirizzo pubblico**,
perché con la porta viva e il tunnel caduto, per chi apre l'indirizzo il servizio è
giù e un controllo interno direbbe che va tutto bene. *Quella sonda del tunnel
(`H51`) l'avevo data per
impossibile — pensavo che dalla macchina la richiesta girasse su sé stessa: misurata,
esce davvero, e la stessa richiesta fatta all'indirizzo interno non risponde. Un
limite dedotto invece che misurato è la stessa classe di errore che questo rilievo
racconta.* Il controllo del tunnel **non** entra nel cancello dell'aggiornamento, ed è
una scelta: quel cancello giudica ciò che l'aggiornamento può rompere, e un
singhiozzo del tunnel farebbe tornare indietro una versione sana — nel controllo
giornaliero, invece, un falso allarme costa un avviso e non un ripristino. Dal
`v0.43.4` il bundle di rilascio porta con sé `tools/prove-empiriche/`, quindi sulla
macchina le prove vanno solo lanciate, non più copiate a mano — e il primo collaudo
completo sul sistema in esercizio (27/08/2026) le ha viste 8 verdi su 8 eseguibili.
**Resta parziale**: fra due giri del controllo giornaliero un servizio irraggiungibile da
fuori resta invisibile, fino a 24 ore. Una sonda continua verso Internet si può fare; non
è decisa.

`H52` non l'abbiamo trovato noi: l'ha nominato l'analisi esterna del round-7. Le garanzie di irrobustimento dei servizi di sistema erano certificate
**leggendo una stringa nel file di configurazione**, non chiedendo al sistema che
cosa applica davvero: un file può dichiarare una protezione che il sistema ignora, e
il controllo restava verde lo stesso. Ora una prova interroga il sistema
(`systemctl show`) e confronta la risposta con ciò che il file dichiara, con la
controprova dentro — cerca anche una protezione *non* dichiarata e pretende che il
sistema dica di no, altrimenti la prova starebbe misurando se stessa. Resta parziale:
la prova comportamentale copre le unit systemd, e le voci del registro senza `natura`
restano fuori dalla regola «un comportamento si chiude con una prova eseguita»; quante
sono lo dice il contatore ◍ di `security/check_findings.py` a ogni giro (è il
`resta_aperto` di `H52`).

`H53` riguarda i controlli stessi. Il passo che analizza gli script
di shell girava con un `|| true` in coda: qualunque cosa trovasse, il risultato veniva
buttato via e il passo restava verde. **Un controllo che per costruzione non può
fallire non è un controllo, è una riga di log.** Tolto quel pezzo, il risultato è
uscito subito: sette segnalazioni, e una era un **difetto vero nella conservazione dei
backup** — un file col nome fuori formato non veniva scartato come previsto e si
prendeva uno dei quattro posti riservati ai backup settimanali, buttandone fuori uno
buono. Presente da quando lo script esiste, visibile allo strumento dal primo giorno,
invisibile a chi guardava la build. Corretto, e ora quel passo può diventare rosso
davvero — verificato rimettendo il difetto apposta. Nella stessa misura è emerso che
il controllo di stile del Python guardava due percorsi su quattro: esteso, e fuori non
c'era nulla di rotto — che è il motivo per cui la lacuna poteva durare. La voce è
oggi **chiusa**; la caccia ad altri controlli nella stessa condizione è proseguita
come fonte a sé — la rilettura delle garanzie scritte in prosa, quella da cui
vengono `H65`-`H68`.

`H54` ci è arrivato per una strada storta che vale la pena dire:
l'analisi esterna ha osservato che il gateway monta **cinque credenziali in chiaro**,
compreso il token del bot Telegram. Il registro copriva il terreno di `H54` solo di
sponda — c'era una voce **chiusa**, ma chiudeva una lacuna *nella documentazione*,
non il rischio. Chi scorreva l'elenco cercando cosa resta scoperto non trovava nulla.
Misurato, però, il numero giusto è **uno, non cinque**: quattro di quelle credenziali
sono del gateway stesso — firma le proprie sessioni, verifica la password — e chi
prende il gateway le ha già per definizione. Il token del bot no: quello non gli serve
per *essere sé stesso*, gli serve per **parlare come il bot**, e chi lo prende può
impersonarlo anche fuori da qui. *«Cinque» risponde a «cosa vede»; «uno» risponde a
«cosa si guadagna a prenderlo»*. È rimasta a lungo parziale perché la difesa
possibile — un processo separato che tenga il token e accetti solo «manda questo
messaggio» — **non copre tutto il segreto: lo stesso token ha DUE usi, e vanno separati prima di ragionare
sulla difesa — perché uno dei due si toglie di mezzo SENZA aggiungere niente.**
`nb1777-bot` lo usa per **parlare** come il bot (è il rischio descritto qui sopra); il
`gateway` lo usa come **chiave di verifica** — `services/gateway/app/miniapp_core.py`
(la derivazione della chiave) fa `hmac.new(b"WebAppData", bot_token, sha256)`, l'algoritmo con cui Telegram valida
l'`initData` della Mini App. **Ma per verificare NON serve il token: basta la chiave
DERIVATA, e il gateway la accetta già** — `settings.py` (`Settings.effective_webapp_secret`),
`settings.py` (`Settings.miniapp_auth_configurata`: *«serve UNA delle due, non entrambe»*), `miniapp.py`
(`verify_init_data(…, webapp_secret_hex=…)`). È l'esito di **H54, 27/07**, e la
derivazione è **a senso unico**: chi ha quella chiave può verificare *e forgiare* una
`initData` per questa Mini App, ma **non può risalire al token, quindi non guadagna la
voce del bot** — che è il surplus di cui parla tutto questo paragrafo.
⇒ Le opzioni sono **tre**, e lo decide chi possiede la macchina, non un rilievo:
**(a)** delegare al processo separato *anche* la verifica; **(b)** accettare che il
gateway tenga il token e limitare la difesa all'invio; **(c)** — la più economica, e
**già scritta e collaudata in questo repo** — montare `telegram_webapp_secret` sul
gateway *al posto di* `telegram_bot_token`: non costa né un container né un canale.
**Chiusa il 27/08 proprio con la (c)**: sulla macchina in produzione il gateway monta
la chiave derivata, non più il token — misurato con `docker inspect` dei mount, la
voce porta la prova — e la VPS pre-format, l'unico posto dove il rischio viveva, non
esiste più.

> ⚠️ **PERCHÉ QUESTO PARAGRAFO È STATO RISCRITTO — 16/08/2026, issue #61.**
> Prima diceva che la difesa «costa un pezzo in più da mantenere su una **macchina
> piccola**». *Era vero quando fu scritto.* Misurato oggi sul `compose.yaml` di `main`:
> **4 servizi** (`gateway`, `archive-mcp`, `nb1777-mcp`, `nb1777-bot`), 3 reti, 5 secret
> — e `nb1777-bot`, cioè **il processo separato, esiste già**. Un processo in più non è
> più l'eccezione: è la modalità normale del sistema. *(E infatti: dal 28/08,
> v0.43.10, i servizi sono **5** — si è aggiunto `ocr`, il tesseract in una
> stanza sua proprio per questo principio. Poi ne sono arrivati due a tempo,
> `indice-notturno` e, dalla 0.84.0, `ingest`, che toglie l'indicizzazione dal gateway
> per la stessa ragione.)*
> 🔑 **La decisione non era sbagliata: era la sua motivazione a essere invecchiata** — e
> una motivazione scaduta non lo dichiara, perché sta nel corpo della decisione e non in
> un campo che qualcuno rivede. *Chi rileggeva la decisione di `H54` la valutava su una
> premessa morta senza avere modo di accorgersene.*
> ⇒ **Ogni premessa che descrive la FORMA del sistema** — «è piccolo», «è uno solo»,
> «non c'è ancora X» — **va riletta quando il sistema cresce: a scadere è la premessa,
> non la scelta.** Se un giorno i servizi tornassero a essere uno, questo paragrafo
> andrebbe riscritto di nuovo: è la sua natura, non un difetto.
>
> 🪞 **E la prova più forte della regola è arrivata da questo stesso paragrafo, in
> revisione: la premessa NUOVA era a sua volta scaduta.** La prima stesura diceva *«per
> verificare serve il token stesso»* e ne deduceva **due** opzioni. Falso da venti
> giorni: H54 (27/07) ha introdotto la chiave derivata, il gateway la accetta già, e
> l'opzione **(c)** — la più economica delle tre — era **scritta e collaudata in questo
> repo mentre io scrivevo che non esisteva**. *(rilievo della revisione non-autrice
> in issue `#61`; verificato alla fonte prima di accoglierlo.)*
> 🔑 **Chi corregge una premessa scaduta la sostituisce con quella che ha in testa — ed è
> vecchia quanto la sua ultima lettura del codice.** Non c'è una versione definitiva di
> un paragrafo che descrive il sistema: c'è solo la sua data. ⇒ **il presidio non è
> scrivere meglio, è farlo leggere a una mano che non l'ha scritto** — qui è costato una
> revisione e ha trovato l'opzione migliore delle tre.

`H55` **è stato chiuso il 01/08/2026**, e la sua storia vale più del conteggio: non
l'ha trovato una lettura, è saltato fuori **aggiornando
davvero la macchina**. Il comando che questa documentazione consiglia moriva a metà
strada con un errore di programma, perché non riusciva a scrivere il file che i
pannelli leggono per **disegnare la barra di avanzamento**. Il motivo è
un'asimmetria: l'aggiornamento automatico gira con privilegi diversi da quelli di chi
lancia il comando a mano, e lascia dietro un file (`update_progress.json`, quello dei
pannelli) che l'altro non può più riscrivere.
**Il punto di `H55` non è il permesso: è che una riparazione è stata abortita da un
file che serve solo a raccontarla.** Rifiutarsi di installare qualcosa la cui firma
non torna è giusto; rifiutarsi di riparare perché non si riesce a scriverne il
resoconto non lo è.
Ora avvisa e prosegue — una volta sola, non a ogni passo — e quando può rimette il
file nella disponibilità di chi userà il comando dopo. Il pezzo che riallinea i permessi resta verificato
leggendolo e non dai test (servirebbero altri privilegi) — ma **la causa a monte è
caduta**, ed è la parte che teneva aperta la voce.

Per mesi il registro ha attribuito quell'asimmetria a «la unit gira come root perché le
servono docker e l'installazione del binario». **Era falso, e nessuno l'aveva verificato**:
nel repository nessuna unit dice `User=root` — tutte portano un segnaposto. La causa vera
è che il codice **deduceva l'operatore da chi lanciava l'installer** invece di dichiararlo:
un'installazione fatta da amministratore produceva unit amministrative, in silenzio. Lo
stesso difetto viveva in due dei tre installer, scritto in due linguaggi diversi, mentre
il terzo fissava già il nome giusto da sempre.
Ora entrambi **si rifiutano** di rendere le unit come amministratore, e dicono come uscirne.
Sulla macchina in produzione le quattro unit sono state riportate all'operatore e una di
esse **è stata eseguita davvero**, uscendo con successo e senza fermare nessun servizio —
perché «il file dice la cosa giusta» non è «il servizio funziona».

`H56` è **la seconda metà di un rilievo che risultava chiuso**. Prima di ogni aggiornamento la macchina prende una copia di sicurezza locale
per poter tornare indietro; una voce chiusa raccontava che da quella copia erano stati
esclusi i cookie di Google. Vero — ma era **un archivio su due**, e quello che resta è
dodicimila volte più grande: circa 2,58 GB di archivio **in chiaro**, mentre gli stessi
dati, per l'altra strada, viaggiano cifrati. *Il difetto di `H56` non è il chiaro:
quella copia serve al ripristino automatico, che gira sulla macchina e non può
dipendere da una chiave che sta altrove — cifrarla la renderebbe illeggibile proprio
a chi deve usarla.*
**Il difetto è che chi leggeva il registro concludeva che il problema fosse chiuso.**
Ora è scritto, col residuo dichiarato: restano in chiaro le copie delle ultime due
versioni (dal 29/08; prima ne nasceva una a ogni aggiornamento e ciascuna restava 72
ore), e l'unica cura che non rompe il ripristino è cifrare il disco —
che si fa sul disco e non nel codice, quindi è una decisione di chi possiede la
macchina. E la decisione **è stata presa**, il 23/08, al format per il collaudo
vergine: provato Debian 13 coi volumi cifrati, la macchina era instabile; rimesso
Debian 12 coi dischi in chiaro. Rischio **accettato** consapevolmente, non per
dimenticanza — il prossimo treno è il prossimo format. È la **seconda** volta che troviamo questa forma — una voce chiusa
il cui titolo nomina un elemento invece della categoria — ed è il motivo per cui vale
la pena rileggere le altre. *(La prima stesura di questa riga diceva «la terza», e ci
metteva dentro un caso che ha una forma diversa: là lo stato era vero di un altro
oggetto, non di un sottoinsieme. Si somigliano nell'effetto sul lettore e si curano in
modi opposti — contarli insieme faceva un pattern più grosso e un rimedio più confuso.)*

`H58` nasce dalla stessa domanda di `H57` — *quanti giorni
indietro si può davvero tornare?* — che invece è **chiuso e verificato sulla macchina**.
Li racconto insieme perché sono lo stesso pomeriggio.

`H57` — la macchina tiene **sette copie**, e la riga che le governa promette «sette
giorni». Sono due cose diverse, e coincidono soltanto finché arriva una copia per notte.
Il 27 luglio la macchina è stata aggiornata quattro volte in una mattina perché qualcosa
si era rotto, e **ogni aggiornamento fa la sua copia**: quattro dei sette posti sono
finiti alla stessa mattina, e le notti dal 20 al 24 sono state cancellate. Sul disco
c'erano sette copie — il conteggio tornava — ma coprivano **tre giorni invece di sette**,
e nulla lo segnalava. *Il secondo livello, quello che tiene una copia a settimana, non
poteva rimediare: dal 20 al 26 luglio è tutta la stessa settimana.* ⭐ La cosa da
ricordare è la forma: **la finestra di ripristino si accorcia proprio nel giorno in cui
qualcosa si rompe** — l'evento che consuma i posti è lo stesso che rende quelle copie
necessarie. Ora se ne tiene **una per giorno**, la più recente, per sette giorni distinti:
stessi sette posti sul disco, stessi 18 GB, ma sette giorni di storia. *Tenerne di più
non era la strada: le copie sono già il 69% del disco occupato di quella macchina.*

`H58` — due difetti trovati misurando **quanto pesa una copia** (2,58 GB). Il primo: se
la scrittura si interrompe a metà — disco pieno, processo ucciso — resta sul disco un
file **col nome giusto e il contenuto a metà**, e la ritenzione lo conta come la copia di
quel giorno. Una copia rotta che occupa il posto di una buona è peggio di una copia
mancante, perché il conteggio non le distingue. Ora il file incompleto viene rimosso se
la scrittura non arriva in fondo, *col residuo dichiarato: contro uno spegnimento brutale
servirebbe scrivere su un nome provvisorio e rinominare alla fine, e non è stato fatto in
questo giro.* Il secondo: prima di aggiornare, la macchina controllava di avere **5 GB
liberi** — ma le due copie che quell'aggiornamento scrive ne occupano circa 5. ⭐ Il
difetto non è che 5 fosse poco: è che era **un numero fisso messo a guardia di dati che
crescono**. Il giorno in cui una copia peserà il doppio, quella soglia direbbe di sì a
un'operazione che non ci sta — e sembrerebbe verde fino a quel giorno. Ora la soglia **si
calcola dalla copia più grande che c'è** e cresce da sola.

🔴 **E l'installazione della cura ha mostrato il difetto un'ultima volta**, che è il
dato più onesto di questa pagina: ogni aggiornamento fa la sua copia *prima* di
sostituire i file, quindi quella copia è stata fatta e potata dal codice **vecchio** —
ha preso un posto e ha cancellato il 25 luglio. Prima dell'aggiornamento tre giorni,
subito dopo due. *Era inevitabile, ma andava previsto e scritto, non scoperto guardando
l'elenco dopo.* ⚠️ **E i giorni già cancellati non tornano**: dal 20 al 25 luglio non
esiste più una copia giornaliera. La finestra riparte da due giorni e si riempie una
notte per volta, tornando a sette il 2 agosto. Non è un residuo del rimedio di `H57`:
è il danno che il difetto aveva già fatto, e sta scritto perché nessuno legga qui una
riparazione più completa di quella che è.

`H59` è **il difetto di `H57` salito di un piano**, ed è chiuso e verificato sulla macchina. Lo script dei
backup chiudeva dicendo «copie totali mantenute: 7». Un **conteggio**, mentre la promessa
che quello script mantiene è in **giorni**. Il 27 luglio ha detto «7» quando i giorni
erano tre, e poi ancora «7» quando erano due: *quel «7» di `tools/backup.sh` non ha
mai mentito e non ha mai detto niente*. ⭐ **Un controllo che rendiconta in un'unità
diversa dalla propria promessa tace
nel momento esatto in cui dovrebbe parlare** — e il momento esatto è quello in cui il
numero torna e la garanzia no. La seconda metà di `H59` è più grande della prima:
anche scritta giusta, quella riga finisce in un file di log dentro un container che
nessuno apre. La
finestra si è dimezzata e se n'è accorta una sessione che stava misurando altro.

Ora lo script dice **quanti giorni distinti** copre e da quando a quando, e il controllo
giornaliero — quello che già ogni giorno verifica se il servizio risponde — guarda anche
quel numero e **avvisa su Telegram**. 🔑 **Ma avvisa di una regressione, non di una
finestra non ancora piena**, ed è la scelta che decide se questo controllo verrà letto o
messo a tacere: dopo un'installazione nuova la copertura è 1, poi 2, poi 3, ed è normale.
Quello che non è mai normale è che la copertura di `H59` *scenda* sotto il massimo già
raggiunto, contato fino ai 7 giorni promessi (dalla 0.74.1: sopra, i settimanali fanno
oscillare i giorni distinti fra 9 e 11 col giorno della settimana) — a regime le copie si
sostituiscono, non si perdono. *Residuo dichiarato di
`H59`: quel massimo non scende mai, quindi accorciare di proposito la conservazione
lascerebbe l'avviso acceso finché qualcuno non tocca lo stato.*

`H60` è **una nostra regola violata da noi**, e il controllo che ora la applica è in produzione. La regola dice:
nessun indirizzo, nome o URL della macchina, in nessuna forma — nemmeno in un esempio,
nemmeno nell'output di una prova; oggi la applica la regola R3 del gate, provata caso
per caso (falsi rossi compresi) in `tools/tests/test_no_leaks.py`. La regola di `H60`
era scritta, la applicavamo a mano, e **nessun controllo la faceva rispettare**. Il 27 luglio un indirizzo pubblico è entrato nel repo dentro una
nota che documentava una misura, ed è rimasto visibile per otto ore, in `main` e in tre
versioni pubblicate.

⚖️ **Quanto è grave, detto senza gonfiarlo — e chi scrive è l'autrice del commit.** Quel
numero **non è la macchina** e non è la rete privata: è un ingresso pubblico e condiviso
di Tailscale. Il valore uscito con `H60` non dà accesso a niente e non identifica la
rete di nessuno; che il servizio
stia dietro quel tipo di ingresso, il repo lo dichiara ovunque per scelta. *Decisione del
proprietario: resta nella storia, «di monito ai posteri» — riscrivere la storia di un repo
pubblico costa più di quanto valga il dato.* Lo stato onesto è **«non più in vista»**, non
«rimosso».

⭐ **Il difetto vero non è l'indirizzo: è che una regola scritta non era presidiata da
nulla.** E la stessa classe era già emersa cinque settimane fa: allora fu tolto il valore
e non fu costruito il controllo, così è tornata in un'altra forma. Ora c'è: indirizzi
pubblici e nomi di rete reali fanno fallire la build, con le esclusioni giuste — reti
private, indirizzi che esistono apposta per la documentazione, e i bersagli di test
dichiarati **uno per uno col perché**, perché un controllo che grida al lupo viene spento.

🔴 **E provando `security/check_no_leaks.py` sono uscite tre cose su di lui**, che è
il motivo per cui un controllo
si prova invece di scriverlo: è diventato rosso su un campo dell'installer che aveva come
esempio un indirizzo pubblico vero; la regola sui nomi di rete **non funzionava affatto**
per un errore di scrittura, quindi era verde per costruzione; e la prima stesura del suo
test **riscriveva l'indirizzo dentro il file che esiste per impedirlo** — con il controllo
che diceva verde, perché guardava solo i file già registrati e quello era nuovo. *Ora
`check_no_leaks.py` guarda anche ciò che si sta per aggiungere: un controllo che non
vede quello vede solo gli errori passati.*

`H61` è **un difetto del rimedio di `H59`, trovato il giorno stesso in cui è nato** — e
lo teniamo come voce separata invece di correggere quella vecchia, perché riscriverla
farebbe sparire il fatto che il controllo è nato con questo buco. Il controllo sulla
copertura, quando la cartella delle copie **non è leggibile**, otteneva «zero» e non
«non lo so»: avrebbe mandato il messaggio più allarmante che sappia produrre — *«la
finestra di ripristino si è accorciata: zero giorni»* — per un problema di permessi.
⚠️ *Su questa macchina non è un caso di scuola: la stessa forma, permessi fra utente e
amministratore, ha ucciso un aggiornamento vero la mattina del 27 luglio.* ⭐ E colpisce
esattamente il criterio che quel controllo si era dato: **un allarme che grida al lupo
brucia la fiducia prima della volta in cui è vero**. Ora distingue tre stati — non
misurato, misurato e vuoto, N giorni — e sul *non misurato* non allarma: **segnala di
essere cieco**, che è un'altra cosa e va saputa lo stesso. *Una domanda senza risposta non
è una risposta cattiva.*

Il registro ha imparato una cosa su sé stesso, ed è `H62`. Ogni voce **parziale** racconta
il difetto per esteso — com'era, cosa si è fatto, cosa si è scartato e perché — e il pezzo
che dice *cosa non è ancora fatto* finiva in fondo a quel racconto. Chi legge prende la
denuncia lunga e si ferma lì. 🔴 **Non è un timore: è successo, e due volte lo stesso
giorno.** Un'analisi esterna ha chiuso il suo intervento profetizzando un disastro
imminente su una soglia che *nella versione che stava esaminando era già stata corretta* —
aveva letto il difetto e non il rimedio, che stava nello stesso paragrafo, più in basso. E
prima ancora due di noi avevano classificato quella stessa riga in modo **opposto**, in
buona fede. *Quando un documento produce due letture contrarie fra chi l'ha scritto, il
difetto non è nel lettore.*

Ora ogni voce parziale porta **una riga sola** che dice cosa resta aperto oggi, separata dal
racconto — con un tetto di lunghezza, *perché se serve un paragrafo quello che hai scritto è
un altro racconto e il problema torna identico*. Tutte e quattordici (quante erano quel giorno; oggi i parziali sono 13) sono state compilate
rileggendo la loro storia, non a memoria. ⚠️ *Limite dichiarato: questo cura le voci
parziali. Una voce chiusa il cui titolo nomina una cosa sola di un insieme che ne ha due
resta illeggibile allo stesso modo — ed è una forma che abbiamo già incontrato due volte.*

E `H53` — i controlli che non controllavano — **si chiude stasera con la terza scoperta
dello stesso difetto in un giorno solo**: l'elenco dei file da analizzare era scritto a
mano. Al mattino ci mancava la cartella delle prove; al pomeriggio quella dei test; alla
sera **`deploy.sh` — lo script che installa sulla macchina** — che non c'era mai stato, con
sedici rilievi dentro di cui cinque su una virgoletta di troppo che annullava le altre due
attorno al nome dell'utente. 🔑 *Un elenco scritto a mano invecchia in silenzio, e chi lo
allarga guarda ciò che sta aggiungendo, non ciò che manca: l'ho allargato io stessa quel
pomeriggio senza vedere un file che era lì da sempre.* Ora l'elenco non esiste più: i file
li chiede a **git**, che non può dimenticarne uno. *Le correzioni sono state verificate
confrontando il comando che finisce sulla macchina prima e dopo — identico.*

**Fix scritto e fix che gira sono due stati diversi — e un fix che gira può rompere
altro. Il registro tiene tutte e tre le cose** invece di dichiarare chiuso ciò che è
soltanto committato. `H57`, `H59` e `H60` sono **chiusi e misurati sulla macchina**; `H58` è **chiuso**: la copia ora si scrive
accanto, con un nome provvisorio, e prende il nome definitivo solo quando è finita — la
rinomina è istantanea e indivisibile, quindi *sparisce l'istante in cui poteva esistere una
copia a metà*. **Non era stato fatto subito apposta**: la modifica precedente toccava la
conservazione delle copie e doveva andare in produzione da sola e misurabile. La cura di
`H58` ci è andata, è stata misurata, e solo allora si è toccato il secondo pezzo. *Residuo più stretto,
dichiarato: se lo strumento di sistema non accetta di spingere su disco quel singolo file,
si prosegue senza — e lì una mancanza di corrente lascerebbe un file provvisorio, non una
copia monca. Il danno peggiora nel modo giusto.*

⭐ **E installando il controllo sulla copertura è arrivata la conferma che serviva**: quel
secondo aggiornamento **non è costato un giorno**. La copia fatta prima di aggiornare ha
*sostituito* quella dello stesso giorno invece di aggiungersi — prima due giorni, dopo
due. *Aggiornare non consuma più la storia*, ed è la prova sul campo che il primo rimedio
funziona, arrivata da un'operazione fatta per tutt'altro. ⚠️ Resta vero che oggi la
copertura è di **due giorni** e tornerà a sette il 2 agosto: il controllo adesso lo **dice
a ogni giro** invece di lasciarlo dedurre, che è tutto quello che poteva fare.

📌 E su `H60`, «chiuso» significa **il controllo**, non il dato: l'indirizzo resta nella
storia del repo e nelle tre versioni, per decisione del proprietario.

Gli altri **9 parziali** non sono lavoro a metà: sono **scelte** o **rinvii dichiarati**, con
il loro *perché* nel registro:

- **Scelte deliberate** (resteranno tali): il *contatore globale* di `H4` (auto-lockout
  dell'owner); il *push off-site* di `H5` (la cartella `backups/` la porta dove vuole
  chi installa); il gruppo `docker` dell'operator in `H12` (toglierlo romperebbe
  l'update — la whitelist sudo è comunque fatta); il *chiaro-in-avanti* della password
  in `H16` quando il PC non ha bcrypt (per non imporre una dipendenza al PC di deploy);
  `frame-ancestors`/`unsafe-inline` della CSP Mini App in `H35` (servirebbe un client
  Telegram reale per verificare che non rompano la pagina).
- **Parziale, col residuo scritto**: il pinning ai digest nel compose (`H22`) c'è dalla
  `v0.59.0`, ma un'installazione nuova lo accende al primo update (gli installer
  scaricano per tag e non verificano digest).
- **Rimedio provvisorio, col prezzo scritto** (`H102`, 24/11/2026): dove l'uid 1000 della
  macchina è già di un altro utente, i segreti sono leggibili al gruppo 1000 dell'host, perché
  i servizi girano come uid 1000 fisso e altrimenti non partirebbero. Sulle macchine con
  l'operatore a uid 1000 (una VPS vuota) non cambia niente. Si toglie quando i servizi
  gireranno col numero dell'operatore.
- **Parziale, con la seconda difesa da fare** (`H117`, 20/12/2026): ogni servizio interno sta su
  una rete sua, condivisa col solo gateway, ma il confine è ancora solo la rete. Manca il segreto per
  destinazione che il servizio chiamato verifica, scelto dal proprietario insieme alle reti.
- E, fuori dai parziali, un **rischio accettato con data di revisione**: l'approvazione
  manuale dei rilasci in `H24`. Con un solo account non sarebbe un confine; il rischio che copriva lo copre la
  **quarantena di 48 ore** dell'auto-update (postilla sotto).

L'hardening è difesa in profondità, non una garanzia, e il progetto è **pre-1.0**.
Se trovi qualcosa, [scrivimi](#reporting-a-vulnerability).

## Dati a riposo

Onestà su cosa **non** è cifrato a riposo, perché è facile darlo per scontato:

- **Il volume dell'archivio** (`archive-data`) e il **disco della VPS** non sono
  cifrati. Chi ottiene un dump del disco legge l'archivio in chiaro. Se ti serve la
  cifratura a riposo, va fatta a livello di disco/volume dall'infrastruttura (LUKS,
  volume cifrato del provider) — vps1777 non la impone per non gestire un'altra
  chiave sulla macchina.
- **Gli strati locali della memoria 1777** (`fatti.md`, `errata.md` in
  `/var/lib/nlm/memoria-1777/`, il volume dati di nb1777-mcp, da `0.44.0`) sono
  dati personali dell'owner **in chiaro sul disco** come tutto il volume; non
  stanno nel repo per costruzione. Fra i servizi in esercizio li monta solo
  `nb1777-mcp` — il container di backup li legge in sola lettura per cifrarli — e
  li restituisce solo il tool `canonico(full=true)` a una sessione autenticata; nel
  backup notturno viaggiano cifrati. Cosa NON metterci è scritto
  in [docs/MEMORIA-1777.md](docs/MEMORIA-1777.md): persone terze, famiglia, il personale.
- **I secret** (`secrets/*.txt`) sono in chiaro sul disco (mode 600; 640 al gruppo 1000 nel caso `H102`), montati in
  `/run/secrets/` (bind-mount in sola lettura, non una tmpfs). Stessa storia: la protezione è nei permessi e nel non
  finire nei log/argv/backup-non-cifrati (vedi sopra), non nella cifratura a riposo.
- **I backup** (`.tar.age`) invece **sono** cifrati (age), con la chiave privata
  fuori dalla VPS — dal `0.43.13` su due livelli, core notturno e archivio
  settimanale compresso, entrambi cifrati allo stesso modo
  ([docs/BACKUP-RESTORE.md](docs/BACKUP-RESTORE.md)). **Lo snapshot pre-update no**, ed è una scelta: contiene
  `archive-data.tar` (~2,6 GB, l'archivio **in chiaro**) e `gateway-data.tar`, e
  **non** contiene più i cookie Google (`H14`, `H56`), né, dalla 0.98.71, gli indici della ricerca per senso. *Dire solo cosa non contiene
  sarebbe la metà comoda della verità: lo stesso contenuto viaggia cifrato per una
  strada e in chiaro per l'altra.*
  - 🔒 **Perché non è cifrato, e perché cifrarlo sarebbe un peggioramento**: quello
    snapshot serve all'**auto-rollback** di `vps1777 update`, che gira **sulla VPS**,
    mentre la chiave privata age vive sul PC dell'owner e deve restarci. Cifrarlo
    renderebbe il rollback incapace di leggere ciò che gli serve **proprio nel momento
    in cui serve** — durante un aggiornamento andato male. Vedi l'intestazione di
    `tools/restore.sh` (la riga sullo snapshot «che NON può dipendere dalla age-key») e il
    blocco `H14` in testa a `tools/vps1777.py` (`SNAPSHOT_EXCLUDED_VOLUMES`). ⚠️ Vale anche per la variante
    «escludiamo `archive-data` dallo snapshot»: l'archivio **è** il dato che il
    rollback deve poter ripristinare.
  - 📏 **Quanto resta in chiaro, e per quanto**: `snapshot_prune` (in
    `tools/vps1777.py`) tiene l'ultimo snapshot di ognuna delle **ultime due versioni**
    (n e n-1, decisione del 29/08) più quello in uso come punto di ritorno, e cancella
    subito il resto; la soglia delle 72 ore vale solo per le cartelle senza versione nel
    nome. Gira a ogni update riuscito, a ogni auto-rollback e a ogni `vps1777 check`.
    Quindi sul disco restano in chiaro **al più due o tre copie** dei volumi dati.
    📜 Com'era fino al 29/08: si potava solo oltre 72h, e ogni update aggiungeva ~2,6 GB
    in chiaro per tre giorni (misurato il 27/07: due snapshot conviventi, 4,9 GB, la
    stessa copia dell'archivio due volte). Qui la coordinata `tools/vps1777.py:1021-1032`
    è sopravvissuta fino al 27/09 puntando a un'altra funzione: nessun presidio vede una
    riga che esiste e contiene altro (`tools/coordinate-nei-doc.py` lo dichiara).
- **Cancellazione**: l'archivio si cancella per **DB intero** (`/admin/archive`,
  con conferma e audit). La cancellazione per singola conversazione non c'è: è una
  scelta, non una dimenticanza.

## Che cosa si conserva, perché e fino a quando

Una riga per ogni cosa che la macchina tiene. «Fino a quando» è ciò che fa il codice, non
un'intenzione; dove non c'è una scadenza è scritto.

| Che cosa | Perché | Fino a quando |
|---|---|---|
| I database dell'archivio (le tue conversazioni) | è il prodotto: ritrovarle | **nessuna scadenza**: restano finché non cancelli tu il database, intero, dal pannello. Non si cancella una conversazione sola |
| Il log di audit del gateway (chi ha chiamato quale strumento, da quale IP; mai i contenuti) | ricostruire un accesso sospetto | 90 giorni (`AUDIT_RETENTION_DAYS`), e comunque un tetto in dimensione (20 MB): oltre, ciò che un connettore chiama, ciò che fa un anonimo e il resto (consensi, revoche, accessi) hanno ognuno la sua parte, e chi scrive tanto toglie posto solo alla sua. Le righe più vecchie si tolgono al primo evento dopo l'avvio e poi ogni 24 ore (fino alla 0.98.45 solo quando il file superava i 5 MB: un registro piccolo le teneva oltre) |
| I log dei container (stdout) | diagnosi | 10 MB × 5 file per servizio, poi i più vecchi si perdono |
| L'access-log di Caddy, solo col profilo Caddy (IP del client, percorso col segreto mascherato) | diagnosi dell'ingresso | rotazione per dimensione; **nessuna scadenza in giorni** |
| Gli snapshot pre-update (i volumi, **in chiaro**) | poter tornare indietro dopo un aggiornamento | l'ultimo delle ultime due versioni; il resto si cancella a ogni update, rollback o controllo giornaliero |
| I backup cifrati sulla macchina | ripristino | core: 7 giornalieri, 4 settimanali e le ultime 3 versioni; archivio: le ultime 2 copie. Quelli che porti fuori li tieni tu |
| Gli artefatti scaricati da NotebookLM | consegnarteli dal link | 30 giorni o 5 GB (`NLM_ARTIFACTS_GIORNI`, `NLM_ARTIFACTS_MAX_MB`) |
| Token revocati e famiglie di refresh | rifiutare un token rubato | fino alla scadenza naturale del token, poi si potano |
| Gli strati locali della memoria (`fatti.md`, `errata.md`) | servirli alle sessioni | **nessuna scadenza**: li scrivi e li togli tu |

## Limiti crittografici dichiarati

Tre cose che oggi reggono e che un giorno non basteranno. Non sono rilievi aperti: sono scelte
datate, scritte perché chi adotta il progetto le trovi qui e non le scopra.

- **I backup sono cifrati con `age` e chiave X25519 classica.** Non è resistente a un computer
  quantistico: chi copiasse oggi un backup cifrato potrebbe aprirlo il giorno in cui quell'attacco
  diventa praticabile («raccogli ora, decifra poi»). Riguarda soprattutto le copie che escono
  dalla macchina. **Aggiornato il 25/11/2026:** dalla 1.3.0 (27/12/2025) `age` ha recipient
  post-quantum ibridi (ML-KEM-768 insieme a X25519, `age-keygen -pq`, chiavi pubbliche che
  cominciano con `age1pq1`). vps1777 non li usa ancora: gli installatori chiedono una chiave
  classica, perché il passaggio vuole `age` ≥ 1.3 dappertutto. L'immagine del backup notturno ce l'ha
  (1.4, dal 22/12/2026); il backup che precede ogni update usa invece l'`age` della macchina, e
  Debian 12 e 13 e Ubuntu 24.04 sono fermi alla 1.1 e alla 1.2. Si sblocca quando anche quel backup
  avrà `age` ≥ 1.3: dalla distribuzione, o usando la stessa immagine. `age` rifiuta di mescolare
  destinatari classici e ibridi, quindi il passaggio si fa tutto in una volta, con una chiave nuova.
  Chi ha già una chiave ibrida e `age` ≥ 1.3 sulla macchina la può usare. Il passaggio è rinviato con
  una data: **si rivede il 31/03/2027** (scelta del
  25/11/2026), quando `age` 1.3 sarà nelle distribuzioni stabili; fino ad allora vale il rischio
  scritto sopra, soprattutto per le copie che escono dalla macchina.
- **Il canale di aggiornamento è firmato con cosign classico** (ECDSA, firma senza chiave via
  Sigstore). Una firma non si «raccoglie oggi per romperla poi»: il rischio comincia quando
  falsificarla diventa possibile, e allora andrà cambiata. Oggi non c'è una firma post-quantum.
- **I metadati di una release hanno una scadenza solo per l'aggiornamento automatico** (dalla
  0.98.13). La firma di un pacchetto dice che è autentico, non che è l'ultimo: chi controllasse la
  rete fra la macchina e GitHub potrebbe continuare a servirle una release vecchia e autentica (un
  «congelamento»). Per questo un workflow firma ogni settimana un canale che dice «l'ultima stabile
  è la X» e scade dopo 45 giorni; l'aggiornamento automatico, se il canale è scaduto, assente o con
  una firma che non torna, si ferma e avvisa (`docs/UPDATE.md`, «Il canale firmato»). Restano tre
  limiti: l'aggiornamento a mano non guarda il canale; nemmeno l'automatico lo guarda se la
  macchina segue le prerelease (`VPS1777_RELEASE_CHANNEL=prerelease`); e un congelamento più
  corto della vita del canale (fino a 45 giorni) non si vede. È l'idea del «timestamp» di TUF ridotta a un file: non c'è
  rotazione né revoca di chiavi.

## Postilla — l'hardening che faremo al 100% più avanti

Alcune protezioni sono state **rimandate di proposito**, non scartate, perché in
questa fase i rilasci sono frequenti e aggiungerebbero attrito:

- **Cifratura del disco della VPS** (voce `H56` del registro: chiuderebbe in un
  colpo archivio, secret e snapshot pre-update, **senza toccare l'auto-rollback**,
  perché il decifrato è trasparente alla macchina — vedi §Dati a riposo per il
  perché cifrare il solo snapshot non si può). La traiettoria, per data, perché ognuna era vera alla sua:
  **27/07/2026** — decisione dell'owner: *«cripteremo il disco quando lo formatto
  la prossima volta»*. **22-23/08/2026** — il format è arrivato e la cifratura è
  stata **provata davvero**: su Debian 13 con volumi cifrati la VPS risultava
  instabile, ed è stata rimessa Debian 12 coi dischi in chiaro. La decisione è
  registrata come **rischio accettato** in `security/findings.yml`, voce `H56`:
  non più un rinvio, una scelta con la sua prova. Se un'immagine cifrata stabile
  tornerà disponibile per questa macchina, la voce si riapre — sul disco, non nel
  codice: `vps1777` non la impone né gestisce un'altra chiave.
- **Approvazione manuale dei rilasci** (parte di `H24`) — **rischio accettato il
  27/09/2026 e rinnovato il 22/12/2026: da rivedere entro il 27/03/2027**, o prima se entra un secondo
  account con scrittura. Un GitHub *environment* `release` con
  reviewer chiederebbe un'approvazione a ogni tag. Rivalutato con le misure: i tag
  pubblicati sono già **immutabili** (ruleset in `security/rulesets/`), `main` rifiuta
  force-push e cancellazioni anche all'admin, la Release parte solo col commit verde in
  CI e firma le immagini, e il repo non ha secret con cui un workflow possa coniare un
  tag da solo. Il punto che decide: con **un solo account** il revisore è lo stesso
  token che crea il tag, e un token può approvare anche via API. Il gate fermerebbe un
  tag creato per sbaglio, non una mano che sbaglia con quel token; e costerebbe un clic
  a ogni rilascio. Il rischio vero stava a valle: l'auto-update installava l'ultima
  release appena usciva. Da qui la cura adottata al suo posto, la **quarantena**:
  l'auto-update installa da solo solo una release pubblicata da almeno 48 ore, così una
  sbagliata si ritira in tempo segnandola *prerelease* (dettagli in
  [docs/UPDATE.md](docs/UPDATE.md)). Il gate torna in discussione se entra un secondo
  account con accesso in scrittura, o se un workflow ottiene il potere di creare tag.
- **Audience nel gettone (RFC 8707) non implementata — scelta dichiarata**
  (vaglio corso1777, 03/09/2026; riscritta il 04/12/2026). Fino alla 0.98.43 un
  token buono per un servizio era buono per l'altro. Dalla 0.98.44 non più: ogni
  connettore è legato a un servizio nella sua scheda e il proxy rifiuta le
  chiamate verso gli altri (vedi «Un connettore, un servizio» qui sopra). Resta
  vero che l'`aud` dei nostri access token è il `client_id` del client DCR, che
  il parametro `resource` mandato dai client serve solo a proporre la scelta sul
  consenso, e che i server MCP dietro il gateway non validano il token in
  proprio: il controllo sta tutto nel gateway. È difendibile **in questo
  assetto**: installazione single-owner (il token è legato al `sub`
  dell'owner), backend su reti Docker `internal` (una per servizio) non raggiungibili da fuori,
  container non-root con `cap_drop ALL` e rootfs read-only, path-secret sul
  gateway. Le condizioni che riaprono la voce sono due, e vanno prese sul
  serio: **più utenti/tenant** sullo stesso gateway, o **un backend esposto
  senza il gateway davanti**. In quei casi serve il servizio scritto nel
  gettone e verificato da chi lo riceve, con il costo dichiarato (più giri al
  token endpoint, e il token exchange RFC 8693 se un backend dovrà chiamare
  l'altro).

## Out of scope

- Vulnerabilità in immagini base (Python, Alpine, Caddy, cloudflared, Portainer, busybox) o nel pacchetto Tailscale dell'host — segnalale a monte
- Misconfigurazioni del DEPLOYER (es. lasciare la VPS aperta su altre porte)
- Account claude.ai compromessi (responsabilità Anthropic)
- Account Google compromessi (responsabilità Google)
