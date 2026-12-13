"""Due testi della pagina dell'installatore grafico che dicevano il falso (visti il 12/12/2026).

Con `VPS1777_INSTALLER_PORT=8778` la pagina diceva di riaprire «127.0.0.1:8777», e a
installazione finita il riquadro restava intitolato «Installazione in corso…»."""
from __future__ import annotations

import re
from pathlib import Path

PAGINA = (Path(__file__).resolve().parents[2] / "installer" / "ui.html").read_text(encoding="utf-8")


def test_la_pagina_non_scrive_una_porta_fissa():
    assert "8777" not in PAGINA
    assert re.search(r"\$\('dove-riaprire'\)\.textContent\s*=\s*location\.host", PAGINA)
    assert 'id="dove-riaprire"' in PAGINA


def test_il_titolo_del_riquadro_cambia_quando_l_installazione_finisce():
    assert 'id="titolo-corso">Installazione in corso…<' in PAGINA
    fine = PAGINA.split("function finishDeploy(code){")[1].split("\nfunction ")[0]
    riga = next(r for r in fine.splitlines() if "titolo-corso" in r)
    assert "Installazione interrotta" in riga and "Installazione completata" in riga
    assert fine.index("titolo-corso") < fine.index("if(code!==0){"), "prima del ramo che esce"
