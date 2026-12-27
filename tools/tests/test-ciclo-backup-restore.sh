#!/usr/bin/env bash
# Il CICLO VERO: backup → cifra → svuota → restore → i dati ci sono ancora.
#
# 🔴 PERCHÉ ESISTE — voce 7f76bfc9 del registro (aperta il 10/08, mandato di @Neo:
#    «preparalo al meglio poi lo verificheremo dopo la formattazione della vps»).
#    Il 16/08 il ciclo è stato eseguito A MANO ed è andato: backup exit 0, restore,
#    sha256 identici. Ma **una prova fatta a mano non lascia un presidio**: il giorno
#    dopo nessuno sa più se vale, e chi legge il repo trova solo test che ANALIZZANO
#    i due script senza eseguirli — `test_backup_copre_i_volumi_dichiarati` li legge
#    con `read_text()`, `test-backup-retention` prova la CANCELLAZIONE, e i test
#    statici controllano la coerenza del sorgente.
#    ⇒ misurato il 17/08: **nessun test eseguiva il ciclo**. Questo lo esegue.
#
# 🔑 COME È ISOLATO, e ognuno dei tre modi risponde a un rischio misurato:
#    ① il repo è una COPIA in tmp (solo `tools/`): `backup.sh` e `restore.sh` tarano
#       REPO_ROOT da `$SCRIPT_DIR/..`, quindi BACKUP_DIR, il file dei recipient e il
#       `cd` finiscono tutti nella copia. Di riflesso `docker compose down` di
#       restore.sh (r.109, INCONDIZIONATO) gira in una dir SENZA compose.yaml e non
#       ha nulla da fermare — su questa macchina c'è un container vivo di un altro
#       progetto, e non deve nemmeno sfiorarlo.
#    ② i volumi si chiamano `vps1777_provaciclo-<pid>-*`: `restore.sh` normalizza
#       SEMPRE a `vps1777_<nome>` (r.171), quindi l'isolamento non può stare nel
#       progetto compose — deve stare nel NOME, ed essere riconoscibile a occhio.
#    ③ la chiave age è generata qui e buttata: il ciclo prova la cifratura VERA
#       senza toccare la chiave di produzione.
#
# ⚠️ E la pulizia è un `trap`, non l'ultima riga: il 16/08 la prova a mano ha lasciato
#    tre volumi `vps1777_prova-br-*` sul sistema, trovati il giorno dopo. *L'ultimo
#    metro si paga in tracce.*
set -euo pipefail

ROSSO=$'\033[31m'; VERDE=$'\033[32m'; GIALLO=$'\033[33m'; FINE=$'\033[0m'
ok()   { printf '  %s✓%s %s\n' "$VERDE" "$FINE" "$1"; }
ko()   { printf '  %s✗%s %s\n' "$ROSSO" "$FINE" "$1"; ESITO=1; }
info() { printf '    %s\n' "$1"; }
ESITO=0

QUI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$QUI/../.." && pwd)"
MARCA="provaciclo-$$"
# alfa e beta sono volumi CORE; gamma è il volume ARCHIVIO (29/08, backup a due
# livelli): il test dichiara a backup.sh quale nome logico appartiene al livello
# archivio (VOLUMI_ARCHIVIO) esattamente come in produzione fa `archive-data`.
VOLUMI=("vps1777_${MARCA}-alfa" "vps1777_${MARCA}-beta" "vps1777_${MARCA}-gamma")
VOL_ARCHIVIO="${MARCA}-gamma"
TMP=""

# shellcheck disable=SC2329  # invocata dal `trap` qui sotto: shellcheck non lo vede.
#   La disable è sull'INVOCAZIONE mancante, non sul contenuto — e sta scritta perché il
#   gate pre-commit locale è più severo della CI (rifiuta anche gli `info`), quindi il
#   prossimo che tocca questo file lo scoprirebbe con un commit respinto.
pulisci() {
  local rc=$?
  for v in "${VOLUMI[@]}"; do docker volume rm -f "$v" >/dev/null 2>&1 || true; done
  [ -n "$TMP" ] && rm -rf "$TMP"
  return "$rc"
}
trap pulisci EXIT

