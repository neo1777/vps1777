#!/usr/bin/env python3
"""Costruttore dell'indice vettoriale della ricerca ibrida: `<db>.vec.db`.

PERCHÉ ESISTE (issue #281, «livello 2, parte b»)
────────────────────────────────────────────────
Il server (`app/semantica.py`, `app/db.py`) LEGGE l'indice; fino a qui nessun
codice del repo lo SCRIVEVA. Viveva fuori, come prototipo del POC, con quattro
difetti che questo file esiste per chiudere:

1. **DB sorgente scritto nel codice.** Qui è un argomento, e il DB si apre in
   SOLA LETTURA (`mode=ro`): il costruttore non può toccare l'archivio.
2. **Perimetro per sola finestra di ts, e le righe senza ts non entravano MAI**
   — in silenzio. Qui il perimetro è dichiarato e parametrico (finestra di ts,
   etichette `project` anche per prefisso come `recupero:*`, oppure tutto), e se
   la finestra lascia fuori righe senza ts il costruttore si FERMA e chiede di
   scegliere (`--senza-ts includi|escludi`), dicendo quante sono.
3. **Nessuno script scriveva `indice_meta`** (fu aggiunta a mano). Qui la scrive
   il costruttore a ogni passaggio: perimetro, modello e sua impronta, conteggi,
   data, versione del costruttore, esito dell'ultimo passaggio.
4. **L'indice è legato al rowid**, e l'indexer fa `INSERT OR REPLACE` sull'uuid:
   un re-ingest dà rowid NUOVI alle righe rimpiazzate. Il vecchio vettore resta
   appeso a un rowid che non esiste più (il server lo scarta: risultato che
   sparisce in silenzio) o — peggio — a un rowid RIUSATO da un altro messaggio
   (il server serve il messaggio sbagliato per il senso di un altro). Qui ogni
   messaggio indicizzato ha una riga nel registro `indice_righe` (rowid, uuid,
   impronta del testo, intervallo dei suoi vettori): l'incrementale confronta il
   registro col DB e rimuove/ricalcola ciò che non combacia più, e lo DICE coi
   numeri.

IL CONTRATTO COL SERVER (il punto critico)
──────────────────────────────────────────
Un indice costruito con un metro diverso da quello della query produce vicini
insensati SENZA errori. Per questo tutto ciò che definisce il metro si importa
da `app/semantica.py`, non si ricopia: il modello si apre con
`semantica.apri_modello` e si interroga con `semantica.codifica` — le STESSE
funzioni di `embed_query` —, il prefisso è `semantica.PREFISSO_PASSAGGIO`
(gemello di `PREFISSO_QUERY`), la tabella è `semantica.TABELLA`, la dimensione
`semantica.DIM`. Lo schema scritto è quello che il server legge:
`vec0(embedding float[384], +msg_rowid integer)` e `indice_meta(chiave, valore)`.
Il registro `indice_righe` è una tabella IN PIÙ: il server non la legge, e un
indice che la porta resta identico per lui.

DOVE GIRA
─────────
La prima costruzione sul PC, non sulla VPS: indicizzare il corpus costa decine
di ore di CPU. Gira nell'ambiente DEL LOCK di archive-mcp — stesse versioni di
onnxruntime, tokenizers e sqlite-vec che il server usa per leggere — e per
questo sta in questo servizio e non in `tools/` alla radice (stdlib-only).
Dalla 0.57.0 il Dockerfile lo copia anche nell'immagine di archive-mcp
(`/app/tools/costruisci_indice.py`): lì lo fa girare il job notturno sulla VPS
(servizio compose `indice-notturno`): gli aggiornamenti e, a tratti, i DB messi in coda.

    cd services/archive-mcp
    uv sync --frozen
    uv run python tools/costruisci_indice.py --db /percorso/archivio.db \\
        --modello /percorso/e5-small --dal 2026-05 --al 2026-07 --senza-ts escludi

ESITO  0 = indice scritto (o, con --controlla, in pari col DB)
       1 = solo con --controlla: l'indice NON è in pari (i numeri dicono perché)
       2 = rifiutato o non misurabile (il messaggio dice cosa manca e come rimediare)
       4 = ciò che c'è non si può riprendere (un altro metro, senza registro, rovinato): serve
           --ricostruisci
       3 = solo con --secondi: il tempo è finito prima del lavoro. L'indice servito è quello di
           prima, il lavoro fatto è nel `.parziale`: lo stesso comando, senza --ricostruisci,
           riprende da lì
     130 = interrotto: il lavoro fatto resta nel `.parziale`, si riprende rilanciando
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import os
import random
import sqlite3
import struct
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Protocol

_SERVIZIO = Path(__file__).resolve().parents[1]
if str(_SERVIZIO) not in sys.path:
    sys.path.insert(0, str(_SERVIZIO))

from app import semantica  # noqa: E402 — dopo il sys.path, di proposito

VERSIONE = "1.1"

# Il chunking del POC, misurato: 1400 caratteri ≈ 400-460 token e5 (dentro i
# 512), overlap 200, al più 12 pezzi per messaggio. È ciò che ha raddoppiato il
# recall sui messaggi lunghi: il succo oltre gli 800 caratteri torna raggiungibile.
# P4 (05/10/2026): le regole del testo e dei pezzi stanno in `app/semantica.py`, perché il
# server deve poter ricostruire il pezzo che ha colpito: una copia sola, non due che
# possono divergere. Qui si reimportano coi nomi di sempre.
CHUNK_CAR = semantica.CHUNK_CAR
CHUNK_OVERLAP = semantica.CHUNK_OVERLAP
CHUNK_MAX = semantica.CHUNK_MAX
TESTO_MIN = semantica.TESTO_MIN
CHUNK_DICHIARATO = f"{CHUNK_CAR}/overlap {CHUNK_OVERLAP}/cap {CHUNK_MAX}"

LOTTO = 96                   # pezzi per chiamata al modello (e per transazione)
_PAGINA_SQL = 500            # rowid per `IN (...)`: sotto il limite di SQLite
# Di un testo si indicizzano solo i primi pezzi (`semantica.CHUNK_MAX`). Quelli di un testo più lungo di così li prepara
# l'analisi, che legge un messaggio alla volta e prima del modello: riletto dopo, intero e insieme ai vicini di pagina, un
# solo messaggio da 115 milioni di caratteri faceva uccidere il lavoro dal tetto di memoria, ogni notte allo stesso punto.
TESTO_GRANDE = 100_000

_SCHEMA_REGISTRO = """
CREATE TABLE IF NOT EXISTS indice_righe(
    msg_rowid   INTEGER PRIMARY KEY,   -- il rowid di `messages` quando è stato indicizzato
    uuid        TEXT NOT NULL,         -- chi era, in quel momento, a quel rowid
    impronta    TEXT NOT NULL,         -- sha256 (32 hex) del testo indicizzato
    primo_chunk INTEGER NOT NULL,      -- rowid del primo vettore nella tabella vec0
    n_chunk     INTEGER NOT NULL       -- vettori contigui da primo_chunk
);
CREATE TABLE IF NOT EXISTS indice_meta(chiave TEXT PRIMARY KEY, valore TEXT);
"""


class ErroreCostruttore(RuntimeError):
    """Rifiuto parlante: cosa non va, e come si rimedia. Esce con 2."""


class NonRiprendibile(ErroreCostruttore):
    """Ciò che c'è già (l'indice, il `.parziale`) non si può continuare: serve --ricostruisci. Ha un
    esito suo (4) perché chi ricomincia da solo butta del lavoro, e deve farlo solo in questo caso."""


class Embedder(Protocol):
    """Ciò che serve al costruttore da un modello. Il vero è `EmbedderOnnx`; i
    test ne iniettano uno finto e deterministico, così CI non scarica 449 MB."""

    nome: str                # il modello dichiarato in `indice_meta.modello`
    impronta: str            # cambia se cambia il file del modello

    def __call__(self, testi: list[str]) -> list[bytes]: ...


# ── il testo di un messaggio (in app/semantica.py dal 05/10, P4) ────────────
spoglia = semantica.spoglia
testo_indicizzabile = semantica.testo_indicizzabile
pezzi = semantica.pezzi
impronta_testo = semantica.impronta_testo


# ── il perimetro ─────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Perimetro:
    """Quali righe di `messages` entrano nell'indice. Si dichiara SEMPRE: un
    indice parziale che non dice il proprio perimetro produce zeri che sembrano
    assenze (e il server restituisce `perimetro` a ogni ricerca apposta)."""

    tutto: bool = False
    dal: str = ""                       # ts >= dal
    al: str = ""                        # ts <  al
    progetti: tuple[str, ...] = ()      # esatti, o prefissi se finiscono in `*`
    senza_ts: str = ""                  # "", "includi", "escludi" — solo con una finestra

    @property
    def ha_finestra(self) -> bool:
        return bool(self.dal or self.al)

    def valida(self) -> None:
        if not (self.tutto or self.ha_finestra or self.progetti):
            raise ErroreCostruttore(
                "Perimetro non dichiarato. Scegli cosa indicizzare:\n"
                "  --tutto                         tutto il DB\n"
                "  --dal 2026-05 --al 2026-07      una finestra di ts (al escluso)\n"
                "  --project recupero:*            etichette project (ripetibile; `*` = prefisso)\n"
                "Un indice senza perimetro dichiarato è il difetto che questo strumento chiude.")
        if self.tutto and (self.ha_finestra or self.progetti):
            raise ErroreCostruttore(
                "--tutto non si combina con --dal/--al/--project: o tutto, o un filtro.")
        if self.dal and self.al and self.dal >= self.al:
            raise ErroreCostruttore(
                f"Finestra vuota: --dal {self.dal!r} non è prima di --al {self.al!r} "
                "(il confronto è sulla stringa ISO, e `al` è escluso).")
        if self.senza_ts not in ("", "includi", "escludi"):
            raise ErroreCostruttore(f"--senza-ts vuole includi|escludi, non {self.senza_ts!r}")
        if self.senza_ts and not self.ha_finestra:
            raise ErroreCostruttore(
                "--senza-ts ha senso solo con --dal/--al: senza una finestra di ts "
                "le righe senza ts entrano già (nessun filtro le esclude).")
        for p in self.progetti:
            if not p or p == "*":
                raise ErroreCostruttore(
                    f"--project {p!r} non seleziona un'etichetta: per tutto usa --tutto.")

    def _filtro_progetti(self) -> tuple[str, list[str]]:
        if not self.progetti:
            return "", []
        pezzi_sql, par = [], []
        for p in self.progetti:
            if p.endswith("*"):
                base = p[:-1].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                pezzi_sql.append("project LIKE ? ESCAPE '\\'")
                par.append(base + "%")
            else:
                pezzi_sql.append("project = ?")
                par.append(p)
        return "(" + " OR ".join(pezzi_sql) + ")", par

    def _filtro_finestra(self) -> tuple[str, list[str]]:
        cond, par = [], []
        if self.dal:
            cond.append("ts >= ?")
            par.append(self.dal)
        if self.al:
            cond.append("ts < ?")
            par.append(self.al)
        return " AND ".join(cond), par

    def where(self, *, senza_ts: str | None = None) -> tuple[str, list[str]]:
        """La clausola WHERE (senza la parola) e i suoi parametri."""
        scelta = self.senza_ts if senza_ts is None else senza_ts
        clausole, par = [], []
        fp, pp = self._filtro_progetti()
        if fp:
            clausole.append(fp)
            par += pp
        if self.ha_finestra:
            ff, pf = self._filtro_finestra()
            if scelta == "includi":
                clausole.append(f"(({ff}) OR ts IS NULL OR ts = '')")
            else:
                clausole.append(f"({ff})")
            par += pf
        return (" AND ".join(clausole) or "1"), par

    def where_senza_ts(self) -> tuple[str, list[str]]:
        """Le righe che la finestra lascerebbe fuori perché non hanno ts."""
        fp, pp = self._filtro_progetti()
        cond = "(ts IS NULL OR ts = '')"
        return ((f"{fp} AND " if fp else "") + cond), pp

    def descrizione(self, n_senza_ts: int) -> str:
        """La stringa che il server restituisce in `indici[].perimetro`."""
        if self.tutto:
            return "tutto il DB"
        parti = []
        if self.progetti:
            parti.append("project: " + " | ".join(self.progetti))
        if self.ha_finestra:
            ff, pf = self._filtro_finestra()
            for v in pf:
                ff = ff.replace("?", v, 1)
            parti.append(ff)
            if n_senza_ts:
                stato = "incluse" if self.senza_ts == "includi" else "escluse"
                parti.append(f"righe senza ts: {stato} ({n_senza_ts})")
        return " · ".join(parti)

    def come_json(self) -> str:
        return json.dumps({"tutto": self.tutto, "dal": self.dal, "al": self.al,
                           "progetti": list(self.progetti), "senza_ts": self.senza_ts},
                          ensure_ascii=False, sort_keys=True)

    @classmethod
    def da_json(cls, testo: str) -> "Perimetro":
        d = json.loads(testo)
        return cls(tutto=bool(d.get("tutto")), dal=d.get("dal", ""), al=d.get("al", ""),
                   progetti=tuple(d.get("progetti", ())), senza_ts=d.get("senza_ts", ""))


@dataclass
class Bersaglio:
    """Ciò che il perimetro chiede OGGI al DB: rowid → (uuid, impronta del testo)."""

    righe: dict[int, tuple[str, str]]
    nel_perimetro: int
    corti: int
    senza_ts: int                       # righe senza ts nel resto del filtro (0 se non c'è finestra)
    db_righe: int
    db_max_rowid: int
    indicizzabili: int = 0              # quante erano `righe`, che si svuota prima di aprire il modello
    grandi: dict[int, tuple[str, str, list[str]]] = field(default_factory=dict)   # rowid → (uuid, impronta, pezzi)


def apri_sorgente(db: Path) -> sqlite3.Connection:
    """Il DB dell'archivio in SOLA LETTURA: il costruttore non può scriverci."""
    if not db.is_file():
        raise ErroreCostruttore(f"DB sorgente assente: {db}")
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        colonne = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
    except sqlite3.DatabaseError as exc:
        conn.close()
        raise ErroreCostruttore(f"{db} non è un DB SQLite leggibile: {exc}") from exc
    attese = {"uuid", "project", "ts", "content", "tools", "attachments"}
    if not attese <= colonne:
        conn.close()
        raise ErroreCostruttore(
            f"{db} non ha la tabella `messages` di un archivio (mancano: "
            f"{', '.join(sorted(attese - colonne)) or 'la tabella'}).")
    return conn


