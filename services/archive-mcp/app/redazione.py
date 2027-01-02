"""Redazione dei dati personali in USCITA dall'archivio.

IL PROBLEMA, misurato prima di scrivere una riga (02/08/2026):
    `users.json` — nome, email, telefono verificato — si indicizza **verbatim**, ed è la
    scelta giusta: filtrare all'INGRESSO è una policy di output applicata dove nessuno la
    può più rivedere. Ma il test che la giustifica prometteva «la protezione è un problema
    di output (mascheramento in ricerca, cifratura at-rest, ACL) e va risolta dove si
    legge» — e **nessuna delle tre esisteva**. Una promessa scritta come se fosse già
    mantenuta: chi legge quella frase smette di cercare.

LA SCELTA FRA LE TRE (decisione di Neo, 02/08 07:09: «la MIGLIORE, non la più economica,
anche perché poi ce lo contestano nell'audit»):
    · cifratura at-rest → protegge il DISCO. Non impedisce che i dati escano dal tool.
    · ACL              → protegge da CHI accede. Il flusso verso il modello di terze
                          parti è AUTORIZZATO: l'ACL lo lascia passare.
    · ✅ mascheramento  → protegge il canale che espone davvero. `search()` è un
      in OUTPUT           `@mcp.tool` instradato dal gateway al connettore: una ricerca
                          qualunque restituiva nome, email e telefono a un modello terzo.
    ⇒ in un audit la terza è l'unica che dà una frase difendibile.

⚠️ E LA FRASE VA DETTA DELLA DIMENSIONE GIUSTA — rilievo di `abdd732a` prima che scrivessi
il codice, e cambia la promessa non il progetto: **un filtro sui dati sensibili si giudica
sui FALSI NEGATIVI, non sui falsi positivi.** «Zero falsi positivi per costruzione» è vero
e non è la proprietà su cui si giudica. Quindi NON si dice «i dati personali non lasciano
il perimetro in chiaro» — è più larga di ciò che il codice fa. Si dice:
    ✅ «gli identificatori in FORMATO RICONOSCIBILE (email, telefono) non escono in chiaro
       da nessun tool, ovunque compaiano — transcript compresi — e i valori dell'anagrafica
       dell'account non escono in chiaro nemmeno quando sono scritti a mano in un messaggio»
    🔴 «un dato personale che NON ha un formato riconoscibile e NON è in anagrafica — il
       nome di un terzo scritto dentro una conversazione — NON viene mascherato»
E l'archivio è fatto di transcript: è la popolazione più grande e quella dove un dato
personale ha più probabilità di essere scritto a mano che registrato. Quanti ce ne siano
**non è misurato**: contiene materiale personale e non si apre per contarli.

DUE MECCANISMI, e la differenza conta:
    · PER PATTERN     email e numeri di telefono, ovunque compaiano. Copre anche i dati
                      personali di TERZI finiti nelle conversazioni, non solo l'anagrafica.
    · PER VALORE NOTO i valori dell'anagrafica (`project = 'account:user'`) letti
                      dall'indice stesso e mascherati verbatim. **Non indovino cosa sia un
                      nome: maschero i nomi che SO essere nomi** — zero falsi positivi per
                      costruzione, che è la ragione per cui non uso un riconoscitore.

TERZO MECCANISMO (27/09/2026): le CREDENZIALI in formato riconoscibile (prefissi dei
fornitori: GitHub, Anthropic/OpenAI, AWS, Google, Slack, Telegram, Tailscale, age, JWT,
blocchi di chiave privata) e il percorso degli URL trycloudflare. Dal 30/09/2026 anche
due segreti senza prefisso: il valore assegnato a un nome da segreto (ASSEGNAZIONE,
`RESULT_SECRET=…`, e dal 02/01/2027 lo stesso valore dovunque ricompaia nella risposta) e il segmento segreto nell'URL del connettore (URL_CONNETTORE, con o
senza schema). Stesso limite dei pattern: un segreto senza formato e senza un nome da
segreto davanti (una password scritta a mano dentro una frase) resta scoperto.

COSA NON COPRE, dichiarato invece che taciuto — è precisamente l'errore che questo file
ripara, e ripeterlo qui sarebbe grottesco:
    · nomi di persona di TERZI mai comparsi nell'anagrafica: non c'è modo di saperli senza
      un riconoscitore, e un riconoscitore su testo italiano produce falsi positivi che
      corromperebbero i risultati di ricerca.
    · indirizzi postali, date di nascita, codici fiscali: nessun pattern, oggi.
    · il DB su disco resta in chiaro: questo è mascheramento in uscita, NON cifratura.
      Chi legge il file `.db` vede tutto. È l'altra delle tre, e non è stata scelta.
"""
from __future__ import annotations

import bisect
import functools
import logging
import os
import re
import sqlite3
from collections.abc import Callable, Iterator
from typing import Any

log = logging.getLogger(__name__)

# Attivo per DEFAULT: fail-closed. Si spegne solo con una scelta esplicita e rumorosa,
# perché un interruttore che si spegne da solo (variabile assente, errore di lettura) è
# un presidio che non c'è.
ATTIVA = os.getenv("ARCHIVE_REDACT", "1").strip().lower() not in ("0", "false", "no")
if not ATTIVA:
    # «rumorosa» va mantenuto: senza questa riga lo spegnimento non lasciava traccia
    log.warning("REDAZIONE SPENTA (ARCHIVE_REDACT=%s): le risposte escono senza maschera",
                os.getenv("ARCHIVE_REDACT"))

EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]{2,}\b")
# Telefono: prefisso internazionale opzionale, 8-14 cifre con separatori. Richiede o il
# `+` o almeno 9 cifre, così un anno («2026») o un numero di riga non diventano telefoni.
TELEFONO = re.compile(r"(?<![\w.])(?:\+\d{1,3}[\s.-]?)?(?:\d[\s.-]?){8,13}\d(?![\w.])")

# La sagoma YYYYMMDD-HHMMSS (nomi di bundle e DB: `20260811-190343`) ha 14 cifre
# e un separatore: TELEFONO la ingoia e i nomi degli archivi escono «[telefono
# redatto]» nelle risposte (misurato 28/08/2026 sulle description via MCP).
# L'esenzione è STRETTA — solo la forma esatta data-ora con secolo plausibile:
# tutto il resto resta telefono, perché un'esenzione larga qui è un buco nella
# redazione, non una cortesia.
_TS_COMPATTO = re.compile(r"^(?:19|20)\d{6}[-T]\d{6}$")

# Due sagome che TELEFONO ingoiava e che un telefono non può avere (misurato il 24/09/2026 dal
# vivo, via MCP, sulle schede di Recupero Sessioni: «quota tornata il [telefono redatto]:10 UTC»
# al posto di «2026-09-05 13:10», e gli uuid coi gruppi di sole cifre che uscivano spezzati):
# · una DATA ISO valida (secolo plausibile, mese 01-12, giorno 01-31) con l'ora 00-23 separata
#   da uno spazio o da `T` — TELEFONO si ferma ai due punti, quindi il match è «AAAA-MM-GG HH».
#   STRETTA come `_TS_COMPATTO`: un mese 13 o un giorno 32 restano telefono.
# · un UUID canonico (8-4-4-4-12 esadecimali): non si cerca un telefono DENTRO un uuid. Un
#   uuid è un identificatore tecnico — `CAMPI_ANAGRAFICI` già lo esclude di proposito, perché
#   serve a `get_context` — e la sua forma esatta non è quella di un numero di telefono.
# · (26/09/2026) la stessa data con l'ora scritta coi TRATTINI o coi punti, come nei nomi degli
#   screenshot: «Schermata del 2026-09-24 18-41-38.png» usciva «[telefono redatto]-38.png»
#   (TELEFONO prende «2026-09-24 18-41» e si ferma prima di «-38.png»). Minuti e secondi 00-59,
#   stessa strettezza dell'ora.
_DATA_ORA = re.compile(r"^(?:19|20)\d{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])"
                       r"(?:[ T](?:[01]\d|2[0-3])(?:[-.][0-5]\d(?:[-.][0-5]\d)?)?)?$")
# · (04/10/2026) un TIMESTAMP IN MILLISECONDI a 13 cifre senza separatori, che comincia per 1
#   (dal 2001 al 2033): è l'id dei task di Cline (e di altri programmi), e get_session lo
#   restituiva «[telefono redatto]» proprio a chi lo aveva chiesto (misurato dal vivo via MCP
#   sul DB di prova Roo/Cline). Nessun telefono ha questa forma: un numero NANP col prefisso
#   1 ha 11 cifre, gli italiani cominciano per 0 o per 3, e col `+` davanti il match ha un `+`.
_EPOCH_MS = re.compile(r"^1\d{12}$")
_UUID = re.compile(r"(?<![0-9A-Za-z])[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?![0-9A-Za-z])")


def _tel_o_timestamp(m: "re.Match[str]") -> str:
    t = m.group(0)
    return t if _TS_COMPATTO.match(t) or _DATA_ORA.match(t) or _EPOCH_MS.match(t) else SEGNAPOSTO_TEL


def _telefoni(s: str) -> str:
    """TELEFONO applicato FUORI dagli uuid canonici: il testo si spezza agli uuid, ogni pezzo
    passa dal pattern, gli uuid tornano al loro posto intatti. Un telefono attaccato a un uuid
    senza separatore non esiste (il pattern vuole un confine prima e dopo)."""
    if "-" not in s:
        return _senza_evidenziatori(TELEFONO, s, _tel_o_timestamp)
    parti, i = [], 0
    for u in _UUID.finditer(s):
        parti.append(_senza_evidenziatori(TELEFONO, s[i:u.start()], _tel_o_timestamp))
        parti.append(u.group(0))
        i = u.end()
    parti.append(_senza_evidenziatori(TELEFONO, s[i:], _tel_o_timestamp))
    return "".join(parti)

SEGNAPOSTO_EMAIL = "[email redatta]"
SEGNAPOSTO_TEL = "[telefono redatto]"
SEGNAPOSTO_VALORE = "[dato personale redatto]"
SEGNAPOSTO_CREDENZIALE = "[credenziale redatta]"

# CREDENZIALI IN FORMATO RICONOSCIBILE (27/09/2026). Rilievo della curatrice dei rimandi:
# su un DB claude.ai una ricerca restituiva in chiaro un token GitHub e un URL
# trycloudflare col suo percorso segreto. Stessa filosofia di email e telefoni: si
# maschera ciò che ha un FORMATO; un segreto senza formato (una password scritta a mano)
# resta scoperto, e questo va detto invece di promettere di più.
# I prefissi sono quelli dei fornitori; le lunghezze minime tengono fuori «sk-learn»,
# «AIza.txt» e simili. Si applicano PRIMA dei telefoni: un token Telegram comincia con
# nove cifre, e il pattern del telefono ne mangerebbe metà lasciando in chiaro il resto.
_CHIAVE_INTERA = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S)
_PREFISSI = re.compile(
    r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"
    r"|\bgithub_pat_[A-Za-z0-9_]{40,}"
    r"|\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{32,}"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|\bAIza[0-9A-Za-z_-]{35}\b"
    r"|\bxox[abprs]-[A-Za-z0-9-]{10,}"
    r"|\b\d{8,10}:[A-Za-z0-9_-]{35}\b"
    r"|\btskey-[a-z]+-[A-Za-z0-9-]{8,}"
    r"|AGE-SECRET-KEY-1[A-Z0-9]{50,}")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")
