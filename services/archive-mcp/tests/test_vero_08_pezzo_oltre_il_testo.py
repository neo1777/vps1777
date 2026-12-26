"""Compito 8, un difetto curato dopo la 0.98.66: prima questa prova era rossa.

Un pezzo entro CHUNK_MAX ma oltre la fine del testo (registro dell'indice incoerente):
`_snippet_dal_pezzo` (app/db.py) guarda solo `0 <= k < CHUNK_MAX`, la finestra è vuota,
e lo snippet buono viene sostituito da «…» con `pezzo` dichiarato. Nessun modello: l'indice ha
il solo registro, che è tutto ciò che la funzione legge.
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

pytest.importorskip("pydantic_settings")

_SERVIZIO = Path(__file__).resolve().parents[1]


def test_un_pezzo_che_il_testo_non_ha_lascia_lo_snippet_com_era(monkeypatch):
    mio = lambda m: m.split(".")[0] == "app"          # noqa: E731
    monkeypatch.syspath_prepend(str(_SERVIZIO))
    monkeypatch.setenv("ARCHIVE_DB_DIR", "")
    monkeypatch.delenv("ARCHIVE_DB_PATHS", raising=False)
    prima = {m: sys.modules.pop(m) for m in list(sys.modules) if mio(m)}
    try:
        from app import db, semantica
        testo = "un testo breve, di un pezzo solo, ma abbastanza lungo da essere indicizzato"
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE messages(content, attachments, tools)")
        conn.execute("INSERT INTO messages VALUES (?, '', '')", (testo,))
        conn.execute("ATTACH DATABASE ':memory:' AS vec")
        conn.execute("CREATE TABLE vec.indice_righe(msg_rowid, primo_chunk, impronta)")
        conn.execute("INSERT INTO vec.indice_righe VALUES (1, 1, ?)",
                     (semantica.impronta_testo(testo),))
        righe = [{"db": "a", "uuid": "u", "snippet": "originale"}]
        db._snippet_dal_pezzo(righe, {"a": conn}, {("a", "u"): (1, 6)}, [])
        conn.close()
        assert righe[0]["snippet"] == "originale" and "pezzo" not in righe[0]
    finally:
        for m in [m for m in sys.modules if mio(m)]:
            del sys.modules[m]
        sys.modules.update(prima)
