# Secrets — vps1777

Tutti i secret stanno in `secrets/*.txt` (gitignored) e vengono montati nei container in `/run/secrets/<name>`, in sola lettura. Con Docker Compose fuori da Swarm un secret `file:` è un **bind mount del file dell'host**: dentro il container ha gli stessi permessi e lo stesso proprietario che ha fuori (gli installer lo lasciano `600`, dell'utente che l'ha generato — per questo quell'utente deve essere l'UID 1000 dei container, vedi [TROUBLESHOOTING.md](TROUBLESHOOTING.md)). Eccezione provvisoria (`H102`): se sulla macchina l'UID 1000 è già di un altro utente, `tools/permessi-servizi.sh` dà la lettura al gruppo 1000 (`secrets/` a 750, i file a 640, `onboarding/` a 2770): lì chi sta nel gruppo 1000 legge i segreti.

## Inventario

| Secret | File | Cosa contiene | Chi lo legge |
|---|---|---|---|
| `gateway_secret` | `secrets/gateway_secret.txt` | namespace nelle URL `/<SECRET>/<service>/mcp` (24-32 char) **e** segreto dei canali interni: verso nb1777-mcp (v0.30.0) e, per il bot, verso `/internal/notifications` del gateway | gateway, nb1777-mcp, nb1777-bot |
| `oauth_signing_secret` | `secrets/oauth_signing_secret.txt` | firma JWT HS256 (≥32 byte) | gateway |
| `admin_password_bcrypt` | `secrets/admin_password_bcrypt.txt` | hash bcrypt della password admin (rounds=12) | gateway |
| `archive_desc_secret` | `secrets/archive_desc_secret.txt` | segreto del canale interno con cui archive-mcp inoltra al gateway le `set_description` (separato da `gateway_secret` di proposito) | gateway, archive-mcp |
| `telegram_bot_token` | `secrets/telegram_bot_token.txt` | TOKEN bot da BotFather | nb1777-bot (e la CLI sull'host, per le notifiche) |
| `telegram_webapp_secret` | `secrets/telegram_webapp_secret.txt` | chiave **derivata** dal token (HMAC_SHA256 con chiave «WebAppData», 64 hex) con cui si verifica l'`initData` della Mini App — non risale al token. La scrive l'installer; la riallineano al token `rotate-secret.sh`, `vps1777 update`, `vps1777 rollback` e un nuovo giro di `./setup.sh` | gateway |
| `cloudflared_token` | `secrets/cloudflared_token.txt` | (opz) CF Tunnel token | cloudflared sidecar |
| `cf_api_token` | `secrets/cf_api_token.txt` | (opz) token API Cloudflare per la sfida DNS-01, permessi Zone·Zone·Read + Zone·DNS·Edit sulla zona — solo con la feature `caddy-dns01` | caddy (immagine `vps1777-caddy-dns01`) |

> Il gateway **non** monta il token del bot: gli basta la chiave derivata. Chi buca il
> gateway può al massimo forgiare un `initData` per la Mini App di quel gateway, non
> parlare come il bot. La chiave la scrivono gli installer; `vps1777 update` la ricalcola
> dal token a ogni avvio dello stack che fa (vedi la rotazione del token, sotto).

> **Tailscale**: `TS_AUTHKEY` **non** è un Docker secret — passa da `.env` solo il
> tempo del provisioning. Tailscale gira **sull'host** (non più in un sidecar), e la
> authkey è **monouso**: dopo un `tailscale up` riuscito l'installer la **azzera da
> `.env`** (che è a `chmod 600`) — così non resta sul disco una credenziale già
> spesa (H15). Con l'installer è generata da un OAuth client (il cui *secret* resta
> sul tuo PC). Vedi [INGRESS.md](INGRESS.md).

## Generazione iniziale

