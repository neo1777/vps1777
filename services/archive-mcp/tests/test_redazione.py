"""La redazione in uscita: cosa maschera, cosa NON maschera, e che copra TUTTI i tool.

⚠️ STDLIB-ONLY, e non è un dettaglio di stile: questi test girano in un job che non
installa `mcp`. Importare `app.server` per contare i tool farebbe fallire la COLLECTION e
porterebbe giù l'intera suite — è successo il 02/08 con `yaml`, 124 test non eseguiti.
Perciò la copertura dei tool si verifica con l'**AST**: legge il sorgente, non lo esegue.
"""
from __future__ import annotations

import ast
import random
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import redazione  # noqa: E402


# ── cosa maschera ────────────────────────────────────────────────────────────────────
def test_email_e_telefono_sono_redatti_ovunque() -> None:
    """I pattern valgono su QUALUNQUE testo, non solo sull'anagrafica.

    È il pezzo che copre i transcript: un'email scritta a mano dentro un messaggio non è
    in anagrafica, e senza i pattern uscirebbe in chiaro.
    """
    s = "scrivimi a mario.rossi@example.com o chiama +39 333 1234567 grazie"
    out = redazione.maschera_testo(s)
    assert "mario.rossi@example.com" not in out
    assert "333 1234567" not in out
    assert redazione.SEGNAPOSTO_EMAIL in out and redazione.SEGNAPOSTO_TEL in out
    assert "scrivimi a" in out and "grazie" in out          # il resto del testo resta


def test_valori_noti_mascherati_anche_senza_formato() -> None:
    """Un NOME non ha un formato: si maschera perché è NOTO, non perché somiglia a un nome."""
    out = redazione.maschera_testo("ne ho parlato con Mario Rossi ieri", {"Mario Rossi"})
    assert "Mario Rossi" not in out
    assert redazione.SEGNAPOSTO_VALORE in out


def test_ricorsiva_su_strutture_annidate() -> None:
    """Ricorsiva e non «sui campi che so»: un campo nuovo nascerebbe scoperto."""
    dato = {"rows": [{"content": "a@b.co", "meta": {"note": ["chiama +39 3331234567"]}}],
            "n": 3, "ok": True}
    out = redazione.maschera(dato)
    assert out["rows"][0]["content"] == redazione.SEGNAPOSTO_EMAIL
    assert redazione.SEGNAPOSTO_TEL in out["rows"][0]["meta"]["note"][0]
    assert out["n"] == 3 and out["ok"] is True              # i non-stringa passano intatti


def test_valori_noti_letti_dallindice() -> None:
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE messages (project TEXT, content TEXT)")
    conn.execute("INSERT INTO messages VALUES ('account:user', ?)",
                 ("full_name: Mario Rossi\nemail_address: m@r.it\nuuid: abc-123\n",))
    conn.execute("INSERT INTO messages VALUES ('altro', 'full_name: Non Contare')")
    noti = redazione.valori_noti(conn)
    assert "Mario Rossi" in noti
    assert "m@r.it" in noti
    assert "abc-123" not in noti, "uuid è tecnico: mascherarlo romperebbe get_context"
    assert "Non Contare" not in noti, "solo project='account:user' è l'anagrafica"


def test_anagrafica_illeggibile_non_spegne_la_redazione() -> None:
    """Insieme vuoto, non eccezione: i pattern devono restare attivi comunque.

    Un presidio che si spegne quando una query fallisce è un presidio assente proprio
    nell'istante in cui qualcosa non va.
    """
    conn = sqlite3.connect(":memory:")                      # niente tabella `messages`
    assert redazione.valori_noti(conn) == set()
    assert redazione.maschera_testo("x@y.zz") == redazione.SEGNAPOSTO_EMAIL


# ── cosa NON maschera: il limite, provato invece che dichiarato ──────────────────────
def test_il_limite_dichiarato_e_vero() -> None:
    """Un nome NON in anagrafica e senza formato riconoscibile PASSA — e va provato.

    Rilievo di abdd732a prima della stesura: un filtro sui dati sensibili si giudica sui
    FALSI NEGATIVI. Questo test esiste perché il limite sia **misurato** e non solo
    scritto in un docstring — la promessa deve essere della dimensione della misura.
    """
    out = redazione.maschera_testo("ne ho parlato con Giulia Bianchi", set())
    assert "Giulia Bianchi" in out


def test_un_anno_non_e_un_telefono() -> None:
    """Il pattern telefono non deve mangiarsi numeri qualunque: un falso positivo qui
    corromperebbe i risultati di ricerca, che è la ragione per cui la soglia è a 9 cifre."""
    for innocuo in ("nel 2026", "riga 1234", "v0.32.0", "12345678"):
        assert redazione.maschera_testo(innocuo) == innocuo, innocuo


# ── che copra TUTTI i tool, non i tre che ho avvolto ────────────────────────────────
_SERVER = Path(__file__).resolve().parents[1] / "app" / "server.py"


def test_redazione_copre_tutti_i_tool() -> None:
    """Ogni `@mcp.tool()` deve stare DOPO la sostituzione di `mcp.tool`.

    La domanda non è «i tool che ho avvolto sono avvolti» (tautologia) ma «esiste un tool
    che NON lo è?». La sostituzione del decoratore rende impossibile dimenticarsene, con
    un solo punto fragile: l'ORDINE nel file. È quello che questo test misura.
    """
    albero = ast.parse(_SERVER.read_text(encoding="utf-8"))
    riga_patch = None
    for nodo in ast.walk(albero):
        if isinstance(nodo, ast.Assign):
            for t in nodo.targets:
                if (isinstance(t, ast.Attribute) and t.attr == "tool"
                        and isinstance(t.value, ast.Name) and t.value.id == "mcp"):
                    riga_patch = nodo.lineno
    assert riga_patch is not None, "la sostituzione di mcp.tool non c'è più: i tool sono in chiaro"

    tool = [n.lineno for n in ast.walk(albero) if isinstance(n, ast.FunctionDef)
            for d in n.decorator_list
            if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)
            and d.func.attr == "tool"]
    assert tool, "nessun @mcp.tool trovato: il test non sta misurando quello che crede"
    prima = [ln for ln in tool if ln < riga_patch]
    assert not prima, (f"{len(prima)} tool sono registrati PRIMA della redazione "
                       f"(righe {prima}): escono in chiaro")


