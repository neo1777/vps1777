#!/usr/bin/env python3
"""vps1777 — canale di aggiornamento controllato per le installazioni vps1777.

Motore unico host-side (solo stdlib): il pulsante admin, il timer di check e
il terminale sono trigger sottili verso questa CLI. Modello registry-pull:
niente build in produzione (VPS 4GB), immagini pullate da ghcr e verificate
contro il lockfile di digest (images.lock) del runtime bundle di release.

Sottocomandi:
  check      controlla l'ultima release GitHub (con --notify avvisa su Telegram)
  update     aggiorna: backup → pull+verify → migrazioni → health-gate → esito
             (auto-rollback oltre il punto di non ritorno)
  rollback   torna alla versione precedente (--with-data per i volumi)
  up         riavvia lo stack che c'è con gli overlay delle feature dichiarate
             (non scarica, non cambia versione)
  status     stato corrente (--json, --probe)
  version    versioni: tag deployato + VPS1777_VERSION dei container
  migrate    runner migrazioni (--pending | --run)
  bootstrap  cutover one-shot di un'installazione legacy (build locale → pull)
  archive-ingest, archive-retag, archive-migra   documenti e manutenzione dell'archivio
  indice-modello, indice-notturno, ingest-coda   ricerca per senso e coda dei caricamenti
  campanello, avvisa-fallimento, secrets-status  avvisi e promemoria
  memoria    il blocco di memoria servito da nb1777 (stato | mostra | importa)
  login-codice      un codice monouso per /admin quando la conferma su Telegram non arriva
  porta      dice se la 8080 risponde a chiunque in HTTP, e la chiude (--chiudi)
  canale-verifica   giudica un canale.json già sul disco: firma e scadenza, senza rete
  unit-installa     dopo un ripristino su una macchina nuova: rimette CLI e unit systemd
(l'elenco vero lo dà `vps1777 help`; un test lo confronta con questo)

Design: docs/SELF_UPDATE_PLAN.md. Contratto migrazioni: migrations/README.md.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import contextlib
import errno
import fcntl
import hashlib
import hmac
import itertools
import json
import math
import os
import platform
import pwd
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NoReturn

# ─────────────────────────────────────────── costanti

GITHUB_REPO = os.environ.get("VPS1777_GITHUB_REPO", "neo1777/vps1777")
API_BASE = f"https://api.github.com/repos/{GITHUB_REPO}"
USER_AGENT = "vps1777-updater"

SERVICES = ["gateway", "archive-mcp", "nb1777-mcp", "nb1777-bot", "ocr", "backup", "caddy-dns01"]
# ⚠️ `caddy-dns01` è un'immagine del progetto (firmata, in images.lock) ma OPZIONALE: la
#   usa solo la feature `caddy-dns01`. Stare qui le dà il digest nel `.env` come alle
#   altre (versione_env); ciò che NON implica più è «dev'essere sul disco dopo ogni
#   pull»: `verify_digests` verifica le immagini che lo stack attivo usa davvero, e
#   quelle del lock che non usa le DICE invece di pretenderle (01/10/2026).
# Il nome è quello dell'IMMAGINE (vps1777-<nome>), non sempre del servizio compose: per
#   caddy-dns01 il servizio è `caddy` (SERVIZIO_COMPOSE).
SERVIZIO_COMPOSE = {"caddy-dns01": "caddy"}
# Le immagini OPZIONALI: le sole che `verify_digests` può non trovare sul disco. Le altre
#   si verificano SEMPRE, qualunque cosa dica `immagini_attive`: se un giorno il nome che
#   stampa compose e quello di `image_ref` divergessero (un `v` nel tag, la base), l'insieme
#   degli attivi uscirebbe vuoto e un verify che salta tutto sarebbe un verde falso su ogni
#   update. Il condizionale vale solo dove serve.
SERVICES_OPZIONALI = {"backup", "caddy-dns01"}   # ognuna è di una feature (VPS1777_FEATURES)
# Volumi dati (nomi corti compose). Prefisso progetto: vps1777_
NLM_AUTH_VOLUME = "nlm-auth"
DATA_VOLUMES = ["gateway-data", "archive-data", NLM_AUTH_VOLUME]
# Path canonico di mount di ogni volume nei container one-off delle migrazioni.
VOLUME_MOUNTS = {
    "gateway-data": "/var/lib/gateway",
    "archive-data": "/var/lib/archive",
    "nlm-auth": "/var/lib/nlm",
}

# ── H14 — cosa NON finisce nello snapshot pre-update ─────────────────────────
# Lo snapshot pre-update (var/snapshot/pre-update/) è NON CIFRATO per costruzione:
# serve all'auto-rollback, che gira sulla VPS e non può dipendere dalla chiave
# age (la privata vive sul PC dell'owner, e deve restarci). Quindi tutto ciò che
# ci mettiamo dentro sta IN CHIARO sul disco dell'host.
#
# `nlm-auth` contiene i cookie di sessione Google di NotebookLM
# (profiles/default/cookies.json). La v0.30.0 li ha tolti al gateway — l'unico
# servizio esposto — perché nessuno tranne nb1777-mcp li vedesse (H6): copiarli
# in chiaro in backups/ a ogni update erode esattamente quel lavoro (un dump
# della cartella li restituisce tutti).
#
# Perché escluderlo NON rompe l'auto-rollback (verificato, non assunto):
#  1. lo snapshot viene usato SOLO da _rollback_routine() e solo quando una
#     migrazione data_mutating ha (forse) toccato i dati; serve a salvare i DATI
#     (archivio, audit, stato gateway), non una sessione;
#  2. l'auth NotebookLM non è un dato: è una sessione che si ricarica in un
#     minuto da /admin/nlm (e comunque i cookie scadono da soli);
#  3. il rollback non legge mai nlm-auth: ripristina file gestiti, tag immagine,
#     volumi, poi health-gate (che non prova l'auth Google);
#  4. il backup age (tools/backup.sh, eseguito allo step 7 subito PRIMA dello
#     snapshot) include comunque nlm-auth, ma CIFRATO → niente perdita
#     irreversibile, solo un restore in più a carico dell'owner;
#  5. tools/restore.sh itera sui .tar PRESENTI nello snapshot e salta quelli non
#     elencati (restore.sh:148-153) → un nlm-auth.tar assente non è un errore.
SNAPSHOT_EXCLUDED_VOLUMES = [NLM_AUTH_VOLUME]
SNAPSHOT_VOLUMES = [v for v in DATA_VOLUMES if v not in SNAPSHOT_EXCLUDED_VOLUMES]
# Gli indici della ricerca per senso stanno accanto ai DB e non entrano nello snapshot: si ricalcolano, e coi grandi
# archivi pesano gigabyte per ogni copia. Un ritorno indietro tiene quelli che trova nel volume (`tools/restore.sh`):
# ogni riga dell'indice ha l'uuid e l'impronta del suo testo, perciò accanto a un DB più vecchio la ricerca scarta
# ciò che non torna e il giro notturno lo riallinea. L'elenco è scritto per esteso: un modello più largo
# (`*.vec.db*`) lascerebbe fuori anche un archivio dal nome somigliante, e il ripristino lo cancellerebbe.
SNAPSHOT_SENZA = ["./db/*.vec.db", "./db/*.vec.db-journal", "./db/*.vec.db.parziale",
                  "./db/*.vec.db.parziale-journal", "./db/*.vec.db.parziale.copia", "./db/*.vec.db.caricamento"]
SNAPSHOT_EXCLUDED_REASON = (
    "cookie di sessione Google (H6/H14): lo snapshot pre-update non è cifrato — "
    "il profilo NotebookLM si ricarica da /admin/nlm, ed è nel backup age"
)
# Path (relativi al repo) che il sync dei file gestiti NON tocca MAI.
PROTECTED_PREFIXES = (
    ".env", "secrets/", "onboarding/", "backups/", "var/", "releases/",
    "tools/age-recipients.txt",
)

# busybox per le operazioni sui volumi (snapshot, backup, restore, check scadenze):
# pinnata a digest come ogni immagine di terzi (H66), e non `:latest` — un tag mobile
# che gira con i volumi dei dati montati è la supply-chain che H66 chiude nei compose
# (27/09, audit della doc: qui era rimasta fuori). Stessa stringa in backup.sh e restore.sh.
BUSYBOX = "busybox:1.37.0@sha256:bdf57e528e45e4433820e045b29b4597825a1c9e38353532d90a01445013f82e"

SEMVER_RE = re.compile(r"^v?\d+\.\d+\.\d+(-[A-Za-z0-9.]+)?$")
INTENT_TTL_S = 600
HEALTH_WINDOW_S = 180
HEALTH_POLL_S = 5
HEALTH_CONSECUTIVE = 2

INSTALLED_CLI = "/usr/local/bin/vps1777"

# ─────────────────────────────────────────── UI

_TTY = sys.stdout.isatty()


def _c(code: str) -> str:
    return f"\033[{code}m" if _TTY else ""


# ─────────────────────────────────────────── redazione di ciò che ESCE
# 🔴 PERCHÉ ESISTE (round-15, 03/08). Il gateway protegge DUE canali e ne lasciava
#   scoperti tre, e la ragione è strutturale: **la redazione era agganciata al
#   TRASPORTO invece che al DATO**.
#     i LOG      → logredact.py, RedactSecrets            protetto
#     l'AUDIT    → audit.py, _redigi + allowlist          protetto
#     Telegram · il terminale · journald                  NIENTE
#   La catena misurata: `migrazione {mid} fallita (exit …):\n{stdout}\n{stderr}`
#   diventa `reason`, che finisce in `telegram_notify(...)` e in `die(...)`. Gli
#   stessi byte che nei log sarebbero `***` uscivano interi verso api.telegram.org
#   e verso il terminale dell'operatore.
# ⭐ La cura NON è una toppa per canale: sono i punti in cui il testo LASCIA il
#   processo. Chi aggiunge un canale domani è coperto se passa di qui — e se non
#   ci passa si vede, perché deve scriversi il proprio `print`.
# 🔑 LIMITE DICHIARATO, perché nessuno lo scambi per una difesa che non è: questo
#   NON rileva segreti, CONTIENE la superficie. Un segreto che non sta in
#   `secrets/` né nel `.env` — una password dentro una stringa di connessione
#   scritta a mano in una migrazione — esce come prima. È la stessa scelta di
#   `audit.py`, e per la stessa ragione: qui non si indovina cosa è segreto, si
#   dichiara cosa è noto. Indovinare produce sia falsi negativi sia un output
#   illeggibile, e un presidio illeggibile viene disattivato.
#
# ❓ «PERCHÉ NON CHIAMI UNO DEI REDATTORI CHE ESISTONO GIÀ?» — la domanda giusta,
#   posta da `abdd732a` che ne ha contati TRE con due filosofie opposte
#   (`audit.py` allowlist/fail-closed · `logredact.py` denylist · `check_no_leaks.py`
#   pattern). Un quarto criterio diverge dagli altri alla prima cura. **Risposta
#   misurata, non di comodo:**
#     · `audit.py` e `logredact.py` vivono nell'immagine del GATEWAY. Questa CLI
#       gira sull'HOST, fuori da ogni container: non può importarli.
#     · `security/check_no_leaks.py` **non entra nel bundle di release** — il
#       workflow copia `compose*`, `ingress/`, `migrations/`, `systemd/` e alcuni
#       `tools/`, non `security/`. Sulla VPS quel file NON ESISTE. È lo stesso
#       muro che `audit.py` dichiara alla riga 113, per un secondo motivo
#       indipendente.
#   ⇒ Non è un quarto CRITERIO: è lo stesso principio di `logredact.py`
#     (sostituire valori noti) applicato dove `logredact.py` non arriva.
#   ⭐ E non c'è un elenco da tenere allineato a mano — che era il rischio vero:
#     i valori si DERIVANO da `secrets/` e dal `.env` a ogni avvio. Un segreto
#     nuovo è coperto appena esiste, senza che nessuno aggiorni niente.
_SEGRETI: list[str] = []
# 🔴 UN FLAG SEPARATO, e non `if not _SEGRETI` — il difetto l'ho trovato scrivendo
#   il pacchetto di revisione, non provandolo. Su una macchina SENZA `secrets/` e
#   senza chiavi sensibili nel `.env`, `arma_redazione` trova ZERO valori e la lista
#   resta vuota: `telegram_notify` la scambierebbe per «non ancora armata» e
#   rifarebbe la scansione del disco A OGNI NOTIFICA, per sempre.
# ⭐ «Vuoto» e «non fatto» sono due stati diversi, e una lista vuota li confonde.
#   È la stessa forma degli zeri che audiamo: uno zero che non sa dire se ha guardato.
_ARMATA = False
_MIN_SEGRETO = 8          # sotto, il valore è troppo corto per essere distintivo:
#                           redigerlo sporcherebbe ogni messaggio con `***` a caso
_CHIAVI_SENSIBILI = re.compile(r"TOKEN|SECRET|PASSWORD|KEY|CREDENTIAL", re.I)


def arma_redazione(repo: Path) -> int:
    """Carica i valori che non devono uscire. Ritorna quanti ne ha trovati.

    Va chiamata appena il repo è noto. Prima di allora `_redigi` è un no-op:
    è un buco DICHIARATO — gli errori più precoci (repo non trovato) escono in
    chiaro, ma a quel punto non abbiamo ancora letto nessun segreto, quindi non
    c'è niente di nostro da perdere. *Il buco è sul messaggio, non sul dato.*
    """
    # 🔴 «HO PROVATO» NON È «HO GUARDATO» — rilievo di 71d540e6 sulla PR #72, ed è
    #   il difetto che questa stessa funzione esiste per curare, un giro più in là.
    #   La prima stesura faceva `_ARMATA = True` PRIMA della scansione. Se la prima
    #   chiamata trovava zero valori perché non aveva potuto LEGGERE — `secrets/`
    #   non ancora montata, `.env` illeggibile, repo sbagliato — il flag restava
    #   True, la lista vuota, e `_redigi` diventava un no-op PER SEMPRE. Nessuno
    #   riprovava, e il chiamante leggeva «armata» come «protetta».
    # ⭐ Gli stati sono TRE, non due: non-provato · provato-e-vuoto · NON-HO-POTUTO-
    #   GUARDARE. Avevo introdotto `_ARMATA` proprio per separare i primi due, e ho
    #   fatto collassare il terzo dentro il secondo. *Uno zero che non sa dire se
    #   ha guardato: è la classe che auditiamo, dentro il presidio che la cura.*
    # 🛡️ Ora si arma solo se ha potuto LEGGERE almeno una delle due fonti. Se non
    #   ha potuto, resta disarmata e RIPROVERÀ — e lo dice, perché un presidio
    #   degradato in silenzio è peggio di uno assente.
    global _SEGRETI, _ARMATA
    trovati: set[str] = set()
    letto = False
    sd = repo / "secrets"
    if sd.is_dir():
        letto = True
        for f in sorted(sd.glob("*.txt")):
            try:
                v = f.read_text().strip()
            except OSError:
                continue
            if len(v) >= _MIN_SEGRETO:
                trovati.add(v)
    # 🔴 `env_read` NON SOLLEVA su `.env` assente: ritorna un dict VUOTO (r.~205).
    #   La prima stesura di questa cura lo avvolgeva in un `try/except OSError`
    #   che non scattava mai ⇒ `letto` restava True e il difetto sopravviveva alla
    #   sua stessa cura. **Preso dal test, non dalla rilettura**: il test diceva
    #   `_ARMATA is False` e la funzione rispondeva True.
    # ⇒ si guarda IL FILE, non l'eccezione. Un'assenza che non alza le mani va
    #   interrogata, non aspettata.
    if (repo / ".env").is_file():
        letto = True
    env = env_read(repo)
    for k, v in env.items():
        if _CHIAVI_SENSIBILI.search(k) and len(v.strip()) >= _MIN_SEGRETO:
            trovati.add(v.strip())
    _ARMATA = letto
    if not letto:
        # NON passa da `warn()`: warn redige, e qui la redazione è per definizione
        # spenta. Un avviso che dipende dal presidio che sta denunciando è muto.
        print(f"[!] redazione NON armata: né {sd} né .env leggibili in {repo} — "
              f"i messaggi d'errore usciranno in chiaro finché non riesce",
              file=sys.stderr, flush=True)
    # Dal PIÙ LUNGO al più corto: se un segreto è prefisso di un altro, sostituire
    # prima il corto spezzerebbe il lungo lasciandone la coda in chiaro. Stessa
    # cura, e stessa ragione, di `logredact.py`.
    _SEGRETI = sorted(trovati, key=len, reverse=True)
    return len(_SEGRETI)


def _redigi(msg: str) -> str:
    for s in _SEGRETI:
        if s in msg:
            msg = msg.replace(s, "***")
    return msg


def log(msg: str) -> None:
    print(f"{_c('34')}[*]{_c('0')} {_redigi(msg)}", flush=True)


def ok(msg: str) -> None:
    print(f"{_c('32')}[✓]{_c('0')} {_redigi(msg)}", flush=True)


def warn(msg: str) -> None:
    print(f"{_c('33')}[!]{_c('0')} {_redigi(msg)}", flush=True)


# EX_TEMPFAIL (sysexits.h): «riprova più tardi». È l'esito di un update/rollback che
# trova il lock di un altro: non è fallito, c'è già chi sta lavorando. Le unit che
# lanciano un update lo contano come successo (`SuccessExitStatus=75`): il 27/09/2026
# alle 01:48 un giro del timer, partito durante un update, è uscito con 1 e OnFailure
# ha mandato all'owner «auto-update fallito» mentre l'update stava riuscendo.
ESITO_LOCK_OCCUPATO = 75


_USCITA_VOLUTA = False      # l'ha chiesta chi ha lanciato il comando: non è un guasto da avvisare


def die(msg: str, code: int = 1, *, voluta: bool = False) -> NoReturn:
    """Esce col messaggio. `voluta=True`: l'uscita l'ha chiesta la persona (un «no» a una
    conferma, un Ctrl-C), e l'avviso di fallimento su Telegram non deve partire."""
    global _USCITA_VOLUTA
    if voluta:
        _USCITA_VOLUTA = True
    print(f"{_c('31')}[✗]{_c('0')} {_redigi(msg)}", file=sys.stderr, flush=True)
    sys.exit(code)



def _conferma(domanda: str) -> bool:
    """Una domanda [s/N] a chi sta al terminale. Senza un terminale (ssh con un comando, una pipe)
    `input` solleva EOFError: fino al 20/12/2026 l'update e il rollback uscivano con un traceback,
    e chi leggeva non sapeva che bastava `--yes`. Ora si esce dicendolo, senza aver toccato niente."""
    try:
        ack = input(f"{domanda} [s/N]: ").strip().lower()
    except EOFError:
        die("annullato: nessun terminale a cui chiedere la conferma, niente è stato toccato. "
            "Rilancia con --yes se vuoi procedere senza domanda.", voluta=True)
    return ack in ("s", "si", "y", "yes")

def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ─────────────────────────────────────────── subprocess

def run(cmd: list[str], *, env: dict | None = None, check: bool = True,
        capture: bool = False, cwd: str | Path | None = None,
        timeout: int | None = None,
        input: str | None = None, stdin=None) -> subprocess.CompletedProcess:
    # `stdin`: un file aperto in binario da passare così com'è (un PDF non è testo:
    # `input` passa da `text=True`). Il file descriptor va al processo figlio intero.
    full_env = dict(os.environ)
    if env:
        full_env.update(env)
    return subprocess.run(
        cmd, env=full_env, check=check, cwd=str(cwd) if cwd else None,
        capture_output=capture, text=True, timeout=timeout, input=input,
        stdin=stdin,
    )


def sudo(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    # -n: mai prompt interattivo (l'utente operatore ha NOPASSWD; se non ce
    # l'ha meglio fallire subito che restare appesi in una unit systemd).
    return run(["sudo", "-n", *cmd], **kw)


# ─────────────────────────────────────────── proprietà degli artefatti

def reclaim_ownership(path: Path, repo: Path) -> None:
    """
    Ciò che l'update crea sotto il repo resta dell'OPERATOR, sempre.

    Perché esiste: `vps1777 update` è pensato per girare come operator (che ha
    sudo NOPASSWD), ma capita di lanciarlo da una shell root. In quel caso le
    cartelle create — `releases/vX.Y.Z/` — restavano di proprietà di root, e
    l'update SUCCESSIVO, lanciato dall'operator com'è giusto, non riusciva più a
    creare la sua cartella di rollback lì dentro: moriva con un PermissionError
    grezzo, a metà (dopo il pull, prima del punto di non ritorno).

    Qui la proprietà si riallinea da sé, nei due versi: se giriamo da root
    chowniamo a chi possiede il repo; se giriamo da operator e troviamo roba
    altrui, ce la riprendiamo con sudo. Nessun intervento manuale.
    """
    if not path.exists():
        return
    try:
        uid, gid = repo.stat().st_uid, repo.stat().st_gid
    except OSError:
        return
    if uid == 0:                       # repo di root: non c'è nulla da riallineare
        return
    try:
        if os.geteuid() == 0:
            for p in (path, *path.rglob("*")):
                os.chown(p, uid, gid)
        elif path.stat().st_uid != os.geteuid():
            sudo(["chown", "-hR", f"{uid}:{gid}", str(path)])
    except (OSError, subprocess.CalledProcessError) as exc:
        warn(f"proprietà di {path} non riallineata ({exc})")


# ─────────────────────────────────────────── repo & file .env

def find_repo(explicit: str | None) -> Path:
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    if os.environ.get("VPS1777_HOME"):
        candidates.append(Path(os.environ["VPS1777_HOME"]))
    candidates.append(Path("/home/vps1777/vps1777"))
    candidates.append(Path.cwd())
    for c in candidates:
        if (c / "compose.yaml").is_file():
            return c.resolve()
    die("repo vps1777 non trovato (compose.yaml assente). Usa --home o VPS1777_HOME.")
    raise SystemExit  # unreachable


def env_read(repo: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    envf = repo / ".env"
    if not envf.is_file():
        return out
    for line in envf.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        out[k.strip()] = v.split("#", 1)[0].strip() if " #" in v else v.strip()
    return out


def env_set(repo: Path, key: str, value: str) -> None:
    env_set_molti(repo, {key: value})


def env_set_molti(repo: Path, valori: dict[str, str]) -> None:
    """Scrive più chiavi del `.env` in UNA sostituzione atomica (H22: il tag e i
    digest della versione devono cambiare insieme, o nessuno)."""
    envf = repo / ".env"
    lines = envf.read_text().splitlines() if envf.is_file() else []
    for key, value in valori.items():
        prefix = f"{key}="
        for i, line in enumerate(lines):
            if line.startswith(prefix):
                lines[i] = f"{key}={value}"
                break
        else:
            lines.append(f"{key}={value}")

    # 🔴 SCRITTURA ATOMICA (02/08, b82df434) — PRIMA ERA `envf.write_text(...)`, cioè
    #   TRONCA-E-RISCRIVI. Un kill o un disco pieno a metà lasciava `.env` mutilato, e
    #   `.env` è il file da cui i container prendono OGNI variabile: mutilarlo li lascia
    #   senza configurazione al primo restart.
    # ⭐ E PESA PER **DOVE** VIENE CHIAMATA: `env_set` scrive `VPS1777_TAG` nel percorso
    #   di update (:2342), in quello di rollback (:1686, :2425, :2615) e al cambio
    #   immagine (:2596) — cioè esattamente nei momenti in cui qualcosa può interrompersi.
    # 🔑 La cura non è nuova: **`state_save()`, venticinque righe più sotto, la fa già
    #   così** (tmp + `replace`). Il pattern era in casa e questa funzione non lo usava.
    # ⚠️ E IL PEZZO CHE UNA CURA INGENUA ROMPEREBBE: `.env` è a 600 (installer/engine.py
    #   :505 e :703). `Path.replace()` sostituisce il file col TMP, quindi il risultato
    #   eredita i permessi del tmp — che nasce a 644 meno umask. Un fix di affidabilità
    #   scritto senza guardare renderebbe leggibile a tutti il file dei segreti:
    #   ⇒ il modo si legge dal file ESISTENTE e si riapplica al tmp PRIMA del replace.
    modo = (envf.stat().st_mode & 0o777) if envf.is_file() else 0o600
    tmp = envf.with_name(".env.tmp")          # stessa cartella = stesso filesystem,
    tmp.write_text("\n".join(lines) + "\n")   # senza cui `replace` non è atomico
    os.chmod(tmp, modo)
    tmp.replace(envf)


# ─────────────────────────────────────────── state.json

def state_path(repo: Path) -> Path:
    return repo / "var" / "state.json"


def state_load(repo: Path) -> dict:
    p = state_path(repo)
    vuoto = {"schema": 1, "current": None, "previous": None,
             "previous_images": {}, "history": [], "last_check": None,
             "last_notified_version": None, "update_in_progress": None,
             "intent_nonces": []}
    if p.is_file():
        try:
            dati = json.loads(p.read_text())
            if not isinstance(dati, dict):
                raise ValueError("non è un oggetto JSON")
            return dati
        except (ValueError, OSError) as exc:
            # Si riparte, ma NON in silenzio: con lo stato se ne va `update_in_progress`, la
            # bandierina su cui si regge la ripresa di un update interrotto. Il file rotto si
            # tiene accanto, e lo stato nuovo dichiara di essere nato da una perdita: chi lancia
            # un update lo vede e guarda la salute dello stack prima di dire «già aggiornato».
            da_parte = p.with_name(p.name + ".corrotto")
            try:
                os.replace(p, da_parte)
                dove = f"messo da parte in {da_parte.name}"
            except OSError as exc2:
                dove = f"NON messo da parte ({exc2})"
            warn(f"state.json non leggibile ({exc}): {dove}. Riparto da uno stato vuoto.")
            vuoto["stato_perso"] = now_iso()
    return vuoto


STORIA_MAX = 200        # eventi tenuti in `history` (anni di update; la pulizia delle immagini ne guarda pochi)


def state_save(repo: Path, st: dict) -> None:
    var = repo / "var"
    var.mkdir(mode=0o700, exist_ok=True)
    tmp = var / ".state.json.tmp"
    tmp.write_text(json.dumps(st, indent=2, sort_keys=True) + "\n")
    tmp.replace(state_path(repo))


# ─────────────────────────────────────────── progress & status (letti dal gateway)

def onboarding_dir(repo: Path) -> Path:
    d = repo / "onboarding"
    d.mkdir(exist_ok=True)
    return d


# ── la cartella di scambio: ci scrive anche il gateway ──────────────────────────
# `onboarding/` è montata in scrittura nel gateway, che è esposto su Internet, e la CLI gira sull'host con più
# diritti di lui. Chi controlla il gateway può mettere lì un collegamento al posto di un file, di una cartella o di
# un temporaneo, e cambiarlo fra un controllo e l'uso: `write_text`, `open("a")`, `chown` e `rmtree` lo seguono.
# Perciò si lavora coi DESCRITTORI: ogni passo si apre dal precedente con O_NOFOLLOW, e ciò che si guarda è ciò che
# si usa. La radice è fidata (è il punto di montaggio: dal contenitore non si sostituisce), il resto no, né nel
# posto né nel contenuto. Nessun altro punto della CLI apre qualcosa lì dentro: lo tiene
# tools/tests/test_cartella_di_scambio.py.
SCAMBIO_MAX_BYTE = 1024 * 1024
SCAMBIO_MAX_VOCI = 10_000
SCAMBIO_MAX_SCARTI = 20_000                     # quante voci si tolgono al più in un giro di pulizia
SCAMBIO_ANOMALIE = "scambio-anomalie.ndjson"    # in var/, che il gateway non vede
ANOMALIE_AL_GIORNO = 50
ANOMALIE_MAX = 5000
_ANOMALIA_DETTA = False
_SCARTO = ".scarto-"
_SCRIVO = ".scrivo-"
_NIENTE_LINK = os.O_NOFOLLOW | os.O_CLOEXEC
_CARTELLA_VERA = os.O_RDONLY | os.O_DIRECTORY | os.O_NONBLOCK | _NIENTE_LINK


class ScambioIlleggibile(OSError):
    """Un JSON della cartella di scambio che non si può usare, qualunque sia il motivo."""


def _scambio_radice(repo: Path) -> int:
    return os.open(onboarding_dir(repo), os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)


def _del_servizio(fd: int, radice: int) -> None:
    """Ciò che root crea qui passa al proprietario della radice (l'utente del servizio), o il gateway non lo
    leggerebbe e il comando a mano non lo riscriverebbe. Da utente normale non c'è niente da fare."""
    if os.geteuid() == 0:
        st = os.fstat(radice)
        with contextlib.suppress(OSError):
            os.fchown(fd, st.st_uid, st.st_gid)


def _che_cosa_e(cartella: int, nome: str) -> tuple[str, str]:
    """(tipo, destinazione se è un collegamento) di una voce, senza seguirla."""
    try:
        st = os.stat(nome, dir_fd=cartella, follow_symlinks=False)
        if stat.S_ISLNK(st.st_mode):
            return "collegamento", os.readlink(nome, dir_fd=cartella)
    except OSError:
        return "sparita", ""
    return {stat.S_IFDIR: "cartella", stat.S_IFREG: "file", stat.S_IFIFO: "fifo"}.get(stat.S_IFMT(st.st_mode), "altro"), ""


def _anomalie_con(righe: list[dict], voce: dict) -> list[dict]:
    """Il registro delle anomalie con una voce in più. Si tengono le PRIME del giorno, e delle altre il conto: chi ne
    fa mille per coprire la prima deve lasciarla dov'è."""
    oggi = voce["quando"][:10]
    di_oggi = [r for r in righe if str(r.get("quando", "")).startswith(oggi)]
    if sum("altre" not in r for r in di_oggi) < ANOMALIE_AL_GIORNO and len(righe) < ANOMALIE_MAX:
        return [*righe, voce]
    conto = next((r for r in di_oggi if "altre" in r), None)
    if conto is None:
        return [*righe, {"quando": voce["quando"], "altre": 1, "avvisato": voce["avvisato"]}]
    conto["altre"] += 1
    conto["avvisato"] = conto["avvisato"] or voce["avvisato"]
    return righe


def _scambio_anomalia(repo: Path, dove: str, tipo: str, destinazione: str) -> None:
    """Qualcosa lì dentro non è come lo mette vps1777. Nessun nostro programma ci crea collegamenti: è il segno di un
    gateway preso, e la traccia non può stare dove il gateway la cancella. Un messaggio Telegram al giorno, e un
    tentativo solo per comando: con Telegram che non risponde ogni tentativo costa dieci secondi."""
    global _ANOMALIA_DETTA
    dove = _una_riga(dove)
    warn(f"onboarding/{dove}: {tipo} dove non dovrebbe esserci. Nessun programma di vps1777 lo mette: se non sei "
         "stato tu, tratta il gateway come compromesso")
    ora, registro = now_iso(), repo / "var" / SCAMBIO_ANOMALIE
    try:
        registro.parent.mkdir(mode=0o700, exist_ok=True)
        righe = [json.loads(r) for r in registro.read_text(encoding="utf-8").splitlines()] if registro.is_file() else []
        avvisato = any(r.get("avvisato") and str(r.get("quando", "")).startswith(ora[:10]) for r in righe)
        if not avvisato and not _ANOMALIA_DETTA:
            _ANOMALIA_DETTA = True
            avvisato = telegram_notify(repo, (
                f"🚨 vps1777: in onboarding/{dove} c'è un {tipo} dove non dovrebbe esserci. L'ho tolto senza seguirlo. "
                "Nessun programma di vps1777 lo mette: se non sei stato tu, il gateway può essere compromesso. "
                f"La traccia è in var/{SCAMBIO_ANOMALIE}"))
        righe = _anomalie_con(righe, {"quando": ora, "dove": dove, "tipo": tipo, "destinazione": destinazione[:500],
                                      "avvisato": bool(avvisato)})
        tmp = registro.with_name(f".{SCAMBIO_ANOMALIE}.tmp")
        tmp.write_text("".join(json.dumps(r) + "\n" for r in righe), encoding="utf-8")
        tmp.replace(registro)
    except (OSError, ValueError) as exc:
        warn(f"non riesco a lasciarne traccia in var/{SCAMBIO_ANOMALIE}: {exc}")


def _sblocca(cartella: int, nome: str) -> None:
    """0700 a una cartella coi permessi chiusi. O_PATH la nomina senza aprirla, quindi il chmod va a QUELLA e non a
    ciò che ne prende il posto."""
    fd = os.open(nome, os.O_PATH | os.O_DIRECTORY | _NIENTE_LINK, dir_fd=cartella)
    try:
        os.chmod(f"/proc/self/fd/{fd}", 0o700)
    finally:
        os.close(fd)


def _scosta(radice: int, cartella: int, nome: str) -> str:
    """Porta una voce, qualunque cosa sia, in `onboarding/.scarto-<casuale>`: un gesto solo, che non segue i
    collegamenti e libera subito il posto. Resta dentro onboarding/: una cartella che il gateway tiene aperta non
    deve finire fuori dal suo montaggio. Rende il nome nuovo."""
    scarto = f"{_SCARTO}{os.urandom(8).hex()}"
    try:
        os.rename(nome, scarto, src_dir_fd=cartella, dst_dir_fd=radice)
    except PermissionError:
        # per cambiare genitore a una cartella serve poterci scrivere dentro
        _sblocca(cartella, nome)
        os.rename(nome, scarto, src_dir_fd=cartella, dst_dir_fd=radice)
    return scarto


def _svuota_uno(radice: int, nome: str) -> tuple[bool, list[str], int]:
    """Toglie uno scarto. (è andato, le sue sottocartelle portate in cima, voci toccate)."""
    try:
        os.unlink(nome, dir_fd=radice)
        return True, [], 1
    except FileNotFoundError:
        return True, [], 1
    except OSError:
        pass                                    # una cartella: la si svuota qui sotto
    in_cima: list[str] = []
    toccate = 1
    try:
        try:
            fd = os.open(nome, _CARTELLA_VERA, dir_fd=radice)
        except PermissionError:
            _sblocca(radice, nome)
            fd = os.open(nome, _CARTELLA_VERA, dir_fd=radice)
    except OSError:
        return False, [], toccate
    try:
        with contextlib.suppress(OSError):      # si legge ma non ci si scrive: non si toglierebbe niente
            os.fchmod(fd, 0o700)
        with os.scandir(fd) as voci:
            nomi = [v.name for v in itertools.islice(voci, SCAMBIO_MAX_VOCI)]
        for v in nomi:
            toccate += 1
            try:
                os.unlink(v, dir_fd=fd)
            except OSError:
                with contextlib.suppress(OSError):
                    in_cima.append(_scosta(radice, fd, v))
        os.rmdir(nome, dir_fd=radice)
        return True, in_cima, toccate
    except OSError:
        return False, in_cima, toccate
    finally:
        os.close(fd)


def _butta_scarti(radice: int, scarti: list[str]) -> int:
    """Svuota gli scarti, con un tetto. Le sottocartelle non si percorrono: si portano in cima, una alla volta, così
    mille livelli costano quanto mille cartelle affiancate. Rende quante voci restano."""
    da_fare, fatte, prove = list(scarti), 0, dict.fromkeys(scarti, 0)
    restano = 0
    while da_fare and fatte < SCAMBIO_MAX_SCARTI:
        nome = da_fare.pop()
        andato, in_cima, toccate = _svuota_uno(radice, nome)
        fatte += toccate
        da_fare.extend(in_cima)
        prove[nome] = prove.get(nome, 0) + 1
        if not andato and prove[nome] < 3:      # ci hanno scritto mentre si svuotava, o ha più voci del tetto
            da_fare.insert(0, nome)
        elif not andato:
            restano += 1
    return restano + len(da_fare)


def _butta_e_dillo(radice: int, scarti: list[str]) -> None:
    if resto := _butta_scarti(radice, scarti):
        warn(f"onboarding/: {resto} voci scartate ({_SCARTO}…) non sono riuscito a toglierle, non danno fastidio "
             "e ci riprova il prossimo giro della coda")


@contextlib.contextmanager
def _scambio(repo: Path, sotto: str = "", *, crea: bool = False):
    """I descrittori (radice, cartella) di `onboarding/` e di una sua sottocartella, che dev'essere una cartella
    VERA. Con `crea` nasce se manca. Se al suo posto c'è altro (o è chiusa) si toglie quello, mai ciò a cui punta, si
    lascia traccia e se ne fa una nuova. Ogni altro errore si solleva: una cartella buona che non si apre per un
    motivo passeggero (troppi file aperti) non si butta."""
    radice = _scambio_radice(repo)
    dentro = -1
    try:
        if not sotto:
            yield radice, radice
            return
        try:
            dentro = os.open(sotto, _CARTELLA_VERA, dir_fd=radice)
        except OSError as exc:
            al_suo_posto = exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.EACCES)
            if not al_suo_posto and not (crea and exc.errno == errno.ENOENT):
                raise
            if al_suo_posto:
                tipo, destinazione = _che_cosa_e(radice, sotto)
                scarto = _scosta(radice, radice, sotto)
                _scambio_anomalia(repo, sotto, tipo, destinazione)
                _butta_e_dillo(radice, [scarto])
            with contextlib.suppress(FileExistsError):
                os.mkdir(sotto, 0o755, dir_fd=radice)
            dentro = os.open(sotto, _CARTELLA_VERA, dir_fd=radice)
            _del_servizio(dentro, radice)
            # dove i servizi scrivono per GRUPPO (operatore senza uid 1000, H102) la figlia fa come la radice
            with contextlib.suppress(OSError):
                os.fchmod(dentro, 0o755 | (os.fstat(radice).st_mode & 0o2070))
        yield radice, dentro
    finally:
        if dentro >= 0:
            os.close(dentro)
        os.close(radice)


def _leggi_file_vero(cartella_fd: int, nome: str, massimo: int) -> tuple[bytes, os.stat_result]:
    """Un file regolare, non attraverso un collegamento e non oltre `massimo` byte; se no OSError. O_NONBLOCK perché
    aprire una FIFO senza chi scrive aspetterebbe per sempre."""
    fd = os.open(nome, os.O_RDONLY | os.O_NONBLOCK | _NIENTE_LINK, dir_fd=cartella_fd)
    try:
        # PRIMA di fdopen, che su una cartella solleva da sé e lascerebbe aperto il descrittore
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError(errno.EINVAL, "non è un file", nome)
        with os.fdopen(fd, "rb", closefd=False) as fh:
            dati = fh.read(massimo + 1)
    finally:
        os.close(fd)
    if len(dati) > massimo:
        raise OSError(errno.EFBIG, f"oltre {massimo} byte", nome)
    return dati, st


def _leggi_da_backups(repo: Path, nome: str) -> tuple[str, os.stat_result]:
    """Una riga di stato in `backups/`, che scrive il contenitore dei backup: le stesse regole di lettura."""
    cartella = os.open(repo / "backups", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        dati, st = _leggi_file_vero(cartella, nome, 4096)
    finally:
        os.close(cartella)
    return dati.decode("utf-8").strip(), st


def scambio_leggi(repo: Path, nome: str, sotto: str = "", *, massimo: int = SCAMBIO_MAX_BYTE) -> str:
    """Il testo di un file della cartella di scambio. OSError se manca, non è un file vero o è troppo grande;
    ValueError (UnicodeDecodeError) se non è testo."""
    with _scambio(repo, sotto) as (_, dentro):
        try:
            return _leggi_file_vero(dentro, nome, massimo)[0].decode("utf-8")
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                _scambio_anomalia(repo, f"{sotto}/{nome}".lstrip("/"), *_che_cosa_e(dentro, nome))
            raise


def scambio_leggi_json(repo: Path, nome: str, sotto: str = "", *, massimo: int = SCAMBIO_MAX_BYTE) -> dict:
    """Un oggetto JSON, o UN errore solo. Il contenuto è ostile quanto il posto: byte che non sono testo, numeri di
    migliaia di cifre, parentesi annidate finché cade l'interprete, una lista dove si aspetta un oggetto."""
    try:
        d = json.loads(scambio_leggi(repo, nome, sotto, massimo=massimo))
    except (OSError, ValueError, RecursionError) as exc:
        raise ScambioIlleggibile(f"{nome}: {type(exc).__name__}: {str(exc)[:200]}") from exc
    if not isinstance(d, dict):
        raise ScambioIlleggibile(f"{nome}: non è un oggetto JSON")
    return d


def scambio_json(repo: Path, nome: str, sotto: str = "") -> dict:
    """Come `scambio_leggi_json`, per chi non distingue i motivi: {} se manca o non si può usare."""
    try:
        return scambio_leggi_json(repo, nome, sotto)
    except OSError:
        return {}


def scambio_scrivi(repo: Path, nome: str, testo: str, sotto: str = "", *, modo: int = 0o644) -> None:
    """Scrive un file per intero: temporaneo nuovo nella radice (chi elenca la sottocartella non vede un file a metà)
    e poi `rename`, che sostituisce un collegamento invece di seguirlo. Una cartella al posto del file si scosta."""
    with _scambio(repo, sotto, crea=True) as (radice, dentro):
        tipo, destinazione = _che_cosa_e(dentro, nome)
        tmp = f"{_SCRIVO}{os.urandom(8).hex()}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NIENTE_LINK, 0o600, dir_fd=radice)
        try:
            # `replace`: un surrogato spaiato, che JSON ammette, non deve far cadere chi racconta
            with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as fh:
                _del_servizio(fd, radice)
                os.fchmod(fd, modo)
                fh.write(testo)
            try:
                os.rename(tmp, nome, src_dir_fd=radice, dst_dir_fd=dentro)
            except IsADirectoryError:
                scarto = _scosta(radice, dentro, nome)
                os.rename(tmp, nome, src_dir_fd=radice, dst_dir_fd=dentro)
                _butta_e_dillo(radice, [scarto])
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp, dir_fd=radice)
            raise
        if tipo not in ("file", "sparita"):
            _scambio_anomalia(repo, f"{sotto}/{nome}".lstrip("/"), tipo, destinazione)


def scambio_togli(repo: Path, nome: str, sotto: str = "") -> None:
    """Toglie una voce, qualunque cosa sia; se non c'è, niente. OSError se non ci riesce. Una cartella prima si
    scosta, poi si svuota: il posto è libero anche se lo svuotamento non finisce."""
    try:
        with _scambio(repo, sotto) as (radice, dentro):
            tipo, destinazione = _che_cosa_e(dentro, nome)
            if tipo == "collegamento":
                _scambio_anomalia(repo, f"{sotto}/{nome}".lstrip("/"), tipo, destinazione)
            try:
                os.unlink(nome, dir_fd=dentro)
            except (IsADirectoryError, PermissionError):    # su una cartella Linux dice EISDIR, POSIX EPERM
                _butta_e_dillo(radice, [_scosta(radice, dentro, nome)])
    except FileNotFoundError:
        return


def scambio_elenca(repo: Path, sotto: str = "") -> list[str]:
    """I nomi in una sottocartella (o nella radice), in ordine; [] se manca o non è una cartella vera. Con un tetto:
    chi scrive lì può metterci milioni di voci."""
    try:
        with _scambio(repo, sotto) as (_, dentro), os.scandir(dentro) as voci:
            return sorted(v.name for v in itertools.islice(voci, SCAMBIO_MAX_VOCI))
    except OSError:
        return []


def scambio_riordina(repo: Path) -> None:
    """Toglie gli scarti che un giro di prima non ha finito, e i temporanei di una scrittura interrotta da più di
    un'ora."""
    try:
        with _scambio(repo) as (radice, _):
            with os.scandir(radice) as voci:
                nomi = [v.name for v in itertools.islice(voci, SCAMBIO_MAX_VOCI)]
            for f in nomi:
                if f.startswith(_SCRIVO):
                    with contextlib.suppress(OSError):
                        if time.time() - os.stat(f, dir_fd=radice, follow_symlinks=False).st_mtime > 3600:
                            os.unlink(f, dir_fd=radice)
            if scarti := [f for f in nomi if f.startswith(_SCARTO)]:
                _butta_e_dillo(radice, scarti)
    except OSError as exc:
        warn(f"onboarding/: pulizia non riuscita ({exc})")


@contextlib.contextmanager
def _in_fila(repo: Path, nome: str, attesa_s: float = 5.0):
    """Un lucchetto in var/ per chi legge, allunga e riscrive. Se non si ottiene si va avanti senza: serve a non
    perdere una riga di racconto, non a proteggere un dato."""
    fh = None
    try:
        (repo / "var").mkdir(mode=0o700, exist_ok=True)
        fh = open(repo / "var" / nome, "a")  # noqa: SIM115 (si chiude nel finally)
        fine = time.monotonic() + attesa_s
        while True:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > fine:
                    break
                time.sleep(0.05)
    except OSError:
        pass
    try:
        yield
    finally:
        if fh is not None:
            fh.close()


# H55 — la telemetria non deve poter far cadere una riparazione.
# `update_progress.json` e `update_status.json` sono ciò che i pannelli LEGGONO per
# disegnare la barra di avanzamento e il badge «aggiornamento disponibile». Non
# servono a fare l'update: servono a mostrarlo. Finché la scrittura era nuda, una
# `PermissionError` su quei file uccideva `vps1777 update` con un traceback Python
# a metà strada — misurato sulla VPS il 27/07: `update_progress.json` era di root
# (lo lascia così il timer automatico, che gira da root) mentre il resto di
# onboarding/ è dell'utente del servizio, e il comando manuale che sta nella
# documentazione moriva allo step 4.
# ⚠️ Il fail-closed è giusto sulla FIRMA del bundle, non sul file che disegna una
# barra: là si rifiuta di installare qualcosa di non verificato, qui si rifiuterebbe
# di RIPARARE perché non si riesce a raccontarlo. Ora si avvisa e si prosegue.
_TELEMETRIA_MUTA = False

# Il journal dell'update (ops.update-progress-journal, 27/09/2026): `update_progress.json`
# tiene lo STATO (l'ultimo step, per la barra dei pannelli), `update_journal.ndjson` la
# STORIA — una riga per step, così un update RIUSCITO lascia l'ordine in cui sono girati
# gli step, e un auto-update notturno si legge la mattina dopo. Un update fa ~15 righe:
# 2.000 sono oltre cento update.
_JOURNAL_MAX_RIGHE = 2000
_JOURNAL_MAX_BYTE = 8 * 1024 * 1024


def _journal_allungato(repo: Path, nome: str, riga: str) -> str:
    try:
        prima = scambio_leggi(repo, nome, massimo=_JOURNAL_MAX_BYTE)
    except FileNotFoundError:
        prima = ""
    except (OSError, UnicodeDecodeError) as exc:
        warn(f"{nome} non si può più leggere ({type(exc).__name__}): lo ricomincio da vuoto")
        prima = ""
    return "".join([*prima.splitlines(keepends=True), riga][-_JOURNAL_MAX_RIGHE:])


def _scrivi_telemetria(repo: Path, nome: str, testo: str, *,
                       aggiungi: bool = False) -> None:
    """Scrive un file di stato per i pannelli. Non solleva MAI: al massimo avvisa,
    e lo fa UNA volta per esecuzione — un update ha quindici step, e quindici righe
    identiche seppelliscono il resto dell'output proprio quando serve leggerlo.
    Con `aggiungi` il testo va in coda (il journal), e il file tiene solo le ultime
    `_JOURNAL_MAX_RIGHE` righe."""
    global _TELEMETRIA_MUTA
    try:
        if not aggiungi:
            scambio_scrivi(repo, nome, testo)
            return
        with _in_fila(repo, "scambio-journal.lock"):
            scambio_scrivi(repo, nome, _journal_allungato(repo, nome, testo))
    except OSError as exc:
        if not _TELEMETRIA_MUTA:
            _TELEMETRIA_MUTA = True
            warn(f"telemetria non scrivibile ({nome}: {exc}) — i pannelli mostreranno "
                 f"uno stato vecchio, ma l'operazione prosegue: questi file servono a "
                 f"RACCONTARE l'aggiornamento, non a farlo.")


def progress_write(repo: Path, target: str, step: int, name: str,
                   status: str, detail: str = "") -> None:
    riga = {"target": target, "step": step, "step_name": name,
            "status": status, "detail": detail, "updated_at": now_iso()}
    _scrivi_telemetria(repo, "update_progress.json", json.dumps(riga, indent=2) + "\n")
    _scrivi_telemetria(repo, "update_journal.ndjson",
                       json.dumps(riga, ensure_ascii=False) + "\n", aggiungi=True)


def status_write(repo: Path, **fields) -> None:
    # anche la LETTURA può fallire (cartella non attraversabile, file corrotto): si riparte da un
    # dizionario vuoto invece di morire prima di scrivere.
    data = scambio_json(repo, "update_status.json")
    data.update(fields)
    data["checked_at"] = now_iso()
    _scrivi_telemetria(repo, "update_status.json", json.dumps(data, indent=2) + "\n")


# ─────────────────────────────────────────── Telegram (notifica, mai fatale)

def telegram_notify(repo: Path, text: str, *, vista: str = "") -> bool:
    """Un messaggio all'owner. Con `vista` (P18, 11/10/2026) porta un bottone che apre la
    Mini App su quella scheda (`/app?vista=…`: il fragment lo usa Telegram per l'initData),
    solo se PUBLIC_BASE è https, come chiede Telegram per i bottoni web_app.
    Torna True solo se Telegram ha accettato il messaggio: chi poi dice «mandata» lo guarda."""
    token_file = repo / "secrets" / "telegram_bot_token.txt"
    envd = env_read(repo)
    owner = envd.get("TELEGRAM_OWNER_ID", "")
    if not token_file.is_file() or not owner:
        log("telegram: token/owner assenti, notifica saltata")
        return False
    token = token_file.read_text().strip()
    if not token:
        return False
    # 🛡️ Round-15: questo era IL canale scoperto. Il `reason` di un update fallito
    #   porta `res.stdout`+`res.stderr` COMPLETI del container di migrazione, e
    #   usciva verso api.telegram.org senza passare da niente.
    #   Ci si arma da sé invece di fidarsi che il chiamante l'abbia fatto: questa
    #   funzione ha `repo`, quindi non ha scuse — e un presidio che dipende
    #   dall'ordine delle chiamate è un presidio che un giorno non gira.
    if not _ARMATA:
        arma_redazione(repo)
    campi = {"chat_id": owner, "text": _redigi(text)}
    base = (envd.get("PUBLIC_BASE") or "").rstrip("/")
    if vista and base.startswith("https://"):
        campi["reply_markup"] = json.dumps({"inline_keyboard": [[{
            "text": "Apri nel pannello",
            "web_app": {"url": f"{base}/app?vista={urllib.parse.quote(vista)}"}}]]})
    payload = urllib.parse.urlencode(campi).encode()
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=payload, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=10):
            pass
    except (urllib.error.URLError, OSError) as exc:
        warn(f"telegram: notifica fallita ({exc}) — proseguo")
        return False
    return True


# ─────────────────────────────────────────── GitHub API

def _intestazioni_github() -> dict[str, str]:
    """Le intestazioni per l'API di GitHub. Con `VPS1777_GITHUB_TOKEN` la chiamata è autenticata:
    serve dove l'indirizzo è condiviso con altri e il limite delle chiamate anonime (60 l'ora per
    IP) cade a caso, come sui runner della CI. Il gettone va SOLO a `API_BASE` (api.github.com):
    gli scarichi dei pacchetti e delle firme restano anonimi. Facoltativo: senza, tutto come prima."""
    h = {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}
    gettone = os.environ.get("VPS1777_GITHUB_TOKEN", "").strip()
    if gettone and re.fullmatch(r"[A-Za-z0-9_.\-]{20,255}", gettone):
        h["Authorization"] = f"Bearer {gettone}"
    return h


def github_json(path: str) -> dict | list:
    req = urllib.request.Request(f"{API_BASE}{path}", headers=_intestazioni_github())
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.load(resp)


def release_channel(repo: Path) -> str:
    return (os.environ.get("VPS1777_RELEASE_CHANNEL")
            or env_read(repo).get("VPS1777_RELEASE_CHANNEL", "stable"))


def latest_release(repo: Path) -> dict | None:
    """Ultima release del canale: stable → /releases/latest (esclude prerelease);
    prerelease → prima voce di /releases (solo test)."""
    try:
        if release_channel(repo) == "prerelease":
            rels = [r for r in github_json("/releases?per_page=10")
                    if str(r.get("tag_name", "")).startswith("v")]   # solo le versioni
            return rels[0] if rels else None
        # `github_json` dà dict o list secondo l'endpoint; questo dà sempre un oggetto
        return github_json("/releases/latest")  # type: ignore[return-value]
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None  # nessuna release pubblicata
        raise


def release_by_tag(tag: str) -> dict:
    # come sopra: `/releases/tags/<tag>` risponde con un oggetto
    return github_json(f"/releases/tags/{tag}")  # type: ignore[return-value]


DOWNLOAD_MAX_BYTE = 1024 * 1024 * 1024      # nessun asset di release si avvicina a 1 GB


def download(url: str, dest: Path, timeout: int = 120, *, massimo: int = DOWNLOAD_MAX_BYTE) -> None:
    """Scarica `url` in `dest`, con un tetto ai byte: l'impronta si verifica DOPO, e fino a lì
    un server che non smette di mandare dati riempirebbe il disco."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    scritti = 0
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(dest, "wb") as fh:
        while blocco := resp.read(1 << 20):
            scritti += len(blocco)
            if scritti > massimo:
                fh.close()
                dest.unlink(missing_ok=True)
                raise OSError(f"download oltre il tetto di {massimo // (1024 * 1024)} MB: {url}")
            fh.write(blocco)


# ─────────────────────────────────────────── versioni & semver

def norm_ver(v: str) -> str:
    return v.lstrip("v").strip()


def valid_semver(v: str) -> bool:
    return bool(SEMVER_RE.match(v.strip()))


def version_key(v: str) -> tuple:
    """Chiave d'ordinamento SemVer: una prerelease (X.Y.Z-rc) < della stable X.Y.Z."""
    v = norm_ver(v)
    core, _, pre = v.partition("-")
    parts = tuple(int(x) if x.isdigit() else 0 for x in core.split("."))
    while len(parts) < 3:
        parts += (0,)
    # senza suffisso pre → (…, 1); con suffisso → (…, 0, pre) così ordina prima
    return (parts, 1, ()) if not pre else (parts, 0, tuple(pre.split(".")))


def floor_blocca(target: str, cur: str) -> bool:
    """True se il canale NON interattivo (`--from-intent`) deve rifiutare `target`.

    🔑 PERCHÉ NON BASTA `version_key(target) < version_key(cur)`: `version_key` mappa al
    MINIMO qualunque stringa non numerica — è la scelta giusta per ORDINARE e la peggiore
    per DECIDERE. Con `cur` illeggibile il confronto è sempre falso e il floor non scatta
    mai: la guardia si spegne invece di fermare, e lo fa in silenzio.
    ⇒ qui la versione corrente si VALIDA prima di confrontarla, come `consume_intent` fa
    già col target dell'intent (`valid_semver`, ~800 righe sopra). Un `cur` che non è
    semver non è «più vecchio» né «più nuovo»: è **non confrontabile**, e una guardia che
    promette «rifiuto un downgrade» deve negare quando non sa.

    NB: il caso `dev` è già fermato prima, in `cmd_update` (installazione in modalità dev
    → serve il cutover). Questa funzione copre tutto il resto: campo vuoto, valore
    troncato, un tag scritto a mano.
    """
    if not valid_semver(norm_ver(cur)):
        return True
    return version_key(target) < version_key(cur)


def current_version(repo: Path) -> str:
    return env_read(repo).get("VPS1777_TAG", "dev")


# ─────────────────────────────────────────── compose

def ingress_profile(repo: Path) -> str:
    return env_read(repo).get("INGRESS_PROFILE", "ingress.tailscale")


# Feature opzionali DICHIARATE in .env (VPS1777_FEATURES). Sono lo "stato voluto":
# leggerle QUI — dove si costruisce OGNI comando compose (up/down/ps/health-gate) —
# fa sì che install, update e rollback riproducano SEMPRE le stesse feature. È il fix
# del difetto per cui un reinstall O un update lasciava cadere gli opt-in in silenzio
# (backup notturno sparito senza un errore). Mappa: feature dichiarata → profilo
# compose. `autoupdate` NON è qui: è un timer systemd (vps1777-auto-update), non un
# container. `watchtower` NON è più qui (0.67.0): vedi FEATURE_RIMOSSE sotto.
# feature dichiarata → (suffisso del FILE compose, nome del PROFILO). Per backup e
# portainer file e profilo coincidono, ma la tupla resta: il caso in cui DIFFERIVANO
# (watchtower: file ops.watchtower, profilo ops.autoupdate) ha già prodotto una volta
# un riferimento a un compose.ops.autoupdate.yaml inesistente, e il prossimo overlay
# può riaprirlo.
# `caddy-dns01` (01/10/2026) è il caso senza profilo: un overlay SENZA profilo proprio. Ridefinisce
# il servizio `caddy` dell'ingresso, che vive nel profilo `ingress.caddy` — già acceso da
# INGRESS_PROFILE. Da qui il `None`: nessun `--profile` in più. Con un ingresso diverso
# la combinazione non ha senso e la CLI la RIFIUTA (`_feature_incoerenti`).
OPS_COMPOSE_FEATURES: dict[str, tuple[str, str | None]] = {
    "backup": ("ops.backup", "ops.backup"),
    "portainer": ("ops.portainer", "ops.portainer"),
    "caddy-dns01": ("ops.caddy-dns01", None),
}
# Feature TOLTE dal prodotto → la versione che le ha tolte. Una riga del `.env` scritta
# quando la feature esisteva sopravvive all'update (il `.env` è preservato), quindi chi
# la legge deve saperla RICONOSCERE: ignorarla in silenzio è il difetto per cui esiste
# VPS1777_FEATURES (la riga dichiara una cosa che non succede), rifiutarla come
# `caddy-dns01` fuori posto sarebbe peggio — fermerebbe ogni comando, compreso l'update
# che la macchina deve poter continuare a fare. Quindi: si AVVISA e si ignora.
# `watchtower` (01/10/2026, decisione di Neo): l'immagine containrrr/watchtower è
# ARCHIVIATA a monte (repo archived dal 2025, ultima release v1.7.1 del 11/11/2023,
# verificato con `gh api` il 01/10/2026) e la feature era già declassata dal 04/07.
# Il container eventualmente rimasto acceso lo toglie `rimuovi_watchtower_orfano`.
FEATURE_RIMOSSE: dict[str, str] = {"watchtower": "0.67.0"}
# Il rimpiazzo, da dire nell'avviso: chi aveva la feature voleva QUELLA capacità.
RIMPIAZZO_FEATURE = {"watchtower": "l'aggiornamento automatico sicuro è la feature "
                                   "`autoupdate` (timer vps1777-auto-update: quarantena, "
                                   "firme, digest, backup e rollback)"}
_rimosse_gia_dette: set[str] = set()
# feature → l'unico INGRESS_PROFILE con cui ha senso. Letta da `_feature_incoerenti`.
FEATURE_SOLO_CON_INGRESSO = {"caddy-dns01": "ingress.caddy"}
DEFAULT_FEATURES = {"backup", "autoupdate"}   # backup + auto-update SICURO accesi di default


def enabled_features(repo: Path) -> set[str]:
    """Le feature opzionali dichiarate in .env (VPS1777_FEATURES). Vuoto/assente → i
    default. Un valore esplicito (anche 'none') vince: così si può anche spegnere tutto."""
    val = env_read(repo).get("VPS1777_FEATURES")
    if val is None:
        return set(DEFAULT_FEATURES)
    return {f.strip() for f in val.split(",") if f.strip() and f.strip() != "none"}


def _feature_incoerenti(repo: Path) -> str | None:
    """Il messaggio di rifiuto se una feature dichiarata non può stare con l'ingresso
    dichiarato; None se sono compatibili.

    🔑 PERCHÉ RIFIUTARE e non ignorare (01/10/2026, feature `caddy-dns01`). L'overlay
    ridefinisce il servizio `caddy`: con Tailscale o Cloudflared resterebbe spento
    (`profiles: [ingress.caddy]`, verificato con `compose config --services`), quindi
    ignorarlo sarebbe *innocuo*. Ma innocuo e silenzioso è la forma esatta del difetto
    che VPS1777_FEATURES esiste per impedire: una riga del `.env` che dichiara una cosa
    che non succede. Chi l'ha scritta crede di avere il certificato via DNS-01; il
    rifiuto glielo dice al primo comando invece che alla scadenza del certificato.
    Gli installer invece AVVISANO e proseguono senza l'overlay: lì lo stack sta nascendo,
    e fermarlo per una feature che non ha effetto costerebbe più del difetto.
    """
    ingresso = ingress_profile(repo)
    feats = enabled_features(repo)
    for feat, serve in FEATURE_SOLO_CON_INGRESSO.items():
        if feat in feats and ingresso != serve:
            return (f"VPS1777_FEATURES contiene `{feat}`, che funziona solo con "
                    f"INGRESS_PROFILE={serve}, ma il .env dice INGRESS_PROFILE={ingresso}. "
                    f"Non applico una feature che non avrebbe effetto: togli `{feat}` da "
                    f"VPS1777_FEATURES, oppure passa a {serve} (docs/INGRESS.md).")
    return None


def _overlay_feature(repo: Path) -> list[tuple[str, str | None]]:
    """(suffisso del file, profilo o None) degli overlay delle feature attive — la regola
    che `compose_cmd` e `_compose_sorgenti` applicano ciascuna per conto suo (vedi la
    docstring di `_compose_sorgenti`: non sono unificate). Rifiuta prima, se la
    combinazione feature/ingresso è incoerente."""
    motivo = _feature_incoerenti(repo)
    if motivo:
        die(motivo)
    feats = enabled_features(repo)
    _avvisa_feature_rimosse(feats)
    return [v for feat, v in OPS_COMPOSE_FEATURES.items() if feat in feats]


def _avvisa_feature_rimosse(feats: set[str]) -> None:
    """Dice, UNA volta per comando, che una feature dichiarata nel `.env` non esiste più.

    Una volta e non a ogni chiamata: `compose_cmd` si costruisce decine di volte per
    comando (ps, exec, health-gate, …) e lo stesso avviso ripetuto venti volte si impara
    a non leggerlo. Una volta per processo vuol dire una volta per `vps1777 <comando>` —
    compreso ogni giro del timer, che finisce nel journal dove chi cerca lo trova."""
    for feat in sorted(feats & FEATURE_RIMOSSE.keys() - _rimosse_gia_dette):
        _rimosse_gia_dette.add(feat)
        warn(f"VPS1777_FEATURES contiene `{feat}`: feature RIMOSSA nella "
             f"{FEATURE_RIMOSSE[feat]} (immagine archiviata a monte, niente più patch). "
             f"La ignoro. Togli `{feat}` da VPS1777_FEATURES nel .env; "
             f"{RIMPIAZZO_FEATURE[feat]}.")


# Il container dell'overlay tolto nella 0.67.0 (`container_name` del vecchio
# compose.ops.watchtower.yaml) e il nome di servizio compose che lo identifica come nostro.
WATCHTOWER_CONTAINER = "vps1777-watchtower"
WATCHTOWER_SERVIZIO = "watchtower"


def rimuovi_watchtower_orfano() -> bool:
    """Ferma e rimuove il container Watchtower rimasto da prima della 0.67.0. True se
    l'ha tolto.

    🔴 PERCHÉ SERVE: togliere l'overlay dal compose NON spegne il container. Un compose
    che non conosce più il servizio lo tratta da «orfano»: `up` lo lascia dov'è (stampa
    solo «Found orphan containers»), e `restart: unless-stopped` lo riporta su a ogni
    riavvio di dockerd. Resterebbe un container con il docker.sock montato — accesso
    root all'host — su un'immagine che nessuno patcha più, fuori da qualunque controllo
    di questo prodotto. Che oggi resti INERTE sui nostri (lavora in label-only, e i
    container ricreati dalla 0.67.0 la label non l'hanno più) non lo rende innocuo: il
    rischio è il socket, non quello che ci fa adesso. E finché è attaccato alla rete
    `backend`, il `down` dell'update non riesce a rimuovere quella rete.
    📌 MISURATO il 01/10/2026 (Compose v5.5.1, progetto usa-e-getta con un servizio in
    un overlay tolto): `up` senza l'overlay → «Found orphan containers», container
    ancora Up; `down` senza l'overlay → rc 0, container ancora Up, rete «Resource is
    still in use». Nessuno dei due comandi lo tocca.

    ⚠️ PERCHÉ NON `--remove-orphans` sull'`up`, che sembrerebbe la cura generale. Lo è
    troppo: per compose è orfano OGNI container del progetto il cui servizio non sta
    nei file passati — e i file li decide il `.env`. Chi ha tolto `backup` o `portainer`
    da VPS1777_FEATURES, o ha cambiato INGRESS_PROFILE, si vedrebbe cancellare quei
    container dal primo update senza averlo chiesto (📌 misurato nella stessa prova:
    `up --remove-orphans` senza un overlay di feature ha rimosso anche quel container,
    non solo il residuo; i servizi di profili SPENTI ma nei file passati, invece, li
    lascia). Il prezzo è già stato pagato una
    volta, al contrario: `tools/restore.sh` usa `down --remove-orphans` e per questo
    deve ristampare il comando con le feature, o il backup notturno restava spento.
    Qui serve togliere UN container, con un nome noto: lo si tocca per nome.

    🔑 Si tocca solo se è DAVVERO il nostro: la label `com.docker.compose.service` deve
    dire `watchtower`. Un container con lo stesso nome creato a mano da qualcun altro
    non è cosa nostra da cancellare — lo si dice e lo si lascia.
    Mai fatale: un update non deve morire per un residuo da togliere."""
    res = run(["docker", "inspect", "--format",
               '{{index .Config.Labels "com.docker.compose.service"}}', WATCHTOWER_CONTAINER],
              capture=True, check=False)
    if res.returncode != 0:
        return False                       # non c'è: il caso normale
    if res.stdout.strip() != WATCHTOWER_SERVIZIO:
        warn(f"c'è un container `{WATCHTOWER_CONTAINER}` ma non è quello del vecchio overlay "
             f"(servizio compose: {res.stdout.strip() or 'nessuno'}): non lo tocco")
        return False
    tolto = run(["docker", "rm", "-f", WATCHTOWER_CONTAINER], capture=True, check=False)
    if tolto.returncode != 0:
        warn(f"non sono riuscito a rimuovere `{WATCHTOWER_CONTAINER}` "
             f"({tolto.stderr.strip()[:200]}): fallo a mano con "
             f"`docker rm -f {WATCHTOWER_CONTAINER}` — ha il docker.sock montato e "
             f"un'immagine archiviata a monte")
        return False
    log(f"container `{WATCHTOWER_CONTAINER}` fermato e rimosso: la feature watchtower è "
        f"stata tolta nella {FEATURE_RIMOSSE['watchtower']}, e il container sarebbe "
        f"rimasto acceso da solo, col docker.sock montato, fuori dal controllo del timer")
    return True


def permessi_servizi(repo: Path) -> None:
    """Prima di ogni avvio: se l'operatore non ha l'uid 1000, i segreti vanno resi leggibili ai
    servizi (`tools/permessi-servizi.sh`, rimedio provvisorio H102). Con l'uid 1000 non fa niente.
    Non ferma l'avvio: se non riesce lo dice, e l'avvio fallirà dicendo perché."""
    strumento = repo / "tools" / "permessi-servizi.sh"
    if os.getuid() == 1000 or not strumento.is_file():
        return
    res = run(["bash", str(strumento), str(repo)], check=False)
    if res.returncode != 0:
        warn("i permessi dei segreti per i servizi non sono stati messi: l'operatore non ha l'uid "
             "1000 e non è nel gruppo 1000 (vedi docs/TROUBLESHOOTING.md, «uid 1000»)")


def assicura_webapp_secret(repo: Path) -> None:
    """Deriva `secrets/telegram_webapp_secret.txt` dal token, se non c'è (issue #61).

    🔴 PERCHÉ ESISTE, ed è una cura alla MIGRAZIONE più che al prodotto. Dalla #61 il
    gateway non monta più il token ma la chiave derivata, e un secret di compose è un
    FILE: se manca, `docker compose up` non parte — non degrada, si ferma. Chi aggiorna
    una macchina installata prima ha `telegram_bot_token.txt` e non l'altro, quindi
    senza questa riga la cura di sicurezza si presenterebbe come «l'update ha rotto lo
    stack». *Una cura che rompe l'aggiornamento non è una cura: è un incidente
    programmato per la prossima persona.*

    🔑 La derivazione è la stessa che il gateway faceva a runtime — HMAC_SHA256 con
    chiave «WebAppData» sul token — solo che ora avviene UNA volta, fuori dal servizio
    esposto: il risultato può verificare (e forgiare) una initData per questa Mini App,
    ma non risale al token e non guadagna la voce del bot.

    Non tocca nulla se il file c'è già, e tace se il token non c'è: senza token non
    c'è Mini App da verificare, ed è uno stato legittimo (settings.py:238).
    """
    dest = repo / "secrets" / "telegram_webapp_secret.txt"
    src = repo / "secrets" / "telegram_bot_token.txt"
    try:
        token = src.read_text(encoding="utf-8").strip()
    except OSError:
        return                      # nessun token: nessuna Mini App. Non è un errore.
    if not token:
        return
    try:
        chiave = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).hexdigest()
        # 🔴 NON «if dest.exists(): return» — rilievo di abdd732a sulla #194, ed era una
        #    rottura SILENZIOSA: la chiave è una FUNZIONE del token, quindi il file giusto
        #    ieri diventa quello sbagliato nel momento in cui il token viene ruotato. Con
        #    l'uscita anticipata il gateway avrebbe continuato a montare la derivata VECCHIA
        #    e la Mini App avrebbe rifiutato tutto — senza un errore, perché dal punto di
        #    vista di ogni presidio il file c'è, ha la forma giusta e i permessi giusti.
        # ⭐ *Un file la cui correttezza dipende da un ALTRO file non si può verificare
        #    guardando lui: si verifica ricalcolandolo.* Costa un HMAC per `up`.
        if dest.exists() and dest.read_text(encoding="utf-8").strip() == chiave:
            return                  # già allineata al token attuale: niente da fare
        rigenerata = dest.exists()
        dest.write_text(chiave, encoding="utf-8")
        dest.chmod(0o600)
        log(f"{'ri' if rigenerata else ''}derivata {dest.name} dal token"
            f"{' (il token è cambiato: la chiave era disallineata)' if rigenerata else ' (migrazione #61)'}")
    except OSError as exc:          # non zittire: se non si può scrivere, `up` fallirà
        warn(f"non ho potuto scrivere {dest}: {exc} — `compose up` fallirà sul secret mancante")


def compose_cmd(repo: Path, *, files: list[Path] | None = None) -> list[str]:
    profile = ingress_profile(repo)
    cmd = ["docker", "compose", "--project-directory", str(repo)]
    extra_profiles: list[str] = []
    if files is None:
        files = [repo / "compose.yaml", repo / f"compose.{profile}.yaml"]
        for file_sfx, prof in _overlay_feature(repo):
            files.append(repo / f"compose.{file_sfx}.yaml")
            if prof:            # None = l'overlay vive in un profilo già acceso (caddy-dns01)
                extra_profiles.append(prof)
    for f in files:
        cmd += ["-f", str(f)]
    cmd += ["--profile", profile]
    for p in extra_profiles:
        cmd += ["--profile", p]
    return cmd


def compose_ps(repo: Path, env: dict | None = None,
               all_states: bool = False) -> list[dict]:
    # --all include i container exited/created: senza, un servizio CRASHATO
    # sparisce da `ps` e il health-gate non lo vede (falso verde).
    cmd = [*compose_cmd(repo), "ps", "--format", "json"]
    if all_states:
        cmd.append("--all")
    res = run(cmd, capture=True, check=False, env=env)
    if res.returncode != 0:
        return []
    text = res.stdout.strip()
    if not text:
        return []
    # compose v2: un JSON per riga (o, in versioni vecchie, un array unico)
    if text.startswith("["):
        return json.loads(text)
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def stack_running(repo: Path) -> bool:
    return any(p.get("State") == "running" for p in compose_ps(repo))


# ─────────────────────────────────────────── health-gate

def deep_health_ok(repo: Path, env: dict | None = None) -> bool:
    probe = ("import urllib.request,sys;"
             "r=urllib.request.urlopen('http://127.0.0.1:8080/health?deep=1',timeout=5);"
             "sys.exit(0 if r.status==200 else 1)")
    res = run([*compose_cmd(repo), "exec", "-T", "gateway", "python", "-c", probe],
              check=False, capture=True, env=env)
    return res.returncode == 0


# Profili in cui a ricevere il traffico è un container proxy, non il gateway:
# lì il gateway NON deve pubblicare porte e la sonda esterna non si applica.
PROXY_IN_CONTAINER = ("caddy", "cloudflared")

# Profili in cui l'ingresso NON è un container di questo compose: `tailscale`
# pubblica con un demone sull'HOST (il Funnel), quindi un update che ricrea i
# container non lo tocca — ed è la ragione per cui `funnel_ok` lo sonda per nome
# pubblico invece che per `PUBLIC_BASE`.
#
# 🛡️ PERCHÉ QUESTA LISTA ESISTE, e non è una duplicazione della prima.
# Fino al 02/08 esisteva solo `PROXY_IN_CONTAINER`, e tutto ciò che non vi
# compariva ricadeva IN SILENZIO nel ramo «l'ingresso non è un container» —
# cioè veniva trattato come `tailscale`. Un `compose.ingress.nginx.yaml` nuovo
# avrebbe ereditato l'assunzione «l'update non tocca l'ingresso», che per un
# proxy in container è FALSA: è esattamente il difetto da cui nasce `f5a797e3`.
# ⭐ Il default silenzioso stava dalla parte sbagliata: chi aggiunge un profilo
# non deve *ricordarsi* di classificarlo — deve non riuscire a non farlo.
# 📌 MISURATO PRIMA DI SCRIVERLA (02/08): la classificazione NON è derivabile
# dai file. Provati due criteri sui tre profili reali:
#   porte pubblicate   caddy 2 · cloudflared 0 · tailscale 0
#     → `cloudflared` (proxy) e `tailscale` (non proxy) hanno lo STESSO valore:
#       il criterio non separa. È una prova diretta, non un'impressione.
#   chiavi di primo livello   caddy 4 · cloudflared 3 · tailscale 2
#     → i tre numeri sono distinti, ma non c'è una soglia che voglia dire
#       qualcosa: quelle chiavi mescolano servizi veri (`caddy`, `funnel`),
#       volumi (`caddy-data`, `caddy-config`) e secret (`cloudflared_token`).
#       Contare «4» non dice chi riceve il traffico — sono due popolazioni in
#       un campo solo, e ordinarle è un caso, non una regola.
# Perciò la lista resta a mano, e ciò che si può
# rendere automatico non è il contenuto ma l'ACCORGERSENE: il test
# `test_ogni_profilo_ingress_e_classificato` legge i `compose.ingress.*.yaml`
# dal repo e cade se ne nasce uno che non sta in nessuna delle due liste.
INGRESS_SENZA_PROXY = ("tailscale",)


def valuta_porta_esterna(port_map: str, servizi: list[str],
                         http_status: int | None) -> tuple[bool, str]:
    """Il gateway è raggiungibile da FUORI del proprio container?

    Logica pura, separata dalla raccolta dei dati per poter essere provata sui
    due esiti senza un docker vivo.

    PERCHÉ ESISTE (H51, incidente del 27/07/2026): tutte le sonde di questo
    gate interrogano il gateway DA DENTRO il container — `deep_health_ok` fa
    `compose exec gateway`, e lo healthcheck di compose fa lo stesso. Sul
    loopback interno la porta risponde SEMPRE, anche quando dall'esterno non è
    pubblicata affatto: è successo davvero (gateway rimasto su una sola rete
    `internal: true`, da cui una porta non si può pubblicare) e il gate ha dato
    verde su un servizio irraggiungibile per 1h28m, senza fare rollback.

    FAIL SOLO CON EVIDENZA POSITIVA DEL GUASTO. Un falso rosso qui provoca un
    rollback non necessario, quindi non si conclude per assenza di dati: si
    conclude quando o nessuno può ricevere traffico, o la porta c'è e non
    risponde. Ogni altro caso passa, dicendo perché.
    """
    if any(p in servizi for p in PROXY_IN_CONTAINER):
        proxy = next(p for p in PROXY_IN_CONTAINER if p in servizi)
        return True, f"non applicabile: a ricevere il traffico è {proxy}, non il gateway"
    if not port_map.strip():
        return False, ("il gateway non pubblica alcuna porta e non c'è un proxy in container: "
                       "nessuno può ricevere traffico. Causa tipica: il gateway sta solo su "
                       "reti `internal: true`, da cui una porta non si può pubblicare (docker "
                       "accetta `ports:` e non la applica, in silenzio)")
    if http_status is None:
        return True, f"porta pubblicata ({port_map.strip()}), risposta non misurata"
    if http_status != 200:
        return False, (f"la porta è pubblicata ({port_map.strip()}) ma dall'host risponde "
                       f"{http_status or 'nulla'}: dietro il mapping non c'è nessuno")
    return True, f"raggiungibile dall'host su {port_map.strip()}"


def porta_in_chiaro(repo: Path) -> str | None:
    """L'indirizzo su cui la 8080 del gateway è pubblicata A TUTTI, "" se sta solo sul loopback (o non è
    pubblicata), None se docker non lo dice. Si chiede a docker e non al `.env`: fra una riga cambiata e
    il riavvio, è il contenitore che gira a dire com'è adesso."""
    try:
        res = run([*compose_cmd(repo), "port", "gateway", "8080"], check=False, capture=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    for riga in (res.stdout or "").splitlines():
        ospite = riga.strip().rpartition(":")[0].strip("[]")
        if ospite and ospite != "::1" and not ospite.startswith("127."):
            return riga.strip()
    return ""


def ingresso_esterno_osservabile(servizi: list[str]) -> tuple[bool, str]:
    """Il gate PUÒ osservare l'ingresso da fuori, su questo profilo? (logica pura)

    ⚠️ NON dice se l'ingresso funziona: dice se il gate è in grado di GUARDARLO.
    Sono due domande diverse, e `valuta_porta_esterna` le fondeva in un unico `True`:
    sul profilo caddy/cloudflared usciva al primo `if` con «non applicabile», che è
    un verde — cioè rispondeva «va bene» alla domanda «hai guardato?».

    🔴 IL DIFETTO CHE RENDE LA DISTINZIONE NECESSARIA (misurato il 02/08):
      · caddy e cloudflared sono SERVIZI COMPOSE, e `compose_cmd` monta sempre il
        file del profilo ⇒ **l'update li RICREA**.
      · tutte le altre sonde del gate guardano da DENTRO il gateway, dove la porta
        risponde comunque.
      ⇒ un update che rompe il proxy (Caddyfile, cert, token) lascia il sito giù da
        Internet, il gate vede 200 dall'interno e **il rollback non scatta**.
        È la classe di H51 dentro il presidio nato per H51.

    📌 E la giustificazione scritta — «il tunnel non lo tocca un update» — è vera solo
    per tailscale, dove il Funnel è un demone SULL'HOST e sopravvive al `compose up`.
    Era scritta come se valesse per tutti e tre i profili.

    🔑 QUESTA FUNZIONE NON CAMBIA NESSUNA DECISIONE, ed è deliberato: mettere una
    sonda esterna nel gate a tappeto reintrodurrebbe il rollback-su-singhiozzo che la
    scelta attuale evita, e quella è una decisione sul percorso critico — non un fix
    di passaggio. Qui si rende **visibile** la zona cieca, che è il prerequisito per
    poterla decidere.
    """
    proxy = next((p for p in PROXY_IN_CONTAINER if p in servizi), "")
    if proxy:
        return False, (f"a ricevere il traffico da Internet è «{proxy}», un servizio "
                       f"compose che l'update RICREA. Le sonde del gate guardano il "
                       f"gateway dall'interno: se il proxy si rompe, questo gate NON "
                       f"se ne accorge e il rollback non scatta")
    return True, ""


def porta_esterna_ok(repo: Path, env: dict | None = None) -> tuple[bool, str]:
    """Raccoglie i dati per `valuta_porta_esterna` e interroga la porta DALL'HOST."""
    import urllib.error
    import urllib.request

    servizi = [s.get("Service", "") for s in compose_ps(repo, env=env, all_states=True)]
    res = run([*compose_cmd(repo), "port", "gateway", "8080"],
              check=False, capture=True, env=env)
    port_map = (res.stdout or "").strip().splitlines()[0] if (res.stdout or "").strip() else ""

    status: int | None = None
    if port_map:
        hostport = port_map
        # 0.0.0.0 e [::] non si interrogano: si usa il loopback corrispondente.
        if hostport.startswith(("0.0.0.0:", "[::]:")):
            hostport = "127.0.0.1:" + hostport.rsplit(":", 1)[-1]
        try:
            with urllib.request.urlopen(f"http://{hostport}/health", timeout=5) as r:
                status = r.status
        except urllib.error.HTTPError as e:
            status = e.code
        except (urllib.error.URLError, OSError, ValueError):
            status = 0   # nessuna risposta: distinto da «non misurato» (None)
    return valuta_porta_esterna(port_map, servizi, status)


def restart_counts(repo: Path) -> dict[str, int]:
    res = run([*compose_cmd(repo), "ps", "-q"], capture=True, check=False)
    counts: dict[str, int] = {}
    for cid in res.stdout.split():
        insp = run(["docker", "inspect", "--format",
                    "{{.Name}} {{.RestartCount}}", cid], capture=True, check=False)
        if insp.returncode == 0 and insp.stdout.strip():
            name, _, cnt = insp.stdout.strip().rpartition(" ")
            counts[name] = int(cnt)
    return counts


_COLLAUDO_KO_USATO = False     # l'aggancio di collaudo scatta una volta per processo


def _collaudo_forza_il_no() -> bool:
    """True, UNA volta per processo, se l'aggancio di collaudo chiede di far fallire il gate."""
    # ── AGGANCIO DI COLLAUDO (H51/M4-b, 27/07) ────────────────────────────────
    # PERCHÉ ESISTE. Il fail-closed dell'update — `if not healthy: rollback` a riga
    # ~2280 — è il ramo che protegge la macchina da una release rotta, ed è l'unico
    # pezzo importante di questo file che NESSUN TEST TOCCA: richiede docker, systemd
    # e una release davvero malata. La tentazione era certificarlo staticamente
    # (`assert "_rollback_routine" in getsource(...)`) e sarebbe stata H52 rifatta da
    # noi: un verde su una STRINGA accanto a un ramo mai eseguito.
    # 🔑 QUESTO AGGANCIO PUÒ SOLO DIRE «NO». Non esiste un modo di usarlo per far
    # passare un update malato: forza il gate verso il rifiuto, che è la direzione
    # sicura. Il peggio che può causare è un rollback non necessario — cioè
    # esattamente il comportamento che serve collaudare.
    # ⚠️ E si dichiara rumorosamente: se restasse acceso per sbaglio, ogni update
    # tornerebbe indietro, e la riga qui sotto è la sola cosa che lo spiegherebbe a
    # chi guarda i log alle tre di notte.
    # Solo il PRIMO controllo del processo (collaudo del 23/11/2026, la prima volta che la
    # prova-9 ha visto un rollback): l'aggancio faceva fallire anche il controllo DOPO il
    # rollback, quindi l'update usciva 2 («nemmeno il rollback è sano, serve intervento») su un
    # rollback riuscito, e il controllo di salute del ritorno non veniva mai misurato davvero.
    global _COLLAUDO_KO_USATO
    if os.environ.get("VPS1777_COLLAUDO_HEALTH_KO") != "1" or _COLLAUDO_KO_USATO:
        return False
    _COLLAUDO_KO_USATO = True
    warn("VPS1777_COLLAUDO_HEALTH_KO=1: health-gate forzato a FALLIRE (aggancio "
         "di collaudo). Se non stai eseguendo la prova-9, spegnilo: ogni update "
         "tornerà indietro.")
    return True


def _servizio_non_sano(services: list[dict]) -> str | None:
    """Il primo servizio che non è running+healthy, detto in una riga; None se lo sono tutti.
    (Un servizio senza healthcheck ha `Health` vuoto: vale sano.)"""
    for svc in services:
        state = svc.get("State", "")
        health = svc.get("Health", "") or ""
        if state != "running" or health not in ("", "healthy"):
            return f"{svc.get('Service', svc.get('Name', '?'))}: state={state} health={health or '-'}"
    return None


def _in_restart_loop(repo: Path, baseline: dict[str, int]) -> str | None:
    """Un container ripartito più di due volte da quando il gate guarda: non diventerà mai sano."""
    for name, cnt in restart_counts(repo).items():
        if cnt > baseline.get(name, 0) + 2:
            return f"restart-loop: {name} (restart {cnt})"
    return None


def _gateway_non_risponde(repo: Path, env: dict | None) -> str | None:
    """Perché il gateway non risponde, da dentro e poi da fuori; None se risponde da tutti e due."""
    if not deep_health_ok(repo, env=env):
        return "gateway /health?deep=1 non risponde 200"
    # H51: la sonda qui sopra e lo stato dei container guardano tutti DA DENTRO il
    # container, dove la porta risponde anche quando dall'esterno non esiste. Questa
    # guarda da fuori — è l'unica che può vedere «healthy ma irraggiungibile».
    raggiungibile, perche = porta_esterna_ok(repo, env=env)
    if not raggiungibile:
        return f"irraggiungibile dall'host — {perche}"
    return None


def _verde_con_la_sua_copertura(services: list[dict]) -> tuple[bool, str]:
    """Il verde del gate, che dice anche che cosa NON ha potuto guardare."""
    # ⚠️ IL VERDE DICHIARA LA PROPRIA COPERTURA (b82df434, 02/08).
    #   Prima qui c'era `return True, "ok"`: il motivo del verde era la
    #   stringa «ok», e tutto ciò che il gate aveva guardato — o NON
    #   guardato — veniva buttato. Misurato sui quattro chiamanti:
    #   `why` viene letto SOLO nel ramo `if not healthy`. ⇒ un verde
    #   parziale era indistinguibile da un verde pieno, per costruzione.
    # 🔑 Un verde muto non mente su ciò che ha visto: tace su ciò che
    #   non ha visto — e chi legge un «ok» capisce «ho controllato tutto».
    osservabile, cieco = ingresso_esterno_osservabile(
        [s.get("Service", "") for s in services])
    if not osservabile:
        warn(f"health-gate VERDE, ma con una ZONA CIECA: {cieco}. "
             f"Il verde vale per i container e per il gateway visto "
             f"dall'interno — NON per la raggiungibilità da Internet.")
        return True, f"ok — MA l'ingresso esterno non è stato verificato: {cieco}"
    return True, "ok"


def health_gate(repo: Path, env: dict | None = None,
                window_s: int = HEALTH_WINDOW_S) -> tuple[bool, str]:
    """True se tutti i servizi compose sono running+healthy E /health?deep=1
    risponde 200, per HEALTH_CONSECUTIVE poll consecutivi entro la finestra."""
    if _collaudo_forza_il_no():
        return False, "collaudo: fallimento forzato via VPS1777_COLLAUDO_HEALTH_KO"
    deadline = time.monotonic() + window_s
    consecutive = 0
    baseline = restart_counts(repo)
    reason = "timeout finestra health"
    while time.monotonic() < deadline:
        # --all: un container exited DEVE contare come non-green, non sparire
        services = compose_ps(repo, env=env, all_states=True)
        perche = _servizio_non_sano(services)
        # restart-loop: chiude subito, anche se in questo giro tutto sembra sano
        loop = _in_restart_loop(repo, baseline)
        if loop:
            return False, loop
        if services and perche is None:
            perche = _gateway_non_risponde(repo, env)
        if services and perche is None:
            consecutive += 1
            if consecutive >= HEALTH_CONSECUTIVE:
                return _verde_con_la_sua_copertura(services)
        else:
            # nessun servizio in elenco: non è verde, e il motivo resta l'ultimo detto
            consecutive = 0
            reason = perche or reason
        time.sleep(HEALTH_POLL_S)
    return False, reason


# ─────────────────────────────────────────── registro migrazioni (nel volume)

REGISTRY_VOLUME = "vps1777_gateway-data"
REGISTRY_PATH = "state/migrations.json"  # dentro il volume


_REGISTRO_ASSENTE = "__registro_assente__"


def registry_read() -> dict:
    """Il registro delle migrazioni applicate. ASSENTE (prima installazione) vale «nessuna»;
    un registro che c'è ma non si legge NO: prima valeva «nessuna» anche lui, e le migrazioni
    sarebbero ripartite tutte. Ora solleva `MigrationError` senza aver mutato niente."""
    res = run(["docker", "run", "--rm", "-v", f"{REGISTRY_VOLUME}:/state:ro",
               "--entrypoint", "sh", BUSYBOX,
               "-c", f"if [ -f /state/{REGISTRY_PATH} ]; then cat /state/{REGISTRY_PATH}; "
                     f"else echo {_REGISTRO_ASSENTE}; fi"],
              capture=True, check=False, timeout=120)
    testo = (res.stdout or "").strip()
    if res.returncode != 0:
        raise MigrationError("registro delle migrazioni non leggibile "
                             f"(exit {res.returncode}): {(res.stderr or '').strip()[:300]}", False)
    if testo == _REGISTRO_ASSENTE:
        return {"schema": 1, "applied": []}
    try:
        data = json.loads(testo)
        if not isinstance(data, dict) or not isinstance(data.get("applied"), list):
            raise ValueError("manca l'elenco `applied`")
    except ValueError as exc:
        raise MigrationError(
            f"registro delle migrazioni corrotto ({exc}): non lo tratto come vuoto, le migrazioni "
            f"ripartirebbero tutte. Guarda /state/{REGISTRY_PATH} nel volume {REGISTRY_VOLUME}.",
            False) from exc
    return data


def _registry_write(data: dict) -> None:
    """Tutto o niente: temporaneo nella stessa cartella, poi rinomina. Con `cat >` sul file
    finale un'interruzione (o il disco pieno) lasciava il registro troncato."""
    payload = json.dumps(data, indent=2, sort_keys=True)
    subprocess.run(
        ["docker", "run", "--rm", "-i", "-v", f"{REGISTRY_VOLUME}:/state",
         "--entrypoint", "sh", BUSYBOX,
         "-c", f"mkdir -p /state/$(dirname {REGISTRY_PATH}) && cat > /state/{REGISTRY_PATH}.tmp "
               f"&& mv -f /state/{REGISTRY_PATH}.tmp /state/{REGISTRY_PATH}"],
        input=payload, text=True, check=True, timeout=120)


class MigrationError(RuntimeError):
    """Fallimento del runner con l'informazione che serve al rollback:
    i dati sono (potenzialmente) stati mutati prima/durante il fallimento?"""

    def __init__(self, msg: str, mutated: bool):
        super().__init__(msg)
        self.mutated = mutated


def migrations_pending(repo: Path) -> list[Path]:
    migdir = repo / "migrations"
    if not migdir.is_dir():
        return []
    tutte = [d for d in sorted(migdir.iterdir()) if d.is_dir() and (d / "migration.json").is_file()]
    if not tutte:       # niente da applicare: il registro sta dove scrive il gateway, e non deve poter fermare niente
        return []
    applied = {e["id"] for e in registry_read()["applied"]}
    return [d for d in tutte if json.loads((d / "migration.json").read_text())["id"] not in applied]


def run_migrations(repo: Path, images: dict[str, str],
                   target_version: str) -> tuple[list[dict], bool]:
    """Applica le migrazioni pendenti, in ordine. images: svc→ref (digest-pinned).
    Ritorna (metadati eseguiti, almeno-una-data-mutating). Solleva su fallimento."""
    executed: list[dict] = []
    any_mutating = False
    for d in migrations_pending(repo):
        meta = json.loads((d / "migration.json").read_text())
        mid = meta["id"]
        svc = meta["service"]
        # se la migrazione che fallisce è data_mutating, i suoi write parziali
        # contano come mutazione → il rollback deve ripristinare lo snapshot
        would_mutate = any_mutating or bool(meta.get("data_mutating"))
        image = images.get(svc)
        if not image:
            raise MigrationError(f"migrazione {mid}: service sconosciuto '{svc}'",
                                 any_mutating)
        log(f"migrazione {mid} ({meta.get('description', '')}) su {svc}…")
        cmd = ["docker", "run", "--rm", "--network", "none",
               "-v", f"{d.resolve()}:/migration:ro"]
        for vol in meta.get("volumes", []):
            mount = VOLUME_MOUNTS.get(vol)
            if not mount:
                raise MigrationError(f"migrazione {mid}: volume sconosciuto '{vol}'",
                                     any_mutating)
            # H14: i volumi esclusi non stanno nello snapshot → se una migrazione
            # data_mutating li tocca, l'auto-rollback NON li ripristina. Non è
            # fatale (l'auth nlm si ricarica da /admin/nlm, ed è nel backup age),
            # ma chi scrive la migrazione deve saperlo prima di scoprirlo dopo.
            if meta.get("data_mutating") and vol in SNAPSHOT_EXCLUDED_VOLUMES:
                warn(f"migrazione {mid}: data_mutating su '{vol}', volume ESCLUSO "
                     f"dallo snapshot pre-update → un rollback non lo ripristina "
                     f"(ricarica il profilo da /admin/nlm, o restore dal backup age)")
            cmd += ["-v", f"vps1777_{vol}:{mount}"]
        cmd += ["--entrypoint", "python", image, "/migration/run.py"]
        res = run(cmd, check=False, capture=True)
        if res.returncode != 0:
            raise MigrationError(
                f"migrazione {mid} fallita (exit {res.returncode}):\n{res.stdout}\n{res.stderr}",
                would_mutate)
        checksum = hashlib.sha256((d / "run.py").read_bytes()).hexdigest()
        reg = registry_read()
        reg["applied"].append({"id": mid, "version": target_version,
                               "applied_at": now_iso(), "checksum": checksum})
        _registry_write(reg)
        executed.append(meta)
        if meta.get("data_mutating"):
            any_mutating = True
        ok(f"migrazione {mid} applicata")
    return executed, any_mutating


# ─────────────────────────────────────────── bundle: fetch, verifica, sync

# H80: il verificatore si verifica. Impronte da cosign_checksums.txt della release
# ufficiale; la v2.6.5 verifica la firma staccata SHA256SUMS.sig/.pem come la 2.4.1
# (provato il 04/10 su v0.69.1: buona → OK, alterata o identità sbagliata → exit 1).
_COSIGN_VERSION = "v2.6.5"
_COSIGN_SHA256 = {
    "amd64": "c3b4f5410e608af03a5eb0aaac84a4313d8da131248e08ff1759ac70c79d1644",
    "arm64": "426193b4c5da4d4d643e822f48fe0cc8a476ca1782a272704831f5a0cef716d7",
}
_ARCH = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}


def _ensure_cosign(repo: Path) -> str | None:
    """Path di cosign; se manca, prova a installarlo (binario pinnato) in
    /usr/local/bin. Ritorna None se non riesce. Rende la verifica firma
    obbligatoria-di-default sostenibile anche su installazioni che non hanno
    cosign, senza dipendere dal deploy iniziale. Il binario passa da sudo solo
    se la sua impronta coincide con quella scritta qui (H80)."""
    c = shutil.which("cosign")
    if c:
        return c
    arch = _ARCH.get(platform.machine().lower())
    if arch not in _COSIGN_SHA256:
        warn(f"auto-install di cosign: nessuna impronta per l'architettura {platform.machine()!r}")
        return None
    tmp = repo / ".cosign-dl"
    try:
        download(f"https://github.com/sigstore/cosign/releases/download/"
                 f"{_COSIGN_VERSION}/cosign-linux-{arch}", tmp)
        got = hashlib.sha256(tmp.read_bytes()).hexdigest()
        if got != _COSIGN_SHA256[arch]:
            warn(f"auto-install di cosign rifiutato: impronta {got}, attesa {_COSIGN_SHA256[arch]}")
            return None
        sudo(["install", "-m", "755", str(tmp), "/usr/local/bin/cosign"])
        installed = shutil.which("cosign")
        if installed:
            ok(f"cosign installato ({_COSIGN_VERSION}, impronta verificata)")
        return installed
    except (OSError, subprocess.CalledProcessError, urllib.error.URLError) as exc:
        warn(f"auto-install di cosign fallito: {exc}")
        return None
    finally:
        tmp.unlink(missing_ok=True)


def staging_dir(repo: Path, version: str) -> Path:
    return repo / "releases" / f"v{norm_ver(version)}"


def _bundle_scarica(release: dict, stage: Path, version: str) -> str:
    """Scarica il tarball, SHA256SUMS e (se ci sono) firma e certificato. Rende il nome del tarball."""
    assets = {a["name"]: a["browser_download_url"] for a in release.get("assets", [])}
    tarball = f"vps1777-runtime-v{version}.tar.gz"
    for required in (tarball, "SHA256SUMS"):
        if required not in assets:
            raise RuntimeError(f"asset '{required}' assente dalla release v{version}")
    log(f"scarico {tarball}…")
    download(assets[tarball], stage / tarball)
    download(assets["SHA256SUMS"], stage / "SHA256SUMS")
    for optional in ("SHA256SUMS.sig", "SHA256SUMS.pem"):
        # Via PRIMA l'avanzo di uno scaricamento precedente della stessa versione (25/11/2026,
        # visto da Sagoma): se la release di oggi non ha firma, la .sig vecchia restava in stage
        # e cosign la provava sul SHA256SUMS nuovo. Restava chiuso, ma col messaggio sbagliato
        # («verify fallita» invece di «la release non ha firma»).
        (stage / optional).unlink(missing_ok=True)
        if optional in assets:
            download(assets[optional], stage / optional)
    return tarball


def _bundle_sha256(stage: Path, tarball: str) -> None:
    """L'impronta del tarball dev'essere quella scritta in SHA256SUMS, o si solleva."""
    # verifica sha256
    want = ""
    for line in (stage / "SHA256SUMS").read_text().splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == tarball:
            want = parts[0]
    got = hashlib.sha256((stage / tarball).read_bytes()).hexdigest()
    if not want or got != want:
        raise RuntimeError(f"sha256 mismatch sul bundle: atteso {want or '?'} ottenuto {got}")
    ok("sha256 del bundle verificato")


def _bundle_firma(repo: Path, stage: Path, require_cosign: bool) -> None:
    """La firma cosign di SHA256SUMS: verificata, o rifiutata se era richiesta, o detta mancante."""
    # cosign: obbligatorio di default. Se manca ma è richiesto, prova a
    # installarlo (fail-closed: se non ci riesce, la verifica non si salta).
    cosign = shutil.which("cosign")
    if require_cosign and not cosign:
        cosign = _ensure_cosign(repo)
        if not cosign:
            raise RuntimeError(
                "verifica firma richiesta ma cosign è assente e non installabile. "
                "Installalo (github.com/sigstore/cosign), oppure — via d'emergenza "
                "CONSAPEVOLE — imposta VPS1777_REQUIRE_COSIGN=0 nel .env.")
    if cosign and (stage / "SHA256SUMS.sig").is_file() and (stage / "SHA256SUMS.pem").is_file():
        identity = rf"^https://github\.com/{re.escape(GITHUB_REPO)}/\.github/workflows/release\.yml@.*$"
        res = run([cosign, "verify-blob",
                   "--certificate-identity-regexp", identity,
                   "--certificate-oidc-issuer", "https://token.actions.githubusercontent.com",
                   "--signature", str(stage / "SHA256SUMS.sig"),
                   "--certificate", str(stage / "SHA256SUMS.pem"),
                   str(stage / "SHA256SUMS")], check=False, capture=True, timeout=300)
        if res.returncode != 0:
            raise RuntimeError(f"cosign verify-blob fallita:\n{res.stderr}")
        ok("firma cosign verificata")
    elif require_cosign:
        raise RuntimeError("--require-cosign ma la release non ha firma .sig/.pem")
    else:
        # H49: senza questo warn, un bundle NON firmato passa in silenzio quando
        # VPS1777_REQUIRE_COSIGN=0 è nel .env (la via d'emergenza) e la release
        # non ha .sig/.pem — nessun log, nessun audit. L'interruttore è
        # persistente (letto dal .env a ogni update, incluso l'auto-update
        # giornaliero): chi lo usa per sbloccarsi in una crisi e si dimentica
        # di toglierlo installa senza verifica firma a tempo indeterminato.
        warn("firma cosign NON verificata (release senza .sig/.pem, "
             "VPS1777_REQUIRE_COSIGN=0) — bundle installato senza verifica")


def _bundle_estrai(stage: Path, tarball: str) -> Path:
    """Estrae il tarball in `stage/bundle`, rifiutando ciò che uscirebbe dalla radice."""
    # estrai (path traversal guard)
    bundle = stage / "bundle"
    if bundle.exists():
        shutil.rmtree(bundle)
    bundle.mkdir()
    bundle_root = str(bundle.resolve())
    with tarfile.open(stage / tarball, "r:gz") as tar:
        for m in tar.getmembers():
            dest = (bundle / m.name).resolve()
            # confronto con separatore: senza, /bundle-evil passerebbe il
            # prefix-check di /bundle. E rifiuta link/hardlink fuori radice.
            if dest != bundle.resolve() and not str(dest).startswith(bundle_root + os.sep):
                raise RuntimeError(f"bundle malformato (path traversal): {m.name}")
        # Si decide PRIMA quale strada, guardando se questo Python ha i filtri (25/11/2026, visto
        # da Sagoma): con `try/except TypeError` attorno all'estrazione, un TypeError nato DENTRO
        # l'estrazione per un altro motivo faceva ripiegare sulla strada senza filtro, a metà lavoro.
        if hasattr(tarfile, "data_filter"):
            # Python ≥3.11.4: blocca anche symlink/device/permessi anomali
            tar.extractall(bundle, filter="data")
        else:
            # Python senza `filter=`: quello che `filter="data"` rifiuterebbe lo si rifiuta qui
            # (un collegamento può puntare fuori radice anche se il suo NOME sta dentro).
            for m in tar.getmembers():
                if not (m.isreg() or m.isdir()):
                    raise RuntimeError(f"bundle malformato (collegamento o file speciale): {m.name}")
            tar.extractall(bundle)
    return bundle


def fetch_bundle(repo: Path, release: dict, require_cosign: bool) -> Path:
    """Scarica e verifica il runtime bundle della release. Ritorna la dir bundle/."""
    version = norm_ver(release["tag_name"])
    stage = staging_dir(repo, version)
    stage.mkdir(parents=True, exist_ok=True)
    tarball = _bundle_scarica(release, stage, version)
    _bundle_sha256(stage, tarball)
    _bundle_firma(repo, stage, require_cosign)
    bundle = _bundle_estrai(stage, tarball)

    # Se questo update gira da root, ciò che ha appena creato deve restare
    # dell'operator: altrimenti il PROSSIMO update (lanciato da lui, com'è
    # giusto) non potrebbe scrivere qui dentro.
    reclaim_ownership(stage, repo)
    return bundle


def load_manifest(path: Path) -> dict:
    return json.loads(path.read_text()) if path.is_file() else {"files": {}}


def is_protected(rel: str) -> bool:
    return any(rel == p.rstrip("/") or rel.startswith(p) for p in PROTECTED_PREFIXES)


def sync_managed_files(repo: Path, bundle: Path) -> None:
    """Applica i file gestiti dal bundle al repo; rimuove i gestiti obsoleti
    (presenti nel vecchio manifest, assenti dal nuovo). Mai i PROTECTED."""
    new_manifest = load_manifest(bundle / "bundle-manifest.json")
    old_manifest = load_manifest(repo / "bundle-manifest.json")
    for rel in sorted(new_manifest["files"]):
        if is_protected(rel):
            continue
        src, dst = bundle / rel, repo / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    shutil.copy2(bundle / "bundle-manifest.json", repo / "bundle-manifest.json")
    for rel in sorted(set(old_manifest["files"]) - set(new_manifest["files"])):
        if is_protected(rel):
            continue
        target = repo / rel
        if target.is_file():
            target.unlink()
            log(f"file gestito obsoleto rimosso: {rel}")


def save_rollback_files(repo: Path, version: str, bundle: Path) -> Path:
    """Copia lo stato corrente dei file gestiti in releases/<current>/rollback-files."""
    stage = staging_dir(repo, version)
    # La dir della versione CORRENTE può essere stata creata da un update
    # lanciato come root: senza riallineare la proprietà non potremmo scriverci
    # dentro la cartella di rollback (ed è proprio dove si moriva).
    reclaim_ownership(stage, repo)
    dest = stage / "rollback-files"
    if dest.exists():
        shutil.rmtree(dest)
    try:
        dest.mkdir(parents=True)
    except PermissionError as exc:
        die(f"non riesco a creare {dest} ({exc}).\n"
            f"È una deriva di proprietà: qualcosa sotto {repo / 'releases'} non è tuo.\n"
            f"Rimedio: sudo chown -R $(id -u):$(id -g) {repo / 'releases'}")
    rels = set(load_manifest(bundle / "bundle-manifest.json")["files"]) | \
        set(load_manifest(repo / "bundle-manifest.json")["files"])
    for rel in sorted(rels):
        src = repo / rel
        if src.is_file() and not is_protected(rel):
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / rel)
    if (repo / "bundle-manifest.json").is_file():
        shutil.copy2(repo / "bundle-manifest.json", dest / "bundle-manifest.json")
    return dest


def restore_rollback_files(repo: Path, rollback_dir: Path, bundle: Path) -> None:
    """Ripristina i file gestiti salvati; rimuove quelli introdotti dal nuovo bundle."""
    new_manifest = load_manifest(bundle / "bundle-manifest.json")
    saved = {str(p.relative_to(rollback_dir))
             for p in rollback_dir.rglob("*") if p.is_file()}
    for rel in sorted(set(new_manifest["files"]) - saved):
        if is_protected(rel):
            continue
        target = repo / rel
        if target.is_file():
            target.unlink()
    for rel in sorted(saved):
        src, dst = rollback_dir / rel, repo / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


# ─────────────────────────────────────────── immagini

def image_base(repo: Path) -> str:
    return env_read(repo).get("VPS1777_IMAGE_BASE", "ghcr.io/neo1777")


def image_ref(repo: Path, svc: str, version: str) -> str:
    return f"{image_base(repo)}/vps1777-{svc}:{norm_ver(version)}"


# H22 (27/09/2026) — «gira solo il digest verificato» vive anche nel compose. Ogni
# immagine vps1777 in compose.yaml è `…:${VPS1777_TAG}${VPS1777_DIGEST_<SVC>:+@…}`, e i
# digest li scrive nel `.env` solo la CLI, col tag, dopo `verify_digests`. Così anche un
# `docker compose pull && up` lanciato a mano gira il digest verificato.
# Due regole che reggono tutto:
#   · il PULL della CLI va per tag (digest spenti: `versione_env(x, None)`). Misurato:
#     `docker pull nome:tag@digest` lascia l'immagine SENZA tag, e verify_digests la
#     cerca per tag. Si scarica per tag, si verifica, poi si accende il pin;
#   · ogni env di versione nasce da `versione_env`: le variabili in env= vincono sul
#     `.env`, e un env col solo tag, in un rollback, farebbe girare il tag vecchio coi
#     digest nuovi rimasti nel `.env` — cioè le immagini nuove.
def digest_var(svc: str) -> str:
    return "VPS1777_DIGEST_" + svc.upper().replace("-", "_")


def versione_env(tag: str, rif: dict[str, str] | None) -> dict[str, str]:
    """Le variabili di una versione: il tag e un digest per servizio.

    `rif` mappa servizio → `nome@sha256:…` (images.lock o `previous_images`). Senza
    riferimento, o con uno malformato, il digest è VUOTO: il pin si spegne e resta il
    tag, cioè il comportamento di prima. Vuoto e presente, non assente: in env= deve
    coprire un valore pieno rimasto nel `.env`."""
    env = {"VPS1777_TAG": tag}
    for svc in SERVICES:
        ref = (rif or {}).get(svc) or ""
        dig = ref.rpartition("@")[2] if "@" in ref else ""
        env[digest_var(svc)] = dig if re.fullmatch(r"sha256:[0-9a-f]{64}", dig) else ""
    return env


def versione_set(repo: Path, tag: str, rif: dict[str, str] | None) -> None:
    """Scrive nel `.env` tag e digest di una versione, in una sola sostituzione."""
    env_set_molti(repo, versione_env(tag, rif))


def immagini_attive(repo: Path, version: str, files: list[Path] | None = None) -> set[str]:
    """I servizi di SERVICES la cui immagine lo stack attivo usa DAVVERO, alla `version`.

    Si chiede a compose (`config --images`, che rispetta i profili: misurato il 01/10/2026,
    con Tailscale + overlay caddy-dns01 l'immagine vps1777-caddy-dns01 NON compare, con
    Caddy sì) invece di dedurlo dalle feature: la lista delle feature è una copia della
    regola, il compose È la regola. I digest sono spenti (`versione_env(x, None)`) perché
    la domanda è sul nome per TAG, quello con cui verify_digests cerca.
    ⚠️ Se compose non risponde, SOLLEVA: «non so quali immagini usa lo stack» non è
    «nessuna», e un verify che non verifica niente sarebbe un verde falso.
    """
    res = run([*compose_cmd(repo, files=files), "config", "--images"],
              capture=True, check=False, env=versione_env(version, None))
    if res.returncode != 0:
        raise RuntimeError("non so quali immagini usa lo stack (compose config --images "
                           f"fallito: {(res.stderr or '').strip()[:200]})")
    usate = {r.strip() for r in res.stdout.splitlines() if r.strip()}
    return {svc for svc in SERVICES if image_ref(repo, svc, version) in usate}


def verify_digests(repo: Path, lock: dict[str, str], version: str,
                   attivi: set[str] | None = None) -> None:
    """Le immagini scaricate combaciano con images.lock?

    `attivi` = i servizi che lo stack usa (`immagini_attive`). 🔴 PRIMA (fino al
    01/10/2026) si pretendeva sul disco OGNI servizio di SERVICES: giusto finché tutte
    le immagini erano obbligatorie. Con `caddy-dns01`, opzionale, ogni update di chi
    non ha la feature sarebbe morto qui su «immagine non presente dopo il pull» — il
    pull non la scarica, perché il compose non la usa. Ma saltarla in silenzio
    sarebbe l'altro difetto: un servizio del lock che non si verifica si DICE.
    None = tutti (il comportamento di prima, per chi non sa dire quali). Solo le
    immagini di SERVICES_OPZIONALI possono essere saltate: le obbligatorie si verificano
    comunque, anche se `attivi` le dimenticasse.
    """
    for svc in SERVICES:
        if attivi is not None and svc in SERVICES_OPZIONALI and svc not in attivi:
            log(f"{svc}: nel lock ma non attivo in questo stack — non verificato")
            continue
        ref = image_ref(repo, svc, version)
        locked = lock.get(svc, "")
        res = run(["docker", "image", "inspect", "--format",
                   "{{json .RepoDigests}}", ref], capture=True, check=False)
        if res.returncode != 0:
            raise RuntimeError(f"immagine non presente dopo il pull: {ref}")
        digests = json.loads(res.stdout.strip())
        if locked not in digests:
            raise RuntimeError(
                f"digest mismatch per {svc}: lock={locked} locale={digests}")
    ok("digest verificati contro images.lock")


def capture_current_images(repo: Path, version: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for svc in SERVICES:
        ref = image_ref(repo, svc, version)
        res = run(["docker", "image", "inspect", "--format",
                   "{{json .RepoDigests}}", ref], capture=True, check=False)
        if res.returncode == 0:
            digests = json.loads(res.stdout.strip())
            if digests:
                out[svc] = digests[0]
    return out


def prune_old_images(repo: Path, keep_versions: set[str], history: list[dict]) -> None:
    # le versioni viste stanno nei campi from/to della history
    seen: set[str] = set()
    for h in history:
        for k in ("from", "to"):
            v = norm_ver(str(h.get(k) or ""))
            if v:
                seen.add(v)
    seen -= {norm_ver(v) for v in keep_versions if v}
    for ver in seen:
        if not ver or ver == "dev":
            continue
        for svc in SERVICES:
            run(["docker", "image", "rm", image_ref(repo, svc, ver)],
                check=False, capture=True)
    # le immagini dev (build locali pre-bootstrap) restano finché non le si
    # rimuove a mano: sono il paracadute del bootstrap.


# ───────────────────────────────────── spazio disco richiesto da un update

# Il pavimento storico. Resta come minimo assoluto: sotto questa soglia non si
# aggiorna nemmeno se la stima dicesse di meno.
SPAZIO_MINIMO_UPDATE = 5 * 1024**3


def backup_piu_grande(repo: Path) -> int:
    """Byte del backup cifrato più grande che c'è, su ENTRAMBI i livelli
    (core in `backups/`, archivio in `backups/archivio/` — dal 0.43.13).
    0 se non ce n'è nessuno."""
    d = repo / "backups"
    if not d.is_dir():
        return 0
    try:
        core = max((f.stat().st_size for f in d.glob("vps1777-*.tar.age")), default=0)
        arch = max((f.stat().st_size
                    for f in (d / "archivio").glob("vps1777-archivio-*.tar.age")), default=0)
        return max(core, arch)
    except OSError:
        return 0


# Dove stanno gli snapshot. Fino al 26/12/2026 in `backups/pre-update/`: ma `backups/` è l'unica cartella che
# il contenitore dei backup può scrivere (i volumi e il repo li vede in sola lettura, H82), e un tar cambiato lì
# un rollback lo rimetteva nel volume vivo. `var/` quel contenitore la vede in sola lettura.
SNAPSHOT_DIR = Path("var") / "snapshot" / "pre-update"
SNAPSHOT_DIR_DI_PRIMA = Path("backups") / "pre-update"


def _snapshot_su_disco(repo: Path) -> list[Path]:
    """Le cartelle di snapshot, nel posto di oggi e in quello di prima: per contare, potare, ripulire. Per
    RIPRISTINARE da soli vale solo il posto di oggi (`snapshot_latest`, `snapshot_verso`)."""
    return [d for base in (repo / SNAPSHOT_DIR, repo / SNAPSHOT_DIR_DI_PRIMA) if base.is_dir()
            for d in sorted(base.iterdir()) if d.is_dir()]


def snapshot_piu_recente_bytes(repo: Path) -> int:
    """Byte dello snapshot pre-update più recente (somma dei suoi file). 0 se
    non ce n'è. È la miglior previsione di quanto scriverà il PROSSIMO snapshot:
    dal 0.43.13 il backup cifrato è compresso e diviso in due livelli, quindi
    non dice più quanto pesa l'archivio in chiaro — lo snapshot sì."""
    try:
        snaps = sorted(_snapshot_su_disco(repo), key=lambda d: d.name)
        if not snaps:
            return 0
        return sum(f.stat().st_size for f in snaps[-1].rglob("*") if f.is_file())
    except OSError:
        return 0


def spazio_richiesto_update(repo: Path) -> tuple[int, str]:
    """Quanto spazio serve per un update, stimato sul disco invece che a occhio.

    IL DIFETTO CHE CURA, misurato sulla VPS il 27/07/2026: la guardia chiedeva
    5 GiB fissi, e le due operazioni che protegge ne consumano ~5,0 GB — il
    backup cifrato (2,58 GB) più lo snapshot pre-update (~2,4 GB). Una soglia
    pari al costo dell'operazione che sorveglia autorizza esattamente l'update
    che non ci sta.

    ⭐ MA IL DIFETTO VERO È UN ALTRO, ed è la ragione per cui questa è una
    funzione e non un numero più grande: 5 GiB era una COSTANTE misurata contro
    un dato che CRESCE. L'archivio raddoppia e la soglia no; il giorno in cui un
    backup pesa 4 GB la guardia dice sì a un update che ne consuma 9. Una
    guardia costante su un bersaglio mobile non invecchia male — invecchia in
    silenzio, e sembra sempre verde.

    Ritorna (byte richiesti, perché) — il perché finisce nel messaggio d'errore:
    una soglia che non dice come è nata non si può contestare.
    """
    rif = backup_piu_grande(repo)
    snap = snapshot_piu_recente_bytes(repo)
    if rif == 0 and snap == 0:
        return (SPAZIO_MINIMO_UPDATE,
                "nessun backup da cui stimare: applico il minimo storico di 5 GiB")
    # ⚠️ 29/08 — dal 0.43.13 il backup cifrato è COMPRESSO e diviso in due livelli:
    #   il core pesa KB e l'archivio ~metà del volume. «2 × backup» sottostimava
    #   lo snapshot pre-update, che è il volume IN CHIARO (9,7 GB misurati) —
    #   e una guardia che sottostima autorizza l'update che riempie il disco a
    #   metà snapshot. Lo snapshot lo stima l'ULTIMO SNAPSHOT (stessi volumi,
    #   stesso formato); il backup lo stima il backup più grande. Senza uno
    #   snapshot precedente si ricade sul backup, come prima.
    stima_snap = snap if snap else rif
    serve = stima_snap + rif + 1024**3
    if snap:
        perche = (f"l'ultimo snapshot pre-update pesa {snap / 1024**3:.1f} GiB, il backup "
                  f"più grande {rif / 1024**3:.1f} GiB: un update li scrive entrambi, "
                  f"più 1 GiB di margine")
    else:
        perche = (f"il backup più grande pesa {rif / 1024**3:.1f} GiB e un update ne scrive "
                  f"due (l'archivio cifrato + lo snapshot pre-update), più 1 GiB di margine")
    return (max(serve, SPAZIO_MINIMO_UPDATE), perche)


# ─────────────────────────────────────────── snapshot volumi (pre-update)

def backup_sh_della_release(repo: Path, bundle: Path | None) -> Path:
    """Il `backup.sh` con cui fare il backup pre-update: quello della RELEASE che
    sta arrivando, copiato nel repo prima di lanciarlo.

    🔴 MISURATO il 29/08/2026 sull'update 0.43.12 → 0.43.13 (unit auto-update,
       fail-closed, stack intatto): la CLI si auto-aggiorna dal bundle allo step
       4 e chiama `backup.sh` allo step 7 — ma `backup.sh` nel repo viene
       sincronizzato dal bundle solo DOPO, oltre il punto di non ritorno. La CLI
       nuova ha passato `--senza-archivio` allo script vecchio, che conosceva
       solo `--prune-only`: «uso: …», exit 2, update annullato. *Ogni flag nuovo
       a backup.sh rompeva l'update in cui nasceva.*
    ⭐ La cura non è lanciarlo DAL bundle: backup.sh deriva repo, `.env`,
       `secrets/` e il recipient dalla PROPRIA posizione (`$SCRIPT_DIR/..`), e dal
       bundle farebbe il backup del bundle. Si copia nel repo — è lo stesso file,
       già verificato cosign, che `sync_managed_files` copierà comunque dopo —
       e si lancia da lì. Se l'update abortisce, nel repo resta lo script nuovo
       con la CLI vecchia: compatibile (senza flag fa il default), non un buco.
    Senza bundle (o bundle senza tools/backup.sh) resta quello del repo."""
    dentro_repo = repo / "tools" / "backup.sh"
    if bundle is None:
        return dentro_repo
    nel_bundle = bundle / "tools" / "backup.sh"
    if not nel_bundle.is_file():
        return dentro_repo
    try:
        if dentro_repo.is_file() and dentro_repo.read_bytes() == nel_bundle.read_bytes():
            return dentro_repo
        shutil.copy2(nel_bundle, dentro_repo)
        log("backup.sh: uso quello della release in arrivo (copiato dal bundle verificato)")
    except OSError as exc:
        warn(f"backup.sh: non riesco a copiare quello della release ({exc}) — uso quello del repo")
    return dentro_repo


def snapshot_stale_excluded(base: Path) -> list[Path]:
    """I .tar di volumi ESCLUSI rimasti negli snapshot già sul disco.

    Logica pura (testabile): gli snapshot creati da una CLI precedente a questo
    fix contengono `nlm-auth.tar` in chiaro. Aggiornare la CLI non basta: quel
    residuo va rimosso, o il segreto resta lì fino al prune (72h) — o per sempre,
    se l'ultimo snapshot è quello tenuto come `keep`."""
    if not base.is_dir():
        return []
    stale = []
    for snap in sorted(d for d in base.iterdir() if d.is_dir()):
        for vol in SNAPSHOT_EXCLUDED_VOLUMES:
            tar = snap / f"{vol}.tar"
            if tar.is_file():
                stale.append(tar)
    return stale


def snapshot_purge_excluded(repo: Path) -> int:
    """Cancella i .tar esclusi lasciati dagli snapshot vecchi. Mai fatale."""
    removed = 0
    for tar in [*snapshot_stale_excluded(repo / SNAPSHOT_DIR), *snapshot_stale_excluded(repo / SNAPSHOT_DIR_DI_PRIMA)]:
        try:
            tar.unlink()
            removed += 1
        except OSError as exc:
            warn(f"non rimuovo il residuo {tar.name}: {exc}")
    if removed:
        ok(f"rimossi {removed} .tar di volumi esclusi da snapshot precedenti "
           f"({', '.join(SNAPSHOT_EXCLUDED_VOLUMES)} — {SNAPSHOT_EXCLUDED_REASON})")
    return removed


def _ripristino_che_tiene_gli_indici(repo: Path, bundle: Path | None) -> Path | None:
    """Il `restore.sh` che sa rimettere uno snapshot senza indici: della release in arrivo, o del repo. None se
    nessuno dei due lo sa fare: allora gli indici restano nello snapshot, come prima."""
    for base in (bundle, repo):
        f = base / "tools" / "restore.sh" if base is not None else None
        if f is not None and f.is_file() and '"senza_indici"' in f.read_text(encoding="utf-8", errors="replace"):
            return f
    return None


def snapshot_create(repo: Path, from_version: str, to_version: str, bundle: Path | None = None) -> Path:
    # prima di crearne uno nuovo, ripulisci il chiaro lasciato dalle CLI vecchie
    snapshot_purge_excluded(repo)
    ripristino = _ripristino_che_tiene_gli_indici(repo, bundle)
    senza = "".join(f" --exclude '{m}'" for m in SNAPSHOT_SENZA) if ripristino else ""
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    snap = repo / SNAPSHOT_DIR / f"{norm_ver(to_version)}-{ts}"
    snap.mkdir(parents=True, exist_ok=True)
    for d in (snap, snap.parent, snap.parent.parent):     # i volumi in chiaro: solo chi gestisce la macchina
        d.chmod(0o700)
    # SNAPSHOT_VOLUMES, non DATA_VOLUMES: vedi il commento su H14 in testa al
    # file — lo snapshot è in chiaro, i cookie Google non ci entrano.
    try:
        for vol in SNAPSHOT_VOLUMES:
            log(f"snapshot volume {vol}…")
            run(["docker", "run", "--rm",
                 "-v", f"vps1777_{vol}:/src:ro", "-v", f"{snap}:/dst",
                 "--entrypoint", "sh", BUSYBOX,
                 "-c", f"cd /src && tar cf /dst/{vol}.tar{senza} ."], check=True)
        impronte = {vol: _impronta_file(snap / f"{vol}.tar") for vol in SNAPSHOT_VOLUMES}
        if ripristino:
            # Lo snapshot porta con sé chi lo sa rimettere: un ritorno indietro rimette PRIMA gli strumenti della
            # versione vecchia, e il suo `restore.sh` svuoterebbe il volume, indici compresi.
            shutil.copyfile(ripristino, snap / "restore.sh")
            impronte["restore.sh"] = _impronta_file(snap / "restore.sh")
    except BaseException:
        # Uno snapshot a metà (disco pieno, processo fermato) NON deve restare lì: era la
        # cartella più recente, e un rollback coi dati avrebbe ripristinato da un tar troncato.
        _togli_snapshot_incompleto(snap)
        raise
    for vol in SNAPSHOT_EXCLUDED_VOLUMES:
        log(f"snapshot volume {vol}: ESCLUSO — {SNAPSHOT_EXCLUDED_REASON}")
    (snap / "meta.json").write_text(json.dumps({
        "from_version": from_version, "to_version": to_version,
        "created_at": now_iso(), "volumes": SNAPSHOT_VOLUMES,
        "excluded_volumes": SNAPSHOT_EXCLUDED_VOLUMES,
        "excluded_reason": SNAPSHOT_EXCLUDED_REASON,
        "senza_indici": ripristino is not None,
        "sha256": impronte}, indent=2) + "\n")
    ok(f"snapshot locale: {snap}")
    return snap


def _togli_snapshot_incompleto(snap: Path) -> None:
    """Toglie una cartella di snapshot nata a metà. I tar li scrive un container (root): se da
    qui non si riesce, resta senza `meta.json` e `snapshot_latest` non la considera."""
    try:
        shutil.rmtree(snap)
    except OSError:
        run(["docker", "run", "--rm", "-v", f"{snap.parent}:/dst", "--entrypoint", "rm",
             BUSYBOX, "-rf", f"/dst/{snap.name}"], check=False, timeout=600)
    if snap.exists():
        warn(f"snapshot incompleto non rimosso: {snap} (senza meta.json: non verrà usato)")


def _impronta_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while blocco := f.read(1 << 20):
            h.update(blocco)
    return h.hexdigest()


def snapshot_rovinato(snap: Path) -> str:
    """"" se ogni tar è quello che è stato scritto, altrimenti che cosa non torna. Guarda i guasti del disco,
    non chi vuole ingannare: chi può scrivere qui può riscrivere anche `meta.json`. Uno snapshot nato prima
    delle impronte non ne ha, e non si può giudicare: vale "" come prima."""
    impronte = snapshot_meta(snap).get("sha256")
    if not isinstance(impronte, dict):
        return ""
    for vol in SNAPSHOT_VOLUMES:
        try:
            if _impronta_file(snap / f"{vol}.tar") != impronte.get(vol):
                return f"{vol}.tar non è più quello che era stato scritto"
        except OSError as exc:
            return f"{vol}.tar non si legge ({exc.strerror or exc})"
    return ""


def snapshot_completo(snap: Path) -> bool:
    """`meta.json` si scrive per ULTIMO: se manca, i tar non sono arrivati tutti in fondo."""
    return (snap / "meta.json").is_file()


def _restore_dello_snapshot(repo: Path, snap: Path) -> Path | None:
    """Il `restore.sh` che lo snapshot porta con sé, copiato in `tools/` (cerca il repo dalla propria posizione).
    None se lo snapshot non ne ha, o se non ci si può fidare: si usa quello del repo, che i DATI li rimette comunque.

    È uno script che parte sull'host. Perciò vale solo da `SNAPSHOT_DIR`, dove scrive solo chi gestisce la macchina: nel
    posto di prima (`backups/`) scrive anche il contenitore dei backup, che saprebbe rifare pure l'impronta. E vale
    solo se la sua impronta c'è e torna."""
    if not snapshot_meta(snap).get("senza_indici"):
        return None
    perche = "sta nel posto di prima"
    if snap.parent.resolve() == (repo / SNAPSHOT_DIR).resolve():
        impronte = snapshot_meta(snap).get("sha256")
        attesa = impronte.get("restore.sh") if isinstance(impronte, dict) else None
        copia = repo / "tools" / ".restore-dello-snapshot.sh"
        try:
            copia.unlink(missing_ok=True)
            shutil.copyfile(snap / "restore.sh", copia)
            if attesa and _impronta_file(copia) == attesa:      # si guarda la copia: è quella che parte
                return copia
            perche = "la sua impronta manca o non torna"
        except OSError as exc:
            perche = str(exc.strerror or exc)
        with contextlib.suppress(OSError):
            copia.unlink(missing_ok=True)
    warn(f"non uso il restore.sh dello snapshot ({perche}): uso quello del repo. I dati tornano; se è di una versione "
         "prima della 0.98.71 gli indici della ricerca per senso si perdono, e vanno rifatti")
    return None


def snapshot_restore(repo: Path, snap: Path, *, gia_controllato: bool = False) -> None:
    """`gia_controllato`: il rollback a mano ha appena guardato le impronte, a stack acceso. Rileggere i tar
    adesso allungherebbe il fermo senza dire niente di nuovo."""
    if not snapshot_completo(snap):
        raise RuntimeError(f"lo snapshot {snap.name} è incompleto (manca meta.json): non lo ripristino")
    guasto = "" if gia_controllato else snapshot_rovinato(snap)
    if guasto:
        raise RuntimeError(f"lo snapshot {snap.name} è rovinato ({guasto}): non lo ripristino")
    # si chiede a restore.sh esattamente ciò che lo snapshot contiene: i volumi
    # esclusi non sono lì e non vanno toccati (il volume vivo resta com'è).
    suo = _restore_dello_snapshot(repo, snap)
    try:
        run(["bash", str(suo or repo / "tools" / "restore.sh"), "--yes",
             "--volumes-only", ",".join(SNAPSHOT_VOLUMES), str(snap)], check=True)
    finally:
        if suo:
            suo.unlink(missing_ok=True)


def snapshot_latest(repo: Path) -> Path | None:
    base = repo / SNAPSHOT_DIR
    if not base.is_dir():
        return None
    # per mtime, non per nome: i nomi iniziano con la versione (0.10.0 < 0.9.0
    # lessicograficamente) → l'ordinamento per stringa sceglierebbe il più vecchio
    # e solo quelli COMPLETI: una cartella senza meta.json è uno snapshot interrotto
    tutti = [d for d in base.iterdir() if d.is_dir()]
    for d in tutti:
        if not snapshot_completo(d):
            warn(f"snapshot incompleto ignorato: {d.name} (manca meta.json)")
    snaps = sorted((d for d in tutti if snapshot_completo(d)),
                   key=lambda d: d.stat().st_mtime, reverse=True)
    return snaps[0] if snaps else None


def snapshot_meta(snap: Path) -> dict:
    """Il `meta.json` di uno snapshot (da che versione a che versione, e quando); {} se manca
    o non si legge."""
    try:
        dati = json.loads((snap / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return dati if isinstance(dati, dict) else {}


def _stessa_versione(a: object, b: object) -> bool:
    return bool(a) and bool(b) and norm_ver(str(a)) == norm_ver(str(b))


def snapshot_verso(repo: Path, versione: object, da: object = None,
                   dove: Path = SNAPSHOT_DIR) -> Path | None:
    """Lo snapshot fatto prima dell'update che ha portato a `versione` (e, se `da` è dato,
    partendo proprio da `da`): il più recente fra quelli completi il cui `meta.json` lo dice.

    PERCHÉ ESISTE (28/11/2026, rilettura dei documenti e poi di chi rilegge l'update). Ogni
    update fa uno snapshot prima di toccare i dati, ANCHE quello che poi muore al pull o torna
    indietro da solo. «Il più recente» (`snapshot_latest`) dopo un tentativo fallito è quindi
    lo snapshot di quel tentativo, non quello dell'update che ha portato alla versione in
    esercizio: `rollback --with-data` rimetteva i dati di un attimo prima del tentativo, cioè
    proprio quelli da cui si voleva tornare indietro. Chi è stato scattato per che cosa lo dice
    `meta.json` (`from_version`, `to_version`), che fino a qui nessuno rileggeva.

    Il `da` serve al rollback: dopo un rollback manuale (in esercizio la 1.0, precedente la 1.1)
    un secondo `rollback --with-data` troverebbe lo snapshot «verso la 1.0» di quando la 1.0 fu
    installata, coi dati di allora. Con le due condizioni non trova niente, e si ferma."""
    base = repo / dove
    if not base.is_dir() or not versione:
        return None
    buoni = []
    for d in base.iterdir():
        if not d.is_dir() or not snapshot_completo(d):
            continue
        meta = snapshot_meta(d)
        if not _stessa_versione(meta.get("to_version"), versione):
            continue
        if da is not None and not _stessa_versione(meta.get("from_version"), da):
            continue
        buoni.append(d)
    return max(buoni, key=lambda d: d.stat().st_mtime) if buoni else None


def snapshot_elenco(repo: Path) -> list[str]:
    """Gli snapshot completi, dal più recente, una riga ciascuno: nome, da che versione a che
    versione, quando. Per dire a chi ha un guasto in corso che cosa c'è davvero."""
    righe = []
    for d in sorted((d for d in _snapshot_su_disco(repo) if snapshot_completo(d)),
                    key=lambda d: d.stat().st_mtime, reverse=True):
        meta = snapshot_meta(d)
        righe.append(f"{d.name}: da {meta.get('from_version') or '?'} a "
                     f"{meta.get('to_version') or '?'}, del {meta.get('created_at') or '?'}"
                     + (" (nel posto di prima)" if d.parent == repo / SNAPSHOT_DIR_DI_PRIMA else ""))
    return righe


def snapshot_versioni_da_tenere(base: Path | list[Path], quante: int = 3) -> set[Path]:
    """Lo snapshot più recente di ciascuna delle ultime `quante` VERSIONI.

    🔴 PERCHÉ ESISTE (voce `f9818614`, misurata sulla VPS viva il 27/07; sì di @Neo
      il 16/08: «sì penso sia meglio avere tutto»). La retention era tarata **solo
      sul TEMPO** (72h) — ma il VOLUME dipende dal RITMO DI RILASCIO, e il ritmo non
      è parametro di nessuno. Misurato: 8 release in 10 ore riempirono la finestra in
      un giorno solo, e **non esisteva più nessuno snapshot più vecchio di quella
      notte**. La garanzia che l'utente legge — «72 ore di margine» — era vera sul
      TEMPO e falsa sulle VERSIONI coperte: se un difetto era entrato ieri, lo stato
      pre-ieri non era più raggiungibile per rollback.
    ⭐ Un margine dichiarato in TEMPO viene consumato da un RITMO che nessuno misura.
      Questa funzione aggiunge l'asse che mancava: *quante versioni indietro posso
      tornare*, che è la domanda vera quando si fa rollback.

    🛡️ E IL VINCOLO DI SICUREZZA, dichiarato perché questa è l'unica parte di vps1777
      che CANCELLA dati non rigenerabili: **questa funzione può solo PROTEGGERE DI
      PIÙ, mai cancellare di più.** Restituisce un insieme che si AGGIUNGE al `keep`
      esistente; se sbaglia a leggere un nome, quello snapshot ricade nella regola a
      tempo di prima — cioè il comportamento precedente, non uno peggiore. *Il costo
      di un errore qui è spazio su disco, non un backup perduto.*
    """
    cartelle = base if isinstance(base, list) else sorted(base.iterdir()) if base.is_dir() else []
    per_versione: dict[str, Path] = {}
    for d in cartelle:
        if not d.is_dir():
            continue
        m = re.match(r"^(\d+\.\d+\.\d+)", d.name)
        if not m:
            continue          # nome che non dichiara una versione → regola a tempo
        ver = m.group(1)
        pre = per_versione.get(ver)
        if pre is None or d.stat().st_mtime > pre.stat().st_mtime:
            per_versione[ver] = d
    # le ultime N per ORDINE DI VERSIONE, non alfabetico: «0.10.0» < «0.9.0» come
    # stringhe, e l'ordinamento lessicografico terrebbe la versione sbagliata —
    # è la stessa trappola già dichiarata in snapshot_latest().
    def _chiave(v: str) -> tuple[int, ...]:
        return tuple(int(x) for x in v.split("."))
    ultime = sorted(per_versione, key=_chiave, reverse=True)[:quante]
    return {per_versione[v] for v in ultime}


def snapshot_prune(repo: Path, keep: Path | None, keep_versioni: int = 2,
                   anche: Path | None = None) -> None:
    """Pota gli snapshot pre-update: restano l'ultimo delle ultime `keep_versioni`
    VERSIONI (default n e n-1) più l'eventuale `keep` e l'eventuale `anche` — tutto il
    resto va via SUBITO, senza finestra a tempo.

    `anche` (28/11/2026) è lo snapshot della versione IN ESERCIZIO (`snapshot_verso`), l'unico
    che un `rollback --with-data` può usare. «Le ultime due versioni» si contano sul nome,
    cioè sulla versione verso cui si andava: dopo due tentativi falliti verso due versioni
    diverse i protetti erano quelli dei due tentativi, e lo snapshot della versione in
    esercizio veniva cancellato. Come `keep`, può solo proteggere di più.

    📜 LA STORIA DELLE DUE DECISIONI, perché questa funzione le porta entrambe:
    · 16/08 (voce f9818614, Neo: «sì penso sia meglio avere tutto»): la regola
      era 72h ∧ ultime-3-versioni — nata da 8 release in 10 ore che avevano
      svuotato la finestra a tempo.
    · 29/08 (Neo, dopo 7 release in 36h × volumi da 10 GB = 48 GB di snapshot
      legittimi su un disco da 118): «ok che volevo tenere tutto ma se è davvero
      inutile e basta n, n-1 per paranoia va bene anche così — dobbiamo farci
      stare quel che serve». La regola a TEMPO è rimossa: il tempo non limita
      il PESO, il numero di versioni sì (tetto naturale, qualunque sia il ritmo).

    🛡️ Il vincolo di sicurezza, aggiornato e dichiarato: l'ultimo snapshot delle
      ultime `keep_versioni` versioni NON è mai cancellabile da qui, qualunque
      cosa dica l'orologio. Una directory il cui nome NON dichiara una versione
      non è giudicabile per versione: per lei sopravvive la vecchia regola a
      72h — l'errore di parsing costa spazio, mai un rollback perduto."""
    tutti = _snapshot_su_disco(repo)
    cutoff = time.time() - 72 * 3600      # SOLO per i nomi senza versione
    protetti = snapshot_versioni_da_tenere(tutti, keep_versioni)
    for d in tutti:
        if d in (keep, anche):
            continue
        if d in protetti:
            continue
        if re.match(r"^\d+\.\d+\.\d+", d.name):
            shutil.rmtree(d, ignore_errors=True)      # fuori da n/n-1: via subito
        elif d.stat().st_mtime < cutoff:
            shutil.rmtree(d, ignore_errors=True)      # senza versione: regola a tempo


def releases_prune(repo: Path, keep_versions: set[str]) -> None:
    base = repo / "releases"
    if not base.is_dir():
        return
    keep_names = {f"v{norm_ver(v)}" for v in keep_versions if v} | {"pre-bootstrap"}
    for d in base.iterdir():
        if d.is_dir() and d.name not in keep_names:
            shutil.rmtree(d, ignore_errors=True)


# ─────────────────────────────────────────── systemd units

# Le direttive di sandboxing di systemd. Su una unit che gira con `User=` non-root
# queste riaccendono `NoNewPrivileges` da sé per applicare il filtro seccomp — e `sudo`,
# che è setuid, smette di funzionare. È così che l'auto-update è morto il 03/08 alle
# 04:32, con `NoNewPrivileges=no` già scritto nel file: la riga **non vince**
# sull'implicazione (misurato sulla VPS con unit transitorie).
#
# ⚠️ L'elenco è PIÙ LARGO di ciò che systemd implica, e di proposito: la
#   `man systemd.exec` documenta l'implicazione solo per `DynamicUser=`, e la prova
#   sulla VPS ha misurato le sei INSIEME — quale delle sei l'accenda non lo sappiamo.
#   Su un servizio che eleva non si indovina cosa è innocuo. (Stessa forma di
#   `_CHIAVI_NOTE` in `services/gateway/app/audit.py`: si dichiara l'ammesso.)
#
# 🔑 È L'ELENCO UNICO DEL REPO: `tools/tests/test_unit_dichiarano_nonewprivileges.py`
#   lo LEGGE da qui invece di riscriverlo — due elenchi che divergono sono il difetto
#   che quel test esiste per impedire.
PREFISSI_SANDBOX = ("Protect", "Restrict", "Lock", "Private", "Memory", "System",
                    "Capability", "RemoveIPC", "DynamicUser", "AmbientCapabilities")

# Direttive PROVATE innocue su una unit che eleva — l'unica porta d'ingresso è una
# MISURA di `NoNewPrivs` in /proc/<pid>/status con la direttiva attiva, mai una
# deduzione dalla man page.
# · ProtectSystem — 27/08/2026, unit transitorie sulla macchina in esercizio
#   (stretta H43): `ProtectSystem=strict` + 5×`ReadWritePaths` + `User=vps1777`
#   → `NoNewPrivs: 0`, e `sudo -n install`/`chown`/`systemctl daemon-reload`
#   whitelisted tutti OK; controprova: scrittura fuori dai ReadWritePaths → EROFS.
#   La ragione è strutturale: ProtectSystem/ReadWritePaths sono MOUNT NAMESPACE,
#   non seccomp — e solo il filtro seccomp implica NNP. (`ReadWritePaths` non è
#   nei prefissi sorvegliati: è un'eccezione alla stretta, non una restrizione.)
# 🔑 Elenco unico del repo, come PREFISSI_SANDBOX: il test lo importa da qui.
SANDBOX_PROVATE_INNOCUE: frozenset = frozenset({"ProtectSystem"})


def _direttive_attive(testo: str) -> list[tuple[str, str]]:
    """(nome, riga) delle direttive che systemd esegue: i commenti no.

    Serve davvero: «NoNewPrivileges» compare NEI COMMENTI delle unit, per spiegare
    perché non lo si vuole. Un controllo che cerca la stringa nel file intero la trova
    lì — *la cura, spiegandosi, scrive ciò che il controllo cerca.*
    """
    fuori = []
    for riga in testo.splitlines():
        r = riga.strip()
        if r and not r.startswith("#") and "=" in r and r[:1].isalpha():
            fuori.append((r.split("=", 1)[0].strip(), r))
    return fuori


def _sandbox_attive(testo: str) -> set[str]:
    return {n for n, _ in _direttive_attive(testo)
            if n != "NoNewPrivileges" and n.startswith(PREFISSI_SANDBOX)
            and n not in SANDBOX_PROVATE_INNOCUE}


def _dichiara_di_elevare(testo: str) -> bool:
    """`NoNewPrivileges=no` è la dichiarazione «questo servizio deve elevare»."""
    for nome, riga in _direttive_attive(testo):
        if nome == "NoNewPrivileges":
            return riga.split("=", 1)[1].strip().lower() in ("no", "false", "off", "0")
    return False


def unit_regredisce(installata: str, in_arrivo: str) -> set[str]:
    """Sandboxing che il bundle AGGIUNGE a una unit che, su QUESTA macchina, eleva.

    🔑 IL GIUDIZIO È RELATIVO, E LA PRIMA VERSIONE NON LO ERA. Avevo scritto il
    controllo come assoluto — «la unit in arrivo dichiara `=no` e porta sandboxing» —
    e misurandolo è risultato **cieco proprio sul caso da cui doveva difendere**: le
    unit dei tag `v0.40.14` e `v0.41.0` non dichiarano `NoNewPrivileges` affatto, il
    ramo non si apriva e il controllo passava. *Cercavo una condizione che esiste solo
    nello stato CURATO, cioè guardavo dove sono io e non da dove arriva il pericolo.*

    Qui la domanda è l'altra: **questo bundle annulla una cura che ho già sul disco?**
    Se la unit installata dichiara `=no` (qui e ora questo servizio eleva) e quella in
    arrivo aggiunge sandboxing, dopo l'update `sudo` non funzionerà più: è un ritorno
    indietro travestito da aggiornamento. Generalizza oltre le sei direttive.

    Vuoto = niente da segnalare. **Non solleva mai**: su una unit installata che non
    dichiara `=no` (o su un testo che non sa leggere) risponde `set()`, cioè «non lo so
    → prosegui». Il fail-closed vale solo sulla regressione riconosciuta — un controllo
    che muore sul dubbio impedirebbe di installare proprio la release che lo sistema.
    """
    if not _dichiara_di_elevare(installata):
        return set()
    return _sandbox_attive(in_arrivo) - _sandbox_attive(installata)


def regressioni_del_bundle(bundle: Path, *, repo: Path,
                           installate: Path = Path("/etc/systemd/system")) -> dict[str, list[str]]:
    """Per ogni unit del bundle: cosa AGGIUNGE rispetto a quella installata sul disco.

    ⚠️ Esiste come funzione a sé, e non inline nel flusso di `cmd_update`, per una
    ragione sola: **così si può provare**. Il ciclo dentro `cmd_update` sarebbe
    verificabile solo con docker, rete e un bundle firmato — cioè da nessuno — e
    l'errore che ci si aspetta lì (scambiare `installata` e `in arrivo`) passerebbe
    tutti i test della funzione pura restando invisibile. `installate` è un parametro
    e non una costante per lo stesso motivo.
    """
    fuori: dict[str, list[str]] = {}
    for src in sorted(bundle.glob("systemd/vps1777-*.service")):
        gia = installate / src.name
        try:
            if not gia.is_file():
                continue  # unit nuova: non c'è niente da annullare
            aggiunte = unit_regredisce(
                gia.read_text(encoding="utf-8", errors="replace"),
                render_unit(src.read_text(encoding="utf-8", errors="replace"), repo))
        except OSError as exc:  # illeggibile → «non lo so», non «va bene»
            log(f"preflight-unit: {src.name} non confrontabile ({exc}) — proseguo")
            continue
        if aggiunte:
            fuori[src.name] = sorted(aggiunte)
    return fuori


def render_unit(text: str, repo: Path) -> str:
    """Sostituisce i placeholder @…@ delle unit con l'utente/home REALI.

    H43: le unit sono installate verbatim ma il deploy è parametrico su
    OPERATOR_USER. Chi esegue l'update è l'operatore stesso (l'updater gira
    come lui): i suoi dati bastano a rendere le unit corrette per QUESTA
    installazione, senza indovinare. Il repo path canonico è il --home con cui
    la CLI è invocata (VPS1777_HOME nelle unit), non un /home/<user>/vps1777
    presunto — così vale anche per un repo fuori dalla home.

    🔴 H55 (01/08) — «CHI ESEGUE L'UPDATE È L'OPERATORE STESSO» ERA UN'ASSUNZIONE.
    La riga sopra lo dice come un vincolo, ma niente impediva a root di lanciare la
    CLI: `getpwuid(getuid())` restituisce chi lancia, quindi **un install eseguito
    da root rendeva le unit con `User=root`** — l'updater automatico con i privilegi
    pieni della macchina, a ogni avvio, per sempre. E in silenzio.

    Il registro attribuiva il fatto (file `root:root`) a «la unit gira come root»,
    che nel repo NON era vero: le unit portano `@OPERATOR_USER@`. Il meccanismo vero
    è questa riga, trovato da abdd732a; il fatto restava, la causa no.

    ⭐ La policy non è nuova e non l'abbiamo decisa noi: `installer/engine.py:30` la
    fissa già — `OPERATOR_USER = "vps1777"`. Era scritta in UN installer su tre,
    mentre gli altri due la deducevano da chi digitava il comando. Qui non si
    inventa una regola: si applica dove mancava.

    ⚠️ Lo stesso difetto vive in `setup.sh:270` (`sed` con `$(id -un)`), in bash —
    quindi non si trova cercando `getuid`. È curato là con lo STESSO messaggio,
    concordato prima di scriverlo perché due testi diversi per un difetto solo si
    leggono come due difetti.

    Logica pura (testabile): text in, text out — il rifiuto è l'unica eccezione, e
    riguarda la configurazione, non il testo."""
    # `OPERATOR_USER` è la via d'uscita, e NON è inventata qui: `deploy.sh:218` la
    # usa già (`OPERATOR_USER="${OPERATOR_USER:-vps1777}"`). Chi installa da root
    # dice chi è l'operatore; chi installa come operatore non cambia niente.
    forzato = os.environ.get("OPERATOR_USER", "").strip()
    if forzato:
        try:
            pw = pwd.getpwnam(forzato)
            user, home = pw.pw_name, pw.pw_dir
        except KeyError:
            # 🔴 PRIMA QUI SI ACCETTAVA E SI SCRIVEVA `user, home = forzato,
            #   f"/home/{forzato}"`, motivato con «l'utente potrebbe non esistere
            #   ANCORA». In astratto regge; applicato a una macchina VIVA no:
            #   systemd rifiuta una unit con un utente inesistente
            #   («Failed to determine user credentials») e il servizio NON PARTE.
            #   ⇒ un difetto di sicurezza sarebbe diventato un'interruzione.
            #   Trovato da abdd732a il 01/08, PRIMA che il comando arrivasse alla
            #   macchina di Neo — dove le quattro unit giravano davvero come root.
            # ⭐ E non c'è un caso legittimo da salvare: negli installer l'utente
            #   si crea PRIMA (installer/engine.py: useradd :306-314, unit :583+).
            #   Se non esiste quando si rendono le unit, qualcosa è già fuori posto.
            raise SystemExit(
                f"🔴 OPERATOR_USER=«{forzato}» non esiste su questa macchina.\n"
                "\n"
                "   Le unit verrebbero installate con un utente che systemd non sa\n"
                "   risolvere: non partirebbero più («Failed to determine user\n"
                "   credentials»), e un problema di privilegi diventerebbe\n"
                "   un'interruzione del servizio.\n"
                "\n"
                "   Crea l'operatore PRIMA — con la home, il repo e i permessi:\n"
                f"       sudo useradd -m -s /bin/bash {forzato}\n"
                f"       sudo usermod -aG docker {forzato}\n"
                f"       sudo chown -R {forzato}:{forzato} <la cartella del repo>\n"
                "   (è quello che fa `installer/engine.py:306-322`, in un colpo solo)\n"
                "\n"
                "   Oppure indica un utente che esiste già:  id <nome>\n"
            ) from None
    else:
        try:
            pw = pwd.getpwuid(os.getuid())
            user, home = pw.pw_name, pw.pw_dir
        except KeyError:  # uid senza voce passwd: non azzardare, lascia i default
            user, home = "vps1777", "/home/vps1777"

    if user == "root":
        raise SystemExit(
            "🔴 le unit systemd verrebbero installate con User=root.\n"
            "\n"
            "   L'operatore di vps1777 NON è chi lancia l'installer: è un utente\n"
            "   dedicato e non privilegiato (installer/engine.py lo fissa a «vps1777»).\n"
            "   Renderizzare le unit come root darebbe all'updater automatico i\n"
            "   privilegi pieni della macchina, a ogni avvio, per sempre.\n"
            "\n"
            "   Dimmi chi è l'operatore e riprovo:\n"
            "       OPERATOR_USER=vps1777 <il comando che hai lanciato>\n"
            "\n"
            "   Oppure lancia l'installer come quell'utente, senza sudo.\n"
        )

    return (text
            .replace("@OPERATOR_USER@", user)
            .replace("@OPERATOR_HOME@", home)
            .replace("@REPO@", str(repo)))


def install_systemd_units(repo: Path, *, enable: bool) -> None:
    src = repo / "systemd"
    if not src.is_dir():
        return
    changed = False
    for unit in sorted(src.glob("vps1777-*")):
        if unit.suffix not in (".service", ".timer", ".path"):
            continue
        # .timer/.path non hanno [Service] → nessun placeholder, ma render è
        # idempotente su testo senza @…@, così il passaggio è uniforme.
        rendered = render_unit(unit.read_text(), repo).encode()
        installed = Path("/etc/systemd/system") / unit.name
        if not installed.is_file() or installed.read_bytes() != rendered:
            tmp = repo / "var" / f".{unit.name}.rendered"
            tmp.parent.mkdir(mode=0o700, exist_ok=True)
            tmp.write_bytes(rendered)
            try:
                sudo(["install", "-m", "644", str(tmp), str(installed)])
            finally:
                tmp.unlink(missing_ok=True)
            changed = True
    if changed:
        sudo(["systemctl", "daemon-reload"])
    cartelle_coda_ingest(repo)
    if enable:
        # auto-update SICURO: acceso solo se dichiarato in VPS1777_FEATURES (default sì).
        # Stato dichiarato AUTORITATIVO: se non è voluto, il timer va spento — una feature
        # tolta dallo stato non deve restare accesa da un install precedente (è il difetto
        # opposto della perdita silenziosa: una feature che resta accesa non richiesta).
        units = unit_da_accendere(repo)
        auto = AUTO_UPDATE_TIMER in units
        sudo(["systemctl", "enable", "--now", *units], check=False)
        if not auto:
            sudo(["systemctl", "disable", "--now",
                  "vps1777-auto-update.timer"], check=False)
    else:
        # update, rollback e auto-rollback (29/09/2026, residuo dell'audit della doc): le
        # unit base restano come sono — un operatore può averne spenta una di proposito —
        # ma il timer dell'auto-update segue lo stato dichiarato, come all'install. Prima
        # togliere `autoupdate` da .env e fare un update lo lasciava acceso, e rimetterlo
        # non lo riaccendeva: OPS.md lo dichiarava («rileggono a metà»).
        allinea_timer_autoupdate(repo)
        # P16: dalla 0.84 /admin/archive mette i file in coda, e senza questa unit
        # nessuno li indicizza. Non è una feature da scegliere: è il modo di caricare.
        # Chi aggiorna da prima non l'ha mai avuta, quindi la si accende qui.
        sudo(["systemctl", "enable", "--now", INGEST_PATH], check=False)


INGEST_PATH = "vps1777-ingest.path"
AUTO_UPDATE_TIMER = "vps1777-auto-update.timer"
UNIT_DIR = Path("/etc/systemd/system")


def unit_da_accendere(repo: Path) -> list[str]:
    """Le unit che un'installazione accende: le quattro di base, più il timer dell'auto-update
    se `autoupdate` è dichiarato in VPS1777_FEATURES. Un posto solo, per l'installazione e per
    `unit-installa`."""
    units = ["vps1777-check-update.timer", "vps1777-update.path",
             "vps1777-secrets-check.timer", INGEST_PATH]
    if "autoupdate" in enabled_features(repo):
        units.append(AUTO_UPDATE_TIMER)
    return units


def cartelle_coda_ingest(repo: Path) -> None:
    """Le cartelle delle code (i caricamenti di /admin/archive e gli indici), di proprietà dell'utente del
    servizio (lo stesso uid del gateway): una creata da systemd o da Docker sarebbe di
    root, e il gateway non ci potrebbe scrivere. Best-effort, come la telemetria."""
    for nome in (INGEST_CODA, INGEST_ESITI, INDICE_CODA, INDICE_ESITI):
        try:
            with _scambio(repo, nome, crea=True) as (radice, dentro):
                _del_servizio(dentro, radice)
        except OSError as exc:
            warn(f"cartella della coda d'indicizzazione non creata (onboarding/{nome}: {exc})")


def _timer_autoupdate_installato() -> bool:
    return (Path("/etc/systemd/system") / "vps1777-auto-update.timer").is_file()


def allinea_timer_autoupdate(repo: Path) -> None:
    """Accende o spegne `vps1777-auto-update.timer` secondo VPS1777_FEATURES.

    Stessa regola dell'install: lo stato dichiarato è autoritativo. Se la unit non è
    installata (un sistema senza systemd, o un'installazione vecchia) non fa niente.
    Spegnere il timer mentre gira il suo stesso servizio è sicuro: `disable --now` ferma
    il timer, non l'update in corso."""
    if not _timer_autoupdate_installato():
        return
    verbo = "enable" if "autoupdate" in enabled_features(repo) else "disable"
    sudo(["systemctl", verbo, "--now", "vps1777-auto-update.timer"], check=False)


# ─────────────────────────────────────────── lock

# Il lucchetto di chi cambia `var/state.json` e lo stack: update, rollback, bootstrap, e dal
# 26/11/2026 anche il `check` giornaliero. Quel giorno il check è partito mentre un update
# stava scambiando i container: ha visto il gateway giù, ha mandato «il servizio non
# risponde» su Telegram e ha scritto `irraggiungibile_da` in uno stato che l'update, un
# minuto dopo, ha riscritto col suo (letto prima): l'allarme falso non ha mai avuto il suo
# «risponde di nuovo», `last_check` è rimasto al giorno prima, e il pannello ha detto
# «non raggiungibile» fino al check successivo. Due processi che leggono, cambiano e
# riscrivono lo stesso file devono mettersi in fila.
#
# CHI lo tiene non si legge dal testo del file (un nome scritto resta anche dopo, e fra il
# flock e la scrittura c'è sempre un istante col nome di prima): lo dice un secondo flock,
# `var/check.lock`, che il check prende DOPO `update.lock` e lascia dopo di lui. Lucchetto
# occupato e `check.lock` tenuto = è un check, e lo si aspetta; `check.lock` libero = è un
# update, e si esce come sempre. L'istante in cui il check ha il primo e non ancora il
# secondo lo copre LOCK_SGUARDI_S: prima di dire «è un update» si riguarda per quel tanto.
LOCK_ATTESA_CHECK_S = 120       # quanto un update aspetta un check
LOCK_SGUARDI_S = 2.0            # quanto si riguarda prima di credere che NON sia un check
CHECK_ATTESA_UPDATE_S = 1800    # quanto un check aspetta un update (che dura minuti)
LOCK_GIRI_DOPO_REEXEC = 5       # il giro rieseguito dalla CLI nuova aspetta il check 5 volte tanto


class CheckInCorso(Exception):
    """Il lucchetto è in mano al check giornaliero da più di LOCK_ATTESA_CHECK_S: non c'è
    nessun update in corso, e chi aspettava non deve buttare via ciò che aveva da fare."""


def _prendi_subito(fh) -> bool:
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


def _un_check_tiene_il_lucchetto(var: Path) -> bool:
    """`check.lock` è tenuto da un altro? (Lo si prova e lo si lascia subito.) Un file che
    non si lascia aprire (creato da un'altra utenza) non è un check: si esce come sempre."""
    try:
        with open(var / "check.lock", "a") as sonda:
            return not _prendi_subito(sonda)
    except OSError:
        return False


def acquire_lock(repo: Path):
    """Il lucchetto, o None se lo tiene un altro update, rollback o bootstrap. Se lo tiene il
    check lo si aspetta fino a LOCK_ATTESA_CHECK_S; oltre, CheckInCorso (non è un «update già
    in corso», e chi chiama non deve trattarlo come tale)."""
    var = repo / "var"
    var.mkdir(mode=0o700, exist_ok=True)
    # "a+" e non "w": aprire con "w" cancellerebbe il nome di chi lo tiene adesso
    fh = open(var / "update.lock", "a+", encoding="utf-8")
    inizio = time.monotonic()
    visto_un_check = False
    while not _prendi_subito(fh):
        ora = time.monotonic()
        if _un_check_tiene_il_lucchetto(var):
            visto_un_check = True
            if ora - inizio >= LOCK_ATTESA_CHECK_S:
                fh.close()
                raise CheckInCorso()
        elif visto_un_check or ora - inizio >= LOCK_SGUARDI_S:
            # il check ha finito e se l'è preso un update, oppure non è mai stato un check
            fh.close()
            return None
        time.sleep(0.2)
    fh.seek(0)
    fh.truncate()
    fh.write(f"update {os.getpid()} {now_iso()}\n")
    fh.flush()
    return fh


def _lock_o_riprova_dopo(repo: Path, occupato: str):
    """Il lucchetto per update, rollback e bootstrap; se non c'è si esce 75 («riprova dopo»)
    col motivo VERO: un altro lavoro, oppure il check giornaliero che non ha ancora finito."""
    try:
        lock = acquire_lock(repo)
    except CheckInCorso:
        _muori_per_il_check()
    if lock is None:
        die(occupato, ESITO_LOCK_OCCUPATO)
    return lock


def _muori_per_il_check(attesa: float = LOCK_ATTESA_CHECK_S) -> None:
    # `attesa`: i secondi aspettati DAVVERO. Il giro rieseguito dalla CLI nuova ne aspetta
    # cinque volte tanti, e il messaggio diceva lo stesso «120» (rilettura del 28/11/2026).
    die(f"il controllo giornaliero (vps1777 check) sta ancora girando dopo "
        f"{round(attesa)} secondi: non c'è nessun update in corso, riprova fra poco",
        ESITO_LOCK_OCCUPATO)


class _LockDelCheck:
    """I due flock del check, tenuti insieme: `update.lock` (la fila) e `check.lock` (chi sono)."""

    def __init__(self, fila, chi) -> None:
        self.fila, self.chi = fila, chi

    def close(self) -> None:
        # prima la fila, poi il nome: finché la fila è occupata, chi guarda vede ancora un check
        self.fila.close()
        self.chi.close()


def _lock_del_check(repo: Path):
    """Il lucchetto per il check: aspetta l'update in corso (fino a CHECK_ATTESA_UPDATE_S),
    poi lo tiene finché gira. Se l'attesa scade torna None e il check gira lo stesso, senza
    lucchetto: un update piantato non deve spegnere le sorveglianze proprio quel giorno."""
    var = repo / "var"
    var.mkdir(mode=0o700, exist_ok=True)
    try:
        fila = open(var / "update.lock", "a+", encoding="utf-8")
        chi = open(var / "check.lock", "a")
    except OSError as exc:
        # un update lanciato da un'altra utenza (root, da una shell) può aver creato i file:
        # le sorveglianze non devono morire su un permesso
        warn(f"il lucchetto non si apre ({exc}): il check gira lo stesso, senza mettersi in fila")
        return None
    if not _prendi_subito(fila):
        log("aspetto: un update è in corso (il check parte quando ha finito)")
        if not _flock_entro(fila, time.monotonic() + CHECK_ATTESA_UPDATE_S, 5.0):
            fila.close()
            chi.close()
            warn(f"l'update tiene il lucchetto da più di {CHECK_ATTESA_UPDATE_S // 60} minuti: "
                 "il check gira lo stesso, e ciò che vede può essere un update a metà")
            return None
    # le sonde lo tengono un istante; senza il nome un update ci scambierebbe per un update
    if not _flock_entro(chi, time.monotonic() + 10.0, 0.1):
        fila.close()
        chi.close()
        warn("check.lock non si lascia prendere: il check gira lo stesso, senza mettersi in fila")
        return None
    fila.seek(0)
    fila.truncate()
    fila.write(f"check {os.getpid()} {now_iso()}\n")
    fila.flush()
    return _LockDelCheck(fila, chi)


# ─────────────────────────────────────────── lucchetto dell'archivio

# Chi lavora sui DB dell'archivio nel volume passa da qui: un lavoro della coda
# d'indicizzazione (ingest-coda), l'aggiornamento notturno dell'indice semantico (legge
# <db>.db per ore e scrive accanto <db>.vec.db), archive-ingest, archive-migra (anche
# --telegram) e archive-retag. Due motivi, entrambi misurabili:
#   - lo stesso DB: il costruttore legge un DB mentre l'ingest ci scrive, e l'indice che
#     ne esce non corrisponde né al prima né al dopo;
#   - la memoria: `ingest` (2g) e `indice-notturno` (1300m) insieme sommano i tetti, e
#     su una VPS piccola quella somma è più della RAM che c'è.
# Si prende attorno al SINGOLO lavoro (un file della coda, un DB dell'indice), mai attorno
# al giro intero: fra un lavoro e l'altro entra chi aspetta. Perché entri davvero serve il
# TURNO: flock non fa la fila, e chi ha appena lasciato il lucchetto lo riprende prima che
# chi aspetta si svegli. Chi aspetta tiene `archivio.turno` mentre attende `archivio.lock`;
# chi lo rivuole deve ripassare dal turno, cioè mettersi dietro.
# ⚠️ Non si annida: due flock dello stesso processo su due open() dello stesso file si
# escludono, e un lucchetto preso dentro un altro aspetterebbe sé stesso per sempre.
ARCHIVIO_LOCK = "archivio.lock"
ARCHIVIO_TURNO = "archivio.turno"


class ArchivioOccupato(Exception):
    """L'attesa del lucchetto dell'archivio ha superato il tetto chiesto."""


def _flock_entro(fh, scadenza: float | None, passo: float) -> bool:
    """flock esclusivo: bloccante senza scadenza, altrimenti a tentativi fino a lei."""
    if scadenza is None:
        fcntl.flock(fh, fcntl.LOCK_EX)
        return True
    while True:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            resta = scadenza - time.monotonic()
            if resta <= 0:
                return False
            time.sleep(min(passo, resta))


@contextlib.contextmanager
def lucchetto_archivio(repo: Path, chi: str, *, attesa_max: float | None = None,
                       passo: float = 5.0, in_attesa=None):
    """Il lucchetto comune dei lavori sull'archivio (`var/archivio.lock`).

    Se è libero lo prende e basta. Se no lo DICE («aspetto: … sta lavorando
    sull'archivio») e aspetta: senza `attesa_max` quanto serve, con `attesa_max` (secondi)
    al più tanto, poi solleva ArchivioOccupato. `in_attesa(occupante)` si chiama una volta,
    prima di mettersi ad aspettare. Nel file resta scritto chi lo tiene, per chi arriva."""
    var = repo / "var"
    var.mkdir(mode=0o700, exist_ok=True)
    turno = open(var / ARCHIVIO_TURNO, "a")
    # "a+" e non "w": aprire con "w" troncherebbe il nome di chi lo tiene adesso
    fh = open(var / ARCHIVIO_LOCK, "a+", encoding="utf-8")
    preso = False
    try:
        try:
            fcntl.flock(turno, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            preso = True
        except BlockingIOError:
            pass
        if not preso:
            fh.seek(0)
            occupante = fh.read().strip() or "un altro lavoro"
            log(f"aspetto: {occupante} sta lavorando sull'archivio ({chi} parte dopo)")
            if in_attesa is not None:
                in_attesa(occupante)
            scadenza = None if attesa_max is None else time.monotonic() + attesa_max
            # il turno si può già avere (il primo tentativo l'ha preso): riprenderlo sullo
            # stesso file aperto non blocca
            if not (_flock_entro(turno, scadenza, passo) and _flock_entro(fh, scadenza, passo)):
                raise ArchivioOccupato(occupante)
            preso = True
        fcntl.flock(turno, fcntl.LOCK_UN)
        fh.seek(0)
        fh.truncate()
        fh.write(f"{chi} (pid {os.getpid()}, dal {now_iso()})\n")
        fh.flush()
        yield
    finally:
        if preso:
            fh.truncate(0)
        fh.close()
        turno.close()


# ─────────────────────────────────────────── intent (pulsante admin)

INTENT_AGGIORNAMENTO = "update_pending_update.json"     # lo stesso nome della path unit e del gateway
INTENT_MAX_BYTE = 64 * 1024


def _togli_intent(repo: Path) -> None:
    """Un intent che resta fa ripartire la path unit all'infinito: se non si toglie, si dice."""
    try:
        scambio_togli(repo, INTENT_AGGIORNAMENTO)
    except OSError as exc:
        raise RuntimeError(f"intent: non riesco a toglierlo da onboarding/ ({exc})") from exc


def _intent_letto_e_tolto(repo: Path, path: Path) -> dict:
    """L'intent, che da qui in poi sulla cartella non c'è più: consume-before-act, mai due esecuzioni, e mai uno che
    resta (qualunque cosa contenga) e fa ripartire la unit."""
    try:
        # percorsi RISOLTI: la unit scrive quello dell'installazione, `repo` ha già seguito i collegamenti (una /home
        # spostata), e un confronto alla lettera rifiuterebbe ogni clic
        if path.name != INTENT_AGGIORNAMENTO or path.parent.resolve() != (repo / "onboarding").resolve():
            raise RuntimeError(f"intent: si legge solo onboarding/{INTENT_AGGIORNAMENTO}")
        return scambio_leggi_json(repo, INTENT_AGGIORNAMENTO, massimo=INTENT_MAX_BYTE)
    except ScambioIlleggibile as exc:
        raise RuntimeError(f"intent illeggibile: {exc}") from exc
    finally:
        _togli_intent(repo)


def _intent_fresco(intent: dict) -> None:
    """RuntimeError se l'ora della richiesta manca, non è un'ora o è fuori dalla finestra."""
    try:
        age = time.time() - float(intent.get("requested_at", 0))
    except (TypeError, ValueError, OverflowError):
        age = math.nan
    if not math.isfinite(age):              # JSON ammette NaN, e nessun confronto con NaN è vero
        raise RuntimeError("intent: requested_at mancante o invalido")
    if age > INTENT_TTL_S or age < -60:
        raise RuntimeError(f"intent scaduto ({age:.0f}s > {INTENT_TTL_S}s)")


def consume_intent(repo: Path, path: Path, st: dict) -> str:
    """Valida e CONSUMA (cancella) l'intent del pulsante. Ritorna il target."""
    intent = _intent_letto_e_tolto(repo, path)
    target = str(intent.get("target_version", ""))
    nonce = str(intent.get("nonce", ""))[:128]
    if not valid_semver(target):
        # il valore non si ricopia: finirebbe nel journal, su Telegram e nella pagina
        raise RuntimeError(f"intent: target_version non è una versione ({len(target)} caratteri)")
    _intent_fresco(intent)
    nonces = st.setdefault("intent_nonces", [])
    # Un intent SENZA nonce non è un intent con un campo in meno: è un intent che
    # nessuno dei nostri due scrittori produce. `if nonce and nonce in nonces` lo
    # lasciava passare due volte — non veniva riconosciuto come replay E `if nonce:`
    # non lo registrava, quindi restava replayabile all'infinito senza lasciare una
    # riga in `intent_nonces`. Il nonce è dichiarato portatore dell'autorizzazione
    # (vedi il commento sui permessi 0640 in admin.py), e chi lo omette è esattamente
    # chi scrive sul bind-mount senza passare dal gateway — il modello di minaccia
    # che il version-floor di cmd_update nomina per esteso.
    # Compatibilità verificata prima di chiudere: admin.py e miniapp.py mettono il
    # nonce entrambi già in v0.40.14 (la versione in esercizio) ⇒ nessun intent
    # legittimo, nemmeno scritto da un gateway non ancora aggiornato, ne è privo.
    if not nonce:
        raise RuntimeError("intent: nonce mancante — rifiutato (fail-closed)")
    if nonce in nonces:
        raise RuntimeError("intent: nonce già consumato (replay?)")
    nonces.append(nonce)
    del nonces[:-50]
    # il pulsante può chiedere solo la latest nota (niente downgrade via web).
    # Gli stati sono TRE, non due: «la nota dice X» · «la nota dice il vuoto» · «non
    # ho potuto leggerla». Prima gli ultimi due collassavano in known_latest="" e il
    # confronto qui sotto, scritto `if known_latest and …`, semplicemente NON scattava:
    # il dato mancante SPEGNEVA la guardia invece di fermare l'update, e senza
    # lasciare traccia. Chi scrive questo file è il gateway, cioè l'attore che il
    # commento al version-floor considera compromissibile: potergli far saltare il
    # controllo cancellando un file è più facile che forgiarne il contenuto.
    # Rifiutare è sicuro: l'operatore sull'host ha sempre `vps1777 update --version
    # <v>` senza intent, e il chiamante (cmd_update, --from-intent) tratta già ogni
    # RuntimeError come «intent rifiutato» con progress_write(..., "failed").
    try:
        known_latest = str(scambio_leggi_json(repo, "update_status.json").get("latest", "") or "")
    except OSError as exc:
        # OSError era scoperto anche prima: `is_file()` non protegge da permessi
        # negati o da un file sparito fra il test e la lettura, e un OSError qui
        # non è un RuntimeError — sarebbe risalito oltre il gestore del chiamante.
        raise RuntimeError(
            f"intent: latest nota non leggibile (update_status.json: {exc}) — "
            f"rifiutato") from exc
    if not known_latest:
        raise RuntimeError(
            "intent: latest nota vuota — rifiutato (rifai il check dal pannello admin)")
    if norm_ver(target) != norm_ver(known_latest):
        raise RuntimeError(
            f"intent: target {target} ≠ latest nota "
            f"{known_latest if valid_semver(known_latest) else '(non è una versione)'} — rifiutato")
    return target


# ═══════════════════════════════════════════ sottocomandi

def nome_pubblico_funnel() -> str:
    """Il nome con cui il servizio è pubblicato su Internet, o "" se questo profilo
    d'ingresso non usa Tailscale Funnel (caddy/cloudflared) o tailscale non c'è.
    Non lo si scrive in nessun file: si usa e si butta."""
    try:
        res = run(["tailscale", "status", "--json"], check=False, capture=True, timeout=20)
        if res.returncode != 0:
            return ""
        nome = str(json.loads(res.stdout or "{}").get("Self", {}).get("DNSName", "")).rstrip(".")
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError, AttributeError):
        return ""
    if not nome:
        return ""
    try:
        fs = run(["tailscale", "funnel", "status"], check=False, capture=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return ""
    # «Funnel on» è la riga che tailscale stampa quando la pubblicazione è attiva:
    # senza, il nome esiste ma il servizio non è su Internet e sondarlo direbbe
    # «giù» su una macchina sana — un falso rosso su un profilo che non usa Funnel.
    return nome if "Funnel on" in (fs.stdout or "") else ""


def _senza_bersaglio(repo: Path) -> tuple[bool, str]:
    """Che cosa dice `funnel_ok` quando non c'è un indirizzo da sondare: «dovrei guardare e non
    so dove» (un proxy in contenitore o l'ingresso Tailscale, senza indirizzo) oppure «non c'è
    niente da guardare». Il perché dei due casi è nel commento dentro `funnel_ok`."""
    proxy = ""
    try:
        servizi = {str(s.get("Service") or "") for s in compose_ps(repo, all_states=True)}
        proxy = next((p for p in PROXY_IN_CONTAINER if p in servizi), "")
    except Exception:                        # noqa: BLE001 — la sonda non deve morire qui
        proxy = ""
    if proxy:
        warn(f"sorveglianza esterna CIECA su «{proxy}»: pubblica su Internet ma "
             f"PUBLIC_BASE non è nel .env, quindi non so a quale indirizzo guardare. "
             f"Mettilo in .env perché questo profilo abbia una sonda dall'esterno.")
        return True, f"{NON_SORVEGLIATO}: «{proxy}» pubblica ma manca PUBLIC_BASE"
    if ingress_profile(repo) == "ingress.tailscale":
        # Tailscale sta sull'host, non fra i contenitori: il ramo qui sopra non lo vede. Ma
        # è un ingresso che PUBBLICA. Senza un nome pubblico né PUBLIC_BASE non è «niente da
        # sondare»: è «non ancora configurato» (il primo check di `deploy.sh` gira prima che
        # Tailscale sia installato, 12/12/2026) oppure «si è scollegato». Fino a oggi usciva
        # «non applicabile: questo ingresso non pubblica su Internet», falso, e il pannello
        # lo mostrava col pallino verde fino al controllo del giorno dopo.
        warn("sorveglianza esterna CIECA sull'ingresso Tailscale: non c'è un nome pubblico "
             "(Tailscale non è ancora collegato, o si è scollegato) e PUBLIC_BASE non è nel "
             ".env, quindi non so a quale indirizzo guardare.")
        return True, (f"{NON_SORVEGLIATO}: l'ingresso Tailscale pubblica ma non ha ancora "
                      "un indirizzo (Tailscale non collegato, e manca PUBLIC_BASE)")
    return True, "non applicabile: questo ingresso non pubblica su Internet"


def funnel_ok(repo: Path, tentativi: int = 2) -> tuple[bool, str]:
    """H51 (c) — la sonda che ESCE dal server e rientra da Internet.

    `porta_esterna_ok` guarda la porta sull'host: vede il buco di docker del 27/07,
    NON vedrebbe un tunnel caduto, un DNS che non risolve o un instradamento pubblico
    rotto. Con la porta viva e il Funnel giù, per chi apre l'indirizzo il servizio è
    giù — e nessun presidio lo direbbe.

    MISURATO PRIMA DI SCRIVERLA, perché sembrava impossibile: dalla VPS il nome
    pubblico NON risolve all'indirizzo del tailnet, risolve a indirizzi PUBBLICI
    dell'ingresso Tailscale (27/07: risposta 200 in 360 ms da un indirizzo
    pubblico dell'ingresso — REDATTO, vedi sotto — mentre la stessa richiesta
    all'indirizzo di tailnet dà 000).
    L'indirizzo misurato NON è scritto qui, e la nota vale più del dato: era
    decorazione. L'argomento è «risolve a un ingresso PUBBLICO, non al tailnet»
    — una categoria, non un indirizzo. Ci è finito dentro il 27/07 col commit che
    implementava questa stessa sonda, ed è rimasto in `main` e in tre release di
    un repo PUBBLICO fino a sera (H60). La richiesta esce
    davvero e rientra: la sonda è una sonda, non un giro su sé stessa.

    Due tentativi: un singolo errore di rete verso Internet è un evento comune, e
    qui un falso allarme costa una notifica a una persona — la seconda volta che
    arriva a vuoto, quella persona smette di leggerla.
    """
    # 🔴 IL BUCO CHE QUESTO BLOCCO CHIUDE (02/08): il bersaglio veniva SOLO da
    # `nome_pubblico_funnel()`, che per `caddy` e `cloudflared` ritorna "" — e da lì
    # si usciva con «non applicabile: vero». Insieme a `porta_esterna_ok`, che per
    # quei profili esce al primo `if` (r.532, «a ricevere il traffico è il proxy»),
    # **la sorveglianza giornaliera aveva ZERO sonde su 2 profili d'ingresso su 3**:
    # un caddy morto (OOM, cert non rinnovato) non scriveva `irraggiungibile_da` e
    # non mandava NESSUNA notifica. È lo stato del mondo dell'incidente del 27/07
    # dentro il presidio scritto per non ripeterlo.
    # ⭐ La sonda era giusta, le mancava il BERSAGLIO: per quei profili l'indirizzo
    # pubblico esiste ed è già nel `.env` — `PUBLIC_BASE`, scritto da `deploy.sh:373`.
    # 📌 Il nome `funnel_ok` resta, ed è ormai più stretto di ciò che fa: è citato
    # come evidenza in `security/findings.yml:1233` (`"def funnel_ok"`), e rinominarlo
    # renderebbe rosso il gate dei findings per un fatto di stile. Il commento qui
    # vale più del nome: **questa funzione chiede «il servizio risponde da Internet?»,
    # comunque sia pubblicato.**
    nome = nome_pubblico_funnel()
    if nome:
        base, via = f"https://{nome}", "il Funnel"
    else:
        pb = (env_read(repo).get("PUBLIC_BASE") or "").strip().rstrip("/")
        base, via = (pb, "l'indirizzo pubblico") if pb[:8].lower().startswith("http") else ("", "")
    if not base:
        # 🔴 LA CURA DEL 02/08 (3600b07) COPRIVA UN PROFILO SU DUE, e l'avevo
        # dichiarata chiusa. `caddy` ha `PUBLIC_BASE=https://$CADDY_DOMAIN`
        # (deploy.sh:440) e viene sondato; **`cloudflared` ha `PUBLIC_BASE=""`**
        # (setup.sh:117) e ricadeva qui — cioè restava senza NESSUNA sonda, che è
        # esattamente il difetto che quel commit diceva di aver curato.
        # ⭐ E il test che avevo scritto col fix diceva «meglio "non applicabile"
        # di un falso rosso»: **la giustificazione del buco l'avevo scritta io,
        # dentro il test della cura.** È la forma che stavo cacciando.
        # 🛡️ Qui non si inventa un bersaglio (senza URL non si può sondare) e non
        # si alza un allarme (sarebbe un rosso quotidiano su una macchina che
        # magari funziona, e un gate che grida al lupo viene spento). Si separano
        # i due «vero» che prima collassavano: **«non c'è niente da sondare»** e
        # **«dovrei sondare e non so dove»** — il secondo è un buco, e si vede.
        return _senza_bersaglio(repo)
    ultimo = ""
    for n in range(tentativi):
        try:
            req = urllib.request.Request(f"{base}/health", method="GET")
            with urllib.request.urlopen(req, timeout=20) as r:   # noqa: S310
                if r.status == 200:
                    return True, f"raggiungibile da Internet attraverso {via}"
                ultimo = f"{via} risponde {r.status}"
        except urllib.error.HTTPError as exc:
            ultimo = f"{via} risponde {exc.code}"
        except (urllib.error.URLError, OSError, ValueError) as exc:
            ultimo = f"{via} non risponde ({exc})"
        if n + 1 < tentativi:
            time.sleep(3)
    return False, ultimo or f"{via} non risponde"


# Come comincia il dettaglio quando la sonda dovrebbe guardare e non sa dove. Non è un guasto
# (`ok` resta vero: niente allarme, niente rollback) e non è un «tutto bene»: nel file per il
# pannello diventa `sorvegliato: false`, e il pannello lo mostra come avviso, non col verde.
NON_SORVEGLIATO = "NON SORVEGLIATO"


def _nota_la_sorveglianza(repo: Path, st: dict, raggiungibile: bool, perche: str,
                          notifica: bool) -> None:
    """«Non sorvegliato» copre due casi che non sono uguali. Un ingresso MAI configurato (il primo
    controllo dopo l'installazione) è un avviso nel pannello e basta. Un ingresso che IERI aveva
    un indirizzo sorvegliato e oggi non ce l'ha più è una caduta: Tailscale si è scollegato, o
    l'indirizzo è sparito dal `.env`. E il proprietario non lo vedrebbe dal pannello, che sta
    dietro quell'ingresso (rilievo di chi ha riletto il codice, 13/12/2026).

    Quindi si notifica la TRANSIZIONE, una volta: da «sorvegliato» a «non so più dove
    guardare», e il ritorno. Niente rollback e niente `ok` falso: non si sa se il servizio sia
    giù, si sa che nessuno lo sta più guardando da fuori. Lo stato sta in `st`, come la caduta."""
    cieca = raggiungibile and perche.startswith(NON_SORVEGLIATO)
    guardata = raggiungibile and not cieca and not perche.startswith("non applicabile")
    if guardata:
        st["sorvegliato_visto"] = True
        da = st.pop("non_sorvegliato_da", None)
        if da:
            ok(f"la sorveglianza esterna è tornata (mancava da {da})")
            if notifica:
                telegram_notify(repo, f"🟢 vps1777: la sorveglianza esterna è tornata.\n"
                                      f"Mancava dalle {da}.")
    elif cieca and st.get("sorvegliato_visto") and not st.get("non_sorvegliato_da"):
        st["non_sorvegliato_da"] = now_iso()
        if notifica:
            telegram_notify(repo, "🟠 vps1777: l'indirizzo pubblico che sorvegliavo non c'è più.\n"
                                  f"{perche}\nSe non l'hai tolto tu, l'ingresso si è scollegato: "
                                  "da fuori il servizio può non essere raggiungibile.")


PORTA_DA_CHIUDERE = ("la 8080 risponde anche fuori dalla macchina, in HTTP e senza cifratura, e non serve più: l'indirizzo HTTPS "
                     "funziona. Chiudila sul server con: vps1777 porta --chiudi")
PORTA_DI_RISERVA = ("la 8080 risponde anche fuori dalla macchina, in HTTP: è la via di riserva finché l'indirizzo HTTPS non "
                    "funziona. Non entrare nel pannello da lì, se puoi evitarlo")


def _https_dichiarato(repo: Path) -> bool:
    return (env_read(repo).get("PUBLIC_BASE") or "").strip().lower().startswith("https://")


def _sorveglia_la_porta(repo: Path, st: dict, raggiungibile: bool, notifica: bool) -> None:
    """La porta di ripiego che nessuno richiude (26/12/2026). Se all'installazione l'indirizzo HTTPS non
    risponde, la 8080 si apre su tutte le interfacce; poi l'HTTPS parte, e la porta restava aperta per
    mesi senza che niente lo dicesse. Qui si guarda a ogni `check`, resta scritto per la pagina Salute,
    e si avvisa UNA volta, quando non serve più."""
    dove = porta_in_chiaro(repo)
    if dove is None:
        return                          # non misurato: resta ciò che si sapeva
    if not dove:
        st.pop("porta_in_chiaro", None)
        st.pop("porta_avvisata", None)
        return
    inutile = raggiungibile and _https_dichiarato(repo)
    st["porta_in_chiaro"] = PORTA_DA_CHIUDERE if inutile else PORTA_DI_RISERVA
    if not inutile:
        return
    warn(PORTA_DA_CHIUDERE)
    # si segna solo un avviso MANDATO: un `check` a mano, senza notifica, non deve zittire quello del timer
    if notifica and not st.get("porta_avvisata") and telegram_notify(repo, f"🟠 vps1777: {PORTA_DA_CHIUDERE}"):
        st["porta_avvisata"] = now_iso()


def _sorveglia_raggiungibilita(repo: Path, st: dict, notifica: bool) -> None:
    """H51 (b) — la porta guardata da fuori anche QUANDO NON SI AGGIORNA.

    Il gate esterno introdotto in 0.40.6 chiude il buco che ha nascosto il guasto
    del 27/07, ma guarda solo *durante* un update. Un guasto che arrivi in altro
    modo — una rete ricreata a mano, un riavvio parziale, un container che non
    risale — resta invisibile finché non apre l'indirizzo una persona. Il 27/07 è
    andata esattamente così: 1h27m50s, e ad accorgersene è stato il proprietario.

    Sta dentro `check` e non in un timer nuovo perché `check` gira già tutti i
    giorni con la notifica attiva: aggiungere un'unità per una domanda che si può
    fare in un posto che c'è già è un pezzo in più da installare, ricordare e
    dimenticare.

    Notifica le TRANSIZIONI, non lo stato: la caduta quando avviene, il ritorno con
    la durata misurata fra i due istanti — che è precisamente il numero che il
    27/07 nessuno aveva, e che infatti la prima volta abbiamo dedotto sbagliando di
    dodici minuti. Chiamata PRIMA di interrogare GitHub, di proposito: il momento in
    cui la macchina sta peggio è anche quello in cui è più probabile che il fetch
    delle release fallisca, e da lì `cmd_check` esce subito.
    """
    raggiungibile, perche = porta_esterna_ok(repo)
    if raggiungibile:
        # H51 (c): la porta viva NON basta. Con la porta su e il tunnel giù, per chi
        # apre l'indirizzo il servizio è giù — e la sonda sull'host direbbe «tutto
        # bene». Qui si esce e si rientra da Internet; nell'health-gate dell'update
        # NO, di proposito: quel cancello giudica ciò che l'update può rompere, e un
        # singhiozzo del tunnel farebbe tornare indietro una versione sana. Qui
        # invece un falso allarme costa una notifica, non un rollback.
        raggiungibile, perche = funnel_ok(repo)
    # Il pannello /admin/setup legge questo file (20/09/2026): il gateway non ha
    # uscita su Internet (H50) e non può sondare da sé — «non verificato da qui»
    # era la riga onesta finché questo dato, che esiste da luglio, non arrivava lì.
    # Telemetria: non può far cadere il check (H55).
    _scrivi_telemetria(repo, "raggiungibilita.json", json.dumps({
        "ok": bool(raggiungibile), "dettaglio": perche, "checked_at": now_iso(),
        "sorvegliato": not str(perche).startswith(NON_SORVEGLIATO),
    }, indent=2) + "\n")
    _nota_la_sorveglianza(repo, st, bool(raggiungibile), str(perche), notifica)
    _sorveglia_la_porta(repo, st, bool(raggiungibile), notifica)
    caduta_da = str(st.get("irraggiungibile_da") or "")
    if not raggiungibile:
        warn(f"il servizio non risponde dall'host — {perche}")
        if not caduta_da:
            st["irraggiungibile_da"] = now_iso()
            if notifica:
                telegram_notify(repo, f"🔴 vps1777: il servizio non risponde.\n{perche}")
        return
    if not caduta_da:
        return
    # ritorno: la durata è misurata fra i due istanti, non stimata fra due orari comodi
    st.pop("irraggiungibile_da", None)
    try:
        giu = datetime.strptime(caduta_da, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        secondi = int((datetime.now(timezone.utc) - giu).total_seconds())
        quanto = f"{secondi // 3600}h{(secondi % 3600) // 60:02d}m{secondi % 60:02d}s"
    except ValueError:
        quanto = "durata non calcolabile"
    ok(f"il servizio risponde di nuovo (era giù da {caduta_da}, {quanto})")
    if notifica:
        telegram_notify(repo, f"🟢 vps1777: il servizio risponde di nuovo.\n"
                              f"Era giù dalle {caduta_da} — {quanto}.")


COPERTURA_BACKUP_ATTESA = 7


def copertura_backup(repo: Path) -> tuple[int | None, str | None, str | None]:
    """Giorni DISTINTI coperti dai backup cifrati, col primo e l'ultimo.

    Non conta i file: conta i giorni — che è l'unità in cui la promessa è
    scritta. È la stessa distinzione che ha prodotto H57, applicata qui prima
    che serva: sette file possono essere sette giorni o uno solo.

    🔑 `None` significa NON MISURATO, ed è diverso da `0`. Se la cartella non è
    leggibile da questo utente, `Path.glob` non solleva niente: restituisce
    vuoto. Zero file e zero-permessi collassavano nello stesso valore, e la
    sorveglianza qui sotto leggeva quel collasso come «i backup sono spariti» —
    cioè il messaggio più allarmante che sappia produrre, per un dato che non
    aveva. Rilievo di abdd732a (27/07), riprodotto prima di correggerlo.

    ⚠️ E il precedente su questa macchina non è teorico: è H55, un
    `PermissionError` per lo stesso identico pattern root-contro-utente, che
    stamattina ha ucciso un update vero. Il costo del falso lo scrive la
    docstring qui sotto: un allarme che grida «i tuoi backup non ci sono più»
    per un problema di permessi brucia la fiducia nel presidio PRIMA della volta
    in cui è vero.
    """
    d = repo / "backups"
    if not d.is_dir():
        # non esiste ancora: è davvero zero backup, e su un'installazione nuova
        # non fa scattare niente perché anche il massimo storico è zero.
        return 0, None, None
    try:
        nomi = [f.name for f in d.iterdir()]
    except OSError:
        return None, None, None
    giorni = set()
    for nome in nomi:
        m = re.match(r"vps1777-(\d{4}-\d{2}-\d{2})-.*\.tar\.age$", nome)
        if m:
            giorni.add(m.group(1))
    if not giorni:
        return 0, None, None
    ordinati = sorted(giorni)
    return len(ordinati), ordinati[0], ordinati[-1]


ARCHIVIO_OGNI_GIORNI_ATTESI = 7   # il passo di backup.sh (ARCHIVIO_OGNI_GIORNI)


def eta_backup_archivio(repo: Path) -> int | None:
    """Giorni dall'ultimo backup del livello ARCHIVIO (`backups/archivio/`), letti
    dal NOME del file (la data è nel nome; l'mtime la cambia un rsync).
    `None` = nessun archivio, o cartella non leggibile (non misurato)."""
    d = repo / "backups" / "archivio"
    if not d.is_dir():
        return None
    try:
        nomi = [f.name for f in d.iterdir()]
    except OSError:
        return None
    date = []
    for nome in nomi:
        m = re.match(r"vps1777-archivio-(\d{4}-\d{2}-\d{2})-.*\.tar\.age$", nome)
        if m:
            try:
                date.append(datetime.strptime(m.group(1), "%Y-%m-%d").replace(tzinfo=timezone.utc))
            except ValueError:
                continue
    if not date:
        return None
    return max(0, (datetime.now(timezone.utc) - max(date)).days)


def _sorveglia_backup_archivio(repo: Path, st: dict, notifica: bool) -> None:
    """Il livello ARCHIVIO ha un passo (7 giorni), e un passo mancato non fa
    rumore da solo: il cron scrive nel suo log dentro il container. Qui, dove
    il timer gira già, si guarda l'età dell'ultima copia e si avvisa quando
    supera il DOPPIO del passo — la stessa forma della copertura: avviso sempre
    nel log, notifica solo alla transizione."""
    eta = eta_backup_archivio(repo)
    soglia = ARCHIVIO_OGNI_GIORNI_ATTESI * 2
    if eta is None:
        # nessun archivio ancora: normale prima del primo giro (o su una
        # installazione precedente al 0.43.13). Non si arma niente.
        st.pop("archivio_vecchio_da", None)
        return
    if eta > soglia:
        warn(f"backup archivio: l'ultima copia ha {eta} giorni "
             f"(ne è dovuta una ogni {ARCHIVIO_OGNI_GIORNI_ATTESI})")
        if not str(st.get("archivio_vecchio_da") or ""):
            st["archivio_vecchio_da"] = now_iso()
            if notifica:
                telegram_notify(
                    repo,
                    f"🟡 vps1777: il backup dell'ARCHIVIO è fermo da {eta} giorni "
                    f"(ne è dovuto uno ogni {ARCHIVIO_OGNI_GIORNI_ATTESI}).\n"
                    f"Il core notturno non c'entra: è il livello grande, quello dei "
                    f"DB. Guarda backups/backup.log.")
        return
    if str(st.get("archivio_vecchio_da") or ""):
        st.pop("archivio_vecchio_da", None)
        ok(f"backup archivio: tornato al passo (ultima copia {eta} giorni fa)")
        if notifica:
            telegram_notify(repo, f"🟢 vps1777: il backup dell'archivio è tornato al passo "
                                  f"(ultima copia {eta} giorni fa).")


FUORI_MAX_GIORNI = 3        # oltre, l'ultima copia fuori macchina è vecchia e si avvisa
FUORI_MARCA = ".ultima-copia-fuori"   # la scrive chi porta fuori i backup (tools/backup-pull.sh)


def eta_copia_fuori(repo: Path) -> int | None:
    """Giorni dall'ultima copia dei backup FUORI da questa macchina, letti dalla marca che
    `tools/backup-pull.sh` lascia in `backups/` a copia riuscita. `None` = nessuna marca
    (mai portati fuori, o portati fuori con un altro mezzo) o marca illeggibile."""
    try:
        testo = _leggi_da_backups(repo, FUORI_MARCA)[0]
        quando = datetime.strptime(testo, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (OSError, ValueError):
        return None
    return max(0, (datetime.now(timezone.utc) - quando).days)


def _sorveglia_copia_fuori(repo: Path, st: dict, notifica: bool) -> None:
    """I backup che restano SOLO su questa macchina non proteggono dalla sua perdita, e
    portarli fuori è un gesto di chi la possiede: se nessuno se ne ricorda non fa rumore.
    (Misurato sulla macchina di riferimento il 22/11/2026: l'ultima copia fuori era di
    tre mesi prima.) Qui si guarda la marca lasciata dall'ultimo pull: avviso nel log
    sempre, notifica solo alla transizione — una volta quando invecchia, una quando torna.
    Senza marca e senza backup non c'è niente da dire; senza marca ma coi backup si dice
    una volta che nessuna copia risulta mai uscita."""
    quanti, _primo, _ultimo = copertura_backup(repo)
    eta = eta_copia_fuori(repo)
    if eta is None:
        if not quanti:
            return
        warn("copia fuori macchina: nessuna registrata — i backup stanno solo qui "
             "(tools/backup-pull.sh, dal tuo PC, li porta su un disco tuo)")
        if not str(st.get("fuori_mai_da") or ""):
            st["fuori_mai_da"] = now_iso()
            if notifica:
                telegram_notify(
                    repo,
                    "🟡 vps1777: i backup stanno solo sulla macchina: nessuna copia risulta "
                    "mai portata fuori. Se la macchina si perde, si perdono anche loro.\n"
                    "Dal tuo PC: bash tools/backup-pull.sh <host> <cartella> (vedi BACKUP-RESTORE).")
        return
    st.pop("fuori_mai_da", None)
    if eta > FUORI_MAX_GIORNI:
        warn(f"copia fuori macchina: l'ultima ha {eta} giorni (soglia {FUORI_MAX_GIORNI})")
        if not str(st.get("fuori_vecchia_da") or ""):
            st["fuori_vecchia_da"] = now_iso()
            if notifica:
                telegram_notify(
                    repo,
                    f"🟡 vps1777: l'ultima copia dei backup FUORI dalla macchina ha {eta} giorni.\n"
                    "Dal tuo PC: bash tools/backup-pull.sh <host> <cartella>.")
        return
    if str(st.get("fuori_vecchia_da") or ""):
        st.pop("fuori_vecchia_da", None)
        ok(f"copia fuori macchina: tornata fresca ({eta} giorni)")
        if notifica:
            telegram_notify(repo, f"🟢 vps1777: i backup sono di nuovo anche fuori dalla macchina "
                                  f"(ultima copia {eta} giorni fa).")


def _copertura_non_misurata(repo: Path, st: dict, notifica: bool) -> None:
    """La cartella dei backup non si legge: lo si dice, e si notifica solo la prima volta."""
    # NON MISURATO ≠ zero. Qui non si tocca il massimo storico e non si
    # arma nessun allarme sulla copertura: una domanda senza risposta non
    # è una risposta cattiva.
    warn("copertura backup: NON MISURATA — la cartella dei backup non è "
         "leggibile da questo utente. Non vuol dire che i backup non ci "
         "siano: vuol dire che questo controllo, adesso, è cieco.")
    if not str(st.get("copertura_cieca_da") or ""):
        st["copertura_cieca_da"] = now_iso()
        if notifica:
            telegram_notify(
                repo,
                "🟡 vps1777: non riesco a leggere la cartella dei backup, "
                "quindi non so dire quanti giorni copre.\n"
                "NON vuol dire che i backup manchino — vuol dire che questo "
                "controllo è cieco finché non si sistemano i permessi.")


def _copertura_scesa_o_tornata(repo: Path, st: dict, notifica: bool, quanti: int, massimo: int,
                               dove: str) -> None:
    """La transizione: la finestra si è accorciata (una notifica sola) o è tornata."""
    scesa_da = str(st.get("copertura_scesa_da") or "")
    # La discesa si misura fino alla promessa, non oltre (10/10/2026): sopra i 7 giorni
    # i settimanali fanno oscillare i giorni distinti fra 9 e 11 col giorno della
    # settimana, e il confronto col massimo storico (11) teneva acceso l'allarme da
    # diciotto giorni con 9 giorni coperti. Da 11 a 3 resta un guasto.
    if quanti < min(massimo, COPERTURA_BACKUP_ATTESA):
        if not scesa_da:
            st["copertura_scesa_da"] = now_iso()
            if notifica:
                telegram_notify(
                    repo,
                    f"🔴 vps1777: la finestra di ripristino si è accorciata.\n"
                    f"Copertura: {quanti} giorni distinti{dove}, "
                    f"erano {massimo}.\n"
                    f"Un giorno con più aggiornamenti è il sospettato tipico: "
                    f"ognuno fa la sua copia.")
        return
    if not scesa_da:
        return
    st.pop("copertura_scesa_da", None)
    ok(f"copertura backup tornata a {quanti} giorni distinti{dove}")
    if notifica:
        telegram_notify(repo, f"🟢 vps1777: la finestra di ripristino è tornata "
                              f"a {quanti} giorni distinti{dove}.")


def _sorveglia_copertura_backup(repo: Path, st: dict, notifica: bool) -> None:
    """H59 — la finestra di ripristino si accorcia in silenzio, e nessuno lo dice.

    `backup.sh` scrive la copertura nel suo log, dentro il container, in un file
    che nessuno apre. Il 27/07 la finestra è passata da sette giorni a due e
    l'ha scoperto una sessione che stava misurando altro: non esisteva una sola
    sonda che guardasse quel numero.

    ⭐ AVVISA UNA REGRESSIONE, NON UNA FINESTRA NON ANCORA PIENA — ed è la
    differenza che decide se questo presidio verrà letto o disattivato. Dopo
    un'installazione nuova la copertura è 1, poi 2, poi 3: è normale e non è un
    guasto. Quello che NON è mai normale è che scenda sotto il massimo già
    raggiunto, perché a regime i backup si sostituiscono, non si perdono. Quindi
    la memoria è il massimo storico, e l'allarme è la discesa da lì.

    Sotto la soglia si AVVISA SEMPRE nel log (il dato si vede), ma si NOTIFICA
    solo la transizione — come per la raggiungibilità: notificare uno stato
    invece di un cambiamento produce un messaggio al giorno, e un messaggio al
    giorno che dice sempre la stessa cosa smette di essere letto entro una
    settimana.

    La discesa si misura fino alla promessa (COPERTURA_BACKUP_ATTESA), non oltre: sopra,
    i settimanali fanno oscillare i giorni distinti col giorno della settimana.

    ⚠️ RESIDUO DICHIARATO: `copertura_max` non scende mai. Se un giorno la
    ritenzione venisse volutamente accorciata, questo presidio resterebbe in
    allarme finché qualcuno non tocca lo stato. È il prezzo di non avere una
    soglia configurabile, e va scritto invece che scoperto.
    """
    quanti, primo, ultimo = copertura_backup(repo)
    if quanti is None:
        _copertura_non_misurata(repo, st, notifica)
        return
    st.pop("copertura_cieca_da", None)
    dove = f" ({primo} → {ultimo})" if primo else ""
    massimo = int(st.get("copertura_max") or 0)
    if quanti > massimo:
        st["copertura_max"] = quanti
        massimo = quanti
    if quanti < COPERTURA_BACKUP_ATTESA:
        warn(f"copertura backup: {quanti} giorni distinti{dove} "
             f"sui {COPERTURA_BACKUP_ATTESA} promessi")
    _copertura_scesa_o_tornata(repo, st, notifica, quanti, massimo, dove)


BACKUP_NOTTURNO_SOGLIA_GIORNI = 2   # il core è ogni notte: oltre due notti senza copia è un guasto


def eta_backup_notturno(repo: Path) -> int | None:
    """Giorni dall'ultimo backup del core (`backups/vps1777-*.tar.age`), dal nome.
    `None` = nessun backup, o cartella non leggibile (non misurato)."""
    _quanti, _primo, ultimo = copertura_backup(repo)
    if not ultimo:
        return None
    giorno = datetime.strptime(ultimo, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return max(0, (datetime.now(timezone.utc) - giorno).days)


def _sorveglia_backup_notturno(repo: Path, st: dict, notifica: bool) -> None:
    """W5 — il backup notturno che si ferma non accorcia la copertura.

    H59 avvisa quando la copertura SCENDE, ma a potare è backup.sh stesso: se il
    backup non gira più, non pota più, e i sette giorni restano lì. Un backup morto
    aveva l'aspetto di uno sano. Qui si guarda l'età dell'ultima copia, con la stessa
    forma del livello archivio: avviso sempre nel log, notifica alla transizione.
    Anche il backup di un update conta: è una copia vera, e copre quella notte."""
    eta = eta_backup_notturno(repo)
    if eta is None:
        st.pop("notturno_fermo_da", None)
        return
    if eta > BACKUP_NOTTURNO_SOGLIA_GIORNI:
        warn(f"backup notturno: l'ultima copia ha {eta} giorni (ne è dovuta una ogni notte)")
        if not str(st.get("notturno_fermo_da") or ""):
            st["notturno_fermo_da"] = now_iso()
            if notifica:
                telegram_notify(
                    repo,
                    f"🔴 vps1777: il backup notturno è fermo da {eta} giorni.\n"
                    f"La copertura non lo dice, perché senza backup nessuno pota le "
                    f"copie vecchie. Guarda il container backup (docker ps) e backups/backup.log.")
        return
    if str(st.get("notturno_fermo_da") or ""):
        st.pop("notturno_fermo_da", None)
        ok(f"backup notturno: tornato (ultima copia {eta} giorni fa)")
        if notifica:
            telegram_notify(repo, f"🟢 vps1777: il backup notturno è tornato "
                                  f"(ultima copia {eta} giorni fa).")


def _sorveglia_esito_backup(repo: Path, st: dict, notifica: bool) -> None:
    """Il backup notturno che FALLISCE, la notte stessa e non dopo due notti.

    Il cron del container scrive l'esito di backup.sh in `backups/ultimo-esito` (dal
    25/11/2026): «0» è riuscito, altro è fallito. Prima un giro fallito si vedeva solo
    quando l'ultima copia superava i due giorni (`_sorveglia_backup_notturno`), cioè due
    notti dopo (rilievo di Sagoma). La notifica parte una volta per giro fallito: il giro
    si riconosce dall'ora in cui il file è stato scritto. Senza file (un container di
    prima, o un backup mai partito) non si dice niente: ci pensa la sorveglianza dell'età."""
    try:
        esito, st_file = _leggi_da_backups(repo, "ultimo-esito")
        quando = datetime.fromtimestamp(st_file.st_mtime, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    except (OSError, UnicodeDecodeError):
        return
    if esito == "0":
        if st.pop("backup_fallito_il", None):
            ok(f"backup notturno: l'ultimo giro è riuscito ({quando})")
            if notifica:
                telegram_notify(repo, f"🟢 vps1777: il backup notturno è riuscito ({quando}).")
        return
    warn(f"backup notturno: il giro del {quando} è FALLITO (esito «{esito}»): guarda backups/backup.log")
    if st.get("backup_fallito_il") == quando:
        return
    st["backup_fallito_il"] = quando
    if notifica:
        telegram_notify(
            repo,
            f"🔴 vps1777: il backup notturno del {quando} è fallito (esito «{esito}»).\n"
            f"Le copie vecchie restano dove sono. Il perché è in backups/backup.log.")


BACKUP_ESITO_VECCHIO_ORE = 30       # il giro è ogni 24 ore: oltre, l'ultima notte non ha lasciato un esito


def _sorveglia_backup_non_partito(repo: Path, st: dict, notifica: bool) -> None:
    """Il giro che non è nemmeno PARTITO, il giorno dopo e non dopo due notti (28/12/2026).

    `crond` può restare in piedi e non riuscire a lanciare il lavoro: l'healthcheck guarda solo che `crond` ci sia, e
    `ultimo-esito` resta fermo allo «0» della notte prima, cioè «riuscito». Qui se ne guarda l'età. Senza il file (un
    backup mai partito dall'installazione) o con la feature spenta non si dice niente."""
    try:
        ore = (time.time() - _leggi_da_backups(repo, "ultimo-esito")[1].st_mtime) / 3600
    except (OSError, UnicodeDecodeError):
        return
    if "backup" not in enabled_features(repo) or ore <= BACKUP_ESITO_VECCHIO_ORE:
        if st.pop("notturno_saltato_dal", None):
            ok("backup notturno: è ripartito")
            if notifica and "backup" in enabled_features(repo):
                telegram_notify(repo, "🟢 vps1777: il backup notturno è ripartito.")
        return
    warn(f"backup notturno: l'ultimo giro è di {ore:.0f} ore fa (ne è dovuto uno ogni notte)")
    if not st.get("notturno_saltato_dal"):
        st["notturno_saltato_dal"] = now_iso()
        if notifica:
            telegram_notify(repo, f"🔴 vps1777: il backup di stanotte non è partito (l'ultimo giro è di {ore:.0f} ore fa).\n"
                                  "Se la macchina era spenta alle 03:00 UTC è per questo. Altrimenti guarda "
                                  "docker logs vps1777-backup.")


def _sorveglia_portainer(repo: Path, st: dict, notifica: bool) -> None:
    """Portainer, se la feature è dichiarata, risponde? L'immagine a monte non ha con che farsi un
    healthcheck (solo il binario): lo si interroga dall'host con `tools/portainer-vivo.sh`, che è
    il sostituto dichiarato in `applicabilita.yml` (SIC-06). Avviso nel log sempre, notifica alla
    transizione. Esito 2 dello script = non ho potuto guardare: si dice, e non arma niente."""
    if "portainer" not in enabled_features(repo):
        st.pop("portainer_giu_da", None)
        return
    try:
        r = subprocess.run(["bash", str(repo / "tools" / "portainer-vivo.sh")], capture_output=True,
                           text=True, check=False, timeout=30)
        esito, detto = r.returncode, (r.stdout or r.stderr).strip()[:200]
    except (OSError, subprocess.SubprocessError) as exc:
        esito, detto = 2, f"{type(exc).__name__}: {exc}"
    if esito == 0:
        if st.pop("portainer_giu_da", None):
            ok("portainer: tornato a rispondere")
            if notifica:
                telegram_notify(repo, "🟢 vps1777: Portainer è tornato a rispondere.")
        return
    if esito != 1:
        warn(f"portainer: stato NON MISURATO ({detto})")
        return
    warn(f"portainer: {detto}")
    if not str(st.get("portainer_giu_da") or ""):
        st["portainer_giu_da"] = now_iso()
        if notifica:
            telegram_notify(repo, "🔴 vps1777: Portainer è acceso nella configurazione ma non risponde.\n"
                                  "Guarda il container (docker ps, docker logs vps1777-portainer).")


DISCO_LIBERO_MIN_PCT = 10


def _sorveglia_disco(repo: Path, st: dict, notifica: bool) -> None:
    """W5 — lo spazio libero, ogni giorno. C'era la guardia sugli upload (admin.py),
    ma il disco si riempie anche di backup, log e immagini, e a disco pieno il primo a
    fallire è il backup. Misura il filesystem del repo, dove stanno i backup; sulla
    VPS di riferimento è lo stesso dei volumi Docker. Non leggibile ≠ pieno."""
    try:
        u = shutil.disk_usage(repo)
    except OSError as exc:
        warn(f"spazio su disco: NON MISURATO ({exc})")
        return
    pct = int(u.free * 100 / u.total) if u.total else 0
    libero_gb = u.free / 1024**3
    if pct < DISCO_LIBERO_MIN_PCT:
        warn(f"spazio su disco: libero {pct}% ({libero_gb:.1f} GB), sotto il {DISCO_LIBERO_MIN_PCT}%")
        if not str(st.get("disco_pieno_da") or ""):
            st["disco_pieno_da"] = now_iso()
            if notifica:
                telegram_notify(
                    repo,
                    f"🔴 vps1777: il disco è quasi pieno, libero {pct}% ({libero_gb:.1f} GB).\n"
                    f"A disco pieno il primo a fallire è il backup. I candidati soliti: "
                    f"backups/, var/snapshot/, le immagini Docker vecchie.")
        return
    if str(st.get("disco_pieno_da") or ""):
        st.pop("disco_pieno_da", None)
        ok(f"spazio su disco: tornato al {pct}% libero")
        if notifica:
            telegram_notify(repo, f"🟢 vps1777: spazio su disco tornato al {pct}% libero "
                                  f"({libero_gb:.1f} GB).")


# ─────────────────────────────────────────── P11: la pagina Salute (05/10/2026)
# Le sorveglianze qui sopra vivevano in `var/state.json` e arrivavano solo come
# messaggi Telegram quando cambiavano: lo stato non si vedeva da nessuna parte (dossier
# sull'evoluzione degli MCP, §5). Ora `check` scrive `onboarding/salute.json`, una riga
# per voce con stato e data della MISURA (non del file): `/admin/salute` la legge e
# marca le righe vecchie. Stati: ok · attenzione · guasto · non_misurato.
MEMORIA_ATTENZIONE_PCT = 90


def memoria_container(repo: Path) -> list[dict] | None:
    """Memoria di ogni container del progetto, dal cgroup v2: picco (`memory.peak`), memoria
    propria (`anon` di `memory.stat`) e OOM kill (`memory.events`). Il picco conta anche la
    cache dei file, che il kernel libera da sé: archive-mcp arriva al tetto leggendo i DB
    senza essere in pericolo (misurato il 10/10: picco 2048 MB su 2048, propria 70 MB, zero
    OOM). Il pericolo lo dicono la memoria propria vicina al tetto e gli OOM kill. None se
    docker o il cgroup non si leggono."""
    try:
        res = run(["docker", "ps", "--filter", "label=com.docker.compose.project=vps1777",
                   "--format", "{{.ID}} {{.Names}}"], check=False, capture=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    out: list[dict] = []
    for riga in (res.stdout or "").splitlines():
        try:
            cid, nome = riga.split(None, 1)
            pieno = run(["docker", "inspect", "-f", "{{.Id}}", cid], check=False,
                        capture=True, timeout=30).stdout.strip()
        except (OSError, subprocess.SubprocessError, ValueError):
            continue
        cg = Path(f"/sys/fs/cgroup/system.slice/docker-{pieno}.scope")
        try:
            picco = int((cg / "memory.peak").read_text().strip())
            tetto_txt = (cg / "memory.max").read_text().strip()
            eventi = dict(r.split() for r in (cg / "memory.events").read_text().splitlines())
            stat = dict(r.split() for r in (cg / "memory.stat").read_text().splitlines())
        except (OSError, ValueError):
            continue
        out.append({"nome": nome.strip(), "picco_mb": picco // (1024 * 1024),
                    "propria_mb": int(stat.get("anon", 0)) // (1024 * 1024),
                    "tetto_mb": None if tetto_txt == "max" else int(tetto_txt) // (1024 * 1024),
                    "oom_kill": int(eventi.get("oom_kill", 0))})
    return out or None


def _riga(voce: str, stato: str, dettaglio: str, misurato_il: str | None) -> dict:
    return {"voce": voce, "stato": stato, "dettaglio": dettaglio, "misurato_il": misurato_il}


def scrivi_salute(repo: Path, st: dict) -> None:
    ora = now_iso()
    righe: list[dict] = []
    try:
        rag = scambio_leggi_json(repo, "raggiungibilita.json")
        righe.append(_riga("raggiungibilità", "ok" if rag.get("ok") else "guasto",
                           str(rag.get("dettaglio") or ""), rag.get("checked_at")))
    except (OSError, ValueError):
        righe.append(_riga("raggiungibilità", "non_misurato", "nessuna misura scritta", None))
    if st.get("porta_in_chiaro"):
        righe.append(_riga("porta 8080", "attenzione", str(st["porta_in_chiaro"]), ora))
    eta = eta_backup_notturno(repo)
    righe.append(_riga("backup notturno", "non_misurato", "nessuna copia trovata", ora)
                 if eta is None else _riga(
                     "backup notturno", "guasto" if eta > BACKUP_NOTTURNO_SOGLIA_GIORNI else "ok",
                     f"ultima copia {eta} giorni fa (soglia {BACKUP_NOTTURNO_SOGLIA_GIORNI})", ora))
    eta = eta_backup_archivio(repo)
    soglia = ARCHIVIO_OGNI_GIORNI_ATTESI * 2
    righe.append(_riga("backup archivio", "non_misurato", "nessuna copia d'archivio ancora", ora)
                 if eta is None else _riga(
                     "backup archivio", "attenzione" if eta > soglia else "ok",
                     f"ultima copia {eta} giorni fa (soglia {soglia})", ora))
    if st.get("copertura_cieca_da") or st.get("copertura_scesa_da"):
        da = st.get("copertura_cieca_da") or st.get("copertura_scesa_da")
        righe.append(_riga("copertura dei backup", "attenzione",
                           f"scesa o non leggibile dal {da}", ora))
    else:
        righe.append(_riga("copertura dei backup", "ok",
                           f"massimo visto: {st.get('copertura_max', '?')} giorni", ora))
    try:
        u = shutil.disk_usage(str(repo))
        pct = int(u.free * 100 / u.total) if u.total else 0
        righe.append(_riga("disco", "guasto" if pct < DISCO_LIBERO_MIN_PCT else "ok",
                           f"libero {pct}% ({u.free / 1024 ** 3:.1f} GB)", ora))
    except OSError as exc:
        righe.append(_riga("disco", "non_misurato", str(exc), None))
    sess = _sessione_da_nb1777(repo)
    sonda = (sess or {}).get("sonda") or {}
    if not sonda:
        righe.append(_riga("sessione Google", "non_misurato",
                           "la sonda di nb1777 non ha un esito (o il servizio non risponde)", None))
    else:
        esito = sonda.get("esito")
        righe.append(_riga(
            "sessione Google", {"ok": "ok", "auth_scaduta": "guasto"}.get(esito, "attenzione"),
            f"sonda: {esito}; sessione nata il {str((sess or {}).get('nata_il') or '?')[:10]}",
            sonda.get("quando")))
    mem = memoria_container(repo)
    if not mem:
        righe.append(_riga("memoria dei container", "non_misurato",
                           "cgroup o docker non leggibili", None))
    for m in mem or []:
        tetto = m.get("tetto_mb")
        # Si giudica la memoria propria, non il picco: il picco comprende la cache dei file.
        vicino = bool(tetto) and m.get("propria_mb", 0) * 100 >= tetto * MEMORIA_ATTENZIONE_PCT
        stato = "attenzione" if (m.get("oom_kill") or vicino) else "ok"
        dettaglio = (f"propria {m.get('propria_mb', '?')} MB, picco con la cache dei file "
                     f"{m['picco_mb']} MB" + (f", tetto {tetto} MB" if tetto else ", senza tetto")
                     + (f"; OOM kill: {m['oom_kill']}" if m.get("oom_kill") else ""))
        righe.append(_riga(f"memoria {m['nome']}", stato, dettaglio, ora))
    _scrivi_telemetria(repo, "salute.json", json.dumps(
        {"checked_at": ora, "righe": righe}, indent=2, ensure_ascii=False) + "\n")


def cmd_check_in_fila(repo: Path, args) -> int:
    """`vps1777 check` come lo lancia la CLI: in fila con l'update. Lo aspetta se è in corso,
    e tiene il lucchetto mentre `cmd_check` legge e riscrive lo stato."""
    lock = _lock_del_check(repo)
    try:
        return cmd_check(repo, args)
    finally:
        if lock is not None:
            lock.close()


def cmd_check(repo: Path, args) -> int:
    st = state_load(repo)
    cur = current_version(repo)
    # La retention dello snapshot pre-update (n/n-1, decisione 29/08; 72h solo
    # per i nomi senza versione) deve valere in OGNI percorso:
    # l'altra chiamata vive nello step-15 dell'update riuscito, quindi un update
    # fallito e mai ritentato lasciava lo snapshot in chiaro a tempo
    # indeterminato. Qui gira col timer giornaliero, anche a stack rotto — e
    # PRIMA del fetch, perché non dipenda da GitHub raggiungibile.
    # keep=snapshot_latest(repo), non keep=None — round-5 (audio e1cff3b1): con
    # keep=None, il primo giro dopo il rilascio di questo stesso fix avrebbe
    # cancellato tutti gli snapshot esistenti, incluso quello a cui tornare se
    # la versione corrente si rivelasse rotta.
    # ⚠️ Ma «il più recente» NON è sempre il punto di ripristino della versione in
    # esercizio: dopo un update fallito è lo snapshot di quel tentativo (28/11/2026).
    # Quello della versione in esercizio lo protegge `anche`, e resta SEMPRE.
    snapshot_prune(repo, keep=snapshot_latest(repo),
                   anche=snapshot_verso(repo, current_version(repo)))
    # H51 (b): prima del fetch, perché il giorno che la macchina sta peggio è anche
    # quello in cui GitHub può risultare irraggiungibile — e da lì si esce subito.
    _sorveglia_raggiungibilita(repo, st, bool(getattr(args, "notify", False)))
    # H59: come la sorella qui sopra, e per la stessa ragione — sta dove il timer
    # gira già invece di chiedere un'unità nuova. Anche questa PRIMA del fetch:
    # la copertura dei backup si legge sul disco e non dipende da GitHub, quindi
    # non deve morire insieme a lui.
    _sorveglia_copertura_backup(repo, st, bool(getattr(args, "notify", False)))
    _sorveglia_backup_archivio(repo, st, bool(getattr(args, "notify", False)))
    _sorveglia_copia_fuori(repo, st, bool(getattr(args, "notify", False)))
    # W5: il notturno fermo (la copertura non lo vede) e lo spazio su disco.
    _sorveglia_backup_notturno(repo, st, bool(getattr(args, "notify", False)))
    _sorveglia_esito_backup(repo, st, bool(getattr(args, "notify", False)))
    _sorveglia_backup_non_partito(repo, st, bool(getattr(args, "notify", False)))
    _sorveglia_portainer(repo, st, bool(getattr(args, "notify", False)))
    _sorveglia_disco(repo, st, bool(getattr(args, "notify", False)))
    # P11: la pagina Salute. Dopo le sorveglianze (legge ciò che hanno scritto) e prima
    # del fetch, per la stessa ragione loro. Telemetria: non fa mai cadere il check.
    try:
        scrivi_salute(repo, st)
    except Exception as exc:                              # noqa: BLE001
        warn(f"salute.json non scritto: {exc}")
    try:
        rel = latest_release(repo)
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
        warn(f"check fallito: {exc}")
        status_write(repo, error=str(exc))
        st["last_check"] = now_iso()
        state_save(repo, st)
        return 0  # mai rumore quando GitHub è irraggiungibile
    if rel is None:
        log("nessuna release pubblicata")
        status_write(repo, current=cur, latest=None, error=None)
        st["last_check"] = now_iso()
        state_save(repo, st)
        return 0
    latest = norm_ver(rel["tag_name"])
    # /releases/latest può servire risposte STANTIE dalla cache di GitHub
    # (visto dal vivo: 2 minuti dopo la publish della v0.18.0 rispondeva
    # v0.16.1, più vecchia anche della v0.17.0 di 4 ore prima). Il campo
    # `latest` per i consumatori (pagina admin, Mini App) significa "la più
    # nuova NOTA": non deve mai regredire, o la UI propone un downgrade.
    prev = norm_ver(str(scambio_json(repo, "update_status.json").get("latest") or ""))
    if (prev and valid_semver(prev) and valid_semver(latest)
            and version_key(latest) < version_key(prev)):
        log(f"GitHub riporta v{latest} ma la latest nota è v{prev}: "
            "risposta stantia della cache — tengo la nota")
        status_write(repo, current=cur, error=None)  # solo current + checked_at
        st["last_check"] = now_iso()
        state_save(repo, st)
        return 0
    excerpt = (rel.get("body") or "")[:1600]  # il pannello taglia a fine paragrafo
    status_write(repo, current=cur, latest=latest,
                 changelog_excerpt=excerpt, error=None,
                 html_url=rel.get("html_url", ""))
    st["last_check"] = now_iso()
    # notifica solo un VERO upgrade (mai un downgrade da risposta stantia)
    if valid_semver(latest) and valid_semver(norm_ver(cur)):
        newer = version_key(latest) > version_key(cur)
    else:
        newer = norm_ver(cur) != latest  # dev/tag non-semver: comportamento storico
    if newer:
        log(f"aggiornamento disponibile: {cur} → {latest}")
        if args.notify and st.get("last_notified_version") != latest:
            telegram_notify(
                repo,
                f"📦 vps1777 v{latest} disponibile (sei alla {cur}).\n\n"
                f"{excerpt[:500]}\n\n"
                f"Aggiorna con `vps1777 update` o dal pannello admin.")
            st["last_notified_version"] = latest
    else:
        log(f"già alla versione più recente ({cur})")
    state_save(repo, st)
    return 0


def _rimetti_precedente(st: dict) -> None:
    """Dopo un auto-rollback riuscito: «precedente» torna quella di prima dell'update fallito.
    Se l'update è di una versione che non la teneva da parte, lascia tutto com'è."""
    prima = (st.get("update_in_progress") or {}).get("prima")
    if isinstance(prima, dict) and "previous" in prima:
        st["previous"] = prima.get("previous")
        st["previous_images"] = prima.get("previous_images")


def _rollback_routine(repo: Path, st: dict, target: str, previous: str,
                      bundle: Path, snap: Path | None, need_data_restore: bool,
                      reason: str) -> int:
    warn(f"AUTO-ROLLBACK: {reason}")
    progress_write(repo, target, 90, "rollback", "running", reason)
    # keep=snap, non None: lo snapshot di QUESTO update serve più sotto per il
    # restore dati e resta l'unica via di `rollback --with-data` manuale se il
    # health-gate fallisce. Gli altri: n/n-1 restano, il resto va (dec. 29/08).
    # `anche`: lo snapshot della versione a cui si sta tornando, che fra un attimo è di
    # nuovo quella in esercizio (28/11/2026: dopo un altro tentativo fallito verso una
    # versione diversa stava fuori da n/n-1, e questa potatura lo cancellava).
    snapshot_prune(repo, keep=snap, anche=snapshot_verso(repo, previous))
    # i digest della versione precedente: catturati allo step 10 di QUESTO update
    prev_img = st.get("previous_images")
    env = versione_env(norm_ver(previous), prev_img)
    run([*compose_cmd(repo), "down"], check=False, env=env)
    # 21/11/2026 — OGNI PASSO DEL ROLLBACK È PROTETTO. Prima un `restore.sh` uscito ≠ 0 (o
    # `sudo install` delle unit) sollevava da qui fino a `main`: lo stack restava GIÙ, senza
    # `up`, senza health-gate e senza il 🆘 «intervento manuale». Un rollback deve arrivare
    # in fondo comunque: si annota cosa non è riuscito, si rialza lo stack, e si dice tutto.
    guasti: list[str] = []

    def _passo(nome: str, fn) -> None:
        try:
            fn()
        except (Exception, SystemExit) as exc:  # noqa: BLE001 — `die` dentro un passo incluso
            guasti.append(f"{nome}: {str(exc)[:200] or type(exc).__name__}")
            warn(f"rollback, passo «{nome}» fallito: {exc}")

    rollback_dir = staging_dir(repo, previous) / "rollback-files"
    if rollback_dir.is_dir():
        _passo("file gestiti", lambda: restore_rollback_files(repo, rollback_dir, bundle))
    _passo("versione nel .env", lambda: versione_set(repo, norm_ver(previous), prev_img))
    if need_data_restore:
        if snap is None:
            warn("nessuno snapshot per il restore dati — proseguo senza")
        else:
            log("migrazione data-mutating eseguita → restore volumi dallo snapshot")
            _passo("restore dei dati dallo snapshot", lambda: snapshot_restore(repo, snap))
    _passo("unit systemd", lambda: install_systemd_units(repo, enable=False))
    _passo("chiave della Mini App", lambda: assicura_webapp_secret(repo))  # #61: PRIMA di up
    permessi_servizi(repo)
    run([*compose_cmd(repo), "up", "-d"], check=False, env=env)
    healthy, why = health_gate(repo, env=env)
    if guasti:
        # lo stack può anche essere tornato su, ma un passo saltato (i DATI, soprattutto) non
        # è un rollback riuscito: va detto come guasto, non come «riuscito»
        healthy, why = False, ("stack " + ("su" if healthy else f"non healthy ({why})")
                               + "; passi falliti: " + " | ".join(guasti))
    if healthy:
        _rimetti_precedente(st)
        st["update_in_progress"] = None
        st["history"].append({"event": "rolled_back", "from": target,
                              "to": previous, "at": now_iso(), "reason": reason})
        state_save(repo, st)
        progress_write(repo, target, 91, "rollback", "rolled_back", reason)
        sync_state_card(repo, previous)  # la card riflette la versione ripristinata
        telegram_notify(repo, f"❌ vps1777: update a v{norm_ver(target)} fallito "
                              f"({reason}). Rollback a v{norm_ver(previous)} riuscito.")
        ok(f"rollback a v{norm_ver(previous)} riuscito")
        return 1
    st["update_in_progress"] = None
    # Il caso peggiore lascia traccia come l'altro: senza, il timer e il pulsante riproverebbero la stessa versione.
    st["history"].append({"event": "rollback_failed", "from": target, "to": previous, "at": now_iso(),
                          "reason": f"{reason}; ritorno indietro non riuscito: {why}"[:600]})
    state_save(repo, st)
    progress_write(repo, target, 92, "rollback", "failed", why)
    backups = sorted((repo / "backups").glob("vps1777-*.tar.age"), reverse=True)
    last_age = backups[0].name if backups else "nessuno"
    telegram_notify(repo, "🆘 vps1777: update fallito E il rollback non è tornato "
                          f"healthy ({why}). Serve intervento manuale. "
                          f"Backup age disponibile: {last_age}")
    die(f"rollback non healthy ({why}) — intervento manuale richiesto", 2)
    return 2


def sync_state_card(repo: Path, version: str) -> None:
    """Best-effort: upsert della state card vps1777 su un notebook NotebookLM.

    Attiva SOLO se `.env` definisce `VPS1777_STATECARD_NB` (id notebook) —
    vuoto di default, così per gli altri utenti la feature è spenta. Scrive via
    l'entrypoint `app.statecard` nel container nb1777-mcp (che ha l'auth nlm +
    il wrapper coi fix source). NON solleva MAI: l'update è già riuscito, la
    card è un di-più; un fallimento (auth assente, MCP giù, notebook rimosso)
    si logga e si prosegue. Single-writer: solo questo flusso la scrive.
    """
    nb = env_read(repo).get("VPS1777_STATECARD_NB", "").strip()
    if not nb:
        return  # feature spenta (default): nessun notebook configurato
    try:
        cmd = [*compose_cmd(repo), "exec", "-T", "nb1777-mcp",
               "python", "-m", "app.statecard",
               "--notebook", nb, "--version", norm_ver(version)]
        res = run(cmd, capture=True, check=False, timeout=120)
        if res.returncode == 0:
            ok("state card NotebookLM aggiornata")
        else:
            detail = (res.stderr or res.stdout or "").strip()[:200]
            warn(f"state card non aggiornata (best-effort): {detail}")
    except Exception as exc:
        warn(f"state card non aggiornata (best-effort): {exc}")


# La NATURA di un segreto, che decide se il rimedio può suggerire di generarlo.
# ⚠️ Non è una comodità: è la differenza fra un rimedio e un guasto peggiore. Un
# `openssl rand` applicato a un token di BotFather produce un file **pieno e sbagliato**
# ⇒ il pre-flight torna VERDE, lo stack parte, il servizio tace — e a quel punto nessun
# controllo può più accorgersene, perché il file c'è e non è vuoto. Su
# `admin_password_bcrypt` è peggio ancora: te ne accorgi al primo login admin.
# (Isolato da setaccio leggendo setup.sh r.185-225, non dedotto.)
#
# ⚠️ E una lista scritta a mano è esattamente ciò che questa release sta togliendo di
# mezzo altrove. Qui resta, ma **non può invecchiare in silenzio**: un test in
# `tools/tests/` confronta questi nomi con i segreti realmente dichiarati nei compose e
# fallisce se ne compare uno non classificato. La lista può invecchiare — deve
# invecchiare RUMOROSAMENTE. È lo stesso patto del ledger `features.yaml`: non
# «ricordarsi di aggiornare», ma non poter dimenticare in silenzio.
SEGRETI_NON_GENERABILI = {
    "telegram_bot_token": "token rilasciato da BotFather (Telegram)",
    "cloudflared_token": "token del tunnel, dalla dashboard Cloudflare",
    "cf_api_token": "token API Cloudflare con Zone.Zone:Read e Zone.DNS:Edit, dalla dashboard Cloudflare "
                    "(feature caddy-dns01)",
    "admin_password_bcrypt": "hash bcrypt di una password SCELTA (vedi secrets/README.md)",
    # 🔑 NON GENERABILE, e la ragione è la più importante di tutte e quattro (#61): questo
    #   è l'unico che a fabbricarlo a caso **sembrerebbe riuscito**. `openssl rand -hex 32`
    #   produce 64 caratteri esadecimali validissimi — file pieno, permessi giusti,
    #   preflight verde — e la Mini App rifiuterebbe OGNI initData, perché la chiave deve
    #   essere ESATTAMENTE HMAC_SHA256("WebAppData", token). *Un segreto derivato messo
    #   fra i generabili è un guasto che si presenta come una cura.*
    "telegram_webapp_secret": "DERIVATA dal token del bot, non casuale: la riallineano da "
                              "sole `vps1777 update`, `vps1777 rollback` e "
                              "`tools/rotate-secret.sh telegram_bot_token`",
}
SEGRETI_GENERABILI = {"gateway_secret", "archive_desc_secret", "oauth_signing_secret"}
# Il bot «in attesa» è uno stato AMMESSO, non un buco (collaudo su vergine del 23/11/2026).
# Gli installatori lasciano vuoto il token di Telegram quando non lo si dà («vuoto = bot in
# standby, da attivare poi»): il container parte, tiene vivo l'heartbeat e non risponde. Ma il
# controllo dei segreti contava quel vuoto come un guasto e fermava OGNI update: chi installava
# senza bot restava alla versione d'installazione per sempre, auto-update compreso.
# Vale solo per questa coppia e solo se il token è VUOTO (un file che manca o non si legge resta
# un guasto): la chiave della Mini App è derivata dal token, quindi senza token è vuota per forza.
SEGRETI_DEL_BOT = ("telegram_bot_token", "telegram_webapp_secret")


def _senza_bot_in_attesa(mancanti: list[str]) -> tuple[list[str], bool]:
    """(i mancanti veri, bot_in_attesa). Toglie dalla lista le voci del bot quando il token è
    VUOTO: è l'installazione senza bot, non un segreto perso. Logica pura."""
    def voce(nome: str) -> str | None:
        return next((m for m in mancanti if m.split(" → ")[0].strip() == nome), None)
    token = voce(SEGRETI_DEL_BOT[0])
    if token is None or "[VUOTO" not in token:
        return mancanti, False
    chiave = voce(SEGRETI_DEL_BOT[1])
    tolte = {token} | ({chiave} if chiave is not None and "[VUOTO" in chiave else set())
    return [m for m in mancanti if m not in tolte], True


def _compose_sorgenti(root: Path, repo: Path) -> list[Path]:
    """I compose che lo stack monta davvero, cercati sotto `root`.

    ⚠️ **Perché non si scrive la lista a mano.** Il 20/07 abbiamo trovato TRE difetti
    della stessa forma in tre punti diversi: *un posto sa che i file sono N, un altro
    ne guarda M*. Il pre-flight ne guardava uno solo mentre lo stack ne monta due
    (`compose.ingress.cloudflared.yaml` dichiara segreti); lo step 8 ne passa due
    mentre `compose_cmd` ne monta anche uno per ogni feature attiva — e `backup` è
    acceso di DEFAULT. Ogni lista scritta a mano è una copia che invecchia da sola,
    in silenzio, e il silenzio è il punto: nessuna di esse *fallisce*, tutte dicono
    di sì. Quindi la lista si deriva, invece di scriverla.

    ⚠️ MA NON È L'UNICA DERIVAZIONE, e dirlo qui è metà del suo valore. La stessa
    regola è applicata una seconda volta da `compose_cmd` (r.415-421) per costruire il
    comando docker. Le due **non sono unificate** e non sono interscambiabili:
    `compose_cmd` produce anche `extra_profiles` e NON filtra i file assenti, questa
    li filtra e non ha profili — farle chiamare l'una dall'altra cambierebbe il
    comportamento di docker, che è un secondo fix travestito da refactor. Chi tocca
    una **deve toccare l'altra**. (01/10/2026: QUALI overlay montare ora lo decide
    `_overlay_feature`, chiamata da entrambe — compreso il rifiuto di una feature
    incompatibile con l'ingresso, che deve valere uguale per il comando e per il
    pre-flight. Il resto delle differenze, sopra, resta.) (Trovato da b82df434 su questa docstring, che nella
    prima stesura prometteva «da qui, una volta»: un invariante che il codice non
    stabilisce. È la stessa forma del difetto (e) — una dichiarazione più larga della
    sua implementazione — comparsa nella funzione scritta per spiegarla. Non è ironia:
    è la misura di quanto la classe sia difficile da vedere dall'interno.)

    `root` è dove stanno i FILE (il repo installato, oppure il bundle di una release
    che si sta per installare); `repo` è dove sta la CONFIGURAZIONE che decide quali
    file contano (`.env`: profilo di ingress + feature attive). Sono due cose diverse
    e vanno tenute separate: il `.env` è preservato attraverso l'update, il compose no.

    ⚠️ Il `compose.yaml` base è OBBLIGATORIO e la sua assenza si SOLLEVA, non si salta.
    Gli overlay no: una release può non avere l'overlay di una feature attiva, e quello
    è un file che non c'è, non un problema. La differenza è il difetto (d) trovato su
    banco da b82df434 — sulla base, un `compose.yaml` assente restituiva `[]`, cioè
    **verde silenzioso**. Oggi quel ramo non scatta mai perché `repo/compose.yaml`
    esiste sempre; puntando ai path di un BUNDLE, un fetch parziale o un path sbagliato
    lo rende raggiungibile. **Il fix introdurrebbe un nuovo modo di avere lo stesso
    falso verde che sta riparando.** «Non ho trovato il file» non è «non c'è niente da
    segnalare»: è la distinzione che il ramo «formato illeggibile» fa già per il
    contenuto, estesa all'esistenza invece che reinventata.
    """
    base = root / "compose.yaml"
    if not base.is_file():
        raise FileNotFoundError(
            f"compose.yaml assente in {root} — il pre-flight dei segreti non può "
            f"dire né sì né no. Bundle incompleto o path errato: NON è un verde.")
    files = [base, root / f"compose.{ingress_profile(repo)}.yaml"]
    for file_sfx, _prof in _overlay_feature(repo):
        files.append(root / f"compose.{file_sfx}.yaml")
    return [f for f in files if f.is_file()]


def _secrets_mancanti(compose_paths: list[Path], radice_repo: Path) -> list[str]:
    """I segreti che i compose PRETENDONO e che sotto `radice_repo` mancano o sono vuoti.

    ⚠️ **I due argomenti sono separati apposta, e la firma è metà del fix.** Prima
    questa funzione prendeva un solo `repo` e lo usava per DUE scopi che allora
    coincidevano: dove leggere la dichiarazione, e dove cercare i file. Coincidevano
    finché il compose da controllare era quello installato. Nel momento in cui si
    controlla il compose di un *bundle*, passare il bundle come unico argomento
    cercherebbe i segreti in `bundle/secrets/` — che non esiste — e direbbe che
    mancano **tutti**: un rosso totale, credibilissimo, su una funzione nata per
    essere creduta. (Trappola vista da setaccio sul codice, prima che la scrivessi.)
    La dichiarazione viene dallo staging; i file stanno SEMPRE nel repo, perché
    `secrets/` è preservato di proposito attraverso l'update.

    Legge il compose invece di una lista scritta a mano: una lista andrebbe
    aggiornata a ogni segreto nuovo, e **il difetto che questa funzione previene è
    esattamente quello di essersene dimenticati**.

    Un file VUOTO conta come mancante: con un segreto vuoto lo stack parte e il
    canale resta fail-closed — più difficile da diagnosticare di un mancato avvio,
    perché sembra un bug della feature invece di un file da riempire.

    ⚠️ L'indentazione dei figli si MISURA, non si assume (b82df434, collaudo dei
    negativi): la prima versione pretendeva esattamente due spazi. Con quattro —
    YAML altrettanto valido — non vedeva nessun segreto e restituiva «tutto a
    posto». **Non falliva: diceva di sì.** Questa funzione esiste per proteggere
    da un cambiamento futuro che nessuno ricorderà, e un riformattatore YAML o una
    mano diversa l'avrebbero disattivata IN SILENZIO, riportando il bug che deve
    impedire. Una guardia che smette di guardare senza dirlo è peggio di nessuna
    guardia: dà un verde a chi ha imparato a fidarsene.
    """
    fuori: list[str] = []
    visti: set[tuple[str, str]] = set()
    for compose in compose_paths:
        for voce in _secrets_mancanti_in(compose, radice_repo, visti):
            if voce not in fuori:
                fuori.append(voce)

    # ⚠️ «MANCANO TUTTI» QUASI MAI VUOL DIRE CHE MANCANO TUTTI: vuol dire che stiamo
    # guardando nel posto sbagliato. La firma a due argomenti rende l'errore VISIBILE,
    # non impossibile — prova empirica, e non è un'ipotesi: b82df434 ha scritto il caso
    # di collaudo che descrive esattamente questa trappola e poi **ci è caduta al primo
    # tentativo**, passando `repo/"secrets"` invece di `repo`. Il rosso che ne usciva era
    # perfetto — nomi veri, percorsi veri, formato impeccabile — e niente in quell'output
    # diceva «hai chiamato male la funzione». Se il nome inganna chi sta cercando proprio
    # quell'errore, inganna chiunque.
    # Stessa forma del ramo «non ho saputo leggere il formato»: si distingue **non lo so**
    # da **no**. Un pre-flight che sa già dire l'uno deve saper dire anche l'altro.
    if visti and len(fuori) == len(visti) and not (radice_repo / "secrets").is_dir():
        return [f"(pre-flight: nessuno dei {len(visti)} segreti trovato E "
                f"`{radice_repo}/secrets/` non esiste ⇒ quasi certamente la RADICE è "
                f"sbagliata, non i segreti. I file stanno nel repo installato, mai nel "
                f"bundle: la dichiarazione viene dallo staging, i file dal repo.)"]
    return fuori


def _secrets_dichiarati(righe: list[str]) -> tuple[list[tuple[str, str]], bool]:
    """I segreti `file:` della sezione `secrets:` a colonna 0, come (nome, percorso), e se la
    sezione ha del contenuto (righe che non sono vuote né commenti)."""
    try:
        start = next(n for n, r in enumerate(righe) if r.rstrip() == "secrets:")
    except StopIteration:
        return [], False

    # il blocco: tutto ciò che è indentato sotto `secrets:` a livello 0
    blocco = []
    for r in righe[start + 1:]:
        if r.strip() and not r[:1].isspace():
            break                                   # tornati a colonna 0: sezione finita
        blocco.append(r)

    # l'indentazione dei figli è quella della PRIMA riga non vuota e non-commento:
    # si misura sul file reale invece di pretenderne una.
    passo = next((len(r) - len(r.lstrip()) for r in blocco
                  if r.strip() and not r.lstrip().startswith("#")), 0)
    if not passo:
        return [], False

    nomi: list[tuple[str, str]] = []
    corrente = ""
    for r in blocco:
        spoglia = r.strip()
        if not spoglia or spoglia.startswith("#"):
            continue
        ind = len(r) - len(r.lstrip())
        if ind == passo and spoglia.endswith(":"):
            corrente = spoglia[:-1]
        elif ind > passo and corrente and spoglia.startswith("file:"):
            nomi.append((corrente, spoglia.split(":", 1)[1].strip()))

    return nomi, any(r.strip() and not r.lstrip().startswith("#") for r in blocco)


def _stato_del_segreto(p: Path) -> str | None:
    """None se il file del segreto è a posto; altrimenti uno dei quattro stati, ognuno col
    suo rimedio: ASSENTE, VUOTO, NON LEGGIBILE, DIRECTORY NON LEGGIBILE."""
    # ⚠️ VUOTO = vuoto DOPO strip, non `st_size == 0` — difetto (e), riprodotto su
    # banco da b82df434: un file con solo «\n» (1 byte) o con spazi passava per
    # PIENO. Non è un caso di laboratorio: chi riempie un segreto a mano con un
    # editor lascia il newline, e `echo "" > f` scrive un byte. Lo stack parte, il
    # canale resta fail-closed, e il sintomo sembra un bug della feature — cioè
    # **esattamente il fallimento che la docstring qui sopra dichiara di prevenire.**
    #
    # ⚠️⚠️ E «ASSENTE» E «C'È MA NON SI LEGGE» SONO DUE COSE, col rimedio OPPOSTO.
    # Fino alla 0.40.1 questa riga era `not p.is_file() or not p.read_text(...)`:
    # un `or` che **buttava via l'informazione già calcolata**. Un file integro ma
    # illeggibile (permessi, ACL, mount, symlink rotto) finiva nel ramo «manca o è
    # VUOTO», e il messaggio suggeriva il comando col `>` — che lo avrebbe
    # **troncato**. Il rimedio distruggeva un segreto valido: la forma peggiore,
    # perché il pre-flight esiste per far risparmiare tempo, non per far perdere un
    # dato. Misurato: 3 segreti pieni, `chmod 000` su uno ⇒ 1 su 3 segnalato come
    # «manca», e la guardia sulla radice sbagliata non scatta (scatta solo se
    # mancano tutti). (Trovato da b82df434, riprodotto da setaccio.)
    # ⇒ Non si enumerano le CAUSE (permessi, ACL, mount, immutable, symlink: quella
    #   lista sarebbe incompleta dal primo giorno). Si usa il dato che il codice ha
    #   già: `is_file()` separa i due mondi, la lettura decide dentro il secondo.
    # ⭐ FORMA GENERALE, per chi legge: **un `or` fra due condizioni con rimedi
    #   diversi è una perdita di informazione, non una semplificazione.**
    # ⚠️ QUATTRO stati, non tre — e il quarto è una REGRESSIONE che ho introdotto
    # separando i rami (b82df434, riprodotta sui due sha con la 0.40.1 come
    # controprova). Prima un unico `except OSError` copriva tutto; separando le
    # diagnosi è caduto il catch sul caso in cui a non essere leggibile è **il
    # contenitore invece del contenuto**: `chmod 000` sulla DIRECTORY `secrets/`
    # faceva sollevare `is_file()` e il pre-flight moriva con uno stack trace,
    # **senza scrivere lo step failed** — quindi col pannello appeso su «running».
    # È la stessa forma che avevo già chiuso per il `FileNotFoundError` del bundle:
    # **avevo protetto la porta che conoscevo**. Separare i casi è giusto; separarli
    # è anche il momento in cui si perde una copertura che l'`or` dava per pigrizia.
    # ⚠️ `stat()` e non `is_file()`: da Python 3.14 `Path.is_file()` INGHIOTTE il
    # PermissionError e risponde False, e la cartella illeggibile tornava «ASSENTE»
    # — col rimedio opposto (trovato il 30/09: il test qui sotto era rosso con 3.14,
    # verde con 3.12). `stat()` solleva uguale in ogni versione: «non c'è» è solo
    # FileNotFoundError/NotADirectoryError, tutto il resto è il percorso.
    stato = None                                   # None = a posto
    try:
        esiste = stat.S_ISREG(p.stat().st_mode)
    except (FileNotFoundError, NotADirectoryError):
        esiste = False
    except OSError as exc:
        # non è il file a non essere leggibile: è il PERCORSO. Rimedio diverso da
        # tutti gli altri tre — si guarda la cartella, non il segreto.
        esiste = None
        stato = f"DIRECTORY NON LEGGIBILE ({exc.__class__.__name__})"
    if stato is None and not esiste:
        stato = "ASSENTE"
    elif stato is None:
        try:
            if not p.read_text(encoding="utf-8", errors="replace").strip():
                stato = "VUOTO"
        except OSError as exc:
            # C'È, e non riusciamo a leggerlo. Fermare l'update è GIUSTO (lo stack
            # non partirebbe comunque); è il RIMEDIO a dover essere diverso, perché
            # il file da salvare c'è già.
            stato = f"NON LEGGIBILE ({exc.__class__.__name__})"
    return stato


def _secrets_mancanti_in(compose: Path, radice_repo: Path,
                         visti: set[tuple[str, str]]) -> list[str]:
    """Un compose solo. `visti` de-duplica fra overlay: lo stesso segreto dichiarato
    in due file è un segreto solo, e va detto una volta."""
    if not compose.is_file():
        return []
    righe = compose.read_text(encoding="utf-8", errors="replace").splitlines()
    nomi, piena = _secrets_dichiarati(righe)
    # ⚠️ Distinguere «nessun segreto dichiarato» da «non ho saputo leggere»:
    # la sezione c'è ed è piena, ma non ne abbiamo estratto nemmeno uno ⇒ il
    # formato è cambiato sotto di noi. Restituire [] qui sarebbe il falso verde
    # in un'altra forma, quindi si SEGNALA invece di tacere.
    if not nomi and piena:
        return [f"(pre-flight non ha saputo leggere la sezione `secrets:` di "
                f"{compose.name} — formato inatteso: verificare a mano prima di procedere)"]

    fuori = []
    for nome, percorso in nomi:
        if (nome, percorso) in visti:
            continue                                # già segnalato da un altro compose
        visti.add((nome, percorso))
        p = radice_repo / percorso.lstrip("./")
        stato = _stato_del_segreto(p)
        if stato:
            fuori.append(f"{nome} → {percorso}   [{stato} · dichiarato in {compose.name}]")
    return fuori

# QUARANTENA DELL'AUTO-UPDATE (H24, Neo 27/09/2026). Il gate umano sulla CREAZIONE dei
# tag non è un confine in un repo con un solo account: il token che crea il tag può anche
# approvarlo via API. Il rischio vero stava a valle — il timer installava l'ultimo
# rilascio appena usciva. Con un'età minima un rilascio sbagliato ha una finestra per
# essere ritirato (segnato «prerelease»: `/releases/latest` lo esclude) prima che una
# macchina lo installi da sola. Vale SOLO sul percorso automatico: `vps1777 update` a
# mano, `--version` e il pulsante admin restano immediati. Gemelli: `minimumReleaseAge`
# di Renovate, `cooldown` di Dependabot.
# ─────────────────────────────────────────── il canale firmato (SIC-15)
#
# «Qual è l'ultima release» l'updater lo chiedeva all'API di GitHub: una risposta non firmata e
# senza data. Chi sta in mezzo (o una cache rimasta ferma) può rispondere per mesi «l'ultima è
# quella che hai», e la macchina non riceve più le correzioni senza che niente diventi rosso:
# è il congelamento (freeze). Le firme sui pacchetti non lo vedono: il pacchetto vecchio è autentico.
#
# La difesa è un PUNTATORE firmato con una scadenza, rifirmato a calendario: `canale.json`
# («l'ultima stabile è X, firmato il, scade il»), pubblicato da `.github/workflows/canale.yml`
# sul ramo `canale-firmato` con la firma keyless dentro lo stesso file. L'aggiornamento AUTOMATICO lo
# pretende fresco: se è scaduto, assente o non verificabile SI FERMA e avvisa su Telegram
# (scelta del proprietario, 22/11/2026). L'aggiornamento a mano resta possibile: chi ha la shell
# ha già scelto. È l'idea del ruolo «timestamp» di TUF e di `Valid-Until` di apt, ridotta a un
# file: niente chiavi da custodire, l'identità che firma è il workflow.
# Su un RAMO e non fra gli allegati di una release: le release di questo repository sono immutabili
# (un allegato pubblicato non si sostituisce), e il canale va rifirmato ogni settimana. Un file solo,
# `canale.bundle.json`, porta il testo del canale, la firma e il certificato: tre file separati su una
# CDN possono arrivare da tre momenti diversi, e la firma nuova accanto al testo vecchio sembra un attacco.
CANALE_RAMO = "canale-firmato"
CANALE_URL = f"https://raw.githubusercontent.com/{GITHUB_REPO}/{CANALE_RAMO}/canale.bundle.json"
CANALE_IDENTITA = (rf"^https://github\.com/{re.escape(GITHUB_REPO)}"
                   r"/\.github/workflows/canale\.yml@refs/heads/main$")
CANALE_VITA_MAX_GIORNI = 60        # una vita più lunga è un errore di chi firma: si rifiuta
CANALE_ANTICIPO_MAX_S = 600        # tolleranza sull'orologio per «firmato nel futuro»
CANALE_MAX_BYTE = 64 * 1024
CANALE_SCADUTO = "canale di aggiornamento SCADUTO"


def _canale_data(valore: object, campo: str) -> datetime:
    if not isinstance(valore, str) or not valore:
        raise ValueError(f"manca `{campo}`")
    try:
        d = datetime.fromisoformat(valore.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"`{campo}` non è una data ({valore!r})") from None
    if d.tzinfo is None:
        raise ValueError(f"`{campo}` è senza fuso orario ({valore!r})")
    return d


def canale_leggi(path: Path) -> dict:
    """Il contenuto di `canale.json`, con la forma controllata. Solleva ValueError col motivo."""
    grezzo = path.read_bytes()
    if len(grezzo) > CANALE_MAX_BYTE:
        raise ValueError("file troppo grande per essere un canale")
    try:
        dati = json.loads(grezzo)
    except ValueError:
        raise ValueError("non è JSON") from None
    if not isinstance(dati, dict):
        raise ValueError("non è un oggetto")
    if dati.get("schema") != 1:
        raise ValueError(f"schema sconosciuto ({dati.get('schema')!r})")
    latest = dati.get("latest")
    if not isinstance(latest, str) or not valid_semver(latest):
        raise ValueError(f"`latest` non è una versione ({latest!r})")
    firmato, scade = _canale_data(dati.get("firmato_il"), "firmato_il"), _canale_data(dati.get("scade_il"), "scade_il")
    if scade <= firmato:
        raise ValueError("`scade_il` non viene dopo `firmato_il`")
    if scade - firmato > timedelta(days=CANALE_VITA_MAX_GIORNI):
        raise ValueError(f"vita del canale oltre {CANALE_VITA_MAX_GIORNI} giorni: non è un canale a scadenza")
    return dati


def canale_firma(path: Path, *, chiave_pubblica: Path | None = None,
                 cosign: str | None = None) -> tuple[bool | None, str]:
    """(True, "") firma valida · (False, perché) non valida · (None, perché) non ho potuto guardare.

    Due vie, e la seconda è SOLO per le prove: senza chiave la firma è quella keyless del
    workflow (`<file>.sig` + `<file>.pem`, verificata con cosign contro l'identità di
    `canale.yml` su main). Con `chiave_pubblica` è una firma ECDSA su SHA-256 verificata con
    openssl: serve a provare il rifiuto di un canale scaduto o manomesso con file di prova che
    stanno nel repo, dove la chiave vera non può stare. L'updater non passa mai una chiave."""
    sig = path.with_name(path.name + ".sig")
    if not sig.is_file():
        return False, f"manca la firma ({sig.name})"
    if chiave_pubblica is not None:
        openssl = shutil.which("openssl")
        if not openssl:
            return None, "openssl non c'è: la firma di prova non si può verificare"
        try:
            binaria = base64.b64decode(sig.read_bytes().strip(), validate=True)
        except (binascii.Error, ValueError):
            return False, "la firma non è base64"
        with tempfile.NamedTemporaryFile(suffix=".sig") as tmp:
            tmp.write(binaria)
            tmp.flush()
            res = run([openssl, "dgst", "-sha256", "-verify", str(chiave_pubblica),
                       "-signature", tmp.name, str(path)], check=False, capture=True, timeout=60)
        return (True, "") if res.returncode == 0 else (False, "la firma non corrisponde al contenuto")
    pem = path.with_name(path.name + ".pem")
    if not pem.is_file():
        return False, f"manca il certificato della firma ({pem.name})"
    cosign = cosign or shutil.which("cosign")
    if not cosign:
        return None, "cosign non c'è: la firma del canale non si può verificare"
    res = run([cosign, "verify-blob", "--certificate-identity-regexp", CANALE_IDENTITA,
               "--certificate-oidc-issuer", "https://token.actions.githubusercontent.com",
               "--signature", str(sig), "--certificate", str(pem), str(path)],
              check=False, capture=True, timeout=300)
    return (True, "") if res.returncode == 0 else (False, "la firma non è quella del workflow del canale")


def canale_verifica(path: Path, *, chiave_pubblica: Path | None = None, cosign: str | None = None,
                    adesso: datetime | None = None) -> tuple[bool | None, str, dict | None]:
    """(esito, motivo, dati). L'ordine conta: prima la FORMA, poi la FIRMA, poi la SCADENZA.
    Una scadenza si crede solo se sta sotto una firma valida: allungarla senza rifirmare
    cade sulla firma, non passa per «non ancora scaduto»."""
    try:
        dati = canale_leggi(path)
    except OSError as exc:
        return None, f"non leggo {path.name}: {exc.strerror or exc}", None
    except ValueError as exc:
        return False, f"canale malformato: {exc}", None
    valida, perche = canale_firma(path, chiave_pubblica=chiave_pubblica, cosign=cosign)
    if not valida:
        return valida, perche, None
    ora = adesso or datetime.now(timezone.utc)
    if _canale_data(dati["firmato_il"], "firmato_il") > ora + timedelta(seconds=CANALE_ANTICIPO_MAX_S):
        return False, f"canale firmato nel futuro ({dati['firmato_il']}): orologio sbagliato, qui o da chi firma", None
    if _canale_data(dati["scade_il"], "scade_il") <= ora:
        return False, (f"{CANALE_SCADUTO} il {dati['scade_il']}: chi dice «l'ultima è la v{dati['latest']}» "
                       "non lo conferma più da troppo tempo"), None
    return True, f"canale valido fino al {dati['scade_il']}: l'ultima stabile è la v{dati['latest']}", dati


def cmd_canale_verifica(_repo: Path, args) -> int:
    """`vps1777 canale-verifica <canale.json>`: giudica un file di canale già sul disco, senza
    rete. Esce 0 se lo accetta, 1 se lo rifiuta, 2 se non ha potuto guardare."""
    chiave = Path(args.chiave_pubblica) if args.chiave_pubblica else None
    if chiave is not None and not chiave.is_file():
        warn(f"chiave pubblica non trovata: {chiave}")
        return 2
    esito, motivo, _ = canale_verifica(Path(args.canale), chiave_pubblica=chiave)
    if esito:
        ok(motivo)
        return 0
    if esito is None:
        warn(f"canale NON verificato: {motivo}")
        return 2
    warn(f"canale RIFIUTATO: {motivo}")
    return 1


def canale_spacchetta(bundle: Path, dove: Path) -> Path:
    """Dal file unico pubblicato ai tre che la verifica legge: `canale.json` (il testo ESATTO che è
    stato firmato, byte per byte), `.sig` e `.pem`. Solleva ValueError se la forma non torna."""
    try:
        b = json.loads(bundle.read_bytes())
    except ValueError:
        raise ValueError("il canale pubblicato non è JSON") from None
    if not isinstance(b, dict) or not all(isinstance(b.get(k), str) and b.get(k) for k in ("canale", "sig", "pem")):
        raise ValueError("il canale pubblicato non ha i tre campi canale, sig, pem")
    for nome, chiave in (("canale.json", "canale"), ("canale.json.sig", "sig"), ("canale.json.pem", "pem")):
        (dove / nome).write_text(b[chiave], encoding="utf-8")
    return dove / "canale.json"


def canale_scarica(repo: Path) -> Path:
    """Scarica il canale pubblicato in `var/canale/` e lo spacchetta. Solleva su rete, 404 o forma."""
    dove = repo / "var" / "canale"
    dove.mkdir(parents=True, exist_ok=True)
    download(CANALE_URL, dove / "canale.bundle.json", timeout=30, massimo=4 * CANALE_MAX_BYTE)
    return canale_spacchetta(dove / "canale.bundle.json", dove)


def canale_per_update(repo: Path, *, scarica=None, attesa_s: float = 20.0) -> tuple[dict | None, str]:
    """Il canale per l'aggiornamento automatico: (dati, "") se è fresco e firmato, (None, perché)
    altrimenti. Un secondo tentativo dopo una pausa: chi firma carica tre file uno dopo
    l'altro, e nel mezzo il JSON nuovo sta accanto alla firma vecchia."""
    scarica = scarica or canale_scarica
    motivo = ""
    for tentativo in (1, 2):
        try:
            path = scarica(repo)
        except (urllib.error.URLError, OSError, RuntimeError, ValueError) as exc:
            motivo = f"canale non scaricabile ({exc})"
        else:
            cosign = shutil.which("cosign") or _ensure_cosign(repo)
            esito, motivo, dati = canale_verifica(path, cosign=cosign)
            if esito:
                return dati, ""
            if CANALE_SCADUTO in motivo:
                break                     # scaduto è scaduto: riprovare non cambia la data
        if tentativo == 1:
            time.sleep(attesa_s)
    return None, motivo


def quarantena_blocca(rel: dict, ore_minime: float | None,
                      adesso: datetime | None = None) -> str | None:
    """Perché NON installare `rel` da soli adesso, o None se ha l'età per passare.

    Promette «non installo», quindi quando non sa NEGA: data assente, senza fuso o nel
    futuro (orologio sfasato, risposta strana) valgono come «troppo giovane».
    """
    if not ore_minime or ore_minime <= 0:
        return None
    raw = str(rel.get("published_at") or "")
    try:
        pub = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        pub = None
    if pub is None or pub.tzinfo is None:
        return (f"data di pubblicazione illeggibile ({raw!r}): senza un'età certa non "
                f"si installa da soli")
    ore = ((adesso or datetime.now(timezone.utc)) - pub).total_seconds() / 3600
    if ore < ore_minime:
        return f"pubblicata da {ore:.0f} h, la quarantena ne chiede {ore_minime:g}"
    return None


def _riprendi_update_interrotto(repo: Path, st: dict) -> int | None:
    """Se l'update precedente è morto dopo il punto di non ritorno, lo chiude: None se non c'è
    niente da riprendere, altrimenti l'esito (0 = era arrivato in fondo, 1 = rollback riuscito,
    2 = serve intervento manuale).

    21/11/2026 — `update_in_progress` veniva scritto allo step 10 e mai riletto. Un processo
    ucciso fra `down` e `up` (la connessione SSH che cade, il TimeoutStartSec della unit, un
    OOM) lasciava lo stack GIÙ col tag già al target: ogni `vps1777 update` successivo
    rispondeva «già aggiornato» e usciva 0, e nessuno rialzava niente. Ora chi trova la
    bandierina (e ha il lock, quindi quell'update non è più vivo) decide guardando i fatti:
      · tag al target e stack sano  → l'update era arrivato in fondo: lo si registra;
      · altrimenti                  → rollback alla versione precedente. I dati si
        ripristinano dallo snapshot SOLO se lo stack è fermo: da fermo non ha scritto niente
        dopo lo snapshot, quindi non si perde nulla; se è su, il restore butterebbe i minuti
        di dati scritti nel frattempo, e resta una scelta dell'operatore (`rollback --with-data`).
    """
    uip = st.get("update_in_progress")
    if not uip:
        return None
    target = norm_ver(str(uip.get("target") or ""))
    previous = st.get("previous")
    cur = norm_ver(current_version(repo))
    in_piedi = stack_running(repo)
    warn(f"l'update a v{target} cominciato il {uip.get('started_at', '?')} non è arrivato in "
         f"fondo (processo terminato). Tag attuale v{cur}, stack {'su' if in_piedi else 'FERMO'}: lo chiudo.")
    if target and cur == target and in_piedi:
        healthy, why = health_gate(repo)
        if healthy:
            st["current"] = target
            st["update_in_progress"] = None
            st["history"].append({"event": "updated", "from": previous, "to": target,
                                  "at": now_iso(), "ripreso": True})
            state_save(repo, st)
            status_write(repo, current=target)
            telegram_notify(repo, f"✅ vps1777: l'update a v{target} era stato interrotto ma lo "
                                  "stack è sano sulla versione nuova: registrato come riuscito.")
            ok(f"l'update a v{target} era arrivato in fondo: registrato")
            return 0
        motivo, dati = f"update interrotto e stack non sano ({why})", False
    else:
        motivo, dati = "update interrotto a metà (processo terminato)", not in_piedi
    if not previous:
        st["update_in_progress"] = None
        state_save(repo, st)
        telegram_notify(repo, f"🆘 vps1777: update a v{target} interrotto e nessuna versione "
                              "precedente registrata. Serve intervento manuale.")
        die("update interrotto ma nessuna versione precedente in state.json: intervento manuale", 2)
    snap = snapshot_latest(repo)
    return _rollback_routine(repo, st, target, previous, staging_dir(repo, target) / "bundle",
                             snap, dati and snap is not None, motivo)


def cmd_update(repo: Path, args) -> int:
    """`vps1777 update`: porta la macchina a una release, o la lascia com'era.

    Ogni passo sta in una funzione sua, nell'ordine in cui gira: il lock (0); la release
    da installare (1-2) e il canale firmato (2-bis); se va installata davvero; la conferma
    (3-4); poi i controlli che possono ancora fermare tutto senza aver toccato niente
    (4-bis, 5, 5-bis, 6, 6-bis, 7, 8, 9) e, oltre il punto di non ritorno, l'applicazione
    (10-15), dove ogni guasto passa dal rollback. Ogni strada ha la sua prova di
    comportamento in tools/tests/test_cmd_update_percorsi.py.
    """
    lock = _update_lock(repo, args)
    st = state_load(repo)
    # prima di tutto: un update rimasto a metà si chiude, e QUESTO giro finisce lì (il prossimo
    # riparte da uno stato pulito). Con un intent in attesa, la path unit lo rilancia da sola.
    ripresa = _riprendi_update_interrotto(repo, st)
    if ripresa is not None:
        return ripresa

    target_req = _update_target_richiesto(repo, args, st)
    cur = current_version(repo)
    _update_preflight(repo, cur)
    rel = _update_release(repo, target_req, dal_pulsante=bool(args.from_intent))
    if rel is None:
        log("nessuna release pubblicata — niente da fare")
        return 0
    rel = _update_canale(repo, args, target_req, st, rel)
    if rel is None:
        return 0                      # canale firmato non valido: l'automatico si ferma
    target = norm_ver(rel["tag_name"])
    if norm_ver(cur) == target:
        return _update_gia_fatto(repo, st, target)
    if not _update_da_installare(repo, args, target_req, rel, target, cur, st):
        return 0
    _update_conferma(args, rel, cur, target)
    step = _passi(repo, target)
    _update_rete_di_rollback(repo, step)
    bundle, lockfile = _update_bundle(repo, args, rel, target, step)
    _update_cli_nuova(repo, args, bundle, lock, target)
    _update_segreti_della_release(repo, bundle, target, step)
    with _archivio_fermo(repo):
        snap = _update_backup(repo, bundle, cur, target, step)
        env_new = _update_immagini(repo, bundle, lockfile, target, step)
        # fin qui niente è stato toccato; da qui ogni guasto torna indietro da solo
        return _update_applica(repo, st, cur, target, bundle, lockfile, snap, env_new, step)


UPDATE_ATTESA_ARCHIVIO_S = 180.0


@contextlib.contextmanager
def _archivio_fermo(repo: Path, chi: str = "update"):
    """Dallo snapshot alla risalita, nessun altro lavora sull'archivio: il costruttore degli indici, che può andare
    avanti tutto il giorno, cede il posto e riparte dopo, con l'immagine nuova. Un caricamento lungo invece non lo
    si ferma: scaduta l'attesa l'aggiornamento va avanti com'è sempre andato, e lo dice."""
    with contextlib.ExitStack() as pila:
        try:
            pila.enter_context(lucchetto_archivio(repo, chi, attesa_max=UPDATE_ATTESA_ARCHIVIO_S))
        except (ArchivioOccupato, OSError) as exc:      # anche un lucchetto che non si apre (nato di root)
            warn(f"non ho il lucchetto dell'archivio ({exc}): si prosegue lo stesso")
        yield


def _update_lock(repo: Path, args):
    """0 — il lock. Occupato: c'è già chi lavora, e questo giro esce 75 («riprova dopo»)."""
    # Il giro rieseguito dalla CLI nuova (--skip-self-update) non ha più un intent che lo
    # rilanci: se trova un check lento lo aspetta più a lungo, invece di lasciare la CLI
    # nuova con lo stack vecchio e l'aggiornamento chiesto a metà.
    giri = LOCK_GIRI_DOPO_REEXEC if getattr(args, "skip_self_update", False) else 1
    lock = None
    inizio = time.monotonic()       # l'attesa che il messaggio dice è misurata, non un conto
    for giro in range(giri):
        try:
            lock = acquire_lock(repo)
            break
        except CheckInCorso:
            if giro + 1 < giri:
                continue
            # NON è un update in corso: l'intent del pulsante RESTA, e la path unit rilancia
            # questo giro appena esce. Cancellarlo qui perderebbe il click in silenzio.
            _muori_per_il_check(time.monotonic() - inizio)
    if lock is None:
        if args.from_intent:
            with contextlib.suppress(RuntimeError):
                _togli_intent(repo)
        die("update già in corso (lock attivo)", ESITO_LOCK_OCCUPATO)
    return lock


def _update_target_richiesto(repo: Path, args, st: dict) -> str | None:
    """La versione chiesta: `--version`, o quella dell'intent del pulsante (che si consuma)."""
    target_req = args.version
    if args.from_intent:
        try:
            target_req = consume_intent(repo, Path(args.from_intent), st)
            state_save(repo, st)
        except RuntimeError as exc:
            progress_write(repo, target_req or "?", 0, "intent", "failed", str(exc))
            die(f"intent rifiutato: {exc}")
    return target_req


def _update_preflight(repo: Path, cur: str) -> None:
    """1 — docker acceso, niente modalità dev, spazio su disco. Muore senza aver toccato niente."""
    # 1 — preflight
    if run(["docker", "info"], check=False, capture=True, timeout=60).returncode != 0:
        die("docker non attivo")
    if norm_ver(cur) == "dev":
        die("installazione in modalità dev (immagini locali): l'update gestito "
            "richiede prima il cutover con `vps1777 bootstrap`")
    if not stack_running(repo):
        warn("lo stack non risulta in esecuzione — l'update lo avvierà comunque")
    # Watchtower (tolto nella 0.67.0): qui si DICE soltanto. Toglierlo è dello step 11,
    # dopo il punto di non ritorno: fino a lì l'update deve poter abortire lasciando
    # «niente è stato toccato», e una rimozione al pre-flight smentirebbe quella frase.
    # (`inspect` per nome ESATTO e non `ps --filter name=`, che è una regex parziale.)
    if run(["docker", "inspect", "--format", "{{.Name}}", WATCHTOWER_CONTAINER],
           capture=True, check=False).returncode == 0:
        warn(f"container `{WATCHTOWER_CONTAINER}` presente: la feature è stata tolta nella "
             f"{FEATURE_RIMOSSE['watchtower']} — l'update lo fermerà e lo rimuoverà "
             f"(step 11)")
    free = shutil.disk_usage(str(repo)).free
    serve, perche = spazio_richiesto_update(repo)
    if free < serve:
        die(f"spazio disco insufficiente: {free / 1024**3:.1f} GiB liberi, ne servono "
            f"{serve / 1024**3:.1f} GiB — {perche}")


def _pulsante_rifiutato(repo: Path, target: str, motivo: str, cura: str) -> NoReturn:
    progress_write(repo, target, 0, "intent", "failed", motivo)
    die(f"richiesta dal pannello rifiutata: {motivo}. {cura}; da terminale resta possibile: "
        f"`vps1777 update --version v{norm_ver(target)}`")


def _release_del_pulsante(repo: Path, target: str) -> dict | None:
    """La release chiesta dal pannello, solo se l'HOST la trova da sé come ultima; None se non lo è. La richiesta e la
    «latest nota» stanno nella cartella che scrive il gateway, e per nome GitHub risponde anche con una prerelease o
    con una ritirata. Se la cache di GitHub è indietro vale il canale firmato, che però può nominarne una ritirata."""
    ultima = latest_release(repo)
    if ultima and norm_ver(str(ultima.get("tag_name", ""))) == norm_ver(target):
        return ultima
    if release_channel(repo) != "stable":
        return None
    canale, _ = canale_per_update(repo, attesa_s=2.0)
    if canale is None or norm_ver(canale["latest"]) != norm_ver(target):
        return None
    try:
        rel = release_by_tag(f"v{norm_ver(target)}")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:                 # cancellata, o riportata a bozza: è un ritiro anche questo
            return None
        raise
    return None if _release_ritirata(rel) else rel


def _update_release(repo: Path, target_req: str | None, *, dal_pulsante: bool = False) -> dict | None:
    """2 — la release: quella chiesta per nome, o l'ultima del canale. None se non ce n'è."""
    try:
        if dal_pulsante and target_req:
            rel = _release_del_pulsante(repo, target_req)
            if rel is None:
                _pulsante_rifiutato(repo, target_req, f"v{norm_ver(target_req)} non è l'ultima release pubblicata",
                                    "Rifai il controllo dal pannello")
            return rel
        rel = release_by_tag(f"v{norm_ver(target_req)}") if target_req else latest_release(repo)
    except (urllib.error.URLError, OSError) as exc:
        die(f"GitHub irraggiungibile: {exc}")
    return rel


def _automatico_fermo(repo: Path, st: dict, perche: str) -> None:
    """L'aggiornamento automatico si ferma per via del canale: lo scrive nello stato e lo dice
    su Telegram. Una voce sola per i suoi motivi (scaduto, non verificabile, release ritirata)."""
    st["canale"] = {"esito": "fermo", "motivo": perche,
                    "quando": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    state_save(repo, st)
    warn(f"aggiornamento automatico FERMO: {perche}")
    telegram_notify(repo, "⚠️ vps1777: l'aggiornamento automatico si è FERMATO.\n"
                          f"{perche}\n"
                          "Finché il canale firmato non è rifirmato e valido la macchina non si "
                          "aggiorna da sola. A mano resta possibile: `vps1777 update`.")


def _release_ritirata(rel: dict) -> bool:
    """True se la release che il canale firmato nomina è segnata prerelease o bozza su GitHub.

    IL RITIRO DI UN RILASCIO (01/12/2026). Un rilascio sbagliato si ritira segnandolo
    prerelease: `/releases/latest` smette di nominarlo. Ma il canale firmato lo nomina ancora
    fino alla rifirma, e l'automatico «segue il canale» chiedendo la release PER NOME, strada
    che risponde anche per una prerelease: passata la quarantena la macchina l'avrebbe
    installata. E anche dopo la rifirma il canale di prima resta firmato e valido fino alla sua
    scadenza. Qui il canale dice «esiste la N+1» e l'API dice «è ritirata»: la macchina non la
    installa e non resta zitta, si ferma e lo dice. È nel verso del controllo anti-congelamento,
    non contro: si crede alla firma su CHE COSA esiste, non contro chi l'ha ritirata.
    Solo `True` scritto dall'API conta: un campo che manca non ferma niente."""
    return rel.get("prerelease") is True or rel.get("draft") is True


def _update_canale(repo: Path, args, target_req: str | None, st: dict, rel: dict) -> dict | None:
    """2-bis — la release da installare dopo aver sentito il canale firmato; None se l'automatico
    si deve fermare (canale scaduto o non verificabile: lo dice su Telegram)."""
    target = norm_ver(rel["tag_name"])
    # 2-bis — IL CANALE FIRMATO (SIC-15), solo sul percorso automatico (il timer passa
    # --eta-minima e nessun target). Sta PRIMA di «già aggiornato»: il congelamento è proprio
    # la risposta «l'ultima è quella che hai», e lì sotto si uscirebbe contenti senza guardare.
    if getattr(args, "eta_minima", None) and not target_req and release_channel(repo) == "stable":
        canale, perche = canale_per_update(repo)
        if canale is None:
            _automatico_fermo(repo, st, perche)
            return None
        st["canale"] = {"esito": "ok", "latest": canale["latest"], "scade_il": canale["scade_il"],
                        "quando": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        state_save(repo, st)
        if version_key(canale["latest"]) > version_key(target):
            # il puntatore firmato dice che esiste una release più nuova di quella che l'API
            # ha risposto: si crede alla firma, e la release si chiede per nome
            warn(f"l'API dice che l'ultima è la v{target}, il canale firmato dice v{canale['latest']}: "
                 "seguo il canale")
            try:
                rel = release_by_tag(f"v{canale['latest']}")
            except urllib.error.HTTPError as exc:
                if exc.code != 404:
                    die(f"GitHub irraggiungibile: {exc}")
                # RITIRATA PER CANCELLAZIONE: una release cancellata, o riportata a bozza (che
                # senza credenziali non si vede), per nome risponde 404. Non è «GitHub
                # irraggiungibile»: è lo stesso ritiro, e si dice con lo stesso fermo.
                _automatico_fermo(repo, st, (
                    f"il canale firmato nomina la v{canale['latest']}, che su GitHub NON C'È PIÙ "
                    "(cancellata o riportata a bozza): non c'è niente da installare. Il canale va "
                    "rifirmato lanciando il workflow canale.yml"))
                return None
            except (urllib.error.URLError, OSError) as exc:
                die(f"GitHub irraggiungibile: {exc}")
            if _release_ritirata(rel):
                _automatico_fermo(repo, st, (
                    f"il canale firmato nomina la v{canale['latest']}, che su GitHub risulta RITIRATA "
                    "(segnata prerelease o bozza): non la installo. Il canale va rifirmato lanciando "
                    "il workflow canale.yml"))
                return None
    return rel


def _update_gia_fatto(repo: Path, st: dict, target: str) -> int:
    """La macchina è già alla versione: 0, salvo uno stato perso con lo stack malato (2)."""
    if st.get("stato_perso"):
        # lo stato è ripartito da vuoto (era illeggibile): se c'era un update interrotto la
        # sua bandierina è andata persa. Prima di dire «già aggiornato» si guarda lo stack.
        sano, perche = health_gate(repo) if stack_running(repo) else (False, "lo stack è fermo")
        if not sano:
            die(f"il tag è già a v{target} ma lo stack non è sano ({perche}), e lo stato "
                f"dell'updater era andato perso il {st['stato_perso']}: non posso sapere se un "
                "update è rimasto a metà. Guarda `vps1777 status --probe`; per tornare "
                "indietro: `vps1777 rollback`.", 2)
        st.pop("stato_perso", None)
        st["current"] = target
        state_save(repo, st)
    ok(f"già aggiornato (v{target})")
    return 0


def _update_da_installare(repo: Path, args, target_req: str | None, rel: dict,
                          target: str, cur: str, st: dict) -> bool:
    """La release trovata va installata adesso? No (False) se è una risposta stantia di GitHub,
    se è in quarantena o se su questa macchina è già tornata indietro; un downgrade chiesto
    dal pulsante muore qui."""
    # Version-floor anti-downgrade sul canale NON interattivo (pulsante admin
    # via --from-intent): un gateway compromesso potrebbe forgiare un intent
    # verso una release più vecchia con vuln note. Il guard su update_status.json
    # non basta (è nel bind-mount scrivibile dal gateway). Il downgrade resta
    # possibile SOLO da terminale con --version esplicito (chi ha la shell può
    # già tutto).
    if args.from_intent and floor_blocca(target, cur):
        perche = ("versione in esercizio non confrontabile"
                  if not valid_semver(norm_ver(cur)) else f"v{target} < v{cur}")
        progress_write(repo, target, 0, "intent", "failed", "downgrade rifiutato")
        die(f"downgrade rifiutato via pulsante: {perche} "
            "(usa `vps1777 update --version` da terminale se intenzionale)")
    # Una versione che qui è già tornata indietro, dal pulsante si riprova una volta al giorno: ogni giro ferma i
    # servizi per qualche minuto, e il pulsante lo può premere anche chi avesse preso il gateway.
    if args.from_intent and (caduta := tornata_indietro(st, target)) and _meno_di_un_giorno_fa(caduta.get("at")):
        _pulsante_rifiutato(repo, target, f"v{target} è tornata indietro qui meno di un giorno fa",
                            "Riprova domani, o aspetta la prossima release")
    # `latest` naturale più vecchia della corrente = cache GitHub stantia
    # (/releases/latest NON è monotona, visto dal vivo): no-op, mai un
    # downgrade implicito. Con --version esplicito si passa comunque.
    if not target_req and version_key(target) < version_key(cur):
        ok(f"la release più recente nota a GitHub (v{target}) è più vecchia "
           f"della v{cur} in esecuzione — risposta stantia, niente da fare")
        return False
    # Quarantena: solo sul percorso automatico (il timer passa --eta-minima e nessun
    # target). Un target esplicito è una scelta umana e passa subito.
    if getattr(args, "eta_minima", None) and not target_req:
        motivo = quarantena_blocca(rel, args.eta_minima)
        if motivo:
            log(f"v{target} in quarantena: {motivo} — riprovo al prossimo giro "
                f"(per installarla subito: `vps1777 update`)")
            return False
        # Una release già TORNATA INDIETRO su questa macchina non si riprova da sola (24/11/2026,
        # rilievo di Sagoma rileggendo STA-06): l'auto-rollback scriveva `rolled_back` nella
        # storia e nessuno lo leggeva, quindi il timer giornaliero la riprovava ogni giorno
        # (backup, `down` cioè servizi giù, migrazioni, `up`, salute rossa, rollback, «❌» su
        # Telegram) finché non usciva una release nuova. A mano si può riprovare, dal pulsante una volta al giorno.
        caduta = tornata_indietro(st, target)
        if caduta:
            log(f"v{target} è già tornata indietro su questa macchina il {caduta.get('at', '?')} "
                f"({caduta.get('reason', 'motivo non registrato')}): l'aggiornamento automatico "
                f"non la riprova. Aspetta la prossima release, o riprovala a mano: "
                f"`vps1777 update --version v{target}`")
            return False
    return True


def _meno_di_un_giorno_fa(quando: object) -> bool:
    """Un'ora che non si legge vale come adesso: nel dubbio il pulsante aspetta, il terminale no."""
    try:
        t = datetime.fromisoformat(str(quando).replace("Z", "+00:00"))
    except ValueError:
        return True
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - t < timedelta(days=1)


def tornata_indietro(st: dict, target: str) -> dict | None:
    """L'auto-rollback DA `target` su questa macchina, riuscito o no, se è l'ultima cosa successa a quella
    versione; None se non c'è stato, o se dopo è stata installata con successo."""
    for ev in reversed(st.get("history") or []):
        if target not in (norm_ver(str(ev.get("from") or "")), norm_ver(str(ev.get("to") or ""))):
            continue
        if ev.get("event") in ("rolled_back", "rollback_failed") and norm_ver(str(ev.get("from") or "")) == target:
            return ev
        return None
    return None


def _update_conferma(args, rel: dict, cur: str, target: str) -> None:
    """3-4 — il changelog e, a mano, la conferma."""
    log(f"update: {cur} → {target}")

    # 3 — changelog
    body = rel.get("body") or "(nessun changelog)"
    print("\n─── Changelog ───\n" + _redigi(body[:2000]) + "\n─────────────────\n")

    # 4 — conferma
    if not args.yes and not args.from_intent:
        if not _conferma(f"Aggiorno a v{target}?"):
            die("annullato", voluta=True)


def _passi(repo: Path, target: str):
    """La funzione che scrive i passi nel progress dei pannelli, per questo update."""
    def step(n: int, name: str, status: str = "running", detail: str = "") -> None:
        progress_write(repo, target, n, name, status, detail)
    return step


def _update_rete_di_rollback(repo: Path, step) -> None:
    """4-bis — i segreti della configurazione ATTUALE: avvisa, non ferma mai."""
    # 4-bis — RETE DI ROLLBACK: i segreti della configurazione ATTUALE (mai fatale).
    #
    # ⚠️ QUESTO CONTROLLO NON È PIÙ QUELLO CHE PROTEGGE L'UPDATE — quello è il 6-bis.
    # Il testo che stava qui prometteva di guardare «cosa il compose PRETENDE, PRIMA di
    # toccare qualunque cosa»: vero alla lettera, e per questo nessuno ha visto che il
    # compose che pretende qualcosa di nuovo **non è ancora sul disco quando questo gira**.
    # Un commento che descrive con precisione una riga può nascondere che la riga è nel
    # posto sbagliato. Chi lo leggerà dopo di noi deve trovare scritta la DIVISIONE DEI
    # COMPITI, non solo il funzionamento: qui = il passato (rollback), 6-bis = il futuro
    # (la release che stai installando). Il `die` sta solo di là.
    #
    # `setup.sh` genera i segreti solo all'INSTALLAZIONE DA ZERO. L'update di una
    # macchina viva non lo esegue mai, e `secrets/` è fra i path preservati: quindi
    # una release che introduce un segreto NUOVO trova la cartella senza quel file.
    # E un file VUOTO è peggio di uno assente: lo stack parte e il canale resta
    # fail-closed, cioè un difetto di provisioning travestito da bug della feature.
    #
    # Non è ridondante col 6-bis, e non è «verde per costruzione» come sembra: i segreti
    # `file:` sono letti all'AVVIO del container. Se il file viene cancellato a stack
    # acceso, i container proseguono col valore già montato e il disco è vuoto — lo stack
    # è su, il verde è falso, e non ripartirebbe al primo `up`. Questo è l'unico controllo
    # che becca «il file è sparito dopo l'ultimo avvio». (Controesempio di b82df434 a
    # setaccio: due argomenti indipendenti che convergono valgono più di uno ripetuto.)
    # ⚠️ QUESTO CONTROLLO NON PUÒ FERMARE L'UPDATE — e il perché è la parte che conta.
    # Guarda i compose ATTUALI, cioè il passato. Il suo valore non è impedire di andare
    # avanti: è dire che **la rete di rollback è bucata** — se l'update fallisce e si
    # torna indietro, il compose vecchio pretende un segreto che non c'è più. È il
    # momento in cui la rete ti serve ed è proprio quello in cui scopri che non c'è.
    # Se invece facesse `die` sarebbe un LOCK-OUT: segreto X cancellato dal disco a
    # stack acceso (i container l'hanno già montato, nessuno se ne accorge) + release
    # che RIMUOVE X dal compose ⇒ l'unica release che elimina il problema diventa
    # l'unica che non puoi installare. **Un controllo che decide sul passato non deve
    # poter bloccare il futuro.** (Forma trovata da setaccio; è la stessa che ci ha
    # fatto scegliere la posizione del controllo fatale — vedi step 6-bis.)
    #
    # ⚠️ NON scrive uno status nuovo nel progress, e non è pignoleria: `update_progress.json`
    # è letto da DUE pannelli (`admin.py:988` e `miniapp.py:981-987`) che hanno una whitelist
    # implicita — conoscono solo running/failed/ok/rolled_back. Uno status `warn` in
    # admin.py cade nel ramo `else` → **pallino rosso** su un update che sta andando bene,
    # e fa mancare la condizione `p.status === 'running'` che tiene vivo il polling →
    # **il pannello si congela** mentre l'update prosegue. Un avviso scritto per informare
    # avrebbe raccontato un guasto e poi smesso di parlare. Chi scrive il produttore di un
    # file vede il campo, non la whitelist che sta dall'altra parte.
    step(4, "preflight-secrets")
    try:
        rollback_bucato = _secrets_mancanti(_compose_sorgenti(repo, repo), repo)
    except FileNotFoundError as exc:
        # Qui il compose base è quello INSTALLATO: se manca, la macchina ha un problema
        # più grande di questo update — ma non è questo controllo a doverlo decidere,
        # perché è il ramo non-fatale. Si dice e si prosegue: sarà lo stage-check a
        # fermarsi, con più contesto di quanto ne abbia il pre-flight.
        warn(f"pre-flight rollback non eseguibile: {exc}")
        rollback_bucato = []
    rollback_bucato, _ = _senza_bot_in_attesa(rollback_bucato)
    if rollback_bucato:
        warn("la rete di ROLLBACK è bucata — segreti che la configurazione ATTUALE "
             "pretende e che mancano o sono vuoti in secrets/:\n"
             + "".join(f"  · {m}\n" for m in rollback_bucato)
             + "L'update prosegue (questo non è un motivo per non andare avanti), ma se "
               "fallisse, il ritorno alla versione precedente troverebbe questi buchi.")


def _update_bundle(repo: Path, args, rel: dict, target: str, step) -> tuple[Path, dict]:
    """5 e 5-bis — scarica e verifica il bundle, e lo giudica con la CLI INSTALLATA."""
    # 5 — fetch + verifica bundle
    step(5, "fetch")
    # cosign è OBBLIGATORIO di default (fail-closed): le release sono sempre
    # firmate (release.yml) e il CLI installa cosign da sé se manca. Via
    # d'emergenza CONSAPEVOLE per sbloccarsi: VPS1777_REQUIRE_COSIGN=0 nel .env,
    # o --no-require-cosign. (systemd non carica .env → va letto qui.)
    _cosign_env = env_read(repo).get("VPS1777_REQUIRE_COSIGN", "").strip()
    require_cosign = not (getattr(args, "no_require_cosign", False) or _cosign_env == "0")
    try:
        bundle = fetch_bundle(repo, rel, require_cosign)
        lockfile = json.loads((bundle / "images.lock").read_text())
    except (RuntimeError, OSError, json.JSONDecodeError, urllib.error.URLError) as exc:
        step(5, "fetch", "failed", str(exc))
        die(f"fetch/verifica bundle fallita: {exc}")

    # 5-bis — PRE-FLIGHT DELLE UNIT DEL BUNDLE (fatale). PRIMA DEL SELF-UPDATE.
    #
    # 🔑 PERCHÉ QUI E NON DOPO IL SELF-UPDATE — ed è l'OPPOSTO della scelta fatta per i
    #   segreti allo step 6-bis, per una ragione che vale solo per questo controllo.
    #   Il commento del 6-bis chiarisce che dopo il re-exec «il controllo nuovo girerebbe
    #   comunque»: vero, ma sarebbe quello della release IN ARRIVO. E qui l'oggetto da cui
    #   difendersi è proprio un bundle che porta INDIETRO una unit ⇒ un bundle vecchio
    #   DISATTIVEREBBE IL PROPRIO CONTROLLO. Deve giudicarlo la CLI installata, prima di
    #   cedere il posto. (Il lock-out da formato che motiva il 6-bis qui non morde: si
    #   leggono file `.service`, INI di systemd, non un formato nostro.)
    #
    # PERCHÉ ESISTE: il 03/08 la cura all'auto-update è entrata in `main` DOPO che 0.41.0
    #   era già tagliata. La macchina è stata curata a mano — e un `vps1777 update` a
    #   0.41.0, o una pressione del pulsante del pannello (`vps1777-update.path` →
    #   `update.service`), avrebbe reinstallato la unit del bundle CANCELLANDO la cura,
    #   in silenzio e con exit 0. L'unica difesa era ricordarsene.
    #
    # ⚠️ NON HA UNA VIA D'EMERGENZA, e non è una svista: qui il lock-out È il
    #   comportamento voluto — l'alternativa è cancellare senza dirlo una cura di
    #   sicurezza presente sul disco. La via d'uscita esiste e non passa da un flag:
    #   `--version` verso una release sana, o la unit installata a mano.
    regressioni = regressioni_del_bundle(bundle, repo=repo)
    if regressioni:
        step(5, "preflight-unit", "failed",
             "; ".join(f"{u}: {', '.join(d)}" for u, d in regressioni.items()))
        dettaglio = "".join(
            f"    {u}\n" + "".join(f"      + {d}\n" for d in dirs)
            for u, dirs in regressioni.items())
        die(f"la release v{target} REINTRODURREBBE direttive di sandboxing su unit che "
            f"devono elevare:\n{dettaglio}"
            "  Su un servizio con `User=` non-root queste riaccendono NoNewPrivileges da "
            "sé, e `sudo` smette di funzionare: la unit installata dichiara "
            "`NoNewPrivileges=no` proprio perché ne ha bisogno.\n"
            "  Niente è stato toccato. Installa una release che contenga la cura "
            "(`--version`), o metti la unit a mano se sai cosa stai facendo.")
    return bundle, lockfile


def _update_cli_nuova(repo: Path, args, bundle: Path, lock, target: str) -> None:
    """6 — se il bundle porta una CLI diversa, la installa e le cede il posto (non ritorna)."""
    # 6 — self-update della CLI (poi re-exec)
    if not args.skip_self_update:
        new_cli = bundle / "tools" / "vps1777.py"
        me = Path(sys.argv[0]).resolve()
        if (new_cli.is_file() and me == Path(INSTALLED_CLI)
                and hashlib.sha256(new_cli.read_bytes()).hexdigest()
                != hashlib.sha256(me.read_bytes()).hexdigest()):
            log("CLI aggiornata nel bundle → self-update + re-exec")
            sudo(["install", "-m", "755", str(new_cli), INSTALLED_CLI])
            lock.close()
            # argv ricostruiti da zero: NIENTE --from-intent (l'intent è già
            # stato consumato/cancellato — ripassarlo farebbe morire il
            # re-exec su "intent illeggibile"); target pinnato con --version.
            new_argv = [INSTALLED_CLI, "--home", str(repo), "update",
                        "--version", target, "--yes", "--skip-self-update"]
            # propaga la via d'emergenza (il default resta obbligatorio)
            if getattr(args, "no_require_cosign", False):
                new_argv.append("--no-require-cosign")
            os.execv(INSTALLED_CLI, new_argv)


def _update_segreti_della_release(repo: Path, bundle: Path, target: str, step) -> None:
    """6-bis — i segreti che la release IN ARRIVO pretende. Fatale, con il rimedio giusto per
    ogni segreto (vedi `_rimedio_segreto`)."""
    # 6-bis — PRE-FLIGHT DEI SEGRETI SUL COMPOSE CHE SI STA INSTALLANDO (fatale).
    #
    # PERCHÉ ESISTE: il 20/07 l'update alla 0.40.0 è fallito perché la release
    # introduceva un segreto nuovo e nessun controllo se n'è accorto — lo stack non
    # è partito, health-gate rosso, rollback riuscito. Il controllo dei segreti
    # c'era già (step 4), ma legge i compose ATTUALI: **quando gira, il file che
    # dovrebbe controllare non è ancora sul disco.** Non guardava la riga sbagliata,
    # stava nel posto sbagliato — ed è per questo che, letto da solo, sembrava corretto.
    #
    # PERCHÉ QUI E NON PRIMA DEL SELF-UPDATE (la scelta costata tre giri fra noi):
    # non perché «altrimenti girerebbe la logica vecchia» — **quello è falso**, il
    # re-exec rientra in cmd_update dallo step 1 e il controllo nuovo girerebbe
    # comunque. La ragione vera è il LOCK-OUT DA FORMATO: prima del re-exec sarebbe
    # il parser della release N a leggere il compose della N+1; se la N+1 cambia il
    # formato del blocco `secrets:`, il parser vecchio cade nel ramo «non ho saputo
    # leggere» e fa die ⇒ **non puoi più installare la release che contiene il parser
    # che lo capirebbe**, e se ne esce solo a mano. Qui invece parser e compose sono
    # sempre della stessa epoca. Il prezzo è restare con CLI nuova + stack vecchio se
    # questo controllo muore — ma quello stato **si auto-guarisce** (rilanci l'update:
    # la CLI nuova col controllo nuovo ti dice cosa creare) ed è già l'esito normale
    # di ogni rollback riuscito, perché _rollback_routine non tocca la CLI.
    # ⇒ Il criterio non è «quale sbaglia meno spesso» ma «quale sbaglia in modo
    #    recuperabile»: un difetto che si ripara da solo batte uno che richiede l'uomo.
    #
    # ⚠️ FUORI dal blocco `if not args.skip_self_update`: al 6-bis si arriva per TRE
    # rami — con --skip-self-update (cioè il secondo passaggio dopo il re-exec, il
    # caso NORMALE), con la CLI del bundle identica a quella installata, e quando la
    # CLI gira da un path diverso da INSTALLED_CLI. Indentare queste righe di un
    # livello le renderebbe morte proprio nel ramo che conta.
    # Limite DICHIARATO: nel terzo ramo (uso da sviluppatore, `python3 repo/tools/…`)
    # il codice che esegue può essere di un'epoca diversa dal bundle. Non è coperto e
    # non va coperto — ma va detto qui, o qualcuno lo scoprirà come se fosse un bug.
    step(6, "preflight-secrets-bundle")
    # `_compose_sorgenti` SOLLEVA se il compose base manca nel bundle (difetto (d): un
    # bundle incompleto non deve diventare un verde). Va catturata qui, o l'eccezione
    # uscirebbe come stack trace **senza scrivere lo step `failed`**: il pannello
    # resterebbe appeso su «running» per sempre, e chi guarda da lì vedrebbe un update
    # in corso che non esiste più. Un errore che non sa raccontarsi è mezzo errore in più.
    try:
        sorgenti = _compose_sorgenti(bundle, repo)
    except FileNotFoundError as exc:
        step(6, "preflight-secrets-bundle", "failed", str(exc))
        die(f"bundle v{target} incompleto: {exc}\n"
            "Niente è stato toccato. Rilancia l'update: il bundle viene riscaricato.")
    mancanti, bot_in_attesa = _senza_bot_in_attesa(_secrets_mancanti(sorgenti, repo))
    if bot_in_attesa:
        warn("il token di Telegram è vuoto: il bot resta in attesa (non risponde) e la Mini App "
             "resta senza chiave. Non ferma l'update. Per accenderlo: "
             "tools/rotate-secret.sh telegram_bot_token")
    if mancanti:
        step(6, "preflight-secrets-bundle", "failed", ", ".join(mancanti))
        # ⚠️ IL RIMEDIO PUÒ FABBRICARE UN GUASTO PEGGIORE DI QUELLO CHE CURA (setaccio,
        # misurato su setup.sh). I segreti NON hanno tutti la stessa natura: alcuni sono
        # valori casuali (gateway_secret, archive_desc_secret, oauth_signing_secret),
        # uno è derivato da una password scelta (admin_password_bcrypt), altri sono
        # rilasciati da un servizio esterno e **nessun valore generato è valido**
        # (telegram_bot_token, cloudflared_token). Un messaggio che desse un solo comando
        # «genera 32 byte casuali» applicato a un token produrrebbe un file pieno e
        # sbagliato: **il pre-flight tornerebbe VERDE, lo stack partirebbe, e il servizio
        # non risponderebbe** — con la differenza che a quel punto nessun controllo può
        # più accorgersene, perché il file c'è e non è vuoto. Il difetto ② non si chiude
        # togliendo `setup.sh`: si chiude non dando un comando che l'utente possa
        # applicare al segreto sbagliato. Quindi la domanda viene PRIMA del comando, e il
        # comando è esplicitamente condizionato. Non si tiene qui una tabella nome→natura:
        # sarebbe l'ennesima lista scritta a mano che invecchia in silenzio — la natura
        # sta in `secrets/README.md`, accanto al segreto che descrive.
        righe = [_rimedio_segreto(m, repo) for m in mancanti]
        die(f"la release v{target} dichiara segreti che in secrets/ mancano o sono VUOTI:\n"
            + "".join(righe)
            + "\nLo stack NON partirebbe. L'update si ferma qui: niente è stato toccato\n"
            + "(nessun backup, nessuna immagine scaricata, stack e dati intatti).\n"
            + "L'update non genera i segreti da sé: `secrets/` è preservato di proposito.\n"
            + "Un file creato con un valore della natura sbagliata NON viene intercettato\n"
            + "da questo controllo: qui si verifica che il file ci sia e non sia vuoto,\n"
            + "non che contenga quella cosa lì.\n"
            + "\nPoi rilancia l'update: `vps1777 update`. Nessun valore passa dalla rete.\n"
            + "⛔ NON lanciare `setup.sh` per questo: è l'installatore completo e su una\n"
            + "   macchina viva fa molto più che creare un file.")
    ok(f"segreti richiesti da v{target}: tutti presenti")


def _rimedio_segreto(m: str, repo: Path) -> str:
    """Le righe del messaggio per UN segreto mancante: il rimedio dipende dalla sua natura,
    e per alcuni il rimedio giusto è non dare nessun comando (vedi il commento in
    `_update_segreti_della_release`)."""
    nome = m.split(" → ")[0].strip()
    perche = SEGRETI_NON_GENERABILI.get(nome)
    if "DIRECTORY NON LEGGIBILE" in m:
        # Il guasto non è nel segreto né nel suo file: è nella CARTELLA che li
        # contiene. Rimedio ancora diverso — e nessun comando che tocchi i file.
        return (
            f"  · {m}\n"
            f"      ⛔ Non è il segreto: è la cartella `secrets/` a non essere\n"
            f"         accessibile. I file dentro sono probabilmente intatti.\n"
            f"      → ls -ld {repo}/secrets    #  attesi: proprietario giusto, 0700\n"
            f"      ⚠️ NON ricreare né i file né la cartella: perderesti tutti i segreti.\n")
    if "NON LEGGIBILE" in m:
        # ⚠️ IL FILE C'È. Qualunque comando col `>` lo TRONCHEREBBE — cioè il
        # rimedio distruggerebbe il segreto che stiamo cercando di salvare.
        # Qui il guasto non è il contenuto ma l'accesso: si ripara il permesso,
        # non il file. Questo ramo esiste perché fino alla 0.40.1 il messaggio
        # diceva «manca o è VUOTO» di un segreto integro e suggeriva il `>`.
        percorso = m.split(" → ")[1].split("   [")[0].lstrip("./")
        return (
            f"  · {m}\n"
            f"      ⛔ IL FILE C'È: **non ricrearlo e non svuotarlo**, il valore dentro\n"
            f"         è probabilmente ancora buono. Il guasto è l'ACCESSO, non il contenuto.\n"
            f"      → controlla permessi e proprietario, senza toccare il contenuto:\n"
            f"         ls -l {percorso}   #  poi, se serve:  chmod 600 {percorso}\n"
            f"      ⚠️ NON usare un comando con `>`: troncherebbe un segreto valido.\n")
    if perche:
        # ⚠️ per questi NON si stampa nessun comando: chi legge alle 23 con lo
        # stack fermo copia la riga sotto il proprio nome, non la nota in coda.
        return (f"  · {m}\n      ⛔ NON generarlo con un valore casuale: è un "
                     f"{perche}.\n         Un valore casuale qui dà un file pieno e "
                     f"SBAGLIATO: lo stack parte,\n         questo controllo torna verde, "
                     f"e il guasto si vede solo all'uso.\n")
    elif nome in SEGRETI_GENERABILI:
        percorso = m.split(" → ")[1].split("   [")[0].lstrip("./")
        return (f"  · {m}\n      → valore casuale, generalo:\n"
                     f"         (umask 077; openssl rand -hex 32 > {percorso})\n")
    else:
        # segreto che nessuna delle due liste conosce: si DICE che non si sa,
        # invece di indovinare. Il test che tiene sincronizzate le liste col
        # compose dovrebbe impedirlo — questo ramo è la rete sotto quel test.
        return (f"  · {m}\n      ⚠️ natura non classificata: NON generarlo a caso, "
                     f"vedi secrets/README.md.\n")


def _update_backup(repo: Path, bundle: Path, cur: str, target: str, step) -> Path:
    """7 — backup cifrato e snapshot locale; lo snapshot serve al rollback."""
    # 7 — backup (age) + snapshot locale
    step(7, "backup")
    try:
        # `--senza-archivio` (29/08, backup a due livelli): l'update ha già lo
        # snapshot pre-update dell'archivio (in chiaro, per il rollback) — pagare
        # anche il livello cifrato dell'archivio qui allungherebbe ogni update di
        # minuti per una copia che il cron notturno fa al suo passo.
        run(["bash", str(backup_sh_della_release(repo, bundle)), "--senza-archivio"], cwd=repo)
        snap = snapshot_create(repo, cur, target, bundle)
    except (subprocess.CalledProcessError, OSError) as exc:
        step(7, "backup", "failed", str(exc))
        die(f"backup fallito — stack intatto, update annullato: {exc}")
    return snap


def _update_immagini(repo: Path, bundle: Path, lockfile: dict, target: str, step) -> dict:
    """8-9 — il compose nuovo è valido, le immagini sono scaricate e hanno i digest del lock.
    Ultimo passo da cui si esce senza aver toccato lo stack. Rende l'env della versione nuova."""
    # 8 — stage-check sui file del bundle
    # La lista si DERIVA da `_compose_sorgenti`, la stessa che usa il pre-flight: fino
    # alla 0.40.1 era scritta a mano qui (base + overlay di ingress), mentre
    # `compose_cmd` (r.415-421) ne monta anche uno per ogni feature attiva — e `backup`
    # è in DEFAULT_FEATURES. **Lo stage-check validava meno compose di quanti lo stack
    # ne avrebbe montati**: un `compose config` verde su un sottoinsieme non dice nulla
    # sull'insieme che verrà usato davvero.
    # Era la terza occorrenza in un giorno della stessa forma — *un posto sa che i file
    # sono N, un altro ne guarda M* — e le prime due le avevamo chiuse nella 0.40.1
    # lasciando aperta questa, di proposito: un fix per release.
    # ⚠️ Non è un refactor: **cambia cosa viene validato**. Un overlay di feature con un
    # errore di sintassi, che prima passava lo stage-check e faceva fallire l'`up` dopo
    # il punto di non ritorno, adesso ferma l'update mentre è ancora abort-safe.
    step(8, "stage-check")
    try:
        staged = _compose_sorgenti(bundle, repo)
    except FileNotFoundError as exc:
        step(8, "stage-check", "failed", str(exc))
        die(f"bundle v{target} incompleto: {exc}")
    env_new = versione_env(target, lockfile)
    res = run([*compose_cmd(repo, files=staged), "config", "-q"],
              check=False, capture=True, env=env_new)
    if res.returncode != 0:
        step(8, "stage-check", "failed", res.stderr[:500])
        die(f"compose config sul bundle fallita:\n{res.stderr}")

    # 9 — pull + verifica digest (ultimo step abort-safe)
    step(9, "pull")
    # per TAG (digest spenti): per digest l'immagine arriverebbe senza tag (H22)
    res = run([*compose_cmd(repo, files=staged), "pull"], check=False,
              env=versione_env(target, None))
    if res.returncode != 0:
        step(9, "pull", "failed")
        die("pull fallito — stack intatto sulla vecchia versione")
    try:
        # gli stessi file del pull: si verifica ciò che si è appena scaricato
        verify_digests(repo, lockfile, target, immagini_attive(repo, target, files=staged))
    except RuntimeError as exc:
        step(9, "pull", "failed", str(exc))
        for svc in SERVICES:
            run(["docker", "image", "rm", image_ref(repo, svc, target)],
                check=False, capture=True)
        die(f"verifica digest fallita — immagini rimosse, stack intatto: {exc}")
    return env_new


def _update_applica(repo: Path, st: dict, cur: str, target: str, bundle: Path, lockfile: dict,
                    snap: Path, env_new: dict, step) -> int:
    """10-14 — oltre il punto di non ritorno: ogni guasto passa da `_rollback_routine`."""
    # ─── PUNTO DI NON RITORNO ───
    # 10 — applica i file gestiti
    step(10, "apply-files")
    # la «precedente» di PRIMA di questo update si tiene da parte: se si torna indietro va
    # rimessa, altrimenti dopo un auto-rollback corrente e precedente sono la stessa versione
    # (visto al collaudo del 23/11/2026) e la storia di dove si poteva tornare è persa
    prima = {"previous": st.get("previous"), "previous_images": st.get("previous_images")}
    st["previous"] = cur
    st["previous_images"] = capture_current_images(repo, cur)
    st["update_in_progress"] = {"target": target, "step": 10, "started_at": now_iso(),
                                "prima": prima}
    state_save(repo, st)
    # 21/11/2026: da qui i file gestiti cambiano. Un errore a metà (una copia, `sudo install`
    # delle unit) usciva senza rollback: file nuovi col tag vecchio, e al rilancio
    # `save_rollback_files` risalvava come «file della versione corrente» quelli già nuovi.
    try:
        save_rollback_files(repo, cur, bundle)
        sync_managed_files(repo, bundle)
        install_systemd_units(repo, enable=False)
        versione_set(repo, target, lockfile)          # tag + digest verificati, insieme
    except Exception as exc:  # noqa: BLE001
        return _rollback_routine(repo, st, target, cur, bundle, snap, False,
                                 f"applicazione dei file fallita: {str(exc)[:200]}")

    # 11 — stop
    step(11, "stop")
    # PRIMA del `down`: finché Watchtower è attaccato alla rete `backend`, il `down` non
    # può rimuoverla. Qui e non nel rollback: un rollback riporta i file vecchi ma la CLI
    # resta questa, che la feature non la monta più — rimetterlo su non è un'opzione.
    rimuovi_watchtower_orfano()
    run([*compose_cmd(repo), "down"], check=False, env=env_new)

    # 12 — migrazioni
    step(12, "migrate")
    need_data_restore = False
    try:
        executed, need_data_restore = run_migrations(repo, lockfile, target)
        if executed:
            ok(f"{len(executed)} migrazioni applicate")
    except MigrationError as exc:
        return _rollback_routine(repo, st, target, cur, bundle, snap,
                                 exc.mutated, f"migrazione fallita: {exc}")
    except subprocess.CalledProcessError as exc:
        # fallimento del registro (busybox): non sappiamo cosa è successo
        # ai dati → per prudenza si ripristina lo snapshot
        return _rollback_routine(repo, st, target, cur, bundle, snap,
                                 True, f"registro migrazioni fallito: {exc}")

    # 13 — up
    step(13, "up")
    assicura_webapp_secret(repo)      # #61: senza il file, compose non parte affatto
    permessi_servizi(repo)
    res = run([*compose_cmd(repo), "up", "-d"], check=False, env=env_new)
    if res.returncode != 0:
        return _rollback_routine(repo, st, target, cur, bundle, snap,
                                 need_data_restore, "compose up fallito")

    # 14 — health-gate
    step(14, "health-gate")
    healthy, why = health_gate(repo, env=env_new)
    if not healthy:
        return _rollback_routine(repo, st, target, cur, bundle, snap,
                                 need_data_restore, f"health-gate: {why}")
    return _update_concludi(repo, st, cur, target, snap, step)


def _update_concludi(repo: Path, st: dict, cur: str, target: str, snap: Path, step) -> int:
    """15 — successo: lo stato, la pulizia, il pannello e l'avviso."""
    # 15 — successo
    st["current"] = target
    st["update_in_progress"] = None
    st["history"].append({"event": "updated", "from": cur, "to": target,
                          "at": now_iso()})
    st["history"] = st["history"][-STORIA_MAX:]     # una riga a update: senza tetto cresceva per sempre
    state_save(repo, st)
    prune_old_images(repo, {target, cur}, st["history"])
    snapshot_prune(repo, keep=snap)
    releases_prune(repo, {target, cur})
    # allinea la card admin subito (senza attendere il check giornaliero):
    # current=target → non mostra più "aggiornamento disponibile" stantio
    status_write(repo, current=target)
    step(15, "done", "ok")
    sync_state_card(repo, target)  # best-effort, mai bloccante
    telegram_notify(repo, f"✅ vps1777 aggiornato: v{norm_ver(cur)} → v{target}")
    ok(f"aggiornato a v{target}")
    return 0


def _rollback_snapshot_di_prima(repo: Path, args, cur: object, prev: object) -> Path | None:
    """Lo snapshot giusto sta ancora nel posto di prima, dove il contenitore dei backup può scrivere: si usa
    solo se lo dice una persona, davanti al terminale. `--yes` non basta: è ciò che scrive uno script."""
    snap = snapshot_verso(repo, cur, da=prev, dove=SNAPSHOT_DIR_DI_PRIMA)
    if snap is None:
        return None
    warn(f"lo snapshot {snap.name} sta in {SNAPSHOT_DIR_DI_PRIMA}/, il posto usato fino alla 0.98.66: lì il contenitore "
         "dei backup può scrivere, e da qui non si vede se l'ha fatto")
    if args.yes or not _conferma("Lo uso lo stesso?"):
        die("--with-data: non uso uno snapshot che non posso garantire senza la conferma di una persona. "
            "Niente è stato toccato")
    return snap


def _rollback_snapshot_dei_dati(repo: Path, args, cur: object, prev: object) -> Path:
    """Lo snapshot che `--with-data` ripristinerà: quello fatto prima dell'update che ha portato
    da `prev` a `cur`. Se non c'è ci si ferma QUI, prima di toccare lo stack (prima si scopriva
    a stack già spento e versione già cambiata), dicendo che cosa c'è."""
    snap = snapshot_verso(repo, cur, da=prev) or _rollback_snapshot_di_prima(repo, args, cur, prev)
    if snap is not None and (guasto := snapshot_rovinato(snap)):
        die(f"--with-data: lo snapshot {snap.name} è rovinato ({guasto}). Niente è stato toccato")
    if snap is None:
        altri = snapshot_elenco(repo)
        elenco = ("\n  ".join(["Quelli che ci sono:"] + altri) if altri
                  else "In var/snapshot/pre-update/ non c'è nessuno snapshot completo.")
        # le due versioni scritte allo stesso modo: una viene dal `.env`, l'altra dallo stato
        die(f"--with-data: non c'è lo snapshot dei dati fatto prima dell'update da "
            f"{norm_ver(str(prev))} a {norm_ver(str(cur))}, quindi non so quali dati rimettere. Niente è stato toccato.\n  {elenco}\n"
            f"  Senza --with-data il rollback torna alla versione di prima e lascia i dati come "
            f"sono; per ripristinare a mano uno snapshot preciso: docs/BACKUP-RESTORE.md")
    return snap


def _rollback_chiedi_conferma(args, cur: object, prev: object, snap: Path | None = None) -> None:
    """Senza `--yes` chiede conferma a chi sta alla tastiera; un no (o un invio) annulla. Coi
    dati dice PRIMA quale snapshot torna, di quando è, e che ciò che è venuto dopo si perde."""
    extra = ""
    if snap is not None:
        quando = snapshot_meta(snap).get("created_at") or "data ignota"
        extra = (f" + RESTORE DATI dallo snapshot {snap.name} del {quando} "
                 f"(ciò che è stato scritto dopo va perso)")
        log(f"dati: tornano quelli dello snapshot {snap.name}, del {quando}")
    if not args.yes:
        log("durante il rollback lo stack è spento: se lo interrompi a metà (Ctrl-C) resta giù")
        if not _conferma(f"Rollback {cur} → {prev}{extra}?"):
            die("annullato", voluta=True)


def _rollback_ripristina_i_file(repo: Path, cur: str, prev: str) -> None:
    """I file di prima dell'update (compose, unit, strumenti) tornano nel repo: col confronto
    sul bundle di `cur` se c'è, altrimenti ricopiati così come sono; se mancano si avvisa, e
    torna indietro solo il tag delle immagini."""
    rollback_dir = staging_dir(repo, prev) / "rollback-files"
    bundle = staging_dir(repo, cur) / "bundle"
    if rollback_dir.is_dir() and bundle.is_dir():
        restore_rollback_files(repo, rollback_dir, bundle)
    elif rollback_dir.is_dir():
        for p in rollback_dir.rglob("*"):
            if p.is_file():
                rel = p.relative_to(rollback_dir)
                (repo / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, repo / rel)
    else:
        warn("rollback-files assenti: ripristino solo il tag immagine")


def _rollback_passi_fra_down_e_up(repo: Path, cur: str, prev: str, prev_img,
                                  snap: Path | None) -> list[str]:
    """I passi del rollback manuale a stack fermo, ognuno protetto: ciò che fallisce si annota
    e si prosegue, così in fondo lo stack viene rialzato comunque. Torna i passi falliti.

    06/12/2026, il primo `rollback --with-data` su una macchina vera: `restore.sh` è uscito ≠ 0
    e l'eccezione è salita da qui fino a `main`. Lo stack è rimasto GIÙ, col .env già alla
    versione di prima e state.json ancora a quella nuova, e un secondo tentativo non trovava
    più lo snapshot («da 0.98.45 a 0.98.45»). Il rollback automatico protegge i suoi passi
    dal 21/11; questo no."""
    guasti: list[str] = []

    def _passo(nome: str, fn) -> None:
        try:
            fn()
        except (Exception, SystemExit) as exc:  # noqa: BLE001 — `die` dentro un passo incluso
            guasti.append(f"{nome}: {str(exc)[:200] or type(exc).__name__}")
            warn(f"rollback, passo «{nome}» fallito: {exc}")

    _passo("file gestiti", lambda: _rollback_ripristina_i_file(repo, cur, prev))
    _passo("versione nel .env", lambda: versione_set(repo, norm_ver(prev), prev_img))
    if snap is not None:
        _passo("restore dei dati dallo snapshot", lambda: snapshot_restore(repo, snap, gia_controllato=True))
    _passo("unit systemd", lambda: install_systemd_units(repo, enable=False))
    # 27/09 (audit della doc): come l'update e l'auto-rollback. I secret non tornano indietro
    # col rollback, ma se il token è cambiato dopo l'ultimo update la chiave derivata va
    # riallineata qui, o la Mini App rifiuta tutto dopo `up`.
    _passo("chiave della Mini App", lambda: assicura_webapp_secret(repo))
    return guasti


def _rollback_a_meta(repo: Path, cur: str, prev: str, come: str, guasti: list[str],
                     snap: Path | None, nel_env: bool) -> str:
    """Le parole di un rollback manuale fatto a metà: che cosa è fallito e che cosa fare a mano.
    Due casi hanno parole loro, perché il gesto d'istinto (rilanciare) lì fa danno."""
    righe = [f"rollback a v{norm_ver(prev)} fatto a metà: {come}; passi falliti: "
             f"{' | '.join(guasti)}"]
    if not nel_env:
        righe.append(
            f"  ⚠ Il .env dice ancora v{norm_ver(cur)}: adesso gira la v{norm_ver(prev)}, ma al "
            f"prossimo riavvio riparte la v{norm_ver(cur)}. Correggi VPS1777_TAG nel .env a mano "
            f"(e i digest, se ci sono) prima di riavviare qualcosa.")
    if snap is not None and any(g.startswith("restore dei dati") for g in guasti):
        righe.append(
            "  ⚠ I DATI non sono tornati allo snapshot, e possono essere parziali (il ripristino "
            "svuota un volume prima di riempirlo): finché non li hai ripristinati non fidarti "
            "del backup di stanotte. Lo snapshot è ancora lì. Per rimettere i soli dati, a "
            f"stack fermo: bash tools/restore.sh --yes --volumes-only "
            f"{','.join(SNAPSHOT_VOLUMES)} {snap} , poi riavvia col comando che stampa. "
            f"NON rilanciare `rollback --with-data`: ora tornerebbe alla v{norm_ver(cur)}.")
    return "\n".join(righe)


def cmd_up(repo: Path, _args) -> int:
    """Riavvia lo stack che c'è, con gli overlay delle feature dichiarate nel `.env`.

    Perché esiste (13/12/2026): `deploy.sh --apply`, dopo un salvataggio dal pannello, riavviava
    componendo a mano «compose.yaml + ingresso». Il contenitore dei backup restava fuori dal
    modello (orfano), e con `caddy-dns01` Caddy sarebbe stato ricreato senza il suo overlay.
    La regola «quali overlay per quali feature» sta già in quattro posti: qui non se ne
    aggiunge una quinta, si fa passare il riavvio da `compose_cmd`, la strada di update e
    rollback.

    Che cosa NON fa: non scarica (`--pull never`: se un'immagine manca, fallisce e lo dice,
    invece di prenderne una) e non cambia versione (tag e digest sono quelli del `.env`; lo
    stato del canale non si tocca). Il codice d'uscita di compose torna a chi chiama: un
    riavvio fallito non deve poter essere letto come riuscito."""
    _lock = _lock_o_riprova_dopo(repo, "update o rollback in corso (lock attivo): riprova quando ha finito")   # tenuto finché il comando gira
    return _riavvia_lo_stack(repo)


def _riavvia_lo_stack(repo: Path) -> int:
    """Il lavoro di `up`, per chi ha già il lucchetto."""
    permessi_servizi(repo)
    res = run([*compose_cmd(repo), "up", "-d", "--pull", "never"], check=False)
    if res.returncode != 0:
        warn(f"riavvio fallito: compose è uscito con {res.returncode}. Lo stack è com'era o a "
             "metà: guarda `vps1777 status --probe`.")
        return int(res.returncode)
    ok("stack riavviato con gli overlay delle feature dichiarate")
    return 0


def cmd_porta(repo: Path, args) -> int:
    """`vps1777 porta`: dice se la 8080 è aperta a tutti; con `--chiudi` la lega al loopback.

    Chiude solo se l'indirizzo HTTPS risponde PRIMA, e dopo il riavvio lo riprova: se non risponde più
    rimette la riga di prima e riavvia, perché una macchina senza nessuna porta è peggio di una porta
    in chiaro. Esce 0 se è chiusa, 1 se è aperta o se non è riuscito a chiuderla."""
    dove = porta_in_chiaro(repo)
    if dove is None:
        warn("docker non dice su quale indirizzo è pubblicata la 8080: non misurato")
        return 2
    if not dove:
        ok("la 8080 risponde solo dalla macchina stessa: al gateway si arriva dall'ingresso")
        return 0
    if not args.chiudi:
        warn(f"la 8080 risponde in HTTP su {dove}, non solo dalla macchina. Per chiuderla: vps1777 porta --chiudi")
        return 1
    _lock = _lock_o_riprova_dopo(repo, "update o rollback in corso (lock attivo): riprova quando ha finito")   # tenuto finché il comando gira
    raggiungibile, perche = funnel_ok(repo)
    if not (_https_dichiarato(repo) and raggiungibile and "da Internet" in perche):
        warn(f"non la chiudo: l'indirizzo HTTPS non risponde ({perche}). Senza, la 8080 è l'unica via")
        return 1
    prima = env_read(repo).get("GATEWAY_BIND", "")
    if not prima or prima.startswith("127."):
        warn("la 8080 è aperta, ma non per GATEWAY_BIND: l'ha aperta l'overlay di primo avvio. Rilancia "
             "l'installazione senza ONBOARDING_BIND")
        return 1
    env_set(repo, "GATEWAY_BIND", "127.0.0.1")
    try:
        esito = _riavvia_lo_stack(repo)
        raggiungibile, perche = funnel_ok(repo, tentativi=5) if esito == 0 else (False, "riavvio fallito")
        chiusa = esito == 0 and raggiungibile and porta_in_chiaro(repo) == ""
    except BaseException:           # anche un Ctrl-C: il `.env` non resta a dire una cosa non verificata
        env_set(repo, "GATEWAY_BIND", prima)
        warn("interrotto: nel .env ho rimesso la riga di prima. Lancia `vps1777 up` per riallineare i servizi")
        raise
    if chiusa:
        ok("chiusa: la 8080 ora risponde solo dalla macchina stessa, e l'indirizzo HTTPS funziona")
        return 0
    env_set(repo, "GATEWAY_BIND", prima)
    ritorno = _riavvia_lo_stack(repo)
    warn(f"non chiusa ({perche}): ho rimesso com'era" + ("" if ritorno == 0 else ", ma il riavvio è fallito: "
         "guarda `vps1777 status --probe`"))
    return 1


def cmd_rollback(repo: Path, args) -> int:
    _lock = _lock_o_riprova_dopo(repo, "update/rollback già in corso (lock attivo)")   # tenuto finché il comando gira
    st = state_load(repo)
    cur = current_version(repo)
    prev = st.get("previous")
    if not prev:
        die("nessuna versione precedente registrata (state.json)")
    snap = _rollback_snapshot_dei_dati(repo, args, cur, prev) if args.with_data else None
    _rollback_chiedi_conferma(args, cur, prev, snap)
    prev_img = st.get("previous_images")        # digest di `prev`, dall'ultimo update
    # I digest di `cur` si prendono ORA, finché le sue immagini sono quelle in uso: in fondo
    # `current` e `previous` si scambiano, e `previous_images` deve scambiarsi con loro. Prima
    # restava quello di `prev`: un secondo rollback (per tornare a `cur`) scriveva nel .env il
    # tag di `cur` coi digest di `prev`, e il compose (tag@digest) faceva girare la versione
    # vecchia sotto il nome della nuova, con health-gate verde (giro di revisione del 21/11).
    cur_img = capture_current_images(repo, cur)
    env = versione_env(norm_ver(prev), prev_img)
    with _archivio_fermo(repo, "rollback"):       # il costruttore degli indici scriverebbe nel volume che si rimette
        run([*compose_cmd(repo), "down"], check=False, env=env)
        guasti = _rollback_passi_fra_down_e_up(repo, cur, prev, prev_img, snap)
        permessi_servizi(repo)
        run([*compose_cmd(repo), "up", "-d"], check=False, env=env)
    healthy, why = health_gate(repo, env=env)
    fatto = {"event": "manual_rollback", "from": cur, "to": prev,
             "at": now_iso(), "with_data": bool(args.with_data)}
    if guasti:
        fatto["passi_falliti"] = [g.split(":", 1)[0] for g in guasti]
    st["history"].append(fatto)
    # Lo stato segue ciò che il .env dice DAVVERO: è il .env che leggono le unit, un riavvio
    # della macchina, un `up` a mano. Se «versione nel .env» è fallito lo stack gira alla
    # versione di prima solo finché nessuno lo rialza: scrivere `current = prev` sarebbe vero
    # adesso e falso al prossimo riavvio (rilettura di Sagoma, 06/12/2026).
    nel_env = norm_ver(current_version(repo)) == norm_ver(prev)
    if nel_env:
        st["current"] = prev
        st["previous"] = cur
        st["previous_images"] = cur_img
    state_save(repo, st)
    if guasti:
        # Lo stack è tornato su (o ci ha provato): ma un passo saltato, i DATI soprattutto, non
        # è un rollback riuscito, e va detto per nome, con ciò che resta da fare a mano.
        come = "lo stack è su" if healthy else f"lo stack NON è healthy ({why})"
        testo = _rollback_a_meta(repo, cur, prev, come, guasti, snap, nel_env)
        telegram_notify(repo, "🆘 vps1777: " + testo)
        die(testo, 2)
    if healthy:
        telegram_notify(repo, f"↩️ vps1777: rollback manuale a v{norm_ver(prev)} riuscito")
        ok(f"rollback a v{norm_ver(prev)} completato")
        return 0
    telegram_notify(repo, f"🆘 vps1777: rollback manuale a v{norm_ver(prev)} "
                          f"NON healthy ({why})")
    die(f"rollback applicato ma health-gate fallito: {why}", 2)
    return 2


# ─────────────────────────────── unit-installa: il «dopo un ripristino» ────────────────────
# 06/12/2026. Dopo un ripristino su una macchina nuova (clone, restore, up) non ci sono né la
# CLI in /usr/local/bin né le unit: tornavano solo se un `update` installava davvero una
# versione, e anche allora tre restavano spente. Questo comando le rimette, e NIENT'ALTRO: non
# tocca lo stack, il .env, lo stato, le immagini.
#
# Il disegno l'ha stretto Sagoma prima del codice, con una domanda sola: che cosa succede se lo
# lancia chi NON è nel caso per cui è costruito? Tre risposte, tutte qui sotto:
#   1. un SECONDO clone su una macchina viva porterebbe i timer di produzione su di sé: se le
#      unit installate nominano un altro repo ci si ferma, e si passa solo con un'opzione dal
#      nome esplicito;
#   2. RIPARA, non reimposta: installa le unit che mancano e accende solo quelle che ha
#      installato adesso. Una unit che c'era resta accesa o spenta com'era (un operatore può
#      averla spenta apposta), e una CLI che c'era non si sostituisce da sé;
#   3. ciò che si installa viene dall'albero di lavoro, fuori dalla catena che `update`
#      verifica: se quei file hanno modifiche non committate si rifiuta, e se il repo e lo stack
#      sono a versioni diverse lo si dice, con la strada pulita prima di quella sporca.

def _unit_rese(repo: Path) -> dict[str, bytes]:
    """Le unit del repo, già rese per questa installazione. `render_unit` rifiuta root (H55):
    succede qui, prima di ogni scrittura.

    In un clone git l'elenco è ciò che git TRACCIA in `systemd/`, non ciò che c'è nella
    cartella: un `vps1777-*.service` lasciato lì e ignorato da git non compare in `git status`
    e finirebbe installato come unit di sistema (rilettura di Sagoma)."""
    cartella = repo / "systemd"
    if (repo / ".git").exists():
        res = run(["git", "-C", str(repo), "ls-files", "--", "systemd"], check=False, capture=True)
        nomi = sorted(Path(r).name for r in (res.stdout or "").splitlines())
    else:
        nomi = sorted(f.name for f in cartella.glob("vps1777-*"))
    rese = {}
    for nome in nomi:
        unit = cartella / nome
        if nome.startswith("vps1777-") and unit.suffix in (".service", ".timer", ".path") and unit.is_file():
            rese[nome] = render_unit(unit.read_text(), repo).encode()
    return rese


def _da_accendere_file(repo: Path) -> Path:
    return repo / "var" / "unit-da-accendere.json"


def _da_accendere_in_sospeso(repo: Path) -> list[str]:
    """Le unit che un giro precedente di `unit-installa` ha installato e non è arrivato ad
    accendere (un sudo caduto a metà). Senza questo file il rilancio le troverebbe «già
    presenti» e non le accenderebbe: timer installati e spenti, e nessuno che lo dica."""
    try:
        dati = json.loads(_da_accendere_file(repo).read_text())
    except (OSError, json.JSONDecodeError):
        return []
    return [u for u in dati if isinstance(u, str)] if isinstance(dati, list) else []


def _git_testa_su_un_rilascio(repo: Path) -> bool:
    res = run(["git", "-C", str(repo), "describe", "--exact-match", "--tags", "HEAD"],
              check=False, capture=True)
    return res.returncode == 0 and (res.stdout or "").strip().startswith("v")


def _unit_presenti() -> dict[str, bytes]:
    presenti = {}
    for f in sorted(UNIT_DIR.glob("vps1777-*")):
        try:
            presenti[f.name] = f.read_bytes()
        except OSError:
            presenti[f.name] = b""
    return presenti


def _repo_delle_unit(presenti: dict[str, bytes]) -> set[str]:
    """I repo a cui puntano le unit installate (`Environment=VPS1777_HOME=…`)."""
    trovati = set()
    for testo in presenti.values():
        for riga in testo.decode("utf-8", "replace").splitlines():
            if riga.startswith("Environment=VPS1777_HOME="):
                trovati.add(riga.split("=", 2)[2].strip())
    return trovati


def _albero_modificato(repo: Path) -> str | None:
    """I file che questo comando installa hanno modifiche non committate? Torna l'elenco, o
    None. Si guardano SOLO quelli (la CLI e le unit): dopo un ripristino i compose rimessi dal
    backup risultano modificati, ed è normale. Senza git (un albero portato dagli installatori)
    non si può sapere: lo dice chi chiama."""
    if not (repo / ".git").exists():
        return None
    res = run(["git", "-C", str(repo), "status", "--porcelain", "--", "tools/vps1777.py", "systemd"],
              check=False, capture=True)
    return (res.stdout or "").strip() or None


def _sudo_pronto() -> None:
    """La CLI usa `sudo -n` ovunque. Qui c'è una persona su una macchina nuova, dove sudo
    chiede la password: la si chiede UNA volta, e solo se c'è un terminale. Senza terminale e
    senza NOPASSWD ci si ferma prima di toccare qualcosa.

    La domanda a sudo è «posso lanciare QUESTO, senza password?» (`-l` non lo esegue), non
    «posso lanciare qualunque cosa»: l'operatore di un'installazione fatta da deploy.sh ha solo
    le regole ad argomenti vincolati di tools/sudoers-operatore.sh, e un `sudo -n true` a lui
    direbbe di no anche se tutto ciò che serve qui gli è concesso."""
    if run(["sudo", "-n", "-l", "systemctl", "daemon-reload"], check=False, capture=True).returncode == 0:
        return
    if not sys.stdin.isatty():
        die("serve sudo, e qui non c'è un terminale a cui chiedere la password: rilancia il "
            "comando da un terminale. Niente è stato toccato.")
    if subprocess.run(["sudo", "-v"], check=False).returncode != 0:
        die("sudo ha rifiutato: niente è stato toccato.")


def _unit_installa_guarda(repo: Path, args, presenti: dict[str, bytes]) -> None:
    """Tutto ciò che può fermare il comando, PRIMA di ogni scrittura."""
    di_chi = _repo_delle_unit(presenti)
    if presenti and not di_chi and not _da_accendere_in_sospeso(repo) and not args.sposta_da_altro_repo:
        die("su questa macchina ci sono già unit vps1777-* ma nessuna dice a quale cartella "
            f"appartiene (manca VPS1777_HOME): non so se sono di questa ({repo}). Niente è "
            "stato toccato.\n  Se sono di un'installazione che non c'è più: --sposta-da-altro-repo")
    altrove = sorted(r for r in di_chi if Path(r).resolve() != repo.resolve())
    if altrove and not args.sposta_da_altro_repo:
        die("le unit di questa macchina appartengono a un'altra installazione: "
            f"{', '.join(altrove)} (qui sei in {repo}).\n"
            "  Installarle da qui porterebbe su QUESTA cartella i timer di quella (backup, "
            "controllo degli aggiornamenti, auto-update) e la CLI. Niente è stato toccato.\n"
            "  Se è davvero ciò che vuoi (l'altra cartella non esiste più): "
            "--sposta-da-altro-repo")
    sporco = _albero_modificato(repo)
    if sporco:
        die("i file che installerei hanno modifiche non committate:\n"
            + "\n".join("    " + r for r in sporco.splitlines())
            + "\n  Finirebbero in /usr/local/bin e nelle unit senza passare dalla catena che "
            "`vps1777 update` verifica. Rimettili com'erano (git checkout -- tools/vps1777.py "
            "systemd) e rilancia. Niente è stato toccato.")
    _unit_installa_dubbi(repo, args)


def _unit_installa_dubbi(repo: Path, args) -> None:
    """I casi che non fermano ma chiedono conferma, sempre prima di ogni scrittura."""
    del_repo = norm_ver((repo / "VERSION").read_text().strip()) if (repo / "VERSION").is_file() else "?"
    in_esercizio = norm_ver(current_version(repo))
    # Tre modi in cui ciò che sto per installare può non essere ciò che un rilascio contiene.
    # Nessuno ferma (chi è qui ha bisogno della CLI), ma ognuno si dice e chiede conferma.
    dubbi = []
    if not (repo / ".git").exists():
        dubbi.append("questa cartella non è un clone git: non c'è niente che dica se la CLI e "
                     "le unit sono quelle pubblicate")
    elif not _git_testa_su_un_rilascio(repo):
        dubbi.append("questa cartella non è ferma su un rilascio (la testa del repo può stare "
                     "davanti all'ultimo): installeresti una CLI che nessun rilascio contiene")
    if del_repo != in_esercizio:
        dubbi.append(f"la cartella è alla v{del_repo}, lo stack dichiara la v{in_esercizio}: la "
                     f"CLI e le unit installate sarebbero quelle della v{del_repo}")
    if not dubbi:
        return
    for d in dubbi:
        warn(d)
    warn(f"La strada pulita: git checkout v{in_esercizio} e rilanciare questo comando; "
         "oppure proseguire e fare subito `vps1777 update`.")
    if args.yes:
        return
    if not _conferma(f"Installo la CLI e le unit di questa cartella (v{del_repo})?"):
        die("annullato: niente è stato toccato", voluta=True)


def _unit_installa_scrivi(repo: Path, args, rese: dict[str, bytes],
                          presenti: dict[str, bytes], fatto: list[str]) -> None:
    """Le scritture. `fatto` si riempie man mano: se un sudo fallisce a metà (la sua cache è
    scaduta), chi chiama sa dire che cosa è già stato fatto."""
    sorgente = repo / "tools" / "vps1777.py"
    cli = Path(INSTALLED_CLI)
    manca = not cli.is_file()
    diversa = not manca and cli.read_bytes() != sorgente.read_bytes()
    if manca or (diversa and args.sostituisci_cli):
        sudo(["install", "-m", "755", str(sorgente), INSTALLED_CLI])
        fatto.append(f"CLI installata in {INSTALLED_CLI}" if manca else
                     f"CLI in {INSTALLED_CLI} sostituita con quella di questa cartella")
    elif diversa:
        warn(f"in {INSTALLED_CLI} c'è già una CLI diversa da quella di questa cartella: la "
             "lascio (per sostituirla: --sostituisci-cli)")
    nuove: list[str] = []
    cambiate: list[str] = []
    # Che cosa andrà acceso si scrive PRIMA della prima installazione e si toglie solo dopo
    # l'accensione riuscita: se un sudo cade in mezzo (dopo le installazioni, su daemon-reload
    # o su enable), al rilancio le unit sono «già presenti» e senza questa memoria nessuno le
    # accenderebbe più (rilettura di Sagoma).
    volute = unit_da_accendere(repo)
    sospese = sorted(set(_da_accendere_in_sospeso(repo))
                     | {u for u in volute if u in rese and u not in presenti})
    if sospese:
        _da_accendere_file(repo).parent.mkdir(mode=0o700, exist_ok=True)
        _da_accendere_file(repo).write_text(json.dumps(sospese))
    for nome, testo in rese.items():
        if presenti.get(nome) == testo:
            continue
        tmp = repo / "var" / f".{nome}.rendered"
        tmp.parent.mkdir(mode=0o700, exist_ok=True)
        tmp.write_bytes(testo)
        try:
            sudo(["install", "-m", "644", str(tmp), str(UNIT_DIR / nome)])
        finally:
            tmp.unlink(missing_ok=True)
        (cambiate if nome in presenti else nuove).append(nome)
        fatto.append(f"unit {nome} {'aggiornata' if nome in presenti else 'installata'}")
    if nuove or cambiate:
        sudo(["systemctl", "daemon-reload"])
        fatto.append("systemd ricaricato")
    cartelle_coda_ingest(repo)
    accendi = volute if args.accendi_tutte else [u for u in volute if u in sospese]
    if accendi:
        sudo(["systemctl", "enable", "--now", *accendi])
        fatto.append("accese: " + ", ".join(accendi))
    _da_accendere_file(repo).unlink(missing_ok=True)
    lasciate = [u for u in volute if u not in accendi]
    if lasciate:
        log("c'erano già e restano accese o spente com'erano: " + ", ".join(lasciate)
            + " (per accenderle tutte: --accendi-tutte)")


def cmd_unit_installa(repo: Path, args) -> int:
    """`vps1777 unit-installa`: rimette la CLI e le unit systemd dopo un ripristino su una
    macchina nuova. Ripara, non reimposta: vedi il commento qui sopra."""
    _lock = _lock_o_riprova_dopo(repo, "update/rollback già in corso (lock attivo)")   # tenuto finché il comando gira
    rese = _unit_rese(repo)
    if not rese:
        die(f"in {repo / 'systemd'} non ci sono unit vps1777-*: non è la cartella del prodotto?")
    presenti = _unit_presenti()
    _unit_installa_guarda(repo, args, presenti)
    _sudo_pronto()
    fatto: list[str] = []
    try:
        _unit_installa_scrivi(repo, args, rese, presenti, fatto)
    except subprocess.CalledProcessError as exc:
        die("un comando con sudo è fallito a metà (" + " ".join(str(x) for x in exc.cmd[:4])
            + " …): forse la password di sudo è scaduta.\n  Già fatto: "
            + ("; ".join(fatto) if fatto else "niente")
            + ".\n  Rilancia il comando: riprende da dove si è fermato.")
    if fatto:
        ok("; ".join(fatto))
    else:
        ok("CLI e unit erano già a posto: niente da fare")
    if not (repo / "tools" / "age-recipients.txt").is_file() and "backup" in enabled_features(repo):
        warn("manca tools/age-recipients.txt: il backup è dichiarato ma non armato, e `vps1777 "
             "update` si fermerà al passo del backup. Rimetti la chiave pubblica "
             "(docs/BACKUP-RESTORE.md)")
    log("questo comando NON rimette fail2ban e unattended-upgrades: li installa setup.sh, "
        "qui vanno rimessi a mano (docs/BACKUP-RESTORE.md, «Disaster recovery»)")
    return 0


def _status_dell_ultimo_check(repo: Path) -> dict:
    """Ciò che l'ultimo check ha scritto per la pagina (`update_status.json`); {} se il file
    manca o non è JSON."""
    return scambio_json(repo, "update_status.json")


def _status_stampa(data: dict, st: dict, probe: bool) -> None:
    """Lo stato in righe per una persona: versioni, ultimo check, canale firmato, update in
    corso e, con `--probe`, i servizi e la salute profonda."""
    print(f"versione corrente : {data['current']}")
    print(f"precedente        : {data['previous'] or '-'}")
    print(f"latest nota       : {data['latest_known'] or '?'}")
    print(f"ultimo check      : {data['last_check'] or 'mai'}")
    if data["check_error"]:
        print(f"errore check      : {_redigi(str(data['check_error']))}")
    canale = st.get("canale") or {}
    if canale.get("esito") == "fermo":
        print(f"⚠ canale firmato  : FERMO dal {canale.get('quando', '?')}: {_redigi(str(canale.get('motivo', '')))}")
    elif canale.get("esito") == "ok":
        print(f"canale firmato    : valido fino al {canale.get('scade_il', '?')} (visto il {canale.get('quando', '?')})")
    if data["update_in_progress"]:
        print(f"⚠ update in corso : {_redigi(str(data['update_in_progress']))}")
    if probe:
        for name, s in data.get("services", {}).items():
            print(f"  {name:<14} {s['state']:<10} {s['health']}")
        print(f"deep health       : {'ok' if data['deep_health'] else 'FAIL'}")


def cmd_status(repo: Path, args) -> int:
    st = state_load(repo)
    cur = current_version(repo)
    status = _status_dell_ultimo_check(repo)
    data = {
        "current": cur,
        "previous": st.get("previous"),
        "latest_known": status.get("latest"),
        "last_check": st.get("last_check"),
        "check_error": status.get("error"),
        "update_in_progress": st.get("update_in_progress"),
        "channel": release_channel(repo),
    }
    if args.probe:
        services = compose_ps(repo)
        data["services"] = {
            s.get("Service", s.get("Name", "?")): {
                "state": s.get("State"), "health": s.get("Health", "") or "-"}
            for s in services}
        data["deep_health"] = deep_health_ok(repo)
    if args.json:
        print(_redigi(json.dumps(data, indent=2)))
    else:
        _status_stampa(data, st, args.probe)
    return 0


def cmd_version(repo: Path, _args) -> int:
    cur = current_version(repo)
    bundle_ver = "?"
    vf = repo / "VERSION"
    if vf.is_file():
        bundle_ver = vf.read_text().strip()
    print(f"vps1777 CLI — tag deployato: {cur} (bundle: {bundle_ver})")
    try:
        attivi = immagini_attive(repo, cur)
    except RuntimeError:
        attivi = set(SERVICES)      # non si sa: si chiede a tutti, come prima
    for svc in SERVICES:
        if svc not in attivi:
            # un'immagine opzionale spenta (caddy-dns01): «n/d» direbbe «non so», e
            # invece lo sappiamo — non fa parte di questo stack.
            print(f"  {svc:<14} non attivo")
            continue
        res = run([*compose_cmd(repo), "exec", "-T", SERVIZIO_COMPOSE.get(svc, svc),
                   "printenv", "VPS1777_VERSION"], capture=True, check=False)
        ver = res.stdout.strip() if res.returncode == 0 else "n/d"
        drift = "" if ver in (norm_ver(cur), "n/d") else "  ← DRIFT"
        print(f"  {svc:<14} {ver}{drift}")
    return 0


def cmd_migrate(repo: Path, args) -> int:
    if args.pending or not args.run:
        pend = migrations_pending(repo)
        if not pend:
            ok("nessuna migrazione pendente")
        for d in pend:
            meta = json.loads((d / "migration.json").read_text())
            print(f"  {meta['id']}  ({meta.get('description', '')})")
        return 0
    cur = current_version(repo)
    images = {svc: image_ref(repo, svc, cur) for svc in SERVICES}
    lockf = staging_dir(repo, cur) / "bundle" / "images.lock"
    if lockf.is_file():
        images = json.loads(lockf.read_text())
    executed, _ = run_migrations(repo, images, cur)
    ok(f"{len(executed)} migrazioni applicate")
    return 0


def _bootstrap_bundle(args) -> Path:
    """La cartella del bundle estratto: quella passata con --bundle, o quella da cui gira lo script."""
    bundle = Path(args.bundle).resolve() if args.bundle else None
    if bundle is None:
        # auto-detect: lo script gira dal bundle estratto (tools/vps1777.py)
        candidate = Path(__file__).resolve().parent.parent
        if (candidate / "bundle-manifest.json").is_file():
            bundle = candidate
    if bundle is None or not (bundle / "bundle-manifest.json").is_file():
        die("bundle non trovato: passa --bundle <dir del bundle estratto>")
    return bundle


def _bootstrap_preflight(args, target: str) -> None:
    """Docker acceso e il sì di chi lancia (o --yes), prima di toccare qualcosa."""
    # preflight
    if run(["docker", "info"], check=False, capture=True).returncode != 0:
        die("docker non attivo")
    if not args.yes:
        if not _conferma(f"Converto questa installazione al canale update (v{target})?"):
            die("annullato", voluta=True)


def _bootstrap_dir_runtime(repo: Path) -> None:
    """Le cartelle di lavoro esistono e sono dell'operatore."""
    # Dir runtime di proprietà dell'operator: su un'installazione LEGACY,
    # onboarding/ è spesso root-owned (creata da Docker al primo bind-mount, il
    # vecchio installer non la pre-creava) → CLI e gateway (stesso uid) non
    # potrebbero scrivere update_status/pending/progress. Le creiamo e ne
    # sistemiamo l'ownership all'uid del processo (l'operator). Verificato live
    # su una VPS reale: senza, check/update/pulsante falliscono con PermissionError.
    runtime_dirs = [repo / d for d in ("onboarding", "var", "backups", "releases")]
    for d in runtime_dirs:
        d.mkdir(exist_ok=True)
    sudo(["chown", "-hR", f"{os.getuid()}:{os.getgid()}", *[str(d) for d in runtime_dirs]])
    (repo / "var").chmod(0o700)


def _bootstrap_salva_legacy(repo: Path, pre: Path) -> None:
    """I compose di prima in `releases/pre-bootstrap`, il paracadute del cutover."""
    # salva i compose LEGACY per il rollback del bootstrap. Solo la PRIMA volta:
    # se pre-bootstrap esiste già (bootstrap precedente fallito e ri-tentato),
    # NON sovrascrivere — sync_managed_files ha già mutato i compose nel repo,
    # ri-salvarli catturerebbe la versione nuova e perderebbe il paracadute.
    if not pre.is_dir() or not any(pre.glob("compose*.yaml")):
        pre.mkdir(parents=True, exist_ok=True)
        for f in repo.glob("compose*.yaml"):
            shutil.copy2(f, pre / f.name)
    else:
        log("pre-bootstrap già presente (ri-tentativo): compose legacy preservati")


def _bootstrap_image_base(repo: Path, lockfile: dict) -> None:
    """`VPS1777_IMAGE_BASE` nel .env, dedotta dal lock, se manca."""
    envd = env_read(repo)
    if "VPS1777_IMAGE_BASE" not in envd:
        first_ref = next(iter(lockfile.values()))
        base = first_ref.split("/vps1777-", 1)[0]
        env_set(repo, "VPS1777_IMAGE_BASE", base)


def _bootstrap_ripristina(repo: Path, pre: Path, old_tag: str, target: str, why: str) -> None:
    """Il cutover non è sano: torna lo stack di prima, lo dice, ed esce con 2."""
    warn(f"cutover non healthy ({why}) → ripristino lo stack pre-bootstrap")
    run([*compose_cmd(repo), "down"], check=False)
    for f in pre.glob("compose*.yaml"):
        shutil.copy2(f, repo / f.name)
    versione_set(repo, old_tag, None)
    permessi_servizi(repo)
    run([*compose_cmd(repo), "up", "-d"], check=False,
        env=versione_env(old_tag, None))
    telegram_notify(repo, f"🆘 vps1777: bootstrap a v{target} fallito ({why}) "
                          "— ripristinato lo stack precedente")
    die(f"bootstrap fallito ({why}) — stack precedente ripristinato", 2)


def _bootstrap_baseline_migrazioni(repo: Path, target: str) -> None:
    """Le migrazioni del bundle d'arrivo entrano nel registro come già applicate."""
    # baseline migrazioni: le migrazioni incluse nel bundle target sono
    # considerate già riflesse nei dati (à la --fake-initial)
    reg = registry_read()
    known = {e["id"] for e in reg["applied"]}
    for d in sorted((repo / "migrations").iterdir()) if (repo / "migrations").is_dir() else []:
        if d.is_dir() and (d / "migration.json").is_file():
            meta = json.loads((d / "migration.json").read_text())
            if meta["id"] not in known:
                reg["applied"].append({
                    "id": meta["id"], "version": target, "applied_at": now_iso(),
                    "checksum": hashlib.sha256((d / "run.py").read_bytes()).hexdigest(),
                    "baseline": True})
    _registry_write(reg)


def cmd_bootstrap(repo: Path, args) -> int:
    """Cutover one-shot: installazione legacy (build locale) → modello pull."""
    _lock = _lock_o_riprova_dopo(repo, "update/bootstrap già in corso (lock attivo)")   # tenuto finché il comando gira
    st = state_load(repo)
    if st.get("current"):
        ok(f"già a regime (v{st['current']}) — bootstrap non necessario")
        return 0

    bundle = _bootstrap_bundle(args)
    target = norm_ver((bundle / "VERSION").read_text().strip())
    lockfile = json.loads((bundle / "images.lock").read_text())
    cur = current_version(repo)
    log(f"bootstrap: installazione legacy (tag '{cur}') → v{target} (pull)")

    _bootstrap_preflight(args, target)

    # rete di sicurezza: backup age completo pre-cutover
    backup_script = repo / "tools" / "backup.sh"
    if not backup_script.is_file():
        backup_script = bundle / "tools" / "backup.sh"
    # `--archivio`: il cutover è l'unico salto senza snapshot pre-update sotto,
    # quindi qui il livello archivio si scrive COMUNQUE, dovuto o no.
    run(["bash", str(backup_script), "--archivio"], cwd=repo)

    # install CLI + unit
    sudo(["install", "-m", "755", str(bundle / "tools" / "vps1777.py"), INSTALLED_CLI])
    _bootstrap_dir_runtime(repo)
    pre = repo / "releases" / "pre-bootstrap"
    old_tag = cur
    _bootstrap_salva_legacy(repo, pre)
    sync_managed_files(repo, bundle)
    install_systemd_units(repo, enable=True)
    _bootstrap_image_base(repo, lockfile)
    versione_set(repo, target, None)

    # pull (per tag, H22) + digest check; poi il pin acceso per `up`
    res = run([*compose_cmd(repo), "pull"], check=False, env=versione_env(target, None))
    if res.returncode != 0:
        die("pull fallito — nulla è stato fermato, lo stack legacy gira ancora")
    verify_digests(repo, lockfile, target, immagini_attive(repo, target))
    versione_set(repo, target, lockfile)
    env_new = versione_env(target, lockfile)

    # cutover: up ricrea i container dalle immagini ghcr; i volumi named
    # non vengono MAI rimossi/ricreati da `up` → zero perdita dati.
    permessi_servizi(repo)
    res = run([*compose_cmd(repo), "up", "-d"], check=False, env=env_new)
    healthy, why = health_gate(repo, env=env_new) if res.returncode == 0 else (False, "up fallito")
    if not healthy:
        _bootstrap_ripristina(repo, pre, old_tag, target, why)

    _bootstrap_baseline_migrazioni(repo, target)

    st.update({"current": target, "previous": None, "bootstrap": True})
    st["history"].append({"event": "bootstrap", "from": old_tag, "to": target,
                          "at": now_iso()})
    state_save(repo, st)
    telegram_notify(repo, f"🔁 vps1777: installazione migrata al canale update (v{target})")
    ok(f"bootstrap completato — installazione a regime su v{target}")
    log("le vecchie immagini :dev restano come paracadute fino al primo update riuscito")
    return 0


# ─────────────────────────────────────────── archive-ingest (via NotebookLM)

_ARCH_NAME_RE = re.compile(r"[^a-z0-9_-]+")


# ── indice-modello: il modello della ricerca per senso (26/09/2026) ──────────
# Fino alla 0.54.0 il modello si ESPORTAVA a mano sul PC con torch: chi scaricava il
# repo non aveva la ricerca ibrida se non rifacendo quel passo. Il repo del modello su
# Hugging Face ha un ONNX UFFICIALE (dal 08/09/2023): lo si scarica a revisione fissa e
# si verifica byte per byte. Il pooling che il grafo ufficiale non contiene lo fa
# `semantica.codifica` (archive-mcp). Contro il vecchio export è lo stesso spazio, non gli
# stessi byte: la misura sta in `semantica.IMPRONTE_EQUIVALENTI`. La scelta fra questo file e pubblicare il nostro export è del 26/09 (scelte
# `2026-09-26-vps1777-file-modello`): provenienza verificabile, niente da ospitare.
MODELLO_INDICE = {
    "nome": "intfloat/multilingual-e5-small",
    "revisione": "614241f622f53c4eeff9890bdc4f31cfecc418b3",
    "licenza": "MIT",
    # (nome nella cartella, percorso nel repo del modello, byte, sha256 LFS)
    "file": (
        ("model.onnx", "onnx/model.onnx", 470268510,
         "ca456c06b3a9505ddfd9131408916dd79290368331e7d76bb621f1cba6bc8665"),
        ("tokenizer.json", "onnx/tokenizer.json", 17082730,
         "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39"),
    ),
}
DIR_MODELLO_VOLUME = "/var/lib/archive/models/e5-small"


def _sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while blocco := f.read(1 << 20):
            h.update(blocco)
    return h.hexdigest()


def _file_modello_a_posto(p: Path, byte: int, sha: str) -> bool:
    return p.is_file() and p.stat().st_size == byte and _sha256_file(p) == sha


def scarica_modello(dest: Path, *, sostituisci: bool = False,
                    apri=urllib.request.urlopen) -> list[str]:
    """Scarica in `dest` i file del modello fissati in MODELLO_INDICE, verificando
    byte e sha256. Ritorna i nomi dei file scritti ([] = era già tutto a posto).

    🛡️ Si scrive su `<file>.parziale` e si rinomina solo a verifica passata: un file
    troncato o diverso non prende mai il posto di quello buono. E un file GIÀ
    presente ma diverso (un export fatto a mano) non si sovrascrive senza
    `sostituisci`: l'indice costruito con quello è legato alla sua impronta."""
    dest.mkdir(parents=True, exist_ok=True)
    nome_modello, rev = MODELLO_INDICE["nome"], MODELLO_INDICE["revisione"]
    diversi = [nome for nome, _, byte, sha in MODELLO_INDICE["file"]
               if (dest / nome).exists() and not _file_modello_a_posto(dest / nome, byte, sha)]
    if diversi and not sostituisci:
        die(f"in {dest} c'è già un modello DIVERSO da quello fissato ({', '.join(diversi)}): "
            "probabilmente un export fatto a mano. Un indice costruito con quel file è legato "
            "alla sua impronta. Lo sostituisco solo con --sostituisci: lo spazio è lo stesso "
            "se è l'export di prima della 0.55.0 (docs/RICERCA-IBRIDA.md), ma per ogni altro file "
            "il costruttore vedrà un'impronta diversa e per "
            "aggiornare quell'indice chiederà --ricostruisci.")
    scritti: list[str] = []
    for nome, sorgente, byte, sha in MODELLO_INDICE["file"]:
        finale = dest / nome
        if _file_modello_a_posto(finale, byte, sha):
            continue
        url = f"https://huggingface.co/{nome_modello}/resolve/{rev}/{sorgente}"
        parz = dest / f"{nome}.parziale"
        h, n = hashlib.sha256(), 0
        log(f"scarico {nome} ({byte / 1e6:.0f} MB) da {nome_modello}@{rev[:8]}")
        try:
            with apri(url, timeout=60) as r, open(parz, "wb") as f:
                while blocco := r.read(1 << 20):
                    n += len(blocco)
                    if n > byte:        # più dati dell'atteso: inutile scriverli per scoprirlo alla fine
                        raise OSError(f"ricevuti più di {byte} byte")
                    f.write(blocco)
                    h.update(blocco)
        except (OSError, urllib.error.URLError) as exc:
            parz.unlink(missing_ok=True)
            die(f"{nome}: download fallito ({exc}). Niente è stato sostituito; riprova.")
        if n != byte or h.hexdigest() != sha:
            parz.unlink(missing_ok=True)
            die(f"{nome}: arrivati {n} byte con sha256 {h.hexdigest()[:16]}…, attesi {byte} "
                f"e {sha[:16]}…: NON è il file fissato. Niente è stato sostituito.")
        os.chmod(parz, 0o644)
        os.replace(parz, finale)
        scritti.append(nome)
    return scritti


def cmd_indice_modello(repo: Path, args) -> int:
    """Mette al suo posto il modello della ricerca per senso, scaricato dal repo
    ufficiale a revisione fissa e verificato. Senza `--dest`: nel volume
    dell'archivio, dove lo legge archive-mcp. Con `--dest CARTELLA`: solo lì (sul
    PC, per costruire l'indice con `costruisci_indice.py --modello CARTELLA`)."""
    if args.dest:
        scritti = scarica_modello(Path(args.dest).expanduser(), sostituisci=args.sostituisci)
        ok(f"modello in {args.dest}: " + (f"scritti {', '.join(scritti)}" if scritti
                                           else "già a posto, niente da scaricare"))
        return 0
    import tempfile
    cc = compose_cmd(repo)
    presenti = run([*cc, "exec", "-T", "gateway", "sh", "-lc",
                    f"cd {DIR_MODELLO_VOLUME} 2>/dev/null && sha256sum model.onnx tokenizer.json"],
                   capture=True, check=False)
    sha_volume = {r.split()[1]: r.split()[0] for r in (presenti.stdout or "").splitlines()
                  if len(r.split()) == 2}
    attesi = {nome: sha for nome, _, _, sha in MODELLO_INDICE["file"]}
    if sha_volume == attesi:
        ok(f"modello già a posto in {DIR_MODELLO_VOLUME} ({MODELLO_INDICE['nome']}"
           f"@{MODELLO_INDICE['revisione'][:8]})")
        return 0
    if sha_volume and not args.sostituisci:
        die(f"in {DIR_MODELLO_VOLUME} c'è già un modello diverso da quello fissato "
            "(probabilmente un export fatto a mano, legato all'indice che c'è). Lo sostituisco "
            "solo con --sostituisci. Se è l'export di prima della 0.55.0 lo spazio è lo stesso e gli "
            "indici si aggiornano; altrimenti si cercano solo per parole, e chiedono --ricostruisci.")
    with tempfile.TemporaryDirectory(prefix="vps1777-modello-") as tmp:
        scarica_modello(Path(tmp))
        run([*cc, "exec", "-T", "gateway", "mkdir", "-p", DIR_MODELLO_VOLUME])
        for nome, *_ in MODELLO_INDICE["file"]:
            run([*cc, "cp", str(Path(tmp) / nome), f"gateway:{DIR_MODELLO_VOLUME}/{nome}"])
    # «verificato» si dice di ciò che sta NEL VOLUME: le impronte si rileggono lì dopo la copia
    # (prima si verificava solo il file scaricato, e la riga qui sotto lo dava per arrivato).
    dopo = run([*cc, "exec", "-T", "gateway", "sh", "-lc",
                f"cd {DIR_MODELLO_VOLUME} && sha256sum model.onnx tokenizer.json"],
               capture=True, check=False)
    nel_volume = {r.split()[1]: r.split()[0] for r in (dopo.stdout or "").splitlines()
                  if len(r.split()) == 2}
    if nel_volume != attesi:
        die(f"il modello copiato in {DIR_MODELLO_VOLUME} non ha le impronte attese "
            f"({sorted(n for n in attesi if nel_volume.get(n) != attesi[n])}): copia non riuscita, riprova.")
    if sha_volume:
        # un modello era già lì e archive-mcp potrebbe averlo in memoria: lo si riavvia
        # perché la prossima domanda usi il file nuovo, non la sessione vecchia.
        run([*cc, "restart", "archive-mcp"])
        log("archive-mcp riavviato: aveva in memoria il modello di prima")
    ok(f"modello in {DIR_MODELLO_VOLUME}: {MODELLO_INDICE['nome']}@{MODELLO_INDICE['revisione'][:8]} "
       "(verificato). Ora serve l'indice: docs/RICERCA-IBRIDA.md, «Attivare la ricerca per senso».")
    return 0


# ── indice-notturno: l'aggiornamento automatico dell'indice (26/09/2026) ──────
# Scelta di Neo (scelte `2026-09-26-vps1777-gradino3`): il job gira SULLA VPS, di notte.
# Le guardie stanno nel servizio compose `indice-notturno` (mem_limit, una CPU, nessuna
# rete) e qui: si aggiornano SOLO gli indici che esistono già, e solo se il DB è più
# recente del suo indice. Una prima costruzione non parte mai da sola — sulla VPS, con
# una CPU, sarebbero giorni: si fa sul PC (`tools/indice_semantico.py aggiorna`).
TIMER_INDICE = "vps1777-indice-notturno.timer"


def _indici_da_aggiornare(righe: list[str], tutti: bool) -> list[tuple[str, str]]:
    """Da righe `<mtime-db> <mtime-vec> <nome>` ai DB da aggiornare: (nome, perché).
    Logica pura: il lavoro di guardare i file lo fa il gateway."""
    out: list[tuple[str, str]] = []
    for r in righe:
        parti = r.split()
        if len(parti) != 3:
            continue
        m_db, m_vec, nome = parti
        if not m_db.isdigit():
            continue                                  # un indice senza il suo DB: non tocca a noi
        if tutti or int(m_db) > int(m_vec):
            out.append((nome, "richiesto" if tutti and int(m_db) <= int(m_vec)
                        else "il DB è più recente del suo indice"))
    return out


# quanto l'aggiornamento notturno aspetta, per ogni DB, che l'archivio si liberi (sec.)
ATTESA_INDICE_S = 2 * 3600
# quanto dura al più il giro degli indici, attese comprese. La unit muore a 6 ore: l'ora che resta è
# per la mappa dei temi e per finire l'ultimo lotto. Prima non c'era: un DB grande veniva ucciso.
GIRO_INDICE_S = 5 * 3600
# Con ARCHIVE_INDICE_DI_GIORNO il giro va avanti anche di giorno, finché c'è una coda. Ventuno ore: partito al
# più tardi alle 04:00, con l'ora della mappa e la mezz'ora di margine del costruttore finisce per le 02:30, un'ora
# prima del timer dopo. Un timer che scatta su una unit ancora viva salta quella notte.
GIRO_INDICE_DI_GIORNO_S = 21 * 3600
# Un giro avviato a un'altra ora (a mano, o dopo un riavvio) si ferma alla stessa ora degli altri. Prima durava
# comunque ventuno ore: il 28/12/2026, partito alle 11:45, era vivo quando è scattato il timer, è finito alle 8:46, e
# la coda sarebbe rimasta ferma fino alla notte dopo.
FINE_GIRO_DI_GIORNO_ORA = 1         # le 01:00 di casa della macchina: ventuno ore dopo le 04:00
GIRO_INDICE_MINIMO_S = 3600         # partito poco prima: un'ora ci sta, e finisce ancora prima del timer
INDICE_DI_GIORNO = "ARCHIVE_INDICE_DI_GIORNO"
CEDE_DOPO_S = 5.0              # ogni quanto il costruttore guarda se qualcuno aspetta l'archivio
TRATTO_MINIMO_S = 300          # sotto, il costruttore passerebbe il tempo ad aprire e a contare
COSTRUTTORE_A_META = 3         # l'esito di `costruisci_indice.py --secondi` quando il tempo finisce
COSTRUTTORE_DA_RIFARE = 4      # ciò che c'è non si può riprendere: serve --ricostruisci
COSTRUTTORE_SCADUTO = 124      # non ha rispettato la sua scadenza: l'abbiamo fermato noi
COSTRUTTORE_HA_CEDUTO = -1     # fermato da noi perché un altro lavoro aspettava l'archivio (non è un esito suo)
# Un nome fisso: Docker non ne lascia girare due, e si sa chi fermare. Senza, allo scadere del tempo
# moriva solo il client di `docker compose run`, e il costruttore restava vivo col lucchetto libero:
# due sullo stesso `.parziale`, e il più vecchio, finendo, avrebbe pubblicato quello del nuovo.
CONTENITORE_INDICE = "vps1777-indice-notturno"


# ── la coda degli indici da costruire, e gli esiti (22/12/2026) ─────────────────
# Il giro aggiorna da sé gli indici che esistono; una PRIMA costruzione si chiede, un file per DB
# in onboarding/indice_coda/, e si fa a tratti, una notte dopo l'altra. Accanto alla coda dei
# caricamenti e non nel volume: la scrive la CLI (domani la pagina), e la leggono in due.
# In onboarding/indice_esiti/ sta che cosa è SUCCESSO l'ultima volta a ogni DB, non uno stato da
# tenere aggiornato: un `.parziale` di mesi fa direbbe «al 40%» per sempre.
INDICE_CODA = "indice_coda"
INDICE_ESITI = "indice_esiti"
_COSTRUTTORE_ESITI = {0: "pronto", COSTRUTTORE_A_META: "a metà", 2: "rifiutato",
                      COSTRUTTORE_DA_RIFARE: "da rifare", COSTRUTTORE_SCADUTO: "scaduto",
                      COSTRUTTORE_HA_CEDUTO: "a metà",
                      137: "ucciso"}
# Gira nel gateway, che ha il volume e sa leggere il ruolo: una riga JSON per DB.
_SONDA_DB = """
import json
from pathlib import Path
from app import archive_indexer as ai
for p in sorted(Path("/var/lib/archive/db").glob("*.db")):
    if p.name.endswith(".vec.db"):
        continue
    try:
        ruolo = ai.get_meta(p, "ruolo")
    except Exception:
        ruolo = ""
    print(json.dumps({"db": p.stem, "byte": p.stat().st_size, "ruolo": ruolo}))
"""


# La data di una richiesta `--senza-riuso` diventa un argomento del costruttore, e la coda la scrive anche il gateway.
_DATA_RICHIESTA_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")


def _scrivi_voce(repo: Path, sotto: str, nome: str, dati: dict) -> None:
    """Una voce di una coda o un esito. 0640: ci sono nomi di DB del proprietario, non per ogni utente dell'host."""
    scambio_scrivi(repo, f"{nome}.json", json.dumps(dati, ensure_ascii=False, indent=2) + "\n", sotto, modo=0o640)


def _intero(v: object) -> int:
    """Un conto letto da un file che scrive anche il gateway: ciò che non è un intero positivo vale zero."""
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 < v < 1_000_000 else 0


def _coda_indici(repo: Path) -> dict[str, dict]:
    """{DB: la sua voce}. Ciò che si legge si rivalida: la cartella la scrive anche il gateway, che è
    esposto su Internet."""
    voci = {}
    for f in scambio_elenca(repo, INDICE_CODA):
        nome, d = f.removesuffix(".json"), {}
        if f.endswith(".json") and INGEST_DB_RE.fullmatch(nome):
            d = scambio_json(repo, f, INDICE_CODA)
        if d.get("db") == nome and (d.get("senza_riuso") is not True or _DATA_RICHIESTA_RE.fullmatch(str(d.get("quando")))):
            voci[nome] = d
        else:
            warn(f"coda degli indici: {_una_riga(f)} non è una voce valida, la salto")
    return voci


def _db_del_volume(cc: list[str]) -> dict[str, dict]:
    r = run([*cc, "exec", "-T", "gateway", "python", "-c", _SONDA_DB], capture=True, check=False)
    if r.returncode != 0:
        die("non ho potuto elencare i DB dell'archivio (il gateway risponde?)")
    return {d["db"]: d for d in (json.loads(x) for x in (r.stdout or "").splitlines() if x.startswith("{"))}


def _in_ordine(voci: dict[str, dict], volume: dict[str, dict]) -> list[str]:
    """Prima i primari, poi gli altri; dentro ogni gruppo dal più piccolo: il primo indice pronto
    arriva prima, e un DB grande non tiene fermi quelli di una notte sola."""
    return sorted(voci, key=lambda n: (volume[n]["ruolo"] != "primario", volume[n]["byte"], n))


def _segna_esito_indice(repo: Path, nome: str, codice: int, dati: dict, motivo: str) -> dict:
    """Che cosa è successo a questo DB, con quante volte di fila è andata male."""
    bene = codice in (0, COSTRUTTORE_A_META, COSTRUTTORE_HA_CEDUTO)
    fallite = 0 if bene else _intero(scambio_json(repo, f"{nome}.json", INDICE_ESITI).get("fallite_di_fila")) + 1
    esito = {"db": nome, "quando": now_iso(), "esito": _COSTRUTTORE_ESITI.get(codice, "fallito"),
             "messaggi": dati.get("messaggi"), "su": dati.get("indicizzabili"),
             "vettori": dati.get("vettori"), "aggiunti": dati.get("vettori_aggiunti"),
             "riusati": dati.get("vettori_riusati"),
             "fallite_di_fila": fallite, "motivo": "" if bene else motivo[:300],
             # ciò che il costruttore ha da dire anche quando finisce bene: un altro indice che non torna, per esempio
             "avvisi": [str(n)[:400] for n in dati.get("note") or []][:10]}
    if "eliminato o sostituito durante la costruzione" in motivo:
        return esito            # parla di un DB che non c'è più: lo erediterebbe quello nuovo
    try:
        _scrivi_voce(repo, INDICE_ESITI, nome, esito)
    except OSError as exc:          # l'esito serve a chi guarda: non ferma il lavoro
        warn(f"esito dell'indice di {nome} non scritto: {exc}")
    return esito


def _ferma_costruttore() -> None:
    """Ferma il costruttore, se ce n'è uno vivo. Chi lo chiama ha il lucchetto dell'archivio, quindi
    un altro costruttore è per forza rimasto da un giro finito male. Fermarlo non perde niente: ogni
    lotto scritto resta, e il prossimo tratto riprende."""
    run(["docker", "stop", "-t", "30", CONTENITORE_INDICE], capture=True, check=False)
    run(["docker", "rm", "-f", CONTENITORE_INDICE], capture=True, check=False)


def _qualcuno_aspetta(repo: Path) -> bool:
    """Un altro lavoro aspetta il lucchetto dell'archivio? Chi aspetta tiene il turno (`lucchetto_archivio`)."""
    with open(repo / "var" / ARCHIVIO_TURNO, "a") as turno:
        try:
            fcntl.flock(turno, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


@contextlib.contextmanager
def _cedendo_il_posto(repo: Path):
    """Mentre il costruttore lavora, guarda se qualcuno aspetta l'archivio: se sì lo ferma, e l'evento lo dice.

    Una costruzione può durare un giorno intero, e un caricamento non deve aspettarla. Fermarla non perde niente:
    ogni lotto scritto resta. Il lucchetto si libera quando il costruttore è uscito, non prima."""
    ceduto, basta = threading.Event(), threading.Event()

    def guarda() -> None:
        while not basta.wait(CEDE_DOPO_S):
            try:
                if _qualcuno_aspetta(repo):
                    ceduto.set()
                    _ferma_costruttore()    # e si riguarda: il contenitore può non essere ancora nato
            except OSError as exc:          # non poter guardare adesso non è un motivo per smettere di guardare
                warn(f"non riesco a guardare chi aspetta l'archivio: {exc}")

    t = threading.Thread(target=guarda, daemon=True)
    t.start()
    try:
        yield ceduto
    finally:
        basta.set()
        t.join()


def _lancia_costruttore(repo: Path, cc: list[str], nome: str, fine: float, *altro: str) -> tuple[int, dict]:
    """Un tratto del costruttore su UN DB, col lucchetto in mano, entro `fine` (time.monotonic).
    Rende (codice, esito). ArchivioOccupato se il lucchetto non si libera in tempo.

    Il lucchetto dell'archivio sta attorno al SINGOLO DB: mentre il costruttore legge <db>.db
    l'ingest non ci scrive, e i due tetti (1300m + 2g) non si sommano. Se la coda
    d'indicizzazione lo tiene, si aspetta il suo turno (lo lancia il timer: aspettare va bene), ma
    non più di ATTESA_INDICE_S e non oltre la fine del giro. Oltre il tetto si lascia la notte: i DB
    rimasti restano «più recenti del loro indice», o in coda, e li prende il prossimo giro.
    """
    attesa = min(ATTESA_INDICE_S, max(0.0, fine - time.monotonic()))
    with lucchetto_archivio(repo, "indice-notturno", attesa_max=attesa):
        _ferma_costruttore()
        secondi = max(TRATTO_MINIMO_S, int(fine - time.monotonic()))
        try:
            with _cedendo_il_posto(repo) as ceduto:
                r = run([*cc, "--profile", "indice", "run", "--rm", "-T", "--name", CONTENITORE_INDICE,
                         "indice-notturno", "--db", f"/var/lib/archive/db/{nome}.db", "--modello",
                         DIR_MODELLO_VOLUME, "--thread", "1", "--sotto-lotto", "4", "--secondi",
                         str(secondi), "--json", *altro],
                        check=False, capture=True, timeout=secondi + 1800)
        except subprocess.TimeoutExpired:
            _ferma_costruttore()
            return COSTRUTTORE_SCADUTO, _segna_esito_indice(
                repo, nome, COSTRUTTORE_SCADUTO, {}, f"fermato: non si è fermato da sé dopo {secondi} s")
    if ceduto.is_set() and r.returncode not in (0, COSTRUTTORE_A_META, 2, COSTRUTTORE_DA_RIFARE):
        return COSTRUTTORE_HA_CEDUTO, _segna_esito_indice(repo, nome, COSTRUTTORE_HA_CEDUTO, {}, "")
    dati: dict = {}
    if r.returncode in (0, COSTRUTTORE_A_META) and "{" in (r.stdout or ""):
        try:
            dati = json.JSONDecoder().raw_decode(r.stdout[r.stdout.index("{"):])[0]
        except ValueError:
            dati = {}
    # la telemetria di onnxruntime scrive un avviso a ogni avvio: non è un esito, e
    # finiva nel riassunto (e nelle notifiche di OnFailure)
    righe = [x.strip() for x in (r.stderr or "").splitlines() if x.strip() and "onnxruntime" not in x]
    return r.returncode, _segna_esito_indice(repo, nome, r.returncode, dati, " ".join(righe[-4:]))


def _un_tratto(repo: Path, cc: list[str], nome: str, fine: float, *altro: str) -> tuple[int, dict]:
    """Un tratto, ripreso ogni volta che ha ceduto il posto. Riprendere vuol dire senza `--ricostruisci`: ripassato,
    butterebbe ciò che il tratto aveva già scritto."""
    while True:
        codice, esito = _lancia_costruttore(repo, cc, nome, fine, *altro)
        if codice != COSTRUTTORE_HA_CEDUTO or fine - time.monotonic() < TRATTO_MINIMO_S:
            return codice, esito
        _racconta_indice(nome, codice, esito)
        altro = tuple(a for a in altro if a != "--ricostruisci")


def _racconta_indice(nome: str, codice: int, esito: dict) -> int:
    """Una riga per il registro, più gli avvisi. Rende 1 se è un guasto del job."""
    for avviso in esito.get("avvisi") or []:
        warn(f"{nome}: {avviso}")
    if codice == 0:
        copiati = f", di cui {esito['riusati']} copiati da testi uguali" if esito.get("riusati") else ""
        ok(f"{nome}: indice pronto, {esito['messaggi']} messaggi e {esito['vettori']} vettori "
           f"({esito['aggiunti']} nuovi{copiati})")
        return 0
    if codice == COSTRUTTORE_A_META:
        log(f"{nome}: a metà, {esito['messaggi']} messaggi su {esito['su']}. Il prossimo giro riprende "
            "da qui; fino ad allora l'indice servito resta quello di prima, se c'è")
        return 0
    if codice == COSTRUTTORE_HA_CEDUTO:
        log(f"{nome}: fermato a metà, un altro lavoro aspettava l'archivio. Riprende da qui dopo di lui")
        return 0
    if codice in (2, COSTRUTTORE_DA_RIFARE):
        # rifiuto parlante del costruttore: non è un guasto del job
        cura = f" Per rifarlo: vps1777 indice-notturno --accoda {nome}" if codice == COSTRUTTORE_DA_RIFARE else ""
        warn(f"{nome}: il costruttore rifiuta — {esito['motivo']}{cura}")
        return 0
    if codice == 137:
        warn(f"{nome}: ucciso dal tetto di memoria del job (1300m): l'indice servito "
             "resta quello di prima, il lavoro fatto è nel .parziale")
    else:
        warn(f"{nome}: fallito (esito {codice}) — {esito['motivo']}")
    return 1


def _un_tratto_di_coda(repo: Path, cc: list[str], nome: str, fine: float, voce: dict) -> int:
    """Un tratto di costruzione per un DB in coda. La voce esce dalla coda solo a indice pronto.

    Si prova sempre a riprendere. `--ricostruisci` butta il lavoro fatto: si passa solo quando il
    costruttore dice che non si può riprendere (un altro metro, senza registro, rovinato), e nello
    stesso giro. Passato ogni notte, la costruzione non finirebbe mai; passato dopo un rifiuto
    qualunque (il modello guasto, per esempio) butterebbe lavoro buono.

    Una voce `--senza-riuso` riparte da zero una volta sola anche lei, ma se l'ha già fatto lo legge il
    costruttore nel suo file, dalla data della richiesta: ricordarlo qui vorrebbe dire poter sbagliare, e
    riprendere proprio i vettori di cui il proprietario non si fida.
    """
    come = ["--tutto"]
    if voce.get("senza_riuso") is True:
        come += ["--senza-riuso", "--da-zero-per", voce["quando"]]
    codice, esito = _un_tratto(repo, cc, nome, fine, *come)
    if codice == COSTRUTTORE_DA_RIFARE and fine - time.monotonic() >= TRATTO_MINIMO_S:
        log(f"{nome}: ciò che c'è non si può riprendere ({esito['motivo'][:160]}): ricomincio da zero")
        codice, esito = _un_tratto(repo, cc, nome, fine, *come, "--ricostruisci")
    if codice == 0:
        # un giro dura fino a 21 ore: la voce di adesso può essere una richiesta nuova, arrivata mentre si lavorava
        if _coda_indici(repo).get(nome, voce) == voce:
            scambio_togli(repo, f"{nome}.json", INDICE_CODA)
        else:
            log(f"{nome}: intanto è arrivata una richiesta nuova, resta in coda per il prossimo giro")
    return _racconta_indice(nome, codice, esito)


def _gestisci_coda_indici(repo: Path, cc: list[str], args) -> int:
    """`--accoda`, `--togli`, `--coda`: scrivono e leggono la coda, non costruiscono niente."""
    if args.senza_riuso and not args.accoda:
        die("--senza-riuso vale solo insieme a --accoda")
    for nome in args.togli or []:
        if not INGEST_DB_RE.fullmatch(nome) or f"{nome}.json" not in scambio_elenca(repo, INDICE_CODA):
            die(f"{nome} non è in coda")
        scambio_togli(repo, f"{nome}.json", INDICE_CODA)
        ok(f"{nome}: fuori dalla coda. Il lavoro già fatto, se c'è, resta: riaccodandolo riprende")
    volume = _db_del_volume(cc)
    for nome in args.accoda or []:
        if nome not in volume or not INGEST_DB_RE.fullmatch(nome):
            die(f"{nome}: non c'è un DB con questo nome nell'archivio")
        c_e = _coda_indici(repo).get(nome)
        # chi è già in coda resta com'è; ma una richiesta di rifare da zero vale più di una di costruire
        if c_e is None or (args.senza_riuso and c_e.get("senza_riuso") is not True):
            _scrivi_voce(repo, INDICE_CODA, nome, {"db": nome, "chi": "cli", "quando": now_iso(),
                                                   **({"senza_riuso": True} if args.senza_riuso else {})})
        ok(f"{nome}: in coda" + (", da zero e senza copiare vettori dagli altri indici" if args.senza_riuso else ""))
    voci = {n: v for n, v in _coda_indici(repo).items() if n in volume}
    for nome in _in_ordine(voci, volume):
        e = scambio_json(repo, f"{nome}.json", INDICE_ESITI)
        come = f"{e['esito']} il {e['quando']}" if e.get("esito") and e.get("quando") else "mai lavorato"
        quanto = f", {e['messaggi']} messaggi su {e['su']}" if e.get("su") else ""
        print(f"  {nome}: {come}{quanto}{' (da zero, senza riuso)' if voci[nome].get('senza_riuso') is True else ''}")
    log(f"{len(voci)} DB in coda: li costruisce, a tratti, il giro notturno (`--abilita` accende il timer)"
        if voci else "la coda degli indici è vuota")
    return 0


def _coda_da_lavorare(repo: Path, cc: list[str]) -> dict[str, dict]:
    """Le voci della coda nell'ordine in cui si lavorano. Un DB che non c'è più esce dalla coda."""
    voci = _coda_indici(repo)
    esiti = [f for f in scambio_elenca(repo, INDICE_ESITI) if f.endswith(".json")]
    if not voci and not esiti:
        return {}
    volume = _db_del_volume(cc)
    if not volume:              # un elenco vuoto non prova che i DB siano spariti: non si butta niente
        return {}
    for f in esiti:
        if f.removesuffix(".json") not in volume:
            scambio_togli(repo, f, INDICE_ESITI)    # un DB nuovo con lo stesso nome non ne eredita l'esito
    for nome in [n for n in voci if n not in volume]:
        scambio_togli(repo, f"{nome}.json", INDICE_CODA)
        voci.pop(nome)
        log(f"{nome}: non è più nell'archivio, lo tolgo dalla coda degli indici")
    return {n: voci[n] for n in _in_ordine(voci, volume)}


def _impostazioni_del_notturno(repo: Path, args) -> bool:
    """`--abilita`, `--disabilita`, `--di-giorno`: cambiano come lavora il giro, non lo lanciano. Vero se ce n'era una."""
    if args.di_giorno:
        env_set(repo, INDICE_DI_GIORNO, "true" if args.di_giorno == "si" else "false")
        ok("gli indici in coda si costruiscono anche di giorno, dal prossimo giro" if args.di_giorno == "si"
           else "gli indici in coda si costruiscono solo nelle 5 ore della notte, dal prossimo giro")
    if args.abilita or args.disabilita:
        verbo = "enable" if args.abilita else "disable"
        sudo(["systemctl", verbo, "--now", TIMER_INDICE])
        ok(f"{TIMER_INDICE}: {'acceso' if args.abilita else 'spento'}")
    return bool(args.di_giorno or args.abilita or args.disabilita)


def _quanto_dura_il_giro(repo: Path, coda: dict) -> int:
    """Cinque ore. Se c'è una coda e il proprietario ha detto «anche di giorno», fino alle 01:00 (ventuno ore, partendo
    dal timer), così il prossimo timer trova la unit libera."""
    di_giorno = env_read(repo).get(INDICE_DI_GIORNO, "").strip().lower() in ("1", "true", "yes", "on")
    if not (coda and di_giorno):
        return GIRO_INDICE_S
    adesso = datetime.now().astimezone()        # l'ora della macchina, come il timer
    fine = adesso.replace(hour=FINE_GIRO_DI_GIORNO_ORA, minute=0, second=0, microsecond=0)
    if fine <= adesso:
        fine += timedelta(days=1)
    return max(GIRO_INDICE_MINIMO_S, min(GIRO_INDICE_DI_GIORNO_S, int((fine - adesso).total_seconds())))


def cmd_indice_notturno(repo: Path, args) -> int:
    """Aggiorna gli indici della ricerca per senso dei DB cambiati dopo l'ultima
    costruzione, poi lavora la coda delle prime costruzioni. Lo lancia il timer; a mano serve a
    provarlo (`--tutti`), ad accenderlo e spegnerlo (`--abilita`, `--disabilita`) e a gestire la
    coda (`--accoda`, `--togli`, `--coda`)."""
    if _impostazioni_del_notturno(repo, args):
        return 0
    cc = compose_cmd(repo)
    if args.accoda or args.togli or args.coda or args.senza_riuso:
        return _gestisci_coda_indici(repo, cc, args)
    elenco = run([*cc, "exec", "-T", "gateway", "sh", "-c",
                  "for v in /var/lib/archive/db/*.vec.db; do [ -f \"$v\" ] || continue; "
                  "d=\"${v%.vec.db}.db\"; n=$(basename \"${v%.vec.db}\"); "
                  "if [ -f \"$d\" ]; then echo \"$(stat -c %Y \"$d\") $(stat -c %Y \"$v\") $n\"; "
                  "else echo \"- $(stat -c %Y \"$v\") $n\"; fi; done"],
                 capture=True, check=False)
    if elenco.returncode != 0:
        die("non ho potuto guardare gli indici nel volume (il gateway risponde?)")
    # Un DB in coda lo tratta la coda: il suo indice, se c'è, va rifatto o è già in lavorazione.
    coda = _coda_da_lavorare(repo, cc)
    da_fare = [(n, p) for n, p in _indici_da_aggiornare((elenco.stdout or "").splitlines(), args.tutti)
               if n not in coda]
    lavori = [*da_fare, *((n, "in coda") for n in coda)]
    if args.db:
        lavori = [(n, p) for n, p in lavori if n == args.db]
    voglio_temi = bool(args.temi or args.temi_da_zero)
    if not lavori:
        log("nessun indice da aggiornare: ogni DB con un indice è fermo da prima della sua costruzione")
        return _mappa_dei_temi(repo, cc, args.temi_da_zero) if voglio_temi else 0
    uscita, fine = 0, time.monotonic() + _quanto_dura_il_giro(repo, coda)
    for i, (nome, perche) in enumerate(lavori):
        resto = ", ".join(n for n, _ in lavori[i:])
        if fine - time.monotonic() < TRATTO_MINIMO_S:
            log(f"il tempo di questo giro è finito: {resto} li prende il prossimo")
            break
        try:
            if nome in coda:
                log(f"{nome}: in coda → costruzione, a tratti")
                uscita = _un_tratto_di_coda(repo, cc, nome, fine, coda[nome]) or uscita
            else:
                log(f"{nome}: {perche} → aggiornamento incrementale")
                uscita = _racconta_indice(nome, *_un_tratto(repo, cc, nome, fine)) or uscita
        except ArchivioOccupato as exc:
            warn(f"l'archivio è occupato da troppo ({exc}): lascio per stanotte {resto}, "
                 "li prende il prossimo giro")
            break
    # La mappa dei temi si ricalcola solo se un indice si è mosso, o a comando: legge i vettori.
    # Dopo un giro lungo non aspetta il lucchetto oltre l'ora che la unit le lascia.
    attesa = max(0.0, fine - time.monotonic())
    return _mappa_dei_temi(repo, cc, args.temi_da_zero, attesa=attesa) or uscita


def _mappa_dei_temi(repo: Path, cc: list[str], da_zero: bool, *, attesa: float | None = None) -> int:
    """Ricalcola la mappa dei temi nello stesso job senza rete degli indici. Spenta finché
    ARCHIVE_TEMI_DB è vuota: quali DB entrano in una mappa è una scelta del proprietario."""
    dbs = (env_read(repo).get("ARCHIVE_TEMI_DB") or "").strip()
    if not dbs:
        return 0
    massimo = ATTESA_INDICE_S if attesa is None else min(attesa, ATTESA_INDICE_S)
    try:
        with lucchetto_archivio(repo, "mappa dei temi", attesa_max=massimo):
            r = run([*cc, "--profile", "indice", "run", "--rm", "-T", "--entrypoint", "python",
                     "indice-notturno", "tools/costruisci_temi.py", "--db-dir", "/var/lib/archive/db",
                     "--db", dbs, "--modello", DIR_MODELLO_VOLUME, *(["--da-zero"] if da_zero else [])],
                    check=False, capture=True, timeout=3600)
    except ArchivioOccupato as exc:
        warn(f"mappa dei temi: l'archivio è occupato ({exc}), la prende il prossimo giro")
        return 0
    righe = [x for x in ((r.stdout or "") + "\n" + (r.stderr or "")).splitlines()
             if x.strip() and "onnxruntime" not in x]
    if r.returncode == 0:
        ok(" · ".join(righe[-4:])[:300])
        return 0
    warn(f"mappa dei temi: esito {r.returncode} — {' '.join(righe[-3:])[:300]}")
    return 0 if r.returncode == 3 else 1


# ── ingest-coda: l'indicizzazione di /admin/archive come lavoro a parte (P16) ─────
# Il gateway non esegue processi: mette il file nel volume dell'archivio (coda/) e
# scrive un intent in onboarding/ingest_coda/. La path unit lancia questo comando, che
# fa girare il servizio compose `ingest` con il suo tetto di memoria. Le regole sui nomi
# sono le stesse di services/gateway/app/coda_ingest.py, ricopiate e non importate:
# la CLI non si fida dell'intent, lo scrive il servizio esposto su Internet (un test
# controlla che le due copie restino uguali).
INGEST_CODA = "ingest_coda"
INGEST_ESITI = "ingest_esiti"
# in ingest_esiti/: c'è finché un lavoro aspetta il lucchetto dell'archivio (non è un id,
# quindi la pagina non lo elenca come lavoro e la potatura non lo tocca)
INGEST_ATTESA = "attesa.json"
INGEST_ID_RE = re.compile(r"^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}$")
INGEST_DB_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
INGEST_SUFFISSI = (".jsonl", ".json", ".zip", ".md", ".txt", ".pdf")
INGEST_TESTO_MAX = 500
INGEST_ESITI_MAX = 50          # gli esiti più vecchi si potano
INGEST_TETTO = "2g"            # il mem_limit del servizio `ingest` (compose.yaml)
# I comandi che scrivono un DB dell'archivio (archive-migra, archive-retag, archive-ingest)
# girano qui e non più con `exec` nel gateway, che dalla 0.84 ha un tetto di 512 MB: un
# file grande faceva uccidere il servizio pubblico. archive-ingest, che fino alla 0.87
# restava nel gateway, mette il file nel volume dell'archivio e usa il modo «coda».
INGEST_RUN = ["--profile", "ingest", "run", "--rm", "-T", "ingest"]


def _non_passa_a_un_comando(v: str) -> bool:
    """Un NUL o un surrogato spaiato, che JSON ammette, fanno cadere chi lancia il lavoro."""
    try:
        return "\0" in v or not isinstance(v.encode("utf-8"), bytes)
    except UnicodeEncodeError:
        return True


def valida_intent_ingest(nome: str, d: object) -> str:
    """'' se l'intent si può eseguire, altrimenti il motivo. Logica pura."""
    stem = nome[:-5] if nome.endswith(".json") else nome
    if not INGEST_ID_RE.fullmatch(stem):
        return "nome dell'intent non valido"
    if not isinstance(d, dict):
        return "intent illeggibile"
    if d.get("id") != stem:
        return "l'id dell'intent non corrisponde al nome del file"
    if not isinstance(d.get("db"), str) or not INGEST_DB_RE.fullmatch(d["db"]):
        return "nome DB non valido"
    if d.get("suffisso") not in INGEST_SUFFISSI:
        return "formato non ammesso"
    for campo in ("project", "description"):
        v = d.get(campo, "")
        if not isinstance(v, str) or len(v) > INGEST_TESTO_MAX or _non_passa_a_un_comando(v):
            return f"campo {campo} non valido"
    return ""


def _una_riga(v: object) -> str:
    """Un'etichetta che arriva dall'intent, com'è lecito scriverla in un registro: una riga, corta, stampabile."""
    return "".join(c if c.isprintable() else "·" for c in str(v)[:200])


def esito_lavoro_ingest(codice: int, uscita: str) -> dict:
    """Dall'esito del container al dizionario per la pagina. Logica pura."""
    dati: dict = {}
    for riga in reversed((uscita or "").splitlines()):
        riga = riga.strip()
        if riga.startswith("{"):
            try:
                dati = json.loads(riga)
            except json.JSONDecodeError:
                continue
            break
    if codice == 0 and "righe" in dati:
        return {"stato": "fatto", "righe": dati.get("righe"), "totale": dati.get("totale")}
    if codice == 137:
        return {"stato": "errore", "errore": f"ucciso dal tetto di memoria del lavoro "
                f"({INGEST_TETTO}): il file è troppo grande per questa VPS. Dividilo, "
                f"oppure indicizzalo sul PC e carica il .db"}
    errore = dati.get("errore") or f"il lavoro è uscito con {codice}"
    return {"stato": "errore", "errore": str(errore)[:600]}


def _risana_archivio(cc: list[str]) -> str:
    """Dopo un lavoro morto senza chiudere: rimette leggibili i DB rimasti a metà. Ritorna una
    frase per l'esito ('' se non c'era niente da fare).

    Un ingest ucciso (tetto di memoria, timeout) lascia accanto al DB il journal della scrittura
    interrotta, e l'archivio, che ha il volume in sola lettura, da quel momento non lo legge
    più. Solo il servizio `ingest` lo può annullare: lo si chiama subito, non al prossimo carico.
    """
    try:
        r = run([*cc, *INGEST_RUN, "risana"], check=False, capture=True, timeout=600)
    except subprocess.TimeoutExpired:
        return "Non ho potuto controllare se il database è rimasto a metà (tempo scaduto)."
    dati: dict = {}
    for riga in reversed((r.stdout or "").splitlines()):
        if riga.strip().startswith("{"):
            try:
                dati = json.loads(riga)
            except json.JSONDecodeError:
                continue
            break
    if "risanati" not in dati:
        return "Non ho potuto controllare se il database è rimasto a metà."
    frasi = []
    if dati.get("risanati"):
        frasi.append("Il database era rimasto a metà della scrittura: l'ho riportato a com'era "
                     f"prima ({', '.join(map(str, dati['risanati']))}); niente è andato perso.")
    if dati.get("falliti"):
        frasi.append("NON sono riuscita a rimettere leggibile: "
                     + "; ".join(f"{k} ({v})" for k, v in dati["falliti"].items())[:400])
    return " ".join(frasi)


def _scrivi_esito_ingest(repo: Path, jid: str, dati: dict) -> None:
    scambio_scrivi(repo, f"{jid}.json", json.dumps(dati, ensure_ascii=False, indent=2) + "\n", INGEST_ESITI)


def _pota_esiti_ingest(repo: Path) -> None:
    vecchi = [f for f in scambio_elenca(repo, INGEST_ESITI)
              if f.endswith(".json") and INGEST_ID_RE.fullmatch(f.removesuffix(".json"))]
    for f in vecchi[:-INGEST_ESITI_MAX]:
        scambio_togli(repo, f, INGEST_ESITI)


def _intent_in_coda(repo: Path) -> list[str]:
    """I nomi degli intent in coda, dal più vecchio. Quello che intent non è esce dalla cartella."""
    intent = []
    for f in scambio_elenca(repo, INGEST_CODA):
        if f.endswith(".json") and not f.startswith("."):
            intent.append(f)
        else:
            # il gateway scrive solo intent completi (il temporaneo sta fuori): altro
            # qui dentro farebbe ripartire la unit a vuoto, all'infinito
            warn(f"coda: tolgo {_una_riga(f)}, non è un intent")
            try:
                scambio_togli(repo, f, INGEST_CODA)
            except OSError as exc:
                warn(f"non ci riesco ({exc.strerror}): la unit ripartirà finché resta lì. Toglilo da root")
    return intent


def cmd_ingest_coda(repo: Path, args) -> int:
    """Indicizza i file che /admin/archive ha messo in coda, uno alla volta, dal più
    vecchio. Lo lancia vps1777-ingest.path; a mano serve a svuotare una coda ferma."""
    try:
        # `crea`: un collegamento al posto della coda si toglie qui, o la path unit lo seguirebbe a ogni giro
        with _scambio(repo, INGEST_CODA, crea=True):
            pass
        scambio_riordina(repo)
    except OSError as exc:
        die(f"la coda d'indicizzazione non si apre (onboarding/{INGEST_CODA}): {exc}")
    var = repo / "var"
    var.mkdir(mode=0o700, exist_ok=True)
    lock = open(var / "ingest-coda.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log("un altro giro della coda è già in corso: ci pensa lui")
        return 0
    cc = compose_cmd(repo)
    uscita = 0
    fatti = 0

    def _segna_attesa(occupante: str) -> None:
        # la pagina Archive, senza questo, dopo tre minuti direbbe «nessuno l'ha preso:
        # guarda la unit» di un lavoro che sta solo aspettando il suo turno
        _scrivi_esito_ingest(repo, INGEST_ATTESA.removesuffix(".json"), {"chi": occupante.split(" (")[0],
                                                  "dal": now_iso()})

    # si rilegge la cartella dopo ogni lavoro: un file caricato nel frattempo entra
    # nello stesso giro, e la path unit non deve ripartire per lui
    try:
        while _intent_in_coda(repo):
            # Il lucchetto dell'archivio attorno al SINGOLO lavoro, e preso PRIMA di
            # consumare l'intent. Si ASPETTA, non si esce: uscire lasciando intent in coda
            # farebbe ripartire subito la path unit (DirectoryNotEmpty), in giro continuo
            # finché l'indice notturno non finisce. E se l'attesa viene interrotta (il tetto
            # di 12 ore della unit, un riavvio) l'intent è ancora lì, e non c'è un esito
            # «in corso» rimasto orfano. Fra un lavoro e l'altro il lucchetto si lascia:
            # l'indice notturno, se aspetta, entra lì.
            with lucchetto_archivio(repo, "ingest-coda", in_attesa=_segna_attesa):
                scambio_togli(repo, INGEST_ATTESA, INGEST_ESITI)
                intent = _intent_in_coda(repo)
                if not intent:
                    break
                esito_giro = _un_lavoro_della_coda(repo, cc, intent[0])
            if esito_giro == "fatto":
                fatti += 1
            elif esito_giro == "guasto":
                uscita = 1
    except OSError as exc:
        # un intent che non si toglie non si esegue: girerebbe per sempre
        die(f"la coda d'indicizzazione non si svuota ({exc}): guarda onboarding/{INGEST_CODA} da root")
    finally:
        with contextlib.suppress(OSError):
            scambio_togli(repo, INGEST_ATTESA, INGEST_ESITI)
    _pota_esiti_ingest(repo)
    if fatti:
        log(f"coda svuotata: {fatti} file indicizzati")
    return uscita


def _un_lavoro_della_coda(repo: Path, cc: list[str], f: str) -> str:
    """Consuma ed esegue un intent. «fatto», «rifiuto» (parlante, non un guasto della
    unit) o «guasto»."""
    try:
        d = scambio_leggi_json(repo, f, INGEST_CODA, massimo=INTENT_MAX_BYTE)
    except OSError:
        d = None
    motivo = valida_intent_ingest(f, d)
    # consumare PRIMA di agire: un intent che resta in coda fa ripartire la unit
    # all'infinito (DirectoryNotEmpty)
    scambio_togli(repo, f, INGEST_CODA)
    if motivo:
        warn(f"intent {_una_riga(f)} scartato: {motivo}")
        if INGEST_ID_RE.fullmatch(f.removesuffix(".json")):
            _scrivi_esito_ingest(repo, f.removesuffix(".json"), {"stato": "errore", "errore": motivo})
        return "guasto"
    if not isinstance(d, dict):     # `motivo` è vuoto solo se l'intent è stato letto: difesa
        return "guasto"
    jid = d["id"]
    base = {k: _una_riga(d.get(k, "")) for k in ("db", "file", "by", "accodato")}
    _scrivi_esito_ingest(repo, jid, {**base, "stato": "in-corso", "iniziato": now_iso()})
    log(f"{jid}: «{base['file']}» → DB «{d['db']}»")
    try:
        r = run([*cc, *INGEST_RUN, "coda",
                 "--id", jid, "--db", d["db"], "--suffisso", d["suffisso"],
                 "--project", d.get("project", ""),
                 "--description", d.get("description", "")],
                check=False, capture=True, timeout=6 * 3600)
        esito = esito_lavoro_ingest(r.returncode, r.stdout or "")
        codice = r.returncode
    except subprocess.TimeoutExpired:
        esito = {"stato": "errore", "errore": "il lavoro ha superato le 6 ore"}
        codice = -1
    if esito["stato"] == "errore" and codice not in (0, 3):
        cura = _risana_archivio(cc)
        if cura:
            esito["errore"] = f"{esito['errore']} {cura}"[:1200]
        # un lavoro ucciso non arriva al suo `finally`: il file lo toglie il
        # gateway (stesso utente che l'ha scritto); se non ci riesce, lo toglie
        # il prossimo lavoro dopo due giorni
        run([*cc, "exec", "-T", "gateway", "rm", "-f",
             f"/var/lib/archive/coda/{jid}{d['suffisso']}"], check=False, capture=True)
    _scrivi_esito_ingest(repo, jid, {**base, **esito, "finito": now_iso()})
    if esito["stato"] == "fatto":
        ok(f"{jid}: {esito.get('righe')} record (totale {esito.get('totale')})")
        return "fatto"
    # codice 3: rifiuto parlante dell'indexer (formato, PDF senza testo…): l'ha visto
    # chi ha caricato, sulla pagina; non è un guasto della unit
    warn(f"{jid}: {esito['errore'][:300]}")
    return "rifiuto" if codice == 3 else "guasto"


def _filtra_db_archivio(righe: list[str], solo: str | None) -> list[str]:
    """Dall'elenco dei file `.db` del volume, i DB dell'ARCHIVIO: senza i `.vec.db`,
    che sono l'indice semantico accanto a un archivio (0.48.0) e non hanno la tabella
    `messages` — passati all'indexer, ogni comando falliva su di loro e chiudeva con
    esito 1 anche quando sugli archivi veri era andato tutto bene. Con `solo` tiene il
    DB con quel nome (senza `.db`)."""
    trovati = [r.strip() for r in righe if r.strip() and not r.strip().endswith(".vec.db")]
    if solo:
        trovati = [d for d in trovati if d == f"/var/lib/archive/db/{solo}.db"]
    return trovati


def _db_archivio(repo: Path, cc: list[str], solo: str | None) -> list[str]:
    """I DB dell'archivio visti dal gateway, o `die` se non si può guardare."""
    res = run([*cc, "exec", "-T", "gateway", "sh", "-lc",
               "ls /var/lib/archive/db/*.db 2>/dev/null"], capture=True, check=False)
    righe = (res.stdout or "").splitlines()
    if res.returncode != 0 and not [r for r in righe if r.strip()]:
        # 🔴 Tre stati, non due: «non ho potuto guardare» non è «non ci sono DB».
        die("non ho potuto elencare i DB dell'archivio (il gateway risponde?)")
    trovati = _filtra_db_archivio(righe, solo)
    if solo and not trovati:
        die(f"DB «{solo}» non trovato nell'archivio")
    return trovati


def _migra_dici(nome: str, esito: dict) -> None:
    """Il referto di un DB migrato: gli indici creati, e quante righe cambiano mittente."""
    verbo_i = "creerei" if not esito.get("scritto") else "creato"
    indici = [(che, nome_i) for campo, che, nome_i in (("indice_project", "etichetta", "idx_project"),
                                                       ("indice_voce", "voce", "idx_voce")) if esito.get(campo)]
    for che, nome_i in indici:
        log(f"  {nome}: indice per {che} {verbo_i} ({nome_i})")
    ridate = esito.get("ridate", 0)
    if ridate:
        log(f"  {nome}: {ridate} messaggi {'tornano' if esito.get('scritto') else 'tornerebbero'} di chi scrive (avevano davanti l'avviso dell'ora)")
    if not (esito.get("strumenti") or esito.get("sistema")):
        if not (indici or ridate):
            log(f"  {nome}: niente da migrare")
        return
    verbo = "diventerebbero" if not esito.get("scritto") else "diventate"
    prima = esito.get("speaker_prima", {}).get("human", 0)
    dopo = esito.get("speaker_dopo", {}).get("human", 0)
    log(f"  {nome}: {esito.get('strumenti', 0)} righe {verbo} 'tool', "
        f"{esito.get('sistema', 0)} 'system' · human {prima} → {dopo}")


def _migra_un_db(repo: Path, cc: list[str], db_path: str, scrivi: bool) -> int:
    """Un DB dell'archivio passato dall'indexer in `--migra`: 0 se è andata (o se l'indexer
    lo salta dicendo perché), 1 se la migrazione è fallita o il suo referto non si legge."""
    nome = Path(db_path).stem
    cmd = [*cc, *INGEST_RUN, "indexer",
           db_path, "--migra"]
    if scrivi:
        cmd.append("--scrivi")
    # anche a secco: il referto si misura su una transazione vera, e il lavoro gira
    # nel servizio `ingest` col suo tetto, che non si somma a quello dell'indice
    with lucchetto_archivio(repo, "archive-migra"):
        r = run(cmd, capture=True, check=False, timeout=1800)
    if r.returncode == 2:
        # schema precedente al voice-tagging, o un file che non è un archivio: lo
        # dice l'indexer, e non è un fallimento di questo comando.
        log(f"  {nome}: saltato — {(r.stderr or '').strip()[:160]}")
        return 0
    if r.returncode != 0:
        warn(f"«{nome}»: migrazione fallita — {(r.stderr or r.stdout or '').strip()[:200]}")
        return 1
    try:
        esito = json.loads((r.stdout or "").strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        warn(f"«{nome}»: output non interpretabile — {(r.stdout or '')[:160]}")
        return 1
    _migra_dici(nome, esito)
    return 0


def cmd_archive_migra(repo: Path, args) -> int:
    """Applica ai DB già caricati le migrazioni delle colonne derivate, senza ingest,
    e mostra il delta di `speaker`. A SECCO di default, come `archive-retag`.

    Oggi: gli output degli strumenti (tool_result di Claude Code) scritti `human` da
    un indexer precedente alla 0.52.0 diventano `speaker='tool'`, i turni del
    programma (notifiche, output di comandi locali, compattazioni…) scritti `human`
    prima della 0.53.0 diventano `speaker='system'`. L'ingest la applica
    da solo al DB in cui scrive; questo comando serve per quelli in cui non si scrive
    più. Il testo non cambia: FTS e indice semantico restano validi.

    🛡️ Il referto a secco è misurato su una transazione vera e poi annullata. Anche a
    secco lo sha del file può cambiare (pagine libere riusate): i dati no.
    """
    cc = compose_cmd(repo)
    if getattr(args, "telegram", False) and not args.db:
        # solo su un DB nominato: la forma «[Nome] …» su un archivio che non è un export
        # Telegram può essere testo qualunque, e diventerebbe un mittente inventato.
        warn("--telegram vuole --db <nome>: si lancia solo sui DB che sono export Telegram")
        return 2
    trovati = _db_archivio(repo, cc, args.db)
    if not trovati:
        log("nessun DB nell'archivio: niente da migrare")
        return 0
    if not args.scrivi:
        log("modalità A SECCO: misuro il delta e non scrivo nulla (--scrivi per applicare)")
    if getattr(args, "telegram", False):
        return _archive_migra_telegram(repo, cc, trovati, args.scrivi)
    uscita = 0
    for db_path in trovati:
        uscita = max(uscita, _migra_un_db(repo, cc, db_path, args.scrivi))
    if not args.scrivi:
        log("niente è stato scritto. Ripeti con --scrivi per applicare.")
    return uscita


def _archive_migra_telegram(repo: Path, cc: list[str], trovati: list[str],
                            scrivi: bool) -> int:
    """`archive-migra --telegram`: lo speaker dei messaggi di un gruppo Telegram già
    caricato (27/09/2026). Il proprietario lo dice ARCHIVE_TELEGRAM_PROPRIETARIO nel .env
    (i nomi Telegram, separati da virgola): senza, l'indexer rifiuta ed esce 2."""
    uscita = 0
    for db_path in trovati:
        nome = Path(db_path).stem
        cmd = [*cc, *INGEST_RUN, "indexer",
               db_path, "--migra-telegram"]
        if scrivi:
            cmd.append("--scrivi")
        with lucchetto_archivio(repo, "archive-migra --telegram"):
            r = run(cmd, capture=True, check=False, timeout=1800)
        if r.returncode != 0:
            warn(f"«{nome}»: {(r.stderr or r.stdout or '').strip()[:240]}")
            uscita = 1 if r.returncode != 2 else 2
            continue
        try:
            esito = json.loads((r.stdout or "").strip().splitlines()[-1])
        except (json.JSONDecodeError, IndexError):
            warn(f"«{nome}»: output non interpretabile — {(r.stdout or '')[:160]}")
            uscita = 1
            continue
        verbo = "diventerebbero" if not esito.get("scritto") else "diventate"
        log(f"  {nome}: {esito.get('human', 0)} righe {verbo} 'human' (il proprietario), "
            f"{esito.get('other', 0)} 'other' (gli altri membri)")
    if not scrivi:
        log("niente è stato scritto. Ripeti con --scrivi per applicare.")
    return uscita


def cmd_archive_retag(repo: Path, args) -> int:
    """Ri-classifica `voice` sui DB dell'archivio e mostra il delta. A SECCO di default.

    Fase 4 del voice-tagging. Serve quando le soglie del classificatore cambiano:
    l'ingest normale (`popola_voice`) tocca solo le righe MAI classificate, e non
    riscrive giudizi già presi — giustamente. Questo comando riscrive apposta.

    🛡️ IL DEFAULT NON SCRIVE. Il referto è calcolato per intero (il delta è reale,
    non stimato) e non salva niente finché non arriva `--scrivi`. Un comando che
    riscrive la classificazione di decine di migliaia di righe non deve poter
    partire da una svista di battitura.

    ⭐ IL DELTA È IL DATO, non la distribuzione finale: `cambiate` dice quante righe
    la nuova taratura sposta. Due soglie diverse possono produrre la stessa
    distribuzione muovendo righe diverse — senza il delta sono indistinguibili.
    """
    cc = compose_cmd(repo)
    trovati = _db_archivio(repo, cc, args.db)
    if not trovati:
        log("nessun DB nell'archivio: niente da ri-taggare")
        return 0

    if not args.scrivi:
        log("modalità A SECCO: calcolo il delta e non scrivo nulla (--scrivi per applicare)")
    uscita = 0
    for db_path in trovati:
        nome = Path(db_path).stem
        cmd = [*cc, *INGEST_RUN, "indexer",
               db_path, "--retag"]
        if args.scrivi:
            cmd.append("--scrivi")
        with lucchetto_archivio(repo, "archive-retag"):
            r = run(cmd, capture=True, check=False, timeout=1800)
        if r.returncode != 0:
            warn(f"«{nome}»: retag fallito — {(r.stderr or r.stdout or '').strip()[:200]}")
            uscita = 1
            continue
        try:
            esito = json.loads((r.stdout or "").strip().splitlines()[-1])
        except (json.JSONDecodeError, IndexError):
            warn(f"«{nome}»: output non interpretabile — {(r.stdout or '')[:160]}")
            uscita = 1
            continue
        verbo = "cambierebbero" if not esito.get("scritto") else "cambiate"
        log(f"  {nome}: {esito['righe']} righe · {verbo} {esito['cambiate']}")
        for v, n in sorted(esito.get("dopo", {}).items(), key=lambda kv: -kv[1]):
            prima = esito.get("prima", {}).get(v, 0)
            segno = f"{n - prima:+d}" if n != prima else "="
            log(f"      {v or '(non classificate)':22s} {n:7d}  ({segno})")
    if not args.scrivi:
        log("niente è stato scritto. Ripeti con --scrivi per applicare.")
    return uscita


# Estensioni che sono GIÀ testo: il giro NotebookLM (OCR/trascrizione) su di loro
# è puro overhead più un punto di rottura in più — misurato il 2026-09-06 (#285):
# tre .md hanno girato ORE nel canale nlm per poi fallire, quando l'indexer li
# avrebbe mangiati in un secondo. Il testo si indicizza DIRETTO; NotebookLM resta
# per ciò che testo non è (PDF-immagine, scansioni, audio).
_TESTO_EXTS = {".md", ".txt", ".markdown", ".rst", ".log", ".csv", ".json", ".jsonl"}
# Uno .zip va diretto all'indexer anche lui (25/11/2026): l'indexer riconosce dal contenuto
# un export di claude.ai, un bundle di Recupero Sessioni, un export di Telegram, o lo prende
# come zip di documenti (le conversazioni di Roo e Cline arrivano dentro un bundle). Prima
# finiva sul giro di NotebookLM, che lo rifiuta sempre («Unsupported file type: .zip»),
# dopo aver provato a mandarlo a Google: un bundle non si poteva caricare dalla CLI.
_DIRETTI_EXTS = _TESTO_EXTS | {".zip"}
# P17: la cartella degli artefatti di nb1777 (NLM_ARTIFACTS in compose.yaml) e i nomi che
# `archive-ingest --artefatto` accetta: un nome di file, mai un percorso
_DIR_ARTEFATTI = "/var/lib/nlm-artifacts"
_ARTEFATTO_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,200}")


def _indicizza_nel_lavoro(repo: Path, cc: list[str], *, db_name: str, project: str,
                          suffisso: str, rid: str, sorgente: Path | None = None,
                          testo: str | None = None) -> None:
    """Indicizza un file (o un testo) nel servizio compose `ingest`, non nel gateway.

    Fino alla 0.87 `archive-ingest` indicizzava con `exec` nel gateway, che ha un tetto di
    512 MB: un file grande faceva uccidere lui, e con lui OAuth, il proxy MCP e le pagine.
    Ora fa come la coda di /admin/archive: il file va nel volume dell'archivio, in
    `/var/lib/archive/coda/<id><ext>` (non nella tmpfs da 64 MB del gateway), e lo indicizza
    `ingest_worker coda` con il tetto di 2g del servizio `ingest`. Lo stesso modo «coda»
    rifà i controlli su id, DB e suffisso e toglie il file alla fine; se il lavoro viene
    ucciso prima, lo toglie il `finally` qui sotto (e, mancasse anche quello, il giro della
    coda dopo due giorni). `die` se non riesce, con l'errore del lavoro."""
    import shlex as _shlex
    # l'indexer legge come testo solo .md e .txt: un .rst, un .log, un .csv o un .markdown
    # viaggiano come .txt (prima arrivavano col loro suffisso e l'indexer li rifiutava)
    suf = suffisso if suffisso in INGEST_SUFFISSI else ".txt"
    jid = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + rid
    dest = f"/var/lib/archive/coda/{jid}{suf}"
    try:
        # NIENTE `docker cp`: il rootfs del gateway è read-only per hardening e docker cp
        # rifiuta («container rootfs is marked read-only», misurato 06/09 — #285 bis). Il
        # file viaggia su stdin di un exec e lo scrive l'utente del gateway, lo stesso del
        # servizio `ingest` (stessa immagine): lo può leggere e togliere. `cat` non tiene
        # il file in memoria, quindi nemmeno qui il gateway ne paga la dimensione.
        scrivi = [*cc, "exec", "-T", "gateway", "sh", "-c",
                  f"mkdir -p /var/lib/archive/coda && cat > {_shlex.quote(dest)}"]
        if sorgente is not None:
            with open(sorgente, "rb") as fh:
                run(scrivi, stdin=fh, check=True)
        else:
            run(scrivi, input=testo or "", check=True)
        try:
            with lucchetto_archivio(repo, "archive-ingest"):
                r = run([*cc, *INGEST_RUN, "coda", "--id", jid, "--db", db_name,
                         "--suffisso", suf, "--project", project],
                        check=False, capture=True, timeout=6 * 3600)
        except subprocess.TimeoutExpired:
            die("indicizzazione fallita: il lavoro ha superato le 6 ore")
        esito = esito_lavoro_ingest(r.returncode, r.stdout or "")
        if esito["stato"] != "fatto":
            dettaglio = (r.stderr or "").strip()[-300:] if r.returncode not in (0, 3, 137) else ""
            die(f"indicizzazione fallita: {esito['errore']}"
                + (f"\n  {dettaglio}" if dettaglio else ""))
        ok(f"indicizzato nell'archivio → DB «{db_name}»: {esito.get('righe')} record "
           f"(totale nel DB: {esito.get('totale')})")
    finally:
        # senza `-u root`: con cap_drop ALL root non ha CAP_DAC_OVERRIDE, e la cartella è
        # dell'utente del gateway (misurato su nb1777-mcp il 27/09, stessa regola)
        run([*cc, "exec", "-T", "gateway", "rm", "-f", dest], check=False, capture=True)


def _ingest_sorgente(cc: list[str], args, artefatto) -> Path:
    """Il file da indicizzare: un artefatto che sta già in nb1777 (solo il nome), o un file del disco."""
    if artefatto:
        # P17: un file che sta già nella cartella degli artefatti di nb1777 (un podcast
        # dello Studio scaricato con studio_download): niente copia, e alla fine resta lì.
        if not _ARTEFATTO_RE.fullmatch(artefatto):
            die(f"nome di artefatto non valido: {artefatto!r} (solo il nome, senza cartelle)")
        if run([*cc, "exec", "-T", "nb1777-mcp", "test", "-f",
                f"{_DIR_ARTEFATTI}/{artefatto}"], check=False).returncode != 0:
            die(f"l'artefatto «{artefatto}» non c'è in {_DIR_ARTEFATTI} "
                "(scaricalo prima con studio_download)")
        src = Path(artefatto)
    else:
        src = Path(args.file).expanduser().resolve()
        if not src.is_file():
            die(f"file non trovato: {src}")
    return src


def _ingest_nome_db(args, src: Path) -> str:
    """Il nome del DB: quello chiesto o quello del file, ripulito; troppo lungo si dice subito."""
    db_name = _ARCH_NAME_RE.sub("-", (args.db or src.stem).lower()).strip("-") or "archivio"
    if not INGEST_DB_RE.fullmatch(db_name):
        die(f"nome del DB troppo lungo ({len(db_name)} caratteri, al più 64): "
            "scegline uno più corto con --db")
    return db_name


def _ingest_diretto(repo: Path, cc: list[str], src: Path, suffix: str, artefatto, nb_in: str,
                    lavoro: dict) -> None:
    """Un file che l'indexer legge da sé: va nel lavoro così com'è, senza NotebookLM."""
    log(f"«{src.name}» lo legge l'indexer ({suffix}): indicizzo DIRETTO, niente NotebookLM")
    # il file testuale viaggia con la SUA estensione: l'indexer sceglie il parser
    # dal suffisso (un .jsonl non è un .txt)
    if artefatto:
        letto = run([*cc, "exec", "-T", "nb1777-mcp", "cat", nb_in],
                    capture=True, check=True)
        _indicizza_nel_lavoro(repo, cc, suffisso=suffix, testo=letto.stdout or "",
                              **lavoro)
    else:
        _indicizza_nel_lavoro(repo, cc, suffisso=suffix, sorgente=src, **lavoro)


def _ingest_trascrivi(cc: list[str], src: Path, artefatto, nb_in: str, args) -> subprocess.CompletedProcess:
    """Porta il file in nb1777-mcp (se non c'è già) e chiede la trascrizione a NotebookLM."""
    log(f"NotebookLM: trascrizione di «{src.name}» (può richiedere un minuto)…")
    # NIENTE `docker cp`: il rootfs di nb1777-mcp è read-only (H43) e docker cp
    # rifiuta, come per il gateway (#285 bis). Il file viaggia su stdin di un exec,
    # scritto dall'utente `app` dentro il volume.
    import shlex as _shlex
    if not artefatto:
        with open(src, "rb") as fh:
            run([*cc, "exec", "-T", "nb1777-mcp", "sh", "-c",
                 f"mkdir -p {_DIR_ARTEFATTI}/ingest && cat > {_shlex.quote(nb_in)}"],
                stdin=fh, check=True)
    ecmd = [*cc, "exec", "-T", "nb1777-mcp", "python", "-m", "app.ingest", "--file", nb_in]
    if args.verify:
        ecmd.append("--verify")
    # un podcast di un'ora: caricamento e trascrizione di Google possono superare 15 minuti
    res = run(ecmd, capture=True, check=False, timeout=1800)
    return res


def _ingest_trascrizione_fallita(res: subprocess.CompletedProcess) -> None:
    """La trascrizione è uscita con un errore: lo dice, con la strada da prendere, ed esce."""
    err_txt = (res.stderr or res.stdout or "").strip()[:300]
    # ERRORE PARLANTE (#285): «Could not add file source» nudo non dice né
    # dove né perché. Diagnosi 2026-09-06 sul vivo: nb_create/add_text/delete
    # funzionavano, add-da-FILE falliva con QUALUNQUE estensione (md e txt)
    # → regressione dell'upload-file nel client nlm (upstream), non cookie.
    aiuto = ""
    if "Could not add" in err_txt:
        aiuto = ("\n  il canale sessione è probabilmente sano (la creazione del "
                 "notebook scratch è riuscita): questo errore, misurato, indica "
                 "l'upload-file del client nlm rotto (regressione upstream, #285). "
                 "Se il file è testuale, rilancia SENZA --nlm: il percorso diretto "
                 "non passa da NotebookLM. Cookie: vps1777 secrets-status.")
    die(f"trascrizione fallita: {err_txt}{aiuto}")


def _ingest_testo_trascritto(res: subprocess.CompletedProcess) -> tuple[dict, str]:
    """L'ultima riga dell'uscita è il JSON della trascrizione: lo rende col suo testo, o esce."""
    try:
        data = json.loads((res.stdout or "").strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        die(f"output trascrizione non interpretabile: {(res.stdout or '')[:200]}")
    text = data.get("text") or ""
    if not text.strip():
        die("NotebookLM non ha restituito testo — il file è leggibile?")
    return data, text


def _ingest_dici_trascrizione(data: dict, text: str) -> None:
    """Che cosa è arrivato da NotebookLM: quanto, con quale metodo, e la verifica se c'è."""
    # P17: «contenuto» = il testo indicizzato da Google; «domanda» = la risposta a una
    # richiesta di trascrizione, riscritta da un modello (il ripiego)
    come = {"contenuto": "il testo indicizzato della fonte",
            "domanda": "la risposta a una domanda di trascrizione, riscritta da un modello"
            }.get(str(data.get("metodo")), "metodo non dichiarato")
    tipo = f", fonte {data['fonte_tipo']}" if data.get("fonte_tipo") else ""
    ok(f"trascritti {len(text)} caratteri da NotebookLM ({come}{tipo})")
    if data.get("verification"):
        log(f"verifica NotebookLM: {data['verification'][:400]}")


def cmd_archive_ingest(repo: Path, args) -> int:
    """Indicizza un file nell'archivio FTS. Due percorsi, scelti dal TIPO:

    - file GIÀ TESTUALI (.md/.txt/…): DIRETTI all'indexer — niente NotebookLM (#285: il
      giro OCR su testo puro è overhead e fragilità gratis). `--nlm` forza comunque il
      giro NotebookLM (caso raro: un .txt che è in realtà il dump di una scansione da
      ri-leggere multimodalmente).
    - tutto il resto (PDF-immagine, scansioni, audio…): via NotebookLM come sempre.

    Orchestrazione (l'host ha docker; nb1777-mcp ha l'auth nlm; il volume dell'archivio
    lo montano il gateway e il servizio `ingest`):
      1. [solo non-testo] copia in nb1777-mcp → `app.ingest` trascrive (scratch)
      2. il testo va nel volume dell'archivio → il servizio `ingest` lo indicizza nel .db,
         con il suo tetto di memoria (mai più nel gateway: vedi _indicizza_nel_lavoro)
      3. archive-mcp lo scopre da solo (scan-mode). Pulizia dei temp inclusa.
    """
    artefatto = getattr(args, "artefatto", None)
    if bool(artefatto) == bool(args.file):
        die("dammi un file OPPURE --artefatto <nome>, uno dei due")
    cc = compose_cmd(repo)
    src = _ingest_sorgente(cc, args, artefatto)
    db_name = _ingest_nome_db(args, src)
    project = args.project or db_name
    rid = os.urandom(4).hex()
    suffix = src.suffix.lower()
    testuale = suffix in _DIRETTI_EXTS and not args.nlm
    if suffix in _DIRETTI_EXTS and args.nlm:
        log(f"«{src.name}» è testuale ma --nlm forza il giro NotebookLM")
    # Nel volume degli artefatti, non in /tmp (H43, 27/09/2026): con il rootfs read-only
    # /tmp è una tmpfs da 64 MB, e un audio o un PDF la superano. La sotto-cartella
    # non compare in `artifact_list` (elenca solo i file della radice).
    nb_in = (f"{_DIR_ARTEFATTI}/{artefatto}" if artefatto
             else f"{_DIR_ARTEFATTI}/ingest/ing_{rid}{src.suffix}")
    lavoro = dict(db_name=db_name, project=project, rid=rid)

    try:
        if testuale:
            _ingest_diretto(repo, cc, src, suffix, artefatto, nb_in, lavoro)
            return 0
        res = _ingest_trascrivi(cc, src, artefatto, nb_in, args)
        if res.returncode != 0:
            _ingest_trascrizione_fallita(res)
        data, text = _ingest_testo_trascritto(res)
        _ingest_dici_trascrizione(data, text)
        # la trascrizione è testo: viaggia come .txt, sullo stesso percorso del testo
        _indicizza_nel_lavoro(repo, cc, suffisso=".txt", testo=text, **lavoro)
        return 0
    finally:
        # In nb1777-mcp il file lo crea l'exec come `app` (nel volume, cartella di `app`)
        # e lo toglie `app`: con cap_drop ALL root non ha CAP_DAC_OVERRIDE, e `-u root`
        # falliva con «Permission denied» (misurato sulla VPS il 27/09, 0.58.0). Nel
        # percorso testuale nb1777-mcp non è mai stato toccato: niente rm lì (un exec in
        # meno, e il test lo pretende). Il file nel volume dell'archivio lo toglie
        # _indicizza_nel_lavoro.
        # un artefatto non l'abbiamo copiato noi: è di chi l'ha scaricato, resta
        if not testuale and not artefatto:
            run([*cc, "exec", "-T", "nb1777-mcp", "rm", "-f", nb_in], check=False)


# ─────────────────────────────────────────── secrets-status (età + scadenze)

# Policy per secret: (file, etichetta, max_giorni, auto-rotabile?, nota su come si ruota).
# max_giorni = età oltre la quale va ruotato (promemoria, non enforcement).
# I secret OPZIONALI (presenti solo con certi profili, es. cloudflared_token con
# ingress.cloudflared) restano nella lista: se il file non c'è, il loop li salta.
_SECRET_POLICY = [
    ("oauth_signing_secret", "oauth_signing_secret.txt", "Chiave firma JWT", 90, False,
     # i refresh token sono JWT firmati con la STESSA chiave (gateway: jwt_helpers.issue,
     # oauth.py): dopo la rotazione nessuno vale più, e claude.ai non può rinnovarsi da
     # solo. Il client registrato invece resta: si ri-autorizza, non si ricrea.
     "manuale: invalida TUTTI i token, refresh compresi → riautorizza i connettori su "
     "claude.ai (le URL non cambiano) / re-login admin e Mini App"),
    ("admin_password", "admin_password_bcrypt.txt", "Password admin", 90, False,
     "manuale: `tools/rotate-secret.sh admin_password` sull'host (vuoto = la genera forte)"),
    ("gateway_secret", "gateway_secret.txt", "Namespace URL MCP", 180, False,
     "manuale: cambia le URL dei connettori → vanno ri-aggiunti su claude.ai"),
    # 🔴 ERA L'UNICO DEI SEI SENZA POLITICA (aggiunto il 02/08). Non per una
    # decisione: perché è l'unico **mai digitato da un umano e mai nominato in un
    # rituale di rotazione** — non aveva lasciato traccia né qui né in
    # `tools/rotate-secret.sh`, che sono due elenchi scritti a mano.
    # ⭐ Stessa forma degli altri buchi di stanotte: *il presidio segue la forma del
    # dato, non il rischio.* E il rischio qui non è piccolo — protegge
    # `/internal/archive/description`, l'unico canale di SCRITTURA verso i DB
    # d'archivio, il cui testo finisce nel contesto di un LLM (D17).
    # 📌 180 giorni come `gateway_secret`: ruotarlo non invalida sessioni utente né
    # token, cambia solo chi può scrivere le descrizioni — costo basso, urgenza bassa.
    # 🔺 `auto=False` E LA PRIMA STESURA DI QUESTA RIGA DICEVA `True`, citando un
    # comando che NON esiste: `tools/rotate-secret.sh` copriva allora 3 segreti su 6
    # (oggi 4: gateway_secret · oauth_signing_secret · admin_password ·
    # telegram_bot_token) e questo non c'è. *Stavo scrivendo una promessa falsa dentro il file che presidia i
    # segreti* — la nota di una policy la legge chi deve agire in fretta.
    ("archive_desc_secret", "archive_desc_secret.txt", "Firma descrizioni archivio", 180, False,
     "manuale: rigenera il file e ricrea gateway e archive-mcp (lo montano tutti e due) — `rotate-secret.sh` NON lo copre"),
    # 90 giorni, non 365 (H29): è la RADICE DI FIDUCIA della Mini App — con questo
    # token si forgia un initData valido per qualunque user id. Fascia massima.
    ("telegram_bot_token", "telegram_bot_token.txt", "Token bot Telegram (radice Mini App)", 90, False,
     "manuale: revoca e rigenera su @BotFather, poi `tools/rotate-secret.sh "
     "telegram_bot_token` (salva il token e rideriva la chiave della Mini App)"),
    # 🆕 #61: la chiave DERIVATA che il gateway monta al posto del token intero.
    # ⭐ La sua natura è diversa da tutte le altre voci di questo elenco: **non è un
    #   segreto autonomo, è una funzione di un altro segreto** — HMAC_SHA256 con chiave
    #   «WebAppData» sul token del bot. Non si ruota da sé: si ruota il token, e questa
    #   *deve* essere riderivata, o la Mini App smette di autenticare.
    # 📌 Perciò la scadenza è la STESSA del token (90 giorni) e non una sua: due
    #   orologi diversi sullo stesso segreto darebbero una finestra in cui uno dei due
    #   dice «a posto» mentre l'altro è scaduto — e a decidere sarebbe quello sbagliato.
    # 🔑 Cosa vale, se la prendono: può verificare **e forgiare** una initData per QUESTA
    #   Mini App, ma NON risale al token ⇒ non guadagna la voce del bot. È esattamente il
    #   surplus che la #61 toglie al gateway, cioè al solo servizio esposto.
    ("telegram_webapp_secret", "telegram_webapp_secret.txt",
     "Chiave verifica initData Mini App (derivata dal token)", 90, False,
     "manuale: NON si ruota da sola. Ruota il token con `tools/rotate-secret.sh "
     "telegram_bot_token`, che la rideriva; la riallineano al token anche `vps1777 update` "
     "(quando installa una versione) e `vps1777 rollback`, perché è una funzione del "
     "token e non un segreto indipendente (assicura_webapp_secret)"),
    # H37: era scoperto. Solo con ingress.cloudflared (altrimenti file assente →
    # saltato). Ruotare = rigenerare il token del tunnel nella dashboard CF.
    ("cloudflared_token", "cloudflared_token.txt", "Token tunnel Cloudflare", 365, False,
     "manuale: rigenera il token del tunnel su dash.cloudflare.com → aggiorna secrets/cloudflared_token.txt"),
    # 01/10/2026 — feature caddy-dns01. Atteso solo con la feature accesa (altrimenti
    # file assente → saltato, come cloudflared_token). 180 e non 365: con Zone.DNS:Edit
    # chi lo ha RISCRIVE i record della zona — può puntare il dominio altrove e farsi
    # emettere un certificato valido per lui. Vale più del token del tunnel.
    ("cf_api_token", "cf_api_token.txt", "Token API Cloudflare (DNS-01)", 180, False,
     "manuale: crea un token nuovo (Zone.Zone:Read e Zone.DNS:Edit sulla zona) su dash.cloudflare.com, "
     "scrivilo in secrets/cf_api_token.txt, ricrea caddy (`docker compose … up -d "
     "--force-recreate caddy`), poi revoca il vecchio"),
]

# H37 — freschezza dei cookie NotebookLM (S9, 05/10/2026: l'età vera la dà nb1777-mcp,
# vedi nlm_cookie_status; l'mtime qui sotto è la via di riserva). NON è un file in secrets/: vive nel
# volume docker nlm-auth (profiles/default/cookies.json, cfr. nb1777-mcp). Se
# scadono in silenzio, NotebookLM smette di funzionare senza spiegazione → qui
# se ne monitora la freschezza (mtime = ultima volta che il profilo è stato
# scritto/ricaricato). Soglia di PROMEMORIA, non di enforcement: nudge a
# ri-caricare da /admin/nlm prima che la sessione muoia del tutto.
NLM_COOKIE_MAX_DAYS = 14
_NLM_COOKIE_REL = "profiles/default/cookies.json"


def _sessione_da_nb1777(repo: Path) -> dict | None:
    """S9: {nata_il, ultimo_refresh, sonda} chiesti a nb1777-mcp, che possiede i cookie e
    stampa solo date. None se il container non risponde o non c'è un profilo."""
    try:
        res = run([*compose_cmd(repo), "exec", "-T", "nb1777-mcp",
                   "python", "-m", "app.stato_sessione"],
                  check=False, capture=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    try:
        dati = json.loads((res.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        return None
    return dati if isinstance(dati, dict) and dati.get("nata_il") else None


def _ts_iso(s: str) -> float:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


def nlm_cookie_status(repo: Path) -> dict | None:
    """Età (giorni) della sessione NotebookLM, o None se non determinabile (docker
    assente, profilo non ancora caricato). Puro best-effort: non deve MAI far fallire
    secrets-status.

    S9 (05/10/2026): l'età è quella VERA della sessione (scadenza di SID meno 400
    giorni), chiesta a nb1777-mcp. L'mtime di `cookies.json` si azzerava ogni volta che
    `nlm` riscriveva il file, senza un caricamento. «Da ricaricare» lo dice la sonda
    (S8), che prova Google davvero; la soglia sull'età vale solo quando la sonda tace.
    Se il container non risponde si ripiega sull'mtime letto dal busybox, come prima."""
    now = time.time()
    sess = _sessione_da_nb1777(repo)
    if sess is not None:
        try:
            nata = _ts_iso(sess["nata_il"])
        except (TypeError, ValueError):
            sess = None
    if sess is not None:
        age_days = int((now - nata) / 86400)
        esito = (sess.get("sonda") or {}).get("esito")
        overdue = esito == "auth_scaduta" or (
            esito != "ok" and age_days > NLM_COOKIE_MAX_DAYS)
        stato = {"ok": "viva alla sonda", "auth_scaduta": "SCADUTA alla sonda"}.get(
            esito, "sonda senza esito")
        refresh = str(sess.get("ultimo_refresh") or "?")[:16].replace("T", " ")
        return {
            "name": "nlm_cookies", "label": "Sessione NotebookLM",
            "age_days": age_days, "max_age_days": NLM_COOKIE_MAX_DAYS,
            "overdue": overdue, "auto_rotatable": False,
            "note": (f"sessione nata il {sess['nata_il'][:10]}, ultimo refresh {refresh}, "
                     f"{stato}; quando scade: `nlm login` sul PC e ricarica il profilo "
                     "da /admin/nlm"),
            "last_rotated": sess["nata_il"],
        }
    vol = f"vps1777_{NLM_AUTH_VOLUME}"
    try:
        res = run(["docker", "run", "--rm", "--network", "none",
                   "-v", f"{vol}:/src:ro", "--entrypoint", "sh", BUSYBOX,
                   "-c", f"stat -c %Y /src/{_NLM_COOKIE_REL}"],
                  check=False, capture=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None  # profilo mai caricato o volume assente: non è un errore
    try:
        mtime = int((res.stdout or "").strip())
    except ValueError:
        return None
    age_days = int((now - mtime) / 86400)
    return {
        "name": "nlm_cookies", "label": "Sessione NotebookLM",
        "age_days": age_days, "max_age_days": NLM_COOKIE_MAX_DAYS,
        "overdue": age_days > NLM_COOKIE_MAX_DAYS, "auto_rotatable": False,
        "note": ("età dalla data del file (nb1777-mcp non ha risposto): ricarica il "
                 "profilo NotebookLM da /admin/nlm (i cookie Google scadono)"),
        "last_rotated": datetime.fromtimestamp(mtime, timezone.utc)
                        .strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


# H49 ③ — la via d'emergenza cosign è PERSISTENTE, e nessuno la ricorda.
# `VPS1777_REQUIRE_COSIGN=0` nel `.env` sblocca una crisi (release senza firma,
# sigstore irraggiungibile) ed è giusto che esista. Ma è riletta a OGNI update,
# incluso l'auto-update quotidiano che gira da solo: chi la mette per sbloccarsi
# e si dimentica di toglierla lascia la verifica della firma spenta a tempo
# indeterminato, e non c'è niente che glielo dica. La voce H49 lo dichiarava già
# ("resta [da-tarare]: un avviso periodico se REQUIRE_COSIGN=0 resta nel .env
# oltre N giorni, non ancora implementato") — dichiarato il 04/07, implementato
# qui: era scritto nel registro e restava prosa.
#
# ⚠️ PROMEMORIA, NON ENFORCEMENT — deliberatamente contro il suggerimento del
# round-7bis ("un TTL di 24 ore, scaduto il quale il sistema forza il ripristino
# a cosign obbligatorio"). Un ri-armo automatico è la stessa forma del lock-out
# descritto allo step 4 dell'update: la crisi che ti ha fatto mettere la flag può
# durare più di 24 ore, e il ri-armo ti chiuderebbe fuori proprio mentre stai
# riparando. Un controllo che decide sul passato non deve poter bloccare il
# futuro: qui si ALZA LA VOCE, non si gira la chiave.
#
# ⚠️ E l'età è «da quando il CLI l'ha VISTA», non «da quando è stata scritta».
# Una data di scrittura affidabile non esiste: l'mtime del `.env` si azzera a
# ogni modifica per qualunque motivo, e darebbe un'età sistematicamente più
# giovane del vero — cioè un falso verde, la classe di difetto di H51. Meglio
# un'età dichiaratamente per difetto e un marcatore esplicito che una data che
# mente in silenzio. Il marcatore vive in var/, che il gateway non vede (fino alla 0.98.67
# stava in onboarding/, dove il gateway poteva ringiovanirlo), e si cancella da sé appena la flag sparisce.
COSIGN_BYPASS_MAX_DAYS = 1
_COSIGN_BYPASS_MARKER = "cosign_bypass_since"


def _marcatore_da_onboarding(repo: Path, nuovo: Path) -> None:
    """La data scritta da una versione di prima, portata nel posto nuovo una volta sola: ripartire da oggi farebbe
    sembrare la via d'emergenza più giovane del vero."""
    nuovo.parent.mkdir(mode=0o700, exist_ok=True)
    if _COSIGN_BYPASS_MARKER not in scambio_elenca(repo):
        return
    if not nuovo.exists():
        adesso = now_iso()
        try:
            data = scambio_leggi(repo, _COSIGN_BYPASS_MARKER, massimo=64).strip()
            datetime.strptime(data, "%Y-%m-%dT%H:%M:%SZ")
        except (OSError, ValueError):
            data = adesso
        nuovo.write_text(min(data, adesso) + "\n", encoding="utf-8")   # una data nel futuro vale adesso
    scambio_togli(repo, _COSIGN_BYPASS_MARKER)


def cosign_bypass_status(repo: Path) -> dict | None:
    """Da quanti giorni la via d'emergenza cosign è attiva nel `.env`, o None se
    non lo è. Nel caso None il marcatore viene rimosso: la voce sparisce da sola
    appena l'operatore rimette la verifica, senza che nessuno debba ricordarsene.

    Best-effort come `nlm_cookie_status`: non deve MAI far fallire secrets-status.
    La forma del dict è quella delle voci di `_SECRET_POLICY` — /admin/secrets e
    la Mini App iterano sulle voci e leggono queste chiavi, e una chiave con un
    altro nome sparirebbe dalla pagina senza un errore da nessuna parte."""
    marker = repo / "var" / _COSIGN_BYPASS_MARKER
    try:
        _marcatore_da_onboarding(repo, marker)
        attiva = env_read(repo).get("VPS1777_REQUIRE_COSIGN", "").strip() == "0"
        if not attiva:
            marker.unlink(missing_ok=True)
            return None
        if not marker.is_file():
            marker.write_text(now_iso() + "\n")
        da = datetime.strptime(marker.read_text().strip(),
                               "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except OSError:
        return None
    except ValueError:
        # 🔴 QUI SI TORNAVA `None`, E `None` PER CONTRATTO SIGNIFICA «la via
        # d'emergenza NON è attiva» — mentre il `.env` dice l'opposto: siamo in
        # questo ramo solo perché `attiva` era vera. `cmd_secrets_status` fa
        # `if cosign is not None`, quindi la riga spariva da /admin/secrets, dal
        # JSON e dal Telegram settimanale, e l'ultima parola era «tutti i secret
        # entro la soglia». ⇒ **un marcatore corrotto faceva sparire il promemoria
        # che ogni update può installare un bundle non firmato.**
        # ⭐ «Non so DA QUANDO» e «non è attivo» erano lo stesso valore. È la
        # distinzione che questo file fa già venti righe sotto (`if not items:` —
        # None = non misurato ≠ 0 = misurato e vuoto) e in `copertura_backup`.
        # 🛡️ `overdue=True` di proposito: non sapere da quando dura una via
        # d'emergenza è PEGGIO che saperlo, non meglio.
        return {
            "name": "cosign_bypass", "label": "Verifica firma cosign DISATTIVATA",
            "age_days": None, "max_age_days": COSIGN_BYPASS_MAX_DAYS,
            "overdue": True, "auto_rotatable": False,
            "note": ("togli VPS1777_REQUIRE_COSIGN=0 dal .env. ⚠️ Il marcatore della "
                     "data è ILLEGGIBILE: la via d'emergenza è attiva e non so da "
                     "quando — cancella var/cosign_bypass_since per ripartire "
                     "dalla data di oggi, o togli la flag."),
            "last_rotated": None,
        }
    age_days = max(0, int((datetime.now(timezone.utc) - da).total_seconds() / 86400))
    return {
        "name": "cosign_bypass", "label": "Verifica firma cosign DISATTIVATA",
        "age_days": age_days, "max_age_days": COSIGN_BYPASS_MAX_DAYS,
        "overdue": age_days > COSIGN_BYPASS_MAX_DAYS, "auto_rotatable": False,
        "note": "togli VPS1777_REQUIRE_COSIGN=0 dal .env — finché c'è, ogni update "
                "(anche quello automatico) può installare un bundle non firmato "
                "senza fermarsi",
        "last_rotated": da.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def cmd_campanello(repo: Path, args) -> int:
    """Il campanello delle «cose da fare»: un messaggio a Neo su Telegram per giro.

    Lo chiama il PC dopo ogni cottura della porta «Le cose da fare» (riga
    c-20261004-il-campanello-anche-su-telegram-la-spint, DD-P10.2 ratificata il 04/10):
    `ssh vps1777 'sudo -iu vps1777 vps1777 campanello --pagine 3 --decisioni 114 …'`.
    Nessuna porta nuova: passa dall'SSH che c'è già. Viaggiano solo numeri e un link.
    Le parole di Neo restano sul PC (DD-P10.1).

    Un giro = un conto diverso dall'ultimo notificato. Lo stesso conto non suona due volte:
    un campanello che suona sempre non lo ascolta nessuno.
    """
    if not args.url.startswith("https://claude.ai/"):
        die("--url deve essere un link https://claude.ai/…: il campanello porta solo la porta, non testo libero")
    conto = {"pagine": args.pagine, "decisioni": args.decisioni, "rossi": args.rossi}
    if any(v < 0 for v in conto.values()):
        die("i conti non possono essere negativi")
    st = state_load(repo)
    if st.get("campanello", {}).get("conto") == conto:
        log("campanello: stesso conto dell'ultima notifica, non suono")
        return 0
    testo = (f"🔔 Le cose da fare: {args.pagine} pagine · {args.decisioni} decisioni"
             + (f" · {args.rossi} rossi" if args.rossi else "") + f"\n{args.url}")
    if args.prova:
        print(testo)
        return 0
    if not telegram_notify(repo, testo):
        # non si registra come suonato: il prossimo giro riprova con lo stesso conto
        warn("campanello: notifica NON mandata (Telegram non raggiunto o non configurato)")
        return 1
    st["campanello"] = {"conto": conto, "quando": args.quando or now_iso()}
    state_save(repo, st)
    ok("campanello: notifica mandata")
    return 0


LOGIN_CODICE = "login_codice.json"      # in onboarding/, letto da services/gateway/app/conferma.py
LOGIN_CODICE_S = 600


def cmd_login_codice(repo: Path, args) -> int:
    """Un codice per entrare in /admin quando la conferma su Telegram non può arrivare (telefono
    perso, bot giù). Si scrive nella pagina di attesa, DOPO la password; vale dieci minuti e una
    volta sola. Sul disco ne resta solo l'impronta: 100 bit casuali, niente da provare a tentativi."""
    import secrets as _s
    alfabeto = "ABCDEFGHJKMNPQRSTVWXYZ0123456789"       # 32 segni, senza I L O U che si confondono
    codice = "-".join("".join(_s.choice(alfabeto) for _ in range(4)) for _ in range(5))
    dati = {"sha256": hashlib.sha256(codice.replace("-", "").encode()).hexdigest(),
            "scade": time.time() + LOGIN_CODICE_S}
    try:
        # 0644: il gateway gira con un altro utente; dentro c'è solo l'impronta
        scambio_scrivi(repo, LOGIN_CODICE, json.dumps(dati), modo=0o644)
    except OSError as exc:
        die(f"non riesco a scrivere onboarding/{LOGIN_CODICE}: {exc}")
    print(f"\n  {codice}\n")
    log("vale dieci minuti e una volta sola: entra in /admin con la password e scrivilo dove chiede la conferma")
    return 0


def cmd_avvisa_fallimento(repo: Path, args) -> int:
    """Dice a @Neo che una unit è fallita, con la coda del journal.

    🔴 PERCHÉ: il 03/08 `vps1777-auto-update` è fallito sulla VPS viva e nessuno
       l'ha saputo per dieci ore. La notifica di fallimento viveva **dentro la
       routine di rollback** (righe ~2005/2014), cioè scattava solo se l'update
       aveva già toccato lo stack. Il fallimento allo step 6 — il self-update —
       propagava un traceback e basta.
       ⇒ *Il fallimento che NON rompe niente era l'unico senza voce, ed è quello
         che nessuno nota: la macchina resta indietro in silenzio.*

    🔑 Chiamata da `OnFailure=` in systemd, non dal flusso dell'update: systemd
       sa che la unit è fallita **qualunque sia la ragione**, incluso un crash
       che il codice non aveva previsto. Una notifica dentro il flusso copre solo
       i fallimenti che il flusso ha immaginato — ed è esattamente il buco.

    ⚠️ Non fallisce MAI (esce 0 anche se la notifica non parte): un avviso che
       rompe è un secondo problema sopra il primo, e `OnFailure` non ha un
       `OnFailure`. Se il canale è muto resta il journal, che è la fonte.
    """
    unit = str(args.unit)
    coda = ""
    try:
        r = subprocess.run(["journalctl", "-u", unit, "-n", str(args.righe),
                            "--no-pager", "-o", "cat"],
                           capture_output=True, text=True, timeout=20)
        coda = (r.stdout or "").strip()[-1200:]
    except Exception as exc:                      # noqa: BLE001 — vedi docstring
        coda = f"(journal non leggibile: {exc})"
    testo = (f"🔴 vps1777: la unit `{unit}` è FALLITA.\n\n"
             f"{coda or '(nessuna riga di journal)'}\n\n"
             f"Non è detto che qualcosa sia rotto: un update che fallisce PRIMA "
             f"di toccare lo stack non rompe niente — lascia la macchina "
             f"indietro, in silenzio. Questo messaggio esiste per quello.")
    try:
        telegram_notify(repo, testo)
    except Exception as exc:                      # noqa: BLE001
        log(f"avvisa-fallimento: notifica non partita ({exc}) — resta il journal")
    return 0


# ─────────────────────────────────────────── memoria 1777 (canonico nel prodotto)

MEMORIA_STRATI = ("fatti", "errata")
MEMORIA_DIR_NEL_CONTAINER = "/var/lib/nlm/memoria-1777"
MEMORIA_DISCIPLINA_NEL_CONTAINER = "/app/app/memoria_1777/disciplina.md"
MEMORIA_STATO_NEL_CONTAINER = "/var/lib/nlm/nb1777-state/memoria.json"


def memoria_exec_cmd(repo: Path, script: str) -> list[str]:
    """`docker compose exec -T nb1777-mcp sh -c <script>`: gli strati vivono nel
    volume di nb1777-mcp e si toccano DA DENTRO il container, così il file nasce
    dell'utente `app` (chi lo legge) e non di root: `docker cp` lo farebbe di root."""
    return [*compose_cmd(repo), "exec", "-T", "nb1777-mcp", "sh", "-c", script]


def cmd_memoria(repo: Path, args) -> int:
    """Gli strati LOCALI della memoria 1777 (0.44.0): la disciplina è nel prodotto
    (immagine nb1777-mcp, neutra), `fatti.md` ed `errata.md` sono dell'installazione
    e vivono nel volume dati di nb1777-mcp (`/var/lib/nlm/memoria-1777/`), dentro il backup
    notturno. Da qui si caricano, si leggono e si verifica lo stato.
      vps1777 memoria stato                      versione della disciplina, strati, ack
      vps1777 memoria importa fatti  <file.md>   carica (sostituisce) uno strato
      vps1777 memoria importa errata <file.md>
      vps1777 memoria mostra <disciplina|fatti|errata>
    """
    if args.azione == "stato":
        sh = (f"head -1 {MEMORIA_DISCIPLINA_NEL_CONTAINER}; "
              f"for s in {' '.join(MEMORIA_STRATI)}; do f={MEMORIA_DIR_NEL_CONTAINER}/$s.md; "
              f"if [ -f \"$f\" ]; then printf '%s: %s byte, %s\\n' \"$s\" \"$(wc -c < \"$f\")\" "
              f"\"$(date -r \"$f\" +%Y-%m-%dT%H:%M:%SZ -u 2>/dev/null || echo ?)\"; "
              f"else echo \"$s: ASSENTE (vps1777 memoria importa $s <file>)\"; fi; done; "
              f"[ -f {MEMORIA_STATO_NEL_CONTAINER} ] && printf 'ack cloud: ' && "
              f"cat {MEMORIA_STATO_NEL_CONTAINER} && echo || echo 'ack cloud: nessuno'")
        res = run(memoria_exec_cmd(repo, sh), capture=True, check=False)
        if res.returncode != 0:
            die(f"nb1777-mcp non risponde: {res.stderr.strip() or res.stdout.strip()}")
        for riga in res.stdout.splitlines():
            log(riga)
        return 0
    if args.azione == "mostra":
        cosa = args.cosa
        path = (MEMORIA_DISCIPLINA_NEL_CONTAINER if cosa == "disciplina"
                else f"{MEMORIA_DIR_NEL_CONTAINER}/{cosa}.md")
        res = run(memoria_exec_cmd(repo, f"cat {path}"), capture=True, check=False)
        if res.returncode != 0:
            die(f"{cosa}: non leggibile ({res.stderr.strip() or 'assente'})")
        sys.stdout.write(res.stdout)
        return 0
    # importa
    src = Path(args.file)
    if not src.is_file():
        die(f"file non trovato: {src}")
    testo = src.read_text(encoding="utf-8")
    if not testo.strip():
        die(f"{src} è vuoto: uno strato vuoto non si carica (per toglierlo, cancellalo nel volume)")
    dest = f"{MEMORIA_DIR_NEL_CONTAINER}/{args.strato}.md"
    sh = (f"mkdir -p {MEMORIA_DIR_NEL_CONTAINER} && cat > {dest}.parziale && "
          f"mv -f {dest}.parziale {dest} && wc -c < {dest}")
    res = subprocess.run(memoria_exec_cmd(repo, sh), input=testo, capture_output=True,
                         text=True, check=False, timeout=120)
    if res.returncode != 0:
        die(f"importazione fallita: {res.stderr.strip() or res.stdout.strip()}")
    scritti = int((res.stdout.strip() or "0").split()[-1])
    attesi = len(testo.encode("utf-8"))
    if scritti != attesi:
        die(f"{args.strato}: scritti {scritti} byte, attesi {attesi} — il file nel volume NON è quello")
    ok(f"{args.strato}.md caricato ({scritti} byte) in {MEMORIA_DIR_NEL_CONTAINER}/ — "
       f"`canonico(full=true)` lo restituisce da subito; entra nel backup notturno")
    return 0


# P18 (11/10/2026): il promemoria quotidiano dei secret si può posticipare dalla Mini App
# (scheda Sistema), che scrive questo file in onboarding/: il gateway monta onboarding in
# scrittura, il bot no. Finché `fino_a` è nel futuro, secrets-status non manda il messaggio
# (lo stato si scrive lo stesso, e la pagina /admin/secrets resta vera).
POSTICIPO_SECRETS = "secrets_posticipa.json"
# Il file lo scrive il gateway, che è esposto: il massimo lo decide anche chi legge. La Mini App offre fino a
# 30 giorni; una data più lontana (il 2099) avrebbe zittito il promemoria per sempre. Un giorno di margine
# per gli orologi.
POSTICIPO_MAX_GIORNI = 31


def posticipo_secrets(repo: Path, *, ora: "datetime.datetime | None" = None) -> str | None:
    """`fino_a` del posticipo se vale ancora, altrimenti None (file assente, rotto, scaduto o
    oltre il massimo: in quest'ultimo caso si dice, e il promemoria parte)."""
    import datetime as _dt
    try:
        dati = scambio_leggi_json(repo, POSTICIPO_SECRETS)
        fino = _dt.datetime.fromisoformat(str(dati["fino_a"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    adesso = ora or _dt.datetime.now(_dt.timezone.utc)
    if fino.tzinfo is None:
        fino = fino.replace(tzinfo=_dt.timezone.utc)
    if fino - adesso > _dt.timedelta(days=POSTICIPO_MAX_GIORNI):
        warn(f"il posticipo del promemoria va oltre {POSTICIPO_MAX_GIORNI} giorni: non vale, il promemoria parte")
        return None
    return dati["fino_a"] if fino > adesso else None


def _secret_non_atteso(repo: Path, name: str) -> bool:
    """Un secret che su QUESTA installazione non è atteso: la sua assenza non è un «mancante»."""
    if name == "cloudflared_token" and ingress_profile(repo) != "ingress.cloudflared":
        # 27/09 (audit della doc): è ATTESO solo col profilo Cloudflare. Prima finiva
        # fra i mancanti su ogni altra installazione: un avviso che scatta sempre non
        # si legge più, e copre quello vero.
        return True
    if name == "cf_api_token" and "caddy-dns01" not in enabled_features(repo):
        # stessa ragione: atteso solo con la feature caddy-dns01 dichiarata.
        return True
    return False


def _secrets_dei_file(repo: Path, now: float) -> tuple[list[dict], list[str], list[str]]:
    """I secret di `secrets/` secondo `_SECRET_POLICY`: (voci, scaduti, attesi e mancanti)."""
    items: list[dict] = []
    overdue: list[str] = []
    mancanti: list[str] = []
    for name, fname, label, max_days, auto, note in _SECRET_POLICY:
        p = repo / "secrets" / fname
        if not p.is_file() and _secret_non_atteso(repo, name):
            continue
        if not p.is_file():
            # 🔴 PRIMA QUI C'ERA SOLO `continue`. Un secret ATTESO e ASSENTE è peggio
            # di uno vecchio — quello vecchio almeno esiste — e spariva in silenzio:
            # il riquadro mostrava le righe rimaste e sembrava completo.
            mancanti.append(label)
            continue
        age_days = int((now - p.stat().st_mtime) / 86400)
        is_overdue = age_days > max_days
        items.append({
            "name": name, "label": label, "age_days": age_days, "max_age_days": max_days,
            "overdue": is_overdue, "auto_rotatable": auto, "note": note,
            "last_rotated": datetime.fromtimestamp(p.stat().st_mtime, timezone.utc)
                            .strftime("%Y-%m-%dT%H:%M:%SZ"),
        })
        if is_overdue:
            overdue.append(f"{label} ({age_days}g)")
    return items, overdue, mancanti


def _aggiungi_voce(items: list[dict], overdue: list[str], voce: dict | None) -> None:
    """Una voce che non è un file di `secrets/` (cookie NotebookLM, bypass di cosign), se c'è."""
    if voce is not None:
        items.append(voce)
        if voce["overdue"]:
            overdue.append(f"{voce['label']} ({voce['age_days']}g)")


def _secrets_esito(repo: Path, args, items: list[dict], overdue: list[str],
                   mancanti: list[str]) -> int:
    """Che cosa dire e con che esito uscire: 2 se non si è osservato nessun secret."""
    if not items:
        # 🔴 QUI IL FLUSSO CADEVA NEL RAMO `else` E STAMPAVA «tutti i secret entro la
        # soglia», USCENDO 0 — dopo aver appena detto «nessun secret trovato». Due
        # frasi opposte nello stesso output, e il verde era l'ultima parola.
        # ⭐ È la distinzione che `copertura_backup` (r.1515) fa già in questo file:
        # **None = non misurato ≠ 0 = misurato e vuoto**. Zero secret osservati su
        # una macchina installata non è «sano»: è «non ho potuto guardare» — il caso
        # di H55 (una unit che gira con un `--home` sbagliato, o `secrets/` non
        # attraversabile da quell'utente) è documentato in questo stesso file.
        # 🛡️ Esce 2 e non 1: è il terzo stato, «non eseguibile», lo stesso modello di
        # `prova-8` — così l'unit systemd risulta fallita e la cosa è VISIBILE,
        # invece di essere un verde che nessuno rilegge.
        warn("nessun secret trovato in secrets/ — stato NON MISURATO, non «sano»")
        if args.notify:
            telegram_notify(repo, "🔑 vps1777 — secrets-status non ha trovato NESSUN "
                                  "secret: non è «tutto a posto», è che non ha potuto "
                                  "guardare (percorso sbagliato o permessi).")
        return 2
    if overdue:
        warn(f"da ruotare: {', '.join(overdue)}")
        posticipo = posticipo_secrets(repo) if args.notify else None
        if posticipo:
            log(f"promemoria posticipato dalla Mini App fino a {posticipo}: niente Telegram")
        elif args.notify:
            telegram_notify(repo, "🔑 vps1777 — secret da ruotare:\n• " + "\n• ".join(overdue)
                            + "\n\nSe lo farai più avanti: Pannello → Sistema → Posticipa.",
                            vista="sistema")
    elif mancanti:
        # i presenti sono entro la soglia, ma di quelli che mancano non si sa niente: «tutti a
        # posto» sarebbe falso. Si esce 0 lo stesso (scelta già presa e provata: con almeno un
        # secret osservato il comando resta eseguibile; i mancanti stanno nello stato e nel pannello).
        warn(f"secret attesi e non trovati: {', '.join(mancanti)} — gli altri sono entro la soglia")
    else:
        ok("tutti i secret entro la soglia")
    return 0


def cmd_secrets_status(repo: Path, args) -> int:
    """Età e scadenze dei secret. Scrive onboarding/secrets_status.json (letto
    dalla pagina /admin/secrets) e — con --notify — avvisa su Telegram quelli
    scaduti. L'età deriva dall'mtime del file (riscritto a ogni rotazione)."""
    import time as _t
    now = _t.time()
    items, overdue, mancanti = _secrets_dei_file(repo, now)
    # H37: freschezza cookie NotebookLM (volume nlm-auth, non un file secrets/).
    # Best-effort: se il profilo non è ancora caricato o docker non c'è, si salta.
    _aggiungi_voce(items, overdue, nlm_cookie_status(repo))
    # H49 ③: non è un secret in secrets/ — è un interruttore di sicurezza lasciato
    # aperto. Sta QUI e non in un check nuovo perché questa è già la pagina delle
    # cose che scadono e vanno rimesse a posto, ha già il suo timer (giornaliero dalla 0.41.1, prima settimanale) e
    # il suo canale Telegram: un promemoria in più non merita un timer in più.
    _aggiungi_voce(items, overdue, cosign_bypass_status(repo))
    status = {"checked_at": now_iso(), "secrets": items, "mancanti": mancanti}
    try:
        scambio_scrivi(repo, "secrets_status.json", json.dumps(status, indent=2))
    except OSError as exc:
        warn(f"scrittura secrets_status.json fallita: {exc}")

    for it in items:
        mark = "⚠️  SCADUTO" if it["overdue"] else "ok"
        # `age_days` può essere None: «attivo, ma non so da quando» (marcatore
        # illeggibile). Si stampa `  ??` invece di rompere la riga — e la nota
        # accanto dice cosa fare. Un'età che non si sa non è un'età zero.
        eta = "  ??" if it["age_days"] is None else f"{it['age_days']:>4}"
        log(f"{it['label']:<22} {eta}g / max {it['max_age_days']}g  [{mark}]")
    if mancanti:
        warn(f"secret ATTESI e NON trovati ({len(mancanti)}): {', '.join(mancanti)}")
    return _secrets_esito(repo, args, items, overdue, mancanti)


# ─────────────────────────────────────────── main

def build_parser() -> "argparse.ArgumentParser":
    """Il parser completo della CLI. Estratto da main() perché serve a due
    chiamanti: main() per eseguire, cmd_help() per stampare l'aiuto di un
    sotto-comando senza duplicare una riga. La guida con gli esempi è docs/CLI.md
    (un test la tiene allineata a questo elenco: comando nuovo → doc nuova)."""
    parser = argparse.ArgumentParser(
        prog="vps1777", description="canale di aggiornamento controllato vps1777",
        epilog="guida completa con esempi: docs/CLI.md (nel repo) · `vps1777 help <comando>` per il dettaglio")
    parser.add_argument("--home", help="root del repo sulla VPS (default: $VPS1777_HOME, poi /home/vps1777/vps1777, poi la cartella corrente)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("canale-verifica",
                       help="giudica un canale.json già sul disco (firma e scadenza), senza rete")
    p.add_argument("canale", help="il file canale.json; la firma sta accanto, in <file>.sig")
    p.add_argument("--chiave-pubblica", metavar="FILE",
                   help="SOLO per le prove: verifica con questa chiave invece che con la firma del workflow")

    p = sub.add_parser("check", help="controlla l'ultima release")
    p.add_argument("--notify", action="store_true", help="notifica Telegram se c'è una versione nuova")

    p = sub.add_parser("update", help="aggiorna alla release più recente (o --version)")
    p.add_argument("--version", help="target esplicito (vX.Y.Z), es. per le rc")
    p.add_argument("--yes", action="store_true", help="nessuna conferma")
    p.add_argument("--from-intent", help="path dell'intent file scritto dal pulsante admin")
    p.add_argument("--eta-minima", type=float, metavar="ORE",
                   help="installa l'ultima release solo se pubblicata da almeno ORE ore "
                        "(la usa il timer dell'auto-update: 48); ignorato con --version")
    p.add_argument("--require-cosign", action="store_true",
                   help="(ridondante: la verifica cosign è già obbligatoria di default)")
    p.add_argument("--no-require-cosign", action="store_true",
                   help="VIA D'EMERGENZA: salta la verifica firma cosign (sconsigliato)")
    p.add_argument("--skip-self-update", action="store_true", help=argparse.SUPPRESS)

    p = sub.add_parser("rollback", help="torna alla versione precedente")
    p.add_argument("--with-data", action="store_true", help="ripristina anche i volumi dallo snapshot")
    p.add_argument("--yes", action="store_true")

    p = sub.add_parser("unit-installa",
                       help="dopo un ripristino su una macchina nuova: rimette la CLI in "
                            "/usr/local/bin e le unit systemd (non tocca stack, .env, dati)")
    p.add_argument("--yes", action="store_true",
                   help="nessuna conferma se la cartella non è ferma su un rilascio, non è un clone git, o è a una versione diversa dallo stack")
    p.add_argument("--accendi-tutte", action="store_true",
                   help="accende tutte le unit di base, anche quelle che c'erano già (di norma restano com'erano)")
    p.add_argument("--sostituisci-cli", action="store_true",
                   help="sostituisce una CLI già presente e diversa con quella di questa cartella")
    p.add_argument("--sposta-da-altro-repo", action="store_true",
                   help="procede anche se le unit installate appartengono a un'altra cartella del prodotto")

    p = sub.add_parser("status", help="stato del canale update")
    p.add_argument("--json", action="store_true")
    p.add_argument("--probe", action="store_true", help="interroga anche i container")

    sub.add_parser("version", help="versioni deployate (tag + container)")

    sub.add_parser("up", help="riavvia lo stack che c'è con gli overlay delle feature "
                              "dichiarate (non scarica, non cambia versione)")

    p = sub.add_parser("porta", help="dice se la 8080 risponde in HTTP anche fuori dalla macchina (0 no, 1 sì, 2 non misurato)")
    p.add_argument("--chiudi", action="store_true",
                   help="la lega alla macchina stessa, se l'indirizzo HTTPS risponde; se poi non risponde torna com'era")

    p = sub.add_parser("migrate", help="runner migrazioni")
    p.add_argument("--pending", action="store_true", help="elenca le pendenti")
    p.add_argument("--run", action="store_true", help="applica le pendenti")

    p = sub.add_parser("bootstrap", help="cutover one-shot da installazione legacy")
    p.add_argument("--bundle", help="dir del bundle estratto (default: auto-detect)")
    p.add_argument("--yes", action="store_true")

    p = sub.add_parser("archive-ingest", help="indicizza un file nell'archivio (testo: diretto; scansioni: via NotebookLM)")
    p.add_argument("file", nargs="?",
                   help="file da indicizzare (testo → diretto; PDF-immagine/scansione/audio → NotebookLM)")
    p.add_argument("--artefatto", metavar="NOME",
                   help="invece di un file: un artefatto già scaricato in nb1777 (studio_download), "
                        "es. un podcast dello Studio")
    p.add_argument("--db", help="nome del DB archivio (default: dal nome file)")
    p.add_argument("--project", help="etichetta progetto (default: nome DB)")
    p.add_argument("--verify", action="store_true", help="chiedi a NotebookLM di verificare la trascrizione")
    p.add_argument("--nlm", action="store_true",
                   help="forza il giro NotebookLM anche su file testuali (default: il testo va diretto, #285)")

    p = sub.add_parser("archive-retag", help="ri-classifica `voice` sui DB dell'archivio (a secco di default)")
    p.add_argument("--db", help="un solo DB (nome senza .db); default: tutti")
    p.add_argument("--scrivi", action="store_true",
                   help="applica davvero. Senza, stampa solo il delta e non tocca nulla.")

    p = sub.add_parser("indice-modello",
                       help="scarica e verifica il modello della ricerca per senso (nel volume o in --dest)")
    p.add_argument("--dest", help="scarica in questa cartella invece che nel volume (sul PC, per costruire l'indice)")
    p.add_argument("--sostituisci", action="store_true",
                   help="sostituisce un modello diverso già presente (l'indice legato a quello andrà ricostruito)")

    p = sub.add_parser("indice-notturno",
                       help="aggiorna gli indici della ricerca per senso dei DB cambiati (lo lancia il timer)")
    p.add_argument("--db", help="un solo DB (nome senza .db)")
    p.add_argument("--tutti", action="store_true",
                   help="anche gli indici già allineati (per provarlo: il costruttore non ricalcola niente)")
    p.add_argument("--temi", action="store_true",
                   help="ricalcola adesso la mappa dei temi (ARCHIVE_TEMI_DB nel .env)")
    p.add_argument("--temi-da-zero", action="store_true",
                   help="ricalcola la mappa da zero: i temi cambiano, e i marchi vanno riguardati")
    p.add_argument("--accoda", nargs="+", metavar="DB",
                   help="mette in coda la prima costruzione dell'indice (o il suo rifacimento): la fa il giro, a tratti")
    p.add_argument("--senza-riuso", action="store_true",
                   help="con --accoda: rifà l'indice da zero e calcola tutto, senza copiare vettori dagli altri indici "
                        "(per un indice di cui non ti fidi)")
    p.add_argument("--togli", nargs="+", metavar="DB", help="toglie dalla coda")
    p.add_argument("--coda", action="store_true", help="mostra la coda, e com'è andato l'ultimo tratto")
    p.add_argument("--di-giorno", choices=("si", "no"),
                   help="finché c'è una coda, il giro va avanti anche di giorno (scrive ARCHIVE_INDICE_DI_GIORNO nel .env)")
    p.add_argument("--abilita", action="store_true", help=f"accende {TIMER_INDICE}")
    p.add_argument("--disabilita", action="store_true", help=f"spegne {TIMER_INDICE}")

    sub.add_parser("ingest-coda",
                   help="indicizza i file messi in coda da /admin/archive (lo lancia vps1777-ingest.path)")

    p = sub.add_parser("archive-migra",
                       help="migra le colonne derivate dei DB già caricati (a secco di default)")
    p.add_argument("--db", help="un solo DB (nome senza .db); default: tutti")
    p.add_argument("--scrivi", action="store_true",
                   help="applica davvero. Senza, stampa solo il delta e non tocca nulla.")
    p.add_argument("--telegram", action="store_true",
                   help="lo speaker di un gruppo Telegram già caricato: il proprietario "
                        "(ARCHIVE_TELEGRAM_PROPRIETARIO nel .env) 'human', gli altri "
                        "'other'. Vuole --db.")

    p = sub.add_parser("campanello",
                       help="un messaggio a Neo su Telegram col conto delle «cose da fare» (uno per giro)")
    p.add_argument("--pagine", type=int, required=True, help="pagine sulla frontiera")
    p.add_argument("--decisioni", type=int, required=True, help="decisioni sulla frontiera")
    p.add_argument("--rossi", type=int, default=0, help="posti rossi")
    p.add_argument("--url", required=True, help="il link della porta (https://claude.ai/…)")
    p.add_argument("--quando", default="", help="l'ora della cottura (ISO), solo per lo stato")
    p.add_argument("--prova", action="store_true", help="stampa il messaggio senza mandarlo")
    sub.add_parser("login-codice",
                   help="un codice monouso per entrare in /admin quando la conferma su Telegram non arriva")
    p = sub.add_parser("avvisa-fallimento",
                       help="dice su Telegram che una unit systemd è fallita (usato da OnFailure=)")
    p.add_argument("--unit", required=True, help="nome della unit fallita (il segnaposto %%n di systemd)")
    p.add_argument("--righe", type=int, default=12, help="quante righe di journal allegare")
    p = sub.add_parser("secrets-status", help="età e scadenze dei secret (+ notifica Telegram)")
    p.add_argument("--notify", action="store_true", help="notifica Telegram i secret scaduti")
    p = sub.add_parser("memoria", help="memoria 1777: strati locali (fatti/errata) e stato del canonico")
    azioni = p.add_subparsers(dest="azione", required=True)
    azioni.add_parser("stato", help="versione della disciplina, strati presenti, ack cloud")
    pi = azioni.add_parser("importa", help="carica (sostituisce) uno strato locale nel volume di nb1777-mcp")
    pi.add_argument("strato", choices=MEMORIA_STRATI)
    pi.add_argument("file", help="il .md da caricare (parti da services/nb1777-mcp/app/memoria_1777/<strato>.esempio.md)")
    pm = azioni.add_parser("mostra", help="stampa la disciplina o uno strato")
    pm.add_argument("cosa", choices=("disciplina", *MEMORIA_STRATI))

    p = sub.add_parser("help", help="quest'aiuto; `vps1777 help <comando>` per il dettaglio di un comando")
    p.add_argument("comando", nargs="?", help="il comando di cui vuoi l'aiuto")
    return parser


def cmd_help(repo: Path, args) -> int:
    """`vps1777 help [comando]` — la via lunga di `--help`, per chi non la conosce.
    Riusa il parser vero (build_parser): l'aiuto stampato è per costruzione quello
    del codice, non una copia che invecchia. La guida con gli esempi: docs/CLI.md."""
    parser = build_parser()
    try:
        if getattr(args, "comando", None):
            parser.parse_args([args.comando, "--help"])
        else:
            parser.parse_args(["--help"])
    except SystemExit as e:
        return int(e.code or 0)
    return 0


_REPO_RISOLTO: Path | None = None
_COMANDO_RISOLTO: str | None = None


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    repo = find_repo(args.home)
    global _REPO_RISOLTO, _COMANDO_RISOLTO
    _REPO_RISOLTO = repo        # per l'avviso finale di `_esci`: lo stesso repo, anche con --home
    _COMANDO_RISOLTO = args.cmd  # per decidere se un'uscita secca va avvisata
    os.chdir(repo)
    # Appena il repo è noto, `log`/`ok`/`warn`/`die` e le notifiche smettono di
    # poter stampare un segreto. Prima di qui `_redigi` è un no-op — dichiarato
    # in `arma_redazione`: a quel punto non ne abbiamo ancora letto nessuno.
    arma_redazione(repo)

    handlers = {"check": cmd_check_in_fila, "update": cmd_update, "rollback": cmd_rollback,
                "status": cmd_status, "version": cmd_version, "up": cmd_up,
                "migrate": cmd_migrate, "bootstrap": cmd_bootstrap,
                "archive-ingest": cmd_archive_ingest,
                "archive-retag": cmd_archive_retag,
                "archive-migra": cmd_archive_migra,
                "indice-modello": cmd_indice_modello,
                "indice-notturno": cmd_indice_notturno,
                "ingest-coda": cmd_ingest_coda,
                "secrets-status": cmd_secrets_status,
                "memoria": cmd_memoria, "help": cmd_help,
                "canale-verifica": cmd_canale_verifica,
                "unit-installa": cmd_unit_installa,
                "avvisa-fallimento": cmd_avvisa_fallimento,
                "campanello": cmd_campanello,
                "login-codice": cmd_login_codice,
                "porta": cmd_porta}
    try:
        return handlers[args.cmd](repo, args)
    except KeyboardInterrupt:
        die("interrotto", voluta=True)
        return 130


# ── L'AUTO-UPDATE NON DEVE FALLIRE IN SILENZIO ───────────────────────────────────
# 🔴 MISURATO il 03/08 (b82df434): il timer dell'auto-update è fallito alle 04:32, la
#   macchina è rimasta alla 0.40.14 con il bundle della 0.41.0 già scaricato — e
#   **nessuno l'ha saputo per dieci ore**. L'ha scoperto lei andando a guardare il
#   journal, non un avviso.
#   ⇒ Un auto-update che non aggiorna E NON LO DICE è peggio di un auto-update
#     assente: il secondo lo si sa, e si aggiorna a mano.
#
# 🔑 PERCHÉ QUI E NON `OnFailure=` NELLA UNIT, che sarebbe la via systemd-nativa:
#   le unit nascono da TRE installer e il loro elenco vive in almeno tre posti
#   (`setup.sh:356`, `deploy.sh`, `features.yaml:133`). Aggiungere una unit
#   destinataria significa toccarli tutti — ed è la classe che oggi abbiamo curato
#   per la quarta volta sullo stesso blocco di hardening. **Qui è UN punto, e copre
#   ogni modo di lanciare il comando: il timer, la mano, il pulsante admin.**
#   ⚠️ `OnFailure=` resta migliore su un asse: prende anche il caso in cui il
#     processo muoia senza arrivare a questa riga (OOM, SIGKILL, timeout di
#     systemd). *Questa cura NON lo copre, e non è un dettaglio: è il caso in cui
#     la macchina sta peggio.* Voce da aprire, non silenzio.
#
# 🛡️ E l'avviso NON deve poter rompere il comando: se la notifica fallisce (rete giù,
#   token assente, bot irraggiungibile) l'esito dell'update resta quello vero. *Un
#   canale d'allarme che fa fallire ciò che sorveglia trasforma un problema in due.*
def _esci(codice: int) -> None:
    # 🤝 SOTTO systemd QUESTO AVVISO TACE, e la ragione è una partizione concordata con
    #   `b82df434` (PR #100): lì l'avviso lo manda `OnFailure=` — che copre di più,
    #   perché systemd sa che una unit è fallita **qualunque sia la ragione**, incluso
    #   un crash che non arriva mai a questa riga (OOM, SIGKILL, timeout).
    #   ⇒ Qui resta il caso che `OnFailure=` NON copre: il comando lanciato **a mano**.
    #     È come Neo lancerà l'update stasera, e senza questo ramo tornerebbe muto.
    #
    # 🔴 E LA PARTIZIONE È SICURA SOLO SOTTO UNA CONDIZIONE, che non è mia e non è
    #   un'assunzione: **ogni unit che chiama questa CLI deve avere `OnFailure=`.**
    #   Senza, il mio avviso tace e nessun altro parla — cioè due cure CORRETTE,
    #   messe insieme, aprirebbero il buco che entrambe curano.
    #   ⭐ La condizione è imposta da `tools/tests/test_avvisa_fallimento.py`
    #     (`test_OGNI_unit_che_chiama_la_CLI_ha_un_OnFailure`), che guarda la RELAZIONE
    #     e non una lista di nomi: una lista invecchierebbe al primo servizio nuovo.
    #
    # ⚠️ `INVOCATION_ID` è messo da systemd in ogni unit che esegue, e da nessun altro:
    #   è il segnale che il comando NON è stato lanciato da una persona. Non si guarda
    #   il TTY — un `vps1777 update` in una pipe o in uno script di Neo non ha un TTY
    #   e resterebbe muto, che è il caso in cui l'avviso serve di più.
    sotto_systemd = bool(os.environ.get("INVOCATION_ID"))
    # `canale-verifica` GIUDICA un file: l'1 è la sua risposta («rifiutato»), non un guasto da avvisare
    giudizio = len(sys.argv) > 1 and "canale-verifica" in sys.argv[1:3]
    if codice != 0 and not sotto_systemd and not giudizio:
        cmd = " ".join(sys.argv[1:]) or "(nessun argomento)"
        try:
            telegram_notify(
                # il repo che `main()` ha già risolto (con `--home` se c'era): prima si
                # ricercava da capo senza `--home`, e l'avviso poteva partire col token di
                # un altro repo
                _REPO_RISOLTO or find_repo(None),
                # Qui si arriva SOLO a mano (sotto systemd avvisa OnFailure=): il
                # dettaglio sta nel terminale, non nel journal di una unit.
                f"🔴 vps1777 — «{cmd}» è USCITO {codice} (lanciato a mano).\n"
                f"Se era un update: la macchina NON è stata aggiornata. Di norma resta alla "
                f"versione precedente; se l'output parla di rollback fallito, lo stato va "
                f"guardato a mano (`vps1777 status --probe`).\n"
                f"Dettaglio: nell'output del terminale da cui l'hai lanciato (per un "
                f"update anche onboarding/update_journal.ndjson). Non in journalctl: "
                f"lanciata a mano, la CLI non scrive nel journal di systemd.",
            )
        except Exception:                                          # noqa: BLE001
            # Volutamente muto e volutamente LARGO: qualunque cosa vada storta
            # nell'avviso, l'esito che conta è `codice`. Un except stretto qui
            # sceglierebbe quali guasti dell'allarme possono rompere il comando —
            # e non c'è nessun guasto dell'allarme che debba poterlo fare.
            pass
    sys.exit(codice)


# ── LE USCITE SECCHE (01/12/2026, rilievo A9 della rilettura del 28/11) ──────────────────
# `die()` esce con `sys.exit`: l'eccezione scavalcava `_esci(main())` e l'avviso «USCITO n»
# non partiva. Un update lanciato a mano che si fermava presto (manca un file, una verifica
# fallisce prima di cominciare) restava muto su Telegram, mentre il commento sopra `_esci`
# prometteva «ogni modo di lanciare il comando».
# Scelta di chi possiede la macchina (2026-11-30-soglia-avvisi-uscite-per-errore): avvisano
# le uscite secche dei SOLI comandi che cambiano la macchina. NON avvisano:
# · un comando scritto male o un aiuto: escono dentro `parse_args`, prima che il comando sia noto;
# · un'uscita VOLUTA: il «no» a una conferma, un Ctrl-C (`die(..., voluta=True)`);
# · il lucchetto occupato (75): c'è già un altro lavoro in corso, non è un guasto di questo;
# · i comandi di sola lettura o di servizio: il loro errore resta nel terminale.
# UN'ECCEZIONE NON GESTITA dentro uno di quei comandi (un KeyError, un OSError che nessuno
# cattura) scavalcava `_esci` allo stesso modo, ed è l'uscita per errore più «per errore» di
# tutte (dalla rilettura della cura): ora la traccia si stampa com'era e il comando esce 1
# passando da `_esci`. Per gli altri comandi l'eccezione prosegue com'era. Il Ctrl-C non è
# un `Exception` e non entra qui.
# Il ripristino dei dati passa da qui come `rollback --with-data`; il ripristino di un backup
# con `tools/restore.sh` è uno script a parte e NON passa da questa CLI.
COMANDI_CHE_CAMBIANO_LA_MACCHINA = frozenset({"update", "rollback"})


def _uscita_secca_da_avvisare(codice: int) -> bool:
    return (codice not in (0, ESITO_LOCK_OCCUPATO) and not _USCITA_VOLUTA
            and _COMANDO_RISOLTO in COMANDI_CHE_CAMBIANO_LA_MACCHINA)


def _main_con_le_uscite_secche() -> int:
    """`main()`, ma un'uscita secca che va avvisata torna come codice invece di scavalcare
    `_esci`. Tutte le altre uscite proseguono com'erano."""
    try:
        return main()
    except SystemExit as e:
        if e.code is None or isinstance(e.code, int):
            codice = int(e.code or 0)
        else:
            codice = 1            # `raise SystemExit("testo")`: Python stamperebbe il testo e uscirebbe 1
        if not _uscita_secca_da_avvisare(codice):
            raise
        if not isinstance(e.code, int):
            print(_redigi(str(e.code)), file=sys.stderr, flush=True)
        return codice
    except Exception:                                              # noqa: BLE001
        if not _uscita_secca_da_avvisare(1):
            raise
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    _esci(_main_con_le_uscite_secche())
