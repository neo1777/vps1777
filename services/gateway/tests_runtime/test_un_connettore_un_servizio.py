"""Tappa 1 del login (04/12/2026): un connettore vale per UN servizio, coi moduli veri.

Fino alla 0.98.43 un gettone emesso per un client apriva tutti i servizi dietro il gateway.
Ora il servizio sta nella scheda del client: lo sceglie il proprietario al consenso, si scrive
allo scambio del codice, e il proxy lo ricontrolla a ogni chiamata.

Le prove seguono i rilievi di chi ha riletto il disegno prima del codice:
  · un client senza servizio NON passa (niente «si lega al primo che chiama»);
  · il divieto di cambiare servizio vale allo SCAMBIO, non solo al consenso: di due codici in
    volo per lo stesso client verso due servizi, il secondo si rifiuta;
  · i connettori di prima si legano una volta, dalla loro storia, e chi non ha storia resta fuori."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import time
from types import SimpleNamespace

import pytest

from app import admin, jwt_helpers, oauth, proxy
from app import audit as audit_mod

BASE = "https://gateway.example.invalid"
SEGRETO = "0123456789abcdef" + "fedcba9876543210"          # finto
PROPRIETARIO = "proprietario@example.invalid"
CB = "https://claude.ai/cb"
VERIFIER = "v" * 50
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()


@pytest.fixture
def gw(tmp_path, monkeypatch):
    impostazioni = SimpleNamespace(
        gateway_public_base=BASE, oauth_trusted_redirect_hosts=["claude.ai"],
        gateway_upstreams={"archive": "archive-mcp:8002", "nb1777": "nb1777-mcp:8001"},
        effective_gateway_secret=SEGRETO, oauth_required=True,
        oauth_allowed_emails=[PROPRIETARIO], effective_signing_secret="s" * 48,
        oauth_admin_cookie_lifetime=28800, oauth_access_token_lifetime=900,
        oauth_refresh_token_lifetime=2592000, audit_log_path=str(tmp_path / "audit.log"))
    for modulo in (oauth, admin, jwt_helpers, proxy):
        monkeypatch.setattr(modulo, "get_settings", lambda: impostazioni)
    eventi: list[dict] = []
    monkeypatch.setattr(oauth, "audit", eventi.append)
    monkeypatch.setattr(proxy, "audit", eventi.append)
    monkeypatch.setattr(proxy, "_negati", {})
    monkeypatch.setattr(oauth, "_codes", {})
    monkeypatch.setattr(oauth, "_clients", {
        "di-archivio": {"redirect_uris": [CB], "client_name": "a", "servizio": "archive",
                        "permesso": "scrittura", "legato_come": "consenso", "legato_il": 1},
        "nuovo": {"redirect_uris": [CB], "client_name": "n"},
    })
    return SimpleNamespace(eventi=eventi, dir=tmp_path, impostazioni=impostazioni)


def _chiama(client_id: str, servizio: str):
    gettone = jwt_helpers.issue(typ="access", sub=PROPRIETARIO, aud=client_id, ttl=900)
    richiesta = SimpleNamespace(headers={"authorization": f"Bearer {gettone}"})
    return proxy._ammetti(richiesta, proxy.get_settings(), SEGRETO, servizio, "mcp")


# ───── il proxy ─────

def test_il_connettore_passa_sul_suo_servizio_e_non_sull_altro(gw):
    negato, upstream, claims = _chiama("di-archivio", "archive")
    assert negato is None and upstream == "archive-mcp:8002" and claims["aud"] == "di-archivio"
    negato, upstream, claims = _chiama("di-archivio", "nb1777")
    assert negato.status_code == 404 and upstream == "" and claims is None
    assert json.loads(negato.body) == {"error": "not_found", "reason": "servizio_non_concesso"}
    # nessun invito a rifare l'autorizzazione: certi client ripartirebbero per lo stesso rifiuto
    assert "www-authenticate" not in {k.lower() for k in negato.headers.keys()}


def test_un_client_senza_servizio_non_passa_da_nessuna_parte_e_non_si_lega_da_solo(gw):
    for servizio in ("archive", "nb1777"):
        negato, _, _ = _chiama("nuovo", servizio)
        assert negato.status_code == 404 and json.loads(negato.body)["reason"] == "servizio_non_concesso"
    assert "servizio" not in oauth._clients["nuovo"]
    assert not [e for e in gw.eventi if e["event"] == "oauth_client_legato"]


def test_un_servizio_che_non_e_una_stringa_nella_scheda_vale_come_nessuno(gw):
    oauth._clients["nuovo"]["servizio"] = ["archive"]
    assert _chiama("nuovo", "archive")[0].status_code == 404


def test_il_rifiuto_ripetuto_si_conta_non_si_scrive_una_riga_per_chiamata(gw, monkeypatch):
    orologio = [1000.0]
    monkeypatch.setattr(proxy.time, "monotonic", lambda: orologio[0])
    for _ in range(3):
        _chiama("di-archivio", "nb1777")
    righe = [e for e in gw.eventi if e["event"] == "proxy_servizio_negato"]
    assert len(righe) == 1 and righe[0]["ripetuti"] == 0 and righe[0]["service"] == "nb1777"
    orologio[0] += proxy._NEGATI_OGNI_S + 1
    _chiama("di-archivio", "nb1777")
    righe = [e for e in gw.eventi if e["event"] == "proxy_servizio_negato"]
    assert len(righe) == 2 and righe[1]["ripetuti"] == 2


def test_le_chiavi_nuove_passano_dall_elenco_ammesso_dell_audit():
    for evento in ({"event": "oauth_client_legato", "client_id": "c", "service": "archive", "come": "consenso"},
                   {"event": "proxy_servizio_negato", "service": "nb1777", "client_id": "c", "ripetuti": 3}):
        assert audit_mod._redigi(evento) == evento


# ───── lo scambio del codice ─────

def _codice(nome: str, client_id: str, servizio: str | None) -> dict:
    ctx = {"client_id": client_id, "redirect_uri": CB, "sub": PROPRIETARIO,
           "code_challenge": CHALLENGE, "expires_at": int(time.time()) + 60}
    if servizio is not None:
        ctx["servizio"] = servizio
        ctx["permesso"] = "scrittura"
    oauth._codes[nome] = ctx
    return {"grant_type": "authorization_code", "code": nome, "client_id": client_id,
            "redirect_uri": CB, "code_verifier": VERIFIER}


def test_lo_scambio_lega_il_client_e_solo_allora(gw):
    form = _codice("k1", "nuovo", "nb1777")
    assert "servizio" not in oauth._clients["nuovo"]          # il clic da solo non lascia niente
    assert oauth._grant_code(form).status_code == 200
    scheda = oauth._clients["nuovo"]
    assert (scheda["servizio"], scheda["legato_come"]) == ("nb1777", "consenso")
    assert json.loads((gw.dir / "oauth_clients.json").read_text())["nuovo"]["servizio"] == "nb1777"
    assert _chiama("nuovo", "nb1777")[0] is None and _chiama("nuovo", "archive")[0].status_code == 404


def test_di_due_codici_in_volo_verso_due_servizi_il_secondo_si_rifiuta(gw):
    primo, secondo = _codice("k1", "nuovo", "archive"), _codice("k2", "nuovo", "nb1777")
    assert oauth._grant_code(primo).status_code == 200
    risposta = oauth._grant_code(secondo)
    assert risposta.status_code == 400
    assert json.loads(risposta.body) == {"error": "invalid_grant", "reason": "service"}
    assert oauth._clients["nuovo"]["servizio"] == "archive"   # non vince l'ultimo
    assert len([e for e in gw.eventi if e["event"] == "oauth_access_issued"]) == 1
    assert [e["reason"] for e in gw.eventi if e["event"] == "oauth_consent_servizio"] == ["altro_servizio"]


@pytest.mark.parametrize("servizio", [None, "", "inventato", "ARCHIVE"])
def test_un_codice_senza_un_servizio_vero_non_da_gettoni(gw, servizio):
    risposta = oauth._grant_code(_codice("k1", "nuovo", servizio))
    assert risposta.status_code == 400 and "servizio" not in oauth._clients["nuovo"]
    assert not [e for e in gw.eventi if e["event"] == "oauth_access_issued"]


def test_se_il_legame_non_si_salva_niente_gettoni_e_niente_legame(gw, monkeypatch):
    monkeypatch.setattr(oauth, "_save_clients", lambda: False)
    risposta = oauth._grant_code(_codice("k1", "nuovo", "archive"))
    assert risposta.status_code == 503
    assert not {"servizio", "legato_il", "legato_come"} & set(oauth._clients["nuovo"])
    assert not [e for e in gw.eventi if e["event"] in ("oauth_access_issued", "oauth_client_legato")]


def test_un_nuovo_consenso_per_lo_stesso_servizio_non_riscrive_il_legame(gw):
    assert oauth._grant_code(_codice("k1", "di-archivio", "archive")).status_code == 200
    assert oauth._clients["di-archivio"]["legato_il"] == 1
    assert not [e for e in gw.eventi if e["event"] == "oauth_client_legato"]


# ───── la pagina e il POST del consenso ─────

def _params(client_id: str = "nuovo") -> dict:
    return {"client_id": client_id, "redirect_uri": CB, "code_challenge": CHALLENGE,
            "code_challenge_method": "S256", "state": "s", "response_type": "code"}


def _post(monkeypatch, **campi):
    monkeypatch.setattr(admin, "verify_admin_cookie", lambda _r: PROPRIETARIO)
    monkeypatch.setattr(admin, "_verify_csrf", lambda form, email: True)
    monkeypatch.setattr(oauth.notifiche, "accoda", lambda *a, **k: None)
    form = {**_params(campi.pop("client_id", "nuovo")), "decision": "allow", **campi}

    async def _form():
        return form
    richiesta = SimpleNamespace(method="POST", form=_form, cookies={}, url=BASE + "/authorize",
                                query_params={})
    return asyncio.run(oauth.authorize(richiesta))


def _valori(testo: str) -> list[str]:
    return [riga.split('value="')[1].split('"')[0]
            for riga in testo.split('type="radio" name="concessione"')[1:]]


def test_la_pagina_offre_una_riga_per_concessione_e_non_ne_segna_nessuna(gw):
    """Niente di già segnato (scelta del proprietario, 04/12/2026): né il permesso più largo né
    il più stretto devono passare per distrazione. Senza un servizio nominato le righe sono
    tutte; con un servizio nominato solo le sue (12/12/2026; il resto in
    test_consenso_per_servizio.py)."""
    testo = oauth._consent_page(PROPRIETARIO, {**_params(), "client_name": "n"}
                                ).body.decode("utf-8")
    assert _valori(testo) == ["archive:lettura", "archive:scrittura",
                              "nb1777:lettura", "nb1777:domande", "nb1777:scrittura"]
    assert testo.count(" required>") == 5 and "checked" not in testo
    assert "le tue conversazioni archiviate" in testo and "consumano la tua quota" in testo

    proposto = oauth._servizio_proposto({"resource": f"{BASE}/{SEGRETO}/nb1777/mcp"})
    assert proposto == "nb1777"
    testo = oauth._consent_page(PROPRIETARIO, {**_params(), "client_name": "n"},
                                proposto=proposto).body.decode("utf-8")
    assert _valori(testo) == ["nb1777:lettura", "nb1777:domande", "nb1777:scrittura"]
    assert testo.count(" required>") == 3 and "checked" not in testo
    # chiamata così, senza `verificato`, la pagina non dice «punta»: dice chi nomina il servizio
    assert "L'applicazione nomina il servizio «nb1777»" in testo and "punta al" not in testo
    assert "consumano la tua quota" in testo and "le tue conversazioni archiviate" not in testo
    assert SEGRETO not in testo


@pytest.mark.parametrize("resource", [
    "", BASE, f"{BASE}/{SEGRETO}", f"{BASE}/{SEGRETO}/inventato/mcp",
    f"https://altrove.example.invalid/{SEGRETO}/archive/mcp", f"{BASE}x/{SEGRETO}/archive/mcp"])
def test_un_resource_che_non_nomina_un_servizio_vero_non_propone_niente(gw, resource):
    assert oauth._servizio_proposto({"resource": resource}) == ""


def test_un_connettore_gia_legato_non_offre_scelta(gw):
    testo = oauth._consent_page(PROPRIETARIO, {**_params("di-archivio"), "client_name": "a"},
                                proposto="nb1777").body.decode("utf-8")
    assert 'type="radio"' not in testo and 'name="concessione" value="archive:scrittura"' in testo


def test_autorizza_con_un_servizio_vero_mette_il_servizio_nel_codice(gw, monkeypatch):
    risposta = _post(monkeypatch, concessione="nb1777:scrittura")
    assert risposta.status_code == 302
    (ctx,) = oauth._codes.values()
    assert ctx["servizio"] == "nb1777" and "servizio" not in oauth._clients["nuovo"]


@pytest.mark.parametrize("campi", [
    {}, {"concessione": ""}, {"concessione": "inventato:scrittura"}, {"concessione": "archive"},
    {"concessione": "archive:domande"}, {"concessione": "nb1777:"}, {"servizio": "archive"},
    {"concessione": "nb1777:scrittura", "client_id": "di-archivio"},
    {"concessione": "archive:lettura", "client_id": "di-archivio"}])
def test_autorizza_senza_un_servizio_vero_o_verso_un_altro_non_emette_il_codice(gw, monkeypatch, campi):
    risposta = _post(monkeypatch, **campi)
    assert risposta.status_code == 200 and oauth._codes == {}
    assert [e["event"] for e in gw.eventi] == ["oauth_consent_servizio"]


# ───── i connettori di prima ─────

def _storia(gw, *righe: tuple[str, str]) -> None:
    testo = "".join(json.dumps({"ts": "x", "event": "proxy_request", "service": s, "client_id": c,
                                "status": 200}) + "\n" for c, s in righe)
    (gw.dir / "audit.log").write_text(testo + "riga rotta {\n" + json.dumps(
        {"event": "proxy_auth_fail", "service": "nb1777", "client_id": "uno"}) + "\n")


def test_chi_ha_chiamato_un_servizio_solo_resta_collegato_a_quello_gli_altri_no(gw):
    oauth._clients.update({
        "uno": {"redirect_uris": [CB]}, "due": {"redirect_uris": [CB]},
        "mai": {"redirect_uris": [CB]}, "sparito": {"redirect_uris": [CB]},
        "pendente": {"redirect_uris": [CB], "pendente": True}})
    _storia(gw, ("uno", "nb1777"), ("uno", "nb1777"), ("due", "archive"), ("due", "nb1777"),
            ("sparito", "tolto"), ("pendente", "archive"), ("di-archivio", "nb1777"))
    assert oauth._lega_dalla_storia() == {"legati": 1, "da_ricollegare": 4}   # due, mai, sparito, nuovo
    assert (oauth._clients["uno"]["servizio"], oauth._clients["uno"]["legato_come"]) == ("nb1777", "storia")
    for cid in ("due", "mai", "sparito", "pendente", "nuovo"):
        assert "servizio" not in oauth._clients[cid], cid
    assert oauth._clients["di-archivio"]["servizio"] == "archive"     # chi è già legato non si tocca
    assert json.loads((gw.dir / "oauth_clients.json").read_text())["uno"]["servizio"] == "nb1777"
    assert json.loads((gw.dir / "oauth_legami.json").read_text())["legati"] == 1
    assert _chiama("uno", "nb1777")[0] is None and _chiama("mai", "archive")[0].status_code == 404


def test_ogni_connettore_legato_dalla_storia_lascia_la_sua_riga(gw):
    oauth._clients.update({"uno": {"redirect_uris": [CB]}, "tre": {"redirect_uris": [CB]}})
    _storia(gw, ("uno", "nb1777"), ("tre", "archive"))
    oauth._lega_dalla_storia()
    righe = {(e["client_id"], e["service"], e["come"]) for e in gw.eventi if e["event"] == "oauth_client_legato"}
    assert righe == {("uno", "nb1777", "storia"), ("tre", "archive", "storia")}


def test_all_avvio_un_guasto_non_previsto_non_ferma_il_gateway_e_lo_dice(gw, monkeypatch):
    def _rotto():
        raise RuntimeError("non previsto")
    monkeypatch.setattr(oauth, "_lega_dalla_storia", _rotto)
    oauth.all_avvio()
    assert gw.eventi == [{"event": "oauth_legami_storia_illeggibile", "error": "RuntimeError"}]


def test_importare_il_modulo_non_fa_il_passaggio():
    """Sta in `all_avvio`, chiamato da `build_app`: all'import non si legge l'audit e non si scrive."""
    import ast
    import pathlib
    albero = ast.parse(pathlib.Path(oauth.__file__).read_text(encoding="utf-8"))
    chiamate = [n.value.func.id for n in albero.body
                if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call)
                and isinstance(n.value.func, ast.Name)]
    assert "_lega_dalla_storia" not in chiamate and "all_avvio" not in chiamate
    principale = pathlib.Path(oauth.__file__).with_name("__main__.py").read_text(encoding="utf-8")
    assert "oauth.all_avvio()" in principale


# ───── un connettore «da ricollegare» ─────

def _rinnovo(client_id: str, jti: str = "j1"):
    refresh = jwt_helpers.issue(typ="refresh", sub=PROPRIETARIO, aud=client_id, ttl=600,
                                extra={"jti": jti, "fam": "famiglia-1"})
    return oauth._grant_refresh({"grant_type": "refresh_token", "refresh_token": refresh,
                                 "client_id": client_id})


@pytest.fixture
def rinnovi(gw, monkeypatch):
    avvisi: list = []
    monkeypatch.setattr(oauth, "_revoked_refresh", set())
    monkeypatch.setattr(oauth, "_famiglie_revocate", set())
    monkeypatch.setattr(oauth, "_refresh_non_prima_di", 0.0)
    monkeypatch.setattr(oauth, "_save_revoked", lambda: True)
    monkeypatch.setattr(oauth.notifiche, "accoda", lambda *a, **k: avvisi.append(a))
    return avvisi


def test_il_rinnovo_di_un_connettore_senza_servizio_chiede_di_riautorizzare_senza_allarme(gw, rinnovi):
    for _ in range(2):                                   # anche ripresentato: non è un riuso
        risposta = _rinnovo("nuovo")
        assert risposta.status_code == 400
        assert json.loads(risposta.body) == {"error": "invalid_grant", "reason": "service"}
    assert oauth._revoked_refresh == set() and oauth._famiglie_revocate == set() and rinnovi == []
    assert {e["event"] for e in gw.eventi} == {"oauth_refresh_senza_servizio"}
    assert _rinnovo("di-archivio").status_code == 200    # chi è legato rinnova come prima


def test_un_refresh_gia_ruotato_resta_un_segnale_di_riuso_anche_senza_servizio(gw, rinnovi):
    """Il controllo «senza servizio» sta dopo quelli sul riuso: per un connettore rimasto fuori,
    un refresh già usato ripresentato chiude la famiglia e avvisa, come per gli altri."""
    oauth._revoked_refresh.add("gia-usato")
    risposta = _rinnovo("nuovo", jti="gia-usato")
    assert json.loads(risposta.body) == {"error": "invalid_grant", "reason": "revoked"}
    assert "famiglia-1" in oauth._famiglie_revocate and len(rinnovi) == 1
    assert [e["event"] for e in gw.eventi] == ["oauth_refresh_reuse"]


def test_da_ricollegare_al_legame_passando_solo_dal_consenso(gw, rinnovi, monkeypatch):
    """La strada intera di un connettore di prima rimasto fuori: il proxy lo nega, il rinnovo lo
    rimanda all'autorizzazione, il proprietario sceglie il servizio, lo scambio lo lega."""
    assert _chiama("nuovo", "nb1777")[0].status_code == 404
    assert _rinnovo("nuovo").status_code == 400
    risposta = _post(monkeypatch, concessione="nb1777:domande")
    assert risposta.status_code == 302 and "servizio" not in oauth._clients["nuovo"]
    codice = risposta.headers["location"].split("code=")[1].split("&")[0]
    scambio = oauth._grant_code({"grant_type": "authorization_code", "code": codice,
                                 "client_id": "nuovo", "redirect_uri": CB, "code_verifier": VERIFIER})
    assert scambio.status_code == 200
    assert (oauth._clients["nuovo"]["servizio"], oauth._clients["nuovo"]["permesso"],
            oauth._clients["nuovo"]["legato_come"]) == ("nb1777", "domande", "consenso")
    gettoni = json.loads(scambio.body)
    richiesta = SimpleNamespace(headers={"authorization": f"Bearer {gettoni['access_token']}"})
    assert proxy._ammetti(richiesta, proxy.get_settings(), SEGRETO, "nb1777", "mcp")[0] is None
    assert proxy._ammetti(richiesta, proxy.get_settings(), SEGRETO, "archive", "mcp")[0].status_code == 404
    nuovo = oauth._grant_refresh({"grant_type": "refresh_token", "client_id": "nuovo",
                                  "refresh_token": gettoni["refresh_token"]})
    assert nuovo.status_code == 200


