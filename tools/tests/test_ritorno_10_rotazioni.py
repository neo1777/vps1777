"""Strada 10 — rotate-secret.sh: gateway_secret, oauth_signing_secret, admin_password.

Mancava perché dello script è provato soltanto il ramo telegram_bot_token
(test_webapp_secret_riallineata.py). Per ogni rotazione si guarda il DATO: il valore nuovo è
diverso dal vecchio, il file è a 600 e non restano temporanei, il valore non compare mai
nell'output, e il `docker compose restart` registrato nomina i servizi giusti. Per
admin_password l'hash si verifica con bcrypt (python3, lo stesso che usa lo script).

Si esegue rotate-secret.sh vero (copia in tmp; permessi-servizi.sh non è copiato, lo script lo
lancia solo se c'è). FINTO, solo `docker` (nel PATH, registra gli argomenti). Senza terminale lo
script consegna gateway_secret e password generata in un file sotto XDG_CONFIG_HOME (qui in tmp):
da lì la prova legge il valore da confrontare. La conferma «Procedo?» arriva da stdin («s»).
admin_password legge la password scelta SOLO da un terminale: la seconda prova lo simula con una
pty. Si salta se python3 non ha bcrypt: lo script farebbe `pip install`, e la prova non lo lancia.
"""
from __future__ import annotations

import os
import pty
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _salta_se_manca_qualcosa(*comandi: str, bcrypt: bool = False) -> None:
    for c in comandi:
        if shutil.which(c) is None:
            pytest.skip(f"manca {c}")
    if bcrypt and subprocess.run(["python3", "-c", "import bcrypt"], capture_output=True).returncode != 0:
        pytest.skip("bcrypt assente per python3: rotate-secret.sh admin_password lancerebbe pip")


class Banco:
    def __init__(self, tmp_path: Path) -> None:
        self.repo = tmp_path / "repo"
        (self.repo / "tools").mkdir(parents=True)
        (self.repo / "secrets").mkdir()
        shutil.copy(ROOT / "tools" / "rotate-secret.sh", self.repo / "tools" / "rotate-secret.sh")
        (self.repo / ".env").write_text("PUBLIC_BASE=https://vps.example.invalid\n")
        self.vecchi = {
            "gateway_secret": "vecchio-gw-" + "g" * 30, "oauth_signing_secret": "vecchio-oa-" + "o" * 50,
            "admin_password_bcrypt": "$2b$12$" + "v" * 53}
        for n, val in self.vecchi.items():
            (self.repo / "secrets" / f"{n}.txt").write_text(val)
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        self.log = tmp_path / "docker.log"
        (self.bin / "docker").write_text(
            f"#!/bin/sh\nfor a in \"$@\"; do printf '%s\\t' \"$a\" >> '{self.log}'; done; printf '\\n' >> '{self.log}'\nexit 0\n")
        (self.bin / "docker").chmod(0o755)
        self.xdg = tmp_path / "xdg"
        self.env = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "HOME": str(tmp_path / "home"),
                    "XDG_CONFIG_HOME": str(self.xdg)}

    def ruota(self, quale: str, stdin: str) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(self.repo / "tools" / "rotate-secret.sh"), quale], input=stdin,
                              capture_output=True, text=True, env=self.env, check=False, timeout=120)

    def chiamate(self) -> list[list[str]]:
        if not self.log.exists():
            return []
        return [r.rstrip("\t").split("\t") for r in self.log.read_text().splitlines()]

    def segreto(self, nome: str) -> str:
        return (self.repo / "secrets" / f"{nome}.txt").read_text()

    def controlla_file(self, nome: str) -> None:
        f = self.repo / "secrets" / f"{nome}.txt"
        assert f.stat().st_mode & 0o777 == 0o600, oct(f.stat().st_mode)
        assert sorted(p.name for p in (self.repo / "secrets").iterdir()) == sorted(
            f"{n}.txt" for n in self.vecchi), "è rimasto un file temporaneo in secrets/"

    def consegnato(self, prefisso: str) -> str:
        files = list((self.xdg / "vps1777").glob(f"{prefisso}-*.txt"))
        assert len(files) == 1, files
        return files[0].read_text()


