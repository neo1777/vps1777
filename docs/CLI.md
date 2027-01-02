# La CLI `vps1777` — tutti i comandi

> Questa pagina è la guida con gli esempi; l'aiuto sintetico è `vps1777 help`
> (o `--help`), e `vps1777 help <comando>` mostra le opzioni di un comando.
> **Un test tiene questa pagina allineata al codice** (`tools/tests/test_cli_doc.py`):
> un comando nuovo senza la sua sezione qui fa fallire la CI.

Dove si lancia: **sull'host della VPS**, come utente operatore (mai da root nudo:
se sei root, `sudo -u <operatore> vps1777 …`). Le parole del glossario:
[GLOSSARIO.md](GLOSSARIO.md).

Un'opzione vale per tutti i comandi e va **prima** del comando: `--home CARTELLA`, la
radice del repo sulla VPS. Senza, la CLI usa `$VPS1777_HOME`, poi `/home/vps1777/vps1777`,
poi la cartella corrente: la prima che contiene `compose.yaml`.

```bash
vps1777 --home /srv/vps1777 status
```

## vps1777 help

L'aiuto, per esteso o per singolo comando. Riusa il parser vero: quello che
stampa è per costruzione ciò che il codice accetta.

```bash
vps1777 help              # elenco dei comandi
vps1777 help memoria      # opzioni e sotto-comandi di `memoria`
```

## vps1777 check

Controlla se esiste una release più nuova di quella installata (chiede a GitHub). È il
comando del timer giornaliero `vps1777-check-update.timer`, e **non è di sola lettura**:
prima di chiedere a GitHub fa anche la manutenzione e le sorveglianze che stanno sul suo
giro.

- **Pota gli snapshot pre-update** (`var/snapshot/pre-update/`): restano l'ultimo di ciascuna
  delle versioni n e n-1, più il più recente in assoluto e, sempre, quello della versione
  in esecuzione — il suo punto di ritorno ([BACKUP-RESTORE.md](BACKUP-RESTORE.md)).
- **Otto sorveglianze**, con l'esito nel log: la raggiungibilità del servizio da
  fuori (la porta sull'host, poi l'indirizzo pubblico — il Funnel o `PUBLIC_BASE`;
  l'esito va anche in `onboarding/raggiungibilita.json`,
  letto da `/admin/setup`), la **copertura** dei backup (giorni distinti, avvisa se scende
  sotto il massimo già raggiunto, contato fino ai 7 giorni promessi) l'**età** dell'ultimo backup archivio (avvisa oltre i
  14 giorni; se l'archivio non esiste ancora, tace), l'**età** dell'ultimo backup core
  (avvisa oltre i 2 giorni: un notturno fermo non pota più, quindi la copertura da sola non
  lo vede), lo **spazio libero** sul disco dei backup (avvisa sotto il 10%), l'**esito
  dell'ultimo giro** del backup notturno (il cron lo scrive in `backups/ultimo-esito`: `0` è
  riuscito; senza file tace), la **copia fuori macchina** (`backups/.ultima-copia-fuori`,
  lasciata da `tools/backup-pull.sh`: avvisa oltre i 3 giorni, o se ci sono backup e nessuna
  copia risulta mai uscita) e, solo con la feature `portainer` dichiarata, se **Portainer
  risponde** (`tools/portainer-vivo.sh`, dall'host: «non ho potuto guardare» va nel log e non
  arma niente). Le notifiche partono alla transizione, una volta, e di nuovo quando la cosa
  rientra.
- **Scrive lo stato**: `onboarding/update_status.json` (la card admin e la Mini App lo
  leggono) e `last_check` in `var/state.json`. Per questo si mette in fila con l'update
  sul lock `var/update.lock`: se un update è in corso lo aspetta (al più 30 minuti, poi
  gira lo stesso e lo dice), e mentre gira un update che arriva aspetta lui.
