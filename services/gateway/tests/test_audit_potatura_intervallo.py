"""Fra due tentativi di potatura FALLITI passa un intervallo: non si ritenta a ogni evento.

Una potatura legge il registro intero. Finché falliva (il provvisorio che non si toglie, il
disco pieno) la si ritentava a ogni riga di audit: ogni richiesta pagava una lettura completa
di un file che intanto cresce, cioè proprio l'amplificatore che l'isteresi di `_PRUNE_GROWTH`
toglie quando la potatura riesce (dalla rilettura della potatura fallita, 13/12/2026).
Stdlib, offline."""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import audit  # noqa: E402


@pytest.fixture
def banco(tmp_path, monkeypatch):
    f = tmp_path / "audit.jsonl"
    orologio = [1_000_000.0]
    chiamate: list[float] = []
    monkeypatch.setattr(audit, "_settings", lambda: types.SimpleNamespace(
        audit_log_path=str(f), audit_retention_days=30))
    monkeypatch.setattr(audit.time, "monotonic", lambda: orologio[0])
    monkeypatch.setattr(audit, "_write_failures", 0)
    monkeypatch.setattr(audit, "_last_error", "")
    monkeypatch.setattr(audit, "_next_prune_at", 0)                 # ogni evento vorrebbe potare
    monkeypatch.setattr(audit, "_prossima_potatura_per_eta", float("inf"))
    monkeypatch.setattr(audit, "_riprova_potatura_dopo", 0.0)
    monkeypatch.setattr(audit, "_potatura", {"fallita_dal": "", "volte": 0, "errore": ""})
    monkeypatch.setattr(audit, "_redazione", {"segreti": 0, "troppo_corti": [], "mancanti": [],
                                              "errore": "", "avvisato": False})

    def rotta(path, giorni):
        chiamate.append(orologio[0])
        raise OSError("provvisorio che non si toglie")
    monkeypatch.setattr(audit, "_prune", rotta)
    return types.SimpleNamespace(file=f, orologio=orologio, chiamate=chiamate)


def test_dentro_l_intervallo_una_potatura_fallita_non_si_ritenta(banco):
    for _ in range(5):
        audit.audit({"event": "prova"})
        banco.orologio[0] += 1.0
    assert len(banco.chiamate) == 1
    assert audit.audit_health()["potatura"]["volte"] == 1
    # gli eventi si scrivono tutti: l'intervallo ferma la potatura, non l'audit
    assert banco.file.read_text(encoding="utf-8").count('"event": "prova"') == 5


def test_passato_l_intervallo_si_ritenta(banco):
    audit.audit({"event": "prova"})
    banco.orologio[0] += audit._RIPROVA_POTATURA_OGNI_S - 0.5
    audit.audit({"event": "prova"})
    assert len(banco.chiamate) == 1                     # mezzo secondo prima: ancora no
    banco.orologio[0] += 0.5
    audit.audit({"event": "prova"})
    assert len(banco.chiamate) == 2
    assert audit.audit_health()["potatura"]["volte"] == 2
    # e l'intervallo riparte dal SECONDO tentativo, non dal primo
    banco.orologio[0] += audit._RIPROVA_POTATURA_OGNI_S - 0.5
    audit.audit({"event": "prova"})
    assert len(banco.chiamate) == 2


def test_l_intervallo_e_breve_e_non_nullo():
    # abbastanza lungo da non rileggere il registro a ogni richiesta, abbastanza corto perché
    # un guasto passeggero (un provvisorio tolto a mano) si curi da solo in pochi minuti
    assert 10 <= audit._RIPROVA_POTATURA_OGNI_S <= 600


def test_una_potatura_riuscita_toglie_l_attesa(banco, monkeypatch):
    audit.audit({"event": "prova"})                     # fallisce: parte l'attesa
    banco.orologio[0] += audit._RIPROVA_POTATURA_OGNI_S
    riuscite: list[float] = []
    monkeypatch.setattr(audit, "_prune", lambda path, giorni: riuscite.append(banco.orologio[0]))
    audit.audit({"event": "prova"})                     # riesce
    assert len(riuscite) == 1
    assert audit.audit_health()["potatura"]["volte"] == 0
    # dopo un successo non resta nessuna attesa: la prossima potatura dovuta parte subito
    monkeypatch.setattr(audit, "_next_prune_at", 0)
    banco.orologio[0] += 1.0
    audit.audit({"event": "prova"})
    assert len(riuscite) == 2


def test_l_attesa_vale_anche_per_la_potatura_per_eta(banco, monkeypatch):
    monkeypatch.setattr(audit, "_next_prune_at", 10**12)            # la dimensione non chiede
    monkeypatch.setattr(audit, "_prossima_potatura_per_eta", 0.0)   # l'età sì, a ogni evento
    for _ in range(4):
        audit.audit({"event": "prova"})
        banco.orologio[0] += 1.0
    assert len(banco.chiamate) == 1


def test_il_registro_del_contenitore_non_si_riempie(banco, caplog):
    import logging
    with caplog.at_level(logging.WARNING, logger=audit.log.name):
        for _ in range(20):
            audit.audit({"event": "prova"})
            banco.orologio[0] += 1.0
    assert sum("potatura fallita" in r.getMessage() for r in caplog.records) == 1


def test_l_ora_di_sistema_riportata_indietro_non_allunga_l_attesa(banco, monkeypatch):
    # una macchina parte con l'orologio avanti, una potatura fallisce, poi l'ora viene corretta
    # all'indietro di un giorno: l'attesa è una durata e non deve accorgersene
    ora = [2_000_000_000.0]
    monkeypatch.setattr(audit.time, "time", lambda: ora[0])
    audit.audit({"event": "prova"})                     # fallisce
    ora[0] -= 86400.0
    banco.orologio[0] += audit._RIPROVA_POTATURA_OGNI_S
    audit.audit({"event": "prova"})
    assert len(banco.chiamate) == 2


def test_l_ora_di_sistema_portata_avanti_non_accorcia_l_attesa(banco, monkeypatch):
    ora = [2_000_000_000.0]
    monkeypatch.setattr(audit.time, "time", lambda: ora[0])
    audit.audit({"event": "prova"})                     # fallisce
    ora[0] += 86400.0
    banco.orologio[0] += 1.0
    audit.audit({"event": "prova"})
    assert len(banco.chiamate) == 1
