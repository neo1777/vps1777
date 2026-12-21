"""`tools/base-cadenza.py`: le basi fissate per digest non restano indietro senza che nessuno lo veda.

Dal 27/09 al 21/11/2026 Dependabot non ha mai proposto il digest nuovo di python:3.12-slim. Lo strumento
confronta il digest fissato con quello che il registro dà oggi; qui registro e storia di git sono finti.
"""
from __future__ import annotations

import datetime as dt
import importlib.util
from pathlib import Path

import pytest

_RADICE = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("base_cadenza", _RADICE / "tools" / "base-cadenza.py")
cadenza = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cadenza)

A, B = "sha256:" + "a" * 64, "sha256:" + "b" * 64
OGGI = dt.date(2026, 11, 23)


def _repo(tmp_path, digest=A):
    for s in ("uno", "due"):
        d = tmp_path / "services" / s
        d.mkdir(parents=True)
        (d / "Dockerfile").write_text(f"FROM python:3.12-slim@{digest} AS builder\nRUN true\nFROM python:3.12-slim@{digest}\n")
    return tmp_path


def test_le_basi_vere_del_repo_si_trovano_tutte():
    trovate = cadenza.basi(_RADICE)
    nomi = {n for n, _, _ in trovate}
    assert {"python", "caddy"} <= nomi
    assert all(dove for dove in trovate.values())


def test_in_pari(tmp_path):
    rc, righe = cadenza.verdetto(cadenza.basi(_repo(tmp_path)), lambda n, t: A, lambda d, f: OGGI, oggi=OGGI)
    assert rc == 0 and "in pari (2 Dockerfile)" in righe[0]


def test_diverso_da_poco_non_e_un_allarme(tmp_path):
    rc, righe = cadenza.verdetto(cadenza.basi(_repo(tmp_path)), lambda n, t: B,
                                 lambda d, f: OGGI - dt.timedelta(days=10), oggi=OGGI)
    assert rc == 0 and "sotto la soglia" in righe[0]


def test_diverso_da_due_mesi_e_indietro(tmp_path):
    """Il caso vero: fissata il 27/09, ancora lì il 21/11."""
    rc, righe = cadenza.verdetto(cadenza.basi(_repo(tmp_path)), lambda n, t: B,
                                 lambda d, f: dt.date(2026, 9, 27), oggi=dt.date(2026, 11, 21))
    assert rc == 1 and "INDIETRO" in righe[0] and "55 giorni" in righe[0]


def test_nessuna_base_trovata_non_e_un_verde(tmp_path, capsys):
    assert cadenza.main(["--radice", str(tmp_path)]) == 2
    assert "non misurabile" in capsys.readouterr().out


def test_registro_che_non_risponde_non_e_un_verde(tmp_path, monkeypatch, capsys):
    def giu(nome, tag):
        raise OSError("rete assente")
    monkeypatch.setattr(cadenza, "digest_corrente", giu)
    assert cadenza.main(["--radice", str(_repo(tmp_path))]) == 2
    assert "rete assente" in capsys.readouterr().out


def test_un_altro_registro_non_si_indovina():
    with pytest.raises(ValueError):
        cadenza.digest_corrente("ghcr.io/qualcuno/immagine", "1")


def test_rebuild_mensile_lo_lancia_e_il_non_misurato_e_rosso():
    wf = (_RADICE / ".github" / "workflows" / "rebuild-mensile.yml").read_text(encoding="utf-8")
    assert "python3 tools/base-cadenza.py > basi.txt || RC=$?" in wf
    passo = wf.split("python3 tools/base-cadenza.py > basi.txt")[1].split("- name:")[0]
    assert 'if [ "$RC" = 2 ]' in passo and "exit 1" in passo and "gh issue" in passo


# ─────────────────────── --overlay: le immagini di terzi (21/12/2026)

