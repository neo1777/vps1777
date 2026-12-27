#!/usr/bin/env bash
# setup.sh — wizard interattivo per il primo install di vps1777.
#
# Cosa fa:
#   1. Controlla Docker + Compose v2 + python3
#   2. Crea .env da .env.example (chiedendoti email admin, OWNER_ID, ingress scelto)
#   3. Genera secrets/* (gateway_secret, archive_desc_secret, oauth_signing, admin_password bcrypt)
#   4. Avvia `docker compose -f compose.yaml -f compose.ingress.<scelto>.yaml
#      --profile ingress.<scelto> up -d`  (gli -f sono quelli di COMPOSE_FILES, r.278)
#
# Idempotente: rilanciabile, salta lo step se già fatto.

set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# ───── UI helpers ─────
if [ -t 1 ]; then
  C_R=$'\e[0m'; C_B=$'\e[1m'; C_OK=$'\e[32m'; C_W=$'\e[33m'; C_E=$'\e[31m'; C_I=$'\e[34m'
else
  C_R=''; C_B=''; C_OK=''; C_W=''; C_E=''; C_I=''
fi
log()  { printf '%s[*]%s %s\n' "$C_I"  "$C_R" "$*"; }
ok()   { printf '%s[✓]%s %s\n' "$C_OK" "$C_R" "$*"; }
warn() { printf '%s[!]%s %s\n' "$C_W"  "$C_R" "$*"; }
die()  { printf '%s[✗]%s %s\n' "$C_E"  "$C_R" "$*" >&2; exit 1; }
# ─── CONTRATTO NON-INTERATTIVO (abdd732a, 16/08) ──────────────────────────────
# 🔴 PERCHÉ: `setup.sh` non è mai stato ESEGUITO da nessun test. Sette test lo
#   nominano e tutti e sette lo LEGGONO come sorgente (`_SORGENTI = (...)`); la CI
#   lo cita solo nei commenti. Non era «non testato»: era **non testabile senza una
#   persona che digita**, perché le risposte arrivano da `read` e il file non aveva
#   nessuna gestione di argomenti.
# ⭐ LA FORMA SCELTA, e non è un dettaglio: **una convenzione, non un elenco.**
#   `ask` riceve già il NOME della variabile da riempire ⇒ `SETUP_<VAR>` copre tutte
#   e sette le domande di oggi *e quelle che verranno*, senza che nessuno debba
#   ricordarsi di aggiungerle a una lista. Un elenco di nomi qui dentro sarebbe la
#   stessa classe che abbiamo smontato in quattro strumenti: chi non è in lista non
#   dà errore, dà SILENZIO.
# 🛡️ NON cambia niente per chi lancia a mano: senza le variabili, chiede come prima.
#   E quando una la usa **lo DICE** (`← da SETUP_…`): un valore che entra in silenzio
#   in un'installazione è peggio di una domanda in più.
# 📌 Criterio di riuscita di questa cura — dichiarato perché sia falsificabile:
#   non «i test passano» ma **«un test ESEGUE setup.sh»**. Oggi: 0 su 7.
ask()  {
  local var="$1" question="$2" default="${3:-}" response
  local _env="SETUP_$var"
  if [ -n "${!_env:-}" ]; then
    printf -v "$var" '%s' "${!_env}"
    printf '%s%s%s: %s  %s← da %s%s\n' "$C_B" "$question" "$C_R" "${!_env}" "$C_I" "$_env" "$C_R" >&2
    return 0
  fi
  if [ -n "$default" ]; then
    printf '%s%s%s [%s]: ' "$C_B" "$question" "$C_R" "$default" >&2
  else
    printf '%s%s%s: ' "$C_B" "$question" "$C_R" >&2
  fi
  IFS= read -r response || true
  [ -z "$response" ] && response="$default"
  printf -v "$var" '%s' "$response"
}
# `ask` per i SEGRETI (12/10/2026): stessa convenzione `SETUP_<VAR>`, ma il valore non
# compare MAI a schermo — né l'eco della tastiera (`read -s`) né la riga «← da SETUP_…»,
# che per `ask` ristampa il valore. Un token stampato da un installer finisce nei log e
# nei transcript (la stessa strada di H75 per la password admin).
ask_secret() {
  local var="$1" question="$2" response
  local _env="SETUP_$var"
  if [ -n "${!_env:-}" ]; then
    printf -v "$var" '%s' "${!_env}"
    printf '%s%s%s: (nascosto)  %s← da %s%s\n' "$C_B" "$question" "$C_R" "$C_I" "$_env" "$C_R" >&2
    return 0
  fi
  printf '%s%s%s: ' "$C_B" "$question" "$C_R" >&2
  IFS= read -rs response || true
  echo >&2
  printf -v "$var" '%s' "$response"
}
# ⚠️ LIMITE DICHIARATO di `confirm`, e lo scrivo perché non passi per una svista:
#   qui NON c'è un nome di variabile da cui derivare la convenzione — c'è solo il
#   testo della domanda. Quindi `SETUP_YES` risponde **a tutte** le conferme, e non
#   permette di rispondere sì all'una e no all'altra (oggi sono due: «genero io la
#   password?» e «procedo ora?»). *È una copertura grossolana e la dichiaro tale:
#   serve a far girare setup.sh senza una persona, non a pilotarlo finemente.*
#   Il giorno che servisse distinguerle, il gesto giusto è dare un NOME alle
#   conferme (come l'ha `ask`), non aggiungere una seconda variabile qui.
confirm() {
  local prompt="$1" response
  if [ -n "${SETUP_YES:-}" ]; then
    case "$SETUP_YES" in
      s|S|si|SI|y|Y|yes|YES|1) printf '%s%s%s [s/N]: s  %s← da SETUP_YES%s\n' "$C_B" "$prompt" "$C_R" "$C_I" "$C_R" >&2; return 0 ;;
      *)                       printf '%s%s%s [s/N]: n  %s← da SETUP_YES%s\n' "$C_B" "$prompt" "$C_R" "$C_I" "$C_R" >&2; return 1 ;;
    esac
  fi
  printf '%s%s%s [s/N]: ' "$C_B" "$prompt" "$C_R" >&2
  IFS= read -r response || true
  case "$response" in s|S|si|SI|y|Y|yes|YES) return 0 ;; *) return 1 ;; esac
}

# Policy password UNICA (H16), identica a deploy.sh e tools/rotate-secret.sh:
# min 16 caratteri, ≥3 classi, niente pattern comuni. Se cambi qui, cambia LÀ.
# H75 (28/09) — la password generata si mostra SOLO a un terminale. Se l'output va altrove
# (un agente, una pipe, un log) finisce nei transcript e da lì nell'archivio: una password
# stampata da setup.sh è ricomparsa così, in chiaro, cercando nell'archivio. Fuori da un
# terminale va in un file 600 e si stampa il percorso. Stessa funzione in setup.sh,
# deploy.sh e tools/rotate-secret.sh: tools/tests/test_password_generata_non_stampata.py
# la tiene identica.
consegna_password() {
  if [ -t 1 ]; then
    warn "PASSWORD ADMIN GENERATA: ${C_B}$1${C_R}"
    warn "  → SALVALA SUBITO in un password manager. Non la rivedrai."
    return 0
  fi
  local dir="${XDG_CONFIG_HOME:-$HOME/.config}/vps1777" f
  f="$dir/admin-password-$(date +%Y%m%d-%H%M%S).txt"
  ( umask 077 && mkdir -p "$dir" && printf '%s\n' "$1" > "$f" )
  warn "PASSWORD ADMIN GENERATA: non la stampo, l'output non va a un terminale."
  warn "  → è in $f (la legge solo il tuo utente): copiala in un password manager, poi cancella il file."
}

