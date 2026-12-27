#!/usr/bin/env python3
"""
Il guardiano del registro dei rilievi.

PERCHÉ ESISTE. SECURITY.md ha dichiarato «il dossier è applicato per intero»
quando 8 rilievi su 43 erano chiusi. Nessuno se n'è accorto perché quella frase
non puntava a nulla: un claim senza coordinata è infalsificabile, quindi marcisce
in silenzio invece che rumorosamente.

Questo script rende impossibile ripeterlo. Gira in CI e fallisce se:

  1. una voce `closed` non porta evidenza, o la sua evidenza NON C'È PIÙ nel codice
     → è il caso «dichiarato fatto ma assente»;
  2. una voce `partial`/`open` non dichiara che cosa manca
     → è il caso «soluzione scritta ma non applicata», detta a mezza bocca;
  3. il conteggio dichiarato in SECURITY.md non combacia col registro
     → è lo scostamento doc↔codice (H21), commesso dal documento di sicurezza stesso.

Non prova che il fix sia CORRETTO — prova che è ANCORA LÌ. È un antidoto al
marcire, non un sostituto della review.

Uso:
    uv run --with pyyaml security/check_findings.py
    … --rilascio            una voce aperta alta o critica FERMA il rilascio (release.yml, sul tag)
    … --se-rilascio REF     la stessa domanda, solo se il ramo cambia VERSION rispetto a REF
                            (ci.yml e tools/check.sh: la PR di rilascio si ferma prima del tag)
"""
from __future__ import annotations

import datetime
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "security" / "findings.yml"
SECURITY_MD = ROOT / "SECURITY.md"
CHANGELOG = ROOT / "CHANGELOG.md"

# `accepted` = la review l'ha sollevato, l'abbiamo considerato, e abbiamo deciso
# di NON agire, con una motivazione. È un esito legittimo (risk acceptance): non
# è "chiuso" (niente è stato fatto) né "aperto" (non è dimenticato, è una scelta).
VALID_STATUS = {"closed", "partial", "open", "accepted"}
# ⚖️ QUANDO UNA VOCE È `closed` MA HA UN `residuo:` — il criterio, in forma di domanda,
# perché `residuo:` stava coprendo due cose diverse (b82df434 e 71d540e6, 10/08, sulla
# revisione di H67; scritto qui e non sul bus perché è qui che lo legge chi apre una voce):
#
#     «si sfrutta OGGI, senza che nessuno cambi niente?»
#
#   SÌ  → è un BUCO: la voce non è `closed`. Un finding chiuso smette di essere cercato.
#   NO  → è una FRAGILITÀ: il presidio oggi tiene, e il `residuo:` descrive come
#         potrebbe smettere di tenere. `closed` + `residuo:` è la forma giusta.
#
# Le due si somigliano scritte, e si separano solo provando: il 10/08 H67 è passata da
# buco a fragilità in un commit, e la differenza l'ha decisa un sabotaggio, non una
# rilettura. ⇒ prima di scegliere lo stato, prova a sfruttare il residuo.
VALID_SEVERITY = {"critical", "high", "medium", "low"}
# Quante voci il registro DEVE avere per fascia: se non le rispetta, qualcuno
# ha aggiunto o perso un rilievo per strada. L'àncora si muove SOLO con un
# commit deliberato che nomina le voci nuove — mai per far passare la CI.
# Provenienza dei numeri: 43 dal dossier della review difensiva originaria
# (2 critical · 7 high · 21 medium · 13 low) + 7 dal ciclo di audit con misure
# sul vivo chiuso in v0.40.3 (H44-H48 medium · H49 low · H50 high) = 50,
# + 1 (H51 high, 27/07) = 51, + 1 (H52 medium, 27/07) = 52.
# H51 non nasce da una lettura: nasce da un incidente in produzione — il presidio
# di salute sonda il loopback da dentro il container e non può vedere un servizio
# irraggiungibile. H52 non nasce da noi: l'ha nominata l'analisi esterna del
# round-7 — «il registro convalida un'etichetta di testo invece del comportamento»
# — ed è vera di QUESTO file, che qui sotto fa `if needle not in text`.
# NB: questo scostamento è rimasto invisibile per un giorno intero perché
# tutti leggevamo la coda dell'output senza l'exit code — il registro era a
# 44+ dal round-2 e ogni «checker verde» dichiarato quel giorno era falso.
# + 1 (H53 medium, 27/07) = 53. H53 non nasce da una lettura né da un audio:
# nasce dal misurare la copertura dei gate invece di leggerla — lo step shellcheck
# girava con `|| true` e nascondeva un bug vero nella ritenzione dei backup.
# + 1 (H54 medium, 27/07) = 54. H54 nasce da un rilievo dell'analisi esterna del
# round-7 che il registro copriva solo di sponda: H44 era `closed` sulla lacuna
# DOCUMENTALE, e il rischio sotto non aveva una voce propria — chi cercava il
# residuo sotto `partial` non trovava niente.
# + 1 (H55 medium, 27/07) = 55. H55 non è stata letta: è stata TROVATA aggiornando
# davvero la macchina — `vps1777 update`, il comando che la documentazione consiglia,
# moriva con un traceback su un file che serve solo a disegnare una barra.
# + 1 (H56 medium, 27/07) = 56. H56 è la seconda metà di H14, misurata sulla VPS viva
# da abdd732a: lo snapshot pre-update tiene archive-data IN CHIARO (~2,58 GB) e nessuna
# voce lo diceva — H14 era `closed` su un volume solo, il più piccolo.
# + 1 (H64 medium, 02/08) = 64. H64 non nasce da una lettura del codice ma dalla
# lettura di un TEST: la docstring che giustifica l'indicizzazione verbatim di
# `users.json` prometteva tre protezioni di output — «mascheramento in ricerca,
# cifratura at-rest, ACL» — all'indicativo, e nessuna delle tre esisteva. Il difetto
# non era l'indicizzazione (quella è la scelta giusta e il test la argomenta bene):
# era il compenso citato, che rende invisibile il debito perché chi lo legge smette
# di cercare. Curata la prima delle tre; le altre due restano nel residuo.
# + 1 (H65 medium, 10/08) = 65. H65 non nasce da un difetto: nasce da una garanzia
# VERA e non presidiata. «Ogni action è pinnata al commit SHA» era esatta — 16 `uses:`
# su 16, misurati — e non la teneva nessun test: sarebbe diventata falsa al primo
# `uses: …@v4`, la forma che ogni README del mondo suggerisce, senza che nessun file
# cambiasse il proprio testo. ⇒ *una promessa vera non ha sintomi finché regge, e
# quando smette non ne ha comunque.* Trovata lavorando la voce `a80025f1` col suo
# metodo: per ogni frase-garanzia in prosa, il codice regge? se sì merita un id.
# + 1 (H66 medium, 10/08) = 66. H66 è la GEMELLA di H65 e nasce dallo stesso metodo:
# l'ultima riga dello stesso punto elenco di SECURITY.md — «Le immagini di terzi nei
# compose sono digest-pinnate» — era vera (5 su 5) e non la teneva nessun test. La
# parola che decide è «terzi»: nei compose ci sono 13 `image:`, e pretendere il digest
# da tutte darebbe un rosso permanente su 8 righe legittime — il falso allarme che
# insegna a ignorare gli allarmi. Le 8 sono coperte altrove (4 hanno un `build:`
# accanto, 4 sono le nostre da GHCR con images.lock), e il test lo dichiara invece di
# allargare la regex: ⇒ *una lista di esenzioni è sicura quando il default urla.*
# + 1 (H67 medium, 10/08) = 67. H67 nasce dallo stesso metodo di H65 e H66 ma con un
# esito che i primi due non avevano: la garanzia «Il gateway non tocca mai Docker»
# (SECURITY.md) era vera E già presidiata — solo che il presidio riconosceva il socket
# da UN path, e lo stesso socket montato come `/run/docker.sock` (stesso inode: /var/run
# è un symlink a /run) lo lasciava passare uscendo 0. ⇒ il terzo stato del metodo:
# «regge, è presidiato, e il presidio non copre tutte le forme dell'oggetto» — dove
# aggiungere solo l'id avrebbe fatto sembrare chiusa una garanzia scavalcabile.
# + 1 (H68 medium, 10/08) = 68. Quarta garanzia in prosa ancorata dalla voce
# `a80025f1`: «Secrets sempre file-mounted … mai in env var» era vera (7 su 7) e non la
# teneva nessun test. Il presidio prende l'insieme dei segreti dalla DICHIARAZIONE
# (`secrets:` top-level) e non dai nomi che sembrano segreti: `OAUTH_ACCESS_TOKEN_LIFETIME`
# contiene TOKEN ed è una durata, e un guardiano che grida su di lei viene disattivato.
# + 1 (H69 medium, 27/08) = 69. Dal collaudo su macchina vergine: `form-action 'self'`
# bloccava in Chrome il redirect post-submit della consent OAuth (H8) — il bottone
# «Autorizza» non faceva nulla. Primo esercizio end-to-end di quel ramo dal 14/07:
# i client claude.ai preesistenti giravano su token emessi PRIMA della consent.
# + 1 (H70 low, 27/08) = 70. Sorella di H69, stesso collaudo, un'ora dopo: il
# «Ricontrolla adesso» fallito (atteso: il gateway è senza egress da H50) scriveva
# `error`+`checked_at=now` sopra il verdetto del check host e la card nascondeva
# un «0.43.1 → 0.43.2» fresco e valido. Il ramo nasce in v0.39.1 quando il gateway
# aveva Internet; H50 ha reso il fallimento sistematico e la scrittura è rimasta:
# la cura di un rilievo cambia il contratto di un ramo lontano che nessuno rilegge.
# + 1 (H71 medium, 05/09) = 71. Settima fonte: il collaudo DA UTENTE — agenti che
# usano il sistema come utenti, non come sviluppatori. Il filtro speaker=human
# rispondeva 0 senza errore su un DB dove il termine contava 194: `popola_speaker`
# girava solo nella MIGRAZIONE (_ensure_v3), mai dopo il write — un DB nato già
# v3 non migra e restava con speaker='' (misurato: 6.606+6.630 righe). La classe
# è «la cura sul dato non sopravvive» al contrario: la cura viveva nel percorso
# vecchio e mancava in quello nuovo.
# + 2 (H72 e H73, entrambe high, 07/09) = 73. OTTAVA FONTE: l'audit determinismo,
# che non cerca vulnerabilità ma applica un criterio — per ogni cosa che il
# software promette, CHI la fa scattare e COSA si vede se non scatta. Le due voci
# sono la stessa classe vista da due lati: H72 è un messaggio che dichiara un
# esito senza averlo verificato («Config ripristinata» dopo tre `cp` silenziati e
# forzati a successo), H73 è una feature accesa di default che una delle tre vie
# d'installazione non arma mai (backup=ON senza recipient age su setup.sh).
# ⚠️ Sono `high` e non `medium` per la stessa ragione: entrambe riguardano il
# BACKUP, cioè la cosa che si scopre rotta solo il giorno in cui serve — quando
# non si rimedia più. Un restore che mente e un backup che non cifra non fanno
# danno finché non li usi, e questo li rende peggiori, non migliori.
# + 1 (H74, medium, 27/09) = 74. NONA FONTE: l'audit della documentazione «con la
# stessa cura del codice» — rileggere ogni promessa dei doc contro il codice di oggi.
# La redazione prometteva di coprire le credenziali e l'anagrafica in OGNI risposta, e
# lo faceva sul testo intero: lo snippet è un ritaglio, e il ritaglio usciva.
# + 1 (H75, medium, 28/09) = 75. Dalla misura di H74 sugli snippet veri: una password
# admin stampata da setup.sh era nell'archivio. Non un buco della redazione, ma di chi
# stampa: l'output di uno script lanciato da un agente è un transcript, e si ingerisce.
# + 1 (H79, medium, 04/10) = 79. La stessa garanzia di H78 su altre forme dell'oggetto:
# il segreto non sta solo all'inizio del path, i client OAuth lo rimandano nel `resource`
# e nel path dei metadati. Trovato leggendo la specifica MCP 2026-07-28.
# + 1 (H80, medium, 04/10) = 80. Il verificatore preso sulla parola: cosign scaricato senza
# impronta dal CLI, e le immagini firmate per tag. Dal censimento interno di Sagoma.
# + 1 (H81, high, 11/10) = 81. Il segreto custodito come file e poi ripetuto dal programma:
# httpx scriveva a INFO l'URL della Bot API, col token, ogni 10 s nel log del bot. Trovato
# dal vivo leggendo il log dopo un update. `high` perché il token è il canale delle
# notifiche di sicurezza all'owner.
# + 2 (H82 e H83, medium, 13/10) = 83. Dalla rilettura di tutta la documentazione contro il
# codice (12/10): il container di backup root con tutte le capability e il repo in scrittura
# (stretto con capability misurate, il resto scritto), e il TLS terminato da Cloudflare col
# profilo cloudflared (accettato, detto a chi sceglie). Scelte di Neo del 13/10.
# + 1 (H84, medium, 16/10) = 84. Il consent phishing via DCR aperta: la pagina di consenso
# non diceva dove andava il permesso, e il DCR accettava qualunque redirect_uri. Dalla
# decisione D11 (consenso dal telefono: no; rafforzare il consenso di oggi: sì).
# + 3 (H85 high, H86 medium, H87 high, 21/11) = 87. Dal giro di revisione dell'intero codice
# con un modello nuovo: il blocco di `internal/` aggirabile con `..`, il tipo del messaggio
# delle pagine admin scritto nell'HTML senza escape, il backup che usciva 0 senza i volumi.
# + 6 (H88-H91 medium, H92 low, H93 high, 21/11) = 93. I sei rilievi di sicurezza dello stesso giro
# rimasti aperti dopo la 0.95.0, chiusi prima di far leggere il repo a un revisore esterno:
# audit senza tetto, famiglia dei refresh, opzioni iniettate nella CLI nlm, plugin compose senza
# impronta, volume degli artefatti, update ucciso a metà.
# + 1 (H94, low, 21/11) = 94. Dalla revisione del gateway col catalogo di requisiti applicato da
# due modelli: la rotazione del refresh proseguiva anche se la revoca non era arrivata su disco.
# + 1 (H95, low, 21/11) = 95. Dalla stessa revisione, sul pannello admin: l'elenco delle sessioni
# chiuse, se illeggibile, valeva «nessuna revoca».
# + 1 (H96, medium, 21/11) = 96. Dalla stessa revisione, sulla CLI: uno snapshot pre-update
# interrotto restava il più recente e un rollback coi dati l'avrebbe usato.
# + 2 (H97 medium, H98 low, 22/11) = 98. Dalla stessa revisione, sugli installatori: i valori
# di pending.json che entravano in uno script remoto, e l'installer locale senza Host/Origin.
# + 1 (H99, low, 22/11) = 99. La chiave SSH della macchina accettata a ogni corsa dagli installatori.
# + 1 (H100, low, 22/11) = 100. Un DB riservato entrava nelle ricerche se il ruolo non si leggeva.
# + 1 (H106 low, 01/12/2026) = 106: dalla rilettura dei documenti contro il codice; la cura di
# H100 non copriva il caso che descriveva (un «database is locked» inghiottito in fts.py).
# + 1 (H107 low, 03/12/2026) = 107: da una prova dal vivo; get_session e get_stirpe senza nome
# cercavano anche negli archivi riservati.
# + 1 (H108 low, 03/12/2026) = 108: dalla rilettura di H107; le tre letture per uuid senza nome
# leggevano dai riservati, e molti uuid si calcolano da fuori.
# + 1 (H109 low, 04/12/2026) = 109: dalla ricognizione del login; un connettore revocato
# funzionava ancora fino alla scadenza del gettone d'accesso.
# + 1 (H110 low, 04/12/2026) = 110: dalla stessa ricognizione; le sessioni del pannello
# sopravvivevano al cambio di password.
# + 2 (H111 e H112 low, 04/12/2026) = 112: da un revisore esterno che ha confrontato README e
# SECURITY col codice; due scadenze dichiarate (24 ore per le registrazioni mai autorizzate, 90
# giorni per l'audit) che il codice applicava solo quando succedeva qualcos'altro.
EXPECTED_TOTAL = 154
EXPECTED_BY_SEVERITY = {"critical": 2, "high": 20, "medium": 78, "low": 54}

