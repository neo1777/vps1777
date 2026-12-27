#!/usr/bin/env bash
# deploy.sh — Deploy one-click di vps1777 su una VPS Linux fresh.
#
# Da lanciare sul TUO PC (Linux/Mac/WSL), NON sulla VPS.
#
# Cosa fa, tutto via SSH:
#   1. Chiede IP, user, password della VPS (o usa SSH key se password vuota)
#   2. Raccoglie la config (email admin, OWNER_ID, ingress, token, ecc.)
#   3. Prepara la VPS: installa Docker + Compose v2, crea utente operatore (vps1777)
#   4. Trasferisce questo repo sulla VPS (tar over SSH)
#   5. Genera .env + secrets sulla VPS (random + bcrypt)
#   6. Scarica le immagini firmate della release e avvia lo stack (`docker compose pull` + `up -d`);
#      la build sulla VPS c'è solo con DEV_BUILD=1 o se non esiste nessuna release
#   7. RIAVVIA la VPS e verifica che i container ripartano da soli al boot
#   8. Stampa gli URL finali + prossimi step
#
# Requisiti PC locale: bash, ssh, tar, curl, python3. Per auth password: sshpass.
#
# Uso:
#   ./deploy.sh                 # interattivo (chiede tutto)
#   ./deploy.sh 1.2.3.4         # IP pre-compilato
#   ./deploy.sh --apply [IP]    # applica la config salvata nel pannello /admin/setup, dopo averla mostrata
#   ./deploy.sh --apply --yes [IP]   # lo stesso, senza chiedere conferma

set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# ─────────────────────────────────────────── UI
if [ -t 1 ]; then
  C_R=$'\e[0m'; C_B=$'\e[1m'; C_D=$'\e[2m'
  C_OK=$'\e[32m'; C_W=$'\e[33m'; C_E=$'\e[31m'; C_I=$'\e[34m'
else
  C_R=''; C_B=''; C_D=''; C_OK=''; C_W=''; C_E=''; C_I=''
fi
log()  { printf '%s[*]%s %s\n' "$C_I"  "$C_R" "$*"; }
ok()   { printf '%s[✓]%s %s\n' "$C_OK" "$C_R" "$*"; }
warn() { printf '%s[!]%s %s\n' "$C_W"  "$C_R" "$*"; }
die()  { printf '%s[✗]%s %s\n' "$C_E"  "$C_R" "$*" >&2; exit 1; }
step() {
  printf '\n%s%s════════════════════════════════════════════════════════════%s\n' "$C_B" "$C_I" "$C_R"
  printf '%s%s %s%s\n' "$C_B" "$C_I" "$*" "$C_R"
  printf '%s%s════════════════════════════════════════════════════════════%s\n\n' "$C_B" "$C_I" "$C_R"
}
# NONINTERACTIVE=1 → niente prompt: ask/ask_secret usano il valore già presente
# nella variabile (es. esportata dall'installer web locale); confirm legge da
# variabili *_YES. Permette di pilotare deploy.sh da un frontend.
ask() {
  local var="$1" q="$2" def="${3:-}" resp
  # Se la variabile è già valorizzata (env), salta il prompt.
  if [ -n "${!var:-}" ]; then return; fi
  if [ "${NONINTERACTIVE:-0}" = "1" ]; then printf -v "$var" '%s' "$def"; return; fi
  if [ -n "$def" ]; then printf '%s%s%s [%s]: ' "$C_B" "$q" "$C_R" "$def" >&2
  else printf '%s%s%s: ' "$C_B" "$q" "$C_R" >&2; fi
  IFS= read -r resp || true
  [ -z "$resp" ] && resp="$def"
  printf -v "$var" '%s' "$resp"
}
ask_secret() {
  local var="$1" q="$2" resp
  if [ -n "${!var:-}" ]; then return; fi
  if [ "${NONINTERACTIVE:-0}" = "1" ]; then printf -v "$var" '%s' ""; return; fi
  printf '%s%s%s: ' "$C_B" "$q" "$C_R" >&2
  IFS= read -rs resp || true
  echo >&2
  printf -v "$var" '%s' "$resp"
}
confirm() {
  local q="$1" resp
  if [ "${NONINTERACTIVE:-0}" = "1" ]; then
    # In modalità non-interattiva: default "sì" (l'installer ha già deciso).
    return 0
  fi
  printf '%s%s%s [s/N]: ' "$C_B" "$q" "$C_R" >&2
  IFS= read -r resp || true
  case "$resp" in s|S|si|SI|y|Y|yes|YES) return 0 ;; *) return 1 ;; esac
}

# ─────────────────────────────────────────── policy password (H16)
# UNA policy sola per i tre ingressi (deploy.sh, setup.sh, tools/rotate-secret.sh):
# min 16 caratteri, almeno 3 classi, niente pattern comuni. Prima ognuno aveva la
# sua (12 qui, 12 in setup.sh, 16+3classi solo in rotate-secret.sh): la porta più
# debole decideva per tutte. Copia sincronizzata di tools/rotate-secret.sh —
# se cambi qui, cambia LÀ (e in setup.sh).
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

# Password admin generata QUI, sul PC (H16), non più sulla VPS: così il chiaro non
# torna mai indietro sullo stdout SSH. Viaggia solo in avanti, dentro lo STDIN del
# `bash -s` remoto (canale cifrato, mai argv), dove diventa un bcrypt.
# python3 se c'è (è già un requisito di fatto: lo usiamo per la release), /dev/urandom
# altrimenti. In entrambi i casi il risultato passa dal gate pw_weak_reason.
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

consegna_gateway_secret() {
  # $1 = il segreto, $2 = l'URL pubblico (può mancare). Imposta GW_SEGRETO_MOSTRATO (il
  # valore davanti a un terminale, altrimenti un rimando al file) e GW_SEGRETO_FILE.
  local base="${2:-<URL>}"
  if [ -t 1 ]; then
    # shellcheck disable=SC2034  # le legge deploy.sh; rotate-secret.sh no (funzione identica)
    GW_SEGRETO_MOSTRATO="$1" GW_SEGRETO_FILE=""
    warn "GATEWAY_SECRET: ${C_B}$1${C_R}"
    warn "  → connettori claude.ai: $base/$1/archive/mcp  e  $base/$1/nb1777/mcp"
    return 0
  fi
  local dir="${XDG_CONFIG_HOME:-$HOME/.config}/vps1777" f
  f="$dir/gateway-secret-$(date +%Y%m%d-%H%M%S).txt"
  ( umask 077 && mkdir -p "$dir" && printf 'gateway_secret: %s\nconnettore archive1777: %s/%s/archive/mcp\nconnettore nb1777: %s/%s/nb1777/mcp\n' "$1" "$base" "$1" "$base" "$1" > "$f" )
  # shellcheck disable=SC2034  # come sopra
  GW_SEGRETO_MOSTRATO="<nel file $f>" GW_SEGRETO_FILE="$f"
  warn "GATEWAY_SECRET: non lo stampo, l'output non va a un terminale."
  warn "  → segreto e URL dei connettori sono in $f (lo legge solo il tuo utente)."
}

gen_pwd_local() {
  local p="" i=0
  while [ "$i" -lt 20 ]; do
    i=$((i+1))
    if command -v python3 >/dev/null 2>&1; then
      p="$(python3 -c "import secrets,string;print(''.join(secrets.choice(string.ascii_letters+string.digits) for _ in range(24)))" 2>/dev/null || true)"
    else
      # `|| true`: head chiude la pipe e tr muore di SIGPIPE → con pipefail
      # l'assegnazione fallirebbe sotto `set -e`.
      p="$( { LC_ALL=C tr -dc 'A-Za-z0-9' < /dev/urandom | head -c 24; } 2>/dev/null || true )"
    fi
    if [ -n "$p" ] && pw_weak_reason "$p" >/dev/null; then printf '%s' "$p"; return 0; fi
  done
  die "generazione password fallita (né python3 né /dev/urandom utilizzabili)"
}

# ─────────────────────────────────────────── banner
cat <<'BANNER'

  ┌─────────────────────────────────────────────────────────────┐
  │                                                             │
  │   vps1777 — deploy one-click                                │
  │   Docker stack: gateway OAuth + MCP + bot, su VPS Linux     │
  │                                                             │
  └─────────────────────────────────────────────────────────────┘

BANNER

# ─────────────────────────────────────────── prerequisiti locali
command -v ssh >/dev/null || die "ssh non trovato"
command -v tar >/dev/null || die "tar non trovato"
command -v curl >/dev/null || die "curl non trovato (serve per chiedere a GitHub l'ultima release)"
command -v python3 >/dev/null || die "python3 non trovato (serve per leggere la risposta di GitHub e provare l'URL pubblico)"
for f in compose.yaml services/gateway/Dockerfile; do
  [ -f "$f" ] || die "File repo mancante: $f — lancia dalla dir di vps1777"
done

# Modalità: deploy completo (default) o --apply (applica config dal pannello)
APPLY_MODE=0
if [ "${1:-}" = "--apply" ]; then APPLY_MODE=1; shift; fi
# --apply --yes: applica senza chiedere «è quello che hai scritto tu?» (mostra lo stesso che cosa cambia)
APPLY_SENZA_DOMANDA=0
if [ "$APPLY_MODE" = 1 ] && [ "${1:-}" = "--yes" ]; then APPLY_SENZA_DOMANDA=1; shift; fi

# ═══════════════════════════════════════════ 1. CONNESSIONE VPS
step "1/8 — Connessione VPS"

VPS_IP="${1:-}"
[ -z "$VPS_IP" ] && ask VPS_IP "IP pubblico della VPS" ""
grep -qE '^[0-9]{1,3}(\.[0-9]{1,3}){3}$' <<<"$VPS_IP" || die "IP non valido: $VPS_IP"

ask VPS_USER "Utente SSH della VPS" "root"
ask_secret VPS_PASS "Password SSH (vuoto = usa la tua SSH key)"

# Wrapper SSH/SCP che usa password (sshpass) o key
SSH_OPTS=(-o StrictHostKeyChecking=accept-new -o ConnectTimeout=15 -o ServerAliveInterval=15)
if [ -n "$VPS_PASS" ]; then
  # -e e non -p: gli argomenti di un comando li legge ogni utente del PC (`ps`), l'ambiente solo chi lo lancia
  command -v sshpass >/dev/null || die "sshpass non installato (serve per auth password). Installa: apt install sshpass / brew install hudochenkov/sshpass/sshpass"
  SSH()  { SSHPASS="$VPS_PASS" sshpass -e ssh  "${SSH_OPTS[@]}" "$VPS_USER@$VPS_IP" "$@"; }
  SSHT() { SSHPASS="$VPS_PASS" sshpass -e ssh -t "${SSH_OPTS[@]}" "$VPS_USER@$VPS_IP" "$@"; }
  PIPE_IN() { SSHPASS="$VPS_PASS" sshpass -e ssh "${SSH_OPTS[@]}" "$VPS_USER@$VPS_IP" "$@"; }
else
  # SC2029 dice «questo espande sul client»: è VERO ed è il mestiere di questi
  # wrapper — ricevono un comando già costruito dal chiamante e lo passano.
  # Chi costruisce il comando decide cosa espandere di qua e cosa di là, e lo fa
  # con le virgolette (vedi SC2016 poco sotto). Spostare l'espansione qui
  # toglierebbe quella scelta a chi chiama.
  # shellcheck disable=SC2029
  SSH()  { ssh  "${SSH_OPTS[@]}" "$VPS_USER@$VPS_IP" "$@"; }
  SSHT() { ssh -t "${SSH_OPTS[@]}" "$VPS_USER@$VPS_IP" "$@"; }
  # shellcheck disable=SC2029
  PIPE_IN() { ssh "${SSH_OPTS[@]}" "$VPS_USER@$VPS_IP" "$@"; }
fi

# LA CHIAVE DELLA MACCHINA. Prima qui si toglieva la voce da known_hosts a OGNI corsa («VPS
# riformattata = nuova host key»): comodo, ma così una chiave cambiata per un altro motivo —
# qualcuno fra te e la macchina — passava senza una riga, proprio dove viaggia la password di
# root. Ora: alla prima connessione la chiave si accetta (accept-new) e ssh la ricorda; se è
# DIVERSA da quella ricordata ci si ferma e si chiede. Senza terminale (NONINTERACTIVE) la
# conferma è VPS1777_NUOVA_CHIAVE_HOST=1.
log "Test connessione..."
if ! ERR_SSH="$(SSH 'echo ok' 2>&1 >/dev/null)"; then
  if grep -qE 'REMOTE HOST IDENTIFICATION HAS CHANGED|Host key verification failed' <<<"$ERR_SSH"; then
    warn "La chiave SSH di $VPS_IP è DIVERSA da quella vista l'ultima volta."
    warn "  Se hai riformattato o reinstallato la macchina è normale."
    warn "  Se NON l'hai fatto, fermati: qualcuno potrebbe essersi messo in mezzo."
    if [ "${VPS1777_NUOVA_CHIAVE_HOST:-0}" = "1" ] \
       || { [ "${NONINTERACTIVE:-0}" != "1" ] && confirm "L'hai riformattata tu? Accetto la chiave nuova"; }; then
      ssh-keygen -f "$HOME/.ssh/known_hosts" -R "$VPS_IP" >/dev/null 2>&1 || true
      SSH 'echo ok' >/dev/null 2>&1 || die "Connessione fallita anche con la chiave nuova. Verifica IP/user/password."
    else
      die "Mi fermo: chiave della macchina cambiata e non confermata (per confermare senza terminale: VPS1777_NUOVA_CHIAVE_HOST=1)."
    fi
  else
    die "Connessione fallita. Verifica IP/user/password e che la VPS sia up."
  fi
fi
# H113 — Tailscale si installa dal repository apt FIRMATO del fornitore, con la chiave fissata
# (tools/tailscale-installa.sh), non più eseguendo da root lo script che il fornitore serve in
# quel momento. Lo strumento viaggia sullo stdin dalla copia di CHI LANCIA il deploy: così è
# quello di questa versione anche in `--apply` verso una macchina installata con una più vecchia.
# Con un utente non root lo strumento passa da sudo (lo script di prima il sudo se lo cercava
# da sé). Se fallisce NON è un avviso fra i tanti: senza Tailscale il Funnel non parte, e uno
# dei motivi è voluto (la chiave dei pacchetti non è più quella registrata).
ts_installa_dal_repository() {
  # shellcheck disable=SC2016  # $(id -u) deve valutarsi sulla VPS
  if SSH 'if [ "$(id -u)" = 0 ]; then bash -s; else sudo -n bash -s; fi' < "$SCRIPT_DIR/tools/tailscale-installa.sh"; then
    return 0
  fi
  warn "════════════════════════════════════════════════════════════════════════════"
  warn "TAILSCALE NON È STATO INSTALLATO (tools/tailscale-installa.sh, vedi le righe sopra)."
  warn "  Senza, il Funnel non parte: il pannello risponderà solo su 127.0.0.1:8080 della VPS."
  warn "  Se sopra c'è «NON è quella registrata»: il fornitore ha cambiato la chiave dei"
  warn "  pacchetti, e questo installatore si ferma apposta. Serve una versione aggiornata."
  warn "════════════════════════════════════════════════════════════════════════════"
  return 1
}
# SC2016 dice «negli apici singoli non espande»: è ESATTAMENTE lo scopo.
# `$PRETTY_NAME` e `$(uname -m)` devono valutarsi sulla VPS, non qui — se li
# espandessimo in locale leggeremmo il sistema operativo di CHI LANCIA il deploy.
# shellcheck disable=SC2016
OS_INFO=$(SSH '. /etc/os-release; echo "$PRETTY_NAME ($(uname -m))"' 2>/dev/null || echo "?")
ok "Connesso: $OS_INFO"

