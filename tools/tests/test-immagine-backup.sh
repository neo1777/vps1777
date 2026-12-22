#!/usr/bin/env bash
# L'immagine dei backup, ACCESA coi vincoli veri: niente rete, rootfs in sola lettura, tre capability.
#
# PERCHÉ ESISTE (22/12/2026, H82). Le prove sul compose leggono la configurazione, e una
# configurazione letta non dice se crond parte, se riesce a lanciare il lavoro, se backup.sh trova
# dove scrivere. Qui si usa l'overlay VERO (compose.ops.backup.yaml) con volumi finti, si fa partire
# il backup DAL CRON (è lì che le capability contano: a mano riesce anche senza SETUID) e si apre ciò
# che ha scritto. In più: i dump in chiaro non restano in /tmp, né dopo un giro né dopo un `down`, e
# due backup insieme non si cancellano i file a vicenda.
#
# L'immagine: $IMMAGINE_BACKUP se c'è (la CI passa quella appena costruita), altrimenti la costruisce.
# ESITO  0 = tutto bene · 1 = qualcosa no · 2 = non eseguito (manca docker): NON è un verde.
# shellcheck disable=SC2015  # `A && ok … || ko …`: ok stampa ed esce 0, quindi ko gira solo se A è falso
set -euo pipefail

ESITO=0
ok() { printf '  \033[32m✓\033[0m %s\n' "$1"; }
ko() { printf '  \033[31m✗\033[0m %s\n' "$1"; ESITO=1; }
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
P="provabk$$"
T=""

docker info >/dev/null 2>&1 || { echo "  ⊘ SALTATO — docker non risponde (exit 2: non eseguito, non è un verde)"; exit 2; }
if [ -z "${IMMAGINE_BACKUP:-}" ]; then
  IMMAGINE_BACKUP="vps1777-backup:$P"; COSTRUITA=1
  docker build -q -t "$IMMAGINE_BACKUP" "$REPO/services/backup" >/dev/null || { ko "l'immagine non si costruisce"; exit 1; }
fi

T="$(mktemp -d)"
dc() { docker compose --project-directory "$T/repo" -p "$P" -f "$T/repo/compose.yaml" \
         -f "$T/repo/compose.ops.backup.yaml" -f "$T/repo/prova.yaml" --profile ops.backup "$@"; }
# shellcheck disable=SC2329  # la chiama il trap
pulisci() {
  local rc=$?
  dc down -v --remove-orphans >/dev/null 2>&1 || true
  # quelli riempiti prima dell'`up` non hanno l'etichetta di compose: `down -v` non li toglie
  for v in gateway-data archive-data gateway-uploads nlm-artifacts nlm-auth backup-tmp; do
    docker volume rm -f "${P}_$v" >/dev/null 2>&1 || true
  done
  docker run --rm -v "$T:/t" "$IMMAGINE_BACKUP" find /t -mindepth 1 -delete >/dev/null 2>&1 || true
  rm -rf "$T"
  [ "${COSTRUITA:-0}" = 1 ] && docker image rm "$IMMAGINE_BACKUP" >/dev/null 2>&1
  exit "$rc"
}
trap pulisci EXIT

