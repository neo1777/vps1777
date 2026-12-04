"""Che cosa può fare un connettore sul suo servizio (tappa 2 del login, 04/12/2026).

Tre livelli, dal meno al più: `lettura`, `domande`, `scrittura`. Il livello sta nella scheda del
client accanto al servizio (`oauth.py`), lo sceglie il proprietario sulla pagina di consenso, e il
proxy lo fa rispettare a ogni richiesta con ciò che sta qui.

Il principio è l'elenco CHIUSO di ciò che è ammesso, non l'elenco di ciò che è vietato:
  · uno strumento passa a un connettore limitato solo se il suo nome sta, scritto identico, in
    uno degli elenchi qui sotto. Uno strumento nuovo, o sconosciuto, è scrittura finché qualcuno
    non lo mette in un elenco;
  · lo stesso per i METODI del protocollo: passano quelli che si conoscono e che non cambiano
    niente. Il giorno che il protocollo o un servizio guadagna un metodo che scrive, il gateway
    non lo conosce e non lo lascia passare.

Che cosa vuol dire «leggere» qui: dopo la chiamata non è cambiato niente che il proprietario
vedrebbe, e nessun altro ha ricevuto il modo di cambiarlo. Per questo una domanda a un notebook
NON è lettura (resta nella cronologia del notebook e consuma quota) e ha un livello suo.

Gli elenchi non possono essere più larghi di ciò che i servizi dichiarano: una prova
(`tools/tests/test_permessi_dei_connettori.py`) legge le `ANNOTAZIONI` dei due servizi e chiede
che ogni loro strumento stia in esattamente un posto, e che nessuno strumento con
`readOnlyHint` falso stia fra quelli che un connettore limitato può chiamare.
"""
from __future__ import annotations

import json
from typing import Any

LETTURA, DOMANDE, SCRITTURA = "lettura", "domande", "scrittura"
LIVELLI = (LETTURA, DOMANDE, SCRITTURA)

# Per servizio: che cosa LEGGE e che cosa CHIEDE. Tutto il resto è scrittura.
STRUMENTI: dict[str, dict[str, frozenset[str]]] = {
    "archive": {
        LETTURA: frozenset({
            "search", "search_ibrida", "count", "check_term", "get_context", "get_conversation",
            "get_many", "precedenti", "delta", "list_projects", "archive_stats",
            "list_databases", "describe_databases", "temi", "check_integrity", "get_session",
            "get_stirpe"}),
        DOMANDE: frozenset(),
    },
    "nb1777": {
        LETTURA: frozenset({
            "nb_list", "nb_get", "nb_describe", "source_list", "source_get_content",
            "source_describe", "source_drive_stato", "lavoro_esito", "studio_list",
            "studio_status", "studio_wait", "research_status", "note_list", "chat_cronologia",
            "doctor", "usage_get", "canonico"}),
        # la domanda resta nella cronologia del notebook e consuma la quota del proprietario
        DOMANDE: frozenset({"notebook_query", "notebook_query_esito"}),
    },
}

# Che cosa dice la pagina di consenso per ogni livello di ogni servizio. Un servizio che non è
# qui (un upstream aggiunto da chi installa) ha un livello solo, la scrittura: di lui il gateway
# non sa quali strumenti leggano, e offrire «solo leggere» sarebbe offrire un connettore che non
# può chiamare niente.
DICE: dict[str, dict[str, str]] = {
    "archive": {
        LETTURA: "può solo leggere: cercare e leggere le tue conversazioni archiviate",
        SCRITTURA: "può leggere e scrivere: in più, cambiare la descrizione e il ruolo degli "
                   "archivi",
    },
    "nb1777": {
        LETTURA: "può solo leggere: elencare e leggere notebook, fonti, note e cronologia",
        DOMANDE: "può leggere e fare domande ai notebook: le domande restano nella cronologia "
                 "del notebook e consumano la tua quota",
        SCRITTURA: "può leggere, fare domande e scrivere: creare, rinominare, cancellare, "
                   "caricare fonti, generare ed esportare artefatti",
    },
}
_DICE_ALTRI = "tutto ciò che questo servizio offre, in lettura e in scrittura"


def livelli_di(servizio: str) -> tuple[str, ...]:
    """I livelli che si possono concedere su un servizio, dal meno al più."""
    return tuple(liv for liv in LIVELLI if liv in DICE.get(servizio, {})) or (SCRITTURA,)


def dice(servizio: str, livello: str) -> str:
    return DICE.get(servizio, {}).get(livello, _DICE_ALTRI)


