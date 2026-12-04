"""Tappa 2 del login (04/12/2026): leggere, chiedere, scrivere, coi moduli veri.

Un connettore limitato raggiunge solo l'endpoint MCP del suo servizio, può mandare solo i metodi
e gli strumenti di un elenco chiuso, e all'upstream arriva ciò che il gateway ha LETTO e
riscritto, non i byte ricevuti. Le prove seguono i tre punti di chi ha riletto il disegno:
  1. i due lettori dello stesso corpo (chiavi doppie, riscrittura);
  2. l'elenco chiuso anche per i metodi, non solo per gli strumenti;
  3. nessuna strada sotto il servizio oltre all'endpoint MCP."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from starlette.applications import Starlette
from starlette.routing import Route

from app import audit as audit_mod
from app import jwt_helpers, oauth, permessi, proxy

SEGRETO = "0123456789abcdef" + "fedcba9876543210"          # finto
PROPRIETARIO = "proprietario@example.invalid"
CB = "https://claude.ai/cb"


def _client(servizio, permesso):
    return {"redirect_uris": [CB], "servizio": servizio, "permesso": permesso,
            "legato_come": "consenso", "legato_il": 1}


@pytest.fixture
def banco(tmp_path, monkeypatch):
    impostazioni = SimpleNamespace(
        gateway_public_base="https://gateway.example.invalid",
        gateway_upstreams={"archive": "archive-mcp:8002", "nb1777": "nb1777-mcp:8001"},
        effective_gateway_secret=SEGRETO, oauth_required=True, oauth_allowed_emails=[PROPRIETARIO],
        effective_signing_secret="s" * 48, gateway_concurrency_per_upstream=8,
        audit_log_path=str(tmp_path / "audit.log"))
    for modulo in (oauth, jwt_helpers, proxy):
        monkeypatch.setattr(modulo, "get_settings", lambda: impostazioni)
    eventi: list[dict] = []
    monkeypatch.setattr(oauth, "audit", eventi.append)
    monkeypatch.setattr(proxy, "audit", eventi.append)
    monkeypatch.setattr(proxy, "_negati", {})
    posti = {"presi": 0, "lasciati": 0}

    def _prendi(service, s):
        posti["presi"] += 1
        return True

    def _lascia(service):
        posti["lasciati"] += 1
    monkeypatch.setattr(proxy, "_prendi_posto", _prendi)
    monkeypatch.setattr(proxy, "_lascia_posto", _lascia)
    monkeypatch.setattr(oauth, "_clients", {
        "legge": _client("archive", "lettura"), "scrive": _client("archive", "scrittura"),
        "nb-legge": _client("nb1777", "lettura"), "nb-chiede": _client("nb1777", "domande"),
        "senza": {"redirect_uris": [CB], "servizio": "archive"}})
    arrivati: list[httpx.Request] = []
    vero = httpx.AsyncClient

    class _Corpo(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"jsonrpc":"2.0","id":1,"result":{}}'

    def upstream(req: httpx.Request) -> httpx.Response:
        arrivati.append(req)
        return httpx.Response(200, stream=_Corpo(), headers={"content-type": "application/json"})

    monkeypatch.setattr(proxy.httpx, "AsyncClient",
                        lambda **kw: vero(transport=httpx.MockTransport(upstream), **kw))
    app = Starlette(routes=[Route("/{secret}/{service}/{path:path}", proxy.proxy,
                                  methods=["GET", "POST", "PUT", "DELETE", "PATCH"])])

    def chiama(chi, servizio, corpo=None, *, metodo="POST", percorso="mcp",
               tipo="application/json"):
        gettone = jwt_helpers.issue(typ="access", sub=PROPRIETARIO, aud=chi, ttl=300)
        intestazioni = {"authorization": f"Bearer {gettone}"}
        if tipo:
            intestazioni["content-type"] = tipo
        grezzo = corpo if isinstance(corpo, (bytes, type(None))) else json.dumps(corpo).encode()

        async def _go():
            async with vero(transport=httpx.ASGITransport(app=app), base_url="http://gw") as c:
                return await c.request(metodo, f"/{SEGRETO}/{servizio}/{percorso}",
                                       headers=intestazioni, content=grezzo)
        return asyncio.run(_go())

    return SimpleNamespace(chiama=chiama, arrivati=arrivati, eventi=eventi, dir=tmp_path,
                           posti=posti)


def _strumento(nome, id_=1, **argomenti):
    m = {"jsonrpc": "2.0", "method": "tools/call", "params": {"name": nome, "arguments": argomenti}}
    if id_ is not None:
        m["id"] = id_
    return m


# ───── strumenti ─────

def test_chi_legge_chiama_uno_strumento_che_legge_e_non_uno_che_scrive(banco):
    r = banco.chiama("legge", "archive", _strumento("search", query="x"))
    assert r.status_code == 200 and len(banco.arrivati) == 1
    r = banco.chiama("legge", "archive", _strumento("set_ruolo", id_=7, db="x", ruolo="primario"))
    assert r.status_code == 200 and len(banco.arrivati) == 1            # niente inoltrato
    corpo = r.json()
    assert corpo["id"] == 7 and corpo["error"]["code"] == -32001
    assert "strumento non concesso" in corpo["error"]["message"]
    assert r.headers["content-type"].startswith("application/json")
    (riga,) = [e for e in banco.eventi if e["event"] == "proxy_permesso_negato"]
    assert (riga["reason"], riga["tool"], riga["client_id"]) == ("strumento non concesso", "set_ruolo", "legge")


def test_chi_scrive_chiama_tutto_e_il_suo_corpo_passa_com_e(banco):
    grezzo = b'{ "jsonrpc":"2.0", "id":1, "method":"tools/call", "params":{"name":"set_ruolo"} }'
    assert banco.chiama("scrive", "archive", grezzo).status_code == 200
    assert banco.arrivati[-1].content == grezzo


@pytest.mark.parametrize("chi, strumento, passa", [
    ("nb-legge", "nb_list", True), ("nb-legge", "notebook_query", False),
    ("nb-legge", "nb_delete", False), ("nb-legge", "source_upload_link", False),
    ("nb-chiede", "nb_list", True), ("nb-chiede", "notebook_query", True),
    ("nb-chiede", "notebook_query_esito", True), ("nb-chiede", "nb_delete", False),
    ("nb-chiede", "studio_download", False), ("nb-chiede", "inventato", False),
    ("nb-chiede", "NB_LIST", False), ("nb-chiede", "nb_list ", False),
])
def test_i_tre_livelli_sui_notebook(banco, chi, strumento, passa):
    r = banco.chiama(chi, "nb1777", _strumento(strumento))
    assert r.status_code == 200 and (len(banco.arrivati) == 1) is passa
    assert ("error" in r.json()) is (not passa)


@pytest.mark.parametrize("parametri", [None, [], "search", {}, {"name": None}, {"name": 7},
                                       {"name": ["search"]}, {"nome": "search"}])
def test_uno_strumento_senza_un_nome_che_sia_una_stringa_non_passa(banco, parametri):
    r = banco.chiama("legge", "archive", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                          "params": parametri})
    assert "error" in r.json() and banco.arrivati == []


# ───── metodi ─────

@pytest.mark.parametrize("metodo", sorted(permessi.METODI_CHE_LEGGONO))
def test_i_metodi_dell_elenco_passano(banco, metodo):
    assert banco.chiama("legge", "archive", {"jsonrpc": "2.0", "id": 1, "method": metodo}).status_code == 200
    assert len(banco.arrivati) == 1


@pytest.mark.parametrize("metodo", ["resources/subscribe", "logging/setLevel", "tools/CALL",
                                    "inventato", "", "tools/call​", 7, None, ["tools/list"]])
def test_un_metodo_che_il_gateway_non_conosce_non_passa(banco, metodo):
    r = banco.chiama("legge", "archive", {"jsonrpc": "2.0", "id": 3, "method": metodo})
    assert r.status_code == 200 and r.json()["id"] == 3 and banco.arrivati == []


def test_la_risposta_del_client_a_una_richiesta_del_server_passa(banco):
    assert banco.chiama("legge", "archive", {"jsonrpc": "2.0", "id": 9, "result": {}}).status_code == 200
    assert len(banco.arrivati) == 1


def test_una_notifica_rifiutata_non_ha_risposta(banco):
    r = banco.chiama("legge", "archive", _strumento("set_ruolo", id_=None))
    assert r.status_code == 202 and r.content == b"" and banco.arrivati == []


def test_un_batch_con_una_sola_scrittura_si_rifiuta_tutto_e_ognuno_ha_il_suo_errore(banco):
    batch = [_strumento("search", id_=1), _strumento("set_ruolo", id_=2),
             {"jsonrpc": "2.0", "method": "notifications/initialized"}]
    r = banco.chiama("legge", "archive", batch)
    assert r.status_code == 200 and banco.arrivati == []
    errori = {e["id"]: e["error"]["message"] for e in r.json()}
    assert set(errori) == {1, 2}
    assert "strumento non concesso" in errori[2] and "insieme al resto" in errori[1]


def test_un_batch_di_sole_letture_passa(banco):
    assert banco.chiama("legge", "archive", [_strumento("search", id_=1), _strumento("count", id_=2)]).status_code == 200
    assert len(banco.arrivati) == 1


# ───── i due lettori dello stesso corpo ─────

@pytest.mark.parametrize("grezzo", [
    b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"search","name":"set_ruolo"}}',
    b'{"jsonrpc":"2.0","id":1,"method":"tools/list","method":"tools/call","params":{"name":"set_ruolo"}}',
    b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"set_ruolo"},"params":{"name":"search"}}',
])
def test_un_corpo_con_una_chiave_doppia_si_rifiuta(banco, grezzo):
    r = banco.chiama("legge", "archive", grezzo)
    assert r.status_code == 400 and banco.arrivati == []
    assert [e["reason"] for e in banco.eventi] == ["corpo_non_leggibile"]


@pytest.mark.parametrize("grezzo", [b"", b"non json", b"[]", b"7", b'"tools/call"', b"[1]",
                                    b'[{"method":"tools/list"}, 7]', b"\xff\xfe{}", b"null"])
def test_un_corpo_che_non_e_un_messaggio_si_rifiuta(banco, grezzo):
    assert banco.chiama("legge", "archive", grezzo).status_code == 400 and banco.arrivati == []


@pytest.mark.parametrize("tipo", [None, "text/plain", "application/x-www-form-urlencoded",
                                  "multipart/form-data; boundary=x"])
def test_un_corpo_che_non_si_dichiara_json_si_rifiuta(banco, tipo):
    assert banco.chiama("legge", "archive", _strumento("search"), tipo=tipo).status_code == 400
    assert banco.arrivati == []


def test_all_upstream_arriva_il_corpo_riscritto_dal_gateway_con_la_sua_lunghezza(banco):
    """Spazi, ordine, sequenze di escape: il servizio riceve la forma del gateway, non quella del client."""
    grezzo = (b'\xef\xbb\xbf'[:0] + b'{ "id" : 1,\n "method":"tools/call", "jsonrpc":"2.0",\t'
              b'"params":{"name":"se\\u0061rch","arguments":{"query":"caff\\u00e8"}} }   ')
    assert banco.chiama("legge", "archive", grezzo).status_code == 200
    arrivato = banco.arrivati[-1]
    letto = json.loads(grezzo)
    assert arrivato.content == permessi.riscrivi(letto) != grezzo
    assert json.loads(arrivato.content) == letto and letto["params"]["name"] == "search"
    assert int(arrivato.headers["content-length"]) == len(arrivato.content)


# ───── nessun'altra strada sotto il servizio ─────

@pytest.mark.parametrize("metodo, percorso", [
    ("POST", "altro"), ("POST", "mcp/altro"), ("POST", "carica"), ("GET", "health"),
    ("PUT", "mcp"), ("PATCH", "mcp"), ("POST", "MCP"), ("POST", "mcp%2Faltro")])
def test_un_connettore_limitato_raggiunge_solo_l_endpoint_mcp(banco, metodo, percorso):
    r = banco.chiama("legge", "archive", _strumento("search"), metodo=metodo, percorso=percorso)
    assert r.status_code == 404 and banco.arrivati == []
    assert r.json() == {"error": "not_found", "reason": "permesso_limitato"}


@pytest.mark.parametrize("metodo", ["GET", "DELETE"])
def test_il_flusso_e_la_fine_della_sessione_passano(banco, metodo):
    assert banco.chiama("legge", "archive", None, metodo=metodo, tipo=None).status_code == 200
    assert len(banco.arrivati) == 1


def test_chi_scrive_raggiunge_anche_gli_altri_percorsi(banco):
    assert banco.chiama("scrive", "archive", b"x", metodo="PUT", percorso="altro", tipo="text/plain").status_code == 200


# ───── la scheda ─────

def test_un_servizio_senza_permesso_non_passa_e_il_rinnovo_rimanda_al_consenso(banco, monkeypatch):
    r = banco.chiama("senza", "archive", _strumento("search"))
    assert r.status_code == 404 and r.json()["reason"] == "servizio_non_concesso"
    monkeypatch.setattr(oauth, "_revoked_refresh", set())
    monkeypatch.setattr(oauth, "_refresh_non_prima_di", 0.0)
    refresh = jwt_helpers.issue(typ="refresh", sub=PROPRIETARIO, aud="senza", ttl=600,
                                extra={"jti": "j", "fam": "f"})
    risposta = oauth._grant_refresh({"refresh_token": refresh, "client_id": "senza"})
    assert json.loads(risposta.body) == {"error": "invalid_grant", "reason": "service"}


@pytest.mark.parametrize("permesso", ["", "tutto", "LETTURA", None, 7, "domande"])
def test_un_permesso_che_il_servizio_non_ha_vale_come_nessuno(banco, permesso):
    oauth._clients["legge"]["permesso"] = permesso            # l'archivio non ha «domande»
    assert oauth.permesso_del_client("legge") == ""
    assert banco.chiama("legge", "archive", _strumento("search")).status_code == 404


def test_il_permesso_non_cambia_e_una_scheda_col_solo_servizio_si_completa(banco):
    assert oauth._lega("legge", "archive", "scrittura", "consenso") == "diverso"
    assert oauth._lega("legge", "archive", "lettura", "consenso") == "gia"
    assert oauth._lega("senza", "nb1777", "lettura", "consenso") == "diverso"      # il servizio resta
    assert oauth._lega("senza", "archive", "domande", "consenso") == "non_valido"
    assert oauth._lega("senza", "archive", "lettura", "consenso") == "legato"
    assert oauth._clients["senza"]["permesso"] == "lettura"
    assert oauth._lega("senza", "archive", "scrittura", "consenso") == "diverso"


def test_il_passaggio_scrive_scrittura_a_chi_ha_gia_un_servizio_una_volta_sola(banco):
    oauth._clients["mai"] = {"redirect_uris": [CB]}
    assert oauth._permessi_a_chi_c_e_gia() == 1
    assert oauth._clients["senza"]["permesso"] == "scrittura"
    assert oauth._clients["legge"]["permesso"] == "lettura" and "permesso" not in oauth._clients["mai"]
    assert json.loads((banco.dir / "oauth_clients.json").read_text())["senza"]["permesso"] == "scrittura"
    righe = [e for e in banco.eventi if e["event"] == "oauth_client_legato"]
    assert [(e["client_id"], e["permesso"], e["come"]) for e in righe] == [("senza", "scrittura", "passaggio")]
    oauth._clients["dopo"] = {"redirect_uris": [CB], "servizio": "archive"}
    assert oauth._permessi_a_chi_c_e_gia() is None and "permesso" not in oauth._clients["dopo"]


def test_se_le_schede_non_si_salvano_il_passaggio_dei_permessi_si_rifa(banco, monkeypatch):
    monkeypatch.setattr(oauth, "_save_clients", lambda: False)
    oauth._permessi_a_chi_c_e_gia()
    assert not (banco.dir / "oauth_permessi.json").exists()


def test_le_chiavi_nuove_passano_dall_elenco_ammesso_dell_audit():
    evento = {"event": "proxy_permesso_negato", "service": "archive", "client_id": "c",
              "ripetuti": 0, "reason": "strumento non concesso", "tool": "set_ruolo"}
    assert audit_mod._redigi(evento) == evento
    evento = {"event": "oauth_client_legato", "client_id": "c", "service": "archive",
              "permesso": "lettura", "come": "consenso"}
    assert audit_mod._redigi(evento) == evento


# ───── i posti dell'upstream ─────

def test_un_corpo_con_mezzo_surrogato_non_costa_un_posto(banco):
    """Trovato rileggendo il primo commit: `json.loads` accetta "\\ud800", la riscrittura in
    UTF-8 no, e l'eccezione saliva dopo che il posto dell'upstream era stato preso. Qualche
    richiesta così esauriva i posti del servizio per tutti."""
    grezzo = b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"x":"\\ud800"}}'
    r = banco.chiama("legge", "archive", grezzo)
    assert r.status_code == 200 and banco.posti["presi"] == banco.posti["lasciati"] == 1
    assert b'"\\ud800"' in banco.arrivati[-1].content          # passa, scritto com'era: in ASCII


@pytest.mark.parametrize("grezzo", [b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"x":NaN}}',
                                    b'{"jsonrpc":"2.0","id":1,"method":"ping","params":[Infinity]}'])
def test_nan_e_infinito_non_sono_json_e_non_passano(banco, grezzo):
    assert banco.chiama("legge", "archive", grezzo).status_code == 400 and banco.arrivati == []
    assert banco.posti["presi"] == banco.posti["lasciati"]


def test_un_errore_imprevisto_nel_giudizio_lascia_comunque_il_posto(banco, monkeypatch):
    def _rotto(*a, **k):
        raise RuntimeError("non previsto")
    monkeypatch.setattr(proxy, "_giudica", _rotto)
    with pytest.raises(RuntimeError):
        banco.chiama("legge", "archive", _strumento("search"))
    assert banco.posti["presi"] == banco.posti["lasciati"] == 1


@pytest.mark.parametrize("esito", ["passa", "rifiutato", "non_leggibile"])
def test_ogni_uscita_lascia_il_posto(banco, esito):
    corpo = {"passa": _strumento("search"), "rifiutato": _strumento("set_ruolo"),
             "non_leggibile": b"{"}[esito]
    banco.chiama("legge", "archive", corpo)
    assert banco.posti["presi"] == banco.posti["lasciati"] == 1


# ───── che cosa arriva all'upstream oltre al corpo ─────

def test_il_tipo_del_corpo_inoltrato_e_quello_del_gateway_non_quello_del_client(banco):
    """Il corpo riscritto è sempre UTF-8: se restasse l'intestazione del client (`charset=utf-16`),
    il servizio leggerebbe byte UTF-8 come UTF-16. Di nuovo due lettori."""
    testo = json.dumps(_strumento("search", query="caffè"))
    r = banco.chiama("legge", "archive", testo.encode("utf-16"), tipo="application/json; charset=utf-16")
    assert r.status_code == 200
    arrivato = banco.arrivati[-1]
    assert arrivato.headers["content-type"] == "application/json"
    assert json.loads(arrivato.content.decode("ascii")) == json.loads(testo)
    assert "content-encoding" not in arrivato.headers


# ───── il nome dello strumento nell'audit ─────

def test_un_nome_inventato_non_entra_nell_audit_e_non_moltiplica_le_righe(banco):
    """Il nome lo sceglie il client: nel registro va solo se è uno strumento che il servizio ha
    davvero. Cambiando nome a ogni chiamata la riga «una ogni dieci minuti» non scattava mai."""
    for i in range(5):
        banco.chiama("legge", "archive", _strumento(f"inventato-{i}-" + SEGRETO))
    righe = [e for e in banco.eventi if e["event"] == "proxy_permesso_negato"]
    assert len(righe) == 1 and righe[0]["tool"] == "sconosciuto"
    assert SEGRETO not in json.dumps(banco.eventi)
    banco.chiama("nb-legge", "nb1777", _strumento("nb_delete"))
    assert banco.eventi[-1]["tool"] == "nb_delete"               # uno vero si scrive
