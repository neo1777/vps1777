"""Il lavoro su un testo scelto da un anonimo cresce con la sua lunghezza, non col quadrato (H120, 26/12/2026).

Il percorso di ogni richiesta finisce nella riga d'accesso, che si ripulisce dai segreti, e passa dal proxy prima
che si guardi il segreto. Due funzioni ricominciavano da capo a ogni pezzo: 64.000 byte in UNA richiesta senza
credenziali fermavano il gateway per tre secondi. Qui si confronta il tempo a N e a 4N: lineare fa circa quattro
volte, quadratico sedici. Si guarda il rapporto e non i secondi, che dipendono dalla macchina."""
from __future__ import annotations

import time

import pytest

from app import logredact, proxy

N = 16_000


def _tempo(f, testo: str) -> float:
    def una() -> float:
        t = time.perf_counter()
        f(testo)
        return time.perf_counter() - t
    return min(una() for _ in range(3))


@pytest.mark.parametrize("pezzo", ["eyJ", "eyJaaaaaaaa.", "?t=", "?t=a", "&t=&", "/carica/", "eyJ.", "-_", "%25"])
def test_la_ripulitura_dei_registri_cresce_con_la_riga(pezzo):
    def f(x: str) -> str:
        return logredact.redigi(x, ("S" * 40,))
    piccolo, grande = (_tempo(f, pezzo * (k * N // len(pezzo))) for k in (1, 4))
    assert grande < max(0.02, 9 * piccolo), f"{piccolo:.4f} s → {grande:.4f} s"


@pytest.mark.parametrize("pezzo", ["25", "%2e", "./", "%252e/", "a%25/"])
def test_il_controllo_dei_percorsi_cresce_col_percorso(pezzo):
    piccolo, grande = (_tempo(proxy._segmenti_a_punti, "%" + pezzo * (k * N // len(pezzo))) for k in (1, 4))
    assert grande < max(0.02, 9 * piccolo), f"{piccolo:.4f} s → {grande:.4f} s"
