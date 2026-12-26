"""Compito 7, un difetto curato dopo la 0.98.66: prima questa prova era rossa.

La voce malformata «:percorso» (nome vuoto) è accettata da `_parse_db_paths` (app/settings.py)
e diventa un DB di nome '' nel registro; ma '' per i tool vuol dire «tutti» (app/db.py).
Nessun finto.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytest.importorskip("pydantic_settings")

_SERVIZIO = Path(__file__).resolve().parents[1]


def test_una_voce_senza_nome_non_diventa_un_db(monkeypatch):
    mio = lambda m: m.split(".")[0] == "app"          # noqa: E731
    monkeypatch.syspath_prepend(str(_SERVIZIO))
    prima = {m: sys.modules.pop(m) for m in list(sys.modules) if mio(m)}
    try:
        monkeypatch.setenv("ARCHIVE_DB_DIR", "")
        monkeypatch.delenv("ARCHIVE_DB_PATHS", raising=False)
        from app import settings
        assert "" not in settings._parse_db_paths(":/percorso/qualunque.db")
    finally:
        for m in [m for m in sys.modules if mio(m)]:
            del sys.modules[m]
        sys.modules.update(prima)
