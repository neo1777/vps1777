#!/usr/bin/env bash
# tools/analisi-codice.sh — l'analisi statica del codice Python (ruff), con le due righe che lo
# standard 1777 chiede a un controllo che va rosso (LEG-02): quale requisito prova e come si cura.
#
# Perché uno script e non ruff da solo: ruff non lo scriviamo noi, e il suo rosso elenca le righe
# ma non dice né il requisito (VER-08, analisi statica del codice) né la strada. Lo lanciano la
# dichiarazione (applicabilita.yml, VER-08), tools/check.sh e la CI (ci.yml), così il rosso è lo
# stesso dappertutto.
#
# Uso:   bash tools/analisi-codice.sh [opzioni di ruff check]
#        RUFF="ruff" bash tools/analisi-codice.sh    (la CI, che ha già installato ruff col pin)
# Esce:  quello che esce ruff: 0 pulito · 1 ha trovato qualcosa · 2 non ha potuto guardare
#        (anche quando RUFF non lancia ruff).
set -uo pipefail
RUFF_VERSIONE="0.15.22"   # la stessa di ci.yml e di tools/check.sh: l'aggiornamento si fa apposta
QUI="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$QUI" || exit 2
read -r -a ruff <<<"${RUFF:-uvx ruff@$RUFF_VERSIONE}"
# RUFF deve lanciare ruff: con `RUFF=true` la CI uscirebbe 0 senza aver analizzato niente, e
# l'evidenza di H53 (la riga che lancia questo script) resterebbe soddisfatta (Sagoma, 20/12/2026).
ammesso=0
case "$(basename "${ruff[0]:-}")" in
  ruff) ammesso=1 ;;
  uvx) case "${ruff[1]:-}" in ruff|ruff@*) ammesso=1 ;; esac ;;   # uvx sì, ma solo per ruff
esac
if [ "$ammesso" -ne 1 ]; then
  echo "⚪ NON MISURATO — RUFF deve lanciare ruff (o uvx ruff@…), non «${RUFF:-}»" >&2
  exit 2
fi
"${ruff[@]}" check services/ tools/ security/ installer/ plugins/ "$@"
rc=$?
if [ "$rc" -eq 1 ]; then
  echo "🔴 VER-08 (standard 1777, analisi statica del codice): ruff ha trovato righe che le regole di ruff.toml non ammettono."
  echo "   cura: correggi le righe che ruff nomina qui sopra (quelle segnate [*] le sistema \`ruff check --fix\`);"
  echo "         se una regola non vale in quel punto, «# noqa: CODICE» nella stessa riga, col motivo in un commento."
fi
exit "$rc"
