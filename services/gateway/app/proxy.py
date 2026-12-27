"""
Reverse proxy MCP — /<SECRET>/<service>/<path:path> → http://<upstream>/<path>.

Verifica:
  1. SECRET nel path == GATEWAY_SECRET
  2. Bearer token JWT typ=access (se OAUTH_REQUIRED=true)
  3. service ∈ GATEWAY_UPSTREAMS

Streaming bidirezionale via httpx.AsyncClient. Niente buffering (compatibilità
MCP streamable-http che usa chunked transfer + SSE).
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import unquote

import httpx
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from .audit import audit
from .jwt_helpers import JWTError, verify
from . import permessi
from .oauth import client_registrato, permesso_del_client, servizio_concesso
from .risposte import RispostaChiusa
from .settings import get_settings

log = logging.getLogger(__name__)

# Header che non vanno propagati tra hop
HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "host",
}


# S11 (05/10/2026): una riga d'audit per ogni chiamata a un tool, con nome, durata ed
# esito. Prima `proxy_request` diceva solo servizio e status HTTP, scritto quando partono
# gli header: un tool che moriva a metà, o un client che chiudeva prima (claude.ai a
# circa 30 s), restava un 200. Gli ARGOMENTI non si registrano mai: possono essere
# testo personale; il nome del tool no, ma lo sceglie il client: nel registro entra passando da
# `permessi.nome_di_una_chiamata` (uno strumento vero del servizio, o la forma di un nome).
_ERRORE_TOOL = b'"isError":true'


def tool_chiamati(body: bytes | None) -> list[str]:
    """I nomi dei tool in un corpo JSON-RPC (`tools/call` → `params.name`), anche in un
    batch. Nient'altro del corpo esce di qui."""
    if not body:
        return []
    try:
        msg = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return []
    nomi = []
    for m in msg if isinstance(msg, list) else [msg]:
        if isinstance(m, dict) and m.get("method") == "tools/call":
            nome = (m.get("params") or {}).get("name") if isinstance(m.get("params"), dict) else None
            nomi.append(str(nome)[:80] if nome else "?")
    return nomi


# Un batch JSON-RPC può portare migliaia di `tools/call`: nell'audit ne vanno i primi, e una riga
# sola dice quanti altri ce n'erano (una riga a chiamata, senza tetto, gonfiava il registro).
_TOOL_PER_RICHIESTA = 20


def _audit_tool(service: str, tools: list[str], t0: float, esito: str, status: int | None) -> None:
    ms = int((time.monotonic() - t0) * 1000)
    for nome in tools[:_TOOL_PER_RICHIESTA]:
        audit({"event": "proxy_tool", "service": service,
               "tool": permessi.nome_di_una_chiamata(service, nome),
               "ms": ms, "esito": esito, "status": status})
    if len(tools) > _TOOL_PER_RICHIESTA:
        audit({"event": "proxy_tool", "service": service,
               "tool": f"(altri {len(tools) - _TOOL_PER_RICHIESTA} nella stessa richiesta)",
               "ms": ms, "esito": esito, "status": status})


# ── un upstream lento non si prende tutto il gateway ────────────────────────────────────────
# Il tetto di connessioni è uno solo per tutto il processo (`GATEWAY_LIMIT_CONCURRENCY`): senza
# una quota per upstream, le chiamate ferme su un servizio lento occupavano tutti i posti, e il
# pannello, OAuth e l'altro servizio rispondevano 503. Ogni upstream può tenerne al più una
# quota; oltre, la richiesta riceve subito 503 con `Retry-After`.
_QUOTA_PER_UPSTREAM = 0.4
_in_corso: dict[str, int] = {}
_CORPO_TIMEOUT_S = 120.0     # entro quanto il client deve aver mandato il corpo


def _prendi_posto(service: str, s: Any) -> bool:
    tetto = max(1, int(int(getattr(s, "gateway_limit_concurrency", 100) or 100) * _QUOTA_PER_UPSTREAM))
    if _in_corso.get(service, 0) >= tetto:
        return False
    _in_corso[service] = _in_corso.get(service, 0) + 1
    return True


def _lascia_posto(service: str) -> None:
    _in_corso[service] = max(0, _in_corso.get(service, 0) - 1)


_RispostaChiusa = RispostaChiusa      # il nome di prima, per chi lo usa già


