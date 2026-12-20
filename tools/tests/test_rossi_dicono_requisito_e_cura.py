"""Il rosso dei controlli del repo dice quale requisito prova e come si cura (LEG-02 dello standard 1777).

Lo standard pianta un guasto per ogni controllo che il repo dichiara, lo fa diventare rosso e legge
l'uscita: deve nominare l'id del requisito (in una riga qualunque) e avere una riga che comincia con
«cura:» o «fix:», anche dopo spazi o un segno. Il riscontro del 19/12/2026 trovava sei comandi senza:
il registro dei rilievi (VER-05), la complessità (QUA-04), il gate dei segreti, ruff e due classi
dello scanner (VER-08). Qui si fa diventare rosso ognuno, e si legge l'uscita con la stessa
espressione dello standard (`RE_RIGA_CURA` in strumenti/controlli_repo.py).
"""
from __future__ import annotations

import contextlib
import datetime
import importlib.util
import io
import re
import subprocess
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
RIGA_CURA = re.compile(r"^[^\w\n]*(?:cura|fix)\s*:", re.I | re.M)


def _dice(uscita: str, requisito: str) -> None:
    assert re.search(rf"(?<!\w){requisito}(?!\w)", uscita), f"non nomina {requisito}:\n{uscita}"
    assert RIGA_CURA.search(uscita), f"nessuna riga che comincia con «cura:»:\n{uscita}"


def _carica(nome: str, percorso: Path):
    spec = importlib.util.spec_from_file_location(nome, percorso)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_complessita_ogni_rosso_ha_la_sua_cura():
    """Non una cura sola in fondo: ogni rosso ha la sua, perché ognuno chiede una strada diversa."""
    c = _carica("complessita_leg02", _ROOT / "tools" / "complessita.py")
    oggi = datetime.date(2030, 1, 1)
    censimento = {"soglia": 10, "fine_semina": "2029-01-01", "funzioni": {
        "a.py::morta": {"stato": "da-esaminare", "complessita": 12},
        "a.py::cresciuta": {"stato": "da-esaminare", "complessita": 11},
        "a.py::scesa": {"stato": "da-esaminare", "complessita": 15},
        "a.py::deroga": {"stato": "deroga", "complessita": 13},
        "a.py::strana": {"stato": "boh", "complessita": 12},
        "a.py::senza_numero": {"stato": "da-esaminare", "complessita": "dodici"},
    }}
    misurate = {"a.py::nuova": 14, "a.py::cresciuta": 13, "a.py::scesa": 12, "a.py::deroga": 13,
                "a.py::strana": 12, "a.py::senza_numero": 12}
    rossi, _ = c.confronta(misurate, censimento, oggi)
    assert len(rossi) >= 8
    for r in rossi:
        assert RIGA_CURA.search(r), f"un rosso senza la sua cura: {r!r}"
    rossi, _ = c.confronta({}, {"soglia": 10, "fine_semina": "domani", "funzioni": {}}, oggi)
    assert rossi and all(RIGA_CURA.search(r) for r in rossi)


def test_complessita_il_rosso_stampato_nomina_qua04(monkeypatch, capsys):
    c = _carica("complessita_leg02_main", _ROOT / "tools" / "complessita.py")
    monkeypatch.setattr(c, "misura", lambda *a: {"tools/finto.py::f": 99})
    assert c.main([]) == 1
    _dice(capsys.readouterr().out, "QUA-04")


def test_check_findings_il_rosso_nomina_ver05_e_ha_la_cura():
    pytest.importorskip("yaml", reason="check_findings.py stesso richiede PyYAML")
    sys.path.insert(0, str(_ROOT / "security"))
    try:
        cf = _carica("check_findings_leg02", _ROOT / "security" / "check_findings.py")
    finally:
        sys.path.pop(0)
    uscita = io.StringIO()
    with contextlib.redirect_stdout(uscita):
        assert cf._esito(["H1: l'evidenza non c'è più"]) == 1
    _dice(uscita.getvalue(), "VER-05")


def test_check_no_leaks_il_rosso_nomina_ver08_e_ha_la_cura():
    cnl = _carica("check_no_leaks_leg02", _ROOT / "security" / "check_no_leaks.py")
    uscita = io.StringIO()
    with contextlib.redirect_stdout(uscita):
        assert cnl._referto(["un problema finto"], [], cnl._Letture()) == 1
    _dice(uscita.getvalue(), "VER-08")


