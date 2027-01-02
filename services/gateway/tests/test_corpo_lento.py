"""Un corpo che non arriva non tiene occupato il gateway (24/12/2026). Stdlib: il middleware vero, con un
client e un'app finti. Col server vero: tests_runtime/test_corpo_lento_col_server.py."""
from __future__ import annotations

import asyncio
import time
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import asgi_security as a  # noqa: E402

MAI = object()


@pytest.fixture(autouse=True)
def tempi_corti(monkeypatch):
    for k, v in {"CORPO_ENTRO_S": 0.25, "CORPO_FERMO_S": 0.2, "_SUBITO_S": 0.02, "_RESTO_S": 0.1,
                 "LENTE_MAX": 5, "LENTE_PER_SORGENTE": 2}.items():
        monkeypatch.setattr(a, k, v)
    monkeypatch.setattr(a, "_lente", {})
    monkeypatch.setattr(a, "_avviso", a._Avviso())


async def _app_che_legge(scope, receive, send):
    corpo = b""
    while True:
        m = await receive()
        if m["type"] == "http.disconnect":
            raise RuntimeError("ClientDisconnect")
        corpo += m.get("body", b"")
        if not m.get("more_body"):
            break
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": corpo})


def _richiesta(path="/token", pezzi=(), app=_app_che_legge, ip="203.0.113.7", lungo=b"100", altre=()):
    """`pezzi`: (attesa, corpo, more_body), oppure MAI. Torna la corsa e ciò che il client riceve."""
    coda, uscita = list(pezzi), []

    async def receive():
        p = coda.pop(0) if coda else MAI
        if p is MAI:
            await asyncio.Event().wait()
        await asyncio.sleep(p[0])
        return {"type": "http.request", "body": p[1], "more_body": p[2]}

    async def send(m):
        uscita.append(m)
    scope = {"type": "http", "path": path, "client": (ip, 1), "headers": [(b"content-length", lungo), *altre]}
    return a.BodyCapASGI(app)(scope, receive, send), uscita


def _stato(uscita):
    return uscita[0]["status"] if uscita else None


def _chiude(uscita):
    return (b"connection", b"close") in uscita[0]["headers"]


def _corri(corsa):
    asyncio.run(asyncio.wait_for(corsa, 3))


@pytest.mark.parametrize("pezzi", [
    [MAI], [(0, b"a", True), MAI], [(0.03, b"a", True)] * 50])       # fermo, iniziato e fermo, a gocce
def test_senza_credenziali_il_corpo_ha_una_scadenza(pezzi):
    corsa, uscita = _richiesta(pezzi=pezzi)
    _corri(corsa)
    assert _stato(uscita) == 408 and _chiude(uscita) and a._lente == {}


def test_un_corpo_intero_passa_e_non_chiude_niente():
    corsa, uscita = _richiesta(pezzi=[(0, b"uno", True), (0.05, b"due", False)])
    _corri(corsa)
    assert _stato(uscita) == 200 and uscita[1]["body"] == b"unodue" and not _chiude(uscita) and a._lente == {}


@pytest.mark.parametrize("path", ["/admin/archive", "/admin/nlm", "/carica/x/f.zip"])
def test_un_caricamento_puo_durare_quanto_vuole_ma_non_fermarsi(path):
    lento = [(0.1, b"x", True)] * 6 + [(0.1, b"x", False)]              # 0,7 s: tre volte la scadenza degli altri
    corsa, uscita = _richiesta(path, pezzi=lento)
    _corri(corsa)
    assert _stato(uscita) == 200 and uscita[1]["body"] == b"x" * 7
    corsa, uscita = _richiesta(path, pezzi=[(0, b"x", True), MAI])
    _corri(corsa)
    assert _stato(uscita) == 408


def test_le_strade_e_le_loro_regole():
    for p in ("/token", "/register", "/authorize", "/app/auth", "/app/api/ask", "/admin/login", "/admin/login/entra"):
        assert a.tempi_del_corpo(p) == (a.CORPO_ENTRO_S, None), p
    for p in ("/admin/nlm", "/admin/archive", "/admin/setup", "/carica/t"):
        assert a.tempi_del_corpo(p) == (None, a.CORPO_FERMO_S), p
    for p in ("/segreto/archive/mcp", "/health", "/tokenfinto", "/applicazione/x"):
        assert a.tempi_del_corpo(p) == (None, None), p


def test_dopo_il_corpo_si_puo_aspettare_a_lungo_la_fine_della_connessione():
    """Le risposte lunghe (lo streaming di un connettore) aspettano `disconnect` con lo stesso receive: se la
    scadenza valesse anche lì, ogni flusso morirebbe dopo quindici secondi."""
    async def flusso(scope, receive, send):
        await receive()
        attesa = asyncio.ensure_future(receive())
        done, _ = await asyncio.wait({attesa}, timeout=0.6)
        attesa.cancel()
        await send({"type": "http.response.start", "status": 500 if done else 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})
    corsa, uscita = _richiesta("/app/api/ask", pezzi=[(0, b"tutto", False), MAI], app=flusso)
    _corri(corsa)
    assert _stato(uscita) == 200 and not _chiude(uscita)