def analizza(src: sqlite3.Connection, perim: Perimetro) -> Bersaglio:
    """Legge il perimetro e ne calcola le impronte. Non tiene i testi in memoria
    (276k messaggi sarebbero centinaia di MB): li rilegge chi li indicizza."""
    perim.valida()
    n_senza_ts = 0
    if perim.ha_finestra:
        w, p = perim.where_senza_ts()
        n_senza_ts = src.execute(f"SELECT count(*) FROM messages WHERE {w}", p).fetchone()[0]
        if n_senza_ts and not perim.senza_ts:
            raise ErroreCostruttore(
                f"La finestra di ts lascerebbe fuori {n_senza_ts} righe SENZA ts "
                "(nel resto del filtro): col prototipo non entravano mai, e nessuno lo diceva.\n"
                "Decidi tu, e la scelta finisce nel perimetro dichiarato:\n"
                "  --senza-ts includi    entrano anche loro\n"
                "  --senza-ts escludi    restano fuori, contate in `indice_meta.perimetro`")
    w, p = perim.where()
    righe: dict[int, tuple[str, str]] = {}
    grandi: dict[int, tuple[str, str, list[str]]] = {}
    nel = corti = 0
    for rid, uuid, c, a, t in src.execute(
            f"SELECT rowid, uuid, content, attachments, tools FROM messages WHERE {w}", p):
        nel += 1
        testo = testo_indicizzabile(c, a, t)
        if len(testo) < TESTO_MIN:
            corti += 1
            continue
        righe[rid] = (uuid, impronta_testo(testo))
        if len(testo) > TESTO_GRANDE:
            grandi[rid] = (*righe[rid], pezzi(testo))
    db_righe, db_max = src.execute("SELECT count(*), coalesce(max(rowid), 0) FROM messages").fetchone()
    return Bersaglio(righe, nel, corti, n_senza_ts, db_righe, db_max, len(righe), grandi)


