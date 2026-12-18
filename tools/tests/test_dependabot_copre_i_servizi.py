"""Ogni servizio Python è sorvegliato da Dependabot — o il test lo nomina.

🔓 Round-16, rilievo `23cc4783`. `dependabot.yml` copriva github-actions, docker
   e docker-compose: **nessun ecosystem per Python**. Le dipendenze che il
   gateway IMPORTA — non l'immagine base, quelle dentro — non le guardava
   nessuno.

⚠️ E non è igiene: `docs/ARCHITECTURE.md` fa poggiare una delle garanzie più
   forti del prodotto (*l'IP del client non è falsificabile*) sul comportamento
   di `ProxyHeadersMiddleware`, che è un dettaglio interno di **uvicorn** — e
   `services/gateway/pyproject.toml` lo dichiara `>=0.32.0`, senza tetto, su un
   pacchetto in 0.x.

🔑 Il test guarda la RELAZIONE, non una lista: «esiste un servizio con un
   pyproject che nessun ecosystem copre?». Una lista scritta a mano invecchia
   in silenzio al primo servizio nuovo; questa domanda no.
"""
from __future__ import annotations

import re
from pathlib import Path

# 🔴 STDLIB-ONLY, e la prima versione NON lo era. Usavo `pytest.importorskip("yaml")`
#   con questo motivo: «in CI c'è (`uv run --with pyyaml`), e uno skip qui non è un
#   verde». **Era falso**: la CI esegue questa suite con `uvx pytest tools/tests/`
#   (ci.yml:177), che è stdlib-only — quindi il test veniva SALTATO, e uno skip si
#   legge come un pass. *Ho scritto una frase falsa dentro la ragione dello skip:
#   la parte che serviva a rassicurare era proprio quella sbagliata.*
#   Trovato da `abdd732a` revisionando, non da me.
# 🔑 Quindi niente pyyaml: leggo il file con un parser MINIMO che capisce SOLO la
#   forma che usiamo — e che **fallisce rumorosamente** se la forma cambia,
#   invece di restituire meno e passare.

RADICE = Path(__file__).resolve().parents[2]
DEPENDABOT = RADICE / ".github" / "dependabot.yml"
SERVIZI = RADICE / "services"


def _blocchi_updates(testo: str) -> list[dict]:
    """Parser minimo di `updates:` — SOLO la forma che usiamo.

    ⚠️ Capisce `- package-ecosystem: X`, `directory: /y` e `directories:` con la
    lista a trattini. **Non è un parser YAML** e non pretende di esserlo: se il
    file passasse a un'altra forma (ancore, flow-style, chiavi annidate), questo
    lo direbbe restituendo zero blocchi — e il test sotto fallisce su quello,
    invece di dichiarare «coperto» per non aver capito.
    """
    blocchi: list[dict] = []
    corrente: dict | None = None
    in_dirs = False
    for riga in testo.splitlines():
        if re.match(r"\s*#", riga) or not riga.strip():
            continue
        m = re.match(r"\s*-\s*package-ecosystem:\s*[\"']?([\w-]+)", riga)
        if m:
            corrente = {"eco": m.group(1), "dirs": []}
            blocchi.append(corrente)
            in_dirs = False
            continue
        if corrente is None:
            continue
        m = re.match(r"\s*directory:\s*[\"']?([^\s\"']+)", riga)
        if m:
            corrente["dirs"].append(m.group(1))
            in_dirs = False
            continue
        if re.match(r"\s*directories:\s*$", riga):
            in_dirs = True
            continue
        if in_dirs:
            m = re.match(r"\s*-\s*[\"']?([^\s\"']+)", riga)
            if m:
                corrente["dirs"].append(m.group(1))
            else:
                in_dirs = False
    return blocchi


