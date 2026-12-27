"""Il bot d'esempio è ciò che uno copia: il token non deve uscire nei suoi registri.

httpx scrive a INFO ogni richiesta con l'indirizzo intero, che contiene il token, e un errore di rete lo riporta nella
traccia. È lo stesso difetto curato nel bot di serie (H81): qui si prova con i registri veri, uno per strada."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[2] / "plugins" / "example-bot" / "app" / "__main__.py"
TOKEN = "123456789:" + "Aa1_" * 9

PROVA = """
import importlib.util, logging, sys, types
for nome in ("telegram", "telegram.ext"):
    m = types.ModuleType(nome); sys.modules[nome] = m
    for x in ("Update", "Application", "CommandHandler"): setattr(m, x, object)
    m.ContextTypes = types.SimpleNamespace(DEFAULT_TYPE=object)
s = importlib.util.spec_from_file_location("bot", sys.argv[1]); b = importlib.util.module_from_spec(s); s.loader.exec_module(b)
b.configura_log()
url = "https://api.telegram.org/bot" + sys.argv[2] + "/getUpdates"
logging.getLogger("httpx").info('HTTP Request: POST %s "HTTP/1.1 200 OK"', url)
logging.getLogger("httpx").warning("lento: %s", url)
altro = logging.getLogger("libreria"); altro.propagate = False; altro.addHandler(logging.StreamHandler(sys.stdout))
altro.error("dal suo registro %s", url)
try:
    raise OSError("non raggiungo " + url)
except OSError:
    b.log.exception("rete")
b.log.error("The token `%s` was rejected by the server.", sys.argv[2])
b.log.warning("pila", stack_info=True)
class Rotta(Exception):
    def __str__(self): raise ValueError("no")
b.log.info("%d argomenti che non tornano", "x", 3)
b.log.info("riga normale %s", "resta")
"""


def test_il_token_non_esce_da_nessuna_strada():
    r = subprocess.run([sys.executable, "-c", PROVA, str(APP), TOKEN], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    tutto = r.stdout + r.stderr
    assert TOKEN not in tutto and TOKEN[10:] not in tutto
    assert tutto.count("bot<redatto>") == 4, tutto       # avviso, registro suo, traccia, token rifiutato
    assert "200 OK" not in tutto, "le richieste riuscite non si scrivono"
    assert "riga normale resta" in tutto and "OSError" in tutto and "non si può comporre" in tutto


RIFIUTATO = """
import asyncio, importlib.util, os, sys, types
class InvalidToken(Exception): pass
class App:
    updater = types.SimpleNamespace(running=False); running = False; giri = 0
    def add_handler(self, h): pass
    async def initialize(self):
        App.giri += 1
        if App.giri == 3: raise SystemExit(7) if sys.argv[3] == "rifiutato" else None
        raise InvalidToken("The token `" + sys.argv[2] + "` was rejected by the server.")
    async def start(self): raise RuntimeError("avvio rotto con " + sys.argv[2])
    async def shutdown(self): pass
class Costruttore:
    def token(self, t): return self
    def build(self): return App()
for nome in ("telegram", "telegram.ext"):
    m = types.ModuleType(nome); sys.modules[nome] = m
    m.Update = object; m.CommandHandler = lambda *a: None
    m.Application = types.SimpleNamespace(builder=Costruttore); m.ContextTypes = types.SimpleNamespace(DEFAULT_TYPE=object)
os.environ.update(TELEGRAM_BOT_TOKEN=sys.argv[2], OWNER_ID="7"); os.environ.pop("TELEGRAM_BOT_TOKEN_FILE", None)
s = importlib.util.spec_from_file_location("bot", sys.argv[1]); b = importlib.util.module_from_spec(s); s.loader.exec_module(b)
vera = asyncio.sleep
b.asyncio.sleep = lambda s: vera(0)
if sys.argv[3] == "dopo":
    async def ok(self): pass
    App.initialize = ok
b.main()
"""


@pytest.mark.parametrize("caso, esce", [("rifiutato", 7), ("dopo", 1)])
def test_un_token_rifiutato_non_finisce_nella_traccia(tmp_path, caso, esce):
    """La libreria mette il token intero nel messaggio dell'errore; se nessuno lo prende, Python lo stampa da sé su
    stderr, che è il registro del container, senza passare da nessun filtro (rilievo della rilettura, 26/12/2026)."""
    r = subprocess.run([sys.executable, "-c", RIFIUTATO, str(APP), TOKEN, caso], capture_output=True, text=True, timeout=60,
                       env={**os.environ, "BOT_HEARTBEAT_FILE": str(tmp_path / "battito")})
    tutto = r.stdout + r.stderr
    assert r.returncode == esce, tutto
    assert TOKEN not in tutto and TOKEN[10:] not in tutto
    assert "InvalidToken" in tutto if caso == "rifiutato" else "avvio rotto con bot<redatto>" in tutto


def test_il_registro_si_configura_prima_di_partire():
    corpo = APP.read_text(encoding="utf-8").split("def main() -> None:")[1]
    assert corpo.index("configura_log()") < corpo.index("asyncio.run(")
