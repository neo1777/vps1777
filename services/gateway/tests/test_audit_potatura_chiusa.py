"""I file provvisori dell'audit nascono chiusi, e l'audit resta coi permessi che aveva (13/12/2026).

La potatura (per età e per dimensione) riscrive il registro in un file provvisorio e poi lo
rinomina. Quel provvisorio nasceva coi permessi dell'umask: per il tempo della scrittura il
registro intero (indirizzi, email, nomi dei connettori) era leggibile secondo l'umask, e dopo la
rinomina l'audit restava con quei permessi invece dei suoi. La ripulitura dai segreti lo faceva
già bene; ora la regola è una, per tutti e tre i punti. Stdlib, offline."""
from __future__ import annotations

import json
import os
import stat
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import audit  # noqa: E402


def _riga(giorni_fa: int, **campi) -> str:
    ts = (datetime.now(timezone.utc) - timedelta(days=giorni_fa)).isoformat(timespec="seconds")
    return json.dumps({"ts": ts, "event": "prova", **campi}, ensure_ascii=False) + "\n"


@pytest.fixture
def registro(tmp_path, monkeypatch):
    vecchia = os.umask(0o022)                     # un umask largo: è il caso che conta
    f = tmp_path / "audit.jsonl"
    f.write_text(_riga(90) + _riga(1) + "non è json\n" + _riga(0), encoding="utf-8")
    os.chmod(f, 0o640)
    nati: list[tuple[str, int]] = []
    vero = os.open

    def spia(percorso, flags, modo=0o777, **kw):
        fd = vero(percorso, flags, modo, **kw)
        if flags & os.O_CREAT:
            nati.append((Path(percorso).name, stat.S_IMODE(os.fstat(fd).st_mode)))
        return fd
    monkeypatch.setattr(audit.os, "open", spia)
    yield f, nati
    os.umask(vecchia)


def _modo(f: Path) -> int:
    return stat.S_IMODE(f.stat().st_mode)


def test_la_potatura_per_eta_scrive_in_un_file_chiuso_e_lascia_i_permessi_dell_audit(registro):
    f, nati = registro
    audit._prune(f, 30)
    righe = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()]
    assert [r["event"] for r in righe] == ["prova", "prova", "audit_trimmed"]     # ha potato
    assert nati and all(modo == 0o600 for _, modo in nati), nati
    assert _modo(f) == 0o640
    assert [p.name for p in f.parent.iterdir()] == [f.name]                       # nessun resto


def test_il_taglio_per_dimensione_scrive_in_un_file_chiuso_e_lascia_i_permessi(registro, monkeypatch):
    f, nati = registro
    monkeypatch.setattr(audit, "_MAX_BYTES", 200)
    with f.open("a", encoding="utf-8") as fh:
        for i in range(40):
            fh.write(_riga(0, i=i))
    audit._prune(f, 0)                                # senza retention: solo il tetto
    testo = f.read_text(encoding="utf-8")
    assert '"audit_trimmed"' in testo and len(testo) < 400
    assert nati and all(modo == 0o600 for _, modo in nati), nati
    assert _modo(f) == 0o640
    assert [p.name for p in f.parent.iterdir()] == [f.name]


def test_per_eta_e_per_dimensione_insieme(registro, monkeypatch):
    """La potatura per età taglia anche alla coda il suo provvisorio: due file nati, due chiusi."""
    f, nati = registro
    monkeypatch.setattr(audit, "_MAX_BYTES", 200)
    with f.open("a", encoding="utf-8") as fh:
        for i in range(40):
            fh.write(_riga(0, i=i))
    audit._prune(f, 30)
    assert len(nati) == 2 and all(modo == 0o600 for _, modo in nati), nati
    assert _modo(f) == 0o640


@pytest.mark.parametrize("resto, giorni", [("audit.jsonl.tmp", 30), ("audit.jsonl.coda", 0)])
def test_un_provvisorio_rimasto_da_prima_non_viene_riusato_coi_suoi_permessi(
        registro, monkeypatch, resto, giorni):
    """Un arresto a metà potatura (magari della versione di prima, che apriva con l'umask)
    lascia il provvisorio sul disco. Riaprirlo com'è terrebbe i suoi permessi: i permessi
    chiesti all'apertura valgono solo per un file che nasce."""
    f, nati = registro
    vecchio = f.parent / resto
    vecchio.write_text("resto di una potatura interrotta\n", encoding="utf-8")
    os.chmod(vecchio, 0o644)
    monkeypatch.setattr(audit, "_MAX_BYTES", 200)
    with f.open("a", encoding="utf-8") as fh:
        for i in range(40):
            fh.write(_riga(0, i=i))
    audit._prune(f, giorni)
    assert (resto, 0o600) in nati and all(modo == 0o600 for _, modo in nati), nati
    assert "resto di una potatura interrotta" not in f.read_text(encoding="utf-8")
    assert _modo(f) == 0o640 and [p.name for p in f.parent.iterdir()] == [f.name]


def test_un_collegamento_col_nome_del_provvisorio_non_porta_la_scrittura_altrove(registro, tmp_path):
    f, _ = registro
    altrove = tmp_path / "altrove.txt"
    altrove.write_text("non toccarmi\n", encoding="utf-8")
    (f.parent / "audit.jsonl.tmp").symlink_to(altrove)
    audit._prune(f, 30)
    assert altrove.read_text(encoding="utf-8") == "non toccarmi\n"
    assert not f.is_symlink() and '"audit_trimmed"' in f.read_text(encoding="utf-8")


def test_il_proprietario_si_mette_prima_dei_permessi():
    """Al contrario, per un attimo il provvisorio avrebbe i permessi dell'audit col gruppo di
    chi scrive."""
    corpo = Path(audit.__file__).read_text(encoding="utf-8").split("def _al_posto_di(")[1]
    corpo = corpo.split("\ndef ")[0]
    assert corpo.index("os.chown(") < corpo.index("shutil.copymode(") < corpo.index(".replace(")


def test_i_tre_punti_usano_la_stessa_apertura():
    """Una regola in tutta la funzione: nel modulo nessun provvisorio si apre con `open` nudo."""
    sorgente = Path(audit.__file__).read_text(encoding="utf-8")
    assert sorgente.count("_apri_chiuso(") >= 4          # la definizione e i tre usi
    assert 'tmp.open("w"' not in sorgente and 'corto.open("wb")' not in sorgente
