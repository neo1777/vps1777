#!/usr/bin/env bash
# tools/restore.sh — Ripristina un backup age-encrypted o uno snapshot locale.
#
# Uso:
#   ./tools/restore.sh backups/vps1777-YYYY-MM-DD-HHMMSS.tar.age
#   ./tools/restore.sh --yes --volumes-only vol1,vol2 var/snapshot/pre-update/<dir>
#
# Input:
#   - archivio .tar.age  → decifrato con la chiave age: AGE_KEY se la dai, altrimenti
#                          ~/.config/vps1777/age-key.txt (dove la creano deploy.sh e
#                          l'installer grafico), poi ~/.config/age/keys.txt.
#   --chiave             → stampa la chiave che userebbe ed esce (non tocca niente)
#                          Vale per ENTRAMBI i livelli di backup.sh: il CORE
#                          (`backups/vps1777-<ts>.tar.age`: volumi piccoli, config,
#                          secrets, descrizioni dei DB) e l'ARCHIVIO
#                          (`backups/archivio/vps1777-archivio-<ts>.tar.age`: i
#                          volumi dell'archivio). Un disaster recovery completo
#                          è DUE restore, uno per livello — vedi BACKUP-RESTORE.md.
#                          Il decifrato può essere compresso (zstd/gzip) anche se
#                          il nome dice `.tar.age`: il formato si legge dai primi
#                          byte, non dal nome (vedi `estrai_cifrato`).
#   - DIRECTORY          → snapshot locale non cifrato (<vol>.tar dentro);
#                          usato dall'auto-rollback di `vps1777 update`,
#                          che NON può dipendere dalla age-key (spesso solo
#                          sul PC dell'utente).
# Flag:
#   --yes                → nessuna conferma interattiva (default: chiede)
#   --volumes-only LIST  → ripristina SOLO i volumi elencati (CSV, nomi corti
#                          o con prefisso vps1777_); salta config e secrets
#
# Procedura:
#   1. ferma stack: docker compose down --remove-orphans  (senza, l'ingress resta su)
#   2. decifra/legge l'input
#   3. ripristina volumi Docker (+ secrets/config se non --volumes-only)
#   4. lascia all'utente (o alla CLI) lanciare `docker compose up -d`

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_ROOT"

# 🔴 27/09 (audit della doc): qui c'era solo ~/.config/age/keys.txt, mentre deploy.sh e
#   l'installer grafico creano la chiave in ~/.config/vps1777/age-key.txt. Con i default
#   il ripristino si fermava con «chiave age non trovata»: il giorno in cui serve.
_CHIAVI_CANDIDATE=("${XDG_CONFIG_HOME:-$HOME/.config}/vps1777/age-key.txt"
                   "$HOME/.config/age/keys.txt")
if [ -z "${AGE_KEY:-}" ]; then
  for _k in "${_CHIAVI_CANDIDATE[@]}"; do
    if [ -f "$_k" ]; then AGE_KEY="$_k"; break; fi
  done
fi
AGE_KEY="${AGE_KEY:-${_CHIAVI_CANDIDATE[0]}}"

ARCHIVE=""
ASSUME_YES=0
SOLO_COMANDO=0
VOLUMES_ONLY=""
IMPRONTE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --yes) ASSUME_YES=1 ;;
    --comando-riavvio) SOLO_COMANDO=1 ;;
    --chiave)
      if [ -f "$AGE_KEY" ]; then printf '%s\n' "$AGE_KEY"; exit 0; fi
      printf '[✗] chiave age non trovata. Cercata in: %s. Passa AGE_KEY=<file>.\n' \
        "${_CHIAVI_CANDIDATE[*]}" >&2
      exit 1 ;;
    --impronte) shift; IMPRONTE="${1:-}" ;;
    --impronte=*) IMPRONTE="${1#*=}" ;;
    --volumes-only) shift; VOLUMES_ONLY="${1:-}" ;;
    --volumes-only=*) VOLUMES_ONLY="${1#*=}" ;;
    -*) printf '[✗] flag sconosciuta: %s\n' "$1" >&2; exit 1 ;;
    *) ARCHIVE="$1" ;;
  esac
  shift