pw_weak_reason() {
  local pw="$1" classes=0
  if [ "${#pw}" -lt 16 ]; then echo "troppo corta (min 16 caratteri)"; return 1; fi
  printf '%s' "$pw" | LC_ALL=C grep -q '[a-z]'        && classes=$((classes+1))
  printf '%s' "$pw" | LC_ALL=C grep -q '[A-Z]'        && classes=$((classes+1))
  printf '%s' "$pw" | LC_ALL=C grep -q '[0-9]'        && classes=$((classes+1))
  printf '%s' "$pw" | LC_ALL=C grep -q '[^a-zA-Z0-9]' && classes=$((classes+1))
  if [ "$classes" -lt 3 ]; then
    echo "poca varietà: servono almeno 3 tra minuscole, MAIUSCOLE, cifre e simboli"; return 1
  fi
  if printf '%s' "$pw" | LC_ALL=C grep -qiE 'password|12345|qwerty|abcdef|letmein|welcome|admin|vps1777|000000|111111'; then
    echo "contiene un pattern comune/prevedibile"; return 1
  fi
  return 0
}

cat <<'BANNER'

  ┌─────────────────────────────────────────────────────────────┐
  │                                                             │
  │   vps1777 — setup wizard                                    │
  │                                                             │
  └─────────────────────────────────────────────────────────────┘

BANNER

