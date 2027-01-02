"""`search_ibrida` verifica che il rowid dell'indice sia ancora del messaggio giusto.

🔴 IL DIFETTO CHE QUESTI TEST FERMANO. L'indice vettoriale lavora sul `rowid` di
`messages`, e l'indexer fa `INSERT OR REPLACE` sull'uuid. Dopo un re-ingest:
  · un rowid dell'indice può NON esistere più → il risultato spariva in silenzio;
  · un rowid può essere stato RIUSATO da un altro messaggio → il server restituiva
    quel messaggio per il senso di un altro, con l'aria di un risultato giusto.
Se l'indice ha il registro del costruttore (`indice_righe`), ogni risultato si
confronta con l'uuid registrato; chi non combacia si scarta, e `indici[].verifica`
lo conta e dice la cura. Un indice senza registro (quello del POC) funziona come
prima, ma lo dichiara.

Due famiglie: ① stdlib (il verdetto e la lettura del registro, che è una tabella
normale) e ② con sqlite-vec (la ricerca vera: salta nello step stdlib-only, gira
nello step «deps del lock», dove il file è elencato). Dati sintetici.
"""
from __future__ import annotations

import sqlite3
import struct
import sys
import types
from pathlib import Path

import pytest

_SERVIZIO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_SERVIZIO / "tools"))
sys.path.insert(0, str(_SERVIZIO))

from app import semantica  # noqa: E402


def _ha_vec() -> bool:
    try:
        import sqlite_vec
        c = sqlite3.connect(":memory:")
        c.enable_load_extension(True)
        sqlite_vec.load(c)
        c.close()
        return True
    except Exception:                                   # noqa: BLE001
        return False


vec = pytest.mark.skipif(
    not _ha_vec(),
    reason="sqlite-vec assente (step stdlib-only): questi test girano nello step "
           "«deps del lock» di archive-mcp, dove c'è")


# ── ① stdlib ─────────────────────────────────────────────────────────────────

def test_verdetto_indice_in_pari():
    v = semantica.verdetto_registro(True, candidati=12, assenti=0, uuid_diversi=0)
    assert v["registro"] is True and v["scartati"] == 0 and v["candidati"] == 12
    assert v["stato"].startswith("verificato")


def test_verdetto_indice_disallineato_conta_e_dice_la_cura():
    v = semantica.verdetto_registro(True, candidati=12, assenti=2, uuid_diversi=1)
    assert v["scartati"] == 3 and v["rowid_assenti"] == 2 and v["uuid_diversi"] == 1
    assert "disallineato" in v["stato"] and "--controlla" in v["stato"]


def test_verdetto_indice_senza_registro_si_dichiara():
    v = semantica.verdetto_registro(False, candidati=5, assenti=0, uuid_diversi=0)
    assert v["registro"] is False and v["scartati"] == 0
    assert "senza registro" in v["stato"] and "non è verificabile" in v["stato"]
    v = semantica.verdetto_registro(False, candidati=5, assenti=1, uuid_diversi=0)
    assert v["scartati"] == 1 and "rowid assenti" in v["stato"]


def test_uuid_registrati_legge_il_registro_o_dice_che_manca(tmp_path):
    idx = tmp_path / "x.vec.db"
    c = sqlite3.connect(idx)
    c.execute("CREATE TABLE indice_meta(chiave TEXT PRIMARY KEY, valore TEXT)")
    c.commit()
    c.close()
    # uri=True come in `db._open`: l'ATTACH con `file:…?mode=ro` lo richiede
    conn = sqlite3.connect("file::memory:", uri=True)
    conn.execute("ATTACH DATABASE ? AS vec", (f"file:{idx}?mode=ro",))
    assert semantica.uuid_registrati(conn, [1, 2]) is None, "senza registro: None, non {}"
    conn.execute("DETACH DATABASE vec")
    c = sqlite3.connect(idx)
    c.execute("CREATE TABLE indice_righe(msg_rowid INTEGER PRIMARY KEY, uuid TEXT, "
              "impronta TEXT, primo_chunk INTEGER, n_chunk INTEGER)")
    c.execute("INSERT INTO indice_righe VALUES (1, 'u1', 'h', 1, 1)")
    c.commit()
    c.close()
    conn.execute("ATTACH DATABASE ? AS vec", (f"file:{idx}?mode=ro",))
    assert semantica.uuid_registrati(conn, [1, 2]) == {1: "u1"}
    assert semantica.uuid_registrati(conn, []) == {}


# ── lo spazio: i vettori dell'indice e quello della domanda si confrontano? (22/12/2026) ──

UFFICIALE, A_MANO = "42238aaf8f6d8c9831773741f59b7a7f", "12abb31156ffd84174466f4757f99f08"
E5 = "intfloat/multilingual-e5-small"


@pytest.mark.parametrize(("meta", "impronta"), [
    ({"modello": E5, "modello_impronta": "x1"}, "x1"),
    ({"modello": E5, "modello_impronta": UFFICIALE}, A_MANO),
    ({"modello": E5, "modello_impronta": A_MANO}, UFFICIALE),
    ({"modello": E5}, UFFICIALE), ({}, UFFICIALE),
], ids=["stessi byte", "ufficiale letto col file a mano", "a mano letto con l'ufficiale",
        "senza impronta, stesso nome", "senza scheda (prima delle impronte)"])
def test_stesso_spazio(meta, impronta):
    assert semantica.altro_spazio(meta, impronta) is None


@pytest.mark.parametrize(("meta", "impronta"), [
    ({"modello": E5, "modello_impronta": "ignota"}, UFFICIALE),
    ({"modello": E5, "modello_impronta": UFFICIALE}, "ignota"),
    ({"modello": "chi/un-altro-384"}, UFFICIALE),
    ({"modello": E5}, "ignota"), ({}, "ignota"),
], ids=["indice fuori elenco", "domanda fuori elenco", "senza impronta, un altro nome",
        "senza impronta, domanda ignota", "senza scheda, domanda ignota"])
def test_un_altro_spazio_si_dice_col_perche(meta, impronta):
    assert "altro spazio" in (semantica.altro_spazio(meta, impronta) or "")


def test_senza_sapere_il_modello_della_domanda_non_si_confronta():
    """None non «passa»: spento così, il confronto sparirebbe senza che niente lo dica."""
    assert "non so con che modello" in (semantica.altro_spazio({"modello_impronta": UFFICIALE}, None) or "")


def test_l_impronta_in_uso_e_quella_dei_file_caricati(tmp_path, monkeypatch):
    """Chi scrive `impronta_in_uso` è una riga sola: senza, ogni ricerca per senso si spegne."""
    (tmp_path / "model.onnx").write_bytes(b"un modello")
    (tmp_path / "tokenizer.json").write_bytes(b"un tokenizer")
    for nome in ("_SESSIONE", "_TOKENIZER", "_IMPRONTA"):
        monkeypatch.setattr(semantica, nome, None)
    monkeypatch.setattr(semantica, "apri_modello", lambda d, *, thread: ("sessione", "tokenizer"))
    assert semantica.impronta_in_uso() is None
    semantica._carica_modello(tmp_path)
    assert semantica.impronta_in_uso() == semantica.impronta_modello(tmp_path)


def test_ogni_impronta_equivalente_porta_la_sua_misura():
    for impronta, misura in semantica.IMPRONTE_EQUIVALENTI.items():
        assert len(impronta) == 32 and "@" not in misura
        assert "è il metro" in misura or ("coseno minimo" in misura and "/2026" in misura), impronta


# ── ② la ricerca vera ────────────────────────────────────────────────────────

FRASE = "Un messaggio sintetico abbastanza lungo da entrare nell'indice vettoriale"


class _SettingsFinte:
    def __init__(self, d: Path) -> None:
        self.archive_db_dir = str(d)
        self.archive_db_paths: dict[str, Path] = {}
        self.archive_model_dir = str(d / "modello")


@pytest.fixture()
def archivio(tmp_path, monkeypatch):
    """(modulo db, percorso del DB, embedder finto) — `app.db` importato da capo
    su una dir sua, con le settings stubbate (vedi test_db_conn.py per il perché)."""
    import test_costruisci_indice as tci

    db = tci.nuovo_db(tmp_path / "arch.db", [
        (f"u{i}", "claude-code", f"2026-05-{10 + i:02d}", f"{FRASE} numero {i}")
        for i in range(1, 7)])
    for mod in [m for m in list(sys.modules) if m == "app" or m.startswith("app.")]:
        del sys.modules[mod]
    finte = types.ModuleType("app.settings")
    finte.get_settings = lambda: _SettingsFinte(tmp_path)   # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.settings", finte)
    from app import db as modulo
    modulo.reload_registry()
    yield modulo, db, tci