def _filter_headers(headers: dict[str, str]) -> dict[str, str]:
    # `x-vps1777-*` è il canale gateway↔servizio (il segreto degli endpoint interni viaggia lì):
    # quello che manda il CLIENT non si inoltra mai, lo aggiunge solo il gateway dove serve.
    out = {k: v for k, v in headers.items()
           if k.lower() not in HOP_BY_HOP and not k.lower().startswith("x-vps1777-")}
    return _senza_i_nostri_cookie(out)


# I cookie del gateway (la sessione del pannello, l'attesa della conferma) cominciano tutti così.
COOKIE_NOSTRI = "vps1777_"


def _senza_i_nostri_cookie(headers: dict[str, str]) -> dict[str, str]:
    """I cookie del gateway non passano dal proxy, in nessuno dei due versi (23/12/2026).

    Hanno `path=/`, quindi un browser li manda anche sotto l'indirizzo di un connettore. Con OAuth
    acceso la richiesta si ferma prima (non ha il Bearer), ma la regola non deve dipendere da quello:
    un servizio dietro il gateway non riceve la sessione del pannello, e non può scriverne una. I
    cookie SUOI passano: il proxy serve anche servizi non MCP."""
    out = {}
    for k, v in headers.items():
        if k.lower() == "cookie":
            v = "; ".join(c for c in (x.strip() for x in v.split(";"))
                          if c and not c.lower().startswith(COOKIE_NOSTRI))
            if not v:
                continue
        elif k.lower() == "set-cookie" and COOKIE_NOSTRI in v.lower():
            continue
        out[k] = v
    return out


_STRATI = 5


def _senza_codifiche(sub_path: str) -> str | None:
    """Il percorso con tutte le codifiche tolte, o None se ne ha `_STRATI` una sull'altra, o più: nessun percorso vero
    ne ha."""
    for _ in range(_STRATI):
        prima, sub_path = sub_path, unquote(sub_path)
        if sub_path == prima:
            return sub_path.replace("\\", "/")
    return None


def _segmenti_a_punti(sub_path: str) -> bool:
    """Un segmento `.` o `..`, anche con i punti scritti `%2e` (una o più volte codificati)."""
    # prima le codifiche e poi il taglio: `%2e%2e%2finternal` è `../internal` per chi le toglie tutte insieme
    nudo = _senza_codifiche(sub_path)
    return nudo is None or any(seg in (".", "..") for seg in nudo.split("/"))


def _non_si_attraversa(sub_path: str) -> bool:
    """Un percorso che all'upstream può arrivare come `/internal/…`, comunque sia scritto: `%69nternal` passava, e
    chi sta di là toglie la codifica prima di scegliere la rotta."""
    nudo = _senza_codifiche(sub_path)
    return nudo is None or nudo.startswith("/") or nudo.split("/")[0] == "internal" or _segmenti_a_punti(sub_path)


def _check_bearer(request: Request) -> tuple[bool, str | None, dict | None]:
    """
    Ritorna (ok, error_string, claims).
    Se OAUTH_REQUIRED=False, ritorna sempre (True, None, None).
    I claims escono di qui perché l'audit della chiamata proxata deve poter
    dire CHI (sub) e CON QUALE AGENTE (client_id): prima loggava solo
    event/service/method/status, e da un accesso sospetto si risaliva
    all'utente ma non al client che l'aveva fatto (vaglio corso1777, 03/09).
    """
    s = get_settings()
    if not s.oauth_required:
        return True, None, None
    auth_header = request.headers.get("authorization", "")
    if not auth_header.lower().startswith("bearer "):
        return False, "missing_bearer", None
    token = auth_header.split(None, 1)[1].strip()
    try:
        claims = verify(token, expected_typ="access")
    except JWTError as exc:
        return False, str(exc), None
    # Il proxy non ha un'audience fissa (l'aud dei token è il client_id DCR),
    # ma vps1777 è single-owner: si lega il token al PROPRIETARIO. Un access
    # token il cui `sub` non è un'email ammessa non è per questo gateway.
    # FAIL-CLOSED sulla lista vuota. Prima era `if allowed and <sub> not in allowed`:
    # con `oauth_allowed_emails` vuota la condizione era sempre falsa, il ramo di
    # rifiuto non veniva mai preso e QUALUNQUE access token valido passava. Non è un
    # caso di laboratorio: `ADMIN_EMAIL` arriva dall'installer, che a `engine.py:494`
    # la scrive con `p.get('admin_email','')` senza validazione lato server (il
    # controllo è solo nel JS della pagina di setup).
    #
    # Il precedente è in questo stesso repo, sul gemello: `miniapp_core.is_owner`
    # ritorna False quando l'owner non è configurato — «Se non sappiamo chi è
    # l'owner, nessuno lo è». Qui la premessa è la stessa e sta due righe sopra:
    # vps1777 è single-owner e il token si lega al PROPRIETARIO. Senza proprietario
    # configurato, nessun token è per questo gateway.
    #
    # Il motivo è DISTINTO da `subject_not_allowed` di proposito: i due casi si
    # curano in modo opposto — uno è un accesso da rifiutare, l'altro è un'istanza
    # da configurare, e nell'audit log devono potersi contare separatamente.
    # (Il gemello suggerisce un 503 invece di un 401 per questo caso: qui il
    # chiamante mappa tutto a 401 e cambiarlo tocca il contratto HTTP — passo
    # successivo, deliberatamente fuori da questa patch.)
    allowed = {e.lower() for e in s.oauth_allowed_emails}
    if not allowed:
        return False, "owner_not_configured", None
    if str(claims.get("sub", "")).lower() not in allowed:
        return False, "subject_not_allowed", None
    # Il gettone è del proprietario: ma il CONNETTORE per cui è stato emesso (`aud`) c'è ancora?
    # Una revoca dal pannello deve valere subito, non fra un quarto d'ora (04/12/2026). Vale
    # anche se l'elenco dei client non si è potuto leggere all'avvio: nessun client noto,
    # nessun gettone accettato, finché i connettori non si riautorizzano (fail-closed).
    if not client_registrato(str(claims.get("aud", ""))):
        return False, "client_revoked", None
    return True, None, claims


