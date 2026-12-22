"""coda_indice — chi aspetta la costruzione dell'indice per senso, e com'è andata (22/12/2026).

Sul modello di `coda_ingest`: il gateway scrive un intent, non costruisce niente. Un file per DB in
`onboarding/indice_coda/`; lo lavora il giro notturno (`vps1777 indice-notturno`), che rivalida ciò
che legge, toglie la voce a indice pronto e scrive in `onboarding/indice_esiti/<db>.json` com'è
andato l'ultimo tratto. I nomi delle cartelle sono quelli di tools/vps1777.py (una prova li confronta).

Solo stdlib: lo usano la pagina admin, la Mini App e i test.
"""
from __future__ import annotations

import time
from pathlib import Path

from .coda_ingest import DB_RE, _leggi, _scrivi_json

CODA = "indice_coda"
ESITI = "indice_esiti"


def _voce(onboarding_dir: str | Path, cartella: str, db: str) -> Path:
    if not DB_RE.match(db):
        raise ValueError(f"nome DB non valido: {db!r}")
    return Path(onboarding_dir) / cartella / f"{db}.json"


def accoda(onboarding_dir: str | Path, db: str, *, by: str = "") -> None:
    """Mette `db` in coda. Chi c'è già resta com'è: la data della richiesta è la prima."""
    p = _voce(onboarding_dir, CODA, db)
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.is_file():
        _scrivi_json(p, {"db": db, "chi": by[:80],
                         "quando": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})


def togli(onboarding_dir: str | Path, db: str) -> bool:
    """Toglie `db` dalla coda. Il lavoro già fatto resta nel volume: riaccodandolo riprende."""
    try:
        _voce(onboarding_dir, CODA, db).unlink()
    except (OSError, ValueError):
        return False
    return True


def dimentica(onboarding_dir: str | Path, db: str) -> None:
    """Il DB è stato eliminato: via la richiesta e l'esito, che direbbero di un DB che non c'è (o,
    peggio, di uno nuovo caricato con lo stesso nome)."""
    togli(onboarding_dir, db)
    try:
        _voce(onboarding_dir, ESITI, db).unlink()
    except (OSError, ValueError):
        pass


def stato(onboarding_dir: str | Path, db: str) -> dict:
    """{in_coda, esito?, quando?, messaggi?, su?, fallite_di_fila?, motivo?} per la pagina."""
    try:
        in_coda = _voce(onboarding_dir, CODA, db).is_file()
        p = _voce(onboarding_dir, ESITI, db)
        esito = _leggi(p)
        if esito is None and p.is_file():       # c'è e non si legge (di root, rotto): si dice, non si tace
            return {"in_coda": in_coda, "esito": "esito illeggibile"}
    except (OSError, ValueError):
        return {"in_coda": False}
    esito = esito or {}
    # I numeri sono numeri o niente: un testo al loro posto non deve far cadere la pagina
    numeri = {k: esito[k] for k in ("messaggi", "su", "fallite_di_fila")
              if type(esito.get(k)) is int and esito[k] > 0}
    return {"in_coda": in_coda, **numeri,
            **{k: str(esito[k]) for k in ("esito", "quando", "motivo") if esito.get(k)}}
