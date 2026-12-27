"""Un'anagrafica che non si legge non è un'anagrafica vuota; una risposta e una domanda hanno una misura."""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

pytest.importorskip("pydantic_settings")

from app import db, redazione, semantica  # noqa: E402

NOTO = "Intestatario" + " Fittizio"


class _Conn:
    def __init__(self, guasto=None):
        self.guasto = guasto

    def execute(self, *_a):
        if self.guasto:
            raise self.guasto
        return type("R", (), {"fetchall": lambda s: [("full_name: " + NOTO,)]})()

    def close(self):
        pass


@pytest.fixture
def un_db(monkeypatch):
    stato = {"conn": _Conn()}
    monkeypatch.setattr(db, "_ANAGRAFICA", None)
    monkeypatch.setattr(db, "_DBS", {"uno": "x"})
    monkeypatch.setattr(db, "_maybe_reload", lambda: None)
    monkeypatch.setattr(db, "_dir_sig", lambda: stato.get("sig", (1,)))
    monkeypatch.setattr(db, "_open", lambda n: stato["conn"])
    return stato


def test_un_errore_di_lettura_non_spegne_la_maschera_dei_nomi_e_si_riprova(un_db):
    """Il vuoto restava in cache finché un database non cambiava: nomi in chiaro per giorni, per un errore di un istante."""
    assert db.valori_anagrafici() == {NOTO}
    un_db.update(conn=_Conn(sqlite3.OperationalError("disk I/O error")), sig=(2,))
    assert db.valori_anagrafici() == {NOTO}, "si tengono quelli di prima"
    un_db["conn"] = _Conn()
    assert db.valori_anagrafici() == {NOTO} and db._ANAGRAFICA[0] == (2,)


def test_anche_se_e_la_prima_lettura_a_fallire_non_si_ricorda_il_vuoto(un_db):
    un_db["conn"] = _Conn(sqlite3.OperationalError("disk I/O error"))
    assert db.valori_anagrafici() == set()
    un_db["conn"] = _Conn()
    assert db.valori_anagrafici() == {NOTO}


def test_un_archivio_che_non_si_apre_non_scopre_i_nomi_degli_altri(un_db, monkeypatch):
    """L'errore dell'apertura risaliva, e chi chiama ripiegava su «nessun nome noto» per TUTTI gli archivi."""
    monkeypatch.setattr(db, "_DBS", {"rotto": "x", "sano": "y"})

    def apri(nome):
        if nome == "rotto":
            raise sqlite3.OperationalError("unable to open database file")
        return _Conn()
    monkeypatch.setattr(db, "_open", apri)
    assert db.valori_anagrafici() == {NOTO}
    assert db._ANAGRAFICA[0] == (), "il giro non è buono: la chiamata dopo riprova"


def test_una_riga_sola_oltre_il_tetto_si_legge_almeno_all_inizio(monkeypatch):
    monkeypatch.setattr(db, "RISPOSTA_MAX_CARATTERI", 100)
    riga, dopo = db._tronca_righe([{"uuid": "a", "content": "x" * 500}, {"uuid": "b", "content": "y"}], 0)
    assert riga["content"].startswith("x" * 100 + " …") and "500" in riga["content"] and "max_chars" in dopo["content"]


def test_senza_la_tabella_non_c_e_niente_da_mascherare():
    assert redazione.valori_noti(sqlite3.connect(":memory:")) == set()


def test_una_risposta_ha_un_tetto_e_le_righe_restano(monkeypatch):
    monkeypatch.setattr(db, "RISPOSTA_MAX_CARATTERI", 100)
    righe = db._tronca_righe([{"uuid": str(i), "content": "x" * 40} for i in range(5)], 0)
    assert [r["uuid"] for r in righe] == list("01234")
    assert [r["content"] == "x" * 40 for r in righe] == [True, True, False, False, False]
    assert "max_chars" in righe[2]["content"]


def test_una_domanda_lunga_come_un_documento_si_rifiuta_e_lo_dice():
    lungo = "parola " * 2000
    for argomenti in ((lungo, None), ("breve", [lungo])):
        with pytest.raises(ValueError, match="scrivi la domanda"):
            semantica.testi_della_ricerca(*argomenti)
    assert semantica.testi_della_ricerca("x" * semantica.TESTO_RICERCA_MAX, None)