def test_le_immagini_di_terzi_vere_si_trovano_tutte():
    """Ogni `image:` di terzi scritta negli overlay è vista: una riga che la forma non prende
    resterebbe indietro in silenzio, che è il difetto da cui nasce questo controllo."""
    trovate = {n for n, _, _ in cadenza.basi(_RADICE, overlay=True)}
    assert {"caddy", "cloudflare/cloudflared", "alpine", "portainer/portainer-ce"} <= trovate
    for f in _RADICE.glob("compose.*.yaml"):
        for riga in f.read_text(encoding="utf-8").splitlines():
            if not riga.strip().startswith("image:") or "${" in riga or "vps1777/" in riga:
                continue                              # le nostre: le versiona il rilascio
            assert riga.split()[1].split(":")[0] in trovate, f"{f.name}: non la vedo: {riga.strip()}"


def _overlay(tmp_path, riga):
    (tmp_path / "compose.ingress.prova.yaml").write_text(f"services:\n  x:\n    image: {riga}\n")
    return cadenza.basi(tmp_path, overlay=True)


def test_un_tag_di_versione_piena_si_confronta_con_latest(tmp_path):
    chiesti = []
    rc, righe = cadenza.verdetto(_overlay(tmp_path, f"chi/cosa:2026.9.3@{A}"),
                                 lambda n, t: chiesti.append((n, t)) or B,
                                 lambda d, f: OGGI - dt.timedelta(days=31), oggi=OGGI,
                                 soglia=cadenza.SOGLIA_OVERLAY, cosa="overlay")
    assert chiesti == [("chi/cosa", "latest")] and rc == 1 and "(tag latest)" in righe[0]


def test_un_tag_di_ramo_si_confronta_con_se_stesso(tmp_path):
    chiesti = []
    rc, _ = cadenza.verdetto(_overlay(tmp_path, f"caddy:2.11-alpine@{A}"), lambda n, t: chiesti.append(t) or B,
                             lambda d, f: OGGI - dt.timedelta(days=30), oggi=OGGI,
                             soglia=cadenza.SOGLIA_OVERLAY, cosa="overlay")
    assert chiesti == ["2.11-alpine"] and rc == 0, "al trentesimo giorno la soglia non è ancora passata"


def test_il_giro_settimanale_lo_lancia_e_il_non_misurato_e_rosso():
    wf = (_RADICE / ".github" / "workflows" / "immagini-di-terzi.yml").read_text(encoding="utf-8")
    assert "python3 tools/base-cadenza.py --overlay > terzi.txt || RC=$?" in wf
    assert 'if [ "$RC" = 2 ]' in wf and "exit 1" in wf and "gh issue create" in wf
    assert "fetch-depth: 0" in wf, "l'età si legge dalla storia: con un clone corto non si misura"
    assert '* * 1"' in wf, "ogni settimana, di lunedì"


def test_un_ramo_fuori_supporto_non_e_in_pari(tmp_path):
    """alpine:3.20 il 21/12/2026: il digest è quello del registro, perché nessuno lo sposta più."""
    trovate = _overlay(tmp_path, f"alpine:3.20@{A}")
    comune = {"oggi": dt.date(2026, 12, 21), "cosa": "overlay"}
    rc, righe = cadenza.verdetto(trovate, lambda n, t: A, lambda d, f: OGGI, scade=lambda n, t: dt.date(2026, 4, 1), **comune)
    assert rc == 1 and "FUORI SUPPORTO dal 2026-04-01" in righe[0]
    rc, righe = cadenza.verdetto(trovate, lambda n, t: A, lambda d, f: OGGI, scade=lambda n, t: dt.date(2028, 11, 1), **comune)
    assert rc == 0 and "in pari" in righe[0]


def test_un_ramo_di_alpine_sconosciuto_non_e_un_verde(monkeypatch):
    import io
    monkeypatch.setattr(cadenza.urllib.request, "urlopen",
                        lambda *a, **k: io.BytesIO(b'{"release_branches": [{"rel_branch": "v3.25", "eol_date": "2028-11-01"}]}'))
    assert cadenza.fine_supporto("alpine", "3.25.1") == dt.date(2028, 11, 1)
    assert cadenza.fine_supporto("caddy", "2.11-alpine") is None
    with pytest.raises(ValueError):
        cadenza.fine_supporto("alpine", "3.99")
