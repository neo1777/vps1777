"""Strada 4 — le unit systemd rese da `render_unit` (vps1777.py:2281) e installate da
`cmd_unit_installa` (:5414) sono unit VALIDE per systemd?

Prima: test_unit_installa.py:34-108 sostituisce `sudo` (copia nei percorsi di prova) e `_unit_rese`
è vera, ma si guarda solo che i file arrivino e che non restino segnaposto (:117-119): nessuno chiede a
systemd se le unit rese si leggono. Le righe 5387-5396 scrivono ciò che `render_unit` rende.

Veri: `cmd_unit_installa`, `_unit_rese`, `render_unit`, `_unit_installa_scrivi`, `unit_da_accendere`,
e `systemd-analyze verify` sulle unit che sono ARRIVATE nella cartella di destinazione.
FINTO, ai bordi: `sudo` (copia `install` nella cartella di prova e annota), `sudo -n -l` (sempre sì),
il lock, e i percorsi di sistema UNIT_DIR / INSTALLED_CLI (puntati sotto tmp_path).
Skip se manca `systemd-analyze` o se la prova gira da root (render_unit rifiuta User=root, H55).
"""
from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("vps1777_cli_sostituita04", ROOT / "tools" / "vps1777.py")
v = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v)

# L'UNICO avviso previsto come innocuo: ogni unit ha ExecStart=/usr/local/bin/vps1777 (percorso
# fisso di sistema, dove unit-installa mette la CLI) e su questa macchina di prova non c'è.
# Il testo dopo i due punti è l'errore di sistema, tradotto nella lingua della macchina: non si
# confronta (e systemd-analyze gira comunque con LC_ALL=C, qui sotto).
INNOCUO = re.compile(r"Command /usr/local/bin/vps1777 is not executable:")


def _installa(monkeypatch, tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    (repo / "onboarding").mkdir()
    shutil.copytree(ROOT / "systemd", repo / "systemd")
    (repo / "tools" / "vps1777.py").write_text("# la CLI di questa cartella\n")
    (repo / "tools" / "age-recipients.txt").write_text("age1finta\n")
    (repo / "VERSION").write_text("1.0.0\n")
    (repo / ".env").write_text("VPS1777_TAG=1.0.0\n")
    unit_dir = tmp_path / "etc"
    unit_dir.mkdir()
    cli = tmp_path / "bin" / "vps1777"
    cli.parent.mkdir()
    chiamate: list[list[str]] = []
    m = monkeypatch.setattr
    m(v, "UNIT_DIR", unit_dir)
    m(v, "INSTALLED_CLI", str(cli))
    m(v, "_lock_o_riprova_dopo", lambda r, msg: object())
    vero_run = v.run

    def run(cmd, **k):
        if cmd[:3] == ["sudo", "-n", "-l"]:
            return SimpleNamespace(returncode=0, stdout="")
        return vero_run(cmd, **k)

    def sudo(cmd, **k):
        chiamate.append(cmd)
        if cmd[0] == "install":
            shutil.copyfile(cmd[-2], cmd[-1])
        return SimpleNamespace(returncode=0)

    m(v, "run", run)
    m(v, "sudo", sudo)
    args = SimpleNamespace(yes=True, accendi_tutte=False, sostituisci_cli=False, sposta_da_altro_repo=False)
    assert v.cmd_unit_installa(repo, args) == 0
    return repo, unit_dir, chiamate


def test_le_unit_installate_sono_valide_per_systemd_analyze(monkeypatch, tmp_path: Path) -> None:
    if shutil.which("systemd-analyze") is None:
        pytest.skip("manca systemd-analyze")
    if os.getuid() == 0:
        pytest.skip("da root render_unit rifiuta di rendere le unit (User=root, H55)")
    repo, unit_dir, chiamate = _installa(monkeypatch, tmp_path)

    # DATO 1: sono arrivate TUTTE le unit del repo, e nessun segnaposto @…@ è sopravvissuto
    attese = sorted(f.name for f in (repo / "systemd").glob("vps1777-*")
                    if f.suffix in (".service", ".timer", ".path"))
    arrivate = sorted(f.name for f in unit_dir.glob("vps1777-*"))
    assert arrivate == attese and len(arrivate) >= 8
    for nome in arrivate:
        testo = (unit_dir / nome).read_text()
        assert not re.search(r"@(OPERATOR_USER|OPERATOR_HOME|REPO)@", testo), nome
    assert f"VPS1777_HOME={repo}" in (unit_dir / "vps1777-update.service").read_text()

    # DATO 2: systemd le legge. Tutte insieme: OnFailure= e Unit= nominano altre unit della cartella.
    res = subprocess.run(["systemd-analyze", "verify", *[str(unit_dir / n) for n in arrivate]],
                         capture_output=True, text=True, timeout=120,
                         env={**os.environ, "LC_ALL": "C"})
    righe = [r for r in (res.stdout + res.stderr).splitlines() if r.strip()]
    # verify carica anche le unit di sistema da cui le nostre dipendono, e ne riporta gli avvisi
    # (sul runner della CI: «xfs_scrub_all.service: CPUAccounting= removed»): non sono nostre.
    # Contano solo le righe che nominano una delle unit installate.
    nostre = [r for r in righe if str(unit_dir) in r or any(r.startswith(n) for n in arrivate)]
    sospette = [r for r in nostre if not INNOCUO.search(r)]
    assert sospette == [], "systemd-analyze verify ha da dire:\n" + "\n".join(sospette)
