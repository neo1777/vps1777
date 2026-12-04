"""Un DB bloccato non è un DB senza la tabella (03/12/2026).

Sette letture di `fts.py` perdonavano OGNI `sqlite3.OperationalError` come «questo DB è nato
prima di questa tabella (o colonna)»: anche un DB bloccato da chi scrive, o un errore di disco.
La risposta diceva allora «questo DB non ha la tabella `sightings`» di un DB che l'aveva, o dava
un thread di un messaggio solo, senza dire di non aver potuto leggere. È la forma di H106
(`meta_value_conn`), un piano più in là. Ora perdonano solo il nome che manca davvero
(`fts._manca`); il resto risale, e chi chiama salta il DB e lo dichiara.

Ogni lettura ha tre prove: il DB a cui il pezzo manca DAVVERO dà ancora il valore di ripiego
(SQLite vero, nessun sostituto); una connessione vera che risponde con un guasto alla sola
query in esame solleva; e, dove la funzione è una query sola, un lucchetto esclusivo vero
tenuto da un'altra connessione solleva.
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

_QUI = Path(__file__).resolve()
sys.path.insert(0, str(_QUI.parents[1] / "app"))
sys.path.insert(0, str(_QUI.parent))
import fts  # noqa: E402
import test_sessioni as ts  # noqa: E402  (il bundle sintetico e l'indexer vero)

GUASTI = ["database is locked", "disk I/O error", "unable to open database file",
          "no such table: altra", "no such column: m.altra"]


class _Guasta:
    """Una connessione vera che risponde `errore` alle sole query che contengono `segno`."""

    def __init__(self, vera, segno, errore):
        self._vera, self._segno, self._errore = vera, segno, errore

    def execute(self, sql, *a):
        if self._segno in sql:
            raise sqlite3.OperationalError(self._errore)
        return self._vera.execute(sql, *a)

    def __getattr__(self, nome):
        return getattr(self._vera, nome)


@pytest.mark.parametrize("testo, nomi, atteso", [
    ("no such table: sightings", ("sightings",), True),
    ("no such column: m.parent_uuid", ("parent_uuid",), True),
    ("no such column: voice", ("voice",), True),
    ("No such table: Sightings", ("sightings",), True),
    ("no such table: main.sightings", ("sightings",), True),
    ("no such table: sessioni", ("sightings",), False),
    ("no such column: m.altra", ("parent_uuid",), False),
    ("database is locked", ("sightings",), False),
    ("database table is locked: sightings", ("sightings",), False),
    ("disk I/O error", ("sightings",), False),
    ("interrupted", ("sightings",), False),
    ("", ("sightings",), False),
])
def test_manca_perdona_solo_il_nome_che_manca(testo, nomi, atteso):
    assert fts._manca(sqlite3.OperationalError(testo), *nomi) is atteso


# nome, chiamata, valore di ripiego quando il pezzo manca davvero, segno della query
LETTURE = [
    ("thread", lambda c: fts._thread_ids(c, "u1"), {"u1"}, "parent_uuid"),
    ("fonte", lambda c: fts._fonte_sessione(c, "u1"), "", "sightings"),
    ("voci", fts.distribuzione_voce_conn, {}, "voice"),
    ("ultimo_ts", lambda c: fts.ultimo_ts_sessione_conn(c, ts.A), "", "sessioni"),
    ("avvistamenti", lambda c: fts.avvistamenti_sessione_conn(c, ts.A), -1, "sightings"),
    ("scheda", lambda c: fts._scheda_da_avvistamenti(c, "recupero/sessioni/x.md"), None, "sightings"),
]
_ID = [x[0] for x in LETTURE]


@pytest.fixture
def v1(tmp_path):
    """Un DB di prima di tutto: `messages` con le quattro colonne storiche e nient'altro."""
    conn = sqlite3.connect(tmp_path / "v1.db", isolation_level=None)
    conn.execute("CREATE TABLE messages(uuid TEXT, sender TEXT, ts TEXT, content TEXT)")
    conn.execute("INSERT INTO messages VALUES ('u1', 'human', '2026-01-01', 'ciao')")
    return conn


