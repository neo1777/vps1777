"""accesso — le pagine e le rotte della conferma su Telegram (23/12/2026, H28). La logica sta in
`conferma.py`.

Il giro: password giusta → `chiedi()` mostra un numero e lega il browser alla richiesta con un
biscotto firmato (`typ=attesa`: non è una sessione, nessuna pagina lo accetta come tale) → il bot
sente la richiesta da `/internal/conferme` e manda un bottone che apre la Mini App → il
proprietario tocca il numero (`/app/api/conferme/rispondi`) → il browser manda
`/admin/login/entra`, e SOLO lì nasce la sessione.

Chi decide è la firma di Telegram, che il gateway verifica da sé con la chiave PUBBLICA di Telegram
(`firmata_da_telegram`): non basta avere il token del bot. Chi conosce il segreto del gateway (sta
negli indirizzi dei connettori) sa al più che una richiesta esiste: la rotta interna non dice il
numero, e non ce n'è una per approvare.

Quale bot e quale proprietario: la firma vale per un `bot_id`, che dice il bot stesso quando chiede
le richieste. Il bot e il proprietario che ACCENDONO la conferma si fissano nello stato, e da lì in
poi vale solo il loro sì, anche se il `.env` cambia."""
from __future__ import annotations

import asyncio
import hmac
import html
import json
import time
from pathlib import Path
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response

from . import admin, conferma, miniapp, notifiche, ratelimit
from .admin_core import safe_next_url
from .audit import audit
from .conferma import ACCENDI, CONNETTORE, INGRESSO, SPEGNI
from .jwt_helpers import JWTError, issue, verify
from .miniapp_core import INIT_DATA_MAX_AGE_S, firmata_da_telegram, is_owner, verify_init_data
from .settings import get_settings

BISCOTTO = "vps1777_attesa"
# Il codice d'emergenza vale dieci minuti e può servire anche a richiesta scaduta.
BISCOTTO_S = 900
# La risposta vuole un'initData appena nata: il Bearer della Mini App dura un'ora e la sua initData
# dodici, ed è troppo per un sì che apre il pannello. Il bottone del messaggio ne porta una nuova.
INIT_DATA_FRESCA_S = 600
_bot_id = ""                 # il bot che ha chiesto l'ultima volta: conta solo finché la conferma è spenta
ATTESA_MASSIMA_S = 8.0       # sotto i 10 s che Docker concede allo spegnimento

registro = conferma.Registro()
_APERTURE = ratelimit.RateLimiter(max_calls=5, window_s=900)
_CODICI = ratelimit.RateLimiter(max_calls=10, window_s=900)
# Una richiesta d'ingresso dice che qualcuno ha la password: resta nella storia del registro. Ma chi ha la password può
# farne migliaia al giorno cambiando indirizzo: oltre queste, ogni ora, le righe vanno con quelle degli anonimi.
# Dieci all'ora per 90 giorni sono al più 2,8 MB, e alla storia ne spettano 4 dopo un taglio: sopra 14 non basterebbe più.
CHIESTE_IN_STORIA = 10
_CHIESTE = ratelimit.RateLimiter(max_calls=CHIESTE_IN_STORIA, window_s=3600)


def _stato_file() -> Path:
    return Path(get_settings().audit_log_path).parent / "conferma_telegram.json"


def accesa() -> bool:
    return conferma.accesa(_stato_file())


def telegram_pronto() -> bool:
    """La Mini App può rispondere? Servono il proprietario, la chiave della firma e l'HTTPS (che
    Telegram pretende per aprirla)."""
    s = get_settings()
    return bool(s.telegram_owner_id and s.miniapp_auth_configurata
                and s.gateway_public_base.startswith("https://"))


# ───── il biscotto che lega il browser alla richiesta ─────

def _dai_biscotto(resp: Response, rid: str, tipo: str, legame: str = "") -> None:
    # path "/": la conferma di un connettore torna a /authorize, fuori da /admin
    tok = issue(typ="attesa", sub=get_settings().admin_email, aud="attesa", ttl=BISCOTTO_S,
                extra={"rid": rid, "per": tipo, "legame": legame, "pw": admin._impronta_password()})
    resp.set_cookie(BISCOTTO, tok, max_age=BISCOTTO_S, httponly=True, samesite="strict", path="/",
                    secure=get_settings().gateway_public_base.startswith("https://"))


