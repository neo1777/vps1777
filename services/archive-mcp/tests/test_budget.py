"""P3 (11/10/2026): le ricerche su più DB hanno un budget di tempo, e un parziale si dice.

Il proxy del gateway chiude la lettura a 60 s («MCP server connection lost»). Dall'audit del
10-11/10: `count` ha impiegato 41 s, due volte, a cache fredda (la stessa chiamata a cache
calda: 0,7 s su 25 DB). Con un DB lento in più la risposta non arrivava, e il client vedeva
un errore invece di un numero. Ora `count`, `check_term` e `search_ibrida` si fermano a
BUDGET_S secondi; un `progress_handler` di SQLite interrompe anche una sola query lunga; i DB
non guardati vanno in `saltati` con `ramo: "budget"`, e un totale incompleto porta
`parziale: true`. `search` non ha budget: misurata al massimo a 3,6 s, e la sua lista non ha
dove dirlo.

Stdlib. Il tempo è finto dove serve (`db._adesso`), vero nel test del progress handler.
"""
from __future__ import annotations

import re
import sqlite3
import sys
import time
import types
from pathlib import Path

import pytest

_SERVIZIO = Path(__file__).resolve().parents[1]

_SCHEMA = """
CREATE TABLE messages(uuid TEXT PRIMARY KEY, project, ts, content);
CREATE VIRTUAL TABLE messages_fts USING fts5(
    uuid, project, ts, content, content='messages', content_rowid='rowid');
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
"""
_DB = {"a": "primario", "b": "primario", "c": "fotografia", "d": "riscontro"}


def _crea(percorso: Path, ruolo: str) -> None:
    c = sqlite3.connect(percorso)
    c.executescript(_SCHEMA)
    c.execute("INSERT INTO messages VALUES (?, 'p', '2026-01-01', 'parliamo di memoria')",
              (f"u-{percorso.stem}",))
    c.execute("INSERT INTO messages_fts(messages_fts) VALUES ('rebuild')")
    c.execute("INSERT INTO meta VALUES ('ruolo', ?)", (ruolo,))
    c.commit()
    c.close()


class _SettingsFinte:
    def __init__(self, d: Path) -> None:
        self.archive_db_dir = str(d)
        self.archive_db_paths: dict[str, Path] = {}
        self.archive_model_dir = str(d / "modello")


@pytest.fixture()
def db(tmp_path, monkeypatch):
    for nome, ruolo in _DB.items():
        _crea(tmp_path / f"{nome}.db", ruolo)
    sys.path.insert(0, str(_SERVIZIO))
    for mod in [m for m in list(sys.modules) if m == "app" or m.startswith("app.")]:
        del sys.modules[mod]
    finte = types.ModuleType("app.settings")
    finte.get_settings = lambda: _SettingsFinte(tmp_path)   # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.settings", finte)
    from app import db as modulo
    modulo.reload_registry()
    yield modulo


def _orologio(monkeypatch, db, passo: float) -> None:
    """Ogni lettura dell'orologio va avanti di `passo` secondi."""
    stato = {"t": 1000.0}

    def adesso() -> float:
        stato["t"] += passo
        return stato["t"]
    monkeypatch.setattr(db, "_adesso", adesso)


def test_count_nel_budget_e_completo(db):
    r = db.count("memoria")
    assert r["total"] == 2 and "parziale" not in r and "saltati" not in r
    assert r["anche_fuori"] == {"c": 1, "d": 1}


def test_count_oltre_il_budget_si_dice_parziale(db, monkeypatch):
    monkeypatch.setattr(db, "BUDGET_S", 0.0)
    r = db.count("memoria")
    assert r["parziale"] is True and r["total"] == 0
    assert {s["db"] for s in r["saltati"]} == {"a", "b"}
    assert all(s["ramo"] == "budget" for s in r["saltati"])
    assert "rilancia" in r["saltati"][0]["motivo"]


def test_count_il_tempo_che_resta_va_ad_anche_fuori_e_chi_manca_si_dice(db, monkeypatch):
    # 4 letture dell'orologio da 15 s: i due primari stanno nei 40 s, i fuori no
    monkeypatch.setattr(db, "BUDGET_S", 40.0)
    _orologio(monkeypatch, db, 15.0)
    r = db.count("memoria")
    assert r["total"] == 2 and "parziale" not in r
    assert set(r.get("anche_fuori_non_contati", [])) >= {"d"}


