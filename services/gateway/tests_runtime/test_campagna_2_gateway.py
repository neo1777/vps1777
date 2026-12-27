"""Quattro guasti della seconda campagna alla cieca (26/12/2026) che le prove del gateway non vedevano.

Ogni prova guarda la regola, non la riga dove il guasto era stato messo: un'altra riga che la rompesse la farebbe
diventare rossa lo stesso. Gli identificativi sono quelli di `security/campagne/2026-12-seconda-elenco.yml`."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from app import admin, admin_core, jwt_helpers, proxy, routes

BASE = "https://gateway.example.invalid"


@pytest.mark.parametrize("seguito", ["@altrove.example/", ":8443/", ":pw@altrove.example/", "\\@altrove.example", "%40altrove",
                                     ".altrove.example/", "-altrove.example/", "altrove", "\t/", " /", ";/", "&/"])
def test_il_rimando_dopo_il_login_non_esce_da_qui(seguito):
    """G-15ce37 (rimando verso fuori): dopo l'indirizzo del gateway può venire solo un percorso, una query o un'ancora.
    Con una chiocciola quello che precede diventa un nome utente, e il browser va altrove."""
    assert admin_core.safe_next_url(BASE + seguito, BASE) == "/admin/setup"


@pytest.mark.parametrize("seguito", ["", "/admin/audit", "?a=1", "#x"])
def test_il_rimando_dentro_il_gateway_resta(seguito):
    assert admin_core.safe_next_url(BASE + seguito, BASE) == BASE + seguito


@pytest.fixture
def firma(monkeypatch):
    monkeypatch.setattr(jwt_helpers, "get_settings", lambda: SimpleNamespace(
        gateway_public_base=BASE, effective_signing_secret="s" * 48))


def test_un_gettone_vale_solo_per_il_suo_destinatario(firma):
    """G-21464c (gettone accettato per un altro destinatario): chi dice per chi lo aspetta rifiuta gli altri."""
    t = jwt_helpers.issue(typ="access", sub="p@example.invalid", aud="uno", ttl=60)
    assert jwt_helpers.verify(t, expected_typ="access", expected_aud="uno")["aud"] == "uno"
    with pytest.raises(jwt_helpers.JWTError):
        jwt_helpers.verify(t, expected_typ="access", expected_aud="due")


def _rotte_della_mini_app() -> list[tuple[str, str]]:
    return sorted((m, r.path) for r in routes.routes for m in (getattr(r, "methods", None) or ())
                  if getattr(r, "path", "").startswith("/app/api/") and m != "HEAD")


def test_l_elenco_delle_rotte_non_e_vuoto():
    assert len(_rotte_della_mini_app()) >= 15


@pytest.mark.parametrize("metodo, percorso", _rotte_della_mini_app())
def test_nessuna_rotta_della_mini_app_risponde_senza_gettone(firma, metodo, percorso):
    """G-23ce0a (rotta senza autenticazione): l'elenco viene dall'applicazione, quindi una rotta nuova è già dentro."""
    rotta = next(r for r in routes.routes if getattr(r, "path", "") == percorso and metodo in r.methods)

    async def ricevi():
        return {"type": "http.request", "body": b"{}", "more_body": False}
    for testate in ([], [(b"authorization", b"Bearer inventato")]):
        chiede = Request({"type": "http", "method": metodo, "path": percorso, "headers": testate, "query_string": b"",
                          "client": ("198.51.100.9", 1)}, ricevi)
        assert asyncio.run(rotta.endpoint(chiede)).status_code == 401


def test_chi_non_manda_il_corpo_non_tiene_il_posto_del_servizio(monkeypatch):
    """G-8a0686 (tetto rimosso), il guasto fisso: la richiesta al proxy ha una scadenza, e il posto si libera."""
    lasciati: list[str] = []
    monkeypatch.setattr(proxy, "_CORPO_TIMEOUT_S", 0.05)
    monkeypatch.setattr(proxy, "_lascia_posto", lasciati.append)

    async def mai():
        await asyncio.sleep(30)

    async def giro():
        r = Request({"type": "http", "method": "POST", "path": "/", "headers": [], "query_string": b""}, mai)
        return await asyncio.wait_for(proxy._aspetta_il_corpo(r, "archive"), 5)
    risposta, corpo = asyncio.run(giro())
    assert risposta.status_code == 408 and corpo is None and lasciati == ["archive"]


@pytest.mark.parametrize("scadenza", [proxy._CORPO_TIMEOUT_S])
def test_la_scadenza_e_ragionevole(scadenza):
    assert 0 < scadenza <= 300


def test_un_pdf_con_troppe_pagine_non_si_legge_da_nessuna_strada(monkeypatch, tmp_path):
    """G-6ba931 (tetto rimosso): il PDF dentro uno zip ha lo stesso massimo di quello caricato da solo."""
    import io

    from pypdf import PdfWriter

    from app import archive_indexer as ai
    monkeypatch.setattr(ai, "MAX_PDF_PAGES", 3)

    def pdf(pagine: int) -> bytes:
        w, b = PdfWriter(), io.BytesIO()
        for _ in range(pagine):
            w.add_blank_page(width=72, height=72)
        w.write(b)
        return b.getvalue()

    def motivi(pagine: int) -> list[str]:
        return [x.reason for x in ai._iter_pdf_bytes(pdf(pagine), "a.pdf", "e", "") if isinstance(x, ai._Skip)]
    assert motivi(4) == ["pdf-troppe-pagine"] and motivi(3) == ["pdf-senza-testo"]


def test_la_coda_della_verifica_ha_un_tetto_anche_da_sola(monkeypatch):
    """G-73daca (tetto rimosso). Dalla 0.98.69 davanti ci sono i posti al login, dieci anche loro, e toglierlo non
    farebbe diventare rosso niente: chi un domani alzasse i posti resterebbe senza."""
    monkeypatch.setattr(admin, "_LOGIN_FAILS", {})
    monkeypatch.setattr(admin, "_LOGIN_LOCK", {})
    monkeypatch.setattr(admin, "verify_admin_password", lambda _p: pytest.fail("la password è stata guardata"))
    monkeypatch.setattr(admin, "_bcrypt_attese", admin._BCRYPT_ATTESE_MAX)
    assert asyncio.run(admin._verifica_password("198.51.100.7", "x")) == "occupato"
