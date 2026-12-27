"""Il login del pannello: il blocco conta per rete e la password si verifica fuori dal ciclo (20/12/2026).

Da dove nasce: la prima campagna di ricerca alla cieca ha trovato due cose nello stesso punto. Il blocco
dopo cinque tentativi sbagliati contava l'indirizzo esatto, e con IPv6 chi ha un /64 cambia indirizzo a
ogni tentativo: il blocco non scattava mai (i limiti degli altri endpoint contano già per /64,
`ratelimit.chiave`). E la verifica bcrypt, che costa decine di millisecondi, girava dentro il ciclo
asincrono: con l'email giusta, una raffica di tentativi fermava tutto il gateway.

Che cosa tengono ferme queste prove, chiamando il gestore vero:
  · cinque errori da cinque indirizzi della stessa /64 bloccano il sesto indirizzo di quella rete;
  · gli IPv4 restano contati uno per uno, e un'altra /64 non è toccata;
  · mentre una verifica lenta è in corso, il ciclo continua a servire altro.
"""
from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from app import admin, jwt_helpers
from app import settings as settings_mod

EMAIL = "proprietario@example.invalid"


@pytest.fixture(autouse=True)
def banco(monkeypatch, tmp_path):
    monkeypatch.setenv("OAUTH_ALLOWED_EMAILS", EMAIL)
    monkeypatch.setenv("OAUTH_SIGNING_SECRET", "firma-finta-" * 4)
    monkeypatch.setenv("GATEWAY_PUBLIC_BASE", "https://gateway.example.invalid")
    monkeypatch.setenv("AUDIT_LOG_PATH", str(tmp_path / "audit.jsonl"))
    settings_mod.get_settings.cache_clear()
    monkeypatch.setattr(admin, "_LOGIN_FAILS", {})
    monkeypatch.setattr(admin, "_LOGIN_LOCK", {})
    monkeypatch.setattr(admin, "audit", lambda e: None)
    # ogni asyncio.run crea un ciclo nuovo, e un semaforo che ha avuto attese resta legato al suo
    # (in produzione il ciclo è uno solo): per ogni prova un semaforo e contatori freschi
    monkeypatch.setattr(admin, "_BCRYPT_POSTI", asyncio.Semaphore(2))
    monkeypatch.setattr(admin, "_BCRYPT_POSTO_NOTO", asyncio.Semaphore(1))
    monkeypatch.setattr(admin, "_login_dentro", {})
    monkeypatch.setattr(admin, "_bcrypt_attese", 0)
    monkeypatch.setattr(admin, "_IN_VOLO", {})

    async def niente(_s):
        return None
    monkeypatch.setattr(admin.asyncio, "sleep", niente)
    yield
    settings_mod.get_settings.cache_clear()


def _richiesta(ip: str, email: str = EMAIL, password: str = "sbagliata", cookie: str = ""):
    async def form():
        return {"email": email, "password": password, "next": "/admin/"}
    return SimpleNamespace(method="POST", form=form, client=SimpleNamespace(host=ip), headers={},
                           cookies={admin.BROWSER_COOKIE: cookie} if cookie else {})


def _bloccato(ip: str) -> bool:
    r = asyncio.run(admin.login(_richiesta(ip)))
    return b"Troppi tentativi" in r.body


def test_cinque_errori_dalla_stessa_rete_ipv6_bloccano_gli_altri_indirizzi_di_quella_rete(monkeypatch):
    monkeypatch.setattr(admin, "verify_admin_password", lambda p: False)
    for i in range(1, admin._LOGIN_MAX + 1):
        assert not _bloccato(f"2001:db8:1:2::{i:x}")
    assert _bloccato("2001:db8:1:2::ffff"), "un indirizzo nuovo della stessa /64 non deve ripartire da zero"
    assert not _bloccato("2001:db8:1:3::1"), "un'altra /64 non c'entra"


def test_gli_ipv4_restano_contati_uno_per_uno(monkeypatch):
    monkeypatch.setattr(admin, "verify_admin_password", lambda p: False)
    for _ in range(admin._LOGIN_MAX):
        _bloccato("192.0.2.10")
    assert _bloccato("192.0.2.10")
    assert not _bloccato("192.0.2.11")


