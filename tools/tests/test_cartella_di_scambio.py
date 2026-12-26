"""`onboarding/` la scrivono in due: la CLI sull'host e il gateway, che è esposto su Internet.

Chi controlla il gateway può metterci un collegamento, una FIFO, una cartella al posto di un file, e può farlo fra un
controllo e l'uso. Qui la parte ostile è recitata davvero: file veri, collegamenti veri, un filo che li scambia mentre
la CLI scrive. La domanda di ogni prova è la stessa: ciò che sta FUORI dalla cartella è rimasto com'era?

La prova statica in fondo tiene chiusa la porta: nessun punto della CLI apre qualcosa in onboarding/ senza passare
dalle funzioni `scambio_*`.
"""
from __future__ import annotations

import ast
import contextlib
import errno
import importlib.util
import json
import os
import re
import stat
import threading
import time
from pathlib import Path

import pytest

_CLI = Path(__file__).resolve().parents[1] / "vps1777.py"
_spec = importlib.util.spec_from_file_location("vps1777_cli_scambio", _CLI)
v = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v)

JID = "20260101T000000Z-aaaaaaaa"


BUONO = {"target_version": "1.2.0", "nonce": "n1", "requested_by": "x"}


def _buono_adesso() -> str:
    return json.dumps({**BUONO, "requested_at": time.time()})


class Banco:
    def __init__(self, base: Path) -> None:
        self.repo = base / "repo"
        self.ob = self.repo / "onboarding"
        self.ob.mkdir(parents=True)
        self.fuori = base / "fuori"
        self.fuori.mkdir()
        self.vittima = self.fuori / "avvio.sh"
        self.vittima.write_text("ORIGINALE\n")
        (self.fuori / "sotto").mkdir()
        (self.fuori / "sotto" / "dato.txt").write_text("dato")
        self.telegram: list[str] = []

    def intatto(self) -> None:
        assert self.vittima.read_text() == "ORIGINALE\n"
        assert (self.fuori / "sotto" / "dato.txt").read_text() == "dato"
        assert sorted(p.name for p in self.fuori.iterdir()) == ["avvio.sh", "sotto"]

    def anomalie(self) -> list[dict]:
        f = self.repo / "var" / v.SCAMBIO_ANOMALIE
        return [json.loads(r) for r in f.read_text().splitlines()] if f.is_file() else []

    def intent(self, testo: str | bytes) -> Path:
        p = self.ob / v.INTENT_AGGIORNAMENTO
        p.write_bytes(testo if isinstance(testo, bytes) else testo.encode())
        return p


@pytest.fixture
def b(tmp_path, monkeypatch):
    banco = Banco(tmp_path)
    monkeypatch.setattr(v, "_TELEMETRIA_MUTA", False)
    monkeypatch.setattr(v, "_ANOMALIA_DETTA", False)
    monkeypatch.setattr(v, "telegram_notify", lambda repo, testo, **k: banco.telegram.append(testo) or True)
    monkeypatch.setattr(v, "compose_cmd", lambda *a, **k: ["docker-finto"])
    return banco


def entro(secondi: float, f):
    """`f()` in un filo: se non torna in tempo la prova è rossa, invece di appendere tutta la suite."""
    esito: list = []

    def giro():
        try:
            esito.append(("ok", f()))
        except BaseException as exc:  # noqa: BLE001 (si riporta fuori)
            esito.append(("errore", exc))
    t = threading.Thread(target=giro, daemon=True)
    t.start()
    t.join(secondi)
    assert esito, f"non è tornato entro {secondi} s"
    if esito[0][0] == "errore":
        raise esito[0][1]
    return esito[0][1]


# ── il posto è ostile ────────────────────────────────────────────────────────

@pytest.mark.parametrize("nome", ["update_progress.json", "update_journal.ndjson"])
def test_la_telemetria_non_segue_un_collegamento(b, nome):
    (b.ob / nome).symlink_to(b.vittima)
    v.progress_write(b.repo, "$(id)", 3, "passo", "failed", "dettaglio")
    b.intatto()
    assert not (b.ob / nome).is_symlink() and "$(id)" in (b.ob / nome).read_text()


