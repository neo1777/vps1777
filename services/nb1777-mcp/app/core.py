"""
nb1777/core.py — wrapper Python su `nlm` CLI per NotebookLM.

Espone tutte le funzioni che servono al bot Telegram e al server MCP:
- notebook CRUD (list/get/create/rename/delete)
- source CRUD (url/text/file/youtube/drive)
- query (chat con NB)
- studio create (i 9 artefatti)
- studio status + wait (polling asincroni)
- studio download (i 9 tipi sui rispettivi formati)
- studio export (Docs per Report, Sheets per Data Table)
- studio_create_all_9 (bulk)

Dipende solo da `nlm` (notebooklm-mcp-cli) raggiungibile sul $PATH e da stdlib.

Convenzioni:
- tutti gli ID sono UUID (8-4-4-4-12)
- nessuna funzione printa: ritornano valori o sollevano NLMError
- `--confirm` passato sempre (no prompt interattivi)
- formato JSON forzato dove supportato (`--json`)

Gotcha noti (dal collaudo empirico 12/06 su GDR1777-lab):
- mind_map: title/language/focus_prompt IGNORATI dal motore; resta sempre inglese
- mind_map status: spesso mislabel come 'flashcards' → filtri laschi
- data_table: parametro `description` REQUIRED (positional, NON --focus)
- video cinematic: --style-prompt mappa a --focus (custom_instructions)
- report 'Create Your Own': --prompt obbligatorio
- audio: rate limit free tier ~2-3/giorno
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from collections.abc import Callable
from typing import Optional, Union

# H41 — contenuti personali fuori da argv/errori.
# Tutto ciò che sta in `argv` è visibile a OGNI utente della VPS via `ps` e
# `/proc/<pid>/cmdline`. Il corpo di una fonte sono contenuti personali di Neo:
# non deve MAI passare da lì. Sopra questa soglia il testo va scritto in un file
# temporaneo 0600 e passato con `--file` (nlm non ha un canale stdin — verificato
# su `nlm source add --help`). Sotto la soglia (etichette/snippet corti) resta in
# argv: è la stessa dimensione dei titoli, già inevitabilmente lì.
TEXT_ARGV_MAX = 256  # caratteri: oltre questo, il testo va su file temporaneo
# Troncamento dei command-line negli errori: un timeout non deve ri-versare nei
# log/nella response gli argomenti (domande, prompt, path) che pure stanno in argv.
_ERR_ARG_MAX = 80
_ERR_CMD_MAX = 300

# H40 — prefisso dei notebook scratch usa-e-getta creati dall'OCR
# (transcribe_document). È l'UNICO segnale per riconoscere e recuperare gli
# scratch rimasti orfani quando il cleanup fallisce: chi lo cambia deve
# aggiornare anche sweep_ingest_notebooks() e doctor().
INGEST_NB_PREFIX = "_ingest_"

# H6-bis — gli artefatti scaricati nascono in UNA directory, e solo in quella.
#
# `studio_download` scriveva dove diceva il chiamante, con `mkdir(parents=True)` e
# nessun vincolo. Dentro QUESTO container non è un dettaglio di comodità: è l'unico
# che monta il volume dei cookie Google (H6, il gateway ne è stato privato apposta),
# quindi un `output_path` scelto da chi chiama è una scrittura arbitraria che arriva
# anche su /var/lib/nlm. Il tool riapriva DALL'INTERNO la superficie che H6 aveva
# chiuso dall'esterno.
#
# Ora il path del chiamante vale solo per il NOME: il file nasce sempre qui. Non è
# una perdita d'uso — nessun chiamante remoto poteva comunque APRIRE il path che
# sceglieva, perché sta sul filesystem del SERVER (è la sorpresa documentata più
# in basso, in studio_download).
ARTIFACTS_DIR_DEFAULT = "/var/lib/nlm-artifacts"
_UNSAFE_NAME = re.compile(r"[^A-Za-z0-9._-]")


def artifacts_dir() -> Path:
    """La directory degli artefatti (env `NLM_ARTIFACTS`), creata se manca — e SCRIVIBILE.

    La prova di scrittura non è pignoleria: il 05/09 il volume in produzione era
    root:root (dir nata nel Dockerfile senza chown → il named volume ne ha copiato
    l'ownership) e ogni download moriva nel generico «Download failed» di nlm,
    senza dire il perché. Qui si fallisce PRIMA, e con la diagnosi in mano.
    """
    p = Path(os.environ.get("NLM_ARTIFACTS") or ARTIFACTS_DIR_DEFAULT)
    p.mkdir(parents=True, exist_ok=True)
    if not os.access(p, os.W_OK):
        raise GuastoDelServer(
            f"artefatti: {p} esiste ma NON è scrivibile da questo processo "
            f"(uid {os.getuid()}). Su un volume Docker il rimedio è dal HOST: "
            "chown 1000:1000 sul mountpoint del volume nlm-artifacts — dentro "
            "il container manca CAP_CHOWN, anche da root.")
    return p


# ── il volume degli artefatti ha un tetto (giro di revisione del 21/11/2026) ──
# `nlm download` scriveva senza guardare lo spazio, e niente cancellava mai un artefatto: video
# e censimenti si accumulavano fino a riempire il disco, e a quel punto cadevano anche i
# caricamenti e il backup. Un artefatto è una COPIA scaricata (l'originale resta in NotebookLM
# e si riscarica): prima di ogni download si tolgono i più vecchi di ARTEFATTI_GIORNI, poi i
# più vecchi finché il totale sta sotto ARTEFATTI_MAX_BYTE, e si pretende spazio libero.
ARTEFATTI_GIORNI = int(os.environ.get("NLM_ARTIFACTS_GIORNI", "30"))
ARTEFATTI_MAX_BYTE = int(os.environ.get("NLM_ARTIFACTS_MAX_MB", "5000")) * 1024 * 1024
ARTEFATTI_LIBERO_MINIMO = 1024 * 1024 * 1024


def _artefatti_dal_piu_vecchio(base: Path) -> tuple[list[tuple[float, int, Path]], int]:
    """I file della cartella (mtime, byte, percorso) dal più vecchio, e quanti non si sono
    lasciati nemmeno guardare."""
    non_tolti = 0
    file = []
    for f in base.iterdir():
        try:
            if f.is_file() and not f.is_symlink():
                st = f.stat()
                file.append((st.st_mtime, st.st_size, f))
        except OSError:
            non_tolti += 1                       # non si lascia nemmeno guardare
            continue
    file.sort()                                  # dal più vecchio
    return file, non_tolti


def _togli_gli_scaduti(file: list[tuple[float, int, Path]],
                       adesso: float) -> tuple[list[tuple[float, int, Path]], int, int]:
    """Toglie i file più vecchi di ARTEFATTI_GIORNI: quelli che restano, quanti ne ha tolti,
    quanti non si sono lasciati cancellare."""
    tolti = non_tolti = 0
    restano = []
    for mtime, dim, f in file:
        if ARTEFATTI_GIORNI > 0 and adesso - mtime > ARTEFATTI_GIORNI * 86400:
            try:
                f.unlink()
                tolti += 1
                continue
            except OSError:
                non_tolti += 1
        restano.append((mtime, dim, f))
    return restano, tolti, non_tolti


def _togli_quelli_in_eccesso(restano: list[tuple[float, int, Path]]) -> tuple[int, int]:
    """Dal più vecchio, finché il totale non torna sotto ARTEFATTI_MAX_BYTE: quanti ne ha
    tolti e quanti non si sono lasciati cancellare."""
    tolti = non_tolti = 0
    totale = sum(d for _, d, _ in restano)
    for _, dim, f in restano:
        if totale <= ARTEFATTI_MAX_BYTE:
            break
        try:
            f.unlink()
            totale -= dim
            tolti += 1
        except OSError:
            non_tolti += 1
    return tolti, non_tolti


def fai_posto_agli_artefatti(*, ora: float | None = None) -> dict[str, int]:
    """Toglie gli artefatti scaduti o in eccesso e controlla lo spazio. Solleva NLMError se sul
    disco non resta ARTEFATTI_LIBERO_MINIMO. Torna quanti file ha tolto e perché."""
    base = artifacts_dir()
    adesso = time.time() if ora is None else ora
    # file che non si sono lasciati leggere o cancellare: si contano e si dicono
    file, non_visti = _artefatti_dal_piu_vecchio(base)
    restano, scaduti, duri = _togli_gli_scaduti(file, adesso)
    in_eccesso, altri_duri = _togli_quelli_in_eccesso(restano)
    tolti = {"scaduti": scaduti, "in_eccesso": in_eccesso}
    non_tolti = non_visti + duri + altri_duri
    if non_tolti:
        log.warning("artefatti: %d file non si sono lasciati leggere o cancellare", non_tolti)
    if tolti["scaduti"] or tolti["in_eccesso"]:
        log.info("artefatti: tolti %d scaduti (oltre %d giorni) e %d in eccesso",
                 tolti["scaduti"], ARTEFATTI_GIORNI, tolti["in_eccesso"])
    libero = shutil.disk_usage(base).free
    if libero < ARTEFATTI_LIBERO_MINIMO:
        raise NLMError(
            f"spazio su disco insufficiente sul server per scaricare l'artefatto: liberi "
            f"{libero // (1024 * 1024)} MB, ne servono almeno {ARTEFATTI_LIBERO_MINIMO // (1024 * 1024)}. "
            "Va liberato spazio sulla VPS (backup vecchi, immagini Docker inutilizzate).")
    return tolti


def safe_artifact_name(raw: Union[str, Path]) -> str:
    """Riduce un path/nome QUALUNQUE a un nome file innocuo.

    `Path(...).name` butta ogni componente di directory (`../../etc/passwd` → `passwd`),
    poi restano solo `[A-Za-z0-9._-]` e via i punti iniziali (niente dotfile, niente `..`).
    Se non resta nulla di utilizzabile si ALZA: un nome inventato al posto di uno vuoto
    farebbe finire il file da qualche parte senza che nessuno l'abbia chiesto.
    """
    name = _UNSAFE_NAME.sub("_", Path(str(raw)).name).lstrip(".")
    if not name:
        raise ArgomentoNonValido(
            f"download: da '{raw}' non si ricava un nome file valido. "
            "Passa un nome semplice, es. 'round-15-audit.m4a'.")
    return name[:120]


# I 9 tipi di artefatto Studio NotebookLM (nome canonico interno)
ARTIFACT_TYPES = (
    "audio", "video", "slides", "mindmap", "infographic",
    "data_table", "report", "quiz", "flashcards",
)

# Mapping: nome canonico interno → comando CLI nlm
_CLI_KIND = {
    "audio": "audio",
    "video": "video",
    "slides": "slides",
    "mindmap": "mindmap",
    "infographic": "infographic",
    "data_table": "data-table",
    "report": "report",
    "quiz": "quiz",
    "flashcards": "flashcards",
}

# Mapping: nome canonico interno → sub-comando di `nlm download`
_CLI_DOWNLOAD = {
    "audio": "audio",
    "video": "video",
    "slides": "slide-deck",
    "mindmap": "mind-map",
    "infographic": "infographic",
    "data_table": "data-table",
    "report": "report",
    "quiz": "quiz",
    "flashcards": "flashcards",
}

# Estensione di default del file scaricato per ogni tipo
DOWNLOAD_EXT = {
    "audio": ".m4a",
    "video": ".mp4",
    "slides": ".pdf",
    "mindmap": ".json",
    "infographic": ".png",
    "data_table": ".csv",
    "report": ".md",
    "quiz": ".json",
    "flashcards": ".json",
}

NLM = shutil.which("nlm") or "nlm"
_UUID_RE = re.compile(r"\b([a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12})\b")

log = logging.getLogger("nb1777-mcp.core")


class NLMError(RuntimeError):
    """Errore nel chiamare il CLI nlm o nel parsare il suo output."""


class IdNonDeterminato(NLMError):
    """L'operazione è riuscita ma l'id dell'oggetto nuovo non si può stabilire con certezza.
    Meglio dirlo che restituire un id plausibile: su un id sbagliato poi si cancella."""


class NLMAuthError(NLMError):
    """La sessione Google del profilo sulla VPS non vale più (S7, 05/10/2026)."""


class ArgomentoNonValido(NLMError, ValueError):
    """Un valore del chiamante che nb1777 rifiuta PRIMA di chiamare nlm: un tipo che non
    esiste, un formato senza ciò che gli serve, un id che non è nel notebook (12/10/2026).

    Prima questi controlli alzavano un NLMError nudo, e il client leggeva [nlm] — «un
    errore di NotebookLM» — per un argomento sbagliato suo. Resta un NLMError per chi lo
    prende già così (le rotte interne degli artefatti, il censimento, studio_create_all_9),
    ma `server.codice_errore` lo guarda prima e lo dice [argomento]. Gli errori che vengono
    davvero da nlm (uscita del processo, output illeggibile) restano NLMError."""


class AttesaScaduta(NLMError, TimeoutError):
    """Un'attesa di nb1777 arrivata al suo tetto (studio_wait, 12/10/2026). Il testo
    comincia col nome dell'attesa, non con «timeout »: senza un tipo suo `codice_errore` la
    diceva [nlm]. Resta un NLMError per chi lo prende così (studio_create_all_9)."""


class GuastoDelServer(NLMError):
    """Un guasto del server di nb1777, non di nlm né di chi chiama: oggi la directory degli
    artefatti non scrivibile (12/10/2026). `codice_errore` lo dice [interno]; resta un
    NLMError per chi lo prende così (le rotte interne degli artefatti)."""


# ── Riconoscere l'auth scaduta (S7) ─────────────────────────────────────────────────
# Le quattro forme viste nel codice di nlm 0.12-0.15 e nei log del 21/07 e del 02/10.
# «Could not reach NotebookLM» ha la stessa intestazione ma è RETE, e si esclude per
# prima. «Could not retrieve studio status» è generico: non si promuove ad auth (il 21/07
# ha nascosto la causa vera), e a dirlo con certezza è la sonda.
_AUTH_SCADUTA = ("authentication expired", "rpc error 16", "credentials have expired",
                 "authentication is no longer valid")
_RETE = ("could not reach notebooklm",)
MSG_AUTH_SCADUTA = (
    "Sessione Gemini Notebook scaduta sulla VPS: ricarica il profilo da /admin/nlm del "
    "gateway. Sul PC: `nlm login`, poi `cd ~/.notebooklm-mcp-cli && tar czf nlm-profile.tgz "
    "profiles/default`, e carica il file. Il login non si fa qui: rifarlo sul PC senza "
    "caricare il profilo non sblocca la VPS.")


def classifica_errore(testo: str) -> str:
    """'auth_scaduta' | 'rete' | 'altro', dal testo di errore di nlm."""
    t = (testo or "").lower()
    if any(p in t for p in _RETE):
        return "rete"
    if any(p in t for p in _AUTH_SCADUTA):
        return "auth_scaduta"
    return "altro"


# ============================================================
# helper interno: subprocess di nlm
# ============================================================

def _safe_cmd(cmd: list[str]) -> str:
    """Command line per un messaggio d'errore, SENZA versare contenuti (H41).

    In argv finiscono dati personali (domande, prompt, path, titoli). Un errore —
    che finisce nei log e nella response — non deve ri-esporli: ogni argomento
    lungo è troncato e il totale è capato. Prima il timeout stampava `' '.join(cmd)`
    per intero, cioè anche il `--text <tutta la fonte>`."""
    parts = [a if len(a) <= _ERR_ARG_MAX else a[:_ERR_ARG_MAX] + "…" for a in map(str, cmd)]
    line = " ".join(parts)
    return line if len(line) <= _ERR_CMD_MAX else line[:_ERR_CMD_MAX] + "…"


class _P(str):
    """Un argomento POSIZIONALE che viene da fuori (un id, un titolo, una domanda). `_argv` li
    sposta in fondo, dopo `--`: così un valore che comincia per «-» resta un valore, e non può
    diventare un'opzione della CLI (`--profile=altro` come id, o una domanda «- qual è il
    punto?» che faceva uscire nlm con «no such option»). Giro di revisione del 21/11/2026."""


def _argv(args: list[str]) -> list[str]:
    posizionali = [str(a) for a in args if isinstance(a, _P)]
    if not posizionali:
        return [str(a) for a in args]
    return [str(a) for a in args if not isinstance(a, _P)] + ["--", *posizionali]


def _run(args: list[str], *, timeout: float = 180.0, check: bool = True) -> subprocess.CompletedProcess:
    cmd = [NLM] + _argv(args)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise NLMError(f"timeout {timeout}s su: {_safe_cmd(cmd)}") from e
    if check and p.returncode != 0:
        msg = (p.stderr or "").strip() or (p.stdout or "").strip()
        if classifica_errore(msg) == "auth_scaduta":
            # Il testo di nlm invita a lanciare `nlm login` «nel terminale»: qui è la
            # VPS, e l'invito porta fuori strada (21/07). Si dice la cura vera.
            raise NLMAuthError(MSG_AUTH_SCADUTA)
        raise NLMError(f"nlm exit {p.returncode}: {msg[:400]}")
    return p


def _run_json(args: list[str], *, timeout: float = 60.0) -> Union[dict, list]:
    args = list(args)
    if "--json" not in args and "-j" not in args:
        args.append("--json")
    p = _run(args, timeout=timeout, check=True)
    out = (p.stdout or "").strip()
    if not out:
        return []
    try:
        return json.loads(out)
    except json.JSONDecodeError as e:
        # il testo non si riporta: è il contenuto di un notebook, e l'errore finisce anche nei registri
        raise NLMError(f"nlm ha risposto con qualcosa che non è JSON ({len(out)} caratteri, {e.msg} alla riga "
                       f"{e.lineno}): comando «{' '.join(args[:2])}»") from e


def _norm_type(t: str) -> str:
    return (t or "").lower().strip().replace("-", "_").replace(" ", "_")


def _extract_uuid(text: str) -> Optional[str]:
    m = _UUID_RE.search(text or "")
    return m.group(1) if m else None


# ============================================================
# notebook CRUD
# ============================================================

def nb_list() -> list[dict]:
    """Lista tutti i notebook del profilo attivo. Ogni dict ha almeno 'id' e 'title'."""
    return list(_run_json(["notebook", "list"]))


def nb_get(nb_id: str) -> dict:
    """Dettagli di un singolo notebook."""
    data = _run_json(["notebook", "get", _P(nb_id)])
    return data if isinstance(data, dict) else (data[0] if data else {})


def nb_create(title: str) -> str:
    """Crea un nuovo notebook con il titolo dato. Ritorna l'ID (UUID)."""
    p = _run(["notebook", "create", _P(title)])
    uid = _extract_uuid(p.stdout + "\n" + p.stderr)
    if uid:
        return uid
    # fallback: cerca per titolo nella lista
    # Con due notebook dallo stesso titolo «il primo che coincide» può essere quello VECCHIO:
    # si accetta il ripiego solo se il titolo è di uno solo.
    stessi = [nb for nb in nb_list() if (nb.get("title") or "").strip() == title.strip()]
    if len(stessi) == 1:
        return stessi[0].get("id") or stessi[0].get("notebook_id") or ""
    if len(stessi) > 1:
        raise IdNonDeterminato(
            f"il notebook «{title}» è stato creato, ma ce ne sono {len(stessi)} con questo titolo "
            "e non so quale sia il nuovo: NON riprovare (ne creeresti un altro), leggi nb_list.")
    raise NLMError(f"notebook create: ID non trovato:\n{p.stdout}\n{p.stderr}")


