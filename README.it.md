# vps1777

> 🇬🇧 **English**: [README.md](README.md) — e le pagine chiave in [docs/en/](docs/en/), tenute fresche da un test in CI.

![License](https://img.shields.io/badge/license-MIT-blue.svg)
![Python](https://img.shields.io/badge/python-3.12+-blue.svg)
![Docker](https://img.shields.io/badge/docker-compose%20v2-2496ED.svg)
![MCP](https://img.shields.io/badge/MCP-streamable--http-d97757.svg)
![Status](https://img.shields.io/badge/status-pre--1.0-orange.svg)
[![standard 1777](https://raw.githubusercontent.com/neo1777/vps1777/1777-bollino/bollino.svg)](https://github.com/neo1777/vps1777/blob/1777-bollino/SOA.md)

> **Un gateway self-hosted che mette i tuoi server MCP dietro un solo endpoint HTTPS,
> su un server che controlli tu**: accesso OAuth 2.1, aggiornamenti firmati, installer
> grafico (l'architettura completa è in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)).

<p align="center">
  <img src="docs/img/installatore.png" width="49%" alt="L'installatore grafico: un modulo che chiede l'indirizzo della VPS, l'utente SSH e l'email dell'amministratore, con il pulsante Installa in fondo">
  <img src="docs/img/pannello-aggiornamenti.png" width="49%" alt="Il pannello di amministrazione, scheda Update: la versione installata, l'ultima release e il pulsante per aggiornare">
</p>
<p align="center">
  <img src="docs/img/miniapp-notebook.png" width="30%" alt="La Mini App di Telegram su un telefono, scheda Notebook: l'elenco dei notebook di NotebookLM">
</p>
<p align="center"><sub>L'installatore che compili sul tuo PC · il pannello sul tuo server · la Mini App di Telegram.
Schermate vere, dati inventati (come si fanno: <a href="tools/schermate/LEGGIMI.md">tools/schermate</a>).</sub></p>

**Vuoi vederlo acceso prima di affittare qualcosa?** [Provalo sul tuo PC in 15 minuti](docs/PRIMI-15-MINUTI.md):
ogni passo coi tempi misurati su una macchina pulita, e ciò che in locale non si può vedere scritto.

Colleghi i **tuoi** server MCP (e bot Telegram) a [claude.ai](https://claude.ai),
Claude Code e all'app desktop, da un unico endpoint che chiede l'accesso (OAuth 2.1). vps1777 mette davanti
ai tuoi servizi un gateway con autenticazione, reverse proxy, pannello di
amministrazione e ingress HTTPS — e cresce con i plugin che ci aggiungi tu.

Lo installi da una **UI grafica** sul tuo PC (Windows / Mac / Linux): compili un
form, clicchi **Installa**, e alla fine hai l'URL HTTPS e i connector pronti da
incollare in claude.ai. Niente Docker da gestire a mano, niente shell sulla VPS.

```
┌──────────────────────────────────────────────────────────────────┐
│                                                                  │
│   claude.ai ──┐                                                  │
│   Claude Code ├──► https://<host>/<SECRET>/<service>/mcp         │
│   Mini App ───┘        │   la Mini App entra su /app/*,          │
│                        │   non sul path MCP                      │
│                        ▼                                         │
│            ┌───────────────────┐                                 │
│            │  Tailscale Funnel │  (o Caddy, o Cloudflared)       │
│            └─────────┬─────────┘                                 │
│                      ▼                                           │
│            ┌───────────────────┐    /admin/login · /admin/nlm    │
│            │     gateway       │    /admin/update · /admin/audit │
│            │  (OAuth 2.1 + DCR)│    /app/* (Mini App)            │
│            │     +/app/* UI    │                                 │
│            └─────────┬─────────┘                                 │
│                      ▼                                           │
│      ┌───────────────┼───────────────────────┐                   │
│      ▼               ▼                       ▼                   │
│  archive-mcp     nb1777-mcp     ocr     your-plugin              │
│  (FTS5 multi-DB) (NotebookLM)        (MCP/bot a piacere)         │
│                                                                  │
│  nb1777-bot: long-poll verso Telegram, mai dal gateway           │
│                                                                  │
└──────────────────────────────────────────────────────────────────┘
```

## Perché

Esporre un MCP a claude.ai significa, di solito, mettere mano a TLS, reverse
proxy, autenticazione, un dominio, e tenere tutto in piedi al reboot. vps1777 fa
quel lavoro una volta sola, bene: un gateway OAuth 2.1 davanti, un URL HTTPS
gratuito via Tailscale Funnel (o Caddy/Cloudflare se preferisci), e ogni nuovo
servizio diventa una voce nel routing. Tu pensi al tuo MCP; il resto è già qui.

## Installazione

Ti serve solo una **VPS Linux fresh** con IP e password root: **Debian 12 o 13**, entrambe
provate con un collaudo completo su macchina vergine (Debian 12 il 27/08/2026, in
[docs/COLLAUDO-VERGINE.md](docs/COLLAUDO-VERGINE.md); Debian 13 il 23/11/2026 e di nuovo il
20/12/2026, coi referti in [docs/collaudi/](docs/collaudi/)). I dischi erano in chiaro: Debian 13
con volumi cifrati, ad agosto e su un solo fornitore, risultava instabile (vedi `H56` in
`security/findings.yml`). Tre modi, dallo stesso repo.

> 💻 **Prima di affittarne una, provalo sul tuo PC.** Le tre vie qui sotto
> chiedono tutte una macchina vera con IP e root: la quarta no. Lo stack gira in
> locale su Docker — **dal clone al pannello admin, coi tempi misurati passo per
> passo**, e con ciò che in locale *non* si può vedere scritto invece che
> nascosto (l'HTTPS pubblico, prima di tutto):
> **[docs/PRIMI-15-MINUTI.md](docs/PRIMI-15-MINUTI.md)**.

### 🖱 Installer grafico — zero comandi (consigliato)

Sul **tuo PC**:

| Sistema | Avvio |
|---|---|
| Windows | doppio-click `installer/launch.bat` |
| Linux / Mac / WSL | doppio-click `installer/launch.sh` |

Si apre una pagina nel browser (se non si apre, usa l'indirizzo stampato nel terminale). Scrivi il codice che vedi nel terminale, compili il form, premi
**Verifica connessione**, attendi i semafori verdi, clicchi **Installa**. Segui
l'avanzamento live; a fine installazione vedi **URL pubblico, password admin e i
connector** da incollare in claude.ai. Dettagli: [installer/README.md](installer/README.md).

> **Cross-OS vero**: l'engine è Python puro (paramiko via SSH) — gira su
> **Windows nativo**, Mac e Linux, senza bash né WSL. La pagina ascolta solo su
> `127.0.0.1`; le credenziali vanno dove servono (la VPS, Tailscale, Telegram): dove va
> ciascun dato è scritto in [installer/README.md](installer/README.md). Il deploy **sopravvive al refresh** della pagina.

### 🚀 CLI — un comando dal tuo PC

```bash
git clone https://github.com/neo1777/vps1777.git && cd vps1777
./deploy.sh        # chiede IP/user/password + config, fa TUTTO via SSH
```

`deploy.sh` (Linux/Mac/WSL; per auth password serve `sshpass`) prepara la VPS
(Docker + Compose v2 + hardening), trasferisce il repo, genera `.env` + secrets
(random + bcrypt), avvia lo stack, **installa Tailscale sull'host e attiva il
Funnel HTTPS**, riavvia la VPS e verifica che tutto riparta al boot, infine
stampa URL e connector.

### 🛠 Manuale — sulla VPS

```bash
# prerequisiti di setup.sh: Docker Engine + Compose v2, che setup.sh NON installa
# (https://docs.docker.com/engine/install/), più:
sudo apt install git curl python3 python3-bcrypt    # NON python3-pip: PEP 668
git clone https://github.com/neo1777/vps1777.git && cd vps1777
./setup.sh                                          # wizard interattivo
# se hai risposto «no» a «Procedo ora?», lancia il comando che setup.sh stampa; con le
# feature di default (backup, autoupdate) carica anche l'overlay del backup, per esempio:
docker compose -f compose.yaml -f compose.ingress.tailscale.yaml -f compose.ops.backup.yaml \
  --profile ingress.tailscale --profile ops.backup up -d      # o caddy / cloudflared
```

> ⚠️ **Due cose che questo percorso incontra e l'installer grafico no** (misurate il
> 07/09/2026 su Debian 12 nuda):
> 1. **Se installi da root**, i `secrets/*.txt` restano `root:root` e i container —
>    che girano come UID 1000 — non li leggono: `gateway` e `nb1777-mcp` restano in
>    `Restarting`. Si risolve con `chown 1000:1000 secrets/*.txt`
>    ([docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)).
> 2. **La riga `docker compose` va lanciata dopo `setup.sh`**, che scrive `VPS1777_TAG`
>    in `.env`: da sola, senza `.env`, il default è `dev` e GHCR risponde
>    `manifest unknown`.

Per l'HTTPS pubblico (Tailscale / Caddy / Cloudflare) e i prerequisiti, vedi
[docs/INGRESS.md](docs/INGRESS.md). Per collegare i connector a claude.ai e
caricare l'auth NotebookLM, [docs/INSTALL.md](docs/INSTALL.md).

## Cosa include

| Servizio | Cosa fa | Porta interna |
|---|---|---|
| **gateway** | OAuth 2.1 + DCR + reverse proxy MCP + pannello `/admin/*` + Mini App `/app/*` | 8080 |
| **archive-mcp** | Ricerca su più DB — FTS5 e ibrida per senso, FTS5 + vettori — di export claude.ai, sessioni Claude Code, bundle di Recupero Sessioni, export Telegram (JSON o HTML) e documenti di testo (le immagini lette via OCR), con le schede di sessione e le stirpi (`get_session`, `get_stirpe`) e la lettura di più messaggi insieme (`get_many`, `precedenti`) e il delta fra due fotografie (`delta`): **19 tool**. Vedi [docs/ARCHIVE.md](docs/ARCHIVE.md) e [docs/RICERCA-IBRIDA.md](docs/RICERCA-IBRIDA.md) | 8002 |
| **nb1777-mcp** | Gemini Notebook (prima NotebookLM) via CLI `nlm` — **55 tool** (notebook, source, chat, 9 artefatti studio, doctor, canonico/memoria). Porta anche il **canonico della memoria 1777** ([docs/MEMORIA-1777.md](docs/MEMORIA-1777.md)). Vedi [docs/NB1777.md](docs/NB1777.md) | 8003 |
| **nb1777-bot** | Bot Telegram owner-only + launcher Mini App | (long-poll) |
| **ocr** | Tesseract in un container interno: gli occhi dell'ingest (immagini → testo `[ocr]`). Lo chiama via HTTP il lavoro `ingest`; nessuno esegue processi | 8004 |
| **ingest** | Lavoro a richiesta, non parte con `up`: dalla 0.84.0 indicizza i file che `/admin/archive` mette in coda, lanciato da `vps1777-ingest.path` con un tetto di memoria suo (2 GB), così un export enorme fa morire il lavoro e non il gateway. Stessa immagine del gateway, niente secret, solo il volume dell'archivio. Il gemello **indice-notturno** è l'aggiornamento incrementale notturno dell'indice per senso | — |

Più i **plugin** che ci aggiungi tu — un MCP o un bot in pochi file, senza
toccare il core. Vedi [docs/PLUGINS.md](docs/PLUGINS.md).

E la **Mini App Telegram** — la plancia mobile: si apre dal bot (bottone
*Pannello*), senza password (auth via identità Telegram, owner-only lato
server). Notebook con domande RAG dal telefono, ricerca nell'archivio, URL dei
connettori copiabili, scadenze secret, update a un tap. Vedi
[docs/MINIAPP.md](docs/MINIAPP.md).

## Aggiornamenti

Le immagini sono **pubblicate su GHCR dalla CI di release** (firmate cosign,
con SBOM): la VPS fa solo `docker compose pull`, **mai build** (vincolo 4GB).
Per aggiornare:

```bash
vps1777 update      # backup → pull + verifica digest → migrazioni → health-gate
```

oppure un click dal **pannello admin → tab Update**. Quando esce una release
il bot Telegram ti avvisa; se la nuova versione non torna in salute, **rollback
automatico**. Manuale completo: [docs/UPDATE.md](docs/UPDATE.md).

E di default **fa da sola**: `vps1777-auto-update.timer` applica lo stesso
update (firma verificata; se dopo l'aggiornamento lo stack non torna in salute, ritorno automatico alla versione di prima) da sola, **appena una release ha 48 ore di vita** (la guarda ogni giorno) — feature `autoupdate` in
`VPS1777_FEATURES`, attiva di default; per spegnerla vedi [docs/OPS.md](docs/OPS.md).

## Sicurezza per design

- Backend su reti Docker `internal: true`, **una per servizio** e condivisa col solo gateway: un contenitore compromesso non vede gli altri, e **solo il gateway** è esposto verso l'esterno. `nb1777-mcp` e il bot hanno anche un'uscita ciascuno, senza porte pubblicate (possono uscire, non essere raggiunti); il job dell'indice notturno gira senza rete ([SECURITY.md](SECURITY.md))
- Il gateway **non** ha accesso al Docker socket né al filesystem dell'host (container non privilegiato; l'unica eccezione è la cartella `onboarding/` in bind-mount, il canale stretto con cui lascia alle unit systemd dell'host le richieste di update e di indicizzazione), **né ai cookie Google** di NotebookLM: fra i servizi del core quel volume lo monta solo `nb1777-mcp`, quello che li usa (in sola lettura lo montano anche il container di backup, sempre acceso con la feature `backup` di default, che li cifra, e il check scadenze, che ne legge solo la data — vedi [SECURITY.md](SECURITY.md)). Vede però i **5 secret Docker a lui assegnati** — `gateway_secret`, `oauth_signing_secret`, `admin_password_bcrypt`, `archive_desc_secret` e `telegram_webapp_secret`, la chiave *derivata* dal token con cui verifica la Mini App ([docs/SECRETS.md](docs/SECRETS.md)); il token del bot, `telegram_bot_token`, lo monta solo `nb1777-bot`: un gateway compromesso li legge (e con la chiave derivata può forgiare un `initData` per la Mini App, non parlare con la voce del bot), ed è per questo che il suo perimetro è il più difeso
- Secrets sensibili (password, signing key, token) via Docker `secrets:` (file montati in sola lettura in `/run/secrets/`: con compose è un bind-mount del file dell'host, non una tmpfs): i file compose del prodotto non li passano in variabili d'ambiente (il codice le accetta, per lo sviluppo in locale); il `GATEWAY_SECRET` è redatto dagli access-log
- OAuth 2.1 con PKCE + refresh; JWT con `typ` separati (no cross-token-use); bcrypt rounds=12; il proxy lega anche il token al **proprietario** (il suo `sub` deve essere fra le email ammesse); ogni connettore è legato a un servizio solo e a un permesso solo (leggere, leggere e fare domande, o scrivere), scelti sulla pagina di consenso e fatti rispettare dal proxy a ogni chiamata; il gettone in sé non porta un'audience nel senso di RFC 8707, per scelta dichiarata in [SECURITY.md](SECURITY.md)
- Mini App e bot **owner-only fail-closed**: senza `TELEGRAM_OWNER_ID` negano tutti, non aprono
- Rate-limit per-IP sugli endpoint auth; `X-Forwarded-For` fidato solo se arriva da un indirizzo privato o dal loopback, dove sta il proxy: un client che arriva da Internet non può falsificare il suo IP
- Container non-root (UID 1000 `app`; fa eccezione il job di backup, che gira come root con tre capability: vedi SECURITY.md), `cap_drop: ALL`, `no-new-privileges`, **rootfs in sola lettura** su tutti i servizi di `compose.yaml` (`/tmp` è una tmpfs `noexec` da 64 MB), healthcheck su ogni servizio in esercizio (i job `indice-notturno` e `ingest`, che partono e finiscono, non ne hanno)
- Hardening host automatico all'install: `unattended-upgrades` + `fail2ban` (registro di sicurezza, voce `H45` in `security/findings.yml`)
- Update firmati **cosign** e verificati **fail-closed di default**; digest immutabili (`images.lock`); backup age + snapshot + **rollback automatico** ([docs/UPDATE.md](docs/UPDATE.md))
- CI con GitHub Actions **pinnate a SHA** + Dependabot su tre fronti (action, immagini base, dipendenze Python) e un controllo settimanale sulle immagini di terzi degli overlay compose; chiave di backup **fuori dalla VPS** (solo il recipient pubblico sul server)
- Gestione visuale opzionale (Portainer) **solo su loopback** + tunnel SSH — vedi [docs/OPS.md](docs/OPS.md)
- L'endpoint pubblico è HTTPS; se all'installazione l'ingresso Tailscale non parte, gli installatori ripiegano su HTTP in chiaro sulla porta 8080 di tutte le interfacce e lo dicono a schermo: è un ripiego dichiarato, da chiudere (vedi SECURITY.md)

Tutto questo è passato per una **review difensiva a tappeto** (luglio 2026): la rassegna completa dell'hardening applicato, il threat model, i flussi di dati verso terzi e i residui noti sono in [SECURITY.md](SECURITY.md).

## La cultura ingegneristica (perché questo repo è diverso)

Il codice si giudica aprendo i file; queste sono le garanzie che non si vedono a
colpo d'occhio:

- **Il ledger delle feature** ([features.yaml](features.yaml)): ogni funzione del
  prodotto è dichiarata con la sua *prova* (un tool MCP che risponde, un file che
  contiene, un comando collegato), e la CI verifica il quadro **nei due versi** —
  una feature senza prova o una prova senza feature sono un rosso.
- **La documentazione è sorvegliata da test**: la pagina della CLI fallisce la CI
  se un comando non ha sezione ed esempio; i riferimenti fra documenti passano da
  un linter; le traduzioni inglesi portano l'hash del sorgente italiano e la CI
  segnala quando l'originale si muove ([docs/en/MANIFEST.json](docs/en/MANIFEST.json)).
- **Oltre 3.300 test in sei suite**, molti dei quali *presidi strutturali* nati
  ciascuno da un incidente reale — il [CHANGELOG.md](CHANGELOG.md) racconta la
  storia di ogni guardia: che cosa ha morso, e come è diventata un test.
- **Release firmate e update che sa tornare indietro**: bundle cosign fail-closed,
  immagini per digest, snapshot pre-update n/n-1, health-gate e rollback
  automatico ([docs/UPDATE.md](docs/UPDATE.md)).
- **Sicurezza azionabile**: scan Trivy settimanale filtrato su ciò che ha un fix,
  e un workflow mensile che conta le vulnerabilità che hanno già una correzione e
  apre una issue quando c'è da agire — la pagina Security dice ciò su cui si può agire, non il rumore.
- **La disciplina di memoria 1777** ([docs/MEMORIA-1777.md](docs/MEMORIA-1777.md)):
  il prodotto spedisce le regole con cui un assistente giudica i propri ricordi,
  versionate e servite da un tool — con i fatti dell'utente fuori dal repo, per
  costruzione.

## Documentazione

| Doc | Cosa trovi |
|---|---|
| [PRIMI-15-MINUTI.md](docs/PRIMI-15-MINUTI.md) | Provarlo in locale senza VPS: i passi misurati, cosa vedi e cosa in locale non c'è |
| [INSTALL.md](docs/INSTALL.md) | Installazione passo-passo + post-install (connector, NotebookLM) |
| [INGRESS.md](docs/INGRESS.md) | HTTPS pubblico: Tailscale Funnel / Caddy / Cloudflare |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | Flussi, contratti, security model |
| [PLUGINS.md](docs/PLUGINS.md) | Aggiungere un tuo MCP o bot |
| [THREAT-MODEL.md](docs/THREAT-MODEL.md) | Il modello delle minacce: da chi ci si difende (A2), che cosa si difende, che cosa NON si protegge |
| [SECRETS.md](docs/SECRETS.md) | Gestione, rotation e backup dei secret |
| [OPS.md](docs/OPS.md) | Hardening + profili opzionali (Portainer, backup) |
| [UPDATE.md](docs/UPDATE.md) | Aggiornamenti: `vps1777 update`, pulsante admin, rollback |
| [ARCHIVE.md](docs/ARCHIVE.md) | Archivio di ricerca: pagina `/admin/archive`, formati, il bundle di Recupero Sessioni (`recupero/`, tabelle `sessioni`/`archi`/`memorie`), i 19 tool MCP, sessioni e stirpi, ingest via NotebookLM |
| [RICERCA-IBRIDA.md](docs/RICERCA-IBRIDA.md) | Ricerca ibrida per senso: il modello, l'indice vettoriale, il suo costruttore, l'aggiornamento incrementale |
| [NB1777.md](docs/NB1777.md) | NotebookLM: i 55 tool MCP, lo studio, l'auth, il bot Telegram, il canonico della memoria |
| [MEMORIA-1777.md](docs/MEMORIA-1777.md) | La disciplina di memoria 1777: canonico nel prodotto (neutro), strati locali `fatti`/`errata`, `vps1777 memoria` |
| [CLI.md](docs/CLI.md) | La CLI `vps1777`: tutti i comandi con esempi (allineata al codice da un test) |
| [GLOSSARIO.md](docs/GLOSSARIO.md) | Le parole di vps1777 in due righe l'una: container, release, tool MCP, canonico… |
| [MINIAPP.md](docs/MINIAPP.md) | Mini App Telegram: la plancia mobile — auth initData, endpoint, sicurezza |
| [BACKUP-RESTORE.md](docs/BACKUP-RESTORE.md) | Backup/restore volumi age-encrypted, due livelli |
| [COLLAUDO-VERGINE.md](docs/COLLAUDO-VERGINE.md) | Il test definitivo su VPS formattata: install, verifiche mirate per cura, quadratura |
| [ONBOARDING.md](docs/ONBOARDING.md) | Setup post-deploy dal pannello web |
| [TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | Quando qualcosa va storto |

> In inglese ([docs/en/](docs/en/)): ARCHITECTURE, INSTALL, UPDATE, BACKUP-RESTORE, CLI, MEMORIA-1777, ARCHIVE, RICERCA-IBRIDA, PRIMI-15-MINUTI, THREAT-MODEL, INGRESS, PLUGINS, SECRETS, OPS, NB1777, MINIAPP, ONBOARDING, TROUBLESHOOTING — freschezza garantita da `tools/tests/test_traduzioni_fresche.py`.

## Sviluppo locale

```bash
docker compose -f compose.yaml -f compose.build.yaml -f compose.dev.yaml up --watch
```

Hot-reload via Compose Watch. `compose.yaml` referenzia solo immagini
pubblicate (pull): il build locale esiste solo con l'overlay
`compose.build.yaml` (dev/CI, mai in produzione). Linee guida in [CONTRIBUTING.it.md](CONTRIBUTING.it.md);
patti della comunità in [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

## Stato

Pre-1.0: il cuore è funzionante e **validato end-to-end su VPS reale** —
installazione → Docker + Tailscale Funnel HTTPS → reboot-survival → connector OAuth+MCP
agganciato da claude.ai. Che cosa regge questa frase, con le date: i collaudi su macchina
vergine (Debian 12 il 27/08/2026, in [docs/COLLAUDO-VERGINE.md](docs/COLLAUDO-VERGINE.md); Debian 13
il 23/11/2026 e il 20/12/2026, referti in [docs/collaudi/](docs/collaudi/)) sono fatti **dalla riga di comando**; l'installatore grafico
cross-OS, **Windows nativo** compreso, è stato provato fino in fondo a giugno 2026, sulla
versione di allora e senza un referto: è una prova da rifare. Le novità sono tracciate nel
[CHANGELOG.md](CHANGELOG.md).

## License

[MIT](LICENSE) © neo1777

---

*vps1777 è la seconda generazione dello stack 1777: dopo aver imparato che bash +
python + sudo + service-user intrecciati esplodono in modo non riproducibile, qui
è Docker a tenere tutto pulito e immutabile. Costruito da [neo1777](https://github.com/neo1777).*