def test_mentre_bcrypt_verifica_il_ciclo_serve_altro(monkeypatch):
    def lenta(_p):
        time.sleep(0.4)            # come bcrypt: CPU, sincrona
        return False
    chiamate = []
    monkeypatch.setattr(admin, "verify_admin_password", lambda p: chiamate.append(p) or lenta(p))

    async def prova() -> float:
        battiti: list[float] = []

        async def battito():
            fine = time.monotonic() + 0.6
            while time.monotonic() < fine:
                battiti.append(time.monotonic())
                await _SLEEP_VERO(0.02)

        async def login_dopo():
            await _SLEEP_VERO(0.1)          # il battito è già partito
            await admin.login(_richiesta("192.0.2.20"))
        await asyncio.gather(battito(), login_dopo())
        return max(b - a for a, b in zip(battiti, battiti[1:]))
    pausa = asyncio.run(prova())
    assert chiamate == ["sbagliata"], "la verifica non è stata chiamata: la prova non misurerebbe niente"
    assert pausa < 0.2, f"il ciclo è rimasto fermo {pausa:.2f} s durante la verifica: bcrypt gira dentro il ciclo"


# il banco sostituisce `asyncio.sleep` (le pause anti brute-force del login): il battito usa quello vero,
# preso qui all'import, prima del banco
_SLEEP_VERO = asyncio.sleep


# ───── la corsa sul blocco (rilettura di Sagoma, 20/12/2026) ─────
# Con bcrypt fuori dal ciclo, il controllo del blocco e il conto dell'errore non sono più uno di
# seguito all'altro: venti tentativi in parallelo passavano tutti il controllo mentre i primi
# aspettavano il posto, e facevano venti verifiche invece di cinque.

def _lenta_che_conta(monkeypatch, chiamate: list, durata: float = 0.1):
    def lenta(p):
        chiamate.append(p)
        time.sleep(durata)
        return False
    monkeypatch.setattr(admin, "verify_admin_password", lenta)


def test_venti_tentativi_paralleli_dalla_stessa_rete_non_fanno_venti_verifiche(monkeypatch):
    chiamate: list = []
    _lenta_che_conta(monkeypatch, chiamate)

    async def raffica():
        return await asyncio.gather(*(admin.login(_richiesta(f"2001:db8:9:9::{i + 1:x}")) for i in range(20)))
    stati = [r.status_code for r in asyncio.run(raffica())]
    # dal 26/12/2026 una sorgente ha due posti: le altre diciotto si rifiutano senza guardare la password
    assert stati.count(503) == 20 - admin._LOGIN_POSTI_PER_SORGENTE == 20 - len(chiamate)
    for _ in range(3):
        asyncio.run(raffica())
    assert len(chiamate) <= admin._LOGIN_MAX, f"{len(chiamate)} verifiche per una rete sola: il blocco si aggira in parallelo"
    assert admin._login_lock_remaining(admin.ratelimit.chiave("2001:db8:9:9::1")) > 0


def test_la_coda_delle_verifiche_ha_un_tetto(monkeypatch):
    chiamate: list = []
    _lenta_che_conta(monkeypatch, chiamate, durata=0.2)

    async def raffica():
        return await asyncio.gather(*(admin.login(_richiesta(f"192.0.2.{i + 1}")) for i in range(30)))
    risposte = asyncio.run(raffica())
    occupato = [r for r in risposte if r.status_code == 503]
    assert occupato, "trenta verifiche in coda da trenta indirizzi: nessun tetto alle attese"
    assert len(chiamate) <= admin._BCRYPT_ATTESE_MAX
    assert all(b"bcrypt" not in r.body for r in risposte)


def test_un_tentativo_in_coda_non_verifica_se_intanto_la_sua_sorgente_e_stata_bloccata(monkeypatch):
    """Il blocco si riguarda dopo aver preso il posto: mentre un tentativo aspetta, un altro della stessa
    sorgente può averla bloccata."""
    chiamate: list = []
    _lenta_che_conta(monkeypatch, chiamate, durata=0.3)

    async def scena():
        occupanti = [asyncio.ensure_future(admin.login(_richiesta(f"198.51.100.{i}", password=f"occupa{i}")))
                     for i in (1, 2)]
        await _SLEEP_VERO(0.05)                         # i due posti sono presi
        in_coda = asyncio.ensure_future(admin.login(_richiesta("192.0.2.77", password="in-coda")))
        await _SLEEP_VERO(0.05)                         # aspetta il posto
        admin._LOGIN_LOCK[admin.ratelimit.chiave("192.0.2.77")] = time.time() + 60    # intanto la sua sorgente si blocca
        await asyncio.gather(in_coda, *occupanti)
    asyncio.run(scena())
    assert "in-coda" not in chiamate, "un tentativo di una sorgente bloccata mentre aspettava ha verificato la password"


# ── dal 26/12/2026: chi arriva senza credenziali non occupa il gateway, e il tempo non dice l'email ──────