@pytest.mark.parametrize("nome, chiama, ripiego, segno", LETTURE, ids=_ID)
def test_il_pezzo_che_manca_davvero_da_ancora_il_ripiego(v1, nome, chiama, ripiego, segno):
    assert chiama(v1) == ripiego


@pytest.mark.parametrize("errore", GUASTI)
@pytest.mark.parametrize("nome, chiama, ripiego, segno", LETTURE, ids=_ID)
def test_un_guasto_non_diventa_il_ripiego(tmp_path, nome, chiama, ripiego, segno, errore):
    conn = sqlite3.connect(ts._bundle(tmp_path / "a.db"))
    with pytest.raises(sqlite3.OperationalError, match=errore.split(":")[0]):
        chiama(_Guasta(conn, segno, errore))


@pytest.mark.parametrize("nome, chiama, ripiego, segno", LETTURE, ids=_ID)
def test_un_lucchetto_vero_solleva_e_tolto_il_lucchetto_si_legge(tmp_path, nome, chiama, ripiego, segno):
    percorso = ts._bundle(tmp_path / "a.db")
    a = sqlite3.connect(percorso, isolation_level=None)
    a.execute("PRAGMA journal_mode=DELETE")
    b = sqlite3.connect(percorso, timeout=0)
    a.execute("BEGIN EXCLUSIVE")
    try:
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            chiama(b)
    finally:
        a.execute("ROLLBACK")
    chiama(b)       # senza lucchetto la stessa connessione legge


def test_sessione_conn_senza_sightings_lo_dice_ancora(tmp_path):
    conn = sqlite3.connect(ts._bundle(tmp_path / "a.db"), isolation_level=None)
    conn.execute("DROP TABLE sightings")
    out = fts.sessione_conn(conn, ts.A)
    assert out["conversazione"]["messaggi"] is None
    assert any("non ha la tabella `sightings`" in n for n in out["note"])


@pytest.mark.parametrize("errore", GUASTI)
def test_sessione_conn_non_dice_che_la_tabella_manca_quando_e_un_guasto(tmp_path, errore):
    conn = sqlite3.connect(ts._bundle(tmp_path / "a.db"))
    with pytest.raises(sqlite3.OperationalError):
        fts.sessione_conn(_Guasta(conn, "sightings", errore), ts.A)


def test_sessione_conn_col_guasto_sul_solo_conteggio(tmp_path):
    """Il guasto arriva DOPO la scheda: è il ramo che scriveva la nota falsa."""
    conn = sqlite3.connect(ts._bundle(tmp_path / "a.db"))
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        fts.sessione_conn(_Guasta(conn, "GROUP BY m.sender", "database is locked"), ts.A)


# ── che cosa legge chi ha chiamato lo strumento (rilievo di Sagoma, 03/12/2026) ──

@pytest.fixture()
def multi(tmp_path, monkeypatch):
    ts._bundle(tmp_path / "nuovo.db")
    for z in tmp_path.glob("*.zip"):
        z.unlink()
    return ts._modulo_db(tmp_path, monkeypatch), tmp_path


def _lucchetto(percorso):
    a = sqlite3.connect(percorso, isolation_level=None)
    a.execute("PRAGMA journal_mode=DELETE")
    a.execute("BEGIN EXCLUSIVE")
    return a


