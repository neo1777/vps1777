"""P15 (10/10/2026): un link firmato per scaricare un artefatto da claude.ai.

Prima `studio_download` diceva «scaricalo dal pannello»: chi chiamava da claude.ai (o dal
telefono) doveva entrare in /admin con la password. Ora ritorna anche un link valido 30
minuti, riusabile, verso la rotta pubblica del gateway `/scarica/<nome>?t=<gettone>`.

La chiave sta SOLO qui (nata col processo, come il gettone di conferma): il gateway non la
conosce e passa nome e gettone a `/internal/nlm/link`, che verifica la firma PRIMA di
guardare se il file esiste. Un gateway_secret trapelato non basta a forgiare un link.
"""
from __future__ import annotations

import asyncio

import pytest
from starlette.requests import Request

from app import core, link_firmati, server


def test_il_gettone_vale_per_il_suo_nome_e_scade():
    t = link_firmati.gettone("audio.m4a", ora=1000)
    assert link_firmati.verifica(t, "audio.m4a", ora=1000) is None
    assert link_firmati.verifica(t, "audio.m4a", ora=1000 + link_firmati.DURATA_S - 1) is None
    assert "scaduto" in link_firmati.verifica(t, "audio.m4a", ora=1000 + link_firmati.DURATA_S + 1)
    assert "non vale" in link_firmati.verifica(t, "altro.m4a", ora=1000)
    assert "non vale" in link_firmati.verifica("rotto", "audio.m4a", ora=1000)
    scade, firma = t.split(".", 1)
    forgiato = f"{int(scade) + 86400}.{firma}"
    assert "non vale" in link_firmati.verifica(forgiato, "audio.m4a", ora=1000), \
        "allungare la scadenza senza la chiave non deve funzionare"


@pytest.mark.parametrize("quanti", [0, 1, 16, 31])
def test_un_pezzo_di_firma_non_e_una_firma(quanti):
    """G-4dc80b della prima campagna alla cieca (verifica di firma aggirabile): si confronta la firma intera. Se bastassero i
    caratteri che arrivano, una firma vuota varrebbe per qualunque file."""
    scade, firma = link_firmati.gettone("audio.m4a", ora=1000).split(".")[:2]
    assert len(firma) == 32 and link_firmati.verifica(f"{scade}.{firma}", "audio.m4a", ora=1000) is None
    assert "non vale" in link_firmati.verifica(f"{scade}.{firma[:quanti]}", "audio.m4a", ora=1000)


def test_la_durata_e_trenta_minuti():
    assert link_firmati.DURATA_S == 30 * 60


def test_il_link_con_la_base_pubblica_e_senza(monkeypatch):
    monkeypatch.setattr(link_firmati, "_base", lambda: "https://vps.example.invalid/")
    link = link_firmati.link("podcast prova.m4a", ora=1000)
    assert link["url"].startswith("https://vps.example.invalid/scarica/podcast%20prova.m4a?t=")
    assert link["scade_il"] == "1970-01-01T00:46:40Z"
    monkeypatch.setattr(link_firmati, "_base", lambda: "")
    assert link_firmati.link("a.m4a", ora=1000)["url"].startswith("/scarica/a.m4a?t=")


def _richiesta(nome: str, t: str) -> Request:
    from urllib.parse import urlencode
    return Request({"type": "http", "method": "GET", "path": "/internal/nlm/link",
                    "headers": [], "query_string": urlencode({"name": nome, "t": t}).encode()})


@pytest.fixture
def artefatto(monkeypatch, tmp_path):
    monkeypatch.setenv("NLM_ARTIFACTS", str(tmp_path))
    (tmp_path / "audio.m4a").write_bytes(b"\x00" * 32)
    monkeypatch.setattr(server, "_internal_ok", lambda request: True)
    return tmp_path


def test_l_endpoint_interno_serve_solo_con_un_gettone_valido(artefatto):
    t = link_firmati.gettone("audio.m4a", artefatto / "audio.m4a")
    assert asyncio.run(server.internal_nlm_link(_richiesta("audio.m4a", t))).status_code == 200
    cattivo = asyncio.run(server.internal_nlm_link(_richiesta("audio.m4a", "1.abc")))
    assert cattivo.status_code == 403


def test_senza_gettone_valido_non_dice_se_il_file_esiste(artefatto):
    """Il gettone si verifica PRIMA del file: un nome inventato e uno vero danno la stessa
    risposta, o l'endpoint diventa un oracolo su cosa c'è nel container."""
    vero = asyncio.run(server.internal_nlm_link(_richiesta("audio.m4a", "1.abc")))
    finto = asyncio.run(server.internal_nlm_link(_richiesta("inventato.m4a", "1.abc")))
    assert vero.status_code == finto.status_code == 403
    assert vero.body == finto.body


def test_il_link_vale_per_quel_file_e_non_per_il_suo_nome(artefatto):
    """Un secondo artefatto con lo stesso nome sostituisce il primo: chi aveva il link del primo riceveva il secondo."""
    f = artefatto / "audio.m4a"
    t = link_firmati.gettone("audio.m4a", f)
    f.unlink()
    f.write_bytes(b"un altro contenuto")
    r = asyncio.run(server.internal_nlm_link(_richiesta("audio.m4a", t)))
    assert r.status_code == 403 and "sostituito".encode() in r.body
    senza_sigillo = ".".join(link_firmati.gettone("audio.m4a", f).split(".")[:2])
    assert asyncio.run(server.internal_nlm_link(_richiesta("audio.m4a", senza_sigillo))).status_code == 403


def test_gettone_valido_su_un_file_sparito(artefatto):
    r = asyncio.run(server.internal_nlm_link(_richiesta("sparito.m4a", link_firmati.gettone("sparito.m4a"))))
    assert r.status_code == 404


def test_senza_segreto_interno_niente(monkeypatch, artefatto):
    monkeypatch.setattr(server, "_internal_ok", lambda request: False)
    r = asyncio.run(server.internal_nlm_link(_richiesta("audio.m4a", link_firmati.gettone("audio.m4a"))))
    assert r.status_code == 403


def test_studio_download_porta_il_link(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "_check_auth_or_raise", lambda: None)
    f = tmp_path / "pod.m4a"
    f.write_bytes(b"\x00" * 10)
    monkeypatch.setattr(core, "studio_download", lambda *a, **k: f)
    monkeypatch.setattr(link_firmati, "_base", lambda: "https://vps.example.invalid")
    out = asyncio.run(server.studio_download("audio", "nb-1", "pod.m4a"))
    assert out["download_url"] == "/admin/nlm/artifact/pod.m4a"
    assert out["link"]["url"].startswith("https://vps.example.invalid/scarica/pod.m4a?t=")
    assert out["link"]["scade_il"]


def test_una_firma_o_un_nome_con_un_surrogato_sono_un_rifiuto_non_un_errore():
    """H116 (20/12/2026): stessa classe della conferma; qui il valore arriva dalla query, che si
    decodifica con «replace», ma la funzione non deve dipendere da chi la chiama."""
    from app import link_firmati
    assert "non vale" in link_firmati.verifica("9999999999.\ud800", "file.pdf")
    g = link_firmati.gettone("file-\ud800.pdf")
    assert link_firmati.verifica(g, "file-\ud800.pdf") is None
