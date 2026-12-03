#!/usr/bin/env sh
# tools/backup-container-setup.sh — eseguito DENTRO il container backup all'avvio.
#
# Setup:
#   1. installa age + bash (alpine apk; niente docker-cli: vedi sotto)
#   2. crea cron job: ogni notte 03:00 UTC → bash /vps1777/tools/backup.sh
#   3. esegue cron in foreground

set -e

# NON installiamo docker-cli: i volumi dati sono montati direttamente (ro) e
# backup.sh li tara da $BACKUP_VOLUMES_DIR → niente docker.sock (H13).
#
# Pin delle versioni (H13). Il container installa i pacchetti a RUNTIME
# (`apk add --no-cache`): l'immagine base è digest-pinnata in compose, ma ciò NON
# congela ciò che apk scarica dal mirror live — solo un pin esplicito lo fa.
# Verificato su Alpine 3.20 (main+community), identico su x86_64 e aarch64:
#     age  1.2.1-r0   (community)
#     bash 5.2.26-r0  (main)
# Installiamo SOLO ciò che backup.sh usa davvero — age, bash, e busybox `tar`
# (già nell'immagine). Rimossi py3-pip/py3-bcrypt/tini: erano dipendenze del
# gateway finite qui per copia-incolla (con docker-cli, tolto in #37), MAI usate
# dal backup — ogni pacchetto in più è superficie della catena di fornitura.
#
# CAVEAT dichiarato: i mirror stabili di Alpine tengono UNA sola `-rN` per
# pacchetto; a un rebuild upstream (1.2.1-r0 → -r1) questo `apk add` fallisce con
# un messaggio chiaro, non con un pacchetto silenziosamente diverso — a quel punto
# si bumpa il pin di proposito. Il fix più robusto (fuori dal mio scope: tocca il
# Dockerfile/compose) è cuocere questi pacchetti in un'immagine custom a build-time
# invece di apk-a-runtime. Vedi la nota nel report.
# zstd (29/08, backup a due livelli): comprime l'archivio prima di cifrarlo —
# 2-3× su SQLite+FTS, l'unico livello che pesa. sqlite: esporta le `description`
# dei DB nel core notturno (la sola parte dell'archivio che il re-ingest non
# rigenera). Entrambi pinnati come age/bash, stessa ragione e stesso caveat.
#     zstd   1.5.6-r0   (main)
#     sqlite 3.45.3-r3  (main)
echo "[backup] installing age + bash + zstd + sqlite (pinned)..."
apk add --no-cache age=1.2.1-r0 bash=5.2.26-r0 zstd=1.5.6-r0 sqlite=3.45.3-r3 >/dev/null

# Il fuso (03/12/2026). `.env.example` offriva `TZ` come «fuso del cron del backup», ma l'immagine
# alpine non porta i fusi (/usr/share/zoneinfo non c'è) e un nome sconosciuto vale UTC, in
# silenzio: misurato con `TZ=Europe/Rome`, `date` risponde in UTC. Chi lo impostava aveva il
# backup alle 03:00 UTC credendolo alle 03:00 di casa. Installare `tzdata` qui vorrebbe un pin
# che si rompe a ogni aggiornamento dei fusi (più volte l'anno), e un pin rotto ferma il
# contenitore del backup: finché i pacchetti non sono cotti in un'immagine, l'ora è UTC e lo si
# DICE, qui e nei documenti.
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
echo "[backup] writing crontab..."
cat > /etc/crontabs/root <<EOF
# vps1777 daily backup at 03:00 UTC
0 3 * * * cd /vps1777 && bash tools/backup.sh >> /backups/backup.log 2>&1; echo \$? > /backups/ultimo-esito; tail -n 5000 /backups/backup.log > /backups/backup.log.tmp && mv /backups/backup.log.tmp /backups/backup.log
EOF

touch /backups/backup.log
echo "[backup] cron schedule:"
crontab -l

echo "[backup] starting crond in foreground..."
exec crond -f -d 8
