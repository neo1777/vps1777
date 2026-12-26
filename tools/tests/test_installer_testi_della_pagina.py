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


def test_cio_che_arriva_da_fuori_entra_come_testo():
    """Il sistema operativo della VPS, il nome del bot, un errore: li scrive qualcun altro. `innerHTML` resta solo con
    un testo scritto per intero nella pagina; tutto il resto passa da `textContent`."""
    usi = re.findall(r"\.(?:innerHTML|outerHTML)\s*\+?=\s*([^;]*;)", PAGINA)
    assert usi and all(re.fullmatch(r"'[^'+]*';", u) for u in usi), usi
    assert not re.search(r"insertAdjacentHTML|document\.write|createContextualFragment", PAGINA)
    corpo = PAGINA.split("function dillo(")[1].split("\n}")[0]
    assert "s.textContent=testo" in corpo and "innerHTML" not in corpo
    for chi in ("res.os", "res.username", "res.error"):
        righe = [r for r in PAGINA.splitlines() if chi in r]
        assert righe and all("dillo(" in r for r in righe), chi
