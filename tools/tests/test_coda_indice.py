"""La coda delle prime costruzioni dell'indice, e il file degli esiti (22/12/2026).

Il giro notturno aggiornava solo gli indici che esistono già: un DB nuovo non ne avrebbe mai avuto
uno. Ora si accoda, e il giro lo costruisce a tratti. Qui: chi entra e chi esce dalla coda, in che
ordine si lavora, che `--ricostruisci` non si ripassa ogni notte (la costruzione non finirebbe mai),
e che gli esiti dicono ciò che è successo. Docker è finto; il costruttore vero ha le sue prove in
services/archive-mcp/tests/test_indice_a_tratti.py.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

RADICE = Path(__file__).resolve().parents[2]
VOLUME = [{"db": "storico", "byte": 10, "ruolo": "riscontro"},
          {"db": "grande", "byte": 900, "ruolo": "primario"},
          {"db": "piccolo", "byte": 20, "ruolo": "primario"},
          {"db": "note", "byte": 5, "ruolo": ""}]


class Banco:
    """La CLI con docker finto. `esiti[db]` = i codici che il costruttore dà, uno per lancio."""

    def __init__(self, cli, repo: Path) -> None:
        self.cli, self.repo = cli, repo
        self.volume = [dict(d) for d in VOLUME]
        self.indici = ""                    # le righe `<mtime-db> <mtime-vec> <nome>`
        self.esiti: dict[str, list[int]] = {}
        self.lanci: list[tuple[str, list[str]]] = []
        self.dati: dict = {}                # ciò che l'esito del costruttore dice in più
        self.docker: list[str] = []         # in ordine: «stop», «rm», «run»

    def run(self, cmd, **_kw):
        if cmd[1] in ("stop", "rm"):
            assert cmd[-1] == self.cli.CONTENITORE_INDICE
            self.docker.append(cmd[1])
            return SimpleNamespace(returncode=1, stdout="", stderr="No such container")
        if "python" in cmd and "exec" in cmd:
            return SimpleNamespace(returncode=0, stderr="",
                                   stdout="".join(json.dumps(d) + "\n" for d in self.volume))
        if "exec" in cmd:
            return SimpleNamespace(returncode=0, stdout=self.indici, stderr="")
        nome = Path(cmd[cmd.index("--db") + 1]).stem
        self.lanci.append((nome, cmd[cmd.index("--json") + 1:]))
        self.docker.append("run")
        assert cmd[cmd.index("--name") + 1] == self.cli.CONTENITORE_INDICE
        codice = self.esiti.get(nome, [0]).pop(0) if self.esiti.get(nome) else 0
        if codice == "appeso":
            raise subprocess.TimeoutExpired(cmd, 1)
        if codice == "eliminato":
            return SimpleNamespace(returncode=2, stdout="", stderr="🔴 grande.db è stato eliminato o "
                                   "sostituito durante la costruzione: non pubblico il suo indice.\n")
        dati = {"messaggi": 5, "indicizzabili": 12, "vettori": 9, "vettori_aggiunti": 9, **self.dati}
        return SimpleNamespace(returncode=codice, stdout=json.dumps(dati, indent=2) if codice in (0, 3) else "",
                               stderr="onnxruntime: avviso\n🔴 metro diverso\n" if codice in (2, 4) else "")

    def notturno(self, **kw) -> int:
        base = dict(abilita=False, disabilita=False, tutti=False, db=None, temi=False,
                    temi_da_zero=False, accoda=None, togli=None, coda=False, di_giorno=None,
                    senza_riuso=False)
        self.lanci.clear()
        return self.cli.cmd_indice_notturno(self.repo, SimpleNamespace(**{**base, **kw}))

    def in_coda(self) -> set[str]:
        return {p.stem for p in (self.repo / "onboarding" / self.cli.INDICE_CODA).glob("*.json")}

    def esito(self, nome: str) -> dict:
        return json.loads((self.repo / "onboarding" / self.cli.INDICE_ESITI / f"{nome}.json").read_text())


@pytest.fixture()
def banco(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("vps1777_cli_coda_indice", RADICE / "tools/vps1777.py")
    cli = importlib.util.module_from_spec(spec)
    sys.modules["vps1777_cli_coda_indice"] = cli
    spec.loader.exec_module(cli)
    (tmp_path / "onboarding").mkdir()
    b = Banco(cli, tmp_path)
    monkeypatch.setattr(cli, "run", b.run)
    monkeypatch.setattr(cli, "compose_cmd", lambda repo: ["docker", "compose"])
    monkeypatch.setattr(cli, "env_read", lambda repo: {})
    return b


def test_prima_i_primari_dal_piu_piccolo_poi_gli_altri(banco):
    assert banco.notturno(accoda=["storico", "grande", "piccolo", "note"]) == 0
    assert banco.lanci == [], "accodare non costruisce niente"
    assert banco.notturno() == 0
    assert [n for n, _ in banco.lanci] == ["piccolo", "grande", "note", "storico"]
    assert banco.in_coda() == set(), "a indice pronto la voce esce dalla coda"
    assert all(altro == ["--tutto"] for _, altro in banco.lanci)


def test_una_costruzione_a_tratti_resta_in_coda_finche_non_e_pronta(banco):
    banco.notturno(accoda=["grande"])
    banco.esiti["grande"] = [3, 3, 0]
    for notte in range(3):
        assert banco.notturno() == 0
        assert banco.lanci == [("grande", ["--tutto"])], "ripassando --ricostruisci non finirebbe mai"
        assert banco.in_coda() == ({"grande"} if notte < 2 else set())
        assert banco.esito("grande")["esito"] == ("a metà" if notte < 2 else "pronto")
    assert banco.notturno() == 0 and banco.lanci == []


def test_cio_che_non_si_riprende_ricomincia_da_zero_una_volta_e_poi_riprende(banco, capsys):
    banco.notturno(accoda=["grande"])
    banco.esiti["grande"] = [4, 3, 0]
    assert banco.notturno() == 0
    assert banco.lanci == [("grande", ["--tutto"]), ("grande", ["--tutto", "--ricostruisci"])]
    assert "metro diverso" in "".join(capsys.readouterr()), "buttare del lavoro si dice, col perché"
    assert banco.notturno() == 0 and banco.lanci == [("grande", ["--tutto"])]


def _voce(banco, nome: str) -> dict:
    return json.loads((banco.repo / "onboarding" / banco.cli.INDICE_CODA / f"{nome}.json").read_text())


def test_senza_riuso_ripassa_la_stessa_richiesta_a_ogni_tratto(banco, capsys):
    """Se è già ripartito da zero lo sa il file del costruttore, non la coda: a ogni tratto gli argomenti sono uguali."""
    banco.notturno(accoda=["grande"], senza_riuso=True)
    quando = _voce(banco, "grande")["quando"]
    come = ["--tutto", "--senza-riuso", "--da-zero-per", quando]
    assert "senza riuso" in "".join(capsys.readouterr())
    banco.esiti["grande"] = [3, 137, 4, 3, 0]
    attesi = [[come], [come], [come, [*come, "--ricostruisci"]], [come]]
    for giro in attesi:
        banco.notturno()
        assert banco.lanci == [("grande", x) for x in giro]
    assert banco.in_coda() == set()


def test_senza_riuso_vale_piu_di_una_richiesta_semplice_e_non_il_contrario(banco, monkeypatch):
    ore = iter(f"2026-12-27T10:00:0{i}Z" for i in range(9))
    monkeypatch.setattr(banco.cli, "now_iso", lambda: next(ore))
    banco.notturno(accoda=["grande"])
    assert "senza_riuso" not in _voce(banco, "grande")
    banco.notturno(accoda=["grande"], senza_riuso=True)
    prima = _voce(banco, "grande")
    assert prima["senza_riuso"] is True
    banco.notturno(accoda=["grande"])
    banco.notturno(accoda=["grande"], senza_riuso=True)
    assert _voce(banco, "grande") == prima, "una data nuova butterebbe il lavoro già fatto"


def test_una_richiesta_arrivata_mentre_si_lavora_non_si_perde(banco, monkeypatch):
    """Un giro dura fino a 21 ore, e legge la coda all'inizio."""
    banco.notturno(accoda=["grande"])
    vero = banco.run

    def run(cmd, **kw):
        if "--db" in cmd:
            monkeypatch.setattr(banco.cli, "run", vero)
            banco.cli._gestisci_coda_indici(banco.repo, ["docker", "compose"],
                                            SimpleNamespace(togli=None, accoda=["grande"], senza_riuso=True))
        return vero(cmd, **kw)
    monkeypatch.setattr(banco.cli, "run", run)
    banco.notturno()
    assert banco.lanci == [("grande", ["--tutto"])] and _voce(banco, "grande")["senza_riuso"] is True
    banco.notturno()
    assert "--senza-riuso" in banco.lanci[0][1] and banco.in_coda() == set()


