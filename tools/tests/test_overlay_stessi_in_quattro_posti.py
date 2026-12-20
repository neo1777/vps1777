"""La regola «quali overlay di compose per quali feature» sta in quattro posti: devono dire lo stesso.

  · `deploy.sh`            tre `case` su $FEATURES, più la regola di caddy-dns01
  · `setup.sh`             gli stessi `case`
  · `installer/engine.py`  `Deployer._OPS_PROFILES` e `_compose_cmd`
  · `tools/vps1777.py`     `OPS_COMPOSE_FEATURES` e `compose_cmd` (update, rollback, health-gate)

E un quinto posto, che non calcola overlay ma li ELENCA: la guardia del ripiego di
`deploy.sh --apply` (`apply_come_riavviare`), che si ferma se l'installazione dichiara una
feature con un overlay. L'elenco deve essere lo stesso (ultima prova del file).

Ognuno porta un commento che nomina gli altri («la stessa mappa di…»), ma niente lo provava.
Se divergono, un'installazione nasce con uno stack e il primo aggiornamento gliene dà un altro:
il contenitore dei backup che sparisce, o Caddy ricreato senza la sua configurazione.

Questa prova non legge i quattro testi: li FA GIRARE, per ogni combinazione di feature e di
ingresso, e confronta ciò che esce. Misura il comportamento di oggi (13/12/2026), prima che
`deploy.sh --apply` cominci a dipendere dalla CLI.

La differenza DICHIARATA, e tenuta ferma qui sotto: con `caddy-dns01` e un ingresso che non è
caddy i tre installatori avvisano e proseguono senza l'overlay (lo stack sta nascendo), la CLI
rifiuta (lo stack esiste già, e l'overlay ridefinirebbe un servizio spento).
"""
from __future__ import annotations

import importlib.util
import itertools
import re
import subprocess
import sys
import types
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]


def _carica(nome: str, percorso: Path):
    spec = importlib.util.spec_from_file_location(nome, percorso)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


sys.modules.setdefault("paramiko", types.ModuleType("paramiko"))   # serve solo il calcolo
cli = _carica("vps1777_cli_overlay", _ROOT / "tools" / "vps1777.py")
engine = _carica("installer_engine_overlay", _ROOT / "installer" / "engine.py")

CON_OVERLAY = ("backup", "portainer", "caddy-dns01")
INGRESSI = ("tailscale", "caddy", "cloudflared")
# ogni sottoinsieme delle feature con overlay, con e senza una feature che overlay non ne ha
COMBINAZIONI = [tuple(scelte) + extra
                for n in range(len(CON_OVERLAY) + 1)
                for scelte in itertools.combinations(CON_OVERLAY, n)
                for extra in ((), ("autoupdate",))]
CASI = [(feats, ingresso, token)
        for feats in COMBINAZIONI for ingresso in INGRESSI for token in (True, False)]


def _atteso(feats: tuple[str, ...], ingresso: str, token: bool) -> tuple[set[str], set[str]]:
    """La regola, scritta una volta qui come la dicono i commenti dei quattro posti."""
    file, profili = set(), set()
    for f in ("backup", "portainer"):
        if f in feats:
            file.add(f"compose.ops.{f}.yaml")
            profili.add(f"ops.{f}")
    if "caddy-dns01" in feats and ingresso == "caddy" and token:
        file.add("compose.ops.caddy-dns01.yaml")           # nessun profilo suo
    return file, profili


def _dal_comando(testo: str) -> tuple[set[str], set[str]]:
    """Gli overlay opzionali e i loro profili dentro una riga di compose (o un pezzo)."""
    return (set(re.findall(r"compose\.ops\.[a-z0-9-]+\.yaml", testo)),
            set(re.findall(r"--profile[= ]+(ops\.[a-z0-9-]+)", testo)))


def _valore(feats: tuple[str, ...]) -> str:
    return ",".join(feats) or "none"


def _pezzo(file: str, da: str, fino_a: str) -> str:
    testo = (_ROOT / file).read_text(encoding="utf-8")
    assert testo.count(da) == 1 and testo.count(fino_a) == 1, f"{file}: i due capi non sono unici"
    return testo[testo.index(da):testo.index(fino_a)]


_DEPLOY = _pezzo("deploy.sh", 'OPS_FILES=""; OPS_PROFILES=""\n', "# Persisto lo stato dichiarato in .env")
_SETUP = _pezzo("setup.sh", "OPS_PROFILI=()\n", "# ── L'URL CHE CHI INSTALLA HA IN MANO ADESSO")


def _bash(script: str, cwd: Path) -> str:
    r = subprocess.run(["bash", "-c", "set -euo pipefail\n" + script], cwd=cwd,
                       capture_output=True, text=True, timeout=20)
    assert r.returncode == 0, r.stderr
    return r.stdout


def _deploy_sh(feats, ingresso, token, tmp_path) -> tuple[set[str], set[str]]:
    uscita = _bash(f'''warn() {{ :; }}
SSH() {{ [ "{int(token)}" = 1 ]; }}        # la sola chiamata è il `test -s` del token sulla VPS
FEATURES='{_valore(feats)}'; INGRESS='{ingresso}'; DEV_BUILD=0
OPERATOR_USER=operatore; REMOTE_DIR=/srv/prova
{_DEPLOY}
printf '%s %s\\n' "$OPS_FILES" "$OPS_PROFILES"
''', tmp_path)
    return _dal_comando(uscita)


