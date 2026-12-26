"""Un backup prelevato resta quello prelevato, e il ripristino lo controlla (26/12/2026).

Un archivio si cifra con la chiave PUBBLICA: aprirsi con la chiave giusta non prova che l'abbia fatto la
macchina. `backup-pull.sh` annota sul PC l'impronta di ogni archivio quando arriva e non sovrascrive ciò
che ha già; `restore.sh` la confronta prima di fermare lo stack, e mostra che cosa cambierebbe nella
configurazione prima di scriverla. Le due funzioni di restore.sh girano vere, da sole."""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
from pathlib import Path

import pytest

RADICE = Path(__file__).resolve().parents[2]
RESTORE = (RADICE / "tools" / "restore.sh").read_text(encoding="utf-8")


def _funzione(nome: str) -> str:
    m = re.search(rf"^{nome}\(\) \{{.*?^\}}\n", RESTORE, re.M | re.S)
    assert m, f"{nome} non trovata in restore.sh"
    return m.group(0)


def _bash(corpo: str, dove: Path, risposta: str = "") -> tuple[int, str]:
    r = subprocess.run(["bash", "-c", 'set -euo pipefail\nlog() { echo "$*"; }; ok() { echo "OK $*"; }; '
                        'warn() { echo "! $*"; }; die() { echo "FERMO $*"; exit 9; }\n' + corpo],
                       cwd=dove, input=risposta, capture_output=True, text=True, timeout=30)
    return r.returncode, r.stdout + r.stderr