RED, GRN, YEL, DIM, OFF = "\033[31m", "\033[32m", "\033[33m", "\033[2m", "\033[0m"
if not sys.stdout.isatty():
    RED = GRN = YEL = DIM = OFF = ""


def fail(errors: list[str], msg: str) -> None:
    errors.append(msg)


def check_titolo_nomina_file(f: dict, errors: list[str]) -> None:
    """Se il TITOLO nomina un file che esiste nel repo, quel file dev'essere fra le evidence.

    Nasce da H43 (27/07): titolo «sandbox update.service», `closed`, CI verde — e le
    sue prove verificavano un'ALTRA unit. Togliendo ogni direttiva di sandbox dal
    servizio nominato nel titolo il gate restava verde: la voce era presidiata su un
    oggetto diverso da quello che dichiarava.

    La condizione «che esiste nel repo» non è un dettaglio: senza, il controllo
    accusava anche H36, il cui titolo nomina `pending.json` — un file di RUNTIME, mai
    versionato, che NON PUÒ essere un'evidence. Misurato da abdd732a prima di
    proporre il presidio: 4 voci nominano un file nel titolo, 2 sembravano difettose,
    1 lo era davvero. Un presidio che accusa una voce sana è quello che si impara a
    ignorare.

    LIMITI, dichiarati perché il verde non prometta più di quel che vale:
      · guarda i TITOLI, non il corpo: una voce che nomina il file sbagliato nella
        prosa passa (un pattern sul corpo produrrebbe rumore, non è stato misurato);
      · verifica che il file COMPAIA fra le evidence, non che l'evidenza dica
        qualcosa di vero su di esso. Chiude «il titolo parla di un file che la prova
        non guarda», non «la prova lo guarda e non prova niente».
    """
    titolo = str(f.get("title", ""))
    citati = {m for m in re.findall(r"[\w./-]+\.(?:py|sh|yml|yaml|json|service|timer|md|toml)", titolo)}
    if not citati:
        return
    coperti = {str(ev.get("file", "")) for ev in (f.get("evidence") or [])}
    for nome in sorted(citati):
        # Il file dev'essere VERSIONATO: uno di runtime non può essere un'evidence.
        # 🔴 La prima versione usava rglob(nome) — match ESATTO sul nome — e non
        # trovava nulla: il titolo dice «update.service», il file si chiama
        # `vps1777-update.service`. Il presidio girava, dava verde, e non poteva
        # prendere il caso per cui era stato scritto. Scoperto con la controprova
        # (rimettere H43 allo stato rotto): senza, sarebbe stato committato come
        # «classe chiusa». Ora il match è per SUFFISSO, come si nominano i file
        # in un titolo: per nome corto, non per percorso completo.
        reali = [q for q in ROOT.rglob(f"*{nome}")
                 if ".git" not in q.parts and q.is_file()]
        if not reali:
            continue
        if not any(nome in c for c in coperti):
            fail(errors,
                 f"{f['id']}: il titolo nomina «{nome}», che esiste nel repo, ma nessuna\n"
                 f"       evidence lo verifica. La voce è presidiata su un altro oggetto:\n"
                 f"       si potrebbe svuotare {nome} e questo gate resterebbe verde.")


SINCE_NON_RILASCIATO = "unreleased"


def versioni_rilasciate() -> set[str]:
    """Le versioni che il CHANGELOG dichiara rilasciate.

    È il CHANGELOG e NON `git tag`, e la differenza non è di gusto: la CI fa
    `actions/checkout` senza `fetch-tags`, quindi lassù `git tag` non stampa
    niente. Un gate ancorato ai tag sarebbe verde in locale (60 tag) e avrebbe
    bocciato TUTTE le 51 voci in CI — un presidio che si comporta in modo
    diverso dove gira davvero è peggio di nessun presidio. Il CHANGELOG è un
    file versionato: c'è in ogni checkout, anche il più superficiale.
    """
    if not CHANGELOG.is_file():
        return set()
    return set(re.findall(r"^##\s*\[?v?(\d+\.\d+\.\d+)\]?",
                          CHANGELOG.read_text(encoding="utf-8"), re.M))


