> English translation of [docs/PLUGINS.md](../PLUGINS.md). The Italian page is the source.

# Plugin — vps1777

How to add **your own** MCP or bot to the stack without touching the core.

## Case 1 — Adding an MCP server

### Step 1: scaffold

```bash
cp -r plugins/example-mcp plugins/mio-mcp
cd plugins/mio-mcp
```

Open `app/__main__.py` and edit the tools. The skeleton is FastMCP streamable-http; it reads
`PLUGIN_HOST` and `PLUGIN_PORT` (default `0.0.0.0:8010`).

### Step 2: compose

Rename `compose.example-mcp.yaml` (already copied) to `plugins/mio-mcp/compose.mio-mcp.yaml` and
change the service name, `context`, `image` and port. Keep the limits and the `logging` block: without them,
the service writes logs until the disk is full.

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

The check is TCP because the skeleton has no `/health` route: it only tells you that the port is open.
If you add a health route (in FastMCP, with `@mcp.custom_route("/health", methods=["GET"])`,
as `archive-mcp` and `nb1777-mcp` do), you can switch to an HTTP check that also probes the app.

### Step 3: register with the gateway

Edit `.env`:

```dotenv
GATEWAY_UPSTREAMS=archive=archive-mcp:8002,nb1777=nb1777-mcp:8003,mio-mcp=mio-mcp:8010
```

> ⚠️ **Registering it here puts it in the update's acceptance test.** The health-gate of
> `vps1777 update` calls the gateway's `/health?deep=1`, which probes via TCP **every** entry in
> `GATEWAY_UPSTREAMS`: if the plugin is stopped it answers 503, and the update goes back with a
> rollback. The CLI does not know the plugin files, so neither `update` nor `rollback` starts
> it, and `tools/restore.sh` (`down --remove-orphans`) removes it: after a restore
> re-run the command from Step 4, or remove the entry from `GATEWAY_UPSTREAMS` before the
> update.

> **Honesty about trust.** A plugin on the `backend` network enjoys **full trust**
> toward what sits on that network: the gateway and, if its profile is on, Portainer
> (behind its login). Since 0.98.54 the archive, the notebooks and the OCR are no longer there:
> each has a network of its own, shared only with the gateway (`H117`). The gateway treats
> every private address as internal, so from `backend` a plugin reaches its internal routes
> (each behind its own secret) and `/health?deep`. If your plugin needs to **reach out** to the
> Internet, put it on the `egress` network, which is the plugins' one (the stock services each
> have an outbound network of their own), not on `ingress`. And if it does not need to reach out at all, leave it on
> `backend` (internal) and that's it — it won't be able to exfiltrate anything.

### Step 4: start

Use the same files as the installation plus your own: `compose.yaml`, `compose.<your
INGRESS_PROFILE>.yaml` and the overlays of the enabled features, with their `--profile` (this is the
list that `vps1777` builds, in `compose_cmd`). With the default ingress (Tailscale) and
backup enabled:

```bash
docker compose \
  -f compose.yaml \
  -f compose.ingress.tailscale.yaml \
  -f compose.ops.backup.yaml \
  -f plugins/mio-mcp/compose.mio-mcp.yaml \
  --profile ingress.tailscale --profile ops.backup \
  up -d --build
```

With Caddy or Cloudflare, replace the ingress file and profile: the overlay of an ingress
different from yours redefines the gateway's ports and networks and recreates it with the
wrong configuration.

Here `--build` builds **only your plugin** (the only service with `build:`):
the core is pull-only, the vps1777 images come from GHCR and are never built
on the VPS — see [UPDATE.md](UPDATE.md).

Your MCP answers at: `<PUBLIC_BASE>/<SECRET>/mio-mcp/mcp`.

Add it as a connector on claude.ai.

> **`internal/` is a reserved prefix — and you need it.** The reverse proxy forwards
> any sub-path to your service (`/<SECRET>/mio-mcp/<anything>`),
> **except** those starting with `internal/`: it rejects those with a 404
> **before** the secret and token check. This means that an `/internal/...` endpoint
> of your plugin is **not reachable from the Internet**, ever: it is the private
> channel between your service and the gateway, on the network you share. It is the same
> road, on nb1777's own network, by which the gateway installs the NotebookLM profile
> without mounting its cookies
> (see [ARCHITECTURE.md](ARCHITECTURE.md)). A corollary to remember: **every
> other path of your service is exposed** (behind secret + OAuth) — if you have
> an operation that must not get out, put it under `internal/`.

## Case 2 — Adding a Telegram bot

Same pattern, but the bot **exposes no ports** (it is outbound long-poll).

```bash
cp -r plugins/example-bot plugins/mio-bot
# edita app/__main__.py
# crea plugins/mio-bot/compose.mio-bot.yaml senza `expose:` né `networks: ingress`
```

The bot must however **reach out** to `api.telegram.org`, and the `backend` network is `internal: true`: from there
there is no way out. Put it on the `egress` network too, as
`plugins/example-bot/compose.example-bot.yaml` already does (`networks: [backend, egress]`). With only
`backend` the container starts but the long-poll never reaches Telegram.

Token in `secrets/mio-bot-token.txt`, mounted as `secrets: [mio_bot_token]` in the plugin compose.

Keep two more things from the example. `OWNER_ID` (in `.env`: `EXAMPLE_BOT_OWNER_ID`, to be renamed):
the bot answers only to that Telegram id, and with 0 or empty it answers no one. And
the `healthcheck`: the bot touches a file every 30 seconds (`/tmp/example-bot.heartbeat`, or
`BOT_HEARTBEAT_FILE`) and the compose checks its age; if you change the file name, change it in both
places.

## Auto-discovery (future)

It is a plan, not implemented: auto-registering containers with the label `vps1777.role=mcp` without having to edit `GATEWAY_UPSTREAMS`. Today nobody reads the label that the example composes set, and registration remains the manual one from Step 3.

## Community plugins

Publish your plugin in YOUR repo. Open a PR on this file to link it below:

| Plugin | Author | Description |
|---|---|---|
| _add yours_ | | |
