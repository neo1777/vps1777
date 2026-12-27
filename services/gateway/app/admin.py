"""
Pannello admin — /admin/{login,logout,setup,nlm,archive,update,secrets,audit,salute,
connettori,accesso,temi}: le rotte vere stanno in routes.py, e le schede in `_layout`.

Tutto dietro `admin_cookie` (JWT typ=admin) settato dopo bcrypt verify.

`/admin/nlm` è il punto chiave: GET = form upload, POST = inoltra il tar.gz del
profilo NotebookLM (`profiles/default/`) a nb1777-mcp sul canale interno
(`/internal/nlm/profile`, H6): il gateway non tocca i cookie, li valida e li
installa nb1777-mcp (nlm_profile.py), senza riavvii.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import hashlib
import hmac
import html
import json
import os
import re
import logging
import secrets as pysecrets
import shutil
import sqlite3
import time
import zipfile
from collections.abc import Iterator
from contextlib import AsyncExitStack
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import admin_core, archive_indexer, coda_indice, coda_ingest, nlm_client, ratelimit
from .admin_core import safe_next_url
from .miniapp_core import version_gt

from urllib.parse import quote, quote_plus

import httpx
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from .audit import TRAFFICO, audit, audit_health, leggi_recenti
from .jwt_helpers import JWTError, issue, verify
from .risposte import RispostaChiusa
from .security import verify_admin_password
from .settings import get_settings

log = logging.getLogger(__name__)


ADMIN_COOKIE = "vps1777_admin"


# ───── revoke-list della sessione admin (H20) ─────
# Il cookie admin è un JWT verificato stateless: finché la firma regge e `exp`
# non è passato, VALE. Il logout cancellava il cookie NEL BROWSER e basta → un
# token rubato restava buono fino a 8h anche dopo che l'admin aveva fatto logout.
# Ora ogni token porta un `jti` (jwt_helpers.issue) e il logout lo mette in una
# revoke-list persistente: la revoca è reale e sopravvive ai restart.
# Stessa filosofia dei refresh OAuth (oauth.py → oauth_revoked.json), stessa dir
# dati; la logica pura sta in admin_core.py (stdlib-only, testabile).

_admin_revoked: admin_core.RevocationList | None = None


def _revocations() -> admin_core.RevocationList:
    """Singleton lazy: le settings non sono disponibili all'import."""
    global _admin_revoked
    if _admin_revoked is None:
        path = Path(get_settings().audit_log_path).parent / "admin_revoked.json"
        _admin_revoked = admin_core.RevocationList(
            path, avvisa=lambda motivo: audit({"event": "admin_revoked_unreadable", "error": motivo}))
        _chiudi_se_la_password_e_cambiata(_admin_revoked, path.with_name("admin_password_vista.json"))
    return _admin_revoked


# ───── cookie helpers ─────

def _chiudi_se_la_password_e_cambiata(revoche: admin_core.RevocationList, visto: Path) -> None:
    """All'avvio: la password è quella dell'ultima volta? Se no, tutte le sessioni di prima si
    chiudono con la soglia delle revoche, che è la chiusura che NON torna indietro.

    L'impronta nel cookie (`pw`) da sola lascia un caso aperto (rilievo di chi ha riletto la
    cura): se l'hash di prima viene RIMESSO entro le 8 ore, da un rollback o da un ripristino, la
    sessione di prima tornerebbe buona, ed è proprio il cookie per cui la password era stata
    cambiata. Con la soglia alzata al cambio, resta chiusa. La rotazione riavvia il gateway
    (`tools/rotate-secret.sh`), quindi il cambio si vede qui.

    Il file accanto alle revoche tiene l'impronta dell'ultima password vista (un HMAC troncato,
    non l'hash). La prima volta non c'è niente da confrontare: si scrive e basta.
    NON chiude i connettori (i loro gettoni non dipendono dalla password: si revocano da
    `/admin/connettori`) né la mini app (che entra con Telegram)."""
    adesso = _impronta_password()
    try:
        prima = str(json.loads(visto.read_text(encoding="utf-8")).get("impronta") or "")
    except (OSError, ValueError, AttributeError):
        prima = ""          # mai visto, o illeggibile: non c'è un «prima» con cui confrontare
    if prima == adesso:
        return
    if prima:
        salvata = revoche.chiudi_tutte()
        audit({"event": "admin_sessions_closed", "reason": "password_changed", "persisted": salvata})
        if not salvata:
            # La soglia vale in memoria ma non è sul disco: al prossimo riavvio non ci sarebbe.
            # NON si segna la password come vista, così il prossimo avvio riprova a chiudere
            # (rilievo di chi ha riletto: scrivendola comunque, il caso dell'hash rimesso si
            # riapriva in silenzio).
            return
    _scrivi_json(visto, {"impronta": adesso}, modo=0o600)


def _impronta_password() -> str:
    """Un'impronta della password di ADESSO, scritta in ogni sessione del pannello (04/12/2026).

    Cambiare la password non chiudeva le sessioni già aperte: chi era dentro (anche con un
    cookie rubato, che è la ragione per cui la si cambia) restava dentro fino a 8 ore. Le
    chiudeva solo la rotazione della chiave di firma, che stacca anche tutti i connettori.
    Ora la sessione porta l'impronta dell'hash con cui è nata, e vale finché quell'hash è
    quello in uso: comunque la password venga cambiata (lo script di rotazione, il file a
    mano, un ripristino), le sessioni di prima cadono.

    È un HMAC con la chiave di firma, troncato: nel cookie non entra niente da cui risalire
    all'hash. Senza hash configurato l'impronta esiste lo stesso, ma lì non entra nessuno."""
    s = get_settings()
    chiave = str(s.effective_signing_secret or "").encode("utf-8")
    hash_in_uso = str(s.effective_pwd_hash or "").encode("utf-8")
    return hmac.new(chiave, b"sessione-admin\x1f" + hash_in_uso, hashlib.sha256).hexdigest()[:32]


def _admin_claims(request: Request) -> dict | None:
    """Claims del cookie admin se valido, non revocato e dell'admin. Altrimenti None."""
    tok = request.cookies.get(ADMIN_COOKIE)
    if not tok:
        return None
    try:
        claims = verify(tok, expected_typ="admin", expected_aud="admin")
    except JWTError:
        return None
    email = claims.get("sub", "").lower()
    s = get_settings()
    if email != s.admin_email:
        return None
    # Un token SENZA jti non è revocabile (non sapremmo cosa mettere in lista):
    # rifiutalo invece di fidartene. In pratica succede una volta sola, ai cookie
    # emessi prima di questo fix → un re-login, non un bug.
    jti = str(claims.get("jti") or "")
    revoche = _revocations()
    if not jti or revoche.is_revoked(jti) or revoche.prima_della_soglia(claims.get("iat")):
        return None
    # La sessione è nata con QUESTA password? Una sessione senza impronta è di prima di questa
    # cura: un nuovo login, una volta, come fu per i cookie senza `jti`.
    if not hmac.compare_digest(str(claims.get("pw") or "").encode("utf-8", "surrogatepass"),
                               _impronta_password().encode("utf-8", "surrogatepass")):
        return None
    _sessione_ora.set(jti)
    return claims


def verify_admin_cookie(request: Request) -> str | None:
    """Ritorna l'email se cookie valido, None altrimenti."""
    claims = _admin_claims(request)
    if claims is None:
        return None
    return str(claims.get("sub", "")).lower()


def _set_admin_cookie(response: Response, email: str) -> None:
    s = get_settings()
    tok = issue(
        typ="admin", sub=email, aud="admin",
        ttl=s.oauth_admin_cookie_lifetime,
        extra={"pw": _impronta_password()},
    )
    response.set_cookie(
        ADMIN_COOKIE, tok,
        max_age=s.oauth_admin_cookie_lifetime,
        httponly=True,
        # `Secure` solo se siamo davvero su HTTPS (PUBLIC_BASE https): un cookie
        # Secure NON viene salvato dal browser su origine http, quindi su un
        # accesso HTTP (es. pannello onboarding su :8080 prima del Funnel) il
        # login andrebbe a vuoto. In produzione PUBLIC_BASE è https → Secure on.
        secure=s.gateway_public_base.startswith("https://"),
        samesite="lax",
        # path="/" e NON "/admin": il flusso OAuth dopo il login va a /authorize
        # (fuori da /admin); con path=/admin il browser non manderebbe lì il
        # cookie → /authorize non vede la sessione → loop di login.
        path="/",
    )


def _clear_admin_cookie(response: Response) -> None:
    response.delete_cookie(ADMIN_COOKIE, path="/")


# ───── CSRF (synchronizer token firmato, legato alla sessione) ─────
# Difesa in profondità sopra a samesite=lax: un token imprevedibile e firmato,
# embeddato in ogni form e verificato su ogni POST. Un form ostile cross-origin
# non può leggerlo né forgiarlo (non ha la chiave di firma) → la POST fallisce
# anche se il cookie arrivasse. La verifica è CENTRALIZZATA in _require_admin:
# ogni POST admin — anche uno aggiunto in futuro — è protetto d'ufficio, senza
# doverselo ricordare handler per handler.
_CSRF_TTL_FALLBACK = 8 * 3600


# La sessione della richiesta in corso (il `jti` del suo cookie): la scrive `_admin_claims`, la legge il token CSRF.
# Il token diceva solo DI CHI è: uno preso da una sessione chiusa valeva ancora in quella dopo.
_sessione_ora: contextvars.ContextVar[str] = contextvars.ContextVar("sessione_admin", default="")


def _csrf_token(email: str) -> str:
    s = get_settings()
    return issue(typ="csrf", sub=email, aud="csrf",
                 ttl=s.oauth_admin_cookie_lifetime or _CSRF_TTL_FALLBACK, extra={"sid": _sessione_ora.get()})


def _verify_csrf(form, email: str) -> bool:
    tok = str(form.get("csrf", ""))
    if not tok:
        return False
    try:
        claims = verify(tok, expected_typ="csrf", expected_aud="csrf")
    except JWTError:
        return False
    return claims.get("sub", "").lower() == email and claims.get("sid") == _sessione_ora.get()


async def _require_admin(request: Request) -> tuple[str | None, Response | None]:
    """Gate admin di ogni pagina. Sui POST verifica ANCHE il token CSRF."""
    email = verify_admin_cookie(request)
    if not email:
        return None, RedirectResponse("/admin/login", status_code=302)
    if request.method == "POST":
        form = await request.form()  # cache-ata: l'handler la rilegge a costo zero
        if not _verify_csrf(form, email):
            audit({"event": "admin_csrf_fail", "email": email, "path": request.url.path})
            return None, _layout(
                "errore",
                '<section><div class="kicker">sicurezza</div><p>Token CSRF mancante o '
                'non valido. Ricarica la pagina e riprova.</p></section>',
                flash="Richiesta rifiutata (protezione CSRF)", flash_kind="err",
            )
    return email, None


# ───── rate-limit login per-IP (difesa in profondità sopra la password forte) ─────
# In-memory, best-effort: dopo _LOGIN_MAX fallimenti da un IP entro _LOGIN_WINDOW,
# l'IP è bloccato per _LOGIN_LOCKOUT. Non è l'unica difesa (la password è forte per
# policy), ma ferma il brute-force da singola sorgente. Si azzera al restart.
_LOGIN_FAILS: dict[str, list[float]] = {}
_LOGIN_LOCK: dict[str, float] = {}
_LOGIN_WINDOW = 300.0
_LOGIN_MAX = 5
_LOGIN_LOCKOUT = 900.0
# Il conto si tiene per `ratelimit.chiave(ip)`: l'indirizzo per IPv4, la rete /64 per IPv6. Fino al
# 20/12/2026 era l'indirizzo esatto, e con IPv6 chi ha un /64 cambiava indirizzo a ogni tentativo: il
# blocco non scattava mai (prima campagna di ricerca alla cieca). Gli altri limiti contavano già così.
# E bcrypt (rounds 12, decine di millisecondi di CPU) gira fuori dal ciclo, in un thread, al più due
# alla volta: dentro il ciclo, una raffica di tentativi con l'email giusta fermava tutto il gateway.
_BCRYPT_POSTI = asyncio.Semaphore(2)
_BCRYPT_POSTO_NOTO = asyncio.Semaphore(1)       # per i browser già entrati (`_browser_noto`)
# Fuori dal ciclo, il controllo del blocco e il conto dell'errore non sono più uno di seguito
# all'altro: venti tentativi in parallelo passavano tutti il controllo mentre i primi aspettavano il
# posto (rilettura di Sagoma, 20/12/2026). Quindi si contano anche i tentativi IN VOLO per sorgente, e
# il blocco si riguarda dopo aver preso il posto. E la coda ha un tetto: oltre, «riprova fra poco»
# senza bcrypt, invece di tenere aperte connessioni senza limite.
_BCRYPT_ATTESE_MAX = 10
_bcrypt_attese = 0
_IN_VOLO: dict[str, int] = {}


# Quanti accessi si guardano insieme, e quanti da una sorgente sola. Il posto si prende PRIMA di guardare l'email, e
# dietro un rifiuto c'è lo stesso lavoro con qualunque email: chi ci mette di più con quella giusta la rivela.
# Chi aspetta tiene aperta una connessione, e quelle sono cento per tutti: per questo i posti sono pochi.
_LOGIN_POSTI = 10
_LOGIN_POSTI_PER_SORGENTE = 2
_LOGIN_RIFIUTO_DOPO_S = 0.5
_login_dentro: dict[str, int] = {}

# I posti sono pochi, e chi ha molti indirizzi li può tenere pieni. Un browser che è già entrato una volta ne ha due
# suoi, e un conto suo dei tentativi sbagliati: si riconosce da un cookie firmato, che non apre niente (la password
# serve lo stesso) e dice solo «sono già entrato da qui».
BROWSER_COOKIE = "vps1777_browser"
BROWSER_S = 180 * 86400
_NOTO = "browser:"
_LOGIN_POSTI_NOTI = 2


def _browser_noto(request: Request) -> str:
    """L'identificativo del browser già entrato, o "" se non lo è (o il cookie non è firmato da noi)."""
    try:
        c = verify(request.cookies.get(BROWSER_COOKIE, ""), expected_typ="browser", expected_aud="browser")
    except JWTError:
        return ""
    # Cade con la password e con «chiudi tutte le sessioni», come la sessione: chi era entrato con una password rubata
    # non deve restare un browser conosciuto dopo che è stata cambiata.
    stessa = hmac.compare_digest(str(c.get("pw") or "").encode("utf-8", "surrogatepass"),
                                 _impronta_password().encode("utf-8", "surrogatepass"))
    if c.get("sub") != get_settings().admin_email or not stessa or _revocations().prima_della_soglia(c.get("iat")):
        return ""
    return str(c.get("jti") or "")


