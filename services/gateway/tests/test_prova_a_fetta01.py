"""Le cure nate dalla prima fetta della revisione col catalogo (gateway: audit, limitatore,
notifiche, impostazioni). Solo libreria standard: nessuna app in piedi."""
from __future__ import annotations

import ast
import importlib.util
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

RADICE = Path(__file__).resolve().parents[1]


def _carica(nome: str):
    """Il modulo VERO, letto dal suo file con un nome suo: altri test di questa cartella mettono
    in `sys.modules` dei finti `app.audit` e `app.ratelimit`, e un `from app import …` qui
    prenderebbe quelli."""
    spec = importlib.util.spec_from_file_location(f"_fetta01_{nome}", RADICE / "app" / f"{nome}.py")
    modulo = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = modulo
    spec.loader.exec_module(modulo)
    return modulo


audit = _carica("audit")
ratelimit = _carica("ratelimit")


def _su(monkeypatch, tmp_path, giorni=90):
    f = tmp_path / "audit.jsonl"
    monkeypatch.setattr(audit, "_settings", lambda: SimpleNamespace(
        audit_log_path=str(f), audit_retention_days=giorni))
    monkeypatch.setattr(audit, "_finestra_anonimi", {})
    # Il modulo qui è caricato fuori dal pacchetto: `_redigi` chiede `logredact` al pacchetto e da
    # solo non lo trova, `audit()` inghiotte l'errore e non scrive. Passava solo nella suite intera,
    # dove altre prove hanno già messo in memoria dei moduli col nome giusto (20/12/2026: il file
    # lanciato da solo dava un rosso anche su main). Qui si provano il freno e la potatura, non la
    # redazione, che ha le sue prove.
    monkeypatch.setattr(audit, "_redigi", lambda evento: dict(evento))
    return f


def test_la_lettura_dice_quante_righe_ha_scartato(monkeypatch, tmp_path):
    f = _su(monkeypatch, tmp_path)
    f.write_text('{"ts":"a","event":"x"}\nnon json\n[1,2]\n{"ts":"b","event":"y"}\n')
    eventi, stato = audit.leggi_recenti(50)
    assert [e["event"] for e in eventi] == ["x", "y"]
    assert stato == {"scartate": 2, "illeggibile": ""}
    assert audit.read_recent(50) == eventi


def test_un_file_assente_non_e_un_file_illeggibile(monkeypatch, tmp_path):
    f = _su(monkeypatch, tmp_path)
    assert audit.leggi_recenti(10) == ([], {"scartate": 0, "illeggibile": ""})
    f.mkdir()                                    # c'è, ma non si legge come file
    eventi, stato = audit.leggi_recenti(10)
    assert eventi == [] and stato["illeggibile"]


def test_senza_retention_il_tetto_di_dimensione_vale_lo_stesso(monkeypatch, tmp_path):
    f = _su(monkeypatch, tmp_path, giorni=0)
    monkeypatch.setattr(audit, "_MAX_BYTES", 2000)
    riga = json.dumps({"ts": "2026-01-01T00:00:00+00:00", "event": "x", "path": "p" * 60}) + "\n"
    f.write_text(riga * 100)
    audit._prune(f, 0)
    assert f.stat().st_size <= 2000
    assert json.loads(f.read_text().splitlines()[0])["event"] == "audit_trimmed"


def test_la_potatura_conta_le_righe_illeggibili(monkeypatch, tmp_path):
    f = _su(monkeypatch, tmp_path)
    f.write_text('rotta\n{"ts":"9999-01-01T00:00:00+00:00","event":"x"}\n"stringa"\n')
    audit._prune(f, 90)
    righe = [json.loads(r) for r in f.read_text().splitlines()]
    assert righe[0]["event"] == "x"
    assert righe[1]["event"] == "audit_trimmed" and righe[1]["dropped"] == 2


def test_i_dinieghi_delle_rotte_interne_hanno_il_freno(monkeypatch, tmp_path):
    f = _su(monkeypatch, tmp_path)
    for evento in ("archive_desc_denied", "archive_ruolo_denied", "notifiche_denied",
                   "oauth_refresh_revoked_client"):
        assert evento in audit._ANONIMI
    for _ in range(audit._ANONIMI_AL_MINUTO + 40):
        audit.audit({"event": "notifiche_denied", "reason": "not_internal"})
    assert len(f.read_text().splitlines()) == audit._ANONIMI_AL_MINUTO


