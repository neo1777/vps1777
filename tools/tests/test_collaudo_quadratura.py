"""`tools/collaudo-quadratura.py`: i suoi tre verdetti, sul comando com'è (non aveva una prova).

Lo strumento dice se un ingest dell'archivio chiude a zero: sorgente = indicizzati + scarti.
Qui i tre esiti (0 quadra, 1 non quadra o non calcolabile, 2 non ha potuto guardare) e le due
cose che non deve fare: chiamare «perdita» ciò che non sa leggere, e sommare due metri diversi.
"""
from __future__ import annotations

import sqlite3
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "collaudo-quadratura.py"


def _db(cartella: Path, *, libro_mastro: bool = True) -> Path:
    """Tre messaggi distinti (uno è uno stato) e tre lapidi, di due motivi."""
    p = cartella / "a.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE messages (uuid TEXT, project TEXT, ts TEXT)")
    c.executemany("INSERT INTO messages VALUES (?, ?, ?)",
                  [("a", "p", "2026-01-01"), ("b", "p", "2026-01-02"), ("c", "memory:x", "")])
    if libro_mastro:
        c.execute("CREATE TABLE skipped (reason TEXT)")
        c.executemany("INSERT INTO skipped VALUES (?)", [("vuoto",), ("vuoto",), ("troppo-grande",)])
    c.commit()
    c.close()
    return p


def _corri(*argomenti: object) -> tuple[int, str]:
    r = subprocess.run([sys.executable, str(SCRIPT), *map(str, argomenti)], capture_output=True, text=True)
    return r.returncode, r.stdout


def test_quadra_quando_ogni_riga_e_indicizzata_o_ha_la_sua_lapide(tmp_path):
    # 10 righe alla fonte: 5 lette (3 distinte + 2 doppioni) e 5 scartate (3 distinte + 2 doppioni)
    rc, out = _corri(_db(tmp_path), "--sorgente", 10, "--ingest-n", 5, "--ingest-skipped", 5)
    assert rc == 0, out
    assert "✓ QUADRA" in out and "10 = 3 in tabella + 2 dup-msg + 3 lapidi + 2 dup-scarto" in out


def test_un_residuo_non_e_zero_e_lo_dice_col_numero(tmp_path):
    rc, out = _corri(_db(tmp_path), "--sorgente", 12, "--ingest-n", 5, "--ingest-skipped", 5)
    assert rc == 1 and "✗ NON QUADRA. Residuo inspiegato: 2 righe." in out


def test_senza_il_numero_dell_ingest_non_tira_a_indovinare(tmp_path):
    rc, out = _corri(_db(tmp_path), "--sorgente", 10)
    assert rc == 1 and "QUADRATURA NON CALCOLABILE" in out and "natura IGNOTA" in out
    assert "QUADRA." not in out


def test_senza_gli_scarti_emessi_non_chiama_perdita_il_divario(tmp_path):
    rc, out = _corri(_db(tmp_path), "--sorgente", 10, "--ingest-n", 5)
    assert rc == 1 and "QUADRATURA PIENA NON CALCOLABILE" in out
    assert "dup-scarti O perdita" in out and "NON QUADRA" not in out


def test_gli_stati_si_contano_a_parte(tmp_path):
    _, out = _corri(_db(tmp_path), "--sorgente", 10, "--ingest-n", 5, "--ingest-skipped", 5)
    assert "STATI (non eventi): 1 righe" in out


def test_senza_il_libro_mastro_o_senza_il_file_non_ha_guardato(tmp_path):
    rc, out = _corri(_db(tmp_path, libro_mastro=False), "--sorgente", 10)
    assert rc == 2 and "non ha la tabella `skipped`" in out
    rc, out = _corri(tmp_path / "non-c-e.db", "--sorgente", 10)
    assert rc == 2 and "non trovo" in out
