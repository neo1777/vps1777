"""Strada 6 — `backup.sh --senza-archivio` da riga di comando (backup.sh:60, 77, 205-209, 244-249, 538).

Prima: test_cmd_update_percorsi.py:725-728 («il backup è quello della release senza archivio») vede
solo la STRINGA `--senza-archivio` che un `run` finto registra: nessuno guardava che backup.sh,
lanciato con quell'opzione in un giorno in cui l'archivio sarebbe DOVUTO (nessun archivio
precedente: `archivio_dovuto` risponde sì, backup.sh:197-198), non scrivesse niente in
`backups/archivio/`.

Qui `tools/backup.sh` è quello vero (copia in tmp, age e tar veri), nel contesto container
(`BACKUP_VOLUMES_DIR`, come test_ritorno_01 e test_ritorno_08): i volumi sono cartelle. Due repo
identici: con `--senza-archivio` niente archivio; senza opzione (auto) l'archivio nasce e contiene
il volume `archive-data`; il core non lo contiene mai.
FINTO: solo `docker` (comando che non fa niente: nel contesto container non serve, ma `manifest`
lo nomina), e la chiave age è generata dalla prova.
"""
from __future__ import annotations

import gzip
import io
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


def _decifra(archivio: Path, chiave: Path) -> bytes:
    cifrato = subprocess.run(["age", "-d", "-i", str(chiave), str(archivio)], capture_output=True, check=True).stdout
    if cifrato[:4] == bytes.fromhex("28b52ffd"):
        return subprocess.run(["zstd", "-dc"], input=cifrato, capture_output=True, check=True).stdout
    if cifrato[:2] == b"\x1f\x8b":
        return gzip.decompress(cifrato)
    return cifrato


def _volumi_nel_tar(tar_esterno: bytes) -> set[str]:
    with tarfile.open(fileobj=io.BytesIO(tar_esterno)) as t:
        return {m.name.lstrip("./") for m in t.getmembers() if m.name.lstrip("./").startswith("volumes/")
                and m.name.endswith(".tar")}


def _banco(tmp_path: Path, nome: str):
    base = tmp_path / nome
    repo = base / "repo"
    (repo / "tools").mkdir(parents=True)
    shutil.copy(ROOT / "tools" / "backup.sh", repo / "tools" / "backup.sh")
    chiave = base / "chiave.txt"
    subprocess.run(["age-keygen", "-o", str(chiave)], check=True, capture_output=True)
    pub = next(r.split(": ", 1)[1].strip() for r in chiave.read_text().splitlines() if "public key" in r)
    (repo / "tools" / "age-recipients.txt").write_text(pub + "\n")
    volumi = base / "volumi"
    (volumi / "gateway-data").mkdir(parents=True)
    (volumi / "gateway-data" / "utenti.txt").write_text("utenti di prova\n")
    (volumi / "archive-data").mkdir()
    (volumi / "archive-data" / "nota.txt").write_text("archivio di prova\n")
    bin_ = base / "bin"
    bin_.mkdir()
    (bin_ / "docker").write_text("#!/bin/sh\nexit 0\n")
    (bin_ / "docker").chmod(0o755)
    home = base / "home"
    home.mkdir()
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "HOME": str(home),
           "BACKUP_VOLUMES_DIR": str(volumi), "TMPDIR": str(volumi.parent)}
    for k in ("COMPOSE_PROJECT_NAME", "VOLUMI_ARCHIVIO", "BACKUP_DIR", "ARCHIVIO_OGNI_GIORNI"):
        env.pop(k, None)
    return repo, chiave, env


def _lancia(repo: Path, env: dict, *opzioni: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(repo / "tools" / "backup.sh"), *opzioni], capture_output=True,
                          text=True, env=env, check=False)


def test_senza_archivio_non_scrive_niente_in_backups_archivio(tmp_path: Path) -> None:
    _salta_se_manca_qualcosa("age", "age-keygen", "tar", "bash")
    repo, chiave, env = _banco(tmp_path, "con-opzione")
    assert not (repo / "backups" / "archivio").exists()          # nessun archivio precedente: sarebbe DOVUTO
    r = _lancia(repo, env, "--senza-archivio")
    assert r.returncode == 0, r.stdout + r.stderr

    core = sorted((repo / "backups").glob("vps1777-*.tar.age"))
    assert len(core) == 1
    assert "volumes/vps1777_gateway-data.tar" in _volumi_nel_tar(_decifra(core[0], chiave))
    archivio = repo / "backups" / "archivio"
    assert not archivio.exists() or list(archivio.iterdir()) == []
    assert "volumes/vps1777_archive-data.tar" not in _volumi_nel_tar(_decifra(core[0], chiave))


def test_senza_l_opzione_lo_stesso_giorno_l_archivio_si_scrive(tmp_path: Path) -> None:
    """Il controllo di segno opposto: lo stesso banco, senza opzione, produce l'archivio."""
    _salta_se_manca_qualcosa("age", "age-keygen", "tar", "bash")
    repo, chiave, env = _banco(tmp_path, "senza-opzione")
    r = _lancia(repo, env)
    assert r.returncode == 0, r.stdout + r.stderr

    archivi = sorted((repo / "backups" / "archivio").glob("vps1777-archivio-*.tar.age"))
    assert len(archivi) == 1
    assert _volumi_nel_tar(_decifra(archivi[0], chiave)) == {"volumes/vps1777_archive-data.tar"}
    core = next((repo / "backups").glob("vps1777-*.tar.age"))
    assert "volumes/vps1777_archive-data.tar" not in _volumi_nel_tar(_decifra(core, chiave))
