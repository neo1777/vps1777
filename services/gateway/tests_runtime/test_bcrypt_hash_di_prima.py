"""Un hash della password scritto da una versione precedente di bcrypt si verifica ancora (12/12/2026).

Perché esiste: la password del pannello è salvata come hash bcrypt in `secrets/`, una volta, e resta
lì per anni; la libreria invece sale (5.0.0 → 5.1.0 con la #751). Le altre prove creano e verificano
gli hash con la STESSA versione, quindi un aggiornamento che smettesse di leggere quelli vecchi le
lascerebbe verdi, e il proprietario resterebbe fuori dal pannello. Qui gli hash sono FISSI: uno scritto
da bcrypt 5.0.0 e un vettore pubblico della famiglia `$2a$`. La parola è finta e sta in questo file.

Che cosa NON prova: che il login intero funzioni (cookie, tentativi, blocco): lo provano le altre
prove di questa cartella. Prova solo `verify_admin_password`, col modulo vero e bcrypt vero."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app import security

PAROLA = "parola-finta-di-prova"
# scritto il 12/12/2026 da bcrypt 5.0.0 (`bcrypt.hashpw(PAROLA, bcrypt.gensalt(rounds=12))`)
HASH_DELLA_5_0_0 = "$2b$12$" + "sXUYMCNV4vP5IrXGWk1JTO" + "VtzE0qWkYFAmZheKayL/L7uXsipAHA."
# vettore pubblico delle prove di bcrypt (parola «U*U», costo 5, famiglia $2a$)
HASH_PUBBLICO_2A = "$2a$05$" + "CCCCCCCCCCCCCCCCCCCCC." + "E5YPO9kmyuRGyh0XouQYb4YMJKvyOeW"


def _con_hash(monkeypatch: pytest.MonkeyPatch, valore: str) -> None:
    monkeypatch.setattr(security, "get_settings", lambda: SimpleNamespace(effective_pwd_hash=valore))


def test_un_hash_scritto_dalla_versione_di_prima_si_verifica(monkeypatch: pytest.MonkeyPatch) -> None:
    _con_hash(monkeypatch, HASH_DELLA_5_0_0)
    assert security.verify_admin_password(PAROLA) is True


def test_lo_stesso_hash_rifiuta_un_altra_parola(monkeypatch: pytest.MonkeyPatch) -> None:
    _con_hash(monkeypatch, HASH_DELLA_5_0_0)
    assert security.verify_admin_password(PAROLA + "x") is False


def test_un_hash_della_famiglia_2a_si_verifica(monkeypatch: pytest.MonkeyPatch) -> None:
    _con_hash(monkeypatch, HASH_PUBBLICO_2A)
    assert security.verify_admin_password("U*U") is True
    assert security.verify_admin_password("U*V") is False