@contextlib.contextmanager
def _posto_al_login(chi: str) -> "Iterator[bool]":
    noto = chi.startswith(_NOTO)
    dentro = sum(n for k, n in _login_dentro.items() if k.startswith(_NOTO) == noto)
    if (dentro >= (_LOGIN_POSTI_NOTI if noto else _LOGIN_POSTI)
            # fra i noti uno a testa: da solo, un browser non deve poter chiudere fuori l'altro
            or _login_dentro.get(chi, 0) >= (1 if noto else _LOGIN_POSTI_PER_SORGENTE)):
        yield False
        return
    _login_dentro[chi] = _login_dentro.get(chi, 0) + 1
    try:
        yield True
    finally:
        _login_dentro[chi] -= 1
        if not _login_dentro[chi]:
            del _login_dentro[chi]


def _errori_recenti(chi: str) -> int:
    now = time.time()
    return sum(1 for t in _LOGIN_FAILS.get(chi, []) if now - t < _LOGIN_WINDOW)


async def _verifica_password(chi: str, password: str) -> str:
    """«ok», «no», «bloccato» (la sorgente ha già esaurito i tentativi, contando quelli in corso) o
    «occupato» (troppe verifiche in attesa). bcrypt gira solo per «ok» e «no»."""
    global _bcrypt_attese
    if _login_lock_remaining(chi) > 0:
        return "bloccato"
    noto = chi.startswith(_NOTO)
    if not noto and _bcrypt_attese >= _BCRYPT_ATTESE_MAX:
        return "occupato"
    if _errori_recenti(chi) + _IN_VOLO.get(chi, 0) >= _LOGIN_MAX:
        # non conta un errore: la password non è stata nemmeno guardata, e i tentativi già in corso
        # della stessa sorgente conteranno il loro
        return "bloccato"
    _bcrypt_attese += not noto
    _IN_VOLO[chi] = _IN_VOLO.get(chi, 0) + 1
    try:
        async with _BCRYPT_POSTO_NOTO if noto else _BCRYPT_POSTI:
            if _login_lock_remaining(chi) > 0:
                return "bloccato"
            ok = await asyncio.to_thread(verify_admin_password, password)
            return "ok" if ok else "no"
    finally:
        _bcrypt_attese -= not noto
        _IN_VOLO[chi] -= 1
        if not _IN_VOLO[chi]:
            del _IN_VOLO[chi]


def _client_ip(request: Request) -> str:
    # uvicorn gira con proxy_headers=True → request.client.host è già l'IP reale
    # dietro l'ingress; fallback su X-Forwarded-For.
    if request.client and request.client.host:
        return request.client.host
    return (request.headers.get("x-forwarded-for", "") or "?").split(",")[0].strip()


def _login_lock_remaining(ip: str) -> float:
    return max(0.0, _LOGIN_LOCK.get(ip, 0.0) - time.time())


_LOGIN_MAX_IP = 10_000       # tetto alle voci in memoria: oltre, si tolgono le più vecchie


def _login_pota(now: float) -> None:
    """Toglie i blocchi scaduti e i tentativi fuori finestra: senza, restava una voce per ogni
    IP che aveva sbagliato una volta, fino al riavvio."""
    for ip in [k for k, fino in _LOGIN_LOCK.items() if fino <= now]:
        del _LOGIN_LOCK[ip]
    for ip in [k for k, v in _LOGIN_FAILS.items() if not v or now - v[-1] >= _LOGIN_WINDOW]:
        del _LOGIN_FAILS[ip]
    for mappa in (_LOGIN_FAILS, _LOGIN_LOCK):
        while len(mappa) >= _LOGIN_MAX_IP:
            del mappa[next(iter(mappa))]


def _login_record_fail(ip: str) -> None:
    now = time.time()
    _login_pota(now)
    fails = [t for t in _LOGIN_FAILS.get(ip, []) if now - t < _LOGIN_WINDOW]
    fails.append(now)
    if len(fails) >= _LOGIN_MAX:
        _LOGIN_LOCK[ip] = now + _LOGIN_LOCKOUT
        _LOGIN_FAILS.pop(ip, None)
    else:
        _LOGIN_FAILS[ip] = fails


def _login_record_ok(ip: str) -> None:
    _LOGIN_FAILS.pop(ip, None)
    _LOGIN_LOCK.pop(ip, None)


# ───── HTML template minimale ─────
# Font di sistema (niente CDN esterno): la CSP resta senza origini esterne. Il
# CSS ha già i fallback (Georgia / ui-monospace / system-ui).

# Timbro 1777: dark profondo, accent corallo, Fraunces display + JetBrains mono.
_CSS = """
<style>
:root{
  --bg:#0c0d10;--bg-card:#15161a;--bg-soft:#101116;
  --fg:#e8e6e1;--muted:#8a8a90;--faint:#5c5c63;
  --accent:#d97757;--accent-dim:#b35f44;
  --ok:#5eb87a;--warn:#d4a35e;--err:#c47158;
  --line:#262629;--line-soft:#1d1d20;
  --mono:'JetBrains Mono',ui-monospace,monospace;
  --display:'Fraunces',Georgia,serif;
  --sans:system-ui,-apple-system,'Segoe UI',sans-serif;
}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:var(--sans);background:
  radial-gradient(1100px 500px at 80% -10%,rgba(217,119,87,.07),transparent 60%),var(--bg);
  color:var(--fg);line-height:1.6;padding:48px 24px;max-width:780px;margin:0 auto;
  -webkit-font-smoothing:antialiased}
header{margin-bottom:34px;padding-bottom:20px;border-bottom:1px solid var(--line)}
h1{font-family:var(--display);font-weight:500;font-size:30px;letter-spacing:.01em}
h1 em{color:var(--accent);font-style:normal;font-weight:600}
h2{font-family:var(--display);font-weight:500;font-size:19px;margin:0 0 14px}
.who{color:var(--muted);font-size:13px;margin-top:8px;font-family:var(--mono)}
.kicker{color:var(--faint);font-size:11px;text-transform:uppercase;letter-spacing:.14em;margin-bottom:16px;font-family:var(--mono)}
section{background:var(--bg-card);border:1px solid var(--line);padding:24px;border-radius:10px;margin-bottom:22px}
p{color:var(--fg)}
form .row{display:grid;grid-template-columns:160px 1fr;gap:18px;align-items:center;margin-bottom:16px}
form .row.stack{grid-template-columns:1fr;gap:8px}
form .gruppo{color:var(--faint);font-size:11px;text-transform:uppercase;letter-spacing:.14em;font-family:var(--mono);margin:20px 0 10px;padding-top:14px;border-top:1px solid var(--line-soft)}
form p.nota{color:var(--muted);font-size:13px;line-height:1.55;margin:0 0 14px;padding-left:12px;border-left:2px solid var(--accent-dim)}
label.scelta{display:flex;gap:12px;align-items:flex-start;color:var(--fg);font-size:14px;line-height:1.5;padding:12px 14px;border:1px solid var(--line);border-radius:7px;background:var(--bg-soft);cursor:pointer}
label.scelta:hover{border-color:var(--accent-dim)}
label.scelta input{margin-top:4px;accent-color:var(--accent);flex:none}
label{color:var(--muted);font-size:13px}
input[type=email],input[type=password],input[type=text],input[type=file],textarea{
  background:var(--bg-soft);color:var(--fg);border:1px solid var(--line);padding:11px 13px;
  border-radius:7px;font-family:var(--mono);font-size:13px;width:100%}
input:focus,textarea:focus{outline:none;border-color:var(--accent);box-shadow:0 0 0 3px rgba(217,119,87,.12)}
/* I segreti del setup sono campi di TESTO per il browser (il gestore delle password di Chrome
   proponeva di salvare la chiave come password del sito, 20/12/2026), mascherati qui. */
.segreto{-webkit-text-security:disc}
.hint{color:var(--faint);font-size:12px;margin-top:4px}
.hint a{color:var(--accent-dim)}
.toolbar{display:flex;gap:10px;margin-top:20px;flex-wrap:wrap;align-items:center}
button,.btn{background:var(--bg-soft);color:var(--fg);border:1px solid var(--line);padding:9px 16px;
  border-radius:7px;cursor:pointer;text-decoration:none;font-size:13px;font-family:var(--sans);transition:.15s}
button.primary,.btn.primary{background:var(--accent);color:#15161a;border-color:var(--accent);font-weight:500}
button.primary:hover,.btn.primary:hover{background:var(--accent-dim)}
button:hover,.btn:hover{border-color:var(--accent)}
.flash{padding:12px 16px;border-radius:7px;margin-bottom:20px;font-size:13px}
.flash.ok{background:rgba(94,184,122,.1);border:1px solid var(--ok);color:var(--ok)}
.flash.err{background:rgba(196,113,88,.12);border:1px solid var(--err);color:var(--err)}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:8px;vertical-align:middle;box-shadow:0 0 8px currentColor}
.dot.ok{background:var(--ok);color:var(--ok)}.dot.warn{background:var(--warn);color:var(--warn)}
.dot.err{background:var(--err);color:var(--err)}.dot.off{background:var(--faint);color:transparent;box-shadow:none}
pre,code{font-family:var(--mono);font-size:12px}
code{color:var(--accent-dim);background:var(--bg-soft);padding:1px 6px;border-radius:4px}
pre{background:var(--bg-soft);padding:13px 15px;border-radius:7px;overflow-x:auto;margin:10px 0;border:1px solid var(--line-soft);color:var(--fg)}
pre code{background:none;padding:0;color:var(--fg)}
ol{margin-left:20px}ol li{margin-bottom:12px}
ul{margin-left:18px}ul li{margin-bottom:7px;color:var(--muted)}
nav.tabs{display:flex;gap:2px;margin-bottom:28px;border-bottom:1px solid var(--line);flex-wrap:wrap}
nav.tabs a{padding:9px 16px;color:var(--muted);text-decoration:none;font-size:13px;border-bottom:2px solid transparent;margin-bottom:-1px}
nav.tabs a:hover{color:var(--fg)}
nav.tabs a.active{color:var(--fg);border-color:var(--accent)}
nav.tabs form.logout{margin-left:auto;display:flex;align-items:center;padding-bottom:6px}
nav.tabs form.logout button{padding:6px 13px;font-size:12px}
.status-grid{display:grid;gap:12px;margin-bottom:8px}
.status-row{display:flex;align-items:center;gap:10px;padding:13px 16px;background:var(--bg-soft);border:1px solid var(--line-soft);border-radius:8px}
.status-row .lbl{font-weight:500}.status-row .val{color:var(--muted);font-size:12px;margin-left:auto;font-family:var(--mono)}
/* le tabelle larghe scorrono nel proprio riquadro invece di sfondarlo
   (misurato su /admin/archive col primo archivio vero: 8 colonne piene
   uscivano dal bordo del pannello — collaudo vergine, 27/08/2026) */
.tblwrap{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{color:var(--faint);text-align:left;font-family:var(--mono);font-size:11px;text-transform:uppercase;letter-spacing:.08em;padding:6px 10px 8px;border-bottom:1px solid var(--line)}
td{padding:8px 10px;border-bottom:1px solid var(--line-soft);vertical-align:top}
td.top-labels{color:var(--muted);font-size:11.5px;max-width:240px}
td.senso{min-width:220px}
td.senso form{margin-top:6px}
button.danger{border-color:var(--err);color:var(--err)}
button.danger:hover{background:rgba(196,113,88,.12);border-color:var(--err)}
.audit-event{padding:7px 0;border-bottom:1px solid var(--line-soft);font-family:var(--mono);font-size:11px;display:flex;gap:14px}
.audit-event .ts{color:var(--faint);min-width:170px}.audit-event .ev{color:var(--accent-dim);min-width:180px}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0 12px}.chips a{font-family:var(--mono);font-size:11px;padding:3px 8px;border:1px solid var(--line-soft);border-radius:4px;color:var(--muted);text-decoration:none}.chips a.on{color:var(--accent);border-color:var(--accent-dim)}
.md h3{font-size:13px;margin:12px 0 6px}.md p,.md li{font-size:13px;line-height:1.5}.md ul{padding-left:18px;margin:4px 0}.md code{font-family:var(--mono);font-size:12px}
.foot{color:var(--faint);font-size:11px;text-align:center;margin-top:40px;font-family:var(--mono);letter-spacing:.04em}
</style>
"""


def _layout(title: str, body: str, current: str = "", flash: str = "",
            flash_kind: str = "ok", csrf: str = "") -> HTMLResponse:
    tabs = ""
    if current:
        items = [
            ("setup", "Setup"),
            ("salute", "Salute"),
            ("nlm", "NotebookLM"),
            ("archive", "Archive"),
            ("update", "Update"),
            ("secrets", "Secrets"),
            ("connettori", "Connettori"),
            ("accesso", "Accesso"),
            ("temi", "Temi"),
            ("audit", "Audit"),
        ]
        rendered = "".join(
            f'<a href="/admin/{k}" class="{"active" if current==k else ""}">{label}</a>'
            for k, label in items
        )
        # Logout: form POST col token CSRF, reso QUI e non dentro le pagine.
        # Prima stava ANNIDATO dentro il <form> di upload di /admin/nlm e
        # /admin/archive — e un <form> dentro un <form> il parser HTML lo BUTTA
        # VIA: il bottone «Logout» finiva a submittare il form esterno (l'upload).
        # Nel layout è sempre top-level, porta il suo csrf (ora /admin/logout è
        # dietro _require_admin) ed è presente su OGNI pagina admin.
        logout_form = ""
        if csrf:
            logout_form = (
                '<form method="POST" action="/admin/logout" class="logout">'
                f'<input type="hidden" name="csrf" value="{html.escape(csrf)}">'
                '<button type="submit">Logout</button></form>'
            )
        tabs = f'<nav class="tabs">{rendered}{logout_form}</nav>'
    flash_html = ""
    if flash:
        # Il tipo arriva anche da `?kind=` (lo scrivono i redirect delle pagine): qui, nel punto
        # unico, vale solo «ok» o «err». Prima entrava com'era nell'attributo `class`, e un link
        # costruito apposta chiudeva il div e apriva un <form> suo, che si portava via il campo
        # csrf della pagina (giro di revisione del 21/11).
        tipo = "err" if flash_kind == "err" else "ok"
        flash_html = f'<div class="flash {tipo}">{html.escape(flash)}</div>'
    # Banner "sessione NON cifrata" (H10): se il gateway non è dietro HTTPS
    # (PUBLIC_BASE non https → è attivo il fallback GATEWAY_BIND=0.0.0.0 su
    # http://IP:8080, o si è ancora in setup), l'operatore DEVE saperlo — sta
    # mandando la password su un canale in chiaro. Il fallback è comodo per non
    # restare chiusi fuori, ma è temporaneo: appena il Funnel è su, va richiuso.
    if not get_settings().gateway_public_base.startswith("https://"):
        flash_html = (
            '<div class="flash err">⚠ <b>Sessione NON cifrata</b> — questo gateway '
            'non è dietro HTTPS (fallback su http). Va bene per il setup, ma non '
            'esporlo così: attiva il Funnel/HTTPS e chiudi l\'accesso in chiaro.</div>'
            + flash_html
        )
    # CSP stretta con nonce: gli script inline (es. polling della card update)
    # portano il nonce; niente 'unsafe-inline' per gli script, niente origini
    # esterne (i Google Fonts sono stati tolti → fallback di sistema).
    nonce = pysecrets.token_urlsafe(16)
    body = body.replace("<script>", f'<script nonce="{nonce}">')
    # inietta il token CSRF in OGNI form (così un nuovo form è protetto senza
    # doverci pensare). Il login (pre-auth) chiama _layout senza csrf → nessun
    # campo, coerente: /admin/login non è dietro _require_admin.
    if csrf:
        _field = f'<input type="hidden" name="csrf" value="{html.escape(csrf)}">'
        body = re.sub(r'(<form\b[^>]*>)', lambda m: m.group(1) + _field, body)
    out = f"""<!DOCTYPE html><html lang="it"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>vps1777 · {html.escape(title)}</title>
{_CSS}
</head><body>
{tabs}{flash_html}{body}
<div class="foot">vps1777 · gateway · v{html.escape(os.environ.get("VPS1777_VERSION", "dev"))}
 · tag {html.escape(os.environ.get("VPS1777_TAG", "dev"))}</div>
</body></html>"""
    resp = HTMLResponse(out)
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        f"script-src 'self' 'nonce-{nonce}'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'"
    )
    resp.headers["X-Frame-Options"] = "DENY"
    return resp


