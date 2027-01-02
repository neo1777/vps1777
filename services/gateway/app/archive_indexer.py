#!/usr/bin/env python3
"""
archive_indexer — costruisce/aggiorna un DB SQLite FTS5 per archive-mcp da fonti
eterogenee, tutte ridotte allo stesso schema.

Schema prodotto (compatibile col `search` di archive-mcp):
    messages(uuid PRIMARY KEY, project, ts, content)          -- sorgente
    messages_fts USING fts5(uuid, project, ts, content, content='messages', ...)

Formati (dispatch per estensione in `index_file`; i .zip si riconoscono dal
contenuto, non dal nome):
    .jsonl        → sessione Claude Code (record user/assistant)
    .zip claude.ai → export account (conversations.json + design_chats/ + projects/docs
                     + memories + users/login_history). Dal 29/08/2026 claude.ai lo
                     consegna SPEZZATO in 5 zip per categoria (conversations-000.zip,
                     projects-000.zip, design_chats-000.zip, memories-000.zip,
                     light_metadata-000.zip) più un manifest coi link one-shot:
                     OGNI zip è riconosciuto da solo e si carica sullo stesso DB
                     (idempotente per uuid), in qualunque ordine e anche a parti -NNN
    .zip Telegram  → export Desktop JSON (result.json) o HTML (messages*.html),
                     anche in sottocartella ChatExport_*/
    .zip bundle    → bundle di Recupero Sessioni 1777 (MANIFEST.json + sessions/):
                     sessioni e transcript dei sub-agenti come conversazioni
                     (subagents/<sid>/, etichetta `subagent:…`), log MCP e
                     workfiles-testo come documenti, binari censiti in `skipped`,
                     copie in `sightings`; dal 24/09/2026 anche `recupero/`
                     (contratto R1): schede di sessione/stirpe/memoria come righe,
                     .tsv nelle tabelle `sessioni`/`archi`/`memorie`, e le chiavi
                     di MANIFEST.json che servono al collaudo in `meta`; dal
                     25/09/2026 anche `documents/` (i documenti dell'`export`,
                     stessa trafila dei workfiles, etichetta `document…`)
    .zip generico  → zip di documenti/codice (fallback, whitelist _DOC_ZIP_EXTS):
                     indicizza ogni doc dentro l'archivio, come un .md/.txt sciolto
    .json         → export Telegram Desktop (result.json) o sessione Claude Code
    .md / .txt    → testo/markdown generico (ponte per output di altri tool), spezzato in chunk
    (.db)         → NON qui: è un drop-in, si copia direttamente nella dir
Uno zip senza NÉ un export riconosciuto NÉ un documento .md/.txt — o riconosciuto
ma senza messaggi estraibili — è un ERRORE esplicito, mai un successo a 0 righe
(stesso principio dei PDF-immagine).

Indexer CONDIVISO, due usi:
  - server-side: il gateway lo importa e chiama `index_file(...)` in /admin/archive
  - locale:      `python3 archive_indexer.py <input> out.db --project nome`

Solo stdlib (json, zipfile, sqlite3, hashlib), più `pypdf` per i PDF (importato solo lì) e,
se configurato, il servizio OCR via HTTP. Idempotente per `uuid`
(INSERT OR REPLACE): re-indicizzare non duplica; fonti diverse nello stesso DB
si accumulano. L'FTS si ricostruisce a fine ingest ('rebuild') — coerente e
immune alla corruzione da REPLACE dei trigger external-content.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import sqlite3
import sys
import urllib.request
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from typing import IO, Any, Iterable, Iterator, NamedTuple, Union

Row = tuple[str, str, str, str]  # (uuid, project, ts, content) — forma breve, ancora accettata
RowFull = tuple[str, str, str, str, str, str, str, str, str]
# (uuid, project, ts, content, sender, tools, thinking, attachments, parent_uuid)


class _Skip(NamedTuple):
    """Un record che l'ingest ha scartato. Gli estrattori lo emettono nello STESSO
    stream delle righe; `write_rows` lo instrada alla tabella `skipped` invece che a
    `messages`. Trasforma un `continue` muto in una lapide reversibile e datata."""
    source: str
    reason: str
    detail: str
    ts: str


class _Sighting(NamedTuple):
    """Un AVVISTAMENTO: «l'uuid X l'ho visto nella fonte Y». Emesso nello stream
    come _Skip; `write_rows` lo instrada alla tabella `sightings`. Serve ai formati
    dove lo stesso record vive in più path (il bundle di recupero-sessioni: la
    stessa sessione in sessions/ e in un backup dentro workfiles/): la riga in
    `messages` collassa per uuid, l'avvistamento conserva la topologia."""
    uuid: str
    source: str


class _Record(NamedTuple):
    """Una riga STRUTTURATA destinata a una tabella che non è `messages` (dal
    24/09/2026, contratto `recupero/` R1): le tabelle `sessioni`, `archi`,
    `memorie` e la scheda `meta`. Emesso nello stream come _Skip e _Sighting;
    `write_rows` lo instrada alla sua tabella con un buffer suo. Il terzo tipo
    esiste perché un .tsv di relazioni NON è testo da cercare: farlo diventare
    righe di `messages` lo renderebbe cercabile e inutilizzabile come dato.

    `tabella` è confrontata con un elenco chiuso (`_TABELLE_RECORD`, più `meta`):
    un nome sconosciuto è un errore di programmazione e ferma l'ingest, non una
    riga scritta a caso. In `meta`, `value=None` vuol dire «togli la chiave»."""
    tabella: str
    riga: dict


class _Potatura(NamedTuple):
    """«Del membro `source` restano SOLO queste righe» (24/09/2026). Emesso in coda
    alle righe di una scheda `recupero/`: `write_rows` toglie le righe che quel
    membro aveva lasciato in un ingest precedente e che la versione nuova non ha
    più — il pezzo 2 di una scheda che ora ne ha uno. Senza, restavano in
    `messages` a fingersi correnti, con un padre e un avvistamento veri.

    Si trovano dagli AVVISTAMENTI (`sightings.source = membro`), non ricostruendo
    gli uuid: l'avvistamento è il registro di ciò che quel membro ha scritto.
    Prudenza: si toglie solo una riga con la STESSA etichetta (`project`), e la
    sua versione uscente va in `revisions` come per un REPLACE (D18) — togliere
    non vuol dire dimenticare."""
    source: str
    project: str
    tenere: tuple


# ── tetti su input e decompressione (H39) ────────────────────────────────────
#
# LA LEZIONE, imparata a caro prezzo: **un limite su un input COMPRESSO non è un
# limite**. La dimensione di uno zip — e pure quella dichiarata nell'header dei
# suoi membri — la scrive chi lo ha creato. Uno zip da 5 MB può contenere un
# `conversations.json` da 40 GB: `json.load()` lo caricava per intero in RAM e il
# gateway moriva di OOM (zip-bomb), senza un messaggio, senza un colpevole.
#
# Il tetto va quindi messo su ciò che l'archivio **diventa**: byte contati MENTRE
# li si legge (`_read_capped`), non byte dichiarati. E quando si sfora si fallisce
# con un messaggio parlante — un OOM non è un errore, è una sparizione.
#
# I numeri sono volutamente LARGHI: un export claude.ai reale è dell'ordine delle
# centinaia di MB. Sono tetti anti-OOM, non quote di disciplina.

MAX_MEMBER_BYTES = 512 * 1024 * 1024        # 512 MB — singolo file decompresso da uno zip
# 2 GB → 16 GB (2026-07-20): il bundle di recupero-sessioni-1777 (sessioni + log MCP
# + workfiles di un disco reale) decomprime a ~5 GB legittimi. Resta un tetto
# anti-OOM: i membri passano comunque da _read_capped, uno per volta.
MAX_ARCHIVE_BYTES = 16 * 1024 * 1024 * 1024  # 16 GB — totale decompresso di UNO zip
MAX_FILE_BYTES = 512 * 1024 * 1024          # 512 MB — singolo .jsonl/.json/.md/.txt su disco
MAX_PDF_BYTES = 256 * 1024 * 1024           # 256 MB — PDF su disco
MAX_PDF_PAGES = 10_000                      # pypdf non ha tetti: un PDF può dichiarare milioni di pagine
MAX_PDF_TEXT_CHARS = 64 * 1024 * 1024       # 64 M caratteri estratti da un PDF
MAX_ZIP_MEMBERS = 100_000                   # zip-bomb "a tanti file piccoli"

# Cap sull'UPLOAD (byte scritti su disco dall'handler /admin/archive, che LO APPLICA
# contando i byte mentre li scrive). 1 GB → 4 GB (2026-07-20): il bundle reale con
# workfiles è 2,6 GB compressi e moriva qui con "upload troppo grande". Il disco
# della VPS deve avere spazio per upload + DB: verificare prima dei giganti.
MAX_UPLOAD_BYTES = 4 * 1024 * 1024 * 1024   # 4 GB
# ⚠️ SE LO ALZI, guarda anche `ingress/Caddyfile` (`request_body max_size`, oggi 5GB):
#    quello è il tetto ASSOLUTO davanti al gateway, e deve restare SOPRA questo. Se
#    lo superi, Caddy diventa il primo decisore e risponde 413 su un upload che qui
#    sarebbe legittimo — il margine è voluto (#122). La regola è scritta qui perché
#    chi cambia questo numero apre QUESTO file, non il Caddyfile.
#    (rilievo di b82df434; il controllo automatico è in tests/test_tetti_coerenti.py,
#     perché una riga si legge quando si rilegge il file, non quando si digita il numero)

_READ_CHUNK = 1024 * 1024  # 1 MB


def _mb(n: int) -> str:
    return f"{n / (1024 * 1024):.0f} MB"


def _now_iso() -> str:
    """Data-ora UTC ISO dell'ingest (per la lapide dello skip)."""
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class _Budget:
    """Byte decompressi ancora concessi a UN archivio (condiviso fra i membri)."""

    __slots__ = ("left", "total")

    def __init__(self, total: Union[int, None] = None) -> None:
        # letto LIVE dal modulo (non come default di firma): così il tetto resta
        # una costante di modulo davvero tunabile (e monkeypatchabile nei test).
        self.total = MAX_ARCHIVE_BYTES if total is None else total
        self.left = self.total


def _read_capped(fh: IO[bytes], what: str, budget: _Budget,
                 *, cap: Union[int, None] = None) -> bytes:
    """Legge `fh` fino a EOF contando i byte **mentre li legge**.

    Non si fida di `ZipInfo.file_size` (è un numero scritto nell'archivio, cioè
    dall'attaccante): conta ciò che esce davvero dal decompressore, blocco per
    blocco. Una zip-bomb muore dopo `cap` byte letti, non dopo aver esaurito la RAM.
    """
    if cap is None:
        cap = MAX_MEMBER_BYTES
    out = bytearray()
    while True:
        chunk = fh.read(_READ_CHUNK)
        if not chunk:
            break
        out += chunk
        budget.left -= len(chunk)
        if len(out) > cap:
            raise ValueError(
                f"'{what}' supera il tetto di {_mb(cap)} una volta DECOMPRESSO "
                f"(zip-bomb?). Se l'export è davvero più grande, alza "
                f"MAX_MEMBER_BYTES in archive_indexer.py.")
        if budget.left < 0:
            raise ValueError(
                f"l'archivio supera il tetto di {_mb(budget.total)} decompressi "
                f"(zip-bomb?) — fermato mentre leggevo '{what}'. Se l'export è "
                f"davvero più grande, alza MAX_ARCHIVE_BYTES in archive_indexer.py.")
    return bytes(out)


def _zip_json(z: zipfile.ZipFile, name: str, budget: _Budget) -> object:
    """`json.load` di un membro di zip, ma con il tetto sul decompresso."""
    with z.open(name) as f:
        raw = _read_capped(f, name, budget)
    return json.loads(raw)


def _check_file_size(path: Path, cap: int) -> None:
    """Tetto su un file NON compresso già su disco: qui st_size è la verità."""
    size = path.stat().st_size      # se non si misura si solleva: il tetto non si salta in silenzio
    if size > cap:
        raise ValueError(
            f"file troppo grande: '{path.name}' è {_mb(size)}, il tetto è {_mb(cap)}. "
            f"Spezzalo, oppure alza il tetto in archive_indexer.py.")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS messages(
    uuid        TEXT PRIMARY KEY,
    project     TEXT,
    ts          TEXT,
    content     TEXT,
    sender      TEXT DEFAULT '',
    tools       TEXT DEFAULT '',
    thinking    TEXT DEFAULT '',
    attachments TEXT DEFAULT '',
    parent_uuid TEXT DEFAULT '',
    -- Il REGIME del dato, promosso da nota a SCHEMA (D10/§2-ter, 20/07).
    -- 'messaggio'   = ts dell'evento reale (un messaggio detto non cambia più).
    -- 'data-export' = ts SINTETICO messo da noi, perché la fonte non ne aveva uno:
    --                 è la data della FOTOGRAFIA, non del contenuto (le voci `memory:*`
    --                 e `account:user` arrivano senza ts e i filtri temporali le
    --                 saltavano IN SILENZIO — un namespace intero invisibile a `since=`).
    -- 'ignoto'      = righe migrate da un DB nato prima di questa colonna: il regime non è
    --                 ricostruibile a posteriori e NON si indovina (vedi _ensure_v2).
    -- Serve a non fabbricare la bugia opposta: una memory di maggio fotografata a luglio
    -- NON "è successa a luglio". Chi calcola il `newest` deve filtrare **in negativo**:
    --     MAX(ts) WHERE ts_source <> 'data-export'
    -- La forma negativa esclude solo ciò che sappiamo essere sintetico — l'unica cosa di cui
    -- siamo certi — e lascia passare il resto (comprese le righe non classificate, che avendo
    -- `ts` vuoto non spostano comunque il massimo). Regola generale: quando il default è
    -- l'ignoranza, il filtro si scrive su ciò che si SA, non su ciò che si presume.
    ts_source   TEXT DEFAULT 'messaggio',
    -- ─── VOICE-TAGGING, Fase 1 (spec: RICONCILIAZIONE-VOICE-TAGGING, §1 e §4) ───
    -- Due assi che NON vanno fusi, ed è l'intera ragione di queste colonne:
    --   speaker = chi INVIA   (un fatto: sta nella fonte)
    --   voice   = natura del CONTENUTO (una stima: la calcola un'euristica, Fase 2)
    -- Il caso-scuola che li separa: un messaggio inviato da un umano il cui contenuto è
    -- un'analisi incollata di un'AI. `speaker=human` E `voice=pasted_ai`: fondere i due
    -- assi rende quel caso INESPRIMIBILE, ed è il caso che ci ha fatto sbagliare (C++).
    --
    -- 🔴 MISURATO PRIMA DI SCRIVERE (02/08, 61.100 messaggi reali di un DB vivo):
    --      assistant 36.484 · user 21.157 · attachment 2.327 · title 1.132 · zero vuoti
    --    `sender` è popolato al 100% — ma MESCOLA GIÀ I DUE ASSI: `user`/`assistant` sono
    --    mittenti, `attachment`/`title` sono NATURE DELLA RIGA. La spec diceva «il dato
    --    esiste già, va solo PROMOSSO»: la prima metà regge, la seconda no. Non si promuove
    --    `sender`, si SEPARA ciò che `sender` aveva confuso.
    --
    -- ⚠️ E PER LE RIGHE CHE NON DICONO CHI HA SCRITTO (`attachment`, `title`) il valore è
    --    'unknown', non una scelta comoda. È la lezione già pagata qui sopra con `ts_source`:
    --    un default che ASSERISCE fabbrica, in un colpo solo e su archivi vivi, esattamente
    --    la bugia che la colonna doveva impedire — e con l'aria di un dato verificato.
    speaker       TEXT DEFAULT '',   -- human/assistant/tool/system/unknown (derivato da `sender`)
    -- 🔴 `doc` NON è un valore di `voice`, e toglierlo è la cura (obiezione di
    --   abdd732a, 02/08, accolta). Il criterio che separa i due assi:
    --     `voice`   = COME SI È FORMATO il testo   (parlato · incollato · recitato)
    --     `speaker` = CHI/CHE COSA lo ha immesso   (human · assistant · tool · system · unknown)
    --   «è un allegato» è una proprietà della RIGA, non del modo in cui il testo è
    --   nato ⇒ vive in `speaker`. Tenerlo in entrambi avrebbe fatto **rientrare
    --   dalla finestra, col nome nuovo, il difetto che queste colonne curano**:
    --   `sender` mescolava già i due assi, ed è la ragione per cui esistono.
    -- 📊 E il dato lo conferma: i 3.459 `unknown` misurati sul DB vivo sono
    --   ESATTAMENTE `attachment` + `title` — la natura-documento è già in
    --   `speaker`, e in `voice` sarebbe un duplicato che si sfalsa col tempo.
    voice         TEXT DEFAULT '',   -- own/pasted_transcript/pasted_ai/character/mixed/unknown
    quoted_share  REAL DEFAULT 0,    -- quota 0-1 di materiale incollato (quantifica `mixed`)
    voice_conf    REAL DEFAULT 0,    -- confidenza dell'euristica
    content_flags TEXT DEFAULT ''    -- json: l'autopsia del verdetto di `classify_voice`
);
-- REVISIONI (D18, scelta di Neo 20/07: «cambio di schema: conservare le revisioni»).
-- Il difetto: `messages` ha PK su uuid e si scrive con INSERT OR REPLACE → se lo stesso
-- uuid torna con contenuto DIVERSO, l'ultimo vince e il primo sparisce SENZA TRACCIA.
-- Non è teorico: le voci `memory:*` sono SLOT RISCRIVIBILI (stesso uuid, testo diverso in
-- export diversi). Finora le versioni sopravvivevano solo perché stavano in DB separati —
-- cioè la comparabilità degli snapshot era un ACCIDENTE DELLA TOPOLOGIA, non una proprietà.
-- Qui diventa struttura: prima di ogni REPLACE che cambierebbe il contenuto, la versione
-- USCENTE viene conservata. `messages` resta l'ultima versione (ricerca invariata: nessuna
-- API cambia, nessuna PK si rompe); la storia si interroga a parte, per uuid.
CREATE TABLE IF NOT EXISTS revisions(
    uuid            TEXT NOT NULL,
    ts              TEXT,
    content         TEXT,
    sender          TEXT DEFAULT '',
    project         TEXT DEFAULT '',
    ts_source       TEXT DEFAULT '',
    content_sha     TEXT NOT NULL,   -- sha1 del contenuto uscente: dedup delle revisioni
    superseded_date TEXT NOT NULL,   -- quando è stata soppiantata (data di questo ingest)
    PRIMARY KEY (uuid, content_sha)  -- re-ingest idempotente: la stessa revisione non si duplica
);
CREATE INDEX IF NOT EXISTS idx_rev_uuid ON revisions(uuid);
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    uuid, project, ts, content, tools, attachments,
    content='messages', content_rowid='rowid',
    -- tokenchars '+#': senza, unicode61 tratta + e # da SEPARATORI e `C++`, `C#`,
    -- `g++` perdono il suffisso e COLLASSANO sul token `C`/`g` — comunissimi
    -- (coordinate SVG, copyright, gradi centigradi). È la causa del falso ricordo
    -- dell'11/07: count("C++") == count("C"), migliaia di falsi positivi silenziosi.
    -- Con tokenchars diventano token veri e distinti (verificato: C++→1, C→2, non 4=4).
    -- Vale sui DB costruiti da qui in poi; i DB già vivi vanno ricostruiti/re-ingeriti
    -- (il tokenize è fissato alla CREATE: un 'rebuild' NON lo cambia). Il `.` resta
    -- separatore di proposito (blast-radius: romperebbe node.js/github.com/0.7.9) →
    -- quel caso lo copre il canary lato query (collapse_warnings_conn in fts.py).
    tokenize="unicode61 tokenchars '+#'"
);
-- Indice per camminare l'albero della conversazione (parent→figli) senza full-scan:
-- lo usa `get_conversation` nel server MCP (una WITH RECURSIVE su parent_uuid).
-- Ricreato a ogni ingest (IF NOT EXISTS), copre anche i DB migrati da v1.
CREATE INDEX IF NOT EXISTS idx_parent ON messages(parent_uuid);
-- Indice per etichetta (26/09/2026). Senza, `WHERE project = …` leggeva TUTTO il DB:
-- la redazione in uscita di archive-mcp cerca l'anagrafica (`project='account:user'`) in
-- ogni DB alla prima chiamata dopo un avvio o un cambio della dir, e a cache fredda erano
-- 46,7 s su 29 DB (12,9 s il più grande): con il modello e la registry si superavano i
-- 60 s del proxy del gateway, e il connettore rispondeva «MCP server connection lost».
-- Serve anche a `list_projects` e ai filtri per etichetta.
CREATE INDEX IF NOT EXISTS idx_project ON messages(project);
-- Il "libro-mastro degli scarti" (D3): ogni record che l'ingest NON indicizza
-- (senza uuid, contenuto vuoto, non-dict) lascia una LAPIDE datata e leggibile,
-- invece di sparire in un `continue` muto. uid deterministico → re-ingest idempotente.
-- Rende lo scarto reversibile: "i dati raw devono essere raggiungibili".
CREATE TABLE IF NOT EXISTS skipped(
    uid         TEXT PRIMARY KEY,
    source      TEXT,
    reason      TEXT,
    detail      TEXT,
    ts          TEXT,
    ingest_date TEXT
);
-- Scheda dell'archivio (D5): `description` = a cosa serve / cosa contiene questo DB.
-- Scritta all'upload (admin) e aggiornabile dal tool MCP `set_description`.
CREATE TABLE IF NOT EXISTS meta(
    key   TEXT PRIMARY KEY,
    value TEXT
);
-- Gli AVVISTAMENTI (2026-07-20): dove ogni uuid è stato visto, una riga per fonte.
-- I doppioni per uuid collassano in `messages` (giusto: la ricerca non deve
-- restituire 10 copie della stessa riga) — ma il FATTO che una copia esistesse
-- anche in un altro path è informazione: "questo file prima era in una cartella,
-- poi in un'altra" si legge SOLO da qui. Il collasso resta, la topologia no.
--   SELECT uuid, group_concat(source, ' | ') FROM sightings
--   GROUP BY uuid HAVING count(*) > 1;   -- gli incroci
CREATE TABLE IF NOT EXISTS sightings(
    uuid        TEXT,
    source      TEXT,
    ingest_date TEXT,
    PRIMARY KEY (uuid, source)
);
-- LE TABELLE DEL CONTRATTO `recupero/` R1 (24/09/2026). Fino a qui nell'archivio non
-- esisteva un'entità «sessione»: il sessionId non era una colonna, la cwd non era
-- salvata, e stirpi, archi e memorie arrivavano sulla VPS dentro un json scartato
-- come «ridondante» — e sparivano con lo zip. Le colonne sono quelle dei `.tsv` del
-- contratto, nello STESSO ordine (lo verifica un test: una colonna qui e non là è un
-- dato che non entra mai, in silenzio). IF NOT EXISTS: innocue sui DB esistenti, che
-- le ricevono vuote al primo ingest e restano leggibili dalle versioni precedenti.
-- Le affinità numeriche servono alle query del Livello 2: senza, `chiusura=1`
-- confronterebbe il TESTO '1' con l'intero 1 e risponderebbe zero righe.
-- ⚠️ La chiave è (sessionId, file), NON sessionId (dal 25/09/2026): `sessioni.tsv` ha una
-- riga per FILE consegnato, e una sessione in collisione ha più filoni con lo stesso id
-- (`sessions/<sid>.jsonl`, `sessions/<sid>__f2.jsonl`…). Con la chiave sul solo id ne
-- restava uno: misurato sul primo bundle vero, 1.300 righe per 1.303 schede. I DB nati
-- con la chiave vecchia li porta alla nuova `_ensure_sessioni_filoni`.
CREATE TABLE IF NOT EXISTS sessioni(
    sessionId   TEXT NOT NULL,
    titolo      TEXT,
    cwd         TEXT,
    first_ts    TEXT,
    last_ts     TEXT,
    last_uuid   TEXT,     -- l'ultimo messaggio della copia consegnata: il padre della scheda
    file        TEXT NOT NULL DEFAULT '',  -- il membro con la conversazione (sessions/<sid>[__fN].jsonl)
    stato       TEXT,
    stato_fonte TEXT,
    stirpe      TEXT,
    stirpe_pos  INTEGER,
    n_commit    INTEGER,
    n_fili      INTEGER,
    ingest_date TEXT,
    PRIMARY KEY (sessionId, file)
);
-- La chiave è la stessa della tabella `archi` dell'inventario dell'app che produce il
-- bundle: lo stesso arco visto da due bundle è UNA riga, aggiornata.
CREATE TABLE IF NOT EXISTS archi(
    da          TEXT NOT NULL,
    a           TEXT NOT NULL,
    relazione   TEXT NOT NULL,
    via         TEXT NOT NULL DEFAULT '',
    livello     TEXT,
    prova       TEXT,
    voce        TEXT,
    peso        REAL,
    chiusura    INTEGER,
    bundle_scan TEXT,
    ingest_date TEXT,
    PRIMARY KEY (da, a, relazione, via)
);
CREATE TABLE IF NOT EXISTS memorie(
    path        TEXT PRIMARY KEY,  -- il percorso d'ORIGINE della memoria (non il membro)
    sistema     TEXT,
    livello     TEXT,
    md5         TEXT,
    mtime       TEXT,              -- ISO UTC con 'Z', come tutte le date del contratto
    scritta_da  TEXT,              -- sessionId separati da virgola
    membro      TEXT,              -- recupero/memorie/<k10>__<nome>.md: la riga in `messages`
    ingest_date TEXT
);
"""
# NOTA sullo schema FTS — perché `tools` sì e `thinking` no.
#
# `tools` (tool_use + tool_result) È il contenuto informativo di un messaggio
# agentico: il file aperto, il comando lanciato, la query eseguita. Scartarlo
# significa costruire un archivio di sole DICHIARAZIONI, in cui una ricerca su un
# tratto identitario premia la frase più esplicita — chiunque l'abbia detta — perché
# non c'è nessuna AZIONE che possa contraddirla. Va nell'FTS: è ciò che si cerca.
#
# `thinking` si conserva nella tabella (recuperabile da get_context / SQL) ma NON si
# indicizza: sono ~9.400 blocchi di ragionamento dell'assistente su un export reale,
# e nessuno li sta cercando quando interroga l'archivio. Indicizzarli inquinerebbe
# ogni `MATCH` e ogni `bm25`. Non buttarli ≠ metterli in mezzo.
#
# Chi volesse cercarli può aggiungerli all'FTS: `fts.py` supporta già il column
# filter `col:term`, quindi la ricerca mirata è a costo zero.
#
# MIGRAZIONE: le colonne nuove hanno DEFAULT '' → un DB v1 (4 colonne) si apre e si
# legge. Per portarlo allo schema nuovo servono ALTER TABLE + rebuild dell'FTS:
# vedi `migrate_v1_to_v2()` in fondo al file.


# ── core: scrittura DB ───────────────────────────────────────────────────────

_NCOLS = 9  # uuid, project, ts, content, sender, tools, thinking, attachments, parent_uuid

# I regimi del `ts` che un estrattore può DICHIARARE (la decima colonna, facoltativa).
# 'ignoto' non c'è di proposito: è l'etichetta della migrazione per le righe nate
# prima della colonna, non una cosa che un estrattore sappia dire di una riga nuova.
_TS_SOURCE_DICHIARABILI = ("messaggio", "data-export")


def _pad(row: tuple) -> tuple:
    """Normalizza una riga alla forma piena a 10 campi (i 9 di RowFull + `ts_source`).

    Accetta ancora le righe a 4 campi (uuid, project, ts, content) e a 9: gli
    estrattori esterni non si rompono, e senza decima colonna il regime resta
    'messaggio' — il default dello schema, cioè esattamente ciò che l'INSERT a 9
    colonne produceva prima. Il decimo campo esiste perché `ts_source='data-export'`
    era dichiarato nello schema dal 20/07 e **nessun codice poteva scriverlo**: un
    estrattore non aveva modo di dire «questo ts è la data della fotografia».
    Un valore fuori elenco è un errore di programmazione: si ferma l'ingest invece
    di scrivere un regime inventato con l'aria di un dato."""
    base = tuple(row[:_NCOLS]) + ("",) * (_NCOLS - len(row[:_NCOLS]))
    tss = (row[_NCOLS] if len(row) > _NCOLS else "") or "messaggio"
    if tss not in _TS_SOURCE_DICHIARABILI:
        raise ValueError(
            f"ts_source {tss!r} non dichiarabile da un estrattore (riga {row[0]!r}): "
            f"i valori ammessi sono {', '.join(_TS_SOURCE_DICHIARABILI)}. "
            f"'ignoto' lo assegna solo la migrazione dei DB vecchi.")
    return base + (tss,)


