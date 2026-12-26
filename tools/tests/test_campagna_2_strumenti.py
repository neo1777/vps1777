"""Quattro guasti della seconda campagna alla cieca (26/12/2026) che le prove degli strumenti non vedevano.

Gli identificativi sono quelli di `security/campagne/2026-12-seconda-elenco.yml`."""
from __future__ import annotations

import importlib.util
import json
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("vps1777_cli_campagna2", ROOT / "tools" / "vps1777.py")
v = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v)

INSTALLANO = ["deploy.sh", "setup.sh", "installer/engine.py", "tools/rotate-secret.sh"]


def test_l_impronta_della_password_costa_almeno_dodici_ovunque_nasca():
    """G-06ecc9 (impronta della password debole): quattro strade scrivono quell'impronta, e il costo è lo stesso."""
    visti = {}
    for f in INSTALLANO:
        costi = re.findall(r"gensalt\(([^)]*)\)", (ROOT / f).read_text(encoding="utf-8"))
        assert costi, f"{f}: non trovo più dove nasce l'impronta"
        visti[f] = [int(re.sub(r"\D", "", c) or 12) for c in costi]
    assert all(c >= 12 for cs in visti.values() for c in cs), visti


def test_se_la_firma_del_canale_non_si_puo_guardare_non_e_buona(tmp_path, monkeypatch):
    """G-4fb752 (verifica che si apre quando non può guardare): senza cosign la risposta è «non ho potuto guardare»,
    senza dati. Chi chiama non riceve niente da seguire."""
    genera = importlib.util.spec_from_file_location("canale_genera_c2", ROOT / "tools" / "canale-genera.py")
    g = importlib.util.module_from_spec(genera)
    genera.loader.exec_module(g)
    if not __import__("shutil").which("openssl"):
        pytest.skip("openssl assente: serve a fare il canale di prova")
    g.prova(tmp_path, adesso=v.datetime.now(v.timezone.utc))
    monkeypatch.setattr(v, "canale_firma", lambda *a, **k: (None, "cosign non c'è"))
    esito, motivo, dati = v.canale_verifica(tmp_path / "fresco.json")
    assert not esito and dati is None and "cosign" in motivo
    monkeypatch.setattr(v, "_ensure_cosign", lambda repo: None)
    assert v.canale_per_update(tmp_path, scarica=lambda repo: tmp_path / "fresco.json", attesa_s=0)[0] is None


@pytest.mark.parametrize("nel_lock", ["assente", "vuoto"])
def test_un_immagine_che_il_lock_non_nomina_non_passa(tmp_path, monkeypatch, nel_lock):
    """G-62e4c8 (aggiornamento non autentico): il digest si confronta sempre. Una riga che manca dal lock non è un
    permesso, per nessun servizio."""
    monkeypatch.setattr(v, "image_ref", lambda repo, svc, ver: f"base/{svc}:{ver}")
    monkeypatch.setattr(v, "run", lambda cmd, **k: SimpleNamespace(
        returncode=0, stdout=json.dumps([f"{cmd[-1].split(':')[0]}@sha256:" + "a" * 64]), stderr=""))
    pieno = {s: f"base/{s}@sha256:" + "a" * 64 for s in v.SERVICES}
    v.verify_digests(tmp_path, pieno, "1.0.0")
    for svc in v.SERVICES:
        lock = {**pieno, svc: ""} if nel_lock == "vuoto" else {k: x for k, x in pieno.items() if k != svc}
        with pytest.raises(RuntimeError, match=svc):
            v.verify_digests(tmp_path, lock, "1.0.0")


def test_la_chiave_di_tailscale_passa_solo_da_un_file():
    """G-bceade (segreto negli argomenti di un processo): gli argomenti li legge ogni utente della macchina con `ps`."""
    usi = []
    for f in subprocess.run(["git", "-C", str(ROOT), "ls-files", "*.sh", "*.py", "*.bat"], capture_output=True, text=True,
                            check=True).stdout.split():
        if "/tests/" in f:
            continue
        for r in (ROOT / f).read_text(encoding="utf-8").splitlines():
            if not r.lstrip().startswith("#"):
                usi += [(f, x) for x in re.findall(r"--auth-?key[= ]+(\S{0,12})", r)]
    assert len(usi) >= 3, "non trovo più dove si accende Tailscale"
    assert all(x.startswith("file:") for _, x in usi), usi