# ── un repo finto con l'overlay e gli script VERI ──
mkdir -p "$T/repo/tools" "$T/repo/secrets" "$T/repo/backups" "$T/fuori"
cp "$REPO/compose.ops.backup.yaml" "$T/repo/"
cp "$REPO/tools/backup.sh" "$REPO/tools/backup-container-setup.sh" "$T/repo/tools/"
printf 'services: {}\nvolumes: {gateway-data: , archive-data: , gateway-uploads: , nlm-artifacts: , nlm-auth: }\n' > "$T/repo/compose.yaml"
printf 'services:\n  backup:\n    image: %s\n    container_name: %s\n' "$IMMAGINE_BACKUP" "$P" > "$T/repo/prova.yaml"
printf 'VPS1777_TAG=0.0.0\n' > "$T/repo/.env"
printf 'segreto-di-prova-%s\n' "$P" > "$T/repo/secrets/finto.txt"
strumento() { docker run --rm --network none -v "$T/fuori:/fuori" -v "$T/repo/backups:/backups:ro" "$IMMAGINE_BACKUP" "$@"; }
strumento sh -c 'age-keygen -pq=false -o /fuori/classica.txt; age-keygen -o /fuori/ibrida.txt; chmod 644 /fuori/*.txt' 2>/dev/null
sed -n 's/^# public key: //p' "$T/fuori/classica.txt" > "$T/repo/tools/age-recipients.txt"
# i volumi, coi permessi dei servizi (uid 1000, 0600): li legge solo chi ha DAC_OVERRIDE
cat > "$T/fuori/s.sql" <<'Q'
CREATE TABLE meta(key TEXT, value TEXT);
INSERT INTO meta VALUES('description', 'scheda di prova');
Q
docker run --rm --network none -v "$T/fuori:/fuori:ro" -v "${P}_gateway-data:/g" -v "${P}_archive-data:/a" -v "${P}_backup-tmp:/r" "$IMMAGINE_BACKUP" sh -c '
  echo "dato del gateway" > /g/utenti.txt; mkdir -p /a/db
  sqlite3 /a/db/prova.db < /fuori/s.sql
  chown -R 1000:1000 /g /a; chmod 600 /g/utenti.txt /a/db/prova.db
  mkdir -p /r/vps1777-backup.ucciso; echo "un segreto in chiaro" > /r/vps1777-backup.ucciso/resto'

# ── ① parte, coi vincoli ──
dc up -d >/dev/null 2>&1 || { ko "il container non parte"; dc logs backup | tail -20; exit 1; }
for _ in $(seq 1 30); do docker exec "$P" pgrep -f crond >/dev/null 2>&1 && break; sleep 0.5; done
docker exec "$P" pgrep -f crond >/dev/null 2>&1 && ok "crond è in piedi" || { ko "crond non parte"; dc logs backup | tail -20; exit 1; }
[ "$(docker inspect -f '{{.HostConfig.NetworkMode}} {{.HostConfig.ReadonlyRootfs}}' "$P")" = "none true" ] \
  && ok "nessuna rete, rootfs in sola lettura" || ko "rete o rootfs non sono quelli dichiarati"
docker exec "$P" sh -c 'ls /sys/class/net' | grep -qvx lo && ko "c'è un'interfaccia di rete oltre a lo" || ok "l'unica interfaccia è lo"
docker exec "$P" sh -c 'echo x > /prova' 2>/dev/null && ko "si scrive nel rootfs" || ok "nel rootfs non si scrive"
[ -z "$(docker exec "$P" ls -A /tmp)" ] && ok "i resti di un giro ucciso sono spariti all'avvio" || ko "in /tmp ci sono ancora i resti in chiaro"

# ── ② il backup lo lancia il CRON ──
docker exec "$P" sh -c 'mkdir -p /tmp/vps1777-backup.stanotte && echo in-chiaro > /tmp/vps1777-backup.stanotte/resto
  sed -i "s/^0 3 /* * /" /cron/root && echo root > /cron/cron.update'
for _ in $(seq 1 150); do docker exec "$P" test -s /backups/ultimo-esito 2>/dev/null && break; sleep 1; done
docker exec "$P" sh -c 'echo "# spento" > /cron/root; echo root > /cron/cron.update'
esito="$(docker exec "$P" cat /backups/ultimo-esito 2>/dev/null || echo mai)"
[ "$esito" = 0 ] && ok "il lavoro di cron è partito ed è uscito 0" \
  || { ko "il lavoro di cron: esito «$esito»"; docker exec "$P" tail -20 /backups/backup.log 2>/dev/null; dc logs backup | tail -5; exit 1; }
[ -z "$(docker exec "$P" ls -A /tmp)" ] && ok "dopo il giro /tmp è vuota, resti compresi" || ko "dopo il giro in /tmp resta qualcosa in chiaro"

