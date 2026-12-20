# Plugin — vps1777

Come aggiungere il **tuo** MCP o bot allo stack senza toccare il core.

## Caso 1 — Aggiungere un MCP server

### Step 1: scaffold

```bash
cp -r plugins/example-mcp plugins/mio-mcp
cd plugins/mio-mcp
```

Apri `app/__main__.py`, modifica i tool. Lo scheletro è FastMCP streamable-http; legge
`PLUGIN_HOST` e `PLUGIN_PORT` (default `0.0.0.0:8010`).

### Step 2: compose

Rinomina `compose.example-mcp.yaml` (già copiato) in `plugins/mio-mcp/compose.mio-mcp.yaml` e
cambia nome del servizio, `context`, `image` e porta. Tieni i tetti e il blocco `logging`: senza,
il servizio scrive log fino a riempire il disco.

```yaml
services:
  mio-mcp:
    build:
      context: ./plugins/mio-mcp
    image: vps1777/mio-mcp:${VPS1777_TAG:-dev}
    init: true
    environment:
      PLUGIN_HOST: 0.0.0.0
      PLUGIN_PORT: 8010            # scegli una porta libera ≥ 8010
      FASTMCP_STATELESS_HTTP: "true"
    networks: [backend]
    expose: ["8010"]
    restart: unless-stopped
    cap_drop: [ALL]
    security_opt:
      - no-new-privileges:true
    pids_limit: 128
    cpus: 0.5
    mem_limit: 256m
    logging:
      driver: json-file
      options: { max-size: "10m", max-file: "5" }
    healthcheck:
      test: ["CMD", "python", "-c", "import socket,sys; s=socket.create_connection(('127.0.0.1',8010),timeout=3); s.close()"]
      interval: 30s
      timeout: 5s
      retries: 3
```

Il check è TCP perché lo scheletro non ha una rotta `/health`: dice solo che la porta è aperta.
Se aggiungi una rotta di salute (in FastMCP, con `@mcp.custom_route("/health", methods=["GET"])`,
come fanno `archive-mcp` e `nb1777-mcp`), puoi passare a un check HTTP che provi anche l'app.

### Step 3: registra al gateway

Edita `.env`:

```dotenv
GATEWAY_UPSTREAMS=archive=archive-mcp:8002,nb1777=nb1777-mcp:8003,mio-mcp=mio-mcp:8010
```

> ⚠️ **Registrarlo qui lo mette nel collaudo dell'update.** L'health-gate di
> `vps1777 update` chiama `/health?deep=1` del gateway, che sonda via TCP **ogni** voce di
> `GATEWAY_UPSTREAMS`: se il plugin è fermo risponde 503, e l'update torna indietro con un
> rollback. La CLI non conosce i file dei plugin, quindi né `update` né `rollback` lo
> avviano, e `tools/restore.sh` (`down --remove-orphans`) lo rimuove: dopo un restore
> rilancia il comando dello Step 4, oppure togli la voce da `GATEWAY_UPSTREAMS` prima
> dell'update.

