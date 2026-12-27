"""Test dell'audit log (stdlib-only, offline) — H17.

audit.py accede alle settings via il seam `_settings()` (lazy): qui lo si
sostituisce con un finto che punta a un file temporaneo, così la logica pura
(scrittura, tail-read, potatura, contatore di fallimenti) si prova senza il
gateway né pydantic.
"""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import audit  # noqa: E402


def _wire(monkeypatch, tmp_path: Path, *, retention_days: int = 30) -> Path:
    """Punta audit a un log in tmp_path e azzera lo stato di salute globale."""
    log_path = tmp_path / "audit.jsonl"
    monkeypatch.setattr(audit, "_settings", lambda: types.SimpleNamespace(
        audit_log_path=str(log_path), audit_retention_days=retention_days))
    monkeypatch.setattr(audit, "_write_failures", 0)
    monkeypatch.setattr(audit, "_last_error", "")
    monkeypatch.setattr(audit, "_next_prune_at", audit._PRUNE_SIZE)
    # la potatura per età (una volta al giorno) qui è spenta: la provano i suoi test, che la
    # riaccendono. Le altre prove restano quelle di prima.
    monkeypatch.setattr(audit, "_prossima_potatura_per_eta", float("inf"))
    return log_path


# ── tail-read: legge dalla CODA, non tutto il file in RAM ────────────────────

def test_read_recent_torna_gli_ultimi_in_ordine(monkeypatch, tmp_path) -> None:
    _wire(monkeypatch, tmp_path)
    for i in range(500):
        audit.audit({"event": "e", "i": i})
    got = audit.read_recent(10)
    assert [e["i"] for e in got] == list(range(490, 500))  # ultimi 10, in ordine


def test_read_recent_clampa_il_limite(monkeypatch, tmp_path) -> None:
    _wire(monkeypatch, tmp_path)
    audit.audit({"event": "e"})
    # un limite assurdo non deve diventare "leggi tutto il file"
    assert len(audit.read_recent(10_000_000)) <= audit.MAX_READ_LIMIT
    assert audit.read_recent(0) == []


def test_read_recent_file_assente(monkeypatch, tmp_path) -> None:
    _wire(monkeypatch, tmp_path)  # non scrivo niente: il file non esiste
    assert audit.read_recent(50) == []


def test_read_recent_tollera_righe_corrotte(monkeypatch, tmp_path) -> None:
    log = _wire(monkeypatch, tmp_path)
    log.write_text('{"event":"ok","i":1}\nNON-JSON\n\n{"event":"ok","i":2}\n',
                   encoding="utf-8")
    got = audit.read_recent(50)
    assert [e["i"] for e in got] == [1, 2]


def test_tail_lines_su_righe_piu_lunghe_del_blocco(monkeypatch, tmp_path) -> None:
    # una riga più lunga di _TAIL_BLOCK non deve mandare in confusione la risalita
    log = _wire(monkeypatch, tmp_path)
    monkeypatch.setattr(audit, "_TAIL_BLOCK", 64)
    big = "A" * 500
    log.write_text(
        json.dumps({"event": "big", "v": big}) + "\n"
        + json.dumps({"event": "last", "v": "z"}) + "\n", encoding="utf-8")
    got = audit.read_recent(1)
    assert got[-1]["event"] == "last"


# ── H17: l'except non è più muto — c'è un contatore ESPOSTO ───────────────────

