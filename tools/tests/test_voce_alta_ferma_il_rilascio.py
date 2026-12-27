"""Una voce di sicurezza aperta, alta o critica, ferma il rilascio (`check_findings.py --rilascio`).

La scelta è del maintainer (07/12/2026) ed è rimasta quindici giorni senza un meccanismo: il
controllo del registro era verde con una voce aperta di qualunque gravità, e nessuno l'avrebbe
visto il giorno del rilascio. Qui si provano la regola, il riconoscimento della PR di rilascio
(quella che cambia VERSION) e i due agganci: ci.yml, prima che il tag esista, e release.yml.

In CI PyYAML c'è; chi lancia `uvx pytest` su questo file può non averlo, e un test che si salta non
presidia niente: allora al suo posto sta un lettore di JSON, che è un sottoinsieme di YAML. Il giro col registro vero e col
PyYAML vero sta in `test_i_guardiani_mordono.py`.
"""
from __future__ import annotations

import datetime
import importlib.util
import json
import re
import subprocess
import sys
import types
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
OGGI = datetime.date(2030, 6, 15)


@pytest.fixture
def cf(monkeypatch: pytest.MonkeyPatch):
    try:
        import yaml  # noqa: F401
    except ImportError:
        finto = types.ModuleType("yaml")
        finto.safe_load = json.loads
        monkeypatch.setitem(sys.modules, "yaml", finto)
    spec = importlib.util.spec_from_file_location("cf_rilascio", _ROOT / "security" / "check_findings.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m, "_oggi", lambda: OGGI)
    return m


FIRMA = {"accettata_da": "chi cura il repo", "accettata_dove": "PR #1"}


def _voce(**campi) -> dict:
    return {"id": "H900", "title": "una prova", "severity": "high", "status": "open", **campi}


# ── la regola ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("gravita", ["critical", "high"])
def test_una_voce_aperta_alta_o_critica_ferma_e_si_fa_nominare(cf, gravita):
    fermi = cf.fermano_il_rilascio([_voce(severity=gravita)], OGGI)
    assert len(fermi) == 1 and fermi[0].startswith(f"H900 ({gravita}, open)")


@pytest.mark.parametrize("voce", [
    _voce(severity="medium"), _voce(severity="low"),
    _voce(status="closed"), _voce(status="partial"), _voce(severity="critical", status="partial"),
    _voce(status="accepted", rivedere_entro="2030-06-15", **FIRMA),
    _voce(status="accepted", rivedere_entro=datetime.date(2030, 6, 16), **FIRMA),
    _voce(severity="medium", status="accepted"),
], ids=lambda v: f"{v['severity']}-{v['status']}-{v.get('rivedere_entro', 'senza data')}")
def test_cio_che_lascia_uscire(cf, voce):
    assert cf.fermano_il_rilascio([voce], OGGI) == []


@pytest.mark.parametrize(("campi", "dice"), [
    ({}, "senza una data"),
    ({"rivedere_entro": "presto"}, "senza una data"),
    ({"rivedere_entro": "2030-06-14"}, "andava rivista entro il 2030-06-14"),
    ({"rivedere_entro": datetime.date(2030, 6, 14)}, "andava rivista entro il 2030-06-14"),
])
def test_una_voce_alta_accettata_vuole_una_data_non_passata(cf, campi, dice):
    fermi = cf.fermano_il_rilascio([_voce(status="accepted", **FIRMA, **campi)], OGGI)
    assert len(fermi) == 1 and dice in fermi[0]


@pytest.mark.parametrize("gravita", ["medium", "low"])
def test_una_data_passata_ferma_anche_una_voce_media_o_bassa(cf, gravita):
    """Chi accetta «fino a» un giorno vuole che quel giorno qualcuno se ne ricordi."""
    def fermi(entro):
        return cf.fermano_il_rilascio([_voce(severity=gravita, status="accepted", rivedere_entro=entro)], OGGI)
    assert len(fermi("2030-06-14")) == 1 and "andava rivista entro il 2030-06-14" in fermi("2030-06-14")[0]
    assert fermi("2030-06-15") == []
    for scritta_male in ("31/01/2027", "2027-02-30", "2027-1-31", "", 0, None):      # None: il campo lasciato vuoto in YAML
        assert len(fermi(scritta_male)) == 1 and "non è una data" in fermi(scritta_male)[0], scritta_male


@pytest.mark.parametrize("manca", ["accettata_da", "accettata_dove"])
@pytest.mark.parametrize("valore", [None, "  "])
def test_una_voce_alta_accettata_senza_firma_resta_ferma(cf, manca, valore):
    """Due righe scritte da chiunque, con una data lontana, non devono aprire il cancello."""
    voce = _voce(status="accepted", rivedere_entro="2099-01-01", **{**FIRMA, manca: valore})
    fermi = cf.fermano_il_rilascio([voce], OGGI)
    assert len(fermi) == 1 and f"`{manca}`" in fermi[0]


@pytest.mark.parametrize("campi", [{"severity": "hihg"}, {"severity": None}, {"status": "opne"}])
def test_una_gravita_o_uno_stato_scritti_male_fermano(cf, campi):
    assert len(cf.fermano_il_rilascio([_voce(**campi)], OGGI)) == 1


# ── il comando ────────────────────────────────────────────────────────────────

def _registro(cf, monkeypatch, tmp_path: Path, voci: list[dict]) -> Path:
    f = tmp_path / "findings.yml"
    f.write_text(json.dumps({"findings": voci}), encoding="utf-8")
    monkeypatch.setattr(cf, "REGISTRY", f)
    return f


def _lancia(cf, monkeypatch, *args: str) -> int:
    monkeypatch.setattr(sys, "argv", ["check_findings.py", *args])
    return cf.main()


def test_il_comando_esce_1_nomina_la_voce_e_dice_la_cura(cf, monkeypatch, tmp_path, capsys):
    _registro(cf, monkeypatch, tmp_path, [_voce(), _voce(id="H901", severity="medium")])
    assert _lancia(cf, monkeypatch, "--rilascio") == 1
    uscita = capsys.readouterr().out
    assert "H900" in uscita and "H901" not in uscita
    assert re.search(r"^\s*cura:", uscita, re.M)


def test_il_comando_esce_0_e_nomina_le_alte_che_escono_non_chiuse(cf, monkeypatch, tmp_path, capsys):
    _registro(cf, monkeypatch, tmp_path, [
        _voce(severity="medium"), _voce(id="H901", status="closed"), _voce(id="H902", status="partial"),
        _voce(id="H903", status="accepted", rivedere_entro="2030-07-01", **FIRMA)])
    assert _lancia(cf, monkeypatch, "--rilascio") == 0
    uscita = capsys.readouterr().out
    assert "H902 (high, partial)" in uscita and "H903 (high, accepted)" in uscita
    assert "H900" not in uscita and "H901" not in uscita


@pytest.mark.parametrize("com_e", ["assente", "senza voci"])
def test_un_registro_assente_o_vuoto_non_e_un_via_libera(cf, monkeypatch, tmp_path, com_e):
    f = _registro(cf, monkeypatch, tmp_path, [])
    if com_e == "assente":
        f.unlink()
    assert _lancia(cf, monkeypatch, "--rilascio") == 1


# ── la PR di rilascio è quella che cambia VERSION ─────────────────────────────

def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=prova", "-c", "user.email=p@example.invalid",
                    "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
                   check=True, capture_output=True)