[ "$VPS_USER" = "root" ] || warn "User non-root: assicurati abbia sudo NOPASSWD, altrimenti alcuni step falliranno."

# ─────────────────────────────────────────── H15: la authkey è usa-e-getta
# La auth-key Tailscale è MONOUSO: dopo un `tailscale up` riuscito il nodo ha la
# sua identità nel tailnet e la key non serve più a nulla — resta solo a terra,
# in chiaro, in un .env che nessuno ruota. Qui la azzeriamo (il nodo NON si
# slogga: lo stato del login vive in /var/lib/tailscale, non in .env), mettiamo
# .env a 600 e rimuoviamo l'orfano secrets/ts_authkey.txt.
# Chiamare SOLO dopo un up confermato: se il login fallisce la key resta in .env
# e `./deploy.sh --apply` può ritentare.
ts_wipe_authkey() {
  local script
  # stessa ragione: lo script viaggia LETTERALE e si valuta là. Espanderlo qui
  # metterebbe i valori del PC dentro un comando che gira sulla macchina — ed è
  # anche il motivo per cui i segreti non passano dall'argv (H-deploy, v0.29.0).
  # shellcheck disable=SC2016
  script='cd ~/vps1777 || exit 1
if grep -q "^TS_AUTHKEY=" .env 2>/dev/null; then
  rest=$(grep -v "^TS_AUTHKEY=" .env || true)
  { [ -n "$rest" ] && printf "%s\n" "$rest"; printf "%s\n" "TS_AUTHKEY="; } > .env
fi
chmod 600 .env 2>/dev/null || true
if [ "$(stat -c %a .env 2>/dev/null)" != "600" ]; then echo "ENV_PERM_FALLITO"; exit 1; fi
rm -f secrets/ts_authkey.txt'
  if printf '%s\n' "$script" | SSH "sudo -u $OPERATOR_USER bash -s" >/dev/null 2>&1; then
    ok "TS_AUTHKEY azzerata in .env (key monouso, ormai consumata) · .env 600"
  else
    warn "wipe di TS_AUTHKEY non riuscito — controlla ~/vps1777/.env a mano"
  fi
}

# ─────────────────────────────────────────── la FORMA dei valori che entrano in uno script remoto
# Un valore digitato (o letto da pending.json, che lo scrive un servizio esposto) finisce nel
# TESTO di uno script eseguito sulla VPS: prima se ne controlla la forma, con un elenco chiuso
# di caratteri. Il confronto è `[[ =~ ]]` sull'INTERA stringa, non `echo | grep`: grep giudica
# riga per riga, e un valore con un a-capo dentro passava se UNA delle sue righe era in regola
# (H97). Vuoto è ammesso: campo non compilato.
RE_EMAIL='^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$'
RE_NUMERO='^[0-9]{1,20}$'
RE_NOME_HOST='^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$'
RE_DOMINIO='^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$'
RE_TS_KEY='^tskey-[A-Za-z0-9-]+$'
RE_TG_TOKEN='^[0-9]{5,}:[A-Za-z0-9_-]{30,}$'
RE_CF_TOKEN='^[A-Za-z0-9_=+/.-]+$'
RE_URL_HTTPS='^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[A-Za-z0-9._~/-]*)?$'
forma_valida() {   # <valore> <regex> → vero se vuoto o se l'intera stringa ha quella forma
  [ -z "$1" ] && return 0
  [[ "$1" =~ $2 ]]
}

# ─────────────────────────────────────────── `--apply`: ciò che si legge dalla VPS, e il riavvio
# Le funzioni qui sotto stanno FUORI dal ramo `--apply` perché le prove le fanno girare da
# sole, con una VPS finta (tools/tests/test_apply_riavvio_e_nome_del_nodo.py).
RE_FEATURES='^[a-z0-9,-]*$'

# <CHIAVE> → il valore di quella riga nel .env della VPS (l'ultima, senza commento in coda e
# senza spazi in testa e in coda), o vuoto. Gli spazi IN MEZZO restano: «mio nodo» non deve
# diventare «mionodo», un nome che nessuno ha scritto; così cade sulla forma, e chi usa il
# valore lo dice. Il valore finirà in un comando: chi lo usa ne controlla la FORMA.
env_remoto() {
  SSH "sudo -u $OPERATOR_USER sed -n 's/^$1=//p' $REMOTE_DIR/.env 2>/dev/null | tail -1" 2>/dev/null \
    | sed 's/[[:blank:]]#.*$//; s/^[[:blank:]]*//; s/[[:blank:]]*$//' | tr -d '\r'
}

# Il nome del nodo Tailscale. Fino al 13/12/2026 `--apply` usava `${TS_HOSTNAME:-vps1777}`, cioè
# l'ambiente del PC o il default, e NON il nome scritto nel .env della VPS dall'installazione:
# chi aveva installato con un altro nome e poi salvava una chiave dal pannello si ritrovava il
# nodo rinominato e l'indirizzo pubblico cambiato. Ora: l'ambiente del PC vince solo se è
# impostato; altrimenti vale il nome della VPS; `vps1777` solo se non c'è né l'uno né l'altro.
# Se i due nomi differiscono lo si dice PRIMA di rinominare. Lascia il risultato in TS_HOSTNAME.
apply_nome_del_nodo() {
  local dal_pc="${TS_HOSTNAME:-}" dalla_vps
  dalla_vps="$(env_remoto TS_HOSTNAME || true)"
  forma_valida "$dal_pc" "$RE_NOME_HOST" || die "TS_HOSTNAME non valido: solo lettere, cifre e trattini"
  forma_valida "$dalla_vps" "$RE_NOME_HOST" || die "TS_HOSTNAME nel .env della VPS non valido: solo lettere, cifre e trattini. Correggilo lì, poi rilancia --apply."
  APPLY_NOME_DA_SCRIVERE=""
  if [ -n "$dal_pc" ]; then
    if [ -n "$dalla_vps" ] && [ "$dal_pc" != "$dalla_vps" ]; then
      warn "Il nodo Tailscale passa da «$dalla_vps» (il nome nel .env della VPS) a «$dal_pc» (TS_HOSTNAME di questo PC): cambia anche l'indirizzo pubblico."
    fi
    if [ "$dal_pc" != "$dalla_vps" ]; then APPLY_NOME_DA_SCRIVERE="$dal_pc"; fi
    TS_HOSTNAME="$dal_pc"
  else
    TS_HOSTNAME="${dalla_vps:-vps1777}"
  fi
}

# Ciò che il pannello ha salvato si legge UNA volta sola, e da lì in poi si guarda questa copia: chi scrive
# quel file è il gateway, un servizio esposto, e fra la domanda e la scrittura potrebbe cambiarlo.
# Come si apre sulla VPS un file che può aver messo lì il gateway: mai attraverso un collegamento, mai una FIFO.
# È testo python che passa dentro doppi apici: niente doppi apici, dollari o apici inversi.
pending_apri() {
  cat <<'PY'
import json, os, stat, sys
def leggi(p):
    f = os.fdopen(os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb')
    assert stat.S_ISREG(os.fstat(f.fileno()).st_mode), 'non e un file'
    d = f.read(1048577)
    assert len(d) <= 1048576, 'troppo grande'
    return d.decode()
pass
PY
}
apply_leggi_il_pannello() {
  # la cartella la scrive anche il gateway: niente collegamenti, niente FIFO (che appenderebbe la lettura), un tetto.
  # Da utente SSH e non da operatore: il gateway lo scrive 0600, e l'operatore può non avere il suo uid (H102)
  PANNELLO_JSON="$(SSH "python3 -c \"$(pending_apri); sys.stdout.write(leggi('$PENDING'))\"")" || die "non riesco a leggere $PENDING"
  printf '%s' "$PANNELLO_JSON" | python3 -c 'import json, sys; assert isinstance(json.load(sys.stdin), dict)' 2>/dev/null \
    || die "$PENDING non è leggibile: riapri il pannello /admin/setup, salva di nuovo, poi rilancia --apply."
}
dal_pannello() {   # <campo> → il valore com'è, vuoto se manca
  printf '%s' "$PANNELLO_JSON" | python3 -c '
import json, sys
v = json.load(sys.stdin).get(sys.argv[1])
print(v if isinstance(v, (str, int)) and not isinstance(v, bool) else "", end="")' "$1"
}

# Che cosa sta per cambiare, e la domanda a chi ha compilato il modulo: è l'unico che sa che cosa ha scritto. Il
# pannello sta nel gateway, e un gateway compromesso potrebbe mettere un bot e un proprietario suoi (26/12/2026).
# I valori hanno già passato `forma_valida`: niente caratteri che possano cambiare ciò che il terminale mostra.
# Di un segreto si mostra solo ciò che non lo è: del token, il numero del bot; della chiave, che c'è.
_apply_riga() {   # <che cosa> <adesso> <dal pannello>
  [ -n "$3" ] || return 0
  if [ "$2" = "$3" ]; then printf '    %-24s %s (resta)\n' "$1" "$3"
  else printf '    %-24s %s → %s\n' "$1" "${2:-(vuoto)}" "$3"; fi
}
apply_mostra_e_chiedi() {
  local bot_ora risposta=""
  bot_ora="$(SSH "cut -d: -f1 '$REMOTE_DIR/secrets/telegram_bot_token.txt' 2>/dev/null | head -c 24" | tr -cd '0-9' || true)"
  log "Dal pannello arriva questo:"
  _apply_riga "proprietario Telegram" "$(env_remoto TELEGRAM_OWNER_ID | tr -cd '0-9' || true)" "$TG_OWNER"
  _apply_riga "bot (il suo numero)" "$bot_ora" "${TG_TOKEN%%:*}"
  _apply_riga "indirizzo pubblico" "$(env_remoto PUBLIC_BASE | tr -cd '[:graph:]' || true)" "$PUB"
  [ -z "$TS_KEY" ] || printf '    %-24s %s\n' "chiave Tailscale" "una nuova"
  [ "${APPLY_SENZA_DOMANDA:-0}" = 1 ] && return 0
  [ -t 0 ] || die "nessun terminale a cui chiedere se è quello che hai scritto tu: niente è stato applicato. Se ne sei sicuro: ./deploy.sh --apply --yes"
  read -r -p "  È quello che hai scritto tu nel pannello? [s/N] " risposta || true
  case "$risposta" in s|S|si|SI|sì|Sì|y|Y|yes) ;; *) die "Non applicato, e niente è cambiato. Se non l'hai scritto tu, cambia la password del pannello e guarda /admin/audit." ;; esac
}

# Il nome che ha vinto dal PC va nel .env della VPS, ma solo quando il nodo l'ha preso davvero
# (dopo un `tailscale up` riuscito): senza, un `--apply` successivo da un PC che non ha la
# variabile riporterebbe il nodo al nome vecchio, in silenzio. Il nome ha già passato
# RE_NOME_HOST (solo lettere, cifre e trattini), quindi fra apici singoli è sicuro.
apply_ricorda_il_nome() {
  [ -n "${APPLY_NOME_DA_SCRIVERE:-}" ] || return 0
  printf '%s\n' "$SET_KV_REMOTO" "set_kv TS_HOSTNAME '$APPLY_NOME_DA_SCRIVERE'" \
    | SSH "sudo -u $OPERATOR_USER bash -s" \
    || warn "non sono riuscito a scrivere TS_HOSTNAME=$APPLY_NOME_DA_SCRIVERE nel .env della VPS: al prossimo --apply imposta di nuovo TS_HOSTNAME su questo PC, o scrivilo lì."
}

# COME riavviare, deciso PRIMA di scrivere qualunque cosa. Lascia APPLY_RIAVVIO=up|ripiego.
#   · La CLI sulla VPS ha `vps1777 up`: si usa quello. Riavvia con gli overlay delle feature
#     dichiarate, per la stessa strada di update e rollback: `--apply` non ha una copia sua
#     della regola «quali overlay per quali feature» (ce ne sono già quattro, tenute uguali da
#     tools/tests/test_overlay_stessi_in_quattro_posti.py). Resta qui sotto, nella guardia del
#     ripiego, il solo ELENCO delle feature che hanno un overlay: la stessa prova lo confronta.
#   · Non ce l'ha (una VPS installata con una versione di prima): il comando di prima, che
#     compone «compose.yaml + ingresso» e basta, è innocuo SOLO se l'installazione non dichiara
#     overlay opzionali. Se ne dichiara ci si FERMA: lascerebbe fuori dal modello il contenitore
#     dei backup, e con caddy-dns01 ricreerebbe Caddy senza la sua configurazione. Un messaggio
#     che lo annuncia non lo renderebbe meno rotto.
# Che `up` ci sia si capisce dall'aiuto della CLI, un segnale che vuol dire solo quello. MAI dal
# codice d'uscita di `up`: un `up` che c'è e fallisce non deve far scattare il ripiego, che
# nasconderebbe il guasto vero rilanciando senza overlay.
# E nell'aiuto si chiedono DUE cose insieme, che solo un sottocomando vero produce: «up»
# nell'elenco fra graffe della riga d'uso ({…,up,…}), e la sua riga nell'elenco dei comandi.
# La seconda da sola non basta: argparse manda a capo le descrizioni lunghe, e una riga di
# continuazione può cominciare con «up» («… docker compose» / «up -d …»); su una CLI vecchia quel
# falso sì manderebbe `vps1777 up` a chi non lo conosce, dopo aver già scritto la configurazione.
apply_come_riavviare() {
  local aiuto features perche
  # Dalla cartella del repo, come ogni altra chiamata alla CLI: con un operatore che non si
  # chiama `vps1777` la CLI il repo lo trova solo lì, e fuori l'aiuto torna vuoto.
  aiuto="$(SSH "sudo -u $OPERATOR_USER bash -lc 'cd ~/vps1777 && vps1777 help 2>/dev/null'" 2>/dev/null || true)"
  if grep -qE '[{,]up[,}]' <<<"$aiuto" \
     && grep -qE '^[[:space:]]+up([[:space:]]|$)' <<<"$aiuto"; then
    APPLY_RIAVVIO=up
    return 0
  fi
  # Un aiuto del tutto vuoto non dice «la CLI è vecchia»: la CLI può non esserci, o è la
  # connessione a non aver risposto. Ci si comporta allo stesso modo, ma si dice la cosa vera.
  if [ -n "$aiuto" ]; then
    perche="La CLI sulla VPS è più vecchia di questo deploy.sh (non ha \`vps1777 up\`)"
  else
    perche="Non sono riuscito a leggere l'aiuto della CLI sulla VPS (la CLI non c'è, o la connessione non ha risposto)"
  fi
  # la riga assente vale i default della CLI, che comprendono backup; la riga presente e vuota
  # vale «nessuna feature», come la legge la CLI (`enabled_features`). Gli spazi fra le voci si
  # tolgono come fa la CLI.
  if SSH "sudo -u $OPERATOR_USER grep -q '^VPS1777_FEATURES=' $REMOTE_DIR/.env" 2>/dev/null; then
    features="$(env_remoto VPS1777_FEATURES | tr -d '[:blank:]' || true)"
  else
    features="backup,autoupdate"
  fi
  [[ "$features" =~ $RE_FEATURES ]] || die "VPS1777_FEATURES nel .env della VPS non valido: solo lettere minuscole, cifre, trattini e virgole. Correggilo lì, poi rilancia --apply."
  case ",$features," in
    *,backup,*|*,portainer,*|*,caddy-dns01,*)
      die "$perche e l'installazione dichiara overlay opzionali (VPS1777_FEATURES=$features). Riavviare col comando di prima li lascerebbe fuori; con caddy-dns01 ricreerebbe Caddy senza la sua configurazione. Non ho scritto niente. Aggiorna prima la VPS (ssh, poi: sudo -iu $OPERATOR_USER vps1777 update) e rilancia ./deploy.sh --apply." ;;
  esac
  warn "$perche: riavvierò col comando di prima. Questa installazione non dichiara overlay opzionali, quindi il risultato è lo stesso. Aggiornala appena puoi: sudo -iu $OPERATOR_USER vps1777 update."
  APPLY_RIAVVIO=ripiego
}

