"""Strada 5 — l'installatore grafico rilanciato non rigenera i segreti né il recipient age.

Mancava perché le prove di installer/engine.py guardano i passi con una VPS simulata (come
test_installer_riavvio.py) e nessuna esegue lo script che `step_config` manda alla VPS. engine.py
promette in due punti di lasciare stare ciò che c'è: «gateway_secret e oauth_signing restano
stabili … non li rigeneriamo se già presenti» (step_config) e «recipient age già presente sulla
VPS (lascio com'è)» (step_age). Qui `Deployer.step_config` e `Deployer.step_age` veri girano due
volte; lo script che producono viene eseguito con bash in una cartella tmp; si rileggono i byte.

FINTO, ai bordi: la connessione SSH. `_stream` esegue lo script in locale con `bash -s` (come fa
la VPS, via stdin), `_sudo` lascia il comando com'è, `_run_capture` lo esegue in locale;
`REMOTE_DIR` punta a tmp. Si salta se manca bcrypt: step_config altrimenti manderebbe la
password in chiaro da hashare con python3 -c, e la prova non lancia mai pip.
"""
from __future__ import annotations

import importlib.util
import shutil
import re
import os
import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

_paramiko = sys.modules.setdefault("paramiko", types.ModuleType("paramiko"))
if not hasattr(_paramiko, "AuthenticationException"):
    _paramiko.AuthenticationException = type("AuthenticationException", (Exception,), {})
_spec = importlib.util.spec_from_file_location(
    "installer_engine_ritorno05", Path(__file__).resolve().parents[2] / "installer" / "engine.py")
eng = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(eng)

SEGRETI = ("admin_password_bcrypt", "gateway_secret", "oauth_signing_secret", "archive_desc_secret",
           "telegram_bot_token", "telegram_webapp_secret")


def _deployer(monkeypatch, remota: Path):
    d = eng.Deployer.__new__(eng.Deployer)
    d.result = {}
    monkeypatch.setattr(eng, "REMOTE_DIR", str(remota))

    def stream(cmd, label="", stdin_script=None, **k):
        r = subprocess.run(["bash", "-s"], input=stdin_script, capture_output=True, text=True,
                           check=False)
        assert r.returncode == 0, r.stdout + r.stderr
        yield from r.stdout.splitlines()

    def cattura(cmd):
        return subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, check=False).stdout

    d._stream, d._sudo_stdin, d._sudo, d._run_capture = stream, (lambda: "bash -s"), (lambda s: s), cattura
    return d


def _foto(remota: Path) -> dict[str, bytes]:
    f = {".env": (remota / ".env").read_bytes()}
    for nome in SEGRETI:
        f[nome] = (remota / "secrets" / f"{nome}.txt").read_bytes()
    return f


def test_il_secondo_giro_dell_installer_lascia_segreti_e_recipient(monkeypatch, tmp_path: Path) -> None:
    pytest.importorskip("bcrypt", reason="step_config senza bcrypt manderebbe il chiaro alla VPS")
    remota = tmp_path / "vps1777"
    (remota / "tools").mkdir(parents=True)
    (remota / ".env.example").write_text("VPS1777_TAG=\n")
    d = _deployer(monkeypatch, remota)
    token = "123456789:" + "A" * 35
    p = {"ingress_num": "2", "caddy_domain": "vps.example.invalid", "admin_email": "prova@example.invalid",
         "telegram_owner_id": "123456789", "telegram_bot_token": token, "_vps1777_version": "0.0.0-banco"}

    list(d.step_config(p))
    prima = _foto(remota)
    # la password consegnata alla fine è quella il cui hash sta sulla VPS
    bcrypt = pytest.importorskip("bcrypt")
    assert bcrypt.checkpw(d.result["ADMIN_PWD"].encode(), prima["admin_password_bcrypt"].strip())
    assert not d.result.get("ADMIN_PWD_TENUTA")
    assert all(prima.values()), "al primo giro un segreto è vuoto"
    assert (remota / "secrets" / "gateway_secret.txt").stat().st_mode & 0o777 == 0o600

    # secondo giro: il pannello, senza il token di Telegram (non deve svuotare quello installato)
    p2 = {**p, "telegram_bot_token": ""}
    d.result = {}
    righe = list(d.step_config(p2))
    # la password resta (nella foto qui sotto), e nessuno ne consegna una che non funziona
    assert "ADMIN_PWD" not in d.result and d.result["ADMIN_PWD_TENUTA"] == "1"
    assert not any(r.startswith("RESULT_ADMIN_PWD=") for r in righe)
    assert any("resta quella" in r for r in righe) and not any("generata" in r for r in righe)
    dopo = _foto(remota)
    for nome, dati in prima.items():
        assert dopo[nome] == dati, f"{nome} è cambiato al secondo giro dell'installer"

    # il recipient age già sulla VPS resta, e la coppia del PC non viene nemmeno cercata
    recipient = ("age1" + "q" * 58 + "\n").encode()
    (remota / "tools" / "age-recipients.txt").write_bytes(recipient)
    monkeypatch.setattr(eng, "age_ensure_keypair_on_pc",
                        lambda: pytest.fail("step_age ha cercato una chiave con un recipient già presente"))
    list(d.step_age())
    assert (remota / "tools" / "age-recipients.txt").read_bytes() == recipient


