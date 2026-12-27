"""Strada 1 — restore.sh riporta .env, compose, ingress/ e secrets/ dal backup vero.

Mancava perché il ciclo di test-ciclo-backup-restore.sh gira senza .env e senza segreti: il
ramo «Ripristino config» / «Ripristino secrets» di restore.sh girava a vuoto. Qui backup.sh e
restore.sh veri (copiati in tmp, con age e tar veri) lavorano su un repo con file di contenuto
noto; si altera tutto, si ripristina, si rilegge byte per byte e si guardano i permessi.

FINTO, solo ai bordi: `docker` (comando nel PATH che registra gli argomenti, risponde vuoto a
`compose ps -q` e 0 al resto). backup.sh gira nel «contesto container» (BACKUP_VOLUMES_DIR),
quindi per il dump usa tar diretto. NON copiato: permessi-servizi.sh, che restore.sh lancia
solo se esiste accanto a sé e che porterebbe i segreti a 640 con un gruppo di servizio.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _salta_se_manca_qualcosa(*comandi: str) -> None:
    for c in comandi:
        if shutil.which(c) is None:
            pytest.skip(f"manca {c}")


def _docker_finto(cartella: Path) -> Path:
    cartella.mkdir()
    log = cartella / "docker.log"
    d = cartella / "docker"
    d.write_text(
        "#!/bin/sh\n"
        f"for a in \"$@\"; do printf '%s\\t' \"$a\" >> '{log}'; done; printf '\\n' >> '{log}'\n"
        "exit 0\n")
    d.chmod(0o755)
    return log


def _chiamate(log: Path) -> list[list[str]]:
    if not log.exists():
        return []
    return [r.rstrip("\t").split("\t") for r in log.read_text().splitlines()]


def test_il_restore_riporta_env_compose_ingress_e_secrets_identici(tmp_path: Path) -> None:
    _salta_se_manca_qualcosa("age", "age-keygen", "tar", "bash")
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    for nome in ("backup.sh", "restore.sh"):
        shutil.copy(ROOT / "tools" / nome, repo / "tools" / nome)

    # dati noti: tutti generati qui
    contenuti = {
        ".env": b"VPS1777_TAG=v0.0.1\nINGRESS_PROFILE=ingress.caddy\nDOMINIO=prova.example.invalid\n",
        "compose.yaml": b"name: vps1777\nservices: {}\n",
        "compose.ingress.caddy.yaml": b"services: {caddy: {image: prova}}\n",
        "ingress/Caddyfile": b"prova.example.invalid {\n  respond \"ok\"\n}\n",
        "secrets/gateway_secret.txt": b"gw-" + b"G" * 40 + b"\n",
        "secrets/telegram_bot_token.txt": ("123456789:" + "A" * 35 + "\n").encode(),
    }
    for rel, dati in contenuti.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(dati)
    for rel in contenuti:
        if rel.startswith("secrets/"):
            (repo / rel).chmod(0o644)      # il 600 deve metterlo il restore, non essere già lì

    # un volume nel «contesto container»
    volumi = tmp_path / "volumi"
    (volumi / "gateway-data").mkdir(parents=True)
    (volumi / "gateway-data" / "utenti.txt").write_text("riga di prova\n")

    # chiave age di prova, usata e buttata
    chiave = tmp_path / "chiave.txt"
    subprocess.run(["age-keygen", "-o", str(chiave)], check=True, capture_output=True)
    pubblica = next(r.split(": ", 1)[1].strip() for r in chiave.read_text().splitlines()
                    if "public key" in r)
    (repo / "tools" / "age-recipients.txt").write_text(pubblica + "\n")

    log = _docker_finto(tmp_path / "bin")
    home = tmp_path / "home"
    home.mkdir()
    env = {**os.environ, "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "HOME": str(home),
           "XDG_CONFIG_HOME": str(home / ".config")}
    env.pop("AGE_KEY", None)

    b = subprocess.run(["bash", str(repo / "tools" / "backup.sh")], capture_output=True, text=True,
                       env={**env, "BACKUP_VOLUMES_DIR": str(volumi), "TMPDIR": str(volumi.parent)}, check=False)
    assert b.returncode == 0, b.stdout + b.stderr
    archivi = sorted((repo / "backups").glob("vps1777-*.tar.age"))
    assert len(archivi) == 1, archivi

    # si rovina tutto ciò che il restore deve riportare
    (repo / ".env").write_bytes(b"ROVINATO\n")
    (repo / "compose.yaml").unlink()
    (repo / "compose.ingress.caddy.yaml").write_bytes(b"ROVINATO\n")
    shutil.rmtree(repo / "ingress")
    (repo / "secrets" / "gateway_secret.txt").write_bytes(b"ROVINATO\n")
    (repo / "secrets" / "telegram_bot_token.txt").unlink()

    r = subprocess.run(["bash", str(repo / "tools" / "restore.sh"), "--yes", str(archivi[0])],
                       capture_output=True, text=True, env={**env, "AGE_KEY": str(chiave)},
                       check=False)
    assert r.returncode == 0, r.stdout + r.stderr

    # il DATO: byte identici, e modo 600 sui segreti
    for rel, atteso in contenuti.items():
        assert (repo / rel).read_bytes() == atteso, f"{rel} non è tornato identico"
    for rel in contenuti:
        if rel.startswith("secrets/"):
            modo = (repo / rel).stat().st_mode & 0o777
            assert modo == 0o600, f"{rel}: modo {oct(modo)}, atteso 0o600"

    # e il volume è stato davvero rimesso con un docker run (il bordo finto lo ha registrato)
    run_vol = [c for c in _chiamate(log) if c[:2] == ["run", "--rm"] and "vps1777_gateway-data:/dst" in c]
    assert len(run_vol) == 1, _chiamate(log)
