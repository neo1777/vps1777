"""
engine.py — motore di deploy cross-OS via SSH (paramiko).

Esegue gli stessi step di deploy.sh ma **direttamente sulla VPS via SSH**,
orchestrati da Python. Il PC esegue solo Python: niente bash, niente sshpass.
Gira identico su Windows / Mac / Linux.

La VPS è Linux e riceve comandi shell standard; l'upload del repo avviene
via SFTP (tar in memoria).

Usato da installer.py. Richiede paramiko.
"""
from __future__ import annotations

import io
import json
import os
import re
import hashlib
import shlex
import socket
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Generator, Iterator

import paramiko

REPO = Path(__file__).resolve().parent.parent
COMPOSE_VERSION = "v2.32.4"
# Impronte pubblicate accanto al binario (`docker-compose-linux-<arch>.sha256`): le stesse di
# deploy.sh. Il plugin si installa da root: senza impronta ci si fidava del trasporto (21/11/2026).
COMPOSE_SHA256 = {"x86_64": "ed1917fb54db184192ea9d0717bcd59e3662ea79db48bff36d3475516c480a6b",
                  "aarch64": "0c4591cf3b1ed039adcd803dbbeddf757375fc08c11245b0154135f838495a2f"}
OPERATOR_USER = "vps1777"
REMOTE_DIR = f"/home/{OPERATOR_USER}/vps1777"

# Tag usato per il nodo VPS nel tailnet. Deve combaciare col tag assegnato
# all'OAuth client in fase di creazione (vedi checklist nella UI). Il nodeAttr
# "funnel" viene concesso a questo tag nell'ACL → il Funnel HTTPS si attiva.
TS_TAG = "tag:vps1777"
TS_API = "https://api.tailscale.com/api/v2"

# Repo GitHub delle release (immagini ghcr + runtime bundle)
GITHUB_REPO = "neo1777/vps1777"

# ── Chiave age per il backup cifrato — la parte che nasce SUL PC ──────────────
# deploy.sh la allestisce dal 0.4x (genera sul PC, manda SOLO il recipient); il
# grafico si limitava all'avviso nel referto — la classe «la cura in UNA via»,
# stavolta a parti invertite rispetto a #208, e trovata come le altre dal
# collaudo vergine (27/08): primo `vps1777 update` fermo fail-safe sul backup.
# Qui il grafico raggiunge deploy.sh, con un fallback in più: se `age-keygen`
# manca sul PC, la coppia nasce in Python (X25519 via cryptography — dipendenza
# di paramiko, quindi c'è — + bech32 BIP173 qui sotto). La correttezza non è
# affidata alla speranza: il golden test confronta la derivazione con una coppia
# generata da age-keygen vero, e step_age fa un round-trip `age -r` SULLA VPS
# prima di dichiarare il recipient buono.
_B32 = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _b32_polymod(values: list[int]) -> int:
    gen = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    chk = 1
    for v in values:
        b = chk >> 25
        chk = (chk & 0x1FFFFFF) << 5 ^ v
        for i in range(5):
            chk ^= gen[i] if ((b >> i) & 1) else 0
    return chk


def _b32_hrp_expand(hrp: str) -> list[int]:
    return [ord(x) >> 5 for x in hrp] + [0] + [ord(x) & 31 for x in hrp]


def _b32_convert(data: list[int] | bytes, frombits: int, tobits: int,
                 pad: bool = True) -> list[int]:
    acc = bits = 0
    out: list[int] = []
    maxv = (1 << tobits) - 1
    for value in data:
        acc = (acc << frombits) | value
        bits += frombits
        while bits >= tobits:
            bits -= tobits
            out.append((acc >> bits) & maxv)
    if pad and bits:
        out.append((acc << (tobits - bits)) & maxv)
    return out


def bech32_encode(hrp: str, payload: bytes) -> str:
    data = _b32_convert(payload, 8, 5)
    pm = _b32_polymod(_b32_hrp_expand(hrp) + data + [0] * 6) ^ 1
    chk = [(pm >> 5 * (5 - i)) & 31 for i in range(6)]
    return hrp + "1" + "".join(_B32[d] for d in data + chk)


def age_keypair_python() -> tuple[str, str]:
    """(privata 'AGE-SECRET-KEY-1…', pubblica 'age1…') — nate QUI, sul PC."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    priv = X25519PrivateKey.generate()
    raw_priv = priv.private_bytes(serialization.Encoding.Raw,
                                  serialization.PrivateFormat.Raw,
                                  serialization.NoEncryption())
    raw_pub = priv.public_key().public_bytes(serialization.Encoding.Raw,
                                             serialization.PublicFormat.Raw)
    return (bech32_encode("age-secret-key-", raw_priv).upper(),
            bech32_encode("age", raw_pub))


def age_ensure_keypair_on_pc() -> tuple[str, str, str]:
    """Riusa o crea la coppia age del PC. Ritorna (pubblica, path, come).

    Stesso file di deploy.sh — ~/.config/vps1777/age-key.txt — così le due vie
    dal PC condividono la chiave invece di seminarne due. `come` è per il log:
    'riusata' | 'age-keygen' | 'python'."""
    import re
    import subprocess
    key_dir = Path(os.environ.get("XDG_CONFIG_HOME",
                                  Path.home() / ".config")) / "vps1777"
    key_file = key_dir / "age-key.txt"
    if key_file.is_file():
        m = re.search(r"^# public key: (age1[a-z0-9]+)$",
                      key_file.read_text(), re.M)
        if m:
            return m.group(1), str(key_file), "riusata"
        # Il file C'È ma non porta la riga «# public key:» (una chiave messa a mano, o un
        # file rovinato). Prima si cadeva nel ramo di creazione, che lo SOVRASCRIVEVA: se
        # dentro c'era la chiave dei backup già fatti, quei backup non si aprivano più.
        # Si prova a ricavarne la pubblica; se non si riesce ci si ferma, senza toccarlo.
        try:
            pub = subprocess.run(["age-keygen", "-y", str(key_file)], check=True,
                                 capture_output=True, timeout=15, text=True).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pub = ""
        if pub.startswith("age1"):
            return pub, str(key_file), "riusata"
        raise DeployError(
            f"{key_file} esiste ma non riesco a leggerne la chiave pubblica: NON lo tocco "
            "(potrebbe essere la chiave dei tuoi backup). Spostalo altrove, o aggiungi in "
            "testa la riga «# public key: age1…», e rilancia.")
    key_dir.mkdir(parents=True, exist_ok=True)
    key_dir.chmod(0o700)
    try:
        # Una chiave classica, chiesta per nome: dalla 1.4 `age-keygen` ne crea di default una
        # ibrida, che l'`age` delle distribuzioni stabili non conosce (vedi deploy.sh). Un
        # age-keygen più vecchio non ha l'opzione, ed esce ≠ 0 senza scrivere: si richiede senza.
        for opzioni in (["-pq=false"], []):
            fatto = subprocess.run(["age-keygen", *opzioni, "-o", str(key_file)], check=not opzioni,
                                   capture_output=True, timeout=15)
            if fatto.returncode == 0:
                break
        key_file.chmod(0o600)
        pub = subprocess.run(["age-keygen", "-y", str(key_file)], check=True,
                             capture_output=True, timeout=15,
                             text=True).stdout.strip()
        return pub, str(key_file), "age-keygen"
    except (OSError, subprocess.SubprocessError):
        sec, pub = age_keypair_python()
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        # creazione ESCLUSIVA e già a 600: se nel frattempo il file è comparso non lo si
        # sovrascrive (age-keygen qui sopra può averne lasciato uno a metà: quello si toglie
        # solo se è vuoto).
        if key_file.exists() and key_file.stat().st_size == 0:
            key_file.unlink()
        fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(f"# created: {stamp}\n# public key: {pub}\n{sec}\n")
        return pub, str(key_file), "python"


class ReleaseNonInterrogabile(RuntimeError):
    """GitHub non ha risposto: NON sappiamo se una release ci sia o no.

    Diverso da «GitHub ha risposto e non ce n'è nessuna», che è `''`. La
    differenza conta perché il ramo «nessuna» fa scivolare l'installazione sulla
    build locale, che non passa dalla verifica della firma.
    """


def latest_release_version(prerelease: bool = False) -> str:
    """Ultima release pubblicata (dal PC dell'installer).

    Ritorna '' SOLO quando GitHub ha risposto e non c'è nessuna release.
    Se la domanda non ha avuto risposta (rete, DNS, proxy, rate-limit 403 a 60
    req/h per IP non autenticato, 5xx, JSON inatteso) solleva
    `ReleaseNonInterrogabile`: prima anche quel caso tornava '', e il docstring
    stesso — «'' se nessuna» — dichiarava la conflazione senza vederla.

    L'installer produzione installa SEMPRE una release taggata (modello pull,
    mai build sulla VPS 4GB). prerelease=True serve solo ai test rc.
    """
    try:
        if prerelease:
            url = f"https://api.github.com/repos/{GITHUB_REPO}/releases?per_page=1"
            obj, _ = _http_json(url, headers={"User-Agent": "vps1777-installer"})
            return str(obj[0]["tag_name"]).lstrip("v") if obj else ""
        url = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
        obj, _ = _http_json(url, headers={"User-Agent": "vps1777-installer"})
        return str(obj.get("tag_name", "")).lstrip("v")
    except (urllib.error.URLError, urllib.error.HTTPError, OSError, KeyError,
            IndexError, TypeError, json.JSONDecodeError) as exc:
        raise ReleaseNonInterrogabile(
            f"{type(exc).__name__}: {exc}") from exc


# ── Provisioning Tailscale via OAuth client (gira sul PC, non sulla VPS) ────
# Il client-secret OAuth resta in locale: lo usiamo per (1) ottenere un token,
# (2) scrivere il nodeAttr funnel nell'ACL, (3) generare una auth-key taggata
# single-use. Solo quella key viene poi scritta in .env sulla VPS.

def _http_json(url: str, *, token: str = "", data: bytes | None = None,
               headers: dict | None = None, method: str = "GET", timeout: int = 30):
    """Chiamata HTTP JSON minimale (stdlib). Ritorna (obj, etag)."""
    h = {"Accept": "application/json"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        etag = r.headers.get("ETag", "")
        obj = json.loads(body) if body.strip() else {}
        return obj, etag


def _httperr(e: Exception) -> str:
    """Estrae un messaggio leggibile da una HTTPError (corpo JSON o testo)."""
    if isinstance(e, urllib.error.HTTPError):
        try:
            detail = e.read().decode("utf-8", "replace")
        except Exception:
            detail = ""
        msg = detail.strip()
        try:
            j = json.loads(detail)
            msg = j.get("message") or j.get("error") or detail
        except Exception:
            pass
        return f"HTTP {e.code}: {msg[:200]}"
    return str(e)


def _ts_oauth_token(client_id: str, client_secret: str) -> str:
    data = urllib.parse.urlencode({"client_id": client_id, "client_secret": client_secret}).encode()
    obj, _ = _http_json(f"{TS_API}/oauth/token", data=data, method="POST",
                        headers={"Content-Type": "application/x-www-form-urlencoded"})
    tok = obj.get("access_token", "")
    if not tok:
        raise RuntimeError("token OAuth assente nella risposta")
    return tok


def _ts_ensure_funnel_attr(policy: dict, tag: str) -> bool:
    """Aggiunge il nodeAttr funnel per `tag` se manca. Ritorna True se modifica."""
    attrs = policy.setdefault("nodeAttrs", [])
    for a in attrs:
        if tag in (a.get("target") or []) and "funnel" in (a.get("attr") or []):
            return False
    attrs.append({"target": [tag], "attr": ["funnel"]})
    # tagOwners: di norma già creato dalla console quando si fa l'OAuth client.
    owners = policy.setdefault("tagOwners", {})
    owners.setdefault(tag, ["autogroup:admin"])
    return True


def _ts_create_authkey(token: str, tag: str) -> str:
    payload = {
        "capabilities": {"devices": {"create": {
            "reusable": False, "ephemeral": False, "preauthorized": True, "tags": [tag],
        }}},
        "expirySeconds": 86400,  # finestra per il primo login (key single-use)
        "description": "vps1777 installer",
    }
    obj, _ = _http_json(f"{TS_API}/tailnet/-/keys", token=token,
                        data=json.dumps(payload).encode(), method="POST",
                        headers={"Content-Type": "application/json"})
    key = obj.get("key", "")
    if not key:
        raise RuntimeError("auth-key assente nella risposta")
    return key

# Cartelle/file da NON includere nel tar caricato sulla VPS
# (var/ e releases/ sono runtime del canale self-update: esistono solo sulla VPS)
TAR_EXCLUDE = {
    ".git", "__pycache__", ".venv", "node_modules", "backups",
    "onboarding", "var", "releases", ".pytest_cache", ".ruff_cache", ".mypy_cache",
}


def _excluded(name: str) -> bool:
    parts = Path(name).parts
    if any(p in TAR_EXCLUDE for p in parts):
        return True
    if name.endswith((".pyc", ".pyo")):
        return True
    # il .env di QUESTA macchina: ha i suoi valori, e quello della VPS lo scrive l'installazione (deploy.sh fa lo stesso)
    if Path(name).name == ".env" or (Path(name).name.startswith(".env.") and Path(name).name != ".env.example"):
        return True
    # secret in chiaro: non li carichiamo (vengono generati sulla VPS)
    if "secrets" in parts and name.endswith(".txt"):
        return True
    return False


def _make_repo_tar() -> bytes:
    """Crea in memoria un tar.gz del repo, escludendo ciò che non serve."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path in sorted(REPO.rglob("*")):
            rel = path.relative_to(REPO).as_posix()
            if _excluded(rel):
                continue
            if path.is_file() or path.is_dir():
                tar.add(str(path), arcname=rel, recursive=False)
    return buf.getvalue()


