"""Il segreto del gateway non arriva nel registro di audit da nessuna rotta pubblica (13/12/2026).

È la prova che sarebbe stata rossa da ottobre. Monta le rotte VERE del gateway con le
impostazioni VERE (lette dall'ambiente) e l'audit VERO su un file temporaneo, poi manda da
anonimo il segreto in ogni posto dove un client può scriverlo: primo, secondo e ultimo pezzo
del percorso, la query, `resource`, `scope`, `state`, `client_id`, il nome di un link. Dopo
ogni richiesta rilegge il file intero.

Il caso da cui è nata: un client che collega un connettore chiede il documento di scoperta
sotto il percorso del connettore, `/.well-known/oauth-protected-resource/<segreto>/<servizio>/mcp`.
"""
from __future__ import annotations

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app import audit as audit_mod
from app import settings as settings_mod

BASE = "https://gateway.example.invalid"
SEGRETO = "0123456789abcdef" + "fedcba9876543210"          # finto
GETTONE = "gettone-finto-" + "abcdefghijklmnopqrstuvwxyz012345"   # un segreto che il gateway NON conosce


@pytest.fixture
def banco(tmp_path, monkeypatch):
    registro = tmp_path / "audit.jsonl"
    ambiente = {
        "GATEWAY_PUBLIC_BASE": BASE, "GATEWAY_SECRET": SEGRETO,
        "GATEWAY_UPSTREAMS": "archive=127.0.0.1:9,nb1777=127.0.0.1:9",
        "OAUTH_SIGNING_SECRET": "s" * 48, "OAUTH_REQUIRED": "true",
        "AUDIT_LOG_PATH": str(registro), "ONBOARDING_DIR": str(tmp_path / "onboarding"),
        "ARCHIVE_DB_DIR": str(tmp_path / "db"), "NLM_INTERNAL_BASE": "http://127.0.0.1:9",
    }
    for nome, valore in ambiente.items():
        monkeypatch.setenv(nome, valore)
    for nome in ("GATEWAY_SECRET_FILE", "OAUTH_SIGNING_SECRET_FILE", "OAUTH_PWD_HASH_FILE",
                 "TELEGRAM_BOT_TOKEN_FILE", "TELEGRAM_WEBAPP_SECRET_FILE",
                 "ARCHIVE_DESC_SECRET_FILE"):
        monkeypatch.delenv(nome, raising=False)
    settings_mod.get_settings.cache_clear()
    monkeypatch.setattr(audit_mod, "_write_failures", 0)
    monkeypatch.setattr(audit_mod, "_prossima_potatura_per_eta", float("inf"))
    from app.routes import routes
    cliente = TestClient(Starlette(routes=routes), raise_server_exceptions=False,
                         follow_redirects=False)
    yield cliente, registro
    settings_mod.get_settings.cache_clear()


def _scritto(registro) -> str:
    return registro.read_text(encoding="utf-8") if registro.exists() else ""


PERCORSI = [
    # il caso vero: la scoperta sotto il percorso del connettore
    f"/.well-known/oauth-protected-resource/{SEGRETO}/archive/mcp",
    f"/.well-known/oauth-protected-resource/{SEGRETO}/nb1777/mcp",
    f"/.well-known/oauth-authorization-server/{SEGRETO}/archive/mcp",
    # il segreto al secondo posto e più in là
    f"/x/{SEGRETO}", f"/x/{SEGRETO}/mcp", f"/x/y/{SEGRETO}", f"/x/y/z/{SEGRETO}/archive/mcp",
    # il segreto al posto giusto, verso un servizio che non c'è e verso un percorso interno
    f"/{SEGRETO}/{SEGRETO}/mcp", f"/{SEGRETO}/inventato/{SEGRETO}",
    f"/{SEGRETO}/archive/internal/{SEGRETO}", f"/x/y/internal/{SEGRETO}",
    # nella query
    f"/x/y?z={SEGRETO}", f"/health?x={SEGRETO}", f"/admin/login?next=/{SEGRETO}/archive/mcp",
    # i link firmati
    f"/scarica/{SEGRETO}", f"/scarica/nome?t={SEGRETO}", f"/carica/{SEGRETO}",
]


