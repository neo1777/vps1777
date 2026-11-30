"""Le strade di `health_gate`: il controllo di salute che decide se un update resta o torna indietro.

Fino al 30/11/2026 il gate aveva tre prove sull'aggancio di collaudo e due che ne leggevano il
SORGENTE («c'è scritto porta_esterna_ok»). Qui docker, il gateway e l'orologio sono finti e si
guarda che cosa decide: con quali chiamate, in che ordine, con quale motivo. Nate spezzando la
funzione (QUA-04): passano tutte da `health_gate` intera, quindi valgono prima e dopo.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("vps1777_cli_health_gate", _ROOT / "tools" / "vps1777.py")
v = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v)

SANO = {"Service": "gateway", "State": "running", "Health": "healthy"}
SENZA_HEALTHCHECK = {"Service": "ocr", "State": "running", "Health": ""}
HEALTH_NULLO = {"Service": "bot", "State": "running", "Health": None}
USCITO = {"Service": "archive-mcp", "State": "exited", "Health": ""}
IN_AVVIO = {"Name": "vps1777-nb-1", "State": "running", "Health": "starting"}
MALATO_SENZA_NOME = {"State": "running", "Health": "unhealthy"}


class Banco:
    """Uno stack finto: ogni sonda risponde, giro dopo giro, ciò che le è stato detto
    (l'ultimo valore si ripete), e segna di essere stata chiamata."""

    def __init__(self, monkeypatch, *, ps, riavvii=({},), deep=(True,), porta=((True, ""),),
                 osservabile=(True, ""), collaudo=None, consecutivi=2):
        self.eventi: list = []
        self.avvisi: list[str] = []
        self.ora = 1000.0
        m = monkeypatch.setattr

        def a_giri(nome, valori):
            n = {"i": 0}

            def f(*a, **k):
                valore = valori[min(n["i"], len(valori) - 1)]
                n["i"] += 1
                self.eventi.append((nome, a, k))
                return valore
            return f

        def osserva(servizi):
            self.eventi.append(("osservabile", tuple(servizi)))
            return osservabile

        def dormi(s):
            self.eventi.append(("sleep", s))
            self.ora += s

        m(v, "compose_ps", a_giri("compose_ps", ps))
        m(v, "restart_counts", a_giri("restart_counts", riavvii))
        m(v, "deep_health_ok", a_giri("deep", deep))
        m(v, "porta_esterna_ok", a_giri("porta", porta))
        m(v, "ingresso_esterno_osservabile", osserva)
        m(v, "warn", self.avvisi.append)
        m(v.time, "monotonic", lambda: self.ora)
        m(v.time, "sleep", dormi)
        m(v, "HEALTH_CONSECUTIVE", consecutivi)
        m(v, "_COLLAUDO_KO_USATO", False)
        if collaudo is None:
            monkeypatch.delenv("VPS1777_COLLAUDO_HEALTH_KO", raising=False)
        else:
            monkeypatch.setenv("VPS1777_COLLAUDO_HEALTH_KO", collaudo)

    def nomi(self) -> list[str]:
        return [e[0] for e in self.eventi]

    def quante(self, nome: str) -> int:
        return self.nomi().count(nome)


REPO = Path("/repo-finto")


# ─────────────────────────────── il verde, e che cosa dichiara ───────────────────────────────

def test_tutto_sano_e_verde_dopo_i_giri_consecutivi_richiesti(monkeypatch):
    b = Banco(monkeypatch, ps=([SANO, SENZA_HEALTHCHECK, HEALTH_NULLO],))
    assert v.health_gate(REPO, window_s=60) == (True, "ok")
    # due giri: ciascuno guarda i container, i riavvii, il gateway da dentro e da fuori, in quest'ordine
    giro = ["compose_ps", "restart_counts", "deep", "porta"]
    assert b.nomi() == ["restart_counts", *giro, "sleep", *giro, "osservabile"]
    assert b.eventi[-1] == ("osservabile", ("gateway", "ocr", "bot"))
    assert b.avvisi == []


def test_i_giri_consecutivi_sono_quelli_della_costante(monkeypatch):
    for n in (1, 3):
        b = Banco(monkeypatch, ps=([SANO],), consecutivi=n)
        assert v.health_gate(REPO, window_s=60)[0] is True
        assert b.quante("compose_ps") == n


def test_le_sonde_ricevono_il_repo_e_l_ambiente_dell_update(monkeypatch):
    env = {"VPS1777_VERSION": "9.9.9"}
    b = Banco(monkeypatch, ps=([SANO],), consecutivi=1)
    v.health_gate(REPO, env=env, window_s=60)
    per_nome = {e[0]: e for e in b.eventi}
    assert per_nome["compose_ps"][1:] == ((REPO,), {"env": env, "all_states": True})
    assert per_nome["deep"][1:] == ((REPO,), {"env": env})
    assert per_nome["porta"][1:] == ((REPO,), {"env": env})
    assert per_nome["restart_counts"][1] == (REPO,)


def test_il_verde_con_l_ingresso_non_osservabile_lo_DICE_e_avvisa(monkeypatch):
    b = Banco(monkeypatch, ps=([SANO],), osservabile=(False, "il funnel non si vede da qui"))
    ok, perche = v.health_gate(REPO, window_s=60)
    assert ok is True
    assert perche == "ok — MA l'ingresso esterno non è stato verificato: il funnel non si vede da qui"
    assert len(b.avvisi) == 1 and "ZONA CIECA: il funnel non si vede da qui" in b.avvisi[0]


# ─────────────────────────────── i motivi del rosso, uno per uno ───────────────────────────────

@pytest.mark.parametrize("servizi, motivo", [
    ([SANO, USCITO], "archive-mcp: state=exited health=-"),
    ([IN_AVVIO, USCITO], "vps1777-nb-1: state=running health=starting"),     # il PRIMO malato, col Name se manca Service
    ([MALATO_SENZA_NOME], "?: state=running health=unhealthy"),
    ([{"Service": "x"}], "x: state= health=-"),                              # senza State non è running
])
def test_un_servizio_non_sano_e_il_motivo_e_non_si_interroga_il_gateway(monkeypatch, servizi, motivo):
    b = Banco(monkeypatch, ps=(servizi,))
    assert v.health_gate(REPO, window_s=12) == (False, motivo)
    assert b.quante("deep") == 0 and b.quante("porta") == 0
    assert b.quante("compose_ps") == 3          # 12 secondi, un giro ogni 5: si riprova fino alla fine


def test_il_gateway_che_non_risponde_da_dentro_e_il_motivo_e_da_fuori_non_si_guarda(monkeypatch):
    b = Banco(monkeypatch, ps=([SANO],), deep=(False,))
    assert v.health_gate(REPO, window_s=12) == (False, "gateway /health?deep=1 non risponde 200")
    assert b.quante("deep") == 3 and b.quante("porta") == 0


def test_sano_dentro_ma_irraggiungibile_da_fuori_NON_e_verde(monkeypatch):
    # H51: è la sola sonda che guarda da fuori. Senza, «healthy ma irraggiungibile» passerebbe.
    b = Banco(monkeypatch, ps=([SANO],), porta=((False, "la porta 8080 non risponde"),))
    assert v.health_gate(REPO, window_s=12) == (False, "irraggiungibile dall'host — la porta 8080 non risponde")
    assert b.quante("porta") == 3 and b.quante("osservabile") == 0


def test_nessun_servizio_in_elenco_non_e_verde_e_non_interroga_niente(monkeypatch):
    b = Banco(monkeypatch, ps=([],))
    assert v.health_gate(REPO, window_s=12) == (False, "timeout finestra health")
    assert b.quante("deep") == 0 and b.quante("porta") == 0


def test_con_l_elenco_vuoto_il_motivo_resta_l_ultimo_detto(monkeypatch):
    b = Banco(monkeypatch, ps=([USCITO], []))
    assert v.health_gate(REPO, window_s=12) == (False, "archive-mcp: state=exited health=-")
    assert b.quante("compose_ps") == 3


def test_la_finestra_a_zero_non_fa_nemmeno_un_giro(monkeypatch):
    b = Banco(monkeypatch, ps=([SANO],))
    assert v.health_gate(REPO, window_s=0) == (False, "timeout finestra health")
    assert b.nomi() == ["restart_counts"]       # solo la fotografia iniziale dei riavvii


# ─────────────────────────────── i giri consecutivi ───────────────────────────────

def test_un_giro_malato_in_mezzo_azzera_il_conto(monkeypatch):
    b = Banco(monkeypatch, ps=([SANO], [IN_AVVIO], [SANO]))
    assert v.health_gate(REPO, window_s=60) == (True, "ok")
    assert b.quante("compose_ps") == 4          # sano, malato, sano, sano: non «due sani in tutto»


def test_un_giro_senza_risposta_del_gateway_azzera_il_conto(monkeypatch):
    b = Banco(monkeypatch, ps=([SANO],), deep=(True, False, True))
    assert v.health_gate(REPO, window_s=60) == (True, "ok")
    assert b.quante("compose_ps") == 4


def test_un_giro_con_l_elenco_vuoto_azzera_il_conto(monkeypatch):
    b = Banco(monkeypatch, ps=([SANO], [], [SANO]))
    assert v.health_gate(REPO, window_s=60) == (True, "ok")
    assert b.quante("compose_ps") == 4


def test_fra_un_giro_e_l_altro_si_aspetta_l_intervallo(monkeypatch):
    b = Banco(monkeypatch, ps=([USCITO],))
    v.health_gate(REPO, window_s=12)
    assert [e for e in b.eventi if e[0] == "sleep"] == [("sleep", v.HEALTH_POLL_S)] * 3


# ─────────────────────────────── il restart-loop ───────────────────────────────

def test_piu_di_due_riavvii_dalla_fotografia_iniziale_chiude_subito(monkeypatch):
    b = Banco(monkeypatch, ps=([SANO],), riavvii=({"gw": 1}, {"gw": 4}))
    assert v.health_gate(REPO, window_s=60) == (False, "restart-loop: gw (restart 4)")
    # chiude al primo giro, anche se i container sembrano sani, senza interrogare il gateway
    assert b.quante("compose_ps") == 1 and b.quante("deep") == 0 and b.quante("sleep") == 0


def test_due_riavvii_in_piu_non_sono_ancora_un_loop(monkeypatch):
    Banco(monkeypatch, ps=([SANO],), riavvii=({"gw": 1}, {"gw": 3}))
    assert v.health_gate(REPO, window_s=60) == (True, "ok")


def test_un_container_che_non_c_era_nella_fotografia_parte_da_zero(monkeypatch):
    Banco(monkeypatch, ps=([SANO],), riavvii=({}, {"nuovo": 2}))
    assert v.health_gate(REPO, window_s=60)[0] is True
    Banco(monkeypatch, ps=([SANO],), riavvii=({}, {"nuovo": 3}))
    assert v.health_gate(REPO, window_s=60) == (False, "restart-loop: nuovo (restart 3)")


def test_il_restart_loop_vince_anche_su_un_servizio_malato(monkeypatch):
    Banco(monkeypatch, ps=([USCITO],), riavvii=({"gw": 0}, {"gw": 5}))
    assert v.health_gate(REPO, window_s=60) == (False, "restart-loop: gw (restart 5)")


# ─────────────────────────────── l'aggancio di collaudo ───────────────────────────────

def test_l_aggancio_di_collaudo_dice_no_senza_guardare_niente_e_avvisa(monkeypatch):
    b = Banco(monkeypatch, ps=([SANO],), collaudo="1")
    ok, perche = v.health_gate(REPO, window_s=60)
    assert ok is False and perche == "collaudo: fallimento forzato via VPS1777_COLLAUDO_HEALTH_KO"
    assert b.eventi == []                       # nemmeno la fotografia dei riavvii
    assert len(b.avvisi) == 1 and "VPS1777_COLLAUDO_HEALTH_KO=1" in b.avvisi[0]
    # la seconda volta nello stesso processo misura davvero, e non avvisa di nuovo
    assert v.health_gate(REPO, window_s=60) == (True, "ok")
    assert len(b.avvisi) == 1


@pytest.mark.parametrize("valore", ["0", "", "true", "11"])
def test_un_valore_diverso_da_1_non_accende_l_aggancio_e_non_lo_consuma(monkeypatch, valore):
    b = Banco(monkeypatch, ps=([SANO],), collaudo=valore)
    assert v.health_gate(REPO, window_s=60) == (True, "ok")
    assert v._COLLAUDO_KO_USATO is False and b.avvisi == []