def test_se_un_passo_dopo_si_rompe_la_password_e_gia_arrivata_alla_pagina(monkeypatch, tmp_path: Path) -> None:
    """Rilievo di Sagoma: scritta al passo 3, un `docker pull` che cade al 4, e la password compariva
    solo a installazione riuscita. Il rilancio la TIENE: senza averla vista prima, è persa."""
    bcrypt = pytest.importorskip("bcrypt")
    remota = tmp_path / "vps1777"
    remota.mkdir()
    (remota / ".env.example").write_text("VPS1777_TAG=\n")
    modello = _deployer(monkeypatch, remota)

    class Rotto(eng.Deployer):
        def __init__(self, *a, **k):
            self.result, self.ip = {}, "192.0.2.10"
            for n in ("_stream", "_sudo_stdin", "_sudo", "_run_capture"):
                setattr(self, n, getattr(modello, n))
        def connect(self): pass
        def close(self): pass
        def detect_os(self): return "banco"
        def step_prepare(self): yield "preparata"
        def step_upload(self): yield "caricato"
        def step_age(self): yield "age"
        def step_pull(self, *a):
            yield "scarico"
            raise eng.DeployError("il registro non risponde")

    monkeypatch.setattr(eng, "Deployer", Rotto)
    p = {"ip": "192.0.2.10", "ingress_num": "2", "caddy_domain": "vps.example.invalid",
         "admin_email": "prova@example.invalid", "vps1777_version": "0.0.0"}

    def giro() -> list[str]:
        righe = []
        try:
            for r in eng.run(dict(p)):
                righe.append(r)
        except eng.DeployError:
            pass
        assert "scarico" in righe, "il giro si è rotto prima del passo che questa prova rompe: " + repr(righe[-3:])
        return [r.partition("=")[2] for r in righe if r.startswith("RESULT_ADMIN_PWD=")]

    consegnata = giro()
    hash_vps = (remota / "secrets" / "admin_password_bcrypt.txt").read_bytes().strip()
    assert len(consegnata) == 1 and bcrypt.checkpw(consegnata[0].encode(), hash_vps)
    assert giro() == [], "al rilancio la password è tenuta: non se ne consegna un'altra"
    assert (remota / "secrets" / "admin_password_bcrypt.txt").read_bytes().strip() == hash_vps


@pytest.mark.parametrize("righe,codice,riquadro,finale", [
    (["RESULT_ADMIN_PWD=Prova1777abc"], 1, "Prova1777abc", ""),                        # si rompe dopo averla scritta
    (["RESULT_ADMIN_PWD=Prova1777abc", "RESULT_URL=https://x"], 0, "", "Prova1777abc"),  # riesce
    (["RESULT_ADMIN_PWD_TENUTA=1", "RESULT_URL=https://x"], 0, "", "non è cambiata"),  # rilancio
    (["qualcosa"], 1, "", ""),                                                          # si rompe prima
])
def test_la_pagina_mostra_la_password_giusta(righe, codice, riquadro, finale) -> None:
    """Il codice vero di ui.html, eseguito da node con una pagina finta: si guarda ciò che compare."""
    node = shutil.which("node")
    if node is None:
        assert not os.environ.get("GITHUB_ACTIONS"), "nella CI node c'è: un salto qui sarebbe un verde finto"
        pytest.skip("manca node")
    html = (Path(__file__).resolve().parents[2] / "installer" / "ui.html").read_text(encoding="utf-8")
    script = re.search(r"<script>(.*)</script>", html, re.S)[1]
    finto = """
const nodi={}, creati=[]; const crea=()=>{ const n=nuovo(); creati.push(n); return n; }; const nuovo=()=>new Proxy({style:{},classList:{add(){},remove(){},toggle(){}},textContent:'',
  appendChild(){},removeChild(){},scrollIntoView(){},addEventListener(){},querySelectorAll:()=>[],childElementCount:0},{});
globalThis.document={getElementById:(i)=>nodi[i]??=nuovo(),createElement:crea,querySelector:nuovo,
  querySelectorAll:()=>[],addEventListener(){},body:nuovo()};
globalThis.window=globalThis; globalThis.location={href:'',host:'',origin:'',search:''}; globalThis.addEventListener=()=>{};
globalThis.scrollTo=()=>{}; globalThis.fetch=()=>new Promise(()=>{});
"""
    coda = (f"\nfor(const r of {json.dumps(['un passo', 'RESULT_SECRET=segreto-degli-indirizzi', *righe, f'__EXIT__{codice}'])}) handleLine(r);"
            "\nconsole.log(JSON.stringify({r:nodi['pwd-int-box']?.style.display==='block'?nodi['r-pwd-int'].textContent:'',"
            "f:nodi['r-pwd']?.textContent||'',"
            "c:creati.map(n=>n.textContent).join('|')+(nodi['cur-detail']?.textContent||'')})); process.exit(0);")
    r = subprocess.run([node, "-e", finto + script + coda], capture_output=True, text=True, timeout=30, check=False)
    assert r.returncode == 0, r.stderr[-600:]
    visto = json.loads(r.stdout.strip().splitlines()[-1])
    assert visto["r"] == riquadro
    # il registro a video si copia in una segnalazione: né la password né il segreto ci passano
    assert "un passo" in visto["c"], "la console non ha ricevuto niente: il controllo sotto sarebbe vuoto"
    assert "Prova1777abc" not in visto["c"] and "segreto-degli-indirizzi" not in visto["c"], visto["c"]
    assert (finale in visto["f"]) if finale else visto["f"] == ""
