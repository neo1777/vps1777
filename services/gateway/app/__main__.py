"""Entry point: avvia uvicorn con app Starlette."""
from __future__ import annotations

import logging
import sys

import uvicorn
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware

from . import archive_indexer, oauth
from . import audit as audit_mod
from .asgi_security import (
    BODY_CAP_DEFAULT,
    BodyCapASGI,
    SecurityHeadersASGI,
    is_cors_scoped_path,
)
from .routes import routes
from .settings import get_settings


class ScopedCORS:
    """CORSMiddleware applicato SOLO ai path che fanno davvero CORS cross-origin
    (discovery + core OAuth + Mini App /app) — vedi is_cors_scoped_path (H31).

    Perché non montarlo globale: con allow_credentials=True e claude.ai in
    allowlist, un CORS su TUTTA l'app lascerebbe claude.ai leggere le risposte di
    /admin (cookie dell'admin) via richiesta credenziata cross-origin. /admin è
    same-origin e già protetto da CSRF: non deve rispondere a preflight né
    esporre header CORS. Idem il proxy MCP (Bearer, non browser). Per i path
    fuori scope si va diritti all'app: nessun header CORS, nessun preflight."""

    def __init__(self, app, **cors_kwargs) -> None:
        self.plain = app
        self.cors = CORSMiddleware(app, **cors_kwargs)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and is_cors_scoped_path(scope.get("path", "")):
            await self.cors(scope, receive, send)
        else:
            await self.plain(scope, receive, send)


def build_app() -> Starlette:
    s = get_settings()
    # PRIMA di qualunque scrittura e di chi legge il registro: toglie dalle righe già scritte
    # i segreti che fino al 13/12/2026 ci finivano (vedi `audit.ripulisci_dai_segreti`).
    audit_mod.ripulisci_dai_segreti()
    oauth.all_avvio()      # i connettori di prima della tappa 1 del login: legati una volta
    middleware = [
        Middleware(SecurityHeadersASGI, hsts=s.gateway_public_base.startswith("https://")),
        # Tetto sul body PRIMA che il body diventi un file (voce 92118d4e). Sta
        # DENTRO SecurityHeadersASGI di proposito: così anche la 413 esce con gli
        # header di sicurezza, invece di essere l'unica risposta nuda dell'app.
        # `upload_max` è lo stesso tetto che admin.py già applica a valle
        # (MAX_UPLOAD_BYTES): qui non si stringe la policy, si sposta il punto in
        # cui viene fatta rispettare — dal disco, alla connessione.
        Middleware(BodyCapASGI,
                   default_max=BODY_CAP_DEFAULT,
                   upload_max=archive_indexer.MAX_UPLOAD_BYTES),
        Middleware(
            ScopedCORS,
            # niente fallback wildcard: con allow_credentials=True un `["*"]`
            # accoppiato ai cookie è pericoloso. Origine non configurata → CORS
            # spento (lista vuota, fail-closed). Il default è ["https://claude.ai"].
            allow_origins=s.oauth_cors_origins,
            allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
            # allow_headers=["*"] resta, ma ora è confinato agli endpoint OAuth +
            # /app (via ScopedCORS): l'origine è comunque ristretta a claude.ai e
            # il wildcard non tocca più /admin. Stringere a una allowlist di
            # header rischierebbe di rompere il preflight di claude.ai (che può
            # inviare header non previsti) senza chiudere nulla in più.
            allow_headers=["*"],
            allow_credentials=True,
        ),
    ]
    return Starlette(routes=routes, middleware=middleware, debug=False)


def _da_registrare(r: logging.LogRecord) -> bool:
    """Il bot chiede le conferme di continuo (`/internal/conferme`, una riga ogni otto secondi):
    quelle andate bene non dicono niente e coprirebbero le altre. Si guarda il PERCORSO esatto, non
    il testo: con quello, chiunque scrivesse quel nome nella query sparirebbe dal registro.
    `args` di uvicorn: (chi, metodo, percorso con la query, versione, stato)."""
    a = r.args
    return not (isinstance(a, tuple) and len(a) == 5 and a[4] == 200
                and str(a[2]).split("?", 1)[0] == "/internal/conferme")


def main() -> None:
    s = get_settings()
    logging.basicConfig(
        level=s.log_level.upper(),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        stream=sys.stdout,
    )
    # reda i segreti dagli access-log PRIMA di qualunque richiesta: il
    # gateway_secret vive nel path del proxy MCP → non deve finire in chiaro.
    from .logredact import install as _install_redact
    from .logredact import segreti_da_redigere
    _da_togliere, _corti, _mancanti = segreti_da_redigere(s)
    _install_redact(_da_togliere)
    logging.getLogger("uvicorn.access").addFilter(_da_registrare)

    log = logging.getLogger("gateway")
    log.info("vps1777-gateway starting")
    log.info("public_base=%s", s.gateway_public_base or "(none)")
    log.info("upstreams=%s", s.gateway_upstreams)
    # l'indirizzo non si scrive nel log (un dato della persona senza un motivo per stare lì):
    # per chi legge l'avvio conta solo se c'è
    log.info("oauth_required=%s admin_email=%s", s.oauth_required,
             "(set)" if s.admin_email else "(none)")
    if _corti:
        log.warning("segreti troppo corti per essere tolti dai registri e dall'audit: %s",
                    ", ".join(_corti))
    if _mancanti:
        log.warning("segreti che le impostazioni non espongono, quindi NON tolti dai registri "
                    "e dall'audit: %s", ", ".join(_mancanti))
    if not s.effective_gateway_secret:
        log.warning("GATEWAY_SECRET is EMPTY — proxy will reject all requests with 404")
    if not s.effective_signing_secret:
        log.warning("OAUTH_SIGNING_SECRET is EMPTY — JWT issuance will fail")
    elif len(s.effective_signing_secret.encode("utf-8")) < 32:
        log.warning("OAUTH_SIGNING_SECRET is shorter than 32 bytes — JWT issuance and "
                    "verification are REFUSED (rotate it: tools/rotate-secret.sh)")
    if not s.telegram_owner_id:
        log.warning("TELEGRAM_OWNER_ID not set (or malformed → coerced to 0) — "
                    "Mini App /app/auth denies EVERYONE (fail-closed). Set it to enable.")

    uvicorn.run(
        "app.__main__:build_app",
        host=s.gateway_host,
        port=s.gateway_port,
        factory=True,
        log_config=None,  # usa il root logger configurato sopra
        access_log=True,
        proxy_headers=True,
        # Ristretto (era "*", che si fidava dell'XFF da chiunque → IP client
        # spoofabile). Default 127.0.0.1: fidati dell'XFF solo dal proxy locale.
        forwarded_allow_ips=s.gateway_forwarded_allow_ips,
        limit_concurrency=s.gateway_limit_concurrency,
    )


if __name__ == "__main__":
    main()