async def proxy(request: Request) -> Response:
    s = get_settings()
    # Starlette tipizza `path_params` come dict[str, Any]: qui sono sempre stringhe del percorso
    path_params: dict[str, str] = request.path_params  # type: ignore[assignment]
    service = path_params.get("service", "")
    sub_path = path_params.get("path", "")

    negato, upstream, claims = _ammetti(request, s, path_params.get("secret", ""), service, sub_path)
    if negato is not None:
        return negato
    # Il connettore ha un permesso limitato (lettura, o lettura e domande)? Allora raggiunge solo
    # l'endpoint MCP, e il corpo di ogni POST viene giudicato prima di inoltrarlo.
    chi = str(claims.get("aud", "")) if claims else ""
    livello = permesso_del_client(chi) if claims is not None else permessi.SCRITTURA
    limitato = livello != permessi.SCRITTURA
    if limitato and (sub_path.rstrip("/") != permessi.PERCORSO_MCP
                     or request.method not in permessi.METODI_HTTP):
        _audit_negato("proxy_permesso_negato", chi, service, "percorso")
        return JSONResponse({"error": "not_found", "reason": "permesso_limitato"}, status_code=404)

    if not _prendi_posto(service, s):
        audit({"event": "proxy_upstream_busy", "service": service})
        return JSONResponse({"error": "upstream_busy"}, status_code=503,
                            headers={"retry-after": "5"})
    fuori_tempo, body = await _aspetta_il_corpo(request, service)
    if fuori_tempo is not None:
        return fuori_tempo
    # L'attesa del corpo può durare fino a due minuti, e in quel tempo il connettore può essere
    # stato revocato: il permesso si riguarda DOPO l'attesa, prima di mandare qualunque cosa al
    # servizio. Fino alla 0.98.45 lo si guardava solo all'arrivo delle intestazioni: un client
    # poteva aprire un POST, trattenere il corpo, e la richiesta partiva a revoca già fatta
    # (rilievo di un lettore esterno, 04/12/2026). La regola: fra un controllo e ciò che il
    # controllo protegge non resta un'attesa. La tiene una prova che legge questa funzione.
    if claims is not None and not _ancora_ammesso(chi, service, livello):
        _lascia_posto(service)
        audit({"event": "proxy_auth_fail", "service": service, "reason": "client_revoked"})
        return JSONResponse({"error": "unauthorized", "reason": "client_revoked"},
                            status_code=401, headers={"www-authenticate": 'Bearer realm="vps1777"'})
    if limitato and request.method == "POST":
        try:
            rifiuto, body = _giudica(request, body, service, livello, chi)
        except BaseException:
            _lascia_posto(service)      # un errore non previsto nel giudizio non costa un posto
            raise
        if rifiuto is not None:
            _lascia_posto(service)
            return rifiuto
    return await _inoltra(request, service, upstream, sub_path, body, claims,
                          riscritto=limitato and request.method == "POST")


