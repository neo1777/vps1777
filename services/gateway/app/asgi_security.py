"""Helper di sicurezza a livello ASGI — puro stdlib, zero dipendenze.

Contiene il middleware degli header di sicurezza e due classificatori puri
(path che fanno davvero CORS, IP interni) usati da __main__ (scoping CORS) e da
routes (gate di /health?deep). Isolato qui (fuori da __main__, che importa
starlette/uvicorn) così è importabile e testabile in modo stdlib-only, come
archive_indexer: la CI gira i test del gateway con `uvx pytest` senza installare
le deps pesanti — starlette NON è disponibile lì.
(NB: `security.py` è un altro modulo — il wrapper bcrypt — e importa bcrypt.)
"""
from __future__ import annotations

import ipaddress
import logging

log = logging.getLogger("gateway.tetto")

# CSP di default: rete di sicurezza globale per QUALSIASI risposta che non porti
# già la sua (H34). Le pagine admin (_layout) e Mini App (miniapp) impostano una
# CSP con nonce più permissiva: quella VINCE, perché il middleware aggiunge la
# default solo se l'header manca (add() rispetta present). Per JSON/redirect/SSE
# (health, OAuth, proxy MCP) `default-src 'none'` non rompe nulla — non caricano
# risorse — ma blinda ogni endpoint HTML futuro che si scordasse la sua CSP.
DEFAULT_CSP = "default-src 'none'; base-uri 'none'; frame-ancestors 'none'"

# Path che partecipano davvero a CORS cross-origin (H31): discovery + core OAuth
# (claude.ai chiama /register, /authorize, /token, /.well-known/oauth-*) e la
# Mini App (/app). Tutto il resto — /admin (same-origin + CSRF), il proxy MCP
# (parla via Bearer, non da browser) — NON deve vedere gli header CORS.
_CORS_EXACT = frozenset({"/register", "/authorize", "/token", "/app", "/app/"})


def is_cors_scoped_path(path: str) -> bool:
    """True se il path è uno di quelli che fanno CORS cross-origin legittimo."""
    return (
        path in _CORS_EXACT
        or path.startswith("/.well-known/oauth-")
        or path.startswith("/app/")
    )


def ip_is_internal(host: str | None) -> bool:
    """True se l'IP è loopback o in una rete privata (RFC1918/RFC4193/link-local).

    Usato per riservare /health?deep ai chiamanti interni: l'updater lo chiama
    via `compose exec` dentro il container gateway → 127.0.0.1 (loopback); un
    servizio della rete Docker backend arriva da un IP privato. Un chiamante
    esterno che passa dall'ingress viene risolto da uvicorn al suo IP PUBBLICO
    via X-Forwarded-For (forwarded_allow_ips include le reti private) → cade a
    False. `host` None/non-IP → False (fail-closed)."""
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private


# ───── Tetto sul BODY: contare i byte veri, non credere a chi li dichiara ─────
#
# PERCHÉ ESISTE (voce 92118d4e, aperta il 03/08 dal rilievo di b82df434 sulla #94):
#   la guardia sul `Content-Length` in admin.py copre il caso ONESTO. L'header lo
#   dichiara il CLIENT: chi vuole riempire il disco lo omette (transfer-encoding
#   chunked) o ci scrive un numero piccolo. E il taglio che conta i byte veri
#   (admin.py, il `while` sul chunk) parte quando `upload.file` è GIÀ PIENO —
#   starlette ha già bufferizzato tutto: protegge la destinazione, non l'arrivo.
#
# PERCHÉ QUI E NON NEL PROXY — misurato il 09/08, ed è il motivo per cui la cura
#   ha cambiato forma rispetto a come la voce la immaginava:
#     Caddy              nessun tetto oggi  → si può mettere (`request_body`)
#     cloudflared        tetto della PIATTAFORMA Cloudflare (100 MB, all'edge)
#     tailscale serve    NESSUN tetto sul body documentato — solo banda
#   ⇒ un tetto su Caddy copre UNO dei tre ingressi e lascia nudo proprio quello
#   di default (tailscale). L'unico punto che li vede tutti e tre è il gateway.
#   Caddy resta utile come difesa in profondità, non come la difesa.
BODY_CAP_DEFAULT = 32 * 1024 * 1024      # 32 MB — largo per form, OAuth, JSON-RPC MCP

# I path che ricevono upload VERI e hanno bisogno del tetto alto.
# ⚠️ È una lista enumerata a mano, e di solito è la forma che ci morde: chi non è
#   in lista non dà errore, dà silenzio. QUI NO, ed è la ragione per cui è
#   accettabile: chi manca prende il tetto BASSO e risponde 413 — l'omissione
#   fallisce RUMOROSAMENTE, al primo upload, invece di aprire un buco muto.
#   (Prefissi, non path esatti: come il `no_store` qui sotto, vale anche per gli
#   endpoint futuri sotto lo stesso ramo senza doverlo ricordare handler per handler.)
# `/admin/nlm` NON è più in lista (21/11): il profilo ha un tetto suo di 5 MB, e col tetto alto il
# parser del form metteva da parte fino a 4 GB prima che la pagina potesse dire «troppo grande».
UPLOAD_PREFIXES = ("/admin/archive", "/carica")   # /carica: P15, il tetto vero (200 MB) lo mette nb1777


