# syntax=docker/dockerfile:1.7
#
# vps1777 backup — gli strumenti di tools/backup.sh, già dentro (22/12/2026, H82).
#
# PERCHÉ UN'IMMAGINE NOSTRA. Fino alla 0.98.58 il container dei backup era un alpine nudo che a
# OGNI avvio scaricava age, bash, zstd e sqlite con `apk add`. Per farlo gli servivano Internet e
# un rootfs scrivibile, e i pacchetti erano fissati a una revisione esatta: su un ramo di alpine
# vivo il mirror ne tiene una sola, quindi alla prima ricostruzione a monte il container non
# sarebbe più partito. Ha retto perché la 3.20 è fuori supporto (dal 01/04/2026) e non cambia più:
# funzionava perché nessuno la correggeva. Qui i pacchetti entrano alla costruzione, in CI, e
# ciò che gira è fissato dal digest in images.lock, firmato come le altre immagini.
#
# Lo script NON è nell'immagine: arriva col bundle, montato in sola lettura (compose.ops.backup.yaml),
# così la versione che gira qui è quella che gira dall'host. Il comando lo dà il compose.
FROM alpine:3.25@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e

# `apk upgrade`: ciò che alpine ha corretto dopo aver costruito la base (come nelle altre immagini).
# Niente revisioni fissate: ciò che gira lo fissa il digest dell'immagine, e una revisione scritta
# qui romperebbe la build alla prima correzione a monte. age, bash, zstd: cifrare e comprimere;
# sqlite: esportare descrizioni e ruoli dei DB nel core.
RUN apk upgrade --no-cache && apk add --no-cache age bash zstd sqlite

ARG VPS1777_VERSION=0.0.0-dev
ENV VPS1777_VERSION=${VPS1777_VERSION}
