"""Il container di backup gira stretto (H82, 13/10/2026): no-new-privileges, tre capability
misurate, repo in sola lettura. Dal 22/12/2026, con l'immagine del progetto: nessuna rete e rootfs
in sola lettura. Qui si legge la configurazione; che così il backup parta davvero, dal cron, lo
prova `test-immagine-backup.sh`, che accende il container.

Resta root, perché crond lo vuole e i volumi sono di utenti diversi. Le capability sono quelle
misurate sulla VPS di riferimento con un backup vero e un lavoro di cron vero:

    CHOWN, DAC_OVERRIDE, DAC_READ_SEARCH, FOWNER, SETUID, SETGID   backup ok, cron parte
    DAC_OVERRIDE, SETUID, SETGID                                   backup ok, cron parte
    DAC_OVERRIDE                                                   backup ok, cron NON parte

L'ultima riga è il motivo di questo file: togliere SETUID o SETGID «perché il backup a mano
funziona» spegne in silenzio il backup delle 03:00. E aggiungerne una «per sicurezza» allarga
un container che legge tutti i volumi e i secret.
"""
from __future__ import annotations

from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]


def _backup() -> dict:
    c = yaml.safe_load((REPO / "compose.ops.backup.yaml").read_text(encoding="utf-8"))
    return c["services"]["backup"]


def test_niente_nuovi_privilegi_e_tutte_le_capability_tolte():
    b = _backup()
    assert "no-new-privileges:true" in (b.get("security_opt") or [])
    assert b.get("cap_drop") == ["ALL"]


def test_le_capability_sono_esattamente_le_tre_misurate():
    assert sorted(_backup().get("cap_add") or []) == ["DAC_OVERRIDE", "SETGID", "SETUID"], (
        "senza SETUID/SETGID crond non lancia il lavoro delle 03:00 (misurato il 13/10); "
        "una in più va misurata prima, non aggiunta")


def test_il_repo_si_monta_in_sola_lettura_e_backups_a_parte():
    vol = _backup()["volumes"]
    repo = [v for v in vol if isinstance(v, str) and v.split(":")[1:2] == ["/vps1777"]]
    assert repo == [".:/vps1777:ro"], repo
    assert "./backups:/backups:rw" in vol


def test_niente_rete_e_rootfs_in_sola_lettura():
    b = _backup()
    assert b.get("network_mode") == "none", "il backup legge volumi e scrive in /backups: nessuna rete"
    assert not b.get("networks") and not b.get("ports")
    assert b.get("read_only") is True
    assert [t.split(":")[0] for t in b.get("tmpfs") or []] == ["/cron"], (
        "/tmp non va in memoria: il dump dell'archivio pesa GB")


def test_i_dump_in_chiaro_stanno_in_un_volume_col_nome():
    """Uno anonimo, dopo il `down` di restore.sh, resta orfano coi segreti dentro (22/12/2026)."""
    c = yaml.safe_load((REPO / "compose.ops.backup.yaml").read_text(encoding="utf-8"))
    assert "backup-tmp:/tmp" in c["services"]["backup"]["volumes"]
    assert "backup-tmp" in c["volumes"]


def test_all_avvio_non_si_installa_niente():
    """Senza rete e col rootfs in sola lettura un `apk add` fermerebbe il container: gli strumenti
    li porta l'immagine, e lo script controlla che ci siano."""
    codice = "\n".join(r for r in (REPO / "tools" / "backup-container-setup.sh").read_text(encoding="utf-8")
                       .splitlines() if not r.lstrip().startswith("#"))
    assert "apk " not in codice
    # la riga del FROM a parte: i nomi si cercano nella riga che installa
    installa = next(r for r in (REPO / "services" / "backup" / "Dockerfile").read_text(encoding="utf-8")
                    .splitlines() if r.startswith("RUN apk"))
    for strumento, pacchetto in {"age": "age", "bash": "bash", "zstd": "zstd", "sqlite3": "sqlite"}.items():
        assert f" {strumento} " in codice.split("for strumento in", 1)[1].split("\n", 1)[0].replace(";", " ")
        assert pacchetto in installa.split("apk add", 1)[1].split()


def test_la_build_locale_la_costruisce_e_a_feature_spenta_non_parte():
    b = yaml.safe_load((REPO / "compose.build.yaml").read_text(encoding="utf-8"))["services"]["backup"]
    assert b["build"]["context"] == "./services/backup"
    assert b["profiles"] == _backup()["profiles"], "senza il profilo partirebbe anche a feature spenta"
    tetti = ("mem_limit", "cpus", "pids_limit")
    assert [b.get(t) for t in tetti] == [_backup()[t] for t in tetti], (
        "ogni definizione porta i suoi tetti (SIC-06): questo file si può accendere anche senza l'overlay")


def test_backup_sh_non_scrive_nel_repo():
    """Il repo è :ro: se backup.sh tornasse a scrivere sotto di sé fallirebbe solo di notte.
    Scrive in $TMP (mktemp) e in $BACKUP_DIR, che nel container è /backups."""
    testo = (REPO / "tools" / "backup.sh").read_text(encoding="utf-8")
    assert 'BACKUP_DIR="${BACKUP_DIR:-$REPO_ROOT/backups}"' in testo
    env = _backup().get("environment") or {}
    assert env.get("BACKUP_DIR") == "/backups"
