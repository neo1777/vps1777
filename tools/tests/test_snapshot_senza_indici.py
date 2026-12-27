"""Lo snapshot di prima di un aggiornamento non porta gli indici della ricerca per senso, e un ritorno indietro
li tiene (27/12/2026). Con venti archivi indicizzati ogni copia sarebbe cresciuta di gigabyte, fino a fermare gli
aggiornamenti per mancanza di spazio; e un ripristino che li cancella costa giorni di calcolo.

Veri: `snapshot_create`, `snapshot_restore`, `tools/restore.sh`, e i comandi che partono nei contenitori. Di finto
c'è `docker`: li esegue sull'host coi percorsi tradotti. L'ultima prova li esegue nel busybox fissato.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("vps1777_cli_senza_indici", ROOT / "tools" / "vps1777.py")
v = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v)

DOCKER_FINTO = r"""#!/bin/sh
[ "$1" = run ] || exit 0
while [ $# -gt 0 ]; do
  case "$1" in
    -v) shift
        case "$1" in
          *:/src.tar:ro) tarf="${1%:/src.tar:ro}" ;;
          *:/src:ro) src="$VOLROOT/${1%:/src:ro}" ;;
          /*:/dst) dst="${1%:/dst}" ;;
          *:/dst) dst="$VOLROOT/${1%:/dst}" ;;
        esac ;;
    -c) shift; cmd="$1" ;;
  esac
  shift
done
mkdir -p "$dst"
exec sh -c "$(printf '%s' "$cmd" | sed -e "s#/src\.tar#$tarf#g" -e "s#/src#$src#g" -e "s#/dst#$dst#g")"
"""

VECCHIO = 'rm -rf /dst/* /dst/..?* /dst/.[!.]* 2>/dev/null; tar -C /dst -xf /src.tar'


class Banco:
    def __init__(self, tmp: Path, mp: pytest.MonkeyPatch) -> None:
        self.repo, self.vol = tmp / "repo", tmp / "volumi"
        (self.repo / "tools").mkdir(parents=True)
        shutil.copy(ROOT / "tools" / "restore.sh", self.repo / "tools" / "restore.sh")
        (tmp / "bin").mkdir()
        (tmp / "bin" / "docker").write_text(DOCKER_FINTO)
        (tmp / "bin" / "docker").chmod(0o755)
        mp.setenv("PATH", f"{tmp / 'bin'}:{os.environ['PATH']}")
        mp.setenv("VOLROOT", str(self.vol))
        mp.setenv("HOME", str(tmp / "home"))
        self.db = self.vol / "vps1777_archive-data" / "db"
        self.db.mkdir(parents=True)
        (self.vol / "vps1777_gateway-data").mkdir()
        (self.vol / "vps1777_gateway-data" / "audit").write_text("prima")
        for nome in ("uno.db", "due.db", "uno.vec.db", "due.vec.db.parziale", "due.vec.db.parziale-journal",
                     "due.vec.db.parziale.copia", "nome.vec.db-2.db", ".nascosto"):
            (self.db / nome).write_text(f"{nome} prima")

    def nel_tar(self, snap: Path) -> set[str]:
        r = subprocess.run(["tar", "tf", str(snap / "archive-data.tar")], capture_output=True, text=True, check=True)
        return {Path(x).name for x in r.stdout.splitlines() if not x.endswith("/")}

    def restore_di_prima(self) -> None:
        """Gli strumenti della versione vecchia: il suo `restore.sh` svuota tutto e non sa degli indici."""
        f = self.repo / "tools" / "restore.sh"
        t = f.read_text()
        a, b = t.index("# Uno snapshot dalla 0.98.71"), t.index('log "Ripristino volumi Docker..."')
        f.write_text(t[:a] + f"SVUOTA='{VECCHIO}'\n" + t[b:])
        assert '"senza_indici"' not in f.read_text()


@pytest.fixture
def banco(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Banco:
    return Banco(tmp_path, monkeypatch)


def test_gli_indici_restano_fuori_e_gli_archivi_entrano_tutti(banco: Banco) -> None:
    snap = v.snapshot_create(banco.repo, "1.0.0", "1.1.0")
    # `nome.vec.db-2.db` è un archivio: un modello più largo l'avrebbe lasciato fuori, e il ripristino cancellato
    assert banco.nel_tar(snap) == {"uno.db", "due.db", "nome.vec.db-2.db", ".nascosto"}
    assert v.snapshot_meta(snap)["senza_indici"] is True


def test_un_ritorno_indietro_rimette_i_dati_e_tiene_gli_indici(banco: Banco) -> None:
    snap = v.snapshot_create(banco.repo, "1.0.0", "1.1.0")
    (banco.db / "uno.db").write_text("uno.db rovinato")
    (banco.db / "nome.vec.db-2.db").unlink()
    (banco.db / "dopo.db").write_text("caricato dopo")
    (banco.db / "dopo.vec.db").write_text("i vettori di un archivio che non ci sarà più")
    (banco.db / "con\na capo").write_text("un nome che spezza le righe")
    (banco.db.parent / "nuova" / "sotto").mkdir(parents=True)
    (banco.db.parent / "nuova" / "sotto" / "x").write_text("x")
    banco.restore_di_prima()                # un ritorno indietro rimette prima gli strumenti vecchi
    v.snapshot_restore(banco.repo, snap)
    assert {p.name: p.read_text() for p in banco.db.iterdir()} == {
        n: f"{n} prima" for n in ("uno.db", "due.db", "nome.vec.db-2.db", ".nascosto", "uno.vec.db",
                                  "due.vec.db.parziale", "due.vec.db.parziale-journal")}
    assert not (banco.db.parent / "nuova").exists()
    assert sorted(p.name for p in (banco.repo / "tools").iterdir()) == ["restore.sh"]


def test_gli_indici_tenuti_si_riallineano_da_soli(banco: Banco) -> None:
    """Il giro notturno aggiorna solo un indice più vecchio del suo DB: quello tenuto lo deve sembrare."""
    snap = v.snapshot_create(banco.repo, "1.0.0", "1.1.0")
    v.snapshot_restore(banco.repo, snap)
    righe = [f"{int((banco.db / 'uno.db').stat().st_mtime)} {int((banco.db / 'uno.vec.db').stat().st_mtime)} uno"]
    assert v._indici_da_aggiornare(righe, tutti=False) == [("uno", "il DB è più recente del suo indice")]


def test_uno_snapshot_di_prima_riporta_i_suoi_indici(banco: Banco) -> None:
    """Quelli già sul disco hanno gli indici dentro: si rimettono come sempre, e del volume non si tiene niente."""
    banco.restore_di_prima()
    snap = v.snapshot_create(banco.repo, "1.0.0", "1.1.0")
    assert "uno.vec.db" in banco.nel_tar(snap) and v.snapshot_meta(snap)["senza_indici"] is False
    shutil.copy(ROOT / "tools" / "restore.sh", banco.repo / "tools" / "restore.sh")
    (banco.db / "uno.vec.db").write_text("cambiato")
    (banco.db / "dopo.vec.db").write_text("nuovo")
    v.snapshot_restore(banco.repo, snap)
    assert (banco.db / "uno.vec.db").read_text() == "uno.vec.db prima" and not (banco.db / "dopo.vec.db").exists()


def test_vale_il_restore_della_release_in_arrivo(banco: Banco, tmp_path: Path) -> None:
    banco.restore_di_prima()
    (tmp_path / "bundle" / "tools").mkdir(parents=True)
    shutil.copy(ROOT / "tools" / "restore.sh", tmp_path / "bundle" / "tools" / "restore.sh")
    snap = v.snapshot_create(banco.repo, "1.0.0", "1.1.0", tmp_path / "bundle")
    assert "uno.vec.db" not in banco.nel_tar(snap)
    assert (snap / "restore.sh").read_bytes() == (ROOT / "tools" / "restore.sh").read_bytes()


def test_il_restore_dello_snapshot_ha_la_sua_impronta(banco: Banco) -> None:
    snap = v.snapshot_create(banco.repo, "1.0.0", "1.1.0")
    assert v.snapshot_rovinato(snap) == ""
    with (snap / "restore.sh").open("a") as f:
        f.write("# un bit in più\n")
    assert "restore.sh non è più quello" in v.snapshot_rovinato(snap)
    with pytest.raises(RuntimeError, match="rovinato"):
        v.snapshot_restore(banco.repo, snap)


def test_lo_stesso_nel_busybox_fissato(tmp_path: Path) -> None:
    """I comandi girano in busybox, non nel `tar` e nel `find` dell'host: qui si prova quello vero."""
    if shutil.which("docker") is None or subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        pytest.skip("Docker non risponde")
    vol, fuori = tmp_path / "vol", tmp_path / "fuori"
    (vol / "db").mkdir(parents=True)
    fuori.mkdir()
    for nome in ("uno.db", "uno.vec.db", "nome.vec.db-2.db", "due.db", "due.vec.db.parziale"):
        (vol / "db" / nome).write_text(nome)
    senza = "".join(f" --exclude '{m}'" for m in v.SNAPSHOT_SENZA)
    testo = (ROOT / "tools" / "restore.sh").read_text()
    svuota = testo[testo.index("SVUOTA='set -e") + len("SVUOTA='"):]
    svuota = svuota[:svuota.index("done'\n") + len("done")]
    prova = (f"set -e; cd /src; tar cf /fuori/x.tar{senza} .; cp /fuori/x.tar /src.tar; "
             "echo rovinato > /src/db/uno.db; echo x > /src/db/dopo.vec.db; ln -s /src /dst; " + svuota +
             "\ncat db/uno.db; echo; ls db; stat -c %Y db/uno.vec.db; rm -rf /src/db")
    r = subprocess.run(["docker", "run", "--rm", "--network", "none", "-v", f"{vol}:/src", "-v", f"{fuori}:/fuori",
                        "--entrypoint", "sh", v.BUSYBOX, "-c", prova], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["uno.db", "due.db", "due.vec.db.parziale", "nome.vec.db-2.db", "uno.db", "uno.vec.db",
                                "946684800"]
