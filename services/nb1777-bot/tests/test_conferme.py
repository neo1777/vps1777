"""Il bot porta su Telegram le richieste di conferma (H28): sente il gateway, manda il bottone.

Importa python-telegram-bot: salta nello step stdlib e gira in quello con le deps del lock."""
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


@pytest.fixture
def banco(monkeypatch):
    b = types.SimpleNamespace(viste=[], messaggi=[], dormite=[], guasti=0,
                              risposte=[httpx.Response(200, json={"items": []})])
    vero = httpx.AsyncClient

    def gestisci(req):
        b.viste.append(req)
        r = b.risposte.pop(0)
        if isinstance(r, BaseException):
            raise r
        return r

    async def dormi(s):
        b.dormite.append(s)

    async def manda(**kw):
        if b.guasti:
            b.guasti -= 1
            raise TimeoutError("Telegram non risponde")
        b.messaggi.append(kw)

    monkeypatch.setattr(bot.httpx, "AsyncClient", lambda **kw: vero(transport=httpx.MockTransport(gestisci), **kw))
    monkeypatch.setattr(bot.asyncio, "sleep", dormi)
    monkeypatch.setattr(bot, "get_settings", lambda: types.SimpleNamespace(
        gateway_internal_base="http://gateway:8080/", effective_gateway_secret="s3", telegram_owner_id=7,
        gateway_public_base="https://gw.example.invalid"))
    b.app = types.SimpleNamespace(bot=types.SimpleNamespace(id=123456, send_message=manda))
    return b


def _gira(b, *risposte):
    """Il ciclo vero, finché le risposte finiscono: l'ultima è una cancellazione, come allo spegnimento."""
    b.risposte[:] = [*risposte, asyncio.CancelledError()]
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(bot._conferme_loop(b.app))


def _una(cosa="Entrare nel pannello"):
    return httpx.Response(200, json={"items": [{"cosa": cosa, "resta": 170}]})


def test_dice_chi_e_e_manda_il_bottone_della_mini_app(banco):
    _gira(banco, _una())
    req = banco.viste[0]
    assert str(req.url) == "http://gateway:8080/internal/conferme?bot=123456"
    assert req.headers["x-vps1777-internal"] == "s3"
    [m] = banco.messaggi
    assert m["chat_id"] == 7 and m["text"].startswith("🔐 Entrare nel pannello")
    bottone = m["reply_markup"].inline_keyboard[0][0]
    assert bottone.web_app.url == "https://gw.example.invalid/app?vista=conferme"
    assert banco.dormite == []                       # nessuna pausa: chi aspetta è davanti allo schermo


def test_un_invio_fallito_si_ritenta_e_poi_ci_si_ferma(banco):
    banco.guasti = 2
    _gira(banco, _una())
    assert len(banco.messaggi) == 1
    banco.guasti, banco.messaggi[:] = 99, []
    _gira(banco, _una(), _una())
    assert banco.guasti == 99 - 6 and len(banco.viste) >= 4      # tre tentativi per richiesta, e il ciclo va avanti


@pytest.mark.parametrize("storta", [
    httpx.Response(500), httpx.Response(404), httpx.Response(200, text="non json"),
    httpx.Response(200, json=[1]), httpx.Response(200, json={"items": 3}), httpx.ConnectError("giù")])
def test_un_gateway_che_risponde_male_non_ferma_il_ciclo(banco, storta):
    _gira(banco, storta, _una())
    assert len(banco.messaggi) == 1 and banco.dormite == [5.0]