echo "🔄 ciclo backup → restore (test-ciclo-backup-restore.sh)"
echo

# ───── prerequisiti: SALTARE non è passare ─────
# Un test che non può girare deve dirlo con un exit code suo (2), non uscire 0:
# «verde» e «non eseguito» si leggono uguali in un log di CI, ed è il modo in cui un
# presidio smette di proteggere senza che nessuno se ne accorga.
manca=""
for c in docker age tar; do command -v "$c" >/dev/null || manca="$manca $c"; done
if [ -n "$manca" ]; then
  printf '  %s⊘ SALTATO%s — manca:%s\n' "$GIALLO" "$FINE" "$manca"
  echo "    (exit 2 = non eseguito. NON è un verde.)"
  exit 2
fi
docker info >/dev/null 2>&1 || {
  printf '  %s⊘ SALTATO%s — docker non risponde (demone spento o niente permessi)\n' "$GIALLO" "$FINE"
  exit 2
}

TMP="$(mktemp -d)"
mkdir -p "$TMP/repo/tools" "$TMP/volumi/${MARCA}-alfa/sotto" "$TMP/volumi/${MARCA}-beta" \
         "$TMP/volumi/${VOL_ARCHIVIO}/db"
cp "$REPO/tools/backup.sh" "$REPO/tools/restore.sh" "$TMP/repo/tools/"

# ───── i dati da salvare: contenuto noto, di cui conosciamo lo sha ─────
printf 'dato alfa, riga uno\n' > "$TMP/volumi/${MARCA}-alfa/uno.txt"
printf 'dato alfa, annidato\n' > "$TMP/volumi/${MARCA}-alfa/sotto/due.txt"
head -c 4096 /dev/urandom          > "$TMP/volumi/${MARCA}-alfa/binario.bin"
printf 'dato beta\n'               > "$TMP/volumi/${MARCA}-beta/tre.txt"
# il volume archivio: un DB SQLite VERO con la tabella `meta` — così il core
# esporta la sua `description` come fa in produzione (serve sqlite3; se manca il
# caso ⑨ lo dice e non lo finge).
printf 'dato gamma, archivio\n'    > "$TMP/volumi/${VOL_ARCHIVIO}/db/quattro.txt"
if command -v sqlite3 >/dev/null; then
  sqlite3 "$TMP/volumi/${VOL_ARCHIVIO}/db/prova.db" \
    "CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT); INSERT INTO meta VALUES('description','scheda di prova, riga uno'); INSERT INTO meta VALUES('ruolo','riservato');"
  # e accanto il suo indice per senso, che `meta` non ce l'ha (13/10/2026)
  sqlite3 "$TMP/volumi/${VOL_ARCHIVIO}/db/prova.vec.db" "CREATE TABLE vettori(id INTEGER);"
  mkdir -p "$TMP/volumi/${VOL_ARCHIVIO}/temi"
  printf '{"7":"riservato"}' > "$TMP/volumi/${VOL_ARCHIVIO}/temi/marchi.json"
  printf '{"ids":[7]}' > "$TMP/volumi/${VOL_ARCHIVIO}/temi/stato.json"
fi
# dalla 0.98.71 l'indice della ricerca per senso resta fuori dal backup (si ricalcola): ciò che deve tornare è il resto
ATTESO="$(cd "$TMP/volumi" && find . -type f ! -name '*.vec.db' -print0 | sort -z \
          | xargs -0 sha256sum | sha256sum | cut -d' ' -f1)"
info "impronta dei dati di partenza: ${ATTESO:0:16}…  ($(cd "$TMP/volumi" && find . -type f | wc -l) file su 3 volumi, 1 di archivio)"

# ───── chiave age di prova, usata e buttata ─────
age-keygen -o "$TMP/chiave.txt" 2>/dev/null
grep 'public key' "$TMP/chiave.txt" | sed 's/.*: //' > "$TMP/repo/tools/age-recipients.txt"
[ -s "$TMP/repo/tools/age-recipients.txt" ] || { ko "age-keygen non ha dato una chiave"; exit 1; }

