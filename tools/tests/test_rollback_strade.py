"""Le strade di `vps1777 rollback`: la conferma, i file che tornano nel repo, lo stato che si scambia.

Le altre prove del rollback ne leggono il sorgente (l'ordine dei passi). Qui docker, lo stato e
la salute sono finti e si guarda che cosa succede: chi risponde no annulla prima di toccare
qualcosa; i file di prima tornano col confronto sul bundle o ricopiati; senza, si avvisa.
"""
from __future__ import annotations

import copy
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("vps1777_cli_rollback", _ROOT / "tools" / "vps1777.py")
v = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v)


class Banco:
    def __init__(self, monkeypatch, tmp_path, *, risposta="s", sano=(True, "")):
        self.repo = tmp_path / "repo"
        self.repo.mkdir()
        self.staging = tmp_path / "staging"
        self.eventi: list = []
        self.salvato: dict = {}
        self.stato = {"previous": "1.0.0", "previous_images": {"gateway": "sha256:prima"}, "history": []}
        m = monkeypatch.setattr

        def reg(nome, ritorno=None):
            def f(*a, **k):
                self.eventi.append(nome)
                return ritorno
            return f

        def chiedi(testo):
            self.eventi.append(("input", testo))
            return risposta

        m(v, "_lock_o_riprova_dopo", reg("lock", object()))
        m(v, "state_load", lambda repo: copy.deepcopy(self.stato))
        self.nel_env = "1.1.0"          # ciò che il .env dice: lo cambia solo `versione_set`
        m(v, "current_version", lambda repo: self.nel_env)
        m(v, "input", chiedi, raising=False)
        m(v, "capture_current_images", reg("capture", {"gateway": "sha256:adesso"}))
        def lancia(cmd, **k):
            self.eventi.append("compose " + cmd[-1] if cmd[:2] == ["docker", "compose"] else "run")
            if cmd[-1] == "down":       # al `down` i file di prima non sono ancora tornati
                self.nel_repo_al_down = (self.repo / "compose.yaml").exists()
            return SimpleNamespace(returncode=0)

        def versione(*a, **k):
            self.eventi.append("versione_set")
            self.nel_env = a[1]
            self.nel_repo_a_versione_set = (self.repo / "compose.yaml").exists()

        m(v, "run", lancia)
        m(v, "compose_cmd", lambda repo: ["docker", "compose"])
        m(v, "staging_dir", lambda repo, ver: self.staging / str(ver))
        m(v, "restore_rollback_files", reg("restore_rollback_files"))
        m(v, "versione_set", versione)
        def ripristina(repo, snap, **_k):
            self.eventi.append("snapshot_restore")
            self.ripristinato = snap.name

        m(v, "snapshot_restore", ripristina)
        m(v, "install_systemd_units", reg("install_systemd_units"))
        m(v, "assicura_webapp_secret", reg("assicura_webapp_secret"))
        m(v, "permessi_servizi", reg("permessi_servizi"))
        m(v, "health_gate", reg("health_gate", sano))
        m(v, "now_iso", lambda: "2026-01-01T00:00:00Z")
        m(v, "state_save", lambda repo, st: self.salvato.update(copy.deepcopy(st)))
        m(v, "telegram_notify", reg("telegram"))

    def file_di_prima(self):
        d = self.staging / "1.0.0" / "rollback-files"
        (d / "systemd").mkdir(parents=True)
        (d / "compose.yaml").write_text("di prima", encoding="utf-8")
        (d / "systemd" / "a.service").write_text("unit", encoding="utf-8")

    def snapshot(self, da: str, a: str, eta: int, nome: str | None = None) -> Path:
        """Uno snapshot completo «da → a», vecchio di `eta` secondi."""
        import json
        import os
        import time
        d = self.repo / "var" / "snapshot" / "pre-update" / (nome or f"{a}-{eta:06d}")
        d.mkdir(parents=True)
        (d / "meta.json").write_text(json.dumps({"from_version": da, "to_version": a,
                                                 "created_at": f"2026-01-01T00:00:{eta % 60:02d}Z"}))
        quando = time.time() - eta
        os.utime(d, (quando, quando))
        return d

    def corri(self, yes=True, with_data=False):
        return v.cmd_rollback(self.repo, SimpleNamespace(yes=yes, with_data=with_data))


