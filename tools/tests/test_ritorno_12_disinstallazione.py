"""Strada 12 — i comandi della «Disinstallazione» di docs/INSTALL.md, eseguiti, e collaudo-resti.sh come misura.

Mancava perché i comandi della guida non li esegue nessuno: test_disinstallazione_nomina_cio_che_resta.py
legge solo il testo della guida, e tools/collaudo-resti.sh (provato da test-collaudo-resti.sh con
resti messi a mano) controlla ciò che resta ma non lo lega ai comandi che dovrebbero toglierlo.
Qui si ESTRAGGONO i blocchi ```bash della sezione, si eseguono su una «macchina» in tmp, e poi
`tools/collaudo-resti.sh` VERO deve dire 0. Prima dei comandi deve dire 1 (la macchina ha resti).

FINTI, ai bordi, nel PATH: `sudo` (esegue il comando), `systemctl` (registra), `docker` (tiene lo
stato in file: container, volumi, reti, immagini; `compose down` toglie i container d'ingresso solo
con --remove-orphans e i volumi solo con -v; `network rm` e `image prune -a` tolgono davvero).
Nei comandi estratti i tre percorsi assoluti di sistema (/etc/systemd/system, /usr/local/bin/vps1777,
/var/lib/systemd/timers) sono ridiretti sotto una radice in tmp, con la prova che non ne resti
nessuno non ridiretto: la prova non può toccare la macchina su cui gira. `~` è la HOME di tmp.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

DOCKER_FINTO = r"""#!/bin/sh
echo "$*" >> "$STATO/chiamate"
tutti=" $* "
case "$1" in
  info) exit 0 ;;
  compose)
    if [ "$2" = down ]; then
      case "$tutti" in
        *" --remove-orphans "*) : > "$STATO/container" ;;
        *) grep -v '^ingress' "$STATO/container" > "$STATO/c.tmp"; mv "$STATO/c.tmp" "$STATO/container" ;;
      esac
      # `down` senza `-f` conosce solo i volumi di compose.yaml: quelli degli overlay restano (misurato l'1/1/2027)
      case "$tutti" in *" -v "*) grep 'overlay' "$STATO/volumi" > "$STATO/v.tmp"; mv "$STATO/v.tmp" "$STATO/volumi" ;; esac
    fi
    exit 0 ;;
  ps) cat "$STATO/container"; exit 0 ;;
  volume)
    case "$2" in
      ls) cat "$STATO/volumi" ;;
      rm) shift 2
          for n in "$@"; do grep -vx "$n" "$STATO/volumi" > "$STATO/v.tmp"; mv "$STATO/v.tmp" "$STATO/volumi"; done ;;
    esac
    exit 0 ;;
  network)
    case "$2" in
      ls) cat "$STATO/reti" ;;
      rm) shift 2
          for n in "$@"; do grep -vx "$n" "$STATO/reti" > "$STATO/r.tmp"; mv "$STATO/r.tmp" "$STATO/reti"; done ;;
    esac
    exit 0 ;;
  images) cat "$STATO/immagini"; exit 0 ;;
  image) [ "$2" = prune ] && : > "$STATO/immagini"; exit 0 ;;