@pytest.mark.parametrize("percorso", PERCORSI)
def test_un_get_anonimo_col_segreto_fuori_posto_non_lo_lascia_nell_audit(banco, percorso):
    cliente, registro = banco
    cliente.get(percorso)
    assert SEGRETO not in _scritto(registro)


@pytest.mark.parametrize("percorso", [f"/carica/{SEGRETO}", f"/carica/x/{SEGRETO}",
                                      f"/x/{SEGRETO}/mcp", f"/{SEGRETO}/inventato"])
@pytest.mark.parametrize("metodo", ["post", "put"])
def test_una_scrittura_anonima_col_segreto_nel_percorso_non_lo_lascia_nell_audit(
        banco, percorso, metodo):
    cliente, registro = banco
    getattr(cliente, metodo)(percorso, content=b"x", headers={"x-nome-file": SEGRETO})
    assert SEGRETO not in _scritto(registro)


def test_authorize_con_il_segreto_in_ogni_parametro_non_lo_lascia_nell_audit(banco):
    cliente, registro = banco
    connettore = f"{BASE}/{SEGRETO}/archive/mcp"
    cliente.get("/authorize", params={
        "response_type": "code", "client_id": SEGRETO, "redirect_uri": connettore,
        "code_challenge": SEGRETO, "code_challenge_method": "S256", "state": SEGRETO,
        "scope": connettore, "resource": connettore})
    assert SEGRETO not in _scritto(registro)


@pytest.mark.parametrize("campi", [
    {"grant_type": "refresh_token", "client_id": SEGRETO, "refresh_token": SEGRETO},
    {"grant_type": "authorization_code", "client_id": SEGRETO, "code": SEGRETO,
     "code_verifier": SEGRETO, "redirect_uri": f"{BASE}/{SEGRETO}/archive/mcp",
     "resource": f"{BASE}/{SEGRETO}/archive/mcp"},
])
def test_token_con_il_segreto_in_ogni_campo_non_lo_lascia_nell_audit(banco, campi):
    cliente, registro = banco
    cliente.post("/token", data=campi)
    assert SEGRETO not in _scritto(registro)


def test_register_con_il_segreto_nei_campi_non_lo_lascia_nell_audit(banco):
    cliente, registro = banco
    cliente.post("/register", json={"client_name": SEGRETO,
                                    "redirect_uris": [f"https://claude.ai/{SEGRETO}"]})
    assert SEGRETO not in _scritto(registro)


@pytest.mark.parametrize("percorso", [
    f"/x/{GETTONE}/mcp", f"/{GETTONE}/y", f"/x/y/{GETTONE}", f"/scarica/{GETTONE}",
    f"/carica/{GETTONE}/", f"/{SEGRETO}/{GETTONE}/mcp"])
def test_nemmeno_un_segreto_che_il_gateway_non_conosce_resta_nell_audit(banco, percorso):
    """La redazione generale toglie i segreti NOTI. Il testo di chi chiama non deve entrare
    affatto: un gettone qualunque messo in un percorso rifiutato non si ritrova nel registro."""
    cliente, registro = banco
    cliente.get(percorso)
    assert GETTONE not in _scritto(registro)


def test_il_rifiuto_resta_annotato_con_la_forma_del_percorso(banco):
    """Togliere il testo non deve togliere il fatto: il rifiuto si vede ancora, con quanto basta
    per capire che cosa è arrivato."""
    cliente, registro = banco
    cliente.get(f"/.well-known/oauth-protected-resource/{SEGRETO}/archive/mcp")
    scritto = _scritto(registro)
    assert '"event": "proxy_secret_mismatch"' in scritto and ".well-known" in scritto
