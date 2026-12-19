"""La pagina di consenso mostra i permessi del SOLO servizio a cui punta il connettore (12/12/2026).

Da dove nasce: il proprietario ha collegato un connettore all'archivio e la pagina gli ha
offerto anche i permessi dei notebook. La causa stava un passo prima: il gateway pubblicava un
solo documento di scoperta, quello della radice, e il client (che chiede prima il documento
sotto il percorso del connettore, RFC 9728) riceveva un 404 e ripiegava sulla radice. Senza
sapere quale servizio, la pagina li offriva tutti.

Che cosa tengono ferme queste prove:
  · il documento di scoperta per percorso c'è solo col segreto giusto e un servizio vero, e
    ogni altro caso è il 404 di prima, uguale byte per byte;
  · la pagina offre le righe del servizio nominato e basta; senza un servizio nominato le offre
    tutte, raggruppate; vale per quanti servizi ci sono, non per due;
  · l'indirizzo del connettore contiene il segreto del gateway, e ora arriva in `resource`:
    verso il login viaggia il solo NOME del servizio, mai `resource`;
  · un client già legato resta dov'è, qualunque servizio nomini;
  · `/token` rifiuta un `resource` che nomina un servizio diverso da quello della scheda, e
    lascia passare chi manda la radice o niente (i connettori di prima).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, parse_qsl, unquote, urlsplit

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app import admin, jwt_helpers, oauth, proxy
from app import audit as audit_mod
from app import settings as settings_mod

BASE = "https://gateway.example.invalid"
SEGRETO = "0123456789abcdef" + "fedcba9876543210"          # finto
PROPRIETARIO = "proprietario@example.invalid"
CB = "https://claude.ai/cb"
CB_IGNOTA = "https://sconosciuta.example.invalid/cb"
VERIFIER = "v" * 50
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()
SCOPERTA = "/.well-known/oauth-protected-resource"


def _connettore(servizio: str) -> str:
    return f"{BASE}/{SEGRETO}/{servizio}/mcp"


# ═════ con le rotte vere: il documento di scoperta e la strada verso il login ═════

@pytest.fixture
def banco(tmp_path, monkeypatch):
    registro = tmp_path / "audit.jsonl"
    ambiente = {
        "GATEWAY_PUBLIC_BASE": BASE, "GATEWAY_SECRET": SEGRETO,
        "GATEWAY_UPSTREAMS": "archive=127.0.0.1:9,nb1777=127.0.0.1:9,terzo=127.0.0.1:9",
        "OAUTH_SIGNING_SECRET": "s" * 48, "OAUTH_REQUIRED": "true",
        "AUDIT_LOG_PATH": str(registro), "ONBOARDING_DIR": str(tmp_path / "onboarding"),
        "ARCHIVE_DB_DIR": str(tmp_path / "db"), "NLM_INTERNAL_BASE": "http://127.0.0.1:9",
    }
    for nome, valore in ambiente.items():
        monkeypatch.setenv(nome, valore)
    for nome in ("GATEWAY_SECRET_FILE", "OAUTH_SIGNING_SECRET_FILE", "OAUTH_PWD_HASH_FILE",
                 "TELEGRAM_BOT_TOKEN_FILE", "TELEGRAM_WEBAPP_SECRET_FILE",
                 "ARCHIVE_DESC_SECRET_FILE"):
        monkeypatch.delenv(nome, raising=False)
    settings_mod.get_settings.cache_clear()
    monkeypatch.setattr(audit_mod, "_write_failures", 0)
    monkeypatch.setattr(audit_mod, "_prossima_potatura_per_eta", float("inf"))
    monkeypatch.setattr(audit_mod, "_finestra_anonimi", {})
    monkeypatch.setattr(oauth, "_clients", {"c1": {"redirect_uris": [CB], "client_name": "n"}})
    monkeypatch.setattr(oauth, "_save_clients", lambda: True)
    from app.routes import routes
    cliente = TestClient(Starlette(routes=routes), raise_server_exceptions=False,
                         follow_redirects=False)
    yield SimpleNamespace(cliente=cliente, registro=registro, monkeypatch=monkeypatch)
    settings_mod.get_settings.cache_clear()


def _scritto(registro) -> str:
    return registro.read_text(encoding="utf-8") if registro.exists() else ""


@pytest.mark.parametrize("servizio", ["archive", "nb1777", "terzo"])
def test_il_documento_per_percorso_nomina_il_connettore_di_ogni_servizio(banco, servizio):
    """Non un elenco scritto a mano: il nome viene dai servizi dietro il gateway, quanti sono."""
    r = banco.cliente.get(f"{SCOPERTA}/{SEGRETO}/{servizio}/mcp")
    assert r.status_code == 200
    assert r.json() == {"resource": _connettore(servizio), "authorization_servers": [BASE]}
    assert r.headers["cache-control"] == "no-store"
    # chi ha il segreto e guarda senza gettone lascia una riga, col solo nome del servizio
    (riga,) = [json.loads(x) for x in _scritto(banco.registro).splitlines()]
    assert (riga["event"], riga["service"]) == ("proxy_scoperta_servizio", servizio)
    # né il segreto né il segno di una redazione: nella riga il segreto non deve nemmeno entrare
    assert SEGRETO not in _scritto(banco.registro) and "***" not in _scritto(banco.registro)


def _confrontabile(r) -> tuple:
    return (r.status_code, r.content,
            sorted((k, v) for k, v in r.headers.items() if k.lower() != "date"))


@pytest.mark.parametrize("percorso", [
    f"{SCOPERTA}/{'x' * 32}/archive/mcp",               # segreto sbagliato
    f"{SCOPERTA}/{SEGRETO[:-1]}/archive/mcp",           # quasi giusto
    f"{SCOPERTA}/{SEGRETO}/inventato/mcp",              # servizio che non c'è
    f"{SCOPERTA}/{SEGRETO}/archive/altro",              # non è l'endpoint MCP
    f"{SCOPERTA}/{SEGRETO}/archive/mcp/",               # la barra in fondo
    f"{SCOPERTA}/{SEGRETO}/archive/mcp/di-piu",         # più lungo
    f"{SCOPERTA}/{SEGRETO}/archive",                    # due pezzi
    f"{SCOPERTA}/{SEGRETO}",                            # un pezzo solo
    f"{SCOPERTA}/archive/{SEGRETO}/mcp",                # i due pezzi scambiati
])
def test_ogni_altro_caso_e_il_404_di_prima_identico(banco, percorso):
    """Chi non ha il segreto non deve poter distinguere «rotta nuova, segreto sbagliato» da
    «nessuna rotta»: stesso stato, stesso corpo, stesse intestazioni, stessa riga di audit."""
    di_prima = banco.cliente.get(f"{SCOPERTA}/a/b/c/d/e")       # cade nel catch-all, come sempre
    assert di_prima.status_code == 404 and di_prima.json() == {"error": "not_found"}
    righe_prima = _scritto(banco.registro).splitlines()
    r = banco.cliente.get(percorso)
    assert _confrontabile(r) == _confrontabile(di_prima)
    nuove = [json.loads(x) for x in _scritto(banco.registro).splitlines()[len(righe_prima):]]
    assert [(e["event"], e.get("service")) for e in nuove] == [("proxy_secret_mismatch",
                                                                ".well-known")]
    assert SEGRETO not in _scritto(banco.registro)


@pytest.mark.parametrize("percorso", [
    f"{SCOPERTA}/{'x' * 32}/archive/mcp",               # segreto sbagliato
    f"{SCOPERTA}/{SEGRETO}/inventato/mcp",              # servizio che non c'è
])
def test_anche_head_e_il_404_di_prima(banco, percorso):
    """Il catch-all ha GET fra i metodi, e Starlette gli aggiunge HEAD: un HEAD su questi
    percorsi riceveva già il rifiuto del proxy, non un 405. Con la rotta nuova è lo stesso."""
    di_prima = banco.cliente.head(f"{SCOPERTA}/a/b/c/d/e")
    assert di_prima.status_code == 404
    assert _confrontabile(banco.cliente.head(percorso)) == _confrontabile(di_prima)


def test_head_col_segreto_giusto_e_la_scoperta_senza_corpo(banco):
    r = banco.cliente.head(f"{SCOPERTA}/{SEGRETO}/archive/mcp")
    assert r.status_code == 200 and r.content == b"" and r.headers["cache-control"] == "no-store"


class _OraFerma(audit_mod.datetime):
    @classmethod
    def now(cls, tz=None):
        return audit_mod.datetime(2026, 12, 20, 9, 30, 15, tzinfo=tz)


def test_la_scoperta_ha_il_tetto_al_minuto_degli_anonimi(banco):
    """Chi ha l'indirizzo di un connettore, senza un gettone, scrive una riga a richiesta: senza
    tetto potrebbe spingere fuori dal registro (che tiene la coda) le righe vecchie. Oltre il
    tetto le righe si contano; il conto si scrive quando il minuto cambia. L'orologio è fermo:
    un minuto che scatta a metà prova non deve cambiare il conto."""
    assert "proxy_scoperta_servizio" in audit_mod._ANONIMI
    banco.monkeypatch.setattr(audit_mod, "datetime", _OraFerma)
    tetto = audit_mod._ANONIMI_AL_MINUTO
    for _ in range(tetto + 5):
        assert banco.cliente.get(f"{SCOPERTA}/{SEGRETO}/archive/mcp").status_code == 200
    eventi = [json.loads(x)["event"] for x in _scritto(banco.registro).splitlines()]
    assert eventi.count("proxy_scoperta_servizio") == tetto
    assert audit_mod._finestra_anonimi["proxy_scoperta_servizio"]["soppressi"] == 5


def test_senza_indirizzo_pubblico_il_documento_per_percorso_non_c_e(banco):
    banco.monkeypatch.setenv("GATEWAY_PUBLIC_BASE", "")
    settings_mod.get_settings.cache_clear()
    r = banco.cliente.get(f"{SCOPERTA}/{SEGRETO}/archive/mcp")
    assert r.status_code == 404 and r.json() == {"error": "not_found"}


def test_il_segreto_si_confronta_anche_quando_il_servizio_non_c_e(banco):
    """Tutti e due i controlli, sempre: una risposta più svelta a un servizio inventato direbbe
    che il segreto non è stato guardato."""
    visti: list[str] = []
    vero = proxy._constant_eq

    def spia(a: str, b: str) -> bool:
        visti.append(a)
        return vero(a, b)
    banco.monkeypatch.setattr(proxy, "_constant_eq", spia)
    banco.cliente.get(f"{SCOPERTA}/{'y' * 32}/inventato/mcp")
    assert "y" * 32 in visti


def test_il_documento_della_radice_resta_com_era(banco):
    r = banco.cliente.get(SCOPERTA)
    assert r.status_code == 200
    assert r.json() == {"resource": BASE, "authorization_servers": [BASE]}


def _richiesta_di_consenso(servizio: str = "archive") -> dict[str, str]:
    return {"response_type": "code", "client_id": "c1", "redirect_uri": CB, "state": "st&a=1#x",
            "code_challenge": CHALLENGE, "code_challenge_method": "S256",
            "scope": _connettore(servizio), "resource": _connettore(servizio)}


def test_verso_il_login_viaggia_il_nome_del_servizio_non_il_segreto(banco):
    """`resource` è l'indirizzo del connettore, cioè porta il segreto. Fino a oggi il rimando al
    login portava l'URL intero di /authorize: con la scoperta per percorso il segreto sarebbe
    finito nella query del login, nel suo campo nascosto e nei registri."""
    r = banco.cliente.get("/authorize", params=_richiesta_di_consenso("nb1777"))
    assert r.status_code == 303
    dove = r.headers["location"]
    assert dove.startswith("/admin/login?next=")
    assert SEGRETO not in dove and SEGRETO not in unquote(unquote(dove))
    ritorno = parse_qs(urlsplit(dove).query)["next"][0]
    assert ritorno.startswith("/authorize?")
    campi = dict(parse_qsl(urlsplit(ritorno).query, keep_blank_values=True))
    assert campi == {"response_type": "code", "client_id": "c1", "redirect_uri": CB,
                     "state": "st&a=1#x", "code_challenge": CHALLENGE,
                     "code_challenge_method": "S256", "servizio_nominato": "nb1777"}
    assert SEGRETO not in _scritto(banco.registro)

    pagina = banco.cliente.get(dove)
    assert pagina.status_code == 200 and SEGRETO not in pagina.text
    assert 'name="next"' in pagina.text and "servizio_nominato" in pagina.text


def test_verso_il_login_un_servizio_inventato_non_viaggia(banco):
    campi = {**_richiesta_di_consenso(), "resource": f"{BASE}/{SEGRETO}/inventato/mcp",
             "servizio_nominato": "inventato"}
    dove = banco.cliente.get("/authorize", params=campi).headers["location"]
    assert "servizio_nominato" not in unquote(dove) and SEGRETO not in unquote(unquote(dove))


def test_il_post_senza_sessione_riporta_al_consenso_coi_campi_del_modulo(banco):
    """La sessione può scadere fra la pagina e il clic. Al POST i parametri stanno nel modulo:
    il ritorno si ricostruisce da lì, con lo stesso elenco chiuso, e la query non viaggia."""
    modulo = {k: v for k, v in _richiesta_di_consenso().items() if k not in ("resource", "scope")}
    r = banco.cliente.post("/authorize", params={"resource": _connettore("archive"),
                                                 "scope": _connettore("archive")},
                           data={**modulo, "servizio_nominato": "nb1777", "decision": "allow",
                                 "concessione": "nb1777:lettura", "csrf": "x",
                                 "altro": _connettore("archive")})
    assert r.status_code == 303
    dove = r.headers["location"]
    assert SEGRETO not in unquote(unquote(dove))
    ritorno = parse_qs(urlsplit(dove).query)["next"][0]
    assert dict(parse_qsl(urlsplit(ritorno).query, keep_blank_values=True)) == {
        **modulo, "servizio_nominato": "nb1777"}
    assert SEGRETO not in _scritto(banco.registro)


def test_un_post_senza_sessione_e_senza_modulo_torna_ad_authorize_nudo(banco):
    r = banco.cliente.post("/authorize", params={"resource": _connettore("archive")},
                           content=b"\xff\xfe", headers={"content-type": "text/plain"})
    assert r.status_code == 303
    assert r.headers["location"] == "/admin/login?next=%2Fauthorize"


# ═════ coi moduli: la pagina, il POST, lo scambio e il rinnovo ═════

@pytest.fixture
def gw(tmp_path, monkeypatch):
    impostazioni = SimpleNamespace(
        gateway_public_base=BASE, oauth_trusted_redirect_hosts=["claude.ai"],
        gateway_upstreams={"archive": "archive-mcp:8002", "nb1777": "nb1777-mcp:8001",
                           "terzo": "terzo-mcp:8003"},
        effective_gateway_secret=SEGRETO, oauth_required=True,
        oauth_allowed_emails=[PROPRIETARIO], effective_signing_secret="s" * 48,
        oauth_admin_cookie_lifetime=28800, oauth_access_token_lifetime=900,
        oauth_refresh_token_lifetime=2592000, audit_log_path=str(tmp_path / "audit.log"))
    for modulo in (oauth, admin, jwt_helpers, proxy):
        monkeypatch.setattr(modulo, "get_settings", lambda: impostazioni)
    eventi: list[dict] = []
    monkeypatch.setattr(oauth, "audit", eventi.append)
    monkeypatch.setattr(oauth, "_codes", {})
    monkeypatch.setattr(oauth, "_save_clients", lambda: True)
    monkeypatch.setattr(oauth, "_revoked_refresh", set())
    monkeypatch.setattr(oauth, "_famiglie_revocate", set())
    monkeypatch.setattr(oauth, "_refresh_non_prima_di", 0.0)
    monkeypatch.setattr(oauth, "_save_revoked", lambda: True)
    monkeypatch.setattr(oauth.notifiche, "accoda", lambda *a, **k: None)
    monkeypatch.setattr(admin, "verify_admin_cookie", lambda _r: PROPRIETARIO)
    monkeypatch.setattr(admin, "_verify_csrf", lambda form, email: True)
    monkeypatch.setattr(oauth, "_clients", {
        "di-archivio": {"redirect_uris": [CB], "client_name": "a", "servizio": "archive",
                        "permesso": "scrittura", "legato_come": "consenso", "legato_il": 1},
        "nuovo": {"redirect_uris": [CB], "client_name": "n"},
        "ignoto": {"redirect_uris": [CB_IGNOTA], "client_name": "i"},
    })
    return SimpleNamespace(eventi=eventi, impostazioni=impostazioni)


def _params(client_id: str = "nuovo") -> dict:
    return {"client_id": client_id, "redirect_uri": oauth._clients[client_id]["redirect_uris"][0],
            "code_challenge": CHALLENGE, "code_challenge_method": "S256", "state": "s",
            "response_type": "code"}


def _righe(testo: str) -> list[str]:
    return [riga.split('value="')[1].split('"')[0]
            for riga in testo.split('type="radio" name="concessione"')[1:]]


def _get(client_id: str = "nuovo", **in_piu):
    richiesta = SimpleNamespace(method="GET", cookies={}, url=BASE + "/authorize",
                                query_params={**_params(client_id), **in_piu})
    return asyncio.run(oauth.authorize(richiesta))


def _post(client_id: str = "nuovo", **campi):
    form = {**_params(client_id), "decision": "allow", **campi}

    async def _form():
        return form
    richiesta = SimpleNamespace(method="POST", form=_form, cookies={}, url=BASE + "/authorize",
                                query_params={})
    return asyncio.run(oauth.authorize(richiesta))


TUTTE = ["archive:lettura", "archive:scrittura", "nb1777:lettura", "nb1777:domande",
         "nb1777:scrittura", "terzo:scrittura"]


@pytest.mark.parametrize("servizio, attese", [
    ("archive", ["archive:lettura", "archive:scrittura"]),
    ("nb1777", ["nb1777:lettura", "nb1777:domande", "nb1777:scrittura"]),
    ("terzo", ["terzo:scrittura"]),
])
def test_col_servizio_nominato_la_pagina_offre_solo_le_sue_righe(gw, servizio, attese):
    testo = _get(resource=_connettore(servizio)).body.decode("utf-8")
    assert _righe(testo) == attese
    assert "checked" not in testo and testo.count(" required>") == len(attese)
    assert f"punta al servizio «{servizio}»" in testo
    assert 'class="gruppo"' not in testo          # un servizio solo: nessun titolo di gruppo
    assert f'<input type="hidden" name="servizio_nominato" value="{servizio}">' in testo
    assert SEGRETO not in testo
    (riga,) = gw.eventi
    assert riga["event"] == "oauth_authorize_richiesta" and riga["service"] == servizio
    assert SEGRETO not in json.dumps(gw.eventi)


@pytest.mark.parametrize("in_piu", [{}, {"resource": BASE}, {"resource": BASE + "/"},
                                    {"resource": f"{BASE}/{SEGRETO}/inventato/mcp"},
                                    {"servizio_nominato": "inventato"}])
def test_senza_un_servizio_nominato_le_offre_tutte_un_gruppo_per_servizio(gw, in_piu):
    testo = _get(**in_piu).body.decode("utf-8")
    assert _righe(testo) == TUTTE and "checked" not in testo
    assert 'name="servizio_nominato"' not in testo and "punta al servizio" not in testo
    posti = [testo.index(f'<div class="gruppo">{s}</div>') for s in ("archive", "nb1777", "terzo")]
    assert posti == sorted(posti)
    # ogni titolo sta prima delle righe del suo servizio e dopo quelle del precedente
    assert posti[1] > testo.index('value="archive:scrittura"')
    assert posti[2] > testo.index('value="nb1777:scrittura"')
    assert gw.eventi[0]["service"] == ""


def test_punta_solo_se_il_segreto_nell_indirizzo_e_quello_giusto(gw):
    """Un link di consenso lo può preparare chiunque, con un `resource` scritto a mano: la pagina
    restringe comunque le righe a quel servizio (restringere non concede niente), ma dice che il
    connettore «punta» a un servizio solo se l'indirizzo è davvero di un connettore di questo
    gateway, segreto compreso. Altrimenti dice chi lo nomina: l'applicazione."""
    giusto = _get(resource=_connettore("archive")).body.decode("utf-8")
    assert "Questo connettore punta al servizio «archive»" in giusto
    for in_piu in ({"resource": f"{BASE}/{'x' * 32}/archive/mcp"},
                   {"resource": f"{BASE}/{SEGRETO[:-1]}/archive/mcp"},
                   {"servizio_nominato": "archive"}):
        testo = _get(**in_piu).body.decode("utf-8")
        assert _righe(testo) == ["archive:lettura", "archive:scrittura"], in_piu
        assert "L'applicazione nomina il servizio «archive»" in testo, in_piu
        assert "punta al servizio" not in testo, in_piu
        assert SEGRETO not in testo
    assert oauth._segreto_in_resource_torna({"resource": _connettore("archive")})
    assert not oauth._segreto_in_resource_torna({"resource": f"{BASE}/{SEGRETO}/inventato/mcp"})
    assert not oauth._segreto_in_resource_torna({"resource": BASE})
    assert not oauth._segreto_in_resource_torna({})


