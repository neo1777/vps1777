"""Due testi della pagina dell'installatore grafico che dicevano il falso (visti il 12/12/2026).

Con `VPS1777_INSTALLER_PORT=8778` la pagina diceva di riaprire «127.0.0.1:8777», e a
installazione finita il riquadro restava intitolato «Installazione in corso…»."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

RADICE = Path(__file__).resolve().parents[2]
PAGINA = (RADICE / "installer" / "ui.html").read_text(encoding="utf-8")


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


def test_l_installatore_non_porta_sulla_vps_il_env_di_questa_macchina():
    motore = (Path(__file__).resolve().parents[2] / "installer" / "engine.py").read_text(encoding="utf-8")
    ambito: dict = {"Path": Path}
    exec(compile("TAR_EXCLUDE = {" + motore.split("TAR_EXCLUDE = {")[1].split("}\n")[0] + "}\ndef _excluded("
                 + motore.split("def _excluded(")[1].split("\n\n\n")[0], "engine", "exec"), ambito)
    for fuori in (".env", ".env.local", "x/.env", "secrets/a.txt", ".git/config", "a.pyc"):
        assert ambito["_excluded"](fuori), fuori
    for dentro in (".env.example", "compose.yaml", "services/x/app/a.py"):
        assert not ambito["_excluded"](dentro), dentro


@pytest.mark.parametrize("script", ["deploy.sh", "setup.sh"])
@pytest.mark.parametrize("versione, passa", [("1.2.3", True), ("1.2.3-rc.1", True), ("", True), ("1.2.3; id", False),
                                             ("$(id)", False), ("1.2.3\nid", False), ("v1.2.3", False), ("../x", False)])
def test_la_versione_da_installare_e_una_versione_e_nient_altro(script, versione, passa):
    """Finisce dentro uno script che gira sulla VPS."""
    testo = (RADICE / script).read_text(encoding="utf-8")
    i = testo.index('  [ -z "$INSTALL_VERSION" ] || [[')
    riga = testo[i:testo.index('X.Y.Z-qualcosa"', i) + len('X.Y.Z-qualcosa"')]
    r = subprocess.run(["bash", "-c", "die() { exit 9; }\n" + riga + "\nexit 0"], env={"INSTALL_VERSION": versione, "PATH": "/bin"})
    assert r.returncode == (0 if passa else 9)
    assert i < testo.index('Installerò la release', i)


def test_la_password_ssh_non_sta_negli_argomenti():
    testo = (RADICE / "deploy.sh").read_text(encoding="utf-8")
    assert "sshpass -p" not in testo and testo.count('SSHPASS="$VPS_PASS" sshpass -e ssh') == 3


def test_anche_l_installatore_grafico_pretende_una_versione():
    motore = (RADICE / "installer" / "engine.py").read_text(encoding="utf-8")
    ambito: dict = {"re": re, "DeployError": ValueError}
    exec("def pretendi_una_versione(" + motore.split("def pretendi_una_versione(")[1].split("\n\n\n")[0], ambito)
    for buona in ("1.2.3", "1.2.3-rc.1", "", None):
        ambito["pretendi_una_versione"](buona)
    for cattiva in ("1.2.3; id", "$(id)", "1.2.3\nid", "v1.2.3"):
        with pytest.raises(ValueError):
            ambito["pretendi_una_versione"](cattiva)
    assert motore.index("pretendi_una_versione(version)\n") < motore.index("Installerò la release v{version}")
