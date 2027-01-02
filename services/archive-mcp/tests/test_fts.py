"""Test della logica FTS pura (stdlib-only, offline).

fts.py non importa settings/MCP: lo carico come modulo singolo, come i test
stdlib del gateway (archive_indexer, miniapp_core)."""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import fts  # noqa: E402

_SCHEMA = """
CREATE TABLE messages(uuid TEXT PRIMARY KEY, project, ts, content);
CREATE VIRTUAL TABLE messages_fts USING fts5(
    uuid, project, ts, content, content='messages', content_rowid='rowid');
"""


def _db(rows):
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    conn.executemany(
        "INSERT INTO messages(uuid, project, ts, content) VALUES (?,?,?,?)", rows)
    conn.execute("INSERT INTO messages_fts(messages_fts) VALUES ('rebuild')")
    conn.commit()
    return conn


_ROWS = [
    ("u1", "chatA", "2026-01-01T10:00:00Z", "parliamo di flutter e dart"),
    ("u2", "chatA", "2026-01-02T10:00:00Z", "errore nel gateway con flutter-elinux"),
    ("u3", "chatB", "2026-03-01T10:00:00Z", "vps1777 e il notebook nb_list"),
    ("u4", "chatB", "2026-03-02T10:00:00Z", "ancora flutter, terzo messaggio"),
]


# ── sanitize ──────────────────────────────────────────────────────────────

def test_sanitize_quota_speciali():
    assert fts.sanitize_query("flutter-elinux") == '"flutter-elinux"'
    assert fts.sanitize_query("0.7.9") == '"0.7.9"'
    assert fts.sanitize_query("github.com") == '"github.com"'
    assert fts.sanitize_query("l'archivio") == '"l\'archivio"'


def test_sanitize_preserva_operatori_frasi_prefissi():
    assert fts.sanitize_query('dart OR flutter') == 'dart OR flutter'
    assert fts.sanitize_query('"exact phrase"') == '"exact phrase"'
    assert fts.sanitize_query('dart AND "una frase"') == 'dart AND "una frase"'
    assert fts.sanitize_query('palant*') == 'palant*'
    assert fts.sanitize_query('nb_list') == 'nb_list'          # underscore è word-char
    assert fts.sanitize_query('perché') == 'perché'            # accento preservato


def test_sanitize_conservativa_su_sintassi_avanzata():
    # con NEAR / parentesi / column-filter la query resta INVARIATA (quotarla
    # ne romperebbe la semantica); il fallback raw di search fa il resto
    assert fts.sanitize_query('(dart OR flutter)') == '(dart OR flutter)'
    assert fts.sanitize_query('NEAR(flutter dart, 5)') == 'NEAR(flutter dart, 5)'
    assert fts.sanitize_query('project:chatA') == 'project:chatA'


def test_sanitize_raddoppia_apici_interni():
    # un doppio apice dentro il token va escapato (raddoppiato) dentro le virgolette
    assert fts.sanitize_query('a"b') == '"a""b"'


# ── search: match e sintassi ────────────────────────────────────────────────

def test_search_match_base():
    conn = _db(_ROWS)
    out = fts.search_conn(conn, "dart")
    ids = {r["uuid"] for r in out}
    assert ids == {"u1"}
    assert out[0]["snippet"] and "db" not in out[0]  # db lo aggiunge db.py


def test_search_zero_risultati_non_solleva():
    conn = _db(_ROWS)
    assert fts.search_conn(conn, "inesistente") == []


def test_search_syntax_error_solleva_parlante():
    conn = _db(_ROWS)
    # column filter su colonna inesistente → OperationalError deterministico;
    # raw=True così la sanitizzazione non lo "salva" e il ramo d'errore si esercita
    with pytest.raises(fts.FtsSyntaxError) as ei:
        fts.search_conn(conn, "nonesistecol:foo", raw=True)
    assert "MAIUSCOLO" in str(ei.value)  # il messaggio spiega come correggere


def test_search_smart_trova_termine_con_trattino():
    conn = _db(_ROWS)
    # smart (default): 'flutter-elinux' viene quotato → trova u2
    out = fts.search_conn(conn, "flutter-elinux")
    assert {r["uuid"] for r in out} == {"u2"}


def test_search_smart_fallback_non_rompe_query_raw_valida():
    conn = _db(_ROWS)
    # una query FTS legittima con NEAR deve funzionare in smart-mode (fallback)
    out = fts.search_conn(conn, "NEAR(flutter dart, 5)")
    assert {r["uuid"] for r in out} == {"u1"}


# ── sort / filtri ───────────────────────────────────────────────────────────

def test_search_sort_newest_oldest():
    conn = _db(_ROWS)
    newest = fts.search_conn(conn, "flutter", sort="newest")
    assert [r["uuid"] for r in newest] == ["u4", "u2", "u1"]
    oldest = fts.search_conn(conn, "flutter", sort="oldest")
    assert [r["uuid"] for r in oldest] == ["u1", "u2", "u4"]