def test_il_nome_del_servizio_arriva_anche_dal_ritorno_dal_login(gw):
    """Dopo il login la richiesta torna senza `resource` e col solo nome: la pagina è la stessa."""
    testo = _get(servizio_nominato="nb1777").body.decode("utf-8")
    assert _righe(testo) == ["nb1777:lettura", "nb1777:domande", "nb1777:scrittura"]


def test_se_resource_nomina_un_servizio_vero_vince_sul_nome_scritto_a_parte(gw):
    assert oauth._servizio_proposto({"resource": _connettore("archive"),
                                     "servizio_nominato": "nb1777"}) == "archive"
    assert oauth._servizio_proposto({"resource": BASE, "servizio_nominato": "nb1777"}) == "nb1777"
    assert oauth._servizio_proposto({"servizio_nominato": ["nb1777"]}) == ""


def test_al_token_conta_solo_resource(gw):
    """Il nome scritto a parte serve alla pagina; a `/token` un client non lo manda, e non
    deve poter contare."""
    assert oauth._servizio_in_resource({"servizio_nominato": "nb1777"}) == ""
    assert oauth._servizio_in_resource({"resource": _connettore("nb1777")}) == "nb1777"


AUTORIZZA = 'name="decision" value="allow"'


def test_un_client_gia_legato_che_nomina_un_altro_servizio_non_ha_niente_da_autorizzare(gw):
    """Un connettore vale per un servizio solo. Se la pagina offrisse «Autorizza», il
    proprietario autorizzerebbe, vedrebbe tutto a posto, e allo scambio il client (che ripete
    lo stesso `resource`) riceverebbe `invalid_target`: un connettore che non si collega mai."""
    testo = _get("di-archivio", resource=_connettore("nb1777")).body.decode("utf-8")
    assert 'type="radio"' not in testo and AUTORIZZA not in testo
    assert 'name="decision" value="deny"' in testo
    assert "già legato al servizio «archive»" in testo and "punta al servizio" not in testo
    assert "collega un connettore nuovo" in testo

    r = _post("di-archivio", concessione="archive:scrittura", servizio_nominato="nb1777")
    assert r.status_code == 200 and oauth._codes == {}
    assert AUTORIZZA not in r.body.decode("utf-8")
    assert [(e["event"], e.get("reason")) for e in gw.eventi] == [
        ("oauth_authorize_richiesta", None), ("oauth_consent_servizio", "altro_servizio")]

    rifiuto = _post("di-archivio", decision="deny", servizio_nominato="nb1777")
    assert rifiuto.status_code == 302 and "error=access_denied" in rifiuto.headers["location"]


