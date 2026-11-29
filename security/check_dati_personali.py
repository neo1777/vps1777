#!/usr/bin/env python3
"""check_dati_personali.py — cerca in un repo i dati personali che si riconoscono per forma.

Scritto da chi rilegge la sicurezza di questo repo, per un repo che riceve contributi da più persone;
vive qui perché serve anche a vps1777 (pubblico, con la regola «niente dati personali») e perché
un altro repo lo richiami a una versione fissata invece di copiarlo (`.github/actions/dati-personali`).

Che cosa vede: indirizzi email, numeri di telefono, link a profili di persone, codici fiscali e IBAN (questi due
solo se il carattere di controllo torna: una stringa che ne ha solo l'aspetto non è un dato), e i file che il repo
dichiara «da non pubblicare mai». Apre anche i documenti che sono uno zip di testo (.xlsx, .docx, .odt, .ods).
Che cosa NON vede: i nomi di persone, i testi, una storia che fa riconoscere qualcuno. Non hanno una forma: restano
alla rilettura di chi unisce. Non cerca segreti né conversazioni incollate: quello è un altro controllo.

Uso:
  python3 check_dati_personali.py                    # tutti i file tracciati dal repo in cui ti trovi
  python3 check_dati_personali.py --base origin/main # solo ciò che il ramo aggiunge rispetto a origin/main
  python3 check_dati_personali.py FILE [FILE…]       # i file indicati (anche fuori da git)
Opzioni: --repo DIR (default: la cartella corrente), --config FILE (default: .dati-personali.json nel repo).
Con --base la configurazione si legge DALLA BASE, non dal ramo: valgono solo le eccezioni che chi cura il repo ha già
unito. Altrimenti una pull request potrebbe portarsi dietro la sua lista di «ammessi» e passare verde.
Senza --base guarda anche i file nuovi non ancora tracciati (ma non quelli ignorati), perché serve prima del commit.

La configurazione, facoltativa, è un JSON del repo:
  {"ammessi": ["contatto@example.org"],            # valori esatti che si possono pubblicare
   "ammessi_regex": ["@users\\.noreply\\.github\\.com$"],
   "file_vietati": ["STATO.md", "Tracker_candidature*.xlsx", "token.txt"],   # nomi che non entrano mai
   "non_guardare": ["guida/guida.pdf"]}               # file che il controllo salta (li dichiara, non li tace)
Una chiave che non è fra queste quattro ferma il controllo (esce 2): un refuso spegnerebbe la regola in silenzio.

Il dato trovato NON viene stampato intero: l'uscita finisce nei log pubblici della CI.
Esce 0 se non trova niente, 1 se trova qualcosa, 2 se non ha potuto guardare.
"""
from __future__ import annotations

import argparse
import fnmatch
import html
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ZIP_DI_TESTO = (".xlsx", ".docx", ".pptx", ".odt", ".ods", ".odp")
NOME_CONFIG = ".dati-personali.json"
# `perche` è una mappa libera «eccezione: ragione»: non cambia che cosa si guarda, serve a chi rilegge
CHIAVI_CONFIG = {"ammessi", "ammessi_regex", "file_vietati", "non_guardare", "perche"}
TETTO_BYTE = 5_000_000       # il file com'è sul disco
TETTO_APERTO = 50_000_000    # un documento compresso, una volta aperto
TETTO_PARTI = 2_000          # quanti pezzi di testo può avere
# i domini riservati agli esempi (RFC 2606 e 6761) e gli indirizzi che GitHub dà per nascondere la mail
RE_ESEMPIO = re.compile(r"(?i)@(?:[\w-]+\.)*(?:example\.(?:org|com|net)|esempio\.it|[\w-]+\.(?:invalid|test|example|localhost))$"
                        r"|@users\.noreply\.github\.com$|^noreply@")
