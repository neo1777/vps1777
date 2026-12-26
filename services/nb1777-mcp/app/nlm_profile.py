"""
Il profilo NotebookLM (i cookie di sessione Google) — chi lo possiede lo scrive.

Fra i servizi in esercizio, nb1777-mcp è l'unico che monta il volume `nlm-auth`:
il gateway (che è l'unico esposto su Internet) e il bot non ci arrivano più, né in
lettura né in scrittura (finding H6). Loro chiedono qui, via endpoint interno.
Lo montano in sola lettura anche due lavori a tempo, che non sono servizi: il
backup (lo cifra con la chiave pubblica `age`) e il check settimanale delle
scadenze (`busybox --network none`, legge solo l'mtime dei cookie). Vedi
SECURITY.md — e `tools/tests/test_nlm_auth_montaggi.py`, che tiene insieme
questa frase e i montaggi veri.

Formato: la CLI `nlm` (dalla 0.7; verificato fino alla 0.12, che aggiunge solo chiavi in
`metadata.json`) salva l'auth come cartella `profiles/default/`
(`cookies.json` + `metadata.json`), non come un singolo `auth.json`. Si carica un
tar.gz di quella cartella. Dalla 0.15 il login può essere cifrato (`credentials.enc`,
modalità «protected»): quel tar si rifiuta con la ricetta per riaverlo in chiaro.

Modulo stdlib-only e senza dipendenze dal server: si testa da solo.
"""
from __future__ import annotations

import gzip
import io
import json
import shutil
import tarfile
import zlib
from datetime import datetime, timezone
from pathlib import Path

# Il file che rende il profilo "valido": senza questo, non c'è auth.
COOKIES_REL = Path("profiles") / "default" / "cookies.json"
PENDING_FLAG = "AUTH_PENDING.flag"

# S6 (05/10/2026): dalla 0.15 `nlm login` propone la modalità «protected», che cifra il
# login con una chiave nel portachiavi del PC. Nella cartella resta solo questo file, e
# la VPS non ha la chiave per aprirlo: serve il profilo in chiaro.
CIFRATO_REL = Path("profiles") / "default" / "credentials.enc"
MSG_PROTETTO = (
    "il profilo è cifrato nel portachiavi del PC (modalità «protected» di nlm): la VPS "
    "non lo può aprire. Sul PC: `nlm auth storage set file`, poi rifai il tar.gz e "
    "caricalo di nuovo (per un login nuovo: `nlm login --storage file`)."
)

# Tetti sul DECOMPRESSO. Il gateway limita il tar a 5 MB, ma è il *compresso*:
# un tar.gz di 5 MB può espandersi in gigabyte (tar-bomb) e riempire il volume.
# Un profilo nlm vero è qualche decina di KB — questi tetti sono larghissimi.
MAX_MEMBER_BYTES = 16 * 1024 * 1024   # 16 MB per singolo file
MAX_TOTAL_BYTES = 64 * 1024 * 1024    # 64 MB in tutto
_CHUNK = 64 * 1024


def profile_status(auth_dir: Path) -> dict:
    """Stato del profilo — ciò che gateway e bot possono sapere senza vedere i cookie."""
    has_cookies = (auth_dir / COOKIES_REL).is_file()
    pending = (auth_dir / PENDING_FLAG).exists()
    return {
        "ok": has_cookies and not pending,
        "has_cookies": has_cookies,
        "pending": pending,
    }


# S9 (05/10/2026): Google dà a SID (e a __Secure-1PSID) una scadenza di 400 giorni dal
# login. La scadenza meno 400 giorni è la nascita della sessione: il 05/10 combaciava al
# secondo col login del 02/10. È un'euristica dichiarata, ma non si azzera quando `nlm`
# riscrive il file per conto suo, come faceva l'mtime.
_COOKIE_DI_SESSIONE = ("SID", "__Secure-1PSID")
_DURATA_SID_S = 400 * 86400


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def eta_sessione(auth_dir: Path) -> dict | None:
    """{nata_il, ultimo_refresh} della sessione Google, o None senza un profilo leggibile.

    `nata_il` = scadenza di SID meno 400 giorni (None se SID manca); `ultimo_refresh` =
    l'ultima volta che il file è stato scritto, da un caricamento o da `nlm`. Legge solo
    nomi e scadenze: i valori dei cookie non escono mai da qui."""
    p = auth_dir / COOKIES_REL
    try:
        cookies = json.loads(p.read_text(encoding="utf-8"))
        mtime = p.stat().st_mtime
    except (OSError, ValueError):
        return None
    if not isinstance(cookies, list):
        return None
    scadenze = [c["expires"] for c in cookies
                if isinstance(c, dict) and c.get("name") in _COOKIE_DI_SESSIONE
                and isinstance(c.get("expires"), (int, float)) and c["expires"] > 0]
    return {
        "nata_il": _iso(max(scadenze) - _DURATA_SID_S) if scadenze else None,
        "ultimo_refresh": _iso(mtime),
    }


