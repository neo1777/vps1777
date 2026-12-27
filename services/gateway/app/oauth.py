"""
OAuth 2.1 endpoints — Dynamic Client Registration + Authorization Code + PKCE.

In versione MVP supporto solo flow code+PKCE per claude.ai. Single-tenant:
l'allowed email è 1 (l'admin). I client DCR sono PERSISTITI su disco (volume
gateway-data) → i connector sopravvivono ai restart del gateway.

Per multi-tenant / multi-replica → store condiviso (Redis/Postgres).
"""
from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
import secrets as pysecrets
import time
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response

from . import notifiche, permessi, ratelimit
from .audit import audit
from .jwt_helpers import JWTError, issue, verify
from .ratelimit import RateLimiter
from .settings import get_settings

# rate-limit per-IP sugli endpoint auth pubblici (best-effort, in-memory).
_REGISTER_LIMIT = RateLimiter(max_calls=10, window_s=300)   # DCR: 10 ogni 5 min
_TOKEN_LIMIT = RateLimiter(max_calls=60, window_s=60)       # token: 60 al minuto


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


# ───── storage ─────
# I client DCR (registrazioni connector di claude.ai) sono PERSISTITI su disco
# (volume gateway-data): senza, ogni restart del gateway li perderebbe e ogni
# connector andrebbe ri-aggiunto su claude.ai. I codes sono effimeri (scadono in
# minuti) → restano in memoria. Per multi-replica → store condiviso (Redis/PG).

def _clients_file() -> Path:
    # accanto all'audit log, sul volume persistente /var/lib/gateway
    return Path(get_settings().audit_log_path).parent / "oauth_clients.json"


def _scrivi_stato(f: Path, dati: Any, evento: str) -> bool:
    """Tutto o niente: temporaneo accanto, poi rinomina. Con `write_text` un arresto a metà (o
    il disco pieno) lasciava il file troncato, e al riavvio lo stato ripartiva VUOTO: i refresh
    già ruotati tornavano validi e i connettori sparivano (giro di revisione del 21/11).

    Torna False se lo stato NON è su disco (e lo scrive nell'audit): chi ha appena cambiato
    qualcosa che deve sopravvivere a un riavvio (una revoca, una registrazione) lo deve sapere,
    e rifiutare l'operazione invece di rispondere come se fosse salvata."""
    tmp = f.with_name(f".{f.name}.tmp")
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        with tmp.open("w") as fh:
            fh.write(json.dumps(dati))
            fh.flush()
            os.fsync(fh.fileno())       # senza, dopo un crash il file rinominato può essere vuoto
        os.replace(tmp, f)
    except (OSError, TypeError, ValueError) as exc:
        audit({"event": evento, "error": str(exc)})
        return False
    return True


def _metti_da_parte(f: Path, perche: str) -> None:
    """Il file che non si legge prende il nome `<nome>.illeggibile`, così la prossima scrittura
    non lo cancella; l'audit dice che cosa è successo, anche quando la rinomina non riesce."""
    try:
        os.replace(f, f.with_name(f.name + ".illeggibile"))
        esito = "messo da parte"
    except OSError as exc:
        esito = f"NON messo da parte ({exc})"
    audit({"event": "oauth_state_unreadable", "file": f.name, "error": f"{perche}; {esito}"})


def _leggi_stato(f: Path) -> tuple[Any, bool]:
    """(dati, illeggibile). Un file ASSENTE è una prima installazione: (None, False). Un file
    che c'è ma non si legge NON è la stessa cosa: si dice (audit) e si mette da parte col suo
    nome più `.illeggibile`, così la prossima scrittura non lo cancella senza traccia."""
    try:
        testo = f.read_text()
    except FileNotFoundError:
        return None, False
    except OSError as exc:
        _metti_da_parte(f, str(exc))
        return None, True
    try:
        return json.loads(testo), False
    except ValueError as exc:
        _metti_da_parte(f, str(exc))
        return None, True


def _load_clients() -> dict[str, dict[str, Any]]:
    dati, _ = _leggi_stato(_clients_file())
    return dati if isinstance(dati, dict) else {}


def _save_clients() -> bool:
    return _scrivi_stato(_clients_file(), _clients, "oauth_clients_persist_error")


def _revoked_file() -> Path:
    return Path(get_settings().audit_log_path).parent / "oauth_revoked.json"


# Se l'elenco dei refresh revocati c'era ma non si legge, non si sa più quali refresh sono già
# stati usati: da quel momento valgono solo quelli emessi DOPO (fail-closed). I connettori si
# riautorizzano una volta; un refresh rubato e già ruotato non torna valido.
_refresh_non_prima_di: float = 0.0


# Le FAMIGLIE revocate (OAuth 2.1 BCP, §4.14.2). Ogni refresh porta `fam`, l'id della catena
# nata da un'autorizzazione; se un refresh già ruotato viene ripresentato, uno dei due che lo
# hanno in mano è un ladro, e non si può sapere quale: si revoca la catena intera. Prima si
# rifiutava solo quel token, e chi aveva usato per primo il refresh rubato teneva la catena
# valida per 30 giorni (giro di revisione del 21/11/2026).
_famiglie_revocate: set[str] = set()

# Una revoca serve finché il token revocato non sarebbe scaduto da sé: dopo, lo rifiuta già la
# firma (`exp`). Senza una scadenza i due elenchi crescevano a ogni refresh, per sempre, e il
# file si riscriveva intero ogni volta. Qui la scadenza di ogni jti e di ogni famiglia; chi non
# ne ha una (uno stato scritto prima) prende la vita intera di un refresh da adesso.
_scade_jti: dict[str, float] = {}
_scade_fam: dict[str, float] = {}


def _vita_refresh() -> float:
    return float(getattr(get_settings(), "oauth_refresh_token_lifetime", 2_592_000) or 2_592_000)


def _scadenze_da(dati: Any, chiave: str) -> dict[str, float]:
    grezzo = dati.get(chiave) if isinstance(dati, dict) else None
    out: dict[str, float] = {}
    for k, v in (grezzo.items() if isinstance(grezzo, dict) else ()):
        try:
            out[str(k)] = float(v)
        except (TypeError, ValueError):
            continue
    return out


def _load_revoked() -> set[str]:
    global _refresh_non_prima_di
    dati, illeggibile = _leggi_stato(_revoked_file())
    tardi = time.time() + _vita_refresh()
    if isinstance(dati, dict):                       # forma dal 21/11
        _refresh_non_prima_di = float(dati.get("non_prima_di") or 0)
        _famiglie_revocate.update(str(x) for x in (dati.get("famiglie") or []))
        _scade_fam.update(_scadenze_da(dati, "scadenze_famiglie"))
        _scade_jti.update(_scadenze_da(dati, "scadenze"))
        dati = dati.get("revocati")
    for fam in _famiglie_revocate:
        _scade_fam.setdefault(fam, tardi)
    if illeggibile or (dati is not None and not isinstance(dati, list)):
        _refresh_non_prima_di = time.time()
        return set()
    revocati = {str(x) for x in (dati or [])}        # una lista nuda: la forma di prima
    for jti in revocati:
        _scade_jti.setdefault(jti, tardi)
    return revocati


def _pota_revoche(ora: float) -> None:
    """Toglie le revoche di token ormai scaduti da sé."""
    for jti in [j for j in _revoked_refresh if _scade_jti.get(j, ora + 1) <= ora]:
        _revoked_refresh.discard(jti)
    for fam in [f for f in _famiglie_revocate if _scade_fam.get(f, ora + 1) <= ora]:
        _famiglie_revocate.discard(fam)
    for registro, vivi in ((_scade_jti, _revoked_refresh), (_scade_fam, _famiglie_revocate)):
        for k in [k for k in registro if k not in vivi]:
            del registro[k]


def _save_revoked() -> bool:
    """Scrive lo stato delle revoche, potato. La forma si ALLARGA soltanto: `revocati` e
    `famiglie` restano liste, come le legge la versione di prima; le scadenze stanno in chiavi
    nuove, che la versione di prima ignora."""
    _pota_revoche(time.time())
    return _scrivi_stato(_revoked_file(), {"revocati": sorted(_revoked_refresh),
                                           "famiglie": sorted(_famiglie_revocate),
                                           "non_prima_di": _refresh_non_prima_di,
                                           "scadenze": _scade_jti,
                                           "scadenze_famiglie": _scade_fam},
                         "oauth_revoked_persist_error")


_clients: dict[str, dict[str, Any]] = _load_clients()  # client_id → metadata (persistito)
_codes: dict[str, dict[str, Any]] = {}       # code → {...} (effimero, in-memory)
# jti dei refresh_token già usati/revocati — PERSISTITO su disco (sopravvive ai
# restart: una revoca deve restare tale). Ogni jti esce dall'elenco quando il suo
# token sarebbe scaduto comunque (`_pota_revoche`).
_revoked_refresh: set[str] = _load_revoked()
if _refresh_non_prima_di and not _revoked_file().exists():
    _save_revoked()        # la soglia deve sopravvivere al prossimo riavvio


# ───── discovery ─────

async def well_known_protected(_request: Request) -> Response:
    s = get_settings()
    return JSONResponse({
        "resource": s.gateway_public_base or "",
        "authorization_servers": [s.gateway_public_base or ""],
    })