# Le tabelle che un `_Record` può riempire, con le colonne nell'ordine dei `.tsv` del
# contratto `recupero/` R1 (la chiave primaria è nello _SCHEMA). `ingest_date` la
# aggiunge `write_rows`. Un test confronta queste tuple con lo schema vero.
_TABELLE_RECORD: dict[str, tuple[str, ...]] = {
    "sessioni": ("sessionId", "titolo", "cwd", "first_ts", "last_ts", "last_uuid", "file",
                 "stato", "stato_fonte", "stirpe", "stirpe_pos", "n_commit", "n_fili"),
    "archi": ("da", "a", "relazione", "via", "livello", "prova", "voce", "peso",
              "chiusura", "bundle_scan"),
    "memorie": ("path", "sistema", "livello", "md5", "mtime", "scritta_da", "membro"),
}


def _apri_schema(conn: sqlite3.Connection) -> None:
    """Lo schema, e le migrazioni idempotenti di un DB nato da una versione precedente."""
    conn.executescript(_SCHEMA)
    _ensure_v2(conn)  # DB creato da una versione precedente → aggiunge le colonne
    _ensure_v3(conn)  # voice-tagging Fase 1: colonne nuove + `speaker` derivato
    _ensure_sessioni_filoni(conn)  # `sessioni` con la chiave vecchia → (sessionId, file)
    _ensure_speaker_strumenti(conn)  # tool_result scritti `user` da un indexer di prima
    _ensure_speaker_sistema(conn)    # turni del programma scritti `user` (#293)
    _ensure_parole_dopo_l_ora(conn)  # e il contrario: parole di chi scrive dietro un avviso con l'ora


def _tupla_del_record(row: _Record, ingest_date: str) -> tuple:
    """La riga di un `_Record` nella forma della sua tabella; una tabella fuori elenco ferma tutto."""
    if row.tabella == "meta":
        valore = row.riga.get("value")
        return (str(row.riga["key"]), None if valore is None else str(valore))
    if row.tabella in _TABELLE_RECORD:
        return tuple(str(row.riga.get(c, "") or "")
                     for c in _TABELLE_RECORD[row.tabella]) + (ingest_date,)
    raise ValueError(
        f"_Record per una tabella sconosciuta: {row.tabella!r} (note: "
        f"{', '.join(sorted(_TABELLE_RECORD))}, meta). È un errore "
        f"dell'estrattore, non del file: nessuna riga scritta a caso.")


class _Scrittura:
    """I buffer di un ingest e chi li svuota nel DB: ciò che in `write_rows` erano le chiusure
    con le loro variabili condivise (`nonlocal`). Classe semplice e non `@dataclass`: le prove
    caricano questo modulo anche da percorso, senza registrarlo in `sys.modules`."""

    def __init__(self, conn: sqlite3.Connection, batch: int) -> None:
        self.conn = conn
        self.batch = batch
        self.n = 0
        self.buf: list[tuple] = []
        self.skip_buf: list[tuple] = []
        self.sight_buf: list[tuple] = []
        self.rec_buf: dict[str, list[tuple]] = {}
        self.potature: list[_Potatura] = []
        self.ingest_date = _now_iso()
        self.n_rev = 0          # revisioni conservate in questo ingest (D18)

    def _salva_revisioni(self) -> int:
        """Conserva le versioni USCENTI prima che il REPLACE le sovrascriva (D18).

        Va chiamata PRIMA dell'INSERT OR REPLACE: dopo, il vecchio contenuto non
        esiste più da nessuna parte — è esattamente il difetto che questa funzione
        chiude. Una sola query per batch (niente N+1): si leggono gli uuid del buf
        che esistono già, si confrontano gli hash, e si archivia solo ciò che CAMBIA.
        Uguale → nessuna revisione (il re-ingest di dati immutabili non sporca nulla).
        """
        buf, conn, ingest_date = self.buf, self.conn, self.ingest_date
        if not buf:
            return 0
        by_uuid = {r[0]: r for r in buf}
        ph = ",".join("?" * len(by_uuid))
        esistenti = conn.execute(
            f"SELECT uuid, project, ts, content, sender, ts_source FROM messages"
            f" WHERE uuid IN ({ph})", tuple(by_uuid)).fetchall()
        rev: list[tuple] = []
        for u, proj, ts_old, cont_old, sender_old, tss_old in esistenti:
            nuovo = by_uuid[u]
            if (cont_old or "") == (nuovo[3] or ""):
                continue                      # stesso contenuto: niente da conservare
            rev.append((u, ts_old, cont_old, sender_old or "", proj or "",
                        tss_old or "messaggio",
                        hashlib.sha1((cont_old or "").encode("utf-8"), usedforsecurity=False).hexdigest(),
                        ingest_date))
        if rev:
            # OR IGNORE + PK(uuid, content_sha): la stessa versione non si archivia due
            # volte, quindi ri-eseguire l'ingest è idempotente anche qui.
            conn.executemany(
                "INSERT OR IGNORE INTO revisions"
                "(uuid, ts, content, sender, project, ts_source, content_sha,"
                " superseded_date) VALUES (?,?,?,?,?,?,?,?)", rev)
        return len(rev)

    def flush(self) -> None:
        if self.buf:
            self.n_rev += self._salva_revisioni()      # PRIMA del replace, o il vecchio è perso
            self.conn.executemany(
                "INSERT OR REPLACE INTO messages"
                "(uuid, project, ts, content, sender, tools, thinking, attachments,"
                " parent_uuid, ts_source) VALUES (?,?,?,?,?,?,?,?,?,?)", self.buf,
            )
            self.buf.clear()

    def flush_records(self) -> None:
        conn = self.conn
        for tabella, righe in self.rec_buf.items():
            if not righe:
                continue
            if tabella == "meta":
                # value None = togli la chiave: la scheda dice l'ULTIMO manifest
                # letto, e una chiave di un bundle precedente che quello nuovo non
                # porta affermerebbe di lui una cosa che non ha detto.
                for key, value in righe:
                    if value is None:
                        conn.execute("DELETE FROM meta WHERE key=?", (key,))
                    else:
                        conn.execute("INSERT OR REPLACE INTO meta(key, value)"
                                     " VALUES (?,?)", (key, value))
            else:
                cols = _TABELLE_RECORD[tabella]
                # il nome della tabella viene dall'elenco chiuso, mai dall'input
                conn.executemany(
                    f"INSERT OR REPLACE INTO {tabella}({', '.join(cols)}, ingest_date)"
                    f" VALUES ({','.join('?' * (len(cols) + 1))})", righe)
            righe.clear()

    def flush_skips(self) -> None:
        if self.skip_buf:
            # OR IGNORE: la prima ingest_date resta (ledger), il re-ingest non duplica.
            self.conn.executemany(
                "INSERT OR IGNORE INTO skipped(uid, source, reason, detail, ts, ingest_date)"
                " VALUES (?,?,?,?,?,?)", self.skip_buf,
            )
            self.skip_buf.clear()

    def flush_sightings(self) -> None:
        if self.sight_buf:
            # OR IGNORE su (uuid, source): rivedere la stessa copia non duplica.
            self.conn.executemany(
                "INSERT OR IGNORE INTO sightings(uuid, source, ingest_date)"
                " VALUES (?,?,?)", self.sight_buf,
            )
            self.sight_buf.clear()

    def accogli(self, row) -> None:
        """Una voce dello stream nel suo buffer; un buffer pieno si svuota subito."""
        ingest_date = self.ingest_date
        if isinstance(row, _Skip):
            self.skip_buf.append((_uid(row.source, row.reason, row.detail[:200], row.ts),
                                  row.source, row.reason, row.detail[:2000], row.ts, ingest_date))
            if len(self.skip_buf) >= self.batch:
                self.flush_skips()
            return
        if isinstance(row, _Sighting):
            self.sight_buf.append((row.uuid, row.source[:500], ingest_date))
            if len(self.sight_buf) >= self.batch:
                self.flush_sightings()
            return
        if isinstance(row, _Potatura):
            self.potature.append(row)       # si applicano in fondo, a righe scritte
            return
        if isinstance(row, _Record):
            coda = self.rec_buf.setdefault(row.tabella, [])
            coda.append(_tupla_del_record(row, ingest_date))
            if len(coda) >= self.batch:
                self.flush_records()
            return
        self.buf.append(_pad(row))
        self.n += 1
        if len(self.buf) >= self.batch:
            self.flush()

    def svuota(self) -> None:
        """In fondo allo stream: i buffer nel DB, poi le potature (a righe scritte)."""
        self.flush()
        self.flush_skips()
        self.flush_sightings()
        self.flush_records()
        for pot in self.potature:
            _applica_potatura(self.conn, pot, self.ingest_date)


def write_rows(db_path: Union[str, Path], rows: Iterable[tuple], *, batch: int = 500) -> int:
    # ⚠️ `batch` è ACCOPPIATO a _salva_revisioni(), che costruisce `WHERE uuid IN (?,…)` con un
    # parametro per riga: alzarlo oltre SQLITE_LIMIT_VARIABLE_NUMBER (250.000 qui, misurato)
    # romperebbe l'ingest **solo sui carichi grossi**, cioè quando serve. Margine attuale 500×.
    # Segnalato da b82df434 come accoppiamento implicito: chi lo alza deve guardare anche lì.
    """Scrive/aggiorna le righe in db_path e ricostruisce l'FTS. Ritorna #righe.

    Riusabile da qualunque estrattore (server-side o locale). `rows` è un
    iterabile/generatore → streaming, memoria costante.

    Accetta righe a 4 campi (forma storica), a 9 (forma piena, con
    sender/tools/thinking/attachments/parent_uuid) o a 10 (più `ts_source`): le
    prime vengono completate con stringhe vuote, così un estrattore di terze parti
    continua a funzionare. Nello stesso stream passano anche `_Skip` (→ `skipped`),
    `_Sighting` (→ `sightings`), `_Record` (→ `sessioni`/`archi`/`memorie`/`meta`) e
    `_Potatura` (toglie i pezzi che un membro non ha più, applicata in fondo): nessuno
    dei quattro conta nel numero ritornato, che resta quello delle righe-messaggio.
    """
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        _apri_schema(conn)
        scrittura = _Scrittura(conn, batch)
        for row in rows:
            scrittura.accogli(row)
        scrittura.svuota()
        # Voice-tagging: le righe appena scritte nascono con `voice=''`. Si classificano
        # QUI e non in `_ensure_v3` perché questa legge il `content` di ogni riga — è il
        # costo di un ingest, non quello di ogni apertura di DB. Idempotente: al secondo
        # passaggio non trova più `voice=''` e scrive zero.
        # ── E `speaker` VA DERIVATO QUI, non solo in `_ensure_v3` (issue #271,
        # misurato il 05/09): un DB nato già v3 non migra mai, quindi la
        # derivazione della migrazione non lo tocca — le righe nuove restavano
        # con speaker='' e il filtro speaker=human rispondeva 0 SENZA errore su
        # 13k righe che l'etichetta la meritavano (claude-ai-290826: 6.606
        # sender='human' con speaker vuoto). Idempotente come popola_voice.
        popola_speaker(conn)
        popola_voice(conn)
        conn.execute("INSERT INTO messages_fts(messages_fts) VALUES ('rebuild')")
        conn.commit()
        return scrittura.n
    finally:
        conn.close()


def _applica_potatura(conn: sqlite3.Connection, pot: _Potatura, ingest_date: str) -> int:
    """Toglie le righe che il membro `pot.source` aveva scritto e che non sono più in
    `pot.tenere`. Ritorna quante righe di `messages` ha tolto. L'FTS resta coerente
    perché `write_rows` lo ricostruisce ('rebuild') dopo; gli avvistamenti di quelle
    righe da QUEL membro se ne vanno con loro."""
    tenere = set(pot.tenere)
    vecchi = [u for (u,) in conn.execute(
        "SELECT uuid FROM sightings WHERE source=?", (pot.source,)) if u not in tenere]
    tolte = 0
    for u in vecchi:
        r = conn.execute("SELECT ts, content, sender, project, ts_source FROM messages"
                         " WHERE uuid=?", (u,)).fetchone()
        if r is not None:
            if (r[3] or "") != pot.project:
                continue    # un'altra etichetta: non è un pezzo di questa scheda, non si tocca
            conn.execute(
                "INSERT OR IGNORE INTO revisions(uuid, ts, content, sender, project,"
                " ts_source, content_sha, superseded_date) VALUES (?,?,?,?,?,?,?,?)",
                (u, r[0], r[1], r[2] or "", r[3] or "", r[4] or "messaggio",
                 hashlib.sha1((r[1] or "").encode("utf-8"), usedforsecurity=False).hexdigest(), ingest_date))
            conn.execute("DELETE FROM messages WHERE uuid=?", (u,))
            tolte += 1
        conn.execute("DELETE FROM sightings WHERE uuid=? AND source=?", (u, pot.source))
    return tolte


def _ensure_v2(conn: sqlite3.Connection) -> bool:
    """Porta un DB v1 (4 colonne) allo schema v2, in modo idempotente.

    Ritorna True se ha migrato. L'FTS viene ricostruita comunque a fine ingest
    (`'rebuild'`), quindi qui basta aggiungere le colonne e rifare la tabella FTS
    se ha ancora la forma vecchia.
    """
    have = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
    missing = [c for c in ("sender", "tools", "thinking", "attachments", "parent_uuid")
               if c not in have]
    # ts_source (v2.1, 20/07) è trattata a parte di proposito: NON è indicizzata in FTS,
    # quindi aggiungerla non richiede di rifare la tabella FTS. Tenerla nella lista sopra
    # avrebbe forzato un DROP+rebuild dell'FTS su ogni DB già sano — costoso e inutile.
    # Default 'messaggio': i DB esistenti contengono solo ts veri (nessuno era sintetico
    # prima di questa versione), quindi il default è corretto per retro-compatibilità e
    # non "promuove" nessun dato a un regime che non aveva.
    ts_src_missing = "ts_source" not in have
    if ts_src_missing:
        conn.execute("ALTER TABLE messages ADD COLUMN ts_source TEXT DEFAULT 'messaggio'")
        # ⚠️ E SUBITO DOPO, le righe PREESISTENTI vanno marcate 'ignoto' (b82df434, 2ª lettura
        # 20/07 — finding bloccante prima del merge). L'ALTER con DEFAULT assegna 'messaggio'
        # a TUTTO ciò che è già in tabella, comprese le `memory:*` e `account:user` — che NON
        # sono messaggi: sono gli slot riscrivibili senza ts, cioè **il motivo per cui questa
        # colonna esiste**. Lasciarlo così avrebbe fabbricato, in un colpo solo e su nove
        # archivi vivi, esattamente la bugia che il campo doveva impedire — e con l'aria di un
        # dato verificato, perché un campo popolato sembra sempre popolato apposta.
        # Di quelle righe NON SAPPIAMO il regime: 'ignoto' è l'unica etichetta vera. Il regime
        # reale si conosce solo al momento dell'ingest, quindi si assegna quando le righe
        # vengono ri-scritte da write_rows, non indovinandolo a posteriori con una UPDATE.
        # ⚠️ RIGHE PREESISTENTI → 'ignoto'. Tre proposte, e la MISURA ha deciso.
        #  (1) default secco 'messaggio' su tutto → bocciata da b82df434: asserisce un regime
        #      mai verificato sulle `memory:*` (la bugia che il campo doveva impedire).
        #  (2) 'ignoto' su tutto il migrato (questa) → sembrava perdere informazione.
        #  (3) 'messaggio' se `ts` è pieno, '' se vuoto (setaccio) → elegante, e SBAGLIATA:
        #      poggia su «un ts che c'è non è sintetico, quindi la riga è un messaggio».
        #      MISURATO su cc-bundle-200726 (cifra RETTIFICATA da b82df434, vedi sotto):
        #      su 221.514 righe con ts pieno, **140.476 (63,4%) NON sono conversazioni** —
        #      `workfile:*`, `mcp-log:*`, documenti chunked: il loro ts viene da
        #      `_zipinfo_ts()`, cioè dal TIMESTAMP DEL FILE nello zip, non da un messaggio.
        #      La (3) le avrebbe dichiarate tutte 'messaggio' → «ts pieno ⇒ messaggio» è
        #      falso per quasi due terzi dell'archivio, e lo era già prima di noi.
        #      ⚠️ La prima stesura di questo commento diceva «221.514 su 222.651»: era la
        #      MISURA SBAGLIATA, e per un motivo che vale più della cifra — la query filtrava
        #      `project NOT LIKE 'proj:%'` assumendo un prefisso che in questo DB NON ESISTE
        #      (i project sono nomi liberi: `_chat`, `vps1777`, `dasboard dart mcp`…), quindi
        #      contava come «non-conversazione» anche tutte le conversazioni vere. Il numero
        #      gonfiato *rafforzava* la conclusione giusta, ed è per questo che non stonava.
        # Resta (2): 'ignoto' è l'unica etichetta vera per un regime che non è più ricostruibile.
        # Il newest NON si rompe perché il filtro è NEGATIVO (`<> 'data-export'`): le righe
        # ignote con ts reale restano dentro. Il regime vero si assegnerà quando l'ingest
        # ri-scriverà le righe — l'unico istante in cui è noto.
        conn.execute("UPDATE messages SET ts_source='ignoto'")
    # la tabella `revisions` (D18) è CREATE IF NOT EXISTS nello _SCHEMA: eseguirlo basta
    # a dotarne anche i DB vecchi, senza toccare `messages`.
    if not missing:
        if ts_src_missing:
            conn.executescript(_SCHEMA)   # crea revisions/indici sui DB preesistenti
            return True
        return False
    for col in missing:
        conn.execute(f"ALTER TABLE messages ADD COLUMN {col} TEXT DEFAULT ''")
    # l'FTS external-content deve rispecchiare le colonne indicizzate: si rifà.
    conn.execute("DROP TABLE IF EXISTS messages_fts")
    conn.executescript(_SCHEMA)
    return True


# ══════════════════════════════════════════ VOICE-TAGGING — Fase 1 (speaker) ══
# Perché una FASE 1 da sola: `speaker` è un FATTO già presente nella fonte, `voice` è una
# STIMA che richiede euristiche e un golden-set (Fase 2). Separarle vuol dire che il dato
# certo entra subito e quello incerto entra quando è tarato — invece di aspettarsi a vicenda.

# Solo ciò che SAPPIAMO. Un sender non elencato NON diventa 'human' per somiglianza: la
# spec prevede anche i nomi Telegram come mittenti umani, ma da qui un nome di persona e
# un'etichetta di sistema sono indistinguibili — e indovinare è il difetto che queste
# colonne esistono per curare. Si taranno in Fase 2, col golden-set davanti.
_SPEAKER_NOTI = {
    "user": "human",
    "human": "human",
    "assistant": "assistant",
    # Il mandato a un subagent è di TIPO user ma l'ha scritto la macchina
    # (`_iter_claude_code` lo marca dal fatto: parent_tool_use_id/isSidechain).
    # speaker è «chi INVIA, un fatto»: il fatto è che invia la macchina.
    "mandato": "assistant",
    # L'output di uno strumento (tool_result) viaggia in Claude Code in un record di
    # TIPO user, ma non l'ha scritto né l'utente né il modello: l'ha prodotto il comando
    # (26/09/2026, misurato sul primario: l'83% delle righe `human` erano questo).
    # `_iter_claude_code` lo marca `strumento`; qui diventa il quarto valore dell'asse.
    "strumento": "tool",
    # Un turno che il PROGRAMMA inietta in un record user: notifiche di task finiti,
    # output di comandi locali, riassunti di compattazione, testi delle skill, messaggi
    # di altre sessioni (#293, 26/09/2026: 65% delle righe `human` rimaste dopo la cura
    # degli strumenti erano <task-notification>). `_iter_claude_code` lo marca `sistema`.
    "sistema": "system",
    # Un altro membro di un gruppo Telegram (27/09/2026, scelta di Neo): una persona, ma
    # non chi possiede l'archivio. `_tg_sender` lo marca `altro` SOLO quando il
    # proprietario è dichiarato; senza, nessuno viene marcato e resta 'unknown'.
    "altro": "other",
}


def speaker_da_sender(sender: str) -> str:
    """Traduce il `sender` della fonte nell'asse-mittente. Mai indovina: 'unknown'.

    `attachment` e `title` NON sono mittenti — sono nature della riga (misurato: 3.459 righe
    su 61.100 in un DB vivo). Mapparle su un mittente qualsiasi fabbricherebbe un'attribuzione
    che la fonte non contiene.
    """
    s = (sender or "").strip().lower()
    return _SPEAKER_NOTI.get(s, "unknown")


def popola_speaker(conn: sqlite3.Connection) -> int:
    """Deriva `speaker` da `sender` per le righe che non ce l'hanno. Ritorna quante ne ha scritte.

    Idempotente per costruzione: tocca **solo** `speaker=''`. Alla seconda esecuzione trova
    zero righe e scrive zero. Vale anche dopo un ingest nuovo (le righe nuove nascono con
    `speaker=''` e vengono derivate al passaggio successivo), quindi non serve toccare
    `write_rows` né la forma a 9 colonne delle tuple.
    """
    scritte = 0
    mittenti = [r[0] for r in conn.execute(
        "SELECT DISTINCT sender FROM messages WHERE speaker=''")]
    for snd in mittenti:
        cur = conn.execute(
            "UPDATE messages SET speaker=? WHERE speaker='' AND sender IS ?",
            (speaker_da_sender(snd), snd))
        scritte += cur.rowcount
    return scritte


# ═══════════════════════════════════ VOICE-TAGGING — Fase 2 (classify_voice) ══
# `speaker` è un FATTO (sta nella fonte). `voice` è una STIMA: la calcola questa
# euristica, deterministica e stdlib-only — NIENTE LLM nell'indexer, così un
# re-ingest sugli stessi dati dà sempre lo stesso risultato.
#
# 🔑 IL PRINCIPIO DI TARATURA, vincolante e asimmetrico (spec §2):
#   FALSI NEGATIVI ACCETTABILI · FALSI POSITIVI CARI.
#   Meglio un incollato marcato `own` (resta la cintura comportamentale: chi cerca
#   un'identità apre comunque il contesto) che una frase VERA di Neo marcata
#   `pasted`. Perciò le regole 2 e 3 esigono segnali FORTI, e in dubbio si tace.
#
# ⚠️ IL PERIMETRO, ed è la parte che si dimentica (spec §8): queste soglie sono
#   tarate sul corpus claude.ai. Su un corpus diverso il tasso di falsi positivi
#   VA RI-MISURATO prima di fidarsene — misurato allora: il flag «(mm:ss)» dava
#   50/50 di falsi positivi sui NOSTRI orari, dove i due punti sono un'ora e non
#   un timestamp video. Una bandiera giusta altrove afferma più di quanto sa qui.
#
# 📌 QUESTA FASE NON È AGGANCIATA ALL'INGEST, ed è deliberato: la funzione esiste
#   ed è provata, ma `voice` resta '' finché la Fase 3 non decide DOVE chiamarla.
#   Un campo popolato sembra sempre popolato apposta.

# ✅ SOGLIE TARATE SUL GOLDEN SET (27/08/2026 — campione cieco da 46 messaggi,
#   37 giudizi confidenti dell'owner; il gold vive FUORI dal repo, vedi ATTESI in
#   tools/doc-riferimenti.py). Prima della taratura erano provvisorie (02/08) e la
#   misura le ha giudicate: accordo 20/37, con DUE difetti strutturali:
#   · `character` dal solo nome progetto: 0/8 — il nome dice il DOMINIO («GDR»),
#     non che QUESTO messaggio è recitato: dentro quel progetto l'owner apre PR e
#     parla in voce propria. Quattro falsi CARI (own→character), i più vietati.
#   · `pasted_ai` mai emessa su 8 casi veri — la regola assumeva AI=inglese, ma
#     le AI di questo corpus scrivono ITALIANO: i casi veri sono prompt-template
#     («Sei uno scrittore…», «Ruolo:», «# Steps») e tick di automazioni.
#   Dopo la taratura (stesso gold): accordo 30/37, falsi cari 0. Il gold è ora il
#   test di accettazione: tools/tests/test_voice_golden.py (skippa dove il gold
#   non c'è — contiene giudizi su messaggi privati).
# 🔑 PERCHÉ LA DATA E LA PAROLA STANNO QUI e non sul bus (richiesta di abdd732a,
#   accolta): una decisione che vive solo in un messaggio **decade in silenzio** —
#   misurato allora su «findings.yml NON entra nel corpus», che era una misura vera
#   e due round dopo era dentro senza che nessuno l'avesse revocata.
TS_VIDEO_MIN = 2          # timestamp «(m:ss)» ravvicinati per sospettare un transcript
EN_BLOCCO_MIN = 25        # parole di un blocco inglese perché conti come blocco
EN_RATIO_MIN = 0.18       # quota di stopword inglesi sopra cui il blocco è EN
PROSA_PROPRIA_MAX = 0.30  # sotto questa quota di prosa propria: cornice, non testo
QUOTE_FENCE_MIN = 0.50    # quota citata sopra cui si alza il flag `quote_fence`
TEMPLATE_SEGNALI_MIN = 3  # segnali strutturali perché un testo SENZA incipit di ruolo conti da template

