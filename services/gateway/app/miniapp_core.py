"""Validazione initData Telegram — pura stdlib, zero dipendenze di terze parti.

Isolata qui (fuori da miniapp.py, che importa starlette) così è importabile e
testabile stdlib-only, come archive_indexer / asgi_security: la CI gira i test
del gateway con `uvx pytest` senza installare le deps pesanti.

Spec: https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json as _json
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl

# Finestra di validità di `initData` (H27). Era 24h.
# Telegram NON revoca una initData: finché è dentro la finestra, chiunque la
# ottenga (screenshot, log del client, condivisione schermo, backup della
# webview) può scambiarla per un JWT typ=miniapp con una sola POST a /app/auth.
# La finestra è quindi la vita utile di un replay. 12h coprono una giornata di
# lavoro senza dover riaprire il pannello dal bot, e dimezzano quella vita.
# Scaduta la finestra, il frontend riceve 401 e chiede di riaprire dal bot.
INIT_DATA_MAX_AGE_S = 12 * 3600  # 12h


def webapp_secret_key(bot_token: str) -> bytes:
    """La chiave con cui Telegram firma `initData`: HMAC_SHA256("WebAppData", token).

    PERCHÉ ESISTE COME FUNZIONE A SÉ (H54, 27/07). Il gateway non ha mai chiamato
    l'API di Telegram — misurato: zero occorrenze di `api.telegram.org`,
    `sendMessage`, `getUpdates` in tutto `services/gateway/`. L'unico uso del token
    a runtime è calcolare QUESTA chiave e verificare una firma. Ma il token montato
    è quello INTERO, e col token intero si parla come il bot: si mandano messaggi,
    si leggono gli aggiornamenti, lo si impersona fuori dal perimetro del gateway.

    🔑 La derivazione è a senso unico. Chi ha questa chiave può verificare (e
    forgiare) una initData per QUESTA Mini App — cioè può fingersi l'owner davanti
    a un gateway che, in quello scenario, è già compromesso e già suo. Non può
    risalire al token, quindi non guadagna la voce del bot. È esattamente il
    surplus che H54 nomina, tolto senza aggiungere né un container né un canale.
    """
    return hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()


# Un initData vero ha una decina di campi e sta in pochi kB: oltre, non lo si analizza nemmeno.
INIT_DATA_MAX_BYTE = 16_384
INIT_DATA_MAX_CAMPI = 40


def _chiave_di_firma(bot_token: str, webapp_secret_hex: str) -> bytes | None:
    """La chiave con cui Telegram firma initData: quella già derivata se c'è (vince sul token),
    altrimenti derivata dal token. None se non ce n'è una valida."""
    if webapp_secret_hex:
        try:
            secret_key = bytes.fromhex(webapp_secret_hex.strip())
        except ValueError:
            return None
        # Una chiave della lunghezza sbagliata non è una chiave: rifiutare qui
        # evita che un segreto troncato in provisioning diventi un 401 di firma,
        # che si legge come «initData scaduta» e manda a cercare dalla parte
        # opposta. Un errore di configurazione deve somigliare a un errore di
        # configurazione.
        if len(secret_key) != hashlib.sha256().digest_size:
            return None
        return secret_key
    if bot_token:
        return webapp_secret_key(bot_token)
    return None