@pytest.mark.parametrize("strumento", ["get_session", "get_stirpe"])
def test_la_sessione_di_un_archivio_bloccato_non_e_una_sessione_che_non_c_e(multi, strumento):
    """Lucchetto vero sull'unico archivio che conosce la sessione. Chi chiama deve leggere che
    l'archivio non si è potuto leggere, col suo nome: non «sessione non trovata», e non
    l'errore nudo di SQLite."""
    modulo, cartella = multi
    assert getattr(modulo, strumento)(ts.B)["db"] == "nuovo"
    a = _lucchetto(cartella / "nuovo.db")
    try:
        with pytest.raises(Exception) as exc:
            getattr(modulo, strumento)(ts.B)
    finally:
        a.execute("ROLLBACK")
    msg = str(exc.value)
    assert "archivi non letti" in msg and "nuovo (non letto: database is locked)" in msg, msg
    assert "non è un «non c'è»" in msg
    assert getattr(modulo, strumento)(ts.B)["db"] == "nuovo"     # tolto il lucchetto, si legge


@pytest.mark.parametrize("strumento", ["get_session", "get_stirpe"])
def test_il_guasto_dopo_la_scelta_dell_archivio_arriva_come_una_frase(multi, monkeypatch, strumento):
    """Il lucchetto arriva DOPO che l'archivio è stato scelto (fra `_risolvi_sessione` e la
    lettura): la connessione vera risponde «locked» alle sole query sugli avvistamenti."""
    modulo, _ = multi
    vero = modulo._open
    scelta = {"n": 0}

    def apri(name):
        scelta["n"] += 1
        conn = vero(name)
        return conn if scelta["n"] == 1 else _Guasta(conn, "sightings", "database is locked")
    monkeypatch.setattr(modulo, "_open", apri)
    with pytest.raises(modulo.ArchivioNonLetto) as exc:
        getattr(modulo, strumento)(ts.B)
    msg = str(exc.value)
    assert "«nuovo»" in msg and "database is locked" in msg and "Riprova" in msg, msg


def test_una_sessione_che_non_c_e_davvero_resta_un_non_trovata_senza_code(multi):
    modulo, _ = multi
    with pytest.raises(modulo.SessioneNonRisolta) as exc:
        modulo.get_session("ffffffff-0000-4000-8000-000000000000")
    assert "non letti" not in str(exc.value)


@pytest.mark.parametrize("strumento", ["get_context", "get_conversation"])
def test_un_messaggio_cercato_in_un_archivio_bloccato_arriva_come_una_frase(multi, strumento):
    """Lucchetto vero: chi cerca UN uuid e non lo trova legge quale archivio non si è potuto
    leggere, non «database is locked» senza un nome e non un «non c'è»."""
    modulo, cartella = multi
    conn = sqlite3.connect(cartella / "nuovo.db")
    uuid = conn.execute("SELECT uuid FROM messages WHERE content <> '' LIMIT 1").fetchone()[0]
    conn.close()
    assert getattr(modulo, strumento)(uuid)
    a = _lucchetto(cartella / "nuovo.db")
    try:
        with pytest.raises(modulo.ArchivioNonLetto) as exc:
            getattr(modulo, strumento)(uuid)
    finally:
        a.execute("ROLLBACK")
    msg = str(exc.value)
    assert "«nuovo»" in msg and "locked" in msg and "Riprova" in msg, msg
    assert getattr(modulo, strumento)(uuid)


# ── le decorazioni delle righe: chi parla, le azioni, la finestra (04/12/2026) ──

def _righe_di(conn, n=3):
    return [{"uuid": u, "content": c} for u, c in conn.execute(
        "SELECT uuid, content FROM messages LIMIT ?", (n,))]


@pytest.mark.parametrize("decora, segno", [("_chi_parla", "speaker"), ("_con_azioni", "tools")])
def test_su_un_db_senza_le_colonne_la_decorazione_tace_come_prima(multi, v1, decora, segno):
    modulo, _ = multi
    righe = [{"uuid": "u1", "content": ""}]
    getattr(modulo, decora)(v1, righe)
    assert righe == [{"uuid": "u1", "content": ""}]


