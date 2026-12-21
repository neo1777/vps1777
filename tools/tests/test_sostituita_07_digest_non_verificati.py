"""Strada 7 — digest non verificati: l'update toglie le immagini scaricate (vps1777.py:4904-4921).

Prima: test_cmd_update_percorsi.py:750-755 sostituisce `verify_digests` (la fixture le fa sollevare
`b.digest_err`) e registra `image_rm` da un `run` finto: nessuno sapeva se `verify_digests`
(:1719-1747) rifiutasse DAVVERO un digest diverso dal lock, né se i comandi di rimozione fossero
quelli giusti.

Qui sono veri: `_update_immagini` (:4875-4921, passi 8 e 9, che NON arriva a `_update_applica`),
`_compose_sorgenti`, `compose_cmd`, `immagini_attive`, `verify_digests`, `image_ref`, `versione_env`,
`_passi`/`progress_write`. Il bundle è una cartella con i due compose.
FINTO, solo `docker` nel PATH: `compose config -q` e `compose pull` → 0; `compose config --images`
→ le immagini dello stack attivo (tutte tranne l'opzionale caddy-dns01); `image inspect` → i
RepoDigests dal file del servizio (uguali al lock, o diversi per un servizio); `image rm` → 0.
Registra ogni chiamata. Valori e digest sono generati qui; l'immagine base è example.invalid.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("vps1777_cli_sostituita07", ROOT / "tools" / "vps1777.py")
v = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v)

BASE = "registry.example.invalid/prova"
TARGET = "1.2.0"
ATTUALE = "1.1.0"

DOCKER_FINTO = r"""#!/bin/sh
for a in "$@"; do printf '%s\t' "$a" >> "$DOCKER_LOG"; done; printf '\n' >> "$DOCKER_LOG"
case "$1" in
  compose)
    for a in "$@"; do
      if [ "$a" = "--images" ]; then cat "$ELENCO_IMMAGINI"; exit 0; fi
    done
    exit 0 ;;
  image)
    case "$2" in
      inspect)
        for a in "$@"; do ref="$a"; done
        svc="${ref##*/vps1777-}"; svc="${svc%%:*}"
        [ -f "$LOCALI/$svc" ] || exit 1
        printf '["%s"]\n' "$(cat "$LOCALI/$svc")"; exit 0 ;;
    esac
    exit 0 ;;
esac
exit 0
"""


def _chiamate(log: Path) -> list[list[str]]:
    return [r.rstrip("\t").split("\t") for r in log.read_text().splitlines()] if log.exists() else []


def _banco(monkeypatch, tmp_path: Path, sbagliato: str | None):
    repo = tmp_path / "repo"
    (repo / "onboarding").mkdir(parents=True)
    (repo / ".env").write_text(f"VPS1777_TAG={ATTUALE}\nVPS1777_IMAGE_BASE={BASE}\n")
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "compose.yaml").write_text("services: {}\n")
    (bundle / "compose.ingress.tailscale.yaml").write_text("services: {}\n")

    lock, locali = {}, tmp_path / "locali"
    locali.mkdir()
    for i, svc in enumerate(v.SERVICES):
        lock[svc] = f"{BASE}/vps1777-{svc}@sha256:" + format(i + 1, "x") * 64
        altro = f"{BASE}/vps1777-{svc}@sha256:" + "f" * 64
        if svc not in v.SERVICES_OPZIONALI:
            (locali / svc).write_text(altro if svc == sbagliato else lock[svc])
    # le immagini che lo stack attivo usa: tutte tranne l'opzionale (come con compose senza caddy-dns01)
    (tmp_path / "attive.txt").write_text(
        "".join(v.image_ref(repo, s, TARGET) + "\n" for s in v.SERVICES if s not in v.SERVICES_OPZIONALI))

    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "docker").write_text(DOCKER_FINTO)
    (bin_ / "docker").chmod(0o755)
    log = tmp_path / "docker.log"
    monkeypatch.setenv("PATH", f"{bin_}:{os.environ['PATH']}")
    monkeypatch.setenv("DOCKER_LOG", str(log))
    monkeypatch.setenv("ELENCO_IMMAGINI", str(tmp_path / "attive.txt"))
    monkeypatch.setenv("LOCALI", str(locali))
    return repo, bundle, lock, log


def test_digest_diverso_dal_lock_toglie_esattamente_le_immagini_scaricate(monkeypatch, tmp_path: Path) -> None:
    repo, bundle, lock, log = _banco(monkeypatch, tmp_path, sbagliato="archive-mcp")
    with pytest.raises(SystemExit):
        v._update_immagini(repo, bundle, lock, TARGET, v._passi(repo, TARGET))

    chiamate = _chiamate(log)
    assert any(c[:1] == ["compose"] and "pull" in c for c in chiamate)       # il pull c'è stato
    rimosse = [c[2] for c in chiamate if c[:2] == ["image", "rm"]]
    # esattamente le immagini della versione scaricata, una per servizio, e niente di altre versioni
    assert sorted(rimosse) == sorted(v.image_ref(repo, s, TARGET) for s in v.SERVICES)
    assert not any(f":{ATTUALE}" in r for r in rimosse)
    # e il pannello sa che il passo 9 è fallito, e per quale servizio
    progresso = json.loads((repo / "onboarding" / "update_progress.json").read_text())
    assert (progresso["step"], progresso["status"]) == (9, "failed")
    assert "archive-mcp" in progresso["detail"]


def test_verify_digests_rifiuta_un_digest_diverso_e_accetta_quelli_del_lock(monkeypatch, tmp_path: Path) -> None:
    repo, bundle, lock, log = _banco(monkeypatch, tmp_path, sbagliato="ocr")
    with pytest.raises(RuntimeError) as e:
        v.verify_digests(repo, lock, TARGET)
    assert "digest mismatch per ocr" in str(e.value) and lock["ocr"] in str(e.value)
    # con i digest giusti passa senza sollevare (caddy-dns01 non è attivo: non si pretende sul disco)
    repo2, _, lock2, _ = _banco(monkeypatch, tmp_path / "ok", sbagliato=None)
    v.verify_digests(repo2, lock2, TARGET, attivi={s for s in v.SERVICES if s not in v.SERVICES_OPZIONALI})


def test_digest_giusti_non_tolgono_niente(monkeypatch, tmp_path: Path) -> None:
    repo, bundle, lock, log = _banco(monkeypatch, tmp_path, sbagliato=None)
    env = v._update_immagini(repo, bundle, lock, TARGET, v._passi(repo, TARGET))
    assert env["VPS1777_TAG"] == TARGET
    assert not [c for c in _chiamate(log) if c[:2] == ["image", "rm"]]
