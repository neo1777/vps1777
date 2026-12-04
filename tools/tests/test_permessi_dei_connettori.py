"""Gli elenchi del gateway su chi legge e chi chiede (services/gateway/app/permessi.py) non
possono essere più larghi di ciò che i servizi dichiarano (tappa 2 del login, 04/12/2026).

Ogni servizio ha in `server.py` una tabella `ANNOTAZIONI` nome → (titolo, hint), con
`readOnlyHint` per ogni strumento. Il gateway tiene un suo elenco chiuso di ciò che un connettore
limitato può chiamare. Qui si tiene il legame fra i due, leggendo i sorgenti con l'AST (niente da
installare): uno strumento nuovo, uno rinominato o uno che da lettura diventa scrittura fa rosso.

Il gateway può essere più SEVERO delle annotazioni (uno strumento che il servizio chiama lettura
può stare fra le scritture), mai più largo."""
from __future__ import annotations

import ast
import importlib.util
from pathlib import Path

RADICE = Path(__file__).resolve().parents[2]
SERVIZI = {"archive": "services/archive-mcp/app/server.py",
           "nb1777": "services/nb1777-mcp/app/server.py"}


def _permessi():
    spec = importlib.util.spec_from_file_location(
        "permessi_del_gateway", RADICE / "services/gateway/app/permessi.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def _annotazioni(percorso: str) -> dict[str, bool]:
    """nome dello strumento → il suo `readOnlyHint`, dalla tabella ANNOTAZIONI del servizio."""
    albero = ast.parse((RADICE / percorso).read_text(encoding="utf-8"))
    costanti: dict[str, dict] = {}
    tabella = None
    for nodo in albero.body:
        if isinstance(nodo, ast.Assign) and len(nodo.targets) == 1:
            nome, valore = getattr(nodo.targets[0], "id", ""), nodo.value
        elif isinstance(nodo, ast.AnnAssign):
            nome, valore = getattr(nodo.target, "id", ""), nodo.value
        else:
            continue
        if nome == "ANNOTAZIONI":
            tabella = valore
        elif isinstance(valore, ast.Dict):
            try:
                costanti[nome] = ast.literal_eval(valore)
            except ValueError:
                pass
    assert isinstance(tabella, ast.Dict), f"{percorso}: non trovo la tabella ANNOTAZIONI"
    out = {}
    for chiave, valore in zip(tabella.keys, tabella.values):
        hint = valore.elts[1]
        dati = costanti[hint.id] if isinstance(hint, ast.Name) else ast.literal_eval(hint)
        out[chiave.value] = dati["readOnlyHint"]
    return out


def test_la_lettura_delle_annotazioni_trova_gli_strumenti():
    """Se l'AST smettesse di trovare la tabella, le prove sotto passerebbero a vuoto."""
    archive, nb = _annotazioni(SERVIZI["archive"]), _annotazioni(SERVIZI["nb1777"])
    assert len(archive) >= 19 and len(nb) >= 55
    assert archive["search"] is True and archive["set_ruolo"] is False
    assert nb["nb_list"] is True and nb["nb_delete"] is False and nb["source_upload_link"] is False


def test_il_gateway_conosce_gli_stessi_servizi():
    assert set(_permessi().STRUMENTI) == set(SERVIZI)


def test_ogni_strumento_ammesso_esiste_e_il_servizio_lo_dichiara_di_sola_lettura():
    p = _permessi()
    for servizio, percorso in SERVIZI.items():
        dichiarati = _annotazioni(percorso)
        leggono, chiedono = p.STRUMENTI[servizio][p.LETTURA], p.STRUMENTI[servizio][p.DOMANDE]
        assert not leggono & chiedono, f"{servizio}: uno strumento sta in due elenchi"
        for nome in leggono | chiedono:
            assert nome in dichiarati, f"{servizio}: «{nome}» non è uno strumento del servizio"
            assert dichiarati[nome] is True, (
                f"{servizio}: «{nome}» scrive (readOnlyHint falso) ma un connettore limitato "
                "lo potrebbe chiamare")


def test_ogni_strumento_dei_servizi_sta_in_esattamente_un_elenco_del_gateway():
    """Uno strumento nuovo deve essere MESSO da qualcuno in un elenco: senza, a runtime sarebbe
    scrittura (dal lato chiuso), ma nessuno l'avrebbe scelto."""
    p = _permessi()
    for servizio, percorso in SERVIZI.items():
        elenchi = [p.STRUMENTI[servizio][liv] for liv in p.LIVELLI]
        insieme = set().union(*elenchi)
        assert sum(len(e) for e in elenchi) == len(insieme), f"{servizio}: un nome in due elenchi"
        assert insieme == set(_annotazioni(percorso)), (
            f"{servizio}: gli elenchi del gateway e gli strumenti del servizio non coincidono: "
            f"{sorted(insieme ^ set(_annotazioni(percorso)))}")


def test_gli_strumenti_di_sola_lettura_che_il_gateway_tiene_fra_le_scritture_sono_dichiarati():
    """Il gateway può essere più severo delle annotazioni, ma lo deve scegliere. Oggi nessuno."""
    p = _permessi()
    piu_severi: dict[str, set[str]] = {"archive": set(), "nb1777": set()}
    for servizio, percorso in SERVIZI.items():
        leggono_per_il_servizio = {n for n, sola in _annotazioni(percorso).items() if sola}
        assert leggono_per_il_servizio & p.STRUMENTI[servizio][p.SCRITTURA] == piu_severi[servizio]


def test_il_nome_per_l_audit_e_solo_quello_di_uno_strumento_vero():
    p = _permessi()
    assert p.nome_per_l_audit("nb1777", "nb_delete") == "nb_delete"
    assert p.nome_per_l_audit("archive", "nb_delete") == "sconosciuto"      # non è suo
    for nome in ("inventato", "", None, 7, ["search"], "search "):
        assert p.nome_per_l_audit("archive", nome) == "sconosciuto"
    assert p.nome_per_l_audit("di-terzi", "qualcosa") == "sconosciuto"


def test_scrittura_ammette_tutto_e_un_servizio_sconosciuto_ha_solo_la_scrittura():
    p = _permessi()
    assert p.strumenti_ammessi("archive", p.SCRITTURA) is None
    assert p.livelli_di("di-terzi") == (p.SCRITTURA,)
    assert p.strumenti_ammessi("di-terzi", p.LETTURA) == frozenset()
    assert p.livelli_di("archive") == (p.LETTURA, p.SCRITTURA)          # l'archivio non ha domande
    assert p.strumenti_ammessi("archive", p.DOMANDE) == frozenset()
    assert p.livelli_di("nb1777") == (p.LETTURA, p.DOMANDE, p.SCRITTURA)
    assert "notebook_query" not in p.strumenti_ammessi("nb1777", p.LETTURA)
    assert "notebook_query" in p.strumenti_ammessi("nb1777", p.DOMANDE)
    assert p.strumenti_ammessi("nb1777", p.LETTURA) < p.strumenti_ammessi("nb1777", p.DOMANDE)