def test_un_db_illeggibile_non_rompe_la_ricerca_e_non_e_uno_zero(db, tmp_path):
    """Un file .db rotto nella cartella: SQLite solleva DatabaseError (non OperationalError)
    alla prima query. Prima della 0.81 lo leggeva `_ruolo` per il perimetro, e ogni ricerca
    senza db_name falliva per tutti; ora quel DB si dice non letto, e gli altri rispondono."""
    (tmp_path / "c.db").write_bytes(b"non sono un db " * 100)
    db._maybe_reload()
    r = db.count("memoria")
    assert r["total"] == 2
    non_letti = {s["db"] for s in r.get("saltati", [])} | set(r.get("anche_fuori_non_contati", []))
    assert "c" in non_letti
    assert {x["db"] for x in db.search("memoria")} == {"a", "b"}
    assert set(db.check_term("memoria")["per_db"]) == {"a", "b"}


def test_check_term_oltre_il_budget(db, monkeypatch):
    monkeypatch.setattr(db, "BUDGET_S", 0.0)
    r = db.check_term("C++")
    assert r["per_db"] == {} and r["parziale"] is True
    assert {s["db"] for s in r["saltati"]} == {"a", "b"}


def test_search_ibrida_oltre_il_budget_dice_i_db_non_guardati(db, monkeypatch):
    monkeypatch.setattr(db, "BUDGET_IBRIDA_S", 0.0)
    monkeypatch.setattr(db, "_indici_disponibili",
                        lambda: {"a": Path("/x/a.vec.db"), "b": Path("/x/b.vec.db")})
    monkeypatch.setattr(db.semantica, "embed_query", lambda t, d: b"\x00" * 4)
    monkeypatch.setattr(db.semantica, "impronta_in_uso", lambda: "12abb31156ffd84174466f4757f99f08")
    aperti = []
    monkeypatch.setattr(db, "_open_con_indice", lambda name, idx: aperti.append(name))
    r = db.search_ibrida("memoria", limit=5)
    assert aperti == [] and r["righe"] == []
    assert {(s["db"], s["ramo"]) for s in r["saltati"]} == {("a", "budget"), ("b", "budget")}
    assert r["parziale"] is True


def test_il_progress_handler_interrompe_una_query_lunga(db):
    """Il budget non aspetta la fine di una query: SQLite la interrompe."""
    conn = sqlite3.connect(":memory:")
    budget = db._Budget(0.05)
    t = time.monotonic()
    with pytest.raises(sqlite3.OperationalError, match="interrupt"):
        with budget.su(conn):
            conn.execute("WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n "
                         "WHERE i < 100000000) SELECT count(*) FROM n").fetchone()
    assert time.monotonic() - t < 2.0
    assert budget.finito()
    # la connessione torna senza handler: una query dopo il budget non si interrompe
    assert conn.execute("SELECT 1").fetchone() == (1,)


def test_il_budget_di_search_ibrida_lascia_un_margine_al_gateway():
    """Il gateway chiude la lettura a 60 s, e dopo il budget ci sono ancora la fusione, gli snippet e le voci, a memoria
    fredda. Fino alla 0.98.77 erano 30: la ricerca dei vicini non si poteva fermare a metà (11/10: una search_ibrida da 69 s)."""
    sys.path.insert(0, str(_SERVIZIO))
    from app import db as modulo
    proxy = (_SERVIZIO.parent / "gateway" / "app" / "proxy.py").read_text(encoding="utf-8")
    (chiude,) = re.findall(r"httpx\.Timeout\((\d+)\.0, connect=5\.0\), follow_redirects=False", proxy)
    assert modulo.BUDGET_IBRIDA_S <= int(chiude) - 15 and modulo.BUDGET_S <= int(chiude) - 15


def test_a_budget_finito_la_ricerca_dei_vicini_non_parte(db, monkeypatch):
    """Prima il controllo era solo fra un DB e l'altro: un FTS interrotto dal budget
    lasciava partire lo stesso la ricerca dei vicini, che non si interrompe."""
    monkeypatch.setattr(db, "BUDGET_IBRIDA_S", 40.0)
    _orologio(monkeypatch, db, 25.0)     # init 1025 → fine 1065; ogni lettura +25 s
    monkeypatch.setattr(db, "_indici_disponibili", lambda: {"a": Path("/x/a.vec.db")})
    monkeypatch.setattr(db.semantica, "embed_query", lambda t, d: b"\x00" * 4)
    monkeypatch.setattr(db.semantica, "impronta_in_uso", lambda: "12abb31156ffd84174466f4757f99f08")

    class _Conn:
        def set_progress_handler(self, *a):
            pass

        def execute(self, *a, **k):
            raise sqlite3.OperationalError("niente tabelle qui")

        def close(self):
            pass
    monkeypatch.setattr(db, "_open_con_indice", lambda name, idx: _Conn())
    monkeypatch.setattr(db.fts, "search_conn", lambda *a, **k: [])
    vicini = []
    monkeypatch.setattr(db.semantica, "knn_pezzi", lambda *a, **k: vicini.append(1) or [])
    monkeypatch.setattr(db.semantica, "knn_insieme", lambda c, b, **k: vicini.append(1) or [[] for _ in b])
    r = db.search_ibrida("memoria piano", "a", limit=5)
    assert vicini == [], "la ricerca dei vicini è partita a budget finito"
    assert ("a", "budget") in {(s["db"], s["ramo"]) for s in r["saltati"]}
    assert r["parziale"] is True


