"""Strada 8 — bootstrap, cutover non sano: `_bootstrap_ripristina` (vps1777.py:5612-5624).

Prima: test_bootstrap_percorsi.py:64 sostituisce `versione_set` e registra gli eventi
(`coda == ["health", "down", "versione_set", "permessi", "up", "telegram"]`, :234-236): l'ORDINE dei nomi
è provato, ma non che il compose di prima sia davvero ricopiato PRIMA dell'`up`, né che il `.env`
torni davvero al tag di prima (e con i digest spenti).

Qui sono veri: `_bootstrap_ripristina`, `compose_cmd`, `versione_set` / `env_set_molti` (scrivono il
`.env` vero), `versione_env`, `permessi_servizi`, `shutil.copy2` dei compose da `releases/pre-bootstrap`.
FINTO, ai bordi: `docker` nel PATH — a ogni `compose down` e `compose up` fotografa ciò che in quel
momento c'è nel repo (compose.yaml, .env, VPS1777_TAG dell'ambiente), così l'ordine si legge dal DATO:
al `down` il compose è ancora quello nuovo, all'`up` è quello di prima. Finto anche `telegram_notify`
(non è questa strada). L'uscita 2 (`die`) si cattura.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("vps1777_cli_sostituita08", ROOT / "tools" / "vps1777.py")
v = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v)

DOCKER_FINTO = r"""#!/bin/sh
for a in "$@"; do printf '%s\t' "$a" >> "$DOCKER_LOG"; done; printf '\n' >> "$DOCKER_LOG"
if [ "$1" = compose ]; then
  quale=""
  for a in "$@"; do
    case "$a" in down) quale=down ;; up) quale=up ;; esac
  done
  if [ -n "$quale" ]; then
    cp "$REPO/compose.yaml" "$FOTO/compose_al_$quale.yaml"
    cp "$REPO/compose.ingress.tailscale.yaml" "$FOTO/ingress_al_$quale.yaml"
    cp "$REPO/.env" "$FOTO/env_al_$quale"
    printf '%s' "${VPS1777_TAG:-}" > "$FOTO/tag_ambiente_al_$quale"
  fi
fi
exit 0
"""


def test_cutover_non_sano_rimette_compose_e_tag_di_prima_nell_ordine_giusto(monkeypatch, tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    pre = repo / "releases" / "pre-bootstrap"
    pre.mkdir(parents=True)
    old_tag, target = "dev", "1.2.0"
    sha = "sha256:" + "a" * 64

    # i compose di PRIMA (salvati da _bootstrap_salva_legacy) e quelli NUOVI (messi da sync_managed_files)
    (pre / "compose.yaml").write_bytes(b"# legacy\nservices: {gateway: {build: .}}\n")
    (pre / "compose.ingress.tailscale.yaml").write_bytes(b"# ingress legacy\n")
    (repo / "compose.yaml").write_bytes(b"# NUOVO da pull\nservices: {gateway: {image: x}}\n")
    (repo / "compose.ingress.tailscale.yaml").write_bytes(b"# ingress NUOVO\n")
    # il .env del cutover: tag al target + digest accesi da versione_set(repo, target, lockfile)
    (repo / ".env").write_text(f"VPS1777_TAG={target}\nVPS1777_DIGEST_GATEWAY={sha}\nALTRO=resta\n")

    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "docker").write_text(DOCKER_FINTO)
    (bin_ / "docker").chmod(0o755)
    foto = tmp_path / "foto"
    foto.mkdir()
    log = tmp_path / "docker.log"
    monkeypatch.setenv("PATH", f"{bin_}:{os.environ['PATH']}")
    monkeypatch.setenv("DOCKER_LOG", str(log))
    monkeypatch.setenv("REPO", str(repo))
    monkeypatch.setenv("FOTO", str(foto))
    monkeypatch.delenv("VPS1777_TAG", raising=False)
    avvisi: list[str] = []
    monkeypatch.setattr(v, "telegram_notify", lambda r, t, **k: avvisi.append(t))

    with pytest.raises(SystemExit) as e:
        v._bootstrap_ripristina(repo, pre, old_tag, target, "gateway unhealthy")
    assert e.value.code == 2

    # ordine: down (compose ancora NUOVO) → copia → up (compose di PRIMA, .env di prima)
    assert (foto / "compose_al_down.yaml").read_bytes() == b"# NUOVO da pull\nservices: {gateway: {image: x}}\n"
    assert (foto / "compose_al_up.yaml").read_bytes() == (pre / "compose.yaml").read_bytes()
    assert (foto / "ingress_al_up.yaml").read_bytes() == (pre / "compose.ingress.tailscale.yaml").read_bytes()
    env_all_up = v.env_read(repo)
    assert (foto / "env_al_up").read_text() == (repo / ".env").read_text()      # il .env era già a posto all'up
    assert env_all_up["VPS1777_TAG"] == old_tag
    assert env_all_up["VPS1777_DIGEST_GATEWAY"] == ""                            # pin spento (versione_set(..., None))
    assert env_all_up["ALTRO"] == "resta"
    # il compose di prima è nel repo byte per byte, e l'up ha ricevuto il tag di prima nell'ambiente
    assert (repo / "compose.yaml").read_bytes() == (pre / "compose.yaml").read_bytes()
    assert (foto / "tag_ambiente_al_up").read_text() == old_tag
    # le chiamate a docker sono due, in questo ordine, e l'avviso è partito
    verbi = [("down" if "down" in c else "up") for c in
             (r.rstrip("\t").split("\t") for r in log.read_text().splitlines()) if c[0] == "compose"]
    assert verbi == ["down", "up"]
    assert len(avvisi) == 1