def _leggi_fino_in_fondo(tar: tarfile.TarFile) -> None:
    """L'impronta che dice se il gzip è integro sta alla FINE, e `tarfile` si ferma prima: senza, un
    archivio con byte rovinati nel mezzo si installava come buono (26/12/2026)."""
    resto = 0
    while tar.fileobj is not None and (chunk := tar.fileobj.read(_CHUNK)):
        resto += len(chunk)
        if resto > MAX_TOTAL_BYTES:
            raise ValueError("il tar porta troppi dati oltre al profilo: tar sospetto")


def _extract_into(content: bytes, dest: Path) -> int:
    """
    Estrae i file sotto `profiles/` da un tar.gz NON FIDATO. Ritorna il #file.

    Difese (l'archivio arriva dall'esterno, via upload):
    - solo file regolari → niente symlink/hardlink/device (no symlink attack);
    - niente path assoluti né `..` → niente traversal fuori da `dest`;
    - si ignora tutto ciò che non sta sotto `profiles/`;
    - **tetti sul DECOMPRESSO** (per-file e cumulativo) → una tar-bomb non
      riempie il disco: il cap a monte è sul tar *compresso* (5 MB), che non dice
      nulla su quanto quel tar si espande. Si legge a blocchi e si conta;
    - permessi 600 sui file scritti.
    """
    n = 0
    total = 0
    with tarfile.open(fileobj=io.BytesIO(content), mode="r:gz") as tar:
        for m in tar.getmembers():
            if not m.isfile():
                continue
            name = m.name.lstrip("./")
            parts = Path(name).parts
            if name.startswith("/") or ".." in parts:
                raise ValueError(f"percorso non sicuro nel tar: {m.name}")
            if not parts or parts[0] != "profiles":
                continue
            # la dimensione DICHIARATA nell'header non è fidata: serve a fermare
            # subito i casi grossolani, ma poi si conta ciò che si legge davvero.
            if m.size > MAX_MEMBER_BYTES:
                raise ValueError(
                    f"file troppo grande nel profilo: {name} "
                    f"({m.size} byte, max {MAX_MEMBER_BYTES})"
                )
            f = tar.extractfile(m)
            if f is None:
                continue
            out = dest / name
            out.parent.mkdir(parents=True, exist_ok=True)
            written = 0
            with open(out, "wb") as fh:
                while True:
                    chunk = f.read(_CHUNK)
                    if not chunk:
                        break
                    written += len(chunk)
                    total += len(chunk)
                    if written > MAX_MEMBER_BYTES or total > MAX_TOTAL_BYTES:
                        raise ValueError(
                            "profilo troppo grande una volta decompresso "
                            f"(tetto: {MAX_TOTAL_BYTES} byte) — tar sospetto"
                        )
                    fh.write(chunk)
            out.chmod(0o600)
            n += 1
        _leggi_fino_in_fondo(tar)
    return n


def install_profile(content: bytes, auth_dir: Path) -> int:
    """
    Installa il profilo da un tar.gz. Ritorna il #file scritti.

    Non distruttivo: si estrae in una staging, si VALIDA, e solo allora si
    sostituisce il profilo buono (con rollback se lo swap fallisce). Un upload
    malformato lascia intatto il profilo già presente — così un errore non ti
    scollega da NotebookLM.

    Alza ValueError (messaggio per l'utente) se il tar non è un profilo valido.
    """
    if not content:
        raise ValueError("file vuoto")

    auth_dir.mkdir(parents=True, exist_ok=True)
    staging = auth_dir / ".upload-staging"
    prev = auth_dir / ".profiles-prev"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)

    try:
        try:
            n = _extract_into(content, staging)
        except (tarfile.TarError, EOFError, zlib.error, gzip.BadGzipFile) as exc:
            # EOFError e zlib.error: un caricamento interrotto a metà, o byte rovinati (26/12/2026: davano 500)
            raise ValueError(f"non è un tar.gz valido del profilo nlm, o è arrivato a metà ({exc})") from exc
        except (NotADirectoryError, IsADirectoryError, FileExistsError) as exc:
            raise ValueError("il tar usa lo stesso percorso come file e come cartella") from exc

        if not (staging / COOKIES_REL).is_file():
            if (staging / CIFRATO_REL).is_file():
                raise ValueError(MSG_PROTETTO)
            raise ValueError(
                "il tar non contiene profiles/default/cookies.json — hai taggato la cartella giusta?"
            )

        # swap: profiles/ vecchio da parte, nuovo al suo posto, vecchio via.
        dest = auth_dir / "profiles"
        shutil.rmtree(prev, ignore_errors=True)
        if dest.exists():
            dest.rename(prev)
        try:
            (staging / "profiles").rename(dest)
        except OSError:
            if prev.exists():          # rollback: rimetti quello di prima
                prev.rename(dest)
            raise
        shutil.rmtree(prev, ignore_errors=True)

        # profilo valido → l'auth non è più pendente
        flag = auth_dir / PENDING_FLAG
        if flag.exists():
            flag.unlink()
        return n
    finally:
        shutil.rmtree(staging, ignore_errors=True)
