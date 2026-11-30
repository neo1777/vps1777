"""R4b, «la password nuda»: ogni esclusione ha il suo caso, e ogni soglia il suo.

`test_no_leaks.py` prova un positivo e dieci righe innocue viste sul repo. Qui la regola è
presa pezzo per pezzo: per ogni cosa che R4b lascia stare c'è un valore che verrebbe segnalato
se quella sola esclusione sparisse, e per ogni soglia un valore che sta appena sotto. Misurato
il 30/11/2026 piantando i guasti uno per uno: quelle prove ne vedevano uno su ventitré.

I valori sono composti per concatenazione: scritti interi farebbero scattare il gate su questo
stesso file.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "check_no_leaks_r4b", Path(__file__).resolve().parents[2] / "security" / "check_no_leaks.py")
g = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(g)


def _p(*pezzi: str) -> str:
    return "".join(pezzi)


BUONA = _p("Qw3", "!rTy", "7uIo")        # ha la forma: simbolo raro dentro, quattro classi, una cifra


def test_il_valore_di_riferimento_e_segnalato():
    assert g.righe_password_nuda(BUONA) == [1]
    assert g.righe_password_nuda("prima riga\n" + BUONA) == [2]


@pytest.mark.parametrize("perche,valore", [
    ("troppo corto", _p("Qw3", "!rTy7")),
    ("senza una cifra", _p("QwE", "!rTy", "UiOp")),
    ("un indirizzo email", _p("u@", "Qw3!rTy7", ".it")),
    ("un percorso", _p("Qw3!rTy7", "/uIo")),
    ("una variabile", _p("$", "VARIABILE9", "!abc")),
    ("un commento", _p("#", "Qw3!rTy7uIo")),
    ("un'assegnazione", _p("Qw3!rTy7", "=uIo")),
    ("un digest", _p("sha1", ":Qw3!rTy7u")),
    ("del codice", _p("Qw3!rTy7", "(uIo")),
    ("un elenco con la virgola", _p("Qw3!rTy7", ",uIo")),
    ("una stringa di formato", _p("%s", "9a!Bcdefgh")),
    ("un prompt di shell", _p("@ff_9f5", "RW2:b!8-")),
    ("un indirizzo web", _p("www.", "9a!Bcdefg")),
    ("una versione", _p("v0.98.34", "!Qq")),
])
def test_cio_che_ha_l_aspetto_di_un_altra_cosa_non_e_segnalato(perche, valore):
    assert g.righe_password_nuda(valore) == [], perche


@pytest.mark.parametrize("perche,valore", [
    ("il simbolo raro sta solo agli estremi", _p("-461f~aT", "430T80%")),
    ("due sole classi di caratteri", _p("64#116@", "275~@!?38")),
    ("entropia sotto la soglia", _p("4!$?WW", "^+??7")),
])
def test_sotto_ogni_soglia_non_e_segnalato(perche, valore):
    assert g.righe_password_nuda(valore) == [], perche


def test_gli_involucri_si_tolgono_prima_di_guardare():
    for aperto, chiuso in (("(", ")"), ("«", "»"), ("`", "`"), ('"', '".')):
        assert g.righe_password_nuda(aperto + BUONA + chiuso) == [1], aperto


def test_una_riga_si_segnala_una_volta_sola():
    assert g.righe_password_nuda(BUONA + " " + _p("Zx9", "!kQ7f", "Lm2w")) == [1]
