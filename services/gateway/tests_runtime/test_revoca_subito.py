"""La revoca di un connettore vale subito (04/12/2026), coi moduli VERI.

`tests/test_proxy_check_bearer.py` prova il ramo del proxy con uno stub al posto di `oauth`. Qui
la strada intera: un gettone emesso davvero, il client tolto con `oauth.revoca_client` (la
funzione che chiama il pannello), e lo stesso gettone ripresentato al proxy."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app import jwt_helpers, oauth, proxy

PROPRIETARIO = "proprietario@example.invalid"


class _Req:
    def __init__(self, token: str):
        self.headers = {"authorization": f"Bearer {token}"}


@pytest.fixture
def gateway(tmp_path, monkeypatch):
    impostazioni = SimpleNamespace(
        oauth_required=True, oauth_allowed_emails=[PROPRIETARIO],
        gateway_public_base="https://gateway.example.invalid",
        effective_signing_secret="s" * 48, oauth_trusted_redirect_hosts=["claude.ai", "claude.com"], audit_log_path=str(tmp_path / "audit.log"))
    for modulo in (jwt_helpers, oauth, proxy):
        monkeypatch.setattr(modulo, "get_settings", lambda: impostazioni)
    eventi: list[dict] = []
    monkeypatch.setattr(oauth, "audit", eventi.append)
    monkeypatch.setattr(oauth, "_clients", {
        "client-a": {"redirect_uris": ["https://claude.ai/api/mcp/auth_callback"]},
        "client-b": {"redirect_uris": ["https://claude.ai/api/mcp/auth_callback"]}})
    return eventi


def _gettone(client_id: str) -> str:
    return jwt_helpers.issue(typ="access", sub=PROPRIETARIO, aud=client_id, ttl=900)


def test_revocato_il_connettore_il_suo_gettone_non_passa_e_l_altro_si(gateway):
    a, b = _gettone("client-a"), _gettone("client-b")
    assert proxy._check_bearer(_Req(a))[0] is True
    assert oauth.revoca_client("client-a", by=PROPRIETARIO) is True
    assert proxy._check_bearer(_Req(a)) == (False, "client_revoked", None)
    ok, errore, claims = proxy._check_bearer(_Req(b))
    assert ok is True and errore is None and claims["aud"] == "client-b"


def test_senza_elenco_dei_client_nessun_gettone_passa(gateway, monkeypatch):
    """L'elenco illeggibile all'avvio si carica vuoto: i gettoni già in giro non valgono più."""
    a = _gettone("client-a")
    monkeypatch.setattr(oauth, "_clients", {})
    assert proxy._check_bearer(_Req(a)) == (False, "client_revoked", None)