done

# ───── UI ─────
if [ -t 1 ]; then
  C_OK=$'\e[32m'; C_W=$'\e[33m'; C_E=$'\e[31m'; C_I=$'\e[34m'; C_R=$'\e[0m'
else
  C_OK=''; C_W=''; C_E=''; C_I=''; C_R=''
fi
log()  { printf '%s[*]%s %s\n' "$C_I"  "$C_R" "$*"; }
ok()   { printf '%s[✓]%s %s\n' "$C_OK" "$C_R" "$*"; }
warn() { printf '%s[!]%s %s\n' "$C_W"  "$C_R" "$*"; }
die()  { printf '%s[✗]%s %s\n' "$C_E"  "$C_R" "$*" >&2; exit 1; }


# ───── il comando per riavviare lo stack ─────
# 🔴 27/09 (audit della doc): stampava solo compose.yaml + l'ingress. Il restore fa
#   `down --remove-orphans`, che toglie anche il container del backup notturno, e con
#   quel comando il backup restava spento fino al prossimo update — in silenzio, subito
#   dopo aver dimostrato che i backup servono. Ora entrano anche le feature dichiarate
#   in VPS1777_FEATURES, con la stessa mappa di vps1777.py (OPS_COMPOSE_FEATURES).
# 🔴 `|| true` NON è cosmetico (b82df434, 16/08 — trovato ESEGUENDO il ciclo, mai
#   fatto prima): con `set -o pipefail` un `.env` assente fa uscire `grep` con 2, e
#   questa funzione è l'ULTIMO comando dello script prima del trap di cleanup ⇒
#   `restore.sh` usciva **2 a restore RIUSCITO**. `tools/vps1777.py` lo chiama con
#   `check=True`: l'auto-rollback falliva esattamente quando era l'ultima rete.
comando_riavvio() {
  local ingress feat f file prof flag=""
  ingress="$(grep ^INGRESS_PROFILE= .env 2>/dev/null | cut -d= -f2 | tr -d '"' || true)"
  feat="$(grep ^VPS1777_FEATURES= .env 2>/dev/null | cut -d= -f2 | tr -d '"' || true)"
  [ -n "$feat" ] || feat="backup,autoupdate"          # DEFAULT_FEATURES di vps1777.py
  for f in ${feat//,/ }; do
    case "$f" in
      backup)     file=ops.backup;     prof=ops.backup ;;
      portainer)  file=ops.portainer;  prof=ops.portainer ;;
      # watchtower: tolta nella 0.67.0 (overlay cancellato). Una riga vecchia del .env
      # la può nominare ancora: cade nel `*)` sotto, e non si suggerisce un -f che non c'è.
      # caddy-dns01: niente profilo suo (vive in ingress.caddy), e solo con quell'ingresso
      # — con un altro la CLI rifiuta, qui non si suggerisce un comando che non serve.
      caddy-dns01) [ "$ingress" = "ingress.caddy" ] && flag="$flag -f compose.ops.caddy-dns01.yaml"
                   continue ;;
      *) continue ;;
    esac
    flag="$flag -f compose.$file.yaml --profile $prof"
  done
  if [ -n "$ingress" ]; then
    log "  docker compose -f compose.yaml -f compose.${ingress}.yaml --profile $ingress$flag up -d"
  else
    # Gli `-f` dell'ingress non sono facoltativi: senza, l'overlay non entra nel progetto
    # (gateway senza `ports:`, rete `funnel` assente) e lo stack riparte irraggiungibile.
    # Qui il profilo non si sa (.env illeggibile): si mostra il default, ma completo.
    log "  docker compose -f compose.yaml -f compose.ingress.tailscale.yaml \\"
    log "    --profile ingress.tailscale$flag up -d   # o caddy / cloudflared"
  fi
}
if [ "$SOLO_COMANDO" = "1" ]; then comando_riavvio; exit 0; fi

