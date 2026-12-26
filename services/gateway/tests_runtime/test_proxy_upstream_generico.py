"""Il proxy è generico: un upstream HTTP qualunque, non MCP, dietro lo stesso OAuth (10/10/2026).

Il 04/10 la verifica sul codice diceva «il proxy è agnostico al protocollo» e insieme
«nessun test fa passare dal proxy un upstream non MCP»: una frase vera nel codice ma non
provata. Serve alla candidatura NLnet Restack (vps1777 come gateway di autenticazione per
servizi self-hosted, MCP fra i casi d'uso): prima di dirlo, si misura.

Qui l'upstream è un echo (MockTransport) registrato come `echo`, l'OAuth è ACCESO come in
produzione, e il token è un access token vero firmato da `jwt_helpers`. Si prova che:
metodi e percorsi arbitrari passano con query e body intatti; senza Bearer o con un
soggetto non ammesso non passa niente; il Bearer non arriva all'upstream; `internal/`
resta chiuso; una risposta a pezzi arriva a pezzi.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from starlette.applications import Starlette
from starlette.routing import Route

from app import jwt_helpers, proxy

_SEGRETO = "s" * 32
_PROPRIETARIO = "neo@example.invalid"


@pytest.fixture
def banco(monkeypatch):
    impostazioni = SimpleNamespace(
        effective_gateway_secret=_SEGRETO, gateway_upstreams={"echo": "echo:9000"},
        oauth_required=True, oauth_allowed_emails=[_PROPRIETARIO],
        effective_signing_secret="k" * 64, gateway_public_base="https://gw.example.invalid")
    monkeypatch.setattr(proxy, "get_settings", lambda: impostazioni)
    monkeypatch.setattr(jwt_helpers, "get_settings", lambda: impostazioni)
    monkeypatch.setattr(proxy, "audit", lambda e: None)
    # dal 04/12/2026 il proxy chiede se il connettore del gettone esiste ancora
    monkeypatch.setattr(proxy, "client_registrato", lambda cid: cid == "client-di-prova")
    # e se vale per questo servizio (la funzione vera: test_un_connettore_un_servizio.py)
    monkeypatch.setattr(proxy, "servizio_concesso", lambda cid, servizio: True)
    # e con quale permesso: qui tutto (i limiti: test_permesso_del_connettore.py)
    monkeypatch.setattr(proxy, "permesso_del_client", lambda cid: "scrittura")
    visti: list[httpx.Request] = []
    vero = httpx.AsyncClient

    class _Pezzi(httpx.AsyncByteStream):
        # come l'upstream vero: il proxy legge la risposta in streaming (send(stream=True))
        def __init__(self, pezzi):
            self.pezzi = pezzi

        async def __aiter__(self):
            for p in self.pezzi:
                yield p

    def echo(req: httpx.Request) -> httpx.Response:
        visti.append(req)
        if req.url.path == "/a-pezzi":
            return httpx.Response(200, stream=_Pezzi((b"uno-", b"due-", b"tre")),
                                  headers={"content-type": "text/plain"})
        corpo = json.dumps({"metodo": req.method, "percorso": req.url.path,
                            "query": req.url.query.decode(), "corpo": req.content.decode()})
        return httpx.Response(200, stream=_Pezzi((corpo.encode(),)),
                              headers=[("content-type", "application/json"),
                                       *(("set-cookie", c) for c in req.headers.get("x-scrivi", "").split("|") if c),
                                       *((k, v) for k, v in req.headers.raw if k.lower() == b"x-nome")])

    monkeypatch.setattr(proxy.httpx, "AsyncClient",
                        lambda **kw: vero(transport=httpx.MockTransport(echo), **kw))
    app = Starlette(routes=[Route("/{secret}/{service}/{path:path}", proxy.proxy,
                                  methods=["GET", "POST", "PUT", "DELETE", "PATCH"])])

    def chiama(metodo, percorso, *, sub=_PROPRIETARIO, bearer=True, corpo=None, extra=None,
               grezzo=False):
        intestazioni = dict(extra or {})
        if bearer:
            tok = jwt_helpers.issue(typ="access", sub=sub, aud="client-di-prova", ttl=300)
            intestazioni["authorization"] = f"Bearer {tok}"

        async def _grezzo():
            # lo scope ASGI scritto a mano: il percorso arriva all'app com'è sul filo
            from urllib.parse import unquote
            crudo = f"/{_SEGRETO}/echo/{percorso}"
            scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                     "method": metodo, "scheme": "http", "path": unquote(crudo),
                     "raw_path": crudo.encode(), "query_string": b"", "root_path": "",
                     "headers": [(k.encode(), v.encode()) for k, v in intestazioni.items()],
                     "server": ("gw", 80), "client": ("127.0.0.1", 1)}
            esito = {}

            async def ricevi():
                return {"type": "http.request", "body": b"", "more_body": False}

            async def manda(m):
                if m["type"] == "http.response.start":
                    esito["status"] = m["status"]
            await app(scope, ricevi, manda)
            return SimpleNamespace(status_code=esito["status"])

        if grezzo:
            return asyncio.run(_grezzo())

        async def _go():
            async with vero(transport=httpx.ASGITransport(app=app), base_url="http://gw") as c:
                return await c.request(metodo, f"/{_SEGRETO}/echo/{percorso}",
                                       headers=intestazioni, content=corpo)
        return asyncio.run(_go())

    return chiama, visti


@pytest.mark.parametrize("metodo", ["GET", "POST", "PUT", "PATCH", "DELETE"])
def test_metodi_percorsi_query_e_corpo_passano_intatti(banco, metodo):
    chiama, visti = banco
    corpo = b'{"qualunque": "cosa", "non": "mcp"}' if metodo in {"POST", "PUT", "PATCH"} else None
    r = chiama(metodo, "v1/risorse/42?filtro=a&ordine=b", corpo=corpo)
    assert r.status_code == 200, r.text
    d = r.json()
    assert (d["metodo"], d["percorso"], d["query"]) == (metodo, "/v1/risorse/42", "filtro=a&ordine=b")
    assert d["corpo"] == (corpo.decode() if corpo else "")
    assert str(visti[-1].url).startswith("http://echo:9000/v1/risorse/42")


def test_senza_bearer_non_passa_niente(banco):
    chiama, visti = banco
    r = chiama("GET", "v1/risorse", bearer=False)
    assert r.status_code == 401 and r.json()["reason"] == "missing_bearer"
    assert visti == [], "l'upstream non deve vedere la richiesta"


def test_un_soggetto_non_ammesso_non_passa(banco):
    chiama, visti = banco
    r = chiama("GET", "v1/risorse", sub="altri@example.invalid")
    assert r.status_code == 401 and r.json()["reason"] == "subject_not_allowed"
    assert visti == []


def test_il_bearer_si_ferma_al_gateway(banco):
    chiama, visti = banco
    assert chiama("GET", "v1/risorse").status_code == 200
    assert "authorization" not in visti[-1].headers
    assert visti[-1].headers["host"] == "echo:9000"


def test_internal_resta_chiuso_anche_per_un_upstream_qualunque(banco):
    chiama, visti = banco
    assert chiama("GET", "internal/admin").status_code == 404
    assert visti == []


@pytest.mark.parametrize("percorso", [
    "x/../internal/nlm/profile", "x/%2e%2e/internal/nlm/profile", "./internal/nlm/profile",
    "%2e/internal/nlm/profile", "x/%252e%252e/internal/nlm/profile", "x/%2e%2e%2finternal/nlm/profile",
    "x/%252e%252e%255cinternal/nlm/profile", "/internal/nlm/profile",
    "a/b/../../internal", "v1/../risorse"])
def test_i_segmenti_a_punti_non_passano(banco, percorso):
    # giro di revisione del 21/11: httpx toglie `.` e `..` DOPO il controllo sul prefisso, e
    # `x/../internal/…` arrivava all'upstream come `/internal/…`. Si chiama l'app con il
    # percorso grezzo, perché un client HTTP lo normalizzerebbe prima di spedirlo.
    chiama, visti = banco
    assert chiama("GET", percorso, grezzo=True).status_code == 404
    assert visti == []


def test_l_header_interno_del_client_non_arriva_all_upstream(banco):
    chiama, visti = banco
    assert chiama("GET", "v1/risorse", extra={"x-vps1777-internal": _SEGRETO}).status_code == 200
    assert not [k for k in visti[-1].headers if k.lower().startswith("x-vps1777-")]


def test_un_percorso_che_non_e_un_url_da_400(banco):
    chiama, visti = banco
    assert chiama("GET", "a%00b", grezzo=True).status_code == 400
    assert visti == []


def test_una_risposta_a_pezzi_arriva_intera(banco):
    chiama, _ = banco
    r = chiama("GET", "a-pezzi")
    assert r.status_code == 200 and r.text == "uno-due-tre"


@pytest.mark.parametrize("arriva,passa", [
    ("vps1777_admin=segreto", None), ("suo=1; vps1777_admin=segreto; VPS1777_ATTESA=x; altro=2", "suo=1; altro=2"),
    ("suo=vps1777_admin", "suo=vps1777_admin")])
def test_i_cookie_del_gateway_non_arrivano_al_servizio_e_i_suoi_si(banco, arriva, passa):
    chiama, visti = banco
    assert chiama("GET", "v1/x", extra={"cookie": arriva}).status_code == 200
    assert visti[0].headers.get("cookie") == passa


def test_un_servizio_non_scrive_i_cookie_del_gateway(banco):
    chiama, _ = banco
    assert "set-cookie" not in chiama("GET", "v1/x", extra={"x-scrivi": "suo=1|vps1777_admin=falso; Path=/"}).headers
    assert chiama("GET", "v1/x", extra={"x-scrivi": "suo=1; Path=/"}).headers["set-cookie"] == "suo=1; Path=/"


def test_ogni_cookie_del_gateway_ha_il_nome_che_il_proxy_riconosce():
    """Un cookie nuovo del gateway con un altro nome passerebbe: si guardano le chiamate vere."""
    import re
    from pathlib import Path
    testo = {p.name: p.read_text(encoding="utf-8") for p in Path(proxy.__file__).parent.glob("*.py")}
    nomi = [n for t in testo.values() for n in re.findall(r"set_cookie\(\s*([A-Z_]+)", t)]
    assert len(nomi) == sum(t.count(".set_cookie(") for t in testo.values()) >= 2, "un nome non è una costante"
    for nome in nomi:
        (valore,) = {v for t in testo.values() for v in re.findall(rf'^{nome} = "([^"]+)"', t, re.M)}
        assert valore.startswith(proxy.COOKIE_NOSTRI), nome


def test_un_flusso_aperto_si_ferma_quando_il_connettore_viene_revocato(banco, monkeypatch):
    """Fino alla 0.98.44 il permesso si guardava solo all'ingresso: una risposta già aperta
    continuava a passare dopo la revoca. Qui il connettore sparisce dopo il primo pezzo."""
    chiama, _ = banco
    domande = []

    def registrato(cid):
        domande.append(cid)
        return len(domande) <= 3          # l'ingresso, dopo l'attesa del corpo, il primo pezzo; poi è revocato
    monkeypatch.setattr(proxy, "client_registrato", registrato)
    r = chiama("GET", "a-pezzi")
    assert r.status_code == 200 and r.text == "uno-"


def test_un_flusso_aperto_si_ferma_se_il_connettore_non_vale_piu_per_il_servizio(banco, monkeypatch):
    chiama, _ = banco
    domande = []

    def concesso(cid, servizio):
        domande.append(servizio)
        return len(domande) <= 4          # l'ingresso, dopo l'attesa del corpo e due pezzi
    monkeypatch.setattr(proxy, "servizio_concesso", concesso)
    assert chiama("GET", "a-pezzi").text == "uno-due-"
    assert set(domande) == {"echo"}


def test_revocato_mentre_il_gateway_aspetta_il_corpo_la_richiesta_non_parte(banco, monkeypatch):
    """Rilievo di un lettore esterno (04/12/2026). Il permesso si guardava all'arrivo delle
    intestazioni; poi il proxy aspetta il corpo, fino a due minuti, e inoltrava senza riguardare.
    Un client poteva aprire un POST, trattenere il corpo, e la richiesta partiva verso il
    servizio DOPO la revoca. Qui il connettore c'è all'ammissione e non c'è più dopo l'attesa."""
    chiama, visti = banco
    domande = []

    def registrato(cid):
        domande.append(cid)
        return len(domande) == 1          # sì all'ammissione, no quando il corpo è arrivato
    monkeypatch.setattr(proxy, "client_registrato", registrato)
    r = chiama("POST", "v1/risorse", corpo=b"{}")
    assert r.status_code == 401 and r.json()["reason"] == "client_revoked"
    assert visti == [] and len(domande) == 2


def test_dopo_ogni_attesa_il_proxy_riguarda_il_permesso_prima_di_inoltrare():
    """La regola, non il caso: in `proxy()` fra l'ammissione e l'inoltro non può restare
    un'attesa (`await`) senza un nuovo sguardo al permesso. Chi aggiunge un'attesa lì dentro
    (un'altra lettura, una coda) trova questa prova rossa."""
    import ast
    import inspect
    albero = ast.parse(inspect.getsource(proxy))
    (funzione,) = [n for n in albero.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "proxy"]
    inoltro = max(n.lineno for n in ast.walk(funzione)
                  if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_inoltra")
    attese = [n.lineno for n in ast.walk(funzione) if isinstance(n, ast.Await) and n.lineno < inoltro]
    sguardi = [n.lineno for n in ast.walk(funzione)
               if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_ancora_ammesso"]
    assert attese, "la prova non trova più l'attesa del corpo: va riletta"
    assert sguardi and max(attese) < max(sguardi) < inoltro


@pytest.mark.parametrize("valore", ["caff\u00e9".encode("latin-1"), "10 \u20ac".encode()])
def test_un_intestazione_non_ascii_passa_com_e_nei_due_versi(banco, valore):
    """26/12/2026: httpx codifica in ASCII le intestazioni date come testo, e una lettera accentata
    sollevava dentro il proxy: 500 invece della risposta. Al ritorno lo faceva Starlette con un simbolo
    fuori da latin-1. Ora i byte passano come sono arrivati."""
    chiama, visti = banco
    r = chiama("GET", "x", extra={"x-nome": valore})
    assert r.status_code == 200
    assert (b"x-nome", valore) in [(k.lower(), v) for k, v in visti[-1].headers.raw]
    assert (b"x-nome", valore) in [(k.lower(), v) for k, v in r.headers.raw]