# Dopo un `tailscale up` riuscito la chiave è spesa (è monouso): si toglie da pending.json.
# Senza, un secondo `--apply` (la prima cosa che si fa quando il riavvio fallisce) rifarebbe
# `tailscale up` con una chiave già usata, e l'errore di Tailscale coprirebbe il guasto vero.
# Tutto o niente: si scrive un provvisorio che nasce a 600 e lo si rinomina sopra, come fa
# `set_kv` per il .env. Scrivere sul posto troncherebbe prima il file, e un'interruzione in
# quel momento perderebbe i valori non ancora applicati. Non ferma niente.
apply_scorda_la_chiave() {
  SSH "sudo -u $OPERATOR_USER python3 -c \"$(pending_apri); p='$PENDING'; t=p+'.tmp'; d=json.loads(leggi(p)); d.pop('tailscale_authkey', None); os.path.lexists(t) and os.unlink(t); f=os.fdopen(os.open(t, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w'); json.dump(d, f, indent=2); f.close(); os.replace(t, p)\"" 2>/dev/null \
    || warn "non sono riuscito a togliere la chiave Tailscale (già usata) da pending.json: se rilanci --apply, svuota prima quel campo dal pannello."
}

# Il riavvio, secondo APPLY_RIAVVIO. Se fallisce si muore qui, col motivo: niente ripiego.
apply_riavvia() {
  if [ "$APPLY_RIAVVIO" = up ]; then
    SSHT "sudo -u $OPERATOR_USER bash -lc 'cd ~/vps1777 && vps1777 up'" \
      || die "riavvio fallito: \`vps1777 up\` sulla VPS è uscito con un errore. NON riprovo col comando senza overlay: nasconderebbe il guasto. La configurazione è già scritta (.env e secrets): NON rilanciare --apply. Guarda sulla VPS il motivo (sudo -iu $OPERATOR_USER vps1777 status --probe) e, sistemato, riavvia lì: sudo -iu $OPERATOR_USER vps1777 up"
  else
    SSHT "sudo -u $OPERATOR_USER bash -lc 'cd ~/vps1777 && bash tools/permessi-servizi.sh . && $COMPOSE_CMD up -d'" || die "restart fallito"
  fi
}

# set_kv remoto: scrive una riga di .env senza passare il valore all'argv di un comando esterno
# (dove `ps` lo mostrerebbe), e in modo ATOMICO: prima un file provvisorio a 600, poi la
# rinomina. Con `> .env` diretto un'interruzione a metà lasciava un .env troncato.
SET_KV_REMOTO=$(cat <<'RS'
cd ~/vps1777 || exit 1
set_kv() {
  k=$1; v=$2
  rest=$(grep -v "^${k}=" .env 2>/dev/null || true)
  ( umask 077; { [ -n "$rest" ] && printf '%s\n' "$rest"; printf '%s=%s\n' "$k" "$v"; } > .env.tmp ) && mv -f .env.tmp .env
}
RS
)

  # La conferma che il Funnel PORTA I BYTE, chiesta da questo PC (02/08, abdd732a).
  # Modellata su `installer/engine.py:_funnel_confermato_da_qui`, e con le sue due scelte:
  # 📌 conta QUALUNQUE risposta HTTP, 401 e 404 compresi — il gateway ha l'autenticazione
  #   e su `/` risponde legittimamente 401. Si sta provando che il tunnel porta i byte fin
  #   lì, non che l'app dica sì: contare solo i 200 sarebbe un falso rosso garantito, e un
  #   controllo che grida al lupo viene spento.
  # 📌 due tentativi, perché il cert appena emesso può non essere ancora servito.
  # ⚠️ Se `python3` non c'è su QUESTO PC non invento un verde: dico che non ho potuto
  #   misurare e il chiamante applica il fallback. «Non ho guardato» non è «va bene».
  FUNNEL_PERCHE=""
  funnel_confermato_da_qui() {
    local url="$1" n out
    [ -n "$url" ] || { FUNNEL_PERCHE="nessun URL pubblico da interrogare"; return 1; }
    if ! command -v python3 >/dev/null 2>&1; then
      FUNNEL_PERCHE="python3 non è installato su questo PC: NON ho potuto misurare (non è un ok)"
      return 1
    fi
    for n in 1 2; do
      [ "$n" -eq 2 ] && sleep 3
      out="$(python3 - "$url" <<'PY' 2>/dev/null
import sys, urllib.request, urllib.error
url = sys.argv[1]
try:
    req = urllib.request.Request(url, method="GET",
                                 headers={"User-Agent": "vps1777-deploy"})
    with urllib.request.urlopen(req, timeout=15) as r:
        print("OK HTTP %s" % r.status)
except urllib.error.HTTPError as e:
    # una risposta c'è: il tunnel porta i byte, ed è tutto ciò che qui serve
    print("OK HTTP %s (una risposta e' arrivata: il tunnel porta i byte)" % e.code)
except Exception as e:
    print("KO %s: %s" % (type(e).__name__, str(e)[:100]))
PY
)"
      case "$out" in
        OK*) FUNNEL_PERCHE="${out#OK }"; return 0 ;;
        *)   FUNNEL_PERCHE="${out#KO }" ;;
      esac
    done
    [ -n "$FUNNEL_PERCHE" ] || FUNNEL_PERCHE="nessuna risposta"
    return 1
  }

# Gli indirizzi dei connettori dopo un `--apply` che ha acceso l'ingresso (collaudo del 20/12/2026):
# l'installazione li aveva scritti col ripiego http://<IP>:8080, che claude.ai rifiuta, e --apply non
# li riscriveva. Il segreto non viaggia dalla VPS: lo ha già questo PC, nel file dell'installazione.
# Si usa solo un file che nomina QUESTA VPS (il suo indirizzo, o già l'URL pubblico): con più
# installazioni, il più recente in assoluto potrebbe essere di un'altra macchina.
# E il segreto del file deve essere ancora quello della VPS: dopo `rotate-secret.sh gateway_secret` il
# file del PC ha il vecchio. La VPS manda solo un'impronta corta (16 caratteri di SHA-256, che non
# aiutano a indovinare un segreto lungo) e si consegna solo se coincide (rilettura di Sagoma).
apply_url_connettori() {   # $1 = l'URL pubblico https · $2 = l'impronta del segreto sulla VPS
  local dir="${XDG_CONFIG_HOME:-$HOME/.config}/vps1777" f="" c segreto="" impronta=""
  for c in "$dir"/gateway-secret-*.txt; do      # un ciclo: i nomi con spazi restano interi
    [ -f "$c" ] || continue
    grep -qF -e "//$VPS_IP:8080/" -e "$1/" "$c" 2>/dev/null || continue
    if [ -z "$f" ] || [ "$c" -nt "$f" ]; then f="$c"; fi
  done
  [ -n "$f" ] && segreto="$(sed -n 's/^gateway_secret: //p' "$f" | head -1)"
  [ -n "$segreto" ] && impronta="$(printf '%s' "$segreto" | python3 -c 'import hashlib,sys; print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest()[:16])' 2>/dev/null)"
  if [ -n "$segreto" ] && [ -z "$2" ]; then
    warn "La VPS non ha detto l'impronta del segreto: non consegno indirizzi che non so se valgono."
    warn "  → $1/<segreto>/archive/mcp e $1/<segreto>/nb1777/mcp, col segreto di $f se non l'hai ruotato."
  elif [ -n "$segreto" ] && [ -z "$impronta" ]; then
    warn "Non ho potuto confrontare il segreto con la VPS (manca python3 su questo PC): non consegno gli indirizzi."
    warn "  → $1/<segreto>/archive/mcp e $1/<segreto>/nb1777/mcp, col segreto di $f se non l'hai ruotato."
  elif [ -n "$segreto" ] && [ "$impronta" != "$2" ]; then
    warn "Il segreto della VPS è cambiato dopo l'installazione: gli indirizzi dei connettori si fanno col segreto nuovo,"
    warn "  → che sta sulla VPS (secrets/gateway_secret.txt): $1/<segreto>/archive/mcp e $1/<segreto>/nb1777/mcp."
  elif [ -n "$segreto" ] && [[ "$segreto" =~ ^[A-Za-z0-9_-]{16,}$ ]]; then
    consegna_gateway_secret "$segreto" "$1"
  else
    warn "Gli indirizzi dei connettori ora cominciano con $1: $1/<segreto>/archive/mcp e $1/<segreto>/nb1777/mcp."
    warn "  → il segreto è quello di prima, nel file gateway-secret-*.txt del PC da cui hai installato (qui non l'ho trovato)."
  fi
}

# ═══════════════════════════════════════════ MODALITÀ --apply
# Legge onboarding/pending.json (scritto dal pannello /admin/setup) e applica:
# tailscale up, secret bot, PUBLIC_BASE, restart servizi.
if [ "$APPLY_MODE" = "1" ]; then
  OPERATOR_USER="${OPERATOR_USER:-vps1777}"
  REMOTE_DIR="/home/$OPERATOR_USER/vps1777"
  PENDING="$REMOTE_DIR/onboarding/pending.json"
  INGRESS_PROFILE="$(SSH "sudo -u $OPERATOR_USER grep ^INGRESS_PROFILE= $REMOTE_DIR/.env 2>/dev/null | cut -d= -f2" || echo "ingress.tailscale")"
  [ -z "$INGRESS_PROFILE" ] && INGRESS_PROFILE="ingress.tailscale"
  INGRESS="${INGRESS_PROFILE#ingress.}"
  # il comando di ripiego, per una VPS la cui CLI non ha ancora `vps1777 up` (vedi
  # `apply_come_riavviare`): senza overlay opzionali, com'era fino al 13/12/2026
  COMPOSE_CMD="docker compose -f compose.yaml -f compose.ingress.${INGRESS}.yaml --profile ${INGRESS_PROFILE}"

  step "APPLY — leggo la config dal pannello /admin/setup"
  log "Leggo $PENDING ..."
  SSH "test -f $PENDING" 2>/dev/null || die "Nessuna config trovata in $PENDING. Apri il pannello /admin/setup, compila e Salva, poi rilancia --apply."
  # PRIMA di scrivere: se il riavvio giusto non si può fare, non si lascia una configurazione a metà
  apply_come_riavviare

  apply_leggi_il_pannello
  TS_KEY="$(dal_pannello tailscale_authkey)"
  TG_TOKEN="$(dal_pannello telegram_bot_token)"
  TG_OWNER="$(dal_pannello telegram_owner_id)"
  PUB="$(dal_pannello public_base)"

  # VALIDAZIONE dei valori scritti dal gateway (H9). pending.json arriva da un
  # servizio esposto su Internet: prima di scriverli in .env/secrets, si controlla
  # la FORMA di ognuno. Vuoto è ok (campo non compilato); malformato → si ferma,
  # invece di scrivere spazzatura in un file di configurazione.
  vfail() { die "Config non valida in pending.json: $1"; }
  # H97 (22/11/2026): prima si usava `echo "$V" | grep -qE`, che un a-capo dentro il valore
  # aggirava, e l'URL ammetteva qualunque carattere dopo la prima «/» (apice compreso).
  forma_valida "$TS_KEY"   "$RE_TS_KEY"    || vfail "tailscale_authkey (atteso tskey-…)"
  forma_valida "$TG_TOKEN" "$RE_TG_TOKEN"  || vfail "telegram_bot_token (atteso <id>:<token>)"
  forma_valida "$TG_OWNER" "$RE_NUMERO"    || vfail "telegram_owner_id (atteso numerico)"
  forma_valida "$PUB"      "$RE_URL_HTTPS" || vfail "public_base (attesa URL https://… senza spazi né apici)"
  apply_nome_del_nodo

  ok "Config letta e validata (ts_key:$([ -n "$TS_KEY" ] && echo sì || echo no), bot:$([ -n "$TG_TOKEN" ] && echo sì || echo no), owner:$([ -n "$TG_OWNER" ] && echo sì || echo no))"
  apply_mostra_e_chiedi

  # 1. Scrivi i secret + .env come operator.
  # I segreti NON vanno mai nell'argv di un comando remoto (dove `ps` li
  # mostrerebbe a ogni utente locale): lo script viaggia nello STDIN di
  # `bash -s` (canale SSH cifrato), e set_kv scrive con printf-redirect
  # (builtin) — il valore non finisce nell'argv di sed/echo.
  log "Scrivo secret + .env..."
  APPLY_SCRIPT="$SET_KV_REMOTO"
  # Righe dinamiche: i segreti sono interpolati nel TESTO dello script, che
  # però transita via STDIN, non via argv. tailscale key e bot token sono
  # [A-Za-z0-9:_-] → l'apice singolo è sicuro.
  # NB (H15): NIENTE `secrets/ts_authkey.txt` — era un file orfano, nessun compose
  # lo consumava (Tailscale gira sull'host, non più come sidecar). La key sta in
  # .env solo il tempo di servire, e viene azzerata dopo il `tailscale up`.
  [ -n "$TS_KEY" ]   && APPLY_SCRIPT="$APPLY_SCRIPT
set_kv TS_AUTHKEY '$TS_KEY'"
  [ -n "$TG_TOKEN" ] && APPLY_SCRIPT="$APPLY_SCRIPT
printf %s '$TG_TOKEN' > secrets/telegram_bot_token.txt; chmod 600 secrets/telegram_bot_token.txt
printf %s '$TG_TOKEN' | python3 -c \"import hmac,hashlib,sys;open('secrets/telegram_webapp_secret.txt','w').write(hmac.new(b'WebAppData',sys.stdin.buffer.read(),hashlib.sha256).hexdigest())\"; chmod 600 secrets/telegram_webapp_secret.txt"
  [ -n "$TG_OWNER" ] && APPLY_SCRIPT="$APPLY_SCRIPT
set_kv TELEGRAM_OWNER_ID '$TG_OWNER'"
  [ -n "$PUB" ]      && APPLY_SCRIPT="$APPLY_SCRIPT
set_kv PUBLIC_BASE '$PUB'"
  # .env contiene segreti (TS_AUTHKEY, e i valori che ci scrive il pannello):
  # 600, non 644 (H15). E ripulisce l'orfano se un deploy precedente l'ha creato.
  # Le righe di verifica dopo i chmod NON sono ridondanti: `2>/dev/null || true`
  # sopprime l'esito due volte, e l'`ok` qui sotto dichiara «.env 600, dir
  # sensibili 700» comunque. Il permesso si chiede all'OGGETTO (#66). Il `700`
  # sulle dir è H38: stessa forma, e qui era l'unico dei quattro punti che si
  # zittiva (deploy.sh:690, setup.sh:187, engine.py:491 falliscono rumorosi).
  # Il `mkdir -p` viene PRIMA per la ragione trovata in revisione (71d540e6):
  # questo blocco è «applica la config dal pannello» su una macchina già
  # installata, e NON passa dal `mkdir -p` di r.689 — una VPS installata prima di
  # ba87c52 può non avere backups/ o onboarding/. Senza il mkdir, `stat` su una
  # dir che non esiste dà vuoto e il verdetto sarebbe «permesso sbagliato» su un
  # oggetto ASSENTE: un rosso che dice la cosa falsa e blocca un flusso utente.
  # Creare-e-poi-chmoddare è già la sequenza degli altri tre punti (r.689-690).
  APPLY_SCRIPT="$APPLY_SCRIPT