def test_il_passaggio_si_fa_una_volta_sola(gw):
    oauth._clients["uno"] = {"redirect_uris": [CB]}
    _storia(gw)
    assert oauth._lega_dalla_storia() == {"legati": 0, "da_ricollegare": 2}
    _storia(gw, ("uno", "archive"))             # una storia scritta DOPO non lega più nessuno
    assert oauth._lega_dalla_storia() is None and "servizio" not in oauth._clients["uno"]


def test_se_l_audit_non_si_legge_non_si_decide_niente_e_si_riprova(gw):
    oauth._clients["uno"] = {"redirect_uris": [CB]}
    (gw.dir / "audit.log").mkdir()              # c'è, ma non è un file leggibile
    assert oauth._lega_dalla_storia() is None
    assert not (gw.dir / "oauth_legami.json").exists() and "servizio" not in oauth._clients["uno"]
    (gw.dir / "audit.log").rmdir()
    _storia(gw, ("uno", "archive"))
    assert oauth._lega_dalla_storia() == {"legati": 1, "da_ricollegare": 1}


def test_se_le_schede_non_si_salvano_il_passaggio_non_e_dichiarato_fatto(gw, monkeypatch):
    oauth._clients["uno"] = {"redirect_uris": [CB]}
    _storia(gw, ("uno", "archive"))
    monkeypatch.setattr(oauth, "_save_clients", lambda: False)
    oauth._lega_dalla_storia()
    assert oauth._clients["uno"]["servizio"] == "archive"       # in memoria il legame c'è
    assert not (gw.dir / "oauth_legami.json").exists()          # ma al prossimo avvio si rifà