def test_un_client_gia_legato_che_nomina_il_suo_servizio_autorizza_come_prima(gw):
    testo = _get("di-archivio", resource=_connettore("archive")).body.decode("utf-8")
    assert "già legato" not in testo and AUTORIZZA in testo
    assert 'name="concessione" value="archive:scrittura"' in testo
    r = _post("di-archivio", concessione="archive:scrittura", servizio_nominato="archive")
    assert r.status_code == 302 and "code=" in r.headers["location"]
    # e la catena intera regge: lo scambio con lo stesso resource dà i gettoni
    (codice,) = oauth._codes
    scambio = oauth._grant_code({"grant_type": "authorization_code", "code": codice,
                                 "client_id": "di-archivio", "redirect_uri": CB,
                                 "code_verifier": VERIFIER, "resource": _connettore("archive")})
    assert scambio.status_code == 200


def test_un_client_col_servizio_ma_senza_permesso_sceglie_solo_fra_le_righe_del_suo(gw):
    """Il solo caso in cui una scheda legata si completa (un connettore autorizzato tornando a
    una versione di prima dei permessi): il servizio resta il suo, anche se ne nomina un altro."""
    oauth._clients["a-meta"] = {"redirect_uris": [CB], "client_name": "m", "servizio": "archive"}
    testo = _get("a-meta", resource=_connettore("archive")).body.decode("utf-8")
    assert _righe(testo) == ["archive:lettura", "archive:scrittura"] and AUTORIZZA in testo
    senza = _get("a-meta").body.decode("utf-8")
    assert _righe(senza) == ["archive:lettura", "archive:scrittura"]
    # se nomina un altro servizio: nessuna riga e niente da autorizzare, come per chi è legato
    altro = _get("a-meta", resource=_connettore("nb1777")).body.decode("utf-8")
    assert _righe(altro) == [] and AUTORIZZA not in altro
    assert "già legato al servizio «archive»" in altro
    r = _post("a-meta", concessione="archive:lettura", servizio_nominato="nb1777")
    assert r.status_code == 200 and oauth._codes == {}
    assert _post("a-meta", concessione="archive:lettura",
                 servizio_nominato="archive").status_code == 302


