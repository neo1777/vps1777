"""`/admin/setup` non salva un valore che non ha la forma del campo (12/12/2026).

Da dove nasce: su una macchina di prova il gestore delle password del browser ha compilato da
sé «Tailscale auth-key» con la password dell'admin e «TELEGRAM_OWNER_ID» con l'email. Un
«Salva» distratto avrebbe scritto la password dell'admin in `onboarding/pending.json`, in
chiaro, dove resta fino a `deploy.sh --apply` (che poi l'avrebbe rifiutata: ma dopo).

Due cure: i campi dicono al browser che non sono credenziali, e il gateway rifiuta ciò che non
ha la forma attesa, con le stesse forme che `deploy.sh` controlla prima di usarli. Il rifiuto
non ripete il valore: nel caso da curare quel valore è una password.
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote_plus

import pytest

from app import onboarding

PASSWORD = "Una-Password-Finta-" + "2026!"            # ciò che il browser mette nel campo sbagliato
CHIAVE = "tskey-auth-" + "kFinta11CNTRL-" + "abcdefghijklmnop"
GETTONE = "1234567890:" + "AA" + "b" * 33
BUONI = {"tailscale_authkey": CHIAVE, "telegram_bot_token": GETTONE,
         "telegram_owner_id": "123456789", "public_base": "https://gw.example.invalid"}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    async def admin_ok(_r):
        return "a@example.invalid", None
    eventi: list[dict] = []
    monkeypatch.setattr(onboarding, "_require_admin", admin_ok)
    monkeypatch.setattr(onboarding, "_pending_path", lambda: tmp_path / "pending.json")
    monkeypatch.setattr(onboarding, "audit", eventi.append)
    return SimpleNamespace(file=tmp_path / "pending.json", eventi=eventi, dir=tmp_path)


def _salva(campi: dict):
    async def _form():
        return campi
    return asyncio.run(onboarding.setup_view(SimpleNamespace(method="POST", form=_form)))


def test_i_valori_con_la_forma_giusta_si_salvano_come_prima(setup):
    r = _salva(BUONI)
    assert r.status_code == 303 and "kind=ok" in r.headers["location"]
    scritto = json.loads(setup.file.read_text())
    assert {k: scritto[k] for k in BUONI} == BUONI
    assert [e["event"] for e in setup.eventi] == ["onboarding_pending_saved"]


@pytest.mark.parametrize("campo, valore", [
    ("tailscale_authkey", PASSWORD),                       # il caso visto
    ("tailscale_authkey", "tskey-auth con uno spazio"),
    ("tailscale_authkey", CHIAVE + "\n" + PASSWORD),       # un a-capo in mezzo
    ("telegram_bot_token", PASSWORD),
    ("telegram_bot_token", "1234567890:corto"),
    ("telegram_owner_id", "a@example.invalid"),            # il caso visto
    ("telegram_owner_id", "12345 6789"),
    ("public_base", "http://gw.example.invalid"),
    ("public_base", "https://gw.example.invalid/?x=" + PASSWORD),
])
def test_un_valore_senza_la_forma_del_campo_non_si_salva_e_non_si_ripete(setup, campo, valore):
    r = _salva({campo: valore})
    assert r.status_code == 303
    dove = unquote_plus(r.headers["location"])
    assert "kind=err" in dove and valore not in dove and PASSWORD not in dove
    assert not setup.file.exists() and list(setup.dir.iterdir()) == []
    assert setup.eventi == [{"event": "onboarding_pending_rifiutato", "by": "a@example.invalid",
                             "fields": [campo]}]


def test_uno_sbagliato_ferma_anche_i_giusti(setup):
    """Tutto o niente: chi vede «salvato» deve poter contare che ogni campo è entrato."""
    r = _salva({**BUONI, "telegram_owner_id": "a@example.invalid"})
    assert "kind=err" in r.headers["location"] and not setup.file.exists()
    assert setup.eventi[0]["fields"] == ["telegram_owner_id"]


def test_un_rifiuto_non_tocca_cio_che_era_gia_in_attesa(setup):
    _salva({"telegram_owner_id": "123456789"})
    prima = setup.file.read_text()
    _salva({"tailscale_authkey": PASSWORD})
    assert setup.file.read_text() == prima


@pytest.mark.parametrize("vecchio", [PASSWORD, 12345, None, ["x"]])
def test_un_valore_gia_in_attesa_senza_forma_si_scarta_al_salvataggio_dopo(setup, vecchio):
    """Un `pending.json` scritto prima di questo controllo può avere la password dell'admin
    nel campo della chiave. Il «Salva» successivo non la ricopia e non le allunga la vita: la
    scarta, e l'audit ne dice il solo nome. Un valore che non è una stringa (il file si può
    scrivere a mano) si scarta allo stesso modo, senza far cadere la pagina."""
    from datetime import datetime, timezone
    ora = datetime.now(timezone.utc).isoformat(timespec="seconds")
    setup.file.write_text(json.dumps({"tailscale_authkey": vecchio, "public_base":
                                      BUONI["public_base"], "submitted_at": ora}))
    r = _salva({"telegram_owner_id": "123456789"})
    assert "kind=ok" in r.headers["location"]
    scritto = json.loads(setup.file.read_text())
    assert "tailscale_authkey" not in scritto
    assert scritto["public_base"] == BUONI["public_base"]           # il buono resta
    assert scritto["telegram_owner_id"] == "123456789"
    assert setup.eventi == [
        {"event": "onboarding_pending_scartati", "by": "a@example.invalid",
         "fields": ["tailscale_authkey"]},
        {"event": "onboarding_pending_saved", "by": "a@example.invalid",
         "fields": ["telegram_owner_id"]}]
    assert PASSWORD not in json.dumps(setup.eventi)


def test_se_la_scrittura_fallisce_l_audit_non_dice_scartati(setup, monkeypatch):
    """Il registro non deve dire una cosa non avvenuta: con la scrittura fallita il vecchio
    valore è ancora nel file, quindi niente «scartati», solo l'errore di scrittura."""
    from datetime import datetime, timezone
    ora = datetime.now(timezone.utc).isoformat(timespec="seconds")
    setup.file.write_text(json.dumps({"tailscale_authkey": PASSWORD, "submitted_at": ora}))
    prima = setup.file.read_text()

    def rotto(*_a, **_k):
        raise OSError("disco pieno")
    monkeypatch.setattr(onboarding.os, "replace", rotto)
    r = _salva({"telegram_owner_id": "123456789"})
    assert "kind=err" in r.headers["location"] and setup.file.read_text() == prima
    assert [e["event"] for e in setup.eventi] == ["onboarding_pending_write_err"]


