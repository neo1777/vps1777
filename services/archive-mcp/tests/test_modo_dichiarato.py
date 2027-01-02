"""`search_ibrida` dice come ha cercato in ogni DB, e un DB senza indice non resta più fuori.

🔴 I DUE DIFETTI CHE QUESTI TEST FERMANO (22/12/2026).
  · Un DB del perimetro senza indice per senso non si guardava nemmeno per parole: finiva in
    `senza_indice`, e la risposta che c'era altrove sembrava completa.
  · Lo zero che mente: dove si può cercare solo per parole, una domanda senza parole
    utili non produce nessuna ricerca. Una lista vuota aveva l'aria di un «non c'è».

L'invariante: OGNI DB del perimetro sta in `modi` una volta sola, anche se è stato saltato, e il
suo modo si ricava dalle liste lette davvero. Dati sintetici; quelle con sqlite-vec saltano nello
step stdlib-only e girano in quello «deps del lock».
"""
from __future__ import annotations

import sqlite3
import sys
import types
from pathlib import Path

import pytest

_SERVIZIO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(_SERVIZIO / "tools"))
sys.path.insert(0, str(_SERVIZIO))

import test_costruisci_indice as tci  # noqa: E402
from test_ibrida_verifica import _con_fts, _rw, _SettingsFinte, vec  # noqa: E402

FRASE = "Un messaggio sintetico abbastanza lungo da entrare nell'indice, col testo della prova"


def _crea(cartella: Path, nome: str, *, fts: bool = True) -> Path:
    db = tci.nuovo_db(cartella / f"{nome}.db", [
        (f"{nome}-{i}", "claude-code", f"2026-05-{10 + i:02d}", f"{FRASE} numero {i} di {nome}")
        for i in range(1, 5)])
    if fts:
        _con_fts(db)
    return db


@pytest.fixture()
def apri(tmp_path, monkeypatch):
    """Importa `app.db` da capo sulla cartella della prova, col modello finto. `domande` conta quante
    volte il modello è stato chiesto."""
    def _apri(*, con_indice: tuple[str, ...] = ()):
        for mod in [m for m in list(sys.modules) if m == "app" or m.startswith("app.")]:
            del sys.modules[mod]
        finte = types.ModuleType("app.settings")
        finte.get_settings = lambda: _SettingsFinte(tmp_path)   # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "app.settings", finte)
        from app import db as modulo
        modulo.reload_registry()
        if con_indice:
            import costruisci_indice as ci
            for nome in con_indice:
                ci.costruisci(tmp_path / f"{nome}.db", tci.Finto(), ci.Perimetro(tutto=True))
        modulo.domande = []

        def embed(testo, _dir):
            modulo.domande.append(testo)
            return tci.vettore(modulo.semantica.PREFISSO_PASSAGGIO + f"{FRASE} numero 2 di con")
        monkeypatch.setattr(modulo.semantica, "embed_query", embed)
        monkeypatch.setattr(modulo.semantica, "impronta_in_uso", lambda: "finto-1")
        modulo._maybe_reload()
        return modulo
    return _apri


def _modi(r: dict) -> dict[str, str]:
    nomi = [n for m in r["modi"] for n in m["db"]]
    assert len(set(nomi)) == len(nomi), "un DB due volte in `modi`"
    return {n: m["modo"] for m in r["modi"] for n in m["db"]}


# ── ① stdlib: nessun indice nel perimetro ───────────────────────────────────────

def test_senza_nessun_indice_cerca_per_parole_e_lo_dice(tmp_path, apri):
    """Prima sollevava un errore. E il modello non si chiede: dove non ci sono vettori non serve,
    e su un'installazione che non l'ha scaricato sarebbe un guasto inventato."""
    _crea(tmp_path, "uno")
    db = apri()
    r = db.search_ibrida("messaggio sintetico", limit=3)
    assert r["modo"] == "parole" and [x["origine"] for x in r["righe"]] == ["fts"] * 3
    assert r["modi"] == [{"modo": "parole", "db": ["uno"], "perche": "senza indice per senso"}]
    assert r["senza_indice"] == ["uno"] and r["indici"] == []
    assert db.domande == [] and r["parametri"]["modello"] is None
    assert "saltati" not in r


