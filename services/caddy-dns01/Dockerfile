# syntax=docker/dockerfile:1.7
#
# vps1777 caddy-dns01 — Caddy con il plugin DNS di Cloudflare, per la feature
# OPZIONALE `caddy-dns01` (overlay compose.ops.caddy-dns01.yaml, docs/INGRESS.md).
#
# PERCHÉ UN'IMMAGINE NOSTRA: l'immagine ufficiale `caddy` non contiene provider DNS,
# e la sfida ACME DNS-01 (certificati senza porta 80, o wildcard) ne vuole uno. Il
# plugin si compila dentro il binario con xcaddy: non esiste un «caddy + cloudflare»
# ufficiale da pinnare. Costruirla qui significa che passa dalla stessa catena delle
# altre immagini — build in CI, firma cosign, digest in images.lock, scansione Trivy —
# invece di essere un'immagine di terzi presa sulla fiducia.
#
# 📏 MISURATO il 01/10/2026: su Caddy 2.8 il plugin cloudflare@v0.2.4 NON compila
#   (`undefined: zapslog.HandlerOptions`); su 2.11 sì. Per questo la base è la stessa
#   2.11 dell'ingresso normale (compose.ingress.caddy.yaml): chi passa da HTTP-01 a
#   DNS-01 cambia il modo di ottenere il certificato, non la versione di Caddy.
#
# ⚠️ Niente uv.lock né Python: è l'unico servizio di services/ senza pyproject.toml
#   (test_lock_nella_build.py lo esenta per questo, non per nome).
# Il token Cloudflare NON entra nell'immagine né nell'ambiente: Caddy lo legge da
# /run/secrets/cf_api_token col segnaposto {file.…} (ingress/Caddyfile.dns01).

# ─────────────────────────────────────────── builder
FROM caddy:2.11-builder-alpine@sha256:9b3b78b3c3217d80a9c3b1ed0bef225f88a08b13b6ab49d2acb9c25236ce2d8b AS build
# 03/12/2026 (issue #717): Caddy 2.11.9 porta nel binario moduli Go che hanno una CVE con
# correzione già uscita (golang.org/x/net 0.60.0, OpenTelemetry 1.46.0 e sdk/log 0.22.0), e la base
# `2.11` è in pari col suo digest: aspettare il prossimo Caddy lascerebbe l'avviso aperto. ALZATI
# elenca i soli moduli portati alla versione corretta, e la build stessa li tiene onesti:
#   · PRIMA legge i moduli del caddy della base (lo stesso digest del runtime qui sotto) e si
#     FERMA se la base porta già una versione uguale o più nuova: un replace rimasto indietro
#     riporterebbe GIÙ il modulo in silenzio, perché l'immagine compila e parte lo stesso
#     (rilievo di Sagoma: il rosso arriva quando il replace è diventato inutile o dannoso, e non
#     si spegne cambiando una riga);
#     Il confronto vale solo se il caddy di confronto è la versione che il builder costruisce:
#     i due digest li alza Dependabot, anche in due PR diverse, e nel mezzo la base sarebbe
#     quella sbagliata. `sort -V` di busybox ordina per versione (misurato: v0.9.0 < v0.60.0);
#     se un giorno non rispondesse, la build si ferma invece di passare zitta.
#   · DOPO legge il binario costruito e si ferma se una delle versioni scritte non c'è.
# Misurato in locale: Trivy sull'immagine da 15 CVE con correzione a 0, e `caddy list-modules`
# elenca ancora dns.providers.cloudflare. NON provato: il tracing a runtime (gli esportatori di
# OpenTelemetry restano alla versione della base) e un certificato vero.
# La riga qui sotto lega l'elenco alla base con cui è stato verificato: gira senza docker
# (test_caddy_dns01.py) e avvisa al cambio di digest, prima della build.
# replace-verificati-con: sha256:9b3b78b3c3217d80a9c3b1ed0bef225f88a08b13b6ab49d2acb9c25236ce2d8b
COPY --from=caddy:2.11-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0 /usr/bin/caddy /tmp/caddy-base
# pipefail: nelle letture `go version -m … | awk` un `go` che fallisce deve fermare la build,
# non dare ad awk un elenco vuoto.
SHELL ["/bin/ash", "-euo", "pipefail", "-c"]
# SC2086: $ALZATI e $sostituzioni si spezzano sugli spazi DI PROPOSITO (sono elenchi di parole
# scritte qui sopra, senza caratteri speciali: la prova senza docker ne tiene la forma).
# hadolint ignore=SC2086
RUN ALZATI="golang.org/x/net@v0.64.0 go.opentelemetry.io/otel@v1.47.0 go.opentelemetry.io/otel/trace@v1.47.0 go.opentelemetry.io/otel/metric@v1.47.0 go.opentelemetry.io/otel/sdk@v1.47.0 go.opentelemetry.io/otel/sdk/log@v1.47.0 github.com/klauspost/compress@v1.20.2"; \
    di_confronto="$(/tmp/caddy-base version | cut -d' ' -f1)"; \
    if [ "$di_confronto" != "$CADDY_VERSION" ]; then echo "ERRORE: il caddy di confronto è $di_confronto ma il builder costruisce $CADDY_VERSION: i due digest (builder e runtime) vanno alzati insieme"; exit 1; fi; \
    sostituzioni=""; \
    for voce in $ALZATI; do \
      modulo="${voce%@*}"; versione="${voce#*@}"; \
      della_base="$(go version -m /tmp/caddy-base | awk -v m="$modulo" '$1 == "dep" && $2 == m { print $3 }')"; \
      if [ -z "$della_base" ]; then echo "ERRORE: $modulo non è nel caddy della base: toglilo da ALZATI"; exit 1; fi; \
      piu_nuova="$(printf '%s\n%s\n' "$della_base" "$versione" | sort -V | tail -n 1)"; \
      if [ -z "$piu_nuova" ]; then echo "ERRORE: non so ordinare $della_base e $versione (sort -V): il confronto non è stato fatto"; exit 1; fi; \
      if [ "$piu_nuova" = "$della_base" ]; then echo "ERRORE: la base porta già $modulo $della_base, e ALZATI lo fisserebbe a $versione: toglilo da ALZATI"; exit 1; fi; \
      sostituzioni="$sostituzioni --replace $modulo=$modulo@$versione"; \
    done; \
    xcaddy build --with github.com/caddy-dns/cloudflare@v0.2.4 $sostituzioni; \
    for voce in $ALZATI; do \
      modulo="${voce%@*}"; versione="${voce#*@}"; \
      go version -m /usr/bin/caddy | awk -v m="$modulo" -v v="$versione" '$1 == "=>" && $2 == m && $3 == v { visto = 1 } END { exit !visto }' \
        || { echo "ERRORE: nel binario costruito $modulo non è alla $versione"; exit 1; }; \
    done; \
    rm /tmp/caddy-base

# ─────────────────────────────────────────── runtime
FROM caddy:2.11-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
# Come `apt-get upgrade` nelle immagini Python (21/11/2026): i pacchetti Alpine corretti dopo la
# costruzione della base (libssl3, libcrypto3, zlib nella scansione del 21/11) entrano qui.
RUN apk upgrade --no-cache
COPY --from=build /usr/bin/caddy /usr/bin/caddy
# La versione del rilascio, come nelle altre immagini (release.yml la passa come
# build-arg): `vps1777 version` la legge dal container per segnalare la deriva.
ARG VPS1777_VERSION=0.0.0-dev
ENV VPS1777_VERSION=${VPS1777_VERSION}
