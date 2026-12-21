"""Strada 5 — l'installatore grafico rilanciato non rigenera i segreti né il recipient age.

Mancava perché le prove di installer/engine.py guardano i passi con una VPS simulata (come
test_installer_riavvio.py) e nessuna esegue lo script che `step_config` manda alla VPS. engine.py
promette in due punti di lasciare stare ciò che c'è: «gateway_secret e oauth_signing restano
stabili … non li rigeneriamo se già presenti» (step_config) e «recipient age già presente sulla
VPS (lascio com'è)» (step_age). Qui `Deployer.step_config` e `Deployer.step_age` veri girano due
volte; lo script che producono viene eseguito con bash in una cartella tmp; si rileggono i byte.

FINTO, ai bordi: la connessione SSH. `_stream` esegue lo script in locale con `bash -s` (come fa
la VPS, via stdin), `_sudo` lascia il comando com'è, `_run_capture` lo esegue in locale;
`REMOTE_DIR` punta a tmp. Si salta se manca bcrypt: step_config altrimenti manderebbe la
password in chiaro da hashare con python3 -c, e la prova non lancia mai pip.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
import types
from pathlib import Path

import pytest

_paramiko = sys.modules.setdefault("paramiko", types.ModuleType("paramiko"))
if not hasattr(_paramiko, "AuthenticationException"):
    _paramiko.AuthenticationException = type("AuthenticationException", (Exception,), {})
_spec = importlib.util.spec_from_file_location(
    "installer_engine_ritorno05", Path(__file__).resolve().parents[2] / "installer" / "engine.py")
eng = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(eng)

SEGRETI = ("admin_password_bcrypt", "gateway_secret", "oauth_signing_secret", "archive_desc_secret",
           "telegram_bot_token", "telegram_webapp_secret")


def _deployer(monkeypatch, remota: Path):
    d = eng.Deployer.__new__(eng.Deployer)
    d.result = {}
    monkeypatch.setattr(eng, "REMOTE_DIR", str(remota))

    def stream(cmd, label="", stdin_script=None, **k):
        r = subprocess.run(["bash", "-s"], input=stdin_script, capture_output=True, text=True,
                           check=False)
        assert r.returncode == 0, r.stdout + r.stderr
        yield from r.stdout.splitlines()

    def cattura(cmd):
        return subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, check=False).stdout

    d._stream, d._sudo_stdin, d._sudo, d._run_capture = stream, (lambda: "bash -s"), (lambda s: s), cattura
    return d


def _foto(remota: Path) -> dict[str, bytes]:
    f = {".env": (remota / ".env").read_bytes()}
    for nome in SEGRETI:
        f[nome] = (remota / "secrets" / f"{nome}.txt").read_bytes()
    return f


def test_il_secondo_giro_dell_installer_lascia_segreti_e_recipient(monkeypatch, tmp_path: Path) -> None:
    pytest.importorskip("bcrypt", reason="step_config senza bcrypt manderebbe il chiaro alla VPS")
    remota = tmp_path / "vps1777"
    (remota / "tools").mkdir(parents=True)
    (remota / ".env.example").write_text("VPS1777_TAG=\n")
    d = _deployer(monkeypatch, remota)
    token = "123456789:" + "A" * 35
    p = {"ingress_num": "2", "caddy_domain": "vps.example.invalid", "admin_email": "prova@example.invalid",
         "telegram_owner_id": "123456789", "telegram_bot_token": token, "_vps1777_version": "0.0.0-banco"}

    list(d.step_config(p))
    prima = _foto(remota)
    # la password consegnata alla fine è quella il cui hash sta sulla VPS
    bcrypt = pytest.importorskip("bcrypt")
    assert bcrypt.checkpw(d.result["ADMIN_PWD"].encode(), prima["admin_password_bcrypt"].strip())
    assert not d.result.get("ADMIN_PWD_TENUTA")
    assert all(prima.values()), "al primo giro un segreto è vuoto"
    assert (remota / "secrets" / "gateway_secret.txt").stat().st_mode & 0o777 == 0o600

    # secondo giro: il pannello, senza il token di Telegram (non deve svuotare quello installato)
    p2 = {**p, "telegram_bot_token": ""}
    d.result = {}
    righe = list(d.step_config(p2))
    # la password resta (nella foto qui sotto), e nessuno ne consegna una che non funziona
    assert d.result["ADMIN_PWD"] == "" and d.result["ADMIN_PWD_TENUTA"] is True
    assert any("resta quella" in r for r in righe) and not any("generata" in r for r in righe)
    dopo = _foto(remota)
    for nome, dati in prima.items():
        assert dopo[nome] == dati, f"{nome} è cambiato al secondo giro dell'installer"

    # il recipient age già sulla VPS resta, e la coppia del PC non viene nemmeno cercata
    recipient = ("age1" + "q" * 58 + "\n").encode()
    (remota / "tools" / "age-recipients.txt").write_bytes(recipient)
    monkeypatch.setattr(eng, "age_ensure_keypair_on_pc",
                        lambda: pytest.fail("step_age ha cercato una chiave con un recipient già presente"))
    list(d.step_age())
    assert (remota / "tools" / "age-recipients.txt").read_bytes() == recipient