def testi_per_rowid(src: sqlite3.Connection, rowids: list[int]) -> Iterator[tuple[int, str, str]]:
    """(rowid, uuid, testo) per i rowid dati, a pagine, nell'ordine dato."""
    for i in range(0, len(rowids), _PAGINA_SQL):
        pagina = rowids[i:i + _PAGINA_SQL]
        seg = ",".join("?" * len(pagina))
        per = {r[0]: r for r in src.execute(
            f"SELECT rowid, uuid, content, attachments, tools FROM messages "
            f"WHERE rowid IN ({seg})", pagina)}
        for rid in pagina:
            r = per.get(rid)
            if r is not None:
                yield rid, r[1], testo_indicizzabile(r[2], r[3], r[4])


def pezzi_per_rowid(src: sqlite3.Connection, rowids: list[int], grandi: dict[int, tuple[str, str, list[str]]],
                    ) -> Iterator[tuple[int, str, str, list[str]]]:
    """(rowid, uuid, impronta, pezzi), nell'ordine dato. Un testo grande non si rilegge: i suoi pezzi li ha l'analisi."""
    for grande, gruppo in itertools.groupby(rowids, key=grandi.__contains__):
        if grande:
            yield from ((rid, *grandi[rid]) for rid in gruppo)
        else:
            for rid, uuid, testo in testi_per_rowid(src, list(gruppo)):
                yield rid, uuid, impronta_testo(testo), pezzi(testo)


# ── l'indice ─────────────────────────────────────────────────────────────────

def _carica_vec(conn: sqlite3.Connection) -> None:
    try:
        import sqlite_vec
    except ImportError as exc:
        raise ErroreCostruttore(
            f"sqlite-vec non installato ({exc}). Il costruttore gira nell'ambiente del "
            "lock di archive-mcp: `cd services/archive-mcp && uv sync --frozen && "
            "uv run python tools/costruisci_indice.py …`") from exc
    conn.enable_load_extension(True)
    try:
        sqlite_vec.load(conn)
    finally:
        conn.enable_load_extension(False)


def leggi_meta(conn: sqlite3.Connection) -> dict[str, str]:
    """Ciò che l'indice dichiara di sé. Vuoto solo se la tabella non c'è: un errore di lettura passeggero preso per
    «non dichiara niente» faceva sembrare estraneo un lavoro buono, e il lavoro si buttava (27/12/2026)."""
    try:
        return {k: v for k, v in conn.execute("SELECT chiave, valore FROM indice_meta")}
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return {}
        raise ErroreCostruttore(f"ciò che l'indice dichiara di sé non si legge adesso ({exc}): si riprova.") from exc


def ha_registro(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND "
                        "name='indice_righe'").fetchone() is not None


def _parametri_metro(embedder_nome: str, embedder_impronta: str) -> dict[str, str]:
    """Ciò che, se cambia, rende i vettori vecchi e nuovi INCONFRONTABILI."""
    return {"modello": embedder_nome, "modello_impronta": embedder_impronta,
            "dim": str(semantica.DIM), "tabella": semantica.TABELLA,
            "chunk": CHUNK_DICHIARATO, "prefisso": semantica.PREFISSO_PASSAGGIO}


def _controlla_metro(meta: dict[str, str], atteso: dict[str, str], dove: Path) -> None:
    # L'impronta si confronta come fa la ricerca (`semantica.equivalenti`): due export dello stesso
    # modello sono lo stesso spazio. Le altre voci (taglio, prefisso, dimensione) devono tornare e basta.
    def torna(k: str, v: str) -> bool:
        suo = meta.get(k)
        return suo == v or (k == "modello_impronta" and suo is not None and semantica.equivalenti(suo, v))

    diversi = [f"{k}: indice {meta.get(k, '(assente)')!r} ≠ ora {v!r}"
               for k, v in atteso.items() if not torna(k, v)]
    if diversi:
        raise NonRiprendibile(
            f"{dove.name} è stato costruito con un metro diverso:\n  "
            + "\n  ".join(diversi)
            + "\nMescolare vettori di due metri dà vicini insensati senza errori. "
            "Serve una ricostruzione completa: --ricostruisci.")


def _crea_indice(conn: sqlite3.Connection, metro: dict[str, str], perim: Perimetro) -> None:
    conn.execute(f"CREATE VIRTUAL TABLE IF NOT EXISTS {semantica.TABELLA} USING "
                 f"vec0(embedding float[{semantica.DIM}], +msg_rowid integer)")
    conn.executescript(_SCHEMA_REGISTRO)
    conn.executemany("INSERT OR REPLACE INTO indice_meta(chiave, valore) VALUES (?, ?)",
                     [*metro.items(), ("stato", "in costruzione"),
                      # già qui: una costruzione interrotta si riprende senza ridirlo
                      ("perimetro_json", perim.come_json()),
                      ("costruttore", f"costruisci_indice {VERSIONE}")])
    conn.commit()


@dataclass
class Differenza:
    """Registro dell'indice contro il DB di oggi, per categoria (rowid)."""

    invariati: list[int] = field(default_factory=list)
    nuovi: list[int] = field(default_factory=list)
    cambiati: list[int] = field(default_factory=list)      # stesso uuid, testo diverso
    riassegnati: list[int] = field(default_factory=list)   # stesso rowid, uuid diverso
    orfani: list[int] = field(default_factory=list)        # rowid sparito dal DB
    usciti: list[int] = field(default_factory=list)        # stesso uuid, fuori perimetro o ora corto

    @property
    def da_togliere(self) -> list[int]:
        return self.cambiati + self.riassegnati + self.orfani + self.usciti

    def da_indicizzare(self, bersaglio: Bersaglio) -> list[int]:
        return sorted(self.nuovi + self.cambiati
                      + [r for r in self.riassegnati if r in bersaglio.righe])

    def numeri(self) -> dict[str, int]:
        return {k: len(getattr(self, k)) for k in
                ("invariati", "nuovi", "cambiati", "riassegnati", "orfani", "usciti")}


def differenza(registro: dict[int, tuple[str, str]], bersaglio: Bersaglio,
               src: sqlite3.Connection) -> Differenza:
    d = Differenza()
    fuori = [r for r in registro if r not in bersaglio.righe]
    uuid_oggi: dict[int, str] = {}
    for i in range(0, len(fuori), _PAGINA_SQL):
        pagina = fuori[i:i + _PAGINA_SQL]
        seg = ",".join("?" * len(pagina))
        uuid_oggi.update(src.execute(
            f"SELECT rowid, uuid FROM messages WHERE rowid IN ({seg})", pagina).fetchall())
    for rid, (uuid, imp) in registro.items():
        if rid in bersaglio.righe:
            u2, imp2 = bersaglio.righe[rid]
            if u2 != uuid:
                d.riassegnati.append(rid)
            elif imp2 != imp:
                d.cambiati.append(rid)
            else:
                d.invariati.append(rid)
        elif rid not in uuid_oggi:
            d.orfani.append(rid)
        elif uuid_oggi[rid] != uuid:
            d.riassegnati.append(rid)
        else:
            d.usciti.append(rid)
    d.nuovi = sorted(r for r in bersaglio.righe if r not in registro)
    return d


@dataclass
class Esito:
    indice: str
    modo: str                       # ricostruzione | incrementale | ripresa | controllo
    perimetro: str
    nel_perimetro: int
    indicizzabili: int
    corti: int
    senza_ts: int
    registro_prima: int
    differenza: dict[str, int]
    vettori_tolti: int = 0
    vettori_aggiunti: int = 0       # calcolati e riusati insieme
    vettori_riusati: int = 0        # di cui copiati, perché lo stesso testo li aveva già
    messaggi: int = 0
    vettori: int = 0
    in_pari: bool = True
    verificabile: bool = True       # False: indice senza registro, il controllo è a metà
    completo: bool = True           # False: --secondi è finito prima, l'indice NON è pubblicato
    note: list[str] = field(default_factory=list)


def _registro(conn: sqlite3.Connection) -> dict[int, tuple[str, str]]:
    return {r: (u, i) for r, u, i in conn.execute(
        "SELECT msg_rowid, uuid, impronta FROM indice_righe")}


def _togli(conn: sqlite3.Connection, rowids: Iterable[int]) -> int:
    tolti = 0
    for rid in rowids:
        r = conn.execute("SELECT primo_chunk, n_chunk FROM indice_righe WHERE msg_rowid = ?",
                         (rid,)).fetchone()
        if r is None:
            continue
        primo, n = r
        conn.executemany(f"DELETE FROM {semantica.TABELLA} WHERE rowid = ?",
                         [(primo + k,) for k in range(n)])
        conn.execute("DELETE FROM indice_righe WHERE msg_rowid = ?", (rid,))
        tolti += n
    return tolti