def _biscotto(request: Request) -> dict[str, Any] | None:
    """I dati del biscotto, se è buono e la password è ancora quella con cui è nato."""
    try:
        c = verify(request.cookies.get(BISCOTTO, ""), expected_typ="attesa", expected_aud="attesa")
    except JWTError:
        return None
    if not hmac.compare_digest(str(c.get("pw") or "").encode("utf-8", "surrogatepass"),
                               admin._impronta_password().encode("utf-8", "surrogatepass")):
        return None
    return c


# ───── la pagina di attesa ─────

_JS = """<script>
(function(){
  var esito=document.getElementById('esito'), fine=document.getElementById('fine');
  function giro(){
    fetch('/admin/login/stato',{cache:'no-store'}).then(function(r){return r.json();}).then(function(d){
      if(d.stato==='approvata'){ esito.textContent='Confermato: vado avanti…'; fine.submit(); return; }
      if(d.stato==='attesa'){ esito.textContent='In attesa della conferma ('+d.resta+' s)'; setTimeout(giro,1500); return; }
      esito.textContent = d.stato==='negata'
        ? 'Dal telefono è arrivato un no. Se il numero era sbagliato, ricomincia. Se non eri tu, cambia la password: chi ci ha provato ha la password o una sessione aperta.'
        : 'La richiesta è scaduta: ricomincia.';
    }).catch(function(){ setTimeout(giro,3000); });
  }
  giro();
})();
</script>"""

_CODICE = """
<form method="POST" action="{azione}">
  <input type="hidden" name="azione" value="fine">{campi}
  <section>
    <div class="kicker">telefono o bot fuori uso</div>
    <p class="hint">Sul server, con l'utente del servizio: <code>vps1777 login-codice</code>. Il codice vale
    dieci minuti e una volta sola.</p>
    <div class="row"><label>codice d'emergenza</label><input type="text" name="codice" required autocomplete="off" spellcheck="false"></div>
    <div class="toolbar"><button type="submit">Usa il codice</button></div>
  </section>
</form>"""


def _pagina(r: conferma.Richiesta | None, tipo: str, *, azione: str, campi: dict[str, str] | None = None,
            motivo: str = "", flash: str = "", csrf: str = "") -> Response:
    """Il numero da toccare, o il motivo per cui non c'è; e, se serve a togliere un blocco, il
    campo del codice (per ACCENDERE no: accendere vuol dire provare che Telegram funziona).
    `campi` tornano col modulo: chi li riceve li ricontrolla, qui viaggiano e basta."""
    nascosti = "".join(f'<input type="hidden" name="{html.escape(k)}" value="{html.escape(v)}">'
                       for k, v in (campi or {}).items())
    indietro = {INGRESSO: "/admin/login", CONNETTORE: ""}.get(tipo, "/admin/accesso")
    ricomincia = f'<a class="btn" href="{indietro}">Ricomincia</a>' if indietro else ""
    if r is None:
        corpo = f'<section><div class="kicker">conferma su Telegram</div><p>{html.escape(motivo)}</p></section>'
    else:
        corpo = f"""
<form method="POST" action="{azione}" id="fine">
  <input type="hidden" name="azione" value="fine">{nascosti}
  <section>
    <div class="kicker">conferma su Telegram</div>
    <p>Il bot ti ha mandato un messaggio. Aprilo e tocca questo numero:</p>
    <p style="font-family:var(--mono);font-size:56px;text-align:center;margin:18px 0" id="numero">{r.numero}</p>
    <p class="hint" id="esito" role="status">In attesa della conferma.</p>
    <p class="hint">Se il messaggio non arriva, apri il «Pannello» dal bot: la richiesta è lì.</p>
    <div class="toolbar"><button type="submit" class="primary">Ho confermato</button>
      {ricomincia}</div>
  </section>
</form>{_JS}"""
    if tipo != ACCENDI:
        corpo += _CODICE.format(azione=azione, campi=nascosti)
    resp = admin._layout("conferma", "<header><h1>vps1777 <em>conferma</em></h1></header>" + corpo,
                         flash=flash, flash_kind="err", csrf=csrf)
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _campi_in_sospeso(tipo: str) -> str:
    """Accendere con un bot, un proprietario o un indirizzo che aspettano `deploy.sh --apply`
    vorrebbe dire fissare chi sta per cambiare: al prossimo apply nessuno potrebbe confermare."""
    from . import onboarding  # import qui: onboarding importa questo modulo
    campi = onboarding.in_sospeso_per_la_conferma() if tipo == ACCENDI else []
    return ("In Setup ci sono valori salvati e non ancora applicati da cui la conferma dipende: "
            + ", ".join(campi) + ". Applicali con ./deploy.sh --apply (o aspetta che scadano, un giorno), "
            "poi accendila." if campi else "")


