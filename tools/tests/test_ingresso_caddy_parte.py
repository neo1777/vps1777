"""L'ingresso Caddy PARTE, serve in HTTPS e il suo controllo di salute dice il vero.

Fino al 21/12/2026 non partiva: l'indirizzo del sito era `{env.CADDY_DOMAIN}`, che Caddy risolve
a configurazione già caricata, e all'avvio usciva con «subject does not qualify for certificate».
E una volta acceso sarebbe rimasto «unhealthy»: il wget del compose finiva su https://127.0.0.1.
Le prove di prima LEGGEVANO il Caddyfile, nessuna lo dava a Caddy. Questa lo accende: immagine,
capability e controllo di salute sono quelli di compose.ingress.caddy.yaml. È finto solo il
gateway (un altro Caddy che risponde una frase) e il dominio è `vps.localhost`, per cui Caddy
usa la sua autorità interna invece di Let's Encrypt. `Caddyfile.dns01` è lo stesso file più una
riga (lo pretende test_caddy_dns01.py): qui se ne guarda la forma, il plugin sta in un'altra immagine.
"""
from __future__ import annotations

import os
import re
import shutil
import socket
import ssl
import subprocess
import time
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")
ROOT = Path(__file__).resolve().parents[2]
CADDY = yaml.safe_load((ROOT / "compose.ingress.caddy.yaml").read_text(encoding="utf-8"))["services"]["caddy"]
DOMINIO = "vps.localhost"


@pytest.mark.parametrize("nome", ["Caddyfile", "Caddyfile.dns01"])
def test_i_valori_si_risolvono_quando_caddy_legge_il_file(nome: str) -> None:
    codice = [r for r in (ROOT / "ingress" / nome).read_text(encoding="utf-8").splitlines()
              if not r.lstrip().startswith("#")]
    assert not [r for r in codice if "{env." in r], "un `{env.…}` si risolve troppo tardi: Caddy non parte"
    assert "{$CADDY_DOMAIN} {" in codice and "http://127.0.0.1 {" in codice


def _docker(*a: str, **k) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *a], capture_output=True, text=True, timeout=120, **k)


def _https(porta: int, percorso: str) -> str:
    """Una richiesta HTTPS col nome giusto (SNI e Host), qualunque cosa risolva `vps.localhost` qui."""
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE   # l'autorità è quella interna di Caddy
    with socket.create_connection(("127.0.0.1", porta), timeout=5) as s, \
            ctx.wrap_socket(s, server_hostname=DOMINIO) as t:
        t.sendall(f"GET {percorso} HTTP/1.1\r\nHost: {DOMINIO}\r\nConnection: close\r\n\r\n".encode())
        pezzi = []
        while pezzo := t.recv(4096):
            pezzi.append(pezzo)
    return b"".join(pezzi).decode()


def test_l_ingresso_parte_serve_in_https_ed_e_sano() -> None:
    if shutil.which("docker") is None or _docker("info").returncode != 0:
        if os.environ.get("GITHUB_ACTIONS"):
            pytest.fail("nella CI docker c'è: un salto qui sarebbe un verde finto")
        pytest.skip("manca docker")
    base = f"prova-caddy-{os.getpid()}"
    gw, cad = f"{base}-gw", f"{base}-caddy"
    limiti = [x for c in CADDY["cap_drop"] for x in ("--cap-drop", c)]
    limiti += [x for c in CADDY["cap_add"] for x in ("--cap-add", c)]
    limiti += [x for o in CADDY["security_opt"] for x in ("--security-opt", o)]
    salute = CADDY["healthcheck"]["test"]
    assert salute[0] == "CMD"
    try:
        assert _docker("network", "create", base).returncode == 0
        r = _docker("run", "-d", "--name", gw, "--network", base, "--network-alias", "gateway",
                    CADDY["image"], "caddy", "respond", "--listen", ":8080", "sono il gateway")
        assert r.returncode == 0, r.stderr
        r = _docker("run", "-d", "--name", cad, "--network", base, *limiti, "-p", "127.0.0.1::443",
                    "-e", f"CADDY_DOMAIN={DOMINIO}", "-e", "CADDY_EMAIL=prova@example.invalid",
                    "-v", f"{ROOT / 'ingress' / 'Caddyfile'}:/etc/caddy/Caddyfile:ro", CADDY["image"])
        assert r.returncode == 0, r.stderr
        risposta, ultimo = "", ""
        for _ in range(60):
            vivo = _docker("inspect", "-f", "{{.State.Running}}", cad).stdout.strip()
            assert vivo == "true", "Caddy è uscito:\n" + _docker("logs", "--tail", "3", cad).stderr
            try:
                porta = int(re.search(r":(\d+)", _docker("port", cad, "443").stdout)[1])
                risposta = _https(porta, "/ciao")
                break
            except (OSError, TypeError) as exc:
                ultimo = repr(exc)
                time.sleep(0.5)
        assert " 200 " in risposta.split("\r\n")[0] and "sono il gateway" in risposta, risposta or ultimo
        r = _docker("exec", cad, *salute[1:])
        assert r.returncode == 0, "il controllo di salute del compose dà malato un Caddy che serve:\n" + r.stderr
    finally:
        _docker("rm", "-f", gw, cad)
        _docker("network", "rm", base)
