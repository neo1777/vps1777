# Onboarding — vps1777

Dopo `./deploy.sh`, lo stack gira ma è "dormiente": mancano le credenziali
(Tailscale, bot, NotebookLM). Le configuri **dal pannello web**, senza terminale
(tranne un comando finale di applicazione).

## Flusso

```
┌─────────────────────────────────────────────────────────────────┐
│  1. ./deploy.sh           (dal PC, ~10 domande, pull + avvio)   │
│         ↓                                                        │
│  2. <pannello>/admin/setup   (browser, login admin)             │
│     via Funnel, dominio HTTPS o tunnel SSH (vedi §2)            │
│     inserisci: Tailscale key · bot token + owner id → Salva     │
│     profilo nlm (tgz): link → /admin/nlm, attivo subito         │
│         ↓                                                        │
│  3. ./deploy.sh --apply   (dal PC, applica tutto via SSH)       │
│     tailscale up · verifica Funnel · URL · restart              │
│         ↓                                                        │
│  4. https://<host>.ts.net/admin/setup   (tutto verde)          │
│     + connector claude.ai                                       │
└─────────────────────────────────────────────────────────────────┘
```

## 1. Deploy

Dal tuo PC, nella cartella del repo clonato:

```bash
./deploy.sh [IP_VPS]
```

