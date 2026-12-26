"""Gli snapshot stanno dove il contenitore dei backup non può scrivere (26/12/2026).

Quel contenitore vede i volumi e il repo in sola lettura e può scrivere solo in `backups/`. Gli snapshot
prima di un update stavano lì: chi l'avesse preso poteva cambiare un tar, e un rollback coi dati l'avrebbe
rimesso nel volume vivo. Ora stanno in `var/`, e quelli rimasti nel posto di prima si usano solo se lo dice
una persona. In più, un tar rovinato si riconosce prima di toccare lo stack."""
from __future__ import annotations

import importlib.util
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

yaml = pytest.importorskip("yaml")
RADICE = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("vps1777_snapshot", RADICE / "tools" / "vps1777.py")
v = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v)


def _scatta(repo: Path, dove: Path, da: str, a: str, eta: int = 0, impronte: bool = True) -> Path:
    d = repo / dove / f"{a}-{eta:06d}"
    d.mkdir(parents=True)
    for vol in v.SNAPSHOT_VOLUMES:
        (d / f"{vol}.tar").write_bytes(vol.encode() * 100)
    meta = {"from_version": da, "to_version": a, "created_at": "2026-01-01T00:00:00Z"}
    if impronte:
        meta["sha256"] = {vol: v._impronta_file(d / f"{vol}.tar") for vol in v.SNAPSHOT_VOLUMES}
    (d / "meta.json").write_text(json.dumps(meta))
    os.utime(d, (time.time() - eta,) * 2)
    return d


