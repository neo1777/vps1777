"""Nessuna prova usa il profilo Google di chi la lancia.

Alcune prove lanciano `nlm` davvero (i contratti: `--help`, le firme). Il 23/12/2026 tre prove che
dovevano essere finte chiamavano anche loro il `nlm` vero, con la sessione Google del PC: passavano
finché l'errore era uno che il codice tollera, e il giorno in cui la sessione è scaduta sono
diventate rosse. In CI non si vedeva, perché lì un profilo non c'è. Con una HOME vuota è così
dappertutto: chi chiama `nlm` per sbaglio trova la stessa cosa sul PC e in CI."""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _senza_profilo_google(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home-senza-profilo")))
    for nome in ("NOTEBOOKLM_MCP_CLI_PATH", "NOTEBOOKLM_COOKIES", "NLM_PROFILE", "NLM_AUTH_STORAGE", "XDG_CONFIG_HOME"):
        monkeypatch.delenv(nome, raising=False)


@pytest.fixture(autouse=True)
def _riletture_senza_attese(monkeypatch):
    """Dopo una rinomina o una cancellazione si rilegge fino a tre volte, con qualche secondo in mezzo. Qui senza secondi."""
    from app import core
    monkeypatch.setattr(core, "_PAUSE_RILETTURA", (0.0,) * len(core._PAUSE_RILETTURA))