# ───── /admin root ─────

async def admin_root(request: Request) -> Response:
    email, redirect = await _require_admin(request)
    if redirect:
        return redirect
    return RedirectResponse("/admin/setup", status_code=302)


# ───── /admin/login ─────

async def login(request: Request) -> Response:
    if request.method == "GET":
        next_url = request.query_params.get("next", "/admin/")
        body = f"""
<header>
  <h1>vps1777 <em>admin</em></h1>
  <div class="who">login</div>
</header>
<form method="POST" action="/admin/login">
  <input type="hidden" name="next" value="{html.escape(next_url)}">
  <section>
    <div class="kicker">accedi</div>
    <div class="row"><label>email</label><input type="email" name="email" required autofocus autocomplete="off"></div>
    <div class="row"><label>password</label><input type="password" name="password" required></div>
    <div class="toolbar"><button type="submit" class="primary">Entra</button></div>
  </section>
</form>
"""
        return _layout("login", body)

    # POST
    form = await request.form()
    email = str(form.get("email", "")).strip().lower()
    password = str(form.get("password", ""))
    next_url = str(form.get("next", "/admin/"))
    s = get_settings()
    ip = _client_ip(request)
    noto = _browser_noto(request)
    # IPv6: la rete /64, non l'indirizzo. Un indirizzo che non è un indirizzo non diventa un browser noto.
    chi = _NOTO + noto if noto else ratelimit.chiave(ip).removeprefix(_NOTO)

    if _login_lock_remaining(chi) > 0:
        # già bloccata: si risponde subito, con qualunque email, senza tenere aperta la connessione
        return _login_bloccato(chi, ip)
    arrivo = time.monotonic()
    with _posto_al_login(chi) as posto:
        # La password si verifica SEMPRE, anche con un'email sbagliata: stessa coda, stesso conto dei tentativi in
        # corso, stesso blocco. Un'attesa fissa coprirebbe la differenza solo finché la coda di bcrypt è corta.
        esito = await _verifica_password(chi, password) if posto else "occupato"
        if esito == "ok" and not hmac.compare_digest(
                email.encode("utf-8", "surrogatepass"), s.admin_email.encode("utf-8", "surrogatepass")):
            esito = "no"
        if esito == "occupato":
            audit({"event": "admin_login_occupato", "ip": ip})
            r = _layout("login", '<section><div class="kicker">accedi</div><p>Troppi accessi in corso. '
                        'Riprova fra qualche secondo.</p></section>',
                        flash="Accesso momentaneamente occupato", flash_kind="err")
            r.status_code = 503
            return r
        if esito == "no":
            _login_record_fail(chi)
            # NON loggare il valore digitato nel campo email: chi sbaglia campo può
            # averci scritto la PASSWORD. Basta sapere se l'utente esiste (per il
            # triage: raffica su email nota = credential stuffing; su ignota = scan).
            audit({"event": "admin_login_fail", "email_known": email == s.admin_email, "ip": ip})
        if esito != "ok":
            # ASINCRONO: `time.sleep` bloccherebbe l'intero event loop.
            await asyncio.sleep(max(0.0, arrivo + _LOGIN_RIFIUTO_DOPO_S - time.monotonic()))
    if esito == "bloccato":
        return _login_bloccato(chi, ip)
    if esito != "ok":
        return _layout(
            "login",
            f'<form method="POST" action="/admin/login"><input type="hidden" name="next" value="{html.escape(next_url)}"><section><div class="kicker">accedi</div><div class="row"><label>email</label><input type="email" name="email" required value="{html.escape(email)}"></div><div class="row"><label>password</label><input type="password" name="password" required autofocus></div><div class="toolbar"><button type="submit" class="primary">Entra</button></div></section></form>',
            flash="Email o password errati", flash_kind="err",
        )

    _login_record_ok(chi)
    # anti open-redirect (H30): logica pura e TESTATA in admin_core (un bypass di
    # prefisso-vs-origine è già tornato una volta qui — mai più senza test).
    next_url = safe_next_url(next_url, s.gateway_public_base)
    # H28: con la conferma accesa la password da sola non apre niente (accesso.py).
    from . import accesso  # import qui: accesso importa admin
    if accesso.accesa():
        return accesso.chiedi(request, next_url)
    return apri_sessione(request, next_url, "password")


def _login_bloccato(chi: str, ip: str) -> Response:
    # senza un blocco scritto, i tentativi della sorgente sono già tutti in corso: un minuto
    locked = _login_lock_remaining(chi) or 60.0
    audit({"event": "admin_login_locked", "ip": ip})
    return _layout(
        "login",
        '<section><div class="kicker">accedi</div><p>Troppi tentativi falliti. '
        f'Riprova fra {int(locked // 60) + 1} minuti.</p></section>',
        flash="Accesso temporaneamente bloccato per questo IP", flash_kind="err",
    )


def apri_sessione(request: Request, next_url: str, come: str) -> Response:
    """La sessione del pannello, per chi ha già provato chi è. `come`: password, telegram, codice."""
    email = get_settings().admin_email
    # `insecure` (H10): traccia se il login è avvenuto su canale NON cifrato
    # (fallback http). Così un accesso in chiaro lascia un segno nell'audit.
    _https = get_settings().gateway_public_base.startswith("https://")
    audit({"event": "admin_login_ok", "email": email, "ip": _client_ip(request), "insecure": not _https,
           "come": come})
    resp = RedirectResponse(next_url, status_code=302)
    _set_admin_cookie(resp, email)
    resp.set_cookie(BROWSER_COOKIE, issue(typ="browser", sub=email, aud="browser", ttl=BROWSER_S,
                                          extra={"pw": _impronta_password()}), max_age=BROWSER_S,
                    httponly=True, samesite="strict", path="/admin/login", secure=_https)
    return resp


async def logout(request: Request) -> Response:
    """POST /admin/logout — dietro `_require_admin` (quindi CSRF verificato) e con
    REVOCA vera del token, non solo la cancellazione del cookie nel browser.

    Perché dietro CSRF: un logout forzabile cross-origin è un DoS di sessione (ti
    butta fuori a ripetizione) — piccolo, ma è la stessa classe di bug degli altri
    POST admin, e la verifica è già centralizzata in `_require_admin`: passarci
    dentro è gratis. Il bottone è reso da `_layout` come form POST col token CSRF.
    """
    email, redirect = await _require_admin(request)
    if redirect:
        return redirect
    claims = _admin_claims(request) or {}
    jti = str(claims.get("jti") or "")
    # `exp` del token = fin quando ha senso ricordarsi il jti: dopo, la verifica
    # JWT lo rifiuta già da sé e la voce viene potata (la lista non cresce).
    exp = float(claims.get("exp") or (time.time() + get_settings().oauth_admin_cookie_lifetime))
    persisted = _revocations().revoke(jti, exp) if jti else False
    audit({"event": "admin_logout", "email": email, "jti": jti, "persisted": persisted})
    resp = RedirectResponse("/admin/login", status_code=303)
    _clear_admin_cookie(resp)
    return resp


# ───── /admin/nlm — upload del profilo nlm (notebooklm-mcp-cli, dalla 0.7 alla 0.15) ─────
# La CLI nlm (dalla 0.7) salva l'auth come CARTELLA profiles/default/{cookies.json,
# metadata.json} (non più un singolo auth.json). Qui si carica un tar.gz di
# quella cartella.
#
# H6: il gateway NON possiede più quel volume. È l'unico servizio esposto su
# Internet, e teneva in scrittura i cookie di sessione Google. Ora il tar lo
# riceve e lo inoltra a nb1777-mcp — fra i servizi in esercizio, l'unico a montare
# quel volume — che valida e installa. Il gateway non legge né scrive quei cookie: chiede soltanto lo stato.

def _human_bytes(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} GB"


def _nlm_artifacts_html(items: list[dict] | None) -> str:
    """La sezione «artefatti scaricati». Tre stati, non due.

    `None` = nb1777-mcp non risponde: si DICE, non si mostra una lista vuota — che
    si leggerebbe come «non ne hai». È la stessa regola dei tre stati del cruscotto:
    «assenti», «N», «sconosciuto» — mai un silenzioso zero.
    """
    if items is None:
        return ('<section><div class="kicker"><span class="dot warn"></span>'
                'Artefatti: nb1777-mcp non raggiungibile — elenco sconosciuto.</div></section>')
    if not items:
        return ('<section><div class="kicker">Artefatti scaricati: nessuno. '
                'Ne nasce uno ogni volta che chiami <code>studio_download</code>.</div></section>')
    righe = "\n".join(
        f'<li><a href="/admin/nlm/artifact/{quote(i["name"])}">{html.escape(i["name"])}</a>'
        f' <span class="who">{_human_bytes(int(i["bytes"]))} · {html.escape(i["mtime"])}</span></li>'
        for i in items
    )
    return f"""
<section>
  <div class="kicker">artefatti scaricati da NotebookLM ({len(items)})</div>
  <ul>{righe}</ul>
  <div class="who">Stanno sul server, in un volume separato dal profilo Google.
  Il gateway non li possiede: li chiede a nb1777-mcp e te li inoltra.</div>
</section>
"""


async def nlm_artifact(request: Request) -> Response:
    """Scarica UN artefatto. Il gateway inoltra in streaming: non tiene il file in RAM."""
    email, redirect = await _require_admin(request)
    if redirect:
        return redirect

    name = request.path_params.get("name", "")
    # S13 (05/10/2026): prima i pezzi finivano in una lista e poi in un unico `bytes`, cioè
    # un video intero in RAM per ogni download. Ora lo stream da nb1777-mcp resta aperto
    # finché il browser legge, e si chiude alla fine della risposta (o se si interrompe).
    pila = AsyncExitStack()
    try:
        upstream, _client = await pila.enter_async_context(nlm_client.artifact_stream(name))
    except httpx.RequestError as exc:
        await pila.aclose()
        log.warning("admin nlm artifact: nb1777-mcp irraggiungibile (%s)", exc)
        return RedirectResponse(
            "/admin/nlm?msg=nb1777-mcp+non+raggiungibile&kind=err", status_code=303)
    if upstream.status_code != 200:
        await pila.aclose()
        audit({"event": "admin_nlm_artifact_err", "by": email,
               "name": name, "status": upstream.status_code})
        return RedirectResponse(
            "/admin/nlm?msg=Artefatto+non+disponibile&kind=err", status_code=303)
    audit({"event": "admin_nlm_artifact", "by": email, "name": name})

    async def _pezzi():
        try:
            async for pezzo in upstream.aiter_raw():
                yield pezzo
        finally:
            await pila.aclose()     # reggere due chiamate è di AsyncExitStack: la seconda è vuota

    safe = name.replace('"', "").replace("\\", "")
    headers = {"content-disposition": f'attachment; filename="{safe}"'}
    if upstream.headers.get("content-length"):
        headers["content-length"] = upstream.headers["content-length"]
    # la chiusura sta anche sulla risposta: se il browser se ne va prima che `_pezzi` parta,
    # il suo `finally` non gira e lo stream verso nb1777-mcp resterebbe aperto
    return RispostaChiusa(_pezzi(), media_type="application/octet-stream", headers=headers,
                          chiusura=pila.aclose)


async def nlm_view(request: Request) -> Response:
    email, redirect = await _require_admin(request)
    if redirect:
        return redirect

    if request.method == "POST":
        form = await request.form()
        upload = form.get("auth_file")
        if upload is None or not hasattr(upload, "read"):
            return RedirectResponse("/admin/nlm?msg=Nessun+file+caricato&kind=err", status_code=303)
        # un byte oltre il tetto basta a dire «troppo grande», senza portare in RAM il resto
        # `form.get` dà UploadFile | str: qui è un file, garantito dall'`hasattr(…, "read")` sopra
        content = await upload.read(5_000_001)  # type: ignore[union-attr]

        if not content:
            err: str | None = "file vuoto"
        elif len(content) > 5_000_000:
            err = "file troppo grande (>5MB)"
        else:
            # Un tar invalido viene rifiutato da nb1777-mcp SENZA toccare il
            # profilo già buono (staging + swap): un errore non ti scollega.
            n, err = await nlm_client.upload(content)
            if err is None:
                audit({"event": "admin_nlm_upload", "by": email, "files": n})
                msg = f"Profilo nlm caricato ({n} file). NotebookLM attivo alla prossima call."
                return RedirectResponse(f"/admin/nlm?msg={msg.replace(' ', '+')}&kind=ok", status_code=303)

        audit({"event": "admin_nlm_upload_err", "by": email, "error": err})
        return RedirectResponse(
            f"/admin/nlm?msg=Errore:+{str(err).replace(' ', '+')}&kind=err",
            status_code=303,
        )

    # GET — lo stato lo dice nb1777-mcp (il gateway non vede il volume)
    st = await nlm_client.status()
    if st is None:
        status_html = '<div class="kicker"><span class="dot warn"></span>nb1777-mcp non raggiungibile — stato del profilo sconosciuto.</div>'
    elif st.get("ok"):
        status_html = '<div class="kicker"><span class="dot ok"></span>Profilo nlm presente. NotebookLM dovrebbe funzionare.</div>'
    else:
        status_html = '<div class="kicker"><span class="dot warn"></span>Profilo nlm mancante — caricalo per attivare NotebookLM.</div>'

    flash = request.query_params.get("msg", "").replace("+", " ")
    flash_kind = request.query_params.get("kind", "ok")
    artifacts_html = _nlm_artifacts_html(await nlm_client.artifacts())

    body = f"""
<header>
  <h1>vps1777 <em>admin</em> · NotebookLM</h1>
  <div class="who">{html.escape(email)}</div>
</header>
{status_html}
{artifacts_html}
<section>
  <div class="kicker">come ottenere il profilo nlm</div>
  <ol>
    <li>Sul TUO PC, installa <code>nlm</code> (serve <a href="https://astral.sh" target="_blank">uv</a>):
      <pre>uv tool install notebooklm-mcp-cli==0.16.10 --python 3.12</pre>
    </li>
    <li>Login Google (apre il browser):
      <pre>nlm login
nlm notebook list   # verifica</pre>
      Se <code>nlm</code> (dalla 0.15) chiede dove tenere il login, scegli <b>file</b>: quello
      cifrato nel portachiavi del PC («protected») la VPS non lo può aprire. Già cifrato?
      <code>nlm auth storage set file</code>.
    </li>
    <li>Crea un tar.gz del profilo e caricalo qui sotto:
      <pre>cd ~/.notebooklm-mcp-cli
tar czf nlm-profile.tgz profiles/default</pre>
    </li>
  </ol>
</section>

<form method="POST" action="/admin/nlm" enctype="multipart/form-data">
  <section>
    <div class="row"><label>profilo nlm (.tgz)</label><input type="file" name="auth_file" accept=".tgz,.gz,.tar.gz,application/gzip" required></div>
    <div class="toolbar">
      <button type="submit" class="primary">Carica</button>
      <a class="btn" href="/admin/audit">Audit →</a>
    </div>
  </section>
</form>
"""
    return _layout("NotebookLM", body, current="nlm", flash=flash, flash_kind=flash_kind,
                   csrf=_csrf_token(email))


