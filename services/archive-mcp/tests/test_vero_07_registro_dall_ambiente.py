"""Compito 7: `_parse_db_paths` (app/settings.py) e `load_registry` (app/db.py).

Le prove esistenti sostituiscono `app.settings` con un finto dal dizionario già pronto
(es. tests/test_ruolo.py): la lettura di ARCHIVE_DB_PATHS non la esegue nessuno.

Finto niente: Settings vera, dalle variabili d'ambiente.
"""
from __future__ import annotations

import logging
import sqlite3
import sys
from pathlib import Path

import pytest

pytest.importorskip("pydantic_settings")

_SERVIZIO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def fresco(monkeypatch):
    mio = lambda m: m.split(".")[0] == "app"          # noqa: E731
    monkeypatch.syspath_prepend(str(_SERVIZIO))
    prima = {m: sys.modules.pop(m) for m in list(sys.modules) if mio(m)}
    monkeypatch.delenv("ARCHIVE_DB_PATHS", raising=False)
    yield
    for m in [m for m in sys.modules if mio(m)]:
        del sys.modules[m]
    sys.modules.update(prima)


def _db(percorso: Path) -> Path:
    percorso.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(percorso)
    c.execute("CREATE TABLE messages(uuid TEXT PRIMARY KEY, project, ts, content)")
    c.commit()
    c.close()
    return percorso


def test_percorsi_espliciti_voci_rotte_file_mancante_e_omonimo(fresco, tmp_path, monkeypatch, caplog):
    cartella = tmp_path / "dir"
    _db(cartella / "comune.db")
    _db(cartella / "dentro.db")
    fuori = _db(tmp_path / "fuori" / "altro.db")
    sopra = _db(tmp_path / "fuori" / "comune.db")
    casa = _db(tmp_path / "casa.db")
    manca = tmp_path / "fuori" / "non-c-e.db"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("ARCHIVE_DB_DIR", str(cartella))
    monkeypatch.setenv("ARCHIVE_DB_PATHS",
                       f" esterno : {fuori} ,senza_duepunti,, comune:{sopra},"
                       f"incasa:~/casa.db,mancante:{manca},vuoto:")
    with caplog.at_level(logging.WARNING, logger="app.db"):
        from app import db, settings
    assert settings.get_settings().archive_db_paths == {
        "esterno": fuori, "comune": sopra, "incasa": casa, "mancante": manca, "vuoto": Path("")}
    assert db.load_registry() == {"comune": sopra, "dentro": cartella / "dentro.db",
                                  "esterno": fuori, "incasa": casa}
    assert db.available_dbs() == ["comune", "dentro", "esterno", "incasa"]
    avvisi = " ".join(r.getMessage() for r in caplog.records if r.levelno == logging.WARNING)
    assert f"mancante={manca}" in avvisi


def test_cartella_vuota_e_db_aggiunto_dopo(fresco, tmp_path, monkeypatch):
    cartella = tmp_path / "dir"
    cartella.mkdir()
    monkeypatch.setenv("ARCHIVE_DB_DIR", str(cartella))
    from app import db
    assert db.available_dbs() == []
    _db(cartella / "nuovo.db")
    (cartella / "nuovo.vec.db").write_bytes(b"indice, non un archivio")
    assert db.available_dbs() == ["nuovo"]
