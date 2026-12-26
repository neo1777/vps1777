"""Compito 1: la ricerca per senso con l'impronta VERA.

Oggi la sostituiscono, fra le altre, le prove che rimpiazzano `semantica.embed_query` e
`semantica.impronta_in_uso` (es. il giro `_cerca` di tests/test_ibrida_verifica.py e seguenti).

Restano finti solo i bordi: `onnxruntime.InferenceSession` e `tokenizers.Tokenizer`
(vettori decisi dalle parole del testo). Veri: _carica_modello, impronta_modello, embed_query,
altro_spazio, knn, search_ibrida, tools/costruisci_indice.py, SQLite, FTS5, sqlite-vec.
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
_CONCETTI = {"automobile": 1, "vettura": 1, "risotto": 2, "giardino": 3}


class _Tokenizzatore:
    @classmethod
    def from_file(cls, percorso):
        assert Path(percorso).is_file()
        return cls()

    def enable_truncation(self, n):
        self.troncatura = n

    def enable_padding(self):
        pass

    def encode_batch(self, testi):
        righe = [[_CONCETTI.get(w, 9) for w in re.findall(r"\w+", t.lower())][:self.troncatura]
                 for t in testi]
        lungo = max(len(r) for r in righe)
        return [SimpleNamespace(ids=r + [0] * (lungo - len(r)),
                                attention_mask=[1] * len(r) + [0] * (lungo - len(r)))
                for r in righe]


class _Sessione:
    """Come l'ONNX ufficiale: esce l'hidden state 3D, il pooling lo fa il codice vero."""

    def __init__(self, percorso, opzioni=None, providers=None):
        pass

    def get_inputs(self):
        return [SimpleNamespace(name=n) for n in ("input_ids", "attention_mask", "token_type_ids")]

    def run(self, _uscite, feed):
        ids = feed["input_ids"]
        out = np.zeros(ids.shape + (384,), dtype=np.float32)
        out[ids == 0, 100] = 50.0       # il padding dominerebbe, se la maschera non contasse
        for c in (1, 2, 3):
            out[ids == c, c] = 1.0
        return [out]


@pytest.fixture()
def fresco(monkeypatch):
    mio = lambda m: m.split(".")[0] in _NOSTRI          # noqa: E731
    monkeypatch.syspath_prepend(str(_SERVIZIO / "tools"))
    monkeypatch.syspath_prepend(str(_SERVIZIO))
    prima = {m: sys.modules.pop(m) for m in list(sys.modules) if mio(m)}
    yield
    db = sys.modules.get("app.db")
    if db:
        for c in getattr(db._LOCALE, "conns", {}).values():
            c._chiudi_davvero()
    for m in [m for m in sys.modules if mio(m)]:
        del sys.modules[m]
    sys.modules.update(prima)


RIGHE = [
    ("auto", "Ieri ho portato la vettura dal meccanico per la revisione annuale dei freni"),
    ("cucina", "La ricetta del risotto ai funghi richiede brodo caldo e molta pazienza"),
    ("orto", "Nel giardino ho potato i cespugli e seminato il prato vicino al cancello"),
]


def _crea_db(percorso: Path) -> None:
    c = sqlite3.connect(percorso)
    c.executescript(
        "CREATE TABLE messages(uuid TEXT PRIMARY KEY, project TEXT, ts TEXT, content TEXT, "
        "sender TEXT DEFAULT '', tools TEXT DEFAULT '', thinking TEXT DEFAULT '', "
        "attachments TEXT DEFAULT '');"
        "CREATE VIRTUAL TABLE messages_fts USING fts5(uuid, project, ts, content, "
        "content='messages', content_rowid='rowid');")
    c.executemany("INSERT INTO messages(uuid, project, ts, content) VALUES (?, 'p', "
                  "'2026-05-01T10:00:00Z', ?)", RIGHE)
    c.execute("INSERT INTO messages_fts(messages_fts) VALUES ('rebuild')")
    c.commit()
    c.close()


def test_l_impronta_vera_apre_e_chiude_la_ricerca_per_senso(fresco, tmp_path, monkeypatch):
    monkeypatch.setattr(ort, "InferenceSession", _Sessione)
    monkeypatch.setattr(tokenizers, "Tokenizer", _Tokenizzatore)
    modello = tmp_path / "modello"
    modello.mkdir()
    (modello / "model.onnx").write_bytes(b"byte qualunque del modello")
    (modello / "tokenizer.json").write_bytes(b"byte qualunque del tokenizer")
    cartella = tmp_path / "db"
    cartella.mkdir()
    _crea_db(cartella / "arch.db")
    monkeypatch.setenv("ARCHIVE_DB_DIR", str(cartella))
    monkeypatch.setenv("ARCHIVE_MODEL_DIR", str(modello))
    for v in ("ARCHIVE_DB_PATHS", "ARCHIVE_TUTTI_APRE_I_RISERVATI"):
        monkeypatch.delenv(v, raising=False)

    import costruisci_indice as ci
    assert ci.main(["--db", str(cartella / "arch.db"), "--modello", str(modello),
                    "--tutto", "--thread", "1"]) == 0
    from app import db, semantica

    idx = sqlite3.connect(cartella / "arch.vec.db")
    scheda = dict(idx.execute("SELECT chiave, valore FROM indice_meta"))
    idx.close()
    assert scheda["modello_impronta"] == semantica.impronta_modello(modello)

    # le parole da sole non la trovano
    assert db.search("automobile") == []
    out = db.search_ibrida("automobile")
    assert semantica.impronta_in_uso() == semantica.impronta_modello(modello)
    assert out["modo"] == "ibrida" and "saltati" not in out
    assert out["righe"][0]["uuid"] == "auto"
    assert out["righe"][0]["origine"] == "vettori"

    # cambia un byte del modello; il processo riparte (le cache di modulo si azzerano)
    byte = bytearray((modello / "model.onnx").read_bytes())
    byte[0] ^= 1
    (modello / "model.onnx").write_bytes(bytes(byte))
    for nome in ("_SESSIONE", "_TOKENIZER", "_IMPRONTA"):
        monkeypatch.setattr(semantica, nome, None)

    out = db.search_ibrida("automobile")
    assert out["modo"] == "parole"
    assert out["righe"] == []
    assert [(s["db"], s["ramo"]) for s in out["saltati"]] == [("arch", "vettori")]
    assert "altro spazio" in out["saltati"][0]["motivo"]          # la risposta lo DICE
    assert out["indici"][0]["verifica"]["stato"].startswith("non interrogato")
    # la metà per parole resta
    righe = db.search_ibrida("risotto")["righe"]
    assert [(r["uuid"], r["origine"]) for r in righe] == [("cucina", "fts")]
