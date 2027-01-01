"""La «Disinstallazione» nomina tutto ciò che l'installazione lascia (06/12/2026).

Un lettore esterno ha installato vps1777 su una macchina vuota seguendo solo le due guide, e poi
l'ha smontato seguendo `docs/INSTALL.md`. Dopo i comandi della guida sulla macchina restavano
due reti Docker, ~2 GB di immagini, la cartella del repo col `.env` e la password admin in chiaro
in `~/.config/vps1777/`. La guida non ne nominava nessuna.

Perché non l'avevamo visto: l'installazione è stata collaudata più volte su macchine vere, la
disinstallazione mai. Di quella sezione avevamo misurato i container e i volumi rimasti (zero),
cioè ciò che i suoi comandi toccano; nessuno aveva contato che cosa NON toccano. E `setup.sh`
aveva imparato a scrivere un file fuori dal repo (H75, la password che non si stampa) senza che
niente legasse quel gesto alla sezione che dice come si torna indietro.

Qui il legame: ciò che l'installazione crea fuori dai container e dai volumi si legge dal codice
(le reti negli overlay, i file scritti in `~/.config/vps1777/`), e la sezione, in italiano e in
inglese, lo deve nominare. Chi aggiunge una rete a un overlay o un file nuovo in quella cartella
trova rosso finché non dice anche come si toglie."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

RADICE = Path(__file__).resolve().parents[2]
SEZIONI = {
    "docs/INSTALL.md": "## Disinstallazione",
    "docs/en/INSTALL.md": "## Uninstalling",
}
# Chi scrive in `~/.config/vps1777/` un file col segreto in chiaro quando l'output non va a un
# terminale. La chiave age sta nella stessa cartella ma non è un residuo: è ciò che NON va tolto.
SCRIVONO_FUORI_DAL_REPO = ("setup.sh", "deploy.sh", "tools/rotate-secret.sh")
_FILE_COL_SEGRETO = re.compile(r'f="\$dir/([a-z][a-z-]*)-\$\(date ')


def _sezione(percorso: str) -> str:
    testo = (RADICE / percorso).read_text(encoding="utf-8")
    titolo = SEZIONI[percorso]
    assert testo.count(titolo + "\n") == 1, f"{percorso}: la sezione «{titolo}» non c'è, o c'è due volte"
    dopo = testo.split(titolo + "\n", 1)[1]
    return re.split(r"^## ", dopo, maxsplit=1, flags=re.M)[0]


def _progetto() -> str:
    return yaml.safe_load((RADICE / "compose.yaml").read_text(encoding="utf-8"))["name"]


def _overlay_che_creano_reti() -> dict[str, list[str]]:
    """Per ogni overlay, le reti che fa nascere e che un `down` senza `-f` non conosce: quelle
    che dichiara, e `default` se ha un servizio senza reti sue."""
    trovati: dict[str, list[str]] = {}
    for f in sorted(RADICE.glob("compose.*.yaml")):
        modello = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        reti = sorted((modello.get("networks") or {}).keys())
        servizi = modello.get("services") or {}
        if any(isinstance(s, dict) and "networks" not in s and "network_mode" not in s
               and ("image" in s or "build" in s) for s in servizi.values()):
            reti.append("default")
        if reti:
            trovati[f.name] = reti
    return trovati


def _file_col_segreto() -> set[str]:
    nomi: set[str] = set()
    for f in SCRIVONO_FUORI_DAL_REPO:
        nomi |= set(_FILE_COL_SEGRETO.findall((RADICE / f).read_text(encoding="utf-8")))
    return nomi


def test_il_codice_e_ancora_quello_che_questa_prova_sa_leggere():
    """Se queste due letture tornano vuote la prova qui sotto è verde a vuoto: la forma del
    codice è cambiata e va riguardata lei."""
    assert _file_col_segreto() >= {"admin-password", "gateway-secret"}
    overlay = _overlay_che_creano_reti()
    assert "funnel" in overlay.get("compose.ingress.tailscale.yaml", [])
    # fino al 22/12/2026 anche il backup creava una rete, `default`: ora non ne ha nessuna
    assert "compose.ops.backup.yaml" not in overlay


@pytest.mark.parametrize("percorso", sorted(SEZIONI))
def test_le_reti_degli_overlay_si_tolgono_senza_indovinare_l_ingresso(percorso):
    """`down --remove-orphans` toglie i container orfani, non le reti orfane (misurato il
    06/12/2026 con un progetto di prova, Docker 29.9.1). La sezione le toglie per etichetta di
    progetto, che vale qualunque overlay sia stato usato."""
    assert _overlay_che_creano_reti(), "nessun overlay crea reti: questa prova non serve più"
    sezione = _sezione(percorso)
    assert f"--filter label=com.docker.compose.project={_progetto()}" in sezione, percorso
    assert "docker network rm" in sezione, percorso


@pytest.mark.parametrize("percorso", sorted(SEZIONI))
def test_ogni_file_col_segreto_in_chiaro_e_nominato_e_la_chiave_dei_backup_no(percorso):
    sezione = _sezione(percorso)
    for nome in sorted(_file_col_segreto()):
        assert f"~/.config/vps1777/{nome}-*.txt" in sezione, (
            f"{percorso}: l'installazione può lasciare ~/.config/vps1777/{nome}-<data>.txt in "
            "chiaro, e la sezione non dice di cancellarlo")
    # la stessa cartella tiene la chiave privata dei backup: la sezione la nomina per salvarla,
    # e non insegna mai a cancellare la cartella intera
    assert "age-key.txt" in sezione, percorso
    assert not re.search(r"rm\s+-[a-zA-Z]*r[a-zA-Z]*\s+\S*\.config/vps1777/?(\s|$)", sezione, flags=re.M), (
        f"{percorso}: cancellare tutta ~/.config/vps1777 porta via la chiave dei backup")


def _volumi_degli_overlay() -> set[str]:
    return {v for f in RADICE.glob("compose.*.yaml")
            for v in ((yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("volumes") or {})}


@pytest.mark.parametrize("percorso", [*sorted(SEZIONI), "docs/TROUBLESHOOTING.md", "docs/en/TROUBLESHOOTING.md"])
def test_i_volumi_degli_overlay_si_tolgono_per_etichetta(percorso):
    """`down -v` toglie solo i volumi di compose.yaml. Restavano le chiavi dei certificati di Caddy, gli utenti di
    Portainer e, dal 22/12/2026, il temporaneo dei backup: l'ha visto la prova di rollback in CI, dieci giorni dopo."""
    assert {"caddy-data", "portainer-data", "backup-tmp"} <= _volumi_degli_overlay()
    testo = _sezione(percorso) if percorso in SEZIONI else (RADICE / percorso).read_text(encoding="utf-8")
    dopo = testo.split("docker compose down -v --remove-orphans", 1)[1]
    riga = f"docker volume ls -q --filter label=com.docker.compose.project={_progetto()} | xargs -r docker volume rm"
    assert riga in dopo.split("```", 1)[0], percorso


@pytest.mark.parametrize("percorso", sorted(SEZIONI))
def test_le_immagini_e_la_cartella_del_repo_sono_nominate(percorso):
    sezione = _sezione(percorso)
    assert "docker image prune" in sezione, percorso
    assert "`.env`" in sezione, f"{percorso}: nella cartella del repo resta il .env, e va detto"