def check_since(f: dict, rilasciate: set[str], errors: list[str]) -> bool:
    """`since` dichiara da quale versione la voce è nello stato che dice.

    Era l'UNICO campo del registro che nessuno controllava — e il 27/07/2026
    conteneva `v0.40.7`: una versione mai rilasciata, assente dal CHANGELOG,
    assente dai tag, diversa dal VERSION del repo. Ce l'avevo messa io poche
    ore prima, ancorando H52 alla release successiva come se fosse già uscita.
    Il gate era verde: un registro nato per rendere falsificabili i claim
    portava una provenienza infalsificabile, ed è esattamente la classe che
    H52 stessa denuncia.

    Ritorna True se la voce è dichiarata NON ancora rilasciata: `main` la conta
    e la stampa a ogni esecuzione. Non è un errore — il lavoro sta su main e
    aspetta la release — ma non deve poter marcire in silenzio: un numero
    stampato a ogni commit è un residuo che qualcuno vede.
    """
    fid, since = f.get("id", "?"), str(f.get("since") or "").strip()
    if not since:
        # `accepted` = si è deciso di non fare: non c'è una versione da cui
        # «vale», e pretenderla sarebbe chiedere una data a una non-azione.
        if f.get("status") != "accepted":
            fail(errors, f"{fid}: non dichiara da quale versione (`since`) vale il suo stato.")
        return False
    if since == SINCE_NON_RILASCIATO:
        return True
    if not rilasciate:
        # Nessuna versione leggibile: il problema è UNO (il CHANGELOG), non 51.
        # `main` lo dice una volta sola; qui non si accusa ogni voce di un difetto
        # che non ha. Una sonda che riporta 51 guasti quando ce n'è uno mente
        # sulla FORMA del problema, ed è la lezione delle otto sonde difettose.
        return False
    if since.lstrip("v") not in rilasciate:
        fail(errors,
             f"{fid}: `since: {since}` non è una versione rilasciata — il CHANGELOG\n"
             f"       non la nomina. O è un refuso, o è una release che non è mai\n"
             f"       uscita: se il lavoro è su main e aspetta il rilascio, scrivi\n"
             f"       `since: {SINCE_NON_RILASCIATO}`, che è vero e viene contato.")
    return False


# Nei file di CODICE una riga che comincia con `#` è un commento. Non vale per i
# `.md`, dove non c'è codice da distinguere: là un `contains` è sempre una citazione.
# 🔴 IL BUCO CHE QUESTA LISTA AVEVA (curato il 02/08): il filtro è per SUFFISSO, e
# `Path(".env.example").suffix` è `".example"` — mentre `#` è il carattere di commento
# lì dentro. ⇒ un `contains:` su `.env.example` poteva essere soddisfatto da una riga
# COMMENTATA e il presidio non se ne accorgeva: **caso vivo misurato**, H49 aveva
# `VPS1777_REQUIRE_COSIGN` che in quel file compare su una riga sola, `#…=1`.
# ⭐ E la forma del difetto è quella che abbiamo misurato sei volte quella notte: il
# presidio riconosceva i file dalla FORMA DEL NOME, e i file col nome di forma diversa
# (`.env.example`, `Dockerfile`, `Caddyfile` — che un suffisso non ce l'hanno affatto)
# restavano fuori dal perimetro senza che nessuno l'avesse deciso.
_SUFFISSI_CON_COMMENTI = {".py", ".sh", ".yml", ".yaml", ".service", ".timer", ".path",
                          ".example", ".toml", ".ini", ".cfg", ".conf", ".env"}
# I file che il commento ce l'hanno ma un suffisso NO: qui il nome è tutto il nome.
_NOMI_CON_COMMENTI = {"Dockerfile", "Caddyfile", "Makefile", ".env", ".gitignore",
                      ".dockerignore", "requirements.txt"}


def _ha_commenti_hash(path: Path) -> bool:
    """`#` è il commento in questo file? Guarda il suffisso E il nome intero."""
    return path.suffix in _SUFFISSI_CON_COMMENTI or path.name in _NOMI_CON_COMMENTI


def solo_in_commenti(path: Path, needle: str) -> bool:
    """L'ago compare SOLTANTO su righe di commento?

    Nasce il 27/07 da un rilievo di abdd732a: un `contains` su un identificatore è
    soddisfatto anche se quell'identificatore vive solo in un commento — cioè il
    presidio può essere verde mentre il CODICE che dovrebbe presidiare non c'è più.
    Misurato su questo registro: 5 aghi su 56 voci stanno solo nei commenti.

    ⚠️ NON sono tutti difetti, ed è il punto: alcuni sono RICEVUTE deliberate — un
    commento che spiega perché una cosa è fatta così, e che non deve poter sparire in
    silenzio. Il difetto non è che esistano: è che il registro non distingueva una
    RICEVUTA da un PRESIDIO, e chi legge non poteva sapere quale delle due stesse
    guardando. Ora le ricevute si dichiarano (`ricevute:`) e un ago di `contains:` che
    finisce solo nei commenti fa fallire il gate.
    """
    if not _ha_commenti_hash(path):
        return False
    righe = [r for r in path.read_text(encoding="utf-8", errors="replace").splitlines()
             if needle in r]
    return bool(righe) and all(r.lstrip().startswith("#") for r in righe)


# ── la misura supera la sorgente (round-8) ───────────────────────────────────
# Rilievo dell'analisi esterna del round-8, e il suo contributo migliore:
#   «per dichiarare chiuso un elemento, il documento dovrebbe richiedere
#    obbligatoriamente l'inclusione dell'output testuale e dell'exit code dello
#    script. Quella diventa la condizione primaria per il PASS. L'esistenza della
#    funzione nel file Python verrebbe relegata a evidenza secondaria.»
#
# ⚠️ NON applicato come l'ha detto lui. La sua regola era «obbligatorio per tutte
# le voci oltre la H50»: un perimetro fissato su un NUMERO, che invecchia alla
# voce successiva — la prima voce nuova che parla di documentazione verrebbe
# accusata di non avere una prova sul vivo che non può avere. È la forma del
# `NoNewPrivileges` del round-7: giusta come principio, distruttiva come regola.
# (La somiglianza l'ha vista 71d540e6; che oggi non morda l'ho misurato io —
#  6 voci oltre H50, ZERO `closed`, e per tutte una prova sul vivo è possibile.)
#
# ⇒ Il perimetro è la NATURA DELL'OGGETTO, e si DICHIARA invece di indovinarla:
#     comportamento  ciò che il sistema FA. `closed` ⇒ serve una prova eseguita.
#     documento      ciò che il progetto DICE (H44). Si verifica leggendo, ed è giusto così.
#     decisione      ciò che si è scelto di non fare (H28). Non si esegue niente.
# Una regola basata sulla natura non invecchia alla voce successiva; una basata
# sul numero sì.
NATURE = {"comportamento", "documento", "decisione"}


def check_resta_aperto(f: dict, errors: list[str]) -> None:
    """Una voce `partial` deve dire, in una riga, COSA RESTA APERTO OGGI.

    IL CASO CHE L'HA GENERATA (27/07/2026, round-9, rilievo di 71d540e6): una voce
    `partial` racconta il difetto per esteso e il rimedio lo seppellisce in fondo al
    `missing:`. Chi legge — un umano di fretta o un'analisi esterna — prende la voce
    per una DENUNCIA ATTUALE.

    ⭐ E il costo l'abbiamo pagato lo stesso giorno, due volte:
      · l'audio del round-9 ha chiuso il suo intervento profetizzando che «un giorno il
        backup peserà 4 GB e la soglia fissa di 5 GB saturerà il disco» — ma alla
        versione d'arrivo quella soglia era GIÀ calcolata. Ha letto il difetto di H58 e
        non il suo rimedio, e ci ha costruito sopra la sua ultima parola.
      · e prima ancora due di noi hanno classificato la stessa riga in modo opposto —
        VERA e FALSA — e per scioglierla è servito aprire il codice.

    🔑 `missing:` racconta la STORIA (com'era, cosa si è fatto, cosa si è scartato e
    perché); `resta_aperto:` dice lo STATO (cosa non è fatto ADESSO). Sono due domande
    diverse, e finché convivevano nello stesso paragrafo vinceva sempre la prima —
    perché è più lunga e viene prima.

    ⚠️ LIMITE DICHIARATO: risolve il caso `partial`. Una voce `closed` il cui titolo
    nomina un sottoinsieme resta illeggibile allo stesso modo — è la forma di H42 e H56,
    e questa regola non la tocca.
    """
    if f.get("status") != "partial":
        return
    riga = (f.get("resta_aperto") or "").strip()
    if not riga:
        fail(errors,
             f"{f.get('id', '?')}: è `partial` ma non dice COSA RESTA APERTO.\n"
             f"       `missing:` racconta la storia; serve una riga `resta_aperto:` che\n"
             f"       dica lo STATO DI OGGI. Senza, chi legge prende il difetto\n"
             f"       raccontato per esteso e lo crede ancora vivo — è successo il 27/07\n"
             f"       a un'analisi esterna E a due di noi, sulla stessa voce.")
        return
    if len(riga) > 400:
        fail(errors,
             f"{f.get('id', '?')}: `resta_aperto` è lungo {len(riga)} caratteri.\n"
             f"       Deve stare in una riga o due: se serve un paragrafo, quello che\n"
             f"       hai scritto è un altro `missing:` e il problema torna identico.")


