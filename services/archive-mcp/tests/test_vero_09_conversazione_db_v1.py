"""Compito 9, un difetto curato dopo la 0.98.66: prima questa prova era rossa.

Su un DB delle prime versioni (uuid, project, ts, content) `get_context` funziona, ma
`get_conversation` no: il ripiego lineare chiede la colonna `sender` (app/fts.py) e
l'archivio viene detto «non letto, riprova fra poco», per sempre. Nessun finto.
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

pytest.importorskip("pydantic_settings")

_SERVIZIO = Path(__file__).resolve().parents[1]


def test_la_conversazione_di_un_db_v1_si_legge(tmp_path, monkeypatch):
    mio = lambda m: m.split(".")[0] == "app"          # noqa: E731
    monkeypatch.syspath_prepend(str(_SERVIZIO))
    c = sqlite3.connect(tmp_path / "v1.db")
    c.execute("CREATE TABLE messages(uuid TEXT PRIMARY KEY, project, ts, content)")
    c.execute("INSERT INTO messages VALUES ('u1', 'p', '2026-01-01', 'testo di prova')")
    c.commit()
    c.close()
    monkeypatch.setenv("ARCHIVE_DB_DIR", str(tmp_path))
    monkeypatch.delenv("ARCHIVE_DB_PATHS", raising=False)
    prima = {m: sys.modules.pop(m) for m in list(sys.modules) if mio(m)}
    try:
        from app import db
        assert [r["uuid"] for r in db.get_context("u1", "v1")] == ["u1"]
        assert [r["uuid"] for r in db.get_conversation("u1", "v1")] == ["u1"]
    finally:
        for m in [m for m in sys.modules if mio(m)]:
            del sys.modules[m]
        sys.modules.update(prima)