def test_fallimento_scrittura_incrementa_il_contatore(monkeypatch, tmp_path) -> None:
    _wire(monkeypatch, tmp_path)
    # una settings che esplode → la scrittura fallisce, ma audit() non solleva
    monkeypatch.setattr(audit, "_settings",
                        lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    audit.audit({"event": "e"})           # non deve sollevare
    h = audit.audit_health()
    assert h["healthy"] is False
    assert h["write_failures"] == 1
    assert "boom" in h["last_error"]


def test_ripristino_scrive_record_e_azzera(monkeypatch, tmp_path) -> None:
    log = _wire(monkeypatch, tmp_path)
    good = lambda: types.SimpleNamespace(  # noqa: E731
        audit_log_path=str(log), audit_retention_days=30)
    bad = lambda: (_ for _ in ()).throw(RuntimeError("giu"))  # noqa: E731

    monkeypatch.setattr(audit, "_settings", bad)
    audit.audit({"event": "perso1"})
    audit.audit({"event": "perso2"})
    assert audit.audit_health()["write_failures"] == 2

    monkeypatch.setattr(audit, "_settings", good)
    audit.audit({"event": "tornato"})
    assert audit.audit_health()["healthy"] is True          # contatore azzerato

    events = audit.read_recent(50)
    kinds = [e.get("event") for e in events]
    assert "audit_write_recovered" in kinds                  # la serie è DICHIARATA nel log
    rec = next(e for e in events if e["event"] == "audit_write_recovered")
    assert rec["dropped"] == 2


def test_audit_health_di_default_e_sana(monkeypatch, tmp_path) -> None:
    _wire(monkeypatch, tmp_path)
    assert audit.audit_health()["healthy"] is True


# ── potatura per retention (streaming, non read_text di tutto il file) ────────

def test_prune_toglie_le_voci_scadute(monkeypatch, tmp_path) -> None:
    log = _wire(monkeypatch, tmp_path)
    log.write_text(
        json.dumps({"event": "vecchio", "ts": "2000-01-01T00:00:00+00:00"}) + "\n"
        + json.dumps({"event": "nuovo", "ts": "2999-01-01T00:00:00+00:00"}) + "\n",
        encoding="utf-8")
    audit._prune(log, retention_days=30)
    kept = [json.loads(ln)["event"] for ln in log.read_text().splitlines() if ln.strip()]
    assert kept == ["nuovo"]  # lo scaduto è potato, il vivo resta


def test_un_registro_piccolo_non_tiene_righe_oltre_la_retention(monkeypatch, tmp_path) -> None:
    """La promessa è sul TEMPO. Fino alla 0.98.45 la manteneva solo la potatura per dimensione
    (sopra i 5 MB): un registro piccolo teneva righe di qualunque età, e la prova qui sopra,
    che chiama `_prune` a mano, non poteva accorgersene. Qui non la chiama nessuno: arriva un
    evento e basta."""
    log = _wire(monkeypatch, tmp_path, retention_days=30)
    monkeypatch.setattr(audit, "_prossima_potatura_per_eta", 0.0)
    log.write_text(json.dumps({"event": "vecchio", "ts": "2000-01-01T00:00:00+00:00"}) + "\n",
                   encoding="utf-8")
    audit.audit({"event": "oggi"})
    assert [json.loads(r)["event"] for r in log.read_text().splitlines()] == ["oggi"]


def test_la_potatura_per_eta_si_fa_una_volta_al_giorno_non_a_ogni_evento(monkeypatch, tmp_path) -> None:
    log = _wire(monkeypatch, tmp_path, retention_days=30)
    monkeypatch.setattr(audit, "_prossima_potatura_per_eta", 0.0)
    orologio = [1_000_000.0]
    monkeypatch.setattr(audit.time, "time", lambda: orologio[0])
    potature = []
    vera = audit._prune
    monkeypatch.setattr(audit, "_prune", lambda p, g: (potature.append(orologio[0]), vera(p, g)))
    for _ in range(50):
        audit.audit({"event": "e"})
    assert len(potature) == 1                       # il primo evento dopo l'avvio, poi basta
    orologio[0] += audit._ETA_OGNI_S - 1
    audit.audit({"event": "e"})
    assert len(potature) == 1
    orologio[0] += 2
    audit.audit({"event": "e"})
    assert len(potature) == 2                       # passato un giorno
    assert len(log.read_text().splitlines()) == 52


# ── redazione: l'audit accetta solo ciò che SA (d96526b5) ────────────────────

def test_chiave_non_dichiarata_non_finisce_nel_log(monkeypatch, tmp_path) -> None:
    """Il vettore vero: un chiamante che infila un campo nuovo con dentro un segreto."""
    log = _wire(monkeypatch, tmp_path)
    audit.audit({"event": "prova", "password": "hunter2-questo-non-deve-uscire"})
    riga = log.read_text(encoding="utf-8")
    assert "hunter2" not in riga            # il valore NON c'è
    assert "password" in riga               # ma la chiave sì: il buco resta visibile
    assert "non dichiarata" in riga


def test_le_chiavi_note_passano_intatte(monkeypatch, tmp_path) -> None:
    log = _wire(monkeypatch, tmp_path)
    audit.audit({"event": "admin_login_ok", "email": "a@b.c", "ip": "10.0.0.1"})
    rec = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    assert rec["email"] == "a@b.c" and rec["ip"] == "10.0.0.1"


def test_un_valore_lunghissimo_viene_troncato(monkeypatch, tmp_path) -> None:
    """`error` è ammessa ma a contenuto libero: si limita la superficie, non si indovina."""
    log = _wire(monkeypatch, tmp_path)
    audit.audit({"event": "boom", "error": "x" * 5000})
    rec = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    assert len(rec["error"]) < 600 and "troncati" in rec["error"]


def test_OGNI_chiave_usata_nel_repo_e_dichiarata(monkeypatch) -> None:
    """Il presidio vero: se qualcuno aggiunge una chiave e non la dichiara, QUI si rompe.

    Senza questo test l'allowlist diventa silenziosamente una censura: il campo nuovo
    smette di essere scritto e nessuno se ne accorge finché non serve leggerlo.
    Le chiavi si estraggono con l'AST — un grep si ferma a fine riga e sulle chiamate
    multi-riga ne perde (misurato: 24 col grep, 30 con l'AST).
    """
    import ast
    from pathlib import Path
    radice = Path(__file__).resolve().parents[3]
    usate, non_letterali = set(), 0
    for p in radice.rglob("*.py"):
        # `.venv`/site-packages: in locale c'è (services/archive-mcp/.venv) e dentro
        # `filelock/_windows.py` chiama una funzione che si chiama `audit` — 4 falsi
        # «non letterali» che in CI non esistono (uvx, niente venv). 20/09/2026.
        if (".git" in p.parts or ".venv" in p.parts or "site-packages" in p.parts
                or "__pycache__" in p.parts or "test_" in p.name):
            continue
        try:
            albero = ast.parse(p.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for n in ast.walk(albero):
            if not (isinstance(n, ast.Call)
                    and getattr(n.func, "id", getattr(n.func, "attr", "")) == "audit"):
                continue
            for a in n.args:
                if isinstance(a, ast.Dict):
                    for k in a.keys:
                        if isinstance(k, ast.Constant):
                            usate.add(k.value)
                        else:
                            non_letterali += 1
                else:
                    non_letterali += 1
    assert usate, "nessuna chiamata trovata: la sonda non sta guardando il repo giusto"
    mancanti = usate - audit._CHIAVI_NOTE
    assert not mancanti, f"chiavi usate ma NON dichiarate in _CHIAVI_NOTE: {sorted(mancanti)}"
    # un dict costruito a runtime sfugge all'allowlist statica: va saputo, non scoperto dopo
    assert non_letterali == 0, (
        f"{non_letterali} chiamate ad audit() con un dict non letterale: questo test non "
        "può vederne le chiavi, e la garanzia vale solo per quelle statiche")


# ── tetto di dimensione e freno agli eventi anonimi (giro di revisione del 21/11/2026) ──

def test_oltre_il_tetto_resta_la_coda_e_si_dice_quante_righe_sono_andate(monkeypatch, tmp_path) -> None:
    log = _wire(monkeypatch, tmp_path)
    monkeypatch.setattr(audit, "_MAX_BYTES", 4000)
    righe = [json.dumps({"event": "x", "i": i, "ts": "2999-01-01T00:00:00+00:00"}) for i in range(200)]
    log.write_text("\n".join(righe) + "\n", encoding="utf-8")
    audit._prune(log, retention_days=30)
    assert log.stat().st_size <= 4000
    lette = [json.loads(r) for r in log.read_text().splitlines()]
    assert lette[0]["event"] == "audit_trimmed" and lette[0]["dropped"] > 0
    assert lette[-1]["i"] == 199                       # la più nuova c'è
    assert lette[0]["dropped"] + len(lette) - 1 == 200  # nessuna riga persa senza dirlo


def _r(evento: str, i: int, **altro) -> str:
    return json.dumps({"ts": "2999-01-01T00:00:00+00:00", "event": evento, "i": i, **altro}) + "\n"


def _dopo_il_taglio(monkeypatch, tmp_path, righe: list[str], tetto: int) -> list[dict]:
    log = _wire(monkeypatch, tmp_path)
    monkeypatch.setattr(audit, "_MAX_BYTES", tetto)
    log.write_text("".join(righe), encoding="utf-8")
    audit._prune(log, retention_days=30)
    assert log.stat().st_size <= tetto
    lette = [json.loads(r) for r in log.read_text().splitlines()]
    assert lette[0]["event"] == "audit_trimmed" and lette[0]["dropped"] == len(righe) - len(lette) + 1
    return lette[1:]


@pytest.mark.parametrize("traffico", sorted(audit.TRAFFICO))
def test_il_traffico_di_un_connettore_non_spinge_fuori_consensi_e_revoche(monkeypatch, tmp_path, traffico) -> None:
    """Il registro teneva la coda qualunque cosa fosse: un connettore che chiama a lungo cancellava la storia."""
    storia = [_r("oauth_code_issued", 0), _r("oauth_client_revoked", 1), _r("admin_login_ok", 2)]
    # un nome scelto dal client non può far passare per traffico una riga che non lo è
    storia.append(_r("admin_login_fail", 3, path=f'"event": "{traffico}"'))
    lette = _dopo_il_taglio(monkeypatch, tmp_path, storia + [_r(traffico, i) for i in range(400)], 8000)
    assert [e["i"] for e in lette[:4]] == [0, 1, 2, 3], "la storia resta, e nel suo ordine"
    chiamate = [e["i"] for e in lette[4:]]
    assert chiamate == list(range(400 - len(chiamate), 400)) and len(chiamate) > 20, "del traffico resta la coda"


def test_un_anonimo_paziente_non_spinge_fuori_ne_la_storia_ne_le_chiamate(monkeypatch, tmp_path) -> None:
    """60 righe al minuto per tipo sono poche per il disco e tante per il registro: circa 15 MB al giorno."""
    prima = [_r("oauth_code_issued", 0), _r("proxy_tool", 1), _r("proxy_request", 2)]
    lette = _dopo_il_taglio(monkeypatch, tmp_path, prima + [_r("proxy_secret_mismatch", i) for i in range(400)]
                            + [_r("audit_suppressed", 400)], 8000)
    assert [e["i"] for e in lette[:3]] == [0, 1, 2] and lette[-1]["i"] == 400


@pytest.mark.parametrize(("pesi", "quote"), [
    ((10, 20, 900), (10, 20, 270)), ((900, 900, 900), (100, 100, 100)), ((0, 900, 900), (0, 150, 150)),
    ((900, 50, 0), (250, 50, 0)), ((10, 20, 30), (10, 20, 30))])
def test_ogni_gruppo_ha_un_terzo_e_cio_che_non_usa_va_agli_altri(pesi, quote) -> None:
    nomi = ("storia", "anonimi", "traffico")
    assert audit._spartisci(dict(zip(nomi, pesi, strict=True)), 300) == dict(zip(nomi, quote, strict=True))


def test_se_i_gruppi_sono_tutti_grandi_di_ognuno_resta_la_coda(monkeypatch, tmp_path) -> None:
    righe = [x for i in range(300) for x in (_r("oauth_client_revoked", i), _r("proxy_request", i))]
    lette = _dopo_il_taglio(monkeypatch, tmp_path, righe, 8000)
    for evento, almeno in (("oauth_client_revoked", 20), ("proxy_request", 20)):
        suoi = [e["i"] for e in lette if e["event"] == evento]
        assert suoi == list(range(300 - len(suoi), 300)) and len(suoi) >= almeno


def test_gruppo_e_tipo_scelgono_le_righe(monkeypatch, tmp_path) -> None:
    log = _wire(monkeypatch, tmp_path)
    log.write_text(_r("oauth_client_revoked", 0) + _r("admin_login_fail", 1) + _r("proxy_tool", 2) + _r("mai_visto", 3)
                   + '{"i": 4}\n')
    for scelta, attesi in (({"gruppo": "storia"}, [0, 3, 4]), ({"gruppo": "anonimi"}, [1]), ({"gruppo": "traffico"}, [2]),
                           ({"tipo": "proxy_tool"}, [2]), ({"tipo": "proxy"}, []), ({"tipo": "?"}, [4]), ({}, [0, 1, 2, 3, 4])):
        assert [e["i"] for e in audit.leggi_recenti(9, **scelta)[0]] == attesi


def test_un_surrogato_spaiato_non_fa_perdere_l_evento(monkeypatch, tmp_path) -> None:
    """JSON lo ammette (`\\ud800`), UTF-8 no: la scrittura falliva e la riga si perdeva."""
    log = _wire(monkeypatch, tmp_path)
    audit.audit({"event": "oauth_client_revoked", "client_id": "a\ud800b"})
    [riga] = audit.leggi_recenti(5)[0]
    assert riga["client_id"] == "a?b" and audit._write_failures == 0
    json.dumps(riga, ensure_ascii=False).encode()       # chi lo mostra lo deve poter scrivere
    log.write_text(json.dumps({"ts": "2999-01-01T00:00:00+00:00", "event": "x", "path": "\ud800"}) + "\n")
    audit._prune(log, 90)
    assert len(log.read_text().splitlines()) == 1


def test_si_leggono_gli_ultimi_eventi_saltando_il_traffico(monkeypatch, tmp_path) -> None:
    log = _wire(monkeypatch, tmp_path)
    monkeypatch.setattr(audit, "_TAIL_BLOCK", 256)
    log.write_text("".join([_r("oauth_client_revoked", i) for i in range(5)]
                           + [_r("proxy_tool" if i % 2 else "proxy_request", i) for i in range(1500)]))
    assert {e["event"] for e in audit.leggi_recenti(1000)[0]} == {"proxy_tool", "proxy_request"}
    assert [e["i"] for e in audit.leggi_recenti(3, gruppo="storia")[0]] == [2, 3, 4]
    monkeypatch.setattr(audit, "_TAIL_MAX_BYTES", 2000)     # dopo una raffica la storia sta in testa, oltre questo tetto
    assert len(audit.leggi_recenti(1000)[0]) < 40
    assert [e["i"] for e in audit.leggi_recenti(3, gruppo="storia")[0]] == [2, 3, 4]
    monkeypatch.setattr(audit, "_MAX_BYTES", 2000)          # ma non si legge più di un registro intero
    assert audit.leggi_recenti(3, gruppo="storia")[0] == []


def test_gli_eventi_anonimi_hanno_un_tetto_al_minuto_e_i_soppressi_si_contano(monkeypatch, tmp_path) -> None:
    log = _wire(monkeypatch, tmp_path)
    monkeypatch.setattr(audit, "_ANONIMI_AL_MINUTO", 5)
    monkeypatch.setattr(audit, "_finestra_anonimi", {"minuto": "", "visti": 0, "soppressi": 0})
    ore = iter(["2026-11-21T10:00:01+00:00"] * 12 + ["2026-11-21T10:01:01+00:00"])

    class _Orologio:
        @staticmethod
        def now(tz=None):
            class _T:
                def __init__(self, s): self.s = s
                def isoformat(self, timespec="seconds"): return self.s
            return _T(next(ore))
    monkeypatch.setattr(audit, "datetime", _Orologio)
    for _ in range(12):
        audit.audit({"event": "proxy_secret_mismatch", "service": "x"})
    audit.audit({"event": "proxy_secret_mismatch", "service": "x"})          # minuto dopo
    eventi = [json.loads(r) for r in log.read_text().splitlines()]
    assert [e["event"] for e in eventi].count("proxy_secret_mismatch") == 6   # 5 + 1 del minuto nuovo
    riepilogo = [e for e in eventi if e["event"] == "audit_suppressed"]
    assert len(riepilogo) == 1 and riepilogo[0]["dropped"] == 7


def test_gli_eventi_autenticati_non_si_frenano(monkeypatch, tmp_path) -> None:
    log = _wire(monkeypatch, tmp_path)
    monkeypatch.setattr(audit, "_ANONIMI_AL_MINUTO", 2)
    monkeypatch.setattr(audit, "_finestra_anonimi", {"minuto": "", "visti": 0, "soppressi": 0})
    for _ in range(10):
        audit.audit({"event": "proxy_request", "service": "x"})
    assert len(log.read_text().splitlines()) == 10
