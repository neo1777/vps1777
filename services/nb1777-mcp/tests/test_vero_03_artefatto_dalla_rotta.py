"""Compito 3 — `internal_nlm_artifact` (server.py) fino ad `artifact_path` vero (core.py).

test_studio_download_prova.py prova `artifact_path` da solo; la rotta non la esegue
nessuno (test_link_firmati.py prova /internal/nlm/link, un'altra). Finto: niente.
"""
from __future__ import annotations

import asyncio
import json
import os
import uuid
from urllib.parse import urlencode

import pytest
from starlette.requests import Request

from app import server
from app.settings import get_settings


@pytest.fixture
def cartelle(tmp_path, monkeypatch):
    segreto = "seg-" + uuid.uuid4().hex
    dentro, fuori = tmp_path / "artefatti", tmp_path / "fuori"
    dentro.mkdir()
    fuori.mkdir()
    (fuori / "riservato.bin").write_bytes(b"riservato-" + uuid.uuid4().hex.encode())
    (dentro / "collegamento.bin").symlink_to(fuori / "riservato.bin")
    monkeypatch.setenv("NLM_ARTIFACTS", str(dentro))
    monkeypatch.setenv("GATEWAY_SECRET", segreto)
    get_settings.cache_clear()
    yield segreto, dentro, fuori
    get_settings.cache_clear()


def _chiedi(segreto: str, nome: str):
    """(stato, corpo) della risposta, spedita come ASGI: così il file esce davvero."""
    scope = {"type": "http", "method": "GET", "path": "/internal/nlm/artifact",
             "headers": [(b"x-vps1777-internal", segreto.encode())],
             "query_string": urlencode({"name": nome}).encode()}
    uscita = {"stato": None, "corpo": b""}

    async def ricevi():
        await asyncio.Event().wait()                # il client resta collegato: niente «disconnect»

    async def manda(m):
        if m["type"] == "http.response.start":
            uscita["stato"] = m["status"]
        elif m["type"] == "http.response.body":
            uscita["corpo"] += m.get("body", b"")

    async def giro():
        risposta = await server.internal_nlm_artifact(Request(scope, ricevi))
        await risposta(scope, ricevi, manda)

    asyncio.run(giro())
    return uscita["stato"], uscita["corpo"]


def test_il_file_esce_coi_suoi_byte(cartelle):
    segreto, dentro, _ = cartelle
    dati = os.urandom(150_000)                     # più di un blocco di FileResponse
    (dentro / "audio.m4a").write_bytes(dati)
    assert _chiedi(segreto, "audio.m4a") == (200, dati)


@pytest.mark.parametrize("caso", ["punto_punto", "relativo", "assoluto", "collegamento", "inesistente"])
def test_fuori_dalla_cartella_o_inesistente_e_404(cartelle, caso):
    segreto, _, fuori = cartelle
    nome = {"punto_punto": "..", "relativo": "../fuori/riservato.bin",
            "assoluto": str(fuori / "riservato.bin"), "collegamento": "collegamento.bin",
            "inesistente": "mai-scaricato.bin"}[caso]
    stato, corpo = _chiedi(segreto, nome)
    assert stato == 404
    assert json.loads(corpo)["error"] == "not_found"
    assert (fuori / "riservato.bin").read_bytes() not in corpo
