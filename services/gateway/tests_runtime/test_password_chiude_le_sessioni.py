"""Cambiare la password del pannello chiude le sessioni già aperte (04/12/2026), coi moduli veri.

Il cookie vero emesso da `_set_admin_cookie`, letto da `_admin_claims`: prima e dopo che l'hash
della password cambi. Nessuna funzione sostituita lungo la strada, solo le impostazioni."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app import admin, jwt_helpers

PROPRIETARIO = "proprietario@example.invalid"
HASH_A = "$2b$12$" + "a" * 53
HASH_B = "$2b$12$" + "b" * 53


class _Risposta:
    def __init__(self):
        self.cookie = {}

    def set_cookie(self, nome, valore, **_kw):
        self.cookie[nome] = valore


class _Richiesta:
    def __init__(self, cookie):
        self.cookies = dict(cookie)


@pytest.fixture
def pannello(tmp_path, monkeypatch):
    impostazioni = SimpleNamespace(
        admin_email=PROPRIETARIO, effective_pwd_hash=HASH_A, effective_signing_secret="s" * 48,
        gateway_public_base="https://gateway.example.invalid", oauth_admin_cookie_lifetime=28800,
        audit_log_path=str(tmp_path / "audit.log"))
    for modulo in (admin, jwt_helpers):
        monkeypatch.setattr(modulo, "get_settings", lambda: impostazioni)
    monkeypatch.setattr(admin, "_admin_revoked", None)
    monkeypatch.setattr(admin, "audit", lambda e: None)
    return impostazioni


def _entra() -> dict:
    risposta = _Risposta()
    admin._set_admin_cookie(risposta, PROPRIETARIO)
    return risposta.cookie


def test_la_sessione_vale_finche_la_password_e_quella(pannello):
    cookie = _entra()
    assert admin.verify_admin_cookie(_Richiesta(cookie)) == PROPRIETARIO


def test_cambiata_la_password_la_sessione_di_prima_cade(pannello):
    cookie = _entra()
    pannello.effective_pwd_hash = HASH_B                       # la rotazione
    assert admin.verify_admin_cookie(_Richiesta(cookie)) is None
    assert admin.verify_admin_cookie(_Richiesta(_entra())) == PROPRIETARIO     # chi rientra, entra


def _riavvia(monkeypatch):
    """Il gateway riparte: l'elenco delle revoche si rilegge dal disco (la rotazione riavvia)."""
    monkeypatch.setattr(admin, "_admin_revoked", None)


def test_rimesso_l_hash_di_prima_la_sessione_di_prima_NON_torna(pannello, monkeypatch):
    """Il caso visto da chi ha riletto la cura: si cambia la password per un cookie rubato, poi un
    rollback o un ripristino rimette l'hash vecchio entro le 8 ore. Con la sola impronta nel
    cookie quel cookie tornerebbe buono. Al cambio il gateway alza anche la soglia delle revoche,
    che non torna indietro."""
    rubato = _entra()
    assert admin.verify_admin_cookie(_Richiesta(rubato)) == PROPRIETARIO
    indietro = admin.time.time() - 5            # la sessione rubata è di qualche secondo fa
    monkeypatch.setattr(jwt_helpers.time, "time", lambda: indietro)
    rubato = _entra()
    monkeypatch.undo()
    for modulo in (admin, jwt_helpers):
        monkeypatch.setattr(modulo, "get_settings", lambda: pannello)
    monkeypatch.setattr(admin, "audit", lambda e: None)
    _riavvia(monkeypatch)
    assert admin.verify_admin_cookie(_Richiesta(rubato)) == PROPRIETARIO      # prima del cambio vale
    pannello.effective_pwd_hash = HASH_B                                      # la rotazione…
    _riavvia(monkeypatch)                                                     # …che riavvia
    assert admin.verify_admin_cookie(_Richiesta(rubato)) is None
    pannello.effective_pwd_hash = HASH_A                                      # il rollback rimette l'hash
    _riavvia(monkeypatch)
    assert admin.verify_admin_cookie(_Richiesta(rubato)) is None, "la sessione di prima è tornata"
    assert admin.verify_admin_cookie(_Richiesta(_entra())) == PROPRIETARIO    # chi rientra adesso, entra


def test_al_primo_avvio_non_si_chiude_niente_e_si_ricorda_la_password(pannello, tmp_path):
    cookie = _entra()
    assert admin.verify_admin_cookie(_Richiesta(cookie)) == PROPRIETARIO
    assert (tmp_path / "admin_password_vista.json").is_file()
    assert HASH_A not in (tmp_path / "admin_password_vista.json").read_text()
    assert admin._revocations().non_prima_di == 0.0


def test_il_cambio_di_password_lo_dice_all_audit(pannello, monkeypatch):
    eventi: list[dict] = []
    monkeypatch.setattr(admin, "audit", eventi.append)
    admin._revocations()
    pannello.effective_pwd_hash = HASH_B
    _riavvia(monkeypatch)
    admin._revocations()
    assert [e["reason"] for e in eventi if e["event"] == "admin_sessions_closed"] == ["password_changed"]


def test_una_sessione_senza_impronta_non_vale(pannello):
    """Un cookie emesso prima di questa cura (firma buona, nessuna impronta): un nuovo login."""
    vecchio = jwt_helpers.issue(typ="admin", sub=PROPRIETARIO, aud="admin", ttl=600)
    assert admin.verify_admin_cookie(_Richiesta({admin.ADMIN_COOKIE: vecchio})) is None


def test_l_impronta_non_e_l_hash_e_cambia_con_la_chiave_di_firma(pannello):
    prima = admin._impronta_password()
    assert HASH_A not in prima and len(prima) == 32
    pannello.effective_signing_secret = "t" * 48
    assert admin._impronta_password() != prima


def test_se_la_chiusura_non_si_salva_la_password_non_e_segnata_come_vista(pannello, tmp_path, monkeypatch):
    """La soglia alzata solo in memoria muore al riavvio. Se intanto la password fosse segnata
    come «già vista», il riavvio dopo non richiuderebbe più, e l'hash rimesso riaprirebbe la
    sessione di prima. Finché il salvataggio fallisce si riprova a ogni avvio, e l'audit lo dice."""
    from app import admin_core
    eventi: list[dict] = []
    monkeypatch.setattr(admin, "audit", eventi.append)
    admin._revocations()                                        # primo avvio: ricorda HASH_A
    visto = tmp_path / "admin_password_vista.json"
    prima = visto.read_text()
    pannello.effective_pwd_hash = HASH_B
    monkeypatch.setattr(admin_core.RevocationList, "save", lambda self: False)      # disco pieno
    _riavvia(monkeypatch)
    admin._revocations()
    assert visto.read_text() == prima, "password segnata come vista senza aver salvato la chiusura"
    assert [e["persisted"] for e in eventi if e["event"] == "admin_sessions_closed"] == [False]
    monkeypatch.undo()                                          # il disco torna scrivibile
    for modulo in (admin, jwt_helpers):
        monkeypatch.setattr(modulo, "get_settings", lambda: pannello)
    monkeypatch.setattr(admin, "audit", eventi.append)
    _riavvia(monkeypatch)
    admin._revocations()                                        # riprova, e stavolta salva
    assert visto.read_text() != prima
    assert [e["persisted"] for e in eventi if e["event"] == "admin_sessions_closed"] == [False, True]
    assert admin._revocations().non_prima_di > 0
