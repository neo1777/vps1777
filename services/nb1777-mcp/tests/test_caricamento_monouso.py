"""P15, seconda metà (10/10/2026): il caricamento monouso di una fonte, senza pannello.

`source_add_file` legge un path sul server: da claude.ai o dal telefono non c'era modo di
mandare un file. Ora `source_upload_link` dà un link `/carica/<gettone>` valido 15 minuti
e UNA volta sola; il gateway passa il corpo in streaming a `/internal/nlm/carica`, e qui il
file si scrive a pezzi (tetto 200 MB, il limite di NotebookLM per fonte), diventa una fonte
del notebook e si cancella. Il gettone si consuma PRIMA di leggere un byte del file.
"""
from __future__ import annotations

import asyncio
import json
from urllib.parse import urlencode

import pytest
from starlette.requests import Request

from app import caricamenti, core, lavori, server


@pytest.fixture(autouse=True)
def registro_pulito(monkeypatch):
    monkeypatch.setattr(caricamenti, "_APERTI", {})


def test_il_gettone_vale_una_volta_sola():
    t = caricamenti.apri("nb-1", "Titolo")
    assert caricamenti.consuma(t) == ("nb-1", "Titolo")
    assert "non vale" in caricamenti.consuma(t), "il secondo uso deve fallire"
    assert "non vale" in caricamenti.consuma("inventato")


def test_il_gettone_scade_in_un_quarto_d_ora():
    assert caricamenti.DURATA_S == 15 * 60
    t = caricamenti.apri("nb-1", "", ora=1000)
    assert "scaduto" in caricamenti.consuma(t, ora=1000 + caricamenti.DURATA_S + 1)


def test_i_link_aperti_hanno_un_tetto():
    for _ in range(caricamenti.MAX_APERTI):
        caricamenti.apri("nb", "")
    with pytest.raises(ValueError):
        caricamenti.apri("nb", "")


def test_il_link(monkeypatch):
    monkeypatch.setenv("GATEWAY_PUBLIC_BASE", "https://vps.example.invalid/")
    collegamento = caricamenti.link("abc", 1000)
    assert collegamento == {"url": "https://vps.example.invalid/carica/abc", "scade_il": "1970-01-01T00:16:40Z"}


async def _pezzi(*pp):
    for p in pp:
        yield p


def test_scrivi_a_pezzi_e_tetto(tmp_path, monkeypatch):
    dest = tmp_path / "f.txt"
    assert asyncio.run(caricamenti.scrivi(_pezzi(b"ab", b"cd"), dest)) == 4
    assert dest.read_bytes() == b"abcd"
    monkeypatch.setattr(caricamenti, "TETTO_BYTE", 3)
    with pytest.raises(caricamenti.TroppoGrande):
        asyncio.run(caricamenti.scrivi(_pezzi(b"ab", b"cd"), tmp_path / "g.txt"))
    assert not (tmp_path / "g.txt").exists(), "un file oltre il tetto non resta sul disco"


def test_senza_spazio_non_scrive(tmp_path, monkeypatch):
    monkeypatch.setattr(caricamenti.shutil, "disk_usage",
                        lambda p: type("U", (), {"free": 10})())
    with pytest.raises(caricamenti.SenzaSpazio):
        asyncio.run(caricamenti.scrivi(_pezzi(b"x"), tmp_path / "h.txt"))


def _richiesta(t: str, nome: str, corpo: bytes, cl: int | None = None) -> Request:
    inviato = {"fatto": False}

    async def ricevi():
        if inviato["fatto"]:
            return {"type": "http.request", "body": b"", "more_body": False}
        inviato["fatto"] = True
        return {"type": "http.request", "body": corpo, "more_body": False}

    intestazioni = [(b"content-length", str(len(corpo) if cl is None else cl).encode()),
                    (b"x-carica-gettone", t.encode())]      # il gettone viaggia così, non nella query
    return Request({"type": "http", "method": "PUT", "path": "/internal/nlm/carica",
                    "headers": intestazioni,
                    "query_string": urlencode({"nome": nome}).encode()}, ricevi)