def _apri(request: Request, tipo: str, *, dettagli: list[tuple[str, str]] | None = None,
          legame: str = "") -> tuple[conferma.Richiesta | None, str]:
    """La richiesta nuova, o il motivo per cui non si apre."""
    fermo = _campi_in_sospeso(tipo)
    if fermo:
        return None, fermo
    if not telegram_pronto():
        audit({"event": "conferma_senza_telegram", "ip": admin._client_ip(request), "reason": tipo})
        return None, ("Telegram non è configurato su questo server (bot, proprietario o HTTPS): "
                      "qui la conferma non può arrivare.")
    if tipo == ACCENDI and not _bot_id:
        return None, ("Il bot non si è ancora presentato a questo server: controlla che sia acceso e riprova "
                      "fra un minuto.")
    ip = admin._client_ip(request)
    if not _APERTURE.allow(ip, time.time()):
        audit({"event": "conferma_troppe", "ip": ip, "reason": tipo})
        return None, "Troppe richieste di conferma da qui: riprova fra un quarto d'ora."
    r = registro.apri(tipo, dettagli=dettagli, legame=legame, chi=ratelimit.chiave(ip), da=ip, impronta=admin._impronta_password(),
                      browser=conferma.browser_in_parole(request.headers.get("user-agent", "")))
    if r is None:
        audit({"event": "conferma_troppe", "ip": ip, "reason": tipo})
        return None, ("Due richieste di fila sono state rifiutate dal telefono: per un quarto d'ora non ne partono "
                      "altre." if registro.in_pausa() else
                      "Ci sono già troppe richieste in attesa: riprova fra tre minuti.")
    if tipo == INGRESSO and not _CHIESTE.allow("tutte", time.time()):
        audit({"event": "conferma_chiesta_oltre", "ip": ip, "reason": tipo})
    else:
        audit({"event": "conferma_chiesta", "ip": ip, "reason": tipo})
    return r, ""


def chiedi(request: Request, next_url: str) -> Response:
    """Dopo la password giusta, al posto della sessione. La chiama `admin.login`."""
    r, motivo = _apri(request, INGRESSO)
    resp = _pagina(r, INGRESSO, azione="/admin/login/entra", campi={"next": next_url}, motivo=motivo)
    _dai_biscotto(resp, r.id if r else "", INGRESSO)
    return resp


async def stato(request: Request) -> Response:
    """GET /admin/login/stato — com'è messa la richiesta di QUESTO browser."""
    c = _biscotto(request)
    rid = str(c.get("rid") or "") if c else ""
    r = registro._voci.get(rid)
    return JSONResponse({"stato": registro.stato(rid), "resta": registro.resta(r) if r else 0},
                        headers={"Cache-Control": "no-store"})


def _prova(request: Request, form: Any, tipo: str, legame: str = "") -> tuple[str, dict[str, str]]:
    """Come il proprietario ha confermato («telegram», «codice», o «» se non l'ha fatto) e, per
    Telegram, con quale bot e quale utente. Il biscotto (cioè la password) serve sempre, e porta
    il `legame`: così anche il codice vale solo per ciò che la pagina mostrava."""
    c = _biscotto(request)
    if c is None or c.get("per") != tipo or c.get("legame") != legame:
        return "", {}
    codice = str(form.get("codice", "")).strip()
    if codice:
        return _prova_codice(request, codice, tipo), {}
    r = registro.consuma(str(c.get("rid") or ""), tipo, admin._impronta_password(), legame)
    return ("telegram", r.firmatario) if r else ("", {})