async def well_known_authserver(_request: Request) -> Response:
    s = get_settings()
    base = s.gateway_public_base or ""
    return JSONResponse({
        "issuer": base,
        "authorization_endpoint": f"{base}/authorize",
        "token_endpoint": f"{base}/token",
        "registration_endpoint": f"{base}/register",
        "scopes_supported": ["mcp:read", "mcp:write"],
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
    })


# ───── DCR (Dynamic Client Registration) ─────
# La DCR è aperta per costruzione (claude.ai registra un client nuovo a ogni connettore),
# quindi chiunque può registrare un client e mandare al proprietario un link di consenso
# già pronto verso un redirect_uri suo (consent phishing). Tre difese (H84): cosa si
# accetta qui, la destinazione in chiaro sulla pagina di consenso con una conferma in più
# se non è nota, e un tetto alle registrazioni mai autorizzate.
_MAX_REDIRECT_URIS = 5
_MAX_URI_LEN = 512
_MAX_NOME = 80
_PENDENTI_MAX = 50              # registrazioni mai autorizzate tenute al massimo
_PENDENTE_TTL_S = 24 * 3600     # e per quanto tempo
_VISTA_S = 3600                 # quanto resta al riparo quella che il proprietario ha davanti
_LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def _redirect_uri_ammesso(uri: Any) -> bool:
    """RFC 6749 §3.1.2 e RFC 8252 §7: https con un host, http solo verso il loopback (un'app
    sul PC), oppure uno schema privato a nome di dominio rovesciato (`com.example.app:/cb`).
    Mai frammento, credenziali o spazi nell'URI; quindi mai `javascript:`, `data:`, `file:`."""
    if not isinstance(uri, str) or not uri or len(uri) > _MAX_URI_LEN:
        return False
    if "#" in uri or any(c.isspace() or not c.isprintable() for c in uri):
        return False
    try:
        s = urlsplit(uri)
        host = s.hostname
    except ValueError:
        return False
    if s.username is not None or s.password is not None:
        return False
    if s.scheme == "https":
        return bool(host)
    if s.scheme == "http":
        return host in _LOOPBACK
    return "." in s.scheme


def _nome_client(valore: Any) -> str:
    """Il nome lo sceglie chi registra: niente caratteri di controllo e al massimo 80."""
    if not isinstance(valore, str):
        return "unknown"
    nome = "".join(c for c in valore if c.isprintable()).strip()[:_MAX_NOME]
    return nome or "unknown"


def _destinazione(redirect_uri: str) -> tuple[str, str]:
    """(dove, tipo) del redirect_uri: «nota» per gli host di fiducia (claude.ai, claude.com,
    o quelli di OAUTH_TRUSTED_REDIRECT_HOSTS), «locale» per un'app su questo computer
    (loopback), «app» per uno schema privato, «sconosciuta» per tutto il resto."""
    try:
        s = urlsplit(redirect_uri)
        host = s.hostname or ""
    except ValueError:   # un client registrato prima di H84 può avere un URI malformato
        return "?", "sconosciuta"
    if s.scheme not in ("http", "https"):
        return s.scheme, "app"
    if host in _LOOPBACK:
        return host, "locale"
    fidati = {h.strip().lower() for h in get_settings().oauth_trusted_redirect_hosts}
    return host, "nota" if host in fidati else "sconosciuta"


def _pendente_scaduto(client: dict[str, Any]) -> bool:
    """Mai autorizzato e registrato da più di 24 ore. Chi non ha il campo `pendente` (un
    client autorizzato almeno una volta, o registrato prima di H84) non scade."""
    return bool(client.get("pendente")) and (
        time.time() - int(client.get("registered_at", 0) or 0) > _PENDENTE_TTL_S)


def _rete(ip: str) -> str:
    """Da quale rete (/24, o /48 in IPv6) arriva una registrazione. Con la chiave di firma: le reti sono poche, e
    un'impronta semplice si ritroverebbe provandole tutte. Se ne va quando il client è autorizzato."""
    rete = ratelimit.chiave_larga(ratelimit.chiave(ip)).encode()
    return hmac.new(str(get_settings().effective_signing_secret or "").encode(), b"rete:" + rete, hashlib.sha256).hexdigest()[:12]


def _vista_dal_proprietario(client_id: str) -> None:
    """Il proprietario ha davanti la pagina di consenso di questo client: per un'ora non si sfratta. Quella pagina vuole
    la sessione del pannello, quindi uno sconosciuto non la può segnare da sé."""
    client = _clients.get(client_id)
    if client is not None and client.get("pendente"):
        client["vista"] = int(time.time())


def _sfoltisci_pendenti(now: float) -> int:
    """Toglie le registrazioni mai autorizzate più vecchie di 24 h e, oltre le 50, le più
    vecchie. I client autorizzati almeno una volta non si toccano, e nemmeno quelli
    registrati prima di H84, che il campo `pendente` non ce l'hanno."""
    pendenti = sorted((int(v.get("registered_at", 0)), k)
                      for k, v in _clients.items() if v.get("pendente"))
    via = [k for t, k in pendenti if now - t > _PENDENTE_TTL_S]
    resto = [k for t, k in pendenti if now - t <= _PENDENTE_TTL_S]
    # Oltre il tetto se ne va la più vecchia di chi ne ha DI PIÙ, non la più vecchia di tutte: se no cinquanta
    # registrazioni di uno sconosciuto toglievano quella che il proprietario stava per autorizzare.
    # E quella che ha davanti proprio adesso non si tocca: chi attacca può stare nella sua stessa rete.
    while len(resto) >= _PENDENTI_MAX:              # posto per quella che arriva
        candidate = [k for k in resto if now - int(_clients[k].get("vista", 0)) > _VISTA_S] or resto
        per_rete = Counter(_clients[k].get("da", "") for k in candidate)
        tanta = per_rete.most_common(1)[0][1]
        peggiore = next(k for k in candidate if per_rete[_clients[k].get("da", "")] == tanta)
        resto.remove(peggiore)
        via.append(peggiore)
    for k in via:
        _clients.pop(k, None)
    return len(via)


async def register(request: Request) -> Response:
    if not _REGISTER_LIMIT.allow(_ip(request), time.time()):
        return JSONResponse({"error": "rate_limited"}, status_code=429)
    try:
        body = await request.json()
    except (ValueError, RecursionError):      # JSON non valido, non UTF-8, o annidato fino a cadere
        return JSONResponse({"error": "invalid_request"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"error": "invalid_request"}, status_code=400)
    redirect_uris = body.get("redirect_uris") or []
    if (not isinstance(redirect_uris, list) or not redirect_uris
            or len(redirect_uris) > _MAX_REDIRECT_URIS
            or not all(_redirect_uri_ammesso(u) for u in redirect_uris)):
        return JSONResponse(
            {"error": "invalid_redirect_uri"}, status_code=400,
        )
    now = int(time.time())
    tolti = _sfoltisci_pendenti(now)
    client_id = pysecrets.token_urlsafe(16)
    _clients[client_id] = {
        "redirect_uris": redirect_uris,
        "client_name": _nome_client(body.get("client_name")),
        "registered_at": now,
        "pendente": True,   # fino al primo «Autorizza»
        "da": _rete(_ip(request)),
    }
    if not _save_clients():
        # non è su disco: al prossimo riavvio il client sparirebbe e il connettore, già
        # configurato dall'altra parte, smetterebbe di funzionare senza un motivo visibile.
        # Meglio dirlo adesso (l'errore è già nell'audit) e far riprovare.
        _clients.pop(client_id, None)
        return JSONResponse({"error": "temporarily_unavailable"}, status_code=503)
    dove, tipo = _destinazione(redirect_uris[0])
    audit({"event": "oauth_register", "client_id": client_id, "redirect_host": dove,
           "destinazione": tipo, "pendenti_tolti": tolti})
    return JSONResponse(
        {
            "client_id": client_id,
            "client_id_issued_at": now,
            "redirect_uris": redirect_uris,
            "token_endpoint_auth_method": "none",
        },
        status_code=201,
    )


# ───── authorize + consent (H8) ─────
# UN CONNETTORE, UN SERVIZIO (tappa 1 del login, 04/12/2026). Fino alla 0.98.43 un «Autorizza»
# dava al client TUTTI i servizi dietro il gateway: il gettone diceva per quale client era stato
# emesso, non per quale servizio, e un connettore collegato per l'archivio apriva anche i
# notebook. Ora il servizio sta scritto nella scheda del client (`servizio`), lo sceglie il
# proprietario sulla pagina di consenso e il proxy lo ricontrolla a ogni chiamata.
#
# Perché nella scheda e non in un claim del gettone: il proxy la scheda la guarda già
# (`client_registrato`), e così i gettoni di rinnovo in giro restano buoni come sono.
#
# Il legame nasce in DUE modi soli, e la scheda dice quale (`legato_come`):
#   · `consenso`: il proprietario ha scelto il servizio sulla pagina, e il codice è stato scambiato;
#   · `storia`: il connettore era collegato PRIMA di questa versione, e al primo avvio lo si lega
#     al solo servizio che ha chiamato fin lì, letto dal registro di audit (`_lega_dalla_storia`).
# Un client senza servizio NON passa dal proxy: non c'è un «si lega al primo che chiama». Era la
# prima idea, e chi l'ha riletta ha visto che «scheda senza servizio» voleva dire tre cose (un
# client di prima, uno nuovo fra il clic e lo scambio, uno il cui legame non si era salvato), e
# che una credenziale mai usata avrebbe scelto da sola il servizio al primo risveglio.
#
# Misurato sull'audit di un'installazione vera prima di scrivere (04/12/2026): in tre mesi ogni
# client registrato ha chiamato UN servizio solo, e nel rinnovo i client indicano come
# `resource` la radice del gateway, cioè non dicono quale servizio vogliono. Per questo decide
# il proprietario, e ciò che il client dichiara serve solo a proporre la scelta.
#
# LETTURA, DOMANDE, SCRITTURA (tappa 2, 04/12/2026). Accanto al servizio la scheda porta il
# `permesso`, uno dei livelli di `permessi.py`: lo sceglie il proprietario sulla stessa pagina,
# senza che niente sia già segnato, e il proxy lo fa rispettare con un elenco chiuso di strumenti
# e di metodi. Come il servizio, una volta scritto non cambia.
def _concedi(servizio: str, permesso: str) -> str:
    return f"«{servizio}»: {permessi.dice(servizio, permesso)}"