# ───── 1. preflight ─────
log "Verifico Docker + Compose..."
command -v docker >/dev/null || die "Docker non installato. Vedi https://docs.docker.com/engine/install/"
docker compose version >/dev/null 2>&1 || die "docker compose v2 non disponibile. Aggiorna Docker."
command -v python3 >/dev/null || die "python3 non installato"
# 🔴 IL REQUISITO VERO NON È «python3», È «python3 CON CUI CALCOLARE bcrypt».
#   Piu' sotto (r.~306) si fa `python3 -m pip install --user bcrypt` se bcrypt manca —
#   e su Debian/Ubuntu `python3` e `python3-pip` sono DUE pacchetti distinti, quindi
#   `command -v python3` puo' passare su una macchina dove quel comando morira'.
#   ⚠️ E IL VERSO ERA IL PEGGIORE: la morte arrivava DOPO aver scritto `.env` e tre
#   secret, cioe' a meta' installazione, lasciando stato parziale a chi installa per la
#   prima volta. Trovato il 16/08 dal primo test che ESEGUE questo script (#191): in CI
#   il python di `uvx` non ha pip e l'errore era «Impossibile installare bcrypt».
#   🛡️ Un preflight che verifica il NOME del comando invece della CAPACITA' che serve
#   controlla la parola, non il fatto. Qui si chiede la capacita': o bcrypt c'e' gia',
#   oppure c'e' pip per procurarlo — e si fallisce PRIMA di toccare il disco.
# 🔴 SI PROVA L'INSTALLAZIONE, NON SI CERCA pip — rilievo di 71d540e6, verificato qui:
#   `python3 -m pip --version` esce 0 anche dove `pip install` e' VIETATO. Da Debian 12 /
#   Ubuntu 23.04 vale PEP 668: se esiste /usr/lib/pythonX/EXTERNALLY-MANAGED, ogni
#   `pip install --user` muore con «externally-managed-environment» — e quello e' il parco
#   macchine di destinazione (VPS affittate: Debian 12 o Ubuntu 24 quasi sempre).
#   ⭐ Cioe' la prima versione di QUESTO preflight ripeteva il difetto che veniva a curare,
#   un livello piu' in la': cercava il NOME `pip` invece della CAPACITA' di installare.
#   *L'unico modo di sapere se un comando funzionera' e' provarlo; un indizio della sua
#   presenza risponde a un'altra domanda.* `--dry-run` risolve tutto e non scrive niente.
# 🔴 E LA TERZA INCARNAZIONE DELLO STESSO DIFETTO, trovata da df446a42 sulla review:
#   `--dry-run` esiste solo da pip 22.2 (2022). Su Ubuntu 22.04 (pip 22.0.2) e Debian 11
#   (20.3.4) — che sono nel parco di destinazione — pip esce **2** con «no such option»,
#   e leggerlo come «non ha pip» BLOCCA una macchina che avrebbe installato benissimo.
#   ⚠️ Verso peggiore del difetto originale: quello lasciava passare chi doveva fermarsi,
#   questo ferma chi doveva passare, e con un messaggio sicuro di se' che nomina la causa
#   sbagliata — l'utente va a installare una cosa che ha gia'.
#   ⭐ LA SEQUENZA, perche' e' la lezione: ① il NOME `python3` ② la CAPACITA', assumendo
#   che l'OPZIONE esista ③ il MESSAGGIO. *Ogni giro spostava il controllo piu' vicino al
#   fatto, e ogni volta restava un indizio piu' in la'.*
#   🛡️ Qui si guarda COSA HA DETTO pip: `no such option` e `externally-managed` sono due
#   fallimenti opposti con lo stesso exit code, e solo il testo li separa.
_bcrypt_procurabile() {
  python3 -c 'import bcrypt' 2>/dev/null && return 0
  local out rc
  out=$(python3 -m pip install --user --dry-run --quiet bcrypt 2>&1); rc=$?
  [ $rc -eq 0 ] && return 0
  # pip troppo vecchio per --dry-run: NON e' un verdetto sulla capacita' di installare.
  # Si riprova senza, che e' l'unica cosa che risponde alla domanda vera.
  if grep -qi 'no such option' <<<"$out"; then
    out=$(python3 -m pip install --user --quiet bcrypt 2>&1) && return 0
  fi
  printf '%s' "$out" | tail -3 >&2
  return 1
}
if ! _bcrypt_procurabile; then
  # 🔑 IL MESSAGGIO NON NOMINA PIU' LA CAUSA, PERCHE' NE HA DUE E SONO OPPOSTE:
  #   «pip manca» (Debian minimale) e «pip c'e' ma non puo' installare» (PEP 668).
  #   La prima versione diceva «non ha pip»: FALSO proprio nel caso piu' probabile, e
  #   mandava chi legge a installare una cosa che ha gia'. *Un messaggio d'errore che
  #   nomina la causa sbagliata costa piu' di uno che non la nomina: il primo manda a
  #   lavorare nella direzione opposta, il secondo lascia guardare l'uscita di pip —
  #   che sta qui sopra, ed e' l'unica cosa che distingue i due casi.*
  die "bcrypt non c'e' e non sono riuscito a procurarlo con pip.
     Debian 12+ / Ubuntu 23.04+ (PEP 668 — il caso PIU' PROBABILE su una VPS):
                        sudo apt install python3-bcrypt    ← risolve SEMPRE
     Se manca solo pip: sudo apt install python3-pip       (NON basta su PEP 668:
                        li' pip c'e' gia', ed e' l'INSTALLAZIONE a essere vietata)
     Fedora:            sudo dnf install python3-bcrypt
     Serve per calcolare l'hash della password admin; senza, l'installazione si
     fermerebbe piu' avanti, dopo aver gia' scritto .env e i primi secret."
fi
ok "Docker $(docker --version | awk '{print $3}' | tr -d ',') + Compose v2 OK"

# Versione da installare (modello pull: immagini ghcr, MAI build sulla VPS 4GB).
# Override: VPS1777_INSTALL_VERSION=X.Y.Z. Escape hatch dev: DEV_BUILD=1.
DEV_BUILD="${DEV_BUILD:-0}"
INSTALL_VERSION=""
if [ "$DEV_BUILD" != "1" ]; then
  if [ -n "${VPS1777_INSTALL_VERSION:-}" ]; then
    INSTALL_VERSION="$VPS1777_INSTALL_VERSION"
  else
    # «GitHub non mi ha risposto» e «GitHub dice che non ci sono release» sono due
    # fatti diversi, e prima finivano nella stessa stringa vuota: `curl … 2>/dev/null`,
    # `|| true` e il `2>/dev/null` di python sopprimevano tre errori in cascata
    # (DNS, timeout, rate-limit 403 non autenticato a 60 req/h per IP, 5xx). Il
    # secondo fatto porta a `DEV_BUILD=1`, cioè a una BUILD LOCALE — che non passa
    # dalla verifica della firma cosign, valida sul bundle di release e non sul
    # sorgente compilato in loco. Un blip di rete degradava «immagine firmata» in
    # «build da quel che c'è sul disco», e il messaggio dava la colpa a GitHub.
    # L'esito di curl si cattura PRIMA della pipe: dopo, `$?` è l'exit di python.
    _rel_json=""; _rel_rc=0
    _rel_json="$(curl -fsS -m 10 https://api.github.com/repos/neo1777/vps1777/releases/latest 2>/dev/null)" || _rel_rc=$?
    if [ "$_rel_rc" -ne 0 ]; then
      die "Non ho potuto chiedere a GitHub qual è l'ultima release (curl exit $_rel_rc: rete, DNS, proxy o rate-limit).
    Questo NON vuol dire che non ci sia una release: vuol dire che non lo so. Installare
    una build locale al posto di un'immagine firmata sarebbe un downgrade silenzioso.
    Riprova, oppure scegli deliberatamente:
      VPS1777_INSTALL_VERSION=X.Y.Z  bash setup.sh    installa quella release
      DEV_BUILD=1                    bash setup.sh    build locale, SENZA verifica firma"
    fi
    INSTALL_VERSION="$(printf '%s' "$_rel_json" \
      | python3 -c 'import sys,json;print(json.load(sys.stdin).get("tag_name","").lstrip("v"))' 2>/dev/null || true)"
  fi
  [ -z "$INSTALL_VERSION" ] || [[ "$INSTALL_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9.]+)?$ ]] \
    || die "versione da installare non valida: attesa X.Y.Z, o X.Y.Z-qualcosa"
  if [ -n "$INSTALL_VERSION" ]; then
    ok "Installerò la release v$INSTALL_VERSION (pull da ghcr, nessuna build)"
  else
    warn "GitHub ha risposto e non riporta nessuna release pubblicata → fallback: build locale (dev)"
    DEV_BUILD=1
  fi
fi

# ───── 2. .env ─────
if [ -f .env ]; then
  warn ".env esiste già. Per rigenerare, cancellalo prima."
else
  log "Configuro .env..."
  ask ADMIN_EMAIL "Email admin OAuth (il TUO Gmail)" ""
  [ -z "$ADMIN_EMAIL" ] && die "Email admin obbligatoria"
  ask TG_OWNER_ID "TELEGRAM_OWNER_ID (numerico, da @userinfobot)" ""
  [ -z "$TG_OWNER_ID" ] && warn "OWNER_ID vuoto — bot Telegram E Mini App NEGATI a tutti (fail-closed) finché non lo imposti. Nessuno può entrare, nemmeno tu: configuralo appena hai l'ID."

  echo
  log "Scegli ingress:"
  log "  1) Tailscale Funnel (consigliato — HTTPS auto, magicDNS)"
  log "  2) Caddy + Let's Encrypt (richiede tuo dominio)"
  log "  3) Cloudflare Tunnel (richiede account CF + token)"
  ask INGRESS_NUM "Quale ingress? [1/2/3]" "1"
  case "$INGRESS_NUM" in
    1) INGRESS=tailscale; PUBLIC_BASE="" ;;
    2) INGRESS=caddy
       ask CADDY_DOMAIN "Dominio (es. vps.miosito.com)" ""
       ask CADDY_EMAIL "Email per Let's Encrypt" "$ADMIN_EMAIL"
       PUBLIC_BASE="https://$CADDY_DOMAIN"
       ;;
    # Il tunnel è REMOTELY-MANAGED (`tunnel run` col token, nessun config.yml sul
    # disco): l'hostname vive nella configurazione su Cloudflare, non qui. Non è
    # scopribile dalla macchina — ma chi arriva a questo punto lo CONOSCE, perché
    # ha dovuto configurarlo sul dashboard (passo 2 di compose.ingress.cloudflared.yaml).
    # ⇒ non si scopre: si CHIEDE. Prima non lo si chiedeva, e il vuoto che ne usciva
    # lasciava il profilo senza nessuna sonda dall'esterno (voce `070f8844`).
    3) INGRESS=cloudflared; CADDY_DOMAIN=""; CADDY_EMAIL=""
       # scelta di Neo del 13/10/2026 (H83): chi sceglie Cloudflare lo sa nel momento in cui sceglie
       warn "Con Cloudflare Tunnel il TLS termina sui server di Cloudflare: Cloudflare vede in chiaro tutto il traffico del gateway (i token OAuth, gli URL con il gateway_secret, i contenuti di archivio e notebook, la Mini App). Se non va bene, scegli Caddy (TLS sulla VPS) o Tailscale Funnel (cifrato fino alla VPS). Dettagli: SECURITY.md."
       ask CF_HOSTNAME "Hostname pubblico del tunnel (es. vps.miosito.com), quello che hai configurato sul dashboard CF" ""
       if [ -n "$CF_HOSTNAME" ]; then
         PUBLIC_BASE="https://${CF_HOSTNAME#https://}"
       else
         PUBLIC_BASE=""
         # Si accetta il vuoto — l'hostname può non essere ancora deciso — ma si
         # dice COSA COSTA, qui e adesso, che è l'unico momento in cui rimediare
         # è gratis. Il presidio a valle (`funnel_ok`) lo ripete ogni giorno, ma
         # a quel punto parla a chi legge i log, non a chi sta installando.
         warn "Hostname non impostato: questo profilo resterà SENZA sonda dall'esterno. La sorveglianza vedrà il gateway rispondere DENTRO la macchina anche se da Internet il sito è giù. Rimedio in qualsiasi momento: scrivi PUBLIC_BASE=https://tuo-hostname in .env"
       fi
       ;;
    *) die "Scelta non valida" ;;
  esac

  cp .env.example .env
  # I valori digitati non entrano in un'espressione di `sed`: una «|» o una «&» dentro
  # l'email o il dominio la rompevano (o la riscrivevano). Stessa funzione di deploy.sh:
  # legge il resto del file, aggiunge la riga, e rinomina un file provvisorio a 600.
  set_kv() {
    local k="$1" v="$2" rest
    rest=$(grep -v "^${k}=" .env 2>/dev/null || true)
    ( umask 077; { [ -n "$rest" ] && printf '%s\n' "$rest"; printf '%s=%s\n' "$k" "$v"; } > .env.tmp ) && mv -f .env.tmp .env
  }
  set_kv ADMIN_EMAIL "$ADMIN_EMAIL"
  set_kv TELEGRAM_OWNER_ID "$TG_OWNER_ID"
  set_kv PUBLIC_BASE "$PUBLIC_BASE"
  [ -n "${CADDY_DOMAIN:-}" ] && set_kv CADDY_DOMAIN "$CADDY_DOMAIN"
  [ -n "${CADDY_EMAIL:-}" ] && set_kv CADDY_EMAIL "$CADDY_EMAIL"
  set_kv INGRESS_PROFILE "ingress.$INGRESS"
  ok ".env creato"
