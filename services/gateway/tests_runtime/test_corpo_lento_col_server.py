"""Cento richieste col corpo che non arriva, contro uvicorn vero coi suoi limiti (24/12/2026). Prima della cura
bastavano a dare 503 a tutti, `/health` compreso, finché chi le teneva aperte voleva. Tempi accorciati."""
from __future__ import annotations

import asyncio
import socket

import uvicorn

from app import asgi_security
from app.asgi_security import BodyCapASGI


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


async def _stato(r):
    return (await asyncio.wait_for(r.readline(), 5)).split(b" ")[1]


def test_cento_richieste_lente_non_spengono_il_gateway(monkeypatch):
    monkeypatch.setattr(asgi_security, "CORPO_ENTRO_S", 1.5)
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
        await asyncio.gather(*(asyncio.wait_for(r.read(), 5) for r, _ in lente))     # tutte chiuse dal server
        assert {x: stati.count(x) for x in set(stati)} == {b"408": 8, b"503": 42, b"200": 50}
        server.should_exit = server.force_exit = True
        await corsa
    asyncio.run(giro())
