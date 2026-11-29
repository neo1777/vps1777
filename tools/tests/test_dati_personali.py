#!/usr/bin/env python3
"""Le prove di check_dati_personali.py. Tutti i dati qui sono INVENTATI: gli indirizzi stanno su domini che non
esistono come caselle vere di nessuno (ditta-inventata.it), i numeri sono sequenze di fantasia, il codice fiscale è
quello di scuola di «Mario Rossi» nato a Roma il 1° gennaio 1980, l'IBAN è l'esempio dei manuali.
Per non far scattare il controllo su questo stesso file, i dati sono costruiti a pezzi.

  python3 test_check_dati_personali.py
"""
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

QUI = Path(__file__).resolve().parents[2] / "security"
import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location("check_dati_personali", QUI / "check_dati_personali.py")
c = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(c)

MAIL = "mario.rossi" + "@" + "ditta-inventata.it"
CELL = "347" + " 12 34 567"
CELL_UNITO = "347" + "1234567"
INTERNAZ = "+" + "39 02 1234 5678"
CF = "RSSMRA80A01H501" + "U"
IBAN = "IT60 X054 2811 1010 0000 0123 " + "456"
PROFILO = "https://www.linkedin.com/" + "in/mario-rossi-12345678"


def tipi(riga):
    return sorted(t for t, _ in c.trova(riga))


class Forma(unittest.TestCase):
    def test_ogni_forma_si_vede(self):
        casi = {f"scrivimi a {MAIL} grazie": ["indirizzo email"],
                f"cell. {CELL}": ["numero di telefono"],
                f"chiamami al {CELL_UNITO}.": ["numero di telefono"],
                f"ufficio {INTERNAZ}": ["numero di telefono"],
                f"CF {CF}": ["codice fiscale"],
                f"bonifico su {IBAN}": ["IBAN"],
                f"il recruiter: {PROFILO}": ["profilo di una persona"],
                "scrivimi su wa.me/" + "393471234567": ["profilo di una persona"],
                f"| Mario | {MAIL} | {CELL} |": ["indirizzo email", "numero di telefono"]}
        for riga, attesi in casi.items():
            self.assertEqual(tipi(riga), attesi, riga)

    def test_cio_che_ne_ha_solo_l_aspetto_non_scatta(self):
        for riga in ["scrivi a nome@example.org o a tu@esempio.it",
                     "12345+abc@users.noreply.github.com",
                     "https://it.indeed.com/viewjob?jk=3471234567&from=serp",          # l'identificativo di un annuncio
                     "https://www.linkedin.com/jobs/view/4012345678/",                  # un annuncio, non una persona
                     "https://www.linkedin.com/company/ditta-inventata/",
                     "RAL 35000-40000, 3 giorni in sede, 2026-11-29 12:44:00",
                     "versione 3.12.4, commit 3471234abc, riga 3471234567890",          # troppo lungo per un cellulare
                     "CF di forma giusta ma inventato: " + CF[:15] + "X",              # il carattere di controllo non torna
                     "IBAN di forma giusta ma inventato: IT61 X054 2811 1010 0000 0123 456",
                     "su 587 annunci, 350 chiusi e 237 aperti",
                     "pip install pyyaml@6.0 ruff@0.15.22; uses: actions/checkout@v4.2.2",   # versioni, non caselle
                     "git clone git@github.com:utente/repo.git",
                     "il gruppo @flutterWork e l'utente @neo1777"]:
            self.assertEqual(tipi(riga), [], riga)

    def test_il_dato_non_esce_intero(self):
        m = c.maschera(MAIL)
        self.assertNotIn("rossi", m)
        self.assertNotIn("ditta", m)
        self.assertIn(str(len(MAIL)), m)

    def test_minuscolo_e_numeri_che_non_sono_telefoni(self):
        self.assertEqual(tipi("cf: " + CF.lower()), ["codice fiscale"])
        self.assertEqual(tipi("iban " + IBAN.lower()), ["IBAN"])
        self.assertEqual(tipi("la memoria è 3" + "121225472 byte, il limite 30" + "12345678"), [])   # 31x e 30x non sono cellulari

    def test_i_controlli_di_cifra(self):
        self.assertTrue(c.cf_valido(CF))
        self.assertFalse(c.cf_valido(CF[:15] + "X"))
        self.assertTrue(c.iban_valido(IBAN))
        self.assertFalse(c.iban_valido(IBAN.replace("IT60", "IT61")))


