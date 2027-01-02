"""La conferma su Telegram dall'inizio alla fine (H28), col gateway vero: rotte, biscotti, pagine,
JWT, bcrypt e le due firme di Telegram. Finta è solo la chiave Ed25519, perché quella vera ce l'ha
Telegram: qui se ne fa una e si dice al gateway di fidarsi di quella."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
import time
from types import SimpleNamespace
from urllib.parse import urlencode

import bcrypt
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from starlette.testclient import TestClient

from app import accesso, admin, conferma, jwt_helpers, miniapp, miniapp_core, ratelimit, settings
from app import __main__ as gateway_main
from app.__main__ import build_app

BASE = "https://gw.example.invalid"
PASSWORD, EMAIL, SEGRETO = "una-password-di-prova", "a@example.invalid", "g" * 40
BOT, TOKEN, PADRONE = "123456789", "123456789:" + "AA" + "b" * 33, 4242
CHIAVE = Ed25519PrivateKey.generate()
CODICE = "ABCD-EFGH-JKMN-PQRS-TVWX"


def _init_data(*, quando=None, utente=PADRONE, bot=BOT, chiave=CHIAVE, firma=True, nonce="q"):
    campi = {"auth_date": str(int(quando if quando is not None else time.time())), "query_id": nonce,
             "user": json.dumps({"id": utente, "first_name": "Prova è"}, ensure_ascii=False)}
    if firma:
        testo = f"{bot}:WebAppData\n" + "\n".join(f"{k}={campi[k]}" for k in sorted(campi))
        campi["signature"] = base64.urlsafe_b64encode(chiave.sign(testo.encode())).decode().rstrip("=")
    testo = "\n".join(f"{k}={campi[k]}" for k in sorted(campi))
    campi["hash"] = hmac.new(miniapp_core.webapp_secret_key(TOKEN), testo.encode(), hashlib.sha256).hexdigest()
    return urlencode(campi)


@pytest.fixture
def banco(tmp_path, monkeypatch):
    (tmp_path / "dati").mkdir()
    (tmp_path / "onb").mkdir()
    for k, v in {"GATEWAY_PUBLIC_BASE": BASE, "OAUTH_ALLOWED_EMAILS": EMAIL, "TELEGRAM_OWNER_ID": str(PADRONE),
                 "AUDIT_LOG_PATH": str(tmp_path / "dati/audit.jsonl"), "ONBOARDING_DIR": str(tmp_path / "onb"),
                 "OAUTH_SIGNING_SECRET": "s" * 48, "GATEWAY_SECRET": SEGRETO,
                 "TELEGRAM_WEBAPP_SECRET": miniapp_core.webapp_secret_key(TOKEN).hex(),
                 "OAUTH_PWD_HASH": bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(4)).decode()}.items():
        monkeypatch.setenv(k, v)
    settings.get_settings.cache_clear()
    monkeypatch.setattr(admin, "_admin_revoked", None)
    monkeypatch.setattr(accesso, "registro", conferma.Registro())
    monkeypatch.setattr(accesso, "_bot_id", "")
    monkeypatch.setattr(accesso, "ATTESA_MASSIMA_S", 0.0)
    for nome in ("_APERTURE", "_CODICI"):
        monkeypatch.setattr(accesso, nome, ratelimit.RateLimiter(20, 900))
    monkeypatch.setattr(accesso, "_CHIESTE", ratelimit.RateLimiter(accesso.CHIESTE_IN_STORIA, 3600))
    monkeypatch.setattr(miniapp, "_AUTH_LIMIT", ratelimit.RateLimiter(50, 300))
    pubblica = CHIAVE.public_key().public_bytes_raw().hex()
    vera = miniapp_core.firmata_da_telegram
    monkeypatch.setattr(accesso, "firmata_da_telegram", lambda d, b: vera(d, b, pubblica))
    app = build_app()

    def browser(ip="203.0.113.7"):
        return TestClient(app, base_url=BASE, client=(ip, 1), follow_redirects=False)
    s = settings.get_settings()
    assert s.effective_pwd_hash and s.effective_webapp_secret and s.telegram_owner_id == PADRONE
    yield SimpleNamespace(browser=browser, onb=tmp_path / "onb", dati=tmp_path / "dati", stato=tmp_path / "dati/conferma_telegram.json")
    settings.get_settings.cache_clear()


def _password(b, pw=PASSWORD, dopo="/admin/salute"):
    return b.post("/admin/login", data={"email": EMAIL, "password": pw, "next": dopo})


def _numero(r):
    return int(re.search(r'id="numero">(\d\d)<', r.text).group(1))


def _dentro(b):
    return b.get("/admin/accesso").status_code == 200


def _bot(banco, bot=BOT, segreto=SEGRETO, ip="10.0.0.9"):
    return banco.browser(ip).get("/internal/conferme", params={"bot": bot}, headers={"x-vps1777-internal": segreto})


def _telefono(banco, numero, *, init=None, rid=None):
    t = banco.browser("198.51.100.5")
    tok = t.post("/app/auth", json={"init_data": _init_data(nonce="auth")}).json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    rs = t.get("/app/api/conferme", headers=h).json()["richieste"]
    rid = rid or (rs[0]["id"] if rs else "")
    r = t.post("/app/api/conferme/rispondi", headers=h,
               json={"id": rid, "numero": numero, "init_data": init if init is not None else _init_data(nonce=str(time.time_ns()))})
    return r, rs


def _csrf(r):
    return re.search(r'name="csrf" value="([^"]+)"', r.text).group(1)


def _accendi(banco):
    b = banco.browser()
    assert _password(b).status_code == 302
    _bot(banco)
    r = b.post("/admin/accesso", data={"azione": "accendi", "csrf": _csrf(b.get("/admin/accesso"))})
    assert _telefono(banco, _numero(r))[0].json() == {"stato": "approvata"}
    r = b.post("/admin/accesso", data={"azione": "fine", "csrf": _csrf(r)})
    assert r.headers["location"].endswith("esito=acceso") and accesso.accesa()
    return b


def test_spenta_si_entra_con_la_password_come_prima(banco):
    b = banco.browser()
    r = _password(b)
    assert (r.status_code, r.headers["location"]) == (302, "/admin/salute") and _dentro(b)


def test_accesa_la_password_da_sola_non_da_una_sessione_e_il_numero_si(banco):
    _accendi(banco)
    b = banco.browser()
    r = _password(b, dopo="/authorize?client_id=x&state=y")
    assert r.status_code == 200 and admin.ADMIN_COOKIE not in b.cookies and not _dentro(b)
    # il biscotto d'attesa non è una sessione, nemmeno messo al suo posto
    ladro = banco.browser()
    ladro.cookies.set(admin.ADMIN_COOKIE, b.cookies[accesso.BISCOTTO])
    assert not _dentro(ladro)
    assert b.get("/admin/login/stato").json()["stato"] == "attesa"
    assert b.post("/admin/login/entra", data={"next": "/"}).status_code == 200 and not _dentro(b)
    assert _telefono(banco, _numero(r))[0].json() == {"stato": "approvata"}
    assert b.get("/admin/login/stato").json()["stato"] == "approvata"
    copia = banco.browser()
    copia.cookies.set(accesso.BISCOTTO, b.cookies[accesso.BISCOTTO])
    r = b.post("/admin/login/entra", data={"next": "/authorize?client_id=x&state=y"})
    assert (r.status_code, r.headers["location"]) == (302, "/authorize?client_id=x&state=y") and _dentro(b)
    copia.post("/admin/login/entra", data={"next": "/"})
    assert not _dentro(copia)                       # una volta sola


def test_un_altro_browser_non_usa_la_conferma_data_a_questo(banco):
    _accendi(banco)
    mio, suo = banco.browser(), banco.browser("203.0.113.99")
    r = _password(mio)
    _password(suo)
    rid = next(x.id for x in accesso.registro.in_attesa() if x.numero == _numero(r))
    assert _telefono(banco, _numero(r), rid=rid)[0].json() == {"stato": "approvata"}
    suo.post("/admin/login/entra", data={"next": "/"})
    assert not _dentro(suo)
    mio.post("/admin/login/entra", data={"next": "/"})
    assert _dentro(mio)


def _firme_storte():
    altra, ora = Ed25519PrivateKey.generate(), time.time()
    return {"col-solo-token": dict(firma=False), "firmata-da-un-altro": dict(chiave=altra),
            "per-un-altro-bot": dict(bot="999999999"), "di-un-altro-utente": dict(utente=7),
            "di-prima": dict(quando=ora - 300), "del-futuro": dict(quando=ora + 300)}


@pytest.mark.parametrize("caso", list(_firme_storte()))
def test_senza_la_firma_giusta_di_telegram_non_si_conferma(banco, caso):
    _accendi(banco)
    b = banco.browser()
    n = _numero(_password(b))
    r, _ = _telefono(banco, n, init=_init_data(**_firme_storte()[caso]))
    assert r.status_code == 403
    b.post("/admin/login/entra", data={"next": "/"})
    assert not _dentro(b)


def test_un_bot_diverso_dopo_l_accensione_non_conta(banco):
    _accendi(banco)
    _bot(banco, bot="999999999")
    b = banco.browser()
    n = _numero(_password(b))
    assert _telefono(banco, n, init=_init_data(bot="999999999"))[0].status_code == 403
    assert _telefono(banco, n)[0].json() == {"stato": "approvata"}


def test_la_mini_app_e_il_bot_non_sanno_il_numero(banco):
    _accendi(banco)
    n = _numero(_password(banco.browser()))
    corpo = _bot(banco).json()
    assert list(corpo["items"][0]) == ["cosa", "resta"] and _bot(banco).json() == {"items": []}
    _, rs = _telefono(banco, None)
    assert n in rs[0]["scelte"] and len(rs[0]["scelte"]) == 3 and "numero" not in rs[0]


@pytest.mark.parametrize("ip,segreto", [("8.8.8.8", SEGRETO), ("10.0.0.9", "sbagliato")])
def test_la_rotta_del_bot_non_risponde_agli_altri(banco, ip, segreto):
    assert _bot(banco, ip=ip, segreto=segreto).status_code == 404
    assert accesso._bot_id == ""


def test_la_mini_app_vuole_il_suo_gettone(banco):
    t = banco.browser()
    assert t.get("/app/api/conferme").status_code == 401
    assert t.post("/app/api/conferme/rispondi", json={}).status_code == 401


def test_accenderla_chiude_le_altre_sessioni_anche_nate_in_questo_secondo(banco):
    b, altro = banco.browser(), banco.browser()
    _password(b)
    _bot(banco)
    r = b.post("/admin/accesso", data={"azione": "accendi", "csrf": _csrf(b.get("/admin/accesso"))})
    _telefono(banco, _numero(r))
    b.post("/admin/accesso", data={"azione": "fine", "csrf": _csrf(r)})
    assert accesso.accesa() and _dentro(b)
    # una sessione buona in tutto, nata nel secondo esatto dell'accensione
    dal = json.loads(banco.stato.read_text())["dal"]
    altro.cookies.set(admin.ADMIN_COOKIE, jwt_helpers.issue(typ="admin", sub=EMAIL, aud="admin", ttl=600, extra={
        "iat": dal, "pw": admin._impronta_password()}))
    assert not _dentro(altro)
    altro.cookies.set(admin.ADMIN_COOKIE, jwt_helpers.issue(typ="admin", sub=EMAIL, aud="admin", ttl=600, extra={
        "iat": dal + 1, "pw": admin._impronta_password()}))
    assert _dentro(altro), "la prova non prova niente: la sessione di confronto non è buona"


def test_il_proprietario_e_fissato_all_accensione(banco, monkeypatch):
    """Cambiare il proprietario nelle impostazioni non sposta la conferma sul nuovo, e nemmeno la
    lascia al vecchio: resta il codice."""
    _accendi(banco)
    assert json.loads(banco.stato.read_text())["proprietario"] == str(PADRONE)
    b = banco.browser()
    n = _numero(_password(b))
    rid = accesso.registro.in_attesa()[0].id
    monkeypatch.setattr(settings.get_settings(), "telegram_owner_id", 777)
    t = banco.browser("198.51.100.5")
    tok = t.post("/app/auth", json={"init_data": _init_data(utente=777)}).json()["access_token"]
    for utente in (777, PADRONE):
        r = t.post("/app/api/conferme/rispondi", headers={"Authorization": f"Bearer {tok}"},
                   json={"id": rid, "numero": n, "init_data": _init_data(utente=utente)})
        assert r.status_code == 403, utente
    b.post("/admin/login/entra", data={"next": "/"})
    assert not _dentro(b)


@pytest.mark.parametrize("quando", ["prima", "durante"])
def test_non_si_accende_con_valori_della_conferma_in_sospeso(banco, quando):
    b = banco.browser()
    _password(b)
    _bot(banco)
    salva = {"telegram_owner_id": "777"}
    if quando == "prima":
        b.post("/admin/setup", data={**salva, "csrf": _csrf(b.get("/admin/setup"))})
    r = b.post("/admin/accesso", data={"azione": "accendi", "csrf": _csrf(b.get("/admin/accesso"))})
    if quando == "durante":
        _telefono(banco, _numero(r))
        b.post("/admin/setup", data={**salva, "csrf": _csrf(b.get("/admin/setup"))})
        r = b.post("/admin/accesso", data={"azione": "fine", "csrf": _csrf(r)})
    assert "TELEGRAM_OWNER_ID" in r.text and 'id="numero"' not in r.text and not accesso.accesa()


def test_si_fissa_il_bot_che_ha_confermato_non_quello_di_un_momento_dopo(banco):
    b = banco.browser()
    _password(b)
    _bot(banco)
    r = b.post("/admin/accesso", data={"azione": "accendi", "csrf": _csrf(b.get("/admin/accesso"))})
    _telefono(banco, _numero(r))
    _bot(banco, bot="999999999")
    b.post("/admin/accesso", data={"azione": "fine", "csrf": _csrf(r)})
    assert json.loads(banco.stato.read_text())["bot"] == BOT


def test_non_sono_io_vale_da_una_finestra_aperta_prima_ma_non_senza_firma(banco):
    _accendi(banco)
    b = banco.browser()
    _password(b)
    assert _telefono(banco, None, init=_init_data(quando=time.time() - 3600, firma=False))[0].status_code == 403
    assert _telefono(banco, None, init=_init_data(quando=time.time() - 3600))[0].json() == {"stato": "negata"}
    assert b.get("/admin/login/stato").json()["stato"] == "negata"


def test_il_registro_degli_accessi_tace_solo_quella_rotta():
    def riga(percorso, stato=200):
        return logging.LogRecord("uvicorn.access", 20, "", 0, "", ("1.2.3.4:5", "GET", percorso, "1.1", stato), None)
    assert not gateway_main._da_registrare(riga("/internal/conferme?bot=1"))
    for percorso, stato in (("/admin/login?x=/internal/conferme", 200), ("/app/api/audit?/internal/conferme", 200),
                            ("/internal/conferme/altro", 200), ("/internal/conferme", 404)):
        assert gateway_main._da_registrare(riga(percorso, stato)), percorso


def _scrivi_codice(banco, scade=300):
    (banco.onb / conferma.CODICE_FILE).write_text(json.dumps(
        {"sha256": conferma.impronta_codice(CODICE), "scade": time.time() + scade}))


def test_il_codice_fa_entrare_dopo_la_password_una_volta_e_avvisa(banco):
    _accendi(banco)
    _scrivi_codice(banco)
    b = banco.browser()
    b.post("/admin/login/entra", data={"codice": CODICE})
    assert not _dentro(b) and (banco.onb / conferma.CODICE_FILE).exists()      # senza password non si guarda
    _password(b)
    b.post("/admin/login/entra", data={"codice": "SBAGLIATO"})
    assert not _dentro(b)
    b.post("/admin/login/entra", data={"codice": CODICE.lower(), "next": "/admin/"})
    assert _dentro(b)
    assert "codice d'emergenza" in (banco.dati / "notifiche.json").read_text()
    _scrivi_codice(banco)
    c = banco.browser()
    _password(c)
    c.post("/admin/login/entra", data={"codice": CODICE})
    assert not _dentro(c)


@pytest.mark.parametrize("guasto", ["pieno", "pausa", "senza-telegram", "troppe-aperture"])
def test_il_campo_del_codice_c_e_anche_quando_la_richiesta_non_nasce(banco, monkeypatch, guasto):
    _accendi(banco)
    if guasto == "pieno":
        for i in range(conferma.MASSIMO):
            accesso.registro.apri(conferma.INGRESSO, chi=str(i))
    elif guasto == "pausa":
        monkeypatch.setattr(accesso.registro, "in_pausa", lambda: True)
    elif guasto == "senza-telegram":
        monkeypatch.setattr(accesso, "telegram_pronto", lambda: False)
    else:
        monkeypatch.setattr(accesso, "_APERTURE", ratelimit.RateLimiter(0, 900))
    _scrivi_codice(banco)
    b = banco.browser()
    r = _password(b)
    assert 'id="numero"' not in r.text and 'name="codice"' in r.text and not _dentro(b)
    b.post("/admin/login/entra", data={"codice": CODICE})
    assert _dentro(b)
    if guasto == "senza-telegram":
        assert "conferma_senza_telegram" in (banco.dati / "audit.jsonl").read_text()


def test_accesa_i_campi_da_cui_dipende_non_si_cambiano_dal_setup(banco):
    b = _accendi(banco)
    csrf = _csrf(b.get("/admin/setup"))
    for campo, valore in (("telegram_owner_id", "7"), ("telegram_bot_token", TOKEN), ("public_base", "https://x.example.invalid")):
        r = b.post("/admin/setup", data={campo: valore, "csrf": csrf})
        assert "kind=err" in r.headers["location"], campo
    assert not (banco.onb / "pending.json").exists()
    assert "kind=ok" in b.post("/admin/setup", data={"tailscale_authkey": "tskey-auth-x", "csrf": csrf}).headers["location"]


def test_spegnerla_vuole_una_conferma_e_lo_dice(banco):
    b = _accendi(banco)
    r = b.post("/admin/accesso", data={"azione": "spegni", "csrf": _csrf(b.get("/admin/accesso"))})
    b.post("/admin/accesso", data={"azione": "fine", "csrf": _csrf(r)})
    assert accesso.accesa()
    # il sì dato per ENTRARE non la spegne
    altro = banco.browser("203.0.113.50")
    _telefono(banco, _numero(r), rid=next(x.id for x in accesso.registro.in_attesa() if x.tipo == conferma.SPEGNI))
    r = b.post("/admin/accesso", data={"azione": "fine", "csrf": _csrf(r)})
    assert r.headers["location"].endswith("esito=spento") and not accesso.accesa()
    assert "spenta" in (banco.dati / "notifiche.json").read_text()
    _password(altro)
    assert _dentro(altro)


def test_il_codice_non_accende_e_senza_bot_non_si_accende(banco):
    b = banco.browser()
    _password(b)
    r = b.post("/admin/accesso", data={"azione": "accendi", "csrf": _csrf(b.get("/admin/accesso"))})
    assert 'id="numero"' not in r.text and "non si è ancora presentato" in r.text
    _scrivi_codice(banco)
    b.post("/admin/accesso", data={"azione": "fine", "codice": CODICE, "csrf": _csrf(b.get("/admin/accesso"))})
    assert not accesso.accesa()


def test_cambiata_la_password_l_attesa_di_prima_non_vale(banco, monkeypatch):
    _accendi(banco)
    b = banco.browser()
    r = _password(b)
    _telefono(banco, _numero(r))
    monkeypatch.setattr(settings.get_settings(), "oauth_pwd_hash", "$2b$12$" + "b" * 53)
    b.post("/admin/login/entra", data={"next": "/"})
    assert not _dentro(b)


def test_il_ritorno_verso_un_altro_sito_non_passa(banco):
    _accendi(banco)
    b = banco.browser()
    _telefono(banco, _numero(_password(b)))
    r = b.post("/admin/login/entra", data={"next": "https://evil.example.net/"})
    assert r.headers["location"] == "/admin/setup"


def test_il_codice_vuole_il_biscotto_di_quella_password_e_di_quel_gesto(banco, monkeypatch):
    """Il codice salta Telegram, non la password: un'attesa nata con la password di prima, o per un
    altro gesto, non basta ad accompagnarlo."""
    dentro = _accendi(banco)
    _scrivi_codice(banco)
    dentro.post("/admin/accesso", data={"azione": "spegni", "csrf": _csrf(dentro.get("/admin/accesso"))})
    altro = banco.browser()
    altro.cookies.set(accesso.BISCOTTO, dentro.cookies[accesso.BISCOTTO])       # nato per spegnere
    altro.post("/admin/login/entra", data={"codice": CODICE})
    assert not _dentro(altro)
    vecchio = banco.browser()
    _password(vecchio)
    monkeypatch.setattr(settings.get_settings(), "oauth_pwd_hash", "$2b$12$" + "b" * 53)
    vecchio.post("/admin/login/entra", data={"codice": CODICE})
    assert not _dentro(vecchio) and (banco.onb / conferma.CODICE_FILE).exists()