@pytest.mark.parametrize("domanda", ["e come", "2026", "?"], ids=["parole vuote", "un numero", "un segno"])
def test_una_domanda_senza_parole_utili_dice_non_ho_cercato(tmp_path, apri, domanda):
    _crea(tmp_path, "uno")
    db = apri()
    r = db.search_ibrida(domanda)
    assert r["righe"] == [] and r["modo"] == "nessuno" and _modi(r) == {"uno": "nessuno"}
    (detto,) = r["saltati"]
    assert detto["db"] == "uno" and detto["ramo"] == "parole"
    assert detto["motivo"].startswith("non ho cercato")


def test_una_parola_sola_si_cerca(tmp_path, apri):
    """Ne servivano due, e «Graphiti» da sola dava «non ho cercato» in dieci DB su quindici
    (dal vivo, 22/12/2026, un'ora dopo il rilascio)."""
    _crea(tmp_path, "uno")
    r = apri().search_ibrida("sintetico")
    assert r["modo"] == "parole" and len(r["righe"]) == 4 and "saltati" not in r


def test_senza_parole_utili_basta_query_fts_o_una_riformulazione(tmp_path, apri):
    _crea(tmp_path, "uno")
    db = apri()
    for come in ({"query_fts": "sintetico"}, {"riformulazioni": ["messaggio sintetico"]}):
        r = db.search_ibrida("e come", **come)
        assert r["modo"] == "parole" and r["righe"] and "saltati" not in r, come


def test_uno_zero_vero_resta_uno_zero(tmp_path, apri):
    """Ha cercato e non ha trovato: non deve somigliare a «non ho cercato»."""
    _crea(tmp_path, "uno")
    r = apri().search_ibrida("astronave giurassica")
    assert r["righe"] == [] and r["modo"] == "parole" and "saltati" not in r


def test_un_full_text_rotto_non_diventa_domanda_corta(tmp_path, apri):
    """Il motivo vero (manca la tabella) non si copre con quello sbagliato."""
    _crea(tmp_path, "uno", fts=False)
    r = apri().search_ibrida("messaggio sintetico")
    assert _modi(r) == {"uno": "nessuno"} and [x["ramo"] for x in r["saltati"]] == ["fts"]


@pytest.mark.parametrize("passaggio", [0, 120])
def test_un_db_delle_prime_versioni_non_fa_cadere_la_ricerca(tmp_path, apri, passaggio):
    """Senza la colonna `tools`. Nella 0.98.60 questi DB sono entrati in search_ibrida e la ricerca
    cadeva intera, risultati degli altri compresi: «no such column: tools»."""
    _crea(tmp_path, "uno")
    _rw(_crea(tmp_path, "vecchio"), ("ALTER TABLE messages DROP COLUMN tools",))
    r = apri().search_ibrida("messaggio sintetico", limit=8, passaggio=passaggio)
    assert {x["db"] for x in r["righe"]} == {"uno", "vecchio"} and "saltati" not in r


def test_un_db_che_si_guasta_alla_fine_non_porta_via_gli_altri(tmp_path, apri, monkeypatch):
    _crea(tmp_path, "uno")
    _crea(tmp_path, "rotto")
    db = apri()
    vera = db._testi_e_azioni

    def guasta(conn, uuids):
        if any(u.startswith("rotto") for u in uuids):
            raise sqlite3.DatabaseError("database disk image is malformed")
        return vera(conn, uuids)
    monkeypatch.setattr(db, "_testi_e_azioni", guasta)
    r = db.search_ibrida("messaggio sintetico", limit=8)
    assert {x["db"] for x in r["righe"]} == {"uno", "rotto"}
    assert [(x["db"], x["ramo"]) for x in r["saltati"]] == [("rotto", "copie")]


def test_un_db_saltato_per_budget_o_sparito_sta_comunque_in_modi(tmp_path, apri, monkeypatch):
    _crea(tmp_path, "uno")
    _crea(tmp_path, "due")
    db = apri()
    vera = db._open
    guasto = {"si": False}

    def _open(nome):
        if guasto["si"] and nome == "due":
            raise KeyError(nome)
        return vera(nome)
    db._perimetro("")                                   # i ruoli si leggono prima del guasto
    monkeypatch.setattr(db, "_open", _open)
    guasto["si"] = True
    r = db.search_ibrida("messaggio sintetico")
    assert _modi(r) == {"due": "nessuno", "uno": "parole"} and r["modo"] == "parole"
    monkeypatch.setattr(db, "BUDGET_IBRIDA_S", 0.0)
    r = db.search_ibrida("messaggio sintetico")
    assert _modi(r) == {"due": "nessuno", "uno": "nessuno"} and r["modo"] == "nessuno"
    assert r["parziale"] is True and {x["ramo"] for x in r["saltati"]} == {"budget"}


