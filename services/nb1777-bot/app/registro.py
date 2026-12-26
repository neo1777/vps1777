"""Il log del bot, senza il token (H81, 11/10/2026).

python-telegram-bot parla con Telegram via httpx, e httpx scrive a INFO ogni richiesta con
l'URL intero, che contiene il token: `https://api.telegram.org/bot<id>:<token>/…`. Col
livello del bot a INFO, il token finiva nel log del container ogni 10 secondi. Due difese:
httpx e httpcore a WARNING (le richieste riuscite non si scrivono più), e un filtro sul
gestore che maschera `bot<id>:<token>` in qualunque riga, compreso il testo di
un'eccezione (un errore di rete può riportare l'URL).
"""
from __future__ import annotations

import logging
import re
import sys
import time
from collections.abc import Callable
from typing import Any, TextIO

# «bot» sta davanti negli indirizzi; il messaggio con cui la libreria riporta un token rifiutato lo dà nudo
_TOKEN = re.compile(r"(?:bot|(?<![0-9A-Za-z]))\d{5,}:[A-Za-z0-9_-]{20,}")
_RUMOROSI = ("httpx", "httpcore")


class MascheraToken(logging.Filter):
    """Riscrive il messaggio e il traceback della riga con il token mascherato."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            testo = record.getMessage()
        except Exception:  # noqa: BLE001 — argomenti che non tornano: la riga esce lo stesso, ripulita
            try:
                testo = f"{record.msg} {record.args!r}"
            except Exception:  # noqa: BLE001 — un argomento che non si sa nemmeno descrivere
                testo = "(riga di registro che non si può comporre)"
            record.msg, record.args = testo, None
        if _TOKEN.search(testo):
            record.msg = _TOKEN.sub("bot<redatto>", testo)
            record.args = None
        if record.exc_info and not record.exc_text:
            try:
                record.exc_text = logging.Formatter().formatException(record.exc_info)
            except Exception:  # noqa: BLE001 — una traccia che non si formatta non esce in chiaro
                record.exc_text, record.exc_info = "(traccia non formattabile: tolta dal filtro del token)", None
        if record.exc_text and _TOKEN.search(record.exc_text):
            record.exc_text = _TOKEN.sub("bot<redatto>", record.exc_text)
        if record.stack_info:
            record.stack_info = _TOKEN.sub("bot<redatto>", record.stack_info)
        return True


def _fabbrica(maschera: MascheraToken) -> Callable[..., logging.LogRecord]:
    def record_senza_token(*a: Any, **k: Any) -> logging.LogRecord:
        record = logging.LogRecord(*a, **k)
        maschera.filter(record)
        return record
    return record_senza_token


def configura_log(livello: str, *, stream: TextIO | None = None) -> None:
    logging.Formatter.converter = time.gmtime      # l'ora dei log in UTC, con la Z
    logging.basicConfig(
        level=livello.upper(),
        format="%(asctime)sZ %(levelname)s [%(name)s] %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
        stream=stream or sys.stdout,
        force=True,
    )
    maschera = MascheraToken()
    for h in logging.root.handlers:
        h.addFilter(maschera)
    # Il filtro sui gestori copre quelli di adesso. Uno aggiunto dopo, o appeso a un registro suo,
    # scriverebbe il token in chiaro (26/12/2026): la riga si ripulisce dove nasce.
    logging.setLogRecordFactory(_fabbrica(maschera))
    for nome in _RUMOROSI:
        logging.getLogger(nome).setLevel(logging.WARNING)
