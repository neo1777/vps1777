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

import asyncio
import ipaddress
import logging
import time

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


def chiamante_interno(request) -> bool:
    """La richiesta nasce da dentro: un indirizzo interno E nessun ingresso in mezzo.

    L'indirizzo da solo non basta. Docker, su una rete senza IPv6, consegna i collegamenti IPv6 con
    l'indirizzo della propria rete: dietro Caddy un cliente IPv6 di Internet si presenta come 172.x
    (misurato il 27/12/2026). Chi passa da un ingresso porta però `X-Forwarded-For`, che l'ingresso
    scrive sempre (misurato con Caddy e col Funnel di Tailscale; per cloudflared è un assunto); i nostri servizi e l'updater parlano col gateway direttamente e non lo mandano."""
    if request.headers.get("x-forwarded-for") is not None:
        return False
    return ip_is_internal(request.client.host if request.client else None)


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


# Dove il corpo si legge PRIMA di sapere chi è (`_SENZA_CREDENZIALI`, più sotto) passano un modulo o un JSON piccolo.
# I corpi stanno in memoria, e il servizio ne ha 512 MB per tutte le connessioni insieme.
BODY_CAP_ANONIMO = 256 * 1024


def body_cap_for(path: str, *, default: int, upload: int) -> int:
    """Il tetto che vale per QUESTO path. Logica pura: stdlib, testabile senza rete."""
    for p in UPLOAD_PREFIXES:
        if path == p or path.startswith(p + "/"):
            return upload
    if any(path == p or path.startswith(p + "/") for p in _SENZA_CREDENZIALI):
        return min(default, BODY_CAP_ANONIMO)
    return default


# ───── Il corpo deve arrivare in fretta (24/12/2026) ─────
#
# Il tetto di uvicorn (`GATEWAY_LIMIT_CONCURRENCY`, 100) conta le connessioni aperte di tutto il processo, e
# senza una scadenza una richiesta che promette 500 byte e ne manda uno ogni due secondi resta aperta quanto
# vuole chi la manda. Misurato col server vero: cento così, da UN indirizzo, senza credenziali, e il gateway
# risponde 503 a tutti, `/health` compreso. Gli ingressi assorbono le INTESTAZIONI lente, non il corpo.
# Tre regole, tutte qui perché ogni richiesta passa di qui:
#   · dove il corpo si legge PRIMA di sapere chi è (login, OAuth, Mini App) ha una scadenza per arrivare tutto;
#     dove si sa già (il resto del pannello vuole la sessione, `/carica` un link che vale, chiesto a nb1777-mcp
#     prima di leggere) conta solo che non si fermi. Il proxy ha la sua;
#   · chi aspetta un corpo occupa uno di pochi posti, e una sorgente sola ne ha ancora meno;
#   · una risposta data senza aver visto la fine del corpo chiude la connessione.
CORPO_ENTRO_S = 15.0
CORPO_FERMO_S = 60.0
LENTE_MAX = 40               # su 100: le altre restano per chi manda il corpo subito, e per i connettori
LENTE_PER_SORGENTE = 8
_SUBITO_S = 0.05             # un corpo già arrivato non occupa un posto
_RESTO_S = 3.0               # quanto si legge a vuoto dopo aver risposto, prima di chiudere
_SENZA_CREDENZIALI = ("/register", "/token", "/authorize", "/app", "/admin/login")

_lente: dict[str, int] = {}


def tempi_del_corpo(path: str) -> tuple[float | None, float | None]:
    """(entro quanto deve arrivare tutto, quanto può restare fermo). None = nessun limite qui."""
    if any(path == p or path.startswith(p + "/") for p in _SENZA_CREDENZIALI):
        return CORPO_ENTRO_S, None
    if any(path == p or path.startswith(p + "/") for p in ("/admin", *UPLOAD_PREFIXES)):
        return None, CORPO_FERMO_S
    return None, None


def _promette_un_corpo(headers) -> bool:
    h = {k.lower(): v for k, v in headers or []}
    return b"transfer-encoding" in h or h.get(b"content-length", b"0").strip() not in (b"0", b"")


