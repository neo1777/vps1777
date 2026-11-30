"""H62: una voce `partial` del registro di sicurezza dice, in una riga, che cosa resta aperto.

La regola stava solo dentro `security/check_findings.py`, e l'evidenza di H62 puntava a quel
file e al registro stesso: tolto l'ago, il checker non partiva o parlava d'altro, e nessun
rosso nominava H62 (misurato il 30/11/2026 da chi cura lo standard). Qui la regola ha una
prova sua, e l'evidenza di H62 sta su questo file.

Stdlib sola, come le altre prove del checker in questa cartella: `check_findings.py` importa
`yaml`, quindi la funzione si estrae dal sorgente invece di importare il modulo.
"""
from __future__ import annotations

import ast
from pathlib import Path

_GATE = Path(__file__).resolve().parents[2] / "security" / "check_findings.py"


def _regola():
    albero = ast.parse(_GATE.read_text(encoding="utf-8"))
    corpo = [n for n in albero.body
             if isinstance(n, ast.FunctionDef) and n.name in ("fail", "check_resta_aperto")]
    assert len(corpo) == 2, "check_findings.py non ha più `fail` o `check_resta_aperto`"
    for n in corpo:
        n.returns = None
        for a in n.args.args:
            a.annotation = None
    ns: dict = {}
    exec(compile(ast.Module(body=corpo, type_ignores=[]), "<estratto>", "exec"), ns)
    return ns["check_resta_aperto"]


def _errori(voce: dict) -> list[str]:
    errori: list[str] = []
    _regola()(voce, errori)
    return errori


def test_una_voce_parziale_senza_resta_aperto_e_un_errore_che_la_nomina():
    for voce in ({"id": "H900", "status": "partial"},
                 {"id": "H900", "status": "partial", "resta_aperto": "   \n"}):
        errori = _errori(voce)
        assert len(errori) == 1 and errori[0].startswith("H900: è `partial` ma non dice COSA RESTA APERTO")


def test_una_voce_parziale_che_lo_dice_in_una_riga_passa():
    assert _errori({"id": "H900", "status": "partial", "resta_aperto": "manca la prova sul vero"}) == []


def test_resta_aperto_non_e_un_secondo_missing():
    errori = _errori({"id": "H900", "status": "partial", "resta_aperto": "x" * 401})
    assert len(errori) == 1 and "`resta_aperto` è lungo 401 caratteri" in errori[0]
    assert _errori({"id": "H900", "status": "partial", "resta_aperto": "x" * 400}) == []


def test_la_regola_tocca_solo_le_voci_parziali():
    for stato in ("closed", "open", "wontfix", None):
        assert _errori({"id": "H900", "status": stato}) == []