def _montaggi_in_scrittura():
    """(file, servizio, sorgente) di ogni cartella del progetto che un contenitore può scrivere."""
    for f in sorted(RADICE.glob("compose*.yaml")):
        for nome, s in ((yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("services") or {}).items():
            for m in (s or {}).get("volumes") or []:
                sorgente, _, resto = m.partition(":") if isinstance(m, str) else (m.get("source", ""), "", "")
                scrive = not (resto.split(":")[-1] == "ro" if isinstance(m, str) else m.get("read_only"))
                if sorgente.startswith(".") and scrive:
                    yield f.name, nome, Path(os.path.normpath(sorgente))


def test_nessun_contenitore_puo_scrivere_dove_stanno_gli_snapshot():
    montaggi = list(_montaggi_in_scrittura())
    assert ("compose.ops.backup.yaml", "backup", Path("backups")) in montaggi, "la prova non vede più i montaggi"
    colpevoli = [m for m in montaggi if m[2] == v.SNAPSHOT_DIR or m[2] in v.SNAPSHOT_DIR.parents
                 or v.SNAPSHOT_DIR in m[2].parents]
    assert not colpevoli, f"questi contenitori possono cambiare uno snapshot: {colpevoli}"


def test_nel_posto_di_prima_niente_si_ripristina_da_solo(tmp_path):
    _scatta(tmp_path, v.SNAPSHOT_DIR_DI_PRIMA, "1.0.0", "1.1.0")
    assert v.snapshot_latest(tmp_path) is None and v.snapshot_verso(tmp_path, "1.1.0", da="1.0.0") is None
    assert "nel posto di prima" in v.snapshot_elenco(tmp_path)[0]


@pytest.mark.parametrize("yes, risposta, esce", [(True, True, True), (False, False, True), (False, True, False)])
def test_quello_di_prima_si_usa_solo_se_lo_dice_una_persona(tmp_path, monkeypatch, yes, risposta, esce):
    snap = _scatta(tmp_path, v.SNAPSHOT_DIR_DI_PRIMA, "1.0.0", "1.1.0")
    monkeypatch.setattr(v, "_conferma", lambda _d: risposta)
    args = SimpleNamespace(yes=yes)
    if esce:
        with pytest.raises(SystemExit):
            v._rollback_snapshot_dei_dati(tmp_path, args, "1.1.0", "1.0.0")
    else:
        assert v._rollback_snapshot_dei_dati(tmp_path, args, "1.1.0", "1.0.0") == snap


def test_fra_i_due_posti_vince_quello_di_oggi_e_non_si_chiede_niente(tmp_path, monkeypatch):
    _scatta(tmp_path, v.SNAPSHOT_DIR_DI_PRIMA, "1.0.0", "1.1.0")
    snap = _scatta(tmp_path, v.SNAPSHOT_DIR, "1.0.0", "1.1.0", eta=900)
    monkeypatch.setattr(v, "_conferma", lambda _d: pytest.fail("non doveva chiedere"))
    assert v._rollback_snapshot_dei_dati(tmp_path, SimpleNamespace(yes=True), "1.1.0", "1.0.0") == snap


def test_la_potatura_conta_insieme_i_due_posti(tmp_path):
    for a, eta in (("1.1.0", 400), ("1.2.0", 300)):
        _scatta(tmp_path, v.SNAPSHOT_DIR_DI_PRIMA, "x", a, eta)
    _scatta(tmp_path, v.SNAPSHOT_DIR, "1.2.0", "1.3.0", 100)
    v.snapshot_prune(tmp_path, keep=None)
    assert [d.name.split("-")[0] for d in v._snapshot_su_disco(tmp_path)] == ["1.3.0", "1.2.0"]


def test_un_tar_rovinato_ferma_il_ripristino_prima_dello_stack(tmp_path, monkeypatch):
    snap = _scatta(tmp_path, v.SNAPSHOT_DIR, "1.0.0", "1.1.0")
    monkeypatch.setattr(v, "run", lambda *a, **k: pytest.fail(f"ha lanciato {a}"))
    assert v.snapshot_rovinato(snap) == ""
    primo = snap / f"{v.SNAPSHOT_VOLUMES[0]}.tar"
    primo.write_bytes(primo.read_bytes()[:-1] + b"!")
    with pytest.raises(RuntimeError, match="rovinato"):
        v.snapshot_restore(tmp_path, snap)
    with pytest.raises(SystemExit):
        v._rollback_snapshot_dei_dati(tmp_path, SimpleNamespace(yes=True), "1.1.0", "1.0.0")
    primo.unlink()
    assert "non si legge" in v.snapshot_rovinato(snap)


def test_se_l_impronta_non_si_calcola_lo_snapshot_non_resta(tmp_path, monkeypatch):
    monkeypatch.setattr(v, "run", lambda *a, **k: None)         # il tar non nasce: la lettura fallisce
    (tmp_path / "var").mkdir()
    with pytest.raises(OSError):
        v.snapshot_create(tmp_path, "1.0.0", "1.1.0")
    assert v._snapshot_su_disco(tmp_path) == []


def test_appena_controllato_non_si_rilegge_a_stack_fermo(tmp_path, monkeypatch):
    snap = _scatta(tmp_path, v.SNAPSHOT_DIR, "1.0.0", "1.1.0")
    monkeypatch.setattr(v, "run", lambda *a, **k: None)
    monkeypatch.setattr(v, "snapshot_rovinato", lambda _s: pytest.fail("riletto"))
    v.snapshot_restore(tmp_path, snap, gia_controllato=True)


def test_uno_snapshot_senza_impronte_vale_come_prima(tmp_path):
    assert v.snapshot_rovinato(_scatta(tmp_path, v.SNAPSHOT_DIR, "1.0.0", "1.1.0", impronte=False)) == ""


def test_lo_snapshot_nasce_chiuso_e_con_le_impronte(tmp_path, monkeypatch):
    def docker(cmd, **_k):
        dst = next(x.split(":")[0] for x in cmd if x.endswith(":/dst"))
        nome = cmd[-1].split("/dst/")[1].split(".tar")[0]
        Path(dst, f"{nome}.tar").write_bytes(nome.encode())
    monkeypatch.setattr(v, "run", docker)
    (tmp_path / "var").mkdir()
    snap = v.snapshot_create(tmp_path, "1.0.0", "1.1.0")
    assert snap.parent == tmp_path / v.SNAPSHOT_DIR
    assert [d.stat().st_mode & 0o777 for d in (snap, snap.parent, snap.parent.parent)] == [0o700] * 3
    assert set(v.snapshot_meta(snap)["sha256"]) == set(v.SNAPSHOT_VOLUMES) and v.snapshot_rovinato(snap) == ""
