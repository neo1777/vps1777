"""Tappa 0 del login (04/12/2026): il consenso dice che cosa si concede davvero, e l'audit misura
che cosa i client dichiarano senza che NIENTE di ciò che scrivono entri nel registro com'è.

L'indirizzo di un connettore contiene il segreto del gateway. Un client può metterlo in
`resource`, e anche in `scope`: la prima stesura ripuliva lo scope a un alfabeto e lo scriveva,
cioè scriveva il segreto senza le barre (visto da chi l'ha riletta). Le prove qui sotto piantano
un segreto finto in tutti e due i posti e lo cercano nell'audit in ogni forma."""
from __future__ import annotations

import asyncio
import json
import re
from types import SimpleNamespace

import pytest

from app import admin, jwt_helpers
from app import audit as audit_mod
from app import oauth

BASE = "https://gateway.example.invalid"
SEGRETO = "0123456789abcdef" + "fedcba9876543210"          # finto, della forma di quelli veri
CONNETTORE = f"{BASE}/{SEGRETO}/archive/mcp"
PROPRIETARIO = "proprietario@example.invalid"


def _nessuna_traccia(eventi: list[dict]) -> None:
    """Il segreto non c'è in nessuna forma: intero, maiuscolo, senza separatori, a pezzi lunghi."""
    testo = json.dumps(eventi).lower()
    nudo = re.sub(r"[^a-z0-9]", "", testo)
    assert SEGRETO not in testo and SEGRETO not in nudo
    for i in range(0, len(SEGRETO) - 11):
        assert SEGRETO[i:i + 12] not in nudo, f"un pezzo del segreto è nell'audit: {SEGRETO[i:i + 12]}"


@pytest.fixture
def gateway(tmp_path, monkeypatch):
    impostazioni = SimpleNamespace(
        gateway_public_base=BASE, oauth_trusted_redirect_hosts=["claude.ai"],
        gateway_upstreams={"archive": "archive-mcp:8002", "nb1777": "nb1777-mcp:8001"},
        effective_signing_secret="s" * 48, effective_gateway_secret=SEGRETO,
        oauth_admin_cookie_lifetime=28800,
        oauth_access_token_lifetime=900, oauth_refresh_token_lifetime=2592000,
        audit_log_path=str(tmp_path / "audit.log"))
    for modulo in (oauth, admin, jwt_helpers):
        monkeypatch.setattr(modulo, "get_settings", lambda: impostazioni)
    eventi: list[dict] = []
    monkeypatch.setattr(oauth, "audit", eventi.append)
    monkeypatch.setattr(oauth, "_clients", {"c1": {"redirect_uris": ["https://claude.ai/cb"],
                                                   "client_name": "prova", "servizio": "archive",
                                                   "permesso": "scrittura"}})
    return eventi


@pytest.mark.parametrize("resource, forma", [
    (None, "assente"), ("", "assente"), (BASE, "radice"), (BASE + "/", "radice"),
    (CONNETTORE, "sotto-il-gateway"), ("https://altrove.example.invalid/" + SEGRETO, "altro"),
    (BASE + "x/finto", "altro"),
])
def test_del_resource_si_annota_la_forma_mai_il_valore(gateway, resource, forma):
    visto = oauth._che_cosa_chiede({} if resource is None else {"resource": resource})
    assert visto["resource"] == forma
    _nessuna_traccia([visto])


@pytest.mark.parametrize("scope, noti, altri, indirizzi", [
    (None, "", 0, 0),
    ("mcp:read mcp:write", "mcp:read mcp:write", 0, 0),
    ("openid  mcp:read\tmcp:read", "mcp:read openid", 0, 0),
    ("MCP:Read", "", 1, 0),                                  # il confronto è esatto: non è un nome noto
    ("mcp:read qualcosa-di-suo", "mcp:read", 1, 0),
    (CONNETTORE, "", 1, 1),                                  # lo scope a forma di indirizzo, col segreto
    (f"mcp:read {CONNETTORE} {SEGRETO}", "mcp:read", 2, 1),
    (SEGRETO.upper(), "", 1, 0),
    ("x" * 5000, "", 1, 0),
])
def test_dello_scope_si_scrivono_solo_i_nomi_noti_e_il_resto_si_conta(gateway, scope, noti, altri, indirizzi):
    visto = oauth._che_cosa_chiede({} if scope is None else {"scope": scope})
    assert (visto["scope"], visto["scope_altri"], visto["scope_indirizzi"]) == (noti, altri, indirizzi)
    assert set(visto["scope"].split()) <= oauth._SCOPE_NOTI
    _nessuna_traccia([visto])


def test_le_chiavi_della_misura_passano_dall_elenco_ammesso_dell_audit():
    """Una chiave non dichiarata l'audit la scrive senza valore: la misura non misurerebbe."""
    evento = {"event": "oauth_authorize_richiesta", "client_id": "c", "resource": "radice",
              "scope": "mcp:read", "scope_altri": 2, "scope_indirizzi": 1}
    assert audit_mod._redigi(evento) == evento


_QUERY = {"response_type": "code", "client_id": "c1", "redirect_uri": "https://claude.ai/cb",
          "code_challenge": "x" * 43, "code_challenge_method": "S256", "state": "s",
          "resource": CONNETTORE, "scope": f"mcp:read {CONNETTORE}"}


def _richiesta(cookie=None):
    return SimpleNamespace(method="GET", query_params=dict(_QUERY), cookies=cookie or {},
                           url=BASE + "/authorize")


def test_prima_del_login_authorize_non_scrive_niente_nell_audit(gateway):
    """Chi non è il proprietario non deve poter far crescere l'audit a colpi di GET."""
    risposta = asyncio.run(oauth.authorize(_richiesta()))
    assert risposta.status_code == 303 and gateway == []


