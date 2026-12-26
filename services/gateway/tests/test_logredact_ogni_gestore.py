"""I segreti si tolgono da OGNI riga di registro, qualunque gestore la scriva.

`logredact.install` metteva il filtro sui gestori del registro radice presenti all'avvio: uno aggiunto
dopo, o appeso a un registro suo, scriveva il segreto in chiaro (rilettura del 13/12/2026, curato il
26/12). Ora la riga si ripulisce dove nasce, nella fabbrica dei record. Stdlib, offline."""
from __future__ import annotations

import io
import logging
import logging.handlers
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import logredact  # noqa: E402

SEGRETO = "S" * 10 + "egreto-finto-" + "0123456789"
ALTRO = "A" * 10 + "ltro-finto-" + "9876543210"


@pytest.fixture(autouse=True)
def _come_prima(monkeypatch):
    """La fabbrica dei record è una per processo: qui la si rimette com'era."""
    fabbrica, filtri = logging.getLogRecordFactory(), [(h, h.filters[:]) for h in logging.getLogger().handlers]
    monkeypatch.setattr(logredact, "_FABBRICA_DI_PRIMA", None)
    logging.setLogRecordFactory(logging.LogRecord)      # quella che un'altra prova può aver lasciato
    for h, _ in filtri:
        h.filters[:] = []
    yield
    logging.setLogRecordFactory(fabbrica)
    for h, f in filtri:
        h.filters[:] = f


def _registro(nome: str) -> tuple[logging.Logger, io.StringIO]:
    """Un registro col SUO gestore, senza nessun filtro: come lo farebbe una libreria."""
    buf = io.StringIO()
    log = logging.getLogger(nome)
    log.handlers[:] = [logging.StreamHandler(buf)]
    log.propagate, log.level = False, logging.INFO
    return log, buf


def test_un_gestore_nato_dopo_scrive_senza_segreto():
    logredact.install([SEGRETO])
    log, buf = _registro("prova.dopo")
    log.info("GET /%s/archive/mcp", SEGRETO)
    log.info("GET /scarica/x?t=%s", "gettone-di-un-link")
    assert buf.getvalue().splitlines() == ["GET /***/archive/mcp", "GET /scarica/x?t=***"]


def test_un_gestore_nato_dopo_scrive_senza_segreto_anche_la_traccia_e_la_pila():
    logredact.install([SEGRETO])
    log, buf = _registro("prova.traccia.dopo")
    try:
        raise RuntimeError(f"upstream ha rifiutato /{SEGRETO}/archive/mcp")
    except RuntimeError:
        log.exception("errore", stack_info=True)
    assert SEGRETO not in buf.getvalue()
    assert "Traceback (most recent call last)" in buf.getvalue() and "/***/archive/mcp" in buf.getvalue()


def test_richiamata_con_altri_segreti_valgono_gli_ultimi_e_la_fabbrica_resta_una():
    logredact.install([SEGRETO])
    sotto = logredact._FABBRICA_DI_PRIMA
    logredact.install([SEGRETO, ALTRO])
    assert logredact._FABBRICA_DI_PRIMA is sotto
    log, buf = _registro("prova.due")
    log.info("%s %s", SEGRETO, ALTRO)
    assert buf.getvalue() == "*** ***\n"


def test_il_gestore_di_adesso_copre_i_record_che_non_passano_dalla_fabbrica():
    buf = io.StringIO()
    gestore = logging.StreamHandler(buf)
    radice = logging.getLogger()
    radice.addHandler(gestore)
    try:
        logredact.install([SEGRETO])
        gestore.handle(logging.makeLogRecord({"msg": f"da un altro processo: {SEGRETO}"}))
    finally:
        radice.removeHandler(gestore)
    assert buf.getvalue() == "da un altro processo: ***\n"