# «Fatto» lo dice NotebookLM, non il fatto che il comando sia uscito 0: dopo una rinomina o una cancellazione si rilegge.
# L'elenco può essere in ritardo di poco, e una rilettura sola direbbe «non risulta» di una cosa fatta: si guarda tre volte.
_PAUSE_RILETTURA = (0.0, 1.5, 3.0)


def _risulta(vero: Callable[[], bool]) -> bool:
    for pausa in _PAUSE_RILETTURA:
        time.sleep(pausa)
        if vero():
            return True
    return False


def _rinominata(voci: Callable[[], list[dict]], id_di: Callable[[dict], str], cercata: str, titolo: str) -> None:
    letto: list[str] = []

    def vero() -> bool:
        letto[:] = [str(v.get("title") or "").strip() for v in voci() if id_di(v) == cercata]
        return letto == [titolo.strip()]
    if not _risulta(vero):
        raise NLMError(f"la rinomina non risulta: rileggendo, il titolo è «{letto[0]}»" if letto
                       else "la rinomina non risulta: rileggendo, quell'id non c'è nell'elenco")


def _sparita(ids: Callable[[], set[str]], cercata: str, che: str, dove: str) -> None:
    if not _risulta(lambda: cercata not in ids()):
        raise NLMError(f"la cancellazione non risulta: {che} è ancora nell'elenco ({dove}). Riguarda fra poco prima di riprovare")