def _cerca(modulo, tci, testo: str, monkeypatch) -> dict:
    """La query «vale» il vettore del passaggio: il finto è deterministico, quindi
    il vicino più prossimo è il messaggio con quel testo."""
    blob = tci.vettore(semantica.PREFISSO_PASSAGGIO + testo)
    monkeypatch.setattr(modulo.semantica, "embed_query", lambda q, d: blob)
    monkeypatch.setattr(modulo.semantica, "impronta_in_uso", lambda: "finto-1")
    modulo._maybe_reload()
    return modulo.search_ibrida("x", db="arch", limit=3)


def _rw(db: Path, *sql: tuple) -> None:
    c = sqlite3.connect(db)
    for q in sql:
        c.execute(*q)
    c.commit()
    c.close()


@vec
def test_indice_in_pari_verificato(archivio, monkeypatch):
    modulo, db, tci = archivio
    import costruisci_indice as ci
    ci.costruisci(db, tci.Finto(), ci.Perimetro(tutto=True))
    r = _cerca(modulo, tci, f"{FRASE} numero 2", monkeypatch)
    assert r["righe"][0]["uuid"] == "u2"
    v = r["indici"][0]["verifica"]
    assert v["registro"] is True and v["scartati"] == 0 and v["candidati"] > 0
    # la forma dei campi di prima non cambia
    assert set(r["indici"][0]) >= {"db", "indice", "messaggi_indicizzati", "perimetro",
                                   "modello", "generato"}


@vec
def test_rowid_riusato_non_restituisce_il_messaggio_sbagliato(archivio, monkeypatch):
    """Il caso peggiore: il rowid di u6 ora è di u9. Prima della cura il server
    restituiva u9 per il senso di u6."""
    modulo, db, tci = archivio
    import costruisci_indice as ci
    ci.costruisci(db, tci.Finto(), ci.Perimetro(tutto=True))
    rid = tci.rowid_di(db, "u6")
    _rw(db, ("DELETE FROM messages WHERE uuid='u6'",),
        ("INSERT INTO messages(uuid, project, ts, content) VALUES (?,?,?,?)",
         ("u9", "claude-code", "2026-06-01", "tutt'altro argomento, niente a che vedere")))
    assert tci.rowid_di(db, "u9") == rid, "premessa: rowid riusato"
    r = _cerca(modulo, tci, f"{FRASE} numero 6", monkeypatch)
    assert "u9" not in [x["uuid"] for x in r["righe"]], \
        "il messaggio sbagliato è uscito come risultato vettoriale"
    v = r["indici"][0]["verifica"]
    assert v["uuid_diversi"] == 1 and v["scartati"] == 1
    assert "disallineato" in v["stato"]


@vec
def test_reingest_insert_or_replace_contato(archivio, monkeypatch):
    """Il rowid sparito si scartava già, ma in silenzio: ora si conta."""
    modulo, db, tci = archivio
    import costruisci_indice as ci
    ci.costruisci(db, tci.Finto(), ci.Perimetro(tutto=True))
    _rw(db, ("INSERT OR REPLACE INTO messages(uuid, project, ts, content) "
             "SELECT uuid, project, ts, content FROM messages WHERE uuid='u3'",))
    r = _cerca(modulo, tci, f"{FRASE} numero 3", monkeypatch)
    v = r["indici"][0]["verifica"]
    assert v["rowid_assenti"] == 1 and v["scartati"] == 1
    ci.costruisci(db, tci.Finto())                       # l'incrementale cura
    r = _cerca(modulo, tci, f"{FRASE} numero 3", monkeypatch)
    assert r["righe"][0]["uuid"] == "u3"
    assert r["indici"][0]["verifica"]["scartati"] == 0


@vec
def test_un_indice_di_un_altro_spazio_tiene_solo_la_meta_per_parole(archivio, monkeypatch):
    """Stessa dimensione, altro modello: prima i vicini uscivano, insensati e senza errore. Ora quel
    DB si cerca per parole, e la risposta dice perché."""
    modulo, db, tci = archivio
    import costruisci_indice as ci
    ci.costruisci(db, tci.Finto("impronta-dell-indice"), ci.Perimetro(tutto=True))
    monkeypatch.setattr(modulo.semantica, "impronta_in_uso", lambda: "impronta-della-domanda")
    blob = tci.vettore(semantica.PREFISSO_PASSAGGIO + f"{FRASE} numero 2")
    monkeypatch.setattr(modulo.semantica, "embed_query", lambda q, d: blob)
    monkeypatch.setattr(modulo.semantica, "impronta_in_uso", lambda: "finto-1")
    modulo._maybe_reload()
    r = modulo.search_ibrida("messaggio sintetico", db="arch", limit=3)
    assert not [x for x in r["righe"] if x["origine"] != "fts"], "un vicino di un altro spazio è uscito"
    detto = [x for x in r["saltati"] if x["ramo"] == "vettori"]
    assert len(detto) == 1 and detto[0]["db"] == "arch" and "altro spazio" in detto[0]["motivo"]
    # la scheda dell'indice si è letta: `indici[]` la dice, e dice che non l'ha interrogato
    i = r["indici"][0]
    assert i["modello"] == "finto/hash-384" and i["perimetro"] == "tutto il DB"
    assert i["verifica"]["stato"].startswith("non interrogato: l'indice è di un altro spazio")
    monkeypatch.setattr(modulo.semantica, "impronta_in_uso", lambda: "impronta-dell-indice")
    r = modulo.search_ibrida("messaggio sintetico", db="arch", limit=3)
    assert not [x for x in r.get("saltati", []) if x["ramo"] == "vettori"]
    assert r["righe"][0]["uuid"] == "u2" and r["righe"][0]["origine"] != "fts"


@vec
def test_indice_senza_registro_dichiarato(archivio, monkeypatch):
    """L'indice del POC: si comporta come prima, ma dice che non è verificabile."""
    modulo, db, tci = archivio
    import costruisci_indice as ci
    ci.costruisci(db, tci.Finto(), ci.Perimetro(tutto=True))
    _rw(semantica.percorso_indice(db), ("DROP TABLE indice_righe",))
    r = _cerca(modulo, tci, f"{FRASE} numero 4", monkeypatch)
    assert r["righe"][0]["uuid"] == "u4"
    v = r["indici"][0]["verifica"]
    assert v["registro"] is False and "senza registro" in v["stato"]


@vec
def test_campi_testo_toglie_dal_ramo_vettoriale_le_righe_senza_parole(archivio, monkeypatch):
    """#273: un vettore non dice se ha colpito il testo o le azioni. Con
    `campi='testo'` il ramo vettoriale tiene solo le righe che HANNO parole; col
    default la riga di sole azioni resta (il comportamento di prima)."""
    modulo, db, tci = archivio
    import costruisci_indice as ci
    ci.costruisci(db, tci.Finto(), ci.Perimetro(tutto=True))
    _rw(db, ("UPDATE messages SET content = '' WHERE uuid = 'u2'",))
    blob = tci.vettore(semantica.PREFISSO_PASSAGGIO + f"{FRASE} numero 2")
    monkeypatch.setattr(modulo.semantica, "embed_query", lambda q, d: blob)
    monkeypatch.setattr(modulo.semantica, "impronta_in_uso", lambda: "finto-1")
    modulo._maybe_reload()
    tutti = modulo.search_ibrida("x", db="arch", limit=3)
    assert tutti["righe"][0]["uuid"] == "u2"
    parole = modulo.search_ibrida("x", db="arch", limit=3, campi="testo")
    assert "u2" not in [r["uuid"] for r in parole["righe"]]
    assert parole["righe"], "le altre righe, che hanno parole, restano"