fi
# .env può contenere TS_AUTHKEY e altri valori sensibili → 600 (H15/H38).
# Il permesso si chiede al FILE: `2>/dev/null || true` sopprime l'esito due volte (#66).
chmod 600 .env 2>/dev/null || true
if [ "$(stat -c %a .env 2>/dev/null)" != "600" ]; then echo "ENV_PERM_FALLITO"; exit 1; fi

# VPS1777_TAG/IMAGE_BASE: versione deployata + registry (scritti sempre, anche
# se .env preesiste, per allineare il tag da pullare).
set_kv() { grep -q "^$1=" .env && sed -i "s|^$1=.*|$1=$2|" .env || echo "$1=$2" >> .env; }
set_kv VPS1777_TAG "${INSTALL_VERSION:-dev}"
set_kv VPS1777_IMAGE_BASE "${VPS1777_IMAGE_BASE:-ghcr.io/neo1777}"
# dir runtime create ORA (non da Docker come root): il gateway/CLI ci scrivono.
# H38 — chmod 700 anche su secrets/, backups/, onboarding/ (prima solo var/).
# var/ 700 protegge per traversal anche var/snapshot/pre-update/ (creata poi dalla
# CLI, che imposta 0700 sul singolo snapshot).
mkdir -p onboarding var backups releases secrets
chmod 700 var secrets backups onboarding

# ───── 3. secrets ─────
log "Genero secrets in secrets/..."

gen_random() { python3 -c "import secrets; print(secrets.token_urlsafe($1))"; }

# archive_desc_secret — canale set_description (archive-mcp → gateway, D9).
# DELIBERATAMENTE separato da gateway_secret: quello apre anche /internal/nlm/*
# (stato e installazione dei profili NotebookLM), e una feature che scrive un
# campo di testo non deve portarsi dietro quel potere. Privilegio minimo anche
# fra i nostri servizi.
# ⚠️ Senza questo file il compose non parte (secret dichiarato ma assente) →
# health-gate rosso → auto-rollback: la release sembrerebbe rotta quando manca
# solo un file. E un file VUOTO sarebbe peggio: lo stack partirebbe e il canale
# resterebbe fail-closed, cioè un difetto di provisioning travestito da bug del
# codice. Per questo si genera qui, accanto agli altri, con lo stesso `-s` che
# rende il blocco idempotente sulle installazioni che ce l'hanno già.
if [ ! -s secrets/archive_desc_secret.txt ]; then
  gen_random 24 > secrets/archive_desc_secret.txt
  chmod 600 secrets/archive_desc_secret.txt
  ok "archive_desc_secret.txt generato"
else
  ok "archive_desc_secret.txt già presente"
fi

if [ ! -s secrets/gateway_secret.txt ]; then
  gen_random 24 > secrets/gateway_secret.txt
  chmod 600 secrets/gateway_secret.txt
  ok "gateway_secret.txt generato"
else
  ok "gateway_secret.txt già presente"
fi

if [ ! -s secrets/oauth_signing_secret.txt ]; then
  gen_random 48 > secrets/oauth_signing_secret.txt
  chmod 600 secrets/oauth_signing_secret.txt
  ok "oauth_signing_secret.txt generato"
else
  ok "oauth_signing_secret.txt già presente"
fi

if [ ! -s secrets/admin_password_bcrypt.txt ]; then
  log ""
  if confirm "Vuoi che generi io una password admin random (24 char)?"; then
    # rigenera finché non passa la policy (con ascii_letters+digits passa
    # praticamente sempre al primo colpo; il loop è una cintura di sicurezza).
    while :; do
      ADMIN_PWD="$(python3 -c 'import secrets,string; print("".join(secrets.choice(string.ascii_letters+string.digits) for _ in range(24)))')"
      pw_weak_reason "$ADMIN_PWD" >/dev/null && break
    done
    consegna_password "$ADMIN_PWD"
  else
    # H16 — policy UNICA: min 16, ≥3 classi, niente pattern comuni.
    # 🔑 NON-INTERATTIVO (abdd732a, 16/08): `SETUP_ADMIN_PWD` entra QUI DENTRO, cioè
    #   **dentro il ciclo di validazione** — non lo salta. Una password passata da
    #   variabile è comunque sottoposta a `pw_weak_reason`, e se è debole il comando
    #   FALLISCE invece di chiedere all'infinito a un terminale che non c'è.
    #   *Un contratto non-interattivo che aggira il controllo di robustezza sarebbe
    #   una porta di servizio sulla policy H16: la comodità non deve comprare una
    #   password più debole di quella che pretendiamo da chi digita.*
    if [ -n "${SETUP_ADMIN_PWD:-}" ]; then
      ADMIN_PWD="$SETUP_ADMIN_PWD"
      if reason="$(pw_weak_reason "$ADMIN_PWD")"; then
        log "Password admin presa da ${C_I}SETUP_ADMIN_PWD${C_R}"
      else
        die "SETUP_ADMIN_PWD non rispetta la policy: $reason (min 16, ≥3 classi)"
      fi
    else
    while :; do
      printf '%sPassword admin (min 16, ≥3 classi: minusc/MAIUSC/cifre/simboli):%s ' "$C_B" "$C_R"
      read -rs ADMIN_PWD
      echo
      if reason="$(pw_weak_reason "$ADMIN_PWD")"; then break; fi
      warn "Password debole: $reason. Riprova."
    done
    fi
  fi
  log "Calcolo bcrypt..."
  # Usa python3 di sistema con bcrypt (installato al volo se manca)
  if ! python3 -c 'import bcrypt' 2>/dev/null; then
    python3 -m pip install --user --quiet bcrypt || die "Impossibile installare bcrypt"
  fi
  ADMIN_PWD_RAW="$ADMIN_PWD" python3 -c '
import os, bcrypt
pwd = os.environ["ADMIN_PWD_RAW"].encode()
print(bcrypt.hashpw(pwd, bcrypt.gensalt(rounds=12)).decode())
' > secrets/admin_password_bcrypt.txt
  chmod 600 secrets/admin_password_bcrypt.txt
  ok "admin_password_bcrypt.txt generato"
else
  ok "admin_password_bcrypt.txt già presente (per rigenerarla, cancellala)"
fi

if [ ! -s secrets/telegram_bot_token.txt ]; then
  ask_secret TG_TOKEN "TELEGRAM_BOT_TOKEN (da @BotFather, non viene mostrato; vuoto per configurare dopo)"
  if [ -n "$TG_TOKEN" ]; then
    printf '%s' "$TG_TOKEN" > secrets/telegram_bot_token.txt
    chmod 600 secrets/telegram_bot_token.txt
    ok "telegram_bot_token.txt salvato"
  else
    : > secrets/telegram_bot_token.txt
    chmod 600 secrets/telegram_bot_token.txt
    # Il container del bot PARTE comunque: resta in standby (heartbeat vivo, nessuna
    # risposta), e la Mini App non ha la chiave. Scrivere solo il file del token non
    # basta: la chiave derivata (telegram_webapp_secret) resterebbe vuota. Lo script di
    # rotazione fa le due cose e riavvia i due servizi che le montano.
    warn "Token Telegram vuoto: il bot resta in standby (il container gira ma non risponde) e la Mini App resta senza chiave."
    warn "  → Per aggiungerlo dopo, dalla cartella del repo: ./tools/rotate-secret.sh telegram_bot_token"
    warn "    (salva il token, deriva la chiave della Mini App e riavvia nb1777-bot e gateway)."
  fi
