"""Strada 5 — `update --from-intent`: `consume_intent` (vps1777.py:2706-2770) davvero in gioco.

Prima: test_cmd_update_percorsi.py:330-341 sostituisce `consume_intent` con un finto che rende un
numero o solleva (`b.intent`): la lettura del file, la sua cancellazione, il TTL, il nonce e il
confronto con la «latest nota» non giravano mai.

Veri: `_update_target_richiesto` (:4366-4376), `consume_intent`, `state_save`, `progress_write`,
`die`. L'intent è scritto come lo scrive il gateway (services/gateway/app/admin.py:1488-1495 e
miniapp.py:618-624): `target_version`, `requested_by`, `requested_at` (time.time()), `nonce`
(token_hex(16)), come JSON con indent=2. La «latest nota» è `onboarding/update_status.json`, che
nel prodotto scrive il controllo giornaliero.
FINTO: niente (nessun docker, nessun sudo: la strada non li tocca).
Lo stato letto è `var/state.json` vero, riletto dal disco.
"""
from __future__ import annotations

import importlib.util
import json
import secrets
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("vps1777_cli_sostituita05", ROOT / "tools" / "vps1777.py")
v = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v)

LATEST = "1.2.0"


def _repo(tmp_path: Path, latest: str | None = LATEST) -> Path:
    repo = tmp_path / "repo"
    (repo / "onboarding").mkdir(parents=True)
    (repo / "var").mkdir()
    if latest is not None:
        (repo / "onboarding" / "update_status.json").write_text(json.dumps({"latest": latest}))
    return repo


def _intent(repo: Path, **cambia) -> Path:
    """Come lo scrive il gateway (admin.py:1488-1495), con eventuali campi alterati."""
    dati = {"target_version": LATEST, "requested_by": "admin@example.invalid",
            "requested_at": time.time(), "nonce": secrets.token_hex(16)}
    dati.update(cambia)
    for k in [k for k, x in dati.items() if x is None]:
        del dati[k]                                    # None = il campo manca
    p = repo / "onboarding" / "update_pending_update.json"
    p.write_text(json.dumps(dati, indent=2) + "\n")
    p.chmod(0o640)
    return p


def _args(p: Path):
    return SimpleNamespace(version=None, from_intent=str(p))


def test_un_intent_buono_si_consuma_e_il_target_e_quello_letto(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    p = _intent(repo)
    nonce = json.loads(p.read_text())["nonce"]
    st = {"history": []}
    assert v._update_target_richiesto(repo, _args(p), st) == LATEST
    assert not p.exists()                              # consume-before-act: il file è tolto
    assert nonce in st["intent_nonces"]
    assert nonce in json.loads((repo / "var" / "state.json").read_text())["intent_nonces"]


def test_lo_stesso_intent_non_passa_due_volte(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    p = _intent(repo)
    copia = p.read_text()
    st = {"history": []}
    assert v._update_target_richiesto(repo, _args(p), st) == LATEST
    p.write_text(copia)                                 # replay dello stesso file (stesso nonce)
    with pytest.raises(SystemExit):
        v._update_target_richiesto(repo, _args(p), st)
    assert not p.exists()                               # tolto anche il replay
    assert len(st["intent_nonces"]) == 1


@pytest.mark.parametrize("caso", ["json_rotto", "target_non_semver", "target_vecchio",
                                  "scaduto", "senza_nonce", "senza_latest_nota"])
def test_un_intent_malformato_o_non_ammesso_si_rifiuta_senza_toccare_lo_stato(tmp_path: Path, caso: str) -> None:
    repo = _repo(tmp_path, latest=None if caso == "senza_latest_nota" else LATEST)
    if caso == "json_rotto":
        p = repo / "onboarding" / "update_pending_update.json"
        p.write_text('{"target_version": "1.2.0", ')
    elif caso == "target_non_semver":
        p = _intent(repo, target_version="latest; rm -rf /")
    elif caso == "target_vecchio":
        p = _intent(repo, target_version="0.9.0")      # un downgrade dal pulsante: ≠ latest nota
    elif caso == "scaduto":
        p = _intent(repo, requested_at=time.time() - v.INTENT_TTL_S - 100)
    elif caso == "senza_nonce":
        p = _intent(repo, nonce=None)
    else:
        p = _intent(repo)
    st = {"history": [], "current": "1.1.0"}
    with pytest.raises(SystemExit):
        v._update_target_richiesto(repo, _args(p), st)
    assert not p.exists()                               # un intent rifiutato non resta lì a ripartire
    assert not (repo / "var" / "state.json").exists()   # lo stato su disco non è stato scritto
    assert st["history"] == [] and st["current"] == "1.1.0"
    # il pannello è avvisato: l'ultimo passo registrato è «intent» fallito
    progresso = json.loads((repo / "onboarding" / "update_progress.json").read_text())
    assert (progresso["step_name"], progresso["status"]) == ("intent", "failed")
    if caso in ("json_rotto", "target_non_semver", "scaduto", "senza_nonce"):
        assert "intent_nonces" not in st or st["intent_nonces"] == []   # rifiutato prima di registrare il nonce
