"""Strada 2 — `vps1777 rollback --with-data`: la catena intera, da cmd_rollback a restore.sh.

Mancava perché test_rollback_strade.py sostituisce `snapshot_restore` con un finto: il 06/12/2026
la strada è rimasta rotta dodici giorni (restore.sh moriva su una cartella di snapshot) con tutte
le prove verdi. Qui `cmd_rollback`, `snapshot_verso`, `snapshot_restore` e `tools/restore.sh` sono
quelli veri; lo snapshot è fatto come lo fa `snapshot_create` (un `<volume>.tar` per volume più
`meta.json`, con in più un decoy più recente di un altro update e un `nlm-auth.tar` che
`--volumes-only` deve lasciare stare).

FINTO, ai bordi: `docker` nel PATH, che registra gli argomenti e imita il container del ripristino
(svuota la cartella del «volume» e ci estrae il tar montato come /src.tar). Finti anche i passi di
`cmd_rollback` che non sono questa strada (stato, unit, health-gate, telegram, .env).
"""
from __future__ import annotations

import copy
import importlib.util
import io
import json
import os
import shutil
import tarfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("vps1777_cli_ritorno02", ROOT / "tools" / "vps1777.py")
v = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v)

DOCKER_FINTO = r"""#!/bin/sh
for a in "$@"; do printf '%s\t' "$a" >> "$DOCKER_LOG"; done; printf '\n' >> "$DOCKER_LOG"
if [ "$1" = run ]; then
  vol=""; tarf=""
  while [ $# -gt 0 ]; do
    case "$1" in
      -v) shift
          case "$1" in
            *:/dst) vol="${1%:/dst}" ;;
            *:/src.tar:ro) tarf="${1%:/src.tar:ro}" ;;
          esac ;;
    esac
    shift
  done
  if [ -n "$vol" ] && [ -n "$tarf" ]; then
    d="$VOLROOT/$vol"; mkdir -p "$d"
    find "$d" -mindepth 1 -delete
    tar -C "$d" -xf "$tarf"
  fi
fi
exit 0
"""


def _tar(dest: Path, files: dict[str, bytes]) -> None:
    with tarfile.open(dest, "w") as t:
        for nome, dati in files.items():
            i = tarfile.TarInfo(nome)
            i.size = len(dati)
            t.addfile(i, io.BytesIO(dati))


def _chiamate(log: Path) -> list[list[str]]:
    return [r.rstrip("\t").split("\t") for r in log.read_text().splitlines()] if log.exists() else []


