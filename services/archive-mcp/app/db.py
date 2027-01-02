"""
Storage layer — astratto su SQLite FTS5.

Mantiene la registry `DBS: dict[name, Path]` filtrata ai DB esistenti (degraded
mode: i mancanti vengono rimossi all'avvio con un warning). Orchestra il
multi-DB (registry + freshness + limit globale) sopra la logica FTS pura di
`fts.py` (stdlib-only, testabile senza il runtime del server).

Per swap futuro a Postgres: implementa `_open` e le funzioni di fts con backend
diverso.
"""
from __future__ import annotations

import contextlib
import dataclasses
import datetime
import hashlib
import heapq
import logging
import os
import json
import time
import urllib.request
import urllib.error
import sqlite3
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from . import fts
from . import integrita
from . import semantica
from .fts import FtsSyntaxError  # noqa: F401 — riesportato per server.py
from .semantica import SemanticaNonPronta  # noqa: F401 — riesportato per server.py
from .integrita import ArchivioSporco  # noqa: F401 — riesportato per server.py
from .settings import get_settings

log = logging.getLogger(__name__)


# ══════════════════════════════════════════════════════════════════════════════
# #278 — il RUOLO di un archivio diventa un CAMPO, non una frase
# ══════════════════════════════════════════════════════════════════════════════
# Con 22 DB caricati (misurato il 07/09/2026) il primo bivio di ogni ricerca è
# «quale archivio». Fino a oggi la risposta viveva SOLO nella `description`: prosa
# italiana con dentro «★ PRIMARIO del versante claude.ai» e «⚠️ SUPERATO COME
# PRIMARIO — usare quello». Un umano la legge; un client che deve SCEGLIERE no.
# È la stessa classe del «Chiude #N» in italiano che non chiude la issue: una
# regola scritta per un lettore che non sa leggerla riesce a metà, e in silenzio.
#
# ⚠️ ADDITIVO PER COSTRUZIONE — questa è la sola cura A della #278. Nessun tool
#   cambia comportamento perché il campo esiste: `search`/`count` senza `db_name`
#   continuano a toccare TUTTI i DB. Il default sui primari è la cura B, che è
#   un cambio di CONTRATTO e va fatta con la sua dichiarazione (docstring,
#   CHANGELOG, protocollo dello zero: «0 sui primari ≠ 0 ovunque»). Chi non legge
#   `ruolo` funziona esattamente come prima di questa PR.
#
# IL VOCABOLARIO È RICAVATO DAI DB VERI, non da una tassonomia astratta — le
# quattro classi qui sotto coprono i 22 archivi in essere:
#   · `primario`    la fonte CORRENTE del suo versante: se non scegli, è lei che
#                   risponde. (claude.ai, bus Claude Code, Telegram, voce, video…)
#   · `fotografia`  versione più VECCHIA dello stesso versante, tenuta per la
#                   storia: si cerca qui quando interessa com'era, non cos'è.
#   · `riscontro`   non si interroga per TROVARE, si interroga per VERIFICARE:
#                   ridondanza voluta (D11), gemelli re-ingeriti con un indexer
#                   diverso, DB-sonda con un caso-noto-che-deve-riuscire.
#   · `riservato`   materiale personale: fuori dai compiti tecnici senza richiesta
#                   esplicita. È un ruolo DICHIARATO, non un permesso: non chiude
#                   nessuna porta, dice a chi legge che quella porta non va aperta
#                   di sua iniziativa. Chi vuole un divieto TECNICO deve chiedere
#                   un'altra cosa, e questo campo non gliela promette.
RUOLI: tuple[str, ...] = ("primario", "fotografia", "riscontro", "riservato")

# Un DB senza ruolo NON è un DB senza importanza, e nemmeno uno da indovinare dal
# nome: è un DB su cui **nessuno si è ancora pronunciato**, e questa è a sua volta
# un'informazione. Perciò il default non è `""` (che sparisce da un rendering e da
# un `if`) né `primario` (che sarebbe un'ipotesi spacciata per dato): è una parola
# che si legge, che non appartiene a `RUOLI`, e che quindi nessun filtro
# `ruolo in RUOLI` può scambiare per una dichiarazione.
RUOLO_NON_DICHIARATO = "non dichiarato"
# Il ruolo non si è potuto leggere e non lo si era mai letto: non è «non dichiarato» (che sta
# nel perimetro di default) e non è «riservato» (che non si conta nemmeno fuori): è un DB che
# resta FUORI dal perimetro e viene DETTO non letto. Vedi `_ruolo` (H100).
RUOLO_ILLEGGIBILE = "illeggibile"


def normalizza_ruolo(ruolo: str) -> str:
    """Il valore da scrivere in `meta['ruolo']`, o ValueError con l'elenco.

    La stringa vuota è ammessa e vuol dire **ritira la dichiarazione**: un ruolo
    sbagliato dev'essere disfacibile senza inventare un quinto valore per dire
    «non lo so più».
    """
    v = str(ruolo).strip().lower()
    if v and v not in RUOLI:
        raise ValueError(
            f"ruolo '{ruolo}' non ammesso. Ammessi: {', '.join(RUOLI)} "
            f"(oppure stringa vuota per ritirare la dichiarazione → "
            f"'{RUOLO_NON_DICHIARATO}')."
        )
    return v


