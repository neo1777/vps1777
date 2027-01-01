> English translation of [docs/TROUBLESHOOTING.md](../TROUBLESHOOTING.md). The Italian page is the source.

# Troubleshooting — vps1777

Real cases, diagnosis, fixes.

## `docker compose up` fails with "permission denied" on the secrets

Symptom: `gateway` and `nb1777-mcp` stay in `Restarting`, and the logs show
`PermissionError: [Errno 13] Permission denied: '/run/secrets/gateway_secret'`.

Cause: the containers run **non-root, as UID 1000** (`app`), while the
`secrets/*.txt` files are `600` and belong to the user who ran `setup.sh`.
If that user is not 1000, UID 1000 inside the container cannot read them.

Fix:
```bash
chmod 600 secrets/*.txt
chown 1000:1000 secrets/*.txt        # 1000 = l'utente `app` DENTRO i container
```

> ⚠️ **`chown $(id -u):$(id -g)` is not enough, and it is the trap** — measured on
> 07/09/2026 on a bare Debian 12, manual path (`git clone` + `./setup.sh`)
> run **as root**, which is what the docs show. As root
> `$(id -u):$(id -g)` is `0:0`, which is **exactly the state that caused
> the error**: the command exits 0, changes nothing and the stack stays in
> `Restarting`. The number to write is that of the user **inside** the
> container, not the one outside. With `chown 1000:1000` the 4 services that mount
> secrets (gateway, archive-mcp, nb1777-mcp, nb1777-bot) became `healthy`
> on the first attempt; the fifth, `ocr`, mounts none and this error does not concern it.
>
> The `deploy.sh` path normally does not run into the case: it creates the operator user
> with `useradd -m -u 1000` and does a `chown -R` of the remote dir, so the UID
> already matches. If UID 1000 is already taken (it happens on cloud images, which have
> a default user at 1000) the operator is created with another UID. Up to `0.98.11`
> the installation stopped here, with this error. From the next version `deploy.sh` and
> the graphical installer put the operator in group 1000 (`setup.sh` does not: if you are not in it, it
> stops before starting and prints the command to join it) and, before every start, `tools/permessi-servizi.sh` gives
> that group read access to the secrets (`640`) and write access to `onboarding/`.
>
> **It is a temporary remedy and it has a price** (`H102` in `security/findings.yml`): on that
> machine whoever has group 1000, usually the image's default user, can read the
> vps1777 secrets. If you do not want that, install on an image that has only `root`: there
> the operator gets UID 1000 and the permissions stay `600`. If after rewriting a secret
> by hand the services do not start, rerun `bash tools/permessi-servizi.sh` as the operator.

## Gateway does not respond on `/health`

Diagnosis:
```bash
docker compose ps gateway
docker compose logs gateway --tail 50
```

Common cases:
- container down or in a crash loop → the cause is in the logs above (an unreadable secret:
  see the previous entry)
- Port 8080 taken on the host (dev) → `lsof -iTCP:8080` and kill the process

Two gateway failures are **not** visible on `/health`, which answers `{"ok": true}` without
looking at the secrets:
- admin login always "Wrong email or password" with the right password → the hash in
  `admin_password_bcrypt.txt` is malformed: `./tools/rotate-secret.sh admin_password`
- `404` on every connector URL, and in the logs `GATEWAY_SECRET is EMPTY` →
  `./tools/rotate-secret.sh gateway_secret` (regenerates it and restarts gateway, nb1777-mcp and
  nb1777-bot; the connector URLs change). `./setup.sh` would regenerate the file but
  does not restart the containers, which would keep the empty value.

## Admin login: correct password, no error, but it stays on the page

Cause: the admin session cookie is `Secure` and the browser **does not store it over HTTP**
(it accepts it only over HTTPS). On access via `http://<IP>:8080` the login
validated but the cookie vanished → redirect back to `/admin/login`.

Fix: the gateway now sets `Secure` **only if `PUBLIC_BASE` is https** → over HTTP
(local setup) the login works, over HTTPS (production) the cookie stays secure.
If it happens again, check that `PUBLIC_BASE` in `.env` matches the scheme you
actually use to connect (http vs https) and recreate the gateway (entry below: a `restart` does not
reread the `.env`).

## Admin login: the Telegram confirmation does not arrive

1. Open the «Pannello» from the bot: the request is there even if the message did not go out.
2. «Telegram non ha firmato questa finestra» ("Telegram did not sign this window"): the Mini App was already
   open. Close it and reopen it from the message.
