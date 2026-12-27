"""Revoke-list dei `jti` — pura stdlib, zero dipendenze di terze parti.

Isolata qui (fuori da admin.py, che importa starlette, e fuori da jwt_helpers.py,
che importa PyJWT) così è importabile e testabile stdlib-only, come miniapp_core /
ratelimit / logredact: la CI gira i test del gateway con `uvx pytest` senza
installare le deps pesanti.

PERCHÉ (H20). Il cookie admin è un JWT verificato *stateless*: finché la firma
regge e `exp` non è passato, VALE — anche dopo il logout, che lato server non
faceva nulla (cancellava il cookie nel browser). Un token rubato restava quindi
buono fino a 8h. Con un `jti` per token e questa lista, il logout REVOCA davvero:
`verify_admin_cookie` rifiuta un jti revocato, e la revoca sopravvive ai restart
perché sta su disco.

È la gemella della revoke-list dei refresh OAuth (oauth.py → `oauth_revoked.json`,
`_revoked_refresh`), con una differenza deliberata: qui ogni voce porta la propria
SCADENZA. Un jti conta solo finché il token non sarebbe scaduto da sé — dopo, la
verifica JWT lo rifiuta comunque per `exp` e tenerne memoria non aggiunge
sicurezza, solo byte. Quindi si pota: la lista non cresce all'infinito.
"""
from __future__ import annotations

import calendar
import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Callable


def prune(entries: dict[str, float], now: float) -> dict[str, float]:
    """Toglie le voci già scadute (`exp <= now`): il loro token è morto da sé."""
    return {jti: exp for jti, exp in entries.items() if exp > now}


CHIAVE_SOGLIA = "__non_prima_di__"     # nel file accanto ai jti: da quando valgono le sessioni