def test_senza_audit_un_installazione_nuova_segna_il_passaggio_come_fatto(gw):
    oauth._clients.clear()
    assert oauth._lega_dalla_storia() == {"legati": 0, "da_ricollegare": 0}
    assert (gw.dir / "oauth_legami.json").exists()


def test_il_pannello_riceve_servizio_e_modo_di_ogni_connettore(gw):
    oauth._clients["orfano"] = {"redirect_uris": [CB], "servizio": "tolto", "permesso": "scrittura",
                                "legato_come": "storia"}
    per_id = {c["client_id"]: c for c in oauth.elenco_connettori()}
    assert (per_id["di-archivio"]["servizio"], per_id["di-archivio"]["legato_come"],
            per_id["di-archivio"]["servizio_esiste"]) == ("archive", "consenso", True)
    assert per_id["nuovo"]["servizio"] == "" and per_id["orfano"]["servizio_esiste"] is False
    negato = _chiama("orfano", "tolto")[0]                       # un servizio tolto non è instradato
    assert negato.status_code == 404 and json.loads(negato.body)["error"] == "unknown_service"


# ───── una registrazione mai autorizzata scade DAVVERO dopo 24 ore ─────

def _get(monkeypatch, client_id):
    monkeypatch.setattr(admin, "verify_admin_cookie", lambda _r: PROPRIETARIO)
    richiesta = SimpleNamespace(method="GET", query_params=_params(client_id), cookies={},
                                url=BASE + "/authorize")
    return asyncio.run(oauth.authorize(richiesta))