# Un tunnel rapido di Cloudflare è segreto per URL: chi conosce il percorso entra.
# L'host resta (dice DOVE era il servizio), il percorso no.
TRYCLOUDFLARE = re.compile(r"(\bhttps?://[a-z0-9-]+\.trycloudflare\.com)(/[^\s\"'<>)\]]+)")
SEGNAPOSTO_PERCORSO = "/[percorso redatto]"

# SEGRETI SENZA FORMATO, MA ASSEGNATI A UN NOME DA SEGRETO (30/09/2026). Rilievo della
# curatrice: righe «RESULT_SECRET=<32 caratteri>» — l'output dell'installer incollato in
# chat — uscivano in chiaro, e il valore era il gateway_secret IN USO. Il valore non ha
# un prefisso di fornitore, ma l'assegnazione ha una forma: un nome che contiene
# SECRET/TOKEN/PASSWORD/…KEY, un `=` o `:`, un valore lungo con lettere E cifre. È il
# criterio di gitleaks (generic-api-key). Il valore deve avere 16 caratteri e almeno una
# cifra e una lettera: così `OAUTH_ACCESS_TOKEN_LIFETIME: "900"` (una durata) e
# `password = request.form.get(…)` (codice) restano. Il nome resta: dice cosa era.
ASSEGNAZIONE = re.compile(
    r"(?i)(?<![A-Za-z0-9])([A-Za-z0-9_]*(?:secret|token|passw(?:or)?d|pwd|auth_?key"
    r"|api_?key|private_?key|access_?key)[A-Za-z0-9_]*[`\"']?\s*[=:]\s*[`\"']?)"
    r"(?=[A-Za-z0-9_+/=.-]*[0-9])(?=[A-Za-z0-9_+/=.-]*[A-Za-z])[A-Za-z0-9_+/=.-]{16,}")
# Il segreto del gateway sta per costruzione nell'URL del connettore
# (`https://<host>/<SECRET>/<servizio>/mcp`): chi installa deve riceverlo, e incollato in
# chat finiva nell'archivio. Resta l'host e il servizio, va via il segmento.
# Senza chiedere lo schema: il 21/06 l'URL era scritto `host/<segreto>/archive/mcp`
# (rilievo MAPPA-17, 30/09). In cambio il segmento deve avere maiuscole, minuscole e
# cifre, come un `token_urlsafe`: un percorso lungo ma leggibile
# («claude-code-sessions/archive/mcp») resta.
URL_CONNETTORE = re.compile(
    r"(/)(?=[A-Za-z0-9_-]*[A-Z])(?=[A-Za-z0-9_-]*[a-z])(?=[A-Za-z0-9_-]*[0-9])"
    r"[A-Za-z0-9_-]{20,}(/[a-z0-9-]+/mcp\b)")


# Campi dell'anagrafica i cui VALORI vanno mascherati ovunque compaiano. `uuid` no: è un
# identificatore tecnico che serve a `get_context`, e mascherarlo romperebbe la navigazione.
CAMPI_ANAGRAFICI = ("full_name", "display_name", "name", "email_address", "email",
                    "phone_number", "phone", "verified_phone_number")

# Valori dell'anagrafica che l'operatore ha dichiarato PUBBLICI e che quindi non si mascherano
# (26/09/2026). Il caso che l'ha fatto nascere: il `full_name` dell'account claude.ai era
# l'handle pubblico dell'autore — lo stesso nome del repository — e la redazione per valore
# noto lo toglieva da ogni percorso e da ogni etichetta («_chat/corpus-<handle>/…»,
# «-home-<handle>-Scrivania»), rendendo illeggibili i riferimenti che le sessioni si
# scambiano. Vuoto per default: la politica del prodotto non cambia finché l'operatore non
# scrive `ARCHIVE_REDACT_ESENTI` (valori separati da virgola, confronto senza maiuscole).
# Vale SOLO per i valori noti: email e telefoni in formato riconoscibile restano redatti
# comunque, anche se l'operatore ne esentasse uno (non si esenta un pattern per nome).
ESENTI = {v.strip().lower() for v in os.getenv("ARCHIVE_REDACT_ESENTI", "").split(",") if v.strip()}

_MIN_VALORE = 4        # sotto questa lunghezza un valore è troppo generico per essere
                       # mascherato senza falsare i risultati (un nome di 2 lettere
                       # comparirebbe ovunque). Limite dichiarato, non nascosto.


def valori_noti(conn: sqlite3.Connection) -> set[str]:
    """I valori dell'anagrafica presenti in QUESTO indice.

    Torna un insieme vuoto se la tabella non c'è: è corretto, non c'è niente da mascherare. Una lettura che
    FALLISCE invece solleva: «nessun nome» e «non ho potuto leggere i nomi» erano lo stesso valore, e chi chiama
    lo teneva in cache (26/12/2026). I pattern restano comunque attivi.
    """
    out: set[str] = set()
    try:
        righe = conn.execute(
            "SELECT content FROM messages WHERE project = 'account:user'").fetchall()
    except sqlite3.Error as exc:
        if "no such table" in str(exc) or "no such column" in str(exc):
            return out
        raise
    for (corpo,) in righe:
        for riga in (corpo or "").splitlines():
            chiave, _, valore = riga.partition(":")
            if chiave.strip().lower() in CAMPI_ANAGRAFICI:
                v = valore.strip()
                if len(v) >= _MIN_VALORE and v.lower() not in ESENTI:
                    out.add(v)
    return out


