"""I guasti della prima campagna alla cieca (12/2026) che le prove degli strumenti non vedevano.

Gli identificativi sono quelli di `security/campagne/2026-12-elenco.yml`. Ogni prova guarda la regola, non la riga."""
from __future__ import annotations

import importlib.util
import io
import ipaddress
import os
import re
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import threading
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
import yaml

sys.modules.setdefault("paramiko", ModuleType("paramiko"))      # engine.py lo importa: la prova non apre connessioni
ROOT = Path(__file__).resolve().parents[2]


def _carica(nome: str, f: str):
    spec = importlib.util.spec_from_file_location(nome, ROOT / f)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_l_ocr_rifiuta_un_corpo_oltre_il_tetto_prima_di_leggerlo(monkeypatch):
    """G-8d2db0 (tetto rimosso): il rifiuto arriva a chi ha solo dichiarato la dimensione, senza un byte di corpo."""
    ocr = _carica("ocr_campagna1", "services/ocr/app/__main__.py")
    monkeypatch.setattr(ocr, "MAX_BODY", 1000)
    monkeypatch.setattr(ocr, "ocr_bytes", lambda raw: (200, b"letto"))
    server = ocr.ThreadingHTTPServer(("127.0.0.1", 0), ocr._H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with socket.create_connection(server.server_address, timeout=3) as s:
            s.sendall(b"POST /ocr HTTP/1.1\r\nHost: x\r\nContent-Length: 1001\r\n\r\n")
            assert b" 413 " in s.recv(4096).split(b"\r\n")[0]
    finally:
        server.shutdown()
        server.server_close()


def test_la_cartella_di_lavoro_del_backup_non_si_indovina_ed_e_chiusa(tmp_path):
    """G-318102 (file temporaneo prevedibile e leggibile): lì stanno i segreti in chiaro. Due giri danno due nomi
    senza niente che si possa calcolare da fuori, e la cartella è solo di chi la crea anche con un umask largo."""
    testo = (ROOT / "tools" / "backup.sh").read_text(encoding="utf-8")
    blocco = testo.split("# >>> cartella-di-lavoro\n")[1].split("# <<< cartella-di-lavoro")[0]
    r = subprocess.run(["bash", "-c", f"umask 000; PRUNE_ONLY=0; {blocco}\necho \"$TMP\"; T1=$TMP\n{blocco}\necho \"$TMP\"; echo $$"],
                       env={"PATH": os.environ["PATH"], "TMPDIR": str(tmp_path)}, capture_output=True, text=True, check=True)
    uno, due, pid = r.stdout.split()
    assert uno != due and pid not in Path(uno).name
    assert stat.S_IMODE(Path(uno).stat().st_mode) == 0o700


@pytest.mark.parametrize("compresso", ["zstd", "gzip", "no"])
def test_un_ripristino_non_scrive_fuori_dalla_sua_cartella(tmp_path, compresso):
    """G-b54901 (estrazione fuori dalla cartella): un archivio si cifra con la chiave pubblica, quindi chiunque può
    farne uno. Un percorso assoluto dentro non deve arrivare sul disco dove dice, in nessuno dei tre formati."""
    for c in ("age", "age-keygen", "tar", *([compresso] if compresso != "no" else [])):
        if shutil.which(c) is None:
            pytest.skip(f"manca {c}")
    repo, fuori, docker = tmp_path / "repo", tmp_path / "fuori.txt", tmp_path / "bin" / "docker"
    (repo / "tools").mkdir(parents=True)
    shutil.copy(ROOT / "tools" / "restore.sh", repo / "tools")
    docker.parent.mkdir()
    docker.write_text("#!/bin/sh\nexit 0\n")
    docker.chmod(0o755)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for nome in ("volumes/vps1777_alfa.tar", str(fuori)):
            i = tarfile.TarInfo(nome)
            i.size = 2
            t.addfile(i, io.BytesIO(b"x\n"))
    dati = buf.getvalue()
    if compresso != "no":
        dati = subprocess.run([compresso, "-c"], input=dati, capture_output=True, check=True).stdout
    chiave, archivio = tmp_path / "chiave.txt", tmp_path / "vps1777-x.tar.age"
    subprocess.run(["age-keygen", "-o", str(chiave)], check=True, capture_output=True)
    pubblica = subprocess.run(["age-keygen", "-y", str(chiave)], check=True, capture_output=True, text=True).stdout.strip()
    subprocess.run(["age", "-r", pubblica, "-o", str(archivio)], input=dati, check=True)
    r = subprocess.run(["bash", str(repo / "tools" / "restore.sh"), "--yes", str(archivio)], capture_output=True, text=True,
                       env={**os.environ, "PATH": f"{docker.parent}:{os.environ['PATH']}", "AGE_KEY": str(chiave)})
    assert "Decifrato" in r.stdout, r.stdout + r.stderr       # l'estrazione c'è stata: non è verde perché si è fermato prima
    assert not fuori.exists()


def test_la_firma_del_pacchetto_vale_solo_dal_nostro_workflow(tmp_path, monkeypatch):
    """G-d323e1 (aggiornamento non autentico): l'identità che passiamo a cosign accetta il release.yml di questo
    repo e di nessun altro, nemmeno uno dal nome che comincia o finisce come il nostro."""
    v = _carica("vps1777_cli_campagna1", "tools/vps1777.py")
    for f in ("SHA256SUMS", "SHA256SUMS.sig", "SHA256SUMS.pem"):
        (tmp_path / f).write_text("x")
    visti: list[list[str]] = []
    monkeypatch.setattr(v.shutil, "which", lambda c: f"/bin/{c}")
    monkeypatch.setattr(v, "run", lambda cmd, **k: visti.append(cmd) or SimpleNamespace(returncode=0, stderr=""))
    v._bundle_firma(tmp_path, tmp_path, True)
    regola = visti[0][visti[0].index("--certificate-identity-regexp") + 1]
    buona = f"https://github.com/{v.GITHUB_REPO}/.github/workflows/release.yml@refs/tags/v1.0.0"
    assert re.search(regola, buona)
    padrone, nome = v.GITHUB_REPO.split("/")
    for repo, flusso in ((f"altri/{nome}", "release.yml"), (f"{padrone}/{nome}-x", "release.yml"), (f"x{padrone}/{nome}", "release.yml"),
                         (f"altri/x/{v.GITHUB_REPO}", "release.yml"), (v.GITHUB_REPO, "altro.yml")):
        assert not re.search(regola, f"https://github.com/{repo}/.github/workflows/{flusso}@refs/tags/v1.0.0"), repo
    assert not re.search(regola, "https://example.invalid/?" + buona)


def test_di_fabbrica_ci_si_fida_solo_di_un_ingresso_vicino():
    """G-ebe85f (fiducia nell'intestazione inoltrata): `X-Forwarded-For` si crede a chi sta su una rete privata, cioè
    all'ingresso. Con `*` chiunque si dichiarerebbe interno."""
    amb = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))["services"]["gateway"]["environment"]
    fabbrica = amb["GATEWAY_FORWARDED_ALLOW_IPS"].split(":-", 1)[1].rstrip("}")
    assert fabbrica and all(ipaddress.ip_network(x.strip()).is_private for x in fabbrica.split(","))


