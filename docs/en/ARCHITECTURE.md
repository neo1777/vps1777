# Architecture — vps1777

> English translation of [`docs/ARCHITECTURE.md`](../ARCHITECTURE.md). Translations are freshness-checked in CI against the Italian source (see [`MANIFEST.json`](MANIFEST.json)): if this note is red in CI, the Italian moved first.

## Three hearts

```
┌────────── INGRESS (1 a scelta) ──────────┐
│  Tailscale Funnel | Caddy | Cloudflared  │
└─────────────────┬────────────────────────┘
                  ▼  (HTTPS pubblico → :8080 nel container)
┌──────────────── GATEWAY (core stabile) ──────────────┐
│  - OAuth 2.1 + DCR + PKCE                            │
│  - /admin/*: login, logout, setup, secrets, nlm,     │
│              audit, archive, salute, update,         │
│              connettori, temi                        │
│  - /scarica/<nome>, /carica/<gettone> (link firmati) │
│  - /app/* (Mini App Telegram)                        │
│  - Reverse proxy: /<SECRET>/<name>/<path>            │
│  - Plugin registry: legge GATEWAY_UPSTREAMS da env   │
└─────────────────┬────────────────────────────────────┘
                  ▼  (una rete interna per servizio, internal: true; i plugin su backend)
┌─ archive-mcp ─┬─ nb1777-mcp ──┬─ nb1777-bot ──┬─ ocr ────────┬─ PLUGIN ──┐
│ FTS5 multi-DB │ nlm (CLI)     │ Telegram poll │ images →     │ your MCP  │
│ + vectors     │ no browser    │ no port       │ text         │ or bot    │
│ :8002 /mcp    │ :8003 /mcp    │               │ :8004 /ocr   │ :8010…    │
└───────────────┴───────────────┴───────────────┴──────────────┴───────────┘
  on-demand or timer jobs (from the host, compose run):
  ingest (queue of /admin/archive → db/, interna-ocr network, 2g) · indice-notturno (vectors, no network)
```

## Network

| Network | Driver | `internal` | Connected services |
|---|---|---|---|
| `interna-archivio` | bridge | ✅ true | the gateway and `archive-mcp` (H117) |
| `interna-notebook` | bridge | ✅ true | the gateway and `nb1777-mcp` (H117) |
| `interna-ocr` | bridge | ✅ true | the gateway, `ingest` and `ocr`: those two call the OCR (H117) |
| `interna-bot` | bridge | ✅ true | the gateway and the bot (H117) |
| `backend` | bridge | ✅ true | the gateway and the plugins (`GATEWAY_UPSTREAMS`); up to 0.98.70 Portainer too; since 20/12/2026 no `compose.yaml` service other than the gateway |
| `ingress` | bridge | ❌ false | **only** the ingress proxy (caddy/cloudflared) and, with its profile, the gateway |
| `uscita-notebook` | bridge | ❌ false | among the services, `nb1777-mcp` and no other: it goes out to NotebookLM, **outside** of `ingress` |
| `uscita-bot` | bridge | ❌ false | only the bot, which goes out to Telegram, **outside** of `ingress` |
| `egress` | bridge | ❌ false | the plugins that need to go out to the Internet; no `compose.yaml` service |
| `gestione` | bridge without masquerade | ❌ false | only Portainer (`ops.portainer` profile, since 0.98.46; its only network since 0.98.71): it publishes 9443 on the loopback, with no way out to the Internet |
| `funnel` | bridge without masquerade | ❌ false | only with the Tailscale profile: the gateway. Ingress yes, no outbound connections; external names still resolve (H50) |

In `compose.yaml` the gateway sits **only** on the internal networks (H50): declaring `ingress` for it
gave it a NAT exit towards any host, measured live on 26/07. The ingress network is given
back by the overlay of the chosen profile (`compose.ingress.caddy.yaml`,
`compose.ingress.cloudflared.yaml`); with the Tailscale profile the gateway publishes a
port on the host's loopback and sits on the `funnel` network, which accepts incoming
connections and lets nothing out.