def test_la_redazione_e_attiva_per_default() -> None:
    """Fail-closed: si spegne solo con una scelta esplicita, mai per una variabile assente."""
    sorgente = (Path(redazione.__file__)).read_text(encoding="utf-8")
    assert 'os.getenv("ARCHIVE_REDACT", "1")' in sorgente, \
        "il default deve essere ATTIVA: un presidio che nasce spento non è un presidio"


def test_un_timestamp_compatto_non_e_un_telefono() -> None:
    """`20260811-190343` è il nome di un bundle/DB (YYYYMMDD-HHMMSS), non un numero.

    Misurato il 28/08/2026: le description degli archivi uscivano dai tool con
    «[telefono redatto]» al posto del nome — chi legge non può più riferirsi al
    DB per nome, e la redazione perde credibilità proprio dove non protegge nulla.
    """
    out = redazione.maschera_testo("il DB recupero-sessioni-1777_20260811-190343 è il più fresco")
    assert "20260811-190343" in out


def test_l_esenzione_timestamp_e_stretta_nei_due_versi() -> None:
    """L'esenzione copre SOLO la sagoma data-ora con secolo plausibile.

    Verso 1: quattordici cifre col trattino ma secolo implausibile → resta telefono.
    Verso 2 (il caso noto che deve riuscire): il telefono vero continua a sparire —
    senza questo, l'esenzione potrebbe essersi mangiata la redazione intera.
    """
    assert "12345678-654321" not in redazione.maschera_testo("chiama 12345678-654321 ora")
    assert "333 1234567" not in redazione.maschera_testo("chiama +39 333 1234567 grazie")


# ── 24/09/2026: date con l'ora e uuid (misurato dal vivo via MCP) ─────────────────────
def test_una_data_con_l_ora_non_e_un_telefono() -> None:
    """«2026-09-05 13:10» usciva «[telefono redatto]:10» (TELEFONO si ferma ai due punti e il
    match «2026-09-05 13» ha 10 cifre). Una data valida con l'ora resta com'è."""
    for innocuo in ("quota tornata il 2026-09-05 13:10 UTC", "alle 2026-12-31 23:59",
                    "il 1999-01-01 00:00", "2026-09-24T20:32 e basta"):
        assert redazione.maschera_testo(innocuo) == innocuo, innocuo


def test_un_uuid_non_e_un_telefono() -> None:
    """Un uuid coi gruppi di sole cifre usciva spezzato («[telefono redatto]-4123-…»): la
    navigazione (`get_context`, `get_session`) si rompe proprio dove non si protegge nulla."""
    for u in ("12345678-1234-4123-8123-123456789012", "b3326245-7246-4cbb-ad80-267e5650544b",
              "ABCDEF12-3456-7890-ABCD-EF1234567890"):
        s = f"la riga {u} del thread"
        assert redazione.maschera_testo(s) == s, u


def test_le_esenzioni_nuove_sono_strette() -> None:
    """Il caso noto che deve riuscire: i telefoni veri spariscono ancora — accanto a un uuid,
    dopo una data, e con una «data» impossibile (mese 13, giorno 32) che resta telefono."""
    u = "123e4567-e89b-12d3-a456-426614174000"
    out = redazione.maschera_testo(f"chiama 333 1234567 per l'uuid {u}")
    assert "333 1234567" not in out and u in out
    out = redazione.maschera_testo("il 2026-09-05 chiama +39 333 1234567")
    assert "333 1234567" not in out and "2026-09-05" in out
    for falso in ("2026-13-05 13", "2026-09-32 13", "2026-09-05 24", "3026-09-05 13"):
        assert redazione.SEGNAPOSTO_TEL in redazione.maschera_testo(f"x {falso} y"), falso
    # un uuid con un gruppo di troppo non è un uuid: resta soggetto al pattern
    assert redazione.SEGNAPOSTO_TEL in redazione.maschera_testo("12345678-1234-4123-8123")


# ── 26/09/2026: l'handle pubblico e le date degli screenshot (misurato dal vivo via MCP) ──
def test_una_data_ora_coi_trattini_non_e_un_telefono() -> None:
    """«Schermata del 2026-09-24 18-41-38.png» usciva «Schermata del [telefono redatto]-38.png»:
    TELEFONO prendeva «2026-09-24 18-41». Una data valida con ore e minuti (e secondi) scritti
    coi trattini o coi punti resta com'è."""
    for innocuo in ("Schermata del 2026-09-24 18-41-38.png", "Screenshot 2026-09-24 18.41.38",
                    "alle 2026-12-31 23-59", "il 1999-01-01 00-00-00"):
        assert redazione.maschera_testo(innocuo) == innocuo, innocuo


def test_l_esenzione_coi_trattini_e_stretta() -> None:
    """Minuti o secondi impossibili (60, 99) non sono un'ora: restano telefono. E un telefono
    vero accanto a una data-ora coi trattini sparisce ancora."""
    for falso in ("2026-09-24 18-60", "2026-09-24 18-41-99", "2026-09-24 24-41"):
        assert redazione.SEGNAPOSTO_TEL in redazione.maschera_testo(f"x {falso} y"), falso
    out = redazione.maschera_testo("Schermata del 2026-09-24 18-41-38.png, chiama 333 1234567")
    assert "333 1234567" not in out and "2026-09-24 18-41-38" in out


def _anagrafica(valori: str) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE messages (project TEXT, content TEXT)")
    conn.execute("INSERT INTO messages VALUES ('account:user', ?)", (valori,))
    return conn


def test_un_valore_esente_non_si_maschera(monkeypatch) -> None:
    """Un valore dell'anagrafica dichiarato pubblico dall'operatore (l'handle, che è anche il
    nome del repository) resta leggibile nei percorsi; gli altri valori restano redatti."""
    monkeypatch.setattr(redazione, "ESENTI", {"autore1777"})
    noti = redazione.valori_noti(_anagrafica("full_name: Autore1777\nemail_address: a@b.it\n"))
    assert "Autore1777" not in noti, "il confronto è senza maiuscole"
    assert "a@b.it" in noti
    s = "_chat/corpus-Autore1777/banco-lavoro e -home-Autore1777-Scrivania"
    assert redazione.maschera_testo(s, noti) == s