def test_una_riga_scritta_male_non_solleva_e_non_perde_il_segreto():
    logredact.install([SEGRETO])
    log, buf = _registro("prova.male")
    log.info("due posti %s %s", SEGRETO)          # un argomento in meno
    assert "due posti" in buf.getvalue() and SEGRETO not in buf.getvalue()


def test_gli_argomenti_di_una_riga_pulita_restano():
    """Il filtro degli accessi (`__main__._da_registrare`) decide guardando `args`."""
    logredact.install([SEGRETO])
    r = logging.getLogger("prova.args").makeRecord("x", logging.INFO, "f", 1, "%s %s", ("a", 200), None)
    assert r.args == ("a", 200)


def test_una_riga_si_ripulisce_una_volta_sola(monkeypatch):
    """La fabbrica e il filtro sui gestori sono lo stesso filtro: chi è passato di qui non ripassa di là."""
    buf, volte, vera = io.StringIO(), [], logredact.redigi
    gestore, radice = logging.StreamHandler(buf), logging.getLogger()
    radice.addHandler(gestore)
    try:
        logredact.install([SEGRETO])
        monkeypatch.setattr(logredact, "redigi", lambda t, s: volte.append(1) or vera(t, s))
        radice.warning("GET /%s", SEGRETO)
    finally:
        radice.removeHandler(gestore)
    assert buf.getvalue() == "GET /***\n" and len(volte) == 1


def test_un_record_non_si_porta_dietro_i_segreti_e_si_puo_spedire():
    """Il segno «già ripulito» sta nel record: un gestore che lo serializza spedirebbe anche quello."""
    logredact.install([SEGRETO])
    log = logging.getLogger("prova.spedita")
    r = log.makeRecord("x", logging.INFO, "f", 1, "riga pulita", (), None)
    try:
        raise RuntimeError("con una traccia")
    except RuntimeError:
        con_traccia = log.makeRecord("x", logging.ERROR, "f", 1, "errore", (), sys.exc_info())
    spedisci = logging.handlers.SocketHandler("127.0.0.1", 9).makePickle
    assert SEGRETO.encode() not in spedisci(r) and b"con una traccia" in spedisci(con_traccia)


def test_un_argomento_che_non_si_sa_descrivere_non_solleva_in_chi_scrive():
    class Muto:
        def __repr__(self) -> str:
            raise RuntimeError("no")
    logredact.install([SEGRETO])
    log, buf = _registro("prova.muta")
    log.info("due posti %s %s", Muto())
    assert buf.getvalue() == "(riga di registro che non si può comporre)\n"


def test_un_eccezione_aggiunta_dopo_si_ripulisce_lo_stesso():
    logredact.install([SEGRETO])
    filtro = logredact.RedactSecrets([SEGRETO])
    r = logging.getLogger("prova.dopo.ancora").makeRecord("x", logging.INFO, "f", 1, "riga", (), None)
    filtro.filter(r)
    try:
        raise RuntimeError(SEGRETO)
    except RuntimeError:
        r.exc_info = sys.exc_info()
    filtro.filter(r)
    assert r.exc_text and SEGRETO not in r.exc_text


def _gettone(a: int = 8, b: int = 8, c: int = 8) -> str:
    return "ey" + "J" + "a" * a + "." + "b" * b + "." + "c" * c


@pytest.mark.parametrize("testo, atteso", [
    (_gettone(), "***"),
    (f"/x/{_gettone(40, 60, 43)}?q", "/x/***?q"),
    (f"prefisso{_gettone()} e {_gettone()}", "prefisso*** e ***"),
    (f"{_gettone()}.resto.{_gettone()}", "***.resto.***"),
    (f"uno.{_gettone()}", "uno.***"),
    (_gettone(a=7), _gettone(a=7)),
    (_gettone(b=7), _gettone(b=7)),
    (_gettone(c=7), _gettone(c=7)),
    (_gettone().replace(".", ".."), _gettone().replace(".", "..")),
])
def test_un_gettone_firmato_si_riconosce_dalla_forma(testo, atteso):
    assert logredact.redigi(testo, ()) == atteso