def lancia(repo, *argomenti):
    p = subprocess.run([sys.executable, str(QUI / "check_dati_personali.py"), "--repo", str(repo), *argomenti],
                       capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def repo_di_prova(t, files):
    r = Path(t)
    g = ["git", "-C", t, "-c", "user.name=prova", "-c", "user.email=prova@example.org"]
    subprocess.run(g[:3] + ["init", "-q", "-b", "main"], check=True)
    for nome, testo in files.items():
        (r / nome).parent.mkdir(parents=True, exist_ok=True)
        (r / nome).write_bytes(testo) if isinstance(testo, bytes) else (r / nome).write_text(testo, encoding="utf-8")
    subprocess.run(g + ["add", "-A"], check=True)
    subprocess.run(g + ["commit", "-q", "-m", "primo"], check=True)
    return r, g


def foglio(testo_cella: str) -> bytes:
    """Un .xlsx minimo: uno zip con le stringhe condivise."""
    import io
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("xl/sharedStrings.xml", f"<sst><si><t>Azienda</t></si><si><t>{testo_cella}</t></si></sst>")
        z.writestr("xl/worksheets/sheet1.xml", "<worksheet><sheetData><c t='s'><v>1</v></c></sheetData></worksheet>")
    return b.getvalue()


class SulRepo(unittest.TestCase):
    def test_repo_pulito_verde_e_dice_che_cosa_non_legge(self):
        with tempfile.TemporaryDirectory() as t:
            repo_di_prova(t, {"guida.md": "Scrivi a nome@example.org.\n", "foto.png": b"\x89PNG\0\0\0"})
            rc, out = lancia(t)
            self.assertEqual(rc, 0, out)
            self.assertIn("NON LETTI", out)
            self.assertIn("foto.png", out)

    def test_una_rubrica_e_rossa_col_file_e_la_riga_e_senza_il_dato(self):
        with tempfile.TemporaryDirectory() as t:
            repo_di_prova(t, {"contatti.md": f"# Contatti\n\n| Mario | {MAIL} | {CELL} |\n"})
            rc, out = lancia(t)
            self.assertEqual(rc, 1, out)
            self.assertIn("contatti.md:3 · indirizzo email", out)
            self.assertIn("contatti.md:3 · numero di telefono", out)
            self.assertNotIn(MAIL, out)
            self.assertNotIn(CELL, out)

    def test_dentro_un_foglio_di_calcolo(self):
        with tempfile.TemporaryDirectory() as t:
            repo_di_prova(t, {"dati/annunci.xlsx": foglio(f"referente: {MAIL}")})
            rc, out = lancia(t)
            self.assertEqual(rc, 1, out)
            self.assertIn("dati/annunci.xlsx · indirizzo email", out)
        with tempfile.TemporaryDirectory() as t:
            repo_di_prova(t, {"dati/annunci.xlsx": foglio("https://it.indeed.com/viewjob?jk=3471234567")})
            self.assertEqual(lancia(t)[0], 0)

    def test_un_foglio_che_non_si_apre_e_rosso(self):
        import io
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:      # 60 MB di zeri: sul disco pochi kB
            z.writestr("xl/sharedStrings.xml", b"0" * 60_000_000)
        with tempfile.TemporaryDirectory() as t:
            repo_di_prova(t, {"dati/bomba.xlsx": b.getvalue(), "dati/rotto.xlsx": b"PK non sono uno zip"})
            rc, out = lancia(t)
            self.assertEqual(rc, 1, out)          # non passa in silenzio: va guardato a mano
            self.assertIn("dati/bomba.xlsx · documento che non si è potuto aprire", out)
            self.assertIn("dati/rotto.xlsx · documento che non si è potuto aprire", out)

    def ramo(self, t, base_files, nuovi):
        """Un repo con `base_files` su main e un ramo «contributo» che aggiunge `nuovi`. Rende (uscita, stampa)."""
        r, g = repo_di_prova(t, base_files)
        subprocess.run(g + ["checkout", "-q", "-b", "contributo"], check=True)
        for nome, testo in nuovi.items():
            (r / nome).parent.mkdir(parents=True, exist_ok=True)
            (r / nome).write_bytes(testo) if isinstance(testo, bytes) else (r / nome).write_text(testo, encoding="utf-8")
        subprocess.run(g + ["add", "-A"], check=True)
        subprocess.run(g + ["commit", "-q", "-m", "contributo"], check=True)
        return lancia(t, "--base", "main")

    def test_la_pull_request_non_si_porta_le_sue_eccezioni(self):
        # il buco trovato da chi ha riletto: il ramo aggiunge un dato e, insieme, la configurazione che lo ammette
        with tempfile.TemporaryDirectory() as t:
            rc, out = self.ramo(t, {"a.md": "x\n"}, {"contatti.md": f"{MAIL}\n",
                                                      ".dati-personali.json": json.dumps({"ammessi_regex": [".*"]})})
            self.assertEqual(rc, 1, out)
            self.assertIn("contatti.md:1 · indirizzo email", out)
        with tempfile.TemporaryDirectory() as t:     # lo stesso con non_guardare
            rc, out = self.ramo(t, {"a.md": "x\n"}, {"contatti.md": f"{MAIL}\n",
                                                      ".dati-personali.json": json.dumps({"non_guardare": ["*"]})})
            self.assertEqual(rc, 1, out)
        with tempfile.TemporaryDirectory() as t:     # l'eccezione già unita sulla base, invece, vale
            rc, out = self.ramo(t, {"a.md": "x\n", ".dati-personali.json": json.dumps({"ammessi": [MAIL]})},
                                {"contatti.md": f"{MAIL}\n"})
            self.assertEqual(rc, 0, out)

    def test_un_nome_con_accenti_e_spazi_si_guarda(self):
        with tempfile.TemporaryDirectory() as t:
            rc, out = self.ramo(t, {"a.md": "x\n"}, {"il mio curriculum però.md": f"cell {CELL}\n"})
            self.assertEqual(rc, 1, out)
            self.assertIn("il mio curriculum però.md:1 · numero di telefono", out)

    def test_il_dato_nel_nome_del_file(self):
        with tempfile.TemporaryDirectory() as t:
            rc, out = self.ramo(t, {"a.md": "x\n"}, {f"cv-{MAIL}.pdf": b"%PDF-1.4\0\0"})
            self.assertEqual(rc, 1, out)
            self.assertIn("nel nome del file · indirizzo email", out)
            self.assertNotIn(MAIL, out)

    def test_un_telefono_spezzato_da_word_e_la_chiocciola_scritta_come_entita(self):
        import io
        def docx(corpo):
            b = io.BytesIO()
            with zipfile.ZipFile(b, "w") as z:
                z.writestr("word/document.xml", f"<w:document><w:body>{corpo}</w:body></w:document>")
            return b.getvalue()
        spezzato = "<w:p><w:r><w:t>" + CELL_UNITO[:3] + "</w:t></w:r><w:proofErr/><w:r><w:t>" + CELL_UNITO[3:] + "</w:t></w:r></w:p>"
        entita = "<w:p><w:r><w:t>" + MAIL.replace("@", "&#64;") + "</w:t></w:r></w:p>"
        vicini = "<w:p><w:r><w:t>nel 2024 erano 350</w:t></w:r></w:p><w:p><w:r><w:t>1234567 visite</w:t></w:r></w:p>"
        with tempfile.TemporaryDirectory() as t:
            repo_di_prova(t, {"cv.docx": docx(spezzato)})
            rc, out = lancia(t)
            self.assertEqual(rc, 1, out)
            self.assertIn("cv.docx · numero di telefono", out)
        with tempfile.TemporaryDirectory() as t:
            repo_di_prova(t, {"cv.docx": docx(entita)})
            self.assertIn("cv.docx · indirizzo email", lancia(t)[1])
        with tempfile.TemporaryDirectory() as t:     # due paragrafi diversi non si incollano in un telefono
            repo_di_prova(t, {"note.docx": docx(vicini)})
            self.assertEqual(lancia(t)[0], 0)

    def test_un_divieto_non_guarda_le_maiuscole_un_eccezione_si(self):
        """«*.pdf» vietato ferma anche «CV.PDF» (provato su un repo ospite il 29/11/2026: passava).
        L'eccezione invece resta esatta: «guida/guida.pdf» non ammette «Guida/GUIDA.PDF»."""
        cfg = json.dumps({"file_vietati": ["*.pdf", "STATO.md", "Tracker_candidature*.xlsx"],
                          "non_guardare": ["guida/guida.pdf"]})
        with tempfile.TemporaryDirectory() as t:
            repo_di_prova(t, {".dati-personali.json": cfg, "guida/guida.pdf": b"%PDF-1.4\0",
                              "sub/cv.PDF": b"%PDF-1.4\0", "Stato.MD": "x\n",
                              "sub/tracker_candidature.XLSX": b"PK\0", "Guida/GUIDA.PDF": b"%PDF-1.4\0"})
            rc, out = lancia(t)
            self.assertEqual(rc, 1, out)
            for nome in ("sub/cv.PDF", "Stato.MD", "sub/tracker_candidature.XLSX", "Guida/GUIDA.PDF"):
                self.assertIn(f"{nome} · file che il repo dichiara da non pubblicare mai", out)
            self.assertIn("SALTATI per configurazione (1): guida/guida.pdf", out)

    def test_abbassare_le_maiuscole_non_restringe_un_divieto(self):
        """Con una classe negata il solo confronto abbassato vieterebbe meno di prima (dalla rilettura)."""
        cfg = json.dumps({"file_vietati": ["x[!A-Z].pdf"]})
        with tempfile.TemporaryDirectory() as t:
            repo_di_prova(t, {".dati-personali.json": cfg, "xa.pdf": b"%PDF-1.4\0"})
            rc, out = lancia(t)
            self.assertEqual(rc, 1, out)
            self.assertIn("xa.pdf · file che il repo dichiara da non pubblicare mai", out)

    def test_un_pdf_nuovo_vietato_e_quello_che_c_e_gia_no(self):
        cfg = json.dumps({"file_vietati": ["*.pdf"], "non_guardare": ["guida/guida.pdf"]})
        with tempfile.TemporaryDirectory() as t:
            rc, out = self.ramo(t, {"guida/guida.pdf": b"%PDF-1.4\0", ".dati-personali.json": cfg}, {"mio-cv.pdf": b"%PDF-1.4\0\0"})
            self.assertEqual(rc, 1, out)
            self.assertIn("mio-cv.pdf · file che il repo dichiara da non pubblicare mai", out)
            self.assertNotIn("guida/guida.pdf · file", out)
            subprocess.run(["git", "-C", t, "checkout", "-q", "main"], check=True)
            rc, out = lancia(t)                    # sul repo intero il PDF che c'è già resta ammesso, e detto
            self.assertEqual(rc, 0, out)
            self.assertIn("SALTATI per configurazione (1): guida/guida.pdf", out)

    def test_in_locale_guarda_anche_i_file_non_ancora_aggiunti(self):
        with tempfile.TemporaryDirectory() as t:
            r, _ = repo_di_prova(t, {"a.md": "x\n", ".gitignore": "privato/\n"})
            (r / "nuovo.md").write_text(f"{MAIL}\n", encoding="utf-8")
            (r / "privato").mkdir()
            (r / "privato" / "mio.md").write_text(f"{CELL}\n", encoding="utf-8")
            rc, out = lancia(t)
            self.assertEqual(rc, 1, out)
            self.assertIn("nuovo.md:1", out)
            self.assertNotIn("privato/mio.md", out)      # ciò che il repo ignora non uscirà

    def test_solo_cio_che_il_ramo_aggiunge(self):
        with tempfile.TemporaryDirectory() as t:
            r, g = repo_di_prova(t, {"vecchio.md": f"un contatto di prima: {MAIL}\n", "guida.md": "riga uno\n"})
            subprocess.run(g + ["checkout", "-q", "-b", "contributo"], check=True)
            (r / "guida.md").write_text("riga uno\nriga due, pulita\n", encoding="utf-8")
            subprocess.run(g + ["commit", "-qam", "pulito"], check=True)
            rc, out = lancia(t, "--base", "main")
            self.assertEqual(rc, 0, out)          # il dato di prima non è di questo contributo
            (r / "guida.md").write_text(f"riga uno\nriga due, pulita\nchiamami: {CELL}\n", encoding="utf-8")
            subprocess.run(g + ["commit", "-qam", "col telefono"], check=True)
            rc, out = lancia(t, "--base", "main")
            self.assertEqual(rc, 1, out)
            self.assertIn("guida.md:3 · numero di telefono", out)
            self.assertNotIn("vecchio.md", out)

    def test_la_configurazione(self):
        with tempfile.TemporaryDirectory() as t:
            cfg = {"ammessi": [MAIL], "file_vietati": ["STATO.md", "Tracker_candidature*.xlsx"], "non_guardare": ["vecchio/*"]}
            repo_di_prova(t, {"README.md": f"contatto pubblico: {MAIL}\n", ".dati-personali.json": json.dumps(cfg),
                              "vecchio/rubrica.md": f"{CELL}\n"})
            rc, out = lancia(t)
            self.assertEqual(rc, 0, out)
            self.assertIn("SALTATI per configurazione (1): vecchio/rubrica.md", out)   # lo dice, non lo tace
        with tempfile.TemporaryDirectory() as t:
            repo_di_prova(t, {"kit/STATO.md": "pulito\n", ".dati-personali.json": json.dumps(cfg)})
            rc, out = lancia(t)
            self.assertEqual(rc, 1, out)
            self.assertIn("kit/STATO.md · file che il repo dichiara da non pubblicare mai", out)

    def test_quando_non_puo_guardare_lo_dice_ed_esce_2(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(lancia(t)[0], 2)                                  # non è un repo git
            repo_di_prova(t, {"a.md": "x\n", ".dati-personali.json": "{rotto"})
            self.assertEqual(lancia(t)[0], 2)                                  # configurazione illeggibile
        with tempfile.TemporaryDirectory() as t:                               # un refuso in una chiave non spegne la regola
            repo_di_prova(t, {"a.md": "x\n", ".dati-personali.json": json.dumps({"file_vietatii": ["STATO.md"]})})
            rc, out = lancia(t)
            self.assertEqual(rc, 2, out)
            self.assertIn("file_vietatii", out)
        with tempfile.TemporaryDirectory() as t:
            repo_di_prova(t, {"a.md": "x\n"})
            rc, out = lancia(t, "--base", "ramo-che-non-esiste")
            self.assertEqual(rc, 2, out)



# ── il cablaggio dell'action (29/11/2026): com'è in CI, su un clone corto ──────────────────────
import os  # noqa: E402

RADICE = QUI.parent
ACTION = RADICE / ".github" / "actions" / "dati-personali"


def _script_dell_action() -> str:
    righe = (ACTION / "action.yml").read_text(encoding="utf-8").split("run: |\n", 1)[1].splitlines()
    return "\n".join(r[8:] if r.startswith(" " * 8) else r.strip() for r in righe) + "\n"


def _g(repo, *a):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=prova", "-c", "user.email=prova@example.org",
                           "-c", "commit.gpgsign=false", *a], check=True, capture_output=True, text=True).stdout.strip()