def verify_init_data(
    init_data: str,
    bot_token: str = "",
    *,
    webapp_secret_hex: str = "",
    max_age_s: int = INIT_DATA_MAX_AGE_S,
    now: float | None = None,
) -> dict | None:
    """Valida l'HMAC di `initData`. Ritorna il payload parsato (dict) se valido,
    None altrimenti.

    secret_key = HMAC_SHA256("WebAppData", bot_token); il campo `hash` è escluso
    dal data_check_string. Scarta se più vecchio di max_age_s (auth_date).

    `webapp_secret_hex` è la stessa chiave GIÀ DERIVATA (64 hex). Se c'è, VINCE sul
    token e il token non serve più: è la strada per non montare il token intero sul
    gateway. Se manca, si deriva dal token — quindi le installazioni esistenti si
    comportano esattamente come prima, senza toccare niente.
    """
    # un numero o una lista non è una firma: come il testo vuoto
    if not isinstance(init_data, str) or not init_data or len(init_data) > INIT_DATA_MAX_BYTE:
        return None
    secret_key = _chiave_di_firma(bot_token, webapp_secret_hex)
    if secret_key is None:
        return None
    try:
        pairs = list(parse_qsl(init_data, strict_parsing=False, keep_blank_values=True,
                               max_num_fields=INIT_DATA_MAX_CAMPI))
    except ValueError:      # più campi del tetto: non è un initData di Telegram
        return None
    received_hash = None
    data_pairs: list[tuple[str, str]] = []
    for k, v in pairs:
        if k == "hash":
            received_hash = v
        else:
            data_pairs.append((k, v))
    if not received_hash:
        return None

    data_pairs.sort(key=lambda kv: kv[0])
    data_check = "\n".join(f"{k}={v}" for k, v in data_pairs)

    # ⚠️ QUI c'era di nuovo `secret_key = hmac.new(b"WebAppData", bot_token…)`, e per
    # una manciata di minuti il 27/07 ha SOVRASCRITTO la chiave scelta più in alto:
    # con `bot_token=""` derivava dalla stringa vuota e la strada nuova rifiutava
    # tutto. La chiave si sceglie una volta sola, in cima, e qui si usa e basta.
    # 🔑 Preso dai test e non dalla rilettura: avevo aggiunto un ramo e lasciato in
    # piedi il calcolo che quel ramo doveva sostituire — il difetto più banale che
    # esista, invisibile a chi guarda solo il pezzo che ha appena scritto.
    expected = hmac.new(secret_key, data_check.encode("utf-8"), hashlib.sha256).hexdigest()
    # Sui byte (H116, 20/12/2026): su due `str` `compare_digest` solleva TypeError se una ha un
    # carattere non ASCII, e `hash` arriva da chiunque, prima di ogni credenziale. Era un 500 a
    # richiesta invece del rifiuto. `surrogatepass`: anche un surrogato solitario si codifica.
    if not hmac.compare_digest(expected.encode("utf-8", "surrogatepass"),
                               received_hash.encode("utf-8", "surrogatepass")):
        return None

    # Freshness: auth_date è secondi epoch. 0/mancante o troppo vecchio → scarta.
    auth_date = int(dict(data_pairs).get("auth_date", "0") or "0")
    _now = time.time() if now is None else now
    if auth_date == 0 or (_now - auth_date) > max_age_s:
        return None

    return dict(data_pairs)


# La chiave pubblica con cui Telegram firma initData (core.telegram.org/bots/webapps, «Validating
# data for Third-Party Use», letta il 23/12/2026). È pubblica: sta qui, non fra i segreti.
CHIAVE_TELEGRAM = "e7bf03a2fa4602af4580703d88dda5bb59f32ed8b02a56c187fe7d34caed242d"


def firmata_da_telegram(init_data: str, bot_id: str, chiave_hex: str = CHIAVE_TELEGRAM) -> bool:
    """Il campo `signature`: una firma Ed25519 che può fare SOLO Telegram.

    `hash`, che controlla `verify_init_data`, si calcola dal token del bot: chi avesse il token
    potrebbe farsi un initData del proprietario. Per la Mini App il token è già di fascia massima
    (H29); per un secondo fattore no, deve reggere anche a quello. `bot_id` è la parte del token
    prima dei due punti, e non è un segreto."""
    from cryptography.exceptions import InvalidSignature  # qui: il resto del modulo è solo stdlib
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    if not re.fullmatch(r"[0-9]{5,20}", bot_id) or len(init_data) > INIT_DATA_MAX_BYTE:
        return False
    try:
        campi = parse_qsl(init_data, keep_blank_values=True, max_num_fields=INIT_DATA_MAX_CAMPI)
        firme = [v for k, v in campi if k == "signature"]
        if len(firme) != 1:
            return False
        firma = base64.b64decode(firme[0].rstrip("=") + "=" * (-len(firme[0].rstrip("=")) % 4),
                                 altchars=b"-_", validate=True)
        coppie = sorted((kv for kv in campi if kv[0] not in ("hash", "signature")), key=lambda kv: kv[0])
        testo = f"{bot_id}:WebAppData\n" + "\n".join(f"{k}={v}" for k, v in coppie)
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(chiave_hex)).verify(firma, testo.encode())
    except (ValueError, InvalidSignature):      # binascii.Error e UnicodeEncodeError sono ValueError
        return False
    return True


