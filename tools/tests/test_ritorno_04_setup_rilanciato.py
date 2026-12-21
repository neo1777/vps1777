"""Strada 4 — setup.sh rilanciato: (a) non tocca .env e secrets/, (b) il token del tunnel si aggiunge dopo.

Mancava perché test_setup_sh_ingresso.py fa un secondo giro ma non rilegge i file: guarda solo
che un messaggio non compaia. Qui si fa il primo giro, si fotografano i BYTE di `.env` e di ogni
`secrets/*`, si rilancia, e si confronta.
(b) setup.sh promette «rilancia ./setup.sh: lo richiede, il resto resta com'è» (setup.sh:464).
Letto il codice: `INGRESSO_SCELTO` NON viene dalla scelta fatta alle domande ma dal `.env`
(setup.sh:451, `sed -n 's/^INGRESS_PROFILE=//p' .env`), quindi a un re-run con `.env` già presente
è impostato. La prova controlla la promessa sul file: dopo il secondo giro il token c'è, a 600.

Si esegue setup.sh vero su una copia di setup.sh e .env.example in tmp. FINTO: niente — gli unici
bordi sono le variabili SETUP_* (le risposte) e `SETUP_YES=n`, che risponde no a «Procedo ora?»
(niente container). Si salta se mancano docker, compose v2 o bcrypt (setup.sh li esige in testa:
mai pip da qui).
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PWD_DI_PROVA = "Qz7mKp2wLr9xTv4B"
CF_SEGNALINO = "eyJ-SEGNALINO-cf-" + "4d2b8e"
TG_SEGNALINO = "123456789:" + "SegnalinoFinto-" * 2 + "x" * 8


def _salta_se_manca_qualcosa() -> None:
    if not shutil.which("docker"):
        pytest.skip("docker non installato — setup.sh esce ai prerequisiti")
    if subprocess.run(["docker", "compose", "version"], capture_output=True).returncode != 0:
        pytest.skip("docker compose v2 non disponibile")
    if subprocess.run(["python3", "-c", "import bcrypt"], capture_output=True).returncode != 0:
        pytest.skip("bcrypt assente per python3 — setup.sh lo esige in testa")


def _giro(banco: Path, **risposte: str) -> tuple[subprocess.CompletedProcess, str]:
    env = {**os.environ, "SETUP_YES": "n", "VPS1777_INSTALL_VERSION": "0.0.0-banco"}
    for k in [k for k in env if k.startswith("SETUP_") and k != "SETUP_YES"]:
        del env[k]
    env.update({f"SETUP_{k}": v for k, v in risposte.items()})
    res = subprocess.run(["bash", "setup.sh"], cwd=banco, env=env, stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, timeout=300)
    return res, res.stdout + res.stderr


def _banco(tmp_path: Path) -> Path:
    banco = tmp_path / "banco"
    banco.mkdir()
    shutil.copy2(REPO / "setup.sh", banco / "setup.sh")
    shutil.copy2(REPO / ".env.example", banco / ".env.example")
    return banco


def _foto(banco: Path) -> dict[str, bytes]:
    f = {".env": (banco / ".env").read_bytes()}
    for p in sorted((banco / "secrets").iterdir()):
        f[f"secrets/{p.name}"] = p.read_bytes()
    return f


def test_a_un_secondo_giro_env_e_secrets_sono_identici_byte_per_byte(tmp_path: Path) -> None:
    _salta_se_manca_qualcosa()
    banco = _banco(tmp_path)
    r1, out1 = _giro(banco, ADMIN_EMAIL="prova@example.invalid", TG_OWNER_ID="123456789",
                     ADMIN_PWD=PWD_DI_PROVA, INGRESS_NUM="2", CADDY_DOMAIN="vps.example.invalid",
                     TG_TOKEN=TG_SEGNALINO)
    assert r1.returncode == 0, out1[-2500:]
    prima = _foto(banco)
    assert {"secrets/gateway_secret.txt", "secrets/oauth_signing_secret.txt",
            "secrets/archive_desc_secret.txt", "secrets/admin_password_bcrypt.txt",
            "secrets/telegram_bot_token.txt", "secrets/telegram_webapp_secret.txt"} <= set(prima)
    assert all(prima[k] for k in prima), "al primo giro un file è rimasto vuoto"

    # secondo giro, SENZA nessuna risposta: nemmeno la password o il token (non devono servire)
    r2, out2 = _giro(banco)
    assert r2.returncode == 0, out2[-2500:]
    dopo = _foto(banco)
    assert set(dopo) == set(prima), (set(dopo) ^ set(prima))
    for nome, dati in prima.items():
        assert dopo[nome] == dati, f"{nome} è cambiato al secondo giro"
    assert stat.S_IMODE((banco / ".env").stat().st_mode) == 0o600


def test_b_rilanciare_setup_e_il_modo_di_aggiungere_il_token_del_tunnel(tmp_path: Path) -> None:
    _salta_se_manca_qualcosa()
    banco = _banco(tmp_path)
    r1, out1 = _giro(banco, ADMIN_EMAIL="prova@example.invalid", TG_OWNER_ID="123456789",
                     ADMIN_PWD=PWD_DI_PROVA, INGRESS_NUM="3", CF_HOSTNAME="mcp.example.invalid")
    assert r1.returncode == 0, out1[-2500:]
    tok = banco / "secrets" / "cloudflared_token.txt"
    assert tok.is_file() and tok.read_bytes() == b""          # vuoto, come promesso
    assert "INGRESS_PROFILE=ingress.cloudflared" in (banco / ".env").read_text()
    prima = _foto(banco)

    # secondo giro: .env c'è già, nessuna domanda sull'ingresso, solo il token del tunnel
    r2, out2 = _giro(banco, CF_TOKEN=CF_SEGNALINO)
    assert r2.returncode == 0, out2[-2500:]
    assert tok.read_bytes() == CF_SEGNALINO.encode(), "il token non è stato aggiunto al secondo giro"
    assert stat.S_IMODE(tok.stat().st_mode) == 0o600
    assert CF_SEGNALINO not in out2, "il token del tunnel è finito a schermo"
    # e il resto è com'era
    dopo = _foto(banco)
    for nome, dati in prima.items():
        if nome != "secrets/cloudflared_token.txt":
            assert dopo[nome] == dati, f"{nome} è cambiato aggiungendo il token"

    # terzo giro con un altro valore: un token già salvato non si richiede e non si tocca
    r3, out3 = _giro(banco, CF_TOKEN="ALTRO-" + CF_SEGNALINO)
    assert r3.returncode == 0, out3[-2500:]
    assert tok.read_bytes() == CF_SEGNALINO.encode()
