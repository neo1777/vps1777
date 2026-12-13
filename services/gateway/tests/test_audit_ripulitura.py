"""La ripulitura del registro dai segreti già scritti, e le regole della redazione (13/12/2026).

Stdlib, offline, col seam `_settings()` come le altre prove dell'audit."""
from __future__ import annotations

import json
import logging
import os
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import audit  # noqa: E402
import logredact  # noqa: E402

SEGRETO = "0123456789abcdef" + "fedcba9876543210"          # finto
CON_VIRGOLETTA = 'chiave-"finta"-con\\barra-' + "x" * 12   # finto: JSON lo scrive con gli escape
BOT = "123456789:" + "AAF-finto_token-del-bot-0123456789"   # finto: ha i due punti


def _wire(monkeypatch, tmp_path: Path, **extra) -> Path:
    log_path = tmp_path / "audit.jsonl"
    monkeypatch.setattr(audit, "_settings", lambda: types.SimpleNamespace(
        audit_log_path=str(log_path), audit_retention_days=30, **extra))
    monkeypatch.setattr(audit, "_write_failures", 0)
    monkeypatch.setattr(audit, "_last_error", "")
    monkeypatch.setattr(audit, "_next_prune_at", audit._PRUNE_SIZE)
    monkeypatch.setattr(audit, "_prossima_potatura_per_eta", float("inf"))
    monkeypatch.setattr(audit, "_redazione", {"segreti": 0, "troppo_corti": [], "mancanti": [],
                                              "errore": "", "avvisato": False})
    return log_path


def _riga(**campi) -> str:
    return json.dumps({"ts": "2026-10-03T10:00:00+00:00", **campi}, ensure_ascii=False)


# ── la ripulitura ────────────────────────────────────────────────────────────

def test_toglie_il_segreto_dalle_righe_gia_scritte_e_lo_annota(monkeypatch, tmp_path) -> None:
    log_path = _wire(monkeypatch, tmp_path, effective_gateway_secret=SEGRETO)
    pulita = _riga(event="admin_login_ok", email="x@example.invalid")
    log_path.write_text("\n".join([
        pulita,
        _riga(event="proxy_secret_mismatch", service="oauth-protected-resource",
              path=f"{SEGRETO}/archive/mcp"),
        "questa riga non è JSON e porta " + SEGRETO,
        _riga(event="proxy_secret_mismatch", service=SEGRETO, path="mcp"),
    ]) + "\n", encoding="utf-8")
    assert audit.ripulisci_dai_segreti() == 3
    righe = log_path.read_text(encoding="utf-8").splitlines()
    assert SEGRETO not in "\n".join(righe)
    assert righe[0] == pulita                       # una riga pulita resta byte per byte
    assert json.loads(righe[1])["path"] == "***/archive/mcp"
    assert righe[2] == "questa riga non è JSON e porta ***"
    ultima = json.loads(righe[-1])
    assert ultima["event"] == "audit_segreto_tolto" and ultima["rows"] == 3


def test_al_secondo_giro_non_trova_niente_e_non_riscrive(monkeypatch, tmp_path) -> None:
    log_path = _wire(monkeypatch, tmp_path, effective_gateway_secret=SEGRETO)
    log_path.write_text(_riga(event="x", path=f"a/{SEGRETO}") + "\n", encoding="utf-8")
    assert audit.ripulisci_dai_segreti() == 1
    prima = (log_path.read_bytes(), log_path.stat().st_ino)
    assert audit.ripulisci_dai_segreti() == 0
    assert (log_path.read_bytes(), log_path.stat().st_ino) == prima
    assert not list(tmp_path.glob("*.pulito"))


def test_un_registro_pulito_non_si_tocca(monkeypatch, tmp_path) -> None:
    log_path = _wire(monkeypatch, tmp_path, effective_gateway_secret=SEGRETO)
    log_path.write_text(_riga(event="x", path="a/b") + "\n", encoding="utf-8")
    inode = log_path.stat().st_ino
    assert audit.ripulisci_dai_segreti() == 0 and log_path.stat().st_ino == inode


def test_trova_un_segreto_che_json_ha_scritto_con_gli_escape(monkeypatch, tmp_path) -> None:
    log_path = _wire(monkeypatch, tmp_path, effective_signing_secret=CON_VIRGOLETTA)
    scritta = _riga(event="x", error=f"firma {CON_VIRGOLETTA} rifiutata")
    assert CON_VIRGOLETTA not in scritta            # sul disco c'è la forma con gli escape
    log_path.write_text(scritta + "\n", encoding="utf-8")
    assert audit.ripulisci_dai_segreti() == 1
    assert json.loads(log_path.read_text(encoding="utf-8").splitlines()[0])["error"] == \
        "firma *** rifiutata"


