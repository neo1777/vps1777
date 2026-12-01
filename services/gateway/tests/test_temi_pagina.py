"""/admin/temi: il proprietario vede prima i temi da guardare, e il suo marchio vince sempre
(mappa dei temi, 07/11/2026). Stdlib-only, come test_admin_core."""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import admin_core  # noqa: E402

_MAPPA = {"temi": [{"id": 0, "scambi": 50}, {"id": 1, "scambi": 3, "da_guardare": True},
                   {"id": 2, "scambi": 9}, "rotto", {"id": 3, "scambi": 1, "da_guardare": True}]}


def test_prima_i_da_guardare_poi_i_riservati_poi_i_liberi():
    t = admin_core.temi_da_mostrare(_MAPPA, {"2": "riservato"})
    assert [x["id"] for x in t] == [1, 3, 2, 0]


def test_il_marchio_del_proprietario_vince():
    assert admin_core.stato_del_tema({"id": 1, "da_guardare": True}, {"1": "libero"}) == "libero"
    assert admin_core.stato_del_tema({"id": 0}, {"0": "riservato"}) == "riservato"
    # dal 21/11: un marchio che non si capisce CHIUDE (prima veniva ignorato, e il tema era libero)
    assert admin_core.stato_del_tema({"id": 0}, {"0": "inventato"}) == "riservato"
    assert admin_core.stato_del_tema({"id": 1, "da_guardare": True}, {}) == "da_guardare"


def test_mappa_assente_o_rotta_da_lista_vuota():
    assert admin_core.temi_da_mostrare({}, {}) == []
    assert admin_core.temi_da_mostrare({"temi": "no"}, {}) == []


def test_la_pagina_controlla_chi_e_e_cosa_scrive():
    src = (Path(__file__).resolve().parents[1] / "app" / "admin.py").read_text(encoding="utf-8")
    corpo = src[src.index("async def temi_view"):src.index("async def secrets_view")]
    assert corpo.index("_require_admin(request)") < corpo.index("_scrivi_marchi(marchi)")
    assert 'stato not in ("libero", "riservato")' in corpo and "tema.isdigit()" in corpo
    assert 'audit({"event": "temi_marchio"' in corpo
    # tutto ciò che viene dal file passa da escape: le parole stanno nei messaggi dell'archivio
    assert re.search(r'parole = html\.escape\(', corpo)


# ── il «libero» e gli archivi riservati, nel tempo (0.98.38) ─────────────────────────────
# Un tema liberato quando era solo tecnico può ricevere, a un ricalcolo, gli scambi di un
# archivio riservato aggiunto dopo: il sì del proprietario era su un'altra cosa.

_P = admin_core.LIBERO_VISTI_I_RISERVATI


def test_un_libero_semplice_non_vale_per_un_tema_che_ora_tocca_un_archivio_riservato():
    marchi = {"4": "libero"}
    assert admin_core.stato_del_tema({"id": 4}, marchi) == "libero"                          # ieri
    assert admin_core.stato_del_tema({"id": 4, "riservati": []}, marchi) == "libero"
    assert admin_core.stato_del_tema({"id": 4, "riservati": ["diario"]}, marchi) == "da_guardare"   # stanotte


def test_il_libero_che_ricorda_gli_archivi_visti_vale_finche_sono_quelli():
    marchi = {"4": _P + "diario"}
    assert admin_core.stato_del_tema({"id": 4, "riservati": ["diario"]}, marchi) == "libero"
    assert admin_core.stato_del_tema({"id": 4, "riservati": []}, marchi) == "libero"         # ne tocca di meno: va bene
    assert admin_core.stato_del_tema({"id": 4, "riservati": ["diario", "lettere"]}, marchi) == "da_guardare"
    assert admin_core.stato_del_tema({"id": 4, "riservati": ["lettere"]}, marchi) == "da_guardare"
    due = {"4": _P + "diario,lettere"}
    assert admin_core.stato_del_tema({"id": 4, "riservati": ["lettere", "diario"]}, due) == "libero"


def test_riservato_vince_e_un_marchio_strano_chiude_anche_coi_riservati_dentro():
    tema = {"id": 4, "riservati": ["diario"]}
    assert admin_core.stato_del_tema(tema, {"4": "riservato"}) == "riservato"
    for strano in ("libero+", "libero+riservati", "LIBERO", 1, ["libero"], {"stato": "libero"}):
        assert admin_core.stato_del_tema(tema, {"4": strano}) == "riservato", strano
    # il prefisso senza nomi è un «libero» che non ha visto nessun archivio riservato
    assert admin_core.stato_del_tema(tema, {"4": _P}) == "da_guardare"
    assert admin_core.stato_del_tema({"id": 4}, {"4": _P}) == "libero"


def test_il_marchio_che_la_pagina_scrive_ricorda_gli_archivi_riservati_del_tema():
    assert admin_core.marchio_per({"id": 4}, "libero") == "libero"
    assert admin_core.marchio_per({"id": 4, "riservati": []}, "libero", ["diario"]) == "libero"
    due = {"id": 4, "riservati": ["lettere", "diario"]}
    assert admin_core.marchio_per(due, "libero", ["lettere", "diario"]) == _P + "diario,lettere"
    assert admin_core.marchio_per({"id": 4, "riservati": ["diario"]}, "riservato", ["diario"]) == "riservato"
    # e ciò che scrive, il filtro lo legge come libero finché gli archivi sono quelli
    assert admin_core.stato_del_tema(due, {"4": admin_core.marchio_per(due, "libero", ["diario", "lettere"])}) == "libero"


def test_il_marchio_ricorda_solo_cio_che_era_a_schermo():
    """Fra la pagina aperta e il clic passa un ricalcolo: sul disco il tema ha A e B, a schermo c'era solo A."""
    sul_disco = {"id": 4, "riservati": ["A", "B"]}
    marchio = admin_core.marchio_per(sul_disco, "libero", ["A"])
    assert marchio == _P + "A"
    assert admin_core.stato_del_tema(sul_disco, {"4": marchio}) == "da_guardare"      # B non l'ha visto nessuno
    # il form non può allargare: un nome che sul disco non c'è si scarta
    assert admin_core.marchio_per({"id": 4, "riservati": ["A"]}, "libero", ["A", "B", "Z"]) == _P + "A"
    # una pagina vecchia, senza il campo: un libero semplice, che su un tema coi riservati non apre
    vecchia = admin_core.marchio_per(sul_disco, "libero")
    assert vecchia == "libero" and admin_core.stato_del_tema(sul_disco, {"4": vecchia}) == "da_guardare"


def test_la_pagina_scrive_il_marchio_rileggendo_il_tema_dalla_mappa():
    """Il filo: quali archivi tocca il tema si legge dal disco, non dal form."""
    sorgente = (Path(__file__).resolve().parents[1] / "app" / "admin.py").read_text(encoding="utf-8")
    assert "marchi[tema] = admin_core.marchio_per(del_tema, stato, a_schermo)" in sorgente
    assert 'name="visti"' in sorgente and 'form.get("visti")' in sorgente
    assert "marchi[tema] = stato" not in sorgente