def body_cap_for(path: str, *, default: int, upload: int) -> int:
    """Il tetto che vale per QUESTO path. Logica pura: stdlib, testabile senza rete."""
    for p in UPLOAD_PREFIXES:
        if path == p or path.startswith(p + "/"):
            return upload
    return default


def dichiara_piu_del_tetto(headers, tetto: int) -> bool:
    """True se il client DICHIARA, col suo `Content-Length`, più byte del tetto.

    Difesa a costo zero PRIMA di leggere un byte: sulla parola del client si può
    solo rifiutare, mai accettare. Conta il PRIMO `Content-Length` che si incontra;
    assente o non numerico vale «non dichiara»: quel caso lo ferma il conteggio dei
    byte veri (`_RichiestaContata`), non questa domanda."""
    for k, v in headers or []:
        if k.lower() == b"content-length":
            try:
                return int(v) > tetto
            except ValueError:
                return False
    return False


class _RichiestaContata:
    """UNA richiesta sotto il tetto: conta i byte mentre arrivano e, se lo passano,
    risponde 413 una volta sola. Tiene lo stato che prima stava in un dizionario
    chiuso dentro `__call__` (i byte letti, se abbiamo già risposto noi).

    UN SOLO INIZIO DI RISPOSTA verso il client (30/11/2026). Se l'app ha GIÀ mandato il
    suo `http.response.start` (risponde prima di aver letto tutto il corpo) e poi il
    corpo passa il tetto, il 413 non si può più dire: prima usciva lo stesso, come
    secondo inizio di risposta, che è un errore di protocollo (il server lo rifiuta con
    un'eccezione). Ora in quel caso si fa solo ciò che protegge: all'app arriva
    `http.disconnect`, la lettura si ferma. La risposta che l'app aveva iniziato resta
    sua e può finirla: troncarla noi a metà non proteggerebbe niente di più.

    PASSATO IL TETTO, IL CORPO NON SI LEGGE PIÙ (dalla rilettura della cura, 30/11/2026).
    Prima, a ogni `receive` dell'app si chiamava ancora il `receive` vero: un'app che non
    smetteva al primo `disconnect` continuava a far arrivare il corpo, pezzo per pezzo,
    anche senza vederlo. Ora dal superamento in poi si risponde `disconnect` senza toccare
    quello vero. E il superamento si SCRIVE nel log, una volta per richiesta: col 413
    nessuno lo veniva a sapere, e nel caso «l'app aveva già iniziato» il client vede un
    200. Nel log va il tetto e se è quello degli upload, MAI il percorso (l'URL del
    connettore porta dentro il segreto del gateway) e niente del corpo."""

    def __init__(self, receive, send, tetto: int, *, upload: bool = False) -> None:
        self._receive = receive
        self._send = send
        self.tetto = tetto
        self.upload = upload
        self.letti = 0
        self.risposto = False
        self.app_ha_iniziato = False
        self.oltre = False

    def _annota(self, come: str) -> None:
        log.warning("body oltre il tetto di %d byte (%s): %s", self.tetto,
                    "percorso di upload" if self.upload else "percorso ordinario", come)

    async def rispondi_413(self) -> None:
        self.risposto = True
        await self._send({
            "type": "http.response.start",
            "status": 413,
            "headers": [(b"content-type", b"text/plain; charset=utf-8"),
                        (b"connection", b"close")],
        })
        await self._send({"type": "http.response.body",
                          "body": b"body oltre il tetto consentito\n"})

    async def receive(self):
        """Il `receive` che vede l'app: lo stesso messaggio, finché si sta sotto."""
        if self.oltre:
            return {"type": "http.disconnect"}      # il receive vero non si tocca più
        msg = await self._receive()
        if msg.get("type") == "http.request":
            self.letti += len(msg.get("body", b"") or b"")
            if self.letti > self.tetto:
                self.oltre = True
                if not self.risposto and not self.app_ha_iniziato:
                    self._annota("contati mentre arrivavano, risposto 413")
                    await self.rispondi_413()
                else:
                    self._annota("contati mentre arrivavano; l'app aveva già iniziato a "
                                 "rispondere, niente 413: lettura fermata")
                # all'app diciamo che il client se n'è andato: smette di
                # leggere senza che noi si debba sollevare nulla.
                return {"type": "http.disconnect"}
        return msg

    async def send(self, message) -> None:
        """Il `send` che vede l'app. Se abbiamo già risposto 413, l'app non deve
        poter iniziare la SUA risposta: un secondo `http.response.start` è un
        errore di protocollo."""
        if self.risposto:
            return
        if message.get("type") == "http.response.start":
            self.app_ha_iniziato = True
        await self._send(message)