def nb_rename(nb_id: str, new_title: str) -> None:
    """Rinomina un notebook, e RILEGGE il titolo: «rinominato» lo dice NotebookLM, non
    il fatto che il comando sia uscito 0."""
    _run(["notebook", "rename", _P(nb_id), _P(new_title)])
    _rinominata(lambda: [{**nb_get(nb_id), "id": nb_id}], lambda n: n["id"], nb_id, new_title)


def nb_delete(nb_id: str) -> None:
    """Cancella un notebook in modo permanente (passa --confirm), e controlla nell'elenco
    che non ci sia più."""
    _run(["notebook", "delete", _P(nb_id), "--confirm"])
    _sparita(lambda: {str(nb.get("id") or nb.get("notebook_id")) for nb in nb_list()}, nb_id, "il notebook", "nb_list")


def nb_describe(nb_id: str) -> str:
    """Riassunto AI-generated del notebook. Ritorna il testo."""
    p = _run(["notebook", "describe", _P(nb_id)], timeout=120)
    return p.stdout or ""


# ============================================================
# source CRUD
# ============================================================

def source_list(nb_id: str) -> list[dict]:
    """Lista tutte le fonti di un notebook."""
    return list(_run_json(["source", "list", _P(nb_id)]))


def _source_id_of(s: dict) -> str:
    return s.get("id") or s.get("source_id") or s.get("uuid") or ""


def _source_ids(nb_id: str) -> set[str]:
    """Insieme degli id delle fonti attualmente nel notebook."""
    return {sid for s in source_list(nb_id) if (sid := _source_id_of(s))}


def _add_and_resolve_id(nb_id: str, args: list[str], *, timeout: float) -> str:
    """Esegue un `source add` e ritorna l'id della fonte APPENA creata.

    `nlm source add` non stampa l'id in modo affidabile, quindi lo si ricava
    per differenza: si fotografano gli id prima e dopo l'add. Questo è robusto
    contro l'ordinamento di `source list` — il vecchio `sources[-1]` assumeva
    che l'ultima in lista fosse la nuova, falso con >=2 fonti (era il bug per
    cui source_add_url tornava l'id della fonte testo precedente).

    Limite dichiarato — concorrenza: se un'ALTRA sessione aggiunge una fonte
    allo stesso notebook nella finestra fra i due snapshot (stesso account
    NotebookLM), la differenza può contenere piu di un id. In quel caso non si
    indovina: si logga e si solleva `IdNonDeterminato`. Richiede wait=True
    perché la fonte compaia nello snapshot 'dopo'.
    """
    before = _source_ids(nb_id)
    _run(args, timeout=timeout + 60)
    after = _source_ids(nb_id)
    new = after - before
    if len(new) == 1:
        return next(iter(new))
    # 🔴 NIENTE PIÙ RIPIEGO SULL'ULTIMA DELLA LISTA (22/11/2026). Lo stesso commento qui sopra
    #   dice che «l'ultima in lista è la nuova» è falso; eppure nei due casi ambigui si
    #   restituiva proprio quella, come un id certo. Chi lo riceveva poteva poi rinominare o
    #   cancellare la fonte SBAGLIATA. Ora l'aggiunta è dichiarata riuscita, l'id no.
    if not new:
        log.warning("source add: nessun id nuovo rilevato (nb=%s)", nb_id)
        raise IdNonDeterminato(
            "la fonte è stata inviata ma non compare ancora fra le fonti del notebook: NON "
            "riprovare (la aggiungeresti due volte), leggi source_list fra poco per avere l'id.")
    log.warning("source add: %d id nuovi (nb=%s) — concorrenza sullo stesso account?", len(new), nb_id)
    raise IdNonDeterminato(
        f"la fonte è stata aggiunta, ma nello stesso momento ne sono comparse {len(new)} e non "
        "so quale sia la tua: NON riprovare, leggi source_list per riconoscerla dal titolo.")


def source_add_url(nb_id: str, url: str, *, title: Optional[str] = None,
                   wait: bool = True, timeout: float = 600.0) -> str:
    """Aggiunge una URL come fonte. Se wait=True attende l'indicizzazione."""
    args = ["source", "add", _P(nb_id), "--url", url]
    if title:
        args += ["--title", title]
    if wait:
        args += ["--wait", "--wait-timeout", str(timeout)]
    return _add_and_resolve_id(nb_id, args, timeout=timeout)


