> English translation of [docs/SECRETS.md](../SECRETS.md). The Italian page is the source.

# Secrets — vps1777

All secrets live in `secrets/*.txt` (gitignored) and are mounted into the containers at `/run/secrets/<name>`, read-only. With Docker Compose outside Swarm, a `file:` secret is a **bind mount of the host file**: inside the container it has the same permissions and the same owner it has outside (the installers leave it `600`, owned by the user who generated it — which is why that user must be the containers' UID 1000, see [TROUBLESHOOTING.md](TROUBLESHOOTING.md)). Temporary exception (`H102`): if UID 1000 on the machine already belongs to another user, `tools/permessi-servizi.sh` grants read access to group 1000 (`secrets/` at 750, files at 640, `onboarding/` at 2770): there, whoever is in group 1000 can read the secrets.

## Inventory

| Secret | File | What it contains | Who reads it |
|---|---|---|---|
| `gateway_secret` | `secrets/gateway_secret.txt` | namespace in the `/<SECRET>/<service>/mcp` URLs (24-32 chars) **and** the secret of the internal channels: towards nb1777-mcp (v0.30.0) and, for the bot, towards the gateway's `/internal/notifications` | gateway, nb1777-mcp, nb1777-bot |
| `oauth_signing_secret` | `secrets/oauth_signing_secret.txt` | JWT HS256 signing key (≥32 bytes) | gateway |
| `admin_password_bcrypt` | `secrets/admin_password_bcrypt.txt` | bcrypt hash of the admin password (rounds=12) | gateway |
| `archive_desc_secret` | `secrets/archive_desc_secret.txt` | secret of the internal channel through which archive-mcp forwards the `set_description` calls to the gateway (deliberately separate from `gateway_secret`) | gateway, archive-mcp |
| `telegram_bot_token` | `secrets/telegram_bot_token.txt` | bot TOKEN from BotFather | nb1777-bot (and the CLI on the host, for notifications) |
| `telegram_webapp_secret` | `secrets/telegram_webapp_secret.txt` | key **derived** from the token (HMAC_SHA256 with key «WebAppData», 64 hex) used to verify the Mini App's `initData` — it cannot be traced back to the token. The installer writes it; `rotate-secret.sh`, `vps1777 update`, `vps1777 rollback` and a new run of `./setup.sh` realign it with the token | gateway |
| `cloudflared_token` | `secrets/cloudflared_token.txt` | (opt) CF Tunnel token | cloudflared sidecar |
| `cf_api_token` | `secrets/cf_api_token.txt` | (opt) Cloudflare API token for the DNS-01 challenge, permissions Zone·Zone·Read + Zone·DNS·Edit on the zone — only with the `caddy-dns01` feature | caddy (image `vps1777-caddy-dns01`) |

> The gateway does **not** mount the bot token: the derived key is enough for it. Whoever
> breaks into the gateway can at most forge an `initData` for that gateway's Mini App, not
> speak as the bot. The installers write the key; `vps1777 update` recomputes it
> from the token at every start of the stack it performs (see the token rotation, below).

> **Tailscale**: `TS_AUTHKEY` is **not** a Docker secret — it goes through `.env` only for
> the duration of provisioning. Tailscale runs **on the host** (no longer in a sidecar), and the
> authkey is **single-use**: after a successful `tailscale up` the installer **clears it
> from `.env`** (which is `chmod 600`) — so a credential that has already been
> spent does not stay on disk (H15). With the installer it is generated from an OAuth client (whose *secret* stays
> on your PC). See [INGRESS.md](INGRESS.md).

## Initial generation

`setup.sh` generates, the first time, the ones that can be generated (the random secrets, the password hash, the derived key); you provide the Telegram and Cloudflare tokens. To regenerate a single one: delete it (`rm secrets/<file>`), run `./setup.sh` again and then restart the services that mount it (`docker compose restart …`, the «Who reads it» column above): `setup.sh` does not recreate the containers, and the services read the secrets at startup. For `gateway_secret`, `oauth_signing_secret`, `admin_password` and `telegram_bot_token` use `tools/rotate-secret.sh` instead (below), which restarts by itself.

## Rotation without downtime

### Rotate `gateway_secret`

```bash
NEW=$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')
echo -n "$NEW" > secrets/gateway_secret.txt
# Riavvia TUTTI i consumatori, non solo il gateway (vedi sotto)
docker compose restart gateway nb1777-mcp nb1777-bot   # < 2s downtime
# I tuoi URL connector cambiano: rigenerali da claude.ai
```

One more reason to rotate it, if you installed before the version that fixes `H114`: until
then the secret ended up in clear text in the audit log every time a connector was connected.
The update cleans up the log, not the backups and snapshots made earlier; and among these
is the snapshot that the update itself takes before starting, which therefore still carries the
rows as they were (it is in clear text on the VPS disk, and deletes itself after two versions) (details in
`CHANGELOG.md` and in `security/findings.yml`, entry `H114`).

Simpler: `./tools/rotate-secret.sh gateway_secret` does all of this. In front of a
terminal it prints the new secret and the two connector URLs; if the output goes elsewhere (an
agent, a pipe, a log) it writes them to `~/.config/vps1777/gateway-secret-<data>.txt` (600) and
prints only the path (H77): copy them into claude.ai, then delete the file. `deploy.sh` does the
same at the end of the installation (`RESULT_SECRET_FILE=` instead of `RESULT_SECRET=`).

> **Why three services and not just the gateway.** Since v0.30.0 the `gateway_secret`
> is no longer just the URL namespace: it is **also** the secret with which the gateway and the
> bot authenticate to the internal endpoints of `nb1777-mcp` (the bot, since the fix of 2026-12-20,
> through the gateway: `/internal/nb1777/*`, H117) (the
> NotebookLM profile — see [SECURITY.md](../../SECURITY.md)). Restarting only the gateway would
> leave it with the new secret while the other two still have the old one: the
> internal channel of nb1777-mcp would answer **403** (the gateway's **404**), `/admin/nlm` would say "nb1777-mcp not
> reachable" and the bot would believe the NotebookLM auth is missing.
> `tools/rotate-secret.sh` already does this correctly.

### Rotate `oauth_signing_secret`

```bash
NEW=$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')
echo -n "$NEW" > secrets/oauth_signing_secret.txt
docker compose restart gateway
# ATTENZIONE: invalida TUTTI i token attivi (access, refresh, admin, miniapp):
# anche il refresh token è firmato con questa chiave, quindi claude.ai non può
# rinnovarli. Riconnetti i connettori (rifai il login OAuth): le URL non cambiano
# e il client registrato resta, non serve ricrearli. Admin e Mini App: nuovo login.
```

### Rotate `telegram_bot_token` (and the derived key)

```bash
./tools/rotate-secret.sh telegram_bot_token   # revoca su @BotFather, incolla il nuovo:
                                              # scrive il token, RIDERIVA la chiave, riavvia bot e gateway
```

Since 0.63.0 `rotate-secret.sh` re-derives the Mini App key by itself; before, it wrote
only the token, and the second step had to be done by hand.

> ⚠️ **Why it matters.** The derived key is a function of the token: with the new token and the
> old key the bot answers and the Mini App **rejects everyone**, with no error
> naming the key. It is recomputed automatically by `rotate-secret.sh`, by a `vps1777 update`
> that actually installs a version, by `vps1777 rollback`, by the auto-rollback and by a new run
> of `./setup.sh` — not
> by a `docker compose restart`. If you rewrote the token by hand in the file, run
> `rotate-secret.sh telegram_bot_token` again (or see [TROUBLESHOOTING.md](TROUBLESHOOTING.md)).

### `cf_api_token` (feature `caddy-dns01`): creating and rotating it

No installer generates it: Cloudflare issues it. On dash.cloudflare.com → My
Profile → API Tokens → **Create Token**, permissions **Zone · Zone · Read** and **Zone · DNS ·
Edit**, *Zone Resources* restricted to the single zone of your domain (the two permissions are
the ones the `caddy-dns/cloudflare` v0.2.4 plugin declares as necessary: `Read` to find
the zone, `Edit` to write the TXT record of the challenge). Then, on the VPS:

```bash
install -m 600 /dev/null secrets/cf_api_token.txt   # vuoto, già 600, dell'utente dello stack
nano secrets/cf_api_token.txt                       # incolla il token
```

Caddy reads it from `/run/secrets/cf_api_token` with the `{file.…}` placeholder: the value never
goes through an environment variable (which `docker inspect` would show). The file stays
`600`, owned by UID 1000 like the others; to read it the Caddy container, which runs as root
with `cap_drop: ALL`, has in addition only the `DAC_OVERRIDE` capability, and only with the
feature's overlay. Full path and verification: [INGRESS.md](INGRESS.md) §DNS-01.

**Rotation** (threshold 180 days: whoever has this token rewrites the zone's records, that is,
can point the domain elsewhere and have a valid certificate issued):

```bash
# 1. crea il token NUOVO su dash.cloudflare.com (stessi permessi), poi:
nano secrets/cf_api_token.txt                 # sostituisci il valore
docker compose -f compose.yaml -f compose.ingress.caddy.yaml \
  -f compose.ops.caddy-dns01.yaml --profile ingress.caddy up -d --force-recreate caddy
#    (aggiungi gli -f/--profile delle altre feature che hai: vedi OPS.md)
# 2. controlla i log di caddy, poi REVOCA il vecchio token su dash.cloudflare.com
```

The certificate already issued does not depend on the token: the token is needed for renewal. If the file
is missing or not readable, Caddy does not start and says so (`placeholder: failed to read file`).

### Rotate `admin_password_bcrypt`

```bash
ADMIN_PWD_RAW="<nuova_password>" python3 -c '
import os, bcrypt
print(bcrypt.hashpw(os.environ["ADMIN_PWD_RAW"].encode(), bcrypt.gensalt(12)).decode())
' > secrets/admin_password_bcrypt.txt
docker compose restart gateway
```

Or `./tools/rotate-secret.sh admin_password`: with an empty Enter it generates the password itself (24
characters) and shows it only if the output goes to a terminal; otherwise it writes it to
`~/.config/vps1777/admin-password-<data>.txt` (600) and prints the path (H75: a
password printed in front of an agent ends up in its transcript, and from there in the archive).

The `/admin/secrets` panel documents the procedure but does not run it: the
gateway has no privileges to rewrite the host secrets or to restart itself
(same design as the update channel, see [ARCHITECTURE.md](ARCHITECTURE.md)) —
rotation is done from the CLI as above. A `docker compose restart` does not touch the
images: no build, no pull.

## Expiry and monitoring

A host check — `vps1777 secrets-status` (**daily** systemd timer
`vps1777-secrets-check.timer`, `OnCalendar=daily`: it used to be weekly, but the tightest threshold in here
is one day) — computes the **age** of every secret (from the file's mtime,
rewritten at every rotation) and compares it with a threshold:

| Secret | Tier | Recommended threshold | Rotation |
|---|---|---|---|
| `telegram_bot_token` | **highest** (Mini App root of trust) | **90 days** | manual (revoke and regenerate on @BotFather) |
| `oauth_signing_secret` | high | 90 days | manual (invalidates the tokens) |
| `admin_password_bcrypt` | high | 90 days | manual |
| `telegram_webapp_secret` | follows the token | 90 days | not rotated separately: it is recomputed from the token (above) |
| `gateway_secret` | medium | 180 days | manual (changes the MCP URLs) |
| `archive_desc_secret` | medium | 180 days | manual: regenerate the file and recreate the gateway (and archive-mcp) — `rotate-secret.sh` does not cover it |
| `cloudflared_token` | low | 365 days | manual (if you use the Cloudflare ingress) |
| `cf_api_token` | medium | 180 days | manual (if you use `caddy-dns01`): see below |
| NotebookLM session | — | decided by the nb1777-mcp probe (the 14 days count only if the probe does not have an «ok» outcome) | `nlm login` on the PC and reload the profile from `/admin/nlm` |
| cosign emergency path open | — | **1 day** | remove `VPS1777_REQUIRE_COSIGN=0` from `.env` (it appears only while open) |

> **Why `telegram_bot_token` is the highest tier (H29).** It is not an
> "ordinary" secret: it is the **Mini App's root of trust**. The Mini App's authentication
> validates the `initData` by signing it with the bot token — so **whoever has the
> token can forge a valid `initData` for ANY user id**, including the
> owner's, and pass as anyone. It is worth as much as a session signing key, not
> as much as any ordinary API key: that is why the recommended threshold drops to
> **90 days** (aligned with `oauth_signing_secret`), not 365. Revocation is
> immediate from @BotFather (regenerate the token → the old one stops signing).
> The threshold is **90 in the code too** (`tools/vps1777.py`, `_SECRET_POLICY`) since
> v0.33.0 (H29): the automatic reminder and this page say the same thing.

If a secret exceeds the threshold, the check **notifies the owner on Telegram** (`--notify`)
and flags it on the **`/admin/secrets`** admin page, which shows the age, last rotation
and status of every secret + the rotation instructions. It writes `onboarding/secrets_status.json`
(read by the gateway). Manual: `vps1777 secrets-status` at any time.

The reminder can be **postponed** (since 0.83): the message carries a button that opens
the Mini App on the System view, and there, if something is due for rotation, «Postpone the reminder
by 7 days» writes `onboarding/secrets_posticipa.json`; until that date has passed
`secrets-status --notify` sends nothing (the status, the JSON and `/admin/secrets` stay
accurate). «cancel», in the same view, removes it. If the reminder no longer arrives, look
at that file first.

What it notifies and what it does not:

- **expired** → one notification with the list (nothing expired, no message: the daily
  cadence adds no noise);
- **expected secrets not found** in `secrets/` → only in the log and in the `mancanti` field of the
  JSON, **no notification**. The list is the one in the table; `cloudflared_token` is
  expected only with the Cloudflare profile (up to 0.62.2 it always appeared among the missing),
  `cf_api_token` only with the `caddy-dns01` feature declared;
- **no secret found** → exits **2** (the unit shows as failed) and, with `--notify`,
  says so on Telegram: it is not «all fine», it is «I could not look» (wrong path or
  permissions).

> Why almost everything is **manual**: rotating `oauth_signing_secret`/`gateway_secret`
> automatically would break the active connectors (tokens/URLs). Transparent
> auto-rotation requires a *key-ring with grace period* (roadmap). The **OAuth
> refresh token**, on the other hand, **already rotates by itself** at every use, with durable revocation and
> reuse detection (defence against token theft) — the branch lives in
> `services/gateway/app/oauth.py`, events `oauth_refresh_rotated` and
> `oauth_refresh_reuse` in the audit.

## Backup

See [BACKUP-RESTORE.md](BACKUP-RESTORE.md). The secrets must be backed up age-encrypted
together with the volumes. Since v0.26.0 the backup encrypts with the **public** key only
(recipient in `tools/age-recipients.txt`); the **private** key lives on the owner's
PC, **outside the VPS**, and is needed only for the restore — `backup.sh` no longer
generates the pair on the VPS. To **rotate** the age pair (and what happens to the old
backups) see [BACKUP-RESTORE.md](BACKUP-RESTORE.md#rotazione-della-chiave-age-h37).

## Threat model

- `secrets/`, `backups/`, `onboarding/` at mode 700 + files 600 (set by the installers, H38); 750/640 and `onboarding/` at 2770 only in the `H102` case, described at the top
- The container sees only its own `/run/secrets/<name>`, mounted read-only with the
  permissions and the owner of the file on the host (`600`, UID 1000)
- **Redacted logs** (v0.24.0): a logging filter (`app/logredact.py`) replaces
  the `gateway_secret` with `***` in every gateway line *before* it is written, and since
  0.98.9 also the tokens of signed links (`?t=…`, `/carica/<gettone>`: `H101`); since
  0.98.52 it does so in an exception's traceback too, which previously came out as it was (the
  other secrets do not go through the logs; the bot token is masked separately by the bot,
  with `app/registro.py`). The `gateway_secret` lives in the PATH of the MCP proxy (`/<SECRET>/<service>/mcp`) and
  would end up in the request-line of uvicorn's access log: it now appears
  as `/***/<service>/mcp`. With the Caddy ingress the same holds for **its own**
  access log (`format filter` on the `request>uri` field, since 0.67.0, H78: before, it
  ended up there in clear text, measured). The filter catches the secret wherever it is in the URI, not
  only at the start of the path: also in the `resource` that OAuth clients send
  at authorization and in the metadata requested with the path appended (H79, previously in clear text,
  measured with caddy:2.11). With Cloudflare Tunnel, on the other hand, Cloudflare sees the URI
  by construction, because it terminates TLS: whether it logs it is decided by its configuration,
  not by this repo. It is a downstream defence, it does not replace rotation: it only stops
  producing new leaks.
- **Secrets out of argv** (v0.29.0): `deploy.sh` passes the secrets via STDIN,
  not in argv → they do not appear in `ps`/`/proc/<pid>/cmdline` on the remote host.
- The audit log NEVER contains the values, only the name of the rotated secret — this is
  enforced by the `_CHIAVI_NOTE` allowlist of `services/gateway/app/audit.py`: a
  key not declared does not enter the log, whatever it contains
