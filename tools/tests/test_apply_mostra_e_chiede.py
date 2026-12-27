"""`deploy.sh --apply` mostra che cosa arriva dal pannello e chiede, prima di scrivere (26/12/2026).

`pending.json` lo scrive il gateway, il servizio esposto. `--apply` ne controllava la forma e stampava solo
«sì/no»: un gateway compromesso poteva far installare un bot e un proprietario suoi. Le funzioni vere girano
qui contro una cartella che fa da VPS; il terminale è vero (`pty`), perché la domanda dipende da quello."""
from __future__ import annotations

import json
import os
import pty
import re
import subprocess
from pathlib import Path

import pytest

DEPLOY = (Path(__file__).resolve().parents[2] / "deploy.sh").read_text(encoding="utf-8")
VECCHIO, NUOVO = "1111111111", "2222222222"
CODA = "Aa0_-" * 7
TOKEN = f"{NUOVO}:{CODA}"


def _funzione(nome: str) -> str:
    m = re.search(rf"^{nome}\(\) \{{.*?^\}}\n", DEPLOY, re.M | re.S)
    assert m, f"{nome} non trovata in deploy.sh"
    return m.group(0)


FUNZIONI = "\n".join(map(_funzione, ("env_remoto", "pending_apri", "apply_leggi_il_pannello", "dal_pannello", "_apply_riga",
                                     "apply_mostra_e_chiedi")))


@pytest.fixture
def vps(tmp_path):
    (tmp_path / "secrets").mkdir()
    (tmp_path / ".env").write_text("TELEGRAM_OWNER_ID=42\nPUBLIC_BASE=https://prima.example.invalid\n")
    (tmp_path / "secrets" / "telegram_bot_token.txt").write_text(f"{VECCHIO}:{CODA}")
    return tmp_path


def _applica(vps: Path, pannello: object, risposta: str | None = None, si: int = 0, prima_di_scrivere: str = "",
             prima_di_leggere: str = ""):
    """(uscita, testo). `risposta` = ciò che si scrive al terminale; None = nessun terminale."""
    (vps / "pending.json").write_text(pannello if isinstance(pannello, str) else json.dumps(pannello))
    script = f'''set -uo pipefail
OPERATOR_USER=op; REMOTE_DIR="{vps}"; PENDING="{vps}/pending.json"; APPLY_SENZA_DOMANDA={si}
log() {{ echo "$*"; }}; die() {{ echo "FERMO: $*"; exit 9; }}
SSH() {{ bash -c "${{1#sudo -u op }}"; }}
{FUNZIONI}
{prima_di_leggere}
apply_leggi_il_pannello
TS_KEY="$(dal_pannello tailscale_authkey)"; TG_TOKEN="$(dal_pannello telegram_bot_token)"
TG_OWNER="$(dal_pannello telegram_owner_id)"; PUB="$(dal_pannello public_base)"
{prima_di_scrivere}
apply_mostra_e_chiedi
echo "SCRIVO owner=$(dal_pannello telegram_owner_id)"
'''
    if risposta is None:
        r = subprocess.run(["bash", "-c", script], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        return r.returncode, r.stdout + r.stderr
    padrone, terminale = pty.openpty()
    try:
        os.write(padrone, (risposta + "\n").encode())
        r = subprocess.run(["bash", "-c", script], stdin=terminale, capture_output=True, text=True, timeout=30)
        return r.returncode, r.stdout + r.stderr
    finally:
        os.close(padrone)
        os.close(terminale)


TUTTO = {"telegram_owner_id": "99", "telegram_bot_token": TOKEN, "public_base": "https://dopo.example.invalid",
         "tailscale_authkey": "tskey-" + "auth-finta-di-prova"}


def test_mostra_il_prima_e_il_dopo_e_nessun_segreto(vps):
    esito, testo = _applica(vps, TUTTO, "s")
    assert esito == 0 and "SCRIVO owner=99" in testo
    assert "42 → 99" in testo and f"{VECCHIO} → {NUOVO}" in testo
    assert "https://prima.example.invalid → https://dopo.example.invalid" in testo
    assert "una nuova" in testo and CODA not in testo and "auth-finta" not in testo


@pytest.mark.parametrize("risposta", ["n", "", "forse"])
def test_senza_un_si_non_si_scrive_niente(vps, risposta):
    esito, testo = _applica(vps, TUTTO, risposta)
    assert esito == 9 and "SCRIVO" not in testo and "Non applicato" in testo


def test_senza_terminale_si_ferma_e_con_yes_mostra_e_va(vps):
    esito, testo = _applica(vps, TUTTO)
    assert esito == 9 and "nessun terminale" in testo and "SCRIVO" not in testo
    esito, testo = _applica(vps, TUTTO, si=1)
    assert esito == 0 and "42 → 99" in testo and "SCRIVO" in testo


def test_un_valore_uguale_si_dice_che_resta_e_un_campo_vuoto_non_compare(vps):
    _, testo = _applica(vps, {"telegram_owner_id": 42}, "s")
    assert "42 (resta)" in testo and "indirizzo pubblico" not in testo and "chiave" not in testo


def test_cio_che_si_scrive_e_cio_che_si_e_mostrato(vps):
    """Il gateway cambia il file dopo che è stato letto: vale la copia già mostrata."""
    cambia = f"echo '{{\"telegram_owner_id\": \"666\"}}' > '{vps}/pending.json'"
    esito, testo = _applica(vps, TUTTO, "s", prima_di_scrivere=cambia)
    assert esito == 0 and "SCRIVO owner=99" in testo and "666" not in testo


@pytest.mark.parametrize("rotto", ["", "{", "[1]", '"testo"'])
def test_un_file_che_non_si_legge_ferma_tutto(vps, rotto):
    esito, testo = _applica(vps, rotto, "s")
    assert esito == 9 and "non è leggibile" in testo


@pytest.mark.parametrize("che_cosa", ["collegamento", "fifo", "enorme"])
def test_un_file_messo_li_per_ingannare_ferma_tutto(vps, che_cosa):
    """La cartella la scrive anche il gateway: un collegamento farebbe leggere un file che lui non può leggere, una
    FIFO appenderebbe il comando per sempre."""
    fuori = vps / "fuori.json"
    fuori.write_text(json.dumps(TUTTO))
    p = vps / "pending.json"
    metti = {"collegamento": f"ln -sf '{fuori}' '{p}'", "fifo": f"rm '{p}'; mkfifo '{p}'",
             "enorme": f"head -c 1100000 /dev/zero | tr '\\0' ' ' > '{p}'"}[che_cosa]
    esito, testo = _applica(vps, TUTTO, "s", prima_di_leggere=metti)
    assert esito == 9 and "non riesco a leggere" in testo and "SCRIVO" not in testo
    # il valore del file, non «99» da solo: la cartella di pytest può chiamarsi pytest-99 (27/12/2026)
    assert "99" not in testo.replace(str(vps), "")


def test_il_file_si_legge_una_volta_e_si_mostra_prima_di_scrivere():
    ramo = DEPLOY[DEPLOY.index('step "APPLY'):]
    assert "json.load(open(" not in ramo
    assert ramo.index("forma_valida \"$PUB\"") < ramo.index("  apply_mostra_e_chiedi\n") < ramo.index("Scrivo secret + .env")
