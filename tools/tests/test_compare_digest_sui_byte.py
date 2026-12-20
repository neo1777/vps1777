"""`hmac.compare_digest` si chiama sui byte, mai su due stringhe (H116, 20/12/2026).

Su due `str` la funzione solleva TypeError se una delle due ha un carattere non ASCII. Quando una
delle due arriva da fuori, chiunque ne fa un 500 a richiesta invece del rifiuto. La cura era stata
fatta sei volte, un posto alla volta (OAuth, le rotte interne, il proxy, i link firmati, la
conferma, l'endpoint interno di nb1777), e la Mini App era rimasta: nessuno aveva cercato tutte le
copie. Questa prova le cerca tutte: ogni argomento di `compare_digest` nel codice dei servizi deve
essere la chiamata di un `.encode(…, "surrogatepass")` o di un `.digest()`, cioè byte per
costruzione, e senza un errore nemmeno su un surrogato solitario.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]


def _byte_per_costruzione(nodo: ast.expr) -> bool:
    """Un `.digest()`, o un `.encode(…, "surrogatepass")`: anche un surrogato solitario (che il
    JSON di un corpo o degli argomenti di uno strumento ammette) diventa byte invece di un errore."""
    if not (isinstance(nodo, ast.Call) and isinstance(nodo.func, ast.Attribute)):
        return False
    if nodo.func.attr == "digest":
        return True
    return nodo.func.attr == "encode" and any(
        isinstance(a, ast.Constant) and a.value == "surrogatepass" for a in nodo.args)


def _chiamate(albero: ast.AST):
    """`hmac.compare_digest(…)` e anche `compare_digest(…)` importato col suo nome (Sagoma)."""
    for n in ast.walk(albero):
        if isinstance(n, ast.Call) and (
                (isinstance(n.func, ast.Attribute) and n.func.attr == "compare_digest")
                or (isinstance(n.func, ast.Name) and n.func.id == "compare_digest")):
            yield n


def test_ogni_compare_digest_dei_servizi_confronta_byte():
    file = sorted(_ROOT.glob("services/*/app/**/*.py"))
    assert len(file) > 20, "non ho trovato il codice dei servizi"
    trovate, storte = 0, []
    for f in file:
        for c in _chiamate(ast.parse(f.read_text(encoding="utf-8"))):
            trovate += 1
            if not all(_byte_per_costruzione(a) for a in c.args):
                storte.append(f"{f.relative_to(_ROOT)}:{c.lineno}")
    assert trovate >= 7, f"ne aspettavo almeno sette, ne ho trovate {trovate}"
    assert not storte, ("compare_digest su argomenti che non sono byte per costruzione "
                        "(usa .encode(\"utf-8\", \"surrogatepass\") o .digest()): "
                        + ", ".join(storte))


@pytest.mark.parametrize("codice, giusta", [
    ("hmac.compare_digest(a, b.encode('utf-8', 'surrogatepass'))", False),     # una stringa
    ("hmac.compare_digest(a.encode(), h.digest())", False),                    # encode senza surrogatepass
    ("hmac.compare_digest(a.encode('ascii'), h.digest())", False),
    ("compare_digest(a, b)", False),                                           # importata col nome
    ("hmac.compare_digest(a.encode('utf-8', 'surrogatepass'), h.digest())", True),
    ("compare_digest(x.digest(), y.digest())", True),
])
def test_la_prova_distingue(codice, giusta):
    (c,) = list(_chiamate(ast.parse(codice)))
    assert all(_byte_per_costruzione(a) for a in c.args) is giusta
