"""La costruzione degli indici anche di giorno, e il posto ceduto a chi aspetta l'archivio (27/12/2026).

Cinque ore a notte, per un archivio grande, sono settimane. Con ARCHIVE_INDICE_DI_GIORNO il giro va avanti finché c'è
una coda. Ma il lucchetto dell'archivio è uno, e un caricamento non può aspettare un giorno: il costruttore si ferma
appena qualcuno si mette in fila, e riprende dopo di lui senza perdere ciò che ha scritto.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

RADICE = Path(__file__).resolve().parents[2]
OCCUPA = """
import sys, time
sys.path.insert(0, sys.argv[1])
import importlib.util, pathlib
s = importlib.util.spec_from_file_location("cli_altro", sys.argv[1] + "/vps1777.py")
c = importlib.util.module_from_spec(s); sys.modules["cli_altro"] = c; s.loader.exec_module(c)
with c.lucchetto_archivio(pathlib.Path(sys.argv[2]), "ingest-coda", passo=0.05):
    print("preso", time.monotonic(), flush=True)
    time.sleep(0.3)
print("lasciato", time.monotonic(), flush=True)
"""


@pytest.fixture()
def banco(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("vps1777_cli_giorno", RADICE / "tools/vps1777.py")
    cli = importlib.util.module_from_spec(spec)
    sys.modules["vps1777_cli_giorno"] = cli
    spec.loader.exec_module(cli)
    (tmp_path / "onboarding").mkdir()
    monkeypatch.setattr(cli, "CEDE_DOPO_S", 0.05)
    b = SimpleNamespace(cli=cli, repo=tmp_path, lanci=[], fermato=threading.Event(), durata=[], secondi=[])

    def run(cmd, **_kw):
        if cmd[1] in ("stop", "rm"):
            if cmd[1] == "stop":
                b.fermato.set()
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        b.fermato.clear()
        b.lanci.append((time.monotonic(), cmd[cmd.index("--json") + 1:]))
        b.secondi.append(int(cmd[cmd.index("--secondi") + 1]))
        fermato = b.fermato.wait(b.durata.pop(0) if b.durata else 0)
        dati = '{"messaggi": 5, "indicizzabili": 12, "vettori": 9, "vettori_aggiunti": 9}'
        return SimpleNamespace(returncode=143 if fermato else 0, stdout="" if fermato else dati, stderr="")

    monkeypatch.setattr(cli, "run", run)
    return b


def _altro_lavoro(repo: Path) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", OCCUPA, str(RADICE / "tools"), str(repo)], stdout=subprocess.PIPE, text=True)


@pytest.mark.parametrize("altro", [("--tutto",), ("--tutto", "--ricostruisci")])
def test_un_caricamento_non_aspetta_la_fine_della_costruzione(banco, capsys, altro):
    banco.durata = [30, 0]              # il primo tratto durerebbe mezzo minuto: chi aspetta lo ferma
    ingest: list[subprocess.Popen] = []
    threading.Timer(0.3, lambda: ingest.append(_altro_lavoro(banco.repo))).start()
    inizio = time.monotonic()
    codice, esito = banco.cli._un_tratto(banco.repo, ["docker"], "grande", inizio + 9999, *altro)
    assert time.monotonic() - inizio < 15 and codice == 0 and esito["esito"] == "pronto"
    uscita = ingest[0].communicate(timeout=10)[0].split()
    lasciato = float(uscita[uscita.index("lasciato") + 1])
    assert len(banco.lanci) == 2 and banco.lanci[1][0] >= lasciato - 0.05, "la ripresa ha scavalcato chi aspettava"
    assert banco.lanci[1][1] == ["--tutto"], "riprendere con --ricostruisci butterebbe il lavoro fatto"
    assert "un altro lavoro aspettava" in "".join(capsys.readouterr())


def test_se_nessuno_aspetta_non_si_ferma(banco):
    banco.durata = [0.5]
    assert banco.cli._un_tratto(banco.repo, ["docker"], "grande", time.monotonic() + 9999, "--tutto")[0] == 0
    assert len(banco.lanci) == 1


def test_aver_ceduto_non_conta_come_un_guasto(banco):
    esito = banco.cli._segna_esito_indice(banco.repo, "grande", banco.cli.COSTRUTTORE_HA_CEDUTO, {}, "")
    assert esito["esito"] == "a metà" and esito["fallite_di_fila"] == 0
    assert banco.cli._racconta_indice("grande", banco.cli.COSTRUTTORE_HA_CEDUTO, esito) == 0


def test_un_guasto_vero_mentre_qualcuno_aspetta_si_dice(banco, monkeypatch):
    """Un rifiuto del costruttore resta un rifiuto anche se intanto gli si era chiesto di fermarsi."""
    vero = banco.cli.run
    monkeypatch.setattr(banco.cli, "_qualcuno_aspetta", lambda _r: True)
    monkeypatch.setattr(banco.cli, "run", lambda cmd, **k: vero(cmd, **k) if cmd[1] in ("stop", "rm") else (
        time.sleep(0.3), SimpleNamespace(returncode=2, stdout="", stderr="il modello non si apre"))[1])
    codice, esito = banco.cli._lancia_costruttore(banco.repo, ["docker"], "grande", time.monotonic() + 9999)
    assert codice == 2 and esito["esito"] == "rifiutato"


@pytest.mark.parametrize("env, coda, ore", [("true", {"x": {}}, 22), ("true", {}, 5), ("false", {"x": {}}, 5),
                                            ("", {"x": {}}, 5), (" ON ", {"x": {}}, 22)])
def test_di_giorno_solo_se_lo_chiede_il_proprietario_e_c_e_una_coda(banco, env, coda, ore):
    (banco.repo / ".env").write_text(f"ARCHIVE_INDICE_DI_GIORNO={env}\n")
    assert banco.cli._quanto_dura_il_giro(banco.repo, coda) == ore * 3600


def test_l_opzione_scrive_il_env_e_non_lancia_niente(banco):
    (banco.repo / ".env").write_text("ALTRO=1\n")
    args = SimpleNamespace(di_giorno="si", abilita=False, disabilita=False)
    assert banco.cli.cmd_indice_notturno(banco.repo, args) == 0 and banco.lanci == []
    assert banco.cli.env_read(banco.repo) == {"ALTRO": "1", "ARCHIVE_INDICE_DI_GIORNO": "true"}
