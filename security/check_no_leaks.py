#!/usr/bin/env python3
"""Gate anti-leak: fallisce se nel repo entra roba che online non ci può stare.

Perché esiste
-------------
Il `.gitignore` non basta, per due motivi precisi:
  1. non ferma `git add -f`, e soprattutto
  2. non fa NULLA per un file già tracciato — una volta dentro, è dentro.
Serve un controllo che giri a ogni PR e dica "no" prima del merge, non dopo.

Il vettore vero, quello che ci ha morso: gli **export di sessione** (il transcript
di una chat di lavoro, `AAAA-MM-GG-HHMMSS-<slug>.txt`). Non sembrano segreti — sono
`.txt` con un nome innocuo — ma dentro ci passa tutto ciò che si è detto lavorando:
password incollate, IP, path locali, dati personali. È il file più pericoloso del
repo proprio perché non ha l'aria di esserlo.

Due regole
----------
  R1  nessun file tracciato con la forma di un export di sessione;
  R2  nessun materiale credenziale VERO dentro i file tracciati.

R2 distingue il **segnaposto** dal **materiale**: la doc deve poter scrivere
`tskey-auth-...` per spiegare cosa incollare. Un gate che grida al lupo sui
segnaposto viene disattivato in una settimana, e allora non protegge più niente.
Per questo i pattern pretendono lunghezza e alfabeto reali, non i puntini.

Output
------
Riporta **dove**, mai **cosa**. I log della CI di un repo pubblico sono pubblici:
un guardiano che stampa il segreto che ha trovato lo pubblica lui stesso.

Uso:  python3 security/check_no_leaks.py     (exit 1 = trovato qualcosa)
Stdlib only, come il resto di security/.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

# ── R1 — roba che per natura non appartiene al repo ───────────────────────────
# a) `/export` di Claude Code produce: 2026-07-14-084038-<slug-della-prima-riga>.txt
#    La forma è nel NOME, non nell'estensione: lo stesso transcript salvato come .md
#    o .html è lo stesso file (fino alla 0.67.0 la regola guardava solo .txt).
SESSION_EXPORT = re.compile(r"(^|/)\d{4}-\d{2}-\d{2}-\d{6}-[^/]+$")

# b) I transcript di sessione veri e propri: stessa classe degli export (la
#    conversazione integrale, password incollate comprese). Su una macchina di
#    lavoro ne girano a centinaia: la probabilità che uno finisca in un `add`
#    non è teorica.
SESSION_JSONL = re.compile(r"\.jsonl$")

# c) Database. Un `archive.db` committato per sbaglio non è "un file grosso": è
#    l'intero archivio — decine di migliaia di messaggi — in un oggetto solo.
#    Sono dati di un'installazione, non del progetto: non entrano, punto.
DATABASE = re.compile(r"\.(db|sqlite3?)(-wal|-shm)?$")

# Unica via d'uscita, stretta di proposito: una fixture di test piccola può
# essere un .jsonl legittimo. Un transcript vero non ci sta dentro il tetto.
FIXTURE_DIR = re.compile(r"(^|/)tests?/(fixtures?|data)/")
FIXTURE_MAX_BYTES = 64 * 1024

# d) I file che contengono materiale credenziale PER MESTIERE — cioè NOSTRO.
# 🔴 IL BUCO CHE QUESTA REGOLA CHIUDE, ed era il più grave del gate: R2 riconosce
# formati di TERZI (auth-key Tailscale, token BotFather, chiave age, PEM, DSN) e i
# nostri segreti non hanno un formato — `secrets.token_urlsafe` produce base64
# casuale, e `admin_password_bcrypt` un hash. **Misurato: zero match su tutti e
# quattro**, mentre la controprova (una tskey vera) fa match. ⇒ un
# `git add -f secrets/oauth_signing_secret.txt` passava il gate con ✓ ed exit 0,
# e quella chiave firma i token admin e miniapp.
# ⭐ Perché mancava: R1 conosceva tre forme di NOME FILE (export, jsonl, db), tutte
# riconoscibili da una regex sul nome. `secrets/` è una CARTELLA — forma diversa,
# e il presidio non c'era arrivato. *Il presidio segue la forma del dato, non il
# rischio.*
# 📌 La lista rispecchia `PROTECTED_PREFIXES` di `tools/vps1777.py` («i path che il
# sync NON tocca MAI»), ma NON è la stessa cosa e non si copia alla cieca: quella
# risponde a «cosa non sovrascrivere», questa a «cosa non deve uscire». Il test
# pretende che chi ne allarga una guardi l'altra — la lista può invecchiare, ma
# non in silenzio.
SEGRETI_PER_MESTIERE = re.compile(
    r"^(\.env(\.|$)|secrets/|onboarding/|backups/|var/|releases/|tools/age-recipients\.txt$)"
)

# Le eccezioni, una per una e col perché NEL DATO — non in un commento.
# 🔴 Misurate prima di scrivere la regola: senza queste tre il gate sarebbe nato
# rosso su file legittimi già in `main`, e un gate che grida al lupo viene spento.
AMMESSI_R1 = {
    ".env.example": "il template della configurazione: nomi delle variabili, mai i valori",
    "secrets/.gitkeep": "tiene la cartella in git ed è vuoto per costruzione",
    "secrets/README.md": "spiega come si generano i segreti, non ne contiene nessuno",
}

# ── R2 — materiale credenziale vero (non i segnaposto) ────────────────────────
# Ogni pattern pretende alfabeto+lunghezza reali, così `tskey-auth-...` nella doc
# non lo fa scattare ma `tskey-auth-kA9f…` sì.
SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("auth-key Tailscale", re.compile(r"tskey-[a-z]+-[A-Za-z0-9]{8,}")),
    # 🔴 16/08 — LA LUNGHEZZA ERA FISSA E IL GATE NON VEDEVA I TOKEN VERI.
    #   Era `\d{8,10}:[A-Za-z0-9_-]{35}` e l'esempio UFFICIALE della doc Telegram ha
    #   **34** caratteri dopo i due punti: il gate lo dichiarava pulito ed usciva 0.
    #   Misurato, non dedotto. ⚠️ L'esempio NON è riportato qui di proposito: con la
    #   regex curata questo stesso file scatterebbe — e un presidio che si segnala
    #   da sé insegna a esentarlo, che è il primo passo per spegnerlo.
    # 🔑 E il criterio giusto non è «quanto è lungo un token»: è **ciò che il PRODOTTO
    #   ACCETTA**. `deploy.sh:243` valida l'input dell'utente con
    #   `[0-9]{5,}:[A-Za-z0-9_-]{30,}` — due regole per lo stesso oggetto nello stesso
    #   repo, divergenti in silenzio: tutto ciò che il prodotto accetta e questa riga
    #   non copriva passava senza rilievo. Ora sono allineate.
    # ⭐ La lezione dietro: la riga era **robusta a sinistra e fragile a destra** —
    #   `\d{8,10}` è un RANGE (chi la scrisse sapeva che il bot_id varia) e `{35}` un
    #   valore ESATTO. *Su un formato di terze parti una lunghezza esatta è fragile per
    #   costruzione: basta un carattere e il presidio tace, col nome giusto sopra.*
    # ⚠️ Il verso dell'errore ora è quello sicuro: al massimo un falso positivo
    #   (rumore, si vede e si dichiara), mai un segreto che passa.
    ("token bot Telegram", re.compile(r"\b\d{5,}:[A-Za-z0-9_-]{30,}\b")),
    ("chiave age privata", re.compile(r"AGE-SECRET-KEY-1[A-Z0-9]{50,}")),
    (
        "chiave privata PEM",
        re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY-----"),
    ),
    # 🔴 28/11/2026 — I TOKEN DEI FORNITORI COMUNI NON ERANO COPERTI (misura di Bottega: un file
    #   con tre token finti di GitHub, Anthropic e AWS passava verde). Il criterio conosceva solo
    #   le credenziali che il PRODOTTO maneggia, ma chi lavora a questo repo ha in tasca anche le
    #   altre: il gettone con cui la CI rilascia, le chiavi delle API che gli agenti usano. E il
    #   gate dei commit di altri repo importa questo elenco apposta per non riscriverlo.
    #   Prefisso del fornitore + alfabeto + lunghezza MINIMA, mai esatta (la lezione del token
    #   Telegram qui sopra): un segnaposto con puntini o parentesi angolari non scatta.
    ("gettone GitHub", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})")),
    ("chiave API Anthropic", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    # OpenAI ha due forme: la vecchia, `sk-` e poi sole lettere e cifre; la nuova, con un
    # prefisso di progetto e un corpo che ammette `_` e `-`. Tenerle separate conta: con un solo
    # modello largo scattava qualunque parola lunga a trattini che comincia per «sk-».
    ("chiave API OpenAI", re.compile(
        r"\bsk-(?:(?:proj|svcacct|admin)-[A-Za-z0-9_-]{32,}|[A-Za-z0-9]{32,})")),
    ("chiave d'accesso AWS", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16,}\b")),
    ("chiave API Google", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}")),
    ("segreto di un client OAuth Google", re.compile(r"\bGOCSPX-[A-Za-z0-9_-]{20,}")),
    ("gettone Slack", re.compile(
        r"\bxox[abposr]-[A-Za-z0-9-]{20,}|\bxapp-[A-Za-z0-9-]{20,}"
        r"|hooks\.slack\.com/services/[A-Za-z0-9/]{20,}")),
    # i gettoni delle API dei fornitori di macchine: creano e distruggono server
    ("gettone di un fornitore cloud", re.compile(r"\bdop_v1_[a-f0-9]{40,}")),
    ("gettone GitLab", re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}")),
    ("gettone Hugging Face", re.compile(r"\bhf_[A-Za-z0-9]{30,}")),
    ("gettone di un registro di pacchetti", re.compile(
        r"\bpypi-AgEI[A-Za-z0-9_-]{30,}|\bnpm_[A-Za-z0-9]{30,}")),
    # sshpass con password letterale. `-e` (da env) è la forma giusta e passa;
    # `-p "$VAR"`, `-p '<password>'` e `-p …` sono segnaposto e passano.
    (
        "password letterale in sshpass",
        re.compile(r"""sshpass\s+-p\s*['"]?(?![$<{.…])[^\s'"`$<>]{6,}"""),
    ),
    # 🔴 AGGIUNTO IL 01/08 (`abdd732a`) — il buco lo ha nominato l'audio `de03744a` del
    # round-10, che però lo attribuiva all'esenzione R3. Non c'entrava: una stringa di
    # connessione con la password dentro **non era coperta in NESSUN file del repo**,
    # esente o no. *Fatto vero, causa sbagliata — e la causa sbagliata è ciò che rende
    # un rilievo facile da archiviare: si smonta la causa e si butta anche il fatto.*
    # 🛡️ La password dev'essere REALE, come per gli altri pattern: `$VAR`, `${…}`,
    # `<password>`, `changeme`, `xxx` e `pass` sono segnaposto e passano.
    # 📏 MISURATO PRIMA DI ENTRARE, sui 176 file del corpus `6d9f9d5`: **0 match** —
    # e la controprova su 12 casi (4 devono scattare, 8 devono tacere) dà 12/12.
    # *Uno zero su un repo intero è il risultato di cui fidarsi meno: senza la
    # controprova sarebbe indistinguibile da un pattern che non sa dire di sì.*
    (
        "stringa di connessione con credenziali",
        re.compile(
            r"\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|redis|rediss"
            r"|amqps?|clickhouse)://[A-Za-z0-9._%-]+:"
            r"(?![\$<{*.…]|xxx|yyy|pass(?:word)?[@:]|changeme|segreto|placeholder"
            r"|redacted)[^\s'\"`@/\\]{6,}@"
        ),
    ),
]

