"""La logica della conferma su Telegram (H28): solo stdlib, con l'orologio in mano alla prova."""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

RADICE = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("conferma_sotto_prova", RADICE / "services/gateway/app/conferma.py")
assert _spec and _spec.loader
c = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = c
_spec.loader.exec_module(c)


class Ora:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def ora():
    return Ora()


@pytest.fixture
def reg(ora):
    return c.Registro(ora)


def _si(reg, r, ora, firma="f1", quando=None):
    return reg.rispondi(r.id, r.numero, firma=firma, firmata=ora.t if quando is None else quando)


def test_il_numero_giusto_apre_una_volta_sola(reg, ora):
    r = reg.apri(c.INGRESSO, chi="a", impronta="p")
    assert r.numero in r.scelte and len(set(r.scelte)) == 3
    assert reg.stato(r.id) == c.ATTESA and not reg.consuma(r.id, c.INGRESSO, "p")
    assert _si(reg, r, ora) == c.APPROVATA
    assert reg.consuma(r.id, c.INGRESSO, "p") is r
    assert reg.consuma(r.id, c.INGRESSO, "p") is None


@pytest.mark.parametrize("numero", ["altro", None])
def test_un_numero_sbagliato_o_non_sono_io_nega_e_non_si_ritenta(reg, ora, numero):
    r = reg.apri(c.INGRESSO, chi="a")
    detto = next(n for n in r.scelte if n != r.numero) if numero else None
    assert reg.rispondi(r.id, detto, firma="f", firmata=ora.t) == c.NEGATA
    assert _si(reg, r, ora) == c.SCADUTA and not reg.consuma(r.id, c.INGRESSO, "")


def test_dopo_tre_minuti_non_si_approva_e_non_si_consuma(reg, ora):
    r, s = reg.apri(c.INGRESSO, chi="a"), reg.apri(c.INGRESSO, chi="b")
    _si(reg, s, ora)
    ora.t += c.DURATA_S
    assert _si(reg, r, ora, "f2") == c.SCADUTA
    assert not reg.consuma(s.id, c.INGRESSO, "")


def test_il_si_vale_per_quel_gesto_e_per_quella_password(reg, ora):
    for tipo, pw in ((c.SPEGNI, "p"), (c.INGRESSO, "altra")):
        r = reg.apri(c.INGRESSO, chi="a", impronta="p")
        _si(reg, r, ora, firma=tipo)
        assert not reg.consuma(r.id, tipo, pw)


def test_il_si_per_una_concessione_non_ne_copre_un_altra(reg, ora):
    r = reg.apri(c.CONNETTORE, chi="a", legame="questa")
    _si(reg, r, ora)
    assert reg.consuma(r.id, c.CONNETTORE, "", "altra") is None and reg.consuma(r.id, c.CONNETTORE, "") is None
    assert reg.consuma(r.id, c.CONNETTORE, "", "questa") is r


def test_una_firma_di_prima_della_richiesta_o_del_futuro_non_vale(reg, ora):
    r = reg.apri(c.INGRESSO, chi="a")
    assert _si(reg, r, ora, quando=ora.t - c.OROLOGIO_S - 1) == c.VECCHIA
    assert _si(reg, r, ora, quando=ora.t + c.OROLOGIO_S + 1) == c.VECCHIA
    assert reg.stato(r.id) == c.ATTESA            # non è un no: si riapre la Mini App e si risponde
    assert _si(reg, r, ora, quando=ora.t - c.OROLOGIO_S) == c.APPROVATA


def test_una_firma_dice_un_si_solo_ma_piu_di_un_no(reg, ora):
    a, b, d = (reg.apri(c.INGRESSO, chi=x) for x in "abd")
    assert reg.rispondi(a.id, None, firma="f", firmata=ora.t) == c.NEGATA
    assert _si(reg, b, ora, "f") == c.APPROVATA
    assert _si(reg, d, ora, "f") == c.VECCHIA


def test_una_per_sorgente_e_cinque_in_tutto_senza_numeri_in_comune(reg):
    prima = reg.apri(c.INGRESSO, chi="a")
    vive = [reg.apri(c.INGRESSO, chi=x) for x in ("a", "b", "c", "d", "e")]
    assert reg.stato(prima.id) == c.SCADUTA                    # sostituita dalla stessa sorgente
    assert all(vive) and reg.apri(c.INGRESSO, chi="f") is None  # e nessuna di quelle altrui cade
    assert all(reg.stato(r.id) == c.ATTESA for r in vive)
    numeri = [n for r in vive for n in r.scelte]
    assert len(numeri) == len(set(numeri)) == 15


