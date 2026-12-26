"""Compito 8 — la sonda nel suo giro (`avvia`, `_giro`, `ultimo`: sonda.py) e che cosa
ne dicono `internal_nlm_status` e `doctor` (core.py).

test_sonda.py prova `sonda_una_volta` sostituendo `core.nb_list` (righe 60-67) e `_dir_stato`
(riga 25); `avvia` e `_giro` non girano. Finto: il programma `nlm`, e l'orologio della sonda
(`sonda.time`), il cui `sleep` annota l'attesa e al giro voluto chiude il thread con
SystemExit; per la durata del giro `threading.excepthook` ignora solo quello.
"""
from __future__ import annotations

import asyncio
import json
import sys
import threading
import types
import uuid

import pytest
from starlette.requests import Request

from app import core, memoria, server, sonda
from app.settings import get_settings

_NLM = """
import json, sys, pathlib
qui = pathlib.Path(__file__).parent
a = sys.argv[1:]
guasti = json.loads((qui / "guasti.json").read_text())
chiave = a[0]
if chiave in guasti:
    sys.stderr.write(guasti[chiave])
    sys.exit(1)
if chiave == "--version":
    print("nlm version 0.0-prova\\nsecondariga")
elif chiave == "notebook":
    print(json.dumps([{"id": "n1", "title": "uno"}, {"id": "n2", "title": "_ingest_ab"}]))
elif chiave == "usage":
    print(json.dumps({"windows": [{"percent_used": 12}, {"percent_used": 40}], "tier": "x"}))
"""

_SCADUTA = "Error: Authentication expired. Run `nlm login`."


@pytest.fixture
def mondo(tmp_path, monkeypatch):
    segreto = "seg-" + uuid.uuid4().hex
    eseguibile = tmp_path / "nlm"
    eseguibile.write_text("#!" + sys.executable + "\n" + _NLM)
    eseguibile.chmod(0o755)
    monkeypatch.setattr(core, "NLM", str(eseguibile))
    monkeypatch.setattr(memoria, "_outbox", [])
    monkeypatch.setenv("NLM_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("GATEWAY_SECRET", segreto)
    monkeypatch.setenv("NB1777_SONDA_ORE", "2")
    get_settings.cache_clear()

    def guasti(**g):
        (tmp_path / "guasti.json").write_text(json.dumps(
            {("--version" if k == "version" else k): v for k, v in g.items()}))

    guasti()
    registro = tmp_path / "home" / "nb1777-state" / "sonda-nlm.jsonl"
    yield types.SimpleNamespace(guasti=guasti, registro=registro, segreto=segreto,
                                casa=tmp_path / "home")
    get_settings.cache_clear()


def _gira(monkeypatch, giri: int) -> list[float]:
    """Avvia la sonda vera e la lascia fare `giri` sonde; torna le attese chieste."""
    attese: list[float] = []
    finito = threading.Event()

    def dormi(secondi):
        attese.append(secondi)
        if len(attese) > giri:
            finito.set()
            raise SystemExit

    with monkeypatch.context() as m:
        prima = threading.excepthook
        m.setattr(threading, "excepthook",
                  lambda a: None if a.exc_type is SystemExit else prima(a))
        m.setattr(sonda, "time", types.SimpleNamespace(sleep=dormi))
        assert sonda.avvia() is True
        assert finito.wait(4), attese
        for t in threading.enumerate():
            if t.name == "sonda-nlm":
                t.join(2)
    return attese


def _stato_dalla_rotta(segreto: str) -> dict:
    richiesta = Request({"type": "http", "method": "GET", "path": "/internal/nlm/status",
                         "headers": [(b"x-vps1777-internal", segreto.encode())],
                         "query_string": b""})
    r = asyncio.run(server.internal_nlm_status(richiesta))
    assert r.status_code == 200
    return json.loads(r.body)


def test_spenta_non_parte(mondo, monkeypatch):
    monkeypatch.setenv("NB1777_SONDA_ORE", "0")
    get_settings.cache_clear()
    assert sonda.avvia() is False
    assert not mondo.registro.exists()


def test_un_giro_con_nlm_che_risponde(mondo, monkeypatch):
    assert _gira(monkeypatch, 1) == [300, 7200.0]
    righe = [json.loads(r) for r in mondo.registro.read_text().splitlines()]
    assert len(righe) == 1
    assert (righe[0]["esito"], righe[0]["quota_usata"]) == ("ok", 40.0)
    assert memoria._outbox == []
    assert _stato_dalla_rotta(mondo.segreto)["sonda"] == righe[0]
    d = core.doctor()
    assert d["sonda"] == righe[0]
    assert d["version"] == "nlm version 0.0-prova"
    assert (d["notebooks_count"], d["ingest_orphans"]) == (2, 1)
    assert "auth" not in d and "list_error" not in d


def test_due_giri_con_la_sessione_scaduta_un_avviso_solo(mondo, monkeypatch):
    mondo.guasti(notebook=_SCADUTA)
    assert _gira(monkeypatch, 2) == [300, 7200.0, 7200.0]
    righe = [json.loads(r) for r in mondo.registro.read_text().splitlines()]
    assert [r["esito"] for r in righe] == ["auth_scaduta", "auth_scaduta"]
    assert all("quota_usata" not in r for r in righe)
    assert [a["kind"] for a in memoria._outbox] == ["nlm_auth"]
    assert _stato_dalla_rotta(mondo.segreto)["sonda"] == righe[-1]
    d = core.doctor()
    assert d["sonda"] == righe[-1]
    assert d["auth"] == "scaduta" and d["list_error"]
    assert "notebooks_count" not in d


def test_il_ciclo_sopravvive_a_un_giro_che_solleva(mondo, monkeypatch):
    mondo.casa.mkdir()
    (mondo.casa / "nb1777-state").write_text("è un file: il registro non si può scrivere")
    assert _gira(monkeypatch, 2) == [300, 7200.0, 7200.0]
    assert sonda.ultimo() is None


def test_doctor_se_nlm_non_parte(mondo):
    mondo.guasti(version="nlm rotto")
    d = core.doctor()
    assert d["error"]
    assert not {"version", "sonda", "notebooks_count", "list_error"} & set(d)


def test_doctor_se_l_elenco_fallisce_per_altro(mondo):
    mondo.guasti(notebook="Error: Could not reach NotebookLM")
    d = core.doctor()
    assert d["list_error"] and "auth" not in d and "notebooks_count" not in d


def test_doctor_se_il_registro_non_si_decodifica(mondo):
    mondo.registro.parent.mkdir(parents=True)
    mondo.registro.write_bytes(b"\xff\xfe\n")
    d = core.doctor()
    assert d["sonda"] is None and d["notebooks_count"] == 2


def test_un_registro_con_byte_rovinati_non_ferma_la_sonda(tmp_path, monkeypatch):
    """26/12/2026: un byte non UTF-8 nel registro sollevava UnicodeDecodeError in `ultimo`, quindi nello stato
    chiesto dal gateway, e a ogni giro prima di scrivere: la sonda non registrava più niente."""
    monkeypatch.setattr(sonda, "_dir_stato", lambda: tmp_path)
    sonda._registra({"quando": "prima", "esito": "ok"})
    with open(sonda._registro(), "ab") as f:
        f.write(b"\xff\xfe rovinata\n")
    assert sonda.ultimo() == {"quando": "prima", "esito": "ok"}
    sonda._registra({"quando": "dopo", "esito": "ok"})
    assert sonda.ultimo() == {"quando": "dopo", "esito": "ok"}
