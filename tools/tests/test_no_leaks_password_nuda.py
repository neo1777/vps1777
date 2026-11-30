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
])
def test_cio_che_e_troppo_debole_non_e_segnalato(perche, valore):
    assert g._troppo_debole_per_una_password(valore), perche
    assert g.righe_password_nuda(valore) == [], perche


# Un valore per ogni riga della tabella delle esclusioni: ha la forma di una password, e la sola
# cosa che lo salva è quella riga (misurato togliendo le righe una per una). Le due senza valore
# sono dichiarate nella tabella stessa: non si è trovato un caso che solo loro salvano.
SALVATO_DA = {
    "un valore già redatto": _p("nota", "[REDATTO]", "9a!Bcd7Qx"),
    "un indirizzo email": _p("u@", "Qw3!rTy7", ".it"),
    "un percorso o un URL": _p("Qw3!rTy7", "/uIo"),
    "una variabile": _p("$", "VARIABILE9", "!abc"),
    "un commento o un'intestazione": _p("#", "Qw3!rTy7uIo"),
    "un'assegnazione o un pin": _p("Qw3!rTy7", "=uIo"),
    "il digest di un'immagine": _p("sha1", ":Qw3!rTy7u"),
    "del codice": _p("Qw3!rTy7", "(uIo"),
    "un elenco": _p("Qw3!rTy7", ",uIo"),
    "una stringa di formato": _p("%s", "9a!Bcdefgh"),
    "un prompt di shell": _p("@ff_9f5", "RW2:b!8-"),
    "un indirizzo web scritto senza schema": _p("www.", "9a!Bcdefg"),
    "una forma nota che non è una password": _p("v0.98.34", "!Qq"),
}
SENZA_UN_CASO_SOLO_LORO = {"una menzione", "un nome di pacchetto"}


@pytest.mark.parametrize("nome", sorted(SALVATO_DA))
def test_ogni_esclusione_salva_il_suo_valore_ed_e_lei_a_salvarlo(nome):
    valore = SALVATO_DA[nome]
    assert g.righe_password_nuda(valore) == [], nome
    assert g._aspetto_di_altro(valore) == nome, "lo salva un'altra riga, o nessuna"
    assert g._ha_la_forma_di_una_password(valore), "senza l'esclusione sarebbe segnalato"


def test_ogni_riga_della_tabella_ha_la_sua_prova_o_dice_perche_no():
    nomi = [nome for nome, _ in g._ASPETTO_DI_ALTRO]
    assert len(nomi) == len(set(nomi))
    assert set(nomi) == set(SALVATO_DA) | SENZA_UN_CASO_SOLO_LORO


def test_un_valore_col_marcatore_di_redazione_in_mezzo_passa_e_senza_no():
    assert g.righe_password_nuda(_p("nota", "[REDATTO]", "9a!Bcd7Qx")) == []
    assert g.righe_password_nuda(_p("notax", "9a!Bcd7Qx", "zz")) == [1]


def test_il_marcatore_di_redazione_in_testa_vale_anche_senza_spazio():
    """Prima era segnalato: la quadra iniziale è un involucro, e tolta quella il marcatore non
    si riconosceva più. Lo stesso valore senza marcatore resta segnalato."""
    assert g.righe_password_nuda(_p("[REDATTO", ":9a!Bcd7Qx]")) == []
    assert g.righe_password_nuda(_p("[", "9a!Bcd7Qx", "zz]")) == [1]
    assert g.righe_password_nuda(_p("[redatto", ":9a!Bcd7Qx]")) == [1], "solo il marcatore scritto com'è"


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
