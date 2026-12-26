"""Un profilo NotebookLM rovinato dà 400 e lascia intatto quello buono.

Rotta vera e `install_profile` vero; nessun finto. Fino al 26/12/2026 un caricamento interrotto a metà
sollevava EOFError, e byte rovinati zlib.error: nessuno dei due è un `tarfile.TarError`, e la rotta
rispondeva 500. Lo stesso percorso usato come file e come cartella dava «write_failed», cioè la colpa al disco."""
from __future__ import annotations

import asyncio
import io
import json
import os
import tarfile
import uuid

from starlette.requests import Request

from app import server
from app.settings import get_settings


def _tar(file: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for nome, dati in file.items():
            info = tarfile.TarInfo(nome)
            info.size = len(dati)
            tar.addfile(info, io.BytesIO(dati))
    return buf.getvalue()


def test_un_tar_gz_rovinato_e_400_e_il_buono_resta(tmp_path, monkeypatch):
    segreto = "seg-" + uuid.uuid4().hex
    casa = tmp_path / "nlm-home"
    monkeypatch.setenv("NLM_HOME", str(casa))
    monkeypatch.setenv("GATEWAY_SECRET", segreto)
    get_settings.cache_clear()

    def installa(corpo: bytes) -> int:
        async def ricevi():
            return {"type": "http.request", "body": corpo, "more_body": False}

        richiesta = Request({"type": "http", "method": "POST", "path": "/internal/nlm/profile",
                             "headers": [(b"x-vps1777-internal", segreto.encode())],
                             "query_string": b""}, ricevi)
        return asyncio.run(server.internal_nlm_profile(richiesta)).status_code

    try:
        buono = json.dumps([uuid.uuid4().hex]).encode()
        assert installa(_tar({"profiles/default/cookies.json": buono})) == 200
        intero = _tar({"profiles/default/cookies.json": b"[]",
                       "profiles/default/grosso.bin": os.urandom(200_000)})
        rovinato = bytearray(intero)
        rovinato[len(intero) // 2:len(intero) // 2 + 64] = b"\xff" * 64
        doppio = _tar({"profiles/default/x": b"file", "profiles/default/x/y": b"dentro"})
        assert [installa(c) for c in (intero[: len(intero) // 2], bytes(rovinato), doppio)] == [400, 400, 400]
        assert (casa / "profiles/default/cookies.json").read_bytes() == buono
    finally:
        get_settings.cache_clear()