# ───── /admin/archive — upload + indicizzazione sessioni per archive-mcp ─────
# Il gateway monta il volume archive-data:rw. Riceve un .jsonl (sessione Claude
# Code), lo streamma su disco e lo indicizza in-process (archive_indexer, memoria
# costante) in <archive_db_dir>/<nome>.db. archive-mcp lo scopre da solo
# (scan-mode) → cercabile subito, nessun restart, nessun docker.sock.

_ARCHIVE_NAME_RE = re.compile(r"[^a-z0-9_-]+")


def _safe_db_name(raw: str, fallback: str = "archivio") -> str:
    name = _ARCHIVE_NAME_RE.sub("-", (raw or "").strip().lower()).strip("-")
    return name or fallback


def _archive_dbs() -> list[dict]:
    """Scheda (db_info) di ogni archivio nella dir (sidecar `.vec.db` esclusi).
    SINCRONA e cara al primo giro: si chiama con `asyncio.to_thread`. Con lo stato
    dell'indice per senso di ognuno (P13)."""
    s = get_settings()
    cartella = Path(s.archive_db_dir)
    dbs = archive_indexer.list_db_infos(cartella)
    for d in dbs:
        d["indice"] = archive_indexer.stato_indice(cartella / f"{d['name']}.db")
        d["indice"]["lavoro"] = coda_indice.stato(s.onboarding_dir, d["name"])
    return dbs


def _celle_conteggi(d: dict) -> str:
    """Messaggi ed etichette di un archivio; se il DB non si legge lo dice, invece di «0»."""
    if d.get("illeggibile"):
        return (f'<td colspan="2" title="{html.escape(str(d["illeggibile"]))}">'
                'non leggibile adesso</td>')
    return f"<td>{d['rows']}</td><td>{d['labels']}</td>"


def _righe_lavoro_indice(lavoro: dict) -> list[str]:
    """In coda, a che punto, e com'è andata l'ultima volta se è andata male."""
    righe = []
    if lavoro.get("in_coda"):
        righe.append("<strong>in coda</strong>: lo costruisce il giro notturno, a tratti")
    if lavoro.get("esito") == "a metà":
        righe.append(f"a metà: {lavoro.get('messaggi', 0)} messaggi su {lavoro.get('su', '?')}")
    elif lavoro.get("esito") == "esito illeggibile":
        righe.append("com'è andato l'ultimo giro non si legge (permessi, o file rotto)")
    elif lavoro.get("fallite_di_fila"):
        righe.append(html.escape(f"{str(lavoro.get('quando', ''))[:10]}: {lavoro.get('esito')}, "
                                 f"{lavoro['fallite_di_fila']} di fila"))
        righe.append(f'<span class="hint">{html.escape(str(lavoro.get("motivo") or ""))}</span>')
    return righe


def _bottone_indice(nome: str, st: dict) -> str:
    """Mettere in coda (se un indice non c'è o non si può aggiornare) o togliere dalla coda."""
    in_coda = (st.get("lavoro") or {}).get("in_coda")
    da_rifare = (st.get("lavoro") or {}).get("esito") == "da rifare"
    if not in_coda and not da_rifare and st.get("stato") not in ("assente", "senza_registro"):
        return ""
    azione, testo = ("togli", "Togli dalla coda") if in_coda else ("accoda", "Costruisci di notte")
    return ('<form method="POST" action="/admin/archive/indice">'
            f'<input type="hidden" name="db" value="{html.escape(nome)}">'
            f'<button type="submit" name="azione" value="{azione}">{testo}</button></form>')


def _cella_indice(st: dict) -> str:
    """La cella «per senso» di /admin/archive (P13): stato, numeri, e la cura se serve."""
    etichetta = {"allineato": "allineato", "da_aggiornare": "da aggiornare",
                 "assente": "nessun indice", "senza_registro": "senza registro",
                 "illeggibile": "illeggibile"}.get(st.get("stato", ""), st.get("stato", "?"))
    righe = [f"<strong>{html.escape(etichetta)}</strong>"]
    if st.get("messaggi") is not None:
        righe.append(f"{st['messaggi']} indicizzati")
    if st.get("dopo"):
        righe.append(f"{st['dopo']} righe arrivate dopo")
    if st.get("generato"):
        righe.append(f"costruito il {html.escape(str(st['generato'])[:10])}")
    for chiave in ("nota", "cura"):
        if st.get(chiave):
            righe.append(f'<span class="hint">{html.escape(st[chiave])}</span>')
    return "<br>".join(righe + _righe_lavoro_indice(st.get("lavoro") or {}))


def _fmt_size(n: float) -> str:
    """Dimensione leggibile (99.4 MB)."""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def _valid_archive_db(path: Path) -> bool:
    """True se il file è un SQLite con la tabella messages_fts attesa (drop-in)."""
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            conn.execute("SELECT 1 FROM messages_fts LIMIT 1")
            return True
        finally:
            conn.close()
    except sqlite3.Error:
        return False


# S13 (05/10/2026): `index_file` è sincrono e su un archivio grosso dura minuti. Chiamato
# dentro l'handler fermava l'event loop, cioè tutto il gateway: OAuth, proxy MCP, pagine.
# Ora gira in un thread; il lock tiene un'indicizzazione alla volta, come prima di fatto.
_INDICIZZA_LOCK = asyncio.Lock()


# Il consiglio per chi sbatte nel tetto dell'upload. NON «usa la CLI sulla VPS»:
# `vps1777 archive-ingest` passa il file in RAM e dalla /tmp del gateway (una tmpfs
# piccola), e .zip/.pdf li manda a NotebookLM, non all'indexer. Le vie vere sono due:
# spezzare la fonte, o indicizzarla sul PC (l'indexer è solo stdlib) e caricare il .db.
_PER_FONTI_GRANDI = (
    "Per una fonte più grande: spezzala in più file e caricali insieme sullo stesso "
    "nome DB (l'export claude.ai esce già in 5 zip), oppure indicizzala sul tuo PC "
    "con python3 services/gateway/app/archive_indexer.py <file> <nome>.db (solo "
    "stdlib) e carica qui il .db (drop-in, anche lui sotto questo tetto).")


def _copia_upload(fh, tmp: Path) -> None:
    """L'upload nel file temporaneo, a blocchi da 1 MB e col tetto: in un thread (S13)."""
    fh.seek(0)
    written = 0
    with open(tmp, "wb") as w:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            written += len(chunk)
            if written > archive_indexer.MAX_UPLOAD_BYTES:
                raise ValueError(
                    f"upload troppo grande (tetto "
                    f"{archive_indexer.MAX_UPLOAD_BYTES // (1024 * 1024)} MB). "
                    + _PER_FONTI_GRANDI)
            w.write(chunk)


async def _indicizza(path: str, db: str, project: str) -> int:
    async with _INDICIZZA_LOCK:
        return await asyncio.to_thread(archive_indexer.index_file, path, db, project=project)


_STATI_LAVORO = {"in-coda": ("warn", "in coda"), "in-corso": ("warn", "in corso"),
                 "fatto": ("ok", "fatto"), "errore": ("err", "errore")}


def _sezione_caricamenti(lavori: list[dict]) -> str:
    """P16: i lavori della coda d'indicizzazione, dal più recente. Mentre uno è aperto
    la pagina si ricarica da sola ogni 10 secondi."""
    if not lavori:
        return ""
    righe = ""
    for d in lavori:
        classe, parola = _STATI_LAVORO.get(str(d.get("stato")), ("off", str(d.get("stato"))))
        if d.get("stato") == "fatto":
            dettaglio = html.escape(f"{d.get('righe', '?')} record (totale {d.get('totale', '?')})")
        elif d.get("stato") == "errore":
            dettaglio = html.escape(str(d.get("errore") or ""))
        elif d.get("stato") == "in-coda" and d.get("attesa"):
            dettaglio = html.escape(f"aspetta il suo turno: {d['attesa']} sta lavorando sull'archivio")
        elif d.get("stato") == "in-coda" and d.get("fermo"):
            dettaglio = ("nessuno l'ha preso: sull'host guarda "
                         "<code>systemctl status vps1777-ingest.path</code>, oppure "
                         "svuota la coda a mano con <code>vps1777 ingest-coda</code>")
        else:
            dettaglio = ""
        righe += (f"<tr><td>{html.escape(str(d.get('accodato') or d['id'][:15]))}</td>"
                  f"<td>{html.escape(str(d.get('file') or ''))}</td>"
                  f"<td><code>{html.escape(str(d.get('db') or ''))}</code></td>"
                  f'<td><span class="dot {classe}"></span>{html.escape(parola)}</td>'
                  f"<td>{dettaglio}</td></tr>")
    ricarica = ("<script>setTimeout(function(){ location.reload(); }, 10000);</script>"
                if coda_ingest.qualcuno_aperto(lavori) else "")
    return (f'<section><div class="kicker">Caricamenti</div>'
            f'<div class="tblwrap"><table><thead><tr><th>accodato</th><th>file</th>'
            f'<th>DB</th><th>stato</th><th>esito</th></tr></thead><tbody>{righe}</tbody>'
            f'</table></div><p class="hint">L\'indicizzazione gira nel servizio '
            f'<code>ingest</code>, con un tetto di memoria suo: se un file è troppo grande '
            f'muore il lavoro, non il gateway.</p>{ricarica}</section>')


async def archive_view(request: Request) -> Response:
    email, redirect = await _require_admin(request)
    if redirect or email is None:
        return redirect or RedirectResponse("/admin/login", status_code=302)

    s = get_settings()
    db_dir = Path(s.archive_db_dir)
    db_dir.mkdir(parents=True, exist_ok=True)
    if request.method == "POST":
        return await _archive_carica(request, email, s, db_dir)
    return await _archive_pagina(request, email, s)