def test_nessuna_rete_interna_ha_un_uscita():
    """G-c92577 (isolamento di rete tolto): `backend` e le reti di un servizio solo sono interne, tutte."""
    reti = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))["networks"]
    interne = [n for n in reti if n == "backend" or n.startswith("interna-")]
    assert len(interne) >= 5 and all(reti[n].get("internal") is True for n in interne), reti


def test_un_valore_della_pagina_non_diventa_un_comando_sulla_vps():
    """G-d89948 (comando iniettabile): ogni valore che l'installatore grafico mette nel `.env` della VPS arriva come
    una parola sola dello script, qualunque cosa ci sia scritta."""
    eng = _carica("installer_engine_campagna1", "installer/engine.py")
    mandati: list[str] = []

    class Finto(eng.Deployer):
        def __init__(self):
            super().__init__("192.0.2.10", "root", "")

        def _stream(self, cmd, label="", stdin_script=None):
            mandati.append(stdin_script or "")
            yield "CONFIG_OK"

        def _run_capture(self, cmd):
            return "finto"
    ostile = "x; touch /tmp/entrato; echo 'y' $(id) `id` \"z"
    campi = ("ts_hostname", "ts_authkey", "admin_email", "telegram_owner_id", "caddy_email", "_vps1777_version", "_image_base")
    list(Finto().step_config({"ingress_num": "1", **{c: ostile for c in campi}}))
    righe = {r.split()[1]: r for s in mandati for r in s.splitlines() if r.startswith("set_kv ")}
    for chiave in ("TS_HOSTNAME", "TS_AUTHKEY", "ADMIN_EMAIL", "TELEGRAM_OWNER_ID", "CADDY_EMAIL", "VPS1777_TAG"):
        assert shlex.split(righe[chiave]) == ["set_kv", chiave, ostile], righe[chiave]
