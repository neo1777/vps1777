"""Il filtro dei registri toglie i segreti anche dalla TRACCIA di un'eccezione.

Il filtro riscriveva solo il messaggio (`record.getMessage()`). La traccia di un'eccezione
la scrive dopo il formattatore, da `record.exc_info`: il testo dell'eccezione usciva com'era.
Un'eccezione non gestita il cui messaggio porta l'indirizzo della richiesta (col segreto del
gateway nel percorso, o un gettone in `?t=`) lo lasciava in chiaro nei registri del
contenitore (trovato il 13/12/2026 cercando nel gateway le scritture di testo di chi chiama;
il bot lo faceva già, in `registro.py`). Stdlib, offline."""
from __future__ import annotations

import io
import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import logredact  # noqa: E402

SEGRETO = "S" * 10 + "egreto-finto-" + "0123456789"


@pytest.fixture
def registro():
    """Un registro a parte con un gestore e il filtro, come li mette `install` sul root."""
    buf = io.StringIO()
    gestore = logging.StreamHandler(buf)
    gestore.setFormatter(logging.Formatter("%(levelname)s [%(name)s] %(message)s"))
    gestore.addFilter(logredact.RedactSecrets([SEGRETO]))
    log = logging.getLogger("prova.traccia")
    log.handlers[:] = [gestore]
    log.propagate = False
    log.setLevel(logging.INFO)
    yield log, buf
    log.handlers[:] = []


def _solleva(testo: str) -> None:
    raise RuntimeError(testo)


def test_il_segreto_nel_testo_di_un_eccezione_non_esce_nella_traccia(registro):
    log, buf = registro
    try:
        _solleva(f"upstream ha rifiutato /{SEGRETO}/archive/mcp")
    except RuntimeError:
        log.exception("Exception in ASGI application")
    uscita = buf.getvalue()
    assert SEGRETO not in uscita
    assert "/***/archive/mcp" in uscita
    # la traccia resta: si toglie il segreto, non l'informazione
    assert "Traceback (most recent call last)" in uscita and "RuntimeError" in uscita
    assert "_solleva" in uscita


def test_le_forme_note_si_tolgono_anche_dalla_traccia(registro):
    log, buf = registro
    jwt = "eyJ" + "a" * 12 + "." + "b" * 12 + "." + "c" * 12
    try:
        _solleva(f"GET /scarica/x.mp3?t=gettone-finto-123 e /carica/gettone-finto-456 con {jwt}")
    except RuntimeError:
        log.error("richiesta fallita", exc_info=True)
    uscita = buf.getvalue()
    assert "gettone-finto-123" not in uscita and "gettone-finto-456" not in uscita
    assert jwt not in uscita


def test_il_segreto_in_un_eccezione_concatenata_non_esce(registro):
    log, buf = registro
    try:
        try:
            _solleva(f"prima causa: {SEGRETO}")
        except RuntimeError as exc:
            raise ValueError("seconda") from exc
    except ValueError:
        log.exception("a catena")
    assert SEGRETO not in buf.getvalue()
    assert "prima causa: ***" in buf.getvalue()


def test_il_segreto_non_esce_dalla_pila_chiesta_con_stack_info(registro):
    log, buf = registro
    record = log.makeRecord(log.name, logging.WARNING, __file__, 1, "con la pila", (), None,
                            sinfo=f"Stack (most recent call last):\n  valore = '{SEGRETO}'")
    log.handle(record)
    assert SEGRETO not in buf.getvalue()
    assert "Stack (most recent call last)" in buf.getvalue()


def test_un_secondo_gestore_senza_filtro_non_riceve_la_traccia_gia_formattata_in_chiaro(registro):
    # il testo ripulito resta scritto nel record (`exc_text`): un formattatore che viene dopo
    # usa quello, non riformatta dall'eccezione
    log, buf = registro
    altro = io.StringIO()
    secondo = logging.StreamHandler(altro)
    log.addHandler(secondo)
    try:
        _solleva(f"/{SEGRETO}/x")
    except RuntimeError:
        log.exception("due gestori")
    assert SEGRETO not in buf.getvalue()
    assert SEGRETO not in altro.getvalue()


def test_una_riga_senza_eccezione_resta_com_era(registro):
    log, buf = registro
    log.warning("niente da togliere: %s", "testo")
    assert buf.getvalue() == "WARNING [prova.traccia] niente da togliere: testo\n"


def test_una_traccia_che_non_si_riesce_a_formattare_non_esce_in_chiaro(registro, monkeypatch):
    log, buf = registro

    def rotto(self, ei):
        raise RuntimeError("formattatore rotto")
    try:
        _solleva(f"/{SEGRETO}/x")
    except RuntimeError:
        ei = sys.exc_info()
    monkeypatch.setattr(logging.Formatter, "formatException", rotto)
    record = log.makeRecord(log.name, logging.ERROR, __file__, 1, "rotta", (), ei)
    log.handle(record)
    uscita = buf.getvalue()
    assert SEGRETO not in uscita
    assert "rotta" in uscita and "non formattabile" in uscita   # la riga esce, e dice che manca
    # e l'eccezione non resta nel record: un formattatore che la legge da sé (JSON, per
    # esempio) non la può più scrivere
    assert record.exc_info is None
