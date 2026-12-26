"""Compito 5: la mappa dei temi, dal comando al file e al tool `temi`.

`main` e `ancore_da` di tools/costruisci_temi.py non li esegue nessuno: tests/test_temi.py
legge solo il sorgente. `testi_degli_scambi` e `scrivi_json` non sono provate, e il tool `temi` in
tests/test_temi.py legge un file scritto a mano.

Finti solo `onnxruntime.InferenceSession` e `tokenizers.Tokenizer`. L'indice è quello vero di
tools/costruisci_indice.py, con vec0.
"""
from __future__ import annotations

import asyncio
import json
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
pytest.importorskip("mcp")

_SERVIZIO = Path(__file__).resolve().parents[1]
_NOSTRI = ("app", "costruisci_indice", "costruisci_temi")
# «stipendio» sta nel testo dell'ancora «lavoro»; le altre parole-àncora cadono sullo stesso asse
_CONCETTI = {"automobile": 1, "risotto": 2, "giardino": 3, "stipendio": 4, "salute": 4,
             "famiglia": 4, "soldi": 4, "vita": 4, **{f"marca{i}": 10 + i for i in range(20)}}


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


@pytest.fixture()
def fresco(monkeypatch):
    mio = lambda m: m.split(".")[0] in _NOSTRI          # noqa: E731
    monkeypatch.syspath_prepend(str(_SERVIZIO / "tools"))
    monkeypatch.syspath_prepend(str(_SERVIZIO))
    prima = {m: sys.modules.pop(m) for m in list(sys.modules) if mio(m)}
    yield
    server = sys.modules.get("app.server")
    if server:
        server._ESECUTORE.shutdown(wait=True)
    for m in [m for m in sys.modules if mio(m)]:
        del sys.modules[m]
    sys.modules.update(prima)


def _crea_db(percorso: Path, scambi: list[tuple[str, str]], ruolo: str = "") -> None:
    """Uno scambio = domanda del proprietario (≥80 caratteri) + risposta (≥200)."""
    c = sqlite3.connect(percorso)
    c.execute("CREATE TABLE messages(uuid TEXT PRIMARY KEY, project TEXT, ts TEXT, content TEXT, "
              "speaker TEXT, voice TEXT, tools TEXT DEFAULT '', attachments TEXT DEFAULT '')")
    for i, (uuid, parole) in enumerate(scambi):
        for suff, chi, lunga, minuto in (("", "human", 100, 0), ("r", "assistant", 230, 1)):
            testo = parole
            while len(testo) < lunga:
                testo += " e poi ancora quella cosa di cui si diceva"
            c.execute("INSERT INTO messages(uuid, project, ts, content, speaker, voice) VALUES "
                      "(?,?,?,?,?, 'own')", (uuid + suff, f"chat-{i}", f"2026-09-{i + 1:02d}T10:0{minuto}:00Z",
                                             testo, chi))
    if ruolo:
        c.execute("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT)")
        c.execute("INSERT INTO meta VALUES ('ruolo', ?)", (ruolo,))
    c.commit()
    c.close()