def source_add_text(nb_id: str, text: str, title: str, *,
                    wait: bool = True, timeout: float = 600.0) -> str:
    """Aggiunge testo libero come fonte (richiede un titolo).

    H41 — il corpo NON va in argv (process list / /proc/<pid>/cmdline, leggibili
    da ogni utente della VPS: sono contenuti personali). Sopra TEXT_ARGV_MAX lo si
    scrive in un file temporaneo 0600 e lo si passa con `--file`; `nlm` non ha un
    canale stdin (verificato su `nlm source add --help`), quindi il file è la via.
    Il titolo resta in argv: è un'etichetta corta, come per tutte le altre fonti.
    """
    if len(text) <= TEXT_ARGV_MAX:
        args = ["source", "add", _P(nb_id), "--text", text, "--title", title]
        if wait:
            args += ["--wait", "--wait-timeout", str(timeout)]
        return _add_and_resolve_id(nb_id, args, timeout=timeout)

    # mkstemp crea già con permessi 0600 (O_CREAT|O_EXCL): il file col contenuto
    # personale non è leggibile da altri utenti nemmeno per l'istante in cui esiste.
    fd, tmp = tempfile.mkstemp(suffix=".txt", prefix="nb1777-src-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        args = ["source", "add", _P(nb_id), "--file", tmp, "--title", title]
        if wait:
            args += ["--wait", "--wait-timeout", str(timeout)]
        return _add_and_resolve_id(nb_id, args, timeout=timeout)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def source_add_file(nb_id: str, file_path: Union[str, Path], *,
                    title: Optional[str] = None, wait: bool = True, timeout: float = 900.0) -> str:
    """Carica un file locale (PDF, txt, md, ...) come fonte."""
    args = ["source", "add", _P(nb_id), "--file", str(file_path)]
    if title:
        args += ["--title", title]
    if wait:
        args += ["--wait", "--wait-timeout", str(timeout)]
    return _add_and_resolve_id(nb_id, args, timeout=timeout)


def source_add_youtube(nb_id: str, url: str, *, wait: bool = True, timeout: float = 900.0) -> str:
    """Aggiunge un video YouTube come fonte (NotebookLM trascrive automaticamente)."""
    args = ["source", "add", _P(nb_id), "--youtube", url]
    if wait:
        args += ["--wait", "--wait-timeout", str(timeout)]
    return _add_and_resolve_id(nb_id, args, timeout=timeout)


def source_add_drive(nb_id: str, document_id: str, *,
                     doc_type: str = "doc", wait: bool = True, timeout: float = 600.0) -> str:
    """Collega un Google Drive doc come fonte (doc/slides/sheets/pdf)."""
    args = ["source", "add", _P(nb_id), "--drive", document_id, "--type", doc_type]
    if wait:
        args += ["--wait", "--wait-timeout", str(timeout)]
    return _add_and_resolve_id(nb_id, args, timeout=timeout)


def source_delete(nb_id: str, source_id: str) -> None:
    """Elimina una fonte (irreversibile), e controlla nell'elenco del notebook che non ci sia più.

    nlm (0.7.7 → 0.12.0): `source delete SOURCE_IDS... [--confirm]` — la fonte è
    identificata dal solo source_id (globale), NON dal notebook. Passare nb_id
    come primo posizionale lo farebbe interpretare come un source_id da
    cancellare → "Failed to delete sources".
    """
    _run(["source", "delete", _P(source_id), "--confirm"])
    _sparita(lambda: _source_ids(nb_id), source_id, "la fonte", "source_list")


def source_get_content(nb_id: str, source_id: str) -> str:  # noqa: ARG001 (nb_id tenuto per firma MCP)
    """Estrae il contenuto raw di una fonte (no elaborazione AI).

    nlm (0.7.7 → 0.12.0): `source content SOURCE_ID` — un solo posizionale. Il notebook
    non serve (source_id è globale). Passare nb_id → "Got unexpected extra
    argument(s)".
    """
    p = _run(["source", "content", _P(source_id)], timeout=120)
    return p.stdout or ""


def source_contenuto(source_id: str) -> dict:
    """Il testo che NotebookLM ha indicizzato per una fonte, già separato dai metadati
    (P17): {content, title, source_type, char_count}. Per un PDF-immagine è il testo letto
    da Google, per un audio la sua trascrizione. `source_get_content` dà lo stesso JSON
    come testo (senza TTY nlm risponde in JSON), e resta così per il contratto del tool."""
    d = _run_json(["source", "content", _P(source_id)], timeout=120)
    if not isinstance(d, dict):
        raise NLMError(f"`source content` non ha dato un oggetto: {str(d)[:200]}")
    return d


def source_describe(source_id: str) -> dict:
    """Il riassunto di una fonte con le parole chiave, scritto da Gemini (P14, nlm 0.15:
    `source describe SOURCE_ID --json`). Usa la quota di Gemini Notebook."""
    d = _run_json(["source", "describe", _P(source_id)], timeout=120)
    return d if isinstance(d, dict) else {"risultato": d}


# ── P14 (11/10/2026): i lavori in blocco, senza ssh ──────────────────────────────────────
# Il censimento del 21/09 è passato da `ssh + docker exec nlm`: 2.662 chiamate in fila,
# 2 h 53 min. `censisci` fa lo stesso dentro nb1777, come lavoro lungo (P6), e scrive un file
# JSON nella cartella degli artefatti, che si scarica col link firmato (P15). Un errore su
# una fonte si scrive nella fonte e si conta: non ferma il resto.
def _fonte_censita(nb_id: str, f: dict, descrizioni: bool, contenuti: bool) -> dict:
    """Una fonte nel censimento: i suoi dati e, se chiesti, contenuto e descrizione. Un errore
    di nlm resta scritto nella voce (`errore`) e non ferma il giro; la sessione scaduta sì."""
    sid = _source_id_of(f)
    fonte = {"id": sid, "title": f.get("title"), "type": f.get("type"),
             "url": f.get("url")}
    try:
        if contenuti and sid:
            fonte["contenuto"] = source_get_content(nb_id, sid)
        if descrizioni and sid:
            fonte["descrizione"] = source_describe(sid)
    except NLMAuthError:
        raise
    except NLMError as e:
        fonte["errore"] = str(e)[:300]
    return fonte


def censisci(notebook_ids: Optional[list[str]], *, descrizioni: bool = False,
             contenuti: bool = False) -> dict:
    """notebook_ids None = tutti. Ritorna {name, bytes, notebooks, fonti, errori}."""
    if notebook_ids is None:
        nbs = [{"id": str(n.get("id")), "title": n.get("title")} for n in nb_list()
               if isinstance(n, dict) and n.get("id")]
    else:
        nbs = [{"id": nb, "title": None} for nb in notebook_ids]
    errori = n_fonti = 0
    uscita: list[dict] = []
    for nb in nbs:
        voce: dict = {"id": nb["id"], "title": nb["title"], "sources": []}
        try:
            fonti = source_list(nb["id"])
        except NLMAuthError:
            raise                       # la sessione è scaduta: il resto fallirebbe uguale
        except NLMError as e:
            voce["errore"] = str(e)[:300]
            errori += 1
            uscita.append(voce)
            continue
        for f in fonti:
            if not isinstance(f, dict):
                continue
            fonte = _fonte_censita(nb["id"], f, descrizioni, contenuti)
            errori += "errore" in fonte
            voce["sources"].append(fonte)
            n_fonti += 1
        uscita.append(voce)
    ora = datetime.now(timezone.utc)
    tipo = "censimento" if notebook_ids is None else f"export-{safe_artifact_name(nbs[0]['id'])[:12]}"
    nome = f"{tipo}-{ora.strftime('%Y%m%d-%H%M%S')}.json"
    dest = artifacts_dir() / nome
    tmp = dest.with_suffix(".parziale")
    tmp.write_text(json.dumps({"generato": ora.isoformat(timespec="seconds"),
                               "descrizioni": descrizioni, "contenuti": contenuti,
                               "errori": errori, "notebooks": uscita},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(dest)
    return {"name": nome, "bytes": dest.stat().st_size, "notebooks": len(uscita),
            "fonti": n_fonti, "errori": errori}


def source_rename(nb_id: str, source_id: str, new_title: str) -> None:
    """Rinomina una fonte, e rilegge il titolo.

    nlm (0.7.7 → 0.12.0): `source rename -n NOTEBOOK SOURCE_ID TITLE` — il notebook è
    un'opzione OBBLIGATORIA `-n/--notebook`, non un posizionale. Passarlo
    posizionale → "Missing option --notebook".
    """
    _run(["source", "rename", "-n", nb_id, _P(source_id), _P(new_title)])
    _rinominata(lambda: source_list(nb_id), _source_id_of, source_id, new_title)


# ── P20 (11/10/2026): la fedeltà delle scritture ─────────────────────────────────────────
# NotebookLM non ha una «modifica» delle fonti: una fonte di testo o URL si sostituisce
# aggiungendo la nuova e togliendo la vecchia. L'ordine è la garanzia: prima si aggiunge,
# e se fallisce la vecchia resta intatta; poi si cancella, e se fallisce restano DUE fonti
# (lo si dice) invece di nessuna. L'id cambia sempre, e lo si dice.
# Le fonti Drive invece si aggiornano sul posto (sync), con lo stesso id.

def source_replace(nb_id: str, source_id: str, *, text: Optional[str] = None,
                   url: Optional[str] = None, title: Optional[str] = None,
                   wait: bool = True, timeout: float = 600.0) -> dict:
    """Sostituisce una fonte con un testo nuovo o un URL nuovo (uno dei due)."""
    if (text is None) == (url is None):
        raise ValueError("dammi il testo nuovo OPPURE l'url nuovo, uno dei due")
    vecchia = next((f for f in source_list(nb_id) if _source_id_of(f) == source_id), None)
    if vecchia is None:
        raise ArgomentoNonValido(f"la fonte {source_id} non è nel notebook {nb_id}: "
                                 "source_list dà gli id che ci sono")
    titolo = title or str(vecchia.get("title") or "") or "fonte"
    if text is not None:
        nuovo = source_add_text(nb_id, text, titolo, wait=wait, timeout=timeout)
    else:
        nuovo = source_add_url(nb_id, str(url), title=title, wait=wait, timeout=timeout)
    out: dict = {"source_id": nuovo, "sostituita": source_id, "id_cambiato": True,
                 "titolo": titolo, "vecchia_cancellata": False}
    try:
        source_delete(nb_id, source_id)
        out["vecchia_cancellata"] = True
    except NLMError as exc:
        out["avviso"] = (f"la fonte nuova c'è, ma la vecchia non si è cancellata ({exc}): "
                         f"ora ci sono tutte e due. Toglila con source_delete({source_id!r}).")
    return out


def source_drive_stato(nb_id: str) -> list[dict]:
    """Le fonti Drive di un notebook e se sono indietro rispetto al documento su Drive.

    Da `source list --drive --json`, che controlla la freschezza fonte per fonte. NON da
    `source stale`, che fino alla 0.15.x non chiamava il controllo (corretto a monte nella
    0.16.1): qui serve lo stato di tutte le fonti Drive, non solo di quelle indietro."""
    out = []
    for f in _run_json(["source", "list", _P(nb_id), "--drive"], timeout=180):
        if not isinstance(f, dict) or f.get("is_fresh") is None:
            continue                       # non è una fonte Drive (il controllo non si applica)
        out.append({"source_id": _source_id_of(f), "title": f.get("title"),
                    "tipo": f.get("type") or f.get("source_type"),
                    "indietro": not f.get("is_fresh")})
    return out


def source_sync_drive(nb_id: str, source_ids: list[str]) -> dict:
    """Riallinea a Drive le fonti indicate (stesso id, contenuto nuovo)."""
    ids = [i.strip() for i in source_ids if i and i.strip()]
    if not ids:
        return {"chieste": 0, "sincronizzate": 0}
    p = _run(["source", "sync", _P(nb_id), "--source-ids", ",".join(ids), "--confirm"],
             timeout=300)
    m = re.search(r"Synced (\d+) source", p.stdout or "")
    return {"chieste": len(ids), "sincronizzate": int(m.group(1)) if m else None,
            "source_ids": ids}


# ============================================================
# chat (notebook_query)
# ============================================================

# NotebookLM scrive anche gli intervalli: [32-34], [7, 48-50]. Senza, un paragrafo citato
# risultava «generato dal modello» (trovato da Trama il 07/11 su un notebook vero).
_MARCATORE_CITAZIONE = re.compile(r"\[\d+(?:\s*[-–]\s*\d+)?(?:\s*,\s*\d+(?:\s*[-–]\s*\d+)?)*\]")
# Una riga di sola struttura: titolo, separatore, titoletto in grassetto. Non afferma niente,
# quindi non è un paragrafo «senza citazioni».
_RIGA_DI_STRUTTURA = re.compile(r"\s*(?:#{1,6}\s.*|[-*_]{3,}|\*\*[^*]+\*\*:?)\s*")


def _solo_struttura(paragrafo: str) -> bool:
    return all(_RIGA_DI_STRUTTURA.fullmatch(r) for r in paragrafo.splitlines() if r.strip())


def _proietta_query(data: dict, *, verbose: bool) -> dict:
    """Proiezione della risposta di NotebookLM — due cure, stessa issue (#275).

    1. COMPATTA di default (stesso patto del fix #42 sugli artefatti studio,
       misurato il 05/09: una risposta da 78k char, quasi tutta `cited_text`):
       le `references` portano un'anteprima, il testo citato integrale arriva
       solo con `verbose=True`.
    2. IL NON-CITATO SI VEDE: l'`answer` porta i marcatori [n] delle citazioni,
       quindi i paragrafi SENZA marcatore sono individuabili strutturalmente —
       generazione del modello a valle, non lettura delle fonti (caso vivo del
       05/09: una sezione «di ricerca» con dati di enti mai presenti nelle
       fonti). Non si cancella niente (lo strip sbaglierebbe sul contenuto
       buono): si conta, si anteprima, si dichiara in `nota`.
    """
    out = dict(data)
    refs = out.get("references")
    if isinstance(refs, list):
        if verbose:
            out["references"] = refs
        else:
            out["references"] = [
                {"citation_number": r.get("citation_number"),
                 "source_id": r.get("source_id"),
                 "anteprima": (r.get("cited_text") or "")[:160]}
                for r in refs if isinstance(r, dict)]
    su = out.get("sources_used")
    if isinstance(su, list):
        visti: list = []
        for s in su:
            if s not in visti:
                visti.append(s)
        out["sources_used"] = visti
    answer = out.get("answer")
    if isinstance(answer, str) and answer.strip():
        paragrafi = [pz.strip() for pz in answer.split("\n\n")
                     if pz.strip() and not _solo_struttura(pz)]
        scoperti = [pz for pz in paragrafi
                    if not _MARCATORE_CITAZIONE.search(pz)]
        if scoperti:
            out["senza_citazioni"] = {
                "paragrafi": len(scoperti),
                "su_totale": len(paragrafi),
                "anteprime": [pz[:120] for pz in scoperti[:5]],
            }
            out["nota"] = ("i paragrafi elencati in `senza_citazioni` non portano "
                           "marcatori [n]: sono generati dal modello, non letti "
                           "dalle fonti — trattali come ipotesi, non come fatti")
    return out


def notebook_query(nb_id: str, question: str, *,
                   source_ids: Optional[list[str]] = None,
                   conversation_id: Optional[str] = None,
                   verbose: bool = False,
                   timeout: float = 240.0) -> dict:  # RAG su notebook grandi può essere lento
    """Pone una domanda alla chat del notebook. Ritorna {answer, references,
    sources_used, senza_citazioni?, nota?} in proiezione compatta (#275);
    `verbose=True` per il testo citato integrale."""
    args = ["query", "notebook", _P(nb_id), _P(question), "--json", "--timeout", str(timeout)]
    if source_ids:
        args += ["--source-ids", ",".join(source_ids)]
    if conversation_id:
        args += ["--conversation-id", conversation_id]
    data = _run_json(args, timeout=timeout + 30)
    if not isinstance(data, dict):
        return {"raw": data}
    return _proietta_query(data, verbose=verbose)


# ============================================================
# transcribe — NotebookLM come motore OCR/estrazione (doer + checker)
# ============================================================

_TRANSCRIBE_PROMPT = (
    "Riporta INTEGRALMENTE e VERBATIM tutto il contenuto testuale di questo "
    "documento/immagine, nell'ordine originale. NON riassumere, NON commentare, "
    "NON aggiungere nulla di tuo: solo il testo così com'è."
)
_VERIFY_PROMPT = (
    "Il testo che hai appena trascritto è completo e fedele all'originale? "
    "Segnala in 2-3 righe eventuali parti mancanti, tabelle, numeri o passaggi "
    "incerti o poco leggibili. Se è tutto fedele, dillo esplicitamente."
)


def _delete_notebook_with_retry(nb_id: str, *, attempts: int = 3, backoff: float = 1.0) -> None:
    """`nb_delete` con qualche tentativo: la cancellazione di un notebook su
    NotebookLM può fallire per un errore transiente (rete, rate-limit, 5xx). Si
    riprova `attempts` volte con backoff lineare; se fallisce ancora, si rilancia
    l'ultima NLMError e decide il chiamante. Usato sia dalla pulizia dell'OCR sia
    dallo sweep di recupero (H40)."""
    last: Optional[NLMError] = None
    for i in range(attempts):
        try:
            nb_delete(nb_id)
            return
        except NLMError as exc:
            last = exc
            if i < attempts - 1:
                time.sleep(backoff * (i + 1))
    raise last if last is not None else NLMError(f"delete fallita: {nb_id}")


def _parse_iso8601(ts: Optional[str]) -> Optional[float]:
    """ISO-8601 (es. '2026-07-14T13:44:58Z') → epoch secondi UTC; None se assente
    o non parsabile. `nlm notebook list --json` espone `updated_at` in questa forma
    (verificato dal vivo); è il segnale d'età usato dallo sweep."""
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError):
        return None


def transcribe_document(file_path: Union[str, Path], *, title: Optional[str] = None,
                        verify: bool = False, timeout: float = 600.0) -> dict:
    """Estrae il testo di un file via NotebookLM (multimodale → legge anche le
    immagini/scansioni che pypdf non sa fare, e trascrive l'audio).

    Crea un notebook scratch usa-e-getta, aggiunge il file (NotebookLM lo
    processa), ne prende il testo, opzionalmente chiede una verifica di fedeltà
    (NotebookLM controlla il proprio lavoro), poi cancella lo scratch.
    Ritorna {text, chars, metodo, cleanup_ok, fonte_tipo?, verification?}.

    P17 (11/10/2026): il testo viene da `source content` (`metodo: "contenuto"`), cioè ciò
    che NotebookLM ha indicizzato, senza un modello che lo riscriva per rispondere a una
    domanda, e con una chiamata in meno. La lunghezza NON è il guadagno: misurato sulla VPS
    su due audio dello Studio, contenuto e domanda danno quasi le stesse parole (315 contro
    338 su 3,8 MB, 2.306 contro 2.489 su 30 MB). Se il contenuto è vuoto o la chiamata
    fallisce si torna alla domanda di trascrizione (`metodo: "domanda"`), che era l'unico
    modo fino alla 0.84.

    H40 — `cleanup_ok` dice al chiamante se lo scratch è stato davvero cancellato.
    Il documento OCR-ato vive dentro quel notebook: se la delete fallisce (anche
    dopo i retry) resta su Google. In quel caso `cleanup_ok=False` e il notebook
    (prefisso INGEST_NB_PREFIX) sarà recuperato più tardi da sweep_ingest_notebooks().
    La pulizia gira SEMPRE, anche se la trascrizione stessa solleva.

    NB: la trascrizione è generata da LLM, non è OCR deterministico → su layout
    complessi può omettere/allucinare. La query di verifica (`verify=True`) serve
    a segnalarlo.
    """
    path = Path(file_path)
    out: dict = {"text": "", "chars": 0, "cleanup_ok": False}
    nb = nb_create(f"{INGEST_NB_PREFIX}{os.urandom(4).hex()}")
    try:
        sid = source_add_file(nb, path, title=title or path.name, wait=True, timeout=timeout)
        text = ""
        if sid:
            try:
                c = source_contenuto(sid)
                text = str(c.get("content") or "").strip()
                if c.get("source_type"):
                    out["fonte_tipo"] = str(c["source_type"])
            except NLMAuthError:
                raise                   # una sessione scaduta: anche la domanda fallirebbe
            except NLMError as exc:
                log.warning("transcribe: `source content` fallito (%s), provo la domanda", exc)
        out["metodo"] = "contenuto"
        if not text:
            q = notebook_query(nb, _TRANSCRIBE_PROMPT, timeout=timeout)
            text = (q.get("answer") if isinstance(q, dict) else None) or ""
            out["metodo"] = "domanda"
        out["text"] = text
        out["chars"] = len(text)
        if verify and text:
            v = notebook_query(nb, _VERIFY_PROMPT, timeout=timeout)
            out["verification"] = (v.get("answer") if isinstance(v, dict) else None) or ""
    finally:
        try:
            _delete_notebook_with_retry(nb)
            out["cleanup_ok"] = True
        except NLMError as exc:
            log.warning(
                "transcribe: cleanup scratch nb FALLITO dopo i retry (%s): %s — il "
                "documento resta su NotebookLM; recuperabile con sweep_ingest_notebooks()",
                nb, exc)
    return out


def sweep_ingest_notebooks(*, older_than_s: float = 3600.0, max_deletes: int = 50) -> dict:
    """Recupera i notebook scratch '`_ingest_`*' rimasti orfani (H40).

    Uno scratch dell'OCR (transcribe_document) che non è stato cancellato — perché
    `nb_delete` ha fallito anche coi retry — resta su NotebookLM col documento
    dentro. Questo sweep li elimina: prende i notebook col prefisso INGEST_NB_PREFIX
    la cui ultima attività (`updated_at`) è più vecchia di `older_than_s`, e li
    cancella (con retry). La soglia PROTEGGE una trascrizione ancora in corso
    (updated_at recente): non toccare quella. Uno scratch senza timestamp è un
    orfano non databile → si considera vecchio e si recupera.

    Richiamabile a mano, da `doctor`, o da un timer periodico. Ritorna un
    resoconto: {candidates, deleted:[id], failed:[{id,error}], skipped_recent,
    swept_ok}.
    """
    now = time.time()
    candidates: list[str] = []
    skipped_recent = 0
    for nb in nb_list():
        if not (nb.get("title") or "").startswith(INGEST_NB_PREFIX):
            continue
        nb_id = nb.get("id") or nb.get("notebook_id") or ""
        if not nb_id:
            continue
        age = _parse_iso8601(nb.get("updated_at") or nb.get("created_at"))
        if age is not None and (now - age) < older_than_s:
            skipped_recent += 1
            continue
        candidates.append(nb_id)

    deleted: list[str] = []
    failed: list[dict] = []
    for nb_id in candidates[:max_deletes]:
        try:
            _delete_notebook_with_retry(nb_id)
            deleted.append(nb_id)
        except NLMError as exc:
            failed.append({"id": nb_id, "error": str(exc)})
    return {
        "candidates": len(candidates),
        "deleted": deleted,
        "failed": failed,
        "skipped_recent": skipped_recent,
        "swept_ok": not failed,
    }


# ============================================================
# studio — create (i 9 artefatti)
# ============================================================

def _attach_source_ids(args: list[str], source_ids: Optional[list[str]]) -> list[str]:
    if source_ids:
        args += ["--source-ids", ",".join(source_ids)]
    return args


def studio_create_audio(nb_id: str, *,
                        format: str = "deep_dive",
                        length: str = "default",
                        language: str = "it",
                        focus: Optional[str] = None,
                        source_ids: Optional[list[str]] = None) -> str:
    """audio (Audio Overview).
    format: deep_dive | brief | critique | debate
    length: short | default | long
    ATTENZIONE: rate-limit free tier ~2-3 al giorno.
    """
    args = ["audio", "create", _P(nb_id),
            "--format", format, "--length", length, "--language", language, "--confirm"]
    if focus:
        args += ["--focus", focus]
    _attach_source_ids(args, source_ids)
    return _create_and_resolve_artifact_id(nb_id, args, "audio", timeout=300)


def studio_create_video(nb_id: str, *,
                        format: str = "explainer",
                        style: str = "auto_select",
                        style_prompt: Optional[str] = None,
                        focus: Optional[str] = None,
                        language: str = "it",
                        source_ids: Optional[list[str]] = None) -> str:
    """video (Video Overview).
    format: explainer | brief | cinematic
    style: auto_select | custom | classic | whiteboard | kawaii | anime | watercolor | retro_print | heritage | paper_craft
    Per cinematic: usa `focus` come full steering prompt (style_prompt mappa lì).
    """
    args = ["video", "create", _P(nb_id),
            "--format", format, "--style", style, "--language", language, "--confirm"]
    if style_prompt:
        args += ["--style-prompt", style_prompt]
    if focus:
        args += ["--focus", focus]
    _attach_source_ids(args, source_ids)
    return _create_and_resolve_artifact_id(nb_id, args, "video", timeout=300)


def studio_create_slides(nb_id: str, *,
                         format: str = "detailed_deck",
                         length: str = "default",
                         focus: Optional[str] = None,
                         language: str = "it",
                         source_ids: Optional[list[str]] = None) -> str:
    """slides (Slide Deck).
    format: detailed_deck | presenter_slides
    length: short | default
    """
    args = ["slides", "create", _P(nb_id),
            "--format", format, "--length", length, "--language", language, "--confirm"]
    if focus:
        args += ["--focus", focus]
    _attach_source_ids(args, source_ids)
    return _create_and_resolve_artifact_id(nb_id, args, "slides", timeout=300)


def studio_create_mindmap(nb_id: str, *,
                          title: str = "Mind Map",
                          source_ids: Optional[list[str]] = None) -> str:
    """mindmap (Mind Map).
    NOTA: title/language/focus IGNORATI dal motore — il risultato è sempre in inglese.
    """
    args = ["mindmap", "create", _P(nb_id), "--title", title, "--confirm"]
    _attach_source_ids(args, source_ids)
    return _create_and_resolve_artifact_id(nb_id, args, "mindmap", timeout=240)


def studio_create_infographic(nb_id: str, *,
                              orientation: str = "landscape",
                              detail: str = "standard",
                              style: str = "auto_select",
                              focus: Optional[str] = None,
                              language: str = "it",
                              source_ids: Optional[list[str]] = None) -> str:
    """infographic (Infographic, immagine PNG).
    orientation: landscape | portrait | square
    detail: concise | standard | detailed
    style: auto_select | sketch_note | professional | bento_grid | editorial | instructional | bricks | clay | anime | kawaii | scientific
    NOTA: testo dentro l'immagine spesso con refusi (limite del modello image-gen).
    """
    args = ["infographic", "create", _P(nb_id),
            "--orientation", orientation, "--detail", detail, "--style", style,
            "--language", language, "--confirm"]
    if focus:
        args += ["--focus", focus]
    _attach_source_ids(args, source_ids)
    return _create_and_resolve_artifact_id(nb_id, args, "infographic", timeout=300)


def studio_create_data_table(nb_id: str, description: str, *,
                             language: str = "it",
                             source_ids: Optional[list[str]] = None) -> str:
    """data_table (Data Table).
    `description` è OBBLIGATORIA (descrive le colonne richieste).
    Es: "Tabella con: Nome concetto, Definizione breve, Citazione dalla fonte."
    """
    args = ["data-table", "create", _P(nb_id), _P(description),
            "--language", language, "--confirm"]
    _attach_source_ids(args, source_ids)
    return _create_and_resolve_artifact_id(nb_id, args, "data_table", timeout=240)


def studio_create_report(nb_id: str, *,
                         format: str = "Briefing Doc",
                         prompt: Optional[str] = None,
                         language: str = "it",
                         source_ids: Optional[list[str]] = None) -> str:
    """report (Report markdown).
    format: 'Briefing Doc' | 'Study Guide' | 'Blog Post' | 'Create Your Own'
    Per 'Create Your Own' il parametro `prompt` è OBBLIGATORIO.
    """
    if format == "Create Your Own" and not prompt:
        raise ArgomentoNonValido("report format='Create Your Own' richiede `prompt` non vuoto: "
                                 "scrivi cosa deve contenere il report, o scegli un altro format")
    args = ["report", "create", _P(nb_id),
            "--format", format, "--language", language, "--confirm"]
    if prompt:
        args += ["--prompt", prompt]
    _attach_source_ids(args, source_ids)
    return _create_and_resolve_artifact_id(nb_id, args, "report", timeout=240)


def studio_create_quiz(nb_id: str, *,
                       count: int = 10,
                       difficulty: int = 2,
                       focus: Optional[str] = None,
                       source_ids: Optional[list[str]] = None) -> str:
    """quiz (Quiz).
    count: numero di domande (CLI default 2, qui pushiamo a 10)
    difficulty: 1=easy ... 5=hard
    """
    args = ["quiz", "create", _P(nb_id),
            "--count", str(count), "--difficulty", str(difficulty), "--confirm"]
    if focus:
        args += ["--focus", focus]
    _attach_source_ids(args, source_ids)
    return _create_and_resolve_artifact_id(nb_id, args, "quiz", timeout=240)


def studio_create_flashcards(nb_id: str, *,
                             difficulty: str = "medium",
                             focus: Optional[str] = None,
                             source_ids: Optional[list[str]] = None) -> str:
    """flashcards (Flashcards).
    difficulty: easy | medium | hard
    """
    args = ["flashcards", "create", _P(nb_id),
            "--difficulty", difficulty, "--confirm"]
    if focus:
        args += ["--focus", focus]
    _attach_source_ids(args, source_ids)
    return _create_and_resolve_artifact_id(nb_id, args, "flashcards", timeout=240)


# ============================================================
# studio — status / wait
# ============================================================

def _artifact_id_of(a: dict) -> str:
    return a.get("id") or a.get("artifact_id") or ""


def _artifact_compact(a: dict) -> dict:
    """Proiezione compatta di un artefatto studio: id/type/status + un `label`
    (il titolo o, se manca, i primi 80 char del focus). Gli artefatti creati dalla pagina di
    NotebookLM il focus non ce l'hanno: col solo focus nove artefatti avevano `label` vuoto
    (07/11). Il focus intero (`custom_instructions`, 4-6 KB
    per un podcast) resta FUORI: è ~85:1 di rumore e il risultato di un tool MCP
    entra inline nel contesto, non paginabile. Il label basta a riconoscerlo —
    ed è indispensabile, perché senza è l'unico modo di distinguere due artefatti
    dello stesso tipo."""
    return {
        "id": _artifact_id_of(a),
        "type": a.get("type") or a.get("artifact_type"),
        "status": a.get("status") or a.get("state"),
        "label": (a.get("title") or a.get("custom_instructions") or a.get("focus") or "")[:80],
    }


def studio_list(nb_id: str, verbose: bool = False) -> list[dict]:
    """Lista gli artefatti studio di un notebook.

    Default COMPATTO (id/type/status/label): la proiezione la sceglie chi
    consuma, non chi produce. `verbose=True` restituisce il JSON pieno della CLI
    (titolo, focus, date, fonti, indirizzi) — solo quando serve davvero il dettaglio.
    `--full` perché senza la CLI non dà il titolo: stesso tempo (1,6 s, misurato il 07/11),
    e la proiezione compatta non cresce."""
    arts = list(_run_json(["status", "artifacts", _P(nb_id), "--full"]))
    return arts if verbose else [_artifact_compact(a) for a in arts]


def _artifact_ids(nb_id: str) -> set[str]:
    """Insieme degli id degli artefatti studio attualmente nel notebook."""
    return {aid for a in studio_list(nb_id, verbose=True) if (aid := _artifact_id_of(a))}


def _create_and_resolve_artifact_id(nb_id: str, args: list[str], kind: str,
                                    *, timeout: float) -> str:
    """Esegue un `studio create` e ritorna l'id dell'artefatto APPENA creato.

    Stessa cura delle fonti (`_add_and_resolve_id`): l'id NON si ricava
    dall'ordine di `status artifacts` — verificato il 14/07, sei create
    consecutivi tornavano tutti l'id del PRIMO artefatto. Lo si ricava per
    DIFFERENZA: si fotografano gli id prima e dopo il create.

    Limite dichiarato — concorrenza: se un'ALTRA sessione crea un artefatto sullo
    stesso account NotebookLM nella finestra fra i due snapshot, la differenza
    contiene più di un id. Si tenta di disambiguare col `kind` atteso; se resta
    ambiguo si logga e si solleva `IdNonDeterminato`: non si indovina."""
    before = _artifact_ids(nb_id)
    _run(args, timeout=timeout)
    after = _artifact_ids(nb_id)
    new = after - before
    if len(new) == 1:
        return next(iter(new))
    if not new:
        log.warning("studio create (%s): nessun id nuovo (nb=%s)", kind, nb_id)
        raise IdNonDeterminato(
            f"la creazione ({kind}) è stata inviata ma l'artefatto non compare ancora: NON "
            "riprovare (ne partirebbe un altro), leggi studio_list fra poco per avere l'id.")
    # >1 id nuovo: concorrenza sullo stesso account. Disambigua col tipo atteso.
    target = _norm_type(kind)
    typed = [aid for a in studio_list(nb_id, verbose=True)
             if (aid := _artifact_id_of(a)) in new
             and _norm_type(a.get("type") or a.get("artifact_type") or "") == target]
    if len(typed) == 1:
        return typed[0]
    log.warning("studio create (%s): %d id nuovi (nb=%s) — concorrenza?", kind, len(new), nb_id)
    raise IdNonDeterminato(
        f"la creazione ({kind}) è partita, ma sono comparsi {len(new)} artefatti nuovi e non so "
        "quale sia il tuo: NON riprovare, leggi studio_list per riconoscerlo.")


def studio_status(nb_id: str, artifact_id: str, verbose: bool = False) -> dict:
    """Stato di un singolo artefatto (cerca per ID nella lista del NB).

    Default COMPATTO (id/type/status/label): quasi sempre serve solo lo stato.
    `verbose=True` per l'artefatto pieno col focus."""
    for a in studio_list(nb_id, verbose=True):
        if _artifact_id_of(a) == artifact_id:
            return a if verbose else _artifact_compact(a)
    return {}


def studio_wait(nb_id: str, artifact_id: str, *,
                poll_interval: float = 5.0, timeout: float = 600.0,
                restituisci_al_tetto: bool = False) -> dict:
    """Polling fino a stato terminale (completed/failed/error/done) o timeout.

    Con `restituisci_al_tetto` (il tool MCP, S12) il tetto non è un errore: si restituisce
    l'ultimo stato con `in_corso: True`, e chi chiama riprova. Da claude.ai una chiamata
    oltre ~30 s cade, e un «tool call failed» su un'attesa normale è rumore."""
    deadline = time.time() + timeout
    last: dict = {}
    while True:
        last = studio_status(nb_id, artifact_id)
        state = _norm_type(last.get("status") or last.get("state") or "")
        if state in ("completed", "failed", "error", "done", "ready"):
            return last
        if time.time() >= deadline:
            break
        # mai oltre il tetto: con `poll_interval=60` e tetto 25 s si dormiva 60 s, e da
        # claude.ai la chiamata cadeva (il caso che il tetto doveva evitare)
        time.sleep(max(0.0, min(float(poll_interval), deadline - time.time())))
    if restituisci_al_tetto:
        if not last:
            # un id che nel notebook non c'è NON è «in corso»: prima lo si diceva per sempre
            return {"in_corso": True, "trovato": False,
                    "nota": "nel notebook non c'è un artefatto con questo id: se l'hai appena "
                            "creato richiama fra poco, altrimenti controlla l'id con studio_list"}
        return {**last, "in_corso": True,
                "nota": "l'artefatto non è ancora pronto: richiama studio_wait (o studio_status)"}
    raise AttesaScaduta(f"studio_wait timeout {timeout}s su {artifact_id}; ultimo stato: {last}")


def studio_delete(nb_id: str, artifact_id: str) -> None:
    """Cancella un artefatto studio (irreversibile), e controlla nell'elenco che non ci sia più."""
    _run(["studio", "delete", _P(nb_id), _P(artifact_id), "--confirm"])
    _sparita(lambda: _artifact_ids(nb_id), artifact_id, "l'artefatto", "studio_list")


def studio_rename(nb_id: str, artifact_id: str, new_title: str) -> None:
    # nlm (0.7 → 0.12): `studio rename ARTIFACT_ID NEW_TITLE` — l'artifact id è globale,
    # niente notebook (a differenza di `studio delete`, che invece lo vuole).
    # nb_id serve a rileggere il titolo ma NON si inoltra alla CLI: prima
    # veniva passato come posizionale e slittava gli argomenti (studio_rename era
    # inutilizzabile — "unexpected extra argument").
    _run(["studio", "rename", _P(artifact_id), _P(new_title)])
    _rinominata(lambda: studio_list(nb_id, verbose=True), _artifact_id_of, artifact_id, new_title)


# ============================================================
# studio — download (i 9 tipi)
# ============================================================

def studio_download(kind: str, nb_id: str, output_path: Union[str, Path], *,
                    artifact_id: Optional[str] = None) -> Path:
    """Scarica un artefatto sul filesystem. `kind` è il nome canonico interno (audio/video/...)."""
    cli_kind = _CLI_DOWNLOAD.get(kind)
    if not cli_kind:
        raise ArgomentoNonValido(
            f"download: tipo non riconosciuto '{kind}'. Validi: {list(_CLI_DOWNLOAD)}")
    # Il path del chiamante vale come NOME, non come destinazione (H6-bis, in cima
    # al file): il file nasce nella directory degli artefatti e da nessun'altra parte.
    output_path = artifacts_dir() / safe_artifact_name(output_path)
    fai_posto_agli_artefatti()
    # nlm (0.7.7 → 0.12.0): `download <kind> NOTEBOOK_ID [-o PATH] [--id ARTIFACT]`. NON
    # esiste `--no-progress` (era il motivo per cui studio_download falliva a
    # valle: nel test MCP originale il blocco-approvazione lo mascherava).
    args = ["download", cli_kind, _P(nb_id), "--output", str(output_path)]
    if artifact_id:
        args += ["--id", artifact_id]
    _run(args, timeout=900)
    # 🔴 SI PROVA CHE IL FILE C'È, non si promette perché il comando è uscito 0.
    #   Prima qui c'era `return output_path` subito dopo `_run`: il valore di ritorno era
    #   *il path che il chiamante aveva chiesto*, non un fatto osservato. Un `nlm` che esce
    #   0 senza scrivere — o che scrive altrove — produceva una funzione che restituisce
    #   un percorso valido verso il nulla, e l'errore compariva molto più a valle, addosso
    #   a chi apriva il file.
    #   ⚠️ E succede davvero: questa funzione scrive sul filesystem del SERVER, non su
    #   quello di chi la chiama. Un chiamante remoto che passa un suo path locale ottiene
    #   `[Errno 13]` se la cartella non è scrivibile — ma se il path ESISTE anche sul
    #   server (es. `/tmp`), il comando riesce, il file finisce là, e il chiamante riceve
    #   un percorso che sulla SUA macchina non esiste. Il successo era l'exit di `nlm`.
    if not output_path.exists():
        raise NLMError(
            f"download: `nlm` è uscito senza errore ma {output_path} non esiste. "
            "Nota: il file viene scritto sul filesystem del SERVER, nella directory "
            "degli artefatti — non sul disco di chi chiama.")
    if output_path.stat().st_size == 0:
        # Un file vuoto è peggio di un file assente: ha il nome giusto e passa ogni
        # controllo di esistenza. Chi lo carica come fonte ottiene un artefatto muto.
        raise NLMError(f"download: {output_path} esiste ma è VUOTO (0 byte).")
    return output_path


def artifact_list() -> list[dict]:
    """Gli artefatti presenti, dal più recente. Solo file regolari: niente sotto-directory."""
    out: list[dict] = []
    for p in artifacts_dir().iterdir():
        if not p.is_file():
            continue
        st = p.stat()
        out.append({
            "name": p.name,
            "bytes": st.st_size,
            "mtime": datetime.fromtimestamp(
                st.st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        })
    return sorted(out, key=lambda d: d["mtime"], reverse=True)


def artifact_path(name: str) -> Path:
    """Path di UN artefatto da servire. Alza se il nome esce dalla directory o non c'è.

    Il nome passa da `safe_artifact_name` (che già toglie ogni componente di directory)
    e POI si verifica che il risolto stia davvero dentro: due controlli sullo stesso
    fatto, perché qui l'input arriva da fuori e il primo è una normalizzazione, non
    una guardia. Se un giorno la normalizzazione cambia, la guardia resta.
    """
    base = artifacts_dir().resolve()
    p = (base / safe_artifact_name(name)).resolve()
    if p.parent != base:
        raise ArgomentoNonValido(f"artefatto: nome non ammesso '{name}'.")
    if not p.is_file():
        raise ArgomentoNonValido(f"artefatto: '{p.name}' non esiste fra quelli scaricati.")
    return p


def studio_download_audio(nb_id, out, *, artifact_id=None): return studio_download("audio", nb_id, out, artifact_id=artifact_id)
def studio_download_video(nb_id, out, *, artifact_id=None): return studio_download("video", nb_id, out, artifact_id=artifact_id)
def studio_download_slides(nb_id, out, *, artifact_id=None): return studio_download("slides", nb_id, out, artifact_id=artifact_id)
def studio_download_mindmap(nb_id, out, *, artifact_id=None): return studio_download("mindmap", nb_id, out, artifact_id=artifact_id)
def studio_download_infographic(nb_id, out, *, artifact_id=None): return studio_download("infographic", nb_id, out, artifact_id=artifact_id)
def studio_download_data_table(nb_id, out, *, artifact_id=None): return studio_download("data_table", nb_id, out, artifact_id=artifact_id)
def studio_download_report(nb_id, out, *, artifact_id=None): return studio_download("report", nb_id, out, artifact_id=artifact_id)
def studio_download_quiz(nb_id, out, *, artifact_id=None): return studio_download("quiz", nb_id, out, artifact_id=artifact_id)
def studio_download_flashcards(nb_id, out, *, artifact_id=None): return studio_download("flashcards", nb_id, out, artifact_id=artifact_id)


# ============================================================
# studio — export (Docs / Sheets)
# ============================================================

def studio_export_to_docs(nb_id: str, artifact_id: str, *, title: Optional[str] = None) -> str:
    """Esporta un Report su Google Docs. Ritorna l'URL del doc (o l'output raw)."""
    args = ["export", "to-docs", _P(nb_id), _P(artifact_id)]
    if title:
        args += ["--title", title]
    p = _run(args, timeout=120)
    m = re.search(r"https?://[^\s]+", p.stdout or "")
    return m.group(0) if m else (p.stdout or "").strip()


def studio_export_to_sheets(nb_id: str, artifact_id: str, *, title: Optional[str] = None) -> str:
    """Esporta una Data Table su Google Sheets. Ritorna l'URL del foglio."""
    args = ["export", "to-sheets", _P(nb_id), _P(artifact_id)]
    if title:
        args += ["--title", title]
    p = _run(args, timeout=120)
    m = re.search(r"https?://[^\s]+", p.stdout or "")
    return m.group(0) if m else (p.stdout or "").strip()


# ============================================================
# bulk — i 9 in colpo solo
# ============================================================

def studio_create_all_9(nb_id: str, *,
                        source_ids: Optional[list[str]] = None,
                        language: str = "it",
                        data_table_description: str = "Tabella con: Concetto, Definizione, Citazione dalla fonte.",
                        report_format: str = "Study Guide",
                        wait: bool = False,
                        skip: tuple[str, ...] = ()) -> dict[str, str]:
    """Crea tutti e 9 gli artefatti in sequenza.

    Ritorna {tipo: artifact_id_o_messaggio_errore}.

    Parametri:
      skip: tipi da saltare (es. ('audio',) per evitare il rate-limit).
      wait: se True attende il completamento di ogni artefatto prima del prossimo.
            False (default) lancia e ritorna subito gli ID (gli asincroni
            continuano in background sul cloud di NotebookLM).
    """
    results: dict[str, str] = {}
    skip_set = set(skip)
    plan = [
        ("audio",       lambda: studio_create_audio(nb_id, language=language, source_ids=source_ids)),
        ("video",       lambda: studio_create_video(nb_id, language=language, source_ids=source_ids)),
        ("slides",      lambda: studio_create_slides(nb_id, language=language, source_ids=source_ids)),
        ("mindmap",     lambda: studio_create_mindmap(nb_id, source_ids=source_ids)),
        ("infographic", lambda: studio_create_infographic(nb_id, language=language, source_ids=source_ids)),
        ("data_table",  lambda: studio_create_data_table(nb_id, data_table_description, language=language, source_ids=source_ids)),
        ("report",      lambda: studio_create_report(nb_id, format=report_format, language=language, source_ids=source_ids)),
        ("quiz",        lambda: studio_create_quiz(nb_id, count=10, source_ids=source_ids)),
        ("flashcards",  lambda: studio_create_flashcards(nb_id, source_ids=source_ids)),
    ]
    for kind, fn in plan:
        if kind in skip_set:
            results[kind] = "SKIPPED"
            continue
        try:
            aid = fn()
            results[kind] = aid or "?"
            if wait and aid:
                studio_wait(nb_id, aid, timeout=900)
        except NLMError as e:
            results[kind] = f"ERROR: {e}"
        except Exception as e:
            results[kind] = f"ERROR: {type(e).__name__}: {e}"
    return results


# ============================================================
# self-check / doctor
# ============================================================

# ============================================================
# P7 (10/10/2026): ricerca approfondita, note, cronologia della chat
# ============================================================
# Le forme vengono dalla prova dal vivo del 10/10 su un notebook di prova (poi cancellato).

RICERCA_FONTI = ("web", "drive")
RICERCA_MODI = ("fast", "deep")
_REPORT_COMPATTO = 1500
_RADICE_SERVIZIO = Path(__file__).resolve().parents[1]


def _run_ricerca(args: list[str], *, timeout: float) -> dict:
    """Lancia `python -m app.ricerca_nlm` (il livello services di nlm, che dà JSON) come
    `_run` lancia `nlm`: stesso timeout, stessa classificazione dell'auth scaduta."""
    cmd = [sys.executable, "-m", "app.ricerca_nlm", *_argv(args)]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           cwd=str(_RADICE_SERVIZIO))
    except subprocess.TimeoutExpired as e:
        raise NLMError(f"timeout {timeout}s sulla ricerca ({args[0]})") from e
    if p.returncode != 0:
        msg = (p.stderr or "").strip() or (p.stdout or "").strip()
        if classifica_errore(msg) == "auth_scaduta":
            raise NLMAuthError(MSG_AUTH_SCADUTA)
        raise NLMError(f"ricerca {args[0]}: {msg[-400:]}")
    try:
        out = json.loads((p.stdout or "").strip() or "{}")
    except json.JSONDecodeError as e:
        raise NLMError(f"ricerca {args[0]}: JSON illeggibile ({e})") from e
    return out if isinstance(out, dict) else {"risultato": out}


def research_start(nb_id: str, query: str, *, source: str = "web", mode: str = "fast") -> dict:
    """Avvia una ricerca di fonti nuove (web o Drive). Non tocca il notebook: trova."""
    if source not in RICERCA_FONTI:
        raise ArgomentoNonValido(f"source {source!r}: vale {' o '.join(RICERCA_FONTI)}")
    if mode not in RICERCA_MODI:
        raise ArgomentoNonValido(
            f"mode {mode!r}: vale fast (~30 s, ~10 fonti) o deep (~5 min, ~40 fonti)")
    if mode == "deep" and source != "web":
        raise ArgomentoNonValido(
            "la ricerca deep cerca solo sul web: usa source='web' o mode='fast'")
    return _run_ricerca(["start", _P(nb_id), _P(query), "--source", source, "--mode", mode], timeout=120)


def research_status(nb_id: str, task_id: str = "", *, verbose: bool = False) -> dict:
    """Lo stato di una ricerca, con le fonti trovate in forma compatta."""
    d = _run_ricerca(["status", _P(nb_id)] + (["--task-id", task_id] if task_id else []), timeout=90)
    out: dict = {"status": d.get("status"), "task_id": d.get("task_id") or task_id or None,
                 "sources_found": d.get("sources_found", 0), "sources": []}
    for f in d.get("sources") or []:
        if isinstance(f, dict) and "index" in f:
            voce = {"index": f.get("index"), "title": f.get("title"), "url": f.get("url"),
                    "tipo": f.get("result_type_name"), "cited": bool(f.get("cited"))}
            if verbose:
                voce["description"] = f.get("description")
            out["sources"].append(voce)
    report = str(d.get("report") or "")
    if report:
        out["report"] = report if verbose or len(report) <= _REPORT_COMPATTO else (
            report[:_REPORT_COMPATTO] + "…[troncato: verbose=True per il report intero]")
    stato = out["status"]
    if stato == "no_research" and task_id:
        # misurato il 10/10: il primo controllo subito dopo l'avvio dice no_research
        out["nota"] = ("Google non mostra ancora il compito appena avviato: riprova fra "
                       "10-20 secondi. Non vuol dire che la ricerca non ci sia.")
    elif stato == "in_progress":
        out["nota"] = "ancora in corso (fast ~30 s, deep ~5 min): richiama research_status"
    elif stato == "completed":
        out["nota"] = ("le fonti NON sono ancora nel notebook: research_import(notebook_id, "
                       "task_id, indices=[…]) le aggiunge; cited_only=True solo quelle citate "
                       "dal report (ricerca deep)")
    return out


def research_import(nb_id: str, task_id: str, *, indices: Optional[list[int]] = None,
                    cited_only: bool = False) -> dict:
    """Aggiunge al notebook le fonti trovate da una ricerca completata."""
    args = ["import", _P(nb_id), _P(task_id)]
    if cited_only:
        args.append("--cited-only")
    elif indices:
        args += ["--indices", ",".join(str(int(i)) for i in indices)]
    d = _run_ricerca(args, timeout=330)
    out = {"imported_count": d.get("imported_count", 0),
           "imported_sources": d.get("imported_sources") or [],
           "message": d.get("message")}
    if indices and not cited_only:
        # misurato il 10/10: chieste 2, Google ne importa 1 (una pagina GitHub resta fuori)
        # senza errore. Il conteggio era giusto ma muto: si dice.
        out["richieste"] = len(indices)
        if out["imported_count"] < len(indices):
            out["nota"] = (f"importate {out['imported_count']} di {len(indices)}: Google ne ha "
                           "lasciate fuori alcune senza errore (succede con pagine che non sa "
                           "leggere). Confronta imported_sources con le fonti chieste.")
    return out


def note_list(nb_id: str, *, verbose: bool = False) -> list[dict]:
    """Le note di un notebook: {id, title, preview}; con verbose anche `content`."""
    d = _run_json(["note", "list", _P(nb_id)])
    note = d.get("notes", []) if isinstance(d, dict) else list(d)
    if verbose:
        return note
    return [{"id": n.get("id"), "title": n.get("title"),
             "preview": str(n.get("preview") or n.get("content") or "")[:200]}
            for n in note if isinstance(n, dict)]


def note_create(nb_id: str, content: str, title: str = "") -> str:
    """Crea una nota e ritorna il suo id (che `nlm note create` dice solo nel testo)."""
    args = ["note", "create", _P(nb_id), "-c", content]
    if title:
        args += ["-t", title]
    p = _run(args, timeout=60)
    nid = _extract_uuid(p.stdout or "")
    if not nid:
        raise NLMError("nota creata ma senza id nell'uscita di nlm: controlla con note_list")
    return nid


def note_update(nb_id: str, note_id: str, *, content: Optional[str] = None,
                title: Optional[str] = None) -> None:
    if content is None and title is None:
        raise ArgomentoNonValido("note_update: serve content, title o tutti e due")
    args = ["note", "update", _P(nb_id), _P(note_id)]
    if content is not None:
        args += ["-c", content]
    if title is not None:
        args += ["-t", title]
    _run(args, timeout=60)


def note_delete(nb_id: str, note_id: str) -> None:
    """Cancella una nota (irreversibile), e controlla nell'elenco che non ci sia più."""
    _run(["note", "delete", _P(nb_id), _P(note_id), "-y"], timeout=60)
    _sparita(lambda: {str(n.get("id")) for n in note_list(nb_id)}, note_id, "la nota", "note_list")


def _tronca(testo: object, max_chars: int) -> object:
    if not max_chars or not isinstance(testo, str) or len(testo) <= max_chars:
        return testo
    return testo[:max_chars] + f"…[troncato: {len(testo) - max_chars} caratteri in più]"


def chat_cronologia(nb_id: str, conversation_id: str = "", *, max_chars: int = 0) -> dict:
    """Senza conversation_id: le sessioni di chat del notebook. Con l'id: la trascrizione,
    domanda e risposta per turno (`max_chars` tronca ogni testo, dichiarandolo)."""
    if not conversation_id:
        return _run_json(["chats", "list", _P(nb_id)], timeout=90)
    d = _run_json(["chats", "get", _P(nb_id), _P(conversation_id)], timeout=90)
    if max_chars and isinstance(d, dict):
        d["transcript"] = [{k: _tronca(v, max_chars) for k, v in t.items()}
                           for t in d.get("transcript") or [] if isinstance(t, dict)]
    return d


def usage_get() -> dict:
    """La quota di Gemini Notebook: {windows: [{window, percent_used, percent_remaining,
    resets_at}], tier}. Due finestre, una breve che scorre e una settimanale (`nlm usage`,
    c'è già nella 0.12). Serve a distinguere «quota finita» da «sessione scaduta» quando
    nb1777 non risponde (05/10/2026, una delle sette migliorie accettate da Neo)."""
    data = _run_json(["usage"])
    return data if isinstance(data, dict) else {"windows": data, "tier": None}


def doctor() -> dict:
    """Diagnostica viva: versione vps1777 + nlm + lista NB visibili.

    `vps1777_version` è iniettata a build-time dalla CI di release (env
    VPS1777_VERSION), quindi si aggiorna DA SOLA a ogni update del gateway: una
    sessione che chiama doctor vede sempre la build corrente. `version` è la prima
    riga di `nlm --version`: il CLI installato, su cui i tool sono contratti
    (verificati dal contract-test in CI; il pin sta in pyproject.toml).

    `contract_note` esiste per rompere la dipendenza dalla memoria: i quirk dei
    sottocomandi cambiano fra versioni di nlm, quindi vanno LETTI qui/dagli schemi
    dei tool, non ricordati. Fidati del vivo, non degli appunti.
    """
    info: dict = {
        "vps1777_version": os.environ.get("VPS1777_VERSION", "0.0.0-dev"),
        "nlm_path": NLM,
        "contract_note": (
            "Tool source/studio contratti sul client nlm installato (vedi `version`) "
            "e verificati da un contract-test in CI. Verifica le firme dal vivo (doctor + schemi "
            "dei tool), non da memoria: i quirk cambiano fra versioni di nlm."
        ),
    }
    try:
        p = _run(["--version"], check=True)
        # solo la prima riga: dalla 0.9 nlm aggiunge «You are on the latest version.»
        # (un controllo su PyPI con cache di 24 ore, fatto solo da --version)
        info["version"] = ((p.stdout or "").strip().splitlines() or [""])[0]
    except Exception as e:
        info["error"] = str(e)
        return info
    try:
        from . import sonda          # import tardivo: sonda importa core
        info["sonda"] = sonda.ultimo()
    except Exception:                # noqa: BLE001 — informativo, non deve rompere doctor
        info["sonda"] = None
    try:
        nbs = nb_list()
        info["notebooks_count"] = len(nbs)
        info["first_3"] = [{"id": nb.get("id"), "title": nb.get("title")} for nb in nbs[:3]]
        # H40 — visibilità (NON distruttiva) sugli scratch OCR rimasti orfani.
        # doctor osserva; a cancellarli è sweep_ingest_notebooks() su richiesta.
        info["ingest_orphans"] = sum(
            1 for nb in nbs if (nb.get("title") or "").startswith(INGEST_NB_PREFIX))
    except NLMAuthError as e:
        # S7: doctor mostra lo stato invece di cadere come un errore qualunque
        info["auth"] = "scaduta"
        info["list_error"] = str(e)
    except Exception as e:
        info["list_error"] = str(e)
    return info


if __name__ == "__main__":
    import sys
    print("=== nb1777/core.py — doctor ===")
    d = doctor()
    for k, v in d.items():
        print(f"  {k}: {v}")
    if "--list" in sys.argv:
        print("\nElenco completo notebook:")
        for nb in nb_list():
            print(f"  {nb.get('id')}  {nb.get('title')}")