@pytest.mark.parametrize("quale,restart,lungo", [
    ("gateway_secret", ["gateway", "nb1777-mcp", "nb1777-bot"], 24),
    ("oauth_signing_secret", ["gateway"], 48),
])
def test_rotazione_di_un_segreto_casuale(tmp_path: Path, quale: str, restart: list[str], lungo: int) -> None:
    _salta_se_manca_qualcosa("bash", "python3")
    b = Banco(tmp_path)
    r = b.ruota(quale, "s\n")
    assert r.returncode == 0, r.stdout + r.stderr
    nuovo = b.segreto(quale)
    assert nuovo and nuovo != b.vecchi[quale]
    assert len(nuovo) >= lungo, "token_urlsafe(n) dà almeno n caratteri"
    b.controlla_file(quale)
    assert nuovo not in r.stdout + r.stderr, "il valore nuovo è finito nell'output"
    assert b.vecchi[quale] not in r.stdout + r.stderr
    assert b.chiamate() == [["compose", "restart", *restart]], b.chiamate()
    # gli altri segreti non si toccano
    for n, val in b.vecchi.items():
        if n != quale:
            assert b.segreto(n) == val
    if quale == "gateway_secret":
        # senza terminale il valore va in un file 600 e da lì si può leggere: è quello vero
        assert nuovo in b.consegnato("gateway-secret")


def test_se_si_risponde_no_non_si_tocca_niente(tmp_path: Path) -> None:
    _salta_se_manca_qualcosa("bash", "python3")
    b = Banco(tmp_path)
    r = b.ruota("gateway_secret", "n\n")
    assert r.returncode != 0
    assert b.segreto("gateway_secret") == b.vecchi["gateway_secret"] and b.chiamate() == []


def _verifica_bcrypt(hash_: str, pw: str) -> bool:
    return subprocess.run(
        ["python3", "-c", "import bcrypt,os,sys; sys.exit(0 if bcrypt.checkpw(os.environ['PW'].encode(), "
         "os.environ['H'].encode()) else 1)"],
        env={**os.environ, "PW": pw, "H": hash_.strip()}, capture_output=True).returncode == 0


def test_admin_password_generata_hash_valido_e_password_mai_stampata(tmp_path: Path) -> None:
    _salta_se_manca_qualcosa("bash", "python3", bcrypt=True)
    b = Banco(tmp_path)
    r = b.ruota("admin_password", "")          # stdin non è un terminale: la password si genera
    assert r.returncode == 0, r.stdout + r.stderr
    nuovo_hash = b.segreto("admin_password_bcrypt")
    assert nuovo_hash != b.vecchi["admin_password_bcrypt"] and nuovo_hash.strip().startswith("$2")
    b.controlla_file("admin_password_bcrypt")
    pw = b.consegnato("admin-password").strip()
    assert len(pw) == 24 and pw not in r.stdout + r.stderr
    assert _verifica_bcrypt(nuovo_hash, pw), "l'hash salvato non corrisponde alla password consegnata"
    assert not _verifica_bcrypt(nuovo_hash, pw + "x")
    assert b.chiamate() == [["compose", "restart", "gateway"]]


def test_admin_password_scelta_da_un_terminale_diventa_l_hash(tmp_path: Path) -> None:
    """La password scelta si legge solo se stdin è un terminale: qui una pty (stdlib)."""
    _salta_se_manca_qualcosa("bash", "python3", bcrypt=True)
    b = Banco(tmp_path)
    scelta = "Zx" + "9q" * 6 + "Lm4Tw"            # ≥16 caratteri, 3 classi, nessun pattern comune
    master, slave = pty.openpty()
    try:
        os.write(master, (scelta + "\n").encode())
        r = subprocess.run(["bash", str(b.repo / "tools" / "rotate-secret.sh"), "admin_password"],
                           stdin=slave, capture_output=True, text=True, env=b.env, check=False, timeout=120)
    finally:
        os.close(master)
        os.close(slave)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _verifica_bcrypt(b.segreto("admin_password_bcrypt"), scelta)
    assert scelta not in r.stdout + r.stderr
    assert not (b.xdg / "vps1777").exists(), "la password scelta non va consegnata in un file"
    b.controlla_file("admin_password_bcrypt")
    assert b.chiamate() == [["compose", "restart", "gateway"]]
