#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Le sezioni già rilasciate del CHANGELOG non cambiano: una voce nuova sta sotto «Non rilasciato».

PERCHÉ ESISTE. Una voce scritta in un ramo PRIMA di un rilascio, dopo il merge di main, finisce
sotto la versione appena uscita, e git non segnala un conflitto: le righe attorno sono le stesse.
È successo più di una volta (30/11/2026), e chi legge il CHANGELOG crede che la cura sia in una
versione che non la contiene. Fin qui lo fermava solo una rilettura a mano dopo ogni merge.

COSA GUARDA. Il `CHANGELOG.md` di adesso contro quello della BASE (il punto da cui il ramo si
stacca da `--base`, di solito `origin/main`; se il ramo È la base, il commit precedente). La parte
rilasciata della base (dal primo titolo `## [X.Y.Z]` in giù) deve essere la CODA, identica, del
file di adesso. Sopra quella coda si scrive liberamente: è «Non rilasciato», oppure la sezione
nuova che un rilascio apre.

COSA NON GUARDA. Che la voce nuova sia giusta, o che ci sia. Una correzione VOLUTA a una sezione
rilasciata (un refuso, una voce da rimettere sotto la versione giusta) passa con `--ammetti`,
che dice dove e esce 0: la CI lo usa solo se il corpo della PR ha una riga
`CHANGELOG-rilasciato: <perché>`.

Uso:   python3 tools/changelog-rilasciato.py [--repo DIR] [--base RIF]
       python3 tools/changelog-rilasciato.py --autoprova
Esce:  0 la storia rilasciata è intatta · 1 è cambiata · 2 non ho potuto guardare.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path

NOME = "CHANGELOG.md"
_RILASCIO = re.compile(r"^## \[\d+\.\d+\.\d+[^\]]*\]", re.M)


def rilasciata(testo: str) -> str | None:
    """Dal primo titolo di una versione in giù; None se non ce n'è nessuno."""
    m = _RILASCIO.search(testo)
    return testo[m.start():] if m else None


def _git(repo: Path, *argomenti: str) -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(repo), *argomenti], capture_output=True, text=True,
                           timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def punto_di_confronto(repo: Path, base: str) -> str | None:
    """Il commit con cui confrontare: dove il ramo si stacca dalla base; se è la base stessa
    (un push su main), il suo primo genitore."""
    testa, radice = _git(repo, "rev-parse", "HEAD"), _git(repo, "merge-base", base, "HEAD")
    if not testa or not radice:
        return None
    if radice.strip() != testa.strip():
        return radice.strip()
    genitore = _git(repo, "rev-parse", "HEAD^")
    return genitore.strip() if genitore else None


def controlla(repo: Path, base: str) -> tuple[int, str]:
    file = repo / NOME
    if not file.is_file():
        return 2, f"{NOME} non c'è: non ho guardato"
    punto = punto_di_confronto(repo, base)
    if punto is None:
        return 2, (f"non trovo il punto di confronto con «{base}» (storia corta? serve la storia "
                   "intera, `fetch-depth: 0`): non ho guardato, e non è un verde")
    prima = _git(repo, "show", f"{punto}:{NOME}")
    if prima is None:
        return 0, f"nella base ({punto[:7]}) {NOME} non c'era: niente di rilasciato da tenere fermo"
    coda = rilasciata(prima)
    if coda is None:
        return 0, f"nella base ({punto[:7]}) nessuna versione rilasciata: niente da tenere fermo"
    adesso = file.read_text(encoding="utf-8")
    if adesso.endswith(coda):
        return 0, f"la storia rilasciata è quella della base ({punto[:7]}), riga per riga"
    return 1, _dove_cambia(adesso, coda, punto)


def _dove_cambia(adesso: str, coda: str, punto: str) -> str:
    """La prima riga, partendo dal fondo, in cui i due testi non coincidono, con la sua sezione."""
    a, c = adesso.splitlines(), coda.splitlines()
    i = 1
    while i <= min(len(a), len(c)) and a[-i] == c[-i]:
        i += 1
    riga = len(a) - i + 1
    sezione = next((r for r in reversed(a[:max(riga, 1)]) if r.startswith("## [")), "(in testa)")
    cosa = a[-i].strip()[:90] if i <= len(a) else "(righe tolte)"
    return (f"{NOME} riga {riga}, sezione «{sezione}»: diversa dalla base ({punto[:7]}). Una sezione "
            f"già rilasciata non cambia: se è una voce nuova, spostala sotto «Non rilasciato». "
            f"Riga: {cosa}")


