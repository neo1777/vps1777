"""G-66560d (segreto che esce), seconda campagna alla cieca, 26/12/2026.

Uno snippet mette «» attorno alla parola cercata, anche in mezzo a un segreto. Ogni forma che la redazione conosce si
riconosce lo stesso, ovunque cadano i segni: la prova li sposta su ogni posizione, per tutte le forme."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import redazione  # noqa: E402

_VAL = "Ab3" * 10
FORME = {
    "connettore": (f"https://vps.example.invalid/{_VAL}/archive/mcp", _VAL),
    "github": ("prima ghp_" + _VAL + "abcdef dopo", _VAL),
    "assegnazione": ("GATEWAY_SECRET=" + _VAL, _VAL),
    "tunnel": ("https://gatto-abc.trycloudflare.com/" + _VAL, _VAL),
    "email": ("scrivi a mario.rossi@example.invalid ora", "mario.rossi@example"),
    "telefono": ("chiama +39 " + "333 " + "1234567 ora", "333 " + "1234567"),      # a pezzi: è finto, ma ha la forma di uno vero
}


@pytest.mark.parametrize("forma", FORME)
def test_gli_evidenziatori_non_fanno_uscire_niente(forma):
    testo, segreto = FORME[forma]
    da = testo.index(segreto)
    assert segreto not in redazione.maschera_testo(testo)
    for i in range(da, da + len(segreto)):
        for lungo in (1, 4, len(segreto)):
            j = min(i + lungo, len(testo))
            fuori = redazione.maschera_testo(testo[:i] + "«" + testo[i:j] + "»" + testo[j:])
            assert segreto not in fuori.replace("«", "").replace("»", ""), (i, j, fuori)