def test_al_post_una_riga_di_un_altro_servizio_si_rifiuta_e_la_pagina_resta_stretta(gw):
    r = _post(concessione="nb1777:scrittura", servizio_nominato="archive")
    assert r.status_code == 200 and oauth._codes == {}
    testo = r.body.decode("utf-8")
    assert _righe(testo) == ["archive:lettura", "archive:scrittura"]
    assert "flash err" in testo
    assert [(e["event"], e["reason"]) for e in gw.eventi] == [("oauth_consent_servizio",
                                                               "fuori_dal_nominato")]


def test_al_post_una_riga_del_servizio_nominato_passa(gw):
    r = _post(concessione="archive:lettura", servizio_nominato="archive")
    assert r.status_code == 302
    (ctx,) = oauth._codes.values()
    assert (ctx["servizio"], ctx["permesso"]) == ("archive", "lettura")


@pytest.mark.parametrize("nominato", ["", "inventato"])
def test_al_post_un_nome_che_non_e_un_servizio_non_restringe(gw, nominato):
    r = _post(concessione="nb1777:domande", servizio_nominato=nominato)
    assert r.status_code == 302


def test_quando_la_pagina_si_ridisegna_resta_sul_servizio_nominato(gw):
    """Senza la conferma della destinazione la pagina torna: deve tornare stretta, non con tutte
    le righe (al POST `resource` non c'è: il nome viaggia in un campo nascosto)."""
    r = _post("ignoto", concessione="archive:lettura", servizio_nominato="archive")
    assert r.status_code == 200 and oauth._codes == {}
    testo = r.body.decode("utf-8")
    assert "Manca la conferma" in testo
    assert _righe(testo) == ["archive:lettura", "archive:scrittura"]
    assert '<input type="hidden" name="servizio_nominato" value="archive">' in testo

    senza_riga = _post(servizio_nominato="terzo").body.decode("utf-8")
    assert _righe(senza_riga) == ["terzo:scrittura"]