The `backup` container (`ops.backup` profile) sits on no network (`network_mode: none`): it reads
the mounted volumes and writes to `backups/` (H82).

The networks have distinct roles (H25, H117):
- **The internal networks** are `internal: true` → world-isolated: whoever lives only there (`archive-mcp`, the OCR) cannot exfiltrate anything. **One per service**, shared with the gateway alone (and, for the OCR, with `ingest`, which calls it): a compromised container does not see the other services (H117). Until 20/12/2026 they all sat on `backend`, and a compromised service could see the others.
- **`ingress`** hosts **only** the proxy that publishes the gateway and, with the caddy or cloudflared profile, the gateway itself. Nothing else.
- **The exits** (`uscita-notebook`, `uscita-bot`) give the Internet to the services that need it (`nb1777-mcp` → NotebookLM, the bot → Telegram), **separating** them from the ingress network and **from each other**: they used to share `egress`, and the bot could have reached nb1777 from there. They are bridges with no published ports → they allow egress (NAT), not ingress from the network. The host, however, reaches the containers on every bridge, `internal` ones included (measured on 27/12/2026): these networks separate the services from each other and from the Internet, not from someone who already has a user on the machine.
- **`backend` and `egress`** remain for the plugins, which the gateway reaches on `backend`.

## Persistent volumes

| Volume | Container path | Contents |
|---|---|---|
| `gateway-data` | `/var/lib/gateway` | `audit.jsonl` (the audit log), the registered OAuth clients (`oauth_clients.json`), the revocation lists for tokens and admin sessions (`oauth_revoked.json`, `admin_revoked.json`), the notification queue (`notifiche.json`): losing the volume wipes the registered connectors and the revocations |
| `archive-data` | `/var/lib/archive` | `data/` (sources) + `db/` (SQLite FTS5: the messages and, from Session Recovery bundles, the `sessioni`/`archi`/`memorie` tables — see [ARCHIVE.md](ARCHIVE.md)) + `models/` and the `<db>.vec.db` indexes of search by meaning ([RICERCA-IBRIDA.md](RICERCA-IBRIDA.md)). Written by the `ingest` job (the indexed DBs, since 0.84: the gateway hands it the files in `coda/`), by the gateway (drop-in `.db`s, which it puts straight into `db/`, deletions, and the `description`/`ruolo` cards forwarded by archive-mcp, and the topic marks, in the volume under `temi/`, from the `/admin/temi` page) and by the `indice-notturno` job (the indexes, and the topic map in `temi/`); `archive-mcp` mounts it read-only |
| `nlm-auth` | `/var/lib/nlm` | NotebookLM profile `profiles/default/` + `AUTH_PENDING.flag` |
| `nlm-artifacts` | `/var/lib/nlm-artifacts` | the Studio artifacts downloaded by nb1777-mcp and the in-transit files of `archive-ingest` and of the `/carica` upload links. No secrets |
| `gateway-uploads` | `/var/lib/uploads` | the gateway's upload spool (`TMPDIR`): on disk and not in the `/tmp` tmpfs, which a 2.6 GB bundle used to fill |
| Tailscale (host) | `/var/lib/tailscale` on the **host** | node state (not in a container; see INGRESS.md) |
| `caddy-data`, `caddy-config` (if Caddy) | `/data`, `/config` | ACME certificates and Caddy's configuration |
| `portainer-data` (opt-in profile) | `/data` | Portainer's state |

Cloudflared has no volumes: the tunnel token is the `cloudflared_token` secret.

## Secrets

See [SECRETS.md](SECRETS.md). All file-mounted at `/run/secrets/<name>`: with Docker
Compose (not Swarm) a `file:` secret is a read-only bind-mount of the file on the host,
not a tmpfs. No env vars for anything sensitive. Each service sees only its own: the
gateway has five (`gateway_secret`, `oauth_signing_secret`, `admin_password_bcrypt`,
`telegram_webapp_secret`, `archive_desc_secret`), and the Telegram bot token is mounted
only by `nb1777-bot`.

