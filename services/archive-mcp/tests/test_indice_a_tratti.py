"""Il costruttore a tratti (`--secondi`): si ferma a fine lotto, non pubblica, e riprende (22/12/2026).

Una prima costruzione sulla VPS chiede ore, e il lavoro notturno ne ha un numero finito. Qui si
prova che una catena di tratti FINISCE, che dà lo stesso indice di una corsa sola, che ciò che
cambia nel DB fra un tratto e l'altro entra, e che un tratto ucciso a metà di una transazione non
ferma per sempre i successivi. Dati sintetici; serve sqlite-vec (step «deps del lock»).
"""
from __future__ import annotations

import os
import signal
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import costruisci_indice as ci  # noqa: E402
import test_costruisci_indice as tci  # noqa: E402

from app import semantica  # noqa: E402

pytestmark = tci.vec
TUTTO = ci.Perimetro(tutto=True)
SCADUTO = 0.0                    # una scadenza già passata: un lotto per tratto


def _db(cartella: Path, n: int = 12) -> Path:
    return tci.nuovo_db(cartella / "g.db", [
        (f"u{i}", "c", "2026-05-02", f"{tci.FRASE} numero {i}") for i in range(n)])


def _vettori(idx: Path) -> dict[str, bytes]:
    """{uuid: vettore}: il contenuto dell'indice, senza i rowid interni."""
    c = tci.apri_indice(idx)
    try:
        chi = dict(c.execute("SELECT msg_rowid, uuid FROM indice_righe"))
        return {chi[r]: v for r, v in c.execute(f"SELECT msg_rowid, embedding FROM {semantica.TABELLA}")}
    finally:
        c.close()


def test_una_catena_di_tratti_finisce_e_da_lo_stesso_indice(tmp_path):
    db = _db(tmp_path)
    idx, parz = tmp_path / "g.vec.db", tmp_path / "g.vec.db.parziale"
    visti, avanti = [], []
    for giro in range(1, 10):
        e = tci.Finto()
        esito = ci.costruisci(db, e, TUTTO, lotto=5, fine=SCADUTO)
        visti += e.visti
        avanti.append(esito.messaggi)
        if esito.completo:
            break
        assert parz.is_file() and not idx.exists(), "un indice a metà è stato pubblicato"
        assert esito.modo == ("ricostruzione" if giro == 1 else "ripresa")
    assert avanti == [5, 10, 12] and idx.is_file() and not parz.exists()
    assert len(visti) == len(set(visti)) == 12, "un tratto ha rifatto il lavoro di un altro"
    (tmp_path / "solo").mkdir()
    ci.costruisci(_db(tmp_path / "solo"), tci.Finto(), TUTTO)
    assert _vettori(idx) == _vettori(tmp_path / "solo" / "g.vec.db")


def test_fra_due_tratti_il_db_cambia_e_l_indice_pubblicato_e_di_adesso(tmp_path):
    db = _db(tmp_path)
    ci.costruisci(db, tci.Finto(), TUTTO, lotto=5, fine=SCADUTO)
    c = tci.rw(db)
    c.execute("DELETE FROM messages WHERE uuid='u0'")
    c.execute("UPDATE messages SET content = content || ' riscritto' WHERE uuid='u1'")
    c.execute("INSERT INTO messages(uuid, project, ts, content) VALUES ('nuovo','c','2026-05-03',?)",
              (f"{tci.FRASE} arrivato fra due tratti",))
    c.commit()
    c.close()
    assert ci.costruisci(db, tci.Finto(), TUTTO).completo
    dentro = _vettori(tmp_path / "g.vec.db")
    assert "u0" not in dentro and "nuovo" in dentro and len(dentro) == 12
    assert dentro["u1"] == tci.vettore(semantica.PREFISSO_PASSAGGIO + f"{tci.FRASE} numero 1 riscritto")


def test_un_aggiornamento_a_tratti_lascia_servito_quello_di_prima(tmp_path):
    db = _db(tmp_path)
    ci.costruisci(db, tci.Finto(), TUTTO)
    prima = (tmp_path / "g.vec.db").read_bytes()
    c = tci.rw(db)
    c.executemany("INSERT INTO messages(uuid, project, ts, content) VALUES (?,'c','2026-05-03',?)",
                  [(f"n{i}", f"{tci.FRASE} seconda ondata {i}") for i in range(8)])
    c.commit()
    c.close()
    esito = ci.costruisci(db, tci.Finto(), lotto=5, fine=SCADUTO)
    assert esito.modo == "incrementale" and not esito.completo
    assert (tmp_path / "g.vec.db").read_bytes() == prima
    assert ci.costruisci(db, tci.Finto()).completo and len(_vettori(tmp_path / "g.vec.db")) == 20


