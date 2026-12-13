"""
Redazione dei segreti dai log — stdlib-only, testabile senza il runtime.

Il gateway espone il reverse-proxy MCP su `/<GATEWAY_SECRET>/<service>/…`: il
secret è nel PATH, e quindi finisce nella request line dell'access-log di
uvicorn (e a valle in Caddy/Cloudflare). Un log d'accesso con dentro il secret
è un leak continuo — ogni chiamata MCP legittima lo deposita in chiaro.

Questo filtro di logging lo sostituisce con `***` in ogni record che passa
dagli handler a cui è agganciato. È una difesa a valle: NON sostituisce la
rotazione del secret, ma smette di produrne di nuovi in chiaro.
"""
from __future__ import annotations

import logging
import re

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
_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")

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
    return _JWT.sub("***", testo)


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

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        red = redigi(msg, self._secrets)
        if red != msg:
            record.msg = red
            record.args = ()
        self._traccia(record)
        return True  # non scarta mai: reda e lascia passare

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


def install(secrets: list[str]) -> None:
    """Aggancia RedactSecrets a tutti gli handler del root logger (dove uvicorn
    con log_config=None emette anche l'access-log). Idempotente per handler."""
    filt = RedactSecrets(secrets)
    root = logging.getLogger()
    for h in root.handlers:
        if not any(isinstance(f, RedactSecrets) for f in h.filters):
            h.addFilter(filt)
