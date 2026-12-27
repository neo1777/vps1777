"""Una porta dichiarata in `ports:` deve potersi pubblicare davvero (04/12/2026).

DA UNA RETE `internal` UNA PORTA NON SI PUBBLICA: Docker accetta la direttiva e non la applica,
in silenzio. È costato un'ora e quaranta di gateway irraggiungibile (27/07/2026, la rete
`funnel`), e una seconda volta è rimasto per due mesi scritto come «difetto aperto» nel commento
di un overlay: Portainer stava solo su `backend`, la porta 127.0.0.1:9443 non esisteva, e la
documentazione prometteva un tunnel SSH che non trovava niente. L'ha ritrovato un lettore esterno.

Il meccanismo è stato misurato con due contenitori minimi il 04/12/2026: su una sola rete interna
`docker port` è vuoto; aggiungendo un ponte col masquerade spento la porta c'è e l'uscita verso
Internet resta chiusa.

Qui la regola per ogni file compose del repo: un servizio che dichiara `ports:` sta su almeno
una rete che non è `internal`. E chi pubblica sul loopback lo fa scrivendo l'indirizzo."""
from __future__ import annotations

from pathlib import Path

import yaml

RADICE = Path(__file__).resolve().parents[2]
BASE = "compose.yaml"
# Gli overlay che non si usano mai da soli: con chi vengono lanciati. `compose.onboarding.yaml`
# lo aggiungono gli installatori SOLO insieme a Caddy o a Cloudflare (deploy.sh, engine.py), che
# mettono il gateway sulla rete `ingress`: la regola va guardata su ognuna delle due coppie.
SEMPRE_INSIEME_A = {
    "compose.onboarding.yaml": ("compose.ingress.caddy.yaml", "compose.ingress.cloudflared.yaml"),
}


def _carica(nome: str) -> dict:
    return yaml.safe_load((RADICE / nome).read_text(encoding="utf-8")) or {}


def _reti_interne(*documenti: dict) -> set[str]:
    return {nome for d in documenti for nome, def_ in (d.get("networks") or {}).items()
            if isinstance(def_, dict) and def_.get("internal") is True}


def _reti_del_servizio(nome: str, servizio: dict, base: dict) -> set[str]:
    """Le reti del servizio: quelle scritte nell'overlay più quelle che ha già nel file base
    (compose le unisce). Senza `networks:` da nessuna parte sta sulla rete di default."""
    reti = set(servizio.get("networks") or [])
    reti |= set(((base.get("services") or {}).get(nome) or {}).get("networks") or [])
    return reti or {"default"}


def _servizi_con_porte():
    base = _carica(BASE)
    for percorso in sorted(RADICE.glob("compose*.yaml")):
        documento = _carica(percorso.name)
        for compagno in SEMPRE_INSIEME_A.get(percorso.name, (None,)):
            altro = _carica(compagno) if compagno else {}
            interne = _reti_interne(base, documento, altro)
            for nome, servizio in (documento.get("services") or {}).items():
                if isinstance(servizio, dict) and servizio.get("ports"):
                    reti = _reti_del_servizio(nome, servizio, base)
                    reti |= set(((altro.get("services") or {}).get(nome) or {}).get("networks") or [])
                    yield f"{percorso.name}{' + ' + compagno if compagno else ''}", nome, servizio, reti, interne


def test_la_lettura_trova_i_servizi_con_porte():
    trovati = {(f, n) for f, n, *_ in _servizi_con_porte()}
    assert ("compose.ops.portainer.yaml", "portainer") in trovati
    assert ("compose.ingress.tailscale.yaml", "gateway") in trovati


def test_chi_dichiara_una_porta_sta_su_una_rete_che_la_puo_pubblicare():
    sbagliati = [f"{f}: {n} (reti: {sorted(reti)})"
                 for f, n, _s, reti, interne in _servizi_con_porte() if reti <= interne]
    assert not sbagliati, (
        "servizi con `ports:` ma solo su reti `internal`: Docker non pubblica la porta e non lo "
        f"dice. Serve una rete ponte col masquerade spento, come `funnel`: {sbagliati}")


def test_i_compagni_dichiarati_sono_quelli_che_gli_installatori_usano():
    """`SEMPRE_INSIEME_A` è una dichiarazione: la tiene vera il testo di deploy.sh."""
    deploy = (RADICE / "deploy.sh").read_text(encoding="utf-8")
    assert "-f compose.ingress.${INGRESS}.yaml -f compose.onboarding.yaml" in deploy
    for compagni in SEMPRE_INSIEME_A.values():
        assert all((RADICE / c).is_file() for c in compagni)


def test_portainer_pubblica_solo_sul_loopback_e_la_sua_rete_non_ha_uscita():
    documento = _carica("compose.ops.portainer.yaml")
    porte = documento["services"]["portainer"]["ports"]
    assert porte and all(str(p).startswith("127.0.0.1:") for p in porte), porte
    gestione = documento["networks"]["gestione"]
    assert gestione.get("internal") is not True
    assert gestione["driver_opts"]["com.docker.network.bridge.enable_ip_masquerade"] == "false"


def test_nessun_altro_contenitore_raggiunge_portainer():
    """Ha il socket di Docker: chi entra nella sua pagina comanda la macchina. Sulla rete sua non c'è nessuno."""
    assert _carica("compose.ops.portainer.yaml")["services"]["portainer"]["networks"] == ["gestione"]
    altri = [(f.name, nome) for f in RADICE.glob("compose*.yaml") for nome, s in (_carica(f.name).get("services") or {}).items()
             if nome != "portainer" and "gestione" in (s.get("networks") or [])]
    assert altri == []
