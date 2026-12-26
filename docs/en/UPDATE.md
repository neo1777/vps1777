# Updates — vps1777

> English translation of [`docs/UPDATE.md`](../UPDATE.md). Translations are freshness-checked in CI against the Italian source (see [`MANIFEST.json`](MANIFEST.json)): if this note is red in CI, the Italian moved first.

vps1777 updates **like any ordinary piece of software**: numbered versions
([SemVer](https://semver.org)), a changelog, one command (or one click) to
update, an automatic backup beforehand, **automatic rollback** if the new
version doesn't come back healthy.

Model: **registry-pull**. Images are built and signed by CI at every release
and published to GHCR; your VPS only runs `docker compose pull`.
**No builds in production** — on a 4GB VPS, compiling the images in the middle of
an update is the perfect moment for an OOM, so it never happens.

## TL;DR

```bash
vps1777 status          # dove sono, c'è una versione nuova?
vps1777 update          # aggiorna (chiede conferma, mostra il changelog)
vps1777 rollback        # torna alla versione precedente
```

Or from the **admin panel → Update tab**: same thing, one click.
When a release comes out the Telegram bot notifies you (once only).
And if you do nothing, **it takes care of itself**: by default
`vps1777-auto-update.timer` applies the safe update on its own: it looks every
day and installs a release only once it is **at least 48 hours old** (feature
`autoupdate`, on by default; how to turn it off is in [OPS.md](OPS.md)).

## What happens during `vps1777 update`

```
lock → preflight → changelog+confirmation → bundle download (sha256 + cosign)
  → bundle unit check → CLI self-update (re-exec if it changed)
  → release secrets check → age backup + local volume snapshot
  → compose config on the bundle files → image pull → digest verification
  ── point of no return ──
  → sync managed files + systemd units → stop → migrations → start → health gate (180s)
  → ✅ outcome on Telegram        (or: AUTO-ROLLBACK to the previous version)
```

Guarantees:

- **Before touching anything**: an age-encrypted backup of the **core** tier
  (`tools/backup.sh --senza-archivio`: small volumes, secrets, config; the DB
  descriptions and roles and the theme marks are exported only by the nightly backup, see
  [BACKUP-RESTORE.md](BACKUP-RESTORE.md)) + an unencrypted local snapshot of 2 data volumes,
  `gateway-data` and `archive-data` (`var/snapshot/pre-update/`). The third, `nlm-auth`, is
  left out on purpose (`H14`): it holds the Google session cookies, and an unencrypted
  snapshot would copy them onto the host's disk — they are in the age backup,
  encrypted, and the profile can be reloaded from `/admin/nlm`. The encrypted archive has its own weekly pass from
  the nightly cron — here the snapshot covers it (see
  [BACKUP-RESTORE.md](BACKUP-RESTORE.md), "The two tiers").
  The snapshot exists because auto-rollback **cannot depend on the age key**
  (which often lives only on your PC); the latest snapshot of versions n and n-1 is
  kept, plus the most recent one (the return point, protected even if it falls outside n
  and n-1) and, always, that of the version in service (the only one `rollback --with-data`
  uses), pruned by the successful update and by the daily check (see the table at the
  bottom).
- **Supply chain**: the release bundle carries `images.lock` with the immutable
  image digests (one per service); after the pull, the local digests MUST match.
  The lock also holds the images tied to a feature: `caddy-dns01` since 01/10/2026
  ([INGRESS.md](INGRESS.md), DNS-01) and `backup` since 22/12/2026. Verification covers the
  images the active stack actually uses (it asks `docker compose config --images`), and a
  lock entry the stack doesn't use is written to the log as «non attivo — non verificato»
  (not active, not verified) instead of being required. Before, all were required, and
  with the feature off every update would have failed.
  Then the CLI writes those digests into `.env` (`VPS1777_DIGEST_GATEWAY`, `…_ARCHIVE_MCP`,
  `…_NB1777_MCP`, `…_NB1777_BOT`, `…_OCR`, `…_BACKUP`, `…_CADDY_DNS01`) together with `VPS1777_TAG`, in
  a single write, and `compose.yaml` (or the feature's overlay) uses them:
  `…/vps1777-gateway:${VPS1777_TAG:-dev}${VPS1777_DIGEST_GATEWAY:+@${VPS1777_DIGEST_GATEWAY}}`
  — the `@digest` is appended only if the variable is set.
  So even a `docker compose pull` or `up` run **by hand** in the folder runs the verified
  digest, not whatever the registry serves for the tag at that moment (`H22`). Don't edit
  them by hand: update, rollback and bootstrap write them. Empty = pin off (the tag
  remains): that's the case on a fresh install until the first update.
  The bundle's keyless signature is verified with `cosign` **by default and in
  fail-closed mode**: if verification doesn't pass — or if `cosign` is missing
  and cannot be auto-installed — the update stops. `cosign` is auto-installed
  when absent (pinned version, the binary for its architecture, installed only if its
  SHA-256 fingerprint matches the one written in the CLI: `H80`). Deliberate emergency escape hatch:
  `VPS1777_REQUIRE_COSIGN=0` in `.env` or `--no-require-cosign`.
- **`v*` tags are immutable** (H24, v0.32.0): a GitHub ruleset forbids moving
  or deleting them. This is the piece that makes everything else *trustworthy*:
  if a tag could be re-pointed, the signed bundle the update anchors itself to
  could be swapped out from under it, and the digest verification would be
  comparing the wrong thing with itself. (The `non_fast_forward` rule alone
  wasn't enough: moving a tag *forward* is a fast-forward.)
- **Automatic rollback**: if after the update the stack doesn't come back
  healthy within 180s (compose healthchecks, the gateway's `/health?deep=1` probe
  and the port reachable from the host, two rounds in a row; a container in a restart
  loop fails it at once), the VPS goes back **on its own** to the previous version — the old
  images are still local, no new download. If a migration touched the data,
  the volumes are restored from the snapshot (all-or-nothing, so the registry
  and the data stay consistent). Outcome always reported on Telegram.

## The button in the admin panel

The gateway **has no Docker privileges** (by design — see
`docs/ARCHITECTURE.md`): the *Aggiorna* (update) button only writes an **intent file**
in `onboarding/`; a systemd path unit on the host sees it in <1s and launches
the very same `vps1777 update`. The intent is validated (schema, semver, 10
minute TTL, anti-replay nonce) and **deleted before acting**. The host decides the
version: it installs the requested one only if it is the latest that GitHub, or the signed
channel, report to the host at that moment. A prerelease, a withdrawn version or any other
one is installed only from a terminal, with `vps1777 update --version`. Progress is shown in the card (the page tolerates the gateway
itself restarting mid-update); the outcome arrives on Telegram either way.

## Notifications and checks

**Three** systemd timers run on the VPS out of the box, at different cadences: two
**watch** things that age at different speeds, the third **applies**. A fourth,
optional one has nothing to do with updates and is switched on by hand (below, item 4).

**1. New releases** — `vps1777-check-update.timer`, **once a day**. It makes an
**unauthenticated** GET (authenticated only if `VPS1777_GITHUB_TOKEN` is in the environment, for
those who hit the anonymous rate limit) to `api.github.com/repos/neo1777/vps1777/releases/latest`
— **zero telemetry**: no data leaves your VPS. If there's a new version:
Telegram message to the owner (once per release) and a badge in the admin card.
If GitHub is unreachable: no noise, just a "stale check" badge. On the same round, and
before asking GitHub, the check prunes the pre-update snapshots, runs the watches
(reachability, backups, off-machine copy, disk and, if declared, Portainer: it alerts on a
change of state) and updates
`/admin/salute`: details in [CLI.md](CLI.md#vps1777-check).

**2. Secret expirations** — `vps1777-secrets-check.timer`, **daily**
(it used to be weekly: secrets age slowly, but among the entries it checks is the
cosign emergency bypass, which expires in **one day** — and a check cannot run slower
than its tightest threshold; in the normal case the noise doesn't change, because it
only notifies what is past its threshold. `RandomizedDelaySec` spreads the load,
`Persistent=true` catches up on checks missed while the VPS was off). It runs `vps1777 secrets-status --notify`: reads the mtime of the
files in `secrets/`, the age of the NotebookLM session (asked of nb1777-mcp) and whether
the cosign emergency bypass is open, writes `onboarding/secrets_status.json` (which feeds
`/admin/secrets`) and notifies on Telegram any secrets past their threshold.
The thresholds and the *why* behind each one are in
[SECRETS.md](SECRETS.md). You can run it manually any time:

```bash
vps1777 secrets-status          # a schermo
vps1777 secrets-status --notify # + notifica Telegram se qualcosa è oltre soglia
```

**3. Safe auto-update** — `vps1777-auto-update.timer`, **daily, with a 48-hour quarantine**.
This one doesn't watch: it **applies** `vps1777 update --yes`, with the entire
safety net of the managed channel (backup, digest verification, migrations,
health-gate, rollback). The installation switches the timer on if the `autoupdate`
feature is declared in `VPS1777_FEATURES` (default yes), and update and rollback
realign it to the same line: remove `autoupdate` and the first update or rollback turns
it off, put it back and it turns it on again. It's the reason the daily check can limit itself to notifying:
application already has its own safe channel. Details and how to turn it off:
[OPS.md](OPS.md).

**The 48-hour quarantine** (since 27/09/2026). The unit runs
`vps1777 update --yes --eta-minima 48`: if the latest release was published less than
48 hours ago, the run does nothing and says so in the journal ("in quarantena… riprovo
al prossimo giro"). It gives a bad release time to be **withdrawn** before a machine
installs it on its own. Withdrawing it takes **two** steps: marking it as a *prerelease* on
GitHub (the update reads `/releases/latest`, which excludes prereleases) **and re-signing the
channel** by running the `canale.yml` workflow (`gh workflow run canale.yml`, or from the
Actions page), which rewrites the pointer to the latest stable release. The first step alone
is not enough: the signed channel is refreshed right after every release and then only on
Mondays, and as long as it names the withdrawn release the automatic run **follows the
channel** (see below) and asks for it by name. Since 0.98.39 there is a guard there: if the
release the channel names turns out to be withdrawn (prerelease or draft), or is gone, the
machine **does not install it**: it stops and alerts on Telegram that the channel must be
re-signed. So the first step is enough to protect the machines; the second is what makes them
**start again**, all of them: as long as the channel names the withdrawn release the automatic
update is stopped also for those that had fallen behind and were waiting for the good stable. It applies **only** to the
automatic path: `vps1777 update` by hand, `--version` and the admin button install
right away, and they are the way for an urgent fix. An unreadable publication date
counts as "too young": when in doubt, it does not install on its own.

**A release that already rolled back is not retried on its own** (since 0.98.14). If the
automatic update to a version fails and the machine rolls back by itself, the timer does
not retry that version on later runs: it says so in the journal ("è già tornata indietro
su questa macchina… l'aggiornamento automatico non la riprova") and waits for the next
release. Before, it retried it every day, and each run stopped the services for a few
minutes and sent a new "❌" on Telegram. By hand (`vps1777 update`, `--version`) you can
retry it whenever you want; from the admin button, one day after the last rollback.

**4. Nightly index (optional)** — `vps1777-indice-notturno.timer`, **every night at
03:30** (with up to 30 minutes of random delay). The installer does not switch it on:
you turn it on with `vps1777 indice-notturno --abilita` (and off with `--disabilita`),
because it only makes sense for whoever has already built the search-by-meaning index.
It updates the indexes **that already exist**, and only for the DBs that changed after
they were built, in the compose service `indice-notturno` (profile `indice`: no
network, one CPU, a 1300 MB ceiling); a first build never starts on its own: you ask for it with `--accoda` (since 0.98.60). See
[RICERCA-IBRIDA.md](RICERCA-IBRIDA.md).

> The units have no hardcoded user or path: the CLI substitutes
> `@OPERATOR_USER@` / `@REPO@` with the real values at every update (H43). It
> was a real bug: with an operator other than `vps1777`, the expiration check
> stopped running **silently**.

## Manual rollback

```bash
vps1777 rollback              # torna alla versione precedente (solo immagini+file)
vps1777 rollback --with-data  # anche i volumi dallo snapshot pre-update
```

The default does NOT touch the data. `--with-data` restores from the pre-update
snapshot the 2 volumes it contains (`gateway-data`, `archive-data`; the NotebookLM
profile isn't there, see above): data written after that snapshot is lost — it's the
right choice only if the update corrupted the data.

The snapshot it uses is the one **of the update you are undoing**: taken before the move
from the previous version to the running one (its `meta.json` says so, with `from_version`
and `to_version`). Not "the most recent one": a failed update, or one that rolled back by
itself, also leaves its snapshot, and up to 0.98.29 the rollback took that one, that is the
data of a moment before the attempt. Before asking for confirmation the command says which
snapshot it will put back and when it was taken. If the right one isn't there (for example
after a rollback already done) **it stops without touching anything** and lists the
snapshots present; restoring a specific snapshot is in
[BACKUP-RESTORE.md](BACKUP-RESTORE.md).

If a step of the rollback fails (the data restore, the units) the command **does not stop
with the stack down**: it notes the step, brings the stack back up at the previous version,
records that as the current version and exits **2** naming the failed steps. If the data
step is the one that failed, the volumes may be left half-written (the restore empties a
volume before filling it): the command prints the exact line to put them back from that
snapshot, which stays where it is, and warns **not** to rerun `rollback --with-data` (at that
point it would go back to the new version). If writing the version into `.env` is what failed,
it says so in its own words: the stack runs the previous version but the next restart would
bring up the new one, and the recorded state stays what `.env` really says. (From 0.98.13 to
0.98.46 the data step always failed: see the CHANGELOG.)

## Migrations

If a release changes the data schema, it ships a migration
(`migrations/NNNN-slug/`) that the update applies **exactly once**, in a
one-off container with no network, before restarting the stack. Multi-version
jumps (N → N+3) apply everything missing, in order. The full contract:
[`migrations/README.md`](../../migrations/README.md) (Italian). There are no
downgrade scripts: going back = restore from snapshot/backup.

## I have an old installation (pre-update-channel)

A "legacy" installation (locally built images, no `vps1777` command) is
converted **once** with the bootstrap:

```bash
# dalla shell della VPS, utente vps1777, dentro ~/vps1777
VER=X.Y.Z   # ultima release: https://github.com/neo1777/vps1777/releases
curl -fsSLO "https://github.com/neo1777/vps1777/releases/download/v${VER}/vps1777-runtime-v${VER}.tar.gz"
curl -fsSLO "https://github.com/neo1777/vps1777/releases/download/v${VER}/SHA256SUMS"
sha256sum -c SHA256SUMS                    # verifica esplicita — mai curl|bash
mkdir -p /tmp/vps1777-bundle && tar xzf "vps1777-runtime-v${VER}.tar.gz" -C /tmp/vps1777-bundle
bash /tmp/vps1777-bundle/tools/bootstrap.sh
```

The bootstrap: full backup → installs CLI + timers → converts the compose
files to the pull model → pull + digest verification → restarts from the ghcr
containers → health-gate. Named volumes are **never touched** (`up` doesn't
recreate them; no code path ever runs `down -v`): zero data loss. If something
goes wrong, it restores the previous stack on its own (the old images remain
as a parachute until the first successful `vps1777 update`). It's idempotent:
run again, it says "already converged".

## Channels

- **stable** (default): stable releases only — `releases/latest` excludes
  prereleases, so the test `-rc.*` versions never reach you.
- **prerelease** (testing only): `VPS1777_RELEASE_CHANNEL=prerelease` in
  `.env`, or an explicit update with `vps1777 update --version vX.Y.Z-rc.1`.

## The signed channel: why the automatic update may stop

Since `0.98.13`. "Which is the latest release" is a question asked to GitHub, and the answer is
not signed. The packages are: but an old package is as authentic as a new one. Someone in the
middle, or a cache that got stuck, could answer "the latest is the one you have" for months, and
the machine would stop receiving fixes without anything turning red.

That is why `canale.json` exists: a small file saying "the latest stable is X, signed on,
**expires on**". A workflow of the repository (`.github/workflows/canale.yml`) writes and signs it
every week, with a 45-day life, and publishes it on the
`canale-firmato` branch of the repository (one file, with the signature inside). The signature is the same kind as the packages': no keys, bound to the identity of that
workflow.

**What your machine does.** Only the **automatic** update (the daily timer) checks it, on every
pass, even when there is nothing to install:

- channel signed and not expired → it goes on as always. If the channel names a newer release than
  the one GitHub answered, it follows the channel.
- channel **expired**, missing, or with a signature that does not verify → **it stops and warns
  you on Telegram**. It installs nothing by itself until the channel is valid again.
- channel valid but the release it names is **withdrawn** (prerelease or draft) or gone →
  **it stops and alerts you** the same way: the channel must be re-signed (since 0.98.39).

The **manual** update (`vps1777 update`, or the button in the panel) does not look at the channel:
whoever decides to update has already chosen, and packages are still verified as before. With
`VPS1777_RELEASE_CHANNEL=prerelease` (testing only) the signed channel is not consulted.

**If you get the warning.** It almost always means the weekly workflow has not run for more than
a month and a half: look at the project's releases page. If there is a new version there and you
trust it, `vps1777 update` installs it. `vps1777 status` shows the channel as seen on the last
pass; `vps1777 canale-verifica var/canale/canale.json` redoes the check on the downloaded file.

**What it does not cover.** It does not replace package verification and it has no key rotation
or revocation (there are no keys). It is the idea of TUF's "timestamp" and of apt's `Valid-Until`
reduced to one file: if more were ever needed, the way is TUF, not a second home-made system.

## What about Watchtower?

**Removed in 0.67.0.** The `ops.autoupdate` profile (Watchtower) bypassed backups,
migrations, health-gate, changelog and rollback, and its image is archived upstream.
The update to 0.67.0 stops and removes the `vps1777-watchtower` container if it finds
it (step 11, with a line in the log). If `VPS1777_FEATURES` still names `watchtower`,
the CLI says so in the commands that talk to the stack (update, rollback and the others
that build a `docker compose`; not `status` without `--probe`) and ignores it: remove it
from `.env`. Automatic
updating is the `autoupdate` feature (the timer, with quarantine and the safety net).

## Files and state (where everything lives)

| What | Where |
|---|---|
| Deployed version | `.env` → `VPS1777_TAG` (written ONLY by update/rollback/bootstrap/installer) |
| Channel state (previous, history, nonce…) | `var/state.json` (`var/` directory in 0700) |
| Staged releases (bundle + rollback-files) | `releases/vX.Y.Z/` (kept: current + previous) |
| Pre-update snapshots | `var/snapshot/pre-update/` (kept: the latest of the last **2 versions** — n and n-1 —, the most recent one and always that of the version in service; the rest is pruned immediately. Owner decision of 29/08: the old 72h+3-versions rule didn't look at the WEIGHT, and 7 releases in 36h × 10 GB volumes filled the disk) |
| Check / intent / progress state (for the admin card) | `onboarding/update_{status,pending_update,progress}.json` |
| Step history (one line per step, successful and overnight updates included; last 2,000 lines) | `onboarding/update_journal.ndjson` — `tail -n 20 onboarding/update_journal.ndjson` |
| Migration registry | volume `gateway-data` → `state/migrations.json` |
| Updater logs | `journalctl -u vps1777-auto-update -u vps1777-update -u vps1777-check-update` (the timer's automatic run writes to the first one) |

## Quick troubleshooting

- **"update già in corso"** — there's a lock (`var/update.lock`): another update,
  rollback or bootstrap is at work. (The daily `vps1777 check` uses the same lock, but
  doesn't cause this message: the update waits for it up to two minutes (ten if it is the run
  re-executed by the freshly updated CLI), and if that is
  not enough it exits with 75 saying «il controllo giornaliero (vps1777 check) sta ancora
  girando»; the button click isn't lost, the update starts again by itself. The exception
  is the run re-executed by the freshly updated CLI: there the button's request has already
  been consumed, and if it exits 75 after the ten minutes you are left with the new CLI and
  the previous stack until you run `vps1777 update` again (or press the button again, or
  the timer comes round). The check, in turn, waits for an update in progress.) The CLI exits with **75** (`EX_TEMPFAIL`, "try
  again later"), which the update units count as success (`SuccessExitStatus=75`): a
  timer run that runs into an update in progress doesn't send a false "failed" on
  Telegram. If it's a leftover from a crash: `vps1777 status` shows the line
  `⚠ update in corso` (`update_in_progress` with `--json`); no active process → run `vps1777 update` again: before anything else
  it closes the update left halfway, and that run ends there. If the tag is already the new
  one and the stack is healthy it records it as successful (exit 0); otherwise it goes back
  to the previous version (exit 1; 2 if manual intervention is needed), restoring the data
  from the snapshot only if the stack was down. To install, run it once more. The lock is
  per-process.
- **Digest mismatch on pull** — something doesn't add up between the registry
  and the release (attack or corrupted release): the update aborts BEFORE
  touching the stack. Check the release on GitHub and retry.
- **Rollback not healthy (exit 2)** — the CLI stops without thrashing and
  writes to you on Telegram. You have: the snapshot in `var/snapshot/pre-update/`,
  the core age backup in `backups/` (and the archive one in `backups/archivio/`),
  and `docs/BACKUP-RESTORE.md` for disaster recovery.