@pytest.fixture
def tempo_vero(monkeypatch):
    monkeypatch.setattr(admin.asyncio, "sleep", _SLEEP_VERO)
    monkeypatch.setattr(admin, "_LOGIN_RIFIUTO_DOPO_S", 0.4)


def _quanto(**k) -> float:
    a = time.monotonic()
    asyncio.run(admin.login(_richiesta(**k)))
    return time.monotonic() - a


@pytest.mark.parametrize("email", [EMAIL, "altro@example.invalid", ""])
def test_con_qualunque_email_si_fa_lo_stesso_lavoro(monkeypatch, tempo_vero, email):
    """bcrypt girava solo con l'email giusta: il rifiuto arrivava dopo il doppio del tempo, e la rivelava. Non si misura
    il tempo, che sotto raffica dipende dalla coda: si contano le verifiche e si guarda chi viene bloccato."""
    chiamate: list = []
    _lenta_che_conta(monkeypatch, chiamate, durata=0.05)

    async def raffica(n):
        return await asyncio.gather(*(admin.login(_richiesta("192.0.2.1", email=email)) for _ in range(n)))
    for _ in range(2):
        asyncio.run(raffica(2))
    quinto_e_sesto = asyncio.run(raffica(2))
    assert len(chiamate) == admin._LOGIN_MAX
    assert sorted(b"Troppi tentativi" in r.body for r in quinto_e_sesto) == [False, True]


def test_la_password_giusta_con_un_altra_email_non_entra(monkeypatch):
    monkeypatch.setattr(admin, "verify_admin_password", lambda p: True)
    r = asyncio.run(admin.login(_richiesta("192.0.2.1", email="altro@example.invalid")))
    assert b"Email o password errati" in r.body and not r.headers.get("set-cookie")
    assert admin._errori_recenti(admin.ratelimit.chiave("192.0.2.1")) == 1


def test_una_sorgente_gia_bloccata_riceve_risposta_subito(tempo_vero):
    """Tenerla ad aspettare le regalava una connessione aperta a richiesta, e quelle sono cento per tutti."""
    for _ in range(admin._LOGIN_MAX):
        asyncio.run(admin.login(_richiesta("192.0.2.9", email="altro@example.invalid")))
    for email in (EMAIL, "altro@example.invalid"):
        assert _quanto(ip="192.0.2.9", email=email) < 0.2


def test_i_posti_al_login_sono_pochi_per_tutti_e_meno_per_uno(tempo_vero):
    async def raffica():
        return await asyncio.gather(*(admin.login(_richiesta(f"203.0.113.{i // 4}", email="altro@example.invalid"))
                                      for i in range(80)))
    stati = [r.status_code for r in asyncio.run(raffica())]
    assert stati.count(200) == admin._LOGIN_POSTI and stati.count(503) == 80 - admin._LOGIN_POSTI
    assert admin._login_dentro == {}, "un posto non liberato è un posto perso fino al riavvio"


def test_il_rifiuto_per_posti_finiti_non_dice_l_email(monkeypatch, tempo_vero):
    monkeypatch.setattr(admin, "_login_dentro", {"altri": admin._LOGIN_POSTI})
    r = [asyncio.run(admin.login(_richiesta("192.0.2.3", email=e))) for e in (EMAIL, "altro@example.invalid")]
    assert [x.status_code for x in r] == [503, 503] and r[0].body == r[1].body


# ── il browser che è già entrato una volta ───────────────────────────────────

def _entra(monkeypatch, **k):
    monkeypatch.setattr(admin, "verify_admin_password", lambda p: p == "giusta")
    monkeypatch.setattr("app.accesso.accesa", lambda: False)
    return asyncio.run(admin.login(_richiesta(**{"ip": "192.0.2.50", "password": "giusta", **k})))


def _cookie_del_browser(risposta) -> str:
    riga = next(v.decode() for k, v in risposta.raw_headers if k == b"set-cookie" and v.startswith(admin.BROWSER_COOKIE.encode()))
    assert "HttpOnly" in riga and "Path=/admin/login" in riga and "samesite=strict" in riga.lower() and "Secure" in riga
    return riga.split("=", 1)[1].split(";")[0]


def test_chi_e_gia_entrato_entra_anche_coi_posti_pieni_e_la_sua_rete_bloccata(monkeypatch):
    """Misurato col gateway vero: quattordici connessioni da indirizzi nuovi, e il proprietario restava fuori."""
    cookie = _cookie_del_browser(_entra(monkeypatch))
    monkeypatch.setattr(admin, "_login_dentro", {f"altri{i}": 2 for i in range(5)})
    monkeypatch.setattr(admin, "_bcrypt_attese", admin._BCRYPT_ATTESE_MAX)
    admin._LOGIN_LOCK[admin.ratelimit.chiave("192.0.2.50")] = time.time() + 600
    assert _entra(monkeypatch).status_code != 302
    assert _entra(monkeypatch, cookie=cookie).status_code == 302


