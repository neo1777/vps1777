"""Test della revoke-list della sessione admin (H20) — stdlib-only, offline.

Il fix che questi test proteggono: il logout deve REVOCARE il token, non solo
cancellare il cookie nel browser. Se la revoca non sopravvive a un restart, o se
la lista cresce all'infinito, il fix è finto.
"""
from __future__ import annotations

import calendar
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import admin_core  # noqa: E402
import pytest  # noqa: E402


# ───── prune ─────

def test_prune_toglie_le_voci_scadute_e_tiene_le_vive():
    now = 1000.0
    entries = {"vecchio": 999.0, "adesso": 1000.0, "vivo": 1001.0}
    assert admin_core.prune(entries, now) == {"vivo": 1001.0}


def test_prune_su_lista_vuota():
    assert admin_core.prune({}, time.time()) == {}


# ───── revoca ─────

def test_revoca_e_controllo(tmp_path):
    rl = admin_core.RevocationList(tmp_path / "admin_revoked.json")
    assert rl.is_revoked("abc") is False
    assert rl.revoke("abc", time.time() + 3600) is True
    assert rl.is_revoked("abc") is True
    assert rl.is_revoked("altro") is False


def test_jti_vuoto_non_revoca_nulla(tmp_path):
    rl = admin_core.RevocationList(tmp_path / "admin_revoked.json")
    assert rl.revoke("", time.time() + 3600) is False
    assert rl.is_revoked("") is False


def test_la_revoca_sopravvive_al_restart(tmp_path):
    """Il caso che conta: gateway riavviato, il token rubato deve restare morto."""
    path = tmp_path / "admin_revoked.json"
    admin_core.RevocationList(path).revoke("rubato", time.time() + 3600)

    dopo_il_restart = admin_core.RevocationList(path)  # nuovo processo → rilegge il file
    assert dopo_il_restart.is_revoked("rubato") is True


def test_il_file_e_json_leggibile_jti_to_exp(tmp_path):
    path = tmp_path / "admin_revoked.json"
    rl = admin_core.RevocationList(path)
    rl.revoke("j1", 4000.0)
    data = json.loads(path.read_text())
    assert data == {"j1": 4000.0}
    assert len(rl) == 1


# ───── potatura: la lista non cresce all'infinito ─────

def test_le_voci_scadute_spariscono_alla_ricarica(tmp_path):
    path = tmp_path / "admin_revoked.json"
    now = 1_000_000.0
    rl = admin_core.RevocationList(path)
    rl.revoke("scaduto_presto", now + 10, now=now)
    rl.revoke("lunga_vita", now + 10_000, now=now)
    assert len(rl) == 2

    # un'ora dopo: il token "scaduto_presto" è morto da sé (exp passata) → la
    # verifica JWT lo rifiuta comunque, ricordarne il jti è solo peso.
    rl.reload(now=now + 3600)
    assert rl.is_revoked("scaduto_presto") is False
    assert rl.is_revoked("lunga_vita") is True
    assert len(rl) == 1


def test_la_potatura_finisce_su_disco_alla_prima_scrittura(tmp_path):
    path = tmp_path / "admin_revoked.json"
    now = 1_000_000.0
    rl = admin_core.RevocationList(path)
    rl.revoke("vecchio", now + 10, now=now)

    rl.revoke("nuovo", now + 10_000, now=now + 3600)  # `now` avanzato → pota
    assert json.loads(path.read_text()) == {"nuovo": now + 10_000}


# ───── robustezza ─────

def test_file_corrotto_non_fa_esplodere_nulla(tmp_path):
    path = tmp_path / "admin_revoked.json"
    path.write_text("{non json")
    rl = admin_core.RevocationList(path)
    assert len(rl) == 0
    assert rl.is_revoked("x") is False
    # e si riparte da un file valido
    assert rl.revoke("x", time.time() + 60) is True
    assert json.loads(path.read_text())["x"] > 0


def test_voce_corrotta_scarta_la_voce_non_il_file(tmp_path):
    path = tmp_path / "admin_revoked.json"
    path.write_text(json.dumps({"buono": 9_999_999_999, "rotto": "domani"}))
    rl = admin_core.RevocationList(path)
    assert rl.is_revoked("buono") is True
    assert rl.is_revoked("rotto") is False