# File che PARLANO dei pattern per mestiere (questo gate, e il registro dei
# rilievi che cita le evidenze). Allowlist stretta e motivata: se cresce, è un
# segnale che qualcosa non va — non una comodità.
# ⚠️ VALE SOLO PER R2 (materiale credenziale), e la restrizione è il fix di H60:
# era GLOBALE, quindi `security/findings.yml` non veniva scansionato affatto —
# ed è esattamente il file in cui il 27/07 è vissuto per otto ore un indirizzo
# pubblico, in `main` e in tre release. Un'esenzione concessa per una ragione
# («questo file cita i pattern dei segreti») si era estesa a tutte le ragioni.
# ⭐ La forma: un'allowlist per FILE esenta da OGNI regola; quella per REGOLA
# esenta da una sola. La prima è comoda da scrivere e cieca da usare.
# 📌 È un dict e non un set perché la ragione sta NEL DATO: finché stava nel
# commento qui sopra, il test poteva pretenderla da IP_AMMESSI e TSNET_AMMESSI
# (che erano dict) e non da qui — e i due elenchi senza presidio erano proprio
# quelli per FILE, cioè i più larghi. Un commento non è controllabile.
ALLOWLIST_R2 = {
    "security/check_no_leaks.py": "questo gate: i pattern dei segreti li contiene per mestiere",
    "security/findings.yml": "il registro dei rilievi: cita le evidenze dei pattern",
    "tools/tests/test_installer_age.py":
        "golden test del fallback age (#214): la AGE-SECRET-KEY nel file è una "
        "coppia SACRIFICALE generata apposta il 27/08/2026, mai usata per "
        "proteggere alcunché — il test deriva la pubblica dalla privata e la "
        "confronta con quella dichiarata da age-keygen vero: con un segnaposto "
        "non misurerebbe niente. Il commento in testa al test lo ripete.",
}

