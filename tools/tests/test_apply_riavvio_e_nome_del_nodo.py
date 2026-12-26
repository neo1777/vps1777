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


def _set_kv_remoto() -> str:
    m = re.search(r"^SET_KV_REMOTO=\$\(cat <<'RS'\n.*?^RS\n\)\n", DEPLOY, re.M | re.S)
    assert m, "SET_KV_REMOTO non trovato in deploy.sh"
    return m.group(0)


PEZZI = "\n".join([_riga("RE_NOME_HOST"), _riga("RE_FEATURES"), _funzione("forma_valida"),
                   _set_kv_remoto(), _funzione("apply_ricorda_il_nome"),
                   _funzione("env_remoto"), _funzione("apply_nome_del_nodo"),
                   _funzione("apply_come_riavviare"), _funzione("pending_apri"), _funzione("apply_scorda_la_chiave"),
                   _funzione("apply_riavvia")])

AIUTO_CON_UP = """usage: vps1777 [-h] [--home HOME] {check,update,up,version} ...

positional arguments:
  {check,update,up,version}
    update              aggiorna alla release più recente
    up                  riavvia lo stack che c'è
    version             versioni deployate
"""
# una CLI di prima: «up» compare DENTRO una descrizione («up to date») e in testa a una riga
# di continuazione (argparse manda a capo le descrizioni lunghe), ma non è un sottocomando
AIUTO_SENZA_UP = """usage: vps1777 [-h] [--home HOME] {check,update,version} ...

positional arguments:
  {check,update,version}
    update              aggiorna alla release più recente (non scarica due volte: up to date)
    bootstrap           cutover one-shot: ferma lo stack e lo rialza con docker compose
                        up -d dopo aver preso le immagini
    version             versioni deployate
"""


