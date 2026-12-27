"""Il backup dell'archivio non porta gli indici della ricerca per senso, e rimetterlo su una macchina viva non li
cancella (scelta del proprietario, 27/12/2026: si ricalcolano, e peserebbero gigabyte su ogni copia).

Veri: `backup.sh` nei suoi due contesti, `restore.sh`, age e tar. Di finto c'è `docker`, che esegue sull'host i
comandi dei contenitori coi percorsi tradotti (lo stesso di `test_snapshot_senza_indici.py`)."""
from __future__ import annotations

import gzip
import io
import os
import re
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest
from test_snapshot_senza_indici import DOCKER_FINTO, v

ROOT = Path(__file__).resolve().parents[2]
RISPONDE = r"""#!/bin/sh
case "$1 $2" in
  "compose config") printf 'archive-data\ngateway-data\n'; exit 0 ;;
  "volume inspect") [ -d "$VOLROOT/$3" ]; exit $? ;;
esac
"""
DATI = {"uno.db", "due.db", "nome.vec.db-2.db"}
INDICI = {"uno.vec.db", "due.vec.db.parziale", "due.vec.db.parziale-journal"}
SCARTI = {"due.vec.db.parziale.copia", "uno.vec.db.caricamento"}


def _apri(archivio: Path, chiave: Path) -> tarfile.TarFile:
    dati = subprocess.run(["age", "-d", "-i", str(chiave), str(archivio)], capture_output=True, check=True).stdout
    if dati[:4] == bytes.fromhex("28b52ffd"):
        dati = subprocess.run(["zstd", "-dc"], input=dati, capture_output=True, check=True).stdout
    elif dati[:2] == b"\x1f\x8b":
        dati = gzip.decompress(dati)
    return tarfile.open(fileobj=io.BytesIO(dati))


@pytest.mark.parametrize("contesto", ["contenitore", "host"])
def test_andata_e_ritorno_senza_indici(tmp_path: Path, contesto: str) -> None:
    for c in ("age", "age-keygen", "tar", "bash"):
        if shutil.which(c) is None:
            pytest.skip(f"manca {c}")
    repo, vol, bin_, chiave = tmp_path / "repo", tmp_path / "volumi", tmp_path / "bin", tmp_path / "chiave.txt"
    (repo / "tools").mkdir(parents=True)
    for n in ("backup.sh", "restore.sh"):
        shutil.copy(ROOT / "tools" / n, repo / "tools")
    subprocess.run(["age-keygen", "-o", str(chiave)], check=True, capture_output=True)
    pubblica = subprocess.run(["age-keygen", "-y", str(chiave)], check=True, capture_output=True, text=True).stdout
    (repo / "tools" / "age-recipients.txt").write_text(pubblica)
    db = vol / "vps1777_archive-data" / "db"
    db.mkdir(parents=True)
    for n in DATI | INDICI | SCARTI:
        (db / n).write_text(f"{n} prima")
    (vol / "vps1777_gateway-data").mkdir()
    (vol / "vps1777_gateway-data" / "audit").write_text("prima")
    bin_.mkdir()
    (bin_ / "docker").write_text(RISPONDE + DOCKER_FINTO.split("\n", 1)[1])
    (bin_ / "docker").chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "HOME": str(tmp_path), "VOLROOT": str(vol), "AGE_KEY": str(chiave),
           "TMPDIR": str(tmp_path)}      # nel contesto contenitore backup.sh toglie i resti degli altri giri
    for k in ("COMPOSE_PROJECT_NAME", "VOLUMI_ARCHIVIO", "BACKUP_DIR", "BACKUP_VOLUMES_DIR", "ARCHIVIO_OGNI_GIORNI"):
        env.pop(k, None)
    if contesto == "contenitore":           # lì i volumi sono montati col nome corto
        montati = tmp_path / "montati"
        montati.mkdir()
        for n in ("archive-data", "gateway-data"):
            (montati / n).symlink_to(vol / f"vps1777_{n}")
        env["BACKUP_VOLUMES_DIR"] = str(montati)
    r = subprocess.run(["bash", str(repo / "tools" / "backup.sh")], capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stdout + r.stderr

    archivio = next((repo / "backups" / "archivio").glob("vps1777-archivio-*.tar.age"))
    with _apri(archivio, chiave) as t:
        fuori = {m.name.removeprefix("./"): m for m in t.getmembers()}
        assert b"indici: fuori" in t.extractfile(fuori["MANIFEST.txt"]).read()
        with tarfile.open(fileobj=t.extractfile(fuori["volumes/vps1777_archive-data.tar"])) as dentro:
            assert {Path(m.name).name for m in dentro.getmembers() if m.isfile()} == DATI

    (db / "uno.db").write_text("rovinato")
    (db / "dopo.db").write_text("caricato dopo")
    (db / "dopo.vec.db").write_text("vettori di messaggi che non ci sono più")
    r = subprocess.run(["bash", str(repo / "tools" / "restore.sh"), "--yes", str(archivio)], capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert {p.name: p.read_text() for p in db.iterdir()} == {n: f"{n} prima" for n in DATI | INDICI}
    assert "indice-notturno --accoda" in r.stdout and "li riallinea il giro notturno" in r.stdout


def test_i_tre_elenchi_degli_indici_dicono_la_stessa_cosa() -> None:
    """Ciò che non si copia o si tiene o è uno scarto: un nome scritto in un posto solo sarebbe un file perso."""
    backup = (ROOT / "tools" / "backup.sh").read_text(encoding="utf-8")
    nel_backup = {f"./db/*.{f}" for f in re.search(r"for _f in (.+); do", backup).group(1).split()}
    tenuti = set(re.findall(r'-path "(\./db/[^"]+)"', (ROOT / "tools" / "restore.sh").read_text(encoding="utf-8")))
    assert nel_backup == set(v.SNAPSHOT_SENZA)
    assert nel_backup - tenuti == {"./db/*.vec.db.parziale.copia", "./db/*.vec.db.caricamento"} and tenuti < nel_backup