def test_un_valore_gia_in_attesa_con_la_forma_giusta_resta(setup):
    _salva({"tailscale_authkey": CHIAVE})
    _salva({"telegram_owner_id": "123456789"})
    scritto = json.loads(setup.file.read_text())
    assert scritto["tailscale_authkey"] == CHIAVE and scritto["telegram_owner_id"] == "123456789"
    assert "onboarding_pending_scartati" not in [e["event"] for e in setup.eventi]


def test_il_messaggio_dice_quale_campo_e_che_forma(setup):
    dove = unquote_plus(_salva({"tailscale_authkey": PASSWORD,
                                "telegram_owner_id": "x"}).headers["location"])
    assert "Tailscale auth-key" in dove and "tskey-" in dove
    assert "TELEGRAM_OWNER_ID" in dove and "Niente è stato salvato" in dove


def test_la_pagina_del_setup_si_disegna_coi_due_segreti_mascherati(setup, monkeypatch):
    """Si disegna la pagina vera (GET), non il sorgente: il corpo è una f-string, e una graffa
    del CSS non raddoppiata diventa un'espressione Python che rompe la pagina."""
    monkeypatch.setattr(onboarding, "_csrf_token", lambda _email: "gettone-finto")
    r = asyncio.run(onboarding.setup_view(SimpleNamespace(method="GET", query_params={})))
    pagina = r.body.decode()
    assert r.status_code == 200
    assert ".segreto{-webkit-text-security:disc}" in pagina
    for nome in ("tailscale_authkey", "telegram_bot_token"):
        campo = re.search(rf'<input [^>]*name="{nome}"[^>]*>', pagina).group(0)
        assert 'type="text"' in campo and 'class="segreto"' in campo, campo
    modulo = pagina.split("<form", 1)[1].split("</form>", 1)[0]
    assert 'type="password"' not in modulo


