"""
JSONL audit log writer.

Ogni evento è una riga JSON con ts, event, e attributi arbitrari. Append-only.

Due principi, imparati come findings (H17):

1. **Un audit muto è peggio di un audit assente.** Se la scrittura fallisce in
   silenzio, il pannello mostra una lista vuota e nessuno distingue "non è
   successo niente" da "non sto più registrando niente": è l'illusione della
   tracciabilità. Qui un fallimento incrementa un contatore ESPOSTO
   (`audit_health()`), finisce nei log del container, e quando la scrittura
   riparte lascia una riga `audit_write_recovered` nel log stesso.

2. **Non si legge un file dalla testa per mostrarne la coda.** `readlines()[-N:]`
   carica in RAM tutto il file per tenerne 200 righe: su un audit da centinaia di
   MB il pannello se lo porta dietro tutto. Si legge dalla FINE, a blocchi.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from array import array
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger("gateway.audit")


def _settings() -> Any:
    """Accesso LAZY alle settings.

    Importare `.settings` a livello di modulo tira dentro pydantic (dipendenza
    pesante) e lega questo file al pacchetto `app`. Tenendolo lazy, `audit` resta
    importabile stdlib-only — la logica pura (`_tail_lines`, `_prune`) si testa
    senza il gateway, e un test può sostituire questo seam con un finto."""
    from .settings import get_settings
    return get_settings()


def _logredact() -> Any:
    """La regola di redazione è UNA, in `logredact`: qui la si prende, senza copiarla. Doppia
    strada d'import perché questo modulo si prova anche da solo, fuori dal pacchetto `app`."""
    try:
        from . import logredact
    except ImportError:
        import logredact  # type: ignore[no-redef]
    return logredact


# Lo stato della seconda difesa, per chi guarda la salute dell'audit: quanti segreti sta
# togliendo, quali sono troppo corti per essere tolti, e se la lista non si è potuta leggere.
_redazione: dict[str, Any] = {"segreti": 0, "troppo_corti": [], "mancanti": [], "errore": "",
                              "avvisato": False}


def _segreti() -> list[str]:
    """I valori da togliere da ciò che si scrive. Se la lista non si può leggere l'evento si
    scrive lo stesso (l'audit non ferma mai una risposta), ma NON in silenzio: un avviso nei
    registri la prima volta, e lo stato in `audit_health`."""
    try:
        valori, corti, mancanti = _logredact().segreti_da_redigere(_settings())
        errore = ""
    except Exception as exc:  # noqa: BLE001
        valori, corti, mancanti, errore = [], [], [], f"{type(exc).__name__}"
    cambiato = (corti != _redazione["troppo_corti"] or mancanti != _redazione["mancanti"]
                or errore != _redazione["errore"])
    _redazione.update(segreti=len(valori), troppo_corti=corti, mancanti=mancanti, errore=errore)
    if (errore or corti or mancanti) and (cambiato or not _redazione["avvisato"]):
        _redazione["avvisato"] = True
        if errore:
            log.warning("audit: la lista dei segreti da togliere non si legge (%s): "
                        "gli eventi si scrivono SENZA redazione", errore)
        if mancanti:
            log.warning("audit: segreti che le impostazioni non espongono, quindi NON tolti "
                        "da ciò che si scrive: %s", ", ".join(mancanti))
        if corti:
            log.warning("audit: segreti troppo corti per essere tolti da ciò che si scrive "
                        "(meno di %d caratteri): %s", _logredact().LUNGHEZZA_MINIMA,
                        ", ".join(corti))
    return valori


def _senza_segreti(valore: Any, segreti: list[str]) -> Any:
    """Il valore senza i segreti, scendendo dentro liste e dizionari. I tipi che non sono testo
    restano com'erano."""
    if isinstance(valore, str):
        return _logredact().redigi(valore, segreti)
    if isinstance(valore, dict):
        return {k: _senza_segreti(v, segreti) for k, v in valore.items()}
    if isinstance(valore, (list, tuple)):
        return [_senza_segreti(v, segreti) for v in valore]
    return valore

# sopra questa dimensione il log viene POTATO (righe oltre la retention). Il
# controllo è su st_size (economico) → la potatura è rara, non a ogni scrittura.
_PRUNE_SIZE = 5 * 1024 * 1024  # 5 MB

# Dopo una potatura, non si ri-pota finché il file non è ricresciuto di tanto.
# Senza questa isteresi, un log di 5 MB tutto DENTRO la retention (niente da
# potare) fa ripartire una riscrittura completa a OGNI evento: l'audit diventa
# O(dimensione-del-log) per richiesta — un amplificatore, non un registro.
_PRUNE_GROWTH = 1 * 1024 * 1024  # 1 MB
_next_prune_at = _PRUNE_SIZE

# La retention è una promessa sul TEMPO («90 giorni»), e fino alla 0.98.45 la manteneva solo la
# potatura per dimensione: un registro sotto i 5 MB non veniva mai potato e teneva righe di
# qualunque età (rilievo di un lettore esterno, 04/12/2026). Ora l'età si guarda una volta al
# giorno, al primo evento dopo l'avvio e poi ogni 24 ore, qualunque sia la dimensione.
_ETA_OGNI_S = 24 * 3600.0
_prossima_potatura_per_eta = 0.0