def test_i_posti_sono_pochi_per_sorgente_e_in_tutto_e_tornano():
    async def giro():
        corse = [_richiesta(pezzi=[(0, b"a", True), MAI], ip=ip) for ip in
                 ["203.0.113.1"] * 4 + ["2001:db8::1", "2001:db8::2", "2001:db8::3"] + ["198.51.100.1", "198.51.100.2"]]
        tutte = asyncio.gather(*(c for c, _ in corse))
        await asyncio.sleep(0.1)
        durante = dict(a._lente)
        buona, ok = _richiesta(pezzi=[(0, b"grant", False)], ip="203.0.113.1")
        await buona                                     # chi manda il corpo subito non chiede un posto
        await tutte
        return [_stato(u) for _, u in corse], durante, _stato(ok), [u for _, u in corse]
    stati, durante, ok, uscite = asyncio.run(asyncio.wait_for(giro(), 5))
    assert durante == {"203.0.113.1": 2, "2001:db8::/64": 2, "198.51.100.1": 1}     # cinque in tutto
    assert all((b"retry-after", b"15") in u[0]["headers"] for u in uscite if _stato(u) == 503)
    assert sorted(stati) == [408] * 5 + [503] * 4 and ok == 200 and a._lente == {}


async def _rifiuta(scope, receive, send):
    await send({"type": "http.response.start", "status": 401, "headers": [(b"connection", b"keep-alive")]})
    await send({"type": "http.response.body", "body": b""})


def test_chi_risponde_senza_leggere_chiude_solo_se_il_corpo_non_e_arrivato():
    corsa, uscita = _richiesta("/segreto/archive/mcp", pezzi=[(0, b"{}", False)], app=_rifiuta)
    _corri(corsa)                                       # il 401 che ricollega un connettore: la connessione resta
    assert _stato(uscita) == 401 and not _chiude(uscita)
    corsa, uscita = _richiesta("/segreto/archive/mcp", pezzi=[(0, b"{", True), MAI], app=_rifiuta)
    _corri(corsa)
    assert _chiude(uscita) and [k for k, _ in uscita[0]["headers"]].count(b"connection") == 1


def test_aspettare_la_fine_di_un_corpo_chiede_un_posto_e_ha_una_scadenza_fissa():
    """Un 404 a cui il corpo non finisce mai di arrivare: la risposta parte subito, poi si butta il resto per
    poco. A gocce fitte non sposta la scadenza, e a posti finiti non si aspetta."""
    async def giro():
        gocce = [(0.01, b"x", True)] * 200                      # due secondi di gocce
        corse = [_richiesta("/inventato", pezzi=gocce, app=_rifiuta) for _ in range(4)]
        tutte = asyncio.gather(*(c for c, _ in corse))
        # si guarda a ogni giro del ciclo, non a un istante: a 35 ms esatti, su un PC carico, si arrivava tardi
        posti, da = [0], time.monotonic()
        while not tutte.done():
            posti.append(a._lente.get("203.0.113.7", 0))
            await asyncio.sleep(0)
        return max(posti), time.monotonic() - da, [_chiude(u) for _, u in corse]
    posti, durata, chiuse = asyncio.run(giro())
    assert posti == 2 and all(chiuse) and a._lente == {}
    assert durata < 1.5, "le gocce durano due secondi: la scadenza le deve fermare prima"


def test_la_risposta_parte_prima_di_buttare_il_resto_e_finisce_dopo():
    async def giro():
        corsa, uscita = _richiesta("/admin/archive", pezzi=[(0.03, b"x" * 9, True)] * 50, app=_rifiuta)
        t = asyncio.ensure_future(corsa)
        await asyncio.sleep(0.05)
        prima = [m.get("more_body") for m in uscita]
        await asyncio.wait_for(t, 2)
        return prima, [m.get("more_body", False) for m in uscita]
    prima, dopo = asyncio.run(giro())
    assert prima == [None, True] and dopo == [False, True, False]


def test_chi_aspetta_il_via_non_viene_invitato_a_mandare():
    letto = []                          # uvicorn manda «100 Continue» a chi legge prima della risposta

    async def spia(scope, receive, send):
        async def r():
            letto.append(len(uscita))
            return await receive()
        await a.BodyCapASGI(_rifiuta)(scope, r, send)
    uscita = []

    async def send(m):
        uscita.append(m)

    async def mai():
        await asyncio.Event().wait()
    scope = {"type": "http", "path": "/carica/x", "client": ("203.0.113.7", 1),
             "headers": [(b"content-length", b"9000"), (b"Expect", b"100-continue")]}
    _corri(spia(scope, mai, send))
    assert 0 not in letto and _chiude(uscita)


def test_una_sorgente_ha_un_conto_solo():
    def di(ip):
        return a._sorgente({"client": (ip, 1)})
    assert di("::ffff:203.0.113.7") == di("203.0.113.7") == "203.0.113.7"
    assert di("2001:db8::1") == di("2001:db8::ffff") != di("2001:db8:0:1::1")


def test_cio_che_si_e_letto_aspettando_arriva_comunque_all_app():
    async def risponde_e_poi_legge(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        m = [await receive(), await receive()]
        await send({"type": "http.response.body", "body": b"".join(x["body"] for x in m)})
    corsa, uscita = _richiesta(pezzi=[(0, b"uno", True), (0, b"due", False)], app=risponde_e_poi_legge)
    _corri(corsa)
    assert uscita[1]["body"] == b"unodue"


def test_un_guasto_dell_app_resta_un_guasto():
    async def rotta(scope, receive, send):
        raise ValueError("vero")
    corsa, _ = _richiesta(pezzi=[(0, b"", False)], app=rotta)
    with pytest.raises(ValueError):
        _corri(corsa)


def test_il_registro_dice_quante_ma_una_riga_al_minuto(caplog):
    async def giro():
        await asyncio.gather(*(_richiesta(pezzi=[MAI])[0] for _ in range(8)))
    asyncio.run(asyncio.wait_for(giro(), 5))
    assert len([r for r in caplog.records if "corpo lento" in r.getMessage()]) == 1 and a._avviso.quante == 7
