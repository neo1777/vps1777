"""
Redazione dei segreti dai log — stdlib-only, testabile senza il runtime.

Il gateway espone il reverse-proxy MCP su `/<GATEWAY_SECRET>/<service>/…`: il
secret è nel PATH, e quindi finisce nella request line dell'access-log di
uvicorn (e a valle in Caddy/Cloudflare). Un log d'accesso con dentro il secret
è un leak continuo — ogni chiamata MCP legittima lo deposita in chiaro.

Questo modulo lo sostituisce con `***` in ogni riga di registro, dove la riga
nasce (vedi `install`). È una difesa a valle: NON sostituisce la
rotazione del secret, ma smette di produrne di nuovi in chiaro.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any

# Segreti che NON conosciamo in anticipo, ma di cui conosciamo il POSTO (prova B, 23/11/2026: due
# revisori su tre l'hanno visto sul codice pulito). I link firmati di nb1777 portano il gettone
# nella query (`/scarica/<nome>?t=…`) o nel percorso (`/carica/<gettone>`): l'access-log di uvicorn
# scrive la riga di richiesta intera, e il filtro toglieva solo il segreto del gateway. Chi legge
# il log poteva scaricare un artefatto o caricare un file finché il gettone era valido.
_FORME = (
    (re.compile(r"""([?&]t=)[^\s&"'<>)]+"""), r"\1***"),
    (re.compile(r"""(/carica/)[^\s/?"'<>)]+"""), r"\1***"),
)

# Un JWT (bearer, refresh, cookie firmato) nasce a ogni richiesta: nessuna lista lo conosce, ma
# la forma sì — tre pezzi base64url separati da punti, il primo che comincia per `eyJ` (è
# `{"` in base64). Non è la difesa che conta (quella è non scrivere il testo di chi chiama):
# è un aiuto a costo quasi nullo per quando un gettone finisce dentro un messaggio d'errore.
# Il testo si taglia in tratti di pezzi separati da un punto, e ogni tratto si guarda una volta sola: il
# lavoro cresce con la lunghezza della riga e basta (`++` e `*+` non tornano indietro).
_TRATTI = re.compile(r"[A-Za-z0-9_-]++(?:\.[A-Za-z0-9_-]++)*+")
_JWT_MINIMO = 8     # caratteri di ogni pezzo; nel primo, dopo `eyJ`


def _senza_jwt(m: re.Match[str]) -> str:
    tratto = m.group()
    if "." not in tratto or "eyJ" not in tratto:
        return tratto
    pezzi, out, i = tratto.split("."), [], 0
    while i < len(pezzi):
        k = pezzi[i].find("eyJ")
        if (k >= 0 and len(pezzi[i]) - k >= 3 + _JWT_MINIMO and i + 2 < len(pezzi)
                and min(len(pezzi[i + 1]), len(pezzi[i + 2])) >= _JWT_MINIMO):
            out.append(pezzi[i][:k] + "***")
            i += 3
        else:
            out.append(pezzi[i])
            i += 1
    return ".".join(out)

# Sotto questa lunghezza un valore NON entra nella lista dei segreti da togliere: un segreto
# corto (configurazione sbagliata) trasformerebbe in asterischi ogni testo che lo contiene per
# caso. Chi costruisce la lista lo dice a voce alta: un segreto così corto è già un problema.
LUNGHEZZA_MINIMA = 12

# I segreti che il gateway conosce e che chi chiama potrebbe scrivere in una richiesta. Sono i
# NOMI delle proprietà delle impostazioni. Non c'è l'hash della password: non è un valore che
# chi chiama può mettere in una richiesta senza conoscerlo già.
SEGRETI_NOTI = ("effective_gateway_secret", "effective_archive_desc_secret",
                "effective_signing_secret", "effective_bot_token", "effective_webapp_secret")