def test_senza_esenti_la_politica_non_cambia(monkeypatch) -> None:
    """Il default è vuoto: senza `ARCHIVE_REDACT_ESENTI` l'handle si maschera come prima. E
    un'email esentata per nome resta redatta dal pattern: non si esenta un pattern."""
    monkeypatch.setattr(redazione, "ESENTI", set())
    noti = redazione.valori_noti(_anagrafica("full_name: Autore1777\n"))
    assert redazione.SEGNAPOSTO_VALORE in redazione.maschera_testo("ciao Autore1777", noti)
    monkeypatch.setattr(redazione, "ESENTI", {"a@b.it"})
    noti = redazione.valori_noti(_anagrafica("email_address: a@b.it\n"))
    assert "a@b.it" not in redazione.maschera_testo("scrivi a a@b.it", noti)
    sorgente = Path(redazione.__file__).read_text(encoding="utf-8")
    assert 'os.getenv("ARCHIVE_REDACT_ESENTI", "")' in sorgente, "il default deve essere vuoto"


# ── credenziali (27/09/2026) ─────────────────────────────────────────────────────────
# Rilievo della curatrice dei rimandi (agente F0-C4): su claude-ai-290826 una ricerca
# restituiva in chiaro un token GitHub (chat del 02/06) e un URL trycloudflare col suo
# percorso segreto (03/06). La redazione copriva email e telefoni, non le credenziali.
# I token finti si COSTRUISCONO a pezzi: scritti interi nel sorgente li scambierebbe per
# veri uno scanner di segreti (e il push protection di GitHub).

def _finti() -> dict[str, str]:
    a36 = "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    return {
        "github": "gh" + "p_" + a36,
        "github-pat": "github" + "_pat_" + "11ABCDEFG0" + "x" * 50,
        "anthropic": "sk" + "-ant-" + "api03-" + "Z" * 40,
        "openai": "sk" + "-proj-" + "Y" * 40,
        "aws": "AK" + "IA" + "ABCDEFGHIJKLMNOP",
        "google": "AI" + "za" + "S" * 35,
        "slack": "xo" + "xb-" + "1234567890-abcdefghij",
        "telegram": "123456789" + ":" + "AAH" + "q" * 32,
        "tailscale": "tsk" + "ey-auth-" + "kAbCdEf1234567",
        "jwt": "ey" + "J" + "hbGciOiJIUzI1NiJ9" + ".ey" + "J" + "zdWIiOiIxMjM0In0" + "." + "s" * 30,
    }


def test_le_credenziali_in_formato_riconoscibile_non_escono() -> None:
    for nome, tok in _finti().items():
        out = redazione.maschera_testo(f"ecco il token {tok} usalo")
        assert tok not in out, f"{nome}: uscito in chiaro"
        assert redazione.SEGNAPOSTO_CREDENZIALE in out, nome
        assert out.startswith("ecco il token ") and out.endswith(" usalo"), (nome, out)


def test_blocco_di_chiave_privata_redatto_intero() -> None:
    blocco = ("-----BEGIN OPENSSH " + "PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAA\n"
              "QUJDREVGR0g=\n-----END OPENSSH " + "PRIVATE KEY-----")
    out = redazione.maschera_testo("prima\n" + blocco + "\ndopo")
    assert "b3BlbnNzaC1rZXktdjEAAAA" not in out and "QUJDREVGR0g" not in out
    assert out.startswith("prima\n") and out.endswith("\ndopo")


def test_trycloudflare_perde_il_percorso_non_l_host() -> None:
    url = "https://fuzzy-cat-abc.trycloudflare.com/" + "s3gr3t0" + "Percorso/mcp"
    out = redazione.maschera_testo(f"apri {url} poi")
    assert "s3gr3t0Percorso" not in out
    assert "fuzzy-cat-abc.trycloudflare.com" in out          # l'host resta: dice DOVE
    assert out.endswith(" poi")


def test_le_credenziali_non_mangiano_il_testo_normale() -> None:
    for s in ("sk-learn è una libreria", "il file AIza.txt", "ghp_ da solo non è un token",
              "https://example.com/percorso/normale", "ore 12:30 riunione"):
        assert redazione.maschera_testo(s) == s, s


def test_credenziale_spezzata_dall_evidenziatore_dello_snippet() -> None:
    """Misurato dal vivo sulla 0.62.1 (27/09): lo snippet di FTS5 evidenzia la parola
    cercata con «», e una ricerca `ghp*` restituiva «ghp»_<resto del token> in chiaro: i
    marcatori spezzavano il pattern. La redazione guarda il testo come se non ci fossero."""
    tok = _finti()["github"]
    for evidenziato in ("«" + tok[:3] + "»" + tok[3:], "«" + tok + "»",
                        tok[:10] + "«" + tok[10:14] + "»" + tok[14:]):
        out = redazione.maschera_testo(f"token {evidenziato} fine")
        resto = tok[4:]
        assert resto not in out.replace("«", "").replace("»", ""), evidenziato
        assert redazione.SEGNAPOSTO_CREDENZIALE in out
        assert out.startswith("token ") and out.endswith(" fine"), out
    # e gli evidenziatori sul testo normale restano dove sono
    assert redazione.maschera_testo("il «backup» notturno") == "il «backup» notturno"


def test_email_e_telefono_spezzati_dall_evidenziatore() -> None:
    out = redazione.maschera_testo("scrivi a «mario».rossi@example.com o al +39 «333» 1234567")
    assert "rossi@example.com" not in out and "1234567" not in out, out
    assert redazione.SEGNAPOSTO_EMAIL in out and redazione.SEGNAPOSTO_TEL in out