# ───── ① BACKUP — i DUE livelli in un giro solo (primo giro: l'archivio è dovuto) ─────
if BACKUP_VOLUMES_DIR="$TMP/volumi" VOLUMI_ARCHIVIO="$VOL_ARCHIVIO" \
     bash "$TMP/repo/tools/backup.sh" >"$TMP/backup.log" 2>&1; then
  ok "backup.sh esce 0"
else
  ko "backup.sh è fallito (rc $?)"; sed 's/^/      /' "$TMP/backup.log" | tail -15; exit 1
fi
# nomi generati da backup.sh (timestamp): nessun carattere strano — stessa disable di restore.sh:64
# shellcheck disable=SC2012
ARCHIVIO="$(ls -1t "$TMP/repo/backups"/vps1777-*.tar.age 2>/dev/null | head -1 || true)"
[ -n "$ARCHIVIO" ] || { ko "nessun archivio prodotto in backups/"; exit 1; }
ok "core cifrato: $(basename "$ARCHIVIO") ($(du -h "$ARCHIVIO" | cut -f1))"
# shellcheck disable=SC2012
ARCHIVIO_A="$(ls -1t "$TMP/repo/backups/archivio"/vps1777-archivio-*.tar.age 2>/dev/null | head -1 || true)"
if [ -n "$ARCHIVIO_A" ]; then
  ok "archivio cifrato: archivio/$(basename "$ARCHIVIO_A") ($(du -h "$ARCHIVIO_A" | cut -f1))"
else
  ko "nessun backup ARCHIVIO in backups/archivio/ al primo giro (era dovuto: mai fatto prima)"
  sed 's/^/      /' "$TMP/backup.log" | tail -15; exit 1
fi
# il sidecar dice il livello e la compressione — chi ripristina a mano parte da lì
for f in "$ARCHIVIO" "$ARCHIVIO_A"; do
  grep -q '^compressione: ' "$f.meta" 2>/dev/null || ko "sidecar senza 'compressione:' — $(basename "$f").meta"
done
if grep -q '^tier: core$' "$ARCHIVIO.meta" && grep -q '^tier: archivio$' "$ARCHIVIO_A.meta"; then
  ok "i sidecar dichiarano il livello (core / archivio) e la compressione"
else
  ko "i sidecar non dichiarano il livello giusto"
fi

# la cifratura è VERA: il contenuto in chiaro non si legge in NESSUNO dei due
if grep -qa 'dato alfa, riga uno' "$ARCHIVIO" || grep -qa 'dato gamma' "$ARCHIVIO_A"; then
  ko "il testo in chiaro si legge DENTRO l'archivio: non è cifrato"
else
  ok "il testo in chiaro non compare negli archivi (cifratura age applicata)"
fi

# ───── ①-bis LA DIVISIONE È QUELLA DICHIARATA: il volume archivio NON sta nel core ─────
# Si guarda DENTRO il core decifrato: un test che leggesse solo i nomi dei file
# non saprebbe se il livello ha davvero lasciato fuori i 9,7 GB che deve.
mkdir -p "$TMP/core-aperto"
# stessa scelta del compressore che fa backup.sh su questa macchina (zstd, poi
# gzip, poi niente): qui non si prova il riconoscimento dal magic — quello è
# mestiere di restore.sh, ed è provato al passo ③ — ma la DIVISIONE dei livelli.
if command -v zstd >/dev/null; then decomprimi() { zstd -dc; }
elif command -v gzip >/dev/null; then decomprimi() { gzip -dc; }
else decomprimi() { cat; }
fi
age -d -i "$TMP/chiave.txt" "$ARCHIVIO" 2>/dev/null | decomprimi | tar -C "$TMP/core-aperto" -xf - 2>/dev/null || true
if [ -f "$TMP/core-aperto/volumes/vps1777_${VOL_ARCHIVIO}.tar" ]; then
  ko "il volume ARCHIVIO ($VOL_ARCHIVIO) sta anche nel CORE: i due livelli non dividono niente"
