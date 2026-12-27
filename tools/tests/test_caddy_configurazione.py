"""Caddy: che cosa scrive nei registri, quando rilegge la configurazione, da dove vede arrivare chi chiama (27/12/2026).

I registri. Il filtro stava nel blocco del sito e copriva solo gli accessi: col gateway spento Caddy scrive
anche un registro degli errori, e lì l'indirizzo col segreto usciva in chiaro. E le intestazioni uscivano
tutte, compreso il `Location` col codice OAuth. Provato col Caddy vero, gateway acceso e spento.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest
import yaml

RADICE = Path(__file__).resolve().parents[2]
COPPIE = [("compose.ingress.caddy.yaml", "ingress/Caddyfile"),
          ("compose.ops.caddy-dns01.yaml", "ingress/Caddyfile.dns01")]


def _attive(file: str) -> str:
    return "\n".join(r for r in (RADICE / file).read_text(encoding="utf-8").splitlines()
                     if not r.lstrip().startswith("#"))


@pytest.mark.parametrize("file", [c[1] for c in COPPIE])
def test_il_filtro_vale_per_ogni_registro_di_caddy(file: str) -> None:
    testo = _attive(file)
    globale = testo[testo.index("{\n"):testo.index("\n}\n")]
    blocco = re.search(r"^\tlog default \{\n(.*?)^\t\}", globale, re.M | re.S)
    assert blocco, f"{file}: il formato dei registri non sta sul registro di fabbrica, nelle opzioni globali"
    righe = [r.strip() for r in blocco.group(1).splitlines()]
    assert "request>headers delete" in righe and "resp_headers delete" in righe
    assert any(r.startswith("request>uri regexp ") for r in righe)
    sito = testo[testo.index("{$CADDY_DOMAIN} {"):]
    assert re.search(r"^\tlog$", sito, re.M), f"{file}: il sito non scrive gli accessi"
    assert testo.count("format ") == 1, f"{file}: un secondo formato scavalcherebbe il filtro"


@pytest.mark.parametrize("comp,file", COPPIE)
def test_un_caddyfile_nuovo_fa_ricreare_caddy(comp: str, file: str) -> None:
    """Il file è montato: se cambia solo lui, `up -d` non ricrea niente e Caddy tiene la configurazione vecchia."""
    atteso = hashlib.sha256((RADICE / file).read_bytes()).hexdigest()[:12]
    servizio = yaml.safe_load((RADICE / comp).read_text(encoding="utf-8"))["services"]["caddy"]
    assert servizio["labels"]["vps1777.caddyfile"] == atteso, (
        f"{file} è cambiato: in {comp} l'etichetta vps1777.caddyfile diventa \"{atteso}\"")


def test_la_rete_ipv6_e_del_solo_caddy_e_nasce_spenta() -> None:
    """Se la rete IPv6 fosse anche del gateway, Caddy lo chiamerebbe in IPv6, da un indirizzo di cui il gateway
    non si fida: ogni cliente avrebbe l'indirizzo di Caddy."""
    c = yaml.safe_load((RADICE / "compose.ingress.caddy.yaml").read_text(encoding="utf-8"))
    assert c["networks"]["porta-caddy"]["enable_ipv6"] == "${CADDY_IPV6:-false}"
    assert [s for s, d in c["services"].items() if "porta-caddy" in (d.get("networks") or [])] == ["caddy"]
    assert "ingress" in c["services"]["caddy"]["networks"]
