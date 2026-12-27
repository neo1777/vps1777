"""Strada 6 — restore.sh con --volumes-only che ESCLUDE, e una cartella di snapshot senza --volumes-only.

Mancava perché nel ciclo di test-ciclo-backup-restore.sh i tar presenti sono sempre tutti
nell'elenco: il ramo «(saltato)» di `_want_volume` (restore.sh:341-359) non veniva mai percorso.
Così pure l'ingresso «cartella di snapshot SENZA --volumes-only» (restore.sh:207 e :262), che è
quello del ritorno automatico dopo un update.

Si esegue restore.sh vero (copia in tmp) su un backup fatto da backup.sh vero (age e tar veri, tre
volumi nel «contesto container») e su una cartella di snapshot fatta a mano. FINTO, solo `docker`
(nel PATH, registra gli argomenti, `compose ps -q` vuoto, il resto exit 0). permessi-servizi.sh non
è copiato accanto a restore.sh (lo lancia solo se c'è).
"""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _salta_se_manca_qualcosa(*comandi: str) -> None:
    for c in comandi:
        if shutil.which(c) is None:
            pytest.skip(f"manca {c}")


def _chiamate(log: Path) -> list[list[str]]:
    if not log.exists():
        return []
    return [r.rstrip("\t").split("\t") for r in log.read_text().splitlines()]


def _volumi_scritti(log: Path) -> list[str]:
    """I nomi dei volumi su cui è partito un `docker run` di ripristino (il `-v nome:/dst`)."""
    return sorted(x[:-len(":/dst")] for c in _chiamate(log) if c[:2] == ["run", "--rm"]
                  for x in c if x.endswith(":/dst"))


class Banco:
    def __init__(self, tmp_path: Path) -> None:
        self.repo = tmp_path / "repo"
        (self.repo / "tools").mkdir(parents=True)
        for n in ("backup.sh", "restore.sh"):
            shutil.copy(ROOT / "tools" / n, self.repo / "tools" / n)
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        self.log = tmp_path / "docker.log"
        (self.bin / "docker").write_text(
            "#!/bin/sh\n"
            f"for a in \"$@\"; do printf '%s\\t' \"$a\" >> '{self.log}'; done; printf '\\n' >> '{self.log}'\n"
            "exit 0\n")
        (self.bin / "docker").chmod(0o755)
        home = tmp_path / "home"
        home.mkdir()
        self.env = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "HOME": str(home),
                    "XDG_CONFIG_HOME": str(home / ".config")}
        self.env.pop("AGE_KEY", None)
        self.tmp = tmp_path

    def restore(self, *args: str, chiave: Path | None = None) -> subprocess.CompletedProcess:
        env = {**self.env, **({"AGE_KEY": str(chiave)} if chiave else {})}
        return subprocess.run(["bash", str(self.repo / "tools" / "restore.sh"), "--yes", *args],
                              capture_output=True, text=True, env=env, check=False)


