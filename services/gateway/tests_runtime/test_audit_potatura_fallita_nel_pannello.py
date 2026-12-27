"""`/admin/audit` dice che il registro non viene più potato (13/12/2026)."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from app import admin, audit, jwt_helpers, miniapp


def test_senza_fallimenti_nessuna_riga():
    assert admin._avviso_potatura({"potatura": {"fallita_dal": "", "volte": 0, "errore": ""}}) == ""
    assert admin._avviso_potatura({}) == ""


def test_la_riga_dice_da_quando_quante_volte_e_perche_senza_eseguire_niente():
    riga = admin._avviso_potatura({"potatura": {
        "fallita_dal": "2026-12-13T10:00:00+00:00", "volte": 7,
        "errore": "OSError: <script>alert(1)</script> /percorso"}})
    assert "non viene potato da 2026-12-13T10:00:00+00:00" in riga and "7 tentativi" in riga
    assert "<script>" not in riga and "&lt;script&gt;" in riga


def test_la_pagina_la_mostra():
    import inspect
    assert "_avviso_potatura(health)" in inspect.getsource(admin.audit_view)


def _registro(monkeypatch, tmp_path, righe: list[dict]) -> None:
    f = tmp_path / "audit.jsonl"
    f.write_text("".join(json.dumps({"ts": "2999-01-01T00:00:00+00:00", **r}) + "\n" for r in righe))
    monkeypatch.setattr(audit, "_settings", lambda: SimpleNamespace(audit_log_path=str(f), audit_retention_days=90))


def _richiesta(path: str, query: str) -> Request:
    return Request({"type": "http", "method": "GET", "path": path, "headers": [], "query_string": query.encode(),
                    "client": ("203.0.113.9", 1), "server": ("x", 443), "scheme": "https"})


def _pagina(monkeypatch, tmp_path, righe: list[dict], query: str = "") -> str:
    """La pagina vera, disegnata, con un registro scelto."""
    _registro(monkeypatch, tmp_path, righe)

    async def entrato(_request):
        return "io@example.invalid", None
    monkeypatch.setattr(admin, "_require_admin", entrato)
    monkeypatch.setattr(jwt_helpers, "_segreto", lambda: "s" * 48)
    return asyncio.run(admin.audit_view(_richiesta("/admin/audit", query))).body.decode()


@pytest.mark.parametrize("rumore", ["proxy_tool", "admin_login_fail", "proxy_secret_mismatch"])
def test_una_raffica_non_nasconde_una_revoca(monkeypatch, tmp_path, rumore):
    """La pagina leggeva le ultime 1000 righe qualunque fossero, e una raffica le occupava tutte (27/12/2026)."""
    righe = [{"event": "oauth_client_revoked", "client_id": "revocato-prima"}]
    righe += [{"event": rumore, "client_id": "insistente"} for i in range(1500)]
    pagina = _pagina(monkeypatch, tmp_path, righe)
    assert "revocato-prima" in pagina and ("insistente" in pagina) == (rumore != "proxy_tool")
    assert ("1000 delle ultime 1000 righe sono traffico" in pagina) == (rumore == "proxy_tool")
    assert "/admin/audit?tipo=oauth_client_revoked" in pagina, "il bottone c'è anche per ciò che è più indietro"
    assert "revocato-prima" in _pagina(monkeypatch, tmp_path, righe, "tipo=oauth_client_revoked")
    assert "insistente" in _pagina(monkeypatch, tmp_path, righe, "tipo=tutti")


def test_anche_la_mini_app_mostra_la_storia(monkeypatch, tmp_path):
    righe = [{"event": "oauth_client_revoked"}] + [{"event": "proxy_tool"}] * 300 + [{"event": "admin_login_fail"}] * 300
    _registro(monkeypatch, tmp_path, righe)
    monkeypatch.setattr(miniapp, "_bearer_claims", lambda _r: {"sub": "1"})
    dati = json.loads(asyncio.run(miniapp.api_audit(_richiesta("/app/api/audit", "n=30"))).body)
    assert [e["event"] for e in dati["events"]] == ["admin_login_fail"] * 15 + ["oauth_client_revoked"]
