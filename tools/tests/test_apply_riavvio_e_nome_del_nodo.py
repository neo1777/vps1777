"""`deploy.sh --apply`: come riavvia e che nome dà al nodo, con una VPS finta (13/12/2026).

Visto su una macchina di prova il 12/12/2026: dopo un salvataggio dal pannello `--apply`
riavviava con «compose.yaml + ingresso» e basta (il contenitore dei backup restava orfano; con
caddy-dns01 Caddy sarebbe stato ricreato senza la sua configurazione), e dava al nodo Tailscale
il nome del PC o il default invece di quello scritto nel `.env` della VPS.

Le tre funzioni (`apply_come_riavviare`, `apply_riavvia`, `apply_nome_del_nodo`) stanno fuori
dal ramo `--apply` proprio per poter girare qui da sole: `SSH` e `SSHT` eseguono in locale,
contro un `.env` finto e una CLI finta messa nel PATH.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
DEPLOY = (_ROOT / "deploy.sh").read_text(encoding="utf-8")


def _funzione(nome: str) -> str:
    m = re.search(rf"^{nome}\(\) \{{.*?^\}}\n", DEPLOY, re.M | re.S)
    assert m, f"{nome} non trovata in deploy.sh"
    return m.group(0)


def _riga(nome: str) -> str:
    m = re.search(rf"^{nome}=.*$", DEPLOY, re.M)
    assert m, nome
    return m.group(0)


PEZZI = "\n".join([_riga("RE_NOME_HOST"), _riga("RE_FEATURES"), _funzione("forma_valida"),
                   _funzione("env_remoto"), _funzione("apply_nome_del_nodo"),
                   _funzione("apply_come_riavviare"), _funzione("apply_riavvia")])

AIUTO_CON_UP = """positional arguments:
    update              aggiorna alla release più recente
    up                  riavvia lo stack che c'è
    version             versioni deployate
"""
AIUTO_SENZA_UP = """positional arguments:
    update              aggiorna alla release più recente (non scarica due volte: up to date)
    version             versioni deployate