chmod 600 .env 2>/dev/null || true
if [ \"\$(stat -c %a .env 2>/dev/null)\" != \"600\" ]; then echo \"ENV_PERM_FALLITO\"; exit 1; fi
mkdir -p secrets backups onboarding 2>/dev/null || true
chmod 700 secrets backups onboarding 2>/dev/null || true
for d in secrets backups onboarding; do if [ \"\$(stat -c %a \"\$d\" 2>/dev/null)\" != \"700\" ]; then echo \"DIR_PERM_FALLITO \$d\"; exit 1; fi; done
rm -f secrets/ts_authkey.txt"
  printf '%s\n' "$APPLY_SCRIPT" | SSH "sudo -u $OPERATOR_USER bash -s" || die "Scrittura secret/.env fallita"
  ok "Secret + .env aggiornati (.env 600, dir sensibili 700)"

  # 2. Tailscale SULL'HOST: install + up + serve + funnel (no sidecar container).
  if [ -n "$TS_KEY" ]; then
    log "Attivo Tailscale sull'host + Funnel..."
    ts_installa_dal_repository || true
    SSH "systemctl enable --now tailscaled" >/dev/null 2>&1 || true
    # authkey via STDIN → file temporaneo → --authkey=file: (mai in argv/ps)
    printf %s "$TS_KEY" | SSH "umask 077; f=\$(mktemp); cat > \"\$f\"; tailscale up --authkey=file:\"\$f\" --hostname='${TS_HOSTNAME:-vps1777}' --accept-dns=false --reset; r=\$?; rm -f \"\$f\"; exit \$r" >/dev/null 2>&1 || warn "tailscale up fallito"
    sleep 5
    TS_URL="$(SSH "tailscale status --json 2>/dev/null | python3 -c \"import sys,json;d=json.load(sys.stdin);n=d.get('Self',{}).get('DNSName','').rstrip('.');print('https://'+n if n else '')\" 2>/dev/null" || echo "")"
    if [[ "$TS_URL" =~ ^https://[A-Za-z0-9.-]+\.ts\.net$ ]]; then
      SSH "tailscale serve reset" >/dev/null 2>&1 || true
      SSH "tailscale funnel --bg --https=443 http://127.0.0.1:8080" >/dev/null 2>&1 || true
      SSH "tailscale cert ${TS_URL#https://}" >/dev/null 2>&1 || true
      # 🔴 IL DIFETTO CHE CHIUDE (02/08). Le tre righe qui sopra hanno `|| true` e
      #   l'output scartato: se l'ACL del tailnet non ha il nodeAttr `funnel` (o HTTPS
      #   Certificates è spento) falliscono in silenzio. Prima di qui si stampava
      #   «✓ Funnel HTTPS attivo» avendo verificato SOLO che il nodo fosse entrato nel
      #   tailnet — che è un'altra cosa. E costava l'accesso: il gateway resta su
      #   127.0.0.1:8080 (GATEWAY_BIND), quindi l'utente restava senza HTTPS **e**
      #   senza fallback, con un verde a schermo.
      # ⭐ È LO STESSO DIFETTO curato in `installer/engine.py` (90fd647) tre ore fa, e
      #   qui era sopravvissuto perché la cura è stata cercata con la chiave `engine.py`:
      #   `deploy.sh` è l'ALTRO percorso di installazione dello stesso prodotto.
      # 🔑 La conferma la può dare solo una richiesta che ESCE, e questo script gira sul
      #   PC dell'utente (riga 4) — cioè è già dalla parte giusta della rete: la stessa
      #   richiesta che farà lui domani dal browser.
      if funnel_confermato_da_qui "$TS_URL"; then
        ok "Funnel HTTPS attivo (confermato da questo PC): $TS_URL"
      else
        warn "Funnel CONFIGURATO sulla VPS ma NON raggiungibile da qui: $FUNNEL_PERCHE"
        warn "  → la macchina lo dichiara attivo; una richiesta da questo PC non arriva."
        warn "  → NON chiudo la porta 8080: resta il fallback finché non risponde davvero."
        warn "  → se il certificato è appena stato emesso può servire qualche minuto."
        warn "  → controlla: login.tailscale.com/admin/dns (MagicDNS + HTTPS) e"
        warn "    Access Controls (nodeAttr «funnel»), poi riapri $TS_URL."
        TS_FALLBACK=1
      fi
      [ -z "$PUB" ] && PUB="$TS_URL"
      ts_wipe_authkey   # up riuscito: la key monouso non serve più (H15)
      apply_scorda_la_chiave
      apply_ricorda_il_nome
    else
      warn "URL Tailscale non pronto — controlla key/prerequisiti (MagicDNS+HTTPS+nodeAttr funnel)."
    fi
  fi

  # 3. Se ho un PUBLIC_BASE (fornito o da Tailscale), aggiorno .env
  if [ -n "$PUB" ]; then
    # Il valore viaggia nello STDIN di `bash -s`, non dentro il testo di un comando SSH, e
    # l'esito si guarda: prima un fallimento qui stampava comunque «PUBLIC_BASE=…».
    if printf '%s\n' "$SET_KV_REMOTO" "set_kv PUBLIC_BASE '$PUB'" | SSH "sudo -u $OPERATOR_USER bash -s"; then
      ok "PUBLIC_BASE=$PUB"
    else
      warn "PUBLIC_BASE NON scritto in .env: i servizi restano con l'URL di prima."
    fi
  fi

  # 3-bis. IL FALLBACK, e senza questo il fix sopra sarebbe solo un messaggio più onesto.
  # Il commento del punto 4 dice «la porta pubblica :8080 si chiude da sé» — ed è vero,
  # perché `GATEWAY_BIND` sta a `127.0.0.1` per default (.env.example, riga `GATEWAY_BIND`) e questo script
  # non lo assegna mai. Va bene QUANDO il Funnel risponde; quando non risponde chiude
  # l'ultima via d'accesso a una macchina che l'utente non sa raggiungere altrimenti —
  # e il prodotto gli promette «niente shell sulla VPS» (README:20), quindi «entra in SSH
  # e sistema» non è un rimedio ammesso: sarebbe chiedergli ciò che gli abbiamo detto che
  # non serviva.
  if [ "${TS_FALLBACK:-0}" = "1" ]; then
    # 📌 if-then-else vero e non `A && B || C`: shellcheck (SC2015) l'ha preso al primo
    #   giro, ed è un rilievo GIUSTO — con quella forma, se il `warn` di successo
    #   fallisse girerebbe anche il ramo d'errore, e verrebbe stampato «non sono
    #   riuscito» dopo essere riuscito. È la stessa classe che questo fix sta curando:
    #   un costrutto che sembra fare una cosa e ne fa un'altra.
    if printf '%s\n' "$SET_KV_REMOTO" "set_kv GATEWAY_BIND 0.0.0.0" | SSH "sudo -u $OPERATOR_USER bash -s"; then
      warn "Apro la porta 8080 (HTTP) come fallback: il Funnel non ha risposto."
    else
      warn "NON sono riuscito ad aprire il fallback :8080 — la VPS può restare irraggiungibile."
    fi
  fi

  # 4. Restart servizi. Per tailscale il gateway resta su 127.0.0.1:8080
  #    (GATEWAY_BIND) SE il Funnel ha risposto; altrimenti il punto 3-bis l'ha aperta.
  log "Riavvio i servizi..."
  apply_riavvia
  ok "Servizi riavviati"
  # La sonda dall'host, ADESSO che l'indirizzo c'è: senza, il pannello resta fino al controllo
  # di domani con ciò che la sonda aveva visto prima (visto su una macchina di prova, 12/12/2026).
  SSH "sudo -u $OPERATOR_USER bash -lc 'cd ~/vps1777 && /usr/local/bin/vps1777 check || true'" >/dev/null 2>&1 || true

  # 5. Cancella pending.json (contiene valori sensibili)
  SSH "sudo -u $OPERATOR_USER rm -f $PENDING" && ok "pending.json rimosso"

  echo
  ok "Apply completato."
  [ -n "$PUB" ] && log "URL: ${C_B}$PUB${C_R}  →  /admin/login · /admin/nlm · /<SECRET>/<service>/mcp"
  case "$PUB" in https://*)
    IMPRONTA_VPS="$(printf '%s\n' "tr -d '\\n' < '$REMOTE_DIR/secrets/gateway_secret.txt' | sha256sum | cut -c1-16" \
      | SSH "sudo -u $OPERATOR_USER bash -s" 2>/dev/null || true)"
    apply_url_connettori "$PUB" "$IMPRONTA_VPS" ;;
  esac
  # ── ULTIMA RIGA: LA VERIFICA DA FUORI ───────────────────────────────────────────────
  # 🔑 Qui l'installazione FINISCE davvero (l'URL HTTPS esiste, il Funnel ha risposto,
  #   la 8080 si è chiusa) e — cosa che sulla VPS non è vera — questo script gira già
  #   sul PC dell'utente, cioè DA FUORI. È l'istante in cui la misura costa un incollaggio
  #   e dopo il quale non la fa più nessuno: `tools/collaudo-da-fuori.sh` è vissuto fuori
  #   dal repo, sano e mai lanciato, finché nessun file lo nominava (collaudo del 07/09).
  log "Verifica DA FUORI — da questo PC, che è già fuori:"
  log "  ${C_OK}./tools/collaudo-da-fuori.sh ${PUB:-https://<il-tuo-url-pubblico>}${C_R}"
  log "  Dice QUALE passo è caduto, e non colora «non ho potuto guardare» come «è giù»."
  exit 0
fi

# ═══════════════════════════════════════════ 2. CONFIG
step "2/8 — Configurazione stack"

ask ADMIN_EMAIL "Email admin OAuth (il TUO Gmail)" ""
[ -z "$ADMIN_EMAIL" ] && die "Email admin obbligatoria"
ask TG_OWNER_ID "TELEGRAM_OWNER_ID (numerico, da @userinfobot, vuoto = dopo)" ""

log ""
log "Ingress (come esporre HTTPS pubblico):"
log "  1) Tailscale Funnel (consigliato)"
log "  2) Caddy + Let's Encrypt (richiede tuo dominio)"
log "  3) Cloudflare Tunnel (richiede token CF)"
ask INGRESS_NUM "Scelta [1/2/3]" "1"
# Preserva eventuali valori già esportati (installer web), non azzerare.
CADDY_DOMAIN="${CADDY_DOMAIN:-}"; CADDY_EMAIL="${CADDY_EMAIL:-}"
TS_AUTHKEY="${TS_AUTHKEY:-}"; CF_TOKEN="${CF_TOKEN:-}"; PUBLIC_BASE="${PUBLIC_BASE:-}"
case "$INGRESS_NUM" in
  1) INGRESS=tailscale
     ask TS_HOSTNAME "Hostname Tailscale (es. vps1777)" "vps1777"
     ask_secret TS_AUTHKEY "Tailscale auth-key (tskey-auth-..., vuoto = configuri dopo)"
     ;;
  2) INGRESS=caddy
     ask CADDY_DOMAIN "Dominio (es. vps.tuosito.com)" ""
     [ -z "$CADDY_DOMAIN" ] && die "Dominio obbligatorio per Caddy"
     ask CADDY_EMAIL "Email Let's Encrypt" "$ADMIN_EMAIL"
     PUBLIC_BASE="https://$CADDY_DOMAIN"
     ;;
  3) INGRESS=cloudflared
     # scelta di Neo del 13/10/2026 (H83): chi sceglie Cloudflare lo sa nel momento in cui sceglie
     warn "Con Cloudflare Tunnel il TLS termina sui server di Cloudflare: Cloudflare vede in chiaro tutto il traffico del gateway (i token OAuth, gli URL con il gateway_secret, i contenuti di archivio e notebook, la Mini App). Se non va bene, scegli Caddy (TLS sulla VPS) o Tailscale Funnel (cifrato fino alla VPS). Dettagli: SECURITY.md."
     ask_secret CF_TOKEN "Cloudflare Tunnel token"
     # Senza token il compose non parte (dichiara secrets/cloudflared_token.txt): si
     # dice adesso, come il dominio per Caddy, non al primo `up` sulla VPS.
     [ -z "$CF_TOKEN" ] && die "Token del tunnel obbligatorio per Cloudflare: crealo su one.dash.cloudflare.com → Networks → Tunnels e rilancia"
     # L'hostname vive nella configurazione del tunnel su Cloudflare, non nel token: lo
     # sa solo chi l'ha configurato. Si CHIEDE (come setup.sh), così PUBLIC_BASE, l'URL
     # finale e gli URL connector sono quelli veri e non http://<IP>:8080.
     CF_HOSTNAME="${CF_HOSTNAME:-}"
     ask CF_HOSTNAME "Hostname pubblico del tunnel (es. vps.miosito.com), quello configurato sul dashboard CF" ""
     CF_HOSTNAME="${CF_HOSTNAME#https://}"; CF_HOSTNAME="${CF_HOSTNAME%/}"
     if [ -n "$CF_HOSTNAME" ]; then
       PUBLIC_BASE="https://$CF_HOSTNAME"
     else
       warn "Hostname del tunnel non impostato: l'URL finale resterà http://<IP>:8080, che con Cloudflare NON è raggiungibile. Rimedio: PUBLIC_BASE=https://<hostname> nel .env della VPS, poi ricrea gateway, nb1777-mcp e nb1777-bot"
     fi
     ;;
  *) die "Scelta non valida" ;;
esac

ask_secret TG_TOKEN "TELEGRAM_BOT_TOKEN (da BotFather, vuoto = dopo)"

# Tutti questi valori entrano nel testo di script eseguiti sulla VPS: forma controllata QUI,
# prima di toccare la macchina (un'email con un apice o un token con uno spazio rompevano lo
# script a metà installazione, o peggio venivano eseguiti).
forma_valida "$ADMIN_EMAIL"       "$RE_EMAIL"     || die "Email admin non valida: «$ADMIN_EMAIL»"
forma_valida "$TG_OWNER_ID"       "$RE_NUMERO"    || die "TELEGRAM_OWNER_ID non valido: deve essere un numero"
forma_valida "${TS_HOSTNAME:-}"   "$RE_NOME_HOST" || die "Hostname Tailscale non valido: solo lettere, cifre e trattini"
forma_valida "$TS_AUTHKEY"        "$RE_TS_KEY"    || die "Auth-key Tailscale non valida (attesa tskey-…)"
forma_valida "$CADDY_DOMAIN"      "$RE_DOMINIO"   || die "Dominio non valido: scrivi solo il nome (es. vps.example.invalid)"
forma_valida "$CADDY_EMAIL"       "$RE_EMAIL"     || die "Email Let's Encrypt non valida"
forma_valida "$CF_TOKEN"          "$RE_CF_TOKEN"  || die "Token Cloudflare non valido: contiene caratteri che un token non ha"
forma_valida "$TG_TOKEN"          "$RE_TG_TOKEN"  || die "Token Telegram non valido (atteso <id>:<token>)"
forma_valida "$PUBLIC_BASE"       "$RE_URL_HTTPS" || die "URL pubblico non valido: «$PUBLIC_BASE»"

# GEN_PWD può essere pre-impostato dall'installer (auto). Altrimenti chiedi.
GEN_PWD="${GEN_PWD:-}"
# Una macchina già installata tiene la sua password admin, come tiene i segreti (20/12/2026): prima si
# chiedeva e si generava lo stesso, e il PC consegnava una password che la VPS non scriveva. La domanda
# è solo un anticipo: a decidere è il blocco remoto, che dice ADMIN_PWD_TENUTA o ADMIN_PWD_SCRITTA.
_op_sonda="${OPERATOR_USER:-vps1777}"
_pwd_vps="/home/$_op_sonda/vps1777/secrets/admin_password_bcrypt.txt"
if SSH "[ \"\$(id -u)\" = 0 ] && test -s '$_pwd_vps' || sudo -n -u '$_op_sonda' test -s '$_pwd_vps'" 2>/dev/null; then
  [ -n "${ADMIN_PWD_MANUAL:-}" ] && warn "La VPS ha già una password admin: quella indicata NON viene applicata. Per cambiarla, sulla VPS: ./tools/rotate-secret.sh admin_password"
  ok "La VPS ha già una password admin: resta quella (per cambiarla, sulla VPS: ./tools/rotate-secret.sh admin_password)."
  GEN_PWD="tenuta"