# Fra due tentativi di potatura FALLITI passa almeno questo. Una potatura legge il registro
# intero: finché falliva (il provvisorio che non si toglie, il disco pieno) la si ritentava a
# OGNI evento, cioè ogni richiesta pagava una lettura completa di un file che intanto cresce.
# È lo stesso amplificatore che `_PRUNE_GROWTH` toglie quando la potatura riesce. Un minuto:
# un guasto passeggero si cura da solo presto, e uno che dura costa una lettura al minuto.
# L'attesa è una DURATA e si misura con `time.monotonic()`: con l'ora di sistema, una macchina
# partita con l'orologio avanti e poi riportata indietro di ore non poterebbe più per tutto
# quel tempo. (La potatura per età resta sull'ora di sistema: lì un giorno è un giorno.)
_RIPROVA_POTATURA_OGNI_S = 60.0
_riprova_potatura_dopo = 0.0

# ── tetto di DIMENSIONE e freno agli eventi anonimi (giro di revisione del 21/11/2026) ──
# La potatura toglieva solo le righe più vecchie della retention: dentro i 90 giorni il file
# cresceva senza limite, e ogni richiesta anonima con un segreto sbagliato ne scriveva una riga
# (`proxy_secret_mismatch`), senza freno. Una raffica riempiva il volume del gateway; sopra i
# 5 MB ogni megabyte in più faceva riscrivere il file INTERO dentro la richiesta (misurato il
# 21/11/2026 su un file di prova da 42 MB: 618 ms per una potatura, cronometrando `_prune`).
# Tre cure: (1) il file non supera `_MAX_BYTES`: oltre, si tiene la CODA (le righe più nuove) e
# si scrive quante ne sono andate; (2) gli eventi che chiunque può provocare da fuori hanno un
# tetto al minuto, e quelli in più si CONTANO in una riga sola; (3) la potatura si rifà quando
# il file è cresciuto di metà, non di 1 MB: il costo resta ammortizzato.
_MAX_BYTES = 20 * 1024 * 1024
_TIENI_DOPO_TAGLIO = 0.6            # dopo un taglio per dimensione resta il 60% del tetto
# Dentro ci sta ogni evento che si provoca SENZA credenziali valide. I tre `*_denied` sono le rotte
# native `/internal/*` del gateway: Caddy inoltra tutto, quindi da fuori si raggiungono (e cadono
# sull'IP non interno), una riga a richiesta. `oauth_refresh_revoked_client` è `/token` con un
# client_id qualunque. `proxy_upstream_busy` vuole un bearer, ma sotto carico è una riga a rifiuto.
# H118 (20/12/2026): anche il login del pannello (fallito o bloccato), la Mini App rifiutata, la
# registrazione aperta dei client e i link firmati si provocano senza credenziali. Avevano solo un
# freno per indirizzo, e con IPv6 di indirizzi se ne hanno quanti se ne vogliono: una riga a
# richiesta spingeva fuori dal registro (che tiene la coda) le righe vecchie. La Mini App rifiuta
# anche un utente di Telegram qualunque con una firma valida; un gettone di rinnovo revocato si può
# ripresentare per tutta la sua vita. Ogni evento del gateway sta qui o nell'elenco di quelli che
# vogliono credenziali, in tests/test_prova_a_fetta01.py: uno nuovo non classificato è un rosso.
# `proxy_scoperta_servizio` vuole il segreto ma nessun gettone: chi ha l'indirizzo di un connettore
# (lo conosce chiunque l'abbia visto) ne scrive una a richiesta, come `proxy_auth_fail`.
_ANONIMI = frozenset({"proxy_secret_mismatch", "proxy_internal_blocked", "proxy_unknown_service",
                      "proxy_auth_fail", "archive_desc_denied", "archive_ruolo_denied",
                      "notifiche_denied", "oauth_refresh_revoked_client", "proxy_upstream_busy",
                      "admin_login_fail", "admin_login_locked", "miniapp_auth_fail",
                      "miniapp_auth_bad_user", "miniapp_auth_denied", "miniapp_auth_no_owner",
                      "oauth_register", "oauth_register_scaduta", "oauth_refresh_reuse",
                      "oauth_clients_persist_error", "link_scarica", "link_carica",
                      "proxy_scoperta_servizio", "nb1777_inoltro_denied",
                      "admin_login_occupato", "conferme_denied",
                      # con la conferma su Telegram accesa, chi ha solo la password è ancora fuori
                      "conferma_troppe", "conferma_senza_telegram", "conferma_codice_no", "conferma_chiesta_oltre",
                      # non è un anonimo, ma il gettone di chi non è più il proprietario vale ancora un'ora
                      "miniapp_bearer_not_owner"})
# Il TRAFFICO: le righe che un connettore autorizzato può scrivere quante volte vuole, chiamando, rinnovando il gettone,
# facendosi rifiutare o cambiando la descrizione di un archivio. Non hanno il freno al minuto, perché servono a
# ricostruire che cosa ha fatto.
TRAFFICO = frozenset({"proxy_request", "proxy_tool", "proxy_permesso_negato", "proxy_servizio_negato",
                      "oauth_access_issued", "oauth_refresh_rotated", "oauth_refresh_senza_servizio",
                      "oauth_token_altro_servizio", "archive_desc_set", "archive_ruolo_set"})