# ── R3 — indirizzi dell'AMBIENTE: mai, in nessuna forma ───────────────────────
# La regola che ci siamo dati è più stretta di «niente segreti»: nessun indirizzo,
# hostname o URL della macchina, né in un esempio né in un output di prova. Fino a
# H60 era una regola scritta e non presidiata, e infatti è stata violata dal commit
# che implementava la raccomandazione di un audit: documentando la PROVA di una
# misura ci è finito dentro l'ENDPOINT della misura.
# 📌 Ottetti 0-255 obbligatori: senza, «2.581.040.640» (byte di un backup) sarebbe
# un indirizzo. E le lookaround su punto/cifra evitano di ritagliare un pezzo di
# una versione o di un numero più lungo.
IPV4 = re.compile(
    r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}"
    r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?![\d.])"
)
# Un nome di tailnet reale identifica la RETE di una persona, non una macchina:
# per questo si guarda l'etichetta di mezzo. Il segnaposto a una sola etichetta
# (la forma con le parentesi angolari usata nel CHANGELOG) non combacia per
# costruzione; quello a due etichette usato nei test e in .env.example è
# dichiarato qui sotto per nome.
# 🔴 PRIMA QUESTA REGEX NON COMBACIAVA MAI: il `\b` stava in una stringa non-raw,
# quindi cercava un carattere di backspace. Sempre verde, per costruzione — la
# stessa classe che questo file esiste per impedire. L'ha trovata il suo test al
# primo giro, e solo perché fra i casi ce n'era uno che DOVEVA diventare rosso.
# Il segnaposto di tailnet usato in tutto il repo dal round-6 (commit 3b3b4b2, che
# tolse il nome vero). Sta qui per nome e col perché: senza, il gate era rosso su
# tre file legittimi — e un gate che grida al lupo viene spento, che è scritto
# venti righe più su e vale anche per chi lo scrive.
TSNET_AMMESSI = {"tailnet-esempio": "segnaposto del repo dal round-6, non è una rete reale"}
TSNET = re.compile(r"\b[a-z0-9][a-z0-9-]*\.[a-z0-9][a-z0-9-]*\.ts\.net\b", re.I)

# Indirizzi che NON sono ambiente, uno per uno e col perché — mai una regex
# generica «tanto sono esempi». Un'eccezione dichiarata è una cosa con un nome;
# una soglia allargata è N cose senza nome.
IP_AMMESSI = {
    "1.1.1.1": "resolver pubblico Cloudflare, bersaglio delle prove di rete",
    "8.8.8.8": "resolver pubblico Google, idem",
    "6.6.6.6": "indirizzo di comodo nei test dell'header X-Forwarded-For",
    "1.2.3.4": "esempio nella doc di deploy.sh e nei test OAuth",
    "4.1.2.1": "NON è un indirizzo: è il §4.1.2.1 di OAuth 2.0 citato in oauth.py",
}


# I DUE file in cui un indirizzo può comparire per mestiere: questo gate, che i
# pattern li contiene, e il suo test, che deve provare che un indirizzo pubblico
# venga fermato — e non può farlo senza scriverne uno.
# ⚠️ È un'esenzione per REGOLA e non per file, che è la distinzione con cui H60 si
# cura: `security/findings.yml` resta esente da R2 (cita i pattern dei segreti) ma
# NON da R3, ed è lì che l'indirizzo era finito.
# 🔴 E il prezzo va detto: questi due file sono l'unico posto dove un indirizzo
# vero potrebbe nascondersi senza che nessuno lo veda. Sono due, sono corti, e si
# leggono con gli occhi — un'esenzione che non si può leggere a mano è troppo larga.
# 📌 Dict come ALLOWLIST_R2, e per la stessa ragione: di tutti e quattro gli
# elenchi di esenzione questo è quello che il commento qui sopra dichiara più
# pericoloso, ed era l'unico che nessun test guardava.
ALLOWLIST_R3 = {
    "security/check_no_leaks.py": "questo gate: gli indirizzi di esempio li contiene per mestiere",
    "tools/tests/test_no_leaks.py": (
        "il test del gate: deve provare che un indirizzo pubblico venga fermato, "
        "e non può farlo senza scriverne uno"
    ),
}