def test_una_registrazione_mai_autorizzata_e_vecchia_non_si_autorizza_piu(gw, monkeypatch):
    """Rilievo di un lettore esterno (04/12/2026): i pendenti si toglievano solo all'arrivo di
    una registrazione NUOVA. Senza altre registrazioni un link di consenso preparato mesi prima
    funzionava ancora. Qui non si registra nessun altro."""
    oauth._clients["vecchio"] = {"redirect_uris": [CB], "client_name": "v", "pendente": True,
                                 "registered_at": int(time.time()) - oauth._PENDENTE_TTL_S - 60}
    risposta = _get(monkeypatch, "vecchio")
    assert risposta.status_code == 400 and json.loads(risposta.body) == {"error": "invalid_client"}
    assert "vecchio" not in oauth._clients
    assert "vecchio" not in json.loads((gw.dir / "oauth_clients.json").read_text())
    assert [e["event"] for e in gw.eventi] == ["oauth_register_scaduta"]


def test_anche_il_post_del_consenso_rifiuta_una_registrazione_scaduta(gw, monkeypatch):
    oauth._clients["nuovo"].update(pendente=True, registered_at=int(time.time()) - oauth._PENDENTE_TTL_S - 60)
    risposta = _post(monkeypatch, concessione="archive:lettura")
    assert risposta.status_code == 400 and oauth._codes == {} and "nuovo" not in oauth._clients


def test_una_registrazione_recente_o_gia_autorizzata_non_scade(gw, monkeypatch):
    oauth._clients["fresco"] = {"redirect_uris": [CB], "client_name": "f", "pendente": True,
                                "registered_at": int(time.time()) - oauth._PENDENTE_TTL_S + 600}
    oauth._clients["di-prima"] = {"redirect_uris": [CB], "client_name": "p", "registered_at": 1}
    assert _get(monkeypatch, "fresco").status_code == 200
    assert _get(monkeypatch, "di-prima").status_code == 200      # senza `pendente` non scade
    assert _get(monkeypatch, "di-archivio").status_code == 200
