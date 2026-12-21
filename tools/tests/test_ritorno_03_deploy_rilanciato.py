"""Strada 3 — deploy.sh lanciato una seconda volta su una VPS già installata.

Mancava perché nessuna prova eseguiva i blocchi del re-deploy: test_deploy_password_tenuta.py
e le sorelle leggono il testo. Qui si ESTRAggono da deploy.sh e si eseguono, uno per uno, in tmp:
  ① il tar del repo con le sue `--exclude` e il `cp -a` (blocco «PREP2»);
  ② lo script di setup remoto (`REMOTE_SETUP`, il heredoc `RSETUP`), con segreti già presenti;
  ③ il ramo «recipient age già presente» del blocco della chiave age.
Si controllano i byte dei file di una «VPS installata» dopo il secondo giro: .env (le chiavi non
toccate), secrets/*.txt, onboarding/, var/, releases/, backups/, tools/age-recipients.txt restano
identici; i file del repo nuovo arrivano; il token Telegram si scrive solo se fornito.

FINTO, solo ai bordi: `ssh` (SSH e PIPE_IN eseguono in locale), `sudo` (toglie «-u utente»),
`chown` (registra), `install` (toglie -o/-g, che un utente normale non può dare ad altri). Nei
blocchi estratti si cambia il percorso /tmp/vps1777-xfer con uno in tmp e si toglie la riga di
sudoers-operatore.sh (scriverebbe in /etc/sudoers.d se la prova girasse da root).
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DEPLOY = (ROOT / "deploy.sh").read_text(encoding="utf-8")


def _salta_se_manca_qualcosa(*comandi: str) -> None:
    for c in comandi:
        if shutil.which(c) is None:
            pytest.skip(f"manca {c}")


def _blocco(pattern: str) -> str:
    m = re.search(pattern, DEPLOY, re.M | re.S)
    assert m, f"blocco non trovato in deploy.sh: {pattern[:50]}"
    return m.group(0)


def _bordi(cartella: Path) -> Path:
    cartella.mkdir()
    reg = cartella / "chiamate.log"
    for nome, corpo in {
        "sudo": '#!/bin/sh\n[ "$1" = "-u" ] && shift 2\nexec "$@"\n',
        "chown": f'#!/bin/sh\necho "chown $*" >> "{reg}"\nexit 0\n',
        "install": ('#!/bin/sh\nargs=""\nwhile [ $# -gt 0 ]; do\n'
                    '  case "$1" in -o|-g) shift 2 ;; *) args="$args $1"; shift ;; esac\ndone\n'
                    'exec /usr/bin/install $args\n'),
    }.items():
        (cartella / nome).write_text(corpo)
        (cartella / nome).chmod(0o755)
    return reg


def _vps_installata(remota: Path) -> dict[str, bytes]:
    """La VPS com'è dopo il primo install, con contenuto noto (tutto generato qui)."""
    f = {
        ".env": b"VPS1777_TAG=v0.0.1\nVALORE_VIVO_DEL_PANNELLO=scritto-dal-pannello\n",
        "secrets/gateway_secret.txt": b"gw-" + b"G" * 32 + b"\n",
        "secrets/oauth_signing_secret.txt": b"oa-" + b"O" * 32 + b"\n",
        "secrets/archive_desc_secret.txt": b"ar-" + b"R" * 32 + b"\n",
        "secrets/admin_password_bcrypt.txt": b"$2b$12$" + b"h" * 53 + b"\n",
        "secrets/telegram_bot_token.txt": ("123456789:" + "A" * 35).encode(),
        "secrets/telegram_webapp_secret.txt": b"w" * 64,
        "secrets/cloudflared_token.txt": b"cf-" + b"C" * 40,
        "onboarding/pending.json": b'{"in_attesa": true}\n',
        "var/state.json": b'{"current": "0.0.1"}\n',
        "releases/v0.0.1/bundle.txt": b"bundle vecchio\n",
        "backups/vps1777-2026-01-01-000000.tar.age": b"finto-ma-sacro\n",
        "tools/age-recipients.txt": b"age1" + b"q" * 58 + b"\n",
        "compose.yaml": b"VECCHIO compose\n",
    }
    for rel, dati in f.items():
        p = remota / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(dati)
    for rel in f:
        if rel.startswith("secrets/") or rel == ".env":
            (remota / rel).chmod(0o600)
    return f


