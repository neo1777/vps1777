"""La porta di ripiego si vede e si chiude: `vps1777 porta` e la sorveglianza dentro `check` (26/12/2026).

Se all'installazione l'indirizzo HTTPS non risponde, la 8080 si apre a tutti in HTTP. Quando poi l'HTTPS
partiva nessuno la richiudeva e niente lo diceva: su una macchina vera è rimasta aperta quattro mesi.
Finti docker (la risposta di `compose port` e il riavvio), la sonda da Internet e Telegram."""
from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

_spec = importlib.util.spec_from_file_location("vps1777_porta", Path(__file__).resolve().parents[1] / "vps1777.py")
v = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v)


@pytest.fixture
def macchina(tmp_path, monkeypatch):
    """Una macchina con la porta aperta a tutti e l'HTTPS che risponde. `m.pubblica` è ciò che dice docker."""
    (tmp_path / "onboarding").mkdir()
    (tmp_path / "var").mkdir()
    (tmp_path / ".env").write_text("GATEWAY_BIND=0.0.0.0\nPUBLIC_BASE=https://vps.example.invalid\n")
    m = SimpleNamespace(repo=tmp_path, pubblica="0.0.0.0:8080", rc=0, https=[], messaggi=[], riavvii=[])

    def run(cmd, **_k):
        if cmd[-3:] == ["port", "gateway", "8080"]:
            return subprocess.CompletedProcess(cmd, m.rc, m.pubblica + "\n", "")
        raise AssertionError(f"comando non previsto: {cmd}")

    def riavvia(repo):
        bind = v.env_read(repo)["GATEWAY_BIND"]
        m.riavvii.append(bind)
        m.pubblica = f"{bind}:8080"
        return 0

    def sonda(_repo, tentativi=2):
        su = m.https.pop(0) if m.https else True
        return (True, "raggiungibile da Internet attraverso l'indirizzo pubblico") if su else (False, "non risponde")

    monkeypatch.setattr(v, "run", run)
    monkeypatch.setattr(v, "compose_cmd", lambda *_a, **_k: ["docker", "compose"])
    monkeypatch.setattr(v, "_riavvia_lo_stack", riavvia)
    monkeypatch.setattr(v, "funnel_ok", sonda)
    monkeypatch.setattr(v, "_lock_o_riprova_dopo", lambda *_a: object())
    monkeypatch.setattr(v, "telegram_notify", lambda _r, t, **_k: m.messaggi.append(t) or True)
    m.chiudi = lambda: v.cmd_porta(tmp_path, SimpleNamespace(chiudi=True))
    m.dice = lambda: v.cmd_porta(tmp_path, SimpleNamespace(chiudi=False))
    m.bind = lambda: v.env_read(tmp_path)["GATEWAY_BIND"]
    return m


@pytest.mark.parametrize("pubblica, atteso", [
    ("0.0.0.0:8080", "0.0.0.0:8080"), ("[::]:8080", "[::]:8080"), ("192.0.2.7:8080", "192.0.2.7:8080"),
    ("127.0.0.1:8080", ""), ("[::1]:8080", ""), ("", ""), ("127.0.0.1:8080\n[::]:8080", "[::]:8080")])
def test_aperta_vuol_dire_fuori_dal_loopback(macchina, pubblica, atteso):
    macchina.pubblica = pubblica
    assert v.porta_in_chiaro(macchina.repo) == atteso


def test_docker_che_non_risponde_non_e_un_verde(macchina):
    macchina.rc = 1
    assert v.porta_in_chiaro(macchina.repo) is None and macchina.dice() == 2


def test_senza_chiudi_dice_e_non_tocca(macchina):
    assert macchina.dice() == 1 and macchina.riavvii == [] and macchina.bind() == "0.0.0.0"
    macchina.pubblica = "127.0.0.1:8080"
    assert macchina.dice() == 0


def test_chiude_e_lascia_il_resto_del_env(macchina):
    assert macchina.chiudi() == 0
    assert macchina.riavvii == ["127.0.0.1"] and macchina.dice() == 0
    assert (macchina.repo / ".env").read_text() == "GATEWAY_BIND=127.0.0.1\nPUBLIC_BASE=https://vps.example.invalid\n"