def _servizi() -> list[str]:
    """I servizi dietro il gateway, per nome: gli stessi che il proxy sa instradare."""
    return sorted(get_settings().gateway_upstreams)


def _servizio_in_resource(params: Any) -> str:
    """Il servizio che `resource` NOMINA, se ne nomina uno: un indirizzo sotto il gateway, con il
    nome di un servizio vero al secondo posto del percorso (al primo c'è il segreto, che qui non
    si guarda, non prova niente e non si riscrive da nessuna parte). Un client può scriverci ciò
    che vuole: il nome serve a RESTRINGERE ciò che la pagina offre e a rifiutare un gettone
    chiesto per un altro servizio, mai a concedere."""
    base = (get_settings().gateway_public_base or "").rstrip("/")
    resource = str(params.get("resource", "") or "")
    if not base or not resource.startswith(base + "/"):
        return ""
    pezzi = resource[len(base) + 1:].split("/")
    return pezzi[1] if len(pezzi) > 1 and pezzi[1] in _servizi() else ""


def _segreto_in_resource_torna(params: Any) -> bool:
    """`resource` è l'indirizzo di un connettore di QUESTO gateway: il segreto al primo posto è
    quello giusto e il servizio al secondo è vero. Solo allora la pagina dice che il connettore
    «punta» a quel servizio; altrimenti dice che l'applicazione lo nomina. Non concede niente e
    non restringe niente in più: cambia la frase, perché un indirizzo scritto a mano (un link di
    consenso preparato da un altro) non sembri verificato dal gateway. Il confronto è quello del
    proxy, in tempo costante; l'import sta qui dentro perché `proxy` importa questo modulo.
    ⚠️ La frase forte dice se il segreto in `resource` è giusto: non fa da oracolo solo perché la
    pagina si costruisce DOPO `verify_admin_cookie` (senza login si va al login, e la frase non
    c'è), e il confronto dà vero o falso sul segreto intero. Chi la usa altrove, prima del
    login, apre un oracolo del segreto (Sagoma, 20/12/2026)."""
    from .proxy import _constant_eq
    if not _servizio_in_resource(params):       # niente indirizzo di un servizio: niente da guardare
        return False
    s = get_settings()
    base = (s.gateway_public_base or "").rstrip("/")
    atteso = s.effective_gateway_secret or ""
    pezzi = str(params.get("resource", ""))[len(base) + 1:].split("/")
    return bool(atteso) and _constant_eq(pezzi[0], atteso)


# Il nome del servizio, da solo, per i due passaggi in cui `resource` non può viaggiare: il
# rimando al login e il modulo del consenso. `resource` è l'indirizzo del connettore e contiene
# il segreto del gateway; questo campo porta una parola di un elenco chiuso (`_servizi()`).
_CAMPO_SERVIZIO = "servizio_nominato"


def _servizio_proposto(params: Any) -> str:
    """Il servizio nominato dalla richiesta di consenso: da `resource`, o dal campo nostro che ne
    porta il solo nome dopo il login e nel modulo. Se `resource` nomina un servizio vero, vince."""
    da_resource = _servizio_in_resource(params)
    if da_resource:
        return da_resource
    nome = params.get(_CAMPO_SERVIZIO, "")
    return nome if isinstance(nome, str) and nome in _servizi() else ""


def servizio_del_client(client_id: str) -> str:
    """Il servizio a cui il connettore è legato, o stringa vuota se non lo è ancora (un
    connettore collegato prima della tappa 1, o mai autorizzato)."""
    s = (_clients.get(client_id) or {}).get("servizio")
    return s if isinstance(s, str) else ""


def permesso_del_client(client_id: str) -> str:
    """Il livello che il connettore ha sul suo servizio, o stringa vuota se non ne ha uno che
    quel servizio conosce. Vuota vuol dire una cosa sola: non passa."""
    c = _clients.get(client_id) or {}
    liv = c.get("permesso")
    return liv if isinstance(liv, str) and liv in permessi.livelli_di(servizio_del_client(client_id)) else ""


def _lega(client_id: str, servizio: str, permesso: str, come: str) -> str:
    """Scrive nella scheda del client il servizio per cui vale e che cosa ci può fare. Una volta
    scritti non cambiano: per un altro servizio, o per un altro permesso, si collega un altro
    connettore. Controllo e scrittura stanno nello stesso passo, senza attese in mezzo: di due
    scambi in volo per lo stesso client verso due concessioni diverse il secondo trova `diverso`.

    Torna `gia` (era già così), `legato` (scritto e SALVATO), `diverso` (è legato ad altro: non
    si tocca), `non_valido` (il servizio non c'è, o non ha quel livello), `non_salvato` (il disco
    non ha preso la scrittura: il legame NON resta, e chi chiama non emette gettoni), `assente`
    (il client non c'è più).

    Un solo caso in cui si completa una scheda già legata: ha il servizio ma non un permesso
    valido (un connettore autorizzato tornando alla 0.98.44 dopo il passaggio). Il servizio
    resta quello, il permesso si scrive adesso."""
    c = _clients.get(client_id)
    if c is None:
        return "assente"
    if servizio not in _servizi() or permesso not in permessi.livelli_di(servizio):
        return "non_valido"
    ora, liv = servizio_del_client(client_id), permesso_del_client(client_id)
    if ora and liv:
        return "gia" if (ora, liv) == (servizio, permesso) else "diverso"
    if ora and ora != servizio:
        return "diverso"
    prima = {k: c.get(k) for k in ("servizio", "permesso", "legato_il", "legato_come")}
    c.update(servizio=servizio, permesso=permesso, legato_il=int(time.time()), legato_come=come)
    if not _save_clients():
        for k, v in prima.items():
            if v is None:
                c.pop(k, None)
            else:
                c[k] = v
        return "non_salvato"
    audit({"event": "oauth_client_legato", "client_id": client_id, "service": servizio,
           "permesso": permesso, "come": come})
    return "legato"


def servizio_concesso(client_id: str, servizio: str) -> bool:
    """Questo connettore può chiamare questo servizio? Lo chiede il proxy a ogni chiamata, col
    nome con cui ha appena instradato. Senza un servizio nella scheda la risposta è no, e senza
    un permesso valido per quel servizio pure: che cosa può fare lo dice `permesso_del_client`."""
    legato = servizio_del_client(client_id)
    return bool(legato) and legato == servizio and bool(permesso_del_client(client_id))


# ───── i connettori di prima: legati dalla loro storia, una volta ─────

def _legami_file() -> Path:
    return Path(get_settings().audit_log_path).parent / "oauth_legami.json"


def _storia_dei_client() -> dict[str, set[str]] | None:
    """Per ogni client, i servizi che ha chiamato davvero: le righe `proxy_request` dell'audit,
    che si scrivono solo dopo che il gettone è stato accettato. None se il registro c'è ma non
    si legge (allora non si decide niente, e si riprova al prossimo avvio)."""
    f = Path(get_settings().audit_log_path)
    storia: dict[str, set[str]] = {}
    if not f.exists():
        return storia
    try:
        with f.open(encoding="utf-8", errors="replace") as righe:
            for riga in righe:
                if '"proxy_request"' not in riga:
                    continue
                try:
                    e = json.loads(riga)
                except ValueError:
                    continue
                if not isinstance(e, dict) or e.get("event") != "proxy_request":
                    continue
                cid, servizio = e.get("client_id"), e.get("service")
                if isinstance(cid, str) and cid and isinstance(servizio, str):
                    storia.setdefault(cid, set()).add(servizio)
    except OSError as exc:
        audit({"event": "oauth_legami_storia_illeggibile", "error": type(exc).__name__})
        return None
    return storia


