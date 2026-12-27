"""L'installer locale e gli ALTRI utenti dello stesso PC (27/12/2026).

127.0.0.1 è di tutti gli utenti della macchina. La pagina controllava solo che a chiedere non fosse un
altro sito web (H98): un altro programma leggeva /api/stream, dove alla fine passano la password admin e
il segreto del gateway. Ora si entra con un link che vale una volta, stampato nel terminale.
"""
from __future__ import annotations

import http.client
import importlib.util
import json
import stat
import sys
import threading
import time
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.modules.setdefault("paramiko", types.ModuleType("paramiko"))


@pytest.fixture()
def installer(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    spec = importlib.util.spec_from_file_location("installer_altri_utenti", ROOT / "installer" / "installer.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    srv = mod.ThreadingHTTPServer(("127.0.0.1", 0), mod.Handler)
    monkeypatch.setattr(mod, "PORT", srv.server_address[1])
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield mod
    srv.shutdown()
    srv.server_close()


def _chiedi(mod, metodo: str, percorso: str, **intest: str):
    c = http.client.HTTPConnection("127.0.0.1", mod.PORT, timeout=5)
    c.request(metodo, percorso, body=b"{}" if metodo == "POST" else None,
              headers={k.replace("_", "-"): v for k, v in intest.items()})
    r = c.getresponse()
    corpo = r.read()
    c.close()
    return r.status, r.getheader("Set-Cookie") or "", corpo


def _entra(mod) -> str:
    stato, cookie, _ = _chiedi(mod, "GET", mod._link_nuovo().split(str(mod.PORT), 1)[1])
    assert stato == 303 and "HttpOnly" in cookie
    return cookie.split(";")[0]


def test_senza_cookie_non_risponde_niente(installer) -> None:
    installer.DEPLOY.update(done=True, exit=0, lines=["RESULT_PASSWORD=finta"])
    for metodo, percorso in (("GET", "/"), ("GET", "/api/stream"), ("GET", "/api/status"), ("GET", "/api/env"),
                             ("POST", "/api/deploy"), ("POST", "/api/check"), ("POST", "/api/check-telegram"),
                             ("POST", "/__quit")):
        stato, _, corpo = _chiedi(installer, metodo, percorso)
        assert stato == 403 and b"finta" not in corpo, percorso
    assert installer.DEPLOY["running"] is False


def test_col_link_del_terminale_si_entra_e_si_legge(installer) -> None:
    installer.DEPLOY.update(done=True, exit=0, lines=["RESULT_PASSWORD=finta"])
    cookie = _entra(installer)
    assert _chiedi(installer, "GET", "/", Cookie=cookie)[0] == 200
    stato, _, corpo = _chiedi(installer, "GET", "/api/stream", Cookie=cookie)
    assert stato == 200 and json.loads(corpo)["line"] == "RESULT_PASSWORD=finta"


def test_il_link_vale_una_volta(installer) -> None:
    percorso = installer._link_nuovo().split(str(installer.PORT), 1)[1]
    assert _chiedi(installer, "GET", percorso)[0] == 303
    assert _chiedi(installer, "GET", percorso)[0] == 403, "un link già usato apre ancora"
    assert _chiedi(installer, "GET", "/entra?k=")[0] == 403
    assert _chiedi(installer, "GET", "/entra")[0] == 403


def test_chi_entra_per_ultimo_butta_fuori_chi_c_era(installer) -> None:
    """Un altro utente vede il primo link nella riga di comando del browser e lo usa per primo: il padrone
    resta fuori, prende il link nuovo dal terminale, e da lì l'altro non legge più niente."""
    intruso = _entra(installer)
    padrone = _entra(installer)
    assert _chiedi(installer, "GET", "/api/status", Cookie=intruso)[0] == 403
    assert _chiedi(installer, "GET", "/api/status", Cookie=padrone)[0] == 200


def test_un_flusso_gia_aperto_si_chiude_quando_entra_un_altro(installer) -> None:
    installer.DEPLOY.update(running=True, done=False, exit=None, lines=["prima"])
    intruso = _entra(installer)
    letto: list[bytes] = []
    t = threading.Thread(target=lambda: letto.append(_chiedi(installer, "GET", "/api/stream", Cookie=intruso)[2]))
    t.start()
    time.sleep(0.5)
    _entra(installer)
    time.sleep(0.7)             # il flusso guarda ogni 0,3 secondi
    with installer.DEPLOY_LOCK:
        installer.DEPLOY["lines"].append("RESULT_PASSWORD=finta")
    t.join(5)
    assert not t.is_alive() and b"prima" in letto[0] and b"finta" not in letto[0]


def test_il_prossimo_installer_dello_stesso_utente_lo_chiude(installer) -> None:
    installer._scrivi_chiave_uscita()
    f = installer._file_uscita()
    assert stat.S_IMODE(f.stat().st_mode) == 0o600
    assert _chiedi(installer, "POST", "/__quit", X_Chiave_Uscita="sbagliata")[0] == 403
    assert _chiedi(installer, "POST", "/__quit", X_Chiave_Uscita=f.read_text())[0] == 200


def test_chi_bussa_senza_link_non_riempie_il_terminale(installer, capsys) -> None:
    installer._LINK["stampato"] = -1e9
    for _ in range(20):
        _chiedi(installer, "GET", "/")
    assert capsys.readouterr().out.count("/entra?k=") == 1