# ── i bordi dello snippet (audit della doc, 27/09) ───────────────────────────────────
# Lo snippet di FTS5 è una FINESTRA di token: comincia e finisce dove vuole, anche a metà
# di una credenziale, e la segna con «…». Il ramo vettoriale di search_ibrida taglia il
# contenuto a 400 caratteri, senza segno. In entrambi i casi il pattern completo non c'è
# più, e il pezzo che resta usciva in chiaro.
def test_valore_noto_spezzato_dall_evidenziatore() -> None:
    noti = {"Mario Rossi"}
    for s in ("scritto da «Mario» Rossi ieri", "scritto da Mario «Rossi» ieri",
              "scritto da mario rossi ieri", "scritto da MARIO ROSSI ieri"):
        out = redazione.maschera_testo(s, noti)
        pulito = out.replace("«", "").replace("»", "").lower()
        assert "mario rossi" not in pulito, (s, out)
        assert redazione.SEGNAPOSTO_VALORE in out, (s, out)
        assert out.startswith("scritto da ") and out.endswith(" ieri"), out


def test_snippet_che_taglia_il_prefisso_del_token() -> None:
    corpo = _finti()["github"][4:]                 # la finestra comincia dopo «ghp_»
    out = redazione.maschera_testo("…" + corpo + " e poi «parola» cercata…")
    assert corpo not in out, out
    assert redazione.SEGNAPOSTO_CREDENZIALE in out
    assert out.endswith(" e poi «parola» cercata…")


def test_snippet_che_taglia_la_coda_del_token() -> None:
    tok = _finti()["github"]
    for s in ("la «parola» e poi " + tok[:16] + "…",      # snippet FTS
              "la parola e poi " + tok[:16]):              # substr del ramo vettoriale
        out = redazione.maschera_testo(s)
        assert tok[4:16] not in out, (s, out)
        assert redazione.SEGNAPOSTO_CREDENZIALE in out


def test_chiave_privata_tagliata_dalla_finestra() -> None:
    testa = ("-----BEGIN OPENSSH " + "PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAA\nQUJD…")
    coda = ("…REVGR0gxMjM0NTY3\n-----END OPENSSH " + "PRIVATE KEY----- poi il resto")
    out = redazione.maschera_testo("prima " + testa)
    assert "b3BlbnNzaC1rZXktdjEAAAA" not in out and out.startswith("prima "), out
    out = redazione.maschera_testo(coda)
    assert "REVGR0gxMjM0NTY3" not in out and out.endswith(" poi il resto"), out


def test_i_bordi_non_mangiano_il_testo_tecnico() -> None:
    """Hash esadecimali, identificatori e percorsi in testa a uno snippet restano: la
    regola del bordo vuole maiuscole, minuscole e cifre insieme, come i token base62."""
    for s in ("…a3f9c2e1b4d5a3f9c2e1b4d5a3f9c2e1b4d5a3f9 è il commit",
              "…ProxyHeadersMiddleware cammina da destra",
              "…/home/utente/Scrivania/progetto1777/tools è il percorso",
              "…test_since_until_filtrano_anche_il_ramo_vettoriale passa",
              "fine con una parola normale…", "sk-learn…"):
        assert redazione.maschera_testo(s) == s, s


def test_i_bordi_lasciano_gli_evidenziatori_e_i_percorsi_coi_trattini() -> None:
    """Misurati sugli snippet veri (27/09): la prima stesura toglieva i «» dove non
    mascherava niente, e prendeva i nomi di cartella di Claude Code («-home-…»)."""
    for s in ("…test_migra_«chiave»_miniapp.py e poi",
              "…neo1777-Scrivania-setaccio-recupero-sessioni-2026-07-14/memory/x.md",
              "…MCP__create_or_update_«file» e altro"):
        assert redazione.maschera_testo(s) == s, s


# ── Segreti SENZA prefisso di fornitore, riconoscibili dal NOME (30/09/2026) ─────────
# Rilievo della curatrice: nell'archivio uscivano in chiaro righe «RESULT_SECRET=<32>»,
# l'output dell'installer incollato in chat, e il segreto era QUELLO IN USO. Il valore
# non ha formato, ma l'assegnazione sì: un nome da segreto, un `=` o `:`, un valore lungo
# con lettere e cifre. Stesso criterio di gitleaks (generic-api-key).
_VAL = "Ab3dE" + "fGh1jK" + "lMn0pQ" + "rSt9uVwX"          # 26 caratteri, costruito a pezzi


def test_assegnazione_a_un_nome_da_segreto_e_redatta() -> None:
    for riga in (f"RESULT_SECRET={_VAL}", f"GATEWAY_SECRET: {_VAL}",
                 f'"api_key": "{_VAL}"', f"export TS_AUTHKEY='{_VAL}'",
                 f"password = {_VAL}", f"- `GATEWAY_SECRET` = `{_VAL}`"):
        out = redazione.maschera_testo(f"prima\n{riga}\ndopo")
        assert _VAL not in out, riga
        assert redazione.SEGNAPOSTO_CREDENZIALE in out, riga
        assert out.startswith("prima\n") and out.endswith("\ndopo")


def test_il_nome_resta_e_dice_cosa_era() -> None:
    out = redazione.maschera_testo(f"RESULT_SECRET={_VAL}\nRESULT_SETUP_URL=https://vps.example.invalid/admin")
    assert out.startswith("RESULT_SECRET=" + redazione.SEGNAPOSTO_CREDENZIALE)
    assert "RESULT_SETUP_URL=https://vps.example.invalid/admin" in out


def test_l_assegnazione_non_mangia_il_codice_ne_le_durate() -> None:
    """Il SECURITY.md lo dice del guardiano per nome: `OAUTH_ACCESS_TOKEN_LIFETIME: "900"`
    è una durata, e un guardiano che grida viene spento. Il valore deve essere lungo e
    avere lettere E cifre: il codice e le durate restano."""
    for s in ('OAUTH_ACCESS_TOKEN_LIFETIME: "900"', "password = request.form.get('p')",
              "api_key=os.environ.get_the_value_please", "GATEWAY_SECRET=${GATEWAY_SECRET}",
              "token = secrets.token_urlsafe(24)", "sha256: " + "3f" * 32,
              "TOKEN_URL=https://github.com/login/oauth/access_token"):
        assert redazione.maschera_testo(s) == s, s