async def _aspetta_il_corpo(request: Request, service: str) -> tuple[Response | None, bytes | None]:
    """Il corpo della richiesta, se ne ha uno. Chi chiama ha già preso il posto dell'upstream:
    qui lo si lascia se l'attesa finisce male. Un client che apre la richiesta e non manda il
    corpo non tiene il posto per sempre."""
    if request.method not in {"POST", "PUT", "PATCH"}:
        return None, None
    try:
        return None, await asyncio.wait_for(request.body(), timeout=_CORPO_TIMEOUT_S)
    except asyncio.TimeoutError:
        _lascia_posto(service)
        return JSONResponse({"error": "request_timeout"}, status_code=408), None
    except BaseException:
        _lascia_posto(service)
        raise


def _ancora_ammesso(chi: str, service: str, livello: str) -> bool:
    """Il connettore c'è ancora, vale ancora per questo servizio e ha ancora lo stesso permesso?
    È la stessa domanda dell'ammissione, rifatta dopo un'attesa; il flusso di risposta la rifà a
    ogni pezzo (`_Flusso.vale`)."""
    return (client_registrato(chi) and servizio_concesso(chi, service)
            and permesso_del_client(chi) == livello)


def _giudica(request: Request, body: bytes | None, service: str, livello: str,
             chi: str) -> tuple[Response | None, bytes | None]:
    """Il corpo di un POST di un connettore limitato: o un rifiuto, o il corpo DA INOLTRARE, che
    è quello letto e riscritto qui e non i byte arrivati. Così l'upstream vede per costruzione
    ciò su cui si è deciso: chiavi doppie, codifiche e scritture esotiche non possono far leggere
    al gateway una cosa e al servizio un'altra.

    Il rifiuto di un messaggio leggibile è una risposta JSON-RPC con HTTP 200 (o 202 se erano
    solo notifiche): il client mostra l'errore dello strumento, e non riparte con
    un'autorizzazione che finirebbe nello stesso punto."""
    if not request.headers.get("content-type", "").lower().startswith("application/json"):
        _audit_negato("proxy_permesso_negato", chi, service, "tipo_del_corpo")
        return JSONResponse({"error": "bad_request", "reason": "content_type"}, status_code=400), None
    try:
        dato = permessi.leggi(body)
    except permessi.NonLeggibile as exc:
        _audit_negato("proxy_permesso_negato", chi, service, "corpo_non_leggibile")
        return JSONResponse({"error": "bad_request", "reason": str(exc)}, status_code=400), None
    ammessi = permessi.strumenti_ammessi(service, livello) or frozenset()
    messaggi = dato if isinstance(dato, list) else [dato]
    perche = {i: motivo for i, m in enumerate(messaggi)
              if (motivo := permessi.negato(m, ammessi)) is not None}
    if not perche:
        return None, permessi.riscrivi(dato)
    _audit_negato("proxy_permesso_negato", chi, service, sorted(set(perche.values()))[0],
                  tool=_strumento_negato(service, messaggi[min(perche)]))
    risposta = permessi.risposta_di_rifiuto(dato, perche)
    if risposta is None:
        return Response(status_code=202), None
    return JSONResponse(risposta, status_code=200), None


# ───── che cosa del percorso si può scrivere nell'audit ─────
#
# Con un segreto sbagliato, o prima di averlo guardato, TUTTO il percorso è testo di chi chiama:
# può contenere il segreto del gateway messo al posto sbagliato (un client che collega un
# connettore chiede `/.well-known/oauth-protected-resource/<segreto>/<servizio>/mcp`, e quella
# richiesta arriva qui col segreto nel percorso), il gettone di un link, un bearer incollato
# per errore. Fino al 13/12/2026 l'audit scriveva `service` e `path` com'erano: il segreto del
# gateway è finito in chiaro nel registro a ogni collegamento. Ora si scrive la FORMA: basta a
# capire che cosa è arrivato, e non porta niente di ciò che chi chiama ha scelto.
_PRIMI_PEZZI_NOTI = frozenset({".well-known"})


def _forma_del_servizio(s: Any, service: str) -> str:
    """Il nome se è un servizio vero o una parola di un elenco chiuso; altrimenti quanto è lungo."""
    if service in s.gateway_upstreams or service in _PRIMI_PEZZI_NOTI:
        return service
    return f"<altro, {len(service)} caratteri>"


def _forma_del_percorso(sub_path: str) -> str:
    return f"<{len([p for p in sub_path.split('/') if p])} pezzi, {len(sub_path)} caratteri>"


