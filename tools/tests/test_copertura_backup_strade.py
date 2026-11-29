"""La sorveglianza della copertura dei backup: che cosa DICE e a chi, strada per strada.

Le prove in `test_vps1777.py` guardano lo stato che resta (`copertura_max`, `…_scesa_da`),
sempre con `notifica=False`. Qui si guarda il resto: la notifica parte una volta sola per
transizione e mai quando non è chiesta, la marca del tempo non si riscrive, l'avviso nel log
scatta sotto la promessa e non alla promessa, il «tornata» si dice solo dopo una discesa.
"""
from __future__ import annotations

import importlib.util
import itertools
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("vps1777_copertura", _ROOT / "tools" / "vps1777.py")
v = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v)

REPO = Path("/non-usato")
ATTESA = v.COPERTURA_BACKUP_ATTESA


@pytest.fixture
def detto(monkeypatch):
    """Sostituisce ciò che parla: ogni voce finisce in una lista, l'ora cambia a ogni lettura."""
    voci: list[tuple[str, str]] = []
    ora = itertools.count(1)
    monkeypatch.setattr(v, "telegram_notify", lambda repo, testo, *a, **k: voci.append(("telegram", testo)))
    monkeypatch.setattr(v, "warn", lambda testo, *a, **k: voci.append(("warn", testo)))
    monkeypatch.setattr(v, "ok", lambda testo, *a, **k: voci.append(("ok", testo)))
    monkeypatch.setattr(v, "now_iso", lambda: f"ora-{next(ora)}")
    return voci


def _misura(monkeypatch, quanti, primo="2026-11-01", ultimo="2026-11-29"):
    monkeypatch.setattr(v, "copertura_backup", lambda repo: (quanti, primo, ultimo))


def _canali(voci):
    return [canale for canale, _ in voci]


def test_la_cecita_si_notifica_una_volta_e_la_marca_non_si_riscrive(detto, monkeypatch):
    _misura(monkeypatch, None, None, None)
    st = {"copertura_max": 7}
    v._sorveglia_copertura_backup(REPO, st, True)
    assert _canali(detto) == ["warn", "telegram"] and st["copertura_cieca_da"] == "ora-1"
    v._sorveglia_copertura_backup(REPO, st, True)
    assert _canali(detto) == ["warn", "telegram", "warn"], "la seconda volta si dice nel log e basta"
    assert st == {"copertura_max": 7, "copertura_cieca_da": "ora-1"}


def test_la_cecita_senza_notifica_non_scrive_a_nessuno(detto, monkeypatch):
    _misura(monkeypatch, None, None, None)
    v._sorveglia_copertura_backup(REPO, {}, False)
    assert _canali(detto) == ["warn"]


def test_alla_promessa_non_si_avvisa_sotto_si(detto, monkeypatch):
    _misura(monkeypatch, ATTESA)
    v._sorveglia_copertura_backup(REPO, {}, True)
    assert detto == []
    _misura(monkeypatch, ATTESA - 1)
    v._sorveglia_copertura_backup(REPO, {}, True)
    assert _canali(detto) == ["warn"], "una finestra che si riempie si dice nel log, non a Telegram"


def test_la_discesa_si_notifica_una_volta_e_dice_da_quanto(detto, monkeypatch):
    _misura(monkeypatch, 2)
    st = {"copertura_max": ATTESA}
    v._sorveglia_copertura_backup(REPO, st, True)
    assert _canali(detto) == ["warn", "telegram"]
    assert f"erano {ATTESA}" in detto[1][1] and "2 giorni distinti" in detto[1][1]
    assert st["copertura_scesa_da"] == "ora-1"
    v._sorveglia_copertura_backup(REPO, st, True)
    assert _canali(detto) == ["warn", "telegram", "warn"]
    assert st["copertura_scesa_da"] == "ora-1", "la marca è di quando è scesa, non dell'ultimo giro"


def test_la_discesa_senza_notifica_si_segna_e_basta(detto, monkeypatch):
    _misura(monkeypatch, 2)
    st = {"copertura_max": ATTESA}
    v._sorveglia_copertura_backup(REPO, st, False)
    assert _canali(detto) == ["warn"] and st["copertura_scesa_da"] == "ora-1"


def test_il_ritorno_si_dice_solo_dopo_una_discesa(detto, monkeypatch):
    _misura(monkeypatch, ATTESA)
    v._sorveglia_copertura_backup(REPO, {"copertura_max": ATTESA}, True)
    assert detto == [], "niente è sceso: non c'è niente che sia tornato"
    st = {"copertura_max": ATTESA, "copertura_scesa_da": "prima"}
    v._sorveglia_copertura_backup(REPO, st, True)
    assert _canali(detto) == ["ok", "telegram"] and "tornata" in detto[1][1]
    assert "copertura_scesa_da" not in st


def test_il_ritorno_senza_notifica_si_dice_solo_nel_log(detto, monkeypatch):
    _misura(monkeypatch, ATTESA)
    v._sorveglia_copertura_backup(REPO, {"copertura_max": ATTESA, "copertura_scesa_da": "prima"}, False)
    assert _canali(detto) == ["ok"]
