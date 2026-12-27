"""
app/server.py — FastMCP wrapper sopra core.py (servizio nb1777-mcp).

Espone le funzioni di `core.py` come tool MCP (il conto lo tiene ANNOTAZIONI), più le rotte custom:
gli endpoint `/internal/*` (H6) e `/health`. In compose ascolta su
0.0.0.0:8003 sulla rete interna `interna-notebook`, sua e del solo gateway (H117), mai
pubblicata: da Internet si arriva solo attraverso il gateway (OAuth + path-secret), che rifiuta i
sotto-path `internal/` del proxy. Il bot passa dal gateway (`/internal/nb1777/*`, tre percorsi fissi).

L'autenticazione dei TOOL è del gateway. Gli endpoint `/internal/*` invece
vogliono il segreto condiviso (`GATEWAY_SECRET_FILE`, header
`x-vps1777-internal`): senza segreto configurato negano tutto (fail-closed).

Avvio (è l'ENTRYPOINT dell'immagine, via app/__main__.py):
    python -m app                           # streamable-http su :8003
    NB1777_TRANSPORT=stdio python -m app    # stdio (per dev)

Variabili d'ambiente:
    NB1777_HOST       (default 127.0.0.1; compose.yaml mette 0.0.0.0)
    NB1777_PORT       (default 8003)
    NB1777_TRANSPORT  (default streamable-http; alt: stdio, sse)
"""
from __future__ import annotations

import asyncio
import functools
import hmac
import json
import logging
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response

from . import canonical, core, memoria, nlm_profile, sonda
from . import conferma as _gettoni
from . import caricamenti, esiti, lavori, link_firmati
from .settings import get_settings

log = logging.getLogger("nb1777-mcp.server")


HOST = os.environ.get("NB1777_HOST", "127.0.0.1")
PORT = int(os.environ.get("NB1777_PORT", "8003"))
TRANSPORT = os.environ.get("NB1777_TRANSPORT", "streamable-http")

# Stateless HTTP: NO session_id required tra initialize/call.
# Permette chiamate dirette tools/call senza initialize preventivo
# (necessario per la Mini App + claude.ai che chiamano tool one-shot).
# ── P8 (11/10/2026): ogni errore porta un codice stabile ─────────────────────────────────
# Prima un errore arrivava come testo libero, e il bot, la Mini App o un modello dovevano
# indovinare se era la sessione Google, la rete o un argomento sbagliato. Ora il testo
# dell'errore, dopo il prefisso di FastMCP («Error executing tool <nome>: »), comincia con
# uno di questi codici fra quadre; il messaggio di prima segue.
CODICI_ERRORE = ("auth_assente", "auth_scaduta", "rete", "timeout", "quota", "argomento",
                 "nlm", "interno")
ISTRUZIONI_ERRORI = (
    "ERRORI — ogni errore di un tool di nb1777 comincia con un codice fra quadre: "
    "[auth_assente] (nessun profilo Google sulla VPS: va caricato da /admin/nlm), "
    "[auth_scaduta] (la sessione Google è scaduta: stesso rimedio), [rete], [timeout], "
    "[quota] (la quota di Gemini Notebook è finita: usage_get), [argomento] (un gettone "
    "o un valore che nb1777 rifiuta da sé, prima di chiamare NotebookLM: correggilo e "
    "riprova), [nlm] (un errore della CLI nlm, anche un id che NotebookLM non conosce), "
    "[interno]. Su [auth_*] e [quota] riprovare non serve. Un argomento che lo schema "
    "rifiuta (mancante, o del tipo sbagliato) esce senza codice.")


class AuthAssente(RuntimeError):
    """Nessun profilo nlm sulla VPS (il flag di attesa, o i cookie che mancano)."""


_QUOTA = ("quota", "rate limit", "resource_exhausted", "too many requests")


def _codice_di_un_errore_nlm(exc: BaseException) -> str:
    """Un errore della CLI nlm, letto dal suo testo: il timeout di `_run`, la rete, la quota
    finita; altrimenti è un errore di nlm e basta."""
    testo = str(exc).lower()
    if testo.startswith("timeout "):
        return "timeout"
    if core.classifica_errore(testo) == "rete":
        return "rete"
    if any(p in testo for p in _QUOTA):
        return "quota"
    return "nlm"


def codice_errore(exc: BaseException) -> str:
    """Il codice stabile di un'eccezione (P8). L'ordine conta: l'auth scaduta è anche un
    NLMError, il timeout di `_run` è un NLMError col suo testo, e un argomento rifiutato
    prima di chiamare nlm è un NLMError per chi lo prende così ma non è di NotebookLM (così
    l'attesa scaduta di studio_wait e il guasto del server: hanno un tipo loro)."""
    if isinstance(exc, AuthAssente):
        return "auth_assente"
    if isinstance(exc, core.ArgomentoNonValido):
        return "argomento"
    if isinstance(exc, core.AttesaScaduta):
        return "timeout"
    if isinstance(exc, core.GuastoDelServer):
        return "interno"
    if isinstance(exc, core.NLMAuthError):
        return "auth_scaduta"
    if isinstance(exc, core.NLMError):
        return _codice_di_un_errore_nlm(exc)
    if isinstance(exc, (ValueError, KeyError, LookupError, TypeError, PermissionError)):
        return "argomento"
    if isinstance(exc, TimeoutError):
        return "timeout"
    return "interno"


mcp = FastMCP(
    "nb1777",
    host=HOST,
    port=PORT,
    stateless_http=True,
    # Canale involontario del canonico (issue #30, Veicolo A): le instructions
    # viaggiano nella risposta di initialize. Testo STATICO → non dipende
    # dall'auth nlm al boot; il numero di versione vivo lo dà il tool `canonico`.
    instructions=canonical.declaration_text() + "\n\n" + ISTRUZIONI_ERRORI,
    transport_security=TransportSecuritySettings(
        # DNS-rebinding protection OFF: il server sta dietro il gateway su rete
        # Docker interna (non esposto ai browser). Il gateway inoltra
        # `Host: nb1777-mcp:8003`, che con la protezione attiva dava 421
        # (Misdirected Request). Coerente con archive-mcp. La sicurezza è al
        # gateway (OAuth + path-secret), non qui.
        enable_dns_rebinding_protection=False,
    ),
)


# ── S10 (05/10/2026): titolo e annotazioni di OGNI tool, in un posto solo ───────────────
# Il client li usa per raggruppare i permessi (claude.ai) e per sapere cosa scrive. Quasi
# tutto parla con Google (openWorld). `destructiveHint` va scritto anche quando è False:
# il default della spec è True. Un tool che manca da questa tabella non si registra
# (KeyError all'import): `test_annotazioni` lo dice prima.
_LEGGE = {"readOnlyHint": True, "openWorldHint": True}
_AGGIUNGE = {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": True}
_RINOMINA = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True,
             "openWorldHint": True}
_CANCELLA = {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True,
             "openWorldHint": True}
# P20: sostituire toglie la fonte vecchia (distruttivo) e ogni volta ne crea una nuova
_SOSTITUISCE = {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False,
                "openWorldHint": True}
