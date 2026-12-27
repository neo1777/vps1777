> English translation of [docs/OPS.md](../OPS.md). The Italian page is the source.

# Ops — vps1777

Basic hardening (automatic) and **optional** operating profiles.

## Basic hardening (done by the installer)

During deploy, `step_prepare` applies a minimal, **safe** hardening on the host:

- **`unattended-upgrades`** — automatic security patches (writes `/etc/apt/apt.conf.d/20auto-upgrades`, enables the service).
- **`fail2ban`** — blocks SSH brute-force attempts (bans IPs with too many failed logins; it does not touch anyone who authenticates correctly).

> **Why we do NOT disable password/root login over SSH.** The installer connects
> by **password** and reconnects after the test reboot always by password:
> disabling `PasswordAuthentication` or `PermitRootLogin` *during* the deploy
> would lock you out. It is hardening to do **by hand afterwards**, once your SSH key
> has been uploaded:
> ```bash
> ssh-copy-id <user>@<IP_VPS>            # carica la tua chiave
> # poi sulla VPS, in /etc/ssh/sshd_config.d/99-hardening.conf:
> #   PasswordAuthentication no
> #   PermitRootLogin prohibit-password
> sudo systemctl restart ssh
> ```
> Do it only after verifying that key login works.

## The declared features — what a reinstall reproduces (and why nothing gets lost)

The operating functions of vps1777 (nightly backup, safe auto-update, Portainer, the
Caddy DNS-01 certificate) are
**declared**, not switched on by hand once and then forgotten. The declaration lives in
a line of the VPS `.env`:

```
# il default: backup + auto-update sicuro
VPS1777_FEATURES=backup,autoupdate
```

The installation reads this line and turns on the matching features, on every path:
the graphical installer, `deploy.sh`, the bootstrap and `setup.sh`, which since 29/09 also starts the
feature overlays (`compose.ops.backup.yaml` with the `ops.backup` profile) on the first run.
Before, the backup only started at the first update. So a reinstall of the VPS does not start over
"naked": it reproduces the declared features. Update and rollback also re-read the whole line:
they derive from it the compose profiles (`backup`, `portainer`) for the `up` they perform, and since 29/09
they turn the auto-update timer on or off according to the line. The other units they
reinstall and leave their enablement as it is (an operator may have switched one off on
purpose), except `vps1777-ingest.path`: since 0.84.0 it is how `/admin/archive`
indexes uploads, and update and rollback always switch it back on. The graphical installer ends with a **report** that
lists them (and `deploy.sh` with an equivalent block):

```
✓ Feature attive: backup=ON · auto-update sicuro=ON · portainer=OFF
```

> **Why this line exists — and it is the heart of "not losing functions".** Before v0.38.0
> these were **opt-in** profiles: switched on by hand, and a reformat of the VPS lost them **silently** — no
> document lied, but the function disappeared. It really happened
> with auto-update: demoted on July 4, the replacement built on the 17th, and for two weeks the VPS did not
> auto-update without anyone noticing.
>
> The cure is not "remembering better" (the memory of whoever installs, or of a work session,
> dies). The cure is **declared state**: if a feature is missing, either it was **not declared** (and the
> report shows it), or it is a **bug: the reinstall did not honor the declaration** — never
> "we forgot". `VPS1777_FEATURES` is to the VPS what the **feature ledger**
> (`features.yaml`, verified in CI) is to the repo: the memory that outlives whoever writes it.

To change the features, today, there are two steps and you need both:

1. **Edit `VPS1777_FEATURES`** in `.env`: it is what the next reinstall will reproduce.
2. **Apply the change now**, if you do not want to wait for the next update:
   - `autoupdate` — `sudo systemctl enable --now vps1777-auto-update.timer` to
     turn it on, `sudo systemctl disable --now vps1777-auto-update.timer` to turn it off
     (they are among the commands the operator can run with sudo, see "What the operator can do
     with sudo" below). Without this step the timer stays
     as it was until the first update that really installs or the first rollback, which
     realign it to the `.env` line.
   - `backup`, `portainer` — they are compose profiles: the CLI adds them to the `docker compose`
     of update and rollback, so they come in at the next update **that really installs** (when
     the version is already current `vps1777 update` answers "already up to date" and does not touch the
     stack). To turn them on right away, use the command in the [Optional
     profiles](#profili-opzionali) section; to turn one off, `docker rm -f vps1777-backup` (or
     `vps1777-portainer`): removing the file from the command does not stop a container that is already running,
     it leaves it there as an orphan.
   - `caddy-dns01` — the Caddy certificate via DNS-01 (Cloudflare), only with
     `INGRESS_PROFILE=ingress.caddy`: with another ingress the CLI **refuses** to
     build the compose as long as the line is there. It has no profile of its own — it redefines the
     `caddy` service — and wants the token in `secrets/cf_api_token.txt`. To apply it
     right away, use the command in [INGRESS.md](INGRESS.md) §DNS-01 (`up -d --force-recreate caddy`).

Only the installation prints the report: after a manual change, the real state is told by
`systemctl list-unit-files 'vps1777-*' --state=enabled` and `docker ps` — **absence speaks**
there too.

> ⚠️ **Not a declared feature: `vps1777-indice-notturno.timer`.** The nightly
> update of the semantic search index is switched on by hand
> (`vps1777 indice-notturno --abilita`, see [UPDATE.md](UPDATE.md)) and is not in
> `VPS1777_FEATURES`: a reinstall does **not** switch it back on. After a reinstall it must be switched on again.

## Updates — safe auto-update (default) + on-demand

Since **v0.38.0** the update is **automatic and safe by default**, and it also remains
manual whenever you want. Three pieces, one engine (`vps1777 update`, with backup + signature/digest
verification + migrations + 180s health-gate + **automatic rollback**):

| when | who does it | what it does |
|---|---|---|
| **every day, on its own** | `vps1777-auto-update.timer` → `.service` | applies the safe update **without you doing anything**, but only a release published **at least 48 hours ago** (quarantine, see [UPDATE.md](UPDATE.md)); the installation turns the timer on if the `autoupdate` feature is declared (`VPS1777_FEATURES`, default yes) |
| **every day, notifies** | `vps1777-check-update.timer` | **checks and notifies** on Telegram ("update available"), does not apply |
| **when you want** | CLI `vps1777 update` or admin button → **Update** tab | applies **on-demand**, same safety net |

> **Safe** means one precise thing: every application does **backup + snapshot** first,
> verifies the **cosign signature** and the **digest**, applies the **migrations**, and if the stack does not
> come back healthy within 180s it does an **automatic rollback** to the previous version (images
> and managed files), and also restores the data from the snapshot when the update had
> run a migration that modifies them. This is the difference
> with Watchtower (removed in 0.67.0, see below): the safe auto-update is NOT "pull and
> restart and hope".

> **Declared default, not remembered.** The safe auto-update is ON by default because
> `autoupdate` is in `VPS1777_FEATURES` (`.env`). A reinstall **reproduces** it — it does not
> vanish silently. To turn it off you need the two steps above: remove `autoupdate` from
> `VPS1777_FEATURES` (so the next reinstall does not turn it back on) **and**
> `sudo systemctl disable --now vps1777-auto-update.timer` (so it turns off now, without
> waiting for the next update or rollback, which would turn it off anyway by reading the line). Check: `systemctl is-enabled vps1777-auto-update.timer` →
> `disabled`.

Log: `journalctl -u vps1777-auto-update -u vps1777-update -u vps1777-check-update`.

## Optional profiles

They are activated by adding the override file + the `--profile`. Example with Tailscale:

```bash
docker compose -f compose.yaml -f compose.ingress.tailscale.yaml \
  -f compose.ops.portainer.yaml \
  --profile ingress.tailscale --profile ops.portainer up -d
```

> **Third-party images — digest-pinned.** The non-vps1777 images used in the composes
> (`caddy`, `cloudflared`, `portainer`)
> are **pinned to the digest** (`tag@sha256:…`): not a `latest` that changes under your feet.
> Every Monday `.github/workflows/immagini-di-terzi.yml` compares each digest with the one the
> registry serves that day and, once it is more than 30 days behind, opens an issue; the update is
> made by hand, in a PR, after trying the new image. Dependabot does not read the
> `compose.ingress.*`/`compose.ops.*` overlays, and Renovate is configured but not installed (see
> [SECURITY.md](../../SECURITY.md), Supply-chain).

### `ops.portainer` — visual dashboard for containers

[Portainer CE](https://www.portainer.io/) provides a web UI to view/manage
containers, stacks, logs and volumes.

- **It is not exposed to the internet**: it is published **only on `127.0.0.1`** of the VPS.
  You reach it via an **SSH tunnel** from your PC:
  ```bash
  ssh -L 9443:127.0.0.1:9443 <user>@<IP_VPS>
  # poi apri https://localhost:9443 → al primo accesso crei l'utente admin
  ```
  > For security Portainer **blocks the creation of the admin** if you do not do it
  > within a few minutes of the container starting. If it tells you "timeout", restart it:
  > `docker restart vps1777-portainer` and reopen the tunnel right away.
- It mounts the Docker socket (it needs it to manage the containers): this is the reason
  why it is **never exposed to the internet**. The public gateway stays without the socket;
  Portainer is a separate, local admin tool. Since 0.98.71 it sits
  only on `gestione`, where there is no other container: a bridge network with masquerade turned off, which only serves to publish
  the port on the loopback (from an internal Docker network nothing gets published). From there connections
  to the Internet do not get back; external names do resolve, though. Tested on 06/12/2026 on a
  real machine: through the tunnel it answers, from outside without the tunnel the connection is refused.
- **Watched by the host**: the image contains only the binary, so it has nothing to build
  a healthcheck with. With the `portainer` feature declared, `vps1777 check` (the daily
  timer) runs `tools/portainer-vivo.sh`, which queries
  `https://127.0.0.1:9443/api/system/status`: if it does not answer it writes it to the log and sends a
  Telegram notification, and another one when it comes back. By hand: `bash tools/portainer-vivo.sh` (exits 0
  if it answers, 1 if it does not answer, 2 if it could not look).

### Watchtower — **removed in 0.67.0**

Watchtower (profile `ops.autoupdate`, with its own overlay) was the original auto-update:
it pulled and restarted the containers on every new tag, **without** backup, migrations, health-gate
or rollback. Demoted on 04/07/2026, it was **removed in 0.67.0**: the image
`containrrr/watchtower` is archived upstream (last release v1.7.1, November 2023) and
mounted the Docker socket, that is root access to the host, on an image that nobody patches anymore.
Its place is taken by the **safe auto-update** (the timer above), on by default.

**If you had it active:**

- `vps1777 update` at 0.67.0 **stops and removes** the `vps1777-watchtower` container
  (it says so in the log, at step 11). You do not need to do anything beforehand.
- If `.env` still has `watchtower` inside `VPS1777_FEATURES`, the CLI commands that
  talk to the stack (update, rollback and the others that build a `docker compose`)
  remind you of it and ignore it: **remove it** from the line. If you wanted automatic updates,
  leave (or add) `autoupdate`.
- Did you update without the CLI and the container is still up? `docker ps -a --filter
  name=vps1777-watchtower`, then `docker rm -f vps1777-watchtower`.

### `ops.backup` — age-encrypted volume backup

See [BACKUP-RESTORE.md](BACKUP-RESTORE.md).

The `backup` container **does not mount `docker.sock`** and **does not install `docker-cli`**
(finding H13): mounting the socket would give a service container root-equivalent
control of the host. The data volumes are instead mounted in it **directly
read-only** under `/volumes/<nome>` and `backup.sh` tars them from there
(`BACKUP_VOLUMES_DIR`). The same `backup.sh` remains *dual-context*: on the **host**
it dumps via `docker run`, **inside the container** it uses the direct mounts. With the `ingress.caddy`
profile there are also `caddy-data`/`caddy-config`: the container does not mount them
(the overlay applies to every ingress), but the backup from the host — `./tools/backup.sh` by hand
and the one done by `vps1777 update` — takes them, because it asks Docker for the volumes with
the project label and merges them with those of `compose.yaml`. If they are missing, Caddy gets the
certificates again by itself at startup.

The image belongs to the project (`vps1777-backup`, `services/backup`): `age`, `bash`, `zstd` and
`sqlite` are already inside, the container has no network and its rootfs is read-only (H82). The dumps,
before they are encrypted, live in the `backup-tmp` volume: it is emptied at every start and at every
run, and no backup saves it. A backup started by hand in the container while another one is running
waits for it (one hour at most).

## Combining profiles

Profiles are independent and can be combined. Add more `-f compose.ops.*.yaml`
and more `--profile ops.*` to the same command.

## What the operator can do with sudo

The operator user (by default `vps1777`) has no password and is not in the `sudo` group. With
`sudo` it can run only what the CLI uses to install and update itself:

- `install` of the CLI into `/usr/local/bin/vps1777`, of cosign into `/usr/local/bin/cosign`, and
  of the `vps1777-*` units into `/etc/systemd/system/`;
- `systemctl daemon-reload`, and `systemctl enable|disable --now` of the `vps1777-*` timers and paths;
- `chown -hR` to itself of the product's `onboarding`, `var`, `backups` and `releases` folders.

Anything else (`sudo systemctl stop ssh`, `sudo chown` on `/etc`, `sudo install` elsewhere) is
denied. The rules are in `/etc/sudoers.d/90-<operatore>` and are written by
`tools/sudoers-operatore.sh`.

**It is not a boundary.** The operator remains equivalent to root: it is in the `docker` group and can
install a `vps1777-*` unit written by itself. The rules remove the mistake and the simple abuse.

**On a machine installed before 0.98.8** the rules are still the broad ones (the three
commands, with any arguments) and the operator is in the `sudo` group. To tighten them, as root,
after updating to at least 0.98.8:

```bash
sudo bash /home/vps1777/vps1777/tools/sudoers-operatore.sh --installa vps1777 /home/vps1777/vps1777
sudo -u vps1777 /bin/bash /home/vps1777/vps1777/tools/sudoers-tabella.sh /home/vps1777/vps1777   # deve uscire 0
```

The first command validates the rules before installing them and removes the operator from the `sudo` group;
the second proves, without running anything, that the real uses go through and the abuses are denied. With
a `sudo` older than 1.9.10 the first exits 3 and touches nothing.
