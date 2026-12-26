"""Compito 3: la scrittura attraverso il gateway, `_scrivi_via_gateway` (app/db.py).

Oggi la sostituisce tests/test_ruolo.py.

Finto solo il gateway: un server HTTP vero su 127.0.0.1, porta 0. set_description, set_ruolo,
_scrivi_via_gateway e _leggi_segreto sono quelle vere.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

pytest.importorskip("pydantic_settings")

_SERVIZIO = Path(__file__).resolve().parents[1]
SEGRETO = "segreto" + "-di-" + "prova-" + "9f3a"


@pytest.fixture()
def db(tmp_path, monkeypatch):
    mio = lambda m: m.split(".")[0] == "app"          # noqa: E731
    monkeypatch.syspath_prepend(str(_SERVIZIO))
    prima = {m: sys.modules.pop(m) for m in list(sys.modules) if mio(m)}
    sqlite3.connect(tmp_path / "arch.db").executescript(
        "CREATE TABLE messages(uuid TEXT PRIMARY KEY, project, ts, content);")
    monkeypatch.setenv("ARCHIVE_DB_DIR", str(tmp_path))
    monkeypatch.delenv("ARCHIVE_DB_PATHS", raising=False)
    monkeypatch.delenv("ARCHIVE_DESC_SECRET_FILE", raising=False)
    monkeypatch.setenv("ARCHIVE_DESC_SECRET", SEGRETO)
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setenv("NO_PROXY", "*")
    from app import db as modulo
    yield modulo
    for m in [m for m in sys.modules if mio(m)]:
        del sys.modules[m]
    sys.modules.update(prima)


@pytest.fixture()
def gateway(monkeypatch):
    stato = {"richieste": [], "codice": 200, "risposta": {"ok": True, "n": 7}}

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            corpo = self.rfile.read(int(self.headers["Content-Length"]))
            stato["richieste"].append((self.path, dict((k.lower(), v) for k, v in self.headers.items()),
                                       json.loads(corpo)))
            uscita = json.dumps(stato["risposta"]).encode()
            self.send_response(stato["codice"])
            self.send_header("Content-Length", str(len(uscita)))
            self.end_headers()
            self.wfile.write(uscita)

        def log_message(self, *_a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), H)
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    monkeypatch.setenv("GATEWAY_INTERNAL_BASE", f"http://127.0.0.1:{server.server_port}/")
    yield stato
    server.shutdown()
    server.server_close()
    t.join(2)


def test_descrizione_e_ruolo_arrivano_con_rotta_corpo_e_segreto(db, gateway):
    r = db.set_description("arch", "testo di prova")
    assert r == {"db": "arch", "description": "testo di prova", "via": "gateway",
                 "esito": {"ok": True, "n": 7}}
    assert db.set_ruolo("arch", "  Primario ")["ruolo"] == "primario"
    assert db.set_ruolo("arch", "")["ruolo"] == db.RUOLO_NON_DICHIARATO
    assert [(p, c) for p, _h, c in gateway["richieste"]] == [
        ("/internal/archive/description", {"db": "arch", "description": "testo di prova"}),
        ("/internal/archive/ruolo", {"db": "arch", "ruolo": "primario"}),
        ("/internal/archive/ruolo", {"db": "arch", "ruolo": ""}),
    ]
    for _p, h, _c in gateway["richieste"]:
        assert h["x-vps1777-archive-desc"] == SEGRETO
        assert h["content-type"] == "application/json"


@pytest.mark.parametrize("codice", [403, 500])
def test_un_rifiuto_diventa_un_errore_col_codice_e_senza_segreto(db, gateway, codice):
    gateway["codice"] = codice
    gateway["risposta"] = {"error": "rifiuto-sintetico"}
    with pytest.raises(RuntimeError) as exc:
        db.set_ruolo("arch", "primario")
    msg = str(exc.value)
    assert str(codice) in msg and "rifiuto-sintetico" in msg
    assert SEGRETO not in msg and SEGRETO not in repr(exc.value)
    assert len(gateway["richieste"]) == 1


def test_gateway_spento(db, monkeypatch):
    spento = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    porta = spento.server_port
    spento.server_close()
    monkeypatch.setenv("GATEWAY_INTERNAL_BASE", f"http://127.0.0.1:{porta}")
    with pytest.raises(RuntimeError) as exc:
        db.set_description("arch", "x")
    assert isinstance(exc.value.__cause__, urllib.error.URLError)
    assert SEGRETO not in str(exc.value)


def test_un_db_che_non_esiste_non_fa_partire_niente(db, gateway):
    with pytest.raises(KeyError):
        db.set_description("fantasma", "x")
    with pytest.raises(KeyError):
        db.set_ruolo("fantasma", "primario")
    assert gateway["richieste"] == []