# ───── arg ─────
if [ -z "$ARCHIVE" ]; then
  echo "Uso: $0 [--yes] [--volumes-only v1,v2] <backup.tar.age | snapshot-dir>"
  echo
  echo "Backup CORE disponibili in backups/:"
  # nomi generati da backup.sh: nessun carattere strano
  # shellcheck disable=SC2012
  ls -1 backups/vps1777-*.tar.age 2>/dev/null | sed 's/^/  /' || echo "  (nessuno)"
  echo "Backup ARCHIVIO disponibili in backups/archivio/:"
  # shellcheck disable=SC2012
  ls -1 backups/archivio/vps1777-archivio-*.tar.age 2>/dev/null | sed 's/^/  /' || echo "  (nessuno)"
  exit 1
fi
[ -e "$ARCHIVE" ] || die "input non trovato: $ARCHIVE"

# ───── prerequisiti ─────
command -v docker >/dev/null || die "docker non trovato"
command -v tar    >/dev/null || die "tar non trovato"
if [ -f "$ARCHIVE" ]; then
  command -v age >/dev/null || die "age non installato"
  [ -f "$AGE_KEY" ] || die "chiave age non trovata: $AGE_KEY (cercata in: ${_CHIAVI_CANDIDATE[*]}; passa AGE_KEY=<file>)"
fi

# ───── conferma ─────
if [ "$ASSUME_YES" != "1" ]; then
  echo
  if [ -n "$VOLUMES_ONLY" ]; then
    warn "ATTENZIONE: questo cancella e ripristina i volumi: $VOLUMES_ONLY"
  else
    warn "ATTENZIONE: questo cancella i volumi correnti e sovrascrive .env + secrets."
  fi
  warn "Input: $ARCHIVE"
  echo
  read -r -p "Procedo? [s/N]: " ack
  case "$ack" in s|S|si|SI|y|Y|yes|YES) ;; *) die "Annullato" ;; esac
fi

# L'impronta che `backup-pull.sh` ha annotato sul PC quando ha preso l'archivio: `--impronte <file>`, o il file
# `impronte.sha256` accanto (o una cartella sopra, per il livello archivio). Se c'è e non torna, ci si ferma qui.
controlla_impronta() {
  local elenco="$IMPRONTE" cartella nome attesa
  cartella="$(cd "$(dirname "$ARCHIVE")" && pwd)"; nome="$(basename "$ARCHIVE")"
  if [ -z "$elenco" ]; then
    # dentro `backups/` della macchina l'elenco non si cerca: lì scrive il contenitore dei backup, che potrebbe
    # averlo messo apposta, per far passare un archivio falso o per bloccarne uno buono
    case "$cartella/" in "$(cd "$REPO_ROOT" && pwd -P)/backups/"*|"$REPO_ROOT/backups/"*) return 0 ;; esac
    for elenco in "$cartella/impronte.sha256" "$(dirname "$cartella")/impronte.sha256" ""; do
      if [ -z "$elenco" ] || [ -f "$elenco" ]; then break; fi
    done
    [ -n "$elenco" ] || return 0
  fi
  [ -r "$elenco" ] || die "non riesco a leggere le impronte ($elenco): non fermo lo stack"
  attesa="$(awk -v n="$nome" '{ f = $2; sub(/.*\//, "", f); if (f == n) { print $1; exit } }' "$elenco")"
  [ -n "$attesa" ] || die "$nome non è fra le impronte di $elenco: non so se è quello prelevato. Lo stack NON è stato fermato. Se sai da dove viene: «cd» nella sua cartella, «sha256sum $nome > elenco», e rilancia con --impronte <quell'elenco>."
  [ "$(sha256sum "$ARCHIVE" | cut -d' ' -f1)" = "$attesa" ] \
    || die "$nome NON è più il file prelevato: l'impronta non torna con $elenco. Lo stack NON è stato fermato. Se la copia si è rovinata sul disco: cancella il file e rilancia il prelievo (tools/backup-pull.sh)."
  ok "impronta: è il file annotato in $elenco (non dice chi l'ha fatto)"
}