# I motivi di rifiuto che `_check_bearer` scrive di suo: un elenco CHIUSO, non una forma.
_MOTIVI_NOSTRI = frozenset({"missing_bearer", "owner_not_configured", "subject_not_allowed",
                            "client_revoked"})
# Dei testi della libreria che verifica i gettoni se ne riconosce uno, frase fissa e senza
# niente del gettone dentro, perché distinguere «scaduto» da «non valido» serve a chi indaga.
_MOTIVI_DELLA_LIBRERIA = {"Signature has expired": "gettone_scaduto"}


def _motivo_del_rifiuto(err: str | None) -> str:
    """Nell'audit va un motivo nostro, o una di due parole. Il testo della libreria che
    verifica i gettoni può riportare un pezzo del gettone prima di averne verificato la firma:
    alla risposta torna (è il gettone di chi chiama), nell'audit no."""
    if err in _MOTIVI_NOSTRI:
        return str(err)
    return _MOTIVI_DELLA_LIBRERIA.get(err or "", "gettone_non_valido")


def _ammetti(request: Request, s: Any, secret: str, service: str,
             sub_path: str) -> tuple[Response | None, str, dict | None]:
    """I controlli prima dell'inoltro, nell'ordine in cui devono stare: percorso interno,
    segreto, servizio, bearer. Torna (rifiuto, upstream, claims): se `rifiuto` c'è, si risponde
    quello."""
    # 0. `internal/` NON si attraversa. Il proxy è un catch-all su {path:path}:
    # senza questo blocco, un client esterno raggiungerebbe gli endpoint privati
    # di un upstream via /<secret>/<service>/internal/... — compreso quello che
    # installa il profilo NotebookLM su nb1777-mcp (H6). Quel canale è solo
    # gateway↔servizio, sulla rete interna. Vale per OGNI upstream, plugin
    # futuri inclusi: chi scrive un plugin ha un prefisso riservato di cui
    # fidarsi. Rifiuto PRIMA di ogni altro check → non rivela nulla.
    # Il confronto da solo non bastava (giro di revisione del 21/11): `x/../internal/…` non
    # comincia per `internal/`, ma httpx toglie i segmenti `.` e `..` quando costruisce l'URL, e
    # all'upstream arrivava `/internal/…`. Quindi: un percorso con un segmento `.` o `..` (anche
    # scritto `%2e`) non passa affatto, nemmeno verso un percorso che interno non è.
    # Idem una barra in testa (`//internal/…`): nessun percorso vero ne ha.
    if _non_si_attraversa(sub_path):
        audit({"event": "proxy_internal_blocked", "service": _forma_del_servizio(s, service),
               "path": _forma_del_percorso(sub_path)})
        return JSONResponse({"error": "not_found"}, status_code=404), "", None

    # 1. Secret check (constant-time)
    expected = s.effective_gateway_secret
    if not expected or not _constant_eq(secret, expected):
        # qui `secret` è il primo pezzo del percorso e NON è il segreto: può essere una parola
        # nota (`.well-known`) e allora dirla aiuta a capire chi sta chiamando
        audit({"event": "proxy_secret_mismatch",
               "service": (secret if secret in _PRIMI_PEZZI_NOTI
                           else _forma_del_servizio(s, service)),
               "path": _forma_del_percorso(f"{service}/{sub_path}" if sub_path else service)})
        return JSONResponse({"error": "not_found"}, status_code=404), "", None

    # 2. Service registry
    upstream = s.gateway_upstreams.get(service)
    if not upstream:
        audit({"event": "proxy_unknown_service", "service": _forma_del_servizio(s, service)})
        return JSONResponse(
            {"error": "unknown_service", "available": sorted(s.gateway_upstreams)},
            status_code=404,
        ), "", None

    # 3. Bearer
    ok, err, claims = _check_bearer(request)
    if not ok:
        audit({"event": "proxy_auth_fail", "service": service,
               "reason": _motivo_del_rifiuto(err)})
        return JSONResponse(
            {"error": "unauthorized", "reason": err},
            status_code=401,
            headers={"www-authenticate": 'Bearer realm="vps1777"'},
        ), "", None

    # 4. Il connettore vale per QUESTO servizio? (tappa 1 del login, 04/12/2026). `service` è lo
    # stesso nome con cui il passo 2 ha appena scelto l'upstream: controllo e inoltro non possono
    # vedere due servizi diversi. Si nega come il resto del proxy: per questo connettore quel
    # servizio non esiste (la regola di tutta la catena, presidiata da test_proxy_internal_404).
    # Non un 401, e niente `www-authenticate`: a quel segnale certi client ripartono con un giro
    # di autorizzazione che finirebbe nello stesso rifiuto. Il motivo sta nel corpo, per chi
    # deve capire perché un connettore non risponde, e nell'audit. Con OAuth spento non ci sono
    # claims e non c'è niente da controllare.
    if claims is not None and not servizio_concesso(str(claims.get("aud", "")), service):
        _audit_negato("proxy_servizio_negato", str(claims.get("aud", "")), service)
        return JSONResponse({"error": "not_found", "reason": "servizio_non_concesso"},
                            status_code=404), "", None
    return None, upstream, claims