@vec
def test_speaker_filtra_anche_il_ramo_vettoriale(archivio, monkeypatch):
    """Rilievo della curatrice (F0-C3, 27/09): `search_ibrida` non aveva `speaker`, e per
    «cosa ha detto Neo» su 20 risultati le sue parole erano da 0 a 8. Il filtro vale per
    tutte e due le liste: nel ramo FTS lo fa la query, in quello vettoriale si scartano le
    righe di un altro speaker."""
    modulo, db, tci = archivio
    import costruisci_indice as ci
    ci.costruisci(db, tci.Finto(), ci.Perimetro(tutto=True))
    _rw(db, ("ALTER TABLE messages ADD COLUMN speaker TEXT DEFAULT ''",),
        ("UPDATE messages SET speaker = 'human'",),
        ("UPDATE messages SET speaker = 'assistant' WHERE uuid = 'u2'",))
    blob = tci.vettore(semantica.PREFISSO_PASSAGGIO + f"{FRASE} numero 2")
    monkeypatch.setattr(modulo.semantica, "embed_query", lambda q, d: blob)
    monkeypatch.setattr(modulo.semantica, "impronta_in_uso", lambda: "finto-1")
    modulo._maybe_reload()
    tutti = modulo.search_ibrida("x", db="arch", limit=3)
    assert tutti["righe"][0]["uuid"] == "u2"
    umani = modulo.search_ibrida("x", db="arch", limit=3, speaker="human")
    assert umani["righe"] and "u2" not in [r["uuid"] for r in umani["righe"]]
    assert modulo.search_ibrida("x", db="arch", limit=3, speaker="assistant")["righe"][0]["uuid"] == "u2"


def _pochi_umani(archivio, monkeypatch, indice_voce=True):
    """500 messaggi: cinque di chi scrive, tutti PIÙ LONTANI dalla domanda di ogni altro. Un pezzo a messaggio."""
    modulo, db, tci = archivio
    import costruisci_indice as ci
    c = sqlite3.connect(db)
    col = {r[1] for r in c.execute("PRAGMA table_info(messages)")}
    for nome, tipo in (("speaker", "TEXT DEFAULT ''"), ("voice", "TEXT DEFAULT ''"), ("quoted_share", "REAL DEFAULT 0")):
        if nome not in col:
            c.execute(f"ALTER TABLE messages ADD COLUMN {nome} {tipo}")
    c.execute("DELETE FROM messages")
    c.executemany("INSERT INTO messages(uuid, project, ts, content, tools, attachments, speaker) VALUES (?,?,?,?,?,?,?)",
                  [(f"m{i}", "p", "2026-05-12", f"{FRASE} messaggio {i}", "", "", "human" if i % 100 == 0 else "assistant") for i in range(500)])
    if indice_voce:
        c.execute("CREATE INDEX idx_voce ON messages(speaker, voice, quoted_share)")
    c.commit()
    umani = {r for r, in c.execute("SELECT rowid FROM messages WHERE speaker='human'")}
    c.close()

    def vicino(quanto):
        v = [quanto, (1 - quanto * quanto) ** 0.5] + [0.0] * (semantica.DIM - 2)
        return struct.pack(f"{semantica.DIM}f", *v)

    class Messo(tci.Finto):
        def __call__(self, testi):
            n = [int(t.rsplit(" ", 1)[1]) for t in testi]
            return [vicino(0.1 + i / 10000 if i % 100 == 0 else 0.5 + i / 10000) for i in n]
    ci.costruisci(db, Messo(), ci.Perimetro(tutto=True))
    monkeypatch.setattr(modulo.semantica, "embed_query", lambda q, d: vicino(1.0))
    monkeypatch.setattr(modulo.semantica, "impronta_in_uso", lambda: "finto-1")
    modulo._maybe_reload()
    return modulo, db, umani


@vec
def test_i_vicini_si_cercano_solo_fra_i_pezzi_di_chi_parla(archivio, monkeypatch):
    """Prima i 400 pezzi più vicini si prendevano fra quelli di tutti: con chi scrive in minoranza non ne restava nessuno, e
    «che cosa ne ha detto il proprietario» aveva solo la metà per parole."""
    modulo, db, umani = _pochi_umani(archivio, monkeypatch)
    trovate = modulo.search_ibrida("zzz", db="arch", limit=10, speaker="human")
    assert [r["uuid"] for r in trovate["righe"]] == ["m400", "m300", "m200", "m100", "m0"], "tutti, e dal più vicino"
    assert trovate["indici"][0]["verifica"]["candidati"] == 5, "gli altri messaggi non si aprono nemmeno"
    assert modulo.search_ibrida("zzz", db="arch", limit=3, speaker="assistant")["righe"][0]["uuid"] == "m499"
    assert modulo.search_ibrida("zzz", db="arch", limit=3)["righe"][0]["uuid"] == "m499"
    assert modulo.search_ibrida("zzz", db="arch", limit=3, speaker="tool")["righe"] == []
    assert len(modulo.search_ibrida("zzz", db="arch", limit=10, speaker="human", until="2026-05-12")["righe"]) == 5


@vec
def test_l_elenco_si_prepara_una_volta_e_segue_l_archivio(archivio, monkeypatch):
    modulo, db, umani = _pochi_umani(archivio, monkeypatch)
    modulo.search_ibrida("zzz", db="arch", limit=3, speaker="human")
    conn = modulo._open("arch")
    assert not conn.in_transaction, "una transazione aperta terrebbe il DB in lettura"
    fatte = []
    conn.set_trace_callback(lambda q: fatte.append(q) if "INSERT" in q else None)
    modulo.search_ibrida("zzz", db="arch", limit=3, speaker="human")
    assert modulo._open("arch") is conn and not fatte
    _rw(db, ("UPDATE messages SET speaker='human' WHERE uuid='m499'",))
    modulo._maybe_reload()
    assert modulo.search_ibrida("zzz", db="arch", limit=3, speaker="human")["righe"][0]["uuid"] == "m499"


@vec
@pytest.mark.parametrize("chi", ["human", "assistant"])
def test_in_memoria_o_sulla_vec0_i_vicini_sono_gli_stessi(archivio, monkeypatch, chi):
    """Anche con messaggi di più pezzi, dove conta il pezzo migliore; e oltre la misura massima si resta sulla vec0."""
    import random
    modulo, db, tci = archivio
    import costruisci_indice as ci
    caso = random.Random(7)
    c = sqlite3.connect(db)
    for nome, tipo in (("speaker", "TEXT DEFAULT ''"), ("voice", "TEXT DEFAULT ''"), ("quoted_share", "REAL DEFAULT 0")):
        c.execute(f"ALTER TABLE messages ADD COLUMN {nome} {tipo}")
    c.execute("DELETE FROM messages")
    c.executemany("INSERT INTO messages(uuid, project, ts, content, tools, attachments, speaker) VALUES (?,?,?,?,?,?,?)",
                  [(f"m{i}", "p", "2026-05-12", " ".join(f"{FRASE} {i} {caso.random()}" for _ in range(1 + i % 60)), "", "",
                    "human" if i % 7 == 0 else "assistant") for i in range(200)])
    c.execute("CREATE INDEX idx_voce ON messages(speaker, voice, quoted_share)")
    c.commit()
    suoi = {r for r, in c.execute("SELECT rowid FROM messages WHERE speaker=?", (chi,))}
    c.close()
    ci.costruisci(db, tci.Finto(), ci.Perimetro(tutto=True))
    modulo._maybe_reload()
    conn = modulo._open_con_indice("arch", semantica.percorso_indice(db))
    solo = semantica.pezzi_di_chi(conn, chi)
    attesi = {(p, m) for m, primo, n in conn.execute("SELECT msg_rowid, primo_chunk, n_chunk FROM vec.indice_righe") if m in suoi
              for p in range(primo, primo + n)}
    v = semantica.vettori_di_chi(conn, solo, ("x", (1,), chi))
    assert {(int(p), int(m)) for p, m in zip(v[0], v[1])} == attesi and len(attesi) > len(suoi), "tutti i pezzi, non solo il primo"
    for giro in range(5):
        blob = tci.vettore(f"domanda {giro}")
        a = semantica.knn_in_memoria(v, blob, topn=40)
        b = semantica.knn_pezzi(conn, blob, topn=40, solo=solo)
        assert [(m, p) for m, _, p in a] == [(m, p) for m, _, p in b] and len(a) == min(40, len(suoi))
        assert all(abs(x - y) < 1e-5 for (_, x, _), (_, y, _) in zip(a, b))
    monkeypatch.setattr(semantica, "PEZZI_IN_MEMORIA", 3)
    assert semantica.vettori_di_chi(conn, solo, ("y", (1,), chi)) is None