def is_owner(user_id: object, owner_id: int) -> bool:
    """True SOLO se l'utente è l'owner configurato.

    FAIL-CLOSED: owner_id==0 (non configurato, o coerzione silenziosa di un
    valore malformato nel .env) → False. Se non sappiamo chi è l'owner, nessuno
    lo è. Prima ritornava True ("nessun filtro"): un OWNER_ID vuoto o storto in
    produzione apriva bot e Mini App a QUALUNQUE utente Telegram con initData
    valida. Il gate chiamante deve distinguere il caso "non configurato" per dare
    un errore chiaro (503) invece di un generico 403."""
    if not owner_id:
        return False
    try:
        # `object` in ingresso: ciò che int() non regge cade nell'except qui sotto
        return int(user_id) == int(owner_id)  # type: ignore[arg-type]
    except (ValueError, TypeError):
        return False


# ───── URL dei connettori MCP (contengono il gateway_secret) ─────
# H26: il gateway_secret vive nel PATH dell'URL del connettore
# (`/<SECRET>/<service>/mcp`). Stamparlo nel DOM della Mini App lo espone a
# tutto ciò che vede lo schermo di un telefono — screenshot, condivisione
# schermo, cronologia della webview — e copiarlo in clipboard lo consegna alla
# sincronizzazione cloud della tastiera/OS. Default = MASCHERATO; l'URL completo
# è un'azione esplicita e audita, non il contenuto di default della pagina.

SECRET_MASK = "•" * 8      # bullet a lunghezza FISSA: non rivela la lunghezza del segreto
SECRET_PLACEHOLDER = "<SECRET>"  # segreto non configurato: non c'è niente da mascherare


def connector_url(base: str, secret: str, name: str) -> str:
    """URL completo del connettore MCP — CONTIENE IL SEGRETO.
    Va servito solo su richiesta esplicita dell'owner (reveal), mai di default."""
    b = (base or "").rstrip("/")
    return f"{b}/{secret or SECRET_PLACEHOLDER}/{name}/mcp"


def masked_connector_url(base: str, name: str, *, has_secret: bool = True) -> str:
    """Come `connector_url`, col segreto sostituito da un mask a lunghezza fissa.
    È questa la forma che può stare nel DOM."""
    b = (base or "").rstrip("/")
    return f"{b}/{SECRET_MASK if has_secret else SECRET_PLACEHOLDER}/{name}/mcp"


# ───── parsing risposte MCP (streamable-http) ─────
# Il gateway chiama gli upstream MCP direttamente (rete backend) per gli
# endpoint della Mini App. La risposta può arrivare come JSON puro o come SSE
# (text/event-stream, payload nella riga `data:`) — stessa gestione del bot.

def parse_mcp_payload(content_type: str, text: str) -> dict:
    """Estrae il payload JSON-RPC da una risposta MCP streamable-http.
    Solleva ValueError se non c'è payload riconoscibile."""
    if "text/event-stream" in (content_type or ""):
        for line in text.splitlines():
            if line.startswith("data:"):
                data = line[5:].strip()
                if data:
                    return _json.loads(data)
        raise ValueError("risposta SSE MCP senza payload 'data:'")
    return _json.loads(text)


def extract_tool_texts(rpc: dict) -> list[str]:
    """Dai content block del risultato tools/call ritorna i testi.
    Solleva ValueError con messaggio leggibile se il tool ha fallito."""
    # Un JSON valido non è per forza una risposta JSON-RPC: un upstream guasto (o un proxy in mezzo) può
    # rispondere una lista, una stringa, un `result` che non è un oggetto. Senza questi controlli usciva
    # AttributeError, che il chiamante non aspetta (aspetta ValueError) e diventava un 500 nudo.
    if not isinstance(rpc, dict):
        raise ValueError("risposta MCP che non è un oggetto JSON-RPC")
    if "error" in rpc:
        err = rpc["error"]
        raise ValueError(str(err.get("message", err) if isinstance(err, dict) else err)[:500])
    result = rpc.get("result") or {}
    if not isinstance(result, dict):
        raise ValueError("risposta MCP con un risultato che non è un oggetto")
    content = result.get("content") or []
    if not isinstance(content, list):
        raise ValueError("risposta MCP con un contenuto che non è una lista")
    texts = [
        b.get("text", "") for b in content
        if isinstance(b, dict) and b.get("type", "text") == "text"
    ]
    if result.get("isError"):
        raise ValueError((texts[0] if texts else "tool error")[:500])
    return texts


