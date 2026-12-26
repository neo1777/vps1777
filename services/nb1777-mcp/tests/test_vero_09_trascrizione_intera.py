"""Compito 9 — `transcribe_document` (core.py) e poi `sweep_ingest_notebooks` (951), interi.

test_ocr_cleanup.py (righe 29-86) e test_trascrizione_dal_contenuto.py (20-77) sostituiscono
`nb_create`, `source_add_file`, `source_contenuto`/`notebook_query`, `nb_delete`; lo sweep là
ha `nb_list` e `nb_delete` finti. Qui sono veri. Finto: il programma `nlm`, e `core.time.sleep`
(le attese di 1 e 2 s fra i tentativi di cancellazione; `time.time` resta vero).
"""
from __future__ import annotations

import json
import sys
import time
import types
import uuid
from datetime import datetime, timezone

import pytest

from app import core

_NLM = """
import json, sys, uuid, pathlib
from datetime import datetime, timezone
qui = pathlib.Path(__file__).parent
a = sys.argv[1:]
with open(qui / "chiamate.jsonl", "a") as f:
    f.write(json.dumps(a) + "\\n")
s = json.loads((qui / "stato.json").read_text())
pos = a[a.index("--") + 1:] if "--" in a else []
def salva():
    (qui / "stato.json").write_text(json.dumps(s))
comando = " ".join(a[:2])
if comando in s["guasti"]:
    sys.exit("Error: guasto finto")
if comando == "notebook create":
    nb = str(uuid.uuid4())
    s["notebook"].append({"id": nb, "title": pos[0],
                          "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
    salva()
    print("Created notebook " + nb)
elif comando == "notebook list":
    print(json.dumps(s["notebook"]))
elif comando == "notebook delete":
    s["notebook"] = [n for n in s["notebook"] if n["id"] != pos[0]]
    salva()
elif comando == "source list":
    print(json.dumps(s["fonti"]))
elif comando == "source add":
    s["fonti"].append({"id": str(uuid.uuid4()), "title": "f"})
    salva()
elif comando == "source content":
    print(json.dumps({"content": s["testo"], "source_type": "pdf"}))
elif comando == "query notebook":
    print(json.dumps({"answer": "dalla domanda"}))
else:
    sys.exit("comando inatteso")
"""


def _iso(epoca: float) -> str:
    return datetime.fromtimestamp(epoca, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def nlm(tmp_path, monkeypatch):
    eseguibile = tmp_path / "nlm"
    eseguibile.write_text("#!" + sys.executable + "\n" + _NLM)
    eseguibile.chmod(0o755)
    monkeypatch.setattr(core, "NLM", str(eseguibile))
    monkeypatch.setattr(core, "time", types.SimpleNamespace(sleep=lambda s: None, time=time.time))
    vecchio = _iso(time.time() - 99999)
    dell_utente = [{"id": str(uuid.uuid4()), "title": "appunti", "updated_at": vecchio},
                   {"id": str(uuid.uuid4()), "title": "copia di _ingest_ab", "updated_at": vecchio}]
    stato = tmp_path / "stato.json"

    def scrivi(**cambi):
        s = json.loads(stato.read_text()) if stato.exists() else {
            "notebook": list(dell_utente), "fonti": [], "testo": "testo estratto", "guasti": []}
        s.update(cambi)
        stato.write_text(json.dumps(s))

    scrivi()

    def letto():
        chiamate = [json.loads(r) for r in (tmp_path / "chiamate.jsonl").read_text().splitlines()]
        return chiamate, json.loads(stato.read_text())

    documento = tmp_path / "doc.pdf"
    documento.write_bytes(b"%PDF-prova")
    return types.SimpleNamespace(scrivi=scrivi, letto=letto, utente=dell_utente,
                                 documento=documento)


def _comandi(chiamate):
    return [" ".join(c[:2]) for c in chiamate]


def test_dal_principio_alla_fine(nlm):
    out = core.transcribe_document(nlm.documento)
    assert out == {"text": "testo estratto", "chars": 14, "cleanup_ok": True,
                   "fonte_tipo": "pdf", "metodo": "contenuto"}
    chiamate, stato = nlm.letto()
    assert stato["notebook"] == nlm.utente, "lo scratch è sparito, i notebook dell'utente no"
    creato = next(c for c in chiamate if c[:2] == ["notebook", "create"])
    assert creato[-1].startswith(core.INGEST_NB_PREFIX)
    aggiunta = next(c for c in chiamate if c[:2] == ["source", "add"])
    assert aggiunta[aggiunta.index("--file") + 1] == str(nlm.documento)


def test_se_il_contenuto_e_vuoto_si_domanda(nlm):
    nlm.scrivi(testo="")
    out = core.transcribe_document(nlm.documento)
    assert (out["text"], out["metodo"], out["cleanup_ok"]) == ("dalla domanda", "domanda", True)


def test_il_notebook_si_cancella_anche_se_la_lettura_fallisce(nlm):
    nlm.scrivi(guasti=["source content", "query notebook"])
    with pytest.raises(core.NLMError):
        core.transcribe_document(nlm.documento)
    chiamate, stato = nlm.letto()
    assert {"notebook create", "notebook delete"} <= set(_comandi(chiamate))
    assert stato["notebook"] == nlm.utente


def test_lo_sweep_toglie_solo_gli_scratch_vecchi_rimasti(nlm):
    nlm.scrivi(guasti=["notebook delete"])
    out = core.transcribe_document(nlm.documento)
    assert out["cleanup_ok"] is False and out["text"] == "testo estratto"
    chiamate, stato = nlm.letto()
    assert _comandi(chiamate).count("notebook delete") == 3
    orfano = stato["notebook"][-1]
    assert orfano["title"].startswith(core.INGEST_NB_PREFIX)

    nlm.scrivi(guasti=[])
    fresco = core.sweep_ingest_notebooks(older_than_s=3600)
    assert (fresco["deleted"], fresco["skipped_recent"]) == ([], 1)

    orfano["updated_at"] = _iso(time.time() - 7200)
    recente = {"id": str(uuid.uuid4()), "title": "_ingest_in_corso", "updated_at": _iso(time.time())}
    nlm.scrivi(notebook=nlm.utente + [orfano, recente])
    res = core.sweep_ingest_notebooks(older_than_s=3600)
    assert res == {"candidates": 1, "deleted": [orfano["id"]], "failed": [],
                   "skipped_recent": 1, "swept_ok": True}
    assert nlm.letto()[1]["notebook"] == nlm.utente + [recente]