def test_disco_non_scrivibile_revoca_in_memoria_e_lo_dichiara(tmp_path):
    """Se non riesce a persistere lo DICE (False) — chi chiama lo audita invece
    di credere a una revoca durevole che non c'è."""
    occupato = tmp_path / "file"
    occupato.write_text("non sono una directory")
    rl = admin_core.RevocationList(occupato / "sub" / "admin_revoked.json")
    assert rl.revoke("abc", time.time() + 60) is False  # persistenza fallita
    assert rl.is_revoked("abc") is True                 # ma la revoca vale QUI e ORA


def test_la_scrittura_non_lascia_file_temporanei(tmp_path):
    path = tmp_path / "admin_revoked.json"
    rl = admin_core.RevocationList(path)
    rl.revoke("j1", time.time() + 60)
    rl.revoke("j2", time.time() + 60)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["admin_revoked.json"]


def test_rilegge_se_il_file_cambia_sotto(tmp_path):
    """Due istanze sullo stesso file (domani: più worker): la revoca fatta da una
    la vede anche l'altra, senza restart."""
    path = tmp_path / "admin_revoked.json"
    a = admin_core.RevocationList(path)
    b = admin_core.RevocationList(path)
    a.revoke("nuovo", time.time() + 3600)
    assert b.is_revoked("nuovo") is True


# ───── H30: l'open-redirect è già tornato una volta in un rilievo "chiuso" ─────


BASE = "https://vps1777.tailnet-esempio.ts.net"


@pytest.mark.parametrize("hostile", [
    "https://vps1777.tailnet-esempio.ts.net.evil.com/",  # IL BYPASS: prefisso ≠ origine
    "https://vps1777.tailnet-esempio.ts.netEVIL.com",     # prefisso senza separatore
    "//evil.com",                                       # protocol-relative
    "/\\evil.com",                                      # backslash
    "/\t/evil.com",                                     # tab: il browser la cancella → //evil.com
    "/\r\n//evil.com",                                  # CRLF
    "https://evil.com",                                 # esterno secco
    "http://vps1777.tailnet-esempio.ts.net/x",             # schema diverso da public_base
])
def test_next_ostile_viene_scartato(hostile):
    assert admin_core.safe_next_url(hostile, BASE) == "/admin/setup"


@pytest.mark.parametrize("legit", [
    "/admin/audit",
    "/admin/setup?msg=ok",
    "https://vps1777.tailnet-esempio.ts.net/admin/nlm",
    "https://vps1777.tailnet-esempio.ts.net",
    "https://vps1777.tailnet-esempio.ts.net?x=1",
])
def test_next_legittimo_passa(legit):
    # se questi non passano, il login legittimo è rotto
    assert admin_core.safe_next_url(legit, BASE) == legit


def test_next_vuoto_va_al_fallback():
    assert admin_core.safe_next_url("", BASE) == "/admin/setup"


def test_senza_public_base_solo_i_relativi_passano():
    assert admin_core.safe_next_url("/admin/audit", "") == "/admin/audit"


# ── ore_da: l'età del verdetto «sei alla versione più recente» ───────────────
# Nasce da una misura di abdd732a (26/07): la card diceva «Sei alla versione più
# recente» al presente, con la data del check stampata sotto in grigio. Le due
# righe insieme dicevano il vero; la prima da sola diceva il falso — ed è quella
# che si legge. Da H50 il gateway non ha più uscita Internet, quindi non esiste
# più un pulsante per rinfrescare: il verdetto DEVE portare la propria età.

def test_ore_da_conta_le_ore_intere():
    base = calendar.timegm(time.strptime("2026-07-26T12:00:00Z", "%Y-%m-%dT%H:%M:%SZ"))
    assert admin_core.ore_da("2026-07-26T12:00:00Z", now=base) == 0
    assert admin_core.ore_da("2026-07-26T09:00:00Z", now=base) == 3
    assert admin_core.ore_da("2026-07-25T10:00:00Z", now=base) == 26     # oltre il ciclo del timer
    assert admin_core.ore_da("2026-07-26T11:01:00Z", now=base) == 0      # 59' non è «un'ora fa»