def _lega_dalla_storia() -> dict[str, int] | None:
    """Il passaggio dei connettori collegati prima della tappa 1. Si fa UNA volta (lo dice
    `oauth_legami.json`, scritto solo se le schede sono state salvate): chi ha chiamato un
    servizio solo, e un servizio che c'è ancora, resta collegato a quello; chi non ha mai
    chiamato niente, o ne ha chiamati due, resta senza servizio e va ricollegato (il pannello
    lo mostra). È più severo con chi non ha storia, di proposito: una credenziale mai usata non
    deve poter scegliere.

    Che cosa NON copre, se l'audit è stato potato. Un connettore le cui chiamate non ci sono
    più va ricollegato: lì sbaglia dal lato chiuso. Ma un connettore che ha chiamato DUE servizi,
    uno dei quali solo nella parte che non c'è più, risulta con una storia sola e viene legato a
    quello rimasto: non è il lato chiuso. Lo si accetta perché quel servizio l'ha chiamato
    davvero, e da lì in poi l'altro gli è negato."""
    if _legami_file().exists():
        return None
    storia = _storia_dei_client()
    if storia is None:
        return None
    servizi, adesso = set(_servizi()), int(time.time())
    fuori = 0
    nuovi: list[tuple[str, str]] = []
    for cid, c in _clients.items():
        if c.get("pendente") or servizio_del_client(cid):
            continue
        chiamati = storia.get(cid, set())
        if len(chiamati) == 1 and chiamati <= servizi:
            # chi era collegato prima poteva tutto: è ciò che la pagina gli aveva concesso
            c.update(servizio=next(iter(chiamati)), permesso=permessi.SCRITTURA,
                     legato_il=adesso, legato_come="storia")
            nuovi.append((cid, c["servizio"]))
        else:
            fuori += 1
    legati = len(nuovi)
    conto = {"legati": legati, "da_ricollegare": fuori}
    # anche se il disco non salva, in memoria i legami restano (e il prossimo avvio rifà il
    # conto dalla stessa storia): senza il file che dice «fatto», però, niente è dichiarato fatto
    if (not legati or _save_clients()) and _scrivi_stato(
            _legami_file(), {"fatta_il": adesso, **conto}, "oauth_clients_persist_error"):
        # una riga per client: è la risposta a «perché questo connettore è legato all'archivio?»
        for cid, servizio in nuovi:
            audit({"event": "oauth_client_legato", "client_id": cid, "service": servizio,
                   "permesso": permessi.SCRITTURA, "come": "storia"})
        audit({"event": "oauth_legami_dalla_storia", "rows": legati, "dropped": fuori})
    return conto


def _permessi_file() -> Path:
    return Path(get_settings().audit_log_path).parent / "oauth_permessi.json"


def _permessi_a_chi_c_e_gia() -> int | None:
    """Il passaggio della tappa 2, UNA volta (lo dice `oauth_permessi.json`): ogni connettore
    che ha già un servizio e nessun permesso riceve `scrittura`, scritto per esteso. È ciò che
    aveva: fino alla 0.98.45 la pagina di consenso concedeva il servizio «in lettura e in
    scrittura», e lo diceva. Da qui in poi un client con un servizio e senza permesso non passa:
    l'assenza del campo non decide niente. None = già fatto."""
    if _permessi_file().exists():
        return None
    nuovi = [cid for cid, c in _clients.items()
             if servizio_del_client(cid) and not isinstance(c.get("permesso"), str)]
    for cid in nuovi:
        _clients[cid]["permesso"] = permessi.SCRITTURA
    if (not nuovi or _save_clients()) and _scrivi_stato(
            _permessi_file(), {"fatta_il": int(time.time()), "scritti": len(nuovi)},
            "oauth_clients_persist_error"):
        for cid in nuovi:
            audit({"event": "oauth_client_legato", "client_id": cid,
                   "service": servizio_del_client(cid), "permesso": permessi.SCRITTURA,
                   "come": "passaggio"})
    return len(nuovi)


def all_avvio() -> None:
    """Ciò che questo modulo fa UNA volta quando il gateway parte: lo chiama `build_app`, in modo
    esplicito. Non sta all'import: leggere tutto l'audit e scrivere due file ogni volta che
    qualcosa importa il modulo (una prova, uno strumento) non è un effetto da import, e
    un'eccezione non prevista lì fermerebbe il gateway prima che parta. Qui non lo ferma: se il
    passaggio non riesce, i connettori senza servizio restano fuori e l'audit dice perché."""
    try:
        _lega_dalla_storia()
        _permessi_a_chi_c_e_gia()
    except Exception as exc:  # noqa: BLE001 — il gateway deve partire comunque, a porte chiuse
        audit({"event": "oauth_legami_storia_illeggibile", "error": type(exc).__name__})


_SPIEGA = {
    "nota": "una destinazione nota.",
    "locale": "un'app su questo computer.",
    "app": "un'app installata, che si presenta con questo schema.",
    "sconosciuta": "una destinazione che questo gateway non conosce.",
}
_DA_CONFERMARE = {"app", "sconosciuta"}
# Nota è la destinazione, non chi ha avviato il collegamento: un link di consenso mandato da altri porta lì pure lui.
# Sta solo nella pagina: `_SPIEGA` finisce anche nell'avviso Telegram, che parte a cosa fatta.
_CHI_L_HA_AVVIATO = (" Autorizza solo se il collegamento l'hai appena avviato tu: con un link arrivato da altri "
                     "potresti dare l'accesso a loro.")


# I soli nomi di permesso che l'audit scrive per esteso. Tutto il resto si CONTA e basta.
_SCOPE_NOTI = frozenset({"mcp:read", "mcp:write", "mcp", "openid", "offline_access", "profile",
                         "email"})
_SCOPE_LETTO = 2000          # caratteri dello scope che si guardano: il resto non conta


def _che_cosa_chiede(params: Any) -> dict[str, Any]:
    """Che cosa il client ha messo nella richiesta OLTRE a ciò che il gateway legge: se indica
    il servizio (`resource`, RFC 8707) e quali permessi chiede (`scope`). Serve a MISURARE che
    cosa mandano i client veri prima di progettare un gettone per servizio (04/12/2026): oggi
    i due parametri non vengono letti, e nessuno sapeva se arrivassero.

    ⚠️ NIENTE DI CIÒ CHE IL CLIENT SCRIVE ENTRA NELL'AUDIT COM'È. L'indirizzo di un connettore
    contiene il segreto del gateway, e un client può metterlo in `resource` ma anche in `scope`
    (ci sono client che mandano come scope l'indirizzo della risorsa: rilievo di chi ha
    riletto la prima stesura, che ripuliva lo scope a un alfabeto e lo scriveva, cioè scriveva
    il segreto senza le barre). Quindi:
      · di `resource` si annota la FORMA, una di quattro parole;
      · di `scope` si annotano solo le parole di un elenco chiuso (`_SCOPE_NOTI`), e delle altre
        QUANTE sono e quante hanno la forma di un indirizzo."""
    base = (get_settings().gateway_public_base or "").rstrip("/")
    resource = str(params.get("resource", "") or "")
    if not resource:
        forma = "assente"
    elif base and resource.rstrip("/") == base:
        forma = "radice"
    elif base and resource.startswith(base + "/"):
        forma = "sotto-il-gateway"
    else:
        forma = "altro"
    parole = str(params.get("scope", "") or "")[:_SCOPE_LETTO].split()
    altri = [p for p in parole if p not in _SCOPE_NOTI]
    return {"resource": forma,
            "scope": " ".join(sorted({p for p in parole if p in _SCOPE_NOTI})),
            "scope_altri": len(altri),
            "scope_indirizzi": sum(1 for p in altri if "/" in p)}


def _validate_authorize_params(params: Any) -> tuple[dict[str, str] | None, Response | None]:
    """Valida i parametri OAuth. Condiviso da GET (query) e POST (form) di consenso.

    Il POST di approvazione è forgiabile/replayabile quanto il GET: gli stessi
    controlli DEVONO valere per entrambi, o un redirect_uri non registrato
    passerebbe sul solo POST (open-redirect). Ritorna (campi_validati, None)
    oppure (None, Response d'errore).
    """
    client_id = str(params.get("client_id", ""))
    redirect_uri = str(params.get("redirect_uri", ""))
    state = str(params.get("state", ""))
    code_challenge = str(params.get("code_challenge", ""))
    code_challenge_method = str(params.get("code_challenge_method", ""))
    response_type = str(params.get("response_type", ""))

    if response_type != "code":
        return None, JSONResponse({"error": "unsupported_response_type"}, status_code=400)
    if code_challenge_method != "S256":
        return None, JSONResponse({"error": "invalid_request", "reason": "PKCE S256 required"}, status_code=400)
    if not code_challenge:
        # senza challenge la PKCE non protegge nulla: il code sarebbe scambiabile
        # da chiunque lo intercetti. Rifiuta invece di emettere un code inutile.
        return None, JSONResponse({"error": "invalid_request", "reason": "code_challenge required"}, status_code=400)
    client = _clients.get(client_id)
    if client and _pendente_scaduto(client):
        # Una registrazione mai autorizzata vale 24 ore, e la scadenza si applica QUI, dove
        # serve. Fino alla 0.98.45 i pendenti si toglievano solo all'arrivo di una registrazione
        # nuova (`_sfoltisci_pendenti`): senza altre registrazioni un client restava
        # autorizzabile per sempre, e un link di consenso preparato mesi prima funzionava ancora.
        _clients.pop(client_id, None)
        _save_clients()
        audit({"event": "oauth_register_scaduta", "client_id": client_id})
        client = None
    if not client:
        return None, JSONResponse({"error": "invalid_client"}, status_code=400)
    if redirect_uri not in client["redirect_uris"]:
        return None, JSONResponse({"error": "invalid_redirect_uri"}, status_code=400)

    return {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": code_challenge_method,
        "response_type": response_type,
        "client_name": str(client.get("client_name", "unknown")),
    }, None


