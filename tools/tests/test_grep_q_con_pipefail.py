"""Nessuno script passa una variabile a `grep -q` con una pipe (22/12/2026).

`echo "$OUT" | grep -q X` sotto `set -o pipefail` sbaglia A CASO: `grep -q` esce alla prima riga
trovata, `echo` sta ancora scrivendo e muore di SIGPIPE, e la pipeline riuscita diventa falsa. Una
prova verde era rossa col PC carico, con la riga cercata stampata lì sotto; in `deploy.sh` la stessa
forma decideva se un'installazione era fallita. Se n'era già sospettato ad agosto, senza riprodurlo:
dipende da dove cade la riga trovata, e qui sotto cade sempre male. La forma giusta: `grep -q X <<<"$OUT"`.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

RADICE = Path(__file__).resolve().parents[2]
FORMA = re.compile(r"\b(?:echo|printf)\b[^|#]*\|(?:[^|#]*\|)?\s*grep\s+(?:-\S+\s+)*?-[a-zA-Z]*q")


def _colpevoli(testo: str) -> list[int]:
    righe = testo.replace("\\\n", "  ").splitlines()
    return [n for n, r in enumerate(righe, 1)
            if not r.lstrip().startswith("#") and "head -1" not in r and FORMA.search(r)]


def test_nessuno_script_lo_fa():
    file = subprocess.run(["git", "ls-files", "*.sh", ".github/workflows"], cwd=RADICE, check=True,
                          capture_output=True, text=True).stdout.split()
    assert len(file) > 30, "l'elenco dei file è vuoto o quasi: la guardia non guarda niente"
    trovati = {f: n for f in file if (n := _colpevoli((RADICE / f).read_text(encoding="utf-8")))}
    assert not trovati, f'scrivi `grep -q … <<<"$VAR"` (righe, contando unite quelle con \\): {trovati}'


@pytest.mark.parametrize("riga", [
    'echo "$OUT" | grep -q ENV_OK || die', "if printf '%s' \"$x\" | grep -qiE 'a|b'; then",
    'echo "$OUT" | grep -Eq -- "$1"', "printf '%s\\n' \"$C\" | tr -d '\\r' | grep -qE x",
    'echo "$OUT" | grep -F -q x'])
def test_la_guardia_vede_la_forma(riga):
    assert _colpevoli(riga) == [1]


@pytest.mark.parametrize("riga", [
    'grep -q ENV_OK <<<"$OUT"', '# prima: echo "$V" | grep -q x', 'echo "$X" | grep -c x', "grep -q x file"])
def test_la_guardia_non_vede_altro(riga):
    assert _colpevoli(riga) == []


@pytest.mark.parametrize(("comando", "atteso"), [
    ('echo "$OUT" | grep -q "^prima$"', "sbaglia"), ('grep -q "^prima$" <<<"$OUT"', "regge")])
def test_il_difetto_e_la_cura_si_vedono_davvero(comando, atteso):
    codice = f'set -o pipefail; OUT="$(echo prima; seq 1 60000)"; for i in 1 2 3 4 5; do {comando} || exit 1; done'
    r = subprocess.run(["bash", "-c", codice], capture_output=True)
    assert ("regge" if r.returncode == 0 else "sbaglia") == atteso