# Il taglio per dimensione teneva la coda qualunque cosa fosse: un connettore che chiama a lungo, o un anonimo paziente
# (60 righe al minuto per tipo sono circa 15 MB al giorno), spingevano fuori consensi, revoche e accessi (27/12/2026).
# Ora le righe stanno in tre gruppi: `traffico`, `anonimi`, e tutto il resto, la `storia`. Ognuno ha diritto a un terzo
# dello spazio, e ciò che non usa va agli altri: chi scrive tanto toglie posto solo alle righe del suo gruppo.
_GRUPPI = {**dict.fromkeys(_ANONIMI | {"audit_suppressed"}, "anonimi"), **dict.fromkeys(TRAFFICO, "traffico")}
# L'evento si legge dai byte, senza interpretare il JSON: dentro un valore le virgolette sono scritte `\"`, quindi nessun
# testo scelto da chi chiama può far passare una riga per un altro gruppo.
_EVENTO = re.compile(rb'"event": "([A-Za-z0-9_]+)"')
_ANONIMI_AL_MINUTO = 60
# Una finestra PER TIPO di evento: con una sola per tutti, 60 richieste a un indirizzo qualunque
# (un tipo) esaurivano il minuto e nascondevano gli eventi degli altri tipi, per esempio i
# tentativi sul segreto. La chiave è il nome dell'evento; i tipi sono quelli di `_ANONIMI`, pochi.
_finestra_anonimi: dict[str, dict[str, Any]] = {}

# Lettura tail-like: blocchi dalla coda, e un tetto oltre il quale si smette di
# risalire (un file con righe patologicamente lunghe non deve finirci tutto in RAM).
_TAIL_BLOCK = 64 * 1024
_TAIL_MAX_BYTES = 8 * 1024 * 1024
MAX_READ_LIMIT = 1000  # tetto su `limit`: nessun chiamante può farsi dare tutto il file

# Salute del writer — un audit che smette di scrivere deve poterlo DIRE.
_write_failures = 0
_last_error = ""
# La potatura che fallisce: da quando, quante volte, perché. Non è una scrittura fallita (gli
# eventi si scrivono lo stesso) ma è un registro che non viene più potato, e che cresce: va
# detto a chi guarda il pannello, non solo ai registri del contenitore. Si azzera quando riesce.
_potatura: dict[str, Any] = {"fallita_dal": "", "volte": 0, "errore": ""}
_last_failure_ts = ""


def audit_health() -> dict[str, Any]:
    """Stato del writer di audit, per chi lo vuole mostrare o allarmare.

    `write_failures` è il numero di scritture fallite dall'ultimo successo: se è
    > 0, il registro NON è affidabile in questo momento e chi guarda il pannello
    deve saperlo. Vedi la nota nel report: l'aggancio alla UI vive in admin.py.
    """
    return {
        "write_failures": _write_failures,
        "last_error": _last_error,
        "last_failure_ts": _last_failure_ts,
        "healthy": _write_failures == 0,
        # La seconda difesa contro i segreti nel registro. `accesa` dice solo che la lista si
        # legge: con `segreti` a 0 non toglie niente (nessun segreto configurato), e chi la
        # mostra NON deve farne una spunta verde. `mancanti` deve essere vuoto: un nome lì è un
        # segreto che la lista non trova più nelle impostazioni.
        "redazione": {"accesa": not _redazione["errore"], "segreti": _redazione["segreti"],
                      "troppo_corti": list(_redazione["troppo_corti"]),
                      "mancanti": list(_redazione["mancanti"])},
        # `volte` > 0: il registro non viene potato da `fallita_dal` (né per età né per
        # dimensione) e sta crescendo. Si riprova, non più di una volta ogni
        # `_RIPROVA_POTATURA_OGNI_S` secondi: `volte` conta i tentativi, non gli eventi.
        "potatura": dict(_potatura),
    }


def _prune(path: Path, retention_days: int) -> None:
    """Riscrive il log tenendo solo le righe entro `retention_days` (per `ts`
    ISO, confronto lessicografico). Le righe senza ts leggibile si scartano.

    Streaming riga-per-riga su un file temporaneo: memoria costante anche su un
    log grande (prima si faceva `read_text()` dell'intero file).

    Con `retention_days` a 0 (nessuna retention) non si guarda l'età, ma il tetto di DIMENSIONE
    vale lo stesso: prima si usciva subito e il file cresceva senza limite. Le righe che non sono
    JSON si scartano e si CONTANO: una riga `audit_trimmed` dice quante.
    """
    if retention_days <= 0:
        _taglia_alla_coda(path)
        return
    corrotte = 0
    cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).isoformat()
    tmp = path.with_suffix(path.suffix + ".tmp")
    with path.open("r", encoding="utf-8", errors="replace") as src, \
            _apri_chiuso(tmp, "w") as dst:
        for raw in src:
            line = raw.strip()
            if not line:
                continue
            try:
                ts = str(json.loads(line).get("ts", ""))
            except (json.JSONDecodeError, AttributeError):
                corrotte += 1
                continue
            if ts >= cutoff:
                dst.write(line + "\n")
        if corrotte:
            ora = datetime.now(timezone.utc).isoformat(timespec="seconds")
            dst.write(json.dumps({"ts": ora, "event": "audit_trimmed", "dropped": corrotte,
                                  "reason": "righe illeggibili"}, ensure_ascii=False) + "\n")
        _su_disco(dst)
    _taglia_alla_coda(tmp)
    _al_posto_di(tmp, path)  # atomico: un lettore concorrente vede il vecchio o il nuovo


