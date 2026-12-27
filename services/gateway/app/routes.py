"""Registry routes Starlette."""
from __future__ import annotations

import asyncio

import httpx
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

import re
from pathlib import Path

from . import (accesso, admin, archive_indexer, carica, miniapp, notifiche, oauth, onboarding, permessi,
               proxy, scarica)
from .audit import audit
from .asgi_security import ip_is_internal
from .settings import UPSTREAMS_SCARTATI, get_settings


async def health(request: Request) -> JSONResponse:
    s = get_settings()
    # `bool("0")` è True: `?deep=0` e `?deep=false` accendevano la sonda (prova B, 23/11/2026)
    want_deep = request.query_params.get("deep", "").strip().lower() in ("1", "true", "yes", "on")

    # ?deep proba i backend MCP via TCP: è un vettore d'abuso (port-scan /
    # amplificazione) se aperto a chiunque → riservato ai chiamanti interni
    # (H33). L'updater lo chiama via `compose exec` dentro il gateway → loopback;
    # un esterno viene risolto al suo IP pubblico via XFF → 403.
    client_host = request.client.host if request.client else None
    if want_deep and not ip_is_internal(client_host):
        return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)

    # Body pubblico MINIMO (H33): solo `{"ok": true}`. Niente `oauth_required`
    # (postura auth), niente banner `service`, e niente `upstreams` — i NOMI dei
    # servizi interni non li deve elencare un endpoint non autenticato. La Mini
    # App li prende ora da /app/api/overview (dietro Bearer). L'healthcheck Docker
    # e l'installer si accontentano di `{"ok": ...}`.
    body: dict = {"ok": True}
    if want_deep:
        checks: dict[str, bool] = {}
        for name, hostport in s.gateway_upstreams.items():
            host, _, port = hostport.rpartition(":")
            try:
                _, writer = await asyncio.wait_for(
                    asyncio.open_connection(host, int(port)), timeout=3,
                )
                writer.close()
                await asyncio.wait_for(writer.wait_closed(), timeout=3)
                checks[name] = True
            except (OSError, asyncio.TimeoutError, ValueError):
                checks[name] = False
        body["deep"] = checks
        # 🔴 `all({})` è True: senza questa guardia un dict VUOTO dava 200 «sano»
        # avendo sondato ZERO backend — il ciclo su zero elementi.
        # ⚠️ E chi consuma questo endpoint è il FAIL-CLOSED dell'update:
        # `deep_health_ok` (tools/vps1777.py:517) esce 0 solo su status 200. Un 200
        # a vuoto dichiarava sana una release in cui il proxy MCP non instrada più
        # nulla, e il ramo `if not healthy: rollback` non scattava per un guasto
        # che gli stava esattamente sotto il naso.
        # 📌 Zero upstream non è una configurazione possibile: il default di
        # `compose.yaml:79` ne porta due. Un dict vuoto significa GATEWAY_UPSTREAMS
        # scritto male — tipicamente i prefissi `nome=` dimenticati — e fino a oggi
        # il parser scartava le voci in SILENZIO. Ora le riporta.
        if not checks:
            body["ok"] = False
            scartate = list(getattr(s, "upstreams_scartati", None) or UPSTREAMS_SCARTATI)
            body["errore"] = (
                "nessun upstream da sondare: GATEWAY_UPSTREAMS è vuoto o tutte le "
                "sue voci sono malformate. Forma attesa: nome=host:porta, separate "
                "da virgola."
            )
            if scartate:
                body["scartate"] = scartate
            return JSONResponse(body, status_code=503)
        if not all(checks.values()):
            body["ok"] = False
            return JSONResponse(body, status_code=503)
    return JSONResponse(body)