3. On the server, `vps1777 login-codice` gives a code to type on the confirmation page, after the password.
4. The bot does not hear the gateway? `docker compose logs nb1777-bot --tail 200 | grep conferm`.

## Recreating the gateway after a change to `.env`

The gateway reads `PUBLIC_BASE`, `TELEGRAM_OWNER_ID`, `GATEWAY_FORWARDED_ALLOW_IPS` and the
other `.env` variables when the container is **created**: a `docker compose restart` does not
reread them, you have to recreate it. But **not** with a bare `docker compose up -d gateway`: in
`compose.yaml` the gateway has neither the `127.0.0.1:8080` port nor the ingress network, which
the overlays (`compose.ingress.*.yaml`) add to it. Recreated with `compose.yaml` alone
the gateway loses its ingress, and Funnel, Caddy or the Tunnel answer 502.

The gateway is not the only one that reads them. `PUBLIC_BASE` is also read by `nb1777-mcp` (the signed
links of `studio_download`) and `nb1777-bot` (the Mini App URL); `TELEGRAM_OWNER_ID`
also by the bot. Recreate all those that read the changed variable, in the same
command: if only the gateway is recreated, the bot keeps the old URL.

You recreate it with the same `-f`/`--profile` the stack runs with, from the repo root
on the VPS. For Tailscale ingress with the backup (the default):

```bash
docker compose -f compose.yaml -f compose.ingress.tailscale.yaml -f compose.ops.backup.yaml \
  --profile ingress.tailscale --profile ops.backup up -d gateway
```

After a change of `PUBLIC_BASE` the end of the command is `up -d gateway nb1777-mcp nb1777-bot`;
after a change of `TELEGRAM_OWNER_ID`, `up -d nb1777-bot gateway`.

Adapt it to your setup: the ingress file is `compose.<INGRESS_PROFILE>.yaml` and the profile is
`INGRESS_PROFILE` from `.env`; for every feature in `VPS1777_FEATURES` that has an overlay
add its `-f compose.ops.<feature>.yaml` and `--profile ops.<feature>` (`backup`,
`portainer`; `caddy-dns01` only the `-f`). These are the same files the CLI uses
(`compose_cmd` in `tools/vps1777.py`).

## Telegram bot does not respond to `/start`

Diagnosis:
```bash
docker compose logs nb1777-bot --tail 30
```

Cases:
- empty `TELEGRAM_BOT_TOKEN` (in the logs "TELEGRAM_BOT_TOKEN missing — bot on standby") →
  `./tools/rotate-secret.sh telegram_bot_token`: it asks you for the token, writes it, derives the
  Mini App key and restarts bot and gateway. Filling only the file and restarting the bot
  makes the bot answer, but the Mini App stays without a key (`503 bot_token_not_configured`:
  the panel says "The gateway does not have the Mini App key")
- wrong `TELEGRAM_OWNER_ID` (the bot answers "Private bot."; with `0` or empty the logs
  show "TELEGRAM_OWNER_ID=0 — the bot DENIES EVERYONE") → fix `.env` with YOUR id and recreate
  bot and gateway together (a `restart` does not reread the `.env`): the gateway reads the same id
  for the Mini App. The command is the one in "Recreating the gateway after a change to
  `.env`", with the stack's overlays and `up -d nb1777-bot gateway` at the end
- TOKEN revoked on BotFather → generate a new one and pass it to
  `./tools/rotate-secret.sh telegram_bot_token`, which **also realigns the Mini App
  key** (below)

### Bot token changed: the bot responds, the Mini App does not