def _strumento_negato(service: str, messaggio: dict[str, Any]) -> str:
    """Il nome da scrivere nell'audit per un messaggio rifiutato: vuoto se non era una chiamata a
    uno strumento, il nome se è uno strumento vero del servizio, una parola fissa altrimenti."""
    if messaggio.get("method") != "tools/call":
        return ""
    parametri = messaggio.get("params")
    return permessi.nome_per_l_audit(
        service, parametri.get("name") if isinstance(parametri, dict) else None)


# Un connettore configurato male insiste: una riga d'audit per chiamata riempirebbe il registro.
# Si scrive la prima, poi una ogni dieci minuti per (evento, client, servizio, motivo, strumento),
# con quante chiamate uguali sono state rifiutate nel frattempo.
_NEGATI_OGNI_S = 600.0
_NEGATI_MAX = 200
_negati: dict[tuple[str, ...], list[float]] = {}     # chiave → [ultima riga, taciute]


def _audit_negato(evento: str, client_id: str, service: str, reason: str = "",
                  tool: str = "") -> None:
    ora = time.monotonic()
    chiave = (evento, client_id, service, reason, tool)
    visto = _negati.get(chiave)
    if visto is not None and ora - visto[0] < _NEGATI_OGNI_S:
        visto[1] += 1
        return
    if visto is None and len(_negati) >= _NEGATI_MAX:
        # il client è già uno registrato, ma il nome dello strumento lo sceglie lui: il tetto
        # tiene comunque la memoria ferma
        _negati.clear()
    audit({"event": evento, "service": service, "client_id": client_id,
           "ripetuti": int(visto[1]) if visto else 0, "reason": reason, "tool": tool})
    _negati[chiave] = [ora, 0]


async def _inoltra(request: Request, service: str, upstream: str, sub_path: str,
                   body: bytes | None, claims: dict | None, riscritto: bool = False) -> Response:
    """Manda la richiesta all'upstream e ne restituisce la risposta in streaming. Chi chiama ha
    già preso il posto per `service`: qui lo si lascia in OGNI uscita."""
    target = f"http://{upstream}/{sub_path}".rstrip("/")
    if request.url.query:
        target = f"{target}?{request.url.query}"

    headers = _filter_headers(dict(request.headers))
    # Forza Host = upstream cosicché il backend non confonda l'hostname pubblico
    headers["host"] = upstream
    # Il bearer si ferma QUI: è già stato verificato, nessun backend lo legge, e un
    # token che viaggia dove non serve è solo superficie d'attacco in più (token
    # passthrough — vaglio corso1777, 03/09). Se un giorno un backend dovesse
    # autenticare in proprio, gli si emette un token SUO (audience del servizio),
    # non si inoltra quello del client.
    headers.pop("authorization", None)
    if riscritto:
        # Il corpo è quello riscritto dal gateway, in ASCII: la lunghezza la ricalcola httpx, e il
        # tipo lo dice il gateway. Con l'intestazione del client (`charset=utf-16`, o una
        # codifica del contenuto) il servizio leggerebbe quei byte in un altro modo.
        for nome in [k for k in headers if k.lower() in ("content-length", "content-type",
                                                         "content-encoding")]:
            del headers[nome]
        headers["content-type"] = "application/json"

    method = request.method
    tools = tool_chiamati(body)
    t0 = time.monotonic()
    client = httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=5.0), follow_redirects=False)

    try:
        # IMPORTANTE: send(stream=True) NON legge il body → poi lo streammiamo
        # con aiter_raw(). client.request() invece bufferizza tutto: un successivo
        # aiter_raw() solleverebbe httpx.StreamConsumed (rompendo OGNI proxy MCP).
        # in byte: un testo httpx lo codifica in ASCII, e una lettera accentata sollevava qui (500)
        req = client.build_request(method, target, content=body, headers=[
            (k.encode("latin-1"), v.encode("latin-1")) for k, v in headers.items()])
        upstream_resp = await client.send(req, stream=True)
    except httpx.InvalidURL as exc:
        # un percorso che non è un URL (`a%00b`): colpa della richiesta, non dell'upstream
        await client.aclose()
        _lascia_posto(service)
        _audit_tool(service, tools, t0, "400", 400)
        return JSONResponse({"error": "bad_request", "reason": str(exc)}, status_code=400)
    except httpx.RequestError as exc:
        log.warning("proxy upstream error: %s", exc)
        await client.aclose()
        _lascia_posto(service)
        _audit_tool(service, tools, t0, "502", 502)
        return JSONResponse(
            {"error": "bad_gateway", "reason": str(exc)},
            status_code=502,
        )
    except BaseException:
        await client.aclose()
        _lascia_posto(service)
        raise

    audit({
        "event": "proxy_request",
        "service": service,
        "method": method,
        "status": upstream_resp.status_code,
        # CHI e CON QUALE AGENTE: sub è l'utente, client_id l'agente registrato
        # via DCR (nei nostri access token viaggia come `aud`). Con OAuth spento
        # restano None e la riga lo dice. NB: sub è un identificativo di persona
        # — la riga d'audit cambia classe di dato (vedi SECURITY.md §Audit).
        "sub": claims.get("sub") if claims else None,
        "client_id": claims.get("aud") if claims else None,
    })

    # Una risposta in streaming può restare aperta a lungo: il permesso si riguarda a ogni pezzo
    # che passa, non solo all'ingresso. Con OAuth spento non c'è niente da riguardare.
    chi = str(claims.get("aud", "")) if claims else ""
    livello = permesso_del_client(chi) if claims is not None else ""
    upstream_resp.headers.encoding = "latin-1"      # come le scrive Starlette: i byte tornano com'erano
    flusso = _Flusso(service, tools, t0, client, upstream_resp,
                     vale=(lambda: _ancora_ammesso(chi, service, livello))
                     if claims is not None else None)
    return _RispostaChiusa(
        flusso.corpo(),
        status_code=upstream_resp.status_code,
        headers=_filter_headers(dict(upstream_resp.headers)),
        media_type=upstream_resp.headers.get("content-type"),
        chiusura=flusso.chiudi,
    )


