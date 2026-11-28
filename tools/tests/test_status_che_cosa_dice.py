"""Che cosa dice `vps1777 status`, riga per riga, e in JSON.

Il comando è la prima cosa che si guarda quando qualcosa non torna: mette insieme lo stato
della CLI, ciò che l'ultimo check ha scritto per la pagina e, con `--probe`, i servizi. Qui lo
stato e docker sono finti: si guarda che cosa esce.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("vps1777_cli_status", _ROOT / "tools" / "vps1777.py")
v = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v)


@pytest.fixture
def status(monkeypatch, tmp_path, capsys):
    def corri(st=None, file=None, probe=False, js=False, servizi=(), deep=True):
        onb = tmp_path / "onboarding"
        onb.mkdir(exist_ok=True)
        if file is not None:
            (onb / "update_status.json").write_text(file, encoding="utf-8")
        monkeypatch.setattr(v, "state_load", lambda repo: dict(st or {}))
        monkeypatch.setattr(v, "current_version", lambda repo: "1.2.3")
        monkeypatch.setattr(v, "onboarding_dir", lambda repo: onb)
        monkeypatch.setattr(v, "release_channel", lambda repo: "stable")
        monkeypatch.setattr(v, "compose_ps", lambda repo: list(servizi))
        monkeypatch.setattr(v, "deep_health_ok", lambda repo: deep)
        rc = v.cmd_status(tmp_path, SimpleNamespace(probe=probe, json=js))
        return rc, capsys.readouterr().out
    return corri


def test_una_macchina_appena_installata(status):
    rc, out = status()
    assert rc == 0
    assert out.splitlines() == ["versione corrente : 1.2.3", "precedente        : -",
                                "latest nota       : ?", "ultimo check      : mai"]


def test_le_righe_dello_stato_e_dell_ultimo_check(status):
    rc, out = status(st={"previous": "1.2.2", "last_check": "2026-01-02T00:00:00Z"},
                     file=json.dumps({"latest": "1.2.4", "error": "rete giù"}))
    assert rc == 0
    assert "precedente        : 1.2.2" in out and "latest nota       : 1.2.4" in out
    assert "ultimo check      : 2026-01-02T00:00:00Z" in out and "errore check      : rete giù" in out


@pytest.mark.parametrize("contenuto", ["", "{rotto"])
def test_un_file_dell_ultimo_check_illeggibile_non_ferma_lo_status(status, contenuto):
    rc, out = status(file=contenuto)
    assert rc == 0 and "latest nota       : ?" in out and "errore check" not in out


def test_il_canale_firmato_fermo_si_vede(status):
    _, out = status(st={"canale": {"esito": "fermo", "quando": "ieri", "motivo": "firma scaduta"}})
    assert "⚠ canale firmato  : FERMO dal ieri: firma scaduta" in out


def test_il_canale_firmato_valido_dice_fino_a_quando(status):
    _, out = status(st={"canale": {"esito": "ok", "scade_il": "2027-01-10", "quando": "oggi"}})
    assert "canale firmato    : valido fino al 2027-01-10 (visto il oggi)" in out


def test_senza_notizie_del_canale_non_si_dice_niente(status):
    _, out = status(st={"canale": None})
    assert "canale firmato" not in out


def test_un_update_in_corso_si_vede(status):
    _, out = status(st={"update_in_progress": "v1.2.4 dalle 10:00"})
    assert "⚠ update in corso : v1.2.4 dalle 10:00" in out


def test_con_probe_i_servizi_e_la_salute_profonda(status):
    servizi = [{"Service": "gateway", "State": "running", "Health": "healthy"},
               {"Name": "ocr", "State": "exited", "Health": ""}]
    _, out = status(probe=True, servizi=servizi, deep=False)
    assert "  gateway        running    healthy" in out
    assert "  ocr            exited     -" in out
    assert out.rstrip().endswith("deep health       : FAIL")
    _, out = status(probe=True, servizi=servizi, deep=True)
    assert out.rstrip().endswith("deep health       : ok")
    _, out = status(probe=False, servizi=servizi)
    assert "gateway" not in out and "deep health" not in out


def test_in_json_c_e_tutto_e_niente_righe_per_persone(status):
    rc, out = status(st={"previous": "1.2.2"}, file=json.dumps({"latest": "1.2.4"}), js=True,
                     probe=True, servizi=[{"Service": "gateway", "State": "running"}])
    d = json.loads(out)
    assert rc == 0 and "versione corrente" not in out
    assert d["current"] == "1.2.3" and d["previous"] == "1.2.2" and d["latest_known"] == "1.2.4"
    assert d["channel"] == "stable" and d["deep_health"] is True
    assert d["services"] == {"gateway": {"state": "running", "health": "-"}}
