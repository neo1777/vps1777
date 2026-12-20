"""Il rilascio crea la release in BOZZA, ci carica i quattro allegati, li rilegge, e solo dopo la pubblica.

Perché: il repo ha le release immutabili, e GitHub accetta allegati solo prima che una release sia pubblicata.
Con softprops/action-gh-release 3.0.5 una PRERELEASE nasce già pubblicata: il 20/12/2026 la
v0.98.54-rc.2 è uscita senza nessun allegato («Cannot upload asset SHA256SUMS to an immutable release»),
e `vps1777 update --version` non può installarla (vuole il pacchetto e SHA256SUMS). Le stable passavano
solo perché l'azione, per loro, crea una bozza da sé: una differenza che nessuna riga del workflow diceva.

Le prove leggono il workflow come dati (l'ordine dei passi del job `bundle`), non come testo.
"""
from __future__ import annotations

from pathlib import Path

import yaml

RADICE = Path(__file__).resolve().parents[2]
WF = RADICE / ".github" / "workflows" / "release.yml"


def _passi() -> list[dict]:
    return yaml.safe_load(WF.read_text(encoding="utf-8"))["jobs"]["bundle"]["steps"]


def _indice(passi: list[dict], cosa) -> int:
    trovati = [i for i, p in enumerate(passi) if cosa(p)]
    assert len(trovati) == 1, f"attesi un passo solo, trovati {len(trovati)}"
    return trovati[0]


def _crea(p: dict) -> bool:
    return "softprops/action-gh-release" in str(p.get("uses", ""))


def _rilegge_allegati(p: dict) -> bool:
    return "SHA256SUMS.pem" in str(p.get("run", "")) and "gh release view" in str(p.get("run", ""))


def _pubblica(p: dict) -> bool:
    return "--draft=false" in str(p.get("run", ""))


def test_la_release_nasce_in_bozza_anche_quando_e_una_prerelease():
    passo = _passi()[_indice(_passi(), _crea)]
    assert passo["with"].get("draft") is True, (
        "softprops crea la release pubblicata se è una prerelease: con le release immutabili gli allegati "
        "vengono rifiutati. cura: `draft: true` nel passo che crea la release, poi un passo che la pubblica"
    )


def test_si_pubblica_solo_dopo_aver_riletto_i_quattro_allegati():
    passi = _passi()
    crea, rilegge, pubblica = _indice(passi, _crea), _indice(passi, _rilegge_allegati), _indice(passi, _pubblica)
    assert crea < rilegge < pubblica, (
        "l'ordine deve essere: bozza con gli allegati → rilettura dei quattro allegati → pubblicazione; "
        "una release pubblicata senza allegati non si ripara più (immutabile)"
    )


def test_la_pubblicazione_tiene_prerelease_fuori_da_latest_e_rilegge_lo_stato():
    run = str(_passi()[_indice(_passi(), _pubblica)]["run"])
    # Una stable diventa «latest» in modo esplicito; una prerelease non lo diventa mai (lo esclude GitHub).
    # Si legge il ramo, non la presenza della parola: --latest nei due rami passerebbe un controllo sul testo.
    righe = [r.strip() for r in run.splitlines()]
    i_pre = righe.index('if [ "$PRERELEASE" = "true" ]; then')
    i_else = righe.index("else", i_pre)
    i_fi = righe.index("fi", i_else)
    ramo_pre, ramo_stable = righe[i_pre + 1:i_else], righe[i_else + 1:i_fi]
    assert any("--draft=false" in r for r in ramo_pre) and not any("--latest" in r for r in ramo_pre), (
        "cura: la prerelease si pubblica senza --latest")
    assert any("--draft=false" in r and "--latest" in r for r in ramo_stable), "cura: la stable con --latest"
    # «Pubblicata» lo dice l'API dopo la modifica, non l'esito del comando.
    assert "isDraft" in run and "isPrerelease" in run, "cura: rileggere isDraft e isPrerelease dopo la modifica"


def test_si_pubblica_solo_se_per_il_tag_c_e_una_release_sola():
    run = str(_passi()[_indice(_passi(), _pubblica)]["run"])
    assert "gh release list" in run and "::error::" in run, (
        "cura: prima dell'edit contare le release del tag; più di una, o nessuna, è un errore")
    assert "già pubblicata" in run, "cura: dirlo quando una corsa precedente l'ha già pubblicata"


def test_un_rilascio_alla_volta_per_lo_stesso_tag():
    wf = yaml.safe_load(WF.read_text(encoding="utf-8"))
    conc = wf.get("concurrency") or {}
    assert "github.ref" in str(conc.get("group", "")) and conc.get("cancel-in-progress") is False, (
        "cura: concurrency per tag, senza fermare la corsa in corso")
