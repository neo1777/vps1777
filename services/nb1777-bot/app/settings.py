from __future__ import annotations

from functools import lru_cache
import logging
from pathlib import Path
from typing import Annotated

from pydantic import BeforeValidator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _read_file(value: str | None) -> str:
    if not value:
        return ""
    p = Path(value)
    try:
        return p.read_text(encoding="utf-8").strip()
    except OSError as exc:
        # Indicato e non leggibile non è «non configurato»: lo si dice, col percorso.
        logging.getLogger(__name__).warning("il file %s non si legge (%s): valore vuoto", value, type(exc).__name__)
        return ""


SecretFromFile = Annotated[str, BeforeValidator(_read_file)]


def _int_or_zero(value: object) -> int:
    """TELEGRAM_OWNER_ID="" (env non settata) → 0, invece di ValidationError."""
    if value is None or value == "":
        return 0
    try:
        return int(value)  # type: ignore[arg-type]
    except (ValueError, TypeError):
        logging.getLogger(__name__).warning(
            "TELEGRAM_OWNER_ID non è un numero: lo tratto come non impostato (il bot non risponde a nessuno)")
        return 0


IntOrZero = Annotated[int, BeforeValidator(_int_or_zero)]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(case_sensitive=False, extra="ignore")

    telegram_bot_token_file: SecretFromFile = ""
    telegram_bot_token: str = ""
    telegram_owner_id: IntOrZero = 0
    gateway_public_base: str = ""
    # Il profilo NotebookLM (cookie Google) NON è più montato qui (H6): lo
    # possiede nb1777-mcp. Il bot gli chiede «c'è un profilo?», preleva la sua coda
    # degli avvisi e manda l'ack del bottone, col segreto condiviso. Dalla #782 (H117)
    # il bot sta sulla rete del solo gateway: le tre chiamate passano dal gateway, che
    # le inoltra (`/internal/nb1777/*` in services/gateway/app/routes.py). Fino al
    # 20/12/2026 qui c'era `http://nb1777-mcp:8003`, che dalla rete del bot non si
    # risolveva più.
    nb1777_via_gateway: str = "http://gateway:8080/internal/nb1777"
    # la coda degli avvisi del gateway (un connettore OAuth appena autorizzato): stesso
    # contratto e stesso segreto di quella di nb1777-mcp. Vuoto = non la si legge.
    gateway_internal_base: str = "http://gateway:8080"
    gateway_secret_file: SecretFromFile = ""
    gateway_secret: str = ""   # override via env in dev
    log_level: str = "INFO"

    @property
    def effective_token(self) -> str:
        return self.telegram_bot_token or self.telegram_bot_token_file

    @property
    def effective_gateway_secret(self) -> str:
        return self.gateway_secret or self.gateway_secret_file


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