def test_search_filtro_since_until():
    conn = _db(_ROWS)
    # solo u4 (2026-03-02) ha 'flutter' dopo il 2026-02-01; u1/u2 sono a gennaio
    assert {r["uuid"] for r in fts.search_conn(conn, "flutter", since="2026-02-01")} == {"u4"}
    # until esclude u4, restano i due di gennaio
    out = fts.search_conn(conn, "flutter", until="2026-02-01")
    assert {r["uuid"] for r in out} == {"u1", "u2"}


def test_search_filtro_project():
    conn = _db(_ROWS)
    out = fts.search_conn(conn, "flutter", project="chatB")
    assert {r["uuid"] for r in out} == {"u4"}


def test_search_snippet_tokens():
    conn = _db(_ROWS)
    out = fts.search_conn(conn, "gateway", snippet_tokens=64)
    assert out and "«gateway»" in out[0]["snippet"]


# ── count ─────────────────────────────────────────────────────────────────

def test_count():
    conn = _db(_ROWS)
    assert fts.count_conn(conn, "flutter") == 3
    assert fts.count_conn(conn, "flutter", project="chatB") == 1
    assert fts.count_conn(conn, "inesistente") == 0


def test_count_syntax_error():
    conn = _db(_ROWS)
    with pytest.raises(fts.FtsSyntaxError):
        fts.count_conn(conn, "nonesistecol:foo", raw=True)


# ── canary termini collassati (la causa dell'11/07) ──────────────────────────

_SCHEMA_TOK = """
CREATE TABLE messages(uuid TEXT PRIMARY KEY, project, ts, content);
CREATE VIRTUAL TABLE messages_fts USING fts5(
    uuid, project, ts, content, content='messages', content_rowid='rowid',
    tokenize="unicode61 tokenchars '+#'");
"""

# righe scelte apposta per il collasso: `C++`/`C#`/`g++` reali + tante `C` isolate
# (coordinate, gradi, copyright) su cui il termine collassa se `+ #` sono separatori
_ROWS_CPP = [
    ("c1", "p", "2026-01-01T10:00:00Z", "adoro programmare in C++ ogni giorno"),
    ("c2", "p", "2026-01-02T10:00:00Z", "il backend è scritto in C#"),
    ("c3", "p", "2026-01-03T10:00:00Z", "coordinate del path 219.54 C 106.20"),
    ("c4", "p", "2026-01-04T10:00:00Z", "16 gradi C sotto quando non ci sei"),
    ("c5", "p", "2026-01-05T10:00:00Z", "compilo con g++ e ottimizzo"),
]


def _db_tok(rows):
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA_TOK)
    conn.executemany(
        "INSERT INTO messages(uuid, project, ts, content) VALUES (?,?,?,?)", rows)
    conn.execute("INSERT INTO messages_fts(messages_fts) VALUES ('rebuild')")
    conn.commit()
    return conn


def test_collapse_candidates_statica():
    # trovati: il suffisso + # sparisce → un solo token più corto
    assert fts.collapse_candidates("C++") == [("C++", "C")]
    assert fts.collapse_candidates("C#") == [("C#", "C")]
    assert fts.collapse_candidates("g++") == [("g++", "g")]
    assert fts.collapse_candidates(".NET") == [(".NET", "NET")]
    # NON candidati: due token veri (frase, la regge il quoting), prefisso, parole
    assert fts.collapse_candidates("node.js") == []       # separatore IN MEZZO
    assert fts.collapse_candidates("flutter-elinux") == []
    assert fts.collapse_candidates("palant*") == []        # prefisso FTS voluto
    assert fts.collapse_candidates("A*") == []
    assert fts.collapse_candidates("flutter") == []
    # query strutturata: non ci mette becco
    assert fts.collapse_candidates("NEAR(a b, 3)") == []


def test_collapse_warning_su_db_default():
    # DB come i vivi (senza tokenchars): C++ collassa su C → deve AVVISARE
    conn = _db(_ROWS_CPP)
    # prova il difetto nudo: per l'indice default C++ == C == C#
    assert fts.count_conn(conn, "C++") == fts.count_conn(conn, "C")
    warns = fts.collapse_warnings_conn(conn, "C++")
    assert len(warns) == 1
    assert 'collassato su "C"' in warns[0]