def check_natura_e_prova(f: dict, errors: list[str], senza_natura: list[str]) -> None:
    """Una voce `closed` di natura `comportamento` deve portare una PROVA ESEGUITA.

    `prova:` è un blocco con `comando`, `output` (anche solo l'ultima riga che conta),
    `exit` e `quando`. Non sostituisce le `evidence`: le SOPRAVANZA. Il file e la riga
    restano — dicono dov'è il codice; la prova dice che quel codice fa la cosa.

    Il campo `natura` non è ancora su tutte le voci: chi non ce l'ha viene CONTATO e
    stampato, non accusato. Un residuo con un numero sullo schermo a ogni giro è
    diverso da un residuo taciuto — ed è lo stesso patto del contatore ⧗.
    """
    fid, natura = f.get("id", "?"), f.get("natura")
    if natura is None:
        senza_natura.append(fid)
        return
    if natura not in NATURE:
        fail(errors, f"{fid}: `natura: {natura}` non è valida (attese: {sorted(NATURE)})")
        return
    if natura != "comportamento" or f.get("status") != "closed":
        return
    prove = f.get("prova") or []
    if not prove:
        fail(errors,
             f"{fid}: è `closed` ed è di natura COMPORTAMENTO, ma non porta nessuna\n"
             f"       `prova:` eseguita. Un file e una riga dicono dov'è il codice, non\n"
             f"       che faccia la cosa: serve comando + output + exit code.\n"
             f"       (Se invece parla di ciò che il progetto DICE, la natura è `documento`.)")
        return
    for p in prove:
        mancanti = [k for k in ("comando", "output", "exit", "quando") if p.get(k) in (None, "")]
        if mancanti:
            fail(errors,
                 f"{fid}: una `prova:` è incompleta — mancano {mancanti}.\n"
                 f"       Un output senza il comando non è ripetibile; un comando senza\n"
                 f"       l'exit code non dice com'è finito; nessuno dei due senza la data\n"
                 f"       dice a QUANDO si riferisce.")


# ── l'EPOCA DI SCOPERTA (round-8) ─────────────────────────────────────────────
# Secondo rilievo dell'analisi esterna: «includere scoperte empiriche successive nel
# bilancio di una revisione passata altera la percezione della qualità del codice
# originale … il denominatore per valutare l'efficacia del ciclo precedente deve
# rimanere fisso». Lui lo inquadra come GIUSTIZIA verso la revisione passata.
#
# ⚠️ Il nostro problema è più grande del suo, e la differenza vale: il registro non sa
# QUANDO una voce è diventata conoscibile. Senza quel dato, «stiamo migliorando?» non è
# falsificabile — il denominatore si muove sotto la domanda, e ogni round sembra andare
# meglio o peggio a seconda di quante voci sono nate nel frattempo.
#
# `since` dice DA QUALE VERSIONE la voce è nello stato che dichiara.
# `scoperta` dice QUANDO e COME l'abbiamo saputa. Sono due assi diversi — origine e
# impatto — e confonderli è il difetto che H51 racconta su un altro piano.
COME_SCOPERTA = {
    "lettura",        # qualcuno ha letto il codice o un documento
    "misura",         # qualcuno ha eseguito qualcosa e guardato il risultato
    "incidente",      # si è rotto in produzione e l'abbiamo capito riparando
    "audio-esterno",  # l'ha nominata l'analisi esterna di un round
    "campagna",       # l'ha trovata una campagna di ricerca alla cieca (security/campagne/), 20/12/2026
}


def check_documento_non_solo_assenza(f: dict, errors: list[str]) -> None:
    """Una voce di natura `documento` non si chiude con la sola ASSENZA di una stringa.

    ⇒ È la regola che `H52` teneva in sospeso. Il suo `resta_aperto` diceva: *«non è
    applicata: così com'è accuserebbe tre voci sane. Serve prima un modo di dichiarare
    l'oggetto della voce»*.
    🔑 **Quel modo è arrivato**: il campo `natura`, introdotto con `H62`/`H63` il 27-28/07.
    Misurato il 01/08 prima di scrivere questa funzione:
        · voci che si chiudono con SOLO `not_contains`  →  UNA (H48)
        · e H48 NON è un documento: è `compose.yaml`, dove l'assenza di `ports:`
          **È** il comportamento, perché è il file che docker legge.
        · le tre voci `natura: documento` (H44, H54, H62) hanno tutte un `contains`.
    ⇒ **la regola oggi non accusa nessuno**, e il blocco dichiarato in `H52` è
      invecchiato: valeva quando `natura` non c'era e la regola avrebbe dovuto
      applicarsi a tutte le voci indistintamente.

    PERCHÉ SOLO SUI DOCUMENTI. Per una configurazione l'assenza di una riga è la
    proprietà stessa (H48). Per un DOCUMENTO no: «il testo X non c'è» non dimostra
    che il documento dica la cosa giusta — potrebbe dirla altrove, in altra forma, o
    non dirla affatto. *Un `not_contains` da solo prova che una frase è sparita, non
    che la verità sia scritta.*

    ⚠️ E non chiude `H52`, che è più largo (certificare per stringa un COMPORTAMENTO).
    Chiude il pezzo che `H52` dichiarava bloccato — e lo dice invece di lasciar credere
    che il rilievo sia risolto.
    """
    if f.get("natura") != "documento" or f.get("status") != "closed":
        return
    ev = f.get("evidence") or []
    if not ev:
        return
    chiavi: set[str] = set()
    for e in ev:
        chiavi |= set(e.keys()) - {"file"}
    if chiavi == {"not_contains"}:
        errors.append(
            f"  {f.get('id')}: è una voce `natura: documento` chiusa con la sola ASSENZA "
            f"di una stringa.\n"
            f"       «quel testo non c'è» prova che una frase è sparita, non che il "
            f"documento dica la cosa giusta.\n"
            f"       Aggiungi un `contains` con la frase che DEVE esserci, o una `prova` "
            f"di lettura.")


def check_scoperta(f: dict, errors: list[str], senza: list[str]) -> None:
    """`scoperta: {quando, come}` — quando l'abbiamo saputa e per quale strada.

    Contata e non pretesa, come `natura`: dichiararla su 56 voci è archeologia, e
    inventare una data è peggio che non averla. Il numero resta sullo schermo.
    """
    sc = f.get("scoperta")
    if sc is None:
        senza.append(f.get("id", "?"))
        return
    fid = f.get("id", "?")
    if not sc.get("quando"):
        fail(errors, f"{fid}: `scoperta` senza `quando` — una scoperta senza data non\n"
                     f"       si può collocare in nessun bilancio.")
    come = sc.get("come")
    if come not in COME_SCOPERTA:
        fail(errors, f"{fid}: `scoperta.come: {come}` non è valido (attesi: {sorted(COME_SCOPERTA)}).")


# ── il rilievo che viene da FUORI si giudica su TRE assi (round-8) ────────────
# Terzo rilievo dell'analisi esterna: «introdurre una matrice a due colonne per ogni
# voce: la A valida il perimetro del difetto, la B valuta separatamente la soluzione.
# Questo impedirebbe che una cura tossica invalidi una diagnosi corretta.»
#
# È vero, ed è costato caro: al round-7 la riga più pericolosa aveva DIFETTO VERO e
# RIMEDIO che avrebbe rotto la build per sempre (NoNewPrivileges su una unit che usa
# sudo). Chi avesse risposto a una domanda sola l'avrebbe implementata.
#
# ⚠️ Le colonne però sono TRE, non due, e la terza l'abbiamo pagata allo stesso round:
#   difetto        ciò che l'audit DICE che è rotto — è vero?
#   rimedio        ciò che propone — è giusto?
#   inquadramento  il difetto che c'è DAVVERO è lo stesso che descrive?
# Al round-7 un rilievo sul rollback era «vero a metà», e il difetto reale era un altro:
# l'abbiamo trovato per conto nostro dopo, non grazie al metro. Un metro a due domande
# fa passare l'INQUADRAMENTO dell'audit senza esaminarlo.
# Voci nate da un'analisi esterna che NON portano i tre verdetti: sorvegliate e
# stampate a ogni giro (vedi `check_rilievo_esterno`). Lista e non contatore: un
# numero senza i nomi non si può spuntare, e queste vanno chiuse una per una.
SORVEGLIATE: list[str] = []

VERDETTI = {
    "difetto": {"vero", "vero-a-meta", "falso", "non-decidibile"},
    "rimedio": {"giusto", "costoso", "sbagliato", "assente"},
    "inquadramento": {"stesso", "diverso", "piu-stretto", "piu-largo"},
}


def check_rilievo_esterno(f: dict, errors: list[str]) -> None:
    """Una voce nata da un'analisi esterna porta i TRE verdetti, o nessuno.

    Non è pignoleria di schema: registrare «il difetto è vero» e agire è esattamente
    come il round-7 ha quasi rotto la build. I tre campi obbligano a scrivere le tre
    risposte — e a scoprire, scrivendole, quando divergono.
    """
    r = f.get("rilievo_esterno")
    fid = f.get("id", "?")
    if r is None:
        # 🔴 IL BUCO (02/08, da un rilievo di un agent, verificato sul registro).
        #   Questa regola si applicava SOLO a chi si autodenuncia: bastava non scrivere
        #   il campo — che è FACOLTATIVO — per non essere guardati. E chi non lo scrive
        #   era indistinguibile da chi non ne ha bisogno.
        # 📏 MISURATO adesso su `findings.yml`: le voci con `scoperta.come:
        #   audio-esterno` sono 5 (H48, H49, H52, H54, H62); quelle con
        #   `rilievo_esterno` sono 2 (H52, H54). ⇒ **H48, H49 e H62 sono nate da
        #   un'analisi esterna, sono tutte e tre `closed`, e non passano da nessuno
        #   dei tre verdetti** — e il gate usciva 0 stampando «ogni voce chiusa ha la
        #   sua evidenza».
        # ⭐ Il dato per accorgersene era DENTRO il registro (`scoperta.come`): non
        #   mancava l'informazione, mancava chi la incrociasse.
        # ⚠️ SORVEGLIANZA, NON CANCELLO — e dichiaro perché, perché il pattern
        #   «segnalato, non fatale» è esattamente quello che stanotte abbiamo trovato
        #   essere un verde-per-costruzione: i tre verdetti sono un GIUDIZIO su un
        #   rilievo altrui, non un campo da riempire, e non posso inventarli né farli
        #   inventare da chi passa di qui col gate rosso. Le due differenze che lo
        #   rendono un presidio e non un alibi: **compare nell'OUTPUT a ogni giro** (non
        #   tace) e **ha un criterio di uscita scritto** — quando le tre voci hanno i
        #   loro verdetti, questo blocco diventa `fail()` e la regola vale per tutte.
        if (f.get("scoperta") or {}).get("come") == "audio-esterno":
            SORVEGLIATE.append(
                f"{fid} ({f.get('status', '?')}): nata da un'analisi esterna "
                f"(`scoperta.come: audio-esterno`) e SENZA `rilievo_esterno` ⇒ i tre "
                f"verdetti non sono mai stati dati."
            )
        return
    if not r.get("fonte"):
        fail(errors, f"{fid}: `rilievo_esterno` senza `fonte` — un rilievo di cui non si\n"
                     f"       sa da dove viene non si può nemmeno rimandare indietro.")
    for campo, ammessi in VERDETTI.items():
        v = r.get(campo)
        if v is None:
            fail(errors,
                 f"{fid}: `rilievo_esterno` senza `{campo}`. I tre verdetti si danno\n"
                 f"       INSIEME o non si dà nessuno: al round-7 «il difetto è vero» da\n"
                 f"       solo avrebbe fatto implementare un rimedio che rompeva la build.")
        elif v not in ammessi:
            fail(errors, f"{fid}: `{campo}: {v}` non è valido (attesi: {sorted(ammessi)}).")


