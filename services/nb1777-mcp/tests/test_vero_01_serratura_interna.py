"""Compito 1 — la serratura delle rotte /internal/ (`server._internal_ok`, server.py).

Oggi la sostituiscono test_caricamento_monouso.py (righe 93, 137, 364) e test_link_firmati.py
(righe 57, 83): la funzione vera non gira mai. Qui gira, attraverso l'applicazione ASGI vera
(`server.mcp.streamable_http_app()`), su OGNI rotta /internal/ che l'applicazione dichiara:
l'elenco si ricava da lì, così una rotta nuova senza controllo diventa un rosso.

Finto: solo il programma `nlm` (un eseguibile scritto qui). Il client ASGI è una ventina di
righe di stdlib. `server.AUTH_COOKIES`/`AUTH_FLAG` puntano in tmp_path (sono calcolati
all'import, quindi la HOME vuota di conftest non li raggiunge).
"""
from __future__ import annotations

import asyncio
import io
import json
import sys
import tarfile
import uuid
from urllib.parse import urlencode

import pytest

from app import caricamenti, core, lavori, link_firmati, memoria, server
from app.settings import get_settings

_NLM = """
import json, sys, pathlib
qui = pathlib.Path(__file__).parent
a = sys.argv[1:]
with open(qui / "chiamate.jsonl", "a") as f:
    f.write(json.dumps(a) + "\\n")
fonti = qui / "fonti.json"
stato = json.loads(fonti.read_text()) if fonti.exists() else []
if a[:2] == ["source", "list"]:
    print(json.dumps(stato))
elif a[:2] == ["source", "add"]:
    stato.append({"id": "src-%d" % len(stato), "title": "x"})
    fonti.write_text(json.dumps(stato))
"""


def _app_interna() -> list[tuple[str, str]]:
    """(metodo, percorso) di ogni rotta /internal/ dichiarata, ricavati dall'applicazione."""
    app = server.mcp.streamable_http_app()
    return sorted((m, r.path) for r in app.routes
                  if getattr(r, "path", "").startswith("/internal/")
                  for m in r.methods if m != "HEAD")


def _chiama(app, metodo, percorso, query=b"", intestazioni=(), corpo=b""):
    """Una richiesta HTTP all'applicazione ASGI: (stato, corpo)."""
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": metodo,
             "scheme": "http", "path": percorso, "raw_path": percorso.encode(), "root_path": "",
             "query_string": query, "headers": list(intestazioni),
             "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 80)}
    messaggi = [{"type": "http.request", "body": corpo, "more_body": False}]
    risposta = {"status": None, "body": b""}

    async def ricevi():
        return messaggi.pop(0) if messaggi else {"type": "http.disconnect"}

    async def manda(m):
        if m["type"] == "http.response.start":
            risposta["status"] = m["status"]
        elif m["type"] == "http.response.body":
            risposta["body"] += m.get("body", b"")

    asyncio.run(app(scope, ricevi, manda))
    return risposta["status"], risposta["body"]


def _tar_buono() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo("profiles/default/cookies.json")
        info.size = 2
        tar.addfile(info, io.BytesIO(b"[]"))
    return buf.getvalue()


def _richiesta(percorso: str) -> dict:
    """Dati che, senza il controllo, cambierebbero qualcosa (o darebbero 200)."""
    if percorso == "/internal/nlm/artifact":
        return {"query": urlencode({"name": "a.bin"}).encode()}
    if percorso == "/internal/nlm/link":
        return {"query": urlencode({"name": "a.bin", "t": link_firmati.gettone("a.bin", core.artifact_path("a.bin"))}).encode()}
    if percorso == "/internal/nlm/carica":
        gettone = caricamenti.apri("nb-" + uuid.uuid4().hex[:6], "")
        return {"query": urlencode({"nome": "n.txt"}).encode(), "corpo": b"ciao",
                "intestazioni": [(b"x-carica-gettone", gettone.encode()), (b"content-length", b"4")]}
    if percorso == "/internal/nlm/profile":
        return {"corpo": _tar_buono()}
    if percorso == "/internal/canonico/ack":
        return {"corpo": json.dumps({"version": "v99.9"}).encode()}
    return {}


def _foto(radice) -> dict:
    return {str(p.relative_to(radice)): (p.read_bytes() if p.is_file() else None)
            for p in sorted(radice.rglob("*"))}


