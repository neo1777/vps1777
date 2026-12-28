# Backup & Restore — vps1777

> English translation of [`docs/BACKUP-RESTORE.md`](../BACKUP-RESTORE.md). Translations are freshness-checked in CI against the Italian source (see [`MANIFEST.json`](MANIFEST.json)): if this note is red in CI, the Italian moved first.

Strategy: age-encrypted backups of volumes + secrets, in `backups/`, on **two tiers**
separated by the nature of the data — because 99.99% of the weight is regenerable and
0.01% is not.

## The two tiers (since `0.43.13`)

| Tier | What it contains | When | Retention | Where |
|---|---|---|---|---|
| **core** | all volumes **except** the archive (`gateway-data`, `gateway-uploads`, `nlm-auth` — which since v0.44.0 also carries the local layers of the 1777 memory, `memoria-1777/{fatti,errata}.md` —, `nlm-artifacts`, …), `secrets/`, `.env` + compose + `ingress/`, and **the `description` files of the archive DBs** (`descrizioni/<db>.txt`) | **every night** (03:00 UTC) and on every `vps1777 update` | 7 distinct dailies + 4 weeklies + last 3 versions | `backups/vps1777-<ts>.tar.age` |
| **archive** | only the archive volumes (`archive-data`: the FTS DBs), **compressed** before encrypting | **every 7 days** (from the nightly cron, when due) | the last **2** copies — n and n-1 | `backups/archivio/vps1777-archivio-<ts>.tar.age` |

