"""Compito 6 — i `studio_create_*` (core.py) con `_create_and_resolve_artifact_id` vero.

test_studio_id.py prova `_create_and_resolve_artifact_id` sostituendo `_run` e `_run_json`
(righe 72-117): le sette funzioni pubbliche non girano. Finto: solo il programma `nlm`.
I nomi dei tipi nelle risposte («slides», «quiz»…) sono quelli che il codice confronta
(core.py); non li ho verificati contro un nlm vero.
Nel caso ambiguo il codice solleva, non ripiega.
"""
from __future__ import annotations

import json
import sys

import pytest

from app import core

_NLM = """
import json, sys, uuid, pathlib
qui = pathlib.Path(__file__).parent
a = sys.argv[1:]
with open(qui / "chiamate.jsonl", "a") as f:
    f.write(json.dumps(a) + "\\n")
s = json.loads((qui / "stato.json").read_text())
if a[:2] == ["status", "artifacts"]:
    print(json.dumps(s["artefatti"]))
elif a[1] == "create":
    nuovi = [{"id": str(uuid.uuid4()), "type": t, "status": "in_progress"} for t in s["comparsi"]]
    s["artefatti"] = nuovi + s["artefatti"]
    (qui / "stato.json").write_text(json.dumps(s))
else:
    sys.exit("comando inatteso")
"""

_FONTI = ["s1", "s2"]
_CODA = ["--source-ids", "s1,s2"]

_CASI = {
    "audio": (lambda: core.studio_create_audio("nb-1", format="brief", length="short", language="en",
                                               focus="F", source_ids=_FONTI),
              ["audio", "create", "--format", "brief", "--length", "short", "--language", "en",
               "--confirm", "--focus", "F"]),
    "video": (lambda: core.studio_create_video("nb-1", format="cinematic", style="custom",
                                               style_prompt="SP", focus="F", language="de",
                                               source_ids=_FONTI),
              ["video", "create", "--format", "cinematic", "--style", "custom", "--language", "de",
               "--confirm", "--style-prompt", "SP", "--focus", "F"]),
    "slides": (lambda: core.studio_create_slides("nb-1", format="presenter_slides", length="short",
                                                 focus="F", language="fr", source_ids=_FONTI),
               ["slides", "create", "--format", "presenter_slides", "--length", "short",
                "--language", "fr", "--confirm", "--focus", "F"]),
    "infographic": (lambda: core.studio_create_infographic(
                        "nb-1", orientation="square", detail="concise", style="clay", focus="F",
                        language="es", source_ids=_FONTI),
                    ["infographic", "create", "--orientation", "square", "--detail", "concise",
                     "--style", "clay", "--language", "es", "--confirm", "--focus", "F"]),
    "report": (lambda: core.studio_create_report("nb-1", format="Create Your Own", prompt="P",
                                                 language="en", source_ids=_FONTI),
               ["report", "create", "--format", "Create Your Own", "--language", "en",
                "--confirm", "--prompt", "P"]),
    "quiz": (lambda: core.studio_create_quiz("nb-1", count=4, difficulty=5, focus="F",
                                             source_ids=_FONTI),
             ["quiz", "create", "--count", "4", "--difficulty", "5", "--confirm", "--focus", "F"]),
    "flashcards": (lambda: core.studio_create_flashcards("nb-1", difficulty="hard", focus="F",
                                                         source_ids=_FONTI),
                   ["flashcards", "create", "--difficulty", "hard", "--confirm", "--focus", "F"]),
}


@pytest.fixture
def nlm(tmp_path, monkeypatch):
    eseguibile = tmp_path / "nlm"
    eseguibile.write_text("#!" + sys.executable + "\n" + _NLM)
    eseguibile.chmod(0o755)
    monkeypatch.setattr(core, "NLM", str(eseguibile))

    def prepara(kind, comparsi):
        vecchio = [{"id": "vecchio", "type": kind, "status": "completed"}]
        (tmp_path / "stato.json").write_text(json.dumps({"artefatti": vecchio, "comparsi": comparsi}))

    def letto():
        chiamate = [json.loads(r) for r in (tmp_path / "chiamate.jsonl").read_text().splitlines()]
        return chiamate, json.loads((tmp_path / "stato.json").read_text())["artefatti"]

    return prepara, letto


@pytest.mark.parametrize("kind", list(_CASI))
def test_argomenti_arrivati_e_id_restituito(nlm, kind):
    prepara, letto = nlm
    prepara(kind, [kind])
    crea, attesi = _CASI[kind]
    aid = crea()
    chiamate, artefatti = letto()
    assert aid == artefatti[0]["id"] != "vecchio"
    assert [c for c in chiamate if c[1] == "create"] == [attesi + _CODA + ["--", "nb-1"]]


@pytest.mark.parametrize("kind", list(_CASI))
def test_due_nuovi_di_tipo_diverso_vale_quello_del_tipo_chiesto(nlm, kind):
    prepara, letto = nlm
    prepara(kind, ["altro_tipo", kind])
    aid = _CASI[kind][0]()
    _, artefatti = letto()
    assert aid == artefatti[1]["id"]


@pytest.mark.parametrize("doppio", [True, False], ids=["due_dello_stesso_tipo", "nessuno_nuovo"])
@pytest.mark.parametrize("kind", list(_CASI))
def test_se_resta_ambiguo_non_restituisce_un_id(nlm, kind, doppio):
    prepara, _ = nlm
    prepara(kind, [kind, kind] if doppio else [])
    with pytest.raises(core.IdNonDeterminato):
        _CASI[kind][0]()