@pytest.mark.parametrize("scrivi, nome", [
    (lambda r: v.status_write(r, current="1.0.0"), "update_status.json"),
    (lambda r: v._scrivi_esito_ingest(r, JID, {"stato": "fatto"}), f"ingest_esiti/{JID}.json"),
    (lambda r: v._scrivi_voce(r, v.INDICE_CODA, "db", {"db": "db"}), "indice_coda/db.json"),
    (lambda r: v.cmd_login_codice(r, None), "login_codice.json"),
])
def test_ogni_scrittura_sostituisce_il_collegamento_e_lascia_traccia(b, scrivi, nome):
    p = b.ob / nome
    p.parent.mkdir(exist_ok=True)
    p.symlink_to(b.vittima)
    scrivi(b.repo)
    b.intatto()
    assert p.is_file() and not p.is_symlink() and isinstance(json.loads(p.read_text()), dict)
    assert {a["dove"] for a in b.anomalie()} == {nome}
    assert b.anomalie()[0]["destinazione"] == str(b.vittima)


def test_nessun_temporaneo_ha_un_nome_che_si_indovina(b, monkeypatch):
    """Un temporaneo prevedibile si prepara prima come collegamento. Due scritture, due nomi, mai due volte lo stesso."""
    visti = []
    vero = os.rename
    monkeypatch.setattr(v.os, "rename", lambda a, c, **k: visti.append(a) or vero(a, c, **k))
    for _ in range(2):
        v._scrivi_esito_ingest(b.repo, JID, {"stato": "fatto"})
        v.cmd_login_codice(b.repo, None)
    assert len(visti) == 4 == len(set(visti)) and all(re.search(r"[0-9a-f]{16}", x) for x in visti)


def test_una_coda_sostituita_con_un_collegamento_non_svuota_la_cartella_vera(b):
    (b.ob / v.INGEST_CODA).symlink_to(b.fuori)
    assert entro(20, lambda: v.cmd_ingest_coda(b.repo, None)) == 0
    b.intatto()
    assert (b.ob / v.INGEST_CODA).is_dir() and not (b.ob / v.INGEST_CODA).is_symlink()
    assert b.anomalie()[0]["tipo"] == "collegamento" and len(b.telegram) == 1


def test_una_voce_della_coda_che_e_un_collegamento_se_ne_va(b):
    """Prima restava (`rmtree` su un collegamento non fa niente) e la path unit ripartiva all'infinito."""
    coda = b.ob / v.INGEST_CODA
    coda.mkdir()
    (coda / "x").symlink_to(b.fuori)
    (coda / f"{JID}.json").symlink_to(b.vittima)
    entro(20, lambda: v.cmd_ingest_coda(b.repo, None))
    b.intatto()
    assert os.listdir(coda) == []


@pytest.mark.parametrize("sotto", [v.INGEST_CODA, v.INGEST_ESITI, v.INDICE_CODA, v.INDICE_ESITI])
def test_le_cartelle_preparate_dal_prodotto_non_cambiano_padrone_a_quelle_fuori(b, sotto, monkeypatch):
    """Da root, il cambio di proprietario su un collegamento regalerebbe al gateway la cartella a cui punta."""
    (b.ob / sotto).symlink_to(b.fuori)
    toccati = []
    monkeypatch.setattr(v.os, "geteuid", lambda: 0)
    monkeypatch.setattr(v.os, "chown", lambda *a, **k: pytest.fail(f"chown su un percorso: {a}"))
    monkeypatch.setattr(v.os, "fchown", lambda fd, u, g: toccati.append(os.fstat(fd).st_ino))
    v.cartelle_coda_ingest(b.repo)
    assert b.fuori.stat().st_ino not in toccati and (b.ob / sotto).stat().st_ino in toccati
    b.intatto()


def test_mentre_il_gateway_scambia_file_e_collegamento_fuori_non_cambia_niente(b):
    """La gara vera: un filo rimette il collegamento di continuo mentre la CLI scrive, elenca e toglie."""
    fine, giri = time.monotonic() + 3, [0]
    esca = b.ob / "esca"

    def gateway():
        while time.monotonic() < fine:
            for nome, dove in (("update_progress.json", b.vittima), ("update_journal.ndjson", b.vittima),
                               (v.INGEST_CODA, b.fuori), (v.INGEST_ESITI, b.fuori)):
                with contextlib.suppress(OSError):
                    esca.symlink_to(dove)
                with contextlib.suppress(OSError):
                    os.rename(esca, b.ob / nome)
                with contextlib.suppress(OSError):
                    os.rename(b.ob / nome, b.ob / f"via-{giri[0] % 7}")
                giri[0] += 1
    t = threading.Thread(target=gateway, daemon=True)
    t.start()
    scritture = 0
    while time.monotonic() < fine:
        v.progress_write(b.repo, "1.0.0", 1, "passo", "running")
        with contextlib.suppress(OSError):
            v._scrivi_esito_ingest(b.repo, JID, {"stato": "in-corso"})
        with contextlib.suppress(OSError):
            v._intent_in_coda(b.repo)
        scritture += 1
    t.join()
    b.intatto()
    assert scritture > 5 and giri[0] > 50


