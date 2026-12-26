"""Compito 2: `apri_modello` (app/semantica.py) e il fallimento di `_carica_e_misura`.

Oggi `apri_modello` è sostituita da un finto in tests/test_modello_caldo.py e in
tests/test_ibrida_verifica.py.

Restano finti solo `onnxruntime.InferenceSession`, `tokenizers.Tokenizer` e la funzione di
telemetria di onnxruntime (per registrare se viene chiamata). `ort.SessionOptions` è vera.
"""
from __future__ import annotations

from pathlib import Path

import pytest

ort = pytest.importorskip("onnxruntime")
tokenizers = pytest.importorskip("tokenizers")

_SERVIZIO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def semantica(monkeypatch):
    monkeypatch.syspath_prepend(str(_SERVIZIO))
    from app import semantica as s
    for nome in ("_SESSIONE", "_TOKENIZER", "_IMPRONTA"):
        monkeypatch.setattr(s, nome, None)
    monkeypatch.setattr(s, "_STATO", {"stato": "non_caricato"})
    return s


@pytest.fixture()
def bordo(monkeypatch):
    """Il motore finto: registra che cosa gli arriva. `guasti` = quante aperture falliscono."""
    registro = {"eventi": [], "sessioni": [], "tok": [], "guasti": 0}

    class Sessione:
        def __init__(self, percorso, opzioni=None, providers=None):
            registro["eventi"].append("sessione")
            registro["sessioni"].append((percorso, opzioni, providers))
            if registro["guasti"]:
                registro["guasti"] -= 1
                raise RuntimeError("guasto-sintetico")

    class Tok:
        def __init__(self):
            self.troncatura, self.riempie = None, False

        @classmethod
        def from_file(cls, percorso):
            t = cls()
            registro["tok"].append((percorso, t))
            return t

        def enable_truncation(self, n):
            self.troncatura = n

        def enable_padding(self):
            self.riempie = True

    monkeypatch.setattr(ort, "InferenceSession", Sessione)
    monkeypatch.setattr(tokenizers, "Tokenizer", Tok)
    monkeypatch.setattr(ort, "disable_telemetry_events",
                        lambda: registro["eventi"].append("telemetria"), raising=False)
    return registro


def _modello(d: Path, *nomi: str) -> Path:
    d.mkdir(exist_ok=True)
    for n in nomi:
        (d / n).write_bytes(b"qualunque")
    return d


@pytest.mark.parametrize("presenti", [(), ("model.onnx",), ("tokenizer.json",)])
def test_i_file_che_mancano_sono_nominati_e_il_motore_non_parte(semantica, bordo, tmp_path, presenti):
    d = _modello(tmp_path / "m", *presenti)
    with pytest.raises(semantica.SemanticaNonPronta) as exc:
        semantica.apri_modello(d)
    for n in ("model.onnx", "tokenizer.json"):
        assert (str(d / n) in str(exc.value)) is (n not in presenti), n
    assert bordo["sessioni"] == [] and bordo["tok"] == []


def test_thread_troncatura_e_telemetria_passano_al_motore(semantica, bordo, tmp_path):
    d = _modello(tmp_path / "m", "model.onnx", "tokenizer.json")
    sess, tk = semantica.apri_modello(d, thread=3)
    (percorso, opzioni, providers), = bordo["sessioni"]
    assert percorso == str(d / "model.onnx") and providers == ["CPUExecutionProvider"]
    assert opzioni.intra_op_num_threads == 3 and opzioni.inter_op_num_threads == 1
    assert bordo["tok"][0] == (str(d / "tokenizer.json"), tk)
    assert tk.troncatura == semantica.MAX_TOKEN and tk.riempie
    assert bordo["eventi"] == ["telemetria", "sessione"]


def test_senza_la_funzione_di_telemetria_si_apre_lo_stesso(semantica, bordo, tmp_path, monkeypatch):
    monkeypatch.delattr(ort, "disable_telemetry_events", raising=False)
    semantica.apri_modello(_modello(tmp_path / "m", "model.onnx", "tokenizer.json"))
    assert bordo["eventi"] == ["sessione"]


def test_dopo_un_apertura_fallita_lo_stato_e_errore_e_si_riprova(semantica, bordo, tmp_path):
    d = _modello(tmp_path / "m", "model.onnx", "tokenizer.json")
    bordo["guasti"] = 1
    with pytest.raises(RuntimeError, match="guasto-sintetico"):
        semantica._carica_modello(d)
    stato = semantica.stato_modello(d)
    assert stato["stato"] == "errore" and "guasto-sintetico" in stato["errore"]
    assert semantica._SESSIONE is None

    sess, _tk = semantica._carica_modello(d)
    assert len(bordo["sessioni"]) == 2 and sess is semantica._SESSIONE
    assert semantica.stato_modello(d)["stato"] == "caricato"
    assert bordo["sessioni"][1][1].intra_op_num_threads == 2       # il server ne usa due