# I sei parametri OAuth che il consenso legge e ripropone. Un elenco CHIUSO: ciò che il client
# scrive in più (`resource`, `scope`) non si ripropone e non si porta in giro.
_CAMPI_DEL_CONSENSO = ("client_id", "redirect_uri", "state", "code_challenge",
                       "code_challenge_method", "response_type")


def _verso_il_login(params: Any) -> Response:
    """Il rimando al login, col ritorno a `/authorize`.

    Fino al 13/12/2026 il ritorno era l'URL della richiesta com'era arrivato. Con la scoperta per
    percorso un client manda in `resource` l'indirizzo del connettore, che contiene il segreto
    del gateway (e ci sono client che mettono lo stesso indirizzo in `scope`): sarebbe finito
    nella query del login, nel campo nascosto della sua pagina, nella cronologia del browser.
    Quindi il ritorno si RICOSTRUISCE: i sei parametri che il consenso legge, e al posto di
    `resource` il solo nome del servizio, se è uno vero. Niente di ciò che il client ha scritto
    altrove viaggia. È un percorso relativo: l'origine non serve, e il login la controlla.

    `quote(safe="")` è essenziale: il ritorno ha i suoi `&`, e senza codifica sarebbero letti
    come parametri di /admin/login e PERSI (al rientro: «PKCE S256 required»)."""
    campi = [(k, str(params[k])) for k in _CAMPI_DEL_CONSENSO if k in params]
    servizio = _servizio_proposto(params)
    if servizio:
        campi.append((_CAMPO_SERVIZIO, servizio))
    ritorno = "/authorize" + (f"?{urlencode(campi)}" if campi else "")
    return RedirectResponse(f"/admin/login?next={quote(ritorno, safe='')}", status_code=303)


def _nomina_un_altro(client_id: str, proposto: str) -> bool:
    """Il connettore è già legato a un servizio e la richiesta ne nomina un ALTRO. Non c'è niente
    da autorizzare: la scheda non si sposta, e un client che nomina un servizio al consenso lo
    rinomina allo scambio (RFC 8707), dove riceverebbe `invalid_target`. Offrire «Autorizza»
    porterebbe il proprietario in un vicolo cieco: tutto a posto sulla pagina, e un connettore
    che non si collega mai (rilievo di chi ha riletto il codice, 13/12/2026)."""
    legato = servizio_del_client(client_id)
    return bool(legato) and bool(proposto) and proposto != legato


def _concessioni() -> list[tuple[str, str]]:
    """Tutte le coppie (servizio, livello) che si possono concedere, nell'ordine della pagina."""
    return [(s, liv) for s in _servizi() for liv in permessi.livelli_di(s)]


def _scelta_servizio(client_id: str, proposto: str, verificato: bool = False) -> str:
    """Il pezzo di pagina che dice per quale servizio vale il permesso e che cosa concede.

    Un connettore già legato non offre scelta, qualunque servizio nomini: vince la scheda, e se
    nomina un altro servizio la pagina lo dice. Uno nuovo sceglie UNA riga, e NIENTE è già
    segnato: né il permesso più largo né il più stretto devono passare per distrazione (scelta
    del proprietario, 04/12/2026).

    Quali righe: se la richiesta nomina un servizio, SOLO le sue (12/12/2026: collegando
    l'archivio la pagina offriva anche i notebook). Per un altro servizio si collega un altro
    connettore, col suo indirizzo. Se non ne nomina nessuno, tutte, un gruppo per servizio: i
    servizi dietro il gateway sono quanti ne dice la configurazione, non due."""
    servizio, permesso = servizio_del_client(client_id), permesso_del_client(client_id)
    altrove = (f'<div class="flash err">La richiesta è per il servizio «{html.escape(proposto)}», '
               f"ma questo connettore è già legato al servizio «{html.escape(servizio)}», e un "
               "connettore vale per un servizio solo. Qui non c'è niente da autorizzare: per "
               f"«{html.escape(proposto)}» collega un connettore nuovo, col suo indirizzo.</div>"
               if _nomina_un_altro(client_id, proposto) else "")
    if servizio and permesso:
        return (f'<input type="hidden" name="concessione" value="{html.escape(servizio)}:'
                f'{html.escape(permesso)}"><div class="row stack"><label>che cosa concedi</label>'
                f'<input type="text" value="{html.escape(_concedi(servizio, permesso))}" '
                f"readonly></div>{altrove}")
    if altrove:                 # legato a metà e nomina un altro: nessuna riga da scegliere
        return altrove
    solo = servizio or proposto
    coppie = [(s, liv) for s, liv in _concessioni() if not solo or s == solo]
    if not coppie:
        return ('<div class="flash err">Dietro questo gateway non c\'è nessun servizio: '
                "non c'è niente da concedere.</div>")
    voci, gruppo = [], ""
    for s, liv in coppie:
        if not solo and s != gruppo:
            gruppo = s
            voci.append(f'<div class="gruppo">{html.escape(s)}</div>')
        voci.append('<div class="row stack"><label class="scelta"><input type="radio" '
                    f'name="concessione" value="{html.escape(s)}:{html.escape(liv)}" required> '
                    f"{html.escape(_concedi(s, liv))}</label></div>")
    # «Punta» solo quando il gateway l'ha visto nell'indirizzo, segreto compreso; un nome che
    # arriva da solo (dopo il login, o in un link scritto a mano) è ciò che l'applicazione dice.
    chi_lo_dice = (f"Questo connettore punta al servizio «{html.escape(proposto)}»: l'indirizzo "
                   "che l'applicazione ha mandato è quello di un tuo connettore." if verificato
                   else f"L'applicazione nomina il servizio «{html.escape(proposto)}».")
    punta = (f'<p class="nota">{chi_lo_dice} Per un altro servizio si collega un altro '
             "connettore, col suo indirizzo.</p>" if proposto and not servizio else "")
    return ('<div class="row stack"><label>che cosa concedi (una riga sola; non si cambia dopo: '
            "per un altro permesso si collega un altro connettore)</label></div>"
            f'{punta}{altrove}{"".join(voci)}')


def _consent_page(email: str, p: dict[str, str], manca_conferma: bool = False,
                  proposto: str = "", errore: str = "", verificato: bool = False) -> Response:
    """Schermata di consenso (H8): l'admin approva ESPLICITAMENTE l'app prima che
    il code venga emesso. Servita dal gateway → riusa `_layout` di admin.py per la
    CSP-con-nonce e il token CSRF (che `_layout` inietta d'ufficio in ogni <form>).
    """
    from .admin import _csrf_token, _layout  # import qui: evita circular + heavy deps
    _vista_dal_proprietario(p["client_id"])

    # I parametri OAuth vanno riproposti nel POST come hidden. Sono TUTTI
    # client-controlled (client_name arriva dalla DCR, state/redirect dal client):
    # html.escape su ognuno o si apre una XSS stored (es. via client_name).
    fields = "".join(
        f'<input type="hidden" name="{k}" value="{html.escape(p[k])}">'
        for k in _CAMPI_DEL_CONSENSO
    )
    # Il servizio nominato deve arrivare al POST, e alla pagina se si ridisegna: lì `resource`
    # non c'è, e non deve esserci (porta il segreto). Viaggia il NOME, già passato dall'elenco.
    if proposto in _servizi():
        fields += f'<input type="hidden" name="{_CAMPO_SERVIZIO}" value="{html.escape(proposto)}">'
    dove, tipo = _destinazione(p["redirect_uri"])
    avviso = ""
    if tipo in _DA_CONFERMARE:
        avviso = (
            f'<div class="flash err">{"Manca la conferma qui sotto. " if manca_conferma else ""}'
            "Questa destinazione non è fra quelle note. Autorizza solo se il collegamento "
            "l'hai appena avviato tu da quest'app: chi ti manda un link di consenso già "
            "pronto riceverebbe l'accesso al tuo archivio e ai tuoi notebook.</div>"
            '<div class="row"><label><input type="checkbox" name="conferma_destinazione" '
            f'value="1" required> Ho avviato io il collegamento verso {html.escape(dove)}'
            "</label></div>")
    body = f"""
<header>
  <h1>vps1777 <em>consenso</em></h1>
  <div class="who">{html.escape(email)}</div>
</header>
<form method="POST" action="/authorize">
  {fields}
  <section>
    <div class="kicker">richiesta di accesso</div>
    <p>L'applicazione <strong>{html.escape(p["client_name"])}</strong> (il nome lo
       dichiara lei, non è verificato) chiede di collegarsi a questo gateway per tuo
       conto. Il permesso arriva a <strong>{html.escape(dove)}</strong>: {_SPIEGA[tipo]}{_CHI_L_HA_AVVIATO if tipo == "nota" else ""}</p>
    {avviso}
    <div class="row stack"><label>redirect_uri</label><input type="text" value="{html.escape(p["redirect_uri"])}" readonly></div>
    {f'<div class="flash err">{html.escape(errore)}</div>' if errore else ""}
    {_scelta_servizio(p["client_id"], proposto, verificato)}
    <div class="toolbar">
      {"" if _nomina_un_altro(p["client_id"], proposto) else
       '<button type="submit" name="decision" value="allow" class="primary">Autorizza</button>'}
      <button type="submit" name="decision" value="deny">Rifiuta</button>
    </div>
  </section>
</form>
"""
    # csrf=... → _layout inietta <input name="csrf"> in OGNI form + CSP con nonce.
    return _lascia_tornare(_layout("consenso", body, csrf=_csrf_token(email)), p)