def parse_json_blocks(texts: list[str]) -> list[dict]:
    """Interpreta i content block come oggetti JSON (un dict per block, o un
    block con un array). Blocchi non-JSON vengono ignorati — stessa tolleranza
    del bot: le versioni di FastMCP serializzano in modi diversi."""
    out: list[dict] = []
    for txt in texts:
        try:
            obj = _json.loads(txt)
        except (ValueError, TypeError):
            continue
        if isinstance(obj, list):
            out.extend(x for x in obj if isinstance(x, dict))
        elif isinstance(obj, dict):
            out.append(obj)
    return out


def parse_string_blocks(texts: list[str]) -> list[str]:
    """Interpreta i content block come stringhe (es. list_databases → list[str]).
    Tollera le varie serializzazioni FastMCP: un block con un array JSON, un
    block per stringa (JSON-quoted o plain)."""
    out: list[str] = []
    for txt in texts:
        try:
            obj = _json.loads(txt)
        except (ValueError, TypeError):
            if txt:
                out.append(txt)
            continue
        if isinstance(obj, list):
            out.extend(str(x) for x in obj)
        elif isinstance(obj, (str, int, float)):
            out.append(str(obj))
    return out


def extract_answer(text: str) -> str:
    """notebook_query può ritornare il testo incapsulato in JSON
    ({"answer": "..."}): all'utente va mostrato il testo, non l'involucro.
    Se non è quel formato, il testo passa invariato."""
    try:
        obj = _json.loads(text)
    except (ValueError, TypeError):
        return text
    if isinstance(obj, dict) and isinstance(obj.get("answer"), str):
        return obj["answer"]
    return text


def version_gt(a: str, b: str) -> bool:
    """True se la versione `a` è maggiore di `b` (semver semplice X.Y.Z).
    Un update è "disponibile" solo se latest > running — `latest != running`
    proporrebbe un downgrade quando il check giornaliero è stantio (es. latest
    0.15.0 letto prima di una release, running 0.15.2). Componenti non numerici
    → confronto stringa, meglio di un crash."""
    if not a or not b:
        return False
    try:
        ta = tuple(int(x) for x in a.strip().lstrip("v").split("."))
        tb = tuple(int(x) for x in b.strip().lstrip("v").split("."))
        return ta > tb
    except ValueError:
        # Una versione che non si interpreta NON è «più nuova» (fail-closed). Prima si ricadeva
        # sul confronto fra stringhe, e «0.9.0-rc» risultava più nuova di «0.10.0».
        return False


def summarize_secrets(status: dict) -> dict:
    """Riassunto compatto di secrets_status.json per la card overview."""
    secrets = status.get("secrets", []) or []
    overdue = [s.get("name", "?") for s in secrets if s.get("overdue")]
    return {
        "total": len(secrets),
        "overdue": len(overdue),
        "overdue_names": overdue,
        "checked_at": status.get("checked_at", ""),
    }


# ───── P10 (10/10/2026): la domanda che si ritrova, l'archivio dal telefono ─────
# Una domanda a NotebookLM dura da 20 s a qualche minuto, e la Mini App la teneva in una
# sola richiesta da 290 s: col telefono in tasca la webview si sospende, la risposta
# arriva al gateway e si perde. Ora la Mini App rilancia la stessa domanda finché non è
# pronta (nb1777 si aggancia alla query in corso) e il gateway tiene le risposte già
# arrivate per mezz'ora. Le fonti, che `extract_answer` buttava via, si vedono.

RISPOSTA_TTL_S = 30 * 60   # come il query_id di nb1777: oltre, si rifà la domanda
RISPOSTE_MAX = 20


class RisposteRecenti:
    """Le risposte già arrivate, per (utente, notebook, domanda), per `ttl_s` secondi.

    In memoria e per processo: un riavvio del gateway le perde, e la Mini App rifà la
    domanda. Il tetto `massimo` toglie la più vecchia."""

    def __init__(self, ttl_s: float = RISPOSTA_TTL_S, massimo: int = RISPOSTE_MAX,
                 ora=time.monotonic):
        self._ttl, self._massimo, self._ora = ttl_s, massimo, ora
        self._voci: dict[tuple, tuple[float, dict]] = {}

    def _pota(self) -> None:
        adesso = self._ora()
        for k in [k for k, (t, _) in self._voci.items() if adesso - t > self._ttl]:
            del self._voci[k]
        while len(self._voci) > self._massimo:
            del self._voci[min(self._voci, key=lambda k: self._voci[k][0])]

    def prendi(self, chiave: tuple) -> dict | None:
        self._pota()
        voce = self._voci.get(chiave)
        return voce[1] if voce else None

    def metti(self, chiave: tuple, risposta: dict) -> None:
        self._voci[chiave] = (self._ora(), risposta)
        self._pota()