elif [ -f "$TMP/core-aperto/volumes/vps1777_${MARCA}-alfa.tar" ]; then
  ok "il core contiene i volumi core e NON quello d'archivio (divisione verificata dentro il tar)"
else
  ko "non riesco a leggere il core decifrato (nessun volumes/*.tar dentro)"
fi
if command -v sqlite3 >/dev/null; then
  if grep -q 'scheda di prova, riga uno' "$TMP/core-aperto/descrizioni/prova.txt" 2>/dev/null; then
    ok "la description del DB è nel core (descrizioni/prova.txt): l'unica parte non rigenerabile dell'archivio viaggia ogni notte"
  else
    ko "la description del DB NON è nel core (descrizioni/prova.txt manca o è vuota)"
  fi
  # 12/10/2026: anche il ruolo, che decide se un DB entra nelle ricerche di default
  if grep -qx 'riservato' "$TMP/core-aperto/ruoli/prova.txt" 2>/dev/null; then
    ok "il ruolo del DB è nel core (ruoli/prova.txt): un riservato resta riservato dopo un restore"
  else
    ko "il ruolo del DB NON è nel core (ruoli/prova.txt manca o è diverso)"
  fi
  # 07/11/2026: i marchi della mappa dei temi, scritti a mano e decisivi come il ruolo
  if grep -q 'riservato' "$TMP/core-aperto/temi/marchi.json" 2>/dev/null && [ -s "$TMP/core-aperto/temi/stato.json" ]; then
    ok "i marchi dei temi sono nel core (temi/): un tema riservato resta riservato dopo un restore"
  else
    ko "i marchi dei temi NON sono nel core (temi/marchi.json o stato.json mancano)"
  fi
  # 13/10/2026: l'indice `.vec.db` non è un archivio, niente avviso e niente file vuoto per lui
  if grep -q 'description non leggibile' "$TMP/backup.log" || [ -e "$TMP/core-aperto/descrizioni/prova.vec.txt" ]; then
    ko "l'indice prova.vec.db è trattato come un archivio (avviso nel log o descrizioni/prova.vec.txt nel core)"
  else
    ok "l'indice prova.vec.db è saltato: nessun avviso, nessun file vuoto nel core"
  fi
else
  info "⚪ sqlite3 assente qui: l'export delle description non è provato (backup.sh lo dichiara nel log)"
fi

# ───── ①-ter IL PASSO: un secondo giro subito dopo NON rifà l'archivio; forzato sì ─────
if BACKUP_VOLUMES_DIR="$TMP/volumi" VOLUMI_ARCHIVIO="$VOL_ARCHIVIO" \
     bash "$TMP/repo/tools/backup.sh" >"$TMP/backup2.log" 2>&1; then
  n_a="$(find "$TMP/repo/backups/archivio" -name 'vps1777-archivio-*.tar.age' | wc -l)"
  if [ "$n_a" = "1" ]; then
    ok "secondo giro nello stesso giorno: nessun nuovo archivio (ne è dovuto uno ogni 7 giorni)"
  else
    ko "secondo giro: attesi 1 archivio, trovati $n_a — il passo settimanale non viene rispettato"
  fi
else
  ko "il secondo backup.sh è fallito"; sed 's/^/      /' "$TMP/backup2.log" | tail -10
fi
sleep 1   # il nome porta i secondi: due archivi nello stesso secondo si sovrascriverebbero
if BACKUP_VOLUMES_DIR="$TMP/volumi" VOLUMI_ARCHIVIO="$VOL_ARCHIVIO" \
     bash "$TMP/repo/tools/backup.sh" --archivio >"$TMP/backup3.log" 2>&1; then
  n_a="$(find "$TMP/repo/backups/archivio" -name 'vps1777-archivio-*.tar.age' | wc -l)"
  if [ "$n_a" = "2" ]; then
    ok "--archivio lo forza: 2 archivi (n e n-1), ed è quanto la ritenzione tiene"
  else
    ko "--archivio: attesi 2 archivi, trovati $n_a"
  fi
else
  ko "backup.sh --archivio è fallito"; sed 's/^/      /' "$TMP/backup3.log" | tail -10