class _Flusso:
    """Il corpo di una risposta dell'upstream mentre passa, e la sua chiusura. `esito` parte da
    «interrotto»: se il generatore non parte nemmeno è perché il client ha chiuso prima.
    `chiudi` gira una volta sola, chiamata dal generatore o dalla risposta: scrive l'esito dei
    tool, chiude upstream e client, lascia il posto dell'upstream.

    `vale` dice se il connettore può ancora ricevere (04/12/2026): fino alla 0.98.44 il permesso
    si guardava solo all'ingresso della richiesta, e una risposta già aperta continuava a passare
    dopo la revoca del connettore. Ora si riguarda a ogni pezzo: se il connettore è stato
    revocato, il flusso si ferma lì, con esito `revocato`. NON si guarda la scadenza del gettone:
    una chiamata partita con un gettone buono finisce, anche se dura più del gettone.

    Che cosa NON fa. Si ferma ciò che TORNA al client, non ciò che l'upstream sta facendo: una
    chiamata a uno strumento già partita (una scrittura, un caricamento) va avanti di là, anche
    se la risposta viene tagliata. `vale` riguarda il connettore e il suo servizio, di proposito
    non le altre condizioni dell'ingresso (il proprietario ancora fra le email ammesse: cambia
    solo con la configurazione e un riavvio, che chiude ogni flusso). E un flusso che resta
    aperto non ha una durata massima: finché il connettore non viene revocato, continua."""

    def __init__(self, service: str, tools: list[str], t0: float,
                 client: httpx.AsyncClient, risposta: httpx.Response,
                 vale: Callable[[], bool] | None = None) -> None:
        self.service, self.tools, self.t0 = service, tools, t0
        self.client, self.risposta = client, risposta
        self.vale = vale
        self.esito = "interrotto"
        self._chiuso = False

    async def chiudi(self) -> None:
        if self._chiuso:
            return
        self._chiuso = True
        try:
            _audit_tool(self.service, self.tools, self.t0, self.esito, self.risposta.status_code)
            await self.risposta.aclose()
            await self.client.aclose()
        finally:
            _lascia_posto(self.service)

    async def corpo(self) -> Any:
        """Passa il corpo byte per byte, guardando se un tool ha risposto con un errore."""
        esito, coda = "ok", b""
        try:
            async for chunk in self.risposta.aiter_raw():
                if self.vale is not None and not self.vale():
                    esito = "revocato"
                    break
                if self.tools and esito == "ok":
                    # il marcatore può cadere a cavallo di due pezzi: si tiene la coda
                    finestra = coda + chunk.replace(b'": ', b'":')
                    if _ERRORE_TOOL in finestra:
                        esito = "errore_tool"
                    coda = finestra[-len(_ERRORE_TOOL):]
                yield chunk
            self.esito = esito
        except httpx.TimeoutException:
            self.esito = "timeout"
            raise
        except (asyncio.CancelledError, GeneratorExit):
            self.esito = "interrotto"        # il client ha chiuso prima della fine
            raise
        except Exception:
            self.esito = "errore_stream"
            raise
        finally:
            await self.chiudi()


