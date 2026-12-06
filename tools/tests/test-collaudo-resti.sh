#!/usr/bin/env bash
# tools/collaudo-resti.sh provato DAVVERO: una «macchina» finta (radice e cartella di
# configurazione in una cartella temporanea, un progetto compose dal nome di prova) in cui si
# mettono e si tolgono, uno alla volta, i resti che lo strumento deve vedere.
# Non tocca niente che si chiami vps1777 sulla macchina su cui gira.
#
# Che cosa deve reggere:
#   A. su una macchina pulita esce 0;
#   B. ognuno degli otto resti, da solo, lo fa uscire 1 e viene nominato;
#   C. la chiave dei backup nella cartella di configurazione NON è un resto (esce 0 e lo dice);
#   D. tolto tutto, torna a 0;
#   E. un argomento sconosciuto esce 2, non 0.
# Esce: 0 tutto regge · 1 qualcosa non regge · 2 non eseguito (docker assente): NON è un verde.
set -uo pipefail
QUI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; STRUMENTO="$QUI/../collaudo-resti.sh"
if ! command -v docker >/dev/null || ! docker info >/dev/null 2>&1; then
  echo "  ⊘ SALTATO — docker non c'è o non risponde (exit 2 = non eseguito, NON è un verde)"; exit 2
fi
P="provaresti-$$"; T="$(mktemp -d)"; ESITO=0
IMG="busybox:latest"
# shellcheck disable=SC2329  # invocata dal trap
pulisci() {
  docker rm -f "$P-c" >/dev/null 2>&1 || true
  docker volume rm -f "$P-v" >/dev/null 2>&1 || true
  docker network rm "$P-n" >/dev/null 2>&1 || true
  docker rmi "$P/vps1777-finta:prova" >/dev/null 2>&1 || true
  rm -rf "$T"
}
trap pulisci EXIT
mkdir -p "$T/radice/etc/systemd/system" "$T/radice/usr/local/bin" "$T/radice/var/lib/systemd/timers" "$T/config"
guarda() { RESTI_RADICE="$T/radice" RESTI_CONFIG="$T/config" RESTI_PROGETTO="$P" RESTI_IMMAGINI="$P/vps1777-" \
             bash "$STRUMENTO" "$@" >"$T/uscita" 2>&1; }
ok() { printf '  ✓ %s\n' "$1"; }
ko() { printf '  ✗ %s\n' "$1"; sed 's/^/      /' "$T/uscita"; ESITO=1; }
attendi() { # $1 = esito atteso, $2 = parola che l'uscita deve avere, $3 = che cosa si sta provando
  guarda; local rc=$?
  if [ "$rc" = "$1" ] && grep -q -- "$2" "$T/uscita"; then ok "$3"; else ko "$3 (esito $rc, atteso $1 con «$2»)"; fi
}
ETI="com.docker.compose.project=$P"

attendi 0 "non resta niente" "A. macchina pulita: esce 0"

docker create --name "$P-c" --label "$ETI" "$IMG" true >/dev/null
attendi 1 "container del progetto: 1" "B1. un container del progetto"
docker rm -f "$P-c" >/dev/null

docker volume create --label "$ETI" "$P-v" >/dev/null
attendi 1 "volumi del progetto: 1" "B2. un volume del progetto"
docker volume rm "$P-v" >/dev/null

docker network create --label "$ETI" "$P-n" >/dev/null
attendi 1 "reti del progetto: 1" "B3. una rete del progetto (ciò che --remove-orphans lascia)"
docker network rm "$P-n" >/dev/null

docker tag "$IMG" "$P/vps1777-finta:prova"
attendi 1 "immagini di vps1777: 1" "B4. un'immagine di vps1777"
docker rmi "$P/vps1777-finta:prova" >/dev/null

touch "$T/radice/etc/systemd/system/vps1777-update.path"
attendi 1 "unit systemd: 1" "B5. una unit systemd"
rm "$T/radice/etc/systemd/system/vps1777-update.path"

touch "$T/radice/usr/local/bin/vps1777"
attendi 1 "la CLI in /usr/local/bin: 1" "B6. la CLI"
rm "$T/radice/usr/local/bin/vps1777"

touch "$T/radice/var/lib/systemd/timers/stamp-vps1777-check-update.timer"
attendi 1 "segnatempo dei timer: 1" "B7. un segnatempo di timer"
rm "$T/radice/var/lib/systemd/timers/stamp-vps1777-check-update.timer"

touch "$T/config/admin-password-20260101-000000.txt" "$T/config/gateway-secret-20260101-000000.txt"
attendi 1 "segreti in chiaro in .*: 2" "B8. i due file coi segreti in chiaro"
rm "$T/config/"*.txt

touch "$T/config/age-key.txt"
attendi 0 "NON è un resto" "C. la chiave dei backup non è un resto, e lo dice"

attendi 0 "non resta niente" "D. tolto tutto: di nuovo 0"

guarda --qualcosa; rc=$?
if [ "$rc" = 2 ]; then ok "E. un argomento sconosciuto esce 2"; else ko "E. argomento sconosciuto: esito $rc, atteso 2"; fi

exit "$ESITO"