def test_conserva_i_permessi_del_file(monkeypatch, tmp_path) -> None:
    log_path = _wire(monkeypatch, tmp_path, effective_gateway_secret=SEGRETO)
    log_path.write_text(_riga(event="x", path=SEGRETO) + "\n", encoding="utf-8")
    os.chmod(log_path, 0o640)
    audit.ripulisci_dai_segreti()
    assert log_path.stat().st_mode & 0o777 == 0o640


def test_un_evento_scritto_subito_dopo_non_si_perde(monkeypatch, tmp_path) -> None:
    log_path = _wire(monkeypatch, tmp_path, effective_gateway_secret=SEGRETO)
    log_path.write_text(_riga(event="x", path=SEGRETO) + "\n", encoding="utf-8")
    audit.ripulisci_dai_segreti()
    audit.audit({"event": "dopo", "i": 1})
    eventi = [json.loads(r)["event"] for r in log_path.read_text(encoding="utf-8").splitlines()]
    assert eventi == ["x", "audit_segreto_tolto", "dopo"]


def test_un_file_grande_si_ripulisce_senza_perdere_righe(monkeypatch, tmp_path) -> None:
    log_path = _wire(monkeypatch, tmp_path, effective_gateway_secret=SEGRETO)
    with log_path.open("w", encoding="utf-8") as fh:
        for i in range(20000):
            fh.write(_riga(event="e", i=i, path=(SEGRETO if i % 5000 == 0 else "a/b")) + "\n")
    assert audit.ripulisci_dai_segreti() == 4
    righe = log_path.read_text(encoding="utf-8").splitlines()
    assert len(righe) == 20001 and SEGRETO not in "\n".join(righe)
    assert [json.loads(r)["i"] for r in righe[:3]] == [0, 1, 2]


@pytest.mark.parametrize("guasto", ["manca", "cartella", "senza_segreti"])
def test_se_non_puo_lavorare_non_solleva_e_non_lascia_file_in_giro(monkeypatch, tmp_path, guasto) -> None:
    extra = {} if guasto == "senza_segreti" else {"effective_gateway_secret": SEGRETO}
    log_path = _wire(monkeypatch, tmp_path, **extra)
    if guasto == "cartella":
        log_path.mkdir()
    elif guasto == "senza_segreti":
        log_path.write_text(_riga(event="x", path=SEGRETO) + "\n", encoding="utf-8")
    assert audit.ripulisci_dai_segreti() == 0
    assert not list(tmp_path.glob("*.pulito"))


def test_se_la_riscrittura_fallisce_lo_dice_e_il_registro_resta_com_era(monkeypatch, tmp_path, caplog) -> None:
    log_path = _wire(monkeypatch, tmp_path, effective_gateway_secret=SEGRETO)
    log_path.write_text(_riga(event="x", path=SEGRETO) + "\n", encoding="utf-8")
    prima = log_path.read_bytes()

    def _rotto(_fh):
        raise OSError("disco pieno (finto)")
    monkeypatch.setattr(audit, "_su_disco", _rotto)
    with caplog.at_level(logging.WARNING, logger="gateway.audit"):
        assert audit.ripulisci_dai_segreti() == 0
    assert log_path.read_bytes() == prima and not list(tmp_path.glob("*.pulito"))
    assert "NON è riuscita" in caplog.text and SEGRETO not in caplog.text


# ── le regole della redazione ────────────────────────────────────────────────

def test_si_redige_prima_di_tagliare(monkeypatch, tmp_path) -> None:
    """Un segreto a cavallo del taglio a 500 caratteri non deve restare scritto a metà."""
    log_path = _wire(monkeypatch, tmp_path, effective_gateway_secret=SEGRETO)
    audit.audit({"event": "x", "error": "a" * 490 + SEGRETO + "b" * 40})
    testo = log_path.read_text(encoding="utf-8")
    assert SEGRETO[:10] not in testo and "***" in testo


def test_la_variante_codificata_per_indirizzo_si_toglie_come_quella_letterale(monkeypatch, tmp_path) -> None:
    log_path = _wire(monkeypatch, tmp_path, effective_bot_token=BOT)
    audit.audit({"event": "x", "error": f"GET /bot{BOT}/send e /bot{BOT.replace(':', '%3A')}/send"})
    testo = log_path.read_text(encoding="utf-8")
    assert BOT not in testo and BOT.replace(":", "%3A") not in testo and testo.count("***") == 2
    audit.audit({"event": "x", "error": f"minuscolo: /bot{BOT.replace(':', '%3a')}/send"})
    assert BOT.replace(":", "%3a") not in log_path.read_text(encoding="utf-8")