@vec
def test_i_vettori_in_memoria_seguono_il_file_e_hanno_un_tetto(archivio, monkeypatch):
    modulo, db, umani = _pochi_umani(archivio, monkeypatch)
    sem = modulo.semantica
    monkeypatch.setattr(sem, "_VETTORI", {})
    modulo.search_ibrida("zzz", db="arch", limit=3, speaker="human")
    (prima,) = sem._VETTORI
    conn = modulo._open("arch")
    letti = []
    conn.set_trace_callback(lambda q: letti.append(q) if "SELECT rowid, msg_rowid, embedding" in q else None)
    modulo.search_ibrida("zzz", db="arch", limit=3, speaker="human")
    assert not letti and list(sem._VETTORI) == [prima]
    _rw(db, ("UPDATE messages SET speaker='assistant' WHERE uuid='m400'",))
    modulo._maybe_reload()
    assert modulo.search_ibrida("zzz", db="arch", limit=3, speaker="human")["righe"][0]["uuid"] == "m300"
    (dopo,) = sem._VETTORI
    assert dopo != prima, "i vettori del file di prima non restano in memoria"
    monkeypatch.setattr(sem, "MEMORIA_MAX", 1)
    modulo.search_ibrida("zzz", db="arch", limit=3, speaker="assistant")
    assert [k[2] for k in sem._VETTORI] == ["assistant"], "oltre il tetto esce il meno usato"


@vec
def test_senza_idx_voce_si_cerca_come_prima(archivio, monkeypatch):
    modulo, db, umani = _pochi_umani(archivio, monkeypatch, indice_voce=False)
    conn = modulo._open("arch")
    modulo.search_ibrida("zzz", db="arch", limit=3, speaker="assistant")
    assert semantica.pezzi_di_chi(conn, "human") is None
    assert modulo.search_ibrida("zzz", db="arch", limit=3, speaker="assistant")["righe"][0]["uuid"] == "m499"


@vec
def test_a_tempo_finito_le_copie_non_si_contano_fino_in_fondo(archivio, monkeypatch):
    modulo, db, umani = _pochi_umani(archivio, monkeypatch)
    vera, blocchi = modulo._testi_per_copie, []
    monkeypatch.setattr(modulo, "_testi_per_copie", lambda *a: blocchi.append(1) or vera(*a))
    modulo.search_ibrida("messaggio", db="arch", limit=2)
    tutti = len(blocchi)
    monkeypatch.setattr(modulo._Budget, "finito", lambda self: bool(blocchi) and len(blocchi) > tutti)
    assert len(modulo.search_ibrida("messaggio", db="arch", limit=2)["righe"]) == 2
    assert tutti > 10 and len(blocchi) - tutti == 1


@vec
def test_since_until_filtrano_anche_il_ramo_vettoriale(archivio, monkeypatch):
    """Audit della doc (27/09): `since`/`until` filtravano solo il ramo FTS, e il ramo
    vettoriale restituiva righe FUORI dalla finestra chiesta — chi cerca «a settembre»
    si vedeva tornare maggio. Ora la finestra vale per tutte e due le liste, con la
    stessa regola di `search` (`ts >= since`, `ts <= until`)."""
    modulo, db, tci = archivio
    import costruisci_indice as ci
    ci.costruisci(db, tci.Finto(), ci.Perimetro(tutto=True))
    blob = tci.vettore(semantica.PREFISSO_PASSAGGIO + f"{FRASE} numero 2")
    monkeypatch.setattr(modulo.semantica, "embed_query", lambda q, d: blob)
    monkeypatch.setattr(modulo.semantica, "impronta_in_uso", lambda: "finto-1")
    modulo._maybe_reload()
    assert modulo.search_ibrida("x", db="arch", limit=3)["righe"][0]["uuid"] == "u2"
    dopo = modulo.search_ibrida("x", db="arch", limit=3, since="2026-05-13")
    assert dopo["righe"], "le righe dentro la finestra restano"
    assert all(r["ts"] >= "2026-05-13" for r in dopo["righe"])
    prima = modulo.search_ibrida("x", db="arch", limit=3, until="2026-05-11")
    assert [r["uuid"] for r in prima["righe"]] == ["u1"]


@vec
def test_riformulazioni_entrano_nella_stessa_fusione(archivio, monkeypatch):
    """Banco del 30/09 (le lezioni di graphify): una riformulazione porta righe che la
    domanda da sola non mette in cima, ma dentro UNA fusione e lo stesso `limit` — non
    righe in più. La verifica dell'indice conta i candidati una volta sola."""
    modulo, db, tci = archivio
    import costruisci_indice as ci
    ci.costruisci(db, tci.Finto(), ci.Perimetro(tutto=True))
    vettori = {"x": tci.vettore(semantica.PREFISSO_PASSAGGIO + f"{FRASE} numero 2"),
               "y": tci.vettore(semantica.PREFISSO_PASSAGGIO + f"{FRASE} numero 5")}
    monkeypatch.setattr(modulo.semantica, "embed_query", lambda q, d: vettori[q])
    monkeypatch.setattr(modulo.semantica, "impronta_in_uso", lambda: "finto-1")
    modulo._maybe_reload()
    da_sola = modulo.search_ibrida("x", db="arch", limit=2)
    assert da_sola["righe"][0]["uuid"] == "u2"
    assert da_sola["parametri"]["testi"] == 1
    fuse = modulo.search_ibrida("x", db="arch", limit=2, riformulazioni=["y", " ", "X"])
    assert fuse["parametri"]["testi"] == 2, "la vuota e il doppione della domanda si scartano"
    assert len(fuse["righe"]) == 2
    # con limit 3: la domanda da sola non porta u5, la fusione sì — e u4, che sta in
    # alto in tutte e due le liste, sale al secondo posto (l'accordo somma)
    assert "u5" not in [r["uuid"] for r in modulo.search_ibrida("x", db="arch", limit=3)["righe"]]
    fuse3 = modulo.search_ibrida("x", db="arch", limit=3, riformulazioni=["y"])
    assert [r["uuid"] for r in fuse3["righe"]] == ["u2", "u4", "u5"]
    verifica = fuse["indici"][0]["verifica"]
    assert verifica["candidati"] <= 6 and verifica["scartati"] == 0


def test_troppe_riformulazioni_sono_un_errore_detto(archivio):
    modulo, _, _ = archivio
    with pytest.raises(ValueError, match="al massimo 3"):
        modulo.search_ibrida("x", db="arch", riformulazioni=["a", "b", "c", "d"])


@vec
def test_passaggio_sostituisce_lo_snippet_e_ha_un_tetto(archivio, monkeypatch) -> None:
    modulo, db, tci = archivio
    import costruisci_indice as ci
    ci.costruisci(db, tci.Finto(), ci.Perimetro(tutto=True))
    lungo = " ".join(["riempitivo"] * 300) + " il punto cercato sta qui " + " ".join(["coda"] * 300)
    _rw(db, ("UPDATE messages SET content = ? WHERE uuid = 'u2'", (lungo,)))
    blob = tci.vettore(semantica.PREFISSO_PASSAGGIO + f"{FRASE} numero 2")
    monkeypatch.setattr(modulo.semantica, "embed_query", lambda q, d: blob)
    monkeypatch.setattr(modulo.semantica, "impronta_in_uso", lambda: "finto-1")
    modulo._maybe_reload()
    r = modulo.search_ibrida("punto cercato", db="arch", limit=3, passaggio=20)
    riga = next(x for x in r["righe"] if x["uuid"] == "u2")
    assert "punto cercato" in riga["snippet"]
    assert r["parametri"]["passaggio"] == 20
    with pytest.raises(ValueError, match="passaggio"):
        modulo.search_ibrida("punto cercato", db="arch", passaggio=5000)


@vec
def test_passaggio_legge_anche_le_righe_di_strumenti(archivio, monkeypatch) -> None:
    """0.90.1: una riga con `content` vuoto e il testo in `tools` (un comando, una risposta a
    una domanda cliccabile) col passaggio restava SENZA snippet: il 21% delle righe del banco
    grande, appena `passaggio=120` è diventato il default. Ora il testo è `tools`."""
    modulo, db, tci = archivio
    import costruisci_indice as ci
    ci.costruisci(db, tci.Finto(), ci.Perimetro(tutto=True))
    _rw(db, ("UPDATE messages SET content = '', tools = ? WHERE uuid = 'u2'",
             ("Bash {\"command\": \"echo il punto cercato sta nei parametri\"}",)))
    blob = tci.vettore(semantica.PREFISSO_PASSAGGIO + f"{FRASE} numero 2")
    monkeypatch.setattr(modulo.semantica, "embed_query", lambda q, d: blob)
    monkeypatch.setattr(modulo.semantica, "impronta_in_uso", lambda: "finto-1")
    modulo._maybe_reload()
    r = modulo.search_ibrida("punto cercato", db="arch", limit=5, passaggio=20)
    riga = next((x for x in r["righe"] if x["uuid"] == "u2"), None)
    assert riga is not None, "la riga di strumenti deve essere trovata"
    assert "punto cercato" in riga["snippet"], riga["snippet"]


