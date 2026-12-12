#!/usr/bin/env bash
# tools/tailscale-installa.sh provato DAVVERO: in un contenitore Debian usa-e-getta, con la rete,
# contro il repository vero del fornitore. Non tocca la macchina su cui gira.
#
# Che cosa deve reggere:
#   A. con la chiave registrata installa il pacchetto dal repository firmato (esce 0, il comando
#      `tailscale` c'è, la lista ha `signed-by`);
#   B. rilanciato, non tocca niente («c'è già»);
#   C. se la chiave scaricata NON è quella registrata si ferma PRIMA di aggiungere il repository
#      e di installare (esce 1, niente lista, niente portachiavi, niente pacchetto);
#   D. non da root: esce 1 senza fare niente;
#   E. su una distribuzione che non serve esce 2;
#   F. se apt fallisce DOPO che la chiave è stata verificata non resta niente a metà (né
#      portachiavi né lista), e il rilancio riparte da capo.
# Esce: 0 tutto regge · 1 qualcosa non regge · 2 non eseguito (docker assente, o il repository
#       del fornitore non è raggiungibile da qui): NON è un verde.
set -uo pipefail
QUI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; STRUMENTI="$(cd "$QUI/.." && pwd)"
if ! command -v docker >/dev/null || ! docker info >/dev/null 2>&1; then
  echo "  ⊘ SALTATO — docker non c'è o non risponde (exit 2 = non eseguito, NON è un verde)"; exit 2
fi
IMG="debian@sha256:268fb24c39bca92d326dd83ea3abebe4a3f7751c804ffef23bb6d857dd343ff8"
# SC2016: il testo fra apici singoli è lo script che gira DENTRO il contenitore: lì si espande
# shellcheck disable=SC2016
OUT="$(timeout 600 docker run --rm -v "$STRUMENTI:/t:ro" "$IMG" bash -c '
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -q >/dev/null 2>&1 && apt-get install -y -q curl ca-certificates >/dev/null 2>&1 || { echo "RETE: apt non raggiungibile"; exit 0; }
  curl -fsS -m 20 -o /dev/null https://pkgs.tailscale.com/stable/ || { echo "RETE: pkgs.tailscale.com non raggiungibile"; exit 0; }
  # C per prima, a macchina ancora pulita: la stessa copia con un'\''impronta diversa
  sed "s/^CHIAVE_SHA256=.*/CHIAVE_SHA256=\"0000000000000000000000000000000000000000000000000000000000000000\"/" /t/tailscale-installa.sh > /tmp/altra-chiave.sh
  bash /tmp/altra-chiave.sh > /tmp/c.log 2>&1; echo "C esito: $? · lista: $([ -e /etc/apt/sources.list.d/tailscale.list ] && echo si || echo no) · portachiavi: $([ -e /usr/share/keyrings/tailscale-archive-keyring.gpg ] && echo si || echo no) · comando: $(command -v tailscale >/dev/null && echo si || echo no) · dice: $(grep -c "NON è quella registrata" /tmp/c.log)"
  useradd -m uno; su uno -c "bash /t/tailscale-installa.sh" > /tmp/d.log 2>&1; echo "D esito: $? · comando: $(command -v tailscale >/dev/null && echo si || echo no)"
  cp /etc/os-release /tmp/os.vero; sed -i "s/^ID=.*/ID=altra/" /etc/os-release 2>/dev/null || { cp --remove-destination /tmp/os.vero /etc/os-release; sed -i "s/^ID=.*/ID=altra/" /etc/os-release; }
  bash /t/tailscale-installa.sh > /tmp/e.log 2>&1; echo "E esito: $?"
  cp /tmp/os.vero /etc/os-release
  mkdir /tmp/finto; printf "#!/bin/sh\ncase \"\$*\" in *install*) exit 100;; esac\nexit 0\n" > /tmp/finto/apt-get; chmod +x /tmp/finto/apt-get
  PATH="/tmp/finto:$PATH" bash /t/tailscale-installa.sh > /tmp/f.log 2>&1; echo "F esito: $? · lista: $([ -e /etc/apt/sources.list.d/tailscale.list ] && echo si || echo no) · portachiavi: $([ -e /usr/share/keyrings/tailscale-archive-keyring.gpg ] && echo si || echo no) · dice: $(grep -c "apt-get install tailscale è fallito" /tmp/f.log)"
  bash /t/tailscale-installa.sh > /tmp/a.log 2>&1; echo "A esito: $? · comando: $(command -v tailscale >/dev/null && echo si || echo no) · firmata: $(grep -c "signed-by=/usr/share/keyrings/tailscale-archive-keyring.gpg" /etc/apt/sources.list.d/tailscale.list 2>/dev/null) · da: $(apt-cache policy tailscale 2>/dev/null | grep -c pkgs.tailscale.com)"
  tail -2 /tmp/a.log | sed "s/^/    a.log: /"
  bash /t/tailscale-installa.sh > /tmp/b.log 2>&1; echo "B esito: $? · dice: $(grep -c "non tocco niente" /tmp/b.log)"
' 2>&1)"
while IFS= read -r riga; do printf '    %s\n' "$riga"; done <<<"$OUT"
if echo "$OUT" | grep -q "^RETE:"; then
  echo "  ⊘ SALTATO — $(echo "$OUT" | grep "^RETE:" | head -1) (exit 2 = non eseguito, NON è un verde)"; exit 2
fi
ESITO=0
atteso() { if echo "$OUT" | grep -Eq -- "$1"; then echo "  ✓ $2"; else echo "  ✗ $2 — NON visto"; ESITO=1; fi; }
atteso '^C esito: 1 · lista: no · portachiavi: no · comando: no · dice: 1$' "una chiave diversa da quella registrata ferma tutto prima di aggiungere il repository"
atteso '^D esito: 1 · comando: no$' "non da root non fa niente"
atteso '^E esito: 2$' "una distribuzione che non serve esce 2"
atteso '^F esito: 1 · lista: no · portachiavi: no · dice: 1$' "apt che fallisce dopo la chiave verificata non lascia niente a metà"
atteso '^A esito: 0 · comando: si · firmata: 1 · da: [1-9]' "con la chiave registrata installa dal repository firmato"
atteso '^B esito: 0 · dice: 1$' "rilanciato non tocca niente"
exit "$ESITO"