def test_senza_riuso_da_solo_e_un_errore(banco):
    with pytest.raises(SystemExit):
        banco.notturno(senza_riuso=True)
    assert banco.lanci == []


@pytest.mark.parametrize("quando", ["--ricostruisci", "", None, "2026-12-27T10:00:00Z\n--out"])
def test_la_data_di_una_richiesta_senza_riuso_si_rivalida(banco, capsys, quando):
    """Diventa un argomento del costruttore, e la cartella la scrive anche il gateway."""
    cartella = banco.repo / "onboarding" / banco.cli.INDICE_CODA
    cartella.mkdir()
    (cartella / "grande.json").write_text(json.dumps({"db": "grande", "senza_riuso": True, "quando": quando}))
    assert banco.notturno() == 0 and banco.lanci == []
    assert "non è una voce valida" in "".join(capsys.readouterr())


@pytest.mark.parametrize(("dati", "detto"), [({"vettori_riusati": 7}, "(9 nuovi, di cui 7 copiati da testi uguali)"),
                                             ({"vettori_riusati": 0}, "(9 nuovi)"), ({}, "(9 nuovi)")])
def test_a_indice_pronto_si_dice_quanti_vettori_sono_copiati(banco, capsys, dati, detto):
    banco.notturno(accoda=["grande"])
    banco.dati = dati
    banco.notturno()
    assert detto in "".join(capsys.readouterr())
    assert banco.esito("grande")["riusati"] == dati.get("vettori_riusati")