# ═══════════════════════════════════════════════════════════════════════════
# D9 — set_description inoltrata al gateway (strada C, decisione di Neo 20/07)
# ═══════════════════════════════════════════════════════════════════════════
# IL PROBLEMA: `archive-mcp` monta il volume degli archivi in SOLA LETTURA per
# scelta deliberata (compose.yaml:142), ma il suo tool `set_description` apre il
# DB in scrittura. Due dichiarazioni entrambe vere che insieme mentono: il tool
# promette una scrittura che il suo container non può fare. Verificato
# strutturale, non regressione (test idempotente rieseguito dopo il deploy 0.39.4:
# fallisce ancora).
#
# PERCHÉ QUESTA STRADA e non "monto rw" o "tolgo il tool": la docstring di
# `set_meta` nel gateway dice già, testuale, «la usano l'upload (admin) E IL TOOL
# MCP set_description». **L'inoltro non è un design nuovo: è l'architettura che
# il gateway credeva di avere e che nessuno aveva mai scritto.**
#
# D17 DENTRO (Neo: «dentro la D9, non separata») — il rischio vero è LATO USCITA,
# non lato ingresso: questa description finisce dentro il contesto di un LLM che
# interroga l'archivio, con l'autorevolezza di un metadato di sistema. Un testo
# in forma di istruzione lì dentro è un tentativo di dirottare chi legge, e nessuno
# sospetta del campo "descrizione". Perciò qui sotto: cap di lunghezza, rifiuto dei
# caratteri di controllo, e AUDIT di ogni scrittura (un canale di scrittura senza
# log è un canale di cui non sai se è stato usato).
_MAX_DESCRIZIONE = 4096

# #278 — vocabolario CHIUSO del campo `ruolo`. È il gemello di `RUOLI` in
# `services/archive-mcp/app/db.py`, e i due DEVONO concordare: i servizi hanno
# contesti di build separati (nessun import possibile fra loro), quindi la
# coerenza non può venire dal linguaggio e viene da un test che legge entrambi i
# file (`test_internal_archive_description.py`). Duplicare senza quel test
# sarebbe la copia che diverge in silenzio.
_RUOLI_AMMESSI: tuple[str, ...] = ("primario", "fotografia", "riscontro", "riservato")


def _guardia_interna(request: Request, evento: str, *, header: str = "x-vps1777-archive-desc",
                     atteso: str | None = None) -> JSONResponse | None:
    """Il portone di `/internal/archive/*`: `None` se si può passare, un 404 se no.

    Difesa in profondità, in quest'ordine — ogni gradino risponde **404**, non 403:
    un 403 confermerebbe l'esistenza della rotta a chi la sta cercando.
      1. l'IP del chiamante dev'essere interno (loopback o rete privata). Serve
         perché Caddy fa `reverse_proxy gateway:8080` CATCH-ALL: queste rotte sono
         raggiungibili dall'esterno per costruzione, e il blocco `internal/` di
         proxy.py copre i path *proxati verso gli upstream*, non le rotte native
         del gateway. Un chiamante che passa dall'ingress viene risolto al suo IP
         pubblico → cade qui, **prima ancora del segreto**.
      2. segreto condiviso DEDICATO, confronto constant-time, fail-closed.

    ⚠️ ESTRATTA il 07/09/2026, quando la #278 ha aggiunto la SECONDA rotta interna
      dell'archivio. Copiare questi due gradini sarebbe stato più breve e più
      pericoloso: due copie di un controllo di sicurezza divergono, e a divergere
      è quella che nessuno rilegge. Qui c'è una sola implementazione, e il test
      pretende che OGNI rotta `internal_archive_*` la chiami come prima istruzione
      — non che la riscriva bene.
    """
    if not ip_is_internal(request.client.host if request.client else None):
        audit({"event": evento, "reason": "not_internal"})
        return JSONResponse({"error": "not_found"}, status_code=404)

    # segreto DEDICATO, non quello del canale nlm: privilegio minimo fra servizi.
    # (/internal/notifications passa il suo: è il bot che legge, col segreto che già ha.)
    if atteso is None:
        atteso = get_settings().effective_archive_desc_secret
    got = request.headers.get(header, "")
    # `proxy._constant_eq` e non `hmac.compare_digest(got, atteso)`: sulle str un carattere non
    # ASCII nell'header sollevava TypeError (un 500 invece del 404), e sulle lunghezze diverse il
    # tempo poteva dire quanto è lungo il segreto. Lì si confrontano le impronte sha256.
    if not atteso or not proxy._constant_eq(got, atteso):
        audit({"event": evento, "reason": "secret"})
        return JSONResponse({"error": "not_found"}, status_code=404)
    return None


async def internal_notifications(request: Request) -> JSONResponse:
    """Gli avvisi del gateway per il proprietario (oggi: un connettore OAuth appena
    autorizzato), prelevati dal bot ogni minuto. Lo stesso contratto e lo stesso segreto
    di `/internal/notifications` di nb1777-mcp, che il bot legge già."""
    negato = _guardia_interna(request, "notifiche_denied", header="x-vps1777-internal",
                              atteso=get_settings().effective_gateway_secret)
    if negato is not None:
        return negato
    return JSONResponse({"items": notifiche.preleva()})