def _lascia_tornare(resp: Response, p: dict[str, str]) -> Response:
    # `form-action 'self'` (la CSP di _layout, giusta per l'admin) blocca in
    # Chrome ANCHE il redirect che segue il submit: il 302 del POST /authorize
    # verso redirect_uri muore in silenzio e «Autorizza» non fa nulla — l'unico
    # segno è in console. Si allarga all'ORIGIN del redirect_uri GIÀ validato
    # contro i client registrati (mai un jolly), solo su questa pagina.
    # Trovato al collaudo su macchina vergine (27/08): primo esercizio
    # end-to-end della consent (H8) con un client OAuth reale.
    o = urlsplit(p["redirect_uri"])
    csp = resp.headers.get("Content-Security-Policy", "")
    if o.scheme and o.netloc and "form-action 'self'" in csp:
        resp.headers["Content-Security-Policy"] = csp.replace(
            "form-action 'self'", f"form-action 'self' {o.scheme}://{o.netloc}", 1)
    return resp


async def authorize(request: Request) -> Response:
    """
    OAuth Authorization Endpoint (browser-facing).

    GET  → valida i parametri, richiede il login admin, poi mostra la CONSENT
           PAGE. Non emette più il code al volo: serve un'approvazione esplicita.
    POST → l'admin ha premuto Autorizza/Rifiuta. Con CSRF valido e parametri
           ri-validati: Autorizza emette il code, Rifiuta redirige con
           error=access_denied (OAuth 2.0 §4.1.2.1).

    Il round-trip di claude.ai completa: il client apre GET /authorize nel
    browser → login → consent → l'utente preme Autorizza (UN passaggio in più) →
    POST → redirect a redirect_uri con ?code=.
    """
    if request.method == "POST":
        return await _authorize_decide(request)

    params, err = _validate_authorize_params(request.query_params)
    if err is not None or params is None:
        return err or JSONResponse({"error": "invalid_request"}, status_code=400)
    # Verifica admin cookie (se già loggato)
    from .admin import verify_admin_cookie  # import qui per evitare circular
    email = verify_admin_cookie(request)
    if not email:
        return _verso_il_login(request.query_params)

    # La misura si scrive QUI, quando il proprietario è già dentro: prima del login chiunque
    # abbia registrato un client potrebbe far crescere l'audit a colpi di GET. `service` è il
    # servizio nominato (un nome dell'elenco, o vuoto). Chi è passato dal login arriva senza
    # `resource` e senza `scope` (vedi `_verso_il_login`): di lui resta il nome del servizio.
    proposto = _servizio_proposto(request.query_params)
    chiede = _che_cosa_chiede(request.query_params)
    audit({"event": "oauth_authorize_richiesta", "client_id": params["client_id"],
           "resource": chiede["resource"], "scope": chiede["scope"],
           "scope_altri": chiede["scope_altri"], "scope_indirizzi": chiede["scope_indirizzi"],
           "service": proposto})
    return _consent_page(email, params, proposto=proposto,
                         verificato=_segreto_in_resource_torna(request.query_params))


async def _modulo_o_niente(request: Request) -> Any:
    """Il modulo di un POST senza sessione. I parametri del consenso al POST stanno lì, non nella
    query: il ritorno dal login si ricostruisce da lì (stesso elenco chiuso), così il giro
    riprende dalla pagina invece di perdersi. Un modulo illeggibile vale come vuoto.

    Chi manda questo POST può essere chiunque (non c'è ancora una sessione). Il corpo si legge
    entro il tetto generale del gateway (`BodyCapASGI`, lo stesso di `/token`: `/authorize` non
    ne ha uno suo più stretto), e ciò che ne esce è solo un rimando costruito dall'elenco chiuso."""
    try:
        return await request.form()
    except Exception:  # noqa: BLE001 — il parser dei form solleva tipi suoi; qui conta solo che non c'è niente da riportare
        return {}


def _il_telefono(request: Request, form: Any, email: str, params: dict[str, str], proposto: str,
                 servizio: str, permesso: str) -> tuple[Response | None, str]:
    """Con la conferma su Telegram accesa «Autorizza» non basta: serve anche il telefono (H28). Torna
    ciò che torna `accesso.connettore`. Il sì è legato a chi riceve, dove, e che cosa: client, indirizzo di
    ritorno, `state`, sfida PKCE, servizio e permesso. Cambiarne uno chiede un sì nuovo."""
    from . import accesso  # import qui: evita circular
    concessione = [params[k] for k in ("client_id", "redirect_uri", "state", "code_challenge")]
    dove, tipo = _destinazione(params["redirect_uri"])
    pagina, come = accesso.connettore(
        request, form, email,
        campi={**{k: params[k] for k in _CAMPI_DEL_CONSENSO}, "decision": "allow", _CAMPO_SERVIZIO: proposto,
               "concessione": f"{servizio}:{permesso}",
               "conferma_destinazione": str(form.get("conferma_destinazione", ""))},
        dettagli=[("il permesso va a", dove),
                  *([("⚠️ attenzione", "questa destinazione non è fra quelle note: conferma solo se il "
                      "collegamento l'hai appena avviato tu")] if tipo in _DA_CONFERMARE else []),
                  ("servizio", servizio), ("potrà", permessi.dice(servizio, permesso)),
                  ("nome dichiarato, non verificato", params["client_name"])],
        legame=hashlib.sha256(json.dumps([*concessione, servizio, permesso]).encode()).hexdigest())
    return (None if pagina is None else _lascia_tornare(pagina, params)), come


def _emetti_il_codice(params: dict[str, str], email: str, servizio: str, permesso: str,
                      come: str) -> Response:
    """Il consenso è dato: il codice nasce qui, e solo qui, dopo tutti i controlli di `_authorize_decide`."""
    redirect_uri, state = params["redirect_uri"], params["state"]
    sep = "&" if "?" in redirect_uri else "?"
    dove, tipo = _destinazione(redirect_uri)
    client = _clients.get(params["client_id"]) or {}
    if client.pop("pendente", None):
        client["autorizzato_il"] = int(time.time())
        client.pop("da", None)
        client.pop("vista", None)
        _save_clients()
    # Un consenso dato per sbaglio si vede solo se qualcuno lo dice: l'avviso arriva su
    # Telegram (il bot preleva la coda) con chi e dove, e dove revocarlo.
    base = get_settings().gateway_public_base.rstrip("/")
    notifiche.accoda("oauth", (
        f"🔐 Nuovo connettore autorizzato.\nVerso: {dove} ({_SPIEGA[tipo].rstrip('.')})\n"
        f"Servizio «{servizio}», permesso: {permesso}\nNome dichiarato, non verificato: «{params['client_name']}»\n"
        f"Se non sei stato tu, revocalo da {base}/admin/connettori"))
    adesso = int(time.time())
    for vecchio in [c for c, v in _codes.items() if v["expires_at"] < adesso]:
        del _codes[vecchio]      # i codici mai scambiati non restano in memoria oltre la scadenza
    code = pysecrets.token_urlsafe(32)
    _codes[code] = {
        "client_id": params["client_id"],
        "redirect_uri": redirect_uri,
        "sub": email,
        "servizio": servizio,
        "permesso": permesso,
        "code_challenge": params["code_challenge"],
        "expires_at": int(time.time()) + 300,
    }
    audit({"event": "oauth_code_issued", "client_id": params["client_id"], "sub": email,
           "redirect_host": dove, "destinazione": tipo, "service": servizio,
           "permesso": permesso, "come": come})
    return RedirectResponse(
        f"{redirect_uri}{sep}code={code}&state={quote(state, safe='')}", status_code=302)