def _prova_codice(request: Request, codice: str, tipo: str) -> str:
    ip = admin._client_ip(request)
    if tipo == ACCENDI or not _CODICI.allow(ip, time.time()):
        return ""
    esito = conferma.usa_codice(Path(get_settings().onboarding_dir) / conferma.CODICE_FILE,
                                _stato_file().with_name("login_codice_usato.json"), codice)
    if esito != "ok":
        audit({"event": "conferma_codice_no", "ip": ip, "reason": tipo, "status": esito})
        return ""
    notifiche.accoda("accesso", "🔑 Il codice d'emergenza del pannello è stato usato adesso. Se non sei "
                                "stato tu, qualcuno ha la password E l'accesso al server.")
    return "codice"


async def entra(request: Request) -> Response:
    """POST /admin/login/entra — la richiesta confermata diventa una sessione, una volta."""
    form = await request.form()
    next_url = safe_next_url(str(form.get("next", "")), get_settings().gateway_public_base)
    come, _ = _prova(request, form, INGRESSO)
    if not come:
        if _biscotto(request) is None:
            return RedirectResponse(f"/admin/login?next={admin.quote(next_url, safe='')}", status_code=303)
        return _pagina(None, INGRESSO, azione="/admin/login/entra", campi={"next": next_url},
                       motivo="La conferma non è arrivata, o è già stata usata. Torna al login e ricomincia.",
                       flash="Non confermato")
    resp = admin.apri_sessione(request, next_url, come)
    resp.delete_cookie(BISCOTTO, path="/")
    return resp


# ───── un connettore nuovo ─────

def connettore(request: Request, form: Any, email: str, *, campi: dict[str, str],
               dettagli: list[tuple[str, str]], legame: str) -> tuple[Response | None, str]:
    """Il sì per un connettore, dopo «Autorizza» sul consenso: (la pagina da mostrare, «»), oppure
    (None, come) quando si può emettere il codice. `come`: «sessione» se la conferma è spenta,
    «telegram» o «codice» se è appena arrivata.

    La chiama `oauth` DOPO i suoi controlli, e il modulo che torna li ripassa tutti. `legame` è
    l'impronta di chi riceve che cosa: un sì dato per leggere l'archivio non ne copre un altro."""
    if not accesa():
        return None, "sessione"
    csrf = admin._csrf_token(email)
    if form.get("azione") == "fine":
        come, _ = _prova(request, form, CONNETTORE, legame)
        if come:
            return None, come
        return _pagina(None, CONNETTORE, azione="/authorize", campi=campi, csrf=csrf, flash="Non confermato",
                       motivo="La conferma non è arrivata, o è già stata usata. Ricomincia il collegamento dall'applicazione."), ""
    r, motivo = _apri(request, CONNETTORE, dettagli=dettagli, legame=legame)
    resp = _pagina(r, CONNETTORE, azione="/authorize", campi=campi, motivo=motivo, csrf=csrf)
    _dai_biscotto(resp, r.id if r else "", CONNETTORE, legame)
    return resp, ""


# ───── /admin/accesso: accendere e spegnere ─────