@pytest.mark.parametrize("crea", [
    lambda p: os.mkfifo(p),
    lambda p: p.mkdir(),
    lambda p: ((p / "a").mkdir(parents=True), (p / "a" / "f").write_text("x")),
    lambda p: p.symlink_to("/dev/zero"),
    lambda p: p.write_text(_buono_adesso() + " " * v.INTENT_MAX_BYTE),
    lambda p: ((p.parent.parent / "buono.json").write_text(_buono_adesso()), p.symlink_to("../buono.json")),
], ids=["fifo", "cartella", "cartella piena", "dev-zero", "enorme", "collegamento a uno buono"])
def test_un_intent_che_non_e_un_file_si_rifiuta_e_non_resta(b, crea):
    (b.ob / "update_status.json").write_text('{"latest": "1.2.0"}')
    p = b.ob / v.INTENT_AGGIORNAMENTO
    crea(p)
    with pytest.raises(RuntimeError, match="intent illeggibile"):
        entro(5, lambda: v.consume_intent(b.repo, p, {}))
    assert not os.path.lexists(p)


def test_un_intent_buono_passa(b):
    """Il confronto: senza questa, una CLI che rifiuta tutto terrebbe verdi le prove qui sopra."""
    (b.ob / "update_status.json").write_text('{"latest": "1.2.0"}')
    assert v.consume_intent(b.repo, b.intent(_buono_adesso()), {}) == "1.2.0"


def test_l_intent_si_legge_solo_dal_suo_posto_e_quello_vero_non_resta(b):
    p = b.intent(_buono_adesso())
    with pytest.raises(RuntimeError, match="solo onboarding/"):
        v.consume_intent(b.repo, b.fuori / "avvio.sh", {})
    b.intatto()
    assert not p.exists()


def test_un_installazione_dietro_un_collegamento_riceve_i_suoi_clic(b):
    """La unit nomina la cartella com'è stata scritta all'installazione; `repo` ha già seguito i collegamenti."""
    (b.ob / "update_status.json").write_text('{"latest": "1.2.0"}')
    b.intent(_buono_adesso())
    via = b.repo.parent / "via"
    via.symlink_to(b.repo)
    assert v.consume_intent(b.repo, via / "onboarding" / v.INTENT_AGGIORNAMENTO, {}) == "1.2.0"


# ── il contenuto è ostile ────────────────────────────────────────────────────

CONTENUTI = {
    "non testo": b"\xff\xfe\x00",
    "numero di 5000 cifre": b'{"requested_at": ' + b"9" * 5000 + b"}",
    "200.000 parentesi": b"[" * 200_000,
    "60.000 parentesi": b"[" * 60_000,
    "una lista": b"[1]",
    "ora NaN": json.dumps({**BUONO, "requested_at": float("nan")}).encode(),
    "ora infinita": json.dumps({**BUONO, "requested_at": float("inf")}).encode(),
    "ora di 300 cifre e più": b'{"target_version": "1.2.0", "nonce": "n", "requested_at": ' + b"9" * 400 + b"}",
}


@pytest.mark.parametrize("contenuto", CONTENUTI.values(), ids=CONTENUTI.keys())
def test_un_intent_dal_contenuto_ostile_si_rifiuta_e_non_resta(b, contenuto):
    (b.ob / "update_status.json").write_text('{"latest": "1.2.0"}')
    p, st = b.intent(contenuto), {}
    with pytest.raises(RuntimeError, match="^intent"):
        v.consume_intent(b.repo, p, st)
    assert not p.exists() and not st.get("intent_nonces")


def test_il_valore_rifiutato_non_si_ricopia_e_il_nonce_ha_un_tetto(b):
    (b.ob / "update_status.json").write_text(json.dumps({"latest": "<img src=x>"}))
    with pytest.raises(RuntimeError) as e:
        v.consume_intent(b.repo, b.intent(json.dumps({**BUONO, "target_version": "<img src=x>",
                                                       "requested_at": time.time()})), {})
    assert "<img" not in str(e.value) and "11 caratteri" in str(e.value)
    st: dict = {}
    with pytest.raises(RuntimeError) as e:
        v.consume_intent(b.repo, b.intent(json.dumps({**BUONO, "nonce": "z" * 9000,
                                                       "requested_at": time.time()})), st)
    assert "<img" not in str(e.value) and [len(n) for n in st["intent_nonces"]] == [128]


