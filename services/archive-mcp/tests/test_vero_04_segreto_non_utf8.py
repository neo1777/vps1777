"""Compito 4, un difetto curato dopo la 0.98.66: prima questa prova era rossa.

Un file del segreto con byte non UTF-8 è «illeggibile», ma `_leggi_segreto` (app/db.py)
cattura solo OSError: esce un UnicodeDecodeError, senza il log e senza l'errore parlante.
Nessun finto: `_leggi_segreto` vera su un file vero.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytest.importorskip("pydantic_settings")

_SERVIZIO = Path(__file__).resolve().parents[1]


def test_un_file_non_utf8_vale_come_segreto_mancante(tmp_path, monkeypatch):
    mio = lambda m: m.split(".")[0] == "app"          # noqa: E731
    monkeypatch.syspath_prepend(str(_SERVIZIO))
    monkeypatch.setenv("ARCHIVE_DB_DIR", str(tmp_path))
    monkeypatch.delenv("ARCHIVE_DB_PATHS", raising=False)
    monkeypatch.delenv("ARCHIVE_DESC_SECRET", raising=False)
    f = tmp_path / "segreto"
    f.write_bytes(b"\xff\xfe\x00binario")
    monkeypatch.setenv("ARCHIVE_DESC_SECRET_FILE", str(f))
    prima = {m: sys.modules.pop(m) for m in list(sys.modules) if mio(m)}
    try:
        from app import db
        assert db._leggi_segreto() == ""
    finally:
        for m in [m for m in sys.modules if mio(m)]:
            del sys.modules[m]
        sys.modules.update(prima)
