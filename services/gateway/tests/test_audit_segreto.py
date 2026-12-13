"""Il segreto del gateway non entra nel registro di audit, in nessun valore (13/12/2026).

Trovato leggendo il gateway per un'altra cura: l'audit ha un elenco chiuso di CHIAVI, ma i
VALORI li scriveva com'erano. Un client che collega un connettore chiede il documento di
scoperta sotto il percorso del connettore (`/.well-known/oauth-protected-resource/<segreto>/
<servizio>/mcp`); quella richiesta cadeva nel proxy col segreto al posto sbagliato, e il proxy
annotava il rifiuto col percorso intero: il segreto, in chiaro, in un file che finisce nei backup.

Qui si prova la regola nel punto dove passa ogni evento: prima di scrivere, il segreto si
sostituisce in ogni valore. Stdlib, offline, col seam `_settings()` come le altre prove dell'audit.
"""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import audit  # noqa: E402

SEGRETO = "0123456789abcdef" + "fedcba9876543210"          # finto


def _wire(monkeypatch, tmp_path: Path, **extra) -> Path:
    log_path = tmp_path / "audit.jsonl"
    monkeypatch.setattr(audit, "_settings", lambda: types.SimpleNamespace(
        audit_log_path=str(log_path), audit_retention_days=30, **extra))
    monkeypatch.setattr(audit, "_write_failures", 0)
    monkeypatch.setattr(audit, "_last_error", "")
    monkeypatch.setattr(audit, "_next_prune_at", audit._PRUNE_SIZE)
    monkeypatch.setattr(audit, "_prossima_potatura_per_eta", float("inf"))
    return log_path


@pytest.mark.parametrize("evento", [
    {"event": "proxy_secret_mismatch", "service": "oauth-protected-resource",
     "path": f"{SEGRETO}/archive/mcp"},
    {"event": "proxy_secret_mismatch", "service": SEGRETO, "path": "mcp"},
    {"event": "x", "error": f"GET https://gateway.example.invalid/{SEGRETO}/nb1777/mcp → 502"},
    {"event": "x", "files": [f"a/{SEGRETO}", "b"], "fields": {"dove": f"{SEGRETO}/x"}},
    {"event": "x", "path": f"{SEGRETO}{SEGRETO}"},
])
def test_il_segreto_non_si_scrive_in_nessun_valore(monkeypatch, tmp_path, evento) -> None:
    log_path = _wire(monkeypatch, tmp_path, effective_gateway_secret=SEGRETO)
    audit.audit(evento)
    testo = log_path.read_text(encoding="utf-8")
    assert SEGRETO not in testo
    assert "***" in testo                       # si vede che lì c'era qualcosa
    riga = json.loads(testo.splitlines()[-1])
    assert riga["event"] == evento["event"]     # il resto dell'evento è intatto


def test_il_resto_del_percorso_resta_leggibile(monkeypatch, tmp_path) -> None:
    log_path = _wire(monkeypatch, tmp_path, effective_gateway_secret=SEGRETO)
    audit.audit({"event": "proxy_secret_mismatch", "service": "oauth-protected-resource",
                 "path": f"{SEGRETO}/archive/mcp"})
    riga = json.loads(log_path.read_text(encoding="utf-8").splitlines()[-1])
    assert riga["path"] == "***/archive/mcp" and riga["service"] == "oauth-protected-resource"


@pytest.mark.parametrize("extra", [{}, {"effective_gateway_secret": ""},
                                   {"effective_gateway_secret": None}])
def test_senza_un_segreto_configurato_l_evento_si_scrive_com_e(monkeypatch, tmp_path, extra) -> None:
    log_path = _wire(monkeypatch, tmp_path, **extra)
    audit.audit({"event": "x", "path": "a/b/c", "i": 3})
    riga = json.loads(log_path.read_text(encoding="utf-8").splitlines()[-1])
    assert riga["path"] == "a/b/c" and riga["i"] == 3


def test_un_segreto_troppo_corto_non_cancella_mezzo_registro(monkeypatch, tmp_path) -> None:
    """Un segreto di pochi caratteri (configurazione sbagliata) non deve trasformare in
    asterischi ogni valore che lo contiene per caso: sotto la soglia non si sostituisce."""
    log_path = _wire(monkeypatch, tmp_path, effective_gateway_secret="mcp")
    audit.audit({"event": "x", "path": "archive/mcp"})
    riga = json.loads(log_path.read_text(encoding="utf-8").splitlines()[-1])
    assert riga["path"] == "archive/mcp"


def test_i_valori_che_non_sono_testo_restano_del_loro_tipo(monkeypatch, tmp_path) -> None:
    log_path = _wire(monkeypatch, tmp_path, effective_gateway_secret=SEGRETO)
    audit.audit({"event": "x", "i": 7, "persisted": True, "rows": None})
    riga = json.loads(log_path.read_text(encoding="utf-8").splitlines()[-1])
    assert riga["i"] == 7 and riga["persisted"] is True and riga["rows"] is None