def test_ore_da_distingue_NON_SO_da_ADESSO():
    # Il terzo stato: se il fallimento tornasse 0, «data illeggibile» si
    # leggerebbe come «appena controllato» — cioè il verde più bugiardo possibile.
    for rotto in ("", "mai", "2026-07-26 21:00", "ieri", None, 12345):
        assert admin_core.ore_da(rotto) is None, f"«{rotto}» doveva dare None, non un numero"


def test_ore_da_non_torna_mai_negativo():
    # host e container con orologi non allineati: «-3 ore fa» si vede solo in
    # produzione, e a quel punto la pagina ha già mentito.
    base = calendar.timegm(time.strptime("2026-07-26T12:00:00Z", "%Y-%m-%dT%H:%M:%SZ"))
    assert admin_core.ore_da("2026-07-26T14:00:00Z", now=base) == 0


# ── classe_verdetto_update: cosa legge l'admin nella card aggiornamenti ──────
# Misurato il 26/07 (71d540e6): ZERO test in tutto il repo nominavano
# update_check / update_status / _fetch / «Refresh». Il ramo che l'utente vede
# a ogni visita non era coperto da niente — ed è quello che dice se il sistema
# è aggiornato. La decisione vive qui apposta per poter essere provata.

def _vg(a, b):
    """version_gt semplificato per i test: confronto per tuple numeriche."""
    pa = tuple(int(x) for x in str(a).split("."))
    pb = tuple(int(x) for x in str(b).split("."))
    return pa > pb


def _adesso(delta_h=0.0):
    base = calendar.timegm(time.strptime("2026-07-26T12:00:00Z", "%Y-%m-%dT%H:%M:%SZ"))
    return base, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(base - delta_h * 3600))


def test_verdetto_aggiornato_porta_l_eta():
    now, checked = _adesso(5)
    assert admin_core.classe_verdetto_update("0.40.4", "0.40.4", checked, None,
                                             now=now, piu_recente=_vg) == ("aggiornato", 5)


def test_verdetto_oltre_il_ciclo_del_timer_cambia_natura():
    # 26h+: non «dato vecchio» ma «il controllo potrebbe non girare» — rimedio diverso.
    now, checked = _adesso(35)
    classe, ore = admin_core.classe_verdetto_update("0.40.4", "0.40.4", checked, None,
                                                    now=now, piu_recente=_vg)
    assert (classe, ore) == ("timer-fermo", 35)
    # il confine si comporta: sotto la soglia è ancora «aggiornato».
    now, sotto = _adesso(admin_core.CHECK_STALE_H - 1)
    assert admin_core.classe_verdetto_update("0.40.4", "0.40.4", sotto, None,
                                             now=now, piu_recente=_vg)[0] == "aggiornato"


def test_verdetto_non_dice_aggiornato_quando_ce_un_aggiornamento():
    # la controprova che conta: il caso in cui un verde sarebbe una bugia.
    now, checked = _adesso(1)
    assert admin_core.classe_verdetto_update("0.40.3", "0.40.4", checked, None,
                                             now=now, piu_recente=_vg)[0] == "aggiornamento"


def test_verdetto_errore_vince_su_tutto():
    # con un check fallito il dato è stantio: non si dichiara nulla sulla versione.
    now, checked = _adesso(1)
    assert admin_core.classe_verdetto_update("0.40.4", "0.40.4", checked, "boom",
                                             now=now, piu_recente=_vg)[0] == "errore-check"


def test_refresh_fallito_non_inquina_il_verdetto_del_check_host():
    """Il caso del collaudo vergine (27/08, H70): check host riuscito
    (latest=0.43.2, bottone update visibile), poi un Ricontrolla dal gateway
    senza egress fallisce — e il bottone spariva, perché il ramo d'errore
    scriveva `error` + `checked_at=now` sopra il verdetto buono."""
    prev = {"current": "0.43.1", "latest": "0.43.2",
            "checked_at": "2026-08-27T11:23:12Z", "error": None}
    out = admin_core.stato_dopo_refresh_fallito(
        prev, "Refresh non disponibile: ", "errno -3", "2026-08-27T11:30:00Z")
    # il verdetto del check host resta INTATTO, tutti e tre i campi:
    assert out["error"] is None
    assert out["checked_at"] == "2026-08-27T11:23:12Z"   # nessun check è avvenuto
    assert out["latest"] == "0.43.2"
    # il fallimento del refresh c'è, nei SUOI campi:
    assert out["refresh_error"].startswith("Refresh non disponibile")
    assert out["refresh_error_at"] == "2026-08-27T11:30:00Z"
    # e non muta l'input (admin.py riscrive il file dal risultato):
    assert "refresh_error" not in prev
    # la card, dopo: mostra ANCORA l'aggiornamento — il sintomo era questo.
    classe, _ = admin_core.classe_verdetto_update(
        out["current"], out["latest"], out["checked_at"], out["error"],
        piu_recente=_vg)
    assert classe == "aggiornamento"