@pytest.fixture
def servizio(monkeypatch, tmp_path):
    monkeypatch.setenv("NLM_ARTIFACTS", str(tmp_path))
    monkeypatch.setattr(server, "_internal_ok", lambda request: True)
    monkeypatch.setattr(server, "_check_auth_or_raise", lambda: None)
    visti = []

    def finto_add(nb, path, *, title=None, **k):
        visti.append((nb, path.read_bytes(), title))
        return "src-1"
    monkeypatch.setattr(core, "source_add_file", finto_add)
    return visti, tmp_path


def test_caricamento_buono(servizio):
    visti, cartella = servizio
    t = caricamenti.apri("nb-1", "Il mio PDF")
    r = asyncio.run(server.internal_nlm_carica(_richiesta(t, "../../relazione finale.pdf", b"%PDF-1")))
    assert r.status_code == 200, r.body
    assert visti == [("nb-1", b"%PDF-1", "Il mio PDF")]
    assert list(cartella.iterdir()) == [], "il file temporaneo si cancella dopo"
    r2 = asyncio.run(server.internal_nlm_carica(_richiesta(t, "x.pdf", b"%PDF-1")))
    assert r2.status_code == 403, "il link vale una volta sola"


def test_senza_titolo_si_usa_il_nome_del_file(servizio):
    visti, _ = servizio
    t = caricamenti.apri("nb-1", "")
    asyncio.run(server.internal_nlm_carica(_richiesta(t, "note.md", b"# ciao")))
    assert visti[0][2] == "note.md"


def test_troppo_grande_dichiarato_non_consuma_il_gettone(servizio, monkeypatch):
    monkeypatch.setattr(caricamenti, "TETTO_BYTE", 3)
    t = caricamenti.apri("nb-1", "")
    r = asyncio.run(server.internal_nlm_carica(_richiesta(t, "a.txt", b"abcd")))
    assert r.status_code == 413
    assert caricamenti.consuma(t) == ("nb-1", ""), "con un file più piccolo il link vale ancora"


def test_file_vuoto(servizio):
    t = caricamenti.apri("nb-1", "")
    r = asyncio.run(server.internal_nlm_carica(_richiesta(t, "a.txt", b"")))
    assert r.status_code == 400


def test_senza_segreto_interno_niente(servizio, monkeypatch):
    monkeypatch.setattr(server, "_internal_ok", lambda request: False)
    t = caricamenti.apri("nb-1", "")
    assert asyncio.run(server.internal_nlm_carica(_richiesta(t, "a.txt", b"x"))).status_code == 403
    assert caricamenti.consuma(t) == ("nb-1", ""), "una richiesta rifiutata non consuma il link"


# ── le altre strade dell'ingresso (29/11/2026): l'auth di Google assente, un Content-Length
# che non è un numero, i tre guasti dopo il gettone ognuno col suo codice e col file
# temporaneo cancellato, il nome che non si può usare, il lucchetto del notebook ──

def _carica(richiesta: Request):
    return asyncio.run(server.internal_nlm_carica(richiesta))


def test_senza_l_auth_di_google_il_link_resta_buono(servizio, monkeypatch):
    def scaduta():
        raise core.NLMError("la sessione Google è scaduta")
    monkeypatch.setattr(server, "_check_auth_or_raise", scaduta)
    t = caricamenti.apri("nb-1", "")
    r = _carica(_richiesta(t, "a.txt", b"x"))
    assert r.status_code == 503 and json.loads(r.body)["error"] == "auth"
    assert caricamenti.consuma(t) == ("nb-1", ""), "un rifiuto per l'auth non consuma il link"


def test_un_content_length_che_non_e_un_numero_non_ferma_il_caricamento(servizio):
    visti, _ = servizio
    t = caricamenti.apri("nb-1", "")
    richiesta = _richiesta(t, "a.txt", b"abc")
    richiesta.scope["headers"] = [(b"content-length", b"tanti"), (b"x-carica-gettone", t.encode())]
    assert _carica(richiesta).status_code == 200
    assert visti[0][1] == b"abc"


def test_il_tetto_superato_leggendo_e_413_e_non_lascia_il_file(servizio, monkeypatch):
    _, cartella = servizio
    monkeypatch.setattr(caricamenti, "TETTO_BYTE", 3)
    t = caricamenti.apri("nb-1", "")
    r = _carica(_richiesta(t, "a.txt", b"abcdef", cl=2))      # dichiara meno di quanto manda
    assert r.status_code == 413 and json.loads(r.body)["error"] == "troppo_grande"
    assert list(cartella.iterdir()) == []
    assert isinstance(caricamenti.consuma(t), str), "qui il gettone è già speso"


