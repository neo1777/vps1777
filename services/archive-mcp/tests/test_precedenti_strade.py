"""`db.precedenti`: tre cose che nessuna prova guardava, con `search_ibrida` sostituita.

Le altre prove usano database veri. Qui si guarda la forma della risposta: quali campi di una
riga escono (e quali no), che ciò che la ricerca non ha potuto guardare venga riportato, e che
uno zero porti con sé l'avviso che non prova un'assenza.
"""
from __future__ import annotations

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
def con(tmp_path, monkeypatch):
    """Ritorna una funzione: dato ciò che `search_ibrida` troverebbe, la risposta di `precedenti`."""
    sys.path.insert(0, str(_SERVIZIO))
    for mod in [m for m in list(sys.modules) if m == "app" or m.startswith("app.")]:
        del sys.modules[mod]
    finte = types.ModuleType("app.settings")
    finte.get_settings = lambda: _SettingsFinte(tmp_path)   # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.settings", finte)
    from app import db

    def chiama(trovato: dict) -> dict:
        monkeypatch.setattr(db, "search_ibrida", lambda *a, **k: trovato)
        return db.precedenti("un tema")
    return chiama


def test_di_una_riga_escono_solo_i_campi_previsti(con):
    riga = {"uuid": "u1", "db": "a", "ts": "2026-01-02", "snippet": "parole", "origine": "senso",
            "voice": "own", "anche_in": ["b"], "project": "chat", "content": "TUTTO IL TESTO", "distanza": 0.2,
            "extra": 1, "sender": "human", "pezzo": "un pezzo"}
    r = con({"righe": [riga]})
    assert r["gruppi"][0]["righe"] == [{"uuid": "u1", "db": "a", "ts": "2026-01-02", "snippet": "parole",
                                        "origine": "senso", "voice": "own", "anche_in": ["b"]}]


def test_cio_che_la_ricerca_non_ha_guardato_viene_riportato(con):
    r = con({"righe": [], "saltati": [{"db": "z", "motivo": "tempo"}], "fuori_perimetro": ["foto"],
             "senza_indice": ["vecchio"], "parziale": True})
    assert r["saltati"] == [{"db": "z", "motivo": "tempo"}] and r["fuori_perimetro"] == ["foto"]
    assert r["senza_indice"] == ["vecchio"] and r["parziale"] is True
    vuoto = con({"righe": [], "saltati": [], "parziale": False})
    assert not {"saltati", "fuori_perimetro", "senza_indice", "parziale"} & set(vuoto)


def test_uno_zero_dice_che_non_prova_un_assenza(con):
    assert "zero non prova un'assenza" in con({"righe": []})["nota"]
    assert "nota" not in con({"righe": [{"uuid": "u", "db": "a"}]})
    solo_parole = con({"righe": [{"uuid": "u", "db": "a"}], "modo": "mista",
                       "modi": [{"db": "a", "modo": "ibrida"}, {"db": "v1", "modo": "parole"},
                                {"db": "v2", "modo": "parole"}]})
    assert solo_parole["nota"].startswith("2 DB del perimetro cercati solo per parole")
