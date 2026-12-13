"""Una potatura che fallisce si vede in `audit_health`, non solo nei registri del contenitore.

Se il registro non si riesce a potare (il provvisorio che non si toglie, il disco pieno), ogni
evento riprova e fallisce in silenzio: una riga nei log del contenitore, e un registro che
cresce senza che nessuno lo sappia. È la forma del lavoro pianificato che smette di funzionare
senza dirlo (dalla rilettura della cura dei provvisori, 13/12/2026). Stdlib, offline."""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import audit  # noqa: E402


@pytest.fixture
def registro(tmp_path, monkeypatch):
    f = tmp_path / "audit.jsonl"
    monkeypatch.setattr(audit, "_settings", lambda: types.SimpleNamespace(
        audit_log_path=str(f), audit_retention_days=30))
    monkeypatch.setattr(audit, "_write_failures", 0)
    monkeypatch.setattr(audit, "_last_error", "")
    monkeypatch.setattr(audit, "_next_prune_at", 0)                 # ogni evento prova a potare
    monkeypatch.setattr(audit, "_prossima_potatura_per_eta", float("inf"))
    monkeypatch.setattr(audit, "_potatura", {"fallita_dal": "", "volte": 0, "errore": ""})
    monkeypatch.setattr(audit, "_riprova_potatura_dopo", 0.0)
    monkeypatch.setattr(audit, "_redazione", {"segreti": 0, "troppo_corti": [], "mancanti": [],
                                              "errore": "", "avvisato": False})
    return f


def test_una_potatura_che_fallisce_si_conta_e_si_data(registro, monkeypatch):
    def rotta(path, giorni):
        raise OSError("provvisorio che non si toglie")
    monkeypatch.setattr(audit, "_prune", rotta)
    assert audit.audit_health()["potatura"] == {"fallita_dal": "", "volte": 0, "errore": ""}
    audit.audit({"event": "prova"})
    prima = audit.audit_health()["potatura"]
    assert prima["volte"] == 1 and prima["fallita_dal"]
    assert prima["errore"] == "OSError: provvisorio che non si toglie"
    monkeypatch.setattr(audit, "_riprova_potatura_dopo", 0.0)       # l'intervallo è passato
    audit.audit({"event": "prova"})
    dopo = audit.audit_health()["potatura"]
    assert dopo["volte"] == 2 and dopo["fallita_dal"] == prima["fallita_dal"]   # la PRIMA volta
    # l'evento si scrive lo stesso: la potatura fallita non ferma l'audit
    assert registro.read_text(encoding="utf-8").count('"event": "prova"') == 2
    assert audit.audit_health()["healthy"] is True          # le scritture vanno: è un'altra voce


def test_quando_la_potatura_torna_a_riuscire_il_segno_si_toglie(registro, monkeypatch):
    def rotta(path, giorni):
        raise ValueError("x")
    monkeypatch.setattr(audit, "_prune", rotta)
    audit.audit({"event": "prova"})
    assert audit.audit_health()["potatura"]["volte"] == 1
    monkeypatch.setattr(audit, "_prune", lambda path, giorni: None)
    monkeypatch.setattr(audit, "_next_prune_at", 0)
    monkeypatch.setattr(audit, "_riprova_potatura_dopo", 0.0)       # l'intervallo è passato
    audit.audit({"event": "prova"})
    assert audit.audit_health()["potatura"] == {"fallita_dal": "", "volte": 0, "errore": ""}


def test_l_errore_non_porta_un_testo_senza_fine(registro, monkeypatch):
    def rotta(path, giorni):
        raise OSError("x" * 5000)
    monkeypatch.setattr(audit, "_prune", rotta)
    audit.audit({"event": "prova"})
    assert len(audit.audit_health()["potatura"]["errore"]) <= 300
