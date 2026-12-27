"""Chi passa da un ingresso non è «interno», qualunque indirizzo mostri (27/12/2026).

Docker, su una rete senza IPv6, consegna i collegamenti IPv6 con l'indirizzo della propria rete: dietro Caddy
un cliente IPv6 di Internet arrivava al gateway come 172.x, e passava il controllo di rete delle rotte interne
(restava il segreto). L'ingresso scrive sempre `X-Forwarded-For`; chi parla col gateway da dentro non lo manda.
"""
from __future__ import annotations

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app import routes as routes_mod
from app import settings as settings_mod

SEGRETO = "0123456789abcdef" + "fedcba9876543210"          # finto


@pytest.fixture
def dentro(tmp_path, monkeypatch):
    for nome, valore in {
        "GATEWAY_PUBLIC_BASE": "https://gateway.example.invalid", "GATEWAY_SECRET": SEGRETO, "GATEWAY_UPSTREAMS": "",
        "OAUTH_SIGNING_SECRET": "s" * 48, "AUDIT_LOG_PATH": str(tmp_path / "audit.jsonl"),
        "ONBOARDING_DIR": str(tmp_path / "onboarding"), "ARCHIVE_DB_DIR": str(tmp_path / "db"),
    }.items():
        monkeypatch.setenv(nome, valore)
    for nome in ("GATEWAY_SECRET_FILE", "OAUTH_SIGNING_SECRET_FILE", "OAUTH_PWD_HASH_FILE", "ARCHIVE_DESC_SECRET_FILE"):
        monkeypatch.delenv(nome, raising=False)
    settings_mod.get_settings.cache_clear()
    yield TestClient(Starlette(routes=routes_mod.routes), raise_server_exceptions=False, client=("172.18.0.1", 40000))
    settings_mod.get_settings.cache_clear()


@pytest.mark.parametrize("xff", ["172.18.0.1", "127.0.0.1", "", "198.51.100.7"])
def test_attraverso_un_ingresso_la_sonda_profonda_e_vietata(dentro, xff):
    assert dentro.get("/health?deep=1", headers={"X-Forwarded-For": xff}).status_code == 403


def test_da_dentro_la_sonda_profonda_risponde_ancora(dentro):
    assert dentro.get("/health?deep=1").status_code != 403
    assert dentro.get("/health", headers={"X-Forwarded-For": "172.18.0.1"}).status_code == 200


def test_attraverso_un_ingresso_le_rotte_interne_non_esistono_nemmeno_col_segreto(dentro):
    col = {"x-vps1777-internal": SEGRETO}
    assert dentro.get("/internal/notifications", headers=col).status_code == 200
    assert dentro.get("/internal/notifications", headers={**col, "X-Forwarded-For": "172.18.0.1"}).status_code == 404