def test_un_db_eliminato_durante_un_tratto_a_meta_non_lascia_vettori(tmp_path):
    db = _db(tmp_path)

    class Elimina(tci.Finto):
        def __call__(self, testi):
            db.unlink(missing_ok=True)
            return super().__call__(testi)
    with pytest.raises(ci.ErroreCostruttore, match="eliminato o sostituito"):
        ci.costruisci(db, Elimina(), TUTTO, lotto=5, fine=SCADUTO)
    assert [f.name for f in tmp_path.iterdir()] == []


def test_cli_esito_3_e_dice_quanto_manca(tmp_path, capsys):
    db = _db(tmp_path)

    def lancia(*altro):
        return ci.main(["--db", str(db), "--tutto", "--lotto", "5", "--secondi", "0.000001", *altro],
                       fabbrica=lambda _m, _t: tci.Finto())
    assert lancia() == 3
    assert "A METÀ: 5 messaggi su 12" in capsys.readouterr().out
    assert lancia("--json") == 3 and '"completo": false' in capsys.readouterr().out
    # --ricostruisci ripassato ricomincia: è scritto nell'aiuto, e il lavoro notturno non lo fa
    assert lancia("--ricostruisci") == 3 and "A METÀ: 5 messaggi" in capsys.readouterr().out
    assert lancia() == 3 and lancia() == 0


def test_cio_che_non_si_riprende_ha_un_esito_suo(tmp_path, capsys):
    """4 autorizza chi lancia a ricominciare da zero: un altro rifiuto (2) no, il lavoro è buono."""
    db = _db(tmp_path)

    def lancia(finto, *altro):
        return ci.main(["--db", str(db), "--tutto", "--lotto", "5", *altro], fabbrica=lambda _m, _t: finto)
    assert lancia(tci.Finto(), "--secondi", "0.000001") == 3

    class Guasto(tci.Finto):
        def __call__(self, testi):
            return [b"\0" * (semantica.DIM * 4) for _ in testi]
    assert lancia(Guasto()) == 2, "il modello guasto non dice niente sul lavoro già fatto"
    assert lancia(tci.Finto("un-altro-modello")) == 4
    assert "metro diverso" in capsys.readouterr().err
    assert lancia(tci.Finto()) == 0


def test_senza_scadenza_non_cambia_niente(tmp_path):
    esito = ci.costruisci(_db(tmp_path), tci.Finto(), TUTTO, lotto=5)
    assert esito.completo and esito.messaggi == 12


# ── ucciso a metà di una transazione ───────────────────────────────────────────

_UCCIDI = """
import os, signal, sqlite3, sys
from pathlib import Path
sys.path[:0] = {percorsi!r}
import costruisci_indice as ci, test_costruisci_indice as tci
vera, scritti = sqlite3.connect, [0]
class C(sqlite3.Connection):
    def executemany(self, q, r):
        x = super().executemany(q, r)
        if "INSERT INTO indice_righe" in q:
            scritti[0] += 1
            if scritti[0] == 3:
                os.kill(os.getpid(), signal.SIGKILL)
        return x
def connect(p, *a, **k):
    c = vera(p, *a, factory=C, **k)
    if "parziale" in str(p):
        c.execute("PRAGMA cache_size=5")      # la transazione arriva al file prima del commit
    return c
ci.sqlite3.connect = connect
ci.costruisci(Path({db!r}), tci.Finto(), ci.Perimetro(tutto=True), lotto=40)
"""


