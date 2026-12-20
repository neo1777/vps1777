"""`hmac.compare_digest` si chiama sui byte, mai su due stringhe (H116, 20/12/2026).

Su due `str` la funzione solleva TypeError se una delle due ha un carattere non ASCII. Quando una
delle due arriva da fuori, chiunque ne fa un 500 a richiesta invece del rifiuto. La cura era stata
fatta sei volte, un posto alla volta (OAuth, le rotte interne, il proxy, i link firmati, la
conferma, l'endpoint interno di nb1777), e la Mini App era rimasta: nessuno aveva cercato tutte le
copie. Questa prova le cerca tutte: ogni argomento di `compare_digest` nel codice dei servizi deve
essere la chiamata di un `.encode(…)` o di un `.digest()`, cioè byte per costruzione.
"""
from __future__ import annotations

import ast
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]


def _byte_per_costruzione(nodo: ast.expr) -> bool:
    return (isinstance(nodo, ast.Call) and isinstance(nodo.func, ast.Attribute)
            and nodo.func.attr in {"encode", "digest"})


def _chiamate(albero: ast.AST):
    for n in ast.walk(albero):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) \
                and n.func.attr == "compare_digest":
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
                        "(usa .encode() o .digest()): " + ", ".join(storte))


def test_la_prova_vede_una_chiamata_su_stringhe():
    storta = ast.parse("import hmac\nhmac.compare_digest(a, b.encode())\n")
    (c,) = list(_chiamate(storta))
    assert not all(_byte_per_costruzione(a) for a in c.args)
    giusta = ast.parse("hmac.compare_digest(a.encode('utf-8'), h.digest())\n")
    (c,) = list(_chiamate(giusta))
    assert all(_byte_per_costruzione(a) for a in c.args)
