"""L'ultimo passo dell'installer grafico: riavviare la VPS e vedere che torna — `step_reboot`.

Non aveva una prova. Qui la VPS è simulata: una connessione che torna dopo N tentativi (o mai),
un URL Tailscale che arriva dopo qualche giro (o c'è già), una risposta di salute. Si guarda
che cosa l'installer DICE, che cosa chiama e che cosa lascia nel risultato.
"""
from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import pytest

_paramiko = sys.modules.setdefault("paramiko", types.ModuleType("paramiko"))
if not hasattr(_paramiko, "AuthenticationException"):
    _paramiko.AuthenticationException = type("AuthenticationException", (Exception,), {})
_spec = importlib.util.spec_from_file_location(
    "installer_engine_riavvio", Path(__file__).resolve().parents[2] / "installer" / "engine.py")
eng = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(eng)

URL = "https://nodo.rete-di-prova" + ".ts" + ".net"      # composto qui: ha la forma di un indirizzo Tailscale, non è di nessuno


def _vps(monkeypatch, *, torna_dopo: int | None = 0, url_iniziale: str | None = None,
         url_dal_giro: int | None = 2, salute: str = '{"status":"ok"}', produzione: bool | None = None):
    """Un Deployer senza rete: `chiamate` raccoglie ciò che fa, in ordine."""
    d = eng.Deployer.__new__(eng.Deployer)
    d.ip = "192.0.2.1"
    d.result = {} if url_iniziale is None else {"URL": url_iniziale}
    if produzione is not None:
        d.production = produzione
    chiamate: list[tuple] = []
    conto = {"connessioni": 0, "url": 0}
    monkeypatch.setattr(eng.time, "sleep", lambda s: None)

    def connetti() -> None:
        conto["connessioni"] += 1
        chiamate.append(("connect",))
        if torna_dopo is None or conto["connessioni"] <= torna_dopo:
            raise OSError("la macchina è ancora giù")

    def esegui(cmd: str) -> str:
        chiamate.append(("run", cmd))
        if "reboot" in cmd:
            raise OSError("il riavvio chiude la connessione")
        return salute if cmd.startswith("curl") else "gateway Up\narchive Up"

    def url_del_nodo() -> str:
        conto["url"] += 1
        return URL if url_dal_giro is not None and conto["url"] >= url_dal_giro else ""

    d.connect, d._run_capture, d._ts_node_url = connetti, esegui, url_del_nodo
    d.close = lambda: chiamate.append(("close",))
    d._sudo = lambda inner: inner
    d._compose_cmd = lambda ingress, onboarding=True, **k: f"compose[{ingress},onboarding={onboarding}]"
    d._warm_ts_cert = lambda u: chiamate.append(("cert", u))
    d._scrivi_public_base = lambda ingress, u, onboarding=False: chiamate.append(("public_base", u, onboarding))
    return d, chiamate


def test_la_macchina_torna_dopo_qualche_tentativo_e_i_container_si_vedono(monkeypatch):
    d, chiamate = _vps(monkeypatch, torna_dopo=3)
    righe = list(d.step_reboot("caddy"))
    assert righe.count("  .") == 3 and "✓ VPS tornata online, attendo i container…" in righe
    assert righe[-2:] == ["gateway Up", "archive Up"]
    assert chiamate[1] == ("close",), "dopo il riavvio la connessione vecchia si chiude"
    assert [c for c in chiamate if c[0] == "connect"] == [("connect",)] * 4


def test_se_non_torna_lo_dice_per_nome_e_non_prosegue(monkeypatch):
    d, chiamate = _vps(monkeypatch, torna_dopo=None)
    righe = []
    with pytest.raises(eng.DeployError, match="non è tornata raggiungibile"):
        for r in d.step_reboot("tailscale"):
            righe.append(r)
    assert len([c for c in chiamate if c[0] == "connect"]) == 30, "trenta tentativi, non uno"
    assert not any("tornata online" in r for r in righe) and not any(" ps" in c[-1] for c in chiamate if c[0] == "run")


def test_l_onboarding_resta_acceso_finche_non_e_produzione(monkeypatch):
    for produzione, atteso in ((None, True), (False, True), (True, False)):
        d, chiamate = _vps(monkeypatch, produzione=produzione)
        list(d.step_reboot("caddy"))
        assert any(f"compose[caddy,onboarding={atteso}] ps" in c[1] for c in chiamate if c[0] == "run"), produzione


def test_con_tailscale_ricava_l_url_lo_scrive_e_verifica_l_https(monkeypatch):
    d, chiamate = _vps(monkeypatch, url_dal_giro=3)
    righe = list(d.step_reboot("tailscale"))
    assert f"✓ URL pubblico: {URL}" in righe and f"✓ HTTPS pubblico risponde: {URL}/health" in righe
    assert d.result == {"URL": URL, "HTTPS_OK": "1"}
    assert ("public_base", URL, True) in chiamate and ("cert", URL) in chiamate


def test_se_l_url_c_e_gia_non_lo_ricava_di_nuovo(monkeypatch):
    d, chiamate = _vps(monkeypatch, url_iniziale=URL)
    righe = list(d.step_reboot("tailscale"))
    assert "── Ricavo l'URL Tailscale a regime…" not in righe
    assert not any(c[0] == "public_base" for c in chiamate) and d.result["HTTPS_OK"] == "1"


def test_la_salute_si_riconosce_in_due_forme_e_senza_non_si_dice_verde(monkeypatch):
    for salute, verde in (('{"status":"ok"}', True), ("gateway service", True), ("", False), ("502 bad gateway", False)):
        d, _ = _vps(monkeypatch, url_iniziale=URL, salute=salute)
        righe = list(d.step_reboot("tailscale"))
        assert ("HTTPS_OK" in d.result) is verde, salute
        assert any(r.startswith("! HTTPS non ancora confermato") for r in righe) is (not verde), salute


def test_senza_tailscale_non_si_tocca_niente_di_tailscale(monkeypatch):
    for ingresso in ("caddy", "cloudflared"):
        d, chiamate = _vps(monkeypatch)
        list(d.step_reboot(ingresso))
        assert d.result == {} and not any(c[0] in ("cert", "public_base") for c in chiamate), ingresso