fi
# Tre giri nello stesso giorno ⇒ la ritenzione del core («UNO per giorno, il più
# recente») ha già potato i primi due: si ripunta ai file che ESISTONO. La prima
# stesura teneva il nome del primo giro e il restore rispondeva «input non
# trovato» — il banco ha morso il test, non lo script, ed è il verso giusto.
# shellcheck disable=SC2012
ARCHIVIO="$(ls -1t "$TMP/repo/backups"/vps1777-*.tar.age 2>/dev/null | head -1 || true)"
# shellcheck disable=SC2012
ARCHIVIO_A="$(ls -1t "$TMP/repo/backups/archivio"/vps1777-archivio-*.tar.age 2>/dev/null | head -1 || true)"

# ───── ② SVUOTA: i volumi di destinazione non esistono ─────
for v in "${VOLUMI[@]}"; do docker volume rm -f "$v" >/dev/null 2>&1 || true; done
esistenti="$(docker volume ls -q | grep -cE "^vps1777_${MARCA}-" || true)"
# if-then-else e non `A && ok || ko`: in quella forma un `ok` che fallisse farebbe
# partire ANCHE il `ko` (SC2015), e in un file il cui unico prodotto è un verdetto
# la fragilità sta proprio lì.
if [ "$esistenti" = "0" ]; then
  ok "partenza pulita: 0 volumi ${MARCA}"
else
  ko "c'erano già $esistenti volumi ${MARCA}"
fi

# ───── ③ RESTORE — DUE restore, uno per livello, com'è il disaster recovery vero ─────
if AGE_KEY="$TMP/chiave.txt" bash "$TMP/repo/tools/restore.sh" --yes \
     --volumes-only "${VOLUMI[0]},${VOLUMI[1]}" "$ARCHIVIO" >"$TMP/restore.log" 2>&1; then
  ok "restore.sh (core) esce 0"
else
  ko "restore.sh (core) è fallito (rc $?)"; sed 's/^/      /' "$TMP/restore.log" | tail -20; exit 1
fi
if AGE_KEY="$TMP/chiave.txt" bash "$TMP/repo/tools/restore.sh" --yes \
     --volumes-only "${VOLUMI[2]}" "$ARCHIVIO_A" >"$TMP/restore-a.log" 2>&1; then
  ok "restore.sh (archivio) esce 0 — formato riconosciuto: $(grep -o 'formato: .*' "$TMP/restore-a.log" | head -1)"
else
  ko "restore.sh (archivio) è fallito (rc $?)"; sed 's/^/      /' "$TMP/restore-a.log" | tail -20; exit 1
fi
# Il livello archivio non porta config né segreti: va DETTO come un fatto, non con due avvisi
# «NON ripristinati» che su un restore si leggono come un guasto (collaudo del 23/11/2026).
# I due restore qui sopra usano --volumes-only, che quel passo lo salta: questo lo percorre.
if AGE_KEY="$TMP/chiave.txt" bash "$TMP/repo/tools/restore.sh" --yes "$ARCHIVIO_A" >"$TMP/restore-a2.log" 2>&1 \
   && grep -q "Livello archivio: questo backup non contiene config né segreti" "$TMP/restore-a2.log" \
   && ! grep -q "NON ripristinat" "$TMP/restore-a2.log"; then
  ok "restore (archivio, intero): dice che config e segreti stanno nel core, senza avvisi di guasto"
else
  ko "restore (archivio, intero): fallito, o avvisi «NON ripristinati» su un backup che non li contiene"
  sed 's/^/      /' "$TMP/restore-a2.log" | tail -12
fi

# ───── ③-bis IL CORE INTERO, come su una macchina nuova: le cartelle di lavoro ─────
# «Disaster recovery» fa clone, restore, `up`. Le cartelle che gli installatori creano
# (onboarding, var, releases) dopo un clone non esistono: al primo `up` Docker creava
# `onboarding/` come root e il gateway non ci poteva scrivere (misurato il 06/12/2026 su una
# macchina vera). Il restore del core le deve lasciare pronte, di chi lo lancia, a 700.
rm -rf "$TMP/repo/onboarding" "$TMP/repo/var" "$TMP/repo/releases"
if AGE_KEY="$TMP/chiave.txt" bash "$TMP/repo/tools/restore.sh" --yes "$ARCHIVIO" >"$TMP/restore-core2.log" 2>&1; then
  ok "restore.sh (core, intero) esce 0"
