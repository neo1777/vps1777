#!/usr/bin/env bash
# tools/backup-pull.sh — TIRA i backup cifrati dalla VPS su un disco tuo (PC, NAS, HD).
#
# Dal tuo PC, non dalla VPS: la VPS non conosce il tuo disco e non deve — «sei tu
# a scegliere dove portarli» (BACKUP-RESTORE.md). Questo è il gesto, scritto una
# volta invece di ricordato: rsync dei due livelli (`backups/*.tar.age` e
# `backups/archivio/`) più i sidecar `.meta`, SENZA `backups/pre-update/` (gli
# snapshot in chiaro per il rollback: grandi, e non devono lasciare la macchina).
#
# Mai `--delete`: la VPS pota per spazio, il tuo disco tiene la storia. Se un
# giorno vuoi potare anche qui, lo fai tu, a mano, guardando.
#
# Uso:
#   bash tools/backup-pull.sh <host-ssh> <cartella-di-destinazione> [<repo sulla VPS>]
#   es.  bash tools/backup-pull.sh vps1777 /media/io/HD/vps1777-backups
#        (`vps1777` è un alias di ~/.ssh/config: l'indirizzo vive lì, non qui)
#
# Esce 2 se la destinazione non esiste (HD non montato): NON è un verde, ed è
# apposta — un pull che «riesce» su una cartella vuota del disco di sistema è
# il modo in cui un backup finisce nel posto sbagliato senza che nessuno lo veda.
set -euo pipefail

HOST="${1:-}"
DEST="${2:-}"
REMOTE_REPO="${3:-/home/vps1777/vps1777}"
if [ -z "$HOST" ] || [ -z "$DEST" ]; then
  printf 'uso: %s <host-ssh> <cartella-di-destinazione> [<repo sulla VPS>]\n' "$0" >&2
  exit 2
fi
if [ ! -d "$DEST" ]; then
  printf '[✗] destinazione assente: %s (HD non montato?) — niente copiato, exit 2\n' "$DEST" >&2
  exit 2
fi
command -v rsync >/dev/null || { echo "[✗] rsync non installato" >&2; exit 1; }

echo "[*] pull da $HOST:$REMOTE_REPO/backups/ → $DEST/"
# `--timeout`: una connessione che si pianta non resta appesa per sempre. `--partial-dir`: un
# trasferimento interrotto lascia il pezzo in una cartella a parte, non un `.tar.age` troncato
# col nome definitivo, che sembrerebbe un backup buono.
# `--ignore-existing`: un backup non cambia più dopo essere stato scritto, quindi una copia che c'è già non si
# tocca. Senza, un file cambiato sulla macchina avrebbe sovrascritto quello buono preso prima (26/12/2026).
rsync -a --ignore-existing --partial --partial-dir=.rsync-parziale --timeout=300 \
  -e "ssh -o ConnectTimeout=20" --human-readable --info=progress2,stats1 \
  --include='/vps1777-*.tar.age' --include='/vps1777-*.tar.age.meta' \
  --include='/archivio/' --include='/archivio/vps1777-archivio-*.tar.age' \
  --include='/archivio/vps1777-archivio-*.tar.age.meta' \
  --exclude='*' \
  "$HOST:$REMOTE_REPO/backups/" "$DEST/"

n_core="$(find "$DEST" -maxdepth 1 -name 'vps1777-*.tar.age' | wc -l)"
# `archivio/` non c'è finché la macchina non ha un backup d'archivio: con `pipefail` il `find`
# fallito faceva uscire lo script con 1 qui, a copia riuscita e senza registrarne la data
# (trovato dalla prova test_ritorno_09_backup_pull.py, 21/12/2026).
n_arch=0
[ ! -d "$DEST/archivio" ] || n_arch="$(find "$DEST/archivio" -maxdepth 1 -name 'vps1777-archivio-*.tar.age' | wc -l)"
echo "[✓] sul disco: $n_core backup core · $n_arch backup archivio · $(du -sh "$DEST" | cut -f1) totali"
echo "    per ripristinare: tools/restore.sh <file> (serve la chiave privata age del PC)"

# L'impronta di ogni archivio, presa QUI quando arriva: il ripristino la confronta, e dice se il file è ancora
# quello prelevato quel giorno. Non dice chi l'ha fatto: chi aveva già la macchina in mano firma ciò che vuole.
IMPRONTE="$DEST/impronte.sha256"
touch "$IMPRONTE"
nuove=0
while IFS= read -r f; do
  grep -qF "  $f" "$IMPRONTE" && continue
  ( cd "$DEST" && sha256sum "$f" ) >> "$IMPRONTE"
  nuove=$((nuove + 1))
done < <(cd "$DEST" && find . -maxdepth 2 -name 'vps1777-*.tar.age' -not -path './.rsync-parziale/*' | sed 's#^\./##' | sort)
echo "[✓] impronte: $nuove nuove in $IMPRONTE"

# La data di questa copia resta sulla macchina: il suo controllo giornaliero la legge e avvisa
# quando l'ultima copia fuori macchina invecchia (un gesto a mano che nessuno ricorda non fa
# rumore da solo). Se non si riesce a scriverla la copia è buona lo stesso: lo si dice.
# shellcheck disable=SC2029  # il percorso si espande qui apposta
if ssh -o ConnectTimeout=20 "$HOST" "date -u +%Y-%m-%dT%H:%M:%SZ > '$REMOTE_REPO/backups/.ultima-copia-fuori'" 2>/dev/null; then
  echo "[✓] data della copia registrata sulla macchina (la sorveglianza avvisa se invecchia)"
else
  echo "[!] copia fatta, ma non ho potuto registrarne la data sulla macchina: la sorveglianza non la vedrà" >&2
fi