# H117 — il bot sta su `interna-bot`, col solo gateway: le tre chiamate che faceva a nb1777-mcp (lo stato
# del profilo, la coda degli avvisi, l'ack del bottone «✓ Fatto») passano da qui. Fino alla 0.98.53 il bot
# chiamava nb1777-mcp sulla rete `backend`; la #782 l'ha tolto da lì senza questo inoltro, e le tre chiamate
# fallivano («Name or service not known»). Ogni rotta ha la sua destinazione FISSA, scritta qui: chi chiama
# non sceglie un percorso, quindi le altre rotte `/internal/*` di nb1777 (il profilo Google, gli artefatti, i
# caricamenti) da questa strada non si raggiungono. Stessa guardia e stesso segreto di `/internal/notifications`.
_NB1777_TETTO_CORPO = 4096
_NB1777_TIMEOUT = httpx.Timeout(15.0, connect=5.0)


async def _inoltra_a_nb1777(request: Request, destinazione: str) -> Response:
    """Inoltra a nb1777-mcp, col segreto interno, una richiesta che ha GIÀ passato la guardia."""
    corpo = b""
    if request.method == "POST":
        async for pezzo in request.stream():
            corpo += pezzo
            if len(corpo) > _NB1777_TETTO_CORPO:
                return JSONResponse({"error": "too_large"}, status_code=413)
    s = get_settings()
    try:
        async with httpx.AsyncClient(timeout=_NB1777_TIMEOUT) as client:
            r = await client.request(
                request.method, f"{s.nlm_internal_base.rstrip('/')}{destinazione}",
                headers={"x-vps1777-internal": s.effective_gateway_secret,
                         "content-type": "application/json"},
                content=corpo or None)
    except httpx.RequestError:
        return JSONResponse({"error": "nb1777_unreachable"}, status_code=502)
    return Response(r.content, status_code=r.status_code, media_type="application/json")


async def internal_nb1777_nlm_status(request: Request) -> Response:
    negato = _guardia_interna(request, "nb1777_inoltro_denied", header="x-vps1777-internal",
                              atteso=get_settings().effective_gateway_secret)
    if negato is not None:
        return negato
    return await _inoltra_a_nb1777(request, "/internal/nlm/status")


async def internal_nb1777_notifications(request: Request) -> Response:
    negato = _guardia_interna(request, "nb1777_inoltro_denied", header="x-vps1777-internal",
                              atteso=get_settings().effective_gateway_secret)
    if negato is not None:
        return negato
    return await _inoltra_a_nb1777(request, "/internal/notifications")


async def internal_nb1777_canonico_ack(request: Request) -> Response:
    negato = _guardia_interna(request, "nb1777_inoltro_denied", header="x-vps1777-internal",
                              atteso=get_settings().effective_gateway_secret)
    if negato is not None:
        return negato
    return await _inoltra_a_nb1777(request, "/internal/canonico/ack")


def _path_del_db(db: str) -> tuple[Path | None, JSONResponse | None]:
    """Il file del DB `db`, o l'errore da restituire.

    Il `db` dev'essere in whitelist di caratteri e deve ESISTERE; il PATH lo
    costruisce il gateway a partire dalla propria directory, mai il chiamante —
    niente path traversal possibile per costruzione.
    """
    # `<nome>.vec` è l'indice accanto all'archivio, non un archivio: di là non si scrive
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,120}", db) or db.endswith(".vec"):
        return None, JSONResponse({"error": "bad_db"}, status_code=400)
    db_path = Path(get_settings().archive_db_dir) / f"{db}.db"
    if not db_path.is_file():
        return None, JSONResponse({"error": "unknown_db"}, status_code=404)
    return db_path, None


async def internal_archive_description(request: Request) -> JSONResponse:
    """Scrive la `description` di un archivio per conto di archive-mcp."""
    negato = _guardia_interna(request, "archive_desc_denied")
    if negato is not None:
        return negato

    try:
        body = await request.json()
    except (ValueError, RecursionError):      # JSON non valido, non UTF-8, o annidato fino a cadere
        return JSONResponse({"error": "bad_json"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"error": "bad_json"}, status_code=400)
    db = str(body.get("db", ""))
    desc = str(body.get("description", ""))

    db_path, errore = _path_del_db(db)
    if errore is not None:
        return errore

    # D17 — la description è DATO NON FIDATO: finirà nel contesto di un LLM.
    if len(desc) > _MAX_DESCRIZIONE:
        return JSONResponse({"error": "too_long", "max": _MAX_DESCRIZIONE}, status_code=413)
    if any(ord(c) < 32 and c not in "\n\t" for c in desc):
        # i caratteri di controllo non servono a una descrizione e sono il modo
        # classico di nascondere testo a chi rilegge (e di spezzare un rendering).
        return JSONResponse({"error": "control_chars"}, status_code=400)

    archive_indexer.set_meta(db_path, "description", desc)
    audit({"event": "archive_desc_set", "db": db, "len": len(desc)})
    return JSONResponse({"ok": True, "db": db, "len": len(desc)})


