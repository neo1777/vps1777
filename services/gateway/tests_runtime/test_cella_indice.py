"""P13 (11/10/2026): la cella «per senso» di /admin/archive. Deps del lock (admin vero)."""
from __future__ import annotations

import pytest

from app import admin


def test_da_aggiornare_mostra_numeri_e_comando():
    c = admin._cella_indice({"stato": "da_aggiornare", "messaggi": 266219, "dopo": 1234,
                             "generato": "2026-10-06T01:46:51Z",
                             "cura": "vps1777 indice-notturno --db primario-di-prova"})
    assert "<strong>da aggiornare</strong>" in c and "266219 indicizzati" in c
    assert "1234 righe arrivate dopo" in c and "costruito il 2026-10-06" in c
    assert "indice-notturno --db primario-di-prova" in c


def test_assente_e_l_html_non_passa():
    c = admin._cella_indice({"stato": "assente", "cura": "<script>x</script>"})
    assert "nessun indice" in c and "<script>" not in c and "&lt;script&gt;" in c


# ── la coda delle costruzioni (22/12/2026) ─────────────────────────────────────

def test_la_cella_dice_la_coda_e_l_ultimo_giro():
    c = admin._cella_indice({"stato": "assente", "lavoro": {"in_coda": True, "esito": "a metà",
                                                            "messaggi": 96, "su": 210}})
    assert "<strong>in coda</strong>" in c and "a metà: 96 messaggi su 210" in c
    c = admin._cella_indice({"stato": "allineato", "lavoro": {
        "in_coda": False, "esito": "ucciso", "fallite_di_fila": 3, "quando": "2026-12-22T03:40:00Z",
        "motivo": "<b>x</b>"}})
    assert "2026-12-22: ucciso, 3 di fila" in c and "<b>x" not in c


def test_la_cella_regge_un_esito_senza_numeri_e_uno_illeggibile():
    assert "a metà: 0 messaggi su ?" in admin._cella_indice({"stato": "assente", "lavoro": {"esito": "a metà"}})
    assert "non si legge" in admin._cella_indice({"stato": "assente", "lavoro": {"esito": "esito illeggibile"}})


def test_il_bottone_c_e_solo_dove_serve():
    def b(stato, **lavoro):
        return admin._bottone_indice('a"b', {"stato": stato, "lavoro": lavoro})
    assert 'value="accoda"' in b("assente") and 'value="a&quot;b"' in b("assente")
    assert 'value="togli"' in b("assente", in_coda=True)
    assert 'value="accoda"' in b("senza_registro") and 'value="accoda"' in b("da_aggiornare", esito="da rifare")
    assert b("allineato") == b("da_aggiornare") == ""


def _manda(monkeypatch, tmp_path, **campi):
    import asyncio
    from types import SimpleNamespace

    async def dentro(_r):
        return "owner@example.invalid", None

    class Richiesta:
        async def form(self):
            return campi
    visti: list[dict] = []
    monkeypatch.setattr(admin, "_require_admin", dentro)
    monkeypatch.setattr(admin, "audit", visti.append)
    monkeypatch.setattr(admin, "get_settings", lambda: SimpleNamespace(
        archive_db_dir=str(tmp_path / "db"), onboarding_dir=str(tmp_path / "ob")))
    r = asyncio.run(admin.archive_indice(Richiesta()))
    return r.headers["location"], visti


def test_il_bottone_accoda_e_toglie_un_db_vero(monkeypatch, tmp_path):
    (tmp_path / "db").mkdir()
    (tmp_path / "ob").mkdir()
    (tmp_path / "db" / "note.db").write_bytes(b"")
    voce = tmp_path / "ob" / "indice_coda" / "note.json"
    dove, visti = _manda(monkeypatch, tmp_path, db="note", azione="accoda")
    assert "kind=ok" in dove and voce.is_file() and visti[0]["event"] == "admin_indice_accoda"
    dove, visti = _manda(monkeypatch, tmp_path, db="note", azione="togli")
    assert "kind=ok" in dove and not voce.exists() and visti[0]["event"] == "admin_indice_togli"
    for campi in ({"db": "inventato", "azione": "accoda"}, {"db": "note", "azione": "altro"}, {}):
        dove, visti = _manda(monkeypatch, tmp_path, **campi)
        assert "kind=err" in dove and not visti and not voce.exists()


def test_la_rotta_passa_dalla_porta_del_pannello(monkeypatch, tmp_path):
    """Senza login non si scrive niente: la porta è la stessa delle altre scritture (e porta il csrf)."""
    import asyncio

    async def fuori(_r):
        return None, "al login"
    monkeypatch.setattr(admin, "_require_admin", fuori)
    monkeypatch.setattr(admin.coda_indice, "accoda", lambda *a, **k: 1 / 0)
    assert asyncio.run(admin.archive_indice(object())) == "al login"
    from app import routes
    assert any(getattr(r, "path", "") == "/admin/archive/indice" and r.methods == {"POST"} for r in routes.routes)


@pytest.mark.parametrize("da", ["pannello", "mini app"])
def test_eliminare_un_db_toglie_anche_la_sua_richiesta(monkeypatch, tmp_path, da):
    """Un DB ricaricato con lo stesso nome non deve trovarsi in coda, né l'esito di quello di prima."""
    import asyncio
    from types import SimpleNamespace

    from app import coda_indice, miniapp
    (tmp_path / "db").mkdir()
    (tmp_path / "ob").mkdir()
    (tmp_path / "db" / "note.db").write_bytes(b"")
    coda_indice.accoda(tmp_path / "ob", "note")
    modulo = admin if da == "pannello" else miniapp
    monkeypatch.setattr(modulo, "audit", lambda _e: None)
    monkeypatch.setattr(modulo, "get_settings", lambda: SimpleNamespace(
        archive_db_dir=str(tmp_path / "db"), onboarding_dir=str(tmp_path / "ob")))

    async def dentro(_r):
        return "owner@example.invalid", None

    async def corpo():
        return {"db": "note"}
    monkeypatch.setattr(admin, "_require_admin", dentro)
    monkeypatch.setattr(miniapp, "_bearer_claims", lambda _r: {"sub": "1"})
    r = SimpleNamespace(form=corpo, json=corpo)
    asyncio.run(admin.archive_delete(r) if da == "pannello" else miniapp.api_archive_db_delete(r))
    assert not (tmp_path / "db" / "note.db").exists()
    assert coda_indice.stato(tmp_path / "ob", "note") == {"in_coda": False}