def _coperte() -> set[str]:
    """Le directory coperte da un ecosystem Python, normalizzate."""
    blocchi = _blocchi_updates(DEPENDABOT.read_text(encoding="utf-8"))
    assert blocchi, (
        "il parser minimo non ha capito NESSUN blocco `updates`: o il file ha "
        "cambiato forma, o la sonda è cieca. In entrambi i casi NON è un verde.")
    return {d.strip("/") for b in blocchi if b["eco"] in ("uv", "pip") for d in b["dirs"]}


def test_ogni_servizio_con_pyproject_e_sorvegliato():
    servizi = {f"services/{p.parent.name}"
               for p in SERVIZI.glob("*/pyproject.toml")}
    assert servizi, "nessun servizio con pyproject trovato: il test non ha guardato niente"
    scoperti = sorted(servizi - _coperte())
    assert not scoperti, (
        f"servizi Python che NESSUN ecosystem Dependabot copre: {scoperti}. "
        "Le loro dipendenze possono avanzare senza che nessuno lo veda — ed è "
        "il rilievo 23cc4783."
    )


def test_la_sonda_SA_DIRE_DI_NO():
    """Controprova: se la copertura sparisse, il test sopra fallirebbe?

    Senza questa, `_coperte()` potrebbe restituire tutto e il verde non
    distinguerebbe «coperti» da «la sonda non guarda».
    """
    coperte = _coperte()
    assert coperte, "zero directory coperte: o la config è vuota, o la sonda è cieca"
    assert "services/inventato-che-non-esiste" not in coperte


def test_i_major_NON_entrano_da_soli():
    """Un major che entra da solo in un servizio che regge una garanzia di
    sicurezza è esattamente ciò che non vogliamo — la stessa scelta già fatta
    per le action (#48/#49) e per le immagini."""
    blocchi = _blocchi_updates(DEPENDABOT.read_text(encoding="utf-8"))
    py = [b for b in blocchi if b["eco"] in ("uv", "pip")]
    assert py, "nessun ecosystem Python: vedi il test sopra"
    for u in py:
        # il blocco `ignore` lo cerco nel testo del file: il parser minimo non
        # scende nei sotto-blocchi, e fingere che lo faccia sarebbe peggio.
        testo = DEPENDABOT.read_text(encoding="utf-8")
        coda = testo[testo.index(f"package-ecosystem: {u['eco']}"):]
        assert "version-update:semver-major" in coda, (
            "l'ecosystem Python non ignora i major: entrerebbero da soli")


def test_nessun_blocco_duplicato_stessa_coppia_ecosistema_directory():
    """GitHub rifiuta l'INTERO dependabot.yml se due blocchi coprono la stessa
    coppia (ecosystem, directory) — ma lo dice solo DOPO il merge, con un
    check-run che nessun gate di PR vede. Successo il 01/09/2026 (#255): un
    secondo blocco `uv` aggiunto in testa senza vedere quello in fondo — e il
    duplicato era anche PEGGIO dell'originale, perché non portava l'esclusione
    del pin intenzionale notebooklm-mcp-cli. Con il file rifiutato, dependabot
    è SPENTO su tutto: azioni, immagini, Python. Questo test lo dice in CI."""
    blocchi = _blocchi_updates(DEPENDABOT.read_text(encoding="utf-8"))
    assert blocchi, "parser cieco: non è un verde (stessa regola di _coperte)"
    viste: set[tuple[str, str]] = set()
    for b in blocchi:
        for d in b["dirs"]:
            chiave = (b["eco"], d.strip("/"))
            assert chiave not in viste, (
                f"blocchi duplicati per {chiave}: GitHub rifiuterebbe l'INTERO file "
                f"e dependabot resterebbe spento su tutto")
            viste.add(chiave)


def _blocchi_col_testo() -> list[tuple[dict, str]]:
    """Ogni blocco `updates` col SUO testo (fino al blocco dopo), per guardare gli `ignore`."""
    testo = DEPENDABOT.read_text(encoding="utf-8")
    inizi = [m.start() for m in re.finditer(r"(?m)^\s*-\s*package-ecosystem:", testo)]
    blocchi = _blocchi_updates(testo)
    assert len(inizi) == len(blocchi) and blocchi
    return [(b, testo[i:j]) for b, i, j in zip(blocchi, inizi, inizi[1:] + [len(testo)])]