# ── ③ si apre, e c'è tutto ──
apri() { # <file in /backups> <chiave> <cartella>
  strumento sh -c "mkdir -p /fuori/$3 && age -d -i /fuori/$2 /backups/$1 | zstd -dc | tar -C /fuori/$3 -xf - && cd /fuori/$3 && for t in volumes/*.tar; do mkdir -p v/\$(basename \$t .tar); tar -C v/\$(basename \$t .tar) -xf \$t; done; chmod -R a+rX /fuori/$3"
}
nome() { docker exec "$P" sh -c "cd /backups && ls -1t $1 | head -1"; }
CORE="$(nome 'vps1777-*.tar.age')"; ARCH="$(nome 'archivio/*.tar.age')"
apri "$CORE" classica.txt core && apri "$ARCH" classica.txt arch || ko "i backup non si aprono"
grep -qs 'dato del gateway' "$T/fuori/core/v/vps1777_gateway-data/utenti.txt" && ok "il volume del gateway è nel core" || ko "manca il volume del gateway"
grep -qs 'scheda di prova' "$T/fuori/core/descrizioni/prova.txt" && ok "la descrizione del DB è nel core (sqlite3)" || ko "manca la descrizione del DB"
grep -qs "$P" "$T/fuori/core/secrets/finto.txt" && ok "i segreti sono nel core" || ko "mancano i segreti"
[ -s "$T/fuori/arch/v/vps1777_archive-data/db/prova.db" ] && ok "l'archivio è nel suo livello" || ko "manca l'archivio"
[ -z "$(find "$T/fuori/core" "$T/fuori/arch" -name '.cp-err' -o -name '.tar-err')" ] && ok "nessun file di servizio dentro il backup" || ko "nel backup è finito .cp-err o .tar-err"

# ── ④ un backup aspetta quello in corso, e una chiave ibrida (age ≥ 1.3) funziona anche lei ──
sed -n 's/^# public key: //p' "$T/fuori/ibrida.txt" > "$T/repo/tools/age-recipients.txt"
# «quello in corso» lo fingiamo: tiene il lucchetto e ha i suoi dump in /tmp
docker exec -d "$P" sh -c 'exec 9</tmp; flock -x 9; mkdir /tmp/vps1777-backup.altro; echo dump > /tmp/vps1777-backup.altro/v.tar
  while [ ! -e /tmp/finito ]; do sleep 0.2; done'
for _ in $(seq 1 30); do docker exec "$P" test -e /tmp/vps1777-backup.altro/v.tar && break; sleep 0.2; done
docker exec "$P" sh -c 'rm -f /backups/vps1777-*'
docker exec -w /vps1777 "$P" bash tools/backup.sh --senza-archivio >"$T/giro.log" 2>&1 & GIRO=$!
sleep 4
docker exec "$P" sh -c 'test -e /tmp/vps1777-backup.altro/v.tar && ! ls /backups/vps1777-*.tar.age >/dev/null 2>&1' \
  && ok "un secondo backup aspetta, e non tocca i dump del primo" || ko "un secondo backup non ha aspettato il primo"
docker exec "$P" touch /tmp/finito
RC=0; wait "$GIRO" || RC=$?
[ "$RC" = 0 ] && ok "finito il primo, il secondo esce 0" || { ko "il secondo esce $RC"; tail -5 "$T/giro.log"; }
apri "$(nome 'vps1777-*.tar.age')" ibrida.txt ibrida || ko "il backup con la chiave ibrida non si apre"
grep -qs 'dato del gateway' "$T/fuori/ibrida/v/vps1777_gateway-data/utenti.txt" \
  && ok "cifrato con una chiave ibrida, si apre ed è intero" || ko "con la chiave ibrida manca il volume"

# ── ⑤ `down` (lo fa restore.sh) e poi `up`: il volume dei dump è lo stesso, e viene svuotato ──
docker exec "$P" sh -c 'echo in-chiaro > /tmp/resto'
prima="$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/tmp"}}{{.Name}}{{end}}{{end}}' "$P")"
dc down --remove-orphans >/dev/null 2>&1; dc up -d >/dev/null 2>&1
for _ in $(seq 1 30); do docker exec "$P" pgrep -f crond >/dev/null 2>&1 && break; sleep 0.5; done
dopo="$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/tmp"}}{{.Name}}{{end}}{{end}}' "$P")"
[ "$prima" = "$dopo" ] && [ -z "$(docker exec "$P" ls -A /tmp)" ] \
  && ok "dopo down e up lo stesso volume, svuotato" || ko "dopo down e up: prima $prima, dopo $dopo, in /tmp «$(docker exec "$P" ls -A /tmp)»"

exit "$ESITO"
