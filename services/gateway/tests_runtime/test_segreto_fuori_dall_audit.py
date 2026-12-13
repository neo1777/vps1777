"""Il segreto del gateway non arriva nel registro di audit da nessuna rotta pubblica (13/12/2026).

È la prova che sarebbe stata rossa da ottobre. Monta le rotte VERE del gateway con le
impostazioni VERE (lette dall'ambiente) e l'audit VERO su un file temporaneo, poi manda da
anonimo il segreto in ogni posto dove un client può scriverlo: primo, secondo e ultimo pezzo
del percorso, la query, `resource`, `scope`, `state`, `client_id`, il nome di un link. Dopo
ogni richiesta rilegge il file intero.

Il caso da cui è nata: un client che collega un connettore chiede il documento di scoperta
sotto il percorso del connettore, `/.well-known/oauth-protected-resource/<segreto>/<servizio>/mcp`.
"""
from __future__ import annotations

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app import audit as audit_mod
from app import settings as settings_mod

BASE = "https://gateway.example.invalid"
SEGRETO = "0123456789abcdef" + "fedcba9876543210"          # finto
GETTONE = "gettone-finto-" + "abcdefghijklmnopqrstuvwxyz012345"   # un segreto che il gateway NON conosce


@pytest.fixture
def banco(tmp_path, monkeypatch):
    registro = tmp_path / "audit.jsonl"
    ambiente = {
        "GATEWAY_PUBLIC_BASE": BASE, "GATEWAY_SECRET": SEGRETO,
        "GATEWAY_UPSTREAMS": "archive=127.0.0.1:9,nb1777=127.0.0.1:9",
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
    from app.routes import routes
    cliente = TestClient(Starlette(routes=routes), raise_server_exceptions=False,
                         follow_redirects=False)
    yield cliente, registro
    settings_mod.get_settings.cache_clear()


def _scritto(registro) -> str:
    return registro.read_text(encoding="utf-8") if registro.exists() else ""


PERCORSI = [
    # il caso vero: la scoperta sotto il percorso del connettore
    f"/.well-known/oauth-protected-resource/{SEGRETO}/archive/mcp",
    f"/.well-known/oauth-protected-resource/{SEGRETO}/nb1777/mcp",
    f"/.well-known/oauth-authorization-server/{SEGRETO}/archive/mcp",
    # il segreto al secondo posto e più in là
    f"/x/{SEGRETO}", f"/x/{SEGRETO}/mcp", f"/x/y/{SEGRETO}", f"/x/y/z/{SEGRETO}/archive/mcp",
    # il segreto al posto giusto, verso un servizio che non c'è e verso un percorso interno
    f"/{SEGRETO}/{SEGRETO}/mcp", f"/{SEGRETO}/inventato/{SEGRETO}",
    f"/{SEGRETO}/archive/internal/{SEGRETO}", f"/x/y/internal/{SEGRETO}",
    # nella query
    f"/x/y?z={SEGRETO}", f"/health?x={SEGRETO}", f"/admin/login?next=/{SEGRETO}/archive/mcp",
    # i link firmati
    f"/scarica/{SEGRETO}", f"/scarica/nome?t={SEGRETO}", f"/carica/{SEGRETO}",
]


@pytest.mark.parametrize("percorso", PERCORSI)
def test_un_get_anonimo_col_segreto_fuori_posto_non_lo_lascia_nell_audit(banco, percorso):
    cliente, registro = banco
    cliente.get(percorso)
    assert SEGRETO not in _scritto(registro)


@pytest.mark.parametrize("percorso", [f"/carica/{SEGRETO}", f"/carica/x/{SEGRETO}",
                                      f"/x/{SEGRETO}/mcp", f"/{SEGRETO}/inventato"])
@pytest.mark.parametrize("metodo", ["post", "put"])
def test_una_scrittura_anonima_col_segreto_nel_percorso_non_lo_lascia_nell_audit(
        banco, percorso, metodo):
    cliente, registro = banco
    getattr(cliente, metodo)(percorso, content=b"x", headers={"x-nome-file": SEGRETO})
    assert SEGRETO not in _scritto(registro)


def test_authorize_con_il_segreto_in_ogni_parametro_non_lo_lascia_nell_audit(banco):
    cliente, registro = banco
    connettore = f"{BASE}/{SEGRETO}/archive/mcp"
    cliente.get("/authorize", params={
        "response_type": "code", "client_id": SEGRETO, "redirect_uri": connettore,
        "code_challenge": SEGRETO, "code_challenge_method": "S256", "state": SEGRETO,
        "scope": connettore, "resource": connettore})
    assert SEGRETO not in _scritto(registro)


@pytest.mark.parametrize("campi", [
    {"grant_type": "refresh_token", "client_id": SEGRETO, "refresh_token": SEGRETO},
    {"grant_type": "authorization_code", "client_id": SEGRETO, "code": SEGRETO,
     "code_verifier": SEGRETO, "redirect_uri": f"{BASE}/{SEGRETO}/archive/mcp",
     "resource": f"{BASE}/{SEGRETO}/archive/mcp"},
])
def test_token_con_il_segreto_in_ogni_campo_non_lo_lascia_nell_audit(banco, campi):
    cliente, registro = banco
    cliente.post("/token", data=campi)
    assert SEGRETO not in _scritto(registro)


def test_register_con_il_segreto_nei_campi_non_lo_lascia_nell_audit(banco):
    cliente, registro = banco
    cliente.post("/register", json={"client_name": SEGRETO,
                                    "redirect_uris": [f"https://claude.ai/{SEGRETO}"]})
    assert SEGRETO not in _scritto(registro)


@pytest.mark.parametrize("percorso", [
    f"/x/{GETTONE}/mcp", f"/{GETTONE}/y", f"/x/y/{GETTONE}", f"/scarica/{GETTONE}",
    f"/carica/{GETTONE}/", f"/{SEGRETO}/{GETTONE}/mcp",
    f"/x/y/internal/{GETTONE}", f"/{SEGRETO}/archive/internal/{GETTONE}",
    f"/x/y/a/../{GETTONE}"])
def test_nemmeno_un_segreto_che_il_gateway_non_conosce_resta_nell_audit(banco, percorso):
    """La redazione generale toglie i segreti NOTI. Il testo di chi chiama non deve entrare
    affatto: un gettone qualunque messo in un percorso rifiutato non si ritrova nel registro."""
    cliente, registro = banco
    cliente.get(percorso)
    assert GETTONE not in _scritto(registro)


def test_il_rifiuto_resta_annotato_con_la_forma_del_percorso(banco):
    """Togliere il testo non deve togliere il fatto: il rifiuto si vede ancora, con quanto basta
    per capire che cosa è arrivato."""
    cliente, registro = banco
    # dal 13/12/2026 il documento di un connettore vero esiste (segreto giusto, servizio vero):
    # il rifiuto resta per tutti gli altri, qui un servizio che non c'è
    cliente.get(f"/.well-known/oauth-protected-resource/{SEGRETO}/inventato/mcp")
    scritto = _scritto(registro)
    assert '"event": "proxy_secret_mismatch"' in scritto and ".well-known" in scritto
    assert SEGRETO not in scritto


def test_il_documento_di_un_connettore_vero_non_lascia_il_segreto_nell_audit(banco):
    cliente, registro = banco
    r = cliente.get(f"/.well-known/oauth-protected-resource/{SEGRETO}/archive/mcp")
    assert r.status_code == 200
    assert SEGRETO not in _scritto(registro)


# ── le rotte prese dalla tabella dell'applicazione, non da un elenco scritto a mano ──────────

def _percorsi_dalla_tabella() -> list[tuple[str, str]]:
    """Per OGNI rotta dichiarata: il suo percorso con il segreto al posto di ogni parametro, e in
    più con un pezzo in coda e una barra finale, mandato con TUTTI i metodi (anche quelli che
    la rotta non ammette: è così che una richiesta cade nel catch-all del proxy)."""
    import re as _re

    from app.routes import routes
    casi = []
    for rotta in routes:
        pieno = _re.sub(r"\{[^}]+\}", SEGRETO, rotta.path)
        for percorso in {pieno, pieno.rstrip("/") + "/" + SEGRETO, pieno.rstrip("/") + "/"}:
            for metodo in ("get", "post", "put", "delete", "patch"):
                casi.append((metodo, percorso))
    return casi


def test_nessuna_rotta_dell_applicazione_lascia_il_segreto_nell_audit(banco):
    cliente, registro = banco
    casi = _percorsi_dalla_tabella()
    assert len(casi) > 300                      # la tabella si è letta davvero
    colpevoli = []
    for metodo, percorso in casi:
        getattr(cliente, metodo)(percorso)
        if SEGRETO in _scritto(registro):
            colpevoli.append(f"{metodo.upper()} {percorso.replace(SEGRETO, '<segreto>')}")
            registro.unlink()
    assert colpevoli == []


def test_la_tabella_ha_ancora_il_catch_all_del_proxy_per_ultimo():
    """Se un giorno il catch-all cambia forma, la prova qui sopra va riletta: lo dice questa."""
    from app.routes import routes
    assert routes[-1].path == "/{secret}/{service}/{path:path}"


# ── i tre fratelli ───────────────────────────────────────────────────────────────────────────

def test_un_client_id_sconosciuto_al_rinnovo_si_annota_per_lunghezza(banco):
    cliente, registro = banco
    cliente.post("/token", data={"grant_type": "refresh_token", "client_id": GETTONE,
                                 "refresh_token": "x"})
    scritto = _scritto(registro)
    assert GETTONE not in scritto and f"<sconosciuto, {len(GETTONE)} caratteri>" in scritto


def test_il_motivo_di_un_gettone_rifiutato_non_porta_il_testo_della_libreria(banco):
    from app import proxy
    for nostro in ["missing_bearer", "owner_not_configured", "subject_not_allowed",
                   "client_revoked"]:
        assert proxy._motivo_del_rifiuto(nostro) == nostro
    assert proxy._motivo_del_rifiuto("Signature has expired") == "gettone_scaduto"
    # l'elenco è CHIUSO: un testo che somiglia ai nostri motivi non passa perché ci somiglia
    for testo in ["Unsupported critical extension: " + GETTONE, "Not enough segments", "",
                  "x" * 41, "Signature verification failed", "somiglia_a_un_motivo_nostro",
                  "abcdefghijklmnopqrstuvwxyz"]:
        assert proxy._motivo_del_rifiuto(testo) == "gettone_non_valido"
    cliente, registro = banco
    risposta = cliente.get(f"/{SEGRETO}/archive/mcp",
                           headers={"authorization": f"Bearer {GETTONE}.{GETTONE}.{GETTONE}"})
    assert risposta.status_code == 401
    scritto = _scritto(registro)
    assert GETTONE not in scritto and '"event": "proxy_auth_fail"' in scritto


def test_se_la_libreria_riporta_un_pezzo_del_gettone_l_audit_non_lo_scrive(banco, monkeypatch):
    """Il testo dell'errore di chi verifica i gettoni può citare un'intestazione del gettone
    prima di averne verificato la firma. Alla risposta torna (è il gettone di chi chiama);
    nell'audit no."""
    from app import proxy
    monkeypatch.setattr(proxy, "_check_bearer",
                        lambda _r: (False, "Unsupported critical extension: " + GETTONE, None))
    cliente, registro = banco
    assert cliente.get(f"/{SEGRETO}/archive/mcp").status_code == 401
    scritto = _scritto(registro)
    assert GETTONE not in scritto and "gettone_non_valido" in scritto


def test_un_servizio_vero_si_annota_col_suo_nome_uno_inventato_per_lunghezza():
    from types import SimpleNamespace

    from app import proxy
    s = SimpleNamespace(gateway_upstreams={"archive": "x"})
    assert proxy._forma_del_servizio(s, "archive") == "archive"
    assert proxy._forma_del_servizio(s, ".well-known") == ".well-known"
    assert proxy._forma_del_servizio(s, GETTONE) == f"<altro, {len(GETTONE)} caratteri>"
    assert proxy._forma_del_percorso("a/b/c") == "<3 pezzi, 5 caratteri>"
    assert proxy._forma_del_percorso("") == "<0 pezzi, 0 caratteri>"


# ── l'avvio ──────────────────────────────────────────────────────────────────────────────────

def test_all_avvio_la_ripulitura_gira_prima_di_chi_legge_e_scrive_il_registro(banco, monkeypatch):
    from app import __main__ as avvio
    from app import oauth
    ordine: list[str] = []
    monkeypatch.setattr(avvio.audit_mod, "ripulisci_dai_segreti", lambda: ordine.append("pulizia") or 0)
    monkeypatch.setattr(oauth, "all_avvio", lambda: ordine.append("storia"))
    avvio.build_app()
    assert ordine == ["pulizia", "storia"]


def test_con_le_impostazioni_vere_la_lista_dei_segreti_non_e_vuota(banco):
    from app import logredact
    valori, corti, mancanti = logredact.segreti_da_redigere(settings_mod.get_settings())
    assert SEGRETO in valori and "s" * 48 in valori and corti == []
    # con le impostazioni VERE ogni nome dell'elenco deve esistere: se una proprietà viene
    # rinominata, il segreto non deve uscire dalla lista senza che questa prova diventi rossa
    assert mancanti == []
    for nome in logredact.SEGRETI_NOTI:
        assert isinstance(getattr(settings_mod.Settings, nome, None), property), nome
    audit_mod.audit({"event": "x"})
    assert audit_mod.audit_health()["redazione"]["accesa"] is True
    assert audit_mod.audit_health()["redazione"]["segreti"] >= 2


def test_il_registro_gia_sporco_si_ripulisce_all_avvio_vero(banco, monkeypatch):
    import json as _json

    from app import __main__ as avvio
    from app import oauth
    _cliente, registro = banco
    registro.write_text(_json.dumps({"ts": "2026-10-03T10:00:00+00:00",
                                     "event": "proxy_secret_mismatch",
                                     "service": "oauth-protected-resource",
                                     "path": f"{SEGRETO}/archive/mcp"}) + "\n", encoding="utf-8")
    monkeypatch.setattr(oauth, "all_avvio", lambda: None)
    avvio.build_app()
    scritto = _scritto(registro)
    assert SEGRETO not in scritto and '"event": "audit_segreto_tolto"' in scritto