fi

# cloudflared_token — solo con l'ingresso Cloudflare (12/10/2026). Il compose lo dichiara
# come secret-file (compose.ingress.cloudflared.yaml): prima questa via non lo chiedeva e
# non lo creava, e il primo `up` moriva su «bind source path does not exist» — la stessa
# classe di archive_desc_secret. L'ingresso si legge dal .env e non dalla variabile: su un
# re-run il blocco delle domande è saltato. Guardia `-s`: un token già salvato non si
# richiede; uno vuoto sì, così rilanciare ./setup.sh è il modo di aggiungerlo dopo.
INGRESSO_SCELTO="$(sed -n 's/^INGRESS_PROFILE=//p' .env 2>/dev/null | tail -1)"
if [ "$INGRESSO_SCELTO" = "ingress.cloudflared" ] && [ ! -s secrets/cloudflared_token.txt ]; then
  ask_secret CF_TOKEN "Token del Cloudflare Tunnel (one.dash.cloudflare.com → Networks → Tunnels; non viene mostrato, vuoto per dopo)"
  # printf è un builtin: il token non passa dall'argv di nessun processo.
  ( umask 077 && printf '%s' "$CF_TOKEN" > secrets/cloudflared_token.txt )
  chmod 600 secrets/cloudflared_token.txt
  if [ -n "$CF_TOKEN" ]; then
    ok "cloudflared_token.txt salvato"
  else
    # Il file esiste VUOTO di proposito: così il resto dello stack parte, e manca solo
    # il tunnel (cloudflared si riavvia finché il token non c'è). Senza file non
    # partirebbe niente.
    warn "Token del tunnel vuoto: lo stack parte, ma il tunnel NO — da Internet il sito non risponde."
    warn "  → Per aggiungerlo: rilancia ./setup.sh (lo richiede, il resto resta com'è),"
    warn "    oppure scrivilo in secrets/cloudflared_token.txt (permessi 600) e ricrea cloudflared"
    warn "    (il comando esatto è in fondo, fra i prossimi passi)."
  fi
fi

# telegram_webapp_secret — la chiave DERIVATA che il gateway monta al posto del
# token (#61/#194): HMAC_SHA256("WebAppData", token), a senso unico. Trovato dal
# presidio delle tre vie (23/08): il compose la dichiara con `file:` ma questa
# via non la creava MAI → su una vergine il compose muore come per
# archive_desc_secret. Si RIGENERA sempre dal file token (non `-s`-guardato):
# se il token cambia, la derivata deve seguirlo — e con token vuoto il file
# esiste vuoto, che è ciò che serve al compose per partire (forma di engine.py).
python3 - <<'PYW'
import hmac, hashlib
t = open('secrets/telegram_bot_token.txt').read().strip()
open('secrets/telegram_webapp_secret.txt', 'w').write(
    hmac.new(b'WebAppData', t.encode(), hashlib.sha256).hexdigest() if t else '')
PYW
chmod 600 secrets/telegram_webapp_secret.txt
ok "telegram_webapp_secret.txt derivato dal token (vuoto se token assente)"

# ───── 4. Immagini + start ─────
# 🔴 `|| true` + controllo esplicito (71d540e6, review della #165): con `set -e`
#   (r.13) un `.env` privo della riga `INGRESS_PROFILE=` faceva MORIRE lo script
#   proprio qui, senza dire perché — e la morte muta è peggio in esecuzione
#   automatica, dove non c'è nessuno che legga il punto in cui si è fermato.
#   *La stessa forma curata in `restore.sh` con la #163: un `grep` nudo dentro una
#   sostituzione di comando è un ramo di uscita che nessuno ha scritto apposta.*
INGRESS_PROFILE="$(grep ^INGRESS_PROFILE= .env 2>/dev/null | cut -d= -f2)" || true
[ -n "$INGRESS_PROFILE" ] || die ".env non contiene INGRESS_PROFILE= — rilancia ./setup.sh (o aggiungi la riga a mano: INGRESS_PROFILE=ingress.tailscale|ingress.caddy|ingress.cloudflared)"
COMPOSE_FILES=("-f" "compose.yaml" "-f" "compose.${INGRESS_PROFILE}.yaml")
# In dev l'overlay di build ri-aggiunge i build context (compose.yaml è pull-only)
[ "$DEV_BUILD" = "1" ] && COMPOSE_FILES=("-f" "compose.yaml" "-f" "compose.build.yaml" "-f" "compose.${INGRESS_PROFILE}.yaml")

# ── Le feature dichiarate partono al PRIMO giro (29/09/2026) ──────────────────────────
# `backup` è acceso di default, ma vive in un overlay (compose.ops.backup.yaml, profilo
# ops.backup): senza passarlo qui, setup.sh dichiarava il backup e NON avviava il
# container, che partiva solo al primo `vps1777 update` (la CLI legge le feature).
# deploy.sh ed engine.py lo passavano già. Stessa fonte, stesso default e stessa
# semantica della CLI (enabled_features in tools/vps1777.py): il default vale solo a
# CHIAVE ASSENTE, un valore esplicito, anche vuoto, vince; gli spazi si tolgono.
# Un commento in coda alla riga (« # …») si toglie, come fa `env_read` della CLI: l'esempio
# dei documenti lo portava, e qui «autoupdate#ildefault…» non combaciava con niente, quindi
# il timer dell'auto-update non veniva acceso (rilettura dei documenti, 01/12/2026).
# (Una riga sola di proposito: test_tre_installer_stessa_lista_unit sostituisce
# le assegnazioni FEATURES= per provare il calcolo con valori imposti.)
FEATURES="$({ grep -q '^VPS1777_FEATURES=' .env 2>/dev/null && sed -n 's/^VPS1777_FEATURES=//p' .env | tail -1 | sed 's/[[:blank:]]#.*$//' | tr -d '[:blank:]'; } || printf 'backup,autoupdate')"
# feature → overlay e profilo: la stessa mappa di deploy.sh e di OPS_COMPOSE_FEATURES
# (tools/vps1777.py).
OPS_PROFILI=()
case ",$FEATURES," in *,backup,*)     COMPOSE_FILES+=("-f" "compose.ops.backup.yaml");     OPS_PROFILI+=("--profile" "ops.backup");;     esac
case ",$FEATURES," in *,portainer,*)  COMPOSE_FILES+=("-f" "compose.ops.portainer.yaml");  OPS_PROFILI+=("--profile" "ops.portainer");;  esac
# watchtower: TOLTA nella 0.67.0 (immagine archiviata a monte). Una riga vecchia del .env
# la può ancora dichiarare: si DICE e si ignora, come fa la CLI (FEATURE_RIMOSSE).
case ",$FEATURES," in *,watchtower,*)
  warn "VPS1777_FEATURES contiene watchtower: feature RIMOSSA nella 0.67.0 (immagine archiviata a monte). La ignoro. Toglila dal .env; l'aggiornamento automatico sicuro è la feature autoupdate (timer vps1777-auto-update). Se un container vps1777-watchtower è ancora su: docker rm -f vps1777-watchtower";;
