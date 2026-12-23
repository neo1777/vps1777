"""Con la conferma su Telegram accesa, un connettore nuovo vuole anche il telefono (H28, seconda parte).

Stesso banco di `test_accesso_conferma.py`: gateway vero, le due firme di Telegram, il consenso vero."""
from __future__ import annotations

import html
import re
from urllib.parse import parse_qs, urlsplit

import pytest

from app import accesso, oauth, ratelimit, settings
from tests_runtime.test_accesso_conferma import (  # noqa: F401 — `banco` è la fixture
    CODICE, _accendi, _csrf, _numero, _scrivi_codice, _telefono, banco)

CB = "https://claude.ai/api/mcp/auth_callback"


@pytest.fixture
def giro(banco, monkeypatch):  # noqa: F811
    monkeypatch.setattr(oauth, "_clients", {})
    monkeypatch.setattr(oauth, "_codes", {})
    monkeypatch.setattr(oauth, "_REGISTER_LIMIT", ratelimit.RateLimiter(50, 300))
    monkeypatch.setattr(settings.get_settings(), "gateway_upstreams", {"archive": "a.invalid:1", "nb1777": "b.invalid:1"})
    b = _accendi(banco)
    cid = b.post("/register", json={"client_name": "Claude", "redirect_uris": [CB]}).json()["client_id"]
    banco.q = {"client_id": cid, "redirect_uri": CB, "state": "s&1", "code_challenge": "c" * 43,
               "code_challenge_method": "S256", "response_type": "code"}
    banco.b = b
    return banco


def _autorizza(giro, concessione="archive:lettura", **altro):
    pagina = giro.b.get("/authorize", params=giro.q)
    return giro.b.post("/authorize", data={**giro.q, "decision": "allow", "concessione": concessione,
                                           "csrf": _csrf(pagina), **altro})


def _modulo(r):
    """I campi del modulo di attesa, come li rimanda il browser."""
    pezzo = re.search(r'<form[^>]*id="fine">(.*?)</form>', r.text, re.S).group(1)
    return {html.unescape(k): html.unescape(v) for k, v in re.findall(r'name="([^"]+)" value="([^"]*)"', pezzo)}


def test_autorizza_da_solo_non_emette_il_codice_e_il_telefono_si(giro):
    r = _autorizza(giro)
    assert r.status_code == 200 and not oauth._codes and _numero(r)
    assert "https://claude.ai" in r.headers["content-security-policy"]       # o Chrome ferma il rimando
    modulo = _modulo(r)
    giro.b.post("/authorize", data=modulo)
    assert not oauth._codes                                                  # non ancora confermato
    risposta, rs = _telefono(giro, _numero(r))
    assert risposta.json() == {"stato": "approvata"}
    assert rs[0]["cosa"] == "Collegare un connettore"
    assert "«Claude»" in rs[0]["dettaglio"] and "claude.ai" in rs[0]["dettaglio"] and "archive" in rs[0]["dettaglio"]
    r = giro.b.post("/authorize", data=modulo)
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert r.status_code == 302 and r.headers["location"].startswith(CB) and q["state"] == ["s&1"]
    assert list(oauth._codes) == q["code"] and oauth._codes[q["code"][0]]["permesso"] == "lettura"
    r = giro.b.post("/authorize", data=modulo)
    assert r.status_code == 200 and len(oauth._codes) == 1                   # una volta sola


@pytest.mark.parametrize("campo,valore", [
    ("concessione", "archive:scrittura"), ("state", "altro"), ("code_challenge", "d" * 43)])
def test_il_si_vale_solo_per_cio_che_si_e_visto(giro, campo, valore):
    r = _autorizza(giro)
    _telefono(giro, _numero(r))
    giro.b.post("/authorize", data={**_modulo(r), campo: valore})
    assert not oauth._codes


def test_il_si_di_un_client_non_passa_a_un_altro(giro):
    r = _autorizza(giro)
    _telefono(giro, _numero(r))
    altro = giro.b.post("/register", json={"client_name": "Claude", "redirect_uris": [CB]}).json()["client_id"]
    giro.b.post("/authorize", data={**_modulo(r), "client_id": altro})
    assert not oauth._codes


def test_il_si_per_entrare_non_collega_un_connettore(giro):
    r = giro.b.post("/admin/login", data={"email": "a@example.invalid", "password": "una-password-di-prova"})
    _telefono(giro, _numero(r))
    modulo = {**giro.q, "decision": "allow", "concessione": "archive:lettura", "azione": "fine",
              "csrf": _csrf(giro.b.get("/admin/accesso"))}
    giro.b.post("/authorize", data=modulo)
    assert not oauth._codes


def test_un_no_dal_telefono_non_collega(giro):
    r = _autorizza(giro)
    assert _telefono(giro, None)[0].json() == {"stato": "negata"}
    giro.b.post("/authorize", data=_modulo(r))
    assert not oauth._codes


def test_col_codice_d_emergenza_si_collega(giro):
    r = _autorizza(giro)
    _scrivi_codice(giro)
    giro.b.post("/authorize", data={**_modulo(r), "codice": "SBAGLIATO"})
    assert not oauth._codes
    giro.b.post("/authorize", data={**_modulo(r), "codice": CODICE})
    assert len(oauth._codes) == 1


def test_un_nome_con_dentro_un_modulo_non_esce_dal_suo_campo(giro):
    cid = giro.b.post("/register", json={"client_name": '"><form action=//evil>', "redirect_uris": [CB]}).json()["client_id"]
    giro.q["client_id"], giro.q["state"] = cid, '"><script>x'
    r = _autorizza(giro)
    assert "<form action=//evil" not in r.text and "<script>x" not in r.text and _modulo(r)["state"] == '"><script>x'


def test_spenta_si_autorizza_come_prima(giro, monkeypatch):
    monkeypatch.setattr(accesso, "accesa", lambda: False)
    assert _autorizza(giro).status_code == 302 and len(oauth._codes) == 1
