"""Compito 4 — aggiungere una fonte e sapere QUALE (core.py).

Oggi `_add_and_resolve_id` è sostituita (test_core_argv.py,54,69) e `source_add_file` pure
(test_caricamento_monouso.py); test_prova_a_fetta11.py sostituisce `_source_ids` e
`_run`. Qui girano i quattro `source_add_*`, `_add_and_resolve_id`, `source_list`, `_run`.

Finto: solo il programma `nlm`. Nota: il codice NON legge mai l'id dalla risposta di
`source add`; lo ricava sempre per differenza. La risposta con un id «civetta» lo dimostra.
"""
from __future__ import annotations

import json
import sys
import uuid

import pytest

from app import core

_NLM = """
import json, sys, pathlib
qui = pathlib.Path(__file__).parent
a = sys.argv[1:]
with open(qui / "chiamate.jsonl", "a") as f:
    f.write(json.dumps(a) + "\\n")
s = json.loads((qui / "stato.json").read_text())
if a[:2] == ["source", "list"]:
    print(json.dumps(s["fonti"]))
elif a[:2] == ["source", "add"]:
    # le nuove vanno IN TESTA: «l'ultima della lista» è sempre una vecchia
    s["fonti"] = [{"id": i, "title": "n"} for i in s["nuove"]] + s["fonti"]
    (qui / "stato.json").write_text(json.dumps(s))
    print(s["risposta"])
else:
    sys.exit("comando inatteso")
"""

_CASI = {
    "url": (lambda nb: core.source_add_url(nb, "https://example.invalid/p", title="T", timeout=5),
            ["--url", "https://example.invalid/p", "--title", "T", "--wait", "--wait-timeout", "5"]),
    "youtube": (lambda nb: core.source_add_youtube(nb, "https://example.invalid/v", timeout=5),
                ["--youtube", "https://example.invalid/v", "--wait", "--wait-timeout", "5"]),
    "drive": (lambda nb: core.source_add_drive(nb, "doc-prova", doc_type="slides", timeout=5),
              ["--drive", "doc-prova", "--type", "slides", "--wait", "--wait-timeout", "5"]),
    "file": (lambda nb: core.source_add_file(nb, "/percorso/di/prova.pdf", title="T", timeout=5),
             ["--file", "/percorso/di/prova.pdf", "--title", "T", "--wait", "--wait-timeout", "5"]),
}


@pytest.fixture
def nlm(tmp_path, monkeypatch):
    eseguibile = tmp_path / "nlm"
    eseguibile.write_text("#!" + sys.executable + "\n" + _NLM)
    eseguibile.chmod(0o755)
    monkeypatch.setattr(core, "NLM", str(eseguibile))
    vecchie = [{"id": str(uuid.uuid4()), "title": "a"}, {"id": str(uuid.uuid4()), "title": "b"}]

    def prepara(nuove, risposta=""):
        (tmp_path / "stato.json").write_text(
            json.dumps({"fonti": vecchie, "nuove": nuove, "risposta": risposta}))

    def chiamate():
        return [json.loads(r) for r in (tmp_path / "chiamate.jsonl").read_text().splitlines()]

    return prepara, chiamate, vecchie


@pytest.mark.parametrize("con_civetta", [False, True], ids=["risposta_muta", "risposta_con_un_id"])
@pytest.mark.parametrize("tipo", list(_CASI))
def test_l_id_e_quello_comparso_dopo(nlm, tipo, con_civetta):
    prepara, chiamate, _ = nlm
    nuovo = str(uuid.uuid4())
    prepara([nuovo], f"Source ID: {uuid.uuid4()}" if con_civetta else "")
    aggiungi, attesi = _CASI[tipo]
    assert aggiungi("nb-1") == nuovo
    viste = chiamate()
    assert [c[:2] for c in viste] == [["source", "list"], ["source", "add"], ["source", "list"]]
    assert viste[1][2:] == attesi + ["--", "nb-1"]


@pytest.mark.parametrize("quante", [0, 2], ids=["nessuna_nuova", "due_nuove"])
@pytest.mark.parametrize("tipo", list(_CASI))
def test_nel_dubbio_non_si_indovina(nlm, tipo, quante):
    prepara, chiamate, _ = nlm
    prepara([str(uuid.uuid4()) for _ in range(quante)])
    with pytest.raises(core.IdNonDeterminato):
        _CASI[tipo][0]("nb-1")
    assert [c[:2] for c in chiamate()].count(["source", "add"]) == 1, "non si aggiunge due volte"