_RE_TS = re.compile(r"[(\[]?\b\d{1,2}:\d{2}(?::\d{2})?\b[)\]]?")
_RE_TRAP = re.compile(r"transcript|analyz|analisi|trascriz|pulizia|youtube", re.I)

# ── il confine mixed↔pasted_transcript (tarato sul gold il 28/08/2026) ─────────
# Il criterio dell'owner, letto nei 5 disaccordi del golden-set su questo
# confine: se PRIMA del materiale c'è una cornice sua («ottengo quanto segue:»,
# «questo il log ora:», «risposta:») il messaggio è MIXED; se il materiale parte
# al carattere zero (prompt di shell, <local-command-caveat>) senza una parola
# sua, è PASTED_TRANSCRIPT. Due guardiani STRETTI, per l'asimmetria della spec
# (falsi negativi accettabili, falsi positivi cari): il downgrade ②→mixed esige
# una cornice che PARLI ITALIANO (un log che inizia «flutter:» non è una
# cornice), l'upgrade ③→transcript esige il marcatore-macchina a inizio testo.
# Nessuno dei due tocca mai `own`.
_RE_MAT_INIZIO = re.compile(
    r"^(?:<local-command-caveat>"          # il blocco-caveat dei comandi locali
    r"|[\w.-]+@[\w.-]+:[^\n]{0,120}[$#]"   # prompt di shell (user@host:path$)
    r"|PS [A-Z]:\\"                        # prompt PowerShell
    r"|\$ |```)")
_IT_CORNICE = frozenset((
    "questo", "questa", "ecco", "risposta", "output", "ottengo", "segue",
    "quanto", "ora", "il", "la", "log", "errore", "succede", "dice", "esce"))


def _cornice_propria(testo: str) -> bool:
    """C'è un incipit dell'owner prima del materiale? Segmento corto che chiude
    con ':' e contiene almeno una parola italiana della cornice — «risposta:» sì,
    «flutter:» no. Stretto di proposito: in dubbio, niente cornice."""
    t = testo[len("[human] "):] if testo.startswith("[human] ") else testo
    t = t.lstrip()
    seg = t.split(":", 1)[0]
    if not (0 < len(seg) <= 60) or ":" not in t:
        return False
    parole = [p.strip(".,;!?()[]\"'").lower() for p in seg.split()]
    return any(p in _IT_CORNICE for p in parole)


def _materiale_da_subito(testo: str) -> bool:
    """Il testo parte col materiale-macchina al carattere zero (nessuna parola
    dell'owner prima)? Marcatori stretti: shell, PowerShell, caveat, fence."""
    t = testo[len("[human] "):] if testo.startswith("[human] ") else testo
    return bool(_RE_MAT_INIZIO.match(t.lstrip()))
_RE_CHARACTER = re.compile(r"gdr|roleplay|agora|simposio|partita", re.I)
_RE_FENCE = re.compile(r"^\s*(>|```)", re.M)
# Recitazione NEL TESTO: azione RP fra asterischi SINGOLI (*si siede al tavolo*).
# Il lookahead/behind esclude i **grassetti**, che sono markdown normale.
_RE_RECITA = re.compile(r"(?<!\*)\*(?!\*)[^*\n]{2,60}(?<!\*)\*(?!\*)")
# Tick di automazione: il testo APRE con un header quadro che nomina TICK
# («[CRON TICK Linux — …]»). È un template macchina re-iniettato, mai voce propria.
_RE_TICK = re.compile(r"^\[[^\]\n]{0,80}TICK[^\]\n]{0,80}\]")
# Prompt-template in ITALIANO: incipit di assegnazione di ruolo, con tolleranza per
# un prefisso quadro dell'ingest («[human] Role: Sei un esperto…»).
_RE_RUOLO = re.compile(
    r"^(?:\[[^\]\n]{1,40}\]\s*)?(?:Sei un[oa']?\s|Agisci come\s|(?:Role|Ruolo)\s*:)")
# Segnali strutturali da template (heading, elenco numerato, grassetti, etichette
# di sezione): ne servono TEMPLATE_SEGNALI_MIN distinti se manca l'incipit di ruolo.
# ⚠️ L'ancora non è solo `^`: un ingest di questo corpus COLLASSA le newline in
#   doppi spazi (misurato sul golden set: 35k char, zero \n) — lì `re.M` non vede
#   mai un inizio riga. Il confine accettato è «inizio riga O doppio spazio».
_A = r"(?:^|(?<=\s\s))"  # confine di riga sopravvissuto al collasso delle newline
_RE_T_HEAD = re.compile(_A + r"#{1,4}\s+\S", re.M)
_RE_T_NUM = re.compile(_A + r"\d+\.\s+\S", re.M)
_RE_T_BOLD = re.compile(r"\*\*[^*\n]+\*\*")
_RE_T_LABEL = re.compile(
    _A + r"(?:Role|Ruolo|Capacity|Compito|Requirement|Task|Obiettivo|Contesto|Output|Formato|Steps?)\s*:",
    re.M | re.I)
_EN_STOP = {"the", "of", "and", "to", "in", "is", "it", "that", "for", "with",
            "as", "on", "this", "be", "are", "by", "from", "which", "you", "not",
            "have", "has", "was", "were", "can", "will", "would", "should"}


def _voce_scheda_recupero(testo: str, sender: str, project: str, flags: list[str]) -> tuple | None:
    """Regola ⓪: una scheda di Recupero Sessioni non è una voce."""
    # ⓪ scheda di Recupero Sessioni (contratto `recupero/` R1, 24/09/2026): un record
    #    COMPOSTO da una macchina, che però cita [verbatim] le ultime parole dell'owner
    #    e dell'assistente. Nessuna voce è sua: lasciata alle regole sotto, heading e
    #    grassetti della scheda la farebbero uscire `pasted_ai` (①c) — cioè una riga
    #    che contiene frasi VERE dell'owner marcata «incollata da un'AI», il falso
    #    positivo più caro che il principio vieta. 'unknown' è il giudizio onesto
    #    («guardata, non è una voce»), e la bandiera dice perché.
    if (sender or "").strip().lower() == "recupero":
        return ("unknown", _quota_citata(testo), 0.0, ["scheda_recupero"])
    return None


def _voce_recita(testo: str, sender: str, project: str, flags: list[str]) -> tuple | None:
    """Regola ①: progetto GDR e recitazione nel testo. Senza recita lascia la bandiera e prosegue."""
    # ① character — il project GDR da solo NON basta più: sul golden set (27/08) la
    #    regola «il PROGETTO lo dichiara» ha fatto 0/8, con 4 own veri marcati
    #    character — i falsi più CARI che il principio vieta. Il nome del progetto
    #    dice il DOMINIO, non che QUESTO messaggio è recitato: dentro «GDR» l'owner
    #    apre PR e dà istruzioni in voce propria. Ora servono DUE segnali: il
    #    progetto E la recitazione nel testo (azione RP fra asterischi singoli).
    #    Il dialogo teatrale «Nome: battuta» è stato provato e SCARTATO: i log
    #    incollati («Error:», «Loaded:») hanno la stessa forma. Falso negativo
    #    accettabile, come da principio.
    if project and _RE_CHARACTER.search(project):
        flags.append("project_gdr")
        if _RE_RECITA.search(testo):
            return ("character", 0.0, 0.7, flags + ["recita"])
        # niente recita nel testo → si CONTINUA con le altre regole: il messaggio
        # è quasi sempre la voce propria di chi lavora SUL progetto.
    return None


def _voce_tick(testo: str, sender: str, project: str, flags: list[str]) -> tuple | None:
    """Regola ①b: il tick di un'automazione."""
    # ①b pasted_ai — tick di automazione: un header «[… TICK …]» in apertura è un
    #    template macchina re-iniettato da un cron, mai la voce di chi scrive.
    #    (golden set: 2 casi veri, entrambi con questo header, entrambi mancati
    #    dalla regola vecchia che assumeva AI=inglese.)
    if _RE_TICK.match(testo):
        return ("pasted_ai", _quota_citata(testo), 0.8, flags + ["cron_tick"])
    return None


def _voce_template(testo: str, sender: str, project: str, flags: list[str]) -> tuple | None:
    """Regola ①c: un prompt-template in italiano, su chi non è l'assistente."""
    # ①c pasted_ai — prompt-template in ITALIANO. La regola ③ (blocco inglese)
    #    assumeva AI=inglese, ma le AI di questo corpus scrivono italiano: sul
    #    golden set `pasted_ai` non è MAI stata emessa contro 8 casi veri, che
    #    sono prompt-template («Sei uno scrittore…», «Ruolo:», «# Steps»).
    #    Segnali richiesti, in alternativa: l'incipit di assegnazione di ruolo,
    #    OPPURE ≥ TEMPLATE_SEGNALI_MIN segnali strutturali distinti (heading +
    #    elenco numerato + grassetti/etichette). Solo su speaker human/unknown:
    #    per un assistant heading e grassetti sono la prosa normale, e marcarla
    #    pasted_ai sarebbe il falso caro. Viene PRIMA della ② perché i template
    #    veri portano spesso una trascrizione ALLEGATA coi suoi timestamp: è il
    #    template a qualificare il messaggio, non l'allegato.
    if speaker_da_sender(sender) != "assistant":
        incipit = bool(_RE_RUOLO.match(testo))
        struttura = sum((bool(_RE_T_HEAD.search(testo)),
                         len(_RE_T_NUM.findall(testo)) >= 3,
                         len(_RE_T_BOLD.findall(testo)) >= 2,
                         len(_RE_T_LABEL.findall(testo)) >= 2))
        if incipit or struttura >= TEMPLATE_SEGNALI_MIN:
            flags.append("prompt_template")
            conf = 0.7 if incipit else 0.6
            return ("pasted_ai", _quota_citata(testo), conf, flags)
    return None


def _voce_trascrizione(testo: str, sender: str, project: str, flags: list[str]) -> tuple | None:
    """Regola ②: una trascrizione incollata (timestamp ripetuti, titolo-trappola), o incorniciata."""
    # ② pasted_transcript — timestamp ravvicinati, o un titolo-trappola nel project.
    #    ⚠️ Il timestamp da solo NON basta: «alle 14:30» è un orario. Serve la
    #    RIPETIZIONE (≥ TS_VIDEO_MIN), che un orario in prosa non produce.
    ts = _RE_TS.findall(testo)
    trap = bool(project and _RE_TRAP.search(project))
    if trap:
        flags.append("trap_title")
    if len(ts) >= TS_VIDEO_MIN:
        flags.append("video_ts")
    if (len(ts) >= TS_VIDEO_MIN and trap) or len(ts) >= TS_VIDEO_MIN * 3:
        # due segnali indipendenti, oppure uno solo ma molto forte.
        # Ma se PRIMA del materiale c'è la cornice dell'owner («ottengo quanto
        # segue:») la trascrizione è INCORNICIATA: è il suo mixed, non un puro
        # incollato — 3 disaccordi su 7 del gold stavano tutti qui (28/08/2026).
        if speaker_da_sender(sender) == "human" and _cornice_propria(testo):
            flags.append("cornice_propria")
            return ("mixed", _quota_citata(testo), 0.6, flags)
        conf = 0.8 if trap else 0.6
        return ("pasted_transcript", _quota_citata(testo), conf, flags)
    return None


def _voce_blocco_inglese(testo: str, sender: str, project: str, flags: list[str]) -> tuple | None:
    """Regola ③: un blocco inglese lungo in un messaggio a dominanza italiana."""
    # ③ pasted_ai — un blocco inglese lungo dentro un messaggio a dominanza italiana.
    parole = testo.split()
    if len(parole) >= EN_BLOCCO_MIN:
        basse = [p.strip(".,;:!?()[]\"'").lower() for p in parole]
        ratio = sum(1 for p in basse if p in _EN_STOP) / max(len(basse), 1)
        if ratio >= EN_RATIO_MIN:
            flags.append("en_in_it")
            # su un mittente umano è `mixed` e non `pasted_ai`: l'umano ha scritto
            # la cornice, l'AI il materiale — ed è il caso-scuola (spec §0).
            # A meno che la cornice NON esista: se il materiale parte al
            # carattere zero (prompt di shell, <local-command-caveat>) non c'è
            # nessuna parola dell'owner — è un dump, e il suo nome è
            # pasted_transcript (2 disaccordi su 7 del gold, 28/08/2026).
            if speaker_da_sender(sender) == "human":
                if _materiale_da_subito(testo):
                    flags.append("senza_cornice")
                    return ("pasted_transcript", _quota_citata(testo), 0.6, flags)
                return ("mixed", _quota_citata(testo), 0.5, flags)
            return ("pasted_ai", _quota_citata(testo), 0.6, flags)
    return None


# L'ORDINE È LA PRECEDENZA (spec §2): la prima regola che decide chiude. Ognuna riceve le bandiere
# alzate da quelle prima e può alzarne di sue anche quando non decide (① e ② lo fanno).
_REGOLE_VOCE = (_voce_scheda_recupero, _voce_recita, _voce_tick, _voce_template,
                _voce_trascrizione, _voce_blocco_inglese)


def classify_voice(content: str, sender: str = "", project: str = "") -> tuple:
    """Stima la NATURA del contenuto. Ritorna (voice, quoted_share, conf, flags).

    Ordine di precedenza dalla spec §2. Ogni regola alza le sue bandiere, e le
    bandiere sono l'AUTOPSIA del verdetto: senza, `voice` sarebbe un'etichetta di
    cui non si può discutere. In dubbio ritorna `own`/`unknown`, mai `pasted`.
    """
    testo = content or ""
    flags: list[str] = []
    if not testo.strip():
        return ("unknown", 0.0, 0.0, [])

    for regola in _REGOLE_VOCE:
        esito = regola(testo, sender, project, flags)
        if esito is not None:
            return esito

    # ⑤ mixed — cornice + materiale: poca prosa propria e molto citato.
    quota = _quota_citata(testo)
    if quota >= QUOTE_FENCE_MIN:
        flags.append("quote_fence")
    if quota > (1 - PROSA_PROPRIA_MAX):
        return ("mixed", quota, 0.5, flags)

    # ⑥ own — default per chi scrive di suo, senza bandiere.
    if speaker_da_sender(sender) in ("human", "assistant"):
        return ("own", quota, 0.9 if not flags else 0.5, flags)

    # ⑦ unknown — nessuna regola confidente.
    return ("unknown", quota, 0.0, flags)


def popola_voice(conn: sqlite3.Connection, batch: int = 2000) -> int:
    """Applica `classify_voice` alle righe non ancora classificate. Ritorna quante ne ha scritte.

    🔴 PERCHÉ ESISTE, e perché è un difetto trovato attaccando la Fase 3 (02/08).
    La Fase 2 ha prodotto `classify_voice` e i suoi test, **e si è fermata lì**: la
    funzione era chiamata SOLO dai test, da nessun punto del codice di produzione.
    ⇒ la colonna `voice` era vuota su **tutto** l'archivio, e i filtri `voice:` della
    Fase 3 avrebbero risposto ZERO a ogni interrogazione — indistinguibile da «non
    esistono righe di quel tipo». **Un filtro su una colonna mai popolata è il verde
    che mente nella sua forma più pulita**: nessun errore, nessun log, solo un
    risultato vuoto e credibile.
    📌 `popola_speaker` era agganciata (r.706), questa no: la Fase 2 sembrava fatta
    perché aveva la funzione e i test — le due cose che si guardano.

    ⚠️ NON è agganciata a `_ensure_v3` come `popola_speaker`, ed è deliberato:
    derivare `speaker` costa una `UPDATE` per mittente distinto (una manciata),
    mentre questa **legge il `content` di ogni riga**. Farla a ogni apertura di DB
    sarebbe un costo pagato sempre per un lavoro che serve una volta. Va chiamata
    dopo un ingest e dalla migrazione.

    🛡️ IL CONFINE FRA I DUE VUOTI (condizione posta da `71d540e6` firmando i nomi, e
    accolta qui):
        voice = ''         → NON CLASSIFICATA: nessuno l'ha guardata
        voice = 'unknown'  → GUARDATA e non riconosciuta: è un giudizio, con la sua
                             incertezza in `voice_conf`
    Sono due stati diversi e questa funzione li tiene diversi: filtra su `voice=''`
    (quindi non ri-classifica mai ciò che è già stato deciso) e non scrive mai `''`.
    *Se collassassero in un nome solo, chi cerca `voice:unknown` crederebbe di avere
    «le righe difficili» mentre ha «le righe mai lette».*
    """
    scritte = 0
    while True:
        righe = conn.execute(
            "SELECT rowid, content, sender, project FROM messages WHERE voice='' LIMIT ?",
            (batch,)).fetchall()
        if not righe:
            break
        agg = []
        for rid, content, sender, project in righe:
            v, quota, conf, flags = classify_voice(content or "", sender or "", project or "")
            # 🛡️ GUARDIA ANTI-LOOP, e non è teorica: il `while` esce solo quando
            # `voice=''` non trova più righe. Se una regola futura tornasse `''`, la
            # riga resterebbe eleggibile e questo ciclo non finirebbe mai — su un DB
            # da 61k righe sarebbe un blocco silenzioso dell'ingest, non un errore.
            # Meglio classificarla `unknown` (che è vero: l'abbiamo guardata) che
            # girare a vuoto.
            # `content_flags` è dichiarata «json» nello schema (r.242) e `classify_voice`
            # torna una LISTA: va serializzata qui. E `[]` NON è `''` — è la stessa
            # distinzione di `voice`: «calcolato, nessuna bandiera» contro «mai calcolato».
            agg.append((v or "unknown", quota, conf, json.dumps(flags or []), rid))
        conn.executemany(
            "UPDATE messages SET voice=?, quoted_share=?, voice_conf=?, content_flags=? "
            "WHERE rowid=?", agg)
        scritte += len(agg)
    return scritte


def retag_voice(conn: sqlite3.Connection, *, scrivi: bool = False,
                batch: int = 2000) -> dict:
    """Ri-classifica TUTTE le righe (non solo le non classificate) e riporta il delta.

    Fase 4 della spec. Serve quando le soglie cambiano: `popola_voice` per
    costruzione non tocca ciò che è già stato deciso — giustamente, o ogni ritocco
    riscriverebbe in silenzio giudizi presi. Questa invece riscrive apposta, e per
    questo NON scrive di default.

    🛡️ IL DEFAULT È A SECCO, ed è la scelta che conta qui: un comando che riscrive
    61.100 righe non deve poter partire per una svista. `scrivi=False` calcola
    tutto — quindi il delta è reale, non stimato — e non salva niente.

    ⭐ IL DELTA È ESSO STESSO UN DATO (spec §4, [A §6]): «quante voci-terze si
    nascondono» si legge in `cambiate`, non nella distribuzione finale. Due
    tarature che producono la stessa distribuzione possono aver spostato righe
    diverse, e senza il delta le due sono indistinguibili.

    Ritorna {righe, prima:{voice:n}, dopo:{voice:n}, cambiate, scritto:bool}.
    """
    prima = {v or "": n for v, n in conn.execute(
        "SELECT voice, count(*) FROM messages GROUP BY voice")}
    dopo: dict[str, int] = {}
    cambiate = 0
    righe_tot = 0
    agg_totale: list = []
    off = 0
    while True:
        righe = conn.execute(
            "SELECT rowid, content, sender, project, voice FROM messages "
            "ORDER BY rowid LIMIT ? OFFSET ?", (batch, off)).fetchall()
        if not righe:
            break
        off += len(righe)
        for rid, content, sender, project, vecchio in righe:
            v, quota, conf, flags = classify_voice(content or "", sender or "", project or "")
            v = v or "unknown"
            dopo[v] = dopo.get(v, 0) + 1
            righe_tot += 1
            if v != (vecchio or ""):
                cambiate += 1
            agg_totale.append((v, quota, conf, json.dumps(flags or []), rid))
    if scrivi and agg_totale:
        for i in range(0, len(agg_totale), batch):
            conn.executemany(
                "UPDATE messages SET voice=?, quoted_share=?, voice_conf=?, "
                "content_flags=? WHERE rowid=?", agg_totale[i:i + batch])
    return {"righe": righe_tot, "prima": prima, "dopo": dopo,
            "cambiate": cambiate, "scritto": bool(scrivi and agg_totale)}


def _quota_citata(testo: str) -> float:
    """Quota 0-1 di righe citate (`>` o dentro un fence). Quantifica il `mixed`."""
    righe = [r for r in testo.splitlines() if r.strip()]
    if not righe:
        return 0.0
    citate = sum(1 for r in righe if _RE_FENCE.match(r))
    return round(citate / len(righe), 3)


def _ensure_v3(conn: sqlite3.Connection) -> bool:
    """Aggiunge le colonne del voice-tagging a un DB v2. Idempotente.

    ⚠️ NESSUNA delle colonne nuove entra nell'FTS in questa fase, ed è deliberato: metterle
    nell'indice impone un DROP+rebuild della tabella FTS su ogni archivio vivo — costoso, e
    inutile finché non esistono i filtri che le interrogano (Fase 3). È la stessa scelta già
    presa qui per `ts_source`, e per la stessa ragione.
    """
    have = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
    nuove = (("speaker", "TEXT DEFAULT ''"), ("voice", "TEXT DEFAULT ''"),
             ("quoted_share", "REAL DEFAULT 0"), ("voice_conf", "REAL DEFAULT 0"),
             ("content_flags", "TEXT DEFAULT ''"))
    mancanti = [(c, d) for c, d in nuove if c not in have]
    for col, decl in mancanti:
        conn.execute(f"ALTER TABLE messages ADD COLUMN {col} {decl}")
    popola_speaker(conn)
    _ensure_indice_voce(conn)     # qui e non nello _SCHEMA: su un DB v2 le colonne nascono adesso
    return bool(mancanti)


def _ensure_sessioni_filoni(conn: sqlite3.Connection) -> bool:
    """Porta la tabella `sessioni` dalla chiave `sessionId` alla chiave
    `(sessionId, file)`. Idempotente: su una tabella che ha già la chiave nuova (o
    che non esiste) non fa niente e ritorna False; True se ha migrato.

    PERCHÉ (25/09/2026, misurato sul primo DB vero): `recupero/sessioni.tsv` ha una
    riga per FILE, e una sessione in collisione ne ha più d'uno (i filoni
    `sessions/<sid>__fN.jsonl`). Con la chiave sul solo id l'INSERT OR REPLACE ne
    teneva l'ultimo: 1.300 righe per 1.303 schede, tre filoni spariti SENZA lapide.

    COME: SQLite non cambia la chiave primaria di una tabella con un ALTER, quindi
    la si RICREA — rinomina della vecchia, CREATE con la chiave nuova (la stessa
    dello _SCHEMA, non una copia), ricopia di TUTTE le righe, DROP della vecchia —
    dentro un SAVEPOINT: o tutto o niente. Nessuna riga si perde: la chiave vecchia
    era unica su `sessionId`, quindi lo è a maggior ragione su `(sessionId, file)`
    (un `file` NULL diventa '' perché la colonna ora è NOT NULL). I filoni che la
    chiave vecchia aveva già schiacciato NON tornano da soli: li riporta un
    re-ingest del bundle, che ora li tiene tutti."""
    pk = tuple(r[1] for r in sorted(conn.execute("PRAGMA table_info(sessioni)"),
                                    key=lambda r: r[5]) if r[5])
    if pk != ("sessionId",):
        return False              # tabella assente (la crea lo _SCHEMA) o già migrata
    nomi = _TABELLE_RECORD["sessioni"] + ("ingest_date",)
    cols = ", ".join(nomi)
    sel = ", ".join("COALESCE(file, '')" if c == "file" else c for c in nomi)
    crea = re.search(r"CREATE TABLE IF NOT EXISTS sessioni\(.*?\n\);", _SCHEMA, re.S)
    if crea is None:              # lo _SCHEMA e questa funzione devono parlarsi
        raise RuntimeError("_SCHEMA senza la CREATE di `sessioni`: migrazione impossibile")
    conn.execute("SAVEPOINT migra_sessioni_filoni")
    try:
        conn.execute("DROP TABLE IF EXISTS _sessioni_chiave_vecchia")
        conn.execute("ALTER TABLE sessioni RENAME TO _sessioni_chiave_vecchia")
        conn.execute(crea.group(0))
        conn.execute(f"INSERT INTO sessioni({cols}) SELECT {sel} FROM _sessioni_chiave_vecchia")
        conn.execute("DROP TABLE _sessioni_chiave_vecchia")
    except BaseException:
        conn.execute("ROLLBACK TO migra_sessioni_filoni")
        conn.execute("RELEASE migra_sessioni_filoni")
        raise
    conn.execute("RELEASE migra_sessioni_filoni")
    return True


def _ensure_speaker_strumenti(conn: sqlite3.Connection) -> int:
    """Porta ai DB già caricati la cura del 26/09/2026: le righe `user` fatte di soli
    tool_result diventano `sender='strumento'`, `speaker='tool'`. Ritorna quante ne ha
    cambiate. Idempotente: alla seconda passata restano candidate solo le parole vere
    dell'utente, che il criterio lascia dove sono.

    È una MIGRAZIONE e non un re-ingest perché il testo non cambia: `sender` e
    `speaker` non stanno nell'FTS né nei vettori, quindi l'indice lessicale e quello
    semantico restano validi. Il criterio è lo stesso dell'ingest
    (`_parola_utente_in_tool_result`), in Python e non in SQL: una copia della regola
    in un altro linguaggio invecchierebbe da sola. `content=''` è la stessa condizione
    di `not blocks.text`. Sui DB senza la colonna `speaker` non fa niente: la
    derivazione la farà `popola_speaker` dopo `_ensure_v3`."""
    have = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
    if not {"speaker", "tools", "sender"} <= have:
        return 0
    da_cambiare = [
        rid for rid, tools in conn.execute(
            "SELECT rowid, tools FROM messages"
            " WHERE sender='user' AND content='' AND tools<>''")
        if not _parola_utente_in_tool_result(tools or "")]
    for i in range(0, len(da_cambiare), 500):
        pezzo = da_cambiare[i:i + 500]
        conn.execute(
            "UPDATE messages SET sender='strumento', speaker=? WHERE rowid IN (%s)"
            % ",".join("?" * len(pezzo)), (speaker_da_sender("strumento"), *pezzo))
    return len(da_cambiare)