async def _authorize_decide(request: Request) -> Response:
    """POST della consent page: emette il code su Autorizza, access_denied su Rifiuta."""
    from .admin import _verify_csrf, verify_admin_cookie  # import qui: evita circular

    # Il cookie admin può essere scaduto tra il GET (consent) e questo POST:
    # ri-verificalo, o si emetterebbe un code senza sessione valida.
    email = verify_admin_cookie(request)
    if not email:
        return _verso_il_login(await _modulo_o_niente(request))

    form = await request.form()

    # CSRF: stesso token firmato di admin.py (_csrf_token/_verify_csrf). Un form
    # ostile cross-origin non può leggerlo né forgiarlo (non ha la chiave) → il
    # POST fallisce anche se il cookie arrivasse. NON redirige a redirect_uri: la
    # richiesta non è fidata, si ferma qui.
    if not _verify_csrf(form, email):
        audit({"event": "oauth_consent_csrf_fail", "sub": email})
        return JSONResponse({"error": "invalid_request", "reason": "csrf"}, status_code=403)

    # Ri-valida i parametri PRIMA di qualsiasi redirect: così non si redirige mai
    # verso un redirect_uri non registrato (open-redirect), nemmeno sul Rifiuta.
    params, err = _validate_authorize_params(form)
    if err is not None or params is None:
        return err or JSONResponse({"error": "invalid_request"}, status_code=400)

    redirect_uri = params["redirect_uri"]
    state = params["state"]
    # `state` è opaco e scelto dal client: va url-encoded, o un '&'/'#' al suo
    # interno spezzerebbe la query di redirect.
    sep = "&" if "?" in redirect_uri else "?"

    dove, tipo = _destinazione(redirect_uri)
    if str(form.get("decision", "")) != "allow":
        # Rifiuto esplicito (o decision assente) → access_denied per spec OAuth.
        audit({"event": "oauth_consent_denied", "client_id": params["client_id"], "sub": email,
               "redirect_host": dove, "destinazione": tipo})
        return RedirectResponse(
            f"{redirect_uri}{sep}error=access_denied&state={quote(state, safe='')}",
            status_code=302,
        )

    # Verso una destinazione non nota serve la casella spuntata (H84): si ricontrolla qui,
    # perché `required` nel modulo lo fa solo il browser.
    if tipo in _DA_CONFERMARE and str(form.get("conferma_destinazione", "")) != "1":
        audit({"event": "oauth_consent_unconfirmed", "client_id": params["client_id"],
               "sub": email, "redirect_host": dove, "destinazione": tipo})
        return _consent_page(email, params, manca_conferma=True,
                             proposto=_servizio_proposto(form))

    # Legato a un servizio e la richiesta ne nomina un altro: la pagina non offre «Autorizza», e
    # un POST scritto a mano riceve la stessa pagina (vedi `_nomina_un_altro`).
    proposto = _servizio_proposto(form)
    if _nomina_un_altro(params["client_id"], proposto):
        audit({"event": "oauth_consent_servizio", "client_id": params["client_id"], "sub": email,
               "reason": "altro_servizio"})
        return _consent_page(email, params, proposto=proposto)

    # Per quale servizio e con quale permesso: si ricontrolla qui contro l'elenco vero (il modulo
    # lo sceglie il browser, e un POST si scrive anche a mano) e contro il legame che il client
    # ha già.
    servizio, _, permesso = str(form.get("concessione", "")).partition(":")
    legato, ha = servizio_del_client(params["client_id"]), permesso_del_client(params["client_id"])
    valida = (servizio, permesso) in _concessioni()
    altro = bool(legato) and (legato != servizio or (bool(ha) and ha != permesso))
    # Il servizio nominato, per un connettore non ancora legato: la riga scelta deve essere sua.
    # È un controllo di COERENZA fra la pagina mostrata e ciò che torna, non una difesa: questo
    # POST lo manda solo il proprietario, con la sua sessione, e il campo lo può cambiare lui.
    # Ciò che difende resta la scheda del client più il proxy.
    fuori = bool(proposto) and not legato and servizio != proposto
    if not valida or altro or fuori:
        audit({"event": "oauth_consent_servizio", "client_id": params["client_id"], "sub": email,
               "reason": ("non_valido" if not valida else "altro_servizio" if altro
                          else "fuori_dal_nominato")})
        return _consent_page(
            email, params, proposto=proposto,
            errore=("Questo connettore ha già un servizio e un permesso, e non si spostano: "
                    "per un'altra concessione collega un connettore nuovo." if valida and altro
                    else f"Questo connettore punta al servizio «{proposto}»: scegli una riga "
                         "di quel servizio." if valida and fuori
                    else "Scegli che cosa concedi: una riga."))

    attesa, come = _il_telefono(request, form, email, params, proposto, servizio, permesso)
    if attesa is not None:
        return attesa

    return _emetti_il_codice(params, email, servizio, permesso, come)


# ───── connettori: elenco e revoca (/admin/connettori) ─────

def elenco_connettori() -> list[dict[str, Any]]:
    """I client registrati, dal più recente: nome dichiarato, dove va il permesso,
    quando è stato registrato e autorizzato. L'id si mostra per intero: serve alla revoca,
    e non è un segreto (il client è pubblico, `token_endpoint_auth_method: none`)."""
    out = []
    for cid, c in _clients.items():
        uris = c.get("redirect_uris") or [""]
        dove, tipo = _destinazione(str(uris[0]))
        out.append({"client_id": cid, "nome": str(c.get("client_name", "unknown")),
                    "dove": dove, "tipo": tipo,
                    "registrato": int(c.get("registered_at", 0) or 0),
                    "autorizzato": int(c.get("autorizzato_il", 0) or 0),
                    "pendente": bool(c.get("pendente")),
                    "servizio": servizio_del_client(cid),
                    "permesso": permesso_del_client(cid),
                    "servizio_esiste": servizio_del_client(cid) in _servizi(),
                    "legato_come": str(c.get("legato_come", "")),
                    "legato_il": int(c.get("legato_il", 0) or 0)})
    return sorted(out, key=lambda x: x["registrato"], reverse=True)


def client_registrato(client_id: str) -> bool:
    """Il connettore esiste ancora? Lo chiede il proxy a ogni chiamata (04/12/2026): un gettone
    d'accesso porta in `aud` il client per cui è stato emesso, e se quel client è stato revocato
    il gettone non vale più, anche se non è scaduto. Senza nome non è di nessuno.

    ⚠️ Regge perché il gateway è UN processo solo: `_clients` in memoria è la stessa per chi
    registra, per chi revoca e per chi controlla. Con più processi questo controllo diventa
    sbagliato in silenzio (un client appena registrato in uno, rifiutato dall'altro): quel
    giorno l'elenco va riletto dal file quando cambia, come fa `RevocationList` del pannello."""
    return bool(client_id) and client_id in _clients


def revoca_client(client_id: str, by: str) -> bool | None:
    """Toglie il client: da qui il refresh si rifiuta (`invalid_client`) e il proxy rifiuta
    anche i gettoni d'accesso già emessi (`client_registrato`). Fino alla 0.98.41 quelli
    restavano buoni fino alla scadenza (`OAUTH_ACCESS_TOKEN_LIFETIME`, 15 min): il pannello
    diceva «revocato» di un connettore che lavorava ancora.

    None = non c'era · True = tolto e SALVATO · False = tolto dalla memoria ma non salvato su
    disco: al prossimo riavvio il connettore tornerebbe. Prima rispondeva True comunque (prova B,
    23/11/2026), e il pannello diceva «revocato» di una revoca che non sarebbe sopravvissuta."""
    c = _clients.pop(client_id, None)
    if c is None:
        return None
    salvata = _save_clients()
    dove, tipo = _destinazione(str((c.get("redirect_uris") or [""])[0]))
    audit({"event": "oauth_client_revoked", "client_id": client_id, "by": by,
           "redirect_host": dove, "destinazione": tipo, "salvata": salvata})
    return salvata


# ───── token ─────

async def token(request: Request) -> Response:
    if not _TOKEN_LIMIT.allow(_ip(request), time.time()):
        return JSONResponse({"error": "rate_limited"}, status_code=429)
    try:
        form = await request.form()
    except Exception:  # noqa: BLE001 — il parser dei form solleva tipi suoi (multipart rotto,
        # corpo troncato, client che chiude): per chi chiama sono tutti la stessa richiesta non valida
        return JSONResponse({"error": "invalid_request"}, status_code=400)

    grant_type = form.get("grant_type", "")
    if grant_type == "authorization_code":
        return _grant_code(form)
    if grant_type == "refresh_token":
        return _grant_refresh(form)
    return JSONResponse({"error": "unsupported_grant_type"}, status_code=400)


def _altro_servizio(form: Any, client_id: str, servizio: str) -> bool:
    """`resource` nomina un servizio DIVERSO da quello per cui vale il connettore? Allora il
    gettone non si emette: `invalid_target` (RFC 8707), senza ripetere ciò che è arrivato.

    Si guarda solo quando `resource` nomina un servizio vero. Chi manda la radice, un altro
    indirizzo o niente passa come prima: così rinnovano i connettori collegati quando il
    gateway pubblicava solo il documento della radice. Il legame non lo dà `resource` (lo dà
    la scheda del client, e lo fa rispettare il proxy): qui si rifiuta una richiesta che si
    contraddice, non si concede niente a una che torna. Chi chiama, a questo punto, ha già
    presentato un codice con la sua prova o un refresh valido: la riga di audit non la può
    scrivere un anonimo.

    Che cosa costa il rifiuto, nei due casi: allo scambio il codice è già consumato (si toglie
    per primo, come per ogni altro errore dello scambio), e il client riparte dal consenso; al
    rinnovo il controllo sta PRIMA della rotazione, e il refresh resta buono."""
    chiesto = _servizio_in_resource(form)
    if not chiesto or chiesto == servizio:
        return False
    audit({"event": "oauth_token_altro_servizio", "client_id": client_id, "service": servizio})
    return True