def segreti_da_redigere(impostazioni: object) -> tuple[list[str], list[str], list[str]]:
    """(valori da togliere, nomi dei segreti troppo corti per essere tolti, nomi che le
    impostazioni NON hanno).

    Il terzo elenco esiste perché una proprietà rinominata, o un refuso in `SEGRETI_NOTI`,
    farebbe uscire quel segreto dalla lista senza che nessuno lo veda: con le impostazioni vere
    deve essere vuoto (lo controlla una prova), e chi chiama lo mostra.

    Per ogni segreto entra anche la variante codificata per URL, quando è diversa: il token
    del bot ha i due punti, e dentro un indirizzo arriva come `%3A`. Una proprietà che manca o
    che solleva (impostazioni parziali, come nelle prove) vale come segreto non configurato."""
    from urllib.parse import quote
    valori: list[str] = []
    corti: list[str] = []
    mancanti: list[str] = []
    for nome in SEGRETI_NOTI:
        try:
            v = getattr(impostazioni, nome)
        except Exception:  # noqa: BLE001 — manca, o non si legge: non ferma chi scrive, e si dice
            mancanti.append(nome)
            continue
        if not isinstance(v, str) or not v:
            continue
        if len(v) < LUNGHEZZA_MINIMA:
            corti.append(nome)
            continue
        valori.append(v)
        # dentro un indirizzo il segreto arriva codificato, e le cifre esadecimali possono
        # essere maiuscole (`%3A`) o minuscole (`%3a`): si tolgono tutte e due le scritture
        codificato = quote(v, safe="")
        if codificato != v:
            valori.append(codificato)
            minuscolo = re.sub(r"%[0-9A-F]{2}", lambda m: m.group(0).lower(), codificato)
            if minuscolo != codificato:
                valori.append(minuscolo)
    return valori, corti, mancanti


def redigi(testo: str, segreti: list[str] | tuple[str, ...]) -> str:
    """Il testo senza i segreti: UNA regola, usata dal filtro dei registri e dall'audit.

    Toglie i segreti della lista (i più lunghi prima: se uno è prefisso di un altro, il più
    lungo va sostituito per primo) e poi le forme di cui si conosce il posto ma non il valore."""
    for sec in sorted({s for s in segreti if s}, key=len, reverse=True):
        if sec in testo:
            testo = testo.replace(sec, "***")
    for forma, con in _FORME:
        testo = forma.sub(con, testo)
    return _TRATTI.sub(_senza_jwt, testo)


def _alla_meglio(record: logging.LogRecord) -> str:
    """Il testo di una riga coi segnaposti che non tornano. Non solleva: la chiama anche la fabbrica."""
    try:
        return f"{record.msg} {record.args!r}"
    except Exception:  # noqa: BLE001 — un argomento che non si sa nemmeno descrivere
        return "(riga di registro che non si può comporre)"