def _ensure_speaker_sistema(conn: sqlite3.Connection) -> int:
    """Porta ai DB già caricati la cura di #293: le righe `user` col testo che
    comincia con una forma del programma diventano `sender='sistema'`,
    `speaker='system'`. Ritorna quante ne ha cambiate; idempotente.

    Nei DB i campi del record (`origin`, `isMeta`) non sono stati conservati: qui
    decide solo la forma del testo, ancorata all'inizio. Un turno che il programma
    marcava solo col campo e con un testo senza forma riconoscibile resta `human`
    finché un re-ingest non lo rilegge dalla fonte: lo dice ARCHIVE.md."""
    have = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
    if not {"speaker", "sender"} <= have:
        return 0
    da_cambiare = [
        rid for rid, testo in conn.execute(
            "SELECT rowid, content FROM messages WHERE sender='user' AND content<>''")
        if _forma_del_programma(testo or "")]
    for i in range(0, len(da_cambiare), 500):
        pezzo = da_cambiare[i:i + 500]
        conn.execute(
            "UPDATE messages SET sender='sistema', speaker=? WHERE rowid IN (%s)"
            % ",".join("?" * len(pezzo)), (speaker_da_sender("sistema"), *pezzo))
    return len(da_cambiare)


def _ensure_parole_dopo_l_ora(conn: sqlite3.Connection) -> int:
    """Ridà a chi scrive i messaggi che la regola di prima dava al programma perché cominciavano con l'avviso dell'ora
    («<system-reminder>Message sent at …»). Solo quella forma: un altro avviso seguito da testo può venire da un record che
    il programma marcava, e nel DB quel campo non c'è più. Ritorna quante; idempotente."""
    have = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
    if not {"speaker", "sender", "voice"} <= have:
        return 0
    righe = [(rid, testo, project) for rid, testo, project in conn.execute(
        "SELECT rowid, content, project FROM messages WHERE speaker='system' AND sender='sistema' "
        "AND content LIKE '<system-reminder>Message sent at %'") if not _forma_del_programma(testo)]
    for rid, testo, project in righe:
        v, quota, conf, flags = classify_voice(testo, "user", project or "")
        conn.execute("UPDATE messages SET sender='user', speaker=?, voice=?, quoted_share=?, voice_conf=?, content_flags=? "
                     "WHERE rowid=?", (speaker_da_sender("user"), v, quota, conf, json.dumps(flags or []), rid))
    return len(righe)


def _ensure_indice_project(conn: sqlite3.Connection) -> bool:
    """Crea `idx_project` sui DB nati prima che lo _SCHEMA lo dichiarasse. True se l'ha
    creato. (Un ingest lo crea da sé, perché esegue lo _SCHEMA; questo serve ai DB in cui
    non si scrive più, via `archive-migra`.)"""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_project'"
                    ).fetchone():
        return False
    conn.execute("CREATE INDEX idx_project ON messages(project)")
    return True


def _ensure_indice_voce(conn: sqlite3.Connection) -> bool:
    """Crea `idx_voce` se manca: chi parla e di chi è la voce, senza aprire i messaggi. True se l'ha creato.

    Una ricerca filtrata su chi parla apriva ogni riga trovata per leggerne una colonna: sull'archivio più grande 85.000
    messaggi e 13,6 s a cache fredda, 1 s con questo indice, con gli stessi risultati (02/01/2027). Le tre colonne sono
    quelle dei filtri di archive-mcp (`fts._filtri_voce`), che lo usa solo se c'è."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_voce'").fetchone():
        return False
    conn.execute("CREATE INDEX idx_voce ON messages(speaker, voice, quoted_share)")
    return True


def migra_derivate(db_path: Union[str, Path], *, scrivi: bool = False) -> dict:
    """Applica a un DB esistente, SENZA ingest, le migrazioni delle colonne derivate
    (oggi: gli output degli strumenti e i turni del programma), crea gli indici per
    etichetta e per voce se mancano, e riporta il delta di `speaker`.

    Serve per i DB che nessun ingest riaprirà: l'aggancio in `write_rows` cura solo
    quelli in cui si scrive ancora. 🛡️ A SECCO per default, come `--retag`: il delta
    è misurato su una transazione vera e poi annullata, quindi non è una stima."""
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    try:
        have = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
        if "speaker" not in have:
            raise ValueError(
                f"{db_path}: il DB non ha la colonna `speaker` (schema precedente al "
                "voice-tagging). Lo porta avanti il prossimo ingest, oppure "
                "`migrate_v2_to_v3` e poi di nuovo `--migra`.")
        def _conta() -> dict:
            return {sp or "": n for sp, n in conn.execute(
                "SELECT speaker, count(*) FROM messages GROUP BY speaker")}
        prima = _conta()
        conn.execute("BEGIN")
        try:
            n = _ensure_speaker_strumenti(conn)
            n_sistema = _ensure_speaker_sistema(conn)
            ridate = _ensure_parole_dopo_l_ora(conn)
            indice, indice_voce = _ensure_indice_project(conn), _ensure_indice_voce(conn)
            dopo = _conta()
            conn.execute("COMMIT" if scrivi else "ROLLBACK")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        return {"strumenti": n, "sistema": n_sistema, "ridate": ridate,
                "indice_project": indice, "indice_voce": indice_voce,
                "speaker_prima": prima, "speaker_dopo": dopo, "scritto": bool(scrivi)}
    finally:
        conn.close()


def migrate_v2_to_v3(db_path: Union[str, Path]) -> bool:
    """Porta un DB allo schema v3 (colonne voice-tagging + `speaker` e `voice` derivati).

    Ritorna True se ha aggiunto colonne. NON ricostruisce l'FTS: le colonne nuove non sono
    indicizzate (vedi `_ensure_v3`), quindi l'indice esistente resta valido e intatto.

    📌 Classifica anche `voice`, e su un archivio esistente è il grosso del lavoro: qui
    la si paga una volta sola, che è esattamente il posto giusto. Senza questa chiamata
    un DB migrato avrebbe le colonne e nessun valore dentro — schema v3 e archivio muto.
    """
    conn = sqlite3.connect(str(db_path))
    try:
        migrato = _ensure_v3(conn)
        popola_voice(conn)
        conn.commit()
        return migrato
    finally:
        conn.close()


def migrate_v1_to_v2(db_path: Union[str, Path]) -> bool:
    """Migra un DB esistente allo schema v2 (colonne nuove + FTS ricostruita).

    Idempotente: su un DB già v2 non fa nulla e ritorna False. NON re-indicizza le
    fonti: i messaggi già presenti restano com'erano (tools/thinking vuoti). Per
    popolarli va ri-eseguito l'ingest sulla fonte originale — che è idempotente per
    `uuid` (INSERT OR REPLACE), quindi non duplica.
    """
    conn = sqlite3.connect(str(db_path))
    try:
        migrated = _ensure_v2(conn)
        if migrated:
            conn.execute("INSERT INTO messages_fts(messages_fts) VALUES ('rebuild')")
            conn.commit()
        return migrated
    finally:
        conn.close()


def count_rows(db_path: Union[str, Path]) -> int:
    """Numero di messaggi in un DB (per la UI). 0 se non leggibile/assente."""
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            return int(conn.execute("SELECT count(*) FROM messages").fetchone()[0])
        finally:
            conn.close()
    except sqlite3.Error:
        return 0


def set_meta(db_path: Union[str, Path], key: str, value: str) -> None:
    """Scrive una coppia nella scheda `meta` del DB (es. `description`). Read-write:
    la usano l'upload (admin) e il tool MCP `set_description`. Crea la tabella se
    manca (DB precedenti alla feature)."""
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)")
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                     (str(key), str(value)))
        conn.commit()
    finally:
        conn.close()


def get_meta(db_path: Union[str, Path], key: str, default: str = "") -> str:
    """Legge una coppia dalla scheda `meta` (es. `description`). `default` se assente
    o se il DB è precedente alla tabella."""
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (str(key),)).fetchone()
            return row[0] if row and row[0] is not None else default
        except sqlite3.OperationalError:
            return default  # DB precedente alla tabella meta
        finally:
            conn.close()
    except sqlite3.Error:
        return default


def count_skipped(db_path: Union[str, Path]) -> int:
    """Numero di record nel libro-mastro degli scarti (D3). 0 se assente/vecchio DB
    senza la tabella. Il conteggio non è più muto: si legge da qui e da `db_info`."""
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            return int(conn.execute("SELECT count(*) FROM skipped").fetchone()[0])
        except sqlite3.OperationalError:
            return 0  # DB precedente alla tabella skipped
        finally:
            conn.close()
    except sqlite3.Error:
        return 0


# ── La scheda costa: count(*) e GROUP BY su tabelle da centinaia di migliaia di
# righe, 11,5 GB di SQLite in tutto su una macchina con 4 GB di RAM (misurato il
# 20/09/2026 sulla VPS: 17-20 s per ogni DB di recupero, 2-4 MINUTI per il
# listato intero). Chiamata dentro un handler async senza thread, bloccava
# l'event loop del gateway: /health muto, container «unhealthy», la pagina
# /admin/archive «impallata» per chi la apriva. La scheda dipende SOLO dal file:
# la chiave (dimensione, mtime_ns) la invalida da sé a ogni re-index, upload o
# set_description (tutti scrivono il file). Niente TTL: un TTL mentirebbe in
# entrambi i versi.
_DB_INFO_CACHE: dict[str, tuple[tuple[int, int, int], dict]] = {}


def _sidecar(p: Path) -> bool:
    """`*.vec.db` è l'indice vettoriale a fianco di un archivio, non un archivio:
    senza `messages`, senza ruolo, non si cerca e non si elimina da qui."""
    return p.name.endswith(".vec.db")


# ───── P13 (11/10/2026): lo stato dell'indice per senso di ogni DB ─────
# Il timer notturno aggiorna i DB che un indice lo hanno già, e costruisce quelli messi in coda
# (docs/RICERCA-IBRIDA.md, «Attivare la ricerca per senso»). Senza questa colonna
# un DB senza indice, o cresciuto dopo l'ultima costruzione, spariva in silenzio dalla
# ricerca per senso. Si leggono solo tabelle normali (indice_meta, indice_righe): niente
# estensione vec0, e la cache sta sulle date di modifica dei due file.
_STATO_INDICE_CACHE: dict[str, tuple[tuple[int, int], dict]] = {}

_CURA_ASSENTE = "intanto si cerca per parole (docs/RICERCA-IBRIDA.md, «Attivare la ricerca per senso»)"


def _leggi_indice(db: Path, vec: Path, out: dict) -> None:
    """Riempie `out` con ciò che l'indice dice di sé e con le righe arrivate dopo. Un errore di sqlite sale."""
    cv = sqlite3.connect(f"file:{vec}?mode=ro", uri=True)
    try:
        meta = dict(cv.execute("SELECT chiave, valore FROM indice_meta"))
        out["generato"] = meta.get("generato")
        out["impronta"] = (meta.get("modello_impronta") or "")[:8] or None
        try:
            n, ultimo = cv.execute("SELECT count(*), max(msg_rowid) FROM indice_righe").fetchone()
        except sqlite3.OperationalError:
            n, ultimo = None, None
            out["stato"] = "senza_registro"
    finally:
        cv.close()
    out["messaggi"] = n if n is not None else (int(meta["messaggi"]) if str(meta.get("messaggi", "")).isdigit() else None)
    if ultimo is not None:
        cd = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            out["dopo"] = cd.execute("SELECT count(*) FROM messages WHERE rowid > ?",
                                     (ultimo,)).fetchone()[0]
        finally:
            cd.close()


def _verdetto_indice(db: Path, chiave: tuple[int, int], out: dict) -> None:
    """Da ciò che si è letto e dalle date dei due file: la cura, la nota, e se è da aggiornare."""
    if out["stato"] == "senza_registro":
        out["cura"] = ("indice vecchio, senza il registro che verifica i risultati: va "
                       "ricostruito sul PC (il timer lo rifiuta)")
    elif chiave[0] > chiave[1] and not out["dopo"]:
        # misurato l'11/10: un DB cambia anche per i metadati (ruolo, descrizione) senza
        # messaggi nuovi. La data del file da sola diceva «da aggiornare» a vuoto.
        out["nota"] = "il DB è cambiato dopo l'indice, ma solo nei metadati: nessuna riga nuova"
    elif chiave[0] > chiave[1]:
        out["stato"] = "da_aggiornare"
        out["cura"] = (f"lo aggiorna il timer notturno, o a mano: vps1777 indice-notturno "
                       f"--db {db.stem}")


def stato_indice(db_path: Union[str, Path], *, cache: bool = True) -> dict:
    """{stato, messaggi, dopo, generato, impronta, cura} dell'indice accanto a `db_path`.
    stato: assente · allineato · da_aggiornare · senza_registro · illeggibile."""
    db = Path(db_path)
    vec = db.with_suffix(".vec.db")
    if not vec.is_file():
        return {"stato": "assente", "cura": _CURA_ASSENTE}
    try:
        chiave = (db.stat().st_mtime_ns, vec.stat().st_mtime_ns)
    except OSError:
        return {"stato": "illeggibile", "cura": "il file non si legge"}
    if cache:
        hit = _STATO_INDICE_CACHE.get(str(db))
        if hit is not None and hit[0] == chiave:
            return dict(hit[1])
    out: dict = {"stato": "allineato", "messaggi": None, "dopo": None, "generato": None,
                 "impronta": None, "cura": "", "nota": ""}
    try:
        _leggi_indice(db, vec, out)
    except sqlite3.Error as exc:
        return {"stato": "illeggibile", "cura": f"l'indice non si legge: {exc}"}
    _verdetto_indice(db, chiave, out)
    if cache:
        _STATO_INDICE_CACHE[str(db)] = (chiave, dict(out))
    return out


def list_db_infos(db_dir: Union[str, Path], *, top: int = 5) -> list[dict]:
    """Le schede di tutti gli archivi di `db_dir` (ordinate per nome), sidecar
    esclusi. Unica fonte per /admin/archive e per la Mini App. Chiamarla da un
    thread (`asyncio.to_thread`): al primo giro paga il costo pieno."""
    d = Path(db_dir)
    if not d.is_dir():
        return []
    paths = [p for p in sorted(d.glob("*.db")) if p.is_file() and not _sidecar(p)]
    vivi = {str(p) for p in paths}
    for memo in (_DB_INFO_CACHE, _STATO_INDICE_CACHE):
        for k in [k for k in memo if k not in vivi]:
            memo.pop(k, None)  # DB eliminato: la sua scheda non resta in memoria
    return [db_info(p, top=top) for p in paths]


def db_info(db_path: Union[str, Path], *, top: int = 5, cache: bool = True) -> dict:
    """Scheda di un DB per le UI (admin + Mini App): righe, etichette distinte,
    le `top` etichette più popolose, dimensione file e ultima modifica.
    Robusto: DB assente o illeggibile → scheda a zero, mai un'eccezione.
    Con `cache` (default) la scheda si ricalcola solo se il file è cambiato."""
    import copy
    p = Path(db_path)
    key = None
    try:
        st = p.stat()
        key = (st.st_size, st.st_mtime_ns, top)
    except OSError:
        pass
    if cache and key is not None:
        hit = _DB_INFO_CACHE.get(str(p))
        if hit is not None and hit[0] == key:
            return copy.deepcopy(hit[1])
    out = _db_info_calcola(p, top=top)
    if cache and key is not None:
        _DB_INFO_CACHE[str(p)] = (key, copy.deepcopy(out))
    return out


def _db_info_calcola(p: Path, *, top: int) -> dict:
    """Il calcolo vero (le query). Vedi `db_info` per la cache."""
    out: dict = {"name": p.stem, "rows": 0, "labels": 0, "top": [],
                 "size": 0, "mtime": "", "skipped": 0, "description": "",
                 "ruolo": "", "illeggibile": ""}
    try:
        out["size"] = p.stat().st_size
        out["mtime"] = _file_ts(p)
    except OSError:
        pass
    try:
        conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        try:
            out["rows"] = int(conn.execute("SELECT count(*) FROM messages").fetchone()[0])
            out["labels"] = int(conn.execute(
                "SELECT count(DISTINCT project) FROM messages").fetchone()[0])
            out["top"] = [
                {"label": label or "", "rows": n}
                for label, n in conn.execute(
                    "SELECT project, count(*) FROM messages "
                    "GROUP BY project ORDER BY count(*) DESC, project LIMIT ?",
                    (max(0, top),),
                )
            ]
            try:
                out["skipped"] = int(conn.execute("SELECT count(*) FROM skipped").fetchone()[0])
            except sqlite3.OperationalError:
                pass  # DB precedente alla tabella skipped
            try:
                out["sightings"] = int(conn.execute("SELECT count(*) FROM sightings").fetchone()[0])
            except sqlite3.OperationalError:
                out["sightings"] = 0  # DB precedente alla tabella sightings
            try:
                r = conn.execute("SELECT value FROM meta WHERE key = 'description'").fetchone()
                out["description"] = (r[0] if r and r[0] else "")
                # #278 — il ruolo dichiarato, per la colonna della pagina admin.
                # Resta "" se nessuno l'ha dichiarato: la UI lo rende come
                # «non dichiarato», che è un'informazione, non un vuoto.
                r = conn.execute("SELECT value FROM meta WHERE key = 'ruolo'").fetchone()
                out["ruolo"] = (r[0] if r and r[0] else "")
            except sqlite3.OperationalError:
                pass  # DB precedente alla tabella meta
        finally:
            conn.close()
    except sqlite3.Error as exc:
        # «0 messaggi» e «non riesco a leggerlo» sono due schede diverse: senza questo campo
        # un DB rotto o occupato sembrava un archivio vuoto.
        out["illeggibile"] = f"{type(exc).__name__}: {exc}"[:200]
    return out


def find_db(db_dir: Union[str, Path], name: str) -> Union[Path, None]:
    """Path del DB `name` dentro db_dir — SOLO se combacia con lo stem di un
    *.db reale della dir (niente path traversal per costruzione: si confronta
    col listato, non si costruisce un path dall'input)."""
    d = Path(db_dir)
    if not name or not d.is_dir():
        return None
    for p in d.glob("*.db"):
        # mai un indice: `foo.vec` combacia con lo stem di `foo.vec.db`, e da «Elimina»
        # sarebbe sparito l'indice di un altro archivio
        if p.is_file() and p.stem == name and not _sidecar(p):
            return p
    return None


def togli_indice(db: Path) -> bool:
    """Toglie l'indice per senso accanto a un DB eliminato, coi file di lavoro di una costruzione
    interrotta (`.parziale`, `.parziale.copia`) e i resti di SQLite. True se l'indice c'era.
    Restavano sul disco coi vettori dei messaggi eliminati, invisibili alle pagine; un DB
    ricaricato con lo stesso nome veniva giudicato contro quello. I nomi di lavoro sono quelli di
    `costruisci_indice.py` (archive-mcp): i due servizi non condividono codice, una prova li confronta."""
    indice = db.with_name(db.stem + ".vec.db")
    c_era = False
    for f in (Path(f"{base}{resto}")
              for base in (db, indice, f"{indice}.parziale", f"{indice}.parziale.copia")
              for resto in ("", "-wal", "-shm", "-journal") if (base, resto) != (db, "")):
        try:
            f.unlink()
            c_era = c_era or f == indice
        except OSError:
            pass
    return c_era


# ── helper testo ─────────────────────────────────────────────────────────────

class Blocks(NamedTuple):
    """I pezzi di un messaggio, separati invece che buttati."""
    text: str       # il parlato
    tools: str      # tool_use + tool_result — LE AZIONI
    thinking: str   # il ragionamento dell'assistente


def _tool_line(b: dict) -> str:
    """Un blocco tool_use/tool_result reso una riga cercabile.

    `tool_use`  → "«Read» {\"file_path\": \"lib/main.dart\"}"  ← il dato che conta
    `tool_result` → il testo del risultato (può essere str o lista di blocchi)
    """
    kind = b.get("type")
    if kind == "tool_use":
        name = str(b.get("name") or "tool")
        inp = b.get("input")
        arg = inp if isinstance(inp, str) else json.dumps(inp, ensure_ascii=False) if inp else ""
        return f"{name} {arg}".strip()
    if kind == "tool_result":
        c = b.get("content")
        if isinstance(c, str):
            return c.strip()
        if isinstance(c, list):
            return "\n".join(
                str(x.get("text", "")) for x in c
                if isinstance(x, dict) and x.get("text")).strip()
        return json.dumps(c, ensure_ascii=False) if c else ""
    return ""


def _blocchi_di_una_lista(content: list) -> Blocks:
    """La lista di blocchi di un messaggio: il parlato, le azioni (una riga ciascuna), il pensiero."""
    texts: list[str] = []
    tools: list[str] = []
    thinks: list[str] = []
    for b in content:
        if not isinstance(b, dict):
            continue
        kind = b.get("type")
        if kind == "text" and b.get("text"):
            texts.append(str(b["text"]))
        elif kind in ("tool_use", "tool_result"):
            line = _tool_line(b)
            if line:
                tools.append(line)
        elif kind == "thinking" and b.get("thinking"):
            thinks.append(str(b["thinking"]))
    return Blocks("\n".join(texts).strip(),
                  "\n".join(tools).strip(),
                  "\n".join(thinks).strip())


def extract_blocks(content: object) -> Blocks:
    """Scompone un campo `content` (stringa, lista di blocchi, dict) nei suoi pezzi.

    Sostituisce la vecchia `extract_text`, che teneva SOLO i blocchi `type=="text"`
    e scartava il resto come «rumore per la ricerca». Su un export claude.ai reale
    (13.723 messaggi) quel «rumore» era: 9.634 `tool_use`, 9.610 `tool_result`,
    9.402 `thinking` — e il campo `content` nel suo insieme vale **2,6× il campo
    `text`**. I `tool_use` sono le AZIONI: il file aperto, il comando lanciato. Sono
    il contenuto informativo del messaggio, non il suo rumore.

    dict → forma annidata delle design chats claude.ai ({"role", "content"}):
    si scende in `content`/`text` (ricorsivo — l'interno può essere str o lista).
    """
    if isinstance(content, str):
        return Blocks(content.strip(), "", "")
    if isinstance(content, list):
        return _blocchi_di_una_lista(content)
    if isinstance(content, dict):
        inner = content.get("content")
        if inner is None:
            inner = content.get("text")
        return extract_blocks(inner) if inner is not None else Blocks("", "", "")
    return Blocks("", "", "")


def extract_text(content: object) -> str:
    """Solo il parlato. Wrapper retrocompatibile su `extract_blocks`.

    Resta per gli estrattori che vogliono il vecchio comportamento (e per i test
    storici). Chi indicizza dovrebbe usare `extract_blocks`, che non perde le azioni.
    """
    return extract_blocks(content).text


def _uid(*parts: str) -> str:
    """uuid deterministico da parti (per fonti senza id nativo → dedup stabile)."""
    # un'impronta per riconoscere lo stesso record, non una difesa: lo si dichiara
    return hashlib.sha1("\x1f".join(parts).encode("utf-8", "replace"),
                        usedforsecurity=False).hexdigest()


# ── estrattore: sessione Claude Code (.jsonl) ────────────────────────────────

_CC_TYPES = ("user", "assistant")


def _label_da_cwd(cwd: str) -> str:
    """Etichetta-progetto dalla `cwd` della sessione. Tre difetti misurati sul
    bundle 20260811 (28/08/2026) che questa funzione cura:
      · path WINDOWS: `Path(r"C:\\…\\a4052b44").name` non spezza i backslash e
        l'INTERO path diventava l'etichetta (illeggibile, e diversa per macchina);
      · sessioni LOCAL-AGENT: la cwd finisce in `…/local_<uuid>/outputs` e
        l'etichetta era «outputs» — un nome di cartella che non dice niente e
        collassa sessioni diverse (1.825 righe sotto quel nome);
      · cwd vuota → 'unknown', come prima.
    """
    s = str(cwd or "").replace("\\", "/").rstrip("/")
    parti = [p for p in s.split("/") if p]
    if not parti:
        return "unknown"
    if "local-agent-mode-sessions" in parti:
        for p in parti:
            if p.startswith("local_") and len(p) > len("local_"):
                return f"local-agent:{p[len('local_'):][:8]}"
        dopo = parti[parti.index("local-agent-mode-sessions") + 1:]
        return f"local-agent:{dopo[0][:8]}" if dopo else "local-agent"
    return parti[-1]


# Le PAROLE DELL'UTENTE che Claude Code consegna dentro un tool_result. Sono le uniche
# eccezioni alla regola «un record user di soli tool_result è output di uno strumento».
# Misurate il 26/09/2026 sul primario (75.072 righe di soli tool_result): 198 «Your
# questions have been answered», 51 «The user answered» (la forma cambia con la versione
# di Claude Code: sono le risposte alle domande a opzioni) e 5 rifiuti motivati. Il
# riconoscimento è ANCORATO all'inizio: la stessa frase dentro l'output di un grep (4
# casi nel primario) è output, non una risposta.
_RISPOSTE_UTENTE = ("Your questions have been answered", "The user answered")
_RIFIUTO = "The user doesn't want to proceed with this tool use"
_RIFIUTO_PAROLE = "the user said:"


def _parola_utente_in_tool_result(tools: str) -> bool:
    """True se il testo di un tool_result porta parole dell'utente: la risposta a una
    domanda a opzioni, o un rifiuto accompagnato da quello che l'utente ha detto. Un
    rifiuto senza parole è un modulo del programma, non una frase di nessuno."""
    t = tools.lstrip()
    if t.startswith(_RISPOSTE_UTENTE):
        return True
    return t.startswith(_RIFIUTO) and _RIFIUTO_PAROLE in t


# Le FORME dei turni che il programma inietta in un record user, per le versioni di
# Claude Code che non lo dichiarano nel record e per i DB già caricati (dove i campi del
# record non ci sono). Ancorate all'inizio del testo: la stessa forma dentro una frase
# è di chi scrive. Misurate il 26/09/2026 sul primario e sui jsonl del disco. NON ci
# stanno `<command-name>` (uno slash command digitato) né `<bash-input>` (un comando
# lanciato con `!`): sono gesti di chi scrive, e restano suoi.
_FORME_DEL_PROGRAMMA = (
    "<task-notification",
    "<local-command-",            # stdout, stderr e caveat dei comandi locali
    "Caveat: The messages below were generated by the user while running local commands",
    "This session is being continued from a previous conversation",
    "Base directory for this skill:",
    "Another Claude session sent a message",
    "[Cross-session ",
    "<system-reminder>",
    "<bash-stdout>",
    "<bash-stderr>",
    "A session-scoped Stop hook is now active",
    "Your tool call was malformed",
    "[SYSTEM NOTIFICATION - NOT USER INPUT]",
    "Continue from where you left off.",
    "[Image: original ",
    "[Image: source: ",
)


# Claude Code può mettere un avviso davanti alle parole di chi scrive, per esempio l'ora del messaggio: il turno resta suo.
_RE_AVVISI = re.compile(r"(?:\s*<system-reminder>.*?</system-reminder>)+\s*", re.S)


def _forma_del_programma(testo: str) -> bool:
    """True se il testo comincia con una forma che solo il programma scrive. Gli avvisi in testa non contano se dopo c'è
    altro: decide ciò che segue (02/01/2027: nove messaggi di chi scrive, in ogni DB che li aveva, risultavano del programma)."""
    avvisi = _RE_AVVISI.match(testo)
    if avvisi and avvisi.end() < len(testo):
        testo = testo[avvisi.end():]
    return testo.lstrip().startswith(_FORME_DEL_PROGRAMMA)


