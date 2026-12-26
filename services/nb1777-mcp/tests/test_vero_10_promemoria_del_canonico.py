"""Compito 10 — il promemoria del canonico, giro intero su disco: `memoria_check` e `canonico`
(server.py), `internal_notifications` e `internal_canonico_ack` (1483-1508).

Le due rotte non le esegue nessuna prova esistente. Finto: niente di codice. Il canonico è un
file scritto qui (`canonical.DISCIPLINA_PATH`); il passare di un giorno si simula invecchiando
`last_reminder_ts` nel file di stato vero.
"""
from __future__ import annotations

import asyncio
import json
import uuid

import pytest
from starlette.requests import Request

from app import canonical, memoria, server
from app.settings import get_settings


@pytest.fixture
def mondo(tmp_path, monkeypatch):
    segreto = "seg-" + uuid.uuid4().hex
    disciplina = tmp_path / "disciplina.md"
    monkeypatch.setattr(canonical, "DISCIPLINA_PATH", disciplina)
    monkeypatch.setattr(memoria, "_outbox", [])
    monkeypatch.setenv("NLM_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("GATEWAY_SECRET", segreto)
    get_settings.cache_clear()

    def pubblica(versione: str):
        disciplina.write_text(f"# Disciplina — canonico {versione} · 2026-01-01\n\n## PIENO\ntesto\n",
                              encoding="utf-8")

    pubblica("v7.1")
    yield segreto, pubblica, tmp_path / "home" / "nb1777-state" / "memoria.json"
    get_settings.cache_clear()


def _richiesta(segreto: str, metodo: str, percorso: str, corpo: bytes = b"") -> Request:
    async def ricevi():
        return {"type": "http.request", "body": corpo, "more_body": False}

    return Request({"type": "http", "method": metodo, "path": percorso, "query_string": b"",
                    "headers": [(b"x-vps1777-internal", segreto.encode())]}, ricevi)


def _preleva(segreto: str) -> list[dict]:
    r = asyncio.run(server.internal_notifications(
        _richiesta(segreto, "GET", "/internal/notifications")))
    assert r.status_code == 200
    return json.loads(r.body)["items"]


def _ack(segreto: str, corpo: bytes):
    r = asyncio.run(server.internal_canonico_ack(
        _richiesta(segreto, "POST", "/internal/canonico/ack", corpo)))
    return r.status_code, json.loads(r.body)


def _passa_un_giorno(stato):
    dati = json.loads(stato.read_text(encoding="utf-8"))
    dati["last_reminder_ts"] -= 2 * 86400
    stato.write_text(json.dumps(dati), encoding="utf-8")


def test_nasce_si_preleva_una_volta_l_ack_la_spegne_un_canonico_nuovo_la_riaccende(mondo):
    segreto, pubblica, stato = mondo
    assert asyncio.run(server.canonico())["version"] == "v7.1"

    verdetto = asyncio.run(server.memoria_check("v7.0"))
    assert (verdetto["stale"], verdetto["canonico"], verdetto["portata"]) == (True, "v7.1", "v7.0")
    items = _preleva(segreto)
    assert [i["kind"] for i in items] == ["drift", "cloud"]
    assert items[1]["ack_version"] == "v7.1"
    assert _preleva(segreto) == []

    asyncio.run(server.memoria_check("v7.0"))
    assert _preleva(segreto) == [], "lo stesso ping non si ripete nello stesso giorno"

    _passa_un_giorno(stato)
    assert [i["kind"] for i in _preleva(segreto)] == ["cloud"], "senza ack il promemoria torna"

    assert _ack(segreto, json.dumps({"version": "7.1"}).encode()) == (200, {"ok": True, "acked": "v7.1"})
    assert json.loads(stato.read_text(encoding="utf-8"))["acked_version"] == "v7.1"
    _passa_un_giorno(stato)
    assert _preleva(segreto) == [], "l'ack lo spegne"

    pubblica("v7.2")
    assert asyncio.run(server.canonico())["version"] == "v7.2"
    assert [(i["kind"], i["ack_version"]) for i in _preleva(segreto)] == [("cloud", "v7.2")]


def test_una_sessione_allineata_non_genera_ping(mondo):
    segreto, _, _ = mondo
    assert asyncio.run(server.memoria_check("v7.1"))["stale"] is False
    assert [i["kind"] for i in _preleva(segreto)] == ["cloud"]


@pytest.mark.parametrize("corpo,errore", [(b"{non json", "bad_json"), (b"{}", "missing_version"),
                                          (b'{"version": "  "}', "missing_version")])
def test_un_ack_malformato_e_400_e_non_scrive(mondo, corpo, errore):
    segreto, _, stato = mondo
    codice, risposta = _ack(segreto, corpo)
    assert (codice, risposta["error"]) == (400, errore)
    assert not stato.exists()
