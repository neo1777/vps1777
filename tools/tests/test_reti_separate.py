"""Ogni servizio interno sta su una rete sua, condivisa col solo gateway (H117, 20/12/2026).

Fino alla 0.98.53 archivio, notebook, OCR, ingest e bot stavano tutti sulla rete `backend`, e nb1777 e il bot
condividevano anche l'uscita `egress`: un contenitore compromesso raggiungeva gli altri servizi, archivio compreso,
senza OAuth. Ora ogni servizio interno ha la sua rete col gateway, e chi
esce su Internet ha un'uscita sua. Questa prova tiene la tabella di chi sta dove, nel file base e con gli overlay
di produzione (che compose unisce: una rete aggiunta da un overlay a un servizio interno riaprirebbe il varco).
"""
from __future__ import annotations

from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

_ROOT = Path(__file__).resolve().parents[2]

ATTESE = {
    "gateway": {"backend", "interna-archivio", "interna-notebook", "interna-ocr", "interna-bot"},
    "archive-mcp": {"interna-archivio"},
    "nb1777-mcp": {"interna-notebook", "uscita-notebook"},
    "nb1777-bot": {"interna-bot", "uscita-bot"},
    "ingest": {"interna-ocr"},
    "ocr": {"interna-ocr"},
}
INTERNE = {"interna-archivio", "interna-notebook", "interna-ocr", "interna-bot"}
# gli overlay che girano in produzione. compose.dev.yaml è escluso di proposito: serve allo sviluppo
# sul PC e rimette archive-mcp su `backend` col gateway (lo dice la prova qui sotto); lì non c'è
# niente da proteggere, e su una macchina vera quel file non si usa.
OVERLAY = sorted(p.name for p in _ROOT.glob("compose.*.yaml") if p.name != "compose.dev.yaml")


def _reti(servizio: dict) -> set[str]:
    reti = servizio.get("networks") or []
    return set(reti if isinstance(reti, list) else reti)


def _carica(nome: str) -> dict:
    return yaml.safe_load((_ROOT / nome).read_text(encoding="utf-8")) or {}


def test_nel_file_base_ogni_servizio_sta_solo_sulle_sue_reti():
    base = _carica("compose.yaml")
    for nome, attese in ATTESE.items():
        assert _reti(base["services"][nome]) == attese, nome
    definite = base["networks"]
    for rete in INTERNE:
        assert definite[rete].get("internal") is True, f"{rete} deve essere interna (nessuna uscita)"
    for rete in ("uscita-notebook", "uscita-bot"):
        assert not definite[rete].get("internal"), f"{rete} serve a uscire su Internet"


@pytest.mark.parametrize("overlay", OVERLAY)
def test_nessun_overlay_aggiunge_reti_ai_servizi_interni(overlay):
    """Il gateway può ricevere `ingress` da un overlay d'ingresso; gli altri niente."""
    servizi = (_carica(overlay).get("services") or {})
    for nome in ATTESE:
        if nome == "gateway" or nome not in servizi:
            continue
        assert not _reti(servizi[nome]), f"{overlay} aggiunge reti a {nome}"


def test_ogni_rete_interna_unisce_il_gateway_e_chi_la_usa_e_nessun_altro():
    base = _carica("compose.yaml")
    for rete in INTERNE:
        chi = {n for n, s in base["services"].items() if rete in _reti(s)}
        assert "gateway" in chi, rete
        attesi = {n for n, r in ATTESE.items() if rete in r}
        assert chi == attesi, f"{rete}: {sorted(chi)} invece di {sorted(attesi)}"


def test_i_servizi_interni_non_stanno_piu_su_backend_ne_su_egress():
    """`backend` ed `egress` restano per i plugin: i nostri servizi non ci stanno."""
    base = _carica("compose.yaml")
    for nome, s in base["services"].items():
        if nome == "gateway":
            continue
        assert not ({"backend", "egress"} & _reti(s)), f"{nome} è ancora su backend o egress"


def test_l_eccezione_di_sviluppo_e_quella_dichiarata_e_nessun_altra():
    """compose.dev.yaml rimette su `backend` il solo archive-mcp (più la rete `sviluppo`): se un giorno
    ci aggiunge altri servizi interni, o se ne toglie l'eccezione, questa prova lo dice."""
    dev = _carica("compose.dev.yaml").get("services") or {}
    con_backend = {n for n, s in dev.items() if n != "gateway" and "backend" in _reti(s)}
    assert con_backend == {"archive-mcp"}


# Chi chiama chi: la tabella sopra dice dove sta ogni servizio, ma non che chi chiama un servizio ci arrivi.
# Il 20/12/2026 la #782 ha messo il bot sulla rete del solo gateway mentre il suo codice chiamava ancora
# `http://nb1777-mcp:8003`: le prove erano verdi, il collaudo era senza bot, e in produzione le notifiche di
# nb1777 e lo stato del profilo non arrivavano più («Name or service not known»). Qui ogni indirizzo di un
# servizio interno scritto nel codice o nell'ambiente di compose deve portare a un servizio con cui chi lo
# scrive condivide una rete.
_CARTELLA_SERVIZIO = {"archive-mcp": "archive-mcp", "gateway": "gateway", "nb1777-bot": "nb1777-bot",
                      "nb1777-mcp": "nb1777-mcp", "ocr": "ocr"}
_INDIRIZZO = r"https?://([a-z0-9][a-z0-9-]*):\d+"


def _indirizzi_chiamati(testo: str, servizi: set[str]) -> set[str]:
    import re
    righe = (r.split("#", 1)[0] for r in testo.splitlines())
    return {h for r in righe for h in re.findall(_INDIRIZZO, r) if h in servizi}


def test_chi_chiama_un_servizio_interno_condivide_una_rete_con_lui():
    servizi = _carica("compose.yaml")["services"]
    nomi = set(servizi)
    chiamate: list[tuple[str, str, str]] = []
    for cartella, chiamante in _CARTELLA_SERVIZIO.items():
        for f in sorted((_ROOT / "services" / cartella / "app").glob("*.py")):
            for h in _indirizzi_chiamati(f.read_text(encoding="utf-8"), nomi):
                chiamate.append((chiamante, h, f.relative_to(_ROOT).as_posix()))
    for nome, s in servizi.items():
        env = s.get("environment") or {}
        valori = env.values() if isinstance(env, dict) else env
        for h in _indirizzi_chiamati("\n".join(str(v) for v in valori), nomi):
            chiamate.append((nome, h, "compose.yaml (environment)"))
    assert chiamate, "nessun indirizzo trovato: la ricerca si è rotta, non il prodotto"
    sbagliate = [(c, h, dove) for c, h, dove in chiamate
                 if c != h and not (_reti(servizi[c]) & _reti(servizi[h]))]
    assert not sbagliate, (
        "un servizio chiama un altro con cui non ha reti in comune (il nome non si risolve nemmeno): "
        f"{sbagliate}. Passa dal gateway, o dichiara la rete con la sua ragione in ATTESE.")
