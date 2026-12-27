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


def _cresce_piano(f, pezzo: str) -> None:
    """Quattro volte il testo costa meno di nove volte il tempo, in almeno una di tre misure: un quadrato ne chiede
    sedici ogni volta, mentre una macchina carica ne sbaglia una."""
    misure = []
    for _ in range(3):
        piccolo, grande = (_tempo(f, pezzo * k) for k in (1, 4))
        if grande < max(0.02, 9 * piccolo):
            return
        misure.append(f"{piccolo:.4f} s → {grande:.4f} s")
    pytest.fail(" · ".join(misure))


@pytest.mark.parametrize("pezzo", ["eyJ", "eyJaaaaaaaa.", "?t=", "?t=a", "&t=&", "/carica/", "eyJ.", "-_", "%25"])
def test_la_ripulitura_dei_registri_cresce_con_la_riga(pezzo):
    def f(x: str) -> str:
        return logredact.redigi(x, ("S" * 40,))
    _cresce_piano(f, pezzo * (N // len(pezzo)))


@pytest.mark.parametrize("pezzo", ["25", "%2e", "./", "%252e/", "a%25/"])
def test_il_controllo_dei_percorsi_cresce_col_percorso(pezzo):
    _cresce_piano(lambda x: proxy._segmenti_a_punti("%" + x), pezzo * (N // len(pezzo)))


@pytest.mark.parametrize("percorso", ["internal/nlm/profile", "%69nternal/x", "%2569nternal/x", "in%74ernal", "%2finternal/x",
                                      "/internal/x", "a/%2e%2e/internal", "internal%2fx", "%5cinternal/x"])
def test_internal_non_si_attraversa_comunque_sia_scritto(percorso):
    """Il confronto era sul testo com'arriva; chi sta di là toglie la codifica prima di scegliere la rotta."""
    assert proxy._non_si_attraversa(percorso)


@pytest.mark.parametrize("percorso", ["mcp", "", "mcp/", "internals/x", "a/internal/x", "file%20con%20spazi"])
def test_un_percorso_normale_passa(percorso):
    assert not proxy._non_si_attraversa(percorso)