def test_se_l_https_non_risponde_prima_non_tocca_niente(macchina):
    macchina.https = [False]
    assert macchina.chiudi() == 1 and macchina.riavvii == [] and macchina.bind() == "0.0.0.0"


def test_senza_un_indirizzo_https_non_chiude_l_unica_via(macchina):
    (macchina.repo / ".env").write_text("GATEWAY_BIND=0.0.0.0\nPUBLIC_BASE=http://192.0.2.7:8080\n")
    assert macchina.chiudi() == 1 and macchina.riavvii == []


def test_se_l_https_cade_dopo_torna_com_era(macchina):
    macchina.https = [True, False]
    assert macchina.chiudi() == 1
    assert macchina.riavvii == ["127.0.0.1", "0.0.0.0"] and macchina.bind() == "0.0.0.0"


def test_un_interruzione_a_meta_rimette_la_riga_di_prima(macchina, monkeypatch):
    def interrotto(_repo):
        raise KeyboardInterrupt
    monkeypatch.setattr(v, "_riavvia_lo_stack", interrotto)
    with pytest.raises(KeyboardInterrupt):
        macchina.chiudi()
    assert macchina.bind() == "0.0.0.0"


def test_un_check_a_mano_non_zittisce_l_avviso_del_timer(macchina):
    st: dict = {}
    v._sorveglia_la_porta(macchina.repo, st, True, False)
    assert macchina.messaggi == [] and "porta_avvisata" not in st
    v._sorveglia_la_porta(macchina.repo, st, True, True)
    assert len(macchina.messaggi) == 1 and st["porta_avvisata"]


def test_se_l_ha_aperta_il_primo_avvio_non_finge_di_chiuderla(macchina):
    (macchina.repo / ".env").write_text("PUBLIC_BASE=https://vps.example.invalid\n")
    assert macchina.chiudi() == 1 and macchina.riavvii == []


def _salute(m, st):
    v.scrivi_salute(m.repo, st)
    righe = json.loads((m.repo / "onboarding" / "salute.json").read_text())["righe"]
    return [(r["stato"], r["dettaglio"]) for r in righe if r["voce"] == "porta 8080"]


def test_il_controllo_giornaliero_avvisa_una_volta_e_lo_scrive_nella_salute(macchina, monkeypatch):
    monkeypatch.setattr(v, "memoria_container", lambda _r: None)
    monkeypatch.setattr(v, "_sessione_da_nb1777", lambda _r: None)
    st: dict = {}
    for _ in range(2):
        v._sorveglia_la_porta(macchina.repo, st, True, True)
    assert len(macchina.messaggi) == 1 and "vps1777 porta --chiudi" in macchina.messaggi[0]
    assert _salute(macchina, st) == [("attenzione", v.PORTA_DA_CHIUDERE)]
    macchina.pubblica = "127.0.0.1:8080"
    v._sorveglia_la_porta(macchina.repo, st, True, True)
    assert st == {} and _salute(macchina, st) == []


def test_finche_l_https_non_funziona_e_la_via_di_riserva_e_non_si_avvisa(macchina):
    st: dict = {}
    v._sorveglia_la_porta(macchina.repo, st, False, True)
    assert macchina.messaggi == [] and st == {"porta_in_chiaro": v.PORTA_DI_RISERVA}


def test_se_docker_non_risponde_resta_cio_che_si_sapeva(macchina):
    macchina.rc, st = 1, {"porta_in_chiaro": v.PORTA_DA_CHIUDERE, "porta_avvisata": "x"}
    v._sorveglia_la_porta(macchina.repo, st, True, True)
    assert st == {"porta_in_chiaro": v.PORTA_DA_CHIUDERE, "porta_avvisata": "x"} and macchina.messaggi == []


def test_check_la_guarda_davvero(macchina, monkeypatch):
    monkeypatch.setattr(v, "porta_esterna_ok", lambda _r: (True, "ok"))
    st: dict = {}
    v._sorveglia_raggiungibilita(macchina.repo, st, True)
    assert st["porta_in_chiaro"] == v.PORTA_DA_CHIUDERE and len(macchina.messaggi) == 1
