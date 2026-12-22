"""Il backup dall'host salva anche i volumi degli overlay attivi (29/09/2026).

`backup.sh` chiedeva la lista a `docker compose config --volumes` SENZA `-f`, cioè al solo
compose.yaml, mentre il suo commento prometteva «segue gli overlay attivi (se caddy è su, i
suoi volumi ci sono)». Misurato sulla VPS: 5 volumi, gli stessi con o senza l'ingress. Con
Caddy i certificati, con Portainer i suoi dati, non entravano in nessun backup. Qui si
esegue il blocco vero di backup.sh con un `docker` finto che risponde come un host con
l'ingress Caddy attivo.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

RADICE = Path(__file__).resolve().parents[2]

FINTO = r'''
docker() {
  case "$*" in
    "compose config --volumes") printf 'gateway-data\narchive-data\ngateway-uploads\nnlm-artifacts\n' ;;
    "volume ls -q --filter label=com.docker.compose.project=vps1777")
      printf 'vps1777_gateway-data\nvps1777_archive-data\nvps1777_gateway-uploads\nvps1777_nlm-artifacts\nvps1777_caddy-data\nvps1777_caddy-config\nvps1777_backup-tmp\nvps1777_mio-backup-tmp\n' ;;
    *) return 1 ;;
  esac
}
die() { echo "DIE $*"; exit 3; }
'''


def _blocco() -> str:
    righe = (RADICE / "tools" / "backup.sh").read_text(encoding="utf-8").splitlines()
    i = next(n for n, r in enumerate(righe) if ">>> volumi-del-progetto" in r)
    f = next(n for n, r in enumerate(righe) if "<<< volumi-del-progetto" in r)
    return "\n".join(righe[i:f + 1])


def _esegui(env_extra: str = "") -> set[str]:
    script = f"set -u; COMPOSE_PROJECT_NAME=vps1777\n{env_extra}\n{FINTO}\n{_blocco()}\nprintf '%s\\n' $VOLS_LOGICI"
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    return set(r.stdout.split())


def test_i_volumi_di_caddy_entrano_nella_lista():
    vols = _esegui()
    assert {"caddy-data", "caddy-config"} <= vols, vols


def test_i_volumi_del_base_restano():
    vols = _esegui()
    assert {"gateway-data", "archive-data", "gateway-uploads", "nlm-artifacts"} <= vols, vols


def test_nessun_doppione():
    script_out = _esegui()
    assert len(script_out) == 7, script_out


def test_i_dump_in_chiaro_del_container_non_entrano_e_solo_loro():
    """`backup-tmp` ha l'etichetta del progetto, ma tiene i file temporanei del container dei backup
    (22/12/2026). Il nome si confronta intero: un volume che lo contiene è un volume come gli altri."""
    vols = _esegui()
    assert "backup-tmp" not in vols and "mio-backup-tmp" in vols, vols


def test_una_voce_di_altri_che_sparisce_da_tmp_non_ferma_la_pulizia(tmp_path):
    """`find` che scorre una /tmp condivisa esce 1 se una voce qualunque sparisce mentre la legge, e
    con `set -e` il backup moriva lì (22/12/2026). La pulizia guarda solo i nomi suoi."""
    testo = (RADICE / "tools" / "backup.sh").read_text(encoding="utf-8")
    blocco = testo.split("# >>> cartella-di-lavoro\n", 1)[1].split("# <<< cartella-di-lavoro\n", 1)[0]
    codice = "\n".join(r for r in blocco.splitlines() if not r.strip().startswith("#"))
    assert "find " not in codice
    (tmp_path / "vps1777-backup.vecchio").mkdir()
    (tmp_path / "vps1777-backup.vecchio" / "segreto").write_text("x", encoding="utf-8")
    (tmp_path / "di-un-altro").write_text("resta", encoding="utf-8")
    subprocess.run(["bash", "-euc", f"PRUNE_ONLY=0\n{blocco}"], check=True, timeout=30,
                   env={"PATH": "/usr/bin:/bin", "TMPDIR": str(tmp_path), "BACKUP_VOLUMES_DIR": "/x"})
    nomi = sorted(f.name for f in tmp_path.iterdir())
    assert "di-un-altro" in nomi and "vps1777-backup.vecchio" not in nomi and len(nomi) == 2, nomi
