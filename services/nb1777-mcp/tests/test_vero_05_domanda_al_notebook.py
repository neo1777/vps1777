"""Compito 5 — `notebook_query` vera (core.py).

Oggi è sostituita in test_query_in_corso.py (righe 32-106), test_ocr_cleanup.py (34, 50, 61) e
test_trascrizione_dal_contenuto.py (27); test_query_proiezione.py prova solo `_proietta_query`.
Finto: solo il programma `nlm`.
"""
from __future__ import annotations

import json
import sys

import pytest

from app import core

_NLM = """
import json, sys, pathlib
qui = pathlib.Path(__file__).parent
a = sys.argv[1:]
with open(qui / "chiamate.jsonl", "a") as f:
    f.write(json.dumps(a) + "\\n")
r = json.loads((qui / "risposta.json").read_text())
sys.stdout.write(r["stdout"])
sys.stderr.write(r["stderr"])
sys.exit(r["codice"])
"""

_RISPOSTA = {
    "answer": "Letto nelle fonti [1].\n\nQuesto invece no.",
    "conversation_id": "conv-7",
    "sources_used": ["s1", "s1", "s2"],
    "references": [{"source_id": "s1", "citation_number": 1, "cited_text": "x" * 500}],
}


@pytest.fixture
def nlm(tmp_path, monkeypatch):
    eseguibile = tmp_path / "nlm"
    eseguibile.write_text("#!" + sys.executable + "\n" + _NLM)
    eseguibile.chmod(0o755)
    monkeypatch.setattr(core, "NLM", str(eseguibile))

    def risponde(stdout="", stderr="", codice=0):
        (tmp_path / "risposta.json").write_text(
            json.dumps({"stdout": stdout, "stderr": stderr, "codice": codice}))

    def chiamate():
        return [json.loads(r) for r in (tmp_path / "chiamate.jsonl").read_text().splitlines()]

    return risponde, chiamate


def test_domanda_e_risposta_proiettata(nlm):
    risponde, chiamate = nlm
    risponde(json.dumps(_RISPOSTA))
    out = core.notebook_query("nb-1", "- qual è il punto?")
    assert chiamate() == [["query", "notebook", "--json", "--timeout", "240.0",
                           "--", "nb-1", "- qual è il punto?"]]
    assert out["answer"] == _RISPOSTA["answer"]
    assert out["sources_used"] == ["s1", "s2"]
    assert out["references"] == [{"citation_number": 1, "source_id": "s1", "anteprima": "x" * 160}]
    assert out["senza_citazioni"]["paragrafi"] == 1
    assert out["senza_citazioni"]["su_totale"] == 2
    piena = core.notebook_query("nb-1", "d", verbose=True)
    assert piena["references"] == _RISPOSTA["references"]


def test_la_conversazione_prosegue_e_le_fonti_si_scelgono(nlm):
    risponde, chiamate = nlm
    risponde(json.dumps(_RISPOSTA))
    primo = core.notebook_query("nb-1", "prima")
    core.notebook_query("nb-1", "seconda", conversation_id=primo["conversation_id"],
                        source_ids=["s1", "s2"], timeout=30)
    assert chiamate()[1] == ["query", "notebook", "--json", "--timeout", "30",
                             "--source-ids", "s1,s2", "--conversation-id", "conv-7",
                             "--", "nb-1", "seconda"]


def test_una_sessione_scaduta_diventa_nlmautherror(nlm):
    risponde, _ = nlm
    risponde(stderr="Error: Authentication expired. Run `nlm login`.", codice=1)
    with pytest.raises(core.NLMAuthError):
        core.notebook_query("nb-1", "d")


def test_un_altro_errore_non_e_di_auth(nlm):
    risponde, _ = nlm
    risponde(stderr="Error: qualcosa di diverso", codice=1)
    with pytest.raises(core.NLMError) as e:
        core.notebook_query("nb-1", "d")
    assert not isinstance(e.value, core.NLMAuthError)
