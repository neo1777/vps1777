"""Strada 3 — la ripresa di un update interrotto che torna indietro: `_riprendi_update_interrotto`
con la `_rollback_routine` VERA sotto.

Prima: test_update_interrotto.py:31-34 sostituisce `_rollback_routine` con un finto che registra il
flag «dati» (casi alle righe 47-53 e 65-69): nessuno guardava che, con lo stack fermo, i volumi
tornassero davvero dallo snapshot (vps1777.py:4284-4293 → :3665-3670 → restore.sh), né che con lo stack
in piedi ma non sano i volumi restassero com'erano (:4282).

Veri: `_riprendi_update_interrotto`, `stack_running` + `compose_ps` + `compose_cmd` (rispondono a un
docker finto), `snapshot_create`, `snapshot_latest`, `_rollback_routine`, `snapshot_restore`,
`tools/restore.sh`, `versione_set` sul `.env` vero, `state_save`.
FINTO, ai bordi: `docker` nel PATH (stato su/giù in un file, tar veri da cartelle-volume);
`health_gate` (la salute non è questa strada: nel caso «non sano» il primo giro dice no e quello del
rollback dice sì), `install_systemd_units`, `assicura_webapp_secret`, `telegram_notify`.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("vps1777_cli_sostituita03", ROOT / "tools" / "vps1777.py")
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
    d="$VOLROOT/$dst"; mkdir -p "$d"
    find "$d" -mindepth 1 -delete
    tar -C "$d" -xf "$tarf"
  elif [ -n "$dst" ] && [ -n "$srcvol" ]; then
    nome="${cmd#*tar cf /dst/}"; nome="${nome%% *}"
    tar -C "$VOLROOT/$srcvol" -cf "$dst/$nome" .
  fi
elif [ "$1" = compose ]; then
  down=0; up=0; ps=0; q=0; fmt=0
  for a in "$@"; do
    case "$a" in down) down=1 ;; up) up=1 ;; ps) ps=1 ;; -q) q=1 ;; --format) fmt=1 ;; esac
  done
  if [ $down = 1 ]; then echo giu > "$STATO_STACK"
  elif [ $up = 1 ]; then echo su > "$STATO_STACK"
  elif [ $ps = 1 ] && [ "$(cat "$STATO_STACK")" = su ]; then
    if [ $q = 1 ]; then echo contenitore1
    elif [ $fmt = 1 ]; then echo '{"Service":"gateway","State":"running"}'; fi
  fi
fi
exit 0
"""


def _albero(d: Path) -> dict[str, bytes]:
    return {str(p.relative_to(d)): p.read_bytes() for p in sorted(d.rglob("*")) if p.is_file()}


def _chiamate(log: Path) -> list[list[str]]:
    return [r.rstrip("\t").split("\t") for r in log.read_text().splitlines()] if log.exists() else []


def _compose(c: list[str], verbo: str) -> bool:
    return c[:1] == ["compose"] and verbo in c


def _ripristino_volume(c: list[str]) -> bool:
    return c[:2] == ["run", "--rm"] and any(x.endswith(":/src.tar:ro") for x in c)


class Banco:
    pass


