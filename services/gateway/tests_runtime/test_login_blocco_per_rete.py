"""Il login del pannello: il blocco conta per rete e la password si verifica fuori dal ciclo (20/12/2026).

Da dove nasce: la prima campagna di ricerca alla cieca ha trovato due cose nello stesso punto. Il blocco
dopo cinque tentativi sbagliati contava l'indirizzo esatto, e con IPv6 chi ha un /64 cambia indirizzo a
ogni tentativo: il blocco non scattava mai (i limiti degli altri endpoint contano già per /64,
`ratelimit.chiave`). E la verifica bcrypt, che costa decine di millisecondi, girava dentro il ciclo
asincrono: con l'email giusta, una raffica di tentativi fermava tutto il gateway.

Che cosa tengono ferme queste prove, chiamando il gestore vero:
  · cinque errori da cinque indirizzi della stessa /64 bloccano il sesto indirizzo di quella rete;
  · gli IPv4 restano contati uno per uno, e un'altra /64 non è toccata;
  · mentre una verifica lenta è in corso, il ciclo continua a servire altro.
"""
from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from app import admin
from app import settings as settings_mod

EMAIL = "proprietario@example.invalid"


@pytest.fixture(autouse=True)
def banco(monkeypatch, tmp_path):
    monkeypatch.setenv("OAUTH_ALLOWED_EMAILS", EMAIL)
    monkeypatch.setenv("GATEWAY_PUBLIC_BASE", "https://gateway.example.invalid")
    monkeypatch.setenv("AUDIT_LOG_PATH", str(tmp_path / "audit.jsonl"))
    settings_mod.get_settings.cache_clear()
    monkeypatch.setattr(admin, "_LOGIN_FAILS", {})
    monkeypatch.setattr(admin, "_LOGIN_LOCK", {})
    monkeypatch.setattr(admin, "audit", lambda e: None)

    async def niente(_s):
        return None
    monkeypatch.setattr(admin.asyncio, "sleep", niente)
    yield
    settings_mod.get_settings.cache_clear()


def _richiesta(ip: str, email: str = EMAIL, password: str = "sbagliata"):
    async def form():
        return {"email": email, "password": password, "next": "/admin/"}
    return SimpleNamespace(method="POST", form=form, client=SimpleNamespace(host=ip), headers={})


def _bloccato(ip: str) -> bool:
    r = asyncio.run(admin.login(_richiesta(ip)))
    return b"Troppi tentativi" in r.body


def test_cinque_errori_dalla_stessa_rete_ipv6_bloccano_gli_altri_indirizzi_di_quella_rete(monkeypatch):
    monkeypatch.setattr(admin, "verify_admin_password", lambda p: False)
    for i in range(1, admin._LOGIN_MAX + 1):
        assert not _bloccato(f"2001:db8:1:2::{i:x}")
    assert _bloccato("2001:db8:1:2::ffff"), "un indirizzo nuovo della stessa /64 non deve ripartire da zero"
    assert not _bloccato("2001:db8:1:3::1"), "un'altra /64 non c'entra"


def test_gli_ipv4_restano_contati_uno_per_uno(monkeypatch):
    monkeypatch.setattr(admin, "verify_admin_password", lambda p: False)
    for _ in range(admin._LOGIN_MAX):
        _bloccato("192.0.2.10")
    assert _bloccato("192.0.2.10")
    assert not _bloccato("192.0.2.11")


def test_mentre_bcrypt_verifica_il_ciclo_serve_altro(monkeypatch):
    def lenta(_p):
        time.sleep(0.4)            # come bcrypt: CPU, sincrona
        return False
    chiamate = []
    monkeypatch.setattr(admin, "verify_admin_password", lambda p: chiamate.append(p) or lenta(p))

    async def prova() -> float:
        battiti: list[float] = []

        async def battito():
            fine = time.monotonic() + 0.6
            while time.monotonic() < fine:
                battiti.append(time.monotonic())
                await _SLEEP_VERO(0.02)

        async def login_dopo():
            await _SLEEP_VERO(0.1)          # il battito è già partito
            await admin.login(_richiesta("192.0.2.20"))
        await asyncio.gather(battito(), login_dopo())
        return max(b - a for a, b in zip(battiti, battiti[1:]))
    pausa = asyncio.run(prova())
    assert chiamate == ["sbagliata"], "la verifica non è stata chiamata: la prova non misurerebbe niente"
    assert pausa < 0.2, f"il ciclo è rimasto fermo {pausa:.2f} s durante la verifica: bcrypt gira dentro il ciclo"


# il banco sostituisce `asyncio.sleep` (le pause anti brute-force del login): il battito usa quello vero,
# preso qui all'import, prima del banco
_SLEEP_VERO = asyncio.sleep