# ── R4 — AVVISI (non bloccano): la password scritta in PROSA e la password NUDA ──
# 🔴 12/09/2026, MISURATO dall'agora /neo1777 (referto M1 → indagine della sessione
#   3614bd4b): R2 riconosce i segreti dal FORMATO (auth-key, token bot, chiave age,
#   PEM, sshpass, stringa di connessione) e dal catalogo dei valori noti. Una password
#   digitata in prosa — «root <valore>», «Password generata: <valore>», «pwd root:
#   <valore>», «…'s password: <valore>» — non ha formato: gli passa. Sul corpus dei
#   messaggi di Neo (1.481, giu→set 2026): 31 valori su 37 dopo password/token/chiave
#   NON presi, 5 password nude «root <valore>» non prese; 8 documenti «passati dal
#   gate» sono usciti verso NotebookLM con dentro una password viva per ~8 ore.
# ⚖️ Perché AVVISO e non blocco. La prosa non ha un formato, quindi ogni regola qui
#   grida anche sul rumore. Misurato il 12/09 sugli stessi 8 documenti (3,6 MB):
#   senza esclusioni 2.225 hit (prompt di shell, email, path, blob JSON); con le
#   esclusioni sotto e la cifra obbligatoria nella regola di forma, 150 — e i casi
#   noti (22/06, 24/06 ×2, 09/07) tutti presi. Un blocco con quel residuo di rumore
#   verrebbe esentato in un giorno (è scritto venti righe più su cosa succede a un
#   gate che grida al lupo); un avviso si legge e non si spegne. La cura in USCITA
#   (sostituzione con segnaposto tipizzati) sta in _chat/scripts/redigi-per-uscita.py,
#   che importa questi criteri invece di riscriverli.
# 📌 Due regole, complementari, prese da _chat/scripts/entropia_segreti.py (10/08):
#   R4a PROSA — parola-spia + finestra di 60 caratteri sulla stessa riga: ogni
#       valore con lettere E (cifre o simboli forti) è un candidato. «Password
#       generata: <valore>» si prende guardando TUTTA la finestra, non la prima
#       parola dopo la spia (la prima versione si fermava su «generata» e lasciava
#       passare il valore: misurato).
#   R4b FORMA — la password NUDA, senza parola-spia: simbolo raro DENTRO un token
#       lungo, con classi ed entropia alte e UNA CIFRA obbligatoria (senza la cifra
#       gridava su parole col simbolo dentro e sui blob JSON).
# ⚠️ Mai stampare il valore: la riga, non il token. Questo output va in un log pubblico.
PAROLA_SPIA = re.compile(   # niente \b: «DB_PASSWORD=» ha l'underscore attaccato, e \b non lo vede
    r"(?i)(?<![A-Za-z$])(password|passwd|passwort|pwd|parola d'ordine|passphrase|token|"
    r"api[ _-]?key|chiave|secret|segreto|credenzial\w*|root)(?![A-Za-z_])"   # ROOT_DIR, password_hash: identificatori
)
SPIE_FORTI = {"password", "passwd", "passwort", "pwd", "parola d'ordine", "passphrase", "root"}
# I nomi di pacchetto e di algoritmo sono MINUSCOLI (python3, sha256, python3-passlib, utf8). Fino
# alla 0.98.22 la regola non guardava le maiuscole, e dopo «password» una parola seguita da una-tre
# cifre («parola più cifre», la forma più comune di una password scelta da una persona) passava per
# nome di pacchetto: il gate la lasciava entrare (rilettura di Sagoma, 26/11/2026, H104).
PACCHETTO = re.compile(r"^[a-z]+\d{1,3}([-_.][a-z][a-z0-9]*)*$")
# Dopo una parola che dice «password», la forma nuda `lettere+cifre` è un nome solo se sta in questo
# elenco chiuso. Non vale per «root»: lì quella forma è quasi sempre un nome di macchina o di utente
# (misurato su 4.534 file di lavoro: 56 righe innocue in più contro 2).
PAROLA_E_CIFRE = re.compile(r"^[a-z]+\d{1,3}$", re.I)
SPIE_DI_PASSWORD = frozenset({"password", "passwd", "passwort", "pwd", "parola d'ordine", "passphrase"})
NOMI_CON_CIFRE = frozenset({
    "python2", "python3", "sha1", "sha2", "sha3", "sha224", "sha256", "sha384", "sha512", "md4", "md5",
    "utf8", "utf16", "utf32", "base16", "base32", "base64", "base85", "ipv4", "ipv6", "http2", "http3",
    "oauth2", "argon2", "pbkdf2", "aes128", "aes192", "aes256", "crc32", "blake2",
    "blake3", "sqlite3", "bzip2", "lz4", "mp3", "mp4", "h264", "h265", "win32", "x64", "x86", "arm64",
    "amd64", "latin1", "ascii7",
})
FINESTRA_PROSA = 60
TOKEN_PROSA = re.compile(r"[^\s`'\"()\[\]{}<>,;]+")
LUNGHEZZA_MINIMA_PROSA = {"token": 10, "chiave": 8}  # parole comuni nella prosa: soglia più alta
INVOLUCRO = "*`_\"'()[]{}<>.,;:!?«»+"                 # markdown e punteggiatura ATTORNO a un valore
SIMBOLI_FORTI = re.compile(r"[@#%^&+=~$!?]")           # niente '*' (grassetto) né - _ . / :
PROMPT_SHELL = re.compile(r"^[\w.-]*@?[\w.-]*:~?[\w/.-]*[#$]$|^@[\w.-]+:")   # root@vps:~#, @host:~$, host:/path#
NOMI_DI_CASA = re.compile(r"^[a-z]+1777$", re.I)
_RARI_FORMA = set("@$!%^&?")                           # simboli che un NOME non ha in mezzo, una password sì ('+' e '=' no: crypto e pin)
CODICE = set("(){}[]|;&\\")                             # un token con questi dentro è codice, non un valore digitato ('$' no: sta nelle password)
VARIABILE = re.compile(r"^\$|\$\{|\$\(")                 # $pw, ${X}, $(cmd): sintassi di shell, non un valore
HANDLE = re.compile(r"^@[A-Za-z]\w*$")                     # @BotFather: una menzione, non un segreto
_SCARTA_FORMA = (
    re.compile(r"^[0-9a-f]{7,}$", re.I),               # sha, hash nudi
    re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-"),          # uuid
    re.compile(r"^v?\d+[._]\d+"),                      # versioni
    re.compile(r"^-{1,2}[a-z]"),                       # flag
)


def _non_e_un_valore(tok: str) -> bool:
    """Un'assegnazione, una chiamata, una variabile, una menzione; o un candidato senza lettere,
    o senza né cifre né simboli forti: non è la forma di un valore scritto a mano."""
    if "=" in tok or CODICE & set(tok) or "://" in tok or VARIABILE.search(tok) or HANDLE.match(tok):
        return True                                        # assegnazioni, chiamate, variabili, menzioni: non valori
    if not re.search(r"[A-Za-z]", tok):
        return True
    if not (re.search(r"[0-9]", tok) or SIMBOLI_FORTI.search(tok)):
        return True
    return False


def _e_un_indirizzo_o_un_percorso(tok: str) -> bool:
    """URL, percorso, email, prompt di shell, nome di casa, orario, nome di file."""
    if tok.lower().startswith(("http", "www.", "/", "~", "./", "../", "[redatto", "--", "<")):
        return True
    if "@" in tok[1:] and "." in tok.split("@", 1)[1]:
        return True
    if PROMPT_SHELL.match(tok) or NOMI_DI_CASA.match(tok) or re.match(r"^\d{1,2}[:.]\d{2}", tok):
        return True
    if tok.lower() in NOMI_OSPITE:
        return True
    if "/" in tok and not SIMBOLI_FORTI.search(tok):
        return True
    if re.search(r"\.(md|py|sh|json|jsonl|txt|html|yml|yaml|toml|ndjson|log|csv|tsv|png|pdf)$", tok, re.I):
        return True
    return False


def _e_un_nome(spia: str, tok: str) -> bool:
    """Uno slug a trattini, un pacchetto, un identificatore con l'underscore: nomi, non valori."""
    if re.match(r"^[a-z0-9]+(-[a-z0-9]+){2,}$", tok, re.I) and not re.search(r"[A-Z]", tok[1:]):
        return True
    if "_" in tok and re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", tok):
        return True   # admin_password_hash: un nome, non un valore
    if spia.lower() in SPIE_DI_PASSWORD and PAROLA_E_CIFRE.match(tok):
        # dopo «password», «parola più cifre» è un nome solo se noto
        return tok.lower() in NOMI_CON_CIFRE or tok.lower() in NOMI_OSPITE
    return bool(PACCHETTO.match(tok))          # python3-passlib, sha256: nomi, non valori