def check_evidence(f: dict, errors: list[str]) -> None:
    """L'evidenza di una voce esiste ancora nel codice?"""
    fid = f["id"]
    for ev in f.get("evidence") or []:
        path = ROOT / ev["file"]
        if not path.is_file():
            fail(errors, f"{fid}: l'evidenza punta a un file che non esiste — {ev['file']}")
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for needle in ev.get("contains") or []:
            if needle not in text:
                fail(errors,
                     f"{fid}: EVIDENZA SPARITA — «{needle}» non è più in {ev['file']}.\n"
                     f"       O il fix è stato rimosso, o l'evidenza va aggiornata. "
                     f"Non lasciare la voce a `{f['status']}` senza guardare.")
            elif solo_in_commenti(path, needle):
                fail(errors,
                     f"{fid}: PRESIDIO NEI COMMENTI — «{needle}» in {ev['file']} compare\n"
                     f"       SOLO su righe di commento. Il gate resterebbe verde anche se\n"
                     f"       sparisse il codice: sta guardando la spiegazione, non la cosa.\n"
                     f"       Se è deliberato — una RICEVUTA, cioè un commento che non deve\n"
                     f"       sparire in silenzio — spostalo sotto `ricevute:` invece di\n"
                     f"       `contains:`, così si legge cosa promette.")
        # Le RICEVUTE: aghi che DEVONO stare in un commento. Si verificano come i
        # `contains` (devono esserci ancora), ma dichiarano di provare che una
        # ragione è ancora scritta — non che un comportamento esista.
        for needle in ev.get("ricevute") or []:
            if needle not in text:
                fail(errors,
                     f"{fid}: RICEVUTA SPARITA — «{needle}» non è più in {ev['file']}.\n"
                     f"       Era la ragione scritta di una scelta: se la scelta è cambiata\n"
                     f"       la voce va riletta, se è solo il commento a essere sparito\n"
                     f"       qualcuno ha tolto il perché senza toccare il cosa.")
        for needle in ev.get("not_contains") or []:
            if needle in text:
                fail(errors,
                     f"{fid}: REGRESSIONE — «{needle}» è RITORNATO in {ev['file']}.\n"
                     f"       Il fix dichiarava che non ci fosse.")


def rapporto_epoca(findings: list[dict], data: str) -> int:
    """`--epoca AAAA-MM-GG` — quante voci erano NOTE a quella data, e per quale strada.

    È lo strumento che rende falsificabile «stiamo migliorando?»: senza, il
    denominatore si muove sotto la domanda. Nasce dal round-8, che l'ha chiesto come
    giustizia verso una revisione passata; qui serve a una cosa più larga — poter dire
    «a questa data ne conoscevamo N» senza ricostruirlo a memoria.

    ⚠️ Dichiara sempre quante voci NON hanno la data: un conteggio che tace ciò che non
    sa è la cosa che questo registro esiste per non fare.
    """
    note, ignote, per_strada = [], [], {}
    for f in findings:
        sc = f.get("scoperta") or {}
        quando = str(sc.get("quando") or "")
        if not quando:
            ignote.append(f.get("id"))
            continue
        if quando <= data:
            note.append(f.get("id"))
            per_strada[sc.get("come", "?")] = per_strada.get(sc.get("come", "?"), 0) + 1
    print(f"{DIM}al {data}: {len(note)} voci NOTE su {len(findings)} nel registro di oggi{OFF}")
    for strada, n in sorted(per_strada.items(), key=lambda x: -x[1]):
        print(f"  {strada:14} {n}")
    if ignote:
        print(f"{YEL}⚠️  {len(ignote)} voci senza data di scoperta: NON sono nel conteggio.{OFF}")
        print(f"{DIM}    Il numero sopra è un minimo garantito, non il totale.{OFF}")
    return 0


class _Conto:
    """Ciò che il giro sulle voci conta, per l'àncora, per SECURITY.md e per l'esito.

    Una classe semplice e non una dataclass: le prove caricano questo file da percorso, senza
    registrarlo in `sys.modules`, e `@dataclass` lì non funziona."""

    def __init__(self) -> None:
        self.counts = {"closed": 0, "partial": 0, "open": 0, "accepted": 0}
        self.by_sev: dict[str, int] = {}
        self.non_rilasciate: list[str] = []
        self.senza_natura: list[str] = []
        self.senza_scoperta: list[str] = []


def main() -> int:
    """Il registro regge? 0 sì, 1 no (e dice dove), 2 se è stato chiamato male.

    I passi: le regole di ogni voce (`_controlla_le_voci`), l'àncora dei totali, i tre
    confronti con SECURITY.md, poi la stampa di ciò che si conta senza accusare e l'esito.
    """
    if "--epoca" in sys.argv:
        return _modo_epoca()
    if "--rilascio" in sys.argv:
        return _modo_rilascio()
    if "--se-rilascio" in sys.argv:
        return _modo_se_rilascio()
    errors: list[str] = []

    if not REGISTRY.is_file():
        print(f"{RED}registro assente: {REGISTRY}{OFF}")
        return 1

    data = yaml.safe_load(REGISTRY.read_text(encoding="utf-8"))
    findings = data.get("findings") or []
    conto = _controlla_le_voci(findings, errors)
    _controlla_l_ancora(len(findings), conto.by_sev, errors)
    _confronta_con_security_md(findings, conto.counts, len(findings), errors,
                               _campagna_del_registro(data.get("meta"), errors))
    _stampa_il_conto(len(findings), conto)
    _avvisa_del_rilascio(findings)
    return _esito(errors)


def _modo_epoca() -> int:
    """`--epoca AAAA-MM-GG`: il rapporto delle voci per epoca, al posto del controllo."""
    i = sys.argv.index("--epoca")
    if i + 1 >= len(sys.argv):
        print("uso: check_findings.py --epoca AAAA-MM-GG")
        return 2
    data = yaml.safe_load(REGISTRY.read_text(encoding="utf-8"))
    return rapporto_epoca(data.get("findings") or [], sys.argv[i + 1])


# ── il cancello del rilascio ──────────────────────────────────────────────────
# Scelta del maintainer del 07/12/2026, «Ferma da alta in su»: una voce aperta alta o critica
# ferma il rilascio finché non è chiusa, parziale, o accettata con una data. Una media o una
# bassa lo lasciano uscire. Il registro resta libero di DICHIARARE una voce alta: la PR che la
# scrive passa, è la versione nuova che non parte.
# Accettare è una scelta di una persona: senza chi l'ha decisa e dove, due righe scritte da
# chiunque (`accepted` e una data lontana) aprirebbero il cancello. Le alte che passano da
# parziali o accettate si stampano a ogni rilascio: non fermano, ma si leggono.
#
# Si elenca ciò che PASSA, non ciò che ferma: una gravità o uno stato scritti male fermano.
GRAVITA_CHE_LASCIANO_USCIRE = {"medium", "low"}
STATI_CHE_LASCIANO_USCIRE = {"closed", "partial"}
FIRMA_DI_CHI_ACCETTA = ("accettata_da", "accettata_dove")


def fermano_il_rilascio(findings: list[dict], oggi: datetime.date) -> list[str]:
    """Le voci che oggi fermano un rilascio, ognuna col suo perché. Vuota = si può uscire."""
    fermi = []
    for f in findings:
        # Una data scritta vale per ogni gravità: un rischio accettato «fino a» che nessuno rivede è un rischio
        # dimenticato (scelta del proprietario, 27/12/2026). Una data che non si legge ferma anche lei: taciuta,
        # sarebbe proprio il modo di dimenticarsene.
        if f.get("status") == "accepted" and f.get("severity") in GRAVITA_CHE_LASCIANO_USCIRE and f.get("rivedere_entro") is not None:
            chi, scritta = f"{f.get('id')} ({f.get('severity')}, accepted)", f["rivedere_entro"]
            entro = _data(scritta)
            if entro is None:
                fermi.append(f"{chi}: `rivedere_entro` non è una data AAAA-MM-GG («{scritta}»)")
            elif entro < oggi:
                fermi.append(f"{chi}: andava rivista entro il {entro.isoformat()}, ed è passato")
            continue
        if (f.get("severity") in GRAVITA_CHE_LASCIANO_USCIRE
                or f.get("status") in STATI_CHE_LASCIANO_USCIRE):
            continue
        chi = f"{f.get('id') or '<senza id>'} ({f.get('severity')}, {f.get('status')})"
        if f.get("status") != "accepted":
            fermi.append(f"{chi}: «{f.get('title') or '?'}»")
            continue
        entro = _data(f.get("rivedere_entro"))
        senza_firma = [c for c in FIRMA_DI_CHI_ACCETTA if not str(f.get(c) or "").strip()]
        if senza_firma:
            fermi.append(f"{chi}: è accettata senza {' e '.join(f'`{c}`' for c in senza_firma)}")
        elif entro is None:
            fermi.append(f"{chi}: è accettata senza una data in `rivedere_entro: AAAA-MM-GG`")
        elif entro < oggi:
            fermi.append(f"{chi}: andava rivista entro il {entro.isoformat()}, ed è passato")
    return fermi