@pytest.fixture()
def ucciso(tmp_path):
    db = tci.nuovo_db(tmp_path / "g.db", [
        (f"u{i}", "c", "2026-05-02", f"{tci.FRASE} numero {i} " + "x" * 900) for i in range(200)])
    qui = Path(__file__).resolve().parent
    codice = _UCCIDI.format(percorsi=[str(qui), str(qui.parent / "tools"), str(qui.parent)], db=str(db))
    r = subprocess.run([sys.executable, "-c", codice], capture_output=True, text=True, timeout=60,
                       env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert r.returncode == -signal.SIGKILL, r.stderr[-500:]
    journal = tmp_path / "g.vec.db.parziale-journal"
    assert journal.stat().st_size > 0, "premessa: la transazione è rimasta a metà"
    c = sqlite3.connect(f"file:{tmp_path / 'g.vec.db.parziale'}?mode=ro", uri=True)
    with pytest.raises(sqlite3.OperationalError):        # premessa: in sola lettura non si apre
        c.execute("SELECT count(*) FROM indice_meta").fetchone()
    c.close()
    return db


def test_un_costruttore_ucciso_a_meta_transazione_si_riprende(tmp_path, ucciso):
    e = tci.Finto()
    esito = ci.costruisci(ucciso, e, TUTTO)
    assert esito.modo == "ripresa" and esito.completo and esito.messaggi == 200
    assert len(e.visti) == 120, "i due lotti già scritti (80) non si rifanno"
    assert ci.controlla(ucciso).in_pari


def test_ricostruisci_dopo_un_processo_ucciso_riparte_da_zero(tmp_path, ucciso):
    esito = ci.costruisci(ucciso, tci.Finto(), TUTTO, ricostruisci=True, lotto=40, fine=SCADUTO)
    assert esito.modo == "ricostruzione" and esito.messaggi == 40


def test_ricostruisci_rifiutato_non_lascia_il_journal_del_parziale_buttato(tmp_path, ucciso):
    """Col file nuovo SQLite il journal vecchio lo butta da sé. Se però la ricostruzione si rifiuta
    prima di crearlo, resterebbe lì da solo, con dentro pagine del lavoro buttato."""
    with pytest.raises(ci.ErroreCostruttore, match="Perimetro vuoto"):
        ci.costruisci(ucciso, tci.Finto(), ci.Perimetro(progetti=("non-c-e",)), ricostruisci=True)
    assert [f.name for f in tmp_path.iterdir()] == ["g.db"]


def test_un_parziale_illeggibile_si_dice_con_la_cura(tmp_path):
    db = _db(tmp_path)
    (tmp_path / "g.vec.db.parziale").write_bytes(b"non sono un database " * 100)
    with pytest.raises(ci.NonRiprendibile, match="--ricostruisci"):
        ci.costruisci(db, tci.Finto(), TUTTO)


# ── dalla rilettura (22/12/2026): due modi in cui un lavoro buono passava per «da rifare» ──

def _lancia(db: Path, finto) -> int:
    return ci.main(["--db", str(db), "--tutto"], fabbrica=lambda _m, _t: finto)


def test_un_parziale_occupato_non_e_un_parziale_rovinato(tmp_path):
    """«database is locked» usciva con 4, e 4 autorizza a cancellarlo."""
    db = _db(tmp_path)
    ci.costruisci(db, tci.Finto(), TUTTO, lotto=5, fine=SCADUTO)
    altro = sqlite3.connect(tmp_path / "g.vec.db.parziale")
    altro.execute("PRAGMA locking_mode=EXCLUSIVE")
    altro.execute("BEGIN EXCLUSIVE")
    assert _lancia(db, tci.Finto()) == 2
    altro.close()
    e = tci.Finto()
    assert _lancia(db, e) == 0 and len(e.visti) == 7, "i 5 già fatti non si rifanno"


def test_un_indice_finito_e_non_pubblicato_si_pubblica(tmp_path, monkeypatch):
    """Ucciso fra l'ultimo conto e la pubblicazione: buttarlo costava tutte le notti già fatte."""
    db = _db(tmp_path)
    vera = os.replace

    def muori(a, b):
        if str(a).endswith(".parziale"):
            raise KeyboardInterrupt
        return vera(a, b)
    monkeypatch.setattr(ci.os, "replace", muori)
    assert _lancia(db, tci.Finto()) == 130 and not (tmp_path / "g.vec.db").exists()
    monkeypatch.setattr(ci.os, "replace", vera)
    e = tci.Finto()
    assert _lancia(db, e) == 0 and e.visti == [], "niente da ricalcolare"
    assert len(_vettori(tmp_path / "g.vec.db")) == 12 and ci.controlla(db).in_pari


def test_un_completo_ripreso_e_rimasto_a_meta_non_si_dice_completo(tmp_path, monkeypatch):
    db = _db(tmp_path)
    monkeypatch.setattr(ci.os, "replace", lambda *_a: None)          # finito, mai pubblicato
    ci.costruisci(db, tci.Finto(), TUTTO)
    c = tci.rw(db)
    c.executemany("INSERT INTO messages(uuid, project, ts, content) VALUES (?,'c','2026-05-03',?)",
                  [(f"n{i}", f"{tci.FRASE} dopo {i}") for i in range(8)])
    c.commit()
    c.close()
    assert not ci.costruisci(db, tci.Finto(), TUTTO, lotto=5, fine=SCADUTO).completo
    c = sqlite3.connect(tmp_path / "g.vec.db.parziale")
    assert ci.leggi_meta(c)["stato"] == "in costruzione"
    c.close()