def _norma(blob: bytes) -> float:
    return math.sqrt(sum(x * x for x in struct.unpack(f"{semantica.DIM}f", blob)))


def _controlla_vettori(blobs: list[bytes], n_testi: int) -> None:
    """I vettori di un lotto sono quelli giusti: uno per testo, della dimensione del modello
    atteso, e normalizzati. Altrimenti si ferma tutto, prima di scrivere una riga."""
    if len(blobs) != n_testi:
        raise ErroreCostruttore(
            f"il modello ha restituito {len(blobs)} vettori per {n_testi} testi")
    attesa = semantica.DIM * 4
    if any(len(b) != attesa for b in blobs):
        raise ErroreCostruttore(
            f"vettori di {len(blobs[0]) // 4} dimensioni, attese {semantica.DIM}: "
            f"non è il modello {semantica.MODELLO_ATTESO} (o l'export è sbagliato)")
    n = _norma(blobs[0])
    if abs(n - 1.0) > 1e-3:
        raise ErroreCostruttore(
            f"vettore di norma {n:.4f}, atteso 1: i vettori non escono normalizzati. "
            f"Non è il modello {semantica.MODELLO_ATTESO} che `vps1777 indice-modello` scarica "
            "(docs/RICERCA-IBRIDA.md), o il file è guasto: lo stesso modello serve le query.")


def _scaduta(fine: float | None) -> bool:
    return fine is not None and time.monotonic() >= fine


def _aggiungi(conn: sqlite3.Connection, src: sqlite3.Connection, rowids: list[int],
              grandi: dict[int, tuple[str, str, list[str]]], embed: Embedder, *, lotto: int, progresso: Callable[[int, int, int], None] | None,
              fine: float | None = None) -> tuple[int, bool]:
    """Indicizza i rowid dati, un lotto per transazione: il registro e i vettori
    di un messaggio entrano INSIEME, quindi un'interruzione lascia un indice
    coerente e il rilancio riprende da dove si era fermato.

    `fine` (time.monotonic) è la scadenza del tratto: si guarda DOPO ogni lotto, quindi un tratto
    ne fa sempre almeno uno e una catena di tratti finisce. Rende (vettori aggiunti, ha finito)."""
    prossimo = (conn.execute(f"SELECT coalesce(max(rowid), 0) FROM {semantica.TABELLA}")
                .fetchone()[0]) + 1
    avanza = progresso or (lambda *_: None)
    aggiunti = fatti = 0
    buf: list[tuple[int, str, str, list[str]]] = []
    n_buf = 0

    def svuota() -> None:
        nonlocal prossimo, aggiunti, buf, n_buf
        if not buf:
            return
        testi = [semantica.PREFISSO_PASSAGGIO + p for _, _, _, ps in buf for p in ps]
        blobs = embed(testi)
        _controlla_vettori(blobs, len(testi))
        i = 0
        righe_vec, righe_reg = [], []
        for rid, uuid, imp, ps in buf:
            righe_reg.append((rid, uuid, imp, prossimo, len(ps)))
            for _ in ps:
                righe_vec.append((prossimo, blobs[i], rid))
                prossimo += 1
                i += 1
        with conn:
            conn.executemany(f"INSERT INTO {semantica.TABELLA}(rowid, embedding, msg_rowid) "
                             "VALUES (?, ?, ?)", righe_vec)
            conn.executemany("INSERT INTO indice_righe(msg_rowid, uuid, impronta, "
                             "primo_chunk, n_chunk) VALUES (?, ?, ?, ?, ?)", righe_reg)
        aggiunti += len(righe_vec)
        buf, n_buf = [], 0

    for rid, uuid, imp, ps in pezzi_per_rowid(src, rowids, grandi):
        if not ps:
            continue
        buf.append((rid, uuid, imp, ps))
        n_buf += len(ps)
        fatti += 1
        if n_buf >= lotto:
            svuota()
            avanza(fatti, len(rowids), aggiunti)
            if _scaduta(fine) and fatti < len(rowids):
                return aggiunti, False
    svuota()
    avanza(fatti, len(rowids), aggiunti)
    return aggiunti, True


# ── riusare i vettori che ci sono già (27/12/2026) ───────────────────────────
# Un archivio nuovo è quasi sempre la fotografia dopo di uno che c'è già: misurato sulla VPS, il secondo export di
# claude.ai aveva il 7% di testi nuovi. Stesso testo e stesso metro danno lo stesso vettore, e il registro tiene
# l'impronta di ogni testo: si copia invece di ricalcolare. Vale anche dentro lo stesso archivio (un prompt incollato
# dieci volte si calcola una volta).

def _donatori(out: Path, metro: dict[str, str]) -> Iterator[tuple[Path, sqlite3.Connection]]:
    """Gli altri indici finiti della stessa cartella, dello STESSO metro, aperti in lettura, uno per volta. Uno che
    non si apre, a metà o di un altro metro si salta: riusare è un risparmio, non deve poter fermare niente."""
    for f in sorted(out.parent.glob("*.vec.db")):
        if f == out:
            continue
        try:
            conn = sqlite3.connect(f"file:{f}?mode=ro", uri=True)
        except sqlite3.Error:
            continue
        try:
            _carica_vec(conn)
            meta = leggi_meta(conn)
            if ha_registro(conn) and meta.get("stato") == "completo":
                _controlla_metro(meta, metro, f)
                yield f, conn
        except (ErroreCostruttore, sqlite3.Error):
            pass
        finally:
            conn.close()


def _vettori_di(donatore: sqlite3.Connection, primo: int, n: int) -> list[bytes] | None:
    """Gli `n` vettori da `primo`, o None se ne manca uno o non è un vettore di questo modello."""
    blobs = []
    for k in range(n):
        r = donatore.execute(f"SELECT embedding FROM {semantica.TABELLA} WHERE rowid = ?", (primo + k,)).fetchone()
        if r is None or len(r[0]) != semantica.DIM * 4:
            return None
        blobs.append(r[0])
    return blobs if n and abs(_norma(blobs[0]) - 1.0) <= 1e-3 else None


def _in_comune(donatore: sqlite3.Connection, mancano: dict[str, list[tuple[int, str]]]) -> Iterator[tuple[str, int, int]]:
    """(impronta, primo vettore, quanti) dei testi che servono e che il donatore ha. Uno alla volta: su un archivio
    grande sono centinaia di migliaia, e il modello è già in memoria."""
    for i, p, n in donatore.execute("SELECT impronta, primo_chunk, n_chunk FROM indice_righe"):
        if i in mancano:
            yield i, p, n


def _campione(trovati: Iterable[tuple[str, int, int]]) -> list[tuple[str, int, int]]:
    """`CAMPIONE` testi a caso fra tutti, con la stessa probabilità, senza tenerli in memoria."""
    presi: list[tuple[str, int, int]] = []
    for visti, t in enumerate(trovati):
        if visti < CAMPIONE:
            presi.append(t)
        elif (k := random.randrange(visti + 1)) < CAMPIONE:
            presi[k] = t
    return presi


CAMPIONE = 8                 # quanti testi di un donatore si ricalcolano prima di fidarsi
# Un testo ricalcolato da solo contro lo stesso nato in un lotto: 0,999999 il più basso su 183 testi di tre indici veri
# (27/12/2026). Due export equivalenti scendono a 0,9986 (`semantica.IMPRONTE_EQUIVALENTI`).
COSENO_MINIMO = 0.995


def _torna(donatore: sqlite3.Connection, campione: list[tuple[str, int, int]], src: sqlite3.Connection,
           mancano: dict[str, list[tuple[int, str]]], grandi: dict[int, tuple[str, str, list[str]]],
           embed: Embedder) -> bool:
    """I vettori del donatore sono proprio quelli dei suoi testi? Se ne ricalcolano alcuni a caso e si confrontano.
    La norma non basta: vale 1 anche per il vettore di un altro testo. Senza questo, un indice sbagliato passerebbe
    il suo errore a tutti quelli che copiano da lui, e rifarlo lo riprenderebbe indietro."""
    for impronta, primo, n in campione:
        blobs = _vettori_di(donatore, primo, n)
        ps = next((x for *_, x in pezzi_per_rowid(src, [mancano[impronta][0][0]], grandi)), [])
        if blobs is None or len(ps) != n:
            return False
        k = random.randrange(n)
        mio = struct.unpack(f"{semantica.DIM}f", embed([semantica.PREFISSO_PASSAGGIO + ps[k]])[0])
        suo = struct.unpack(f"{semantica.DIM}f", blobs[k])
        if sum(a * b for a, b in zip(mio, suo, strict=True)) < COSENO_MINIMO:
            return False
    return True


