"""deploy.sh rilanciato su una macchina già installata non annuncia una password che non scrive (20/12/2026).

Il difetto, visto nel collaudo del 20/12/2026 sulla macchina a ore: rilanciato su una VPS già installata,
deploy.sh tiene i segreti che trova (giusto: il segreto del gateway sta negli indirizzi dei connettori), e
tiene anche la password admin già scritta, perché il blocco remoto la scrive solo se manca. Ma sul PC ne
aveva già generata una nuova, e la consegnava come «PASSWORD ADMIN GENERATA»: l'operatore salvava una
password che sulla macchina non c'era, e il pannello la rifiutava.

Ora: il blocco remoto dice che cosa ha fatto (`ADMIN_PWD_TENUTA` o `ADMIN_PWD_SCRITTA`, e si ferma con
`ADMIN_PWD_MANCANTE` se dovrebbe scrivere e non ha niente da scrivere); il PC chiede prima alla VPS se una
password c'è già, e in quel caso non ne genera e non ne chiede una; e consegna una password solo se il
blocco remoto dice di averla scritta. Il blocco remoto qui si ESEGUE, estratto dal deploy.sh vero.

Solo stdlib. Nessuna rete, nessun ssh: il frammento è shell puro.
"""
from __future__ import annotations

import base64
import subprocess
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_SRC = (_ROOT / "deploy.sh").read_text(encoding="utf-8")


def _blocco_remoto() -> str:
    """Il blocco che scrive (o tiene) la password sulla VPS, dall'`if` al suo `fi`."""
    righe = _SRC.splitlines()
    inizio = next(i for i, r in enumerate(righe) if r == "if [ ! -s secrets/admin_password_bcrypt.txt ]; then")
    fine = next(i for i in range(inizio + 1, len(righe)) if righe[i] == "fi")
    return "\n".join(righe[inizio:fine + 1])


def _esegui(tmp: Path, *, presente: bool, bcrypt_b64: str = "", plain_b64: str = "") -> subprocess.CompletedProcess:
    (tmp / "secrets").mkdir()
    f = tmp / "secrets" / "admin_password_bcrypt.txt"
    if presente:
        f.write_text("HASH-DI-PRIMA\n")
    # nel deploy.sh vero il blocco sta in un heredoc NON quotato: i $ADMIN_PWD_* li espande il PC,
    # i `\$` restano alla VPS. Qui si fa lo stesso a mano.
    frammento = (_blocco_remoto().replace("$ADMIN_PWD_BCRYPT_B64", bcrypt_b64)
                 .replace("$ADMIN_PWD_PLAIN_B64", plain_b64).replace("\\$", "$").replace('\\"', '"'))
    return subprocess.run(["bash", "-c", frammento], cwd=tmp, capture_output=True, text=True)


def test_una_password_gia_presente_si_tiene_e_lo_si_dice(tmp_path):
    nuovo = base64.b64encode(b"HASH-NUOVO").decode()
    r = _esegui(tmp_path, presente=True, bcrypt_b64=nuovo)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "secrets" / "admin_password_bcrypt.txt").read_text() == "HASH-DI-PRIMA\n"
    assert "ADMIN_PWD_TENUTA" in r.stdout and "ADMIN_PWD_SCRITTA" not in r.stdout


def test_su_una_macchina_vergine_si_scrive_e_lo_si_dice(tmp_path):
    nuovo = base64.b64encode(b"HASH-NUOVO").decode()
    r = _esegui(tmp_path, presente=False, bcrypt_b64=nuovo)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "secrets" / "admin_password_bcrypt.txt").read_text() == "HASH-NUOVO"
    assert "ADMIN_PWD_SCRITTA" in r.stdout and "ADMIN_PWD_TENUTA" not in r.stdout


def test_senza_niente_da_scrivere_si_ferma_invece_di_scrivere_una_password_vuota(tmp_path):
    """Se il PC credesse la password già presente e la VPS non l'avesse, il blocco non deve scrivere
    l'impronta di una password vuota (con l'hash calcolato sulla VPS, sarebbe il bcrypt di "")."""
    r = _esegui(tmp_path, presente=False)
    assert r.returncode != 0
    assert "ADMIN_PWD_MANCANTE" in r.stdout
    f = tmp_path / "secrets" / "admin_password_bcrypt.txt"
    assert not f.exists() or f.read_text() == ""


def _tra(inizio: str, fine: str) -> str:
    i = _SRC.index(inizio)
    return _SRC[i:_SRC.index(fine, i)]


def test_il_pc_consegna_una_password_solo_se_la_vps_dice_di_averla_scritta():
    dopo = _tra('OUT=$(printf \'%s\\n\' "$REMOTE_SETUP"', 'step "6/8')
    assert "ADMIN_PWD_SCRITTA" in dopo, "il PC non guarda se la password è stata scritta"
    assert dopo.index("ADMIN_PWD_SCRITTA") < dopo.index('consegna_password "$GENERATED_PWD"'), \
        "la password si consegna prima di sapere se la VPS l'ha scritta"
    assert "ADMIN_PWD_TENUTA" in dopo, "quando la VPS tiene la sua, il PC deve dirlo"


def test_il_pc_chiede_alla_vps_prima_di_generare_o_chiedere_una_password():
    prima = _tra("# GEN_PWD può essere pre-impostato", 'if [ "$GEN_PWD" = "auto" ]; then\n  ADMIN_PWD_PLAIN=')
    assert "admin_password_bcrypt.txt" in prima, "nessuna domanda alla VPS prima di generare"
    assert prima.index("admin_password_bcrypt.txt") < prima.index('confirm "Genero io una password admin'), \
        "la domanda alla VPS deve venire prima di chiedere all'operatore"


def _domanda_alla_vps() -> str:
    """Il blocco del PC che chiede alla VPS se la password c'è, da `_op_sonda=` al suo `fi`."""
    righe = _SRC.splitlines()
    inizio = next(i for i, r in enumerate(righe) if r.startswith("_op_sonda="))
    fine = next(i for i in range(inizio + 1, len(righe)) if righe[i] == "fi")
    return "\n".join(righe[inizio:fine + 1])


def _gen_pwd_dopo_la_domanda(ssh_esce: int, manuale: str = "") -> subprocess.CompletedProcess:
    script = (f"SSH() {{ printf '%s\\n' \"$1\" > ricevuto; return {ssh_esce}; }}\n"
              "ok() { echo \"OK $*\"; }\nwarn() { echo \"WARN $*\"; }\n"
              f"GEN_PWD=''\nADMIN_PWD_MANUAL='{manuale}'\n" + _domanda_alla_vps() + "\necho \"GEN_PWD=$GEN_PWD\"\n")
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True)


def test_se_la_vps_ha_la_password_non_se_ne_genera_ne_se_ne_chiede_una():
    r = _gen_pwd_dopo_la_domanda(0)
    assert "GEN_PWD=tenuta" in r.stdout, r.stdout + r.stderr
    assert "WARN" not in r.stdout


def test_una_password_indicata_che_non_verra_applicata_lo_si_dice():
    r = _gen_pwd_dopo_la_domanda(0, manuale="UnaPasswordLunga-123456")
    assert "GEN_PWD=tenuta" in r.stdout and "NON viene applicata" in r.stdout


def test_se_la_vps_non_ce_l_ha_si_procede_come_prima():
    r = _gen_pwd_dopo_la_domanda(1)
    assert "GEN_PWD=" in r.stdout and "GEN_PWD=tenuta" not in r.stdout