# Che cosa cambierebbe nella configurazione, PRIMA di scriverla: i nomi delle variabili e dei file, mai i valori.
# Un archivio si cifra con la chiave PUBBLICA: aprirsi con la tua chiave non prova che l'abbia fatto la tua
# macchina, e dentro ci sono i compose, cioè che cosa gira e con quali permessi (26/12/2026).
mostra_la_config() {
  local f nome cambiate=0
  [ -d "$TMP/config" ] || return 0
  if [ ! -f .env ]; then
    warn "Qui non c'è una configurazione con cui confrontare quella del backup: è normale su una macchina nuova."
    return 0
  fi
  log "Che cosa cambierebbe nella configurazione:"
  if [ -f "$TMP/config/.env" ]; then
    while IFS= read -r nome; do
      [ -n "$nome" ] || continue
      printf '    .env: %s\n' "$nome"; cambiate=1
    done < <(comm -3 <(grep -E '^[A-Za-z_][A-Za-z0-9_]*=' .env | sort) \
                     <(grep -E '^[A-Za-z_][A-Za-z0-9_]*=' "$TMP/config/.env" | sort) | tr -d '\t' | cut -d= -f1 | sort -u)
  fi
  for f in "$TMP/config/"compose*.yaml "$TMP/config/ingress"; do
    [ -e "$f" ] || continue
    nome="$(basename "$f")"
    diff -rq "$f" "$nome" >/dev/null 2>&1 || { printf '    %s\n' "$nome" | tr -cd '[:print:]\n'; cambiate=1; }
  done
  # i segreti: solo quali cambiano, nascono o restano fuori dal backup, mai il contenuto
  if [ -d "$TMP/secrets" ]; then
    while IFS= read -r nome; do
      cmp -s "$TMP/secrets/$nome" "secrets/$nome" && continue
      [ -f "$TMP/secrets/$nome" ] || nome="$nome (nel backup non c'è: resta quello di adesso)"
      printf '    secrets/%s\n' "$nome" | tr -d '\033\r'; cambiate=1
    done < <( { cd "$TMP/secrets" && ls -1; cd "$REPO_ROOT/secrets" 2>/dev/null && ls -1; } 2>/dev/null | grep '\.txt$' | sort -u)
  fi
  [ "$cambiate" = 1 ] || { ok "niente: è la stessa di adesso"; return 0; }
  [ "$ASSUME_YES" = 1 ] && return 0
  read -r -p "La scrivo? [s/N]: " ack
  case "$ack" in s|S|si|SI|y|Y|yes|YES) ;; *) die "Annullato: configurazione, segreti e volumi sono com'erano. Lo stack è FERMO: per riavviarlo, vps1777 up" ;; esac
}