# ── S2 e S3 (05/10/2026): fusione su tutti i DB, e ciò che si perde si dice ────────

@pytest.fixture()
def due_archivi(tmp_path, monkeypatch):
    """Due DB con indice: «aaa» (primo in ordine alfabetico) parla d'altro, «zzz» ha la
    frase cercata. Prima della fusione globale i DB si accodavano in ordine alfabetico."""
    import test_costruisci_indice as tci
    aaa = tci.nuovo_db(tmp_path / "aaa.db", [
        (f"a{i}", "claude-code", f"2026-05-{10 + i:02d}", f"Tutt'altro argomento, senza nessun legame con la frase cercata, numero {i}")
        for i in range(1, 7)])
    zzz = tci.nuovo_db(tmp_path / "zzz.db", [
        (f"z{i}", "claude-code", f"2026-05-{10 + i:02d}", f"{FRASE} numero {i}")
        for i in range(1, 7)])
    for mod in [m for m in list(sys.modules) if m == "app" or m.startswith("app.")]:
        del sys.modules[mod]
    finte = types.ModuleType("app.settings")
    finte.get_settings = lambda: _SettingsFinte(tmp_path)   # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.settings", finte)
    from app import db as modulo
    modulo.reload_registry()
    import costruisci_indice as ci
    for d in (aaa, zzz):
        ci.costruisci(d, tci.Finto(), ci.Perimetro(tutto=True))
    yield modulo, tci


@vec
def test_su_tutti_i_db_vince_il_piu_vicino_non_il_primo_in_ordine(due_archivi, monkeypatch):
    modulo, tci = due_archivi
    blob = tci.vettore(semantica.PREFISSO_PASSAGGIO + f"{FRASE} numero 3")
    monkeypatch.setattr(modulo.semantica, "embed_query", lambda q, d: blob)
    monkeypatch.setattr(modulo.semantica, "impronta_in_uso", lambda: "finto-1")
    modulo._maybe_reload()
    r = modulo.search_ibrida("x", limit=4)
    assert r["righe"][0]["uuid"] == "z3", [x["uuid"] for x in r["righe"]]
    assert r["righe"][0]["db"] == "zzz"
    assert {i["db"] for i in r["indici"]} == {"aaa", "zzz"}, "ogni DB resta dichiarato"
    assert len(r["righe"]) == 4


@vec
def test_un_indice_che_non_risponde_lascia_la_meta_fts_e_lo_dice(archivio, monkeypatch):
    """Prima il DB spariva intero, anche da `indici`: un falso «non c'è»."""
    modulo, db, tci = archivio
    import costruisci_indice as ci
    ci.costruisci(db, tci.Finto(), ci.Perimetro(tutto=True))
    monkeypatch.setattr(modulo.semantica, "embed_query",
                        lambda q, d: tci.vettore(semantica.PREFISSO_PASSAGGIO + q))
    monkeypatch.setattr(modulo.semantica, "impronta_in_uso", lambda: "finto-1")

    def rotto(*a, **k):
        raise sqlite3.OperationalError("no such table: vec.vettori")

    monkeypatch.setattr(modulo.semantica, "knn_insieme", rotto)        # è lei che si chiama
    monkeypatch.setattr(modulo.semantica, "knn_dedup_distanze", rotto)
    monkeypatch.setattr(modulo.semantica, "knn_dedup", rotto)
    _rw(db, ("CREATE VIRTUAL TABLE messages_fts USING fts5(uuid, project, ts, content, "
             "content='messages', content_rowid='rowid')",),
        ("INSERT INTO messages_fts(messages_fts) VALUES ('rebuild')",))
    modulo._maybe_reload()
    r = modulo.search_ibrida("messaggio sintetico abbastanza lungo", db="arch", limit=3)
    assert r["righe"], "la metà full-text c'era e andava restituita"
    assert all(x["origine"] == "fts" for x in r["righe"])
    assert r["saltati"] == [{"db": "arch", "ramo": "vettori",
                             "motivo": "no such table: vec.vettori"}]
    assert [i["db"] for i in r["indici"]] == ["arch"]


@vec
def test_senza_perdite_il_campo_saltati_non_c_e(archivio, monkeypatch):
    modulo, db, tci = archivio
    import costruisci_indice as ci
    ci.costruisci(db, tci.Finto(), ci.Perimetro(tutto=True))
    r = _cerca(modulo, tci, f"{FRASE} numero 2", monkeypatch)
    assert "saltati" not in r, "la forma della risposta normale non cambia"


def test_count_dichiara_il_db_che_non_ha_potuto_leggere(archivio):
    """Un DB senza tabella FTS contava come assente: il totale sembrava completo."""
    modulo, db, tci = archivio
    r = modulo.count("messaggio", db="arch")
    assert r["total"] == 0 and r["per_db"] == {}
    assert r["saltati"][0]["db"] == "arch" and r["saltati"][0]["ramo"] == "fts"


# ── P4 (05/10/2026): lo snippet viene dal pezzo che ha colpito ───────────────
# Prima, per una riga trovata «per senso», lo snippet era l'inizio del messaggio:
# su un messaggio lungo il pezzo che aveva colpito poteva stare 5.000 caratteri più
# in là, e `knn_dedup` buttava via quale fosse. Ora l'indice dice il pezzo (rowid del
# chunk − primo_chunk del registro) e lo snippet si prende da lì, ma solo se il testo
# è ancora quello indicizzato (impronta): se è cambiato, l'inizio e basta.

_INIZIO = "Apertura del messaggio che non c'entra niente con la domanda. " * 30
_CENTRO = "QUI STA IL PEZZO GIUSTO sulla memoria del server e il tetto di RAM. " * 25


def _lungo(tmp_path, monkeypatch):
    import test_costruisci_indice as tci
    import costruisci_indice as ci
    testo = _INIZIO + _CENTRO
    db = tci.nuovo_db(tmp_path / "arch.db", [("lungo", "claude-code", "2026-05-10", testo)])
    for mod in [m for m in list(sys.modules) if m == "app" or m.startswith("app.")]:
        del sys.modules[mod]
    finte = types.ModuleType("app.settings")
    finte.get_settings = lambda: _SettingsFinte(tmp_path)   # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.settings", finte)
    from app import db as modulo
    modulo.reload_registry()
    ci.costruisci(db, tci.Finto(), ci.Perimetro(tutto=True))
    ps = ci.pezzi(testo)
    k = next(i for i, p in enumerate(ps) if "PEZZO GIUSTO" in p and i > 0)
    blob = tci.vettore(semantica.PREFISSO_PASSAGGIO + ps[k])
    monkeypatch.setattr(modulo.semantica, "embed_query", lambda q, d: blob)
    monkeypatch.setattr(modulo.semantica, "impronta_in_uso", lambda: "finto-1")
    return modulo, db, k


@vec
def test_lo_snippet_viene_dal_pezzo_che_ha_colpito(tmp_path, monkeypatch):
    modulo, db, k = _lungo(tmp_path, monkeypatch)
    r = modulo.search_ibrida("memoria del server", db="arch", limit=3)
    riga = next(x for x in r["righe"] if x["uuid"] == "lungo")
    assert riga["pezzo"] == k
    assert "PEZZO GIUSTO" in riga["snippet"]
    assert not riga["snippet"].startswith("Apertura")


@vec
def test_testo_cambiato_dopo_l_indice_torna_all_inizio(tmp_path, monkeypatch):
    modulo, db, k = _lungo(tmp_path, monkeypatch)
    _rw(db, ("UPDATE messages SET content = content || ' aggiunta' WHERE uuid='lungo'",))
    modulo._maybe_reload()
    r = modulo.search_ibrida("memoria del server", db="arch", limit=3)
    riga = next(x for x in r["righe"] if x["uuid"] == "lungo")
    assert "pezzo" not in riga
    assert riga["snippet"].startswith("Apertura")


# ── 0.91.0 (16/10/2026): le copie di testo e il minimo di candidati, dal banco grande ─────