RE_URL = re.compile(r"(?i)\b(?:https?://|www\.)[^\s<>\"')\]]+")
# il dominio finisce con lettere: «pacchetto@6.0» e «azione@v1.2» sono versioni, non caselle; «git@host:» è un clone
RE_EMAIL = re.compile(r"(?<![\w.+-])(?!git@)[\w.+-]+@(?:[\w-]+\.)+[A-Za-z]{2,24}(?![\w-]|\.\w|\()")
RE_PROFILO = re.compile(r"(?i)\b(?:[\w-]+\.)?linkedin\.com/(?:in|pub)/[\w%.-]+|\bwa\.me/\+?\d{6,}|\bfacebook\.com/profile\.php\?id=\d+")
# un telefono: col prefisso internazionale, oppure un cellulare italiano (3xx e sette cifre, dieci in tutto)
RE_TEL_INTERNAZIONALE = re.compile(r"(?<![\w+])\+\d{1,3}(?:[\s./-]?\d{2,4}){2,5}(?!\d)")
# le cifre possono essere raggruppate in qualunque modo (tre e sette, tre-due-due-tre, coi punti).
# Ma il prefisso (3xx) o sta attaccato a tutto il resto, o è staccato dal resto: «35000-40000» è una RAL.
# I prefissi dei cellulari italiani vanno da 320 a 399: un numero di dieci cifre che comincia per 30 o 31 non lo è.
# Uno che comincia per 32-39 (tre gibibyte scritti in byte, per dire) ne ha la forma, e scatta: è un limite noto.
RE_CELLULARE = re.compile(r"(?<![\w+./-])3[2-9]\d(?:\d{6,7}|[\s./-]\d(?:[\s./-]?\d){5,6})(?![\w-])")
RE_CF = re.compile(r"(?<![A-Z0-9])[A-Z]{6}\d{2}[A-EHLMPRST]\d{2}[A-Z]\d{3}[A-Z](?![A-Z0-9])")   # sulla riga in maiuscolo
RE_IBAN = re.compile(r"(?<![A-Z0-9])[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,3})?(?![A-Z0-9])")
CF_DISPARI = dict(zip("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                      [1, 0, 5, 7, 9, 13, 15, 17, 19, 21, 1, 0, 5, 7, 9, 13, 15, 17, 19, 21, 2, 4, 18, 20, 11, 3, 6, 8,
                       12, 14, 16, 10, 22, 25, 24, 23]))


def cf_valido(cf: str) -> bool:
    somma = sum(CF_DISPARI[c] if i % 2 == 0 else (int(c) if c.isdigit() else ord(c) - 65) for i, c in enumerate(cf[:15]))
    return chr(65 + somma % 26) == cf[15]


def iban_valido(iban: str) -> bool:
    s = iban.replace(" ", "")
    if not 15 <= len(s) <= 34:
        return False
    return int("".join(str(int(c, 36)) for c in s[4:] + s[:4])) % 97 == 1


def maschera(v: str) -> str:
    """Quanto basta per ritrovarlo nel file, non abbastanza per leggerlo dal log."""
    v = v.strip()
    return v[:2] + "…" + v[-2:] + f" ({len(v)} caratteri)" if len(v) > 6 else "…" + f" ({len(v)} caratteri)"


def trova(riga: str) -> list[tuple[str, str]]:
    """[(tipo, valore)] in una riga di testo."""
    out = [("profilo di una persona", m.group(0)) for m in RE_PROFILO.finditer(riga)]
    out += [("indirizzo email", m.group(0)) for m in RE_EMAIL.finditer(riga) if not RE_ESEMPIO.search(m.group(0))]
    maiuscola = riga.upper()   # un codice fiscale o un IBAN scritti in minuscolo sono lo stesso dato
    out += [("codice fiscale", m.group(0)) for m in RE_CF.finditer(maiuscola) if cf_valido(m.group(0))]
    out += [("IBAN", m.group(0)) for m in RE_IBAN.finditer(maiuscola) if iban_valido(m.group(0))]
    # i numeri dentro un indirizzo web (l'identificativo di un annuncio) non sono telefoni
    senza_url = RE_URL.sub(" ", riga)
    visti: list[str] = []
    for m in list(RE_TEL_INTERNAZIONALE.finditer(senza_url)) + list(RE_CELLULARE.finditer(senza_url)):
        cifre = re.sub(r"\D", "", m.group(0))
        if 9 <= len(cifre) <= 15 and not any(cifre in v or v in cifre for v in visti):
            visti.append(cifre)
            out.append(("numero di telefono", m.group(0)))
    return out