class RevocationList:
    """`jti` revocati → epoch di scadenza del token. Persistita su JSON.

    Best-effort come la gemella OAuth: se il disco non è scrivibile la revoca
    resta in memoria (vale per questo processo) e `revoke()` ritorna False, così
    il chiamante può auditarlo invece di crederla durevole.

    Il file viene ri-letto quando cambia l'mtime: la lista resta corretta anche
    se un domani il gateway girasse con più worker (oggi è un processo solo).
    """

    def __init__(self, path: str | Path, avvisa=None) -> None:
        self._path = Path(path)
        self._entries: dict[str, float] = {}
        self._mtime: float = -1.0
        # Se l'elenco c'era ma non si legge, non si sa più quali sessioni erano state chiuse:
        # da quel momento valgono solo i token emessi DOPO (`prima_della_soglia`). Prima un file
        # rotto valeva «nessuna revoca», e un cookie di cui si era fatto logout tornava buono
        # fino alla sua scadenza. `avvisa(motivo)` lo dice a chi tiene l'audit.
        self.non_prima_di: float = 0.0
        self._avvisa = avvisa or (lambda _motivo: None)
        self._da_salvare = False
        self.reload()

    # ───── I/O ─────

    def _stat_mtime(self) -> float:
        try:
            return self._path.stat().st_mtime
        except OSError:
            return -1.0

    def _illeggibile(self, motivo: str) -> None:
        """Il file c'è ma non dà un elenco: si chiude (soglia), si mette da parte e si dice."""
        self.non_prima_di = time.time()
        self._da_salvare = True
        try:
            os.replace(self._path, self._path.with_name(self._path.name + ".illeggibile"))
            esito = "messo da parte"
        except OSError as exc:
            esito = f"NON messo da parte ({exc})"
        self._avvisa(f"{motivo}; {esito}; valgono solo le sessioni aperte da adesso")

    def _read(self) -> dict[str, float]:
        try:
            testo = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:           # prima installazione: nessuna revoca, davvero
            return {}
        except OSError as exc:
            self._illeggibile(str(exc))
            return {}
        try:
            raw = json.loads(testo)
            if not isinstance(raw, dict):
                raise ValueError("l'elenco non è un oggetto JSON")
        except ValueError as exc:
            self._illeggibile(str(exc))
            return {}
        out: dict[str, float] = {}
        scartate = 0
        for jti, exp in raw.items():
            try:
                valore = float(exp)
            except (TypeError, ValueError):
                scartate += 1               # voce corrotta: si scarta quella, non il file
                continue
            if jti == CHIAVE_SOGLIA:
                self.non_prima_di = max(self.non_prima_di, valore)
            else:
                out[str(jti)] = valore
        if scartate:
            self._avvisa(f"{scartate} voci dell'elenco non leggibili, scartate")
        return out

    def reload(self, now: float | None = None) -> None:
        """Rilegge il file da zero (e pota)."""
        self._entries = prune(self._read(), time.time() if now is None else now)
        self._mtime = self._stat_mtime()
        if self._da_salvare:                # la soglia deve sopravvivere al prossimo riavvio
            self._da_salvare = False
            self.save()

    def prima_della_soglia(self, iat: object) -> bool:
        """True se un token emesso a `iat` è di PRIMA che l'elenco andasse perso."""
        try:
            return float(iat) < self.non_prima_di      # type: ignore[arg-type]  # `object`: l'except lo regge
        except (TypeError, ValueError):
            return self.non_prima_di > 0

    def chiudi_tutte(self, now: float | None = None) -> bool:
        """Da adesso valgono solo le sessioni aperte DOPO: alza la soglia e la salva. È la chiusura
        che non torna indietro (04/12/2026): la usa il pannello quando vede che la password è
        cambiata, così le sessioni di prima restano chiuse anche se poi l'hash di prima viene
        rimesso (un rollback, un ripristino). Il secondo intero, non la frazione: `iat` di un
        gettone è un intero, e chi entra nello stesso secondo non deve trovarsi già fuori."""
        self.non_prima_di = max(self.non_prima_di, float(int(time.time() if now is None else now)))
        return self.save()

    def _sync(self, now: float | None = None) -> None:
        """Ricarica solo se il file è cambiato sotto di noi (stat, non read)."""
        if self._stat_mtime() != self._mtime:
            self.reload(now)

    def save(self) -> bool:
        """Scrive in modo atomico (tmp + replace): un crash a metà non lascia un
        JSON troncato — che, essendo illeggibile, farebbe *dimenticare* le revoche."""
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=str(self._path.parent),
                                       prefix=".revoked-", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    dati = dict(self._entries)
                    if self.non_prima_di:
                        dati[CHIAVE_SOGLIA] = self.non_prima_di
                    json.dump(dati, fh)
                    fh.flush()
                    os.fsync(fh.fileno())   # senza, dopo un crash il file rinominato può essere vuoto
                os.chmod(tmp, 0o600)
                os.replace(tmp, self._path)
            except OSError:
                os.unlink(tmp)
                raise
        except OSError:
            return False
        self._mtime = self._stat_mtime()
        return True

    # ───── API ─────

    def revoke(self, jti: str, expires_at: float, now: float | None = None) -> bool:
        """Revoca `jti` fino alla scadenza del token. True se persistita su disco."""
        if not jti:
            return False
        now = time.time() if now is None else now
        self._sync(now)
        self._entries = prune(self._entries, now)
        self._entries[str(jti)] = float(expires_at)
        return self.save()

    def is_revoked(self, jti: str, now: float | None = None) -> bool:
        if not jti:
            return False
        self._sync(now)
        return str(jti) in self._entries

    def __len__(self) -> int:
        return len(self._entries)


# ───── il `next` del login: relativo vero o same-origin, niente altro (H30) ─────
# Sta QUI, e non in admin.py, perché admin.py importa starlette e la CI non può
# testarlo. Un bypass di open-redirect è tornato una volta in un rilievo che
# risultava CHIUSO: senza test, tornerà ancora.

