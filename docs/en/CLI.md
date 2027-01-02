# The `vps1777` CLI — every command

> English translation of [`docs/CLI.md`](../CLI.md). Translations are freshness-checked in CI against the Italian source (see [`MANIFEST.json`](MANIFEST.json)): if this note is red in CI, the Italian moved first.

> This page is the guide with the examples; the short-form help is `vps1777 help`
> (or `--help`), and `vps1777 help <comando>` shows a command's options.
> **A test keeps this page aligned with the code** (`tools/tests/test_cli_doc.py`):
> a new command without its section here fails CI.

Where to run it: **on the VPS host**, as the operator user (never as bare root:
if you are root, `sudo -u <operatore> vps1777 …`). Glossary terms:
[GLOSSARIO.md](../GLOSSARIO.md) (Italian).

One option applies to every command and goes **before** the command: `--home FOLDER`, the
root of the repo on the VPS. Without it, the CLI uses `$VPS1777_HOME`, then
`/home/vps1777/vps1777`, then the current folder: the first one that contains `compose.yaml`.

```bash
vps1777 --home /srv/vps1777 status
```

## vps1777 help

The help, in full or for a single command. It reuses the real parser: what it
prints is, by construction, what the code accepts.

```bash
vps1777 help              # elenco dei comandi
vps1777 help memoria      # opzioni e sotto-comandi di `memoria`
```

## vps1777 check

Checks whether a release newer than the installed one exists (it asks GitHub). It is
the command of the daily timer `vps1777-check-update.timer`, and it is **not read-only**:
before asking GitHub it also does the maintenance and the watches that live on its round.

- **It prunes the pre-update snapshots** (`var/snapshot/pre-update/`): what stays is the latest
  of each of versions n and n-1, plus the most recent one overall and, always, the one of
  the running version — its return point ([BACKUP-RESTORE.md](BACKUP-RESTORE.md)).
