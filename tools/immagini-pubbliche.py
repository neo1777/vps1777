#!/usr/bin/env python3
"""Le immagini di un images.lock si scaricano da GHCR senza credenziali? (22/12/2026)

Un pacchetto su GHCR può essere privato (la documentazione dice che ci nasce; quello dei backup,
pubblicato da release.yml, è nato pubblico), e la visibilità si cambia solo a mano, dalla pagina del
pacchetto. Chi installa vps1777 non ha credenziali: con un'immagine privata nel lock, ogni update si
fermerebbe al pull. release.yml lo chiede PRIMA di pubblicare la Release, da qui: le stesse due
richieste che fa Docker (un gettone anonimo, poi il manifesto per digest).

Uso:  python3 tools/immagini-pubbliche.py images.lock
Uscita: 0 = tutte · 1 = almeno una no, o il registro non ha risposto · 2 = lock illeggibile o vuoto.
Stdlib: gira su un runner nudo.
"""
from __future__ import annotations

import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

_RIF = re.compile(r"ghcr\.io/([a-z0-9._/-]+)@(sha256:[0-9a-f]{64})")
_ACCETTA = ", ".join(["application/vnd.oci.image.index.v1+json",
                      "application/vnd.docker.distribution.manifest.list.v2+json",
                      "application/vnd.oci.image.manifest.v1+json",
                      "application/vnd.docker.distribution.manifest.v2+json"])


def _apri(richiesta) -> bytes:
    with urllib.request.urlopen(richiesta, timeout=30) as r:
        return r.read(1024 * 1024)


def perche_no(rif: str, apri=_apri) -> str | None:
    """None se `ghcr.io/…@sha256:…` si legge da anonimi; altrimenti il motivo."""
    m = _RIF.fullmatch(rif)
    if not m:
        return "non ha la forma ghcr.io/…@sha256:…"
    repo, digest = m.groups()
    try:
        gettone = json.loads(apri(f"https://ghcr.io/token?scope=repository:{repo}:pull")).get("token")
        if not gettone:
            return "il registro non ha dato un gettone anonimo"
        apri(urllib.request.Request(f"https://ghcr.io/v2/{repo}/manifests/{digest}",
                                    headers={"Authorization": f"Bearer {gettone}", "Accept": _ACCETTA}))
    except urllib.error.HTTPError as e:
        return f"il registro risponde {e.code}" + (": è privata, o non esiste" if e.code in (401, 403, 404) else "")
    except (OSError, ValueError) as e:
        return f"non ho potuto guardare: {e}"
    return None


def main(argv: list[str], apri=_apri) -> int:
    try:
        lock = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
        voci = sorted(lock.items())
    except (IndexError, OSError, ValueError, AttributeError) as e:
        print(f"lock non leggibile: {e}\nuso: immagini-pubbliche.py images.lock")
        return 2
    if not voci:
        print("lock vuoto: non ho guardato nessuna immagine")
        return 2
    chiuse = []
    for svc, rif in voci:
        motivo = perche_no(str(rif), apri)
        print(f"  {'✓' if motivo is None else '✗'} {svc}" + (f" — {motivo}" if motivo else ""))
        if motivo:
            chiuse.append(svc)
    if chiuse:
        print(f"::error::{len(chiuse)} immagini non si scaricano senza credenziali: {', '.join(chiuse)}")
        print("  cura: sulla pagina del pacchetto (github.com → il profilo → Packages → vps1777-<nome> →\n"
              "        Package settings → Danger Zone → Change visibility) mettila pubblica, poi rilancia\n"
              "        questo workflow sullo stesso tag: il tag non si rifà.")
        return 1
    print(f"tutte e {len(voci)} si scaricano senza credenziali")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