async def scoperta_del_servizio(request: Request) -> Response:
    """Il documento di scoperta di UN connettore (RFC 9728): chi collega un connettore
    all'indirizzo `<radice>/<segreto>/<servizio>/mcp` lo chiede a
    `/.well-known/oauth-protected-resource/<segreto>/<servizio>/mcp`, prima di quello della radice.

    Fino al 13/12/2026 questa richiesta cadeva nel catch-all e riceveva un 404: il client
    ripiegava sul documento della radice, mandava `resource` uguale alla radice, e la pagina di
    consenso, non sapendo per quale servizio, offriva i permessi di tutti.

    Risponde solo a chi l'indirizzo lo ha già: segreto giusto E servizio vero, guardati sempre
    tutti e due (un'uscita anticipata sul servizio direbbe che il segreto non è stato letto).
    In ogni altro caso la risposta la dà `_ammetti` con gli argomenti che il catch-all avrebbe
    ricevuto: è il rifiuto di prima, lo stesso corpo e la stessa riga di audit, non una copia.
    Come indizio sul segreto non aggiunge niente al proxy, che al segreto giusto risponde già
    in un altro modo (401 invece di 404). Il corpo ripete l'indirizzo che chi chiama ha appena
    scritto: per questo non si conserva (`no-store`). Il 401 del proxy resta senza
    `resource_metadata`: chi non ha il segreto non riceve indicazioni su dove cercarlo."""
    s = get_settings()
    path_params: dict[str, str] = request.path_params  # type: ignore[assignment]
    secret, service = path_params.get("secret", ""), path_params.get("service", "")
    base = (s.gateway_public_base or "").rstrip("/")
    expected = s.effective_gateway_secret or ""
    giusto = _constant_eq(secret, expected) and bool(expected)
    vero = service in s.gateway_upstreams
    if not (giusto and vero and base):
        negato, _, _ = _ammetti(request, s, ".well-known", "oauth-protected-resource",
                                f"{secret}/{service}/{permessi.PERCORSO_MCP}")
        return negato or JSONResponse({"error": "not_found"}, status_code=404)
    # Chi arriva qui ha il segreto e non ha (ancora) un gettone: è l'unica traccia di quel
    # passaggio, e dice quando un client ha fatto la scoperta per percorso. Chi non ha il segreto
    # non la scrive; chi ce l'ha senza gettone sì, e per questo l'evento ha il tetto al minuto
    # degli anonimi (`audit._ANONIMI`). Va il solo nome del servizio, che è uno dell'elenco.
    audit({"event": "proxy_scoperta_servizio", "service": service})
    return JSONResponse({"resource": f"{base}/{secret}/{service}/{permessi.PERCORSO_MCP}",
                         "authorization_servers": [base]},
                        headers={"cache-control": "no-store"})


def _constant_eq(a: str, b: str) -> bool:
    """Confronta due stringhe in tempo costante, con la primitiva della libreria standard: la
    versione fatta in casa usciva subito se le lunghezze erano diverse, e così la lunghezza del
    segreto si poteva misurare.

    Si confrontano le impronte sha256, non le stringhe: la documentazione di `compare_digest`
    ammette che su due valori di lunghezza diversa il tempo possa rivelare la lunghezza (non il
    contenuto). Due impronte sono lunghe sempre 32 byte, quindi la lunghezza del segreto non
    entra più nel confronto. Uguali le impronte ⇔ uguali le stringhe (una collisione di sha256
    non è un caso da considerare). Sui byte perché `compare_digest` non accetta str non ASCII."""
    import hashlib
    import hmac
    return hmac.compare_digest(hashlib.sha256(a.encode("utf-8", "surrogatepass")).digest(),
                               hashlib.sha256(b.encode("utf-8", "surrogatepass")).digest())
