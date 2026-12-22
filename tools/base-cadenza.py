#!/usr/bin/env python3
"""Le immagini base fissate per digest sono rimaste indietro? (23/11/2026)

Le basi dei Dockerfile sono fissate col digest (#338): un tag ripuntato a monte non entra. Il prezzo
è che la base invecchia se nessuno sposta il digest. Dovrebbe farlo Dependabot ogni settimana, ma dal
27/09 al 21/11/2026 non ha mai proposto quello di `python:3.12-slim` (solo Caddy), e nessuno lo
vedeva: l'ha mostrato una scansione, due mesi dopo. Questo script lo misura: per ogni `FROM
nome:tag@sha256:…` chiede al registro il digest corrente di quel tag; se è diverso E il digest
fissato è nel repo da più di SOGLIA_GIORNI, la base è indietro. Lo lancia rebuild-mensile.yml, che
apre una issue. Non aggiorna niente da sé.

La soglia c'è perché la base a monte viene ricostruita spesso: «diverso da oggi» è normale per
qualche giorno, non per un mese e mezzo (sei giri mancati di Dependabot).

`--overlay` (21/12/2026) guarda invece le immagini di TERZI negli overlay compose (Caddy, cloudflared,
Portainer; fino al 22/12/2026 anche l'alpine del backup): Dependabot non legge quei file, e Renovate, configurato dal 1° ottobre, non è mai
stato installato: in 80 giorni nessuna PR, e Caddy è rimasto indietro di 168 vulnerabilità corrette.
Lo lancia immagini-di-terzi.yml ogni settimana, con una soglia più corta. Un tag di versione PIENA
(cloudflared:2026.12.2) non si sposta mai: per quelli il confronto è con `latest`. E un ramo di
alpine fuori supporto non si sposta più: «in pari» lì vuol dire abbandonato, quindi se ne legge la
data di fine (il 21/12/2026 alpine:3.20 era in pari, e senza correzioni dal 1° aprile). Vale anche
per il `FROM alpine` di services/backup, che guarda il giro dei Dockerfile.

Uscita: 0 = in pari, o diverso da poco · 1 = almeno una base indietro oltre la soglia ·
2 = non misurabile (registro irraggiungibile, nessuna base trovata, data del pin ignota).
Stdlib: gira su un runner nudo. Solo Docker Hub (`nome` o `chi/nome`): di altri registri non indovina.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

SOGLIA_GIORNI = 45
SOGLIA_OVERLAY = 30
_RADICE = Path(__file__).resolve().parents[1]
_FROM = re.compile(r"^FROM\s+([a-z0-9._/-]+):([A-Za-z0-9._-]+)@(sha256:[0-9a-f]{64})", re.M)
_IMAGE = re.compile(r"^\s*image:\s*([a-z0-9._/-]+):([A-Za-z0-9._-]+)@(sha256:[0-9a-f]{64})", re.M)
_VERSIONE_PIENA = re.compile(r"v?\d+\.\d+\.\d+")
_ACCETTA = ", ".join(["application/vnd.oci.image.index.v1+json",
                      "application/vnd.docker.distribution.manifest.list.v2+json",
                      "application/vnd.oci.image.manifest.v1+json",
                      "application/vnd.docker.distribution.manifest.v2+json"])


def basi(radice: Path, *, overlay: bool = False) -> dict[tuple[str, str, str], list[str]]:
    """{(nome, tag, digest): [file che lo usano]}: i Dockerfile, o gli overlay compose."""
    trovate: dict[tuple[str, str, str], list[str]] = {}
    modello, forma = ("compose.*.yaml", _IMAGE) if overlay else ("services/*/Dockerfile", _FROM)
    for f in sorted(radice.glob(modello)):
        for chiave in forma.findall(f.read_text(encoding="utf-8")):
            dove = trovate.setdefault(chiave, [])
            if str(f.relative_to(radice)) not in dove:
                dove.append(str(f.relative_to(radice)))
    return trovate


def tag_da_guardare(tag: str) -> str:
    """Un tag di versione piena resta fermo per sempre: ciò che si muove è `latest`."""
    return "latest" if _VERSIONE_PIENA.fullmatch(tag) else tag


def digest_corrente(nome: str, tag: str) -> str:
    """Il digest che Docker Hub dà OGGI a quel tag."""
    if nome.count("/") > 1 or "." in nome.split("/")[0]:
        raise ValueError(f"{nome}: non è un'immagine di Docker Hub, non so chiederla")
    repo = nome if "/" in nome else f"library/{nome}"
    with urllib.request.urlopen(
            f"https://auth.docker.io/token?service=registry.docker.io&scope=repository:{repo}:pull", timeout=30) as r:
        gettone = json.loads(r.read(1024 * 1024))["token"]
    rich = urllib.request.Request(f"https://registry-1.docker.io/v2/{repo}/manifests/{tag}", method="HEAD",
                                  headers={"Authorization": f"Bearer {gettone}", "Accept": _ACCETTA})
    with urllib.request.urlopen(rich, timeout=30) as r:
        d = r.headers.get("Docker-Content-Digest", "")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", d):
        raise ValueError(f"{nome}:{tag}: il registro non ha dato un digest leggibile")
    return d


def fine_supporto(nome: str, tag: str) -> dt.date | None:
    """La fine del supporto del ramo, per chi la pubblica in una forma leggibile (alpine); None per gli altri."""
    if nome != "alpine":
        return None
    with urllib.request.urlopen("https://alpinelinux.org/releases.json", timeout=30) as r:
        rami = {b["rel_branch"]: b.get("eol_date") for b in json.loads(r.read(4 * 1024 * 1024))["release_branches"]}
    ramo = "v" + ".".join(tag.split(".")[:2])
    if not rami.get(ramo):
        raise ValueError(f"alpine:{tag}: non trovo la fine del supporto del ramo {ramo}")
    return dt.date.fromisoformat(rami[ramo])


def fissato_il(radice: Path, digest: str, file: str) -> dt.date:
    """La data del commit più vecchio che ha quel digest in quel file (serve la storia intera)."""
    esito = subprocess.run(["git", "-C", str(radice), "log", "--format=%cs", "-S", digest, "--", file],
                           capture_output=True, text=True, timeout=60, check=False)
    date = esito.stdout.split()
    if esito.returncode != 0 or not date:
        raise ValueError(f"{file}: non trovo nella storia di git quando è entrato {digest[:19]}…")
    return dt.date.fromisoformat(date[-1])


def verdetto(trovate, corrente, entrato, *, oggi: dt.date, soglia: int = SOGLIA_GIORNI,
             cosa: str = "Dockerfile", scade=lambda nome, tag: None) -> tuple[int, list[str]]:
    """`corrente(nome, tag)` e `entrato(digest, file)` sono passati da fuori: i test li fingono."""
    if not trovate:
        raise ValueError(f"nessuna immagine `nome:tag@sha256:…` nei {cosa}: non ho misurato niente")
    righe, indietro = [], False
    for (nome, tag, digest), dove in sorted(trovate.items()):
        fine = scade(nome, tag)
        if fine is not None and fine < oggi:
            indietro = True
            righe.append(f"{nome}:{tag} FUORI SUPPORTO dal {fine}: il ramo non riceve più correzioni, "
                         f"si passa a uno mantenuto ({', '.join(dove)}).")
            continue
        guardato = tag_da_guardare(tag)
        ora = corrente(nome, guardato)
        if ora == digest:
            righe.append(f"{nome}:{tag} in pari ({len(dove)} {cosa}).")
            continue
        giorni = (oggi - entrato(digest, dove[0])).days
        oltre = giorni > soglia
        indietro = indietro or oltre
        righe.append(f"{nome}:{tag} fissata a {digest[:19]}… da {giorni} giorni; il registro oggi dà {ora[:19]}… "
                     + (f"(tag {guardato}) " if guardato != tag else "")
                     + (f"INDIETRO oltre la soglia di {soglia} giorni" if oltre
                        else f"sotto la soglia di {soglia} giorni") + f" ({', '.join(dove)}).")
    return (1 if indietro else 0), righe


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--radice", default=str(_RADICE))
    ap.add_argument("--oggi", default="", help="AAAA-MM-GG (default: oggi in UTC)")
    ap.add_argument("--overlay", action="store_true", help="le immagini di terzi negli overlay compose")
    a = ap.parse_args(argv)
    radice = Path(a.radice)
    try:
        oggi = dt.date.fromisoformat(a.oggi) if a.oggi else dt.datetime.now(dt.timezone.utc).date()
        rc, righe = verdetto(basi(radice, overlay=a.overlay), digest_corrente, lambda d, f: fissato_il(radice, d, f),
                             oggi=oggi, soglia=SOGLIA_OVERLAY if a.overlay else SOGLIA_GIORNI,
                             cosa="overlay" if a.overlay else "Dockerfile", scade=fine_supporto)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"base-cadenza: non misurabile ({exc})")
        return 2
    print("\n".join(righe))
    return rc


if __name__ == "__main__":
    sys.exit(main())