def safe_next_url(next_url: str, public_base: str, fallback: str = "/admin/setup") -> str:
    """
    Ritorna `next_url` se è un redirect lecito, altrimenti `fallback`.

    Lecito = path relativo VERO, oppure stessa ORIGINE di public_base.

    Le tre trappole, tutte incontrate sul campo:
    - `//evil.com` e `/\\evil.com` cominciano per "/" ma sono protocol-relative:
      il browser li manda FUORI.
    - `startswith(base)` è un match di PREFISSO, non di ORIGINE: con base
      `https://host`, l'URL `https://host.evil.com/` lo supera. Dopo la base ci
      DEVE essere la fine dell'URL o un separatore (`/`, `?`, `#`).
    - I browser CANCELLANO tab/CR/LF dagli URL: `/\\t/evil.com` ridiventa
      `//evil.com` DOPO il nostro controllo. Un `next` con caratteri di controllo
      non è comunque un URL lecito.
    """
    if not next_url:
        return fallback
    if any(ord(c) < 0x20 or ord(c) == 0x7f for c in next_url):
        return fallback
    if next_url.startswith("/") and not next_url.startswith(("//", "/\\")):
        return next_url
    base = (public_base or "").rstrip("/")
    if base and next_url.startswith(base):
        rest = next_url[len(base):]
        if rest == "" or rest[0] in "/?#":
            return next_url
    return fallback