fi
if [ -z "$GEN_PWD" ]; then
  if confirm "Genero io una password admin sicura (24 char)?"; then
    GEN_PWD="auto"
  else
    while :; do
      ask_secret ADMIN_PWD_MANUAL "Password admin (min 16, ≥3 classi: minusc/MAIUSC/cifre/simboli)"
      if reason="$(pw_weak_reason "$ADMIN_PWD_MANUAL")"; then break; fi
      warn "Password debole: $reason."
      # In NONINTERACTIVE non possiamo richiedere: la debole è un errore fatale.
      [ "${NONINTERACTIVE:-0}" = "1" ] && die "Password admin fornita troppo debole: $reason"
      ADMIN_PWD_MANUAL=""   # svuota così ask_secret richiede
    done
  fi
fi

# H16 — la password admin NASCE SUL PC (qui), non più sulla VPS: così il chiaro
# non torna mai indietro sullo stdout SSH (era il leak di H16). Viaggia solo in
# AVANTI, dentro lo STDIN cifrato del `bash -s` remoto (mai argv), codificato
# base64 per non rompersi su caratteri speciali/`$`. Sulla VPS diventa un bcrypt.
# Se questo PC ha python3+bcrypt, l'hash lo calcoliamo QUI e attraversa SSH solo
# l'hash (H16 "viaggia solo come hash"); altrimenti — nessuna dipendenza nuova
# forzata sul PC — mandiamo il chiaro AVANTI e la VPS lo hasha (python3-bcrypt
# è installato allo step 3). In entrambi i casi il chiaro non RITORNA.
if [ "$GEN_PWD" = "auto" ]; then
  ADMIN_PWD_PLAIN="$(gen_pwd_local)"
elif [ "$GEN_PWD" = "tenuta" ]; then
  ADMIN_PWD_PLAIN=""
else
  ADMIN_PWD_PLAIN="$ADMIN_PWD_MANUAL"
fi
ADMIN_PWD_BCRYPT=""
if [ -n "$ADMIN_PWD_PLAIN" ] && command -v python3 >/dev/null 2>&1 && python3 -c 'import bcrypt' 2>/dev/null; then
  ADMIN_PWD_BCRYPT="$(printf '%s' "$ADMIN_PWD_PLAIN" \
    | python3 -c 'import bcrypt,sys;print(bcrypt.hashpw(sys.stdin.buffer.read(),bcrypt.gensalt(12)).decode())' 2>/dev/null || true)"
fi
# base64 (portatile Linux/Mac) per un transito sicuro nell'heredoc interpolato.
ADMIN_PWD_PLAIN_B64="$(printf '%s' "$ADMIN_PWD_PLAIN" | base64 | tr -d '\n')"
ADMIN_PWD_BCRYPT_B64="$(printf '%s' "$ADMIN_PWD_BCRYPT" | base64 | tr -d '\n')"

# Utente operatore sulla VPS. NON usare "operator" — su Debian è un nome
# di sistema (gruppo GID 37) e adduser fallisce.
OPERATOR_USER="${OPERATOR_USER:-vps1777}"
REMOTE_DIR="/home/$OPERATOR_USER/vps1777"

# Versione del plugin compose v2 da installare se manca (Debian docker.io
# non lo include). Binario ufficiale da GitHub releases.
COMPOSE_VERSION="v2.32.4"
# L'impronta del binario per architettura (21/11/2026): il plugin si scarica da GitHub e si
# installa da root, e orchestra tutto lo stack. Senza impronta ci si fidava del trasporto (la
# stessa classe di H80, cosign). Cambiando COMPOSE_VERSION vanno cambiate anche queste: sono
# quelle pubblicate accanto al binario (`docker-compose-linux-<arch>.sha256`).
COMPOSE_SHA256_X86_64="ed1917fb54db184192ea9d0717bcd59e3662ea79db48bff36d3475516c480a6b"
COMPOSE_SHA256_AARCH64="0c4591cf3b1ed039adcd803dbbeddf757375fc08c11245b0154135f838495a2f"

# ── Versione vps1777 da installare (modello pull: immagini ghcr, MAI build
#    sulla VPS 4GB). Override per test rc: VPS1777_INSTALL_VERSION=X.Y.Z-rc.1
#    Escape hatch sviluppo: DEV_BUILD=1 (build locale con compose.build.yaml).
DEV_BUILD="${DEV_BUILD:-0}"
INSTALL_VERSION=""
if [ "$DEV_BUILD" != "1" ]; then
  if [ -n "${VPS1777_INSTALL_VERSION:-}" ]; then
    INSTALL_VERSION="$VPS1777_INSTALL_VERSION"
  else
    # (stesso blocco di setup.sh e installer/engine.py: il codice era identico in
    # tre punti e il registro ne nominava uno solo — la cura vale per tutti e tre.)
    # «GitHub non mi ha risposto» e «GitHub dice che non ci sono release» sono due
    # fatti diversi, e prima finivano nella stessa stringa vuota. Il secondo porta a
    # `DEV_BUILD=1`, cioè a una BUILD LOCALE, che non passa dalla verifica della
    # firma cosign — valida sul bundle di release, non sul sorgente compilato in
    # loco. Un blip di rete degradava «immagine firmata» in «build da quel che c'è
    # sul disco», e il messaggio dava la colpa a GitHub.
    # L'esito di curl si cattura PRIMA della pipe: dopo, `$?` è l'exit di python.
    _rel_json=""; _rel_rc=0
    _rel_json="$(curl -fsS -m 10 https://api.github.com/repos/neo1777/vps1777/releases/latest 2>/dev/null)" || _rel_rc=$?
    if [ "$_rel_rc" -ne 0 ]; then
      die "Non ho potuto chiedere a GitHub qual è l'ultima release (curl exit $_rel_rc: rete, DNS, proxy o rate-limit).
    Questo NON vuol dire che non ci sia una release: vuol dire che non lo so. Installare
    una build locale al posto di un'immagine firmata sarebbe un downgrade silenzioso.
    Riprova, oppure scegli deliberatamente:
      VPS1777_INSTALL_VERSION=X.Y.Z  bash deploy.sh …   installa quella release
      DEV_BUILD=1                    bash deploy.sh …   build locale, SENZA verifica firma"
    fi
    INSTALL_VERSION="$(printf '%s' "$_rel_json" \
      | python3 -c 'import sys,json;print(json.load(sys.stdin).get("tag_name","").lstrip("v"))' 2>/dev/null || true)"
  fi
  # finisce dentro uno script che gira sulla VPS: deve essere una versione, e nient'altro
  [ -z "$INSTALL_VERSION" ] || [[ "$INSTALL_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9.]+)?$ ]] \
    || die "versione da installare non valida: attesa X.Y.Z, o X.Y.Z-qualcosa"
  if [ -n "$INSTALL_VERSION" ]; then
    ok "Installerò la release v$INSTALL_VERSION (pull da ghcr, nessuna build)"
  else
    warn "GitHub ha risposto e non riporta nessuna release pubblicata → fallback: build locale (dev)"
    DEV_BUILD=1
  fi
fi

# ═══════════════════════════════════════════ 3. PREPARA VPS
step "3/8 — Preparo la VPS (Docker + Compose v2 + utente $OPERATOR_USER)"

log "Installo Docker + Compose v2 + git + age (può richiedere 1-2 min)..."
SSH "export OPERATOR_USER='$OPERATOR_USER' COMPOSE_VERSION='$COMPOSE_VERSION' COMPOSE_SHA256_X86_64='$COMPOSE_SHA256_X86_64' COMPOSE_SHA256_AARCH64='$COMPOSE_SHA256_AARCH64'; bash -s" <<'PREP'
set -e
export DEBIAN_FRONTEND=noninteractive

# 1. Pacchetti base — installa solo ciò che manca (idempotente, granulare).
#    python3-bcrypt serve allo step 5 per l'hash della password admin
#    (Debian minimale non ha né pip né il modulo bcrypt).
NEED=""
command -v docker >/dev/null 2>&1 || NEED="$NEED docker.io"
command -v git    >/dev/null 2>&1 || NEED="$NEED git"
command -v curl   >/dev/null 2>&1 || NEED="$NEED curl"
command -v age    >/dev/null 2>&1 || NEED="$NEED age"
command -v zstd   >/dev/null 2>&1 || NEED="$NEED zstd"   # comprime il backup archivio (29/08)
command -v python3 >/dev/null 2>&1 || NEED="$NEED python3"
python3 -c "import bcrypt" 2>/dev/null || NEED="$NEED python3-bcrypt"
if [ -n "$NEED" ]; then
  apt-get update -q
  # shellcheck disable=SC2086
  apt-get install -y -q $NEED ca-certificates || true
fi
systemctl enable --now docker

# 2. Compose v2 plugin — docker.io di Debian NON lo include.
#    Installo il binario ufficiale come cli-plugin (funziona con docker.io 20.10+).
if ! docker compose version >/dev/null 2>&1; then
  case "$(uname -m)" in
    x86_64)        CARCH=x86_64;  CSHA="$COMPOSE_SHA256_X86_64" ;;
    aarch64|arm64) CARCH=aarch64; CSHA="$COMPOSE_SHA256_AARCH64" ;;
    *) echo "  ERRORE: architettura $(uname -m) senza impronta per docker-compose: installalo a mano e rilancia" >&2; exit 1 ;;
  esac
  mkdir -p /usr/local/lib/docker/cli-plugins
  CTMP="$(mktemp)"
  curl -fsSL -m 300 "https://github.com/docker/compose/releases/download/${COMPOSE_VERSION}/docker-compose-linux-${CARCH}" -o "$CTMP"
  # si installa SOLO se l'impronta combacia: un binario diverso non diventa eseguibile da root
  if ! echo "${CSHA}  ${CTMP}" | sha256sum -c - >/dev/null 2>&1; then
    rm -f "$CTMP"
    echo "  ERRORE: docker-compose ${COMPOSE_VERSION} (${CARCH}) non ha l'impronta attesa: NON lo installo" >&2
    exit 1
  fi
  install -m 0755 "$CTMP" /usr/local/lib/docker/cli-plugins/docker-compose
  rm -f "$CTMP"
fi

# 2b. Hardening host — patch di sicurezza automatiche (unattended-upgrades) +
#     anti brute-force SSH (fail2ban). Era SOLO nel web-installer (engine.py):
#     chi usava deploy.sh non lo riceveva, nonostante OPS.md:5-11 dica "lo fa
#     l'installer". Allineato. NON tocca sshd_config (password/root login restano:
#     il deploy si riconnette via password — la disabilitazione è un passo manuale
#     post-install documentato in OPS.md).
#     🔴 03/08 (71d540e6): mancava la PERIODICITÀ. engine.py:309 scrive
#     /etc/apt/apt.conf.d/20auto-upgrades, qui e in setup.sh no — e senza quel file
#     unattended-upgrades resta abilitato ma la sua cadenza dipende dal default della
#     distro (Ubuntu lo porta col pacchetto, Debian lo crea con dpkg-reconfigure, che
#     nessuno dei tre lancia). ⇒ il servizio attivo e mai eseguito è peggio del servizio
#     assente: il primo si legge come protezione, il secondo si nota.
# Il re-run NON butta via la config dell'admin: 20auto-upgrades e jail.local li
# scriviamo noi alla prima installazione, ma da lì in poi sono terreno dell'admin
# (fail2ban legge jail.local, e un admin ci aggiunge le jail sue). Sovrascrivere
# incondizionato — com'era — contraddiceva l'idempotenza dichiarata: idempotente
# è rilanciare senza distruggere. Si riscrive solo ciò che è assente o ancora
# nostro; un contenuto diverso resta al suo posto e viene DETTO.
scrivi_config() { # $1=path · $2=contenuto voluto (il confronto ignora il newline finale)
  if [ ! -f "$1" ] || [ "$(cat "$1" 2>/dev/null)" = "$2" ]; then
    printf '%s\n' "$2" > "$1"
  else
    echo "  ⚠️  $1 esiste con contenuto diverso (config dell'admin?): NON lo tocco"
  fi
}
if apt-get install -y -q unattended-upgrades fail2ban >/dev/null 2>&1; then
  scrivi_config /etc/apt/apt.conf.d/20auto-upgrades \
    "$(printf 'APT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";')"
  systemctl enable --now unattended-upgrades >/dev/null 2>&1 || true
  # 🔴 `backend = systemd` NON è un dettaglio di gusto — misurato sulla VPS viva il
  #   17/08 (b82df434): fail2ban era morto **da quattro settimane**, un secondo dopo il
  #   boot, con `Have not found any log file for sshd jail`, mentre ssh ascoltava su
  #   `0.0.0.0:22`. Su Debian 12 i log di sshd stanno solo nel journal e la jail di
  #   default cerca `/var/log/auth.log`. ⇒ *la configurazione non era invecchiata:
  #   non è mai stata adatta alla distribuzione che installiamo qui.*
  scrivi_config /etc/fail2ban/jail.local \
    "$(printf '[sshd]\nenabled = true\nbackend = systemd')"
  systemctl enable --now fail2ban >/dev/null 2>&1 || true
  # ⭐ E la verifica, che prima non c'era: `enable --now` esce 0 anche se il servizio
  #   muore un istante dopo. *Un comando che attiva non è una prova che sia attivo.*
  systemctl is-active --quiet fail2ban 2>/dev/null \
    || echo "  ⚠️  fail2ban NON è attivo: ssh resta senza anti-brute-force (journalctl -u fail2ban -n 20)"
else
  # L'if senza else era un errore SILENZIOSO: apt fallisce (mirror giù, apt lock
  # tenuto da unattended-upgrades stesso, spazio finito) e l'hardening sparisce
  # senza una riga — la classe di difetto più costosa di questo repo.
  echo "  ⚠️  apt-get install unattended-upgrades fail2ban FALLITO: la macchina resta"
  echo "      SENZA patch automatiche e SENZA anti-brute-force ssh. Cura a mano:"
  echo "      apt-get update && apt-get install -y unattended-upgrades fail2ban, poi rilancia il deploy."
fi

# 3. Utente operatore (nome non collidente con utenti di sistema Debian)
if ! id "$OPERATOR_USER" >/dev/null 2>&1; then
  # uid 1000 = stesso uid dei container → nessun mismatch di ownership sui
  # bind-mount (onboarding/) e sui file del canale update. Fallback se occupato.
  if getent passwd 1000 >/dev/null; then
    useradd -m -s /bin/bash "$OPERATOR_USER"
    # Il fallback è NECESSARIO (uid 1000 occupato) ma non è gratis, e prima era
    # muto: i container girano con uid 1000 fisso, quindi i bind-mount avranno
    # owner diversi tra host e container. Chi installa deve saperlo ORA, non
    # scoprirlo da un "permission denied" dentro il gateway.
    echo "  ⚠️  uid 1000 già occupato da '$(getent passwd 1000 | cut -d: -f1)': $OPERATOR_USER nasce con un altro uid."
    echo "      I servizi girano come uid 1000: per fargli leggere i segreti, $OPERATOR_USER entra nel gruppo 1000"
    echo "      e i segreti diventano leggibili a quel gruppo (rimedio provvisorio, H102 in security/findings.yml)."
    echo "      Chi sulla macchina ha il gruppo 1000 potrà leggere i segreti di vps1777."
  else
    useradd -m -u 1000 -s /bin/bash "$OPERATOR_USER"
  fi
