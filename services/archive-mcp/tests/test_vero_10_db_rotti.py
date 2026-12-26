"""Compito 10: `check_term`, `list_projects`, `archive_stats`, `describe` (app/db.py,
2109, 2158): DB senza colonne, DB illeggibile, più DB insieme, DB in scrittura o che sparisce.

Il budget di check_term è in tests/test_budget.py e il perimetro per ruolo in
tests/test_perimetro_ruoli.py: non si ripetono.

Finto niente. Per i rami KeyError un'«altra chiamata» toglie un DB a ciclo avviato,
avvolgendo una funzione di fts che viene comunque eseguita vera.
"""
from __future__ import annotations

import logging
import sqlite3
import sys
from pathlib import Path

import pytest

pytest.importorskip("pydantic_settings")

_SERVIZIO = Path(__file__).resolve().parents[1]
SANI = {"sano", "sano2"}


def _sano(percorso: Path) -> None:
    c = sqlite3.connect(percorso)
    c.executescript(
        "CREATE TABLE messages(uuid TEXT PRIMARY KEY, project, ts, content);"
        "CREATE VIRTUAL TABLE messages_fts USING fts5(uuid, project, ts, content, "
        "content='messages', content_rowid='rowid');"
        "INSERT INTO messages VALUES ('u1', 'chat', '2026-01-01', 'parliamo di flutter');"
        "INSERT INTO messages_fts(messages_fts) VALUES ('rebuild');")
    c.commit()
    c.close()


@pytest.fixture()
def db(tmp_path, monkeypatch):
    mio = lambda m: m.split(".")[0] == "app"          # noqa: E731
    monkeypatch.syspath_prepend(str(_SERVIZIO))
    prima = {m: sys.modules.pop(m) for m in list(sys.modules) if mio(m)}
    for n in SANI:
        _sano(tmp_path / f"{n}.db")
    c = sqlite3.connect(tmp_path / "monco.db")          # niente project, ts, indice FTS
    c.execute("CREATE TABLE messages(uuid TEXT PRIMARY KEY, content)")
    c.execute("INSERT INTO messages VALUES ('m1', 'flutter')")
    c.commit()
    c.close()
    (tmp_path / "rotto.db").write_bytes(b"questo non e' un database " * 100)
    monkeypatch.setenv("ARCHIVE_DB_DIR", str(tmp_path))
    monkeypatch.delenv("ARCHIVE_DB_PATHS", raising=False)
    from app import db as modulo
    yield modulo
    for con in getattr(modulo._LOCALE, "conns", {}).values():
        con._chiudi_davvero()
    for m in [m for m in sys.modules if mio(m)]:
        del sys.modules[m]
    sys.modules.update(prima)


def _saltati(esito: dict) -> set:
    return {(s["db"], s["ramo"]) for s in esito.get("saltati", [])}


def test_check_term_un_db_rotto_non_nasconde_gli_altri(db):
    r = db.check_term("flutter")
    assert {n: v["count_term"] for n, v in r["per_db"].items()} == {"sano": 1, "sano2": 1}
    assert ("monco", "fts") in _saltati(r) and r["parziale"] is True
    r = db.check_term("flutter", "rotto")
    assert r["per_db"] == {} and _saltati(r) == {("rotto", "fts")}


@pytest.mark.parametrize("funzione", ["list_projects", "archive_stats"])
def test_elenchi_gli_altri_restano_e_il_rotto_va_nel_log(db, caplog, funzione):
    with caplog.at_level(logging.WARNING, logger="app.db"):
        righe = getattr(db, funzione)()
    assert {r["db"] for r in righe} == SANI and all(r["rows"] == 1 for r in righe)
    assert any("monco" in r.getMessage() for r in caplog.records)
    assert getattr(db, funzione)("rotto") == []


def test_describe_dice_quali_non_ha_letto(db):
    schede = {d["name"]: d for d in db.describe()}
    assert set(schede) == SANI | {"monco", "rotto"}
    assert {n for n, d in schede.items() if d.get("non_letto")} == {"monco", "rotto"}
    assert schede["sano"]["rows"] == 1 and schede["sano"]["labels"] == 1


def test_un_db_in_scrittura_si_salta(db, tmp_path):
    db._da_navigare("")                 # i ruoli si leggono prima del caricamento
    (tmp_path / "sano2.db-journal").write_bytes(b"caricamento in corso")
    r = db.check_term("flutter")
    assert set(r["per_db"]) == {"sano"} and ("sano2", "db") in _saltati(r)
    assert {x["db"] for x in db.list_projects()} == {"sano"}
    assert {x["db"] for x in db.archive_stats()} == {"sano"}
    assert "sano2" not in {d["name"] for d in db.describe()}


@pytest.mark.parametrize(("funzione", "dentro"), [
    ("check_term", "count_conn"), ("list_projects", "projects_conn"),
    ("archive_stats", "stats_by_period_conn")])
def test_un_db_che_sparisce_a_giro_avviato(db, tmp_path, monkeypatch, funzione, dentro):
    vera = getattr(db.fts, dentro)

    def con_effetto(*a, **k):
        if (tmp_path / "sano2.db").exists():
            (tmp_path / "sano2.db").unlink()
            db.reload_registry()
        return vera(*a, **k)

    monkeypatch.setattr(db.fts, dentro, con_effetto)
    if funzione == "check_term":
        r = db.check_term("flutter", "")
        assert set(r["per_db"]) == {"sano"} and ("sano2", "db") in _saltati(r)
    else:
        assert {x["db"] for x in getattr(db, funzione)()} == {"sano"}
