"""`app/coda_indice.py`: la coda degli indici vista dal gateway. Solo stdlib.

La scrive il gateway (o la CLI) e la lavora la CLI: i nomi e la forma devono essere gli stessi, e i
due servizi non condividono codice. Qui la prova di contratto è col codice vero della CLI."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

RADICE = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(RADICE / "services/gateway"))

from app import coda_indice  # noqa: E402


@pytest.fixture(scope="module")
def cli():
    spec = importlib.util.spec_from_file_location("vps1777_cli_per_coda_indice", RADICE / "tools/vps1777.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["vps1777_cli_per_coda_indice"] = m
    spec.loader.exec_module(m)
    return m


def test_cio_che_scrive_il_gateway_la_cli_lo_legge(tmp_path, cli):
    (tmp_path / "onboarding").mkdir()
    coda_indice.accoda(tmp_path / "onboarding", "note", by="owner@example.invalid")
    assert set(cli._coda_indici(tmp_path)) == {"note"}
    assert (coda_indice.CODA, coda_indice.ESITI) == (cli.INDICE_CODA, cli.INDICE_ESITI)
    assert coda_indice.DB_RE.pattern == cli.INGEST_DB_RE.pattern


def test_cio_che_scrive_la_cli_la_pagina_lo_legge(tmp_path, cli):
    ob = tmp_path / "onboarding"
    ob.mkdir()
    cli._segna_esito_indice(tmp_path, "note", cli.COSTRUTTORE_A_META, {"messaggi": 5, "indicizzabili": 12}, "")
    s = coda_indice.stato(ob, "note")
    assert (s["in_coda"], s["esito"], s["messaggi"], s["su"]) == (False, "a metà", 5, 12)
    assert "fallite_di_fila" not in s
    cli._segna_esito_indice(tmp_path, "note", 137, {}, "memoria")
    assert coda_indice.stato(ob, "note")["fallite_di_fila"] == 1


def test_riaccodare_non_cambia_la_prima_richiesta_e_togliere_si(tmp_path):
    coda_indice.accoda(tmp_path, "note", by="prima")
    coda_indice.accoda(tmp_path, "note", by="dopo")
    p = tmp_path / coda_indice.CODA / "note.json"
    assert json.loads(p.read_text())["chi"] == "prima" and p.stat().st_mode & 0o777 == 0o640
    assert [x.name for x in p.parent.iterdir()] == ["note.json"], "un temporaneo in coda"
    assert coda_indice.togli(tmp_path, "note") and not coda_indice.togli(tmp_path, "note")
    assert coda_indice.stato(tmp_path, "note") == {"in_coda": False}


def test_un_db_eliminato_si_dimentica_intero(tmp_path):
    coda_indice.accoda(tmp_path, "note")
    esiti = tmp_path / coda_indice.ESITI
    esiti.mkdir()
    for n in ("note", "altro"):
        (esiti / f"{n}.json").write_text('{"esito": "a metà", "messaggi": 5, "su": 12}')
    coda_indice.dimentica(tmp_path, "note")
    assert coda_indice.stato(tmp_path, "note") == {"in_coda": False}
    assert coda_indice.stato(tmp_path, "altro")["esito"] == "a metà"
    coda_indice.dimentica(tmp_path, "mai visto")            # niente da fare, nessun errore


@pytest.mark.parametrize("nome", ["../fuori", "a/b", "", "x" * 65])
def test_un_nome_che_uscirebbe_dalla_cartella_si_rifiuta(tmp_path, nome):
    with pytest.raises(ValueError, match="non valido"):
        coda_indice.accoda(tmp_path, nome)
    assert not coda_indice.togli(tmp_path, nome) and coda_indice.stato(tmp_path, nome) == {"in_coda": False}
    assert list(tmp_path.iterdir()) == []


def test_un_esito_che_c_e_e_non_si_legge_si_dice(tmp_path):
    """Lasciato di root a 0640, o rotto: tacere direbbe «mai lavorato»."""
    (tmp_path / coda_indice.ESITI).mkdir()
    (tmp_path / coda_indice.ESITI / "note.json").write_text("{rotto")
    assert coda_indice.stato(tmp_path, "note") == {"in_coda": False, "esito": "esito illeggibile"}


def test_un_testo_al_posto_di_un_numero_non_arriva_alla_pagina(tmp_path):
    (tmp_path / coda_indice.ESITI).mkdir()
    (tmp_path / coda_indice.ESITI / "note.json").write_text(json.dumps(
        {"esito": "a metà", "messaggi": "tanti", "su": [1], "fallite_di_fila": True, "motivo": {"a": 1}}))
    assert coda_indice.stato(tmp_path, "note") == {"in_coda": False, "esito": "a metà", "motivo": "{'a': 1}"}