def test_un_rifiuto_qualunque_non_butta_il_lavoro(banco):
    """Il modello guasto a metà corsa è un rifiuto (2): il `.parziale` è buono e va tenuto."""
    banco.notturno(accoda=["grande"])
    banco.esiti["grande"] = [2]
    assert banco.notturno() == 0 and banco.lanci == [("grande", ["--tutto"])]
    assert banco.in_coda() == {"grande"} and banco.esito("grande")["esito"] == "rifiutato"


def test_un_guasto_tiene_la_voce_e_conta_le_volte_di_fila(banco):
    banco.notturno(accoda=["grande"])
    banco.esiti["grande"] = [137, 1, 3, 137]
    visti = []
    for _ in range(4):
        uscita = banco.notturno()
        e = banco.esito("grande")
        visti.append((uscita, e["esito"], e["fallite_di_fila"]))
    assert visti == [(1, "ucciso", 1), (1, "fallito", 2), (0, "a metà", 0), (1, "ucciso", 1)]
    assert banco.in_coda() == {"grande"}


def test_anche_gli_aggiornamenti_lasciano_l_esito(banco, capsys):
    """Il rifiuto di un indice vecchio stava solo nel registro di systemd: ogni notte, non visto."""
    banco.indici = "200 100 grande\n"
    banco.esiti["grande"] = [4, 4]
    for volta in (1, 2):
        assert banco.notturno() == 0 and banco.lanci == [("grande", [])], "un indice servito non si rifà da sé"
        assert "--accoda grande" in "".join(capsys.readouterr())
        e = banco.esito("grande")
        assert e["esito"] == "da rifare" and e["fallite_di_fila"] == volta
    assert e["motivo"] == "🔴 metro diverso", "senza l'avviso di onnxruntime"


