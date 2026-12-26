"""Compito 4: `_leggi_segreto` (app/db.py): variabile, file, file illeggibile o mancante.

Nessuna prova esistente la esegue (tests/test_ruolo.py sostituisce tutto il canale).

Finto niente: il gateway è un server HTTP vero su 127.0.0.1 che conta le richieste.
«Illeggibile» = il percorso è una cartella (dà OSError anche quando la prova gira da root).
"""
from __future__ import annotations

import json
import logging
import sqlite3
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

pytest.importorskip("pydantic_settings")

_SERVIZIO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def db(tmp_path, monkeypatch):
    mio = lambda m: m.split(".")[0] == "app"          # noqa: E731
    monkeypatch.syspath_prepend(str(_SERVIZIO))
    prima = {m: sys.modules.pop(m) for m in list(sys.modules) if mio(m)}
    dati = tmp_path / "dati"
    dati.mkdir()
    sqlite3.connect(dati / "arch.db").executescript(
        "CREATE TABLE messages(uuid TEXT PRIMARY KEY, project, ts, content);")
    monkeypatch.setenv("ARCHIVE_DB_DIR", str(dati))
    for v in ("ARCHIVE_DB_PATHS", "ARCHIVE_DESC_SECRET", "ARCHIVE_DESC_SECRET_FILE"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setenv("NO_PROXY", "*")
    from app import db as modulo
    yield modulo
    for m in [m for m in sys.modules if mio(m)]:
        del sys.modules[m]
    sys.modules.update(prima)


@pytest.fixture()
def gateway(monkeypatch):
    segreti: list[str] = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            segreti.append(self.headers["x-vps1777-archive-desc"])
            uscita = json.dumps({"ok": True}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(uscita)))
            self.end_headers()
            self.wfile.write(uscita)

        def log_message(self, *_a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), H)
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    monkeypatch.setenv("GATEWAY_INTERNAL_BASE", f"http://127.0.0.1:{server.server_port}")
    yield segreti
    server.shutdown()
    server.server_close()
    t.join(2)


def test_dal_file_e_la_variabile_vince(db, gateway, tmp_path, monkeypatch):
    dal_file, da_env = "dal" + "-file-" + "41c", "da" + "-env-" + "77b"
    f = tmp_path / "segreto"
    f.write_text(f"  {dal_file}\n", encoding="utf-8")
    monkeypatch.setenv("ARCHIVE_DESC_SECRET_FILE", str(f))
    assert db._leggi_segreto() == dal_file
    db.set_description("arch", "x")
    monkeypatch.setenv("ARCHIVE_DESC_SECRET", f" {da_env} ")
    db.set_description("arch", "x")
    assert gateway == [dal_file, da_env]


def test_senza_niente_non_parte(db, gateway):
    assert db._leggi_segreto() == ""
    with pytest.raises(RuntimeError):
        db.set_description("arch", "x")
    assert gateway == []


@pytest.mark.parametrize(("caso", "tipo"), [("manca", "FileNotFoundError"),
                                            ("cartella", "IsADirectoryError")])
def test_file_che_non_si_legge(db, gateway, tmp_path, monkeypatch, caplog, caso, tipo):
    percorso = tmp_path / "s"
    if caso == "cartella":
        percorso.mkdir()
    monkeypatch.setenv("ARCHIVE_DESC_SECRET_FILE", str(percorso))
    with caplog.at_level(logging.WARNING, logger="app.db"):
        with pytest.raises(RuntimeError):
            db.set_ruolo("arch", "primario")
    assert gateway == []
    avvisi = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any(tipo in a for a in avvisi), avvisi
