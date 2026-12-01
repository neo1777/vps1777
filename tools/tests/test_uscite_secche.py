"""Le uscite secche (`die`) dei comandi che cambiano la macchina avvisano su Telegram.

Rilievo A9 della rilettura del 28/11/2026: `die()` esce con `sys.exit`, l'eccezione scavalcava
`_esci(main())` e l'avviso «USCITO n» non partiva. Un update lanciato a mano che si fermava
presto restava muto. La scelta di chi possiede la macchina (30/11/2026): avvisano i soli
comandi che cambiano la macchina; non un comando scritto male, non un'uscita voluta.

Qui `main` e Telegram sono finti e si esegue la coda vera della CLI: `_esci(_main_con_le_uscite_secche())`.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("vps1777_cli_uscite", _ROOT / "tools" / "vps1777.py")
v = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v)


def _corri(monkeypatch, tmp_path, *, comando, corpo, argv=None, sotto_systemd=False):
    """Esegue la coda della CLI con un `main` finto. Ritorna (codice d'uscita, avvisi mandati)."""
    avvisi: list[str] = []

    def main_finto() -> int:
        if comando is not None:                      # come `main()`: il comando si sa DOPO parse_args
            monkeypatch.setattr(v, "_COMANDO_RISOLTO", comando)
            monkeypatch.setattr(v, "_REPO_RISOLTO", tmp_path)
        return corpo()

    monkeypatch.setattr(v, "main", main_finto)
    monkeypatch.setattr(v, "_COMANDO_RISOLTO", None)
    monkeypatch.setattr(v, "_USCITA_VOLUTA", False)
    monkeypatch.setattr(v, "telegram_notify", lambda repo, testo: avvisi.append(testo))
    monkeypatch.setattr(v, "find_repo", lambda home: tmp_path)
    monkeypatch.setattr(v.sys, "argv", ["vps1777", *(argv or [comando or "x"])])
    if sotto_systemd:
        monkeypatch.setenv("INVOCATION_ID", "abc")
    else:
        monkeypatch.delenv("INVOCATION_ID", raising=False)
    with pytest.raises(SystemExit) as uscita:
        v._esci(v._main_con_le_uscite_secche())
    codice = uscita.value.code
    return (codice if isinstance(codice, int) else 1), avvisi


# ───────────────────────────── ciò che ora avvisa ─────────────────────────────

@pytest.mark.parametrize("comando", sorted(v.COMANDI_CHE_CAMBIANO_LA_MACCHINA))
def test_un_uscita_secca_di_un_comando_che_cambia_la_macchina_avvisa(monkeypatch, tmp_path, capsys, comando):
    codice, avvisi = _corri(monkeypatch, tmp_path, comando=comando,
                            corpo=lambda: v.die("manca il bundle della release"))
    assert codice == 1
    assert len(avvisi) == 1 and f"«{comando}» è USCITO 1" in avvisi[0]
    assert "manca il bundle della release" in capsys.readouterr().err      # il messaggio resta nel terminale


def test_il_codice_scelto_da_die_arriva_intero(monkeypatch, tmp_path):
    codice, avvisi = _corri(monkeypatch, tmp_path, comando="update", corpo=lambda: v.die("rollback fallito", 2))
    assert codice == 2 and "USCITO 2" in avvisi[0]


def test_un_SystemExit_col_testo_esce_1_stampa_il_testo_e_avvisa(monkeypatch, tmp_path, capsys):
    def corpo():
        raise SystemExit("🔴 le unit verrebbero installate con User=root")
    codice, avvisi = _corri(monkeypatch, tmp_path, comando="update", corpo=corpo)
    assert codice == 1 and len(avvisi) == 1
    assert "User=root" in capsys.readouterr().err


def test_un_eccezione_non_gestita_in_update_o_rollback_esce_1_con_la_traccia_e_avvisa(monkeypatch, tmp_path, capsys):
    def corpo():
        raise KeyError("previous_images")
    for comando in ("update", "rollback"):
        codice, avvisi = _corri(monkeypatch, tmp_path, comando=comando, corpo=corpo)
        assert codice == 1 and len(avvisi) == 1 and "USCITO 1" in avvisi[0]
        err = capsys.readouterr().err
        assert "Traceback" in err and "KeyError: 'previous_images'" in err      # la traccia resta nel terminale


def test_un_eccezione_non_gestita_negli_altri_comandi_prosegue_com_era(monkeypatch, tmp_path):
    avvisi: list[str] = []

    def main_finto() -> int:
        monkeypatch.setattr(v, "_COMANDO_RISOLTO", "status")
        raise KeyError("x")
    monkeypatch.setattr(v, "main", main_finto)
    monkeypatch.setattr(v, "_USCITA_VOLUTA", False)
    monkeypatch.setattr(v, "telegram_notify", lambda repo, testo: avvisi.append(testo))
    monkeypatch.delenv("INVOCATION_ID", raising=False)
    with pytest.raises(KeyError):
        v._esci(v._main_con_le_uscite_secche())
    assert avvisi == []


def test_il_ctrl_c_non_gestito_non_diventa_un_avviso(monkeypatch, tmp_path):
    avvisi: list[str] = []

    def main_finto() -> int:
        monkeypatch.setattr(v, "_COMANDO_RISOLTO", "update")
        raise KeyboardInterrupt
    monkeypatch.setattr(v, "main", main_finto)
    monkeypatch.setattr(v, "_USCITA_VOLUTA", False)
    monkeypatch.setattr(v, "telegram_notify", lambda repo, testo: avvisi.append(testo))
    monkeypatch.delenv("INVOCATION_ID", raising=False)
    with pytest.raises(KeyboardInterrupt):
        v._esci(v._main_con_le_uscite_secche())
    assert avvisi == []


def test_il_testo_di_un_SystemExit_passa_dalla_redazione(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(v, "_redigi", lambda s: s.replace("segretissimo", "[REDATTO]"))

    def corpo():
        raise SystemExit("non va: segretissimo")
    _corri(monkeypatch, tmp_path, comando="update", corpo=corpo)
    err = capsys.readouterr().err
    assert "[REDATTO]" in err and "segretissimo" not in err


def test_l_uscita_a_fine_comando_avvisa_come_prima(monkeypatch, tmp_path):
    codice, avvisi = _corri(monkeypatch, tmp_path, comando="update", corpo=lambda: 2)
    assert codice == 2 and len(avvisi) == 1


# ───────────────────────────── ciò che NON deve avvisare ─────────────────────────────

def test_un_no_a_una_conferma_non_avvisa(monkeypatch, tmp_path):
    codice, avvisi = _corri(monkeypatch, tmp_path, comando="rollback",
                            corpo=lambda: v.die("annullato", voluta=True))
    assert codice == 1 and avvisi == []


def test_il_lucchetto_occupato_non_avvisa(monkeypatch, tmp_path):
    codice, avvisi = _corri(monkeypatch, tmp_path, comando="update",
                            corpo=lambda: v.die("update già in corso (lock attivo)", v.ESITO_LOCK_OCCUPATO))
    assert codice == v.ESITO_LOCK_OCCUPATO and avvisi == []


def test_un_comando_scritto_male_o_un_aiuto_non_avvisano(monkeypatch, tmp_path):
    # escono dentro parse_args: il comando non è ancora noto
    for codice_argparse in (2, 0):
        def corpo(c=codice_argparse):
            raise SystemExit(c)
        codice, avvisi = _corri(monkeypatch, tmp_path, comando=None, corpo=corpo, argv=["updaet"])
        assert codice == codice_argparse and avvisi == []


@pytest.mark.parametrize("comando", ["status", "check", "version", "secrets-status", "archive-ingest", "bootstrap"])
def test_l_uscita_secca_degli_altri_comandi_resta_nel_terminale(monkeypatch, tmp_path, comando):
    codice, avvisi = _corri(monkeypatch, tmp_path, comando=comando, corpo=lambda: v.die("non va"))
    assert codice == 1 and avvisi == []


def test_un_uscita_secca_con_zero_non_avvisa(monkeypatch, tmp_path):
    def corpo():
        raise SystemExit(0)
    codice, avvisi = _corri(monkeypatch, tmp_path, comando="update", corpo=corpo)
    assert codice == 0 and avvisi == []


def test_sotto_systemd_tace_anche_l_uscita_secca(monkeypatch, tmp_path):
    # lì avvisa OnFailure=: due avvisi per lo stesso guasto non servono
    codice, avvisi = _corri(monkeypatch, tmp_path, comando="update", corpo=lambda: v.die("manca"),
                            sotto_systemd=True)
    assert codice == 1 and avvisi == []


def test_se_l_avviso_si_rompe_il_codice_resta_quello_vero(monkeypatch, tmp_path):
    def rotto(repo, testo):
        raise RuntimeError("Telegram irraggiungibile")
    monkeypatch.setattr(v, "main", lambda: v.die("manca", 3))
    monkeypatch.setattr(v, "_COMANDO_RISOLTO", "update")
    monkeypatch.setattr(v, "_USCITA_VOLUTA", False)
    monkeypatch.setattr(v, "telegram_notify", rotto)
    monkeypatch.setattr(v, "find_repo", lambda home: tmp_path)
    monkeypatch.delenv("INVOCATION_ID", raising=False)
    with pytest.raises(SystemExit) as uscita:
        v._esci(v._main_con_le_uscite_secche())
    assert uscita.value.code == 3


# ───────────────────────────── il filo, nel codice vero ─────────────────────────────

def test_le_uscite_volute_del_codice_sono_marcate():
    sorgente = (_ROOT / "tools" / "vps1777.py").read_text(encoding="utf-8")
    assert 'die("annullato")' not in sorgente and sorgente.count('die("annullato", voluta=True)') == 3
    assert 'die("interrotto", voluta=True)' in sorgente
    assert "_esci(_main_con_le_uscite_secche())" in sorgente
    assert "_COMANDO_RISOLTO = args.cmd" in sorgente


def test_i_comandi_che_avvisano_sono_quelli_scelti():
    # scelta 2026-11-30-soglia-avvisi-uscite-per-errore: update e rollback (il ripristino dei dati
    # è `rollback --with-data`). Cambiare l'insieme è una scelta, non un dettaglio.
    assert v.COMANDI_CHE_CAMBIANO_LA_MACCHINA == {"update", "rollback"}


def test_i_comandi_che_avvisano_esistono_davvero():
    sorgente = (_ROOT / "tools" / "vps1777.py").read_text(encoding="utf-8")
    for comando in v.COMANDI_CHE_CAMBIANO_LA_MACCHINA:
        assert f'"{comando}": cmd_' in sorgente, comando
