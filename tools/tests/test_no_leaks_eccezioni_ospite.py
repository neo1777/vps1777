"""Il gate anti-leak su un repo che non è vps1777: le eccezioni dichiarate dal repo ospite.

Il gate gira anche altrove (`.github/actions/anti-leak`). Un altro repo dichiara i suoi falsi
allarmi in `.anti-leak.json`, uno per uno e col perché. È il file con cui il gate si può
rendere cieco: su una pull request si legge dalla BASE, non dalla pull request.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

GATE = Path(__file__).resolve().parents[2] / "security" / "check_no_leaks.py"
IP = ".".join(["93", "184", "216", "34"])          # un indirizzo pubblico, composto qui
RETE = "rete-di-prova"
NOME = "corso" + "2024"


def _git(repo: Path, *a: str) -> str:
    return subprocess.run(["git", "-c", "user.name=prova", "-c", "user.email=prova@example.invalid",
                           "-c", "commit.gpgsign=false", *a], cwd=repo, check=True,
                          capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "ospite"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main")
    (r / "LEGGIMI.md").write_text("un repo qualunque\n", encoding="utf-8")
    _git(r, "add", "-A")
    _git(r, "commit", "-q", "-m", "inizio")
    return r


def _gate(repo: Path, da: str | None = None) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k != "ANTI_LEAK_ECCEZIONI_DA"}
    if da is not None:
        env["ANTI_LEAK_ECCEZIONI_DA"] = da
    return subprocess.run([sys.executable, str(GATE)], cwd=repo, env=env, capture_output=True,
                          text=True, timeout=120)


def _eccezioni(repo: Path, **chiavi) -> None:
    (repo / ".anti-leak.json").write_text(json.dumps(chiavi, ensure_ascii=False), encoding="utf-8")


def test_il_gate_gira_su_un_repo_che_non_e_vps1777(repo):
    r = _gate(repo)
    assert r.returncode == 0 and "nessun materiale credenziale" in r.stdout, r.stdout


def test_un_indirizzo_pubblico_e_fermato_anche_li(repo):
    (repo / "note.md").write_text(f"il server sta a {IP}\n", encoding="utf-8")
    r = _gate(repo)
    assert r.returncode == 1 and "[R3] note.md:1" in r.stdout
    assert IP not in r.stdout                              # dice dove, mai che cosa


def test_un_eccezione_dichiarata_col_suo_perche_lo_ammette(repo):
    (repo / "note.md").write_text(f"esempio: {IP}\n", encoding="utf-8")
    _eccezioni(repo, ip_ammessi={IP: "l'indirizzo d'esempio del capitolo sulle reti"})
    r = _gate(repo)
    assert r.returncode == 0, r.stdout
    assert "eccezioni di questo repo, lette dal disco" in r.stdout          # e lo dice
    assert "l'indirizzo d'esempio del capitolo sulle reti" in r.stdout


def test_tailnet_e_nomi_ammessi(repo):
    (repo / "note.md").write_text(f"apri https://nodo.{RETE}.ts.net/x\n", encoding="utf-8")
    assert _gate(repo).returncode == 1
    _eccezioni(repo, tailnet_ammessi={RETE: "segnaposto usato nel README"},
               nomi_ammessi={NOME: "il nome della cartella del corso"})
    r = _gate(repo)
    assert r.returncode == 0 and "tailnet_ammessi" in r.stdout and "nomi_ammessi" in r.stdout


def test_una_cartella_dal_nome_comune_si_puo_dichiarare_e_il_contenuto_resta_guardato(repo):
    """`onboarding/` in vps1777 è la cartella dei segreti del primo avvio; in un altro repo è una
    guida. Senza dichiararla R1 la boccia per nome; dichiarata, i suoi file si LEGGONO come gli altri."""
    (repo / "onboarding").mkdir()
    (repo / "onboarding" / "benvenuto.md").write_text("ciao\n", encoding="utf-8")
    r = _gate(repo)
    assert r.returncode == 1 and "[R1] onboarding/benvenuto.md" in r.stdout
    assert "cartelle_ammesse" in r.stdout                                    # e dice come uscirne
    _eccezioni(repo, cartelle_ammesse={"onboarding/": "la guida per chi arriva, non i segreti"})
    r = _gate(repo)
    assert r.returncode == 0, r.stdout
    assert "cartelle_ammesse: onboarding/" in r.stdout
    (repo / "onboarding" / "rete.md").write_text(f"il server sta a {IP}\n", encoding="utf-8")
    r = _gate(repo)
    assert r.returncode == 1 and "[R3] onboarding/rete.md:1" in r.stdout


@pytest.mark.parametrize("cartella", ["secrets/", ".env", "onboarding", "docs/", "backups/", "var/",
                                      "tools/age-recipients.txt"])
def test_le_cartelle_dei_segreti_veri_non_si_possono_dichiarare(repo, cartella):
    _eccezioni(repo, cartelle_ammesse={cartella: "una ragione lunga quanto basta"})
    r = _gate(repo)
    assert r.returncode == 2 and "cartelle_ammesse" in r.stdout + r.stderr, r.stdout + r.stderr


def test_la_cartella_dichiarata_nella_pull_request_non_vale_ancora(repo):
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "releases").mkdir()
    (repo / "releases" / "note.md").write_text("v1\n", encoding="utf-8")
    _eccezioni(repo, cartelle_ammesse={"releases/": "le note di rilascio del progetto"})
    r = _gate(repo, da=base)
    assert r.returncode == 1 and "[R1] releases/note.md" in r.stdout


def test_su_una_pull_request_le_eccezioni_vengono_dalla_base_non_dalla_pull_request(repo):
    """Chi contribuisce aggiunge nella sua pull request l'indirizzo E l'eccezione che lo copre:
    letta dalla base, l'eccezione non c'è, e il gate resta rosso."""
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "note.md").write_text(f"il server sta a {IP}\n", encoding="utf-8")
    _eccezioni(repo, ip_ammessi={IP: "me la aggiungo da solo, per far passare"})
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "contributo")
    assert _gate(repo).returncode == 0                      # dal disco passerebbe
    r = _gate(repo, da=base)
    assert r.returncode == 1 and "[R3] note.md:1" in r.stdout, r.stdout


def test_un_eccezione_gia_unita_vale_nella_pull_request_dopo(repo):
    _eccezioni(repo, ip_ammessi={IP: "l'indirizzo d'esempio del capitolo sulle reti"})
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "eccezione unita da chi cura il repo")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "note.md").write_text(f"esempio: {IP}\n", encoding="utf-8")
    r = _gate(repo, da=base)
    assert r.returncode == 0 and f"lette dal commit {base[:12]}" in r.stdout, r.stdout


def test_un_commit_che_qui_non_c_e_non_e_un_verde(repo):
    r = _gate(repo, da="0" * 40)
    assert r.returncode == 2 and "NON MISURATO" in r.stdout and "quel commit non c'è" in r.stdout


@pytest.mark.parametrize("contenuto, dice", [
    ("{non json", "non è JSON valido"),
    ("[1, 2]", "deve essere un oggetto"),
    (json.dumps({"file_esenti": {"x": "una ragione lunga abbastanza"}}), "chiavi che non conosco: file_esenti"),
    (json.dumps({"ip_ammessi": [IP]}), "deve essere una mappa"),
    (json.dumps({"ip_ammessi": {IP: ""}}), "non dice perché"),
    (json.dumps({"ip_ammessi": {IP: "boh"}}), "non dice perché"),
    (json.dumps({"nomi_ammessi": {NOME: None}}), "non dice perché"),
])
def test_un_file_di_eccezioni_fatto_male_ferma_il_gate_senza_dire_verde(repo, contenuto, dice):
    (repo / ".anti-leak.json").write_text(contenuto, encoding="utf-8")
    r = _gate(repo)
    assert r.returncode == 2 and "NON MISURATO" in r.stdout and dice in r.stdout, r.stdout


def test_senza_il_file_niente_cambia(repo):
    r = _gate(repo)
    assert r.returncode == 0 and "eccezioni di questo repo" not in r.stdout


def test_l_action_passa_la_base_della_pull_request_e_trova_lo_script_dentro_di_se():
    """Il cablaggio dell'action: la base della pull request arriva dall'ambiente (mai interpolata
    nello script), e lo script è quello della versione con cui l'action è richiamata."""
    testo = (GATE.parents[1] / ".github" / "actions" / "anti-leak" / "action.yml").read_text(encoding="utf-8")
    assert "ANTI_LEAK_BASE_PR: ${{ github.event.pull_request.base.sha }}" in testo
    assert 'python3 "$GITHUB_ACTION_PATH/../../../security/check_no_leaks.py"' in testo
    corpo = testo.split("run: |", 1)[1]
    assert "${{" not in corpo, "un'espressione dentro lo script: un valore di chi apre la PR finirebbe nella shell"
    assert (GATE.parents[1] / ".github" / "actions" / "anti-leak" / ".." / ".." / ".." / "security"
            / "check_no_leaks.py").resolve() == GATE


