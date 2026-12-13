"""`/admin/audit` dice che il registro non viene più potato (13/12/2026)."""
from __future__ import annotations

from app import admin


def test_senza_fallimenti_nessuna_riga():
    assert admin._avviso_potatura({"potatura": {"fallita_dal": "", "volte": 0, "errore": ""}}) == ""
    assert admin._avviso_potatura({}) == ""


def test_la_riga_dice_da_quando_quante_volte_e_perche_senza_eseguire_niente():
    riga = admin._avviso_potatura({"potatura": {
        "fallita_dal": "2026-12-13T10:00:00+00:00", "volte": 7,
        "errore": "OSError: <script>alert(1)</script> /percorso"}})
    assert "non viene potato da 2026-12-13T10:00:00+00:00" in riga and "7 tentativi" in riga
    assert "<script>" not in riga and "&lt;script&gt;" in riga


def test_la_pagina_la_mostra():
    import inspect
    assert "_avviso_potatura(health)" in inspect.getsource(admin.audit_view)