def _banco(monkeypatch, tmp_path: Path, stack_all_inizio: str, salute_prima: tuple[bool, str]) -> Banco:
    if shutil.which("tar") is None or shutil.which("bash") is None:
        pytest.skip("manca tar o bash")
    b = Banco()
    b.repo = repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    shutil.copy(ROOT / "tools" / "restore.sh", repo / "tools" / "restore.sh")
    (repo / ".env").write_text("VPS1777_TAG=1.1.0\nINGRESS_PROFILE=ingress.tailscale\n")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "docker").write_text(DOCKER_FINTO)
    (bin_ / "docker").chmod(0o755)
    b.log = tmp_path / "docker.log"
    stato_stack = tmp_path / "stato_stack"
    stato_stack.write_text(stack_all_inizio + "\n")
    volroot = tmp_path / "volumi"
    monkeypatch.setenv("PATH", f"{bin_}:{os.environ['PATH']}")
    monkeypatch.setenv("DOCKER_LOG", str(b.log))
    monkeypatch.setenv("VOLROOT", str(volroot))
    monkeypatch.setenv("STATO_STACK", str(stato_stack))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))

    b.gd = volroot / "vps1777_gateway-data"
    b.ad = volroot / "vps1777_archive-data"
    for d in (b.gd, b.ad):
        d.mkdir(parents=True)
    (b.gd / "utenti.txt").write_bytes(b"utenti-di-prima\n")
    (b.ad / "a.bin").write_bytes(bytes(range(256)) * 8)

    b.sane_chiamate = []
    def _health(r, env=None):
        b.sane_chiamate.append(1)
        return salute_prima if len(b.sane_chiamate) == 1 else (True, "")
    m = monkeypatch.setattr
    m(v, "health_gate", _health)
    m(v, "install_systemd_units", lambda *a, **k: None)
    m(v, "assicura_webapp_secret", lambda r: None)
    m(v, "telegram_notify", lambda r, t, **k: None)

    b.snap = v.snapshot_create(repo, "1.0.0", "1.1.0")
    b.prima = {"gd": _albero(b.gd), "ad": _albero(b.ad)}
    (b.gd / "utenti.txt").write_bytes(b"utenti-MIGRATI\n")
    (b.gd / "DOPO-LO-SNAPSHOT.txt").write_bytes(b"scritto dopo\n")
    (b.ad / "a.bin").unlink()
    b.log.write_text("")
    b.st = {"current": "1.0.0", "previous": "1.0.0", "previous_images": {}, "history": [],
            "update_in_progress": {"target": "1.1.0", "step": 10, "started_at": "2026-12-21T00:00:00Z"}}
    return b


def test_stack_fermo_ripristina_lo_snapshot_attraverso_restore_sh(monkeypatch, tmp_path: Path) -> None:
    b = _banco(monkeypatch, tmp_path, "giu", (True, ""))
    assert v._riprendi_update_interrotto(b.repo, b.st) == 1

    assert _albero(b.gd) == b.prima["gd"]
    assert _albero(b.ad) == b.prima["ad"]
    assert not (b.gd / "DOPO-LO-SNAPSHOT.txt").exists()
    chiamate = _chiamate(b.log)
    rip = [i for i, c in enumerate(chiamate) if _ripristino_volume(c)]
    assert len(rip) == len(v.SNAPSHOT_VOLUMES)
    usati = {next(x for x in chiamate[i] if x.endswith(":/src.tar:ro"))[:-len(":/src.tar:ro")] for i in rip}
    assert usati == {str(b.snap / f"{n}.tar") for n in v.SNAPSHOT_VOLUMES}
    # down prima, up dopo
    assert next(i for i, c in enumerate(chiamate) if _compose(c, "down")) < min(rip)
    assert max(rip) < max(i for i, c in enumerate(chiamate) if _compose(c, "up"))
    assert v.env_read(b.repo)["VPS1777_TAG"] == "1.0.0"
    st = v.state_load(b.repo)
    assert st["update_in_progress"] is None and st["history"][-1]["event"] == "rolled_back"


def test_stack_in_piedi_ma_non_sano_torna_indietro_senza_toccare_i_volumi(monkeypatch, tmp_path: Path) -> None:
    b = _banco(monkeypatch, tmp_path, "su", (False, "gateway unhealthy"))
    sporco = {"gd": _albero(b.gd), "ad": _albero(b.ad)}
    assert v._riprendi_update_interrotto(b.repo, b.st) == 1

    assert len(b.sane_chiamate) == 2                    # prima la diagnosi, poi quello del rollback
    chiamate = _chiamate(b.log)
    assert not any(_ripristino_volume(c) for c in chiamate)
    assert not any(c[:2] == ["volume", "create"] for c in chiamate)   # restore.sh non è partito
    assert {"gd": _albero(b.gd), "ad": _albero(b.ad)} == sporco
    assert (b.gd / "DOPO-LO-SNAPSHOT.txt").read_bytes() == b"scritto dopo\n"
    # ma il rollback c'è stato: giù, tag di prima, su
    assert any(_compose(c, "down") for c in chiamate) and any(_compose(c, "up") for c in chiamate)
    assert v.env_read(b.repo)["VPS1777_TAG"] == "1.0.0"
