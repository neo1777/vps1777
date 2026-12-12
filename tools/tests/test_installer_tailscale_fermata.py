"""La fermata dell'installatore quando Tailscale non si è installato (H113) — `installer/engine.py`.

Perché esiste: con H113 l'installatore mette Tailscale con lo strumento del repo
(`tools/tailscale-installa.sh`), e lo strumento PUÒ fermarsi apposta (la chiave dei
pacchetti non è più quella registrata). In quel caso l'installatore lo deve dire forte
e NON deve proseguire col login: niente file con la auth-key sulla VPS, niente
`tailscale up`. Fino a questo file la fermata stava in piedi sulla sola lettura
(rilievo di Sagoma su 6ff10b5).

Che cosa prova e che cosa no. La prova 1 esercita la LOGICA della fermata con `_stream`
e `_run_capture` finti: nella scala «eseguito / sostituito» è SOSTITUITO, e non dice
niente sull'installazione vera, che si prova in contenitore
(`test-tailscale-installa.sh`) e su una macchina. La prova 2 guarda la struttura: il
metodo che installa è un generatore che RESTITUISCE l'esito; chiamato con un `for`
invece che con `yield from` l'esito andrebbe perso in silenzio e il login partirebbe.

`paramiko` è stubbato come negli altri test dell'installatore.
"""
from __future__ import annotations

import ast
import importlib.util
import sys
import types
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_ENGINE = _ROOT / "installer" / "engine.py"

sys.modules.setdefault("paramiko", types.ModuleType("paramiko"))
_spec = importlib.util.spec_from_file_location("installer_engine_ts", _ENGINE)
eng = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(eng)


class _Finto:
    """Il minimo per consumare `step_tailscale_host` senza una VPS."""
    step_tailscale_host = eng.Deployer.step_tailscale_host
    _ts_installa_dal_repository = eng.Deployer._ts_installa_dal_repository

    def __init__(self, tailscale_presente: bool):
        self.presente = tailscale_presente
        self.comandi: list[str] = []
        self.production = True
        self.result: dict = {}

    def _stream(self, cmd, label="", stdin_script=None):
        self.comandi.append(cmd)
        self.strumento = stdin_script
        return iter(())

    def _run_capture(self, cmd):
        self.comandi.append(cmd)
        if cmd.startswith("command -v tailscale"):
            return "/usr/bin/tailscale\n" if self.presente else ""
        raise _OltreLaFermata(cmd)


class _OltreLaFermata(Exception):
    """Il flusso è andato oltre il controllo: è ciò che il caso «presente» deve fare."""


_P = {"ts_authkey": "chiave-" + "finta", "ts_hostname": "prova"}


def test_senza_tailscale_si_dice_forte_e_non_si_prosegue_col_login():
    f = _Finto(tailscale_presente=False)
    righe = list(f.step_tailscale_host(_P, "tailscale"))
    assert any("TAILSCALE NON È STATO INSTALLATO" in r for r in righe), righe
    dopo = [c for c in f.comandi if "tailscale up" in c or "mktemp" in c or "systemctl" in c]
    assert not dopo, f"dopo la fermata non deve partire niente del login: {dopo}"
    assert f.production is False


def test_lo_strumento_viaggia_sullo_stdin_ed_e_quello_del_repo():
    f = _Finto(tailscale_presente=False)
    list(f.step_tailscale_host(_P, "tailscale"))
    atteso = (_ROOT / "tools" / "tailscale-installa.sh").read_text(encoding="utf-8")
    assert f.strumento == atteso
    assert not any("tailscale.com/install.sh" in c for c in f.comandi)


def test_con_tailscale_presente_il_flusso_va_oltre_la_fermata():
    """Il caso che deve PASSARE: senza, una fermata messa sempre farebbe verde la prova sopra."""
    f = _Finto(tailscale_presente=True)
    try:
        list(f.step_tailscale_host(_P, "tailscale"))
    except _OltreLaFermata as e:
        assert "systemctl enable --now tailscaled" in str(e)
    else:
        raise AssertionError("con tailscale presente il flusso doveva proseguire")


def test_l_esito_dell_installazione_non_si_puo_perdere():
    """Ogni chiamata a `_ts_installa_dal_repository` è un `yield from` usato in una condizione."""
    albero = ast.parse(_ENGINE.read_text(encoding="utf-8"))
    padri = {figlio: nodo for nodo in ast.walk(albero) for figlio in ast.iter_child_nodes(nodo)}
    chiamate = [n for n in ast.walk(albero)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr == "_ts_installa_dal_repository"]
    assert chiamate, "il metodo non è più chiamato: questa prova non presidia più niente"
    for c in chiamate:
        yf = padri.get(c)
        assert isinstance(yf, ast.YieldFrom), f"riga {c.lineno}: va chiamato con `yield from`"
        nodo = yf
        while nodo in padri and not isinstance(nodo, ast.stmt):
            nodo = padri[nodo]
        in_condizione = isinstance(nodo, (ast.If, ast.While, ast.Assign, ast.Return))
        assert in_condizione, f"riga {c.lineno}: l'esito del `yield from` non è usato"