@pytest.mark.parametrize("contenuto", ["[1]", "[" * 200_000, '{"latest": "1.2', "9" * 5000, '"\\ud800"'])
def test_uno_stato_ostile_non_ferma_chi_lo_legge(b, contenuto):
    for nome in ("update_status.json", "raggiungibilita.json", v.POSTICIPO_SECRETS):
        (b.ob / nome).write_text(contenuto)
    v.status_write(b.repo, current="1.0.0")
    assert json.loads((b.ob / "update_status.json").read_text())["current"] == "1.0.0"
    assert v.posticipo_secrets(b.repo) is None
    assert v._status_dell_ultimo_check(b.repo)["current"] == "1.0.0"


@pytest.mark.parametrize("cambia", [{"project": "a\0b"}, {"description": "\ud800"}])
def test_un_intent_di_caricamento_che_farebbe_cadere_il_lancio_si_rifiuta(cambia):
    d = {"id": JID, "db": "note", "suffisso": ".md", "project": "", "description": "", **cambia}
    assert v.valida_intent_ingest(f"{JID}.json", {**d, "project": "", "description": ""}) == ""
    assert v.valida_intent_ingest(f"{JID}.json", d) != ""


def test_un_nome_col_ritorno_a_capo_non_e_un_id(b):
    assert v.valida_intent_ingest(f"{JID}\n.json", {"id": f"{JID}\n", "db": "note", "suffisso": ".md"}) != ""
    assert v._una_riga("a\nb\x1b[2J") == "a·b·[2J"


# ── togliere ─────────────────────────────────────────────────────────────────

def test_tremila_cartelle_una_dentro_l_altra_se_ne_vanno(b):
    """`os.fwalk` e `rmtree` scendono per ricorsione: a questa profondità cadono, e la coda resta piena per sempre."""
    coda = b.ob / v.INGEST_CODA
    coda.mkdir()
    fd = os.open(coda, os.O_RDONLY)
    for _ in range(3000):
        os.mkdir("d", dir_fd=fd)
        nuovo = os.open("d", os.O_RDONLY, dir_fd=fd)
        os.close(fd)
        fd = nuovo
    os.close(fd)
    assert entro(30, lambda: v._intent_in_coda(b.repo)) == []
    assert os.listdir(coda) == [] and [x for x in os.listdir(b.ob) if x.startswith(".scarto")] == []


@pytest.mark.parametrize("modo", [0, 0o300, 0o500, 0o600])
def test_una_cartella_chiusa_a_chiave_libera_lo_stesso_la_coda(b, modo):
    coda = b.ob / v.INGEST_CODA
    (coda / "chiusa" / "dentro").mkdir(parents=True)
    (coda / "chiusa").chmod(modo)
    v._intent_in_coda(b.repo)
    assert os.listdir(coda) == [] and [x for x in os.listdir(b.ob) if x.startswith(".scarto")] == []


def test_oltre_il_tetto_il_posto_e_libero_e_il_resto_lo_prende_il_giro_dopo(b, monkeypatch, capsys):
    coda = b.ob / v.INGEST_CODA
    for i in range(30):
        (coda / "molte" / str(i) / "x").mkdir(parents=True)
    monkeypatch.setattr(v, "SCAMBIO_MAX_SCARTI", 10)
    v.scambio_togli(b.repo, "molte", v.INGEST_CODA)
    assert os.listdir(coda) == [] and "non sono riuscito a toglierle" in capsys.readouterr().out
    monkeypatch.undo()
    v.scambio_riordina(b.repo)
    assert [x for x in os.listdir(b.ob) if x.startswith(".scarto")] == []


def test_una_cartella_al_posto_del_file_si_scosta_e_il_file_si_scrive(b):
    (b.ob / "login_codice.json" / "piena").mkdir(parents=True)
    v.cmd_login_codice(b.repo, None)
    assert "sha256" in json.loads((b.ob / "login_codice.json").read_text())
    assert b.anomalie()[0]["tipo"] == "cartella"


# ── la traccia, i permessi, il journal ───────────────────────────────────────