# H118 (20/12/2026): l'elenco degli eventi anonimi era scritto a mano, e chi aggiungeva un rifiuto
# anonimo doveva ricordarsi di aggiornarlo: otto eventi del login, della Mini App, della
# registrazione aperta e dei link firmati erano rimasti fuori. Ora ogni evento di audit del gateway
# deve stare O in `audit._ANONIMI` (frenato) O qui sotto (vuole credenziali, o lo scrive il gateway
# da sé): un evento nuovo non classificato fa diventare rossa la prova, e chi lo scrive deve scegliere.
# D24 (27/12/2026): «vuole credenziali» non bastava. Un connettore autorizzato le ha, e può ripetere certe righe quante
# volte vuole fino a spingere fuori le altre. Quindi la domanda è CHI PUÒ RIPETERLO: un anonimo (`audit._ANONIMI`), un
# connettore col suo gettone (`audit.TRAFFICO`), o solo chi sta in uno degli elenchi qui sotto, che sono la «storia».
DEL_PROPRIETARIO = {
    # dopo la password giusta, e al più dieci all'ora (tests_runtime/test_sola_password_e_registro.py)
    "conferma_chiesta",
    # dopo il gettone della Mini App
    "conferma_firma_no", "conferma_risposta",
    # dopo il cookie del pannello (e il CSRF)
    "admin_archive_accodato", "admin_archive_delete", "admin_archive_delete_err",
    "admin_archive_ingest", "admin_archive_ingest_err", "admin_archive_upload_rifiutato_dichiarato",
    "admin_archive_upload_rifiutato_spazio", "admin_csrf_fail", "admin_login_ok", "admin_logout",
    "admin_nlm_artifact", "admin_nlm_artifact_err", "admin_nlm_upload", "admin_nlm_upload_err",
    "admin_revoked_unreadable", "admin_sessions_closed", "admin_update_check",
    "admin_update_check_err", "admin_update_check_incomplete", "admin_update_rejected",
    "conferma_cambiata", "admin_update_requested", "onboarding_pending_expire_err", "onboarding_pending_expired",
    "onboarding_pending_saved", "onboarding_pending_rifiutato", "onboarding_pending_scartati",
    "onboarding_pending_write_err", "temi_marchio", "temi_marchio_err", "oauth_authorize_richiesta",
    "oauth_client_revoked", "oauth_code_issued", "oauth_consent_csrf_fail", "oauth_consent_denied",
    "oauth_consent_servizio", "oauth_consent_unconfirmed",
    # dopo un gettone della Mini App, o l'initData del proprietario
    "miniapp_archive_delete", "miniapp_archive_delete_err", "miniapp_ask", "miniapp_auth_ok",
    "miniapp_secret_revealed", "miniapp_update_requested", "secrets_posticipa",
}
UNA_VOLTA_PER_CONSENSO = {"oauth_client_legato"}
DEL_GATEWAY = {      # avvio, potatura, il freno stesso, un file di stato che non si legge o non si scrive
    "audit_segreto_tolto", "audit_suppressed", "audit_trimmed", "audit_write_recovered",
    "oauth_legami_dalla_storia", "oauth_legami_storia_illeggibile", "oauth_state_unreadable",
    "oauth_revoked_persist_error", "notifiche_persist_error", "notifiche_unreadable",
}
ELENCHI = (audit._ANONIMI, audit.TRAFFICO, DEL_PROPRIETARIO, UNA_VOLTA_PER_CONSENSO, DEL_GATEWAY)
# eventi il cui nome passa in una variabile: il grep qui sotto non li vede, li si nomina
# (quelli della guardia interna no: li trova `_eventi_nel_codice`, e una rotta nuova non le sfugge)
INDIRETTI = {"oauth_clients_persist_error", "oauth_revoked_persist_error",
             "proxy_permesso_negato", "proxy_servizio_negato"}


def _eventi_nel_codice() -> tuple[set[str], str]:
    """I nomi scritti come `"event": "nome"`, con apici singoli o doppi e qualunque spazio, in ogni
    file di app/ (anche nelle sottocartelle, se un giorno ce ne saranno)."""
    import re
    testo = "".join(f.read_text(encoding="utf-8") for f in sorted((RADICE / "app").rglob("*.py")))
    diretti = set(re.findall(r"""["']event["']\s*:\s*["']([a-z0-9_]+)["']""", testo))
    # il nome dell'evento passato alla guardia delle rotte interne: lo provoca chiunque bussi
    guardia = set(re.findall(r"""_guardia_interna\(\s*request,\s*["']([a-z0-9_]+)["']""", testo))
    assert len(guardia) >= 5, "il grep non trova più le chiamate alla guardia interna"
    return diretti | guardia, testo


def test_ogni_evento_di_audit_del_gateway_e_classificato():
    """Ogni evento sta in esattamente un elenco. Per uno nuovo la domanda è: chi lo può far scrivere quante volte vuole?
    Chi ha solo la password, con la conferma su Telegram accesa, conta come un anonimo."""
    trovati, testo = _eventi_nel_codice()
    assert len(trovati) >= 70, "il grep non trova più gli eventi: è cambiata la forma di audit(...)"
    for nome in INDIRETTI:
        assert f'"{nome}"' in testo, f"{nome} non c'è più nel codice: toglilo dagli elenchi"
    tutti = trovati | INDIRETTI
    senza_casa = sorted(tutti - set().union(*ELENCHI))
    assert not senza_casa, ("eventi di audit non classificati: chi li può ripetere a volontà? Un anonimo -> "
                            "audit._ANONIMI, un connettore col suo gettone -> audit.TRAFFICO, altrimenti un elenco "
                            "della storia qui sopra: " + ", ".join(senza_casa))
    doppi = sorted(e for e in tutti if sum(e in elenco for elenco in ELENCHI) > 1)
    assert not doppi, f"eventi in due elenchi: {doppi}"
    morti = sorted(set().union(*ELENCHI) - tutti)
    assert not morti, f"eventi negli elenchi che il codice non scrive più: {morti}"


