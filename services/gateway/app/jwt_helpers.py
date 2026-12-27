"""
Helpers per emettere e verificare JWT con `typ` separati (sicurezza boundary).

typ:
  - "access"   — Bearer per /<SECRET>/<service>/mcp via claude.ai
  - "refresh"  — token long-lived per rinnovo access (claude.ai)
  - "admin"    — cookie del pannello /admin/*
  - "miniapp"  — JWT short-lived per Telegram Mini App
  - "attesa"   — il browser che ha dato la password e aspetta la conferma su Telegram (accesso.py):
                 non è una sessione
"""
from __future__ import annotations

import secrets as pysecrets
import time
from typing import Any

import jwt

from .settings import get_settings


VALID_TYPS = {"access", "refresh", "admin", "miniapp", "csrf", "attesa", "browser"}


class JWTError(Exception):
    pass


# HS256 vuole una chiave di almeno 256 bit (RFC 7518 §3.2). `deploy.sh` e la rotazione ne
# generano una da 48 byte casuali; questo tetto ferma il valore corto messo a mano, con cui i
# token si potrebbero firmare provando le chiavi una per una.
MIN_BYTE_SEGRETO = 32


def _segreto() -> str:
    secret = str(get_settings().effective_signing_secret or "")
    if not secret:
        raise JWTError("OAUTH_SIGNING_SECRET non configurato")
    if len(secret.encode("utf-8")) < MIN_BYTE_SEGRETO:
        raise JWTError(f"OAUTH_SIGNING_SECRET troppo corto: servono almeno {MIN_BYTE_SEGRETO} byte")
    return secret


def issue(
    *,
    typ: str,
    sub: str,
    aud: str,
    ttl: int,
    extra: dict[str, Any] | None = None,
) -> str:
    if typ not in VALID_TYPS:
        raise JWTError(f"typ '{typ}' non valido")
    s = get_settings()
    secret = _segreto()
    now = int(time.time())
    payload: dict[str, Any] = {
        "iss": s.gateway_public_base,
        "sub": sub,
        "aud": aud,
        "typ": typ,
        "iat": now,
        "exp": now + ttl,
        # `jti` d'ufficio su OGNI token (H20). Un token senza identificatore non
        # è REVOCABILE: puoi solo aspettare che scada. Generarlo qui — e non nel
        # chiamante — significa che nessuno può dimenticarselo, oggi o quando
        # aggiungerà un nuovo `typ`. Chi ne vuole uno proprio (oauth.py, che deve
        # ricordarsi il jti del refresh per la rotazione) lo passa in `extra` e
        # vince, perché l'update arriva dopo.
        "jti": pysecrets.token_urlsafe(16),
    }
    if extra:
        payload.update(extra)
    return jwt.encode(payload, secret, algorithm="HS256")


def verify(
    token: str,
    *,
    expected_typ: str,
    expected_aud: str | None = None,
) -> dict[str, Any]:
    if expected_typ not in VALID_TYPS:
        raise JWTError(f"expected_typ '{expected_typ}' non valido")
    secret = _segreto()
    options = {"verify_aud": expected_aud is not None}
    try:
        claims: dict[str, Any] = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            audience=expected_aud,
            options=options,
        )
    except jwt.PyJWTError as exc:
        raise JWTError(str(exc)) from exc
    # boundary: rifiuta token di tipo diverso
    if claims.get("typ") != expected_typ:
        raise JWTError(
            f"typ mismatch: atteso '{expected_typ}', ricevuto '{claims.get('typ')}'"
        )
    return claims
