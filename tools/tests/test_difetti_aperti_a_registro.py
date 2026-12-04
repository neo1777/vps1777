"""Un difetto aperto scritto in un commento deve avere una riga a registro (04/12/2026).

Dal 12/10/2026 il commento di un overlay diceva, in maiuscolo, che il pannello di gestione non
era raggiungibile come la documentazione prometteva. Era vero, era scritto, e non stava da
nessun'altra parte: né nel registro di sicurezza, né in una issue, né nei documenti. È rimasto
lì due mesi, finché l'ha ritrovato un lettore esterno. Un avviso in un commento lo legge solo
chi apre quel file.

Qui: ogni marcatore di difetto aperto in un file del repo cita, nelle righe vicine, una voce del
registro di sicurezza (`H` e un numero) o una issue (`#` e un numero)."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

RADICE = Path(__file__).resolve().parents[2]
MARCATORE = "DIFETTO " + "APERTO"          # spezzato: questo file non deve trovare sé stesso
RIFERIMENTO = re.compile(r"\bH\d{1,3}\b|#\d{2,5}\b")
VICINO = 10                                # righe dopo il marcatore in cui cercare il riferimento
# dove la parola è storia o citazione, non un avviso vivo
ESENTI = ("CHANGELOG.md",)


def _tracciati() -> list[Path]:
    uscita = subprocess.run(["git", "ls-files"], cwd=RADICE, capture_output=True, text=True,
                            check=True).stdout
    return [RADICE / riga for riga in uscita.splitlines() if riga and riga not in ESENTI]


def _senza_riferimento(testo: str) -> list[int]:
    righe = testo.splitlines()
    return [i + 1 for i, riga in enumerate(righe)
            if MARCATORE in riga and not RIFERIMENTO.search("\n".join(righe[i:i + VICINO]))]


def test_ogni_difetto_aperto_cita_il_registro_o_una_issue():
    scoperti = []
    for percorso in _tracciati():
        try:
            testo = percorso.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        scoperti += [f"{percorso.relative_to(RADICE)}:{n}" for n in _senza_riferimento(testo)]
    assert not scoperti, (
        "difetti aperti scritti solo in un commento: aprono una voce in security/findings.yml o "
        f"una issue, e la citano accanto al marcatore: {scoperti}")


def test_il_controllo_sa_dire_di_no_e_di_si():
    assert _senza_riferimento(f"# {MARCATORE}: la porta non si pubblica\n# e nessuno lo sa\n") == [1]
    assert _senza_riferimento(f"# {MARCATORE} (H111): la porta non si pubblica\n") == []
    assert _senza_riferimento(f"# {MARCATORE}: vedi sotto\n#\n# issue #742\n") == []
