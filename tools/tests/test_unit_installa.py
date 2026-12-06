"""`vps1777 unit-installa`: rimettere la CLI e le unit dopo un ripristino (06/12/2026).

Il caso per cui esiste: clone nuovo, restore, `up`. Né /usr/local/bin/vps1777 né le unit ci
sono, e prima tornavano solo se un `update` installava davvero una versione. Il disegno è stato
stretto da Sagoma prima del codice con una domanda: che cosa succede se lo lancia chi NON è in
quel caso? Qui ogni risposta ha la sua prova.

Finto è solo ciò che toccherebbe la macchina: `sudo` (che qui copia nei percorsi di prova e
annota) e i percorsi di sistema. `render_unit`, il confronto dei testi e git sono quelli veri.
"""
from __future__ import annotations

import importlib.util
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

RADICE = Path(__file__).resolve().parents[2]
BASE = ["vps1777-check-update.timer", "vps1777-update.path", "vps1777-secrets-check.timer",
        "vps1777-ingest.path", "vps1777-auto-update.timer"]


@pytest.fixture()
def v():
    spec = importlib.util.spec_from_file_location("vps1777_unit", RADICE / "tools" / "vps1777.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Banco:
    def __init__(self, v, monkeypatch, tmp_path, *, git=True, sul_rilascio=True, versione="1.0.0", tag="1.0.0",
                 sudo_senza_password=True, terminale=False, risposta="n", rotto_dopo=None):
        self.v, self.sudo_chiamati, self.domande = v, [], []
        self.repo = tmp_path / "repo"
        (self.repo / "tools").mkdir(parents=True)
        shutil.copytree(RADICE / "systemd", self.repo / "systemd")
        (self.repo / "tools" / "vps1777.py").write_text("# la CLI di questa cartella\n")
        (self.repo / "tools" / "age-recipients.txt").write_text("age1finta\n")
        (self.repo / "compose.yaml").write_text("services: {}\n")
        (self.repo / "VERSION").write_text(versione + "\n")
        (self.repo / ".env").write_text(f"VPS1777_TAG={tag}\n")
        (self.repo / "onboarding").mkdir()
        self.env_prima = (self.repo / ".env").read_bytes()
        if git:
            (self.repo / ".gitignore").write_text("var/\nignorata-*\n")
            for cmd in (["init", "-q"], ["add", "-A"],
                        ["-c", "user.name=p", "-c", "user.email=p@example.invalid", "commit", "-q", "-m", "x"]):
                subprocess.run(["git", "-C", str(self.repo), *cmd], check=True)
            if sul_rilascio:
                subprocess.run(["git", "-C", str(self.repo), "tag", f"v{versione}"], check=True)
        self.unit = tmp_path / "etc"
        self.unit.mkdir()
        self.cli = tmp_path / "bin" / "vps1777"
        self.cli.parent.mkdir()
        m = monkeypatch.setattr
        m(v, "UNIT_DIR", self.unit)
        m(v, "INSTALLED_CLI", str(self.cli))
        m(v, "_lock_o_riprova_dopo", lambda repo, msg: object())
        m(v.sys.stdin, "isatty", lambda: terminale, raising=False)
        m(v, "input", lambda testo: (self.domande.append(testo), risposta)[1], raising=False)
        vero = v.run

        def run(cmd, **k):
            if cmd[:3] == ["sudo", "-n", "-l"]:
                return SimpleNamespace(returncode=0 if sudo_senza_password else 1, stdout="")
            return vero(cmd, **k)

        def sudo(cmd, **k):
            if rotto_dopo is not None and len(self.sudo_chiamati) >= rotto_dopo:
                raise subprocess.CalledProcessError(1, ["sudo", "-n", *cmd])
            self.sudo_chiamati.append(cmd)
            if cmd[0] == "install":
                shutil.copyfile(cmd[-2], cmd[-1])
            return SimpleNamespace(returncode=0)

        m(v, "run", run)
        m(v, "sudo", sudo)

    def gia_installate(self, repo: Path | None = None, tranne=()):
        """Le unit come le lascerebbe un'installazione fatta da `repo` (default: questo)."""
        for nome, testo in self.v._unit_rese(repo or self.repo).items():
            if nome not in tranne:
                (self.unit / nome).write_bytes(testo)

    def corri(self, **opzioni):
        args = SimpleNamespace(yes=False, accendi_tutte=False, sostituisci_cli=False,
                               sposta_da_altro_repo=False)
        args.__dict__.update(opzioni)
        return self.v.cmd_unit_installa(self.repo, args)

    def accese(self):
        return [u for c in self.sudo_chiamati if c[:3] == ["systemctl", "enable", "--now"] for u in c[3:]]

    def niente_toccato(self):
        return not self.sudo_chiamati and not self.cli.exists() and not list(self.unit.iterdir())

    def sudo_buono(self, monkeypatch):
        """Da qui in poi sudo non cade più (il rilancio dopo una caduta a metà)."""
        def sudo(cmd, **k):
            self.sudo_chiamati.append(cmd)
            if cmd[0] == "install":
                shutil.copyfile(cmd[-2], cmd[-1])
            return SimpleNamespace(returncode=0)
        monkeypatch.setattr(self.v, "sudo", sudo)


def test_su_una_macchina_nuova_rimette_la_cli_e_le_unit_e_le_accende(v, monkeypatch, tmp_path):
    b = Banco(v, monkeypatch, tmp_path)
    assert b.corri() == 0
    assert b.cli.read_text() == "# la CLI di questa cartella\n"
    installate = sorted(f.name for f in b.unit.iterdir())
    assert installate == sorted(v._unit_rese(b.repo)) and len(installate) >= 8
    # rese davvero: nessun segnaposto arriva a systemd, e il repo è QUESTO
    testo = (b.unit / "vps1777-update.service").read_text()
    assert "@" not in testo.split("[Service]")[1].split("ExecStart")[0] and f"VPS1777_HOME={b.repo}" in testo
    assert ["systemctl", "daemon-reload"] in b.sudo_chiamati
    assert sorted(b.accese()) == sorted(BASE)
    # e nient'altro: lo stack, il .env e lo stato non si toccano
    assert (b.repo / ".env").read_bytes() == b.env_prima and not (b.repo / "var" / "state.json").exists()
    assert not any("docker" in " ".join(map(str, c)) for c in b.sudo_chiamati)


def test_da_un_secondo_clone_su_una_macchina_viva_si_ferma(v, monkeypatch, tmp_path, capsys):
    """I timer di produzione (backup, controllo, auto-update) passerebbero al clone di prova."""
    b = Banco(v, monkeypatch, tmp_path)
    vero = tmp_path / "produzione"
    shutil.copytree(b.repo, vero)
    b.gia_installate(vero)
    assert f"VPS1777_HOME={vero}" in (b.unit / "vps1777-update.service").read_text()
    prima = {f.name: f.read_bytes() for f in b.unit.iterdir()}
    with pytest.raises(SystemExit) as e:
        b.corri(yes=True)
    assert e.value.code == 1 and not b.sudo_chiamati and not b.cli.exists()
    assert {f.name: f.read_bytes() for f in b.unit.iterdir()} == prima
    err = capsys.readouterr().err
    assert str(vero) in err and "--sposta-da-altro-repo" in err and "Niente è stato toccato" in err
    # con l'opzione dal nome esplicito passa, e le unit ora puntano qui
    assert b.corri(sposta_da_altro_repo=True) == 0
    assert f"VPS1777_HOME={b.repo}" in (b.unit / "vps1777-update.service").read_text()


def test_una_unit_spenta_apposta_resta_spenta(v, monkeypatch, tmp_path):
    """Ripara, non reimposta: ciò che c'era non si riaccende; ciò che mancava sì."""
    b = Banco(v, monkeypatch, tmp_path)
    b.gia_installate()
    assert b.corri() == 0
    assert b.accese() == [] and ["systemctl", "daemon-reload"] not in b.sudo_chiamati
    # ne manca una: si installa e si accende quella, e solo quella
    (b.unit / "vps1777-secrets-check.timer").unlink()
    b.sudo_chiamati.clear()
    assert b.corri() == 0
    assert b.accese() == ["vps1777-secrets-check.timer"]
    # chi le vuole tutte accese ha un'opzione sua
    b.sudo_chiamati.clear()
    assert b.corri(accendi_tutte=True) == 0 and sorted(b.accese()) == sorted(BASE)


def test_una_unit_cambiata_nel_testo_si_aggiorna_ma_non_si_accende(v, monkeypatch, tmp_path):
    b = Banco(v, monkeypatch, tmp_path)
    b.gia_installate()
    vecchia = b.unit / "vps1777-check-update.timer"
    vecchia.write_bytes(vecchia.read_bytes() + b"# di una versione prima\n")
    assert b.corri() == 0
    assert vecchia.read_bytes() == v._unit_rese(b.repo)["vps1777-check-update.timer"]
    assert ["systemctl", "daemon-reload"] in b.sudo_chiamati and b.accese() == []


def test_senza_autoupdate_dichiarato_quel_timer_non_si_accende(v, monkeypatch, tmp_path):
    b = Banco(v, monkeypatch, tmp_path)
    (b.repo / ".env").write_text("VPS1777_TAG=1.0.0\nVPS1777_FEATURES=backup\n")
    assert b.corri() == 0
    assert "vps1777-auto-update.timer" not in b.accese() and len(b.accese()) == 4


def test_un_albero_con_la_cli_o_le_unit_modificate_si_rifiuta(v, monkeypatch, tmp_path, capsys):
    b = Banco(v, monkeypatch, tmp_path)
    (b.repo / "tools" / "vps1777.py").write_text("# toccata a mano\n")
    with pytest.raises(SystemExit):
        b.corri(yes=True)
    assert b.niente_toccato()
    assert "modifiche non committate" in capsys.readouterr().err
    # una unit toccata: lo stesso
    subprocess.run(["git", "-C", str(b.repo), "checkout", "-q", "--", "tools/vps1777.py"], check=True)
    with (b.repo / "systemd" / "vps1777-update.path").open("a") as f:
        f.write("# toccata\n")
    with pytest.raises(SystemExit):
        b.corri(yes=True)
    assert b.niente_toccato()


def test_i_compose_rimessi_dal_backup_non_fermano(v, monkeypatch, tmp_path):
    """Dopo un ripristino i compose del backup risultano modificati rispetto al clone: è il
    caso per cui il comando esiste, e non lo deve rifiutare."""
    b = Banco(v, monkeypatch, tmp_path)
    (b.repo / "compose.yaml").write_text("services: {}\n# di una versione prima\n")
    assert b.corri() == 0 and b.cli.exists()


def test_cartella_e_stack_a_versioni_diverse_lo_dice_e_chiede(v, monkeypatch, tmp_path, capsys):
    b = Banco(v, monkeypatch, tmp_path, versione="1.1.0", tag="1.0.0", risposta="n")
    with pytest.raises(SystemExit) as e:
        b.corri()
    assert e.value.code == 1 and b.niente_toccato()
    detto = "".join(capsys.readouterr())          # gli avvisi vanno su stdout, il rifiuto su stderr
    # la strada pulita prima di quella sporca
    assert detto.index("git checkout v1.0.0") < detto.index("vps1777 update")
    assert b.domande == ["Installo la CLI e le unit di questa cartella (v1.1.0)? [s/N]: "]
    # con un sì, o con --yes, procede
    assert Banco(v, monkeypatch, tmp_path / "b", versione="1.1.0", tag="1.0.0", risposta="s").corri() == 0
    assert Banco(v, monkeypatch, tmp_path / "c", versione="1.1.0", tag="1.0.0").corri(yes=True) == 0


def test_senza_terminale_e_senza_sudo_libero_si_ferma_prima_di_scrivere(v, monkeypatch, tmp_path, capsys):
    b = Banco(v, monkeypatch, tmp_path, sudo_senza_password=False, terminale=False)
    with pytest.raises(SystemExit):
        b.corri()
    assert b.niente_toccato() and "Niente è stato toccato" in capsys.readouterr().err


def test_lanciato_da_root_si_rifiuta_prima_di_scrivere(v, monkeypatch, tmp_path):
    """H55: le unit nascerebbero con User=root. `render_unit` lo rifiuta, e qui succede prima
    di ogni scrittura."""
    b = Banco(v, monkeypatch, tmp_path)
    monkeypatch.delenv("OPERATOR_USER", raising=False)
    monkeypatch.setattr(v.os, "getuid", lambda: 0)
    monkeypatch.setattr(v.pwd, "getpwuid", lambda uid: SimpleNamespace(pw_name="root", pw_dir="/root"))
    with pytest.raises(SystemExit) as e:
        b.corri(yes=True)
    assert "User=root" in str(e.value) and b.niente_toccato()


def test_un_sudo_che_fallisce_a_meta_dice_che_cosa_e_gia_fatto(v, monkeypatch, tmp_path, capsys):
    b = Banco(v, monkeypatch, tmp_path, rotto_dopo=3)      # la CLI e due unit, poi sudo rifiuta
    with pytest.raises(SystemExit) as e:
        b.corri()
    assert e.value.code == 1
    err = capsys.readouterr().err
    assert "fallito a metà" in err and "Già fatto: CLI installata" in err and "Rilancia il comando" in err
    # rilanciato con sudo di nuovo buono, riprende e finisce: le unit già messe non si rifanno
    gia = len(b.sudo_chiamati)
    b.sudo_buono(monkeypatch)
    assert b.corri() == 0
    rifatte = [c for c in b.sudo_chiamati[gia:] if c[0] == "install"]
    assert len(rifatte) == len(v._unit_rese(b.repo)) - 2
    # e TUTTE quelle di base vengono accese, anche le due installate nel giro caduto
    assert sorted(b.accese()) == sorted(BASE)


@pytest.mark.parametrize("caduta", ["daemon-reload", "enable"])
def test_caduto_dopo_le_installazioni_il_rilancio_accende_lo_stesso(v, monkeypatch, tmp_path, capsys, caduta):
    """Rilettura di Sagoma: se il primo giro installa tutto e cade su daemon-reload o su enable
    (la cache di sudo scaduta), al secondo le unit sono «già presenti». Senza memoria di ciò che
    andava acceso il comando direbbe «a posto» con i timer installati e spenti."""
    b = Banco(v, monkeypatch, tmp_path)
    quante = 1 + len(v._unit_rese(b.repo)) + (0 if caduta == "daemon-reload" else 1)
    b2 = Banco(v, monkeypatch, tmp_path / "x", rotto_dopo=quante)
    with pytest.raises(SystemExit):
        b2.corri()
    assert b2.accese() == [] and len(list(b2.unit.iterdir())) == len(v._unit_rese(b2.repo))
    assert (b2.repo / "var" / "unit-da-accendere.json").is_file()
    b2.sudo_buono(monkeypatch)
    assert b2.corri() == 0
    assert sorted(b2.accese()) == sorted(BASE)
    assert "già a posto" not in "".join(capsys.readouterr())
    # accese: la memoria si toglie, e un terzo giro non riaccende niente
    assert not (b2.repo / "var" / "unit-da-accendere.json").exists()
    b2.sudo_chiamati.clear()
    assert b2.corri() == 0 and b2.accese() == []


def test_una_unit_che_git_non_traccia_non_si_installa(v, monkeypatch, tmp_path):
    """L'elenco viene da ciò che git traccia: un file lasciato in systemd/ e ignorato da git
    non compare in `git status` e non deve diventare una unit di sistema."""
    b = Banco(v, monkeypatch, tmp_path)
    (b.repo / ".gitignore").write_text("var/\nignorata-*\nsystemd/vps1777-infilata.service\n")
    subprocess.run(["git", "-C", str(b.repo), "-c", "user.name=p", "-c", "user.email=p@example.invalid",
                    "commit", "-q", "-am", "ignora"], check=True)
    subprocess.run(["git", "-C", str(b.repo), "tag", "-f", "v1.0.0"], check=True, capture_output=True)
    (b.repo / "systemd" / "vps1777-infilata.service").write_text("[Service]\nExecStart=/bin/true\n")
    assert b.corri() == 0
    assert not (b.unit / "vps1777-infilata.service").exists() and (b.unit / "vps1777-update.service").exists()


def test_senza_git_o_fuori_da_un_rilascio_chiede_prima(v, monkeypatch, tmp_path, capsys):
    """Tre modi di installare ciò che nessun rilascio contiene: senza git, con la testa del repo
    davanti all'ultimo rilascio, a versione diversa. Nessuno ferma, tutti chiedono."""
    senza = Banco(v, monkeypatch, tmp_path / "a", git=False)
    with pytest.raises(SystemExit):
        senza.corri()
    assert senza.niente_toccato() and "non è un clone git" in capsys.readouterr().out
    davanti = Banco(v, monkeypatch, tmp_path / "b", sul_rilascio=False)
    with pytest.raises(SystemExit):
        davanti.corri()
    assert davanti.niente_toccato()
    detto = capsys.readouterr().out
    assert "non è ferma su un rilascio" in detto and "git checkout v1.0.0" in detto
    assert Banco(v, monkeypatch, tmp_path / "c", sul_rilascio=False).corri(yes=True) == 0
    assert Banco(v, monkeypatch, tmp_path / "d", git=False, risposta="s").corri() == 0


def test_senza_terminale_la_domanda_e_un_no_non_un_traceback(v, monkeypatch, tmp_path, capsys):
    b = Banco(v, monkeypatch, tmp_path, versione="1.1.0", tag="1.0.0")

    def nessuno(testo):
        raise EOFError

    monkeypatch.setattr(v, "input", nessuno, raising=False)
    with pytest.raises(SystemExit) as e:
        b.corri()
    assert e.value.code == 1 and b.niente_toccato() and "annullato" in capsys.readouterr().err


def test_unit_di_cui_non_si_sa_il_proprietario_fermano(v, monkeypatch, tmp_path, capsys):
    """Unit vps1777-* già installate, nessuna con la riga VPS1777_HOME: non si sa di chi sono."""
    b = Banco(v, monkeypatch, tmp_path)
    (b.unit / "vps1777-update.path").write_text("[Path]\nPathExists=/x\n")
    with pytest.raises(SystemExit):
        b.corri(yes=True)
    assert not b.sudo_chiamati and "non so se sono di questa" in capsys.readouterr().err
    assert b.corri(yes=True, sposta_da_altro_repo=True) == 0


def test_una_cli_gia_presente_e_diversa_non_si_sostituisce_da_se(v, monkeypatch, tmp_path, capsys):
    b = Banco(v, monkeypatch, tmp_path)
    b.cli.write_text("# la CLI che c'era\n")
    assert b.corri() == 0
    assert b.cli.read_text() == "# la CLI che c'era\n" and "--sostituisci-cli" in capsys.readouterr().out
    assert b.corri(sostituisci_cli=True) == 0
    assert b.cli.read_text() == "# la CLI di questa cartella\n"


def test_ricorda_la_chiave_pubblica_se_manca(v, monkeypatch, tmp_path, capsys):
    b = Banco(v, monkeypatch, tmp_path)
    (b.repo / "tools" / "age-recipients.txt").unlink()
    assert b.corri() == 0
    assert "age-recipients.txt" in capsys.readouterr().out


def test_l_installazione_e_unit_installa_accendono_la_stessa_lista(v, tmp_path):
    """Un posto solo: `install_systemd_units(enable=True)` e `unit-installa` leggono
    `unit_da_accendere`. Due liste scritte a mano si allontanano (H43, tre volte)."""
    import inspect
    assert "unit_da_accendere(repo)" in inspect.getsource(v.install_systemd_units)
    assert "unit_da_accendere(repo)" in inspect.getsource(v._unit_installa_scrivi)


def test_la_memoria_ritoccata_a_mano_non_fa_accendere_altro(v, monkeypatch, tmp_path):
    """`var/unit-da-accendere.json` lo scrive l'operatore, e decide che cosa un comando con sudo
    accenderà: se ne tengono solo i nomi che il prodotto accenderebbe comunque (rilettura di
    Sagoma). Un nome estraneo, o un file che non è un elenco, non accende niente."""
    b = Banco(v, monkeypatch, tmp_path)
    b.gia_installate()
    (b.repo / "var").mkdir(exist_ok=True)
    (b.repo / "var" / "unit-da-accendere.json").write_text(
        '["ssh.socket", "vps1777-update.service", "vps1777-update.path", 7]')
    assert b.corri() == 0
    assert b.accese() == ["vps1777-update.path"]
    (b.repo / "var" / "unit-da-accendere.json").write_text('{"non": "un elenco"}')
    b.sudo_chiamati.clear()
    assert b.corri() == 0 and b.accese() == []
