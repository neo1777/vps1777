"""Dal pulsante si installa l'ultima release, e chi è l'ultima lo dice GitHub (o il canale firmato) all'HOST.

La richiesta e la «latest nota» stanno nella stessa cartella, che scrive il gateway: confrontarle fra loro non ferma chi
le ha scritte tutte e due. Qui GitHub e il canale sono finti, la decisione è quella vera."""
from __future__ import annotations

import importlib.util
import json
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

_spec = importlib.util.spec_from_file_location("vps1777_cli_pulsante", Path(__file__).resolve().parents[1] / "vps1777.py")
v = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v)


@pytest.fixture
def mondo(tmp_path, monkeypatch):
    m = SimpleNamespace(repo=tmp_path, ultima={"tag_name": "v1.2.0"}, canale=None, per_nome={}, canale_tipo="stable",
                        chieste=[])
    (tmp_path / "onboarding").mkdir()
    monkeypatch.setattr(v, "latest_release", lambda repo: m.ultima)
    monkeypatch.setattr(v, "release_channel", lambda repo: m.canale_tipo)
    monkeypatch.setattr(v, "canale_per_update", lambda repo, **k: (m.canale, "" if m.canale else "scaduto"))

    def per_nome(tag):
        m.chieste.append(tag)
        if tag not in m.per_nome:
            raise urllib.error.HTTPError("u", 404, "no", None, None)
        return m.per_nome[tag]
    monkeypatch.setattr(v, "release_by_tag", per_nome)
    m.chiedi = lambda t, **k: v._update_release(tmp_path, t, **{"dal_pulsante": True, **k})
    return m


def _passo(m) -> dict:
    return json.loads((m.repo / "onboarding" / "update_progress.json").read_text())


def test_l_ultima_passa(mondo):
    assert mondo.chiedi("1.2.0") == {"tag_name": "v1.2.0"} and mondo.chieste == []


@pytest.mark.parametrize("target", ["1.3.0-rc1", "1.1.9", "9.9.9"])
def test_una_versione_che_non_e_l_ultima_si_rifiuta_e_il_pannello_lo_sa(mondo, target, capsys):
    """Esistono tutte e tre per nome, e la «latest nota» del gateway direbbe la stessa cosa della richiesta."""
    mondo.per_nome = {f"v{target}": {"tag_name": f"v{target}"}}
    with pytest.raises(SystemExit) as e:
        mondo.chiedi(target)
    assert e.value.code == 1 and mondo.chieste == []
    assert (_passo(mondo)["step_name"], _passo(mondo)["status"]) == ("intent", "failed")
    assert "update --version" in capsys.readouterr().err


def test_con_la_cache_di_github_indietro_vale_il_canale_firmato(mondo):
    mondo.ultima, mondo.canale = {"tag_name": "v1.1.0"}, {"latest": "1.2.0"}
    mondo.per_nome = {"v1.2.0": {"tag_name": "v1.2.0"}}
    assert mondo.chiedi("1.2.0")["tag_name"] == "v1.2.0"


@pytest.mark.parametrize("rel", [{"tag_name": "v1.2.0", "prerelease": True}, {"tag_name": "v1.2.0", "draft": True}, None])
def test_una_ritirata_non_passa_neanche_dal_canale_firmato(mondo, rel):
    mondo.ultima, mondo.canale = {"tag_name": "v1.1.0"}, {"latest": "1.2.0"}
    mondo.per_nome = {"v1.2.0": rel} if rel else {}
    with pytest.raises(SystemExit):
        mondo.chiedi("1.2.0")
    assert _passo(mondo)["status"] == "failed", "una release sparita è un rifiuto, non «GitHub irraggiungibile»"


def test_senza_rete_non_si_installa(mondo, monkeypatch):
    def giu(repo):
        raise urllib.error.URLError("giù")
    monkeypatch.setattr(v, "latest_release", giu)
    with pytest.raises(SystemExit):
        mondo.chiedi("1.2.0")


def test_da_terminale_si_sceglie_ancora_quello_che_si_vuole(mondo):
    mondo.per_nome = {"v1.1.9": {"tag_name": "v1.1.9"}}
    assert mondo.chiedi("1.1.9", dal_pulsante=False)["tag_name"] == "v1.1.9"


def _caduta(ore: float | None) -> dict:
    at = "ieri" if ore is None else (datetime.now(timezone.utc) - timedelta(hours=ore)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"history": [{"event": "rolled_back", "from": "1.2.0", "to": "1.1.0", "at": at}]}


@pytest.mark.parametrize("ore, dal_pulsante, passa", [(1, True, False), (23, True, False), (25, True, True),
                                                       (None, True, False), (1, False, True)])
def test_una_versione_gia_caduta_qui_dal_pulsante_una_volta_al_giorno(mondo, ore, dal_pulsante, passa):
    args = SimpleNamespace(from_intent="x" if dal_pulsante else None, eta_minima=None)

    def giro():
        return v._update_da_installare(mondo.repo, args, "1.2.0", {"tag_name": "v1.2.0"}, "1.2.0", "1.1.0", _caduta(ore))
    if passa:
        assert giro() is True
        return
    with pytest.raises(SystemExit):
        giro()
    assert "tornata indietro" in _passo(mondo)["detail"]


def test_il_giro_vero_dice_da_dove_viene_la_richiesta():
    """Il cablaggio: senza, la decisione qui sopra non verrebbe mai chiesta."""
    import inspect
    assert "dal_pulsante=bool(args.from_intent)" in inspect.getsource(v.cmd_update)