@vec
def test_le_copie_di_testo_si_contano_e_non_occupano_posti(archivio, monkeypatch) -> None:
    """Tre righe con lo stesso testo (un prompt incollato tre volte): ne resta una, e dice
    `copie: 2` con i loro uuid. I posti liberati vanno a righe con un testo diverso."""
    modulo, db, tci = archivio
    import costruisci_indice as ci
    _rw(db, ("UPDATE messages SET content = ? WHERE uuid IN ('u2', 'u3', 'u4')",
             (f"{FRASE} numero 2",)))
    ci.costruisci(db, tci.Finto(), ci.Perimetro(tutto=True))
    r = _cerca(modulo, tci, f"{FRASE} numero 2", monkeypatch)
    uuid = [x["uuid"] for x in r["righe"]]
    copie = [x for x in r["righe"] if x["uuid"] in ("u2", "u3", "u4")]
    assert len(copie) == 1, uuid
    assert copie[0]["copie"] == 2 and len(copie[0]["copie_uuid"]) == 2
    assert len(r["righe"]) == 3, "i posti liberati vanno ad altre righe"


@vec
def test_i_candidati_non_scendono_sotto_il_minimo(archivio, monkeypatch) -> None:
    """Con `limit=3` il ramo full-text chiede comunque CANDIDATI_MIN × 3 righe: con pochi
    candidati la RRF non vede chi sta a metà di tutte e due le liste (banco grande, +0,014)."""
    modulo, db, tci = archivio
    import costruisci_indice as ci
    ci.costruisci(db, tci.Finto(), ci.Perimetro(tutto=True))
    chiesti = []
    vero = modulo.fts.search_conn
    monkeypatch.setattr(modulo.fts, "search_conn",
                        lambda conn, q, **kw: chiesti.append(kw.get("limit")) or vero(conn, q, **kw))
    blob = tci.vettore(semantica.PREFISSO_PASSAGGIO + f"{FRASE} numero 2")
    monkeypatch.setattr(modulo.semantica, "embed_query", lambda q, d: blob)
    monkeypatch.setattr(modulo.semantica, "impronta_in_uso", lambda: "finto-1")
    modulo._maybe_reload()
    modulo.search_ibrida("messaggio sintetico abbastanza lungo", db="arch", limit=3)
    assert chiesti and min(chiesti) >= modulo.CANDIDATI_MIN * 3, chiesti


@vec
def test_con_molte_copie_tornano_comunque_limit_righe(archivio, monkeypatch) -> None:
    """0.91.1: cinque righe su sei con lo stesso testo e `limit=2`: la 0.91.0 guardava una riserva
    fissa di 2×limit e tornava UNA riga sola. Si scorre la fusione finché ci sono `limit` testi
    diversi."""
    modulo, db, tci = archivio
    import costruisci_indice as ci
    _rw(db, ("UPDATE messages SET content = ? WHERE uuid IN ('u1', 'u2', 'u3', 'u4', 'u5')",
             (f"{FRASE} numero 2",)))
    ci.costruisci(db, tci.Finto(), ci.Perimetro(tutto=True))
    blob = tci.vettore(semantica.PREFISSO_PASSAGGIO + f"{FRASE} numero 2")
    monkeypatch.setattr(modulo.semantica, "embed_query", lambda q, d: blob)
    monkeypatch.setattr(modulo.semantica, "impronta_in_uso", lambda: "finto-1")
    modulo._maybe_reload()
    r = modulo.search_ibrida("x", db="arch", limit=2)
    assert len(r["righe"]) == 2, [x["uuid"] for x in r["righe"]]
    assert r["righe"][0].get("copie") == 4
    assert r["righe"][1]["uuid"] == "u6"


# ── i rami che nessuna prova percorreva (24/11/2026, prima di spezzare search_ibrida) ──
# Misurati con la copertura per rami: 13 su 82 non erano mai stati eseguiti. Si scrivono
# PRIMA di toccare la funzione: una funzione da 55 non si spezza alla cieca.

def _pronto(archivio, monkeypatch):
    """L'archivio con l'indice costruito e una domanda che «vale» il messaggio 2."""
    modulo, db, tci = archivio
    import costruisci_indice as ci
    ci.costruisci(db, tci.Finto(), ci.Perimetro(tutto=True))
    blob = tci.vettore(semantica.PREFISSO_PASSAGGIO + f"{FRASE} numero 2")
    monkeypatch.setattr(modulo.semantica, "embed_query", lambda q, d: blob)
    monkeypatch.setattr(modulo.semantica, "impronta_in_uso", lambda: "finto-1")
    modulo._maybe_reload()
    return modulo, db, tci


def _con_fts(db: Path) -> None:
    _rw(db, ("CREATE VIRTUAL TABLE messages_fts USING fts5(uuid, project, ts, content, "
             "content='messages', content_rowid='rowid')",),
        ("INSERT INTO messages_fts(messages_fts) VALUES ('rebuild')",))


def _orologio(monkeypatch, modulo, passo: float) -> None:
    stato = {"t": 1000.0}

    def adesso() -> float:
        stato["t"] += passo
        return stato["t"]
    monkeypatch.setattr(modulo, "_adesso", adesso)


@vec
def test_un_db_sparito_dal_registro_o_sporco_va_in_saltati(archivio, monkeypatch):
    modulo, _, _ = _pronto(archivio, monkeypatch)

    def sparito(name, idx):
        raise KeyError(name)
    monkeypatch.setattr(modulo, "_open_con_indice", sparito)
    r = modulo.search_ibrida("x", db="arch", limit=3)
    assert r["righe"] == [] and r["indici"] == []
    assert r["saltati"] == [{"db": "arch", "ramo": "db", "motivo": "non più nel registro"}]
    assert "parziale" not in r, "parziale è solo del budget"

    def sporco(name, idx):
        raise modulo.ArchivioSporco("journal caldo")
    monkeypatch.setattr(modulo, "_open_con_indice", sporco)
    r = modulo.search_ibrida("x", db="arch", limit=3)
    assert r["righe"] == [] and [(s["db"], s["ramo"]) for s in r["saltati"]] == [("arch", "db")]


@vec
def test_il_budget_che_finisce_fra_due_testi_tiene_cio_che_c_e(archivio, monkeypatch):
    """Le letture dell'orologio: nascita del budget, inizio del DB, prima dei vicini del
    primo testo, inizio del secondo testo. Con 40 s e 15 s a lettura finisce alla quarta."""
    modulo, _, _ = _pronto(archivio, monkeypatch)
    monkeypatch.setattr(modulo, "BUDGET_IBRIDA_S", 40.0)
    _orologio(monkeypatch, modulo, 15.0)
    monkeypatch.setattr(modulo.semantica, "knn_insieme", lambda *a, **k: None)     # una domanda per volta, come con una vec0 ignota
    r = modulo.search_ibrida("x", db="arch", limit=3, riformulazioni=["y"])
    assert r["righe"] and r["righe"][0]["uuid"] == "u2", "il primo testo aveva già risposto"
    assert r["parziale"] is True
    assert [(s["db"], s["ramo"]) for s in r["saltati"]] == [("arch", "budget")]
    assert "a metà di" in r["saltati"][0]["motivo"]
    assert [i["db"] for i in r["indici"]] == ["arch"], "il DB resta dichiarato"


@vec
def test_il_ramo_fts_rotto_su_due_testi_si_dice_una_volta_sola(archivio, monkeypatch):
    modulo, _, _ = _pronto(archivio, monkeypatch)

    def rotta(*a, **k):
        raise modulo.FtsSyntaxError("espressione non valida")
    monkeypatch.setattr(modulo.fts, "search_conn", rotta)
    r = modulo.search_ibrida("memoria piano", db="arch", limit=3,
                             riformulazioni=["ricordo progetto"])
    assert r["saltati"] == [{"db": "arch", "ramo": "fts", "motivo": "espressione non valida"}]
    assert r["righe"] and all(x["origine"] == "vettori" for x in r["righe"])


