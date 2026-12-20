"""Le tre chiamate del bot a nb1777-mcp passano dal gateway (H117, 20/12/2026).

Da dove nasce: la #782 (0.98.54) ha messo il bot sulla rete del solo gateway, ma il bot chiamava ancora
nb1777-mcp per nome. In produzione il nome non si risolveva più: le notifiche di nb1777 restavano in coda,
`/start` diceva sempre «Auth NotebookLM mancante» e il bottone «✓ Fatto» falliva. Il collaudo del 20/12 era
senza bot, e nessuna prova guardava chi chiama chi.

Che cosa tengono ferme queste prove, con le rotte vere e un nb1777 finto:
  · ogni rotta arriva alla SUA destinazione, col segreto interno, e restituisce ciò che nb1777 risponde;
  · da un indirizzo pubblico, o senza il segreto giusto, è un 404 e a nb1777 non parte niente;
  · un percorso che non è uno dei tre (il profilo Google, gli artefatti) non arriva a nb1777;
  · un corpo oltre il tetto non parte; nb1777 giù è un 502, non un 500.
"""
from __future__ import annotations

import httpx
import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app import audit as audit_mod
from app import routes as routes_mod
from app import settings as settings_mod

SEGRETO = "0123456789abcdef" + "fedcba9876543210"          # finto
NB1777 = "http://nb1777-mcp.example.invalid:8003"


@pytest.fixture
def banco(tmp_path, monkeypatch):
    ambiente = {
        "GATEWAY_PUBLIC_BASE": "https://gateway.example.invalid", "GATEWAY_SECRET": SEGRETO,
        "GATEWAY_UPSTREAMS": "archive=127.0.0.1:9,nb1777=127.0.0.1:9",
        "OAUTH_SIGNING_SECRET": "s" * 48, "AUDIT_LOG_PATH": str(tmp_path / "audit.jsonl"),
        "ONBOARDING_DIR": str(tmp_path / "onboarding"), "ARCHIVE_DB_DIR": str(tmp_path / "db"),
        "NLM_INTERNAL_BASE": NB1777 + "/",
    }
    for nome, valore in ambiente.items():
        monkeypatch.setenv(nome, valore)
    for nome in ("GATEWAY_SECRET_FILE", "OAUTH_SIGNING_SECRET_FILE", "OAUTH_PWD_HASH_FILE",
                 "TELEGRAM_BOT_TOKEN_FILE", "TELEGRAM_WEBAPP_SECRET_FILE", "ARCHIVE_DESC_SECRET_FILE"):
        monkeypatch.delenv(nome, raising=False)
    settings_mod.get_settings.cache_clear()
    monkeypatch.setattr(audit_mod, "_finestra_anonimi", {})
    monkeypatch.setattr(audit_mod, "_prossima_potatura_per_eta", float("inf"))

    stato: dict = {"viste": [], "fa": lambda req: httpx.Response(200, json={"ok": True})}
    vero = httpx.AsyncClient

    def gestisci(req: httpx.Request) -> httpx.Response:
        stato["viste"].append(req)
        return stato["fa"](req)

    monkeypatch.setattr(routes_mod.httpx, "AsyncClient",
                        lambda **kw: vero(transport=httpx.MockTransport(gestisci), **kw))
    app = Starlette(routes=routes_mod.routes)
    stato["dentro"] = TestClient(app, raise_server_exceptions=False, client=("172.18.0.5", 40000))
    stato["fuori"] = TestClient(app, raise_server_exceptions=False, client=("1.1.1.1", 40000))  # pubblico: per Python i 203.0.113.x sono «privati»
    yield stato
    settings_mod.get_settings.cache_clear()


TRE = [("get", "/internal/nb1777/nlm/status", "/internal/nlm/status"),
       ("get", "/internal/nb1777/notifications", "/internal/notifications"),
       ("post", "/internal/nb1777/canonico/ack", "/internal/canonico/ack")]


@pytest.mark.parametrize("metodo,percorso,destinazione", TRE)
def test_ogni_rotta_arriva_alla_sua_destinazione_col_segreto(banco, metodo, percorso, destinazione):
    banco["fa"] = lambda req: httpx.Response(200, json={"items": [{"text": "ciao"}]})
    kw = {"json": {"version": "2.6"}} if metodo == "post" else {}
    r = getattr(banco["dentro"], metodo)(percorso, headers={"x-vps1777-internal": SEGRETO}, **kw)
    assert r.status_code == 200 and r.json() == {"items": [{"text": "ciao"}]}
    [req] = banco["viste"]
    assert str(req.url) == NB1777 + destinazione
    assert req.method == metodo.upper()
    assert req.headers["x-vps1777-internal"] == SEGRETO
    if metodo == "post":
        assert req.content == b'{"version":"2.6"}'


@pytest.mark.parametrize("metodo,percorso,destinazione", TRE)
@pytest.mark.parametrize("chi,segreto", [("fuori", SEGRETO), ("dentro", "sbagliato"), ("dentro", "")])
def test_da_fuori_o_senza_segreto_e_404_e_non_parte_niente(banco, metodo, percorso, destinazione, chi, segreto):
    r = getattr(banco[chi], metodo)(percorso, headers={"x-vps1777-internal": segreto})
    assert r.status_code == 404
    assert banco["viste"] == []


@pytest.mark.parametrize("percorso", ["/internal/nb1777/nlm/profile", "/internal/nb1777/nlm/artifacts",
                                      "/internal/nb1777/nlm/link", "/internal/nb1777/../nlm/profile"])
def test_un_percorso_che_non_e_dei_tre_non_arriva_a_nb1777(banco, percorso):
    banco["dentro"].get(percorso, headers={"x-vps1777-internal": SEGRETO})
    assert banco["viste"] == []


def test_un_corpo_oltre_il_tetto_non_parte(banco):
    r = banco["dentro"].post("/internal/nb1777/canonico/ack", headers={"x-vps1777-internal": SEGRETO},
                             content=b"x" * (routes_mod._NB1777_TETTO_CORPO + 1))
    assert r.status_code == 413
    assert banco["viste"] == []


def test_nb1777_giu_e_un_502_non_un_500(banco):
    def giu(req):
        raise httpx.ConnectError("rifiutata", request=req)
    banco["fa"] = giu
    r = banco["dentro"].get("/internal/nb1777/notifications", headers={"x-vps1777-internal": SEGRETO})
    assert r.status_code == 502 and r.json() == {"error": "nb1777_unreachable"}


def test_la_risposta_di_nb1777_passa_col_suo_codice(banco):
    banco["fa"] = lambda req: httpx.Response(400, json={"error": "missing_version"})
    r = banco["dentro"].post("/internal/nb1777/canonico/ack", headers={"x-vps1777-internal": SEGRETO},
                             json={})
    assert r.status_code == 400 and r.json() == {"error": "missing_version"}
