"""Compito 9: `_risolvi_sessione` (app/db.py) e `get_conversation` (app/db.py) dai tool.

Prefisso ambiguo e unico sono già provati al piano `db` (tests/test_sessioni.py): qui si
ripetono solo in breve, dal tool registrato. Nuovi: i rami KeyError e ArchivioSporco
(db.py), che non esegue nessuno.

Gli schemi sono quelli di tests/test_sessioni.py (`_bundle`, `_vecchio`). Finto niente. Per il
ramo KeyError serve un'«altra chiamata» che tolga un DB a ciclo avviato: la si imita
avvolgendo una funzione di fts, che viene comunque eseguita vera.
"""
from __future__ import annotations

import asyncio
import sqlite3
import sys
from pathlib import Path

import pytest

pytest.importorskip("pydantic_settings")
pytest.importorskip("mcp")

_TESTS = Path(__file__).resolve().parent
_NOSTRI = ("app", "test_sessioni")


@pytest.fixture()
def monta(tmp_path, monkeypatch):
    """Restituisce una funzione: monta(prepara) → (server, sessioni) sui DB creati da `prepara`."""
    mio = lambda m: m.split(".")[0] in _NOSTRI          # noqa: E731
    monkeypatch.syspath_prepend(str(_TESTS))
    monkeypatch.syspath_prepend(str(_TESTS.parent))
    prima = {m: sys.modules.pop(m) for m in list(sys.modules) if mio(m)}
    monkeypatch.setenv("ARCHIVE_DB_DIR", str(tmp_path))
    for v in ("ARCHIVE_DB_PATHS", "ARCHIVE_REDACT"):
        monkeypatch.delenv(v, raising=False)

    def _monta(prepara):
        import test_sessioni as ts
        prepara(ts, tmp_path)
        for z in tmp_path.glob("*.zip"):
            z.unlink()
        from app import server
        return server, ts

    yield _monta
    server = sys.modules.get("app.server")
    if server:
        server._ESECUTORE.shutdown(wait=True)
    for m in [m for m in sys.modules if mio(m)]:
        del sys.modules[m]
    sys.modules.update(prima)


def _semplice(percorso: Path, uuid: str) -> None:
    c = sqlite3.connect(percorso)
    c.execute("CREATE TABLE messages(uuid TEXT PRIMARY KEY, project, ts, content, sender)")
    c.execute("INSERT INTO messages VALUES (?, 'p', '2026-05-01', 'testo di prova', 'user')", (uuid,))
    c.commit()
    c.close()


def _sparisce(server, monkeypatch, funzione: str, percorso: Path) -> None:
    """Alla prima chiamata di fts.<funzione> un altro «giro» toglie il DB e ricarica il registro."""
    vera = getattr(server.db.fts, funzione)

    def con_effetto(*a, **k):
        esito = vera(*a, **k)
        if percorso.exists():
            percorso.unlink()
            server.db.reload_registry()
        return esito

    monkeypatch.setattr(server.db.fts, funzione, con_effetto)


def test_get_session_prefisso_unico_ambiguo_inesistente(monta):
    def prepara(ts, d):
        ts._bundle(d / "nuovo.db")
        ts._vecchio(d / "vecchio.db")

    server, ts = monta(prepara)
    s = asyncio.run(server.get_session(sessionId=ts.B[:8]))
    assert s["sessionId"] == ts.B and s["db"] == "nuovo"
    with pytest.raises(server.db.SessioneNonRisolta) as exc:
        asyncio.run(server.get_session(sessionId=ts.A[:8]))
    assert ts.A in str(exc.value) and ts.E in str(exc.value)
    with pytest.raises(server.db.SessioneNonRisolta) as exc:
        asyncio.run(server.get_session(sessionId="ffffffff"))
    assert "nuovo" in str(exc.value) and "vecchio" in str(exc.value)


def test_get_session_un_db_che_sparisce_non_ferma_il_giro(monta, tmp_path, monkeypatch):
    def prepara(ts, d):
        ts._vecchio(d / "a_primo.db")
        ts._vecchio(d / "b_sparisce.db")
        ts._bundle(d / "c_giusto.db")

    server, ts = monta(prepara)
    _sparisce(server, monkeypatch, "tabelle_conn", tmp_path / "b_sparisce.db")
    assert asyncio.run(server.get_session(sessionId=ts.B))["db"] == "c_giusto"
    assert not (tmp_path / "b_sparisce.db").exists()


def test_get_session_un_db_in_scrittura_si_salta_e_si_nomina(monta, tmp_path):
    def prepara(ts, d):
        ts._vecchio(d / "b_sporco.db")
        ts._bundle(d / "c_giusto.db")

    server, ts = monta(prepara)
    server.db._da_navigare("")          # il ruolo si legge prima che il caricamento cominci
    (tmp_path / "b_sporco.db-journal").write_bytes(b"caricamento in corso")
    assert asyncio.run(server.get_session(sessionId=ts.B))["db"] == "c_giusto"
    with pytest.raises(server.db.SessioneNonRisolta) as exc:
        asyncio.run(server.get_session(sessionId="ffffffff"))
    assert "b_sporco" in str(exc.value)


def test_get_conversation_un_db_che_sparisce_non_ferma_il_giro(monta, tmp_path, monkeypatch):
    def prepara(_ts, d):
        _semplice(d / "a_primo.db", "x1")
        _semplice(d / "b_sparisce.db", "x2")
        _semplice(d / "c_giusto.db", "cercato")

    server, _ = monta(prepara)
    _sparisce(server, monkeypatch, "conversation_conn", tmp_path / "b_sparisce.db")
    righe = asyncio.run(server.get_conversation(uuid="cercato"))
    assert [(r["uuid"], r["db"]) for r in righe] == [("cercato", "c_giusto")]
    assert not (tmp_path / "b_sparisce.db").exists()


def test_get_conversation_con_un_db_in_scrittura(monta, tmp_path):
    def prepara(_ts, d):
        _semplice(d / "b_sporco.db", "x2")
        _semplice(d / "c_giusto.db", "cercato")

    server, _ = monta(prepara)
    server.db._da_navigare("")
    (tmp_path / "b_sporco.db-journal").write_bytes(b"caricamento in corso")
    assert asyncio.run(server.get_conversation(uuid="cercato"))[0]["db"] == "c_giusto"
    # non trovato: non è un «non c'è», un archivio non è stato letto
    with pytest.raises((server.db.ArchivioSporco, server.db.ArchivioNonLetto)) as exc:
        asyncio.run(server.get_conversation(uuid="assente"))
    assert "b_sporco" in str(exc.value)