Chiede IP (se non lo passi), utente e password SSH (vuota = usa la tua chiave; con la
password serve `sshpass` sul PC), email admin, `TELEGRAM_OWNER_ID`, ingress (per
Tailscale hostname e auth-key, per Caddy dominio ed email, per Cloudflare il token del
tunnel e l'hostname pubblico), token del bot, se generare la password admin e, alla fine, se
riavviare la VPS per provare la ripartenza al boot. I requisiti della VPS sono quelli di
[INSTALL.md](INSTALL.md), con una restrizione: `deploy.sh` installa Docker e i pacchetti con
`apt-get`, quindi la VPS dev'essere Debian o Ubuntu. Al termine, lo stack è su. La porta 8080 del
gateway è pubblicata **solo sul loopback** della VPS (`127.0.0.1`): la governa
`GATEWAY_BIND` col profilo Tailscale (`compose.ingress.tailscale.yaml`) e
`ONBOARDING_BIND` con Caddy e Cloudflared (`compose.onboarding.yaml`). Da
Internet la 8080 non si raggiunge; alla fine `deploy.sh` stampa come aprire il
pannello nel tuo caso.

## 2. Pannello /admin/setup

Come ci arrivi dipende dal profilo:

| Caso | Indirizzo |
|---|---|
| Tailscale, auth-key data al deploy | `https://<host>.ts.net/admin/setup` — il Funnel è già attivo |
| Caddy o Cloudflared | `https://<tuo-dominio>/admin/setup` — il proxy serve HTTPS dal primo avvio |
| HTTPS non ancora pronto (Tailscale senza key, certificato non emesso) | tunnel SSH dal tuo computer: `ssh -L 8080:127.0.0.1:8080 <utente>@<IP_VPS>`, poi `http://127.0.0.1:8080/admin/setup` |

> Con Caddy o Cloudflared, `ONBOARDING_BIND=0.0.0.0` nel `.env` della VPS
> rimette la porta su tutte le interfacce (`http://<IP_VPS>:8080/admin/setup`): la variabile si
> legge quando il gateway nasce, quindi dopo averla scritta va ricreato con l'overlay
> `compose.onboarding.yaml` (gli stessi `-f` del tuo avvio, più quello, e `up -d gateway`).
> È un compromesso dichiarato: pannello e login viaggiano in HTTP, quindi
> password e sessione admin passano in chiaro finché non c'è HTTPS. Toglila
> appena il pannello risponde in HTTPS.

Login con l'email admin e la password: il deploy la stampa se lo lanci da un terminale;
se l'output va altrove (una pipe, un log, un agente) la scrive in
`~/.config/vps1777/admin-password-<data>.txt`, leggibile solo dal tuo utente, e ti dice
dove (H75). Copiala nel password manager e cancella il file.

Il pannello mostra **lo stato dei componenti** a semafori e i form per:

| Sezione | Cosa inserisci | Dove lo prendi |
|---|---|---|
| Tailscale Funnel | **Auth-key** (`tskey-auth-…`). La prendi diretta dalle Keys, oppure te la genera un OAuth client (*Modalità B* in [INGRESS.md](INGRESS.md)) — ma nel form va **sempre la key**, non il Client ID | [login.tailscale.com/admin/settings/keys](https://login.tailscale.com/admin/settings/keys) |
| Bot Telegram | token + owner id | [@BotFather](https://t.me/BotFather) + [@userinfobot](https://t.me/userinfobot) |
| URL pubblico | (opzionale) solo per Caddy/Cloudflared con dominio tuo | — |

Clicca **Salva configurazione**. I valori vanno in un file temporaneo
(`onboarding/pending.json`) sulla VPS, in attesa di applicazione.

Il **profilo NotebookLM** non passa da questo form: dalla pagina setup il link
«Carica profilo NotebookLM →» porta a `/admin/nlm`, dove carichi il tar.gz che
prepari sul tuo PC (`nlm login`, poi
`cd ~/.notebooklm-mcp-cli && tar czf nlm-profile.tgz profiles/default`; i dettagli
in [INSTALL.md](INSTALL.md), Post-install).

> **NotebookLM è già attivo al volo**: l'upload del profilo da `/admin/nlm`
> non richiede `--apply`, il servizio lo legge alla prossima chiamata.

## 3. Applica

Dal tuo PC, nella cartella del repo:

```bash
./deploy.sh --apply
```

Prima di scrivere mostra che cosa cambia (proprietario e bot di Telegram, indirizzo pubblico, prima e dopo) e chiede
se è quello che hai scritto tu: se non lo riconosci, rispondi no. Senza un terminale si ferma; `--apply --yes` non
chiede.

Cosa fa (via SSH):
- valida la forma di ogni valore di `pending.json`, poi scrive `TS_AUTHKEY` e
  `TELEGRAM_OWNER_ID` in `.env`, il Docker secret `telegram_bot_token` e la
  chiave derivata `secrets/telegram_webapp_secret.txt`, con cui il gateway
  verifica la Mini App senza avere il token ([MINIAPP.md](MINIAPP.md))
- `tailscale up` con la key → ricava l'URL `*.ts.net`, attiva il Funnel e
  controlla **da questo PC** che risponda davvero. Il nome del nodo è quello scritto
  nel `.env` della VPS dall'installazione; se sul PC è impostato `TS_HOSTNAME` vince
  quello, e se è diverso lo dice prima di rinominare (cambia anche l'indirizzo) e,
  quando il nodo ha preso il nome nuovo, lo scrive nel `.env` della VPS
- dopo un `tailscale up` riuscito azzera `TS_AUTHKEY` in `.env`: la key è
  monouso, e il nodo resta nel tailnet senza di lei (H15)
- imposta `PUBLIC_BASE` con quell'URL (o con quello che hai dato nel pannello)
- riavvia i servizi con `vps1777 up` sulla VPS ([CLI.md](CLI.md)): gli stessi file
  e profili di compose che usano `update` e `rollback`, quindi anche gli overlay
  delle feature dichiarate (backup, portainer, caddy-dns01). Se la CLI sulla VPS è
  di una versione che non ha ancora quel comando: senza overlay dichiarati riavvia
  col comando di prima e lo dice; con overlay dichiarati **si ferma prima di
  scrivere qualunque cosa** e chiede di aggiornare la VPS. Se `vps1777 up` fallisce
  si ferma col motivo, senza ripieghi. Poi rilancia `vps1777 check`, così il
  pannello mostra subito la sonda con l'indirizzo nuovo. Con Caddy o Cloudflared il
  riavvio è senza `compose.onboarding.yaml`, quindi la 8080 sull'host si chiude
  del tutto. Col profilo Tailscale il gateway resta su `127.0.0.1:8080`,
  raggiunto solo dal Funnel. Se il Funnel **non** risponde, come ripiego scrive
  `GATEWAY_BIND=0.0.0.0` e la 8080 si apre in HTTP su tutte le interfacce,
  perché la macchina resti raggiungibile, e te lo dice. **Richiuderla tocca a te**: quando
  il Funnel risponde, riporta `GATEWAY_BIND=127.0.0.1` nel `.env` e ricrea il gateway
  (finché resta aperta, login e sessione passano in chiaro)
- cancella `pending.json`
- stampa l'URL HTTPS finale

## 4. Verifica + connector

Apri `https://<host>.ts.net/admin/setup` → tutti i semafori verdi.

Poi su [claude.ai](https://claude.ai) → Settings → Connectors → Add custom connector:
```
https://<host>.ts.net/<GATEWAY_SECRET>/archive/mcp
https://<host>.ts.net/<GATEWAY_SECRET>/nb1777/mcp
```
(il `GATEWAY_SECRET` lo consegna il deploy: a schermo se lo lanci da un terminale, altrimenti
in un file `600` — con le URL dei connettori già composte — che la riga `RESULT_SECRET_FILE=`
nomina (H77); login OAuth con email+password admin.)

> ⚠️ **Dopo una reinstallazione** questi URL cambiano SEMPRE (il secret è
> rigenerato; e l'hostname, se il device Tailscale è stato ricreato): i connector
> esistenti su claude.ai vanno ricreati con l'URL nuovo — non torneranno a
> funzionare da soli. Vedi [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

E manda `/start` al tuo bot Telegram.

> **Aggiornamenti già pronti**: l'installer ha attivato il canale di update
> (comando `vps1777 update`, tab **Update** del pannello, check giornaliero con
> notifica Telegram). Quando esce una release ti arriva un avviso; aggiorni con
> un comando o un click, con backup e rollback automatici. Vedi [UPDATE.md](UPDATE.md).

## Perché questo flusso (e non tutto-web)?

Il gateway gira in un container **non privilegiato**: per sicurezza non ha
accesso al Docker daemon né ai secret host (un container con quei poteri =
root sull'host, inaccettabile per un servizio esposto a internet).

Quindi la separazione è netta e voluta:
- **raccolta dati** → pannello web (nessun privilegio, solo scrittura di un file)
- **applicazione** → `deploy.sh --apply` dal tuo PC (ha già SSH+sudo)

È il miglior compromesso sicurezza/comodità senza componenti privilegiati
sulla VPS.