def nel_nome(f: str) -> list[tuple[str, str]]:
    """Ciò che ha la forma di un dato dentro il percorso di un file. L'estensione si toglie prima, o finirebbe dentro il dominio di una email."""
    return trova(re.sub(r"\.[A-Za-z0-9]{1,5}$", "", f))


def nome_sicuro(f: str) -> str:
    """Il percorso com'è, ma senza il dato che porta nel nome: anche i nomi finiscono nei log."""
    for _, valore in nel_nome(f):
        f = f.replace(valore, "[…]")
    return f


def testo_di(percorso: Path) -> list[str] | None:
    """Le righe di testo di un file; None se non è testo (un'immagine, un PDF: il controllo non li legge)."""
    try:
        if percorso.stat().st_size > TETTO_BYTE:
            return None
        if percorso.suffix.lower() in ZIP_DI_TESTO:
            with zipfile.ZipFile(percorso) as z:
                parti = [i for i in z.infolist() if i.filename.endswith((".xml", ".rels"))]
                # un documento costruito per esplodere (poco compresso, enorme aperto) non si apre: lo guarda chi unisce
                if len(parti) > TETTO_PARTI or sum(i.file_size for i in parti) > TETTO_APERTO:
                    return None
                pezzi = [z.read(i).decode("utf-8", "replace") for i in parti]
            # Una cella o un paragrafo per riga. Dentro, i marcatori si tolgono SENZA metterci uno spazio: Word spezza
            # una parola in più pezzi da sé (la correzione ortografica), e un telefono diviso in due non si vedrebbe.
            # Lo stacco fra una cella e l'altra lo dà già la divisione in righe. Le entità (&#64; è la chiocciola) si sciolgono.
            return [html.unescape(re.sub(r"<[^>]+>", "", p))
                    for p in re.split(r"(?=<(?:si|c|row|w:p|a:p|text:p|table:table-cell)[ >/])", "\n".join(pezzi))]
        grezzo = percorso.read_bytes()
    except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError):  # anche cifrato, o compresso in un modo ignoto
        return None
    if b"\0" in grezzo[:8000]:
        return None
    return grezzo.decode("utf-8", "replace").splitlines()


def git(repo: Path, *a: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True)


def aggiunte(repo: Path, base: str) -> dict[str, set[int] | None] | None:
    """file → numeri delle righe aggiunte rispetto a `base` (None: il file intero, per i binari). None se git non sa."""
    # -z: senza, git scrive i nomi con accenti o spazi fra virgolette e in ottale, e il file «non si trova»
    # `base...HEAD` parte dal punto in cui il ramo si è staccato, e vuole la storia. In CI il clone è
    # corto e quel punto spesso non c'è: lì HEAD è già l'unione della pull request con la base, e il
    # confronto diretto `base HEAD` dà le stesse righe aggiunte senza bisogno della storia.
    confronto = [f"{base}...HEAD"]
    nomi = git(repo, "diff", "-z", "--name-only", "--diff-filter=AMR", *confronto)
    if nomi.returncode != 0:
        confronto = [base, "HEAD"]
        nomi = git(repo, "diff", "-z", "--name-only", "--diff-filter=AMR", *confronto)
    if nomi.returncode != 0:
        return None
    out: dict[str, set[int] | None] = {}
    for f in [x for x in nomi.stdout.split("\0") if x]:
        if f.lower().endswith(ZIP_DI_TESTO):
            out[f] = None
            continue
        righe, n = set(), 0
        for r in git(repo, "diff", "-U0", *confronto, "--", f).stdout.splitlines():
            m = re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)", r)
            if m:
                n = int(m.group(1))
            elif r.startswith("+") and not r.startswith("+++"):
                righe.add(n)
                n += 1
        out[f] = righe
    return out


