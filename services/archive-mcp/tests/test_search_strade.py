"""`db.search` su più database: ciò che fa attorno alla ricerca, coi pezzi sotto sostituiti.

Le altre prove usano database veri e guardano che cosa si trova. Qui: un database che non si
lascia leggere viene annotato fra i saltati (non taciuto), la connessione si chiude sempre,
ogni riga porta la freschezza del suo database, l'ordine fra database è quello chiesto, il
limite è globale, e i doppioni si tolgono solo quando si cerca in più database.
"""
from __future__ import annotations

import sqlite3
import sys
import types
from pathlib import Path

import pytest

_SERVIZIO = Path(__file__).resolve().parents[1]


class _SettingsFinte:
    def __init__(self, cartella: Path) -> None:
        self.archive_db_dir = str(cartella)
        self.archive_db_paths: dict[str, Path] = {}
        self.archive_model_dir = str(cartella / "modello")


@pytest.fixture
def banco(tmp_path, monkeypatch):
    """(db, righe, stato, visto): `righe` dice che cosa trova ogni database, `stato` come si
    comporta, `visto` raccoglie le annotazioni e le chiusure."""
    sys.path.insert(0, str(_SERVIZIO))
    for mod in [m for m in list(sys.modules) if m == "app" or m.startswith("app.")]:
        del sys.modules[mod]
    finte = types.ModuleType("app.settings")
    finte.get_settings = lambda: _SettingsFinte(tmp_path)   # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.settings", finte)
    from app import db, fts
    righe: dict[str, list[dict]] = {"a": [], "b": []}
    stato: dict[str, str] = {}
    visto: list[tuple] = []

    class Conn:
        def __init__(self, nome: str) -> None:
            self.nome = nome

        def close(self) -> None:
            visto.append(("close", self.nome))

    def apri(nome: str) -> Conn:
        if stato.get(nome) == "sporco":
            raise db.ArchivioSporco("journal caldo")
        return Conn(nome)

    def cerca(conn: Conn, query: str, **k) -> list[dict]:
        if stato.get(conn.nome) == "rotto":
            raise sqlite3.DatabaseError("file is not a database")
        return [dict(r) for r in righe[conn.nome]]

    monkeypatch.setattr(db, "_maybe_reload", lambda: None)
    monkeypatch.setattr(db, "_perimetro", lambda d, r: ([d] if d else ["a", "b"], []))
    monkeypatch.setattr(db, "_DBS", {"a": "/x/a.db", "b": "/x/b.db"})
    monkeypatch.setattr(db, "_snapshot", lambda p: f"fotografia di {p}")
    monkeypatch.setattr(db, "_open", apri)
    monkeypatch.setattr(db, "_chi_parla", lambda conn, rows: None)
    monkeypatch.setattr(db, "_nota_sporco", lambda nome, exc, *a, **k: visto.append(("saltato", nome, k.get("motivo", ""))))
    monkeypatch.setattr(fts, "search_conn", cerca)
    return db, righe, stato, visto


def test_un_database_che_non_si_legge_viene_annotato_e_gli_altri_rispondono(banco):
    db, righe, stato, visto = banco
    righe["b"] = [{"uuid": "u1", "rank": -1.0}]
    stato["a"] = "sporco"
    assert [r["db"] for r in db.search("parola")] == ["b"]
    assert ("saltato", "a", "") in visto
    stato["a"] = "rotto"
    db.search("parola")
    assert ("saltato", "a", "non si è lasciato leggere (DatabaseError)") in visto


def test_la_connessione_si_chiude_anche_quando_la_ricerca_si_rompe(banco):
    db, _, stato, visto = banco
    stato["a"] = "rotto"
    db.search("parola")
    assert [v for v in visto if v[0] == "close"] == [("close", "a"), ("close", "b")]


def test_ogni_riga_porta_la_freschezza_del_suo_database(banco):
    db, righe, _, _ = banco
    righe["a"] = [{"uuid": "u1", "rank": -2.0}]
    righe["b"] = [{"uuid": "u2", "rank": -1.0}]
    assert [(r["db"], r["snapshot"]) for r in db.search("parola")] == [
        ("a", "fotografia di /x/a.db"), ("b", "fotografia di /x/b.db")]


def test_l_ordine_fra_database_e_quello_chiesto(banco):
    db, righe, _, _ = banco
    righe["a"] = [{"uuid": "vecchia", "ts": "2026-01-01", "rank": -1.0}]
    righe["b"] = [{"uuid": "nuova", "ts": "2026-03-01", "rank": -5.0}, {"uuid": "di-mezzo", "ts": "2026-02-01", "rank": -3.0}]
    assert [r["uuid"] for r in db.search("parola", sort="oldest")] == ["vecchia", "di-mezzo", "nuova"]
    assert [r["uuid"] for r in db.search("parola", sort="newest")] == ["nuova", "di-mezzo", "vecchia"]
    assert [r["uuid"] for r in db.search("parola")] == ["nuova", "di-mezzo", "vecchia"]      # il più rilevante prima


def test_il_limite_e_globale_non_per_database(banco):
    db, righe, _, _ = banco
    righe["a"] = [{"uuid": f"a{i}", "rank": -float(i)} for i in range(3)]
    righe["b"] = [{"uuid": f"b{i}", "rank": -float(i) - 0.5} for i in range(3)]
    assert len(db.search("parola", limit=4)) == 4


def test_i_doppioni_si_tolgono_fra_database_non_dentro_uno_solo(banco):
    db, righe, _, _ = banco
    righe["a"] = [{"uuid": "u1", "rank": -2.0}, {"uuid": "u1", "rank": -1.0}]
    righe["b"] = [{"uuid": "u1", "rank": -0.5}]
    fra_tutti = db.search("parola")
    assert len(fra_tutti) == 1 and fra_tutti[0]["anche_in"] == ["a", "b"]
    assert len(db.search("parola", db="a")) == 2, "con un database solo le righe restano come sono"