def test_dal_comando_al_file_e_al_tool(fresco, tmp_path, monkeypatch):
    aperture = []

    class Sessione:
        def __init__(self, percorso, opzioni=None, providers=None):
            aperture.append(percorso)

        def get_inputs(self):
            return [SimpleNamespace(name=n) for n in ("input_ids", "attention_mask")]

        def run(self, _uscite, feed):
            ids = feed["input_ids"]
            out = np.zeros(ids.shape + (384,), dtype=np.float32)
            for c in set(_CONCETTI.values()):
                out[ids == c, c] = 1.0
            return [out]

    monkeypatch.setattr(ort, "InferenceSession", Sessione)
    monkeypatch.setattr(tokenizers, "Tokenizer", _Tokenizzatore)
    modello, cartella = tmp_path / "modello", tmp_path / "db"
    modello.mkdir()
    cartella.mkdir()
    for n in ("model.onnx", "tokenizer.json"):
        (modello / n).write_bytes(b"qualunque")

    argomenti = ("automobile automobile automobile", "risotto risotto risotto",
                 "giardino giardino giardino")
    alfa = [(f"a{i:02d}", f"{argomenti[i % 3]} marca{i}") for i in range(12)]
    alfa[7] = ("a07", alfa[7][1] + " stipendio stipendio")
    _crea_db(cartella / "alfa.db", alfa)
    _crea_db(cartella / "diario.db", [(f"d{i}", f"giardino marca{15 + i}") for i in range(3)],
             ruolo="riservato")
    _crea_db(cartella / "nudo.db", [("n0", "risotto marca19")])
    monkeypatch.setenv("ARCHIVE_DB_DIR", str(cartella))
    for v in ("ARCHIVE_DB_PATHS", "ARCHIVE_REDACT", "ARCHIVE_TUTTI_APRE_I_RISERVATI"):
        monkeypatch.delenv(v, raising=False)

    import costruisci_indice as ci
    for nome in ("alfa", "diario"):
        assert ci.main(["--db", str(cartella / f"{nome}.db"), "--modello", str(modello),
                        "--tutto", "--thread", "1"]) == 0
    import costruisci_temi as ct
    from app import semantica, temi

    def lancia(*db_e_opzioni):
        monkeypatch.setattr(sys, "argv", ["costruisci_temi.py", "--db-dir", str(cartella),
                                          "--modello", str(modello), "--db", *db_e_opzioni])
        return ct.main()

    f_temi, f_stato = tmp_path / "temi" / "temi.json", tmp_path / "temi" / "stato.json"
    leggi = lambda f: json.loads(f.read_text(encoding="utf-8"))       # noqa: E731

    # primo giro: calcola le ancore col modello
    aperture.clear()
    assert lancia("alfa") == 0
    assert len(aperture) == 1
    m1, s1 = leggi(f_temi), leggi(f_stato)
    assert m1["scambi"] == 12 and m1["perimetro"] == ["alfa"] and m1["generato"]
    assert set(s1["ancore"]) == set(temi.ANCORE)
    guardare = [t for t in m1["temi"] if t["da_guardare"]]
    assert [[e["uuid"] for e in t["esempi"]] for t in guardare] == [["a07"]]
    assert guardare[0]["ancora"] == "lavoro"
    # le parole vengono dai testi riletti
    di_a00 = next(t for t in m1["temi"] if "a00" in [e["uuid"] for e in t["esempi"]])
    assert "automobile" in di_a00["parole"]
    assert list(f_temi.parent.glob("*.tmp")) == []

    # secondo giro: senza modello, le ancore vengono dallo stato
    for n in ("model.onnx", "tokenizer.json"):
        (modello / n).unlink()
    aperture.clear()
    assert lancia("alfa") == 0
    assert aperture == []
    m2, s2 = leggi(f_temi), leggi(f_stato)
    firma = lambda m: {t["id"]: sorted(e["uuid"] for e in t["esempi"]) for t in m["temi"]}  # noqa: E731
    assert firma(m2) == firma(m1) and s2["ancore"] == s1["ancore"]

    # DB senza indice: esito 3, i due file di prima intatti
    prima = f_temi.read_bytes(), f_stato.read_bytes()
    assert lancia("alfa,nudo") == 3
    assert (f_temi.read_bytes(), f_stato.read_bytes()) == prima

    # il tool legge ciò che il comando ha scritto
    from app import server
    visto = asyncio.run(server.temi())
    assert visto["disponibile"] is True and visto["generato"] == m2["generato"]
    assert {t["id"] for t in visto["temi"]} == {t["id"] for t in m2["temi"] if not t["da_guardare"]}
    assert visto["nascosti"] == {"riservati": 0, "da_guardare": 1}

    # un DB riservato: i temi che lo toccano nascono «da guardare»
    assert lancia("alfa,diario") == 0          # riparte dallo stato
    m3 = leggi(f_temi)
    toccati = [t for t in m3["temi"] if "diario" in t["fonti"]]
    assert toccati and all(t["da_guardare"] and t["riservati"] == ["diario"] for t in toccati)
    assert any(not t["da_guardare"] for t in m3["temi"])
    visti = {e["db"] for t in asyncio.run(server.temi())["temi"] for e in t["esempi"]}
    assert visti == {"alfa"}
    assert semantica.DIM == len(s1["ancore"]["lavoro"])