# ───── lo scambio e il rinnovo ─────

def _codice(client_id: str, servizio: str, permesso: str = "scrittura") -> str:
    oauth._codes["codice"] = {"client_id": client_id, "redirect_uri": CB, "sub": PROPRIETARIO,
                              "servizio": servizio, "permesso": permesso,
                              "code_challenge": CHALLENGE, "expires_at": 2 ** 40}
    return "codice"


def _scambio(client_id: str, servizio: str, **in_piu):
    return oauth._grant_code({"grant_type": "authorization_code",
                              "code": _codice(client_id, servizio), "client_id": client_id,
                              "redirect_uri": CB, "code_verifier": VERIFIER, **in_piu})


def _corpo(r) -> dict:
    return json.loads(r.body)


def test_allo_scambio_un_resource_per_un_altro_servizio_e_invalid_target(gw):
    r = _scambio("nuovo", "archive", resource=_connettore("nb1777"))
    assert r.status_code == 400 and _corpo(r) == {"error": "invalid_target"}
    assert "servizio" not in oauth._clients["nuovo"]            # niente legame
    assert [e["event"] for e in gw.eventi] == ["oauth_token_altro_servizio"]
    assert SEGRETO not in json.dumps(gw.eventi) and SEGRETO not in r.body.decode()