fi
# H102 (provvisorio): con l'operatore a un uid diverso da 1000 i servizi leggono i segreti tramite
# il gruppo 1000 (tools/permessi-servizi.sh). Vale anche se l'operatore esisteva già.
if [ "$(id -u "$OPERATOR_USER")" != 1000 ]; then
  getent group 1000 >/dev/null || groupadd -g 1000 vps1777-servizi
  usermod -aG "$(getent group 1000 | cut -d: -f1)" "$OPERATOR_USER"
fi
usermod -aG docker "$OPERATOR_USER"
# Fino alla 0.98.7 l'operatore finiva anche nel gruppo `sudo` («tutto, con la password»): non avendo
# una password non gli dava niente, ma avrebbe vanificato le regole qui sotto il giorno in cui ne
# avesse avuta una (collaudo del 23/11/2026). Quello che gli serve via sudo sta nel suo file.
# H12 — sudoers WHITELIST invece di NOPASSWD:ALL. Via sudo l'operator può
# eseguire SOLO i binari che la CLI vps1777 e gli script di install/update usano:
#   install    → CLI in /usr/local/bin, unit in /etc/systemd/system, cosign
#   systemctl  → daemon-reload, enable --now dei timer/path
#   chown      → ownership delle dir runtime (bootstrap, reclaim)
# Censiti alla fonte: ogni sudo([...]) in tools/vps1777.py usa uno di questi tre.
# ATTENZIONE: l'operator resta ROOT-EQUIVALENTE via gruppo docker (può montare /
# in un container) — vedi SECURITY.md. Questa è riduzione della superficie sudo
# (niente più `sudo bash`, `sudo cat /etc/shadow`, install pacchetti a caso),
# non de-privilegio completo.
SUDO_CMDS=""
for _b in install systemctl chown; do
  for _d in /usr/bin /bin /usr/sbin /sbin; do
    [ -x "$_d/$_b" ] && SUDO_CMDS="$SUDO_CMDS${SUDO_CMDS:+, }$_d/$_b"
  done
done
SUDOERS_FILE="/etc/sudoers.d/90-$OPERATOR_USER"
if [ -n "$SUDO_CMDS" ]; then
  _tmp_sudo="$(mktemp)"
  printf '%s ALL=(root) NOPASSWD: %s\n' "$OPERATOR_USER" "$SUDO_CMDS" > "$_tmp_sudo"
  # MAI installare un sudoers non validato (un file rotto blocca sudo per tutti).
  if visudo -cf "$_tmp_sudo" >/dev/null 2>&1; then
    install -m 0440 "$_tmp_sudo" "$SUDOERS_FILE"
    echo "SUDOERS_WHITELIST_OK"
  else
    echo "SUDOERS_INVALID"   # non installo nulla: fail-closed
  fi
  rm -f "$_tmp_sudo"
else
  echo "SUDOERS_EMPTY"
fi

echo "DOCKER=$(docker --version 2>/dev/null || echo none)"
docker compose version >/dev/null 2>&1 && echo "COMPOSE=ok" || echo "COMPOSE=MISSING"
PREP

COMPOSE_OK=$(SSH 'docker compose version >/dev/null 2>&1 && echo ok || echo no')
[ "$COMPOSE_OK" = "ok" ] || die "docker compose v2 non disponibile sulla VPS dopo l'install del plugin. Controlla la connettività a github.com."

# H12 — verifica che la whitelist sudoers sia in posizione (senza, il canale
# update dell'operator si romperebbe: la CLI usa `sudo -n`, niente prompt).
SSH "test -f /etc/sudoers.d/90-$OPERATOR_USER" 2>/dev/null \
  || warn "sudoers whitelist NON installata (vedi SUDOERS_INVALID sopra) — install/systemctl/chown via sudo falliranno per l'operator. Controlla /etc/sudoers.d/90-$OPERATOR_USER a mano."
ok "Docker + Compose v2 pronti, utente $OPERATOR_USER creato"

# ═══════════════════════════════════════════ 4. TRASFERISCI REPO
step "4/8 — Trasferisco il repo sulla VPS"

log "tar over SSH → $REMOTE_DIR..."
# La cartella di passaggio ha un nome che nessuno può preparare prima, ed è di chi entra (0700): con un nome
# fisso in /tmp un altro utente della macchina poteva farsela trovare già lì, e cambiare ciò che root esegue.
# I file vanno in una sottocartella: il tar porta i permessi del PC (da WSL anche 0777), e quella di fuori resta 0700.
XFER="$(SSH "mktemp -d /tmp/vps1777-xfer.XXXXXXXXXX" | tail -n 1)"
[[ "$XFER" =~ ^/tmp/vps1777-xfer\.[A-Za-z0-9]{10}$ ]] || die "la VPS non ha creato la cartella di passaggio (risposta: «${XFER:-vuota}»)"
# onboarding/var/releases = runtime della VPS (pending.json, state del canale
# update, bundle staged): mai sovrascritti da un re-deploy.
# `.env` idem: sulla VPS contiene i valori VIVI (TELEGRAM_OWNER_ID, TS_AUTHKEY,
# le scritture del pannello admin); un .env locale del PC (nato da un giro dev di
# compose) arriverebbe col tar e il `cp -a` sotto lo sovrascriverebbe SENZA
# backup. I valori giusti li scrive lo step 5 con set_kv, chiave per chiave.
tar --exclude='.git' --exclude='__pycache__' --exclude='*.pyc' \
    --exclude='.venv' --exclude='secrets/*.txt' --exclude='backups' \
    --exclude='onboarding' --exclude='var' --exclude='releases' \
    --exclude='.env' \
    -cf - . | PIPE_IN "mkdir '$XFER/repo' && tar -xf - -C '$XFER/repo'"
SSH "export OPERATOR_USER='$OPERATOR_USER' REMOTE_DIR='$REMOTE_DIR' XFER='$XFER'; bash -s" <<'PREP2'
set -e
install -d -o "$OPERATOR_USER" -g "$OPERATOR_USER" "$REMOTE_DIR"
cp -a "$XFER/repo/." "$REMOTE_DIR/"
chown -R "$OPERATOR_USER:$OPERATOR_USER" "$REMOTE_DIR"
# Issue #283: la lista dei tre binari messa al passo 3 (qualunque argomento) si stringe agli usi
# veri della CLI. Lo strumento si lancia dalla copia appena arrivata, che è ancora di root: non da
# quella dell'operatore. Se sudo è troppo vecchio (esce 3) resta la lista di prima, e lo si dice.
bash "$XFER/repo/tools/sudoers-operatore.sh" --installa "$OPERATOR_USER" "$REMOTE_DIR" || echo "SUDOERS_ARGOMENTI_NON_APPLICATE"
rm -rf "$XFER"
PREP2
ok "Repo in $REMOTE_DIR"
if SSH "grep -q VPS1777_OPS /etc/sudoers.d/90-$OPERATOR_USER" 2>/dev/null; then
  ok "sudo dell'operatore ristretto agli usi veri della CLI"
else
  warn "regole sudo ad argomenti vincolati NON applicate (sudo più vecchio della 1.9.10?): resta la lista dei tre binari, con qualunque argomento."
fi

# ═══════════════════════════════════════════ 5. .env + SECRETS
step "5/8 — Genero .env + secrets sulla VPS"

# Costruisco lo script di setup remoto con le variabili interpolate.
# Gira come $OPERATOR_USER dentro REMOTE_DIR.
REMOTE_SETUP=$(cat <<RSETUP
set -e
cd "$REMOTE_DIR"
# runtime dir create ORA come operatore: se le creasse Docker (bind mount)
# sarebbero root-owned e gateway/CLI non potrebbero scriverci.
# H38 — chmod 700 anche su secrets/, backups/, onboarding/ (prima solo var/).
# var/ 700 protegge per traversal anche var/snapshot/pre-update/ (creata poi
# dalla CLI, che imposta 0700 sul singolo snapshot).
mkdir -p secrets onboarding var backups releases
chmod 700 var secrets backups onboarding

gen() { python3 -c "import secrets;print(secrets.token_urlsafe(\$1))"; }

# secrets random
[ -s secrets/gateway_secret.txt ]       || { gen 24 > secrets/gateway_secret.txt; }
[ -s secrets/oauth_signing_secret.txt ] || { gen 48 > secrets/oauth_signing_secret.txt; }
# archive_desc_secret (nato 581793f, 20/07): era generato SOLO da setup.sh — le
# due vie dal PC no, e il compose lo dichiara: prima installazione su macchina
# vergine dal PC = "bind source path does not exist" e stack mai partito
# (misurato 23/08 sul primo install post-format). Stessa classe di H45: la
# cura in UNA via su tre. Lunghezza 24 come in setup.sh (gen_random 24).
[ -s secrets/archive_desc_secret.txt ]  || { gen 24 > secrets/archive_desc_secret.txt; }
# senza TG_TOKEN il ramo che scrive token+derivata non gira, ma il compose li
# dichiara con file: entrambi → la vergine morirebbe al bind (23/08, stessa
# classe di archive_desc). Qui si ASSICURA l'esistenza (vuoti = bot spento);
# se il token c'è, il ramo dedicato li sovrascrive con i valori veri.
[ -f secrets/telegram_bot_token.txt ]    || { : > secrets/telegram_bot_token.txt; chmod 600 secrets/telegram_bot_token.txt; }
[ -f secrets/telegram_webapp_secret.txt ] || { : > secrets/telegram_webapp_secret.txt; chmod 600 secrets/telegram_webapp_secret.txt; }
chmod 600 secrets/gateway_secret.txt secrets/oauth_signing_secret.txt secrets/archive_desc_secret.txt

# admin password — generata SUL PC (H16). Arriva qui come hash bcrypt (se il PC
# poteva calcolarlo) o come chiaro base64 da hashare qui. Mai come chiaro di
# ritorno. Il chiaro decodificato va in python via STDIN (builtin printf), non
# in argv.
# Dice al PC che cosa ha fatto (20/12/2026): una macchina già installata tiene la sua password, e il
# PC deve consegnare una password solo se è stata scritta qui. Senza niente da scrivere si ferma: con
# l'hash calcolato qui, scriverebbe l'impronta di una password vuota.
if [ ! -s secrets/admin_password_bcrypt.txt ]; then
  if [ -z "$ADMIN_PWD_BCRYPT_B64" ] && [ -z "$ADMIN_PWD_PLAIN_B64" ]; then echo "ADMIN_PWD_MANCANTE"; exit 1; fi
  if [ -n "$ADMIN_PWD_BCRYPT_B64" ]; then
    printf '%s' '$ADMIN_PWD_BCRYPT_B64' | base64 -d > secrets/admin_password_bcrypt.txt
  else
    printf '%s' '$ADMIN_PWD_PLAIN_B64' | base64 -d \
      | python3 -c "import bcrypt,sys; print(bcrypt.hashpw(sys.stdin.buffer.read(), bcrypt.gensalt(12)).decode())" > secrets/admin_password_bcrypt.txt
  fi
  chmod 600 secrets/admin_password_bcrypt.txt
  echo "ADMIN_PWD_SCRITTA"
else
  echo "ADMIN_PWD_TENUTA"
fi

# telegram token + chiave DERIVATA — SOLO se il token è stato fornito: un re-run
# senza TG_TOKEN non deve svuotare un token già installato (gli altri secret hanno
# la stessa guardia poche righe sopra, lui era l'unico senza). E la derivata (#61:
# è LEI che il gateway monta, non il token) qui mancava del tutto: il ramo fresh
# lasciava il file vuoto mentre il commento sopra prometteva «li sovrascrive» al
# plurale — scriveva solo il token, e la Mini App rifiutava ogni initData.
# Il token passa a python via STDIN (printf è builtin): mai in argv di processi
# esterni, dove /proc/*/cmdline lo mostrerebbe a chiunque sulla macchina.
if [ -n "$TG_TOKEN" ]; then
  printf '%s' "$TG_TOKEN" > secrets/telegram_bot_token.txt
  chmod 600 secrets/telegram_bot_token.txt
  printf '%s' "$TG_TOKEN" | python3 -c "import hmac,hashlib,sys;open('secrets/telegram_webapp_secret.txt','w').write(hmac.new(b'WebAppData',sys.stdin.buffer.read(),hashlib.sha256).hexdigest())"
  chmod 600 secrets/telegram_webapp_secret.txt
fi

# cloudflared token (se serve)
if [ -n "$CF_TOKEN" ]; then
  printf '%s' "$CF_TOKEN" > secrets/cloudflared_token.txt
  chmod 600 secrets/cloudflared_token.txt
fi

# .env
cp -n .env.example .env 2>/dev/null || true
set_kv() {   # scrive .env senza passare il valore all'argv di comandi esterni (sed/echo)
  k=\$1; v=\$2
  rest=\$(grep -v "^\${k}=" .env 2>/dev/null || true)
  ( umask 077; { [ -n "\$rest" ] && printf '%s\n' "\$rest"; printf '%s=%s\n' "\$k" "\$v"; } > .env.tmp ) && mv -f .env.tmp .env
}
set_kv ADMIN_EMAIL "$ADMIN_EMAIL"
set_kv TELEGRAM_OWNER_ID "$TG_OWNER_ID"
set_kv PUBLIC_BASE "$PUBLIC_BASE"
set_kv INGRESS_PROFILE "ingress.$INGRESS"
set_kv TS_HOSTNAME "${TS_HOSTNAME:-}"
set_kv TS_AUTHKEY "$TS_AUTHKEY"
set_kv CADDY_DOMAIN "$CADDY_DOMAIN"
set_kv CADDY_EMAIL "$CADDY_EMAIL"
set_kv VPS1777_TAG "${INSTALL_VERSION:-dev}"
set_kv VPS1777_IMAGE_BASE "${VPS1777_IMAGE_BASE:-ghcr.io/neo1777}"
# H15 — .env contiene TS_AUTHKEY (e altri valori): 600, non 644. E rimuovi
# l'eventuale orfano secrets/ts_authkey.txt (nessun compose lo consuma).
# ENV_OK è la sonda che il PC legge (grep poco sotto): non va stampata se il
# permesso non c'è davvero — il chmod sopprime il proprio errore due volte,
# quindi lo stato si chiede al file, non al comando (#66).
chmod 600 .env 2>/dev/null || true
if [ "\$(stat -c %a .env 2>/dev/null)" != "600" ]; then echo "ENV_PERM_FALLITO"; exit 1; fi
rm -f secrets/ts_authkey.txt
echo "ENV_OK"
RSETUP
)

# Lo script (con i segreti interpolati) viaggia via STDIN di `bash -s`, MAI
# come argv di `bash -lc` (dove `ps` lo mostrerebbe a ogni utente locale).
OUT=$(printf '%s\n' "$REMOTE_SETUP" | SSH "sudo -u $OPERATOR_USER bash -s")
grep -q ADMIN_PWD_MANCANTE <<<"$OUT" && die "La VPS doveva scrivere la password admin ma non ne ha ricevuta nessuna (la credeva già presente): non ho scritto né la password né il .env. Rilancia ./deploy.sh: se la password manca, questa volta la genera."
grep -q ENV_OK <<<"$OUT" || { echo "$OUT"; die "Setup .env/secrets fallito"; }
# H16 — la password NON torna più dalla VPS: l'abbiamo generata sul PC, la
# mostriamo da qui. GENERATED_PWD serve al riepilogo/UI installer (righe locali).
GENERATED_PWD=""
ok ".env + secrets generati (.env 600, dir sensibili 700)"
if grep -q ADMIN_PWD_SCRITTA <<<"$OUT"; then
  [ "$GEN_PWD" = "auto" ] && GENERATED_PWD="$ADMIN_PWD_PLAIN"
  if [ -n "$GENERATED_PWD" ]; then
    consegna_password "$GENERATED_PWD"
  fi