def _grant_code(form: Any) -> Response:
    """Lo scambio del codice di autorizzazione (con PKCE) per la prima coppia di token."""
    s = get_settings()
    code = str(form.get("code", ""))
    client_id = str(form.get("client_id", ""))
    redirect_uri = str(form.get("redirect_uri", ""))
    code_verifier = str(form.get("code_verifier", ""))

    ctx = _codes.pop(code, None)
    if not ctx:
        return JSONResponse({"error": "invalid_grant"}, status_code=400)
    if client_id not in _clients:   # revocato fra il consenso e lo scambio
        return JSONResponse({"error": "invalid_client"}, status_code=400)
    if ctx["expires_at"] < int(time.time()):
        return JSONResponse({"error": "invalid_grant", "reason": "expired"}, status_code=400)
    if ctx["client_id"] != client_id or ctx["redirect_uri"] != redirect_uri:
        return JSONResponse({"error": "invalid_grant", "reason": "mismatch"}, status_code=400)

    # PKCE check — constant-time (H32). Il code_verifier è il segreto che il
    # client presenta al posto di un client_secret; confrontarlo con un `!=`
    # a corto-circuito trapelerebbe via timing la lunghezza del prefisso
    # corretto dell'hash atteso. hmac.compare_digest confronta in tempo
    # costante (entrambi ASCII base64url).
    # In byte: `compare_digest` su due `str` solleva TypeError se una non è ASCII, e il verifier
    # arriva dal form senza controlli (un 500 al posto di un 400, prova B del 23/11/2026).
    expected = _b64url_sha256(code_verifier)
    if not hmac.compare_digest(expected.encode("utf-8", "surrogatepass"),
                               str(ctx["code_challenge"]).encode("utf-8", "surrogatepass")):
        return JSONResponse({"error": "invalid_grant", "reason": "pkce"}, status_code=400)

    # Il gettone è chiesto per un altro servizio? (vedi `_altro_servizio`)
    if _altro_servizio(form, client_id, str(ctx.get("servizio", ""))):
        return JSONResponse({"error": "invalid_target"}, status_code=400)

    # Il legame col servizio si scrive QUI, a scambio riuscito, non al clic su «Autorizza»: un
    # consenso il cui codice non viene mai scambiato non lascia niente nella scheda.
    esito = _lega(client_id, str(ctx.get("servizio", "")), str(ctx.get("permesso", "")),
                  "consenso")
    if esito == "non_salvato":
        return JSONResponse({"error": "temporarily_unavailable"}, status_code=503)
    if esito not in ("gia", "legato"):      # nel frattempo legato a un altro, o servizio tolto
        audit({"event": "oauth_consent_servizio", "client_id": client_id, "sub": ctx["sub"],
               "reason": "altro_servizio" if esito == "diverso" else "non_valido"})
        return JSONResponse({"error": "invalid_grant", "reason": "service"}, status_code=400)

    access = issue(
        typ="access", sub=ctx["sub"], aud=client_id,
        ttl=s.oauth_access_token_lifetime,
    )
    refresh_jti = pysecrets.token_urlsafe(16)
    refresh = issue(
        typ="refresh", sub=ctx["sub"], aud=client_id,
        ttl=s.oauth_refresh_token_lifetime,
        extra={"jti": refresh_jti, "fam": pysecrets.token_urlsafe(12)},
    )
    # con la stessa misura di /authorize: qui il client è riconosciuto e il codice è buono,
    # quindi la riga non la può scrivere chi non si è autenticato
    chiede = _che_cosa_chiede(form)
    audit({"event": "oauth_access_issued", "sub": ctx["sub"], "client_id": client_id,
           "resource": chiede["resource"], "scope": chiede["scope"],
           "scope_altri": chiede["scope_altri"], "scope_indirizzi": chiede["scope_indirizzi"]})
    return JSONResponse({
        "access_token": access,
        "token_type": "Bearer",
        "expires_in": s.oauth_access_token_lifetime,
        "refresh_token": refresh,
    })


def _grant_refresh(form: Any) -> Response:
    """Il rinnovo: verifica il refresh, lo ruota e riconosce il riuso."""
    s = get_settings()
    rt = str(form.get("refresh_token", ""))
    client_id = str(form.get("client_id", ""))
    if client_id not in _clients:
        # revocato da /admin/connettori: il refresh muore qui, e con lui il connettore
        # `/token` è anonimo e questo `client_id` non è fra i nostri: è testo di chi chiama
        # (può essere un refresh token messo nel campo sbagliato). Nell'audit va quanto è lungo.
        audit({"event": "oauth_refresh_revoked_client",
               "client_id": f"<sconosciuto, {len(client_id)} caratteri>"})
        return JSONResponse({"error": "invalid_client"}, status_code=400)
    try:
        claims = verify(rt, expected_typ="refresh", expected_aud=client_id)
    except JWTError:
        return JSONResponse({"error": "invalid_grant"}, status_code=400)
    jti = claims.get("jti", "")
    if float(claims.get("iat") or 0) < _refresh_non_prima_di:
        audit({"event": "oauth_refresh_reuse", "client_id": client_id, "jti": jti,
               "reason": "prima_della_soglia"})
        return JSONResponse({"error": "invalid_grant", "reason": "revoked"}, status_code=400)
    fam = str(claims.get("fam") or "")
    if fam and fam in _famiglie_revocate:
        audit({"event": "oauth_refresh_reuse", "client_id": client_id, "jti": jti,
               "reason": "famiglia_revocata"})
        return JSONResponse({"error": "invalid_grant", "reason": "revoked"}, status_code=400)
    if jti in _revoked_refresh:
        # REUSE DETECTION (OAuth 2.1 BCP): un refresh già ruotato/revocato
        # ripresentato = segnale di furto → rifiuta, REVOCA LA FAMIGLIA e logga.
        audit({"event": "oauth_refresh_reuse", "client_id": client_id, "jti": jti,
               "reason": "famiglia_revocata" if fam else "riuso"})
        if fam:
            _famiglie_revocate.add(fam)
            _scade_fam[fam] = time.time() + _vita_refresh()
            _save_revoked()      # se non si scrive resta in memoria, e l'audit lo dice
        # il proprietario lo deve sapere: o un refresh è stato copiato, o un client ha
        # riprovato dopo una risposta persa. In tutti e due i casi il connettore va
        # ricollegato (una nuova autorizzazione): la catena di prima non vale più.
        nome = _nome_client((_clients.get(client_id) or {}).get("client_name"))
        notifiche.accoda("oauth_refresh_riuso",
                         f"⚠️ Un connettore ({nome}) ha ripresentato un refresh token già "
                         "usato: l'ho rifiutato e ho chiuso quella sessione del connettore, "
                         "che va ricollegato. Se non te lo aspetti, revocalo del tutto in "
                         "/admin/connettori.")
        return JSONResponse({"error": "invalid_grant", "reason": "revoked"}, status_code=400)
    if not (servizio_del_client(client_id) and permesso_del_client(client_id)):
        # Un connettore rimasto senza servizio o senza permesso (collegato prima della tappa 1 e
        # senza una storia con un servizio solo): i gettoni che rinnovasse il proxy li rifiuterebbe tutti, e per
        # il client un 404 vuol dire «indirizzo sbagliato», non «riautorizza». `invalid_grant`
        # invece lo fa ripartire dall'autorizzazione: il proprietario arriva alla pagina di
        # consenso, sceglie il servizio, e allo scambio il connettore si lega. NON è un riuso:
        # la famiglia non si revoca e l'allarme del gettone rubato non parte. Sta DOPO i
        # controlli sul riuso, che fin qui leggono soltanto: un refresh già ruotato ripresentato
        # resta un segnale di furto anche per un connettore senza servizio.
        audit({"event": "oauth_refresh_senza_servizio", "client_id": client_id, "jti": jti})
        return JSONResponse({"error": "invalid_grant", "reason": "service"}, status_code=400)
    # PRIMA della rotazione: un rinnovo chiesto per un altro servizio non consuma il refresh.
    if _altro_servizio(form, client_id, servizio_del_client(client_id)):
        return JSONResponse({"error": "invalid_target"}, status_code=400)
    sub = claims.get("sub", "")
    # ROTAZIONE: revoca (durevolmente) il refresh appena usato ed emettine uno
    # nuovo. Così un token rubato ha vita corta e il riuso si rileva.
    _revoked_refresh.add(jti)
    _scade_jti[jti] = float(claims.get("exp") or time.time() + _vita_refresh())
    if not _save_revoked():
        # La revoca non è su disco: se emettessi il refresh nuovo, dopo un riavvio quello appena
        # usato tornerebbe valido, e un refresh copiato con lui. Senza scrittura niente
        # rotazione: il client tiene il suo refresh e riprova (l'errore è già nell'audit).
        _revoked_refresh.discard(jti)
        _scade_jti.pop(jti, None)
        return JSONResponse({"error": "temporarily_unavailable"}, status_code=503)
    access = issue(typ="access", sub=sub, aud=client_id, ttl=s.oauth_access_token_lifetime)
    new_jti = pysecrets.token_urlsafe(16)
    # la famiglia segue la catena; un refresh di prima del 21/11 non ne ha una: nasce qui
    new_refresh = issue(typ="refresh", sub=sub, aud=client_id,
                        ttl=s.oauth_refresh_token_lifetime,
                        extra={"jti": new_jti, "fam": fam or pysecrets.token_urlsafe(12)})
    chiede = _che_cosa_chiede(form)
    audit({"event": "oauth_refresh_rotated", "sub": sub, "client_id": client_id,
           "resource": chiede["resource"], "scope": chiede["scope"],
           "scope_altri": chiede["scope_altri"], "scope_indirizzi": chiede["scope_indirizzi"]})
    return JSONResponse({
        "access_token": access,
        "token_type": "Bearer",
        "expires_in": s.oauth_access_token_lifetime,
        "refresh_token": new_refresh,
    })


def _b64url_sha256(s: str) -> str:
    import base64
    digest = hashlib.sha256(s.encode("utf-8", "surrogatepass")).digest()   # un non ASCII, anche un surrogato solitario, dà un hash diverso, non un'eccezione
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
