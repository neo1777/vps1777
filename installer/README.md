# vps1777 installer — UI locale

Installer grafico che gira **sul tuo PC**: compili un form, verifichi la
connessione, clicchi **Installa**, segui l'avanzamento live e a fine
installazione vedi tutti i dati per collegarti.

## Avvio

| Sistema | Come |
|---|---|
| Windows | doppio-click su `launch.bat` |
| Linux / Mac | doppio-click su `launch.sh` (o `bash installer/launch.sh`) |
| WSL | `bash installer/launch.sh` |

Si apre il browser sulla pagina locale. Se non si apre da solo, apri
`http://127.0.0.1:8777`. La pagina chiede il **codice** di otto caratteri che trovi nel
terminale: su un PC con più utenti `127.0.0.1` è di tutti, e senza codice la pagina non fa
niente. Vale una volta; se apri un'altra pagina, nel terminale ne compare uno nuovo.
Il doppio clic non ha aperto un terminale? Aprine uno nella cartella del progetto e lancia
`bash installer/launch.sh`: l'installatore di prima si chiude da solo.

## Cosa serve sul PC

- **python3** — Windows: da [python.org](https://python.org) (spunta "Add to PATH"); Linux/Mac: già presente
- **paramiko** — libreria SSH Python; i launcher la installano da soli se manca

**Niente altro**: nessun bash, nessun sshpass, nessun WSL. Funziona su
**Windows / Mac / Linux nativo**.

## Come funziona

```
Browser (UI form)  ──HTTP 127.0.0.1──►  installer.py + engine.py  ──SSH (paramiko)──►  VPS
   semafori live          /api/check    (test connessione)
   pulsante Installa      /api/deploy   (engine esegue gli step via SSH, streaming)
   schermata finale       parse RESULT_* dall'output
```

Il browser non può fare SSH (sandbox): il mini-server locale fa da ponte.
L'**engine Python** (`engine.py`, basato su paramiko) si connette alla VPS,
carica il repo via SFTP ed esegue gli step (prepara Docker + hardening, genera
secret, **pull delle immagini dell'ultima release** + avvio, **installa
Tailscale sull'host** + Funnel, installa il **canale di aggiornamento** — CLI
`vps1777` + unit systemd —, reboot test) **direttamente via SSH**. La pagina vive
su `127.0.0.1`: non c'è un server nostro in mezzo. Dove vanno i dati che scrivi è
detto sotto, in «Sicurezza».

> **Cross-OS vero**: la VPS è Linux e riceve comandi shell standard; il PC
> esegue solo Python (paramiko + urllib + stdlib). Per questo gira anche su
> **Windows nativo**, dove non esistono bash/sshpass.

> **Il deploy sopravvive al refresh**: l'installazione gira in un thread sul
> mini-server locale; se aggiorni o chiudi la pagina e riapri `127.0.0.1:8777` (se chiede un codice, è nel terminale),
> la console si riaggancia e l'install prosegue.

## Flusso UI

1. **La tua VPS** — IP, utente, password → *Verifica connessione* (semaforo verde)
2. **Admin** — email (la password è generata e mostrata alla fine)
3. **Ingress** — Tailscale (**auth-key** semplice *oppure* OAuth client; vedi checklist prerequisiti) / Caddy (dominio) / Cloudflared (token + hostname pubblico del tunnel, quello configurato sul dashboard Cloudflare)
4. **Bot Telegram** — opzionale (semaforo verde solo dopo "Verifica bot" reale)
5. Quando i semafori sono verdi, **Installa** si attiva → avanzamento live →
   schermata con URL, password admin, URL connector claude.ai. L'URL è quello pubblico
   in https: l'indirizzo `*.ts.net` con Tailscale (se il Funnel parte), il dominio con
   Caddy, l'hostname del tunnel con Cloudflare. Con Cloudflare senza hostname resta
   `http://<IP>:8080`, che da fuori non si raggiunge: la schermata lo dice. Se il backup è attivo
   (lo è di default), la **chiave privata age** che lo cifra sta sul tuo PC in
   `~/.config/vps1777/age-key.txt` (l'installer la crea lì se manca): lo dice la
   console, non la schermata finale. Salvala, senza non si ripristinano i backup.

## Quale versione installa

L'engine installa l'**ultima release** pubblicata: pull delle immagini firmate
da GHCR, **nessuna build sulla VPS** (vincolo 4GB). Scrive `VPS1777_TAG` e
`VPS1777_IMAGE_BASE` nel `.env` e installa il canale di aggiornamento
(`vps1777 update` / pulsante admin) — vedi [docs/UPDATE.md](../docs/UPDATE.md).

Variabili d'ambiente avanzate (per chi lancia `installer.py` a mano):

- `VPS1777_INSTALL_VERSION=X.Y.Z-rc.1` — installa una versione specifica (es. una rc)
- `VPS1777_DEV_BUILD=1` — escape hatch: build locale con `compose.build.yaml` (solo sviluppo)
- `VPS1777_RELEASE_CHANNEL=prerelease` — installa l'ultima prerelease (solo per le prove)
- `VPS1777_INSTALLER_PORT=8778` — un'altra porta per la pagina locale, se la 8777 è occupata
- `VPS1777_INSTALLER_CMD_TIMEOUT_S=7200` — tetto, in secondi, per ogni comando lanciato sulla
  VPS: scaduto, l'installer smette di aspettarlo e lo dice (sulla VPS il comando può essere
  ancora vivo: guardalo prima di rilanciare)

Se nessuna release esiste ancora, l'engine ripiega da solo sulla build locale.

## Dopo l'installazione

- Su [claude.ai](https://claude.ai) → Settings → Connectors → **Add custom connector**, incolla
  gli URL connector (devono essere **HTTPS** — il Funnel li serve così) e fai
  login con email + password admin.
- **`archive` espone 19 tool** (ricerca, precedenti, il delta fra due fotografie, lettura delle conversazioni e di più messaggi insieme, schede di sessione e stirpi — elenco in [docs/ARCHIVE.md](../docs/ARCHIVE.md)); **`nb1777` ne espone 55** — aggiungi entrambi i connector se li vuoi tutti. *(Sono i `@mcp.tool()` dei due `server.py`, e `tools/fatti-nei-doc.py` li riconta a ogni PR: qui c'è stato scritto 2 e 35, poi 38, numeri di versioni precedenti.)*
- I connector **persistono** ai restart del gateway (registrazioni DCR salvate su disco): li aggiungi una volta sola.

## Sicurezza

- La pagina ascolta solo su `127.0.0.1` e risponde solo a se stessa: controlla le
  intestazioni `Host` e `Origin`, così un altro sito aperto nel browser non può avviare
  o chiudere un'installazione né leggere il risultato.
- **Dove va ciascun dato** (non «resta sul PC»: l'installer li usa, e per usarli li manda
  a chi serve):
  - password SSH, email admin, token e chiavi → alla **tua VPS**, via SSH;
  - Client ID e Client Secret dell'OAuth client Tailscale → a `api.tailscale.com`, dal PC,
    per creare la auth-key (sulla VPS arriva solo quella);
  - token del bot Telegram → a `api.telegram.org`, dal PC, quando premi «verifica»;
  - nient'altro: nessun server del progetto riceve qualcosa.
- Rilanciato su una macchina già installata, l'installatore **tiene la password admin** che c'è
  (come `deploy.sh`) e la schermata finale lo dice; per cambiarla, sulla VPS:
  `./tools/rotate-secret.sh admin_password`.
- La password admin e il segreto del gateway compaiono nella pagina a installazione
  finita e restano nella memoria dell'installer finché non lo chiudi: chiudilo (Ctrl+C)
  quando li hai salvati.
- Per uso condiviso/non fidato, preferisci il flusso CLI (`./deploy.sh`).