elif grep -q ADMIN_PWD_TENUTA <<<"$OUT"; then
  # la domanda di prima non l'aveva vista (permessi, sudo assente): la password di qui NON è stata scritta
  [ "$GEN_PWD" = "tenuta" ] || warn "La VPS aveva già una password admin e l'ha tenuta: quella generata o indicata qui NON è stata scritta. Usa quella di prima (per cambiarla, sulla VPS: ./tools/rotate-secret.sh admin_password)."
fi

# ═══════════════════════════════════════════ 6. IMMAGINI + UP
step "6/8 — Immagini + avvio stack"

# FEATURE OPZIONALI DICHIARATE (stato voluto). Default: backup + auto-update SICURO.
# Le stesse le legge la CLI (vps1777.py enabled_features) da VPS1777_FEATURES in .env:
# così install, update e rollback riproducono SEMPRE le stesse feature — è il fix del
# difetto per cui un reinstall/update lasciava cadere gli opt-in ops.* in silenzio.
FEATURES="${VPS1777_FEATURES:-backup,autoupdate}"
# Gli spazi si tolgono PRIMA dei case-match: la CLI (enabled_features) fa strip di
# ogni voce, questi `case ",$FEATURES," in *,x,*` no — con "backup, autoupdate"
# la CLI accendeva l'auto-update e il deploy non abilitava il timer: due letture
# divergenti dello stesso valore, la peggiore forma di disaccordo.
FEATURES="$(printf '%s' "$FEATURES" | tr -d '[:blank:]')"
OPS_FILES=""; OPS_PROFILES=""
case ",$FEATURES," in *,backup,*)     OPS_FILES="$OPS_FILES -f compose.ops.backup.yaml";    OPS_PROFILES="$OPS_PROFILES --profile ops.backup";;    esac
case ",$FEATURES," in *,portainer,*)  OPS_FILES="$OPS_FILES -f compose.ops.portainer.yaml"; OPS_PROFILES="$OPS_PROFILES --profile ops.portainer";; esac
# watchtower: TOLTA nella 0.67.0 (immagine archiviata a monte). Qui, a differenza di
# setup.sh, la si toglie anche dal valore: le righe sotto PERSISTONO $FEATURES nel .env
# della VPS, e scriverci una feature che non esiste più sarebbe dichiarare il falso.
# WATCHTOWER_DICHIARATA tiene la memoria per il referto finale.
WATCHTOWER_DICHIARATA=0
case ",$FEATURES," in *,watchtower,*)
  WATCHTOWER_DICHIARATA=1
  FEATURES="$(printf '%s' ",$FEATURES," | sed 's/,watchtower,/,/g; s/^,//; s/,$//')"
  # Se era l'unica, il valore resta VUOTO — e vuoto qui vale «i default» (`:-` sopra),
  # nella CLI «tutto spento»: `none` è la forma che i due leggono allo stesso modo.
  [ -n "$FEATURES" ] || FEATURES=none
  warn "VPS1777_FEATURES conteneva watchtower: feature RIMOSSA nella 0.67.0 (immagine archiviata a monte). La ignoro e non la riscrivo nel .env della VPS. L'aggiornamento automatico sicuro è la feature autoupdate (timer vps1777-auto-update).";;
esac
# caddy-dns01 (01/10/2026): overlay SENZA profilo proprio — ridefinisce il servizio `caddy`
# del profilo ingress.caddy. Con un altro ingresso si AVVISA e si prosegue senza (la CLI
# invece rifiuta). Il token questo installer non lo chiede: se sulla VPS non c'è già,
# Caddy parte in HTTP-01 e lo si dice, invece di far fallire lo `up` su un secret assente.
case ",$FEATURES," in *,caddy-dns01,*)
  if [ "$INGRESS" != "caddy" ]; then
    warn "VPS1777_FEATURES contiene caddy-dns01, che vale solo con l'ingresso caddy (qui: $INGRESS): la ignoro. Toglila dal .env della VPS — vps1777 update la RIFIUTA finché c'è."
  elif [ "${DEV_BUILD:-0}" = "1" ]; then
    warn "caddy-dns01 non si costruisce in build locale (compose.build.yaml non la conosce): Caddy parte in HTTP-01."
  elif ! SSH "sudo -u $OPERATOR_USER bash -lc 'test -s $REMOTE_DIR/secrets/cf_api_token.txt'"; then
    warn "caddy-dns01 dichiarata ma sulla VPS manca secrets/cf_api_token.txt: Caddy parte in HTTP-01. Mettilo (docs/SECRETS.md) e ricrea caddy: docs/INGRESS.md §DNS-01."
  else
    OPS_FILES="$OPS_FILES -f compose.ops.caddy-dns01.yaml"
  fi;;
esac

# Persisto lo stato dichiarato in .env: la CLI (vps1777.py enabled_features) lo legge,
# così `vps1777 update`/`rollback` ricostruiscono lo stack con le STESSE feature — un
# update non spegne più il backup, e un reinstall lo riaccende senza doverlo ricordare.
# `A && B || C` NON è if-then-else: se il comando riesce ma `ok` fallisce, parte
# anche il `warn`. Qui `ok` è un printf e in pratica non fallisce — ma la forma
# inganna chi legge, ed è la stessa che oggi ha nascosto un difetto altrove.
if SSH "sudo -u $OPERATOR_USER bash -lc 'cd $REMOTE_DIR && (grep -q ^VPS1777_FEATURES= .env && sed -i \"s|^VPS1777_FEATURES=.*|VPS1777_FEATURES=$FEATURES|\" .env || echo VPS1777_FEATURES=$FEATURES >> .env)'"; then
  ok "Stato feature dichiarato in .env: $FEATURES"
else
  warn "non ho scritto VPS1777_FEATURES in .env"
fi

# ── Chiave age per il backup cifrato (solo se 'backup' è dichiarato) ──────────
# Il backup cifra con age; la chiave PRIVATA deve stare sul TUO PC, mai sulla VPS
# (H26). L'installer la allestisce per te — (i) di default: genera la coppia SUL PC,
# manda alla VPS solo il recipient pubblico, ti salva la privata qui. (ii) chi vuole
# la propria: AGE_RECIPIENT=age1... salta la generazione. Mai silenzioso: se manca,
# lo dice — un backup che non cifra è la perdita silenziosa applicata ai tuoi dati.
case ",$FEATURES," in *,backup,*)
  if SSH "sudo -u $OPERATOR_USER bash -lc 'cd $REMOTE_DIR && grep -q ^age1 tools/age-recipients.txt 2>/dev/null'"; then
    ok "Backup: recipient age già presente sulla VPS (lascio com'è)"
    AGE_STATE="ok (già presente)"
  elif [ -n "${AGE_RECIPIENT:-}" ]; then
    SSH "sudo -u $OPERATOR_USER bash -lc 'cd $REMOTE_DIR && printf %s\\\\n \"$AGE_RECIPIENT\" > tools/age-recipients.txt'" \
      && { ok "Backup: recipient age impostato (fornito da te — opzione ii)"; AGE_STATE="ok (fornito)"; } \
      || AGE_STATE="ERRORE scrittura recipient"
  elif command -v age-keygen >/dev/null 2>&1; then
    AGE_KEY_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/vps1777"
    mkdir -p "$AGE_KEY_DIR" && chmod 700 "$AGE_KEY_DIR"
    AGE_KEY_FILE="$AGE_KEY_DIR/age-key.txt"
    # Una chiave CLASSICA, chiesta per nome: dalla 1.4 `age-keygen` ne crea di default una ibrida, che
    # l'`age` di Debian 12 e 13 e di Ubuntu 24.04 non conosce (misurato il 22/12/2026), e il backup che
    # precede ogni update si fermerebbe. È un passaggio, non la forma giusta: quella ibrida è più robusta,
    # e si accende quando anche quel backup avrà age ≥ 1.3 (SECURITY.md, «Limiti crittografici»). Un age-keygen più vecchio non ha l'opzione: il secondo comando.
    [ -f "$AGE_KEY_FILE" ] || { { age-keygen -pq=false -o "$AGE_KEY_FILE" || age-keygen -o "$AGE_KEY_FILE"; } >/dev/null 2>&1 && chmod 600 "$AGE_KEY_FILE"; }
    AGE_PUB="$(age-keygen -y "$AGE_KEY_FILE" 2>/dev/null || true)"
    if [ -n "$AGE_PUB" ]; then
      SSH "sudo -u $OPERATOR_USER bash -lc 'cd $REMOTE_DIR && printf %s\\\\n \"$AGE_PUB\" > tools/age-recipients.txt'" \
        && { ok "Backup: chiave age generata SUL PC (opzione i). Recipient pubblico sulla VPS."; \
             warn "  → CHIAVE PRIVATA age SOLO qui: $AGE_KEY_FILE — SALVALA, senza non ripristini i backup."; \
             AGE_STATE="ok (generata sul PC → $AGE_KEY_FILE)"; } \
        || AGE_STATE="ERRORE invio recipient"
    else
      warn "Backup: age-keygen ha fallito — imposta tools/age-recipients.txt a mano o passa AGE_RECIPIENT=age1..."
      AGE_STATE="MANCANTE (age-keygen fallito)"
    fi
  else
    warn "Backup ABILITATO ma manca la chiave age: installa 'age' sul PC e rilancia, oppure AGE_RECIPIENT=age1..."
    warn "  → Finché manca, il container backup gira ma i backup delle 03:00 FALLISCONO."
    AGE_STATE="MANCANTE (installa age o passa AGE_RECIPIENT)"
  fi
  ;;
  *) AGE_STATE="n/d (backup non attivo)";;
esac

# Per tailscale (host-mode) l'esposizione la gestisce GATEWAY_BIND, NON
# compose.onboarding (che pubblicherebbe una 2ª porta in conflitto sulla :8080).
if [ "$INGRESS" = "tailscale" ]; then
  COMPOSE_CMD="docker compose -f compose.yaml -f compose.ingress.tailscale.yaml$OPS_FILES --profile ingress.tailscale$OPS_PROFILES"
else
  COMPOSE_CMD="docker compose -f compose.yaml -f compose.ingress.${INGRESS}.yaml -f compose.onboarding.yaml$OPS_FILES --profile ingress.${INGRESS}$OPS_PROFILES"
fi
# I servizi che leggono PUBLIC_BASE (compose.yaml, GATEWAY_PUBLIC_BASE): quando cambia
# vanno ricreati TUTTI, non il solo gateway — il bot teneva l'URL vecchio della Mini
# App. Stessa lista di SERVIZI_PUBLIC_BASE in installer/engine.py, e
# tools/tests/test_public_base_ricrea_chi_lo_legge.py la confronta con compose.yaml.
SERVIZI_PUBLIC_BASE="gateway nb1777-mcp nb1777-bot"
if [ "$DEV_BUILD" = "1" ]; then
  # build locale: aggiunge l'overlay compose.build.yaml (solo dev/fallback)
  COMPOSE_CMD_BUILD="${COMPOSE_CMD/--profile/-f compose.build.yaml --profile}"
  SSHT "sudo -u $OPERATOR_USER bash -lc 'cd $REMOTE_DIR && $COMPOSE_CMD_BUILD up -d --build'" \
    || die "docker compose up (build locale) fallito"
  ok "Stack avviato (build locale — dev)"
else
  SSHT "sudo -u $OPERATOR_USER bash -lc 'cd $REMOTE_DIR && $COMPOSE_CMD pull && bash tools/permessi-servizi.sh . && $COMPOSE_CMD up -d'" \
    || die "docker compose pull/up fallito"
  ok "Stack avviato (immagini v$INSTALL_VERSION pullate — niente build in produzione)"
fi

# ── Canale di aggiornamento: CLI vps1777 + unit systemd (idempotente)
# Le unit vengono installate TUTTE (glob), incluse le due dell'auto-update sicuro
# (vps1777-auto-update.{service,timer}); il timer si ABILITA solo se `autoupdate`
# è nello stato dichiarato (default sì). È l'alternativa gestita a Watchtower.
log "Installo il canale di aggiornamento (CLI + timer + path unit)..."
ENABLE_UNITS="vps1777-check-update.timer vps1777-update.path vps1777-secrets-check.timer vps1777-ingest.path"
case ",$FEATURES," in *,autoupdate,*) ENABLE_UNITS="$ENABLE_UNITS vps1777-auto-update.timer";; esac
# stessa ragione della riga più su: `A && B || C` non è if-then-else.
if SSH "install -m755 $REMOTE_DIR/tools/vps1777.py /usr/local/bin/vps1777 \
  && for u in $REMOTE_DIR/systemd/vps1777-*; do case \"\$u\" in *.service|*.timer|*.path) sed -e \"s|@OPERATOR_USER@|$OPERATOR_USER|g\" -e \"s|@OPERATOR_HOME@|/home/$OPERATOR_USER|g\" -e \"s|@REPO@|$REMOTE_DIR|g\" \"\$u\" | install -m644 /dev/stdin /etc/systemd/system/\$(basename \"\$u\");; esac; done \
  && systemctl daemon-reload \
  && systemctl enable --now $ENABLE_UNITS"; then
  ok "Canale update attivo: \`vps1777 update\` + pulsante admin + check giornaliero + check giornaliero scadenze secret"
else
  warn "Setup canale update fallito — installalo dopo con tools/bootstrap.sh"
fi
SSH "sudo -u $OPERATOR_USER bash -lc 'cd ~/vps1777 && /usr/local/bin/vps1777 check || true'" >/dev/null 2>&1 || true

log "Stato container:"
SSH "sudo -u $OPERATOR_USER bash -lc 'cd $REMOTE_DIR && $COMPOSE_CMD ps'" || true