else
  ko "restore.sh (core, intero) è fallito (rc $?)"; sed 's/^/      /' "$TMP/restore-core2.log" | tail -12
fi
_pronte=1
for d in onboarding var backups releases; do
  [ -d "$TMP/repo/$d" ] && [ "$(stat -c %U "$TMP/repo/$d")" = "$(id -un)" ] || _pronte=0
done
for d in onboarding var backups; do
  [ "$(stat -c %a "$TMP/repo/$d" 2>/dev/null)" = "700" ] || _pronte=0
done
if [ "$_pronte" = 1 ]; then
  ok "dopo il restore del core le cartelle di lavoro ci sono, sono di chi lo lancia, a 700"
else
  ko "dopo il restore del core mancano cartelle di lavoro (o non sono tue, o non sono a 700)"
  stat -c '      %A %U %n' "$TMP/repo"/onboarding "$TMP/repo"/var "$TMP/repo"/releases 2>&1 || true
fi

# E se una cartella c'è già ma è di root (Docker l'ha creata a un `up` fatto prima del restore)?
# Non si dice «pronte»: si dice quale, e che cosa fare prima di riavviare.
rmdir "$TMP/repo/onboarding"
docker run --rm -v "$TMP/repo:/r" --entrypoint sh busybox:latest -c 'mkdir /r/onboarding' >/dev/null
AGE_KEY="$TMP/chiave.txt" bash "$TMP/repo/tools/restore.sh" --yes "$ARCHIVIO" >"$TMP/restore-core3.log" 2>&1 || true
if grep -q "Cartelle di lavoro NON pronte: onboarding" "$TMP/restore-core3.log" \
   && ! grep -q "Cartelle di lavoro pronte" "$TMP/restore-core3.log"; then
  ok "una cartella di root non passa per «pronta»: il restore dice quale e come rimediare"
else
  ko "con onboarding/ di root il restore non lo dice (o dice «pronte»)"
  grep -n "Cartelle" "$TMP/restore-core3.log" | sed 's/^/      /'
fi
docker run --rm -v "$TMP/repo:/r" --entrypoint sh busybox:latest -c 'rmdir /r/onboarding' >/dev/null

# ───── ④ I DATI CI SONO ANCORA? il confronto è sui byte, non sui nomi ─────
mkdir -p "$TMP/riletto"
for v in "${VOLUMI[@]}"; do
  corto="${v#vps1777_}"
  mkdir -p "$TMP/riletto/$corto"
  docker run --rm -v "$v:/src:ro" -v "$TMP/riletto/$corto:/dst" \
    --entrypoint sh busybox:latest -c 'cp -a /src/. /dst/ 2>/dev/null || true' >/dev/null
done
RILETTO="$(cd "$TMP/riletto" && find . -type f -print0 | sort -z \
           | xargs -0 sha256sum | sha256sum | cut -d' ' -f1)"
if [ "$RILETTO" = "$ATTESO" ]; then
  ok "i dati ripristinati sono IDENTICI: sha ${RILETTO:0:16}…"
else
  ko "i dati ripristinati DIFFERISCONO"
  info "atteso  ${ATTESO:0:16}…"
  info "riletto ${RILETTO:0:16}…"
  info "file di partenza, senza l'indice: $(cd "$TMP/volumi" && find . -type f ! -name '*.vec.db' | wc -l) · riletti: $(cd "$TMP/riletto" && find . -type f | wc -l)"
fi