def test_chi_risponde_no_annulla_prima_di_toccare_qualcosa(monkeypatch, tmp_path, capsys):
    b = Banco(monkeypatch, tmp_path, risposta="n")
    with pytest.raises(SystemExit) as e:
        b.corri(yes=False)
    assert e.value.code == 1 and "annullato" in capsys.readouterr().err
    assert b.eventi == ["lock", ("input", "Rollback 1.1.0 → 1.0.0? [s/N]: ")] and not b.salvato


def test_la_conferma_dice_se_tornano_anche_i_dati(monkeypatch, tmp_path):
    b = Banco(monkeypatch, tmp_path, risposta=" SI ")
    snap = b.snapshot("1.0.0", "1.1.0", 500)
    assert b.corri(yes=False, with_data=True) == 0
    domanda = next(e[1] for e in b.eventi if isinstance(e, tuple) and e[0] == "input")
    # dice QUALE snapshot, di QUANDO, e che cosa si perde
    assert f"+ RESTORE DATI dallo snapshot {snap.name} del 2026-01-01T00:00:20Z" in domanda
    assert "ciò che è stato scritto dopo va perso" in domanda
    assert "snapshot_restore" in b.eventi and b.ripristinato == snap.name


def test_con_yes_non_si_chiede_niente(monkeypatch, tmp_path):
    b = Banco(monkeypatch, tmp_path)
    assert b.corri() == 0
    assert not [e for e in b.eventi if isinstance(e, tuple)]


def test_senza_il_bundle_i_file_di_prima_si_ricopiano(monkeypatch, tmp_path):
    b = Banco(monkeypatch, tmp_path)
    b.file_di_prima()
    assert b.corri() == 0
    assert (b.repo / "compose.yaml").read_text(encoding="utf-8") == "di prima"
    assert (b.repo / "systemd" / "a.service").read_text(encoding="utf-8") == "unit"
    assert "restore_rollback_files" not in b.eventi


def test_col_bundle_i_file_tornano_col_confronto(monkeypatch, tmp_path):
    b = Banco(monkeypatch, tmp_path)
    b.file_di_prima()
    (b.staging / "1.1.0" / "bundle").mkdir(parents=True)
    assert b.corri() == 0
    assert "restore_rollback_files" in b.eventi and not (b.repo / "compose.yaml").exists()


def test_senza_i_file_di_prima_si_avvisa_e_torna_solo_il_tag(monkeypatch, tmp_path, capsys):
    b = Banco(monkeypatch, tmp_path)
    assert b.corri() == 0
    assert "rollback-files assenti: ripristino solo il tag immagine" in capsys.readouterr().out
    assert "versione_set" in b.eventi


def test_lo_stato_si_scambia_coi_digest_della_versione_lasciata(monkeypatch, tmp_path):
    b = Banco(monkeypatch, tmp_path)
    assert b.corri() == 0
    assert (b.salvato["current"], b.salvato["previous"]) == ("1.0.0", "1.1.0")
    assert b.salvato["previous_images"] == {"gateway": "sha256:adesso"}
    assert b.salvato["history"][-1] == {"event": "manual_rollback", "from": "1.1.0", "to": "1.0.0",
                                        "at": "2026-01-01T00:00:00Z", "with_data": False}


