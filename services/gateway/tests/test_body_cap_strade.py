"""Le strade del tetto sul body che `test_body_cap.py` non percorre (stdlib, offline).

Nate il 30/11/2026 spezzando `BodyCapASGI.__call__` (QUA-04): un banco vecchio/nuovo
vedeva ventidue mutazioni su ventidue, le prove del repo otto. Queste coprono il resto,
e passano TUTTE dal middleware intero: valgono per il codice di prima e per quello di dopo.

Qui si guarda la TRASCRIZIONE: che cosa è uscito verso il client, che cosa ha visto
l'app, in che ordine. Un 413 giusto con due `http.response.start` è un errore di
protocollo che uno `status == 413` non vede.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import asgi_security  # noqa: E402

TETTO = 10
ALTO = 20
RISPOSTA_413 = [
    {"type": "http.response.start", "status": 413,
     "headers": [(b"content-type", b"text/plain; charset=utf-8"), (b"connection", b"close")]},
    {"type": "http.response.body", "body": b"body oltre il tetto consentito\n"},
]
RISPOSTA_APP = [
    {"type": "http.response.start", "status": 200, "headers": []},
    {"type": "http.response.body", "body": b"ok"},
]


_ULTIMA = {"letture_vere": 0}      # quante volte l'ultima corsa ha chiamato il `receive` VERO


def _pezzo(corpo, ancora: bool = False) -> dict:
    return {"type": "http.request", "body": corpo, "more_body": ancora}


def _esegui(messaggi, *, headers="ASSENTI", path: str | None = "/", tipo: str = "http",
            testarda: bool = False, risponde_prima: bool = False, prima=()):
    """Ritorna (usciti_verso_il_client, visti_dall_app, app_chiamata).

    `testarda`: un'app che dopo il primo `http.disconnect` legge ancora e poi prova
    a rispondere lo stesso: è quella che metterebbe a nudo un secondo 413 o una
    seconda risposta."""
    usciti: list[dict] = []
    visti: list[dict] = []
    chiamata = {"n": 0}
    da_mandare = list(messaggi)
    _ULTIMA["letture_vere"] = 0

    async def receive():
        _ULTIMA["letture_vere"] += 1
        return da_mandare.pop(0) if da_mandare else {"type": "http.disconnect"}

    async def send(message):
        usciti.append(message)

    async def app(scope, receive, send):
        chiamata["n"] += 1
        for m in prima:                         # messaggi che NON sono un inizio di risposta
            await send(dict(m))
        if risponde_prima:                      # inizia la risposta, POI legge il corpo
            await send(dict(RISPOSTA_APP[0]))
        giri = len(messaggi) + 2 if testarda else 99
        for _ in range(giri):
            msg = await receive()
            visti.append(msg)
            if not testarda and (msg.get("type") == "http.disconnect" or not msg.get("more_body")):
                break
        for m in RISPOSTA_APP[1 if risponde_prima else 0:]:
            await send(dict(m))

    scope: dict = {"type": tipo}
    if path is not None:
        scope["path"] = path
    if headers != "ASSENTI":
        scope["headers"] = headers
    mw = asgi_security.BodyCapASGI(app, default_max=TETTO, upload_max=ALTO)
    asyncio.run(mw(scope, receive, send))
    return usciti, visti, chiamata["n"]


def _cl(valore: bytes, chiave: bytes = b"content-length"):
    return (chiave, valore)


# ───────────────────── ciò che il client DICHIARA (Content-Length) ─────────────────────

def test_dichiarare_ESATTAMENTE_il_tetto_non_e_oltre_il_tetto():
    usciti, visti, n = _esegui([_pezzo(b"a" * TETTO)], headers=[_cl(b"10")])
    assert usciti == RISPOSTA_APP and n == 1
    assert visti == [_pezzo(b"a" * TETTO)]


def test_dichiarare_un_byte_in_piu_e_rifiutato_e_l_app_non_viene_nemmeno_chiamata():
    usciti, visti, n = _esegui([_pezzo(b"a")], headers=[_cl(b"11")])
    assert usciti == RISPOSTA_413
    assert n == 0 and visti == []


def test_il_nome_dell_intestazione_non_guarda_le_maiuscole():
    for chiave in (b"Content-Length", b"CONTENT-LENGTH"):
        usciti, _, n = _esegui([_pezzo(b"a")], headers=[_cl(b"999", chiave)])
        assert usciti == RISPOSTA_413 and n == 0, chiave


def test_un_nome_che_SOMIGLIA_a_content_length_non_lo_e():
    for chiave in (b"x-content-length", b"content-lengthx"):
        usciti, _, n = _esegui([_pezzo(b"a")], headers=[_cl(b"999", chiave)])
        assert usciti == RISPOSTA_APP and n == 1, chiave


def test_un_content_length_non_numerico_non_fa_rifiutare_sulla_parola():
    # non è un numero: non «dichiara» niente. Si passa al conteggio dei byte veri.
    for valore in (b"abc", b"", b"9.5"):
        usciti, _, n = _esegui([_pezzo(b"a")], headers=[_cl(valore)])
        assert usciti == RISPOSTA_APP and n == 1, valore


def test_ma_un_content_length_non_numerico_non_esenta_dal_conteggio():
    usciti, visti, _ = _esegui([_pezzo(b"a" * 11)], headers=[_cl(b"abc")])
    assert usciti == RISPOSTA_413
    assert visti == [{"type": "http.disconnect"}]


def test_conta_il_PRIMO_content_length_non_i_successivi():
    # il primo è onesto e piccolo, il secondo enorme: sulla dichiarazione non si rifiuta
    usciti, _, n = _esegui([_pezzo(b"a")], headers=[_cl(b"1"), _cl(b"999")])
    assert usciti == RISPOSTA_APP and n == 1
    # il primo non è un numero: non si va a cercarne un altro
    usciti, _, n = _esegui([_pezzo(b"a")], headers=[_cl(b"abc"), _cl(b"999")])
    assert usciti == RISPOSTA_APP and n == 1
    # il primo è enorme: basta lui, anche se dopo ce n'è uno piccolo
    usciti, _, n = _esegui([_pezzo(b"a")], headers=[_cl(b"999"), _cl(b"1")])
    assert usciti == RISPOSTA_413 and n == 0
    # e si trova anche se non è la prima intestazione
    usciti, _, n = _esegui([_pezzo(b"a")], headers=[(b"host", b"h"), _cl(b"999")])
    assert usciti == RISPOSTA_413 and n == 0


def test_senza_intestazioni_o_con_intestazioni_None_non_esplode():
    for headers in ("ASSENTI", None, []):
        usciti, _, n = _esegui([_pezzo(b"a")], headers=headers)
        assert usciti == RISPOSTA_APP and n == 1, headers


# ───────────────────────── i byte VERI, contati mentre arrivano ─────────────────────────

def test_mandare_ESATTAMENTE_il_tetto_passa_e_un_byte_in_piu_no():
    usciti, visti, _ = _esegui([_pezzo(b"a" * 6, True), _pezzo(b"a" * 4)])
    assert usciti == RISPOSTA_APP
    assert visti == [_pezzo(b"a" * 6, True), _pezzo(b"a" * 4)]
    usciti, visti, _ = _esegui([_pezzo(b"a" * 6, True), _pezzo(b"a" * 5)])
    assert usciti == RISPOSTA_413
    assert visti == [_pezzo(b"a" * 6, True), {"type": "http.disconnect"}]


def test_la_risposta_413_e_UNA_sola_anche_se_l_app_continua_a_leggere():
    usciti, visti, _ = _esegui(
        [_pezzo(b"a" * 6, True), _pezzo(b"a" * 5, True), _pezzo(b"a" * 30, True), _pezzo(b"z")],
        testarda=True)
    # un solo inizio di risposta, quello del 413: né un secondo 413 né il 200 dell'app
    assert usciti == RISPOSTA_413
    # da quando il tetto è passato l'app vede solo «il client se n'è andato»
    assert visti[0] == _pezzo(b"a" * 6, True)
    assert all(m == {"type": "http.disconnect"} for m in visti[1:]) and len(visti) > 2


def test_se_l_app_ha_gia_iniziato_a_rispondere_il_413_non_esce_piu():
    """Fino al 30/11/2026 usciva lo stesso, come SECONDO inizio di risposta: un errore di
    protocollo. Ciò che protegge resta: la lettura si ferma col disconnect."""
    for testarda in (False, True):
        usciti, visti, _ = _esegui([_pezzo(b"a" * 6, True), _pezzo(b"a" * 5, True), _pezzo(b"z")],
                                   risponde_prima=True, testarda=testarda)
        inizi = [m for m in usciti if m["type"] == "http.response.start"]
        assert len(inizi) == 1 and inizi[0]["status"] == 200, (testarda, usciti)
        assert usciti == RISPOSTA_APP          # la risposta dell'app, intera: è sua, e la finisce
        assert visti[0] == _pezzo(b"a" * 6, True)
        assert all(m == {"type": "http.disconnect"} for m in visti[1:]) and len(visti) >= 2


def test_solo_un_INIZIO_di_risposta_toglie_il_413_non_un_messaggio_qualunque():
    # un suggerimento anticipato (estensione ASGI) non è una risposta iniziata: il 413 si può ancora dire
    suggerimento = {"type": "http.response.early_hint", "links": []}
    usciti, _, _ = _esegui([_pezzo(b"a" * 11)], prima=(suggerimento,))
    assert usciti == [suggerimento, *RISPOSTA_413]


def test_un_app_che_risponde_prima_e_resta_sotto_il_tetto_non_cambia():
    usciti, visti, _ = _esegui([_pezzo(b"a" * 6, True), _pezzo(b"a" * 4)], risponde_prima=True)
    assert usciti == RISPOSTA_APP
    assert visti == [_pezzo(b"a" * 6, True), _pezzo(b"a" * 4)]


def test_il_dichiarato_oltre_il_tetto_si_rifiuta_prima_che_l_app_possa_iniziare():
    usciti, _, n = _esegui([_pezzo(b"a")], headers=[_cl(b"11")], risponde_prima=True)
    assert usciti == RISPOSTA_413 and n == 0


def test_un_corpo_None_o_assente_vale_zero_byte():
    for msg in ({"type": "http.request", "body": None, "more_body": False},
                {"type": "http.request", "more_body": False}):
        usciti, visti, _ = _esegui([msg])
        assert usciti == RISPOSTA_APP and visti == [msg]


def test_si_contano_solo_i_messaggi_http_request():
    # un messaggio di un altro tipo, anche con un «body» enorme, non è corpo della richiesta
    altro = {"type": "altro", "body": b"a" * 99, "more_body": True}
    usciti, visti, _ = _esegui([_pezzo(b"a" * 3, True), altro, _pezzo(b"a" * 7)])
    assert usciti == RISPOSTA_APP
    assert visti == [_pezzo(b"a" * 3, True), altro, _pezzo(b"a" * 7)]


def test_il_disconnect_vero_del_client_arriva_all_app_cosi_com_e():
    usciti, visti, _ = _esegui([{"type": "http.disconnect"}])
    assert visti == [{"type": "http.disconnect"}]
    assert usciti == RISPOSTA_APP          # nessun 413: non è stato passato nessun tetto


# ───────────────────────────── quale tetto, e per chi ─────────────────────────────

def test_il_tetto_alto_vale_solo_sui_path_di_upload():
    quindici = [_pezzo(b"a" * 15)]
    assert _esegui(quindici, path="/admin/archive/x")[0] == RISPOSTA_APP
    assert _esegui(quindici, path="/")[0] == RISPOSTA_413
    assert _esegui([_pezzo(b"a")], path="/carica/t", headers=[_cl(b"20")])[0] == RISPOSTA_APP
    assert _esegui([_pezzo(b"a")], path="/carica/t", headers=[_cl(b"21")])[0] == RISPOSTA_413


def test_uno_scope_senza_path_prende_il_tetto_basso_e_non_esplode():
    assert _esegui([_pezzo(b"a" * 10)], path=None)[0] == RISPOSTA_APP
    assert _esegui([_pezzo(b"a" * 11)], path=None)[0] == RISPOSTA_413


def test_cio_che_non_e_http_passa_intatto_qualunque_cosa_porti():
    # nemmeno un Content-Length enorme o un «body» oltre il tetto: non è una richiesta http
    for tipo in ("websocket", "lifespan"):
        grosso = _pezzo(b"a" * 99)
        usciti, visti, n = _esegui([grosso], tipo=tipo, headers=[_cl(b"999")])
        assert n == 1 and visti == [grosso] and usciti == RISPOSTA_APP, tipo


# ───────────── passato il tetto: il corpo non si legge più, e il fatto si scrive ─────────────

def test_passato_il_tetto_il_receive_vero_non_viene_piu_chiamato():
    """Un'app che non smette al primo disconnect non deve poter far arrivare il resto del corpo."""
    quattro = [_pezzo(b"a" * 6, True), _pezzo(b"a" * 5, True), _pezzo(b"a" * 30, True), _pezzo(b"z")]
    for risponde_prima in (False, True):
        _, visti, _ = _esegui(quattro, testarda=True, risponde_prima=risponde_prima)
        assert len(visti) == len(quattro) + 2          # l'app ha insistito sei volte…
        assert _ULTIMA["letture_vere"] == 2, risponde_prima   # …ma il corpo è stato letto fino al pezzo che passa il tetto


