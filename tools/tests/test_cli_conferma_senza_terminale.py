"""Le domande [s/N] della CLI senza un terminale dicono il rimedio, non un traceback (20/12/2026).

Visto aggiornando la VPS di produzione alla 0.98.56 con `ssh … "vps1777 update --version …"`: senza
terminale `input` solleva EOFError, e l'update usciva con un traceback. Non toccava niente, ma chi lo
leggeva non sapeva che bastava `--yes`. Le domande della CLI sono quattro (update, rollback,
unit-installa, bootstrap): passano tutte da `_conferma`.
"""
from __future__ import annotations

import builtins
import importlib.util
import re
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_SRC = (_ROOT / "tools" / "vps1777.py").read_text(encoding="utf-8")
_spec = importlib.util.spec_from_file_location("vps1777_cli_conferma", _ROOT / "tools" / "vps1777.py")
vps = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vps)


def test_senza_terminale_esce_dicendo_di_usare_yes(monkeypatch, capsys):
    def fine(_prompt=""):
        raise EOFError
    monkeypatch.setattr(builtins, "input", fine)
    with pytest.raises(SystemExit) as e:
        vps._conferma("Aggiorno a v9.9.9?")
    assert e.value.code != 0
    uscita = capsys.readouterr()
    assert "--yes" in uscita.out + uscita.err
    assert "Traceback" not in uscita.out + uscita.err


@pytest.mark.parametrize("risposta, atteso", [("s", True), ("si", True), ("y", True), ("yes", True),
                                              ("", False), ("n", False), ("forse", False)])
def test_le_risposte(monkeypatch, risposta, atteso):
    monkeypatch.setattr(builtins, "input", lambda _p="": risposta)
    assert vps._conferma("Procedo?") is atteso


def test_ogni_domanda_della_cli_passa_da_conferma():
    chiamate = re.findall(r"\binput\(", _SRC)
    assert len(chiamate) == 1, "una domanda nuova fuori da _conferma: senza terminale darebbe un traceback"
    assert len(re.findall(r"_conferma\(f\"", _SRC)) == 4