@pytest.mark.parametrize("errore", GUASTI)
@pytest.mark.parametrize("decora, segno", [("_chi_parla", "speaker"), ("_con_azioni", "tools")])
def test_un_guasto_sulla_decorazione_non_passa_per_colonna_che_manca(multi, decora, segno, errore):
    modulo, cartella = multi
    conn = sqlite3.connect(cartella / "nuovo.db")
    righe = [{"uuid": r["uuid"], "content": ""} for r in _righe_di(conn)]
    with pytest.raises(sqlite3.OperationalError):
        getattr(modulo, decora)(_Guasta(conn, segno, errore), righe)


def test_la_ricerca_dichiara_il_db_che_si_blocca_mentre_dice_chi_parla(multi, monkeypatch):
    """`search`: il DB che si blocca sulla lettura di speaker e voice va fra i saltati di questa
    chiamata. Prima le sue righe arrivavano senza `speaker`, e niente lo diceva."""
    modulo, _ = multi
    assert modulo.search("domanda"), "il banco deve trovare almeno una riga"
    vero = modulo._open
    monkeypatch.setattr(modulo, "_open", lambda name: _Guasta(vero(name), "SELECT uuid, speaker", "database is locked"))
    modulo._maybe_reload()
    assert modulo.search("domanda") == []
    assert "nuovo" in (getattr(modulo._LOCALE, "sporchi", None) or {})


def test_nella_ricerca_per_senso_la_riga_resta_e_la_risposta_dice_che_cosa_non_ha_letto(multi):
    """`_ibrida_decora` lavora su righe GIÀ scelte: non le butta, dichiara la decorazione mancata."""
    from types import SimpleNamespace
    modulo, cartella = multi
    conn = sqlite3.connect(cartella / "nuovo.db")
    righe = [{"db": "nuovo", **r} for r in _righe_di(conn)]
    sano = SimpleNamespace(connessioni={"nuovo": conn}, termini=[], pezzo_di={}, saltati=[])
    modulo._ibrida_decora(sano, SimpleNamespace(righe=righe), 0)
    assert sano.saltati == [] and any("speaker" in r for r in righe)

    righe = [{"db": "nuovo", **r} for r in _righe_di(conn)]
    rotto = SimpleNamespace(connessioni={"nuovo": _Guasta(conn, "SELECT uuid, speaker", "database is locked")},
                            termini=[], pezzo_di={}, saltati=[])
    modulo._ibrida_decora(rotto, SimpleNamespace(righe=righe), 0)
    assert len(righe) == 3 and not any("speaker" in r for r in righe)
    (nota,) = rotto.saltati
    assert nota["db"] == "nuovo" and nota["ramo"] == "decorazione" and "chi parla" in nota["motivo"]


def test_la_finestra_di_testo_non_letta_dice_in_quale_db(multi):
    """La nota porta il NOME del DB (pensiero di chi ha riletto: «qualcosa manca» senza dire dove
    serve a poco), e la decorazione lavora un DB alla volta: chi parla si legge lo stesso."""
    from types import SimpleNamespace
    modulo, cartella = multi
    conn = sqlite3.connect(cartella / "nuovo.db")
    righe = [{"db": "nuovo", **r} for r in _righe_di(conn)]
    scelta = modulo._Scelta(limit=3, righe=righe, scelti=[("nuovo", r["uuid"]) for r in righe])
    r = SimpleNamespace(connessioni={"nuovo": _Guasta(conn, "SELECT uuid, content, tools", "database is locked")},
                        termini=["domanda"], pezzo_di={}, saltati=[])
    modulo._ibrida_decora(r, scelta, 40)
    assert [(x["db"], x["ramo"]) for x in r.saltati] == [("nuovo", "decorazione")]
    assert "finestra di testo" in r.saltati[0]["motivo"]
    assert len(righe) == 3 and any("speaker" in x for x in righe)

    sano = SimpleNamespace(connessioni={"nuovo": conn}, termini=["domanda"], pezzo_di={}, saltati=[])
    modulo._ibrida_decora(sano, scelta, 40)
    assert sano.saltati == [] and any(x.get("snippet") for x in righe)