def test_il_segreto_nell_url_del_connettore_e_redatto() -> None:
    """`deploy.sh` stampa l'URL del connettore con il segreto dentro, per costruzione:
    chi installa deve riceverlo. Incollato in chat finiva nell'archivio. Resta l'host e
    il servizio, va via il segmento."""
    url = f"https://vps.example.invalid/{_VAL}/archive/mcp"
    out = redazione.maschera_testo(f"connettore: {url} fatto")
    assert _VAL not in out
    assert "https://vps.example.invalid/" in out and "/archive/mcp" in out
    assert out.endswith(" fatto")
    # un percorso normale che finisce in /mcp resta
    assert redazione.maschera_testo("https://vps.example.invalid/archive/mcp") == "https://vps.example.invalid/archive/mcp"


def test_il_segmento_del_connettore_senza_schema_e_redatto() -> None:
    """Rilievo della curatrice (MAPPA-17, 30/09): un messaggio del 21/06 scriveva l'URL
    senza `https://` — `host/<segreto>/archive/mcp` — e il segmento restava in chiaro."""
    for testo in (f"vps.example.invalid/{_VAL}/archive/mcp", f"`/{_VAL}/nb1777/mcp`"):
        out = redazione.maschera_testo(testo)
        assert _VAL not in out, testo
        assert "/archive/mcp" in out or "/nb1777/mcp" in out


def test_un_percorso_lungo_ma_non_segreto_davanti_a_mcp_resta() -> None:
    for s in ("/home/utente/claude-code-sessions/archive/mcp",
              "services/archive-mcp-server/archive/mcp", "/<SECRET>/archive/mcp"):
        assert redazione.maschera_testo(s) == s, s


def test_la_data_in_un_etichetta_non_e_la_coda_di_un_token_telegram() -> None:
    """Rilievo della curatrice (MAPPA-17): «memory:legacy-20260926:<nome Project>» usciva
    «[credenziale redatta]» — la coda `20260926:Nome2024` ha la forma di un token Telegram
    tagliato (8-10 cifre, due punti, 8+ caratteri) e la regola di H74 la prendeva. Le
    cifre attaccate a un trattino o a due punti non aprono un token."""
    for p in ("memory:legacy-20260926:Progetto2024", "memory:legacy-20260926:Scrivania"):
        assert redazione.maschera_testo(p) == p, p
    # il token vero, anche tagliato in coda a uno snippet, resta redatto
    coda = "…il bot è 123456789:" + "AAHk" + "x9Qz" + "LmNo…"
    assert "AAHkx9Qz" not in redazione.maschera_testo(coda)


# ── 04/10/2026: gli id dei task di Cline (timestamp in millisecondi) ──────────────────
def test_un_timestamp_in_millisecondi_non_e_un_telefono() -> None:
    """get_session su un task di Cline restituiva «sessionId»: «[telefono redatto]»: l'id è il
    timestamp in ms della creazione (13 cifre). Misurato dal vivo via MCP il 04/10/2026."""
    for innocuo in ("sessionId 1724270076001", '{"sessionId": "1724270076001"}',
                    "task 1758139200000 chiuso"):
        assert redazione.maschera_testo(innocuo) == innocuo, innocuo


def test_l_esenzione_millisecondi_e_stretta() -> None:
    """Solo 13 cifre di fila che cominciano per 1. Con separatori, con un'altra cifra in testa,
    o col `+` davanti, resta telefono: l'esenzione non deve mangiarsi la redazione."""
    for telefono in ("chiama 3331234567890 ora", "chiama 172-427-007-6001 ora",
                     "chiama +1724270076001 ora", "chiama 0039333123456 ora"):
        assert "[telefono redatto]" in redazione.maschera_testo(telefono), telefono


# ── i NOMI dei database non si storpiano (30/11/2026) ────────────────────────────────
# Misurato dal vivo via MCP: due archivi col nome che finisce in «<quattro cifre>-AAAAMMGG»
# uscivano da list_databases come «…-[telefono redatto]», e non si potevano più richiamare.
# I nomi qui sono inventati e composti a pezzi: nel repo non entra niente che abbia la forma
# di un telefono scritta intera.
_CIFRE = "2468" + "-" + "20260101"                       # la sagoma che il pattern ingoia
_NOME = "appunti-di-prova-" + _CIFRE
_NOMI = frozenset({_NOME, "voce-di-prova", "bundle_20260811-190343"})
_TEL = "+39 333 " + "1234567"


def test_senza_l_elenco_dei_nomi_il_nome_esce_storpiato_come_prima() -> None:
    """La controprova: è il difetto, e resta il comportamento di chi non passa `intatti`."""
    assert redazione.maschera_testo(_NOME) == "appunti-di-prova-" + redazione.SEGNAPOSTO_TEL


def test_il_nome_di_un_database_caricato_resta_intero() -> None:
    assert redazione.maschera_testo(_NOME, None, _NOMI) == _NOME
    assert redazione.maschera([_NOME, "voce-di-prova"], None, _NOMI) == [_NOME, "voce-di-prova"]
    assert redazione.maschera({"senza_indice": [_NOME], "db": _NOME}, None, _NOMI) == {
        "senza_indice": [_NOME], "db": _NOME}


def test_attorno_al_nome_la_redazione_continua() -> None:
    s = f"guarda in {_NOME}, poi chiama {_TEL} o scrivi a mario.rossi@example.com"
    out = redazione.maschera_testo(s, None, _NOMI)
    assert _NOME in out
    assert "1234567" not in out and "mario.rossi" not in out
    assert redazione.SEGNAPOSTO_TEL in out and redazione.SEGNAPOSTO_EMAIL in out
    # anche PRIMA del nome, e fra due nomi
    s = f"chiama {_TEL}, poi guarda in {_NOME} e scrivi a a@b.co, poi di nuovo in {_NOME}"
    out = redazione.maschera_testo(s, None, _NOMI)
    assert out == (f"chiama {redazione.SEGNAPOSTO_TEL}, poi guarda in {_NOME} e scrivi a "
                   f"{redazione.SEGNAPOSTO_EMAIL}, poi di nuovo in {_NOME}")