def test_precedenti_porta_il_modo_fino_a_chi_legge(tmp_path, apri):
    _rw(_crea(tmp_path, "uno"), ("ALTER TABLE messages ADD COLUMN speaker TEXT DEFAULT 'human'",))
    db = apri()
    r = db.precedenti("messaggio sintetico")
    assert r["modo"] == "parole" and _modi(r) == {"uno": "parole"}
    assert "1 DB del perimetro cercati solo per parole" in r["nota"]
    r = db.precedenti("e come")
    assert r["modo"] == "nessuno" and r["nota"].startswith("Non ho cercato in nessun DB")
    assert "Nessun precedente" not in r["nota"], "non cercato non è «nessun precedente»"


def test_col_modello_rotto_e_un_indice_e_un_guasto(tmp_path, apri, monkeypatch):
    """L'altra causa: qui l'indice c'è. Ricadere sulle parole nasconderebbe il guasto."""
    _crea(tmp_path, "uno")
    db = apri()
    (tmp_path / "uno.vec.db").write_bytes(b"c'e'")

    def manca(_testo, _dir):
        raise db.SemanticaNonPronta("Modello di embedding assente")
    monkeypatch.setattr(db.semantica, "embed_query", manca)
    with pytest.raises(db.SemanticaNonPronta, match="Modello di embedding assente"):
        db.search_ibrida("messaggio sintetico")


# ── ② con sqlite-vec: DB con l'indice accanto a DB che non l'hanno ────────────────

@vec
def test_mista_guarda_anche_il_db_senza_indice(tmp_path, apri):
    _crea(tmp_path, "con")
    _crea(tmp_path, "aaa_senza")                        # primo in ordine alfabetico, di proposito
    db = apri(con_indice=("con",))
    r = db.search_ibrida("messaggio sintetico", limit=8)
    assert r["modo"] == "mista" and _modi(r) == {"con": "ibrida", "aaa_senza": "parole"}
    assert [m["db"] for m in r["modi"]] == [["con"], ["aaa_senza"]], "prima chi ha l'indice (budget)"
    assert {x["db"] for x in r["righe"]} == {"con", "aaa_senza"}
    assert {x["origine"] for x in r["righe"] if x["db"] == "aaa_senza"} == {"fts"}
    assert "perche" not in r["modi"][0] and [i["db"] for i in r["indici"]] == ["con"]


def test_i_db_cercati_allo_stesso_modo_stanno_in_un_gruppo(tmp_path, apri):
    """Dieci DB senza indice ripetevano dieci volte la stessa spiegazione, in ogni risposta."""
    for n in ("uno", "due", "tre"):
        _crea(tmp_path, n)
    r = apri().search_ibrida("messaggio sintetico")
    assert len(r["modi"]) == 1 and sorted(r["modi"][0]["db"]) == ["due", "tre", "uno"]


@vec
def test_senza_parole_utili_dove_i_vettori_ci_sono_si_cerca_per_senso(tmp_path, apri):
    _crea(tmp_path, "con")
    _crea(tmp_path, "senza")
    r = apri(con_indice=("con",)).search_ibrida("e come")
    assert _modi(r) == {"con": "senso", "senza": "nessuno"} and r["modo"] == "senso"
    assert r["righe"] and [x["db"] for x in r["saltati"]] == ["senza"]
    assert "non ha parole utili" in r["modi"][0]["perche"]


@vec
@pytest.mark.parametrize("guasto", ["altro spazio", "indice rotto"])
def test_un_indice_che_non_si_usa_vale_parole_non_ibrida(tmp_path, apri, monkeypatch, guasto):
    """Il modo dice ciò che si è fatto, non ciò che il DB prometteva."""
    _crea(tmp_path, "con")
    db = apri(con_indice=("con",))
    if guasto == "altro spazio":
        monkeypatch.setattr(db.semantica, "impronta_in_uso", lambda: "un-altro-modello")
    else:
        def rotto(*_a, **_k):
            raise sqlite3.OperationalError("no such table: vec.vettori")
        monkeypatch.setattr(db.semantica, "knn_insieme", rotto)
    r = db.search_ibrida("messaggio sintetico")
    assert r["modo"] == "parole" and r["righe"] and "saltati" in r["modi"][0]["perche"]
    r = db.search_ibrida("e come")
    assert r["modo"] == "nessuno" and [x["ramo"] for x in r["saltati"]] == ["vettori", "parole"]