def test_rollback_con_i_dati_arriva_a_restore_sh_e_riporta_i_volumi(monkeypatch, tmp_path: Path) -> None:
    if shutil.which("tar") is None or shutil.which("bash") is None:
        pytest.skip("manca tar o bash")
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    shutil.copy(ROOT / "tools" / "restore.sh", repo / "tools" / "restore.sh")

    # snapshot giusto (update 1.0.0 → 1.1.0), con i tar come li scrive snapshot_create
    base = repo / "var" / "snapshot" / "pre-update"
    giusto = base / "1.1.0-20260101-000000"
    giusto.mkdir(parents=True)
    _tar(giusto / "gateway-data.tar", {"utenti.txt": b"utenti-di-prima\n"})
    _tar(giusto / "archive-data.tar", {"db/a.txt": b"archivio-di-prima\n"})
    _tar(giusto / "nlm-auth.tar", {"cookie.txt": b"NON-DEVE-TORNARE\n"})   # volume escluso
    (giusto / "meta.json").write_text(json.dumps({
        "from_version": "1.0.0", "to_version": "1.1.0", "created_at": "2026-01-01T00:00:00Z",
        "volumes": v.SNAPSHOT_VOLUMES, "excluded_volumes": v.SNAPSHOT_EXCLUDED_VOLUMES}))
    # decoy più recente: lo snapshot di un tentativo 1.1.0 → 1.2.0 fallito
    decoy = base / "1.2.0-20260102-000000"
    decoy.mkdir()
    _tar(decoy / "gateway-data.tar", {"utenti.txt": b"DATI-DEL-TENTATIVO\n"})
    (decoy / "meta.json").write_text(json.dumps({"from_version": "1.1.0", "to_version": "1.2.0"}))
    ora = time.time()
    os.utime(giusto, (ora - 5000, ora - 5000))
    os.utime(decoy, (ora - 10, ora - 10))

    # i «volumi» vivi: dopo lo snapshot è stato scritto altro
    volroot = tmp_path / "volumi"
    gd = volroot / "vps1777_gateway-data"
    gd.mkdir(parents=True)
    (gd / "utenti.txt").write_bytes(b"utenti-cambiati-dopo\n")
    (gd / "DOPO-LO-SNAPSHOT.txt").write_bytes(b"deve sparire\n")

    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "docker").write_text(DOCKER_FINTO)
    (bin_ / "docker").chmod(0o755)
    log = tmp_path / "docker.log"
    monkeypatch.setenv("PATH", f"{bin_}:{os.environ['PATH']}")
    monkeypatch.setenv("DOCKER_LOG", str(log))
    monkeypatch.setenv("VOLROOT", str(volroot))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))

    # ── i bordi di cmd_rollback che non sono questa strada ──
    stato = {"previous": "1.0.0", "previous_images": None, "history": []}
    salvato: dict = {}
    nel_env = {"v": "1.1.0"}
    m = monkeypatch.setattr
    m(v, "_lock_o_riprova_dopo", lambda *a, **k: object())
    m(v, "state_load", lambda r: copy.deepcopy(stato))
    m(v, "current_version", lambda r: nel_env["v"])
    m(v, "capture_current_images", lambda r, c: {})
    m(v, "compose_cmd", lambda r: ["docker", "compose"])
    m(v, "staging_dir", lambda r, ver: tmp_path / "staging" / str(ver))
    m(v, "versione_set", lambda r, tag, rif: nel_env.update(v=tag))
    m(v, "install_systemd_units", lambda *a, **k: None)
    m(v, "assicura_webapp_secret", lambda r: None)
    m(v, "permessi_servizi", lambda r: None)
    m(v, "health_gate", lambda r, env=None: (True, ""))
    m(v, "state_save", lambda r, st: salvato.update(copy.deepcopy(st)))
    m(v, "telegram_notify", lambda *a, **k: None)

    rc = v.cmd_rollback(repo, SimpleNamespace(yes=True, with_data=True))
    assert rc == 0

    chiamate = _chiamate(log)
    # lo stack si ferma PRIMA di ogni ripristino di volume
    assert chiamate[0][:2] == ["compose", "down"], chiamate[0]
    ripristini = [c for c in chiamate if c[:2] == ["run", "--rm"]]
    per_volume = {}
    for c in ripristini:
        dst = next(x for x in c if x.endswith(":/dst"))
        src = next(x for x in c if x.endswith(":/src.tar:ro"))
        per_volume[dst[:-len(":/dst")]] = src[:-len(":/src.tar:ro")]
    # ogni volume dello snapshot (e solo quelli di SNAPSHOT_VOLUMES) parte, dal tar dello snapshot giusto
    assert per_volume == {f"vps1777_{n}": str(giusto / f"{n}.tar") for n in v.SNAPSHOT_VOLUMES}, ripristini
    assert not any("nlm-auth" in x for c in chiamate for x in c if x.endswith(":/dst"))
    assert not any(str(decoy) in x for c in chiamate for x in c)
    assert any(c[:2] == ["compose", "up"] for c in chiamate[chiamate.index(ripristini[-1]):])

    # il DATO: il volume è quello dello snapshot, il file scritto dopo è sparito
    assert (gd / "utenti.txt").read_bytes() == b"utenti-di-prima\n"
    assert not (gd / "DOPO-LO-SNAPSHOT.txt").exists()
    assert (volroot / "vps1777_archive-data" / "db" / "a.txt").read_bytes() == b"archivio-di-prima\n"
    assert not (volroot / "vps1777_nlm-auth").exists()
    # e lo stato registra il rollback coi dati
    assert salvato["history"][-1]["with_data"] is True and salvato["history"][-1]["to"] == "1.0.0"