def test_l_esenzione_dei_nomi_e_stretta() -> None:
    """Solo il nome INTERO, fra due confini: le stesse cifre altrove restano un telefono."""
    for testo in (_CIFRE,                                  # la coda da sola non è un nome
                  "chiama " + _CIFRE,
                  "x" + _NOME,                             # attaccato a una lettera: non è lui
                  _NOME + "5",                             # con una cifra in più in coda: non è lui
                  _NOME.replace("appunti", "altri")):      # un nome che non è nell'elenco
        assert redazione.SEGNAPOSTO_TEL in redazione.maschera_testo(testo, None, _NOMI), testo
    # un telefono attaccato in coda al nome: il nome resta, il telefono no
    out = redazione.maschera_testo(_NOME + "-" + "3331234567", None, _NOMI)
    assert out == _NOME + "-" + redazione.SEGNAPOSTO_TEL


def test_un_archivio_chiamato_come_un_dato_da_coprire_NON_e_esentato() -> None:
    """La stretta: l'esenzione cura la sagoma «numero d'ordine e data», non «ogni nome che
    i pattern storpiano». Un archivio chiamato come un indirizzo, un numero o un token
    toglierebbe la maschera a quel dato in tutti i testi restituiti."""
    email = "mario.rossi" + "@" + "example.com"
    numero_intero = "333" + "1234567"
    telegram = "telegram-" + "333" + "1234567"            # un numero con un prefisso di testo
    con_prefisso = "export-" + "+39-333-" + "1234567"
    data_e_numero = "20260101" + "-" + "3331234567"       # tutto cifre: non è un nome con una data
    token = "ghp_" + "A1b2C3d4" * 5
    email_e_data = email + "-" + _CIFRE                   # la coda con la data non salva l'indirizzo
    solo_cifre = _CIFRE                                    # numero d'ordine e data, senza un nome attorno
    nomi = frozenset({email, numero_intero, telegram, con_prefisso, data_e_numero, token,
                      email_e_data, solo_cifre, _NOME})
    for dato in (email, numero_intero, telegram, con_prefisso, data_e_numero, token,
                 email_e_data, solo_cifre):
        assert not redazione._nome_esentabile(dato), dato
        frase = f"nel messaggio c'era {dato} scritto così"
        assert redazione.maschera_testo(frase, None, nomi) == redazione.maschera_testo(frase), dato
        assert redazione.maschera_testo(dato, None, nomi) == redazione.maschera_testo(dato) != dato, dato
    assert redazione._nome_esentabile(_NOME)               # e quello misurato resta esentato


def test_un_nome_con_una_data_e_ANCHE_un_numero_senza_data_non_e_esentato() -> None:
    """OGNI tratto preso dal pattern deve contenere una data: uno solo che non la contiene basta."""
    misto = _NOME + "~" + "333" + "1234567"
    assert redazione.maschera_testo(misto).count(redazione.SEGNAPOSTO_TEL) == 2   # due tratti presi
    assert not redazione._nome_esentabile(misto)
    assert redazione.maschera_testo(misto, None, frozenset({misto})) == redazione.maschera_testo(misto)


def test_la_data_dentro_il_nome_deve_essere_una_data_vera() -> None:
    for coda in ("2468" + "-" + "20261301", "2468" + "-" + "20260132", "2468" + "-" + "18990101",
                 "2468" + "-" + "202601011"):               # mese 13, giorno 32, secolo, nove cifre
        nome = "appunti-di-prova-" + coda
        assert not redazione._nome_esentabile(nome), nome


def test_un_valore_noto_dentro_il_nome_vince_sull_esenzione() -> None:
    """I valori dell'anagrafica si tolgono PRIMA: un nome di archivio che ne contiene uno
    non esentato resta mascherato, come prima della cura."""
    out = redazione.maschera_testo(_NOME, {"appunti"}, _NOMI)
    assert "appunti" not in out and redazione.SEGNAPOSTO_VALORE in out
    assert redazione.SEGNAPOSTO_TEL in out


def test_un_nome_spezzato_dai_marcatori_di_uno_snippet_non_e_esentato() -> None:
    spezzato = "«appunti»" + _NOME[len("appunti"):]
    assert redazione.SEGNAPOSTO_TEL in redazione.maschera_testo(spezzato, None, _NOMI)


def test_i_nomi_che_i_pattern_non_toccano_non_cambiano_niente() -> None:
    """Con un elenco di nomi innocui la redazione è la stessa, byte per byte."""
    innocui = frozenset({"voce-di-prova", "bundle_20260811-190343"})
    for s in ("voce-di-prova e " + _TEL, "a@b.co in bundle_20260811-190343", _NOME):
        assert redazione.maschera_testo(s, None, innocui) == redazione.maschera_testo(s)


def test_il_server_passa_alla_redazione_i_nomi_dei_database() -> None:
    """Il filo: senza questo, le prove qui sopra resterebbero verdi su una cura non collegata."""
    sorgente = _SERVER.read_text(encoding="utf-8")
    assert "redazione.maschera(risultato, noti, frozenset(db.available_dbs()))" in sorgente


# LO STESSO SEGRETO, PIÙ IN LÀ (02/01/2027): finto e composto a pezzi, come tutti quelli di questo file
_FINTO = "q7Rk2" + "Lm9Zx" + "4Tn8Wb" + "3Vc6"
_MASCHERATO = redazione.SEGNAPOSTO_CREDENZIALE


def test_l_uscita_di_echo_non_ridice_il_segreto_appena_coperto() -> None:
    testo = f"$ export BANCO_API_KEY={_FINTO}\n$ echo $BANCO_API_KEY\n{_FINTO}\n"
    assert redazione.maschera_testo(testo) == testo.replace(_FINTO, _MASCHERATO)


def test_il_segreto_si_toglie_anche_dagli_altri_messaggi_della_risposta() -> None:
    """Il comando e la sua uscita sono due messaggi, e l'ordine non conta: la ricerca li rende come capita."""
    risposta = {"righe": [{"snippet": f"uscita: {_FINTO}"}, {"snippet": f"DB_PASSWORD='{_FINTO}'"}], "altro": (_FINTO,)}
    fuori = redazione.maschera(risposta)
    assert _FINTO not in repr(fuori) and repr(fuori).count(_MASCHERATO) == 3
    assert redazione.maschera({"righe": [{"snippet": f"uscita: {_FINTO}"}]})["righe"][0]["snippet"] == f"uscita: {_FINTO}"


