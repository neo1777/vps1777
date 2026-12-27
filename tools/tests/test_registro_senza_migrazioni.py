"""Il registro delle migrazioni sta in un volume che scrive il gateway: finché non c'è niente da applicare non si legge.

Letto comunque, un registro rovinato faceva fallire ogni aggiornamento dopo il `down`: servizi fermi, ritorno indietro, e
nessuna cura che potesse più arrivare."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location("vps1777_cli_registro", Path(__file__).resolve().parents[1] / "vps1777.py")
v = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v)


@pytest.fixture
def registro_rovinato(monkeypatch):
    def rovinato():
        raise v.MigrationError("registro corrotto", False)
    monkeypatch.setattr(v, "registry_read", rovinato)


@pytest.mark.parametrize("cosa_c_e", ["niente", "solo il README", "una cartella che non è una migrazione"])
def test_senza_migrazioni_un_registro_rovinato_non_ferma_l_aggiornamento(tmp_path, registro_rovinato, cosa_c_e):
    if cosa_c_e != "niente":
        (tmp_path / "migrations" / "appunti").mkdir(parents=True)
        (tmp_path / "migrations" / "README.md").write_text("x")
    assert v.migrations_pending(tmp_path) == []


def _migrazione(tmp_path: Path, nome: str) -> None:
    d = tmp_path / "migrations" / nome
    d.mkdir(parents=True)
    (d / "migration.json").write_text(json.dumps({"id": nome}))


def test_con_una_migrazione_un_registro_rovinato_ferma_ancora(tmp_path, registro_rovinato):
    """Il verso opposto: non sapere che cosa è già stato fatto non vuol dire «niente»."""
    _migrazione(tmp_path, "0001-prima")
    with pytest.raises(v.MigrationError):
        v.migrations_pending(tmp_path)


def test_si_applicano_solo_quelle_non_ancora_fatte_e_in_ordine(tmp_path, monkeypatch):
    for n in ("0003-c", "0001-a", "0002-b"):
        _migrazione(tmp_path, n)
    monkeypatch.setattr(v, "registry_read", lambda: {"applied": [{"id": "0002-b"}]})
    assert [d.name for d in v.migrations_pending(tmp_path)] == ["0001-a", "0003-c"]