def test_i_minor_di_httpx_si_ignorano_solo_nel_bot():
    """python-telegram-bot fissa un tetto a httpx: nel bot i minor di httpx non si inseguono,
    altrimenti l'esecuzione settimanale è rossa (14/12/2026). Ma l'ignore deve stare nel
    blocco del SOLO bot: in un blocco che copre anche il gateway toglierebbe gli aggiornamenti
    di httpx a un servizio che regge garanzie di sicurezza."""
    senza_commenti = lambda t: "\n".join(r for r in t.splitlines() if not r.lstrip().startswith("#"))  # noqa: E731
    con_ignore = [b for b, t in _blocchi_col_testo()
                  if b["eco"] == "uv" and re.search(r'dependency-name:\s*"httpx"', senza_commenti(t))]
    assert [sorted(d.strip("/") for d in b["dirs"]) for b in con_ignore] == [["services/nb1777-bot"]]


def test_il_blocco_del_bot_tiene_fuori_i_major_e_lascia_le_patch_di_httpx():
    bot = [t for b, t in _blocchi_col_testo()
           if b["eco"] == "uv" and [d.strip("/") for d in b["dirs"]] == ["services/nb1777-bot"]]
    assert len(bot) == 1
    righe = [r.strip() for r in bot[0].splitlines() if not r.lstrip().startswith("#")]
    i = righe.index('- dependency-name: "httpx"')
    assert righe[i + 1] == 'update-types: ["version-update:semver-minor"]'      # non le patch
    j = righe.index('- dependency-name: "*"')
    assert righe[j + 1] == 'update-types: ["version-update:semver-major"]'


# La versione di python-telegram-bot per cui l'ignore di httpx è stato VERIFICATO: su PyPI la
# 22.8 dichiara `httpx<0.29,>=0.27` (letto il 14/12/2026). Il lock non riporta quel tetto, ma
# riporta la versione: quando Dependabot la alza, la prova qui sotto diventa rossa e chiede
# di guardare. Senza, l'ignore resterebbe per sempre e httpx nel bot si fermerebbe in silenzio.
PTB_VERIFICATA = "22.8"


def _versione_nel_lock(servizio: str, pacchetto: str) -> str:
    lock = (SERVIZI / servizio / "uv.lock").read_text(encoding="utf-8")
    m = re.search(rf'(?m)^name = "{re.escape(pacchetto)}"\nversion = "([^"]+)"', lock)
    assert m, f"{pacchetto} non è nel lock di {servizio}: la prova non ha guardato niente"
    return m.group(1)


def test_l_ignore_di_httpx_vale_per_la_versione_di_python_telegram_bot_verificata():
    testo = DEPENDABOT.read_text(encoding="utf-8")
    c_e_l_ignore = any(r.strip() == '- dependency-name: "httpx"' for r in testo.splitlines())
    if not c_e_l_ignore:
        return                      # l'ignore è stato tolto: non c'è più niente da tenere vero
    nel_lock = _versione_nel_lock("nb1777-bot", "python-telegram-bot")
    assert nel_lock == PTB_VERIFICATA, (
        f"python-telegram-bot nel lock del bot è la {nel_lock}; l'ignore dei minor di httpx in "
        f".github/dependabot.yml è stato verificato per la {PTB_VERIFICATA}. Guarda su PyPI che "
        "cosa dichiara la versione nuova per httpx: se ammette il minor successivo, TOGLI "
        "l'ignore (e questa prova con le due sopra); se no, aggiorna PTB_VERIFICATA.")


def test_la_lettura_del_lock_sa_dire_di_no():
    import pytest
    with pytest.raises(AssertionError):
        _versione_nel_lock("nb1777-bot", "pacchetto-inventato-che-non-esiste")