def test_verdetto_latest_piu_vecchia_non_e_un_downgrade():
    # cache stantia di GitHub: latest < current. Non è «aggiornamento disponibile».
    now, checked = _adesso(1)
    assert admin_core.classe_verdetto_update("0.40.4", "0.39.1", checked, None,
                                             now=now, piu_recente=_vg)[0] == "latest-piu-vecchia"


def test_verdetto_data_illeggibile_non_si_spaccia_per_appena_controllato():
    now, _ = _adesso(0)
    classe, ore = admin_core.classe_verdetto_update("0.40.4", "0.40.4", "mai", None,
                                                    now=now, piu_recente=_vg)
    assert (classe, ore) == ("data-illeggibile", None)


def test_verdetto_mai_controllato_quando_non_ce_una_latest():
    now, checked = _adesso(1)
    assert admin_core.classe_verdetto_update("0.40.4", None, checked, None,
                                             now=now, piu_recente=_vg)[0] == "mai-controllato"


def _ritardo_massimo_dal_timer() -> int:
    """Legge l'UNITÀ VERA e ne deriva il ritardo massimo legittimo, in ore.

    Non una costante: il file. Prima versione di questo test (rilievo di
    abdd732a): confrontava CHECK_STALE_H con CHECK_TIMER_MAX_H — due costanti
    dello STESSO modulo. Se qualcuno alza RandomizedDelaySec nel .timer, quel
    test resta VERDE mentre la pagina ricomincia ad accusare un timer sano:
    legava due cose che si muovono insieme, non il codice alla sua ragione.
    Un presidio deve leggere la fonte che sorveglia, non una sua copia.
    """
    unit = Path(__file__).resolve().parents[3] / "systemd" / "vps1777-check-update.timer"
    testo = unit.read_text()
    assert "OnCalendar=daily" in testo, (
        f"{unit.name} non è più `OnCalendar=daily`: questo test e la soglia "
        "CHECK_STALE_H vanno rivisti insieme al timer."
    )
    m = re.search(r"^RandomizedDelaySec=(\d+)h", testo, re.M)
    assert m, f"{unit.name}: RandomizedDelaySec non leggibile o non in ore"
    return 24 + int(m.group(1))


def test_soglia_stale_copre_il_ritardo_massimo_DELL_UNITA_VERA():
    """La soglia non può stare SOTTO il ritardo legittimo del timer REALE.

    Il valore non è preso da una costante ma dal file systemd che governa il
    check: se il timer cambia, questo test lo vede e lo dice. Con una soglia
    più bassa la pagina accuserebbe un timer sano di non funzionare — e un
    allarme che suona senza motivo è quello che si impara a ignorare, cioè il
    modo più affidabile di disattivare un presidio.
    """
    massimo = _ritardo_massimo_dal_timer()
    assert admin_core.CHECK_STALE_H > massimo, (
        f"soglia {admin_core.CHECK_STALE_H}h ≤ ritardo massimo legittimo {massimo}h "
        "(OnCalendar=daily + RandomizedDelaySec letti dall'unità)"
    )
    # e la costante nel modulo deve combaciare con l'unità: se divergono, è la
    # copia ad aver smesso di dire il vero — la fonte è il file.
    assert admin_core.CHECK_TIMER_MAX_H == massimo, (
        f"CHECK_TIMER_MAX_H={admin_core.CHECK_TIMER_MAX_H} ma l'unità dice {massimo}: "
        "la costante è una copia stantia del timer"
    )