def test_quel_cookie_da_solo_non_apre_niente_e_ha_il_suo_conto(monkeypatch):
    cookie = _cookie_del_browser(_entra(monkeypatch))
    for _ in range(admin._LOGIN_MAX):
        assert b"Email o password errati" in _entra(monkeypatch, cookie=cookie, password="no").body
    assert b"Troppi tentativi" in _entra(monkeypatch, cookie=cookie).body, "anche con la giusta: quel browser è bloccato"
    assert _entra(monkeypatch).status_code == 302, "e dalla sua rete, senza cookie, no"


def _firmato(**k) -> str:
    return jwt_helpers.issue(**{"typ": "browser", "sub": EMAIL, "aud": "browser", "ttl": 60,
                                "extra": {"pw": admin._impronta_password()}, **k})


@pytest.mark.parametrize("caso", ["inventato", "sessione", "un altro proprietario", "scaduto"])
def test_un_cookie_che_non_e_quello_non_da_un_posto_riservato(caso):
    cookie = {"inventato": lambda: "a.b.c", "sessione": lambda: _firmato(typ="admin", aud="admin"),
              "un altro proprietario": lambda: _firmato(sub="altro@example.invalid"),
              "scaduto": lambda: _firmato(ttl=-5)}[caso]()
    assert admin._browser_noto(_richiesta("192.0.2.1", cookie=cookie)) == ""
    assert admin._browser_noto(_richiesta("192.0.2.1", cookie=_firmato())) != ""


@pytest.mark.parametrize("caso", ["password cambiata", "sessioni chiuse"])
def test_un_browser_noto_cade_con_la_password_e_con_le_sessioni(monkeypatch, caso):
    """Chi era entrato con la password rubata, cioè il motivo per cui la si cambia, restava conosciuto sei mesi."""
    cookie = _cookie_del_browser(_entra(monkeypatch))
    assert admin._browser_noto(_richiesta("192.0.2.1", cookie=cookie))
    if caso == "password cambiata":
        monkeypatch.setattr(admin, "_impronta_password", lambda: "un'altra")
    else:
        monkeypatch.setattr(admin, "_revocations", lambda: SimpleNamespace(prima_della_soglia=lambda iat: True))
    assert admin._browser_noto(_richiesta("192.0.2.1", cookie=cookie)) == ""


def test_un_browser_noto_da_solo_non_chiude_fuori_l_altro():
    with admin._posto_al_login("browser:ladro") as uno, admin._posto_al_login("browser:ladro") as due, \
            admin._posto_al_login("browser:padrone") as mio:
        assert (uno, due, mio) == (True, False, True)


def test_i_posti_riservati_sono_due_e_non_tolgono_i_dieci(monkeypatch):
    with admin._posto_al_login("browser:a") as a, admin._posto_al_login("browser:b") as b, \
            admin._posto_al_login("browser:c") as c, admin._posto_al_login("192.0.2.1") as d:
        assert (a, b, c, d) == (True, True, False, True)


def test_un_token_csrf_vale_nella_sua_sessione_e_non_in_un_altra(monkeypatch):
    """Diceva solo di chi è: uno preso da una sessione chiusa valeva ancora nella successiva, per otto ore."""
    monkeypatch.setattr(admin, "_revocations", lambda: SimpleNamespace(is_revoked=lambda j: False, prima_della_soglia=lambda i: False))

    def sessione() -> SimpleNamespace:
        tok = jwt_helpers.issue(typ="admin", sub=EMAIL, aud="admin", ttl=60, extra={"pw": admin._impronta_password()})
        return SimpleNamespace(cookies={admin.ADMIN_COOKIE: tok})
    una, altra = sessione(), sessione()
    assert admin.verify_admin_cookie(una) == EMAIL
    modulo = {"csrf": admin._csrf_token(EMAIL)}
    assert admin._verify_csrf(modulo, EMAIL)
    assert admin.verify_admin_cookie(altra) == EMAIL and not admin._verify_csrf(modulo, EMAIL)
    assert admin.verify_admin_cookie(una) == EMAIL and admin._verify_csrf(modulo, EMAIL)
    assert not admin._verify_csrf({"csrf": jwt_helpers.issue(typ="csrf", sub=EMAIL, aud="csrf", ttl=60)}, EMAIL)