def test_avviso_nomina_i_caratteri_VERI_del_termine():
    """L'avviso deve dire quali caratteri sono spariti IN QUESTO termine.

    🔴 Nasce da un difetto vero (b82df434, 17/08, misurando sui DB vivi): il messaggio
       diceva «il tokenizer non indicizza i caratteri +/#» **anche per `.NET`**, dove a
       sparire è il punto. Giusto nel verdetto, sbagliato nella causa — e un avviso
       sbagliato nella causa manda a cercare il difetto dove non è.
    ⭐ La logica era già generale (`collapse_candidates` spezza su `\\w+`): l'elenco a
       mano era la sola parte del meccanismo che ne sapeva meno del meccanismo.
    """
    conn = _db(_ROWS_CPP)
    w_cpp = fts.collapse_warnings_conn(conn, "C++")
    assert w_cpp and "«++»" in w_cpp[0], (
        f"per C++ l'avviso deve nominare «++», invece dice: {w_cpp}")
    # e NON deve nominare caratteri che in questo termine non ci sono
    assert "#" not in w_cpp[0], (
        "l'avviso nomina «#» su un termine che non lo contiene: è l'elenco a memoria "
        "che questo test esiste per impedire")


def test_collapse_no_warning_con_tokenchars():
    # DB ricostruito col fix: C++ è un token vero → NIENTE avviso (auto-taratura)
    conn = _db_tok(_ROWS_CPP)
    assert fts.count_conn(conn, "C++") < fts.count_conn(conn, "C")  # distinti
    assert fts.collapse_warnings_conn(conn, "C++") == []
    assert fts.collapse_warnings_conn(conn, "C#") == []


def test_tokenchars_separa_i_termini():
    # il cuore del fix all'INDICE: senza, C++/C#/C sono lo stesso token
    default = _db(_ROWS_CPP)
    assert fts.count_conn(default, "C++") == fts.count_conn(default, "C#")  # collassati
    # con tokenchars, ognuno ha la sua identità
    tok = _db_tok(_ROWS_CPP)
    assert fts.count_conn(tok, "C++") == 1     # solo c1
    assert fts.count_conn(tok, "C#") == 1      # solo c2
    assert fts.count_conn(tok, "g++") == 1     # solo c5


# ── context ─────────────────────────────────────────────────────────────────

def test_context_intorno():
    conn = _db(_ROWS)
    ctx = fts.context_conn(conn, "u1", before=2, after=1)
    # u1 è il primo di chatA → niente prima, u2 dopo
    assert [r["uuid"] for r in ctx] == ["u1", "u2"]
    assert ctx[0]["is_match"] is True and ctx[1]["is_match"] is False
    assert ctx[0]["content"] == "parliamo di flutter e dart"  # contenuto PIENO


def test_context_solo_stesso_project():
    conn = _db(_ROWS)
    ctx = fts.context_conn(conn, "u3", before=5, after=5)
    assert {r["project"] for r in ctx} == {"chatB"}  # non sconfina in chatA
    assert [r["uuid"] for r in ctx] == ["u3", "u4"]


def test_context_uuid_assente():
    conn = _db(_ROWS)
    assert fts.context_conn(conn, "non-esiste") == []


# ── stats ─────────────────────────────────────────────────────────────────

def test_db_stats():
    conn = _db(_ROWS)
    st = fts.db_stats_conn(conn)
    assert st["rows"] == 4
    assert st["labels"] == 2
    assert st["oldest"] == "2026-01-01T10:00:00Z"
    assert st["newest"] == "2026-03-02T10:00:00Z"


def test_db_stats_vuoto():
    conn = _db([])
    st = fts.db_stats_conn(conn)
    # `voci` (distribuzione per `voice`) è entrata con la Fase 3 del voice-tagging.
    # Su un DB senza le colonne v3 la domanda non ha risposta e la scheda torna `{}`
    # — non uno zero: «non ho potuto guardare» non è «non c'è niente».
    assert st == {"rows": 0, "oldest": "", "newest": "", "labels": 0, "voci": {}}


# ── thread walk: get_conversation + context via parent_uuid (P2) ────────────

_SCHEMA_FULL = """
CREATE TABLE messages(uuid TEXT PRIMARY KEY, project, ts, content,
    sender DEFAULT '', tools DEFAULT '', thinking DEFAULT '',
    attachments DEFAULT '', parent_uuid DEFAULT '');
CREATE VIRTUAL TABLE messages_fts USING fts5(
    uuid, project, ts, content, tools, attachments,
    content='messages', content_rowid='rowid');
CREATE INDEX idx_parent ON messages(parent_uuid);
"""


