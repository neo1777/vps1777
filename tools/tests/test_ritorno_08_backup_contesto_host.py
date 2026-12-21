"""Strada 8 — backup.sh nel contesto HOST (BACKUP_VOLUMES_DIR vuoto): i volumi arrivano da docker.

Mancava perché questo ramo (backup.sh:255-343) gira vero solo nella CI a calendario e nessuno
legge l'esito; test_backup_volumi_degli_overlay.py ne esegue solo il blocco che costruisce
l'elenco. Qui backup.sh vero (copia in tmp, age e tar veri) fa tutto il giro: chiede a docker i
volumi dichiarati (`compose config --volumes`) e quelli per etichetta (`volume ls -q --filter
label=…`), li verifica (`volume inspect`) e li scarica con `docker run … tar cf /dst/<vol>.tar .`.
Poi si decifra il core con age e si legge DENTRO il tar del volume il file noto.

FINTO, solo `docker` (comando nel PATH che registra gli argomenti): risponde alle tre forme sopra
e, per `run … tar`, scrive DAVVERO un tar del contenuto di una cartella-volume nella cartella
montata come /dst. Si controlla che un volume dell'archivio finisca nel livello archivio e non nel
core, e che un elenco vuoto da `compose config --volumes` fermi il backup (fail-closed).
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

DOCKER_FINTO = r"""#!/bin/sh
for a in "$@"; do printf '%s\t' "$a" >> "$DOCKER_LOG"; done; printf '\n' >> "$DOCKER_LOG"
case "$1" in
  --version) echo "Docker version 0.0.0, build finto"; exit 0 ;;
  compose)
    if [ "$2" = config ] && [ "$3" = "--volumes" ]; then
      [ -n "$COMPOSE_VUOTO" ] || cat "$ELENCO_DICHIARATI"
      exit 0
    fi
    exit 0 ;;
  volume)
    case "$2" in
      ls) cat "$ELENCO_ETICHETTA"; exit 0 ;;
      inspect) [ -d "$VOLDATA/$3" ]; exit $? ;;
    esac
    exit 0 ;;
  run)
    shift; vol=""; dst=""
    while [ $# -gt 0 ]; do
      case "$1" in
        -v) shift
            case "$1" in
              *:/src:ro) vol="${1%:/src:ro}" ;;
              *:/dst) dst="${1%:/dst}" ;;
            esac ;;
      esac
      shift
    done
    tar -C "$VOLDATA/$vol" -cf "$dst/$vol.tar" .
    exit $? ;;
esac
exit 0
"""


def _salta_se_manca_qualcosa(*comandi: str) -> None:
    for c in comandi:
        if shutil.which(c) is None:
            pytest.skip(f"manca {c}")


def _chiamate(log: Path) -> list[list[str]]:
    return [r.rstrip("\t").split("\t") for r in log.read_text().splitlines()] if log.exists() else []


def _decifra(archivio: Path, chiave: Path) -> bytes:
    cifrato = subprocess.run(["age", "-d", "-i", str(chiave), str(archivio)], capture_output=True, check=True).stdout
    if cifrato[:4] == bytes.fromhex("28b52ffd"):
        return subprocess.run(["zstd", "-dc"], input=cifrato, capture_output=True, check=True).stdout
    if cifrato[:2] == b"\x1f\x8b":
        return gzip.decompress(cifrato)
    return cifrato


def _file_del_volume(tar_esterno: bytes, volume: str, file: str) -> bytes | None:
    """Legge `file` dentro `volumes/<volume>.tar` dentro il tar decifrato; None se il volume non c'è."""
    with tarfile.open(fileobj=io.BytesIO(tar_esterno)) as t:
        nomi = {m.name.lstrip("./"): m for m in t.getmembers()}
        m = nomi.get(f"volumes/{volume}.tar")
        if m is None:
            return None
        interno = t.extractfile(m).read()
    with tarfile.open(fileobj=io.BytesIO(interno)) as t2:
        return t2.extractfile(next(x for x in t2.getmembers() if x.name.lstrip("./") == file)).read()


