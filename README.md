# vps1777

> 🇮🇹 **Italiano**: [README.it.md](README.it.md) — the project's native language is Italian
> (see [Language policy](#language-policy)); this README is its English translation,
> freshness-checked in CI like every page in [docs/en/](docs/en/).

![License](https://img.shields.io/badge/license-MIT-blue.svg)
![Python](https://img.shields.io/badge/python-3.12+-blue.svg)
![Docker](https://img.shields.io/badge/docker-compose%20v2-2496ED.svg)
![MCP](https://img.shields.io/badge/MCP-streamable--http-d97757.svg)
![Status](https://img.shields.io/badge/status-pre--1.0-orange.svg)
[![standard 1777](https://raw.githubusercontent.com/neo1777/vps1777/1777-bollino/bollino.svg)](https://github.com/neo1777/vps1777/blob/1777-bollino/SOA.md)

> **A self-hosted gateway that puts your own MCP servers behind one HTTPS endpoint on a
> server you control** — OAuth 2.1 sign-in, signed updates, a graphical installer (full
> architecture in [docs/en/ARCHITECTURE.md](docs/en/ARCHITECTURE.md)).

<p align="center">
  <img src="docs/img/installatore.png" width="49%" alt="The graphical installer: a form asking for the VPS address, the SSH user and the admin email, with an Install button at the bottom">
  <img src="docs/img/pannello-aggiornamenti.png" width="49%" alt="The admin panel, Update tab: the deployed version, the latest release and a button to update">
</p>
<p align="center">
  <img src="docs/img/miniapp-notebook.png" width="30%" alt="The Telegram Mini App on a phone, Notebook tab: a list of NotebookLM notebooks">
</p>
<p align="center"><sub>The installer you fill in on your PC · the admin panel on your server · the Telegram Mini App.
Real screens, invented data (how they are made: <a href="tools/schermate/LEGGIMI.md">tools/schermate</a>). The interface is in Italian.</sub></p>

**Want to see it running before renting anything?** [Try it on your own PC in 15 minutes](docs/en/PRIMI-15-MINUTI.md):
every step timed on a clean machine, and what you cannot see locally written down.

You connect **your** MCP servers (and Telegram bots) to [claude.ai](https://claude.ai),
Claude Code and the desktop app, from one endpoint that asks for sign-in (OAuth 2.1). vps1777 puts a gateway in
front of your services — authentication, reverse proxy, admin panel, HTTPS ingress —
and grows with the plugins you add.

You install it from a **graphical UI** on your own PC (Windows / Mac / Linux): fill a
form, click **Install**, and at the end you get the HTTPS URL and the connectors ready
to paste into claude.ai. No Docker to manage by hand, no shell on the VPS.

```
┌──────────────────────────────────────────────────────────────────┐
│                                                                  │
│   claude.ai ──┐                                                  │
│   Claude Code ├──► https://<host>/<SECRET>/<service>/mcp         │
│   Mini App ───┘        │   the Mini App enters via /app/*,       │
│                        │   not via the MCP path                  │
│                        ▼                                         │
│            ┌───────────────────┐                                 │
│            │  Tailscale Funnel │  (or Caddy, or Cloudflared)     │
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
│  (FTS5 multi-DB) (NotebookLM)        (any MCP/bot)               │
│                                                                  │
│  nb1777-bot: long-poll out to Telegram, never via the gateway    │
│                                                                  │
└──────────────────────────────────────────────────────────────────┘
```

## Why

Exposing an MCP server to claude.ai usually means dealing with TLS, a reverse proxy,
authentication, a domain, and keeping it all alive across reboots. vps1777 does that
work once, properly: an OAuth 2.1 gateway in front, a free HTTPS URL via Tailscale
Funnel (or Caddy/Cloudflare if you prefer), and every new service becomes one entry in
the routing. You think about your MCP; the rest is already here.

## Installation

All you need is a **fresh Linux VPS** with an IP and a root password: **Debian 12 or 13**,
both proven by a full clean-machine acceptance test (Debian 12 on 2026-08-27, in
[docs/COLLAUDO-VERGINE.md](docs/COLLAUDO-VERGINE.md); Debian 13 on 2026-11-23 and again on
2026-12-20, with the reports in [docs/collaudi/](docs/collaudi/)). Disks were unencrypted: Debian 13
with encrypted volumes, in August and on a single provider, proved unstable (see `H56` in
`security/findings.yml`). Three ways, same repo.

> 💻 **Before renting one, run it on your own PC.** All three ways below need a real
> machine with an IP and root; the fourth doesn't. The stack runs locally on Docker —
> **from `git clone` to the admin panel, with every step timed on a clean box**, and
> with what you *cannot* see locally written down instead of hidden (public HTTPS,
> first of all): **[First 15 minutes](docs/en/PRIMI-15-MINUTI.md)**.

### 🖱 Graphical installer — zero commands (recommended)

On **your PC**:

| System | Launch |
|---|---|
| Windows | double-click `installer/launch.bat` |
| Linux / Mac / WSL | double-click `installer/launch.sh` |

A page opens in your browser (if it doesn't, open the address printed in the terminal). Type the code the terminal shows, fill the form, press **Verify
connection**, wait for green lights, click **Install**. Follow the live progress; at
the end you see the **public URL, the admin password and the connectors** to paste
into claude.ai. Details: [installer/README.md](installer/README.md) (Italian).

> **Truly cross-OS**: the engine is pure Python (paramiko over SSH) — it runs on
> **native Windows**, Mac and Linux, no bash, no WSL. The page listens on `127.0.0.1` only;
> credentials go where they are needed (the VPS, Tailscale, Telegram): where each piece of
> data goes is written in [installer/README.md](installer/README.md). The deploy **survives a page refresh**.

### 🚀 CLI — one command from your PC

```bash
git clone https://github.com/neo1777/vps1777.git && cd vps1777
./deploy.sh        # asks IP/user/password + config, does EVERYTHING over SSH
```

`deploy.sh` (Linux/Mac/WSL; password auth needs `sshpass`) prepares the VPS (Docker +
Compose v2 + hardening), transfers the repo, generates `.env` + secrets (random +
bcrypt), starts the stack, **installs Tailscale on the host and enables the HTTPS
Funnel**, reboots the VPS and verifies everything comes back at boot, then prints the
URL and the connectors.

### 🛠 Manual — on the VPS

```bash
# setup.sh prerequisites: Docker Engine + Compose v2, which setup.sh does NOT install
# (https://docs.docker.com/engine/install/), plus:
sudo apt install git curl python3 python3-bcrypt    # NOT python3-pip: PEP 668
git clone https://github.com/neo1777/vps1777.git && cd vps1777
./setup.sh                                          # interactive wizard
# if you answered "no" to "Procedo ora?" ("Proceed now?"), run the command setup.sh prints; with the
# default features (backup, autoupdate) it also loads the backup overlay, e.g.:
docker compose -f compose.yaml -f compose.ingress.tailscale.yaml -f compose.ops.backup.yaml \
  --profile ingress.tailscale --profile ops.backup up -d      # or caddy / cloudflared
```

> ⚠️ **Two things this path hits and the graphical installer does not** (measured on
> 2026-09-07 on a bare Debian 12):
> 1. **If you install as root**, `secrets/*.txt` stay `root:root` and the containers —
>    which run as UID 1000 — cannot read them: `gateway` and `nb1777-mcp` stay in
>    `Restarting`. Fix with `chown 1000:1000 secrets/*.txt`
>    ([docs/en/TROUBLESHOOTING.md](docs/en/TROUBLESHOOTING.md)).
> 2. **The `docker compose` line must run after `setup.sh`**, which writes `VPS1777_TAG`
>    into `.env`: on its own, with no `.env`, the default is `dev` and GHCR answers
>    `manifest unknown`.

For public HTTPS (Tailscale / Caddy / Cloudflare) and the prerequisites, see
[docs/en/INGRESS.md](docs/en/INGRESS.md). To hook the connectors to claude.ai and
load the NotebookLM auth, [docs/en/INSTALL.md](docs/en/INSTALL.md).

## What's inside

| Service | What it does | Internal port |
|---|---|---|
| **gateway** | OAuth 2.1 + DCR + MCP reverse proxy + `/admin/*` panel + `/app/*` Mini App | 8080 |
| **archive-mcp** | Search across multiple DBs — FTS5 and hybrid by meaning, FTS5 + vectors — of claude.ai exports, Claude Code sessions, Session Recovery bundles, Telegram exports (JSON or HTML) and plain-text documents (images read through OCR), with session cards and lineages (`get_session`, `get_stirpe`) and the reading of several messages at once (`get_many`, `precedenti`) and the delta between two snapshots (`delta`): **19 tools**. See [docs/en/ARCHIVE.md](docs/en/ARCHIVE.md) and [docs/en/RICERCA-IBRIDA.md](docs/en/RICERCA-IBRIDA.md) | 8002 |
| **nb1777-mcp** | Gemini Notebook (formerly NotebookLM) via the `nlm` CLI — **55 tools** (notebooks, sources, chat, 9 studio artifacts, doctor, canonico/memory). Also serves the **1777 memory canon** ([docs/en/MEMORIA-1777.md](docs/en/MEMORIA-1777.md)). See [docs/en/NB1777.md](docs/en/NB1777.md) | 8003 |
| **nb1777-bot** | Owner-only Telegram bot + Mini App launcher | (long-poll) |
| **ocr** | Tesseract in an internal container: the ingest's eyes (images → `[ocr]` text). The `ingest` job calls it over HTTP; nothing spawns processes | 8004 |
| **ingest** | On-demand job, not started by `up`: since 0.84.0 it indexes the files that `/admin/archive` puts in a queue, launched by `vps1777-ingest.path` with its own 2 GB memory cap, so a huge export kills the job, not the gateway. Same image as the gateway, no secrets, only the archive volume. Its sibling **indice-notturno** is the nightly incremental update of the semantic index | — |

Plus the **plugins** you add — an MCP server or a bot in a few files, without touching
the core. See [docs/en/PLUGINS.md](docs/en/PLUGINS.md).

And the **Telegram Mini App** — the mobile bridge: opens from the bot (*Pannello*
button), no password (auth via Telegram identity, owner-only server-side). RAG
questions to your notebooks from your phone, archive search, copyable connector URLs,
secret expirations, one-tap update. See [docs/en/MINIAPP.md](docs/en/MINIAPP.md).

## Updates

Images are **published to GHCR by the release CI** (cosign-signed, with SBOM): the VPS
only does `docker compose pull`, **never builds** (4GB constraint). To update:

```bash
vps1777 update      # backup → pull + digest verification → migrations → health gate
```

or one click from the **admin panel → Update tab**. When a release comes out the
Telegram bot notifies you; if the new version doesn't come up healthy, **automatic
rollback**. Full manual: [docs/en/UPDATE.md](docs/en/UPDATE.md).

And by default **it takes care of itself**: `vps1777-auto-update.timer` applies the
same update (signature verified; if the stack does not come back healthy after the update, automatic rollback to the previous version) on its own, **as soon as a release is 48 hours old** (it looks every day) — feature `autoupdate` in `VPS1777_FEATURES`, on by
default; to turn it off see [docs/en/OPS.md](docs/en/OPS.md).

## Security by design

- Backend services on `internal: true` Docker networks, **one per service**, shared only with the gateway: a compromised container cannot see the others, and **only the gateway** faces the outside. `nb1777-mcp` and the bot also have an outbound network each, with no published ports (they can reach out, nobody can reach in); the nightly index job runs with no network at all ([SECURITY.md](SECURITY.md), Italian)
- The gateway has **no** access to the Docker socket or the host filesystem
  (unprivileged container; the one exception is the bind-mounted `onboarding/` folder,
  the narrow channel through which it leaves update and indexing requests for the
  host's systemd units), **nor to the Google cookies** of NotebookLM: among the core
  services, that volume is mounted only by `nb1777-mcp`, the one that uses them (the
  backup container, always on with the default `backup` feature, also mounts it
  read-only to encrypt them, and the expiry check
  reads only their date — see [SECURITY.md](SECURITY.md)). It does see the **5 Docker
  secrets assigned to it** — `gateway_secret`, `oauth_signing_secret`,
  `admin_password_bcrypt`, `archive_desc_secret` and `telegram_webapp_secret`, the key
  *derived* from the token that it uses to verify the Mini App
  ([docs/en/SECRETS.md](docs/en/SECRETS.md)); the bot token, `telegram_bot_token`, is
  mounted only by `nb1777-bot`: a compromised gateway can read them (and with the derived
  key it can forge an `initData` for the Mini App, not speak with the bot's voice), which
  is why its perimeter is the most defended
- Sensitive secrets (passwords, signing keys, tokens) via Docker `secrets:` (files
  mounted read-only in `/run/secrets/`: with compose it's a bind-mount of the host file,
  not a tmpfs): the product's compose files do not pass them as environment variables
  (the code accepts them, for local development); the `GATEWAY_SECRET` is redacted from
  access logs
- OAuth 2.1 with PKCE + refresh; JWTs with separate `typ` (no cross-token use); bcrypt
  rounds=12; the proxy also binds the token to the **owner** (its `sub` must be an allowed
  email), and each connector is bound to one service and one permission level (read, read and
  ask, or write), chosen on the consent page and enforced by the proxy on every call; the token itself carries no audience in the RFC 8707
  sense — see [SECURITY.md](SECURITY.md)
- Mini App and bot are **owner-only fail-closed**: without `TELEGRAM_OWNER_ID` they deny
  everyone rather than open up
- Per-IP rate limiting on auth endpoints; `X-Forwarded-For` trusted only when it comes
  from a private or loopback address, where the proxy lives: a client coming from the
  Internet cannot spoof its IP
- Non-root containers (UID 1000 `app`; the backup job is the exception: it runs as root with three
  capabilities, see SECURITY.md), `cap_drop: ALL`, `no-new-privileges`, a
  **read-only rootfs** on every service in `compose.yaml` (`/tmp` is a 64 MB `noexec`
  tmpfs), healthchecks on every running service (the `indice-notturno` and `ingest` jobs, which
  start and finish, have none)
- Automatic host hardening at install: `unattended-upgrades` + `fail2ban` (security registry, entry `H45` in `security/findings.yml`)
- Updates **cosign-signed** and verified **fail-closed by default**; immutable digests
  (`images.lock`); age-encrypted backups + snapshots + **automatic rollback**
  ([docs/en/UPDATE.md](docs/en/UPDATE.md))
- CI with GitHub Actions **pinned to SHAs** + Dependabot on three fronts (actions, base
  images, Python dependencies) and a weekly check on the third-party images of the compose
  overlays; the backup key lives **off the VPS** (only
  the public recipient on the server)
- Optional visual management (Portainer) **loopback-only** + SSH tunnel — see
  [docs/en/OPS.md](docs/en/OPS.md)
- The public endpoint is HTTPS; if the Tailscale ingress does not come up at install
  time, the installers fall back to plain HTTP on port 8080 on all interfaces and say so
  on screen: a declared fallback, meant to be closed (see SECURITY.md)

All of this went through a **wall-to-wall defensive review** (July 2026): the full
hardening record, the threat model, third-party data flows and the known residuals are
in [SECURITY.md](SECURITY.md) (English overview at the top).

## Engineering culture (why this repo is different)

You can judge the code by opening the files; these are the guarantees you can't see at
a glance:

- **The feature ledger** ([features.yaml](features.yaml)): every product feature is
  declared together with its *proof* (an MCP tool that answers, a file that contains,
  a wired-up CLI command), and CI checks the picture **in both directions** — a
  feature without proof, or a proof without a feature, is a red build.
- **The documentation is guarded by tests**: the CLI reference fails CI if a command
  lacks a section and an example; cross-references between docs go through a linter;
  English translations record the hash of their Italian source and CI flags them when
  the original moves ([docs/en/MANIFEST.json](docs/en/MANIFEST.json)).
- **Over 3,300 tests across six suites**, many of them *structural guards* — each one
  born from a real incident. The [CHANGELOG.md](CHANGELOG.md) tells every guard's
  story: what bit us, and how it became a test.
- **Signed releases and an update that knows how to retreat**: fail-closed cosign
  bundles, digest-pinned images, pre-update snapshots (n and n−1), a health gate and
  automatic rollback ([docs/en/UPDATE.md](docs/en/UPDATE.md)).
- **Actionable security**: weekly Trivy scans filtered to what actually has a fix, and
  a monthly workflow that counts the vulnerabilities that already have a fix and opens
  an issue when there is something to act on — the Security tab shows what you can act
  on, not noise.
- **The 1777 memory discipline** ([docs/en/MEMORIA-1777.md](docs/en/MEMORIA-1777.md)):
  the product ships the rules by which an AI assistant judges its own memories,
  versioned and served by a tool — with the user's personal facts outside the repo,
  by construction.

## Documentation

English pages live in [docs/en/](docs/en/) and are kept honest by CI
(`tools/tests/test_traduzioni_fresche.py`): each records the hash of its Italian
source, and a moved original turns the build red until the translation catches up.

| Doc | English | Italian |
|---|---|---|
| Architecture: flows, contracts, security model | [docs/en/ARCHITECTURE.md](docs/en/ARCHITECTURE.md) | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| Step-by-step install + post-install (connectors, NotebookLM) | [docs/en/INSTALL.md](docs/en/INSTALL.md) | [docs/INSTALL.md](docs/INSTALL.md) |
| Updates: `vps1777 update`, admin button, rollback | [docs/en/UPDATE.md](docs/en/UPDATE.md) | [docs/UPDATE.md](docs/UPDATE.md) |
| Age-encrypted backup & restore, two tiers | [docs/en/BACKUP-RESTORE.md](docs/en/BACKUP-RESTORE.md) | [docs/BACKUP-RESTORE.md](docs/BACKUP-RESTORE.md) |
| The `vps1777` CLI, every command with examples (kept aligned with the code by a test) | [docs/en/CLI.md](docs/en/CLI.md) | [docs/CLI.md](docs/CLI.md) |
| The 1777 memory discipline: canon in the product (neutral), local layers `fatti`/`errata`, `vps1777 memoria` | [docs/en/MEMORIA-1777.md](docs/en/MEMORIA-1777.md) | [docs/MEMORIA-1777.md](docs/MEMORIA-1777.md) |
| Search archive: `/admin/archive`, formats, the Session Recovery bundle (`recupero/`, `sessioni`/`archi`/`memorie` tables), the 19 MCP tools, sessions and lineages, NotebookLM ingest | [docs/en/ARCHIVE.md](docs/en/ARCHIVE.md) | [docs/ARCHIVE.md](docs/ARCHIVE.md) |
| Hybrid search by meaning: the model, the vector index, its builder, incremental updates | [docs/en/RICERCA-IBRIDA.md](docs/en/RICERCA-IBRIDA.md) | [docs/RICERCA-IBRIDA.md](docs/RICERCA-IBRIDA.md) |
| Trying it locally, no VPS: timed steps, what you see and what isn't there | [docs/en/PRIMI-15-MINUTI.md](docs/en/PRIMI-15-MINUTI.md) | [docs/PRIMI-15-MINUTI.md](docs/PRIMI-15-MINUTI.md) |
| Threat model: who we defend against (A2), what we defend, what we do NOT protect | [docs/en/THREAT-MODEL.md](docs/en/THREAT-MODEL.md) | [docs/THREAT-MODEL.md](docs/THREAT-MODEL.md) |
| Public HTTPS: Tailscale Funnel / Caddy / Cloudflare | [docs/en/INGRESS.md](docs/en/INGRESS.md) | [docs/INGRESS.md](docs/INGRESS.md) |
| Adding your own MCP or bot | [docs/en/PLUGINS.md](docs/en/PLUGINS.md) | [docs/PLUGINS.md](docs/PLUGINS.md) |
| Secrets: management, rotation, backup | [docs/en/SECRETS.md](docs/en/SECRETS.md) | [docs/SECRETS.md](docs/SECRETS.md) |
| Hardening + optional profiles (Portainer, backup) | [docs/en/OPS.md](docs/en/OPS.md) | [docs/OPS.md](docs/OPS.md) |
| NotebookLM: the 55 MCP tools, studio, auth, the Telegram bot, the memory canon | [docs/en/NB1777.md](docs/en/NB1777.md) | [docs/NB1777.md](docs/NB1777.md) |
| Glossary: the project's words, two lines each: container, release, MCP tool, canon… | — | [docs/GLOSSARIO.md](docs/GLOSSARIO.md) |
| Telegram Mini App: the mobile dashboard — initData auth, endpoints, security | [docs/en/MINIAPP.md](docs/en/MINIAPP.md) | [docs/MINIAPP.md](docs/MINIAPP.md) |
| The definitive test on a wiped VPS: install, targeted checks per fix, reconciliation | — | [docs/COLLAUDO-VERGINE.md](docs/COLLAUDO-VERGINE.md) |
| Post-deploy onboarding panel | [docs/en/ONBOARDING.md](docs/en/ONBOARDING.md) | [docs/ONBOARDING.md](docs/ONBOARDING.md) |
| Troubleshooting | [docs/en/TROUBLESHOOTING.md](docs/en/TROUBLESHOOTING.md) | [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) |

## Local development

```bash
docker compose -f compose.yaml -f compose.build.yaml -f compose.dev.yaml up --watch
```

Hot reload via Compose Watch. `compose.yaml` references only published images (pull):
local builds exist only with the `compose.build.yaml` overlay (dev/CI, never in
production). Guidelines in [CONTRIBUTING.md](CONTRIBUTING.md); community pact in
[CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

## Language policy

This project is **documented in Italian by design** — engineering prose is part of the
craft here, and Italian is its native voice: code comments, tests, the CHANGELOG and
the deep docs speak it. English is provided where it matters most: this README,
[CONTRIBUTING.md](CONTRIBUTING.md), the security overview, and the key pages in
[docs/en/](docs/en/) — each one hash-pinned to its Italian source and checked by CI,
so an English page can never silently drift behind the original. For everything else,
any modern browser translates a page in one click; the tests and the ledger speak for
themselves in any language.

## Status

Pre-1.0: the core works and is **validated end-to-end on a real VPS** — installation →
Docker + Tailscale Funnel HTTPS → reboot-survival → OAuth+MCP connector attached from
claude.ai. What backs that sentence, with dates: the clean-machine tests (Debian 12 on
2026-08-27, in [docs/COLLAUDO-VERGINE.md](docs/COLLAUDO-VERGINE.md); Debian 13 on 2026-11-23
and 2026-12-20, reports in [docs/collaudi/](docs/collaudi/)) were run
**from the command line**; the cross-OS graphical installer, **native Windows** included, was
tested all the way through in June 2026, on the version of that time and without a report:
it is a test to redo. News is tracked in the [CHANGELOG.md](CHANGELOG.md) (Italian — it's
the project's engineering diary).

## License

[MIT](LICENSE) © neo1777

---

*vps1777 is the second generation of the 1777 stack: after learning that bash +
python + sudo + service-users, all intertwined, explode in non-reproducible ways, here
Docker keeps everything clean and immutable. Built by
[neo1777](https://github.com/neo1777).*