def test_se_la_salute_non_torna_esce_2_e_lo_stato_e_gia_scambiato(monkeypatch, tmp_path, capsys):
    b = Banco(monkeypatch, tmp_path, sano=(False, "gateway unhealthy"))
    with pytest.raises(SystemExit) as e:
        b.corri()
    assert e.value.code == 2 and "health-gate fallito: gateway unhealthy" in capsys.readouterr().err
    assert b.salvato["current"] == "1.0.0"


def test_with_data_senza_snapshot_si_ferma(monkeypatch, tmp_path, capsys):
    b = Banco(monkeypatch, tmp_path)
    with pytest.raises(SystemExit) as e:
        b.corri(with_data=True)
    detto = capsys.readouterr().err
    assert e.value.code == 1 and "non c'è lo snapshot dei dati" in detto
    assert "non c'è nessuno snapshot completo" in detto and "Niente è stato toccato" in detto
    # si ferma PRIMA di toccare lo stack: prima lo scopriva a stack spento e versione cambiata
    assert b.eventi == ["lock"] and not b.salvato


# ── il POSTO del ritorno dei file (rilettura di Sagoma, 28/11/2026) ───────────────────────────
# Ora che il ritorno dei file è una riga sola del corpo, spostarla per sbaglio è facile: prima
# del `down` i container girano ancora coi file nuovi sotto i piedi, dopo `versione_set` il
# `.env` dice già la versione di prima mentre compose e unit sono ancora quelli nuovi.

def test_col_bundle_i_file_tornano_fra_il_down_e_versione_set(monkeypatch, tmp_path):
    b = Banco(monkeypatch, tmp_path)
    b.file_di_prima()
    (b.staging / "1.1.0" / "bundle").mkdir(parents=True)
    assert b.corri() == 0
    passi = [e for e in b.eventi if isinstance(e, str)]
    assert (passi.index("compose down") < passi.index("restore_rollback_files")
            < passi.index("versione_set") < passi.index("compose -d")), passi


def test_dal_down_all_up_nessun_altro_scrive_nell_archivio(monkeypatch, tmp_path):
    """Il costruttore degli indici può girare tutto il giorno: il `down` gli toglie il contenitore, ma il giro
    sull'host ne lancerebbe un altro, che scrive nel volume mentre lo si rimette."""
    import fcntl
    b = Banco(monkeypatch, tmp_path)
    lancia, tenuto = v.run, {}

    def guarda(cmd, **k):
        with open(b.repo / "var" / v.ARCHIVIO_LOCK, "a") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                tenuto[cmd[-1]] = False
            except BlockingIOError:
                tenuto[cmd[-1]] = True
        return lancia(cmd, **k)
    monkeypatch.setattr(v, "run", guarda)
    assert b.corri() == 0
    assert tenuto["down"] and tenuto["-d"]


def test_senza_bundle_i_file_si_ricopiano_fra_il_down_e_versione_set(monkeypatch, tmp_path):
    b = Banco(monkeypatch, tmp_path)
    b.file_di_prima()
    assert b.corri() == 0
    assert b.nel_repo_al_down is False, "i file di prima sono tornati PRIMA del down"
    assert b.nel_repo_a_versione_set is True, "a versione_set i file di prima non erano ancora tornati"


def test_i_digest_si_prendono_prima_del_down_e_la_chiave_prima_dell_up(monkeypatch, tmp_path):
    b = Banco(monkeypatch, tmp_path)
    assert b.corri() == 0
    passi = [e for e in b.eventi if isinstance(e, str)]
    assert passi.index("capture") < passi.index("compose down")
    assert passi.index("assicura_webapp_secret") < passi.index("compose -d") < passi.index("health_gate")


# ── QUALE snapshot torna con `--with-data` (28/11/2026) ───────────────────────────────────────
# Ogni update fa uno snapshot prima di toccare i dati, anche quello che poi fallisce. «Il più
# recente» dopo un tentativo fallito è lo snapshot di quel tentativo: `rollback --with-data`
# rimetteva i dati di un attimo prima del tentativo, cioè quelli da cui si voleva tornare via.
# In ogni caso qui sotto la macchina ha in esercizio la 1.1.0, arrivata dalla 1.0.0.

