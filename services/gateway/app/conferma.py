"""conferma — il sì del proprietario su Telegram, in più alla password (23/12/2026, H28).

Qui sta la logica, senza web: il registro delle richieste in attesa, lo stato acceso/spento, il
codice d'emergenza. Le pagine e le rotte stanno in `accesso.py`.

Una richiesta nasce SOLO dopo la password giusta e vive tre minuti, in memoria: un riavvio le
perde tutte, e perderla vuol dire rifare il login (chiude, non apre). La pagina mostra un numero;
la Mini App ne mostra tre, e un tocco sbagliato nega. Così un sì dato per abitudine a una
richiesta di qualcun altro non basta: due volte su tre è un no, e dopo due no ci si ferma.

⚠️ Regge perché il gateway è UN processo solo, come `oauth.client_registrato`: con più processi la
richiesta aperta in uno non esisterebbe nell'altro, e nessuno entrerebbe più.

Solo stdlib: si prova senza le dipendenze del gateway.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets as pysecrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

DURATA_S = 180.0             # quanto vive una richiesta
MASSIMO = 5                  # richieste vive in tutto, da qualunque sorgente
NO_MASSIMI, PAUSA_S = 2, 900.0    # dopo due «no» in un quarto d'ora, niente richieste per un quarto d'ora
OROLOGIO_S = 60              # quanto può differire l'orologio di Telegram dal nostro
INGRESSO, ACCENDI, SPEGNI, CONNETTORE = "ingresso", "accendi", "spegni", "connettore"
TIPI = (INGRESSO, ACCENDI, SPEGNI, CONNETTORE)

ATTESA, APPROVATA, NEGATA, SCADUTA = "attesa", "approvata", "negata", "scaduta"
VECCHIA = "vecchia"          # l'initData non è di adesso, o ha già detto un sì: si riapre la Mini App


@dataclass
class Richiesta:
    id: str
    tipo: str
    numero: int
    scelte: list[int]
    chi: str                 # la sorgente (`ratelimit.chiave`): una richiesta viva per sorgente
    da: str                  # l'indirizzo, per la Mini App
    browser: str
    impronta: str            # la password con cui è nata: se cambia, la richiesta non vale più
    nata: float
    scade: float
    stato: str = ATTESA
    annunciata: bool = False
    firmatario: dict[str, str] = field(default_factory=dict)   # il bot e il proprietario del sì
    # che cosa si concede, per la Mini App (solo i connettori): righe (etichetta, testo). Separate,
    # non una frase: un nome scelto da chi chiede potrebbe finirla lui, con una destinazione finta
    dettagli: list[tuple[str, str]] = field(default_factory=list)
    legame: str = ""         # l'impronta di ciò che si concede: il sì vale per quello e basta


class Registro:
    """Le richieste in attesa. `ora` è iniettabile per le prove."""

    def __init__(self, ora: Callable[[], float] = time.time) -> None:
        self._ora = ora
        self._voci: dict[str, Richiesta] = {}
        self._no: list[float] = []
        self._firme: dict[str, float] = {}       # le initData che hanno già detto un sì

    def _pota(self) -> None:
        # una richiesta finita si tiene ancora un giro, perché la pagina possa dire com'è andata
        limite = self._ora() - DURATA_S
        for k in [k for k, r in self._voci.items() if r.scade <= limite]:
            del self._voci[k]

    def in_pausa(self) -> bool:
        """Due «no» di fila vogliono dire che qualcuno ci sta provando con la password giusta, e tre
        numeri si indovinano una volta su tre per stanchezza. Ci si ferma; resta il codice."""
        self._no = [t for t in self._no if self._ora() - t < PAUSA_S]
        return len(self._no) >= NO_MASSIMI

    def _viva(self, r: Richiesta) -> bool:
        return r.scade > self._ora()

    def apri(self, tipo: str, *, chi: str, da: str = "", browser: str = "",
             impronta: str = "", dettagli: list[tuple[str, str]] | None = None,
             legame: str = "") -> Richiesta | None:
        """Una richiesta nuova, o None se ce ne sono già troppe. Quella di prima della STESSA
        sorgente cade: è la stessa persona che riprova. Quelle delle altre no, o chi ha rubato la
        password potrebbe cancellare la richiesta del proprietario."""
        if tipo not in TIPI:
            raise ValueError(f"tipo di conferma sconosciuto: {tipo!r}")
        self._pota()
        tolte = [self._voci.pop(k) for k in [k for k, r in self._voci.items() if r.chi == chi]]
        vive = self.in_attesa()
        if len(vive) >= MASSIMO or self.in_pausa():
            return None
        # nessun numero in comune con le altre richieste vive: con due sullo schermo, il numero che
        # il proprietario ha davanti compare solo nella sua. Vale anche per quella appena sostituita:
        # può essere ancora sullo schermo di un altro, dietro lo stesso indirizzo
        liberi = [n for n in range(10, 100) if not any(n in r.scelte for r in [*vive, *tolte])]
        scelte = [liberi.pop(pysecrets.randbelow(len(liberi))) for _ in range(3)]
        adesso = self._ora()
        r = Richiesta(id=pysecrets.token_urlsafe(24), tipo=tipo, numero=pysecrets.choice(scelte),
                      scelte=scelte, chi=chi, da=da, browser=browser, impronta=impronta,
                      nata=adesso, scade=adesso + DURATA_S, dettagli=dettagli or [], legame=legame)
        self._voci[r.id] = r
        return r

    def in_attesa(self) -> list[Richiesta]:
        return [r for r in self._voci.values() if r.stato == ATTESA and self._viva(r)]

    def stato(self, rid: str) -> str:
        """Com'è messa la richiesta. Una che non si trova (riavvio, sostituita, già usata) è
        scaduta: per chi aspetta è la stessa cosa, si rifà il login."""
        r = self._voci.get(rid)
        return r.stato if r is not None and self._viva(r) else SCADUTA

    def resta(self, r: Richiesta) -> int:
        return max(0, int(r.scade - self._ora()))

    def rispondi(self, rid: str, numero: int | None, *, firma: str, firmata: float,
                 firmatario: dict[str, str] | None = None) -> str:
        """La risposta del proprietario. `None` è «non sono io». Un numero sbagliato NEGA: non c'è
        un secondo tentativo, o i tre numeri si proverebbero uno per uno.

        `firma` e `firmata` sono l'initData e la sua ora. Deve essere nata DOPO la richiesta (una
        presa prima approverebbe ciò che il proprietario non ha ancora visto) e dà un sì solo. Per
        «non sono io» no: un no non apre niente, e chi vede un attacco dalla Mini App già aperta
        deve poterlo fermare lì. `firmatario` resta scritto nella richiesta: chi accende la
        conferma fissa QUELLO, non ciò che vale un momento dopo."""
        r = self._voci.get(rid)
        if r is None or not self._viva(r) or r.stato != ATTESA:
            return SCADUTA
        adesso = self._ora()
        if numero is not None and not r.nata - OROLOGIO_S <= firmata <= adesso + OROLOGIO_S:
            return VECCHIA
        if numero is None or numero != r.numero:
            self._no.append(adesso)
            r.stato = NEGATA
            return NEGATA
        self._firme = {k: t for k, t in self._firme.items() if t > adesso}
        chiave = hashlib.sha256(firma.encode("utf-8", "surrogatepass")).hexdigest()
        if chiave in self._firme:
            return VECCHIA
        self._firme[chiave] = adesso + DURATA_S + 2 * OROLOGIO_S
        r.stato, r.firmatario = APPROVATA, dict(firmatario or {})
        return APPROVATA

    def consuma(self, rid: str, tipo: str, impronta: str, legame: str = "") -> Richiesta | None:
        """La richiesta, UNA volta, se è approvata, è di quel tipo e per quella cosa, ed è nata con
        la password di adesso. Dopo non c'è più: un biscotto d'attesa copiato non fa entrare una seconda volta."""
        r = self._voci.get(rid)
        if r is None or r.stato != APPROVATA or not self._viva(r) or r.tipo != tipo or r.legame != legame:
            return None
        del self._voci[rid]
        return r if hmac.compare_digest(r.impronta.encode("utf-8", "surrogatepass"),
                                        impronta.encode("utf-8", "surrogatepass")) else None

    def da_annunciare(self) -> list[Richiesta]:
        """Quelle che il bot non ha ancora portato su Telegram. Si segnano qui: se il messaggio non
        parte, la richiesta si trova lo stesso aprendo il pannello dal bot."""
        nuove = [r for r in self.in_attesa() if not r.annunciata]
        for r in nuove:
            r.annunciata = True
        return nuove


# ───── accesa o spenta ─────

def firmatario_fissato(stato: Path) -> dict[str, str]:
    """Il bot e il proprietario con cui la conferma è stata accesa: da lì in poi vale il sì di
    quelli, qualunque cosa dica dopo il `.env`. Vuoti se non si leggono: allora non vale nessuno."""
    try:
        dati = json.loads(stato.read_text(encoding="utf-8"))
        return {k: str(dati.get(k) or "") for k in ("bot", "proprietario")}
    except (OSError, ValueError, AttributeError):
        return {"bot": "", "proprietario": ""}


def accesa(stato: Path) -> bool:
    """La conferma è richiesta? Senza file no: chi non l'ha mai accesa entra come prima. Un file
    che c'è e non si legge vale ACCESA: un guasto non deve togliere il secondo fattore."""
    try:
        dati = json.loads(stato.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True
    return not (isinstance(dati, dict) and dati.get("accesa") is False)


# ───── il codice d'emergenza (`vps1777 login-codice`) ─────
# Lo crea la CLI sul server: chi può lanciarla ha già la macchina. In onboarding/ ne resta solo
# l'impronta. Sono 100 bit, quindi basta uno sha256: non c'è niente da provare a tentativi.

CODICE_FILE = "login_codice.json"          # lo stesso nome in tools/vps1777.py: una prova li confronta
CODICE_S = 600


def impronta_codice(codice: str) -> str:
    """L'impronta del codice com'è, senza badare a trattini, spazi e maiuscole."""
    pulito = re.sub(r"[^A-Z0-9]", "", codice.upper()[:200])
    return hashlib.sha256(pulito.encode()).hexdigest()


def usa_codice(file: Path, usato: Path, codice: str, ora: float | None = None) -> str:
    """«ok» una volta sola, se il codice è quello scritto dalla CLI e non è scaduto; «no» se non lo
    è; «disco» se è giusto ma non si riesce a segnarlo usato: allora NON vale, o dopo un riavvio
    varrebbe di nuovo. `usato` sta nel volume del gateway, `file` nella cartella condivisa con
    l'host. Niente `await` qui dentro: due richieste insieme non passano tutt'e due."""
    try:
        dati = json.loads(file.read_text(encoding="utf-8"))
        atteso, scade = str(dati["sha256"]), float(dati["scade"])
    except (OSError, ValueError, KeyError, TypeError):
        return "no"
    adesso = time.time() if ora is None else ora
    if not adesso < scade <= adesso + CODICE_S or atteso == _gia_usato(usato):    # anche un NaN è scaduto
        return "no"
    if not hmac.compare_digest(impronta_codice(codice).encode("utf-8", "surrogatepass"),
                               atteso.encode("utf-8", "surrogatepass")):
        return "no"
    try:
        tmp = usato.with_name(f".{usato.name}.tmp")
        tmp.write_text(json.dumps({"sha256": atteso}), encoding="utf-8")
        tmp.replace(usato)
    except OSError:
        return "disco"
    try:
        file.unlink()
    except OSError:
        pass                 # la cartella può non lasciarlo fare: è già segnato usato
    return "ok"


def _gia_usato(usato: Path) -> str:
    try:
        return str(json.loads(usato.read_text(encoding="utf-8"))["sha256"])
    except (OSError, ValueError, KeyError, TypeError):
        return ""


# ───── chi chiede, in parole ─────

_BROWSER = (("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"),
            ("Safari/", "Safari"))
_SISTEMI = (("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"), ("Windows", "Windows"),
            ("Mac OS X", "Mac"), ("Linux", "Linux"))


def browser_in_parole(user_agent: str) -> str:
    """«Firefox su Linux». Le parole escono da due elenchi chiusi: l'intestazione la scrive chi
    chiede, e il suo testo non deve arrivare davanti a chi deve decidere."""
    ua = user_agent[:500]
    b = next((nome for segno, nome in _BROWSER if segno in ua), "un browser")
    s = next((nome for segno, nome in _SISTEMI if segno in ua), "")
    return f"{b} su {s}" if s else b
