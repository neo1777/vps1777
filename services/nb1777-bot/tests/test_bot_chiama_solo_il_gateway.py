"""Il bot chiama solo il gateway (H117, 20/12/2026).

Il bot sta sulla rete del solo gateway. Fino a questa cura chiamava ancora nb1777-mcp per nome, e dalla
0.98.54 quel nome non si risolveva più: notifiche perse, `/start` sempre su «Auth NotebookLM mancante»,
«✓ Fatto» in errore. Ora le tre chiamate vanno al gateway, che le inoltra a nb1777-mcp. Queste prove
guardano gli indirizzi VERI che il bot usa coi valori di difetto, non una base scritta dalla prova.

Importa python-telegram-bot: salta nello step stdlib e gira in quello con le deps del lock.
"""
from __future__ import annotations

import asyncio
import sys
import types
from pathlib import Path

import pytest

pytest.importorskip("telegram")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import httpx  # noqa: E402

from app import bot  # noqa: E402
from app.settings import Settings  # noqa: E402


def _difetto():
    return Settings(_env_file=None)


def test_coi_valori_di_difetto_ogni_chiamata_interna_va_al_gateway():
    s = _difetto()
    for nome, url in bot._fonti_notifiche(s):
        assert httpx.URL(url).host == "gateway", (nome, url)
    assert httpx.URL(s.nb1777_via_gateway).host == "gateway"
    assert not any("nb1777-mcp" in str(v) for v in s.model_dump().values()), \
        "un valore di difetto nomina ancora nb1777-mcp: dalla rete del bot non si risolve"


def _con_finto(monkeypatch, risposta):
    viste = []
    vero = httpx.AsyncClient

    def gestisci(req):
        viste.append(req)
        return httpx.Response(200, json=risposta)

    monkeypatch.setattr(bot.httpx, "AsyncClient",
                        lambda **kw: vero(transport=httpx.MockTransport(gestisci), **kw))
    s = _difetto()
    monkeypatch.setattr(bot, "get_settings", lambda: types.SimpleNamespace(
        nb1777_via_gateway=s.nb1777_via_gateway, gateway_internal_base=s.gateway_internal_base,
        effective_gateway_secret="s" * 32, telegram_owner_id=1))
    return viste


def test_lo_stato_del_profilo_lo_chiede_al_gateway(monkeypatch):
    viste = _con_finto(monkeypatch, {"ok": True})
    assert asyncio.run(bot.auth_pending()) is False
    [req] = viste
    assert str(req.url) == "http://gateway:8080/internal/nb1777/nlm/status"
    assert req.headers["x-vps1777-internal"] == "s" * 32


def test_le_due_code_sono_entrambe_sul_gateway():
    s = _difetto()
    assert bot._fonti_notifiche(s) == [
        ("nb1777-mcp", "http://gateway:8080/internal/nb1777/notifications"),
        ("gateway", "http://gateway:8080/internal/notifications"),
    ]


@pytest.mark.anyio
async def test_l_ack_del_bottone_va_al_gateway(monkeypatch):
    viste = _con_finto(monkeypatch, {"ok": True, "acked": "2.6"})
    risposte = []

    async def _answer(testo):
        risposte.append(testo)

    async def _edit(testo):
        pass

    q = types.SimpleNamespace(from_user=types.SimpleNamespace(id=1), data="ack:2.6", answer=_answer,
                              edit_message_text=_edit)
    await bot.cmd_ack(types.SimpleNamespace(callback_query=q), None)
    [req] = viste
    assert str(req.url) == "http://gateway:8080/internal/nb1777/canonico/ack"
    assert req.method == "POST"
    assert risposte == ["segnato ✓"]