def _copia_da(conn: sqlite3.Connection, donatore: sqlite3.Connection, trovati: Iterable[tuple[str, int, int]],
              mancano: dict[str, list[tuple[int, str]]], fine: float | None) -> int:
    """Copia i vettori dei testi che il donatore ha già; li toglie da `mancano` (impronta → le righe che la
    aspettano). Come `_aggiungi`, registro e vettori di un messaggio entrano insieme."""
    prossimo = conn.execute(f"SELECT coalesce(max(rowid), 0) FROM {semantica.TABELLA}").fetchone()[0] + 1
    copiati = 0
    righe = iter(trovati)
    while pagina := list(itertools.islice(righe, _PAGINA_SQL)):
        with conn:
            for impronta, primo, n in pagina:
                if impronta not in mancano or (blobs := _vettori_di(donatore, primo, n)) is None:
                    continue
                for rid, uuid in mancano.pop(impronta):
                    conn.executemany(f"INSERT INTO {semantica.TABELLA}(rowid, embedding, msg_rowid) VALUES (?, ?, ?)",
                                     [(prossimo + k, b, rid) for k, b in enumerate(blobs)])
                    conn.execute("INSERT INTO indice_righe(msg_rowid, uuid, impronta, primo_chunk, n_chunk) "
                                 "VALUES (?, ?, ?, ?, ?)", (rid, uuid, impronta, prossimo, n))
                    prossimo += n
                    copiati += n
        if _scaduta(fine):
            break
    return copiati


def _riusa(conn: sqlite3.Connection, src: sqlite3.Connection, f: Path, donatore: sqlite3.Connection,
           mancano: dict[str, list[tuple[int, str]]], grandi: dict[int, tuple[str, str, list[str]]],
           embed: Embedder, fine: float | None, note: list[str]) -> int:
    """Ciò che si può prendere da un altro indice, dopo averlo provato."""
    campione = _campione(_in_comune(donatore, mancano))
    if not campione:
        return 0
    if not _torna(donatore, campione, src, mancano, grandi, embed):
        # quell'indice intanto serve le ricerche, e chi se n'è accorto è solo questo lavoro: si dice a chi lo lancia
        note.append(f"{f.name} ha vettori che non sono quelli dei suoi testi: non ne ho copiati, e le ricerche per "
                    "senso su quel DB non sono affidabili. Va rifatto, sulla VPS con vps1777 indice-notturno --accoda "
                    f"{f.name.removesuffix('.vec.db')} --senza-riuso (altrove: costruisci_indice.py --db … --modello … "
                    "--tutto --ricostruisci --senza-riuso)")
        return 0
    # PRIMA di copiare: un tratto fermato a metà ha già scritto i vettori, e alla ripresa quei testi non mancano più
    meta = leggi_meta(donatore)
    for chi in json.loads(meta.get("impronte") or "[]") or [meta["modello_impronta"]]:
        _segna_chi_scrive(conn, chi)
    copiati = _copia_da(conn, donatore, _in_comune(donatore, mancano), mancano, fine)
    print(f"  {copiati} vettori riusati da {f.name}", file=sys.stderr, flush=True)
    return copiati


def _da_se(conn: sqlite3.Connection, mancano: dict[str, list[tuple[int, str]]], fine: float | None) -> int:
    # in una lista: si legge e si scrive sullo stesso file
    return _copia_da(conn, conn, list(_in_comune(conn, mancano)), mancano, fine) if mancano else 0


def _riempi(conn: sqlite3.Connection, src: sqlite3.Connection, da_fare: list[int], bers: Bersaglio, embed: Embedder,
            out: Path, metro: dict[str, str], *, lotto: int, progresso: Callable[[int, int, int], None] | None,
            fine: float | None, note: list[str], riuso: bool = True) -> tuple[int, int, bool]:
    """Prima si copia, poi si calcola un rappresentante per ogni testo diverso, poi si copia da quello ai suoi gemelli.
    Il modello si apre solo se resta qualcosa da calcolare. Rende (aggiunti, di cui riusati, ha finito)."""
    mancano: dict[str, list[tuple[int, str]]] = {}
    for rid in da_fare:
        uuid, impronta = bers.righe[rid]
        mancano.setdefault(impronta, []).append((rid, uuid))
    # Da qui in poi servono solo i testi da fare: su un archivio da mezzo milione di messaggi l'elenco intero sono
    # centinaia di MB, e fra poco si apre il modello.
    bers.righe.clear()
    riusati = _da_se(conn, mancano, fine)
    for f, donatore in _donatori(out, metro) if riuso else ():
        if not mancano or _scaduta(fine):
            break
        riusati += _riusa(conn, src, f, donatore, mancano, bers.grandi, embed, fine, note)
    primi = sorted(righe[0][0] for righe in mancano.values())
    gemelli = {i: righe[1:] for i, righe in mancano.items() if len(righe) > 1}
    mancano.clear()          # da qui lavora il modello: su mezzo milione di messaggi sono altre decine di MB che non servono più
    calcolati, completo = _aggiungi(conn, src, primi, bers.grandi, embed, lotto=lotto, progresso=progresso, fine=fine)
    riusati += _da_se(conn, gemelli, None if completo else fine)
    return calcolati + riusati, riusati, completo


def _quadra(conn: sqlite3.Connection) -> tuple[int, int]:
    """(messaggi, vettori) — e il registro DEVE spiegare ogni vettore della tabella.
    Un vettore che il registro non conosce è un orfano che il server servirebbe."""
    messaggi, dichiarati = conn.execute(
        "SELECT count(*), coalesce(sum(n_chunk), 0) FROM indice_righe").fetchone()
    presenti = conn.execute(f"SELECT count(*) FROM {semantica.TABELLA}").fetchone()[0]
    if presenti != dichiarati:
        raise ErroreCostruttore(
            f"l'indice non quadra: {presenti} vettori nella tabella, {dichiarati} nel "
            "registro. Non lo pubblico: rilancia con --ricostruisci.")
    return messaggi, presenti


def controlla(db: Path, out: Path | None = None, perimetro: Perimetro | None = None) -> Esito:
    """Confronta un indice esistente col DB SENZA scrivere niente. Serve anche
    dopo un re-ingest, prima di caricare un indice sulla VPS: dice se è in pari."""
    out = out or semantica.percorso_indice(db)
    if not out.is_file():
        raise ErroreCostruttore(f"indice assente: {out}")
    src = apri_sorgente(db)
    conn = sqlite3.connect(f"file:{out}?mode=ro", uri=True)
    try:
        _carica_vec(conn)
        meta = leggi_meta(conn)
        if not ha_registro(conn):
            # Indice del POC: senza registro si può dire solo chi è SPARITO dal DB.
            vec_rowids = [r for (r,) in conn.execute(
                f"SELECT DISTINCT msg_rowid FROM {semantica.TABELLA}")]
            esistenti: set[int] = set()
            for i in range(0, len(vec_rowids), _PAGINA_SQL):
                pagina = vec_rowids[i:i + _PAGINA_SQL]
                seg = ",".join("?" * len(pagina))
                esistenti.update(r for (r,) in src.execute(
                    f"SELECT rowid FROM messages WHERE rowid IN ({seg})", pagina))
            orfani = len(vec_rowids) - len(esistenti)
            return Esito(indice=out.name, modo="controllo", perimetro=meta.get("perimetro", "?"),
                         nel_perimetro=0, indicizzabili=0, corti=0, senza_ts=0,
                         registro_prima=0, differenza={"orfani": orfani},
                         messaggi=len(vec_rowids), in_pari=False, verificabile=False,
                         note=["indice senza registro (costruito dal POC): riassegnazioni "
                               "di rowid e contenuti cambiati NON sono verificabili",
                               "per un indice verificabile: --ricostruisci"])
        perim = _perimetro_effettivo(perimetro, meta, out)
        bers = analizza(src, perim)
        d = differenza(_registro(conn), bers, src)
        messaggi, vettori = _quadra(conn)
        num = d.numeri()
        return Esito(indice=out.name, modo="controllo", perimetro=perim.descrizione(bers.senza_ts),
                     nel_perimetro=bers.nel_perimetro, indicizzabili=len(bers.righe),
                     corti=bers.corti, senza_ts=bers.senza_ts, registro_prima=messaggi,
                     differenza=num, messaggi=messaggi, vettori=vettori,
                     in_pari=not (d.da_togliere or d.nuovi))
    finally:
        conn.close()
        src.close()


