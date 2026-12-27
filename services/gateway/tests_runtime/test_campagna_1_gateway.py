"""Due guasti della prima campagna alla cieca (12/2026) nel gateway che nessuna prova vedeva.

Gli identificativi sono quelli di `security/campagne/2026-12-elenco.yml`. Vuole le dipendenze del gateway."""
from __future__ import annotations

import ast
import base64
import hashlib
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("starlette")
from starlette.responses import Response  # noqa: E402

from app import admin, jwt_helpers, oauth  # noqa: E402

APP = Path(__file__).resolve().parents[1] / "app"


@pytest.fixture
def impostazioni(tmp_path, monkeypatch):
    s = SimpleNamespace(
        gateway_public_base="https://gw.example.invalid", effective_signing_secret="s" * 48, admin_email="a@example.invalid",
        effective_gateway_secret="g" * 32, oauth_admin_cookie_lifetime=600, oauth_access_token_lifetime=900,
        oauth_refresh_token_lifetime=2592000, oauth_trusted_redirect_hosts=["claude.ai"],
        gateway_upstreams={"archive": "archive-mcp:8002"}, audit_log_path=str(tmp_path / "audit.log"))
    for modulo in (oauth, admin, jwt_helpers):
        monkeypatch.setattr(modulo, "get_settings", lambda: s)
    monkeypatch.setattr(admin, "_impronta_password", lambda: "x")
    return s


def test_nessun_biscotto_del_gateway_si_legge_da_uno_script(impostazioni):
    """G-a91129 (sessione esposta a script): la sessione del pannello, e ogni altro biscotto, sono HttpOnly."""
    r = Response()
    admin._set_admin_cookie(r, "a@example.invalid")
    assert "httponly" in r.headers["set-cookie"].lower()
    messi = {(f.name, n.lineno): next((ast.literal_eval(k.value) for k in n.keywords if k.arg == "httponly"), None)
             for f in APP.glob("*.py") for n in ast.walk(ast.parse(f.read_text(encoding="utf-8")))
             if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "set_cookie"}
    assert len(messi) >= 3 and set(messi.values()) == {True}, messi


@pytest.mark.parametrize("dove, atteso", [("https://claude.ai/cb", 200), ("https://altrove.example.invalid/cb", 400), ("", 400)])
def test_il_codice_vale_solo_per_la_destinazione_a_cui_e_stato_dato(impostazioni, monkeypatch, dove, atteso):
    """G-1bb75a (codice non legato alla destinazione): lo scambio ripete il `redirect_uri` del consenso, o si rifiuta."""
    verificatore = "v" * 50
    sfida = base64.urlsafe_b64encode(hashlib.sha256(verificatore.encode()).digest()).rstrip(b"=").decode()
    monkeypatch.setattr(oauth, "audit", lambda e: None)
    monkeypatch.setattr(oauth, "_clients", {"c1": {"redirect_uris": ["https://claude.ai/cb"], "client_name": "n",
                                                   "servizio": "archive", "permesso": "lettura"}})
    monkeypatch.setattr(oauth, "_codes", {"codice": {
        "client_id": "c1", "redirect_uri": "https://claude.ai/cb", "sub": "a@example.invalid", "servizio": "archive",
        "permesso": "lettura", "code_challenge": sfida, "expires_at": int(time.time()) + 60}})
    r = oauth._grant_code({"grant_type": "authorization_code", "code": "codice", "client_id": "c1",
                           "redirect_uri": dove, "code_verifier": verificatore})
    assert r.status_code == atteso, r.body
