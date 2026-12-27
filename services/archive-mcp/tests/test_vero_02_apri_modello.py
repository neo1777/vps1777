"""Compito 2: `apri_modello` (app/semantica.py) e il fallimento di `_carica_e_misura`.

Oggi `apri_modello` è sostituita da un finto in tests/test_modello_caldo.py e in
tests/test_ibrida_verifica.py.

Restano finti solo `onnxruntime.InferenceSession`, `tokenizers.Tokenizer` e la funzione di
telemetria di onnxruntime (per registrare se viene chiamata). `ort.SessionOptions` è vera.
"""
from __future__ import annotations

import mmap
import os
import subprocess
import sys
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


def test_la_telemetria_e_spenta_prima_che_onnxruntime_si_carichi(tmp_path):
    """onnxruntime si collega a un server di Microsoft già all'`import` (visto con la 1.32): chiamare dopo la sua funzione non basta.
    In un processo nuovo e senza la variabile: quando arriva l'import dev'esserci, e in casa non nasce il suo
    identificativo del dispositivo. Il finto si ferma lì, prima della libreria vera: la prova non esce in rete."""
    d = _modello(tmp_path / "m", "model.onnx", "tokenizer.json")
    prova = (
        "import os, sys\n"
        "class Spia:\n"
        "    def find_spec(self, nome, percorso=None, bersaglio=None):\n"
        "        if nome == 'onnxruntime':\n"
        "            print('ALL-IMPORT', os.environ.get('ORT_DISABLE_TELEMETRY'))\n"
        "            raise ImportError('basta così')\n"
        "sys.meta_path.insert(0, Spia())\n"
        "from pathlib import Path\n"
        "from app import semantica\n"
        "assert 'onnxruntime' not in sys.modules\n"
        "try:\n"
        f"    semantica.apri_modello(Path({str(d)!r}))\n"
        "except semantica.SemanticaNonPronta:\n"
        "    pass\n")
    env = {k: v for k, v in os.environ.items() if k != "ORT_DISABLE_TELEMETRY"}
    r = subprocess.run([sys.executable, "-c", prova], cwd=_SERVIZIO, env={**env, "HOME": str(tmp_path)},
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert "ALL-IMPORT 1" in r.stdout


def test_la_libreria_vera_con_la_variabile_non_lascia_un_identificativo(tmp_path):
    """Se una versione nuova di onnxruntime smettesse di ascoltare la variabile, il segno sarebbe questo file. E se cambiasse
    anche il posto del file la prova non vedrebbe più niente: perciò la variabile dev'essere ancora scritta dentro la
    libreria. Rossa qui vuol dire «guarda di nuovo che cosa fa al caricamento», non «togli la riga»."""
    binario = next((Path(ort.__file__).parent / "capi").glob("onnxruntime_pybind11_state*.so"))
    with open(binario, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
        assert m.find(b"ORT_DISABLE_TELEMETRY") >= 0
    r = subprocess.run([sys.executable, "-c", "import onnxruntime, time; time.sleep(1)"], capture_output=True, text=True, timeout=60,
                       env={**os.environ, "HOME": str(tmp_path), "XDG_CACHE_HOME": str(tmp_path / "c"), "ORT_DISABLE_TELEMETRY": "1"})
    assert r.returncode == 0, r.stderr
    assert not [f for f in tmp_path.rglob("*") if "deviceid" in f.name or "onnxruntime" in f.name]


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
