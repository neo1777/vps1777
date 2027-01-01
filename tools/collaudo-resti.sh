#!/usr/bin/env bash
# collaudo-resti.sh — dopo una disinstallazione, che cosa è rimasto di vps1777 su questa macchina?
#
# USO (sulla macchina appena smontata, come l'utente che ha installato)
#   bash tools/collaudo-resti.sh            # conta e dice che cosa resta
#   bash tools/collaudo-resti.sh --help
#
# PERCHÉ ESISTE (06/12/2026). Un lettore esterno ha installato vps1777 su una macchina vuota
#   seguendo solo le guide, e poi l'ha smontato seguendo «Disinstallazione». Dopo i comandi
#   della guida restavano due reti Docker, ~2 GB di immagini, la password admin in chiaro e tre
#   segnatempo dei timer: la guida non ne nominava nessuno. L'installazione era stata collaudata
#   su macchine vere più volte; la disinstallazione mai. Di quella sezione avevamo misurato ciò
#   che i comandi TOLGONO (container e volumi: zero), non ciò che LASCIANO.
#   ⇒ una guida che dice «fatto» è una dichiarazione; questo script è una misura. È il gemello,
#   per il ritorno, di `collaudo-da-fuori.sh`.
#
# CHE COSA GUARDA: container, volumi e reti del progetto compose (per etichetta); le immagini
#   di vps1777; le unit systemd, la CLI e i segnatempo dei timer; i file coi segreti in chiaro
#   in ~/.config/vps1777/.
#
# ⚠️ CHE COSA NON GUARDA, dichiarato:
#   - la cartella del repo (da dentro non so dove l'hai clonata; se lanci lo script da lì, c'è);
#   - `age-key.txt` in ~/.config/vps1777/: è la chiave privata dei backup e NON va tolta finché
#     conservi un backup. Se c'è lo dico, ma non è un resto;
#   - ciò che la guida lascia per scelta: `fail2ban`, `unattended-upgrades`, Docker;
#   - un resto di un tipo che questo script non conosce: per quello serve un `find` sulla
#     macchina, e se lo trovi va aggiunto qui.
#
# I TRE STATI, non due:
#   0  non resta niente di ciò che guardo
#   1  resta qualcosa — e si dice CHE COSA e con quale comando si toglie
#   2  non ho potuto guardare (manca docker, o il demone non risponde): non è «pulito»
#
# Le variabili RESTI_* servono alla prova (tools/tests/test-collaudo-resti.sh): spostano la
# radice del sistema, la cartella di configurazione e il nome del progetto. In uso vero non si
# toccano.
set -uo pipefail

case "${1:-}" in
  -h|--help) sed -n '2,36p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
  "") ;;
  *) echo "argomento sconosciuto: $1 (--help per l'uso)" >&2; exit 2 ;;
esac

RADICE="${RESTI_RADICE:-}"
CONFIG="${RESTI_CONFIG:-${XDG_CONFIG_HOME:-$HOME/.config}/vps1777}"
PROGETTO="${RESTI_PROGETTO:-vps1777}"
IMMAGINI="${RESTI_IMMAGINI:-/vps1777-}"

command -v docker >/dev/null 2>&1 || { echo "⚪ non ho potuto guardare: docker non c'è su questa macchina" >&2; exit 2; }
docker info >/dev/null 2>&1 || { echo "⚪ non ho potuto guardare: il demone Docker non risponde (sei nel gruppo docker?)" >&2; exit 2; }

resti=0
resta() { # $1 = che cosa, $2 = quante, $3 = come si toglie
  [ "$2" -gt 0 ] || return 0
  resti=$((resti + 1))
  printf '  🔴 %s: %s\n       si toglie con: %s\n' "$1" "$2" "$3"
}
conta() { grep -c . || true; }

etichetta="label=com.docker.compose.project=$PROGETTO"
resta "container del progetto" "$(docker ps -aq --filter "$etichetta" | conta)" \
  "docker compose down -v --remove-orphans   (dalla cartella del repo)"
resta "volumi del progetto" "$(docker volume ls -q --filter "$etichetta" | conta)" \
  "docker volume ls -q --filter $etichetta | xargs -r docker volume rm   (\`down -v\` non conosce quelli degli overlay)"
resta "reti del progetto" "$(docker network ls -q --filter "$etichetta" | conta)" \
  "docker network ls -q --filter $etichetta | xargs -r docker network rm"
resta "immagini di vps1777" "$(docker images --format '{{.Repository}}' | grep -c -- "$IMMAGINI" || true)" \
  "docker image prune -a   (toglie TUTTE le immagini senza container, non solo queste)"

unit="$(find "$RADICE/etc/systemd/system" -maxdepth 1 -name 'vps1777-*' 2>/dev/null | conta)"
resta "unit systemd" "$unit" \
  "le prime due righe della «Disinstallazione» di docs/INSTALL.md (disable --now, poi rm e daemon-reload)"
cli=0; [ -e "$RADICE/usr/local/bin/vps1777" ] && cli=1
resta "la CLI in /usr/local/bin" "$cli" "sudo rm -f /usr/local/bin/vps1777"
resta "segnatempo dei timer" "$(find "$RADICE/var/lib/systemd/timers" -maxdepth 1 -name 'stamp-vps1777-*' 2>/dev/null | conta)" \
  "sudo rm -f /var/lib/systemd/timers/stamp-vps1777-*"
resta "file coi segreti in chiaro in $CONFIG" \
  "$(find "$CONFIG" -maxdepth 1 -type f \( -name 'admin-password-*.txt' -o -name 'gateway-secret-*.txt' \) 2>/dev/null | conta)" \
  "rm -f $CONFIG/admin-password-*.txt $CONFIG/gateway-secret-*.txt"

[ -f "$CONFIG/age-key.txt" ] && echo "  ℹ️  $CONFIG/age-key.txt c'è: è la chiave privata dei backup, NON è un resto. Tienila finché conservi un backup."

if [ "$resti" -eq 0 ]; then
  echo "✅ di vps1777 non resta niente di ciò che questo script guarda (la cartella del repo non la guardo)"
  exit 0
fi
echo "⛔ restano $resti cose di vps1777 su questa macchina"
exit 1