def ore_da(iso_utc: str, now: float | None = None) -> int | None:
    """Ore intere trascorse da un timestamp «%Y-%m-%dT%H:%M:%SZ», o None.

    Sta qui e non in admin.py per la ragione dichiarata in testa a questo modulo:
    in admin.py non sarebbe testabile (la CI gira i test stdlib-only, admin.py
    importa starlette e pydantic) — e una logica che decide COSA LEGGE L'UTENTE
    non può stare dove nessun test la guarda.

    `None` è un TERZO stato e non va confuso con zero: «non so quando è stato
    controllato» ha un rimedio diverso da «è appena stato controllato», e chi
    chiama deve poterli distinguere. È il motivo per cui il fallimento non
    ritorna 0 — che si leggerebbe come «adesso».

    Un istante nel futuro (orologi non allineati fra host e container) dà 0, mai
    un numero negativo: «-3 ore fa» in una pagina è un difetto che si nota, ma
    ci si arriva solo in produzione.
    """
    try:
        t = time.strptime(str(iso_utc), "%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, TypeError):
        return None
    return max(0, int(((now if now is not None else time.time()) - calendar.timegm(t)) // 3600))


# Soglia oltre la quale «l'avviso è vecchio» diventa «il controllo non sta
# girando». NON è un numero scelto a occhio: viene da systemd/vps1777-check-
# update.timer, che dichiara `OnCalendar=daily` + `RandomizedDelaySec=4h` ⇒
# l'intervallo MASSIMO LEGITTIMO fra due controlli è 24+4 = 28h. 30 aggiunge un
# margine per `Persistent=true`, che dopo un riavvio recupera un giro saltato.
#
# 🔴 La prima versione aveva 26 e fabbricava un falso allarme su un timer SANO
# (misurato sulla VPS: LAST 02:25 → NEXT 00:20 = 21h55m, il delay varia davvero).
# Un presidio che grida quando non c'è niente è quello che si impara a ignorare:
# è il modo più affidabile di disattivarne uno. Trovato da abdd732a leggendo
# l'unità, non il codice.
#
# ⚠️ Se qualcuno cambia `RandomizedDelaySec` nel .timer, questa soglia va rivista:
# il numero vive qui, la sua ragione vive in un file che nessuno rilegge. Il test
# `test_soglia_stale_copre_il_ritardo_massimo_del_timer` lega i due valori, così
# la traccia non si perde.
CHECK_TIMER_MAX_H = 28          # daily (24h) + RandomizedDelaySec (4h)
CHECK_STALE_H = 30


def stato_dopo_refresh_fallito(prev: dict, spiega: str, dettaglio: str,
                               now_iso: str) -> dict:
    """Cosa scrive il gateway in update_status.json quando il SUO refresh fallisce.

    Il refresh dal gateway è best-effort e dal fix H50 fallisce PER PROGETTO
    (niente egress): quel fallimento non è un check avvenuto. La prima versione
    scriveva `error` + `checked_at=now` nello stesso file del check host — e
    siccome `classe_verdetto_update` fa vincere errore-check su tutto, un
    «aggiornamento disponibile» fresco e valido spariva dalla card al primo
    Ricontrolla (misurato al collaudo vergine, 27/08: il bottone update c'era,
    un refresh dopo non c'era più — H70). Doppio danno: ri-datare `checked_at`
    su un check MAI avvenuto azzerava anche l'anti-stantio (timer-fermo).

    Qui: campi separati (`refresh_error`/`refresh_error_at`), il verdetto del
    check host — `error`, `checked_at`, `latest` — resta suo. Sta in admin_core
    per la stessa ragione di classe_verdetto_update: in admin.py nessun test
    stdlib-only la guarderebbe."""
    out = dict(prev)
    out["refresh_error"] = spiega + dettaglio
    out["refresh_error_at"] = now_iso
    return out


def _versione_maggiore(a: object, b: object) -> bool:
    """Il confronto di riserva, per numeri: fra stringhe «0.10» verrebbe prima di «0.9»."""
    def numeri(v: object) -> tuple[int, ...]:
        return tuple(int(x) for x in re.findall(r"\d+", str(v)))
    return numeri(a) > numeri(b)


def classe_verdetto_update(current: str, latest: str | None, checked_at: str,
                           error: str | None, now: float | None = None,
                           piu_recente=None) -> tuple[str, int | None]:
    """Quale VERDETTO mostra la card degli aggiornamenti, e con che età.

    Restituisce (classe, ore) — la resa HTML resta in admin.py, la DECISIONE sta
    qui perché in admin.py nessun test la guarderebbe (starlette+pydantic: la CI
    gira i test stdlib-only). Misurato il 26/07: zero test nominavano
    update_check/update_status/_fetch in tutto il repo, cioè il ramo che l'utente
    legge a ogni visita non era coperto da niente.

    `piu_recente(a, b)` è iniettato (in produzione: version_gt) per non tirare
    dentro un altro modulo: il confronto è SEMPRE per versione e mai `!=`, perché
    /releases/latest può servire una risposta stantia dalla cache di GitHub e un
    `!=` proporrebbe un downgrade.

    Le classi, e perché sono distinte:
      errore-check          il check è fallito: il dato è stantio e si sa perché
      aggiornamento         c'è una versione più nuova
      latest-piu-vecchia    GitHub ha risposto con una release più VECCHIA della
                            corrente (cache stantia): non è un aggiornamento
      aggiornato            sei all'ultima, e l'età del controllo sta nel range
      timer-fermo           sei all'ultima SECONDO un controllo più vecchio del
                            suo stesso ciclo ⇒ il problema non è il dato, è che
                            il controllo potrebbe non girare più: rimedio diverso
      data-illeggibile      non si sa QUANDO è stato controllato (≠ «adesso»)
      mai-controllato       non è mai girato
    """
    if error:
        return ("errore-check", None)
    cmp_ = piu_recente or _versione_maggiore
    if latest and cmp_(str(latest), current):
        # L'ETÀ SERVE QUI PIÙ CHE ALTROVE, e la prima versione non la dava.
        # Trovato dall'artefatto del round-6 (27/07): avevo messo il perimetro sul
        # ramo tranquillo («sei aggiornato — controllato N ore fa») e non su quello
        # che porta a un'AZIONE. Ma è qui che l'operatore preme «aggiorna» su un
        # dato che può avere fino a 28h: nel frattempo può essere uscita una
        # versione più nuova, o quella release può essere stata ritirata.
        # Un'asimmetria che dava il contesto dove non decide nulla e lo toglieva
        # dove decide.
        return ("aggiornamento", ore_da(checked_at, now=now))
    if latest and str(latest) != current:
        return ("latest-piu-vecchia", None)
    if not latest:
        return ("mai-controllato", None)
    ore = ore_da(checked_at, now=now)
    if ore is None:
        return ("data-illeggibile", None)
    return ("timer-fermo" if ore >= CHECK_STALE_H else "aggiornato", ore)


def testo_verdetto_update(classe: str, ore: int | None, current: str,
                          latest: str | None, errore: str | None) -> str:
    """Il TESTO che l'operatore legge nella card aggiornamenti. Niente HTML.

    Sta qui e non in admin.py per la ragione che l'artefatto del round-6 ha
    formulato meglio di noi: «applica prima il rimedio di COPERTURA, poi quello
    di INTERFACCIA — se inverti, scrivi una frase corretta che sfuggirebbe
    comunque ai test». Stanotte abbiamo fatto esattamente l'errore descritto:
    corretto il tempo del verbo («al controllo di N ore fa ERI…» invece di «SEI»)
    dentro admin.py, che i test non attraversano — misurato allo 0% con
    sys.settrace. La logica era presidiata, la frase no: il difetto poteva
    tornare il giorno dopo e nessun controllo se ne sarebbe accorto.

    Le regole che queste stringhe DEVONO rispettare, e che ora un test può
    pretendere invece di sperarci:
      · un verdetto sul mondo esterno sta al PASSATO e porta la propria età —
        datare una frase non la rende condizionale, lo fa il tempo del verbo;
      · il ramo che porta a un'AZIONE (c'è un aggiornamento) porta l'età come e
        più degli altri: è lì che si preme il pulsante;
      · «non so quando» non si scrive mai come «adesso».
    """
    if classe == "errore-check":
        return (f"Ultimo check fallito ({errore}) — dato stantio.")
    if classe == "aggiornamento":
        eta = (f" — rilevato da un controllo di {ore} ore fa" if ore is not None
               else " — data del controllo non leggibile")
        return f"Aggiornamento disponibile: v{latest} (sei alla {current}){eta}."
    if classe == "latest-piu-vecchia":
        return (f"Sei alla v{current} — l'ultima release nota (v{latest}) è più "
                "vecchia: check stantio, nessun aggiornamento.")
    if classe == "data-illeggibile":
        return ("All'ultimo controllo eri alla versione più recente "
                "(quando sia stato fatto, non è leggibile).")
    if classe == "timer-fermo":
        return (f"Ultimo controllo {ore} ore fa, più del ciclo giornaliero: il "
                "controllo automatico potrebbe non essere attivo "
                "(systemctl status vps1777-check-update.timer). A quel momento "
                f"eri alla v{current}, l'ultima.")
    if classe == "aggiornato":
        return f"Al controllo di {ore} ore fa eri alla versione più recente."
    if classe != "mai-controllato":
        return f"Stato del controllo non riconosciuto ({classe})."
    return "Nessun check ancora eseguito (il timer gira una volta al giorno)."


# ─────────────────────────────────────────── /admin/audit — che cosa si mostra
# 20/09/2026: la pagina mostrava gli ultimi 200 eventi e 198 su 200 erano `proxy_request` (uno per chiamata MCP). Login,
# errori, mismatch: sepolti. 27/12/2026: li cercava ancora solo fra le ultime 1000 righe, e una raffica qualunque li
# nascondeva. La selezione sta qui (stdlib-only, testata); admin.py la veste, e la Mini App la usa com'è.
AUDIT_LETTURA = 1000          # quanti eventi si contano per i bottoni (≤ audit.MAX_READ_LIMIT)
AUDIT_MOSTRA = 200            # quanti se ne mostrano


def audit_da_mostrare(leggi: Callable[..., tuple[list[dict], dict]], tipo: str = "",
                      mostra: int = AUDIT_MOSTRA) -> tuple[list[dict], dict]:
    """(gli eventi in ordine cronologico, lo stato della lettura). `leggi` è `audit.leggi_recenti`. `tipo` vuoto = la
    storia e ciò che fanno gli anonimi, metà per uno: nessuno dei due nasconde l'altro, e il traffico dei connettori
    resta fuori; «tutti» = le ultime righe, qualunque siano; altrimenti solo quel tipo."""
    if tipo == "tutti":
        return leggi(mostra)
    if tipo:
        return leggi(mostra, tipo=tipo)
    anonimi, _ = leggi(mostra // 2, gruppo="anonimi")
    storia, stato = leggi(mostra - len(anonimi), gruppo="storia")
    return sorted([*storia, *anonimi], key=lambda e: str(e.get("ts") or "")), stato


def conta_audit(eventi: list[dict]) -> dict[str, int]:
    """Quanti per tipo. Un evento senza `event` conta come «?»."""
    conteggi: dict[str, int] = {}
    for e in eventi:
        t = str(e.get("event") or "?")
        conteggi[t] = conteggi.get(t, 0) + 1
    return conteggi


# ─────────────────────────────────────────── /admin/update — il changelog
# L'estratto arriva TRONCATO a un numero di caratteri (writer: cmd_check sull'host
# e update_check nel gateway): finiva a metà frase («…solo in parte\ncon»). Qui si
# torna all'ultimo confine di paragrafo, e si dice che è un estratto.
_FINE_FRASE = ".!?…)»\"'`"


def taglia_a_paragrafo(testo: str) -> tuple[str, bool]:
    """(testo, tagliato). Se l'estratto non finisce con una frase compiuta, toglie
    l'ultimo paragrafo o l'ultima voce di lista incompleti. Se non c'è un confine
    a cui tornare, lascia il testo e segnala il taglio."""
    t = (testo or "").rstrip()
    if not t:
        return "", False
    if t[-1] in _FINE_FRASE or t.endswith("```"):
        return t, False
    confine = max(t.rfind("\n\n"), t.rfind("\n- "), t.rfind("\n* "), t.rfind("\n#"))
    if confine <= 0:
        return t, True
    return t[:confine].rstrip(), True


def _md_in_linea(s: str) -> str:
    """Una riga di testo: PRIMA l'escape, poi i soli tre segni ammessi (codice, grassetto, link https)."""
    import html as _h

    s = _h.escape(s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"\[([^\]]+)\]\((https://[^)\s]+)\)",
               r'<a href="\2" target="_blank" rel="noopener">\1</a>', s)
    return s


class _MdMinimo:
    """Lo stato di `md_minimo` mentre legge: ciò che è uscito, il paragrafo aperto, la lista aperta."""

    def __init__(self) -> None:
        self.out: list[str] = []
        self.para: list[str] = []
        self.in_ul = False

    def chiudi_para(self) -> None:
        if self.para:
            self.out.append("<p>" + " ".join(self.para) + "</p>")
            self.para.clear()

    def chiudi_ul(self) -> None:
        if self.in_ul:
            self.out.append("</ul>")
            self.in_ul = False

    def voce(self, s: str) -> None:
        self.chiudi_para()
        if not self.in_ul:
            self.out.append("<ul>")
            self.in_ul = True
        self.out.append(f"<li>{_md_in_linea(s[2:])}</li>")

    def riga(self, s: str) -> None:
        if s.startswith("#"):
            self.chiudi_para()
            self.chiudi_ul()
            self.out.append(f"<h3>{_md_in_linea(s.lstrip('#').strip())}</h3>")
        elif s.startswith(("- ", "* ")):
            self.voce(s)
        elif not s:
            self.chiudi_para()
            self.chiudi_ul()
        elif self.in_ul and self.out and self.out[-1].endswith("</li>"):
            self.out[-1] = self.out[-1][:-5] + " " + _md_in_linea(s) + "</li>"   # voce su più righe
        else:
            self.para.append(_md_in_linea(s))


def md_minimo(testo: str) -> str:
    """Il markdown di un changelog reso in HTML SICURO (tutto passa da html.escape
    PRIMA dei tag): titoli, liste, grassetto, codice, link https. Niente di più:
    un changelog non ha bisogno di un renderer, ha bisogno di non finire in un
    <pre> con gli asterischi in vista."""
    m = _MdMinimo()
    for riga in (testo or "").splitlines():
        m.riga(riga.strip())
    m.chiudi_para()
    m.chiudi_ul()
    return "\n".join(m.out)


# ─────────────────────────────────────────── /admin/salute (P11, 05/10/2026)
# Le righe di `onboarding/salute.json`, scritto da `vps1777 check` una volta al giorno.
# Il rischio dichiarato è «un verde vecchio»: se il timer smette di girare, le righe
# restano ok per sempre. Ogni riga porta l'età della SUA misura, e oltre la soglia del
# timer (la stessa di «il controllo non sta girando») diventa vecchia qualunque stato
# dica. Una riga senza data è vecchia per definizione; uno stato fuori vocabolario vale
# «non misurato», mai verde.
SALUTE_VECCHIA_ORE = CHECK_STALE_H
SALUTE_STATI = ("ok", "attenzione", "guasto", "non_misurato")


def righe_salute(dati: dict, now: float | None = None) -> list[dict]:
    righe = dati.get("righe") if isinstance(dati, dict) else None
    if not isinstance(righe, list):
        return []
    out = []
    for r in righe:
        if not isinstance(r, dict):
            continue
        ore = ore_da(r.get("misurato_il") or "", now)
        stato = r.get("stato") if r.get("stato") in SALUTE_STATI else "non_misurato"
        out.append({"voce": str(r.get("voce") or "?"), "stato": stato,
                    "dettaglio": str(r.get("dettaglio") or ""),
                    "misurato_il": r.get("misurato_il"), "ore": ore,
                    "vecchia": ore is None or ore > SALUTE_VECCHIA_ORE})
    return out


# ── la mappa dei temi: cosa mostrare al proprietario ────────────────────────────
# `stato_del_tema` è il gemello di quello in services/archive-mcp/app/temi.py: i servizi hanno
# build separate, e un filtro di sicurezza in due copie diverge in silenzio. Le tiene uguali un
# test che legge entrambi i file (test_temi.py).
# Il marchio che libera un tema RICORDANDO quali archivi riservati toccava (la spiegazione intera
# sta accanto al gemello, in services/archive-mcp/app/temi.py).
LIBERO_VISTI_I_RISERVATI = "libero+riservati:"


def marchio_per(tema: dict, stato: str, a_schermo: list[str] | tuple[str, ...] = ()) -> str:
    """Il marchio da scrivere quando il proprietario sceglie `stato` per questo tema: un «libero»
    su un tema che tocca archivi riservati ricorda quali AVEVA DAVANTI.

    `tema` è quello sul disco adesso; `a_schermo` sono i nomi che la pagina gli ha mostrato
    (un campo nascosto del form). Si ricorda l'INTERSEZIONE: fra la pagina aperta e il clic può
    passare un ricalcolo che aggiunge al tema un archivio riservato, e senza questo il «libero»
    avrebbe liberato un archivio mai visto. Il form non può allargare (ciò che non è sul disco
    si scarta); chi ne ha visti di meno libera solo quelli, e il tema torna da guardare."""
    sul_disco = {str(n) for n in (tema.get("riservati") or [])}
    visti = sorted(sul_disco & {str(n) for n in a_schermo})
    if stato == "libero" and visti:
        return LIBERO_VISTI_I_RISERVATI + ",".join(visti)
    return stato


def stato_del_tema(tema: dict, marchi: dict) -> str:
    m = marchi.get(str(tema.get("id")))
    dentro = set(tema.get("riservati") or [])     # gli archivi riservati che il tema tocca OGGI
    if m == "riservato":
        return "riservato"
    if m == "libero":
        # un «libero» dato quando il tema non toccava archivi riservati non vale per quelli
        return "da_guardare" if dentro else "libero"
    if isinstance(m, str) and m.startswith(LIBERO_VISTI_I_RISERVATI):
        visti = {n for n in m[len(LIBERO_VISTI_I_RISERVATI):].split(",") if n}
        # liberato sapendo di QUEGLI archivi: se oggi ne tocca uno in più, si riguarda
        return "libero" if dentro <= visti else "da_guardare"
    if m is not None:
        return "riservato"      # un marchio che non si capisce chiude, non apre
    return "da_guardare" if tema.get("da_guardare") else "libero"


def temi_da_mostrare(mappa: dict, marchi: dict) -> list[dict]:
    """Prima quelli da guardare: è per loro che il proprietario apre la pagina."""
    ordine = {"da_guardare": 0, "riservato": 1, "libero": 2}
    temi = mappa.get("temi") if isinstance(mappa, dict) else None
    return sorted([t for t in (temi or []) if isinstance(t, dict)],
                  key=lambda t: (ordine[stato_del_tema(t, marchi)], -int(t.get("scambi") or 0)))
