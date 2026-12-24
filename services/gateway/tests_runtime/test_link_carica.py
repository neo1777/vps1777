"""P15, seconda metà (10/10/2026): la rotta pubblica /carica/<gettone> del gateway.

Deps del lock: gateway vero, nb1777-mcp finto (MockTransport). Il gateway non ha il registro
dei gettoni: passa il file a nb1777 in streaming e ne riporta la risposta. Si prova la
pagina (CSP con nonce), il passaggio del corpo con nome e lunghezza, il rifiuto leggibile,
il tetto per IP e che /carica prende il tetto alto degli upload (quello vero lo mette nb1777).
"""
from __future__ import annotations

import asyncio

import httpx
from starlette.applications import Starlette
from starlette.routing import Route

from app import carica, nlm_client
from app.asgi_security import body_cap_for
from app.ratelimit import RateLimiter


def _app():
    return Starlette(routes=[Route("/carica/{t}", carica.carica, methods=["GET", "PUT", "POST"])])


def _banco(monkeypatch, risposta=(200, {"source_id": "s1", "nome": "doc.pdf", "bytes": 6})):
    visti = []
    audit = []
    vero = httpx.AsyncClient

    def nb1777(req: httpx.Request) -> httpx.Response:
        visti.append((req.method, req.url.path, dict(req.url.params), req.headers.get("content-length"),
                      req.read()))
        return httpx.Response(risposta[0], json=risposta[1])

    monkeypatch.setattr(nlm_client, "_base_and_headers",
                        lambda: ("http://nb1777:8003", {"x-vps1777-internal": "s"}))
    monkeypatch.setattr(nlm_client.httpx, "AsyncClient",
                        lambda **kw: vero(transport=httpx.MockTransport(nb1777), **kw))
    monkeypatch.setattr(carica, "audit", audit.append)
    monkeypatch.setattr(carica, "_LIMITE", RateLimiter(max_calls=20, window_s=300))

    def chiama(metodo, percorso, corpo=None):
        async def _go():
            async with vero(transport=httpx.ASGITransport(app=_app(), client=("203.0.113.9", 1)),
                            base_url="http://gw") as c:
                return await c.request(metodo, percorso, content=corpo)
        return asyncio.run(_go())
    return chiama, visti, audit


def test_la_pagina_ha_la_csp_col_nonce(monkeypatch):
    chiama, visti, _ = _banco(monkeypatch)
    r = chiama("GET", "/carica/abc")
    assert r.status_code == 200 and "Carica una fonte" in r.text
    csp = r.headers["content-security-policy"]
    nonce = csp.split("'nonce-")[1].split("'")[0]
    assert f'nonce="{nonce}"' in r.text and "default-src 'none'" in csp
    assert r.headers["cache-control"] == "no-store"
    assert visti == [], "la pagina non tocca nb1777 (e non consuma il link)"


def test_il_file_passa_a_nb1777_col_nome_e_la_lunghezza(monkeypatch):
    chiama, visti, audit = _banco(monkeypatch)
    r = chiama("PUT", "/carica/abc?nome=relazione%20finale.pdf", corpo=b"%PDF-1")
    assert r.status_code == 200 and r.json()["source_id"] == "s1"
    domanda, (metodo, percorso, params, lunghezza, corpo) = visti
    # prima si chiede, senza corpo e senza spendere il link; poi si manda
    assert domanda == ("GET", "/internal/nlm/carica", {"nome": "relazione finale.pdf"}, None, b"")
    assert (metodo, percorso) == ("PUT", "/internal/nlm/carica")
    assert params == {"nome": "relazione finale.pdf"}      # il gettone non sta più nella query
    assert lunghezza == "6" and corpo == b"%PDF-1"
    assert audit[0]["event"] == "link_carica" and audit[0]["esito"] == "ok"


def test_un_rifiuto_di_nb1777_torna_leggibile(monkeypatch):
    chiama, _, audit = _banco(monkeypatch, risposta=(403, {
        "error": "link_non_valido", "reason": "il link di caricamento non vale (già usato…)"}))
    r = chiama("POST", "/carica/abc?nome=a.txt", corpo=b"x")
    assert r.status_code == 403 and "già usato" in r.json()["reason"]
    assert audit[0]["esito"] == "rifiutato"


def test_su_un_rifiuto_il_corpo_non_si_tocca(monkeypatch):
    """Un gettone inventato non deve bastare a tenere aperta una richiesta: la risposta parte prima di
    leggere il corpo, che chi chiama può non mandare mai."""
    chiama, visti, _ = _banco(monkeypatch, risposta=(403, {"error": "link_non_valido", "reason": "no"}))
    letti = []

    async def corpo():
        letti.append(1)
        yield b"x"
    # l'ASGITransport legge il corpo solo quando l'app lo chiede
    assert chiama("PUT", "/carica/inventato?nome=a.txt", corpo=corpo()).status_code == 403
    assert letti == [] and [v[0] for v in visti] == ["GET"]


def test_il_ritmo_per_ip_ha_un_tetto(monkeypatch):
    chiama, visti, _ = _banco(monkeypatch)
    monkeypatch.setattr(carica, "_LIMITE", RateLimiter(max_calls=2, window_s=300))
    stati = [chiama("PUT", "/carica/abc", corpo=b"x").status_code for _ in range(3)]
    assert stati == [200, 200, 429] and [v[0] for v in visti] == ["GET", "PUT"] * 2


def test_carica_prende_il_tetto_degli_upload():
    assert body_cap_for("/carica/abc", default=1, upload=2) == 2
    assert body_cap_for("/caricatore", default=1, upload=2) == 1


def test_su_un_rifiuto_il_nome_scelto_da_chi_carica_non_entra_nell_audit(monkeypatch):
    """13/12/2026: chiunque può chiamare questa rotta, e il nome può essere il gettone scritto
    dopo la barra o un segreto qualunque. Di un nome rifiutato nell'audit va solo la lunghezza."""
    chiama, _, audit = _banco(monkeypatch, risposta=(403, {"error": "link_non_valido",
                                                         "reason": "non vale"}))
    nome = "gettone-finto-" + "abcdefghijklmnop"
    chiama("POST", f"/carica/abc?nome={nome}", corpo=b"x")
    assert audit[0]["name"] == f"<{len(nome)} caratteri>" and nome not in str(audit)


def test_su_un_caricamento_riuscito_si_annota_il_nome_ripulito_dal_servizio(monkeypatch):
    chiama, _, audit = _banco(monkeypatch)
    chiama("POST", "/carica/abc?nome=quello-di-chi-carica.pdf", corpo=b"x")
    assert audit[0]["name"] == "doc.pdf" and audit[0]["esito"] == "ok"


def test_un_rifiuto_che_rimanda_indietro_il_nome_non_lo_fa_entrare_nell_audit(monkeypatch):
    """Il nome si annota solo quando il servizio ACCETTA. Se un giorno il servizio a valle
    rimandasse il nome anche dentro un rifiuto, sarebbe di nuovo il testo di chi chiama."""
    nome = "gettone-finto-" + "abcdefghijklmnop"
    chiama, _, audit = _banco(monkeypatch, risposta=(403, {"error": "link_non_valido",
                                                         "reason": "non vale", "nome": nome}))
    chiama("POST", f"/carica/abc?nome={nome}", corpo=b"x")
    assert audit[0]["name"] == f"<{len(nome)} caratteri>" and nome not in str(audit)