- **Scrive la salute** (dalla 0.74.0): `onboarding/salute.json`, letto da `/admin/salute`.
  Una riga per voce, con stato (`ok`, `attenzione`, `guasto`, `non_misurato`) e la data
  della misura: raggiungibilità, backup notturno, backup archivio, copertura e disco (l'esito
  dell'ultimo giro, la copia fuori macchina e Portainer non hanno ancora una riga qui), la sessione Google (l'ultima sonda di nb1777) e la
  memoria di ogni container (dal cgroup: memoria propria da `memory.stat`, picco da
  `memory.peak`, OOM kill da `memory.events`, e il tetto se c'è). Dalla 0.74.1
  «attenzione» lo dicono la memoria propria oltre il 90% del tetto o un OOM kill, non il
  picco: il picco comprende la cache dei file, che il kernel libera da sé. La pagina segna «vecchia» una riga misurata più di
  30 ore prima, qualunque stato dica: un timer fermo non deve lasciare un verde.

Con GitHub irraggiungibile esce comunque 0: l'errore finisce in `update_status.json`,
non in una notifica.

```bash
vps1777 check             # stampa: installata vs ultima release
vps1777 check --notify    # in più: messaggio Telegram all'owner se c'è una nuova
```

`--notify` manda su Telegram la release nuova (una volta per versione) e i **cambi di
stato** delle sorveglianze — la caduta e il ritorno, non lo stato ogni giorno. Senza
`--notify` le sorveglianze girano lo stesso e scrivono solo nel log.

## vps1777 update

Aggiorna alla release più recente (o a una versione esplicita): download del
bundle **firmato** (verifica sha256 e cosign), controllo dei segreti che la release
pretende, backup e snapshot dei volumi, pull delle immagini per digest, riavvio,
health-gate — e rollback automatico se qualcosa non torna. È il comando che la unit `vps1777-auto-update.service`
esegue quando scatta il suo timer; a mano si lancia `vps1777 update`, come operatore.

**La quarantena scatta solo con `--eta-minima ORE`**, ed è la unit a passarla
(`--eta-minima 48`): installa l'ultima release solo se è stata pubblicata da almeno 48 ore,
altrimenti non fa niente e riprova al giro dopo (vedi [UPDATE.md](UPDATE.md)). Un
`vps1777 update` lanciato a mano **senza opzioni non ha quarantena**: installa subito
l'ultima release, dopo aver chiesto conferma. Con `--version` la quarantena è ignorata
anche se passi `--eta-minima`, e il target esplicito può essere anche **più vecchio** di
quello installato (è l'unica via di downgrade; dal pulsante admin è rifiutato).

Le opzioni:

- `--version vX.Y.Z` — target esplicito (es. una rc).
- `--yes` — nessuna conferma.
- `--eta-minima ORE` — la quarantena, sul solo percorso senza `--version`.
- `--from-intent FILE` — il file d'intento scritto dal pulsante admin: lo usa la unit
  `vps1777-update.service`, non si lancia a mano. Con questo non chiede conferma.
- `--no-require-cosign` — **via d'emergenza**: salta la verifica della firma del bundle
  (come `VPS1777_REQUIRE_COSIGN=0` nel `.env`). `secrets-status` segnala la riga nel `.env`
  finché c'è; il flag usato su un singolo update non lascia traccia.
- `--require-cosign` — ridondante: la verifica è già obbligatoria di default.

Cosa lascia sul disco: nel `.env` il tag (`VPS1777_TAG`) e un digest per servizio
(`VPS1777_DIGEST_<SERVIZIO>`, es. `VPS1777_DIGEST_ARCHIVE_MCP`), scritti insieme allo
step 10; in `onboarding/update_progress.json` l'ultimo step (la barra dei pannelli) e in
`onboarding/update_journal.ndjson` **una riga per step**, anche per un update riuscito —
è da lì che si legge la mattina dopo cosa ha fatto l'auto-update della notte.

Se l'update precedente è morto dopo lo step 10, il primo `vps1777 update` successivo chiude
quello (0 = era arrivato in fondo, 1 = tornato alla versione precedente, 2 = serve un
intervento a mano) e non installa altro in quel giro.

Se un altro update, un rollback o un bootstrap è già in corso esce con **75** («riprova più
tardi»), che le unit contano come successo: non è un guasto e non manda l'avviso di fallimento.
Esce 75 anche se il controllo giornaliero (`vps1777 check`) tiene il lucchetto da più di due
minuti: lo dice il messaggio («il controllo giornaliero (vps1777 check) sta ancora girando»), e il click del
pulsante «Aggiorna» resta in attesa e riparte da solo.
Esce **1** se l'update fallisce e l'auto-rollback riporta la versione di prima (con un
messaggio su Telegram), **2** se nemmeno il rollback torna in salute: lì serve intervento
manuale.

**L'avviso quando lo lanci a mano.** Se `vps1777 update` o `vps1777 rollback`, lanciati a mano,
escono con un errore, su Telegram arriva «è USCITO n»: dalla 0.98.38 anche quando il comando si
ferma presto con un errore secco (manca un file, una verifica fallisce prima di cominciare)
o con un errore non previsto (una traccia di Python);
prima arrivava solo per gli errori a fine comando. Non arriva per un «no» che dai a una
conferma, per un Ctrl-C, per il 75 del lucchetto occupato, per un comando scritto male.
Per gli **altri** comandi lanciati a mano vale la regola di prima: avvisa quello che arriva in
fondo e ritorna un codice d'errore (tranne `canale-verifica`, il cui 1 è una risposta); non
avvisa un loro errore secco, che resta nel terminale. Il ripristino di un backup con
`tools/restore.sh` è uno script a parte e non passa da qui. Sotto systemd (il timer, il pulsante)
l'avviso lo manda `OnFailure=`, come prima.

```bash
vps1777 update                                     # a mano: l'ultima release, subito (chiede conferma)
systemctl start vps1777-auto-update.service        # DA ROOT: il giro del timer, con la quarantena (l'operatore non può avviare una unit)
vps1777 update --version v0.44.0 --yes             # target esplicito, subito (es. una rc)
```

## vps1777 rollback

Torna alla versione precedente (immagini + file gestiti, e nel `.env` tag e digest della
versione precedente). Con `--with-data` ripristina anche i volumi dallo snapshot
pre-update dell'update che si annulla (dice quale e di quando prima della conferma; se non
c'è si ferma senza toccare niente: vedi [UPDATE.md](UPDATE.md)) — è l'opzione invasiva. **Chiede sempre conferma**, con o senza `--with-data`:
la salta solo `--yes`.

Esce **75** se un update, un bootstrap o un altro rollback è in corso (lo stesso lock di
`update`), oppure se il controllo giornaliero tiene quel lock da più di due minuti, e
**2** se il rollback è applicato ma l'health-gate non torna verde, oppure se un passo del rollback
è fallito anche con lo stack sano: dice quali, e che cosa resta da fare a mano (avviso su Telegram;
vedi [UPDATE.md](UPDATE.md)).

```bash
vps1777 rollback
vps1777 rollback --with-data --yes
```

## vps1777 status

Lo stato del canale di aggiornamento: versione corrente, precedente, ultima release nota
(`latest_known`), ora dell'ultimo check, l'eventuale errore del check e l'update in corso
(`update_in_progress`: c'è dallo step 10 in poi, e resta se un update muore dopo quel
punto di non ritorno, finché il `vps1777 update` successivo non lo chiude). Con
`--json` c'è anche il canale delle release (`channel`); con `--probe` lo stato di ogni
container e il deep health. Se l'aggiornamento automatico ha già sentito il canale firmato,
l'uscita a schermo ne mostra l'ultimo esito (valido fino a quando, o fermo e perché); in
`--json` quella riga non c'è. Snapshot ed esito dell'ultimo update non li mostra: stanno in
`var/snapshot/pre-update/` e in `onboarding/update_journal.ndjson`.

```bash
vps1777 status
vps1777 status --probe    # interroga anche i container
vps1777 status --json     # per gli script
```

## vps1777 version

Le versioni deployate: tag del repo e versione dentro ogni container dello stack. Un'immagine
opzionale che lo stack non usa (`caddy-dns01` a feature spenta) compare come «non attivo».

```bash
vps1777 version
```

## vps1777 up

Riavvia lo stack **che c'è**, con gli overlay di compose delle feature dichiarate in
`VPS1777_FEATURES` (backup, portainer, caddy-dns01): gli stessi file e profili che usano
`update` e `rollback`. Non scarica immagini (`--pull never`: se ne manca una fallisce e lo
dice) e non cambia versione. Prende lo stesso lucchetto di `update`: se un aggiornamento è in
corso esce 75. Il codice d'uscita è quello di compose.

A che cosa serve: è il riavvio che `deploy.sh --apply` fa dopo un salvataggio dal pannello
`/admin/setup`. A mano serve dopo aver cambiato una riga del `.env` che i contenitori leggono
all'avvio.

```
vps1777 up
```

## vps1777 migrate

Il runner delle migrazioni dati (cartella `migrations/`): elenca o applica
quelle non ancora eseguite. `vps1777 update` le applica da sé; questo serve
per guardarle o per recuperare a mano.

```bash
vps1777 migrate --pending   # cosa manca
vps1777 migrate --run       # applica
```

## vps1777 bootstrap

Cutover one-shot da un'installazione legacy (pre-canale-update) al canale
gestito: importa lo stato, fa il primo backup completo, aggancia le unit.
Si usa una volta sola, seguendo [UPDATE.md](UPDATE.md#ho-uninstallazione-vecchia-pre-canale-update). Il bundle lo cerca da sé
quando la CLI gira dal bundle estratto; altrimenti gli si indica con `--bundle`.

```bash
vps1777 bootstrap --yes
vps1777 bootstrap --bundle ~/vps1777-bundle --yes   # bundle estratto altrove
```

## vps1777 archive-ingest

Indicizza un file nell'archivio di ricerca. La strada la sceglie l'estensione:

- **file di testo** (`.md` `.txt` `.markdown` `.rst` `.log` `.csv` `.json` `.jsonl`) →
  **diretti all'indexer**, senza NotebookLM (`.markdown`, `.rst`, `.log` e `.csv`
  arrivano all'indexer come `.txt`);
- **archivi `.zip`** (un export di claude.ai, un bundle di Recupero Sessioni, un export di
  Telegram Desktop, o uno zip di documenti) → **diretti all'indexer**, che li riconosce dal contenuto (dalla 0.98.15;
  prima finivano su NotebookLM, che li rifiuta);
- **tutto il resto** (PDF-scansione, foto di documenti…) → **passando da NotebookLM**
  (lettura multimodale/OCR). ⚠️ Il file viene mandato a Google.

In tutti e due i casi indicizza il servizio compose `ingest` (limite di memoria 2g), come
per la coda di `/admin/archive`: il file va nel volume dell'archivio e il gateway fa solo
da tramite. Fino alla 0.87.0 indicizzava il gateway, e un file grande poteva farlo uccidere
dal suo tetto di 512m. Il lavoro prende il lucchetto dell'archivio (vedi `ingest-coda`).

Per i formati normali caricati dal browser (zip/jsonl/md/pdf-con-testo) c'è anche la pagina
`/admin/archive` del gateway ([ARCHIVE.md](ARCHIVE.md)).

Le opzioni: `--db NOME` (il DB di destinazione; default dal nome del file), `--project
ETICHETTA` (l'etichetta progetto; default il nome del DB), `--verify` (chiede a NotebookLM
di verificare la trascrizione), `--nlm` (forza il giro NotebookLM anche su un file di
testo — per esempio un `.txt` che è il dump di una scansione), `--artefatto NOME` (al
posto del file: un artefatto già scaricato in nb1777 con `studio_download`, per esempio
un podcast dello Studio; non si copia e resta dov'è).

```bash
vps1777 archive-ingest scansione.pdf --db documenti --verify
vps1777 archive-ingest note.md --db documenti --project studio   # testo: diretto
vps1777 archive-ingest --artefatto podcast.m4a --db podcast-studio  # dallo Studio
```

## vps1777 archive-retag

Ri-classifica la colonna `voice` (di chi è la voce nel contenuto) sui DB
dell'archivio, con l'euristica corrente. **A secco di default**: stampa il delta
e non tocca nulla; scrive solo con `--scrivi`. Anche a secco prende, DB per DB, il
lucchetto dell'archivio: se la coda o l'indice notturno lavorano, aspetta il suo turno.

```bash
vps1777 archive-retag                     # anteprima su tutti i DB
vps1777 archive-retag --db cc --scrivi    # applica su un DB solo
```

## vps1777 indice-modello

Scarica il modello della ricerca per senso (`intfloat/multilingual-e5-small`,
l'ONNX ufficiale) **a revisione fissa**, verifica byte e sha256 di ogni file e lo
mette nel volume dell'archivio, dove lo legge archive-mcp. Idempotente: se il
modello giusto c'è già, non scarica niente. Un modello **diverso** già presente (un
export fatto a mano) non lo sostituisce senza `--sostituisci`, perché l'indice
costruito con quello è legato alla sua impronta. Con `--dest CARTELLA` scarica solo
lì: è il modo di averlo sul PC per il costruttore dell'indice
([RICERCA-IBRIDA.md](RICERCA-IBRIDA.md)).

```bash
vps1777 indice-modello                                         # sulla VPS, nel volume
python3 tools/vps1777.py indice-modello --dest ~/e5-small      # sul PC, dal checkout
```

## vps1777 indice-notturno

Aggiorna in modo incrementale gli indici della ricerca per senso che **esistono già**,
solo per i DB più recenti del loro indice. Lo lancia il timer notturno; a mano serve a
provarlo o ad accenderlo e spegnerlo. Il costruttore gira nel servizio compose
`indice-notturno` (limite di memoria 1300m, una CPU, nessuna rete). Una prima costruzione la fa
solo per i DB messi in coda con `--accoda` (dalla 0.98.60), a tratti: il giro ha 5 ore in tutto, e
la notte dopo riprende. Dettagli e costi: [RICERCA-IBRIDA.md](RICERCA-IBRIDA.md).

Ogni DB si aggiorna col lucchetto dell'archivio in mano (`var/archivio.lock`), quindi mai
insieme a un ingest: se un lavoro della coda lo tiene, il giro aspetta. Se l'archivio
resta occupato più di 2 ore, i DB rimasti li prende la notte dopo, e l'attesa non conta
come errore.

```bash
vps1777 indice-notturno --abilita          # accende il timer (opt-in)
vps1777 indice-notturno --disabilita       # lo spegne
vps1777 indice-notturno                    # un giro adesso
vps1777 indice-notturno --db X --tutti     # un DB solo, anche se già allineato
vps1777 indice-notturno --accoda X Y       # costruisce (o rifà) il loro indice, a tratti, di notte
vps1777 indice-notturno --accoda X --senza-riuso   # lo rifà da zero e calcola tutto: per un indice di cui non ti fidi
vps1777 indice-notturno --togli X          # fuori dalla coda; il lavoro fatto resta
vps1777 indice-notturno --coda             # chi è in coda, e a che punto è
vps1777 indice-notturno --di-giorno si     # la coda si lavora anche di giorno (no: solo le 5 ore della notte)
vps1777 indice-notturno --temi             # ricalcola adesso la mappa dei temi
vps1777 indice-notturno --temi-da-zero     # da zero: i temi cambiano, i marchi vanno riguardati
```

Dalla 0.94.0, se nel `.env` c'è `ARCHIVE_TEMI_DB`, dopo gli indici il giro ricalcola anche la
**mappa dei temi** ([ARCHIVE.md](ARCHIVE.md)), se almeno un indice si è mosso (o sempre, con `--temi`). Non serve il modello dal secondo calcolo in poi.

## vps1777 ingest-coda

Indicizza i file che la pagina **Archive** del pannello ha messo in coda. Dalla 0.84 il
gateway non indicizza più da sé: mette il file nel volume dell'archivio e scrive un intent
in `onboarding/ingest_coda/`. La path unit `vps1777-ingest.path` lancia questo comando, che
per ogni intent, dal più vecchio, fa girare il servizio compose `ingest` (immagine del
gateway, limite di memoria 2g, una CPU, solo il volume dell'archivio). Lo stato finisce in
`onboarding/ingest_esiti/` e la pagina lo mostra in «Caricamenti». Se un file supera il
limite muore il lavoro, non il gateway. A mano serve a svuotare una coda ferma.

Ogni lavoro prende prima il lucchetto dell'archivio, `var/archivio.lock`: lo stesso di
`indice-notturno`, `archive-ingest`, `archive-migra` e `archive-retag`. Così un ingest e
l'indice notturno non lavorano mai sullo stesso volume insieme, e i due tetti (2g e 1300m)
non si sommano. Se il lucchetto è occupato il lavoro aspetta il suo turno, non esce; la
pagina lo dice: «aspetta il suo turno: indice-notturno sta lavorando sull'archivio».

```bash
vps1777 ingest-coda                         # un giro adesso
systemctl status vps1777-ingest.path        # la unit che lo lancia da sola
```

## vps1777 archive-migra

Porta ai DB **già caricati** le migrazioni delle colonne derivate, senza ingest:
oggi gli output degli strumenti di Claude Code scritti `human` da un indexer
precedente alla 0.52.0 diventano `speaker='tool'`, e i turni del programma
(notifiche, output di comandi locali, compattazioni) scritti `human` prima della
0.53.0 diventano `speaker='system'` ([ARCHIVE.md](ARCHIVE.md)). Crea anche, dove
mancano, l'indice per etichetta di progetto (`idx_project`) e quello per voce
(`idx_voce`): col secondo una ricerca filtrata su chi parla non apre più ogni
messaggio trovato. Il testo non cambia: FTS e indice semantico restano validi. **A secco di default**:
misura il delta su una transazione vera, la annulla e non tocca i dati; scrive solo
con `--scrivi`. I `.vec.db` (indici semantici) non sono archivi e vengono saltati. Anche
a secco prende, DB per DB, il lucchetto dell'archivio (come `archive-retag`).

```bash
vps1777 archive-migra                                  # anteprima su tutti i DB
vps1777 archive-migra --db <nome-del-db> --scrivi  # applica su un DB solo
```

Con `--telegram` (e `--db`, obbligatorio) dà lo `speaker` ai messaggi di un **gruppo
Telegram** già caricato: il proprietario `human`, gli altri membri `other`. Il
proprietario lo dicono i suoi nomi Telegram in `ARCHIVE_TELEGRAM_PROPRIETARIO` nel `.env`
(senza, esce 2); si lancia solo sui DB che sono export Telegram
([ARCHIVE.md](ARCHIVE.md)).

```bash
vps1777 archive-migra --db gruppo-telegram --telegram           # anteprima
vps1777 archive-migra --db gruppo-telegram --telegram --scrivi  # applica
```

## vps1777 secrets-status

Età e scadenze dei secret (chiavi, token, cookie NotebookLM): elenca cosa è da
ruotare. Nella stessa lista compare la **via d'emergenza cosign** se è aperta
(`VPS1777_REQUIRE_COSIGN=0` nel `.env`), con una soglia di un giorno. Elenca a parte i
**secret attesi e non trovati** in `secrets/` — `cloudflared_token` solo col profilo
Cloudflare (fino alla 0.62.2 compariva fra i mancanti su ogni installazione), `cf_api_token`
solo con la feature `caddy-dns01`. Con `--notify` avvisa su Telegram gli scaduti. Il
risultato compare anche in `/admin/secrets` (dal file `onboarding/secrets_status.json`).

La riga della **sessione NotebookLM** (dalla 0.74.0) dà l'età vera della sessione Google: la
chiede a nb1777-mcp, che legge la scadenza del cookie SID e la riporta indietro di 400 giorni.
Prima era la data del file dei cookie, che si azzerava ogni volta che `nlm` lo riscriveva. È
«da ricaricare» quando la sonda (`docs/NB1777.md` §4) la trova scaduta; la soglia di 14 giorni
vale solo se la sonda non ha un esito. Se nb1777-mcp non risponde, torna alla data del file.

Se non trova **nessun** secret da misurare esce **2**: non è «tutto a posto», è «non ho
potuto guardare» (percorso sbagliato o permessi), e con `--notify` lo dice su Telegram.

**Il promemoria si può posticipare** (dalla 0.83.0, P18). Con un secret da ruotare il timer
giornaliero ripeteva lo stesso messaggio ogni giorno. Ora il messaggio porta un bottone che apre la
Mini App sulla scheda Sistema (`/app?vista=sistema`, solo con `PUBLIC_BASE` in https), e lì
«Posticipa il promemoria di 7 giorni» scrive `onboarding/secrets_posticipa.json`. Finché la data
non passa, `secrets-status --notify` aggiorna lo stato ma non manda il messaggio, e lo dice nel suo
output; «annulla» lo riattiva. Il posticipo vale solo per il messaggio: `/admin/secrets` e la
scheda Sistema continuano a mostrare cosa è da ruotare.

```bash
vps1777 secrets-status
vps1777 secrets-status --notify
```

## vps1777 canale-verifica

Giudica un file `canale.json` che è già sul disco: il puntatore firmato all'ultima release
stabile, con la sua scadenza (vedi `docs/UPDATE.md`, «Il canale firmato»). Non va in rete. Guarda,
in quest'ordine: la forma del file, la firma (in `<file>.sig`, col certificato in `<file>.pem`),
la scadenza. Esce **0** se lo accetta, **1** se lo rifiuta (e dice perché: scaduto, firma che non
corrisponde, scadenza assente), **2** se non ha potuto guardare (file o strumento assente).

L'aggiornamento automatico fa questo controllo da sé a ogni giro: il comando serve a rifarlo a
mano su un file scaricato, e a provare il rifiuto. `--chiave-pubblica` è **solo per le prove**:
verifica con una chiave data invece che con la firma del workflow che pubblica il canale.
`tools/canale-genera.py prova <cartella>` prepara un canale fresco e uno scaduto con una chiave
usa-e-getta.

```bash
vps1777 canale-verifica var/canale/canale.json
python3 tools/canale-genera.py prova var/prova-canale
vps1777 canale-verifica --chiave-pubblica var/prova-canale/chiave.pub var/prova-canale/scaduto.json   # esce 1
```

## vps1777 unit-installa

Il comando del **dopo un ripristino**. Su una macchina nuova, dopo clone, restore e avvio, non
ci sono né la CLI in `/usr/local/bin` né le unit systemd (controllo degli aggiornamenti,
auto-update, scadenze dei secret, coda dell'archivio, pulsante del pannello): questo comando le
rimette. Non tocca lo stack, il `.env`, lo stato, le immagini, i dati. Quando la CLI installata
non c'è si lancia dalla cartella del prodotto: `python3 tools/vps1777.py unit-installa`.

**Ripara, non reimposta.** Installa le unit che mancano e accende solo quelle che ha installato
adesso; una unit che c'era la aggiorna nel testo se è cambiato, ma la lascia accesa o spenta
com'era (puoi averla spenta apposta). Una CLI già presente e diversa non la sostituisce.

Si ferma **prima di toccare qualcosa** se:
- le unit installate appartengono a **un'altra cartella** del prodotto (un secondo clone su una
  macchina viva porterebbe su di sé i timer di quella): si passa solo con `--sposta-da-altro-repo`;
- la CLI o le unit di questa cartella hanno **modifiche non committate** (finirebbero nel
  sistema senza passare dalla catena che `update` verifica);
- lo lanci da **root** senza `OPERATOR_USER` (le unit nascerebbero con `User=root`);
- serve la password di `sudo` e **non c'è un terminale** a cui chiederla. Con un terminale la
  chiede una volta.

**Chiede conferma** (e `--yes` la salta) quando ciò che installerebbe può non essere ciò che un
rilascio contiene: la cartella e lo stack sono a **versioni diverse** (un clone di oggi con un
backup di ieri), la cartella **non è ferma su un rilascio** (la testa del repo può stare davanti
all'ultimo), o **non è un clone git**. In tutti e tre i casi indica la strada pulita:
`git checkout v<versione dello stack>` e rilanciare. Senza un terminale la domanda vale un no.
In un clone git installa solo le unit che git traccia in `systemd/`.

Se un `sudo` cade a metà (la sua password è scaduta) dice che cosa ha già fatto; **rilanciato,
riprende**, e accende anche le unit che aveva installato nel giro caduto (se le ricorda in
`var/unit-da-accendere.json`, che toglie quando ha finito).

| Opzione | Che cosa fa |
|---|---|
| `--yes` | nessuna conferma nei tre casi qui sopra |
| `--accendi-tutte` | accende tutte le unit di base, anche quelle che c'erano già |
| `--sostituisci-cli` | sostituisce una CLI già presente e diversa con quella di questa cartella |
| `--sposta-da-altro-repo` | procede anche se le unit installate appartengono a un'altra cartella, o non dicono a quale |

Non rimette `fail2ban` e `unattended-upgrades` (li installa `setup.sh`) né la chiave pubblica
dei backup: se manca lo ricorda. Provato su una macchina vera il 12/12/2026 ([COLLAUDO-VERGINE.md](COLLAUDO-VERGINE.md)): rimette
CLI, unit e timer; rilanciato non riaccende ciò che era stato spento; da una seconda cartella si
ferma dicendo a chi appartengono le unit.

```bash
python3 tools/vps1777.py unit-installa      # dalla cartella del prodotto, dopo un ripristino
vps1777 unit-installa                       # a CLI già installata: ripara ciò che manca
```

## vps1777 memoria

Gli **strati locali della memoria 1777** ([MEMORIA-1777.md](MEMORIA-1777.md)):
la disciplina (le regole, dentro il prodotto) più i due file dell'installazione,
`fatti.md` (chi è l'utente) ed `errata.md` (falsi corretti). Tre sotto-comandi:

```bash
vps1777 memoria stato                      # versione della disciplina, strati presenti, ack cloud
vps1777 memoria mostra disciplina          # stampa il canonico servito dal tool
vps1777 memoria mostra fatti               # stampa uno strato locale (o: errata)
vps1777 memoria importa fatti mio-file.md  # carica (SOSTITUISCE) uno strato (o: errata)
```

`importa` scrive dentro il container di nb1777-mcp come l'utente giusto, in modo
atomico, e verifica i byte scritti; un file vuoto viene rifiutato (cancellerebbe
lo strato buono in silenzio).

## vps1777 login-codice

Un codice per entrare in `/admin` quando la [conferma su Telegram](MINIAPP.md#la-conferma-per-entrare-nel-pannello)
è accesa e non può arrivare: telefono perso, bot giù, Telegram fuori servizio. Si scrive nella pagina della
conferma, **dopo** la password. Vale dieci minuti e una volta sola; un codice nuovo annulla quello di prima. Sul
disco resta solo la sua impronta (`onboarding/login_codice.json`), e quando viene usato parte un avviso.

```bash
vps1777 login-codice
```

## vps1777 porta

Dice se la porta 8080 del gateway risponde a chiunque, in HTTP e senza cifratura. L'installazione la apre da sola
quando l'indirizzo HTTPS non risponde ancora ([SECURITY.md](../SECURITY.md#security-model)); quando poi l'HTTPS
funziona va richiusa. `check` lo guarda ogni giorno: lo scrive nella pagina Salute e avvisa una volta su Telegram.
Con `--chiudi` la lega alla macchina stessa: solo se l'HTTPS risponde, e se dopo il riavvio non risponde più rimette
com'era. Esce 0 se è chiusa, 1 se è aperta, 2 se non l'ha potuto misurare.

```bash
vps1777 porta
vps1777 porta --chiudi
```

## vps1777 avvisa-fallimento

Manda su Telegram «la unit X è fallita» con le ultime righe di journal. Non si
lancia a mano: lo usano le unit systemd via `OnFailure=`.

```bash
vps1777 avvisa-fallimento --unit vps1777-auto-update.service --righe 12
```

## vps1777 campanello

Manda a Neo su Telegram il conto delle «cose da fare» (pagine e decisioni sulla frontiera,
posti rossi) con il link alla pagina. Un messaggio per giro: lo stesso conto non suona due
volte. Accetta solo numeri e un link `https://claude.ai/…`. Lo chiama il PC dopo ogni
cottura della pagina, via SSH; `--prova` stampa il messaggio senza mandarlo. `--rossi` è
facoltativo (vale 0) e `--quando` (ora ISO della cottura) finisce solo nello stato.

```bash
vps1777 campanello --pagine 3 --decisioni 114 --rossi 0 --url https://claude.ai/artifact/… --prova
```
