"""Compito 6: `_tool_con_redazione` (app/server.py), ramo dell'eccezione.

Nessuna prova esistente fa sollevare `valori_anagrafici` dentro un tool.

Il tool è `get_context`, registrato davvero e chiamato con `mcp.call_tool`. Finto solo
`db.valori_anagrafici`, che solleva (il compito lo chiede: dal vero non arriva a sollevare
con un guasto semplice, perché `valori_noti` assorbe gli errori di SQLite).
"""
from __future__ import annotations

import asyncio
import sqlite3
import sys
from pathlib import Path

import pytest

pytest.importorskip("pydantic_settings")
pytest.importorskip("mcp")

_SERVIZIO = Path(__file__).resolve().parents[1]
EMAIL = "casella" + "@" + "example.invalid"
TELEFONO = "+39 " + "333 " + "1234567"
GETTONE = "ghp_" + "a1B2" * 10
NOTO = "Intestatario" + " Fittizio"


@pytest.fixture()
def server(tmp_path, monkeypatch):
    mio = lambda m: m.split(".")[0] == "app"          # noqa: E731
    monkeypatch.syspath_prepend(str(_SERVIZIO))
    prima = {m: sys.modules.pop(m) for m in list(sys.modules) if mio(m)}
    c = sqlite3.connect(tmp_path / "arch.db")
    c.execute("CREATE TABLE messages(uuid TEXT PRIMARY KEY, project, ts, content)")
    c.execute("INSERT INTO messages VALUES ('a0', 'account:user', '', ?)", (f"full_name: {NOTO}",))
    c.execute("INSERT INTO messages VALUES ('u1', 'p', '2026-05-01T10:00:00Z', ?)",
              (f"scrivi a {EMAIL} o al {TELEFONO}, chiave {GETTONE}, firmato {NOTO}",))
    c.commit()
    c.close()
    monkeypatch.setenv("ARCHIVE_DB_DIR", str(tmp_path))
    for v in ("ARCHIVE_DB_PATHS", "ARCHIVE_REDACT", "ARCHIVE_REDACT_ESENTI"):
        monkeypatch.delenv(v, raising=False)
    from app import server as modulo
    yield modulo
    modulo._ESECUTORE.shutdown(wait=True)
    for m in [m for m in sys.modules if mio(m)]:
        del sys.modules[m]
    sys.modules.update(prima)


def _leggi(server) -> str:
    return str(asyncio.run(server.mcp.call_tool("get_context", {"uuid": "u1"})))


def test_anagrafica_illeggibile_il_risultato_esce_mascherato_dai_pattern(server, monkeypatch):
    # controprova: con l'anagrafica leggibile anche il valore noto è coperto
    sano = _leggi(server)
    assert NOTO not in sano and EMAIL not in sano and "firmato" in sano

    chiamate = []

    def rotta():
        chiamate.append(1)
        raise RuntimeError("anagrafica-rotta")

    monkeypatch.setattr(server.db, "valori_anagrafici", rotta)
    uscita = _leggi(server)
    assert chiamate
    for grezzo in (EMAIL, TELEFONO, GETTONE):
        assert grezzo not in uscita
    for segno in (server.redazione.SEGNAPOSTO_EMAIL, server.redazione.SEGNAPOSTO_TEL,
                  server.redazione.SEGNAPOSTO_CREDENZIALE):
        assert segno in uscita
    assert NOTO in uscita           # si è passati davvero dal ramo senza valori noti