def _apri_chiuso(tmp: Path, modo: str) -> Any:
    """Apre in scrittura un file provvisorio che NASCE a 600. L'audit si riscrive in tre punti
    (potatura per età, taglio per dimensione, ripulitura dai segreti) passando da un provvisorio:
    con un `open` nudo quel file aveva i permessi dell'umask per tutto il tempo della scrittura,
    e dentro c'è il registro intero (indirizzi, email, nomi dei connettori).

    Il file si CREA, sempre: i permessi di `os.open` valgono solo per un file che nasce. Un
    provvisorio rimasto da un'interruzione (magari scritto dalla versione di prima, con
    l'umask) verrebbe riusato coi permessi che aveva; e un collegamento con quel nome
    porterebbe la scrittura altrove. Quindi il resto si toglie (`unlink` toglie il
    collegamento, non ciò a cui punta) e l'apertura è esclusiva: se nel frattempo qualcuno
    rimette un file con quel nome, si solleva invece di scriverci dentro."""
    try:
        tmp.unlink()
    except FileNotFoundError:
        pass
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    return os.fdopen(fd, modo) if "b" in modo else os.fdopen(fd, modo, encoding="utf-8", errors="replace")


def _al_posto_di(tmp: Path, path: Path) -> None:
    """Mette il provvisorio al posto di `path` coi permessi e il proprietario che `path` aveva:
    senza, dopo una potatura l'audit restava coi permessi del provvisorio. La rinomina è
    atomica: chi legge vede il vecchio o il nuovo."""
    import shutil
    # prima il proprietario, poi i permessi: al contrario, per un attimo il provvisorio avrebbe
    # i permessi dell'audit (per esempio la lettura al gruppo) col gruppo di chi scrive
    try:
        st = path.stat()
        os.chown(tmp, st.st_uid, st.st_gid)
    except OSError:
        pass                               # non siamo root: il file è già nostro
    shutil.copymode(path, tmp)
    tmp.replace(path)


def _su_disco(fh: Any) -> None:
    """Porta su disco un file appena scritto, PRIMA che una rinomina lo metta al posto dell'audit.
    La rinomina è atomica per chi legge, non per la corrente: senza fsync, dopo un crash il nome
    dell'audit poteva puntare a un file vuoto o a metà, cioè la storia intera persa in una potatura."""
    fh.flush()
    os.fsync(fh.fileno())


def _evento(riga: bytes) -> str:
    trovato = _EVENTO.search(riga)
    return trovato[1].decode() if trovato else ""


def _gruppo(riga: bytes) -> str:
    return _GRUPPI.get(_evento(riga), "storia")


