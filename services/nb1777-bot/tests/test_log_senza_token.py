"""Il token del bot non finisce nei log (H81, 11/10/2026).

python-telegram-bot parla con Telegram via httpx, e httpx scrive a INFO ogni richiesta con
l'URL intero: `https://api.telegram.org/bot<id>:<token>/getUpdates`. Col livello del bot a
INFO, il token finiva nel log del container ogni 10 secondi (trovato dal vivo l'11/10).
Due difese: il logger di httpx (e httpcore) a WARNING, e un filtro sul gestore del log che
maschera `bot<id>:<token>` in qualunque riga, anche nel testo di un'eccezione.

Stdlib: `configura_log` non importa python-telegram-bot.
"""
from __future__ import annotations

import io
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import registro  # noqa: E402

FINTO = "bot" + "1234567890" + ":" + "AAE0finto_fi" + "nto-finto_finto_finto_fint"   # composto qui: nessuno scanner lo scambia per un token vero


def _log_in(buf: io.StringIO) -> None:
    for h in list(logging.root.handlers):
        logging.root.removeHandler(h)
    registro.configura_log("INFO", stream=buf)


def test_httpx_non_scrive_le_richieste_a_info():
    buf = io.StringIO()
    _log_in(buf)
    logging.getLogger("httpx").info('HTTP Request: POST https://api.telegram.org/%s/getUpdates "200"', FINTO)
    logging.getLogger("httpcore").info("connect %s", FINTO)
    assert buf.getvalue() == ""
    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING


def test_il_token_si_maschera_anche_negli_altri_log():
    buf = io.StringIO()
    _log_in(buf)
    logging.getLogger("telegram.ext").warning("NetworkError su https://api.telegram.org/%s/getMe", FINTO)
    try:
        raise RuntimeError(f"connessione caduta: https://api.telegram.org/{FINTO}/send")
    except RuntimeError:
        logging.getLogger("nb1777-bot").exception("errore handler")
    out = buf.getvalue()
    assert "AAE0finto" not in out and "1234567890:" not in out
    assert out.count("bot<redatto>") == 2


def test_i_log_del_bot_restano():
    buf = io.StringIO()
    _log_in(buf)
    logging.getLogger("nb1777-bot").info("bot starting")
    assert "bot starting" in buf.getvalue()


def test_un_gestore_nato_dopo_scrive_senza_token():
    """26/12/2026: il filtro stava solo sui gestori presenti all'avvio. Una libreria che ne aggiunge uno
    suo scriveva il token in chiaro."""
    _log_in(io.StringIO())
    buf = io.StringIO()
    log = logging.getLogger("libreria.col.suo.gestore")
    log.handlers[:], log.propagate = [logging.StreamHandler(buf)], False
    log.warning("rifiutato https://api.telegram.org/%s/getMe", FINTO)
    log.warning("due posti %s %s", FINTO)            # scritta male: esce lo stesso, e senza token
    r = log.makeRecord("x", logging.INFO, "f", 1, "pila", (), None, sinfo=f"File x, in getMe {FINTO}")
    assert r.stack_info == "File x, in getMe bot<redatto>"
    assert "AAE0finto" not in buf.getvalue() and buf.getvalue().count("bot<redatto>") == 2