def _turno_del_programma(d: dict, testo: str) -> bool:
    """Un record user con testo è un turno del PROGRAMMA, non di chi scrive?

    Prima il fatto del record: `origin.kind` ('human' = chi scrive; ogni altro
    valore, come 'task-notification', 'peer', 'coordinator', = il programma),
    poi `isMeta` e `isCompactSummary`. Solo se il record non dice niente (le
    versioni che non scrivevano questi campi) decide la forma del testo."""
    origin = d.get("origin")
    kind = origin.get("kind") if isinstance(origin, dict) else None
    if kind:
        return str(kind) != "human"
    if d.get("isMeta") or d.get("isCompactSummary"):
        return True
    return _forma_del_programma(testo)


def _mittente_cc(d: dict, msg: dict, blocks: Blocks) -> str:
    """Chi parla in un record user/assistant di Claude Code: il ruolo scritto, corretto dove il tipo
    `user` lo ha scritto la macchina (mandato, strumento, sistema)."""
    sender = str(msg.get("role") or d.get("type") or "")
    if sender == "user" and (d.get("isSidechain") or d.get("parent_tool_use_id")):
        # AN-11 modellata (28/08/2026): la riga è di TIPO user ma l'ha scritta
        # la MACCHINA — il mandato a un subagent (`parent_tool_use_id` negli
        # audit.jsonl, `isSidechain` nei transcript; i tool_result delle
        # sidechain cadono qui con lo stesso diritto: nessuna è parola di Neo).
        # Prima entrava come 'user' → speaker='human': la voce del committente
        # fabbricata dallo schema — il difetto B3 della vecchia app, risorto in
        # forma fine, ed è LETTERALMENTE l'errore che il Laboratorio dell'11/07
        # ha scoperto (frasi dei mandati attribuite a Neo). sender='mandato'
        # → speaker='assistant' (mappa in _SPEAKER_NOTI).
        sender = "mandato"
    elif (sender == "user" and not blocks.text and blocks.tools
          and not _parola_utente_in_tool_result(blocks.tools)):
        # Un record user fatto SOLO di tool_result: l'output di un comando, non una
        # parola dell'utente (26/09/2026). Prima entrava `user` → speaker='human', e
        # il filtro «le parole di chi scrive» restituiva soprattutto `ls` e referti
        # di script. Viene DOPO il mandato: in una sidechain resta della macchina.
        sender = "strumento"
    elif sender == "user" and blocks.text and _turno_del_programma(d, blocks.text):
        # Un turno che il programma inietta: notifiche, output di comandi locali,
        # compattazioni, skill, altre sessioni (#293). Prima era speaker='human'.
        sender = "sistema"
    return sender


class _LettoreCC:
    """Lo stato di una lettura di sessione Claude Code: l'ultimo ts visto e il ponte dei genitori.
    Era lo stato locale del generatore `_iter_claude_code`, con le due chiusure che lo usavano.
    Classe semplice e non `@dataclass`: le prove caricano questo modulo anche da percorso."""

    def __init__(self, project: str) -> None:
        self.project = project
        # ultimo ts visto: i record `ai-title` NON portano timestamp (misurato sui
        # jsonl reali) e i titoli entravano con ts='' — 1.147 righe senza data nel
        # bundle 20260811. Il titolo eredita l'ultimo ts di sessione visto; se
        # arriva prima di ogni messaggio resta '' (onesto: la fonte non lo dice).
        # NIENTE riordini: l'ordine di resa è un CONTRATTO (classify_cc/cc_buckets).
        self.ultimo_ts = ""
        # A5 (27/09/2026) — LA CATENA SALTA I RECORD NON TENUTI. Il genitore di un messaggio
        # è spesso un record che qui non si tiene (una riga di servizio, un allegato senza
        # nomi, un messaggio vuoto): la riga restava appesa a un uuid che nel DB non esiste —
        # misurato: 40,3% delle righe con genitore in 47 sessioni del PC, 32% sul primario.
        # `ponte` ricorda, per ogni scartato con uuid, il SUO genitore; una riga tenuta risale
        # il ponte finché il genitore è un record tenuto (o la radice). Guardia sui cicli.
        # I DB già scritti non si curano da qui: `skipped` non conserva i genitori.
        self.ponte: dict[str, str] = {}

    def _genitore(self, p: str) -> str:
        visti: set[str] = set()
        while p in self.ponte and p not in visti:
            visti.add(p)
            p = self.ponte[p]
        return p

    def _ricorda(self, rec: dict) -> None:
        if rec.get("uuid"):
            self.ponte[str(rec["uuid"])] = str(rec.get("parentUuid") or "")

    def _scarta(self, d: dict) -> _Skip:
        self._ricorda(d)
        return _Skip("claude-code", "non-message", str(d)[:200], str(d.get("timestamp") or ""))

    def _allegato(self, d: dict):
        att = d.get("attachment") if isinstance(d.get("attachment"), dict) else {}
        added = " ".join(str(x) for x in (att.get("addedNames") or []))
        origine = att.get("origin") if isinstance(att.get("origin"), dict) else {}
        accodato = (att.get("type") == "queued_command"
                    and att.get("commandMode") == "prompt"
                    and origine.get("kind") in (None, "human"))
        testo_accodato = extract_blocks(att.get("prompt")).text if accodato else ""
        if testo_accodato.strip():
            # Un messaggio che l'utente ACCODA mentre la sessione lavora (27/09/2026):
            # è parola sua, ma Claude Code lo scrive come attachment `queued_command`
            # col testo in `prompt`, e qui veniva scartato (0 righe speaker=human su
            # frasi accodate misurate sul primario). Notifiche e messaggi di altre
            # sessioni accodati restano fuori: consegnati, il programma li scrive
            # come turni suoi, già indicizzati come `sistema`.
            self.ultimo_ts = str(d.get("timestamp") or self.ultimo_ts)
            return (str(d["uuid"]),
                    self.project or _label_da_cwd(str(d.get("cwd") or "")),
                    str(d.get("timestamp") or ""), testo_accodato.strip(), "user",
                    "", "", "", self._genitore(str(d.get("parentUuid") or "")))
        if added.strip():
            return (str(d["uuid"]),
                    self.project or _label_da_cwd(str(d.get("cwd") or "")),
                    str(d.get("timestamp") or ""), "", "attachment", "", "",
                    added.strip(), self._genitore(str(d.get("parentUuid") or "")))
        return self._scarta(d)

    def non_messaggio(self, d: dict, typ: object):
        """Un record che non è user/assistant: un titolo o un allegato utili, oppure una lapide."""
        # NON un messaggio user/assistant. Prima: `continue` MUTO → 38k righe di
        # servizio sparivano dal conteggio (né in n né in skipped): la quadratura
        # non poteva chiudere. Ora ogni riga-non-messaggio è CONTATA, e le due che
        # portano contenuto utile (titolo, allegati) sono indicizzate — parità col
        # path claude.ai, che già cattura summary e attachments.
        if typ == "ai-title" and str(d.get("aiTitle") or "").strip():
            # uid per sessione se c'è, altrimenti sul TESTO del titolo (garantito
            # non-vuoto dal guard sopra): titoli distinti → uid distinti, titoli
            # uguali → una lapide sola. NB: `n_riga` era rimasto qui dopo la sua
            # rimozione → NameError sui titoli senza sessionId (crash dell'ingest).
            return (_uid("cc-title", str(d.get("sessionId") or d["aiTitle"])), "titoli",
                    self.ultimo_ts, str(d["aiTitle"]).strip(), "title", "", "", "", "")
        if typ == "attachment" and d.get("uuid"):
            return self._allegato(d)
        # metadati operativi (mode/system/last-prompt/queue-operation/…): non un
        # messaggio, ma lascia una lapide contata invece di sparire in silenzio.
        return self._scarta(d)

    def messaggio(self, d: dict):
        """Un record user/assistant: la riga, o la lapide se manca l'identità o il contenuto."""
        uuid, ts = d.get("uuid"), d.get("timestamp")
        if not uuid or not ts:
            # detail = tipo + POSIZIONE nel file: senza l'indice, tutti gli scarti dello
            # stesso tipo collassavano in UNA lapide (uid identico + OR IGNORE) — il
            # contatore della perdita perdeva. L'indice è stabile fra re-ingest dello
            # stesso file: dedup fra ingest sì, collasso dentro l'ingest no.
            return _Skip("claude-code", "no-uuid-o-ts", str(d)[:200], str(ts or ""))
        msg = d.get("message") or {}
        blocks = extract_blocks(msg.get("content"))
        # PRIMA: `if not text: continue` — un messaggio fatto di soli tool_use (una
        # sessione agentica ne è piena) spariva senza lasciare traccia. Ora basta che
        # abbia UN contenuto qualsiasi.
        if not (blocks.text or blocks.tools or blocks.thinking):
            self._ricorda(d)
            return _Skip("claude-code", "empty", str(uuid), str(ts))
        proj = self.project or _label_da_cwd(str(d.get("cwd") or ""))
        sender = _mittente_cc(d, msg, blocks)
        self.ultimo_ts = str(ts)
        return (uuid, proj, ts, blocks.text, sender,
                blocks.tools, blocks.thinking, "", self._genitore(str(d.get("parentUuid") or "")))


def _record_cc(fh: IO[str]):
    """I record di un jsonl di Claude Code, uno per riga: un dict, oppure la lapide di una riga
    JSON che non è un oggetto. Le righe vuote si saltano; quelle rotte si contano e si dicono
    in una lapide sola in fondo. Il tetto dei byte vale anche su uno stream."""
    # tetto anche qui: `index_jsonl` accetta un file-like (non solo un path), e su
    # uno stream non c'è nessuno `st_size` da controllare. Si contano i byte letti.
    read = 0
    rotte = 0
    for line in fh:
        read += len(line)
        if read > MAX_FILE_BYTES:
            raise ValueError(
                f"sessione troppo grande: superati {_mb(MAX_FILE_BYTES)} in lettura. "
                f"Alza MAX_FILE_BYTES in archive_indexer.py se è legittima.")
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            rotte += 1          # contata: esce in una lapide sola in fondo
            continue
        if not isinstance(d, dict):
            # Una riga JSON valida che non è un oggetto (un `conversations.json` sciolto, tutto
            # su una riga; uno scalare su una riga sua in un file indentato): prima `d.get`
            # faceva cadere l'ingest INTERO con un AttributeError che il worker non prendeva,
            # e il file caricato veniva cancellato (giro di revisione del 21/11).
            yield _Skip("claude-code", "non-dict", line[:200], "")
            continue
        yield d
    if rotte:
        # una sessione ancora aperta finisce spesso con una riga a metà: è normale, ma si dice
        yield _Skip("claude-code", "righe-non-json", f"{rotte} righe non leggibili come JSON", "")


def _iter_claude_code(fh: IO[str], project: str) -> Iterator[RowFull]:
    lettore = _LettoreCC(project)
    for d in _record_cc(fh):
        if isinstance(d, _Skip):
            yield d
            continue
        typ = d.get("type")
        if typ not in _CC_TYPES:
            yield lettore.non_messaggio(d, typ)
        else:
            yield lettore.messaggio(d)


def classify_cc(fh: IO[str]) -> list[str]:
    """Il VERDETTO per riga (`keep:<sender>` o `skip:<reason>`) che
    `_iter_claude_code` dà su ogni record Claude Code. NON re-implementa la logica:
    la ESEGUE — così è impossibile che diverga da ciò che l'ingest fa davvero.

    È l'interfaccia del *contratto dei bucket* (`_chat/contract/cc_buckets.jsonl`):
    la corsia app (setaccio) tiene un `_preflight` che PREVEDE questi conteggi
    copiando l'ordine dei filtri di qui. Una copia invecchia in silenzio: se cambio
    i bucket, il suo metro si stacca e nessun test lo vede. Il canary chiude il buco
    — si CHIEDE a questa funzione, non alla memoria: entrambi gli strumenti
    classificano la stessa fixture e i verdetti devono combaciare. Se divergono,
    qualcuno ha cambiato un lato. (È il gemello, un piano su, del canary del
    tokenizer: là si chiede all'indice, qui alla logica dei filtri.)"""
    out: list[str] = []
    for item in _iter_claude_code(fh, "contract"):
        if isinstance(item, _Skip):
            out.append(f"skip:{item.reason}")
        else:
            out.append(f"keep:{item[4]}")   # item[4] = sender (title/attachment/role)
    return out


# ── estrattore: export account claude.ai (.zip) ──────────────────────────────

def _attachment_names(m: dict) -> str:
    """Nomi dei file allegati a un messaggio, cercabili. Su un export reale sono
    1.520 i messaggi con allegati: oggi non se ne salva nessuno, e «quale file mi
    aveva mandato?» è una domanda senza risposta.

    Fallback sul `file_uuid`: 80 allegati hanno `file_name: null` ma un uuid valido.
    Meglio un id cercabile che un allegato invisibile.
    """
    out: list[str] = []
    for key in ("attachments", "files"):
        for a in (m.get(key) or []):
            if isinstance(a, dict):
                n = (a.get("file_name") or a.get("name") or a.get("file_type")
                     or a.get("file_uuid") or "")
                if n:
                    out.append(str(n))
            elif isinstance(a, str):
                out.append(a)
    return "\n".join(out)


def _iter_memorie_dei_progetti(pm: object) -> Iterator[RowFull]:
    """Le memorie dei Project di un account: una mappa {uuid: testo}, o la lista di una
    forma più vecchia; ogni voce è un testo o un oggetto col testo e il nome."""
    # `project_memories` è una MAPPA {project_uuid: testo}, non una lista.
    # (Su un export reale: 9 progetti, 74.404 caratteri — più di 7× la
    # conversations_memory. Trattarla come lista ne perde il contenuto.)
    entries: list[tuple[str, object]] = []
    if isinstance(pm, dict):
        entries = list(pm.items())
    elif isinstance(pm, list):
        entries = [(str(i), p) for i, p in enumerate(pm)]

    for key, p in entries:
        if isinstance(p, str):
            body = p
        elif isinstance(p, dict):
            body = str(p.get("memory") or p.get("content") or p.get("text") or "")
            key = str(p.get("name") or p.get("project_uuid") or key)
        else:
            continue
        if body.strip():
            label = f"memory:project:{key}"
            yield from _chunk_rows_full(body, label, "", label, sender="memory")


def _iter_file_di_memoria(files: Any) -> Iterator[RowFull]:
    """I file di memoria di un account (`memory_files`): uno per area, col suo percorso."""
    # `memory_files` — dal 29/08/2026: i FILE di memoria di claude.ai
    # (`/areas/<progetto>.md`, frontmatter name/description + corpo), uno per
    # area. Sono la forma nuova della stessa cosa: testo scritto da un
    # assistente su una persona. Etichetta `memory:file:<path>`, ts = updated_at.
    for mf in (files or []):
        if not isinstance(mf, dict):
            continue
        path = str(mf.get("path") or mf.get("name") or "")
        content = mf.get("content")
        if not path or not isinstance(content, str) or not content.strip():
            continue
        label = f"memory:file:{path}"
        yield from _chunk_rows_full(content, label, str(mf.get("updated_at") or ""),
                                    label, sender="memory")


def _iter_memories(data: object) -> Iterator[RowFull]:
    """`memories.json` dell'export claude.ai — la MEMORIA PERSISTENTE dell'account.

    Contiene `conversations_memory` (ciò che l'assistente "sa" dell'utente e porta in
    OGNI conversazione) e `project_memories` (una per Project). Oggi non viene
    indicizzato affatto: l'archivio non contiene la fonte che più di ogni altra
    determina cosa l'assistente crede dell'utente.

    Perché conta: è testo scritto DA un assistente SU una persona, senza citazioni e
    senza fonti. È esattamente il tipo di materiale che, riletto mesi dopo da un'altra
    sessione, diventa indistinguibile da una dichiarazione di prima persona.
    Indicizzarlo lo rende almeno **interrogabile e confrontabile** con le fonti.
    """
    items = data if isinstance(data, list) else [data]
    for acc in items:
        if not isinstance(acc, dict):
            continue
        conv_mem = acc.get("conversations_memory")
        if isinstance(conv_mem, str) and conv_mem.strip():
            yield from _chunk_rows_full(conv_mem, "memory:conversations",
                                        "", "memory-conversations", sender="memory")
        yield from _iter_memorie_dei_progetti(acc.get("project_memories"))
        yield from _iter_file_di_memoria(acc.get("memory_files"))


def _iter_login_history(data: object) -> Iterator[RowFull]:
    """`login_history.json` (dal 29/08/2026, in `light_metadata-NNN.zip`): gli accessi
    all'account — timestamp, IP, metodo, user-agent, paese. Una riga per evento,
    etichetta `account:login`, `sender='account'`, ts = timestamp dell'accesso.

    Stessa regola di `users.json`: l'ingestione non filtra, chi carica sa cosa
    carica. «Da quale macchina ero collegato il 21/08?» è una domanda legittima.
    """
    events = data.get("login_events") if isinstance(data, dict) else data
    if not isinstance(events, list):
        return
    for ev in events:
        if not isinstance(ev, dict):
            continue
        righe: list[str] = []
        for k, v in ev.items():
            if isinstance(v, dict):
                sub = ", ".join(f"{a}={b}" for a, b in v.items() if b not in (None, ""))
                if sub:
                    righe.append(f"{k}: {sub}")
            elif v not in (None, "", []):
                righe.append(f"{k}: {v}")
        body = "\n".join(righe)
        if not body.strip():
            continue
        ts = str(ev.get("timestamp") or "")
        uid = _uid("login", ts, str(ev.get("ip_address") or ""), str(ev.get("method") or ""))
        yield (uid, "account:login", ts, body, "account", "", "", "", "")


def _iter_users(data: object) -> Iterator[RowFull]:
    """`users.json` — l'anagrafica dell'account (nome, email, telefono verificato).

    Si indicizza come tutto il resto: **l'ingestione non filtra**. È un file che
    l'utente ha scelto di caricare, e l'archivio deve contenerlo verbatim — al netto
    della formattazione. La domanda «con che email è registrato l'account?» è
    legittima, e oggi non ha risposta perché il file non c'è.

    La protezione dei dati sensibili è un problema di **output**, non di ingresso, e
    va risolta dove si legge (mascheramento in `search`, cifratura at-rest, ACL) —
    non buttando il dato dove nessuno può più recuperarlo.
    """
    items = data if isinstance(data, list) else [data]
    for u in items:
        if not isinstance(u, dict):
            continue
        body = "\n".join(f"{k}: {v}" for k, v in u.items() if v not in (None, "", []))
        if body.strip():
            uid = str(u.get("uuid") or _uid("users", body[:64]))
            yield (uid, "account:user", "", body, "account", "", "", "", "")


def _chunk_rows_full(text: str, name: str, ts: str, key: str, *,
                     sender: str = "", chunk_chars: int = 1500) -> Iterator[RowFull]:
    """Come `_chunk_rows`, ma emette righe nella forma piena (con `sender`)."""
    for uuid, proj, t, content in _chunk_rows(text, name, ts, key, chunk_chars=chunk_chars):
        yield (uuid, proj, t, content, sender, "", "", "", "")


def _iter_conversations(convs: list, fallback: str) -> Iterator[RowFull]:
    if not isinstance(convs, list):
        convs = [convs]
    for c in convs:
        if not isinstance(c, dict):
            continue
        name = c.get("name") or c.get("title") or fallback
        # La `summary` della conversazione — metadata per-conversazione che
        # l'estrattore non leggeva mai: persa NON per schema ma per assenza di codice
        # (~396k char su un export reale). Indicizzata come riga attribuita, cercabile.
        summary = c.get("summary")
        if isinstance(summary, str) and summary.strip():
            yield (_uid("summary", str(c.get("uuid") or name)), name,
                   str(c.get("updated_at") or ""), summary.strip(),
                   "summary", "", "", "", "")
        for i_msg, m in enumerate(c.get("chat_messages") or c.get("messages") or []):
            # nome-conv + indice nel detail: due scarti gemelli (stesso testo, stesso
            # tipo) devono restare DUE lapidi — l'uid è sha1 del detail, e il collasso
            # da OR IGNORE dentro lo stesso ingest falserebbe la quadratura (#56).
            if not isinstance(m, dict):
                yield _Skip("claude-conversations", "non-dict",
                            f"{name}[{i_msg}]: {str(m)[:150]}", "")
                continue
            uuid = m.get("uuid")
            if not uuid:
                yield _Skip("claude-conversations", "no-uuid",
                            f"{name}[{i_msg}]: {str(m.get('text') or '')[:150]}",
                            str(m.get("created_at") or ""))
                continue
            # PRIMA: `m.get("text") or extract_text(m.get("content"))`.
            # Nell'export claude.ai `text` è SEMPRE valorizzato (misurato: 0 messaggi
            # con text vuoto e content pieno) → il ramo destro dell'`or` non si
            # eseguiva MAI, e il campo `content` — che vale 2,6× `text` e contiene
            # tool_use/tool_result/thinking — non veniva letto nemmeno una volta.
            blocks = extract_blocks(m.get("content"))
            text = blocks.text or (m.get("text") or "")
            attach = _attachment_names(m)
            if not (text or blocks.tools or blocks.thinking or attach):
                yield _Skip("claude-conversations", "empty", str(uuid),
                            str(m.get("created_at") or ""))
                continue
            sender = m.get("sender") or m.get("role") or ""
            content = f"[{sender}] {text}" if sender and text else text
            yield (uuid, name, m.get("created_at") or "", content, str(sender),
                   blocks.tools, blocks.thinking, attach,
                   str(m.get("parent_message_uuid") or ""))


def _membri_memories(names: list) -> list:
    """I membri-memoria di un export claude.ai, nei due layout conosciuti."""
    out = [n for n in names if n == "memories.json"]
    out += [n for n in names if n.startswith("memories/") and n.endswith(".json")]
    return out


_MEMBRI_CLAUDE_RADICE = ("conversations.json", "memories.json", "users.json",
                         "login_history.json")


def _e_export_claude(names: list) -> bool:
    """Uno zip è un export claude.ai se contiene ALMENO UNA delle sue parti: dal
    29/08/2026 l'export arriva in 5 zip per categoria, e i due piccoli
    (`memories-000.zip`, `light_metadata-000.zip`) non hanno né conversations.json
    né design_chats/ né projects/ — prima di questa riga venivano rifiutati come
    «zip non riconosciuto», ed erano proprio la memoria persistente dell'account."""
    return any(n in _MEMBRI_CLAUDE_RADICE for n in names) or any(
        n.startswith(("design_chats/", "projects/", "memories/")) for n in names)


def _zip_memorie(z: zipfile.ZipFile, names: list, budget: _Budget) -> Iterator:
    # memories.json — la memoria persistente dell'account. Non veniva indicizzata:
    # l'archivio non conteneva la fonte che più di ogni altra determina cosa
    # l'assistente crede dell'utente.
    # Due layout: `memories.json` alla radice (export unico, fino ad agosto 2026)
    # oppure `memories/<account_uuid>.json` (export a 5 zip, dal 29/08/2026).
    for n in _membri_memories(names):
        try:
            yield from _iter_memories(_zip_json(z, n, budget))
        except (json.JSONDecodeError, UnicodeDecodeError):
            yield _Skip("claude-export", "json-malformato", n, "")


def _zip_anagrafica(z: zipfile.ZipFile, names: list, budget: _Budget) -> Iterator:
    # users.json — anagrafica dell'account (nome, email, telefono verificato).
    #
    # SI INDICIZZA. L'ingestione non filtra: se l'utente carica un file,
    # l'archivio deve contenerlo verbatim. Decidere qui che un dato è "troppo
    # sensibile" è la stessa mossa che faceva `extract_text` scartando i tool_use
    # perché "rumore": una policy di OUTPUT applicata all'INGRESSO, dove nessuno
    # la può più rivedere. Chi carica sa cosa carica.
    #
    # Il posto giusto per la protezione è a valle (ricerca/risposta) e non esiste
    # ancora: vedi la issue di design sui contenuti sensibili. Finché non c'è,
    # l'archivio va trattato come un contenitore di dati personali — perché lo è,
    # con o senza questo file.
    if "users.json" in names:
        try:
            yield from _iter_users(_zip_json(z, "users.json", budget))
        except (json.JSONDecodeError, UnicodeDecodeError):
            yield _Skip("claude-export", "json-malformato", "users.json", "")
    if "login_history.json" in names:
        try:
            yield from _iter_login_history(_zip_json(z, "login_history.json", budget))
        except (json.JSONDecodeError, UnicodeDecodeError):
            yield _Skip("claude-export", "json-malformato", "login_history.json", "")


def _zip_design_chats(z: zipfile.ZipFile, names: list, budget: _Budget) -> Iterator:
    for n in names:
        if n.startswith("design_chats/") and n.endswith(".json"):
            try:
                data = _zip_json(z, n, budget)
            except (json.JSONDecodeError, UnicodeDecodeError):
                yield _Skip("claude-export", "json-malformato", n, "")
                continue
            if isinstance(data, dict):
                # il title è sempre il generico "Chat": l'etichetta utile è
                # il progetto di appartenenza. `name` vince su `title` in
                # _iter_conversations, quindi la si impone qui.
                proj = data.get("project")
                pname = proj.get("name") if isinstance(proj, dict) else ""
                data = {**data, "name": f"design:{pname or data.get('title') or 'chat'}"}
            yield from _iter_conversations(data, "claude-design-chats")


def _righe_dei_documenti(proj: dict) -> Iterator:
    """I documenti di un progetto dell'export: una riga per documento con contenuto."""
    pname = f"project:{proj.get('name') or 'senza-nome'}"
    for doc in (proj.get("docs") or []):
        if not isinstance(doc, dict):
            continue
        content = doc.get("content") or ""
        uuid = doc.get("uuid") or _uid(pname, doc.get("filename") or "", content[:64])
        if not content:
            continue
        fn = doc.get("filename") or ""
        body = f"[{fn}]\n{content}" if fn else content
        yield (uuid, pname, doc.get("created_at") or "", body)


def _zip_progetti(z: zipfile.ZipFile, names: list, budget: _Budget) -> Iterator:
    for n in names:
        if n.startswith("projects/") and n.endswith(".json"):
            try:
                proj = _zip_json(z, n, budget)
            except (json.JSONDecodeError, UnicodeDecodeError):
                yield _Skip("claude-export", "json-malformato", n, "")
                continue
            if isinstance(proj, dict):
                yield from _righe_dei_documenti(proj)


def _iter_claude_zip(zip_path: Union[str, Path], budget: _Budget) -> Iterator[RowFull]:
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
        if "conversations.json" in names:
            # ERA: `json.load(f)` sull'intero membro → RAM illimitata (H39).
            # Il file più grosso dell'export passa ora da _read_capped, che conta
            # i byte decompressi e abortisce con un messaggio invece di un OOM.
            yield from _iter_conversations(
                _zip_json(z, "conversations.json", budget), "claude-conversations")
        yield from _zip_memorie(z, names, budget)
        yield from _zip_anagrafica(z, names, budget)
        yield from _zip_design_chats(z, names, budget)
        yield from _zip_progetti(z, names, budget)