def test_un_secondo_deploy_non_tocca_cio_che_la_vps_ha_gia(tmp_path: Path) -> None:
    _salta_se_manca_qualcosa("bash", "tar", "python3")
    user = subprocess.run(["id", "-un"], capture_output=True, text=True, check=True).stdout.strip()
    nuovo, remota, xfer = tmp_path / "nuovo", tmp_path / "remota", tmp_path / "xfer"
    xfer.mkdir()
    registro = _bordi(tmp_path / "bin")
    iniziale = _vps_installata(remota)

    # il repo nuovo (sul PC): file aggiornati, più roba LOCALE che non deve arrivare
    (nuovo / "tools").mkdir(parents=True)
    (nuovo / "compose.yaml").write_bytes(b"NUOVO compose\n")
    (nuovo / "tools" / "nuovo.sh").write_bytes(b"echo nuovo\n")
    (nuovo / ".env.example").write_bytes(b"VPS1777_TAG=\n")
    (nuovo / ".env").write_bytes(b"LOCALE_DEL_PC=1\n")
    (nuovo / "secrets").mkdir()
    (nuovo / "secrets" / "gateway_secret.txt").write_bytes(b"LOCALE\n")
    (nuovo / "secrets" / "LEGGIMI.md").write_bytes(b"questa arriva\n")
    for d, nome in (("onboarding", "pending.json"), ("var", "state.json"), ("backups", "x.tar.age")):
        (nuovo / d).mkdir()
        (nuovo / d / nome).write_bytes(b"LOCALE\n")
    (nuovo / "tools" / "age-recipients.txt").write_bytes(b"age1" + b"z" * 58 + b"\n")  # versionato: ARRIVA

    # ── ① il tar e il cp -a, i blocchi veri ──
    tar_blocco = _blocco(r"^tar --exclude='\.git'.*?PIPE_IN \"[^\"]*\"\n")
    prep2 = _blocco(r"(?<=<<'PREP2'\n).*?(?=^PREP2\n)")
    prep2 = "\n".join(r for r in prep2.splitlines() if "sudoers-operatore.sh" not in r)
    tar_blocco = tar_blocco.replace("/tmp/vps1777-xfer", str(xfer))
    prep2 = prep2.replace("/tmp/vps1777-xfer", str(xfer))
    for t in (tar_blocco, prep2):
        assert "/tmp/vps1777-xfer" not in t
    env = {**os.environ, "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}"}
    r = subprocess.run(["bash", "-c", 'set -e\nPIPE_IN() { bash -c "$1"; }\n' + tar_blocco],
                       cwd=nuovo, env=env, capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    r = subprocess.run(["bash", "-s"], input=prep2, env={**env, "OPERATOR_USER": user,
                       "REMOTE_DIR": str(remota)}, capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stdout + r.stderr

    # il repo nuovo è arrivato…
    assert (remota / "compose.yaml").read_bytes() == b"NUOVO compose\n"
    assert (remota / "tools" / "nuovo.sh").read_bytes() == b"echo nuovo\n"
    assert (remota / ".env.example").read_bytes() == b"VPS1777_TAG=\n"
    assert (remota / "secrets" / "LEGGIMI.md").read_bytes() == b"questa arriva\n"
    # …e il runtime della VPS no: ogni file è identico a prima (il compose è l'unico che cambia)
    for rel, dati in iniziale.items():
        if rel in ("compose.yaml", "tools/age-recipients.txt"):
            continue
        assert (remota / rel).read_bytes() == dati, f"{rel} è stato toccato dal re-deploy"
    assert f"-R {user}:{user} {remota}" in registro.read_text()

    # ── ② lo script di setup remoto, con segreti già presenti e senza token ──
    # (il recipient age è versionato nel tar: qui si ripristina com'era sulla VPS, come farebbe
    #  il ramo «già presente» del passo ③ che non lo sovrascrive; si prova subito sotto)
    setup = _blocco(r"^REMOTE_SETUP=\$\(cat <<RSETUP\n.*?^RSETUP\n\)\n")
    variabili = {"REMOTE_DIR": str(remota), "ADMIN_PWD_BCRYPT_B64": "", "ADMIN_PWD_PLAIN_B64": "",
                 "TG_TOKEN": "", "CF_TOKEN": "", "ADMIN_EMAIL": "admin@example.invalid",
                 "TG_OWNER_ID": "42", "PUBLIC_BASE": "https://vps.example.invalid", "INGRESS": "caddy",
                 "TS_HOSTNAME": "", "TS_AUTHKEY": "", "CADDY_DOMAIN": "vps.example.invalid",
                 "CADDY_EMAIL": "admin@example.invalid", "INSTALL_VERSION": "v0.0.2",
                 "VPS1777_IMAGE_BASE": "ghcr.example.invalid/x"}
    # TG_TOKEN e simili sono dentro un heredoc NON quotato: li espande la shell che lo legge
    def giro(**extra: str) -> subprocess.CompletedProcess:
        v = {**variabili, **extra}
        testa = "".join(f"{k}='{val}'\n" for k, val in v.items())
        return subprocess.run(["bash", "-c", testa + setup + 'printf "%s\\n" "$REMOTE_SETUP" | bash -s'],
                              env=env, capture_output=True, text=True, check=False)
    r = giro()
    assert r.returncode == 0, r.stdout + r.stderr
    for rel, dati in iniziale.items():
        if rel.startswith("secrets/") or rel in ("onboarding/pending.json", "var/state.json"):
            assert (remota / rel).read_bytes() == dati, f"{rel} cambiato dal setup remoto"
    env_dopo = (remota / ".env").read_text()
    assert "VALORE_VIVO_DEL_PANNELLO=scritto-dal-pannello" in env_dopo     # una chiave non toccata
    assert "VPS1777_TAG=v0.0.2" in env_dopo
    assert (remota / ".env").stat().st_mode & 0o777 == 0o600

    # con il token fornito, invece, si scrivono token e chiave derivata
    token = "987654321:" + "B" * 35
    r = giro(TG_TOKEN=token)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (remota / "secrets" / "telegram_bot_token.txt").read_text() == token
    atteso = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).hexdigest()
    assert (remota / "secrets" / "telegram_webapp_secret.txt").read_text() == atteso
    assert (remota / "secrets" / "gateway_secret.txt").read_bytes() == iniziale["secrets/gateway_secret.txt"]

    # ── ③ il recipient age già presente resta, anche se si fornisce AGE_RECIPIENT ──
    iniziale_age = iniziale["tools/age-recipients.txt"]
    (remota / "tools" / "age-recipients.txt").write_bytes(iniziale_age)
    blocco_age = _blocco(r'^case ",\$FEATURES," in \*,backup,\*\)\n.*?^  \*\) AGE_STATE="n/d \(backup non attivo\)";;\nesac\n')
    testa = (f"OPERATOR_USER='{user}'\nREMOTE_DIR='{remota}'\nFEATURES=backup\n"
             "AGE_RECIPIENT='age1" + "n" * 58 + "'\n"
             'SSH() { bash -c "$1"; }\nok() { :; }\nwarn() { :; }\n')
    r = subprocess.run(["bash", "-c", testa + blocco_age + 'echo "STATO=$AGE_STATE"'],
                       env=env, capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (remota / "tools" / "age-recipients.txt").read_bytes() == iniziale_age
    # controprova: senza recipient sulla VPS, quello fornito viene scritto
    (remota / "tools" / "age-recipients.txt").write_bytes(b"")
    r = subprocess.run(["bash", "-c", testa + blocco_age], env=env, capture_output=True, text=True,
                       check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (remota / "tools" / "age-recipients.txt").read_text().strip() == "age1" + "n" * 58