def _spartisci(pesi: dict[str, int], spazio: int) -> dict[str, int]:
    """Quanto spazio tocca a ogni gruppo: parti uguali, e ciò che un gruppo non riempie va agli altri."""
    quote: dict[str, int] = {}
    for fatti, g in enumerate(sorted(pesi, key=lambda k: pesi[k])):
        quote[g] = min(pesi[g], spazio // (len(pesi) - fatti))
        spazio -= quote[g]
    return quote


def _quali_restano(f: Path, spazio: int) -> tuple[bytearray, dict[str, int]]:
    """(per ogni riga: 1 se resta, 0 se va via; quante ne vanno via per gruppo). Di ogni gruppo restano le più nuove."""
    nomi = ("storia", "anonimi", "traffico")
    lunghe, di_chi = array("q"), bytearray()    # nove byte a riga in memoria, non il testo
    pesi = dict.fromkeys(nomi, 0)
    with f.open("rb") as src:
        for raw in src:
            g = _gruppo(raw)
            pesi[g] += len(raw)
            lunghe.append(len(raw))
            di_chi.append(nomi.index(g))
    quote = _spartisci(pesi, spazio)
    da_togliere = [pesi[g] - quote[g] for g in nomi]
    tolte = dict.fromkeys(nomi, 0)
    restano = bytearray(b"\x01") * len(lunghe)
    for i, (n, chi) in enumerate(zip(lunghe, di_chi, strict=True)):
        if da_togliere[chi] > 0:
            da_togliere[chi] -= n
            tolte[nomi[chi]] += 1
            restano[i] = 0
    return restano, tolte


def _taglia_alla_coda(f: Path) -> None:
    """Se `f` supera `_MAX_BYTES`, tiene le righe più NUOVE di ogni gruppo (`_GRUPPI`) fino a una frazione del
    tetto, e mette in testa una riga che dice quante ne sono state tolte. Un audit che perde
    righe lo deve dire: «non c'è» e «è stato tagliato» sono risposte diverse."""
    if f.stat().st_size <= _MAX_BYTES:
        return
    restano, tolte = _quali_restano(f, int(_MAX_BYTES * _TIENI_DOPO_TAGLIO))
    corto = f.with_suffix(f.suffix + ".coda")
    with f.open("rb") as src, _apri_chiuso(corto, "wb") as dst:
        ora = datetime.now(timezone.utc).isoformat(timespec="seconds")
        dst.write((json.dumps({"ts": ora, "event": "audit_trimmed", "dropped": sum(tolte.values()),
                               "reason": "tetto di dimensione: " + ", ".join(f"{g} {n}" for g, n in tolte.items())},
                              ensure_ascii=False) + "\n").encode("utf-8"))
        for i, raw in enumerate(src):
            if i >= len(restano) or restano[i]:     # una riga arrivata dopo il conto si tiene
                dst.write(raw)
        _su_disco(dst)
    _al_posto_di(corto, f)


def _da_sopprimere(evento: Any, ora: str) -> dict[str, Any] | bool:
    """Per gli eventi che si provocano da fuori senza credenziali: True se questo va saltato;
    un dict (la riga di riepilogo del minuto appena chiuso) se prima va scritto quello."""
    if evento not in _ANONIMI:
        return False
    fin = _finestra_anonimi.setdefault(evento, {"minuto": "", "visti": 0, "soppressi": 0})
    minuto = ora[:16]
    riepilogo: dict[str, Any] | bool = False
    if fin["minuto"] != minuto:
        if fin["soppressi"]:
            riepilogo = {"event": "audit_suppressed", "dropped": fin["soppressi"],
                         "reason": f"oltre {_ANONIMI_AL_MINUTO} eventi {evento} nel minuto {fin['minuto']}"}
        fin.update(minuto=minuto, visti=0, soppressi=0)
    fin["visti"] += 1
    if fin["visti"] > _ANONIMI_AL_MINUTO:
        fin["soppressi"] += 1
        return True
    return riepilogo


# ── ③ Un audit log accetta solo ciò che SA, non tutto ciò che riceve ────────────────
# `audit()` scriveva `{"ts": now, **event}`: qualunque cosa un chiamante mettesse nel dict
# finiva su disco verbatim. Il vettore concreto non è la malizia, è `{"error": str(exc)}` —
# un'eccezione che porta con sé una stringa di connessione, un header Authorization, un
# token in un URL. Basta un `except` che allarga il messaggio e il segreto è nel log.
#
# ⚠️ PERCHÉ UN'ALLOWLIST E NON UN RILEVATORE DI SEGRETI. I pattern esistono già e sono
#   curati: `security/check_no_leaks.py`, SECRET_PATTERNS. Ma il gateway gira in un
#   container il cui Dockerfile copia SOLO `app/` — `security/` non c'è a runtime, e
#   ricopiare quei pattern qui significherebbe due elenchi che divergono, cioè il difetto
#   che quel file esiste per impedire. ⇒ qui non si indovina cosa è segreto: si dichiara
#   cosa è ammesso. Fail-closed, e nessuna fonte duplicata.
#
# 🔑 LIMITE DICHIARATO, perché nessuno lo scambi per una difesa che non è: questo NON
#   rileva segreti. Contiene la SUPERFICIE. Un segreto messo in `error` (chiave ammessa,
#   contenuto libero) passa, troncato a 500 caratteri. Il rilevatore vero resta in CI.
#
# Le chiavi sono estratte con l'AST da tutte le chiamate del repo, non con un grep (il grep si
# ferma a fine riga e sulle chiamate multi-riga ne perdeva): le ricontrolla a ogni corsa
# `test_OGNI_chiave_usata_nel_repo_e_dichiarata`, che è la fonte del loro numero.
_CHIAVI_NOTE = frozenset({
    "by", "client_id", "connector", "db", "email", "email_known", "error", "event",
    "fields", "file", "files", "fmt", "i", "insecure", "ip", "jti", "latest", "len", "method",
    "notebook", "owner_configured", "path", "persisted", "reason", "rows", "running",
    "service", "status", "sub", "target", "user_id",
    # H84: dove va il permesso OAuth (l'host, mai l'URI intero) e quante registrazioni
    # mai autorizzate si sono tolte
    "destinazione", "pendenti_tolti", "redirect_host", "salvata",
    # eliminazione di un DB: se con lui è stato tolto anche l'indice per senso
    "indice_tolto",
    # 04/12/2026: che cosa un client OAuth dichiara oltre a ciò che il gateway legge.
    # `resource` NON è il valore (l'indirizzo di un connettore contiene il segreto del gateway):
    # è la sua FORMA, una di quattro parole decise da oauth._che_cosa_chiede. `scope` è l'elenco
    # dei soli permessi che stanno in un elenco chiuso (`oauth._SCOPE_NOTI`): delle altre parole
    # si scrive QUANTE sono (`scope_altri`) e quante hanno la forma di un indirizzo
    # (`scope_indirizzi`), mai il testo. Niente di ciò che il client scrive entra com'è.
    "resource", "scope", "scope_altri", "scope_indirizzi",
    # 04/12/2026, tappa 1 del login: `come` un connettore è stato legato al suo servizio (una di
    # due parole, `consenso` o `storia`), e dal 23/12 come si è entrati nel pannello (`password`,
    # `telegram`, `codice`) o si è confermato un connettore (`sessione`, `telegram`, `codice`); `ripetuti`, quante chiamate verso un servizio non
    # concesso sono state rifiutate senza scrivere una riga ciascuna.
    "come", "ripetuti",
    # tappa 2: il livello di un connettore sul suo servizio (lettura, domande, scrittura)
    "permesso",
    # scritte dal modulo stesso, non dai chiamanti. `dropped`/`last_error` appartengono al
    # record di recovery, che oggi si scrive DIRETTO (`audit_write_recovered`) e non passa di qui: sono
    # dichiarate perché il giorno che passasse non si rompa in silenzio.
    # ⚠️ qui avevo scritto "audit_write_recovered", che è un VALORE del campo `event`, non
    #    una chiave: un'allowlist di chiavi che contiene un valore non protegge nulla in più
    #    e fa credere il contrario.
    "ts", "dropped", "last_error",
    # 03/08 — `dichiarati_mb`: i MB che il client DICHIARA nel `Content-Length` quando
    # l'upload viene rifiutato prima di leggere il body (admin.py). È la dichiarazione
    # del client, non una misura nostra, e il nome lo dice: un `Content-Length` può
    # mentire, e chi legge l'audit deve poter distinguere «ci ha detto 8 GB» da «ne
    # abbiamo misurati 8». *Sta accanto a `libero_mb`, che invece è misurato da noi —
    # e la differenza fra i due nomi è l'unica cosa che impedisce di confonderli.*
    # 03/08 — `libero_mb`: i MB liberi sul disco quando un upload viene rifiutato per
    # spazio (admin.py). È un numero, non un path e non un identificativo: dice quanto
    # era stretto il disco, che è l'unica cosa utile per capire se il rifiuto era al
    # limite o abissale. **Aggiunta perché il presidio qui sopra mi ha fermata**: il test
    # `test_OGNI_chiave_usata_nel_repo_e_dichiarata` è diventato rosso appena ho scritto
    # la chiave nuova — ed è la ragione per cui quel test esiste.
    "libero_mb", "dichiarati_mb",
    # 09/08 — `name`: l'artefatto NotebookLM chiesto in download
    # (/admin/nlm/artifact/{name}). Serve, perché «chi ha scaricato COSA» è l'unica
    # domanda utile su un endpoint che fa USCIRE dati dal container che tiene i cookie.
    # ⚠️ È il path param GREZZO, non un nome già ripulito — e ci va di proposito: la
    #    normalizzazione (`safe_artifact_name`) avviene DOPO, dentro nb1777-mcp, e un
    #    audit che registrasse il nome ripulito direbbe cosa è stato SERVITO invece di
    #    cosa è stato CHIESTO. Se qualcuno prova `../../etc/passwd`, l'audit deve
    #    contenere quello, non `passwd`. Il valore è comunque troncato da `_redigi`
    #    (_MAX_VALORE), e chi legge i log sa che questa chiave viene da fuori.
    #    *Prima riga scritta qui: «nome già normalizzato da nb1777-mcp» — FALSA sul mio
    #    stesso codice, e in un ledger di sicurezza un commento falso è peggio di
    #    nessun commento: dice al lettore che il valore è ristretto quando non lo è.
    #    Trovata rileggendo dopo il rilievo di abdd732a sulla #130 («viene da FUORI»).*
    # **Aggiunta perché il presidio mi ha fermata**: la CI è diventata rossa appena ho
    # scritto la chiave nuova, esattamente come per `libero_mb` qui sopra. *Due volte lo
    # stesso test ferma due persone diverse allo stesso punto: è quello che deve fare.*
    "name",
    # 07/09 — `ruolo`: il valore scritto in `meta['ruolo']` di un archivio
    # (#278, /internal/archive/ruolo). Va nell'audit per intero e non troncato a
    # un `len`, come si fa per la `description`: lì il valore è testo libero e
    # nel log serve sapere QUANTO, qui è una parola di un vocabolario chiuso e
    # serve sapere QUALE — «chi ha promosso quale DB a primario» è l'unica
    # domanda utile su questo canale, e un conteggio di caratteri non la
    # risponde. **Terza volta che questo presidio ferma qualcuno alla stessa
    # riga** (dopo `libero_mb` e `name`): rosso appena scritta la chiave nuova.
    "ruolo",
    # 05/10 — `tool`, `ms`, `esito` della riga `proxy_tool` (S11, proxy.py). `tool` è
    # `params.name` del JSON-RPC: un nome scelto dal client, non un argomento (gli argomenti
    # non escono mai dal corpo). Dal 06/12/2026 entra passando da
    # `permessi.nome_di_una_chiamata`: uno strumento vero, la forma di un nome, o `sconosciuto`. `ms` è misurato da noi; `esito`
    # è di un vocabolario chiuso (ok, errore_tool, timeout, interrotto, errore_stream, 502; dal
    # 04/12/2026 anche revocato, per un flusso fermato perché il connettore non vale più).
    # Quarta volta che questo presidio ferma qualcuno alla stessa riga.
    "tool", "ms", "esito",
    # 11/10 — P18: `giorni` del posticipo del promemoria dei secret (un intero, 0-30).
    "giorni",
    # 11/10 — P16: `lavoro`, l'id di un file messo in coda da /admin/archive (data e 8
    # caratteri esadecimali, app/coda_ingest.py: nessun dato dell'owner).
    "lavoro",
})
_MAX_VALORE = 500


def _redigi(event: dict[str, Any]) -> dict[str, Any]:
    """Chiavi ignote → il valore non si scrive (la CHIAVE resta, o si nasconde il buco).

    Tenere la chiave e togliere il valore è deliberato: un campo sparito è invisibile a chi
    legge il log, un campo `<non dichiarata>` dice che qualcuno ha provato a scrivere lì.

    Dal 13/12/2026 anche i VALORI delle chiavi note passano da una regola: i segreti che il
    gateway conosce si sostituiscono con `***` (la stessa funzione del filtro dei registri).
    È la SECONDA difesa: la prima è che chi chiama `audit()` non ci metta il testo scelto da
    chi fa la richiesta, ma la sua forma.
    """
    out: dict[str, Any] = {}
    segreti = _segreti()
    for k, v in event.items():
        if k not in _CHIAVI_NOTE:
            out[k] = "<valore non scritto: chiave non dichiarata>"
            continue
        # PRIMA si tolgono i segreti, POI si taglia: al contrario, un segreto a cavallo del
        # taglio resterebbe scritto a metà.
        v = _senza_segreti(v, segreti)
        if isinstance(v, str) and len(v) > _MAX_VALORE:
            out[k] = v[:_MAX_VALORE] + f"…(+{len(v) - _MAX_VALORE} caratteri troncati)"
        else:
            out[k] = v
    return out


def audit(event: dict[str, Any]) -> None:
    """Append evento al log JSONL. Non solleva mai eccezioni — ma non è più MUTO."""
    global _write_failures, _last_error, _last_failure_ts

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        s = _settings()
        path = Path(s.audit_log_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        freno = _da_sopprimere(event.get("event"), now)
        if freno is True:
            return                      # contato: esce nel riepilogo del minuto
        record = {"ts": now, **_redigi(event)}
        # un carattere che UTF-8 non sa scrivere (un surrogato spaiato, che JSON ammette) diventa «?»: prima la
        # scrittura falliva, e l'evento si perdeva. Scritto com'è, farebbe cadere la pagina che lo mostra
        with path.open("a", encoding="utf-8", errors="replace") as fh:
            if isinstance(freno, dict):
                fh.write(json.dumps({"ts": now, **_redigi(freno)}, ensure_ascii=False) + "\n")
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception as exc:  # noqa: BLE001 — mai bloccare la response per un audit fail
        _write_failures += 1
        _last_error = f"{type(exc).__name__}: {exc}"
        _last_failure_ts = now
        # il canale che resta quando il file non è scrivibile: i log del container.
        log.warning("audit: scrittura FALLITA (%d dall'ultimo successo): %s",
                    _write_failures, _last_error)
        return

    # La scrittura è passata. Se veniva da una serie di fallimenti, la serie va
    # dichiarata NEL log — è lì che guarda chi indaga, non nei contatori in RAM.
    if _write_failures:
        dropped, err = _write_failures, _last_error
        _write_failures, _last_error, _last_failure_ts = 0, "", ""
        try:
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(
                    {"ts": now, **_redigi({"event": "audit_write_recovered",
                                           "dropped": dropped, "last_error": err})},
                    ensure_ascii=False) + "\n")
        except OSError as exc:
            log.warning("audit: record di ripristino non scritto: %s", exc)

    _pota_se_serve(path, s.audit_retention_days)


def _pota_se_serve(path: Path, retention_days: int) -> None:
    """Potatura opportunistica, dopo una scrittura riuscita: solo quando il file è grande (raro)
    e ricresciuto dall'ultima volta (vedi `_PRUNE_GROWTH`), oppure una volta al giorno per l'età.
    Se fallisce lo dice (`audit_health`) e aspetta `_RIPROVA_POTATURA_OGNI_S` prima di riprovare."""
    global _next_prune_at, _prossima_potatura_per_eta, _riprova_potatura_dopo
    if time.monotonic() < _riprova_potatura_dopo:
        return          # l'ultimo tentativo è fallito da poco: non si rilegge il registro ora
    adesso = time.time()
    try:
        size = path.stat().st_size
        per_eta = adesso >= _prossima_potatura_per_eta
        if size > _next_prune_at or per_eta:
            _prune(path, retention_days)
            # solo a potatura RIUSCITA: se fallisce (qui sotto lo si scrive nel log) si riprova
            # dopo l'intervallo breve, non fra ventiquattr'ore
            _prossima_potatura_per_eta = adesso + _ETA_OGNI_S
            dopo = path.stat().st_size
            # mai oltre il tetto dichiarato: con un file già grande «dopo + metà» lo superava,
            # e l'audit poteva arrivare a una volta e mezza i 20 MB prima della potatura successiva
            _next_prune_at = min(_MAX_BYTES, max(_PRUNE_SIZE, dopo + max(_PRUNE_GROWTH, dopo // 2)))
            _potatura.update(fallita_dal="", volte=0, errore="")
            # l'attesa non va azzerata: qui si arriva solo quando è già passata, e l'orologio
            # monotòno non torna indietro
    except (OSError, ValueError, TypeError) as exc:
        log.warning("audit: potatura fallita: %s", exc)
        _riprova_potatura_dopo = time.monotonic() + _RIPROVA_POTATURA_OGNI_S
        # Fino al 13/12/2026 restava solo questa riga nei registri del contenitore: una
        # potatura che fallisce a ogni evento era un registro che cresce in silenzio.
        _potatura.update(
            fallita_dal=_potatura["fallita_dal"]
            or datetime.now(timezone.utc).isoformat(timespec="seconds"),
            volte=_potatura["volte"] + 1, errore=f"{type(exc).__name__}: {exc}"[:300])


def ripulisci_dai_segreti() -> int:
    """Ripulisce le righe GIÀ scritte: toglie i segreti che il gateway conosce oggi e le forme
    che la regola riconosce (`?t=`, `/carica/<gettone>`, un JWT). Torna quante righe ha
    cambiato. Si chiama all'avvio, prima di qualunque scrittura.

    Perché esiste (13/12/2026): fino a questa versione il proxy annotava i rifiuti col percorso
    com'era, e il segreto del gateway è finito in chiaro nel registro. Smettere di scriverlo non
    toglie ciò che c'è già.

    Come: ogni riga si legge come JSON e passa dalla STESSA regola di chi scrive (`_senza_segreti`),
    così si trova anche un segreto che JSON ha scritto con una sequenza di escape; una riga che
    non si legge si tratta come testo. Il file si riscrive solo se qualcosa è cambiato, su un
    file accanto (creato già stretto, 600, e poi coi permessi dell'originale), e si sostituisce
    in un colpo. È idempotente. Se il file viene riscritto, una riga con byte che non sono
    UTF-8 esce coi caratteri sostitutivi anche se non conteneva segreti: lo fa già la potatura.

    Che cosa NON fa: non trova un segreto già ruotato (non lo conosce più), e non tocca le copie
    del registro finite nei backup e negli snapshot. Non solleva mai: se fallisce lo dice nei
    registri e l'avvio prosegue."""
    try:
        path = Path(_settings().audit_log_path)
        segreti = _segreti()
        if not segreti or not path.is_file():
            return 0
        red = _logredact().redigi
        cambiate = 0
        tmp = path.with_suffix(path.suffix + ".pulito")
        with path.open("r", encoding="utf-8", errors="replace") as src, \
                _apri_chiuso(tmp, "w") as dst:
            for raw in src:
                riga = raw.rstrip("\n")
                try:
                    evento = json.loads(riga)
                except (json.JSONDecodeError, RecursionError):
                    evento = None
                if isinstance(evento, dict):
                    pulito = _senza_segreti(evento, segreti)
                    diversa = pulito != evento
                    # una riga pulita resta byte per byte com'era
                    nuova = json.dumps(pulito, ensure_ascii=False) if diversa else riga
                else:
                    nuova = red(riga, segreti)
                    diversa = nuova != riga
                cambiate += 1 if diversa else 0
                dst.write(nuova + "\n")
            if cambiate:
                ora = datetime.now(timezone.utc).isoformat(timespec="seconds")
                dst.write(json.dumps({"ts": ora, "event": "audit_segreto_tolto",
                                      "rows": cambiate}, ensure_ascii=False) + "\n")
            _su_disco(dst)
        if not cambiate:
            tmp.unlink()
            return 0
        _al_posto_di(tmp, path)
        log.warning("audit: ripulite %d righe già scritte del registro (segreti noti e forme "
                    "di gettoni)", cambiate)
        return cambiate
    except Exception as exc:  # noqa: BLE001 — la ripulitura non deve mai fermare l'avvio
        log.warning("audit: la ripulitura dai segreti NON è riuscita (%s): le righe già "
                    "scritte restano com'erano", type(exc).__name__)
        try:
            tmp.unlink()                       # type: ignore[possibly-undefined]
        except Exception:  # noqa: BLE001 — il provvisorio può non essere mai nato, e il perché è già nel registro
            pass
        return 0


def _tail_lines(path: Path, limit: int, tieni: Callable[[bytes], bool] | None = None) -> list[str]:
    """Ultime `limit` righe di `path`, risalendo dalla CODA a blocchi. Con `tieni` le altre non contano e non si
    rendono, e si risale quanto serve, fino al registro intero: dopo una raffica ciò che si cerca sta in testa al file.
    Può costare qualche decimo di secondo (in memoria restano solo le righe rese): dal ciclo asincrono, in un thread.

    Altrimenti non legge mai più di `_TAIL_MAX_BYTES`, né più di quanto serva. Un blocco comincia quasi sempre a metà riga: quel
    pezzo si tiene da parte e si completa col blocco prima. Se non lo si legge (il tetto), la riga a metà si scarta.
    """
    gruppi: list[list[bytes]] = []          # un gruppo di righe intere per blocco, dal più nuovo
    trovate = letti = 0
    pezzo = b""
    tetto = _TAIL_MAX_BYTES if tieni is None else _MAX_BYTES
    with path.open("rb") as fh:
        pos = fh.seek(0, os.SEEK_END)
        while pos > 0 and trovate < limit and letti < tetto:
            step = min(_TAIL_BLOCK, pos)
            pos -= step
            fh.seek(pos)
            blocco = fh.read(step) + pezzo
            letti += step
            if pos > 0:
                pezzo, _, blocco = blocco.partition(b"\n")
            righe = [r for r in blocco.split(b"\n") if r and (tieni is None or tieni(r))]
            gruppi.append(righe)
            trovate += len(righe)
    tutte = [r for righe in reversed(gruppi) for r in righe]
    return [r.decode("utf-8", errors="replace") for r in tutte[-limit:]]


def _filtro(gruppo: str, tipo: str) -> Callable[[bytes], bool] | None:
    if tipo:
        return lambda r: (_evento(r) or "?") == tipo         # «?» è il nome che la pagina dà a chi non ne ha
    if gruppo:
        return lambda r: _gruppo(r) == gruppo
    return None


def leggi_recenti(limit: int = 200, *, gruppo: str = "",
                  tipo: str = "") -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Gli ultimi N eventi e COSA non si è potuto leggere: `{"scartate": n, "illeggibile": str}`.

    «Nessun evento» e «il file non si legge» sono risposte diverse, e così «200 eventi» e «200
    eventi più 3 righe rotte»: chi mostra l'audit le deve poter dire (prima le righe corrotte si
    saltavano e un file illeggibile diventava una lista vuota, senza traccia).
    `limit` è clampato a MAX_READ_LIMIT: nessun chiamante (né un `?n=` in query string) può
    trasformare questa funzione in "carica tutto il file".
    `gruppo` («storia», «anonimi», «traffico») o `tipo` (il nome di un evento): le ultime N fra quelle, cercate in tutto
    il registro.
    """
    stato: dict[str, Any] = {"scartate": 0, "illeggibile": ""}
    try:
        limit = max(0, min(int(limit), MAX_READ_LIMIT))
    except (TypeError, ValueError):
        limit = 200
    if not limit:
        return [], stato

    path = Path(_settings().audit_log_path)
    events: list[dict[str, Any]] = []
    try:
        for line in _tail_lines(path, limit, _filtro(gruppo, tipo)):
            line = line.strip()
            if not line:
                continue
            try:
                riga = json.loads(line)
            except json.JSONDecodeError:
                stato["scartate"] += 1
                continue
            if isinstance(riga, dict):
                events.append(riga)
            else:
                stato["scartate"] += 1
    except FileNotFoundError:   # nessun evento ancora scritto: non è un errore
        pass
    except OSError as exc:      # c'è ma non si legge: si dice, mai un'eccezione
        stato["illeggibile"] = f"{type(exc).__name__}: {exc}"
        log.warning("audit: lettura FALLITA: %s", stato["illeggibile"])
    return events, stato


def read_recent(limit: int = 200) -> list[dict[str, Any]]:
    """Solo gli eventi di `leggi_recenti` (per chi non mostra lo stato della lettura)."""
    return leggi_recenti(limit)[0]