# Lo snippet di FTS5 evidenzia la parola cercata con «»: su una ricerca `ghp*` il token
# usciva «ghp»_<resto> e il pattern, spezzato dai marcatori, non lo riconosceva (misurato
# dal vivo sulla 0.62.1, 27/09). Si cerca sul testo SENZA marcatori e si sostituisce il
# tratto corrispondente del testo originale, marcatori compresi.
_EVIDENZIATORI = "«»"


def _senza_evidenziatori(pattern: "re.Pattern[str] | _Cerca", s: str, sostituto) -> str:
    pezzi: list[str] = []
    fine_prec = 0
    if not any(c in s for c in _EVIDENZIATORI):
        for m in pattern.finditer(s):
            pezzi += (s[fine_prec:m.start()], sostituto(m))
            fine_prec = m.end()
        return "".join((*pezzi, s[fine_prec:])) if pezzi else s
    indici = [i for i, c in enumerate(s) if c not in _EVIDENZIATORI]
    pulito = "".join(s[i] for i in indici)
    for m in pattern.finditer(pulito):
        inizio, fine = indici[m.start()], indici[m.end() - 1] + 1
        # un marcatore che apre subito prima o chiude subito dopo fa parte del tratto
        if inizio > 0 and s[inizio - 1] in _EVIDENZIATORI:
            inizio -= 1
        if fine < len(s) and s[fine] in _EVIDENZIATORI:
            fine += 1
        pezzi.append(s[fine_prec:inizio])
        pezzi.append(sostituto(m))
        fine_prec = fine
    pezzi.append(s[fine_prec:])
    return "".join(pezzi)


# IL TEMPO (26/12/2026). Un'espressione che prova ogni inizio, e da ognuno rilegge il tratto che segue, può costare
# molto più della lunghezza del testo, che qui non lo sceglie sempre il proprietario.
# Le espressioni restano la DEFINIZIONE di che cosa si maschera; qui sotto c'è solo un modo di trovarne i posti che
# legge ogni carattere un numero fisso di volte. Lo tiene tests/test_redazione_tempo.py: stesso
# risultato delle espressioni nude su testi a caso, e tempo di una lettura.
class _Cerca:
    """Ciò che `_senza_evidenziatori` chiede a un'espressione, `finditer`, con un cercatore al posto del motore."""

    def __init__(self, trova: "Callable[[str], Iterator[re.Match[str]]]") -> None:
        self.finditer = trova

    def sub(self, sostituto: "Callable[[re.Match[str]], str]", s: str) -> str:
        return _senza_evidenziatori(self, s, sostituto)


def _di_parola(c: str) -> bool:
    return c.isalnum() or c == "_"          # la definizione di `\w` del modulo re


_CONFINE = re.compile(r"\b(?=[\w.+-])")


def _trova_email(s: str) -> "Iterator[re.Match[str]]":
    """Si parte dalla chiocciola: la parte a sinistra è la corsa che le sta attaccata, e fra due chiocciole le corse
    non si sovrappongono. Se da una chiocciola il dominio non torna, non torna da nessun inizio."""
    fine, at = 0, s.find("@")
    while at >= 0:
        i = at
        while i > fine and (_di_parola(s[i - 1]) or s[i - 1] in ".+-"):
            i -= 1
        confine = _CONFINE.search(s, i, at)
        m = EMAIL.match(s, confine.start()) if confine else None
        if m:
            fine = m.end()
            yield m
        at = s.find("@", max(at + 1, fine))


_NOME_DA_SEGRETO = re.compile(r"(?i)secret|token|passw(?:or)?d|pwd|auth_?key|api_?key|private_?key|access_?key")
_PAROLA_ASCII = re.compile(r"(?i)[A-Za-z0-9_]*")
_SEPARATORE = re.compile(r"[`\"']?\s*[=:]\s*[`\"']?")
_VALORE = re.compile(r"(?i)[A-Za-z0-9_+/=.-]*")
# con `(?i)` la classe [a-z] prende anche quattro lettere che non sono ASCII (ſ, K, İ, ı)
_IN_PAROLA_ASCII = frozenset(c for c in map(chr, range(0x2200)) if re.match(r"(?i)[A-Za-z0-9_]", c))


def _trova_assegnazioni(s: str) -> "Iterator[re.Match[str]]":
    """Si parte dal nome da segreto. Tutti i nomi dentro la stessa parola danno la stessa risposta, quindi una parola
    si guarda una volta; e di una corsa di caratteri da valore si ricordano la fine, l'ultima cifra e l'ultima
    lettera, che valgono per ogni nome che ci cade dentro."""
    fine = 0
    fine_corsa = cifra = lettera = -1
    for nome in _NOME_DA_SEGRETO.finditer(s):
        if nome.start() < fine:
            continue
        i = nome.start()
        while i > fine and s[i - 1] in _IN_PAROLA_ASCII:
            i -= 1
        parola = _PAROLA_ASCII.match(s, nome.end())
        dopo = fine = parola.end()          # type: ignore[union-attr]
        sep = _SEPARATORE.match(s, dopo)
        if not sep:
            continue
        v = sep.end()
        if v >= fine_corsa:
            fine_corsa = _VALORE.match(s, v).end()      # type: ignore[union-attr]
            corsa = s[v:fine_corsa]
            cifra = v + max(corsa.rfind(x) for x in "0123456789")
            lettera = v + len(corsa.rstrip("0123456789_+/=.-")) - 1
            if cifra < v:
                cifra = -1
        if fine_corsa - v < 16 or cifra < v or lettera < v:
            continue
        m = ASSEGNAZIONE.match(s, i)
        if m:
            fine = m.end()
            yield m