def test_il_disco_pieno_e_507(servizio, monkeypatch):
    _, cartella = servizio

    async def pieno(flusso, dest):
        raise caricamenti.SenzaSpazio("non c'è spazio sul disco")
    monkeypatch.setattr(caricamenti, "scrivi", pieno)
    r = _carica(_richiesta(caricamenti.apri("nb-1", ""), "a.txt", b"x"))
    assert r.status_code == 507 and json.loads(r.body)["error"] == "senza_spazio"
    assert list(cartella.iterdir()) == []


def test_notebooklm_che_rifiuta_e_502_e_non_lascia_il_file(servizio, monkeypatch):
    _, cartella = servizio

    def rifiuta(nb, path, *, title=None, **k):
        raise core.NLMError("formato non accettato")
    monkeypatch.setattr(core, "source_add_file", rifiuta)
    r = _carica(_richiesta(caricamenti.apri("nb-1", ""), "a.txt", b"x"))
    assert r.status_code == 502 and json.loads(r.body)["error"] == "nlm"
    assert list(cartella.iterdir()) == []


def test_un_errore_imprevisto_sale_ma_il_file_non_resta(servizio, monkeypatch):
    """«Si cancella sempre» vuol dire anche quando l'errore non è fra quelli previsti: il gettone
    è già speso, e un file caricato che resta sul disco non lo toglierebbe più nessuno."""
    _, cartella = servizio

    def rotto(nb, path, *, title=None, **k):
        raise RuntimeError("guasto che nessuno aspettava")
    monkeypatch.setattr(core, "source_add_file", rotto)
    with pytest.raises(RuntimeError):
        _carica(_richiesta(caricamenti.apri("nb-1", ""), "a.txt", b"x"))
    assert list(cartella.iterdir()) == []


def test_chi_ha_il_link_non_legge_gli_errori_interni(servizio, monkeypatch, caplog):
    """Il gateway inoltra queste risposte a chi ha il link, che non è chi cura la VPS: il testo
    dell'errore (come rifare il profilo, l'uscita di nlm) resta nel log."""
    def scaduta():
        raise server.AuthAssente("rifai il profilo e caricalo su /admin/nlm")
    monkeypatch.setattr(server, "_check_auth_or_raise", scaduta)
    with caplog.at_level("WARNING"):
        r = _carica(_richiesta(caricamenti.apri("nb-1", ""), "a.txt", b"x"))
    assert json.loads(r.body) == {"error": "auth", "reason": server.MOTIVO_CARICA_AUTH}
    assert "/admin/nlm" in caplog.text and "admin" not in server.MOTIVO_CARICA_AUTH

    monkeypatch.setattr(server, "_check_auth_or_raise", lambda: None)

    def rifiuta(nb, path, *, title=None, **k):
        raise core.NLMError("nlm exit 1: dettaglio-interno-xyz")
    monkeypatch.setattr(core, "source_add_file", rifiuta)
    caplog.clear()
    with caplog.at_level("WARNING"):
        r = _carica(_richiesta(caricamenti.apri("nb-1", ""), "a.txt", b"x"))
    assert json.loads(r.body) == {"error": "nlm", "reason": server.MOTIVO_CARICA_NLM}
    assert "dettaglio-interno-xyz" in caplog.text


def test_se_non_si_sa_se_la_fonte_c_e_lo_si_dice_e_non_si_invita_a_riprovare(servizio, monkeypatch):
    def incerto(nb, path, *, title=None, **k):
        raise core.IdNonDeterminato("due fonti nuove, non so quale")
    monkeypatch.setattr(core, "source_add_file", incerto)
    r = _carica(_richiesta(caricamenti.apri("nb-1", ""), "a.txt", b"x"))
    assert r.status_code == 502
    assert json.loads(r.body)["reason"] == server.MOTIVO_CARICA_INCERTO


