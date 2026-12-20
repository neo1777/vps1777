"""Ogni grassetto della sezione «Sicurezza per design» del README ha un'àncora che una macchina
può controllare (04/12/2026).

Perché esiste. Un lettore esterno ha confrontato README e SECURITY col codice e ha trovato dieci
frasi che il codice non sosteneva per intero. Sei erano nel README, e avevano la stessa forma: un
assoluto in grassetto («**mai** in env var», «fidato **solo** dal proxy») scritto nel riassunto,
mentre SECURITY.md diceva la cosa giusta, coi suoi limiti. Le riletture dei documenti
confrontavano ogni documento col codice; nessuno teneva il riassunto legato alla versione
precisa. Il grassetto è il punto in cui il README promette di più: qui ogni grassetto di quella
sezione deve stare nel registro qui sotto, con un controllo vero, oppure essere dichiarato
«non è una promessa».

Che cosa NON fa: non capisce il significato della frase. Costringe chi aggiunge o cambia un
grassetto a scegliere un'àncora, e tiene l'àncora verde. Un'àncora debole resta debole: per
questo le àncore preferite sono le PROVE che già presidiano quella garanzia."""
from __future__ import annotations

import re
from pathlib import Path

RADICE = Path(__file__).resolve().parents[2]
README = RADICE / "README.it.md"
INIZIO, FINE = "## Sicurezza per design", "\n## "

# grassetto → (tipo, …). `prova`: una prova del repo che presidia la garanzia, deve esistere.
# `presente` / `assente`: un file e un'espressione che deve / non deve comparirvi.
# `non-promessa`: il grassetto mette in evidenza una parola, non garantisce niente.
ANCORE: dict[str, tuple[str, ...]] = {
    "solo il gateway": ("prova", "tools/tests/test_porte_con_bind.py"),
    "una per servizio": ("prova", "tools/tests/test_reti_separate.py"),
    "non": ("prova", "tools/tests/test_gateway_non_tocca_docker.py"),
    "né ai cookie Google": ("prova", "tools/tests/test_nlm_auth_montaggi.py"),
    "5 secret Docker a lui assegnati": ("presente", "compose.yaml",
                                        r"(?s)secrets:\n(?:\s+- \w+\n){5}(?!\s+- \w+\n)"),
    "proprietario": ("non-promessa", "nomina a chi è legato il token; la garanzia è nella frase"),
    "owner-only fail-closed": ("prova", "services/gateway/tests/test_miniapp_core.py"),
    "rootfs in sola lettura": ("prova", "tools/tests/test_rootfs_readonly_ovunque.py"),
    "cosign": ("non-promessa", "il nome dello strumento di firma"),
    "fail-closed di default": ("presente", "tools/vps1777.py", r"cosign"),
    "rollback automatico": ("prova", "tools/tests/test_rollback_in_ci.py"),
    "pinnate a SHA": ("prova", "tools/tests/test_actions_pinnate_a_sha.py"),
    "fuori dalla VPS": ("prova", "tools/tests/test_installer_age.py"),
    "solo su loopback": ("prova", "tools/tests/test_porte_pubblicate_davvero.py"),
    "review difensiva a tappeto": ("non-promessa", "un fatto di storia, datato nella frase"),
}


def _grassetti() -> list[str]:
    testo = README.read_text(encoding="utf-8")
    inizio = testo.index(INIZIO)
    sezione = testo[inizio:testo.index(FINE, inizio + len(INIZIO))]
    return re.findall(r"\*\*(.+?)\*\*", sezione)


def test_la_sezione_ha_dei_grassetti():
    """Se il titolo della sezione cambiasse, le prove sotto passerebbero a vuoto."""
    assert len(_grassetti()) >= 10


def test_ogni_grassetto_della_sezione_ha_un_ancora():
    senza = [g for g in _grassetti() if g not in ANCORE]
    assert not senza, (
        f"grassetti senza àncora nella sezione «{INIZIO[3:]}» di README.it.md: {senza}. "
        "Un grassetto qui è una promessa: aggiungila ad ANCORE con una prova che la presidia, "
        "oppure togli il grassetto, oppure dichiarala «non-promessa» col motivo.")


def test_nessuna_ancora_e_rimasta_senza_il_suo_grassetto():
    orfane = sorted(set(ANCORE) - set(_grassetti()))
    assert not orfane, f"àncore di grassetti che nel README non ci sono più: {orfane}"


def test_ogni_ancora_regge():
    for grassetto, (tipo, *resto) in ANCORE.items():
        if tipo == "non-promessa":
            assert resto and resto[0].strip(), grassetto
        elif tipo == "prova":
            assert (RADICE / resto[0]).is_file(), f"«{grassetto}»: la prova {resto[0]} non c'è"
            assert "def test_" in (RADICE / resto[0]).read_text(encoding="utf-8"), grassetto
        elif tipo in ("presente", "assente"):
            trovato = re.search(resto[1], (RADICE / resto[0]).read_text(encoding="utf-8"))
            assert bool(trovato) is (tipo == "presente"), f"«{grassetto}»: {resto[0]} / {resto[1]}"
        else:
            raise AssertionError(f"«{grassetto}»: tipo di àncora sconosciuto: {tipo}")


def test_il_controllo_sa_dire_di_no(tmp_path, monkeypatch):
    """Un grassetto nuovo senza àncora deve fare rosso: lo si prova su una copia."""
    copia = tmp_path / "README.it.md"
    copia.write_text(README.read_text(encoding="utf-8").replace(
        INIZIO, INIZIO + "\n\n- Una garanzia **assolutamente nuova** senza niente dietro", 1),
        encoding="utf-8")
    monkeypatch.setattr("test_readme_grassetti_ancorati.README", copia, raising=False)
    globals()["README"], vecchio = copia, README
    try:
        assert "assolutamente nuova" in [g for g in _grassetti() if g not in ANCORE]
    finally:
        globals()["README"] = vecchio
