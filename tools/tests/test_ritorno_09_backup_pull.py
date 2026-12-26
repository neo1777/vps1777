"""Strada 9 — backup-pull.sh: i backup dalla VPS a casa (rsync) e la marca .ultima-copia-fuori (ssh).

Mancava perché lo script è solo letto da altre prove: nessuna lo lancia. Un rsync con `--delete`
cancellerebbe a casa la storia che la VPS pota; un'inclusione sbagliata porterebbe fuori gli
snapshot in chiaro (fino al 26/12/2026 in backups/pre-update/); una destinazione assente su un HD non montato
scriverebbe sul disco di sistema.

Si esegue backup-pull.sh vero (copia in tmp). FINTI, ai bordi, nel PATH: `rsync` e `ssh`, che
registrano gli argomenti uno per riga e non fanno altro (l'esito di ssh si decide con SSH_ESITO).
Si controllano gli argomenti registrati, la marca scritta via ssh, e i rifiuti con i loro exit
code (argomenti mancanti → 2, destinazione assente → 2, rsync assente → 1), con la prova che in
nessun rifiuto sia partito rsync o ssh.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOST = "vps-di-prova.example.invalid"


def _salta_se_manca_qualcosa(*comandi: str) -> None:
    for c in comandi:
        if shutil.which(c) is None:
            pytest.skip(f"manca {c}")


class Banco:
    def __init__(self, tmp_path: Path, *, con_rsync: bool = True) -> None:
        self.script = tmp_path / "tools" / "backup-pull.sh"
        self.script.parent.mkdir()
        shutil.copy(ROOT / "tools" / "backup-pull.sh", self.script)
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        self.rsync_log, self.ssh_log = tmp_path / "rsync.args", tmp_path / "ssh.args"
        nomi = {"ssh": self.ssh_log, **({"rsync": self.rsync_log} if con_rsync else {})}
        for nome, log in nomi.items():
            corpo = f"#!/bin/sh\nprintf '%s\\n' \"$@\" > '{log}'\n"
            if nome == "ssh":
                corpo += 'exit "${SSH_ESITO:-0}"\n'
            else:
                corpo += "exit 0\n"
            (self.bin / nome).write_text(corpo)
            (self.bin / nome).chmod(0o755)
        self.dest = tmp_path / "disco"
        self.dest.mkdir()

    def lancia(self, *args: str, solo_finti: bool = False, **env: str) -> subprocess.CompletedProcess:
        path = str(self.bin) if solo_finti else f"{self.bin}:{os.environ['PATH']}"
        return subprocess.run([shutil.which("bash"), str(self.script), *args], capture_output=True,
                              text=True, env={**os.environ, "PATH": path, **env}, check=False)

    def argomenti(self, log: Path) -> list[str]:
        return log.read_text().splitlines() if log.exists() else []


def test_rsync_riceve_gli_argomenti_giusti_e_mai_delete(tmp_path: Path) -> None:
    _salta_se_manca_qualcosa("bash", "find", "du")
    b = Banco(tmp_path)
    r = b.lancia(HOST, str(b.dest))
    assert r.returncode == 0, r.stdout + r.stderr
    a = b.argomenti(b.rsync_log)
    assert a, "rsync non è stato lanciato"
    assert not any(x.startswith("--delete") or x == "--remove-source-files" for x in a), a
    assert "--partial-dir=.rsync-parziale" in a and "--timeout=300" in a and "--partial" in a
    assert a[a.index("-e") + 1] == "ssh -o ConnectTimeout=20"
    # i due livelli e i sidecar entrano; gli snapshot in chiaro no
    inclusi = [x.split("=", 1)[1] for x in a if x.startswith("--include=")]
    assert inclusi == ["/vps1777-*.tar.age", "/vps1777-*.tar.age.meta", "/archivio/",
                       "/archivio/vps1777-archivio-*.tar.age", "/archivio/vps1777-archivio-*.tar.age.meta"]
    assert not any("pre-update" in x for x in a)
    # rsync prende la prima regola che combacia: l'esclusione generale viene DOPO ogni inclusione
    i_escl = a.index("--exclude=*")
    assert all(a.index(f"--include={x}") < i_escl for x in inclusi)
    # sorgente e destinazione sono gli ultimi due argomenti, con la barra finale
    assert a[-2:] == [f"{HOST}:/home/vps1777/vps1777/backups/", f"{b.dest}/"]


def test_la_marca_della_copia_si_scrive_via_ssh_nel_repo_indicato(tmp_path: Path) -> None:
    _salta_se_manca_qualcosa("bash", "find", "du")
    b = Banco(tmp_path)
    r = b.lancia(HOST, str(b.dest), "/srv/prova/vps1777")
    assert r.returncode == 0, r.stdout + r.stderr
    assert b.argomenti(b.rsync_log)[-2] == f"{HOST}:/srv/prova/vps1777/backups/"
    a = b.argomenti(b.ssh_log)
    assert a[:3] == ["-o", "ConnectTimeout=20", HOST], a
    assert a[3] == "date -u +%Y-%m-%dT%H:%M:%SZ > '/srv/prova/vps1777/backups/.ultima-copia-fuori'"
    assert len(a) == 4


def test_se_la_marca_non_si_scrive_la_copia_resta_buona(tmp_path: Path) -> None:
    _salta_se_manca_qualcosa("bash", "find", "du")
    b = Banco(tmp_path)
    r = b.lancia(HOST, str(b.dest), SSH_ESITO="255")
    assert r.returncode == 0, r.stdout + r.stderr
    assert b.argomenti(b.rsync_log) and b.argomenti(b.ssh_log)


@pytest.mark.parametrize("args", [(), (HOST,), ("", "{dest}")])
def test_argomenti_mancanti_exit_2_e_niente_parte(tmp_path: Path, args: tuple) -> None:
    _salta_se_manca_qualcosa("bash")
    b = Banco(tmp_path)
    r = b.lancia(*[x.replace("{dest}", str(b.dest)) for x in args])
    assert r.returncode == 2
    assert not b.rsync_log.exists() and not b.ssh_log.exists()


def test_destinazione_assente_exit_2_e_niente_parte(tmp_path: Path) -> None:
    _salta_se_manca_qualcosa("bash")
    b = Banco(tmp_path)
    r = b.lancia(HOST, str(tmp_path / "hd-non-montato"))
    assert r.returncode == 2
    assert not (tmp_path / "hd-non-montato").exists(), "lo script ha creato la destinazione"
    assert not b.rsync_log.exists() and not b.ssh_log.exists()


def test_senza_rsync_exit_1_e_niente_parte(tmp_path: Path) -> None:
    _salta_se_manca_qualcosa("bash")
    b = Banco(tmp_path, con_rsync=False)
    r = b.lancia(HOST, str(b.dest), solo_finti=True)      # PATH = solo la cartella dei finti, senza rsync
    assert r.returncode == 1
    assert not b.ssh_log.exists()
