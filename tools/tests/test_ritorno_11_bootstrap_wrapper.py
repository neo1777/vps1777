"""Strada 11 — tools/bootstrap.sh, il wrapper di `vps1777.py bootstrap`: i suoi rifiuti e gli argomenti passati.

Mancava perché nessuna prova lancia lo script: test_bootstrap_percorsi.py prova `cmd_bootstrap`
(la logica), non il wrapper che decide QUALE repo e QUALE bundle passarle. Un percorso sbagliato
qui farebbe un cutover sul repo sbagliato, a stack fermo.

Si esegue bootstrap.sh vero. La struttura dei percorsi lo permette: il wrapper calcola il bundle
da `$SCRIPT_DIR/..`, quindi si copia lo script in un finto bundle in tmp (bundle-manifest.json
alla radice) con accanto un `tools/vps1777.py` FINTO, che scrive argv in un file JSON ed esce col
codice che gli si chiede. Finto solo quello: la CLI vera è provata altrove. Le due prove che
dipendono da /home/vps1777/vps1777/compose.yaml si saltano su una macchina che ce l'ha.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CLI_FINTA = ("import json, os, sys\n"
             "open(os.environ['ARGV_LOG'], 'w').write(json.dumps(sys.argv[1:]))\n"
             "sys.exit(int(os.environ.get('CLI_ESITO', '0')))\n")


def _salta_se_manca_qualcosa(*comandi: str) -> None:
    for c in comandi:
        if shutil.which(c) is None:
            pytest.skip(f"manca {c}")


class Banco:
    def __init__(self, tmp_path: Path, *, con_manifest: bool = True) -> None:
        self.bundle = tmp_path / "bundle"
        (self.bundle / "tools").mkdir(parents=True)
        shutil.copy(ROOT / "tools" / "bootstrap.sh", self.bundle / "tools" / "bootstrap.sh")
        (self.bundle / "tools" / "vps1777.py").write_text(CLI_FINTA)
        if con_manifest:
            (self.bundle / "bundle-manifest.json").write_text("{}")
        self.repo = tmp_path / "repo"
        self.repo.mkdir()
        (self.repo / "compose.yaml").write_text("name: vps1777\n")
        self.log = tmp_path / "argv.json"
        self.tmp = tmp_path

    def lancia(self, *args: str, cwd: Path | None = None, path: str | None = None,
               **env: str) -> subprocess.CompletedProcess:
        e = {**os.environ, "ARGV_LOG": str(self.log), **env}
        e.pop("VPS1777_HOME", None) if "VPS1777_HOME" not in env else None
        if path is not None:
            e["PATH"] = path
        return subprocess.run([shutil.which("bash"), str(self.bundle / "tools" / "bootstrap.sh"), *args],
                              capture_output=True, text=True, env=e, cwd=cwd or self.tmp, check=False)

    def argv(self) -> list[str] | None:
        return json.loads(self.log.read_text()) if self.log.exists() else None


def test_passa_alla_cli_repo_bundle_e_gli_argomenti_e_ne_porta_l_esito(tmp_path: Path) -> None:
    _salta_se_manca_qualcosa("bash", "python3", "dirname")
    b = Banco(tmp_path)
    r = b.lancia("--yes", "--altro", VPS1777_HOME=str(b.repo), CLI_ESITO="7")
    assert b.argv() == ["--home", str(b.repo), "bootstrap", "--bundle", str(b.bundle), "--yes", "--altro"]
    assert r.returncode == 7, "l'esito della CLI deve arrivare a chi lancia il wrapper (exec)"


def test_senza_bundle_estratto_rifiuta_e_non_lancia_la_cli(tmp_path: Path) -> None:
    _salta_se_manca_qualcosa("bash", "python3", "dirname")
    b = Banco(tmp_path, con_manifest=False)
    r = b.lancia(VPS1777_HOME=str(b.repo))
    assert r.returncode == 1 and b.argv() is None


def test_senza_home_usa_la_cartella_corrente_se_ha_il_compose(tmp_path: Path) -> None:
    _salta_se_manca_qualcosa("bash", "python3", "dirname")
    if Path("/home/vps1777/vps1777/compose.yaml").is_file():
        pytest.skip("questa macchina ha il repo in /home/vps1777/vps1777: vincerebbe sulla cartella corrente")
    b = Banco(tmp_path)
    r = b.lancia(cwd=b.repo)
    assert r.returncode == 0, r.stdout + r.stderr
    assert b.argv()[:2] == ["--home", str(b.repo.resolve())] or b.argv()[:2] == ["--home", str(b.repo)]


def test_senza_home_e_senza_compose_rifiuta(tmp_path: Path) -> None:
    _salta_se_manca_qualcosa("bash", "python3", "dirname")
    if Path("/home/vps1777/vps1777/compose.yaml").is_file():
        pytest.skip("questa macchina ha il repo in /home/vps1777/vps1777")
    b = Banco(tmp_path)
    vuota = tmp_path / "vuota"
    vuota.mkdir()
    r = b.lancia(cwd=vuota)
    assert r.returncode == 1 and b.argv() is None


def test_senza_python3_rifiuta(tmp_path: Path) -> None:
    _salta_se_manca_qualcosa("bash", "dirname")
    b = Banco(tmp_path)
    solo_dirname = tmp_path / "solo-dirname"
    solo_dirname.mkdir()
    (solo_dirname / "dirname").symlink_to(shutil.which("dirname"))
    r = b.lancia(VPS1777_HOME=str(b.repo), path=str(solo_dirname))
    assert r.returncode == 1 and b.argv() is None