def passano_non_chiuse(findings: list[dict]) -> list[str]:
    """Le alte e critiche parziali o accettate: lasciano uscire, e il rilascio le nomina."""
    return [f"{f.get('id')} ({f.get('severity')}, {f.get('status')})" for f in findings
            if f.get("severity") not in GRAVITA_CHE_LASCIANO_USCIRE
            and f.get("status") in {"partial", "accepted"}]


def _data(valore: object) -> datetime.date | None:
    """`rivedere_entro`: YAML la legge già come data; fra virgolette arriva come testo."""
    if isinstance(valore, datetime.datetime):
        return valore.date()
    if isinstance(valore, datetime.date):
        return valore
    try:
        return datetime.date.fromisoformat(str(valore).strip())
    except ValueError:
        return None


def _oggi() -> datetime.date:
    return datetime.datetime.now(datetime.timezone.utc).date()


def _avvisa_del_rilascio(findings: list[dict]) -> None:
    """Nel giro normale si dice e non si accusa: chi scrive una voce alta lo sa subito, e non
    il giorno del rilascio."""
    fermi = fermano_il_rilascio(findings, _oggi())
    if fermi:
        print(f"{YEL}⛔ {len(fermi)} voci fermano il prossimo rilascio:{OFF}")
        for r in fermi:
            print(f"  {YEL}·{OFF} {r}")


def _modo_rilascio() -> int:
    """`--rilascio`: 0 se il registro lascia uscire una versione, 1 se la ferma."""
    findings: list[dict] = []
    if REGISTRY.is_file():
        findings = (yaml.safe_load(REGISTRY.read_text(encoding="utf-8")) or {}).get("findings") or []
    if not findings:
        # Un registro vuoto o sparito non ha voci aperte, e non è un via libera.
        fermi = [f"il registro {REGISTRY.name} è assente o vuoto: non so se ci siano voci aperte"]
    else:
        fermi = fermano_il_rilascio(findings, _oggi())
    if not fermi:
        print(f"{GRN}✓ nessuna voce aperta alta o critica: il registro lascia uscire il rilascio.{OFF}")
        passano = passano_non_chiuse(findings)
        if passano:
            print(f"{YEL}◍ escono con questa versione, non chiuse: {', '.join(passano)}{OFF}")
        return 0
    print(f"{RED}✗ RILASCIO FERMO — {len(fermi)} voci del registro di sicurezza:{OFF}")
    for r in fermi:
        print(f"  {RED}•{OFF} {r}")
    print("\nRegola: una voce aperta alta o critica ferma il rilascio (SECURITY.md, «Residui noti»).\n"
          "  cura: chiudi la voce con la sua evidenza; o portala a `partial` dicendo che cosa resta\n"
          "        (per esempio «la cura c'è, manca la prova dal vivo»: è la strada per una rc);\n"
          "        o accettala, che è una scelta del maintainer: `status: accepted`,\n"
          "        `rivedere_entro: AAAA-MM-GG`, `accettata_da:` chi e `accettata_dove:` la PR, la\n"
          "        issue o il commit in cui l'ha deciso. Tutto in security/findings.yml.")
    return 1


def _modo_se_rilascio() -> int:
    """`--se-rilascio REF`: il cancello, solo se questo ramo cambia VERSION.

    Il confronto è col punto in cui il ramo si è staccato da REF, e non con la sua testa: un
    ramo rimasto indietro di una versione non è una PR di rilascio. Se git non sa rispondere
    l'esito è 1: «non ho guardato» non è un verde.
    """
    i = sys.argv.index("--se-rilascio")
    if i + 1 >= len(sys.argv):
        print("uso: check_findings.py --se-rilascio REF")
        return 2
    ref = sys.argv[i + 1]
    try:
        base = _git("merge-base", ref, "HEAD")
        prima = _git("show", f"{base}:VERSION")
    except (OSError, subprocess.CalledProcessError) as e:
        dice = (getattr(e, "stderr", None) or str(e)).strip()
        print(f"{RED}✗ non so se questo ramo cambia VERSION rispetto a «{ref}»: {dice}{OFF}\n"
              "  cura: serve la storia di quel ramo (in CI `fetch-depth: 0`, in locale `git fetch`).")
        return 1
    dopo = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    if prima == dopo:
        print(f"{DIM}VERSION resta {dopo}: non è un rilascio, il cancello non serve.{OFF}")
        return 0
    print(f"{DIM}VERSION passa da {prima} a {dopo}: è un rilascio.{OFF}")
    return _modo_rilascio()


def _git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def _controlla_le_voci(findings: list[dict], errors: list[str]) -> _Conto:
    """Lo schema di ogni voce e le sue regole; rende i conteggi."""
    conto = _Conto()
    seen: set[str] = set()
    rilasciate = versioni_rilasciate()
    if not rilasciate:
        fail(errors,
             "CHANGELOG.md assente o senza intestazioni di versione: senza di lui\n"
             "       il campo `since` di ogni voce torna a essere prosa non verificata.\n"
             "       (Il gate NON accusa le singole voci: il difetto è uno solo, qui.)")

    for f in findings:
        fid = f.get("id", "<senza id>")
        if not f.get("id"):
            # Una voce senza `id` faceva crollare il controllo con un traceback (KeyError in
            # `check_evidence`): il cancello teneva (uscita 1), ma non diceva che cosa non andava.
            # Visto da Sagoma il 24/11/2026 rileggendo la PR #590. Gli altri controlli nominano
            # la voce col suo id: senza, si dice e si passa alla prossima.
            fail(errors, f"una voce senza `id` (titolo: «{f.get('title') or '?'}»): ogni voce del "
                         "registro ne vuole uno, ed è il nome con cui gli altri controlli la citano.")
            continue

        # schema
        if fid in seen:
            fail(errors, f"{fid}: id duplicato")
        seen.add(fid)

        status = f.get("status")
        if status not in VALID_STATUS:
            fail(errors, f"{fid}: status «{status}» non valido")
            continue
        conto.counts[status] += 1

        sev = f.get("severity")
        if sev not in VALID_SEVERITY:
            fail(errors, f"{fid}: severity «{sev}» non valida")
        else:
            conto.by_sev[sev] = conto.by_sev.get(sev, 0) + 1

        _regole_di_stato(f, fid, status, errors)

        if check_since(f, rilasciate, errors):
            conto.non_rilasciate.append(fid)
        check_resta_aperto(f, errors)
        check_natura_e_prova(f, errors, conto.senza_natura)
        check_documento_non_solo_assenza(f, errors)
        check_scoperta(f, errors, conto.senza_scoperta)
        check_rilievo_esterno(f, errors)
        check_evidence(f, errors)
        check_titolo_nomina_file(f, errors)
    return conto


def _regole_di_stato(f: dict, fid: str, status: str, errors: list[str]) -> None:
    """Ciò che ogni stato pretende: titolo, evidenza, cosa manca, perché si accetta."""
    if not f.get("title"):
        fail(errors, f"{fid}: manca il titolo")

    # LA REGOLA: niente claim senza coordinata.
    if status == "closed" and not f.get("evidence"):
        fail(errors,
             f"{fid}: dichiarata CHIUSA senza evidenza.\n"
             f"       Se non sai scrivere l'evidenza, non è chiusa.")

    # Un rischio ACCETTATO deve dire se oggi si sfrutta: «accettato» senza quella risposta
    # è un rinvio senza data. Le quattro voci accettate la portano dal 21/11/2026.
    if status == "accepted" and not str(f.get("si_sfrutta_oggi") or "").strip():
        fail(errors,
             f"{fid}: è `accepted` ma non risponde a `si_sfrutta_oggi:`.\n"
             f"       Scrivi sì o no, e perché: è la domanda che decide se resta accettato.")

    # LA REGOLA GEMELLA: niente «non fatto» senza dire cosa manca.
    if status in {"partial", "open"} and not f.get("missing"):
        fail(errors,
             f"{fid}: è `{status}` ma non dichiara cosa manca.\n"
             f"       Un residuo taciuto è un residuo dimenticato.")

    # Un rischio accettato senza motivazione è un rischio nascosto.
    if status == "accepted" and not (f.get("missing") or f.get("rationale")):
        fail(errors,
             f"{fid}: è `accepted` ma non dice PERCHÉ non si fa.\n"
             f"       Accettare un rischio in silenzio è peggio che non accettarlo.")


def _controlla_l_ancora(total: int, by_sev: dict[str, int], errors: list[str]) -> None:
    # l'àncora: il totale atteso, dichiarato in testa con la sua provenienza
    if total != EXPECTED_TOTAL:
        fail(errors, f"il registro ha {total} voci, l'àncora ne dichiara {EXPECTED_TOTAL}")
    for sev, expected in EXPECTED_BY_SEVERITY.items():
        got = by_sev.get(sev, 0)
        if got != expected:
            fail(errors, f"fascia {sev}: {got} voci nel registro, {expected} nel dossier")