def strumenti_ammessi(servizio: str, livello: str) -> frozenset[str] | None:
    """Gli strumenti che un connettore di quel livello può chiamare. None = tutti (scrittura).
    Un livello che il servizio non ha non ammette niente."""
    if livello == SCRITTURA:
        return None
    suoi = STRUMENTI.get(servizio)
    if suoi is None or livello not in livelli_di(servizio):
        return frozenset()
    return suoi[LETTURA] | (suoi[DOMANDE] if livello == DOMANDE else frozenset())


# I metodi del protocollo che un connettore limitato può mandare. `tools/call` è a parte: passa
# se lo strumento è ammesso. Le notifiche del ciclo di vita non hanno effetti sui dati.
METODI_CHE_LEGGONO = frozenset({
    "initialize", "ping", "tools/list",
    "resources/list", "resources/read", "resources/templates/list",
    "prompts/list", "prompts/get", "completion/complete",
    "notifications/initialized", "notifications/cancelled", "notifications/progress",
    "notifications/roots/list_changed",
})

# Dove sta l'endpoint MCP sotto il servizio, e con quali metodi HTTP ci si parla (POST i
# messaggi, GET il flusso dal server, DELETE la fine della sessione). Un connettore limitato
# raggiunge SOLO questo: se sotto lo stesso servizio ci fosse un'altra strada (un caricamento, un
# download), il controllo sul corpo si aggirerebbe cambiando indirizzo.
PERCORSO_MCP = "mcp"
METODI_HTTP = frozenset({"POST", "GET", "DELETE"})


class NonLeggibile(ValueError):
    """Il corpo non è ciò che il gateway sa giudicare: non si inoltra «nel dubbio»."""


def _senza_doppioni(coppie: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in coppie:
        if k in out:
            # due lettori dello stesso testo possono scegliere due valori diversi: è il modo
            # classico per far vedere al gateway un metodo e all'upstream un altro
            raise NonLeggibile("chiave doppia")
        out[k] = v
    return out


def leggi(corpo: bytes | None) -> list[Any] | dict[str, Any]:
    """Il corpo di un POST come lo giudica il gateway: un messaggio JSON-RPC o un elenco di
    messaggi. Chi chiama inoltra CIÒ CHE TORNA DI QUI riscritto (`riscrivi`), non i byte
    ricevuti: così l'upstream vede per costruzione la stessa cosa su cui si è deciso."""
    try:
        dato = json.loads(corpo or b"", object_pairs_hook=_senza_doppioni)
    except NonLeggibile:
        raise
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        raise NonLeggibile("non è JSON") from exc
    if isinstance(dato, dict):
        return dato
    if isinstance(dato, list) and dato and all(isinstance(m, dict) for m in dato):
        return dato
    raise NonLeggibile("non è un messaggio né un elenco di messaggi")


def riscrivi(dato: list[Any] | dict[str, Any]) -> bytes:
    return json.dumps(dato, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def negato(messaggio: dict[str, Any], ammessi: frozenset[str]) -> str | None:
    """Perché questo messaggio non passa a un connettore limitato, o None se passa.
    Un oggetto senza `method` è la risposta del client a una richiesta del server: passa."""
    if "method" not in messaggio:
        return None
    metodo = messaggio["method"]
    if not isinstance(metodo, str):
        return "metodo non valido"
    if metodo == "tools/call":
        parametri = messaggio.get("params")
        nome = parametri.get("name") if isinstance(parametri, dict) else None
        if not isinstance(nome, str) or nome not in ammessi:
            return "strumento non concesso"
        return None
    return None if metodo in METODI_CHE_LEGGONO else "metodo non concesso"


def risposta_di_rifiuto(dato: list[Any] | dict[str, Any], perche: dict[int, str]) -> Any:
    """La risposta JSON-RPC a una richiesta rifiutata. Ogni messaggio con un `id` riceve il suo
    errore (in un batch rifiutato TUTTI, anche quelli che da soli sarebbero passati: niente del
    batch è stato inoltrato); una notifica non ha risposta. None = non c'è niente da rispondere.
    `perche`: posizione del messaggio → motivo, per quelli che hanno causato il rifiuto."""
    messaggi = dato if isinstance(dato, list) else [dato]
    errori = []
    for i, m in enumerate(messaggi):
        if "method" not in m or "id" not in m:
            continue
        motivo = perche.get(i, "rifiutato insieme al resto della richiesta")
        errori.append({"jsonrpc": "2.0", "id": m["id"], "error": {
            "code": -32001,
            "message": f"vps1777: {motivo}. Questo connettore ha un permesso limitato; per "
                       "questa operazione ne serve uno con un permesso più largo."}})
    if not errori:
        return None
    return errori if isinstance(dato, list) else errori[0]