> **Onestà sulla fiducia.** Un plugin sulla rete `backend` gode di **fiducia piena**
> verso ciò che sta su quella rete: il gateway e, se il suo profilo è acceso, Portainer
> (dietro il suo login). Dalla 0.98.54 archivio, notebook e OCR non ci sono più: ognuno ha
> una rete sua col solo gateway (`H117`). Il gateway considera interno ogni indirizzo privato,
> quindi da `backend` un plugin raggiunge le sue rotte interne (ognuna dietro il suo segreto)
> e `/health?deep`. Se il tuo plugin deve **uscire** su Internet, mettilo sulla rete `egress`,
> che è quella dei plugin (i servizi di serie hanno ciascuno un'uscita propria), non su `ingress`. E se non deve uscire affatto, lascialo su
> `backend` (internal) e basta — non potrà esfiltrare nulla.

### Step 4: avvia

Usa gli stessi file dell'installazione più il tuo: `compose.yaml`, `compose.<il tuo
INGRESS_PROFILE>.yaml` e gli overlay delle feature accese, con i loro `--profile` (è la
lista che costruisce `vps1777`, in `compose_cmd`). Con l'ingresso di default (Tailscale) e il
backup acceso:

```bash
docker compose \
  -f compose.yaml \
  -f compose.ingress.tailscale.yaml \
  -f compose.ops.backup.yaml \
  -f plugins/mio-mcp/compose.mio-mcp.yaml \
  --profile ingress.tailscale --profile ops.backup \
  up -d --build
```

Con Caddy o Cloudflare sostituisci file e profilo dell'ingresso: l'overlay di un ingresso
diverso dal tuo ridefinisce porte e reti del gateway e lo ricrea con la configurazione
sbagliata.

`--build` qui builda **solo il tuo plugin** (l'unico servizio con `build:`):
il core è pull-only, le immagini vps1777 arrivano da GHCR e non si buildano
mai sulla VPS — vedi [UPDATE.md](UPDATE.md).

Il tuo MCP risponde a: `<PUBLIC_BASE>/<SECRET>/mio-mcp/mcp`.

Aggiungilo come connector su claude.ai.

> **`internal/` è un prefisso riservato — e ti serve.** Il reverse proxy inoltra
> al tuo servizio qualunque sotto-path (`/<SECRET>/mio-mcp/<qualsiasi-cosa>`),
> **tranne** quelli che iniziano per `internal/`: quelli li rifiuta con 404
> **prima** del controllo del secret e del token. Vuol dire che un endpoint
> `/internal/...` del tuo plugin **non è raggiungibile da Internet**, mai: è il
> canale privato fra il tuo servizio e il gateway, sulla rete che condividete. È la stessa
> strada, sulla rete propria di nb1777, con cui il gateway installa il profilo NotebookLM
> senza montarne i cookie
> (vedi [ARCHITECTURE.md](ARCHITECTURE.md)). Corollario da ricordare: **ogni
> altro path del tuo servizio è esposto** (dietro secret + OAuth) — se hai
> un'operazione che non deve uscire, mettila sotto `internal/`.

## Caso 2 — Aggiungere un bot Telegram

Stesso pattern, ma il bot **non espone porte** (è long-poll outbound).

```bash
cp -r plugins/example-bot plugins/mio-bot
# edita app/__main__.py
# crea plugins/mio-bot/compose.mio-bot.yaml senza `expose:` né `networks: ingress`
```

Il bot deve però **uscire** verso `api.telegram.org`, e la rete `backend` è `internal: true`: da lì
non si esce. Mettilo anche sulla rete `egress`, come fa già
`plugins/example-bot/compose.example-bot.yaml` (`networks: [backend, egress]`). Con il solo
`backend` il container parte ma il long-poll non raggiunge mai Telegram.

Token in `secrets/mio-bot-token.txt`, montato come `secrets: [mio_bot_token]` nel compose plugin.

Dall'esempio tieni anche due cose. `OWNER_ID` (nel `.env`: `EXAMPLE_BOT_OWNER_ID`, da rinominare):
il bot risponde solo a quell'id Telegram, e con 0 o vuoto non risponde a nessuno. E
l'`healthcheck`: il bot tocca un file ogni 30 secondi (`/tmp/example-bot.heartbeat`, o
`BOT_HEARTBEAT_FILE`) e il compose ne guarda l'età; se cambi il nome del file, cambialo in tutti
e due i posti.

## Auto-discovery (futuro)

È un piano, non implementato: auto-registrare i container con label `vps1777.role=mcp` senza dover editare `GATEWAY_UPSTREAMS`. Oggi la label che le compose d'esempio mettono non la legge nessuno, e la registrazione resta quella manuale dello Step 3.

## Plugin community

Pubblica il tuo plugin nel TUO repo. Apri una PR a questo file per linkarlo qui sotto:

| Plugin | Autore | Descrizione |
|---|---|---|
| _aggiungi il tuo_ | | |