def test_dopo_il_gettone_ogni_rifiuto_dice_che_il_link_e_speso(servizio, monkeypatch):
    """Chi carica riproverebbe col link speso e leggerebbe «link non valido» senza capire."""
    r = _carica(_richiesta(caricamenti.apri("nb-1", ""), "a.txt", b""))
    assert json.loads(r.body)["reason"].endswith(server.CODA_LINK_USATO)

    async def pieno(flusso, dest):
        raise caricamenti.SenzaSpazio("spazio su disco insufficiente sul server")
    monkeypatch.setattr(caricamenti, "scrivi", pieno)
    r = _carica(_richiesta(caricamenti.apri("nb-1", ""), "a.txt", b"x"))
    assert json.loads(r.body)["reason"] == "spazio su disco insufficiente sul server" + server.CODA_LINK_USATO
    monkeypatch.undo()


def test_il_troppo_grande_dichiarato_lascia_il_link_e_non_dice_che_e_speso(servizio, monkeypatch):
    monkeypatch.setattr(caricamenti, "TETTO_BYTE", 3)
    t = caricamenti.apri("nb-1", "")
    r = _carica(_richiesta(t, "a.txt", b"abcd"))
    assert server.CODA_LINK_USATO not in json.loads(r.body)["reason"]
    r = _carica(_richiesta(t, "a.txt", b"abcdef", cl=2))
    assert r.status_code == 413 and json.loads(r.body)["reason"].endswith(server.CODA_LINK_USATO)


def test_nel_log_un_errore_sta_su_una_riga():
    assert server._su_una_riga(RuntimeError("uno\n  due\r\ntre")) == "uno due tre"
    assert len(server._su_una_riga(RuntimeError("x" * 900))) == 400


def test_senza_un_nome_con_l_estensione_si_rifiuta_prima_e_il_link_resta(servizio):
    """Provato sul vero il 30/11/2026: `curl -T file '<url>'` non manda il nome, il gateway metteva
    «file», NotebookLM lo rifiutava («tipo non supportato») e il link era già speso."""
    visti, _ = servizio
    t = caricamenti.apri("nb-1", "")
    for nome in ("file", "...", ".nascosto", ""):
        r = _carica(_richiesta(t, nome, b"x"))
        assert r.status_code == 400 and json.loads(r.body)["error"] == "nome_senza_tipo", nome
    assert visti == []
    assert _carica(_richiesta(t, "appunti.txt", b"x")).status_code == 200, "il link era rimasto buono"


def test_il_gettone_nella_query_non_vale(servizio):
    """Nella query finiva nell'access-log di questo servizio: il gateway lo manda in un'intestazione,
    e qui la query non si guarda più. Se qualcuno tornasse a mandarlo così, questa prova lo dice."""
    visti, _ = servizio
    t = caricamenti.apri("nb-1", "")
    richiesta = _richiesta("", "a.txt", b"x")
    richiesta.scope["query_string"] = urlencode({"t": t, "nome": "a.txt"}).encode()
    r = _carica(richiesta)
    assert r.status_code == 403 and json.loads(r.body)["error"] == "link_non_valido"
    assert visti == [] and caricamenti.consuma(t) == ("nb-1", ""), "e il link non è stato speso"


def test_un_nome_lungo_tiene_la_sua_estensione(servizio):
    """Dalla rilettura della #688: la pulizia taglia a 120 caratteri, e un nome lungo che finiva
    in «.pdf» passava il controllo sul nome ricevuto e arrivava a NotebookLM senza estensione."""
    visti, cartella = servizio
    lungo = "relazione-" * 13 + "finale.pdf"                       # 140 caratteri
    r = _carica(_richiesta(caricamenti.apri("nb-1", ""), lungo, b"%PDF-1"))
    assert r.status_code == 200
    nome = json.loads(r.body)["nome"]
    assert nome.endswith(".pdf") and len(nome) == 120 and visti[0][2] == nome


def test_un_nome_che_dopo_la_pulizia_non_ha_estensione_si_rifiuta_prima(servizio):
    t = caricamenti.apri("nb-1", "")
    for nome in ("..pdf", "a.è", "appunti.", "x." + "y" * 11):
        r = _carica(_richiesta(t, nome, b"x"))
        assert r.status_code == 400 and json.loads(r.body)["error"] == "nome_senza_tipo", nome
    assert caricamenti.consuma(t) == ("nb-1", ""), "il link è rimasto buono"


