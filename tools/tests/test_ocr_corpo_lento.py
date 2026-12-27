"""L'OCR prende un posto prima di leggere il corpo: il corpo deve arrivare tutto entro un tempo, non solo non fermarsi.

Il servizio vero, su una porta del PC, con un client che manda un byte alla volta."""
from __future__ import annotations

import importlib.util
import socket
import threading
import time
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location("ocr_main", Path(__file__).resolve().parents[2] / "services/ocr/app/__main__.py")
ocr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ocr)


@pytest.fixture
def porta(monkeypatch):
    monkeypatch.setattr(ocr, "CORPO_ENTRO_S", 0.6)
    monkeypatch.setattr(ocr, "_POSTI", threading.BoundedSemaphore(1))
    monkeypatch.setattr(ocr, "ocr_bytes", lambda raw: (200, b"letti %d" % len(raw)))
    gestore = next(c for c in vars(ocr).values() if isinstance(c, type) and issubclass(c, ocr.BaseHTTPRequestHandler)
                   and c is not ocr.BaseHTTPRequestHandler)
    server = ocr.ThreadingHTTPServer(("127.0.0.1", 0), gestore)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def _apri(porta: int, corpo: bytes, promessi: int) -> socket.socket:
    s = socket.create_connection(("127.0.0.1", porta), timeout=10)
    s.sendall(b"POST /ocr HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n" % promessi + corpo)
    return s


def test_un_corpo_a_gocce_libera_il_posto(porta):
    lento = _apri(porta, b"x", 5000)
    basta = threading.Event()

    def gocce():
        while not basta.wait(0.05):
            try:
                lento.sendall(b"x")
            except OSError:
                return
    threading.Thread(target=gocce, daemon=True).start()
    time.sleep(0.1)
    da = time.monotonic()
    risposta = _apri(porta, b"y" * 100_000, 100_000).recv(4096)       # aspetta il posto, che è uno solo
    basta.set()
    assert b"200" in risposta.split(b"\r\n")[0] and time.monotonic() - da < 5