def test_un_db_in_coda_non_si_aggiorna_anche(banco):
    banco.indici = "200 100 grande\n200 100 piccolo\n"
    banco.notturno(accoda=["grande"])
    banco.notturno()
    assert banco.lanci == [("piccolo", []), ("grande", ["--tutto"])], "prima gli aggiornamenti"


def test_un_db_eliminato_esce_dalla_coda(banco):
    banco.notturno(accoda=["grande", "note"])
    banco.volume = [d for d in banco.volume if d["db"] != "grande"]
    assert banco.notturno() == 0
    assert [n for n, _ in banco.lanci] == ["note"] and banco.in_coda() == set()


@pytest.mark.parametrize(("nome", "testo"), [
    ("grande", "non è json"), ("grande", "[1]"), ("grande", '{"db": "piccolo"}'),
    ("no me", '{"db": "no me"}')], ids=["rotta", "non un oggetto", "un altro DB", "nome non ammesso"])
def test_una_voce_non_valida_si_salta_e_si_dice(banco, capsys, nome, testo):
    """La cartella la scrive anche il gateway, che è esposto: ciò che si legge si rivalida."""
    cartella = banco.repo / "onboarding" / banco.cli.INDICE_CODA
    cartella.mkdir()
    (cartella / f"{nome}.json").write_text(testo)
    assert banco.notturno() == 0 and banco.lanci == []
    assert "non è una voce valida" in "".join(capsys.readouterr())


def test_accodare_un_db_che_non_c_e_e_un_errore(banco):
    for nome in ("inventato", "../fuori"):
        with pytest.raises(SystemExit):
            banco.notturno(accoda=[nome])
        with pytest.raises(SystemExit):
            banco.notturno(togli=[nome])
    assert banco.in_coda() == set()


def test_togli_e_mostra(banco, capsys):
    banco.notturno(accoda=["grande", "piccolo"])
    banco.esiti["piccolo"] = [3]
    banco.notturno(db="piccolo")
    assert [n for n, _ in banco.lanci] == ["piccolo"], "--db vale anche per la coda"
    capsys.readouterr()
    assert banco.notturno(coda=True) == 0
    detto = capsys.readouterr().out
    assert "piccolo: a metà il " in detto and "5 messaggi su 12" in detto and "grande: mai lavorato" in detto
    assert banco.notturno(togli=["grande"]) == 0 and banco.in_coda() == {"piccolo"}


def test_i_file_non_si_leggono_da_tutti_e_non_restano_temporanei(banco):
    banco.notturno(accoda=["grande"])
    banco.notturno()
    ob = banco.repo / "onboarding"
    assert (ob / banco.cli.INDICE_ESITI / "grande.json").stat().st_mode & 0o777 == 0o640
    assert not [p for p in ob.rglob("*") if p.name.endswith(".tmp")]


def test_la_sonda_nel_gateway_legge_i_db_veri(tmp_path, banco):
    """La sonda è testo che gira altrove: qui la si esegue davvero, col codice del gateway."""
    import sqlite3
    for nome, ruolo in (("uno", "primario"), ("due", "")):
        c = sqlite3.connect(tmp_path / f"{nome}.db")
        c.execute("CREATE TABLE messages(uuid TEXT)")
        c.commit()
        c.close()
        if ruolo:
            subprocess.run([sys.executable, "-c", "import sys; from app import archive_indexer as ai; "
                            f"ai.set_meta({str(tmp_path / 'uno.db')!r}, 'ruolo', 'primario')"],
                           cwd=RADICE / "services/gateway", check=True, capture_output=True)
    (tmp_path / "uno.vec.db").write_bytes(b"")
    (tmp_path / "rotto.db").write_bytes(b"non sono un db " * 100)
    sonda = banco.cli._SONDA_DB.replace("/var/lib/archive/db", str(tmp_path))
    r = subprocess.run([sys.executable, "-c", sonda], cwd=RADICE / "services/gateway",
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-400:]
    visti = {d["db"]: d["ruolo"] for d in map(json.loads, r.stdout.splitlines())}
    assert visti == {"uno": "primario", "due": "", "rotto": ""}


