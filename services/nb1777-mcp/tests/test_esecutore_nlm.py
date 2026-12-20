"""Le chiamate a NotebookLM hanno i loro thread: con Google lento il resto di nb1777 risponde (20/12/2026).

Le 46 chiamate a `nlm` di `_aio` usavano l'esecutore di difetto di asyncio, lo stesso degli strumenti
che non parlano con Google (canonico, elenco degli artefatti, stato del profilo per il gateway e il
bot). Sulla VPS, 2 vCPU, quell'esecutore ha 6 thread: sei chiamate lente a NotebookLM lo riempivano, e
tutto il resto aspettava. Solo i lavori lunghi passavano da un semaforo (lavori.POSTI).
"""
from __future__ import annotations

import asyncio
import time
from concurrent.futures import ThreadPoolExecutor

from app import lavori, server


def test_con_notebooklm_lento_le_chiamate_locali_rispondono(monkeypatch):
    monkeypatch.setattr(server, "_check_auth_or_raise", lambda: None)

    def notebook_list():                 # un nlm che parla con un Google lento
        time.sleep(0.5)
        return []

    def canonico_locale():               # uno strumento che non chiama nlm
        return "canonico"

    async def scena() -> float:
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(6))   # come sulla VPS
        lente = [asyncio.ensure_future(server._aio(notebook_list)) for _ in range(12)]
        await asyncio.sleep(0.05)
        t0 = time.monotonic()
        assert await asyncio.to_thread(canonico_locale) == "canonico"
        attesa = time.monotonic() - t0
        await asyncio.gather(*lente)
        return attesa
    attesa = asyncio.run(scena())
    assert attesa < 0.2, f"la chiamata locale ha aspettato {attesa:.2f} s dietro a NotebookLM"


def test_i_lavori_lunghi_e_le_domande_usano_i_thread_di_nlm():
    import inspect
    assert "in_nlm(" in inspect.getsource(lavori.avvia)
    sorgente = inspect.getsource(server)
    assert "asyncio.to_thread(\n                core.notebook_query" not in sorgente
    assert "lavori.in_nlm(\n                core.notebook_query" in sorgente