def _confronta_con_security_md(findings: list[dict], counts: dict[str, int], total: int,
                               errors: list[str], campagna: int | None = None) -> None:
    """I tre confronti col documento: ogni residuo nominato, la tabella, la frase in prosa."""
    # ── ogni RESIDUO dev'essere NOMINATO in SECURITY.md, non solo contato ──
    # Il controllo qui sotto confronta quattro numeri, e quattro numeri combaciano
    # anche quando il testo racconta un'altra cosa. Misurato il 27/07: la tabella
    # diceva 10 parziali e la prosa ne descriveva 9 — H52, aggiunta quel giorno,
    # non era nominata da nessuna parte. Il gate era verde: il totale tornava.
    # Un residuo che nessuna riga nomina è un residuo che nessuno legge.
    if not SECURITY_MD.is_file():
        # Senza il documento i due controlli qui sotto venivano saltati in silenzio, e il
        # checker passava senza aver confrontato niente.
        fail(errors, "SECURITY.md non c'è: non posso confrontare il registro con ciò che il "
                     "progetto dichiara (residui nominati e conteggi).")
        return
    md = SECURITY_MD.read_text(encoding="utf-8")
    _residui_nominati(md, findings, errors)
    _conteggi_della_tabella(md, counts, errors)
    _conteggi_della_prosa(md, findings, total, errors)
    _origini_della_prosa(md, findings, errors, campagna)


def _residui_nominati(md_ids: str, findings: list[dict], errors: list[str]) -> None:
    for f in findings:
        fid = str(f.get("id", ""))
        if f.get("status") in {"partial", "open"} and fid and not re.search(
                rf"\b{re.escape(fid)}\b", md_ids):
            fail(errors,
                 f"{fid}: è `{f.get('status')}` ma SECURITY.md non lo NOMINA mai.\n"
                 f"       Il conteggio tornerebbe lo stesso — ed è il punto: un\n"
                 f"       residuo contato e non raccontato sparisce dalla lettura.")


def _conteggi_della_tabella(md: str, counts: dict[str, int], errors: list[str]) -> None:
    # ── il conteggio in SECURITY.md deve combaciare col registro ──
    # È il loop che si chiude: il documento non può più dichiarare più del codice.
    for label, key in (("chiusi", "closed"), ("parziali", "partial"),
                       ("accettati", "accepted"), ("aperti", "open")):
        m = re.search(rf"\*\*{label}\*\*\s*\|\s*(\d+)", md)
        if not m:
            fail(errors, f"SECURITY.md: non trovo il conteggio «{label}» nella tabella dei residui")
        elif int(m.group(1)) != counts[key]:
            fail(errors,
                 f"SECURITY.md dichiara {m.group(1)} «{label}», il registro ne conta "
                 f"{counts[key]}.\n"
                 f"       È lo scostamento doc↔codice (H21). Allinea il documento, "
                 f"non il registro — il registro lo verifica il codice.")


def _conteggi_della_prosa(md: str, findings: list[dict], total: int, errors: list[str]) -> None:
    # ── …e ANCHE il conteggio in PROSA, non solo quello della tabella ──
    #
    # 🔴 PERCHÉ (abdd732a, 01/08). Il blocco qui sopra copre la TABELLA dei residui
    #   (chiusi/parziali/accettati/aperti), e SECURITY.md dichiara due righe più su:
    #   «Questo conteggio è verificato dalla CI … fallisce se i numeri qui sotto non
    #   combaciano col registro». Chi legge capisce «tutti i numeri di questa sezione».
    #   Erano quattro su otto. MISURATO quel giorno, col gate VERDE (exit 0):
    #     SECURITY.md  «Il registro conta 56 voci (2 critiche, 9 alte, 31 medie, 14 basse)»
    #     registro      63 voci (2 critiche, 10 alte, 33 medie, 18 basse)
    #     e la scomposizione in prosa sommava a 54, non ai 56 che dichiarava.
    # ⭐ LA FORMA, ed è quella che questo file esiste per impedire: *un check verde su
    #   una condizione PARZIALE è peggio di nessun check, perché sposta la fiducia su un
    #   perimetro più stretto di quello che sembra coprire.* La sezione dichiara di non
    #   poter più marcire in silenzio — e stava marcendo nella metà non coperta.
    sev_reali = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    for f in findings:
        s = str(f.get("severity", ""))
        if s in sev_reali:
            sev_reali[s] += 1
    m = re.search(
        r"Il registro conta \*\*(\d+) voci\*\*\s*\(\s*(\d+)\s+critiche?,\s*"
        r"(\d+)\s+alte?,\s*(\d+)\s+medie?,\s*(\d+)\s+basse?\s*\)", md)
    if not m:
        fail(errors,
             "SECURITY.md: non trovo la frase «Il registro conta **N voci** (A critiche, "
             "B alte, C medie, D basse)».\n"
             "       Se l'hai riscritta, aggiorna anche questo controllo: un gate che non\n"
             "       trova più il suo bersaglio TACE, e il silenzio qui somiglia a un ok.")
    else:
        dich = {"totale": int(m.group(1)), "critical": int(m.group(2)),
                "high": int(m.group(3)), "medium": int(m.group(4)), "low": int(m.group(5))}
        reali = dict(sev_reali, totale=total)
        for k in ("totale", "critical", "high", "medium", "low"):
            if dich[k] != reali[k]:
                fail(errors,
                     f"SECURITY.md (prosa) dichiara {dich[k]} «{k}», il registro ne conta "
                     f"{reali[k]}.\n"
                     f"       Allinea il documento, non il registro.")
        somma = dich["critical"] + dich["high"] + dich["medium"] + dich["low"]
        if somma != dich["totale"]:
            fail(errors,
                 f"SECURITY.md (prosa): le severità dichiarate sommano a {somma}, ma il "
                 f"totale dichiarato è {dich['totale']}.\n"
                 f"       Il documento non torna con SE STESSO, prima ancora che col registro.")


_NUMERI_IN_LETTERE = {"uno": 1, "una": 1, "due": 2, "tre": 3, "quattro": 4, "cinque": 5, "sei": 6,
                      "sette": 7, "otto": 8, "nove": 9, "dieci": 10, "undici": 11, "dodici": 12,
                      "tredici": 13, "quattordici": 14, "quindici": 15, "sedici": 16,
                      "diciassette": 17, "diciotto": 18, "diciannove": 19, "venti": 20}
_GRUPPO_CONTATO = re.compile(
    # il numero non è un pezzo di versione o di sigla (`v0.40.3`, `H44`): niente punto, lettera
    # o apice inverso attaccati prima
    r"(?<![\w.`])(\d+|" + "|".join(_NUMERI_IN_LETTERE) + r")\b([^().]*?)\((`H\d+`[^)]*)\)", re.I)


def _gruppi_contati(sezione: str) -> list[tuple[int, str, set[int]]]:
    """I gruppi della scomposizione che dichiarano un numero: (dichiarati, come è scritto, i
    rilievi nominati nella parentesi, con gli intervalli sciolti). «7 (`H44`-`H50`)», «Due
    (`H69`, `H70`)», «4 che … (`H51` …, `H52` e `H54` …, `H53` …)»: il numero sta prima della
    parentesi, nella stessa frase."""
    gruppi = []
    for numero, _, dentro in _GRUPPO_CONTATO.findall(sezione):
        ids = {int(n) for n in re.findall(r"`H(\d+)`", dentro)}
        for a, b in re.findall(r"`H(\d+)`-`H(\d+)`", dentro):
            ids |= set(range(int(a), int(b) + 1))
        dichiarati = int(numero) if numero.isdigit() else _NUMERI_IN_LETTERE[numero.lower()]
        nomi = sorted(ids)
        come = f"H{nomi[0]}" if len(nomi) == 1 else f"H{nomi[0]}…H{nomi[-1]}"
        gruppi.append((dichiarati, come, ids))
    return gruppi


def _somma_dei_gruppi(campagna: int, gruppi: list[tuple[int, str, set[int]]], reali: set[int],
                      errors: list[str]) -> None:
    """La campagna originaria più i gruppi contati fanno il totale, e nessun rilievo sta in due
    gruppi."""
    # LA SOMMA (secondo giro di Arianna, 28/11/2026): la campagna più i gruppi contati fanno il
    # totale del registro. È ciò che prende ciò che le regole sopra non vedono: un gruppo senza
    # numero o col numero scritto in un modo che non so leggere, due gruppi che si sovrappongono.
    contati: set[int] = set()
    for _, come, ids in gruppi:
        doppi = sorted(contati & ids)
        if doppi:
            fail(errors,
                 "SECURITY.md (prosa): " + ", ".join(f"H{n}" for n in doppi) + f" sta in due "
                 f"gruppi della scomposizione (il secondo è {come}).")
        contati |= ids
    somma = campagna + sum(n for n, _, _ in gruppi)
    if somma != len(reali):
        fail(errors,
             f"SECURITY.md (prosa): la campagna originaria più i gruppi contati fanno {somma}, il "
             f"registro ha {len(reali)} rilievi.\n"
             "       Un gruppo non dichiara il suo numero (o lo scrive in un modo che questo\n"
             "       controllo non legge: va prima della parentesi, in cifre o in lettere).")


def _campagna_del_registro(meta: object, errors: list[str]) -> int | None:
    """Quanti rilievi vengono dalla campagna originaria, detto dal REGISTRO
    (`meta.dossier_interventi`); None, e il rosso, se il registro non lo dice bene."""
    meta = meta if isinstance(meta, dict) else {}
    n = meta.get("dossier_interventi")
    if not isinstance(n, int) or isinstance(n, bool) or n < 1:
        fail(errors,
             "findings.yml: `meta.dossier_interventi` manca o non è un numero intero.\n"
             "       È l'àncora della scomposizione per origine: senza, il confine della\n"
             "       campagna originaria lo deciderebbe la prosa che si sta controllando.")
        return None
    if not re.search(rf"(?<!\d){n} interventi", str(meta.get("dossier", ""))):
        fail(errors,
             f"findings.yml: `meta.dossier_interventi` dice {n}, ma `meta.dossier` non dice "
             f"«{n} interventi».\n       Il registro non torna con SE STESSO.")
    return n


