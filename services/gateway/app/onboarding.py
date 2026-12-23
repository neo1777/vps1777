"""
/admin/setup — pannello di onboarding (timbro 1777).

Raccoglie i dati che mancano per rendere lo stack pienamente operativo:
  - Tailscale auth-key
  - Telegram bot token + owner id
  - PUBLIC_BASE (URL pubblico, opzionale: di norma lo ricava deploy.sh dopo
    il login Tailscale)
  - il profilo NotebookLM (tar.gz di profiles/default/, dalla pagina dedicata /admin/nlm)

Il gateway NON ha privilegi Docker né accesso ai secret host (montati ro):
quindi NON applica le azioni. Scrive i valori in
  $ONBOARDING_DIR/pending.json   (bind-mount condiviso col PC)
e l'utente lancia dal proprio PC:
  ./deploy.sh --apply
che legge il file via SSH, scrive i veri secret/.env, fa `tailscale up`,
imposta PUBLIC_BASE e riavvia i servizi.

Questo separa nettamente "raccolta dati" (web, senza privilegi) da
"applicazione" (deploy.sh dal PC, con SSH+sudo).
"""
from __future__ import annotations

import html
import os
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from .admin import _csrf_token, _layout, _read_json, _require_admin
from . import accesso, admin_core, nlm_client
from .audit import audit
from .settings import get_settings


async def _status() -> dict[str, tuple[str, str]]:
    """
    Ritorna {chiave: (stato, dettaglio)} con stato in {ok,warn,off}.
    Euristiche lato gateway (non ha visibilità diretta sul sidecar Tailscale).
    """
    s = get_settings()
    out: dict[str, tuple[str, str]] = {}

    # PUBLIC_BASE / URL
    pb = s.gateway_public_base
    # 📌 Qui il verde è ONESTO ma va detto cosa promette: `PUBLIC_BASE` è una riga
    # del `.env`, quindi «ok» significa **«è impostato»**, non «risponde». La
    # differenza col Funnel qui sotto — dove «attivo» era un'affermazione sul mondo
    # dedotta dalla stessa stringa — è che lì il verde mentiva, qui è ambiguo: con
    # caddy giù questa riga resta verde, e questa è la pagina che l'utente apre
    # PROPRIO per sapere cosa manca. ⇒ il livello resta, la parola lo qualifica.
    if pb and pb.startswith("https://"):
        out["url"] = ("ok", f"{pb} — configurato (non è una prova che risponda)")
    elif pb:
        out["url"] = ("warn", pb)
    else:
        out["url"] = ("off", "non impostato")

    # Tailscale — è una DEDUZIONE, e adesso lo dice.
    # 🔴 Qui c'era ("ok", "Funnel attivo") dedotto da `.ts.net` in PUBLIC_BASE:
    # una stringa del `.env` che NON cambia mai se l'auth-key scade, se il nodo
    # esce dal tailnet, o se qualcuno spegne il Funnel per manutenzione e non lo
    # riaccende. ⚠️ Ed è la pagina che l'utente apre proprio per sapere COSA
    # MANCA: era l'ultimo posto in cui potesse stare un verde non misurato.
    # ⭐ È il gemello del difetto curato in `90fd647` (l'installer chiudeva la
    # porta 8080 fidandosi di `tailscale funnel status`): stessa forma, altro
    # file — la cura non si era propagata.
    # 📌 La forma giusta è SEI RIGHE PIÙ SOTTO, in questo stesso file:
    # `nlm_client.status()` risponde `None` quando non sa, «invece di mentire».
    # 🖐️ Il dato vero esiste e non è collegato: `funnel_ok` (tools/vps1777.py)
    # esce su Internet e rientra, gira ogni giorno dentro `vps1777 check` e
    # finisce in `var/state.json`. Portarlo fin qui vuole un canale come
    # `update_status.json`/`secrets_status.json` — è il passo successivo,
    # dichiarato e NON fatto qui: meglio un giallo onesto di un verde dedotto.
    # 20/09/2026 — il passo «dichiarato e NON fatto» qui sopra è fatto: `vps1777
    # check` (timer giornaliero sull'host) scrive l'esito di `funnel_ok` in
    # onboarding/raggiungibilita.json e questa pagina lo legge. Il gateway resta
    # senza uscita su Internet (H50): la sonda è dell'host, e qui si dice di chi è
    # e di quando. Senza il file (release vecchia sull'host, timer mai girato) la
    # riga resta quella onesta di prima.
    if pb and ".ts.net" in pb:
        out["tailscale"] = (_sonda_dell_host(s)
                            or ("warn", "URL Funnel configurato — non verificato da qui"))
    else:
        out["tailscale"] = ("off", "non configurato")

    # NotebookLM auth: il profilo lo possiede nb1777-mcp (H6) — il gateway non
    # monta più quel volume, chiede lo stato su rete interna.
    nlm = await nlm_client.status()
    if nlm is None:
        out["nlm"] = ("warn", "nb1777-mcp non raggiungibile")
    elif nlm.get("ok"):
        out["nlm"] = ("ok", "profilo nlm presente")
    else:
        out["nlm"] = ("off", "profilo nlm non caricato")

    # Bot Telegram
    # H54: il pannello dice COSA c'è, non «token sì/no». Un'installazione migrata
    # alla chiave derivata è configurata — meglio di prima — e un pannello che le
    # dicesse «token non impostato» manderebbe a rimontare proprio il segreto che
    # si è appena tolto.
    if s.effective_webapp_secret:
        out["bot"] = ("ok", "chiave Mini App derivata (il token intero non è montato)")
    elif s.effective_bot_token:
        out["bot"] = ("ok", "token presente")
    else:
        out["bot"] = ("off", "token non impostato")

    return out