def _ha_la_forma_di_un_segreto(spia: str, tok: str) -> bool:
    """L'ultima domanda, quando niente lo ha scartato: simboli forti, cifre, maiuscole e minuscole
    insieme. Dopo una spia debole («token», «chiave») la forma deve essere più netta."""
    forte = bool(SIMBOLI_FORTI.search(tok))
    cifre = sum(ch.isdigit() for ch in tok)
    misto = bool(re.search(r"[a-z]", tok)) and bool(re.search(r"[A-Z]", tok))
    if spia.lower() not in SPIE_FORTI:
        # «token», «chiave», «secret»… sono parole comuni nella prosa: il valore deve avere
        # la forma di un segreto, non di un identificatore (misurato: 52 → pochi).
        return forte or (cifre >= 2 and misto and len(tok) >= 12)
    return forte or cifre >= 2 or (cifre == 1 and misto)


def _valore_innocuo(spia: str, tok: str) -> bool:
    """True se il candidato NON è una password: URL, email, path, nome di casa, orario, file, prompt."""
    tok = tok.lstrip("=:→")                                # il separatore incollato al valore (DB_PASSWORD=x)
    if len(tok) < LUNGHEZZA_MINIMA_PROSA.get(spia.lower(), 6):
        return True
    if _non_e_un_valore(tok) or _e_un_indirizzo_o_un_percorso(tok) or _e_un_nome(spia, tok):
        return True
    return not _ha_la_forma_di_un_segreto(spia, tok)


def righe_password_in_prosa(text: str) -> list[int]:
    """R4a — le righe (1-based) con una parola-spia seguita, entro la finestra, da un valore non innocuo."""
    righe: list[int] = []
    for m in PAROLA_SPIA.finditer(text):
        fine = text.find("\n", m.end())
        fine = len(text) if fine == -1 else fine
        for tm in TOKEN_PROSA.finditer(text, m.end(), min(fine, m.end() + FINESTRA_PROSA)):
            core = tm.group().strip(INVOLUCRO)
            if core and not _valore_innocuo(m.group(1), core):
                riga = text.count("\n", 0, m.start()) + 1
                if riga not in righe:
                    righe.append(riga)
                break
    return righe


def _entropia(s: str) -> float:
    import math
    n = len(s)
    return -sum((c / n) * math.log2(c / n) for c in {ch: s.count(ch) for ch in set(s)}.values()) if n else 0.0


def _classi(s: str) -> int:
    return sum(bool(re.search(r, s)) for r in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]"))


MARCATORE_REDATTO = "[REDATTO"


def _troppo_debole_per_una_password(tok: str) -> bool:
    """Meno di dieci caratteri, o nessuna cifra: R4b non lo guarda nemmeno."""
    return len(tok) < 10 or not re.search(r"[0-9]", tok)


# Ciò che ha l'aspetto di UN'ALTRA cosa, e per questo R4b lo lascia stare. Una riga per
# esclusione, col suo nome: si legge che cosa passa e perché, e ogni riga ha la sua prova
# (`tools/tests/test_no_leaks_password_nuda.py`). L'ordine è quello di sempre e conta: la
# riga dell'email legge il pezzo dopo la chiocciola solo se la chiocciola c'è.
# Due righe sono qui anche se, cercando su 380.000 valori (30/11/2026), non si è trovato un
# caso che solo loro salvano: la menzione e il nome di pacchetto. Restano, perché «non l'ho
# trovato» non è «un'altra riga lo copre per costruzione».
_ASPETTO_DI_ALTRO: tuple[tuple[str, Callable[[str], object]], ...] = (
    ("un valore già redatto", lambda t: MARCATORE_REDATTO in t),
    ("un indirizzo email", lambda t: "@" in t[1:] and "." in t.split("@", 1)[1]),
    ("un percorso o un URL", lambda t: "/" in t),
    ("una variabile", lambda t: VARIABILE.search(t)),
    ("un commento o un'intestazione", lambda t: t.startswith("#")),
    ("una menzione", lambda t: HANDLE.match(t)),
    ("un'assegnazione o un pin", lambda t: "=" in t),
    ("il digest di un'immagine", lambda t: re.search(r"sha\d+:", t)),
    ("del codice", lambda t: CODICE & set(t)),
    ("un elenco", lambda t: "," in t),
    ("una stringa di formato", lambda t: re.search(r"%[-0-9.]*[sdfxg]", t)),
    ("un nome di pacchetto", lambda t: PACCHETTO.match(t)),
    ("un prompt di shell", lambda t: PROMPT_SHELL.match(t)),
    ("un indirizzo web scritto senza schema", lambda t: t.lower().startswith(("http", "www."))),
    ("una forma nota che non è una password", lambda t: any(rx.match(t) for rx in _SCARTA_FORMA)),
)


def _aspetto_di_altro(tok: str) -> str | None:
    """Il nome della prima esclusione che riconosce `tok`, o None se nessuna lo riconosce."""
    return next((nome for nome, riconosce in _ASPETTO_DI_ALTRO if riconosce(tok)), None)


def _ha_la_forma_di_una_password(tok: str) -> bool:
    """Simbolo raro DENTRO (non agli estremi), almeno tre classi di caratteri, entropia ≥ 3.0."""
    return bool(_RARI_FORMA & set(tok[1:-1])) and _classi(tok) >= 3 and _entropia(tok) >= 3.0


def righe_password_nuda(text: str) -> list[int]:
    """R4b — le righe con un token che ha la FORMA di una password: simbolo raro dentro, classi ≥3,
    entropia ≥3.0, lunghezza ≥10 e almeno una cifra. Nessuna parola-spia richiesta."""
    righe: list[int] = []
    for i, riga in enumerate(text.splitlines(), 1):
        for grezzo in riga.split():
            # Il marcatore di redazione in TESTA si guarda prima di togliere l'involucro: la
            # quadra è un involucro, e tolta quella la riga della tabella non lo riconosceva più
            # (30/11/2026: «[REDATTO:…]» scritto senza spazio era segnalato come password).
            # Limite: vale se il marcatore è il PRIMO carattere del pezzo. Avvolto da un altro
            # involucro (virgolette, parentesi, grassetto) torna al caso di prima ed è segnalato:
            # è il verso prudente, una segnalazione in più e non una in meno.
            if grezzo.startswith(MARCATORE_REDATTO):
                continue
            tok = grezzo.strip(INVOLUCRO)
            if _troppo_debole_per_una_password(tok) or _aspetto_di_altro(tok):
                continue
            if _ha_la_forma_di_una_password(tok):
                righe.append(i)
                break
    return righe


def tsnet_da_ignorare(nome: str) -> bool:
    """True se il nome combaciato usa il segnaposto dichiarato del repo.

    È una funzione e non due righe dentro il loop apposta: l'esenzione di un
    presidio è la parte che va provata per prima, perché è l'unica che può
    renderlo cieco senza farlo sembrare rotto.
    """
    return nome.lower().rsplit(".ts.net", 1)[0].rsplit(".", 1)[-1] in TSNET_AMMESSI


