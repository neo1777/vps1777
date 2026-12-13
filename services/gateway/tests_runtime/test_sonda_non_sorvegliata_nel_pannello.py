"""Il pannello non mette il pallino verde su una sorveglianza che non c'è (13/12/2026).

La sonda dell'host scrive `ok: true` anche quando non sa dove guardare («NON SORVEGLIATO»):
non deve far scattare un allarme, ma nemmeno stare sotto un verde. Il file porta un campo in
più, `sorvegliato`, e il pannello lo mostra come avviso."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import onboarding


def _sonda(tmp_path: Path, **campi):
    ora = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")      # la forma che scrive la CLI
    (tmp_path / "raggiungibilita.json").write_text(
        json.dumps({"checked_at": ora, **campi}), encoding="utf-8")
    return onboarding._sonda_dell_host(SimpleNamespace(onboarding_dir=str(tmp_path)))


def test_non_sorvegliato_e_un_avviso_non_un_verde(tmp_path):
    stato, testo = _sonda(tmp_path, ok=True, sorvegliato=False,
                          dettaglio="NON SORVEGLIATO: l'ingresso Tailscale pubblica ma manca PUBLIC_BASE")
    assert stato == "warn" and "NON SORVEGLIATO" in testo


def test_un_file_scritto_dalla_cli_di_prima_si_riconosce_dalla_frase(tmp_path):
    """Senza il campo (una CLI più vecchia del gateway): la frase basta."""
    stato, _ = _sonda(tmp_path, ok=True, dettaglio="NON SORVEGLIATO: «cloudflared» pubblica ma manca PUBLIC_BASE")
    assert stato == "warn"


@pytest.mark.parametrize("campi, atteso", [
    ({"ok": True, "sorvegliato": True, "dettaglio": "raggiungibile da Internet attraverso il Funnel"}, "ok"),
    ({"ok": True, "dettaglio": "raggiungibile da Internet attraverso il Funnel"}, "ok"),
    ({"ok": True, "sorvegliato": True, "dettaglio": "non applicabile: questo ingresso non pubblica su Internet"}, "ok"),
    ({"ok": False, "sorvegliato": True, "dettaglio": "il Funnel non risponde"}, "off"),
    ({"ok": False, "sorvegliato": False, "dettaglio": "x"}, "off"),       # giù vince su cieco
])
def test_gli_altri_casi_restano_com_erano(tmp_path, campi, atteso):
    assert _sonda(tmp_path, **campi)[0] == atteso