Only `nb1777-bot` reads the token. The gateway mounts something else:
`secrets/telegram_webapp_secret.txt`, the key **derived** from the token
(HMAC_SHA256 with key "WebAppData") with which it verifies the Mini App's `initData`.
If you change the token and the key stays the old one, the bot restarts fine and the Mini
App **rejects everyone**: `/app/auth` answers `401 invalid_init_data` (the signature does not match
the gateway's key) and the panel says "The gateway does not recognise Telegram's signature", with the remedy `tools/rotate-secret.sh telegram_bot_token`. A session that has truly
expired is a different response, `401 init_data_expired` (right signature, `initData` older than
12 hours): the panel says "Telegram session expired (12h)" and it is enough to reopen it from the bot.

The key realigns itself to the token in five places: `tools/rotate-secret.sh
telegram_bot_token` (since 0.63.0: it writes the token, **rederives the key** and restarts bot
and gateway), a `vps1777 update` that actually installs a version (at step 13),
`vps1777 rollback` (since 0.63.0), the auto-rollback and a new run of `./setup.sh` (which
however does not restart the gateway: afterwards you need `docker compose restart gateway`). A
`docker compose restart` or a token rewritten by hand in the file does **not** realign it: if you did that, the
way out is to rerun `tools/rotate-secret.sh telegram_bot_token` with the new token. Alternatively, from the repo root on the VPS, the same derivation the installers use:

```bash
python3 -c "import hmac,hashlib;t=open('secrets/telegram_bot_token.txt').read().strip();open('secrets/telegram_webapp_secret.txt','w').write(hmac.new(b'WebAppData',t.encode(),hashlib.sha256).hexdigest())"
docker compose restart gateway
```

The file is rewritten in place (same file, same permissions), so restarting the
gateway is enough.

## `nlm: command not found` (on your PC)

`nlm` is the PyPI package **`notebooklm-mcp-cli`**, not an apt/snap package.
Install it with [uv](https://astral.sh):
```bash
uv tool install notebooklm-mcp-cli==0.16.10 --python 3.12
nlm login
```
If after installing it is still "not found": `uv` puts binaries in `~/.local/bin` →
`uv tool update-shell` and reopen the terminal (or add `~/.local/bin` to PATH).

## Bot answers "NotebookLM auth missing"

This is expected on first start. Upload the **nlm profile** (tar.gz) from `<PUBLIC_BASE>/admin/nlm` (see below).

If the profile is uploaded and the message stays, look at the bot's logs: with "nb1777-mcp
irraggiungibile" the bot does not reach nb1777. From 0.98.54 until the fix of 2026-12-20 this happened
to everyone (the bot called nb1777 by name from a network where that name does not exist): the
update is enough.

## An nb1777 tool fails on the client, but the VPS looks healthy

The `200` in the gateway logs says nothing: the MCP response travels as a stream, and
the tool's outcome is inside it. nb1777-mcp writes one line for every call (since 0.63.3
also for successful and interrupted ones), without contents (H41) — for all tools except the three
memory ones (`canonico`, `memoria_check`, `memoria_ack`), which read local files and do not
write the log:

```bash
docker logs --since 2h vps1777-nb1777-mcp-1 2>&1 | grep -E "tool .* (ok in|fallito dopo|interrotto dopo)"
```

- `ok in Ns`: the server responded. If the client still reports an error, the fault lies downstream
  (the client, the network).
- `fallito dopo Ns: <errore>`: it is the tool's error (NotebookLM, auth, nonexistent notebook…).
- `interrotto dopo Ns: il client ha chiuso la richiesta`: the client stopped waiting.
  From claude.ai this happens around 30 s ("MCP tool call failed"), and that is why
  `notebook_query` since 0.63.3 does not hold the client beyond `attesa_max` (default 25 s):
  it returns `in_corso` with a `query_id` to be collected with `notebook_query_esito`. If the client
  does not see `notebook_query_esito` (the tool schema is the one from before 0.63.3, and
  claude.ai keeps it until the connector reconnects), **rerun the same question**
  on the same notebook, with the same sources, conversation and `verbose`: since 0.63.4 it
  attaches to the query in progress instead of starting another one.

## `/admin/nlm` — "the tar does not contain profiles/default/cookies.json"

Cause: you uploaded the wrong archive. The `nlm` CLI (since 0.7) saves the auth as a
**folder** `~/.notebooklm-mcp-cli/profiles/default/` (with `cookies.json` +
`metadata.json`), not as `auth.json`. Create the tar.gz from the right dir:
```bash
cd ~/.notebooklm-mcp-cli
tar czf nlm-profile.tgz profiles/default     # NON da dentro profiles/default
```
Upload `nlm-profile.tgz` to `<PUBLIC_BASE>/admin/nlm`.

Check on your PC that the profile exists before tarring it:
```bash
ls ~/.notebooklm-mcp-cli/profiles/default/   # → cookies.json  metadata.json
```

## Installer: "the remote command … did not finish within N minutes"

A command on the VPS stayed hanging beyond the ceiling (two hours by default). The installer stops
waiting for it and closes the channel, but without a terminal the remote process receives no signal:
it may still be alive. Log in to the VPS, look at what it is doing (network, disk, a stuck
`apt`) and, if needed, stop it; then rerun the installation. For a genuinely long build raise
the ceiling with `VPS1777_INSTALLER_CMD_TIMEOUT_S` (seconds) on the PC you launch from.

## Deploy: "The SSH key of <IP> is DIFFERENT from the one seen last time"

**What you see.** `deploy.sh` (or the graphical installer) stops at the connection test and asks for confirmation;
without a terminal it exits with "machine key changed and not confirmed".

**Why.** On the first connection the VPS's key is remembered. If on a later run it is different,
there are two cases: you reformatted or reinstalled the machine (normal), or someone has put themselves between you
and it, right where the root password travels. Up to 0.98.2 the remembered key was removed on every
run and the second case went by silently.

**What to do.**
- You reformatted it yourself: answer yes to the question. Without a terminal: `VPS1777_NUOVA_CHIAVE_HOST=1 ./deploy.sh …`.
  The graphical installer has the corresponding checkbox.
- You did not touch it: stop. Check from the provider's panel that the address still belongs to your
  machine and compare the key fingerprint from the panel's console (`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`)
  with the one `ssh` shows you. If they do not match, do not enter the password.

## Tailscale Funnel does not activate (URL stays HTTP on :8080)

This is the most common case on the first deploy. The node joins the tailnet but the **HTTPS
Funnel does not start** → the installer leaves the fallback `http://<IP>:8080`.

Almost always the cause: the **account-level prerequisites** are missing (the auth-key
does NOT carry them). All three are needed:

1. **MagicDNS** enabled — [admin → DNS](https://login.tailscale.com/admin/dns)
2. **HTTPS Certificates** enabled — same DNS page
3. **`funnel` attribute in the ACL** for `tag:vps1777` (the installer writes it itself if you give it an **OAuth client** with `policy_file` scope; see [INGRESS.md](INGRESS.md))

> **Architecture note**: Tailscale runs **on the host** (systemd service), not in a
> container. (Historically it was a Docker sidecar, abandoned because of bugs in
> containerboot and the shared netns.) So the commands below are `tailscale ...`
> run directly on the host, not `docker exec`.

Diagnosis (the installer fails **right away**, at STEP 3, if the OAuth provisioning does not work):

- **`l'OAuth client NON è autorizzato al tag tag:vps1777`** / `requested tags [tag:vps1777] are invalid or not permitted` → the OAuth client does not have that tag assigned. **FIX**: recreate the OAuth client and in the `auth_keys` scope **select `tag:vps1777`** in Tags (see [INGRESS.md](INGRESS.md)). This is the most common error.
- `token fallito` → wrong Client ID/Secret.
- `ACL non aggiornata … policy_file` → the OAuth client lacks the `policy_file` (write) scope.

If instead the node joins but the Funnel does not start, on the VPS (host):
```bash
tailscale funnel status     # cosa è pubblicato
tailscale serve status      # mapping serve → 127.0.0.1:8080
tailscale status            # login / DNSName del nodo
sudo journalctl -u tailscaled --no-pager | tail -40   # errori cert/funnel
```
If needed, reactivate by hand with **a single command**, as the installer does:
```bash
sudo tailscale serve reset && sudo tailscale funnel --bg --https=443 http://127.0.0.1:8080
```
Do not separate `serve` and `funnel`: `tailscale serve --https=443 …` followed by
`tailscale funnel 443` makes "443" be read as the destination, overwrites the mapping and the
Funnel answers 502.
- `Funnel not available; "funnel" node attribute not set` → the nodeAttr is missing in the ACL.
- errors about `cert`/`HTTPS` → the **HTTPS Certificates** toggle is missing (admin → DNS).
- `tailscale status` says `Logged out` and the installer printed "! Login Tailscale non
  completato" (or STEP 5 did not print "✓ Nodo Tailscale") → the auth-key did not
  arrive or is not valid (OAuth provisioning failed at STEP 3): see "Tailscale: the node
  is not authenticated".

## Archive MCP finds nothing (`search` returns empty)

Cause: the archive starts out empty — no DB uploaded, or none in the place where
archive-mcp looks for them.

Diagnosis: the SQLite DBs live in `/var/lib/archive/db/` (volume `archive-data`),
one `<name>.db` per archive; archive-mcp discovers them by itself in there.
```bash
docker compose exec archive-mcp ls -l /var/lib/archive/db/
# vuoto = nessun DB caricato: i tool rispondono vuoto, ed è lo stato normale all'inizio
```

Solution: upload the data from the gateway's `/admin/archive` page (a `.db` goes in
immediately; other formats go through the queue, and the DB appears when their job in
"Uploads" is "done") or with `vps1777 archive-ingest` ([CLI.md](CLI.md)). Formats and
paths: [ARCHIVE.md](ARCHIVE.md).

## Archive: the upload stays "queued" ("nobody picked it up")

Since 0.84 `/admin/archive` does not index by itself: it puts the file in the queue
(`onboarding/ingest_coda/`) and it is processed on the host by `vps1777-ingest.path`, which launches
`vps1777 ingest-coda` (the compose service `ingest`). If after three minutes nobody has
picked it up, the page says so in "Uploads".

A job that the CLI has seen but that is waiting for the archive lock is not stuck, and the
page does not report it that way: it says "waiting its turn: indice-notturno is working
on the archive" (or another `archive-*`). It starts by itself as soon as the archive is free; the
queue's unit has a ceiling of 12 hours, which covers the wait and a long job.

Diagnosis, on the host:
```bash
systemctl status vps1777-ingest.path
journalctl -u vps1777-ingest --no-pager | tail -30
```
Fix: `sudo systemctl enable --now vps1777-ingest.path`. To empty a stuck queue by hand,
from the repo root as the operator user: `vps1777 ingest-coda`. The outcome of
each job stays in "Uploads" (`onboarding/ingest_esiti/`).

## Archive: "killed by the job's memory ceiling (2g)"

The `ingest` job has a 2 GB ceiling (`mem_limit` in `compose.yaml`), and an export is
loaded entirely into memory (3.4 to 4 times the file): beyond ~500 MB the job dies, not
the gateway. Fix: split the export, or index it on your PC and upload the ready-made `.db`
from `/admin/archive` (drop-in, without the queue).

The database it was writing to **loses nothing**: an upload is a single write, and
if it dies halfway it goes back to how it was before. However the mark of the interrupted write remains next to it,
and as long as it is there the archive (which only reads) skips that database in searches. Since 0.98.6
the `ingest` service removes it by itself, right after the dead job and at the start of every later
job, and the outcome in "Uploads" says so. By hand:
`docker compose --profile ingest run --rm -T ingest risana` (it prints which databases it put
right; it exits 1 if one is not healthy, and then you move to restoring from backup).

## A service restarts by itself (memory ceiling)

The services have a memory ceiling where the peak has been measured (`mem_limit` in
`compose.yaml`, since 0.68; the gateway since 0.84): gateway 512m, archive-mcp 2g without
swap, nb1777-mcp 512m, nb1777-bot 256m, ocr 1g, the jobs `indice-notturno` 1300m and `ingest` 2g.
Whoever exceeds it is killed (exit 137) and `restart` brings it back up.

Diagnosis:
```bash
docker inspect -f '{{.State.OOMKilled}} {{.State.ExitCode}} {{.RestartCount}}' vps1777-<servizio>-1
```
`true 137` means killed by the ceiling. The ceilings come from measured peaks: an exceeded one is
a new data point, report it with an issue.

## claude.ai connector does not authenticate (Tailscale)

Cause: `PUBLIC_BASE` is empty in `.env` because the `*.ts.net` URL is only known after the Tailscale login. The OAuth issuer points to loopback and claude.ai does not complete the flow.

Fix (after Tailscale is logged in and you have the URL):
```bash
ssh <user>@<vps>
sudo -u vps1777 -i
cd vps1777
# Sostituisci con il tuo URL .ts.net reale
sed -i 's|^PUBLIC_BASE=.*|PUBLIC_BASE=https://vps1777.<tuo-tailnet>.ts.net|' .env
docker compose -f compose.yaml -f compose.ingress.tailscale.yaml -f compose.ops.backup.yaml \
  --profile ingress.tailscale --profile ops.backup up -d
# -f/--profile delle feature: quelli di VPS1777_FEATURES nel .env (backup è il default;
# se l'hai tolto, togli i suoi due) — vedi «Ricreare il gateway dopo un cambio del .env»
```

## claude.ai connectors after a reinstall: the old ones are doubly dead

After a format/reinstall the existing connectors on claude.ai **will never
work again on their own**, for two independent reasons: the `GATEWAY_SECRET` is
regenerated (the connector URL contains it) and, if the Tailscale device was
recreated, the hostname may also have changed (e.g. from `vps1777-1.…` to
`vps1777.…`). "Reconnecting" is not enough: on claude.ai they must be **recreated** (or
updated) with the new URL printed by the installation. Seen during the acceptance test on a
clean machine on 27/08/2026.

## "Authorize" on the OAuth consent does nothing (Chrome, up to 0.43.1)

Symptom: login ok, the consent page appears, but clicking **Authorize** produces
nothing — no visible error (there is one, but only in the console: *"Refused to
send form data … form-action 'self'"*). Cause: Chrome applies the CSP directive
`form-action` **also to the redirect that follows the submit**, and the page's own
blocked the 302 to the OAuth client. Fixed in **0.43.2** (`H69` entry of the
register): the consent widens `form-action` to the origin of the validated
`redirect_uri`. On an earlier version the workaround is to complete the authorization
**from Firefox**, which does not apply form-action to redirects.

## The newly created `*.ts.net` URL does not resolve from the browser

Symptom: the Funnel is active and `/health` responds from other points of the network, but your
browser says "server not found" even after 30+ minutes. A possible cause, beyond
normal propagation (minutes): a public resolver that has **cached the negative
answer** requested *before* the record existed — at the 24/08 acceptance test it was Cloudflare (1.1.1.1), which was still serving the old zone while Google
(8.8.8.8) already resolved. Diagnosis: `dig @1.1.1.1 <host>.ts.net` vs
`dig @8.8.8.8 <host>.ts.net`. Fix: the public cache purge of 1.1.1.1
(`https://one.one.one.one/purge-cache/`), then also flush the local cache
(`resolvectl flush-caches`).

## Tailscale: the node is not authenticated

Cause: `tailscale up` was not run or the key was empty/invalid.

Fix (on the host):
```bash
ssh <user>@<vps>
sudo tailscale up --authkey=file:<file con la tskey-auth-…> --hostname=vps1777 --accept-dns=false
# Genera la key su https://login.tailscale.com/admin/machines/new-linux
# Poi, un comando solo (serve e funnel separati danno 502, vedi sopra):
sudo tailscale serve reset && sudo tailscale funnel --bg --https=443 http://127.0.0.1:8080
```

## Update: "update already in progress"

Cause: another update (or a rollback, or a bootstrap) is running **right now**. The lock on
`var/update.lock` is a kernel `flock`: it dies with the process holding it, so
a crash does not leave it behind. The file stays on disk, but it is not the lock —
it must not be deleted. Inside is written the last one that took it: `update` (also for rollback
and bootstrap) or `check`, with the pid and the time. The daily check (`vps1777 check`) takes the
same lock while it runs, and next to it keeps `var/check.lock`: an update that finds it there
waits for it up to two minutes (ten if it is the run re-executed by the freshly updated CLI), and if that is not enough it exits with 75 and the message "the daily
check (vps1777 check) is still running" (there is no update in progress: just retry).

Diagnosis:
```bash
vps1777 status                                                  # la riga «⚠ update in corso», se c'è
journalctl -u vps1777-auto-update --no-pager | tail -30         # l'auto-update del timer
journalctl -u vps1777-update --no-pager | tail -30              # quello del pulsante admin
tail -20 onboarding/update_journal.ndjson                       # una riga per step, di ogni update
```
The `⚠ update in corso` line of `vps1777 status` (`update_in_progress` with `--json`) lights up
only from step 10 (the point of
no return): an update still in the first steps holds the lock but does not show up there. And if
the update died after step 10, it stays written even without
the lock: it is the sign of an update interrupted halfway, not of one in progress. When no
process is active, retry. Details in [UPDATE.md](UPDATE.md).

Since 0.59.0 this case exits with **75** ("retry later") and not with 1: the units
`vps1777-auto-update.service` and `vps1777-update.service` count it as successful, and the
failure notice does not arrive on Telegram. If you see it in a script of your own, 75 means "the
lock was busy, retry" (an update, a rollback or a bootstrap in progress, or the
daily check that had not finished yet: the message says which), not "the update failed".

## `docker cp` to a container: "container rootfs is marked read-only"

Cause: the services in `compose.yaml` (gateway, archive-mcp, nb1777-mcp, nb1777-bot, ocr,
and the jobs `indice-notturno` and `ingest`) run with a read-only rootfs. nb1777-mcp since
0.58.0 (`H43`), the others from before. The overlay containers — caddy, cloudflared,
backup, portainer — do **not**: there `docker cp` works. To a read-only
container `docker cp` refuses to write, even to `/tmp`, which is a tmpfs. It writes
only inside a mounted volume (for example the gateway's `/var/lib/archive/db`).

Fix: carry the file with an `exec` that writes from the inside, on stdin:
```bash
docker exec -i vps1777-nb1777-mcp-1 sh -c 'cat > /tmp/NOME' < file-locale
```
The file is created as the service's user (`app`), who is also the one that can remove it: with
`cap_drop: ALL` root, inside the container, does not have `CAP_DAC_OVERRIDE`. Reading outwards
(`docker cp <container>:<percorso> -`) works as always. `vps1777 archive-ingest` already does
this since 0.58.0.

`/tmp` is a 64 MB tmpfs: for a bigger file write into a volume of the service
(for nb1777-mcp `/var/lib/nlm-artifacts/`), as `vps1777 archive-ingest` does: text
files into the archive volume (`/var/lib/archive/coda/`, via gateway), those to be
transcribed into `/var/lib/nlm-artifacts/ingest/` of nb1777-mcp.

## Update: digest mismatch on pull

Cause: the digests of the pulled images do not match `images.lock` in the
release bundle (corrupted release or registry tampering).

The update aborts **before** touching the stack — it is not a fault, it is the
supply-chain verification doing its job. Check the release on GitHub and
retry. See [UPDATE.md](UPDATE.md).

## Update: cosign signature verification failed ("signature required but cosign missing")

Since **v0.23.0** the **cosign** verification of the release signature is **mandatory
by default** (fail-closed): releases are always signed and the CLI tries to
install cosign by itself if it is missing. The update aborts **before** touching the
stack if the signature does not verify or if cosign is missing and cannot be installed.

Causes:
- cosign missing and not installable (network/permissions) → `verifica firma richiesta ma cosign è assente e non installabile`
- cosign downloaded but with a different fingerprint from the expected one (altered download, or an architecture without a fingerprint) → first `auto-install di cosign rifiutato: impronta …` (or `nessuna impronta per l'architettura …`), then the same error
- `.sig`/`.pem` signature missing or invalid in the bundle → `cosign verify-blob fallita`

Fix: resolve the cause (install cosign from [github.com/sigstore/cosign](https://github.com/sigstore/cosign), or check the release on GitHub). **Conscious** emergency route — you accept an unverified release, use it only if you know what you are doing:
```bash
vps1777 update --no-require-cosign          # una tantum
# oppure, persistente, nel .env:  VPS1777_REQUIRE_COSIGN=0
```
Details in [UPDATE.md](UPDATE.md).

## Update: rollback not healthy (exit 2)

The worst case: not even the rollback comes back healthy. The CLI stops without
thrashing and notifies you on Telegram. You have three safety nets:

1. local snapshot in `var/snapshot/pre-update/` (not encrypted)
2. age backup in `backups/`
3. [BACKUP-RESTORE.md](BACKUP-RESTORE.md) for disaster recovery

## Admin Update card: "stale check"

Cause: the daily timer (`vps1777-check-update.timer`) is not running or GitHub
was unreachable at the last check (no noise by design: only the badge).

Diagnosis:
```bash
systemctl list-timers vps1777-check-update.timer
journalctl -u vps1777-check-update --no-pager | tail -20
vps1777 check     # forza il check subito
```

## Mini App: the button opens an old URL ("Name or service not known")

The Telegram client may have cached a **legacy menu button** or a **Main
Mini App** configured by hand in BotFather with a host that no longer exists.
The correct menu button is set by the bot at every start (`set_chat_menu_button`
→ "Pannello" → `PUBLIC_BASE/app`).

1. Restart the Telegram client (or try from your phone): the button becomes
   "Pannello".
2. If it persists: @BotFather → `/mybots` → your bot → **Bot Settings →
   Configure Mini App** → fix or **disable** the legacy Main App.
3. Check what is on the server side:
   ```bash
   TOK=$(sudo cat /home/vps1777/vps1777/secrets/telegram_bot_token.txt)
   curl -s "https://api.telegram.org/bot$TOK/getChatMenuButton?chat_id=<TELEGRAM_OWNER_ID>"
   ```
   The `chat_id` is needed: the bot sets the button only in the owner's chat, and without
   `chat_id` Telegram answers with the default button of all chats.

## Mini App: "This Telegram account is not the gateway's owner"

`/app/auth` restricts access to `TELEGRAM_OWNER_ID` (in `.env`) — verified
**server-side**, it is not enough that the bot answers you. Check that the id is
yours (`@userinfobot`) and that the gateway sees it:
```bash
docker exec vps1777-gateway-1 printenv TELEGRAM_OWNER_ID
```
This message means that a configured id exists, but it is not yours (if it were empty
you would see "TELEGRAM_OWNER_ID missing in the server's .env", entry below): fix
`TELEGRAM_OWNER_ID` in `.env` and recreate gateway and bot with the stack's overlays, as in
"Recreating the gateway after a change to `.env`" (with `up -d nb1777-bot gateway` at the end).

## Mini App: answers `503 owner_not_configured`

Cause: `TELEGRAM_OWNER_ID` is missing in `.env`. Since **v0.22.0** the owner-only
endpoints are **fail-closed**: as long as the owner is not set the Mini App
denies EVERYONE (503) and the bot answers "Private bot." to anyone. Leaving it empty
is **not** without consequences.

Fix:
```bash
docker exec vps1777-gateway-1 printenv TELEGRAM_OWNER_ID   # vuoto = non configurato
```
Get your id from @userinfobot, put it in `.env`, then recreate gateway and bot with the
stack's overlays ("Recreating the gateway after a change to `.env`", with
`up -d nb1777-bot gateway` at the end).

The 503 has a second cause, and the panel tells them apart: with `owner_not_configured` it says
"TELEGRAM_OWNER_ID missing in the server's .env"; with `503 bot_token_not_configured` it says "The
gateway does not have the Mini App key". The `telegram_webapp_secret` key is missing (usually
a bot token put in by hand after the installation), and the fix is
`./tools/rotate-secret.sh telegram_bot_token`.

## `429` / `rate_limited` on connector or Mini App

Cause: since **v0.25.0** the public auth endpoints have a **per-IP
rate limit** (anti-burst defence). The thresholds:
- `/register` (connector DCR): 10 every 5 min
- `/token` (connector OAuth): 60 per minute
- `/app/auth` (Mini App): 20 every 5 min

With IPv6 the count is per /64 network: several devices in the same home or office
share the threshold.
- `/carica/<gettone>` (upload link): 20 every 5 min
- `/scarica/<nome>` (signed links): 30 every 5 min
- `/admin/login` login: 5 failures in 5 min → IP blocked for 15 min ("Too many failed
  attempts"; with IPv6 the /64 network is blocked, since 2026-12-20)

It is not a fault: you exceeded the threshold (burst retries, scripts, or several clients
behind the same IP). The counter is **in-memory** and resets at the **gateway
restart**. Wait for the window or restart:
```bash
docker compose restart gateway
```

## In the logs/audit the client IP is always the same (e.g. the Docker bridge IP)

Cause: since **v0.28.0** the gateway trusts the `X-Forwarded-*` headers only from
peers in `GATEWAY_FORWARDED_ALLOW_IPS` (default
`127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16` — loopback + private Docker
bridges). Behind a **custom** ingress whose IP falls outside those ranges the XFF
is ignored, and in audit/rate-limit the proxy's IP always appears instead of
the client's real one.

Fix: add your ingress's IP/subnet to `GATEWAY_FORWARDED_ALLOW_IPS` in
`.env` and recreate the gateway with the stack's overlays ("Recreating the gateway after a
change to `.env`": a bare `up -d gateway` leaves it without ingress). Do **NOT** set it to
`*`: it would reopen header spoofing (rate-limit/lockout/audit
forgeable by a public client).

## `/admin/nlm` says "nb1777-mcp unreachable"

Cause: since **v0.30.0** the gateway no longer mounts the NotebookLM profile
volume (the Google cookies are owned only by `nb1777-mcp`, see
[SECURITY.md](../../SECURITY.md)). To show the status — and to install an
uploaded profile — the gateway **asks `nb1777-mcp`** on the internal network. If
that service is down or does not respond, the gateway says so instead of lying
by claiming that the profile is not there.

Fix: look at `nb1777-mcp`.
```bash
docker compose ps nb1777-mcp
docker compose logs --tail 50 nb1777-mcp
docker compose up -d nb1777-mcp
```
If the service is up but the response is still an error, check that it has the
shared secret mounted (`GATEWAY_SECRET_FILE`): without it, the internal endpoints
deny everything (fail-closed).
```bash
docker exec vps1777-nb1777-mcp-1 sh -c 'test -s /run/secrets/gateway_secret && echo secret ok || echo SECRET MANCANTE'
```

## Full reset (you lose data)

```bash
docker compose down -v --remove-orphans   # -v cancella i volumi; --remove-orphans
                                          # prende anche l'ingress, che sta in un
                                          # overlay e senza resterebbe acceso
# the volumes of the overlays, which `down` does not know
docker volume ls -q --filter label=com.docker.compose.project=vps1777 | xargs -r docker volume rm
rm -f secrets/*.txt .env && rm -rf backups/   # secrets/README.md è del repo: resta
./setup.sh                   # ricominci da capo
```
