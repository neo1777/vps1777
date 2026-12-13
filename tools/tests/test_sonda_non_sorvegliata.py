"""La sonda dice «non sorvegliato» anche per l'ingresso Tailscale non ancora configurato, e lo
scrive in un campo che il pannello può leggere (13/12/2026).

Visto su una macchina di prova il 12/12/2026: `deploy.sh` lancia il primo `vps1777 check`
prima di aver installato Tailscale. In quel momento non c'è un nome pubblico né `PUBLIC_BASE`,
e la sonda scriveva «non applicabile: questo ingresso non pubblica su Internet», con `ok: true`:
il pannello lo mostrava col pallino verde fino al controllo del giorno dopo. È falso: l'ingresso
Tailscale pubblica, solo non è ancora configurato. Stesso caso, già curato, dei proxy in
contenitore senza indirizzo: «dovrei sondare e non so dove» non è «non c'è niente da sondare».
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("vps1777_cli_sonda", _ROOT / "tools" / "vps1777.py")
v = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v)


@pytest.fixture
def cieca(monkeypatch):
    detto: list[str] = []
    monkeypatch.setattr(v, "nome_pubblico_funnel", lambda: "")
    monkeypatch.setattr(v, "warn", detto.append)
    monkeypatch.setattr(v, "compose_ps", lambda repo, all_states=False: [{"Service": "gateway"}])
    return detto


@pytest.mark.parametrize("env", [{"PUBLIC_BASE": "", "INGRESS_PROFILE": "ingress.tailscale"},
                                 {"PUBLIC_BASE": ""}, {}])          # senza la riga vale tailscale
def test_tailscale_senza_nome_ne_indirizzo_e_non_sorvegliato_non_non_applicabile(
        cieca, monkeypatch, env):
    monkeypatch.setattr(v, "env_read", lambda repo: env)
    ok, perche = v.funnel_ok(Path("/non/serve"))
    assert ok is True, "non deve provocare un rollback né un allarme"
    assert perche.startswith(v.NON_SORVEGLIATO) and "Tailscale" in perche, perche
    assert "non applicabile" not in perche
    assert cieca and "CIECA" in cieca[0]


@pytest.mark.parametrize("profilo", ["ingress.caddy", "ingress.cloudflared", "ingress.altro"])
def test_un_ingresso_senza_proxy_acceso_resta_non_applicabile(cieca, monkeypatch, profilo):
    """Per gli altri profili la regola di prima non cambia: senza il loro proxy fra i servizi
    non c'è niente che pubblichi."""
    monkeypatch.setattr(v, "env_read", lambda repo: {"PUBLIC_BASE": "", "INGRESS_PROFILE": profilo})
    ok, perche = v.funnel_ok(Path("/non/serve"))
    assert ok is True and perche.startswith("non applicabile"), perche
    assert cieca == []


def _scritto(monkeypatch, esito: tuple[bool, str]) -> dict:
    scritti: dict[str, str] = {}
    monkeypatch.setattr(v, "porta_esterna_ok", lambda repo: (True, ""))
    monkeypatch.setattr(v, "funnel_ok", lambda repo: esito)
    monkeypatch.setattr(v, "_scrivi_telemetria",
                        lambda repo, nome, testo, **k: scritti.__setitem__(nome, testo))
    monkeypatch.setattr(v, "telegram_notify", lambda *a, **k: None)
    monkeypatch.setattr(v, "warn", lambda m: None)
    v._sorveglia_raggiungibilita(Path("/non/serve"), {}, notifica=False)
    return json.loads(scritti["raggiungibilita.json"])


def test_il_file_per_il_pannello_dice_se_la_sorveglianza_c_e(monkeypatch):
    cieco = _scritto(monkeypatch, (True, f"{v.NON_SORVEGLIATO}: l'ingresso Tailscale pubblica"))
    assert cieco["ok"] is True and cieco["sorvegliato"] is False
    vero = _scritto(monkeypatch, (True, "raggiungibile da Internet attraverso il Funnel"))
    assert vero["ok"] is True and vero["sorvegliato"] is True
    fuori = _scritto(monkeypatch, (True, "non applicabile: questo ingresso non pubblica su Internet"))
    assert fuori["sorvegliato"] is True          # niente da sorvegliare non è «cieco»
    giu = _scritto(monkeypatch, (False, "il Funnel non risponde"))
    assert giu["ok"] is False and giu["sorvegliato"] is True


def test_la_frase_dei_proxy_usa_la_stessa_parola(cieca, monkeypatch):
    monkeypatch.setattr(v, "env_read", lambda repo: {"PUBLIC_BASE": "",
                                                     "INGRESS_PROFILE": "ingress.cloudflared"})
    monkeypatch.setattr(v, "compose_ps", lambda repo, all_states=False: [{"Service": "cloudflared"}])
    _, perche = v.funnel_ok(Path("/non/serve"))
    assert perche.startswith(v.NON_SORVEGLIATO)
