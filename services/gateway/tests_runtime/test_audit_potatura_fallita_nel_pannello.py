"""`/admin/audit` dice che il registro non viene più potato (13/12/2026)."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from starlette.requests import Request

from app import admin, audit, jwt_helpers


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


def _pagina(monkeypatch, tmp_path, righe: list[dict], query: str = "") -> str:
    """La pagina vera, disegnata, con un registro scelto."""
    f = tmp_path / "audit.jsonl"
    f.write_text("".join(json.dumps({"ts": "2999-01-01T00:00:00+00:00", **r}) + "\n" for r in righe))
    monkeypatch.setattr(audit, "_settings", lambda: SimpleNamespace(audit_log_path=str(f), audit_retention_days=90))

    async def entrato(_request):
        return "io@example.invalid", None
    monkeypatch.setattr(admin, "_require_admin", entrato)
    monkeypatch.setattr(jwt_helpers, "_segreto", lambda: "s" * 48)
    richiesta = Request({"type": "http", "method": "GET", "path": "/admin/audit", "headers": [],
                         "query_string": query.encode(), "client": ("203.0.113.9", 1), "server": ("x", 443), "scheme": "https"})
    return asyncio.run(admin.audit_view(richiesta)).body.decode()


def test_mille_chiamate_di_un_connettore_non_nascondono_una_revoca(monkeypatch, tmp_path):
    """La pagina leggeva le ultime 1000 righe qualunque fossero, e le chiamate le occupavano tutte (27/12/2026)."""
    righe = [{"event": "oauth_client_revoked", "client_id": "revocato-prima"}]
    righe += [{"event": "proxy_tool" if i % 2 else "proxy_request", "client_id": "insistente"} for i in range(1500)]
    pagina = _pagina(monkeypatch, tmp_path, righe)
    assert "revocato-prima" in pagina and "insistente" not in pagina and "1000 righe di traffico nascoste" in pagina
    assert "insistente" in _pagina(monkeypatch, tmp_path, righe, "tipo=tutti")