def _snapshot(path: Path) -> str:
    """Data di ultima modifica del file DB (ISO, UTC) — la 'freschezza' del DB:
    ogni risposta la porta, così una sessione sa quanto è vecchio ciò che legge."""
    try:
        return datetime.datetime.fromtimestamp(
            path.stat().st_mtime, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except OSError:
        return ""


def _db_dir() -> Path | None:
    s = get_settings()
    return Path(s.archive_db_dir) if s.archive_db_dir else None


def _scan_dir(db_dir: Path) -> dict[str, Path]:
    """Tutti i *.db nella dir → {nome-file-senza-estensione: path}.

    ⚠️ ESCLUDE i `*.vec.db`: sono INDICI vettoriali (#281), non archivi. Vivono
    apposta accanto al loro DB — `recupero.db` + `recupero.vec.db` — e senza
    questo filtro la glob li prenderebbe come archivi a sé, con due danni: un DB
    fantasma «recupero.vec» in `list_databases`, e un warning di schema a ogni
    ricerca su TUTTI i DB. *Un file che si chiama come un archivio non è un
    archivio: qui il nome non basta, conta il ruolo.*
    """
    if not db_dir.is_dir():
        return {}
    return {p.stem: p for p in sorted(db_dir.glob("*.db"))
            if p.is_file() and not p.name.endswith(".vec.db")}


def load_registry() -> dict[str, Path]:
    s = get_settings()
    out: dict[str, Path] = {}
    # 1. auto-discovery: ogni *.db nella dir compare SENZA restart.
    db_dir = _db_dir()
    if db_dir:
        out.update(_scan_dir(db_dir))
    # 2. ARCHIVE_DB_PATHS: override/aggiunta di path espliciti (fuori dalla dir).
    missing: list[str] = []
    for name, p in s.archive_db_paths.items():
        if p.exists() and p.is_file():
            out[name] = p
        else:
            missing.append(f"{name}={p}")
    if missing:
        # Un path DICHIARATO ma con file assente è un errore di config.
        log.warning("DB dichiarati ma non trovati sul volume: %s", ", ".join(missing))
    if not out:
        # Archivio vuoto = stato normale di un'installazione nuova, non un errore.
        log.info(
            "Archivio vuoto — aggiungi DB SQLite FTS5 in %s (o via ARCHIVE_DB_PATHS) "
            "per abilitare la ricerca.", db_dir or "(dir non impostata)",
        )
    return out


def _dir_sig() -> tuple:
    """Firma della dir DB (nome+mtime+size di ogni *.db) per rilevare cambi."""
    db_dir = _db_dir()
    if not db_dir or not db_dir.is_dir():
        return ()
    sig = []
    for p in sorted(db_dir.glob("*.db")):
        if p.is_file():
            st = p.stat()
            sig.append((p.name, st.st_mtime_ns, st.st_size))
    return tuple(sig)


_DBS: dict[str, Path] = load_registry()
_SIG: tuple = _dir_sig()


def _maybe_reload() -> None:
    """Ricarica la registry se la dir DB è cambiata (upload/ingest nuovo)."""
    if _dir_sig() != _SIG:
        log.info("dir DB cambiata — ricarico la registry")
        reload_registry()
    _LOCALE.sporchi = {}       # i DB saltati perché in scrittura, per QUESTA chiamata


# ── un DB in scrittura si SALTA e si DICHIARA (giro di revisione del 21/11/2026) ──
# `_open` solleva ArchivioSporco se accanto al DB c'è un journal non vuoto. Succede anche con
# un ingest VIVO (una transazione sola, minuti): i cicli sui DB prendevano solo KeyError, e per
# tutta la durata dell'ingest ogni tool multi-DB falliva col messaggio «una scrittura è morta a
# metà» — per colpa di un DB che magari non c'entrava con la domanda. Ora quel DB si salta, la
# risposta lo dice (`saltati`) dove ha un posto per dirlo, e chi cerca UN uuid e non lo trova
# riceve l'errore invece di un falso «non c'è».
_MOTIVO_SPORCO = "in scrittura adesso (un caricamento in corso) o interrotta a metà: riprova fra poco"


def _nota_sporco(name: str, exc: Exception, saltati: list | None = None, *,
                 motivo: str = _MOTIVO_SPORCO) -> None:
    visti = getattr(_LOCALE, "sporchi", None)
    if visti is None:
        visti = _LOCALE.sporchi = {}
    visti[name] = (exc, motivo)
    log.warning("DB %s saltato: %s", name, motivo)
    if saltati is not None:
        saltati.append({"db": name, "ramo": "db", "motivo": motivo})


class ArchivioNonLetto(RuntimeError):
    """Un archivio che c'è ma che adesso non si è potuto leggere (bloccato da chi scrive, errore
    di disco). Esiste perché chi chiama uno strumento legga una frase e non «database is locked»
    nudo (03/12/2026, rilievo di Sagoma): l'errore di SQLite resta dentro, fra parentesi."""


def _non_letto(name: str, exc: Exception) -> ArchivioNonLetto:
    return ArchivioNonLetto(
        f"l'archivio «{name}» adesso non si è potuto leggere ({str(exc)[:120]}): non vuol dire "
        "che ciò che cerchi non c'è. Riprova fra poco.")


def _solleva_se_sporco() -> None:
    """Per chi cerca una cosa precisa (un uuid) e non l'ha trovata: se un DB è stato saltato
    la risposta onesta non è «non c'è», è l'errore di quel DB."""
    visti = getattr(_LOCALE, "sporchi", None) or {}
    if visti:
        name, (exc, _motivo) = next(iter(visti.items()))
        if isinstance(exc, sqlite3.DatabaseError):
            raise _non_letto(name, exc) from exc
        raise exc


_ANAGRAFICA: tuple[tuple, set[str]] | None = None      # (firma della dir, valori)


def _non_letta(name: str, exc: Exception) -> set[str]:
    """Un'anagrafica che non si apre o non si legge non è vuota: valgono i valori di prima, e il giro non si ricorda
    come buono, così la chiamata dopo riprova. Limite: al primo giro dopo un riavvio non c'è un «prima»."""
    log.warning("anagrafica di %s non letta (%s): tengo i valori noti di prima e riprovo", name, exc)
    return set(_ANAGRAFICA[1]) if _ANAGRAFICA is not None else set()


def valori_anagrafici() -> set[str]:
    """I valori dell'anagrafica presenti negli indici — da mascherare in USCITA.

    Sta QUI e non in `redazione.py` perché è l'unico posto che sa aprire i DB; la
    redazione resta pura e collaudabile senza filesystem.

    In CACHE sulla firma della dir (la stessa di `_maybe_reload`): la query girerebbe a
    ogni chiamata di ogni tool, e un presidio che costa a ogni richiesta è un presidio che
    prima o poi qualcuno spegne. La cache si invalida da sola quando un DB cambia — non
    per un timer, che scadrebbe nel momento sbagliato.
    """
    global _ANAGRAFICA
    _maybe_reload()
    sig = _dir_sig()
    if _ANAGRAFICA is not None and _ANAGRAFICA[0] == sig:
        return _ANAGRAFICA[1]
    from . import redazione
    valori: set[str] = set()
    intera = True
    for name in list(_DBS):
        try:
            conn = _open(name)
        except KeyError:
            continue
        except ArchivioSporco as exc:
            # Il DB in scrittura non si legge, ma i suoi valori noti NON si dimenticano: si
            # tengono quelli dell'ultimo giro buono. Prima l'errore risaliva e il chiamante
            # ripiegava su «nessun valore noto»: durante un caricamento nome ed email
            # dell'anagrafica uscivano in chiaro da OGNI tool.
            _nota_sporco(name, exc)
            if _ANAGRAFICA is not None:
                valori |= _ANAGRAFICA[1]
            continue
        except sqlite3.Error as exc:
            valori |= _non_letta(name, exc)
            intera = False
            continue
        try:
            valori |= redazione.valori_noti(conn)
        except sqlite3.Error as exc:
            valori |= _non_letta(name, exc)
            intera = False
        finally:
            conn.close()
    _ANAGRAFICA = (sig if intera else (), valori)
    return valori


# ── Il server regge DUE ricerche concorrenti, non quattro (misurato il 05/09,
# issue #270: un batch da 4 `search` ha affossato entrambe le richieste in coda).
# Il semaforo SERIALIZZA l'eccesso invece di lasciarlo morire in timeout: la
# terza richiesta aspetta il suo turno, non fallisce. Il limite è dichiarato
# anche nelle docstring dei tool, così chi orchestra sa perché conviene
# raggruppare le chiamate a coppie.
_RICERCHE = threading.BoundedSemaphore(2)


def _serializzata(fn):
    def dentro(*a, **k):
        with _RICERCHE:
            return fn(*a, **k)
    dentro.__name__ = fn.__name__
    dentro.__doc__ = fn.__doc__
    return dentro


def available_dbs() -> list[str]:
    _maybe_reload()
    return sorted(_DBS)


def reload_registry() -> list[str]:
    """Ricarica la registry (scan della dir + ARCHIVE_DB_PATHS)."""
    global _DBS, _SIG
    _DBS = load_registry()
    _SIG = _dir_sig()
    return sorted(_DBS)


class _Persistente(sqlite3.Connection):
    """Una connessione che IGNORA `close()`, perché vive nella cache di `_open()`.

    🔴 Sembra magia e per questo sta scritto qui, dove uno la cerca. I nove chiamanti di
    `_open()` fanno tutti `finally: conn.close()`, ed era giusto finché ogni chiamata
    apriva la sua. Con la cache quel close ucciderebbe la connessione degli altri.

    🔑 **La scelta è fra togliere nove `finally` e rendere innocuo il close, e non è una
    questione di stile: è a quale errore ci si vuole esporre.** Togliere i nove funziona
    oggi e si rompe il giorno in cui qualcuna ne riscrive uno e rimette il close che ha
    visto negli altri otto — *un difetto che non dà errore subito, ma alla richiesta
    dopo, in un punto lontano da chi l'ha causato.* Qui invece il close resta scritto
    dove tutti se lo aspettano e semplicemente non fa danno.
    📌 La cache LASCIA una connessione vecchia, non la chiude: se la ricerca in corso la sta ancora
       usando resta aperta, e si chiude quando nessuno la tiene più. Chi vuole una connessione usa e
       getta non passa da `_open()`: apre con `sqlite3.connect` (è ciò che fa
       `integrita.verifica()`, e deve continuare a farlo — vedi `_open`).
    """

    def close(self) -> None:            # noqa: D102 — no-op VOLUTO, vedi docstring
        pass

    def _chiudi_davvero(self) -> None:
        super().close()

    def __del__(self) -> None:
        with contextlib.suppress(sqlite3.Error):      # già chiusa, o finita in un altro thread
            super().close()


# 🔑 PER-THREAD, non globale: `sqlite3` rifiuta una connessione usata da un thread diverso
#   da quello che l'ha creata (`ProgrammingError`, misurato) e i tool di `server.py` girano
#   sull'executor dei tool (tre thread persistenti, dal 05/10: prima FastMCP li eseguiva
#   DENTRO l'event loop, e una ricerca lenta fermava tutto), quindi la stessa `search` arriva
#   ogni volta su un thread potenzialmente diverso. Una cache globale esploderebbe alla seconda
#   richiesta. *Il modello di concorrenza del server non è un dettaglio del deploy: qui è la
#   cosa che sceglie la struttura dati.*
_LOCALE = threading.local()


def _firma_di(percorso: Path) -> tuple:
    """Il DB e il suo indice come sono adesso sul disco: se cambiano, la connessione aperta è vecchia."""
    firma: list[tuple[int, int, int] | None] = []
    for p in (percorso, semantica.percorso_indice(percorso)):
        try:
            st = p.stat()
            firma.append((st.st_ino, st.st_mtime_ns, st.st_size))
        except OSError:
            firma.append(None)
    return tuple(firma)


def _cache_conn() -> dict[str, sqlite3.Connection]:
    """Le connessioni di QUESTO thread, senza quelle dei DB che sono cambiati.

    Invalidare sulla firma non è prudenza: un DB rigenerato (ingest, restore) è un file
    NUOVO, e una connessione aperta sul vecchio inode continuerebbe a rispondere — con i
    dati di prima, senza errore. *Sarebbe la peggiore delle risposte: fresca all'aspetto
    e vecchia nei fatti.*

    Si lasciano SOLO quelle dei file cambiati, e senza chiuderle. Prima un cambio qualunque nella dir le chiudeva
    tutte, comprese quelle che la ricerca in corso teneva in mano: bastava che il lavoro notturno pubblicasse un
    indice durante una `search_ibrida`, e cadeva con «Cannot operate on a closed database» (visto il 02/01/2027).
    """
    sig = _dir_sig()
    conns: dict[str, sqlite3.Connection] | None = getattr(_LOCALE, "conns", None)
    if conns is None or getattr(_LOCALE, "sig", None) != sig:
        conns = {n: c for n, c in (conns or {}).items()
                 if n in _DBS and c._firma == _firma_di(Path(_DBS[n]))}      # type: ignore[attr-defined]
        _LOCALE.conns = conns
        _LOCALE.sig = sig
    return conns


def _open(name: str) -> sqlite3.Connection:
    """La connessione (PERSISTENTE) al DB `name`. Non chiuderla: ci pensa la cache.

    ⚠️ Il guadagno vero non è sul DB in chiaro — lì la riapertura costa 0,265 ms e questa
    cache vale 7,7x, che da sola non giustificherebbe il codice. Vale **3227x** sul DB
    cifrato (229 ms per apertura: PBKDF2 a 256.000 iterazioni), dove le nove aperture per
    richiesta × N DB diventerebbero **oltre un secondo di sola derivazione chiave**.
    ⇒ è il prerequisito dichiarato in `docs/CIFRATURA-ARCHIVIO.md`, non un'ottimizzazione.
    """
    if name not in _DBS:
        raise KeyError(f"DB '{name}' non disponibile. Disponibili: {available_dbs()}")
    percorso = Path(_DBS[name])
    # Costa un `exists()`: la ragione per cui può stare sul percorso caldo — e la
    # ragione per cui `verifica()` NON ci sta — è scritta in `integrita.py`.
    # 🖐️ RESTA A OGNI CHIAMATA, anche col riuso: è un presidio, non un costo di apertura.
    #    Un journal caldo può comparire mentre la connessione è già aperta — cachearlo
    #    insieme alla connessione toglierebbe il controllo proprio nel momento che lo
    #    giustifica.
    sporco = integrita.journal_caldo(percorso)
    if sporco is not None:
        raise ArchivioSporco(integrita.messaggio_sporco(name, sporco))
    conns = _cache_conn()
    conn = conns.get(name)
    firma = _firma_di(percorso)
    if conn is not None and conn._firma != firma:        # type: ignore[attr-defined]
        conns.pop(name, None)            # il file è cambiato fra la firma della dir e adesso
        conn = None
    if conn is not None:
        try:
            conn.execute("select 1")     # è ancora viva? costa microsecondi
            return conn
        except sqlite3.Error:
            # qualcuno l'ha chiusa davvero, o il file è sparito sotto: si riapre.
            # *Auto-riparante di proposito: il peggio che può fare questa cache è
            # tornare a costare quanto costava prima, mai far fallire una richiesta.*
            conns.pop(name, None)
    conn = sqlite3.connect(f"file:{percorso}?mode=ro", uri=True, factory=_Persistente)
    conn._firma = firma                  # type: ignore[attr-defined]
    conn.row_factory = sqlite3.Row
    conns[name] = conn
    return conn


def _targets(db: str) -> list[str]:
    if not db:
        return list(_DBS)
    if db not in _DBS:
        raise KeyError(f"DB '{db}' non disponibile. Disponibili: {available_dbs()}")
    return [db]


# ── P1 (05/10/2026), la «cura B» della #278: il ruolo decide DOVE si cerca quando non si
# sceglie un DB. Fino alla 0.73 il ruolo era solo informazione e `search` senza `db_name`
# toccava tutto, `voce-1777-personale` compreso. Ora i quattro tool di ricerca (search,
# search_ibrida, count, check_term) guardano di default i primari e i NON DICHIARATI: su
# un'installazione dove nessuno ha dichiarato niente non sparisce nulla. Fotografie e
# riscontri si riaprono con `ruoli`; il riservato si interroga solo nominandolo (con
# `db_name` o in `ruoli`). Fino alla 0.98.40 non valeva per get_context, get_conversation e
# get_many («cercano un uuid già trovato»): ma un uuid non serve averlo trovato lì, molti si
# CALCOLANO da fuori (H108, 03/12/2026). Ora anche loro, senza nome, usano `_da_navigare`.
RUOLI_DI_DEFAULT: tuple[str, ...] = ("primario", RUOLO_NON_DICHIARATO)

# «TUTTI» E I RISERVATI: UNA SCELTA DI CHI INSTALLA (dalla 0.98.38).
# `ruoli='tutti'` è la parola che un modello sceglie quando vuole essere scrupoloso in un
# compito tecnico, non quando ha deciso di aprire materiale personale. Chi possiede
# l'installazione decide che cosa vuol dire, con `ARCHIVE_TUTTI_APRE_I_RISERVATI` nel `.env`:
# · 0 (di fabbrica) → «tutti» apre ogni database TRANNE i riservati, che si aprono solo nominandoli
#   (`db_name`, o `'riservato'` scritto fra i ruoli). Chiuso così resta fuori anche un
#   database dal ruolo illeggibile: potrebbe essere riservato;
# · 1 → «tutti» apre ogni database, riservati compresi.
# Si legge all'avvio del servizio, come `ARCHIVE_REDACT`.
# DI FABBRICA CHIUSO (scelta di chi possiede il repo, 2026-12-01-soglia-tutti-riservati-di-fabbrica):
# chi installa e dichiara un archivio riservato è protetto senza dover sapere niente; chi vuole
# che «tutti» apra davvero tutto lo scrive nel `.env`. È un cambio di comportamento per le
# installazioni che c'erano già: detto nel CHANGELOG.
_TUTTI_DI_FABBRICA = "0"
# Apre SOLO un sì scritto per intero: un valore vuoto, sbagliato o che non si capisce chiude
# (dalla rilettura: un'impostazione scritta male deve chiudere, non aprire).
_TUTTI_SI = ("1", "true", "yes", "si", "sì")
TUTTI_APRE_I_RISERVATI = os.getenv("ARCHIVE_TUTTI_APRE_I_RISERVATI", _TUTTI_DI_FABBRICA
                                   ).strip().lower() in _TUTTI_SI
if TUTTI_APRE_I_RISERVATI:
    log.warning("ARCHIVE_TUTTI_APRE_I_RISERVATI è acceso: ruoli='tutti' apre anche i database riservati")
_RUOLO_MEMO: dict[str, tuple[str, str]] = {}


def _ruolo(name: str) -> str:
    """Il ruolo dichiarato di un DB, memoizzato per snapshot come `describe`."""
    snap = _snapshot(_DBS[name])
    ricordo = _RUOLO_MEMO.get(name)
    if ricordo is not None and ricordo[0] == snap:
        return ricordo[1]
    try:
        conn = _open(name)
    except KeyError:
        return RUOLO_NON_DICHIARATO
    except ArchivioSporco:
        # In scrittura: il ruolo non si può leggere ADESSO. Vale l'ultimo letto (il ruolo non
        # cambia con un caricamento); se non si è mai letto, «illeggibile»: un DB di cui non so
        # il ruolo non entra nel perimetro di default per un caso (fail-closed, P1). Senza
        # memo: al prossimo giro si rilegge.
        # Fino al 30/11/2026 qui tornava «riservato»: fuori dal perimetro lo stesso, ma
        # `count` i riservati li tace di proposito, e così un DB solo in scrittura SPARIVA
        # dai non contati; e la scheda lo mostrava come riservato senza che nessuno l'avesse
        # dichiarato. «Illeggibile» è la stessa chiusura, detta com'è (come il ramo qui sotto).
        return ricordo[1] if ricordo is not None else RUOLO_ILLEGGIBILE
    try:
        ruolo = fts.meta_value_conn(conn, "ruolo") or RUOLO_NON_DICHIARATO
    except sqlite3.DatabaseError:
        # Il ruolo non si è potuto leggere. Se lo si era già letto vale quello (il ruolo non
        # cambia perché il DB è bloccato per un attimo).
        # 🔴 MAI LETTO (H100, 22/11/2026): prima diventava «non dichiarato», cioè DENTRO il
        #   perimetro di default, con l'idea che «un file che non si apre non può esporre
        #   niente». Ma l'errore può essere di un attimo (il DB bloccato proprio su questa
        #   lettura) e la ricerca subito dopo riuscire: un DB riservato veniva letto. E quel
        #   «non dichiarato» finiva pure nel ricordo, quindi restava fino al cambio del file.
        #   Ora: non so il ruolo → il DB resta FUORI dal perimetro di default (fail-closed),
        #   col ruolo «illeggibile», che chi conta dichiara fra i non contati invece di farlo
        #   sparire; e non lo ricordo: al prossimo giro si rilegge.
        return ricordo[1] if ricordo is not None else RUOLO_ILLEGGIBILE
    finally:
        conn.close()
    _RUOLO_MEMO[name] = (snap, ruolo)
    return ruolo


def _ruoli_voluti(ruoli: str) -> set[str] | None:
    """`''` → i ruoli di default; `'tutti'` → None (nessun filtro); altrimenti la lista
    separata da virgole, a vocabolario chiuso (errore parlante su una parola sbagliata)."""
    testo = str(ruoli or "").strip().lower()
    if not testo:
        return set(RUOLI_DI_DEFAULT)
    if testo == "tutti":
        return None
    voluti = {v.strip() for v in testo.split(",") if v.strip()}
    ammessi = set(RUOLI) | {RUOLO_NON_DICHIARATO}
    sbagliati = sorted(voluti - ammessi)
    if sbagliati:
        raise ValueError(
            f"ruoli {sbagliati} non ammessi. Ammessi: {', '.join(RUOLI)}, "
            f"'{RUOLO_NON_DICHIARATO}', separati da virgole, oppure 'tutti'.")
    return voluti


def _perimetro(db: str, ruoli: str = "") -> tuple[list[str], list[str]]:
    """(DB dove cercare, DB lasciati fuori dal filtro per ruolo). Con `db` vale il DB
    nominato, qualunque ruolo abbia."""
    if db:
        return _targets(db), []
    voluti = _ruoli_voluti(ruoli)
    if voluti is None and TUTTI_APRE_I_RISERVATI:
        return list(_DBS), []
    dentro, fuori = [], []
    for name in _DBS:
        if voluti is None:        # «tutti», ma i riservati no: e nemmeno chi potrebbe esserlo
            aperto = _ruolo(name) not in ("riservato", RUOLO_ILLEGGIBILE)
        else:
            aperto = _ruolo(name) in voluti
        (dentro if aperto else fuori).append(name)
    return dentro, fuori


def _da_navigare(db: str) -> list[str]:
    """I database che `list_projects` e `archive_stats` scorrono. Con `db` vale quello
    nominato; senza, tutti TRANNE i riservati e quelli dal ruolo illeggibile.

    Fino alla 0.98.37 senza nome scorrevano ogni database (`_targets`), riservati compresi:
    e i NOMI dei progetti di un archivio riservato sono contenuto, dato a chi non l'aveva
    nominato (dalla rilettura dell'impostazione su «tutti»). È la stessa promessa del
    perimetro delle ricerche, su un'altra porta: il riservato si apre solo nominandolo.
    Qui `ARCHIVE_TUTTI_APRE_I_RISERVATI` non c'entra: questi tool non hanno un «tutti»."""
    if db:
        return _targets(db)
    return [n for n in _DBS if _ruolo(n) not in ("riservato", RUOLO_ILLEGGIBILE)]


class ArchivioNonCercato(LookupError):
    """Ciò che si cercava non è negli archivi aperti, e ce ne sono di riservati (o dal ruolo
    illeggibile) dove senza un nome non si è guardato. Non è un «non c'è»: il messaggio li
    nomina e dice come aprirli."""


def _chiusi_senza_nome(db: str) -> list[str]:
    """Gli archivi dove una lettura SENZA nome non guarda: i riservati e quelli dal ruolo
    illeggibile. Vuoto se l'archivio è stato nominato."""
    if db:
        return []
    aperti = set(_da_navigare(""))
    return sorted(n for n in _DBS if n not in aperti)


def _solleva_se_non_cercato(chiusi: list[str], cosa: str) -> None:
    """Per le letture che tornano una lista (un vuoto non può portare una nota): se qualche
    archivio non è stato guardato, il vuoto direbbe «non c'è» di un posto mai aperto."""
    if chiusi:
        raise ArchivioNonCercato(
            f"{cosa} non è negli archivi aperti. NON cercato negli archivi riservati o dal "
            f"ruolo illeggibile, che si aprono solo nominandoli con db_name: {', '.join(chiusi)}. "
            "Un risultato di ricerca porta il suo `db`: ripassalo.")


def _fuori_per_ruolo(fuori: list[str]) -> dict[str, list[str]]:
    per: dict[str, list[str]] = {}
    for name in fuori:
        per.setdefault(_ruolo(name), []).append(name)
    return per


# Budget della scansione MULTI-DB di check_integrity. Misurato il 28/08/2026:
# 12 quick_check su ~6 GB = MINUTI, il proxy MCP molla a ~30-60s, e le chiamate
# scadute restavano IN CODA lato server (cpu occupata, tool bloccati per tutti).
# Sotto budget si risponde con ciò che si è misurato + 'non_misurato' dichiarato
# per il resto. La chiamata su UN DB solo non ha budget: è il percorso mirato.
_INTEGRITA_BUDGET_S = 20.0


def integrita_archivi(db: str = "") -> dict[str, Any]:
    """Integrità (`ok`·`sporco`·`corrotto`·`non_misurabile`·`non_misurato`) —
    l'adattatore che risolve i nomi e delega alla logica pura di
    `integrita.verifica`, con un budget di tempo sulla forma multi-DB.

    🪦 Nato MORTO col tool: `server.py` registrava `check_integrity` e chiamava
       `db.integrita_archivi`, ma questa funzione non è mai stata scritta — i
       test guardavano la REGISTRAZIONE e la CHIAMATA, nessuno la DEFINIZIONE.
       In produzione: `AttributeError: module 'app.db' has no attribute
       'integrita_archivi'`, trovato dall'uso il 27/08/2026 (prima chiamata
       vera del tool, fase USO). Il presidio che manca sta ora in
       `test_tool_registrato.py::test_la_funzione_chiamata_ESISTE_in_db`.
    """
    _maybe_reload()
    nomi = _targets(db)
    out: dict[str, Any] = {}
    t0 = time.monotonic()
    for i, n in enumerate(nomi):
        if len(nomi) > 1 and time.monotonic() - t0 > _INTEGRITA_BUDGET_S:
            # Il resto NON si misura in silenzio: ogni DB saltato lo dichiara,
            # e dice come ottenerlo (la chiamata mirata non ha budget).
            for resto in nomi[i:]:
                out[resto] = {"esito": "non_misurato",
                              "dettaglio": (f"budget di {_INTEGRITA_BUDGET_S:.0f}s esaurito: "
                                            f"chiedi questo DB da solo (db_name='{resto}')")}
            break
        out.update(integrita.verifica({n: _DBS[n]}))
    return {"per_db": out}


# `limit` ha un pavimento e un tetto (rimando s3-2026-07-12-clamp-limit-archive, rilievo
# F0-C3 del 27/09): con -1 `collected[:-1]` perdeva IN SILENZIO l'ultimo risultato, con 0
# non tornava niente senza dire perché, con un numero enorme la risposta non aveva misura.
LIMITE_MASSIMO = 200
# I tetti dei tool di LETTURA (21/11/2026): `before`, `after`, `limit` e `top` arrivavano a SQL
# com'erano. `before=-1` diventava `LIMIT -1` (tutto il project col testo pieno), un valore
# enorme una risposta senza fine, `k_rrf=-1` una divisione per zero.
CONTESTO_MASSIMO = 200          # righe prima/dopo in get_context
LETTURA_MASSIMO = 2000          # righe di get_conversation, get_session, get_stirpe
PROGETTI_MASSIMO = 5000         # etichette per DB in list_projects


def _entro(valore: Any, minimo: int, massimo: int) -> int:
    try:
        v = int(valore)
    except (TypeError, ValueError):
        v = minimo
    return max(minimo, min(v, massimo))


def _limite(limit: int, massimo: int = LIMITE_MASSIMO) -> int:
    n = int(limit)
    if n < 1:
        raise ValueError(f"limit deve essere almeno 1 (ricevuto {limit}): quanti risultati vuoi?")
    return min(n, massimo)


# ── P3 (11/10/2026): il budget delle ricerche su più DB ─────────────────────────────
# Il proxy del gateway chiude la lettura a 60 s. Dall'audit del 10-11/10 `count` ha
# impiegato 41 s a cache fredda (0,7 s a cache calda, sugli stessi 25 DB): un DB lento in più
# e il client vedeva «connection lost» invece di un numero. count, check_term e
# search_ibrida si fermano a BUDGET_S; il progress handler di SQLite interrompe anche una
# query sola; i DB non guardati vanno in `saltati` (ramo «budget») e il risultato porta
# `parziale: true`. `search` resta senza: misurata al massimo a 3,6 s, e la sua lista non
# avrebbe dove dirlo.
BUDGET_S = 40.0
# search_ibrida. Fino alla 0.98.77 erano 30 s: la ricerca dei vicini di sqlite-vec è codice C in una
# tabella virtuale, il progress handler non la ferma a metà (dal vivo, 11/10: 8 s per una ricerca sui
# 452.000 vettori di un indice, e una search_ibrida da 69 s), e serviva il margine. Ora l'indice si legge
# a blocchi e a tempo finito ci si ferma lì (`knn_insieme`, 02/01/2027). I 15 s che restano fino ai 60 del
# gateway sono per il lavoro dopo la fusione (snippet, voci) a memoria fredda.
BUDGET_IBRIDA_S = 45.0
_PASSI_HANDLER = 20000          # istruzioni della VM di SQLite fra due controlli dell'ora


def _adesso() -> float:
    return time.monotonic()


class _Budget:
    def __init__(self, secondi: float) -> None:
        self.secondi = secondi
        self.fine = _adesso() + secondi
        # il progress handler guarda l'ora vera: gira migliaia di volte per query
        self._fine_vera = time.monotonic() + secondi

    def finito(self) -> bool:
        return _adesso() >= self.fine

    def _gestore(self) -> int:
        return 1 if time.monotonic() >= self._fine_vera else 0

    def attacca(self, conn: sqlite3.Connection) -> None:
        conn.set_progress_handler(self._gestore, _PASSI_HANDLER)

    @contextlib.contextmanager
    def su(self, conn: sqlite3.Connection):
        """Le query dentro il blocco si interrompono a budget finito. L'handler si
        stacca SEMPRE: la connessione è quella persistente del thread, e un handler
        scaduto interromperebbe le ricerche dopo."""
        self.attacca(conn)
        try:
            yield
        finally:
            conn.set_progress_handler(None, 0)

    def saltato(self, name: str, *, a_meta: bool = False) -> dict[str, str]:
        quando = "a metà di" if a_meta else "prima di"
        return {"db": name, "ramo": "budget",
                "motivo": f"budget di {self.secondi:.0f} s finito {quando} questo DB: "
                          f"rilancia con db_name='{name}'"}


def _cerca_in_un_db(name: str, query: str, limit: int, collected: list[dict[str, Any]],
                    **come: Any) -> None:
    """La ricerca in UN database del perimetro: le sue righe in `collected`, col nome e la freschezza."""
    try:
        conn = _open(name)
    except KeyError:
        return
    except ArchivioSporco as exc:
        _nota_sporco(name, exc)
        return
    try:
        snap = _snapshot(_DBS[name])
        rows = fts.search_conn(conn, query, limit=limit, **come)
        _chi_parla(conn, rows)
        for r in rows:
            r["db"] = name
            r["snapshot"] = snap
        collected.extend(rows)
    except sqlite3.DatabaseError as exc:
        # schema non conforme o file che non è un DB (DB estraneo nella dir): salta,
        # non è fatale. DatabaseError e non OperationalError: «file is not a database»
        # è l'altra sottoclasse, e rompeva la ricerca per tutti.
        # ...ma si DICE: un DB del perimetro che non si è lasciato leggere va fra i
        # saltati di questa chiamata, altrimenti i suoi zeri sembrano assenze.
        _nota_sporco(name, exc, motivo=f"non si è lasciato leggere ({type(exc).__name__})")
    finally:
        conn.close()


def _ordina_fra_db(collected: list[dict[str, Any]], sort: str) -> None:
    """L'ordine fra le righe di database diversi, sul posto."""
    # ordinamento GLOBALE + limit globale: bm25 crescente (più rilevante prima),
    # ts per newest/oldest. Fra DB diversi il bm25 non è perfettamente
    # comparabile (documentato), ma è meglio del concatenamento per-DB.
    if sort == "newest":
        collected.sort(key=lambda r: r.get("ts") or "", reverse=True)
    elif sort == "oldest":
        collected.sort(key=lambda r: r.get("ts") or "")
    else:
        collected.sort(key=lambda r: r.get("rank", 0.0))


def _senza_doppioni(collected: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Di ogni uuid la prima occorrenza nell'ordine scelto; le altre restano in `anche_in`."""
    # ── Lo stesso uuid vive in più DB (bundle primario e riscontri v1/v2) e
    # consumava il limit in fotocopie (issue #272, misurato il 05/09: metà
    # dei risultati cross-DB erano duplicati). Si tiene la PRIMA occorrenza
    # nell'ordinamento scelto; dove altro vive la riga resta visibile in
    # `anche_in`. Non si decide QUI quale DB sia «primario»: decide
    # l'ordinamento, e nessuna informazione viene buttata.
    tenute: dict[str, dict[str, Any]] = {}
    senza_doppi: list[dict[str, Any]] = []
    for r in collected:
        u = r.get("uuid") or ""
        if u and u in tenute:
            tenute[u].setdefault("anche_in", []).append(r["db"])
            continue
        if u:
            tenute[u] = r
        senza_doppi.append(r)
    return senza_doppi


@_serializzata
def search(query: str, db: str = "", limit: int = 20, *, raw: bool = False,
           sort: str = "rank", since: str = "", until: str = "",
           project: str = "", speaker: str = "", voice: str = "",
           campi: str = "tutto", snippet_tokens: int = 32,
           ruoli: str = "") -> list[dict[str, Any]]:
    """Search FTS5 nel DB indicato, o senza `db` nel perimetro dei `ruoli` (P1: di
    default primari e non dichiarati; 'tutti' = ogni DB).

    Su più DB il `limit` è GLOBALE (non più per-DB) e i risultati sono fusi e
    ri-ordinati per `sort` prima del taglio — niente più concatenamento cieco.
    Ogni riga porta `db` e `snapshot` (freschezza del DB). Un errore di sintassi
    FTS5 solleva FtsSyntaxError (non restituisce lista vuota muta)."""
    limit = _limite(limit)
    fts.valida_filtri(speaker=speaker, voice=voice, sort=sort, campi=campi)
    _maybe_reload()  # pesca eventuali DB caricati/indicizzati dopo l'avvio
    collected: list[dict[str, Any]] = []
    come = {"raw": raw, "sort": sort, "since": since, "until": until, "project": project,
            "speaker": speaker, "voice": voice, "campi": campi, "snippet_tokens": snippet_tokens}
    for name in _perimetro(db, ruoli)[0]:
        _cerca_in_un_db(name, query, limit, collected, **come)
    _ordina_fra_db(collected, sort)
    if not db:
        collected = _senza_doppioni(collected)
    return collected[:limit]


# ── RICERCA IBRIDA — FTS5 + vettori (issue #281) ─────────────────────────────────
# Il perché e le tre scelte di design stanno in `semantica.py`. Qui c'è
# l'orchestrazione multi-DB: quali archivi hanno un indice, come si apre, e la
# fusione. La regola di confine: `search` NON cambia di una virgola — chi la usa
# oggi non si accorge di nulla, e chi vuole i vettori chiede un tool diverso.


def _indici_disponibili() -> dict[str, Path]:
    """{nome DB: percorso indice} per i soli DB che un indice ce l'hanno davvero."""
    _maybe_reload()
    out: dict[str, Path] = {}
    for name, p in _DBS.items():
        idx = semantica.percorso_indice(Path(p))
        if idx.is_file():
            out[name] = idx
    return out


def _open_con_indice(name: str, idx: Path) -> sqlite3.Connection:
    """La connessione del DB con sqlite-vec caricato e l'indice ATTACHato in RO.

    Riusa `_open()` (quindi la cache per-thread e il controllo del journal caldo)
    e ci aggiunge, UNA SOLA VOLTA per connessione, l'estensione e l'ATTACH: il
    flag vive sull'oggetto connessione, quindi segue la sua vita — se la cache la
    butta perché il file è cambiato, il flag se ne va con lei e la prossima
    riattacca. Un flag tenuto altrove sopravviverebbe alla connessione che
    descrive: sarebbe una promessa su un oggetto morto.
    """
    conn = _open(name)
    if getattr(conn, "_vec_pronta", False):
        return conn
    try:
        import sqlite_vec
    except ImportError as exc:                          # pragma: no cover — dipendenza d'immagine
        raise SemanticaNonPronta(
            f"estensione sqlite-vec non installata nell'immagine ({exc})") from exc
    conn.enable_load_extension(True)
    try:
        sqlite_vec.load(conn)
    finally:
        # Si richiude SEMPRE: lasciare aperto il caricamento di estensioni su una
        # connessione persistente è una superficie in più per tutta la sua vita.
        conn.enable_load_extension(False)
    conn.execute("ATTACH DATABASE ? AS vec", (f"file:{idx}?mode=ro",))
    conn._vec_pronta = True                             # type: ignore[attr-defined]
    return conn


# 0.91.0, misurato sul banco grande della ricerca (303 domande, 16/10/2026): ogni ramo porta
# candidati in proporzione a `limit` (×3), e con pochi candidati la RRF non vede le righe che
# stanno a metà di tutte e due le liste. Chiedere 40 righe invece di 20 migliorava l'ordine delle
# prime 10 (nDCG@10 con novità +0,014, meglio in 79 domande e peggio in 47, p = 0,0001). Il
# minimo dà quell'ordine a ogni `limit`, senza un token in più nella risposta.
CANDIDATI_MIN = 40


def _chiave_di_testo(content: str | None, tools: str | None) -> str:
    """Il testo di una riga per riconoscerne le copie: `content` o, se vuoto, `tools`, con gli
    spazi normalizzati e tagliato a 2.000 caratteri. Vuoto se la riga non ha testo."""
    testo = (content or "").strip() or (tools or "").strip()
    return " ".join(testo.split())[:2000]


_Chiave = tuple[str, str]            # (nome del DB, uuid): la stessa riga vive in più DB


@dataclasses.dataclass
class _Ibrida:
    """Ciò che `search_ibrida` raccoglie da tutti i DB prima dell'unica fusione.

    S2 (05/10): UNA fusione su tutti i DB. Prima ogni DB si fondeva da sé e i DB si
    accodavano in ordine alfabetico: su tutti i DB le prime righe erano del primo in
    ordine (misurato: 20 su 20 da `codice-roo-cline-2025`). Ora si raccolgono, per ogni
    testo, la lista FTS di tutti i DB ordinata per bm25 e quella vettoriale ordinata per
    distanza (stesso modello per tutti gli indici: le distanze si confrontano), e la RRF
    è una sola. Con un DB solo l'ordine è quello di prima.
    """
    testi: list[str]
    blobs: list[bytes]
    quota: int                        # i candidati per ramo si contano da qui
    budget: _Budget
    query_fts: str
    since: str
    until: str
    campi: str
    speaker: str
    snippet_tokens: int
    fts_per_testo: list[list[tuple[float, int, _Chiave]]] = dataclasses.field(default_factory=list)
    vec_per_testo: list[list[tuple[float, int, _Chiave]]] = dataclasses.field(default_factory=list)
    per_chiave: dict[_Chiave, dict[str, Any]] = dataclasses.field(default_factory=dict)
    in_fts: set[_Chiave] = dataclasses.field(default_factory=set)
    in_vec: set[_Chiave] = dataclasses.field(default_factory=set)
    connessioni: dict[str, sqlite3.Connection] = dataclasses.field(default_factory=dict)
    # P4: per le righe arrivate dai vettori, (rowid del messaggio, rowid del pezzo vinto)
    pezzo_di: dict[_Chiave, tuple[int, int]] = dataclasses.field(default_factory=dict)
    termini: list[str] = dataclasses.field(default_factory=list)
    meta_per_db: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    # 22/12/2026: come si è cercato in ogni DB, {db: (modo, perché)}. Vedi `_ibrida_modi`.
    modo_di: dict[str, tuple[str, str]] = dataclasses.field(default_factory=dict)
    # S3 (05/10): ciò che si perde si DICE. Un DB sparito dal registro, un ramo FTS non
    # utilizzabile, un indice che non risponde finivano solo nel log, e il risultato
    # aveva l'aria di un «non c'è». Ogni voce: {db, ramo, motivo}.
    saltati: list[dict[str, str]] = dataclasses.field(default_factory=list)

    def __post_init__(self) -> None:
        self.fts_per_testo = [[] for _ in self.testi]
        self.vec_per_testo = [[] for _ in self.testi]

    def gia_detto(self, name: str, ramo: str) -> bool:
        return any(x["db"] == name and x["ramo"] == ramo for x in self.saltati)

    def budget_finito_su(self, name: str, *, a_meta: bool = False) -> None:
        """Il budget è finito lavorando su questo DB: lo si dice una volta sola."""
        if not self.gia_detto(name, "budget"):
            self.saltati.append(self.budget.saltato(name, a_meta=a_meta))


@dataclasses.dataclass
class _IbridaDb:
    """Lo stato di UN DB mentre lo si interroga: serve al verdetto sul suo indice."""
    name: str
    conn: sqlite3.Connection
    snap: str
    candidati: set[int] = dataclasses.field(default_factory=set)
    assenti: set[int] = dataclasses.field(default_factory=set)
    uuid_diversi: set[int] = dataclasses.field(default_factory=set)
    registro_ok: bool = True
    vettori_ok: bool = True
    scheda: dict[str, str] = dataclasses.field(default_factory=dict)
    altro_spazio: str | None = None
    # le liste davvero lette su questo DB: «parole» (FTS5), «senso» (vettori)
    lette: set[str] = dataclasses.field(default_factory=set)
    # i vicini di tutti i testi, trovati con una lettura sola dell'indice
    insieme: list[list[tuple[int, float, int]]] | None = None


def _ibrida_apri(r: _Ibrida, name: str, idx: Path | None) -> sqlite3.Connection | None:
    """La connessione (con l'indice attaccato, se c'è), o None dopo aver detto perché manca."""
    try:
        return _open_con_indice(name, idx) if idx else _open(name)
    except KeyError:
        r.saltati.append({"db": name, "ramo": "db", "motivo": "non più nel registro"})
    except ArchivioSporco as exc:
        _nota_sporco(name, exc, r.saltati)
    return None


def _ibrida_ramo_fts(r: _Ibrida, d: _IbridaDb, i: int, testo: str) -> None:
    """① La lista FTS5 del testo `i` su questo DB.

    La query naturale funziona male in FTS5 (è una frase, non un'espressione), quindi chi
    chiama può passare `query_fts` col lessico giusto — vale per la domanda, le
    riformulazioni vanno da sé. Se non lo fa, si prova comunque: una lista vuota non è un
    errore, è semplicemente metà fusione. Senza nemmeno un termine con segnale il ramo
    full-text tace invece di inventarsi una query. Mezza fusione onesta > due liste di cui
    una è rumore promosso a risultato.
    """
    espressione = (r.query_fts if i == 0 else "") or semantica.query_fts_da_naturale(testo)
    if i == 0 and not r.termini:
        # i termini del passaggio vengono dalla domanda; se il ramo FTS tace (nessun
        # termine con segnale) si usano le parole della domanda
        r.termini = semantica.termini_della_query(espressione or testo)
    if not espressione:
        return
    try:
        rows_fts = fts.search_conn(d.conn, espressione, limit=r.quota * 3,
                                   since=r.since, until=r.until, campi=r.campi,
                                   speaker=r.speaker, snippet_tokens=r.snippet_tokens)
    except (FtsSyntaxError, sqlite3.DatabaseError) as exc:
        log.info("ramo FTS di search_ibrida su %s non utilizzabile: %s", d.name, exc)
        if r.budget.finito():
            r.budget_finito_su(d.name)
        elif not r.gia_detto(d.name, "fts"):
            r.saltati.append({"db": d.name, "ramo": "fts", "motivo": str(exc)[:200]})
        return
    d.lette.add("parole")
    for pos, riga in enumerate(rows_fts):
        chiave = (d.name, riga["uuid"])
        r.per_chiave.setdefault(chiave, {**riga, "db": d.name, "snapshot": d.snap})
        rank = riga.get("rank")
        r.fts_per_testo[i].append((rank if rank is not None else 0.0, pos, chiave))
        r.in_fts.add(chiave)


def _fuori_dai_filtri(riga: dict[str, Any], r: _Ibrida) -> bool:
    """I filtri di `search`, applicati a una riga arrivata dai vettori.

    La finestra vale anche qui, con la regola di `search`: il vettore non sa di date, e
    senza questo filtro tornava maggio a chi chiedeva settembre. Una riga senza ts resta
    fuori, come in FTS (NULL >= x). E il vettore non dice se ha colpito le parole o le
    azioni: con `campi='testo'` si tengono solo le righe che HANNO parole.
    """
    if r.speaker and riga["speaker"] != r.speaker:
        return True
    ts = riga["ts"]
    if r.since and not (ts and ts >= r.since):
        return True
    if r.until and not (ts and ts <= r.until):
        return True
    return r.campi == "testo" and not riga["ha_testo"]


def _ibrida_accogli_vicini(r: _Ibrida, d: _IbridaDb, i: int,
                           vicini: list[tuple[int, float, int]],
                           registro: dict[int, str] | None) -> None:
    """Dai rowid dell'indice alle righe: chi non è più quel messaggio si SCARTA e si conta.

    L'indice lavora su rowid, il mondo esterno su uuid: la traduzione sta qui e non
    nell'indice, così un re-ingest che cambia i rowid rompe l'indice, non il contratto.
    ⚠️ E il rowid può MENTIRE: dopo un re-ingest (INSERT OR REPLACE) un rowid dell'indice
    può non esistere più o essere di un altro messaggio. Se l'indice ha il registro del
    costruttore, ogni risultato si confronta con l'uuid registrato e chi non combacia si
    scarta — e si dichiara in `indici[].verifica`, mai restituito come se fosse giusto.
    """
    rowids = [rid for rid, _, _ in vicini]
    seg = ",".join("?" * len(rowids))
    cur = d.conn.execute(
        f"SELECT rowid, uuid, project, ts, substr(content,1,400) AS snip, "
        f"content <> '' AS ha_testo"
        f"{', speaker' if r.speaker else ''} FROM messages "
        f"WHERE rowid IN ({seg})",
        rowids)
    per_rowid = {riga["rowid"]: dict(riga) for riga in cur}
    for pos, (rid, distanza, pezzo_vinto) in enumerate(vicini):   # l'ordine del knn è il rank
        riga = per_rowid.get(rid)
        if not riga:
            d.assenti.add(rid)
            continue
        u = riga["uuid"]
        if registro is not None and registro.get(rid) != u:
            d.uuid_diversi.add(rid)
            continue
        if _fuori_dai_filtri(riga, r):
            continue
        chiave = (d.name, u)
        r.vec_per_testo[i].append((distanza, pos, chiave))
        r.in_vec.add(chiave)
        if chiave not in r.per_chiave:
            r.per_chiave[chiave] = {"uuid": u, "project": riga["project"],
                                    "ts": riga["ts"], "rank": None,
                                    "snippet": (riga["snip"] or "")[:400],
                                    "db": d.name, "snapshot": d.snap}
            r.pezzo_di[chiave] = (rid, pezzo_vinto)


def _di_chi_parla(name: str, conn: sqlite3.Connection, speaker: str) -> tuple[Any, str | None]:
    """(i vettori di chi parla in memoria, o None; l'elenco dei suoi pezzi, o None). L'elenco serve solo se i vettori non ci
    sono ancora: rifarlo per ogni connessione nuova apriva due indici a ogni archivio, per poi non usarlo."""
    firma = getattr(conn, "_firma", None)
    chiave = (str(_DBS[name]), firma, speaker) if firma and name in _DBS else None
    vettori = semantica.vettori_ricordati(chiave) if chiave else None
    if vettori is not None:
        return vettori, None
    solo = semantica.pezzi_di_chi(conn, speaker)
    return (semantica.vettori_di_chi(conn, solo, chiave) if solo and chiave else None), solo


def riscalda_vettori(speaker: str = "human") -> None:
    """All'avvio, dopo il modello: i vettori delle parole del proprietario, negli archivi che una ricerca guarda da sé (i
    riservati no). Se no li legge dal disco la prima ricerca dopo ogni riavvio, e il suo tempo finisce prima degli archivi."""
    for name, idx in _ibrida_bersagli("", "")[0].items():
        if idx is None:
            continue
        try:
            vettori, _ = _di_chi_parla(name, _open_con_indice(name, idx), speaker)
            log.info("vettori di %s in %s: %s", speaker, name, "non in memoria" if vettori is None else f"{len(vettori[0])} pezzi")
        except Exception as exc:                        # noqa: BLE001 — thread di avvio
            log.warning("vettori di %s non scaldati: %s", name, exc)


def _ibrida_ramo_vettori(r: _Ibrida, d: _IbridaDb, i: int, blob: bytes) -> None:
    """② La lista vettoriale del testo `i` su questo DB."""
    try:
        vettori, solo = _di_chi_parla(d.name, d.conn, r.speaker) if r.speaker else (None, None)
        suoi = vettori is not None or bool(solo)
        # senza l'elenco, o con una finestra di date, molti vicini si scartano dopo: se ne chiedono di più
        tanti = (r.speaker and not suoi) or r.since or r.until
        quanti = r.quota * (10 if tanti else 3)
        if i == 0 and not suoi:
            d.insieme = semantica.knn_insieme(d.conn, r.blobs, topn=quanti, basta=r.budget.finito)
        if d.insieme is not None:
            vicini = d.insieme[i]
        else:
            vicini = (semantica.knn_in_memoria(vettori, blob, topn=quanti) if vettori is not None
                      else semantica.knn_pezzi(d.conn, blob, topn=quanti, solo=solo))
        rowids = [rid for rid, _, _ in vicini]
        registro = semantica.uuid_registrati(d.conn, rowids)
        d.registro_ok = d.registro_ok and registro is not None
        d.candidati.update(rowids)
        if rowids:
            _ibrida_accogli_vicini(r, d, i, vicini, registro)
        d.lette.add("senso")
    except sqlite3.DatabaseError as exc:
        # Prima il DB spariva intero (anche da `indici`) e la risposta era un falso
        # «non c'è». Ora resta la sua metà full-text, e lo si dice.
        d.vettori_ok = False
        if r.budget.finito():
            r.budget_finito_su(d.name)
        else:
            log.warning("indice di %s non interrogabile: %s", d.name, exc)
            r.saltati.append({"db": d.name, "ramo": "vettori", "motivo": str(exc)[:200]})


def _ibrida_meta(d: _IbridaDb, idx: Path) -> dict[str, Any]:
    """La voce di `indici[]` per questo DB: che indice è, e il verdetto sul suo registro."""
    m = d.scheda if d.vettori_ok or d.altro_spazio else {}
    if d.assenti or d.uuid_diversi:
        log.warning("indice di %s disallineato: %d rowid assenti, %d uuid diversi "
                    "su %d candidati", d.name, len(d.assenti), len(d.uuid_diversi),
                    len(d.candidati))
    return {"db": d.name, "indice": str(idx.name),
            "messaggi_indicizzati": m.get("messaggi", "?"),
            "perimetro": m.get("perimetro", "non dichiarato"),
            "modello": m.get("modello", "?"),
            "generato": m.get("generato", "?"),
            # campo IN PIÙ: gli altri non cambiano forma
            "verifica": ({"stato": f"non interrogato: {d.altro_spazio}"} if d.altro_spazio
                         else semantica.verdetto_registro(
                             d.registro_ok, candidati=len(d.candidati),
                             assenti=len(d.assenti), uuid_diversi=len(d.uuid_diversi)))}


_POCHE_PAROLE = "la domanda non ha parole utili"


def _ibrida_modo(r: _Ibrida, d: _IbridaDb, idx: Path | None) -> tuple[str, str]:
    """Come si è cercato in questo DB, e perché non in tutti e due i modi.

    Si ricava dalle liste lette davvero, non da ciò che il DB prometteva: un indice che c'è e
    non risponde vale «parole» come un indice che non c'è.
    """
    if d.lette == {"parole", "senso"}:
        return "ibrida", ""
    if "senso" in d.lette:
        return "senso", ("ramo full-text non utilizzabile (vedi `saltati`)" if r.gia_detto(d.name, "fts")
                         else _POCHE_PAROLE)
    if "parole" in d.lette:
        return "parole", ("senza indice per senso" if idx is None
                          else "vettori non interrogati (vedi `saltati`)")
    if not any(x["db"] == d.name and x["ramo"] in ("fts", "budget") for x in r.saltati):
        # LO ZERO CHE MENTE: niente vettori, e la domanda non fa una ricerca per parole. Qui non si
        # è guardato niente, e una lista vuota avrebbe l'aria di un «non c'è».
        r.saltati.append({"db": d.name, "ramo": "parole", "motivo":
                          f"non ho cercato: qui si può solo per parole, e {_POCHE_PAROLE}"})
    return "nessuno", "vedi `saltati`"


def _ibrida_modi(r: _Ibrida, perimetro: list[str]) -> dict[str, Any]:
    """`modo` (uno per la risposta) e `modi`: i DB del perimetro raggruppati per come si è cercato.
    Ogni DB sta in un gruppo solo, anche i saltati. A gruppi e non uno per DB: con 15 DB la stessa
    spiegazione si ripeteva dieci volte, e la paga chi legge.

    `modo` è quello dei DB in cui si è cercato, «mista» se non è lo stesso per tutti, «nessuno»
    se non si è cercato da nessuna parte.
    """
    gruppi: dict[tuple[str, str], list[str]] = {}
    for name in perimetro:
        gruppi.setdefault(r.modo_di.get(name, ("nessuno", "vedi `saltati`")), []).append(name)
    usati = {modo for modo, _ in gruppi} - {"nessuno"}
    return {"modo": "mista" if len(usati) > 1 else next(iter(usati), "nessuno"),
            "modi": [{"modo": modo, "db": nomi, **({"perche": perche} if perche else {})}
                     for (modo, perche), nomi in gruppi.items()]}


def _ibrida_raccogli(r: _Ibrida, name: str, idx: Path | None) -> None:
    """Le due liste di ogni testo su UN DB, dentro il budget. Senza indice c'è solo quella per
    parole: fino al 22/12/2026 un DB così non si guardava affatto."""
    conn = _ibrida_apri(r, name, idx)
    if conn is None:
        return
    r.connessioni[name] = conn
    r.budget.attacca(conn)
    d = _IbridaDb(name, conn, _snapshot(_DBS[name]))
    if idx is None:
        d.vettori_ok = False
    else:
        d.scheda = semantica.meta_indice(conn)
        d.altro_spazio = semantica.altro_spazio(d.scheda, semantica.impronta_in_uso())
    if d.altro_spazio:
        # Distanze fra due spazi diversi sono numeri senza senso, e non danno errore: di questo DB
        # resta la metà full-text, e la risposta lo dice.
        d.vettori_ok = False
        r.saltati.append({"db": name, "ramo": "vettori", "motivo": d.altro_spazio})
    _ibrida_leggi_liste(r, d)
    r.modo_di[name] = _ibrida_modo(r, d, idx)
    if idx is not None:
        r.meta_per_db.append(_ibrida_meta(d, idx))


def _ibrida_leggi_liste(r: _Ibrida, d: _IbridaDb) -> None:
    """Testo per testo: la lista per parole, poi (se i vettori ci sono) quella per senso."""
    name = d.name
    for i, testo in enumerate(r.testi):
        if i and r.budget.finito():
            # fra un testo e l'altro (le riformulazioni): ciò che c'è resta
            r.budget_finito_su(name, a_meta=True)
            if d.insieme is not None:       # i vicini degli altri testi ci sono già: restano poche righe da leggere per nome
                d.conn.set_progress_handler(None, 0)
                for j in range(i, len(r.testi)):
                    _ibrida_ramo_vettori(r, d, j, r.blobs[j])
                r.budget.attacca(d.conn)
            break
        _ibrida_ramo_fts(r, d, i, testo)
        if not d.vettori_ok:
            continue
        if r.budget.finito() and d.insieme is None:
            # a budget finito la ricerca dei vicini non parte nemmeno
            r.budget_finito_su(name, a_meta=True)
            break
        _ibrida_ramo_vettori(r, d, i, r.blobs[i])


def _ibrida_fondi(r: _Ibrida, peso_fts: float, k_rrf: int) -> list[_Chiave]:
    """③ La fusione: UNA sola, su tutte le liste di tutti i testi e di tutti i DB. Dentro
    ogni lista l'ordine è quello della misura (bm25 crescente, distanza crescente), a
    parità quello di arrivo."""
    liste: list[tuple[list[_Chiave], float]] = []
    for lf, lv in zip(r.fts_per_testo, r.vec_per_testo):
        liste.append(([c for _, _, c in sorted(lf, key=lambda x: (x[0], x[1]))], peso_fts))
        liste.append(([c for _, _, c in sorted(lv, key=lambda x: (x[0], x[1]))], 1.0))
    return semantica.fondi_rrf_liste(liste, k=k_rrf)


@dataclasses.dataclass
class _Scelta:
    """Le righe tenute dopo la fusione: al più `limit` testi diversi."""
    limit: int
    righe: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    scelti: list[_Chiave] = dataclasses.field(default_factory=list)
    tenute: dict[str, dict[str, Any]] = dataclasses.field(default_factory=dict)
    # i DB il cui testo non si è letto: le loro righe restano, le copie non si riconoscono
    guasti: dict[str, str] = dataclasses.field(default_factory=dict)

    def smaltisci(self, blocco: list[tuple[_Chiave, dict[str, Any]]],
                  connessioni: dict[str, sqlite3.Connection]) -> None:
        """Un blocco della fusione: le copie di un testo già tenuto si CONTANO sulla prima,
        gli altri entrano finché c'è posto."""
        testo_di = _testi_per_copie(blocco, connessioni, self.guasti)
        for chiave, riga in blocco:
            k = testo_di.get(chiave, "")
            if k and k in self.tenute:
                prima = self.tenute[k]
                prima["copie"] = prima.get("copie", 0) + 1
                if len(prima.setdefault("copie_uuid", [])) < 5:
                    prima["copie_uuid"].append(riga["uuid"])
                continue
            if len(self.righe) >= self.limit:
                continue
            if k:
                self.tenute[k] = riga
            self.righe.append(riga)
            self.scelti.append(chiave)


def _testi_e_azioni(conn: sqlite3.Connection, uuids: list[str]) -> Iterator[tuple[str, str, str]]:
    """(uuid, content, tools) delle righe date. Un DB delle prime versioni non ha `tools`: vale vuoto.
    Dal 22/12/2026 anche i DB senza indice entrano in search_ibrida, e uno così la faceva cadere
    tutta, risultati degli altri DB compresi."""
    seg = ",".join("?" * len(uuids))
    try:
        yield from conn.execute(f"SELECT uuid, content, tools FROM messages WHERE uuid IN ({seg})", uuids)
    except sqlite3.OperationalError as exc:
        if not fts._manca(exc, "tools"):
            raise
        yield from conn.execute(f"SELECT uuid, content, '' FROM messages WHERE uuid IN ({seg})", uuids)


def _testi_per_copie(blocco: list[tuple[_Chiave, dict[str, Any]]],
                     connessioni: dict[str, sqlite3.Connection],
                     guasti: dict[str, str]) -> dict[_Chiave, str]:
    """{riga: il suo testo, per riconoscere le copie}. Un DB che si guasta qui non porta via la
    risposta degli altri: le sue righe sono già state trovate, e il perché va in `guasti`."""
    testo_di: dict[_Chiave, str] = {}
    for name in {n for (n, _), _ in blocco}:
        uuids = [u for (n, u), _ in blocco if n == name]
        try:
            for u, c, s_ in _testi_e_azioni(connessioni[name], uuids):
                testo_di[(name, u)] = _chiave_di_testo(c, s_)
        except sqlite3.DatabaseError as exc:
            guasti[name] = str(exc)[:120]
    return testo_di


def _ibrida_scegli(r: _Ibrida, fusi: list[_Chiave], limit: int) -> _Scelta:
    """Dalla fusione alle righe: un uuid una volta sola, un testo una volta sola.

    Lo stesso uuid vive in più DB (bundle e fotografie): come in `search` (#272) si tiene
    la prima occorrenza nell'ordine della fusione, e gli altri DB vanno in `anche_in`. Con
    un DB solo non cambia niente.
    0.91.0: le COPIE DI TESTO. Lo stesso testo in più righe (un prompt incollato più volte,
    una routine che si ripete) occupava il 5% dei posti fra i primi 10 del banco grande: a
    chi legge la seconda copia non dà niente. Resta la prima nell'ordine della fusione, con
    `copie` (quante altre righe hanno lo stesso testo) e fino a 5 dei loro uuid in
    `copie_uuid`. Misurato: nDCG@10 con novità +0,006, meglio in 24 domande e peggio in
    nessuna.
    0.91.1: si scorre la fusione A BLOCCHI finché ci sono `limit` testi diversi (o la
    fusione finisce). La 0.91.0 guardava una riserva fissa di 2×limit: con 7 copie della
    stessa routine tornavano 3 righe su 5 chieste, mentre più in basso c'erano testi diversi.
    """
    scelta = _Scelta(limit)
    primo: dict[str, dict[str, Any]] = {}
    blocco: list[tuple[_Chiave, dict[str, Any]]] = []
    for chiave in fusi:
        name, u = chiave
        if u in primo:
            primo[u].setdefault("anche_in", []).append(name)
            continue
        riga = dict(r.per_chiave[chiave])
        riga["origine"] = ("entrambi" if chiave in r.in_fts and chiave in r.in_vec
                           else "fts" if chiave in r.in_fts else "vettori")
        primo[u] = riga
        # anche quando le righe ci sono già si continua: si contano le copie di quelle tenute
        blocco.append((chiave, riga))
        if len(blocco) >= limit:
            scelta.smaltisci(blocco, r.connessioni)
            blocco = []
            if len(scelta.righe) >= limit and r.budget.finito():
                # le righe ci sono: contare anche le ultime copie vorrebbe dire rileggere dal disco centinaia di testi
                # (13,7 s dopo la fine del tempo, 02/01/2027), e il proxy chiude a 60
                break
    if blocco:
        scelta.smaltisci(blocco, r.connessioni)
    for name, motivo in scelta.guasti.items():
        r.saltati.append({"db": name, "ramo": "copie", "motivo": f"testi non riletti: {motivo}"})
    return scelta


def _ibrida_passaggi(scelta: _Scelta, connessioni: dict[str, sqlite3.Connection],
                     termini: list[str], passaggio: int) -> None:
    """Il passo dove i termini sono più fitti, dal testo intero: lo snippet di FTS5 si
    ferma a 64 token, quello vettoriale ai primi 400 caratteri.

    0.90.1: il testo è `content` e, se è vuoto, `tools` — le righe di strumenti (i comandi,
    e le risposte di Neo alle domande cliccabili) hanno lì tutto il testo. Prima, col
    passaggio, il 21% delle righe del banco grande restava senza snippet; se anche `tools`
    è vuoto, la riga tiene lo snippet che aveva.
    """
    for name in {n for n, _ in scelta.scelti}:
        uuids = [u for n, u in scelta.scelti if n == name]
        testi_pieni = {u: (c or "").strip() or (s or "").strip()
                       for u, c, s in _testi_e_azioni(connessioni[name], uuids)}
        for riga in scelta.righe:
            if riga["db"] == name and testi_pieni.get(riga["uuid"]):
                riga["snippet"] = semantica.passaggio(testi_pieni[riga["uuid"]],
                                                      termini, passaggio)


def _grandezza(percorso: Path) -> int:
    try:
        return percorso.stat().st_size
    except OSError:             # tolto proprio adesso: lo dirà chi prova ad aprirlo
        return 0


def _ibrida_bersagli(db: str, ruoli: str) -> tuple[dict[str, Path | None], list[str]]:
    """({DB del perimetro: il suo indice, o None}, DB fuori perimetro).

    11/10/2026: i DB senza indice per senso non entravano nella ricerca, e prima non lo diceva
    nessuno: dal vivo `precedenti` cercava in 5 DB su 8, e il primario di claude.ai non c'era.
    Dal 22/12/2026 ci entrano, cercati per parole. Vengono dopo quelli con l'indice: se il budget
    finisce, si perde ciò che prima non si guardava, non ciò che si trovava già. E fra quelli con
    l'indice prima i più grandi: in ordine di nome, a tempo finito restava fuori il principale
    (02/01/2027, alla prima ricerca dopo un riavvio: sei archivi guardati su quattordici).
    """
    indici = _indici_disponibili()
    nel_perimetro, fuori_perimetro = _perimetro(db, ruoli)
    con = sorted((n for n in nel_perimetro if n in indici), key=lambda n: -_grandezza(indici[n]))
    senza = [n for n in nel_perimetro if n not in indici]
    return {n: indici.get(n) for n in con + senza}, fuori_perimetro


def _ibrida_risposta(r: _Ibrida, righe: list[dict[str, Any]], bersagli: dict[str, Path | None],
                     fuori_perimetro: list[str], parametri: dict[str, Any]) -> dict[str, Any]:
    """La forma della risposta: i campi delle perdite ci sono SOLO se c'è qualcosa da dire."""
    out: dict[str, Any] = {**_ibrida_modi(r, list(bersagli)), "righe": righe,
                           "indici": r.meta_per_db, "parametri": parametri}
    if r.saltati:
        out["saltati"] = r.saltati
        if any(x["ramo"] == "budget" for x in r.saltati):
            out["parziale"] = True
    if fuori_perimetro:
        out["fuori_perimetro"] = _fuori_per_ruolo(fuori_perimetro)
    senza_indice = [n for n, idx in bersagli.items() if idx is None]
    if senza_indice:
        out["senza_indice"] = senza_indice
    return out


@_serializzata
def search_ibrida(query: str, db: str = "", limit: int = 20, *,
                  query_fts: str = "", since: str = "", until: str = "",
                  campi: str = "tutto", speaker: str = "",
                  riformulazioni: list[str] | None = None,
                  k_rrf: int = semantica.RRF_K,
                  peso_fts: float = semantica.RRF_PESO_FTS,
                  snippet_tokens: int = 64, passaggio: int = 0,
                  ruoli: str = "") -> dict[str, Any]:
    """Ricerca ibrida FTS5 + vettoriale con fusione RRF pesata.

    Ritorna {modo, modi, righe, indici, parametri}: le righe come `search`, più `origine`
    ('fts' | 'vettori' | 'entrambi') per ciascuna — chi legge deve poter vedere
    *quale* dei due l'ha trovata, altrimenti il guadagno resta invisibile.

    Con `riformulazioni` ogni testo (la domanda e le sue riformulazioni) porta
    le sue due liste, e la fusione è UNA sola su tutte: stesso `limit`, niente
    righe in più — il guadagno si misura a parità di risultati (vedi
    `semantica.testi_della_ricerca`).

    I passi, ognuno nella sua funzione: ① e ② le due liste di ogni testo su ogni DB
    (`_ibrida_raccogli`), ③ la fusione (`_ibrida_fondi`), poi la scelta delle righe senza
    doppioni (`_ibrida_scegli`) e lo snippet.
    """
    # un valore sbagliato si dice prima di tutto (anche lo speaker: il ramo vettoriale
    # lo usa da sé, senza passare da FTS)
    fts.valida_filtri(speaker=speaker, campi=campi)
    testi = semantica.testi_della_ricerca(query, riformulazioni)
    if not 0 <= passaggio <= semantica.PASSAGGIO_MAX:
        raise ValueError(f"passaggio={passaggio}: da 0 (spento) a {semantica.PASSAGGIO_MAX} "
                         "parole. Una finestra più larga è il messaggio intero: per quello "
                         "c'è get_context.")
    limit = _limite(limit)
    model_dir = Path(get_settings().archive_model_dir)
    bersagli, fuori_perimetro = _ibrida_bersagli(db, ruoli)
    # Due cause diverse. Nessun indice nel perimetro: si cerca per parole, lo si dice, e il
    # modello non serve. Un indice c'è e il modello no: è un guasto, e SemanticaNonPronta sale.
    # PRIMA del budget, in una riga sua: il tempo del modello (il primo caricamento è lento) non
    # si toglie alle ricerche.
    con_vettori = any(bersagli.values())
    blobs = [semantica.embed_query(t, model_dir) for t in testi] if con_vettori else []
    r = _Ibrida(
        testi=testi, blobs=blobs,
        quota=max(limit, CANDIDATI_MIN), budget=_Budget(BUDGET_IBRIDA_S),
        query_fts=query_fts, since=since, until=until, campi=campi, speaker=speaker,
        snippet_tokens=snippet_tokens)
    try:
        for name, idx in bersagli.items():
            if r.budget.finito():
                r.saltati.append(r.budget.saltato(name))
                continue
            _ibrida_raccogli(r, name, idx)
    finally:
        # la connessione è quella persistente del thread: un handler scaduto
        # interromperebbe le ricerche dopo
        for c in r.connessioni.values():
            c.set_progress_handler(None, 0)
    k_rrf = _entro(k_rrf, 1, 1000)
    scelta = _ibrida_scegli(r, _ibrida_fondi(r, peso_fts, k_rrf), limit)
    _ibrida_decora(r, scelta, passaggio)
    return _ibrida_risposta(
        r, scelta.righe, bersagli, fuori_perimetro,
        {"k_rrf": k_rrf, "peso_fts": peso_fts,
         "modello": semantica.MODELLO_ATTESO if con_vettori else None,
         "testi": len(testi), "snippet_tokens": snippet_tokens, "passaggio": passaggio})

# P4 (05/10/2026): per una riga trovata «per senso» lo snippet era l'inizio del messaggio,
# anche quando il pezzo che aveva colpito stava migliaia di caratteri più in là. L'indice
# sa quale pezzo ha vinto (rowid del chunk − `primo_chunk` del registro): lo snippet si
# prende da quella finestra, con i termini della domanda se ci sono. Solo se il testo è
# ancora quello indicizzato (impronta): se è cambiato, la finestra non è più affidabile e
# resta l'inizio. La riga dice quale pezzo con `pezzo` (0 = il primo).
_SNIPPET_PAROLE = 60


def _ibrida_decora(r: Any, scelta: Any, passaggio: int) -> None:
    """Ciò che si aggiunge alle righe GIÀ scelte: la finestra di testo e chi parla.

    Sono decorazioni: se un DB si blocca proprio qui, le sue righe restano nella risposta (sono
    già state trovate e ordinate) e la risposta lo DICE in `saltati`, ramo «decorazione». Prima
    l'errore veniva inghiottito un piano più giù come «questo DB non ha le colonne», e una riga
    arrivava senza `speaker` e `voice` senza che niente lo dicesse (04/12/2026; la forma è di chi
    ha riletto la cura di fts.py: una nota, non un errore che butta la risposta)."""
    # Un DB alla volta, così la nota dice DOVE manca la decorazione e gli altri DB la ricevono
    # lo stesso (le due funzioni scorrono i DB di ciò che ricevono: gliene si dà uno).
    for name in sorted({riga["db"] for riga in scelta.righe}):
        sue = [x for x in scelta.righe if x["db"] == name]
        try:
            if passaggio:
                _ibrida_passaggi(_Scelta(limit=scelta.limit, righe=sue,
                                         scelti=[(n, u) for n, u in scelta.scelti if n == name]),
                                 r.connessioni, r.termini, passaggio)
            else:
                _snippet_dal_pezzo(sue, r.connessioni, r.pezzo_di, r.termini)
        except sqlite3.DatabaseError as exc:
            r.saltati.append({"db": name, "ramo": "decorazione",
                              "motivo": f"finestra di testo non letta: {str(exc)[:120]}"})
        try:
            _chi_parla(r.connessioni[name], sue)
        except sqlite3.DatabaseError as exc:
            r.saltati.append({"db": name, "ramo": "decorazione",
                              "motivo": f"chi parla (speaker, voice) non letto: {str(exc)[:120]}"})


def _testo_del_pezzo(voce: tuple[int, str] | None, testo: str | None, pezzo: int) -> tuple[int, str]:
    """(che pezzo è del messaggio, il suo testo), o un testo vuoto se non ci si può fidare: manca nel
    registro, il messaggio è cambiato dopo l'indice, o il registro nomina un pezzo che il testo non ha."""
    if voce is None or testo is None or semantica.impronta_testo(testo) != voce[1]:
        return 0, ""
    k = pezzo - voce[0]
    if not 0 <= k < semantica.CHUNK_MAX:
        return k, ""
    del_pezzo = semantica.finestra_del_pezzo(testo, k)
    return k, del_pezzo if del_pezzo.strip() else ""


def _snippet_dal_pezzo(righe: list[dict[str, Any]], connessioni: dict[str, sqlite3.Connection],
                       pezzo_di: dict[tuple[str, str], tuple[int, int]],
                       termini: list[str]) -> None:
    per_db: dict[str, list[dict[str, Any]]] = {}
    for r in righe:
        if (r["db"], r["uuid"]) in pezzo_di:
            per_db.setdefault(r["db"], []).append(r)
    for name, lista in per_db.items():
        conn = connessioni[name]
        rowids = [pezzo_di[(name, r["uuid"])][0] for r in lista]
        registro = semantica.registro_pezzi(conn, rowids)
        if not registro:
            continue
        seg = ",".join("?" * len(rowids))
        try:
            testi = {rid: semantica.testo_indicizzabile(c, a, t) for rid, c, a, t in conn.execute(
                f"SELECT rowid, content, attachments, tools FROM messages WHERE rowid IN ({seg}) AND "
                "coalesce(length(content), 0) + coalesce(length(attachments), 0) + coalesce(length(tools), 0) <= ?",
                [*rowids, semantica.TESTO_ENORME])}
        except sqlite3.OperationalError as exc:     # DB v1: niente attachments/tools
            if not fts._manca(exc, "attachments", "tools"):
                raise
            testi = {rid: semantica.testo_indicizzabile(c, None, None) for rid, c in conn.execute(
                f"SELECT rowid, content FROM messages WHERE rowid IN ({seg}) AND coalesce(length(content), 0) <= ?",
                [*rowids, semantica.TESTO_ENORME])}
        for r in lista:
            rid, pezzo = pezzo_di[(name, r["uuid"])]
            k, del_pezzo = _testo_del_pezzo(registro.get(rid), testi.get(rid), pezzo)
            if not del_pezzo:
                continue
            finestra = semantica.passaggio(del_pezzo, set(termini), _SNIPPET_PAROLE)
            r["snippet"] = ("…" if k > 0 and not finestra.startswith("…") else "") + finestra
            r["pezzo"] = k


def _conta_in_un_db(name: str, query: str, budget: _Budget, per_db: dict[str, int],
                    warnings: list[str], saltati: list[dict[str, str]], *, raw: bool,
                    **filtri: Any) -> None:
    """Il conto di UN database del perimetro: il numero in `per_db`, oppure il perché in `saltati`."""
    if budget.finito():
        saltati.append(budget.saltato(name))
        return
    try:
        conn = _open(name)
    except KeyError:
        saltati.append({"db": name, "ramo": "db", "motivo": "non più nel registro"})
        return
    except ArchivioSporco as exc:
        _nota_sporco(name, exc, saltati)
        return
    try:
        with budget.su(conn):
            per_db[name] = fts.count_conn(conn, query, raw=raw, **filtri)
            # canary: se un termine è collassato sul suo prefisso (`C++`→`C`), il
            # numero appena letto è un falso positivo — dillo, non lasciarlo muto.
            if not raw:
                warnings.extend(
                    f"[{name}] {w}" for w in fts.collapse_warnings_conn(conn, query))
    except sqlite3.DatabaseError as exc:
        per_db.pop(name, None)
        if budget.finito():
            saltati.append(budget.saltato(name))
        else:
            log.warning("DB %s schema error: %s", name, exc)
            saltati.append({"db": name, "ramo": "fts", "motivo": str(exc)[:200]})
    finally:
        conn.close()


def _aggiungi_anche_fuori(out: dict[str, Any], fuori: list[str], query: str, budget: _Budget, *,
                          raw: bool, **filtri: Any) -> None:
    """L'avviso di P1: i match nei DB fuori dal perimetro, e quelli che non si sono potuti contare.
    Di ognuno dei non contati si dice il PERCHÉ (`anche_fuori_perche`, dal 30/11/2026): un nome
    solo non diceva se bastava rilanciare (il tempo era finito) o se quel DB non si legge."""
    # un DB dal ruolo illeggibile non si conta (potrebbe essere riservato): si dichiara
    illeggibili = [n for n in fuori if _ruolo(n) == RUOLO_ILLEGGIBILE]
    out["anche_fuori"], non_contati = _conta_fuori(
        [n for n in fuori if _ruolo(n) not in ("riservato", RUOLO_ILLEGGIBILE)], query, budget,
        raw=raw, **filtri)
    perche = dict(non_contati)
    perche.update((n, _FUORI_RUOLO_ILLEGGIBILE) for n in illeggibili)
    if perche:
        out["anche_fuori_non_contati"] = list(perche)
        out["anche_fuori_perche"] = perche


@_serializzata
def count(query: str, db: str = "", *, raw: bool = False, since: str = "",
          until: str = "", project: str = "", speaker: str = "",
          voice: str = "", campi: str = "tutto", ruoli: str = "") -> dict[str, Any]:
    """Numero di match per DB e totale (non limitato) — abilita frequenze e
    prevalenze, impossibili con la sola `search` limitata.

    P1: senza `db` conta nel perimetro dei `ruoli` e, col perimetro di default, mette in
    `anche_fuori` i match nelle fotografie e nei riscontri ({db: n}, solo i non zero):
    «0 sui primari» non deve sembrare «0 ovunque». Il riservato non si conta."""
    fts.valida_filtri(speaker=speaker, voice=voice, campi=campi)
    _maybe_reload()
    per_db: dict[str, int] = {}
    warnings: list[str] = []
    # S3 (05/10): un DB che non si legge non è uno zero. Prima finiva solo nel log, e il
    # totale sembrava completo.
    saltati: list[dict[str, str]] = []
    dentro, fuori = _perimetro(db, ruoli)
    budget = _Budget(BUDGET_S)
    filtri = {"since": since, "until": until, "project": project, "speaker": speaker,
              "voice": voice, "campi": campi}
    for name in dentro:
        _conta_in_un_db(name, query, budget, per_db, warnings, saltati, raw=raw, **filtri)
    out: dict[str, Any] = {"total": sum(per_db.values()), "per_db": per_db}
    if fuori and not str(ruoli or "").strip():
        _aggiungi_anche_fuori(out, fuori, query, budget, raw=raw, **filtri)
    if warnings:
        out["warnings"] = warnings
    if saltati:
        out["saltati"] = saltati
        out["parziale"] = True
    return out


_FUORI_SPARITO = "non più nel registro (tolto o rinominato mentre si contava)"
_FUORI_RUOLO_ILLEGGIBILE = ("il suo ruolo non si è potuto leggere (potrebbe essere riservato): "
                            "non si conta finché non si legge")


def _conta_fuori(nomi: list[str], query: str, budget: _Budget,
                 **filtri: Any) -> tuple[dict[str, int], dict[str, str]]:
    """I match nei DB rimasti fuori dal perimetro, solo i non zero (l'avviso di P1), col
    tempo che resta del budget. Ritorna anche i DB NON contati, ognuno col suo perché (il
    tempo finito, non si legge): prima un DB illeggibile spariva in silenzio, e il suo zero
    sembrava vero; poi usciva il nome senza il motivo."""
    trovati: dict[str, int] = {}
    non_contati: dict[str, str] = {}
    for name in nomi:
        if budget.finito():
            non_contati[name] = budget.saltato(name)["motivo"]
            continue
        try:
            conn = _open(name)
        except KeyError:
            non_contati[name] = _FUORI_SPARITO      # sparito a metà: non contato, e lo si dice
            continue
        except ArchivioSporco as exc:
            _nota_sporco(name, exc)
            non_contati[name] = _MOTIVO_SPORCO
            continue
        try:
            with budget.su(conn):
                n = fts.count_conn(conn, query, **filtri)
        except sqlite3.DatabaseError as exc:
            # la stessa distinzione di `_conta_in_un_db`: interrotto dal budget, o non si legge
            non_contati[name] = (budget.saltato(name, a_meta=True)["motivo"] if budget.finito()
                                 else f"non si legge: {str(exc)[:200]}")
            continue
        finally:
            conn.close()
        if n:
            trovati[name] = n
    return trovati, non_contati


def check_term(term: str, db: str = "", *, ruoli: str = "") -> dict[str, Any]:
    """Diagnostica il COLLASSO di un termine con caratteri speciali (`C++`, `C#`,
    `g++`, `.NET`, `F#`) — il canary di setaccio esposto come tool. Per ogni DB
    confronta count(term) con count(prefisso-alfanumerico): se coincidono, per
    quell'indice `term` == `prefix` e i risultati sono falsi positivi (la causa del
    falso ricordo dell'11/07). Chiede all'INDICE, non alla doc; si auto-tara sui DB
    ricostruiti con tokenchars (lì i conteggi divergono → collapsed=False)."""
    _maybe_reload()
    cands = fts.collapse_candidates(term)
    prefix = cands[0][1] if cands else ""
    per_db: dict[str, Any] = {}
    saltati: list[dict[str, str]] = []
    budget = _Budget(BUDGET_S)
    dentro, fuori = _perimetro(db, ruoli)
    # un file che non si legge resta fuori dal perimetro: senza questa riga spariva dalla diagnosi
    saltati += [{"db": n, "ramo": "db", "motivo": _FUORI_RUOLO_ILLEGGIBILE}
                for n in fuori if _ruolo(n) == RUOLO_ILLEGGIBILE]
    for name in dentro:
        if budget.finito():
            saltati.append(budget.saltato(name))
            continue
        try:
            conn = _open(name)
        except KeyError:
            saltati.append({"db": name, "ramo": "db", "motivo": "non più nel registro"})
            continue
        except ArchivioSporco as exc:
            _nota_sporco(name, exc, saltati)
            continue
        try:
            with budget.su(conn):
                n_term = fts.count_conn(conn, term)
                n_pref = fts.count_conn(conn, prefix) if prefix else n_term
            per_db[name] = {
                "count_term": n_term,
                "count_prefix": n_pref if prefix else None,
                "collapsed": bool(prefix and n_pref > 0 and n_term == n_pref),
            }
        except (sqlite3.DatabaseError, FtsSyntaxError) as exc:
            if budget.finito():
                saltati.append(budget.saltato(name))
            else:
                log.warning("DB %s check_term error: %s", name, exc)
                saltati.append({"db": name, "ramo": "fts", "motivo": str(exc)[:200]})
        finally:
            conn.close()
    out: dict[str, Any] = {"term": term, "prefix": prefix or None, "per_db": per_db}
    if saltati:
        out["saltati"] = saltati
        out["parziale"] = True
    return out


# Quanto testo può portare una risposta sola: duemila righe intere sono centinaia di MB, che nessun client legge e che
# il servizio terrebbe in memoria anche come risposta, oltre che come righe.
RISPOSTA_MAX_CARATTERI = 4_000_000


def _entro_la_risposta(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Oltre il tetto le righe restano, senza testo, e lo dicono: chi legge sa quali sono e come chiederle."""
    usati = 0
    for r in rows:
        for campo in ("content", "tools"):
            c = r.get(campo) or ""
            if c and not usati and len(c) > RISPOSTA_MAX_CARATTERI:
                usati = RISPOSTA_MAX_CARATTERI      # una riga sola oltre il tetto: il suo inizio, non solo l'avviso
                r[campo] = c[:usati] + f" …‹troncato: {usati} di {len(c)} char, il massimo di una risposta›"
            elif c and usati + len(c) > RISPOSTA_MAX_CARATTERI:
                r[campo] = (f"…‹non riportato: {len(c)} char, e la risposta è già a {usati}. Chiedi meno righe "
                            "(limit), o tronca con max_chars›")
            else:
                usati += len(c)
    return rows


def _tronca_righe(rows: list[dict[str, Any]], max_chars: int) -> list[dict[str, Any]]:
    # ── issue #268: sui messaggi-hub (workfile incollati da centinaia di KB) il
    # payload pieno uccideva la connessione MCP proprio dove il contesto serve
    # di più. Il troncamento è PER RIGA e dichiarato nel testo stesso: chi legge
    # sa che manca qualcosa e come chiedere la riga intera. Vale anche per `tools`
    # (26/09): l'output di un comando è spesso la riga più lunga della finestra.
    if max_chars and max_chars > 0:
        for r in rows:
            for campo in ("content", "tools"):
                c = r.get(campo) or ""
                if len(c) > max_chars:
                    r[campo] = (c[:max_chars]
                                + f" …‹troncato: {max_chars} di {len(c)} char — "
                                  f"riga piena con max_chars=0›")
    return _entro_la_risposta(rows)


def _con_azioni(conn: sqlite3.Connection, rows: list[dict[str, Any]]) -> None:
    """Alle righe SENZA testo aggiunge `tools` — le azioni che sono il loro contenuto.

    Un tool_use dell'assistente o l'output di un comando hanno `content=''`: la riga
    arrivava vuota, e una sessione Claude Code letta da qui aveva buchi proprio dove
    lavorava (misurato il 26/09/2026). Il campo compare solo dove il testo manca: sulle
    righe col testo il payload resta quello di prima. Un DB senza la colonna (v1) non
    ha azioni da mostrare, e resta com'era."""
    vuote = [r["uuid"] for r in rows if not (r.get("content") or "").strip()]
    if not vuote:
        return
    try:
        azioni = dict(conn.execute(
            "SELECT uuid, tools FROM messages WHERE uuid IN (%s) AND tools <> ''"
            % ",".join("?" * len(vuote)), vuote).fetchall())
    except sqlite3.OperationalError as exc:
        if not fts._manca(exc, "tools"):
            raise                 # bloccato o rotto: non è «questo DB non ha le azioni» (04/12/2026)
        return                    # DB v1: niente colonna `tools`
    for r in rows:
        if r["uuid"] in azioni:
            r["tools"] = azioni[r["uuid"]]


def _chi_parla(conn: sqlite3.Connection, rows: list[dict[str, Any]]) -> None:
    """Aggiunge `speaker` e `voice` alle righe che li hanno (P5, 11/10/2026).

    La regola 3 del server dice «una citazione non è un fatto finché non sai chi parla»,
    ma le righe di search, search_ibrida e get_context non lo dicevano: per saperlo si
    rifaceva la ricerca con `speaker='human'`. Un campo vuoto (riga mai classificata) non
    si scrive, e un DB v1 senza le colonne resta com'era: niente valore inventato."""
    uuids = list({r["uuid"] for r in rows if r.get("uuid")})
    if not uuids:
        return
    try:
        voci = {r[0]: (r[1], r[2]) for r in conn.execute(
            "SELECT uuid, speaker, voice FROM messages WHERE uuid IN (%s)"
            % ",".join("?" * len(uuids)), uuids)}
    except sqlite3.OperationalError as exc:
        if not fts._manca(exc, "speaker", "voice"):
            # Un DB bloccato non è un DB senza le colonne: tacere qui toglieva `speaker` e `voice`
            # da righe che li hanno, e la regola 3 del server («sapere chi parla») restava senza
            # il dato e senza saperlo. Chi chiama salta il DB o lo dichiara (04/12/2026).
            raise
        return                    # DB v1: niente colonne speaker/voice
    for r in rows:
        speaker, voice = voci.get(r.get("uuid"), ("", ""))
        if speaker:
            r["speaker"] = speaker
        if voice:
            r["voice"] = voice


def get_context(uuid: str, db: str = "", *, before: int = 3,
                after: int = 3, max_chars: int = 0) -> list[dict[str, Any]]:
    """I messaggi attorno a uno `uuid` col contenuto PIENO — supera il
    troncamento dello snippet di search. Cerca nel DB indicato, o negli archivi aperti (H108)."""
    before, after = _entro(before, 0, CONTESTO_MASSIMO), _entro(after, 0, CONTESTO_MASSIMO)
    _maybe_reload()
    chiusi = _chiusi_senza_nome(db)      # H108: senza nome, solo gli archivi aperti
    for name in _da_navigare(db):
        try:
            conn = _open(name)
        except KeyError:
            continue
        except ArchivioSporco as exc:
            _nota_sporco(name, exc)
            continue
        try:
            ctx = fts.context_conn(conn, uuid, before=before, after=after)
            if ctx:
                _con_azioni(conn, ctx)
                _chi_parla(conn, ctx)
                snap = _snapshot(_DBS[name])
                for r in ctx:
                    r["db"] = name
                    r["snapshot"] = snap
                return _tronca_righe(ctx, max_chars)
        except sqlite3.DatabaseError as exc:
            # DatabaseError e non OperationalError: «file is not a database» e «malformed» sono
            # l'altra sottoclasse, e un file rotto nella cartella rompeva il tool per tutti
            log.warning("DB %s non letto: %s", name, exc)
            _nota_sporco(name, exc, motivo=f"non letto: {str(exc)[:120]}")
        finally:
            conn.close()
    _solleva_se_sporco()
    _solleva_se_non_cercato(chiusi, f"l'uuid '{uuid}'")
    return []


def get_conversation(uuid: str, db: str = "", *, limit: int = 200,
                     max_chars: int = 0) -> list[dict[str, Any]]:
    """Il thread INTERO che contiene `uuid` (camminando parent_uuid), col contenuto
    pieno. Cerca nel DB indicato, o negli archivi aperti (H108)."""
    limit = _entro(limit, 1, LETTURA_MASSIMO)
    _maybe_reload()
    chiusi = _chiusi_senza_nome(db)      # H108: senza nome, solo gli archivi aperti
    for name in _da_navigare(db):
        try:
            conn = _open(name)
        except KeyError:
            continue
        except ArchivioSporco as exc:
            _nota_sporco(name, exc)
            continue
        try:
            conv = fts.conversation_conn(conn, uuid, limit=limit)
            if conv:
                _con_azioni(conn, conv)
                _chi_parla(conn, conv)
                snap = _snapshot(_DBS[name])
                for r in conv:
                    r["db"] = name
                    r["snapshot"] = snap
                return _tronca_righe(conv, max_chars)
        except sqlite3.DatabaseError as exc:
            # DatabaseError e non OperationalError: «file is not a database» e «malformed» sono
            # l'altra sottoclasse, e un file rotto nella cartella rompeva il tool per tutti
            log.warning("DB %s non letto: %s", name, exc)
            _nota_sporco(name, exc, motivo=f"non letto: {str(exc)[:120]}")
        finally:
            conn.close()
    _solleva_se_sporco()
    _solleva_se_non_cercato(chiusi, f"l'uuid '{uuid}'")
    return []


# ── P5 (11/10/2026): N messaggi in UNA chiamata ──────────────────────────────────
# Dopo una ricerca, leggere i testi pieni di dieci risultati costava dieci get_context
# (1+N giri, e ognuno porta anche i vicini). get_many prende gli uuid già trovati e
# restituisce le righe intere, nell'ordine chiesto, e dice quali non ha trovato.
GET_MANY_MASSIMO = 50
_ORDINE_RUOLI = {r: i for i, r in enumerate(("primario", RUOLO_NON_DICHIARATO,
                                              "fotografia", "riscontro", "riservato"))}


def _get_many_voluti(uuids: list[str]) -> list[str]:
    """Gli uuid chiesti, ripuliti e senza doppioni, nell'ordine; nessuno o troppi è un errore."""
    voluti = list(dict.fromkeys(str(u).strip() for u in (uuids or []) if str(u).strip()))
    if not voluti:
        raise ValueError("get_many vuole almeno un uuid: quelli tornati da search o "
                         "search_ibrida.")
    if len(voluti) > GET_MANY_MASSIMO:
        raise ValueError(f"get_many legge al massimo {GET_MANY_MASSIMO} uuid per chiamata "
                         f"(ne sono arrivati {len(voluti)}): dividili in più chiamate.")
    return voluti


def _get_many_ordine(db: str) -> list[str]:
    """I DB in cui guardare: quello nominato, oppure gli archivi aperti, prima i primari
    (H108: senza nome non i riservati né quelli dal ruolo illeggibile)."""
    if db:
        return _targets(db)
    return sorted(_da_navigare(""), key=lambda n: _ORDINE_RUOLI.get(_ruolo(n), len(_ORDINE_RUOLI)))


def _get_many_leggi(conn: sqlite3.Connection, name: str, voluti: list[str],
                    trovate: dict[str, dict[str, Any]]) -> None:
    """Le righe di `voluti` che stanno in questo DB: le nuove entrano in `trovate` con le loro
    azioni, chi parla e lo snapshot; quelle già trovate altrove annotano `anche_in`."""
    righe = [dict(r) for r in conn.execute(
        "SELECT uuid, project, ts, content FROM messages WHERE uuid IN (%s)"
        % ",".join("?" * len(voluti)), voluti)]
    nuove = []
    for r in righe:
        if r["uuid"] in trovate:
            trovate[r["uuid"]].setdefault("anche_in", []).append(name)
        else:
            nuove.append(r)
    if nuove:
        _con_azioni(conn, nuove)
        _chi_parla(conn, nuove)
        snap = _snapshot(_DBS[name])
        for r in nuove:
            r["db"] = name
            r["snapshot"] = snap
            trovate[r["uuid"]] = r


def get_many(uuids: list[str], db: str = "", *, max_chars: int = 0) -> dict[str, Any]:
    """Le righe intere di più uuid: {righe, mancanti}. Come get_context guarda, senza un nome,
    negli archivi aperti, prima i primari; lo stesso uuid in più DB torna una volta, con gli
    altri in `anche_in`. Se qualcosa manca e ci sono archivi non guardati: `non_cercati`."""
    voluti = _get_many_voluti(uuids)
    _maybe_reload()
    chiusi = _chiusi_senza_nome(db)
    ordine = _get_many_ordine(db)
    trovate: dict[str, dict[str, Any]] = {}
    for name in ordine:
        try:
            conn = _open(name)
        except KeyError:
            continue
        except ArchivioSporco as exc:
            _nota_sporco(name, exc)
            continue
        try:
            _get_many_leggi(conn, name, voluti, trovate)
        except sqlite3.DatabaseError as exc:
            # DatabaseError e non OperationalError: «file is not a database» e «malformed» sono
            # l'altra sottoclasse, e un file rotto nella cartella rompeva il tool per tutti
            log.warning("DB %s non letto: %s", name, exc)
            _nota_sporco(name, exc, motivo=f"non letto: {str(exc)[:120]}")
        finally:
            conn.close()
    righe = [trovate[u] for u in voluti if u in trovate]
    esito = {"righe": _tronca_righe(righe, max_chars),
             "mancanti": [u for u in voluti if u not in trovate]}
    non_letti = getattr(_LOCALE, "sporchi", None) or {}
    if esito["mancanti"] and non_letti:
        # «mancante» qui può voler dire «sta in un DB che non ho potuto leggere»
        esito["saltati"] = [{"db": n, "ramo": "db", "motivo": m} for n, (_, m) in non_letti.items()]
    if esito["mancanti"] and chiusi:
        # «mancante» non è «non c'è» se qualche archivio non è stato guardato (H108)
        esito["non_cercati"] = {"db": chiusi, "perche": "riservati o dal ruolo illeggibile: si "
                                "aprono solo nominandoli con db_name"}
    return esito


# ── P5 (11/10/2026): «l'hai già detto?» (#281) ─────────────────────────────────────
# L'archivio sa cose che il proprietario non ricorda di sapere: un piano rifatto da capo a
# settembre era già scritto a maggio. `precedenti` cerca per senso le SUE parole su un
# tema, fino a qualche giorno fa (il filone di oggi non è un precedente), e le raggruppa
# per chat/progetto. Il personale resta fuori perché il perimetro di default (P1) non
# tocca il riservato. Non tiene il semaforo: lo prende search_ibrida.
PRECEDENTI_GIORNI = 7
PRECEDENTI_GIORNI_MASSIMO = 36500


def _fino_a_dei_precedenti(giorni: int) -> str:
    """Il limite superiore per `until`: la fine del giorno di `giorni` giorni fa; vuoto se giorni è 0."""
    fino_a = ""
    if giorni:
        giorno = (datetime.datetime.now(datetime.timezone.utc).date()
                  - datetime.timedelta(days=giorni))
        # `until` è lessicografico: col solo giorno quel giorno resterebbe fuori
        fino_a = f"{giorno.isoformat()}T23:59:59.999999Z"
    return fino_a


def _gruppi_per_progetto(righe: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Le righe trovate, raggruppate per `project`: quante, in quali DB, dalla prima all'ultima data."""
    gruppi: dict[str, dict[str, Any]] = {}
    for r in righe:
        progetto = r.get("project") or ""
        g = gruppi.setdefault(progetto, {"project": progetto, "db": [], "n": 0,
                                         "primo_ts": "", "ultimo_ts": "", "righe": []})
        g["n"] += 1
        if r["db"] not in g["db"]:
            g["db"].append(r["db"])
        ts = r.get("ts") or ""
        if ts and (not g["primo_ts"] or ts < g["primo_ts"]):
            g["primo_ts"] = ts
        if ts > g["ultimo_ts"]:
            g["ultimo_ts"] = ts
        g["righe"].append({k: r[k] for k in ("uuid", "db", "ts", "snippet", "origine",
                                              "voice", "anche_in") if k in r})
    return list(gruppi.values())


def _nota_dei_precedenti(trovato: dict[str, Any]) -> str:
    """Che cosa dire quando non si è trovato niente o non si è cercato per senso ovunque."""
    note = []
    if trovato.get("modo") == "nessuno":
        note.append("Non ho cercato in nessun DB: il perché è in `saltati`.")
    elif not trovato["righe"]:
        note.append("Nessun precedente nel perimetro: zero non prova un'assenza. Prova "
                    "altre parole (riformulazioni), `search` col lessico, o giorni=0.")
    solo_parole = [n for m in trovato.get("modi", []) if m["modo"] == "parole" for n in m["db"]]
    if solo_parole:
        note.append(f"{len(solo_parole)} DB del perimetro cercati solo per parole, non per senso "
                    "(`modi`): lì prova anche le parole che avrebbe usato il proprietario.")
    return " ".join(note)


def precedenti(tema: str, db: str = "", limit: int = 30, *,
               giorni: int = PRECEDENTI_GIORNI, riformulazioni: list[str] | None = None,
               ruoli: str = "") -> dict[str, Any]:
    """`search_ibrida(speaker='human', until=oggi-giorni)` raggruppata per `project`."""
    giorni = int(giorni)
    if not 0 <= giorni <= PRECEDENTI_GIORNI_MASSIMO:
        raise ValueError(f"giorni={giorni}: da 0 (fino a oggi) a {PRECEDENTI_GIORNI_MASSIMO}.")
    fino_a = _fino_a_dei_precedenti(giorni)
    trovato = search_ibrida(tema, db, limit, speaker="human", until=fino_a,
                            riformulazioni=riformulazioni, ruoli=ruoli)
    out: dict[str, Any] = {"tema": tema, "fino_a": fino_a,
                           "modo": trovato.get("modo"), "modi": trovato.get("modi", []),
                           "gruppi": _gruppi_per_progetto(trovato["righe"]),
                           "righe_totali": len(trovato["righe"]),
                           "indici": trovato.get("indici", []),
                           "parametri": trovato.get("parametri", {})}
    for chiave in ("saltati", "fuori_perimetro", "senza_indice", "parziale"):
        if trovato.get(chiave):
            out[chiave] = trovato[chiave]
    nota = _nota_dei_precedenti(trovato)
    if nota:
        out["nota"] = nota
    return out


# ── P19 (11/10/2026): cosa è cambiato fra due fotografie dello stesso archivio ────────
# Un export claude.ai è una FOTOGRAFIA dell'account: due export di date diverse dicono cosa
# l'account ha perso (chat cancellate), guadagnato o riscritto. Prima si ricavava a mano;
# i canarini del 07/09 (`bot1777`, `How to use Claude`: presenti nel 080726, a zero nel
# 290826) erano saltati fuori per caso. Il confronto è per `uuid`, che negli export claude.ai
# è stabile; in un export fatto con un altro strumento e nei workfile no, e lì il delta direbbe «tutto sparito, tutto
# nuovo»: per questo si misura quanti uuid i due DB condividono e lo si dichiara.
DELTA_ESEMPI = 20
DELTA_ESEMPI_MASSIMO = 200
DELTA_CONDIVISI_MINIMO = 0.5     # sotto questa quota il delta per uuid non è affidabile


def _impronta(testo: Any) -> bytes:
    return hashlib.blake2b(str(testo or "").encode("utf-8", "surrogatepass"),
                           digest_size=16).digest()


def _riga_delta(r: sqlite3.Row) -> dict[str, Any]:
    testo = " ".join(str(r["content"] or "").split())
    return {"uuid": r["uuid"], "project": r["project"] or "", "ts": r["ts"] or "",
            "snippet": testo[:200] + ("…" if len(testo) > 200 else "")}


class _ContoDelta:
    """I conti di un delta mentre si scorre: i totali, quelli per progetto, e gli esempi più recenti
    di ogni tipo. Era lo stato locale di `delta`, con la chiusura `conta` che lo aggiornava."""

    def __init__(self, n_esempi: int) -> None:
        self.n_esempi = n_esempi
        self.conti = {"in_comune": 0, "spariti": 0, "nuovi": 0, "cambiati": 0}
        self.per_progetto: dict[str, dict[str, int]] = {}
        self.esempi: dict[str, list] = {"spariti": [], "nuovi": [], "cambiati": []}
        self.serie = 0                          # spareggio stabile per heapq

    def conta(self, tipo: str, r: sqlite3.Row) -> None:
        self.conti[tipo] += 1
        g = self.per_progetto.setdefault(r["project"] or "", {"spariti": 0, "nuovi": 0, "cambiati": 0})
        g[tipo] += 1
        self.serie += 1
        h = self.esempi[tipo]
        voce = (r["ts"] or "", self.serie, r)
        if len(h) < self.n_esempi:
            heapq.heappush(h, voce)
        elif voce[0] > h[0][0]:
            heapq.heapreplace(h, voce)


def _delta_scorri(ca: sqlite3.Connection, cb: sqlite3.Connection, sql: str, args: tuple,
                  conto: _ContoDelta) -> tuple[bool, str]:
    """Scorre i due DB in ordine di uuid e conta. Rende (parziale, ultimo uuid visto): parziale è
    vero se il budget ha interrotto la lettura."""
    arrivato_a = ""
    try:
        ia, ib = ca.execute(sql, args), cb.execute(sql, args)
        a, b = next(ia, None), next(ib, None)
        while a is not None or b is not None:
            if b is None or (a is not None and a["uuid"] < b["uuid"]):
                conto.conta("spariti", a)
                arrivato_a = a["uuid"]
                a = next(ia, None)
            elif a is None or b["uuid"] < a["uuid"]:
                conto.conta("nuovi", b)
                arrivato_a = b["uuid"]
                b = next(ib, None)
            else:
                conto.conti["in_comune"] += 1
                if _impronta(a["content"]) != _impronta(b["content"]):
                    conto.conta("cambiati", b)
                arrivato_a = a["uuid"]
                a, b = next(ia, None), next(ib, None)
    except sqlite3.OperationalError as exc:
        if "interrupt" not in str(exc).lower():
            raise
        return True, arrivato_a
    return False, arrivato_a


def _delta_note(out: dict[str, Any], parziale: bool, arrivato_a: str, piu_piccolo: int,
                quota: float) -> None:
    """Le avvertenze del referto: lettura interrotta dal budget, uuid che i due DB quasi non condividono."""
    note = []
    if parziale:
        out["parziale"] = True
        out["arrivato_a"] = arrivato_a
        note.append(f"Budget di {BUDGET_S:.0f} s finito: i conti valgono fino all'uuid "
                    f"{arrivato_a!r} (in ordine di uuid). Restringi con project=.")
    if piu_piccolo and quota < DELTA_CONDIVISI_MINIMO:
        note.append(f"I due DB condividono solo il {quota:.0%} degli uuid: probabilmente gli "
                    "uuid non sono stabili fra queste due fonti (succede con un export fatto con un altro strumento e coi "
                    "workfile), e allora «spariti» e «nuovi» sono la stessa roba con due nomi.")
    if note:
        out["nota"] = " ".join(note)


@_serializzata
def delta(vecchio: str, nuovo: str, *, limit: int = DELTA_ESEMPI,
          project: str = "") -> dict[str, Any]:
    """Il confronto per uuid fra due DB: righe sparite, nuove e col testo cambiato,
    contate per progetto, con gli esempi più recenti di ciascun tipo."""
    _maybe_reload()
    if vecchio == nuovo:
        raise ValueError("vecchio e nuovo sono lo stesso DB: dammene due diversi.")
    n_esempi = _limite(limit, DELTA_ESEMPI_MASSIMO)
    ca, cb = _open(vecchio), _open(nuovo)
    budget = _Budget(BUDGET_S)
    filtro, args = ("WHERE project = ?", (project,)) if project else ("", ())
    sql = f"SELECT uuid, project, ts, content FROM messages {filtro} ORDER BY uuid"
    conto = _ContoDelta(n_esempi)
    with budget.su(ca), budget.su(cb):
        parziale, arrivato_a = _delta_scorri(ca, cb, sql, args, conto)
    righe_v = conto.conti["in_comune"] + conto.conti["spariti"]
    righe_n = conto.conti["in_comune"] + conto.conti["nuovi"]
    piu_piccolo = min(righe_v, righe_n)
    quota = round(conto.conti["in_comune"] / piu_piccolo, 3) if piu_piccolo else 0.0
    progetti = sorted(({"project": k, **v} for k, v in conto.per_progetto.items()),
                      key=lambda g: (g["spariti"] + g["nuovi"] + g["cambiati"]), reverse=True)
    out: dict[str, Any] = {
        "vecchio": {"db": vecchio, "righe": righe_v, "snapshot": _snapshot(Path(_DBS[vecchio]))},
        "nuovo": {"db": nuovo, "righe": righe_n, "snapshot": _snapshot(Path(_DBS[nuovo]))},
        **conto.conti,
        "uuid_condivisi": quota,
        "progetti": progetti[:n_esempi],
        "progetti_totali": len(progetti),
        "esempi": {t: [_riga_delta(v[2]) for v in sorted(h, reverse=True)]
                   for t, h in conto.esempi.items()},
    }
    if project:
        out["project"] = project
    _delta_note(out, parziale, arrivato_a, piu_piccolo, quota)
    return out


def list_projects(db: str = "", *, top: int = 1000) -> list[dict[str, Any]]:
    """Le etichette `project` (con conteggi) per DB — per NAVIGARE l'archivio, non
    solo cercarlo. Su più DB i risultati portano `db` e sono ordinati per conteggio."""
    top = _entro(top, 1, PROGETTI_MASSIMO)
    _maybe_reload()
    out: list[dict[str, Any]] = []
    for name in _da_navigare(db):
        try:
            conn = _open(name)
        except KeyError:
            continue
        except ArchivioSporco as exc:
            _nota_sporco(name, exc)
            continue
        try:
            for r in fts.projects_conn(conn, top=top):
                r["db"] = name
                out.append(r)
        except sqlite3.DatabaseError as exc:
            # DatabaseError e non OperationalError: «file is not a database» e «malformed» sono
            # l'altra sottoclasse, e un file rotto nella cartella rompeva il tool per tutti
            log.warning("DB %s non letto: %s", name, exc)
            _nota_sporco(name, exc, motivo=f"non letto: {str(exc)[:120]}")
        finally:
            conn.close()
    out.sort(key=lambda r: r.get("rows", 0), reverse=True)
    return out


@_serializzata
def archive_stats(db: str = "") -> list[dict[str, Any]]:
    """Istogramma temporale per ANNO, per DB — «quando» l'archivio è fitto, prima
    di cercare. Ogni riga porta `db`."""
    _maybe_reload()
    out: list[dict[str, Any]] = []
    for name in _da_navigare(db):
        snap = _snapshot(_DBS[name]) if name in _DBS else ""
        ricordo = _PERIODI_MEMO.get(name)
        if ricordo is not None and ricordo[0] == snap:
            out.extend(dict(r) for r in ricordo[1])
            continue
        try:
            conn = _open(name)
        except KeyError:
            continue
        except ArchivioSporco as exc:
            _nota_sporco(name, exc)
            continue
        try:
            righe = []
            for r in fts.stats_by_period_conn(conn):
                r["db"] = name
                righe.append(r)
            # Stesso patto di _STATS_MEMO (issue #269, misurato 05/09: timeout
            # su 17 DB): l'istogramma cambia solo se cambia il file — la chiave
            # è lo snapshot, e il memo si invalida da solo al prossimo upload.
            _PERIODI_MEMO[name] = (snap, [dict(r) for r in righe])
            out.extend(righe)
        except sqlite3.DatabaseError as exc:
            # DatabaseError e non OperationalError: «file is not a database» e «malformed» sono
            # l'altra sottoclasse, e un file rotto nella cartella rompeva il tool per tutti
            log.warning("DB %s non letto: %s", name, exc)
            _nota_sporco(name, exc, motivo=f"non letto: {str(exc)[:120]}")
        finally:
            conn.close()
    return out


# Le statistiche di describe() sono scansioni COMPLETE (count, min/max ts,
# etichette DISTINCT) — misurate il 28/08/2026 sul vivo: 74,6 s a freddo e
# 53,9 s a caldo su 12 DB (5,7 GB), col proxy MCP che molla molto prima →
# ogni describe_databases rispondeva «connection lost». Ma le statistiche
# cambiano SOLO quando cambia il file: la chiave giusta è lo snapshot (mtime),
# che describe già espone. Il memo si invalida da solo a ogni upload o
# set_description — il gateway riscrive il file, l'mtime cambia.
_STATS_MEMO: dict[str, tuple[str, dict[str, Any]]] = {}
_PERIODI_MEMO: dict[str, tuple[str, list[dict[str, Any]]]] = {}


def describe() -> list[dict[str, Any]]:
    """Scheda di ogni DB: righe, intervallo temporale, n. etichette, snapshot
    (freschezza), `ruolo` (#278). Più ricca di list_databases (che resta
    list[str] per compat).

    Le statistiche sono memoizzate per snapshot: la scansione si paga una volta
    per versione del file, non a ogni chiamata (vedi _STATS_MEMO qui sopra).
    Il `ruolo` sta DENTRO il memo insieme alla description e per la stessa
    ragione: si scrive nella tabella `meta` del file, quindi l'mtime cambia e il
    memo si invalida da sé — un ruolo appena impostato non resta nascosto dietro
    una cache finché non riavvia qualcuno."""
    _maybe_reload()
    out: list[dict[str, Any]] = []
    for name, percorso in sorted(_DBS.items()):     # una copia: il registro può ricaricarsi a metà giro
        snap = _snapshot(percorso)
        ricordo = _STATS_MEMO.get(name)
        if ricordo is not None and ricordo[0] == snap:
            info = dict(ricordo[1])
        else:
            try:
                conn = _open(name)
            except KeyError:
                continue
            except ArchivioSporco as exc:
                _nota_sporco(name, exc)
                continue
            try:
                info = fts.db_stats_conn(conn)
                info["description"] = fts.meta_value_conn(conn, "description")
                # `or RUOLO_NON_DICHIARATO`: la tabella `meta` può mancare (DB
                # precedenti), la chiave può mancare, o il valore può essere stato
                # RITIRATO (stringa vuota). Tre strade, una sola risposta onesta.
                info["ruolo"] = (fts.meta_value_conn(conn, "ruolo")
                                 or RUOLO_NON_DICHIARATO)
            except sqlite3.DatabaseError:
                # `non_letto`: zero righe qui NON vuol dire DB vuoto, vuol dire che non si è
                # potuto leggere (prima le due cose erano indistinguibili). Il ruolo è
                # «illeggibile», come lo dà `_ruolo`: «non dichiarato» qui era un ruolo falso
                # su cui chi legge la scheda ragionava (H106).
                info = {"rows": 0, "oldest": "", "newest": "", "labels": 0,
                        "description": "", "ruolo": RUOLO_ILLEGGIBILE, "non_letto": True}
            finally:
                conn.close()
            # Una scheda NON LETTA non si ricorda (H106): prima finiva nel ricordo come una
            # lettura riuscita, e un blocco di un attimo lasciava «zero righe, non letto» di un
            # archivio pieno finché il file non cambiava. Al giro dopo si rilegge.
            if not info.get("non_letto"):
                _STATS_MEMO[name] = (snap, dict(info))
        info["name"] = name
        info["snapshot"] = snap
        out.append(info)
    return out


def set_description(db: str, description: str) -> dict[str, Any]:
    """Imposta la descrizione di un archivio — **inoltrandola al gateway** (D9).

    Perché non scrive qui: questo container monta il volume degli archivi in
    SOLA LETTURA, per scelta deliberata (`compose.yaml`: «a scrivere i .db è il
    gateway, non questo servizio»). Fino al 20/07/2026 questa funzione apriva
    comunque il DB in scrittura e la docstring dichiarava «è l'UNICA scrittura
    ammessa da questo layer»: due affermazioni entrambe vere, ognuna nel suo
    file, che insieme mentivano — il tool prometteva una scrittura che il suo
    container non poteva fare, e chi lo chiamava riceveva
    `attempt to write a readonly database`.

    L'inoltro non è un'architettura nuova: la docstring di `set_meta` nel gateway
    dichiarava GIÀ «la usano l'upload (admin) e il tool MCP set_description».
    Era il pezzo che qualcuno aveva dato per esistente e che non era mai stato
    scritto.

    Il canale è quello di casa (`/internal/*` + `x-vps1777-internal`), sulla rete
    interna. Gli errori risalgono parlanti: chi chiama deve sapere *perché* non
    ha scritto, non ricevere un silenzio.
    """
    esito = _scrivi_via_gateway("description", db, {"description": str(description)},
                                chiamante="set_description")
    return {"db": db, "description": str(description), "via": "gateway", "esito": esito}


def set_ruolo(db: str, ruolo: str) -> dict[str, Any]:
    """Dichiara il RUOLO di un archivio (#278) — stessa strada di set_description.

    Il valore è a vocabolario CHIUSO (`RUOLI`), e la chiusura non è pedanteria:
    è la difesa che la `description` non può avere. Quel campo è testo libero che
    finisce nel contesto di un LLM con l'autorevolezza di un metadato di sistema
    (D17), e per questo il gateway gli mette cap di lunghezza e filtro dei
    caratteri di controllo. Qui invece **non passa testo libero**: o è una delle
    quattro parole, o è un rifiuto. La validazione avviene DUE volte, qui e nel
    gateway — non per simmetria, ma perché questo lato può essere aggirato
    (chiunque parli col gateway) e quello no.

    Stringa vuota = ritira la dichiarazione (il DB torna `non dichiarato`).
    """
    valore = normalizza_ruolo(ruolo)
    esito = _scrivi_via_gateway("ruolo", db, {"ruolo": valore}, chiamante="set_ruolo")
    return {"db": db, "ruolo": valore or RUOLO_NON_DICHIARATO,
            "via": "gateway", "esito": esito}


def _scrivi_via_gateway(rotta: str, db: str, campi: dict[str, Any], *,
                        chiamante: str) -> Any:
    """L'unico canale di scrittura di questo servizio: POST /internal/archive/<rotta>.

    Estratta da `set_description` quando la #278 ha aggiunto la seconda scrittura.
    La ragione non è il risparmio di righe: è che la parte delicata — fail-closed
    sul segreto, errori PARLANTI invece di un silenzio — deve avere UNA
    implementazione. Due copie divergono, e a divergere sarebbe la copia che
    nessuno rilegge, cioè quella nuova.
    """
    _maybe_reload()
    if db not in _DBS:
        raise KeyError(f"DB '{db}' non disponibile. Disponibili: {available_dbs()}")

    base = os.environ.get("GATEWAY_INTERNAL_BASE", "http://gateway:8080").rstrip("/")
    secret = _leggi_segreto()
    if not secret:
        # fail-closed e PARLANTE: senza segreto la scrittura non parte, e chi
        # chiama lo scopre subito invece di credere di aver scritto.
        raise RuntimeError(
            f"{chiamante} non configurata: manca il segreto interno "
            "(ARCHIVE_DESC_SECRET/_FILE) — la scrittura passa dal gateway."
        )
    req = urllib.request.Request(
        f"{base}/internal/archive/{rotta}",
        data=json.dumps({"db": db, **campi}).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-vps1777-archive-desc": secret},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as ex:
        corpo = ex.read().decode("utf-8", "replace")[:200]
        raise RuntimeError(f"il gateway ha rifiutato la scrittura ({ex.code}): {corpo}") from ex
    except urllib.error.URLError as ex:
        raise RuntimeError(f"gateway non raggiungibile per la scrittura: {ex.reason}") from ex


def _leggi_segreto() -> str:
    """Il segreto interno, da variabile o da file (come fa il gateway)."""
    v = os.environ.get("ARCHIVE_DESC_SECRET", "").strip()
    if v:
        return v
    p = os.environ.get("ARCHIVE_DESC_SECRET_FILE", "").strip()
    if p:
        try:
            return Path(p).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError) as exc:
            # chi chiama dirà «manca il segreto»: la causa vera resta almeno nel log
            log.warning("il file del segreto interno (%s) non si legge: %s", p, type(exc).__name__)
            return ""
    return ""



# ══════════════════════════════════════════════════════════════════════════════
# SESSIONI E STIRPI — Livello 2 del contratto `recupero/` R1 (24/09/2026)
# ══════════════════════════════════════════════════════════════════════════════
# La logica su una connessione sta in fts.py (`sessione_conn`, `stirpe_conn`); qui
# c'è ciò che serve al multi-DB: risolvere un id o un prefisso su TUTTI gli archivi,
# scegliere quale risponde, e dire perché quando nessuno può rispondere. Aggiunte in
# coda, senza toccare le funzioni sopra.
SessioneNonRisolta = fts.SessioneNonRisolta

_SID_MIN = 8                    # un prefisso di 8 caratteri è la forma breve in uso
_TABELLE_R1 = ("sessioni", "archi")
_CANDIDATI_MAX = 20             # oltre, l'elenco dei candidati si taglia (dichiarato)


def _cerca_la_sessione_in(conn: sqlite3.Connection, name: str, k: str,
                          trovati: dict[str, list[tuple[str, str]]], senza_tabelle: list[str],
                          vuoti: list[str], avvistata_in: dict[str, int]) -> None:
    """Che cosa sa UN DB della sessione `k`: i candidati col loro ultimo ts, oppure perché non può dirlo
    (nato prima del contratto R1, senza schede) e se almeno la conversazione vi è stata avvistata."""
    tab = fts.tabelle_conn(conn)
    if not set(_TABELLE_R1) <= tab:
        senza_tabelle.append(name)
        n = fts.avvistamenti_sessione_conn(conn, k)
        if n > 0:
            avvistata_in[name] = n
        return
    if conn.execute("SELECT count(*) FROM sessioni").fetchone()[0] == 0:
        vuoti.append(name)
    candidati = fts.candidati_sessione_conn(conn, k)
    for sid in candidati:
        trovati.setdefault(sid, []).append(
            (name, fts.ultimo_ts_sessione_conn(conn, sid)))
    if not candidati:
        n = fts.avvistamenti_sessione_conn(conn, k)
        if n > 0:
            avvistata_in[name] = n


def _sessione_ambigua(k: str, trovati: dict[str, list[tuple[str, str]]]) -> None:
    """Il prefisso prende più sessioni: l'errore le elenca, coi DB che le conoscono."""
    elenco = sorted(trovati)
    righe = "; ".join(f"{s} ({', '.join(n for n, _ in trovati[s])})"
                      for s in elenco[:_CANDIDATI_MAX])
    altro = (f" … e altri {len(elenco) - _CANDIDATI_MAX}"
             if len(elenco) > _CANDIDATI_MAX else "")
    raise SessioneNonRisolta(
        f"il prefisso '{k}' è ambiguo: {len(elenco)} sessioni. Candidati: {righe}{altro}. "
        f"Passa più caratteri o l'id intero.")


def _il_db_che_risponde(trovati: dict[str, list[tuple[str, str]]]) -> tuple[str, str, list[str]]:
    """Della sola sessione trovata: l'id, il DB col `last_ts` più recente, e gli altri che la conoscono."""
    sid, dove = next(iter(trovati.items()))
    dove = sorted(dove)                          # per nome: la parità la vince il primo
    scelto = max(dove, key=lambda d: d[1])[0]
    return sid, scelto, [n for n, _ in dove if n != scelto]


def _risolvi_sessione(chiave: str, db: str) -> tuple[str, str, list[str]]:
    """(sessionId intero, DB che risponde, altri DB che lo conoscono) — o
    SessioneNonRisolta con il perché.

    Il DB che risponde è quello col `last_ts` più recente per quella sessione (la
    fotografia più aggiornata); a parità, il primo per nome. Gli altri vanno in
    `anche_in`, come per il dedup di `search` (#272): nessuna informazione buttata.
    """
    _maybe_reload()
    k = (chiave or "").strip()
    if len(k) < _SID_MIN:
        raise SessioneNonRisolta(
            f"sessionId '{k}' troppo corto: serve l'id intero o un prefisso di almeno "
            f"{_SID_MIN} caratteri (la forma breve in uso, es. i primi 8 dell'uuid).")
    trovati: dict[str, list[tuple[str, str]]] = {}
    senza_tabelle: list[str] = []
    vuoti: list[str] = []
    avvistata_in: dict[str, int] = {}
    # `_da_navigare`, non `_targets` (H107, 03/12/2026): senza un nome la sessione si cerca negli
    # archivi aperti, non nei riservati. Un id di sessione si conosce da fuori (è il nome di un
    # file di Claude Code), non da una ricerca già fatta lì dentro: senza questo, `get_session`
    # dava la scheda (titolo, ultime parole, fili aperti) di una sessione che sta solo in un
    # archivio riservato a chi non l'aveva nominato.
    cercati = _da_navigare(db)
    for name in cercati:
        try:
            conn = _open(name)
        except KeyError:
            continue
        except ArchivioSporco as exc:
            _nota_sporco(name, exc)
            continue
        try:
            _cerca_la_sessione_in(conn, name, k, trovati, senza_tabelle, vuoti, avvistata_in)
        except sqlite3.DatabaseError as exc:
            # DatabaseError e non OperationalError: «file is not a database» e «malformed» sono
            # l'altra sottoclasse, e un file rotto nella cartella rompeva il tool per tutti
            log.warning("DB %s non letto: %s", name, exc)
            _nota_sporco(name, exc, motivo=f"non letto: {str(exc)[:120]}")
        finally:
            conn.close()
    if len(trovati) > 1:
        _sessione_ambigua(k, trovati)
    if not trovati:
        # la coda si legge PRIMA: `_perche_non_trovata` rielenca gli archivi, e il ricarico
        # del registro azzera le note di questa chiamata
        non_letti = _archivi_non_letti()
        raise SessioneNonRisolta(_perche_non_trovata(k, db, senza_tabelle, vuoti, avvistata_in,
                                                     cercati)
                                 + non_letti)
    return _il_db_che_risponde(trovati)


def _archivi_non_letti() -> str:
    """La coda di un «non trovata» quando qualche archivio in questa chiamata non si è potuto
    leggere (03/12/2026). Senza, un lucchetto sull'unico archivio che conosce la sessione dava
    «nessuna sessione … cercata in: X»: un «non c'è» detto di un archivio mai letto (misurato
    con un lucchetto esclusivo vero)."""
    visti = getattr(_LOCALE, "sporchi", None) or {}
    if not visti:
        return ""
    elenco = "; ".join(f"{n} ({motivo})" for n, (_exc, motivo) in sorted(visti.items()))
    return (f" ATTENZIONE: archivi non letti in questa ricerca: {elenco}. La sessione può "
            "essere lì: non è un «non c'è». Riprova fra poco.")


def _perche_non_trovata(k: str, db: str, senza_tabelle: list[str], vuoti: list[str],
                        avvistata_in: dict[str, int], cercati: list[str]) -> str:
    """Il messaggio quando nessun DB risolve `k`: distingue «non c'è» da «non potevo
    cercarla». Un DB indicizzato prima del contratto R1 non ha le tabelle, e lì una
    risposta vuota direbbe il falso."""
    prima_r1 = ("è stato indicizzato prima del contratto R1 (recupero/, 24/09/2026): "
                "re-ingerisci il bundle con un indexer che legge recupero/")
    if db and senza_tabelle == [db]:
        msg = f"questo DB ('{db}') non ha la tabella sessioni: {prima_r1}."
    elif db and vuoti == [db]:
        msg = (f"il DB '{db}' ha la tabella sessioni ma è VUOTA: nessun bundle con "
               f"recupero/ è mai entrato qui. Nessuna sessione '{k}'.")
    elif db:
        msg = f"nessuna sessione '{k}' nel DB '{db}' (né in `sessioni` né negli archi)."
    else:
        parti = [f"nessuna sessione '{k}' negli archivi"]
        con_dati = [n for n in sorted(cercati) if n not in senza_tabelle and n not in vuoti]
        if con_dati:
            parti.append(f"cercata in: {', '.join(con_dati)}")
        if vuoti:
            parti.append(f"tabella sessioni vuota in: {', '.join(vuoti)}")
        if senza_tabelle:
            parti.append(f"SENZA tabella sessioni (indicizzati prima del contratto R1, "
                         f"lì non si può cercare): {', '.join(senza_tabelle)}")
        chiusi = sorted(n for n in available_dbs() if n not in cercati)
        if chiusi:
            # si nominano (i nomi li dà già `list_databases`) ma non si aprono: nemmeno per
            # dire se hanno la tabella
            parti.append(f"NON cercata negli archivi riservati o dal ruolo illeggibile, che si "
                         f"aprono solo nominandoli con db_name: {', '.join(chiusi)}")
        msg = "; ".join(parti) + "."
    if avvistata_in:
        dove = ", ".join(f"{n} ({c} righe)" for n, c in sorted(avvistata_in.items()))
        msg += (f" La CONVERSAZIONE però c'è, avvistata in sessions/{k}… di: {dove} — "
                f"leggila con search / get_conversation.")
    return msg


@_serializzata
def get_session(session_id: str, db: str = "", *, limit: int = 200,
                max_chars: int = 0) -> dict[str, Any]:
    """La scheda di una sessione (id intero o prefisso ≥ 8 univoco) dal DB più
    aggiornato che la conosce. Serializzata col semaforo delle ricerche (#270): il
    conteggio passa dagli avvistamenti, che si scandiscono."""
    limit = _entro(limit, 1, LETTURA_MASSIMO)
    sid, scelto, altri = _risolvi_sessione(session_id, db)
    conn = _open(scelto)
    try:
        out = fts.sessione_conn(conn, sid, limit=limit, max_chars=max_chars)
    except sqlite3.DatabaseError as exc:
        raise _non_letto(scelto, exc) from exc
    finally:
        conn.close()
    out["db"] = scelto
    out["snapshot"] = _snapshot(_DBS[scelto])
    if altri:
        out["anche_in"] = altri
    return out


@_serializzata
def get_stirpe(session_id: str, db: str = "", *, limit: int = 200,
               max_chars: int = 0) -> dict[str, Any]:
    """La stirpe di una sessione (chiusura sugli archi con chiusura=1) dal DB più
    aggiornato che la conosce."""
    limit = _entro(limit, 1, LETTURA_MASSIMO)
    sid, scelto, altri = _risolvi_sessione(session_id, db)
    conn = _open(scelto)
    try:
        out = fts.stirpe_conn(conn, sid, limit=limit, max_chars=max_chars)
    except sqlite3.DatabaseError as exc:
        raise _non_letto(scelto, exc) from exc
    finally:
        conn.close()
    out["db"] = scelto
    out["snapshot"] = _snapshot(_DBS[scelto])
    if altri:
        out["anche_in"] = altri
    return out