def test_la_maschera_dei_segreti_arriva_davvero_al_browser():
    """La maschera sta nel _CSS dell'admin, uno stile in linea: se la CSP smettesse di ammetterli,
    i due segreti tornerebbero in chiaro a schermo (insieme a tutto lo stile del pannello)."""
    from app import admin
    r = admin._layout("setup", "<p>corpo</p>", current="setup")
    stile = [d.strip() for d in r.headers["Content-Security-Policy"].split(";")
             if d.strip().startswith("style-src")]
    assert stile and "'unsafe-inline'" in stile[0] and "nonce-" not in stile[0], stile
    assert b"-webkit-text-security:disc" in r.body


@pytest.mark.parametrize("campi, atteso", [
    ({"telegram_owner_id": "123456789"}, "1 valore salvato."),
    ({"telegram_owner_id": "123456789", "public_base": "https://vps.example.invalid"}, "2 valori salvati."),
])
def test_il_messaggio_conta_al_singolare_e_al_plurale(setup, campi, atteso):
    dove = unquote_plus(_salva(campi).headers["location"])
    assert atteso in dove, dove


def test_le_forme_sono_quelle_che_deploy_sh_controlla():
    """Una regola sola in due posti: se `deploy.sh` cambia una forma, questa prova lo dice."""
    radice = Path(__file__).resolve().parents[3]
    testo = (radice / "deploy.sh").read_text(encoding="utf-8")
    di_deploy = dict(re.findall(r"^(RE_[A-Z_]+)='\^(.*)\$'$", testo, flags=re.M))
    assert onboarding._FORME == {
        "tailscale_authkey": di_deploy["RE_TS_KEY"],
        "telegram_bot_token": di_deploy["RE_TG_TOKEN"],
        "telegram_owner_id": di_deploy["RE_NUMERO"],
        "public_base": di_deploy["RE_URL_HTTPS"],
    }


def test_i_campi_dicono_al_browser_che_non_sono_credenziali():
    """`type=password` senza altro invita il gestore delle password a compilarlo con quella
    salvata per il sito, e il campo di testo vicino con l'utente."""
    sorgente = Path(onboarding.__file__).read_text(encoding="utf-8")
    campi = {m.group(2): m.group(0) for m in re.finditer(r'<input type="(\w+)" name="(\w+)"[^>]*>',
                                                         sorgente)}
    assert set(campi) == set(BUONI)
    for nome in ("tailscale_authkey", "telegram_bot_token"):
        # Collaudo del 20/12: con `type="password"` il gestore di Chrome proponeva di salvare la
        # chiave come password del sito, gli attributi qui sotto non lo fermano. Per il browser il
        # campo è testo; a schermo resta mascherato dalla classe `segreto` (-webkit-text-security,
        # che hanno Chrome, Safari e Firefox dalla 114).
        assert 'type="text"' in campi[nome] and 'autocomplete="off"' in campi[nome], nome
        assert 'class="segreto"' in campi[nome], nome
        # le tastiere che imparano ciò che si scrive (Safari) non lo correggono né lo ricordano
        assert 'autocapitalize="off"' in campi[nome] and 'autocorrect="off"' in campi[nome], nome
        # e 1Password, LastPass e Bitwarden, che guardano anche i campi di testo, li lasciano stare
        for attributo in ("data-1p-ignore", 'data-lpignore="true"', "data-bwignore"):
            assert attributo in campi[nome], (nome, attributo)
    assert 'type="password"' not in sorgente.split("<form", 1)[1].split("</form>", 1)[0], (
        "nel modulo del setup nessun campo deve essere una password per il browser")
    for nome in ("telegram_owner_id", "public_base"):
        assert 'type="text"' in campi[nome] and 'autocomplete="off"' in campi[nome]
    assert 'inputmode="numeric"' in campi["telegram_owner_id"]


def test_un_errore_di_scrittura_non_porta_il_suo_testo_nell_indirizzo(setup, monkeypatch):
    def rotto(*_a, **_k):
        raise OSError("disco pieno su /percorso/riservato")
    monkeypatch.setattr(onboarding.os, "replace", rotto)
    r = _salva({"telegram_owner_id": "123456789"})
    dove = unquote_plus(r.headers["location"])
    assert "kind=err" in dove and "percorso" not in dove and "disco pieno" not in dove
    assert not setup.file.exists() and list(setup.dir.iterdir()) == []
    assert [(e["event"], e["error"]) for e in setup.eventi] == [
        ("onboarding_pending_write_err", "disco pieno su /percorso/riservato")]
