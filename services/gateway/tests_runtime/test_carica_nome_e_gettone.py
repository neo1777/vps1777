"""La rotta pubblica dei link di caricamento: da dove viene il nome del file, dove viaggia il gettone.

Provato sul vero il 30/11/2026: `curl -T file '<url>'` non manda il nome del file, e NotebookLM
riconosce un file dalla sua estensione. Con la barra in fondo (`'<url>/'`) curl lo aggiunge al
percorso: la rotta lo legge da lì. E il gettone passa a nb1777-mcp in un'intestazione, non nella
query, perché l'access-log di quel servizio scrive l'indirizzo intero.
"""
from __future__ import annotations

import asyncio
import json

import httpx
from starlette.requests import Request
from starlette.routing import Match

from app import carica, nlm_client, routes


def _richiesta(percorso: str, *, query: str = "", intestazioni: dict | None = None) -> Request:
    scope = {"type": "http", "method": "PUT", "path": percorso, "query_string": query.encode(),
             "headers": [(k.encode(), v.encode()) for k, v in (intestazioni or {}).items()],
             "client": ("192.0.2.7", 1234)}
    for rotta in routes.routes:
        esito, figlio = rotta.matches(scope)
        if esito == Match.FULL:
            scope.update(figlio)
            break
    else:
        raise AssertionError(f"nessuna rotta per PUT {percorso}")

    async def ricevi():
        return {"type": "http.request", "body": b"x", "more_body": False}
    return Request(scope, ricevi)


def _cattura(monkeypatch) -> list:
    visti: list = []

    async def finto(gettone, nome, corpo, lunghezza):
        visti.append((gettone, nome))
        return httpx.Response(200, json={"nome": nome, "source_id": "s"})
    monkeypatch.setattr(nlm_client, "carica", finto)
    monkeypatch.setattr(carica, "audit", lambda voce: None)
    monkeypatch.setattr(carica._LIMITE, "allow", lambda ip, ora: True)
    return visti


def test_il_nome_viene_dal_percorso_che_curl_scrive_da_se(monkeypatch):
    visti = _cattura(monkeypatch)
    r = asyncio.run(carica.carica(_richiesta("/carica/GETTONE/relazione%20finale.pdf")))
    assert r.status_code == 200 and visti == [("GETTONE", "relazione finale.pdf")]


def test_il_nome_viene_dalla_query_per_la_pagina_e_dall_intestazione(monkeypatch):
    visti = _cattura(monkeypatch)
    asyncio.run(carica.carica(_richiesta("/carica/G1", query="nome=appunti.md")))
    asyncio.run(carica.carica(_richiesta("/carica/G2", intestazioni={"x-nome-file": "foto.png"})))
    asyncio.run(carica.carica(_richiesta("/carica/G3")))
    assert visti == [("G1", "appunti.md"), ("G2", "foto.png"), ("G3", "file")]


def test_la_pagina_per_scegliere_il_file_sta_solo_sul_link_nudo():
    col_nome = [r for r in routes.routes if getattr(r, "path", "") == "/carica/{t}/{nome:path}"]
    assert len(col_nome) == 1 and "GET" not in col_nome[0].methods


def test_il_gettone_va_a_nb1777_in_un_intestazione_non_nella_query(monkeypatch):
    viste: list[httpx.Request] = []

    def risponde(richiesta: httpx.Request) -> httpx.Response:
        viste.append(richiesta)
        return httpx.Response(200, json={"nome": "a.txt"})
    vero = httpx.AsyncClient
    monkeypatch.setattr(nlm_client, "_base_and_headers",
                        lambda: ("http://nb1777:8003", {"x-vps1777-internal": "s"}))
    monkeypatch.setattr(nlm_client.httpx, "AsyncClient",
                        lambda **k: vero(transport=httpx.MockTransport(risponde), **k))
    r = asyncio.run(nlm_client.carica("GETTONE-SEGRETO", "a.txt", b"x", "1"))
    assert r.status_code == 200 and json.loads(r.content) == {"nome": "a.txt"}
    assert "GETTONE-SEGRETO" not in str(viste[0].url)
    assert viste[0].headers["x-carica-gettone"] == "GETTONE-SEGRETO"
    assert viste[0].url.params["nome"] == "a.txt"


# ── un gettone che non ha la forma di un gettone non parte verso nb1777-mcp (13/12/2026) ──
# Il gettone viaggia in un'intestazione. Misurato: con un «a capo» dentro, la libreria HTTP
# rifiuta l'intestazione e mette il VALORE nel testo dell'errore («Illegal header value
# b'…'»), che il gateway scrive nei registri: `/carica/<gettone buono>%0A` lasciava lì un
# gettone ancora valido, perché il rifiuto non lo consuma.

def _rifiuto(monkeypatch, percorso: str) -> tuple:
    visti = _cattura(monkeypatch)
    annotati: list = []
    monkeypatch.setattr(carica, "audit", annotati.append)
    r = asyncio.run(carica.carica(_richiesta(percorso)))
    return r, visti, annotati


def test_un_gettone_con_un_a_capo_non_parte_e_non_si_scrive(monkeypatch, caplog):
    import logging
    with caplog.at_level(logging.DEBUG):
        r, visti, annotati = _rifiuto(monkeypatch, "/carica/gettone-finto-buono\nx")
    assert visti == []                                   # nb1777-mcp non è stato chiamato
    assert r.status_code == 403 and json.loads(r.body)["error"] == "link_non_valido"
    assert "gettone-finto-buono" not in r.body.decode()
    assert "gettone-finto-buono" not in caplog.text
    assert "gettone-finto-buono" not in json.dumps(annotati)
    # il rifiuto si annota come ogni altro: chi guarda l'audit lo vede
    assert [(v["event"], v["status"], v["esito"]) for v in annotati] == [
        ("link_carica", 403, "rifiutato")]


def test_le_altre_forme_che_un_intestazione_non_porta(monkeypatch):
    for gettone in ("a\n", "a b", "a\rb", "caffè", "a\x00b", "a" * 129, "a.b", "a%41"):
        r, visti, _ = _rifiuto(monkeypatch, f"/carica/{gettone}")
        assert visti == [] and r.status_code == 403, repr(gettone)


def test_la_forma_di_un_gettone_vero_passa(monkeypatch):
    import secrets
    vero = secrets.token_urlsafe(24)                     # come lo conia nb1777-mcp
    for gettone in (vero, "A-Z_a-z0-9", "a" * 128):
        r, visti, _ = _rifiuto(monkeypatch, f"/carica/{gettone}")
        assert r.status_code == 200 and visti == [(gettone, "file")], repr(gettone)


def test_il_freno_viene_prima_della_forma(monkeypatch):
    # chi prova forme a raffica consuma il suo conto come chiunque altro
    _cattura(monkeypatch)
    monkeypatch.setattr(carica._LIMITE, "allow", lambda ip, ora: False)
    r = asyncio.run(carica.carica(_richiesta("/carica/a\nb")))
    assert r.status_code == 429