# ── dalla rilettura col catalogo (22/11/2026) ──────────────────────────────────

def test_un_ruolo_che_non_si_legge_al_primo_colpo_non_apre_un_db_riservato(db, tmp_path, monkeypatch):
    """H100. Il DB «segreto» è riservato. Se la PRIMA lettura del suo ruolo fallisce per un
    attimo (file bloccato), prima diventava «non dichiarato»: entrava nel perimetro di
    default, la ricerca subito dopo riusciva e ne leggeva il contenuto; e quel ruolo sbagliato
    restava nel ricordo. Ora resta fuori, viene detto, e al giro dopo si rilegge."""
    _crea(tmp_path / "segreto.db", "riservato")
    db._maybe_reload()
    db.reload_registry()
    vera = db.fts.meta_value_conn
    stato = {"guasto": True}

    def _una_volta_no(conn, chiave):
        if stato["guasto"] and chiave == "ruolo" and "segreto" in str(conn.execute("PRAGMA database_list").fetchone()[2]):
            raise sqlite3.OperationalError("database is locked")
        return vera(conn, chiave)

    monkeypatch.setattr(db.fts, "meta_value_conn", _una_volta_no)
    assert "segreto" not in {x["db"] for x in db.search("memoria")}, "contenuto di un DB riservato nei risultati"
    r = db.count("memoria")
    assert "segreto" not in r["per_db"] and "segreto" not in r.get("anche_fuori", {})
    assert "segreto" in r.get("anche_fuori_non_contati", []), "il DB non letto va DETTO, non fatto sparire"
    stato["guasto"] = False
    assert db._ruolo("segreto") == "riservato", "il ruolo sbagliato non deve restare nel ricordo"


def test_una_query_enorme_si_rifiuta_dicendolo(db):
    with pytest.raises(db.fts.FtsSyntaxError, match="troppo lunga"):
        db.search("parola " * 1000)
    with pytest.raises(db.fts.FtsSyntaxError, match="troppo lunga"):
        db.count("x" * (db.fts.QUERY_MAX + 1))


def test_verificato_solo_se_qualcosa_e_stato_guardato(db):
    from app import semantica
    assert semantica.verdetto_registro(True, candidati=0, assenti=0, uuid_diversi=0)["stato"].startswith("niente da verificare")
    assert semantica.verdetto_registro(True, candidati=5, assenti=0, uuid_diversi=0)["stato"].startswith("verificato")


def test_il_budget_parte_dopo_il_modello(db, monkeypatch):
    """Il primo caricamento del modello è lento: se il budget nascesse prima, quel tempo
    verrebbe tolto alle ricerche e la prima domanda dopo un riavvio uscirebbe «parziale»."""
    ordine = []
    monkeypatch.setattr(db, "_indici_disponibili", lambda: {"a": Path("/x/a.vec.db")})
    monkeypatch.setattr(db.semantica, "embed_query", lambda t, d: ordine.append("modello") or b"\x00" * 4)
    monkeypatch.setattr(db.semantica, "impronta_in_uso", lambda: "12abb31156ffd84174466f4757f99f08")
    vero = db._Budget

    class _Spia(vero):
        def __init__(self, secondi):
            ordine.append("budget")
            super().__init__(secondi)
    monkeypatch.setattr(db, "_Budget", _Spia)
    monkeypatch.setattr(db, "BUDGET_IBRIDA_S", 0.0)
    monkeypatch.setattr(db, "_open_con_indice", lambda name, idx: None)
    db.search_ibrida("memoria", "a", limit=5, riformulazioni=["ricordo"])
    assert ordine == ["modello", "modello", "budget"]


# ── il PERCHÉ di ogni DB fuori dal perimetro non contato (30/11/2026) ───────────────────
# Visto dal vivo: `anche_fuori_non_contati` portava un nome e basta, e non si capiva se
# bastava rilanciare (il tempo era finito) o se quel DB non si leggeva.