def test_col_proprietario_dentro_authorize_annota_la_misura_senza_il_segreto(gateway, monkeypatch):
    monkeypatch.setattr(admin, "verify_admin_cookie", lambda _r: PROPRIETARIO)
    risposta = asyncio.run(oauth.authorize(_richiesta()))
    assert risposta.status_code == 200
    (evento,) = [e for e in gateway if e["event"] == "oauth_authorize_richiesta"]
    assert (evento["resource"], evento["scope"], evento["scope_altri"], evento["scope_indirizzi"]) == (
        "sotto-il-gateway", "mcp:read", 1, 1)
    _nessuna_traccia(gateway)


def test_lo_scambio_del_codice_annota_la_misura_senza_il_segreto(gateway, monkeypatch):
    import base64
    import hashlib
    import time
    verifier = "v" * 50
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    monkeypatch.setattr(oauth, "_codes", {"codice-buono": {
        "client_id": "c1", "redirect_uri": "https://claude.ai/cb", "sub": PROPRIETARIO,
        "servizio": "archive", "permesso": "scrittura", "code_challenge": challenge, "expires_at": int(time.time()) + 60}})
    form = {"grant_type": "authorization_code", "code": "codice-buono", "client_id": "c1",
            "redirect_uri": "https://claude.ai/cb", "code_verifier": verifier,
            "resource": CONNETTORE, "scope": CONNETTORE}
    risposta = oauth._grant_code(form)
    assert risposta.status_code == 200, risposta.body
    (evento,) = [e for e in gateway if e["event"] == "oauth_access_issued"]
    assert (evento["resource"], evento["scope"], evento["scope_altri"]) == ("sotto-il-gateway", "", 1)
    _nessuna_traccia(gateway)


def test_uno_scambio_rifiutato_non_scrive_la_misura(gateway):
    """Un POST a /token senza un codice buono non deve poter scrivere ciò che vuole nell'audit."""
    oauth._grant_code({"grant_type": "authorization_code", "code": "inventato", "client_id": "c1",
                       "redirect_uri": "https://claude.ai/cb", "code_verifier": "v" * 50,
                       "resource": CONNETTORE, "scope": CONNETTORE})
    assert not [e for e in gateway if "resource" in e or "scope" in e]
    _nessuna_traccia(gateway)


def test_il_consenso_non_mostra_piu_permessi_che_non_esistono(gateway):
    """La pagina diceva «ambiti richiesti: mcp:read, mcp:write», due permessi che nessuno scrive
    nel gettone né controlla. Dalla tappa 1 dice per quale servizio vale, e che lettura e
    scrittura vanno ancora insieme."""
    params = {"client_id": "c1", "redirect_uri": "https://claude.ai/cb", "code_challenge": "x" * 43,
              "code_challenge_method": "S256", "state": "s", "response_type": "code",
              "client_name": "prova"}
    testo = oauth._consent_page(PROPRIETARIO, params).body.decode("utf-8")
    assert "che cosa concedi" in testo and "archive:scrittura" in testo
    assert "tutti i connettori" not in testo
    assert "mcp:read" not in testo and "ambiti richiesti" not in testo


def test_anche_verso_claude_ai_la_pagina_dice_di_guardare_chi_ha_avviato_il_collegamento(gateway):
    """Un link di consenso preparato da un altro porta a una destinazione nota anche lui."""
    params = {"client_id": "c1", "redirect_uri": "https://claude.ai/cb", "code_challenge": "x" * 43,
              "code_challenge_method": "S256", "state": "s", "response_type": "code",
              "client_name": "prova"}
    testo = oauth._consent_page(PROPRIETARIO, params).body.decode("utf-8")
    assert "una destinazione nota. Autorizza solo se il collegamento l'hai appena avviato tu" in testo
    assert 'name="conferma_destinazione"' not in testo
    # l'avviso su Telegram parte a connettore già autorizzato: lì «Autorizza solo se…» non avrebbe senso
    assert "Autorizza" not in "".join(oauth._SPIEGA.values())


def test_la_sonda_del_segreto_sa_dire_di_no():
    """Com'era la prima stesura: lo scope ripulito a un alfabeto, cioè il segreto senza le barre."""
    ripulito = "".join(c for c in CONNETTORE.lower() if c in "abcdefghijklmnopqrstuvwxyz0123456789:_-. ")
    for sporco in ({"scope": ripulito}, {"scope": SEGRETO.upper()}, {"x": SEGRETO[3:20]},
                   {"scope": "-".join(SEGRETO[i:i + 4] for i in range(0, 32, 4))}):
        with pytest.raises(AssertionError):
            _nessuna_traccia([sporco])


def test_il_rinnovo_annota_la_misura_senza_il_segreto(gateway, monkeypatch):
    monkeypatch.setattr(oauth, "_revoked_refresh", set())
    monkeypatch.setattr(oauth, "_refresh_non_prima_di", 0.0)
    monkeypatch.setattr(oauth, "_save_revoked", lambda: True, raising=False)
    refresh = jwt_helpers.issue(typ="refresh", sub=PROPRIETARIO, aud="c1", ttl=600,
                                extra={"jti": "j1", "fam": "f1"})
    risposta = oauth._grant_refresh({"grant_type": "refresh_token", "refresh_token": refresh,
                                     "client_id": "c1", "resource": CONNETTORE,
                                     "scope": f"offline_access {CONNETTORE}"})
    assert risposta.status_code == 200, risposta.body
    (evento,) = [e for e in gateway if e["event"] == "oauth_refresh_rotated"]
    assert (evento["resource"], evento["scope"], evento["scope_altri"]) == ("sotto-il-gateway", "offline_access", 1)
    _nessuna_traccia(gateway)