# ── autoprova ─────────────────────────────────────────────────────────────────

_BASE = "# Changelog\n\n## [Non rilasciato]\n\n## [0.2.0] — 2026-01-02\n\n### Corretto\n- b\n\n## [0.1.0] — 2026-01-01\n\n- a\n"


def _repo_finto(cartella: Path, dopo: str | None, *, sul_ramo: bool = True) -> Path:
    def g(*a: str) -> None:
        subprocess.run(["git", "-C", str(cartella), "-c", "user.name=prova",
                        "-c", "user.email=prova@example.invalid", "-c", "commit.gpgsign=false",
                        *a], check=True, capture_output=True, timeout=60)
    subprocess.run(["git", "init", "-q", "-b", "main", str(cartella)], check=True, timeout=60)
    (cartella / NOME).write_text(_BASE, encoding="utf-8")
    g("add", NOME)
    g("commit", "-q", "--no-verify", "-m", "base")
    if sul_ramo:
        g("checkout", "-q", "-b", "ramo")
    if dopo is None:
        (cartella / NOME).unlink()
    else:
        (cartella / NOME).write_text(dopo, encoding="utf-8")
        g("add", NOME)
        g("commit", "-q", "--no-verify", "-m", "dopo")
    return cartella


def autoprova() -> int:
    """Pianta ogni caso in un repo vero e pretende l'esito giusto."""
    voce = _BASE.replace("## [Non rilasciato]\n", "## [Non rilasciato]\n\n### Corretto\n- nuova\n")
    casi = [
        ("una voce sotto «Non rilasciato»", voce, True, 0),
        ("la voce finita sotto la versione uscita", _BASE.replace("- b\n", "- b\n- nuova\n"), True, 1),
        ("una riga tolta da una versione vecchia", _BASE.replace("- a\n", ""), True, 1),
        ("un refuso corretto in una versione vecchia", _BASE.replace("- a\n", "- A\n"), True, 1),
        ("un rilascio: «Non rilasciato» diventa una versione", voce.replace(
            "## [Non rilasciato]\n", "## [Non rilasciato]\n\n## [0.3.0] — 2026-01-03\n"), True, 0),
        ("lo stesso, su main (confronto col commit prima)", _BASE.replace("- b\n", "- b\n- x\n"), False, 1),
        ("una voce buona, su main", voce, False, 0),
        ("il CHANGELOG cancellato", None, True, 2),
    ]
    sbagliati = 0
    for nome, dopo, sul_ramo, atteso in casi:
        with tempfile.TemporaryDirectory() as d:
            esito, _ = controlla(_repo_finto(Path(d), dopo, sul_ramo=sul_ramo), "main")
        ok = esito == atteso
        sbagliati += not ok
        print(f"  {'✅' if ok else '🔴'} {nome} → esito {esito} (atteso {atteso})")
    with tempfile.TemporaryDirectory() as d:
        esito, _ = controlla(_repo_finto(Path(d), voce), "ramo-che-non-esiste")
    ok = esito == 2
    sbagliati += not ok
    print(f"  {'✅' if ok else '🔴'} una base che non esiste → esito {esito} (atteso 2: non è un verde)")
    if sbagliati:
        print(f"🔴 autoprova: {sbagliati} casi sbagliati: il guardiano non dice quello che deve")
        return 1
    print("✅ autoprova: sa dire di no a una sezione rilasciata che cambia, e sì a una voce nuova")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--ammetti", action="store_true",
                    help="una correzione VOLUTA a una sezione rilasciata: dice dove, ed esce 0")
    ap.add_argument("--autoprova", action="store_true")
    a = ap.parse_args()
    if a.autoprova:
        return autoprova()
    esito, detto = controlla(a.repo, a.base)
    if esito == 1 and a.ammetti:
        print(f"⚠️  ammesso a mano: {detto}")
        return 0
    print(f"{ {0: '✅', 1: '🔴', 2: '⚪'}[esito] } {detto}")
    return esito


if __name__ == "__main__":
    sys.exit(main())