def test_un_timer_sano_al_suo_ritardo_massimo_non_fa_scattare_l_allarme():
    # il caso concreto: 28h esatte — il peggior ritardo LEGITTIMO.
    now, checked = _adesso(_ritardo_massimo_dal_timer())
    classe, _ = admin_core.classe_verdetto_update("0.40.4", "0.40.4", checked, None,
                                                  now=now, piu_recente=_vg)
    assert classe == "aggiornato", "28h è il ritardo massimo NORMALE: niente allarme"


def test_anche_il_ramo_aggiornamento_porta_l_eta():
    """Trovato dall'artefatto del round-6, ed è il ramo dove l'età conta di più.

    La prima versione dava l'età a «sei alla versione più recente» e non a
    «aggiornamento disponibile»: il contesto stava dove non si decide nulla e
    mancava dove l'operatore preme il pulsante. Con un dato di 28 ore può essere
    uscita una versione più nuova, o quella release può essere stata ritirata.
    """
    now, checked = _adesso(20)
    classe, ore = admin_core.classe_verdetto_update("0.40.3", "0.40.5", checked, None,
                                                    now=now, piu_recente=_vg)
    assert classe == "aggiornamento"
    assert ore == 20, "il ramo che porta a un'azione deve dire quanto è vecchio il dato"


def test_aggiornamento_con_data_illeggibile_non_finge_di_saperlo():
    now, _ = _adesso(0)
    classe, ore = admin_core.classe_verdetto_update("0.40.3", "0.40.5", "mai", None,
                                                    now=now, piu_recente=_vg)
    assert (classe, ore) == ("aggiornamento", None)


# ── testo_verdetto_update: le FRASI che l'operatore legge ────────────────────
# Prima vivevano in admin.py, misurato allo 0% di copertura: la frase corretta
# stanotte (il tempo del verbo) non era presidiata da niente e il difetto poteva
# tornare il giorno dopo. È l'errore che l'artefatto del round-6 ha descritto —
# «se inverti l'ordine, scrivi una frase corretta che sfuggirebbe ai test» — e
# che avevamo commesso mentre lo citavamo.

def test_il_verdetto_aggiornato_e_al_PASSATO_e_porta_l_eta():
    t = admin_core.testo_verdetto_update("aggiornato", 5, "0.40.5", "0.40.5", None)
    assert "eri alla versione più recente" in t, "il verbo dev'essere al passato"
    assert "5 ore fa" in t
    assert "Sei alla versione più recente" not in t, (
        "il presente rende la data decorativa: «lo sei, e l'ho verificato N ore fa»"
    )


def test_il_ramo_che_porta_al_pulsante_dice_quanto_e_vecchio_il_dato():
    t = admin_core.testo_verdetto_update("aggiornamento", 20, "0.40.3", "0.40.5", None)
    assert "v0.40.5" in t and "20 ore fa" in t


def test_data_illeggibile_non_si_scrive_mai_come_adesso():
    t = admin_core.testo_verdetto_update("data-illeggibile", None, "0.40.5", "0.40.5", None)
    assert "non è leggibile" in t
    for bugia in ("0 ore fa", "appena", "adesso"):
        assert bugia not in t


def test_timer_fermo_nomina_il_rimedio_e_non_solo_il_sintomo():
    t = admin_core.testo_verdetto_update("timer-fermo", 40, "0.40.5", "0.40.5", None)
    assert "potrebbe non essere attivo" in t
    assert "systemctl" in t, "un allarme senza il comando per guardare è solo un allarme"


def test_ogni_classe_produce_un_testo_non_vuoto():
    # se domani si aggiunge una classe e ci si dimentica la frase, il fallback
    # non deve restituire stringa vuota: una card muta è peggio di una sbagliata.
    for c in ("errore-check", "aggiornamento", "latest-piu-vecchia", "data-illeggibile",
              "timer-fermo", "aggiornato", "mai-controllato", "classe-inventata"):
        t = admin_core.testo_verdetto_update(c, 3, "0.40.5", "0.40.5", "boom")
        assert t and len(t) > 20, f"la classe «{c}» produce un testo vuoto o troppo corto"