def test_la_forma_di_un_gettone_firmato_si_toglie_e_il_testo_normale_resta() -> None:
    gettone = "eyJhbGciOiJIUzI1NiJ9." + "eyJzdWIiOiJmaW50byJ9." + "c2lnbmF0dXJhLWZpbnRh"   # finto
    assert logredact.redigi(f"rifiutato {gettone} qui", []) == "rifiutato *** qui"
    for normale in ["versione 0.98.49 del 12.12.2026", "file.tar.age.meta", "a.b.c",
                    "eyJ corto.x.y", "https://gateway.example.invalid/x/y.z", "1.106.5"]:
        assert logredact.redigi(normale, []) == normale


def test_i_cinque_segreti_noti_entrano_nella_lista_e_l_hash_della_password_no() -> None:
    imp = types.SimpleNamespace(
        effective_gateway_secret="g" * 32, effective_archive_desc_secret="a" * 32,
        effective_signing_secret="f" * 48, effective_bot_token=BOT,
        effective_webapp_secret="w" * 32, effective_pwd_hash="$2b$12$" + "h" * 53)
    valori, corti, mancanti = logredact.segreti_da_redigere(imp)
    assert set(valori) == {"g" * 32, "a" * 32, "f" * 48, "w" * 32,
                           BOT, BOT.replace(":", "%3A"), BOT.replace(":", "%3a")}
    assert corti == [] and mancanti == []


def test_un_segreto_che_le_impostazioni_non_espongono_non_sparisce_in_silenzio(monkeypatch, tmp_path, caplog) -> None:
    """Una proprietà rinominata, o un refuso nell'elenco dei nomi, farebbe uscire quel segreto
    dalla lista: deve vedersi nei registri e nello stato."""
    _wire(monkeypatch, tmp_path, effective_gateway_secret=SEGRETO)
    with caplog.at_level(logging.WARNING, logger="gateway.audit"):
        audit.audit({"event": "x"})
    mancanti = audit.audit_health()["redazione"]["mancanti"]
    assert "effective_signing_secret" in mancanti and "effective_gateway_secret" not in mancanti
    assert "non espongono" in caplog.text and "effective_signing_secret" in caplog.text


def test_una_proprieta_che_solleva_conta_come_mancante_non_ferma_niente() -> None:
    class Rotte:
        effective_gateway_secret = "g" * 32

        @property
        def effective_signing_secret(self):
            raise RuntimeError("file illeggibile (finto)")
    valori, _corti, mancanti = logredact.segreti_da_redigere(Rotte())
    assert valori == ["g" * 32] and "effective_signing_secret" in mancanti


def test_un_segreto_troppo_corto_resta_fuori_e_si_dice(monkeypatch, tmp_path, caplog) -> None:
    log_path = _wire(monkeypatch, tmp_path, effective_gateway_secret="corto",
                     effective_signing_secret="f" * 48)
    with caplog.at_level(logging.WARNING, logger="gateway.audit"):
        audit.audit({"event": "x", "path": "un percorso corto"})
        audit.audit({"event": "y"})
    assert json.loads(log_path.read_text(encoding="utf-8").splitlines()[0])["path"] == \
        "un percorso corto"
    assert caplog.text.count("troppo corti") == 1 and "effective_gateway_secret" in caplog.text
    stato = audit.audit_health()["redazione"]
    assert (stato["accesa"], stato["segreti"], stato["troppo_corti"]) == (
        True, 1, ["effective_gateway_secret"])


def test_se_la_lista_non_si_legge_l_evento_si_scrive_ma_si_vede(monkeypatch, tmp_path, caplog) -> None:
    log_path = _wire(monkeypatch, tmp_path, effective_gateway_secret=SEGRETO)

    def _rotta(_imp):
        raise RuntimeError("impostazioni illeggibili (finto)")
    monkeypatch.setattr(logredact, "segreti_da_redigere", _rotta)
    with caplog.at_level(logging.WARNING, logger="gateway.audit"):
        audit.audit({"event": "x", "i": 1})
        audit.audit({"event": "y", "i": 2})
    assert len(log_path.read_text(encoding="utf-8").splitlines()) == 2
    assert caplog.text.count("SENZA redazione") == 1
    assert audit.audit_health()["redazione"]["accesa"] is False


def test_il_filtro_dei_registri_usa_la_stessa_regola() -> None:
    f = logredact.RedactSecrets([SEGRETO])
    rec = logging.LogRecord("x", logging.INFO, "", 0, "GET /%s/a?t=%s", (SEGRETO, "gettone"), None)
    f.filter(rec)
    assert rec.getMessage() == logredact.redigi(f"GET /{SEGRETO}/a?t=gettone", [SEGRETO]) == \
        "GET /***/a?t=***"