@pytest.mark.parametrize("prima,dopo", [
    ("https://example.invalid/?key=", "&x=1"), ("https://example.invalid/", "/avanti"), ("Bearer ", "."), ("«", "» e poi"),
    ("x=", "="), ("(", ")"), ('{"v":"', '"}'), ("nome.", ".json"), ("", "")])
def test_si_riconosce_in_ogni_compagnia(prima, dopo) -> None:
    fuori = redazione.maschera_testo(f"SERVICE_TOKEN={_FINTO}\n{prima}{_FINTO}{dopo}")
    assert _FINTO not in fuori and fuori.count(_MASCHERATO) == 2, fuori


def test_un_segreto_con_barre_e_uguali_in_coda() -> None:
    b64 = "aB3/" + _FINTO + "+/9x" + "=="
    for riga in (b64, "chiave=" + b64, f"'{b64}'"):
        fuori = redazione.maschera_testo(f"client_secret: {b64}\n{riga}")
        assert _FINTO not in fuori, fuori


@pytest.mark.parametrize("valore", [
    "/home/prova/chiavi/segreti2026", "client_secret_2024.json", "vault01.example.invalid",
    "01234567-89ab-4cde-8f01-23456789abcd", "recupero-20260811-v2", "settings.tokenv2.nome"])
def test_cio_che_non_ha_l_aria_di_un_segreto_resta_leggibile_altrove(valore) -> None:
    fuori = redazione.maschera_testo(f"TOKEN_FILE={valore}\nvedi {valore} nel deposito")
    assert f"vedi {valore} nel deposito" in fuori, fuori


def test_un_altra_parola_che_contiene_il_segreto_non_si_tocca_a_meta() -> None:
    altra = _FINTO + "AltreLettere"
    assert altra in redazione.maschera_testo(f"API_KEY={_FINTO}\n{altra}")


def test_il_segreto_evidenziato_dalla_ricerca_si_ricorda_lo_stesso() -> None:
    """Chi cerca proprio quella parola la riceve fra «»: accanto al nome e più in là."""
    fuori = redazione.maschera([f"SERVICE_TOKEN=«{_FINTO}»", f"uscita: {_FINTO}", f"e «{_FINTO}»"])
    assert _FINTO not in repr(fuori), fuori


_SHA = "9f3a1c7e5b2d4860" + "a7c9e1f3b5d70824" + "6c8e0a2b"           # la forma dell'id di un messaggio di Telegram


def test_l_id_di_un_messaggio_non_si_puo_far_sparire_da_chi_scrive() -> None:
    """A chi scrive in un gruppo basterebbe «secret=<id>»: quel messaggio non si aprirebbe più con get_context."""
    risposta = [{"uuid": _SHA, "snippet": "ciao"}, {"uuid": "altro", "snippet": f"secret={_SHA}", "copie_uuid": [_SHA]}]
    fuori = redazione.maschera(risposta)
    assert fuori[0]["uuid"] == _SHA and fuori[1]["copie_uuid"] == [_SHA] and _SHA not in fuori[1]["snippet"]
    # dove non è un id, la stessa forma è quella di `openssl rand -hex`, e si copre
    assert _SHA not in repr(redazione.maschera([{"snippet": f"secret={_SHA}"}, {"snippet": f"uscita {_SHA}"}]))


def test_il_nome_di_un_archivio_non_si_puo_far_sparire() -> None:
    nome = "casella-a1b2c3d4e5f6-prova"
    risposta = [{"db_name": nome, "testo": f"secret={nome}"}, {"testo": f"sta in {nome}"}]
    for o, intatti in ((risposta, frozenset()), (risposta[1:] + [f"secret={nome}"], frozenset({nome}))):
        assert f"sta in {nome}" in repr(redazione.maschera(o, None, intatti))


def test_il_segmento_del_connettore_si_ricorda_come_gli_altri() -> None:
    fuori = redazione.maschera([f"https://example.invalid/{_FINTO}/archive/mcp", f"$ cat segreto\n{_FINTO}\n"])
    assert _FINTO not in repr(fuori) and "/archive/mcp" in fuori[0]


@pytest.mark.parametrize("nome,riga", [
    ("in fondo con i puntini", f"uscita: {_FINTO[:9]}…"),
    ("in testa", f"…{_FINTO[5:]} e poi"), ("a 400 caratteri", "parola " * 55 + _FINTO[:15]), ("corsivo", f"_{_FINTO}_ qui")])
def test_tagliato_dal_bordo_o_in_corsivo(nome, riga) -> None:
    fuori = redazione.maschera([f"_api_token={_FINTO}_", riga])
    assert _MASCHERATO in fuori[1] and _FINTO[9:16] not in fuori[1] and _FINTO[:8] not in fuori[1], (nome, fuori)


def test_una_parola_corta_in_fondo_non_basta() -> None:
    assert redazione.maschera([f"SERVICE_TOKEN={_FINTO}", f"vedi {_FINTO[:7]}"])[1] == f"vedi {_FINTO[:7]}"


@pytest.mark.parametrize("riga", ["https://example.invalid/v1/{}/fine", "k.{}", "x={}&y", "({})"])
def test_un_segreto_con_le_barre_dentro_un_percorso(riga) -> None:
    b64 = "aB3/" + _FINTO + "+/9x"
    assert _FINTO not in repr(redazione.maschera([f"client_secret={b64}", riga.format(b64)]))