# ── /admin/audit: il filtro (20/09/2026) ─────────────────────────────────────
# 198 dei 200 eventi mostrati erano `proxy_request`: la pagina non serviva a
# trovare un login o un errore. La selezione è qui perché admin.py non è
# testabile stdlib-only.

def _leggi(eventi):
    """`audit.leggi_recenti` in miniatura: i gruppi qui sono la prima parola del nome."""
    def leggi(limit, *, gruppo="", tipo=""):
        sel = [e for e in eventi if (not gruppo or e.get("event", "").startswith(gruppo))
               and (not tipo or e.get("event") == tipo)]
        return (sel[-limit:] if limit else []), {"scartate": 0, "illeggibile": ""}
    return leggi


def _ev(*tipi):
    return [{"ts": f"2026-12-27T10:{i // 60:02}:{i % 60:02}", "event": t} for i, t in enumerate(tipi)]


def test_la_pagina_base_mostra_storia_e_anonimi_in_ordine_e_non_il_traffico():
    ev = _ev("storia_a", "traffico", "anonimi_b", "storia_c", "traffico")
    sel, stato = admin_core.audit_da_mostrare(_leggi(ev))
    assert [e["event"] for e in sel] == ["storia_a", "anonimi_b", "storia_c"] and stato["scartate"] == 0


def test_nessuno_dei_due_nasconde_l_altro():
    ev = _ev("storia_prima", *["anonimi"] * 900, *["traffico"] * 900)
    sel, _ = admin_core.audit_da_mostrare(_leggi(ev), mostra=10)
    assert [e["event"] for e in sel] == ["storia_prima", *["anonimi"] * 5]
    ev = _ev("anonimi_prima", *["storia"] * 900)
    sel, _ = admin_core.audit_da_mostrare(_leggi(ev), mostra=10)
    assert sel[0]["event"] == "anonimi_prima" and len(sel) == 10, "lo spazio che uno non usa va all'altro"
    assert len(admin_core.audit_da_mostrare(_leggi(ev), mostra=1)[0]) == 1


def test_audit_tutti_e_per_tipo():
    ev = _ev("storia", *["traffico"] * 5)
    assert len(admin_core.audit_da_mostrare(_leggi(ev), "tutti", mostra=3)[0]) == 3
    assert [e["event"] for e in admin_core.audit_da_mostrare(_leggi(ev), "storia", mostra=3)[0]] == ["storia"]
    assert admin_core.audit_da_mostrare(_leggi(ev), "inesistente")[0] == []


def test_conta_audit_tollera_eventi_senza_tipo():
    assert admin_core.conta_audit([*_ev("x", "x"), {"ts": "z"}]) == {"x": 2, "?": 1}


# ── /admin/update: il changelog a fine paragrafo, reso ───────────────────────

def test_taglia_a_paragrafo_lascia_stare_un_testo_compiuto():
    assert admin_core.taglia_a_paragrafo("### Corretto\n\n- uno.\n- due!") == ("### Corretto\n\n- uno.\n- due!", False)
    assert admin_core.taglia_a_paragrafo("") == ("", False)


def test_taglia_a_paragrafo_toglie_la_voce_o_il_paragrafo_a_meta():
    t = "### Corretto\n\n- **P0** intero.\n- **P1** solo in parte\n  con"
    assert admin_core.taglia_a_paragrafo(t) == ("### Corretto\n\n- **P0** intero.", True)
    t2 = "Primo paragrafo.\n\nSecondo paragrafo che finisce a met"
    assert admin_core.taglia_a_paragrafo(t2) == ("Primo paragrafo.", True)
    # nessun confine a cui tornare: si tiene il testo e si dichiara il taglio
    assert admin_core.taglia_a_paragrafo("una riga a met") == ("una riga a met", True)


def test_md_minimo_rende_titoli_liste_grassetto_codice_e_scappa_l_html():
    out = admin_core.md_minimo("### Corretto\n\n- **P0 · x** con `cp` <b>no</b>\n  seconda riga\n- due\n\nParagrafo [doc](https://esempio.it/x) e [no](javascript:alert(1)).")
    assert "<h3>Corretto</h3>" in out
    assert "<ul>\n<li><strong>P0 · x</strong> con <code>cp</code> &lt;b&gt;no&lt;/b&gt; seconda riga</li>\n<li>due</li>\n</ul>" in out
    assert '<a href="https://esempio.it/x" target="_blank" rel="noopener">doc</a>' in out
    assert "javascript:" in out and "<a href=\"javascript" not in out  # solo https diventa link
    assert out.count("<p>") == 1


