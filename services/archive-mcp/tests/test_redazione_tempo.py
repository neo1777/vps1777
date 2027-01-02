"""La redazione legge ogni carattere un numero fisso di volte, e maschera ciò che mascheravano le espressioni.

Il testo dell'archivio lo sceglie anche chi non è il proprietario: una pagina incollata in una chat, un messaggio di un
gruppo. Due domande. Su un testo ostile e lungo il tempo resta quello di una lettura? E su testi a caso, il
cercatore trova esattamente ciò che trova l'espressione nuda, che resta la definizione?
"""
from __future__ import annotations

import random
import re
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import redazione as r  # noqa: E402

# il testo di oggi delle espressioni che `redazione` non applica più nude: la definizione, scritta una seconda volta
CREDENZIALI = re.compile("|".join((r._CHIAVE_INTERA.pattern, r._PREFISSI.pattern, r._JWT.pattern)), re.S)
COPPIE = {
    "credenziali": (CREDENZIALI, r._trova_credenziali),
    "assegnazioni": (r.ASSEGNAZIONE, r._trova_assegnazioni),
    "email": (r.EMAIL, r._trova_email),
    "coda": (r._CODA, r._trova_coda),
}

_CHIAVE = "PRIVATE" + " KEY-----"      # a pezzi: scritta intera la ferma il controllo dei segreti
SEMI = ["a.", "a@", "@", "a@b.", "a@b-", "9-", "+9", "_", "_secret", "secret", "secret=", "secret ", "secret=aaa.",
        "secret=111.", "secret=a1.", "ghp_", "github_pat_", "sk-", "xoxb-", "tskey-a-", "AGE-SECRET-KEY-1", "eyJ", "eyJ.",
        "eyJaaaaaaaa-", "eyJaaaaaaaa.", "eyJaaaaaaaa.eyJ-", "-----BEGIN " + _CHIAVE, "-----BEGIN A ",
        "-----END " + _CHIAVE, "-----END ", "/aA1", "https://a-", "«a»", "…", "0", "20260926-", "é@"]


def _tempo(testo: str, basta: float) -> float:
    """Il migliore di tre, ma se il primo sta già sotto il tetto non serve rifarlo. Tempo di PROCESSORE: con l'orologio,
    su un PC con carico 50 un testo da 0,3 secondi ne chiedeva più di 2,5, e la prova era rossa senza un difetto."""
    migliore = 9e9
    for _ in range(3):
        a = time.process_time()
        r.maschera_testo(testo)
        migliore = min(migliore, time.process_time() - a)
        if migliore < basta or migliore > 4 * basta:
            break
    return migliore


@pytest.mark.parametrize("seme", SEMI)
def test_il_tempo_cresce_col_testo_e_non_col_suo_quadrato(seme):
    """Con le espressioni nude, a 6.000 caratteri «_» costava 2,8 s e «_secret» oltre 3. A 160.000 il cercatore sta fra
    0,1 e 0,2 s su un PC carico; il quadrato meno ripido fra quelli di prima, le chiavi senza fine, ne chiede 11."""
    for chiusura in ("", "!", "…"):
        assert _tempo((seme * 160_000)[:160_000] + chiusura, 2.5) < 2.5, (seme, chiusura)


# Due pezzi ripetuti e una coda diversa: un prefisso che mangia i trattini di ciò che segue fa buttare un inizio già
# trovato, e la fine vera sta in fondo a tutto (rilievo di chi ha riletto la cura, 26/12/2026).
DUE_PEZZI = {
    "sk e chiave": ("sk-" + "a" * 32 + "-----BEGIN " + _CHIAVE + "\n", "-----END " + _CHIAVE),
    "xoxb e chiave": ("xoxb-" + "a" * 10 + "-----BEGIN " + _CHIAVE + "\n", "-----END " + _CHIAVE),
    "xoxb e jwt": ("xoxb-" + "a" * 10 + "-eyJ_-", ".eyJaaaaaaaa.aaaaaaaa"),
}