esac
# caddy-dns01 (01/10/2026): overlay SENZA profilo proprio — ridefinisce il servizio `caddy`,
# che vive nel profilo dell'ingresso. Ha senso solo con ingress.caddy: con un altro ingresso
# si AVVISA e si prosegue senza (la CLI invece rifiuta: lì lo stack esiste già, qui sta
# nascendo). Senza il token Caddy non parte, quindi lo si dice qui e non si monta l'overlay:
# meglio un Caddy in HTTP-01 che uno stack che non si avvia.
case ",$FEATURES," in *,caddy-dns01,*)
  if [ "$INGRESS_PROFILE" != "ingress.caddy" ]; then
    warn "VPS1777_FEATURES contiene caddy-dns01, che vale solo con INGRESS_PROFILE=ingress.caddy (qui: $INGRESS_PROFILE): la ignoro. Toglila dal .env — vps1777 update la RIFIUTA finché c'è."
  elif [ "$DEV_BUILD" = "1" ]; then
    warn "caddy-dns01 non si costruisce in build locale (compose.build.yaml non la conosce: definirvi \`caddy\` lo ridefinirebbe anche a feature spenta). Caddy parte in HTTP-01."
  elif [ ! -s secrets/cf_api_token.txt ]; then
    warn "caddy-dns01 dichiarata ma secrets/cf_api_token.txt manca o è vuoto: Caddy parte in HTTP-01. Metti il token (docs/SECRETS.md) e rilancia ./setup.sh."
  else
    COMPOSE_FILES+=("-f" "compose.ops.caddy-dns01.yaml")
  fi;;
esac

# ── L'URL CHE CHI INSTALLA HA IN MANO ADESSO ──────────────────────────────────────────
# Nelle righe finali c'era il letterale `<PUBLIC_BASE>`, tre volte: un segnaposto che
# chiede a chi ha appena installato di sostituirlo da sé, nell'unico momento in cui il
# valore vero ce l'abbiamo noi. Si legge da `.env` e NON dalla variabile: su un re-run
# il blocco che assegna `PUBLIC_BASE` è saltato («.env esiste già»), e con `set -u`
# quella variabile lì non esiste nemmeno.
# 🛡️ Se l'URL non c'è — ingress Tailscale, il Funnel non l'ha ancora emesso — resta il
#   segnaposto: un `<PUBLIC_BASE>` dichiarato è onesto, un URL inventato no.
PUB="$(sed -n 's/^PUBLIC_BASE=//p' .env 2>/dev/null | tail -1)"
URL_MOSTRATO="${PUB:-<PUBLIC_BASE>}"
URL_COLLAUDO="${PUB:-https://<il-tuo-url-pubblico>}"

log ""
if [ "$DEV_BUILD" = "1" ]; then
  log "Pronto a buildare in locale (dev) e avviare:"
  log "  docker compose ${COMPOSE_FILES[*]} --profile $INGRESS_PROFILE ${OPS_PROFILI[*]} up -d --build"
else
  log "Pronto a pullare le immagini v$INSTALL_VERSION da ghcr e avviare (nessuna build):"
  log "  docker compose ${COMPOSE_FILES[*]} --profile $INGRESS_PROFILE ${OPS_PROFILI[*]} pull && ... up -d"
fi
log ""
if confirm "Procedo ora?"; then
  if [ "$DEV_BUILD" = "1" ]; then
    bash tools/permessi-servizi.sh . || die "permessi dei segreti per i servizi non messi (vedi sopra)"
    docker compose "${COMPOSE_FILES[@]}" --profile "$INGRESS_PROFILE" "${OPS_PROFILI[@]}" up -d --build
  else
    docker compose "${COMPOSE_FILES[@]}" --profile "$INGRESS_PROFILE" "${OPS_PROFILI[@]}" pull
    bash tools/permessi-servizi.sh . || die "permessi dei segreti per i servizi non messi (vedi sopra)"
    docker compose "${COMPOSE_FILES[@]}" --profile "$INGRESS_PROFILE" "${OPS_PROFILI[@]}" up -d
  fi
  echo
  ok "Stack avviato. Stato:"
  docker compose "${COMPOSE_FILES[@]}" ps
  echo
  # ── canale di aggiornamento: CLI + unit systemd (richiede sudo) ──
  if command -v sudo >/dev/null && [ -f tools/vps1777.py ]; then
    log "Installo il canale di aggiornamento (CLI vps1777 + timer)…"
    if sudo install -m755 tools/vps1777.py /usr/local/bin/vps1777 2>/dev/null; then
      # H43 — le unit sono templatizzate (@OPERATOR_USER@/@REPO@): vanno RESE prima
      # di install, altrimenti systemd non parsa `User=@OPERATOR_USER@` (fresh
      # install rotto). Qui l'operatore è chi lancia setup.sh; il repo è SCRIPT_DIR.
      #
      # 🔴 H55 — «chi lancia» NON è una policy: è un'assunzione, e qui decide il
      #   privilegio permanente di quattro unit. Lanciando `sudo bash setup.sh`,
      #   `id -un` dà **root** e le unit nascono con `User=root`: l'updater
      #   automatico girerebbe coi privilegi pieni della macchina, a ogni avvio.
      #   ⚠️ E `git log -S "User=root" -- systemd/` è VUOTO: nel repo c'è solo il
      #   segnaposto, il valore nasce QUI. Cercarlo nei file non poteva trovarlo.
      # ⭐ La policy giusta esiste già nel repo, in un installer su tre:
      #   `installer/engine.py:30` → `OPERATOR_USER = "vps1777"`, costante. Non è una
      #   decisione nuova: è quella, applicata dove mancava.
      # 🛡️ L'escape non è inventato: `deploy.sh:218` usa già l'env `OPERATOR_USER`.
      OP_USER="${OPERATOR_USER:-$(id -un)}"
      if [ "$OP_USER" = "root" ]; then
        cat >&2 <<'H55'

🔴 le unit systemd verrebbero installate con User=root.

   L'operatore di vps1777 NON è chi lancia l'installer: è un utente
   dedicato e non privilegiato (installer/engine.py lo fissa a «vps1777»).
   Renderizzare le unit come root darebbe all'updater automatico i
   privilegi pieni della macchina, a ogni avvio, per sempre.

   Dimmi chi è l'operatore e riprovo:
       OPERATOR_USER=vps1777 <il comando che hai lanciato>

   Oppure lancia l'installer come quell'utente, senza sudo.