# ───── 1. stop stack ─────
# 🔴 `--remove-orphans` NON è una rifinitura: senza, questo `down` lasciava ACCESO
#    l'ingress. Misurato il 09/08 (docker 29.4.1, A/B in sandbox): un `down` senza gli
#    `-f` costruisce il modello dai soli file che vede, e ciò che sta nell'overlay non
#    è nel modello ⇒ non viene fermato. Le label di progetto NON bastano (ipotesi
#    verificata e caduta): il container dell'overlay restava su e la rete usciva con
#    «Resource is still in use».
#      up  -f compose.yaml -f compose.ingress.X.yaml  →  base + ingress
#      down (senza -f)                                →  ferma base, ingress RESTA
#      down --remove-orphans                          →  ferma tutto, rete rimossa
#    Qui pesa perché è il passo 1 di un RESTORE: l'ingress servirebbe traffico sopra
#    volumi che stanno venendo ripristinati sotto di lui.
# 🔑 Si usa `--remove-orphans` e non gli `-f` di proposito: a questo punto il profilo
#    non è ancora stato letto (succede a r.180), e una cura che deve INDOVINARE quale
#    overlay era attivo sarebbe l'ennesimo insieme enumerato a mano. Docker sa già
#    cosa appartiene al progetto: glielo si chiede, invece di dirglielo.
# ── PRIMA di fermare lo stack si guarda se l'input si può leggere (21/11/2026) ──
# Lo stack si fermava qui, e solo dopo si scopriva una chiave sbagliata, un file troncato o uno
# snapshot senza tar: il servizio restava giù per un restore che non aveva toccato niente.
magic=""
if [ -d "$ARCHIVE" ]; then
  ls "$ARCHIVE"/*.tar >/dev/null 2>&1 || die "nessun .tar nello snapshot ($ARCHIVE): non fermo lo stack"
else
  [ -r "$ARCHIVE" ] || die "non riesco a leggere $ARCHIVE (permessi?): non fermo lo stack"
  controlla_impronta
  magic="$( (age -d -i "$AGE_KEY" "$ARCHIVE" 2>/dev/null || true) | head -c 4 | od -An -tx1 | tr -d ' \n')"
  [ -n "$magic" ] || die "decifratura fallita: chiave sbagliata, file troncato o non è un backup age ($ARCHIVE). Lo stack NON è stato fermato."
fi

log "Stop stack..."
docker compose down --remove-orphans 2>/dev/null || true
# Il `down` può fallire (e l'errore sopra è zittito): prima di svuotare i volumi si GUARDA che
# non giri più niente. Un restore con un servizio acceso scrive sopra dati che qualcuno sta usando.
# (se `ps` stesso non risponde, per esempio senza un compose in questa cartella, non c'è uno
# stack di cui parlare: conta zero)
ancora_su="$( (docker compose ps -q 2>/dev/null || true) | wc -l)"
[ "$ancora_su" -eq 0 ] || die "lo stack non si è fermato ($ancora_su container ancora attivi): non tocco i volumi. Fermalo a mano (docker compose down) e rilancia."

# ───── 2. decifra / leggi input ─────
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
if [ -d "$ARCHIVE" ]; then
  # Snapshot locale: directory con <vol>.tar — nessuna cifratura.
  # I tar si usano DOVE SONO (21/11/2026). Prima si copiavano tutti in `mktemp -d`: uno snapshot
  # dell'archivio pesa ~10 GB, /tmp può essere RAM o un disco già pieno dello snapshot stesso, e
  # l'errore della copia (coperto da 2>/dev/null) diventava «nessun .tar», a stack già fermo.
  log "Snapshot locale: $ARCHIVE"
  VOLDIR="$(cd "$ARCHIVE" && pwd)"
  ok "Snapshot trovato"
else
  # ── il formato si legge dai BYTE, non dal nome ──
  # Dal 0.43.13 backup.sh comprime prima di cifrare (zstd, o gzip) e il nome resta
  # `.tar.age` per contratto (vedi la sua testa). Qui si sbircia il magic number
  # del decifrato con una prima decifratura tagliata a 4 byte — costa una seconda
  # passata di age sul file, che è veloce, e non scrive 10 GB in chiaro su disco
  # solo per guardarne quattro. Poi la pipeline giusta, in streaming.
  #   28 b5 2f fd → zstd · 1f 8b → gzip · altro → tar nudo (i backup pre-0.43.13)
  log "Decifro archivio..."
  VOLDIR="$TMP/volumes"
  case "$magic" in
    28b52ffd)
      command -v zstd >/dev/null || die "il backup è compresso con zstd e qui zstd manca (apt install zstd)"
      log "  formato: tar + zstd"
      age -d -i "$AGE_KEY" "$ARCHIVE" | zstd -dc | tar -C "$TMP" -xf - ;;
    1f8b*)
      command -v gzip >/dev/null || die "il backup è compresso con gzip e qui gzip manca"
      log "  formato: tar + gzip"
      age -d -i "$AGE_KEY" "$ARCHIVE" | gzip -dc | tar -C "$TMP" -xf - ;;
    "")
      die "decifratura fallita: chiave sbagliata, file troncato o non è un backup age ($ARCHIVE)" ;;
    *)
      log "  formato: tar (non compresso)"
      age -d -i "$AGE_KEY" "$ARCHIVE" | tar -C "$TMP" -xf - ;;
  esac
  ok "Decifrato"
fi

# Mostra manifest
if [ -f "$TMP/MANIFEST.txt" ]; then
  log "Manifest del backup:"
  sed 's/^/    /' "$TMP/MANIFEST.txt"
fi

# ───── 3. restore config + secrets (saltato con --volumes-only) ─────
# Il backup del livello ARCHIVIO non porta config né segreti (stanno nel core): dirlo come un
# fatto, non con due avvisi «NON ripristinati» che su un restore si leggono come un guasto
# (collaudo su macchina vergine del 23/11/2026).
# Il MANIFEST c'è solo in un backup decifrato: una cartella di snapshot pre-update non ne ha.
# Letto senza guardare, il `sed` falliva e con `set -euo pipefail` chiudeva lo script qui, in
# silenzio e a stack fermo: dal 24/11 al 06/12/2026 nessuno snapshot si è potuto ripristinare.
LIVELLO_BACKUP=""
if [ -f "$TMP/MANIFEST.txt" ]; then
  LIVELLO_BACKUP="$(sed -n 's/^tier: //p' "$TMP/MANIFEST.txt" | head -1)"
fi
if [ -z "$VOLUMES_ONLY" ] && [ "$LIVELLO_BACKUP" = "archivio" ] && [ ! -d "$TMP/config" ] && [ ! -d "$TMP/secrets" ]; then
  log "Livello archivio: questo backup non contiene config né segreti (stanno nel backup core). Niente da ripristinare qui."
elif [ -z "$VOLUMES_ONLY" ]; then
  # Le cartelle di lavoro, come le creano i tre installatori (setup.sh, deploy.sh, engine.py).
  # Su una macchina nuova, dopo un clone, non esistono: al primo `up` Docker crea
  # `onboarding/` come ROOT e il gateway (uid 1000) non ci può scrivere. Misurato il
  # 06/12/2026 seguendo «Disaster recovery» alla lettera: «Permission denied», e un
  # `setup.sh` rilanciato lì sopra moriva su `chmod`. Si creano ORA, PRIMA dei segreti: così
  # lo strumento dei permessi, più sotto, trova `onboarding/` e la sistema per chi non ha l'uid 1000.
  # Di chi devono essere: dell'operatore, cioè di chi lancia; se lancia root, del proprietario
  # della cartella del prodotto (come ragiona lo strumento dei permessi). «Il chmod è riuscito» non
  # basta: a root riesce sempre, e le cartelle nascerebbero di root con «pronte» stampato sopra
  # (rilettura di Sagoma). Si guarda il proprietario, e se una non è a posto la chiusura lo dice.
  _op="$(id -u)"
  [ "$_op" != 0 ] || _op="$(stat -c %u "$REPO_ROOT" 2>/dev/null || echo 0)"
  mkdir -p onboarding var backups releases secrets
  _non_pronte=""
  for _d in onboarding var backups releases secrets; do
    [ "$(id -u)" != 0 ] || chown "$_op" "$_d" 2>/dev/null || true
    [ "$_d" = releases ] || chmod 700 "$_d" 2>/dev/null || true
    [ "$(stat -c %u "$_d" 2>/dev/null)" = "$_op" ] || _non_pronte="$_non_pronte $_d"
  done
  if [ "$_op" = 0 ]; then
    warn "Cartelle di lavoro di ROOT (restore lanciato da root in una cartella di root): i servizi girano come uid 1000 e non potranno scrivere in onboarding/. Rendi la cartella del prodotto di un utente normale PRIMA di riavviare lo stack."
  elif [ -n "$_non_pronte" ]; then
    warn "Cartelle di lavoro NON pronte:$_non_pronte (create da Docker come root?). PRIMA di riavviare lo stack: cd \"$REPO_ROOT\" && sudo chown $_op$_non_pronte && chmod 700$_non_pronte"
  else
    ok "Cartelle di lavoro pronte (onboarding, var, backups, releases)"
  fi
  unset _d _op _non_pronte

  mostra_la_config
  log "Ripristino config..."
  # ⚠️ Prima diceva `ok "Config ripristinata"` INCONDIZIONATO dopo tre `cp` con
  #   `2>/dev/null || true`: ogni fallimento era silenziato E forzato a successo,
  #   e bastava che `$TMP/config` esistesse — anche VUOTA — perché il restore
  #   annunciasse di aver ripristinato. Su un restore, quel messaggio è l'unica
  #   cosa che una persona guarda prima di ripartire.
  #   Il modo giusto era già dieci righe sotto, nel blocco `secrets`, che concatena
  #   con `&&` e quindi non può mentire. Qui non basta copiarlo: gli elementi sono
  #   tre e opzionali, quindi si CONTA ciò che è arrivato davvero e lo si dice.
  if [ -d "$TMP/config" ]; then
    _n=0 _falliti=""
    for _src in "$TMP/config/.env" "$TMP/config/"compose*.yaml "$TMP/config/ingress"; do
      [ -e "$_src" ] || continue          # non c'era nel backup: non è un fallimento
      if cp -a "$_src" . 2>/dev/null; then
        _n=$((_n + 1))
      else
        _falliti="$_falliti $(basename "$_src")"
      fi
    done
    if [ -n "$_falliti" ]; then
      warn "Config ripristinata solo in parte ($_n ok) — NON copiati:$_falliti"
    elif [ "$_n" -gt 0 ]; then
      ok "Config ripristinata ($_n elementi)"
    else
      warn "Config NON ripristinata: la cartella config/ del backup è vuota"
    fi
    unset _n _falliti _src
  else
    warn "Config NON ripristinata: il backup non contiene una cartella config/"
  fi

  log "Ripristino secrets..."
  mkdir -p secrets
  if [ -d "$TMP/secrets" ]; then
    # Come per la config (H72): un `cp` fallito non può finire in «Restore completato».
    if ls "$TMP/secrets/"*.txt >/dev/null 2>&1; then
      cp -a "$TMP/secrets/"*.txt secrets/ || die "ripristino dei secrets fallito (permessi su secrets/?)"
      chmod 600 secrets/*.txt
      [ ! -f "$SCRIPT_DIR/permessi-servizi.sh" ] || bash "$SCRIPT_DIR/permessi-servizi.sh" "$REPO_ROOT" || warn "permessi dei segreti per i servizi non messi: lancia tools/permessi-servizi.sh prima di avviare"
      ok "Secrets ripristinati"
    else
      warn "Secrets NON ripristinati: la cartella secrets/ del backup è vuota"
    fi
  else
    warn "Secrets NON ripristinati: il backup non contiene una cartella secrets/"
  fi
fi

# ───── 4. restore volumi ─────
# Con --volumes-only ripristina solo i volumi elencati (nomi corti o completi).
_want_volume() {
  [ -z "$VOLUMES_ONLY" ] && return 0
  local name="$1" short
  short="${name#vps1777_}"
  case ",$VOLUMES_ONLY," in
    *",$name,"*|*",$short,"*) return 0 ;;
    *) return 1 ;;
  esac
}

# Dalla 0.98.71 né uno snapshot (`"senza_indici": true` in meta.json) né un backup dell'archivio (`indici: fuori` nel
# MANIFEST) portano gli indici della ricerca per senso: si tengono quelli del volume, che altrimenti costerebbero
# giorni di calcolo. Tutto il resto si svuota come sempre. Se qualcuno sta scrivendo e qualcosa resta, si estrae LO
# STESSO (un volume vuoto è peggio) e si esce 3. Poi via gli indici rimasti senza il loro DB (hanno i vettori di
# messaggi che non ci sono più), e gli altri si segnano vecchi, così il giro notturno li riallinea col DB tornato.
SVUOTA='rm -rf /dst/* /dst/..?* /dst/.[!.]* 2>/dev/null; tar -C /dst -xf /src.tar'
INDICI_FUORI=0
if [ -d "$ARCHIVE" ] && grep -q '"senza_indici": true' "$ARCHIVE/meta.json" 2>/dev/null; then INDICI_FUORI=1; fi
if [ -f "$TMP/MANIFEST.txt" ] && grep -qx 'indici: fuori' "$TMP/MANIFEST.txt"; then INDICI_FUORI=1; fi
if [ "$INDICI_FUORI" = 1 ]; then
  log "La copia non porta gli indici della ricerca per senso: tengo quelli che ci sono"
  # shellcheck disable=SC2016  # si espande nel contenitore
  SVUOTA='set -e; cd /dst
via() { find . -mindepth 1 ! -type d ! \( -type f \( -path "./db/*.vec.db" -o -path "./db/*.vec.db-journal" \
  -o -path "./db/*.vec.db.parziale" -o -path "./db/*.vec.db.parziale-journal" \) \) "$@"; }
via -delete || true
find . -mindepth 1 -depth -type d -exec rmdir {} \; 2>/dev/null || true
sporco="$(via | head -n 1)" || true
tar -xf /src.tar
for f in ./db/*.vec.db ./db/*.vec.db-journal ./db/*.vec.db.parziale ./db/*.vec.db.parziale-journal; do
  [ -f "$f" ] || continue
  if [ -f "${f%.vec.db*}.db" ]; then touch -c -d "2000-01-01 00:00:00" "$f"; else rm -f "$f"; fi
done
[ -z "$sporco" ] || exit 3'
fi

log "Ripristino volumi Docker..."
_ripristinati=0
_sporchi=""
if [ -d "$VOLDIR" ]; then
  for tar_file in "$VOLDIR"/*.tar; do
    [ -f "$tar_file" ] || continue
    vol_name="$(basename "$tar_file" .tar)"
    # Snapshot locali possono usare nomi corti: normalizza al nome compose.
    case "$vol_name" in vps1777_*) ;; *) vol_name="vps1777_${vol_name}" ;; esac
    _want_volume "$vol_name" || { log "  → $vol_name (saltato)"; continue; }
    log "  → $vol_name"
    # Crea volume se non esiste
    docker volume create "$vol_name" >/dev/null
    docker run --rm \
      -v "$vol_name:/dst" \
      -v "$tar_file:/src.tar:ro" \
      --entrypoint sh \
      busybox:1.37.0@sha256:bdf57e528e45e4433820e045b29b4597825a1c9e38353532d90a01445013f82e \
      -c "$SVUOTA" || {
        [ $? -eq 3 ] || die "ripristino del volume $vol_name FALLITO: il volume è stato svuotato e non riempito. Rilancia il restore prima di riavviare lo stack."
        _sporchi="$_sporchi $vol_name"; }
    _ripristinati=$((_ripristinati + 1))
  done
fi
# «Volumi ripristinati» si dice solo se è vero: zero volumi (un --volumes-only che non combacia
# con nessun tar, un backup senza volumes/) è un restore che non ha ripristinato i dati.
if [ "$_ripristinati" -eq 0 ]; then
  die "nessun volume ripristinato${VOLUMES_ONLY:+ (--volumes-only «$VOLUMES_ONLY» non combacia con nessun tar)}: i dati sono quelli di prima."
fi
ok "Volumi ripristinati: $_ripristinati"

# Le credenziali tornano indietro coi dati: chi era stato tolto dopo il backup rientra, e va detto qui, a chi lo fa.
if [ -d "$VOLDIR" ] && _want_volume vps1777_gateway-data \
   && { [ -f "$VOLDIR/gateway-data.tar" ] || [ -f "$VOLDIR/vps1777_gateway-data.tar" ]; }; then
  warn "Connettori e revoche sono quelli del giorno della copia: un connettore tolto DOPO è di nuovo valido."
  warn "Guarda /admin/connettori. Se ripristini dopo un furto o una manomissione, ruota anche oauth_signing_secret (docs/SECRETS.md): chiude tutti i gettoni."
fi

# ───── 5. done ─────
echo
if [ -n "$_sporchi" ]; then
  warn "Lo stack è FERMO. Per riavviarlo com'è adesso:"
  comando_riavvio
  die "i dati sono stati rimessi, ma qualcuno scriveva nel volume durante il ripristino:$_sporchi. Ferma chi scrive (vps1777 indice-notturno, un caricamento) e rilancia il ripristino."
fi
ok "Restore completato."
if [ "$INDICI_FUORI" = 1 ]; then
  log "Gli indici tenuti li riallinea il giro notturno; se è spento, a stack riavviato: vps1777 indice-notturno"
  log "Un archivio senza indice si cerca per parole. Per rifarlo: vps1777 indice-notturno --accoda <archivio>"
fi
log "Per riavviare lo stack:"
comando_riavvio
