"""L'installer locale e gli ALTRI utenti dello stesso PC (27/12/2026).

127.0.0.1 è di tutti gli utenti della macchina. La pagina controllava solo che a chiedere non fosse un
altro sito web (H98): un altro programma leggeva /api/stream, dove alla fine passano la password admin e
il segreto del gateway. Ora /api/* vuole una chiave, che la pagina riceve in cambio del codice stampato nel terminale.

La prima versione della cura aveva un link monouso e un cookie. Chi l'ha riletta ha mostrato tre strade: il link si
legge negli argomenti del browser, anche dopo che le password sono passate; il cookie va a ogni porta di 127.0.0.1;
e con la password vuota un intruso faceva lavorare le chiavi SSH del proprietario. Le prove le tengono chiuse.
"""
from __future__ import annotations

import http.client
import importlib.util
import json
import re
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


def _chiedi(mod, metodo: str, percorso: str, corpo: object = None, **intest: str):
    c = http.client.HTTPConnection("127.0.0.1", mod.PORT, timeout=5)
    c.request(metodo, percorso, body=json.dumps(corpo or {}) if metodo == "POST" else None,
              headers={k.replace("_", "-"): v for k, v in intest.items()})
    r = c.getresponse()
    testo = r.read()
    stato, cookie = r.status, r.getheader("Set-Cookie")
    c.close()
    assert cookie is None, "un cookie di 127.0.0.1 arriva a tutte le porte del PC"
    return stato, testo


def _entra(mod) -> str:
    mod._mostra_codice()
    stato, corpo = _chiedi(mod, "POST", "/entra", {"codice": mod._CODICE["valido"]})
    assert stato == 200
    return json.loads(corpo)["chiave"]


API = (("GET", "/api/stream"), ("GET", "/api/status"), ("GET", "/api/env"), ("GET", "/api/altro"),
       ("POST", "/api/deploy"), ("POST", "/api/check"), ("POST", "/api/check-telegram"), ("POST", "/__quit"))


@pytest.mark.parametrize("intest", [{}, {"X_Installer_Chiave": "sbagliata"}, {"X_Installer_Chiave": ""}])
def test_senza_la_chiave_niente_risponde_e_niente_parte(installer, monkeypatch, intest) -> None:
    chiamato: list[str] = []
    monkeypatch.setattr(installer, "_PARAMIKO", True)
    monkeypatch.setattr(installer, "engine", types.SimpleNamespace(
        check=lambda *a, **k: chiamato.append("check"), check_telegram=lambda *a: chiamato.append("telegram"),
        run=lambda p: chiamato.append("run") or iter(())))
    installer.DEPLOY.update(done=True, exit=0, lines=["ADMIN_PWD=finta"])
    for metodo, percorso in API:
        stato, corpo = _chiedi(installer, metodo, percorso, **intest)
        assert stato == 403 and b"finta" not in corpo, percorso
    assert chiamato == [] and installer.DEPLOY["running"] is False


def test_un_cookie_con_la_chiave_non_basta(installer) -> None:
    chiave = _entra(installer)
    for nome in ("X-Installer-Chiave", "vps1777-installer"):
        assert _chiedi(installer, "GET", "/api/stream", Cookie=f"{nome}={chiave}")[0] == 403


def test_col_codice_del_terminale_si_entra_e_si_legge(installer) -> None:
    installer.DEPLOY.update(done=True, exit=0, lines=["ADMIN_PWD=finta"])
    assert _chiedi(installer, "GET", "/")[0] == 200, "la pagina non ha segreti: si serve a chiunque"
    stato, corpo = _chiedi(installer, "GET", "/api/stream", X_Installer_Chiave=_entra(installer))
    assert stato == 200 and json.loads(corpo)["line"] == "ADMIN_PWD=finta"


def test_il_codice_vale_una_volta(installer) -> None:
    installer._mostra_codice()
    codice = installer._CODICE["valido"]
    assert _chiedi(installer, "POST", "/entra", {"codice": codice})[0] == 200
    for c in (codice, "", None, ["x"], "\ud800"):
        assert _chiedi(installer, "POST", "/entra", {"codice": c})[0] == 403, c