# LO STESSO SEGRETO, PIÙ IN LÀ (02/01/2027). «export NOME=valore» era coperto, e la riga che il terminale stampa dopo un
# `echo $NOME` no: lì il valore è solo, senza il nome accanto. Un valore riconosciuto una volta si toglie in tutta la
# RISPOSTA, non nel solo messaggio: il comando e la sua uscita sono spesso due messaggi. Lo stesso per il segmento segreto
# nell'URL del connettore.
# Si ricorda solo ciò che ha l'aria di un segreto: una corsa di 10 o più lettere e cifre mescolate. Un percorso, un nome di
# file («client_secret_2024.json») o un uuid accanto a un nome da segreto restano coperti lì, e leggibili altrove.
# ⚠️ E non si ricorda ciò che nella risposta è un IDENTIFICATIVO (l'id di un messaggio, il nome di un archivio): un id può
# essere uno sha1, che ha la forma di un segreto, e a chi scrive in un gruppo basterebbe «secret=<id>» per renderlo
# irraggiungibile (rilievo di chi ha riletto la cura).
_PEZZO = re.compile(r"[A-Za-z0-9_+-]+")
_MESCOLATA = re.compile(r"[A-Za-z0-9]{10,}")
_TRATTO = re.compile(r".+", re.S)
_COLORE = re.compile(r"[0-9]{1,3}m")
_BORDI = "./=_"
_CAMPI_ID = re.compile(r"(?i)uuid|^(?:id|ids|db|db_name|name|project|source|sessione|session_?id|stirpe|stirpi_dichiarate|mancanti)$")
_STESSO_INIZIO = 8          # quanti valori con lo stesso primo pezzo si provano: è ciò che tiene lineare il tempo
_LUNGO = 1_000              # oltre, un valore fatto di più pezzi non si ricorda: nessun segreto è così
_TAGLIATO = 8               # quanti caratteri di un valore ricordato bastano, al bordo del testo, per dire che è lui
_FORSE_TAGLIATO = 380       # il ramo vettoriale taglia a 400 caratteri senza segno; un po' meno, perché i «» qui non ci sono più


class Ricordati:
    """I segreti visti in una risposta, pronti per essere cercati altrove leggendo ogni carattere un numero fisso di volte:
    quanti sono lo decide chi ha scritto il testo."""

    def __init__(self, valori: "set[str] | frozenset[str]" = frozenset()) -> None:
        self.valori = frozenset(valori)
        self.per_pezzo: dict[str, list[str]] = {}
        for v in sorted(self.valori, key=lambda x: (-len(x), x)):
            stessi = self.per_pezzo.setdefault(_PEZZO.match(v).group(0).rstrip("_"), [])     # type: ignore[union-attr]
            if len(stessi) < _STESSO_INIZIO:
                stessi.append(v)
        self.dritti = sorted(self.valori)
        self.rovesci = sorted(v[::-1] for v in self.valori)

    def __bool__(self) -> bool:
        return bool(self.valori)

    @staticmethod
    def _comincia(ordinati: list[str], pezzo: str) -> bool:
        i = bisect.bisect_left(ordinati, pezzo)
        return len(pezzo) >= _TAGLIATO and i < len(ordinati) and ordinati[i].startswith(pezzo)

    def trova(self, s: str) -> "Iterator[re.Match[str]]":
        fine = 0
        # Solo un testo che può essere stato tagliato: se no un campo corto intero (un id, un nome, chi parla) sarebbe sempre
        # «al bordo», e a chi scrive basterebbe `secret=<quel campo>x` per farlo sparire
        in_testa = 1 if s.startswith("…") else -1
        in_coda = len(s) - 1 if s.endswith("…") else len(s) if len(s) >= _FORSE_TAGLIATO else -1
        for m in _PEZZO.finditer(s):
            if m.start() < fine:
                continue
            for i, f in self._tagli(s, *m.span()):
                fino = self._fin_dove(s, i, f)
                # al bordo del testo il valore può essere tagliato: la finestra comincia e finisce dove capita
                if not fino and (m.end() == in_coda and self._comincia(self.dritti, s[i:f])
                                 or m.start() == in_testa and self._comincia(self.rovesci, s[i:f][::-1])):
                    fino = f
                if fino:
                    fine = fino
                    yield _TRATTO.match(s, i, fino)         # type: ignore[misc]
                    break

    @staticmethod
    def _tagli(s: str, i: int, f: int) -> "Iterator[tuple[int, int]]":
        """Le letture di un pezzo: com'è, senza i segni ai bordi (una riga di diff), e senza ciò che un terminale o un JSON
        gli attaccano davanti (un a capo scritto, un colore)."""
        inizi = [i]
        if s[i - 1:i] == "\\" and s[i] in "ntr":
            inizi.append(i + 1)
        elif s[i - 1:i] in ("[", ";") and (colore := _COLORE.match(s, i, f)):
            inizi.append(colore.end())
        for a in inizi:
            for bordi in ("_", "_+-"):
                b = a
                while b < f and s[b] in bordi:
                    b += 1
                c = f
                while c > b and s[c - 1] in bordi:
                    c -= 1
                if b < c and (bordi == "_" or s[a] in "+-_" or s[f - 1] in "+-_"):
                    yield b, c

    def _fin_dove(self, s: str, i: int, f: int) -> int:
        """Dove finisce il segreto ricordato che comincia in `i`; 0 se non ce n'è uno."""
        pezzo = s[i:f]
        for v in self.per_pezzo.get(pezzo, ()):
            e = i + len(v)
            if s.startswith(v, i) and not (s[e:e + 1].isascii() and s[e:e + 1].isalnum()):
                return e
        return f if pezzo in self.valori else 0


