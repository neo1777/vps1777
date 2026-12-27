"""Il pacchetto che root apre sulla VPS non passa da un nome fisso in /tmp (27/12/2026).

Con `/tmp/vps1777-xfer` e `/tmp/vps1777.tar.gz` un altro utente della macchina poteva farsi trovare già lì, e
cambiare ciò che root copia ed esegue fra l'arrivo e l'uso.
"""
from __future__ import annotations

import importlib.util
import io
import re
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.modules.setdefault("paramiko", types.ModuleType("paramiko"))
_spec = importlib.util.spec_from_file_location("installer_engine_passaggio", ROOT / "installer" / "engine.py")
eng = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(eng)
DEPLOY = (ROOT / "deploy.sh").read_text(encoding="utf-8")


def _senza_commenti(testo: str) -> str:
    return "\n".join(r for r in testo.splitlines() if not r.lstrip().startswith("#"))


@pytest.mark.parametrize("nome", ["deploy.sh", "installer/engine.py"])
def test_nessun_percorso_fisso_in_tmp(nome: str) -> None:
    testo = _senza_commenti((ROOT / nome).read_text(encoding="utf-8"))
    for r in testo.splitlines():
        if "/tmp/" in r:
            assert "mktemp" in r or r"\." in r, f"{nome}: percorso fisso in /tmp: {r.strip()}"


def test_deploy_mette_i_file_dentro_e_non_sopra_la_cartella_chiusa() -> None:
    """Il tar porta i permessi della cartella del PC, che da WSL possono essere 0777: se si aprisse nella
    cartella di mktemp la riaprirebbe a tutti."""
    assert re.search(r"tar -xf - -C '\$XFER/repo'", DEPLOY)
    assert not re.search(r"tar -xf - -C '\$XFER'", DEPLOY)


class _Sftp:
    def __init__(self, scritti): self.scritti = scritti
    def open(self, percorso, _modo):
        self.scritti.append(percorso)
        return io.BytesIO()
    def close(self): pass


def _deployer(risposta: str):
    comandi, scritti = [], []

    class D(eng.Deployer):
        def _run_capture(self, cmd):
            comandi.append(cmd)
            return risposta if "mktemp" in cmd else eng.hashlib.sha256(b"pacco").hexdigest()
        def _stream(self, script, _nome=""):
            comandi.append(script)
            return iter(())

    d = D("192.0.2.10", "root", "")
    d.client = types.SimpleNamespace(open_sftp=lambda: _Sftp(scritti))
    return d, comandi, scritti


def test_l_installer_usa_la_cartella_che_ha_creato_e_poi_la_toglie(monkeypatch) -> None:
    monkeypatch.setattr(eng, "_make_repo_tar", lambda: b"pacco")
    c = "/tmp/vps1777-xfer.Ab3dE6gH1j"
    d, comandi, scritti = _deployer(c + "\n")
    list(d.step_upload())
    assert scritti == [f"{c}/vps1777.tar.gz"]
    assert f"tar -xzf {c}/vps1777.tar.gz" in comandi[-1] and f"rm -rf {c}\n" in comandi[-1]


@pytest.mark.parametrize("risposta", ["", "mktemp: errore", "/tmp/vps1777-xfer.a; id", "/", "/tmp/altro"])
def test_senza_una_cartella_buona_l_installer_si_ferma(monkeypatch, risposta: str) -> None:
    monkeypatch.setattr(eng, "_make_repo_tar", lambda: b"pacco")
    d, _, scritti = _deployer(risposta)
    with pytest.raises(eng.DeployError, match="cartella di passaggio"):
        list(d.step_upload())
    assert scritti == []
