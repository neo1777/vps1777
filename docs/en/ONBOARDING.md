> English translation of [docs/ONBOARDING.md](../ONBOARDING.md). The Italian page is the source.

# Onboarding — vps1777

After `./deploy.sh`, the stack is running but "dormant": the credentials are
missing (Tailscale, bot, NotebookLM). You configure them **from the web panel**, without a terminal
(except for one final apply command).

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

From your PC, in the folder of the cloned repo:

```bash
./deploy.sh [IP_VPS]
```

It asks for the IP (if you don't pass it), the SSH user and password (empty = use your key; with a
password you need `sshpass` on the PC), the admin email, `TELEGRAM_OWNER_ID`, the ingress (for
Tailscale the hostname and auth-key, for Caddy the domain and email, for Cloudflare the tunnel
token and the public hostname), the bot token, whether to generate the admin password and, at the end, whether to
reboot the VPS to test that it comes back up at boot. The VPS requirements are those of
[INSTALL.md](INSTALL.md), with one restriction: `deploy.sh` installs Docker and the packages with
`apt-get`, so the VPS must be Debian or Ubuntu. When it finishes, the stack is up. Port 8080 of the
gateway is published **only on the loopback** of the VPS (`127.0.0.1`): it is governed by
`GATEWAY_BIND` with the Tailscale profile (`compose.ingress.tailscale.yaml`) and by
`ONBOARDING_BIND` with Caddy and Cloudflared (`compose.onboarding.yaml`). Port 8080 cannot be
reached from the Internet; at the end `deploy.sh` prints how to open the
panel in your case.

## 2. Pannello /admin/setup

How you get there depends on the profile:

| Caso | Indirizzo |
|---|---|
| Tailscale, auth-key given at deploy | `https://<host>.ts.net/admin/setup` — the Funnel is already active |
| Caddy or Cloudflared | `https://<tuo-dominio>/admin/setup` — the proxy serves HTTPS from the first start |
| HTTPS not ready yet (Tailscale without a key, certificate not issued) | SSH tunnel from your computer: `ssh -L 8080:127.0.0.1:8080 <utente>@<IP_VPS>`, then `http://127.0.0.1:8080/admin/setup` |

> With Caddy or Cloudflared, `ONBOARDING_BIND=0.0.0.0` in the `.env` on the VPS
> puts the port back on all interfaces (`http://<IP_VPS>:8080/admin/setup`): the variable is
> read when the gateway is created, so after writing it the gateway must be recreated with the overlay
> `compose.onboarding.yaml` (the same `-f` flags as your startup, plus that one, and `up -d gateway`).
> This is a declared trade-off: panel and login travel over HTTP, so
> the admin password and session pass in clear text until HTTPS is in place. Remove it
> as soon as the panel answers over HTTPS.

Log in with the admin email and the password: the deploy prints it if you run it from a terminal;
if the output goes elsewhere (a pipe, a log, an agent) it writes it to
`~/.config/vps1777/admin-password-<data>.txt`, readable only by your user, and tells you
where (H75). Copy it into the password manager and delete the file.

The panel shows **the status of the components** as traffic lights and the forms for:

| Sezione | What you enter | Where to get it |
|---|---|---|
| Tailscale Funnel | **Auth-key** (`tskey-auth-…`). You take it directly from the Keys page, or an OAuth client generates it for you (*Modalità B* in [INGRESS.md](INGRESS.md)) — but the form always takes **the key**, not the Client ID | [login.tailscale.com/admin/settings/keys](https://login.tailscale.com/admin/settings/keys) |
| Bot Telegram | token + owner id | [@BotFather](https://t.me/BotFather) + [@userinfobot](https://t.me/userinfobot) |
| URL pubblico | (optional) only for Caddy/Cloudflared with your own domain | — |

Click **Salva configurazione**. The values go into a temporary file
(`onboarding/pending.json`) on the VPS, waiting to be applied.

The **NotebookLM profile** does not go through this form: from the setup page the link
«Carica profilo NotebookLM →» leads to `/admin/nlm`, where you upload the tar.gz that
you prepare on your PC (`nlm login`, then
`cd ~/.notebooklm-mcp-cli && tar czf nlm-profile.tgz profiles/default`; details
in [INSTALL.md](INSTALL.md), Post-install).

> **NotebookLM is already active on the fly**: uploading the profile from `/admin/nlm`
> does not require `--apply`, the service reads it on the next call.

## 3. Applica

From your PC, in the repo folder:

```bash
./deploy.sh --apply
```

Before writing it shows what changes (Telegram owner and bot, public address, before and after) and asks whether that is
what you typed: if you do not recognise it, answer no. Without a terminal it stops; `--apply --yes` does not ask.

What it does (via SSH):
- validates the format of every value in `pending.json`, then writes `TS_AUTHKEY` and
  `TELEGRAM_OWNER_ID` to `.env`, the Docker secret `telegram_bot_token` and the derived
  key `secrets/telegram_webapp_secret.txt`, with which the gateway
  verifies the Mini App without having the token ([MINIAPP.md](MINIAPP.md))
- `tailscale up` with the key → derives the `*.ts.net` URL, enables the Funnel and
  checks **from this PC** that it really responds. The node name is the one written
  in the VPS `.env` by the installation; if `TS_HOSTNAME` is set on the PC that one wins,
  and if it differs it says so before renaming (the address changes too) and, once the
  node has taken the new name, writes it to the VPS `.env`
- after a successful `tailscale up` it clears `TS_AUTHKEY` in `.env`: the key is
  single-use, and the node stays in the tailnet without it (H15)
- sets `PUBLIC_BASE` to that URL (or to the one you gave in the panel)
- restarts the services with `vps1777 up` on the VPS ([CLI.md](CLI.md)): the same compose
  files and profiles that `update` and `rollback` use, so also the overlays of the
  declared features (backup, portainer, caddy-dns01). If the CLI on the VPS is from a
  version that does not have that command yet: with no overlays declared it restarts
  with the old command and says so; with overlays declared it **stops before writing
  anything** and asks you to update the VPS. If `vps1777 up` fails it stops with the
  reason, with no fallbacks. Then it runs `vps1777 check` again, so the panel shows the
  probe with the new address right away. With Caddy or Cloudflared the
  restart is without `compose.onboarding.yaml`, so port 8080 on the host closes
  completely. With the Tailscale profile the gateway stays on `127.0.0.1:8080`,
  reached only by the Funnel. If the Funnel does **not** respond, as a fallback it writes
  `GATEWAY_BIND=0.0.0.0` and port 8080 opens over HTTP on all interfaces,
  so that the machine stays reachable, and tells you so. **Closing it again is up to you**: when
  the Funnel responds, set `GATEWAY_BIND=127.0.0.1` back in `.env` and recreate the gateway
  (as long as it stays open, login and session pass in clear text)
- deletes `pending.json`
- prints the final HTTPS URL

## 4. Verifica + connector

Open `https://<host>.ts.net/admin/setup` → all traffic lights green.

Then on [claude.ai](https://claude.ai) → Settings → Connectors → Add custom connector:
```
https://<host>.ts.net/<GATEWAY_SECRET>/archive/mcp
https://<host>.ts.net/<GATEWAY_SECRET>/nb1777/mcp
```
(the `GATEWAY_SECRET` is handed over by the deploy: on screen if you run it from a terminal, otherwise
in a `600` file — with the connector URLs already composed — named by the
`RESULT_SECRET_FILE=` line (H77); OAuth login with admin email+password.)

> ⚠️ **After a reinstall** these URLs ALWAYS change (the secret is
> regenerated; and the hostname, if the Tailscale device was recreated): the existing
> connectors on claude.ai must be recreated with the new URL — they will not go back to
> working on their own. See [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

And send `/start` to your Telegram bot.

> **Updates already set up**: the installer has enabled the update channel
> (`vps1777 update` command, **Update** tab of the panel, daily check with
> Telegram notification). When a release comes out you get a notice; you update with
> one command or one click, with automatic backup and rollback. See [UPDATE.md](UPDATE.md).

## Perché questo flusso (e non tutto-web)?

The gateway runs in an **unprivileged** container: for security it has no
access to the Docker daemon or to the host secrets (a container with those powers =
root on the host, unacceptable for a service exposed to the internet).

So the separation is clear-cut and deliberate:
- **data collection** → web panel (no privileges, it only writes a file)
- **application** → `deploy.sh --apply` from your PC (it already has SSH+sudo)

It is the best security/convenience trade-off without privileged components
on the VPS.