def test_un_tipo_che_notebooklm_non_prende_si_dice_cosi(servizio, monkeypatch):
    def rifiuta(nb, path, *, title=None, **k):
        raise core.NLMError("nlm exit 1: Error: Could not add file source: Unsupported file type: Supported types: .pdf")
    monkeypatch.setattr(core, "source_add_file", rifiuta)
    r = _carica(_richiesta(caricamenti.apri("nb-1", ""), "a.xyz", b"x"))
    assert r.status_code == 502 and json.loads(r.body)["reason"] == server.MOTIVO_CARICA_TIPO
    assert "Supported types" not in r.body.decode()


def test_la_fonte_si_aggiunge_col_lucchetto_del_notebook(servizio, monkeypatch):
    stato = []

    def guarda(nb, path, *, title=None, **k):
        stato.append(lavori.lucchetto(nb).locked())
        return "src-1"
    monkeypatch.setattr(core, "source_add_file", guarda)
    assert _carica(_richiesta(caricamenti.apri("nb-9", ""), "a.txt", b"x")).status_code == 200
    assert stato == [True]
    assert not lavori.lucchetto("nb-9").locked()


def test_il_tool_da_il_link(monkeypatch):
    monkeypatch.setattr(server, "_check_auth_or_raise", lambda: None)
    monkeypatch.setattr(core, "nb_get", lambda nb: {"id": nb, "title": "Prova"})
    monkeypatch.setenv("GATEWAY_PUBLIC_BASE", "https://vps.example.invalid")
    out = asyncio.run(server.source_upload_link("nb-1", title="T"))
    assert out["url"].startswith("https://vps.example.invalid/carica/")
    assert out["notebook"] == "Prova" and "curl -T" in out["come"]
    t = out["url"].rsplit("/", 1)[1]
    assert caricamenti.consuma(t) == ("nb-1", "T")


def test_la_domanda_del_gateway_da_gli_stessi_no_del_caricamento_e_non_spende_il_link(servizio, monkeypatch):
    """Il gateway la fa prima di leggere il corpo: un sì qui e un no al PUT vorrebbe dire far mandare 200 MB
    per niente; un link speso qui, un caricamento perso."""
    def chiedi(t, nome="a.pdf", **intestazioni):
        r = _richiesta(t, nome, b"")
        r.scope["method"] = "GET"
        r.scope["headers"] += [(k.replace("_", "-").encode(), v.encode()) for k, v in intestazioni.items()]
        return asyncio.run(server.internal_nlm_carica_si_puo(r)).status_code
    t = caricamenti.apri("nb1", "")
    assert [chiedi(t), chiedi(t)] == [200, 200]
    assert chiedi("inventato") == 403 and chiedi(t, nome="senza-tipo") == 400
    assert chiedi(t, x_carica_lunghezza=str(caricamenti.TETTO_BYTE + 1)) == 413
    monkeypatch.setitem(caricamenti._APERTI, "vecchio", ("nb1", "", 0.0))
    assert chiedi("vecchio") == 403
    assert t in caricamenti._APERTI
    monkeypatch.setattr(server, "_internal_ok", lambda r: False)
    assert chiedi(t) == 403


def test_lo_spazio_si_conta_anche_per_chi_sta_ancora_mandando(monkeypatch, tmp_path):
    """Controllato solo all'inizio, cinquanta caricamenti insieme passavano tutti lo stesso controllo."""
    libero = caricamenti.TETTO_BYTE * 2 + caricamenti.MARGINE_DISCO
    monkeypatch.setattr(caricamenti.shutil, "disk_usage", lambda p: type("D", (), {"free": libero})())

    async def go():
        via = asyncio.Event()

        async def lento():
            await via.wait()
            yield b"x"
        due = [asyncio.create_task(caricamenti.scrivi(lento(), tmp_path / f"{i}")) for i in range(2)]
        await asyncio.sleep(0.01)
        with pytest.raises(caricamenti.SenzaSpazio):
            await caricamenti.scrivi(_pezzi(b"x"), tmp_path / "terzo")
        via.set()
        await asyncio.gather(*due)
        return await caricamenti.scrivi(_pezzi(b"x"), tmp_path / "dopo")
    assert asyncio.run(go()) == 1 and caricamenti._in_arrivo == 0
