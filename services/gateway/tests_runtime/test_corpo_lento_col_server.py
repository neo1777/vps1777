"""Cento richieste col corpo che non arriva, contro uvicorn vero coi suoi limiti (24/12/2026). Prima della cura
bastavano a dare 503 a tutti, `/health` compreso, finché chi le teneva aperte voleva. Tempi accorciati."""
from __future__ import annotations

import asyncio
import contextlib
import socket
import time

import uvicorn

from starlette.applications import Starlette
from starlette.routing import Route

from app import asgi_security, carica, nlm_client
from app.asgi_security import BodyCapASGI
from app.ratelimit import RateLimiter


async def _app(scope, receive, send):
    if scope["type"] != "http":
        return
    if scope["path"] == "/token":
        while (await receive()).get("more_body"):
            pass
    await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"2")]})
    await send({"type": "http.response.body", "body": b"ok"})


async def _chiedi(porta, metodo, path, corpo=b"", promessi=None, ip="198.51.100.9"):
    r, w = await asyncio.open_connection("127.0.0.1", porta)
    w.write(f"{metodo} {path} HTTP/1.1\r\nHost: x\r\nX-Forwarded-For: {ip}\r\nContent-Length: "
            f"{len(corpo) if promessi is None else promessi}\r\n\r\n".encode() + corpo)
    await w.drain()
    return r, w


async def _fino_alla_chiusura(r) -> None:
    """Il server chiude entro cinque secondi. Un byte mandato dopo la chiusura fa dire al sistema «connessione
    azzerata» invece di «finita»: chiusa è chiusa (27/12/2026, un rosso su quattro giri a macchina carica)."""
    with contextlib.suppress(ConnectionResetError):
        await asyncio.wait_for(r.read(), 5)


async def _stato(r):
    return (await asyncio.wait_for(r.readline(), 5)).split(b" ")[1]


def test_cento_richieste_lente_non_spengono_il_gateway(monkeypatch):
    monkeypatch.setattr(asgi_security, "CORPO_ENTRO_S", 1.5)
    monkeypatch.setattr(asgi_security, "_RESTO_S", 0.5)
    monkeypatch.setattr(asgi_security, "_lente", {})

    async def giro():
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        porta = s.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(BodyCapASGI(_app), log_level="error", lifespan="off", proxy_headers=True,
                                               forwarded_allow_ips="127.0.0.1", limit_concurrency=100))
        corsa = asyncio.create_task(server.serve(sockets=[s]))
        while not server.started:
            await asyncio.sleep(0.02)
        lente = [await _chiedi(porta, "POST", ("/token", "/altrove")[i % 2], b"g", 500) for i in range(100)]
        await asyncio.sleep(1.0)                    # la coda di mezzo secondo di chi risponde senza leggere
        r, w = await _chiedi(porta, "GET", "/health")
        assert await _stato(r) == b"200"
        r, w = await _chiedi(porta, "POST", "/token", b"grant")
        assert await _stato(r) == b"200"
        stati = [await _stato(r) for r, _ in lente]
        await asyncio.gather(*(_fino_alla_chiusura(r) for r, _ in lente))     # tutte chiuse dal server
        # Quante per tipo dipende da quanto corre la macchina: l'ultima può trovare le altre 99 ancora aperte e
        # ricevere il 503 di uvicorn. Conta che nessuna resti appesa e che ad aspettare siano poche.
        assert set(stati) <= {b"200", b"408", b"503"} and stati.count(b"200") > 0
        assert stati.count(b"408") <= asgi_security.LENTE_PER_SORGENTE
        server.should_exit = server.force_exit = True
        await corsa
    asyncio.run(giro())


async def _nb1777_che_rifiuta(scope, receive, send):
    """Come quello vero con un gettone inventato: risponde 403 senza leggere il corpo."""
    if scope["type"] == "http":
        await send({"type": "http.response.start", "status": 403, "headers": [(b"content-length", b"2")]})
        await send({"type": "http.response.body", "body": b"{}"})


def test_un_link_inventato_non_tiene_aperto_un_caricamento_a_gocce(monkeypatch):
    """Il rifiuto di nb1777-mcp non arrivava finché il corpo non era finito, perché httpx legge la risposta
    dopo aver mandato tutto: bastava un gettone inventato. Due server veri, uno dietro l'altro."""
    monkeypatch.setattr(carica, "audit", lambda e: None)
    monkeypatch.setattr(asgi_security, "_RESTO_S", 0.5)
    monkeypatch.setattr(carica, "_LIMITE", RateLimiter(50, 300))

    async def giro():
        def accendi(app):
            s = socket.socket()
            s.bind(("127.0.0.1", 0))
            u = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off"))
            return u, asyncio.create_task(u.serve(sockets=[s])), s.getsockname()[1]
        dietro, c1, p1 = accendi(_nb1777_che_rifiuta)
        monkeypatch.setattr(nlm_client, "_base_and_headers", lambda: (f"http://127.0.0.1:{p1}", {}))
        davanti, c2, p2 = accendi(BodyCapASGI(Starlette(routes=[Route("/carica/{t}", carica.carica, methods=["PUT"])])))
        while not (dietro.started and davanti.started):
            await asyncio.sleep(0.02)
        r, w = await _chiedi(p2, "PUT", "/carica/inventato?nome=a.pdf", b"x", 5000)

        async def gocce():
            while True:
                await asyncio.sleep(0.2)
                w.write(b"x")
        g = asyncio.create_task(gocce())
        da = time.monotonic()
        stato = await _stato(r)
        await _fino_alla_chiusura(r)
        g.cancel()
        for u, c in ((davanti, c2), (dietro, c1)):
            u.should_exit = u.force_exit = True
            await c
        return stato, time.monotonic() - da
    stato, durata = asyncio.run(giro())
    assert stato == b"403" and durata < 8