# ── helper testo condiviso ───────────────────────────────────────────────────

def _file_ts(path: Path) -> str:
    try:
        import datetime
        return datetime.datetime.fromtimestamp(
            path.stat().st_mtime, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except OSError:
        return ""


def _chunk_rows(text: str, name: str, ts: str, key: str, *, chunk_chars: int = 1500) -> Iterator[Row]:
    """Spezza un testo in chunk cercabili (per paragrafi, raggruppati ~chunk_chars).
    uuid deterministico (key + indice) → re-index idempotente."""
    buf: list[str] = []
    size = idx = 0
    for para in text.split("\n\n"):
        buf.append(para)
        size += len(para)
        if size >= chunk_chars:
            joined = "\n".join(buf).strip()
            if joined:
                yield (_uid(key, str(idx)), name, ts, joined)
                idx += 1
            buf, size = [], 0
    joined = "\n".join(buf).strip()
    if joined:
        yield (_uid(key, str(idx)), name, ts, joined)


# ── estrattore: testo / markdown generico ────────────────────────────────────

def _iter_text(path: Union[str, Path], project: str) -> Iterator[Row]:
    """Ponte per l'output di altri tool (web2md, lettoremd, pulizia-transcript):
    qualunque .md/.txt diventa messaggi indicizzabili."""
    path = Path(path)
    _check_file_size(path, MAX_FILE_BYTES)  # `fh.read()` è tutto-in-RAM: prima il tetto
    name = project or path.stem
    with open(path, encoding="utf-8", errors="replace") as fh:
        # la KEY dell'uuid include il NOME FILE, non solo il project: tre doc
        # ingeriti sotto lo stesso project (lo standard ingest-video li vuole
        # proprio così) collidevano per indice — sha1(project, 0) identico per
        # tutti — e la dedup mangiava dal secondo file in poi: 2 doc su 3
        # «deduplicati» a zero scritture, misurato 06/09 su video-1777.
        # Re-index dello STESSO file resta idempotente (stessa key).
        yield from _chunk_rows(fh.read(), name, _file_ts(path),
                               f"{name}\x1f{path.name}")


# ── estrattore: PDF (pypdf) ──────────────────────────────────────────────────

def _iter_pdf(path: Union[str, Path], project: str) -> Iterator[Row]:
    """Estrae il testo da un PDF (pypdf) e lo spezza in chunk. Il PDF è un
    documento: niente struttura conversazione, solo testo cercabile.

    Tetti (H39): il PDF è un formato COMPRESSO — anche qui la dimensione del file
    non dice quanto diventa. pypdf non ha nessun limite proprio, quindi si tappano
    i tre assi che possono esplodere: byte del file, numero di pagine, caratteri
    estratti (che si contano man mano, non alla fine).
    """
    from pypdf import PdfReader
    path = Path(path)
    _check_file_size(path, MAX_PDF_BYTES)
    name = project or path.stem
    reader = PdfReader(str(path))
    n_pages = len(reader.pages)
    if n_pages > MAX_PDF_PAGES:
        raise ValueError(
            f"PDF con troppe pagine: {n_pages} (tetto {MAX_PDF_PAGES}). "
            f"Spezzalo, oppure alza MAX_PDF_PAGES in archive_indexer.py.")
    pages: list[str] = []
    chars = 0
    saltate = 0
    for page in reader.pages:
        try:
            txt = page.extract_text() or ""
        except Exception:  # noqa: BLE001 — pypdf inciampa su pagine malformate: si salta e si conta
            saltate += 1
            continue
        chars += len(txt)
        if chars > MAX_PDF_TEXT_CHARS:
            raise ValueError(
                f"PDF: superati {MAX_PDF_TEXT_CHARS} caratteri estratti "
                f"(bomba di decompressione?). Alza MAX_PDF_TEXT_CHARS se è legittimo.")
        pages.append(txt)
    if saltate:
        yield _Skip("pdf", "pagine-illeggibili", f"{path.name}: {saltate} su {n_pages}", _file_ts(path))
    yield from _chunk_rows("\n\n".join(pages), name, _file_ts(path), name)


# ── estrattore: export Telegram (result.json) ────────────────────────────────

def _tg_text(text: object) -> str:
    """`text` di Telegram: stringa o lista di (str | {type, text})."""
    if isinstance(text, str):
        return text
    if isinstance(text, list):
        parts = [t if isinstance(t, str) else str(t.get("text", ""))
                 for t in text if isinstance(t, (str, dict))]
        return "".join(parts)
    return ""


# ── chi scrive in un gruppo Telegram (27/09/2026, scelta di Neo) ─────────────
# Il mittente sta nel testo («[Nome] …») e lo speaker restava 'unknown': in un gruppo
# speaker='human' rispondeva 0 anche sui messaggi del proprietario. Ora il proprietario è
# 'human' come negli altri archivi e gli altri membri 'other' — ma chi è il proprietario
# lo dice la CONFIGURAZIONE, mai una stima: `TELEGRAM_OWNER_ID` (l'id che il gateway ha già
# per la Mini App) contro il `from_id` del JSON, e i nomi in `ARCHIVE_TELEGRAM_PROPRIETARIO`
# (separati da virgola, senza maiuscole) dove l'id non c'è, cioè nell'export HTML e nei DB
# già caricati. Senza nessuna delle due il mittente resta non dichiarato: marcare tutti
# 'altro' metterebbe il proprietario fra gli altri, la bugia opposta.
def _tg_nomi_proprietario() -> set[str]:
    return {n.strip().casefold()
            for n in os.environ.get("ARCHIVE_TELEGRAM_PROPRIETARIO", "").split(",") if n.strip()}


def _tg_sender(nome: str, from_id: str | None = None) -> str:
    """'user' (il proprietario), 'altro' (un altro membro) o '' (non si sa)."""
    nome = (nome or "").strip()
    if not nome:
        return ""
    nomi = _tg_nomi_proprietario()
    oid = (os.environ.get("TELEGRAM_OWNER_ID") or "").strip()
    per_id = bool(oid) and from_id is not None
    if not nomi and not per_id:
        return ""
    if nome.casefold() in nomi or (per_id and from_id == f"user{oid}"):
        return "user"
    return "altro"


_TG_TESTA = re.compile(r"^\[([^\]\n]{1,128})\] ")


def migra_telegram(db_path: Union[str, Path], *, scrivi: bool = False) -> dict:
    """Dà lo speaker ai messaggi di un DB Telegram già caricato, dal nome in testa al
    testo. Solo per nome (l'id non è nel DB): senza `ARCHIVE_TELEGRAM_PROPRIETARIO` si
    rifiuta. Tocca solo le righe col `sender` vuoto e la forma «[Nome] …»: va lanciata sui
    DB che sono export Telegram, perché su altri archivi quella forma può essere testo."""
    nomi = _tg_nomi_proprietario()
    if not nomi:
        raise ValueError("ARCHIVE_TELEGRAM_PROPRIETARIO è vuota: senza il nome del "
                         "proprietario non si sa chi è 'human' e chi 'other'.")
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conto = {"human": 0, "other": 0}
        righe = conn.execute("SELECT rowid, content FROM messages WHERE sender = ''").fetchall()
        for rowid, testo in righe:
            m = _TG_TESTA.match(testo or "")
            if not m:
                continue
            sender = "user" if m.group(1).strip().casefold() in nomi else "altro"
            speaker = speaker_da_sender(sender)
            conto[speaker] += 1
            conn.execute("UPDATE messages SET sender = ?, speaker = ? WHERE rowid = ?",
                         (sender, speaker, rowid))
        conn.execute("COMMIT" if scrivi else "ROLLBACK")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    return {**conto, "scritto": bool(scrivi)}


def _iter_telegram(data: dict) -> Iterator[Row]:
    """Export Telegram Desktop JSON: singola chat ({name,id,messages}) o full
    ({chats:{list:[...]}}). Ogni messaggio 'message' → riga."""
    if isinstance(data.get("messages"), list):
        chats = [data]
    elif isinstance(data.get("chats"), dict):
        chats = data["chats"].get("list") or []
    else:
        chats = []
    for chat in chats:
        if not isinstance(chat, dict):
            continue
        cname = chat.get("name") or f"telegram-{chat.get('id') or 'chat'}"
        cid = str(chat.get("id") or cname)
        for m in (chat.get("messages") or []):
            if not isinstance(m, dict) or m.get("type") != "message":
                continue
            body = _tg_text(m.get("text")).strip()
            if not body:
                continue
            sender = m.get("from") or ""
            yield (_uid("tg", cid, str(m.get("id"))), cname, m.get("date") or "",
                   f"[{sender}] {body}" if sender else body,
                   _tg_sender(sender, str(m["from_id"]) if m.get("from_id") else None),
                   "", "", "", "")


def _iter_telegram_zip(zip_path: Union[str, Path], members: list[str],
                       budget: _Budget) -> Iterator[Row]:
    """result.json dentro uno zip (l'export Desktop arriva spesso come cartella
    zippata: ChatExport_.../result.json). Più member = più chat, si accumulano."""
    with zipfile.ZipFile(zip_path) as z:
        for m in members:
            try:
                data = _zip_json(z, m, budget)
            except (json.JSONDecodeError, UnicodeDecodeError):
                yield _Skip("telegram", "json-malformato", m, "")
                continue
            if isinstance(data, dict):
                yield from _iter_telegram(data)


# ── estrattore: export Telegram Desktop HTML (messages*.html) ────────────────
# Il formato DEFAULT di "Esporta cronologia chat" è HTML — molti utenti non
# trovano (o non hanno) il selettore JSON. L'HTML è machine-generated e
# stabile: div.message[id] › title con data completa › from_name › div.text.
# I messaggi "joined" (stesso mittente del precedente) non ripetono from_name.

def _tg_html_ts(raw: str) -> str:
    """'02.03.2024 13:10:33 UTC+01:00' → '2024-03-02T13:10:33+01:00' (ISO,
    ordinabile e coerente col formato JSON). Se non combacia → raw."""
    m = re.match(
        r"(\d{2})\.(\d{2})\.(\d{4})\s+(\d{2}:\d{2}:\d{2})"
        r"(?:\s+UTC([+-]\d{2}):?(\d{2}))?", raw.strip())
    if not m:
        return raw.strip()
    day, mon, year, hms, oh, om = m.groups()
    return f"{year}-{mon}-{day}T{hms}" + (f"{oh}:{om or '00'}" if oh else "")


def _forma(text: str, sender: str) -> str:
    """Il `detail` di uno scarto Telegram: la FORMA del record, non il contenuto.

    Gli altri estrattori ci mettono `str(d)[:200]`, cioè il record grezzo. Qui no,
    ed è una scelta: la tabella `skipped` serve a QUADRARE l'ingest (quanti ne sono
    entrati, quanti no e perché), e per quello bastano la lunghezza e la presenza
    del mittente. Copiare il testo di un messaggio personale in una seconda tabella
    non aggiunge niente alla quadratura e allarga la superficie di ciò che il DB
    contiene — con una chiave di ricerca in meno per accorgersene.
    """
    return f"len={len(text)} sender={'sì' if sender else 'no'}"


class _TgHtmlParser(HTMLParser):
    """Estrae (msg_id, sender, ts, text) da un messages*.html di Telegram
    Desktop. Solo stdlib; ignora service message e media senza testo."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.chat_title = ""
        self.msgs: list[tuple[str, str, str, str]] = []
        # (motivo, dettaglio, ts) dei messaggi che il parser NON ha potuto emettere.
        # Un HTMLParser non è un generatore e non può fare `yield _Skip(...)` da sé:
        # accumula, e il chiamante li instrada come tutti gli altri scarti.
        self.scartati: list[tuple[str, str, str]] = []
        self._n_msg = 0            # quanti div.message chiusi finora in QUESTO file
        self._depth = 0            # nesting dei soli <div>
        self._msg_depth = 0        # profondità del div.message aperto (0 = fuori)
        self._msg_id = ""
        self._joined = False
        self._ts = ""
        self._sender = ""
        self._last_sender = ""     # per i "joined" (mittente ereditato)
        self._texts: list[str] = []
        self._cap = ""             # cosa sto catturando: text | from_name | title
        self._cap_depth = 0
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "br":
            if self._cap:
                self._buf.append("\n")
            return
        if tag != "div":
            return
        self._depth += 1
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        if "message" in classes and "default" in classes:
            self._flush_msg()      # difensivo: chiude un eventuale precedente
            self._msg_depth = self._depth
            self._msg_id = (a.get("id") or "").removeprefix("message")
            self._joined = "joined" in classes
            self._ts = self._sender = ""
            self._texts = []
        elif self._msg_depth:
            if "date" in classes and "details" in classes and a.get("title"):
                self._ts = self._ts or _tg_html_ts(a["title"])
            elif classes == ["from_name"] and not self._cap:
                self._cap, self._cap_depth, self._buf = "from_name", self._depth, []
            elif classes == ["text"] and not self._cap:
                self._cap, self._cap_depth, self._buf = "text", self._depth, []
        elif classes == ["text", "bold"] and not self.chat_title and not self._cap:
            self._cap, self._cap_depth, self._buf = "title", self._depth, []

    def handle_endtag(self, tag: str) -> None:
        if tag != "div":
            return
        if self._cap and self._depth == self._cap_depth:
            got = "".join(self._buf).strip()
            if self._cap == "from_name":
                self._sender = self._sender or got
            elif self._cap == "text":
                if got:
                    self._texts.append(got)
            elif self._cap == "title":
                self.chat_title = got
            self._cap = ""
        if self._msg_depth and self._depth == self._msg_depth:
            self._flush_msg()
        self._depth = max(0, self._depth - 1)

    def handle_data(self, data: str) -> None:
        if self._cap:
            self._buf.append(data)

    def _flush_msg(self) -> None:
        if not self._msg_depth:
            return
        sender = self._sender or (self._last_sender if self._joined else "")
        if self._sender:
            self._last_sender = self._sender
        text = "\n".join(self._texts).strip()
        # Progressivo del messaggio DENTRO il documento. Serve a distinguere due
        # scarti che hanno tutto il resto uguale — vedi il commento sull'uid sotto.
        # È stabile fra re-ingest perché dipende solo dal contenuto del file: la
        # stessa passata sullo stesso HTML dà gli stessi numeri, e `INSERT OR IGNORE`
        # continua a fare da ledger invece di gonfiare la tabella a ogni ricarica.
        self._n_msg += 1
        if text and self._msg_id:
            self.msgs.append((self._msg_id, sender, self._ts, text))
        elif text and not self._msg_id:
            # ⇐ IL CASO CHE SPARIVA. Un div.message senza id — markup cambiato,
            # export parziale, frammento troncato — portava via CON SÉ il testo, e
            # nessuno lo contava. `tools/collaudo-quadratura.py` dichiara che «dal
            # solo DB non si distingue un DOPPIONE COLLASSATO da un MESSAGGIO
            # PERSO»: un drop non contabilizzato è precisamente ciò che rende cieco
            # quel confronto. Era l'UNICO estrattore del file a non emettere scarti.
            #
            # ⚠️ `n=` NON è decorazione. `_uid` impasta (source, reason, detail, ts) e
            # qui l'id per definizione non c'è: senza un discriminante due messaggi
            # persi con la stessa forma e lo stesso secondo — o entrambi senza data —
            # producono lo STESSO uid, e `INSERT OR IGNORE` ne tiene uno solo.
            # Sarebbe il difetto che questo blocco cura, spostato di una tabella: e
            # peggiore, perché un conteggio che sembra una misura tranquillizza chi
            # quadra. (Rilievo di b82df434 sulla #77, provato eseguendo `_uid`.)
            self.scartati.append(
                ("no-msg-id", f"{_forma(text, sender)} n={self._n_msg}", self._ts))
        elif self._msg_id and not text:
            # Media e service message: scarto legittimo e previsto dal docstring
            # della classe — ma contarlo costa nulla e rende il totale quadrabile.
            # È lo stesso `_Skip(..., "empty", ...)` degli altri due estrattori.
            # Qui l'id C'È — è la condizione del ramo — e metterlo nel dettaglio
            # rende l'uid unico a costo zero: senza, un album di foto (stesso
            # mittente, stesso secondo, e `len` sempre 0 perché è il ramo «not text»)
            # collasserebbe in UNA riga sola. `id=` è un identificatore, non
            # contenuto: la scelta di `_forma()` resta intatta.
            self.scartati.append(
                ("empty", f"{_forma(text, sender)} id={self._msg_id}", self._ts))
        self._msg_depth = 0
        self._msg_id = self._ts = self._sender = ""
        self._texts = []


def _iter_telegram_html_zip(zip_path: Union[str, Path], members: list[str],
                            budget: _Budget) -> Iterator[Row]:
    """messages.html, messages2.html, … dentro uno zip export (in ordine
    numerico, così i 'joined' a cavallo dei file ereditano il mittente giusto
    per file — al peggio il primo joined di un file resta senza mittente).

    Nota dedup: l'HTML non contiene l'id numerico della chat → la chiave usa il
    titolo. Ricaricare lo stesso export non duplica; mischiare HTML e JSON
    della STESSA chat nello stesso DB invece sì (chiavi diverse) — documentato.
    """
    def order(name: str) -> tuple:
        m = re.search(r"messages(\d*)\.html$", name)
        return (name.rsplit("/", 1)[0], int(m.group(1) or 1) if m else 0)

    with zipfile.ZipFile(zip_path) as z:
        for member in sorted(members, key=order):
            with z.open(member) as f:
                # ERA: `f.read()` — l'intero membro decompresso in RAM, senza tetto.
                html_text = _read_capped(f, member, budget).decode("utf-8", errors="replace")
            p = _TgHtmlParser()
            p.feed(html_text)
            p.close()
            cname = p.chat_title or "telegram-chat"
            for msg_id, sender, ts, text in p.msgs:
                yield (_uid("tg", cname, msg_id), cname, ts,
                       f"[{sender}] {text}" if sender else text,
                       _tg_sender(sender), "", "", "", "")
            # Gli scarti nello STESSO stream delle righe, come fanno tutti gli altri
            # estrattori: `write_rows` li instrada alla tabella `skipped`.
            for motivo, dettaglio, ts in p.scartati:
                yield _Skip("telegram-html", motivo, f"{member} {dettaglio}", ts)


# ── estrattore: zip di documenti generici (.md/.txt) ─────────────────────────

# Le estensioni-testo che un "zip di documenti" può contenere: la stessa "porta"
# di _iter_text (.md/.txt), estesa a uno zip — e ALLARGATA AL CODICE (2026-07-20,
# richiesta esplicita: «indicizziamo il più possibile, poi decidiamo cosa prunare»).
# Il codice sorgente È testo cercabile: il nome di una funzione, un TODO, una
# stringa d'errore. NON i formati-conversazione (.json/.jsonl restano ambigui —
# Telegram vs Claude Code — e li disambigua index_file sul singolo file; dentro il
# BUNDLE li tratta _iter_bundle_zip con l'euristica sul contenuto).
_DOC_ZIP_EXTS = (
    ".md", ".markdown", ".txt", ".text", ".rst", ".adoc",
    # codice
    ".py", ".sh", ".bash", ".zsh", ".js", ".mjs", ".ts", ".tsx", ".jsx",
    ".dart", ".c", ".h", ".cpp", ".hpp", ".cc", ".java", ".kt", ".rs", ".go",
    ".rb", ".php", ".swift", ".lua", ".pl", ".r", ".sql", ".gd", ".tex",
    # markup / config / dati leggibili
    ".html", ".htm", ".css", ".xml", ".svg", ".yaml", ".yml", ".toml",
    ".ini", ".cfg", ".conf", ".env.example", ".csv", ".tsv", ".log",
)


# Soglia di lettura per lo sniff: bastano pochi KB per decidere se un file è testo.
_SNIFF_BYTES = 4096

def _sniff_e_testo(raw: bytes) -> bool:
    """Il contenuto è testo leggibile? (D10/§1, decisione D10 di Neo — 20/07)

    PERCHÉ ESISTE: la classificazione era per ESTENSIONE, cioè un'etichetta, non una
    misura. Sul bundle reale: dei 2.633 file censiti come «non-testo», **829 (31%) sono
    testo travestito** — 264 senza estensione (appunti, todo, script, Dockerfile) più
    estensioni fuori whitelist (.cjs .proto .service .xsd .ndjson). Erano marcati
    «niente da leggere qui» e nessuno li ha mai letti. Neo, sulla D10: «tutti i file
    possono contenere testo o metadati utili, dovremo analizzarli molto bene».

    Il criterio è volutamente CONSERVATIVO — meglio una lapide di troppo che spazzatura
    binaria dentro l'indice full-text:
      · un solo byte NUL → binario, chiuso (nessun formato testuale lo contiene);
      · deve decodificarsi in UTF-8 senza errori di sostituzione rilevanti;
      · ≥ 90% di caratteri stampabili/whitespace sul campione.
    Legge solo i primi _SNIFF_BYTES: decidere non richiede il file intero.
    """
    if not raw:
        return False
    if b"\x00" in raw:
        return False
    try:
        txt = raw.decode("utf-8")
    except UnicodeDecodeError:
        return False
    if not txt.strip():
        return False
    ok = sum(1 for ch in txt if ch.isprintable() or ch in "\n\r\t")
    return ok / len(txt) >= 0.90


def _zipinfo_ts(info: zipfile.ZipInfo) -> str:
    """ts ISO dal `date_time` del membro zip (1980 = 'assente', epoca-zero DOS)."""
    try:
        y, mo, d, h, mi, s = info.date_time
        if y < 1980:
            return ""
        return f"{y:04d}-{mo:02d}-{d:02d}T{h:02d}:{mi:02d}:{s:02d}Z"
    except Exception:  # noqa: BLE001 — date_time malformato: meglio nessun ts
        return ""


def _doc_zip_members(names: list[str]) -> list[str]:
    """I membri-documento di uno zip generico: .md/.txt reali, saltando le voci
    di cartella, i dotfile e le resource-fork di macOS (__MACOSX/, ._*) — che
    altrimenti entrerebbero come documenti-fantasma vuoti."""
    out: list[str] = []
    for n in names:
        if n.endswith("/") or n.startswith("__MACOSX/"):
            continue
        base = Path(n).name
        if base.startswith("._") or base.startswith("."):
            continue
        if Path(n).suffix.lower() in _DOC_ZIP_EXTS:
            out.append(n)
    return out


def _iter_docs_zip(zip_path: Union[str, Path], members: list[str],
                   budget: _Budget) -> Iterator[Row]:
    """Fallback 'zip-di-documenti': uno zip che NON è un export riconosciuto ma
    contiene .md/.txt (output di altri tool, un pacco di note, un dump). Ogni
    documento diventa messaggi cercabili — stessa logica di _iter_text, ma dentro
    un archivio, sotto il budget anti-zip-bomb condiviso (_read_capped conta il
    decompresso). Il path del membro è progetto e chiave insieme: uuid stabile →
    re-index idempotente."""
    with zipfile.ZipFile(zip_path) as z:
        for name in members:
            info = z.getinfo(name)
            with z.open(info) as f:
                raw = _read_capped(f, name, budget)
            text = raw.decode("utf-8", errors="replace")
            yield from _chunk_rows(text, name, _zipinfo_ts(info), name)


# ── estrattore: bundle recupero-sessioni-1777 (.zip) ─────────────────────────
# Il «scarica tutto» dell'app locale di recupero sessioni: un solo zip con
#   sessions/<sid>.jsonl          conversazioni Claude Code (verbatim, dedup, __fN)
#   subagents/<sid>/agent-*.jsonl transcript dei sub-agenti (tool Agent) della
#                                 sessione madre <sid> — dal 16/09/2026 (v. sotto)
#   mcp-logs/<sid>/<server>/…     log dei server MCP collegati
#   workfiles/<cwd-encoded>/…     artefatti delle cartelle di lavoro (opzionali)
#   recupero/…                    schede e .tsv del contratto R1 — dal 24/09/2026
#   documents/…                   i documenti dell'`export` (non conversazioni) — dal
#                                 25/09/2026, stessa trafila dei workfiles
#   inventario/ + MANIFEST.json/md
# Riconoscibile da MANIFEST.json + sessions/. Principi (2026-07-20, con Neo):
#   - indicizzare IL PIÙ POSSIBILE («poi decidiamo cosa prunare»): sessioni come
#     conversazioni, log e workfiles-testo come documenti chunked, codice incluso;
#   - i DOPPIONI collassano in `messages` ma ogni copia lascia un AVVISTAMENTO
#     (tabella sightings) col path del membro: gli incroci («questo file prima era
#     in una cartella, poi in un'altra») diventano query-abili;
#   - i binari (zip/db/dill/so/immagini…) non hanno testo da cercare: NIENTE FTS,
#     ma una LAPIDE per ciascuno in `skipped` (reason='non-testo', detail=path) —
#     l'inventario del «materiale nascosto» resta interrogabile, niente sparisce.


def _sniff_jsonl_kind(head: str) -> str:
    """'cc' | 'mcp-log' | 'text' dalle prime righe di un .jsonl trovato nei
    workfiles (lì l'estensione non basta: backup di sessioni, log e dati veri
    convivono nella stessa cartella)."""
    if ('"type":"user"' in head or '"type":"assistant"' in head
            or '"type": "user"' in head or '"type": "assistant"' in head):
        return "cc"
    if '"sessionId"' in head:
        return "mcp-log"
    return "text"


def _iter_cc_member(z: zipfile.ZipFile, name: str, project: str = "") -> Iterator:
    """Sessione Claude Code dentro uno zip: streaming per riga (il tetto per-membro
    è quello interno di _iter_claude_code) + un avvistamento per ogni riga tenuta."""
    with z.open(name) as f:
        fh = io.TextIOWrapper(f, encoding="utf-8", errors="replace")
        for item in _iter_claude_code(fh, project):
            yield item
            if not isinstance(item, _Skip):
                yield _Sighting(str(item[0]), name)


def _iter_cc_text(text: str, name: str) -> Iterator:
    """Come _iter_cc_member, ma da testo già in RAM (i .jsonl dei workfiles
    passano prima dallo sniff, che li ha già letti)."""
    for item in _iter_claude_code(io.StringIO(text), ""):
        yield item
        if not isinstance(item, _Skip):
            yield _Sighting(str(item[0]), name)


def _workfile_label(name: str) -> str:
    """Etichetta-progetto per un membro workfiles/: cartella-cwd + PRIMA
    sottocartella, non il path intero — le etichette devono restare contabili.

    Perché due livelli e non uno (misurato sul bundle 20260811, 28/08/2026):
    con un livello solo TUTTA la Scrivania collassava in un secchio unico da
    126.043 righe («workfile:-home-…-Scrivania») — un'etichetta che non
    distingue niente non è un'etichetta. Col secondo livello il secchio si
    spacchetta per progetto (vps1777-installer, Documenti, …); i file sciolti
    nella radice della cwd restano sull'etichetta a un livello. Il path
    completo resta cercabile: è la prima riga del contenuto e la fonte
    dell'avvistamento/lapide."""
    parts = name.split("/")
    if len(parts) > 3:
        return f"workfile:{parts[1]}/{parts[2]}"
    return f"workfile:{parts[1]}" if len(parts) > 2 else "workfile"


def _document_label(name: str) -> str:
    """Etichetta-progetto per un membro `documents/` (i DOCUMENTI che l'`export`
    dell'app consegna accanto alle sessioni, 25/09/2026): `document:<prima
    sottocartella>`, o `document` per un file sciolto nella radice — la stessa
    regola del primo livello di `_workfile_label`.

    ⚠️ Oggi l'app scrive `documents/` PIATTA (`<md5-corto-del-path>__<basename>`):
    tutti i documenti prendono l'etichetta `document`. Il nome d'origine resta
    cercabile (è la prima riga del contenuto); la cartella d'origine sta solo nel
    MANIFEST.json dell'export (`documenti.consegnati[].src`), che qui non si legge."""
    parts = name.split("/")
    return f"document:{parts[1]}" if len(parts) > 2 else "document"


def _iter_pdf_bytes(raw: bytes, name: str, label: str, ts: str, *,
                    fonte: str = "bundle-workfiles") -> Iterator:
    """PDF da bytes (membro di zip): stessi tetti di _iter_pdf, stessa resa a chunk.
    pypdf assente o PDF rotto → lapide, mai un crash dell'intero bundle. `fonte` è
    il `source` delle lapidi (la cartella del bundle da cui viene il membro)."""
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(raw))
        if len(reader.pages) > MAX_PDF_PAGES:
            yield _Skip(fonte, "pdf-troppe-pagine", name, ts)
            return
        pages: list[str] = []
        chars = 0
        saltate = 0
        troncato = False
        for page in reader.pages:
            try:
                txt = page.extract_text() or ""
            except Exception:  # noqa: BLE001 — pagina malformata: si salta e si conta
                saltate += 1
                continue
            chars += len(txt)
            if chars > MAX_PDF_TEXT_CHARS:
                troncato = True
                break
            pages.append(txt)
        if saltate:
            yield _Skip(fonte, "pdf-pagine-illeggibili", f"{name}: {saltate} su {len(reader.pages)}", ts)
        if troncato:
            # il testo che segue è PARZIALE: senza lapide passava per il documento intero
            yield _Skip(fonte, "pdf-troncato",
                        f"{name}: oltre {MAX_PDF_TEXT_CHARS} caratteri, tenute {len(pages)} pagine", ts)
        text = "\n\n".join(pages).strip()
        if text:
            yield from _chunk_rows(f"[{name}]\n{text}", label, ts, name)
        else:
            yield _Skip(fonte, "pdf-senza-testo", name, ts)
    except Exception as exc:  # noqa: BLE001 — ImportError/PdfReadError/…
        yield _Skip(fonte, "pdf-illeggibile", f"{name}: {exc}", ts)