`setup.sh` genera la prima volta quelli che si possono generare (i segreti casuali, l'hash della password, la chiave derivata); i token di Telegram e di Cloudflare li fornisci tu. Per rigenerarne uno singolo: cancellalo (`rm secrets/<file>`), rilancia `./setup.sh` e poi riavvia i servizi che lo montano (`docker compose restart …`, colonna «Chi lo legge» qui sopra): `setup.sh` non ricrea i container, e i servizi leggono i secret all'avvio. Per `gateway_secret`, `oauth_signing_secret`, `admin_password` e `telegram_bot_token` usa piuttosto `tools/rotate-secret.sh` (sotto), che riavvia da sé.

## Rotation senza downtime

### Rota `gateway_secret`

```bash
NEW=$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')
echo -n "$NEW" > secrets/gateway_secret.txt
# Riavvia TUTTI i consumatori, non solo il gateway (vedi sotto)
docker compose restart gateway nb1777-mcp nb1777-bot   # < 2s downtime
# I tuoi URL connector cambiano: rigenerali da claude.ai
```

Un motivo in più per ruotarlo, se hai installato prima della versione che cura `H114`: fino ad
allora il segreto è finito in chiaro nel registro di audit a ogni collegamento di un connettore.
L'aggiornamento ripulisce il registro, non i backup e gli snapshot fatti prima; e fra questi
c'è lo snapshot che quello stesso aggiornamento fa prima di partire, che quindi porta ancora le
righe com'erano (è in chiaro sul disco della VPS, e si cancella da sé dopo due versioni) (dettagli nel
`CHANGELOG.md` e in `security/findings.yml`, voce `H114`).

Più semplice: `./tools/rotate-secret.sh gateway_secret` fa tutto questo. Davanti a un
terminale stampa il segreto nuovo e le due URL dei connettori; se l'output va altrove (un
agente, una pipe, un log) li scrive in `~/.config/vps1777/gateway-secret-<data>.txt` (600) e
stampa solo il percorso (H77): copiali su claude.ai, poi cancella il file. `deploy.sh` fa lo
stesso a fine installazione (`RESULT_SECRET_FILE=` invece di `RESULT_SECRET=`).

> **Perché tre servizi e non solo il gateway.** Dalla v0.30.0 il `gateway_secret`
> non è più solo il namespace dell'URL: è **anche** il segreto con cui gateway e
> bot si autenticano verso gli endpoint interni di `nb1777-mcp` (il bot, dalla cura del 20/12/2026,
> passando dal gateway: `/internal/nb1777/*`, H117) (il profilo
> NotebookLM — vedi [SECURITY.md](../SECURITY.md)). Riavviare il solo gateway lo
> lascerebbe col segreto nuovo mentre gli altri due hanno ancora il vecchio: il
> canale interno di nb1777-mcp risponderebbe **403** (quello del gateway **404**), `/admin/nlm` direbbe "nb1777-mcp non
> raggiungibile" e il bot crederebbe l'auth NotebookLM mancante.
> `tools/rotate-secret.sh` lo fa già correttamente.

### Rota `oauth_signing_secret`

```bash
NEW=$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')
echo -n "$NEW" > secrets/oauth_signing_secret.txt
docker compose restart gateway
# ATTENZIONE: invalida TUTTI i token attivi (access, refresh, admin, miniapp):
# anche il refresh token è firmato con questa chiave, quindi claude.ai non può
# rinnovarli. Riconnetti i connettori (rifai il login OAuth): le URL non cambiano
# e il client registrato resta, non serve ricrearli. Admin e Mini App: nuovo login.
```

### Rota `telegram_bot_token` (e la chiave derivata)

```bash
./tools/rotate-secret.sh telegram_bot_token   # revoca su @BotFather, incolla il nuovo:
                                              # scrive il token, RIDERIVA la chiave, riavvia bot e gateway
```

Dalla 0.63.0 `rotate-secret.sh` rideriva da sé la chiave della Mini App; prima scriveva
solo il token, e il secondo passo andava fatto a mano.