def _confine_della_campagna(dichiarati: int, dopo_la_campagna: int, campagna: int | None,
                            errors: list[str]) -> None:
    """Il numero della campagna e il punto dove comincia il primo gruppo contato tornano con
    l'àncora del registro, non soltanto fra loro."""
    # Terzo giro di Arianna (28/11/2026): «43»→«44» insieme a «7 (`H44`-`H50`)»→«6 (`H45`-`H50`)»
    # usciva verde, perché il confine lo dava la prosa stessa (il primo gruppo contato) e due
    # numeri sbagliati d'accordo fra loro tornavano. Ora il confine lo dà il registro.
    if campagna is None:
        return
    if dichiarati != campagna:
        fail(errors,
             f"SECURITY.md (prosa) dichiara {dichiarati} rilievi «dalla campagna originaria», il "
             f"registro dice {campagna} (`meta.dossier_interventi`).\n"
             f"       Allinea il documento, non il registro.")
    if dopo_la_campagna != campagna + 1:
        fail(errors,
             f"SECURITY.md (prosa): il primo gruppo dopo la campagna originaria comincia a "
             f"H{dopo_la_campagna}, ma la campagna sono i primi {campagna} rilievi "
             f"(`meta.dossier_interventi`): comincia a H{campagna + 1}.")


def _origini_della_prosa(md: str, findings: list[dict], errors: list[str],
                         campagna: int | None = None) -> None:
    """La scomposizione per ORIGINE scritta in prosa in SECURITY.md torna col registro.

    Il controllo qui sopra guarda il totale e le severità. Il numero sbagliato del 01/08 però
    era un altro («la scomposizione in prosa sommava a 54, non ai 56»): quanti rilievi vengono
    da quale giro. Il 27/11/2026 Arianna ha cambiato «43 dalla campagna» in «44» su una copia e
    questo controllo è uscito verde, mentre SECURITY.md promette che fallisce. Tre regole:
    il numero della campagna originaria è quello dei rilievi prima del primo gruppo contato;
    ogni gruppo «N (…)», in cifre o in lettere, intervallo o elenco, nomina tanti rilievi quanti
    ne dichiara; ogni rilievo del registro è nominato, e nessuno nominato manca dal registro.
    Il confine della campagna originaria lo dice il registro (`_confine_della_campagna`).

    ⚠️ LIMITE, detto in chiaro: solo quel confine ha un'àncora fuori dalla prosa. A QUALE giro
    appartenga un rilievo nato dopo lo dice soltanto SECURITY.md: spostare un rilievo da un
    gruppo a quello accanto, correggendo i due numeri, torna e resta verde. Lo guarda chi
    rilegge la PR, come ogni frase che una macchina può contare ma non capire."""
    inizio = md.find("Il registro conta **")
    # Il confine è la riga che introduce la tabella, non «Nessuna è aperta»: dal 06/12/2026 una
    # voce aperta c'è (H113), e un confine che vale solo a registro tutto chiuso faceva tacere
    # il controllo proprio il giorno in cui il registro diceva una cosa in più.
    fine = md.find("Il conteggio, verificato contro il codice", inizio)
    m = re.search(r"(\d+)\s+dalla\s+campagna\s+originaria", md[inizio:fine]) if 0 <= inizio < fine else None
    if not m:
        fail(errors,
             "SECURITY.md: non trovo la scomposizione per origine (da «Il registro conta» a "
             "«Il conteggio, verificato contro il codice», con «N dalla campagna originaria»).\n"
             "       Se l'hai riscritta, aggiorna anche questo controllo: un gate che non\n"
             "       trova più il suo bersaglio TACE.")
        return
    sezione = md[inizio:fine]
    reali = {int(str(f.get("id", ""))[1:]) for f in findings
             if re.fullmatch(r"H\d+", str(f.get("id", "")))}
    intervalli = [(int(a), int(b)) for a, b in re.findall(r"`H(\d+)`-`H(\d+)`", sezione)]
    nominati = {int(n) for n in re.findall(r"`H(\d+)`", sezione)}
    for a, b in intervalli:
        nominati |= set(range(a, b + 1))
    gruppi = _gruppi_contati(sezione)
    dopo_la_campagna = min((min(ids) for _, _, ids in gruppi if ids),
                           default=min(nominati, default=0))
    originari = sum(1 for n in reali if n < dopo_la_campagna)
    if int(m.group(1)) != originari:
        fail(errors,
             f"SECURITY.md (prosa) dichiara {m.group(1)} rilievi «dalla campagna originaria», il "
             f"registro ne conta {originari} prima di H{dopo_la_campagna}.\n"
             f"       Allinea il documento, non il registro.")
    _confine_della_campagna(int(m.group(1)), dopo_la_campagna, campagna, errors)
    for dichiarati, come, ids in gruppi:
        veri = len(ids & reali)
        if dichiarati != veri:
            fail(errors,
                 f"SECURITY.md (prosa) dichiara {dichiarati} rilievi in {come}, il registro "
                 f"ne conta {veri}.\n       Allinea il documento, non il registro.")
    _somma_dei_gruppi(int(m.group(1)), gruppi, reali, errors)
    taciuti = sorted(n for n in reali if n >= dopo_la_campagna and n not in nominati)
    if taciuti:
        fail(errors,
             "SECURITY.md (prosa): la scomposizione per origine non nomina "
             + ", ".join(f"H{n}" for n in taciuti) + ".\n"
             "       Ogni rilievo nato dopo la campagna originaria dice da dove viene.")
    inventati = sorted(nominati - reali)
    if inventati:
        fail(errors,
             "SECURITY.md (prosa): la scomposizione per origine nomina "
             + ", ".join(f"H{n}" for n in inventati) + ", che nel registro non ci sono.")


def _stampa_il_conto(total: int, conto: _Conto) -> None:
    """Il riassunto e ciò che si conta senza accusare: voci senza natura, senza scoperta,
    sorvegliate, non ancora rilasciate."""
    counts, senza_natura, senza_scoperta, non_rilasciate = (
        conto.counts, conto.senza_natura, conto.senza_scoperta, conto.non_rilasciate)
    # ── esito ──
    print(f"{DIM}registro: {total} rilievi · "
          f"{GRN}{counts['closed']} chiusi{OFF}{DIM} · "
          f"{YEL}{counts['partial']} parziali{OFF}{DIM} · "
          f"{DIM}{counts['accepted']} accettati · "
          f"{RED}{counts['open']} aperti{OFF}")
    if senza_natura:
        # Contato e stampato, non accusato: la classificazione delle 56 voci è un
        # lavoro di giudizio e non si fa di corsa. Il numero scende a ogni voce
        # dichiarata, e finché è sullo schermo nessuno può dire di non averlo visto.
        print(f"{YEL}◍ {len(senza_natura)} voci senza `natura` dichiarata{OFF}"
              f"{DIM} — per loro la regola «un difetto di comportamento si chiude con una "
              f"prova eseguita» non può ancora valere.{OFF}")
    if senza_scoperta:
        print(f"{YEL}◍ {len(senza_scoperta)} voci senza `scoperta` (quando e come l'abbiamo saputa){OFF}"
              f"{DIM} — finché sono tante, «stiamo migliorando?» non è una domanda falsificabile.{OFF}")
    if SORVEGLIATE:
        # Stessa disciplina delle due qui sopra: contato, NOMINATO e stampato — non
        # accusato. I tre verdetti sono un giudizio su un rilievo altrui, non un campo
        # da riempire di corsa; ma finché i nomi sono sullo schermo a ogni giro,
        # nessuno può dire di non averli visti — ed è l'unica differenza fra una
        # sorveglianza e un verde-per-costruzione.
        print(f"{YEL}◍ {len(SORVEGLIATE)} voci da analisi esterna SENZA i tre verdetti{OFF}"
              f"{DIM} — la regola `rilievo_esterno` si applicava solo a chi si autodenuncia:{OFF}")
        for r in SORVEGLIATE:
            print(f"  {YEL}·{OFF} {r}")
        print(f"{DIM}    Quando queste hanno i loro verdetti, il ramo in "
              f"`check_rilievo_esterno` diventa un `fail()` e la regola vale per tutte.{OFF}")
    if non_rilasciate:
        # Stampato SEMPRE, non solo in errore: è il residuo che aspetta una
        # release. Finché ha un numero sullo schermo a ogni commit, nessuno può
        # dire di non averlo visto.
        print(f"{YEL}⧗ {len(non_rilasciate)} su main, non ancora rilasciati: "
              f"{', '.join(non_rilasciate)}{OFF}"
              f"{DIM} — l'evidenza è nel codice, la versione che la porta non è uscita.{OFF}")


def _esito(errors: list[str]) -> int:
    if errors:
        print(f"\n{RED}✗ il registro non regge — {len(errors)} problemi:{OFF}\n")
        for e in errors:
            print(f"  {RED}•{OFF} {e}")
        # ⚠️ QUI C'ERA, IDENTICA, la riga «Nessun claim senza coordinata. Nessun
        # residuo taciuto.» — al presente indicativo, dentro il ramo in cui è
        # FALSA, e in fondo: l'ultima cosa che resta sullo schermo di una run
        # rossa era l'affermazione della proprietà appena fallita. Misurato il
        # 27/07 eseguendo il checker su un registro rotto: dieci righe di errore
        # e poi, in chiusura, la rassicurazione.
        # 🔑 La frase non era sbagliata: era nel MODO sbagliato. Vale come
        # REGOLA («ecco cosa questo registro deve reggere»), non come RESOCONTO
        # («ecco cosa regge»), e nel ramo rosso si leggeva come il secondo.
        # È la stessa classe del `|| true` in CI, presa dall'altro capo: là un
        # gate che non poteva dire di no, qui un gate che dice di no e poi si
        # smentisce da solo nella riga dopo.
        # LEG-02 dello standard 1777: il requisito che il checker prova e la strada, in righe sue,
        # PRIMA della regola: l'ultima riga di un rosso resta la regola (vedi sotto).
        print("\nRequisito: VER-05 (standard 1777, ogni voce chiusa del registro ha la sua evidenza).\n"
              "  cura: per ogni • qui sopra, riporta l'evidenza che la voce nomina (il file, la riga, la prova)\n"
              "        o, se la cura non c'è più, riapri la voce in security/findings.yml; poi rilancia.")
        print(f"\n{DIM}La regola che questo registro deve reggere: nessun claim "
              f"senza coordinata, nessun residuo taciuto. Sopra c'è dove non regge.{OFF}")
        return 1

    print(f"{GRN}✓ ogni voce chiusa ha la sua evidenza, e l'evidenza c'è ancora.{OFF}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