@pytest.mark.parametrize("in_piu", [
    {}, {"resource": BASE}, {"resource": BASE + "/"}, {"resource": _connettore("archive")},
    {"resource": f"{BASE}/{SEGRETO}/inventato/mcp"}, {"servizio_nominato": "nb1777"}])
def test_allo_scambio_radice_niente_o_lo_stesso_servizio_passano(gw, in_piu):
    r = _scambio("nuovo", "archive", **in_piu)
    assert r.status_code == 200 and "access_token" in _corpo(r)
    assert oauth._clients["nuovo"]["servizio"] == "archive"
    assert SEGRETO not in json.dumps(gw.eventi)


def _refresh(client_id: str, jti: str) -> str:
    return jwt_helpers.issue(typ="refresh", sub=PROPRIETARIO, aud=client_id, ttl=600,
                             extra={"jti": jti, "fam": "famiglia-1"})


def test_al_rinnovo_un_resource_per_un_altro_servizio_e_invalid_target_e_non_brucia_il_refresh(gw):
    gettone = _refresh("di-archivio", "j1")
    r = oauth._grant_refresh({"grant_type": "refresh_token", "refresh_token": gettone,
                              "client_id": "di-archivio", "resource": _connettore("nb1777")})
    assert r.status_code == 400 and _corpo(r) == {"error": "invalid_target"}
    assert [e["event"] for e in gw.eventi] == ["oauth_token_altro_servizio"]
    assert SEGRETO not in json.dumps(gw.eventi) and SEGRETO not in r.body.decode()
    # non è un riuso: lo stesso refresh, senza quel resource, funziona ancora
    dopo = oauth._grant_refresh({"grant_type": "refresh_token", "refresh_token": gettone,
                                 "client_id": "di-archivio"})
    assert dopo.status_code == 200


@pytest.mark.parametrize("in_piu", [
    {}, {"resource": BASE}, {"resource": BASE + "/"}, {"resource": _connettore("archive")},
    {"resource": "https://altrove.example.invalid/x/nb1777/mcp"}])
def test_al_rinnovo_radice_niente_o_lo_stesso_servizio_passano(gw, in_piu):
    """I connettori collegati prima di questa cura rinnovano mandando la radice (visto il
    04/12/2026) o niente: devono continuare a funzionare."""
    r = oauth._grant_refresh({"grant_type": "refresh_token",
                              "refresh_token": _refresh("di-archivio", "j2"),
                              "client_id": "di-archivio", **in_piu})
    assert r.status_code == 200 and "refresh_token" in _corpo(r)
