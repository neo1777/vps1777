#!/usr/bin/env sh
# tools/backup-container-setup.sh — eseguito DENTRO il container backup all'avvio.
#
#   1. controlla che gli strumenti di backup.sh ci siano (li porta l'immagine, services/backup)
#   2. svuota /tmp dai resti di un giro interrotto
#   3. scrive la tabella di cron (ogni notte 03:00 UTC → bash /vps1777/tools/backup.sh)
#   4. esegue cron in foreground
#
# Non installa niente (22/12/2026, H82): il container non ha rete e il suo rootfs è in sola
# lettura. Niente docker-cli: i volumi sono montati (ro) e backup.sh li tara da
# $BACKUP_VOLUMES_DIR → niente docker.sock (H13).

set -e

# Uno strumento che manca si dice QUI, a ogni avvio, e non alle 03:00: senza `sqlite3` backup.sh
# proseguirebbe con un avviso nel log, e senza `zstd` ripiegherebbe su gzip.
# >>> strumenti
for strumento in age bash zstd sqlite3 tar crond; do
  command -v "$strumento" >/dev/null 2>&1 || {
    echo "[backup] ERRORE: nell'immagine manca «$strumento»: il backup non può partire." >&2
    exit 1
  }
done
# <<< strumenti

# /tmp tiene i dump IN CHIARO finché age non li ha cifrati. backup.sh li toglie quando esce, ma un
# giro ucciso a metà (riavvio della macchina, memoria finita) non esce: e il volume di /tmp
# sopravvive al container. All'avvio nessun backup può essere in corso, quindi è tutto un resto.
find /tmp -xdev -mindepth 1 -delete

# Il fuso (03/12/2026). `.env.example` offriva `TZ` come «fuso del cron del backup», ma l'immagine
# alpine non porta i fusi (/usr/share/zoneinfo non c'è) e un nome sconosciuto vale UTC, in
# silenzio: misurato con `TZ=Europe/Rome`, `date` risponde in UTC. Chi lo impostava aveva il
# backup alle 03:00 UTC credendolo alle 03:00 di casa. L'immagine del progetto (22/12/2026) potrebbe
# portarli, ma accendere un'impostazione rimasta senza effetto sposterebbe l'ora del backup a chi ha
# `TZ` nel `.env` senza saperlo: l'ora resta UTC e lo si DICE, qui e nei documenti.
# >>> avviso-fuso
avvisa_del_fuso() {
  if [ -n "${TZ:-}" ] && [ "$TZ" != "UTC" ] && [ ! -e "/usr/share/zoneinfo/$TZ" ]; then
    echo "[backup] ATTENZIONE: TZ=$TZ qui non ha effetto (l'immagine non porta i fusi): il backup parte alle 03:00 UTC."
  fi
}
# <<< avviso-fuso
avvisa_del_fuso

# Il log sta sul volume dei backup (W5, 04/10/2026): in /var/log, dentro il container,
# moriva a ogni update, che ricrea il container. Ultime 5000 righe, circa un mese di notti.
# backup-pull.sh non lo porta via: copia solo gli archivi e i loro .meta.
# L'esito del giro va in /backups/ultimo-esito (25/11/2026), SUBITO dopo backup.sh, prima di
# `tail` che riscriverebbe `$?`: `vps1777 check` lo legge ogni giorno e avvisa al primo fallimento.
# Prima un backup fallito si vedeva solo dopo due notti senza copie (rilievo di Sagoma). Il `\$?`
# è scritto così perché l'heredoc qui sotto espande: nel crontab deve arrivare `$?`.
# In /cron (tmpfs), perché il rootfs è in sola lettura.
echo "[backup] writing crontab..."
cat > /cron/root <<EOF
# vps1777 daily backup at 03:00 UTC
0 3 * * * cd /vps1777 && bash tools/backup.sh >> /backups/backup.log 2>&1; echo \$? > /backups/ultimo-esito; tail -n 5000 /backups/backup.log > /backups/backup.log.tmp && mv /backups/backup.log.tmp /backups/backup.log
EOF

touch /backups/backup.log
echo "[backup] cron schedule:"
cat /cron/root

echo "[backup] starting crond in foreground..."
exec crond -f -d 8 -c /cron