def test_cio_che_era_coperto_resta_coperto_con_qualunque_segreto_ricordato() -> None:
    """Ricordarne uno non deve mai scoprirne un altro: messi per primi, spezzavano la credenziale che li conteneva e il
    resto usciva in chiaro (un JWT, un tunnel, un'email)."""
    caso = random.Random(3)
    lettere = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"

    def parola(n: int) -> str:
        return "a7" + "".join(caso.choice(lettere) for _ in range(n))
    for _ in range(1_500):
        v, email, coda, corpo = parola(18), "utente" + parola(12), parola(14), "eyJ" + parola(20)
        gh, tg = parola(36), parola(33)
        frasi = [f"eyJ{parola(12)}.{corpo}.{v}", "gh" + f"p_{gh}", f"{caso.randint(10**8, 10**9)}:{tg}",
                 f"{email}@example.invalid", f"https://ab-cd.trycloudflare.com/{v}/{coda}",
                 f"https://example.invalid/{v}/archive/mcp", v, f"?key={v}&x", f"«{v}»"]
        o = [" ".join(caso.sample(frasi, 3)) for _ in range(3)]
        o += [f"api_key={caso.choice([v, email, corpo, gh, tg, coda])}" for _ in range(2)]
        senza = repr(redazione.maschera(o, None, frozenset(), redazione.Ricordati()))
        con = repr(redazione.maschera(o))
        for pezzo in (v, corpo, gh, tg, coda, "@example.invalid"):
            assert pezzo in senza or pezzo not in con, (pezzo, o, con)


@pytest.mark.parametrize("prima", ["+", "-", "\\n", "\\t", "\\r\\n", "\x1b[32m", "\x1b[1;32m", "[0m", "\\n+"])
def test_il_segreto_dopo_un_segno_un_a_capo_scritto_o_un_colore(prima) -> None:
    """È così che l'uscita di un comando sta in un archivio di sessioni: dentro un JSON, in un diff, colorata."""
    fuori = redazione.maschera([f"SERVICE_TOKEN={_FINTO}", f"uscita: {prima}{_FINTO}{prima} fine"])
    assert fuori[1] == f"uscita: {prima}{_MASCHERATO}{prima} fine"


def test_un_segreto_che_comincia_con_un_segno_si_riconosce_intero() -> None:
    b64 = "+" + _FINTO + "+"
    assert redazione.maschera([f"client_secret: {b64}", f"ecco {b64} qui"])[1] == f"ecco {_MASCHERATO} qui"


def test_una_parola_dopo_un_a_capo_scritto_non_cambia() -> None:
    testo = "riga\\nuova [32mverde +aggiunta -tolta"
    assert redazione.maschera([f"SERVICE_TOKEN={_FINTO}", testo])[1] == testo


@pytest.mark.parametrize("campo", ["uuid", "last_uuid", "sessionId", "session_id", "db", "stirpe", "stirpi_dichiarate", "mancanti"])
def test_i_campi_che_servono_a_richiamare_restano(campo) -> None:
    fuori = redazione.maschera([{campo: [_SHA]}, {"snippet": f"secret={_SHA}"}])
    assert fuori[0][campo] == [_SHA]


@pytest.mark.parametrize("campo,valore", [
    ("uuid", _SHA), ("uuid", "01234567-89ab-4cde-8f01-23456789abcd"), ("db_name", "casella-a1b2c3d4e5f6-20260811"),
    ("db", "claude-ai"), ("project", "progetto-di-prova"), ("speaker", "assistant"), ("sender", "telegram-gruppo"),
    ("ts", "2026-12-27T10:00:00Z")])
@pytest.mark.parametrize("davanti,dietro", [("", ""), ("", "x"), ("", "-zz9"), ("", "a1b2c3d4e5f6"), ("zz", ""), ("a1b2c3d4e5f6", ""),
                                            ("a1b2c3d4e5f6-", "-a1b2c3d4e5f6")])
def test_chi_scrive_non_fa_sparire_un_campo_con_qualcosa_attaccato(campo, valore, davanti, dietro) -> None:
    """Un campo corto sta sempre «al bordo» del suo testo: con `secret=<id>x` il taglio lo prendeva per un pezzo di quel
    segreto. Bastavano otto caratteri indovinabili, e spariva un archivio o chi parla in ogni riga (rilettura di Sagoma)."""
    senza = redazione.maschera({campo: valore})
    assert redazione.maschera([{campo: valore}, {"content": f"secret={davanti}{valore}{dietro}"}])[0] == senza


def test_un_identificativo_non_perde_nemmeno_un_suo_pezzo() -> None:
    """Il segreto ricordato può essere una PARTE dell'identificativo: basta a renderlo inservibile."""
    for campo, valore in (("source", f"telegram/{_SHA}/12"), ("project", f"lavoro {_FINTO}")):
        fuori = redazione.maschera([{campo: valore}, {"content": f"secret={_SHA} token={_FINTO}"}])
        assert fuori[0][campo] == valore


def test_un_messaggio_non_cambia_niente_fuori_dai_testi() -> None:
    """La regola che riassume le prove qui sopra, su risposte a caso: chi scrive un messaggio può ricopiarci qualunque campo,
    intero o mozzo, con qualunque cosa attaccata, accanto a un nome da segreto. I campi restano come sarebbero senza di lui."""
    caso = random.Random(11)
    sha = lambda: "".join(caso.choice("0123456789abcdef") for _ in range(40))      # noqa: E731
    attacchi = ("", "x", "-zz9", "_", "/", "=", ".", "+", "a1b2c3d4e5f6", "\\n", "…")
    for _ in range(400):
        campi = {"uuid": sha(), "parent_uuid": sha(), "ids": [sha(), sha()], "project": "progetto-" + sha()[:12],
                 "db_name": f"casella-{sha()[:12]}-20260811", "ts": "2026-12-27T10:00:00Z", "speaker": "assistant",
                 "sender": "telegram-gruppo", "voice": "unknown", "stirpe": sha(), "sessionId": sha(),
                 "source": f"telegram/{sha()}/12"}
        quale = caso.choice([v if isinstance(v, str) else v[0] for v in campi.values()])
        pezzo = caso.choice([quale, quale[:caso.randint(8, 30)], quale[-caso.randint(8, 30):]])
        ostile = f"secret={caso.choice(attacchi)}{pezzo}{caso.choice(attacchi)} api_key: {pezzo}{caso.choice(attacchi)}9z8y7x6w5v4u"
        riga = {**campi, "content": "ciao", "snippet": "un testo"}
        fuori = redazione.maschera([riga, {"content": ostile}])[0]
        senza = redazione.maschera([riga])[0]
        assert fuori == senza, (ostile, {k: (senza[k], fuori[k]) for k in fuori if fuori[k] != senza[k]})