def _upload_dichiarato_troppo_grande(request: Request, email: str) -> Response | None:
    """Il rifiuto sul `Content-Length` dichiarato, o None se si può leggere il corpo."""
    # 🔴 IL TETTO SI GUARDA PRIMA DI `request.form()`, e la riga sotto è il punto
    #   esatto in cui il danno avviene: `form()` legge il body e Starlette ci
    #   spilla il multipart in `/tmp` (`SpooledTemporaryFile`, rollover a 1 MB).
    #   ⚠️ E `/tmp` NON è il disco: `compose.yaml:43-52` lo monta come **tmpfs**
    #   — il commento lo dice a voce — **senza un `size:` dichiarato**, quindi
    #   vale il default del kernel: metà della RAM.
    # ⇒ MISURATO il 03/08 (71d540e6, voce `2bd05092`, dalla revisione della #88):
    #   la guardia sullo spazio disco introdotta lì è GIUSTA e guarda `db_dir` —
    #   ma un upload da 4 GB, che `MAX_UPLOAD_BYTES` **ammette**, riempie la
    #   tmpfs prima che quella guardia venga mai valutata. *Lo spazio era protetto
    #   dove si scrive il risultato, non dove transita il materiale.*
    # 🛡️ Perché QUESTA cura e non `tmpfs: size=`: quella richiede di sapere quanta
    #   RAM ha la macchina, che da qui non è misurabile e cambia da VPS a VPS.
    #   Questa non dipende né dalla RAM né dalla versione di Starlette: rifiuta
    #   sulla DICHIARAZIONE del client, prima di materializzare un byte.
    # ⚠️ IL PERIMETRO, e la prima versione di questo commento prometteva di più.
    #   `Content-Length` LO DICHIARA IL CLIENT. Questa guardia copre il caso
    #   ONESTO — l'upload troppo grande per errore — e **NON copre quello
    #   malevolo**: chi vuole riempire la tmpfs apposta omette l'header (chunked)
    #   o ci scrive un numero piccolo, e passa di qui senza essere visto.
    #   🔴 Avevo scritto «rete in più sul caso PEGGIORE»: il caso peggiore è
    #     esattamente quello che non copre. *Rilievo di b82df434 sulla PR #94, e
    #     non è sul codice — è sulla riga che ne descrive il perimetro.*
    #   ⭐ E la via che sembrava chiuderlo NON esiste: `Request.form()` espone
    #     `max_part_size`, ma **misurato** (starlette 1.3.1, prova eseguita) NON è
    #     un tetto — una parte da 3 MB passa sia col default da 1 MB sia con 2 MB:
    #     è la dimensione del chunk di parsing, e il nome inganna. *Non dedotto
    #     dalla firma: provato, perché una firma letta non è un comportamento.*
    #   ⇒ Il tetto che regge anche contro un client che mente sta PRIMA del
    #     gateway, nel proxy che conta i byte veri (`request_body max_size` in
    #     Caddy). Voce aperta: copre 1 ingresso su 3 (Caddy sì, cloudflared e
    #     tailscale-serve no) — la stessa forma dei tre installer.
    #   Qui resta ciò che questa riga fa davvero: «non l'ho potuto leggere» ≠ «è
    #   troppo grande», e a valle restano il tetto sul loop e la guardia sul disco.
    _dichiarata = request.headers.get("content-length")
    if _dichiarata is not None:
        try:
            _n = int(_dichiarata)
        except ValueError:
            _n = -1          # header illeggibile: come se mancasse, non un rifiuto
        # Margine per l'overhead del multipart (boundary + campi del form): il
        # file al tetto esatto deve poter passare, o rifiuteremmo un upload che
        # il loop di scrittura accetterebbe.
        _tetto = archive_indexer.MAX_UPLOAD_BYTES + 1024 * 1024
        if _n > _tetto:
            audit({"event": "admin_archive_upload_rifiutato_dichiarato", "by": email,
                   "dichiarati_mb": _n // (1024 * 1024)})
            return RedirectResponse(
                "/admin/archive?msg=" + quote_plus(
                    f"upload rifiutato: dichiarati {_n // (1024 * 1024)} MB, il "
                    f"tetto è {archive_indexer.MAX_UPLOAD_BYTES // (1024 * 1024)} "
                    f"MB. " + _PER_FONTI_GRANDI
                ) + "&kind=err", status_code=303)
    return None


class _Carico:
    """Ciò che vale per tutti i file di UN caricamento: dove vanno e chi li manda."""

    def __init__(self, s: Any, db_dir: Path, db_name: str, project: str, description: str,
                 email: str) -> None:
        self.s, self.db_dir, self.db_name = s, db_dir, db_name
        self.db_path = db_dir / f"{db_name}.db"
        self.project, self.description, self.email = project, description, email


async def _archive_carica(request: Request, email: str, s: Any, db_dir: Path) -> Response:
    """Il POST di /admin/archive: prima il tetto dichiarato, poi un file alla volta."""
    rifiuto = _upload_dichiarato_troppo_grande(request, email)
    if rifiuto is not None:
        return rifiuto
    form = await request.form()
    # Dal 29/08/2026 l'export claude.ai arriva in 5 zip per categoria: il form
    # accetta PIÙ file in un gesto solo, tutti sullo stesso `nome DB`, in
    # ordine — ognuno passa dalle stesse guardie (tetto, spazio) del singolo.
    uploads = [u for u in form.getlist("jsonl_file") if u is not None and hasattr(u, "read")]
    if not uploads:
        return RedirectResponse("/admin/archive?msg=Nessun+file+caricato&kind=err", status_code=303)
    db_name = _safe_db_name(
        str(form.get("db_name") or ""),
        fallback=_safe_db_name(Path(getattr(uploads[0], "filename", "") or "").stem),
    )
    project = str(form.get("project") or "").strip()
    description = str(form.get("description") or "").strip()
    esiti: list[str] = []          # un rigo per file, nell'ordine di arrivo
    accodati = 0                   # P16: i file passati al servizio `ingest`
    c = _Carico(s, db_dir, db_name, project, description, email)
    db_path = c.db_path
    try:
        for upload in uploads:
            esito, in_coda = await _archive_un_file(upload, c)
            esiti.append(esito)
            accodati += in_coda
        if accodati:
            # la descrizione la scrive il lavoro, dopo l'indicizzazione: il DB
            # può non esistere ancora
            msg = (f"{' · '.join(esiti)} → '{db_name}'. L'indicizzazione gira a parte, "
                   f"con un tetto di memoria suo: lo stato è qui sotto, in «Caricamenti».")
            return RedirectResponse(f"/admin/archive?msg={quote_plus(msg)}&kind=ok",
                                    status_code=303)
        if description:
            archive_indexer.set_meta(db_path, "description", description)
        total = archive_indexer.count_rows(db_path)
        if len(esiti) == 1:
            msg = f"{esiti[0]} record in '{db_name}' (totale {total}). Ricerca attiva subito."
        else:
            msg = (f"{len(esiti)} file in '{db_name}' (totale {total}): "
                   + " · ".join(esiti) + ". Ricerca attiva subito.")
        return RedirectResponse(f"/admin/archive?msg={quote_plus(msg)}&kind=ok", status_code=303)
    # BadZipFile non è un OSError: senza, uno zip rotto dava un 500 (trovato col P16)
    except (ValueError, OSError, RuntimeError, sqlite3.Error, zipfile.BadZipFile) as exc:
        audit({"event": "admin_archive_ingest_err", "by": email, "db": db_name, "error": str(exc)})
        # I file già indicizzati RESTANO nel DB (ogni file è la sua transazione):
        # lo si dice, perché «Errore» da solo farebbe ricaricare anche quelli.
        fatti = f" (già indicizzati: {' · '.join(esiti)})" if esiti else ""
        return RedirectResponse(
            f"/admin/archive?msg={quote_plus('Errore: ' + str(exc) + fatti)}&kind=err", status_code=303)


async def _archive_un_file(upload: Any, c: _Carico) -> tuple[str, bool]:
    """Un file del caricamento: (riga d'esito, è finito in coda?). Passa dalle stesse guardie
    del caricamento singolo (spazio, tetto, schema) e toglie sempre il suo temporaneo."""
    nome_file = Path(str(getattr(upload, "filename", "") or "")).name
    suffix = Path(nome_file).suffix.lower() or ".jsonl"
    # Un nome per caricamento (due insieme sullo stesso DB non si pestano), e per i
    # `.db` un nome che NON finisce in `.db`: a metà scrittura lo scan di archive-mcp
    # e la pagina lo elencavano come un archivio (giro di revisione del 21/11).
    tmp = c.db_dir / (f".upload-{c.db_name}-{os.getpid()}-{pysecrets.token_hex(4)}{suffix}"
                    + (".caricamento" if suffix == ".db" else ""))
    try:
        # stream su disco a chunk (memoria costante anche su file da decine di MB).
        # TETTO sull'upload (H39): i tetti di decompressione stanno a valle,
        # nell'indexer — ma un upload da 100 GB riempirebbe il disco PRIMA di
        # arrivarci. Si conta mentre si scrive e si taglia. È la lezione del
        # tar-bomb: un limite sul trasporto va messo anche sul trasporto.
        # 🔴 LO SPAZIO SI GUARDA PRIMA DI SCRIVERE, e fino al 03/08 nessuno lo faceva.
        #   Il commento di `archive_indexer.py:105` lo prescriveva da tre settimane
        #   — «Il disco della VPS deve avere spazio per upload + DB: verificare prima
        #   dei giganti» — e in tutto `services/` c'erano ZERO `statvfs`/`disk_usage`.
        #   Un difetto scritto come specifica: la riga descrive il rimedio, e nessuno
        #   l'ha letta come «da fare» perché ha la forma di una cosa già decisa.
        # ⚠️ IL DANNO che previene non è l'upload fallito: è il DISCO PIENO. Il loop
        #   qui sotto scrive a chunk e si ferma solo al tetto — su un disco corto
        #   riempie tutto e muore a metà, e sulla stessa partizione ci sono il DB
        #   dell'archivio e i suoi journal. `archive-mcp` monta quel volume in `:ro`
        #   (H46): a disco pieno non potrebbe nemmeno riparare il proprio journal.
        # 📏 LA SOGLIA NON È INVENTATA: è `MAX_UPLOAD_BYTES`, che esiste già. Non
        #   conosciamo la dimensione dell'upload in anticipo (è uno stream), quindi
        #   l'unica soglia onesta è «lo spazio che servirebbe nel caso peggiore
        #   ammesso». È conservativa di proposito, e lo dice a chi la incontra.
        try:
            _libero = shutil.disk_usage(c.db_dir).free
        except OSError:
            _libero = None      # non misurabile ≠ misurato e va bene: si prosegue
        if _libero is not None and _libero < archive_indexer.MAX_UPLOAD_BYTES:
            audit({"event": "admin_archive_upload_rifiutato_spazio", "by": c.email,
                   "db": c.db_name, "libero_mb": _libero // (1024 * 1024)})
            raise ValueError(
                f"spazio su disco insufficiente: liberi "
                f"{_libero // (1024 * 1024)} MB, ne servono almeno "
                f"{archive_indexer.MAX_UPLOAD_BYTES // (1024 * 1024)} MB "
                f"(il tetto di un upload). Libera spazio sul disco della VPS "
                f"(backup vecchi, immagini Docker inutilizzate) e riprova.")
        # `upload` viene dalla lista filtrata con `hasattr(u, "read")`: è un UploadFile
        await asyncio.to_thread(_copia_upload, upload.file, tmp)  # type: ignore[union-attr]
        if suffix == ".db":
            # drop-in: un .db già indicizzato. Valida lo schema prima di accettarlo.
            if not _valid_archive_db(tmp):
                raise ValueError("il .db non ha lo schema atteso (messages_fts)")
            # Un `.db` SOSTITUISCE, gli altri formati accumulano: su un nome già
            # usato si rifiuta, invece di far sparire in silenzio l'archivio che c'è.
            if c.db_path.exists():
                raise ValueError(
                    f"esiste già un archivio '{c.db_name}': un .db lo sostituirebbe "
                    "per intero. Scegli un altro nome, o elimina prima quello che c'è.")
            tmp.replace(c.db_path)
            n = archive_indexer.count_rows(c.db_path)
            verb = "caricato (drop-in)"
        elif c.s.archive_ingest_coda:
            # P16: l'indicizzazione la fa il servizio `ingest`, con il suo
            # tetto di memoria; qui il file passa in coda (un rename).
            jid = await asyncio.to_thread(
                coda_ingest.accoda, c.s.onboarding_dir, c.s.archive_db_dir, tmp,
                db=c.db_name, suffisso=suffix, nome_file=nome_file,
                project=c.project, description=c.description, by=c.email)
            audit({"event": "admin_archive_accodato", "by": c.email, "db": c.db_name,
                   "fmt": suffix, "file": nome_file, "lavoro": jid})
            return f"{nome_file}: in coda", True
        else:
            # dispatch per estensione: .jsonl/.json → Claude Code; .zip → claude.ai; .md/.txt → testo
            n = await _indicizza(str(tmp), str(c.db_path), c.project)
            verb = "indicizzati"
        audit({"event": "admin_archive_ingest", "by": c.email, "db": c.db_name,
               "fmt": suffix, "file": nome_file, "rows": n})
        return f"{nome_file}: {verb} {n}", False
    finally:
        tmp.unlink(missing_ok=True)


async def _archive_pagina(request: Request, email: str, s: Any) -> Response:
    """Il GET di /admin/archive: gli archivi, i caricamenti in corso, il modulo."""
    # GET — in un thread: il listato è cheap se in cache e costa MINUTI se no
    # (20/09/2026: 2-4 min sui 23 DB della VPS). Nel loop bloccava /health e
    # ogni altra richiesta: era questo il «si è impallato» della pagina.
    dbs = await asyncio.to_thread(_archive_dbs)
    caricamenti = _sezione_caricamenti(
        await asyncio.to_thread(coda_ingest.lavori, s.onboarding_dir))
    if dbs:
        rows = ""
        for d in dbs:
            top = " · ".join(
                f"{html.escape(t['label'] or '(senza etichetta)')} ({t['rows']})"
                for t in d["top"][:3]
            )
            rows += (
                f"<tr><td><code>{html.escape(d['name'])}</code></td>"
                # #278 — il ruolo ha una colonna SUA e non una frase dentro la
                # descrizione: è il punto della issue. Un DB senza ruolo dice
                f"<td class=\"senso\">{_cella_indice(d.get('indice') or {})}{_bottone_indice(d['name'], d.get('indice') or {})}</td>"
                # «non dichiarato», non «—»: il trattino si legge come «vuoto,
                # quindi trascurabile», e non è la stessa cosa di «nessuno si è
                # ancora pronunciato».
                f"<td>{html.escape(d.get('ruolo') or 'non dichiarato')}</td>"
                f"<td>{html.escape(d.get('description') or '—')}</td>"
                f"{_celle_conteggi(d)}"
                f'<td class="top-labels">{top}</td>'
                f"<td>{_fmt_size(d['size'])}</td>"
                f"<td>{html.escape(str(d['mtime'])[:10])}</td>"
                f'<td><form method="POST" action="/admin/archive/delete" class="delform">'
                f'<input type="hidden" name="db" value="{html.escape(d["name"])}">'
                f'<button type="submit" class="danger">Elimina</button></form></td></tr>'
            )
        table = (f'<section><div class="kicker">DB nell\'archivio</div>'
                 f'<div class="tblwrap"><table><thead><tr><th>nome</th><th>per senso</th><th>ruolo</th><th>descrizione</th><th>messaggi</th><th>etichette</th>'
                 f'<th>principali</th><th>dimensione</th><th>aggiornato</th><th></th></tr></thead>'
                 f'<tbody>{rows}</tbody></table></div>'
                 f'<p class="hint">Eliminare un DB toglie subito l\'archivio dalla ricerca. '
                 f'Per <em>resettarlo</em>: elimina e ricarica la fonte con lo stesso nome.</p>'
                 f"""</section>
<script>
document.querySelectorAll('form.delform').forEach(function(f){{
  f.addEventListener('submit', function(ev){{
    var db = f.querySelector('input[name=db]').value;
    if (!window.confirm('Eliminare definitivamente il DB "' + db + '"? La ricerca su questo archivio smette subito.'))
      ev.preventDefault();
  }});
}});
</script>""")
        status_html = f'<div class="kicker"><span class="dot ok"></span>{len(dbs)} DB caricati, cercabili subito via il tool <code>search</code>.</div>'
    else:
        table = ""
        status_html = '<div class="kicker"><span class="dot warn"></span>Archivio vuoto — carica una sessione per popolarlo.</div>'

    flash = request.query_params.get("msg", "").replace("+", " ")
    flash_kind = request.query_params.get("kind", "ok")
    body = f"""
<header>
  <h1>vps1777 <em>admin</em> · Archive</h1>
  <div class="who">{html.escape(email)}</div>
</header>
{status_html}
{caricamenti}
{table}
<section>
  <div class="kicker">carica una fonte da indicizzare</div>
  <p class="muted">Puoi selezionare <strong>più file</strong> in un gesto: vanno tutti nello stesso <em>nome DB</em>, in ordine — è il caso dell'export claude.ai <strong>a 5 zip</strong> (dal 29/08/2026: <code>conversations-000</code>, <code>projects-000</code>, <code>design_chats-000</code>, <code>memories-000</code>, <code>light_metadata-000</code>; il <code>manifest-*.json</code> NON si carica, contiene solo i link one-shot). Formati: <code>.zip</code> (export account claude.ai — conversazioni + design chats + docs + memoria + anagrafica/accessi, unico o spezzato in 5 — oppure export chat Telegram Desktop, <strong>JSON o HTML</strong>: lo zip della cartella <code>ChatExport_*</code> va bene così com'è — oppure il <strong>bundle di Recupero Sessioni 1777</strong>: sessioni + sub-agenti (dal 16/09/2026, progetto <code>subagent:…</code>) + log MCP + workfiles-testo indicizzati, binari censiti in <code>skipped</code>, copie multiple tracciate in <code>sightings</code>, membri ignoti in <code>skipped</code> come <code>membro-sconosciuto</code>), <code>.jsonl</code> (sessione Claude Code), <code>.json</code> (export Telegram Desktop, formato JSON), <code>.pdf</code> (documento con testo — non gli screenshot), <code>.md</code>/<code>.txt</code> (testo, es. output di web2md o lettoremd), <code>.db</code> (drop-in già indicizzato). Un <code>.db</code> è cercabile subito; le altre fonti appena il loro lavoro è «fatto» in <em>Caricamenti</em>. Ricaricare lo stesso <em>nome DB</em> non duplica (dedup per id); fonti diverse sullo stesso nome si accumulano — ma non mischiare HTML e JSON della <em>stessa</em> chat nello stesso DB (chiavi diverse → doppioni).</p>
  <form method="POST" action="/admin/archive" enctype="multipart/form-data">
    <div class="row"><label>fonte</label><input type="file" name="jsonl_file" accept=".jsonl,.json,.zip,.md,.txt,.pdf,.db" multiple required></div>
    <div class="row"><label>nome DB</label><input type="text" name="db_name" placeholder="es. cc (vuoto = dal nome file)"></div>
    <div class="row"><label>progetto</label><input type="text" name="project" placeholder="etichetta (vuoto = dedotta dalla fonte)"></div>
    <div class="row"><label>descrizione</label><input type="text" name="description" placeholder="a cosa serve / cosa contiene questo archivio (facoltativa, editabile dopo dall'MCP)"></div>
    <div class="toolbar">
      <button type="submit" class="primary">Carica e indicizza</button>
      <a class="btn" href="/admin/audit">Audit →</a>
    </div>
  </form>
</section>
<section>
  <div class="kicker">documenti e immagini (PDF-scansione, screenshot)</div>
  <p class="muted">I PDF <em>senza testo</em> (scansioni, screenshot) non si indicizzano qui: non hanno testo da estrarre. Ma <strong>NotebookLM può leggerli</strong> (OCR multimodale). Dall'host:</p>
  <pre>vps1777 archive-ingest &lt;file&gt; --db &lt;nome&gt; --verify</pre>
  <p class="muted">NotebookLM trascrive il documento (con una verifica di fedeltà opzionale), il testo viene indicizzato nell'archivio FTS e diventa cercabile qui accanto. Funziona con PDF-immagine, scansioni e qualunque file che NotebookLM sappia leggere. La trascrizione è generata da LLM: ottima per ritrovare contenuti, non garantita fedele al 100% su layout complessi.</p>
</section>
"""
    return _layout("Archive", body, current="archive", flash=flash, flash_kind=flash_kind,
                   csrf=_csrf_token(email))


async def archive_delete(request: Request) -> Response:
    """POST /admin/archive/delete — elimina un DB dell'archivio (irreversibile).

    Il nome viene risolto contro il listato reale della dir (find_db): niente
    path costruiti dall'input. archive-mcp se ne accorge da solo (scan-mode).
    """
    email, redirect = await _require_admin(request)
    if redirect:
        return redirect
    form = await request.form()
    # Il nome com'è (find_db lo confronta col listato vero, niente percorsi dall'input):
    # normalizzarlo qui faceva eliminare `foo` a chi premeva sulla riga `Foo`.
    name = str(form.get("db") or "").strip()
    path = archive_indexer.find_db(get_settings().archive_db_dir, name)
    if path is None:
        audit({"event": "admin_archive_delete_err", "by": email, "db": name, "error": "not_found"})
        return RedirectResponse("/admin/archive?msg=DB+non+trovato&kind=err", status_code=303)
    rows = archive_indexer.count_rows(path)
    try:
        path.unlink()
    except OSError as exc:
        audit({"event": "admin_archive_delete_err", "by": email, "db": name, "error": str(exc)})
        return RedirectResponse(
            f"/admin/archive?msg=Errore:+{str(exc).replace(' ', '+')}&kind=err", status_code=303)
    # Con il DB se ne va il suo indice per senso: restava sul disco coi vettori dei messaggi
    # eliminati, e un DB ricaricato con lo stesso nome veniva giudicato contro quello.
    indice_tolto = archive_indexer.togli_indice(path)
    coda_indice.dimentica(get_settings().onboarding_dir, name)
    audit({"event": "admin_archive_delete", "by": email, "db": name, "rows": rows,
           "indice_tolto": indice_tolto})
    msg = f"DB '{name}' eliminato ({rows} messaggi). Per ripartire ricarica la fonte."
    return RedirectResponse(f"/admin/archive?msg={msg.replace(' ', '+')}&kind=ok", status_code=303)


async def archive_indice(request: Request) -> Response:
    """POST /admin/archive/indice {db, azione} — mette un DB in coda per l'indice per senso, o lo toglie.

    Non costruisce niente: scrive l'intent che legge il giro notturno. Il nome si risolve contro il
    listato vero, come nell'eliminazione."""
    email, redirect = await _require_admin(request)
    if redirect:
        return redirect
    form = await request.form()
    name, azione = str(form.get("db") or "").strip(), str(form.get("azione") or "")
    s = get_settings()
    if archive_indexer.find_db(s.archive_db_dir, name) is None or azione not in ("accoda", "togli"):
        return RedirectResponse("/admin/archive?msg=DB+non+trovato&kind=err", status_code=303)
    try:
        if azione == "accoda":
            coda_indice.accoda(s.onboarding_dir, name, by=email or "")
            msg = (f"«{name}» è in coda: lo costruisce il giro notturno, a tratti. "
                   "Se non è acceso: vps1777 indice-notturno --abilita")
        else:
            coda_indice.togli(s.onboarding_dir, name)
            msg = f"«{name}» è fuori dalla coda. Il lavoro già fatto resta: riaccodandolo riprende"
    except (OSError, ValueError) as exc:
        return RedirectResponse(f"/admin/archive?msg={quote_plus(f'Errore: {exc}')}&kind=err", status_code=303)
    audit({"event": f"admin_indice_{azione}", "by": email, "db": name})
    return RedirectResponse(f"/admin/archive?msg={quote_plus(msg)}&kind=ok", status_code=303)


# ───── /admin/update — canale di aggiornamento ─────
# Il gateway NON ha privilegi Docker (vedi onboarding.py): questo pannello
# raccoglie l'INTENT e mostra lo stato; l'update vero lo esegue la CLI host
# `vps1777` via systemd path unit (pattern collect→apply, come pending.json).
# File condivisi via bind-mount onboarding/:
#   update_status.json   ← scritto dal timer di check (letto qui)
#   update_pending_update.json → intent scritto qui (consumato dalla CLI)
#   update_progress.json ← scritto dalla CLI a ogni step (pollato qui)

def _read_json(path: Path) -> dict:
    try:
        dati = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    # un JSON valido che non è un oggetto (una lista, un numero) vale «niente da leggere»:
    # chi chiama fa `.get`, e una pagina in 500 non aiuta nessuno
    return dati if isinstance(dati, dict) else {}


def _scrivi_json(path: Path, dati: dict, *, modo: int | None = None) -> bool:
    """Scrive `dati` in `path` tutto o niente: temporaneo accanto, permessi, rinomina.

    `update_status.json` lo scrive anche il controllo giornaliero dell'host e lo legge la CLI;
    l'intent di aggiornamento fa scattare una path unit appena ESISTE. Con `write_text` chi
    leggeva a metà trovava un file vuoto: la CLI buttava l'intent come illeggibile, e una
    rilettura a metà riscriveva lo stato senza la `latest` nota. Torna False se non si può
    scrivere (volume non scrivibile dal container): la pagina lo dice, non va in 500."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{pysecrets.token_hex(4)}.tmp")
    try:
        tmp.write_text(json.dumps(dati, indent=2) + "\n")
        if modo is not None:
            tmp.chmod(modo)
        os.replace(tmp, path)
        return True
    except OSError as exc:
        log.warning("non riesco a scrivere %s: %s", path.name, exc)
        try:
            tmp.unlink()
        except OSError:
            pass    # il temporaneo può non essere mai nato: l'errore vero è già nel log qui sopra
        return False


async def update_state(request: Request) -> Response:
    """JSON per il polling della card (stato check + progress updater)."""
    email = verify_admin_cookie(request)
    if not email:
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    ob = Path(get_settings().onboarding_dir)
    return JSONResponse({
        "status": _read_json(ob / "update_status.json"),
        "progress": _read_json(ob / "update_progress.json"),
        "intent_pending": (ob / "update_pending_update.json").exists(),
        "running_version": os.environ.get("VPS1777_VERSION", "dev"),
        "running_tag": os.environ.get("VPS1777_TAG", "dev"),
    })


def _stato_non_scritto(email: str) -> Response:
    """Il controllo è riuscito ma `update_status.json` non si è potuto scrivere: dirlo, invece
    di «Check eseguito» su uno stato rimasto quello di prima."""
    audit({"event": "admin_update_check_err", "by": email,
           "error": "update_status.json non scrivibile"})
    msg = "Controllo fatto, ma non riesco a salvarne l'esito (cartella non scrivibile o disco pieno)"
    return RedirectResponse(f"/admin/update?msg={quote_plus(msg)}&kind=err", status_code=303)


async def update_check(request: Request) -> Response:
    """POST /admin/update/check — «Ricontrolla adesso»: rinfresca update_status.json
    senza aspettare il timer giornaliero della CLI host.

    Nato da un caso vero (2026-07-20): release v0.39.0 pubblicata alle 08:36Z, ultimo
    check del timer alle 05:43Z → la pagina diceva «sei alla versione più recente» per
    ore, senza nessun modo di forzare il refresh. Il CHECK è innocuo (un GET a GitHub
    + un file json: niente Docker, niente privilegi) quindi può farlo il gateway;
    l'UPDATE vero resta collect→apply della CLI host, invariato."""
    email, redirect = await _require_admin(request)
    if redirect:
        return redirect
    ob = Path(get_settings().onboarding_dir)
    sf = ob / "update_status.json"
    repo_slug = os.environ.get("VPS1777_GITHUB_REPO", "neo1777/vps1777")

    def _fetch() -> dict:
        import urllib.request
        req = urllib.request.Request(
            f"https://api.github.com/repos/{repo_slug}/releases/latest",
            headers={"User-Agent": "vps1777-gateway-check",
                     "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.load(resp)

    prev = _read_json(sf)
    current = str(os.environ.get("VPS1777_VERSION", "") or prev.get("current") or "")
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    try:
        rel = await asyncio.to_thread(_fetch)
    except Exception as exc:  # noqa: BLE001 — URLError/timeout/JSON: dato stantio, dichiarato
        # Dal fix H50 il gateway non ha più uscita su Internet: questa chiamata
        # FALLISCE per progetto, e un «Check fallito: <errno>» la farebbe leggere
        # come un guasto da riparare. Il messaggio dice cosa NON è caduto (l'avviso
        # lo scrive il timer sull'host, il gateway lo legge dal disco) senza
        # affermare quale delle due cause sia: il gateway non può distinguere
        # «non ho la rete» da «GitHub non risponde», e dichiararne una sarebbe
        # inventare. Il dettaglio tecnico resta, in coda.
        spiega = ("Refresh non disponibile: il gateway non raggiunge GitHub. "
                  "Se questa installazione tiene il gateway senza uscita Internet "
                  "(impostazione predefinita) è atteso, non è un guasto: l'avviso "
                  "di aggiornamento continua ad aggiornarsi da solo — lo scrive il "
                  "controllo giornaliero sull'host. Dettaglio: ")
        # NON error/checked_at: il verdetto del check host resta suo (H70) —
        # la decisione e il perché stanno in admin_core.stato_dopo_refresh_fallito.
        prev = admin_core.stato_dopo_refresh_fallito(prev, spiega, str(exc)[:200], now)
        _scrivi_json(sf, prev)      # se non si scrive, il messaggio qui sotto è già un errore
        audit({"event": "admin_update_check_err", "by": email, "error": str(exc)[:200]})
        return RedirectResponse(
            f"/admin/update?msg={(spiega + str(exc)[:60]).replace(' ', '+')}&kind=err",
            status_code=303)
    latest = str(rel.get("tag_name") or "").lstrip("v")
    known = str(prev.get("latest") or "")
    # `tag_name` assente, vuoto o non stringa NON significa «non c'è una release»:
    # significa che questa risposta non lo dice. Il `or ""` sopra rende le due cose
    # indistinguibili, e senza questa guardia il blocco in fondo scriverebbe
    # latest="" sopra la nota buona — cancellandola.
    #
    # Perché è la nota, e non un campo qualunque: `update_status.json` è l'UNICO
    # input dell'anti-downgrade della CLI (tools/vps1777.py, consume_intent), che è
    # scritto `if known_latest and …`. Con la nota vuota quel controllo non scatta e
    # non lascia traccia: il dato che manca spegne la guardia invece di fermarla.
    # La guardia qui sotto non copre questo caso — confronta due versioni, e una
    # stringa vuota non è una versione: regredire a vuoto è la regressione massima.
    if not latest:
        prev.update(current=current,
                    error="GitHub non ha riportato una versione (tag_name assente)",
                    checked_at=now)
        _scrivi_json(sf, prev)      # idem: l'esito mostrato è comunque un errore
        # `latest` e non una chiave nuova: audit._CHIAVI_NOTE è un'allowlist, e il
        # valore da registrare qui È la latest nota — quella che si è TENUTA invece
        # di sovrascrivere. L'evento e `reason` dicono già in che senso.
        audit({"event": "admin_update_check_incomplete", "by": email,
               "reason": "tag_name_vuoto", "latest": known})
        msg = ("GitHub non ha riportato una versione: tengo la nota"
               + (f" (v{known})" if known else " (non ce n'era una)"))
        return RedirectResponse(f"/admin/update?msg={msg.replace(' ', '+')}&kind=err",
                                status_code=303)
    # stessa guardia della CLI: /releases/latest può servire risposte stantie dalla
    # cache di GitHub — la «latest nota» non deve mai regredire (downgrade proposto).
    if known and latest and version_gt(known, latest):
        prev.update(current=current, error=None, checked_at=now)
        if not _scrivi_json(sf, prev):
            return _stato_non_scritto(email)
        msg = f"GitHub riporta v{latest} ma la latest nota è v{known} (cache stantia): tengo la nota"
        return RedirectResponse(f"/admin/update?msg={msg.replace(' ', '+')}&kind=ok",
                                status_code=303)
    prev.update(current=current, latest=latest,
                changelog_excerpt=(rel.get("body") or "")[:1600],  # il lettore taglia a fine paragrafo
                html_url=rel.get("html_url", ""), error=None, checked_at=now)
    if not _scrivi_json(sf, prev):
        return _stato_non_scritto(email)
    audit({"event": "admin_update_check", "by": email, "latest": latest})
    return RedirectResponse(
        f"/admin/update?msg=Check+eseguito:+ultima+release+v{latest}&kind=ok",
        status_code=303)


async def update_view(request: Request) -> Response:
    email, redirect = await _require_admin(request)
    if redirect:
        return redirect
    s = get_settings()
    ob = Path(s.onboarding_dir)
    status = _read_json(ob / "update_status.json")

    if request.method == "POST":
        latest = str(status.get("latest") or "")
        if not latest:
            return RedirectResponse(
                "/admin/update?msg=Nessuna+versione+nota:+attendi+il+check+giornaliero&kind=err",
                status_code=303)
        # anti-downgrade alla fonte (stesso gate della Mini App): un check
        # stantio non deve poter trasformare il pulsante in un downgrade.
        # La CLI host rifiuta comunque (version-floor su --from-intent), ma
        # qui si evita proprio di scrivere l'intent.
        running = str(os.environ.get("VPS1777_VERSION", "") or status.get("current") or "")
        if not version_gt(latest, running):
            audit({"event": "admin_update_rejected", "by": email,
                   "target": latest, "running": running, "reason": "not_an_upgrade"})
            msg = f"Rifiutato: v{latest} non è un upgrade rispetto a v{running} (check stantio?)"
            return RedirectResponse(
                f"/admin/update?msg={msg.replace(' ', '+')}&kind=err", status_code=303)
        intent = {
            "target_version": latest,
            "requested_by": email,
            "requested_at": time.time(),
            "nonce": pysecrets.token_hex(16),
        }
        path = ob / "update_pending_update.json"
        if not _scrivi_json(path, intent, modo=0o640):
            return RedirectResponse(
                "/admin/update?msg=" + quote_plus("Non riesco a scrivere la richiesta di aggiornamento "
                                                 "(cartella non scrivibile): usa `vps1777 update` sulla VPS")
                + "&kind=err", status_code=303)
        # 0640 (H36): NON world-readable. L'intent porta un nonce che autorizza
        # l'apply dell'update — non deve essere leggibile da ogni utente locale
        # dell'host. 0640 (non 0600) per robustezza: il file lo scrive il
        # container (uid 1000) e lo legge la CLI host, che sul bind-mount vede lo
        # stesso uid/gid 1000 dell'operator — ma se un giorno divergessero, il
        # gruppo copre la lettura senza rompere il pulsante update.
        audit({"event": "admin_update_requested", "by": email, "target": latest})
        return RedirectResponse(
            "/admin/update?msg=Update+richiesto:+l'updater+parte+entro+pochi+secondi&kind=ok",
            status_code=303)

    # GET — il confronto è SEMPRE version_gt (mai `!=`): un check stantio di
    # GitHub può riportare una release più vecchia (successo davvero, v0.16.1
    # servita 2' dopo la publish della v0.18.0) e `!=` proporrebbe un downgrade.
    current = str(os.environ.get("VPS1777_VERSION", "") or status.get("current")
                  or os.environ.get("VPS1777_TAG", "dev"))
    latest = status.get("latest")
    checked = status.get("checked_at", "mai")
    check_err = status.get("error")
    excerpt = status.get("changelog_excerpt", "")
    upgrade = bool(latest) and version_gt(str(latest), current)

    # DECISIONE e TESTO stanno entrambi in admin_core, dove i test arrivano; qui
    # resta solo il vestito HTML. L'ordine è quello che l'artefatto del round-6 ha
    # imposto: prima la copertura, poi l'interfaccia — riscrivere una frase in un
    # file che i test non attraversano produce una frase corretta e non presidiata.
    classe, ore = admin_core.classe_verdetto_update(
        current, latest, checked, check_err, piu_recente=version_gt)
    testo = admin_core.testo_verdetto_update(classe, ore, current, latest, check_err)
    dot = "warn" if classe in ("errore-check", "aggiornamento", "timer-fermo") else (
        "off" if classe == "mai-controllato" else "ok")
    head = (f'<div class="kicker"><span class="dot {dot}"></span>'
            f'{html.escape(testo)}</div>')

    update_btn = ""
    if upgrade and not check_err:
        # niente onsubmit inline: la CSP (script-src nonce) blocca gli handler
        # inline in silenzio — la conferma va in uno <script> con nonce.
        update_btn = f"""
<form method="POST" action="/admin/update" id="updform">
  <div class="toolbar"><button type="submit" class="primary">Aggiorna a v{html.escape(str(latest))}</button></div>
</form>
<script>
document.getElementById('updform').addEventListener('submit', function(ev) {{
  if (!window.confirm('Aggiorno a v{html.escape(str(latest))}? Backup automatico prima, rollback automatico se non torna healthy.'))
    ev.preventDefault();
}});
</script>"""

    changelog_html = ""
    if excerpt:
        # L'estratto è troncato dal writer a N caratteri: qui si torna all'ultimo
        # confine di paragrafo e si rende il markdown (prima finiva in un <pre>
        # con gli asterischi in vista e l'ultima riga a metà: «…solo in parte / con»).
        testo, tagliato = admin_core.taglia_a_paragrafo(excerpt)
        link = str(status.get("html_url") or "")
        coda = ""
        if tagliato:
            coda = ('<p class="hint">estratto — ' + (
                f'<a href="{html.escape(link)}" target="_blank" rel="noopener">changelog completo ↗</a>'
                if link.startswith("https://") else "il resto è nella release su GitHub") + "</p>")
        changelog_html = (f'<section><div class="kicker">changelog</div>'
                          f'<div class="md">{admin_core.md_minimo(testo)}</div>{coda}</section>')

    flash = request.query_params.get("msg", "").replace("+", " ")
    flash_kind = request.query_params.get("kind", "ok")

    body = f"""
<header>
  <h1>vps1777 <em>admin</em> · update</h1>
  <div class="who">{html.escape(email)}</div>
</header>
{head}
<section>
  <div class="status-grid">
    <div class="status-row"><span class="lbl">versione deployata</span><span class="val">{html.escape(str(current))}</span></div>
    <div class="status-row"><span class="lbl">ultima release</span><span class="val">{html.escape(str(latest or '?'))}</span></div>
    <div class="status-row"><span class="lbl">ultimo check</span><span class="val">{html.escape(str(checked))}</span></div>
  </div>
  {update_btn}
  <form method="POST" action="/admin/update/check">
    <div class="toolbar"><button type="submit" class="btn">↻ Ricontrolla adesso</button></div>
  </form>
  <p class="hint">Il check automatico gira una volta al giorno (timer host): «ultimo check»
  può essere più vecchio di una release appena pubblicata. «Ricontrolla adesso» lo rinfresca
  solo se il gateway ha uscita su Internet (non ce l'ha, nell'impostazione predefinita):
  altrimenti rinfrescalo dall'host con <code>vps1777 check</code>.
  L'update è eseguito dalla CLI host (backup → pull verificato → migrazioni →
  health-gate → rollback automatico su fallimento). Da terminale: <code>vps1777 update</code>.</p>
</section>
{changelog_html}
<section id="progress-card" style="display:none">
  <div class="kicker">avanzamento update</div>
  <div class="status-grid" id="progress-body"></div>
</section>
<script>
async function pollProgress() {{
  try {{
    const r = await fetch('/admin/update/state', {{cache: 'no-store'}});
    if (!r.ok) throw new Error(r.status);
    const d = await r.json();
    const p = d.progress || {{}};
    const card = document.getElementById('progress-card');
    const bodyEl = document.getElementById('progress-body');
    if (p.step_name) {{
      card.style.display = '';
      const cls = p.status === 'ok' ? 'ok' : (p.status === 'running' ? 'warn' : 'err');
      bodyEl.innerHTML = '<div class="status-row"><span class="dot ' + cls + '"></span>' +
        '<span class="lbl">step ' + p.step + ' — ' + p.step_name + '</span>' +
        '<span class="val">' + p.status + (p.detail ? ' · ' + p.detail : '') + '</span></div>' +
        '<div class="status-row"><span class="lbl">target</span><span class="val">v' + (p.target || '?') +
        ' · ' + (p.updated_at || '') + '</span></div>';
      if (p.status === 'running' || d.intent_pending) setTimeout(pollProgress, 2000);
    }} else if (d.intent_pending) {{
      card.style.display = '';
      bodyEl.innerHTML = '<div class="status-row"><span class="dot warn"></span>' +
        '<span class="lbl">updater in avvio…</span></div>';
      setTimeout(pollProgress, 2000);
    }}
  }} catch (e) {{
    // il gateway stesso si riavvia a metà update: continua a pollare
    const card = document.getElementById('progress-card');
    card.style.display = '';
    document.getElementById('progress-body').innerHTML =
      '<div class="status-row"><span class="dot warn"></span>' +
      '<span class="lbl">gateway in riavvio… riprovo</span></div>';
    setTimeout(pollProgress, 2000);
  }}
}}
pollProgress();
</script>
"""
    return _layout("update", body, current="update", flash=flash, flash_kind=flash_kind,
                   csrf=_csrf_token(email))


# ───── /admin/audit ─────

def _avviso_potatura(health: dict[str, Any]) -> str:
    """La riga di `/admin/audit` che dice che il registro non viene più potato. Il testo
    dell'errore viene dal sistema (può portare un percorso): passa da `html.escape`."""
    potatura = health.get("potatura") or {}
    if not potatura.get("volte"):
        return ""
    return ('<div class="kicker" style="color:var(--err)">⚠ il registro non viene potato da '
            f'{html.escape(str(potatura.get("fallita_dal", "")))} ({int(potatura["volte"])} '
            f'tentativi falliti): sta crescendo. Motivo: {html.escape(str(potatura.get("errore", "")))}'
            "</div>")


async def audit_view(request: Request) -> Response:
    email, redirect = await _require_admin(request)
    if redirect:
        return redirect
    # La selezione sta in admin_core (stdlib-only, testata); qui il vestito: i bottoni per tipo col conto, il traffico
    # nascosto e dichiarato. In un thread: cercare in tutto il registro può costare qualche decimo di secondo.
    tipo = request.query_params.get("tipo", "").strip()[:64]
    tutti, lettura = await asyncio.to_thread(leggi_recenti, admin_core.AUDIT_LETTURA)
    events, _ = await asyncio.to_thread(admin_core.audit_da_mostrare, leggi_recenti, tipo)
    conteggi = admin_core.conta_audit(tutti)
    nascosti = 0 if tipo else sum(n for ev, n in conteggi.items() if ev in TRAFFICO)
    # un tipo che si vede qui sotto ma non sta fra le ultime righe ha il suo bottone lo stesso, senza un conto
    bottoni = {**{ev: "" for ev in admin_core.conta_audit(events)}, **{ev: f" ({n})" for ev, n in conteggi.items()}}
    rows: list[str] = []
    for e in reversed(events):
        ts = html.escape(e.get("ts", "?"))
        ev = html.escape(e.get("event", "?"))
        extra = {k: v for k, v in e.items() if k not in ("ts", "event")}
        ex = html.escape(json.dumps(extra, ensure_ascii=False))
        rows.append(f'<div class="audit-event"><span class="ts">{ts}</span><span class="ev">{ev}</span><span>{ex}</span></div>')
    chips = [f'<a href="/admin/audit" class="{"on" if not tipo else ""}">senza traffico</a>',
             f'<a href="/admin/audit?tipo=tutti" class="{"on" if tipo == "tutti" else ""}">tutti ({len(tutti)})</a>']
    for ev, quanti in sorted(bottoni.items(), key=lambda kv: (-conteggi.get(kv[0], 0), kv[0])):
        q = quote_plus(ev)
        chips.append(f'<a href="/admin/audit?tipo={q}" class="{"on" if tipo == ev else ""}">{html.escape(ev)}{quanti}</a>')
    nascosti_html = (f'<p class="hint">{nascosti} delle ultime {len(tutti)} righe sono traffico dei connettori, qui nascosto: '
                     '<a href="/admin/audit?tipo=tutti">mostra tutto</a>.</p>'
                     if nascosti else "")
    # Salute dell'audit (H17): se la scrittura ha fallito, un elenco che sembra
    # solo "vuoto" è una bugia per omissione. Va detto a schermo.
    health = audit_health()
    health_html = ""
    if health.get("write_failures"):
        health_html = (
            f'<div class="kicker" style="color:var(--err)">⚠ audit degradato: '
            f'{health["write_failures"]} scritture fallite — gli eventi che vedi '
            f'potrebbero essere incompleti</div>'
        )
    health_html += _avviso_potatura(health)
    # e la LETTURA: righe rotte saltate, o un file che c'è ma non si legge
    if lettura["illeggibile"]:
        health_html += (f'<div class="kicker" style="color:var(--err)">⚠ il registro non si legge: '
                        f'{html.escape(lettura["illeggibile"])}</div>')
    if lettura["scartate"]:
        health_html += (f'<div class="kicker" style="color:var(--err)">⚠ {lettura["scartate"]} righe '
                        'del registro non sono leggibili e non compaiono qui sotto</div>')
    body = f"""
<header>
  <h1>vps1777 <em>admin</em> · audit</h1>
  <div class="who">{html.escape(email)}</div>
</header>
<section>
  {health_html}
  <div class="kicker">{len(events)} eventi mostrati · i numeri contano le ultime {len(tutti)} righe del registro</div>
  <div class="chips">{''.join(chips)}</div>
  {nascosti_html}
  {''.join(rows) if rows else '<p style="color:var(--muted)">Nessun evento di questo tipo.</p>'}
</section>
"""
    return _layout("audit", body, current="audit", csrf=_csrf_token(email))


# ───── /admin/salute — ogni sorveglianza in un posto (P11, 05/10/2026) ─────
# Legge onboarding/salute.json, scritto da `vps1777 check` (timer giornaliero). La
# logica che decide cosa vede l'utente (stato, età, «vecchia») sta in admin_core.
_SALUTE_PUNTO = {"ok": "ok", "attenzione": "warn", "guasto": "err", "non_misurato": "off"}


async def salute_view(request: Request) -> Response:
    email, redirect = await _require_admin(request)
    if redirect:
        return redirect
    dati = _read_json(Path(get_settings().onboarding_dir) / "salute.json")
    righe = admin_core.righe_salute(dati)
    if righe:
        corpo = ""
        for r in righe:
            punto = "off" if r["vecchia"] else _SALUTE_PUNTO[r["stato"]]
            quando = ("mai" if r["ore"] is None else f"{r['ore']} h fa")
            nota = " · <b>vecchia</b>" if r["vecchia"] else ""
            corpo += (
                f'<tr><td><span class="dot {punto}"></span>{html.escape(r["voce"])}</td>'
                f'<td>{html.escape(r["stato"].replace("_", " "))}</td>'
                f'<td><span class="muted">{html.escape(r["dettaglio"])}</span></td>'
                f'<td><span class="muted">{html.escape(quando)}{nota}</span></td></tr>')
        tabella = ('<section><div class="tblwrap"><table><thead><tr><th>voce</th><th>stato</th>'
                   f'<th>dettaglio</th><th>misurato</th></tr></thead><tbody>{corpo}</tbody>'
                   '</table></div></section>')
        testa = (f'<div class="kicker">scritto da <code>vps1777 check</code> il '
                 f'{html.escape(str(dati.get("checked_at", "?")))} · una riga è «vecchia» '
                 f'oltre {admin_core.SALUTE_VECCHIA_ORE} h dalla sua misura</div>')
    else:
        tabella = ""
        testa = ('<div class="kicker"><span class="dot off"></span>nessuna misura ancora — '
                 'la scrive <code>vps1777 check</code> sull\'host, una volta al giorno</div>')
    body = f"""
<header>
  <h1>vps1777 <em>admin</em> · salute</h1>
  <div class="who">{html.escape(email)}</div>
</header>
{testa}
{tabella}
"""
    return _layout("salute", body, current="salute", csrf=_csrf_token(email))


# ───── /admin/secrets — età, scadenze, rotazione ─────
# Legge onboarding/secrets_status.json, scritto dal check host (`vps1777
# secrets-status`, timer giornaliero): l'età deriva dall'mtime dei file secret.

def _quando(ts: int) -> str:
    if not ts:
        return "—"
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%d/%m/%Y %H:%M UTC")


async def connettori_view(request: Request) -> Response:
    """I connettori OAuth registrati, con la revoca (H84: un consenso dato per sbaglio
    si toglie qui; l'avviso su Telegram porta a questa pagina)."""
    email, redirect = await _require_admin(request)
    if redirect:
        return redirect
    from . import oauth  # import qui: oauth importa admin in modo lazy, evita il circolo

    righe = ""
    for c in oauth.elenco_connettori():
        stato = ('<span class="dot warn"></span>mai autorizzato' if c["pendente"]
                 else '<span class="dot ok"></span>autorizzato')
        dove = html.escape(c["dove"])
        if c["tipo"] in ("sconosciuta", "app"):
            dove += ' <span class="muted">(non nota)</span>'
        if c["servizio"] and c["servizio_esiste"] and c["permesso"]:
            come = {"consenso": "scelto al consenso",
                    "storia": "dalle chiamate fatte prima che il legame esistesse"}.get(c["legato_come"], "")
            che = {"lettura": "solo lettura", "domande": "lettura e domande",
                   "scrittura": "lettura e scrittura"}.get(c["permesso"], "")
            servizio = (f'{html.escape(c["servizio"])}: {che}<br><span class="muted">{come}'
                        f'{", " if come else ""}{_quando(c["legato_il"])}</span>')
        elif c["servizio"] and not c["servizio_esiste"]:
            servizio = (f'<span class="dot err"></span>{html.escape(c["servizio"])}<br>'
                        '<span class="muted">un servizio che non esiste più: revoca e '
                        'ricollega</span>')
        elif c["servizio"]:
            servizio = (f'<span class="dot err"></span>{html.escape(c["servizio"])}<br>'
                        '<span class="muted">senza un permesso: non può chiamare niente, va '
                        'ricollegato</span>')
        elif c["pendente"]:
            servizio = '<span class="muted">—</span>'
        else:
            servizio = ('<span class="dot err"></span>nessuno<br><span class="muted">non può '
                        'chiamare niente: revoca e ricollega</span>')
        righe += (
            f'<tr><td>{html.escape(c["nome"])}<br><span class="muted"><code>'
            f'{html.escape(c["client_id"])}</code></span></td>'
            f'<td>{dove}</td><td>{servizio}</td><td>{stato}<br><span class="muted">registrato '
            f'{_quando(c["registrato"])}<br>autorizzato {_quando(c["autorizzato"])}</span></td>'
            '<td><form method="POST" action="/admin/connettori/revoca">'
            f'<input type="hidden" name="client_id" value="{html.escape(c["client_id"])}">'
            '<button type="submit" class="danger">Revoca</button></form></td></tr>')
    if righe:
        tabella = ('<section><div class="tblwrap"><table><thead><tr><th>nome dichiarato</th>'
                   '<th>destinazione</th><th>servizio</th><th>stato</th><th></th></tr></thead>'
                   f'<tbody>{righe}</tbody></table></div></section>')
    else:
        tabella = '<section><p class="muted">Nessun connettore registrato.</p></section>'
    body = f"""
<header>
  <h1>vps1777 <em>admin</em> · connettori</h1>
  <div class="who">{html.escape(email)}</div>
</header>
<section>
  <div class="kicker">chi può usare questo gateway</div>
  <p class="muted">Ogni connettore aggiunto su claude.ai registra un client qui. Il nome lo
  dichiara l'app; la destinazione è dove arriva il permesso. Ogni connettore vale per un
  servizio solo e con un permesso solo (leggere, leggere e fare domande, o anche scrivere),
  quelli scelti al consenso: il resto gli è rifiutato. Revocare toglie il client:
  da quel momento né il rinnovo né i token già emessi vengono accettati. Per riusare un
  connettore revocato lo si ricollega da claude.ai.
  A ogni autorizzazione nuova arriva un avviso su Telegram.</p>
</section>
{tabella}
"""
    flash = request.query_params.get("msg", "").replace("+", " ")
    kind = "err" if request.query_params.get("kind") == "err" else "ok"
    return _layout("connettori", body, current="connettori", flash=flash, flash_kind=kind,
                   csrf=_csrf_token(email))


async def connettori_revoca(request: Request) -> Response:
    """POST /admin/connettori/revoca — toglie un client OAuth (CSRF verificato da
    `_require_admin`)."""
    email, redirect = await _require_admin(request)
    if redirect:
        return redirect
    from . import oauth

    form = await request.form()
    cid = str(form.get("client_id") or "")
    esito = oauth.revoca_client(cid, by=email)
    if esito:
        return RedirectResponse("/admin/connettori?msg=Connettore+revocato&kind=ok",
                                status_code=303)
    if esito is False:
        return RedirectResponse("/admin/connettori?msg=Connettore+revocato+ma+NON+salvato+su+disco"
                                "%3A+al+riavvio+tornerebbe%2C+e+con+lui+i+suoi+gettoni+non+ancora+scaduti."
                                "+Controlla+lo+spazio+e+riprova&kind=err",
                                status_code=303)
    return RedirectResponse("/admin/connettori?msg=Connettore+non+trovato&kind=err",
                            status_code=303)


# ── /admin/temi — la mappa dei temi: qui il proprietario decide cosa esce ──────
# I file li scrive il job notturno di archive-mcp (tools/costruisci_temi.py). Qui si scrive solo
# marchi.json: archive-mcp ha il volume in sola lettura.

def _cartella_temi() -> Path:
    return Path(get_settings().archive_db_dir).parent / "temi"


def _scrivi_marchi(marchi: dict) -> None:
    f = _cartella_temi() / "marchi.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(marchi, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, f)


def _marchi_leggibili(f: Path) -> bool:
    try:
        return isinstance(json.loads(f.read_text(encoding="utf-8")), dict)
    except (OSError, ValueError):
        return False


async def temi_view(request: Request) -> Response:
    """I temi della mappa, con quelli da guardare in testa. GET mostra, POST marca."""
    email, redirect = await _require_admin(request)
    if redirect:
        return redirect
    cartella = _cartella_temi()
    marchi = _read_json(cartella / "marchi.json")
    if request.method == "POST":
        form = await request.form()
        tema, stato = str(form.get("tema") or ""), str(form.get("stato") or "")
        if not tema.isdigit() or stato not in ("libero", "riservato"):
            return RedirectResponse("/admin/temi?msg=Richiesta+non+valida&kind=err", status_code=303)
        # Un marchi.json che c'è ma non si legge (permessi, file toccato a mano) NON si riscrive:
        # `_read_json` lo dà vuoto, e salvare da lì cancellerebbe tutti gli altri «riservato».
        f_marchi = cartella / "marchi.json"
        if f_marchi.exists() and not _marchi_leggibili(f_marchi):
            audit({"event": "temi_marchio_err", "by": email, "error": "marchi_illeggibile"})
            return RedirectResponse(
                "/admin/temi?msg=" + quote_plus("Il file dei marchi c'è ma non si legge: non lo "
                                                "riscrivo, per non perdere le scelte già fatte")
                + "&kind=err", status_code=303)
        # il «libero» su un tema che tocca archivi riservati ricorda QUALI: se domani ne tocca
        # uno in più, torna da guardare (admin_core.marchio_per). Il tema si rilegge dalla mappa
        # sul disco: quali archivi tocca non lo decide chi manda la richiesta. Dal form arriva
        # solo che cosa era A SCHERMO (`visti`), e si ricorda l'intersezione: un ricalcolo fra la
        # pagina aperta e il clic non fa liberare un archivio che il proprietario non ha visto.
        mappa_ora = _read_json(cartella / "temi.json")
        del_tema = next((t for t in (mappa_ora.get("temi") or []) if isinstance(t, dict)
                         and str(t.get("id")) == tema), {})
        a_schermo = [n for n in str(form.get("visti") or "").split(",") if n]
        marchi[tema] = admin_core.marchio_per(del_tema, stato, a_schermo)
        _scrivi_marchi(marchi)
        audit({"event": "temi_marchio", "by": email, "status": stato, "target": tema})
        return RedirectResponse("/admin/temi?msg=Fatto&kind=ok", status_code=303)
    mappa = _read_json(cartella / "temi.json")
    temi = admin_core.temi_da_mostrare(mappa, marchi)
    righe = ""
    for t in temi:
        st = admin_core.stato_del_tema(t, marchi)
        tema_id = html.escape(str(t.get("id")))
        mesi = sorted(t.get("mesi", {}))
        quando = f"{mesi[0]} → {mesi[-1]}" if mesi else "—"
        etich = {"da_guardare": '<span class="dot warn"></span>da guardare: nascosto',
                 "riservato": '<span class="dot off"></span>riservato: nascosto',
                 "libero": '<span class="dot ok"></span>visibile alle sessioni'}[st]
        perche = ""
        if st == "da_guardare" and t.get("ancora"):
            perche = (f'<br><span class="muted">somiglia a «{html.escape(str(t.get("ancora", "")))}» '
                      f'({float(t.get("quota_ancora", 0)):.0%} degli scambi)</span>')
        dentro = [str(n) for n in (t.get("riservati") or [])]
        if dentro:
            perche += ('<br><span class="muted">contiene scambi di archivi <b>riservati</b>: '
                       f'{html.escape(", ".join(dentro))}. «Libero» lo mostra alle sessioni sapendo di '
                       'questi, e di ciò che questi archivi vi aggiungeranno nelle notti dopo; se un '
                       'giorno ne tocca un altro torna da guardare</span>')
        bottoni = "".join(
            f'<form method="POST" action="/admin/temi" class="delform"><input type="hidden" name="tema" '
            f'value="{tema_id}"><input type="hidden" name="stato" value="{v}">'
            f'<input type="hidden" name="visti" value="{html.escape(",".join(dentro))}">'
            f'<button type="submit"{" class=danger" if v == "riservato" else ""}>{testo}</button></form>'
            for v, testo in (("libero", "Libero"), ("riservato", "Riservato")) if v != st)
        parole = html.escape(", ".join(t.get("parole", [])[:8]))
        righe += (f'<tr><td>{parole}</td><td>{int(t.get("scambi", 0))}<br><span class="muted">{html.escape(quando)}'
                  f'</span></td><td>{etich}{perche}</td><td>{bottoni}</td></tr>')
    if righe:
        tabella = ('<section><div class="tblwrap"><table><thead><tr><th>parole tipiche</th><th>scambi</th>'
                   f'<th>stato</th><th></th></tr></thead><tbody>{righe}</tbody></table></div></section>')
    else:
        tabella = ('<section><p class="muted">La mappa non è ancora stata calcolata: mettete i DB in '
                   '<code>ARCHIVE_TEMI_DB</code> nel <code>.env</code> e lanciate '
                   '<code>vps1777 indice-notturno --temi</code>.</p></section>')
    perimetro = html.escape(", ".join(mappa.get("perimetro", [])) or "—")
    body = f"""
<header>
  <h1>vps1777 <em>admin</em> · temi</h1>
  <div class="who">{html.escape(email)}</div>
</header>
<section>
  <div class="kicker">di cosa si è parlato · calcolata {html.escape(str(mappa.get("generato", "—")))}</div>
  <p class="muted">Su: {perimetro}. Le sessioni vedono solo i temi liberi, col tool <code>temi</code>, e sanno
  quanti ne sono nascosti. Un tema che somiglia a vita privata, salute, lavoro cercato o soldi nasce «da guardare»,
  nascosto finché non decidi. Riservato nasconde il tema dalla mappa, non i messaggi: restano nell'archivio e nelle
  ricerche. Le etichette le calcola la macchina, e i temi restano gli stessi fra un ricalcolo e l'altro.</p>
</section>
{tabella}
"""
    flash = request.query_params.get("msg", "").replace("+", " ")
    kind = "err" if request.query_params.get("kind") == "err" else "ok"
    return _layout("temi", body, current="temi", flash=flash, flash_kind=kind, csrf=_csrf_token(email))


async def secrets_view(request: Request) -> Response:
    email, redirect = await _require_admin(request)
    if redirect:
        return redirect
    s = get_settings()
    status = _read_json(Path(s.onboarding_dir) / "secrets_status.json")
    secrets = status.get("secrets", [])
    if secrets:
        rows = ""
        for it in secrets:
            over = it.get("overdue")
            badge = (f'<span class="dot {"warn" if over else "ok"}"></span>'
                     f'{"da ruotare" if over else "ok"}')
            rows += (
                f'<tr><td><code>{html.escape(str(it.get("name", "")))}</code><br>'
                f'<span class="muted">{html.escape(str(it.get("label", "")))}</span></td>'
                f'<td>{it.get("age_days", "?")}g <span class="muted">/ max {it.get("max_age_days", "?")}g</span></td>'
                f'<td>{badge}</td>'
                f'<td><span class="muted">{html.escape(str(it.get("note", "")))}</span></td></tr>'
            )
        table = ('<section><div class="tblwrap"><table><thead><tr><th>secret</th><th>età</th><th>stato</th>'
                 f'<th>rotazione</th></tr></thead><tbody>{rows}</tbody></table></div></section>')
        checked = html.escape(str(status.get("checked_at", "")))
        status_html = f'<div class="kicker">ultimo check: {checked}</div>'
    else:
        table = ""
        status_html = ('<div class="kicker"><span class="dot off"></span>stato non ancora '
                       'disponibile — gira <code>vps1777 secrets-status</code> sull\'host</div>')
    body = f"""
<header>
  <h1>vps1777 <em>admin</em> · secrets</h1>
  <div class="who">{html.escape(email)}</div>
</header>
{status_html}
{table}
<section>
  <div class="kicker">come ruotare</div>
  <p class="muted">La rotazione è guidata da CLI sull'host (mostra la nuova, la salvi nel password manager). Un check giornaliero avvisa su Telegram i secret oltre soglia (dalla Mini App puoi posticipare il promemoria).</p>
  <pre>cd &lt;cartella del repo&gt; && sudo -u &lt;utente operatore&gt; ./tools/rotate-secret.sh &lt;nome&gt;</pre>
  <p class="muted">Nell'installazione standard: <code>cd /home/vps1777/vps1777 && sudo -u vps1777 ./tools/rotate-secret.sh &lt;nome&gt;</code>.</p>
  <p class="muted">Attenzione: ruotare <code>oauth_signing_secret</code> invalida tutti i token, anche i refresh token: i connettori claude.ai vanno riautorizzati (le URL non cambiano); <code>gateway_secret</code> cambia le URL MCP (vanno ri-aggiunti su claude.ai). Nessun secret si ruota da solo: <code>rotate-secret.sh</code> copre <code>gateway_secret</code>, <code>oauth_signing_secret</code>, <code>admin_password</code> (vuoto = la genera forte) e <code>telegram_bot_token</code> (il token nuovo lo generi prima su @BotFather; lo script rideriva la chiave della Mini App); <code>archive_desc_secret</code> e i token Cloudflare si ruotano a mano, come dice la colonna «rotazione». La policy password impone min 16, ≥3 classi, niente pattern comuni.</p>
</section>
"""
    return _layout("secrets", body, current="secrets", csrf=_csrf_token(email))