if [ -z "$(find "$TMP/riletto" -name '*.vec.db')" ] && grep -q "li riallinea il giro notturno" "$TMP"/*.log; then
  ok "l'indice prova.vec.db non è nel backup, e il ripristino dice come rifarlo"
else
  ko "l'indice prova.vec.db è tornato dal backup, o il ripristino non dice come rifarlo"
fi

# ⑤ la controprova che il confronto sappia dire di NO: se cambio un byte, deve differire.
# Senza, un'impronta calcolata male darebbe «identici» su qualunque cosa — è la forma
# che il 10/08 ci ha dato una CONFERMA FALSA (un predicato che non può fallire afferma).
printf 'x' >> "$TMP/riletto/${MARCA}-beta/tre.txt"
SPORCO="$(cd "$TMP/riletto" && find . -type f -print0 | sort -z \
          | xargs -0 sha256sum | sha256sum | cut -d' ' -f1)"
if [ "$SPORCO" != "$ATTESO" ]; then
  ok "controprova: un byte cambiato ⇒ l'impronta cambia"
else
  ko "controprova FALLITA: l'impronta non distingue i contenuti"
fi

# ───── ⑥ LO SNAPSHOT PRE-UPDATE: una CARTELLA di <volume>.tar, in chiaro ─────
# È l'altro ingresso di restore.sh, quello di `vps1777 rollback --with-data` e del ritorno
# automatico dopo una migrazione che ha toccato i dati. Dal 24/11/2026 (0.98.13) moriva in
# silenzio subito dopo «Snapshot trovato»: una riga leggeva il MANIFEST.txt, che in una
# cartella di snapshot non c'è, e con `set -euo pipefail` il `sed` fallito chiudeva lo
# script, a stack già fermo. Nessuna prova percorreva questo ingresso: l'ha trovato il
# 06/12/2026 il primo rollback coi dati fatto su una macchina vera. Qui lo si percorre
# con gli stessi argomenti che usa la CLI.
SNAP="$TMP/repo/var/snapshot/pre-update/0.0.1-prova"
mkdir -p "$SNAP"
for v in "${VOLUMI[0]}" "${VOLUMI[1]}"; do
  docker run --rm -v "$v:/src:ro" -v "$SNAP:/dst" --entrypoint sh busybox:latest \
    -c "tar -C /src -cf /dst/${v#vps1777_}.tar ." >/dev/null
done
# dopo lo snapshot i dati cambiano: un file in più, che il ripristino deve togliere
docker run --rm -v "${VOLUMI[0]}:/dst" --entrypoint sh busybox:latest \
  -c 'echo scritto-dopo > /dst/DOPO-LO-SNAPSHOT.txt' >/dev/null
if bash "$TMP/repo/tools/restore.sh" --yes \
     --volumes-only "${VOLUMI[0]#vps1777_},${VOLUMI[1]#vps1777_}" "$SNAP" >"$TMP/restore-snap.log" 2>&1; then
  ok "restore.sh (cartella di snapshot) esce 0"
else
  ko "restore.sh (cartella di snapshot) è fallito (rc $?)"; sed 's/^/      /' "$TMP/restore-snap.log" | tail -12
fi
if grep -q "Volumi ripristinati: 2" "$TMP/restore-snap.log"; then
  ok "lo snapshot ha ripristinato i due volumi"
else
  ko "lo snapshot non dice «Volumi ripristinati: 2»"
fi
DOPO="$(docker run --rm -v "${VOLUMI[0]}:/src:ro" --entrypoint sh busybox:latest \
        -c 'ls -A /src | wc -l; [ -e /src/DOPO-LO-SNAPSHOT.txt ] && echo RIMASTO || echo TOLTO' | tr '\n' ' ')"
case "$DOPO" in
  0*)        ko "dopo lo snapshot il volume è vuoto" ;;
  *TOLTO*)   ok "i dati sono quelli dello snapshot: il file scritto dopo non c'è più" ;;
  *)         ko "il file scritto dopo lo snapshot c'è ancora: i dati non sono tornati indietro" ;;
esac

echo
if [ "$ESITO" = 0 ]; then
  printf '%s✅ il ciclo backup → restore funziona end-to-end%s\n' "$VERDE" "$FINE"
else
  printf '%s⛔ il ciclo backup → restore è ROTTO%s\n' "$ROSSO" "$FINE"
fi
exit "$ESITO"