def _banco(tmp_path: Path, *, compose_vuoto: bool = False):
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    shutil.copy(ROOT / "tools" / "backup.sh", repo / "tools" / "backup.sh")
    chiave = tmp_path / "chiave.txt"
    subprocess.run(["age-keygen", "-o", str(chiave)], check=True, capture_output=True)
    pub = next(r.split(": ", 1)[1].strip() for r in chiave.read_text().splitlines() if "public key" in r)
    (repo / "tools" / "age-recipients.txt").write_text(pub + "\n")

    voldata = tmp_path / "voldata"
    contenuti = {"vps1777_gateway-data": "utenti.txt", "vps1777_caddy-data": "cert.txt",
                 "vps1777_archive-data": "db.txt"}
    for vol, nome in contenuti.items():
        (voldata / vol).mkdir(parents=True)
        (voldata / vol / nome).write_text(f"contenuto noto di {vol}\n")
    # dichiarati nel compose: gateway, archivio e un volume mai creato; caddy-data solo per etichetta
    (tmp_path / "dichiarati.txt").write_text("gateway-data\narchive-data\nvolume-fantasma\n")
    (tmp_path / "etichetta.txt").write_text("vps1777_caddy-data\nvps1777_gateway-data\n")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "docker").write_text(DOCKER_FINTO)
    (bin_ / "docker").chmod(0o755)
    log = tmp_path / "docker.log"
    home = tmp_path / "home"
    home.mkdir()
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "HOME": str(home),
           "DOCKER_LOG": str(log), "VOLDATA": str(voldata),
           "ELENCO_DICHIARATI": str(tmp_path / "dichiarati.txt"),
           "ELENCO_ETICHETTA": str(tmp_path / "etichetta.txt"),
           "COMPOSE_VUOTO": "1" if compose_vuoto else ""}
    for k in ("BACKUP_VOLUMES_DIR", "COMPOSE_PROJECT_NAME", "VOLUMI_ARCHIVIO"):
        env.pop(k, None)
    return repo, chiave, log, env, contenuti


def test_il_backup_host_salva_i_volumi_dichiarati_e_quelli_per_etichetta(tmp_path: Path) -> None:
    _salta_se_manca_qualcosa("age", "age-keygen", "tar", "bash")
    repo, chiave, log, env, contenuti = _banco(tmp_path)
    r = subprocess.run(["bash", str(repo / "tools" / "backup.sh")], capture_output=True, text=True,
                       env=env, check=False)
    assert r.returncode == 0, r.stdout + r.stderr

    # le tre forme di domanda a docker, con gli argomenti esatti del codice
    chiamate = _chiamate(log)
    assert ["compose", "config", "--volumes"] in chiamate
    assert ["volume", "ls", "-q", "--filter", "label=com.docker.compose.project=vps1777"] in chiamate
    run_vol = {c[c.index("-v") + 1].split(":")[0] for c in chiamate if c[:2] == ["run", "--rm"]}
    assert run_vol == {"vps1777_gateway-data", "vps1777_caddy-data", "vps1777_archive-data"}, chiamate
    assert any(x.startswith("busybox:") for c in chiamate if c[:2] == ["run", "--rm"] for x in c)

    # il DATO: il core decifrato contiene i volumi core con il loro contenuto, non l'archivio
    core = _decifra(next((repo / "backups").glob("vps1777-*.tar.age")), chiave)
    assert _file_del_volume(core, "vps1777_gateway-data", "utenti.txt") == b"contenuto noto di vps1777_gateway-data\n"
    assert _file_del_volume(core, "vps1777_caddy-data", "cert.txt") == b"contenuto noto di vps1777_caddy-data\n"
    assert _file_del_volume(core, "vps1777_archive-data", "db.txt") is None
    assert _file_del_volume(core, "vps1777_volume-fantasma", "x") is None
    arch = _decifra(next((repo / "backups" / "archivio").glob("vps1777-archivio-*.tar.age")), chiave)
    assert _file_del_volume(arch, "vps1777_archive-data", "db.txt") == b"contenuto noto di vps1777_archive-data\n"


def test_se_compose_non_dice_i_volumi_il_backup_non_parte(tmp_path: Path) -> None:
    _salta_se_manca_qualcosa("age", "age-keygen", "tar", "bash")
    repo, _, log, env, _ = _banco(tmp_path, compose_vuoto=True)
    r = subprocess.run(["bash", str(repo / "tools" / "backup.sh")], capture_output=True, text=True,
                       env=env, check=False)
    assert r.returncode != 0
    assert not list((repo / "backups").glob("vps1777-*.tar.age"))
    assert not [c for c in _chiamate(log) if c[:2] == ["run", "--rm"]]
