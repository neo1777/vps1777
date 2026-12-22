"""Un'immagine privata su GHCR ferma il rilascio prima che qualcuno lo veda (22/12/2026).

Un pacchetto può essere privato, e chi installa non ha credenziali: ogni update si fermerebbe al
pull. La documentazione di GitHub dice che un pacchetto nuovo ci nasce; quello dei backup no. `release.yml` lancia
`tools/immagini-pubbliche.py` sul lock prima di pubblicare la Release. Qui il registro è finto.
"""
from __future__ import annotations

import importlib.util
import json
import re
import urllib.error
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("immagini_pubbliche", _ROOT / "tools" / "immagini-pubbliche.py")
ip = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(ip)
D = "sha256:" + "a" * 64


def _registro(private: dict[str, int], chieste: list | None = None):
    def apri(richiesta):
        if isinstance(richiesta, str):
            return b'{"token": "anonimo"}'
        if chieste is not None:
            chieste.append(richiesta)
        for nome, codice in private.items():
            if nome in richiesta.full_url:
                raise urllib.error.HTTPError(richiesta.full_url, codice, "no", {}, None)
        return b"{}"
    return apri


def _lock(tmp_path: Path, *nomi: str) -> list[str]:
    f = tmp_path / "images.lock"
    f.write_text(json.dumps({n: f"ghcr.io/chi/vps1777-{n}@{D}" for n in nomi}), encoding="utf-8")
    return [str(f)]


def test_tutte_pubbliche_passa_e_chiede_per_digest_col_gettone_anonimo(tmp_path):
    chieste: list = []
    assert ip.main(_lock(tmp_path, "gateway", "backup"), _registro({}, chieste)) == 0
    assert sorted(r.full_url for r in chieste) == [
        f"https://ghcr.io/v2/chi/vps1777-{n}/manifests/{D}" for n in ("backup", "gateway")]
    assert all(r.headers["Authorization"] == "Bearer anonimo" for r in chieste)


@pytest.mark.parametrize("codice", [401, 403, 404, 500])
def test_una_che_non_si_legge_ferma_si_fa_nominare_e_dice_la_cura(tmp_path, capsys, codice):
    assert ip.main(_lock(tmp_path, "gateway", "backup"), _registro({"backup": codice})) == 1
    uscita = capsys.readouterr().out
    assert "✓ gateway" in uscita and "✗ backup" in uscita
    assert re.search(r"^\s*cura:", uscita, re.M)


def test_un_registro_che_non_risponde_non_e_un_via_libera(tmp_path):
    def giu(_):
        raise OSError("rete giù")
    assert ip.main(_lock(tmp_path, "gateway"), giu) == 1
    assert ip.main(_lock(tmp_path, "gateway"), lambda r: b"{}") == 1, "senza gettone non si è guardato"


def test_un_lock_vuoto_assente_o_storto_non_e_un_via_libera(tmp_path):
    assert ip.main(_lock(tmp_path), _registro({})) == 2
    assert ip.main([str(tmp_path / "manca")], _registro({})) == 2
    assert ip.main([], _registro({})) == 2
    f = tmp_path / "storto"
    f.write_text('{"gateway": "ghcr.io/chi/vps1777-gateway:latest"}', encoding="utf-8")
    assert ip.main([str(f)], _registro({})) == 1


def test_release_lo_chiede_prima_di_pubblicare():
    testo = (_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    codice = "\n".join(r for r in testo.splitlines() if not r.strip().startswith("#"))
    guardia = codice.index("python3 tools/immagini-pubbliche.py images.lock")
    assert codice.index("> images.lock") < guardia < codice.index("--draft=false")