async def internal_archive_ruolo(request: Request) -> JSONResponse:
    """Scrive il `ruolo` di un archivio per conto di archive-mcp (#278).

    Stessa strada e stesso portone della `description`, con UNA differenza che
    conta: qui il valore è a **vocabolario chiuso**. La D17 nasceva dal fatto che
    la description è testo libero che arriva nel contesto di un LLM con
    l'autorevolezza di un metadato di sistema; un campo che accetta quattro
    parole non ha quel problema — non perché ci fidiamo del chiamante, ma perché
    non c'è un posto dove infilare un'istruzione. Il cap di lunghezza e il filtro
    dei caratteri di controllo qui non servono, e non ci sono: metterli
    suggerirebbe che il campo sia libero.

    Il valore VUOTO è ammesso e vuol dire «ritira la dichiarazione»: il DB torna
    `non dichiarato`, che non è la stessa cosa di «primario» né di «cancellato».
    """
    negato = _guardia_interna(request, "archive_ruolo_denied")
    if negato is not None:
        return negato

    try:
        body = await request.json()
    except (ValueError, RecursionError):      # JSON non valido, non UTF-8, o annidato fino a cadere
        return JSONResponse({"error": "bad_json"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"error": "bad_json"}, status_code=400)
    db = str(body.get("db", ""))
    ruolo = str(body.get("ruolo", "")).strip().lower()

    db_path, errore = _path_del_db(db)
    if errore is not None:
        return errore

    if ruolo and ruolo not in _RUOLI_AMMESSI:
        # PARLANTE: chi sbaglia il valore riceve l'elenco, non un «400». Un
        # vocabolario chiuso che non dice quali sono le parole è un indovinello.
        return JSONResponse({"error": "bad_ruolo", "ammessi": list(_RUOLI_AMMESSI)},
                            status_code=400)

    archive_indexer.set_meta(db_path, "ruolo", ruolo)
    audit({"event": "archive_ruolo_set", "db": db, "ruolo": ruolo or "(ritirato)"})
    return JSONResponse({"ok": True, "db": db, "ruolo": ruolo})


