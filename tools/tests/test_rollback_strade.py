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
    def __init__(self, monkeypatch, tmp_path, *, risposta="s", sano=(True, ""), snap="snap-1"):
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
        m(v, "current_version", lambda repo: "1.1.0")
        m(v, "input", chiedi, raising=False)
        m(v, "capture_current_images", reg("capture", {"gateway": "sha256:adesso"}))
        def lancia(cmd, **k):
            self.eventi.append("compose " + cmd[-1] if cmd[:2] == ["docker", "compose"] else "run")
            if cmd[-1] == "down":       # al `down` i file di prima non sono ancora tornati
                self.nel_repo_al_down = (self.repo / "compose.yaml").exists()
            return SimpleNamespace(returncode=0)

        def versione(*a, **k):
            self.eventi.append("versione_set")
            self.nel_repo_a_versione_set = (self.repo / "compose.yaml").exists()

        m(v, "run", lancia)
        m(v, "compose_cmd", lambda repo: ["docker", "compose"])
        m(v, "staging_dir", lambda repo, ver: self.staging / str(ver))
        m(v, "restore_rollback_files", reg("restore_rollback_files"))
        m(v, "versione_set", versione)
        m(v, "snapshot_latest", lambda repo: snap)
        m(v, "snapshot_restore", reg("snapshot_restore"))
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
    assert b.corri(yes=False, with_data=True) == 0
    assert ("input", "Rollback 1.1.0 → 1.0.0 + RESTORE DATI dallo snapshot? [s/N]: ") in b.eventi
    assert "snapshot_restore" in b.eventi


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
    b = Banco(monkeypatch, tmp_path, snap=None)
    with pytest.raises(SystemExit) as e:
        b.corri(with_data=True)
    assert e.value.code == 1 and "nessuno snapshot pre-update disponibile" in capsys.readouterr().err
    assert "snapshot_restore" not in b.eventi and not b.salvato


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
