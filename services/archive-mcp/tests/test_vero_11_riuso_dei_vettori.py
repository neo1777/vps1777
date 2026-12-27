"""Lo stesso testo non si calcola due volte (27/12/2026).

Un archivio nuovo è quasi sempre la fotografia dopo di uno che c'è già. Il costruttore copia i vettori dei testi che
un altro indice dello stesso metro ha già, e calcola solo il resto. Ciò che conta: l'indice che esce è IDENTICO a
quello calcolato per intero, e un donatore strano non può né fermarlo né sporcarlo.
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import costruisci_indice as ci  # noqa: E402
import test_costruisci_indice as tci  # noqa: E402
from test_indice_a_tratti import _vettori  # noqa: E402

from app import semantica  # noqa: E402

pytestmark = tci.vec
TUTTO = ci.Perimetro(tutto=True)
LUNGO = " ".join(f"{tci.FRASE} parte {i}" for i in range(120))      # più pezzi


def _db(cartella: Path, nome: str, testi: list[str]) -> Path:
    cartella.mkdir(exist_ok=True)
    return tci.nuovo_db(cartella / f"{nome}.db", [(f"{nome}{i}", "c", "2026-05-02", x) for i, x in enumerate(testi)])


def _da_solo(tmp_path: Path, testi: list[str]) -> dict:
    ci.costruisci(_db(tmp_path / "solo", "b", testi), tci.Finto(), TUTTO)
    return _vettori(tmp_path / "solo" / "b.vec.db")


VECCHI = [f"{tci.FRASE} vecchio {i}" for i in range(6)] + [LUNGO]
NUOVI = [f"{tci.FRASE} nuovo {i}" for i in range(3)]


def test_si_calcola_solo_cio_che_e_nuovo_e_l_indice_e_lo_stesso(tmp_path):
    ci.costruisci(_db(tmp_path / "v", "a", VECCHI), tci.Finto(), TUTTO)
    e = tci.Finto()
    esito = ci.costruisci(_db(tmp_path / "v", "b", NUOVI + VECCHI), e, TUTTO)
    # dei vecchi passa dal modello solo il campione con cui si prova il donatore
    assert sum("nuovo" in x for x in e.visti) == 3 and len(e.visti) <= 3 + ci.CAMPIONE
    assert esito.completo and esito.messaggi == 10 and esito.vettori_aggiunti - esito.vettori_riusati == 3
    assert _vettori(tmp_path / "v" / "b.vec.db") == _da_solo(tmp_path, NUOVI + VECCHI)
    c = tci.apri_indice(tmp_path / "v" / "b.vec.db")
    n = c.execute("SELECT n_chunk FROM indice_righe WHERE uuid='b9'").fetchone()[0]
    assert n > 1 and c.execute(f"SELECT count(*) FROM {semantica.TABELLA}").fetchone()[0] == 9 + n
    c.close()


def test_un_testo_ripetuto_nello_stesso_archivio_si_calcola_una_volta(tmp_path):
    testi = [NUOVI[0]] * 5 + [NUOVI[1], LUNGO, LUNGO]
    e = tci.Finto()
    esito = ci.costruisci(_db(tmp_path / "v", "b", testi), e, TUTTO, lotto=2)
    assert len(e.visti) == len(set(e.visti)) and esito.messaggi == 8 and not esito.note
    assert _vettori(tmp_path / "v" / "b.vec.db") == _da_solo(tmp_path, testi)


def test_a_tratti_finisce_e_da_lo_stesso_indice(tmp_path, monkeypatch):
    monkeypatch.setattr(ci, "_PAGINA_SQL", 2)
    ci.costruisci(_db(tmp_path / "v", "a", VECCHI), tci.Finto(), TUTTO)
    testi = NUOVI + VECCHI + NUOVI
    db = _db(tmp_path / "v", "b", testi)
    for _giro in range(20):
        esito = ci.costruisci(db, tci.Finto(), TUTTO, lotto=1, fine=0.0)
        if esito.completo:
            break
        assert not (tmp_path / "v" / "b.vec.db").exists()
    assert esito.completo and _vettori(tmp_path / "v" / "b.vec.db") == _da_solo(tmp_path, testi)


def _in_scrittura(idx: Path) -> sqlite3.Connection:
    c = sqlite3.connect(idx)
    ci._carica_vec(c)
    return c


def _rovina(idx: Path, come: str) -> None:
    if come == "non è un database":
        idx.write_bytes(b"x" * 5000)
        return
    c = _in_scrittura(idx)
    if come == "a metà":
        c.execute("UPDATE indice_meta SET valore='in costruzione' WHERE chiave='stato'")
    elif come == "altro modello":
        c.execute("UPDATE indice_meta SET valore='un-altro' WHERE chiave='modello_impronta'")
    elif come == "altro taglio":
        c.execute("UPDATE indice_meta SET valore='500/70' WHERE chiave='chunk'")
    elif come == "senza registro":
        c.execute("DROP TABLE indice_righe")
    elif come == "vettori scambiati":
        rid = [r[0] for r in c.execute(f"SELECT rowid FROM {semantica.TABELLA} ORDER BY rowid")]
        vv = [r[0] for r in c.execute(f"SELECT embedding FROM {semantica.TABELLA} ORDER BY rowid")]
        c.execute(f"DELETE FROM {semantica.TABELLA}")
        c.executemany(f"INSERT INTO {semantica.TABELLA}(rowid, embedding, msg_rowid) VALUES (?, ?, 1)",
                      list(zip(rid, vv[1:] + vv[:1], strict=True)))
    elif come == "senza vettori":
        c.execute(f"DELETE FROM {semantica.TABELLA}")
    c.commit()
    c.close()


@pytest.mark.parametrize("come", ["non è un database", "a metà", "altro modello", "altro taglio", "senza registro",
                                  "senza vettori", "vettori scambiati"])
def test_un_donatore_che_non_va_bene_si_salta(tmp_path, come):
    ci.costruisci(_db(tmp_path / "v", "a", VECCHI), tci.Finto(), TUTTO)
    _rovina(tmp_path / "v" / "a.vec.db", come)
    e = tci.Finto()
    esito = ci.costruisci(_db(tmp_path / "v", "b", VECCHI), e, TUTTO)
    assert esito.completo and esito.vettori_riusati == 0 and e.visti
    # un donatore che si apre ma mente si dice: intanto serve le ricerche
    assert any("a.vec.db" in n for n in esito.note) == (come in ("senza vettori", "vettori scambiati"))
    assert _vettori(tmp_path / "v" / "b.vec.db") == _da_solo(tmp_path, VECCHI)


def test_il_donatore_non_cambia_e_un_aggiornamento_riusa_anche_lui(tmp_path):
    a = _db(tmp_path / "v", "a", VECCHI)
    ci.costruisci(a, tci.Finto(), TUTTO)
    b = _db(tmp_path / "v", "b", NUOVI)
    ci.costruisci(b, tci.Finto(), TUTTO)
    prima = (tmp_path / "v" / "a.vec.db").read_bytes()
    c = tci.rw(b)
    c.executemany("INSERT INTO messages(uuid, project, ts, content) VALUES (?,'c','2026-05-03',?)",
                  [(f"z{i}", x) for i, x in enumerate(VECCHI)])
    c.commit()
    c.close()
    e = tci.Finto()
    esito = ci.costruisci(b, e)
    assert esito.modo == "incrementale" and esito.completo and esito.messaggi == 10
    assert esito.vettori_aggiunti == esito.vettori_riusati > 0 and len(e.visti) <= ci.CAMPIONE
    assert (tmp_path / "v" / "a.vec.db").read_bytes() == prima


def test_chi_ha_scritto_i_vettori_riusati_resta_nella_traccia(tmp_path):
    ci.costruisci(_db(tmp_path / "v", "a", VECCHI), tci.Finto(), TUTTO)
    c = _in_scrittura(tmp_path / "v" / "a.vec.db")
    c.execute("INSERT OR REPLACE INTO indice_meta VALUES ('impronte', '[\"piu-vecchia\", \"altra\"]')")
    c.commit()
    c.close()
    ci.costruisci(_db(tmp_path / "v", "b", VECCHI), tci.Finto(), TUTTO)
    c = sqlite3.connect(tmp_path / "v" / "b.vec.db")
    impronte = c.execute("SELECT valore FROM indice_meta WHERE chiave='impronte'").fetchone()[0]
    c.close()
    assert "piu-vecchia" in impronte and "altra" in impronte


def test_la_traccia_c_e_anche_se_il_tratto_muore_a_meta_della_copia(tmp_path, monkeypatch):
    """Il costruttore si ferma apposta quando qualcuno aspetta: i vettori copiati fin lì restano, e alla ripresa quei
    testi non mancano più. Chi li ha scritti si segna prima."""
    monkeypatch.setattr(ci, "_PAGINA_SQL", 2)
    monkeypatch.setattr(ci, "_torna", lambda *a: True)
    ci.costruisci(_db(tmp_path / "v", "a", VECCHI), tci.Finto(), TUTTO)
    c = _in_scrittura(tmp_path / "v" / "a.vec.db")
    c.execute("INSERT OR REPLACE INTO indice_meta VALUES ('impronte', '[\"piu-vecchia\"]')")
    c.commit()
    c.close()
    vero, volte = ci._vettori_di, []

    def cade(*a):
        volte.append(1)
        if len(volte) == 5:
            raise KeyboardInterrupt
        return vero(*a)
    monkeypatch.setattr(ci, "_vettori_di", cade)
    b = _db(tmp_path / "v", "b", VECCHI)
    with pytest.raises(KeyboardInterrupt):
        ci.costruisci(b, tci.Finto(), TUTTO)
    monkeypatch.setattr(ci, "_vettori_di", vero)
    (tmp_path / "v" / "a.vec.db").unlink()          # alla ripresa il donatore non c'è più
    ci.costruisci(b, tci.Finto(), TUTTO)
    c = sqlite3.connect(tmp_path / "v" / "b.vec.db")
    assert "piu-vecchia" in c.execute("SELECT valore FROM indice_meta WHERE chiave='impronte'").fetchone()[0]
    c.close()


def test_rifare_senza_riuso_calcola_tutto(tmp_path):
    a = _db(tmp_path / "v", "a", VECCHI)
    ci.costruisci(a, tci.Finto(), TUTTO)
    ci.costruisci(_db(tmp_path / "v", "b", VECCHI), tci.Finto(), TUTTO)
    e = tci.Finto()
    esito = ci.costruisci(a, e, TUTTO, ricostruisci=True, riuso=False)
    assert esito.vettori_riusati == 0 and len(e.visti) == esito.vettori
    assert ci._parser().parse_args(["--db", "x", "--senza-riuso"]).senza_riuso is True