async def view(request: Request) -> Response:
    email, redirect = await admin._require_admin(request)
    if redirect or not email:
        return redirect or RedirectResponse("/admin/login", status_code=302)
    if request.method == "POST":
        return await _cambia(request, email)
    su = accesa()
    if su:
        testo = ("A ogni ingresso, dopo la password, il pannello chiede di toccare un numero nella Mini App di "
                 "Telegram. Se il telefono o il bot non funzionano: <code>vps1777 login-codice</code> sul server.")
    else:
        testo = ("Oggi per entrare basta la password. Con la conferma accesa, chi la rubasse resterebbe fuori: serve "
                 "anche il tuo Telegram. Per accenderla la provi subito, così sai che funziona.")
    if su or telegram_pronto():
        gesto = (f'<form method="POST" action="/admin/accesso"><input type="hidden" name="azione" '
                 f'value="{SPEGNI if su else ACCENDI}"><div class="toolbar"><button type="submit" '
                 f'class="{"danger" if su else "primary"}">{"Spegni" if su else "Accendi"} la conferma'
                 '</button></div></form>')
    else:
        gesto = ('<p class="hint">Per accenderla servono il bot Telegram, il tuo id e un indirizzo HTTPS: '
                 'si impostano in <a href="/admin/setup">Setup</a>.</p>')
    corpo = (f'<header><h1>vps1777 <em>accesso</em></h1><div class="who">{html.escape(email)}</div></header>'
             f'<section><div class="kicker"><span class="dot {"ok" if su else "off"}"></span>conferma su '
             f'Telegram: {"accesa" if su else "spenta"}</div><p>{testo}</p>{gesto}</section>')
    msg = {"acceso": "Conferma accesa, e chiuse le altre sessioni del pannello. I connettori già autorizzati "
                     "restano: se non li riconosci tutti, revocali in Connettori.", "spento": "Conferma spenta.",
           "disco": "Non riesco a salvare: la conferma resta com'era."}.get(request.query_params.get("esito", ""), "")
    return admin._layout("accesso", corpo, current="accesso", csrf=admin._csrf_token(email), flash=msg,
                         flash_kind="err" if request.query_params.get("esito") == "disco" else "ok")


async def _cambia(request: Request, email: str) -> Response:
    form = await request.form()
    tipo = SPEGNI if accesa() else ACCENDI       # lo decide lo stato vero, non il modulo
    if form.get("azione") != "fine":
        r, motivo = _apri(request, tipo)
        resp = _pagina(r, tipo, azione="/admin/accesso", motivo=motivo, csrf=admin._csrf_token(email))
        _dai_biscotto(resp, r.id if r else "", tipo)
        return resp
    come, firmatario = _prova(request, form, tipo)
    fermo = _campi_in_sospeso(tipo)
    if not come or fermo:
        return _pagina(None, tipo, azione="/admin/accesso", csrf=admin._csrf_token(email), flash="Non confermato",
                       motivo=fermo or "La conferma non è arrivata, o è già stata usata. Torna ad Accesso e ricomincia.")
    adesso_su = tipo == ACCENDI
    # Accenderla chiude le sessioni nate con la sola password, prima di dichiararla accesa: chi fosse
    # già dentro con una password rubata resterebbe dentro. Questa prosegue con un biscotto nuovo.
    # La soglia è il secondo DOPO questo: `iat` è un intero, e una sessione nata in questo stesso
    # secondo resterebbe buona. Niente `await` fino allo stato scritto.
    soglia = int(time.time()) + 1
    salvato = not adesso_su or admin._revocations().chiudi_tutte(soglia)
    salvato = salvato and admin._scrivi_json(
        _stato_file(), {"accesa": adesso_su, "dal": int(time.time()), **firmatario}, modo=0o600)
    audit({"event": "conferma_cambiata", "sub": email, "come": come, "status": "accesa" if adesso_su else "spenta",
           "persisted": salvato})
    if salvato and not adesso_su:
        notifiche.accoda("accesso", "🔓 La conferma su Telegram per entrare nel pannello è stata spenta: "
                                    "da adesso basta la password.")
    esito = ("acceso" if adesso_su else "spento") if salvato else "disco"
    resp = RedirectResponse(f"/admin/accesso?esito={esito}", status_code=303)
    if adesso_su:
        await asyncio.sleep(max(0.0, soglia - time.time()))      # il biscotto nuovo nasce dopo la soglia
        admin._set_admin_cookie(resp, email)
    resp.delete_cookie(BISCOTTO, path="/")
    return resp


# ───── Mini App: vedere e rispondere ─────

_CHE_COSA = {INGRESSO: "Entrare nel pannello", ACCENDI: "Accendere la conferma su Telegram",
             SPEGNI: "Spegnere la conferma su Telegram", CONNETTORE: "Collegare un connettore"}


async def api_conferme(request: Request) -> Response:
    """GET /app/api/conferme — le richieste vive. Il numero giusto NON c'è: solo i tre fra cui scegliere."""
    if not miniapp._bearer_claims(request):
        return miniapp._unauthorized()
    return JSONResponse({"richieste": [
        {"id": r.id, "cosa": _CHE_COSA[r.tipo], "dettagli": r.dettagli, "scelte": r.scelte, "da": r.da, "browser": r.browser,
         "nata": int(r.nata) - conferma.OROLOGIO_S, "resta": registro.resta(r)} for r in registro.in_attesa()]}, headers={"Cache-Control": "no-store"})