@vec
def test_indice_rotto_al_primo_testo_il_secondo_non_ritenta_i_vicini(archivio, monkeypatch):
    modulo, db, _ = _pronto(archivio, monkeypatch)
    _con_fts(db)
    modulo._maybe_reload()
    chiamate = []

    def rotto(*a, **k):
        chiamate.append(1)
        raise sqlite3.OperationalError("no such table: vec.vettori")
    monkeypatch.setattr(modulo.semantica, "knn_pezzi", rotto)
    monkeypatch.setattr(modulo.semantica, "knn_insieme", rotto)         # con più testi si chiama lei
    r = modulo.search_ibrida("messaggio sintetico abbastanza", db="arch", limit=3,
                             riformulazioni=["indice vettoriale lungo"])
    assert len(chiamate) == 1, "dopo il guasto i vicini non si richiedono per ogni testo"
    assert [(s["db"], s["ramo"]) for s in r["saltati"]] == [("arch", "vettori")]
    assert r["righe"] and all(x["origine"] == "fts" for x in r["righe"])
    assert r["indici"][0]["messaggi_indicizzati"] == "?", "di un indice rotto non si legge il meta"


@vec
def test_nessun_vicino_non_e_un_errore(archivio, monkeypatch):
    modulo, _, _ = _pronto(archivio, monkeypatch)
    monkeypatch.setattr(modulo.semantica, "knn_insieme", lambda conn, blobs, **k: [[] for _ in blobs])
    r = modulo.search_ibrida("x", db="arch", limit=3)
    assert r["righe"] == [] and "saltati" not in r
    assert r["indici"][0]["verifica"]["candidati"] == 0


@vec
def test_i_vicini_interrotti_dal_budget_sono_budget_non_guasto(archivio, monkeypatch):
    """Orologio: nascita, inizio del DB, prima dei vicini (ancora dentro), poi dentro
    l'eccezione (fuori): l'interruzione è del budget, non dell'indice."""
    modulo, _, _ = _pronto(archivio, monkeypatch)
    monkeypatch.setattr(modulo, "BUDGET_IBRIDA_S", 40.0)
    _orologio(monkeypatch, modulo, 15.0)

    def interrotto(*a, **k):
        raise sqlite3.OperationalError("interrupted")
    monkeypatch.setattr(modulo.semantica, "knn_insieme", interrotto)
    r = modulo.search_ibrida("x", db="arch", limit=3)
    assert [(s["db"], s["ramo"]) for s in r["saltati"]] == [("arch", "budget")]
    assert "prima di" in r["saltati"][0]["motivo"] and r["parziale"] is True


@vec
def test_il_meta_dell_indice_che_non_si_legge_diventa_punti_di_domanda(archivio, monkeypatch):
    modulo, db, _ = _pronto(archivio, monkeypatch)
    # la scheda non c'è, come in un indice del POC: vale l'impronta di prima delle impronte
    _rw(semantica.percorso_indice(db), ("DROP TABLE indice_meta",))
    monkeypatch.setattr(modulo.semantica, "impronta_in_uso", lambda: A_MANO)
    modulo.reload_registry()
    r = modulo.search_ibrida("x", db="arch", limit=3)
    i = r["indici"][0]
    assert (i["messaggi_indicizzati"], i["modello"], i["generato"]) == ("?", "?", "?")
    assert i["perimetro"] == "non dichiarato"
    assert r["righe"][0]["uuid"] == "u2", "la ricerca non dipende dal meta"


@vec
def test_lo_stesso_uuid_in_due_db_esce_una_volta_con_anche_in(tmp_path, monkeypatch):
    import test_costruisci_indice as tci
    righe = [(f"u{i}", "claude-code", f"2026-05-{10 + i:02d}", f"{FRASE} numero {i}")
             for i in range(1, 5)]
    primo = tci.nuovo_db(tmp_path / "bundle.db", righe)
    secondo = tci.nuovo_db(tmp_path / "foto.db", righe)
    for mod in [m for m in list(sys.modules) if m == "app" or m.startswith("app.")]:
        del sys.modules[mod]
    finte = types.ModuleType("app.settings")
    finte.get_settings = lambda: _SettingsFinte(tmp_path)   # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.settings", finte)
    from app import db as modulo
    modulo.reload_registry()
    import costruisci_indice as ci
    for d in (primo, secondo):
        ci.costruisci(d, tci.Finto(), ci.Perimetro(tutto=True))
    blob = tci.vettore(semantica.PREFISSO_PASSAGGIO + f"{FRASE} numero 2")
    monkeypatch.setattr(modulo.semantica, "embed_query", lambda q, d: blob)
    monkeypatch.setattr(modulo.semantica, "impronta_in_uso", lambda: "finto-1")
    modulo._maybe_reload()
    r = modulo.search_ibrida("x", limit=4)
    uuid = [x["uuid"] for x in r["righe"]]
    assert sorted(uuid) == ["u1", "u2", "u3", "u4"], "ogni uuid una volta sola"
    for x in r["righe"]:
        assert {x["db"], *x["anche_in"]} == {"bundle", "foto"}, x


@vec
def test_col_passaggio_una_riga_senza_testo_tiene_lo_snippet_che_aveva(archivio, monkeypatch):
    modulo, db, _ = _pronto(archivio, monkeypatch)
    _rw(db, ("UPDATE messages SET content = '', tools = '' WHERE uuid = 'u2'",))
    modulo._maybe_reload()
    r = modulo.search_ibrida("x", db="arch", limit=6, passaggio=20)
    riga = next(x for x in r["righe"] if x["uuid"] == "u2")
    assert riga["snippet"] == "", "non c'è testo da cui prendere il passaggio"
    assert any(x["snippet"] for x in r["righe"] if x["uuid"] != "u2")


# ── una lettura sola dell'indice per tutte le formulazioni (02/01/2027) ─────────

def _tanti_con_buchi(archivio, quanti=1_300):
    """Più di un blocco da 1.024 vettori, messaggi da più pezzi, e dei posti vuoti lasciati da chi è stato tolto."""
    import random

    import sqlite_vec
    modulo, db, tci = archivio
    import costruisci_indice as ci
    caso = random.Random(4)
    _rw(db, ("DELETE FROM messages",), *[
        ("INSERT INTO messages(uuid, project, ts, content, tools, attachments) VALUES (?,?,?,?,?,?)",
         (f"m{i}", "p", "2026-05-12", " ".join(f"{FRASE} {i} {caso.random()}" for _ in range(40 if i % 50 == 0 else 1)), "", ""))
        for i in range(quanti)])
    ci.costruisci(db, tci.Finto(), ci.Perimetro(tutto=True))
    c = sqlite3.connect(semantica.percorso_indice(db))
    c.enable_load_extension(True)
    sqlite_vec.load(c)
    c.executemany(f"DELETE FROM {semantica.TABELLA} WHERE rowid = ?",
                  [(r,) for r, in c.execute(f"SELECT rowid FROM {semantica.TABELLA}").fetchall()[::9]])
    c.commit()
    c.close()
    modulo._maybe_reload()
    return modulo, modulo._open_con_indice("arch", semantica.percorso_indice(db)), tci


@vec
def test_una_lettura_sola_trova_gli_stessi_vicini_della_vec0(archivio):
    _, conn, tci = _tanti_con_buchi(archivio)
    assert conn.execute(f"SELECT count(*) FROM vec.{semantica.TABELLA}_chunks").fetchone()[0] > 1
    blobs = [tci.vettore(f"domanda {k}") for k in range(4)]
    chieste: list[str] = []
    conn.set_trace_callback(chieste.append)
    semantica.knn_insieme(conn, blobs, topn=40)
    conn.set_trace_callback(None)
    (blocchi,) = [q for q in chieste if "_vector_chunks00 v" in q]
    piano = " ".join(r[3] for r in conn.execute("EXPLAIN QUERY PLAN " + blocchi))
    assert "TEMP" not in piano, f"ordinare i blocchi vuole un file temporaneo grande come l'indice: {piano}"
    for topn in (40, 400):
        insieme = semantica.knn_insieme(conn, blobs, topn=topn)
        for blob, a in zip(blobs, insieme, strict=True):
            b = semantica.knn_pezzi(conn, blob, topn=topn)
            # a parità di distanza l'ordine della vec0 non è promesso: si confrontano le distanze in fila e chi c'è dentro
            assert all(abs(x - y) < 1e-5 for (_, x, _), (_, y, _) in zip(a, b, strict=True))
            lontano = b[-1][1] - 1e-5
            assert {(m, p) for m, d, p in a if d < lontano} == {(m, p) for m, d, p in b if d < lontano}