def test_dopo_un_tentativo_fallito_tornano_i_dati_dell_update_giusto(monkeypatch, tmp_path):
    """L'update verso la 1.2.0 è morto al pull, DOPO lo snapshot: il suo snapshot è il più
    recente, ma non è quello che il rollback dalla 1.1.0 deve rimettere."""
    b = Banco(monkeypatch, tmp_path)
    giusto = b.snapshot("1.0.0", "1.1.0", 5000)
    b.snapshot("1.1.0", "1.2.0", 100)
    assert v.snapshot_latest(b.repo).name != giusto.name      # «il più recente» sbaglierebbe
    assert b.corri(with_data=True) == 0
    assert b.ripristinato == giusto.name


def test_dopo_un_update_tornato_indietro_da_solo_e_ritentato(monkeypatch, tmp_path):
    """Due tentativi verso la 1.2.0, tutti e due tornati indietro: due snapshot più recenti."""
    b = Banco(monkeypatch, tmp_path)
    giusto = b.snapshot("1.0.0", "1.1.0", 9000)
    b.snapshot("1.1.0", "1.2.0", 800)
    b.snapshot("1.1.0", "1.2.0", 60)
    assert b.corri(with_data=True) == 0
    assert b.ripristinato == giusto.name


def test_fra_due_snapshot_dello_stesso_update_vale_il_piu_recente(monkeypatch, tmp_path):
    """La 1.1.0 installata, tolta e reinstallata dalla 1.0.0: vale l'ultimo arrivo."""
    b = Banco(monkeypatch, tmp_path)
    b.snapshot("1.0.0", "1.1.0", 9000)
    ultimo = b.snapshot("1.0.0", "1.1.0", 300)
    assert b.corri(with_data=True) == 0
    assert b.ripristinato == ultimo.name


def test_un_rollback_in_avanti_non_trova_i_dati_di_allora(monkeypatch, tmp_path, capsys):
    """Dopo un rollback manuale la precedente è la 1.1.0 e in esercizio c'è la 1.0.0. Lo snapshot
    «verso la 1.0.0» è di quando la 1.0.0 fu installata, dalla 0.9.0: dati molto più vecchi.
    Non è quello di questo passaggio: ci si ferma, dicendo che cosa c'è."""
    b = Banco(monkeypatch, tmp_path)
    b.stato["previous"] = "1.1.0"
    monkeypatch.setattr(v, "current_version", lambda repo: "1.0.0")
    b.snapshot("0.9.0", "1.0.0", 90000)
    b.snapshot("1.0.0", "1.1.0", 5000)
    with pytest.raises(SystemExit) as e:
        b.corri(with_data=True)
    detto = capsys.readouterr().err
    assert e.value.code == 1 and "prima dell'update da 1.1.0 a 1.0.0" in detto
    assert "da 0.9.0 a 1.0.0" in detto and "da 1.0.0 a 1.1.0" in detto      # l'elenco di ciò che c'è
    assert "snapshot_restore" not in b.eventi and b.eventi == ["lock"]


def test_le_versioni_si_confrontano_con_o_senza_la_v(monkeypatch, tmp_path):
    b = Banco(monkeypatch, tmp_path)
    giusto = b.snapshot("v1.0.0", "v1.1.0", 400, nome="1.1.0-con-la-v")
    assert b.corri(with_data=True) == 0 and b.ripristinato == giusto.name


