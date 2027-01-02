"""Entry point archive-mcp: avvia FastMCP streamable-http."""
from __future__ import annotations

import logging
import sys
import time
import threading
from pathlib import Path

from . import db, semantica
from .server import mcp
from .settings import get_settings


def main() -> None:
    s = get_settings()
    logging.Formatter.converter = time.gmtime      # l'ora dei log in UTC, con la Z
    logging.basicConfig(
        level=s.log_level.upper(),
        datefmt="%Y-%m-%dT%H:%M:%S",
        format="%(asctime)sZ %(levelname)s [%(name)s] %(message)s",
        stream=sys.stdout,
    )
    log = logging.getLogger("archive-mcp")
    log.info("vps1777-archive-mcp starting")
    log.info("listen=%s:%s stateless=%s", s.archive_http_host, s.archive_http_port, s.fastmcp_stateless_http)

    # Riscaldamento del memo di describe(): senza, la PRIMA describe dopo un
    # riavvio paga la scansione completa (74,6 s misurati il 28/08/2026) in
    # faccia al primo client, che riceve un timeout. Un thread daemon la paga
    # qui, in avvio, senza bloccare né il server né l'healthcheck.
    # P2 (11/10/2026): il modello di embedding si carica qui, se c'è un indice che lo userà,
    # e il log dice quanto ci ha messo. Prima lo pagava la prima search_ibrida.
    # Poi, nello stesso thread, i vettori di chi possiede l'archivio (02/01/2027).
    def scalda() -> None:
        semantica.riscalda_modello(Path(s.archive_model_dir), indici=len(db._indici_disponibili()))
        db.riscalda_vettori()
    threading.Thread(target=scalda, name="modello-warmup", daemon=True).start()
    threading.Thread(target=db.describe, name="describe-warmup", daemon=True).start()

    # host/port/stateless sono già nel costruttore FastMCP (server.py)
    mcp.run(transport="streamable-http")


if __name__ == "__main__":
    main()