> ⚠️ **Perché conta.** La chiave derivata è una funzione del token: col token nuovo e la
> chiave vecchia il bot risponde e la Mini App **rifiuta tutti**, senza un errore che
> nomini la chiave. Si ricalcola da sola con `rotate-secret.sh`, con un `vps1777 update`
> che installa davvero una versione, con `vps1777 rollback`, nell'auto-rollback e con un nuovo giro
> di `./setup.sh` — non
> con un `docker compose restart`. Se hai riscritto il token a mano nel file, rilancia
> `rotate-secret.sh telegram_bot_token` (o vedi [TROUBLESHOOTING.md](TROUBLESHOOTING.md)).

### `cf_api_token` (feature `caddy-dns01`): crearlo e ruotarlo

Non lo genera nessun installer: lo rilascia Cloudflare. Su dash.cloudflare.com → My
Profile → API Tokens → **Create Token**, permessi **Zone · Zone · Read** e **Zone · DNS ·
Edit**, *Zone Resources* ristrette alla sola zona del tuo dominio (i due permessi sono
quelli che il plugin `caddy-dns/cloudflare` v0.2.4 dichiara necessari: `Read` per trovare
la zona, `Edit` per scrivere il record TXT della sfida). Poi, sulla VPS:

```bash
install -m 600 /dev/null secrets/cf_api_token.txt   # vuoto, già 600, dell'utente dello stack
nano secrets/cf_api_token.txt                       # incolla il token
```

Caddy lo legge da `/run/secrets/cf_api_token` col segnaposto `{file.…}`: il valore non
passa mai da una variabile d'ambiente (che `docker inspect` mostrerebbe). Il file resta
`600` dell'UID 1000 come gli altri; per leggerlo il container di Caddy, che gira come root
con `cap_drop: ALL`, ha in più la sola capability `DAC_OVERRIDE`, e solo con l'overlay
della feature. Percorso completo e prova: [INGRESS.md](INGRESS.md) §DNS-01.

**Rotazione** (soglia 180 giorni: chi ha questo token riscrive i record della zona, cioè
può puntare il dominio altrove e farsi emettere un certificato valido):

```bash
# 1. crea il token NUOVO su dash.cloudflare.com (stessi permessi), poi:
nano secrets/cf_api_token.txt                 # sostituisci il valore
docker compose -f compose.yaml -f compose.ingress.caddy.yaml \
  -f compose.ops.caddy-dns01.yaml --profile ingress.caddy up -d --force-recreate caddy
#    (aggiungi gli -f/--profile delle altre feature che hai: vedi OPS.md)
# 2. controlla i log di caddy, poi REVOCA il vecchio token su dash.cloudflare.com
```

Il certificato già emesso non dipende dal token: il token serve al rinnovo. Se il file
manca o non è leggibile, Caddy non parte e lo dice (`placeholder: failed to read file`).

### Rota `admin_password_bcrypt`

```bash
ADMIN_PWD_RAW="<nuova_password>" python3 -c '
import os, bcrypt
print(bcrypt.hashpw(os.environ["ADMIN_PWD_RAW"].encode(), bcrypt.gensalt(12)).decode())
' > secrets/admin_password_bcrypt.txt
docker compose restart gateway
```

Oppure `./tools/rotate-secret.sh admin_password`: con Invio vuoto la genera lui (24
caratteri) e la mostra solo se l'output va a un terminale; altrimenti la scrive in
`~/.config/vps1777/admin-password-<data>.txt` (600) e stampa il percorso (H75: una
password stampata davanti a un agente finisce nel suo transcript, e da lì nell'archivio).

Il pannello `/admin/secrets` documenta la procedura ma non la esegue: il
gateway non ha privilegi per riscrivere i secret host né per riavviarsi
(stesso design del canale update, vedi [ARCHITECTURE.md](ARCHITECTURE.md)) —
la rotation si fa da CLI come sopra. Un `docker compose restart` non tocca le
immagini: nessuna build, nessun pull.

## Scadenze e monitoraggio

Un check host — `vps1777 secrets-status` (timer systemd **giornaliero**
`vps1777-secrets-check.timer`, `OnCalendar=daily`: era settimanale, ma la soglia più
stretta qui dentro è di un giorno) — calcola l'**età** di ogni secret (dall'mtime del
file, riscritto a ogni rotazione) e la confronta con una soglia:

| Secret | Fascia | Soglia consigliata | Rotazione |
|---|---|---|---|
| `telegram_bot_token` | **massima** (radice di fiducia Mini App) | **90 giorni** | manuale (revoca e rigenera su @BotFather) |
| `oauth_signing_secret` | alta | 90 giorni | manuale (invalida i token) |
| `admin_password_bcrypt` | alta | 90 giorni | manuale |
| `telegram_webapp_secret` | segue il token | 90 giorni | non si ruota a parte: si ricalcola dal token (sopra) |
| `gateway_secret` | media | 180 giorni | manuale (cambia le URL MCP) |
| `archive_desc_secret` | media | 180 giorni | manuale: rigenera il file e ricrea il gateway (e archive-mcp) — `rotate-secret.sh` non lo copre |
| `cloudflared_token` | bassa | 365 giorni | manuale (se usi l'ingress Cloudflare) |
| `cf_api_token` | media | 180 giorni | manuale (se usi `caddy-dns01`): vedi sotto |
| sessione NotebookLM | — | lo decide la sonda di nb1777-mcp (i 14 giorni contano solo se la sonda non ha un esito «ok») | `nlm login` sul PC e ricarica il profilo da `/admin/nlm` |
| via d'emergenza cosign aperta | — | **1 giorno** | togli `VPS1777_REQUIRE_COSIGN=0` dal `.env` (compare solo mentre è aperta) |

> **Perché `telegram_bot_token` è fascia massima (H29).** Non è un segreto
> "ordinario": è la **radice di fiducia della Mini App**. L'autenticazione della
> Mini App valida l'`initData` firmandolo con il token del bot — quindi **chi ha il
> token può forgiare un `initData` valido per QUALUNQUE user id**, compreso quello
> dell'owner, e passare per chiunque. Vale quanto una chiave di firma di sessione,
> non quanto un'API key qualsiasi: per questo la soglia consigliata scende a
> **90 giorni** (allineata a `oauth_signing_secret`), non 365. La revoca è
> immediata da @BotFather (rigenera il token → il vecchio smette di firmare).
> La soglia è **90 anche nel codice** (`tools/vps1777.py`, `_SECRET_POLICY`) dalla
> v0.33.0 (H29): il promemoria automatico e questa pagina dicono la stessa cosa.

Se un secret supera la soglia, il check **notifica il owner su Telegram** (`--notify`)
e lo segna nella pagina admin **`/admin/secrets`**, che mostra età, ultima rotazione
e stato di ogni secret + le istruzioni di rotazione. Scrive `onboarding/secrets_status.json`
(letto dal gateway). Manuale: `vps1777 secrets-status` in qualunque momento.

Il promemoria si può **posticipare** (dalla 0.83): il messaggio porta un bottone che apre
la Mini App sulla vista Sistema, e lì, se qualcosa è da ruotare, «Posticipa il promemoria
di 7 giorni» scrive `onboarding/secrets_posticipa.json`; finché quella data non passa
`secrets-status --notify` non manda niente (lo stato, il JSON e `/admin/secrets` restano
veri). «annulla», nella stessa vista, lo toglie. Se il promemoria non arriva più, guarda
prima quel file.

Cosa notifica e cosa no:

- **scaduti** → una notifica con l'elenco (niente scaduto, niente messaggio: la cadenza
  giornaliera non aggiunge rumore);
- **secret attesi e non trovati** in `secrets/` → solo nel log e nel campo `mancanti` del
  JSON, **nessuna notifica**. L'elenco è quello della tabella; `cloudflared_token` è
  atteso solo col profilo Cloudflare (fino alla 0.62.2 compariva sempre fra i mancanti),
  `cf_api_token` solo con la feature `caddy-dns01` dichiarata;