def _configurazione(repo: Path, base: str | None, esplicita: str | None) -> dict:
    """La configurazione del repo. Con `base` (una pull request) si legge DA LÌ: valgono le eccezioni già
    unite, non quelle che la pull request porta con sé. Alza ValueError (o simili) se non si può usare."""
    pc = Path(esplicita) if esplicita else repo / NOME_CONFIG
    if esplicita or not base:
        grezza = pc.read_text(encoding="utf-8") if pc.is_file() else "{}"
    else:
        p = git(repo, "show", f"{base}:{NOME_CONFIG}")
        grezza = p.stdout if p.returncode == 0 else "{}"
    cfg = json.loads(grezza)
    if not isinstance(cfg, dict):
        raise ValueError("non è un oggetto")
    ignote = sorted(set(cfg) - CHIAVI_CONFIG)
    if ignote:
        raise ValueError(f"chiavi che non conosco: {', '.join(ignote)} (le chiavi sono {', '.join(sorted(CHIAVI_CONFIG))})")
    return cfg


def _da_guardare(repo: Path, file: list[str], base: str | None) -> dict[str, set[int] | None] | str:
    """file → righe da guardare (None: tutte). Una stringa, il perché, se non si può sapere che cosa guardare."""
    if file:
        return {f: None for f in file}
    if base:
        trovati = aggiunte(repo, base)
        if trovati is None:
            return f"git non sa confrontare con «{base}» (la base non si trova: è un commit che questo clone conosce?)"
        return trovati
    # i tracciati e i nuovi non ancora aggiunti (non gli ignorati): in locale serve prima del commit
    p = git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    if p.returncode != 0:
        return f"{repo} non è un repo git: indica i file a mano"
    return {f: None for f in p.stdout.split("\0") if f}