def test_un_messaggio_al_giorno_ma_ogni_traccia_si_scrive(b):
    for _ in range(4):
        with contextlib.suppress(OSError):
            os.unlink(b.ob / "update_progress.json")
        (b.ob / "update_progress.json").symlink_to(b.vittima)
        v._scrivi_telemetria(b.repo, "update_progress.json", "{}")
    assert len(b.telegram) == 1 and len(b.anomalie()) == 4
    assert str(b.vittima) not in b.telegram[0], "la destinazione la sceglie chi attacca: resta nel registro"


def _un_collegamento_in_piu(b):
    v._scambio_anomalia(b.repo, "x", "collegamento", "/altrove")


def test_mille_tracce_non_coprono_la_prima(b):
    v._scambio_anomalia(b.repo, "ingest_coda", "collegamento", "/la/prima")
    for _ in range(501):
        _un_collegamento_in_piu(b)
    a = b.anomalie()
    assert a[0]["destinazione"] == "/la/prima" and len(a) == v.ANOMALIE_AL_GIORNO + 1
    assert a[-1]["altre"] == 502 - v.ANOMALIE_AL_GIORNO and len(b.telegram) == 1


def test_con_telegram_muto_si_prova_una_volta_per_comando_e_il_comando_dopo_riprova(b, monkeypatch):
    prove = []
    monkeypatch.setattr(v, "telegram_notify", lambda *a, **k: prove.append(1) and False)
    for _ in range(80):
        _un_collegamento_in_piu(b)
    assert len(prove) == 1 and not any(r["avvisato"] for r in b.anomalie())
    monkeypatch.setattr(v, "_ANOMALIA_DETTA", False)            # un altro comando
    monkeypatch.setattr(v, "telegram_notify", lambda *a, **k: prove.append(1) or True)
    _un_collegamento_in_piu(b)
    monkeypatch.setattr(v, "_ANOMALIA_DETTA", False)            # e un altro ancora: oggi l'ha già detto
    _un_collegamento_in_piu(b)
    assert len(prove) == 2


def _descrittori() -> int:
    return len(os.listdir("/proc/self/fd"))


def test_nessun_descrittore_resta_aperto(b):
    """Ne bastava uno perso per ogni cartella data da leggere: finiti quelli, la CLI non apre più niente."""
    (b.ob / v.INDICE_CODA).mkdir()
    for i in range(30):
        (b.ob / v.INDICE_CODA / f"db{i}.json").mkdir()
    (b.ob / "update_status.json").mkdir()
    prima = _descrittori()
    assert v._coda_indici(b.repo) == {}
    v.status_write(b.repo, current="1.0.0")
    v.scambio_togli(b.repo, "db1.json", v.INDICE_CODA)
    v._scrivi_esito_ingest(b.repo, JID, {"stato": "fatto"})
    assert _descrittori() == prima


@pytest.mark.parametrize("guasto", [errno.EMFILE, errno.ENFILE, errno.EIO, errno.ENOMEM])
def test_un_errore_passeggero_non_butta_una_coda_buona(b, monkeypatch, guasto):
    coda = b.ob / v.INGEST_CODA
    coda.mkdir()
    (coda / f"{JID}.json").write_text("{}")
    vero, una = os.open, [1]

    def apri(nome, *a, **k):
        if nome == v.INGEST_CODA and una:
            una.pop()
            raise OSError(guasto, "passeggero")
        return vero(nome, *a, **k)
    monkeypatch.setattr(v.os, "open", apri)
    with pytest.raises(SystemExit):
        v.cmd_ingest_coda(b.repo, None)
    assert os.listdir(coda) == [f"{JID}.json"] and b.telegram == [] and b.anomalie() == []


def test_un_intent_che_non_si_toglie_ferma_il_giro_con_un_messaggio(b, monkeypatch, capsys):
    """Dove l'operatore non ha l'uid dei servizi, una cartella chiusa fatta dal gateway non la può togliere."""
    (b.ob / v.INGEST_CODA).mkdir()
    (b.ob / v.INGEST_CODA / f"{JID}.json").write_text("{}")
    vero = v.scambio_togli

    def non_si_toglie(repo, nome, sotto=""):
        if sotto == v.INGEST_CODA:
            raise PermissionError(errno.EACCES, "no")
        vero(repo, nome, sotto)
    monkeypatch.setattr(v, "scambio_togli", non_si_toglie)
    with pytest.raises(SystemExit):
        entro(10, lambda: v.cmd_ingest_coda(b.repo, None))
    assert "non si svuota" in capsys.readouterr().err