H55
        exit 1
      fi
      # @OPERATOR_HOME@ va RESO come gli altri due segnaposto: qui mancava, e le
      # unit di update (ReadWritePaths=@OPERATOR_HOME@) arrivavano a systemd col
      # letterale — che non è un path, quindi la unit NON PARTE (engine.py lo
      # documenta da prima che setup.sh se ne accorgesse: stessa classe di H43,
      # la cura in due copie su tre). La home si chiede a getent, non si assume.
      OP_HOME="$(getent passwd "$OP_USER" | cut -d: -f6)"
      OP_HOME="${OP_HOME:-$HOME}"
      for u in systemd/vps1777-*; do
        case "$u" in *.service|*.timer|*.path)
          # Niente `|| true` muto: una unit che non si installa è un canale di
          # update che non esisterà, e chi installa deve saperlo subito.
          sed -e "s|@OPERATOR_USER@|$OP_USER|g" -e "s|@OPERATOR_HOME@|$OP_HOME|g" \
              -e "s|@REPO@|$SCRIPT_DIR|g" "$u" \
            | sudo install -m644 /dev/stdin "/etc/systemd/system/$(basename "$u")" 2>/dev/null \
            || warn "unit $(basename "$u") NON installata (sudo install fallito): il canale update sarà monco";;
        esac
      done
      sudo systemctl daemon-reload 2>/dev/null || true
      # Le unit di base vanno ABILITATE tutte: il ciclo sopra le installa (glob su
      # *.timer/*.path), ma un timer installato e non abilitato non gira — e non
      # lo dice a nessuno. `vps1777-secrets-check.timer` mancava qui: il fix #13
      # (6c764bc) allineò deploy.sh e installer/engine.py e saltò questo path,
      # quindi chi installava con setup.sh restava senza il controllo delle
      # scadenze dei secret, in silenzio. Stessa classe di H43.
      # RECIDIVA: vps1777-auto-update.timer rifece lo stesso percorso — aggiunto
      # a deploy.sh (710) ed engine.py (590), saltato qui. Da qui in poi setup.sh
      # legge la STESSA fonte di verità degli altri due installer: lo stato
      # dichiarato VPS1777_FEATURES, con lo stesso default (deploy.sh:632).
      ENABLE_UNITS="vps1777-check-update.timer vps1777-update.path vps1777-secrets-check.timer vps1777-ingest.path"
      # Stessa semantica di enabled_features (tools/vps1777.py): il default vale
      # solo a CHIAVE ASSENTE — un valore esplicito, anche vuoto, vince (così si
      # può spegnere tutto). E gli spazi si tolgono: la CLI fa strip di ogni voce,
      # il case qui sotto no — "backup, autoupdate" divergeva tra le due letture.
      # FEATURES è letto più su, al passo 4, prima dell'avvio dello stack (29/09): le
      # feature servono già lì, perché ognuna vive in un overlay compose.
      AUTOUPD_MSG=""
      case ",$FEATURES," in *,autoupdate,*)
        ENABLE_UNITS="$ENABLE_UNITS vps1777-auto-update.timer"
        AUTOUPD_MSG=" + auto-update sicuro (giornaliero, quarantena 48h)";;
      esac
      # ── Backup dichiarato ma MAI armato: il buco che questa via aveva ────────
      # `backup` è nel default di FEATURES (riga sopra), quindi è ACCESO a meno
      # che tu non lo spenga. Ma il backup cifra con age, e senza un recipient in
      # `tools/age-recipients.txt` non può cifrare niente. deploy.sh e engine.py
      # il recipient lo armano (o almeno lo dicono); questa via non lo nominava
      # nemmeno: si finiva l'installazione con «backup=ON» e nessuna chiave, cioè
      # con la protezione più importante dichiarata e assente. Un backup che non
      # c'è si scopre il giorno in cui serve — e quel giorno non si rimedia.
      # NON genero la chiave al posto tuo di proposito: la chiave PRIVATA deve
      # stare sul TUO PC e mai sulla macchina che stiamo installando. Qui si
      # smette soltanto di tacere. (Presidiato da security/confronta-installer.py,
      # asse «backup armato»: se una delle tre vie smette di nominarlo, la CI cade.)
      case ",$FEATURES," in *,backup,*)
        if grep -q '^age1' tools/age-recipients.txt 2>/dev/null; then
          ok "Backup: recipient age presente (tools/age-recipients.txt)"
        else
          warn "Backup DICHIARATO ma NON ARMATO: manca un recipient age in tools/age-recipients.txt"
          warn "  → i backup non potranno essere cifrati finché non lo imposti. Genera la chiave"
          warn "    sul TUO PC con 'age-keygen -o age-key.txt' (da age 1.4: con -pq=false), poi copia qui la sola riga"
          warn "    pubblica: printf '%s\\n' age1... > tools/age-recipients.txt  (vedi docs/BACKUP-RESTORE.md)"
        fi;;
      esac
      # SC2086 disabilitata di proposito: $ENABLE_UNITS è una LISTA di nomi di unit
      # separati da spazi, e la divisione in parole è ciò che serve. Virgolettarla la
      # passerebbe a systemctl come un unico nome inesistente.
      # shellcheck disable=SC2086
      if sudo systemctl enable --now $ENABLE_UNITS 2>/dev/null; then
        ok "Canale update attivo: \`vps1777 update\` + pulsante admin + check giornaliero + scadenze secret (giornaliero)$AUTOUPD_MSG"
      else
        # PRIMA: `cmd && ok "…" || warn "…"`. Sembra un if-then-else e non lo è: se
        # fosse `ok` a fallire, partirebbe ANCHE il ramo d'errore, e l'installer
        # direbbe insieme «attivo» e «non abilitate». Qui `ok` è un echo e non
        # fallisce mai — ma la forma è la trappola, non l'occorrenza.
        warn "Unit systemd non abilitate (systemd assente?) — la CLI è comunque installata"
      fi
      # TERZA RECIDIVA della classe documentata qui sopra: l'hardening host
      # (unattended-upgrades + fail2ban) era in deploy.sh (457) e in engine.py
      # (284) ma non qui — e SECURITY.md/README lo promettono «automatico
      # all'install» senza distinguere il percorso. Chi installava con setup.sh
      # restava senza anti-brute-force SSH credendo di averlo per iscritto.
      # Stesso perimetro degli altri due installer: sshd_config NON si tocca
      # (la disabilitazione delle password è un passo manuale, vedi OPS.md).
      # 🔴 QUARTA DIVERGENZA della stessa classe, misurata il 03/08 (71d540e6): le tre
      # copie installano e abilitano gli stessi due pacchetti, ma SOLO engine.py:309
      # scrive /etc/apt/apt.conf.d/20auto-upgrades. Senza quel file la PERIODICITÀ
      # dipende dal default della distribuzione — su Ubuntu il pacchetto lo porta con
      # sé, su Debian nasce da `dpkg-reconfigure -plow unattended-upgrades` che qui
      # nessuno lancia. ⇒ due host su tre potevano avere unattended-upgrades ATTIVO
      # e mai eseguito, cioè il caso peggiore: il servizio c'è, il presidio no.
      # ⭐ Non dipendiamo dal default di una distribuzione che non controlliamo: la
      # scrittura è idempotente e dice a voce quello che prima era un'assunzione.
      # Il re-run non butta via la config dell'admin: 20auto-upgrades e jail.local
      # sono nostri alla PRIMA scrittura, poi diventano terreno dell'admin (le sue
      # jail, le sue cadenze). Si riscrive solo ciò che è assente o ancora nostro;
      # un contenuto diverso resta al suo posto e viene detto. (Stessa guardia in
      # deploy.sh e installer/engine.py: tre copie, una regola.)
      scrivi_config_sudo() { # $1=path · $2=contenuto voluto (confronto senza newline finale)
        if [ ! -f "$1" ] || [ "$(cat "$1" 2>/dev/null)" = "$2" ]; then
          printf '%s\n' "$2" | sudo tee "$1" >/dev/null 2>&1 \
            || warn "non sono riuscito a scrivere $1 (disco pieno? sudo?): quella parte dell'hardening NON è applicata"
        else
          warn "$1 esiste con contenuto diverso (config dell'admin?): NON lo tocco"
        fi
      }
      if sudo apt-get install -y -q unattended-upgrades fail2ban >/dev/null 2>&1; then
        scrivi_config_sudo /etc/apt/apt.conf.d/20auto-upgrades \
          "$(printf 'APT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";')"
        sudo systemctl enable --now unattended-upgrades >/dev/null 2>&1 || true
        # 🔴 QUINTA DELLA STESSA CLASSE, e questa volta MISURATA SU UNA MACCHINA VIVA
        #   (b82df434, 17/08): sulla VPS `fail2ban` era **morto da quattro settimane**,
        #   un secondo dopo il boot — `ERROR Failed during configuration: Have not found
        #   any log file for sshd jail`, status 255 — mentre `ss -ltn` mostrava ssh su
        #   `0.0.0.0:22`. ⇒ *ssh pubblico senza anti-brute-force, e l'installer aveva
        #   detto «Hardening host attivo».*
        # 🔑 La causa non è un guasto: su Debian 12 i log di sshd stanno SOLO nel journal,
        #   `/var/log/auth.log` non esiste, e la jail `sshd` di default cerca un file.
        #   Serve `backend = systemd`. **La configurazione non è mai stata adatta alla
        #   distribuzione che installiamo** — non è invecchiata, nasceva così.
        # ⭐ E il difetto che l'ha reso invisibile è la riga qui sotto, non il pacchetto:
        #   `enable --now` esce 0 anche se il servizio muore un istante dopo, e `|| true`
        #   copriva pure quello. *Un comando che ATTIVA non è una prova che sia attivo:
        #   la prova è ri-leggere lo stato dell'oggetto.*
        scrivi_config_sudo /etc/fail2ban/jail.local \
          "$(printf '[sshd]\nenabled = true\nbackend = systemd')"
        sudo systemctl enable --now fail2ban >/dev/null 2>&1 || true
        if sudo systemctl is-active --quiet fail2ban 2>/dev/null; then
          ok "Hardening host attivo: unattended-upgrades + fail2ban (jail sshd su journal)"
        else
          warn "fail2ban NON è attivo (installato ma non in esecuzione): ssh resta senza
       anti-brute-force. Guarda perché con:  journalctl -u fail2ban -n 20
       e NON fidarti di 'systemctl enable --now', che esce 0 anche se muore dopo."
        fi
      else
        warn "Hardening host non applicato (apt-get non riuscito) — a mano: sudo apt-get install -y unattended-upgrades fail2ban"
      fi
    else
      warn "Installazione CLI saltata (sudo negato) — installala dopo con: sudo install -m755 tools/vps1777.py /usr/local/bin/vps1777"
    fi
  fi
  echo
  AVVIATO=1
  log "Prossimi step:"
  log "  - Apri il pannello admin: $URL_MOSTRATO/admin/login"
  log "  - Carica il profilo NotebookLM: $URL_MOSTRATO/admin/nlm"
  log "  - Aggiungi connector a claude.ai con URL: $URL_MOSTRATO/<SECRET>/<service>/mcp"
  log "  - Aggiornamenti: \`vps1777 update\` o tab Update del pannello (vedi docs/UPDATE.md)"