- **nessun secret trovato** → esce **2** (la unit risulta fallita) e, con `--notify`,
  lo dice su Telegram: non è «tutto a posto», è «non ho potuto guardare» (percorso o
  permessi sbagliati).

> Perché quasi tutto è **manuale**: ruotare `oauth_signing_secret`/`gateway_secret`
> in automatico romperebbe i connettori attivi (token/URL). L'auto-rotazione
> trasparente richiede un *key-ring con grazia* (roadmap). Il **refresh token
> OAuth**, invece, **ruota già da solo** a ogni uso, con revoca durevole e
> rilevamento del riuso (difesa dal furto token) — il ramo vive in
> `services/gateway/app/oauth.py`, eventi `oauth_refresh_rotated` e
> `oauth_refresh_reuse` nell'audit.

## Backup

Vedi [BACKUP-RESTORE.md](BACKUP-RESTORE.md). I secret vanno backuppati age-encrypted
insieme ai volumi. Dalla v0.26.0 il backup cifra con la sola chiave **pubblica**
(recipient in `tools/age-recipients.txt`); la chiave **privata** vive sul PC
dell'owner, **fuori dalla VPS**, e serve solo al restore — `backup.sh` non genera
più la coppia sulla VPS. Per **ruotare** la coppia age (e cosa ne è dei backup
vecchi) vedi [BACKUP-RESTORE.md](BACKUP-RESTORE.md#rotazione-della-chiave-age-h37).

## Threat model

- `secrets/`, `backups/`, `onboarding/` a mode 700 + file 600 (impostato dagli installer, H38); 750/640 e `onboarding/` a 2770 solo nel caso `H102`, descritto in cima
- Container vede solo i propri `/run/secrets/<name>`, montati in sola lettura con i
  permessi e il proprietario del file sull'host (`600`, UID 1000)
- **Log redatti** (v0.24.0): un filtro di logging (`app/logredact.py`) sostituisce
  il `gateway_secret` con `***` in ogni riga del gateway *prima* che venga scritta, e dalla
  0.98.9 anche i gettoni dei link firmati (`?t=…`, `/carica/<gettone>`: `H101`); dalla
  0.98.52 lo fa anche nella traccia di un'eccezione, che prima usciva com'era (gli
  altri secret non passano dai log; il token del bot lo maschera a parte il bot, con
  `app/registro.py`). Il `gateway_secret` vive nel PATH del proxy MCP (`/<SECRET>/<service>/mcp`) e
  finirebbe nella request-line dell'access-log di uvicorn: ora compare come
  `/***/<service>/mcp`. Con l'ingresso Caddy lo stesso vale per il **suo**
  access-log (`format filter` sul campo `request>uri`, dalla 0.67.0, H78: prima ci
  finiva in chiaro, misurato). Il filtro prende il segreto ovunque stia nell'URI, non
  solo all'inizio del path: anche nel `resource` che i client OAuth mandano
  all'autorizzazione e nei metadati chiesti col path in coda (H79, prima in chiaro,
  misurato con caddy:2.11). Con Cloudflare Tunnel invece l'URI lo vede Cloudflare
  per costruzione, perché termina il TLS: se lo registra lo decide la sua configurazione,
  non questo repo. È una difesa a valle, non sostituisce la rotazione: smette solo di
  produrre nuovi leak.
- **Segreti fuori dall'argv** (v0.29.0): `deploy.sh` passa i segreti via STDIN,
  non nell'argv → non compaiono in `ps`/`/proc/<pid>/cmdline` sull'host remoto.
- L'audit log NON contiene mai i valori, solo il nome del secret rotato — lo
  impone l'allowlist `_CHIAVI_NOTE` di `services/gateway/app/audit.py`: una
  chiave non dichiarata non entra nel log, qualunque cosa contenga