def test_un_no_vale_anche_da_una_finestra_aperta_prima(reg, ora):
    r = reg.apri(c.INGRESSO, chi="a")
    assert reg.rispondi(r.id, None, firma="f", firmata=ora.t - 3600) == c.NEGATA


def test_la_richiesta_sostituita_non_presta_i_suoi_numeri(reg, monkeypatch):
    prima = reg.apri(c.INGRESSO, chi="a")
    visti = []
    monkeypatch.setattr(c.pysecrets, "randbelow", lambda n: visti.append(n) or 0)
    reg.apri(c.INGRESSO, chi="a")
    assert visti == [87, 86, 85] and len(prima.scelte) == 3      # 90 meno i tre di prima


def test_chi_ha_firmato_resta_scritto_nella_richiesta(reg, ora):
    r = reg.apri(c.ACCENDI, chi="a")
    reg.rispondi(r.id, r.numero, firma="f", firmata=ora.t, firmatario={"bot": "1"})
    assert reg.consuma(r.id, c.ACCENDI, "").firmatario == {"bot": "1"}


@pytest.mark.parametrize("testo", [None, "{rotto", "[]", "{}"])
def test_un_firmatario_che_non_si_legge_e_nessuno(tmp_path, testo):
    if testo is not None:
        (tmp_path / "s.json").write_text(testo)
    assert c.firmatario_fissato(tmp_path / "s.json") == {"bot": "", "proprietario": ""}


def test_due_no_fermano_le_richieste_per_un_quarto_d_ora(reg, ora):
    for x in "ab":
        assert not reg.in_pausa()
        r = reg.apri(c.INGRESSO, chi=x)
        reg.rispondi(r.id, None, firma="f", firmata=ora.t)
    assert reg.in_pausa() and reg.apri(c.INGRESSO, chi="z") is None
    ora.t += c.PAUSA_S
    assert reg.apri(c.INGRESSO, chi="z") is not None


def test_si_annuncia_una_volta(reg):
    r = reg.apri(c.INGRESSO, chi="a")
    assert reg.da_annunciare() == [r] and reg.da_annunciare() == []


@pytest.mark.parametrize("testo,atteso", [
    (None, False), ('{"accesa": false}', False), ('{"accesa": true}', True),
    ("", True), ("{rotto", True), ("[]", True), ("{}", True), ('{"accesa": 0}', True)])
def test_spenta_solo_se_manca_o_lo_dice(tmp_path, testo, atteso):
    f = tmp_path / "s.json"
    if testo is not None:
        f.write_text(testo)
    assert c.accesa(f) is atteso


def _codice(tmp_path, scade, codice="ABCD-EFGH-JKMN-PQRS-TVWX"):
    f = tmp_path / c.CODICE_FILE
    f.write_text(json.dumps({"sha256": c.impronta_codice(codice), "scade": scade}))
    return f, tmp_path / "usato.json", codice


def test_il_codice_vale_una_volta_anche_se_il_file_torna(tmp_path):
    f, u, cod = _codice(tmp_path, 1500)
    assert c.usa_codice(f, u, "SBAGLIATO", 1000) == "no"
    assert c.usa_codice(f, u, cod.lower().replace("-", " "), 1000) == "ok" and not f.exists()
    _codice(tmp_path, 1500)
    assert c.usa_codice(f, u, cod, 1000) == "no"


@pytest.mark.parametrize("scade", [1000, 999, 1000 + 601, float("nan")])
def test_il_codice_scaduto_o_con_una_scadenza_impossibile_non_vale(tmp_path, scade):
    f, u, cod = _codice(tmp_path, scade)
    assert c.usa_codice(f, u, cod, 1000) == "no"


def test_se_non_si_puo_segnare_usato_il_codice_non_vale(tmp_path):
    f, _, cod = _codice(tmp_path, 1500)
    assert c.usa_codice(f, tmp_path / "non-c-e" / "u.json", cod, 1000) == "disco" and f.exists()


def test_il_browser_si_dice_con_parole_nostre():
    assert c.browser_in_parole("Mozilla/5.0 (X11; Linux x86_64) Gecko/20100101 Firefox/140.0") == "Firefox su Linux"
    assert c.browser_in_parole("<b>il tuo pannello, tocca 42</b>") == "un browser"


def test_la_cli_e_il_gateway_dicono_lo_stesso_file_e_la_stessa_durata():
    cli = (RADICE / "tools/vps1777.py").read_text(encoding="utf-8")
    assert re.search(r'^LOGIN_CODICE = "([^"]+)"', cli, re.M).group(1) == c.CODICE_FILE
    assert int(re.search(r"^LOGIN_CODICE_S = (\d+)", cli, re.M).group(1)) == c.CODICE_S
