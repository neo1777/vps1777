"""Strada 7 — restore.sh lanciato da root: le cartelle di lavoro vanno al proprietario del repo.

Mancava perché le prove girano tutte da utente normale: con `id -u` uguale a 0 restore.sh fa
`chown` al proprietario della cartella del prodotto (restore.sh:273-283), così le cartelle non
nascono di root e il gateway (uid 1000) ci può scrivere. Quel ramo non lo percorreva nessuno.

Si esegue restore.sh vero (copia in tmp) su una cartella di snapshot. FINTI ai bordi, comandi nel
PATH: `id` (risponde 0 a `-u`, il resto lo passa all'`id` vero), `chown` (registra gli argomenti e
non cambia niente: la prova non gira davvero da root), `docker` (registra, `compose ps -q` vuoto).
Il proprietario atteso è quello vero della cartella del repo in tmp (l'utente che lancia la prova).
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
CARTELLE = ["onboarding", "var", "backups", "releases", "secrets"]     # nell'ordine di restore.sh:277


def _salta_se_manca_qualcosa(*comandi: str) -> None:
    for c in comandi:
        if shutil.which(c) is None:
            pytest.skip(f"manca {c}")


def _repo_con_snapshot(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    shutil.copy(ROOT / "tools" / "restore.sh", repo / "tools" / "restore.sh")
    snap = repo / "var" / "snapshot" / "pre-update" / "1.1.0-20260101-000000"
    snap.mkdir(parents=True)
    with tarfile.open(snap / "gateway-data.tar", "w") as t:
        dati = b"dato\n"
        i = tarfile.TarInfo("dato.txt")
        i.size = len(dati)
        t.addfile(i, io.BytesIO(dati))
    (snap / "meta.json").write_text(json.dumps({"from_version": "1.0.0", "to_version": "1.1.0"}))
    return repo, snap


def _bordi(cartella: Path, *, id_uno_zero: bool) -> tuple[Path, Path]:
    cartella.mkdir()
    chown_log, docker_log = cartella / "chown.log", cartella / "docker.log"
    scritti = {
        "chown": f"#!/bin/sh\necho \"$*\" >> '{chown_log}'\nexit 0\n",
        "docker": f"#!/bin/sh\necho \"$*\" >> '{docker_log}'\nexit 0\n",
    }
    if id_uno_zero:
        vero = shutil.which("id")
        scritti["id"] = f"#!/bin/sh\n[ \"$1\" = \"-u\" ] && {{ echo 0; exit 0; }}\nexec {vero} \"$@\"\n"
    for nome, corpo in scritti.items():
        (cartella / nome).write_text(corpo)
        (cartella / nome).chmod(0o755)
    return chown_log, docker_log


def _lancia(repo: Path, snap: Path, bin_: Path, tmp_path: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "HOME": str(tmp_path / "home")}
    return subprocess.run(["bash", str(repo / "tools" / "restore.sh"), "--yes", str(snap)],
                          capture_output=True, text=True, env=env, check=False)


def test_da_root_chown_riceve_il_proprietario_della_cartella_per_ogni_cartella_di_lavoro(tmp_path: Path) -> None:
    _salta_se_manca_qualcosa("bash", "tar", "stat")
    repo, snap = _repo_con_snapshot(tmp_path)
    chown_log, _ = _bordi(tmp_path / "bin", id_uno_zero=True)
    r = _lancia(repo, snap, tmp_path / "bin", tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    proprietario = str(repo.stat().st_uid)
    assert proprietario != "0", "la prova non può girare da root vero: il proprietario atteso sarebbe 0"
    righe = chown_log.read_text().splitlines()
    assert righe == [f"{proprietario} {d}" for d in CARTELLE], righe
    for d in CARTELLE:
        assert (repo / d).is_dir(), d


def test_da_utente_normale_chown_non_si_chiama(tmp_path: Path) -> None:
    """La controprova: senza il finto `id`, nessun chown (e le cartelle ci sono comunque)."""
    _salta_se_manca_qualcosa("bash", "tar", "stat")
    repo, snap = _repo_con_snapshot(tmp_path)
    if os.geteuid() == 0:
        pytest.skip("gira da root vero: questa controprova non ha senso")
    chown_log, _ = _bordi(tmp_path / "bin", id_uno_zero=False)
    r = _lancia(repo, snap, tmp_path / "bin", tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not chown_log.exists() or chown_log.read_text() == ""
    assert all((repo / d).is_dir() for d in CARTELLE)