routes = [
    Route("/health", health, methods=["GET"]),
    # D9 — inoltro della set_description da archive-mcp (rete interna + segreto)
    Route("/internal/archive/description", internal_archive_description, methods=["POST"]),
    # #278 — stessa strada per il campo `ruolo` (vocabolario chiuso)
    Route("/internal/archive/ruolo", internal_archive_ruolo, methods=["POST"]),
    Route("/internal/notifications", internal_notifications, methods=["GET"]),
    Route("/internal/conferme", accesso.internal_conferme, methods=["GET"]),
    # H117 — le tre chiamate del bot a nb1777-mcp, ognuna con la sua destinazione fissa
    Route("/internal/nb1777/nlm/status", internal_nb1777_nlm_status, methods=["GET"]),
    Route("/internal/nb1777/notifications", internal_nb1777_notifications, methods=["GET"]),
    Route("/internal/nb1777/canonico/ack", internal_nb1777_canonico_ack, methods=["POST"]),

    # OAuth discovery
    Route("/.well-known/oauth-protected-resource", oauth.well_known_protected, methods=["GET"]),
    # Il documento di UN connettore, sotto il suo percorso (RFC 9728). Solo questa forma: tutto
    # il resto sotto `/.well-known/…` continua a cadere nel catch-all del proxy, come prima.
    Route("/.well-known/oauth-protected-resource/{secret}/{service}/" + permessi.PERCORSO_MCP,
          proxy.scoperta_del_servizio, methods=["GET"]),
    Route("/.well-known/oauth-authorization-server", oauth.well_known_authserver, methods=["GET"]),

    # OAuth core
    Route("/register", oauth.register, methods=["POST"]),
    # GET mostra la consent page (H8); POST è l'approvazione/rifiuto dell'admin.
    Route("/authorize", oauth.authorize, methods=["GET", "POST"]),
    Route("/token", oauth.token, methods=["POST"]),

    # Admin
    Route("/admin", admin.admin_root, methods=["GET"]),
    Route("/admin/", admin.admin_root, methods=["GET"]),
    Route("/admin/login", admin.login, methods=["GET", "POST"]),
    # H28: la conferma su Telegram, fra la password e la sessione
    Route("/admin/login/stato", accesso.stato, methods=["GET"]),
    Route("/admin/login/entra", accesso.entra, methods=["POST"]),
    Route("/admin/accesso", accesso.view, methods=["GET", "POST"]),
    Route("/admin/logout", admin.logout, methods=["POST"]),
    Route("/admin/setup", onboarding.setup_view, methods=["GET", "POST"]),
    Route("/admin/nlm", admin.nlm_view, methods=["GET", "POST"]),
    # Il file lo possiede nb1777-mcp (H6): qui si INOLTRA, non si monta nulla.
    Route("/admin/nlm/artifact/{name}", admin.nlm_artifact, methods=["GET"]),
    Route("/admin/archive", admin.archive_view, methods=["GET", "POST"]),
    Route("/admin/archive/delete", admin.archive_delete, methods=["POST"]),
    Route("/admin/archive/indice", admin.archive_indice, methods=["POST"]),
    Route("/admin/update", admin.update_view, methods=["GET", "POST"]),
    Route("/admin/update/check", admin.update_check, methods=["POST"]),
    Route("/admin/update/state", admin.update_state, methods=["GET"]),
    Route("/admin/audit", admin.audit_view, methods=["GET"]),
    Route("/admin/salute", admin.salute_view, methods=["GET"]),
    Route("/admin/secrets", admin.secrets_view, methods=["GET"]),
    Route("/admin/connettori", admin.connettori_view, methods=["GET"]),
    Route("/admin/connettori/revoca", admin.connettori_revoca, methods=["POST"]),
    Route("/admin/temi", admin.temi_view, methods=["GET", "POST"]),

    # P15: link firmati di nb1777 per gli artefatti. Il gettone è l'autorizzazione e lo
    # verifica nb1777-mcp; deve stare PRIMA del catch-all del proxy.
    Route("/scarica/{name}", scarica.scarica, methods=["GET"]),
    # P15: link di caricamento monouso (GET = la pagina, PUT/POST = il file grezzo)
    Route("/carica/{t}", carica.carica, methods=["GET", "PUT", "POST"]),
    # col nome del file nel percorso: è la forma che `curl -T <file> '<url>/'` produce da sé
    Route("/carica/{t}/{nome:path}", carica.carica, methods=["PUT", "POST"]),

    # Mini App (pagina + API dietro Bearer typ=miniapp)
    Route("/app", miniapp.app_index, methods=["GET"]),
    Route("/app/", miniapp.app_index, methods=["GET"]),
    Route("/app/auth", miniapp.miniapp_auth, methods=["POST"]),
    Route("/app/api/overview", miniapp.api_overview, methods=["GET"]),
    Route("/app/api/plugins", miniapp.api_plugins, methods=["GET"]),
    Route("/app/api/notebooks", miniapp.api_notebooks, methods=["GET"]),
    Route("/app/api/ask", miniapp.api_ask, methods=["POST"]),
    Route("/app/api/archive/dbs", miniapp.api_archive_dbs, methods=["GET"]),
    Route("/app/api/archive/db/delete", miniapp.api_archive_db_delete, methods=["POST"]),
    Route("/app/api/archive/search", miniapp.api_archive_search, methods=["POST"]),
    Route("/app/api/archive/context", miniapp.api_archive_context, methods=["POST"]),
    Route("/app/api/secrets", miniapp.api_secrets, methods=["GET"]),
    Route("/app/api/secrets/posticipa", miniapp.api_secrets_posticipa, methods=["POST"]),
    Route("/app/api/audit", miniapp.api_audit, methods=["GET"]),
    Route("/app/api/conferme", accesso.api_conferme, methods=["GET"]),
    Route("/app/api/conferme/rispondi", accesso.api_rispondi, methods=["POST"]),
    Route("/app/api/update/state", miniapp.api_update_state, methods=["GET"]),
    Route("/app/api/update", miniapp.api_update_trigger, methods=["POST"]),

    # Reverse proxy MCP — catch-all, ULTIMA
    Route("/{secret}/{service}", proxy.proxy,
          methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"]),
    Route("/{secret}/{service}/{path:path}", proxy.proxy,
          methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"]),
]
