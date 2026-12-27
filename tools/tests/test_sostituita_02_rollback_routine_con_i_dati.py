"""Strada 2 — il ritorno automatico di update CON i dati: `_rollback_routine(need_data_restore=True)`.

Prima: test_cmd_update_percorsi.py e test_update_interrotto.py:31-34 sostituiscono l'INTERA
`_rollback_routine` e controllano solo il flag «dati». Nessuna prova arrivava a
`snapshot_restore` (vps1777.py:3670) e a `tools/restore.sh` partendo da lì (:3632-3674).

Qui sono veri: `snapshot_create` (lo snapshot lo fa la CLI, non a mano), `snapshot_latest`,
`snapshot_prune`, `_rollback_routine`, `versione_set` (scrive il `.env` vero), `compose_cmd`,
`state_load/state_save`, `snapshot_restore` e `tools/restore.sh`.
FINTO, ai bordi: `docker` nel PATH (registra gli argomenti, tiene lo stato «stack su/giù» in un file,
scrive/estrae davvero i tar delle cartelle-volume) e i passi che non sono questa strada:
`health_gate`, `install_systemd_units`, `assicura_webapp_secret`, `telegram_notify` — come in
test_ritorno_02_rollback_con_i_dati.py:113-130.
`restore.sh` dà `ps -q` pieno se lo stack è «su»: se la CLI non facesse `down` PRIMA, morirebbe.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("vps1777_cli_sostituita02", ROOT / "tools" / "vps1777.py")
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


@pytest.fixture
def banco(monkeypatch, tmp_path: Path):
    if shutil.which("tar") is None or shutil.which("bash") is None:
        pytest.skip("manca tar o bash")
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    shutil.copy(ROOT / "tools" / "restore.sh", repo / "tools" / "restore.sh")
    (repo / ".env").write_text("VPS1777_TAG=1.1.0\nINGRESS_PROFILE=ingress.tailscale\n")

    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "docker").write_text(DOCKER_FINTO)
    (bin_ / "docker").chmod(0o755)
    log = tmp_path / "docker.log"
    stato_stack = tmp_path / "stato_stack"
    stato_stack.write_text("su\n")
    volroot = tmp_path / "volumi"
    monkeypatch.setenv("PATH", f"{bin_}:{os.environ['PATH']}")
    monkeypatch.setenv("DOCKER_LOG", str(log))
    monkeypatch.setenv("VOLROOT", str(volroot))
    monkeypatch.setenv("STATO_STACK", str(stato_stack))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))

    gd = volroot / "vps1777_gateway-data"
    ad = volroot / "vps1777_archive-data"
    na = volroot / "vps1777_nlm-auth"
    for d in (gd, ad, na):
        d.mkdir(parents=True)
    (gd / "utenti.txt").write_bytes(b"utenti-di-prima\n")
    (gd / ".nascosto").write_bytes(b"dot-di-prima\n")
    (ad / "a.bin").write_bytes(bytes(range(256)) * 8)
    (na / "cookie.txt").write_bytes(b"sessione\n")

    # i bordi che non sono questa strada
    m = monkeypatch.setattr
    m(v, "health_gate", lambda r, env=None: (True, ""))
    m(v, "install_systemd_units", lambda *a, **k: None)
    m(v, "assicura_webapp_secret", lambda r: None)
    avvisi: list[str] = []
    m(v, "telegram_notify", lambda r, t, **k: avvisi.append(t))

    # lo snapshot lo scrive snapshot_create VERO (stesso formato che poi legge restore.sh)
    snap = v.snapshot_create(repo, "1.0.0", "1.1.0")
    prima = {"gd": _albero(gd), "ad": _albero(ad)}
    # dopo lo snapshot l'update 1.1.0 ha scritto altro, e ha toccato anche nlm-auth
    (gd / "utenti.txt").write_bytes(b"utenti-MIGRATI\n")
    (gd / "DOPO-LO-SNAPSHOT.txt").write_bytes(b"deve sparire\n")
    (ad / "a.bin").unlink()
    (na / "cookie.txt").write_bytes(b"sessione-nuova\n")
    log.write_text("")
    st = {"current": "1.0.0", "previous": "1.0.0", "previous_images": {}, "history": [],
          "update_in_progress": {"target": "1.1.0", "step": 10, "started_at": "2026-12-21T00:00:00Z"}}
    return SimpleNamespaceBanco(repo, snap, gd, ad, na, prima, log, st, avvisi)


class SimpleNamespaceBanco:
    def __init__(self, repo, snap, gd, ad, na, prima, log, st, avvisi):
        self.repo, self.snap, self.gd, self.ad, self.na = repo, snap, gd, ad, na
        self.prima, self.log, self.st, self.avvisi = prima, log, st, avvisi


def test_con_need_data_restore_ripristina_lo_snapshot_giusto_tra_down_e_up(banco) -> None:
    b = banco
    nlm_dopo = _albero(b.na)
    snap = v.snapshot_latest(b.repo)          # come fa cmd_update / _riprendi_update_interrotto
    assert snap == b.snap
    rc = v._rollback_routine(b.repo, b.st, "1.1.0", "1.0.0", b.repo / "releases" / "v1.1.0" / "bundle",
                             snap, True, "prova")
    assert rc == 1

    # il DATO: i volumi sono quelli dello snapshot, il file scritto dopo è sparito
    assert _albero(b.gd) == b.prima["gd"]
    assert _albero(b.ad) == b.prima["ad"]
    assert not (b.gd / "DOPO-LO-SNAPSHOT.txt").exists()
    assert _albero(b.na) == nlm_dopo                       # escluso: intatto
    # il .env vero ha il tag di prima (versione_set vera)
    assert v.env_read(b.repo)["VPS1777_TAG"] == "1.0.0"

    chiamate = _chiamate(b.log)
    i_down = next(i for i, c in enumerate(chiamate) if _compose(c, "down"))
    rip = [i for i, c in enumerate(chiamate) if _ripristino_volume(c)]
    assert len(rip) == len(v.SNAPSHOT_VOLUMES)
    ultimo_up = max(i for i, c in enumerate(chiamate) if _compose(c, "up"))
    assert i_down < min(rip) and max(rip) < ultimo_up
    # i tar usati sono quelli dello snapshot di questo update, e solo quelli
    usati = {next(x for x in chiamate[i] if x.endswith(":/src.tar:ro"))[:-len(":/src.tar:ro")] for i in rip}
    assert usati == {str(b.snap / f"{n}.tar") for n in v.SNAPSHOT_VOLUMES}
    # e lo stato salvato dice che il rollback è riuscito
    st = v.state_load(b.repo)
    assert st["history"][-1]["event"] == "rolled_back" and st["update_in_progress"] is None


def test_un_ritorno_indietro_che_non_riesce_resta_nella_storia(banco, monkeypatch) -> None:
    """È il caso peggiore, e non lasciava traccia: il timer la notte dopo riprovava la stessa versione."""
    b = banco
    monkeypatch.setattr(v, "health_gate", lambda r, env=None: (False, "gateway unhealthy"))
    with pytest.raises(SystemExit) as e:
        v._rollback_routine(b.repo, b.st, "1.1.0", "1.0.0", b.repo / "releases" / "v1.1.0" / "bundle",
                            b.snap, False, "prova")
    assert e.value.code == 2
    st = v.state_load(b.repo)
    assert st["update_in_progress"] is None
    caduta = v.tornata_indietro(st, "1.1.0")
    assert caduta["event"] == "rollback_failed" and "gateway unhealthy" in caduta["reason"]


def test_senza_need_data_restore_restore_sh_non_parte(banco) -> None:
    b = banco
    sporco_gd, sporco_ad = _albero(b.gd), _albero(b.ad)
    rc = v._rollback_routine(b.repo, b.st, "1.1.0", "1.0.0", b.repo / "releases" / "v1.1.0" / "bundle",
                             v.snapshot_latest(b.repo), False, "prova")
    assert rc == 1
    chiamate = _chiamate(b.log)
    assert not any(_ripristino_volume(c) for c in chiamate)
    assert not any(c[:2] == ["volume", "create"] for c in chiamate)   # restore.sh non è mai partito
    assert any(_compose(c, "down") for c in chiamate) and any(_compose(c, "up") for c in chiamate)
    # i volumi sono rimasti come l'update li aveva lasciati
    assert _albero(b.gd) == sporco_gd and _albero(b.ad) == sporco_ad
    assert (b.gd / "DOPO-LO-SNAPSHOT.txt").exists()
    assert v.env_read(b.repo)["VPS1777_TAG"] == "1.0.0"