def test_gli_eventi_che_provoca_un_anonimo_sono_frenati():
    """Quelli che la classificazione del 20/12/2026 ha trovato anonimi, uno per uno (H118)."""
    attesi = {"proxy_secret_mismatch", "proxy_internal_blocked", "proxy_unknown_service",
              "proxy_auth_fail", "archive_desc_denied", "archive_ruolo_denied",
              "notifiche_denied", "oauth_refresh_revoked_client", "admin_login_fail",
              "admin_login_locked", "miniapp_auth_fail", "miniapp_auth_bad_user",
              "miniapp_auth_denied", "miniapp_auth_no_owner", "oauth_register",
              "oauth_register_scaduta", "oauth_refresh_reuse", "oauth_clients_persist_error",
              "link_scarica", "link_carica", "nb1777_inoltro_denied", "admin_login_occupato",
              "conferme_denied", "conferma_troppe", "conferma_senza_telegram", "conferma_codice_no",
              "conferma_chiesta_oltre"}
    assert attesi <= audit._ANONIMI


def test_un_login_fallito_oltre_il_tetto_si_conta_e_non_si_scrive(monkeypatch, tmp_path):
    f = _su(monkeypatch, tmp_path)
    for _ in range(audit._ANONIMI_AL_MINUTO + 25):
        audit.audit({"event": "admin_login_fail", "email_known": False, "ip": "2001:db8::1"})
    assert len(f.read_text().splitlines()) == audit._ANONIMI_AL_MINUTO


def test_il_limitatore_ha_un_tetto_alle_chiavi(monkeypatch):
    monkeypatch.setattr(ratelimit, "MAX_CHIAVI", 5)
    lim = ratelimit.RateLimiter(max_calls=3, window_s=60)
    for i in range(5):
        assert lim.allow(f"2001:db8:{i}::1", 100.0)        # reti /64 diverse: chiavi diverse
    # oltre il tetto un IP nuovo si conta con la sua rete più larga: chi ha riempito l'elenco non chiude fuori gli altri
    assert [lim.allow(f"2001:db8:ffff:{i}::1", 100.0) for i in range(5)] == [True] * 3 + [False] * 2
    assert lim.allow("198.51.100.7", 100.0) and lim.allow("2001:db8:1::1", 100.0)
    for i in range(40):
        lim.allow(f"2001:db8:{i + 100:x}::1", 100.0)
    assert len(lim._hits) == 10 and not lim.allow("203.0.113.1", 100.0)     # pieno anche quello: un IP nuovo si rifiuta
    assert lim.allow("203.0.113.1", 200.0)              # passata la finestra c'è di nuovo posto
    assert list(lim._hits) == ["203.0.113.1"]


def test_ogni_variabile_delle_impostazioni_sta_nel_readme():
    """Una variabile che esiste nel codice e non nella tabella è una configurazione che nessuno
    sa di poter cambiare. I campi `*_file` valgono col loro nome; chi ha solo la variante senza
    `_FILE` come ricaduta per lo sviluppo è coperto dalla riga del file."""
    albero = ast.parse((RADICE / "app" / "settings.py").read_text(encoding="utf-8"))
    classe = next(n for n in ast.walk(albero) if isinstance(n, ast.ClassDef) and n.name == "Settings")
    campi = [n.target.id for n in classe.body
             if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)
             and n.target.id != "model_config"]
    readme = (RADICE / "README.md").read_text(encoding="utf-8")
    nomi = set(re.findall(r"`([A-Z][A-Z0-9_]+)`", readme))
    mancanti = [c.upper() for c in campi
                if c.upper() not in nomi and f"{c.upper()}_FILE" not in nomi]
    assert not mancanti, f"variabili non documentate nel README del gateway: {mancanti}"


def test_il_gateway_non_chiama_telegram():
    """Il gateway non parla con Telegram (non ne monta il token): nel suo codice l'host dell'API
    può comparire solo in un commento o in una docstring, mai in una stringa che si usa."""
    for f in sorted((RADICE / "app").glob("*.py")):
        albero = ast.parse(f.read_text(encoding="utf-8"))
        doc = {id(n.body[0].value) for n in ast.walk(albero)
               if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
               and n.body and isinstance(n.body[0], ast.Expr)
               and isinstance(n.body[0].value, ast.Constant)}
        for n in ast.walk(albero):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in doc:
                assert "api.telegram.org" not in n.value, f"{f.name}:{n.lineno}"
