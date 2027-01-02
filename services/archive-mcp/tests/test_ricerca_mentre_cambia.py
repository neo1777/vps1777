"""Una ricerca su più DB dura fino a 30 secondi, e intanto l'archivio può cambiare: il lavoro notturno pubblica un indice, un
ingest scrive, un DB si elimina. Ogni cambio chiudeva tutte le connessioni, anche quelle in uso, e la ricerca cadeva con
«Cannot operate on a closed database» (02/01/2027)."""
from __future__ import annotations

import gc
import os
import sqlite3

import pytest

pytest.importorskip("pydantic_settings")
from app import db  # noqa: E402


def _nuovo(cartella, nome, testo):
    p = cartella / f"{nome}.db"
    tmp = cartella / f"{nome}.tmp"
    c = sqlite3.connect(tmp)
    c.executescript("CREATE TABLE messages(uuid TEXT PRIMARY KEY, project TEXT, ts TEXT, content TEXT, tools TEXT DEFAULT '', "
                    "attachments TEXT DEFAULT '', speaker TEXT DEFAULT 'human', voice TEXT DEFAULT 'own', quoted_share REAL DEFAULT 0);"
                    "CREATE VIRTUAL TABLE messages_fts USING fts5(uuid, project, ts, content, content='messages', content_rowid='rowid');")
    c.execute("INSERT INTO messages(uuid, project, ts, content) VALUES (?,?,?,?)", (f"u-{nome}", "p", "2026-05-01", testo))
    c.execute("INSERT INTO messages_fts(messages_fts) VALUES ('rebuild')")
    c.commit()
    c.close()
    os.replace(tmp, p)
    return p


@pytest.fixture
def cartella(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "_db_dir", lambda: tmp_path)
    monkeypatch.setattr(db._LOCALE, "conns", {}, raising=False)
    for n in "abc":
        _nuovo(tmp_path, n, f"parola del gatto numero {n}")
    db.reload_registry()
    yield tmp_path
    db._LOCALE.conns = {}
    monkeypatch.undo()
    db.reload_registry()


def _cambia(cartella, come):
    if come == "un indice pubblicato":
        (cartella / "c.vec.db").write_bytes(b"x")
    elif come == "il DB già letto è stato sostituito":
        _nuovo(cartella, "a", "tutt'altro")
    elif come == "il DB già letto è stato eliminato":
        (cartella / "a.db").unlink()
    else:
        _nuovo(cartella, "nuovo", "un archivio appena arrivato")


@pytest.mark.parametrize("come", ["un indice pubblicato", "il DB già letto è stato sostituito", "il DB già letto è stato eliminato",
                                  "un DB in più"])
def test_l_archivio_cambia_a_meta_ricerca_e_la_ricerca_finisce(cartella, monkeypatch, come):
    vera, fatti = db._ibrida_ramo_fts, []

    def poi_cambia(r, d, i, testo):
        vera(r, d, i, testo)
        fatti.append(d.name)
        if len(fatti) == 1:
            _cambia(cartella, come)
    monkeypatch.setattr(db, "_ibrida_ramo_fts", poi_cambia)
    esito = db.search_ibrida("gatto")
    assert fatti[0] == "a" and {r["uuid"] for r in esito["righe"]} >= {"u-a", "u-b"}
    assert all(r["speaker"] == "human" for r in esito["righe"]), "anche la parte dopo la fusione ha letto"


def test_dopo_il_cambio_si_legge_il_file_nuovo_e_gli_altri_restano_aperti(cartella):
    a, b = db._open("a"), db._open("b")
    assert db._open("a") is a and db._open("b") is b
    _nuovo(cartella, "a", "un contenuto nuovo")
    db._maybe_reload()
    assert db._open("a") is not a and db._open("b") is b, "un cambio in `a` non tocca `b`"
    assert db._open("a").execute("SELECT content FROM messages").fetchone()[0] == "un contenuto nuovo"
    assert a.execute("SELECT content FROM messages").fetchone()[0].startswith("parola del gatto"), "chi la teneva la usa ancora"
    (cartella / "b.vec.db").write_bytes(b"x")
    assert db._open("b") is not b, "un indice nuovo vuole una connessione nuova"


@pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="conta i file aperti da /proc")
def test_le_connessioni_lasciate_si_chiudono(cartella):
    """Lasciarle senza chiuderle non deve tenere aperti i file vecchi: un DB eliminato occuperebbe il disco."""
    def aperti():
        gc.collect()
        n = 0
        for f in os.listdir("/proc/self/fd"):
            try:
                n += str(cartella) in os.readlink(f"/proc/self/fd/{f}")
            except OSError:
                pass
        return n
    for giro in range(6):
        _nuovo(cartella, "a", f"gatto {giro}")
        db.search_ibrida("gatto")
        if giro == 0:
            prima = aperti()
    assert prima and aperti() == prima
    (cartella / "a.db").unlink()
    db.search_ibrida("gatto")
    assert aperti() < prima