# ── dalla rilettura (22/12/2026) ───────────────────────────────────────────────

def test_un_costruttore_rimasto_vivo_si_ferma_prima_di_lanciarne_un_altro(banco):
    """Due sullo stesso `.parziale`: il più vecchio, finendo, pubblicherebbe quello a metà del nuovo."""
    banco.notturno(accoda=["grande", "piccolo"])
    banco.notturno()
    assert banco.docker == ["stop", "rm", "run"] * 2


def test_un_costruttore_che_non_si_ferma_lo_fermiamo_noi(banco):
    banco.notturno(accoda=["grande", "piccolo"])
    banco.esiti["piccolo"] = ["appeso"]
    assert banco.notturno() == 1
    giro = ["stop", "rm", "run"]
    assert banco.docker == [*giro, "stop", "rm", *giro], "ucciso il client, il contenitore restava vivo"
    assert [n for n, _ in banco.lanci] == ["piccolo", "grande"], "e il giro va avanti"
    assert banco.esito("piccolo")["esito"] == "scaduto" and banco.in_coda() == {"piccolo"}


def test_l_esito_di_un_db_eliminato_non_resta(banco):
    esiti = banco.repo / "onboarding" / banco.cli.INDICE_ESITI
    banco.notturno(accoda=["grande"])
    banco.esiti["grande"] = ["eliminato"]           # eliminato mentre il tratto gira
    assert banco.notturno() == 0 and not (esiti / "grande.json").exists()
    banco.esiti["grande"] = [137]
    banco.notturno()
    assert (esiti / "grande.json").exists()
    banco.volume = [d for d in banco.volume if d["db"] != "grande"]     # eliminato fra due giri
    banco.notturno()
    assert not (esiti / "grande.json").exists() and banco.in_coda() == set()
    costruttore = (RADICE / "services/archive-mcp/tools/costruisci_indice.py").read_text(encoding="utf-8")
    assert "è stato eliminato o sostituito durante la costruzione" in costruttore


def test_un_elenco_vuoto_non_fa_buttare_niente(banco):
    """Il gateway risponde ma non elenca niente (il volume non montato): non è «tutti eliminati»."""
    banco.notturno(accoda=["grande"])
    banco.esiti["grande"] = [3]
    banco.notturno()
    banco.volume = []
    banco.notturno()
    assert banco.in_coda() == {"grande"} and banco.esito("grande")["esito"] == "a metà"


def test_lanciato_da_root_i_file_restano_dell_utente(banco, monkeypatch):
    """Di root a 0640 il gateway non li legge: la pagina direbbe «mai lavorato»."""
    visti = []
    monkeypatch.setattr(banco.cli.os, "geteuid", lambda: 0)
    monkeypatch.setattr(banco.cli.os, "fchown", lambda fd, u, g: visti.append(
        ("cartella" if os.path.isdir(f"/proc/self/fd/{fd}") else "file", u, g)))
    banco.cli._scrivi_voce(banco.repo, banco.cli.INDICE_ESITI, "grande", {})
    io = (os.getuid(), os.getgid())
    assert visti == [("cartella", *io), ("file", *io)]


def test_le_cartelle_nascono_con_la_coda_dei_caricamenti(banco):
    """Create da systemd o da Docker sarebbero di root, e il gateway non ci scriverebbe."""
    banco.cli.cartelle_coda_ingest(banco.repo)
    assert {p.name for p in (banco.repo / "onboarding").iterdir()} >= {"indice_coda", "indice_esiti"}