def _db_full(rows):
    """rows: (uuid, project, ts, content, sender, parent_uuid)."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA_FULL)
    conn.executemany(
        "INSERT INTO messages(uuid, project, ts, content, sender, parent_uuid) "
        "VALUES (?,?,?,?,?,?)", rows)
    conn.execute("INSERT INTO messages_fts(messages_fts) VALUES ('rebuild')")
    conn.commit()
    return conn


def test_conversation_walks_parent_uuid():
    conn = _db_full([
        ("m1", "P", "2026-01-01T00:00:00Z", "primo", "human", ""),
        ("m2", "P", "2026-01-01T00:00:01Z", "secondo", "assistant", "m1"),
        ("m3", "P", "2026-01-01T00:00:02Z", "terzo", "human", "m2"),
        ("x9", "P", "2026-01-01T00:00:03Z", "altra chat", "human", ""),  # non connesso
    ])
    conv = fts.conversation_conn(conn, "m2")
    assert [r["uuid"] for r in conv] == ["m1", "m2", "m3"]  # il thread, non x9
    assert next(r for r in conv if r["uuid"] == "m2")["is_match"] is True


def test_conversation_fallback_linear_senza_arco():
    conn = _db_full([
        ("d1", "doc", "2026-05-01T00:00:00Z", "chunk uno", "", ""),
        ("d2", "doc", "2026-05-01T00:00:01Z", "chunk due", "", ""),
    ])
    conv = fts.conversation_conn(conn, "d1")
    assert [r["uuid"] for r in conv] == ["d1", "d2"]  # ordine lineare dello stesso project


def test_context_usa_il_thread_non_solo_ts():
    # due conversazioni INTERLACCIATE nello stesso project: l'adiacenza per ts
    # le mischerebbe; il thread parent_uuid no.
    conn = _db_full([
        ("a1", "P", "2026-01-01T00:00:01Z", "A uno", "", ""),
        ("b1", "P", "2026-01-01T00:00:02Z", "B uno", "", ""),
        ("a2", "P", "2026-01-01T00:00:03Z", "A due", "", "a1"),
        ("b2", "P", "2026-01-01T00:00:04Z", "B due", "", "b1"),
        ("a3", "P", "2026-01-01T00:00:05Z", "A tre", "", "a2"),
    ])
    ctx = fts.context_conn(conn, "a2", before=1, after=1)
    assert [r["uuid"] for r in ctx] == ["a1", "a2", "a3"]  # thread A, non [b1,a2,b2]



# ── Claude Code: il file di sessione batte la catena parent_uuid (26/09/2026) ──

def _db_sessioni(rows, sightings):
    """rows: (uuid, project, ts, content, sender, parent_uuid); sightings: (uuid, source)."""
    conn = _db_full(rows)
    conn.execute("CREATE TABLE sightings(uuid TEXT, source TEXT, ingest_date TEXT, "
                 "PRIMARY KEY (uuid, source))")
    conn.executemany("INSERT INTO sightings VALUES (?, ?, '')", sightings)
    conn.commit()
    return conn


# due sessioni INTERLACCIATE nello stesso project, e la catena di A spezzata: il
# genitore di a3 è un record che l'indexer non tiene (una durata di turno).
_S_A, _S_B = "sessions/aaaa.jsonl", "sessions/bbbb.jsonl"
_RIGHE_CC = [
    ("a1", "P", "2026-01-01T00:00:01Z", "A uno", "user", ""),
    ("b1", "P", "2026-01-01T00:00:02Z", "B uno", "user", ""),
    ("a2", "P", "2026-01-01T00:00:03Z", "A due", "assistant", "a1"),
    ("b2", "P", "2026-01-01T00:00:04Z", "B due", "assistant", "b1"),
    ("a3", "P", "2026-01-01T00:00:05Z", "A tre", "user", "record-non-tenuto"),
    ("a4", "P", "2026-01-01T00:00:06Z", "A quattro", "assistant", "altro-buco"),
]
_VISTI_CC = [("a1", _S_A), ("a2", _S_A), ("a3", _S_A), ("a4", _S_A),
             ("b1", _S_B), ("b2", _S_B)]


def test_context_cc_attraversa_il_buco_della_catena():
    # prima: a3 aveva un genitore assente → thread = {a3, genitore fantasma} → la
    # finestra conteneva solo a3 (misurato sul primario: il 32% dei genitori manca)
    conn = _db_sessioni(_RIGHE_CC, _VISTI_CC)
    ctx = fts.context_conn(conn, "a3", before=2, after=1)
    assert [r["uuid"] for r in ctx] == ["a1", "a2", "a3", "a4"]  # la sessione A, senza B
    assert ctx[2]["vicini_da"] == f"file di sessione {_S_A}"


def test_conversation_cc_e_il_file_di_sessione():
    conn = _db_sessioni(_RIGHE_CC, _VISTI_CC)
    conv = fts.conversation_conn(conn, "a2")
    assert [r["uuid"] for r in conv] == ["a1", "a2", "a3", "a4"]
    assert next(r for r in conv if r["is_match"])["conversazione_da"] == f"file di sessione {_S_A}"


def test_conversation_cc_scheda_per_nome_non_per_genitore():
    # la scheda R1 di A è in coda; quella di un CLONE (stesso uuid a4 come ultimo
    # messaggio, sessione diversa) no, anche se il suo parent_uuid è a4
    righe = _RIGHE_CC + [
        ("sch-a", "recupero:sessioni", "2026-01-01T00:00:07Z", "scheda di A", "recupero", "a4"),
        ("sch-c", "recupero:sessioni", "2026-01-01T00:00:07Z", "scheda del clone", "recupero", "a4"),
    ]
    visti = _VISTI_CC + [("sch-a", "recupero/sessioni/aaaa.md"),
                         ("sch-c", "recupero/sessioni/cccc.md")]
    conn = _db_sessioni(righe, visti)
    conv = fts.conversation_conn(conn, "a1")
    assert [r["uuid"] for r in conv] == ["a1", "a2", "a3", "a4", "sch-a"]



def test_dalla_scheda_alla_chat_intera():
    # l'uuid di una scheda porta alla conversazione della SUA sessione, scheda in coda
    righe = _RIGHE_CC + [
        ("sch-a", "recupero:sessioni", "2026-01-01T00:00:07Z", "scheda di A", "recupero", "a4")]
    conn = _db_sessioni(righe, _VISTI_CC + [("sch-a", "recupero/sessioni/aaaa.md")])
    conv = fts.conversation_conn(conn, "sch-a")
    assert [r["uuid"] for r in conv] == ["a1", "a2", "a3", "a4", "sch-a"]


def test_filone_principale_prima_dei_filoni():
    # lo stesso uuid visto nel file principale e in un filone: vince il principale
    righe = [("x1", "P", "2026-01-01T00:00:01Z", "uno", "user", ""),
             ("x2", "P", "2026-01-01T00:00:02Z", "due", "assistant", "x1"),
             ("y9", "P", "2026-01-01T00:00:03Z", "solo nel filone", "user", "")]
    visti = [("x1", "sessions/xx.jsonl"), ("x2", "sessions/xx.jsonl"),
             ("x1", "sessions/xx__f2.jsonl"), ("y9", "sessions/xx__f2.jsonl")]
    conn = _db_sessioni(righe, visti)
    assert [r["uuid"] for r in fts.context_conn(conn, "x1", before=3, after=3)] == ["x1", "x2"]


def test_senza_sightings_resta_il_thread():
    # DB senza la tabella (claude.ai, prototipo): il comportamento di prima
    conn = _db_full(_RIGHE_CC)
    ctx = fts.context_conn(conn, "a2", before=1, after=1)
    assert [r["uuid"] for r in ctx] == ["a1", "a2"]
    assert "vicini_da" not in ctx[1]


def test_list_projects():
    conn = _db(_ROWS)
    ps = fts.projects_conn(conn)
    assert {p["project"]: p["rows"] for p in ps} == {"chatA": 2, "chatB": 2}


def test_stats_by_period():
    conn = _db(_ROWS)
    st = fts.stats_by_period_conn(conn)
    assert st == [{"period": "2026", "rows": 4}]


def test_meta_value():
    """La scheda `meta` (D5): default se la tabella manca (DB pre-feature),
    il valore quando c'è."""
    conn = _db(_ROWS)  # schema minimale, senza tabella meta
    assert fts.meta_value_conn(conn, "description") == ""
    conn.execute("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("INSERT INTO meta VALUES ('description', 'archivio di prova')")
    assert fts.meta_value_conn(conn, "description") == "archivio di prova"


# ═══════════ voice-tagging Fase 3 — i filtri sull'asse-voce, via JOIN ═════════
# 🔑 Le colonne `speaker`/`voice` NON sono nell'FTS (scelta della Fase 1). Questi
# test provano che i filtri funzionino comunque, per JOIN su `rowid` — cioè che
# il DROP+rebuild dell'indice, che la Fase 1 dava per necessario alla Fase 3, non
# serva. Se qualcuno "ottimizzasse" togliendo la JOIN, cadono.

def _db_v3(rows):
    """rows: (uuid, project, ts, content, speaker, voice, quoted_share)."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    for c in ("speaker TEXT DEFAULT ''", "voice TEXT DEFAULT ''",
              "quoted_share REAL DEFAULT 0"):
        conn.execute(f"ALTER TABLE messages ADD COLUMN {c}")
    conn.executemany(
        "INSERT INTO messages(uuid, project, ts, content, speaker, voice, quoted_share) "
        "VALUES (?,?,?,?,?,?,?)", rows)
    conn.execute("INSERT INTO messages_fts(messages_fts) VALUES ('rebuild')")
    conn.commit()
    return conn


_ROWS_V3 = [
    ("v1", "p", "2026-01-01T10:00:00Z", "memoria e archivio", "human", "own", 0.0),
    ("v2", "p", "2026-01-02T10:00:00Z", "memoria del gateway", "assistant", "own", 0.0),
    ("v3", "p", "2026-01-03T10:00:00Z", "memoria incollata", "human", "pasted_ai", 0.8),
    ("v4", "p", "2026-01-04T10:00:00Z", "memoria mai guardata", "human", "", 0.0),
]


def test_filtro_speaker_e_voice_senza_toccare_l_indice():
    conn = _db_v3(_ROWS_V3)
    tutte = fts.count_conn(conn, "memoria")
    assert tutte == 4, "la query base deve trovarle tutte, o il resto non prova nulla"
    assert fts.count_conn(conn, "memoria", speaker="human") == 3
    assert fts.count_conn(conn, "memoria", speaker="assistant") == 1
    assert fts.count_conn(conn, "memoria", voice="own") == 2
    assert fts.count_conn(conn, "memoria", voice="pasted_ai") == 1


@pytest.mark.parametrize("filtro", [{"speaker": "human"}, {"speaker": "assistant", "voice": "own"}, {"voice": "own"}, {"voice": "none"},
                                    {"voice": "direct"}, {"voice": "quoted"}, {"speaker": "human", "since": "2026-01-03"},
                                    {"speaker": "human", "project": "p"}, {"speaker": "tool"}])
def test_con_l_indice_per_voce_le_righe_sono_le_stesse_e_i_messaggi_non_si_aprono(filtro):
    """Il filtro su chi parla apriva ogni riga trovata: 13,6 s a cache fredda su un archivio vero, 1 s con l'indice."""
    righe = [(f"{u}-{i}", p, ts, f"{testo} {'memoria ' * (i % 4)}", sp, v, q) for i in range(12) for u, p, ts, testo, sp, v, q in _ROWS_V3]
    conn = _db_v3(righe)
    def tutto():
        return ([[r["uuid"] for r in fts.search_conn(conn, "memoria", sort=s, limit=n, **filtro)]
                 for s in ("rank", "oldest", "newest") for n in (3, 99)], fts.count_conn(conn, "memoria", **filtro))
    prima = tutto()
    assert fts._solo_chi(conn, " AND m.speaker = ?") == (fts._JOIN_MSG, " AND m.speaker = ?")
    conn.execute("CREATE INDEX idx_voce ON messages(speaker, voice, quoted_share)")
    assert tutto() == prima and (prima[1] or filtro == {"speaker": "tool"})
    w, e = fts._filtri_voce(filtro.get("speaker", ""), filtro.get("voice", ""))
    join, dove = fts._solo_chi(conn, w)
    piano = [r[3] for r in conn.execute(f"EXPLAIN QUERY PLAN SELECT f.rowid FROM messages_fts f{join} WHERE messages_fts MATCH ?{dove}", ["memoria", *e])]
    assert any("COVERING INDEX idx_voce" in x for x in piano), piano
    sola = conn.execute("EXPLAIN QUERY PLAN SELECT f.rowid FROM messages_fts f WHERE messages_fts MATCH ?", ["memoria"]).fetchone()[3]
    assert sola in piano, f"l'elenco non va passato a FTS5, che ripeterebbe la ricerca per ogni riga: {piano}"


def test_own_da_solo_NON_e_le_parole_di_una_persona():
    """Il filtro conferma il rilievo invece di nasconderlo.

    ⚠️ `voice='own'` prende anche l'assistente — «chi scriveva parlava di suo».
    Misurato sul DB reale (02/08): `own` contiene 10.629 messaggi dell'assistente,
    l'80% del totale. Per le parole di una PERSONA servono due filtri insieme.
    """
    conn = _db_v3(_ROWS_V3)
    assert fts.count_conn(conn, "memoria", voice="own") == 2, "own da solo: 2, non 1"
    assert fts.count_conn(conn, "memoria", speaker="human", voice="own") == 1, (
        "speaker+voice insieme isolano la persona: è la coppia che va documentata")


def test_none_e_unknown_non_sono_la_stessa_domanda():
    """`voice='none'` = mai classificata. NON è `unknown`, che è un giudizio.

    🖐️ Condizione di `71d540e6`: chi cerca `unknown` deve avere «le righe guardate
    e non riconosciute», non «le righe mai lette».
    """
    conn = _db_v3(_ROWS_V3)
    assert fts.count_conn(conn, "memoria", voice="none") == 1, "la riga con voice=''"
    assert fts.count_conn(conn, "memoria", voice="unknown") == 0, (
        "nessuna riga è 'unknown' qui: se ne trovasse, starebbe restituendo le "
        "non-classificate sotto il nome di un giudizio")


def test_alias_direct_e_quoted():
    conn = _db_v3(_ROWS_V3)
    assert fts.count_conn(conn, "memoria", voice="direct") == 2, "own con poca citazione"
    assert fts.count_conn(conn, "memoria", voice="quoted") == 1, "quoted_share >= 0.5"


def test_search_filtrata_ordina_per_data_senza_ambiguita():
    """`ORDER BY ts` con la JOIN è ambiguo (entrambe le tabelle hanno `ts`).

    Senza la qualifica `f.` SQLite alza «ambiguous column name» — cioè il filtro
    e l'ordinamento funzionano ognuno per conto suo e si rompono INSIEME. È il
    caso che un test per-parametro non prende.
    """
    conn = _db_v3(_ROWS_V3)
    got = fts.search_conn(conn, "memoria", speaker="human", sort="newest")
    assert [r["uuid"] for r in got] == ["v4", "v3", "v1"]


def test_i_filtri_di_count_e_search_sono_gli_stessi():
    """Se accettassero filtri diversi, il conteggio e la lista che dovrebbe
    spiegarlo parlerebbero di due popolazioni — il difetto che ci ha già morso."""
    import inspect
    p_search = set(inspect.signature(fts.search_conn).parameters)
    p_count = set(inspect.signature(fts.count_conn).parameters)
    assert {"speaker", "voice"} <= p_search & p_count
    assert (p_search - p_count) == {"limit", "sort", "snippet_tokens"}, (
        f"search e count sono divergenti oltre l'atteso: {p_search ^ p_count}")


def test_distribuzione_voce_distingue_il_non_classificato():
    conn = _db_v3(_ROWS_V3)
    d = fts.distribuzione_voce_conn(conn)
    assert d["own"] == 2 and d["pasted_ai"] == 1
    assert d["(non classificate)"] == 1, (
        "il vuoto ha un'etichetta SUA: un DB mai classificato non deve leggersi "
        "come un DB pieno di righe difficili")


# ── audit della doc (27/09): due promesse di ARCHIVE.md che il codice non teneva ──────
def test_i_due_punti_si_quotano_se_prima_non_c_e_una_colonna():
    """ARCHIVE.md dice che i termini coi `:` il server li quota da sé. Il codice trattava
    OGNI `parola:` come un column filter e lasciava la query intatta: `errore:grave` e un
    URL morivano con «no such column». Resta filtro solo `colonna:` di una colonna vera."""
    assert fts.sanitize_query("errore:grave") == '"errore:grave"'
    assert fts.sanitize_query("apri http://x.it subito") == 'apri "http://x.it" subito'
    assert fts.sanitize_query("project:chatA") == "project:chatA"
    assert fts.sanitize_query("content: flutter") == "content: flutter"
    conn = _db(_ROWS + [("u5", "chatC", "2026-03-03T10:00:00Z", "errore:grave nel log")])
    assert [r["uuid"] for r in fts.search_conn(conn, "errore:grave")] == ["u5"]


def test_newest_ignora_le_righe_della_fotografia():
    """ARCHIVE.md e lo schema dicono: il «più recente» è `MAX(ts) WHERE ts_source <>
    'data-export'`. `describe_databases` usava `max(ts)` senza filtro, e una scheda di
    sessione (ts della fotografia) spostava `newest` in avanti."""
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE messages(uuid TEXT PRIMARY KEY, project, ts, content, "
                 "ts_source TEXT DEFAULT 'messaggio', voice TEXT DEFAULT '')")
    conn.executemany("INSERT INTO messages(uuid, project, ts, content, ts_source) "
                     "VALUES (?,?,?,?,?)", [
                         ("m1", "chat", "2026-05-01T10:00:00Z", "detto", "messaggio"),
                         ("s1", "sessione:x", "2026-09-10T10:00:00Z", "scheda", "data-export"),
                         ("v1", "chat", "2026-04-01T10:00:00Z", "vecchio", "ignoto")])
    assert fts.db_stats_conn(conn)["newest"] == "2026-05-01T10:00:00Z"
    # un DB nato prima della colonna non si rompe: si torna a max(ts)
    vecchio = sqlite3.connect(":memory:")
    vecchio.execute("CREATE TABLE messages(uuid TEXT PRIMARY KEY, project, ts, content)")
    vecchio.execute("INSERT INTO messages VALUES ('a','p','2026-01-01Z','x')")
    assert fts.db_stats_conn(vecchio)["newest"] == "2026-01-01Z"


# ── get_conversation e il limit (audit della doc, 27/09) ─────────────────────────────
# ARCHIVE.md e il docstring promettono «la chat intera, con la scheda in coda». Il codice
# prendeva le PRIME `limit` righe: su una chat più lunga, l'uuid chiesto e la scheda
# potevano restare fuori, e niente lo diceva. Ora la finestra contiene sempre l'uuid
# chiesto (e la scheda), e se la chat è più lunga la riga del match lo dichiara.
def test_conversation_lunga_tiene_il_match_e_lo_dichiara():
    righe = [(f"m{i}", "P", f"2026-01-01T00:00:{i:02d}Z", f"testo {i}", "human",
              f"m{i - 1}" if i > 1 else "") for i in range(1, 11)]
    conv = fts.conversation_conn(_db_full(righe), "m8", limit=4)
    uuids = [r["uuid"] for r in conv]
    assert "m8" in uuids and len(uuids) == 4, uuids
    fin = next(r for r in conv if r["is_match"])["finestra"]
    assert fin["righe"] == 10 and fin["da"] <= 8 <= fin["a"], fin
    # sotto il limit niente finestra: la chat è intera
    assert "finestra" not in next(r for r in fts.conversation_conn(_db_full(righe), "m8")
                                  if r["is_match"])


# La nota della finestra passa dalla redazione come ogni risposta. Scritta «27718-27722»
# era la sagoma di un telefono (due gruppi di cifre col trattino): dal vivo, il 28/09 sulla
# 0.63.0, usciva «queste sono [telefono redatto] più la scheda». Le cifre non vanno scritte
# attaccate da un trattino: «dalla 27718 alla 27722».
def test_nota_della_finestra_sopravvive_alla_redazione():
    import redazione
    righe = [{"uuid": f"m{i}"} for i in range(4)]
    out = fts._finestra(righe, "m2", 4, [{"uuid": "scheda"}], totale=39615, inizio=27717)
    nota = next(r for r in out if r["is_match"])["finestra"]["nota"]
    assert "27718" in nota and "27721" in nota, nota
    assert redazione.maschera_testo(nota) == nota, redazione.maschera_testo(nota)


def test_conversation_lineare_lunga_tiene_il_match():
    righe = [(f"d{i}", "doc", f"2026-05-01T00:00:{i:02d}Z", f"chunk {i}", "", "")
             for i in range(1, 11)]
    conv = fts.conversation_conn(_db_full(righe), "d9", limit=3)
    assert "d9" in [r["uuid"] for r in conv] and len(conv) == 3


def test_conversation_cc_lunga_tiene_la_scheda():
    righe = _RIGHE_CC + [
        ("sch-a", "recupero:sessioni", "2026-01-01T00:00:07Z", "scheda di A", "recupero", "a4")]
    conn = _db_sessioni(righe, _VISTI_CC + [("sch-a", "recupero/sessioni/aaaa.md")])
    conv = fts.conversation_conn(conn, "sch-a", limit=3)
    assert [r["uuid"] for r in conv] == ["a3", "a4", "sch-a"]
    conv = fts.conversation_conn(conn, "a1", limit=3)
    assert [r["uuid"] for r in conv][-1] == "sch-a" and "a1" in [r["uuid"] for r in conv]


def test_un_filtro_scritto_male_e_un_errore_non_uno_zero():
    """Audit della doc (27/09): `campi` sbagliato era già un errore parlante, ma
    `speaker`, `voice` e `sort` sbagliati rispondevano 0 righe (o l'ordine di default)
    senza dirlo — «speaker='neo'» sembrava «Neo non l'ha mai detto». Stessa regola per
    tutti: un filtro che non esiste si dice."""
    conn = _db(_ROWS)
    for kw in ({"speaker": "neo"}, {"voice": "propria"}, {"sort": "recenti"}):
        with pytest.raises(ValueError):
            fts.search_conn(conn, "flutter", **kw)
    with pytest.raises(ValueError):
        fts.count_conn(conn, "flutter", speaker="Human")
    # i valori veri e gli alias restano validi (la tabella di test non ha le colonne
    # dell'asse-voce: qui si prova solo che il controllo li lascia passare)
    for s in ("human", "assistant", "tool", "system", "other", "unknown"):
        assert fts._filtri_voce(s, "")[1] == [s]
    for v in ("own", "pasted_transcript", "pasted_ai", "character", "mixed", "unknown",
              "direct", "quoted", "none"):
        fts._filtri_voce("", v)


def test_chi_parla_si_guarda_prima_della_data_e_del_progetto():
    """La data e il progetto stanno nel messaggio, che va aperto; chi parla sta in un indice. Con la data davanti, un archivio
    senza una parola del proprietario costava 8,8 secondi a ogni formulazione di `precedenti` (02/01/2027)."""
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE messages(uuid TEXT, project TEXT, ts TEXT, content TEXT, speaker TEXT, voice TEXT, quoted_share REAL)")
    c.execute("CREATE INDEX idx_voce ON messages(speaker, voice, quoted_share)")
    c.execute("CREATE VIRTUAL TABLE messages_fts USING fts5(uuid UNINDEXED, project UNINDEXED, ts UNINDEXED, content)")
    for i, (chi, ts) in enumerate((("human", "2026-01-01"), ("human", "2026-09-01"), ("assistant", "2026-01-01")), 1):
        c.execute("INSERT INTO messages VALUES (?,?,?,?,?,'own',0)", (f"u{i}", "p", ts, "parola", chi))
        c.execute("INSERT INTO messages_fts(rowid, uuid, project, ts, content) VALUES (?,?,?,?,?)", (i, f"u{i}", "p", ts, "parola"))
    chieste: list[str] = []
    c.set_trace_callback(chieste.append)
    come = dict(since="2025-01-01", until="2026-06-01", project="p", speaker="human", voice="own")
    assert [r["uuid"] for r in fts.search_conn(c, "parola", **come)] == ["u1"]
    assert fts.count_conn(c, "parola", **come) == 1
    cercate = [q for q in chieste if "messages_fts MATCH" in q]
    assert len(cercate) >= 2
    for q in cercate:
        assert q.index("+f.rowid IN") < min(q.index("f.ts >="), q.index("f.ts <="), q.index("f.project =")), q