def test_uno_snapshot_incompleto_o_col_meta_rotto_non_si_usa(monkeypatch, tmp_path):
    b = Banco(monkeypatch, tmp_path)
    base = b.repo / "var" / "snapshot" / "pre-update"
    giusto = b.snapshot("1.0.0", "1.1.0", 5000)
    (base / "1.1.0-a-meta").mkdir()                                   # senza meta.json
    rotto = base / "1.1.0-rotto"
    rotto.mkdir()
    (rotto / "meta.json").write_text("{non json")
    lista = base / "1.1.0-lista"
    lista.mkdir()
    (lista / "meta.json").write_text("[1, 2]")
    assert b.corri(with_data=True) == 0 and b.ripristinato == giusto.name


def test_senza_with_data_gli_snapshot_non_si_guardano(monkeypatch, tmp_path):
    b = Banco(monkeypatch, tmp_path)
    monkeypatch.setattr(v, "snapshot_verso", lambda *a, **k: pytest.fail("guardato senza --with-data"))
    assert b.corri() == 0 and "snapshot_restore" not in b.eventi


# ── la potatura non cancella lo snapshot della versione in esercizio ───────────────────────────

def _nomi(repo: Path) -> set[str]:
    return {d.name for d in (repo / "var" / "snapshot" / "pre-update").iterdir()}


def test_due_tentativi_falliti_poi_il_check_giornaliero_lo_snapshot_utile_resta(monkeypatch, tmp_path):
    """In esercizio la 1.1.0; falliti un update verso la 1.2.0 e uno verso la 1.3.0. Le «ultime
    due versioni» per nome sono i due tentativi: lo snapshot della 1.1.0, l'unico che un rollback
    coi dati può usare, usciva dalla protezione e la potatura del check lo cancellava."""
    b = Banco(monkeypatch, tmp_path)
    giusto = b.snapshot("1.0.0", "1.1.0", 9000)
    b.snapshot("1.1.0", "1.2.0", 800)
    b.snapshot("1.1.0", "1.3.0", 60)
    v.snapshot_prune(b.repo, keep=v.snapshot_latest(b.repo))           # com'era: lo cancella
    assert giusto.name not in _nomi(b.repo)
    giusto = b.snapshot("1.0.0", "1.1.0", 9000)
    v.snapshot_prune(b.repo, keep=v.snapshot_latest(b.repo),           # com'è nel check di oggi
                     anche=v.snapshot_verso(b.repo, "1.1.0"))
    assert _nomi(b.repo) == {giusto.name, "1.2.0-000800", "1.3.0-000060"}
    assert b.corri(with_data=True) == 0 and b.ripristinato == giusto.name


def test_il_check_giornaliero_protegge_lo_snapshot_della_versione_in_esercizio():
    """Il cablaggio: la potatura del check passa `anche`, con la versione che il `.env` dichiara."""
    import inspect
    corpo = inspect.getsource(v)
    assert "anche=snapshot_verso(repo, current_version(repo)))" in corpo
    assert "snapshot_prune(repo, keep=snap, anche=snapshot_verso(repo, previous))" in corpo


def test_la_potatura_senza_anche_resta_quella_di_prima(monkeypatch, tmp_path):
    """`anche` può solo proteggere di più: senza, n e n-1 più `keep`, come dal 29/08."""
    b = Banco(monkeypatch, tmp_path)
    b.snapshot("0.8.0", "0.9.0", 9000)
    b.snapshot("0.9.0", "1.0.0", 5000)
    tenuto = b.snapshot("1.0.0", "1.1.0", 300)
    v.snapshot_prune(b.repo, keep=None)
    assert _nomi(b.repo) == {"1.0.0-005000", tenuto.name}


# ── 06/12/2026: il primo `rollback --with-data` su una macchina vera ────────────────────────────
# Il ripristino dei dati è fallito (restore.sh moriva su uno snapshot) e l'eccezione è salita
# fino a `main`: stack GIÙ, il .env già alla versione di prima, state.json ancora a quella nuova.
# Un secondo tentativo non era più possibile («snapshot da 1.0.0 a 1.0.0»). Il ritorno
# automatico protegge ogni passo dal 21/11; quello manuale no.
def _banco_col_passo_rotto(monkeypatch, tmp_path, passo: str):
    import subprocess
    b = Banco(monkeypatch, tmp_path)
    b.snapshot("1.0.0", "1.1.0", 500)

    def rotto(*a, **k):
        b.eventi.append(passo + " (rotto)")
        raise subprocess.CalledProcessError(2, ["bash", "tools/restore.sh"])

    monkeypatch.setattr(v, passo, rotto)
    return b