@vec
def test_con_le_riformulazioni_l_indice_si_legge_una_volta(archivio, monkeypatch):
    modulo, _, tci = _tanti_con_buchi(archivio, 300)
    sem = modulo.semantica
    monkeypatch.setattr(sem, "embed_query", lambda t, d: tci.vettore(t))
    monkeypatch.setattr(sem, "impronta_in_uso", lambda: None)
    monkeypatch.setattr(sem, "altro_spazio", lambda m, i: None)
    lette = {"una": 0, "insieme": 0}
    for nome, f in (("una", "knn_pezzi"), ("insieme", "knn_insieme")):
        vera = getattr(sem, f)
        monkeypatch.setattr(sem, f, lambda *a, _v=vera, _n=nome, **k: (lette.__setitem__(_n, lette[_n] + 1), _v(*a, **k))[1])
    con = modulo.search_ibrida("zzz", db="arch", limit=10, riformulazioni=["yyy", "xxx"])
    assert lette == {"una": 0, "insieme": 1}
    modulo.search_ibrida("zzz", db="arch", limit=10)
    assert lette == {"una": 0, "insieme": 2}, "anche una domanda sola: la lettura a blocchi si può fermare, la vec0 no"
    # e se i blocchi non sono quelli che conosco: una domanda per volta, stessa risposta
    monkeypatch.setattr(sem, "knn_insieme", lambda *a, **k: None)
    senza = modulo.search_ibrida("zzz", db="arch", limit=10, riformulazioni=["yyy", "xxx"])
    assert lette["una"] == 3 and [r["uuid"] for r in con["righe"]] == [r["uuid"] for r in senza["righe"]] and con["righe"]


@vec
@pytest.mark.parametrize("guasto", ["DROP TABLE {t}_vector_chunks00", "UPDATE {t}_chunks SET validity = x'00'",
                                    "UPDATE {t}_vector_chunks00 SET vectors = x'00'"])
def test_blocchi_di_una_forma_sconosciuta_si_lasciano_alla_vec0(tmp_path, guasto):
    c = sqlite3.connect(":memory:")
    c.execute("ATTACH ':memory:' AS vec")
    t = f"vec.{semantica.TABELLA}"
    c.execute(f"CREATE TABLE {t}_chunks(chunk_id INTEGER PRIMARY KEY, size INT, validity BLOB, rowids BLOB)")
    c.execute(f"CREATE TABLE {t}_vector_chunks00(rowid INTEGER PRIMARY KEY, vectors BLOB)")
    c.execute(f"INSERT INTO {t}_chunks VALUES (1, 1024, zeroblob(128), zeroblob(8192))")
    c.execute(f"INSERT INTO {t}_vector_chunks00 VALUES (1, zeroblob({1024 * 384 * 4}))")
    assert semantica.knn_insieme(c, [b"\x00" * 1536] * 2, topn=5) == [[], []]       # la forma giusta, tutta vuota
    c.execute(guasto.format(t=t))
    assert semantica.knn_insieme(c, [b"\x00" * 1536] * 2, topn=5) is None


@vec
def test_a_tempo_finito_i_vicini_gia_trovati_non_si_buttano(archivio, monkeypatch):
    modulo, _, tci = _tanti_con_buchi(archivio, 300)
    sem = modulo.semantica
    monkeypatch.setattr(sem, "embed_query", lambda t, d: tci.vettore(t))
    monkeypatch.setattr(sem, "altro_spazio", lambda m, i: None)
    finito = {"ora": False}
    vera = sem.knn_insieme
    monkeypatch.setattr(sem, "knn_insieme", lambda *a, **k: (vera(*a, **k), finito.__setitem__("ora", True))[0])
    monkeypatch.setattr(modulo, "_PASSI_HANDLER", 1)        # così anche la lettura più corta se ne accorge
    monkeypatch.setattr(modulo._Budget, "finito", lambda self: finito["ora"])
    monkeypatch.setattr(modulo._Budget, "_gestore", lambda self: int(finito["ora"]))
    viste = []
    accogli = modulo._ibrida_accogli_vicini
    monkeypatch.setattr(modulo, "_ibrida_accogli_vicini", lambda r, d, i, *a: (viste.append(i), accogli(r, d, i, *a))[1])
    r = modulo.search_ibrida("zzz", db="arch", limit=10, riformulazioni=["yyy", "xxx"])
    assert {1, 2} <= set(viste) and r["righe"] and r["parziale"] is True


# ── la prima ricerca dopo un riavvio (02/01/2027, misurata dalla Madre) ─────────

@vec
def test_i_vettori_scaldati_all_avvio_servono_alla_prima_ricerca(archivio, monkeypatch):
    modulo, db, umani = _pochi_umani(archivio, monkeypatch)
    sem = modulo.semantica
    monkeypatch.setattr(sem, "_VETTORI", {})
    modulo.riscalda_vettori()
    (pronti,) = sem._VETTORI.values()
    assert len(pronti[0]) == len(umani) == 5
    # un'altra connessione, come quella del thread di una ricerca: non rifà nemmeno l'elenco dei pezzi
    monkeypatch.setattr(sem, "pezzi_di_chi", lambda *a, **k: pytest.fail("l'elenco non serviva"))
    r = modulo.search_ibrida("zzz", db="arch", limit=3, speaker="human")
    assert r["righe"] and {x["speaker"] for x in r["righe"]} == {"human"}


@vec
def test_all_avvio_non_si_scalda_un_riservato_e_un_guasto_non_ferma_gli_altri(archivio, monkeypatch):
    modulo, _, _ = _pochi_umani(archivio, monkeypatch)
    aperti = []
    monkeypatch.setattr(modulo, "_ibrida_bersagli", lambda db, ruoli: (aperti.append((db, ruoli)) or
                                                                      {"rotto": Path("/x"), "senza": None, "arch": Path("/y")}, []))

    def apri(name, idx):
        aperti.append(name)
        raise sqlite3.DatabaseError("rotto")
    monkeypatch.setattr(modulo, "_open_con_indice", apri)
    modulo.riscalda_vettori()
    assert aperti == [("", ""), "rotto", "arch"], "il perimetro di default, che i riservati non li contiene"


def test_gli_archivi_piu_grandi_si_guardano_per_primi(monkeypatch, tmp_path):
    from app import db as modulo
    indici = {}
    for nome, peso in (("a", 10), ("b", 5_000), ("c", 300)):
        indici[nome] = tmp_path / f"{nome}.vec.db"
        indici[nome].write_bytes(b"x" * peso)
    indici["d"] = tmp_path / "sparito.vec.db"
    monkeypatch.setattr(modulo, "_indici_disponibili", lambda: indici)
    monkeypatch.setattr(modulo, "_perimetro", lambda db, ruoli: (["a", "b", "c", "d", "senza"], []))
    assert list(modulo._ibrida_bersagli("", "")[0]) == ["b", "c", "a", "d", "senza"]


@vec
def test_la_lettura_dell_indice_si_ferma_a_meta(archivio):
    """La vec0 non si ferma: una ricerca su un indice grande finiva 8 secondi oltre il limite, e il gateway chiude a 60."""
    _, conn, tci = _tanti_con_buchi(archivio)
    blocchi = conn.execute(f"SELECT count(*) FROM vec.{semantica.TABELLA}_chunks").fetchone()[0]
    guardate: list[int] = []
    with pytest.raises(sqlite3.OperationalError, match="interrupted"):
        semantica.knn_insieme(conn, [tci.vettore("x")], topn=5, basta=lambda: guardate.append(1) or len(guardate) == 2)
    assert len(guardate) == 2 <= blocchi


@vec
def test_a_tempo_finito_dentro_l_indice_resta_la_meta_per_parole(archivio, monkeypatch):
    modulo, db, _ = _pronto(archivio, monkeypatch)
    _con_fts(db)
    modulo._maybe_reload()
    finito = {"ora": False}
    vera = modulo.semantica._distanze_dai_blocchi

    def a_meta(*a):
        finito["ora"] = True
        return vera(*a)
    monkeypatch.setattr(modulo.semantica, "_distanze_dai_blocchi", a_meta)
    monkeypatch.setattr(modulo._Budget, "finito", lambda self: finito["ora"])
    r = modulo.search_ibrida("messaggio sintetico abbastanza", db="arch", limit=3)
    assert r["righe"] and {x["origine"] for x in r["righe"]} == {"fts"}
    assert [(s["db"], s["ramo"]) for s in r["saltati"]] == [("arch", "budget")] and r["parziale"] is True


def test_senza_numpy_si_torna_alla_vec0(monkeypatch):
    monkeypatch.setitem(sys.modules, "numpy", None)
    assert semantica.knn_insieme(None, [b""], topn=5) is None
