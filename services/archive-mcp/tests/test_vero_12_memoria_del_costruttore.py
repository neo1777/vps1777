"""Quando si apre il modello, gli elenchi dell'analisi non ci sono più (27/12/2026).

Il lavoro notturno ha 1300 MB, e il modello da solo ne vuole quasi 900. Su un archivio da 283.000 messaggi
l'elenco intero dell'analisi, il registro e quello di ciò che manca portavano il picco al 97% del tetto: su uno grande
il doppio il lavoro sarebbe stato ucciso ogni notte.
"""
from __future__ import annotations

import sys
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