def test_se_il_env_non_si_scrive_lo_stato_non_dice_il_contrario(monkeypatch, tmp_path, capsys):
    """Rilettura di Sagoma: lo stack sale con la versione passata a mano, ma tutto ciò che lo
    rialza dopo (le unit, un riavvio) legge il .env e fa ripartire la versione NUOVA. Lo stato
    segue ciò che il .env dice davvero, e l'allarme ha parole sue."""
    b = _banco_col_passo_rotto(monkeypatch, tmp_path, "versione_set")
    with pytest.raises(SystemExit) as e:
        b.corri(with_data=True)
    assert e.value.code == 2
    assert b.salvato.get("current") != "1.0.0" and b.salvato["previous"] == "1.0.0"
    assert b.salvato["history"][-1]["passi_falliti"] == ["versione nel .env"]
    err = capsys.readouterr().err
    assert "al prossimo riavvio riparte la v1.1.0" in err and "VPS1777_TAG" in err


def test_se_falliscono_i_dati_dice_come_ripristinarli_da_quello_snapshot(monkeypatch, tmp_path, capsys):
    b = _banco_col_passo_rotto(monkeypatch, tmp_path, "snapshot_restore")
    with pytest.raises(SystemExit):
        b.corri(with_data=True)
    err = capsys.readouterr().err
    snap = b.repo / "var" / "snapshot" / "pre-update" / "1.1.0-000500"
    assert f"bash tools/restore.sh --yes --volumes-only {','.join(v.SNAPSHOT_VOLUMES)} {snap}" in err
    assert "Lo snapshot è ancora lì" in err and "possono essere parziali" in err
    # il gesto d'istinto farebbe il contrario: va detto
    assert "NON rilanciare `rollback --with-data`" in err and "backup" in err


@pytest.mark.parametrize("passo", ["snapshot_restore", "install_systemd_units",
                                   "assicura_webapp_secret"])
def test_un_passo_fallito_non_lascia_lo_stack_giu(monkeypatch, tmp_path, capsys, passo):
    b = _banco_col_passo_rotto(monkeypatch, tmp_path, passo)
    with pytest.raises(SystemExit) as e:
        b.corri(with_data=True)
    assert e.value.code == 2
    # lo stack torna su e si guarda se è sano, DOPO il passo rotto
    dopo = b.eventi[b.eventi.index(passo + " (rotto)"):]
    assert "compose -d" in dopo and "health_gate" in dopo, b.eventi
    # lo stato registrato segue ciò che gira: la versione di prima è quella corrente
    assert (b.salvato["current"], b.salvato["previous"]) == ("1.0.0", "1.1.0")
    # e non si dice «completato»: si dice quale passo è fallito e che lo stack è su
    uscita = capsys.readouterr()
    assert "completato" not in uscita.out
    assert "passi falliti" in uscita.err and "lo stack è su" in uscita.err


def test_se_falliscono_i_dati_lo_dice_per_nome_e_avvisa(monkeypatch, tmp_path, capsys):
    b = _banco_col_passo_rotto(monkeypatch, tmp_path, "snapshot_restore")
    with pytest.raises(SystemExit):
        b.corri(with_data=True)
    assert "restore dei dati dallo snapshot" in capsys.readouterr().err
    assert "telegram" in b.eventi
    assert b.salvato["history"][-1]["event"] == "manual_rollback"
    assert b.salvato["history"][-1]["passi_falliti"] == ["restore dei dati dallo snapshot"]