# Tempo massimo di UN comando remoto in streaming (secondi). Largo apposta: la build locale
# su una VPS piccola è il comando più lungo. Si cambia con VPS1777_INSTALLER_CMD_TIMEOUT_S.
CMD_TIMEOUT_S = int(os.environ.get("VPS1777_INSTALLER_CMD_TIMEOUT_S", "7200"))
# Tempo massimo per CONSEGNARE uno script allo stdin del comando remoto (secondi). L'invio è
# bloccante: se il remoto non legge e la finestra del canale si riempie, senza questo tetto
# l'installazione restava ferma lì, prima ancora che partisse il tetto del comando.
STDIN_TIMEOUT_S = 120

# L'elenco degli ingressi è CHIUSO: un valore fuori elenco diventava «tailscale» in silenzio.
INGRESSI = {"1": "tailscale", "2": "caddy", "3": "cloudflared"}


def pretendi_una_versione(version: object) -> None:
    """La versione da installare finisce dentro uno script che gira sulla VPS: X.Y.Z, o X.Y.Z-qualcosa, e nient'altro.
    Vuota passa: vuol dire che non c'è una release pubblicata."""
    if version and not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9.]+)?", str(version)):
        raise DeployError("versione da installare non valida: attesa X.Y.Z, o X.Y.Z-qualcosa")


def ingresso_da(num: object) -> str:
    """Il nome dell'ingresso per la scelta 1/2/3 del pannello (vuoto = 1). Fuori elenco: errore."""
    chiave = str(num or "1").strip()
    if chiave not in INGRESSI:
        raise DeployError(f"ingresso non previsto: «{chiave}». I valori ammessi sono 1 (Tailscale), "
                          "2 (Caddy) e 3 (Cloudflare).")
    return INGRESSI[chiave]


def chiavi_note_path() -> Path:
    """Il file dove l'installer ricorda le chiavi SSH delle macchine già viste (creato se manca)."""
    cartella = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "vps1777"
    cartella.mkdir(parents=True, exist_ok=True)
    f = cartella / "known_hosts"
    if not f.exists():
        f.touch(mode=0o600)
    return f


def dimentica_chiave_nota(noti: Path, ip: str) -> None:
    """Toglie dall'elenco le chiavi di `ip` (la macchina è stata riformattata: ne avrà una nuova)."""
    righe = noti.read_text(encoding="utf-8").splitlines()
    tenute = [r for r in righe if ip not in r.split(" ", 1)[0].split(",")]
    noti.write_text("".join(r + "\n" for r in tenute), encoding="utf-8")


class DeployError(Exception):
    pass


# ── PUBLIC_BASE: chi lo legge, e da dove nasce ────────────────────────────────
# I servizi che leggono PUBLIC_BASE (compose.yaml, `GATEWAY_PUBLIC_BASE`): il gateway
# (link e redirect OAuth), nb1777-mcp (i link firmati di `studio_download`) e
# nb1777-bot (l'URL della Mini App). Leggono l'ambiente all'avvio del container: quando
# PUBLIC_BASE cambia vanno RICREATI tutti e tre. Prima si ricreava il solo gateway e il
# bot restava con l'URL vecchio (il default `http://gateway:8080`), quindi «riprova
# /start» ridava lo stesso rifiuto anche col Funnel acceso — e il reboot di prova non
# lo curava, perché un riavvio non rilegge il .env.
# tools/tests/test_public_base_ricrea_chi_lo_legge.py tiene questa lista uguale
# all'insieme letto da compose.yaml.
SERVIZI_PUBLIC_BASE = ("gateway", "nb1777-mcp", "nb1777-bot")