def _docker_finto(tmp_path: Path, esito: int) -> dict[str, str]:
    finti = tmp_path / "bin"
    finti.mkdir()
    docker = finti / "docker"
    docker.write_text(f"#!/usr/bin/env bash\necho 'rilievo finto'\nexit {esito}\n")
    docker.chmod(0o755)
    import os
    return {**os.environ, "PATH": f"{finti}:{os.environ['PATH']}"}


@pytest.mark.parametrize("classe, file", [("contenitori", "Dockerfile"), ("dipendenze", "uv.lock")])
def test_scanner_una_classe_rossa_nomina_ver08_e_ha_la_cura(tmp_path, classe, file):
    ambiente = _docker_finto(tmp_path, 1)
    cartella = tmp_path / "src"
    cartella.mkdir()
    (cartella / file).write_text("FROM x\n" if file == "Dockerfile" else "")
    r = subprocess.run(["bash", str(_ROOT / "tools" / "scanner.sh"), classe, str(cartella)],
                       capture_output=True, text=True, timeout=60, env=ambiente)
    assert r.returncode == 1, r.stdout + r.stderr
    _dice(r.stdout, "VER-08")


def test_scanner_tutti_dice_la_cura_di_ogni_classe_rossa(tmp_path):
    ambiente = _docker_finto(tmp_path, 1)
    cartella = tmp_path / "src"
    cartella.mkdir()
    (cartella / "Dockerfile").write_text("FROM x\n")
    r = subprocess.run(["bash", str(_ROOT / "tools" / "scanner.sh"), "tutti", str(cartella)],
                       capture_output=True, text=True, timeout=120, env=ambiente)
    # vince l'esito peggiore: qui le dipendenze non hanno un lockfile, cioè «non misurato» (2)
    assert r.returncode == 2
    assert "VER-08 (standard 1777, scanner dei rilievi noti): contenitori è rosso" in r.stdout
    assert RIGA_CURA.search(r.stdout)


def test_scanner_verde_non_dice_cura(tmp_path):
    ambiente = _docker_finto(tmp_path, 0)
    cartella = tmp_path / "src"
    cartella.mkdir()
    (cartella / "Dockerfile").write_text("FROM x\n")
    r = subprocess.run(["bash", str(_ROOT / "tools" / "scanner.sh"), "contenitori", str(cartella)],
                       capture_output=True, text=True, timeout=60, env=ambiente)
    assert r.returncode == 0 and not RIGA_CURA.search(r.stdout)


@pytest.mark.parametrize("esito", [1, 0])
def test_analisi_codice_nomina_ver08_e_la_cura_solo_sul_rosso(tmp_path, esito):
    """Un ruff finto nel PATH: conta che cosa lo script aggiunge, non che cosa trova ruff."""
    import os
    finti = tmp_path / "bin"
    finti.mkdir()
    (finti / "ruff").write_text(f"#!/usr/bin/env bash\nexit {esito}\n")
    (finti / "ruff").chmod(0o755)
    r = subprocess.run(["bash", str(_ROOT / "tools" / "analisi-codice.sh")], capture_output=True,
                       text=True, timeout=60,
                       env={**os.environ, "RUFF": "ruff", "PATH": f"{finti}:{os.environ['PATH']}"})
    assert r.returncode == esito
    if esito:
        _dice(r.stdout, "VER-08")
    else:
        assert not RIGA_CURA.search(r.stdout)


@pytest.mark.parametrize("ruff", ["true", "false", "echo ruff", "/bin/true ruff", "uvx true", "uvx"])
def test_analisi_codice_rifiuta_un_ruff_che_non_e_ruff(ruff):
    """`RUFF=true` farebbe uscire 0 la CI senza aver analizzato niente: è un «non misurato»."""
    import os
    r = subprocess.run(["bash", str(_ROOT / "tools" / "analisi-codice.sh")], capture_output=True,
                       text=True, timeout=60, env={**os.environ, "RUFF": ruff})
    assert r.returncode == 2 and "RUFF deve lanciare ruff" in r.stderr


def test_la_dichiarazione_la_ci_e_check_sh_lanciano_lo_stesso_script_di_ruff():
    """Tre posti, un rosso: se uno torna a chiamare ruff da solo, il suo rosso perde le due righe."""
    for file in ("applicabilita.yml", ".github/workflows/ci.yml", "tools/check.sh"):
        testo = (_ROOT / file).read_text(encoding="utf-8")
        assert "tools/analisi-codice.sh" in testo, file
        assert not re.search(r"^[^#\n]*ruff\S* check services/", testo, re.M), file