# ── occhi e apriscatole (28/08/2026, punto B5 del piano post-format) ──────────
# OCR LOCALE — ma NON in questo processo, ed è un invariante di sicurezza:
# 🔴 la prima versione importava `subprocess` e lanciava tesseract QUI. Il
#    presidio test_gateway_non_tocca_docker l'ha bocciata in CI (giustamente:
#    «il gateway non esegue processi — scrive un intent, non agisce», ed è
#    doppiamente vero per un parser di immagini con la storia CVE di tesseract
#    dentro il servizio ESPOSTO). L'OCR vive in un servizio interno dedicato
#    (`services/ocr`, senza porte pubblicate né volumi) e da qui lo si chiama
#    via HTTP con la stdlib: se il servizio non c'è, ogni immagine lascia una
#    lapide dichiarata — mai un salto muto, mai un subprocess nel gateway.
# La scelta tesseract-locale (vs NotebookLM) resta deliberata: il percorso
# NotebookLM (`vps1777 archive-ingest`) manda il documento INTERO a Google
# (registro privacy 10/08) — va bene per il file pregiato singolo, non per
# 775 screenshot privati in batch. Ricetta `-l ita+eng` provata su
# _chat/ocr1777 (21-22/07: 562/562 immagini, 0 errori).
_IMG_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff")
MAX_IMG_BYTES = 12 * 1024 * 1024
_OCR_TIMEOUT_S = 120            # il tetto di ocr1777: sul corpus non è mai scattato
_OCR_MAX_RISPOSTA = 5 * 1024 * 1024    # il testo di UNA immagine: oltre, non è una risposta sensata


def _ocr_url() -> str:
    """L'endpoint del servizio OCR interno ('' = non configurato → lapidi)."""
    return os.environ.get("OCR_URL", "").strip()


_ZIP_ANNIDATI_EXTS = (".zip", ".skill")   # .skill È uno zip (misurato: file(1))
MAX_ZIP_ANNIDATO_MEMBRI = 2000            # anti-bomba: oltre, lapide dichiarata


def _iter_immagine_bytes(raw: bytes, name: str, label: str, ts: str, *,
                         fonte: str = "bundle-workfiles") -> Iterator:
    """OCR di un'immagine → righe marcate [ocr], o una lapide che dice perché no.

    La chiamata è HTTP verso il servizio interno `ocr` (stdlib urllib): questo
    processo non esegue niente. POST dei byte nudi, risposta = testo nudo."""
    if len(raw) > MAX_IMG_BYTES:
        yield _Skip(fonte, "immagine-troppo-grande", name, ts)
        return
    url = _ocr_url()
    if not url:
        yield _Skip(fonte, "ocr-non-disponibile", name, ts)
        return
    try:
        req = urllib.request.Request(url, data=raw, method="POST",
                                     headers={"Content-Type": "application/octet-stream"})
        with urllib.request.urlopen(req, timeout=_OCR_TIMEOUT_S) as resp:
            grezzo = resp.read(_OCR_MAX_RISPOSTA + 1)
        if len(grezzo) > _OCR_MAX_RISPOSTA:
            yield _Skip(fonte, "ocr-risposta-troppo-grande", name, ts)
            return
        testo = grezzo.decode("utf-8", errors="replace").strip()
    except Exception as exc:        # servizio giù, timeout: lapide, mai un crash
        yield _Skip(fonte, "ocr-errore", f"{name}: {type(exc).__name__}", ts)
        return
    if not testo:
        yield _Skip(fonte, "ocr-vuoto", name, ts)
        return
    yield from _chunk_rows(f"[{name}] [ocr]\n{testo}", label, ts, name)


def _leggi_membro_annidato(z: zipfile.ZipFile, m: str, visibile: str,
                           budget: _Budget) -> tuple[bytes | None, str]:
    """I byte di un membro dell'annidato, o il motivo della sua lapide. Il tetto GLOBALE
    (budget finito) non si assorbe: quell'errore sale."""
    try:
        with z.open(m) as f:
            return _read_capped(f, visibile, budget), ""
    except ValueError:
        if budget.left < 0:
            raise               # il tetto dell'ARCHIVIO intero non si assorbe
        return None, "membro-oltre-tetto"
    except Exception:
        return None, "membro-illeggibile"


def _iter_membro_annidato(raw_m: bytes, visibile: str, ext: str, label: str, ts: str,
                          fonte: str) -> Iterator:
    """Un membro dell'annidato nella trafila del suo tipo: immagine, pdf, json/jsonl,
    documento, testo riconosciuto dallo sniff; un archivio dentro l'archivio è una lapide."""
    if ext in _ZIP_ANNIDATI_EXTS:
        yield _Skip(fonte, "zip-annidato-oltre-profondita", visibile, ts)
    elif ext in _IMG_EXTS:
        yield from _iter_immagine_bytes(raw_m, visibile, label, ts, fonte=fonte)
    elif ext == ".pdf":
        yield from _iter_pdf_bytes(raw_m, visibile, label, ts, fonte=fonte)
    elif ext in (".jsonl", ".json"):
        text = raw_m.decode("utf-8", errors="replace")
        if _sniff_jsonl_kind(text[:20000]) == "cc":
            yield from _iter_cc_text(text, visibile)
        else:
            yield from _chunk_rows(text, label, ts, visibile, chunk_chars=4000)
    elif ext in _DOC_ZIP_EXTS:
        yield from _chunk_rows(f"[{visibile}]\n" + raw_m.decode("utf-8", errors="replace"),
                               label, ts, visibile)
    elif _sniff_e_testo(raw_m[:_SNIFF_BYTES]):
        yield from _chunk_rows(f"[{visibile}] [testo-sniffato]\n"
                               + raw_m.decode("utf-8", errors="replace"),
                               label, ts, visibile)
    else:
        yield _Skip(fonte, "non-testo", visibile, ts)


def _iter_zip_annidato(raw: bytes, name: str, label: str, ts: str,
                       budget: _Budget, *, fonte: str = "bundle-workfiles") -> Iterator:
    """UN livello di archivio dentro i workfiles (zip e .skill): i membri passano
    dalla stessa trafila (testo, jsonl, pdf, immagini→OCR, sniff). Un archivio
    dentro l'annidato NON si apre — profondità 1, anti-bomba: lapide dichiarata.
    Il tetto GLOBALE (budget) propaga sempre; quello per-membro diventa lapide."""
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
        membri = [m for m in z.namelist() if not m.endswith("/")]
    except Exception:
        yield _Skip(fonte, "zip-illeggibile", name, ts)
        return
    if len(membri) > MAX_ZIP_ANNIDATO_MEMBRI:
        yield _Skip(fonte, "zip-troppi-membri", f"{name}: {len(membri)}", ts)
        return
    for m in membri:
        visibile = f"{name}!{m}"
        raw_m, motivo = _leggi_membro_annidato(z, m, visibile, budget)
        if raw_m is None:
            yield _Skip(fonte, motivo, visibile, ts)
            continue
        yield from _iter_membro_annidato(raw_m, visibile, Path(m).suffix.lower(), label, ts, fonte)


# I membri top-level del bundle che questo indexer SA leggere. È la mappa del
# dispatch di `_iter_bundle_zip` scritta come DATO, perché il bundle è prodotto da
# un'altra app (recupero-sessioni-1777, fuori da questo repo) e quando aggiunge
# una cartella nuova qui non si rompe niente: il ramo `else` la dichiarava
# «non-indicizzato-ridondante» (oggi «membro-sconosciuto») e andava avanti. È
# successo il 16/09/2026 con
# `subagents/`: 662 transcript (356 MB) usciti dal bundle, elencati nel MANIFEST,
# e mai entrati nell'archivio — un `_Skip` corretto per MANIFEST.json era una
# sparizione per una cartella intera. Il canary in test_archive_indexer.py
# verifica che questa tupla e il dispatch dicano la stessa cosa (una costante
# che nessuno confronta col codice invecchia in silenzio) e che ogni prefisso qui
# venga indicizzato davvero; il lato-bundle può leggere la stessa tupla per il
# suo test speculare.
# ⚠️ La tupla dei prefissi resta su UNA riga e letterale: l'app che produce il bundle
# la legge da questo file con una regex (`^BUNDLE_PREFISSI_INDICIZZATI\s*=\s*\(…\)`)
# e decide da lì se usare `recupero/` o il ponte `workfiles/_recupero-1777/`.
BUNDLE_PREFISSI_INDICIZZATI = ("sessions", "subagents", "mcp-logs", "workfiles", "recupero", "documents")
# Le cartelle-documento del bundle: stessa trafila (`_iter_documento_bundle`), cambia
# il `source` delle lapidi e l'etichetta. `documents/` dal 25/09/2026: la scrive
# l'`export` dell'app accanto a MANIFEST.json e sessions/, e uno zip di quella cartella
# è riconosciuto come bundle — prima ogni documento finiva nella lapide
# `membro-sconosciuto`.
_BUNDLE_CARTELLE_DOCUMENTI = {
    "workfiles": ("bundle-workfiles", _workfile_label),
    "documents": ("bundle-documents", _document_label),
}
BUNDLE_FILE_INDICIZZATI = ("inventario/inventario-sessioni.tsv", "MANIFEST.md")
# Letto ma NON come testo (dal 24/09/2026): le chiavi del manifest che servono a
# collaudare l'ingest vanno nella scheda `meta`. Prima era «ridondante» — e con lui
# spariva `previsione_ingest`, il metro che l'app scrive apposta per l'ingest.
BUNDLE_FILE_IN_META = ("MANIFEST.json",)
BUNDLE_FILE_RIDONDANTI = ("inventario/inventario-sessioni.json",)
# Le radici da cui si legge il contratto `recupero/`: la prima è la sua, la seconda il
# PONTE di livello 0 (sotto `workfiles/`, già indicizzato), che l'app usa quando la sua
# copia dell'indexer non conosce ancora `recupero`. Il ponte è un ALIAS: stessa lettura,
# tabelle comprese, righe identiche (vedi `_normalizza_recupero`).
BUNDLE_RADICI_RECUPERO = ("recupero/", "workfiles/_recupero-1777/")

# ── il contratto `recupero/` (R1, 24/09/2026) ─────────────────────────────────
# Specifica: CONTRATTO-RECUPERO.md dell'app che produce il bundle (fuori da questo
# repo). Il bundle porta, oltre alle conversazioni, ciò che nell'archivio non aveva
# una forma: le schede di sessione (stato, ultime parole, fili, commit), le stirpi,
# le memorie e tre .tsv di dati strutturati. Tutto `.md` e `.tsv`, mai json: sotto
# `workfiles/` un .json con `"type": "user"` verrebbe letto come conversazione.
RECUPERO_CONTRATTO = "R1"
# sottocartella → (tipo atteso nel front-matter, etichetta, sender, campo obbligatorio)
_RECUPERO_SCHEDE = {
    "sessioni": ("sessione", "recupero:sessioni", "recupero", "sessionId"),
    "stirpi": ("stirpe", "recupero:stirpi", "recupero", "id"),
    "memorie": ("memoria", "recupero:memorie", "memory", "path"),
}
# .tsv → (tabella, colonne che non possono essere vuote: la chiave primaria). Per
# `sessioni` la chiave è (sessionId, file) dal 25/09/2026: una riga per filone.
_RECUPERO_TSV = {
    "recupero/sessioni.tsv": ("sessioni", ("sessionId", "file")),
    "recupero/archi.tsv": ("archi", ("da", "a", "relazione")),
    "recupero/memorie.tsv": ("memorie", ("path",)),
}
# le chiavi del MANIFEST.json che vanno in `meta`: (chiave in meta, chiave nel manifest)
_MANIFEST_IN_META = (
    ("bundle_generated", "generated"),
    ("bundle_previsione_ingest", "previsione_ingest"),
    ("bundle_recupero", "recupero"),
)


def _leggi_front_matter(testo: str) -> tuple[Union[dict, None], str, str, str]:
    """(campi, corpo, motivo, perché) di una scheda `recupero/*.md`.

    Il formato del contratto: prima riga `---`, righe `chiave: valore` (un valore
    su una riga, niente YAML annidato), una seconda riga `---`, poi il corpo. Se il
    front-matter non c'è o non si chiude, `campi` è None e `motivo`/`perché` dicono
    cosa manca — chi chiama ne fa una lapide, mai un salto muto. Una riga senza `:`
    dentro il front-matter NON si ignora: il formato è rigido apposta, e una riga
    che non si capisce vuol dire che chi scrive e chi legge non parlano la stessa
    versione."""
    t = testo[1:] if testo.startswith("﻿") else testo
    righe = t.split("\n")
    if righe[0].rstrip("\r").strip() != "---":
        return None, "", "recupero-senza-front-matter", (
            "la prima riga non è '---': manca il front-matter del contratto")
    campi: dict = {}
    for i, riga in enumerate(righe[1:], start=1):
        r = riga.rstrip("\r")
        if r.strip() == "---":
            return campi, "\n".join(righe[i + 1:]), "", ""
        if not r.strip():
            continue
        if ":" not in r:
            return None, "", "recupero-front-matter-malformato", (
                f"riga {i + 1} del front-matter senza ':' ({r[:60]!r})")
        k, v = r.split(":", 1)
        campi[k.strip()] = v.strip()
    return None, "", "recupero-senza-front-matter", (
        "il front-matter si apre con '---' e non si chiude mai")


_RE_TS_ISO_Z = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?Z$")


def _ts_dopo(ts: str, ms: int) -> str:
    """`ts` + `ms` millisecondi, nello stesso formato ISO con `Z` e i millesimi.

    Serve a mettere la scheda di sessione DOPO l'ultimo messaggio: `get_conversation`
    ordina per (ts, uuid), e a ts uguale deciderebbe lo sha1 dell'uuid — la scheda
    usciva prima o dopo l'ultima riga a caso. Tre casi:
      · con la frazione (`…25.834Z`, la forma di Claude Code): si somma, e si
        riscrive con 3 cifre (6 se la fonte ne aveva più di 3);
      · SENZA frazione (`…25Z`): `…25.001Z` ordinerebbe PRIMA di `…25Z` come
        stringa ('.' < 'Z'), cioè il contrario di ciò che serve — si parte dal
        secondo dopo (`…26.000Z` per il primo pezzo, `…26.001Z` per il secondo);
      · formato non riconosciuto (o vuoto): resta com'è. Non si inventa un tempo
        da una stringa che non si capisce; l'ordine in quel caso non è garantito.
    """
    import datetime
    m = _RE_TS_ISO_Z.match(ts or "")
    if not m:
        return ts
    base = datetime.datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S")
    frac = m.group(2)
    if frac is None:
        t = base + datetime.timedelta(seconds=1, milliseconds=ms - 1)
        cifre = 3
    else:
        t = base + datetime.timedelta(microseconds=int(frac[:6].ljust(6, "0")),
                                      milliseconds=ms)
        cifre = 3 if len(frac) <= 3 else 6
    out = t.strftime("%Y-%m-%dT%H:%M:%S.%f")[:20 + cifre] + "Z"
    return out if out > ts else ts


def _normalizza_recupero(name: str) -> Union[str, None]:
    """Il nome di un membro del contratto nella forma CANONICA `recupero/…`, o None.

    `workfiles/_recupero-1777/` è il PONTE (livello 0): l'app lo sceglie quando la
    SUA copia dell'indexer non dichiara ancora `recupero` — cioè proprio quando è
    più vecchia di quella che riceverà il bundle. Senza alias quei bundle
    perdevano le tabelle. Le righe devono essere le stesse da una radice o
    dall'altra: uuid, testo e avvistamenti usano la forma canonica, così lo stesso
    contenuto arrivato dalle due strade non raddoppia. La radice usata resta
    scritta nel manifest (`meta.bundle_recupero.radice`)."""
    for radice in BUNDLE_RADICI_RECUPERO:
        if name.startswith(radice):
            return "recupero/" + name[len(radice):]
    return None


def _iter_recupero_scheda(z: zipfile.ZipFile, info: zipfile.ZipInfo, name: str,
                          budget: _Budget) -> Iterator:
    """Una scheda `recupero/{sessioni,stirpi,memorie}/*.md` → righe di `messages`.
    `name` è la forma canonica `recupero/…` (vedi `_normalizza_recupero`); le
    lapidi citano il nome VERO nello zip, che è quello che chi le legge cerca.

    · sessione: `sender='recupero'`, etichetta `recupero:sessioni`,
      uuid = `_uid("recupero", membro, idx)`. Il chunk 0 ha **`parent_uuid` =
      `last_uuid`**: la scheda diventa una FOGLIA della conversazione, e il cammino
      `parent_uuid` di `get_conversation` la trova senza toccare archive-mcp; i
      chunk successivi pendono dal precedente. **La scheda viene dopo l'ultimo
      messaggio: 1 ms in più, perché get_conversation ordina per (ts, uuid)** — a
      ts uguale l'ordine lo deciderebbe lo sha1. Il chunk k ha `last_ts` + (k+1) ms.
    · stirpe: come la sessione (stessi ts a passi di 1 ms), ma il chunk 0 non ha
      padre (non c'è UNA conversazione a cui appartiene). Il front-matter del
      contratto non porta un ts: si usa `last_ts` se c'è, altrimenti la data del
      membro nello zip.
    · memoria: `sender='memory'` (lo stesso regime delle memorie claude.ai),
      etichetta `recupero:memorie`, UNA riga con uuid stabile sul `path` d'origine
      → una memoria cambiata fra due bundle lascia la versione vecchia in
      `revisions` invece di un doppione; ts = `mtime`.

    Tutte con `ts_source='data-export'`: una scheda è una FOTOGRAFIA (cambia fra
    un bundle e l'altro, e la versione uscente va in `revisions`), non un evento
    detto una volta. Il testo indicizzato è il corpo preceduto da `[<membro>]`,
    come i documenti del bundle: il membro porta il sessionId, che così si trova
    con FTS anche quando il corpo non lo ripete. Ogni riga lascia un avvistamento,
    e in coda una `_Potatura`: se la versione precedente dello stesso membro aveva
    PIÙ pezzi, quelli in più non restano orfani a fingersi correnti.
    Chunk da 8000 caratteri: una scheda di sessione (~4 KB per contratto, 4,5 KB
    misurati su una vera il 24/09) resta in una riga sola."""
    nome_zip = info.filename
    tipo_atteso, project, sender, chiave = _RECUPERO_SCHEDE[name.split("/")[1]]
    ts_zip = _zipinfo_ts(info)
    with z.open(info) as f:
        testo = _read_capped(f, nome_zip, budget).decode("utf-8", errors="replace")
    campi, corpo, motivo, perche = _leggi_front_matter(testo)
    if campi is None:
        yield _Skip("bundle-recupero", motivo, f"{nome_zip}: {perche} (contratto "
                    f"{RECUPERO_CONTRATTO}: '---', righe 'chiave: valore', '---', corpo)",
                    ts_zip)
        return
    contratto = campi.get("contratto", "")
    if contratto != RECUPERO_CONTRATTO:
        yield _Skip("bundle-recupero", "recupero-contratto-ignoto",
                    f"{nome_zip}: contratto {contratto or '(assente)'!r}, questo indexer "
                    f"legge solo {RECUPERO_CONTRATTO} — la scheda NON entra. Se l'app è "
                    f"passata a una versione nuova del contratto, va aggiornato l'indexer "
                    f"(archive_indexer.py, RECUPERO_CONTRATTO)", ts_zip)
        return
    if campi.get("tipo", "") != tipo_atteso:
        yield _Skip("bundle-recupero", "recupero-fuori-contratto",
                    f"{nome_zip}: tipo {campi.get('tipo', '')!r} dentro "
                    f"recupero/{name.split('/')[1]}/, atteso {tipo_atteso!r}", ts_zip)
        return
    if not campi.get(chiave, ""):
        yield _Skip("bundle-recupero", "recupero-fuori-contratto",
                    f"{nome_zip}: il front-matter di una scheda '{tipo_atteso}' non porta "
                    f"'{chiave}' (obbligatorio: è ciò che la identifica)", ts_zip)
        return
    testo_idx = f"[{name}]\n{corpo.strip()}"
    if tipo_atteso == "memoria":
        uuid = _uid("recupero-memoria", campi["path"])
        yield (uuid, project, campi.get("mtime") or ts_zip, testo_idx, sender,
               "", "", "", "", "data-export")
        yield _Sighting(uuid, name)
        yield _Potatura(name, project, (uuid,))
        return
    ts = campi.get("last_ts") or ts_zip
    padre = campi.get("last_uuid", "") if tipo_atteso == "sessione" else ""
    tenuti: list[str] = []
    for idx, (_u, _p, _t, pezzo) in enumerate(
            _chunk_rows(testo_idx, project, ts, name, chunk_chars=8000)):
        uuid = _uid("recupero", name, str(idx))
        yield (uuid, project, _ts_dopo(ts, idx + 1), pezzo, sender, "", "", "", padre,
               "data-export")
        yield _Sighting(uuid, name)
        tenuti.append(uuid)
        padre = uuid
    yield _Potatura(name, project, tuple(tenuti))


def _iter_recupero_tsv(z: zipfile.ZipFile, info: zipfile.ZipInfo, name: str,
                       budget: _Budget) -> Iterator:
    """Un `.tsv` di `recupero/` → `_Record` per la sua tabella, MAI righe di
    `messages`: sono relazioni da interrogare, non testo da cercare. `name` è la
    forma canonica; le lapidi citano il nome vero nello zip.

    Prima riga = intestazione, campi separati da TAB. Le colonne si prendono per
    NOME: una colonna in più (in coda, contratto «non cambia versione») si ignora;
    una colonna del contratto che manca vuol dire un'altra versione, e il file
    intero lascia una lapide invece di riempire la tabella a metà. Una riga col
    numero di campi sbagliato (un TAB dentro un valore) o con la chiave vuota
    lascia la SUA lapide, col numero di riga, e le altre entrano."""
    nome_zip = info.filename
    tabella, chiavi = _RECUPERO_TSV[name]
    colonne = _TABELLE_RECORD[tabella]
    ts_zip = _zipinfo_ts(info)
    with z.open(info) as f:
        testo = _read_capped(f, nome_zip, budget).decode("utf-8", errors="replace")
    righe = [r.rstrip("\r") for r in testo.lstrip("﻿").split("\n")]
    while righe and not righe[-1].strip():
        righe.pop()
    intest = righe[0].split("\t") if righe else []
    mancanti = [c for c in colonne if c not in intest]
    if mancanti:
        yield _Skip("bundle-recupero", "recupero-tsv-fuori-contratto",
                    f"{nome_zip}: l'intestazione non ha {', '.join(mancanti)} (contratto "
                    f"{RECUPERO_CONTRATTO}: {' '.join(colonne)}) — nessuna riga di "
                    f"`{tabella}` entra da questo file", ts_zip)
        return
    pos = {c: intest.index(c) for c in colonne}
    for n_riga, riga in enumerate(righe[1:], start=2):
        if not riga.strip():
            continue
        campi = riga.split("\t")
        if len(campi) != len(intest):
            yield _Skip("bundle-recupero", "recupero-tsv-fuori-contratto",
                        f"{nome_zip} riga {n_riga}: {len(campi)} campi, l'intestazione ne "
                        f"ha {len(intest)} (un TAB dentro un valore?) — riga saltata",
                        ts_zip)
            continue
        valori = {c: campi[pos[c]] for c in colonne}
        vuote = [c for c in chiavi if not valori[c].strip()]
        if vuote:
            yield _Skip("bundle-recupero", "recupero-tsv-fuori-contratto",
                        f"{nome_zip} riga {n_riga}: chiave vuota ({', '.join(vuote)}) — "
                        f"riga saltata", ts_zip)
            continue
        yield _Record(tabella, valori)