class _Giro:
    """Un giro del controllo: la configurazione, e ciò che si è trovato, saltato, non letto, non trovato."""

    def __init__(self, repo: Path, cfg: dict) -> None:
        self.repo, self.cfg = repo, cfg
        self.ammessi = set(cfg.get("ammessi") or [])
        self.ammessi_re = [re.compile(x) for x in cfg.get("ammessi_regex") or []]
        self.rilievi: list[str] = []
        self.non_letti: list[str] = []
        self.saltati: list[str] = []
        self.spariti: list[str] = []

    def buono(self, valore: str) -> bool:
        return valore in self.ammessi or any(r.search(valore) for r in self.ammessi_re)

    def _fuori_per_configurazione(self, f: str) -> bool:
        """True se il file non si apre: saltato per configurazione, oppure vietato (ed è un rilievo)."""
        nome = f.rsplit("/", 1)[-1]
        # le eccezioni dichiarate vengono prima dei divieti: così «*.pdf» vietato non tocca il PDF che c'è già
        if any(fnmatch.fnmatchcase(f, v) for v in self.cfg.get("non_guardare") or []):
            self.saltati.append(f)
            return True
        # i divieti NON guardano le maiuscole (29/11/2026): «*.pdf» vietato deve fermare anche «CV.PDF»,
        # e chi scrive la configurazione non deve saperlo. Le eccezioni qui sopra invece restano esatte:
        # un'eccezione che si allarga da sola è una soglia abbassata.
        basso, nome_basso = f.lower(), nome.lower()
        # Tutti e due i confronti, l'esatto e l'abbassato: con una classe negata («x[!A-Z].pdf») il solo
        # abbassato vieterebbe MENO di prima. Così il cambio può solo allargare i divieti.
        if any(fnmatch.fnmatchcase(x, m) for v in self.cfg.get("file_vietati") or []
               for x, m in ((nome, v), (f, v), (nome_basso, v.lower()), (basso, v.lower()))):
            self.rilievi.append(f"{nome_sicuro(f)} · file che il repo dichiara da non pubblicare mai")
            return True
        return False

    def _righe_del_file(self, f: str, percorso: Path) -> list[str] | None:
        """Le righe da leggere; None (e la nota al posto giusto) se il file non c'è o non si legge."""
        if not percorso.is_file():
            self.spariti.append(f)   # git lo nomina e sul disco non c'è: non l'ho guardato, e lo dico
            return None
        righe = testo_di(percorso)
        if righe is not None:
            return righe
        if percorso.suffix.lower() in ZIP_DI_TESTO:
            # un documento che di solito si legge e questa volta no (rotto, cifrato, troppo grande): non passa
            # in silenzio, perché sarebbe il modo più semplice di portare dentro ciò che il controllo cerca
            self.rilievi.append(f"{nome_sicuro(f)} · documento che non si è potuto aprire: va guardato a mano prima di unire")
        else:
            self.non_letti.append(f)
        return None

    def guarda(self, f: str, solo: set[int] | None) -> None:
        if self._fuori_per_configurazione(f):
            return
        # il dato può stare nel nome: per un PDF, che non si legge, il nome è tutto ciò che c'è
        for tipo, valore in nel_nome(f):
            if not self.buono(valore):
                self.rilievi.append(f"{nome_sicuro(f)} · nel nome del file · {tipo} · {maschera(valore)}")
        percorso = Path(f) if Path(f).is_absolute() else self.repo / f
        righe = self._righe_del_file(f, percorso)
        if righe is None:
            return
        compresso = percorso.suffix.lower() in ZIP_DI_TESTO
        for n, riga in enumerate(righe, 1):
            if solo is not None and n not in solo:
                continue
            for tipo, valore in trova(riga):
                if not self.buono(valore):
                    dove = nome_sicuro(f) if compresso else f"{nome_sicuro(f)}:{n}"
                    self.rilievi.append(f"{dove} · {tipo} · {maschera(valore)}")

    def referto(self, quanti: int) -> int:
        for r in self.rilievi:
            print(f"TROVATO · {r}")
        if self.saltati:
            print(f"SALTATI per configurazione ({len(self.saltati)}): {', '.join(nome_sicuro(x) for x in self.saltati[:8])}")
        if self.non_letti:
            print(f"NON LETTI, non sono testo ({len(self.non_letti)}): {', '.join(nome_sicuro(x) for x in self.non_letti[:8])}"
                  f"{' …' if len(self.non_letti) > 8 else ''}: li guarda chi unisce")
        if self.spariti:
            print(f"NON HO GUARDATO · {len(self.spariti)} file che git nomina e sul disco non ci sono: "
                  f"{', '.join(nome_sicuro(x) for x in self.spariti[:8])}")
            return 2
        if self.rilievi:
            print(f"\nESITO: {len(self.rilievi)} da guardare. Se è un dato vero, toglilo; se è un esempio, usa un dominio di "
                  "esempio (example.org) o dati inventati; se si può pubblicare, scrivilo in .dati-personali.json («ammessi»).")
            return 1
        print(f"\nESITO: niente che abbia la forma di un dato personale in {quanti - len(self.non_letti) - len(self.saltati)} file. "
              "I nomi e le storie non hanno una forma: restano a chi unisce.")
        return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("file", nargs="*")
    ap.add_argument("--repo", default=".")
    ap.add_argument("--base")
    ap.add_argument("--config")
    a = ap.parse_args(argv)
    repo = Path(a.repo).resolve()
    try:
        giro = _Giro(repo, _configurazione(repo, a.base, a.config))
    except (ValueError, OSError, re.error, AttributeError, TypeError) as e:
        nome = Path(a.config).name if a.config else NOME_CONFIG
        print(f"NON HO GUARDATO · la configurazione {nome} non si legge: {e}")
        return 2
    da_guardare = _da_guardare(repo, a.file, a.base)
    if isinstance(da_guardare, str):
        print(f"NON HO GUARDATO · {da_guardare}")
        return 2
    for f, solo in sorted(da_guardare.items()):
        giro.guarda(f, solo)
    return giro.referto(len(da_guardare))


if __name__ == "__main__":
    sys.exit(main())