def _setup_sh(feats, ingresso, token, tmp_path) -> tuple[set[str], set[str]]:
    (tmp_path / "secrets").mkdir(exist_ok=True)
    f = tmp_path / "secrets" / "cf_api_token.txt"
    f.write_text("gettone-finto\n" if token else "", encoding="utf-8")
    uscita = _bash(f'''warn() {{ :; }}
FEATURES='{_valore(feats)}'; INGRESS_PROFILE='ingress.{ingresso}'; DEV_BUILD=0
COMPOSE_FILES=()
{_SETUP}
printf '%s %s\\n' "${{COMPOSE_FILES[*]:-}}" "${{OPS_PROFILI[*]:-}}"
''', tmp_path)
    return _dal_comando(uscita)


def _engine_py(feats, ingresso, token) -> tuple[set[str], set[str]]:
    d = object.__new__(engine.Deployer)            # senza connessione: serve solo il calcolo
    d.result = {"FEATURES": _valore(feats)}
    d._dns01_token = token
    return _dal_comando(d._compose_cmd(ingresso))


def _cli(feats, ingresso, monkeypatch) -> tuple[set[str], set[str]]:
    monkeypatch.setattr(cli, "env_read", lambda repo: {"VPS1777_FEATURES": _valore(feats),
                                                       "INGRESS_PROFILE": f"ingress.{ingresso}"})
    monkeypatch.setattr(cli, "warn", lambda m: None)
    return _dal_comando(" ".join(cli.compose_cmd(Path("/srv/prova"))))


@pytest.mark.parametrize("feats, ingresso, token", CASI)
def test_i_tre_installatori_danno_gli_stessi_overlay(feats, ingresso, token, tmp_path):
    atteso = _atteso(feats, ingresso, token)
    assert _deploy_sh(feats, ingresso, token, tmp_path) == atteso, "deploy.sh"
    assert _setup_sh(feats, ingresso, token, tmp_path) == atteso, "setup.sh"
    assert _engine_py(feats, ingresso, token) == atteso, "installer/engine.py"


@pytest.mark.parametrize("feats, ingresso", [(f, i) for f in COMBINAZIONI for i in INGRESSI])
def test_la_cli_da_gli_stessi_overlay_degli_installatori(feats, ingresso, monkeypatch):
    """La CLI non guarda se il token c'è (lo stack esiste già: se l'overlay è dichiarato lo
    monta), quindi si confronta col caso «token presente»."""
    if "caddy-dns01" in feats and ingresso != "caddy":
        # la differenza dichiarata: gli installatori proseguono senza, la CLI rifiuta
        monkeypatch.setattr(cli, "env_read", lambda repo: {
            "VPS1777_FEATURES": _valore(feats), "INGRESS_PROFILE": f"ingress.{ingresso}"})
        with pytest.raises(SystemExit):
            cli.compose_cmd(Path("/srv/prova"))
        return
    assert _cli(feats, ingresso, monkeypatch) == _atteso(feats, ingresso, True)


def test_i_quattro_posti_conoscono_le_stesse_feature_con_overlay():
    """Una feature aggiunta in un posto solo: la prova sopra non la vedrebbe (non la prova
    nessuno). Qui si contano i nomi."""
    assert set(cli.OPS_COMPOSE_FEATURES) == set(CON_OVERLAY)
    assert set(engine.Deployer._OPS_PROFILES) == set(CON_OVERLAY)
    assert cli.OPS_COMPOSE_FEATURES == engine.Deployer._OPS_PROFILES
    for pezzo in (_DEPLOY, _SETUP):
        assert set(re.findall(r"compose\.ops\.([a-z0-9-]+)\.yaml", pezzo)) == set(CON_OVERLAY)
    # il quinto posto: l'elenco nella guardia del ripiego di `deploy.sh --apply`
    guardia = re.search(r"^apply_come_riavviare\(\) \{.*?^\}\n", (_ROOT / "deploy.sh").read_text(
        encoding="utf-8"), re.M | re.S)
    assert guardia, "apply_come_riavviare non trovata in deploy.sh"
    (riga,) = [x for x in guardia.group(0).splitlines() if x.strip().startswith("*,")]
    assert set(re.findall(r"\*,([a-z0-9-]+),\*", riga)) == set(CON_OVERLAY), (
        "la guardia del ripiego di --apply elenca altre feature con overlay")
    presenti = {p.name for p in _ROOT.glob("compose.ops.*.yaml")}
    assert presenti == {f"compose.ops.{f}.yaml" for f in CON_OVERLAY}, (
        "un overlay sul disco che i quattro posti non conoscono, o il contrario")


def test_i_valori_scritti_con_gli_spazi_si_leggono_uguale(tmp_path, monkeypatch):
    """«backup, portainer» con lo spazio: la CLI toglie gli spazi a ogni voce, e gli
    installatori devono fare lo stesso prima dei loro `case`."""
    atteso = _atteso(("backup", "portainer"), "tailscale", True)
    d = object.__new__(engine.Deployer)
    d.result = {"FEATURES": "backup, portainer"}
    d._dns01_token = True
    assert _dal_comando(d._compose_cmd("tailscale")) == atteso
    monkeypatch.setattr(cli, "env_read", lambda repo: {"VPS1777_FEATURES": "backup, portainer",
                                                       "INGRESS_PROFILE": "ingress.tailscale"})
    assert _dal_comando(" ".join(cli.compose_cmd(Path("/srv/prova")))) == atteso