def _iter_recupero_member(z: zipfile.ZipFile, nome_zip: str, name: str,
                          budget: _Budget) -> Iterator:
    """Dispatch dentro `recupero/` (o il ponte): `nome_zip` è il nome vero, `name`
    la forma canonica `recupero/…`. Le schede, i tre .tsv, e per tutto il resto la
    lapide `membro-sconosciuto` — la stessa di un prefisso che l'indexer non
    conosce, così un `count(*)` su quel motivo dice anche qui se il bundle è
    cresciuto più dell'indexer."""
    info = z.getinfo(nome_zip)
    parti = name.split("/")
    if name in _RECUPERO_TSV:
        yield from _iter_recupero_tsv(z, info, name, budget)
    elif (len(parti) == 3 and parti[1] in _RECUPERO_SCHEDE
          and Path(name).suffix.lower() == ".md"):
        yield from _iter_recupero_scheda(z, info, name, budget)
    else:
        yield _Skip("bundle", "membro-sconosciuto", nome_zip, "")


def _iter_manifest_json(z: zipfile.ZipFile, name: str, budget: _Budget) -> Iterator:
    """`MANIFEST.json` → le chiavi che servono (`generated`, `previsione_ingest`,
    `recupero`) nella scheda `meta`, come json; il membro NON diventa testo (la sua
    prosa la porta già MANIFEST.md). Una chiave che il manifest non ha viene TOLTA
    da `meta`: la scheda dice l'ultimo bundle letto, e una chiave rimasta da un
    bundle precedente parlerebbe per lui. Il membro lascia comunque una lapide che
    dice dov'è finito — «letto a metà» detto, non taciuto."""
    info = z.getinfo(name)
    try:
        with z.open(info) as f:
            dati = json.loads(_read_capped(f, name, budget))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        yield _Skip("bundle", "manifest-illeggibile",
                    f"{name}: non è json ({exc}) — previsione_ingest e recupero NON "
                    f"arrivano in meta", "")
        return
    if not isinstance(dati, dict):
        yield _Skip("bundle", "manifest-illeggibile",
                    f"{name}: è json ma non un oggetto — previsione_ingest e recupero "
                    f"NON arrivano in meta", "")
        return
    for chiave_meta, chiave in _MANIFEST_IN_META:
        v = dati.get(chiave)
        if v is not None and not isinstance(v, str):
            v = json.dumps(v, ensure_ascii=False, sort_keys=True)
        yield _Record("meta", {"key": chiave_meta, "value": v})
    yield _Skip("bundle", "manifest-in-meta",
                f"{name}: {', '.join(c for _m, c in _MANIFEST_IN_META)} → meta "
                f"({', '.join(m for m, _c in _MANIFEST_IN_META)}); il resto non si "
                f"indicizza, MANIFEST.md ne porta la prosa", "")


def _motivo_inventario_json(ha_recupero: bool) -> tuple[str, str]:
    """Il motivo della lapide di `inventario-sessioni.json`, che fino al 24/09/2026
    diceva «ridondante» SENZA CONDIZIONI — ed era falso: stirpi, archi e memorie
    stavano solo lì, e con lo zip cancellato dopo l'ingest sparivano sotto un
    verdetto che diceva «niente di perso». Ora il motivo dipende da cosa il bundle
    porta davvero. Le due radici del contratto contano allo stesso modo (il ponte
    è un alias), e il testo non nomina quale: la lapide è la stessa per lo stesso
    contenuto."""
    if ha_recupero:
        return ("non-indicizzato-ridondante",
                "stirpi, archi e memorie di questo bundle entrano dalle schede e dai .tsv "
                f"del contratto {RECUPERO_CONTRATTO} (recupero/ o il ponte "
                "workfiles/_recupero-1777/)")
    return ("non-indicizzato-senza-recupero",
            "il bundle non ha recupero/ (né il ponte workfiles/_recupero-1777/): stirpi, "
            "archi e memorie che porta SOLO in questo json NON entrano nell'archivio (e il "
            "gateway cancella lo zip dopo l'ingest). Cura: rifare il bundle con un'app che "
            f"produce recupero/ (contratto {RECUPERO_CONTRATTO})")


def _iter_subagent_member(z: zipfile.ZipFile, name: str) -> Iterator:
    """Transcript di un SUB-AGENTE (`subagents/<sid>/agent-<hash>.jsonl`): una
    conversazione Claude Code a tutti gli effetti, letta con lo stesso
    estrattore delle sessioni (`_iter_claude_code`: uuid nativi per riga, il
    `isSidechain` che marca le righe di tipo user come `mandato`). Tre
    differenze, tutte per non confondersi con la MADRE:

      · l'etichetta-progetto è `subagent:<etichetta-cwd>` (stessa grammatica
        `kind:dettaglio` di `mcp-log:`/`workfile:`): una ricerca sul progetto
        della madre non pesca i 356 MB di output degli agenti, e un filtro
        `project LIKE 'subagent:%'` li prende tutti;
      · l'avvistamento porta il path del membro, che contiene il sid della madre
        e l'hash dell'agente: il legame madre→agente si legge da `sightings`
        (`WHERE source LIKE 'subagents/<sid>/%'`), come per i backup nei workfiles;
      · un eventuale titolo (`ai-title`) NON si aggancia al sid — collasserebbe
        col titolo della madre (uid = sha del sessionId) e lo sovrascriverebbe —
        ma al path del membro.

    Le righe-messaggio NON collidono con la madre: gli uuid sono per messaggio,
    non per sessione (misurato il 16/09/2026 su una coppia reale: 39.701 uuid
    nella madre, 101 nell'agente, intersezione 0; su 219 transcript locali
    nessun `ai-title`). Se un giorno un uuid comparisse in entrambi, il
    collasso per uuid + i due avvistamenti sono esattamente il regime
    previsto per le copie."""
    with z.open(name) as f:
        fh = io.TextIOWrapper(f, encoding="utf-8", errors="replace")
        for item in _iter_claude_code(fh, ""):
            if isinstance(item, _Skip):
                yield item          # stesse lapidi delle sessioni (source 'claude-code')
                continue
            riga = list(item)
            if riga[4] == "title":
                riga[0] = _uid("cc-title", name)
            riga[1] = f"subagent:{riga[1]}"
            yield tuple(riga)
            yield _Sighting(str(riga[0]), name)


def _iter_documento_bundle(z: zipfile.ZipFile, info: zipfile.ZipInfo, label: str,
                           budget: _Budget, *, fonte: str) -> Iterator:
    """Un membro-documento del bundle (`workfiles/…` o `documents/…`) → righe, o una
    lapide che dice perché no. Estratta il 25/09/2026 dal ramo `workfiles` di
    `_iter_bundle_zip` perché `documents/` ne avesse la stessa trafila senza una
    copia: .jsonl/.json sniffati (un backup di sessione diventa CONVERSAZIONE), testo
    a chunk, PDF, immagini → OCR, zip annidati a un livello, e per il resto lo sniff
    del contenuto prima della lapide `non-testo`. `fonte` è il `source` delle lapidi."""
    name = info.filename
    ext = Path(name).suffix.lower()
    ts = _zipinfo_ts(info)
    if ext in (".jsonl", ".json"):
        with z.open(info) as f:
            raw = _read_capped(f, name, budget)
        text = raw.decode("utf-8", errors="replace")
        kind = _sniff_jsonl_kind(text[:20000])
        if kind == "cc":
            # un backup di sessione dentro i workfiles: si indicizza
            # come CONVERSAZIONE (collassa per uuid con la copia di
            # sessions/) e l'avvistamento registra il path — l'incrocio.
            yield from _iter_cc_text(text, name)
        else:
            yield from _chunk_rows(text, label, ts, name, chunk_chars=4000)
    elif ext in _DOC_ZIP_EXTS:
        with z.open(info) as f:
            raw = _read_capped(f, name, budget)
        body = f"[{name}]\n" + raw.decode("utf-8", errors="replace")
        yield from _chunk_rows(body, label, ts, name)
    elif ext == ".pdf":
        with z.open(info) as f:
            raw = _read_capped(f, name, budget, cap=MAX_PDF_BYTES)
        yield from _iter_pdf_bytes(raw, name, label, ts, fonte=fonte)
    elif ext in _IMG_EXTS or ext in _ZIP_ANNIDATI_EXTS:
        # B5 «occhi e apriscatole». La lettura è INTERA (serve il
        # file completo per OCR/unzip) e il tetto per-membro qui
        # NON può abortire: la prima stesura lasciava propagare il
        # ValueError di _read_capped e mcp_dash_bak040826.zip
        # (>512MB decompressi) ha UCCISO l'intero re-ingest del
        # bundle (28/08 sera, misurato sul vivo). Ora: lapide
        # dichiarata e si prosegue — il tetto GLOBALE del budget
        # invece propaga sempre, è la difesa anti zip-bomb.
        try:
            with z.open(info) as f:
                raw = _read_capped(f, name, budget)
        except ValueError:
            if budget.left < 0:
                raise
            yield _Skip(fonte, "membro-oltre-tetto", name, ts)
            return
        if ext in _IMG_EXTS:
            yield from _iter_immagine_bytes(raw, name, label, ts, fonte=fonte)
        else:
            yield from _iter_zip_annidato(raw, name, label, ts, budget, fonte=fonte)
    else:
        # PRIMA della lapide: guarda il CONTENUTO, non l'estensione (D10/§1).
        # Un file «fuori whitelist» può essere testo pieno — 829 lo erano.
        with z.open(info) as f:
            campione = f.read(_SNIFF_BYTES)
        if _sniff_e_testo(campione):
            with z.open(info) as f:
                raw = _read_capped(f, name, budget)
            # marcato [testo-sniffato] perché sia distinguibile da un file
            # entrato per estensione: chi legge deve sapere COME ci è arrivato.
            body = f"[{name}] [testo-sniffato]\n" + raw.decode("utf-8", errors="replace")
            yield from _chunk_rows(body, label, ts, name)
        else:
            # binario vero: lapide col path, contata.
            yield _Skip(fonte, "non-testo", name, ts)


def _iter_log_mcp(z: zipfile.ZipFile, name: str, budget: _Budget) -> Iterator:
    """Un membro di `mcp-logs/`: documento a pezzi, col nome del server nell'etichetta."""
    # log MCP → documento chunked cercabile, col server nell'etichetta.
    # Chunk larghi (4000): righe JSON dense, meno righe-indice.
    info = z.getinfo(name)
    with z.open(info) as f:
        raw = _read_capped(f, name, budget)
    parts = name.split("/")
    server = parts[2] if len(parts) >= 4 else "mcp"
    yield from _chunk_rows(raw.decode("utf-8", errors="replace"),
                           f"mcp-log:{server}", _zipinfo_ts(info), name,
                           chunk_chars=4000)


def _iter_file_di_radice(z: zipfile.ZipFile, name: str, budget: _Budget,
                         ha_recupero: bool) -> Iterator:
    """I file che il bundle porta per NOME (inventario, manifest, meta), e ciò che nessuno conosce."""
    if name == "inventario/inventario-sessioni.tsv":
        info = z.getinfo(name)
        with z.open(info) as f:
            raw = _read_capped(f, name, budget)
        yield from _chunk_rows(raw.decode("utf-8", errors="replace"),
                               "inventario", _zipinfo_ts(info), name,
                               chunk_chars=4000)
    elif name == "MANIFEST.md":
        info = z.getinfo(name)
        with z.open(info) as f:
            raw = _read_capped(f, name, budget)
        yield from _chunk_rows(raw.decode("utf-8", errors="replace"),
                               "manifest", _zipinfo_ts(info), name)
    elif name in BUNDLE_FILE_IN_META:
        yield from _iter_manifest_json(z, name, budget)
    elif name in BUNDLE_FILE_RIDONDANTI:
        # inventario-sessioni.json: non si indicizza (la parte leggibile è
        # il .tsv), e il motivo dice se ciò che porta di suo è entrato da
        # un'altra parte — dichiarato, non sparito.
        motivo, perche = _motivo_inventario_json(ha_recupero)
        yield _Skip("bundle", motivo, f"{name}: {perche}", "")
    else:
        # Un membro che NESSUN ramo conosce: cartella nuova del bundle
        # (il caso `subagents/` del 16/09) o file inatteso. Lapide con un
        # motivo SUO, distinto da «ridondante»: ridondante è un verdetto,
        # questo è un'ammissione — e un `count(*)` su questo motivo dopo
        # un ingest dice subito se il bundle è cresciuto più dell'indexer.
        yield _Skip("bundle", "membro-sconosciuto", name, "")


def _iter_bundle_zip(zip_path: Union[str, Path], budget: _Budget) -> Iterator:
    with zipfile.ZipFile(zip_path) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        ha_recupero = any(_normalizza_recupero(n) is not None for n in names)
        for name in names:
            ext = Path(name).suffix.lower()
            top = name.split("/", 1)[0]
            canonico = _normalizza_recupero(name)
            if canonico is not None:
                # contratto `recupero/` R1 (24/09/2026), dalla sua radice o dal ponte
                # workfiles/_recupero-1777/ (PRIMA del ramo workfiles, che altrimenti
                # lo leggerebbe come testo): schede → messages, .tsv → tabelle
                # sessioni/archi/memorie. Un membro fuori contratto lascia una lapide
                # che dice cosa gli manca.
                yield from _iter_recupero_member(z, name, canonico, budget)
            elif top == "sessions" and ext == ".jsonl":
                yield from _iter_cc_member(z, name)
            elif top == "subagents" and ext == ".jsonl":
                # transcript di sub-agente: conversazione, legata alla madre dal
                # path (sid) nell'avvistamento, etichetta `subagent:…`. Prima del
                # 16/09/2026 cadeva nell'`else` come «ridondante» — non lo era.
                yield from _iter_subagent_member(z, name)
            elif top == "mcp-logs":
                yield from _iter_log_mcp(z, name, budget)
            elif top in _BUNDLE_CARTELLE_DOCUMENTI:
                # workfiles/ (artefatti delle cwd) e documents/ (i documenti che
                # l'`export` consegna, dal 25/09/2026): la STESSA trafila, cambia
                # solo l'etichetta e il `source` delle lapidi.
                fonte, etichetta = _BUNDLE_CARTELLE_DOCUMENTI[top]
                yield from _iter_documento_bundle(z, z.getinfo(name), etichetta(name),
                                                  budget, fonte=fonte)
            else:
                yield from _iter_file_di_radice(z, name, budget, ha_recupero)


# ── dispatch ─────────────────────────────────────────────────────────────────

SUPPORTED = (".jsonl", ".zip", ".md", ".txt", ".json", ".pdf")


def _index_zip(path: Path, db_path: Union[str, Path]) -> int:
    """Dispatch dei .zip dal CONTENUTO (il nome non dice niente): export
    claude.ai o export Telegram Desktop JSON. Tutto il resto è un errore
    parlante — un "ok, 0 record" qui è sempre una bugia."""
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
    if len(names) > MAX_ZIP_MEMBERS:
        # l'altra faccia della zip-bomb: non un file enorme, ma un milione di file
        # minuscoli. Costa poco contarli, e il conto è sul REALE (la namelist).
        raise ValueError(
            f"zip con troppi file: {len(names)} (tetto {MAX_ZIP_MEMBERS}).")
    # UN budget per tutto l'archivio: i tetti per-membro non bastano, mille membri
    # da 500 MB l'uno stanno tutti sotto MAX_MEMBER_BYTES e affondano lo stesso.
    budget = _Budget()
    telegram_jsons = [n for n in names if Path(n).name == "result.json"]
    telegram_htmls = [n for n in names
                      if re.fullmatch(r"messages\d*\.html", Path(n).name)]
    if "MANIFEST.json" in names and any(n.startswith("sessions/") for n in names):
        # bundle di recupero-sessioni-1777: PRIMA degli altri check — contiene .md
        # che il fallback docs mangerebbe, ignorando sessioni e log.
        n, kind = (write_rows(db_path, _iter_bundle_zip(path, budget)),
                   "bundle recupero-sessioni-1777")
    elif _e_export_claude(names):
        n, kind = write_rows(db_path, _iter_claude_zip(path, budget)), "export claude.ai"
    elif telegram_jsons:
        # JSON preferito quando c'è: più fedele (id numerici, entities, service)
        n, kind = (write_rows(db_path, _iter_telegram_zip(path, telegram_jsons, budget)),
                   "export Telegram")
    elif telegram_htmls:
        n, kind = (write_rows(db_path, _iter_telegram_html_zip(path, telegram_htmls, budget)),
                   "export Telegram HTML")
    else:
        # Fallback: non è un export, ma può essere uno zip di documenti .md/.txt
        # ("archive deve indicizzare zip md txt, quel che è"). Se c'è almeno un
        # documento lo si indicizza; altrimenti resta un errore parlante.
        docs = _doc_zip_members(names)
        if docs:
            n, kind = (write_rows(db_path, _iter_docs_zip(path, docs, budget)),
                       "zip di documenti (.md/.txt)")
        else:
            raise ValueError(
                "zip non riconosciuto: mi aspetto un export claude.ai "
                "(conversations.json / design_chats/ / projects/ / memories/ / "
                "users.json / login_history.json — anche uno solo dei 5 zip "
                "dell'export spezzato), un export "
                "Telegram Desktop JSON (result.json), oppure uno zip con almeno "
                "un documento .md/.txt.")
    if n == 0:
        if count_rows(db_path) == 0:
            Path(db_path).unlink(missing_ok=True)
        raise ValueError(f"{kind} riconosciuto ma nessun messaggio estraibile (0 record)")
    return n


def index_file(path: Union[str, Path], db_path: Union[str, Path], *, project: str = "") -> int:
    """Indicizza `path` nel DB, scegliendo l'estrattore dall'estensione/contenuto."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".zip":
        return _index_zip(path, db_path)
    if suffix == ".pdf":
        n = write_rows(db_path, _iter_pdf(path, project))
        if n == 0 and count_rows(db_path) == 0:
            # PDF senza layer di testo: quasi sempre uno screenshot/scan. pypdf
            # non estrae nulla → servirebbe OCR (fuori scope). Messaggio chiaro
            # invece di un DB vuoto silenzioso.
            Path(db_path).unlink(missing_ok=True)
            raise ValueError(
                "PDF senza testo estraibile (immagine/screenshot?). Per leggerlo serve "
                "OCR: sull'host usa `vps1777 archive-ingest <file>` — NotebookLM lo legge "
                "(anche le immagini) e ne indicizza il testo. Oppure carica il sorgente .md/.txt.")
        return n
    if suffix == ".json":
        # .json ambiguo: Telegram (oggetto con messages/chats) vs Claude Code
        # (in realtà JSONL → json.load fallisce → ripiego sul lettore a righe).
        _check_file_size(path, MAX_FILE_BYTES)  # json.load = tutto in RAM
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                data = json.load(fh)
        except (json.JSONDecodeError, UnicodeDecodeError, OSError):
            data = None
        if isinstance(data, dict) and ("messages" in data or "chats" in data):
            return write_rows(db_path, _iter_telegram(data))
    if suffix in (".jsonl", ".json"):
        with open(path, encoding="utf-8", errors="replace") as fh:
            return write_rows(db_path, _iter_claude_code(fh, project))
    if suffix in (".md", ".txt"):
        return write_rows(db_path, _iter_text(path, project))
    raise ValueError(f"formato non supportato: {suffix} (supportati: {', '.join(SUPPORTED)}, oppure carica un .db)")


def index_jsonl(source: Union[str, Path, IO[str]], db_path: Union[str, Path],
                *, project: str = "") -> int:
    """Compat/streaming: indicizza una sessione Claude Code da path o file-like."""
    if hasattr(source, "read"):
        # `hasattr(…, "read")` non restringe il tipo per il verificatore: qui è un file aperto
        return write_rows(db_path, _iter_claude_code(source, project))  # type: ignore[arg-type]
    with open(source, encoding="utf-8", errors="replace") as fh:
        return write_rows(db_path, _iter_claude_code(fh, project))


def _argomenti(argv: list[str] | None) -> argparse.Namespace:
    """Gli argomenti della riga di comando."""
    ap = argparse.ArgumentParser(
        prog="archive_indexer",
        description="Indicizza sessioni/export in un DB FTS5 per archive-mcp.",
    )
    ap.add_argument("input", help="file di input (.jsonl / .zip / .md / .txt), "
                                  "oppure il .db da ri-taggare con --retag")
    ap.add_argument("db", nargs="?", help="file .db SQLite di output (creato/aggiornato)")
    ap.add_argument("--project", default="", help="etichetta progetto (default: dedotta dalla fonte)")
    ap.add_argument("--classify", action="store_true",
                    help="NON indicizza: stampa il verdetto (keep:<sender>/skip:<reason>) "
                         "per ogni riga di un .jsonl Claude Code. È l'interfaccia del "
                         "contratto dei bucket: la corsia app la confronta col suo preflight.")
    ap.add_argument("--retag", action="store_true",
                    help="NON indicizza: ri-classifica `voice` su TUTTE le righe del DB "
                         "passato come `input` e stampa il delta. A SECCO se non c'è "
                         "--scrivi: il delta è reale (calcolato) ma niente viene salvato.")
    ap.add_argument("--migra", action="store_true",
                    help="NON indicizza: applica al DB passato come `input` le migrazioni "
                         "delle colonne derivate (oggi: output degli strumenti → "
                         "speaker='tool', turni del programma → speaker='system') e "
                         "stampa il delta. A SECCO se non c'è --scrivi.")
    ap.add_argument("--migra-telegram", action="store_true",
                    help="NON indicizza: dà lo speaker ai messaggi di un DB Telegram già "
                         "caricato (il proprietario, da ARCHIVE_TELEGRAM_PROPRIETARIO → "
                         "'human', gli altri → 'other'). Solo su DB che sono export "
                         "Telegram. A SECCO se non c'è --scrivi.")
    ap.add_argument("--scrivi", action="store_true",
                    help="con --retag, --migra o --migra-telegram: applica davvero. "
                         "Senza, è solo un referto.")
    args = ap.parse_args(argv)
    return args


def _main_migra_telegram(args: argparse.Namespace) -> int:
    """`--migra-telegram`: lo speaker ai messaggi di un DB Telegram già caricato."""
    try:
        esito = migra_telegram(args.input, scrivi=args.scrivi)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(esito, ensure_ascii=False, sort_keys=True))
    if not args.scrivi:
        print("[a secco] nessuna riga scritta — aggiungi --scrivi per applicare",
              file=sys.stderr)
    return 0


def _main_migra(args: argparse.Namespace) -> int:
    """`--migra`: le migrazioni delle colonne derivate."""
    try:
        esito = migra_derivate(args.input, scrivi=args.scrivi)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(esito, ensure_ascii=False, sort_keys=True))
    if not args.scrivi:
        print("[a secco] nessuna riga scritta — aggiungi --scrivi per applicare",
              file=sys.stderr)
    return 0


def _main_retag(args: argparse.Namespace) -> int:
    """`--retag`: ri-classifica `voice` su tutte le righe."""
    # 🛡️ `--scrivi` è richiesto ESPLICITAMENTE e non è il default: questo comando
    # riscrive la classificazione di ogni riga del DB, e un default che scrive
    # trasforma una svista di battitura in una perdita di giudizi.
    conn = sqlite3.connect(args.input)
    try:
        esito = retag_voice(conn, scrivi=args.scrivi)
        if args.scrivi:
            conn.commit()
    finally:
        conn.close()
    print(json.dumps(esito, ensure_ascii=False, sort_keys=True))
    if not args.scrivi:
        print("[a secco] nessuna riga scritta — aggiungi --scrivi per applicare",
              file=sys.stderr)
    return 0


def _main_classify(args: argparse.Namespace) -> int:
    """`--classify`: il verdetto per ogni riga di un jsonl di Claude Code."""
    with open(args.input, encoding="utf-8") as fh:
        for verdict in classify_cc(fh):
            print(verdict)
    return 0


def _main_indicizza(args: argparse.Namespace) -> int:
    """Il modo normale: indicizza `input` in `db` e racconta che cosa ha scritto."""
    if not args.db:
        print("manca il file .db di output (o usa --classify)", file=sys.stderr)
        return 1
    # 🔴 issue #55 — QUESTA RIGA HA FATTO APRIRE UNA CACCIA A DATI PERDUTI CHE NON
    #   ESISTEVANO, ed è durata dal 15/07 al 16/08. Stampava DUE numeri:
    #       «indicizzati 50700 record → totale nel DB: 45612»
    #   e chi legge conclude «ne mancano 5.088». Il delta però NON è perdita: è
    #   DEDUPLICAZIONE per uid deterministico, e per di più voluta — le 5.089
    #   occorrenze del titolo di una sessione hanno lo stesso `_uid("cc-title",
    #   sessionId)` e collassano in una lapide sola (misurato il 09/08 su un jsonl
    #   vero di 108.570 righe: il delta era ESATTAMENTE `keep:title`).
    # ⭐ Il difetto non era nel codice che scrive: era nel codice che RACCONTA.
    #   Due numeri accanto invitano a sottrarli, e la sottrazione di due grandezze
    #   che non sono «prima» e «dopo» produce un terzo numero che sembra un ammanco.
    # ⚠️ E il totale NON si può usare come «dopo»: `count_rows` conta il DB INTERO.
    #   Su un DB già popolato `n - count_rows` è privo di senso — poteva persino
    #   uscire negativo. Per questo il «dopo» si misura prima e dopo l'ingest.
    prima = count_rows(args.db)
    prima_skip = count_skipped(args.db)
    try:
        n = index_file(args.input, args.db, project=args.project)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    dopo, dopo_skip = count_rows(args.db), count_skipped(args.db)
    scritti, lapidi = dopo - prima, dopo_skip - prima_skip
    print(f"letti {n} record → scritti {scritti} · deduplicati {n - scritti}"
          f"  (totale nel DB: {dopo})")
    # 🛡️ E le lapidi si dicono DEDUPLICATE, che è l'altra metà della issue #55: il
    #   loro uid è `_uid(source, reason, detail[:200], ts)`, quindi due scarti che
    #   condividono i primi 200 caratteri e il timestamp ne lasciano UNA sola —
    #   misurato: 26.000 lapidi per 21.581 `detail` distinti. Non è perdita di dati
    #   (quei record non erano destinati a `messages`), è perdita di CONTABILITÀ,
    #   ed era silenziosa: il libro-mastro degli scarti sotto-contava senza dirlo,
    #   che è esattamente il difetto per cui la tabella `skipped` era stata creata.
    #   ⇒ finché l'uid non ha un discriminante di posizione, il numero lo DICHIARA.
    if lapidi:
        print(f"scartati {lapidi} record (lapidi in `skipped`, DEDUPLICATE per "
              f"source+reason+detail[:200]+ts: gli scarti veri possono essere di più)")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _argomenti(argv)
    if not Path(args.input).is_file():
        print(f"input non trovato: {args.input}", file=sys.stderr)
        return 1
    if args.migra_telegram:
        return _main_migra_telegram(args)
    if args.migra:
        return _main_migra(args)
    if args.retag:
        return _main_retag(args)
    if args.classify:
        return _main_classify(args)
    return _main_indicizza(args)


if __name__ == "__main__":
    raise SystemExit(main())