"""


class Vps:
    """Una cartella che fa da VPS: `.env`, una CLI finta, e il registro di ciò che è stato lanciato."""

    def __init__(self, tmp: Path, *, env: str, aiuto: str | None, esito_up: int = 0):
        self.tmp, self.registro = tmp, tmp / "lanciati.txt"
        (tmp / "vps1777").mkdir()
        (tmp / "vps1777" / ".env").write_text(env, encoding="utf-8")
        (tmp / "vps1777" / "tools").mkdir()
        (tmp / "vps1777" / "tools" / "permessi-servizi.sh").write_text("exit 0\n", encoding="utf-8")
        (tmp / "bin").mkdir()
        cli = tmp / "bin" / "vps1777"
        if aiuto is not None:                           # None = sulla VPS la CLI non c'è proprio
            (tmp / "aiuto.txt").write_text(aiuto, encoding="utf-8")
            cli.write_text(f'''#!/usr/bin/env bash
echo "cli $*" >> "{self.registro}"
case "$1" in
  help) cat "{tmp}/aiuto.txt" ;;
  up)   exit {esito_up} ;;
  *)    exit 2 ;;
esac
''', encoding="utf-8")
            cli.chmod(0o755)

    def lancia(self, corpo: str, ambiente: str = "") -> subprocess.CompletedProcess:
        script = f'''set -uo pipefail
export HOME="{self.tmp}" PATH="{self.tmp}/bin:$PATH"
OPERATOR_USER=operatore; REMOTE_DIR="{self.tmp}/vps1777"
COMPOSE_CMD="echo COMPOSE-DI-PRIMA"
warn() {{ echo "AVVISO: $*"; }}
die()  {{ echo "FERMO: $*"; exit 9; }}
_in_locale() {{                      # ciò che andrebbe alla VPS, eseguito qui
  local c="${{1#sudo -u operatore }}"
  c="${{c//bash -lc/bash -c}}"
  echo "ssh $c" >> "{self.registro}"
  bash -c "$c"
}}
SSH()  {{ _in_locale "$@"; }}
SSHT() {{ _in_locale "$@"; }}
{ambiente}
{PEZZI}
{corpo}
'''
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)

    def lanciati(self) -> str:
        return self.registro.read_text(encoding="utf-8") if self.registro.exists() else ""


def _decidi_e_riavvia(vps: Vps) -> subprocess.CompletedProcess:
    return vps.lancia('apply_come_riavviare; echo "MODO=$APPLY_RIAVVIO"; apply_riavvia; echo RIAVVIATO')


# ───── come riavviare ─────

@pytest.mark.parametrize("features", ["backup,autoupdate", "backup,portainer", "caddy-dns01", "none"])
def test_se_la_cli_ha_up_si_usa_quello_e_non_il_comando_di_prima(tmp_path, features):
    vps = Vps(tmp_path, env=f"VPS1777_FEATURES={features}\n", aiuto=AIUTO_CON_UP)
    r = _decidi_e_riavvia(vps)
    assert r.returncode == 0 and "MODO=up" in r.stdout and "RIAVVIATO" in r.stdout
    assert "cli up" in vps.lanciati()
    assert "COMPOSE-DI-PRIMA" not in r.stdout and "COMPOSE-DI-PRIMA" not in vps.lanciati()


@pytest.mark.parametrize("esito", [1, 3, 75])
def test_un_up_che_fallisce_ferma_e_non_fa_scattare_il_ripiego(tmp_path, esito):
    """Il ripiego nasconderebbe il guasto vero rilanciando senza overlay."""
    vps = Vps(tmp_path, env="VPS1777_FEATURES=backup\n", aiuto=AIUTO_CON_UP, esito_up=esito)
    r = _decidi_e_riavvia(vps)
    assert r.returncode == 9 and "FERMO: riavvio fallito" in r.stdout and "RIAVVIATO" not in r.stdout
    assert "COMPOSE-DI-PRIMA" not in r.stdout and "COMPOSE-DI-PRIMA" not in vps.lanciati()
    assert vps.lanciati().count("cli up") == 1


@pytest.mark.parametrize("env", ["VPS1777_FEATURES=backup,autoupdate\n", "VPS1777_FEATURES=portainer\n",
                                 "VPS1777_FEATURES=autoupdate,caddy-dns01\n",
                                 "ALTRO=1\n",                 # riga assente: valgono i default, con backup
                                 "VPS1777_FEATURES=backup  # il default\n"])
def test_cli_vecchia_e_overlay_dichiarati_ci_si_ferma_prima_di_scrivere(tmp_path, env):
    vps = Vps(tmp_path, env=env, aiuto=AIUTO_SENZA_UP)
    r = _decidi_e_riavvia(vps)
    assert r.returncode == 9 and "FERMO:" in r.stdout and "vps1777 update" in r.stdout
    assert "Non ho scritto niente" in r.stdout
    assert "MODO=" not in r.stdout and "COMPOSE-DI-PRIMA" not in r.stdout


@pytest.mark.parametrize("env", ["VPS1777_FEATURES=none\n", "VPS1777_FEATURES=autoupdate\n",
                                 "VPS1777_FEATURES=\n"])
def test_cli_vecchia_senza_overlay_il_comando_di_prima_e_lo_si_dice(tmp_path, env):
    vps = Vps(tmp_path, env=env, aiuto=AIUTO_SENZA_UP)
    r = _decidi_e_riavvia(vps)
    assert r.returncode == 0 and "MODO=ripiego" in r.stdout and "RIAVVIATO" in r.stdout
    assert "AVVISO: La CLI sulla VPS è più vecchia" in r.stdout
    assert "COMPOSE-DI-PRIMA up -d" in r.stdout and "cli up" not in vps.lanciati()


def test_senza_cli_sulla_vps_vale_come_cli_vecchia(tmp_path):
    vps = Vps(tmp_path, env="VPS1777_FEATURES=backup\n", aiuto=None)
    assert _decidi_e_riavvia(vps).returncode == 9
    altra = tmp_path / "altra"
    altra.mkdir()
    vps2 = Vps(altra, env="VPS1777_FEATURES=none\n", aiuto=None)
    assert "MODO=ripiego" in _decidi_e_riavvia(vps2).stdout


def test_la_parola_up_dentro_una_frase_dell_aiuto_non_basta(tmp_path):
    """`AIUTO_SENZA_UP` contiene «up to date» in una descrizione: il comando si riconosce dalla
    riga che COMINCIA col suo nome."""
    vps = Vps(tmp_path, env="VPS1777_FEATURES=none\n", aiuto=AIUTO_SENZA_UP)
    assert "MODO=ripiego" in _decidi_e_riavvia(vps).stdout


@pytest.mark.parametrize("valore", ["backup;id", "backup$(id)", "BACKUP", "backup`id`", "a b"])
def test_un_valore_malformato_delle_feature_non_arriva_in_un_comando(tmp_path, valore):
    vps = Vps(tmp_path, env=f"VPS1777_FEATURES={valore}\n", aiuto=AIUTO_SENZA_UP)
    r = _decidi_e_riavvia(vps)
    # «a b» perde lo spazio nella lettura (come fa la CLI) e diventa «ab», che è una forma
    # valida senza overlay: gli altri si fermano sulla forma
    if valore == "a b":
        assert "MODO=ripiego" in r.stdout
    else:
        assert r.returncode == 9 and "non valido" in r.stdout and "MODO=" not in r.stdout


# ───── il nome del nodo ─────

def _nome(vps: Vps, ambiente: str = "") -> subprocess.CompletedProcess:
    return vps.lancia('apply_nome_del_nodo; echo "NOME=$TS_HOSTNAME"', ambiente)


def test_senza_niente_dal_pc_vale_il_nome_scritto_sulla_vps(tmp_path):
    vps = Vps(tmp_path, env="TS_HOSTNAME=casa-mia\n", aiuto=AIUTO_CON_UP)
    r = _nome(vps)
    assert r.returncode == 0 and "NOME=casa-mia" in r.stdout and "AVVISO" not in r.stdout


def test_senza_niente_da_nessuna_parte_vale_il_default(tmp_path):
    vps = Vps(tmp_path, env="ALTRO=1\n", aiuto=AIUTO_CON_UP)
    assert "NOME=vps1777" in _nome(vps).stdout


def test_l_ambiente_del_pc_vince_e_se_cambia_il_nome_lo_si_dice_prima(tmp_path):
    vps = Vps(tmp_path, env="TS_HOSTNAME=casa-mia\n", aiuto=AIUTO_CON_UP)
    r = _nome(vps, "TS_HOSTNAME=ufficio")
    assert "NOME=ufficio" in r.stdout
    assert "AVVISO: Il nodo Tailscale passa da «casa-mia»" in r.stdout and "«ufficio»" in r.stdout
    assert r.stdout.index("AVVISO") < r.stdout.index("NOME=")


def test_lo_stesso_nome_dalle_due_parti_non_avvisa(tmp_path):
    vps = Vps(tmp_path, env="TS_HOSTNAME=casa-mia\n", aiuto=AIUTO_CON_UP)
    r = _nome(vps, "TS_HOSTNAME=casa-mia")
    assert "NOME=casa-mia" in r.stdout and "AVVISO" not in r.stdout


@pytest.mark.parametrize("env, ambiente", [
    ("TS_HOSTNAME=casa;id\n", ""), ("TS_HOSTNAME=$(id)\n", ""), ("TS_HOSTNAME=-inizio\n", ""),
    ("TS_HOSTNAME=casa-mia\n", "TS_HOSTNAME='uff;icio'"),
])
def test_un_nome_malformato_non_arriva_a_tailscale_up(tmp_path, env, ambiente):
    vps = Vps(tmp_path, env=env, aiuto=AIUTO_CON_UP)
    r = _nome(vps, ambiente)
    assert r.returncode == 9 and "non valido" in r.stdout and "NOME=" not in r.stdout


# ───── che il ramo --apply le usi davvero, nell'ordine giusto ─────

def _ramo_apply() -> str:
    inizio = DEPLOY.index('if [ "$APPLY_MODE" = "1" ]; then')
    return DEPLOY[inizio:DEPLOY.index("# ═══════════════════════════════════════════ 2. CONFIG")]


def test_il_ramo_apply_decide_prima_di_scrivere_e_riavvia_con_la_funzione():
    ramo = _ramo_apply()
    # la CHIAMATA (una riga sua), non il nome citato in un commento
    assert ramo.index("\n  apply_come_riavviare\n") < ramo.index('log "Scrivo secret + .env..."')
    assert ramo.index("\n  apply_nome_del_nodo\n") < ramo.index("tailscale up")
    assert "apply_riavvia\n" in ramo
    # nel ramo il riavvio a mano non c'è più: vive solo dentro `apply_riavvia`, come ripiego
    assert "$COMPOSE_CMD up -d" not in ramo
    assert 'TS_HOSTNAME="${TS_HOSTNAME:-vps1777}"' not in DEPLOY


def test_il_controllo_si_rilancia_quando_l_indirizzo_c_e():
    """Il primo `vps1777 check` dell'installazione gira prima di Tailscale: ciò che scrive
    resterebbe nel pannello fino a domani."""
    ramo = _ramo_apply()
    assert ramo.index("apply_riavvia\n") < ramo.index("vps1777 check")
    resto = DEPLOY[DEPLOY.index("# ═══════════════════════════════════════════ 2. CONFIG"):]
    assert resto.count("/usr/local/bin/vps1777 check || true") == 2
    assert resto.rindex("vps1777 check") > resto.index("7. REBOOT TEST")
    assert resto.rindex("vps1777 check") < resto.index("8. RIEPILOGO")
