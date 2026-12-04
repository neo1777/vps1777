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


def test_rimessa_la_password_di_prima_la_sessione_torna_e_non_e_un_difetto(pannello):
    """La sessione è legata all'hash, non al momento: se l'hash torna quello, vale di nuovo.
    Chi vuole chiudere tutto senza cambiare password ha il logout e la soglia delle revoche."""
    cookie = _entra()
    pannello.effective_pwd_hash = HASH_B
    assert admin.verify_admin_cookie(_Richiesta(cookie)) is None
    pannello.effective_pwd_hash = HASH_A
    assert admin.verify_admin_cookie(_Richiesta(cookie)) == PROPRIETARIO


def test_una_sessione_senza_impronta_non_vale(pannello):
    """Un cookie emesso prima di questa cura (firma buona, nessuna impronta): un nuovo login."""
    vecchio = jwt_helpers.issue(typ="admin", sub=PROPRIETARIO, aud="admin", ttl=600)
    assert admin.verify_admin_cookie(_Richiesta({admin.ADMIN_COOKIE: vecchio})) is None


def test_l_impronta_non_e_l_hash_e_cambia_con_la_chiave_di_firma(pannello):
    prima = admin._impronta_password()
    assert HASH_A not in prima and len(prima) == 32
    pannello.effective_signing_secret = "t" * 48
    assert admin._impronta_password() != prima