def test_volumes_only_ripristina_solo_il_nominato_e_non_tocca_env_e_secrets(tmp_path: Path) -> None:
    _salta_se_manca_qualcosa("age", "age-keygen", "tar", "bash")
    b = Banco(tmp_path)
    (b.repo / ".env").write_bytes(b"VPS1777_TAG=v0.0.1\n")
    (b.repo / "secrets").mkdir()
    (b.repo / "secrets" / "gateway_secret.txt").write_bytes(b"gw-" + b"G" * 40 + b"\n")
    volumi = tmp_path / "volumi"
    for nome in ("alfa", "beta", "gamma"):
        (volumi / nome).mkdir(parents=True)
        (volumi / nome / "dato.txt").write_text(f"dato di {nome}\n")
    chiave = tmp_path / "chiave.txt"
    subprocess.run(["age-keygen", "-o", str(chiave)], check=True, capture_output=True)
    pubblica = next(r.split(": ", 1)[1].strip() for r in chiave.read_text().splitlines() if "public key" in r)
    (b.repo / "tools" / "age-recipients.txt").write_text(pubblica + "\n")
    r = subprocess.run(["bash", str(b.repo / "tools" / "backup.sh")], capture_output=True, text=True,
                       env={**b.env, "BACKUP_VOLUMES_DIR": str(volumi), "TMPDIR": str(volumi.parent)}, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    archivio = next((b.repo / "backups").glob("vps1777-*.tar.age"))

    # dopo il backup .env e secrets cambiano: un restore parziale NON deve riportarli indietro
    (b.repo / ".env").write_bytes(b"CAMBIATO-DOPO\n")
    (b.repo / "secrets" / "gateway_secret.txt").write_bytes(b"CAMBIATO-DOPO\n")

    r = b.restore("--volumes-only", "beta", str(archivio), chiave=chiave)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _volumi_scritti(b.log) == ["vps1777_beta"], _chiamate(b.log)
    assert [c for c in _chiamate(b.log) if c[:2] == ["volume", "create"]] == [["volume", "create", "vps1777_beta"]]
    assert (b.repo / ".env").read_bytes() == b"CAMBIATO-DOPO\n"
    assert (b.repo / "secrets" / "gateway_secret.txt").read_bytes() == b"CAMBIATO-DOPO\n"

    # col nome completo e con due volumi: ne partono esattamente due
    b.log.unlink()
    r = b.restore("--volumes-only", "vps1777_alfa,gamma", str(archivio), chiave=chiave)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _volumi_scritti(b.log) == ["vps1777_alfa", "vps1777_gamma"]

    # un elenco che non combacia con nessun tar è un errore, e nessun volume viene toccato
    b.log.unlink()
    r = b.restore("--volumes-only", "non-esiste", str(archivio), chiave=chiave)
    assert r.returncode != 0
    assert _volumi_scritti(b.log) == []


def test_cartella_di_snapshot_senza_volumes_only_ripristina_i_tar_e_prepara_le_cartelle(tmp_path: Path) -> None:
    _salta_se_manca_qualcosa("tar", "bash")
    b = Banco(tmp_path)
    (b.repo / ".env").write_bytes(b"VPS1777_TAG=v0.0.1\n")
    (b.repo / "secrets").mkdir()
    (b.repo / "secrets" / "gateway_secret.txt").write_bytes(b"gw-" + b"G" * 40 + b"\n")
    snap = b.repo / "var" / "snapshot" / "pre-update" / "1.1.0-20260101-000000"
    snap.mkdir(parents=True)
    for nome in ("gateway-data", "archive-data"):
        with tarfile.open(snap / f"{nome}.tar", "w") as t:
            dati = f"dato di {nome}\n".encode()
            i = tarfile.TarInfo("dato.txt")
            i.size = len(dati)
            t.addfile(i, io.BytesIO(dati))
    (snap / "meta.json").write_text(json.dumps({"from_version": "1.0.0", "to_version": "1.1.0"}))

    r = b.restore(str(snap))          # niente --volumes-only, niente age: è una cartella
    assert r.returncode == 0, r.stdout + r.stderr
    assert _volumi_scritti(b.log) == ["vps1777_archive-data", "vps1777_gateway-data"]
    # connettori e revoche tornano a quel giorno: lo si dice, e solo se quel volume è fra i ripristinati
    assert "un connettore tolto DOPO è di nuovo valido" in r.stdout
    solo = b.restore("--volumes-only", "archive-data", str(snap))
    assert solo.returncode == 0 and "connettore tolto" not in solo.stdout
    for c in _chiamate(b.log):
        if c[:2] == ["run", "--rm"]:
            # il tar montato è quello dello snapshot, letto dov'è
            assert any(x.startswith(f"{snap}/") and x.endswith(".tar:/src.tar:ro") for x in c), c
    # senza --volumes-only il ramo config/secrets gira: un backup senza config/ non cancella né
    # riscrive quello che c'è…
    assert (b.repo / ".env").read_bytes() == b"VPS1777_TAG=v0.0.1\n"
    assert (b.repo / "secrets" / "gateway_secret.txt").read_bytes() == b"gw-" + b"G" * 40 + b"\n"
    # …e le cartelle di lavoro ci sono, a 700 (releases senza chmod)
    for d in ("onboarding", "var", "backups", "secrets"):
        assert (b.repo / d).is_dir() and (b.repo / d).stat().st_mode & 0o777 == 0o700, d
    assert (b.repo / "releases").is_dir()