class Vps:
    """Una cartella che fa da VPS: `.env`, una CLI finta, e il registro di ciò che è stato lanciato."""

    def __init__(self, tmp: Path, *, env: str, aiuto: str | None, esito_up: int = 0,
                 solo_dal_repo: bool = False):
        self.tmp, self.registro = tmp, tmp / "lanciati.txt"
        tmp.mkdir(exist_ok=True)
        (tmp / "vps1777").mkdir()
        (tmp / "vps1777" / ".env").write_text(env, encoding="utf-8")
        (tmp / "vps1777" / "tools").mkdir()
        (tmp / "vps1777" / "tools" / "permessi-servizi.sh").write_text("exit 0\n", encoding="utf-8")
        (tmp / "bin").mkdir()
        cli = tmp / "bin" / "vps1777"
        if aiuto is not None:                           # None = sulla VPS la CLI non c'è proprio
            (tmp / "aiuto.txt").write_text(aiuto, encoding="utf-8")
            # come la CLI vera con un operatore che non si chiama vps1777: il repo lo trova solo
            # dalla sua cartella, e fuori non risponde
            fuori = (f'[ "$PWD" = "{tmp}/vps1777" ] || {{ echo "cli $* (fuori dal repo)" '
                     f'>> "{self.registro}"; exit 1; }}' if solo_dal_repo else "")
            cli.write_text(f'''#!/usr/bin/env bash
{fuori}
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
OPERATOR_USER=operatore; REMOTE_DIR="{self.tmp}/vps1777"; PENDING="{self.tmp}/vps1777/pending.json"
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


def test_l_aiuto_si_chiede_dalla_cartella_del_repo(tmp_path):
    """Con un operatore che non si chiama `vps1777` la CLI trova il repo solo dalla sua
    cartella: chiedendo l'aiuto da fuori tornava vuoto, e con i default (backup) `--apply` si
    fermava con «aggiorna la VPS» su una VPS già aggiornata."""
    vps = Vps(tmp_path, env="VPS1777_FEATURES=backup,autoupdate\n", aiuto=AIUTO_CON_UP,
              solo_dal_repo=True)
    r = _decidi_e_riavvia(vps)
    assert r.returncode == 0 and "MODO=up" in r.stdout and "RIAVVIATO" in r.stdout
    assert "fuori dal repo" not in vps.lanciati()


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


def test_la_parola_up_dentro_l_aiuto_non_basta(tmp_path):
    """`AIUTO_SENZA_UP` ha «up to date» in una descrizione e una riga di continuazione che
    COMINCIA con «up -d»: nessuna delle due è un sottocomando. Un falso sì manderebbe
    `vps1777 up` a una CLI che non lo conosce, dopo aver scritto la configurazione."""
    vps = Vps(tmp_path, env="VPS1777_FEATURES=none\n", aiuto=AIUTO_SENZA_UP)
    r = _decidi_e_riavvia(vps)
    assert "MODO=ripiego" in r.stdout and "cli up" not in vps.lanciati()


@pytest.mark.parametrize("aiuto", [
    "usage: vps1777 {check,update,up,version} ...\n",                    # nell'elenco, senza la sua riga
    "positional arguments:\n    up                  riavvia\n",          # la riga, fuori dall'elenco
    "usage: vps1777 {check,setup,version} ...\n    up   x\n",            # «setup» non è «up»
])
def test_up_si_riconosce_solo_con_tutti_e_due_i_segni(tmp_path, aiuto):
    vps = Vps(tmp_path, env="VPS1777_FEATURES=none\n", aiuto=aiuto)
    assert "MODO=ripiego" in _decidi_e_riavvia(vps).stdout


def test_un_aiuto_vuoto_non_dice_che_la_cli_e_vecchia(tmp_path):
    """Può essere la connessione a non aver risposto: ci si ferma lo stesso, dicendo la cosa vera."""
    vps = Vps(tmp_path, env="VPS1777_FEATURES=backup\n", aiuto="")
    r = _decidi_e_riavvia(vps)
    assert r.returncode == 9 and "Non sono riuscito a leggere l'aiuto" in r.stdout
    assert "più vecchia" not in r.stdout and "Non ho scritto niente" in r.stdout
    vecchia = Vps(tmp_path / "v", env="VPS1777_FEATURES=backup\n", aiuto=AIUTO_SENZA_UP)
    assert "più vecchia" in _decidi_e_riavvia(vecchia).stdout


def test_le_feature_scritte_con_gli_spazi_si_leggono_come_le_legge_la_cli(tmp_path):
    vps = Vps(tmp_path, env="VPS1777_FEATURES=autoupdate, backup\n", aiuto=AIUTO_SENZA_UP)
    r = _decidi_e_riavvia(vps)
    assert r.returncode == 9 and "VPS1777_FEATURES=autoupdate,backup" in r.stdout


@pytest.mark.parametrize("valore", ["backup;id", "backup$(id)", "BACKUP", "backup`id`", "a b"])
def test_un_valore_malformato_delle_feature_non_arriva_in_un_comando(tmp_path, valore):
    vps = Vps(tmp_path, env=f"VPS1777_FEATURES={valore}\n", aiuto=AIUTO_SENZA_UP)
    r = _decidi_e_riavvia(vps)
    # «a b» perde lo spazio (le feature si leggono come le legge la CLI) e diventa «ab», che è
    # una forma valida senza overlay: gli altri si fermano sulla forma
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
    ("TS_HOSTNAME=mio nodo\n", ""),          # lo spazio in mezzo NON si toglie: «mionodo» non l'ha scritto nessuno
    ("TS_HOSTNAME=casa-mia\n", "TS_HOSTNAME='uff;icio'"),
])
def test_un_nome_malformato_non_arriva_a_tailscale_up(tmp_path, env, ambiente):
    vps = Vps(tmp_path, env=env, aiuto=AIUTO_CON_UP)
    r = _nome(vps, ambiente)
    assert r.returncode == 9 and "non valido" in r.stdout and "NOME=" not in r.stdout


def test_gli_spazi_attorno_al_nome_si_tolgono_quelli_in_mezzo_no(tmp_path):
    vps = Vps(tmp_path, env="TS_HOSTNAME=  casa-mia   # il mio nodo\n", aiuto=AIUTO_CON_UP)
    assert "NOME=casa-mia" in _nome(vps).stdout


def _ricorda(vps: Vps, ambiente: str = "") -> subprocess.CompletedProcess:
    return vps.lancia('apply_nome_del_nodo; apply_ricorda_il_nome; echo "NOME=$TS_HOSTNAME"', ambiente)


@pytest.mark.parametrize("env", ["TS_HOSTNAME=casa-mia\nALTRO=1\n", "ALTRO=1\n"])
def test_il_nome_che_vince_dal_pc_si_scrive_nel_env_della_vps(tmp_path, env):
    """Senza, un `--apply` dopo, da un PC senza la variabile, riporterebbe il nodo al nome
    vecchio senza dirlo. Le altre righe del .env restano."""
    vps = Vps(tmp_path, env=env, aiuto=AIUTO_CON_UP)
    r = _ricorda(vps, "TS_HOSTNAME=ufficio")
    assert r.returncode == 0 and "NOME=ufficio" in r.stdout
    righe = (tmp_path / "vps1777" / ".env").read_text(encoding="utf-8").splitlines()
    assert [x for x in righe if x.startswith("TS_HOSTNAME=")] == ["TS_HOSTNAME=ufficio"]
    assert "ALTRO=1" in righe
    # e il secondo giro, senza niente dal PC, tiene il nome nuovo
    assert "NOME=ufficio" in _nome(vps).stdout


@pytest.mark.parametrize("env, ambiente", [("TS_HOSTNAME=casa-mia\n", ""),
                                           ("TS_HOSTNAME=casa-mia\n", "TS_HOSTNAME=casa-mia"),
                                           ("ALTRO=1\n", "")])
def test_se_il_nome_non_viene_dal_pc_o_e_lo_stesso_il_env_non_si_tocca(tmp_path, env, ambiente):
    vps = Vps(tmp_path, env=env, aiuto=AIUTO_CON_UP)
    prima = (tmp_path / "vps1777" / ".env").read_text(encoding="utf-8")
    r = _ricorda(vps, ambiente)
    assert r.returncode == 0 and "bash -s" not in vps.lanciati()
    assert (tmp_path / "vps1777" / ".env").read_text(encoding="utf-8") == prima


# ───── la chiave monouso, dopo l'uso ─────

def test_la_chiave_gia_usata_esce_da_pending_e_il_resto_resta(tmp_path):
    import json
    import stat
    vps = Vps(tmp_path, env="ALTRO=1\n", aiuto=AIUTO_CON_UP)
    f = tmp_path / "vps1777" / "pending.json"
    f.write_text(json.dumps({"tailscale_authkey": "tskey-auth-finta", "telegram_owner_id": "123",
                             "submitted_at": "2026-12-13T10:00:00+00:00"}), encoding="utf-8")
    f.chmod(0o600)
    resto = f.with_name("pending.json.tmp")            # rimasto da un'interruzione, e largo
    resto.write_text("{rotto", encoding="utf-8")
    resto.chmod(0o644)
    r = vps.lancia("apply_scorda_la_chiave; echo FATTO")
    assert "FATTO" in r.stdout and "AVVISO" not in r.stdout
    assert not resto.exists(), "il provvisorio si rinomina sopra: non resta niente accanto"
    assert json.loads(f.read_text()) == {"telegram_owner_id": "123",
                                         "submitted_at": "2026-12-13T10:00:00+00:00"}
    assert stat.S_IMODE(f.stat().st_mode) == 0o600


def test_pending_si_riscrive_con_un_provvisorio_e_una_rinomina_non_sul_posto():
    """Scrivere sul posto tronca prima il file: un'interruzione lì perderebbe i valori non
    ancora applicati. Stessa forma di `set_kv` per il .env."""
    corpo = _funzione("apply_scorda_la_chiave")
    assert "os.replace(t, p)" in corpo and "os.O_EXCL, 0o600" in corpo
    assert "open(p, 'w')" not in corpo


def test_un_collegamento_al_posto_di_pending_non_si_segue(tmp_path):
    vps = Vps(tmp_path, env="ALTRO=1\n", aiuto=AIUTO_CON_UP)
    fuori = tmp_path / "fuori.json"
    fuori.write_text('{"tailscale_authkey": "x"}')
    (tmp_path / "vps1777" / "pending.json").symlink_to(fuori)
    r = vps.lancia("apply_scorda_la_chiave; echo FATTO")
    assert "FATTO" in r.stdout and "AVVISO" in r.stdout and fuori.read_text() == '{"tailscale_authkey": "x"}'


def test_se_pending_non_si_riscrive_lo_si_dice_e_non_ci_si_ferma(tmp_path):
    vps = Vps(tmp_path, env="ALTRO=1\n", aiuto=AIUTO_CON_UP)       # pending.json non c'è
    r = vps.lancia("apply_scorda_la_chiave; echo FATTO")
    assert "FATTO" in r.stdout and "AVVISO: non sono riuscito a togliere la chiave" in r.stdout


def test_dopo_un_up_fallito_il_messaggio_dice_di_non_rilanciare_apply(tmp_path):
    vps = Vps(tmp_path, env="VPS1777_FEATURES=backup\n", aiuto=AIUTO_CON_UP, esito_up=1)
    r = _decidi_e_riavvia(vps)
    assert "NON rilanciare --apply" in r.stdout and "vps1777 up" in r.stdout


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
    # la chiave si scorda subito dopo il `tailscale up` riuscito, prima del riavvio
    assert ramo.index("tailscale up") < ramo.index("\n      apply_scorda_la_chiave\n") < ramo.index("apply_riavvia\n")
    # il nome si scrive nello stesso posto: solo quando il nodo l'ha preso (indirizzo pronto)
    assert (ramo.index("\n      apply_scorda_la_chiave\n") < ramo.index("\n      apply_ricorda_il_nome\n")
            < ramo.index('warn "URL Tailscale non pronto'))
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
