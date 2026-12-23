"""`vps1777 login-codice`: ciò che la CLI scrive apre davvero la porta del gateway, una volta."""
from __future__ import annotations

import importlib.util
import json
import re
import sys
import types
from pathlib import Path

RADICE = Path(__file__).resolve().parents[2]


def _carica(nome: str, dove: str):
    spec = importlib.util.spec_from_file_location(nome, RADICE / dove)
    assert spec and spec.loader
    m = importlib.util.module_from_spec(spec)
    sys.modules[nome] = m
    spec.loader.exec_module(m)
    return m


cli = _carica("vps1777_cli_codice", "tools/vps1777.py")
conferma = _carica("conferma_cli_codice", "services/gateway/app/conferma.py")


def test_il_codice_stampato_e_quello_che_il_gateway_accetta(tmp_path, capsys):
    (tmp_path / "onboarding").mkdir()
    assert cli.cmd_login_codice(tmp_path, types.SimpleNamespace()) == 0
    codice = re.search(r"\b(?:[A-Z0-9]{4}-){4}[A-Z0-9]{4}\b", capsys.readouterr().out).group(0)
    f = tmp_path / "onboarding" / cli.LOGIN_CODICE
    assert codice.replace("-", "") not in f.read_text() and set(json.loads(f.read_text())) == {"sha256", "scade"}
    assert conferma.usa_codice(f, tmp_path / "usato.json", codice) == "ok"
    assert conferma.usa_codice(f, tmp_path / "usato.json", codice) == "no"


def test_due_codici_sono_diversi_e_vale_l_ultimo(tmp_path, capsys):
    (tmp_path / "onboarding").mkdir()
    for _ in range(2):
        cli.cmd_login_codice(tmp_path, types.SimpleNamespace())
    a, b = re.findall(r"\b(?:[A-Z0-9]{4}-){4}[A-Z0-9]{4}\b", capsys.readouterr().out)
    f = tmp_path / "onboarding" / cli.LOGIN_CODICE
    assert a != b and conferma.usa_codice(f, tmp_path / "u.json", a) == "no"
    assert conferma.usa_codice(f, tmp_path / "u.json", b) == "ok"