def _da_ricordare(valore: str) -> bool:
    if len(valore) < 16 or not _PEZZO.match(valore) or _UUID.fullmatch(valore):
        return False
    if len(valore) > _LUNGO and not _PEZZO.fullmatch(valore):
        return False
    return any(not m.group(0).isalpha() and not m.group(0).isdigit() for m in _MESCOLATA.finditer(valore))


def segreti_visti(oggetto: Any, intatti: frozenset[str] = frozenset()) -> Ricordati:
    """I valori scritti accanto a un nome da segreto, o nell'URL del connettore, in tutte le stringhe di `oggetto`."""
    visti: set[str] = set()
    identificativi = set(intatti)
    da_guardare: list[tuple[Any, bool]] = [(oggetto, False)]
    while da_guardare:
        o, e_un_id = da_guardare.pop()
        if isinstance(o, dict):
            da_guardare.extend((v, isinstance(k, str) and bool(_CAMPI_ID.search(k))) for k, v in o.items())
        elif isinstance(o, (list, tuple)):
            da_guardare.extend((v, e_un_id) for v in o)
        elif isinstance(o, str):
            if e_un_id:
                identificativi.add(o)
            pulito = o.replace("«", "").replace("»", "")
            valori = [m.group(0)[len(m.group(1)):] for m in _trova_assegnazioni(pulito)]
            valori += [m.group(0)[1:-len(m.group(2))] for m in URL_CONNETTORE.finditer(pulito)]
            visti.update(v.rstrip(_BORDI).lstrip("=_") for v in valori if not v.startswith("."))
    return Ricordati({v for v in visti if _da_ricordare(v) and v not in identificativi})


_CHIAVE_INIZIO = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
_CHIAVE_FINE = re.compile(r"-----END [A-Z ]*PRIVATE KEY-----")
_JWT_INIZIO = re.compile(r"\beyJ")
_JWT_CORSA = re.compile(r"[A-Za-z0-9_-]*")
_JWT_RESTO = re.compile(r"\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")


def _inizi_chiave(s: str) -> "Callable[[int], int | None]":
    """Dove comincia il prossimo blocco intero. L'ultima fine si cerca una volta: un inizio che la precede è intero."""
    ultima = max((m.start() for m in _CHIAVE_FINE.finditer(s)), default=-1)

    def prossimo(da: int) -> "int | None":
        m = _CHIAVE_INIZIO.search(s, da) if da <= ultima else None
        return m.start() if m and m.end() <= ultima else None
    return prossimo


def _inizi_jwt(s: str) -> "Callable[[int], int | None]":
    """Gli inizi dentro la stessa corsa hanno la stessa fine e lo stesso seguito: si ricordano da una chiamata
    all'altra."""
    fine, buono = -1, False

    def prossimo(da: int) -> "int | None":
        nonlocal fine, buono
        m = _JWT_INIZIO.search(s, da)
        while m:
            if m.start() >= fine:
                fine = _JWT_CORSA.match(s, m.start()).end()     # type: ignore[union-attr]
                buono = _JWT_RESTO.match(s, fine) is not None
            if buono and fine - m.end() >= 8:
                return m.start()
            m = _JWT_INIZIO.search(s, fine)
        return None
    return prossimo


def _trova_credenziali(s: str) -> "Iterator[re.Match[str]]":
    """Le tre famiglie insieme, sempre la più a sinistra, come farebbe l'espressione unica. Di ognuna si tiene solo
    l'inizio; il tratto intero si legge quando tocca a lei, se no un prefisso che ne mangia l'inizio lo fa rileggere."""
    def prefissi(da: int) -> "int | None":
        m = _PREFISSI.search(s, da)
        return m.start() if m else None
    famiglie = ((_inizi_chiave(s), _CHIAVE_INTERA), (prefissi, _PREFISSI), (_inizi_jwt(s), _JWT))
    prossimi = [f(0) for f, _ in famiglie]
    while any(p is not None for p in prossimi):
        i, quale = min((p, k) for k, p in enumerate(prossimi) if p is not None)
        m = famiglie[quale][1].match(s, i)
        if m is None:       # non succede: ogni inizio è già stato provato. Se succedesse si fermerebbe qui, non in giro
            raise RuntimeError("redazione: un inizio provato non torna")
        yield m
        qui = m.end()
        prossimi = [f(qui) if p is not None and p < qui else p for (f, _), p in zip(famiglie, prossimi)]


def _trova_coda(s: str) -> "Iterator[re.Match[str]]":
    """Conta solo ciò che arriva alla fine del testo: si cerca nell'ultima corsa, più lo spazio di un prefisso con i
    due punti (dieci cifre e il segno)."""
    i = len(s) - s.endswith("…")
    while i and (s[i - 1].isascii() and s[i - 1].isalnum() or s[i - 1] in "_.-"):
        i -= 1
    m = _CODA.search(s, max(0, i - 11))
    if m:
        yield m