@pytest.mark.parametrize("nome", DUE_PEZZI)
def test_un_inizio_gia_trovato_non_si_ricerca_daccapo(nome):
    pezzo, coda = DUE_PEZZI[nome]
    assert _tempo((pezzo * 160_000)[:160_000 // len(pezzo) * len(pezzo)] + coda, 1.5) < 1.5


PEZZI = ["-----BEGIN ", _CHIAVE, "-----END ", "RSA ", "eyJ", "eyJabcdefgh", "eyJabcdefgh.eyJabcdefgh.abcdefgh",
         ".", "@", "a@" + "b.co", "x.y+z@", "-", "_", "=", ":", " ", "\n", "'", '"', "`", "secret", "TOKEN", "password", "passwd",
         "auth_key", "apikey", "access", "key", "ſ", "ı", "K", "İ", "é", "1", "12", "1234567890", "aB1",
         "abcdefghij0123456789", "A" * 17, "9" * 8, "ghp_", "ghp_" + "a1" * 18, "sk-", "xoxb-", "tskey-auth-", "«", "»",
         "…", "/", "+", "\0", "c" * 36, "secret=", "token: ", "password='", "aB1" * 6]


@pytest.mark.parametrize("nome", COPPIE)
def test_il_cercatore_trova_cio_che_trova_l_espressione(nome):
    nuda, trova = COPPIE[nome]
    caso, presi = random.Random(1777), 0
    for _ in range(12_000):
        testo = "".join(caso.choice(PEZZI) for _ in range(caso.randint(1, caso.choice((6, 14, 30)))))
        vero = [(m.span(), m.groups()) for m in nuda.finditer(testo)]
        presi += bool(vero)
        assert [(m.span(), m.groups()) for m in trova(testo)] == vero, repr(testo)
    assert presi > 300, "un confronto fra due elenchi vuoti non prova niente"


def test_le_lettere_che_la_classe_prende_senza_essere_ascii():
    """`(?i)[a-z]` prende anche ſ, ı, İ e il segno dei kelvin: l'insieme usato per tornare indietro è lo stesso su tutto
    Unicode, non solo sul tratto da cui è stato calcolato."""
    tutte = {c for c in map(chr, range(0x110000)) if re.match(r"(?i)[A-Za-z0-9_]", c)}
    assert tutte == r._IN_PAROLA_ASCII and len(tutte) == 63 + 4


def test_molti_segreti_diversi_non_costano_il_loro_numero_per_il_testo():
    """Quanti valori ricordare lo decide chi scrive il testo: con un'espressione che li contiene tutti il costo è il prodotto."""
    def testo(n):
        valori = [f"a1B2c3D4e5F6{i:06d}" for i in range(n)]
        return "".join(f"secret={v}\n" for v in valori) + "\n".join(v + "x" for v in valori)
    assert len(r.segreti_visti(testo(4_000)).valori) == 4_000
    assert _tempo(testo(4_000), 2.5) < 2.5


def test_corse_lunghe_di_bordi_e_di_uguali():
    for seme in ("=", "./=", "a1b2c3d4e5f6g7h8=", "/a1b2c3d4e5f6g7h8"):
        assert _tempo("secret=a1b2c3d4e5f6g7h8i9\n" + (seme * 160_000)[:160_000], 2.5) < 2.5, seme


def test_molti_segreti_con_lo_stesso_inizio_e_uno_lunghissimo():
    uguali = "".join(f"secret=a/b1B2c3D4e5F6{i:06d}\n" for i in range(3_000)) + "a/x " * 20_000
    a_pezzi = "secret=" + "a1b2c3d4e5f6/" * 6_000 + "\n" + "a1b2c3d4e5f6/" * 6_000
    for testo in (uguali, a_pezzi):
        assert _tempo(testo, 2.5) < 2.5


def test_un_valore_lunghissimo_fatto_di_pezzi_non_si_ricorda():
    """Confrontarlo da ogni suo pezzo costerebbe pezzi per lunghezza. Uno lungo ma intero si confronta una volta, e resta."""
    assert not r._da_ricordare("a1b2c3d4e5f6/" * 100) and r._da_ricordare("a1b2c3d4e5f6/" * 3 + "x")
    assert r._da_ricordare("a1b2c3d4e5f6" * 100)