def test_sotto_il_tetto_il_receive_vero_si_chiama_quanto_l_app():
    _esegui([_pezzo(b"a" * 6, True), _pezzo(b"a" * 4)])
    assert _ULTIMA["letture_vere"] == 2


_SEGRETO_FINTO = "Zx9" + "Qw7" * 8                      # ciò che NON deve finire nel log


def _righe_del_tetto(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "gateway.tetto"]


def test_il_superamento_si_scrive_nel_log_una_volta_e_senza_il_percorso(caplog):
    caplog.set_level("WARNING", logger="gateway.tetto")
    percorso = f"/{_SEGRETO_FINTO}/archive/mcp"
    casi = [
        (dict(headers=[_cl(b"11")]), "dichiarati dal Content-Length, risposto 413 senza leggere"),
        (dict(testarda=True), "contati mentre arrivavano, risposto 413"),
        (dict(testarda=True, risponde_prima=True), "l'app aveva già iniziato a rispondere, niente 413"),
    ]
    for opzioni, atteso in casi:
        caplog.clear()
        _esegui([_pezzo(b"a" * 6, True), _pezzo(b"segretissimo", True), _pezzo(b"z")], path=percorso, **opzioni)
        righe = _righe_del_tetto(caplog)
        assert len(righe) == 1, (atteso, righe)             # una per richiesta, anche con l'app testarda
        assert atteso in righe[0] and "tetto di 10 byte (percorso ordinario)" in righe[0]
        assert _SEGRETO_FINTO not in righe[0] and "archive" not in righe[0]
        assert "segretissimo" not in righe[0]


def test_il_log_dice_quando_il_tetto_era_quello_degli_upload(caplog):
    caplog.set_level("WARNING", logger="gateway.tetto")
    _esegui([_pezzo(b"a" * 21)], path="/carica/" + _SEGRETO_FINTO)
    (riga,) = _righe_del_tetto(caplog)
    assert "tetto di 20 byte (percorso di upload)" in riga and _SEGRETO_FINTO not in riga


def test_sotto_il_tetto_il_log_tace(caplog):
    caplog.set_level("DEBUG", logger="gateway.tetto")
    _esegui([_pezzo(b"a" * 10)], headers=[_cl(b"10")])
    _esegui([_pezzo(b"a")], tipo="websocket", headers=[_cl(b"999")])
    assert _righe_del_tetto(caplog) == []