def risposta_mini_app(payload: dict, titoli: dict[str, str]) -> dict:
    """La risposta di notebook_query nella forma della Mini App.

    {stato: "in_corso"} se NotebookLM non ha finito (il query_id resta sul server: la
    Mini App rilancia la stessa domanda). Altrimenti {stato: "pronta", answer, fonti:
    [{n, titolo, anteprima}], senza_citazioni?, nota?}: `titoli` = source_id → titolo,
    vuoto se la lista delle fonti non si è letta."""
    if payload.get("stato") == "in_corso":
        return {"stato": "in_corso"}
    answer = payload.get("answer")
    out: dict = {"stato": "pronta",
                 "answer": extract_answer(answer) if isinstance(answer, str) else "",
                 "fonti": []}
    for r in payload.get("references") or []:
        if isinstance(r, dict):
            out["fonti"].append({"n": r.get("citation_number"),
                                 "titolo": titoli.get(str(r.get("source_id") or ""), ""),
                                 "anteprima": str(r.get("anteprima") or "")})
    sc = payload.get("senza_citazioni")
    if isinstance(sc, dict):
        out["senza_citazioni"] = {"paragrafi": sc.get("paragrafi"),
                                  "su_totale": sc.get("su_totale")}
        out["nota"] = str(payload.get("nota") or "")
    return out


def righe_ricerca(blocchi: list[dict], modo: str) -> tuple[list[dict], list[dict]]:
    """(righe, saltati) dai blocchi di `search` (modo 'parole': ogni blocco è una riga) o
    di `search_ibrida` (modo 'senso': un oggetto {righe, indici, parametri, saltati?})."""
    if modo != "senso":
        return blocchi, []
    for b in blocchi:
        if isinstance(b.get("righe"), list):
            return ([r for r in b["righe"] if isinstance(r, dict)],
                    [s for s in b.get("saltati") or [] if isinstance(s, dict)])
    return [], []


def esito_ricerca(blocchi: list[dict], modo: str) -> dict:
    """La risposta di /app/api/archive/search: {results, modo, saltati?, solo_parole?}.

    `solo_parole` sono i DB in cui `search_ibrida` ha cercato solo per parole (non hanno un indice
    per senso, o non si è potuto usare): chi ha chiesto «per senso» deve saperlo, o uno zero
    sembra un'assenza."""
    righe, saltati = righe_ricerca(blocchi, modo)
    out: dict = {"results": righe, "modo": modo}
    if saltati:
        out["saltati"] = saltati
    parole = [str(n) for b in blocchi if modo == "senso" for m in b.get("modi") or []
              if isinstance(m, dict) and m.get("modo") == "parole" for n in m.get("db") or []]
    if parole:
        out["solo_parole"] = parole
    return out


# ───── P18 (11/10/2026): il posticipo del promemoria dei secret ─────
# `vps1777 secrets-status --notify` ripete ogni giorno lo stesso messaggio finché un secret
# resta da ruotare. Dalla Mini App si posticipa: il gateway scrive
# onboarding/secrets_posticipa.json (montato in scrittura), il CLI sull'host lo legge e tace
# fino a `fino_a`. Il bot non ha un canale di scrittura verso l'host, per questo passa di qui.
POSTICIPO_FILE = "secrets_posticipa.json"
POSTICIPO_MAX_GIORNI = 30


def nuovo_posticipo(giorni: object, ora: datetime, chi: object) -> dict:
    """Il contenuto del file per un posticipo di `giorni` (intero da 1 a 30)."""
    if not isinstance(giorni, int) or isinstance(giorni, bool) \
            or not 1 <= giorni <= POSTICIPO_MAX_GIORNI:
        raise ValueError(f"giorni: un intero da 1 a {POSTICIPO_MAX_GIORNI} (0 annulla)")
    return {"fino_a": (ora + timedelta(days=giorni)).isoformat(), "giorni": giorni,
            "da": str(chi), "scritto_il": ora.isoformat()}


def posticipo_attivo(dati: dict, ora: datetime) -> str | None:
    """`fino_a` se il posticipo vale ancora, altrimenti None."""
    try:
        fino = datetime.fromisoformat(str(dati["fino_a"]))
    except (KeyError, ValueError, TypeError):
        return None
    if fino.tzinfo is None:             # scritta a mano senza fuso: vale UTC, non un errore
        fino = fino.replace(tzinfo=timezone.utc)
    return dati["fino_a"] if fino > ora else None