## Contracts between services

| Caller → Callee | Protocol | Path |
|---|---|---|
| Internet → gateway | HTTPS (ingress) | `/<SECRET>/<name>/mcp` |
| gateway → MCP servers | HTTP on the service's internal network (`interna-archivio`, `interna-notebook`; the plugins on `backend`) | `http://<service>:<port>/mcp` |
| gateway → nb1777-mcp (nlm profile, Studio artifacts, signed links) | internal HTTP + shared secret | `/internal/nlm/{status,profile,artifacts,artifact,link,carica}` |
| bot → gateway → nb1777-mcp (profile status, notifications #30, ack) | internal HTTP + shared secret; the bot sits on the gateway-only network, and the gateway forwards three fixed paths (H117) | `/internal/nb1777/{nlm/status,notifications,canonico/ack}` → `/internal/{nlm/status,notifications,canonico/ack}` |
| bot → gateway (notices of newly authorized OAuth connectors, 0.93.0) | internal HTTP + the same secret | the gateway's `/internal/notifications`: the gateway queues, the bot fetches and sends; the gateway never talks to Telegram |
| bot → gateway (confirmation to enter the panel) | internal HTTP + the same secret, 8 s long wait | `/internal/conferme`: the bot knows there is a request, not the number, and cannot approve it |
| archive-mcp → gateway (DB card: `set_description`, `set_ruolo`) | internal HTTP + shared secret | `/internal/archive/{description,ruolo}` — archive-mcp's only writes, since it has the volume read-only |
| ingest (job, since 0.84; before that the gateway) → ocr (images to index) | internal HTTP, bytes→text | `http://ocr:8004/ocr` (env `OCR_URL`; neither the gateway nor the job runs processes — guarded by `test_gateway_non_tocca_docker`) |
| Telegram cloud → bot | long-poll outbound HTTPS | `api.telegram.org` |
| claude.ai → gateway | OAuth 2.1 + MCP streamable-http | `/<SECRET>/<name>/mcp` |

## Plugin pattern

See [PLUGINS.md](PLUGINS.md). In short:

1. Create `plugins/<nome>/` with `Dockerfile` + `compose.<nome>.yaml`
2. Expose an MCP endpoint on an internal port (e.g. `8010` — 8002/8003/8004 belong to the base services)
3. Add to `.env`: `GATEWAY_UPSTREAMS=archive=archive-mcp:8002,nb1777=nb1777-mcp:8003,<nome>=<container>:8010`
4. Start the plugin and recreate the gateway with the stack's same `-f`/`--profile` flags plus the plugin's `compose.<nome>.yaml` ([PLUGINS.md](PLUGINS.md), Step 4): `restart` does not re-read `.env`, and the new `GATEWAY_UPSTREAMS` would not get in; an `up -d gateway` with `compose.yaml` alone strips the gateway of its ingress
5. Your plugin's URL: `<PUBLIC_BASE>/<SECRET>/<nome>/mcp`

The upstream **does not have to be MCP**: the proxy forwards any HTTP method and path
(`/<SECRET>/<name>/<path>`), with query and body intact and the response streamed, behind the
same secret and the same OAuth. `services/gateway/tests_runtime/test_proxy_upstream_generico.py`
proves it with an echo upstream (since 10/10/2026): without a Bearer, or with a subject that is
not allowed, the upstream sees nothing; the Bearer stops at the gateway; `internal/` stays
closed. In production, today, the upstreams are the two MCP servers.

## Update channel

The update engine lives **on the host**, not in the containers: the CLI
`/usr/local/bin/vps1777` (installed by `deploy.sh`, in the repo root) is the only
place that touches images and stack. The gateway stays **unprivileged**: the
*Aggiorna* (Update) button in the admin panel only writes an **intent file** into `onboarding/`
(validated: schema, semver, TTL, anti-replay nonce); a systemd **path unit**
(`vps1777-update.path` → `vps1777-update.service`) sees it and launches the same
`vps1777 update`. A daily timer (`vps1777-check-update.timer`) performs the
release check + Telegram notification to the owner. A second daily timer
(`vps1777-auto-update.timer`) installs the latest release by itself, but only once it
has been published for at least 48 hours (`vps1777 update --yes --eta-minima 48`, from `vps1777-auto-update.service`): a
bad release has two days to be withdrawn before it arrives. A third
(`vps1777-secrets-check.timer`) checks the secrets' expiry dates.

The same design applies to archive indexing (since 0.84): the *Archive* page queues
the file and writes an intent into `onboarding/ingest_coda/`; `vps1777-ingest.path`
launches `vps1777 ingest-coda`, which runs the `ingest` compose service (`ingest`
profile, gateway image, 2g memory limit, only the `archive-data` volume). This lets the
gateway have a limit of its own (512m): an export that is too large kills the job, not
OAuth and the proxy. After 0.87.0 `vps1777 archive-ingest` goes through `ingest` too.
These jobs and the nightly index never run together: the CLI queues them with the archive
lock (`var/archivio.lock`), and the caps do not add up.

```
admin UI ──intent──► onboarding/update_pending_update.json
                        │  (systemd path unit, host)
                        ▼
   vps1777 update ──► backup age + snapshot locale
                  ──► pull + verifica digest (images.lock dal
                      bundle firmato cosign della GitHub Release)
                  ──► migrazioni ──► health-gate 180s
                  ──► ✅ ok  │  AUTO-ROLLBACK
```

Verification of the bundle's **cosign** signature has been **required (fail-closed) by
default** since v0.23.0: if cosign is missing and cannot be installed, the update stops
instead of proceeding — the only *deliberate* emergency escape is setting
`VPS1777_REQUIRE_COSIGN=0` in the `.env`.

Images come **only from GHCR** (`compose.yaml` is pull-only; local builds exist
only in the `compose.build.yaml` overlay, dev/CI). After an update the `.env` carries,
next to the tag, the digest of every image (`VPS1777_DIGEST_<SERVICE>`, H22): even a
hand-made `docker compose up` runs the verified images. A fresh installation does not
have them until its first update. Besides the five of the stack, the release publishes
two images tied to a feature, signed and in the lock like the others: `vps1777-backup` (the tools of
the nightly backup, `backup` feature, on by default) and `vps1777-caddy-dns01` (Caddy with
Cloudflare's DNS plugin, for the `caddy-dns01` feature: see [INGRESS.md](INGRESS.md)), which runs
only where it is declared with the Caddy ingress. Full user manual:
[UPDATE.md](UPDATE.md).

## Healthcheck

Every long-running service has a compose healthcheck, with two declared exceptions: the `ingest` and `indice-notturno` jobs (they start, work and exit) and Portainer (opt-in profile: the image holds only the binary, with no shell or HTTP client; `tools/portainer-vivo.sh` probes it from the host, daily from `vps1777 check`). They are also used by the update's health-gate:

| Service | Probe |
|---|---|
| gateway | `/health` → minimal public body `{"ok":true}`. With `?deep=1` it TCP-probes the MCP upstreams (503 if down), but this is **reserved for internal callers**: from outside it answers 403 (H33). The updater calls it via `compose exec` *inside* the gateway, hence from loopback. |
| archive-mcp / nb1777-mcp | HTTP `GET /health` (since `v0.45.0`; previously a TCP-connect, which declared healthy a process with the port open and the app broken). The probe exercises the service's actual job — the DB registry for archive, the data volume for nb1777 — never NotebookLM; it also exposes `mcp_sdk` and `mcp_protocol_max`, so "which MCP revision does your gateway speak?" has an observable answer. |
| ocr | internal HTTP `GET /health` |
| nb1777-bot | long-poll, no port: heartbeat file `/tmp/nb1777-bot.heartbeat` (unhealthy if mtime > 90s) |

## OAuth flow

```
claude.ai                     gateway                    user browser
   │                            │                            │
   │ POST /register             │                            │
   │ (Dynamic Client Reg)       │                            │
   │ ◄──────────── client_id ───┤                            │
   │ GET /authorize ────────────┼──── 303 → /admin/login ───►│
   │                            │ ◄────── email+pwd ─────────│
   │                            │  bcrypt verify ↓           │
   │                            │  set admin_cookie          │
   │                            ├──── 302 → consent page ───►│
   │                            │ ◄────── approve ───────────│
   │                            │  emit code (PKCE, TTL 300s)│
   │ ◄─── 302 + code ───────────┤                            │
   │ POST /token                │                            │
   │ ◄─── access + refresh ─────│                            │
   │ GET /<SECRET>/archive/mcp  │                            │
   │       Bearer <access> ─────►│                            │
   │       verify JWT typ=access │                            │
   │       proxy → archive-mcp:8002                          │
```

JWT typ is the key: an `access` token does not work where the admin cookie (`typ: admin`) is required, and vice versa. See [../../SECURITY.md](../../SECURITY.md).

## Security model

The posture is **fail-closed**: in the absence of configuration the gateway denies,
it does not open — proven on the simplest case (no `gateway_secret` → the proxy denies
everything) by `services/gateway/tests/test_fail_closed_senza_config.py`. What follows is the summary of the hardening: first the defensive review (July 2026,
`v0.19.1 → v0.33.0`, which at the closing of the dossier counted **35 closed · 7
partial · 1 accepted · 0 open** out of 43), then what came after. Today the register
holds 155 findings: 135 closed, 13 partial, 7 accepted, 0 open. The operational detail
lives in [../../SECURITY.md](../../SECURITY.md), which is the source of truth — here is
the summary, there the register that CI verifies.

### Baseline (from the beginning)

- Backends on an `internal: true` network — world-isolated. *(True for all of them at the
  start; since v0.33.0 `nb1777-mcp` and the bot have a dedicated exit, since 20/12/2026 one
  each — see **Network** above. Whoever stays only on its internal network, like
  `archive-mcp`, cannot exfiltrate anything: that is the point, and for it this still holds
  to the letter. And since 20/12/2026 every internal service has its own network with the
  gateway (H117).)*
- OAuth 2.1 + DCR + PKCE; JWTs with separate `typ` values (`access` ≠ `refresh` ≠ `admin` ≠ `miniapp` ≠ `csrf` ≠ `attesa`).
- `GATEWAY_SECRET` as the path-namespace of the MCP proxy.
- Stack services non-root, `cap_drop: ALL`, `no-new-privileges`. The operational
  overlays are exceptions and say so: `backup` still runs as root (crond needs it) but
  with no network, a read-only rootfs, `no-new-privileges`, `cap_drop: ALL` and only three capabilities added back (`DAC_OVERRIDE`,
  `SETUID`, `SETGID`: H82); `watchtower`, which ran without these options, was removed in 0.67.0; `caddy` (if you choose that ingress) runs as root with `cap_drop: ALL` and only `NET_BIND_SERVICE` added back, plus `DAC_OVERRIDE` with `caddy-dns01`; `portainer` has only `no-new-privileges` (and the Docker socket: it is root
  access to the host, which is why it is an opt-in profile on loopback).
- Gateway **without** `docker.sock`; of the host it sees only the `onboarding/` folder
  (bind-mount, where the update's intent and status go through). It sees the 5 Docker
  secrets assigned to it: not the bot token, but the derived key `telegram_webapp_secret`
  (H54): compromise the gateway, and the Mini App's `initData` becomes forgeable, but
  you cannot speak as the bot — see `SECRETS.md`. Images pinned to digest (`images.lock`).

### Hardening from the defensive review (v0.22.0 → v0.33.0)

This table is the history of the July dossier: each row says what went into that
version, not today's state (for that, the table after it and SECURITY.md).

| Version | Hardening |
|---|---|
| v0.22.0 | **Fail-closed owner-gating**: without `TELEGRAM_OWNER_ID` the Mini App and the bot deny EVERYONE (`/app/auth` → 503, `is_owner` → False). |
| v0.23.0 | **cosign REQUIRED by default** on self-update (see *Update channel*); deliberate escape `VPS1777_REQUIRE_COSIGN=0`. |
| v0.24.0 | `GATEWAY_SECRET` redacted from access logs (redaction installed before serving the first request). |
| v0.25.0 | **Per-IP rate-limit** on the auth endpoints: `/register` 10/5min, `/token` 60/min, `/app/auth` 20/5min. The MCP proxy binds the token to the **owner** (this is not an audience check: since 0.98.44 it is the connector that is bound to one service, in its record; see `SECURITY.md`, the note on RFC 8707): the access token's `sub` must be in `OAUTH_ALLOWED_EMAILS`, otherwise it refuses (401 `subject_not_allowed`). |
| v0.26.0 | **The backup key off the VPS** (`age`): no auto-keygen on the server — the private key is born and stays on the PC, the backup container encrypts with the public key only. A private key on the same disk as the backups protects against nothing. |
| v0.27.0 | **CI supply-chain**: GitHub Actions pinned to **full SHA** (no more moving tags — `trivy-action@master` was the worst case), Dependabot so the pins don't age, least-privilege per-job permissions, third-party images pinned to digest. |
| v0.28.0 | **`forwarded_allow_ips` restricted** — see below. |
| v0.29.0 | **Backup** container **without `docker.sock`**: volumes mounted directly `:ro`. Secrets out of argv in the deploy. |
| v0.30.0 | **The gateway does not touch the Google cookies**: in operation, `nlm-auth` is mounted only by nb1777-mcp (rw); read-only for the backup (encrypted archive) and the expiry check (busybox with no network, mtime only); gateway and bot at zero-access, via the internal channel. The proxy refuses `internal/` sub-paths. |
| v0.31.0 | **The findings register**: `security/findings.yml` (43 findings, each with evidence anchored to *content* rather than line numbers) + `security/check_findings.py` in CI. "Declared done but absent" becomes a red build: a security claim without coordinates cannot rot silently. |
| v0.32.0 | **Real** admin session revocation (`jti` + revoke-list: before, logout only deleted the cookie, H20); Google cookies out of the pre-update snapshot (H14); caps on the **decompressed** size (H39); **open-redirect** H30 marked closed yet actually bypassable (`startswith` is a *prefix* match, not an *origin* match) → truly closed with 12 attack tests; **immutable `v*` tags** (H24). |
| v0.33.0 | A real **OAuth consent page** (H8); **separate `egress` network** (H25); CORS scoped to OAuth+`/app` only, `/health` with a minimal body and `?deep` internal-only, global CSP `default-src 'none'` (H31/H33/H34/H36); constant-time PKCE (H32); `read_only` rootfs on gateway/archive-mcp/bot (H43). Dossier closed: **0 open findings**. |

### After the dossier (v0.34.0 → today)

| Version | Hardening |
|---|---|
| v0.40.x | With the Tailscale profile the gateway **loses its Internet exit** (H50, measured live; still partial: with Caddy and Cloudflared it sits on `ingress` and can still go out); the gateway no longer mounts the bot token (H54, fully closed with #61); no service publishes ports in `compose.yaml` (H48); Portainer only on loopback and opt-in (H47); host hardening in all three installers (H45); backup retention counted in days (H57-H59). |
| v0.43.1 | Four true but unguarded guarantees become tests (actions pinned to SHA H65, third-party images to digest H66, gateway without Docker H67, secrets only as files H68); the account's personal details leave the archive tools redacted (H64). |
| v0.58.0 | `read_only` rootfs on nb1777-mcp too: now on **all** services (H43); a **48-hour quarantine** for auto-update; H24 (tag protection) becomes an **accepted risk** until 27/12/2026. |
| v0.59.0 | Image **digests** in the `.env` and in the compose (H22, partial: a fresh installation gets them from its first update). |
| v0.61.x | nb1777-mcp **without Chromium** (902 → 221 MB); base images of the Dockerfiles pinned to digest; workflow permissions inside the jobs; **immutable releases** on GitHub. |
| v0.62.x | **Required CI on main** (9 checks, for administrators too); the archive's redaction covers credentials in a recognisable format and the path of trycloudflare tunnels, even inside the snippet's highlights. |

> Versions v0.34.0 → v0.36.0 are the nb1777
> features (studio fix, canonico, `memoria_check`; since v0.44.0 the canonico is a file
> of the product and `canonico(full=true)` serves its text, while `memoria_ack` records
> the ack) — see [NB1777.md](NB1777.md)
> and [MEMORIA-1777.md](MEMORIA-1777.md).
> The `accepted` state in the register (v0.33.0) is the third box next to
> `closed`/`open`: a risk **decided not to close** is neither done nor
> forgotten, and the gate demands it carry its rationale. The first one is the
> second factor on the panel (H28), which exists since 2026-12-23 but starts turned off.

### Client IP and proxy headers (v0.28.0)

uvicorn runs with `proxy_headers=True` but `forwarded_allow_ips` **restricted** to
`GATEWAY_FORWARDED_ALLOW_IPS` (default
`127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16`), no longer `*`.
The `X-Forwarded-For` is trusted ONLY from the private ranges + loopback: the
reverse-proxy (Tailscale/Caddy/Cloudflared) always arrives from a private Docker
bridge (e.g. `172.21.0.1`), NEVER from a public IP. uvicorn walks the XFF from the
**right** and takes the first untrusted host, so an `X-Forwarded-For` injected by a
public client is discarded. Consequence: the client IP is no longer spoofable, and
rate-limit, lockout and audit are no longer evadable.

> **What this guarantee rests on — the two legs, and one of them is not ours.**
> ① *the trust-list is not `*`* — that one is ours, it lives in `settings.py`, and it is
> guarded by `services/gateway/tests/test_xff_trust_list.py`.
> ② *"uvicorn walks the XFF from the right"* — **that is not ours**: it is the behavior of
> `ProxyHeadersMiddleware`, and **it has historically changed** (older versions took
> the first element **from the left**, i.e. the part a client can inject). The constraint
> in `services/gateway/pyproject.toml` is `>=`, open upwards, and `uvicorn` is `0.x`:
> even a minor can change behavior.
> ⇒ *The consequence written above holds as long as ② holds.*
> ✅ **And since 09/08, ② is guarded too** — `services/gateway/tests_runtime/`
> `test_gamba2_xff_da_destra.py`, which EXECUTES `ProxyHeadersMiddleware` with the trust-list
> read from `settings.py` and verifies that an injected XFF does not win. *Here it used to
> say "a test cannot verify this: the gateway suite runs without the gateway's
> dependencies": that was true for THAT suite (`uvx pytest`, stdlib only), not for the
> problem. The way was to run where the dependencies exist* — two dedicated steps in the `contract` job of `ci.yml`, with
> `uv sync --frozen`, so what gets measured is the `uvicorn` the image actually installs and
> not one grabbed on the side. This closes register entry `39b5a89d`.
> ⚠️ *The test measures the BEHAVIOR, it does not ratify the VERSION: the constraint remains `>=`
> and majors keep coming in without anyone deciding them (`starlette>=0.45.0` had reached
> 1.3.1 crossing 1.0 in silence; today the constraint is `>=1.6.0`). If one day the client IP becomes spoofable again,
> CI will now tell you; if a dependency's versioning regime changes,
> **no** — that remains a decision to be made by hand.*

### The NotebookLM profile and the internal channel (v0.30.0)

The Google session cookies (volume `nlm-auth`): among the services in operation it is
mounted **only by `nb1777-mcp`** (rw), the one that uses them. Outside the services, two
time-bounded jobs mount it **read-only**: the **backup** (container `backup`, a feature
active by default, or `tools/backup.sh` on the host) which puts it into the archive
encrypted with the `age` public key — and that is why `nlm-auth` is excluded
from the pre-update snapshot, which is not encrypted — and the **expiry check**
(`vps1777 secrets-status`), which since 0.74.0 asks nb1777-mcp when the session was born,
and only as a fallback reads the mtime of the cookies file from a `busybox --network none`. The gateway (the only one exposed to the Internet) and the bot have
**zero access**: they ask it.

```
bot ── /internal/nb1777/* ──► gateway (esposto) ── HTTP interno + segreto condiviso ─► nb1777-mcp ─► [ nlm-auth ]
      (three fixed paths, H117)          X-Vps1777-Internal (constant-time)   (unico mount)
```

| Endpoint (`interna-notebook` network only) | Caller | What it does |
|---|---|---|
| `GET /internal/nlm/status` | gateway (also for the bot) | says **whether** a valid profile exists (`{ok, has_cookies, pending, sonda, sessione}`) — never the content |
| `POST /internal/nlm/profile` | gateway | receives the tar.gz, **validates**, installs (staging → swap with rollback) |
| `GET /internal/nlm/artifacts` | gateway | the list of downloaded Studio artifacts (`nlm-artifacts`) |
| `GET /internal/nlm/artifact?name=` | gateway | one artifact, for `/admin/nlm/artifact/{name}` |
| `GET /internal/nlm/link?name=&t=` | gateway | one artifact for `/scarica/{name}`: nb1777-mcp checks the token before looking at the file |
| `PUT/POST /internal/nlm/carica?t=&nome=` | gateway | the file of `/carica/{t}`, streamed: nb1777-mcp consumes the token and adds it as a source |
| `GET /internal/notifications` | the bot, through the gateway | fetches the notification queue (memory drift + canonico reminders, v0.36.0) |
| `POST /internal/canonico/ack` | the bot, through the gateway | records the ack of the «✓ Fatto» button (v0.36.0) |

Without a configured `gateway_secret` → **403**: fail-closed here too. *These eight
endpoints are served by `nb1777-mcp`, and the guard is `_internal_ok` (`server.py`): "with no
secret configured, everything is denied".* The detail of the two memory endpoints and why
they exist lives in [NB1777.md](NB1777.md) §6-§7.

> **403 here, 404 from the proxy — and it is not an inconsistency.** They are two different
> doors: *from inside* the `interna-notebook` network, without the secret, `nb1777-mcp` answers **403**
> (declared fail-closed); *from outside*, the gateway's reverse-proxy refuses every
> `internal/` sub-path with **404**, because a 403 would confirm the route's existence to
> whoever is hunting for it (`proxy.py`, and the choice is written down in `routes.py`:
> "every step answers 404, not 403"). Whoever reads a log must be able to tell them apart:
> a **403** says *the secret doesn't match*, a **404** says *this surface, for you,
> does not exist*.

Two properties to keep in sight if you touch this area:

- **`internal/` cannot be traversed.** The MCP reverse proxy is a catch-all on
  `{path:path}`: without an explicit block, those endpoints would be reachable
  from the Internet via `/<SECRET>/<service>/internal/…`. `proxy.py` refuses every
  `internal/` sub-path with 404 **before any other check** (secret, bearer),
  for **all** upstreams. It is a **reserved prefix**: a plugin can use it for
  its own private endpoints knowing the proxy will not expose them. See [PLUGINS.md](PLUGINS.md).
- **The upload is non-destructive** (the staging→validate→replace flow lives in
  `services/nb1777-mcp/app/nlm_profile.py`, `install_profile`; the gateway only
  forwards): the tar is
  extracted into staging, validated, and only then does it replace the good profile —
  a wrong file does not disconnect you from NotebookLM.