- **Eight watches**, with the outcome in the log: whether the service is
  reachable from outside (the port on the host, then the public address — the Funnel or
  `PUBLIC_BASE`; the outcome also goes into `onboarding/raggiungibilita.json`, read by
  `/admin/setup`), the backup **coverage** (distinct days; it warns if it drops below the
  maximum already reached, counted up to the 7 promised days) the **age** of the latest archive backup (it warns past 14
  days; if no archive exists yet, it stays silent), the **age** of the latest core backup
  (it warns past 2 days: a stopped nightly backup no longer prunes, so coverage alone
  doesn't see it), the **free space** on the backups' disk (it warns below 10%), the
  **outcome of the last run** of the nightly backup (the cron writes it to
  `backups/ultimo-esito`: `0` is success; with no file it stays silent), the **off-machine
  copy** (`backups/.ultima-copia-fuori`, left by `tools/backup-pull.sh`: it warns past 3
  days, or if there are backups and no copy is known to have ever left) and, only with the
  `portainer` feature declared, whether **Portainer answers** (`tools/portainer-vivo.sh`,
  from the host: "could not look" goes to the log and arms nothing). Notifications go out on
  the transition, once, and again when the thing recovers.
- **It writes the state**: `onboarding/update_status.json` (the admin card and the Mini
  App read it) and `last_check` in `var/state.json`. That is why it queues with the update
  on the `var/update.lock` lock: if an update is in progress it waits for it (30 minutes at
  most, then it runs anyway and says so), and an update arriving while it runs waits for it.
- **It writes the health** (since 0.74.0): `onboarding/salute.json`, read by
  `/admin/salute`. One row per item, with a state (`ok`, `attenzione`, `guasto`,
  `non_misurato`) and the date of the measurement: reachability, nightly backup, archive backup, coverage and disk (the last-run
  outcome, the off-machine copy and Portainer have no row here yet), the Google session
  (nb1777's latest probe) and each container's memory (from the cgroup: its own memory from
  `memory.stat`, the peak from `memory.peak`, OOM kills from `memory.events`, and the
  ceiling if there is one). Since 0.74.1 "attenzione" comes from its own memory above 90% of
  the ceiling or from an OOM kill, not from the peak: the peak includes the file cache,
  which the kernel frees by itself. The page marks a row
  measured more than 30 hours earlier as "old", whatever state it says: a stopped timer must
  not leave a green behind.

With GitHub unreachable it still exits 0: the error ends up in `update_status.json`, not
in a notification.

```bash
vps1777 check             # stampa: installata vs ultima release
vps1777 check --notify    # in più: messaggio Telegram all'owner se c'è una nuova
```

`--notify` sends the new release to Telegram (once per version) and the **state changes**
of the watches — the fall and the recovery, not the state every day. Without
`--notify` the watches run anyway and only write to the log.

## vps1777 update

Updates to the most recent release (or to an explicit version): download of the
**signed** bundle (sha256 and cosign verification), check of the secrets the release
requires, backup and volume snapshots, image pull by digest, restart, health gate — and
automatic rollback if anything doesn't check out. This is the command the `vps1777-auto-update.service` unit
runs when its timer fires; by hand you run `vps1777 update`, as the operator.

**The quarantine kicks in only with `--eta-minima HOURS`**, and it is the unit that
passes it (`--eta-minima 48`): it installs the latest release only if it was published at
least 48 hours ago, otherwise it does nothing and tries again on the next round (see
[UPDATE.md](UPDATE.md)). A `vps1777 update` run by hand **with no options has no
quarantine**: it installs the latest release right away, after asking for confirmation.
With `--version` the quarantine is ignored even if you pass `--eta-minima`, and the
explicit target may also be **older** than the installed one (it is the only way to
downgrade; from the admin button it is refused).

The options:

- `--version vX.Y.Z` — explicit target (e.g. an rc).
- `--yes` — no confirmation.
- `--eta-minima HOURS` — the quarantine, only on the path without `--version`.
- `--from-intent FILE` — the intent file written by the admin button: the
  `vps1777-update.service` unit uses it, it is not run by hand. With it there is no
  confirmation.
- `--no-require-cosign` — **emergency route**: skips the bundle signature check (same as
  `VPS1777_REQUIRE_COSIGN=0` in `.env`). `secrets-status` flags the `.env` line for as long as
  it is there; the flag used on a single update leaves no trace.
- `--require-cosign` — redundant: the check is already mandatory by default.

What it leaves on disk: in `.env` the tag (`VPS1777_TAG`) and one digest per service
(`VPS1777_DIGEST_<SERVICE>`, e.g. `VPS1777_DIGEST_ARCHIVE_MCP`), written together at step
10; in `onboarding/update_progress.json` the last step (the panels' progress bar) and in
`onboarding/update_journal.ndjson` **one line per step**, even for a successful update —
that is where you read, the morning after, what the nightly auto-update did.

If the previous update died after step 10, the next `vps1777 update` closes that one first
(0 = it had completed, 1 = rolled back to the previous version, 2 = manual intervention
needed) and installs nothing else in that run.

If another update, a rollback or a bootstrap is already running it exits with **75** ("try
again later"), which the units count as success: it isn't a fault and doesn't send the failure
alert. It also exits 75 if the daily check (`vps1777 check`) has been holding the lock for
more than two minutes: the message says so («il controllo giornaliero (vps1777 check) sta ancora girando»),
and the click on the «Aggiorna» button stays pending and starts again by itself. It exits **1** if the update fails and the auto-rollback brings back the previous
version (with a Telegram message), **2** if not even the rollback comes back healthy: that
needs manual intervention.

**The alert when you run it by hand.** If `vps1777 update` or `vps1777 rollback`, run by hand,
exit with an error, Telegram gets «è USCITO n»: since 0.98.38 also when the command stops early
with a hard error (a file is missing, a check fails before starting) or an unexpected one
(a Python traceback); before, it only arrived for
errors at the end of the command. It does not arrive for a "no" you give to a confirmation, for a
Ctrl-C, for the 75 of the busy lock, for a mistyped command. For the **other** commands run by
hand the earlier rule holds: one that runs to the end and returns an error code alerts (except
`canale-verifica`, whose 1 is an answer); a hard error of theirs does not, and stays in the
terminal. Restoring a backup with `tools/restore.sh` is a separate script and does not go
through here. Under systemd (the timer, the button) the alert is sent by
`OnFailure=`, as before.

```bash
vps1777 update                                     # by hand: the latest release, right away (asks for confirmation)
systemctl start vps1777-auto-update.service        # AS ROOT: the timer's run, with the quarantine (the operator cannot start a unit)
vps1777 update --version v0.44.0 --yes             # explicit target, right away (e.g. an rc)
```

## vps1777 rollback

Goes back to the previous version (images + managed files, and in `.env` the tag and
digests of the previous version). With `--with-data` it also restores the volumes from
the pre-update snapshot of the update being undone (it says which one and from when before
the confirmation; if it isn't there it stops without touching anything: see
[UPDATE.md](UPDATE.md)) — that is the invasive option. **It always asks for
confirmation**, with or without `--with-data`: only `--yes` skips it.

It exits **75** if an update, a bootstrap or another rollback is running (the same lock as
`update`), or if the daily check has been holding that lock for more than two minutes,
and **2** if the rollback is applied but the health gate doesn't turn green, or if a step of the
rollback failed even with the stack healthy: it says which, and what is left to do by hand (alert
on Telegram; see [UPDATE.md](UPDATE.md)).

```bash
vps1777 rollback
vps1777 rollback --with-data --yes
```

## vps1777 status

The state of the update channel: current version, previous one, latest known release
(`latest_known`), time of the last check, the check error if any, and the update in
progress (`update_in_progress`: present from step 10 on, and it stays if an update dies
after that point of no return, until the next `vps1777 update` closes it). With `--json`
there is also the release channel (`channel`); with `--probe` the state of each container
and the deep health. If the automatic update has already consulted the signed channel, the
on-screen output shows its last outcome (valid until when, or stopped and why); that line
is not in `--json`. It does not
show snapshots or the outcome of the last update: they live in `var/snapshot/pre-update/` and
in `onboarding/update_journal.ndjson`.

```bash
vps1777 status
vps1777 status --probe    # interroga anche i container
vps1777 status --json     # per gli script
```

## vps1777 version

The deployed versions: repo tag and the version inside each container of the stack. An
optional image the stack does not use (`caddy-dns01` with the feature off) shows as
"non attivo".

```bash
vps1777 version
```

## vps1777 up

Restarts the stack **as it is**, with the compose overlays of the features declared in
`VPS1777_FEATURES` (backup, portainer, caddy-dns01): the same files and profiles that
`update` and `rollback` use. It downloads no images (`--pull never`: if one is missing it
fails and says so) and does not change version. It takes the same lock as `update`: if an
update is running it exits 75. The exit code is compose's.

What it is for: it is the restart that `deploy.sh --apply` performs after a save from the
`/admin/setup` panel. By hand, use it after changing a `.env` line that the containers read
at startup.

```
vps1777 up
```

## vps1777 migrate

The data-migration runner (`migrations/` folder): it lists or applies the
migrations not yet executed. `vps1777 update` applies them on its own; this one
is for inspecting them or recovering by hand.

```bash
vps1777 migrate --pending   # cosa manca
vps1777 migrate --run       # applica
```

## vps1777 bootstrap

One-shot cutover from a legacy installation (pre-update-channel) to the managed
channel: it imports the state, takes the first full backup, hooks up the units.
It is used exactly once, following [UPDATE.md](UPDATE.md#i-have-an-old-installation-pre-update-channel). It finds the bundle on its
own when the CLI runs from the extracted bundle; otherwise you point it there with
`--bundle`.

```bash
vps1777 bootstrap --yes
vps1777 bootstrap --bundle ~/vps1777-bundle --yes   # bundle estratto altrove
```

## vps1777 archive-ingest

Indexes a file into the search archive. The extension picks the route:

- **text files** (`.md` `.txt` `.markdown` `.rst` `.log` `.csv` `.json` `.jsonl`) →
  **straight to the indexer**, without NotebookLM (`.markdown`, `.rst`, `.log` and `.csv`
  reach the indexer as `.txt`);
- **`.zip` archives** (a claude.ai export, a Recupero Sessioni bundle, a Telegram Desktop export, or a zip of documents)
  → **straight to the indexer**, which recognises them by their content (since 0.98.15;
  before, they went to NotebookLM, which rejects them);
- **everything else** (scanned PDFs, photos of documents…) → **going through NotebookLM**
  (multimodal/OCR reading). ⚠️ The file is sent to Google.

In both cases the indexing is done by the `ingest` compose service (2g memory limit), as
for the `/admin/archive` queue: the file goes into the archive volume and the gateway only
passes it along. Up to 0.87.0 the gateway did the indexing, and a large file could get it
killed by its 512m cap. The job takes the archive lock (see `ingest-coda`).

For the normal formats uploaded from the browser (zip/jsonl/md/pdf-with-text) there is
also the gateway's `/admin/archive` page ([ARCHIVE.md](ARCHIVE.md)).

The options: `--db NAME` (the target DB; default from the file name), `--project LABEL`
(the project label; default the DB name), `--verify` (asks NotebookLM to verify the
transcription), `--nlm` (forces the NotebookLM round even on a text file — for instance a
`.txt` that is the dump of a scan), `--artefatto NAME` (instead of the file: an artifact
already downloaded into nb1777 with `studio_download`, for instance a Studio podcast; it is
not copied and stays where it is).

```bash
vps1777 archive-ingest scansione.pdf --db documenti --verify
vps1777 archive-ingest note.md --db documenti --project studio   # testo: diretto
vps1777 archive-ingest --artefatto podcast.m4a --db podcast-studio  # dallo Studio
```

## vps1777 archive-retag

Re-classifies the `voice` column (whose voice speaks in the content) on the
archive DBs, using the current heuristic. **Dry-run by default**: it prints the
delta and touches nothing; it writes only with `--scrivi`. Even in dry-run it takes the
archive lock, DB by DB: if the queue or the nightly index is working, it waits its turn.

```bash
vps1777 archive-retag                     # anteprima su tutti i DB
vps1777 archive-retag --db cc --scrivi    # applica su un DB solo
```

## vps1777 indice-modello

Downloads the model for search by meaning (`intfloat/multilingual-e5-small`, the
official ONNX) **at a pinned revision**, verifies bytes and sha256 of each file and
puts it into the archive volume, where archive-mcp reads it. Idempotent: if the
right model is already there, it downloads nothing. A **different** model already
present (a hand-made export) is not replaced without `--sostituisci`, because the
index built with that one is tied to its fingerprint. With `--dest FOLDER` it
downloads only there: that's how you get it on the PC for the index builder
([RICERCA-IBRIDA.md](RICERCA-IBRIDA.md)).

```bash
vps1777 indice-modello                                         # sulla VPS, nel volume
python3 tools/vps1777.py indice-modello --dest ~/e5-small      # sul PC, dal checkout
```

## vps1777 indice-notturno

Incrementally updates the search-by-meaning indexes that **already exist**, only for the
DBs more recent than their index. The nightly timer runs it; by hand it is for trying it
or turning it on and off. The builder runs in the `indice-notturno` compose service
(memory limit 1300m, one CPU, no network). It does a first build only for the DBs queued with
`--accoda` (since 0.98.60), in stretches: the round has 5 hours in all, and resumes the next
night. Details and costs: [RICERCA-IBRIDA.md](RICERCA-IBRIDA.md).

Each DB is updated holding the archive lock (`var/archivio.lock`), so never together with
an ingest: if a queue job holds it, the round waits. If the archive stays busy for more
than 2 hours, the remaining DBs are taken by the next night, and the wait does not count
as an error.

```bash
vps1777 indice-notturno --abilita          # accende il timer (opt-in)
vps1777 indice-notturno --disabilita       # lo spegne
vps1777 indice-notturno                    # un giro adesso
vps1777 indice-notturno --db X --tutti     # one DB only, even if already aligned
vps1777 indice-notturno --accoda X Y       # build (or rebuild) their index, in stretches, at night
vps1777 indice-notturno --accoda X --senza-riuso   # rebuild it from scratch, computing everything: for an index you don't trust
vps1777 indice-notturno --togli X          # out of the queue; the work done stays
vps1777 indice-notturno --coda             # who is queued, and how far it is
vps1777 indice-notturno --di-giorno si     # work through the queue by day too (no: only the 5 night hours)
vps1777 indice-notturno --temi             # recompute the topic map now
vps1777 indice-notturno --temi-da-zero     # from scratch: topics change, marks must be reviewed
```

Since 0.94.0, if `ARCHIVE_TEMI_DB` is set in `.env`, the run also recomputes the **topic map**
after the indexes ([ARCHIVE.md](ARCHIVE.md)), if at least one index moved (or always, with `--temi`). From the second run on it does not need the model.

## vps1777 ingest-coda

Indexes the files that the panel's **Archive** page has queued. Since 0.84 the gateway
no longer indexes by itself: it puts the file in the archive volume and writes an intent
into `onboarding/ingest_coda/`. The `vps1777-ingest.path` unit launches this command,
which, for each intent from the oldest, runs the `ingest` compose service (gateway image,
2g memory limit, one CPU, only the archive volume). The state ends up in
`onboarding/ingest_esiti/` and the page shows it under «Caricamenti». If a file exceeds
the limit the job dies, not the gateway. By hand it is for emptying a stuck queue.

Each job first takes the archive lock, `var/archivio.lock`: the same one used by
`indice-notturno`, `archive-ingest`, `archive-migra` and `archive-retag`. So an ingest and
the nightly index never work on the same volume together, and the two caps (2g and 1300m)
do not add up. If the lock is taken the job waits its turn, it does not exit; the page
says so: «aspetta il suo turno: indice-notturno sta lavorando sull'archivio».

```bash
vps1777 ingest-coda                         # one round now
systemctl status vps1777-ingest.path        # the unit that launches it by itself
```

## vps1777 archive-migra

Brings the migrations of the derived columns to the DBs **already loaded**, without
an ingest: today, Claude Code tool outputs written as `human` by an indexer older
than 0.52.0 become `speaker='tool'`, and the program's turns (notifications,
local command outputs, compactions) written as `human` before 0.53.0 become
`speaker='system'` ([ARCHIVE.md](ARCHIVE.md)). Where they are missing, it also creates
the project-label index (`idx_project`) and the voice index (`idx_voce`): with the
latter, a search filtered on who is speaking no longer opens every message found.
The text doesn't change: FTS and semantic index stay valid. **Dry-run by default**: it measures the
delta on a real transaction, rolls it back and doesn't touch the data; it writes
only with `--scrivi`. The `.vec.db` files (semantic indexes) are not archives and
are skipped. Even in dry-run it takes the archive lock, DB by DB (like `archive-retag`).

```bash
vps1777 archive-migra                                  # anteprima su tutti i DB
vps1777 archive-migra --db <nome-del-db> --scrivi  # applica su un DB solo
```

With `--telegram` (and `--db`, required) it gives `speaker` to the messages of a
**Telegram group** already loaded: the owner `human`, the other members `other`. The owner
is given by their Telegram names in `ARCHIVE_TELEGRAM_PROPRIETARIO` in the `.env` (without
it, exit 2); run it only on DBs that are Telegram exports ([ARCHIVE.md](ARCHIVE.md)).

```bash
vps1777 archive-migra --db gruppo-telegram --telegram           # anteprima
vps1777 archive-migra --db gruppo-telegram --telegram --scrivi  # applica
```

## vps1777 secrets-status

Age and expiry of the secrets (keys, tokens, NotebookLM cookies): it lists what
is due for rotation. The same list shows the **cosign emergency route** when it is open
(`VPS1777_REQUIRE_COSIGN=0` in `.env`), with a one-day threshold. It lists separately the
**expected secrets not found** in `secrets/` — `cloudflared_token` only with the
Cloudflare profile (up to 0.62.2 it showed up among the missing ones on every install),
`cf_api_token` only with the `caddy-dns01` feature. With `--notify` it alerts about the expired
ones on Telegram. The result also appears in `/admin/secrets` (from the file
`onboarding/secrets_status.json`).

The **NotebookLM session** row (since 0.74.0) gives the real age of the Google session: it
asks nb1777-mcp, which reads the expiry of the SID cookie and moves it back by 400 days.
Before, it was the date of the cookie file, which reset every time `nlm` rewrote it. It is
"due for reload" when the probe (`docs/NB1777.md` §4) finds it expired; the 14-day threshold
applies only when the probe has no result. If nb1777-mcp does not answer, it falls back to the
file date.

If it finds **no** secret to measure it exits **2**: that is not "all good", it is "I
couldn't look" (wrong path or permissions), and with `--notify` it says so on Telegram.

**The reminder can be postponed** (since 0.83.0, P18). With a secret to rotate, the daily timer
repeated the same message every day. Now the message carries a button that opens the Mini App on
the System tab (`/app?vista=sistema`, only with an https `PUBLIC_BASE`), where "Posticipa il
promemoria di 7 giorni" writes `onboarding/secrets_posticipa.json`. Until that date passes,
`secrets-status --notify` updates the status but does not send the message, and says so in its
output; "annulla" turns it back on. The postponement only affects the message: `/admin/secrets`
and the System tab keep showing what needs rotating.

```bash
vps1777 secrets-status
vps1777 secrets-status --notify
```

## vps1777 canale-verifica

Judges a `canale.json` file that is already on disk: the signed pointer to the latest stable
release, with its expiry (see `docs/en/UPDATE.md`, "The signed channel"). It does not touch the
network. It checks, in this order: the shape of the file, the signature (in `<file>.sig`, with
the certificate in `<file>.pem`), the expiry. Exit **0** if it accepts it, **1** if it rejects it
(and says why: expired, signature not matching, expiry missing), **2** if it could not look (file
or tool missing).

The automatic update runs this check by itself on every pass: the command is for redoing it by
hand on a downloaded file, and for proving the rejection. `--chiave-pubblica` is **for tests
only**: it verifies with a given key instead of the signature of the workflow that publishes the
channel. `tools/canale-genera.py prova <folder>` prepares a fresh channel and an expired one with
a throwaway key.

```bash
vps1777 canale-verifica var/canale/canale.json
python3 tools/canale-genera.py prova var/prova-canale
vps1777 canale-verifica --chiave-pubblica var/prova-canale/chiave.pub var/prova-canale/scaduto.json   # exits 1
```

## vps1777 unit-installa

The **after a restore** command. On a new machine, after clone, restore and start, neither the
CLI in `/usr/local/bin` nor the systemd units exist (update check, auto-update, secret expiry,
archive queue, the panel button): this command puts them back. It does not touch the stack, the
`.env`, the state, the images, the data. When the installed CLI is missing, run it from the
product folder: `python3 tools/vps1777.py unit-installa`.

**It repairs, it does not reset.** It installs the units that are missing and enables only the
ones it has just installed; a unit that was there gets its text updated if it changed, but stays
enabled or disabled as it was (you may have turned it off on purpose). A CLI that is already
there and different is not replaced.

It stops **before touching anything** if:
- the installed units belong to **another folder** of the product (a second clone on a live
  machine would take over that one's timers): only `--sposta-da-altro-repo` goes past this;
- the CLI or the units of this folder have **uncommitted changes** (they would reach the system
  without going through the chain that `update` verifies);
- you run it as **root** without `OPERATOR_USER` (the units would be born with `User=root`);
- the `sudo` password is needed and **there is no terminal** to ask on. With a terminal it asks
  once.

**It asks for confirmation** (and `--yes` skips it) when what it would install may not be what a
release contains: the folder and the stack are at **different versions** (today's clone with
yesterday's backup), the folder **is not sitting on a release** (the head of the repo can be
ahead of the latest one), or it **is not a git clone**. In all three cases it points to the clean
route: `git checkout v<stack version>` and run again. Without a terminal the question counts as
a no. In a git clone it installs only the units git tracks in `systemd/`.

If a `sudo` call fails halfway (its password expired) it says what it has already done; **run
again, it resumes**, and also enables the units it had installed in the failed pass (it
remembers them in `var/unit-da-accendere.json`, removed when it is done).

| Option | What it does |
|---|---|
| `--yes` | no confirmation in the three cases above |
| `--accendi-tutte` | enables all the base units, including those that were already there |
| `--sostituisci-cli` | replaces a CLI already present and different with this folder's one |
| `--sposta-da-altro-repo` | proceeds even if the installed units belong to another folder, or do not say which |

It does not bring back `fail2ban` and `unattended-upgrades` (`setup.sh` installs them) nor the
backup public key: if it is missing it reminds you. Tested on a real machine on 2026-12-12
([COLLAUDO-VERGINE.md](../COLLAUDO-VERGINE.md), Italian): it puts back the CLI, units and timers;
rerun, it does not turn back on what had been turned off; from a second folder it stops, saying
whom the units belong to.

```bash
python3 tools/vps1777.py unit-installa      # from the product folder, after a restore
vps1777 unit-installa                       # with the CLI installed: repairs what is missing
```

## vps1777 memoria

The **local layers of the 1777 memory** ([MEMORIA-1777.md](MEMORIA-1777.md)):
the discipline (the rules, inside the product) plus the two installation files,
`fatti.md` (who the user is) and `errata.md` (corrected falsehoods). Three
sub-commands:

```bash
vps1777 memoria stato                      # versione della disciplina, strati presenti, ack cloud
vps1777 memoria mostra disciplina          # stampa il canonico servito dal tool
vps1777 memoria mostra fatti               # stampa uno strato locale (o: errata)
vps1777 memoria importa fatti mio-file.md  # carica (SOSTITUISCE) uno strato (o: errata)
```

`importa` writes inside the nb1777-mcp container as the right user, atomically,
and verifies the bytes written; an empty file is rejected (it would silently
wipe the good layer).

## vps1777 login-codice

A code to enter `/admin` when the [Telegram confirmation](MINIAPP.md#the-confirmation-to-enter-the-panel) is on
and cannot arrive: phone lost, bot down, Telegram out of service. You type it on the confirmation page, **after**
the password. It is valid for ten minutes and only once; a new code cancels the previous one. Only its
fingerprint stays on disk (`onboarding/login_codice.json`), and a notice is sent when it is used.

```bash
vps1777 login-codice
```

## vps1777 porta

Tells whether the gateway's port 8080 answers anyone, over HTTP and without encryption. The installation opens it by
itself when the HTTPS address does not answer yet ([SECURITY.md](../../SECURITY.md#security-model)); once HTTPS works
it has to be closed again. `check` looks at it every day: it writes it on the Health page and sends one Telegram
notice. With `--chiudi` it binds it to the machine itself: only if HTTPS answers, and if it no longer answers after
the restart it puts things back. Exits 0 if closed, 1 if open, 2 if it could not be measured.

```bash
vps1777 porta
vps1777 porta --chiudi
```

## vps1777 avvisa-fallimento

Sends «unit X failed» to Telegram with the last journal lines. Not meant to be
run by hand: the systemd units use it via `OnFailure=`.

```bash
vps1777 avvisa-fallimento --unit vps1777-auto-update.service --righe 12
```

## vps1777 campanello

Sends Neo the count of the «things to do» on Telegram (pages and decisions on the frontier,
red spots) with the link to the page. One message per round: the same count never rings
twice. It accepts only numbers and an `https://claude.ai/…` link. The PC calls it over SSH
after every rebuild of the page; `--prova` prints the message without sending it.
`--rossi` is optional (defaults to 0) and `--quando` (the ISO time of the rebuild) only
goes into the state.

```bash
vps1777 campanello --pagine 3 --decisioni 114 --rossi 0 --url https://claude.ai/artifact/… --prova
```
