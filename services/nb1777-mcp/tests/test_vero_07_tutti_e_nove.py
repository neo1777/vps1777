"""Compito 7 — `studio_create_all_9` (core.py) con le nove creazioni vere.

Nessuna prova lo esegue (test_codici_errore.py lo nomina soltanto). Finto: solo `nlm`.
"""
from __future__ import annotations

import json
import sys
import uuid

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
    if a[0] == s["rompi"]:
        sys.exit(s["errore"])
    nuovo = {"id": str(uuid.uuid4()), "type": a[0].replace("-", "_"), "status": "completed"}
    s["artefatti"].append(nuovo)
    (qui / "stato.json").write_text(json.dumps(s))
else:
    sys.exit("comando inatteso")
"""

_COMANDI = ["audio", "video", "slides", "mindmap", "infographic", "data-table", "report",
            "quiz", "flashcards"]
_TIPI = [c.replace("-", "_") for c in _COMANDI]


@pytest.fixture
def nlm(tmp_path, monkeypatch):
    eseguibile = tmp_path / "nlm"
    eseguibile.write_text("#!" + sys.executable + "\n" + _NLM)
    eseguibile.chmod(0o755)
    monkeypatch.setattr(core, "NLM", str(eseguibile))

    def prepara(rompi="", errore=""):
        (tmp_path / "stato.json").write_text(
            json.dumps({"artefatti": [], "rompi": rompi, "errore": errore}))

    def letto():
        chiamate = [json.loads(r) for r in (tmp_path / "chiamate.jsonl").read_text().splitlines()]
        artefatti = json.loads((tmp_path / "stato.json").read_text())["artefatti"]
        return [c for c in chiamate if c[1] == "create"], {a["type"]: a["id"] for a in artefatti}

    return prepara, letto


def test_nove_in_ordine_con_lingua_e_fonti(nlm):
    prepara, letto = nlm
    prepara()
    out = core.studio_create_all_9("nb-1", source_ids=["s1", "s2"], language="en")
    creazioni, ids = letto()
    assert [c[0] for c in creazioni] == _COMANDI
    assert list(out) == _TIPI
    assert out == ids
    for c in creazioni:
        assert c[c.index("--source-ids") + 1] == "s1,s2", c
        if c[0] not in ("mindmap", "quiz", "flashcards"):
            assert c[c.index("--language") + 1] == "en", c
    report = creazioni[_COMANDI.index("report")]
    assert report[report.index("--format") + 1] == "Study Guide"


def test_skip_non_chiama_nlm(nlm):
    prepara, letto = nlm
    prepara()
    out = core.studio_create_all_9("nb-1", skip=("video", "data_table"))
    creazioni, ids = letto()
    assert [c[0] for c in creazioni] == [c for c in _COMANDI if c not in ("video", "data-table")]
    assert out["video"] == out["data_table"] == "SKIPPED"
    assert {k: v for k, v in out.items() if v != "SKIPPED"} == ids


def test_una_che_fallisce_non_ferma_le_altre(nlm):
    prepara, letto = nlm
    guasto = "guasto-" + uuid.uuid4().hex
    prepara(rompi="slides", errore=guasto)
    out = core.studio_create_all_9("nb-1")
    creazioni, ids = letto()
    assert [c[0] for c in creazioni] == _COMANDI
    assert out["slides"].startswith("ERROR") and guasto in out["slides"]
    assert {k: v for k, v in out.items() if k != "slides"} == ids