@pytest.fixture
def ramo(cf, monkeypatch, tmp_path: Path) -> Path:
    """Un repo con `main` alla 1.0.0 e un ramo `lavoro` staccato da lì, col registro che ferma."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "VERSION").write_text("1.0.0\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "uno")
    _git(repo, "switch", "-q", "-c", "lavoro")
    monkeypatch.setattr(cf, "ROOT", repo)
    _registro(cf, monkeypatch, tmp_path, [_voce()])
    return repo


def test_una_pr_qualunque_passa_anche_con_la_voce_aperta(cf, monkeypatch, ramo):
    """Il registro deve poter dichiarare una voce alta: se fermasse ogni PR, non la scriverebbe nessuno."""
    assert _lancia(cf, monkeypatch, "--se-rilascio", "main") == 0


def test_la_pr_che_cambia_version_si_ferma(cf, monkeypatch, ramo, capsys):
    (ramo / "VERSION").write_text("1.0.1\n", encoding="utf-8")
    assert _lancia(cf, monkeypatch, "--se-rilascio", "main") == 1
    assert "H900" in capsys.readouterr().out


def test_un_ramo_rimasto_indietro_di_una_versione_non_e_un_rilascio(cf, monkeypatch, ramo):
    _git(ramo, "switch", "-q", "main")
    (ramo / "VERSION").write_text("1.0.1\n", encoding="utf-8")
    _git(ramo, "commit", "-q", "-am", "rilascio")
    _git(ramo, "switch", "-q", "lavoro")
    assert _lancia(cf, monkeypatch, "--se-rilascio", "main") == 0


def test_se_git_non_sa_rispondere_non_e_un_verde(cf, monkeypatch, ramo, capsys):
    assert _lancia(cf, monkeypatch, "--se-rilascio", "origin/non-esiste") == 1
    assert re.search(r"^\s*cura:", capsys.readouterr().out, re.M)
    assert _lancia(cf, monkeypatch, "--se-rilascio") == 2


# ── gli agganci ───────────────────────────────────────────────────────────────

def _job(workflow: str, nome: str) -> str:
    """Le righe di codice di un job, senza i commenti."""
    testo = (_ROOT / ".github" / "workflows" / workflow).read_text(encoding="utf-8")
    m = re.search(rf"^  {nome}:\n(.*?)(?=^  [\w-]+:\n|\Z)", testo, re.S | re.M)
    assert m, f"{workflow}: il job «{nome}» non c'è più"
    return "\n".join(r for r in m.group(1).splitlines() if not r.strip().startswith("#"))


def test_il_tag_passa_dal_cancello_prima_di_costruire():
    guard = _job("release.yml", "guard")
    assert "security/check_findings.py --rilascio" in guard
    assert "continue-on-error" not in guard
    assert re.search(r"^    needs: guard$", _job("release.yml", "release"), re.M)


def test_la_pr_di_rilascio_passa_dal_cancello_con_la_storia():
    contract = _job("ci.yml", "contract")
    assert "security/check_findings.py --se-rilascio origin/main" in contract
    assert re.search(r"^\s*fetch-depth: 0$", contract, re.M)


def test_check_sh_fa_la_stessa_domanda():
    codice = [r for r in (_ROOT / "tools" / "check.sh").read_text(encoding="utf-8").splitlines()
              if not r.strip().startswith("#")]
    assert any("security/check_findings.py --se-rilascio" in r for r in codice)