def indirizzo_da_ignorare(ip: str) -> bool:
    """True se non è un indirizzo dell'ambiente di qualcuno.

    Il criterio è «può identificare una macchina reale?», non «sembra finto».
    """
    if ip in IP_AMMESSI:
        return True
    try:
        o = [int(x) for x in ip.split(".")]
    except ValueError:  # pragma: no cover — la regex lo esclude
        return True
    if o[0] in (0, 127) or o == [255, 255, 255, 255]:
        return True                                    # loopback e riservati
    if o[0] == 10 or (o[0] == 172 and 16 <= o[1] <= 31) or (o[0] == 192 and o[1] == 168):
        return True                                    # RFC 1918, reti private
    if o[0] == 169 and o[1] == 254:
        return True                                    # link-local
    if 224 <= o[0] <= 239:
        return True                                    # multicast
    # RFC 5737: gli indirizzi che esistono APPOSTA per la documentazione.
    if (o[0], o[1], o[2]) in ((192, 0, 2), (198, 51, 100), (203, 0, 113)):
        return True
    return False

# ── le eccezioni di un repo OSPITE (29/11/2026) ───────────────────────────────────────────────
# Questo gate gira anche su repo che non sono vps1777 (`.github/actions/anti-leak`). Le
# eccezioni qui sopra sono le NOSTRE: un altro repo dichiara le sue in un file suo, alla
# radice, con la stessa regola: una per una, e ognuna col suo perché.
#
#   .anti-leak.json
#   { "ip_ammessi":      {"203.0.113.9": "l'indirizzo d'esempio del capitolo sulle reti"},
#     "tailnet_ammessi": {"rete-finta": "segnaposto usato nel README"},
#     "nomi_ammessi":    {"corso2024": "il nome della cartella del corso, non una password"},
#     "cartelle_ammesse": {"onboarding/": "la guida per chi arriva: qui non è la cartella dei segreti"} }
#
# 🔴 IL PUNTO DEBOLE, detto in chiaro: è il file con cui il gate si può rendere cieco. In una
#   pull request chi contribuisce potrebbe aggiungersi da sé l'eccezione che gli serve. Per
#   questo, quando `ANTI_LEAK_ECCEZIONI_DA` nomina un commit (l'action ci mette la BASE della
#   pull request), il file si legge DA LÌ e non dal disco: un'eccezione vale solo dopo che chi
#   cura il repo l'ha unita. Senza quella variabile (in locale, o su un push) si legge dal disco.
FILE_ECCEZIONI = ".anti-leak.json"
CHIAVI_ECCEZIONI = ("ip_ammessi", "tailnet_ammessi", "nomi_ammessi", "cartelle_ammesse")
RAGIONE_MINIMA = 12        # caratteri: un perché, non un segnaposto
NOMI_OSPITE: set[str] = set()
# R1 boccia per NOME le cartelle dove vps1777 tiene i suoi segreti. Alcuni di quei nomi sono
# parole comuni: in un altro repo `onboarding/` è una guida per chi arriva, `releases/` le note
# di rilascio. Un ospite le può dichiarare sue in `cartelle_ammesse` (29/11/2026, dalla prima
# prova su un repo ospite): lì R1 non scatta più, e il CONTENUTO dei file resta guardato da
# tutte le altre regole. `.env`, `secrets/` e il file delle chiavi age NON si possono
# dichiarare: quei nomi vogliono dire la stessa cosa ovunque. E nemmeno `backups/` e `var/`
# (dalla rilettura): lì dentro sta bene un archivio cifrato o binario, che nessun'altra regola
# sa leggere, e il rifiuto per nome è l'unico presidio. Si allarga quando un ospite porta il caso.
CARTELLE_DICHIARABILI = ("onboarding/", "releases/")
CARTELLE_OSPITE: set[str] = set()


class EccezioniMalformate(Exception):
    """Il file delle eccezioni c'è ma non si può usare: il gate NON prosegue a occhi chiusi."""


def _testo_delle_eccezioni(da: str) -> tuple[str | None, str]:
    """(il testo del file o None se non c'è, da dove l'ho letto)."""
    if not da:
        f = Path(FILE_ECCEZIONI)
        return (f.read_text(encoding="utf-8") if f.is_file() else None), "dal disco"
    esiste = subprocess.run(["git", "cat-file", "-e", f"{da}^{{commit}}"], capture_output=True,
                            timeout=60)
    if esiste.returncode != 0:
        raise EccezioniMalformate(
            f"ANTI_LEAK_ECCEZIONI_DA nomina «{da}», ma qui quel commit non c'è: non so da dove "
            "leggere le eccezioni (serve un `git fetch` di quel commit prima del gate).")
    r = subprocess.run(["git", "show", f"{da}:{FILE_ECCEZIONI}"], capture_output=True, timeout=60)
    return (r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None), f"dal commit {da[:12]}"


def carica_eccezioni_ospite(da: str | None = None) -> list[str]:
    """Legge `.anti-leak.json` (dal commit `da`, o dal disco) e allarga gli elenchi di questo
    modulo. Ritorna le righe da stampare: quali eccezioni valgono e da dove vengono. Un file
    malformato, una chiave sconosciuta o un'eccezione senza perché alzano `EccezioniMalformate`."""
    da = os.environ.get("ANTI_LEAK_ECCEZIONI_DA", "") if da is None else da
    testo, dove = _testo_delle_eccezioni(da)
    if testo is None:
        return []
    try:
        dati = json.loads(testo)
    except ValueError as e:
        raise EccezioniMalformate(f"{FILE_ECCEZIONI} ({dove}) non è JSON valido: {e}") from None
    if not isinstance(dati, dict):
        raise EccezioniMalformate(f"{FILE_ECCEZIONI} ({dove}) deve essere un oggetto con le chiavi "
                                  f"{', '.join(CHIAVI_ECCEZIONI)}")
    ignote = sorted(set(dati) - set(CHIAVI_ECCEZIONI))
    if ignote:
        raise EccezioniMalformate(f"{FILE_ECCEZIONI} ({dove}) ha chiavi che non conosco: "
                                  f"{', '.join(ignote)} (ammesse: {', '.join(CHIAVI_ECCEZIONI)})")
    righe = []
    for chiave in CHIAVI_ECCEZIONI:
        voci = dati.get(chiave, {})
        if not isinstance(voci, dict):
            raise EccezioniMalformate(f"{FILE_ECCEZIONI} ({dove}): «{chiave}» deve essere una mappa "
                                      "«valore: perché», non un elenco")
        for valore, perche in voci.items():
            if not isinstance(perche, str) or len(perche.strip()) < RAGIONE_MINIMA:
                raise EccezioniMalformate(
                    f"{FILE_ECCEZIONI} ({dove}): l'eccezione «{valore}» di «{chiave}» non dice "
                    "perché (una frase): un'eccezione senza ragione è una soglia allargata")
            righe.append(f"    {chiave}: {valore} — {perche.strip()}")
    IP_AMMESSI.update(dati.get("ip_ammessi", {}))
    TSNET_AMMESSI.update({k.lower(): v for k, v in dati.get("tailnet_ammessi", {}).items()})
    NOMI_OSPITE.update(k.lower() for k in dati.get("nomi_ammessi", {}))
    non_dichiarabili = sorted(set(dati.get("cartelle_ammesse", {})) - set(CARTELLE_DICHIARABILI))
    if non_dichiarabili:
        raise EccezioniMalformate(
            f"{FILE_ECCEZIONI} ({dove}): «cartelle_ammesse» accetta solo "
            f"{', '.join(CARTELLE_DICHIARABILI)} (scritte così, con la barra); non "
            f"{', '.join(non_dichiarabili)}")
    CARTELLE_OSPITE.update(dati.get("cartelle_ammesse", {}))
    return [f"  eccezioni di questo repo, lette {dove} ({FILE_ECCEZIONI}): {len(righe)}"] + righe


