"""Strada 1 — snapshot_create → snapshot_restore → tools/restore.sh: andata e ritorno.

Prima: `snapshot_create` si provava con un `run` finto che solleva (test_prova_a_fetta05.py), e lo
snapshot del ciclo bash era fatto a mano (test_ritorno_02:77-91, test_ritorno_06). Nessuna prova diceva
che ciò che `snapshot_create` SCRIVE (nomi dei tar, `meta.json`, elenco dei volumi: vps1777.py:1944-1961)
è ciò che `snapshot_restore` (:1983-1989) e `restore.sh` (:354-371) LEGGONO.

Qui sono veri: `snapshot_create`, `snapshot_latest`, `snapshot_restore`, `tools/restore.sh`.
FINTO, solo al bordo: `docker` nel PATH. Per `run --rm -v vol:/src:ro -v snap:/dst ... tar cf` scrive
DAVVERO un tar del contenuto della cartella-volume; per `run --rm -v vol:/dst -v x.tar:/src.tar:ro`
svuota la cartella-volume e ci estrae il tar. `compose down` / `compose ps` / `volume create` non
fanno niente (lo stack è «già fermo»). I «volumi» sono cartelle sotto tmp_path.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("vps1777_cli_sostituita01", ROOT / "tools" / "vps1777.py")
v = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v)

DOCKER_FINTO = r"""#!/bin/sh
for a in "$@"; do printf '%s\t' "$a" >> "$DOCKER_LOG"; done; printf '\n' >> "$DOCKER_LOG"
if [ "$1" = run ]; then
  dst=""; srcvol=""; tarf=""; cmd=""
  while [ $# -gt 0 ]; do
    case "$1" in
      -v) shift
          case "$1" in
            *:/dst) dst="${1%:/dst}" ;;
            *:/src:ro) srcvol="${1%:/src:ro}" ;;
            *:/src.tar:ro) tarf="${1%:/src.tar:ro}" ;;
          esac ;;
      -c) shift; cmd="$1" ;;
    esac
    shift
  done
  if [ -n "$dst" ] && [ -n "$tarf" ]; then
    # ripristino: svuota il volume (anche i file nascosti) e ci estrae il tar
    d="$VOLROOT/$dst"; mkdir -p "$d"
    find "$d" -mindepth 1 -delete
    tar -C "$d" -xf "$tarf"
  elif [ -n "$dst" ] && [ -n "$srcvol" ]; then
    # snapshot: il tar del volume, col nome che la CLI ha chiesto dentro «tar cf /dst/<nome> .»
    nome="${cmd#*tar cf /dst/}"; nome="${nome%% *}"
    tar -C "$VOLROOT/$srcvol" -cf "$dst/$nome" .
  fi
fi
exit 0
"""


def _albero(d: Path) -> dict[str, bytes]:
    """cartella → {percorso relativo: contenuto}, file nascosti compresi."""
    return {str(p.relative_to(d)): p.read_bytes() for p in sorted(d.rglob("*")) if p.is_file()}


def _chiamate(log: Path) -> list[list[str]]:
    return [r.rstrip("\t").split("\t") for r in log.read_text().splitlines()] if log.exists() else []


def test_snapshot_create_poi_restore_riporta_i_volumi_byte_per_byte(monkeypatch, tmp_path: Path) -> None:
    if shutil.which("tar") is None or shutil.which("bash") is None:
        pytest.skip("manca tar o bash")
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    shutil.copy(ROOT / "tools" / "restore.sh", repo / "tools" / "restore.sh")

    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "docker").write_text(DOCKER_FINTO)
    (bin_ / "docker").chmod(0o755)
    log = tmp_path / "docker.log"
    volroot = tmp_path / "volumi"
    monkeypatch.setenv("PATH", f"{bin_}:{os.environ['PATH']}")
    monkeypatch.setenv("DOCKER_LOG", str(log))
    monkeypatch.setenv("VOLROOT", str(volroot))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))

    # i volumi «prima»: un binario con tutti i byte, una sottocartella, un file nascosto
    gd = volroot / "vps1777_gateway-data"
    ad = volroot / "vps1777_archive-data"
    na = volroot / "vps1777_nlm-auth"
    (gd / "sub").mkdir(parents=True)
    (ad / "db").mkdir(parents=True)
    na.mkdir(parents=True)
    (gd / "binario.bin").write_bytes(bytes(range(256)) * 40)
    (gd / "sub" / "x.txt").write_bytes(b"gateway-prima\n")
    (gd / ".nascosto").write_bytes(b"dot-file-prima\n")
    (ad / "db" / "a.sqlite").write_bytes(b"\x00archivio-prima\xff" * 100)
    (na / "cookie.txt").write_bytes(b"sessione-prima\n")
    prima_gd, prima_ad = _albero(gd), _albero(ad)

    # ── andata: snapshot_create VERO ──
    snap = v.snapshot_create(repo, "1.0.0", "1.1.0")
    assert snap.parent == repo / "var" / "snapshot" / "pre-update"
    tar_scritti = sorted(p.name for p in snap.glob("*.tar"))
    # ciò che snapshot_create scrive: un tar per volume di SNAPSHOT_VOLUMES, niente nlm-auth
    assert tar_scritti == sorted(f"{n}.tar" for n in v.SNAPSHOT_VOLUMES)
    assert "nlm-auth.tar" not in tar_scritti
    meta = json.loads((snap / "meta.json").read_text())
    assert meta["volumes"] == v.SNAPSHOT_VOLUMES
    assert meta["excluded_volumes"] == v.SNAPSHOT_EXCLUDED_VOLUMES
    assert (meta["from_version"], meta["to_version"]) == ("1.0.0", "1.1.0")
    assert v.snapshot_latest(repo) == snap

    # ── i volumi cambiano dopo lo snapshot ──
    (gd / "binario.bin").write_bytes(b"corrotto")
    (gd / "sub" / "x.txt").unlink()
    (gd / ".nascosto").write_bytes(b"cambiato")
    (gd / "NUOVO-DOPO.txt").write_bytes(b"deve sparire\n")
    (ad / "db" / "a.sqlite").unlink()
    (ad / "db" / "b.sqlite").write_bytes(b"deve sparire\n")
    (na / "cookie.txt").write_bytes(b"sessione-DOPO-da-non-toccare\n")
    nlm_dopo = _albero(na)
    log.write_text("")          # da qui in poi si registra solo il ritorno

    # ── ritorno: snapshot_restore VERO → restore.sh VERO ──
    v.snapshot_restore(repo, v.snapshot_latest(repo))

    assert _albero(gd) == prima_gd
    assert _albero(ad) == prima_ad
    assert _albero(na) == nlm_dopo                      # il volume escluso non è stato toccato
    chiamate = _chiamate(log)
    assert chiamate[0][:2] == ["compose", "down"]       # stop dello stack prima di ogni ripristino
    ripristinati = sorted(next(x for x in c if x.endswith(":/dst"))[:-len(":/dst")]
                          for c in chiamate if c[:2] == ["run", "--rm"])
    assert ripristinati == sorted(f"vps1777_{n}" for n in v.SNAPSHOT_VOLUMES)