# ── Tailscale SULL'HOST (no container): install + up + serve + funnel verso
#    il gateway su 127.0.0.1:8080. Niente sidecar → niente containerboot/netns.
if [ "$INGRESS" = "tailscale" ] && [ -n "$TS_AUTHKEY" ]; then
  log "Tailscale: installo sull'host + Funnel..."
  ts_installa_dal_repository || true
  SSH "systemctl enable --now tailscaled" >/dev/null 2>&1 || true
  # authkey via STDIN → file temporaneo → --authkey=file: (mai in argv/ps)
  printf %s "$TS_AUTHKEY" | SSH "umask 077; f=\$(mktemp); cat > \"\$f\"; tailscale up --authkey=file:\"\$f\" --hostname='${TS_HOSTNAME:-vps1777}' --accept-dns=false --reset; r=\$?; rm -f \"\$f\"; exit \$r" >/dev/null 2>&1 || warn "tailscale up fallito"
  sleep 5
  TS_URL="$(SSH "tailscale status --json 2>/dev/null | python3 -c \"import sys,json;d=json.load(sys.stdin);n=d.get('Self',{}).get('DNSName','').rstrip('.');print('https://'+n if n else '')\" 2>/dev/null" || echo "")"
  if [[ "$TS_URL" =~ ^https://[A-Za-z0-9.-]+\.ts\.net$ ]]; then
    PUBLIC_BASE="$TS_URL"
    SSH "tailscale serve reset" >/dev/null 2>&1 || true
    SSH "tailscale funnel --bg --https=443 http://127.0.0.1:8080" >/dev/null 2>&1 || true
    SSH "tailscale cert ${TS_URL#https://}" >/dev/null 2>&1 || true
    if ! { printf '%s\n' "$SET_KV_REMOTO" "set_kv PUBLIC_BASE '$TS_URL'" | SSH "sudo -u $OPERATOR_USER bash -s" \
           && SSH "sudo -u $OPERATOR_USER bash -lc 'cd ~/vps1777 && bash tools/permessi-servizi.sh . && $COMPOSE_CMD up -d $SERVIZI_PUBLIC_BASE'" >/dev/null 2>&1; }; then
      warn "PUBLIC_BASE non scritto o servizi non ricreati: gateway e bot possono avere ancora l'URL di prima."
    fi
    # 🔴 LA CONFERMA DA FUORI MANCAVA PROPRIO QUI (22/11/2026). Il ramo `--apply` e
    #   installer/engine.py la fanno dal 02/08; questo, che è il percorso principale, stampava
    #   «Funnel HTTPS attivo» dopo tre comandi con `|| true` e l'output scartato, e senza
    #   fallback: se il Funnel non portava i byte l'utente restava con un verde e senza accesso.
    if funnel_confermato_da_qui "$TS_URL"; then
      ok "Funnel HTTPS attivo (confermato da questo PC): $TS_URL"
    else
      warn "Funnel CONFIGURATO sulla VPS ma NON raggiungibile da qui: $FUNNEL_PERCHE"
      warn "  → se il certificato è appena stato emesso può servire qualche minuto."
      warn "  → controlla: login.tailscale.com/admin/dns (MagicDNS + HTTPS) e"
      warn "    Access Controls (nodeAttr «funnel»), poi riapri $TS_URL."
      if printf '%s\n' "$SET_KV_REMOTO" "set_kv GATEWAY_BIND 0.0.0.0" | SSH "sudo -u $OPERATOR_USER bash -s" \
         && SSH "sudo -u $OPERATOR_USER bash -lc 'cd ~/vps1777 && bash tools/permessi-servizi.sh . && $COMPOSE_CMD up -d gateway'" >/dev/null 2>&1; then
        warn "Apro la porta 8080 (HTTP) come fallback: il Funnel non ha risposto."
        warn "  → quando il Funnel risponde, richiudila sulla VPS con: vps1777 porta --chiudi"
      else
        warn "NON sono riuscito ad aprire il fallback :8080 — la VPS può restare irraggiungibile."
      fi
    fi
    ts_wipe_authkey   # up riuscito: la key monouso non serve più (H15)
  else
    warn "URL Tailscale non ricavato — controlla key/prerequisiti (MagicDNS+HTTPS+nodeAttr funnel)."
  fi
fi

# ═══════════════════════════════════════════ 7. REBOOT TEST
step "7/8 — Riavvio VPS per verificare che tutto riparta al boot"

# VPS1777_SALTA_RIAVVIO=1: dove la macchina non può riavviarsi senza perdere chi sta installando
# (il runner della CI che prova il rollback, STA-06). Il referto finale lo dice: «NON ESEGUITO».
if [ "${VPS1777_SALTA_RIAVVIO:-0}" = "1" ]; then
  warn "Riavvio di prova SALTATO su richiesta (VPS1777_SALTA_RIAVVIO=1): la ripartenza al boot NON è verificata."
  REBOOT_TEST="NON ESEGUITO (saltato con VPS1777_SALTA_RIAVVIO=1)"
elif confirm "Riavvio la VPS ora? (verifica auto-start dei container)"; then
  log "Reboot in corso..."
  SSH 'nohup reboot >/dev/null 2>&1 &' || true
  sleep 5
  log "Attendo che la VPS torni su (max 120s)..."
  back=0
  for i in $(seq 1 24); do
    sleep 5
    if SSH 'echo up' >/dev/null 2>&1; then back=1; break; fi
    printf '.' >&2
  done
  echo >&2
  if [ "$back" = "1" ]; then
    ok "VPS tornata online"
    log "Attendo 20s che Docker risollevi i container..."
    sleep 20
    log "Stato container dopo reboot:"
    # 🔴 `-a` NON è cosmetico: senza, `compose ps` mostra SOLO i container vivi
    #   («-a, --all  Show all stopped containers», verificato sul binario). Cioè
    #   proprio i morti — l'unica cosa che questo passo cerca — restavano fuori
    #   dalla tabella, e la tabella corta somigliava a una tabella sana.
    SSH "sudo -u $OPERATOR_USER bash -lc 'cd $REMOTE_DIR && $COMPOSE_CMD ps -a'" || true
    # ── L'ESITO SI CALCOLA, NON SI GUARDA. Prima di oggi qui c'era solo la `ps`
    #    qui sopra con `|| true`: l'output non era letto da NULLA — nessun grep,
    #    nessuna variabile, nessun exit — e i tre esiti (container morti / VPS mai
    #    tornata / reboot rifiutato) finivano tutti sulla stessa riga «8/8 Fatto»
    #    col riquadro verde. Un passo che si chiama «verifica» e non conclude è
    #    un'osservazione travestita da cancello.
    # 🔑 Tre stati, come le prove empiriche: ok · FALLITO · NON CONCLUSO. Il terzo
    #    esiste perché «non ho potuto guardare» non è «non c'è niente».
    attesi="$(SSH "sudo -u $OPERATOR_USER bash -lc 'cd $REMOTE_DIR && $COMPOSE_CMD ps --services'" 2>/dev/null | tr -d '\r')"; rc_a=$?
    su="$(SSH "sudo -u $OPERATOR_USER bash -lc 'cd $REMOTE_DIR && $COMPOSE_CMD ps --services --filter status=running'" 2>/dev/null | tr -d '\r')"; rc_s=$?
    if [ "$rc_a" != "0" ] || [ "$rc_s" != "0" ] || [ -z "$attesi" ]; then
      # NON è un PASS e NON è un FAIL: l'elenco non ha risposto, quindi non so.
      REBOOT_TEST="NON CONCLUSO (non ho potuto elencare i servizi sulla VPS)"
      warn "Reboot test: $REBOOT_TEST — l'auto-start NON è stato verificato."
    else
      giu=""
      # `su` viene da `ps --services`: è separato da NEWLINE, e il match qui sotto
      # cerca `*" $s "*`, cioè spazi. Prima si usava `$(echo $su)` non quotato, che
      # collassava i newline per word splitting — funzionava, ma shellcheck lo
      # bocciava (SC2116 + SC2086) e ha reso rossa la CI.
      # ⚠️ Il suggerimento del linter — `echo "$su"` — AVREBBE ROTTO LA LOGICA: con
      # le virgolette i newline restano, il pattern non combacia più e **tutti** i
      # servizi risulterebbero giù. Applicare un fix di lint alla lettera, qui,
      # trasformava un warning di stile in un falso allarme su ogni deploy.
      # 🛡️ La conversione è esplicita, quotata, e si fa UNA volta invece che a ogni
      # giro: dice cosa succede ai newline invece di lasciarlo a un effetto laterale.
      su_sp=" $(printf '%s' "$su" | tr '\n' ' ') "
      for s in $attesi; do
        case "$su_sp" in *" $s "*) ;; *) giu="$giu $s";; esac
      done
      if [ -n "${giu# }" ]; then
        # ⚠️ I NOMI, non un contatore: un numero non si può spuntare, una lista sì.
        REBOOT_TEST="FALLITO — NON ripartiti al boot:${giu}"
        warn "Reboot test: $REBOOT_TEST"
        warn "  → manca restart:unless-stopped su quel servizio, o un volume non rimonta al boot."
      else
        REBOOT_TEST="ok (tutti i servizi ripartiti al boot)"
        ok "Reboot test: $REBOOT_TEST"
      fi
    fi
  else
    REBOOT_TEST="NON CONCLUSO (VPS non raggiungibile dopo 120s)"
    warn "VPS non ancora raggiungibile dopo 120s — controlla manualmente."
    warn "  → il test di auto-start NON ha potuto concludere: non sai se i container sono ripartiti."
  fi
else
  REBOOT_TEST="NON ESEGUITO (reboot rifiutato)"
  log "Reboot saltato. Test auto-start non eseguito."
fi

# La sonda dall'host, di nuovo, ADESSO che l'ingresso è configurato e la macchina è ripartita:
# il primo `vps1777 check` (passo del canale di aggiornamento) gira prima che Tailscale sia
# installato e che PUBLIC_BASE esista, e ciò che scrive resterebbe nel pannello fino al
# controllo di domani (visto su una macchina di prova, 12/12/2026).
SSH "sudo -u $OPERATOR_USER bash -lc 'cd ~/vps1777 && /usr/local/bin/vps1777 check || true'" >/dev/null 2>&1 || true

# ═══════════════════════════════════════════ 8. RIEPILOGO
step "8/8 — Fatto"

GATEWAY_SECRET=$(SSH "sudo -u $OPERATOR_USER cat $REMOTE_DIR/secrets/gateway_secret.txt" 2>/dev/null || echo "<SECRET>")

# Righe machine-readable. L'installer grafico di oggi non le legge (passa da
# installer/engine.py); restano per chi automatizza deploy.sh. La password admin NON c'è
# più (H75): chi legge questo output è spesso un programma, e il chiaro finiva nei log.
echo "RESULT_URL=${PUBLIC_BASE:-http://$VPS_IP:8080}"
# H77: il segreto si consegna come la password di H75. Fuori da un terminale la riga
# diventa RESULT_SECRET_FILE (il file 600 col segreto e le URL dei connettori).
if [ "$GATEWAY_SECRET" = "<SECRET>" ]; then
  GW_SEGRETO_MOSTRATO="<SECRET>"; GW_SEGRETO_FILE=""
else
  consegna_gateway_secret "$GATEWAY_SECRET" "${PUBLIC_BASE:-http://$VPS_IP:8080}"
fi
if [ -n "$GW_SEGRETO_FILE" ]; then
  echo "RESULT_SECRET_FILE=$GW_SEGRETO_FILE"
else
  echo "RESULT_SECRET=$GW_SEGRETO_MOSTRATO"
fi
echo "RESULT_ADMIN_EMAIL=$ADMIN_EMAIL"
echo "RESULT_SETUP_URL=${PUBLIC_BASE:-http://$VPS_IP:8080}/admin/setup"
echo "RESULT_INGRESS=$INGRESS"
echo "RESULT_FEATURES=${FEATURES:-}"
echo "RESULT_AGE=${AGE_STATE:-n/d}"
echo "RESULT_REBOOT=${REBOOT_TEST:-n/d (passo 7 non raggiunto)}"

# ── Referto feature: l'ASSENZA PARLA (mai più muta come Watchtower/backup). Ogni
#    feature dichiarata è stampata ON/OFF; un OFF non richiesto lo VEDI, non lo scopri
#    dopo mesi. È il canary del tokenizer applicato all'installer.
_feat() { case ",${FEATURES:-}," in *",$1,"*) printf ON;; *) printf OFF;; esac; }
# (27/09, audit della doc) Qui c'era «riprodotto a ogni update e reinstall», e il timer
#   dell'auto-update non lo era. Dal 29/09 update e rollback lo riallineano allo stato
#   dichiarato (allinea_timer_autoupdate in tools/vps1777.py): la frase torna vera per tutte.
printf '\n%b\n' "${C_B}  ═══ FEATURE (stato dichiarato — riprodotto da ogni reinstall, update e rollback) ═══${C_R}"
printf '    backup notturno    : %s\n' "$(_feat backup)"
printf '    auto-update sicuro : %s%s\n' "$(_feat autoupdate)" \
  "$([ "${WATCHTOWER_DICHIARATA:-0}" = 1 ] && printf '  (⚠ watchtower era dichiarata: rimossa nella 0.67.0, ignorata)')"
printf '    portainer          : %s\n' "$(_feat portainer)"
printf '    chiave age (backup): %s\n' "${AGE_STATE:-n/d}"
# L'ESITO DEL PASSO 7 STA QUI, accanto alle feature, per la stessa ragione scritta
# sopra: un test che non ha concluso lo VEDI ora, non lo scopri al primo reboot vero.
printf '    reboot / auto-start: %s\n' "${REBOOT_TEST:-n/d (passo 7 non raggiunto)}"

# COME si apre il pannello: dipende da DOVE è legata la porta, e da oggi il default
# è il loopback (compose.onboarding.yaml). Dire «apri http://IP:8080» quando la porta
# NON è più su 0.0.0.0 manderebbe l'utente contro un rifiuto di connessione, e la
# lettura naturale sarebbe «il deploy è fallito». L'istruzione si costruisce qui, dal
# valore vero, invece di essere una riga fissa che descrive un mondo passato.
if [ "$INGRESS" = "tailscale" ]; then
  ISTR_PANNELLO=" (via Funnel, appena Tailscale è attivo):
        ${C_OK}${PUBLIC_BASE:-https://<nome>.ts.net}/admin/setup${C_R}"
elif [ "${ONBOARDING_BIND:-127.0.0.1}" = "127.0.0.1" ]; then
  ISTR_PANNELLO=" — la porta NON è aperta su Internet (scelta: sta sul loopback).
     Apri un tunnel SSH dal TUO computer:
        ${C_OK}ssh -L 8080:127.0.0.1:8080 $VPS_USER@$VPS_IP${C_R}
     e poi, sempre dal tuo computer:
        ${C_OK}http://127.0.0.1:8080/admin/setup${C_R}
     ⚠️ Serve la porta aperta davvero? \`ONBOARDING_BIND=0.0.0.0\` la rimette su tutte
        le interfacce — ma il pannello e il login viaggiano in HTTP: password e
        sessione admin passano in chiaro sulla rete finché non c'è HTTPS."
else
  ISTR_PANNELLO=" (porta aperta su TUTTE le interfacce — ONBOARDING_BIND=${ONBOARDING_BIND}):
        ${C_OK}http://$VPS_IP:8080/admin/setup${C_R}
     ⚠️ In HTTP: password e sessione admin passano in chiaro finché non c'è HTTPS.
        Finito il setup, rilancia senza ONBOARDING_BIND per richiudere la porta."
fi

cat <<DONE2

${C_B}${C_OK}╔═══════════════════════════════════════════════════════════════╗
║   ✅ vps1777 deployato — ora finisci dal PANNELLO web          ║
╚═══════════════════════════════════════════════════════════════╝${C_R}

  ${C_B}Ingress:${C_R} $INGRESS    ${C_B}Repo:${C_R} $REMOTE_DIR
  ${C_B}Admin:${C_R} email $ADMIN_EMAIL  (password: vedi sopra/password manager)

  ${C_B}═══ COMPLETA DAL PANNELLO (più due comandi da questo PC) ═══${C_R}

  1. ${C_B}Apri il pannello${C_R}${ISTR_PANNELLO}
     Login con email + password admin.

  2. ${C_B}Nel pannello inserisci${C_R}:
        • Tailscale auth-key  (solo con ingress Tailscale: da login.tailscale.com/admin/settings/keys)
        • Token bot Telegram + Owner ID  (opzionale)
        • Carica il profilo NotebookLM  (tar.gz di profiles/default/, bottone dedicato)
     Clicca ${C_B}Salva configurazione${C_R}.

  3. ${C_B}Applica${C_R} — da questo PC, nella cartella del repo:
        ${C_OK}./deploy.sh --apply${C_R}
     Attiva Tailscale e verifica il Funnel, imposta l'URL, riavvia i
     servizi. Stampa l'URL HTTPS finale.

  4. ${C_B}Connector claude.ai${C_R}: <URL>/$GW_SEGRETO_MOSTRATO/archive/mcp  (e /nb1777/mcp)

  5. ${C_B}Verifica DA FUORI${C_R} — da questo PC, che è già fuori (dopo il passo 3,
     con l'URL HTTPS che \`--apply\` stampa; adesso l'URL è quello qui sotto):
        ${C_OK}./tools/collaudo-da-fuori.sh ${PUBLIC_BASE:-http://$VPS_IP:8080}${C_R}
     Quattro domande, e un «non ho potuto guardare» che non è un verde.

  ${C_D}Amministrazione: ssh $VPS_USER@$VPS_IP → sudo -u $OPERATOR_USER -i → cd vps1777${C_R}

DONE2