BINARY_HINT = b"\x00"


def tracked_files() -> list[str]:
    # `--others --exclude-standard` aggiunge i file NUOVI e non ignorati: senza,
    # il gate rispondeva sul repo com'è e non su come sta per diventare. Misurato
    # il 27/07 nel modo peggiore — ha detto verde mentre in un file appena creato
    # veniva riscritto l'indirizzo che H60 aveva appena tolto. In CI la differenza
    # non si vede (là è tutto tracciato); in locale, prima di `git add`, è la
    # differenza fra un presidio e un condono.
    out = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        capture_output=True, check=True, timeout=120,   # un git appeso non appende il gate
    ).stdout
    return [p for p in out.decode("utf-8", "replace").split("\0") if p]


def _r1_jsonl(path: str) -> str | None:
    """Un `.jsonl` tracciato: legittimo solo se è una fixture piccola sotto tests/."""
    size = Path(path).stat().st_size if Path(path).is_file() else 0
    if FIXTURE_DIR.search(path) and size <= FIXTURE_MAX_BYTES:
        return None  # fixture piccola e in chiaro sotto tests/: legittima
    why = (
        f"supera il tetto fixture ({size} B > {FIXTURE_MAX_BYTES} B)"
        if FIXTURE_DIR.search(path)
        else "sta fuori da tests/fixtures/"
    )
    return (
        f"  [R1] {path}\n"
        f"       → .jsonl tracciato che {why}.\n"
        f"         È la stessa classe degli export di sessione: un transcript\n"
        f"         integrale, password incollate comprese.\n"
        f"       → se è davvero una fixture, mettila in tests/fixtures/ e tienila\n"
        f"         piccola; se è un transcript, fuori dal repo."
    )


def _r1_per_nome(path: str) -> str | None:
    """R1: il rilievo se il NOME del file basta a bocciarlo, None se si va a leggerlo."""
    # R1 — la forma del nome basta a bocciarlo: non serve guardarci dentro.
    # Questo per primo: è l'unico che parla dei NOSTRI segreti, e sono quelli
    # che R2 non sa riconoscere (non hanno un formato, sono base64 casuale).
    if (SEGRETI_PER_MESTIERE.search(path) and path not in AMMESSI_R1
            and not path.startswith(tuple(CARTELLE_OSPITE))):
        return (
            f"  [R1] {path}\n"
            f"       → file che contiene materiale credenziale PER MESTIERE (nostro).\n"
            f"       → R2 non può prenderlo: i nostri segreti non hanno un formato\n"
            f"         riconoscibile — `token_urlsafe` è base64 casuale, e un hash\n"
            f"         bcrypt somiglia a mille altre stringhe. Qui si guarda DOVE sta.\n"
            f"       → `git rm --cached` e tienilo fuori. Se è un file legittimo che\n"
            f"         vive lì (un template, un README), dichiaralo in AMMESSI_R1\n"
            f"         COL PERCHÉ — e allora ruota il segreto, perché è già uscito.\n"
            f"       → In un repo che non è vps1777 una cartella dal nome comune\n"
            f"         ({', '.join(CARTELLE_DICHIARABILI)}) si dichiara in\n"
            f"         {FILE_ECCEZIONI}, chiave «cartelle_ammesse», col perché."
        )

    if SESSION_EXPORT.search(path):
        return (
            f"  [R1] {path}\n"
            f"       → export di sessione tracciato. Un transcript di lavoro non va nel repo:\n"
            f"         dentro ci finisce tutto quello che ci si è detti lavorando.\n"
            f"       → toglilo (`git rm --cached`) e tienilo fuori dal repo."
        )

    if DATABASE.search(path):
        return (
            f"  [R1] {path}\n"
            f"       → database tracciato. Non è «un file grosso»: è l'intero contenuto\n"
            f"         di un'installazione (un archivio può valere decine di migliaia di\n"
            f"         messaggi) in un oggetto solo. I dati non stanno nel repo.\n"
            f"       → `git rm --cached` e tienilo fuori. Nessuna eccezione prevista."
        )

    if SESSION_JSONL.search(path):
        return _r1_jsonl(path)
    return None


class _Letture:
    """Ciò che non è stato letto come testo, contato per il referto.

    Ciò che NON è stato letto si conta e si dice: prima un file illeggibile o non UTF-8
    veniva saltato in silenzio e il gate chiudeva con «nessun materiale credenziale».
    (Classe semplice e non `@dataclass`: le prove caricano questo file da percorso, senza
    registrarlo in `sys.modules`, e lì `@dataclass` non funziona.)"""

    def __init__(self) -> None:
        self.non_letti: list[str] = []   # errore di lettura: il gate non ha un verdetto su di loro
        self.binari = 0                  # saltati per mestiere: R2/R3 leggono testo
        self.non_utf8 = 0


def _testo(path: str, letture: _Letture) -> str | None:
    """Il contenuto come testo, o None (e il conto in `letture`) se non si legge come testo."""
    p = Path(path)
    if not p.is_file():
        return None
    try:
        raw = p.read_bytes()
    except OSError as e:
        letture.non_letti.append(f"{path} ({type(e).__name__})")
        return None
    if BINARY_HINT in raw[:8192]:  # binario: niente scansione testuale
        letture.binari += 1
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        letture.non_utf8 += 1
        return None


def _r2_in_breve(path: str, text: str) -> list[str]:
    """R2 su un file esente da R3: la forma corta del rilievo."""
    problems: list[str] = []
    for label, pattern in SECRET_PATTERNS:
        for m in pattern.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            problems.append(f"  [R2] {path}:{line} → sembra {label}.")
            break
    return problems