def _perimetro_effettivo(perimetro: Perimetro | None, meta: dict[str, str], dove: Path) -> Perimetro:
    """Il perimetro passato, o quello che l'indice stesso dichiara."""
    if perimetro is not None:
        return perimetro
    if meta.get("perimetro_json"):
        return Perimetro.da_json(meta["perimetro_json"])
    if not meta:
        Perimetro().valida()                # indice nuovo: l'elenco delle scelte
    raise ErroreCostruttore(
        f"{dove.name} non dichiara un perimetro leggibile (`perimetro_json`): "
        "passalo tu (--tutto | --dal/--al | --project).")


def _indice_di_destinazione(db: Path, out: Path | None) -> Path:
    """Dove va l'indice: accanto al suo DB, col nome che il server si aspetta."""
    out = Path(out) if out else semantica.percorso_indice(db)
    if out.resolve() == db.resolve():
        raise ErroreCostruttore("l'indice non può essere il DB stesso")
    if not out.name.endswith(".vec.db"):
        raise ErroreCostruttore(
            f"{out.name}: l'indice deve chiamarsi `<nome-db>.vec.db`. È così che il server "
            "lo trova accanto al suo DB, e che lo scan non lo scambia per un archivio.")
    return out


def _butta(parz: Path) -> None:
    """Il `.parziale` e il suo journal: lasciato lì, sarebbe il journal di un altro file."""
    parz.unlink(missing_ok=True)
    parz.with_name(parz.name + "-journal").unlink(missing_ok=True)


def _rianima(parz: Path) -> None:
    """Un costruttore ucciso a metà di una transazione (tetto di memoria, tempo della unit) lascia un
    journal accanto al `.parziale`. SQLite lo annulla da sé, ma solo a chi apre in SCRITTURA: la
    lettura in `mode=ro` che viene dopo falliva, e falliva ogni notte. Riprodotto il 22/12/2026."""
    c = sqlite3.connect(parz)
    try:
        c.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except sqlite3.OperationalError as exc:
        # occupato da un altro, disco pieno, errore di lettura: il lavoro è buono, è il momento che
        # è sbagliato. Dire «non si riprende» qui farebbe buttare notti di calcolo.
        raise ErroreCostruttore(f"{parz.name} non si può aprire adesso ({exc}): si riprova.") from exc
    except sqlite3.DatabaseError as exc:
        raise NonRiprendibile(f"{parz.name} non si legge ({exc}): usa --ricostruisci.") from exc
    finally:
        c.close()


def _modo_e_base(out: Path, parz: Path, ricostruisci: bool) -> tuple[str, Path | None]:
    """Ripresa di un lavoro interrotto, incrementale sull'indice che c'è, o ricostruzione da zero."""
    if ricostruisci:
        _butta(parz)
    if parz.exists():
        _rianima(parz)
        modo, base = "ripresa", parz
    elif out.exists() and not ricostruisci:
        modo, base = "incrementale", out
    else:
        modo, base = "ricostruzione", None
    return modo, base


def _nato_da(out: Path, parz: Path, richiesta: str) -> bool:
    """Ciò da cui si ripartirebbe è già il lavoro di questa richiesta? Lo dice il file stesso, non chi lancia: un tratto
    ucciso in un momento qualunque o l'ha scritto, e si riprende, o non l'ha scritto, e si ricomincia da zero."""
    if parz.exists():
        _rianima(parz)
    base = parz if parz.exists() else out
    if not base.exists():
        return False
    conn = sqlite3.connect(f"file:{base}?mode=ro", uri=True)
    try:
        return leggi_meta(conn).get("richiesta") == richiesta
    except sqlite3.DatabaseError:           # non è un indice: si rifà
        return False
    finally:
        conn.close()


def _segna_richiesta(conn: sqlite3.Connection, richiesta: str) -> None:
    with conn:
        conn.execute("INSERT OR REPLACE INTO indice_meta(chiave, valore) VALUES ('richiesta', ?)", (richiesta,))


def _meta_di_partenza(modo: str, base: Path | None, out: Path, parz: Path,
                      perimetro: Perimetro | None, metro: dict[str, str]) -> dict[str, str]:
    """Ciò che l'indice di partenza dichiara di sé, dopo aver controllato che ci si possa lavorare sopra."""
    meta: dict[str, str] = {}
    if base is not None:
        vecchio = sqlite3.connect(f"file:{base}?mode=ro", uri=True)
        try:
            meta = leggi_meta(vecchio)
            if not ha_registro(vecchio):
                raise NonRiprendibile(
                    f"{base.name} non ha il registro `indice_righe` (è un indice del POC, "
                    "o non è di questo strumento): l'incrementale non può sapere quali "
                    "rowid sono stati riassegnati o quali testi sono cambiati. Serve "
                    "--ricostruisci (una volta: dopo, gli aggiornamenti sono incrementali).")
            # «completo»: ucciso fra l'ultimo conto e la pubblicazione. È il lavoro di tutte le
            # notti, finito: si riprende come gli altri, e l'analisi ricontrolla che sia di adesso.
            if modo == "ripresa" and meta.get("stato") not in ("in costruzione", "completo"):
                raise NonRiprendibile(
                    f"{parz.name} esiste ma non è una costruzione interrotta: "
                    "cancellalo, o usa --ricostruisci.")
            _controlla_metro(meta, metro, base)
        finally:
            vecchio.close()
    elif perimetro is None and out.exists():
        # --ricostruisci senza perimetro: si ricostruisce QUELLO dichiarato.
        vecchio = sqlite3.connect(f"file:{out}?mode=ro", uri=True)
        try:
            meta = leggi_meta(vecchio)
        finally:
            vecchio.close()
    return meta


def _misura_il_perimetro(src: sqlite3.Connection, perim: Perimetro) -> Bersaglio:
    """Che cosa c'è da indicizzare; un perimetro vuoto si rifiuta prima di scrivere qualcosa."""
    bers = analizza(src, perim)
    if not bers.nel_perimetro:
        raise ErroreCostruttore(
            f"Perimetro vuoto: 0 messaggi con «{perim.descrizione(0)}». Un indice "
            "vuoto sembrerebbe un indice: non lo scrivo.")
    if not bers.righe:
        raise ErroreCostruttore(
            f"{bers.nel_perimetro} messaggi nel perimetro ma nessuno con almeno "
            f"{TESTO_MIN} caratteri di testo: niente da indicizzare.")
    return bers


def _apri_il_lavoro(modo: str, out: Path, parz: Path, metro: dict[str, str],
                    perim: Perimetro) -> sqlite3.Connection:
    """Il file `.parziale` su cui si lavora, aperto: l'indice servito non si tocca."""
    # ② Il file di lavoro: la copia dell'indice (incrementale), quello
    #    interrotto (ripresa) o uno nuovo. L'indice servito non si tocca.
    if modo == "incrementale":
        # La copia passa da un nome suo: interrotta a metà, non deve sembrare
        # un `.parziale` da riprendere.
        copia = parz.with_name(parz.name + ".copia")
        vecchio = sqlite3.connect(f"file:{out}?mode=ro", uri=True)
        dest = sqlite3.connect(copia)
        try:
            vecchio.backup(dest)
        finally:
            dest.close()
            vecchio.close()
        os.replace(copia, parz)
        conn = sqlite3.connect(parz)
        _carica_vec(conn)
        with conn:
            conn.executemany("INSERT OR REPLACE INTO indice_meta VALUES (?, ?)",
                             [("stato", "in costruzione"),
                              ("perimetro_json", perim.come_json())])
    else:
        conn = sqlite3.connect(parz)
        _carica_vec(conn)
        if modo == "ricostruzione":
            _crea_indice(conn, metro, perim)
        else:                        # una ripresa: finché si lavora non è «completo»
            with conn:
                conn.execute("INSERT OR REPLACE INTO indice_meta VALUES ('stato', 'in costruzione')")
    return conn