def test_il_codice_si_scrive_come_viene(installer) -> None:
    installer._CODICE["valido"] = "01AB1CD0"
    assert _chiedi(installer, "POST", "/entra", {"codice": " o1ab-Lcdo "})[0] == 200
    assert not set("ILOU") & set(installer._ALFABETO) and len(set(installer._ALFABETO)) == 32


def test_chi_bussa_fa_solo_stampare_un_codice(installer, capsys) -> None:
    """Un altro utente può far comparire un codice nel terminale del proprietario: uno, e a lui non arriva niente."""
    chiave = _entra(installer)
    capsys.readouterr()
    risposte = [_chiedi(installer, "POST", "/codice") for _ in range(10)]
    assert capsys.readouterr().out.count("Codice da scrivere") == 1
    assert all(r == (200, b"{}") for r in risposte)
    assert _chiedi(installer, "GET", "/api/status", X_Installer_Chiave=chiave)[0] == 200, "il proprietario è rimasto fuori"


def test_nessun_segreto_negli_argomenti_del_browser(installer, monkeypatch, capsys) -> None:
    """Gli argomenti di un processo li legge ogni utente del PC. E un indirizzo nel terminale si clicca, e ci finisce."""
    aperti: list[str] = []
    monkeypatch.setattr(installer.webbrowser, "open", lambda u: aperti.append(u))
    monkeypatch.setattr(installer.threading, "Timer", lambda _s, f: types.SimpleNamespace(start=f))
    monkeypatch.setattr(installer, "ThreadingHTTPServer", lambda *a: types.SimpleNamespace(serve_forever=lambda: None))
    installer.main()
    uscita = capsys.readouterr().out
    assert aperti == [f"http://127.0.0.1:{installer.PORT}/"]
    indirizzi = re.findall(r"http://\S+", uscita)
    codice = installer._CODICE["valido"]
    assert indirizzi and all(u == aperti[0] for u in indirizzi) and f"{codice[:4]}-{codice[4:]}" in uscita


def test_chi_entra_per_ultimo_butta_fuori_chi_c_era(installer) -> None:
    prima, dopo = _entra(installer), _entra(installer)
    assert _chiedi(installer, "GET", "/api/status", X_Installer_Chiave=prima)[0] == 403
    assert _chiedi(installer, "GET", "/api/status", X_Installer_Chiave=dopo)[0] == 200


def test_un_flusso_gia_aperto_si_chiude_quando_entra_un_altro(installer) -> None:
    installer.DEPLOY.update(running=True, done=False, exit=None, lines=["prima"])
    chiave = _entra(installer)
    letto: list[bytes] = []
    t = threading.Thread(target=lambda: letto.append(
        _chiedi(installer, "GET", "/api/stream", X_Installer_Chiave=chiave)[1]))
    t.start()
    time.sleep(0.5)
    _entra(installer)
    time.sleep(0.7)             # il flusso guarda ogni 0,3 secondi
    with installer.DEPLOY_LOCK:
        installer.DEPLOY["lines"].append("ADMIN_PWD=finta")
    t.join(5)
    assert not t.is_alive() and b"prima" in letto[0] and b"finta" not in letto[0]


def test_il_prossimo_installer_dello_stesso_utente_lo_chiude(installer) -> None:
    installer._scrivi_chiave_uscita()
    f = installer._file_uscita()
    assert stat.S_IMODE(f.stat().st_mode) == 0o600
    assert _chiedi(installer, "POST", "/__quit", X_Chiave_Uscita="sbagliata")[0] == 403
    assert _chiedi(installer, "POST", "/__quit", X_Chiave_Uscita=f.read_text())[0] == 200


def test_la_pagina_manda_la_chiave_in_ogni_chiamata() -> None:
    pagina = (ROOT / "installer" / "ui.html").read_text(encoding="utf-8")
    assert set(re.findall(r"(?<!\w)fetch\(([^,)]+)", pagina)) == {"percorso", "'/codice'", "'/entra'"}
    assert pagina.count("chiedi('/api/") >= 7 and "localStorage" not in pagina and "document.cookie" not in pagina