ANNOTAZIONI: dict[str, tuple[str, dict[str, bool]]] = {
    "nb_list": ("Elenca i notebook", _LEGGE),
    "nb_get": ("Leggi un notebook", _LEGGE),
    "nb_create": ("Crea un notebook", _AGGIUNGE),
    "nb_rename": ("Rinomina un notebook", _RINOMINA),
    "nb_delete": ("Cancella un notebook", _CANCELLA),
    "nb_describe": ("Descrivi un notebook", _LEGGE),
    "source_list": ("Elenca le fonti", _LEGGE),
    "source_add_url": ("Aggiungi una fonte da URL", _AGGIUNGE),
    "source_add_text": ("Aggiungi una fonte di testo", _AGGIUNGE),
    "source_add_file": ("Aggiungi una fonte da file", _AGGIUNGE),
    "source_add_youtube": ("Aggiungi un video YouTube", _AGGIUNGE),
    "source_add_drive": ("Aggiungi una fonte da Drive", _AGGIUNGE),
    "source_delete": ("Cancella una fonte", _CANCELLA),
    "source_get_content": ("Leggi il testo di una fonte", _LEGGE),
    "source_describe": ("Riassunto di una fonte", _LEGGE),
    # P14: leggono da Google e scrivono un file sul server, come studio_download
    "nb_export": ("Esporta un notebook in un file", _AGGIUNGE),
    "censimento": ("Censisci tutti i notebook", _AGGIUNGE),
    # apre una capacità (un link che aggiunge una fonte): non è sola lettura
    "source_upload_link": ("Link per caricare un file", _AGGIUNGE),
    "source_rename": ("Rinomina una fonte", _RINOMINA),
    "source_replace": ("Sostituisci una fonte", _SOSTITUISCE),
    "source_drive_stato": ("Fonti Drive da riallineare", _LEGGE),
    # riscrive il contenuto con quello di Drive, stesso id: rifarlo non cambia niente
    "source_sync_drive": ("Riallinea le fonti Drive", _RINOMINA),
    "notebook_query": ("Chiedi al notebook", _LEGGE),
    "notebook_query_esito": ("Ritira una risposta in corso", _LEGGE),
    "lavoro_esito": ("Ritira un lavoro in corso", _LEGGE),
    "studio_create_audio": ("Crea un audio", _AGGIUNGE),
    "studio_create_video": ("Crea un video", _AGGIUNGE),
    "studio_create_slides": ("Crea le slide", _AGGIUNGE),
    "studio_create_mindmap": ("Crea una mappa mentale", _AGGIUNGE),
    "studio_create_infographic": ("Crea un'infografica", _AGGIUNGE),
    "studio_create_data_table": ("Crea una tabella", _AGGIUNGE),
    "studio_create_report": ("Crea un report", _AGGIUNGE),
    "studio_create_quiz": ("Crea un quiz", _AGGIUNGE),
    "studio_create_flashcards": ("Crea le flashcard", _AGGIUNGE),
    "studio_create_all_9": ("Crea tutti e nove gli artefatti", _AGGIUNGE),
    "studio_list": ("Elenca gli artefatti", _LEGGE),
    "studio_status": ("Stato di un artefatto", _LEGGE),
    "studio_wait": ("Aspetta un artefatto", _LEGGE),
    "studio_delete": ("Cancella un artefatto", _CANCELLA),
    "studio_rename": ("Rinomina un artefatto", _RINOMINA),
    # scrive un file sul volume degli artefatti: non è sola lettura
    "studio_download": ("Scarica un artefatto", _AGGIUNGE),
    "studio_export_to_docs": ("Esporta in Google Docs", _AGGIUNGE),
    "studio_export_to_sheets": ("Esporta in Google Sheets", _AGGIUNGE),
    "research_start": ("Avvia una ricerca di fonti", _AGGIUNGE),
    "research_status": ("Stato di una ricerca", _LEGGE),
    "research_import": ("Importa le fonti trovate", _AGGIUNGE),
    "note_list": ("Elenca le note", _LEGGE),
    "note_save": ("Scrivi una nota", _AGGIUNGE),
    "note_delete": ("Cancella una nota", _CANCELLA),
    "chat_cronologia": ("Cronologia della chat", _LEGGE),
    "doctor": ("Diagnostica", _LEGGE),
    "usage_get": ("La quota di Gemini Notebook", _LEGGE),
    "canonico": ("Il canonico della memoria", {"readOnlyHint": True, "openWorldHint": False}),
    # manda un ping su Telegram quando trova un disallineamento: non è sola lettura
    "memoria_check": ("Controlla la versione della memoria",
                      {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": True}),
    "memoria_ack": ("Registra l'aggiornamento della memoria",
                    {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True,
                     "openWorldHint": False}),
}
_tool_originale = mcp.tool


def _con_codice(fn):
    """L'involucro che FastMCP registra: lo stesso tool, con il codice davanti all'errore.
    `functools.wraps` tiene firma e annotazioni (schema d'ingresso e d'uscita); il nome
    nel modulo resta la funzione originale, che chi la chiama in Python usa come prima."""
    @functools.wraps(fn)
    async def avvolta(*a: Any, **k: Any) -> Any:
        try:
            return await fn(*a, **k)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            raise ToolError(f"[{codice_errore(exc)}] {exc}") from exc
    return avvolta


def _tool_annotato(*args, **kw):
    def applica(fn):
        titolo, hint = ANNOTAZIONI[fn.__name__]
        _tool_originale(*args, title=titolo,
                        annotations=ToolAnnotations(title=titolo, **hint), **kw)(_con_codice(fn))
        return fn
    return applica


mcp.tool = _tool_annotato                                # type: ignore[method-assign]


# Stato auth NotebookLM.
# Se il file AUTH_PENDING.flag esiste, l'auth nlm non è caricata: ogni tool
# ritorna un errore strutturato con istruzioni per l'admin panel /admin/nlm.
NLM_CFG = Path.home() / ".notebooklm-mcp-cli"
AUTH_FLAG = NLM_CFG / "AUTH_PENDING.flag"
# nlm (dalla 0.7, verificato fino alla 0.16.10): l'auth è il profilo profiles/default/cookies.json (non auth.json)
AUTH_COOKIES = NLM_CFG / "profiles" / "default" / "cookies.json"


def _check_auth_or_raise() -> None:
    """Solleva RuntimeError se auth nlm non disponibile."""
    if AUTH_FLAG.exists() or not AUTH_COOKIES.exists():
        raise AuthAssente(
            "Auth NotebookLM mancante. Sul TUO PC: `uv tool install "
            "notebooklm-mcp-cli==0.16.10 --python 3.12 && nlm login` (se chiede «Protected or "
            "plain file?» scegli il file), poi "
            "`cd ~/.notebooklm-mcp-cli && tar czf nlm-profile.tgz profiles/default` "
            "e carica il tar.gz su /admin/nlm del gateway."
        )


# Helper: incapsula chiamate sync di core.py in un thread per non bloccare
# l'event loop di FastMCP (nlm può prendere decine di secondi).
# Verifica auth nlm prima di lanciare il thread → fail-fast con messaggio chiaro.
async def _esito(nome: str, coro):
    """Tre esiti, tre righe di log — non due (28/09). `ok`: il tool ha risposto.
    `fallito`: il tool ha sollevato un errore (già senza contenuti, H41; qui troncato).
    `interrotto`: il CLIENT ha chiuso la richiesta prima della risposta. Il terzo è quello
    che ha fatto nascere tutto: da claude.ai `notebook_query` dava «MCP tool call failed» a
    ~30 s e il server non registrava niente, perché la chiusura non è un'eccezione del tool
    (è un CancelledError) e il gateway vede solo il 200 dello streaming."""
    t0 = time.monotonic()
    try:
        r = await coro
    except asyncio.CancelledError:
        log.warning("tool %s interrotto dopo %.1fs: il client ha chiuso la richiesta",
                    nome, time.monotonic() - t0)
        raise
    except Exception as e:
        log.warning("tool %s fallito dopo %.1fs: %s: %s", nome,
                    time.monotonic() - t0, type(e).__name__, str(e)[:300])
        raise
    log.info("tool %s ok in %.1fs", nome, time.monotonic() - t0)
    return r


async def _aio(fn, *args, **kwargs):
    async def _corpo():
        _check_auth_or_raise()
        return await lavori.in_nlm(fn, *args, **kwargs)
    return await _esito(getattr(fn, "__name__", "?"), _corpo())


async def _lungo(nome: str, chiave: tuple, nb_id: str, attesa_max: float, fn, *args, **kwargs):
    """Come `_aio`, per i lavori che possono superare i ~30 s di un client (P6): passano dal
    registro di `lavori` (3 alla volta, uno per notebook) e tornano «in_corso» se serve."""
    async def _corpo():
        _check_auth_or_raise()
        return await lavori.aspetta(lavori.avvia(nome, chiave, nb_id, fn, *args, **kwargs),
                                    attesa_max)
    return await _esito(nome, _corpo())


# ============================================================
# ENDPOINT INTERNI — il profilo NotebookLM (H6)
# ============================================================
# Fra i servizi in esercizio, nb1777-mcp è l'unico che monta il volume dei cookie
# Google — ed è l'unico che ci scrive. Il gateway (l'unico esposto su Internet) e
# il bot non lo montano più: chiedono qui. Così un gateway compromesso non può né
# leggere né riscrivere la sessione Google. (Lo montano in sola lettura anche il
# backup, che li cifra, e il check giornaliero delle scadenze: SECURITY.md.)
#
# Questi endpoint NON sono raggiungibili dall'esterno: il proxy del gateway
# rifiuta i sotto-path `internal/` (vedi gateway/app/proxy.py) e la rete
# `interna-notebook` è `internal: true`, condivisa col solo gateway (H117). In più chiedono un
# segreto condiviso — così nemmeno un container compromesso messo per errore su questa rete può scriverci.
# Fail-closed: senza segreto configurato si nega tutto.

def _internal_ok(request: "Request") -> bool:
    secret = get_settings().effective_gateway_secret
    if not secret:                       # non configurato → nega (fail-closed)
        return False
    got = request.headers.get("x-vps1777-internal", "")
    # in byte: su stringhe, un header con un carattere non ASCII solleva TypeError
    return hmac.compare_digest(got.encode("utf-8", "surrogatepass"), secret.encode("utf-8", "surrogatepass"))


@mcp.custom_route("/internal/nlm/status", methods=["GET"])
async def internal_nlm_status(request: "Request") -> "JSONResponse":
    """Stato del profilo, senza esporre i cookie: {ok, has_cookies, pending, sonda, sessione}.
    `ok` dice solo che il file c'è; `sonda` ({quando, esito} o null) dice se l'ultima
    chiamata vera a Google è riuscita (S8); `sessione` ({nata_il, ultimo_refresh} o null)
    è l'età vera della sessione (S9)."""
    if not _internal_ok(request):
        return JSONResponse({"error": "forbidden"}, status_code=403)
    home = Path(get_settings().nlm_home)
    stato = nlm_profile.profile_status(home)
    stato["sonda"] = await asyncio.to_thread(sonda.ultimo)
    stato["sessione"] = await asyncio.to_thread(nlm_profile.eta_sessione, home)
    return JSONResponse(stato)


@mcp.custom_route("/internal/nlm/artifacts", methods=["GET"])
async def internal_nlm_artifacts(request: "Request") -> "JSONResponse":
    """Elenco degli artefatti scaricati: [{name, bytes, mtime}]. Nessun contenuto."""
    if not _internal_ok(request):
        return JSONResponse({"error": "forbidden"}, status_code=403)
    return JSONResponse({"artifacts": await asyncio.to_thread(core.artifact_list)})


@mcp.custom_route("/internal/nlm/artifact", methods=["GET"])
async def internal_nlm_artifact(request: "Request") -> "Response":
    """Serve UN artefatto (`?name=`). È la via che porta il file fuori dal container.

    Sta qui e non nel gateway per la stessa ragione di /internal/nlm/profile (H6): il
    volume lo monta solo questo servizio. Il gateway INOLTRA — non monta niente, e
    resta senza accesso al filesystem che contiene i cookie.

    `core.artifact_path` risolve il nome DENTRO la directory artefatti e alza se esce:
    l'unico input che arriva da fuori è quel nome.
    """
    if not _internal_ok(request):
        return JSONResponse({"error": "forbidden"}, status_code=403)
    name = request.query_params.get("name", "")
    if not name:
        return JSONResponse({"error": "missing_name"}, status_code=400)
    try:
        p = await asyncio.to_thread(core.artifact_path, name)
    except core.NLMError as exc:
        # 404 e non 400: dall'esterno «nome non ammesso» e «non c'è» non devono
        # distinguersi, o l'errore diventa un oracolo su cosa esiste nel container.
        return JSONResponse({"error": "not_found", "reason": str(exc)}, status_code=404)
    return FileResponse(p, filename=p.name, media_type="application/octet-stream")


@mcp.custom_route("/internal/nlm/link", methods=["GET"])
async def internal_nlm_link(request: "Request") -> "Response":
    """Serve un artefatto a chi ha un link firmato (`?name=&t=`), P15.

    La rotta pubblica del gateway (`/scarica/<nome>?t=`) non conosce la chiave: inoltra
    qui nome e gettone, e qui si verifica. Il gettone si controlla PRIMA del file: senza
    un gettone valido un nome vero e uno inventato danno la stessa risposta, o l'endpoint
    diventerebbe un oracolo su cosa c'è nel container."""
    if not _internal_ok(request):
        return JSONResponse({"error": "forbidden"}, status_code=403)
    name = request.query_params.get("name", "")
    motivo = link_firmati.verifica(request.query_params.get("t", ""), name)
    if motivo:
        return JSONResponse({"error": "link_non_valido", "reason": motivo}, status_code=403)
    try:
        p = await asyncio.to_thread(core.artifact_path, name)
    except core.NLMError:
        return JSONResponse({"error": "not_found",
                             "reason": "il file non c'è più sul server"}, status_code=404)
    if not await asyncio.to_thread(link_firmati.stesso_file, request.query_params.get("t", ""), p):
        return JSONResponse({"error": "link_non_valido",
                             "reason": "il file è stato sostituito da uno scaricato dopo con lo stesso nome: "
                                       "chiedi un link nuovo con studio_download"}, status_code=403)
    return FileResponse(p, filename=p.name, media_type="application/octet-stream")


# Ciò che legge chi ha in mano un link di caricamento: il gateway inoltra queste risposte
# com'è a una persona che non è chi cura la VPS (29/11/2026, dalla rilettura della #678).
# Prima ci finiva il testo dell'errore interno: come rifare il profilo, il nome del pannello,
# l'uscita di nlm. Il dettaglio va nel log; qui resta che cosa fare.
MOTIVO_CARICA_AUTH = ("il servizio in questo momento non può ricevere file: avvisa chi ti ha "
                      "dato il link. Il link resta valido, puoi riprovare più tardi")
# Dopo il gettone il link è speso: chi carica lo deve sapere, o riprova e legge «link non
# valido» senza capire perché (il «troppo grande» DICHIARATO invece lascia buono il link).
CODA_LINK_USATO = ". Questo link è stato usato: chiedine uno nuovo a chi te l'ha dato"
MOTIVO_CARICA_NLM = ("il file non è stato accettato (un formato o una dimensione non adatti, "
                     "oppure un problema del servizio)" + CODA_LINK_USATO)
MOTIVO_CARICA_INCERTO = ("il file è arrivato, ma non so dire se è stato aggiunto. Prima di "
                         "riprovare chiedi a chi ti ha dato il link di controllare")
MOTIVO_CARICA_TIPO = "NotebookLM non accetta questo tipo di file" + CODA_LINK_USATO
MOTIVO_CARICA_SENZA_NOME = (
    "manca il nome del file con la sua estensione (.pdf, .txt, .docx…), e senza NotebookLM non "
    "sa che cos'è. Con curl metti una barra in fondo all'indirizzo, così ci aggiunge il nome "
    "da sé: curl -T <file> '<indirizzo>/'. Il link resta valido")


_ESTENSIONE = re.compile(r"\.[A-Za-z0-9]{1,10}")


def _nome_con_estensione(grezzo: str) -> str | None:
    """Il nome con cui il file arriverà a NotebookLM, o None se non avrebbe un'estensione.

    Si guarda il nome DOPO la pulizia, non quello ricevuto (dalla rilettura della #688): la
    pulizia toglie i punti iniziali e taglia a 120 caratteri, e un nome lungo che finiva in
    «.pdf» passava il controllo e arrivava senza. Per questo qui il taglio lo si fa sul fusto,
    tenendo l'estensione."""
    base = Path(str(grezzo)).name
    estensione = Path(base).suffix
    if len(base) > 120:
        base = base[:-len(estensione) or None][:120 - len(estensione)] + estensione
    try:
        nome = core.safe_artifact_name(base)
    except core.NLMError:
        return None
    return nome if _ESTENSIONE.fullmatch(Path(nome).suffix) else None


def _motivo_del_rifiuto(exc: Exception) -> str:
    """Che cosa dire a chi carica quando NotebookLM non prende il file: mai il testo dell'errore."""
    if isinstance(exc, core.IdNonDeterminato):
        return MOTIVO_CARICA_INCERTO
    if "unsupported file type" in str(exc).lower():
        return MOTIVO_CARICA_TIPO
    return MOTIVO_CARICA_NLM


def _su_una_riga(exc: BaseException) -> str:
    """Il testo di un errore per il log: l'uscita di nlm ha degli a capo, e nel log sembrerebbero voci distinte."""
    return " ".join(str(exc).split())[:400]


def _carica_rifiuto_prima_del_gettone(request: "Request") -> "JSONResponse | None":
    """I quattro rifiuti che NON consumano il link: segreto interno, auth di Google, dimensione
    dichiarata, un nome senza tipo."""
    if not _internal_ok(request):
        return JSONResponse({"error": "forbidden"}, status_code=403)
    try:
        _check_auth_or_raise()
    except Exception as exc:                            # noqa: BLE001
        # il perché resta nel log: il testo di quell'errore spiega a chi cura la VPS come
        # rifare il profilo, e chi ha in mano il link è un'altra persona
        log.warning("caricamento monouso rifiutato, auth: %s", _su_una_riga(exc))
        return JSONResponse({"error": "auth", "reason": MOTIVO_CARICA_AUTH}, status_code=503)
    try:
        # alla domanda del gateway (GET) la lunghezza arriva a parte: quella richiesta un corpo non ce l'ha
        dichiarati = int(request.headers.get("x-carica-lunghezza") or request.headers.get("content-length") or 0)
    except ValueError:
        dichiarati = 0
    if dichiarati > caricamenti.TETTO_BYTE:
        return JSONResponse({"error": "troppo_grande", "reason": (
            f"il file supera {caricamenti.TETTO_BYTE // (1024 * 1024)} MB, il limite di "
            "NotebookLM per una fonte")}, status_code=413)
    # Il nome che NotebookLM vedrà si decide QUI, prima di spendere il link: riconosce un file
    # dalla sua estensione, e senza lo rifiuta a link già speso (provato sul vero il 30/11/2026:
    # `curl -T file '<url>'` non manda il nome).
    if _nome_con_estensione(request.query_params.get("nome") or "") is None:
        return JSONResponse({"error": "nome_senza_tipo", "reason": MOTIVO_CARICA_SENZA_NOME},
                            status_code=400)
    return None


async def _carica_e_aggiungi(request: "Request", nb_id: str, titolo: str, nome: str,
                             dest: Path) -> "JSONResponse":
    """Scrive il corpo in `dest` (a pezzi, col tetto) e lo aggiunge come fonte. Non cancella `dest`: lo fa chi chiama."""
    try:
        n = await caricamenti.scrivi(request.stream(), dest)
    except caricamenti.TroppoGrande as exc:
        return JSONResponse({"error": "troppo_grande", "reason": f"{exc}{CODA_LINK_USATO}"},
                            status_code=413)
    except caricamenti.SenzaSpazio as exc:
        return JSONResponse({"error": "senza_spazio", "reason": f"{exc}{CODA_LINK_USATO}"},
                            status_code=507)
    if n == 0:
        return JSONResponse({"error": "vuoto", "reason": f"il file è vuoto{CODA_LINK_USATO}"},
                            status_code=400)
    try:
        # stesso lucchetto delle altre scritture del notebook (P6): l'id della fonte
        # nuova si ricava per differenza, e due aggiunte parallele lo confonderebbero
        async with lavori.lucchetto(nb_id):
            sid = await lavori.in_nlm(core.source_add_file, nb_id, dest,
                                      title=titolo or nome)
    except core.NLMError as exc:
        log.warning("caricamento monouso in %s non riuscito: %s", nb_id, _su_una_riga(exc))
        motivo = _motivo_del_rifiuto(exc)
        return JSONResponse({"error": "nlm", "reason": motivo}, status_code=502)
    log.info("caricamento monouso: %s byte in %s → fonte %s", n, nb_id, sid)
    return JSONResponse({"source_id": sid, "notebook_id": nb_id, "nome": nome, "bytes": n})


@mcp.custom_route("/internal/nlm/carica", methods=["GET"])
async def internal_nlm_carica_si_puo(request: "Request") -> "Response":
    """Questo caricamento sarebbe accettato? Gli stessi controlli del PUT qui sotto, senza spendere il
    link. Il gateway lo chiede PRIMA di leggere il corpo: chi ha un gettone inventato non deve poter
    tenere aperta una richiesta mandando il file a gocce."""
    rifiuto = _carica_rifiuto_prima_del_gettone(request)
    if rifiuto is not None:
        return rifiuto
    motivo = caricamenti.vale(request.headers.get("x-carica-gettone", ""))
    if motivo:
        return JSONResponse({"error": "link_non_valido", "reason": motivo}, status_code=403)
    return JSONResponse({"ok": True})


@mcp.custom_route("/internal/nlm/carica", methods=["PUT", "POST"])
async def internal_nlm_carica(request: "Request") -> "Response":
    """Riceve un file da un link di caricamento monouso (P15) e lo aggiunge come fonte.

    Il gateway passa il gettone nell'intestazione `x-carica-gettone` e `?nome=<nome del file>` e il corpo in streaming. L'ordine
    conta: prima il segreto interno, l'auth di Google e il Content-Length dichiarato (un
    rifiuto qui NON consuma il link: si può riprovare); poi si consuma il gettone, e solo
    allora si legge il file, a pezzi, con un tetto. Il file temporaneo si cancella sempre."""
    rifiuto = _carica_rifiuto_prima_del_gettone(request)
    if rifiuto is not None:
        return rifiuto
    nome = str(_nome_con_estensione(request.query_params.get("nome") or ""))     # None: già rifiutato qui sopra
    # solo dall'intestazione: nella query finirebbe nell'access-log (il gateway lo manda così)
    esito = caricamenti.consuma(request.headers.get("x-carica-gettone", ""))
    if isinstance(esito, str):
        return JSONResponse({"error": "link_non_valido", "reason": esito}, status_code=403)
    nb_id, titolo = esito
    dest = await asyncio.to_thread(core.artifacts_dir)
    dest = dest / f"carica-{uuid.uuid4().hex[:8]}-{nome}"
    try:
        return await _carica_e_aggiungi(request, nb_id, titolo, nome, dest)
    finally:
        dest.unlink(missing_ok=True)


@mcp.custom_route("/internal/nlm/profile", methods=["POST"])
async def internal_nlm_profile(request: "Request") -> "JSONResponse":
    """Installa il profilo da un tar.gz (body raw). Un tar invalido non tocca quello buono."""
    if not _internal_ok(request):
        return JSONResponse({"error": "forbidden"}, status_code=403)
    body = await request.body()
    try:
        n = await asyncio.to_thread(
            nlm_profile.install_profile, body, Path(get_settings().nlm_home)
        )
    except ValueError as exc:            # messaggio pensato per l'utente
        return JSONResponse({"error": "invalid_profile", "reason": str(exc)}, status_code=400)
    except OSError as exc:
        return JSONResponse({"error": "write_failed", "reason": str(exc)}, status_code=500)
    return JSONResponse({"files": n})


# ============================================================
# NOTEBOOK
# ============================================================

@mcp.tool()
async def nb_list() -> list[esiti.Notebook]:
    """Lista tutti i notebook visibili al profilo attivo."""
    return await _aio(core.nb_list)


@mcp.tool()
async def nb_get(notebook_id: str) -> esiti.NotebookDettaglio:
    """Dettagli di un singolo notebook."""
    return await _aio(core.nb_get, notebook_id)


@mcp.tool()
async def nb_create(title: str) -> esiti.NotebookCreato:
    """Crea un nuovo notebook. Ritorna {notebook_id, title}."""
    return {"notebook_id": await _aio(core.nb_create, title), "title": title}


@mcp.tool()
async def nb_rename(notebook_id: str, new_title: str) -> esiti.Rinominato:
    """Rinomina un notebook. Ritorna {id, title, rinominato}."""
    await _aio(core.nb_rename, notebook_id, new_title)
    return {"id": notebook_id, "title": new_title, "rinominato": True}



def _da_json_o_testo(uscita: str, *, campo: str = "testo") -> dict:
    """Senza TTY nlm risponde in JSON: lo si restituisce come oggetto. Se non lo è (una
    versione di nlm che cambia formato), il testo resta, nel campo indicato."""
    try:
        d = json.loads(uscita)
    except (TypeError, ValueError):
        return {campo: uscita}
    return d if isinstance(d, dict) else {campo: uscita}


def _con_source_id(fn):
    """I source_add_* di core danno l'id nudo: il lavoro lo restituisce come oggetto, così è
    lo stesso sia subito sia quando lo ritira lavoro_esito."""
    @functools.wraps(fn)
    def dentro(*a, **k) -> dict:
        return {"source_id": fn(*a, **k)}
    return dentro


def _creato(tipo: str, notebook_id: str, artifact_id: str) -> dict:
    return {"artifact_id": artifact_id, "notebook_id": notebook_id, "tipo": tipo}


def _anteprima(azione: str, ids: tuple[str, ...], cosa: dict) -> dict:
    """La prima delle due chiamate di una cancellazione: cosa sparirebbe, e il gettone."""
    return {"cancellato": False, "anteprima": cosa,
            "conferma": _gettoni.gettone(azione, *ids), "scade_tra_s": _gettoni.DURATA_S,
            "come": f"richiama {azione} con gli stessi id e conferma=<il gettone>"}


def _conferma_o_errore(valore: str, azione: str, *ids: str) -> None:
    errore = _gettoni.verifica(valore, azione, *ids)
    if errore:
        raise ValueError(errore)


@mcp.tool()
async def nb_delete(notebook_id: str, conferma: str = "") -> esiti.Cancellazione:
    """Cancella un notebook in modo permanente, con tutte le sue fonti e gli artefatti.

    Due tempi (05/10/2026): senza `conferma` NON cancella, restituisce `anteprima` (cosa
    sparirebbe) e un gettone `conferma` valido 5 minuti; richiamalo con gli stessi id e
    `conferma=<gettone>` per cancellare. Prima di confermare, mostra l'anteprima a chi te
    l'ha chiesto. Ritorna {cancellato, anteprima?, conferma?, scade_tra_s?}."""
    if not conferma:
        nb = await _aio(core.nb_get, notebook_id)
        sorgenti = nb.get("sources")
        return _anteprima("nb_delete", (notebook_id,), {
            "notebook_id": notebook_id, "title": nb.get("title"),
            "fonti": len(sorgenti) if isinstance(sorgenti, list) else nb.get("source_count")})
    _conferma_o_errore(conferma, "nb_delete", notebook_id)
    await _aio(core.nb_delete, notebook_id)
    return {"cancellato": True, "notebook_id": notebook_id}


@mcp.tool()
async def nb_describe(notebook_id: str) -> esiti.DescrizioneNotebook:
    """Riassunto del notebook scritto da Gemini: {summary, suggested_topics} come li dà nlm
    (o `testo`, se nlm non risponde in JSON)."""
    return _da_json_o_testo(await _aio(core.nb_describe, notebook_id))


# ============================================================
# SOURCE
# ============================================================

@mcp.tool()
async def source_list(notebook_id: str) -> list[esiti.Fonte]:
    """Lista tutte le fonti di un notebook."""
    return await _aio(core.source_list, notebook_id)


@mcp.tool()
async def source_add_url(notebook_id: str, url: str, title: Optional[str] = None,
                         wait: bool = True, attesa_max: float = 25.0) -> esiti.FonteAggiunta:
    """Aggiunge una URL come fonte. Ritorna {source_id}.

    ⏱️ Aspetta al massimo `attesa_max` secondi (default 25, tetto 270): se non ha finito
    torna {stato: "in_corso", job_id} e il lavoro continua; ritiralo con lavoro_esito(job_id)
    o rilancia la stessa chiamata. Le scritture su uno stesso notebook vanno una alla volta."""
    return await _lungo("source_add_url", ("source_add_url", notebook_id, url, title, wait),
                        notebook_id, attesa_max, _con_source_id(core.source_add_url), notebook_id, url,
                        title=title, wait=wait)


@mcp.tool()
async def source_add_text(notebook_id: str, text: str, title: str, wait: bool = True,
                          attesa_max: float = 25.0) -> esiti.FonteAggiunta:
    """Aggiunge testo libero come fonte (richiede titolo). Ritorna {source_id}.

    ⏱️ Aspetta al massimo `attesa_max` secondi (default 25, tetto 270): se non ha finito
    torna {stato: "in_corso", job_id} e il lavoro continua; ritiralo con lavoro_esito(job_id)
    o rilancia la stessa chiamata. Le scritture su uno stesso notebook vanno una alla volta."""
    return await _lungo("source_add_text", ("source_add_text", notebook_id, title, hash(text), wait),
                        notebook_id, attesa_max, _con_source_id(core.source_add_text), notebook_id, text, title,
                        wait=wait)


@mcp.tool()
async def source_add_file(notebook_id: str, file_path: str,
                          title: Optional[str] = None, wait: bool = True,
                          attesa_max: float = 25.0) -> esiti.FonteAggiunta:
    """Carica un file come fonte (PDF/txt/md...).

    `file_path` è un path del filesystem del SERVER (il container nb1777-mcp),
    non di chi chiama: un file che sta solo sul tuo disco qui non esiste (è la
    stessa sorpresa di studio_download, al contrario). Per testo che hai già in
    mano usa source_add_text. Per un file che sta sul tuo dispositivo: source_upload_link.

    ⏱️ Aspetta al massimo `attesa_max` secondi (default 25, tetto 270): se non ha finito
    torna {stato: "in_corso", job_id} e il lavoro continua; ritiralo con lavoro_esito(job_id)
    o rilancia la stessa chiamata. Le scritture su uno stesso notebook vanno una alla volta."""
    return await _lungo("source_add_file", ("source_add_file", notebook_id, file_path, title, wait),
                        notebook_id, attesa_max, _con_source_id(core.source_add_file), notebook_id, file_path,
                        title=title, wait=wait)


@mcp.tool()
async def source_add_youtube(notebook_id: str, url: str, wait: bool = True,
                             attesa_max: float = 25.0) -> esiti.FonteAggiunta:
    """Aggiunge un video YouTube come fonte. Ritorna {source_id}.

    ⏱️ Aspetta al massimo `attesa_max` secondi (default 25, tetto 270): se non ha finito
    torna {stato: "in_corso", job_id} e il lavoro continua; ritiralo con lavoro_esito(job_id)
    o rilancia la stessa chiamata. Le scritture su uno stesso notebook vanno una alla volta."""
    return await _lungo("source_add_youtube", ("source_add_youtube", notebook_id, url, wait),
                        notebook_id, attesa_max, _con_source_id(core.source_add_youtube), notebook_id, url,
                        wait=wait)


@mcp.tool()
async def source_add_drive(notebook_id: str, document_id: str,
                           doc_type: str = "doc", wait: bool = True,
                           attesa_max: float = 25.0) -> esiti.FonteAggiunta:
    """Collega un Google Drive document_id come fonte. doc_type: doc|slides|sheets|pdf.
    Ritorna {source_id}.

    ⏱️ Aspetta al massimo `attesa_max` secondi (default 25, tetto 270): se non ha finito
    torna {stato: "in_corso", job_id} e il lavoro continua; ritiralo con lavoro_esito(job_id)
    o rilancia la stessa chiamata. Le scritture su uno stesso notebook vanno una alla volta."""
    return await _lungo("source_add_drive",
                        ("source_add_drive", notebook_id, document_id, doc_type, wait),
                        notebook_id, attesa_max, _con_source_id(core.source_add_drive), notebook_id,
                        document_id, doc_type=doc_type, wait=wait)


@mcp.tool()
async def source_upload_link(notebook_id: str, title: str = "") -> esiti.LinkCaricamento:
    """Un link per CARICARE un file dal proprio dispositivo come fonte del notebook: da
    claude.ai o dal telefono, dove `source_add_file` non arriva (legge un path sul server).
    Vale 15 minuti e UNA volta sola; notebook e titolo li fissi qui (vuoto = il nome del
    file). Si apre in un browser (pagina per scegliere il file) o con `curl -T <file> '<url>/'`
    (con la barra in fondo: curl ci aggiunge il nome del file, che a NotebookLM serve).
    Massimo 200 MB, il limite di NotebookLM. Ritorna {url, scade_il, notebook, come}."""
    nb = await _aio(core.nb_get, notebook_id)
    t = caricamenti.apri(notebook_id, title)
    return {**caricamenti.link(t, caricamenti.scade_di(t)),
            "notebook": nb.get("title") if isinstance(nb, dict) else None,
            "come": ("apri l'url in un browser e scegli il file, oppure: curl -T <file> "
                     "'<url>/' (con la barra in fondo, così curl ci aggiunge il nome del "
                     "file). Vale una volta sola, per 15 minuti.")}


@mcp.tool()
async def source_delete(notebook_id: str, source_id: str, conferma: str = "") -> esiti.Cancellazione:
    """Elimina una fonte (irreversibile).

    Due tempi (05/10/2026): senza `conferma` NON cancella, restituisce `anteprima` (cosa
    sparirebbe) e un gettone `conferma` valido 5 minuti; richiamalo con gli stessi id e
    `conferma=<gettone>` per cancellare. Prima di confermare, mostra l'anteprima a chi te
    l'ha chiesto. Ritorna {cancellato, anteprima?, conferma?, scade_tra_s?}."""
    if not conferma:
        fonti = await _aio(core.source_list, notebook_id)
        voce = next((f for f in fonti if core._source_id_of(f) == source_id), None)
        if voce is None:
            raise ValueError(f"la fonte {source_id} non è nel notebook {notebook_id}")
        return _anteprima("source_delete", (notebook_id, source_id), voce)
    _conferma_o_errore(conferma, "source_delete", notebook_id, source_id)
    await _aio(core.source_delete, notebook_id, source_id)
    return {"cancellato": True, "source_id": source_id}


@mcp.tool()
async def source_replace(notebook_id: str, source_id: str, text: str = "", url: str = "",
                         title: str = "", conferma: str = "",
                         attesa_max: float = 25.0) -> esiti.Sostituzione:
    """Sostituisce una fonte con un testo nuovo (`text`) o un URL nuovo (`url`), uno dei due.

    NotebookLM non modifica una fonte: si aggiunge la nuova e POI si toglie la vecchia, così
    un errore lascia la vecchia intatta. ⚠️ L'id cambia sempre: chi conserva il vecchio
    source_id deve prendere quello nuovo. `title` vuoto = il titolo della vecchia (per un
    URL vale il titolo della pagina). Le fonti Drive non si sostituiscono: si riallineano
    con source_sync_drive, e l'id resta.

    Due tempi, come source_delete: senza `conferma` NON tocca niente, restituisce
    `anteprima` (la fonte che sparirebbe) e il gettone `conferma` (5 minuti); richiamalo con
    gli stessi id, lo stesso testo e `conferma=<gettone>`. ⏱️ Poi aspetta al massimo
    `attesa_max` secondi: se non ha finito torna {stato: "in_corso", job_id}, da ritirare
    con lavoro_esito(job_id). Ritorna {source_id, sostituita, id_cambiato,
    vecchia_cancellata, avviso?}."""
    if bool(text) == bool(url):
        raise ValueError("dammi il testo nuovo (text) OPPURE l'url nuovo (url), uno dei due")
    if not conferma:
        fonti = await _aio(core.source_list, notebook_id)
        voce = next((f for f in fonti if core._source_id_of(f) == source_id), None)
        if voce is None:
            raise ValueError(f"la fonte {source_id} non è nel notebook {notebook_id}")
        return {"anteprima": voce, "sostituita": source_id,
                "conferma": _gettoni.gettone("source_replace", notebook_id, source_id),
                "scade_tra_s": _gettoni.DURATA_S,
                "come": "richiama source_replace con gli stessi argomenti e conferma=<il gettone>"}
    _conferma_o_errore(conferma, "source_replace", notebook_id, source_id)
    return await _lungo("source_replace",
                        ("source_replace", notebook_id, source_id, hash(text), url, title),
                        notebook_id, attesa_max, core.source_replace, notebook_id, source_id,
                        text=text or None, url=url or None, title=title or None)


@mcp.tool()
async def source_drive_stato(notebook_id: str) -> list[esiti.FonteDrive]:
    """Le fonti Drive di un notebook e, per ognuna, se il documento su Drive è più nuovo
    (`indietro`). Le altre fonti non compaiono. Controlla fonte per fonte: su un notebook
    con molte fonti Drive può chiedere qualche secondo."""
    return await _aio(core.source_drive_stato, notebook_id)


@mcp.tool()
async def source_sync_drive(notebook_id: str, source_ids: Optional[list[str]] = None,
                            attesa_max: float = 25.0) -> esiti.SyncDrive:
    """Riallinea a Drive le fonti Drive di un notebook: stesso id, contenuto nuovo.
    `source_ids` vuoto = tutte quelle che source_drive_stato dà `indietro`.

    ⏱️ Aspetta al massimo `attesa_max` secondi: se non ha finito torna {stato: "in_corso",
    job_id}, da ritirare con lavoro_esito(job_id). Ritorna {chieste, sincronizzate,
    source_ids}."""
    ids = list(source_ids or [])
    if not ids:
        ids = [f["source_id"] for f in await _aio(core.source_drive_stato, notebook_id)
               if f.get("indietro")]
        if not ids:
            return {"chieste": 0, "sincronizzate": 0, "source_ids": []}
    return await _lungo("source_sync_drive", ("source_sync_drive", notebook_id, tuple(ids)),
                        notebook_id, attesa_max, core.source_sync_drive, notebook_id, ids)


@mcp.tool()
async def source_get_content(notebook_id: str, source_id: str) -> esiti.Contenuto:
    """Il testo che NotebookLM ha indicizzato per una fonte, senza elaborazione AI (per un
    audio la trascrizione, per una scansione il testo letto). Ritorna {content, title,
    source_type, char_count, url}."""
    return _da_json_o_testo(await _aio(core.source_get_content, notebook_id, source_id),
                            campo="content")


@mcp.tool()
async def source_rename(notebook_id: str, source_id: str, new_title: str) -> esiti.Rinominato:
    """Rinomina una fonte. Qui il notebook_id serve davvero (la CLI lo vuole
    come opzione obbligatoria). Ritorna {id, title, rinominato}."""
    await _aio(core.source_rename, notebook_id, source_id, new_title)
    return {"id": source_id, "title": new_title, "rinominato": True}


# ============================================================
# CHAT
# ============================================================

# Le query lasciate indietro dal client: query_id → (task, nascita). Vivono nel processo
# (stateless_http tiene un solo event loop); un riavvio le perde, e l'esito lo dice.
_QUERY_IN_CORSO: dict[str, tuple["asyncio.Task", float]] = {}
# La stessa domanda sullo stesso notebook → la stessa query (28/09). Un client con lo schema
# vecchio dei tool non vede notebook_query_esito: rilanciare la domanda è il suo modo di
# ritirarla, e senza questo indice ne farebbe partire un'altra (e ripartirebbe da zero).
_QUERY_PER_DOMANDA: dict[tuple, str] = {}
_QUERY_TTL = 1800.0           # una risposta non ritirata in 30 minuti si butta
ATTESA_MAX_TETTO = 270.0      # come il timeout del subprocess di core.notebook_query


def _attesa(attesa_max: float) -> float:
    return min(max(float(attesa_max), 1.0), ATTESA_MAX_TETTO)


QUERY_MAX_INSIEME = 4     # domande a NotebookLM che possono essere in corso nello stesso momento


def _pulisci_query() -> None:
    ora = time.monotonic()
    for qid, (task, nata) in list(_QUERY_IN_CORSO.items()):
        if task.done() and ora - nata > _QUERY_TTL:
            _QUERY_IN_CORSO.pop(qid, None)
    for chiave, qid in list(_QUERY_PER_DOMANDA.items()):
        if qid not in _QUERY_IN_CORSO:
            _QUERY_PER_DOMANDA.pop(chiave, None)


async def _aspetta_query(qid: str, task: "asyncio.Task", attesa_max: float) -> dict:
    try:
        r = await asyncio.wait_for(asyncio.shield(task), _attesa(attesa_max))
    except asyncio.TimeoutError:
        _QUERY_IN_CORSO[qid] = (task, _QUERY_IN_CORSO.get(qid, (task, time.monotonic()))[1])
        return {"stato": "in_corso", "query_id": qid,
                "nota": (f"NotebookLM non ha ancora risposto dopo {_attesa(attesa_max):.0f} s: "
                         "la query continua sul server. Chiama notebook_query_esito(query_id) "
                         "per ritirarla, oppure rilancia notebook_query con la STESSA domanda "
                         "sullo stesso notebook: si aggancia a questa invece di ripartire (è la "
                         "via per i client che non vedono ancora notebook_query_esito). Può "
                         "servire più di un giro: su un notebook grande NotebookLM arriva a "
                         "qualche minuto.")}
    _QUERY_IN_CORSO.pop(qid, None)
    _pulisci_query()
    return r


@mcp.tool()
async def notebook_query(notebook_id: str, question: str,
                         source_ids: Optional[list[str]] = None,
                         conversation_id: Optional[str] = None,
                         verbose: bool = False,
                         attesa_max: float = 25.0) -> esiti.Risposta:
    """Pone una domanda alla chat del notebook. Ritorna {answer, references,
    sources_used} in PROIEZIONE COMPATTA (#275): le references portano
    un'anteprima, il testo citato integrale arriva con verbose=True.
    Se l'answer contiene paragrafi SENZA marcatori [n], la risposta porta
    `senza_citazioni` (conteggio + anteprime) e una `nota`: quei paragrafi
    sono generati dal modello, non letti dalle fonti — ipotesi, non fatti.

    ⏱️ NotebookLM risponde in 20 s come in 2 minuti, e alcuni client chiudono la
    chiamata verso i 30 s («MCP tool call failed»). Perciò si aspetta al massimo
    `attesa_max` secondi (default 25, tetto 270): se la risposta non c'è ancora, torna
    {stato: "in_corso", query_id, nota} e la query CONTINUA sul server. Ritirala con
    notebook_query_esito(query_id), oppure RILANCIA la stessa domanda sullo stesso notebook,
    con gli stessi source_ids, conversation_id e verbose: si aggancia alla query in corso (o
    finita e non ritirata) invece di farne partire un'altra. Un client che sa aspettare
    passa attesa_max=270."""
    async def _corpo():
        _check_auth_or_raise()
        _pulisci_query()
        chiave = (notebook_id, question, tuple(source_ids or ()), conversation_id or "",
                  bool(verbose))
        qid = _QUERY_PER_DOMANDA.get(chiave)
        if qid is None or qid not in _QUERY_IN_CORSO:
            # Ogni domanda nuova è un thread con un sottoprocesso `nlm`: senza un tetto una
            # raffica di domande diverse ne apriva quante ne arrivavano.
            vive = sum(1 for t, _ in _QUERY_IN_CORSO.values() if not t.done())
            if vive >= QUERY_MAX_INSIEME:
                raise core.NLMError(
                    f"ci sono già {vive} domande in corso (il tetto è {QUERY_MAX_INSIEME}): ritira "
                    "un esito con notebook_query_esito, o riprova fra poco.")
            task = asyncio.create_task(lavori.in_nlm(
                core.notebook_query, notebook_id, question, source_ids=source_ids,
                conversation_id=conversation_id, verbose=verbose))
            qid = uuid.uuid4().hex[:12]
            _QUERY_IN_CORSO[qid] = (task, time.monotonic())
            _QUERY_PER_DOMANDA[chiave] = qid
        try:
            return await _aspetta_query(qid, _QUERY_IN_CORSO[qid][0], attesa_max)
        except Exception:
            _QUERY_IN_CORSO.pop(qid, None)
            _pulisci_query()
            raise
    return await _esito("notebook_query", _corpo())


@mcp.tool()
async def notebook_query_esito(query_id: str, attesa_max: float = 25.0) -> esiti.Risposta:
    """Ritira una notebook_query che era tornata `in_corso`. Aspetta al massimo
    `attesa_max` secondi (default 25, minimo 1, tetto 270): ritorna la risposta (stessa forma di
    notebook_query), di nuovo {stato: "in_corso", …} se NotebookLM non ha ancora finito,
    o l'errore della query. Un query_id sconosciuto è un errore: già ritirato, scaduto
    (30 minuti) o perso a un riavvio del servizio — rilancia la domanda."""
    async def _corpo():
        voce = _QUERY_IN_CORSO.get(query_id)
        if voce is None:
            raise ValueError(f"query_id {query_id!r} sconosciuto: già ritirato, scaduto "
                             "(30 minuti) o perso a un riavvio del servizio. Rilancia notebook_query.")
        try:
            return await _aspetta_query(query_id, voce[0], attesa_max)
        except Exception:
            _QUERY_IN_CORSO.pop(query_id, None)
            raise
    return await _esito("notebook_query_esito", _corpo())


@mcp.tool()
async def lavoro_esito(job_id: str, attesa_max: float = 25.0) -> esiti.Lavoro:
    """Ritira un lavoro lungo tornato {stato: "in_corso", job_id}: source_add_*, source_replace,
    source_sync_drive, studio_download, studio_create_all_9, nb_export, censimento. Aspetta al
    massimo `attesa_max` secondi (default 25, tetto 270): ritorna il risultato del tool
    originale, di nuovo «in_corso», o il suo errore.
    Un job_id sconosciuto è un errore: già ritirato, perso a un riavvio, o scaduto: un
    risultato resta ritirabile per 30 minuti dalla FINE del lavoro (dalla 0.87.0; prima
    contavano dall'avvio, e un lavoro di più di 30 minuti spariva appena finito)."""
    r = await _esito("lavoro_esito", lavori.aspetta(job_id, attesa_max))
    return r if isinstance(r, dict) else {"stato": "fatto", "risultato": r}


# ============================================================
# RICERCA, NOTE, CRONOLOGIA (P7, 10/10/2026)
# ============================================================

@mcp.tool()
async def research_start(notebook_id: str, query: str, source: str = "web",
                         mode: str = "fast") -> esiti.Ricerca:
    """Avvia una ricerca di fonti NUOVE su `query` (la «Discover» di Gemini Notebook). Non
    aggiunge niente al notebook: trova. source: web|drive; mode: fast (~30 s, ~10 fonti) o
    deep (~5 min, ~40 fonti e un report, solo web). Poi research_status (a ogni chiamata
    una lettura), poi research_import per aggiungere le fonti scelte. Ritorna {task_id, …}."""
    return await _aio(core.research_start, notebook_id, query, source=source, mode=mode)


@mcp.tool()
async def research_status(notebook_id: str, task_id: str = "", verbose: bool = False) -> esiti.Ricerca:
    """Stato di una ricerca: {status, task_id, sources_found, sources: [{index, title, url,
    tipo, cited}], report?, nota}. Una lettura sola, non aspetta: richiamalo finché status
    non è 'completed'. Subito dopo research_start può dire 'no_research' per qualche
    secondo (Google non mostra ancora il compito): la `nota` lo dice. Il report (deep) è
    troncato a 1500 caratteri, verbose=True lo dà intero con le descrizioni delle fonti."""
    return await _aio(core.research_status, notebook_id, task_id, verbose=verbose)


@mcp.tool()
async def research_import(notebook_id: str, task_id: str,
                          indices: Optional[list[int]] = None,
                          cited_only: bool = False) -> esiti.Ricerca:
    """Aggiunge al notebook le fonti trovate da una ricerca completata: tutte, quelle di
    `indices` (gli `index` di research_status), o con cited_only=True solo quelle citate
    dal report. Ritorna {imported_count, imported_sources, message}."""
    return await _aio(core.research_import, notebook_id, task_id, indices=indices,
                      cited_only=cited_only)


@mcp.tool()
async def note_list(notebook_id: str, verbose: bool = False) -> list[esiti.Nota]:
    """Le note scritte nel notebook (non le fonti): [{id, title, preview}]; verbose=True
    aggiunge il testo intero (`content`)."""
    return await _aio(core.note_list, notebook_id, verbose=verbose)


@mcp.tool()
async def note_save(notebook_id: str, content: str = "", title: str = "",
                    note_id: str = "") -> esiti.NotaSalvata:
    """Scrive una nota nel notebook. Senza note_id la crea (serve content); con note_id la
    modifica (cambia content e/o title, quelli lasciati vuoti restano come sono). Ritorna
    {note_id, creata}."""
    if note_id:
        await _aio(core.note_update, notebook_id, note_id, content=content or None,
                   title=title or None)
        return {"note_id": note_id, "creata": False}
    if not content:
        raise ValueError("note_save senza note_id crea una nota: serve content")
    return {"note_id": await _aio(core.note_create, notebook_id, content, title=title),
            "creata": True}


@mcp.tool()
async def note_delete(notebook_id: str, note_id: str, conferma: str = "") -> esiti.Cancellazione:
    """Cancella una nota in modo permanente. Due tempi, come le altre cancellazioni: senza
    `conferma` NON cancella e restituisce `anteprima` e un gettone valido 5 minuti;
    richiamalo con gli stessi id e `conferma=<gettone>`. Ritorna {cancellato, …}."""
    if not conferma:
        note = await _aio(core.note_list, notebook_id, verbose=True)
        nota = next((n for n in note if n.get("id") == note_id), None)
        if nota is None:
            raise ValueError(f"nessuna nota {note_id!r} in questo notebook (vedi note_list)")
        return _anteprima("note_delete", (notebook_id, note_id), {
            "notebook_id": notebook_id, "note_id": note_id, "title": nota.get("title"),
            "preview": str(nota.get("preview") or nota.get("content") or "")[:200]})
    _conferma_o_errore(conferma, "note_delete", notebook_id, note_id)
    await _aio(core.note_delete, notebook_id, note_id)
    return {"cancellato": True, "notebook_id": notebook_id, "note_id": note_id}


@mcp.tool()
async def chat_cronologia(notebook_id: str, conversation_id: str = "",
                          max_chars: int = 0) -> esiti.Cronologia:
    """La cronologia della chat del notebook (le domande fatte a Gemini Notebook, anche da
    altri client). Senza conversation_id: {sessions: [{conversation_id, turn_count,
    preview, is_active}]}. Con l'id: {transcript: [{turn, query, answer}]}; max_chars (0 =
    intero) tronca ogni testo dichiarandolo."""
    return await _aio(core.chat_cronologia, notebook_id, conversation_id, max_chars=max_chars)


# ============================================================
# STUDIO — create (9 tipi)
# ============================================================

@mcp.tool()
async def studio_create_audio(notebook_id: str,
                              format: str = "deep_dive",
                              length: str = "default",
                              language: str = "it",
                              focus: Optional[str] = None,
                              source_ids: Optional[list[str]] = None) -> esiti.ArtefattoCreato:
    """Crea Audio Overview (podcast). format: deep_dive|brief|critique|debate;
    length: short|default|long. RATE-LIMIT free tier: ~2-3 al giorno."""
    return _creato("audio", notebook_id, await _aio(core.studio_create_audio, notebook_id, format=format, length=length,
                      language=language, focus=focus, source_ids=source_ids))


@mcp.tool()
async def studio_create_video(notebook_id: str,
                              format: str = "explainer",
                              style: str = "auto_select",
                              style_prompt: Optional[str] = None,
                              focus: Optional[str] = None,
                              language: str = "it",
                              source_ids: Optional[list[str]] = None) -> esiti.ArtefattoCreato:
    """Crea Video Overview. format: explainer|brief|cinematic; style: auto_select|custom|
    classic|whiteboard|kawaii|anime|watercolor|retro_print|heritage|paper_craft (style_prompt
    per custom). Per cinematic `focus` è il prompt di regia intero."""
    return _creato("video", notebook_id, await _aio(core.studio_create_video, notebook_id, format=format, style=style,
                      style_prompt=style_prompt, focus=focus, language=language,
                      source_ids=source_ids))


@mcp.tool()
async def studio_create_slides(notebook_id: str,
                               format: str = "detailed_deck",
                               length: str = "default",
                               focus: Optional[str] = None,
                               language: str = "it",
                               source_ids: Optional[list[str]] = None) -> esiti.ArtefattoCreato:
    """Crea Slide Deck. format: detailed_deck|presenter_slides. length: short|default."""
    return _creato("slides", notebook_id, await _aio(core.studio_create_slides, notebook_id, format=format, length=length,
                      focus=focus, language=language, source_ids=source_ids))


@mcp.tool()
async def studio_create_mindmap(notebook_id: str,
                                title: str = "Mind Map",
                                source_ids: Optional[list[str]] = None) -> esiti.ArtefattoCreato:
    """Crea Mind Map. NOTA: titolo/lingua/focus ignorati dal motore."""
    return _creato("mindmap", notebook_id, await _aio(core.studio_create_mindmap, notebook_id, title=title, source_ids=source_ids))


@mcp.tool()
async def studio_create_infographic(notebook_id: str,
                                    orientation: str = "landscape",
                                    detail: str = "standard",
                                    style: str = "auto_select",
                                    focus: Optional[str] = None,
                                    language: str = "it",
                                    source_ids: Optional[list[str]] = None) -> esiti.ArtefattoCreato:
    """Crea Infographic (PNG). orientation: landscape|portrait|square;
    detail: concise|standard|detailed; style: auto_select|sketch_note|professional|
    bento_grid|editorial|instructional|bricks|clay|anime|kawaii|scientific."""
    return _creato("infographic", notebook_id, await _aio(core.studio_create_infographic, notebook_id,
                      orientation=orientation, detail=detail, style=style,
                      focus=focus, language=language, source_ids=source_ids))


@mcp.tool()
async def studio_create_data_table(notebook_id: str, description: str,
                                   language: str = "it",
                                   source_ids: Optional[list[str]] = None) -> esiti.ArtefattoCreato:
    """Crea Data Table. `description` OBBLIGATORIA (descrive le colonne)."""
    return _creato("data_table", notebook_id, await _aio(core.studio_create_data_table, notebook_id, description,
                      language=language, source_ids=source_ids))


@mcp.tool()
async def studio_create_report(notebook_id: str,
                               format: str = "Briefing Doc",
                               prompt: Optional[str] = None,
                               language: str = "it",
                               source_ids: Optional[list[str]] = None) -> esiti.ArtefattoCreato:
    """Crea Report. format: 'Briefing Doc'|'Study Guide'|'Blog Post'|'Create Your Own'
    (quest'ultimo vuole `prompt`: senza è un errore [argomento])."""
    return _creato("report", notebook_id, await _aio(core.studio_create_report, notebook_id, format=format, prompt=prompt,
                      language=language, source_ids=source_ids))


@mcp.tool()
async def studio_create_quiz(notebook_id: str,
                             count: int = 10,
                             difficulty: int = 2,
                             focus: Optional[str] = None,
                             source_ids: Optional[list[str]] = None) -> esiti.ArtefattoCreato:
    """Crea Quiz. difficulty 1=easy ... 5=hard."""
    return _creato("quiz", notebook_id, await _aio(core.studio_create_quiz, notebook_id, count=count, difficulty=difficulty,
                      focus=focus, source_ids=source_ids))


@mcp.tool()
async def studio_create_flashcards(notebook_id: str,
                                   difficulty: str = "medium",
                                   focus: Optional[str] = None,
                                   source_ids: Optional[list[str]] = None) -> esiti.ArtefattoCreato:
    """Crea Flashcards. difficulty: easy|medium|hard."""
    return _creato("flashcards", notebook_id, await _aio(core.studio_create_flashcards, notebook_id, difficulty=difficulty,
                      focus=focus, source_ids=source_ids))


@mcp.tool()
async def studio_create_all_9(notebook_id: str,
                              source_ids: Optional[list[str]] = None,
                              language: str = "it",
                              data_table_description: str = "Tabella con: Concetto, Definizione, Citazione dalla fonte.",
                              report_format: str = "Study Guide",
                              wait: bool = False,
                              skip: Optional[list[str]] = None,
                              attesa_max: float = 25.0) -> esiti.StudioTutti:
    """Crea tutti e 9 gli artefatti in sequenza. Ritorna {tipo: esito}, dove
    esito è l'artifact_id, "ERROR: <motivo>" se quel tipo è fallito (gli altri
    proseguono) o "SKIPPED" se era in `skip`.

    skip: tipi da saltare, es. ["audio"] per evitare il rate-limit.
    wait: False (default) lancia e ritorna subito gli id, la generazione
          continua su NotebookLM; True attende ogni artefatto (fino a 900s)
          prima di lanciare il successivo.

    ⏱️ Aspetta al massimo `attesa_max` secondi (default 25, tetto 270): se non ha finito
    torna {stato: "in_corso", job_id} e il lavoro continua; ritiralo con lavoro_esito(job_id)
    o rilancia la stessa chiamata. Le scritture su uno stesso notebook vanno una alla volta."""
    return await _lungo("studio_create_all_9",
                        ("studio_create_all_9", notebook_id, tuple(source_ids or ()), language,
                         report_format, wait, tuple(skip or ())),
                        notebook_id, attesa_max, core.studio_create_all_9, notebook_id,
                        source_ids=source_ids,
                      language=language, data_table_description=data_table_description,
                      report_format=report_format, wait=wait,
                      skip=tuple(skip or ()))


# ============================================================
# STUDIO — status / wait / delete / rename
# ============================================================

@mcp.tool()
async def studio_list(notebook_id: str, verbose: bool = False) -> list[esiti.Artefatto]:
    """Lista gli artefatti studio di un notebook.

    Default COMPATTO: per ognuno solo id/type/status/label (il titolo o, se manca, i
    primi 80 char del focus). verbose=True restituisce il JSON pieno (titolo, focus
    intero, date, fonti, indirizzi): usalo solo se ti serve davvero il dettaglio."""
    return await _aio(core.studio_list, notebook_id, verbose=verbose)


@mcp.tool()
async def studio_status(notebook_id: str, artifact_id: str, verbose: bool = False) -> esiti.Artefatto:
    """Stato di un singolo artefatto (id/type/status/label); {} se l'artifact_id non è
    in quel notebook. verbose=True per l'artefatto pieno col focus."""
    return await _aio(core.studio_status, notebook_id, artifact_id, verbose=verbose)


@mcp.tool()
async def studio_wait(notebook_id: str, artifact_id: str,
                      poll_interval: float = 5.0, timeout: float = 25.0) -> esiti.ArtefattoAttesa:
    """Aspetta che un artefatto studio sia pronto, al massimo `timeout` secondi (tetto 25).
    Se non è pronto restituisce l'ultimo stato con `in_corso: true`: richiamalo. Il tetto
    esiste perché da claude.ai una chiamata oltre ~30 s cade."""
    return await _aio(core.studio_wait, notebook_id, artifact_id,
                      poll_interval=min(max(float(poll_interval), 1.0), 10.0),
                      timeout=min(float(timeout), 25.0),
                      restituisci_al_tetto=True)


@mcp.tool()
async def studio_delete(notebook_id: str, artifact_id: str, conferma: str = "") -> esiti.Cancellazione:
    """Cancella un artefatto studio (irreversibile).

    Due tempi (05/10/2026): senza `conferma` NON cancella, restituisce `anteprima` (cosa
    sparirebbe) e un gettone `conferma` valido 5 minuti; richiamalo con gli stessi id e
    `conferma=<gettone>` per cancellare. Prima di confermare, mostra l'anteprima a chi te
    l'ha chiesto. Ritorna {cancellato, anteprima?, conferma?, scade_tra_s?}."""
    if not conferma:
        arts = await _aio(core.studio_list, notebook_id)
        voce = next((a for a in arts if a.get("id") == artifact_id), None)
        if voce is None:
            raise ValueError(f"l'artefatto {artifact_id} non è nel notebook {notebook_id}")
        return _anteprima("studio_delete", (notebook_id, artifact_id), voce)
    _conferma_o_errore(conferma, "studio_delete", notebook_id, artifact_id)
    await _aio(core.studio_delete, notebook_id, artifact_id)
    return {"cancellato": True, "artifact_id": artifact_id}


@mcp.tool()
async def studio_rename(notebook_id: str, artifact_id: str, new_title: str) -> esiti.Rinominato:
    """Rinomina un artefatto studio. L'artifact_id è globale: notebook_id resta
    nella firma per coerenza con gli altri tool ma viene IGNORATO (non arriva
    alla CLI). Ritorna {id, title, rinominato}."""
    await _aio(core.studio_rename, notebook_id, artifact_id, new_title)
    return {"id": artifact_id, "title": new_title, "rinominato": True}


# ============================================================
# STUDIO — download (un solo tool, dispatcha per kind)
# ============================================================

def _scarica_e_descrivi(kind: str, notebook_id: str, output_path: str,
                        artifact_id: Optional[str]) -> dict:
    p = core.studio_download(kind, notebook_id, output_path, artifact_id=artifact_id)
    # Prima qui c'era `return str(p)`: un percorso che sul disco di chi chiama NON
    # ESISTE, restituito come se fosse un risultato utilizzabile. Chi lo riceveva
    # provava ad aprirlo e trovava il nulla — il valore era vero sul server e falso
    # per il lettore. Ora il ritorno dice DOVE prenderlo davvero.
    return {
        "name": p.name,
        "bytes": p.stat().st_size,
        "download_url": f"/admin/nlm/artifact/{p.name}",
        "link": link_firmati.link(p.name, p),
        "nota": "Il file è sul server: aprilo da `link.url` (30 minuti, senza password) o "
                "dal pannello /admin/nlm. Il path del container non è raggiungibile da qui.",
    }


@mcp.tool()
async def studio_download(kind: str, notebook_id: str, output_path: str,
                          artifact_id: Optional[str] = None, attesa_max: float = 25.0) -> esiti.Scaricato:
    """Scarica un artefatto. kind: audio|video|slides|mindmap|infographic|data_table|report|quiz|flashcards.

    `output_path` vale come NOME del file, non come destinazione: il file nasce sul
    filesystem del SERVER, nella directory degli artefatti. Ritorna dove prenderlo, non un
    path da aprire in locale: `link.url` è un link firmato del gateway, apribile da un
    browser senza password per 30 minuti (scade a `link.scade_il`, e un riavvio di nb1777
    lo invalida); `download_url` è la stessa cosa dal pannello admin.

    ⏱️ Aspetta al massimo `attesa_max` secondi (default 25, tetto 270): se non ha finito
    torna {stato: "in_corso", job_id} e il lavoro continua; ritiralo con lavoro_esito(job_id)
    o rilancia la stessa chiamata. Le scritture su uno stesso notebook vanno una alla volta."""
    return await _lungo("studio_download",
                        ("studio_download", kind, notebook_id, output_path, artifact_id),
                        notebook_id, attesa_max, _scarica_e_descrivi, kind, notebook_id,
                        output_path, artifact_id)


# ============================================================
# LAVORI IN BLOCCO (P14, 11/10/2026)
# ============================================================

@mcp.tool()
async def source_describe(source_id: str) -> esiti.Descrizione:
    """Il riassunto di una fonte scritto da Gemini, con le parole chiave. Usa la quota di
    Gemini Notebook (usage_get). Per il testo della fonte senza elaborazione AI:
    source_get_content."""
    return await _aio(core.source_describe, source_id)


def _censisci_con_link(notebook_ids: Optional[list[str]], descrizioni: bool,
                       contenuti: bool) -> dict:
    r = core.censisci(notebook_ids, descrizioni=descrizioni, contenuti=contenuti)
    return {**r, "download_url": f"/admin/nlm/artifact/{r['name']}",
            "link": link_firmati.link(r["name"], core.artifact_path(r["name"])),
            "nota": "Il file JSON è sul server: aprilo da `link.url` (30 minuti, senza "
                    "password) o dal pannello /admin/nlm."}


@mcp.tool()
async def nb_export(notebook_id: str, contenuti: bool = True, descrizioni: bool = False,
                    attesa_max: float = 25.0) -> esiti.Censimento:
    """Un notebook in un file JSON sul server: le fonti con titolo, tipo e url, e a scelta il
    testo di ognuna (`contenuti`, default sì) e il riassunto di Gemini (`descrizioni`, usa
    la quota). Ritorna {name, bytes, fonti, errori, link}: `link.url` scarica il file per 30
    minuti. Un errore su una fonte sta nella fonte (`errore`) e si conta, non ferma il resto.

    ⏱️ Aspetta al massimo `attesa_max` secondi (default 25, tetto 270): se non ha finito torna
    {stato: "in_corso", job_id}; ritiralo con lavoro_esito(job_id)."""
    return await _lungo("nb_export", ("nb_export", notebook_id, contenuti, descrizioni),
                        notebook_id, attesa_max, _censisci_con_link, [notebook_id],
                        descrizioni, contenuti)


@mcp.tool()
async def censimento(contenuti: bool = False, descrizioni: bool = False,
                     attesa_max: float = 25.0) -> esiti.Censimento:
    """Il censimento di TUTTI i notebook in un file JSON sul server: per ognuno le fonti con
    titolo, tipo e url; a scelta il testo (`contenuti`) e il riassunto di Gemini
    (`descrizioni`, usa la quota: una chiamata per fonte). Con i testi può durare ore (il
    21/09, 2.662 fonti, 2 h 53 min): dopo `attesa_max` secondi (default 25, tetto 270) torna
    {stato: "in_corso", job_id} e si ritira con lavoro_esito(job_id); un censimento breve
    torna direttamente il risultato: {name, bytes, notebooks, fonti, errori, link}."""
    return await _lungo("censimento", ("censimento", contenuti, descrizioni), "*censimento*",
                        attesa_max, _censisci_con_link, None, descrizioni, contenuti)


# ============================================================
# STUDIO — export
# ============================================================

@mcp.tool()
async def studio_export_to_docs(notebook_id: str, artifact_id: str,
                                title: Optional[str] = None) -> esiti.Esportazione:
    """Esporta un Report su Google Docs. Ritorna {url, artifact_id}."""
    url = await _aio(core.studio_export_to_docs, notebook_id, artifact_id, title=title)
    return {"url": url, "artifact_id": artifact_id}


@mcp.tool()
async def studio_export_to_sheets(notebook_id: str, artifact_id: str,
                                  title: Optional[str] = None) -> esiti.Esportazione:
    """Esporta una Data Table su Google Sheets. Ritorna {url, artifact_id}."""
    url = await _aio(core.studio_export_to_sheets, notebook_id, artifact_id, title=title)
    return {"url": url, "artifact_id": artifact_id}


# ============================================================
# DOCTOR
# ============================================================

@mcp.tool()
async def usage_get() -> esiti.Quota:
    """La quota di Gemini Notebook: quanto resta nelle due finestre (una breve che scorre e
    una settimanale), con l'ora in cui ciascuna si azzera, e il piano. Chiamala quando i
    tool cominciano a fallire senza un errore di autenticazione: dice se è la quota.
    Ritorna {windows: [{window, percent_used, percent_remaining, resets_at}], tier}."""
    return await _aio(core.usage_get)


@mcp.tool()
async def doctor() -> esiti.Doctor:
    """Diagnostica: nlm reachable + count notebook + canonico del blocco memoria + quota
    (`quota`, come usage_get; un errore lì non fa fallire il resto)."""
    d = await _aio(core.doctor)
    try:
        d["quota"] = await _aio(core.usage_get)
    except Exception as exc:                              # noqa: BLE001 — diagnostica
        d["quota"] = {"errore": str(exc)[:300]}
    # Canonico anche qui: doctor è la chiamata tipica d'avvio sessione, così il
    # canonico atterra senza un tool dedicato. Fail-open (get_canonical non alza).
    d["canonico"] = canonical.public_view(await asyncio.to_thread(canonical.get_canonical))
    return d


@mcp.tool()
async def canonico(full: bool = False, taglio: str = "pieno") -> esiti.Canonico:
    """MEMORIA 1777 (canale B) — DICHIARA il canonico del blocco di memoria: la
    versione «buona» con cui una sessione dovrebbe allinearsi. Da 0.44.0 è un FILE
    del prodotto (neutro, versionato con vps1777), non più un notebook.
    Chiamalo all'avvio se la versione in testa al blocco che porti potrebbe essere
    vecchia, e confrontala: se sei più vecchio sei disallineato.
    `full=true` è la CURA: restituisce il testo della disciplina nel `taglio`
    chiesto (`pieno` | `lite` | `micro`) più i due strati LOCALI dell'installazione
    — `fatti` (chi è l'utente) ed `errata` (falsi corretti) — ognuno con la sua
    origine, così ti allinei in contesto senza aspettare che le superfici vengano
    aggiornate a mano. Fail-open: `available: false` se il file non è leggibile."""
    # NON via _aio: non serve l'auth nlm (è un file locale) ed è fail-open per
    # contratto (deve poter dire "available: false" invece di sollevare).
    data = await asyncio.to_thread(canonical.get_canonical)
    if full:
        return await asyncio.to_thread(canonical.full_view, data, taglio=taglio)
    return canonical.public_view(data)


@mcp.tool()
async def memoria_check(versione_portata: str) -> esiti.MemoriaCheck:
    """MEMORIA 1777 — il VERDETTO: confronta la versione del blocco di memoria che
    porti (es. 'v2.2') col canonico attuale. Ritorna `{canonico, data, stale,
    delta}`, più `portata` (la tua versione normalizzata) e, se sei vecchio, le
    `note` del canonico. Fail-open: se il canonico non è leggibile, o la versione
    passata non si riconosce, `stale: null` con una `nota` che lo dice.
    Effetto collaterale che è IL PUNTO: se sei vecchio (`stale:true`), manda al
    proprietario UN ping Telegram (max 1 al giorno per coppia portata→canonico) — così
    anche se la sessione ignora il verdetto, lui lo sa. Chiamalo all'avvio se la
    versione in testa al tuo blocco potrebbe essere superata."""
    verdict = await asyncio.to_thread(memoria.compare, versione_portata)
    if verdict.get("stale") and verdict.get("canonico"):
        await asyncio.to_thread(memoria.note_drift, versione_portata, verdict["canonico"])
    return verdict


@mcp.tool()
async def memoria_ack(versione: str) -> esiti.MemoriaAck:
    """MEMORIA 1777 — l'ACK: registra che le superfici cloud (claude.ai: preferenze
    e istruzioni dei Project) sono state aggiornate a `versione`, e spegne il
    promemoria Telegram fino al prossimo bump del canonico. È la stessa cosa del
    bottone «✓ Fatto» sul bot. ⚠️ Chiamalo SOLO su dichiarazione esplicita di chi
    ti parla («ho incollato»): un ack scritto senza il fatto dietro è la
    dichiarazione senza verifica che la disciplina stessa vieta."""
    acked = await asyncio.to_thread(memoria.set_ack, versione)
    canon = await asyncio.to_thread(canonical.get_canonical)
    return {
        "ok": True,
        "acked": acked,
        "canonico": canon["version"] if canon else None,
        "allineato": bool(canon and memoria.parse_version(acked) == (canon["major"], canon["minor"])),
    }


@mcp.custom_route("/internal/notifications", methods=["GET"])
async def internal_notifications(request: "Request") -> "JSONResponse":
    """Il bot preleva qui le notifiche da mandare a Neo (drift + promemoria cloud).
    Interno (secret condiviso): non è un tool pubblico, così una sessione non può
    svuotare la coda al posto del bot."""
    if not _internal_ok(request):
        return JSONResponse({"error": "forbidden"}, status_code=403)
    items = await asyncio.to_thread(memoria.drain)
    return JSONResponse({"items": items})


@mcp.custom_route("/internal/canonico/ack", methods=["POST"])
async def internal_canonico_ack(request: "Request") -> "JSONResponse":
    """Il bot registra qui l'ack del bottone «✓ Fatto»: superfici cloud aggiornate
    a `version`. Spegne il promemoria fino al prossimo bump del canonico."""
    if not _internal_ok(request):
        return JSONResponse({"error": "forbidden"}, status_code=403)
    try:
        body = await request.json()
    except (ValueError, TypeError):
        return JSONResponse({"error": "bad_json"}, status_code=400)
    version = str((body or {}).get("version") or "").strip()
    if not version:
        return JSONResponse({"error": "missing_version"}, status_code=400)
    acked = await asyncio.to_thread(memoria.set_ack, version)
    return JSONResponse({"ok": True, "acked": acked})


# ============================================================
# main
# ============================================================

if __name__ == "__main__":
    print(f"[nb1777-mcp] {TRANSPORT} on {HOST}:{PORT}")
    mcp.run(transport=TRANSPORT)


# ── /health — la sonda che il compose interroga (vaglio corso1777, 03/09) ────────
# Come per archive-mcp: il check TCP-only faceva passare per sano un processo
# con la porta aperta e l'app rotta, e su quel verde si appoggia il HEALTH-GATE
# dell'updater. Qui la sonda prova settings + volume dati (nlm_home leggibile) —
# MAI una chiamata a NotebookLM: un health che dipende da un servizio esterno
# riavvia il container per i guasti degli altri. Espone anche la revisione MCP
# massima dell'SDK spedito nell'immagine (osservabile, non dedotta dal lock).
@mcp.custom_route("/health", methods=["GET"])
async def health(_request: "Request") -> "JSONResponse":
    import importlib.metadata
    from pathlib import Path

    try:
        home = Path(get_settings().nlm_home)
        home_ok = home.is_dir()
    except Exception as exc:  # noqa: BLE001 — QUALUNQUE guasto = non healthy
        return JSONResponse({"status": "error", "reason": str(exc)[:200]}, status_code=503)
    if not home_ok:
        return JSONResponse({"status": "error", "reason": "nlm_home assente"}, status_code=503)
    try:
        from mcp.types import LATEST_PROTOCOL_VERSION
        sdk = importlib.metadata.version("mcp")
    except Exception:  # noqa: BLE001 — la versione è informativa, non gate
        sdk, LATEST_PROTOCOL_VERSION = None, None
    return JSONResponse({
        "status": "ok",
        "mcp_sdk": sdk,
        "mcp_protocol_max": LATEST_PROTOCOL_VERSION,
    })