def _segna_chi_scrive(conn: sqlite3.Connection, impronta: str) -> None:
    """`impronte`: ogni file del modello che può aver messo vettori qui dentro, il più vecchio prima.

    `modello_impronta` dice solo l'ultimo. Due file equivalenti si mescolano in un aggiornamento, e se
    un giorno uno esce dall'elenco questa è l'unica traccia di chi ha i suoi vettori. Si scrive PRIMA
    di lavorare: un giro interrotto i suoi vettori li ha già messi."""
    meta = leggi_meta(conn)
    viste = json.loads(meta.get("impronte") or "[]") or [meta.get("modello_impronta") or impronta]
    if impronta not in viste:
        viste.append(impronta)
    with conn:
        conn.execute("INSERT OR REPLACE INTO indice_meta(chiave, valore) VALUES ('impronte', ?)",
                     (json.dumps(viste),))


def _chiudi_il_conto(conn: sqlite3.Connection, db: Path, out: Path, modo: str, perim: Perimetro,
                     bers: Bersaglio, prima: int, d: Differenza, tolti: int, aggiunti: int, riusati: int,
                     metro: dict[str, str], completo: bool) -> Esito:
    """Quadra l'indice, scrive ciò che dichiara di sé (`indice_meta`) e rende l'esito.

    Un tratto che non ha finito quadra lo stesso (ogni lotto è una transazione intera), ma non
    dichiara niente: resta «in costruzione», e chi lo riapre lo riprende."""
    messaggi, vettori = _quadra(conn)
    esito = Esito(indice=out.name, modo=modo, perimetro=perim.descrizione(bers.senza_ts),
                  nel_perimetro=bers.nel_perimetro, indicizzabili=bers.indicizzabili,
                  corti=bers.corti, senza_ts=bers.senza_ts, registro_prima=prima,
                  differenza=d.numeri(), vettori_tolti=tolti, vettori_aggiunti=aggiunti,
                  vettori_riusati=riusati, messaggi=messaggi, vettori=vettori, completo=completo)
    if not completo:
        return esito
    if messaggi != bers.indicizzabili:
        esito.note.append(
            f"{bers.indicizzabili - messaggi} messaggi indicizzabili senza vettori "
            "(spariti dal DB durante la costruzione?)")
    meta_nuova = {
        **metro,
        "perimetro": esito.perimetro,
        "perimetro_json": perim.come_json(),
        "db_sorgente": db.stem,
        "db_righe": str(bers.db_righe),
        "db_max_rowid": str(bers.db_max_rowid),
        "messaggi": str(messaggi),
        "vettori": str(vettori),
        "messaggi_perimetro": str(bers.nel_perimetro),
        "messaggi_corti": str(bers.corti),
        "righe_senza_ts": str(bers.senza_ts),
        "generato": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "costruttore": f"costruisci_indice {VERSIONE}",
        "ultimo_passaggio": json.dumps(
            {"modo": modo, **esito.differenza, "vettori_tolti": tolti,
             "vettori_aggiunti": aggiunti, "vettori_riusati": riusati}, sort_keys=True),
        "stato": "completo",
    }
    with conn:
        conn.executemany("INSERT OR REPLACE INTO indice_meta(chiave, valore) "
                         "VALUES (?, ?)", list(meta_nuova.items()))
    return esito


def _chi_e(db: Path) -> tuple[int, int] | None:
    """Il file, non il nome: un DB ricaricato con lo stesso nome è un altro. None se non c'è."""
    try:
        st = db.stat()
    except FileNotFoundError:
        return None
    return st.st_dev, st.st_ino


def costruisci(db: Path, embed: Embedder, perimetro: Perimetro | None = None, *,
               out: Path | None = None, ricostruisci: bool = False, lotto: int = LOTTO,
               progresso: Callable[[int, int, int], None] | None = None,
               fine: float | None = None, riuso: bool = True, richiesta: str = "") -> Esito:
    """Costruisce o aggiorna `<db>.vec.db`. Lavora SEMPRE su `<indice>.parziale`
    e lo rinomina sull'indice solo a lavoro finito e quadrato: l'indice servito
    non è mai un file a metà.

    Con `fine` (time.monotonic) si ferma alla scadenza, `completo=False`, e il prossimo tratto
    riprende. Ogni tratto rifà l'analisi del DB da capo: le righe arrivate fra un tratto e l'altro
    entrano, e chi pubblica ha guardato il DB com'è adesso.

    `richiesta` è il nome di un rifacimento da zero: la prima volta vale `ricostruisci`, poi si riprende."""
    db = Path(db)
    out = _indice_di_destinazione(db, out)
    parz = out.with_name(out.name + ".parziale")
    metro = _parametri_metro(embed.nome, embed.impronta)
    chi = _chi_e(db)
    src = apri_sorgente(db)
    try:
        # ① Prima si decide e si misura, POI si scrive: un rifiuto (metro
        #    diverso, perimetro vuoto) non deve lasciare dietro un `.parziale`.
        ricostruisci = ricostruisci or bool(richiesta and not _nato_da(out, parz, richiesta))
        modo, base = _modo_e_base(out, parz, ricostruisci)
        meta = _meta_di_partenza(modo, base, out, parz, perimetro, metro)
        perim = _perimetro_effettivo(perimetro, meta, out)
        bers = _misura_il_perimetro(src, perim)

        conn = _apri_il_lavoro(modo, out, parz, metro, perim)
        try:
            if richiesta:
                _segna_richiesta(conn, richiesta)
            _segna_chi_scrive(conn, embed.impronta)
            registro = _registro(conn)
            d = differenza(registro, bers, src)
            prima = len(registro)
            registro.clear()
            with conn:
                tolti = _togli(conn, d.da_togliere)
            note: list[str] = []
            aggiunti, riusati, completo = _riempi(conn, src, d.da_indicizzare(bers), bers, embed, out, metro,
                                                  lotto=lotto, progresso=progresso, fine=fine, note=note,
                                                  riuso=riuso)
            esito = _chiudi_il_conto(conn, db, out, modo, perim, bers, prima, d, tolti, aggiunti,
                                     riusati, metro, completo)
            esito.note += note
        finally:
            conn.close()
        # ③ Solo ora, a lavoro quadrato, l'indice nuovo prende il posto del vecchio. E solo se il DB
        #    è ancora quello: eliminarlo dal pannello non aspetta il costruttore, e l'indice di un
        #    DB che non c'è più terrebbe sul disco i vettori dei messaggi eliminati.
        #    Vale anche per un tratto a metà: il `.parziale` di un DB eliminato ha gli stessi vettori.
        if _chi_e(db) != chi:
            _butta(parz)
            raise ErroreCostruttore(
                f"{db.name} è stato eliminato o sostituito durante la costruzione: "
                "non pubblico il suo indice.")
        if completo:
            os.replace(parz, out)
        return esito
    finally:
        src.close()


# ── il modello vero ──────────────────────────────────────────────────────────

class EmbedderOnnx:
    """Lo stesso modello, lo stesso tokenizer e la stessa codifica del server.

    I testi di un lotto si passano al grafo ORDINATI PER LUNGHEZZA e a gruppi di
    `sotto_lotto`, poi si rimettono in ordine. Misurato sul PC il 24/09/2026: un
    lotto di 96 pezzi misti in una sola chiamata viene riempito di padding fino
    al più lungo e l'arena di onnxruntime è salita a ~12 GB di RAM. Il risultato
    non cambia: il pooling nel grafo pesa con `attention_mask`, quindi il padding
    non entra nel vettore.
    """

    def __init__(self, model_dir: Path, *, thread: int | None = None,
                 sotto_lotto: int = 16) -> None:
        # Il modello si apre alla PRIMA chiamata, non qui (26/09/2026): nome e impronta
        # bastano al controllo del metro, e un giro incrementale senza niente da calcolare
        # (le notti senza ingest del job sulla VPS) non deve pagare i ~0,5 GB del modello.
        # Misurato sulla VPS sul primario: picco 1.007 MiB con il modello caricato per
        # niente, contro un tetto di 1.300 MB.
        self.model_dir, self.thread = model_dir, thread or os.cpu_count() or 2
        self.sess: Any = None
        self.tk: Any = None
        if not (model_dir / "model.onnx").is_file() or not (model_dir / "tokenizer.json").is_file():
            # l'errore parlante del modello mancante resta all'avvio, non a metà lavoro
            # (e prima dell'impronta, che su un file assente cadrebbe muta)
            semantica.apri_modello(model_dir, thread=1)
        self.nome = semantica.MODELLO_ATTESO
        self.impronta = semantica.impronta_modello(model_dir)
        self.sotto_lotto = max(1, sotto_lotto)

    def __call__(self, testi: list[str]) -> list[bytes]:
        if self.sess is None:
            self.sess, self.tk = semantica.apri_modello(self.model_dir, thread=self.thread)
        ordine = sorted(range(len(testi)), key=lambda i: len(testi[i]))
        out: list[bytes] = [b""] * len(testi)
        for k in range(0, len(ordine), self.sotto_lotto):
            gruppo = ordine[k:k + self.sotto_lotto]
            for i, blob in zip(gruppo, semantica.codifica(self.sess, self.tk,
                                                          [testi[i] for i in gruppo])):
                out[i] = blob
        return out