@pytest.fixture
def disco(tmp_path):
    """La cartella del PC dopo un prelievo vero di backup-pull.sh (rsync e ssh finti)."""
    d, b = tmp_path / "disco", tmp_path / "bin"
    (d / "archivio").mkdir(parents=True)
    b.mkdir()
    for nome in ("rsync", "ssh"):
        (b / nome).write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" >> '{tmp_path}/{nome}.args'\n")
        (b / nome).chmod(0o755)
    (d / "vps1777-1.tar.age").write_bytes(b"core")
    (d / "archivio" / "vps1777-archivio-1.tar.age").write_bytes(b"archivio")

    def preleva():
        r = subprocess.run(["bash", str(RADICE / "tools" / "backup-pull.sh"), "host.example.invalid", str(d)],
                           env={**os.environ, "PATH": f"{b}:{os.environ['PATH']}"}, capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, r.stdout + r.stderr
        return r.stdout
    preleva()
    return d, preleva


def _impronta(archivio: Path, opzione: str = "", repo: str = "/usr") -> tuple[int, str]:
    return _bash(f'REPO_ROOT="{repo}"; ARCHIVE="{archivio}"; IMPRONTE="{opzione}"\n' + _funzione("controlla_impronta")
                 + "controlla_impronta\necho AVANTI", archivio.parent)


def test_il_prelievo_annota_ogni_archivio_una_volta_e_non_sovrascrive(disco):
    d, preleva = disco
    righe = (d / "impronte.sha256").read_text().splitlines()
    assert righe == [f"{hashlib.sha256(b'archivio').hexdigest()}  archivio/vps1777-archivio-1.tar.age",
                     f"{hashlib.sha256(b'core').hexdigest()}  vps1777-1.tar.age"]
    assert "--ignore-existing" in (d.parent / "rsync.args").read_text().splitlines()
    (d / "vps1777-1.tar.age").write_bytes(b"cambiato")           # l'impronta di allora non si riscrive
    (d / "vps1777-2.tar.age").write_bytes(b"nuovo")
    assert "1 nuove" in preleva()
    dopo = (d / "impronte.sha256").read_text().splitlines()
    assert dopo[:2] == righe and len(dopo) == 3 and dopo[2].endswith("  vps1777-2.tar.age")


@pytest.mark.parametrize("nome", ["vps1777-1.tar.age", "archivio/vps1777-archivio-1.tar.age"])
def test_il_ripristino_trova_da_solo_le_impronte_e_si_ferma_se_il_file_e_cambiato(disco, nome):
    d, _ = disco
    esito, testo = _impronta(d / nome)
    assert esito == 0 and "OK impronta" in testo and "AVANTI" in testo
    (d / nome).write_bytes(b"un altro archivio, cifrato con la stessa chiave pubblica")
    esito, testo = _impronta(d / nome)
    assert esito == 9 and "NON è più il file prelevato" in testo and "AVANTI" not in testo


def test_un_archivio_mai_annotato_non_passa_per_buono(disco):
    d, _ = disco
    (d / "vps1777-9.tar.age").write_bytes(b"spuntato dopo")
    assert _impronta(d / "vps1777-9.tar.age")[0] == 9


def test_dentro_i_backup_della_macchina_l_elenco_non_si_cerca_da_solo(disco):
    """Lì scrive il contenitore dei backup: un elenco messo apposta direbbe «è quello prelevato» di un falso."""
    d, _ = disco
    repo = d.parent / "repo"
    repo.mkdir()
    d.rename(repo / "backups")
    (repo / "backups" / "vps1777-1.tar.age").write_bytes(b"falso")
    for nome in ("vps1777-1.tar.age", "archivio/vps1777-archivio-1.tar.age"):
        assert _impronta(repo / "backups" / nome, repo=str(repo)) == (0, "AVANTI\n")
    elenco = str(repo / "backups" / "impronte.sha256")
    assert _impronta(repo / "backups" / "vps1777-1.tar.age", elenco, str(repo))[0] == 9     # se lo dici tu, vale


def test_senza_impronte_si_va_avanti_e_con_un_elenco_che_manca_no(tmp_path):
    a = tmp_path / "vps1777-1.tar.age"
    a.write_bytes(b"x")
    assert _impronta(a) == (0, "AVANTI\n")
    assert _impronta(a, str(tmp_path / "non-c-e"))[0] == 9


def _config(tmp_path: Path, env_qui: str | None, env_backup: str, compose: str = "uguale", si: int = 0,
            risposta: str = "s\n") -> tuple[int, str]:
    qui, tmp = tmp_path / "repo", tmp_path / "estratto"
    (tmp / "config").mkdir(parents=True)
    qui.mkdir()
    if env_qui is not None:
        (qui / ".env").write_text(env_qui)
    (qui / "compose.yaml").write_text("uguale")
    (tmp / "config" / ".env").write_text(env_backup)
    (tmp / "config" / "compose.yaml").write_text(compose)
    return _bash(f'REPO_ROOT="{qui}"; TMP="{tmp}"; ASSUME_YES={si}\n' + _funzione("mostra_la_config") + "mostra_la_config\necho SCRIVO",
                 qui, risposta)


def test_mostra_i_nomi_e_mai_i_valori_e_un_no_non_scrive(tmp_path):
    esito, testo = _config(tmp_path, "A=segreto-di-qui\nB=1\nC=1\n", "A=segreto-del-backup\nB=1\nD=2\n", "altro", risposta="n\n")
    assert esito == 9 and "SCRIVO" not in testo
    assert [r.strip() for r in testo.splitlines() if r.startswith("    ")] == [".env: A", ".env: C", ".env: D", "compose.yaml"]
    assert "segreto" not in testo


@pytest.mark.parametrize("env, compose, si, risposta", [("A=1\n", "uguale", 0, ""), ("A=2\n", "altro", 1, ""), ("A=2\n", "altro", 0, "s\n")])
def test_va_avanti_se_e_uguale_o_con_yes_o_con_un_si(tmp_path, env, compose, si, risposta):
    esito, testo = _config(tmp_path, "A=1\n", env, compose, si, risposta)
    assert esito == 0 and "SCRIVO" in testo


def test_dice_quali_segreti_cambiano_e_mai_che_cosa_contengono(tmp_path):
    for dove, file in (("repo", {"a": "1", "b": "stesso", "d": "solo-qui"}), ("estratto", {"a": "altro", "b": "stesso", "c": "nuovo"})):
        (tmp_path / dove / "secrets").mkdir(parents=True)
        for nome, valore in file.items():
            (tmp_path / dove / "secrets" / f"{nome}.txt").write_text(valore)
    (tmp_path / "estratto" / "config").mkdir()
    (tmp_path / "repo" / ".env").write_text("A=1\n")
    esito, testo = _bash(f'REPO_ROOT="{tmp_path}/repo"; TMP="{tmp_path}/estratto"; ASSUME_YES=1\n'
                         + _funzione("mostra_la_config") + "mostra_la_config", tmp_path / "repo")
    righe = [r.strip() for r in testo.splitlines() if "secrets/" in r]
    assert esito == 0 and righe == ["secrets/a.txt", "secrets/c.txt",
                                    "secrets/d.txt (nel backup non c'è: resta quello di adesso)"]
    assert not {"altro", "nuovo", "solo-qui"} & set(testo.split())


def test_su_una_macchina_nuova_lo_dice(tmp_path):
    esito, testo = _config(tmp_path, None, "A=1\n")
    assert esito == 0 and "macchina nuova" in testo


def test_i_due_controlli_stanno_al_loro_posto():
    assert RESTORE.index("\n  controlla_impronta\n") < RESTORE.index('log "Stop stack..."')
    assert RESTORE.index("\n  mostra_la_config\n") < RESTORE.index('log "Ripristino config..."')