class RedactSecrets(logging.Filter):
    """Sostituisce le stringhe-segreto con `***` nel testo formattato del record.

    Riceve la lista dei segreti (già risolti). I vuoti sono ignorati. Il replace
    avviene sul messaggio già interpolato (`record.getMessage()`), poi si azzerano
    gli args perché il messaggio è ora una stringa letterale.

    Una riga non è solo il messaggio: la TRACCIA di un'eccezione (`exc_info`) e la pila
    chiesta con `stack_info` le aggiunge il formattatore, dopo il filtro. Fino al 13/12/2026
    uscivano com'erano: il testo di un'eccezione non gestita che portava l'indirizzo della
    richiesta lasciava nei registri il segreto del gateway o un gettone. Ora la traccia si
    formatta QUI, si ripulisce e resta scritta nel record (`exc_text`): il formattatore usa
    quel testo, non riformatta dall'eccezione.

    Limite: regge con un formattatore che rispetta `exc_text`, come quello standard che il
    gateway usa. L'eccezione resta nel record (`exc_info`): un formattatore che ricostruisce
    la traccia da lì per conto suo (certi formattatori a JSON lo fanno) la rimetterebbe in
    chiaro. Chi cambia formattatore deve rifare questa prova con quello."""

    def __init__(self, secrets: list[str]) -> None:
        super().__init__()
        # ordina per lunghezza decrescente: se un segreto è prefisso di un altro,
        # il più lungo va sostituito prima (evita redazioni parziali).
        self._secrets = sorted({s for s in secrets if s}, key=len, reverse=True)
        self._segno = object()      # chi ha ripulito un record: MAI `self`, che si porterebbe dietro i segreti

    def filter(self, record: logging.LogRecord) -> bool:
        if self._gia_ripulito(record):
            return True
        try:
            msg = record.getMessage()
        except Exception:  # noqa: BLE001 — segnaposti e argomenti che non tornano: un errore di chi scrive la riga
            # Fino al 26/12/2026 sollevava in chi scrive (il filtro gira fuori dalla rete di `emit`). La riga
            # esce, ripulita, con gli argomenti in coda.
            msg = _alla_meglio(record)
            record.msg, record.args = msg, ()
        red = redigi(msg, self._secrets)
        if red != msg:
            record.msg = red
            record.args = ()
        self._traccia(record)
        record.ripulito = (self._segno, *self._contenuto(record))
        return True  # non scarta mai: reda e lascia passare

    @staticmethod
    def _contenuto(record: logging.LogRecord) -> tuple[Any, ...]:
        return record.msg, record.args, record.exc_text, record.stack_info

    def _gia_ripulito(self, record: logging.LogRecord) -> bool:
        """Da questo stesso filtro, e da allora non è cambiato niente: la fabbrica e il gestore non fanno due
        volte lo stesso lavoro. Si confrontano gli oggetti, perché `makeLogRecord` riempie il record DOPO.
        Limite: un argomento che si può modificare (una lista), cambiato fra la fabbrica e il gestore, esce
        com'è. Nel gateway non lo fa nessuno."""
        visto = getattr(record, "ripulito", None)
        if record.exc_info and not record.exc_text:
            return False                # un'eccezione aggiunta dopo: la traccia è ancora da ripulire
        return (isinstance(visto, tuple) and visto[0] is self._segno
                and all(a is b for a, b in zip(visto[1:], self._contenuto(record), strict=True)))

    def _traccia(self, record: logging.LogRecord) -> None:
        if record.exc_info and not record.exc_text:
            try:
                record.exc_text = logging.Formatter().formatException(record.exc_info)
            except Exception:  # noqa: BLE001 — una traccia che non si formatta non esce in chiaro
                record.exc_text = "(traccia non formattabile: tolta dal filtro dei segreti)"
                record.exc_info = None
        if record.exc_text:
            record.exc_text = redigi(record.exc_text, self._secrets)
        if record.stack_info:
            record.stack_info = redigi(record.stack_info, self._secrets)


# La fabbrica dei record che c'era prima della nostra: `install` chiamata due volte non la avvolge due volte.
_FABBRICA_DI_PRIMA: Callable[..., logging.LogRecord] | None = None


def install(secrets: list[str]) -> None:
    """Toglie i segreti da OGNI riga, dove la riga nasce.

    Fino al 26/12/2026 il filtro stava solo sui gestori del registro radice presenti in quel momento: un
    gestore aggiunto dopo, o appeso a un registro suo, scriveva in chiaro, e nessuno lo vedeva (rilettura
    del 13/12). Ora la redazione sta nella FABBRICA dei record: ogni riga, di qualunque registro e per
    qualunque gestore, presente o futuro, nasce già senza segreti. Il filtro resta sui gestori di adesso,
    per i record che non passano dalla fabbrica (`logging.makeLogRecord`, un inoltro da un altro
    processo). Si può richiamare con altri segreti: valgono gli ultimi.

    ⚠️ La ripulitura viene PRIMA dei filtri messi sui registri: uno che decide guardando `args` li trova
    vuoti quando la riga conteneva un segreto. `__main__._da_registrare` lo regge (in quel caso scrive)."""
    global _FABBRICA_DI_PRIMA
    filt = RedactSecrets(secrets)
    if _FABBRICA_DI_PRIMA is None:
        _FABBRICA_DI_PRIMA = logging.getLogRecordFactory()
    prima = _FABBRICA_DI_PRIMA

    def fabbrica(*a: Any, **k: Any) -> logging.LogRecord:
        record = prima(*a, **k)
        filt.filter(record)
        return record

    logging.setLogRecordFactory(fabbrica)
    for h in logging.getLogger().handlers:
        for vecchio in [f for f in h.filters if isinstance(f, RedactSecrets)]:
            h.removeFilter(vecchio)
        h.addFilter(filt)