@pytest.fixture
def mondo(tmp_path, monkeypatch):
    dati, artefatti, finto = tmp_path / "dati", tmp_path / "artefatti", tmp_path / "finto"
    for d in (dati, artefatti, finto):
        d.mkdir()
    (artefatti / "a.bin").write_bytes(b"contenuto")
    nlm = finto / "nlm"
    nlm.write_text("#!" + sys.executable + "\n" + _NLM)
    nlm.chmod(0o755)
    cookies = tmp_path / "cookies-finti.json"
    cookies.write_text("[]")
    monkeypatch.setattr(core, "NLM", str(nlm))
    monkeypatch.setattr(server, "AUTH_COOKIES", cookies)
    monkeypatch.setattr(server, "AUTH_FLAG", tmp_path / "nessun-flag")
    monkeypatch.setattr(server.mcp, "_session_manager", None)
    monkeypatch.setattr(caricamenti, "_APERTI", {})
    monkeypatch.setattr(lavori, "_LOCK_NB", {})
    monkeypatch.setattr(memoria, "_outbox", [{"kind": "drift", "text": "in coda"}])
    monkeypatch.setenv("NLM_HOME", str(dati))
    monkeypatch.setenv("NLM_ARTIFACTS", str(artefatti))
    monkeypatch.delenv("GATEWAY_SECRET", raising=False)
    monkeypatch.delenv("GATEWAY_SECRET_FILE", raising=False)
    get_settings.cache_clear()
    yield {"dati": dati, "artefatti": artefatti, "finto": finto}
    get_settings.cache_clear()


def test_l_elenco_ricavato_contiene_le_rotte_note(mondo):
    """Controprova dell'elenco: se fosse vuoto, le prove qui sotto sarebbero verdi per niente."""
    percorsi = {p for _, p in _app_interna()}
    assert {"/internal/nlm/status", "/internal/nlm/artifacts", "/internal/nlm/artifact",
            "/internal/nlm/link", "/internal/nlm/carica", "/internal/nlm/profile",
            "/internal/notifications", "/internal/canonico/ack"} <= percorsi


@pytest.mark.parametrize("caso", ["senza", "sbagliato", "non_ascii",
                                  "non_configurato_senza", "non_configurato_con"])
def test_ogni_rotta_interna_rifiuta_e_non_cambia_niente(mondo, monkeypatch, caso):
    segreto = "seg-" + uuid.uuid4().hex
    if not caso.startswith("non_configurato"):
        monkeypatch.setenv("GATEWAY_SECRET", segreto)
        get_settings.cache_clear()
    valore = {"senza": None, "sbagliato": (segreto + "x").encode(),
              "non_ascii": "sègreto-€".encode("utf-8"),
              "non_configurato_senza": None, "non_configurato_con": segreto.encode()}[caso]
    rotte = _app_interna()
    richieste = [(m, p, _richiesta(p)) for m, p in rotte]
    prima = (_foto(mondo["dati"]), _foto(mondo["artefatti"]),
             list(memoria._outbox), dict(caricamenti._APERTI))

    esiti = {}
    for metodo, percorso, dati in richieste:
        intestazioni = list(dati.get("intestazioni", []))
        if valore is not None:
            intestazioni.append((b"x-vps1777-internal", valore))
        stato, corpo = _chiama(server.mcp.streamable_http_app(), metodo, percorso,
                               dati.get("query", b""), intestazioni, dati.get("corpo", b""))
        errore = json.loads(corpo).get("error") if stato == 403 else None
        esiti[(metodo, percorso)] = (stato, errore)

    assert esiti == {r: (403, "forbidden") for r in rotte}
    assert (_foto(mondo["dati"]), _foto(mondo["artefatti"]),
            list(memoria._outbox), dict(caricamenti._APERTI)) == prima
    assert not (mondo["finto"] / "chiamate.jsonl").exists(), "nlm non è stato chiamato"


@pytest.mark.parametrize("via", ["ambiente", "file"])
def test_col_segreto_giusto_le_rotte_rispondono(mondo, monkeypatch, tmp_path, via):
    segreto = "seg-" + uuid.uuid4().hex
    if via == "ambiente":
        monkeypatch.setenv("GATEWAY_SECRET", segreto)
    else:
        f = tmp_path / "segreto-file"
        f.write_text(segreto + "\n")
        monkeypatch.setenv("GATEWAY_SECRET_FILE", str(f))
    get_settings.cache_clear()
    note = {"/internal/nlm/status", "/internal/nlm/artifacts", "/internal/nlm/artifact",
            "/internal/nlm/link", "/internal/nlm/carica", "/internal/nlm/profile",
            "/internal/notifications", "/internal/canonico/ack"}
    for metodo, percorso in _app_interna():
        dati = _richiesta(percorso)
        intestazioni = list(dati.get("intestazioni", [])) + [(b"x-vps1777-internal", segreto.encode())]
        stato, corpo = _chiama(server.mcp.streamable_http_app(), metodo, percorso,
                               dati.get("query", b""), intestazioni, dati.get("corpo", b""))
        assert b'"forbidden"' not in corpo, (metodo, percorso)
        if percorso in note:
            assert stato == 200, (metodo, percorso, corpo)
