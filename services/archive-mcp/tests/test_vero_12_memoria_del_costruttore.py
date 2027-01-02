"""Quando si apre il modello, gli elenchi dell'analisi non ci sono più (27/12/2026).

Il lavoro notturno ha 1300 MB, e il modello da solo ne vuole quasi 900. Su un archivio da 283.000 messaggi
l'elenco intero dell'analisi, il registro e quello di ciò che manca portavano il picco al 97% del tetto: su uno grande
il doppio il lavoro sarebbe stato ucciso ogni notte.
"""
from __future__ import annotations

import hashlib
import sys
import tracemalloc
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import costruisci_indice as ci  # noqa: E402
import test_costruisci_indice as tci  # noqa: E402

pytestmark = tci.vec


def test_al_primo_uso_del_modello_l_analisi_e_vuota_e_i_conti_tornano(tmp_path, monkeypatch):
    visti, vera, vero_reg = [], ci.analizza, ci._registro
    analisi, registri = [], []
    monkeypatch.setattr(ci, "analizza", lambda *a: analisi.append(vera(*a)) or analisi[-1])
    monkeypatch.setattr(ci, "_registro", lambda c: registri.append(vero_reg(c)) or registri[-1])

    class Guarda(tci.Finto):
        def __call__(self, testi):
            visti.append((len(analisi[-1].righe), len(registri[-1])))
            return super().__call__(testi)

    db = tci.nuovo_db(tmp_path / "g.db", [(f"u{i}", "c", "2026-05-02", f"{tci.FRASE} numero {i}") for i in range(9)])
    ci.costruisci(db, Guarda(), ci.Perimetro(tutto=True), lotto=4, fine=0.0)
    esito = ci.costruisci(db, Guarda(), ci.Perimetro(tutto=True), lotto=4)          # una ripresa: il registro c'era
    assert visti and all(v == (0, 0) for v in visti)
    assert (esito.indicizzabili, esito.messaggi, esito.registro_prima, esito.note) == (9, 9, 4, [])


def _con_un_registro_in_mezzo(tmp_path, nome, righe=9):
    """Un archivio dove il messaggio 4 è un file intero: fuori dal latino, quindi quattro byte a carattere in memoria."""
    enorme = ("riga di registro 🔧 numero " * 40_000)[:1_000_000]
    return tci.nuovo_db(tmp_path / f"{nome}.db", [
        (f"u{i}", "c", "2026-05-02", enorme if i == 4 else f"{tci.FRASE} numero {i}") for i in range(righe)])


def _indice(tmp_path, nome):
    c = tci.apri_indice(tmp_path / f"{nome}.vec.db")
    righe = c.execute("SELECT msg_rowid, uuid, impronta, primo_chunk, n_chunk FROM indice_righe ORDER BY msg_rowid").fetchall()
    vettori = c.execute(f"SELECT rowid, embedding, msg_rowid FROM {ci.semantica.TABELLA} ORDER BY rowid").fetchall()
    c.close()
    return righe, vettori


def test_un_testo_enorme_non_si_rilegge_dopo_l_analisi(tmp_path, monkeypatch):
    """Un messaggio da 115 milioni di caratteri, riletto col modello già aperto, faceva uccidere il lavoro ogni notte allo
    stesso punto. Si misura la memoria di tutto ciò che viene dopo l'analisi; l'indice dev'essere quello di sempre."""
    picchi, vera = [], ci._riempi

    def misurata(*a, **k):
        tracemalloc.start()
        try:
            return vera(*a, **k)
        finally:
            picchi.append(tracemalloc.get_traced_memory()[1])
            tracemalloc.stop()

    monkeypatch.setattr(ci, "_riempi", misurata)
    ci.costruisci(_con_un_registro_in_mezzo(tmp_path, "a"), tci.Finto(), ci.Perimetro(tutto=True), lotto=4)
    monkeypatch.setattr(ci, "TESTO_GRANDE", 10**9)                     # com'era: si rilegge tutto
    ci.costruisci(_con_un_registro_in_mezzo(tmp_path, "b"), tci.Finto(), ci.Perimetro(tutto=True), lotto=4, riuso=False)
    assert picchi[0] < 2_000_000 < 4_000_000 <= picchi[1], picchi
    assert _indice(tmp_path, "a") == _indice(tmp_path, "b") and len(_indice(tmp_path, "a")[0]) == 9


def test_un_testo_enorme_si_riusa_senza_rileggerlo(tmp_path, monkeypatch):
    """Anche la prova del donatore ricalcola qualche testo, a caso: se tocca a quello enorme, usa i pezzi dell'analisi."""
    ci.costruisci(_con_un_registro_in_mezzo(tmp_path, "a"), tci.Finto(), ci.Perimetro(tutto=True))
    monkeypatch.setattr(ci, "_campione", list)                          # tutti, non alcuni a caso
    letti, vera = [], ci.testi_per_rowid
    monkeypatch.setattr(ci, "testi_per_rowid", lambda src, r: letti.extend(r) or vera(src, r))
    esito = ci.costruisci(_con_un_registro_in_mezzo(tmp_path, "b"), tci.Finto(), ci.Perimetro(tutto=True))
    assert esito.vettori_riusati == esito.vettori == len(_indice(tmp_path, "b")[1]) and 5 not in letti
    assert _indice(tmp_path, "a")[1] and {v for _, v, _ in _indice(tmp_path, "a")[1]} == {v for _, v, _ in _indice(tmp_path, "b")[1]}


def test_l_impronta_a_tratti_e_quella_di_prima():
    tratto = 1 << 20
    for testo in ("", "è", "a" * tratto, "a" * (tratto - 1) + "🔧\ud800è" + "b" * tratto, "🔧" * (tratto + 3)):
        assert ci.impronta_testo(testo) == hashlib.sha256(testo.encode("utf-8", "surrogatepass")).hexdigest()[:32]