def _sonda_dell_host(s) -> tuple[str, str] | None:
    """Legge onboarding/raggiungibilita.json (scritto da `vps1777 check`, che esce
    su Internet e rientra). None = nessuna sonda mai scritta. Stantia oltre
    CHECK_STALE_H: il dato c'è ma non vale più — e lo si dice, senza colore verde."""
    st = _read_json(Path(s.onboarding_dir) / "raggiungibilita.json")
    if not isinstance(st, dict) or "ok" not in st:
        return None
    quando = str(st.get("checked_at") or "")
    dettaglio = str(st.get("dettaglio") or "")
    ore = admin_core.ore_da(quando)
    if ore is None or ore > admin_core.CHECK_STALE_H:
        return ("warn", f"ultima sonda dall'host: {quando or 'senza data'} — stantia "
                        f"(oltre {admin_core.CHECK_STALE_H}h): il timer vps1777-check-update non gira?")
    # «Non sorvegliato» ha `ok` vero (non è un guasto) ma non è un verde: la sonda dovrebbe
    # guardare e non sa dove. Il campo lo scrive la CLI; la frase copre un file scritto da una
    # CLI di prima del campo.
    if st.get("ok") and (st.get("sorvegliato") is False or dettaglio.startswith("NON SORVEGLIATO")):
        return ("warn", f"{dettaglio} — sonda dall'host di {ore}h fa ({quando})")
    if st.get("ok"):
        return ("ok", f"{dettaglio or 'risponde da Internet'} — sonda dall'host di {ore}h fa ({quando})")
    return ("off", f"NON risponde da Internet: {dettaglio} — sonda dall'host di {ore}h fa ({quando})")


def _pending_path() -> Path:
    s = get_settings()
    d = Path(s.onboarding_dir)
    d.mkdir(parents=True, exist_ok=True)
    return d / "pending.json"


# pending.json contiene authkey Tailscale + bot token IN CHIARO finché non parte
# `deploy.sh --apply` (che lo consuma e lo cancella). Se l'apply non arriva mai,
# quei segreti resterebbero a marcire su disco → TTL: dopo PENDING_TTL il file è
# considerato scaduto e cancellato alla prima lettura (auto-wipe) — H36.
PENDING_TTL = timedelta(hours=24)


def _pending_is_stale(submitted_at: str | None, now: datetime) -> bool:
    """True se il pending è più vecchio di PENDING_TTL. Logica pura (testabile).

    Fail-closed: senza timestamp, o con un timestamp non parsabile, lo si tratta
    come scaduto (meglio ri-chiedere i dati che tenere segreti di età ignota)."""
    if not submitted_at:
        return True
    try:
        ts = datetime.fromisoformat(submitted_at)
    except ValueError:
        return True
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return now - ts > PENDING_TTL


