"""Le segnalazioni di sicurezza si confermano entro il tempo che SECURITY.md promette (SIC-18, 20/12/2026).

SECURITY.md promette di confermare la ricezione entro 48 ore. Il registro è
security/tempi-segnalazioni.yml: una voce per segnalazione privata, con quando è arrivata e quando
è stata confermata. Questa prova tiene tre cose: il registro ha la sua forma, il tempo del registro è
quello della promessa, e nessuna conferma è oltre il tempo, né manca da più di quel tempo.

L'ultima guarda l'orologio, ed è voluto: una segnalazione ricevuta e non confermata deve far
diventare rossa la CI quando le 48 ore passano, non quando qualcuno se ne ricorda. La regola sta in
`ritardi(registro, ora)`, che si prova qui sotto a orologio fermo.
"""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

_ROOT = Path(__file__).resolve().parents[2]
REGISTRO = _ROOT / "security" / "tempi-segnalazioni.yml"
RE_ID = re.compile(r"GHSA(-[23456789cfghjmpqrvwx]{4}){3}")


def _quando(testo) -> dt.datetime:
    t = dt.datetime.fromisoformat(str(testo).replace("Z", "+00:00"))
    assert t.tzinfo is not None, f"un'ora senza fuso: {testo!r} (scrivila in UTC, con la Z)"
    return t


def ritardi(registro: dict, ora: dt.datetime) -> list[str]:
    """Le segnalazioni confermate oltre il tempo, o non confermate da più di quel tempo."""
    tetto = dt.timedelta(hours=registro["conferma_h"])
    fuori = []
    for s in registro["segnalazioni"]:
        ricevuta = _quando(s["ricevuta"])
        confermata = _quando(s["confermata"]) if s.get("confermata") else None
        if confermata is not None and confermata - ricevuta > tetto:
            fuori.append(f"{s['id']}: confermata dopo {confermata - ricevuta}, oltre {tetto}")
        if confermata is None and ora - ricevuta > tetto:
            fuori.append(f"{s['id']}: non confermata da {ora - ricevuta}, oltre {tetto}")
    return fuori


def _registro() -> dict:
    return yaml.safe_load(REGISTRO.read_text(encoding="utf-8"))


def test_il_registro_ha_la_sua_forma():
    r = _registro()
    assert set(r) == {"conferma_h", "segnalazioni"}
    assert isinstance(r["segnalazioni"], list)
    for s in r["segnalazioni"]:
        assert set(s) <= {"id", "ricevuta", "confermata"}, s
        assert RE_ID.fullmatch(str(s.get("id", ""))), f"l'id è quello dell'advisory (GHSA-…): {s}"
        _quando(s["ricevuta"])


def test_il_tempo_del_registro_e_quello_che_security_md_promette():
    promessa = re.search(r"Confermare ricezione entro \*\*(\d+)h\*\*",
                         (_ROOT / "SECURITY.md").read_text(encoding="utf-8"))
    assert promessa, "SECURITY.md non dice più entro quante ore si conferma"
    assert _registro()["conferma_h"] == int(promessa.group(1))


def test_nessuna_conferma_oltre_il_tempo_oggi():
    assert ritardi(_registro(), dt.datetime.now(dt.timezone.utc)) == []


ORA = dt.datetime(2027, 1, 10, 12, 0, tzinfo=dt.timezone.utc)
ID = "GHSA-" + "cfcg-2345-6789"           # finto, nella forma di quelli veri


@pytest.mark.parametrize("voce, rossi", [
    ({"ricevuta": "2027-01-09T12:00:00Z", "confermata": "2027-01-09T20:00:00Z"}, 0),   # 8 ore
    ({"ricevuta": "2027-01-05T12:00:00Z", "confermata": "2027-01-07T12:00:00Z"}, 0),   # 48 ore esatte
    ({"ricevuta": "2027-01-05T12:00:00Z", "confermata": "2027-01-07T12:00:01Z"}, 1),   # un secondo oltre
    ({"ricevuta": "2027-01-09T12:00:00Z", "confermata": None}, 0),                     # 24 ore, si aspetta
    ({"ricevuta": "2027-01-07T11:59:59Z", "confermata": None}, 1),                     # oltre, e non confermata
])
def test_la_regola_a_orologio_fermo(voce, rossi):
    assert RE_ID.fullmatch(ID)
    assert len(ritardi({"conferma_h": 48, "segnalazioni": [{"id": ID, **voce}]}, ORA)) == rossi
