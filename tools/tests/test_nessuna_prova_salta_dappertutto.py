"""Una prova che chiede le dipendenze del servizio deve stare nel giro che le ha (27/12/2026).

Le suite di alcuni servizi girano due volte: tutta la cartella senza dipendenze, e un ELENCO di file con le
dipendenze del lock. Un file nuovo che comincia con `pytest.importorskip` e che nessuno aggiunge all'elenco salta nel
primo giro e nel secondo non c'è: verde senza aver provato niente. È successo con `test_tetti_e_anagrafica.py`, e se
n'è accorto chi l'ha lanciato a mano per contarne le prove.
"""
from __future__ import annotations

import re
from fnmatch import fnmatch
from pathlib import Path

import pytest

RADICE = Path(__file__).resolve().parents[2]
CHIEDE = re.compile(r"^(?:\w+ = )?pytest\.importorskip\(", re.M)
# i servizi la cui cartella `tests` gira anche senza dipendenze (gli altri girano solo con le loro)
SERVIZI = ("archive-mcp", "nb1777-bot")


def _elencati(testo: str) -> list[str]:
    return re.findall(r"tests/(test_[\w*]+\.py)", testo)


@pytest.mark.parametrize("giro", [".github/workflows/ci.yml", "tools/check.sh"])
@pytest.mark.parametrize("servizio", SERVIZI)
def test_chi_chiede_le_dipendenze_sta_nell_elenco_di_chi_le_ha(servizio: str, giro: str) -> None:
    elenco = _elencati((RADICE / giro).read_text(encoding="utf-8"))
    chi = [f.name for f in sorted((RADICE / "services" / servizio / "tests").glob("test_*.py"))
           if CHIEDE.search(f.read_text(encoding="utf-8"))]
    assert chi, f"{servizio}: nessun file chiede dipendenze, questa prova non misura più niente"
    fuori = [n for n in chi if not any(fnmatch(n, modello) for modello in elenco)]
    assert not fuori, f"{giro}: saltano in ogni giro, vanno aggiunti all'elenco con le dipendenze: {fuori}"