# I BORDI DELLA FINESTRA (audit della doc, 27/09/2026). Lo snippet di FTS5 è una finestra
# di token che comincia e finisce dove capita, anche a metà di una credenziale, e lo segna
# con «…»; il ramo vettoriale di search_ibrida taglia il contenuto a 400 caratteri senza
# segno. Il pattern completo non c'è più e il pezzo restava in chiaro. Tre regole:
# - CODA: un prefisso noto seguito da almeno 8 caratteri e poi dalla fine del testo;
# - TESTA: dopo il «…» iniziale, una corsa di almeno 20 caratteri base62 con maiuscole,
#   minuscole e cifre insieme (un hash esadecimale, un identificatore o un percorso no);
# - CHIAVE PRIVATA a metà: dal BEGIN senza END alla fine, dall'inizio all'END senza BEGIN.
_CODA = re.compile(
    r"(?<![A-Za-z0-9])(?:gh[pousr]_|github_pat_|sk-(?:ant-|proj-)?|xox[abprs]-|AIza|AKIA"
    r"|tskey-|AGE-SECRET-KEY-1|eyJ|(?<![-:])\d{8,10}:)[A-Za-z0-9_.-]{8,}…?\Z")
# ⚠️ Le cifre del token Telegram NON valgono attaccate a un trattino o a due punti: in
# «memory:legacy-20260926:<nome Project>» la coda `20260926:Nome` ha la forma di un token
# tagliato, e le etichette dei Project uscivano «[credenziale redatta]» (MAPPA-17, 30/09).
# La finestra di FTS5 comincia sempre a un confine di token (unicode61: una corsa
# alfanumerica), quindi basta guardare la PRIMA corsa: deve avere 20 caratteri o più e
# maiuscole, minuscole e cifre insieme. Un percorso con i trattini («-home-…-Scrivania-»)
# comincia con una corsa corta e resta. Presa la corsa, si prende anche la coda del
# token (`_`/`-` e altro alfanumerico), che è ancora segreto.
_TESTA = re.compile(r"\A…(?=[A-Za-z0-9]*[A-Z])(?=[A-Za-z0-9]*[a-z])(?=[A-Za-z0-9]*[0-9])"
                    r"[A-Za-z0-9]{20,}(?![A-Za-z0-9])[A-Za-z0-9_-]*")
_CHIAVE_SENZA_FINE = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*\Z", re.S)
_CHIAVE_SENZA_INIZIO = re.compile(r"\A.*?-----END [A-Z ]*PRIVATE KEY-----", re.S)


@functools.lru_cache(maxsize=32)
def _pattern_noti(noti: frozenset[str]) -> "re.Pattern[str]":
    """Un pattern solo per i valori noti: senza maiuscole (un nome si scrive come capita)
    e passato da `_senza_evidenziatori` come gli altri — «Mario» Rossi usciva in chiaro."""
    return re.compile("|".join(re.escape(v) for v in sorted(noti, key=len, reverse=True)),
                      re.I)


# I NOMI DEI DATABASE (30/11/2026). Il nome di un archivio è un identificatore tecnico, come
# l'uuid: serve a chi legge per RICHIAMARE (`db_name=…`). Misurato dal vivo via MCP: due
# archivi col nome che finisce in «<quattro cifre>-AAAAMMGG» uscivano da `list_databases` e
# da `senza_indice` come «…-[telefono redatto]» (dodici cifre e un trattino: la sagoma di un
# telefono), e quel nome non si poteva più riusare. Nelle CHIAVI dei dizionari (`per_db`)
# lo stesso nome usciva già intero: `maschera` non tocca le chiavi.
# ⚠️ STRETTA, e la stretta è il punto (rilettura di chi non ha scritto il codice, 30/11): un
# archivio può chiamarsi come una cosa che la redazione DEVE coprire (l'export di una casella
# col suo indirizzo, un export di Telegram col numero, un file col nome di un token). Esentare
# «ogni nome che i pattern storpiano» toglierebbe la maschera a quell'indirizzo o a quel
# numero in TUTTI i testi restituiti, in silenzio, per il solo fatto che un file si chiama
# così. Perciò un nome si esenta solo se:
# · lo cambia il SOLO pattern dei telefoni: un nome a forma di email, di credenziale o di
#   percorso segreto resta mascherato (l'elenco lo mostra storpiato: è il segnale di rinominarlo);
# · OGNI tratto che il pattern prenderebbe contiene una data AAAAMMGG valida (la sagoma
#   misurata: un numero d'ordine e la data del caricamento). «telegram-<dieci cifre>» no;
# · il nome non è tutto un numero.
# Residuo dichiarato: poche cifre attaccate alla data con un trattino (cinque o sei e la data)
# passano. È meno di un numero di telefono, sta in un nome che l'admin ha scelto e che l'elenco
# mostra comunque; stringere ancora vorrebbe dire indovinare quante cifre ha un numero d'ordine.
# E vale solo dove il nome compare intero, fra due confini che non siano lettere o cifre; i
# valori NOTI dell'anagrafica si tolgono PRIMA (un nome che ne contiene uno non esentato resta
# mascherato); un nome spezzato dai marcatori «» di uno snippet non si riconosce.
# Il resto del testo, attorno al nome, passa dai pattern come sempre. Un effetto nuovo, innocuo
# ma da sapere: in «<nome-esentato>@dominio» il nome resta e ciò che segue non è più
# un'email, quindi il dominio esce in chiaro.
_DATA_COMPATTA = re.compile(r"(?<!\d)(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])(?!\d)")