def _corri_l_action(dove, base=""):
    env = {k: v for k, v in os.environ.items() if not k.startswith("DATI_PERSONALI")}
    env.update(DATI_PERSONALI_BASE_PR=base, DATI_PERSONALI_CHIESTA="", GITHUB_ACTION_PATH=str(ACTION))
    p = subprocess.run(["bash", "-c", _script_dell_action()], cwd=dove, env=env, capture_output=True, text=True,
                       timeout=120)
    return p.returncode, p.stdout + p.stderr


class Cablaggio(unittest.TestCase):
    def _origine(self, t):
        """Un repo «di chi cura» con una base pulita, e sopra l'unione di una pull request che porta un
        indirizzo e si aggiunge da sé l'eccezione che lo copre."""
        o = Path(t) / "origine"
        o.mkdir()
        _g(o, "init", "-q", "-b", "main")
        (o / "LEGGIMI.md").write_text("un repo qualunque\n", encoding="utf-8")
        _g(o, "add", "-A")
        _g(o, "commit", "-q", "-m", "base")
        base = _g(o, "rev-parse", "HEAD")
        (o / "contatti.md").write_text(f"scrivi a {MAIL}\n", encoding="utf-8")
        (o / ".dati-personali.json").write_text(json.dumps({"ammessi_regex": [".*"]}), encoding="utf-8")
        _g(o, "add", "-A")
        _g(o, "commit", "-q", "-m", "contributo")
        _g(o, "config", "uploadpack.allowAnySHA1InWant", "true")
        return o, base

    def test_su_un_clone_corto_la_base_si_va_a_prendere_e_l_eccezione_del_contributore_non_vale(self):
        with tempfile.TemporaryDirectory() as t:
            o, base = self._origine(t)
            corto = Path(t) / "corto"
            subprocess.run(["git", "clone", "-q", "--depth=1", f"file://{o}", str(corto)], check=True,
                           capture_output=True)
            self.assertNotEqual(subprocess.run(["git", "-C", str(corto), "cat-file", "-e", f"{base}^{{commit}}"],
                                               capture_output=True).returncode, 0)        # la base lì non c'è
            esito, detto = _corri_l_action(corto, base)
            self.assertEqual(esito, 1, detto)
            self.assertIn("contatti.md:1 · indirizzo email", detto)
            self.assertNotIn(MAIL, detto)                                                  # mai il dato intero

    def test_senza_una_pull_request_guarda_tutto_il_repo_con_la_configurazione_sul_disco(self):
        with tempfile.TemporaryDirectory() as t:
            o, _ = self._origine(t)
            esito, detto = _corri_l_action(o)
            self.assertEqual(esito, 0, detto)        # sul disco l'eccezione c'è: è la scelta di chi cura il repo

    def test_lo_script_dell_action_non_interpola_niente(self):
        testo = (ACTION / "action.yml").read_text(encoding="utf-8")
        self.assertIn("DATI_PERSONALI_BASE_PR: ${{ github.event.pull_request.base.sha }}", testo)
        self.assertNotIn("${{", testo.split("run: |", 1)[1])
        self.assertEqual((ACTION / ".." / ".." / ".." / "security" / "check_dati_personali.py").resolve(),
                         QUI / "check_dati_personali.py")


class SuVps1777(unittest.TestCase):
    def test_questo_repo_e_pulito_e_ogni_eccezione_ha_il_suo_perche(self):
        esito, detto = lancia(RADICE)
        self.assertEqual(esito, 0, detto)
        cfg = json.loads((RADICE / ".dati-personali.json").read_text(encoding="utf-8"))
        eccezioni = [v for k in ("ammessi", "ammessi_regex", "non_guardare") for v in cfg.get(k, [])]
        senza = [v for v in eccezioni if len(str(cfg.get("perche", {}).get(v, "")).strip()) < 20]
        self.assertFalse(senza, f"eccezioni senza una ragione scritta in «perche»: {senza}")


def test_un_decoratore_non_e_un_indirizzo() -> None:
    """A livello di modulo: è anche il gancio che il presidio dei ganci cerca in ogni file."""
    assert tipi("riga\\n@" + "mcp.tool()") == []
    assert tipi("vedi n@" + "mcp.tool() nel server") == []


if __name__ == "__main__":
    test_un_decoratore_non_e_un_indirizzo()
    unittest.main(verbosity=1)
