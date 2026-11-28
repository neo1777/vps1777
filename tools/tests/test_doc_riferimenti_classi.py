"""Le classi dei riferimenti che `tools/doc-riferimenti.py` riconosce nei documenti.

Il presidio aveva solo la sua autoprova (un riferimento finto, e deve cadere). Qui ogni classe ha
il suo caso, iniettato in un documento vero: assoluto, creato a esecuzione, esatto dalla radice,
esatto accanto al documento, impreciso (il nome esiste, altrove), atteso, introvabile.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest

RADICE = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def dr():
    spec = importlib.util.spec_from_file_location("doc_riferimenti_classi", RADICE / "tools" / "doc-riferimenti.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    prima = os.getcwd()
    os.chdir(RADICE)
    yield m
    os.chdir(prima)


def _delta(dr, testo: str, dove: str = "docs/OPS.md"):
    base, imp0, intr0, _ = dr.analizza()
    con, imp, intr, _ = dr.analizza((dove, "\n" + testo))
    return ({k: con[k] - base[k] for k in con if con[k] != base[k]},
            {k: v for k, v in imp.items() if k not in imp0},
            {k: v for k, v in intr.items() if k not in intr0})


@pytest.mark.parametrize("riferimento, classe", [
    ("/etc/qualcosa.conf", "assoluti"),
    ("var/esito-finto.json", "runtime"),
    ("tools/vps1777.py", "esatti"),          # dalla radice
    ("CLI.md", "esatti"),                    # accanto al documento (docs/)
])
def test_le_classi_che_si_contano_e_basta(dr, riferimento, classe):
    conteggi, imprecisi, introvabili = _delta(dr, f"`{riferimento}`")
    assert conteggi == {classe: 1} and not imprecisi and not introvabili


def test_un_nome_che_esiste_altrove_e_impreciso(dr):
    conteggi, imprecisi, introvabili = _delta(dr, "`cartella-finta/vps1777.py`")
    assert conteggi == {"imprecisi": 1} and not introvabili
    assert imprecisi == {"cartella-finta/vps1777.py": {"docs/OPS.md"}}


def test_un_file_che_non_esiste_e_introvabile(dr):
    conteggi, imprecisi, introvabili = _delta(dr, "`tools/strumento-che-non-esiste-zz.sh`")
    assert conteggi == {} and not imprecisi
    assert introvabili == {"tools/strumento-che-non-esiste-zz.sh": {"docs/OPS.md"}}


def test_un_atteso_non_si_conta_e_non_si_accusa(dr):
    atteso = next(iter(dr.ATTESI))
    assert _delta(dr, f"`{atteso}`") == ({}, {}, {})