def _public_base(p: dict, ingress: str) -> str:
    """L'URL pubblico che l'installazione CONOSCE prima di partire ("" se non lo sa).

    caddy → https://<dominio> · cloudflared → https://<hostname del tunnel> (il tunnel è
    gestito dal dashboard Cloudflare: l'hostname non si ricava dal token, lo dice chi
    installa) · tailscale → "" qui: l'URL *.ts.net nasce dopo, in step_tailscale_host.
    Il nome si accetta anche con lo schema davanti o la barra in coda, che è come lo si
    copia dal browser; un nome con spazi o caratteri da URL è un errore detto subito,
    non un .env che punta altrove.
    """
    host = ""
    if ingress == "caddy":
        host = p.get("caddy_domain", "")
    elif ingress == "cloudflared":
        host = p.get("cf_hostname", "")
    host = (host or "").strip()
    for schema in ("https://", "http://"):
        if host.lower().startswith(schema):
            host = host[len(schema):]
    host = host.rstrip("/")
    if not host:
        return (p.get("public_base") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?", host) or "." not in host:
        campo = "Dominio" if ingress == "caddy" else "Hostname del tunnel"
        raise DeployError(
            f"{campo} non valido: «{host}». Scrivi solo il nome, per esempio "
            "vps.example.invalid (senza percorso, porta o spazi), e rilancia.")
    return f"https://{host}"


class Deployer:
    """Connessione SSH + step di deploy con output streaming."""

    def __init__(self, ip: str, user: str, password: str, nuova_chiave_host: bool = False):
        self.ip = ip
        self.user = user
        self.password = password
        # True = chi installa ha dichiarato di aver riformattato la macchina: una chiave SSH
        # diversa da quella vista l'ultima volta è attesa, e la si accetta.
        self.nuova_chiave_host = nuova_chiave_host
        self.client: paramiko.SSHClient | None = None
        self.result: dict[str, str] = {}
        self.production = False
        self._dns01_token: bool | None = None   # cache del controllo remoto (_dns01_esito)

    # ───── connessione ─────

    def connect(self) -> None:
        # LA CHIAVE DELLA MACCHINA. Prima: `AutoAddPolicy` senza nessun elenco di chiavi note,
        # cioè qualunque chiave accettata a ogni corsa, proprio dove passa la password di root.
        # Ora l'installer tiene un elenco suo: la PRIMA volta che vede un indirizzo ne accetta
        # la chiave e la ricorda; se a una corsa successiva la chiave è DIVERSA si ferma, a
        # meno che chi installa abbia dichiarato di aver riformattato la macchina.
        noti = chiavi_note_path()
        kwargs: dict = dict(hostname=self.ip, username=self.user, timeout=20,
                            allow_agent=True, look_for_keys=True)
        if self.password:
            kwargs["password"] = self.password
            kwargs["look_for_keys"] = False
            kwargs["allow_agent"] = False
        for tentativo in (1, 2):
            c = paramiko.SSHClient()
            c.load_host_keys(str(noti))
            c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            try:
                c.connect(**kwargs)
                break
            except paramiko.BadHostKeyException as e:
                c.close()
                if not self.nuova_chiave_host or tentativo == 2:
                    raise DeployError(
                        f"la chiave SSH di {self.ip} è DIVERSA da quella vista all'ultima "
                        "installazione. Se hai riformattato o reinstallato la macchina è normale: "
                        "spunta «Ho riformattato o reinstallato questa macchina» e riprova. Se non "
                        "l'hai fatto, fermati: qualcuno potrebbe essersi messo fra te e la macchina, "
                        "e qui sta per passare la password di root.") from e
                dimentica_chiave_nota(noti, self.ip)
        self.client = c

    def close(self) -> None:
        if self.client:
            self.client.close()

    def detect_os(self) -> str:
        out = self._run_capture(". /etc/os-release 2>/dev/null; echo \"$PRETTY_NAME ($(uname -m))\"")
        return out.strip()

    # ───── exec helpers ─────

    def _cliente(self) -> "paramiko.SSHClient":
        """Il client SSH aperto, o un errore che si legge (un `assert` spariva con -O)."""
        if not self.client:
            raise DeployError("connessione SSH non aperta: errore interno dell'installer "
                              "(un passo è partito prima di connect())")
        return self.client

    def _run_capture(self, cmd: str) -> str:
        _in, out, err = self._cliente().exec_command(cmd, timeout=60)
        rc = out.channel.recv_exit_status()
        data = out.read().decode("utf-8", "replace")
        if rc != 0:
            data += err.read().decode("utf-8", "replace")
        return data

    def _apri_canale(self, cmd: str, stdin_script: str | None, label: str = "") -> "paramiko.Channel":
        """Lancia cmd su un canale nuovo, gli dà lo script per stdin se c'è, e lo rende non bloccante."""
        chan = self._cliente().get_transport().open_session()  # type: ignore[union-attr]  # il trasporto c'è: il client è connesso
        # NIENTE pty: con un tty BuildKit/apt producono progress-bar ANSI che
        # si auto-refreshano → fiume di sequenze di escape che intasano la UI.
        # Senza tty l'output è "plain" (una riga per evento), pulito da streammare.
        # Se il lancio o l'invio dello script falliscono, il canale si chiude QUI: prima restava
        # aperto finché non si chiudeva il trasporto intero (rilettura di Sagoma, 25/11/2026).
        try:
            chan.set_combine_stderr(True)
            chan.exec_command(cmd)
            if stdin_script is not None:
                # invio PRIMA di passare al non-bloccante: sendall su canale con
                # timeout 0 può alzare a buffer pieno, e uno script troncato a metà
                # è peggio di uno mai partito.
                chan.settimeout(STDIN_TIMEOUT_S)
                chan.sendall(stdin_script.encode("utf-8"))
                chan.shutdown_write()
        except socket.timeout:
            chan.close()
            raise DeployError(
                f"il comando remoto «{label or cmd[:40]}» non ha letto il suo script entro "
                f"{STDIN_TIMEOUT_S} secondi: ho chiuso il canale. Rilancia l'installazione; "
                "se si ripete, guarda la VPS (rete, carico).") from None
        except BaseException:
            chan.close()
            raise
        chan.settimeout(0.0)  # non-bloccante
        return chan

    @staticmethod
    def _canale_scaduto(chan: "paramiko.Channel", label: str, cmd: str) -> None:
        """Il comando ha superato il tetto: chiude il canale e lo dice."""
        # Senza terminale, chiudere il canale NON uccide il processo remoto (nessun SIGHUP): diceva
        # «l'ho fermato» di un apt che sulla VPS poteva essere ancora vivo. Ora dice che cosa ha
        # fatto davvero, e che cosa guardare prima di rilanciare.
        chan.close()
        raise DeployError(
            f"il comando remoto «{label or cmd[:40]}» non ha concluso entro "
            f"{CMD_TIMEOUT_S // 60} minuti: ho smesso di aspettarlo e ho chiuso il canale. "
            "Sulla VPS può essere ancora vivo: guardalo (rete, disco, apt bloccato) e, se serve, "
            "fermalo prima di rilanciare l'installazione.")

    @staticmethod
    def _coda_del_canale(chan: "paramiko.Channel", buf: bytes) -> Iterator[str]:
        """A comando finito: legge ciò che resta e rende le ultime righe, anche quella senza a capo."""
        # svuota il resto
        try:
            while True:
                data = chan.recv(8192)
                if not data:
                    break
                buf += data
        except socket.timeout:
            pass    # niente altro da leggere
        if buf:
            for ln in buf.decode("utf-8", "replace").splitlines():
                yield ln.rstrip("\r")

    def _stream(self, cmd: str, label: str = "",
                stdin_script: str | None = None) -> Iterator[str]:
        """
        Esegue cmd via SSH, yield righe appena arrivano (lettura a chunk,
        non bufferizzata per riga → output più reattivo attraverso WSL2).

        `stdin_script`: se presente, viene scritto sullo stdin del comando e il
        canale di scrittura viene chiuso. È la via per gli script che portano
        SEGRETI interpolati: un comando passa per argv, e argv è pubblico
        (/proc/*/cmdline è leggibile da ogni processo della macchina per tutta
        la durata dell'esecuzione) — lo stdin no. deploy.sh usa `bash -s <<…`
        per la stessa ragione; qui è l'equivalente paramiko.
        """
        chan = self._apri_canale(cmd, stdin_script, label)
        buf = b""
        # Un comando remoto che non finisce mai (un apt appeso, una rete che non risponde)
        # teneva l'installazione ferma per sempre, senza una riga. Il tetto è largo perché
        # una build sulla VPS dura decine di minuti; scaduto, lo si dice e ci si ferma.
        scadenza = time.monotonic() + CMD_TIMEOUT_S
        while True:
            got = False
            try:
                data = chan.recv(8192)
                if data:
                    got = True
                    buf += data
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        yield line.decode("utf-8", "replace").rstrip("\r")
            except socket.timeout:
                pass    # canale non bloccante senza dati pronti: è il caso normale, si riprova
            if not got and time.monotonic() > scadenza:
                self._canale_scaduto(chan, label, cmd)
            if chan.exit_status_ready() and not got:
                yield from self._coda_del_canale(chan, buf)
                break
            if not got:
                time.sleep(0.08)
        rc = chan.recv_exit_status()
        if rc != 0:
            raise DeployError(f"{label or 'comando'} fallito (exit {rc})")

    def _sudo(self, inner: str) -> str:
        """Esegue come operator (o diretto se siamo già root via sudo).

        ⚠️ Lo script finisce in ARGV di bash: va bene SOLO per comandi senza
        segreti. Per gli script che interpolano token/password usare
        `_sudo_stdin()` + `_stream(..., stdin_script=…)`: argv è visibile in
        /proc/*/cmdline a chiunque sulla macchina, per tutta l'esecuzione.
        """
        return f"sudo -u {OPERATOR_USER} bash -lc {shlex.quote(inner)}"

    def _sudo_stdin(self) -> str:
        """Come _sudo, ma bash legge lo script dallo STDIN (`-s`), non da argv.

        Nato dalla review K3 (06/09/2026): step_config interpolava nel proprio
        script il token Telegram, la password admin (in base64 del CHIARO, se il
        PC non ha bcrypt), TS_AUTHKEY e cf_token — e _sudo metteva l'intero
        script in argv. Il commento dentro lo script diceva «mai argv» per la
        password: era vero per il python interno, falso per il contenitore.
        """
        return f"sudo -u {OPERATOR_USER} bash -ls"

    # ───── step ─────

    def step_prepare(self) -> Iterator[str]:
        yield "── Installo Docker + Compose v2 + hardening + utente operatore…"
        script = f"""
set -e
export DEBIAN_FRONTEND=noninteractive
NEED=""
command -v docker >/dev/null 2>&1 || NEED="$NEED docker.io"
command -v git    >/dev/null 2>&1 || NEED="$NEED git"
command -v curl   >/dev/null 2>&1 || NEED="$NEED curl"
command -v age    >/dev/null 2>&1 || NEED="$NEED age"
command -v zstd   >/dev/null 2>&1 || NEED="$NEED zstd"   # comprime il backup archivio (29/08)
command -v python3 >/dev/null 2>&1 || NEED="$NEED python3"
python3 -c "import bcrypt" 2>/dev/null || NEED="$NEED python3-bcrypt"
dpkg -s unattended-upgrades >/dev/null 2>&1 || NEED="$NEED unattended-upgrades"
dpkg -s fail2ban >/dev/null 2>&1 || NEED="$NEED fail2ban"
if [ -n "$NEED" ]; then apt-get update -q && apt-get install -y -q $NEED ca-certificates; fi
systemctl enable --now docker
# Hardening SICURO (compatibile con auth password: NON tocchiamo sshd_config,
# altrimenti il deploy via password e la riconnessione post-reboot fallirebbero):
#  - unattended-upgrades: patch di sicurezza automatiche
#  - fail2ban: blocca i brute-force SSH (non banna chi si autentica bene)
# Il re-run non butta via la config dell'admin: 20auto-upgrades e jail.local sono
# nostri alla PRIMA scrittura, poi diventano terreno suo (le sue jail, le sue
# cadenze). Si riscrive solo l'assente o l'identico-al-nostro; il diverso resta
# e viene detto. (Stessa guardia in deploy.sh e setup.sh: tre copie, una regola.)
scrivi_config() {{ # $1=path · $2=contenuto voluto (confronto senza newline finale)
  if [ ! -f "$1" ] || [ "$(cat "$1" 2>/dev/null)" = "$2" ]; then
    printf '%s\\n' "$2" > "$1"
  else
    echo "  ATTENZIONE: $1 esiste con contenuto diverso (config dell'admin?): NON lo tocco"
  fi
}}
scrivi_config /etc/apt/apt.conf.d/20auto-upgrades \
  "$(printf 'APT::Periodic::Update-Package-Lists "1";\\nAPT::Periodic::Unattended-Upgrade "1";')"
systemctl enable --now unattended-upgrades 2>/dev/null || true
# backend = systemd: su Debian 12 i log di sshd stanno SOLO nel journal e la jail
# di default cerca /var/log/auth.log, che non esiste. Misurato sulla VPS viva il
# 17/08: fail2ban morto da quattro settimane, un secondo dopo il boot, con ssh su
# 0.0.0.0:22. La configurazione non e' invecchiata: non e' mai stata adatta.
scrivi_config /etc/fail2ban/jail.local \
  "$(printf '[sshd]\\nenabled = true\\nbackend = systemd')"
systemctl enable --now fail2ban 2>/dev/null || true
# `enable --now` esce 0 anche se il servizio muore subito dopo: la prova e' rileggere
# lo stato dell'oggetto, non l'esito del comando che lo ha attivato.
systemctl is-active --quiet fail2ban 2>/dev/null \\
  || echo "  ATTENZIONE: fail2ban NON e' attivo, ssh resta senza anti-brute-force (journalctl -u fail2ban -n 20)"
if ! docker compose version >/dev/null 2>&1; then
  case "$(uname -m)" in
    x86_64) A=x86_64; H={COMPOSE_SHA256["x86_64"]};;
    aarch64|arm64) A=aarch64; H={COMPOSE_SHA256["aarch64"]};;
    *) echo "  ERRORE: architettura senza impronta per docker-compose: installalo a mano e rilancia" >&2; exit 1;;
  esac
  mkdir -p /usr/local/lib/docker/cli-plugins
  T="$(mktemp)"
  curl -fsSL --max-time 300 "https://github.com/docker/compose/releases/download/{COMPOSE_VERSION}/docker-compose-linux-$A" -o "$T"
  if ! echo "$H  $T" | sha256sum -c - >/dev/null 2>&1; then
    rm -f "$T"; echo "  ERRORE: docker-compose {COMPOSE_VERSION} non ha l'impronta attesa: NON lo installo" >&2; exit 1
  fi
  install -m 0755 "$T" /usr/local/lib/docker/cli-plugins/docker-compose
  rm -f "$T"
fi
# uid 1000 = STESSO uid dei container (tutti "app" uid 1000): così i bind-mount
# (onboarding/) e i file di scambio del canale update non hanno mismatch di
# ownership host↔container. Se 1000 è già preso, ripiego sul default.
if ! id {OPERATOR_USER} >/dev/null 2>&1; then
  if getent passwd 1000 >/dev/null; then
    useradd -m -s /bin/bash {OPERATOR_USER}
    # Il ripiego è necessario ma non gratis, e prima era muto: i container girano
    # con uid 1000 fisso, quindi i bind-mount avranno owner diversi host-container.
    # Chi installa lo deve sapere ORA, non da un permission denied nel gateway.
    echo "  ATTENZIONE: uid 1000 gia' occupato: {OPERATOR_USER} nasce con un altro uid."
    echo "  I servizi girano come uid 1000: {OPERATOR_USER} entra nel gruppo 1000 e i segreti diventano"
    echo "  leggibili a quel gruppo (rimedio provvisorio, H102). Chi ha il gruppo 1000 potra' leggerli."
  else
    useradd -m -u 1000 -s /bin/bash {OPERATOR_USER}
  fi
fi
# H102 (provvisorio): vedi deploy.sh, stesso punto, e tools/permessi-servizi.sh.
if [ "$(id -u {OPERATOR_USER})" != 1000 ]; then
  getent group 1000 >/dev/null || groupadd -g 1000 vps1777-servizi
  usermod -aG "$(getent group 1000 | cut -d: -f1)" {OPERATOR_USER}
fi
usermod -aG docker {OPERATOR_USER}
# Niente più gruppo `sudo` per l'operatore (0.98.8): vedi deploy.sh, stesso punto.
# H12 — sudoers WHITELIST invece di NOPASSWD:ALL. Via sudo l'operator esegue SOLO
# i binari che la CLI vps1777 e gli script di install/update usano: install (CLI,
# unit, cosign), systemctl (daemon-reload, enable), chown (ownership runtime).
# Censiti alla fonte: ogni sudo([...]) in tools/vps1777.py usa uno di questi tre.
# L'operator resta ROOT-EQUIVALENTE via gruppo docker (vedi SECURITY.md): questa
# è riduzione della superficie sudo, non de-privilegio completo.
SUDO_CMDS=""
for _b in install systemctl chown; do
  for _d in /usr/bin /bin /usr/sbin /sbin; do
    if [ -x "$_d/$_b" ]; then
      if [ -z "$SUDO_CMDS" ]; then SUDO_CMDS="$_d/$_b"; else SUDO_CMDS="$SUDO_CMDS, $_d/$_b"; fi
    fi
  done
done
if [ -n "$SUDO_CMDS" ]; then
  _tmp_sudo="$(mktemp)"
  printf '%s ALL=(root) NOPASSWD: %s\\n' "{OPERATOR_USER}" "$SUDO_CMDS" > "$_tmp_sudo"
  if visudo -cf "$_tmp_sudo" >/dev/null 2>&1; then
    install -m 0440 "$_tmp_sudo" /etc/sudoers.d/90-{OPERATOR_USER}
  else
    echo "SUDOERS_INVALID"
  fi
  rm -f "$_tmp_sudo"
else
  echo "SUDOERS_EMPTY"
fi
docker compose version >/dev/null 2>&1 && echo "COMPOSE_OK" || echo "COMPOSE_MISSING"
"""
        ok = False
        for line in self._stream(script, "prepare"):
            if "COMPOSE_OK" in line:
                ok = True
            elif "SUDOERS_INVALID" in line or "SUDOERS_EMPTY" in line:
                yield ("! sudoers whitelist NON installata — install/systemctl/chown via sudo "
                       "falliranno per l'operator (canale update). Controlla /etc/sudoers.d a mano.")
                continue
            yield line
        if not ok:
            raise DeployError("docker compose v2 non disponibile dopo l'install del plugin")
        yield "✓ Docker + Compose + utente pronti (hardening: unattended-upgrades + fail2ban)"

    def step_upload(self) -> Iterator[str]:
        yield "── Trasferisco il repo (SFTP)…"
        data = _make_repo_tar()
        # Una cartella col nome a caso, di chi entra e 0700: con un nome fisso in /tmp un altro utente della
        # macchina poteva farsi trovare lì il file, e cambiarlo fra la rilettura e l'estrazione.
        cartella = self._run_capture("mktemp -d /tmp/vps1777-xfer.XXXXXXXXXX").strip().rsplit("\n", 1)[-1]
        if not re.fullmatch(r"/tmp/vps1777-xfer\.[A-Za-z0-9]{10}", cartella):
            raise DeployError(f"la VPS non ha creato la cartella di passaggio (risposta: «{cartella[:80] or 'vuota'}»)")
        pacchetto = f"{cartella}/vps1777.tar.gz"
        sftp = self._cliente().open_sftp()
        try:
            with sftp.open(pacchetto, "wb") as f:
                f.write(data)
        finally:
            sftp.close()
        # Ciò che è arrivato si RILEGGE prima di estrarlo: l'impronta calcolata sulla VPS
        # deve essere quella del pacchetto fatto qui (un trasferimento troncato si estraeva).
        atteso = hashlib.sha256(data).hexdigest()
        arrivato = self._run_capture(f"sha256sum {pacchetto} 2>/dev/null | cut -d' ' -f1").strip()
        if arrivato != atteso:
            raise DeployError("il pacchetto arrivato sulla VPS non è quello partito dal PC "
                              f"(impronta attesa {atteso[:12]}…, trovata «{arrivato[:12] or 'nessuna'}»): "
                              "trasferimento incompleto. Rilancia.")
        yield f"  caricati {len(data)//1024} KB (impronta riletta sulla VPS: coincide)"
        mv = f"""
set -e
install -d -o {OPERATOR_USER} -g {OPERATOR_USER} {REMOTE_DIR}
tar -xzf {pacchetto} -C {REMOTE_DIR}
chown -R {OPERATOR_USER}:{OPERATOR_USER} {REMOTE_DIR}
rm -rf {cartella}
# Issue #283: la lista dei tre binari si stringe agli usi veri della CLI (vedi deploy.sh). Si
# legge lo strumento in una copia di root prima di eseguirlo: la cartella è già dell'operatore.
install -m 0700 -o root -g root {REMOTE_DIR}/tools/sudoers-operatore.sh /root/.sudoers-operatore.sh
bash /root/.sudoers-operatore.sh --installa {OPERATOR_USER} {REMOTE_DIR} || echo "SUDOERS_ARGOMENTI_NON_APPLICATE"
rm -f /root/.sudoers-operatore.sh
"""
        for line in self._stream(mv, "upload"):
            if "SUDOERS_ARGOMENTI_NON_APPLICATE" in line:
                yield ("! regole sudo ad argomenti vincolati NON applicate (sudo più vecchio della "
                       "1.9.10?): resta la lista dei tre binari, con qualunque argomento.")
                continue
            yield line
        yield "✓ Repo in posizione"

    def step_ts_provision(self, p: dict) -> Iterator[str]:
        """OAuth client → nodeAttr funnel in ACL + auth-key taggata single-use.

        Gira dal PC (urllib): il client-secret NON tocca la VPS. Il risultato
        (la auth-key) viene messo in p['ts_authkey'] così che step_config la
        scriva in .env come prima.
        """
        cid = (p.get("ts_oauth_client_id") or "").strip()
        csec = (p.get("ts_oauth_client_secret") or "").strip()
        # retrocompat: se l'utente ha ancora dato una auth-key diretta, la teniamo
        if p.get("ts_authkey"):
            yield "── Tailscale: uso la auth-key fornita (no OAuth provisioning)."
            return
        if not (cid and csec):
            yield "! Tailscale: nessun OAuth client né auth-key — il Funnel non sarà attivo."
            return
        yield "── Tailscale: provisioning via OAuth client (dal PC)…"
        # 1) Token OAuth — FATALE se fallisce (tutto l'ingress Tailscale ne dipende)
        try:
            token = _ts_oauth_token(cid, csec)
            yield "  ✓ token OAuth ottenuto"
        except Exception as e:  # noqa: BLE001 — rete, HTTP o JSON: per chi installa è «token non ottenuto»
            raise DeployError(
                f"OAuth Tailscale: token fallito ({_httperr(e)}). "
                "Controlla Client ID e Client Secret dell'OAuth client."
            ) from e
        # 2) ACL: nodeAttr funnel per il tag — NON fatale (potrebbe già esserci)
        try:
            policy, etag = _http_json(f"{TS_API}/tailnet/-/acl", token=token)
            if _ts_ensure_funnel_attr(policy, TS_TAG):
                hdrs = {"Content-Type": "application/json"}
                if etag:
                    hdrs["If-Match"] = etag
                _http_json(f"{TS_API}/tailnet/-/acl", token=token,
                           data=json.dumps(policy).encode(), method="POST", headers=hdrs)
                # La scrittura si RILEGGE: «aggiornata» lo dice la policy che c'è adesso,
                # non il fatto che la POST non abbia sollevato.
                dopo, _ = _http_json(f"{TS_API}/tailnet/-/acl", token=token)
                if _ts_ensure_funnel_attr(dopo, TS_TAG):
                    yield (f"! ACL: la scrittura è stata accettata ma rileggendo il nodeAttr funnel per "
                           f"{TS_TAG} non c'è. Proseguo: se il Funnel non parte, aggiungilo a mano.")
                else:
                    yield f"  ✓ ACL aggiornata e riletta: nodeAttr funnel concesso a {TS_TAG}"
            else:
                yield f"  ✓ ACL già a posto (nodeAttr funnel per {TS_TAG})"
        except Exception as e:  # noqa: BLE001 — non fatale per scelta: l'attributo può già esserci
            yield (f"! ACL non aggiornata: {_httperr(e)} — serve lo scope 'policy_file' (write). "
                   "Proseguo: l'attributo potrebbe già esserci.")
        # 3) auth-key taggata — FATALE se fallisce (senza key il nodo non entra)
        try:
            key = _ts_create_authkey(token, TS_TAG)
            p["ts_authkey"] = key
            yield "  ✓ auth-key taggata generata (single-use)"
        except Exception as e:  # noqa: BLE001 — rete, HTTP o JSON: diventa un errore che dice cosa fare
            msg = _httperr(e)
            low = msg.lower()
            if "tag" in low and ("not permitted" in low or "invalid" in low):
                # Caso tipico: l'OAuth client non possiede il tag richiesto.
                raise DeployError(
                    f"OAuth Tailscale: l'OAuth client NON è autorizzato al tag {TS_TAG} ({msg}). "
                    f"FIX: nella admin Tailscale (Settings → OAuth clients) ricrea il client e, "
                    f"nello scope 'auth_keys', ASSEGNAGLI il tag {TS_TAG} (selezionandolo dalla "
                    "lista; dev'essere già in tagOwners). Evita di crearne uno nuovo a mano. Poi rilancia."
                ) from e
            raise DeployError(
                f"OAuth Tailscale: creazione auth-key fallita ({msg}). "
                f"Servono lo scope 'auth_keys' e il tag {TS_TAG} assegnato all'OAuth client."
            ) from e

    def step_config(self, p: dict) -> Iterator[str]:
        yield "── Genero .env + secrets…"
        ingress = ingresso_da(p.get("ingress_num"))
        public_base = _public_base(p, ingress)
        # L'URL della schermata finale (e degli URL connector costruiti sopra di lui) è
        # quello pubblico, quando lo si conosce già: con Caddy o Cloudflare non c'è un
        # passo successivo che lo scopra, e prima la schermata ripiegava su
        # http://<IP>:8080 — che con quegli ingressi è chiuso su 127.0.0.1.
        if public_base.startswith("https://"):
            self.result["URL"] = public_base
        # Caddy chiede il certificato per CADDY_DOMAIN: il nome normalizzato (senza
        # schema né barra), lo stesso che sta in PUBLIC_BASE.
        caddy_domain = public_base[len("https://"):] if ingress == "caddy" and public_base else ""
        # H16 — la password admin NASCE SUL PC (qui, in Python), non più sulla VPS:
        # così il chiaro non torna indietro sullo stdout SSH (era il leak di H16).
        # Viaggia solo in AVANTI, base64, dentro lo STDIN del `bash -s` (mai argv →
        # chiude anche l'H7 del vecchio `python3 -c "…" "$PW"`). Se questo PC ha
        # bcrypt, l'hash lo calcoliamo QUI e attraversa SSH solo l'hash.
        import base64 as _b64
        import secrets as _secrets
        import string as _string
        while True:
            admin_pw = "".join(_secrets.choice(_string.ascii_letters + _string.digits) for _ in range(24))
            _classes = sum(bool(set(admin_pw) & set(g)) for g in
                           (_string.ascii_lowercase, _string.ascii_uppercase, _string.digits))
            if _classes >= 3:  # policy unica: ≥16 char (qui 24) e ≥3 classi
                break
        # alla pagina ci va solo DOPO che la VPS dice di averla scritta (sotto)
        admin_bcrypt = ""
        try:
            import bcrypt as _bcrypt
            admin_bcrypt = _bcrypt.hashpw(admin_pw.encode(), _bcrypt.gensalt(12)).decode()
        except Exception:  # noqa: BLE001 — bcrypt non c'è sul PC → hash sulla VPS
            admin_bcrypt = ""
        admin_pw_b64 = _b64.b64encode(admin_pw.encode()).decode()
        admin_bcrypt_b64 = _b64.b64encode(admin_bcrypt.encode()).decode()
        # script remoto eseguito come operator
        gen = f"""
set -e
cd {REMOTE_DIR}
# runtime dir create ORA come operatore: se le creasse Docker (bind mount)
# sarebbero root-owned e gateway/CLI non potrebbero scriverci.
# H38 — chmod 700 anche su secrets/, backups/, onboarding/ (prima solo var/).
mkdir -p secrets onboarding var backups releases
chmod 700 var secrets backups onboarding
gen() {{ python3 -c "import secrets;print(secrets.token_urlsafe($1))"; }}
# gateway_secret e oauth_signing restano stabili (il primo è negli URL connector):
# non li rigeneriamo se già presenti.
[ -s secrets/gateway_secret.txt ]       || gen 24 > secrets/gateway_secret.txt
[ -s secrets/oauth_signing_secret.txt ] || gen 48 > secrets/oauth_signing_secret.txt
# archive_desc_secret (nato 581793f, 20/07): era generato SOLO da setup.sh — le
# due vie dal PC no, e il compose lo dichiara: prima installazione su macchina
# vergine dal PC = "bind source path does not exist" e stack mai partito
# (misurato 23/08 sul primo install post-format). Stessa classe di H45: la
# cura in UNA via su tre. Lunghezza 24 come in setup.sh (gen_random 24).
[ -s secrets/archive_desc_secret.txt ]  || gen 24 > secrets/archive_desc_secret.txt
chmod 600 secrets/gateway_secret.txt secrets/oauth_signing_secret.txt secrets/archive_desc_secret.txt
# La password admin (bcrypt) arriva dal PC: hash già pronto, o chiaro base64 da
# hashare qui via STDIN (mai argv). Una macchina GIÀ installata tiene la sua (21/12/2026, scelta di
# Neo: come deploy.sh dal 20/12; prima un rilancio la cambiava a chi rilanciava per altro). Lo dice al
# PC, che mostra una password solo se è stata scritta qui.
if [ -s secrets/admin_password_bcrypt.txt ]; then
  echo ADMIN_PWD_TENUTA
else
  if [ -n '{admin_bcrypt_b64}' ]; then
    printf %s '{admin_bcrypt_b64}' | base64 -d > secrets/admin_password_bcrypt.txt
  else
    printf %s '{admin_pw_b64}' | base64 -d | python3 -c "import bcrypt,sys;print(bcrypt.hashpw(sys.stdin.buffer.read(),bcrypt.gensalt(12)).decode())" > secrets/admin_password_bcrypt.txt
  fi
  echo ADMIN_PWD_SCRITTA
fi
chmod 600 secrets/admin_password_bcrypt.txt
# telegram: i due file devono ESISTERE comunque (il compose li dichiara come
# secret-file: senza, la macchina vergine muore al bind — misurato 23/08 su
# archive_desc, stessa classe). Ma si SOVRASCRIVONO solo se il token è stato
# fornito: un giro del pannello senza token non deve svuotare un token già
# installato (K5, review 05/09 — la stessa guardia di deploy.sh).
[ -f secrets/telegram_bot_token.txt ]     || : > secrets/telegram_bot_token.txt
[ -f secrets/telegram_webapp_secret.txt ] || : > secrets/telegram_webapp_secret.txt
chmod 600 secrets/telegram_bot_token.txt secrets/telegram_webapp_secret.txt
# #61: il gateway monta la chiave DERIVATA, non il token. Derivata qui una volta sola:
# HMAC_SHA256("WebAppData", token) — a senso unico, non risale al segreto intero.
# Il token entra in python via STDIN (printf è builtin), non in argv: sul remoto
# /proc/*/cmdline è leggibile da chiunque per tutta la durata del processo (K3).
if [ -n {shlex.quote(p.get('telegram_bot_token', ''))} ]; then
  printf %s {shlex.quote(p.get('telegram_bot_token', ''))} > secrets/telegram_bot_token.txt
  printf %s {shlex.quote(p.get('telegram_bot_token', ''))} | python3 -c "import hmac,hashlib,sys;open('secrets/telegram_webapp_secret.txt','w').write(hmac.new(b'WebAppData',sys.stdin.buffer.read(),hashlib.sha256).hexdigest())"
fi
{("printf %s " + shlex.quote(p.get('cf_token',''))) + " > secrets/cloudflared_token.txt; chmod 600 secrets/cloudflared_token.txt" if p.get('cf_token') else "true"}
cp -n .env.example .env 2>/dev/null || true
# set_kv senza processi esterni col VALORE in argv: qui passano TS_AUTHKEY e gli
# altri campi del pannello, e il vecchio `sed -i "…$2…"` metteva il segreto
# nell'argv di sed (visibile in /proc/*/cmdline). grep riceve solo la CHIAVE;
# printf è builtin. Stessa forma di deploy.sh, che l'aveva già per questa ragione.
set_kv() {{ k=$1; v=$2
  rest=$(grep -v "^${{k}}=" .env 2>/dev/null || true)
  ( umask 077; {{ [ -n "$rest" ] && printf '%s\\n' "$rest"; printf '%s=%s\\n' "$k" "$v"; }} > .env.tmp ) && mv -f .env.tmp .env
}}
set_kv ADMIN_EMAIL {shlex.quote(p.get('admin_email',''))}
set_kv TELEGRAM_OWNER_ID {shlex.quote(p.get('telegram_owner_id',''))}
set_kv PUBLIC_BASE {shlex.quote(public_base)}
set_kv INGRESS_PROFILE ingress.{ingress}
set_kv TS_HOSTNAME {shlex.quote(p.get('ts_hostname','vps1777'))}
set_kv TS_AUTHKEY {shlex.quote(p.get('ts_authkey',''))}
set_kv CADDY_DOMAIN {shlex.quote(caddy_domain)}
set_kv CADDY_EMAIL {shlex.quote(p.get('caddy_email',''))}
set_kv VPS1777_TAG {shlex.quote(p.get('_vps1777_version') or 'dev')}
set_kv VPS1777_IMAGE_BASE {shlex.quote(p.get('_image_base') or 'ghcr.io/neo1777')}
# H15/H38 — .env contiene TS_AUTHKEY e altri valori: 600. E via l'orfano.
# Il permesso si chiede al FILE: `2>/dev/null || true` sopprime l'esito due volte (#66).
chmod 600 .env 2>/dev/null || true
if [ "$(stat -c %a .env 2>/dev/null)" != "600" ]; then echo "ENV_PERM_FALLITO"; exit 1; fi
rm -f secrets/ts_authkey.txt
echo CONFIG_OK
"""
        # via STDIN, non argv: gen interpola token Telegram, password admin,
        # TS_AUTHKEY e cf_token (K3 — vedi _sudo_stdin).
        for line in self._stream(self._sudo_stdin(), "config", stdin_script=gen):
            if "ADMIN_PWD_SCRITTA" in line:
                self.result["ADMIN_PWD"] = admin_pw
                yield "  password admin generata sul PC (mostrata alla fine)"
                # Consegnata SUBITO, come deploy.sh, e non solo da collect_result: se un passo dopo
                # si rompe la password è già sulla VPS, il rilancio la tiene, e nessuno l'avrebbe
                # mai vista (rilievo di Sagoma rileggendo questa cura).
                yield f"RESULT_ADMIN_PWD={admin_pw}"
            elif "ADMIN_PWD_TENUTA" in line:
                self.result["ADMIN_PWD_TENUTA"] = "1"
                yield ("  la VPS ha già una password admin: resta quella (per cambiarla, o se non l'hai, "
                       "sulla VPS: ./tools/rotate-secret.sh admin_password)")
            elif "CONFIG_OK" in line:
                yield "  configurazione scritta"
            else:
                yield line
        self.result["INGRESS"] = ingress
        self.result["ADMIN_EMAIL"] = p.get("admin_email", "")
        yield "✓ .env + secrets pronti"

    def step_age(self) -> Iterator[str]:
        """Recipient age per il backup cifrato — la privata nasce e RESTA sul PC (H26).

        Il gemello del blocco di deploy.sh (829+): riusa il recipient se la VPS
        l'ha già, altrimenti riusa/crea la coppia del PC (stesso file di
        deploy.sh) e manda SOLO la pubblica. Il round-trip con `age -r` sulla
        VPS decide se il recipient è buono: meglio NESSUN recipient (il backup
        si ferma rumorosamente) di uno rotto scritto in silenzio."""
        if "backup" not in self._features():
            self.result["AGE_STATE"] = "n/d (backup non attivo)"
            return
        yield "── Chiave age per il backup cifrato…"
        have = self._run_capture(self._sudo(
            f"cd {REMOTE_DIR} && grep -c ^age1 tools/age-recipients.txt 2>/dev/null || true"))
        if have.strip() and have.strip() != "0":
            self.result["AGE_STATE"] = "ok (già presente sulla VPS)"
            yield "✓ recipient age già presente sulla VPS (lascio com'è)"
            return
        try:
            pub, key_file, come = age_ensure_keypair_on_pc()
        except Exception as e:  # noqa: BLE001 — qualunque causa: dichiarata, mai muta
            self.result["AGE_STATE"] = f"MANCANTE ({e})"
            yield (f"⚠ chiave age non allestita ({e}) — il primo update/backup si "
                   "fermerà finché non imposti tools/age-recipients.txt (docs/BACKUP-RESTORE.md)")
            return
        esito = self._run_capture(self._sudo(
            f"cd {REMOTE_DIR} && printf '%s\\n' {shlex.quote(pub)} > tools/age-recipients.txt"
            f" && echo ok | age -r {shlex.quote(pub)} -o /dev/null && echo AGE_OK"))
        if "AGE_OK" in esito:
            self.result["AGE_STATE"] = f"ok (chiave {come} sul PC)"
            yield f"✓ recipient age sulla VPS — coppia {come} sul PC"
            yield (f"  → CHIAVE PRIVATA age SOLO qui: {key_file} — SALVALA: "
                   "senza, i backup non si ripristinano")
        else:
            self._run_capture(self._sudo(
                f"cd {REMOTE_DIR} && rm -f tools/age-recipients.txt"))
            self.result["AGE_STATE"] = "MANCANTE (recipient rifiutato da age sulla VPS)"
            yield ("⚠ recipient RIFIUTATO da age sulla VPS: rimosso (meglio nessuno "
                   "di uno rotto). Imposta tools/age-recipients.txt a mano")
            if pub.startswith("age1pq1"):
                # la chiave riusata nasce da un'installazione con age ≥ 1.4: il file sulla VPS è già
                # tolto, quindi backup.sh non potrà più spiegarlo
                yield (f"  → la chiave in {key_file} è ibrida e va bene: di solito è l'age della VPS "
                       "che non la conosce ancora (serve 1.3 o più nuovo). Le due strade sono in "
                       "docs/BACKUP-RESTORE.md, «Chiave age»")

    # Feature opzionali DICHIARATE (stato voluto). Default: backup + auto-update
    # SICURO. Le stesse le legge la CLI (vps1777.py) da VPS1777_FEATURES in .env, così
    # install/update/rollback riproducono SEMPRE le stesse feature — è il fix del
    # difetto per cui un reinstall/update lasciava cadere gli opt-in ops.* in silenzio.
    # (suffisso FILE, nome PROFILO): per backup/portainer coincidono, ma restano due campi
    # come in OPS_COMPOSE_FEATURES (vps1777.py). `watchtower` è stata TOLTA nella 0.67.0:
    # qui non serve l'avviso che danno CLI, setup.sh e deploy.sh, perché questa via non
    # legge il .env della VPS — `FEATURES` non viene mai valorizzato da fuori e vale il
    # default di `_features`, che watchtower non l'ha mai contenuta.
    # `caddy-dns01` (01/10/2026): profilo None — l'overlay ridefinisce il servizio `caddy`
    # del profilo ingress.caddy, già acceso; vale solo con quell'ingresso (`_dns01_esito`).
    _OPS_PROFILES = {"backup": ("ops.backup", "ops.backup"),
                     "portainer": ("ops.portainer", "ops.portainer"),
                     "caddy-dns01": ("ops.caddy-dns01", None)}

    def _features(self) -> list[str]:
        raw = self.result.get("FEATURES") or "backup,autoupdate"
        return [f.strip() for f in raw.split(",") if f.strip() and f.strip() != "none"]

    def _compose_cmd(self, ingress: str, onboarding: bool = True,
                     build: bool = False) -> str:
        files = f"-f compose.yaml -f compose.ingress.{ingress}.yaml"
        # compose.yaml è pull-only (immagini ghcr): l'overlay di build si
        # aggiunge SOLO nell'escape hatch dev (mai in produzione — VPS 4GB).
        if build:
            files += " -f compose.build.yaml"
        # Per tailscale (host-mode) l'esposizione la gestisce GATEWAY_BIND, non
        # l'override onboarding (che pubblicherebbe una 2ª porta in conflitto).
        if onboarding and ingress != "tailscale":
            files += " -f compose.onboarding.yaml"
        profiles = f"--profile ingress.{ingress}"
        feats = self._features()
        for feat, (file_sfx, prof) in self._OPS_PROFILES.items():
            if feat in feats:
                if feat == "caddy-dns01" and self._dns01_esito(ingress, build)[1]:
                    continue    # fuori posto o senza token: lo dice il referto, qui si salta
                files += f" -f compose.{file_sfx}.yaml"
                if prof:
                    profiles += f" --profile {prof}"
        return f"docker compose {files} {profiles}"

    def _dns01_esito(self, ingress: str, build: bool = False) -> tuple[bool, str]:
        """(attiva, motivo per cui NON lo è). Gemello del blocco di setup.sh e deploy.sh:
        con un ingresso diverso da caddy si AVVISA e si prosegue senza overlay (la CLI
        invece rifiuta); senza il token sulla VPS Caddy non partirebbe, quindi si parte
        in HTTP-01 e lo si dice. Il controllo remoto si fa UNA volta: `_compose_cmd` è
        chiamata a ogni passo, e il token non compare fra un passo e l'altro."""
        if "caddy-dns01" not in self._features():
            return False, ""
        if ingress != "caddy":
            return False, (f"caddy-dns01 vale solo con l'ingresso caddy (qui: {ingress}): "
                           "ignorata. Toglila dal .env della VPS — vps1777 update la "
                           "RIFIUTA finché c'è")
        if build:
            return False, ("caddy-dns01 non si costruisce in build locale "
                           "(compose.build.yaml non la conosce): Caddy in HTTP-01")
        if self._dns01_token is None:
            self._dns01_token = "TOKEN_OK" in self._run_capture(self._sudo(
                f"test -s {REMOTE_DIR}/secrets/cf_api_token.txt && echo TOKEN_OK"))
        if not self._dns01_token:
            return False, ("caddy-dns01 dichiarata ma sulla VPS manca "
                           "secrets/cf_api_token.txt: Caddy parte in HTTP-01. Mettilo "
                           "(docs/SECRETS.md) e ricrea caddy (docs/INGRESS.md §DNS-01)")
        return True, ""

    def step_pull(self, ingress: str, version: str) -> Iterator[str]:
        """Path produzione: pull delle immagini pubblicate (MAI build sulla VPS)."""
        yield f"── Pull immagini v{version} da ghcr + avvio…"
        cmd = self._compose_cmd(ingress, onboarding=True)
        env = "COMPOSE_ANSI=never DOCKER_CLI_HINTS=false"
        for line in self._stream(
                self._sudo(f"cd {REMOTE_DIR} && {env} {cmd} pull && bash tools/permessi-servizi.sh . && {env} {cmd} up -d"),
                "pull"):
            yield line
        yield "✓ Stack avviato (immagini pullate, niente build in produzione)"
        # Referto feature: l'assenza PARLA. Un OFF non richiesto si VEDE nel log web,
        # non si scopre dopo mesi (è il difetto Watchtower/backup, chiuso alla radice).
        feats = self._features()
        yield ("✓ Feature attive: "
               + f"backup={'ON' if 'backup' in feats else 'OFF'} · "
               + f"auto-update sicuro={'ON' if 'autoupdate' in feats else 'OFF'} · "
               + f"portainer={'ON' if 'portainer' in feats else 'OFF'}"
               + (f" · DNS-01={'ON' if self._dns01_esito(ingress)[0] else 'OFF'}"
                  if 'caddy-dns01' in feats else "")
               + ("  ⚠ chiave age da configurare per i backup"
                  if 'backup' in feats
                  and not str(self.result.get("AGE_STATE", "")).startswith("ok")
                  else ""))
        motivo = self._dns01_esito(ingress)[1]
        if motivo:
            yield f"⚠ {motivo}"

    def step_build(self, ingress: str) -> Iterator[str]:
        """Escape hatch dev (--dev-build) o fallback pre-prima-release."""
        yield "── Build LOCALE immagini + avvio (dev/fallback — non produzione)…"
        cmd = self._compose_cmd(ingress, onboarding=True, build=True)
        # progress plain + niente ANSI: output pulito per lo streaming web
        env = "BUILDKIT_PROGRESS=plain COMPOSE_ANSI=never DOCKER_CLI_HINTS=false"
        for line in self._stream(self._sudo(f"cd {REMOTE_DIR} && bash tools/permessi-servizi.sh . && {env} {cmd} up -d --build"), "build"):
            yield line
        yield "✓ Stack avviato (build locale)"
        motivo = self._dns01_esito(ingress, build=True)[1]
        if motivo:
            yield f"⚠ {motivo}"

    def step_selfupdate_setup(self) -> Iterator[str]:
        """Installa il canale update: CLI vps1777 + unit systemd. Idempotente.
        Le unit auto-update (vps1777-auto-update.{service,timer}) si installano col
        glob; il timer si ABILITA solo se `autoupdate` è dichiarato (default sì)."""
        yield "── Installo il canale di aggiornamento (CLI + timer)…"
        enable_units = ("vps1777-check-update.timer vps1777-update.path "
                        "vps1777-secrets-check.timer vps1777-ingest.path")
        if "autoupdate" in self._features():
            enable_units += " vps1777-auto-update.timer"
        script = f"""
set -e
install -m 755 {REMOTE_DIR}/tools/vps1777.py /usr/local/bin/vps1777
# H43 — unit templatizzate (@OPERATOR_USER@/@OPERATOR_HOME@/@REPO@): RESE prima
# di install, o systemd non parsa `User=@OPERATOR_USER@` e il fresh install si
# rompe. I TRE placeholder vanno sostituiti in TUTTI e tre gli installer (CLI,
# deploy.sh, qui): un placeholder che uno solo dimentica arriva a systemd come
# testo letterale — e con @OPERATOR_HOME@ in ReadWritePaths= la unit non parte.
for u in {REMOTE_DIR}/systemd/vps1777-*; do
  case "$u" in *.service|*.timer|*.path) sed -e "s|@OPERATOR_USER@|{OPERATOR_USER}|g" -e "s|@OPERATOR_HOME@|/home/{OPERATOR_USER}|g" -e "s|@REPO@|{REMOTE_DIR}|g" "$u" | install -m 644 /dev/stdin /etc/systemd/system/"$(basename "$u")";; esac
done
systemctl daemon-reload
systemctl enable --now {enable_units}
echo SELFUPDATE_OK
"""
        okf = False
        for line in self._stream(script, "selfupdate-setup"):
            if "SELFUPDATE_OK" in line:
                okf = True
            else:
                yield line
        if not okf:
            raise DeployError("installazione canale update fallita")
        # primo check (come operatore): popola update_status.json per la card admin
        self._run_capture(self._sudo(f"cd {REMOTE_DIR} && /usr/local/bin/vps1777 check || true"))
        yield "✓ Canale update attivo: `vps1777 update` + pulsante admin + check giornaliero"

    # ───── helper Tailscale (gira SULL'HOST, come root via SSH) ─────

    def _ts_node_url(self) -> str:
        """URL https://<host>.ts.net del nodo (vuoto se non ancora loggato)."""
        return self._run_capture(
            "tailscale status --json 2>/dev/null | "
            "python3 -c \"import sys,json;d=json.load(sys.stdin);n=d.get('Self',{}).get('DNSName','').rstrip('.');print('https://'+n if n else '')\" 2>/dev/null"
        ).strip()

    def _ts_funnel_ok(self) -> bool:
        """La configurazione DICHIARATA sulla VPS — non il servizio raggiungibile.

        ⚠️ Da sola non basta e non va usata da sola: vedi `_funnel_confermato_da_qui`.
        """
        f = self._run_capture("tailscale funnel status 2>/dev/null || true")
        return ":443" in f or "funnel on" in f.lower()

    def _funnel_confermato_da_qui(self, url: str, tentativi: int = 2) -> tuple[bool, str]:
        """H51 (c) portata nell'installer: la conferma la dà una richiesta che ESCE.

        🔴 IL DIFETTO CHE CHIUDE: `_ts_funnel_ok()` legge `tailscale funnel status`
        SULLA VPS. È la configurazione dichiarata dalla macchina su sé stessa, e da
        quella si concludeva «✓ Funnel HTTPS attivo» *e si chiudeva la porta 8080*
        (`step_finalize` guarda `self.production`). Con la configurazione a posto e
        il tunnel non funzionante, l'utente restava senza HTTPS **e** senza fallback.

        ⭐ E la sonda che esce esiste già nel repo — `tools/vps1777.py:funnel_ok`,
        docstring verbatim: «una guardia locale NON vedrebbe un tunnel caduto, un DNS
        che non risolve o un instradamento pubblico rotto». Qui NON la chiamiamo:
        quella deve uscire dalla VPS e rientrare perché gira SULLA VPS. **L'installer
        gira sul PC dell'utente, che è già dalla parte giusta della rete** — la
        richiesta parte da fuori per costruzione, ed è la stessa che farà lui domani.

        📌 Conta come conferma QUALUNQUE risposta HTTP, 401 e 404 compresi: il gateway
        ha l'autenticazione e su `/` risponde legittimamente 401. Ciò che si sta
        provando è che il tunnel porta i byte fin lì — non che l'app dica sì. Contare
        solo i 200 sarebbe un falso rosso garantito, e un gate che grida al lupo
        viene spento.

        Due tentativi come `funnel_ok`, e per la stessa ragione: un singolo errore di
        rete è un evento comune, e qui un falso allarme lascia aperta una porta che
        andava chiusa.
        """
        if not url:
            return False, "nessun URL pubblico da interrogare"
        ultimo = ""
        for n in range(tentativi):
            if n:
                time.sleep(3)  # il cert appena emesso può non essere ancora servito
            try:
                req = urllib.request.Request(
                    url, method="GET", headers={"User-Agent": "vps1777-installer"})
                with urllib.request.urlopen(req, timeout=15) as r:
                    return True, f"HTTP {r.status} dal tuo PC"
            except urllib.error.HTTPError as e:
                # una risposta c'è: il tunnel porta i byte, ed è tutto ciò che qui serve
                return True, f"HTTP {e.code} dal tuo PC (il gateway richiede auth: atteso)"
            except urllib.error.URLError as e:
                ultimo = str(getattr(e, "reason", e))[:120]
            except Exception as e:  # noqa: BLE001 — timeout, TLS, DNS: tutti «non arriva»
                ultimo = f"{type(e).__name__}: {e}"[:120]
        return False, ultimo or "nessuna risposta"

    def _warm_ts_cert(self, url: str) -> None:
        """Pre-provisiona il cert del Funnel (LE via Tailscale): senza, la PRIMA
        richiesta pubblica deve emettere il cert live e va spesso in timeout."""
        host = url.replace("https://", "").replace("http://", "").rstrip("/")
        if host:
            self._run_capture(f"tailscale cert {shlex.quote(host)} >/dev/null 2>&1 || true")

    def _set_gateway_bind(self, ingress: str, bind: str) -> bool:
        """Cambia l'esposizione del gateway (GATEWAY_BIND) e lo ricrea.
        127.0.0.1 = solo loopback (produzione) · 0.0.0.0 = fallback pubblico.
        Ritorna True solo se, RILEGGENDO .env, il valore è quello chiesto: chi chiama
        annunciava «apro la porta come fallback» senza sapere se era successo."""
        cmd = self._compose_cmd(ingress, onboarding=False)
        self._run_capture(self._sudo(
            f"cd {REMOTE_DIR} && (grep -q ^GATEWAY_BIND= .env && sed -i 's|^GATEWAY_BIND=.*|GATEWAY_BIND={bind}|' .env || echo GATEWAY_BIND={bind} >> .env) && bash tools/permessi-servizi.sh . && {cmd} up -d gateway"
        ))
        letto = self._run_capture(self._sudo(
            f"grep ^GATEWAY_BIND= {REMOTE_DIR}/.env 2>/dev/null | tail -1 | cut -d= -f2")).strip()
        return letto == bind

    def _apri_fallback(self, ingress: str) -> Iterator[str]:
        """Apre la 8080 in HTTP come via d'accesso di riserva, e dice se c'è riuscito."""
        if self._set_gateway_bind(ingress, "0.0.0.0"):
            yield "  → Porta 8080 (HTTP) aperta come fallback."
        else:
            yield ("! NON sono riuscito ad aprire il fallback sulla 8080: la VPS può restare "
                   "raggiungibile solo via SSH finché il Funnel non risponde.")

    def _scrivi_public_base(self, ingress: str, url: str, onboarding: bool = False) -> None:
        """Scrive PUBLIC_BASE in .env e RICREA tutti i servizi che lo leggono.

        `up -d <servizi>` li ricrea perché la loro configurazione (l'ambiente) è
        cambiata; un `restart` non basterebbe, non rilegge il .env. La lista è
        SERVIZI_PUBLIC_BASE: il solo gateway lasciava il bot con l'URL vecchio
        della Mini App.
        """
        cmd = self._compose_cmd(ingress, onboarding=onboarding)
        servizi = " ".join(SERVIZI_PUBLIC_BASE)
        self._run_capture(self._sudo(
            f"cd {REMOTE_DIR} && (grep -q ^PUBLIC_BASE= .env && sed -i 's|^PUBLIC_BASE=.*|PUBLIC_BASE={url}|' .env || echo PUBLIC_BASE={url} >> .env) && bash tools/permessi-servizi.sh . && {cmd} up -d {servizi}"
        ))

    def _wipe_ts_authkey(self) -> None:
        """H15 — la auth-key Tailscale è MONOUSO: dopo che il nodo è entrato nel
        tailnet non serve più (il login vive in /var/lib/tailscale, non in .env).
        La azzeriamo in .env, mettiamo .env a 600 e togliamo l'orfano
        secrets/ts_authkey.txt. Idempotente."""
        script = r'''cd ~/vps1777 || exit 1
if grep -q "^TS_AUTHKEY=" .env 2>/dev/null; then
  rest=$(grep -v "^TS_AUTHKEY=" .env || true)
  { [ -n "$rest" ] && printf "%s\n" "$rest"; printf "%s\n" "TS_AUTHKEY="; } > .env
fi
chmod 600 .env 2>/dev/null || true
if [ "$(stat -c %a .env 2>/dev/null)" != "600" ]; then echo "ENV_PERM_FALLITO"; exit 1; fi
rm -f secrets/ts_authkey.txt
'''
        self._run_capture(self._sudo(script))

    def _ts_installa_dal_repository(self) -> Generator[str, None, bool]:
        """Installa Tailscale sulla VPS con lo strumento del repo (H113); True se alla fine
        il comando `tailscale` c'è. Le righe per lo schermo escono via via."""
        yield "── Installo Tailscale sull'host…"
        # H113 — dal repository apt firmato, con la chiave fissata, non più eseguendo da root
        # lo script che il fornitore serve in quel momento. Lo strumento viaggia sullo stdin
        # dalla copia di chi lancia l'installatore.
        strumento = (REPO / "tools" / "tailscale-installa.sh").read_text(encoding="utf-8")
        for line in self._stream('if [ "$(id -u)" = 0 ]; then bash -s; else sudo -n bash -s; fi',
                                 "ts-install", stdin_script=strumento):
            yield line
        # Se lo strumento si è fermato (uno dei motivi è voluto: la chiave dei pacchetti non è
        # più quella registrata) lo si dice a chi guarda lo schermo e non si prosegue col login:
        # prima il fallimento restava una riga fra le altre.
        if not self._run_capture("command -v tailscale 2>/dev/null || true").strip():
            yield "✗ TAILSCALE NON È STATO INSTALLATO (vedi le righe [tailscale] qui sopra)."
            yield "  Senza, il Funnel non parte: il pannello risponderà solo su 127.0.0.1:8080 della VPS."
            yield "  Se sopra c'è «NON è quella registrata», il fornitore ha cambiato la chiave dei pacchetti: serve una versione aggiornata dell'installatore."
            return False
        return True

    def step_tailscale_host(self, p: dict, ingress: str) -> Iterator[str]:
        """Tailscale SULL'HOST: install + up + serve + funnel + cert.
        Niente container/sidecar → niente bug containerboot, niente netns."""
        self.production = False
        if ingress != "tailscale" or not p.get("ts_authkey"):
            return
        key = p["ts_authkey"]
        hostname = (p.get("ts_hostname") or "vps1777").strip()
        if not (yield from self._ts_installa_dal_repository()):
            return
        self._run_capture("systemctl enable --now tailscaled 2>/dev/null || true")
        yield "── Login Tailscale (auth-key) + Funnel…"
        # H7 — la key via FILE, mai in argv (dove `ps` la mostrerebbe a ogni utente
        # locale). mktemp crea a 0600; SFTP ci scrive la key; up la legge con
        # --authkey=file:… e la cancelliamo subito. Come già fa deploy.sh.
        keyfile = self._run_capture("mktemp /tmp/.vps1777-tskey.XXXXXX").strip()
        try:
            sftp = self._cliente().open_sftp()
            try:
                with sftp.open(keyfile, "w") as fh:
                    fh.write(key)
                sftp.chmod(keyfile, 0o600)
            finally:
                sftp.close()
        except Exception as e:  # noqa: BLE001 — si prosegue: `tailscale up` qui sotto fallirà e lo dirà
            yield f"! non sono riuscito a consegnare la auth-key alla VPS ({type(e).__name__}): il login fallirà."
        up = self._run_capture(
            f"tailscale up --authkey=file:{shlex.quote(keyfile)} --hostname={shlex.quote(hostname)} "
            f"--accept-dns=false --reset 2>&1; r=$?; rm -f {shlex.quote(keyfile)}; exit $r"
        )
        # ricavo l'URL .ts.net del nodo
        url = ""
        for _ in range(18):  # 90s
            time.sleep(5)
            url = self._ts_node_url()
            if url.endswith(".ts.net"):
                break
            yield "  ."
        if not url.endswith(".ts.net"):
            yield "! Login Tailscale non completato. Dettaglio: " + (up.strip().replace("\n", " ")[:200] or "controlla la auth-key.")
            yield from self._apri_fallback(ingress)
            return
        self.result["URL"] = url
        yield f"✓ Nodo Tailscale: {url}"
        # Nodo entrato nel tailnet → la key monouso è spesa: via da .env (H15).
        self._wipe_ts_authkey()
        # Funnel HTTPS:443 → gateway (loopback). UN SOLO comando combinato:
        # `tailscale serve --https=443 <t>` + `tailscale funnel 443` separati
        # fanno interpretare "443" come TARGET (proxy a :443) e sovrascrivono
        # il mapping → 502. La forma combinata imposta mapping+pubblicazione insieme.
        self._run_capture("tailscale serve reset >/dev/null 2>&1 || true")
        fout = self._run_capture("tailscale funnel --bg --https=443 http://127.0.0.1:8080 2>&1")
        self._warm_ts_cert(url)
        # PUBLIC_BASE in .env + ricrea chi lo legge (il gateway resta su 127.0.0.1:8080)
        self._scrivi_public_base(ingress, url)
        time.sleep(4)
        if self._ts_funnel_ok():
            # La configurazione dice attivo. Prima di CREDERLE — e soprattutto prima
            # di chiudere la porta 8080 — si chiede a chi sta fuori: questo PC.
            confermato, perche = self._funnel_confermato_da_qui(url)
            if confermato:
                self.production = True
                yield f"✓ Funnel HTTPS attivo su :443 — confermato dal tuo PC ({perche})"
            else:
                yield "! Funnel CONFIGURATO sulla VPS ma NON raggiungibile da qui: " + perche
                yield "  → la macchina dichiara il Funnel attivo; una richiesta dal tuo PC non arriva."
                yield "  → NON chiudo la porta 8080: resta il fallback finché non risponde davvero."
                yield "  → se il certificato è appena stato emesso può servire qualche minuto;"
                yield f"    riprova ad aprire {url} fra poco, e se risponde sei a posto."
                yield from self._apri_fallback(ingress)
        else:
            low = (fout + " " + up).lower()
            if "funnel" in low and ("attribute" in low or "not permitted" in low or "denied" in low):
                yield "! Funnel non attivo: manca il nodeAttr 'funnel' nell'ACL (o HTTPS Certificates spento)."
            else:
                yield "! Funnel non confermato. Dettaglio: " + (fout.strip().replace("\n", " ")[:200] or "verifica i prerequisiti account.")
            yield "  → Checklist: login.tailscale.com/admin/dns (MagicDNS + HTTPS) e Access Controls (nodeAttr funnel)."
            yield from self._apri_fallback(ingress)

    def step_finalize(self, ingress: str) -> Iterator[str]:
        """Chiude la porta 8080 in chiaro quando il Funnel HTTPS è attivo."""
        if ingress == "tailscale":
            # host-mode: l'esposizione la gestisce GATEWAY_BIND già in
            # step_tailscale_host (127.0.0.1 in production, 0.0.0.0 in fallback).
            if getattr(self, "production", False):
                yield "✓ Gateway su 127.0.0.1:8080 (solo Funnel HTTPS); porta pubblica chiusa"
            else:
                yield "── Funnel non attivo: porta 8080 aperta come fallback"
            return
        if not getattr(self, "production", False):
            yield "── Lascio la porta 8080 aperta (pannello setup raggiungibile via IP)"
            return
        yield "── Modalità production: chiudo la porta 8080 (solo HTTPS via Funnel)…"
        cmd = self._compose_cmd(ingress, onboarding=False)
        # --force-recreate sul gateway per applicare la rimozione del port mapping
        for line in self._stream(self._sudo(f"cd {REMOTE_DIR} && bash tools/permessi-servizi.sh . && {cmd} up -d --force-recreate gateway"), "finalize"):
            yield line
        yield "✓ Porta 8080 chiusa — raggiungibile solo via HTTPS"

    def _reboot_attendi_il_ritorno(self) -> Iterator[str]:
        """Riprova a collegarsi finché la VPS risponde; se non torna, lo dice per nome."""
        back = False
        for _ in range(30):
            time.sleep(5)
            try:
                self.connect()
                self._run_capture("echo up")
                back = True
                break
            except Exception:
                yield "  ."
        if not back:
            # Prima: un avviso e `return`; l'installazione risultava fallita solo perché il
            # passo dopo inciampava sulla connessione chiusa. Ora l'esito è detto per nome.
            raise DeployError(
                "la VPS non è tornata raggiungibile entro due minuti e mezzo dal riavvio. "
                "L'installazione è arrivata fino in fondo, ma NON ho potuto verificare che lo "
                "stack riparta da solo: guarda la macchina dal pannello del fornitore e, quando "
                "risponde, apri l'URL pubblico.")

    def _reboot_tailscale_a_regime(self, ingress: str, production: bool) -> Iterator[str]:
        """Dopo il riavvio, con Tailscale: l'URL se manca ancora, poi l'HTTPS pubblico."""
        # host-mode: tailscaled (systemd) riparte da solo col serve/funnel
        # persistito. Ri-derivo l'URL se manca e verifico l'HTTPS a regime.
        if not self.result.get("URL", "").endswith(".ts.net"):
            yield "── Ricavo l'URL Tailscale a regime…"
            for _ in range(18):  # 90s
                time.sleep(5)
                u = self._ts_node_url()
                if u.endswith(".ts.net"):
                    self.result["URL"] = u
                    self._scrivi_public_base(ingress, u, onboarding=not production)
                    yield f"✓ URL pubblico: {u}"
                    break
                yield "  ."
        url = self.result.get("URL", "")
        if url.endswith(".ts.net"):
            self._warm_ts_cert(url)
            yield "── Verifico HTTPS pubblico…"
            time.sleep(8)
            # dall'host: curl verso il proprio Funnel (TLS pubblico)
            health = self._run_capture(
                f"curl -fsS -m 12 {shlex.quote(url)}/health 2>/dev/null || true"
            ).lower()
            if '"ok"' in health or "service" in health:
                yield f"✓ HTTPS pubblico risponde: {url}/health"
                self.result["HTTPS_OK"] = "1"
            else:
                yield "! HTTPS non ancora confermato (cert/propagazione, 1-2 min). Riprova dal browser: " + url + "/health"

    def step_reboot(self, ingress: str) -> Iterator[str]:
        production = getattr(self, "production", False)
        yield "── Riavvio la VPS (test auto-start)…"
        try:
            self._run_capture("nohup reboot >/dev/null 2>&1 &")
        except Exception:  # noqa: BLE001 — il riavvio chiude la connessione sotto i piedi: è atteso
            pass
        self.close()
        time.sleep(8)
        yield "  attendo che la VPS torni online…"
        yield from self._reboot_attendi_il_ritorno()
        yield "✓ VPS tornata online, attendo i container…"
        time.sleep(20)
        cmd = self._compose_cmd(ingress, onboarding=not production)
        ps = self._run_capture(self._sudo(f"cd {REMOTE_DIR} && {cmd} ps"))
        for line in ps.splitlines():
            yield line
        if ingress == "tailscale":
            yield from self._reboot_tailscale_a_regime(ingress, production)

    def collect_result(self) -> Iterator[str]:
        sec = self._run_capture(self._sudo(f"cat {REMOTE_DIR}/secrets/gateway_secret.txt")).strip()
        self.result["SECRET"] = sec
        url = self.result.get("URL", "") or f"http://{self.ip}:8080"
        self.result.setdefault("URL", url)
        self.result["SETUP_URL"] = f"{url}/admin/setup"
        # emetti RESULT_* per la UI
        for k, v in self.result.items():
            yield f"RESULT_{k}={v}"


def run(params: dict) -> Iterator[str]:
    """Generator completo: esegue tutti gli step, yield righe di log."""
    import os as _os
    d = Deployer(params.get("ip", ""), params.get("user", "root") or "root",
                 params.get("password", ""), nuova_chiave_host=bool(params.get("nuova_chiave_host")))
    try:
        ingress = ingresso_da(params.get("ingress_num"))
        # Un dominio/hostname malformato si dice PRIMA di toccare la VPS, non al passo 3.
        _public_base(params, ingress)
        yield "▶ Connessione alla VPS…"
        d.connect()
        yield f"✓ Connesso: {d.detect_os()}"

        # Versione da installare: esplicita (test/rc) > ultima release stable.
        # dev_build=True (o nessuna release pubblicata) → build locale (dev).
        dev_build = bool(params.get("dev_build")) or _os.environ.get("VPS1777_DEV_BUILD") == "1"
        version = ""
        if not dev_build:
            version = (params.get("vps1777_version")
                       or _os.environ.get("VPS1777_INSTALL_VERSION"))
            if not version:
                try:
                    version = latest_release_version(
                        prerelease=_os.environ.get("VPS1777_RELEASE_CHANNEL") == "prerelease")
                except ReleaseNonInterrogabile as exc:
                    # Fermarsi qui è la scelta: il ramo alternativo è la build
                    # locale, che salta la verifica della firma. Un errore di rete
                    # non deve poter decidere un downgrade di sicurezza al posto
                    # di chi installa — che ha due modi espliciti per proseguire.
                    yield ("✗ Non ho potuto chiedere a GitHub qual è l'ultima release "
                           f"({exc}). Non vuol dire che non ce ne sia una: vuol dire "
                           "che non lo so.")
                    raise RuntimeError(
                        "Versione da installare non determinabile. Riprova, oppure "
                        "scegli deliberatamente: indica la versione (campo «versione» "
                        "o VPS1777_INSTALL_VERSION=X.Y.Z), oppure spunta «build locale» "
                        "(dev_build), che NON verifica la firma delle immagini."
                    ) from exc
            pretendi_una_versione(version)
            if version:
                yield f"✓ Installerò la release v{version} (immagini ghcr, nessuna build)"
            else:
                yield ("! GitHub ha risposto e non riporta nessuna release pubblicata "
                       "→ fallback: build locale (dev)")
                dev_build = True
        params["_vps1777_version"] = "" if dev_build else version
        params["_image_base"] = params.get("image_base", "")

        yield "═ STEP 1/8 — Preparazione VPS"
        yield from d.step_prepare()
        yield "═ STEP 2/8 — Trasferimento repo"
        yield from d.step_upload()
        yield "═ STEP 3/8 — Config + secrets"
        if ingress == "tailscale":
            yield from d.step_ts_provision(params)
        yield from d.step_config(params)
        yield from d.step_age()
        yield "═ STEP 4/8 — Immagini + avvio"
        if dev_build:
            yield from d.step_build(ingress)
        else:
            yield from d.step_pull(ingress, version)
        yield "═ STEP 5/8 — Tailscale (host) + Funnel"
        yield from d.step_tailscale_host(params, ingress)
        yield "═ STEP 6/8 — Canale di aggiornamento"
        yield from d.step_selfupdate_setup()
        yield "═ STEP 7/8 — Finalizzazione (production)"
        yield from d.step_finalize(ingress)
        yield "═ STEP 8/8 — Reboot test + verifica HTTPS"
        yield from d.step_reboot(ingress)
        yield from d.collect_result()
        yield "__EXIT__0"
    except paramiko.AuthenticationException:
        yield "✗ Autenticazione SSH fallita (password/utente errati)"
        yield "__EXIT__1"
    except DeployError as e:
        yield f"✗ {e}"
        yield "__EXIT__1"
    except Exception as e:  # noqa: BLE001 — ultimo argine: l'installer deve chiudere con un esito, non morire
        yield f"✗ Errore: {e}"
        yield "__EXIT__1"
    finally:
        d.close()


def check(ip: str, user: str, password: str, nuova_chiave_host: bool = False) -> dict:
    """Test connessione SSH (per il semaforo VPS)."""
    import re
    if not re.match(r"^\d{1,3}(\.\d{1,3}){3}$", ip):
        return {"ok": False, "error": "IP non valido"}
    d = Deployer(ip, user or "root", password, nuova_chiave_host=nuova_chiave_host)
    try:
        d.connect()
        os_info = d.detect_os()
        return {"ok": True, "os": os_info}
    except DeployError as e:
        return {"ok": False, "error": str(e)}
    except paramiko.AuthenticationException:
        return {"ok": False, "error": "Autenticazione fallita (password/utente errati)"}
    except Exception as e:  # noqa: BLE001 — è un semaforo: qualunque causa diventa il testo dell'errore
        return {"ok": False, "error": str(e)}
    finally:
        d.close()


def check_telegram(token: str) -> dict:
    """Verifica REALE del bot token via l'API Telegram getMe."""
    token = (token or "").strip()
    if not token:
        return {"ok": False, "error": "token vuoto"}
    import json as _j
    import urllib.request
    try:
        url = f"https://api.telegram.org/bot{token}/getMe"
        with urllib.request.urlopen(url, timeout=10) as r:
            d = _j.loads(r.read().decode("utf-8"))
        if d.get("ok"):
            res = d.get("result", {})
            return {"ok": True, "username": res.get("username", "?"), "name": res.get("first_name", "")}
        return {"ok": False, "error": "token rifiutato da Telegram"}
    except urllib.error.HTTPError as e:
        if e.code == 401:
            return {"ok": False, "error": "token non valido (401)"}
        return {"ok": False, "error": f"HTTP {e.code}"}
    except Exception as e:  # noqa: BLE001 — è un semaforo: qualunque causa diventa il testo dell'errore
        return {"ok": False, "error": str(e)}