def _sorgente(scope) -> str:
    """IPv4: l'indirizzo; IPv6: la sua rete /64, come `ratelimit.chiave` (qui niente import: il modulo
    si prova da solo)."""
    ip = (scope.get("client") or ("?",))[0]
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if a.version == 6:
        return str(a.ipv4_mapped or ipaddress.ip_network((int(a) >> 64 << 64, 64)))
    return str(a)


class _Avviso:
    """Una riga di log al minuto, col conto: chi attacca non deve poter riempire anche il registro."""

    def __init__(self) -> None:
        self.dal, self.quante = float("-inf"), 0

    def conta(self, motivo: str) -> None:
        self.quante += 1
        if time.monotonic() - self.dal >= 60:
            log.warning("corpo lento: %s (%d richieste dall'ultima riga)", motivo, self.quante)
            self.dal, self.quante = time.monotonic(), 0


_avviso = _Avviso()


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

    def __init__(self, receive, send, tetto: int, *, upload: bool = False,
                 tempi: tuple[float | None, float | None] = (None, None),
                 sorgente: str = "", corpo_atteso: bool = False, aspetta_il_via: bool = False) -> None:
        self._receive = receive
        self._send = send
        self.tetto = tetto
        self.upload = upload
        self.letti = 0
        self.risposto = False
        self.app_ha_iniziato = False
        self.oltre = False
        self.entro, self.fermo = tempi
        self.nata = time.monotonic()
        self.sorgente = sorgente
        self.posto = False
        self.corpo_atteso = corpo_atteso    # il client ne ha promesso uno, e non è ancora finito
        self.chiudi = False                     # risposto senza vedere la fine del corpo
        self.aspetta_il_via = aspetta_il_via    # `Expect: 100-continue`: manda solo se leggiamo
        self.in_coda: list[dict] = []       # letti da noi prima dell'app: li riceve lei per primi

    # ── il tempo ──

    def lascia_il_posto(self) -> None:
        if self.posto:
            self.posto = False
            _lente[self.sorgente] -= 1
            if not _lente[self.sorgente]:
                del _lente[self.sorgente]

    def _prendi_un_posto(self) -> bool:
        if not self.posto:
            if sum(_lente.values()) >= LENTE_MAX or _lente.get(self.sorgente, 0) >= LENTE_PER_SORGENTE:
                return False
            _lente[self.sorgente] = _lente.get(self.sorgente, 0) + 1
            self.posto = True
        return True

    async def _basta(self, stato: int, testo: bytes, motivo: str) -> dict:
        """Si smette di aspettare: una risposta nostra, se l'app non ha già iniziato la sua."""
        self.oltre = True
        self.lascia_il_posto()
        _avviso.conta(motivo)
        if not self.risposto and not self.app_ha_iniziato:
            await self._rispondi(stato, testo)
        return {"type": "http.disconnect"}

    async def _prossimo(self) -> dict:
        """Il messaggio successivo, entro il tempo che questo percorso concede al corpo."""
        if not self.corpo_atteso or (self.entro is None and self.fermo is None):
            return await self._receive()        # dopo il corpo c'è solo la fine della connessione: si aspetta
        arrivo = asyncio.ensure_future(self._receive())
        try:
            pronto, _ = await asyncio.wait({arrivo}, timeout=_SUBITO_S)
            if not pronto:
                if self.entro is not None and not self._prendi_un_posto():
                    return await self._basta(503, b"troppe richieste lente\n", "posti finiti")
                resta = (self.fermo if self.entro is None
                         else max(0.0, self.nata + self.entro - time.monotonic()))
                pronto, _ = await asyncio.wait({arrivo}, timeout=resta)
            if not pronto:
                return await self._basta(408, b"il corpo non arriva\n", "scadenza passata")
            if self.entro is not None and time.monotonic() - self.nata > self.entro + _SUBITO_S:
                return await self._basta(408, b"il corpo non arriva\n", "scadenza passata")
            return arrivo.result()
        finally:
            if not arrivo.done():
                arrivo.cancel()

    async def _corpo_gia_arrivato(self) -> bool:
        """L'app risponde senza aver letto tutto: il resto è già qui? Si guarda per un attimo, con una
        scadenza fissa (chi manda a gocce non la sposta). Ciò che si legge resta in coda per l'app."""
        fine = time.monotonic() + _SUBITO_S
        while self.corpo_atteso and not self.oltre and not self.aspetta_il_via:
            resta = fine - time.monotonic()
            if resta <= 0:
                break
            try:
                msg = await asyncio.wait_for(self._receive(), resta)
            except asyncio.TimeoutError:
                break
            self._segna(msg)
            self.in_coda.append(msg)
        return not self.corpo_atteso

    async def _butta_il_resto(self) -> None:
        """La risposta è partita e il client sta ancora mandando: si legge e si butta per qualche secondo,
        poi si chiude. Chiudere subito può far perdere la risposta: misurato dietro Caddy, un caricamento
        grande a sessione scaduta dava ogni tanto 502 invece del rimando al login. Aspettare chiede un
        posto, come altrove. Vale anche per chi aspettava il nostro via (`Expect`, come `curl -T`): a
        risposta partita uvicorn non invita più nessuno, e legge solo ciò che arriva."""
        fine = time.monotonic() + _RESTO_S
        while self.corpo_atteso and self._prendi_un_posto():
            try:
                self._segna(await asyncio.wait_for(self._receive(), max(0.0, fine - time.monotonic())))
            except asyncio.TimeoutError:
                break
            if time.monotonic() >= fine:
                break
        self.lascia_il_posto()

    def _segna(self, msg) -> None:
        self.aspetta_il_via = False
        if msg.get("type") != "http.request" or not msg.get("more_body", False):
            self.corpo_atteso = False
            self.lascia_il_posto()

    def _annota(self, come: str) -> None:
        log.warning("body oltre il tetto di %d byte (%s): %s", self.tetto,
                    "percorso di upload" if self.upload else "percorso ordinario", come)

    async def rispondi_413(self) -> None:
        await self._rispondi(413, b"body oltre il tetto consentito\n")

    async def _rispondi(self, stato: int, testo: bytes) -> None:
        self.risposto = True
        await self._send({
            "type": "http.response.start",
            "status": stato,
            "headers": [(b"content-type", b"text/plain; charset=utf-8"),
                        (b"connection", b"close"),
                        *([(b"retry-after", b"15")] if stato == 503 else [])],
        })
        await self._send({"type": "http.response.body", "body": testo})

    async def receive(self):
        """Il `receive` che vede l'app: lo stesso messaggio, finché si sta sotto."""
        if self.oltre:
            return {"type": "http.disconnect"}      # il receive vero non si tocca più
        if self.in_coda:
            msg = self.in_coda.pop(0)
        else:
            msg = await self._prossimo()
            self._segna(msg)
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
            if self.corpo_atteso and not await self._corpo_gia_arrivato():
                self.chiudi = True
                message = {**message, "headers": [*(h for h in message.get("headers", [])
                                                    if h[0].lower() != b"connection"), (b"connection", b"close")]}
        elif self.chiudi and not message.get("more_body", False):
            # i byte partono adesso, la fine della risposta (e con lei la chiusura) dopo aver smaltito
            await self._send({**message, "more_body": True})
            await self._butta_il_resto()
            message = {"type": "http.response.body", "body": b""}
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
                                      upload=body_cap_for(path, default=0, upload=1) == 1,
                                      tempi=tempi_del_corpo(path), sorgente=_sorgente(scope),
                                      corpo_atteso=_promette_un_corpo(scope.get("headers")),
                                      aspetta_il_via=any(k.lower() == b"expect" for k, _ in scope.get("headers") or []))
        # Un Content-Length assente o mentito cade nel conteggio dei byte veri.
        if dichiara_piu_del_tetto(scope.get("headers"), tetto):
            richiesta._annota("dichiarati dal Content-Length, risposto 413 senza leggere")
            await richiesta.rispondi_413()
            return
        try:
            await self.app(scope, richiesta.receive, richiesta.send)
        except Exception:
            # Abbiamo già risposto noi (413, 408, 503) e all'app è arrivato `disconnect`: ciò che solleva
            # smettendo non è un guasto, e una traccia per ogni richiesta lenta riempirebbe il registro.
            if not richiesta.risposto:
                raise
        finally:
            richiesta.lascia_il_posto()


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
