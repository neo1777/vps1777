"""Due silenzi del timer giornaliero (W5, 04/10/2026).

① Il backup notturno che si ferma. H59 avvisa quando la copertura SCENDE, ma la potatura
la fa backup.sh stesso: se il backup non gira più, non pota più, i file restano e la
copertura resta al massimo. Un backup morto aveva l'aspetto di uno sano. Ora si guarda
anche l'età dell'ultima copia, come per il livello archivio.

② Il disco. C'era una guardia sugli upload, ma niente che guardasse lo spazio ogni giorno:
il disco si riempie anche di backup, log e immagini, e a disco pieno il primo a fallire è
proprio il backup.
"""
from __future__ import annotations

import importlib.util
from collections import namedtuple
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("vps1777_cli_w5", _ROOT / "tools" / "vps1777.py")
v = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v)


def _backup(repo: Path, giorni_fa: int) -> None:
    d = repo / "backups"
    d.mkdir(exist_ok=True)
    giorno = (datetime.now(timezone.utc) - timedelta(days=giorni_fa)).strftime("%Y-%m-%d")
    (d / f"vps1777-{giorno}-030000.tar.age").write_bytes(b"x")


def test_il_notturno_fermo_si_arma_oltre_due_giorni_e_si_disarma(tmp_path):
    st: dict = {}
    v._sorveglia_backup_notturno(tmp_path, st, notifica=False)          # nessun backup ancora
    assert "notturno_fermo_da" not in st
    for n in range(3, 10):                                              # sette giorni, l'ultimo 3 giorni fa
        _backup(tmp_path, n)
    assert v.copertura_backup(tmp_path)[0] == 7, "la copertura è piena: H59 da solo tacerebbe"
    v._sorveglia_backup_notturno(tmp_path, st, notifica=False)
    assert st.get("notturno_fermo_da"), "tre giorni senza backup: deve armarsi"
    _backup(tmp_path, 0)
    v._sorveglia_backup_notturno(tmp_path, st, notifica=False)
    assert "notturno_fermo_da" not in st, "è tornato: si disarma"


def test_due_giorni_non_sono_ancora_un_guasto(tmp_path):
    st: dict = {}
    _backup(tmp_path, 2)
    v._sorveglia_backup_notturno(tmp_path, st, notifica=False)
    assert "notturno_fermo_da" not in st


def test_la_notifica_parte_una_volta_sola(tmp_path, monkeypatch):
    mandati: list[str] = []
    monkeypatch.setattr(v, "telegram_notify", lambda _repo, testo: mandati.append(testo))
    st: dict = {}
    _backup(tmp_path, 5)
    v._sorveglia_backup_notturno(tmp_path, st, notifica=True)
    v._sorveglia_backup_notturno(tmp_path, st, notifica=True)
    assert len(mandati) == 1 and "5 giorni" in mandati[0]


_Uso = namedtuple("_Uso", "total used free")


def test_il_disco_quasi_pieno_si_arma_e_si_disarma(tmp_path, monkeypatch):
    mandati: list[str] = []
    monkeypatch.setattr(v, "telegram_notify", lambda _repo, testo: mandati.append(testo))
    libero = {"f": 50}
    monkeypatch.setattr(v.shutil, "disk_usage", lambda _p: _Uso(100 * 1024**3, 0, libero["f"] * 1024**3))
    st: dict = {}
    v._sorveglia_disco(tmp_path, st, notifica=True)
    assert "disco_pieno_da" not in st and mandati == []
    libero["f"] = 8
    v._sorveglia_disco(tmp_path, st, notifica=True)
    v._sorveglia_disco(tmp_path, st, notifica=True)
    assert st.get("disco_pieno_da") and len(mandati) == 1 and "8%" in mandati[0]
    libero["f"] = 30
    v._sorveglia_disco(tmp_path, st, notifica=True)
    assert "disco_pieno_da" not in st and len(mandati) == 2 and mandati[1].startswith("🟢")


def test_un_disco_non_leggibile_non_e_un_disco_pieno(tmp_path, monkeypatch):
    def _rotto(_p):
        raise PermissionError("negato")
    monkeypatch.setattr(v.shutil, "disk_usage", _rotto)
    st: dict = {}
    v._sorveglia_disco(tmp_path, st, notifica=False)
    assert "disco_pieno_da" not in st


def test_il_check_giornaliero_chiama_le_due_sorveglianze():
    testo = (_ROOT / "tools" / "vps1777.py").read_text(encoding="utf-8")
    corpo = testo.split("def cmd_check(", 1)[1].split("\ndef ", 1)[0]
    assert "_sorveglia_backup_notturno(repo, st," in corpo
    assert "_sorveglia_disco(repo, st," in corpo


