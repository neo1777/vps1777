"""`db.count`: le strade che nessuna prova guardava, coi pezzi sotto sostituiti.

Le altre prove di `count` usano database veri e guardano i numeri. Qui si guarda ciò che la
funzione fa attorno al conto: un database sparito dal registro si dichiara, la connessione si
chiude sempre, un numero letto prima di un errore non resta nel totale, gli avvisi sul
termine collassato non escono in modalità grezza, e l'avviso «anche fuori» esce solo col
perimetro di default e riceve gli stessi filtri.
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
    """`chiamate` raccoglie ciò che `count` fa; `stato` dice come si comporta ogni database."""
    sys.path.insert(0, str(_SERVIZIO))
    for mod in [m for m in list(sys.modules) if m == "app" or m.startswith("app.")]:
        del sys.modules[mod]
    finte = types.ModuleType("app.settings")
    finte.get_settings = lambda: _SettingsFinte(tmp_path)   # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.settings", finte)
    from app import db, fts
    chiamate: list[tuple] = []
    stato: dict[str, str] = {}

    class Conn:
        def __init__(self, nome: str) -> None:
            self.nome = nome

        def close(self) -> None:
            chiamate.append(("close", self.nome))

        def set_progress_handler(self, *a) -> None:      # il budget lo usa per fermare una lettura lunga
            pass

    def apri(nome: str) -> Conn:
        if stato.get(nome) == "sparito":
            raise KeyError(nome)
        return Conn(nome)

    def avvisi(conn: Conn, query: str) -> list[str]:
        if stato.get(conn.nome) == "avvisi-rotti":
            raise sqlite3.DatabaseError("vocabolario illeggibile")
        return ["il termine collassa sul prefisso"] if "++" in query else []

    def fuori(nomi, query, budget, **k):
        chiamate.append(("fuori", tuple(nomi), tuple(sorted(k.items()))))
        return {n: 2 for n in nomi}, []

    monkeypatch.setattr(db, "_maybe_reload", lambda: None)
    monkeypatch.setattr(db, "_perimetro", lambda d, r: (["a", "b"], ["foto"]))
    monkeypatch.setattr(db, "_ruolo", lambda n: "fotografia")
    monkeypatch.setattr(db, "_open", apri)
    monkeypatch.setattr(db, "_conta_fuori", fuori)
    monkeypatch.setattr(fts, "count_conn", lambda conn, query, **k: 3)
    monkeypatch.setattr(fts, "collapse_warnings_conn", avvisi)
    return db, chiamate, stato


def test_un_database_sparito_dal_registro_si_dichiara_e_il_conto_e_parziale(banco):
    db, _, stato = banco
    stato["b"] = "sparito"
    r = db.count("parola")
    assert r["per_db"] == {"a": 3} and r["parziale"] is True
    assert r["saltati"] == [{"db": "b", "ramo": "db", "motivo": "non più nel registro"}]


def test_la_connessione_si_chiude_sempre_anche_dopo_un_errore(banco):
    db, chiamate, stato = banco
    stato["a"] = "avvisi-rotti"
    db.count("parola")
    assert [c for c in chiamate if c[0] == "close"] == [("close", "a"), ("close", "b")]


def test_un_numero_letto_prima_di_un_errore_non_resta_nel_totale(banco):
    db, _, stato = banco
    stato["a"] = "avvisi-rotti"          # il conto riesce, poi si rompe la lettura degli avvisi
    r = db.count("parola")
    assert r["per_db"] == {"b": 3} and r["total"] == 3
    assert r["saltati"][0]["db"] == "a" and r["saltati"][0]["ramo"] == "fts"


def test_gli_avvisi_sul_termine_collassato_non_escono_in_modalita_grezza(banco):
    db = banco[0]
    assert db.count("C++")["warnings"] == ["[a] il termine collassa sul prefisso",
                                            "[b] il termine collassa sul prefisso"]
    assert "warnings" not in db.count("C++", raw=True)


def test_anche_fuori_esce_solo_col_perimetro_di_default(banco):
    db, chiamate, _ = banco
    assert db.count("parola")["anche_fuori"] == {"foto": 2}
    assert "anche_fuori" not in db.count("parola", ruoli="primario")
    assert len([c for c in chiamate if c[0] == "fuori"]) == 1


def test_anche_fuori_riceve_gli_stessi_filtri_del_conto(banco):
    db, chiamate, _ = banco
    db.count("parola", since="2026-01-01", speaker="human", project="p")
    passati = dict([c for c in chiamate if c[0] == "fuori"][0][2])
    assert (passati["since"], passati["speaker"], passati["project"], passati["raw"]) == ("2026-01-01", "human", "p", False)
