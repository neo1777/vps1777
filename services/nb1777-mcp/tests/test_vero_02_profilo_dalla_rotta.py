"""Compito 2 — `internal_nlm_profile` (server.py) fino a `install_profile` vero.

test_nlm_profile.py prova `install_profile` da solo; la rotta non la esegue nessuno, e il ramo
di rollback (nlm_profile.py) non gira mai.

Finto: nel solo caso del guasto di scrittura, `pathlib.Path.rename` solleva OSError quando si
sposta la cartella `profiles` dalla staging (è il bordo col disco: un guasto vero non si può
provocare in modo portabile, con root i permessi non fermano niente). Tutto il resto è vero.
"""
from __future__ import annotations

import asyncio
import io
import json
import pathlib
import tarfile
import uuid

import pytest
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


def _profilo() -> dict[str, bytes]:
    return {"profiles/default/cookies.json": json.dumps([uuid.uuid4().hex]).encode(),
            "profiles/default/metadata.json": json.dumps({"m": uuid.uuid4().hex}).encode()}


def _installa(segreto: str, corpo: bytes):
    async def ricevi():
        return {"type": "http.request", "body": corpo, "more_body": False}

    richiesta = Request({"type": "http", "method": "POST", "path": "/internal/nlm/profile",
                         "headers": [(b"x-vps1777-internal", segreto.encode())],
                         "query_string": b""}, ricevi)
    r = asyncio.run(server.internal_nlm_profile(richiesta))
    return r.status_code, json.loads(r.body)


def _letto(casa) -> dict[str, bytes]:
    return {p.relative_to(casa).as_posix(): p.read_bytes()
            for p in (casa / "profiles").rglob("*") if p.is_file()}


@pytest.fixture
def servizio(tmp_path, monkeypatch):
    segreto = "seg-" + uuid.uuid4().hex
    casa = tmp_path / "nlm-home"
    monkeypatch.setenv("NLM_HOME", str(casa))
    monkeypatch.setenv("GATEWAY_SECRET", segreto)
    get_settings.cache_clear()
    yield segreto, casa
    get_settings.cache_clear()


def test_un_tar_buono_si_installa(servizio):
    segreto, casa = servizio
    casa.mkdir()
    (casa / "AUTH_PENDING.flag").touch()
    profilo = _profilo()
    assert _installa(segreto, _tar(profilo)) == (200, {"files": 2})
    assert _letto(casa) == profilo
    assert not (casa / "AUTH_PENDING.flag").exists()


@pytest.mark.parametrize("corpo", [b"non sono un tar", b"", _tar({"profiles/default/altro.json": b"{}"})],
                         ids=["spazzatura", "vuoto", "senza_cookies"])
def test_un_tar_non_valido_e_400_e_il_buono_resta(servizio, corpo):
    segreto, casa = servizio
    buono = _profilo()
    assert _installa(segreto, _tar(buono))[0] == 200
    stato, risposta = _installa(segreto, corpo)
    assert (stato, risposta["error"]) == (400, "invalid_profile")
    assert _letto(casa) == buono


def test_un_errore_di_scrittura_e_500_e_il_buono_torna(servizio, monkeypatch):
    segreto, casa = servizio
    buono = _profilo()
    assert _installa(segreto, _tar(buono))[0] == 200
    vero = pathlib.Path.rename
    guasti = []

    def rinomina(self, destinazione):
        if self.name == "profiles" and self.parent.name == ".upload-staging":
            guasti.append(str(self))
            raise OSError("disco guasto (finto)")
        return vero(self, destinazione)

    monkeypatch.setattr(pathlib.Path, "rename", rinomina)
    stato, risposta = _installa(segreto, _tar(_profilo()))

    assert guasti, "il guasto è scattato proprio sullo scambio"
    assert (stato, risposta["error"]) == (500, "write_failed")
    assert _letto(casa) == buono, "il profilo di prima è di nuovo al suo posto, byte per byte"
    assert not (casa / ".upload-staging").exists()
    assert not (casa / ".profiles-prev").exists()
