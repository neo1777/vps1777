"""`vps1777 up`: riavvia lo stack che c'è, con gli overlay delle feature dichiarate (13/12/2026).

Perché esiste: `deploy.sh --apply`, dopo un salvataggio dal pannello, riavviava componendo a
mano «compose.yaml + ingresso» e basta. Il contenitore dei backup restava fuori dal modello, e
con `caddy-dns01` Caddy sarebbe stato ricreato senza la sua configurazione. La regola «quali
overlay per quali feature» la CLI la applica già a ogni update e rollback (`compose_cmd`): invece
di una quinta copia in `--apply`, un comando che fa passare il riavvio dalla stessa strada.

Che cosa NON fa, e le prove lo tengono fermo: non scarica immagini e non cambia versione.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("vps1777_cli_up", _ROOT / "tools" / "vps1777.py")
v = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v)

REPO = Path("/srv/prova")


@pytest.fixture
def banco(monkeypatch):
    fatti: list = []
    stato = SimpleNamespace(esito=0, env={"VPS1777_FEATURES": "backup,autoupdate",
                                          "INGRESS_PROFILE": "ingress.tailscale"})
    monkeypatch.setattr(v, "env_read", lambda repo: stato.env)
    monkeypatch.setattr(v, "_lock_o_riprova_dopo", lambda repo, msg: fatti.append("lucchetto") or object())
    monkeypatch.setattr(v, "permessi_servizi", lambda repo: fatti.append("permessi"))

    def corri(cmd, **k):
        fatti.append(list(cmd))
        return SimpleNamespace(returncode=stato.esito, stdout="", stderr="")
    monkeypatch.setattr(v, "run", corri)
    for nome in ("ok", "warn", "log"):
        monkeypatch.setattr(v, nome, lambda m: None)
    return fatti, stato


def _comandi(fatti) -> list[list[str]]:
    return [x for x in fatti if isinstance(x, list)]


def test_riavvia_con_gli_overlay_delle_feature_dichiarate(banco):
    fatti, _ = banco
    assert v.cmd_up(REPO, SimpleNamespace()) == 0
    (cmd,) = _comandi(fatti)
    testo = " ".join(cmd)
    assert cmd[:2] == ["docker", "compose"] and cmd[-4:] == ["up", "-d", "--pull", "never"]
    assert "compose.ops.backup.yaml" in testo and "--profile ops.backup" in testo
    assert "compose.ingress.tailscale.yaml" in testo and "--profile ingress.tailscale" in testo
    assert cmd == [*v.compose_cmd(REPO), "up", "-d", "--pull", "never"]      # la strada di update


def test_prima_il_lucchetto_poi_i_permessi_poi_il_riavvio(banco):
    fatti, _ = banco
    v.cmd_up(REPO, SimpleNamespace())
    assert fatti[:2] == ["lucchetto", "permessi"] and isinstance(fatti[2], list)


def test_non_scarica_e_non_cambia_versione(banco, monkeypatch):
    """Un solo comando, `up`, con `--pull never`; nessun `pull`, nessun `down`, e lo stato del
    canale di aggiornamento non si tocca."""
    fatti, _ = banco
    scritti: list = []
    monkeypatch.setattr(v, "state_save", lambda *a, **k: scritti.append(a))
    monkeypatch.setattr(v, "env_write", lambda *a, **k: scritti.append(a), raising=False)
    v.cmd_up(REPO, SimpleNamespace())
    assert len(_comandi(fatti)) == 1 and scritti == []
    assert "pull" not in _comandi(fatti)[0][:-2] and "down" not in _comandi(fatti)[0]


@pytest.mark.parametrize("esito", [1, 3, 125])
def test_il_codice_d_uscita_di_compose_arriva_a_chi_chiama(banco, esito):
    """`deploy.sh --apply` deve poter dire «il riavvio è fallito»: un `up` che fallisce e torna
    zero farebbe stampare «servizi riavviati»."""
    _, stato = banco
    stato.esito = esito
    assert v.cmd_up(REPO, SimpleNamespace()) == esito


def test_con_un_ingresso_incoerente_rifiuta_come_update(banco):
    _, stato = banco
    stato.env = {"VPS1777_FEATURES": "caddy-dns01", "INGRESS_PROFILE": "ingress.tailscale"}
    with pytest.raises(SystemExit):
        v.cmd_up(REPO, SimpleNamespace())


def test_il_comando_e_nell_elenco_e_nell_aiuto(capsys):
    sorgente = (_ROOT / "tools" / "vps1777.py").read_text(encoding="utf-8")
    assert 'sub.add_parser("up"' in sorgente and '"up": cmd_up' in sorgente
    # `deploy.sh --apply` capisce se la CLI sulla VPS ha il comando leggendo l'aiuto: la riga
    # deve cominciare col nome, rientrato, come le altre
    aiuto = v.build_parser().format_help()
    assert any(r.split()[:1] == ["up"] for r in aiuto.splitlines())


def test_una_riga_delle_feature_presente_e_vuota_vale_nessuna_feature(monkeypatch):
    """`deploy.sh --apply`, davanti a una CLI senza `up`, tratta la riga VUOTA come «nessun
    overlay» e la riga ASSENTE come i default (che hanno backup). Vale solo finché la CLI le
    legge allo stesso modo: questa prova lo tiene fermo."""
    monkeypatch.setattr(v, "env_read", lambda repo: {"VPS1777_FEATURES": ""})
    assert v.enabled_features(REPO) == set()
    monkeypatch.setattr(v, "env_read", lambda repo: {})
    assert "backup" in v.enabled_features(REPO)
    monkeypatch.setattr(v, "env_read", lambda repo: {"VPS1777_FEATURES": "autoupdate, backup"})
    assert v.enabled_features(REPO) == {"autoupdate", "backup"}