def _script_dell_action() -> str:
    testo = (GATE.parents[1] / ".github" / "actions" / "anti-leak" / "action.yml").read_text(encoding="utf-8")
    righe = testo.split("run: |\n", 1)[1].splitlines()
    return "\n".join(r[8:] if r.startswith(" " * 8) else r.strip() for r in righe) + "\n"


def test_lo_script_dell_action_va_a_prendere_la_base_che_nel_clone_corto_non_c_e(repo, tmp_path):
    """Com'è in CI: un clone corto della pull request, con la base che lì non c'è ancora. Lo
    script la va a prendere dall'origine, poi il gate legge le eccezioni da lì."""
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "note.md").write_text(f"il server sta a {IP}\n", encoding="utf-8")
    _eccezioni(repo, ip_ammessi={IP: "me la aggiungo da solo, per far passare"})
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "contributo")
    _git(repo, "config", "uploadpack.allowAnySHA1InWant", "true")
    corto = tmp_path / "corto"
    subprocess.run(["git", "clone", "-q", "--depth=1", f"file://{repo}", str(corto)], check=True,
                   capture_output=True)
    assert subprocess.run(["git", "cat-file", "-e", f"{base}^{{commit}}"], cwd=corto,
                          capture_output=True).returncode != 0          # la base lì non c'è
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANTI_LEAK")}
    env.update(ANTI_LEAK_BASE_PR=base, ANTI_LEAK_CHIESTO="",
               GITHUB_ACTION_PATH=str(GATE.parents[1] / ".github" / "actions" / "anti-leak"))
    r = subprocess.run(["bash", "-c", _script_dell_action()], cwd=corto, env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 1 and "[R3] note.md:1" in r.stdout, r.stdout + r.stderr


def test_lo_script_dell_action_senza_una_pull_request_legge_dal_disco(repo):
    (repo / "note.md").write_text(f"esempio: {IP}\n", encoding="utf-8")
    _eccezioni(repo, ip_ammessi={IP: "l'indirizzo d'esempio del capitolo sulle reti"})
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANTI_LEAK")}
    env.update(ANTI_LEAK_BASE_PR="", ANTI_LEAK_CHIESTO="",
               GITHUB_ACTION_PATH=str(GATE.parents[1] / ".github" / "actions" / "anti-leak"))
    r = subprocess.run(["bash", "-c", _script_dell_action()], cwd=repo, env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and "lette dal disco" in r.stdout, r.stdout + r.stderr