> **Why two tiers** — measured on 29/08/2026 on the VPS: one backup weighed 9.7 GB, and
> 9.7 GB was `archive-data` alone. The archive DBs are **regenerable** from the
> bundles/exports the owner keeps off the VPS (re-ingest ≈ 2h); everything else —
> users, OAuth clients, audit, NotebookLM profile, secrets — weighs 250 KB and is
> **irreplaceable**. We were paying 9.7 GB a night to protect 250 KB (≈ 70 GB at steady
> state on a 118 GB disk). What re-ingest does **not**
> regenerate is the hand-written DB cards. The `description` (`set_description`) travels
> every night in the core for this reason, in `descrizioni/<db>.txt`. Since 0.87.0 the
> **`ruolo`** (`set_ruolo`, since #278) does too, in `ruoli/<db>.txt`: before, it lived only
> inside the DB, and after a re-ingest from the sources a `riservato` DB went back to
> `non dichiarato` and entered the default search perimeter. Since 0.94.0 the topic map's marks do too, in `temi/`.
> Owner decision: *«basta n, n-1 per paranoia… dobbiamo
> farci stare quel che serve»* ("n, n-1 is enough for paranoia… we have to fit what we
> need"). Between one archive backup and the next the net is double: the sources off the
> VPS + the pre-update snapshot (`var/snapshot/pre-update/`, unencrypted, n and n-1).
>
> **The semantic search indexes are not in it** (since 0.98.71): they are recomputed from the DBs, compress poorly and
> would weigh gigabytes in every copy. A restore on a live machine keeps the ones it finds; on a new machine search is
> by words until you rebuild them, one or more DBs at a time, with `vps1777 indice-notturno --accoda <DB>`. On the
> author's machine, with millions of messages, that is days of computing.

> **"All volumes" depends on WHERE `backup.sh` runs**, and the two contexts don't save
> the same thing:
>
> - **inside the `backup` container** (the nightly cron) it saves the volumes **mounted**
>   in `compose.ops.backup.yaml`: `gateway-data`, `gateway-uploads`, `nlm-auth`,
>   `nlm-artifacts` (plus `archive-data` for the archive tier). `caddy-data` and
>   `caddy-config` are **not there**, on purpose: the overlay applies to every ingress.
>   With Caddy the host backup (below) saves them, and if they are missing Caddy obtains
>   the certificates again by itself at startup. Don't edit `compose.ops.backup.yaml` by
>   hand: it is managed, and the first update rewrites the change. It is **only here** that `descrizioni/<db>.txt`,
>   `ruoli/<db>.txt` and the theme marks (`temi/`) are exported;
> - **on the host** (`./tools/backup.sh` by hand, and the backup `vps1777 update` takes)
>   it asks `docker compose config --volumes` for the volumes and, since 29/09, Docker too,
>   by project label: that way it really follows the active overlays (before, it read only
>   `compose.yaml`, and the Caddy and Portainer volumes got into no backup at all); but **`descrizioni/`, `ruoli/` and `temi/` are not exported**: the script reads them only from directly
>   mounted volumes (`BACKUP_VOLUMES_DIR`, the container context), while on the host the
>   archive volume is copied by a busybox container. It says so in the log, and the ones
>   in the latest archive backup remain.

The name stays `.tar.age` for both even though the inside is **zstd** (or gzip, if zstd
is missing): the suffix is a contract read by retention, the CLI, `restore.sh` and the
tests. The real format lives in the `.meta` sidecar (`compressione: zstd`) and in the
first 4 bytes of the decrypted stream — `restore.sh` recognizes it from there. By hand,
with your private key: `age -d -i <private key> f.tar.age | zstd -dc | tar -x`.

## Manual backup

```bash
./tools/backup.sh                    # core + archivio SE dovuto (≥ 7 giorni dall'ultimo)
./tools/backup.sh --archivio         # core + archivio COMUNQUE
./tools/backup.sh --senza-archivio   # solo core (è ciò che fa `vps1777 update`)
./tools/backup.sh --prune-only       # SOLO la ritenzione: nessun backup nuovo
# → backups/vps1777-2026-08-29-030000.tar.age
#   backups/archivio/vps1777-archivio-2026-08-29-030000.tar.age
```

One flag at a time: only the first argument counts. An unknown one prints the usage and
exits **2**; a second flag is **silently ignored** (the first one wins).

Variables (with their defaults): `BACKUP_DIR=backups/` (where it writes and prunes),
`VOLUMI_ARCHIVIO=archive-data` (logical names of the archive tier),
`ARCHIVIO_OGNI_GIORNI=7`, `KEEP_ARCHIVIO=2`, `KEEP_VERSIONI=3`.

What you do NOT include: container logs (they're in `/var/lib/docker/containers/*/`, managed by the json-file driver with rotation).

The `MANIFEST.txt` inside each archive records the tier (`tier:`), what it contains, the
compression, the deployed version (`VPS1777_TAG` from `.env`) and the bundle's `VERSION`.

## Automatic backup (cron) — on by default

The nightly backup is **on by default**: you don't have to do anything to have it. The
installer turns it on by reading the **declared state** of the features —
`VPS1777_FEATURES` in `.env` (default: `backup,autoupdate`). The `backup` container runs
every night (cron **03:00 UTC**) the **core** tier — and the **archive** tier when due
(every 7 days) — and keeps **7 daily cores + 4 weeklies**, plus **the latest core of each
of the last 3 versions** (read from the `.meta` sidecar), plus **2 archives**, all
`age`-encrypted. `vps1777 check` (the daily timer) warns if the latest archive backup is
more than 14 days old; as long as no archive backup exists at all, that warning doesn't
fire. It also warns if the latest core is more than 2 days old: a backup that stops no
longer prunes the old copies, so coverage stays full and on its own wouldn't say so. And it
warns at the first daily check after a **failed** run (within a day): the cron writes the exit code of `backup.sh` to
`backups/ultimo-esito` (`0` = success), and the check reads it (one notification per failed
run, one when it succeeds again). Since 0.98.74 it also warns when last night's run did not **start**, that is when
that file is more than 30 hours old. The nightly log lives in `backups/backup.log` (the last 5000
lines), and survives the updates that recreate the container.

> **Why "declared" and not "remembered" — and it's the heart of never-losing-features.**
> Before (up to v0.37.x) the backup was an **opt-in** profile: a reinstall of the VPS
> didn't turn it back on, and nobody noticed — the safety net vanished silently.
> Since **v0.38.0** the choice lives in `VPS1777_FEATURES`: the installer reads it, and
> install, update and rollback **always reproduce the same features**. A reinstall
> doesn't "forget" the backup — it **reproduces it by construction**. And the installer
> closes with the **report**: an `OFF` you didn't ask for **shows up immediately in the
> log**, instead of being discovered months later. The line isn't the same across the
> three routes: the graphical installer writes
> `✓ Feature attive: backup=ON · auto-update sicuro=ON · portainer=OFF`, `deploy.sh`
> closes with `chiave age (backup): <stato>`, and `setup.sh` says
> `Backup: recipient age presente` or `Backup DICHIARATO ma NON ARMATO`.

### Turning the backup on or off

Not with a manual `docker compose` command (that doesn't survive a reinstall): you
change the **declared state**. In the VPS's `.env`:

```
# il default: backup notturno + auto-update sicuro
VPS1777_FEATURES=backup,autoupdate
# togli 'backup' per disattivarlo; l'installer/update applicheranno la scelta e la
# riprodurranno a ogni operazione. Il referto post-install ti confermerà backup=OFF.
```

> ⚠ **The `age` key is required.** The backup encrypts with the recipient's public key
> only (the private one lives **off the VPS**, `v0.26.0`). If `backup=ON` but the key
> isn't configured, the report tells you (in the graphical installer
> `⚠ chiave age da configurare per i backup`, in `deploy.sh` a `MANCANTE` state, in
> `setup.sh` `Backup DICHIARATO ma NON ARMATO`). See below for generating the pair and
> putting the public key on the server.
>
> ⚠ **And after a format / reinstall it must be PUT BACK** — the recipient lives on the
> VPS (`tools/age-recipients.txt`) and a format takes it away; the pair on your PC
> survives and remains the right one (old and new backups open with the same private
> key). The moment you find out is the **first update**: `vps1777 update` demands the
> backup, the backup demands the recipient, and without it it stops fail-safe («backup
> fallito — stack intatto, update annullato» — measured on the clean-slate trial run,
> 27/08/2026). Do NOT generate a new pair on the VPS: copy over the public key from the
> PC (`grep 'public key'` on the key file: `~/.config/vps1777/age-key.txt` if the
> installer generated it, `~/.config/age/keys.txt` if you generated it yourself as
> below).

> **No `docker.sock` (H13).** The backup container **does not mount the Docker socket**
> and **does not install `docker-cli`**: the data volumes are mounted into it **directly,
> read-only** (`/volumes/<nome>`) and `backup.sh` archives them from there. Mounting the
> socket would give a service container root-equivalent control of the host.

## Restore

A full restore is **two restores, one per tier** (order doesn't matter: each one only
touches its own volumes):

```bash
./tools/restore.sh backups/vps1777-2026-08-29-030000.tar.age                     # core
./tools/restore.sh backups/archivio/vps1777-archivio-2026-08-29-030000.tar.age   # archivio
```

> 🔑 **`restore.sh` looks for the private key by itself**, in this order: the `AGE_KEY`
> variable if you give it; `~/.config/vps1777/age-key.txt`, where `deploy.sh` and the
> graphical installer generate it; `~/.config/age/keys.txt`, the place of a hand-run
> `age-keygen`. `./tools/restore.sh --chiave` says which one it would use, touching
> nothing. Up to 0.62.2 it looked only at the last one, and with the installers' key the
> restore stopped («chiave age non trovata», before touching the stack). The restore runs
> on the machine that has the Docker volumes, so the private key has to be brought there
> for the time of the restore — and removed afterwards (`shred -u`). An unencrypted
> pre-update snapshot asks for no key.

Steps:
0. Before stopping the stack it checks that the input can be read (the right key, a file that
   is not truncated, the `.tar` files of a snapshot): if not, it stops without touching anything
1. `docker compose down --remove-orphans` — the `--remove-orphans` matters: without it,
   the ingress container isn't in the model (it lives in an overlay) and **stays up**,
   serving traffic on top of volumes that are being restored. The `backup` container
   stops too (it lives in an overlay as well). If a container is still up after the `down`, it
   does not touch the volumes and stops
2. Decrypts the archive with your age key and recognizes the format from the bytes
   (zstd / gzip / bare tar — backups older than `0.43.13` are bare tar)
3. Restores volumes + secrets + **configuration** (the core: it also overwrites `.env`,
   `compose*.yaml` and `ingress/` with the ones from the backup) or the archive volumes
4. **It does not restart the stack**: it prints the command to run, with the ingress
   `-f` read from `INGRESS_PROFILE` in the restored `.env` and, since 0.63.0, those of
   the features declared in `VPS1777_FEATURES` (the nightly backup included: it used to
   be left out, and the `backup` container stayed off until the next update).
   `./tools/restore.sh --comando-riavvio` prints it without doing the restore. With the
   default profile and features:

   ```bash
   docker compose -f compose.yaml -f compose.ingress.tailscale.yaml -f compose.ops.backup.yaml \
     --profile ingress.tailscale --profile ops.backup up -d
   ```

If you **regenerate the archive from the sources** instead of restoring it (re-ingest of
the bundles), you'll find the DB `description` files in the core under
`descrizioni/<db>.txt` — they can be reapplied with `set_description` from the
connector, or from the panel. The `ruolo` is in `ruoli/<db>.txt` (since 0.87.0): reapply
it with `set_ruolo` from the connector (the panel shows it, it doesn't write it). The topic map's marks are in `temi/`, with its state: put
the two files back in `/var/lib/archive/temi/`. **Do it
before searching**: until it is reapplied, a reserved DB is in the default perimeter.

**Connectors and revocations go back to that day.** They live in the gateway volume: a connector removed after the
copy is valid again, and the script reminds you. Check `/admin/connettori`; if you are restoring after a theft or
tampering, also rotate `oauth_signing_secret` ([SECRETS.md](SECRETS.md)), which closes every token.

Default: interactive (asks for confirmation). Flags:

- `--yes` — no confirmation (for scripts/automation)
- `--volumes-only vol1,vol2` — restores ONLY the listed volumes (CSV, short or full names), skipping secrets/config
- as input it also accepts an **unencrypted snapshot directory** (`var/snapshot/pre-update/<dir>`), besides the `.tar.age`
- `--chiave` — prints the private key it would use and exits, touching nothing
- `--comando-riavvio` — prints the command to restart the stack (ingress + features) and exits
- the `AGE_KEY=<file>` variable points to the private key (without it, `~/.config/vps1777/age-key.txt`, then `~/.config/age/keys.txt`)

## Pre-update snapshot

`vps1777 update` creates in `var/snapshot/pre-update/` an **unencrypted** local snapshot of the data volumes before every update — auto-rollback needs it, since it cannot depend on the age key. It contains `gateway-data` and `archive-data`; **`nlm-auth` is left out on purpose**: it holds the Google session cookies, and the snapshot is unencrypted (the NotebookLM profile is reloaded from `/admin/nlm`, and it is in the age backup anyway). Since 0.98.71 the **semantic search indexes** (`<db>.vec.db`) are left out too: they can be recomputed and weigh gigabytes. A restore keeps the ones it finds in the volume, removes those left without their DB, and the nightly run realigns them with the restored data. That is why the snapshot carries the `restore.sh` that knows how to put it back. If you are restoring because someone tampered with the machine, the kept indexes are not the earlier ones: rebuild them with `--ricostruisci` ([RICERCA-IBRIDA.md](RICERCA-IBRIDA.md)). Snapshots are pruned on every successful update, on every auto-rollback and on every `vps1777 check` (the daily timer): what stays is the latest of n and n-1 (owner decision of 29/08), plus the one in use as the return point and, always, the one of the running version (the only one `rollback --with-data` uses: after two failed updates towards different versions it fell outside n and n-1). See [UPDATE.md](UPDATE.md). Manual restore:

```bash
./tools/restore.sh --yes --volumes-only gateway-data,archive-data var/snapshot/pre-update/<dir>
```

## The age key — where everything lives (important)

The backup is encrypted with the **public** key (the *recipient*); only the **restore**
needs the **private** key. So:

- **The PRIVATE key lives on YOUR PC**, never on the VPS. If you install with
  `deploy.sh` or with the graphical installer, it generates the pair itself on the PC, in
  `~/.config/vps1777/age-key.txt`, and sends only the recipient to the VPS. By hand,
  generate it there:
  ```bash
  age-keygen -o ~/.config/age/keys.txt    # sul TUO computer, non sul server
  ```
  With `age` 1.4 or newer add `-pq=false`: by itself it creates a hybrid key (`age1pq1…`), which the
  `age` of Debian 12 and 13 and of Ubuntu 24.04 does not know. The nightly backup would use it; the one
  that precedes every `vps1777 update` runs with the machine's own `age` and would stop, saying so. The
  hybrid key is the stronger one: if your VPS has `age` 1.3 or newer, go ahead and use it. The two do not
  mix: in `age-recipients.txt` they are either all hybrid or all classic.
- **On the VPS put ONLY the recipient** (the `# public key:` line, `age1…`) in
  `tools/age-recipients.txt`. With that the VPS encrypts the backups without ever seeing
  the private key:
  ```bash
  grep 'public key' ~/.config/age/keys.txt   # → age1…  da incollare in age-recipients.txt
  ```

> **Why it matters**: if the private key sits on the VPS, it sits on the *same disk* as
> the backups — whoever steals or loses the disk has (or loses) both, and the encryption
> protects against nothing. Keeping it on your PC, a dump of the VPS's backup volume
> stays **undecipherable** without you.

> **Offline copy**: the private key is **unrecoverable** if you lose it (and with it,
> all the backups). Keep a safe offline copy (password manager, USB key in a drawer).

**Where you put the backups**: `tools/backup.sh` produces the `.tar.age` files in the
`backups/` folder. **You choose where to take them** (NAS, another disk, cloud): vps1777
transfers nothing automatically, but the gesture is scripted — from **your PC**:

```bash
bash tools/backup-pull.sh vps1777 /media/tu/HD/vps1777-backups
#   <host-ssh>  <cartella di destinazione>   (esce 2 se la cartella non c'è: HD non montato)
bash tools/backup-pull.sh vps1777 /media/tu/HD/vps1777-backups /srv/vps1777
#   terzo argomento facoltativo: il repo sulla VPS (default /home/vps1777/vps1777)
```

It pulls both tiers and the `.meta` sidecars, **without** `pre-update/` (the unencrypted
snapshots never leave the machine) and **without** `--delete`: the VPS prunes for space,
your disk keeps the history. A user timer on the PC can run it daily: when the HD isn't
mounted it exits 2 and says so, instead of copying to the wrong place.

What is already on your disk is never overwritten, and the fingerprint of every archive is written down in
`impronte.sha256` when it arrives. `tools/restore.sh` finds it by itself (or you pass it with `--impronte <file>`) and
stops, before shutting the services down, if the file is no longer that one. On the machine, inside `backups/`, the list is
not looked up by itself: there only the one you pass counts. **What it proves**: that it is the archive
fetched that day. **What it does not**: who made it. An archive is encrypted with the public key, so opening with your
key proves nothing: that is why the restore shows the names of the variables and files that would change, and asks.

After a successful copy the script leaves on the VPS the date of the last off-machine copy
(`backups/.ultima-copia-fuori`). The daily check reads it: if it is older than 3 days, or if
there are backups and no copy is known to have ever left, it logs it and sends **one**
Telegram notification (and another when it is fresh again). Backups that only live on the
machine do not protect against losing it.

> ⚠️ **Migration (existing installations)**: if you have a private key in
> `~/.config/age/keys.txt` **on the VPS** (versions up to 0.25.0 generated it
> there), **copy it to your PC and then remove it from the VPS**:
> ```bash
> # dal tuo PC:
> scp OPERATOR@VPS:~/.config/age/keys.txt ~/.config/age/keys.txt   # salvala sul PC
> ssh OPERATOR@VPS 'shred -u ~/.config/age/keys.txt'               # toglila dal server
> ```
> The recipient in `tools/age-recipients.txt` stays: existing and future backups remain
> encryptable, and now decryptable **only** with your copy on the PC.

## Rotating the age key (H37)

Rotating the age pair is called for if you suspect the **private key** has been exposed,
or as periodic hygiene. Golden rule: the private key **must never touch the VPS** —
it is generated and kept on YOUR PC; only the new *recipient* goes on the VPS.

```bash
# 1) sul TUO PC — genera la NUOVA coppia (non sovrascrivere subito la vecchia)
age-keygen -o ~/.config/age/keys-new.txt            # da age 1.4: aggiungi -pq=false (vedi sopra)
grep 'public key' ~/.config/age/keys-new.txt        # → age1…  (il nuovo recipient)

# 2) sulla VPS — sostituisci il recipient in tools/age-recipients.txt col nuovo age1…
#    (una riga = un recipient; il commento '# created:'/altri sono ignorati)

# 3) verifica: il prossimo backup si cifra con la chiave nuova
./tools/backup.sh                                   # → un .tar.age nuovo
```

**What happens to the OLD backups.** `age` encrypts an archive toward the *recipients*
listed **at encryption time**: the `.tar.age` files already produced remain encrypted
with the **old** key and can be decrypted **only with the old private key**. Changing
the recipient does **not** re-encrypt them. Therefore:

- **Keep the old private key** (offline) for as long as backups encrypted with it
  exist — that is, until they've left the rotation or you've deleted/re-encrypted them
  yourself. The rotation has no fixed length: 7 dailies + 4 weeklies are about a month,
  but the latest backup of each of the last 3 versions stays until three newer versions
  come out, and the 2 archives stay until the next two rounds. Before retiring it, look
  at what is still in `backups/` (and in the copies on your disk).
- On the PC, promote the new key to active when you're ready:
  ```bash
  mv ~/.config/age/keys.txt ~/.config/age/keys-old.txt   # tienila, non buttarla
  mv ~/.config/age/keys-new.txt ~/.config/age/keys.txt
  ```
- **Soft transition (optional)**: list **both** recipients (old + new) in
  `tools/age-recipients.txt` during the overlap period — that way every new backup is
  decryptable with **either** of the two private keys. Remove the old recipient at the
  end of the transition. It only works between two keys of the **same type**: `age` refuses to mix a
  classic one and a hybrid one (`age1pq1…`), and moving from one type to the other happens in one go.
- **Re-encrypting an old backup under the new key** (if you want a single one to
  safeguard): `age -d -i keys-old.txt vecchio.tar.age | age -r age1NUOVO… -o vecchio.rekey.tar.age`.

> The **pre-update snapshots** (`var/snapshot/pre-update/`) are **not** age-encrypted
> (they are local, unencrypted snapshots for auto-rollback): the age key rotation
> doesn't concern them.

## Declared objectives: how much can be lost, how fast it comes back

Declared on 04/12/2026. These are **objectives**, not a guarantee (the project is distributed
without warranty, see the licence): they say which numbers vps1777 measures itself against.

| | Objective | What it rests on | Measured |
|---|---|---|---|
| **Data that cannot be regenerated** (users, OAuth clients, audit, NotebookLM profile, secrets, descriptions and roles of the DBs: the *core* tier) | at most **24 hours** lost | the backup every night at 03:00 UTC, plus one at every `vps1777 update` | the nightly backup runs every night on the reference machine; `vps1777 check` warns at the first failure |
| **Archive** (the conversation DBs: the *archive* tier) | at most **7 days** of what came in, **regenerable** | the copy every 7 days; what is missing is rebuilt by re-ingesting the bundles and exports | re-ingest of the whole archive ≈ 2 hours (29/08/2026) |
| **Time to restart** | service up again within **24 hours** from when you have a machine and the key | the procedure below: clone, copy the two backups, two `restore.sh`, restart | 79 seconds from the start of the restore to a healthy service, **with minimal data** (acceptance run of 23/11/2026, `docs/COLLAUDO-VERGINE.md`). With real data it is **not measured yet**: the 24 hours are a generous estimate |

They hold only under three conditions, all yours:

- the backups are **also off the VPS** (`tools/backup-pull.sh`): if the machine is lost, the
  backups that stayed only there are lost with it;
- the **age private key** is in an offline copy you can find again: without it, the backups do
  not open;
- for the archive, you **keep the bundles and exports** it was built from: without them, the
  days after the last weekly copy cannot be regenerated.

The time to get a new machine is not counted.

## Disaster recovery

Scenario: dead VPS, new machine, you want to restore.

```bash
# Su nuova macchina
git clone https://github.com/neo1777/vps1777.git
cd vps1777
# La chiave privata dalla tua copia offline, dove restore.sh la cerca da sé
# (./tools/restore.sh --chiave per controllare)
mkdir -p ~/.config/vps1777 && cp /percorso/age-key.txt ~/.config/vps1777/age-key.txt
# backups/ non è nel repo (è ignorata da git): va creata, con la sottocartella dell'archivio
mkdir -p backups/archivio
# Copia l'ultimo backup di OGNI livello
scp tuo-backup-server:/percorso/vps1777-2026-08-29-030000.tar.age backups/
scp tuo-backup-server:/percorso/archivio/vps1777-archivio-2026-08-29-030000.tar.age backups/archivio/
# Restore, uno per livello (il core rimette anche .env, compose*.yaml, ingress/ e secrets/)
./tools/restore.sh backups/vps1777-2026-08-29-030000.tar.age
./tools/restore.sh backups/archivio/vps1777-archivio-2026-08-29-030000.tar.age
# restore.sh NON riavvia: lancia il comando che stampa (ingress + feature, vedi
# «Restore» sopra). Poi togli la chiave privata dalla macchina:
shred -u ~/.config/vps1777/age-key.txt
# Lo stack riparte uguale alla data dei backup (l'archivio: alla data del suo, ≤ 7 giorni
# prima; se hai i bundle sorgente, il re-ingest lo porta a oggi).
```

The new machine needs the prerequisites of [INSTALL.md](INSTALL.md) (Docker, `python3`) plus
`age` and `zstd` (`sudo apt install -y age zstd`): `restore.sh` stops and says so if they are
missing.

**What that restore does NOT bring back** (tested on 06/12/2026 on a real machine, following
the commands above: data and login come back, the rest does not):

1. **The backup public key.** `tools/age-recipients.txt` is not in the backup: without it the
   nightly backup does not run and `vps1777 update` stops at its backup step. Put it back from
   your PC (`grep 'public key'` on the private key file).
2. **The CLI, the systemd units and the timers** (update check, auto-update, secret expiry,
   archive queue, the panel button). From the version after 0.98.47 one command brings them
   back, from the product folder: `python3 tools/vps1777.py unit-installa` (see
   [CLI.md](CLI.md)). With an older version: the CLI with
   `sudo install -m755 tools/vps1777.py /usr/local/bin/vps1777`, the units with the first
   `vps1777 update` that really installs a version, and then by hand the three that update
   leaves off (`sudo systemctl enable --now vps1777-update.path vps1777-check-update.timer
   vps1777-secrets-check.timer`).
3. **`fail2ban` and `unattended-upgrades`**: `setup.sh` installs them, here you put them back
   by hand.
4. **The public ingress, if the machine is a different one.** Tailscale lives on the host, not in
   the backup: on a different machine you install and join it again
   (`sudo bash tools/tailscale-installa.sh`, then the commands in [INGRESS.md](INGRESS.md), in Italian). The
   restored `.env` carries the old `PUBLIC_BASE`: if the node name changes, update it, and as long
   as the old machine is up that address still answers from there. Tested on 12/12/2026 by
   restoring one machine's backup onto a second one: six healthy services 102 seconds after the
   clone, with minimal data.

**Do not rerun `./setup.sh` on the restored tree**: it finds the `.env` and does not
regenerate it, but it rewrites `VPS1777_TAG` to the latest version: at the next start those
images come up on top of the restored data, with no backup and no migrations. The way to move up a version is
`vps1777 update`.

The clone is at the head of the repo, the backup may be from an earlier version: the core
restore would put back the `.env` and `compose*.yaml` of that time into today's tree. **To keep
that mixed state from being born, bring the clone to the backup's version BEFORE the restore**:
the version is written in the `.meta` file next to the backup (`version: 0.98.45` →
`git checkout v0.98.45`). Then restore, start, `unit-installa`, and `vps1777 update` once the
public key is back. If you did not, the stack starts anyway (tested with 0.98.45 inside a
0.98.46 clone), but it is a transitional state, and `unit-installa` tells you before installing. From the version after 0.98.46 the core
restore also creates the working folders (`onboarding/`, `var/`, `releases/`); with an older
`restore.sh` create them yourself **before** starting the stack (`mkdir -p onboarding var
releases && chmod 700 onboarding var`), or Docker creates `onboarding/` as root and the
gateway cannot write to it.
