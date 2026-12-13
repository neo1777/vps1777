"""Il motivo «gettone_scaduto» dipende da una frase della libreria che verifica i gettoni.

Il proxy scrive nell'audit un motivo suo, mai il testo della libreria (che può riportare un
pezzo del gettone). Per distinguere «scaduto» da «non valido» riconosce UNA frase fissa di
PyJWT. Se un aggiornamento della libreria cambia quella frase, un gettone scaduto finirebbe in
silenzio fra i «non validi»: questa prova usa la libreria installata, e lo dice.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app import jwt_helpers, proxy


@pytest.fixture(autouse=True)
def _chiave(monkeypatch):
    monkeypatch.setattr(jwt_helpers, "get_settings",
                        lambda: SimpleNamespace(effective_signing_secret="s" * 48,
                                                gateway_public_base="https://gw.example.invalid"))


def _testo_del_rifiuto(gettone: str) -> str:
    with pytest.raises(jwt_helpers.JWTError) as visto:
        jwt_helpers.verify(gettone, expected_typ="access")
    return str(visto.value)


def test_un_gettone_scaduto_da_la_frase_che_il_proxy_riconosce():
    scaduto = jwt_helpers.issue(typ="access", sub="a@example.invalid", aud="c", ttl=-60)
    testo = _testo_del_rifiuto(scaduto)
    assert testo in proxy._MOTIVI_DELLA_LIBRERIA, (
        f"la libreria ora dice {testo!r}: aggiorna proxy._MOTIVI_DELLA_LIBRERIA")
    assert proxy._motivo_del_rifiuto(testo) == "gettone_scaduto"


def test_un_gettone_con_la_firma_sbagliata_resta_non_valido():
    buono = jwt_helpers.issue(typ="access", sub="a@example.invalid", aud="c", ttl=600)
    testa, corpo, firma = buono.split(".")
    guasto = ".".join((testa, corpo, firma[:-2] + ("AA" if not firma.endswith("AA") else "BB")))
    assert proxy._motivo_del_rifiuto(_testo_del_rifiuto(guasto)) == "gettone_non_valido"
    assert proxy._motivo_del_rifiuto(_testo_del_rifiuto("non-un-gettone")) == "gettone_non_valido"