def _firmata_il(init_data: str, eta_massima: int, firmatario: dict[str, str]) -> float | None:
    """Quando Telegram ha firmato questa initData del proprietario; None se non è sua, non è firmata
    da Telegram per il bot giusto, o è troppo vecchia. Il proprietario è quello del `.env` E quello
    con cui la conferma è stata accesa."""
    s = get_settings()
    dati = verify_init_data(init_data, s.effective_bot_token, webapp_secret_hex=s.effective_webapp_secret,
                            max_age_s=eta_massima)
    if not dati or not firmata_da_telegram(init_data, firmatario["bot"]):
        return None
    try:
        utente = json.loads(dati.get("user", "{}"))
    except ValueError:
        return None
    if not isinstance(utente, dict) or not is_owner(utente.get("id"), s.telegram_owner_id):
        return None
    if str(utente.get("id")) != firmatario["proprietario"]:
        return None
    return float(dati["auth_date"])


async def api_rispondi(request: Request) -> Response:
    """POST /app/api/conferme/rispondi {id, numero, init_data} — `numero` null è «non sono io»."""
    if not miniapp._bearer_claims(request):
        return miniapp._unauthorized()
    try:
        body = await request.json()
    except (ValueError, RecursionError):      # JSON non valido, non UTF-8, o annidato fino a cadere
        body = None
    if not isinstance(body, dict):
        return JSONResponse({"error": "invalid_request"}, status_code=400)
    ip, numero = admin._client_ip(request), body.get("numero")
    init_data = str(body.get("init_data", ""))
    firmatario = (conferma.firmatario_fissato(_stato_file()) if accesa()
                  else {"bot": _bot_id, "proprietario": str(get_settings().telegram_owner_id)})
    firmata = _firmata_il(init_data, INIT_DATA_MAX_AGE_S if numero is None else INIT_DATA_FRESCA_S, firmatario)
    esito = conferma.VECCHIA if firmata is None else registro.rispondi(
        str(body.get("id", "")), numero if type(numero) is int else None, firma=init_data, firmata=firmata,
        firmatario=firmatario)
    if esito == conferma.VECCHIA:
        audit({"event": "conferma_firma_no", "ip": ip})
        return JSONResponse({"error": "init_data_vecchia"}, status_code=403)
    if esito == conferma.NEGATA and registro.in_pausa():
        notifiche.accoda("accesso", "⛔ Due richieste di entrare nel pannello rifiutate di fila: per un quarto d'ora "
                                    "non ne partono altre. Se non eri tu, cambia la password sul server con "
                                    "tools/rotate-secret.sh admin_password. Per entrare adesso: vps1777 login-codice.")
    audit({"event": "conferma_risposta", "ip": ip, "status": esito,
           "reason": "non_sono_io" if numero is None else "numero"})
    return JSONResponse({"stato": esito})


# ───── per il bot ─────

async def internal_conferme(request: Request) -> Response:
    """GET /internal/conferme — le richieste da portare su Telegram. Aspetta fino a 8 s che ne
    arrivi una, così il messaggio parte subito senza che il bot chieda ogni secondo. Dice QUANTE,
    con quanto resta: non il numero, non da dove."""
    from .routes import _guardia_interna  # import qui: routes importa questo modulo
    negato = _guardia_interna(request, "conferme_denied", header="x-vps1777-internal",
                              atteso=get_settings().effective_gateway_secret)
    if negato is not None:
        return negato
    global _bot_id
    _bot_id = request.query_params.get("bot", "")[:20] or _bot_id
    fine = time.monotonic() + ATTESA_MASSIMA_S
    while True:
        nuove = registro.da_annunciare()
        if nuove or time.monotonic() >= fine or await request.is_disconnected():
            return JSONResponse({"items": [{"cosa": _CHE_COSA[r.tipo], "resta": registro.resta(r)} for r in nuove]})
        await asyncio.sleep(0.5)