def _nome_esentabile(nome: str) -> bool:
    """True se il nome di un database è storpiato dal solo pattern dei telefoni, per via di
    una data (vedi sopra). Tutto il resto resta alla redazione."""
    if not nome or _formati_senza_telefoni(nome) != nome:
        return False
    presi = [m.group(0) for m in TELEFONO.finditer(nome) if _tel_o_timestamp(m) == SEGNAPOSTO_TEL]
    if not presi or not all(_DATA_COMPATTA.search(t) for t in presi):
        return False
    return _telefoni(nome) not in (nome, SEGNAPOSTO_TEL)


@functools.lru_cache(maxsize=8)
def _pattern_intatti(intatti: frozenset[str]) -> "re.Pattern[str] | None":
    esentati = sorted((n for n in intatti if _nome_esentabile(n)), key=len, reverse=True)
    if not esentati:
        return None
    return re.compile(r"(?<![0-9A-Za-z])(?:" + "|".join(re.escape(n) for n in esentati)
                      + r")(?![0-9A-Za-z])")


def maschera_testo(s: str, noti: set[str] | None = None,
                   intatti: frozenset[str] = frozenset(), segreti: Ricordati | None = None) -> str:
    """Redige credenziali, email, telefoni e i valori noti dentro una stringa.
    `intatti`: i nomi dei database caricati, che i pattern non devono storpiare.
    `segreti`: quelli di `segreti_visti`; se mancano si cercano in `s`."""
    if not s:
        return s
    segreti = segreti_visti(s, intatti) if segreti is None else segreti
    # I valori noti PRIMA dei pattern: così un'email dell'anagrafica esce come
    # «[dato personale redatto]» e non come «[email redatta]» — due segnaposti diversi
    # direbbero a chi legge quale dei due meccanismi l'ha presa, che è un'informazione
    # sull'anagrafica. Uniformare qui costa nulla e non lascia quell'indizio.
    if noti:
        s = _senza_evidenziatori(_pattern_noti(frozenset(noti)), s,
                                 lambda m: SEGNAPOSTO_VALORE)
    protetti = _pattern_intatti(intatti) if intatti else None
    if protetti is None:
        return _formati(s, segreti)
    parti, i = [], 0
    for m in protetti.finditer(s):
        parti.append(_formati(s[i:m.start()], segreti))
        parti.append(m.group(0))
        i = m.end()
    parti.append(_formati(s[i:], segreti))
    return "".join(parti)


def _formati(s: str, segreti: Ricordati | None = None) -> str:
    """Ciò che si riconosce dalla FORMA: credenziali, percorsi segreti, email, telefoni."""
    return _telefoni(_formati_senza_telefoni(s, segreti)) if s else s


def _formati_senza_telefoni(s: str, segreti: Ricordati | None = None) -> str:
    s = _senza_evidenziatori(_Cerca(_trova_credenziali), s, lambda m: SEGNAPOSTO_CREDENZIALE)
    s = _senza_evidenziatori(_Cerca(_trova_assegnazioni), s, lambda m: m.group(1) + SEGNAPOSTO_CREDENZIALE)
    s = _senza_evidenziatori(URL_CONNETTORE, s,
                             lambda m: m.group(1) + SEGNAPOSTO_CREDENZIALE + m.group(2))
    for bordo in (_CHIAVE_SENZA_FINE, _CHIAVE_SENZA_INIZIO, _Cerca(_trova_coda)):
        s = _senza_evidenziatori(bordo, s, lambda m: SEGNAPOSTO_CREDENZIALE)
    s = _senza_evidenziatori(_TESTA, s, lambda m: "…" + SEGNAPOSTO_CREDENZIALE)
    s = _senza_evidenziatori(TRYCLOUDFLARE, s,
                             lambda m: m.group(1) + SEGNAPOSTO_PERCORSO)
    s = _senza_evidenziatori(_Cerca(_trova_email), s, lambda m: SEGNAPOSTO_EMAIL)
    if not segreti:
        return s
    # I segreti ricordati DOPO tutto ciò che ha una forma: messi prima, spezzavano una credenziale più grande che ne contiene
    # uno (un JWT, un tunnel, un'email), e il resto usciva in chiaro. E prima dei telefoni, che ne spezzerebbero uno loro.
    return _senza_evidenziatori(_Cerca(segreti.trova), s, lambda m: SEGNAPOSTO_CREDENZIALE)


def maschera(oggetto: Any, noti: set[str] | None = None,
             intatti: frozenset[str] = frozenset(), segreti: Ricordati | None = None) -> Any:
    """Applica la redazione ricorsivamente a stringhe dentro dict/list/tuple.

    Ricorsiva e non «sui campi che so»: un campo nuovo in una riga di risultato
    nascerebbe scoperto, ed è la forma di difetto che abbiamo misurato sette volte in
    una notte — il presidio segue la forma del dato invece del rischio.
    """
    if not ATTIVA:
        return oggetto
    segreti = segreti_visti(oggetto, intatti) if segreti is None else segreti
    if isinstance(oggetto, str):
        return maschera_testo(oggetto, noti, intatti, segreti)
    if isinstance(oggetto, dict):
        # un identificativo non passa mai dai ricordati: chi scrive un messaggio non decide che cosa si può richiamare
        return {k: maschera(v, noti, intatti, Ricordati() if isinstance(k, str) and _CAMPI_ID.search(k) else segreti)
                for k, v in oggetto.items()}
    if isinstance(oggetto, (list, tuple)):
        tipo = type(oggetto)
        return tipo(maschera(v, noti, intatti, segreti) for v in oggetto)
    return oggetto
