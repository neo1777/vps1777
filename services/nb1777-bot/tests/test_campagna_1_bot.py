"""G-42e382 della prima campagna alla cieca (autorizzazione che si apre senza configurazione).

Importa python-telegram-bot: salta nello step stdlib e gira in quello con le deps del lock."""
from __future__ import annotations

import asyncio
import inspect
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("telegram")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import bot  # noqa: E402

TASTO = next(f for n, f in vars(bot).items() if inspect.iscoroutinefunction(f) and "canonico/ack" in inspect.getsource(f))


@pytest.mark.parametrize("proprietario, chi, passa", [(7, 7, True), (7, 8, False), (0, 8, False), (0, 0, False), (None, 8, False), (7, None, False)])
def test_il_tasto_risponde_solo_al_proprietario_e_senza_proprietario_a_nessuno(monkeypatch, proprietario, chi, passa):
    risposte: list[str] = []
    chiamate: list[str] = []

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, **k):
            chiamate.append(url)
            return SimpleNamespace(status_code=200)

    async def risponde(testo="", **k):
        risposte.append(testo)
    monkeypatch.setattr(bot.httpx, "AsyncClient", lambda **k: Client())
    monkeypatch.setattr(bot, "get_settings", lambda: SimpleNamespace(
        telegram_owner_id=proprietario, nb1777_via_gateway="http://gateway:8080/x", effective_gateway_secret="s"))
    q = SimpleNamespace(from_user=None if chi is None else SimpleNamespace(id=chi), data="ack:v1", answer=risponde, edit_message_text=risponde)
    asyncio.run(TASTO(SimpleNamespace(callback_query=q), None))
    assert bool(chiamate) is passa and (passa or risposte == ["non autorizzato"])