class BodyCapASGI:
    """Chiude con 413 chi manda più byte del tetto, contandoli MENTRE arrivano.

    Pure-ASGI e non `BaseHTTPMiddleware` per la stessa ragione di
    SecurityHeadersASGI: non bufferizza, quindi non rompe lo streaming del proxy MCP.

    🔑 NON solleva un'eccezione al superamento, e non è un dettaglio di stile: le
    middleware utente stanno DENTRO `ServerErrorMiddleware`, che intercetta e
    risponde **500**. Un tetto che risponde «errore del server» quando il client
    manda troppo dice la cosa sbagliata a chi la legge (e non si distingue da un
    guasto nostro). Qui si risponde 413 direttamente e si consegna
    `http.disconnect` all'app, che smette di leggere da sé.
    """

    def __init__(self, app, *, default_max: int = BODY_CAP_DEFAULT,
                 upload_max: int = BODY_CAP_DEFAULT) -> None:
        self.app = app
        self.default_max = default_max
        self.upload_max = upload_max

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        tetto = body_cap_for(path, default=self.default_max, upload=self.upload_max)
        richiesta = _RichiestaContata(receive, send, tetto,
                                      upload=body_cap_for(path, default=0, upload=1) == 1)
        # Un Content-Length assente o mentito cade nel conteggio dei byte veri.
        if dichiara_piu_del_tetto(scope.get("headers"), tetto):
            richiesta._annota("dichiarati dal Content-Length, risposto 413 senza leggere")
            await richiesta.rispondi_413()
            return
        await self.app(scope, richiesta.receive, richiesta.send)


class SecurityHeadersASGI:
    """Aggiunge header di sicurezza SAFE-per-tutti (nosniff, Referrer-Policy,
    HSTS su https). Pure-ASGI: inietta gli header su `http.response.start` senza
    bufferizzare il body → non rompe lo streaming del proxy MCP (a differenza di
    BaseHTTPMiddleware). CSP e X-Frame-Options DENY restano sulle sole pagine
    admin (in _layout): la mini-app Telegram deve poter stare in iframe.

    Sulle risposte admin e sulle API della Mini App (/app/api) aggiunge anche
    `Cache-Control: no-store`: le pagine/dati di controllo devono dire SEMPRE la
    verità (es. la versione deployata, lo stato update), mai un render vecchio
    ricaricato dalla cache del browser/webview. Path-based → vale anche per ogni
    endpoint futuro sotto quei prefissi, senza doverlo ricordare handler per
    handler (stessa logica 'difesa a prescindere' del token CSRF). La pagina
    /app in sé resta cacheabile (statica), come /health e il proxy MCP.
    """

    def __init__(self, app, hsts: bool) -> None:
        self.app = app
        self.hsts = hsts

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        _path = scope.get("path", "")
        # `/authorize`: la richiesta porta in `resource` l'indirizzo del connettore, col segreto
        # del gateway; la pagina non lo ripete, ma non deve restare in una cache insieme al suo
        # indirizzo. `/token`: la risposta sono i gettoni (RFC 6749 §5.1). Il documento di
        # scoperta di un connettore: il corpo è il suo indirizzo.
        no_store = (_path == "/admin" or _path.startswith("/admin/")
                    or _path.startswith("/app/api/") or _path == "/app/auth"
                    or _path in ("/authorize", "/token")
                    or _path.startswith("/.well-known/oauth-protected-resource/"))

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                headers = message.setdefault("headers", [])
                present = {h[0].lower() for h in headers}

                def add(k: str, v: str) -> None:
                    if k.lower().encode() not in present:
                        headers.append((k.encode(), v.encode()))

                add("X-Content-Type-Options", "nosniff")
                add("Referrer-Policy", "no-referrer")
                # Permissions-Policy: nega di default le API del browser che il
                # gateway non usa (camera, microfono, geolocalizzazione). COOP:
                # isola il contesto di navigazione da finestre cross-origin.
                add("Permissions-Policy", "geolocation=(), microphone=(), camera=(), usb=()")
                add("Cross-Origin-Opener-Policy", "same-origin")
                # CSP di default SOLO dove manca: admin/miniapp mettono la loro
                # (con nonce) prima, quindi present la contiene e add() la
                # rispetta — la default non sovrascrive chi ce l'ha già (H34).
                add("Content-Security-Policy", DEFAULT_CSP)
                if self.hsts:
                    add("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
                if no_store:
                    add("Cache-Control", "no-store")
            await send(message)

        await self.app(scope, receive, send_wrapper)