def test_la_coda_degli_indici_sostituita_lascia_traccia_e_torna_una_cartella(b):
    (b.ob / v.INDICE_CODA).symlink_to(b.fuori)
    assert v._coda_indici(b.repo) == {}
    assert b.anomalie()[0]["dove"] == v.INDICE_CODA and not (b.ob / v.INDICE_CODA).is_symlink()
    b.intatto()


def test_dove_i_servizi_scrivono_per_gruppo_le_cartelle_nuove_lo_permettono(b):
    b.ob.chmod(0o2770)
    v.cartelle_coda_ingest(b.repo)
    v._scrivi_voce(b.repo, v.INDICE_ESITI, "db", {"db": "db"})
    modo = stat.S_IMODE((b.ob / v.INGEST_CODA).stat().st_mode)
    assert modo & 0o070 == 0o070 and modo & 0o2000
    f = (b.ob / v.INDICE_ESITI / "db.json").stat()
    assert f.st_gid == b.ob.stat().st_gid and f.st_mode & 0o040


def test_due_comandi_insieme_non_si_mangiano_le_righe_del_journal(b):
    def giro(n):
        for i in range(25):
            v._scrivi_telemetria(b.repo, "update_journal.ndjson", f'{{"chi": {n}, "i": {i}}}\n', aggiungi=True)
    fili = [threading.Thread(target=giro, args=(n,)) for n in range(4)]
    [t.start() for t in fili]
    [t.join() for t in fili]
    righe = [json.loads(r) for r in (b.ob / "update_journal.ndjson").read_text().splitlines()]
    assert len(righe) == 100


@pytest.mark.parametrize("vecchio, atteso", [("2026-01-02T03:04:05Z\n", "2026-01-02T03:04:05Z"),
                                             ("2999-01-01T00:00:00Z", None), ("ieri", None)])
def test_la_data_della_via_d_emergenza_si_porta_in_var_senza_ringiovanire(b, vecchio, atteso):
    (b.repo / ".env").write_text("VPS1777_REQUIRE_COSIGN=0\n")
    (b.ob / v._COSIGN_BYPASS_MARKER).write_text(vecchio)
    voce = v.cosign_bypass_status(b.repo)
    assert not (b.ob / v._COSIGN_BYPASS_MARKER).exists()
    assert voce["last_rotated"] == atteso if atteso else voce["age_days"] == 0
    assert (b.repo / "var" / v._COSIGN_BYPASS_MARKER).read_text().strip() <= v.now_iso()


@pytest.mark.parametrize("nome, leggi", [("ultimo-esito", lambda r: v._leggi_da_backups(r, "ultimo-esito")),
                                         (".ultima-copia-fuori", v.eta_copia_fuori)])
def test_una_fifo_fra_i_backup_non_appende_il_controllo(b, nome, leggi):
    (b.repo / "backups").mkdir()
    os.mkfifo(b.repo / "backups" / nome)
    with contextlib.suppress(OSError):
        assert entro(5, lambda: leggi(b.repo)) is None


# ── la porta resta chiusa ────────────────────────────────────────────────────

def test_nessun_altro_punto_della_cli_tocca_la_cartella():
    """`onboarding_dir` la chiama solo `_scambio_radice`; e nessuna stringa compone un percorso con dentro
    `onboarding`, salvo i messaggi, l'elenco delle cartelle di lavoro e il confronto dell'argomento della unit."""
    albero = ast.parse(_CLI.read_text(encoding="utf-8"))
    chiama, compone = set(), set()
    for f in [n for n in ast.walk(albero) if isinstance(n, ast.FunctionDef)]:
        for n in ast.walk(f):
            if isinstance(n, ast.Name) and n.id == "onboarding_dir":
                chiama.add(f.name)
            if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Div) and any(
                    isinstance(x, ast.Constant) and isinstance(x.value, str) and x.value.strip("/").startswith("onboarding")
                    for x in (n.left, n.right)):
                compone.add(f.name)
            if isinstance(n, ast.JoinedStr) and re.search(r"\}/onboarding", ast.unparse(n)):
                compone.add(f.name)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("joinpath", "join") and any(
                    isinstance(x, ast.Constant) and "onboarding" in str(x.value) for x in n.args):
                compone.add(f.name)
    assert chiama == {"_scambio_radice"}
    assert compone == {"onboarding_dir", "_intent_letto_e_tolto"}