def test_md_minimo_un_link_e_solo_https_e_senza_spazi():
    """L'indirizzo finisce in un attributo: niente http, niente spazi (dove comincerebbe un altro attributo)."""
    assert "<a " not in admin_core.md_minimo("[no](http://esempio.it/x)")
    assert "<a " not in admin_core.md_minimo("[no](https://esempio.it/a b)")
    out = admin_core.md_minimo('[x](https://esempio.it/"onmouseover=1)')
    assert 'href="https://esempio.it/&quot;onmouseover=1"' in out      # le virgolette restano scappate


def test_md_minimo_due_grassetti_sulla_stessa_riga_restano_due():
    assert admin_core.md_minimo("**a** e **b**") == "<p><strong>a</strong> e <strong>b</strong></p>"


def test_md_minimo_chiude_cio_che_apre():
    """Un titolo e una voce chiudono ciò che c'era prima, e in fondo non resta niente di aperto."""
    assert admin_core.md_minimo("- uno\n# Titolo") == "<ul>\n<li>uno</li>\n</ul>\n<h3>Titolo</h3>"
    assert admin_core.md_minimo("testo\n- voce") == "<p>testo</p>\n<ul>\n<li>voce</li>\n</ul>"
    assert admin_core.md_minimo("- voce").endswith("</ul>")


def test_md_minimo_le_righe_di_un_paragrafo_si_uniscono_con_uno_spazio():
    assert admin_core.md_minimo("prima riga\nseconda riga") == "<p>prima riga seconda riga</p>"


def test_md_minimo_senza_testo_non_dice_niente():
    assert admin_core.md_minimo("") == "" and admin_core.md_minimo(None) == ""


# ───── 21/11/2026: un elenco che c'è ma non si legge CHIUDE, e lo dice ─────

def test_elenco_illeggibile_chiude_le_sessioni_di_prima_e_lo_dice(tmp_path):
    path = tmp_path / "admin_revoked.json"
    path.write_text('{"rubato": 99999')                     # troncato
    detti: list[str] = []
    prima = time.time()
    rl = admin_core.RevocationList(path, avvisa=detti.append)
    assert rl.prima_della_soglia(prima - 60) is True         # un cookie di prima non vale più
    assert rl.prima_della_soglia(time.time() + 1) is False   # uno emesso dopo sì
    assert detti and "messo da parte" in detti[0]
    assert (tmp_path / "admin_revoked.json.illeggibile").exists()
    # la soglia è su disco: sopravvive a un riavvio
    dopo = admin_core.RevocationList(path, avvisa=detti.append)
    assert dopo.non_prima_di == rl.non_prima_di and dopo.prima_della_soglia(prima - 60)
    assert len(detti) == 1 and len(dopo) == 0                # la soglia non è una revoca


def test_elenco_assente_non_chiude_niente(tmp_path):
    detti: list[str] = []
    rl = admin_core.RevocationList(tmp_path / "admin_revoked.json", avvisa=detti.append)
    assert rl.non_prima_di == 0.0 and rl.prima_della_soglia(1.0) is False and detti == []
    assert rl.prima_della_soglia(None) is False


def test_le_voci_scartate_si_dicono(tmp_path):
    path = tmp_path / "admin_revoked.json"
    path.write_text(json.dumps({"buono": 9_999_999_999, "rotto": "domani"}))
    detti: list[str] = []
    admin_core.RevocationList(path, avvisa=detti.append)
    assert detti == ["1 voci dell'elenco non leggibili, scartate"]


def test_il_confronto_di_riserva_e_per_numeri():
    assert admin_core._versione_maggiore("0.10.0", "0.9.9") is True
    assert admin_core._versione_maggiore("0.9.9", "0.10.0") is False
    classe, _ = admin_core.classe_verdetto_update("0.9.9", "0.10.0", "", None)
    assert classe not in ("aggiornato", "latest-piu-vecchia")
