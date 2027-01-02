"""Compito 8: `_snippet_dal_pezzo` (app/db.py).

Finti solo `onnxruntime.InferenceSession` e `tokenizers.Tokenizer`: indice, registro, knn e
search_ibrida sono veri.
"""
from __future__ import annotations

import re
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")
ort = pytest.importorskip("onnxruntime")
tokenizers = pytest.importorskip("tokenizers")
pytest.importorskip("sqlite_vec")
pytest.importorskip("pydantic_settings")

_SERVIZIO = Path(__file__).resolve().parents[1]
_NOSTRI = ("app", "costruisci_indice")
_CONCETTI = {"automobile": 1, "vettura": 1, "giardino": 3}
# il passaggio che risponde sta nel terzo pezzo (da 2400 caratteri in poi)
LUNGO = "giardino " * 300 + "vettura " * 30 + "fine"


class _Tokenizzatore:
    @classmethod
    def from_file(cls, percorso):
        return cls()

    def enable_truncation(self, n):
        pass

    def enable_padding(self):
        pass

    def encode_batch(self, testi):
        righe = [[_CONCETTI.get(w, 9) for w in re.findall(r"\w+", t.lower())] for t in testi]
        lungo = max(len(r) for r in righe)
        return [SimpleNamespace(ids=r + [0] * (lungo - len(r)),
                                attention_mask=[1] * len(r) + [0] * (lungo - len(r)))
                for r in righe]


class _Sessione:
    def __init__(self, percorso, opzioni=None, providers=None):
        pass

    def get_inputs(self):
        return [SimpleNamespace(name=n) for n in ("input_ids", "attention_mask")]

    def run(self, _uscite, feed):
        ids = feed["input_ids"]
        out = np.zeros(ids.shape + (384,), dtype=np.float32)
        for c in (1, 3):
            out[ids == c, c] = 1.0
        return [out]


@pytest.fixture()
def archivio(tmp_path, monkeypatch):
    mio = lambda m: m.split(".")[0] in _NOSTRI          # noqa: E731
    monkeypatch.syspath_prepend(str(_SERVIZIO / "tools"))
    monkeypatch.syspath_prepend(str(_SERVIZIO))
    prima = {m: sys.modules.pop(m) for m in list(sys.modules) if mio(m)}
    monkeypatch.setattr(ort, "InferenceSession", _Sessione)
    monkeypatch.setattr(tokenizers, "Tokenizer", _Tokenizzatore)
    modello, cartella = tmp_path / "modello", tmp_path / "db"
    modello.mkdir()
    cartella.mkdir()
    for n in ("model.onnx", "tokenizer.json"):
        (modello / n).write_bytes(b"qualunque")
    percorso = cartella / "arch.db"
    c = sqlite3.connect(percorso)
    c.executescript(
        "CREATE TABLE messages(uuid TEXT PRIMARY KEY, project TEXT, ts TEXT, content TEXT, "
        "tools TEXT DEFAULT '', attachments TEXT DEFAULT '');"
        "CREATE VIRTUAL TABLE messages_fts USING fts5(uuid, project, ts, content, "
        "content='messages', content_rowid='rowid');")
    c.execute("INSERT INTO messages(uuid, project, ts, content) VALUES ('lungo','p','2026-05-01',?)",
              (LUNGO,))
    c.execute("INSERT INTO messages_fts(messages_fts) VALUES ('rebuild')")
    c.commit()
    c.close()
    monkeypatch.setenv("ARCHIVE_DB_DIR", str(cartella))
    monkeypatch.setenv("ARCHIVE_MODEL_DIR", str(modello))
    monkeypatch.delenv("ARCHIVE_DB_PATHS", raising=False)
    import costruisci_indice as ci
    assert ci.main(["--db", str(percorso), "--modello", str(modello), "--tutto", "--thread", "1"]) == 0
    from app import db, semantica
    yield db, semantica, percorso
    for con in getattr(db._LOCALE, "conns", {}).values():
        con._chiudi_davvero()
    for m in [m for m in sys.modules if mio(m)]:
        del sys.modules[m]
    sys.modules.update(prima)


def _riga(db) -> dict:
    (riga,) = db.search_ibrida("automobile")["righe"]
    assert riga["origine"] == "vettori"
    return riga


def _scrivi(percorso: Path, *sql: tuple) -> None:
    c = sqlite3.connect(percorso)
    for istruzione in sql:
        c.execute(*istruzione)
    c.commit()
    c.close()


def test_lo_snippet_viene_dal_pezzo_che_ha_vinto(archivio):
    db, _s, _p = archivio
    r = _riga(db)
    assert r["pezzo"] == 2
    assert r["snippet"].startswith("…") and "vettura" in r["snippet"]


def test_testo_cambiato_dopo_l_indice_resta_l_inizio(archivio):
    db, _s, percorso = archivio
    nuovo = "risotto " * 500
    _scrivi(percorso, ("UPDATE messages SET content=? WHERE uuid='lungo'", (nuovo,)))
    r = _riga(db)
    assert "pezzo" not in r and r["snippet"] == nuovo[:400]


@pytest.mark.parametrize("senza_allegati", [False, True])
def test_un_testo_enorme_si_trova_ma_il_server_non_lo_carica(archivio, monkeypatch, senza_allegati):
    """Un messaggio può essere un file da 115 milioni di caratteri: per mostrarne un pezzo il server lo leggeva intero."""
    db, semantica, percorso = archivio
    if senza_allegati:
        _scrivi(percorso, ("ALTER TABLE messages DROP COLUMN attachments",))
    monkeypatch.setattr(semantica, "TESTO_ENORME", len(LUNGO))
    assert _riga(db)["pezzo"] == 2
    monkeypatch.setattr(semantica, "TESTO_ENORME", len(LUNGO) - 1)
    letti = []
    monkeypatch.setattr(semantica, "testo_indicizzabile", lambda *a: letti.append(a))
    r = _riga(db)
    assert "pezzo" not in r and r["snippet"] == LUNGO[:400] and not letti


def test_senza_registro_resta_l_inizio(archivio):
    db, semantica, percorso = archivio
    _scrivi(semantica.percorso_indice(percorso), ("DROP TABLE indice_righe",))
    r = _riga(db)
    assert "pezzo" not in r and r["snippet"] == LUNGO[:400]


def test_db_senza_attachments_e_tools_trova_ancora_il_pezzo(archivio):
    db, _s, percorso = archivio
    _scrivi(percorso, ("ALTER TABLE messages DROP COLUMN attachments",),
            ("ALTER TABLE messages DROP COLUMN tools",))
    r = _riga(db)
    assert r["pezzo"] == 2 and "vettura" in r["snippet"]


@pytest.mark.parametrize("scarto", [-1, 12, 500])
def test_un_pezzo_fuori_dai_limiti_non_tocca_lo_snippet(archivio, scarto):
    """Prima del primo pezzo, o oltre CHUNK_MAX (12)."""
    db, semantica, percorso = archivio
    conn = db._open_con_indice("arch", semantica.percorso_indice(percorso))
    rowid, primo = conn.execute("SELECT msg_rowid, primo_chunk FROM vec.indice_righe").fetchone()
    righe = [{"db": "arch", "uuid": "lungo", "snippet": "originale"}]
    db._snippet_dal_pezzo(righe, {"arch": conn}, {("arch", "lungo"): (rowid, primo + scarto)}, [])
    assert righe == [{"db": "arch", "uuid": "lungo", "snippet": "originale"}]