def _r3(path: str, text: str) -> list[str]:
    """R3: un indirizzo IP pubblico e un nome di tailnet reale, al più uno per specie e per file."""
    problems: list[str] = []
    for m in IPV4.finditer(text):
        ip = m.group(0)
        if indirizzo_da_ignorare(ip):
            continue
        line = text.count("\n", 0, m.start()) + 1
        problems.append(
            f"  [R3] {path}:{line}\n"
            f"       → un indirizzo IP pubblico (valore non stampato di proposito).\n"
            f"       → la regola è più stretta di «niente segreti»: nessun indirizzo\n"
            f"         dell'ambiente, nemmeno in un esempio o in un output di prova.\n"
            f"       → se serve un esempio, usa RFC 5737 (192.0.2.x, 198.51.100.x,\n"
            f"         203.0.113.x): esistono apposta e non sono di nessuno.\n"
            f"       → se è un bersaglio di test noto, aggiungilo a IP_AMMESSI COL PERCHÉ."
        )
        break
    for m in TSNET.finditer(text):
        if tsnet_da_ignorare(m.group(0)):
            continue
        line = text.count("\n", 0, m.start()) + 1
        problems.append(
            f"  [R3] {path}:{line}\n"
            f"       → un nome di tailnet reale (valore non stampato di proposito).\n"
            f"       → nella doc si scrive `<host>.ts.net`: identifica la forma,\n"
            f"         non la rete di una persona."
        )
        break
    return problems


def _r4(path: str, text: str) -> list[str]:
    """R4 — avvisi: una password in prosa (R4a) o nuda (R4b). Una riga per file e per regola,
    la POSIZIONE e mai il valore; non entra in `problems`: non boccia (vedi il perché sopra)."""
    avvisi: list[str] = []
    for riga in righe_password_in_prosa(text)[:1]:
        avvisi.append(f"  [R4a] {path}:{riga} → possibile password scritta in prosa (valore non stampato).")
    for riga in righe_password_nuda(text)[:1]:
        avvisi.append(f"  [R4b] {path}:{riga} → token con la forma di una password nuda (valore non stampato).")
    return avvisi


def _r2(path: str, text: str) -> list[str]:
    """R2: materiale credenziale con un formato riconoscibile, un rilievo per forma e per file."""
    problems: list[str] = []
    for label, pattern in SECRET_PATTERNS:
        for m in pattern.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            # Riporta la POSIZIONE, mai il valore: questo output finisce in un log pubblico.
            problems.append(
                f"  [R2] {path}:{line}\n"
                f"       → sembra {label} (valore non stampato di proposito).\n"
                f"       → se è un segnaposto per la doc, rendilo evidente (`tskey-auth-...`);\n"
                f"         se è vero: NON basta toglierlo — quel segreto va considerato bruciato\n"
                f"         e va RUOTATO. La storia di git non dimentica."
            )
            break  # un rilievo per file/pattern basta a bocciare la build
    return problems


def _problemi_del_testo(path: str, text: str, avvisi: list[str]) -> list[str]:
    """R3, R4 e R2 sul contenuto, con le esenzioni per file. Gli avvisi R4 vanno in `avvisi`."""
    # R3 gira anche sui file esenti da R2 — vedi il commento su ALLOWLIST_R2 —
    # e salta solo i due che gli indirizzi li contengono per mestiere.
    if path in ALLOWLIST_R3:
        if path in ALLOWLIST_R2:
            return []
        return _r2_in_breve(path, text)
    problems = _r3(path, text)
    if path in ALLOWLIST_R2:
        return problems
    avvisi += _r4(path, text)
    return problems + _r2(path, text)


def _referto(problems: list[str], avvisi: list[str], letture: _Letture) -> int:
    if problems:
        print("✗ gate anti-leak: trovata roba che online non ci può stare\n")
        print("\n".join(problems))
        print(
            "\nPerché la build è rossa: quello che finisce in un repo pubblico è pubblico\n"
            "da subito, e rimuoverlo dopo non lo disfa — resta nella storia, nei diff delle\n"
            "PR e in ogni clone. Il momento per fermarlo è adesso, non al prossimo audit."
        )
        # LEG-02 dello standard 1777: il rosso dice il requisito che prova e la strada.
        print("\nRequisito: VER-08 (standard 1777, scanner dei segreti e dei dati che non escono).\n"
              "  cura: togli il valore dal file, o mettine uno finto composto per concatenazione, o un\n"
              "        indirizzo example.invalid; se era una credenziale vera, ruotala: è già uscita dal disco.")
        return 1

    if avvisi:
        print(f"⚠ gate anti-leak, R4 — {len(avvisi)} avvisi (NON bloccano; aprili uno per uno, non a lotti):")
        if "--r4" in sys.argv:
            print("\n".join(avvisi))
        else:
            print("  (elenco con `python3 security/check_no_leaks.py --r4`; qui solo il conto, per non gridare in CI)")
        print(
            "  → una password scritta in prosa non ha formato e R2 non la vede: se una di queste\n"
            "    righe porta un valore vero, NON basta toglierlo — va ruotato. Se è un esempio,\n"
            "    rendilo evidente (<password>, segnaposto RFC): l'avviso sparisce da sé.\n"
        )
    if letture.binari or letture.non_utf8:
        print(f"  (non scansionati come testo: {letture.binari} file binari, {letture.non_utf8} non UTF-8 — R1 li ha guardati per nome)")
    if letture.non_letti:
        print(f"⚪ gate anti-leak: NON MISURATO su {len(letture.non_letti)} file che non ho potuto leggere:")
        for riga in letture.non_letti[:20]:
            print(f"    {riga}")
        print("  Sul resto non ho trovato niente, ma «non ho potuto leggere» non è «pulito».")
        return 2
    print("✓ gate anti-leak: nessun export di sessione tracciato, nessun materiale credenziale.")
    return 0


def main() -> int:
    """Ogni file tracciato (e ogni nuovo non ignorato) passa da R1 sul nome, poi dal testo."""
    problems: list[str] = []
    avvisi: list[str] = []  # R4: si stampano, non bocciano
    letture = _Letture()
    try:
        for riga in carica_eccezioni_ospite():
            print(riga)
    except EccezioniMalformate as e:
        print(f"⚪ gate anti-leak: NON MISURATO — {e}")
        return 2
    for path in tracked_files():
        rilievo = _r1_per_nome(path)
        if rilievo:
            problems.append(rilievo)
            continue
        text = _testo(path, letture)
        if text is not None:
            problems += _problemi_del_testo(path, text, avvisi)
    return _referto(problems, avvisi, letture)


if __name__ == "__main__":
    sys.exit(main())
