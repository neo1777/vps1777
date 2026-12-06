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
import re
from typing import Any

LETTURA, DOMANDE, SCRITTURA = "lettura", "domande", "scrittura"
LIVELLI = (LETTURA, DOMANDE, SCRITTURA)

# Per servizio: che cosa LEGGE, che cosa CHIEDE, che cosa SCRIVE. A decidere sono solo i primi
# due elenchi: ciò che non è lì è scrittura, anche se non sta nel terzo. Il terzo serve a sapere
# quali nomi sono strumenti VERI (l'audit scrive il nome di uno strumento rifiutato solo se lo è)
# e a tenere la prova che ogni strumento dei servizi sta in esattamente un elenco.
STRUMENTI: dict[str, dict[str, frozenset[str]]] = {
    "archive": {
        LETTURA: frozenset({
            "search", "search_ibrida", "count", "check_term", "get_context", "get_conversation",
            "get_many", "precedenti", "delta", "list_projects", "archive_stats",
            "list_databases", "describe_databases", "temi", "check_integrity", "get_session",
            "get_stirpe"}),
        DOMANDE: frozenset(),
        SCRITTURA: frozenset({"set_description", "set_ruolo"}),
    },
    "nb1777": {
        LETTURA: frozenset({
            "nb_list", "nb_get", "nb_describe", "source_list", "source_get_content",
            "source_describe", "source_drive_stato", "lavoro_esito", "studio_list",
            "studio_status", "studio_wait", "research_status", "note_list", "chat_cronologia",
            "doctor", "usage_get", "canonico"}),
        # la domanda resta nella cronologia del notebook e consuma la quota del proprietario
        DOMANDE: frozenset({"notebook_query", "notebook_query_esito"}),
        SCRITTURA: frozenset({
            "nb_create", "nb_rename", "nb_delete", "source_add_url", "source_add_text",
            "source_add_file", "source_add_youtube", "source_add_drive", "source_delete",
            "nb_export", "censimento", "source_upload_link", "source_rename", "source_replace",
            "source_sync_drive", "studio_create_audio", "studio_create_video",
            "studio_create_slides", "studio_create_mindmap", "studio_create_infographic",
            "studio_create_data_table", "studio_create_report", "studio_create_quiz",
            "studio_create_flashcards", "studio_create_all_9", "studio_delete", "studio_rename",
            "studio_download", "studio_export_to_docs", "studio_export_to_sheets",
            "research_start", "research_import", "note_save", "note_delete", "memoria_check",
            "memoria_ack"}),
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


def nome_per_l_audit(servizio: str, nome: Any) -> str:
    """Il nome di uno strumento rifiutato, com'è solo se è uno strumento vero del servizio. Il
    nome lo sceglie il client: scritto com'è sarebbe testo libero nel registro, e cambiandolo a
    ogni chiamata il conto dei rifiuti ripetuti non scatterebbe mai."""
    suoi = STRUMENTI.get(servizio, {})
    veri = suoi.get(LETTURA, frozenset()) | suoi.get(DOMANDE, frozenset()) | suoi.get(SCRITTURA, frozenset())
    return nome if isinstance(nome, str) and nome in veri else "sconosciuto"


# La forma di un nome di strumento: è ciò che resta, di un nome scelto dal client, quando il
# gateway non ha un elenco con cui confrontarlo.
_FORMA_DI_UN_NOME = re.compile(r"[A-Za-z0-9_./-]{1,80}")


def nome_di_una_chiamata(servizio: str, nome: Any) -> str:
    """Il nome da scrivere nell'audit per una chiamata inoltrata. Di un servizio con gli elenchi
    è il nome vero o una parola fissa, come per i rifiuti. Di un upstream aggiunto da chi
    installa, di cui il gateway non sa gli strumenti, è il nome solo se ne ha la forma: una
    frase o un a capo messi al posto del nome non entrano nel registro. Ciò che resta: per
    quell'upstream un client autorizzato può ancora scrivere una stringa opaca di 80 caratteri
    per chiamata (un esadecimale ha la forma di un nome). Non è un nome verificato; lo sarebbe
    se il gateway imparasse i nomi dal `tools/list` che vede passare."""
    if servizio in STRUMENTI:
        return nome_per_l_audit(servizio, nome)
    return nome if isinstance(nome, str) and _FORMA_DI_UN_NOME.fullmatch(nome) else "sconosciuto"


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
    if not (isinstance(dato, dict)
            or (isinstance(dato, list) and dato and all(isinstance(m, dict) for m in dato))):
        raise NonLeggibile("non è un messaggio né un elenco di messaggi")
    try:
        riscrivi(dato)      # ciò che si accetta deve potersi riscrivere: lo si scopre QUI
    except (ValueError, TypeError, RecursionError) as exc:
        raise NonLeggibile("non si può riscrivere") from exc
    return dato


def riscrivi(dato: list[Any] | dict[str, Any]) -> bytes:
    """In ASCII: tutto ciò che non lo è esce come `\\uXXXX`, anche un mezzo surrogato, che in
    UTF-8 non si potrebbe scrivere (la prima stesura ci provava, e l'eccezione saliva a posto
    dell'upstream già preso). NaN e Infinity non sono JSON, e un altro lettore può non
    accettarli: qui sollevano."""
    return json.dumps(dato, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode("ascii")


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
