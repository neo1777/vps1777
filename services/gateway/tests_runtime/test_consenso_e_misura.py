"""Tappa 0 del login (04/12/2026): il consenso dice che cosa si concede davvero, e l'audit misura
che cosa i client dichiarano senza mai scrivere l'indirizzo che contiene il segreto."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from app import audit as audit_mod
from app import oauth

BASE = "https://gateway.example.invalid"
SEGRETO = "segreto-" + "del-gateway-0123456789"
CONNETTORE = f"{BASE}/{SEGRETO}/archive/mcp"


@pytest.fixture
def gateway(monkeypatch):
    impostazioni = SimpleNamespace(gateway_public_base=BASE, oauth_trusted_redirect_hosts=["claude.ai"])
    monkeypatch.setattr(oauth, "get_settings", lambda: impostazioni)
    eventi: list[dict] = []
    monkeypatch.setattr(oauth, "audit", eventi.append)
    return eventi


@pytest.mark.parametrize("resource, forma", [
    (None, "assente"), ("", "assente"), (BASE, "radice"), (BASE + "/", "radice"),
    (CONNETTORE, "sotto-il-gateway"), ("https://altrove.example.invalid/mcp", "altro"),
    (BASE + "x/finto", "altro"),
])
def test_del_resource_si_annota_la_forma_mai_il_valore(gateway, resource, forma):
    params = {} if resource is None else {"resource": resource}
    visto = oauth._che_cosa_chiede(params)
    assert visto["resource"] == forma
    assert SEGRETO not in json.dumps(visto)


@pytest.mark.parametrize("scope, pulito, presente", [
    (None, "", False), ("mcp:read mcp:write", "mcp:read mcp:write", True),
    ("MCP:Read", "mcp:read", True), ("a<script>b\n\"c", "ascriptbc", True),
    ("x" * 300, "x" * 80, True), (CONNETTORE, None, True),
])
def test_dello_scope_si_annota_un_testo_stretto_e_corto(gateway, scope, pulito, presente):
    visto = oauth._che_cosa_chiede({} if scope is None else {"scope": scope})
    assert visto["scope_presente"] is presente and len(visto["scope"]) <= 80
    assert set(visto["scope"]) <= oauth._SCOPE_AMMESSO
    if pulito is not None:
        assert visto["scope"] == pulito


def test_le_chiavi_della_misura_passano_dall_elenco_ammesso_dell_audit():
    """Una chiave non dichiarata l'audit la scrive senza valore: la misura non misurerebbe."""
    evento = {"event": "oauth_authorize_richiesta", "client_id": "c", "resource": "radice",
              "scope": "mcp:read", "scope_presente": True, "grant_type": "refresh_token"}
    assert audit_mod._redigi(evento) == evento


def test_authorize_annota_che_cosa_chiede_il_client_senza_il_segreto(gateway, monkeypatch):
    monkeypatch.setattr(oauth, "_clients", {"c1": {"redirect_uris": ["https://claude.ai/cb"], "client_name": "prova"}})
    query = {"response_type": "code", "client_id": "c1", "redirect_uri": "https://claude.ai/cb",
             "code_challenge": "x" * 43, "code_challenge_method": "S256", "state": "s",
             "resource": CONNETTORE, "scope": "mcp:read"}
    richiesta = SimpleNamespace(method="GET", query_params=query, cookies={}, url=BASE + "/authorize")
    risposta = asyncio.run(oauth.authorize(richiesta))
    assert risposta.status_code == 303                      # nessuna sessione: va al login
    (evento,) = [e for e in gateway if e["event"] == "oauth_authorize_richiesta"]
    assert (evento["resource"], evento["scope"], evento["scope_presente"]) == ("sotto-il-gateway", "mcp:read", True)
    assert SEGRETO not in json.dumps(gateway)


def test_il_consenso_non_mostra_piu_permessi_che_non_esistono(gateway, monkeypatch):
    """La pagina diceva «ambiti richiesti: mcp:read, mcp:write», due permessi che nessuno scrive
    nel gettone né controlla. Ora dice che cosa si concede oggi: tutto."""
    from app import admin, jwt_helpers
    firma = SimpleNamespace(gateway_public_base=BASE, effective_signing_secret="s" * 48, oauth_admin_cookie_lifetime=28800,
                            oauth_trusted_redirect_hosts=["claude.ai"])
    for modulo in (admin, jwt_helpers, oauth):
        monkeypatch.setattr(modulo, "get_settings", lambda: firma)
    params = {"client_id": "c1", "redirect_uri": "https://claude.ai/cb", "code_challenge": "x" * 43,
              "code_challenge_method": "S256", "state": "s", "response_type": "code",
              "client_name": "prova"}
    pagina = oauth._consent_page("proprietario@example.invalid", params)
    testo = pagina.body.decode("utf-8")
    assert "che cosa concedi" in testo and "tutti i connettori di questa macchina" in testo
    assert "mcp:read" not in testo and "ambiti richiesti" not in testo