def _read_pending() -> dict:
    """Legge pending.json applicando il TTL. Se assente/illeggibile → {}. Se
    scaduto → lo cancella (auto-wipe dei segreti in chiaro) e ritorna {}."""
    pp = _pending_path()
    try:
        data = json.loads(pp.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (json.JSONDecodeError, OSError):
        return {}
    if not isinstance(data, dict) or _pending_is_stale(
        data.get("submitted_at"), datetime.now(timezone.utc)
    ):
        # il file porta segreti in chiaro: se non si riesce a cancellarlo lo si DICE, con un
        # evento diverso, invece di registrare una scadenza che non è avvenuta
        try:
            pp.unlink()
            audit({"event": "onboarding_pending_expired"})
        except OSError as exc:
            audit({"event": "onboarding_pending_expire_err", "error": str(exc)})
        return {}
    return data


# La FORMA di ciò che il modulo accetta, campo per campo: le stesse espressioni con cui
# `deploy.sh --apply` giudica questi valori prima di usarli (RE_TS_KEY, RE_TG_TOKEN, RE_NUMERO,
# RE_URL_HTTPS; una prova le tiene uguali). Qui servono a un'altra cosa: il gestore delle
# password di un browser può compilare da sé un campo con la password dell'admin (visto il
# 12/12/2026 su una macchina di prova), e senza questo controllo un «Salva» la scriverebbe in
# chiaro in pending.json. Si confronta l'INTERA stringa (`fullmatch`).
_FORME = {
    "tailscale_authkey": r"tskey-[A-Za-z0-9-]+",
    "telegram_bot_token": r"[0-9]{5,}:[A-Za-z0-9_-]{30,}",
    "telegram_owner_id": r"[0-9]{1,20}",
    "public_base": r"https://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[A-Za-z0-9._~/-]*)?",
}
# Come si chiama il campo sulla pagina e che cosa ci si aspetta: è ciò che il rifiuto dice.
# Il valore rifiutato non si ripete MAI, né nel messaggio né nell'audit: può essere una password.
_ATTESO = {
    "tailscale_authkey": "Tailscale auth-key (comincia per tskey-)",
    "telegram_bot_token": "TELEGRAM_BOT_TOKEN (numero, due punti, gettone)",
    "telegram_owner_id": "TELEGRAM_OWNER_ID (solo cifre)",
    "public_base": "PUBLIC_BASE (un indirizzo https://, senza query)",
}


# I campi da cui dipende CHI conferma l'ingresso (accesso.py): il bot, il suo proprietario e
# l'indirizzo che il messaggio apre.
_DELLA_CONFERMA = ("telegram_bot_token", "telegram_owner_id", "public_base")


def _rifiuto(pending: dict[str, str], email: str | None) -> Response | None:
    """Perché questi valori non si salvano, o None. Due motivi: dipendono dalla conferma su Telegram
    accesa (chi avesse una sessione per una volta sola la sposterebbe sul proprio Telegram), o non
    hanno la forma del loro campo."""
    bloccati = [k for k in _DELLA_CONFERMA if k in pending] if accesso.accesa() else []
    storti = _senza_forma(pending)
    if bloccati:
        campi, perche = bloccati, "La conferma su Telegram è accesa e dipende da questi campi: "
        poi = ". Spegnila in Accesso, salva, e riaccendila."
    elif storti:
        campi, perche = storti, "Non hanno la forma attesa: "
        poi = (". Se non li hai scritti tu, li ha compilati il gestore delle password del browser: "
               "svuotali e riprova.")
    else:
        return None
    audit({"event": "onboarding_pending_rifiutato", "by": email, "fields": campi})
    messaggio = "Niente è stato salvato. " + perche + "; ".join(_ATTESO[k] for k in campi) + poi
    return RedirectResponse(f"/admin/setup?msg={quote_plus(messaggio)}&kind=err", status_code=303)


def _senza_forma(valori: dict[str, Any]) -> list[str]:
    """I campi compilati con qualcosa che non ha la loro forma, nell'ordine della pagina. Vale
    anche per ciò che si legge da `pending.json`, dove un valore può non essere una stringa."""
    return [k for k in _FORME if k in valori
            and not (isinstance(valori[k], str) and re.fullmatch(_FORME[k], valori[k]))]


def _senza_i_malformati(existing: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Ciò che era già in attesa, tolti i campi senza la loro forma, e i nomi di quelli tolti.
    Un valore salvato prima che il controllo esistesse (la password dell'admin messa dal
    browser nel campo sbagliato) resterebbe nel file, e ogni «Salva» gli allungherebbe la vita
    (`submitted_at`, H36)."""
    vecchi = _senza_forma(existing)
    return {k: v for k, v in existing.items() if k not in vecchi}, vecchi


def _riga_della_conferma() -> str:
    stato, testo = ("ok", "accesa") if accesso.accesa() else ("warn", "spenta: basta la password")
    return (f'<div class="status-row"><span class="dot {stato}"></span><span class="lbl">Conferma su Telegram '
            f'all\'ingresso</span><span class="val"><a href="/admin/accesso">{testo}</a></span></div>')


def in_sospeso_per_la_conferma() -> list[str]:
    """I campi da cui dipende la conferma che aspettano `deploy.sh --apply`, coi nomi della pagina:
    la conferma non si accende finché ci sono, o il prossimo apply cambierebbe chi conferma."""
    return [_ATTESO[k].split(" (")[0] for k in _DELLA_CONFERMA if _read_pending().get(k)]


async def setup_view(request: Request) -> Response:
    email, redirect = await _require_admin(request)
    if redirect:
        return redirect

    if request.method == "POST":
        form = await request.form()
        pending: dict[str, str] = {}
        # Solo i campi compilati finiscono nel pending (merge non distruttivo).
        # _read_pending applica il TTL: se il precedente è scaduto si riparte da
        # zero (niente merge su segreti vecchi) invece di prolungarne la vita.
        existing = _read_pending()
        pp = _pending_path()
        for key in _FORME:
            val = str(form.get(key, "")).strip()
            if val:
                pending[key] = val
        # Tutto o niente: se un campo non ha la sua forma non si salva nemmeno il resto, così
        # «salvato» vuol dire che è entrato ogni campo compilato.
        rifiuto = _rifiuto(pending, email)
        if rifiuto is not None:
            return rifiuto
        # Ciò che era già in attesa passa dallo stesso controllo; l'audit dei campi scartati si
        # scrive DOPO la scrittura riuscita: prima, una scrittura fallita avrebbe lasciato nel
        # registro «scartati» e nel file i valori.
        existing, vecchi = _senza_i_malformati(existing)
        merged = {**existing, **pending}
        merged["submitted_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        # Tutto o niente, e mai leggibile da altri: il temporaneo NASCE a 0600 (con `write_text`
        # il file coi segreti aveva i permessi dell'umask fino al `chmod`, e un'interruzione
        # lo lasciava troncato).
        tmp = pp.with_name(f".{pp.name}.{os.getpid()}.tmp")
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(merged, indent=2))
            os.replace(tmp, pp)
        except OSError as exc:
            try:
                os.unlink(tmp)
            except OSError:
                pass    # può non essere mai nato; l'errore vero va nella pagina, qui sotto
            # Il testo dell'errore resta nell'audit, non nell'indirizzo del rimando: oggi porta
            # un percorso, ma ciò che finisce in un URL finisce in cronologia e registri.
            audit({"event": "onboarding_pending_write_err", "by": email, "error": str(exc)})
            return RedirectResponse(
                "/admin/setup?msg=" + quote_plus("Errore di scrittura sul server: niente è stato "
                                                 "salvato. Il dettaglio è nel registro di audit.")
                + "&kind=err", status_code=303)
        # Audit senza valori sensibili: solo i nomi dei campi
        if vecchi:
            audit({"event": "onboarding_pending_scartati", "by": email, "fields": vecchi})
        audit({"event": "onboarding_pending_saved", "by": email, "fields": list(pending)})
        n = len([k for k in pending if k != "submitted_at"])
        quanti = "1+valore+salvato" if n == 1 else f"{n}+valori+salvati"
        return RedirectResponse(
            f"/admin/setup?msg={quanti}.+Ora+lancia+./deploy.sh+--apply+dal+tuo+PC&kind=ok",
            status_code=303,
        )

    # ───── GET ─────
    st = await _status()
    flash = request.query_params.get("msg", "").replace("+", " ")
    flash_kind = request.query_params.get("kind", "ok")

    def dot(state: str) -> str:
        return f'<span class="dot {state}"></span>'

    # _read_pending applica il TTL: un pending scaduto viene cancellato qui (al
    # semplice caricamento della pagina) e non risulta più "in attesa".
    has_pending = bool(_read_pending())

    body = f"""
<header>
  <h1>vps1777 <em>setup</em></h1>
  <div class="who">{html.escape(email)}</div>
</header>

<section>
  <div class="kicker">stato dei componenti</div>
  <div class="status-grid">
    <div class="status-row">{dot(st['tailscale'][0])}<span class="lbl">Tailscale Funnel</span><span class="val">{html.escape(st['tailscale'][1])}</span></div>
    <div class="status-row">{dot(st['url'][0])}<span class="lbl">URL pubblico</span><span class="val">{html.escape(st['url'][1])}</span></div>
    <div class="status-row">{dot(st['nlm'][0])}<span class="lbl">NotebookLM auth</span><span class="val">{html.escape(st['nlm'][1])}</span></div>
    <div class="status-row">{dot(st['bot'][0])}<span class="lbl">Bot Telegram</span><span class="val">{html.escape(st['bot'][1])}</span></div>
    {_riga_della_conferma()}
  </div>
</section>

<form method="POST" action="/admin/setup">
  <section>
    <h2>1 · Tailscale Funnel</h2>
    <p class="hint">Genera una pre-auth key su
      <a href="https://login.tailscale.com/admin/settings/keys" target="_blank">login.tailscale.com/admin/settings/keys</a>
      (Generate auth key, Reusable off). Serve a esporre il gateway su HTTPS pubblico.</p>
    <div class="row stack">
      <label>Tailscale auth-key</label>
      <input type="text" name="tailscale_authkey" class="segreto" placeholder="tskey-auth-..." autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false" data-1p-ignore data-lpignore="true" data-bwignore>
    </div>
  </section>

  <section>
    <h2>2 · Bot Telegram</h2>
    <p class="hint">Token da <a href="https://t.me/BotFather" target="_blank">@BotFather</a>
      (/newbot o Revoke). Owner ID da <a href="https://t.me/userinfobot" target="_blank">@userinfobot</a>.</p>
    <div class="row stack">
      <label>TELEGRAM_BOT_TOKEN</label>
      <input type="text" name="telegram_bot_token" class="segreto" placeholder="123456:AAF..." autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false" data-1p-ignore data-lpignore="true" data-bwignore>
    </div>
    <div class="row stack">
      <label>TELEGRAM_OWNER_ID</label>
      <input type="text" name="telegram_owner_id" placeholder="123456789" autocomplete="off" inputmode="numeric">
    </div>
  </section>

  <section>
    <h2>3 · URL pubblico <span style="color:var(--faint);font-size:13px">(opzionale)</span></h2>
    <p class="hint">Di norma <code>deploy.sh --apply</code> lo ricava da solo dopo il login Tailscale.
      Compila solo se usi Caddy/Cloudflared con un dominio tuo.</p>
    <div class="row stack">
      <label>PUBLIC_BASE</label>
      <input type="text" name="public_base" placeholder="https://vps.tuosito.com" autocomplete="off" spellcheck="false">
    </div>
    <div class="toolbar">
      <button type="submit" class="primary">Salva configurazione</button>
      <a class="btn" href="/admin/nlm">Carica profilo NotebookLM →</a>
    </div>
  </section>
</form>

<section>
  <h2>4 · Applica</h2>
  <p>Dopo aver salvato, dal <strong>tuo PC</strong> (nella cartella del repo):</p>
  <pre><code>./deploy.sh --apply</code></pre>
  <p class="hint">Legge i valori salvati via SSH, configura Tailscale + secret + URL,
    riavvia i servizi. {'<strong style="color:var(--warn)">Config in attesa di applicazione.</strong>' if has_pending else ''}</p>
  <ul>
    <li>Per NotebookLM: usa il bottone sopra (carica il <code>tar.gz</code> del profilo nlm) — è già attivo al volo, senza <code>--apply</code>.</li>
    <li>Dopo l'apply i valori sensibili stanno in file leggibili solo dall'operatore (<code>secrets/*.txt</code> e <code>.env</code>, permessi 600; la auth-key Tailscale viene azzerata dopo l'uso), montati nei container come Docker secret, non cifrati; il file <code>pending.json</code> viene cancellato.</li>
  </ul>
</section>
"""
    return _layout("setup", body, current="setup", flash=flash, flash_kind=flash_kind,
                   csrf=_csrf_token(email))
