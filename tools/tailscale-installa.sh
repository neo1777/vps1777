#!/usr/bin/env bash
# tailscale-installa.sh — installa Tailscale sulla VPS dal repository apt FIRMATO del fornitore,
# con la chiave fissata. Sostituisce `curl https://tailscale.com/install.sh | sh` (voce H113).
#
# USO (sulla VPS, da root: lo lanciano deploy.sh e l'installatore grafico; con setup.sh lo lanci tu)
#   sudo bash tools/tailscale-installa.sh
#
# PERCHÉ ESISTE. Fino al 06/12/2026 due installatori su tre mettevano Tailscale eseguendo da
#   root lo script del fornitore scaricato in quel momento: l'unico pezzo dell'installazione
#   non fissato (azioni allo SHA, immagini al digest, cosign con l'impronta, il pacchetto del
#   prodotto con SHA256SUMS). Fissare l'impronta di quello script non reggeva: il fornitore lo
#   cambia quando vuole.
#
# CHE COSA FA. Ciò che lo script del fornitore fa su Debian e Ubuntu, senza eseguire codice suo
#   non firmato: scarica la CHIAVE dei pacchetti, controlla che sia quella registrata qui
#   sotto (l'impronta l'abbiamo misurata noi, non la prendiamo dalla stessa pagina), aggiunge il
#   repository con `signed-by`, e installa il pacchetto con apt, che ne verifica la firma.
#
# ⚠️ CHE COSA RESTA, dichiarato:
#   - ci si fida della chiave registrata il 06/12/2026 e dei pacchetti che firma: gli script
#     del pacchetto girano da root, come per ogni pacchetto installato con apt;
#   - se il fornitore RUOTA la chiave questo script si ferma («non è quella registrata») invece
#     di proseguire: è voluto. Si misura la chiave nuova, si controlla da una seconda fonte, e
#     si aggiorna l'impronta qui con un rilascio;
#   - solo Debian, Ubuntu e Raspbian: sono le distribuzioni su cui gli installatori lavorano.
#
# ESITO  0 installato (o c'era già) · 1 rifiutato o fallito, e dice dove · 2 non è una
#        distribuzione che so servire.
set -euo pipefail

# La chiave «Tailscale Inc. (Package repository signing key)», impronta
# 2596A99EAAB33821893C0A79458CA832957F5868, creata il 25/02/2020. Lo stesso file (2288 byte) è
# servito per ogni distribuzione: misurato il 06/12/2026 su debian/bookworm, debian/trixie,
# ubuntu/jammy e ubuntu/noble. Due altre fonti, guardate lo stesso giorno da chi ha riletto
# questo strumento: il portachiavi lasciato su un PC da un'installazione del 05/06/2026 ha lo
# stesso sha256 (lo stesso file, sei mesi prima), e keyserver.ubuntu.com, cercato per impronta,
# rende una chiave con la stessa impronta e lo stesso nome. Una pagina del fornitore che
# pubblichi l'impronta non l'abbiamo trovata.
CHIAVE_SHA256="3e03dacf222698c60b8e2f990b809ca1b3e104de127767864284e6c228f1fb39"
BASE="https://pkgs.tailscale.com/stable"
PORTACHIAVI="/usr/share/keyrings/tailscale-archive-keyring.gpg"
LISTA="/etc/apt/sources.list.d/tailscale.list"

dico() { printf '[tailscale] %s\n' "$*"; }
muori() { printf '[tailscale] ✗ %s\n' "$*" >&2; exit "${2:-1}"; }

[ "$(id -u)" = 0 ] || muori "va lanciato da root: sudo bash tools/tailscale-installa.sh"
if command -v tailscale >/dev/null 2>&1; then
  # Un'installazione già fatta non si tocca, da dovunque venga: questo strumento vale per le
  # installazioni NUOVE. Chi ha Tailscale messo con lo script di prima lo tiene com'è.
  dico "c'è già ($(tailscale version 2>/dev/null | head -1)): non tocco niente"
  exit 0
fi
# shellcheck disable=SC1091
. /etc/os-release 2>/dev/null || muori "non trovo /etc/os-release" 2
case "${ID:-}" in
  debian|ubuntu|raspbian) ;;
  *) muori "distribuzione «${ID:-?}»: qui so servire Debian, Ubuntu e Raspbian. Installa Tailscale come dice https://pkgs.tailscale.com/stable/ e rilancia l'installazione." 2 ;;
esac
NOME="${VERSION_CODENAME:-}"
[[ "$NOME" =~ ^[a-z]+$ ]] || muori "non so il nome in codice di questa versione (VERSION_CODENAME=«$NOME»)" 2
command -v curl >/dev/null 2>&1 || muori "manca curl"

# Se ci si ferma dopo aver aggiunto il repository (apt che fallisce) non si lascia niente a
# metà: portachiavi e lista si tolgono, e il rilancio riparte da capo.
tmp="$(mktemp)"; fatto=0
# shellcheck disable=SC2329  # invocata dal trap
pulisci() { rm -f "$tmp"; [ "$fatto" = 1 ] || rm -f "$PORTACHIAVI" "$LISTA"; }
trap pulisci EXIT
curl -fsSL -m 60 "$BASE/$ID/$NOME.noarmor.gpg" -o "$tmp" \
  || muori "non riesco a scaricare la chiave dei pacchetti ($BASE/$ID/$NOME.noarmor.gpg): $ID $NOME è servita da Tailscale?"
visto="$(sha256sum "$tmp" | cut -d' ' -f1)"
if [ "$visto" != "$CHIAVE_SHA256" ]; then
  muori "la chiave dei pacchetti scaricata NON è quella registrata (vista ${visto:0:16}…, attesa ${CHIAVE_SHA256:0:16}…). Non installo niente. Se Tailscale ha cambiato chiave va verificata e aggiornata in tools/tailscale-installa.sh."
fi
install -d -m 0755 "$(dirname "$PORTACHIAVI")"
install -m 0644 "$tmp" "$PORTACHIAVI"
printf '# Tailscale, dal repository firmato (tools/tailscale-installa.sh)\ndeb [signed-by=%s] %s/%s %s main\n' \
  "$PORTACHIAVI" "$BASE" "$ID" "$NOME" > "$LISTA"
dico "chiave verificata, repository aggiunto: installo il pacchetto"
export DEBIAN_FRONTEND=noninteractive
# update INTERO, non della sola lista nuova: su una macchina appena creata, dove nessuno ha mai
# aggiornato gli indici, il pacchetto non troverebbe le sue dipendenze.
apt-get update -q >/dev/null \
  || muori "apt-get update è fallito (la firma del repository di Tailscale non è valida, o manca la rete)"
apt-get install -y -q tailscale >/dev/null || muori "apt-get install tailscale è fallito"
command -v tailscale >/dev/null 2>&1 || muori "il pacchetto è installato ma il comando tailscale non c'è"
fatto=1
dico "installato: $(tailscale version 2>/dev/null | head -1)"