def _ruoli_gia_letti(db, monkeypatch) -> None:
    """Il ruolo e il perimetro si leggono PRIMA del guasto: il guasto arriva al momento di contare."""
    ruoli = {n: db._ruolo(n) for n in _DB}
    monkeypatch.setattr(db, "_ruolo", ruoli.__getitem__)
    monkeypatch.setattr(db, "_perimetro", lambda d, r: (["a", "b"], ["c", "d"]))


def test_i_non_contati_per_tempo_dicono_di_rilanciare_col_loro_nome(db, monkeypatch):
    monkeypatch.setattr(db, "BUDGET_S", 40.0)
    _orologio(monkeypatch, db, 15.0)
    r = db.count("memoria")
    perche = r["anche_fuori_perche"]
    assert list(perche) == r["anche_fuori_non_contati"], "la lista dei nomi e i motivi devono coincidere"
    assert "d" in perche and "budget" in perche["d"] and "db_name='d'" in perche["d"]


def test_un_db_fuori_che_non_si_legge_dice_che_non_si_legge(db, monkeypatch):
    vero = db.fts.count_conn

    def rotto_su_c(conn, query, **k):
        if Path(conn.execute("PRAGMA database_list").fetchone()[2]).stem == "c":
            raise sqlite3.DatabaseError("file is not a database")
        return vero(conn, query, **k)
    monkeypatch.setattr(db.fts, "count_conn", rotto_su_c)
    r = db.count("memoria")
    assert r["anche_fuori"] == {"d": 1}
    assert r["anche_fuori_non_contati"] == ["c"]
    assert r["anche_fuori_perche"] == {"c": "non si legge: file is not a database"}


def test_un_db_fuori_sparito_dal_registro_lo_dice(db, monkeypatch):
    _ruoli_gia_letti(db, monkeypatch)
    vero = db._open

    def apri(name):
        if name == "d":
            raise KeyError(name)
        return vero(name)
    monkeypatch.setattr(db, "_open", apri)
    r = db.count("memoria")
    assert r["anche_fuori_perche"] == {"d": db._FUORI_SPARITO}


def test_un_db_fuori_in_scrittura_dice_di_riprovare(db, monkeypatch):
    _ruoli_gia_letti(db, monkeypatch)
    vero = db._open

    def apri(name):
        if name == "c":
            raise db.ArchivioSporco("c")
        return vero(name)
    monkeypatch.setattr(db, "_open", apri)
    r = db.count("memoria")
    assert r["anche_fuori_perche"] == {"c": db._MOTIVO_SPORCO}


def test_un_db_dal_ruolo_illeggibile_dice_perche_non_e_stato_contato(db, monkeypatch):
    vero = db._ruolo
    monkeypatch.setattr(db, "_ruolo", lambda n: db.RUOLO_ILLEGGIBILE if n == "d" else vero(n))
    monkeypatch.setattr(db, "_perimetro", lambda d, r: (["a", "b"], ["c", "d"]))
    r = db.count("memoria")
    assert "d" not in r["anche_fuori"]
    assert r["anche_fuori_perche"] == {"d": db._FUORI_RUOLO_ILLEGGIBILE}


def test_se_tutti_i_fuori_sono_contati_il_perche_non_compare(db):
    r = db.count("memoria")
    assert "anche_fuori_non_contati" not in r and "anche_fuori_perche" not in r


def test_un_db_in_scrittura_mai_letto_prima_e_illeggibile_non_riservato(db, monkeypatch):
    """Rilievo A12 della rilettura del 28/11/2026. In scrittura e mai letto: il ruolo non si sa.
    Tornava «riservato», e count i riservati li tace: quel DB spariva dai non contati."""
    vero = db._open

    def apri(name):
        if name == "d":
            raise db.ArchivioSporco("d")
        return vero(name)
    monkeypatch.setattr(db, "_open", apri)
    db._RUOLO_MEMO.clear()
    assert db._ruolo("d") == db.RUOLO_ILLEGGIBILE
    assert "d" not in db._RUOLO_MEMO, "un ruolo non letto non si ricorda: al prossimo giro si rilegge"
    r = db.count("memoria")
    assert "d" not in r["per_db"] and "d" not in r["anche_fuori"]      # resta fuori dal perimetro
    assert r["anche_fuori_perche"] == {"d": db._FUORI_RUOLO_ILLEGGIBILE}   # ma lo si DICE
    assert "d" not in {x["db"] for x in db.search("memoria")}


def test_un_db_in_scrittura_gia_letto_tiene_il_ruolo_che_aveva(db, monkeypatch):
    assert db._ruolo("d") == "riscontro"                 # letto una volta, a DB sano
    vero = db._open
    monkeypatch.setattr(db, "_open", lambda n: (_ for _ in ()).throw(db.ArchivioSporco(n)) if n == "d" else vero(n))
    assert db._ruolo("d") == "riscontro"
