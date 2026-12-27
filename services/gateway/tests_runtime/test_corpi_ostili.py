"""Un JSON valido che non è ciò che serve, o che fa cadere chi lo legge: 4xx, mai un errore del server."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from app import miniapp, miniapp_core, oauth, routes


def _richiesta(corpo: bytes, path: str) -> Request:
    async def ricevi():
        return {"type": "http.request", "body": corpo, "more_body": False}
    return Request({"type": "http", "method": "POST", "path": path, "query_string": b"", "client": ("192.0.2.1", 1),
                    "headers": [(b"content-type", b"application/json")]}, ricevi)


@pytest.mark.parametrize("corpo", [b"[" * 100_000, b"9" * 5000, b"\xff", b"[1]", b'{"init_data": 1}', b'{"init_data": ["a"]}',
                                   b'{"init_data": null}', b'{"redirect_uris": 1}'])
@pytest.mark.parametrize("dove", ["registrazione", "mini app"])
def test_un_corpo_ostile_senza_credenziali_non_e_un_errore_del_server(monkeypatch, dove, corpo):
    for m in (miniapp, oauth):
        monkeypatch.setattr(m, "audit", lambda e: None)
    monkeypatch.setattr(miniapp, "get_settings", lambda: SimpleNamespace(
        effective_bot_token="", effective_webapp_secret="a" * 64, miniapp_auth_configurata=True, telegram_owner_id=7))
    f, path = {"registrazione": (oauth.register, "/register"), "mini app": (miniapp.miniapp_auth, "/app/auth")}[dove]
    assert 400 <= asyncio.run(f(_richiesta(corpo, path))).status_code < 500


@pytest.mark.parametrize("valore", [None, 1, ["a"], {"a": 1}, b"x"])
def test_una_firma_che_non_e_testo_non_e_una_firma(valore):
    assert miniapp_core.verify_init_data(valore, "", webapp_secret_hex="a" * 64) is None


def test_di_la_non_si_scrive_nell_indice_accanto_all_archivio(monkeypatch, tmp_path):
    (tmp_path / "note.db").touch()
    (tmp_path / "note.vec.db").touch()
    monkeypatch.setattr(routes, "get_settings", lambda: SimpleNamespace(archive_db_dir=str(tmp_path)))
    assert routes._path_del_db("note")[0] == tmp_path / "note.db"
    assert routes._path_del_db("note.vec")[1].status_code == 400
