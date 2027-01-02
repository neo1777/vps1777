"""Con la conferma su Telegram accesa, chi ha SOLO la password è ancora fuori: nel registro non deve poter scrivere a
volontà fra le righe della storia (consensi, revoche, accessi), o le spingerebbe fuori."""
from __future__ import annotations

import collections
import json
from types import SimpleNamespace

import pytest

from app import accesso, audit, conferma, ratelimit
from tests_runtime.test_accesso_conferma import _accendi, _password, banco  # noqa: F401


@pytest.fixture
def acceso(banco, monkeypatch):  # noqa: F811
    """La conferma accesa, coi limiti veri (il banco li allarga) e il freno degli anonimi appena partito."""
    _accendi(banco)
    monkeypatch.setattr(accesso, "_APERTURE", ratelimit.RateLimiter(5, 900))
    monkeypatch.setattr(accesso, "_CODICI", ratelimit.RateLimiter(10, 900))
    monkeypatch.setattr(accesso, "_CHIESTE", ratelimit.RateLimiter(accesso.CHIESTE_IN_STORIA, 3600))      # `_accendi` ne ha contate
    monkeypatch.setattr(audit, "_finestra_anonimi", {})
    registro = banco.dati / "audit.jsonl"
    prima = len(registro.read_text(encoding="utf-8").splitlines())

    def storia():
        eventi = [json.loads(r)["event"] for r in registro.read_text(encoding="utf-8").splitlines()[prima:]]
        return collections.Counter(e for e in eventi if audit._GRUPPI.get(e, "storia") == "storia")
    return SimpleNamespace(banco=banco, registro=registro, storia=storia)


def test_rifare_il_login_non_spinge_fuori_una_revoca(acceso, monkeypatch):
    audit.audit({"event": "oauth_client_revoked", "client_id": "la-vecchia"})
    for nome in ("_MAX_BYTES", "_PRUNE_SIZE", "_next_prune_at"):
        monkeypatch.setattr(audit, nome, 20_000)
    b = acceso.banco.browser("203.0.113.50")
    for _ in range(300):
        assert _password(b).status_code == 200
    assert "la-vecchia" in acceso.registro.read_text(encoding="utf-8")


@pytest.mark.parametrize("gesto", ["codice", "senza_telegram"])
def test_gli_altri_gesti_con_la_sola_password_non_scrivono_nella_storia(acceso, monkeypatch, gesto):
    if gesto == "senza_telegram":
        monkeypatch.setattr(accesso, "telegram_pronto", lambda: False)
    for i in range(40):
        b = acceso.banco.browser(f"203.0.113.{i + 10}")
        assert _password(b).status_code == 200
        if gesto == "codice":
            monkeypatch.setattr(accesso, "registro", conferma.Registro())
            assert b.post("/admin/login/entra", data={"codice": "SBAG-LIAT-O"}).status_code == 200
    assert sum(acceso.storia().values()) <= accesso.CHIESTE_IN_STORIA, acceso.storia()


def test_le_richieste_di_una_giornata_da_tanti_indirizzi_restano_poche_righe_di_storia(acceso, monkeypatch):
    """Cinque richieste ogni quarto d'ora per indirizzo, e di indirizzi se ne hanno quanti se ne vuole."""
    adesso = [1_800_000_000.0]
    monkeypatch.setattr(accesso, "time", SimpleNamespace(time=lambda: adesso[0]))
    monkeypatch.setattr(accesso, "registro", conferma.Registro(ora=lambda: adesso[0]))
    aperte = 0
    for giro in range(480):                       # un giorno, tre minuti alla volta: quanto vive una richiesta
        for sorgente in range(conferma.MASSIMO):
            da = SimpleNamespace(client=SimpleNamespace(host=f"198.51.100.{giro % 6 * 10 + sorgente}"), headers={}, cookies={})
            aperte += sum(accesso._apri(da, conferma.INGRESSO)[0] is not None for _ in range(5))
        adesso[0] += conferma.DURATA_S + 1
    assert aperte > 5000, "la prova non apre abbastanza richieste per dire qualcosa"
    assert 0 < sum(acceso.storia().values()) <= 25 * accesso.CHIESTE_IN_STORIA