else
  AVVIATO=0
  log "OK, avvialo a mano quando vuoi:"
  if [ "$DEV_BUILD" = "1" ]; then
    log "  docker compose ${COMPOSE_FILES[*]} --profile $INGRESS_PROFILE ${OPS_PROFILI[*]} up -d --build"
  else
    log "  docker compose ${COMPOSE_FILES[*]} --profile $INGRESS_PROFILE ${OPS_PROFILI[*]} pull && docker compose ${COMPOSE_FILES[*]} --profile $INGRESS_PROFILE ${OPS_PROFILI[*]} up -d"
  fi
fi

# ───── L'INGRESSO: QUELLO CHE QUESTA VIA NON FA, DETTO CON I COMANDI ESATTI ─────
# (12/10/2026) setup.sh non installa Tailscale e non accende il Funnel (lo fanno solo
# l'installer grafico e deploy.sh), e con Cloudflare può essere partito senza token:
# in entrambi i casi da Internet non risponde niente, e prima nessuna riga lo diceva.
# I comandi sono quelli di installer/engine.py, e il Funnel si accende in UN comando:
# `tailscale serve --https=443 …` seguito da `tailscale funnel 443` fa leggere «443»
# come destinazione, sovrascrive il mapping e il Funnel risponde 502.
# Dopo aver cambiato PUBLIC_BASE si ricreano TUTTI i servizi che lo leggono
# (compose.yaml: gateway, nb1777-mcp, nb1777-bot), non il solo gateway: il bot terrebbe
# l'URL vecchio della Mini App.
COMPOSE_STACK="docker compose ${COMPOSE_FILES[*]} --profile $INGRESS_PROFILE${OPS_PROFILI[*]:+ ${OPS_PROFILI[*]}}"
case "$INGRESS_PROFILE" in
  ingress.tailscale)
    case "$PUB" in https://*) ;; *)
      echo
      warn "Tailscale: setup.sh NON installa Tailscale e NON accende il Funnel. Finché non lo fai,"
      warn "  il pannello risponde solo su 127.0.0.1:8080 di questa macchina."
      log "  Prepara l'account (docs/INGRESS.md §1: MagicDNS, HTTPS Certificates, nodeAttr funnel"
      log "  nell'ACL), poi su questa macchina:"
      log "    sudo bash tools/tailscale-installa.sh     # dal repository firmato, con la chiave fissata"
      log "    sudo tailscale up --hostname=vps1777 --accept-dns=false"
      log "    sudo tailscale serve reset && sudo tailscale funnel --bg --https=443 http://127.0.0.1:8080"
      log "    tailscale status --json | python3 -c 'import sys,json;print(json.load(sys.stdin)[\"Self\"][\"DNSName\"].rstrip(\".\"))'"
      log "  Scrivi l'URL ottenuto nel .env (PUBLIC_BASE=https://<nome>.<tailnet>.ts.net), poi"
      log "  ricrea i servizi che lo leggono:"
      log "    $COMPOSE_STACK up -d gateway nb1777-mcp nb1777-bot"
      log "  (Il Funnel si accende in UN comando: serve e funnel separati fanno rispondere 502.)"
      ;;
    esac
    ;;
  ingress.cloudflared)
    if [ ! -s secrets/cloudflared_token.txt ]; then
      echo
      warn "Cloudflare: manca il token del tunnel, quindi il tunnel non parte. Per aggiungerlo:"
      log "    ./setup.sh     (lo richiede senza mostrarlo; il resto resta com'è)"
      log "  oppure scrivilo in secrets/cloudflared_token.txt con permessi 600, e poi:"
      log "    $COMPOSE_STACK up -d --force-recreate cloudflared"
    fi
    ;;
esac

# ───── ULTIMA RIGA: COME SI VERIFICA, DA FUORI ─────
# 🔑 IL PRESIDIO VA DOVE IL GESTO GIÀ AVVIENE (collaudo da fuori del 07/09/2026).
#   `tools/collaudo-da-fuori.sh` era sano e non l'aveva lanciato nessuno: viveva fuori
#   dal repo e nessun file lo nominava. Non serviva ricordarselo meglio — serviva un
#   posto da cui parte da sé. La fine di un'installazione è il SOLO istante in cui una
#   persona ha in mano l'URL e la voglia di sapere se ha funzionato: se la riga non è
#   qui, per lo sconosciuto quello strumento non esiste.
# ⚠️ «DA FUORI» è letterale, e non è pignoleria: da QUESTA macchina il gateway risponde
#   anche quando da Internet è giù (tunnel caduto, cert non emesso, porta non pubblicata)
#   — cioè proprio il caso che quello script è nato per prendere. Misurarlo da qui
#   dentro risponde a un'altra domanda, con la stessa faccia.
echo
if [ "$AVVIATO" = "1" ]; then
  log "Verifica DA FUORI — dal TUO PC, non da questa macchina:"
else
  log "Quando l'avrai avviato, verifica DA FUORI — dal TUO PC, non da questa macchina:"
fi
log "  ./tools/collaudo-da-fuori.sh $URL_COLLAUDO"
log "  Lo trovi in questo repo (clonalo sul tuo PC, o copiati quel file). Dice QUALE"
log "  passo è caduto — e «non ho potuto guardare» non ha lo stesso colore di «è giù»."