esac
exit 0
"""


def _salta_se_manca_qualcosa(*comandi: str) -> None:
    for c in comandi:
        if shutil.which(c) is None:
            pytest.skip(f"manca {c}")


def _comandi_della_guida() -> str:
    testo = (ROOT / "docs" / "INSTALL.md").read_text(encoding="utf-8")
    sezione = testo.split("## Disinstallazione\n", 1)[1]
    sezione = re.split(r"^## ", sezione, maxsplit=1, flags=re.M)[0]
    blocchi = re.findall(r"```bash\n(.*?)```", sezione, re.S)
    assert len(blocchi) >= 3, "la sezione non ha più i tre blocchi di comandi: la prova va riletta"
    return "\n".join(blocchi)


def test_i_comandi_della_guida_tolgono_tutto_cio_che_collaudo_resti_cerca(tmp_path: Path) -> None:
    _salta_se_manca_qualcosa("bash", "xargs", "rm", "basename")
    radice, home, stato, bin_ = tmp_path / "radice", tmp_path / "home", tmp_path / "stato", tmp_path / "bin"
    repo = tmp_path / "repo"
    config = home / ".config" / "vps1777"
    for d in (radice / "etc/systemd/system", radice / "usr/local/bin", radice / "var/lib/systemd/timers",
              config, stato, bin_, repo / "secrets"):
        d.mkdir(parents=True)
    # la «macchina» dopo un'installazione, con ciò che la guida dice di togliere
    for n in ("vps1777-auto-update.timer", "vps1777-auto-update.service"):
        (radice / "etc/systemd/system" / n).write_text("[Unit]\n")
    (radice / "usr/local/bin/vps1777").write_text("#!/bin/sh\n")
    (radice / "var/lib/systemd/timers/stamp-vps1777-auto-update.timer").write_text("")
    (config / "admin-password-20260101-000000.txt").write_text("x\n")
    (config / "gateway-secret-20260101-000000.txt").write_text("y\n")
    (config / "age-key.txt").write_text("AGE-SECRET-KEY-FINTA\n")       # NON è un resto
    (repo / "secrets" / "gateway_secret.txt").write_text("z\n")
    (repo / "compose.yaml").write_text("name: vps1777\n")
    for nome, righe in {"container": "gateway-1\ningress-tailscale-1\n", "volumi": "vps1777_gateway-data\nvps1777_overlay-data\n",
                        "reti": "rete-funnel\nrete-default\n",
                        "immagini": "ghcr.example.invalid/vps1777-gateway\n"}.items():
        (stato / nome).write_text(righe)
    systemctl_log = tmp_path / "systemctl.log"
    for nome, corpo in {"docker": DOCKER_FINTO,
                        "sudo": '#!/bin/sh\n[ "$1" = "-n" ] && shift\nexec "$@"\n',
                        "systemctl": f'#!/bin/sh\necho "$*" >> \'{systemctl_log}\'\nexit 0\n'}.items():
        (bin_ / nome).write_text(corpo)
        (bin_ / nome).chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "HOME": str(home), "STATO": str(stato),
           "RESTI_RADICE": str(radice), "RESTI_CONFIG": str(config)}
    env.pop("XDG_CONFIG_HOME", None)

    def collaudo() -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(ROOT / "tools" / "collaudo-resti.sh")], capture_output=True,
                              text=True, env=env, check=False)

    prima = collaudo()
    assert prima.returncode == 1, "la macchina di partenza deve avere resti:\n" + prima.stdout + prima.stderr

    # i comandi della guida, con i tre percorsi di sistema sotto la radice di prova
    script = _comandi_della_guida()
    script = re.sub(r"(?<![\w/.-])(/etc/systemd/system|/usr/local/bin/vps1777|/var/lib/systemd/timers)",
                    lambda m: str(radice) + m.group(1), script)
    for m in re.finditer(r"/(?:etc|usr|var)/", script):
        assert script[max(0, m.start() - len(str(radice))):m.start()] == str(radice), \
            f"un percorso di sistema non è stato ridiretto: {script[m.start():m.start() + 40]}"
    r = subprocess.run(["bash", "-c", script], cwd=repo, capture_output=True, text=True, env=env, check=False)
    assert r.returncode == 0, r.stdout + r.stderr

    # il DATO: ciò che la guida promette di togliere non c'è più
    assert not list((radice / "etc/systemd/system").glob("vps1777-*"))
    assert not (radice / "usr/local/bin/vps1777").exists()
    assert not list((radice / "var/lib/systemd/timers").glob("stamp-vps1777-*"))
    assert not (repo / "secrets").exists()
    assert not list(config.glob("admin-password-*.txt")) and not list(config.glob("gateway-secret-*.txt"))
    assert (config / "age-key.txt").exists(), "la chiave dei backup non va tolta"
    # e i comandi hanno chiesto ciò che dicono: disable --now per ogni unit, poi daemon-reload
    chiamate = systemctl_log.read_text().splitlines()
    assert sorted(c for c in chiamate if c.startswith("disable")) == sorted(
        f"disable --now {n}" for n in ("vps1777-auto-update.service", "vps1777-auto-update.timer"))
    assert chiamate[-1] == "daemon-reload"

    dopo = collaudo()
    assert dopo.returncode == 0, "restano cose dopo i comandi della guida:\n" + dopo.stdout + dopo.stderr