# ③ Il giro che FALLISCE (25/11/2026, rilievo di Sagoma): prima lo si vedeva solo due notti
# dopo, quando l'ultima copia superava i due giorni. Ora il cron scrive l'esito e il check
# lo legge il giorno dopo.

def _esito(repo: Path, testo: str, ore_fa: int) -> None:
    import os
    d = repo / "backups"
    d.mkdir(exist_ok=True)
    f = d / "ultimo-esito"
    f.write_text(testo + "\n", encoding="utf-8")
    t = (datetime.now(timezone.utc) - timedelta(hours=ore_fa)).timestamp()
    os.utime(f, (t, t))


def test_un_giro_fallito_si_dice_una_volta_e_poi_il_ritorno(tmp_path, monkeypatch):
    mandati: list[str] = []
    monkeypatch.setattr(v, "telegram_notify", lambda _repo, testo: mandati.append(testo))
    st: dict = {}
    v._sorveglia_esito_backup(tmp_path, st, notifica=True)            # nessun file: silenzio
    assert mandati == [] and "backup_fallito_il" not in st
    _esito(tmp_path, "0", 20)
    v._sorveglia_esito_backup(tmp_path, st, notifica=True)            # riuscito e niente da disarmare
    assert mandati == []
    _esito(tmp_path, "1", 20)
    v._sorveglia_esito_backup(tmp_path, st, notifica=True)
    v._sorveglia_esito_backup(tmp_path, st, notifica=True)            # lo stesso giro: una notifica
    assert len(mandati) == 1 and "fallito" in mandati[0] and "«1»" in mandati[0]
    _esito(tmp_path, "2", 1)                                          # un altro giro fallito: un'altra
    v._sorveglia_esito_backup(tmp_path, st, notifica=True)
    assert len(mandati) == 2
    _esito(tmp_path, "0", 0)
    v._sorveglia_esito_backup(tmp_path, st, notifica=True)
    assert len(mandati) == 3 and "riuscito" in mandati[2] and "backup_fallito_il" not in st


def test_un_esito_illeggibile_conta_come_fallito(tmp_path):
    st: dict = {}
    _esito(tmp_path, "", 3)                                           # un file scritto a metà
    v._sorveglia_esito_backup(tmp_path, st, notifica=False)
    assert st.get("backup_fallito_il")


def test_un_giro_mai_partito_si_dice_il_giorno_dopo(tmp_path, monkeypatch):
    """`crond` in piedi che non riesce a lanciare il lavoro lascia lo «0» della notte prima: sembrava riuscito."""
    mandati: list[str] = []
    monkeypatch.setattr(v, "telegram_notify", lambda _repo, testo: mandati.append(testo))
    st: dict = {}

    def guarda():
        v._sorveglia_backup_non_partito(tmp_path, st, notifica=True)
    guarda()                                    # nessun file: silenzio
    _esito(tmp_path, "0", 24)                   # il check gira prima delle 03:00: 24 ore sono la notte scorsa
    guarda()
    assert mandati == [] and st == {}
    _esito(tmp_path, "0", 46)                   # una notte saltata
    guarda()
    guarda()
    assert len(mandati) == 1 and "non è partito" in mandati[0] and "46 ore" in mandati[0]
    _esito(tmp_path, "1", 2)                    # è ripartito, anche se è fallito: quello lo dice l'altra sorveglianza
    guarda()
    assert len(mandati) == 2 and "ripartito" in mandati[1] and st == {}


def test_col_backup_spento_un_esito_vecchio_non_e_un_guasto(tmp_path, monkeypatch):
    monkeypatch.setattr(v, "telegram_notify", lambda *_a: pytest.fail("nessuna notifica"))
    (tmp_path / ".env").write_text("VPS1777_FEATURES=autoupdate\n", encoding="utf-8")
    _esito(tmp_path, "0", 900)
    st: dict = {}
    v._sorveglia_backup_non_partito(tmp_path, st, notifica=True)
    assert st == {}


def test_il_check_giornaliero_chiama_la_sorveglianza_dell_esito():
    sorgente = (_ROOT / "tools" / "vps1777.py").read_text(encoding="utf-8")
    corpo = sorgente[sorgente.index("def cmd_check("):]
    corpo = corpo[:corpo.index("\ndef ")]
    assert "_sorveglia_esito_backup(repo, st," in corpo
    assert "_sorveglia_backup_non_partito(repo, st," in corpo