# ── riga di comando ──────────────────────────────────────────────────────────

def _stampa(esito: Esito, out: Any = None) -> None:
    d = esito.differenza
    righe = [
        f"indice: {esito.indice}  ({esito.modo})",
        f"perimetro: {esito.perimetro}",
    ]
    if esito.nel_perimetro:
        righe.append(f"messaggi nel perimetro: {esito.nel_perimetro} · con testo indicizzabile: "
                     f"{esito.indicizzabili} · troppo corti: {esito.corti}")
    if esito.senza_ts:
        righe.append(f"righe senza ts nel resto del filtro: {esito.senza_ts}")
    righe.append(f"registro prima: {esito.registro_prima} messaggi" if esito.verificabile
                 else "registro: ASSENTE (indice del POC)")
    etichette = [("invariati", "invariati"), ("nuovi", "nuovi"),
                 ("cambiati", "testo cambiato (stesso uuid)"),
                 ("riassegnati", "rowid riassegnato a un altro uuid"),
                 ("orfani", "orfani (rowid sparito dal DB)"),
                 ("usciti", "usciti dal perimetro")]
    for k, et in etichette:
        if k in d:
            righe.append(f"  {et}: {d[k]}")
    if esito.modo != "controllo":
        righe.append(f"vettori tolti: {esito.vettori_tolti} · aggiunti: {esito.vettori_aggiunti} "
                     f"(riusati: {esito.vettori_riusati})")
        righe.append(f"dopo: {esito.messaggi} messaggi · {esito.vettori} vettori "
                     "(registro e tabella vec0 quadrano)")
        if not esito.completo:
            righe.append(f"A METÀ: {esito.messaggi} messaggi su {esito.indicizzabili}, tempo finito. "
                         "Non pubblicato: lo stesso comando, senza --ricostruisci, riprende da qui")
    else:
        righe.append("in pari col DB" if esito.in_pari
                     else "NON in pari col DB" if esito.verificabile
                     else "NON verificabile per intero")
    for n in esito.note:
        righe.append(f"⚠️  {n}")
    print("\n".join(righe), file=out or sys.stdout)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="costruisci_indice.py",
        description="Costruisce o aggiorna l'indice vettoriale `<db>.vec.db` della "
                    "ricerca ibrida di archive-mcp (vedi docs/RICERCA-IBRIDA.md).")
    p.add_argument("--db", required=True, type=Path, help="DB dell'archivio (aperto in sola lettura)")
    p.add_argument("--modello", type=Path,
                   help="cartella con model.onnx + tokenizer.json (lo stesso export del server)")
    p.add_argument("--out", type=Path, help="indice da scrivere (default: <db>.vec.db accanto al DB)")
    g = p.add_argument_group("perimetro (se manca, vale quello dichiarato dall'indice esistente)")
    g.add_argument("--tutto", action="store_true", help="tutto il DB")
    g.add_argument("--dal", default="", help="ts >= DAL (stringa ISO, es. 2026-05)")
    g.add_argument("--al", default="", help="ts < AL (escluso)")
    g.add_argument("--project", action="append", default=[], metavar="ETICHETTA",
                   help="etichetta project, ripetibile; `recupero:*` = prefisso")
    g.add_argument("--senza-ts", choices=("includi", "escludi"), default="",
                   help="con --dal/--al: le righe senza ts entrano o restano fuori (dichiarato)")
    p.add_argument("--ricostruisci", action="store_true",
                   help="riparte da zero invece di aggiornare (obbligatorio se cambia il metro)")
    p.add_argument("--controlla", action="store_true",
                   help="confronta indice e DB senza scrivere: esce 1 se non sono in pari")
    p.add_argument("--lotto", type=int, default=LOTTO, help=f"pezzi per lotto (default {LOTTO})")
    p.add_argument("--thread", type=int, default=0, help="thread di onnxruntime (default: tutti)")
    p.add_argument("--sotto-lotto", type=int, default=16,
                   help="pezzi per chiamata al modello (default 16). Più piccolo = meno RAM: "
                        "misurato il 26/09, ~0,9 GB di picco a 1-4 pezzi contro ~1,2 GB a 16 "
                        "(il job notturno sulla VPS usa 4)")
    p.add_argument("--secondi", type=float, default=0, metavar="N",
                   help="fermarsi dopo N secondi, a fine lotto (esito 3): il lavoro resta nel "
                        "`.parziale` e lo stesso comando riprende (default: fino in fondo). "
                        "--ricostruisci solo al primo lancio: ripassato, ricomincia da zero")
    p.add_argument("--senza-riuso", action="store_true",
                   help="calcola tutto, senza copiare i vettori degli altri indici della cartella (con "
                        "--ricostruisci, per rifare un indice di cui non ci si fida)")
    p.add_argument("--da-zero-per", default="", metavar="RICHIESTA",
                   help="come --ricostruisci, ma una volta sola per ogni RICHIESTA (un testo qualunque, scritto "
                        "nell'indice): ripassato con la stessa, riprende. Per chi rilancia a tratti")
    p.add_argument("--json", action="store_true", help="esito in JSON su stdout")
    return p


def _perimetro_da_arg(a: argparse.Namespace) -> Perimetro | None:
    if not (a.tutto or a.dal or a.al or a.project or a.senza_ts):
        return None
    return Perimetro(tutto=a.tutto, dal=a.dal, al=a.al, progetti=tuple(a.project),
                     senza_ts=a.senza_ts)


def main(argv: list[str] | None = None,
         fabbrica: Callable[[Path, int], Embedder] | None = None) -> int:
    a = _parser().parse_args(argv)
    perim = _perimetro_da_arg(a)
    t0 = time.time()
    fine = time.monotonic() + a.secondi if a.secondi > 0 else None

    def progresso(fatti: int, totale: int, vettori: int) -> None:
        v = vettori / max(time.time() - t0, 1e-9)
        print(f"  {fatti}/{totale} messaggi · {vettori} vettori · {v:.1f} vett/s",
              file=sys.stderr, flush=True)

    try:
        if a.controlla:
            esito = controlla(a.db, a.out, perim)
        else:
            if a.modello is None and fabbrica is None:
                raise ErroreCostruttore("--modello è obbligatorio per costruire (non per --controlla)")
            try:
                embed = (fabbrica or (lambda m, t: EmbedderOnnx(
                    m, thread=t or None, sotto_lotto=a.sotto_lotto)))(a.modello, a.thread)
            except semantica.SemanticaNonPronta as exc:
                raise ErroreCostruttore(str(exc)) from exc
            esito = costruisci(a.db, embed, perim, out=a.out, ricostruisci=a.ricostruisci,
                               lotto=a.lotto, progresso=progresso, fine=fine, riuso=not a.senza_riuso,
                               richiesta=a.da_zero_per)
    except ErroreCostruttore as exc:
        print(f"🔴 {exc}", file=sys.stderr)
        return 4 if isinstance(exc, NonRiprendibile) else 2
    except KeyboardInterrupt:
        print("⏸  interrotto: il lavoro fatto è nel `.parziale` accanto all'indice; "
              "rilancia lo stesso comando per riprendere.", file=sys.stderr)
        return 130
    if a.json:
        print(json.dumps(asdict(esito), ensure_ascii=False, indent=2))
    else:
        _stampa(esito)
    if esito.modo == "controllo" and not esito.in_pari:
        # Un controllo a metà che non trova orfani NON è un «in pari»: è non misurabile.
        if not esito.verificabile and not esito.differenza.get("orfani"):
            return 2
        return 1
    return 0 if esito.completo else 3


if __name__ == "__main__":
    sys.exit(main())
