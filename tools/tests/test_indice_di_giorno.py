"""La costruzione degli indici anche di giorno, e il posto ceduto a chi aspetta l'archivio (27/12/2026).

Cinque ore a notte, per un archivio grande, sono settimane. Con ARCHIVE_INDICE_DI_GIORNO il giro va avanti finché c'è
una coda. Ma il lucchetto dell'archivio è uno, e un caricamento non può aspettare un giorno: il costruttore si ferma
appena qualcuno si mette in fila, e riprende dopo di lui senza perdere ciò che ha scritto.
"""
from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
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


def test_chi_arriva_prima_che_il_contenitore_nasca_non_aspetta_un_giorno(banco, monkeypatch):
    """`docker compose run` ci mette un po' a creare il contenitore: un solo «stop» in quel momento va a vuoto."""
    vero, colpi = banco.cli._ferma_costruttore, []
    monkeypatch.setattr(banco.cli, "_qualcuno_aspetta", lambda _r: True)
    # il primo colpo del guardiano non trova niente (il colpo 0 è di chi parte, prima di lanciare)
    monkeypatch.setattr(banco.cli, "_ferma_costruttore", lambda: colpi.append(1) or (vero() if len(colpi) > 2 else None))
    banco.durata = [20]
    inizio = time.monotonic()
    codice, _ = banco.cli._lancia_costruttore(banco.repo, ["docker"], "grande", inizio + 9999)
    assert codice == banco.cli.COSTRUTTORE_HA_CEDUTO and time.monotonic() - inizio < 10


def test_un_errore_passeggero_non_fa_smettere_di_guardare(banco, monkeypatch):
    risposte = [OSError("troppi file aperti"), True]

    def guarda(_repo):
        r = risposte.pop(0) if len(risposte) > 1 else risposte[0]
        if isinstance(r, OSError):
            raise r
        return r
    monkeypatch.setattr(banco.cli, "_qualcuno_aspetta", guarda)
    banco.durata = [20]
    inizio = time.monotonic()
    assert banco.cli._lancia_costruttore(banco.repo, ["docker"], "grande", inizio + 9999)[0] == banco.cli.COSTRUTTORE_HA_CEDUTO
    assert time.monotonic() - inizio < 10


def test_l_aggiornamento_prende_il_posto_e_poi_lo_lascia(banco, capsys, monkeypatch):
    with banco.cli._archivio_fermo(banco.repo):
        with pytest.raises(banco.cli.ArchivioOccupato), banco.cli.lucchetto_archivio(banco.repo, "altro", attesa_max=0.1, passo=0.02):
            pass
    with banco.cli.lucchetto_archivio(banco.repo, "ingest-coda", attesa_max=0.1):       # libero di nuovo
        monkeypatch.setattr(banco.cli, "UPDATE_ATTESA_ARCHIVIO_S", 0.1)
        with banco.cli._archivio_fermo(banco.repo):                                      # occupato: si va avanti, e si dice
            entrato = True
    assert entrato and "prosegue lo stesso" in "".join(capsys.readouterr())


def test_un_lucchetto_che_non_si_apre_non_ferma_l_aggiornamento(banco, capsys, monkeypatch):
    """Un comando dell'archivio lanciato una volta con sudo lascia il file del lucchetto di root."""
    def negato(*_a, **_k):
        raise PermissionError(13, "Permission denied", "archivio.lock")
    monkeypatch.setattr(banco.cli, "lucchetto_archivio", negato)
    with banco.cli._archivio_fermo(banco.repo):
        entrato = True
    assert entrato and "prosegue lo stesso" in "".join(capsys.readouterr())


def test_cio_che_il_costruttore_ha_da_dire_arriva_anche_se_finisce_bene(banco, capsys):
    esito = banco.cli._segna_esito_indice(banco.repo, "grande", 0, {"messaggi": 1, "vettori": 1, "vettori_aggiunti": 1,
                                                                 "note": ["altro.vec.db ha vettori sbagliati"]}, "")
    assert esito["esito"] == "pronto" and esito["avvisi"] == ["altro.vec.db ha vettori sbagliati"]
    assert banco.cli._racconta_indice("grande", 0, esito) == 0
    assert "altro.vec.db ha vettori sbagliati" in "".join(capsys.readouterr())


def test_dallo_snapshot_alla_risalita_l_archivio_e_dell_aggiornamento(banco):
    import inspect
    corpo = inspect.getsource(banco.cli.cmd_update)
    dentro = corpo[corpo.index("with _archivio_fermo(repo):"):]
    assert "_update_backup(" in dentro and "_update_applica(" in dentro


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


def _sono_le(banco, monkeypatch, ora: int, minuto: int) -> None:
    class Orologio(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 28, ora, minuto, tzinfo=tz)
    monkeypatch.setattr(banco.cli, "datetime", Orologio)


def test_un_giro_avviato_a_un_altra_ora_finisce_prima_del_timer(banco, monkeypatch):
    """Partito alle 11:45 e lungo 21 ore era vivo alle 03:30: il timer saltava, e la coda restava ferma un giorno."""
    (banco.repo / ".env").write_text("ARCHIVE_INDICE_DI_GIORNO=true\n")
    timer = (RADICE / "systemd/vps1777-indice-notturno.timer").read_text(encoding="utf-8")
    ore, minuti = re.search(r"OnCalendar=\*-\*-\* (\d+):(\d+)", timer).groups()
    scatta = int(ore) * 60 + int(minuti)
    for ora in range(24):
        for minuto in (0, 1, 30, 59):
            _sono_le(banco, monkeypatch, ora, minuto)
            dura = banco.cli._quanto_dura_il_giro(banco.repo, {"x": {}}) / 60
            parte = ora * 60 + minuto
            assert 60 <= dura <= 21 * 60
            # con l'ora della mappa dei temi e la mezz'ora di margine del costruttore
            if parte < scatta - 150 or parte > scatta + 30:
                assert parte + dura + 90 <= scatta + (24 * 60 if parte > scatta else 0), (ora, minuto)
    _sono_le(banco, monkeypatch, 11, 45)
    assert banco.cli._quanto_dura_il_giro(banco.repo, {"x": {}}) == 13.25 * 3600


@pytest.mark.parametrize("env, coda, ore", [("true", {"x": {}}, 21), ("true", {}, 5), ("false", {"x": {}}, 5),
                                            ("", {"x": {}}, 5), (" ON ", {"x": {}}, 21)])
def test_di_giorno_solo_se_lo_chiede_il_proprietario_e_c_e_una_coda(banco, monkeypatch, env, coda, ore):
    (banco.repo / ".env").write_text(f"ARCHIVE_INDICE_DI_GIORNO={env}\n")
    _sono_le(banco, monkeypatch, 3, 45)
    assert banco.cli._quanto_dura_il_giro(banco.repo, coda) == ore * 3600


def test_l_opzione_scrive_il_env_e_non_lancia_niente(banco):
    (banco.repo / ".env").write_text("ALTRO=1\n")
    args = SimpleNamespace(di_giorno="si", abilita=False, disabilita=False, accoda=None, senza_riuso=False)
    assert banco.cli.cmd_indice_notturno(banco.repo, args) == 0 and banco.lanci == []
    assert banco.cli.env_read(banco.repo) == {"ALTRO": "1", "ARCHIVE_INDICE_DI_GIORNO": "true"}
