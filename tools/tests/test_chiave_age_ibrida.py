"""Una chiave dei backup ibrida non ferma l'aggiornamento in silenzio (22/12/2026).

Dalla 1.4 `age-keygen` crea di default una chiave ibrida (`age1pq1…`). L'`age` di Debian 12 e 13 e
di Ubuntu 24.04 non la conosce: chi installava da un PC con age nuovo si trovava con una VPS che non
riusciva a fare il backup prima dell'update, con un errore che parla di un plugin mancante. Ora gli
installatori chiedono una chiave classica, e `backup.sh` prova la chiave PRIMA di copiare i volumi.

Gli `age` e `age-keygen` qui sono finti, uno per generazione, e rispondono come quelli veri misurati.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
CLASSICA, IBRIDA = "age1" + "q" * 58, "age1pq1" + "q" * 60

# age-keygen: il nuovo fa un'ibrida se non gli si dice -pq=false; il vecchio l'opzione non ce l'ha
KEYGEN = r'''#!/bin/sh
echo "$*" >> "$REGISTRO"
pq=@PQ@; out=""
while [ $# -gt 0 ]; do case "$1" in
  -pq=false) [ "$pq" = vecchio ] && { echo "flag provided but not defined: -pq" >&2; exit 2; }; pq=no ;;
  -o) out="$2"; shift ;;
  -y) sed -n 's/^# public key: //p' "$2"; exit 0 ;;
esac; shift; done
if [ "$pq" = si ]; then k=@IBRIDA@; else k=@CLASSICA@; fi
printf '# public key: %s\nSEGRETA-FINTA\n' "$k" > "$out"
'''
AGE_VECCHIO = r'''#!/bin/sh
case "$*" in
  *--version*) echo 1.1.1; exit 0 ;;
  *age1pq1*) echo 'age: error: pq plugin: could not start plugin' >&2; exit 1 ;;
  *age1rotta*) echo 'age: error: malformed recipient' >&2; exit 1 ;;
esac
while [ $# -gt 0 ]; do [ "$1" = -o ] && out="$2"; shift; done
cat > "$out"
'''


def _finto(cartella: Path, nome: str, testo: str) -> None:
    cartella.mkdir(exist_ok=True)
    f = cartella / nome
    f.write_text(testo, encoding="utf-8")
    f.chmod(0o755)


def _keygen(tmp_path: Path, pq: str) -> dict[str, str]:
    _finto(tmp_path / "bin", "age-keygen", KEYGEN.replace("@PQ@", pq).replace("@IBRIDA@", IBRIDA)
           .replace("@CLASSICA@", CLASSICA))
    return {**os.environ, "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
            "REGISTRO": str(tmp_path / "registro"), "XDG_CONFIG_HOME": str(tmp_path / "conf")}


# ── gli installatori chiedono una chiave classica ─────────────────────────────

@pytest.mark.parametrize("pq", ["si", "vecchio"])
def test_deploy_sh_crea_una_chiave_classica_con_age_nuovo_e_vecchio(tmp_path, pq):
    righe = [r for r in (_ROOT / "deploy.sh").read_text(encoding="utf-8").splitlines()
             if r.strip().startswith('[ -f "$AGE_KEY_FILE" ] ||')]
    assert len(righe) == 1, "la riga che crea la chiave ha cambiato forma"
    chiave = tmp_path / "age-key.txt"
    subprocess.run(["bash", "-euc", f'AGE_KEY_FILE="{chiave}"\n{righe[0]}'], check=True, env=_keygen(tmp_path, pq))
    assert f"# public key: {CLASSICA}\n" in chiave.read_text(encoding="utf-8")
    assert chiave.stat().st_mode & 0o777 == 0o600


@pytest.fixture
def engine(monkeypatch):
    monkeypatch.setitem(sys.modules, "paramiko", types.ModuleType("paramiko"))
    monkeypatch.syspath_prepend(str(_ROOT / "installer"))
    import engine as e
    return e


@pytest.mark.parametrize("pq", ["si", "vecchio"])
def test_l_installatore_grafico_crea_una_chiave_classica(tmp_path, monkeypatch, engine, pq):
    for k, v in _keygen(tmp_path, pq).items():
        monkeypatch.setenv(k, v)
    pub, percorso, come = engine.age_ensure_keypair_on_pc()
    assert (pub, come) == (CLASSICA, "age-keygen")
    assert Path(percorso).stat().st_mode & 0o777 == 0o600


# ── backup.sh prova la chiave prima dei dump ──────────────────────────────────

# age ≥ 1.3: le ibride le conosce, non mescola i due tipi, e una chiave rovinata è «malformed»
AGE_NUOVO = r'''#!/bin/sh
case "$*" in *--version*) echo v1.3.1; exit 0 ;; esac
pq=0; cl=0; n=0; out=""
while [ $# -gt 0 ]; do case "$1" in
  -o) out="$2"; shift ;;
  -r) n=$((n + 1)); case "$2" in *rotta*) echo "age: error: malformed recipient" >&2; exit 1 ;; age1pq1*) pq=1 ;; *) cl=1 ;; esac; shift ;;
esac; shift; done
[ $pq$cl = 11 ] && { echo "age: error: incompatible recipients" >&2; exit 1; }
echo "$n" > "$REGISTRO"
cat > "$out"
'''


def _backup(tmp_path: Path, chiave: str, age: str = AGE_VECCHIO) -> subprocess.CompletedProcess:
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    shutil.copy2(_ROOT / "tools" / "backup.sh", repo / "tools")
    (repo / "tools" / "age-recipients.txt").write_text(f"# commento\n{chiave}", encoding="utf-8")
    (tmp_path / "vol" / "dati").mkdir(parents=True)
    (tmp_path / "vol" / "dati" / "f").write_text("x", encoding="utf-8")
    (tmp_path / "tmp").mkdir()
    _finto(tmp_path / "bin", "age", age)
    return subprocess.run(["bash", str(repo / "tools" / "backup.sh"), "--senza-archivio"],
                          capture_output=True, text=True, timeout=60, check=False,
                          env={**os.environ, "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
                               "BACKUP_VOLUMES_DIR": str(tmp_path / "vol"), "TMPDIR": str(tmp_path / "tmp"),
                               "REGISTRO": str(tmp_path / "registro")})


@pytest.mark.parametrize(("chiave", "age", "dice", "non_dice"), [
    (IBRIDA, AGE_VECCHIO, ["la tua chiave va bene", "1.1.1", "age 1.3 o più nuovo", "-pq=false", "conserva la chiave che hai"], "insieme"),
    ("age1rotta", AGE_VECCHIO, ["age rifiuta la chiave", "malformed recipient"], "va bene"),
    (f"{CLASSICA}\n{IBRIDA}\n", AGE_NUOVO, ["classiche e ibride insieme", "non mescola"], "va bene"),
    (f"{IBRIDA}rotta\n", AGE_NUOVO, ["age rifiuta la chiave", "malformed recipient"], "va bene"),
], ids=["ibrida, age vecchio", "rovinata", "miste, age nuovo", "ibrida rovinata, age nuovo"])
def test_una_chiave_che_age_rifiuta_ferma_prima_e_dice_il_perche_vero(tmp_path, chiave, age, dice, non_dice):
    r = _backup(tmp_path, chiave, age)
    uscita = r.stdout + r.stderr
    assert r.returncode == 1, uscita
    assert all(d in uscita for d in dice) and non_dice not in uscita, uscita
    assert "Dump volumi" not in uscita, "i volumi in chiaro sono stati copiati prima di provare la chiave"
    assert not list((tmp_path / "repo" / "backups").glob("*.age*")) and not list((tmp_path / "tmp").iterdir())


def test_due_chiavi_e_l_ultima_riga_senza_a_capo_contano_tutte_e_due(tmp_path):
    r = _backup(tmp_path, f"{CLASSICA}\n{CLASSICA}2", AGE_NUOVO)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "registro").read_text(encoding="utf-8").strip() == "2", "una chiave si è persa in silenzio"


def test_una_chiave_classica_con_age_vecchio_fa_il_backup(tmp_path):
    r = _backup(tmp_path, CLASSICA)
    assert r.returncode == 0, r.stdout + r.stderr
    assert len(list((tmp_path / "repo" / "backups").glob("vps1777-*.tar.age"))) == 1
