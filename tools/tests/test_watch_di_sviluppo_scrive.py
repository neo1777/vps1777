"""Compose Watch, nel file di sviluppo, deve poter scrivere dove sincronizza.

Rilievo A4 della rilettura dei documenti del 28/11/2026, provato dal vivo il 21/12: i servizi
del file base hanno `read_only: true`, e la sincronia di Compose Watch copia i file DENTRO il
contenitore. Con il filesystem in sola lettura la copia è rifiutata («container rootfs is marked
read-only») e il comando di sviluppo di README e CONTRIBUTING non ricarica niente. Ogni servizio
che `compose.dev.yaml` sincronizza deve quindi spegnere `read_only` in quell'overlay, e solo lì.
"""
from __future__ import annotations

from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")
ROOT = Path(__file__).resolve().parents[2]


def _servizi(nome: str) -> dict:
    return (yaml.safe_load((ROOT / nome).read_text(encoding="utf-8")) or {}).get("services") or {}


def test_chi_sincronizza_puo_scrivere() -> None:
    dev = _servizi("compose.dev.yaml")
    con_sync = [s for s, v in dev.items()
                if any(str(w.get("action", "")).startswith("sync")
                       for w in ((v.get("develop") or {}).get("watch") or []))]
    assert len(con_sync) >= 4, "non trovo i servizi sincronizzati: un controllo su zero è un verde finto"
    for s in con_sync:
        assert dev[s].get("read_only") is False, \
            f"{s}: Compose Watch sincronizza in un filesystem in sola lettura (manca read_only: false)"


def test_la_produzione_resta_in_sola_lettura() -> None:
    base = _servizi("compose.yaml")
    for s in ("gateway", "archive-mcp", "nb1777-mcp", "nb1777-bot"):
        assert base[s].get("read_only") is True, f"{s}: il file base deve restare read_only"
