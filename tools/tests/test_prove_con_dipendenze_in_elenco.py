"""Una prova di archive-mcp che vuole una dipendenza si salta nel passo senza dipendenze, e gira solo se il suo file è nominato
nell'altro. Un file nuovo fuori dall'elenco non girerebbe mai, e resterebbe verde (quasi successo il 02/01/2027)."""
from __future__ import annotations

import re
from fnmatch import fnmatch
from pathlib import Path

RADICE = Path(__file__).resolve().parents[2]
PROVE = RADICE / "services" / "archive-mcp" / "tests"


def _fuori(elenco: str, prove: Path = PROVE) -> list[str]:
    nominati = re.findall(r"tests/(test_[\w*]+\.py)", elenco)
    vogliono = [f.name for f in sorted(prove.glob("test_*.py"))
                if re.search(r"^(?:\w+ = )?pytest\.importorskip\(", f.read_text(encoding="utf-8"), re.M)]
    assert vogliono, "nessuna prova con dipendenze: è cambiata la forma dell'importorskip"
    return [n for n in vogliono if not any(fnmatch(n, x) for x in nominati)]


def test_chi_vuole_una_dipendenza_e_nell_elenco_della_ci_e_del_controllo_locale() -> None:
    ci = (RADICE / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    passo = ci[ci.index("name: Test archive-mcp /health (deps del lock)"):][:2000]
    locale = (RADICE / "tools" / "check.sh").read_text(encoding="utf-8")
    passo_locale = locale[locale.index('passo "archive-mcp /health e indice (deps del lock)"'):][:1500]
    assert _fuori(passo) == [] and _fuori(passo_locale) == []


def test_un_file_fuori_dall_elenco_si_vede(tmp_path: Path) -> None:
    (tmp_path / "test_nuovo.py").write_text('import pytest\npytest.importorskip("numpy")\n')
    (tmp_path / "test_vero_01.py").write_text('import pytest\nnp = pytest.importorskip("numpy")\n')
    (tmp_path / "test_semplice.py").write_text("def test_x(): pass\n")
    assert _fuori("pytest tests/test_health.py tests/test_vero_*.py", tmp_path) == ["test_nuovo.py"]
