"""Compito 10, due difetti curati dopo la 0.98.66: prima queste prove erano rosse.

1. Un file illeggibile nella cartella ha ruolo «illeggibile» (app/db.py): `check_term`
   senza nome lo esclude dal perimetro (db.py) e non lo scrive in `saltati`.
2. `describe` legge `_DBS[name]` fuori da ogni try (db.py): se il registro si
   ricarica a giro avviato e un DB è sparito, cade con KeyError invece di saltarlo.

Finto niente; nel secondo caso si avvolge `fts.db_stats_conn`, che viene eseguita vera.
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

pytest.importorskip("pydantic_settings")

_SERVIZIO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def db(tmp_path, monkeypatch):
    mio = lambda m: m.split(".")[0] == "app"          # noqa: E731
    monkeypatch.syspath_prepend(str(_SERVIZIO))
    prima = {m: sys.modules.pop(m) for m in list(sys.modules) if mio(m)}
    for n in ("a", "b"):
        c = sqlite3.connect(tmp_path / f"{n}.db")
        c.execute("CREATE TABLE messages(uuid TEXT PRIMARY KEY, project, ts, content)")
        c.commit()
        c.close()
    monkeypatch.setenv("ARCHIVE_DB_DIR", str(tmp_path))
    monkeypatch.delenv("ARCHIVE_DB_PATHS", raising=False)
    from app import db as modulo
    yield modulo
    for m in [m for m in sys.modules if mio(m)]:
        del sys.modules[m]
    sys.modules.update(prima)


def test_check_term_nomina_il_file_illeggibile(db, tmp_path):
    (tmp_path / "rotto.db").write_bytes(b"questo non e' un database " * 100)
    r = db.check_term("flutter")
    assert "rotto" in [s["db"] for s in r.get("saltati", [])]


def test_describe_regge_un_db_che_sparisce(db, tmp_path, monkeypatch):
    vera = db.fts.db_stats_conn

    def con_effetto(conn):
        esito = vera(conn)
        if (tmp_path / "b.db").exists():
            (tmp_path / "b.db").unlink()
            db.reload_registry()
        return esito

    monkeypatch.setattr(db.fts, "db_stats_conn", con_effetto)
    assert [d["name"] for d in db.describe()] == ["a"]
