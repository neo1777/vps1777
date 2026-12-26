"""Entry point esempio bot Telegram plugin."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import sys
from pathlib import Path
from typing import Any

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

# con «bot» davanti negli indirizzi, da solo nel messaggio con cui la libreria riporta un token rifiutato
_TOKEN = re.compile(r"(?:bot|(?<![0-9A-Za-z]))\d{5,}:[A-Za-z0-9_-]{20,}")
_crea_riga = logging.getLogRecordFactory()


def _riga_senza_token(*a: Any, **k: Any) -> logging.LogRecord:
    """Ogni indirizzo dell'API di Telegram contiene il token (`…/bot<id>:<token>/…`), e chi scrive un errore di rete
    lo riporta. La riga si ripulisce dove nasce, così vale per ogni libreria e per ogni registro."""
    riga = _crea_riga(*a, **k)
    try:
        testo = riga.getMessage()
    except Exception:  # noqa: BLE001 (argomenti che non tornano: una riga di registro non ferma il bot)
        testo, riga.msg, riga.args = "", "(riga di registro che non si può comporre)", None
    if riga.exc_info:
        try:
            riga.exc_text = _TOKEN.sub("bot<redatto>", logging.Formatter().formatException(riga.exc_info))
        except Exception:  # noqa: BLE001 (una traccia che non si formatta non esce in chiaro)
            riga.exc_text, riga.exc_info = "(traccia che non si può comporre)", None
    if riga.stack_info:
        riga.stack_info = _TOKEN.sub("bot<redatto>", riga.stack_info)
    if _TOKEN.search(testo):
        riga.msg, riga.args = _TOKEN.sub("bot<redatto>", testo), None
    return riga


def configura_log() -> None:
    logging.basicConfig(level="INFO", stream=sys.stdout, force=True)
    logging.setLogRecordFactory(_riga_senza_token)
    # e le richieste riuscite, una ogni dieci secondi, non servono a nessuno
    for nome in ("httpx", "httpcore"):
        logging.getLogger(nome).setLevel(logging.WARNING)


log = logging.getLogger("example-bot")


def _read_token() -> str:
    """Il token dal file indicato, oppure dall'ambiente SOLO se nessun file è stato indicato.

    Se `TELEGRAM_BOT_TOKEN_FILE` è impostato e il file non c'è, non si ripiega in silenzio
    sulla variabile d'ambiente: una configurazione sbagliata deve fermare il bot, non farlo
    partire con un altro token.
    """
    path = os.environ.get("TELEGRAM_BOT_TOKEN_FILE", "")
    if path:
        try:
            return Path(path).read_text(encoding="utf-8").strip()
        except OSError as e:
            log.error("TELEGRAM_BOT_TOKEN_FILE=%s non si legge (%s)", path, type(e).__name__)
            return ""
    return os.environ.get("TELEGRAM_BOT_TOKEN", "")


# Il battito: il healthcheck del compose guarda l'età di questo file. Un bot non ha una porta da
# interrogare; un file toccato dal ciclo di eventi dice che il processo c'è E che il ciclo gira.
HEARTBEAT_FILE = Path(os.environ.get("BOT_HEARTBEAT_FILE", "/tmp/example-bot.heartbeat"))
HEARTBEAT_OGNI_S = 30


async def _batti() -> None:
    while True:
        try:
            HEARTBEAT_FILE.touch()
        except OSError as e:
            log.warning("battito non scritto (%s): il container risulterà non sano", type(e).__name__)
        await asyncio.sleep(HEARTBEAT_OGNI_S)


def _owner_id() -> int:
    """L'unico utente a cui il bot risponde. 0 = nessuno (chiuso finché non lo imposti)."""
    try:
        return int(os.environ.get("OWNER_ID", "0") or "0")
    except ValueError:
        return 0


def autorizzato(user_id: int | None, owner: int) -> bool:
    """Un bot che gira sulla tua macchina non risponde a chiunque lo trovi: solo al proprietario."""
    return bool(owner) and user_id == owner


async def cmd_start(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    utente = update.effective_user
    if not autorizzato(utente.id if utente else None, _owner_id()):
        log.info("messaggio ignorato: non viene dal proprietario")
        return
    if msg:
        await msg.reply_text("Ciao da example-bot (plugin vps1777).")


async def _collegati(app: Application) -> None:
    """Il primo contatto con Telegram, finché non riesce. Dell'errore si scrive solo il TIPO: con un token rifiutato
    il messaggio della libreria lo contiene per intero."""
    attesa = 5.0
    while True:
        try:
            await app.initialize()
            return
        except Exception as e:  # noqa: BLE001 (rete, tempo scaduto, token rifiutato)
            log.warning("Telegram non risponde all'avvio (%s): riprovo fra %.0f s", type(e).__name__, attesa)
            await asyncio.sleep(attesa)
            attesa = min(attesa * 2, 300.0)


async def run() -> None:
    token = _read_token()
    if not token:
        log.error("TOKEN mancante — exiting")
        sys.exit(1)
    if not _owner_id():
        log.warning("OWNER_ID non impostato: il bot parte ma non risponde a nessuno")
    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", cmd_start))
    battito = asyncio.create_task(_batti())
    try:
        await _collegati(app)
        await app.start()
        await app.updater.start_polling()
        await asyncio.Event().wait()
    finally:
        battito.cancel()
        if app.updater.running:
            await app.updater.stop()
        if app.running:
            await app.stop()
        await app.shutdown()


def main() -> None:
    configura_log()
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
    except Exception:  # noqa: BLE001 (se lo stampasse Python, la traccia non passerebbe dalla ripulitura)
        log.exception("il bot si è fermato")
        sys.exit(1)


if __name__ == "__main__":
    main()
