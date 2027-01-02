# Archivio di ricerca (archive1777)

`archive1777` è un motore di ricerca full-text (SQLite FTS5 + BM25) sui tuoi
corpora: chat, sessioni, note, documenti. **Nasce vuoto**: lo popoli tu, dal
pannello admin o da riga di comando. I DB caricati sono cercabili **subito**,
senza riavvii, attraverso i **19 tool MCP** di `archive-mcp` (vedi
[Cercare — i tool MCP](#cercare--i-tool-mcp)): dalla ricerca (`search`,
`search_ibrida`, `count`, `precedenti`) alla lettura (`get_context`,
`get_conversation`, `get_many`) fino alle schede di sessione e alle stirpi
(`get_session`, `get_stirpe`).

> **Traduzione.** Questa pagina ha una traduzione inglese completa in
> [docs/en/ARCHIVE.md](en/ARCHIVE.md), tenuta allineata da un test della CI: chi
> modifica l'italiano deve aggiornare anche l'inglese.

## Dati sensibili e privacy — leggi prima di caricare

L'archivio indicizza **tutto ciò che carichi, verbatim** (il filtro sta a valle,
non all'ingest: un ingestore che scarta metà del file mente su cosa contiene).
Le tue chat e sessioni contengono, di fatto, **dati personali e segreti**: email,
numeri di telefono, e — capita — **credenziali, chiavi SSH, IP e token incollati
durante il lavoro**. Dalla v0.20.0 viene indicizzato anche il **contenuto pieno**
dei messaggi (le *azioni*: comandi lanciati, file aperti, output di tool), quindi
anche quei segreti diventano **cercabili**. È corretto — li hai caricati tu — ma
va saputo.

**La protezione principale è l'ACCESSO.** L'archivio è raggiungibile solo
attraverso il gateway (**OAuth 2.1 + path-secret**) ed è **owner-only**: chi non ha
i token MCP non entra. Il DB su disco è **in chiaro**: non c'è cifratura del
contenuto.

**In uscita c'è una redazione parziale, e va detta della dimensione giusta**
(dal 02/08/2026, attiva di default; si spegne solo con `ARCHIVE_REDACT=0` (o `false`, `no`) nel `.env`,
che `compose.yaml` passa ad `archive-mcp` dalla 0.87.0: prima non la passava, e serviva un
override di compose). Ogni risposta di ogni tool passa da un mascheramento che
copre:

- gli **identificatori in formato riconoscibile** — email e numeri di telefono —
  ovunque compaiano, transcript compresi;
- i **valori dell'anagrafica dell'account** (le righe `account:user` dell'export
  claude.ai), anche quando sono scritti a mano dentro un messaggio;
- dalla 0.62.1, le **credenziali in formato riconoscibile**: token GitHub (`ghp_…`,
  `github_pat_…`), chiavi Anthropic e OpenAI (`sk-…`), AWS (`AKIA…`), Google (`AIza…`),
  Slack (`xox…`), token di bot Telegram, auth-key Tailscale, chiavi age, JWT, blocchi di
  chiave privata → «[credenziale redatta]»; e il **percorso** degli URL
  `*.trycloudflare.com` (un tunnel rapido è segreto per URL): l'host resta. Dalla 0.64.2
  anche due segreti **senza prefisso**: il valore assegnato a un nome da segreto
  (`RESULT_SECRET=…`, `api_key: …`, almeno 16 caratteri con lettere e cifre; il nome resta)
  e il segmento segreto nell'URL del connettore (`https://<host>/<segreto>/<servizio>/mcp`;
  dalla 0.64.3 anche senza schema, `<host>/<segreto>/<servizio>/mcp`, purché il segmento
  abbia almeno 20 caratteri con maiuscole, minuscole e cifre; host e servizio restano).
  Un valore riconosciuto in uno di questi due modi si toglie poi **in tutta la risposta**, anche dove è solo (l'uscita di
  `echo $NOME`, che spesso è un altro messaggio) e anche se il bordo del testo lo taglia, purché ne restino almeno 8
  caratteri. Percorsi, nomi di file, uuid, gli id dei messaggi e i nomi degli archivi restano leggibili altrove: se no
  basterebbe scrivere `secret=<id>` per rendere irraggiungibile un messaggio. Restano scoperti: il valore di cui nella
  risposta non c'è mai il nome; lo stesso valore scritto in un'altra forma (codificato per un indirizzo, in maiuscolo,
  spezzato su due righe, attaccato ad altre lettere); un valore con `/`, `=` o punti tagliato dal bordo del testo; un
  segreto che è per intero il nome di un archivio, di un progetto o un altro campo che serve a richiamare.

Tutto questo vale anche dentro gli **snippet**, che sono il punto delicato. Lo snippet di
FTS5 evidenzia il termine cercato con `«»` (dalla 0.62.2 la redazione guarda il testo come
se i marcatori non ci fossero: una ricerca `ghp*` restituiva `«ghp»_<resto>` in chiaro). Ed
è una **finestra** che comincia e finisce dove capita, anche a metà di un segreto, segnata
da `…`; il ramo vettoriale di `search_ibrida` parte da un taglio del testo a 400 caratteri (poi sostituito dalla finestra di `passaggio` o da quella del pezzo che ha colpito, tagliate anch'esse dove capita). Per questo,
dalla 0.63.0, si maschera anche un segreto **tagliato dal bordo**: un prefisso noto seguito
da almeno 8 caratteri in fondo al testo, una corsa di almeno 20 caratteri con maiuscole,
minuscole e cifre subito dopo il `…` iniziale, un blocco di chiave privata di cui si vede
solo l'inizio o solo la fine. I valori dell'anagrafica si cercano senza badare alle
maiuscole e attraverso i marcatori (`«Mario» Rossi`).

**Non copre**: password e segreti senza un formato riconoscibile e non assegnati a un nome
da segreto (una password scritta a mano dentro una frase), IP, indirizzi postali,
nomi di terzi mai comparsi nell'anagrafica. *Chiunque abbia accesso all'archivio trova
quei segreti con una query.* Il pattern dei telefoni **non** si applica dentro un uuid canonico
(8-4-4-4-12 esadecimali) e lascia intatte le date ISO valide con l'ora
(`2026-09-05 13:10`) e la sagoma `AAAAMMGG-HHMMSS` dei nomi di bundle: tre esenzioni
strette, dalla 0.51.1 (prima un uuid coi gruppi di sole cifre e una data con l'ora
uscivano come «[telefono redatto]»; misurato il 24/09/2026 dal vivo). Dalla 0.51.4 la
data con l'ora vale anche con minuti e secondi scritti coi trattini o coi punti, come nei
nomi degli screenshot (`Schermata del 2026-09-24 18-41-38.png` usciva
«Schermata del [telefono redatto]-38.png»); minuti e secondi devono essere 00-59. Dalla 0.67.3 una quarta: un
timestamp in millisecondi a 13 cifre che comincia per 1 (l'id di un task di Cline) non è
un telefono.

**I nomi dei database caricati restano interi** (dalla 0.98.36). Il nome di un archivio serve
per richiamarlo (`db_name=…`), come l'uuid. Due archivi col nome che finiva in «quattro cifre,
trattino, una data di otto cifre» uscivano da `list_databases` e da `senza_indice` come
«…-[telefono redatto]» (misurato dal vivo il 30/11/2026), e quel nome non si poteva riusare;
nelle chiavi di `per_db` lo stesso nome usciva già intero. L'esenzione è stretta, e cura solo
quella sagoma: un nome si lascia intero se lo cambia il **solo** pattern dei telefoni e ogni
tratto preso contiene una data `AAAAMMGG` valida. Un archivio chiamato come un indirizzo
email, come un numero (anche con un prefisso: `telegram-<numero>`) o come un token **resta
mascherato**, nell'elenco e in ogni testo (non nelle **chiavi** dei dizionari, come `per_db`, `anche_fuori` o le `fonti` di un tema: la redazione maschera i valori, non i nomi dei campi): se lo vedi storpiato in `list_databases`, rinominalo.
Vale solo dove il nome compare intero, fra due confini; il testo attorno passa dai pattern come
sempre; un nome che contiene un valore dell'anagrafica non esentato resta mascherato; un nome
spezzato dai marcatori `«»` di uno snippet non si riconosce.

**Un valore dell'anagrafica che è pubblico per tua scelta** si esenta per nome, con
`ARCHIVE_REDACT_ESENTI` nel `.env` (valori separati da virgola, senza maiuscole; dalla
0.51.4). Il caso che l'ha fatto nascere: il `full_name` dell'account claude.ai era
l'handle pubblico dell'autore, lo stesso nome dei suoi repository, e la redazione lo
toglieva da ogni percorso e da ogni etichetta (`corpus-<handle>/…` usciva
«corpus-[dato personale redatto]/…»). Vuota per default: la politica non cambia finché non
la scrivi. Vale solo per i valori noti: un'email o un telefono in formato riconoscibile
restano redatti anche se li esenti.

**La regola pratica** (finché l'archivio resta tuo e dei modelli a cui dai *tu* il
connettore, questa è una scelta difendibile):

- La redazione toglie il dato dalla **risposta**, non dalla **ricerca**: chi ha il connettore può cercare un
  prefisso (`count("abc*")`) e, dai conteggi, ricostruire un valore mascherato un carattere alla volta. Protegge da
  ciò che esce senza volerlo, non da un modello o da una persona che ha l'accesso e lo cerca apposta.
- Non caricare nell'archivio materiale che non vuoi ritrovare cercabile in chiaro.
- Se prepari un export **da condividere o pubblicare**, ripuliscilo *prima* di
  caricarlo — l'archivio non lo farà per te.
- Il giorno in cui l'archivio dovesse essere **condiviso, esposto o dato in pasto
  a un modello di terzi**, servirà prima una strategia di redazione completa o di
  cifratura (mascheramento dei segreti, o marcatura `sensitive` con esclusione di
  default): **è una decisione da prendere prima di crescere l'archivio in quella
  direzione, non dopo.**

## Popolare dall'admin — `/admin/archive`

Pannello admin → tab **Archive**. Carichi una fonte, viene indicizzata in un DB
FTS5 e diventa cercabile. Dispatch automatico per estensione:

> **Dalla 0.84 l'indicizzazione è un lavoro a parte.** Il gateway mette il file in coda
> e lo indicizza il servizio compose `ingest`, con un limite di memoria suo (2g),
> lanciato dalla path unit `vps1777-ingest.path` ([CLI.md](CLI.md#vps1777-ingest-coda)).
> La pagina mostra lo stato in «Caricamenti» (in coda, in corso, fatto, errore) e si
> ricarica da sola finché un lavoro è aperto. Un `.db` (drop-in) resta immediato. Se un
> file supera il limite muore il lavoro, non il gateway: OAuth e connettori restano su.

| Formato | Cosa indicizza |
|---|---|
| `.zip` | riconosciuto dal **contenuto**, non dal nome. Nell'ordine: il **bundle di Recupero Sessioni 1777** (se ha `MANIFEST.json` **e** almeno un membro `sessions/…` — vedi [il bundle](#il-bundle-di-recupero-sessioni)); l'export account **claude.ai** (`conversations.json` + `design_chats/` + `projects/docs` + `memories` + `users.json`/`login_history.json` — **unico** oppure **spezzato in 5 zip per categoria**, il formato consegnato da claude.ai dal 29/08/2026: ogni zip è riconosciuto da solo, si caricano tutti sullo stesso *nome DB*, vedi sotto); l'export chat **Telegram Desktop** — `result.json` *o* `messages*.html`, anche zippato come cartella `ChatExport_*/`. **Fallback**: uno zip che non è niente di questo ma contiene documenti `.md`/`.txt` (e codice, config, testo leggibile) viene indicizzato doc-per-doc, come i file sciolti |
| `.jsonl` | sessione **Claude Code** (`~/.claude/projects/<progetto>/<id>.jsonl`) |
| `.json` | export **Telegram Desktop** (formato *Machine-readable JSON*). Un `.json` che non ha le chiavi `messages`/`chats` di Telegram si legge come una sessione Claude Code (JSONL) |
| `.pdf` | documento **con testo** (estratto via `pypdf`) |
| `.md` / `.txt` | testo/markdown generico (ponte per l'output di altri tool) |
| `.db` | drop-in di un archivio SQLite già indicizzato (schema validato) |

> **Export claude.ai a 5 zip (dal 29/08/2026).** L'account non consegna più
> un file unico: dà un `manifest-<id>-<ts>.json` con 5 link **one-shot** e i 5 zip
> per categoria — `conversations-000.zip`, `projects-000.zip`,
> `design_chats-000.zip`, `memories-000.zip` (memoria persistente: `conversations_memory`,
> `project_memories` e i `memory_files` `/areas/*.md`), `light_metadata-000.zip`
> (`users.json` + `login_history.json`, gli accessi: una riga per evento,
> `account:login`). Il suffisso `-NNN` è la **parte**: una categoria grande può
> arrivare in più zip. Il manifest **non** si carica (contiene solo i link).
> Dall'admin: seleziona i 5 zip insieme (il campo *fonte* accetta più file) con lo
> stesso *nome DB* — es. `claude-ai-<ggmmaa>`, un DB per export, come da convenzione;
> dalla CLI: `for z in *-[0-9][0-9][0-9].zip; do python3 services/gateway/app/archive_indexer.py "$z" claude-ai-<ggmmaa>.db; done`
> (tutte le parti, non solo le `-000`).
> L'ordine non conta e ricaricare non duplica (idempotente per uuid). Misurato sul
> primo export di questo formato: 13.920 record in 15 s, 1,2 GB di RAM di picco.
> ⚠️ `conversations.json` decompresso è al 58% del tetto per membro (297 MB su 512):
> quando lo supera l'ingest **si ferma parlante** (`MAX_MEMBER_BYTES`), non tronca.
> E la memoria arriva prima: circa 4 volte il file (1,2 GB per 297 MB), quindi il
> limite di 2g del servizio `ingest` scatta verso i 500 MB. Oltre, si indicizza sul PC
> e si carica il `.db`.

> L'export chat di Telegram Desktop funziona **così com'è**: comprimi la
> cartella `ChatExport_*` in zip e caricala — sia il formato **HTML** (il
> default, `messages.html`) sia il **JSON** (`result.json`) vengono
> indicizzati. Se ci sono entrambi, vince il JSON (più fedele). Unica
> avvertenza: non mischiare HTML e JSON della *stessa* chat nello stesso DB —
> le chiavi di dedup sono diverse e i messaggi si duplicherebbero. Uno zip non
> riconosciuto, o senza messaggi estraibili, viene **rifiutato con un errore
> chiaro** — mai un "ok, 0 record".

Campi del form: **nome DB** (vuoto = dal nome file), **progetto** (etichetta;
vuoto = dedotta dalla fonte) e **descrizione** (facoltativa: a cosa serve / cosa
contiene l'archivio — compare nella scheda e in `describe_databases`, ed è
aggiornabile dopo col tool MCP `set_description`). Ricaricare lo stesso nome DB
non duplica (dedup per id); fonti diverse sullo stesso nome si accumulano.

> ⚠️ **Lo zip si cancella dopo l'ingest** (dalla 0.84.0 lo cancella il lavoro del
> servizio `ingest`; un file rimasto in coda per un lavoro ucciso si toglie dopo due
> giorni): sulla VPS resta solo ciò che è
> entrato nel DB (righe, tabelle, lapidi). Ciò che l'indexer non legge non si
> recupera dopo — per questo ogni membro scartato lascia una lapide che dice perché.

## Il bundle di Recupero Sessioni

Il bundle è lo zip che l'app locale **Recupero Sessioni 1777** produce con «scarica
tutto»: le sessioni Claude Code di un disco, deduplicate, con tutto ciò che serve a
ritrovarle. L'app vive fuori da questo repo; qui c'è il lato che lo **legge**.
L'indexer lo riconosce da `MANIFEST.json` **più** almeno un membro `sessions/…`, e
lo controlla prima degli altri formati (contiene `.md` che il fallback «zip di
documenti» mangerebbe, ignorando sessioni e log).

### Cosa c'è nello zip, e cosa diventa

| membro | cosa diventa | etichetta `project` |
|---|---|---|
| `sessions/<sessionId>.jsonl` (e `<sessionId>__fN.jsonl` per i filoni) | conversazioni: una riga per messaggio user/assistant, uuid nativi, `parent_uuid` nativo; più i titoli (`sender='title'`, che però stanno sotto l'etichetta `titoli`, o `subagent:titoli` per i sub-agenti: una ricerca con `project=<cartella>` non li prende), gli allegati (`sender='attachment'`) e, dalla 0.62.1, i messaggi che l'utente **accoda** mentre la sessione lavora (`sender='user'`, cioè `speaker='human'`: Claude Code li scrive come allegati `queued_command`, e prima erano scartati) | ultima cartella della cwd della sessione |
| `subagents/<sessionId>/agent-<hash>.jsonl` (dal 16/09/2026) | conversazioni dei sub-agenti; le righe user di un sub-agente sono `sender='mandato'` (le ha scritte la macchina) | `subagent:<etichetta-cwd>` |
| `mcp-logs/<sessionId>/<server>/…` | log dei server MCP, a pezzi da 4000 caratteri | `mcp-log:<server>` |
| `workfiles/<cwd-codificata>/…` | artefatti delle cartelle di lavoro: testo e codice a pezzi, PDF con testo, immagini via OCR, zip annidati (un livello); un backup di sessione (`.jsonl` di Claude Code) diventa conversazione; i binari lasciano una lapide `non-testo` | `workfile:<cwd-codificata>/<prima sottocartella>` |
| `documents/…` (dal 25/09/2026) | i **documenti** che l'`export` dell'app consegna accanto alle sessioni (non conversazioni): la stessa trafila di `workfiles/` — testo e codice a pezzi, PDF, immagini via OCR, zip annidati, sniff del contenuto; i binari lasciano una lapide `non-testo` con `source` `bundle-documents`. Uno zip della cartella dell'export ha `MANIFEST.json` e `sessions/`, quindi è un bundle: prima ogni documento finiva in `membro-sconosciuto` | `document:<prima sottocartella>`, o `document` per un file nella radice di `documents/`. L'etichetta dipende da come l'app organizza `documents/`: in sottocartelle per famiglia (`documents/<famiglia>/<md5-corto-del-path>__<nome>` → `document:testo`, `document:codice`…) o piatta (`documents/<md5-corto-del-path>__<nome>` → `document`); mai il percorso d'origine |
| `recupero/…` (dal 24/09/2026) — o il ponte `workfiles/_recupero-1777/…` | schede di sessione, di stirpe e di memoria come righe; tre `.tsv` come tabelle — vedi [il prefisso `recupero/`](#il-prefisso-recupero--contratto-r1) | `recupero:sessioni` · `recupero:stirpi` · `recupero:memorie` |
| `inventario/inventario-sessioni.tsv` | l'indice delle sessioni come testo, a pezzi da 4000 | `inventario` |
| `inventario/inventario-sessioni.json` | **non** si indicizza: lapide che dice se i suoi dati sono entrati da un'altra parte — vedi [le lapidi](#lapidi-cosa-non-entra-e-perché) | — |
| `MANIFEST.md` | la prosa del manifest, a pezzi | `manifest` |
| `MANIFEST.json` | **non** diventa testo: tre chiavi vanno nella scheda `meta` — vedi [il manifest](#il-manifest-nella-scheda-meta) | — |
| qualunque altro membro | lapide `membro-sconosciuto`: il bundle è cresciuto più dell'indexer | — |

Le righe di conversazione (da `sessions/`, `subagents/` e dai backup di sessione
trovati in `workfiles/`) e le righe delle schede di `recupero/` lasciano un
**avvistamento** (tabella `sightings`: uuid + percorso del membro). È l'unico legame
fra un uuid e il file da cui è arrivato — per esempio fra un messaggio e il
sessionId della sua sessione (`sessions/<sessionId>.jsonl`), o fra un sub-agente e
la sessione madre. I pezzi di log MCP, documenti, inventario e `MANIFEST.md` non ne
lasciano: il loro percorso sta nella chiave dell'uuid e, per i documenti, nella
prima riga del testo.

### Il prefisso `recupero/` — contratto R1

Fino al 24/09/2026 lo **stato** di ogni sessione, le **stirpi** (le sessioni che si
continuano l'una nell'altra: clone, `/clear`, compact…), gli **archi** fra sessioni
e le **memorie** scritte durante il lavoro viaggiavano solo dentro
`inventario/inventario-sessioni.json`, che l'indexer scartava come «ridondante». Con
lo zip cancellato dopo l'ingest, **arrivavano sulla VPS e sparivano**. E il sessionId
non era una colonna: nell'archivio non esisteva un'entità «sessione».

Il prefisso `recupero/` li porta in una forma che l'indexer legge, secondo un
contratto versionato (**R1**) scritto dalla parte che li produce (il file
CONTRATTO-RECUPERO.md dell'app). Solo `.md` e `.tsv`, mai json:

```
recupero/sessioni/<sessionId>.md          una scheda per ogni sessione consegnata nel bundle
recupero/stirpi/<id-stirpe>.md            una scheda per ogni stirpe che tocca il bundle
recupero/memorie/<k10>__<nome>.md         il contenuto di una memoria (k10 = md5 del PERCORSO d'origine)
recupero/sessioni.tsv                     una riga per sessione consegnata
recupero/archi.tsv                        una riga per arco che tocca una sessione consegnata
recupero/memorie.tsv                      una riga per memoria consegnata
```

**Le schede `.md`** cominciano con un front-matter fra due righe `---`, fatto di
righe `chiave: valore` (un valore per riga, niente YAML annidato), poi il corpo in
markdown, che è il testo da indicizzare. Tre chiavi sono obbligatorie: `contratto`
(deve valere `R1`), `tipo` (`sessione` · `stirpe` · `memoria`, coerente con la
cartella) e il campo che identifica la scheda (`sessionId` · `id` · `path`). Un
esempio di scheda di sessione (dati inventati):

```
---
contratto: R1
tipo: sessione
sessionId: 0f1e2d3c-4b5a-4968-8776-a5b4c3d2e1f0
titolo: sessione di prova
cwd: /percorso/del/progetto
first_ts: 2026-09-10T10:00:00.000Z
last_ts: 2026-09-10T10:05:00.000Z
last_uuid: <uuid dell'ultimo messaggio user/assistant>
file: sessions/0f1e2d3c-4b5a-4968-8776-a5b4c3d2e1f0.jsonl
stato: turno-chiuso
stato_fonte: transcript
stirpe: <id della stirpe>
stirpe_pos: 1
n_commit: 2
n_fili: 1
---
# sessione di prova

## Stato
…
## Ultime parole
…
```

Il corpo di una scheda di sessione porta **Stato**, **Ultime parole** (le ultime
dell'utente e dell'assistente, marcate `[verbatim]`), **Fili aperti**, **Commit**,
**Memorie scritte** e **Stirpe**. Quello di una stirpe porta una riga per membro e
una per arco, con i sessionId **interi** (così un sid, o i suoi primi 8 caratteri,
trova l'arco con FTS). Quello di una memoria è il testo della memoria così com'è.

**I `.tsv`**: prima riga = intestazione, campi separati da TAB, nessun TAB né
a-capo nei valori. Le colonne si leggono **per nome**.

**Versioni.** Un campo in più nel front-matter, o una colonna in più in coda a un
`.tsv`, non cambia la versione: l'indexer li ignora. Un campo tolto, rinominato o di
significato diverso è un contratto **R2**, e questo indexer lo rifiuta con una
lapide che lo dice (non lo legge a metà).

### Il ponte `workfiles/_recupero-1777/`

L'app sceglie la radice leggendo `BUNDLE_PREFISSI_INDICIZZATI` dalla **sua** copia
dell'indexer: se quella copia non conosce ancora `recupero`, mette gli stessi file
sotto `workfiles/_recupero-1777/` (il «ponte», livello 0 del contratto), che anche un
indexer vecchio legge — come testo. Il `MANIFEST.json` dice quale radice è stata
usata e perché.

**Per questo indexer il ponte è un alias di `recupero/`**: stessa lettura, tabelle
comprese. Le righe escono **identiche** da una radice o dall'altra: etichette
`recupero:*`, uuid, testo e avvistamenti usano la forma canonica `recupero/…`, così
lo stesso contenuto arrivato dalle due strade non raddoppia (verificato: lo stesso
bundle dalle due radici dà lo stesso DB, date d'ingest a parte). Le **lapidi**,
invece, citano il nome vero nello zip, che è quello che chi le legge cerca.

### Le schede diventano righe

| scheda | `project` | `sender` | `uuid` | `ts` | `parent_uuid` |
|---|---|---|---|---|---|
| sessione | `recupero:sessioni` | `recupero` | `_uid("recupero", membro, idx)` per ogni pezzo | `last_ts` **+ (idx+1) ms** | pezzo 0: **`last_uuid`** (l'ultimo messaggio della sessione); gli altri: il pezzo precedente |
| stirpe | `recupero:stirpi` | `recupero` | `_uid("recupero", membro, idx)` | `last_ts` se c'è, altrimenti la data del membro nello zip; + (idx+1) ms | pezzo 0: nessuno; gli altri: il pezzo precedente |
| memoria | `recupero:memorie` | `memory` | `_uid("recupero-memoria", path)` — **una** riga | `mtime` | nessuno |

`_uid(...)` è lo sha1 delle parti (l'uuid deterministico dell'indexer), e `membro`
è sempre la forma canonica `recupero/…`. Ne seguono quattro proprietà:

- **La scheda è una foglia del thread.** Il pezzo 0 di una scheda di sessione pende
  dall'ultimo messaggio della conversazione. `get_conversation` però la trova **per
  nome del membro** (`recupero/sessioni/<sid>.md`), non risalendo `parent_uuid`: i
  cloni condividono gli uuid, e la scheda di un clone appesa a un messaggio comune
  finiva in coda alla chat sbagliata (misurato il 26/09/2026). Da qualunque messaggio
  della sessione si arriva alla scheda, e dalla scheda a tutta la chat.
- **La scheda viene dopo l'ultimo messaggio.** `get_conversation` ordina per
  `(ts, uuid)`: con lo stesso ts dell'ultimo messaggio, l'ordine lo deciderebbe lo
  sha1. Per questo il pezzo `idx` ha `last_ts` + (idx+1) millisecondi, scritto in ISO
  con `Z` e i millesimi (`2026-09-10T10:05:00.000Z` → `…00.001Z`, `…00.002Z`). Se
  `last_ts` non ha i millesimi si parte dal **secondo dopo** (`…05:00Z` →
  `…05:01.000Z`), perché come stringa `…00.001Z` ordinerebbe *prima* di `…00Z`. Un
  formato che l'indexer non riconosce resta com'è: non si inventa un tempo.
- **Pezzi da 8000 caratteri.** Una scheda di sessione (~4 KB per contratto, 4,5 KB
  misurati su una vera) resta in una riga sola; una stirpe lunga si spezza.
- **Il testo indicizzato comincia con `[<membro>]`**, come i documenti del bundle:
  il membro porta il sessionId, che così si trova con FTS anche quando il corpo non
  lo ripete.

Tutte le righe delle schede hanno **`ts_source='data-export'`**: una scheda è una
**fotografia** (cambia fra un bundle e l'altro, e la versione uscente va in
`revisions`), non un evento detto una volta. Chi calcola il «più recente» di un
archivio filtra in negativo (`WHERE ts_source <> 'data-export'`), quindi le schede
non lo spostano. **`speaker` è `unknown`** (una scheda non ha un mittente) e
**`voice` è `unknown` con la bandiera `scheda_recupero`**: la scheda cita parola per
parola le ultime frasi dell'utente, e classificarla come testo incollato (i suoi
titoli e grassetti la farebbero uscire `pasted_ai`) sarebbe il falso positivo più
caro. Le memorie restano all'euristica, come le memorie di claude.ai. Ogni riga
lascia un **avvistamento** col membro canonico.

**Una scheda riscritta con meno pezzi non lascia orfani.** Se la versione nuova di
una scheda (o di una memoria) ha meno pezzi di quella già nel DB, le righe in più
**dello stesso membro** (trovate dai suoi avvistamenti, e solo con la stessa
etichetta) escono da `messages`, dall'FTS e dagli avvistamenti; la loro ultima
versione resta in `revisions`, come per ogni riga riscritta. Una memoria cambiata
fra due bundle è la stessa riga con testo nuovo: la versione vecchia va in
`revisions`, niente doppione.

### Le tabelle `sessioni`, `archi`, `memorie`

I tre `.tsv` **non** diventano testo: riempiono tre tabelle, una riga per riga del
file (`INSERT OR REPLACE` sulla chiave, con la data d'ingest). Le colonne sono quelle
del contratto, nello stesso ordine:

**`sessioni`** — chiave `(sessionId, file)`. Una riga per **file** consegnato: una
sessione in collisione ha più **filoni** con lo stesso `sessionId`
(`sessions/<sid>.jsonl`, `sessions/<sid>__f2.jsonl`…), e ciascuno ha la sua riga. Fino
alla 0.51.1 la chiave era il solo `sessionId` e ne restava uno (misurato sul primo
bundle vero: 1.300 righe per 1.303 schede). Una riga con `file` vuoto lascia la lapide
`recupero-tsv-fuori-contratto`, come una con `sessionId` vuoto.

| colonna | cosa contiene |
|---|---|
| `sessionId` | l'uuid intero della sessione |
| `titolo` | il titolo (custom-title o primo messaggio, una riga) |
| `cwd` | la cartella di lavoro principale |
| `first_ts` · `last_ts` | primo e ultimo timestamp di conversazione (ISO UTC, `Z`) |
| `last_uuid` | l'uuid dell'ultimo record user/assistant della copia consegnata — il padre della scheda |
| `file` | il membro dello zip con la conversazione (`sessions/<sid>.jsonl`, `__fN` per i filoni) |
| `stato` · `stato_fonte` | dove si è fermata la sessione, e da quale fonte lo si sa (processo / job / transcript) |
| `stirpe` · `stirpe_pos` | l'id della stirpe e la posizione della sessione (vuoti se è sola) |
| `n_commit` · `n_fili` | quanti commit e quanti fili aperti porta |
| `ingest_date` | quando è entrata (o è stata riscritta) |

**`archi`** — chiave `(da, a, relazione, via)`, la stessa della tabella `archi`
dell'inventario dell'app: lo stesso arco visto da due bundle è UNA riga.

| colonna | cosa contiene |
|---|---|
| `da` · `a` | i due sessionId |
| `relazione` | che legame è (per esempio `clone`, `continua`) |
| `via` | da quale segnale è stato ricostruito |
| `livello` · `prova` · `voce` | quanto è forte, la prova, chi lo afferma |
| `peso` | un numero (REAL) |
| `chiusura` | `1` se l'arco conta per la stirpe (INTEGER: `chiusura=1` trova le righe) |
| `bundle_scan` · `ingest_date` | quando l'app l'ha calcolato, quando è entrato |

**`memorie`** — chiave `path`.

| colonna | cosa contiene |
|---|---|
| `path` | il percorso d'**origine** della memoria (non il membro) |
| `sistema` · `livello` | quale sistema di memoria, e come è stata riconosciuta (strutturale · per-nome) |
| `md5` · `mtime` | impronta e data di modifica (ISO UTC, `Z`) |
| `scritta_da` | i sessionId che l'hanno scritta, separati da virgola |
| `membro` | il membro `recupero/memorie/…` che porta il testo (la riga in `messages`) |
| `ingest_date` | quando è entrata |

Le tre tabelle sono `CREATE TABLE IF NOT EXISTS`: **ogni** DB le riceve, vuote, al
primo ingest fatto con un indexer di questa versione (anche un export claude.ai),
e resta leggibile dalle versioni precedenti. Un DB mai re-ingerito da allora non le
ha: è la differenza che i tool `get_session` e `get_stirpe` dichiarano.

### Il manifest nella scheda `meta`

`MANIFEST.json` non diventa testo (la sua prosa la porta già `MANIFEST.md`), ma tre
sue chiavi vanno nella scheda `meta` del DB, in json:

| chiave in `meta` | dal manifest | a cosa serve |
|---|---|---|
| `bundle_generated` | `generated` | quando è stato fatto il bundle: data gli altri due valori |
| `bundle_previsione_ingest` | `previsione_ingest` | quante righe l'app si aspetta in tabella (anche per prefisso): il metro del collaudo, ora confrontabile dentro il DB |
| `bundle_recupero` | `recupero` | versione del contratto, radice usata (`recupero/` o il ponte) e perché, quante schede e righe `.tsv` |

La scheda parla dell'**ultimo** bundle letto: una di queste chiavi che il manifest
nuovo non porta viene **tolta**, perché resterebbe a parlare per un bundle che non
l'ha detta. Il membro lascia la lapide `manifest-in-meta`, che dice dov'è finito; un
json illeggibile lascia `manifest-illeggibile`, e l'ingest delle sessioni prosegue.

### Lapidi: cosa non entra e perché

Un membro che non entra **non sparisce**: lascia una lapide nella tabella `skipped`,
con un motivo (`reason`) e un dettaglio (`detail`) che comincia col nome del membro e
dice il perché.

| `source` | `reason` | quando |
|---|---|---|
| `bundle` | `membro-sconosciuto` | un membro (anche dentro `recupero/`) che l'indexer non sa leggere: un `count(*)` su questo motivo dice se il bundle è cresciuto più dell'indexer |
| `bundle` | `manifest-in-meta` | `MANIFEST.json` letto: tre chiavi in `meta`, il resto non indicizzato |
| `bundle` | `manifest-illeggibile` | `MANIFEST.json` non è json, o non è un oggetto |
| `bundle` | `non-indicizzato-ridondante` | l'inventario json, quando il bundle ha `recupero/` (o il ponte): i suoi dati sono entrati da lì |
| `bundle` | `non-indicizzato-senza-recupero` | l'inventario json, quando il bundle NON ha `recupero/` né il ponte: stirpi, archi e memorie di quel bundle **non** sono nell'archivio (e lo zip è stato cancellato) |
| `bundle-recupero` | `recupero-senza-front-matter` | una scheda senza il primo `---`, o con un front-matter che non si chiude |
| `bundle-recupero` | `recupero-front-matter-malformato` | una riga del front-matter senza `:` — il formato è rigido apposta |
| `bundle-recupero` | `recupero-contratto-ignoto` | `contratto` assente o diverso da `R1` (per esempio un `R2` che questo indexer non legge ancora): la scheda non entra |
| `bundle-recupero` | `recupero-fuori-contratto` | `tipo` incoerente con la cartella, o manca il campo che identifica la scheda |
| `bundle-recupero` | `recupero-tsv-fuori-contratto` | un `.tsv` la cui intestazione non ha una colonna del contratto (il file intero non entra: niente tabelle riempite a metà), oppure una sua riga con un numero di campi sbagliato o con la chiave vuota (salta solo quella riga, col numero di riga) |
| `bundle-workfiles` | `non-testo`, `pdf-*`, `ocr-*`, `zip-*`, `membro-oltre-tetto`, … | un file di lavoro che non ha testo da leggere, o che l'OCR / l'apertura non ha potuto leggere |
| `bundle-documents` | gli stessi di `bundle-workfiles` | lo stesso, per un membro di `documents/` |
| `claude-code` | `non-message`, `no-uuid-o-ts`, `empty`, `non-dict`, `righe-non-json` | un record di una sessione che non è un messaggio, non ha uuid o ts, è vuoto, non è un oggetto JSON; oppure righe del file che non si leggono come JSON (una lapide sola, col loro numero) |

```sql
-- che cosa non è entrato da questo DB, per motivo
SELECT source, reason, count(*) FROM skipped GROUP BY 1, 2 ORDER BY 3 DESC;
```

## Gestire i DB — lista ed eliminazione

La pagina mostra per ogni DB la **scheda completa**: ruolo, descrizione, messaggi,
etichette distinte (le "provenienze": titoli chat, `project:<nome>`,
`design:<nome>`…), le etichette principali, la dimensione su disco, l'ultimo
aggiornamento e lo stato dell'indice **per senso** (allineato, da aggiornare, nessun
indice…, con la cura se serve). Sopra la tabella, «Caricamenti» dice lo stato dei lavori
d'indicizzazione in coda.

Il bottone **Elimina** (con conferma) rimuove il DB: la ricerca su quell'archivio
smette subito (archive-mcp se ne accorge da solo, scan-mode) e l'azione finisce
nell'audit. È **irreversibile** — per *resettare* un archivio (es. ricaricarlo
da zero dopo che la fonte è cambiata): elimina e ricarica la fonte con lo
stesso nome DB. Lista ed eliminazione sono disponibili anche dalla **Mini App**
(tab Archivio).

## Cercare — i tool MCP

`archive-mcp` espone **19 tool** via MCP (usabili dal connettore claude.ai e
dalla Mini App). Tutti passano dalla redazione in uscita descritta sopra.

Dalla 0.73.0 ogni tool ha un titolo e le annotazioni MCP: sono tutti di sola lettura tranne
`set_description` e `set_ruolo`, che sovrascrivono i metadati di un DB (distruttivi e
idempotenti). Le descrizioni stanno sotto i 2048 caratteri che Claude Code legge, le
spiegazioni dei parametri stanno nello schema, e le regole che contano sono anche nelle
`instructions` del server. Il primo collegamento dopo l'aggiornamento può chiedere di
nuovo il permesso sui tool.

| Tool | Cosa fa |
|---|---|
| `search(query, db_name, limit, …)` | ricerca FTS5; ritorna `{db, uuid, project, ts, rank, snippet, speaker, voice, snapshot}` (`speaker` e `voice` dalla 0.80.0: chi ha scritto la riga e di chi è la voce, vedi sotto). Sulla ricerca in **tutti** i DB lo stesso uuid arriva **una volta**, con `anche_in` per gli altri archivi che lo contengono (niente limit sprecato in fotocopie). Filtri `since`/`until`, `project`, `speaker`, `voice`, `campi` (sotto). `limit` va da 1 a 200: sotto 1 è un errore che lo dice (prima `-1` perdeva in silenzio l'ultimo risultato), sopra 200 si taglia |
| `search_ibrida(query, db_name, limit, query_fts, …)` | ricerca **per senso**: FTS5 + vettori fusi (RRF). Serve quando ricordi il senso e non il lessico; richiede il modello di embedding e un indice `<db>.vec.db` sul volume. Dove l'indice manca cerca solo per parole e **lo dice** (`modo`, `modi`; fino alla 0.98.59 quel DB non lo guardava). Accetta `campi` e, dalla 0.62.1, `speaker` come `search` (il filtro vale per tutte e due le liste). Dalla 0.64.0 accetta fino a 3 `riformulazioni`, fuse nella stessa top-k. Dalla 0.65.0 lo snippet è di 64 token; dalla 0.90.0 al suo posto arriva di default `passaggio` (120 parole, fino a 400; `0` = lo snippet corto), il punto del testo intero dove la domanda è più fitta. Vedi [RICERCA-IBRIDA.md](RICERCA-IBRIDA.md) |
| `count(query, db_name, …)` | quanti messaggi corrispondono (non limitato): `{total, per_db}`; se un termine **collassa** aggiunge `warnings`. Stessi filtri di `search`, `campi` compreso |
| `check_term(term, db_name, ruoli)` | diagnostica se un termine con un carattere non alfanumerico in testa o in coda (`C++`, `C#`, `g++`, `.NET`) è ricercabile o **collassa** su un token più corto — chiede all'indice, non alla doc |
| `get_context(uuid, db_name, before, after, max_chars)` | i messaggi **attorno** a un risultato, col **contenuto pieno**; sulle sessioni Claude Code i vicini vengono dal **file di sessione** (la riga cercata lo dice in `vicini_da`); altrove, se il messaggio è in un thread, dallo **stesso thread** (arco `parent_uuid`), non dalla sola vicinanza temporale. `max_chars` (0 = intero) tronca ogni riga **dichiarandolo nel testo** — sui messaggi-hub giganti il payload pieno uccideva la connessione. Una riga **senza testo** (un tool_use, l'output di un comando) porta anche **`tools`**, le azioni che sono il suo contenuto (dalla 0.52.0: prima arrivava vuota), troncato da `max_chars` come il testo |
| `get_conversation(uuid, db_name, limit, max_chars)` | il **thread intero** che contiene l'uuid (albero `parent_uuid`, antenati + discendenti, in ordine `(ts, uuid)`) — per **leggere una chat** dall'inizio alla fine, non solo la finestra ±N; `max_chars` e `tools` come in `get_context`. Sulle sessioni Claude Code è il **file di sessione** intero (`conversazione_da`), e coi bundle con `recupero/` la scheda della sessione esce **in coda**. Oltre `limit` righe (200) torna una finestra che contiene sempre l'uuid chiesto e la scheda, dichiarata nel campo `finestra` della riga del match |
| `get_many(uuids, db_name, max_chars)` | dalla 0.80.0: le righe **intere** di più messaggi (fino a 50) in **una** chiamata, nell'ordine chiesto, con `speaker`, `voice` e `tools`; `mancanti` dice gli uuid che nessun DB ha. Dopo una ricerca sostituisce un `get_context` per ogni risultato. `max_chars` vale 4000 di default (0 = intere). Come `get_context`, senza `db_name` guarda negli archivi aperti (non nei riservati), prima i primari; lo stesso uuid in più DB torna una volta, con `anche_in` |
| `precedenti(tema, giorni, limit, …)` | dalla 0.80.0: **«l'hai già detto?»** (#281). Cosa ha scritto il **proprietario** su un tema fino a `giorni` fa (default 7; 0 = fino a oggi): è `search_ibrida` con `speaker='human'`, raggruppata per `project` (`gruppi`: `{project, db, n, primo_ts, ultimo_ts, righe}`). Vedi sotto |
| `temi(dal, al, limit)` | dalla 0.94.0: **«di cosa si è parlato?»** quando non sai cosa cercare. La mappa degli argomenti: parole tipiche, quanti scambi, mesi, fonti ed esempi da leggere con `get_many`. Dice su quali DB è calcolata (`perimetro`) e quanti temi sono nascosti (`nascosti`). Vedi sotto. |
| `delta(vecchio, nuovo, limit, project)` | dalla 0.84.0: **cosa è cambiato fra due fotografie** dello stesso account (due export claude.ai), per uuid: righe **sparite** (chat cancellate), **nuove** e **cambiate** (stesso uuid, testo diverso), contate per `project`, con gli esempi più recenti di ciascun tipo. `uuid_condivisi` dice quanti uuid i due DB hanno in comune: se è bassa gli uuid non sono stabili fra le due fonti (un export fatto con un altro strumento, i workfile) e il delta non vale. Budget di 40 s: oltre torna `parziale`; `project` restringe. Misurato l'11/10 sui canarini del 07/09: fra due export a sette settimane di distanza (8,8 s) un progetto ha 2 righe sparite e un altro 3; fra un export fatto con un altro strumento e l'ultimo gli uuid condivisi sono lo 0% e la nota lo dice |
| `get_session(sessionId, db_name, limit, max_chars)` | tutto ciò che l'archivio sa di **una sessione** Claude Code: la riga di `sessioni`, la **scheda**, i messaggi della conversazione, gli archi, la stirpe — vedi [Sessioni e stirpi](#sessioni-e-stirpi--get_session-e-get_stirpe) |
| `get_stirpe(sessionId, db_name, limit, max_chars)` | la **stirpe** di una sessione: la chiusura sugli archi con `chiusura=1`, coi dati di ogni membro — vedi [Sessioni e stirpi](#sessioni-e-stirpi--get_session-e-get_stirpe) |
| `list_projects(db_name, top)` | le etichette `project` con i conteggi — per **navigare** l'archivio, non solo cercarlo |
| `archive_stats(db_name)` | istogramma dei messaggi per **anno** — *quando* l'archivio è fitto, da sapere prima di cercare. La **prima** chiamata su un DB scandisce tutto (decine di secondi su archivi grandi); le successive sono **memoizzate per snapshot** |
| `list_databases(schede)` | i nomi dei DB caricati; con `schede=true` ogni voce porta la sua carta d'identità (**ruolo**, righe, intervallo date, descrizione) — la scelta del DB è il primo bivio di ogni ricerca |
| `describe_databases()` | scheda per DB: righe, intervallo date, etichette, **snapshot** (freschezza), **description**, **ruolo**, **voci** (quante righe per `voice`) |
| `check_integrity(db_name)` | integrità degli archivi, `{per_db: {nome: {esito, dettaglio}}}`: `ok` · `sporco` (un `-journal` o un `-wal` caldo: un caricamento sta scrivendo, o lo scrittore è morto a metà; negli altri tool quel DB viene saltato: `count`, `check_term`, `search_ibrida`, `precedenti` lo dichiarano in `saltati`, e `get_many` quando qualche uuid resta fra i `mancanti`; `search` e gli elenchi lo saltano e lo scrivono solo nel log del server) · `corrotto` · `non_misurabile` · `non_misurato` (su tutti i DB c'è un budget di 20 s: quelli oltre lo dichiarano invece di far morire la chiamata). Costa una scansione per DB: da chiamare quando un risultato sembra strano, non a ogni ricerca |
| `set_description(db_name, description)` | scrive/aggiorna la **descrizione** dell'archivio (tocca la scheda, mai i messaggi) |
| `set_ruolo(db_name, ruolo)` | dichiara il **ruolo** dell'archivio a vocabolario chiuso — vedi sotto |

**`campi` — cercare nelle parole o anche nelle azioni (dalla 0.54.0, #273).** Per
default `search`, `count` e `search_ibrida` cercano **ovunque**: nel testo, nelle azioni
(`tools`: il comando lanciato, il file scritto da un Edit, l'output di un Read) e negli
allegati. È voluto, perché le azioni sono contenuto: è lì che si trova il file toccato o
il comando dato. Ma con `sort='newest'` il codice diventa rumore in prima posizione. Il
05/09 una ricerca sul «libro» restituiva per prima una fixture di test dell'indexer («il
libro è al capitolo 81»): un dato finto e plausibile. Misurato il 26/09 sul primario: su
14 righe con quella frase, 12 hanno il testo vuoto e la frase nelle azioni. Con
**`campi='testo'`** la ricerca guarda solo le parole (la colonna `content`): è il filtro
per il «più recente» e per «chi ha detto cosa». In `search_ibrida` il ramo vettoriale
tiene allora solo le righe che hanno parole, perché un vettore non dice se ha colpito il
testo o le azioni. Un valore diverso da `tutto`/`testo` è un errore, non un ritorno
silenzioso al default.

**Chi parla, su ogni riga (dalla 0.80.0, P5).** La regola del server dice che una citazione
non è un fatto finché non sai chi parla, ma fino alla 0.79 le righe di `search`,
`search_ibrida` e `get_context` non lo dicevano: per saperlo si rifaceva la ricerca con
`speaker='human'`. Ora ogni riga porta **`speaker`** (chi l'ha inviata: `human`,
`assistant`, `tool`, `system`, `other`, `unknown`) e **`voice`** (di chi è la voce, una
stima: `own`, `pasted_ai`, `pasted_transcript`…), anche in `get_conversation` accanto a
`sender` e in `get_many`. Un campo che la fonte non dice non compare: una riga mai
classificata, o un DB v1 senza quelle colonne, non riceve un valore inventato.

**`temi` — la mappa degli argomenti (dalla 0.94.0).** La ricerca risponde a «trova X»; la mappa a
«di cosa ho parlato a settembre?». Non calcola vettori: raggruppa quelli dell'indice per senso, per
**scambio** (un tuo messaggio più le risposte che lo seguono), e il job notturno la tiene aggiornata
sui DB che scegli in `ARCHIVE_TEMI_DB`. Spenta se è vuota. Le etichette sono parole calcolate dalla macchina: dicono
di cosa parla un tema, non cosa è stato deciso. Ogni ricalcolo riparte dai centri del precedente, quindi i
temi restano gli stessi, e un argomento nuovo con almeno 15 scambi fa nascere un tema.
Se in `ARCHIVE_TEMI_DB` metti un DB **riservato** (o dal ruolo che non si legge), ogni tema che contiene anche un solo suo
scambio nasce «da guardare» e non esce finché non lo marchi tu (dalla 0.98.38; prima un tema lontano dalle ancore usciva libero).
Il tuo «Libero» su un tema così ricorda quali archivi riservati la pagina ti mostrava quando l'hai premuto: se il tema ne tocca uno in più
(o ne tocca uno per la prima volta, dopo che l'avevi liberato quando era solo tecnico), torna «da guardare».

I **temi personali** non escono da soli. Un tema che somiglia a vita privata, salute, lavoro cercato o soldi
(confronto con frasi fisse, sullo stesso modello, senza LLM esterni) nasce «da guardare»: resta nascosto finché
non decidi in `/admin/temi`, dove puoi anche marcare riservato qualunque altro tema. Riservato nasconde il tema
dalla mappa, **non** i messaggi: restano nell'archivio e nelle ricerche. Il segnale è un'euristica e può sbagliare nei
due sensi, per questo decidi tu; anche per questo la mappa dichiara sempre quanti temi ha nascosto.

**`precedenti` — «l'hai già detto?» (dalla 0.80.0, #281).** L'archivio sa cose che il
proprietario non ricorda di sapere: il caso che ha fatto nascere la #281 è un piano di
lavoro rifatto da capo a settembre, che era già scritto a maggio. `precedenti(tema)` cerca
per senso **le sue parole** su quel tema e le raggruppa per chat o progetto, in ordine
della riga migliore di ogni gruppo, con il primo e l'ultimo `ts`. La finestra finisce
`giorni` fa (default 7) perché il filone di questi giorni non è un precedente. Il
personale resta fuori perché il perimetro di default non tocca il `riservato`. Due cautele,
dette anche nella descrizione del tool: `speaker='human'` dice chi ha **inviato** il
messaggio, non di chi è la voce (una riga con `voice='pasted_ai'` è materiale incollato,
e prima di citarla serve `get_context`), e zero gruppi non provano un'assenza. Dove un DB non
ha un indice per senso `precedenti` cerca solo per parole, e lo dice in `modi` e in `nota`.

### Il `ruolo` di un archivio — instradare senza leggere la prosa

Con molti DB caricati, «quale archivio interrogare» è la prima domanda di ogni
ricerca. Finché la risposta vive solo dentro la `description` — «★ primario»,
«⚠️ superato, usare quell'altro» — è scritta in una lingua che un umano legge e
un client no: **una regola per la macchina scritta in prosa riesce a metà, e in
silenzio.** Il campo `ruolo` la rende leggibile.

| valore | vuol dire |
|---|---|
| `primario` | la fonte **corrente** di quel versante: se non scegli, è lei che deve rispondere |
| `fotografia` | versione più **vecchia** dello stesso versante, tenuta per la storia: si cerca qui quando interessa com'*era* |
| `riscontro` | non si interroga per **trovare** ma per **verificare**: ridondanza voluta, gemelli re-ingeriti con un indexer diverso, DB-sonda con un caso-noto-che-deve-riuscire |
| `riservato` | materiale personale: fuori dai compiti tecnici senza richiesta esplicita. Dalla 0.74.0 la ricerca senza `db_name` lo **salta**; nominandolo si interroga. È una **dichiarazione, non un lucchetto**: chi ha accesso al server lo legge |
| `non dichiarato` | **nessuno si è pronunciato** su quel DB. Non è «poco importante», e non va indovinato dal nome: è il valore che si legge quando `set_ruolo` non è mai stata chiamata (o quando la dichiarazione è stata ritirata passando `""`) |
| `illeggibile` | non è una dichiarazione: è ciò che si legge quando il ruolo **non si è potuto leggere** e non lo si conosceva (file bloccato o rovinato). Il DB resta **fuori** dalla ricerca senza `db_name`: non sapere il ruolo non può far entrare un DB riservato. Lo dicono `count` col perimetro di default (fra i non contati, col perché) e `search_ibrida` e `precedenti` (in `fuori_perimetro`); `search` e `check_term` non lo nominano. Nella **scheda** (`describe_databases`, `list_databases(schede=True)`) un DB che non si è potuto leggere lì ha `non_letto: true` e zero righe, che in quel caso non vogliono dire «vuoto» (dalla 0.98.39 il ruolo della scheda è `illeggibile` e la scheda si rilegge al giro dopo; prima diceva «non dichiarato») |

> **Il ruolo decide dove si cerca (dalla 0.74.0, cura B della #278).** Senza `db_name`,
> `search`, `search_ibrida`, `count`, `check_term` e `precedenti` guardano i **primari** e i
> **non dichiarati**: su un'installazione dove nessuno ha dichiarato niente non sparisce
> nulla. Fotografie e riscontri si riaprono col parametro `ruoli` (`'fotografia'`,
> `'riscontro, fotografia'`); il riservato solo nominandolo, con `db_name` o in `ruoli`
> (`'riservato'`). `ruoli='tutti'` apre ogni DB; **se apre anche i riservati lo decidi tu**
> (dalla 0.98.38). Di fabbrica **no**: «tutti» apre ogni DB tranne i riservati, che si aprono
> solo nominandoli (e resta fuori anche un DB dal ruolo `illeggibile`, che potrebbe esserlo).
> Con `ARCHIVE_TUTTI_APRE_I_RISERVATI=1` nel `.env` apre anche quelli (apre solo un sì scritto
> per intero: `1`, `true`, `yes`, `si`, `sì`; un valore vuoto o scritto male lascia chiuso, e
> all'avvio il log del servizio dice quando è acceso). **Fino alla 0.98.37
> «tutti» li apriva sempre**: se lo usavi per cercare anche nel riservato, aggiungi quella riga.
> Vale la stessa regola per **navigare**: `list_projects` e `archive_stats` senza `db_name` non
> scorrono i riservati né i DB dal ruolo `illeggibile` (dalla 0.98.38; prima davano anche i nomi dei loro progetti). Lo stesso vale per `get_session` e `get_stirpe`: senza `db_name` la sessione si cerca solo negli archivi aperti, e il «non trovata» nomina quelli non cercati (dalla 0.98.41, H107; prima avrebbero dato la scheda di una sessione che sta in un riservato). E per le letture per uuid, `get_context`, `get_conversation` e `get_many`: senza `db_name` guardano negli archivi aperti (fotografie e riscontri compresi), non nei riservati; un uuid trovato in un riservato si rilegge ripassando il `db` del risultato, e se un archivio non è stato guardato la risposta lo nomina (`ArchivioNonCercato`, o `non_cercati` in `get_many`) invece di dire «non c'è» (dalla 0.98.41, H108). Il rifiuto è lo stesso per un uuid che nel riservato c'è e per uno che non esiste: non dice che cosa c'è dentro. **`ARCHIVE_TUTTI_APRE_I_RISERVATI` qui non conta**, come per `list_projects`: queste letture non hanno un «tutti», e anche con l'impostazione aperta un riservato si legge solo passando il suo nome. «Tutti» è la parola che un
> modello sceglie quando vuole essere scrupoloso in un compito tecnico, non quando ha deciso
> di aprire materiale personale: per questo è un'impostazione e non un'abitudine. Si legge
> all'avvio del servizio (dopo averla cambiata: `vps1777 up`, che ricrea archive-mcp col `.env` nuovo; `vps1777 update` non basta se la versione è già l'ultima, e un riavvio del contenitore non rilegge il `.env`).
> È un **cambio di contratto** e cambia il significato di uno zero: «0 sui primari» non è
> «0 ovunque». Per questo `count`, col perimetro di default, aggiunge `anche_fuori`
> (`{db: n}`, i match nelle fotografie e nei riscontri) e `search_ibrida` dice in
> `fuori_perimetro` quali DB ha lasciato fuori. Dalla 0.81.0 `search_ibrida` e `precedenti`
> dicono anche in `senza_indice` quali DB **del perimetro** non hanno un indice per senso; dalla
> 0.98.60 lì cercano per parole, e `modi` dice come hanno cercato in ogni DB. `get_context`, `get_conversation` e
> `get_many` leggono per uuid: senza `db_name` guardano negli archivi aperti (anche fotografie e
> riscontri), **non nei riservati** (dalla 0.98.41; prima guardavano tutti i DB).

> **Concorrenza.** Il server serve **2 ricerche alla volta** (`search`,
> `search_ibrida`, `count`, `archive_stats`, `delta`, `get_session`, `get_stirpe`; `precedenti`
> passa da `search_ibrida`): le
> richieste in più si mettono in coda da sole invece di morire in timeout. Chi
> orchestra più chiamate le raggruppi a coppie.

> **Il budget di tempo (dalla 0.81.0, P3).** Il proxy del gateway chiude la lettura a 60 s,
> e il 10/10 `count` ha impiegato 41 s a cache fredda (0,7 s a cache calda sugli stessi DB).
> `count` e `check_term` si fermano a **40 s**, `search_ibrida` a **30 s**: un
> `progress_handler` di SQLite interrompe anche una query full-text sola, i DB non guardati
> vanno in `saltati` con
> `ramo: "budget"` e il `db_name` per rilanciare, e il risultato porta **`parziale: true`**.
> In `count` il tempo che resta va ad `anche_fuori`, e `anche_fuori_non_contati` elenca i DB
> fuori dal perimetro non contati, per budget o perché non si leggono; dalla 0.98.36
> `anche_fuori_perche` (`{db: motivo}`) dice di ognuno quale dei due: «budget… rilancia con
> db_name=…», «non si legge: …», in scrittura adesso, o il ruolo che non si è potuto leggere. `search` non ha budget:
> misurata al massimo a 3,6 s, e la sua lista non avrebbe dove dire «parziale». La ricerca
> dei vicini di sqlite-vec invece **non** si interrompe a metà (è codice C in una tabella
> virtuale: 8 s per una ricerca su 452.000 vettori, misurato l'11/10), per questo
> `search_ibrida` ha un budget più corto e controlla l'ora prima di ogni ricerca, non solo
> fra un DB e l'altro (dalla 0.81.1). Un file
> `.db` illeggibile nella cartella (SQLite: «file is not a database») non rompe più la
> ricerca per tutti: gli altri rispondono. `count`, `check_term` e `search_ibrida` lo dicono
> in `saltati`; `search` lo salta e lo scrive solo nel log del server.

> **Fonti senza thread.** Sui documenti chunked (pdf/memory), sui messaggi Telegram
> (una riga per messaggio, senza catena) e sui DB storici `parent_uuid` è vuoto: lì
> `get_conversation` ripiega sull'ordine lineare dello stesso `project` (una finestra
> attorno all'uuid chiesto, se il project supera `limit`) e `get_context`
> sull'adiacenza temporale. La
> ricostruzione fedele dell'ordine dei chunk (colonna `seq`) è un passo
> **evolutivo dichiarato**, fuori scope oggi.

> **Sessioni Claude Code: il file, non la catena.** Nei transcript di Claude Code
> ogni record punta al precedente, anche quando il precedente è un record che
> l'indexer non tiene (la durata di un turno, un allegato vuoto, un messaggio di
> soli metadati). Nel DB quel genitore manca: sul primario del 24/09/2026 mancava
> per **82.876 righe su 260.072 (32%)**, e il thread di un messaggio si riduceva
> spesso al messaggio stesso — `get_context` restituiva solo lui. Dal 26/09 i due
> tool, per le righe viste in un file `sessions/` o `subagents/` (tabella
> `sightings`), usano **quel file**: la conversazione vera, senza buchi e senza le
> altre sessioni parallele dello stesso project. Più copie dello stesso uuid (i
> filoni `__fN`): vince il file principale.
>
> **Dalla 0.62.0 la catena si riallaccia all'ingest**: una riga il cui genitore è un
> record non tenuto risale fino al primo antenato tenuto (o alla radice). Misurato su 47
> sessioni di un PC: il genitore mancante è sceso dal **40,3%** delle righe a **5 righe
> su 132.912**. Vale per ciò che si ingerisce da qui in avanti. I DB già scritti restano
> com'erano, perché la tabella `skipped` non conserva i genitori degli scarti: li cura
> solo un nuovo ingest del bundle. I due tool continuano a leggere il file di sessione,
> quindi per chi cerca non cambia niente; cambia per chi legge il DB a mano o cammina
> `parent_uuid`.

**Sintassi della query FTS5** (le stesse regole sono nella docstring che il
modello legge prima di cercare):

- Operatori **in MAIUSCOLO**: `AND`, `OR`, `NOT`, `NEAR(a b, 5)` — in minuscolo
  diventano termini.
- Nessuno stemming, quindi **doppia lingua**: `errore OR error`.
- Famiglie di nomi col **prefisso**: `palant*` (i numeri attaccati non si
  separano: `1777` non trova `N1777`).
- Termini con caratteri speciali (`- . / @ : # '`) **tra virgolette**:
  `"flutter-elinux"`, `"0.7.9"`. In modalità *smart* (default) il server li quota
  da sé, compresi i due punti (`errore:grave`, un URL): dalla 0.63.0 `parola:` resta
  un filtro di colonna solo se la parola è una colonna vera (`project:`, `content:`,
  `ts:`, `uuid:`, `tools:`, `attachments:`); con `raw=true` la query passa intatta (per NEAR/parentesi complesse).
  **Ma il quoting non basta per il suffisso** — vedi il riquadro sotto.
- `sort`: `rank` (rilevanza, default), `newest`, `oldest`. Filtri `since`/`until`
  (ISO) e `project` (etichetta esatta). Su più DB il `limit` è **globale**.

> **Superficie d'errore parlante.** Una query malformata **non** restituisce
> lista vuota (che sarebbe indistinguibile da "nessun match" — un falso negativo
> silenzioso): solleva un errore che spiega come correggerla. Resta valido il
> *protocollo dello zero*: 0 risultati non prova assenza — riprova quotando il
> termine prima di concludere che "non c'è".

> **Termini che COLLASSANO (`C++`, `C#`, `g++`) — il difetto dell'11/07.** Il
> tokenizer `unicode61` tratta `+ #` da **separatori**: un termine come `C++`
> perde il suffisso e diventa il token `C`, comunissimo (coordinate SVG,
> copyright, gradi). `count("C++")` non torna vuoto — torna **migliaia di falsi
> positivi silenziosi**: è così che nacque il falso ricordo «Neo programmatore
> C++». È il gemello a verso opposto dell'errore parlante: lì lista vuota, qui
> lista piena della cosa sbagliata. **Il quoting non protegge** — non è la
> sintassi, è l'indice: nessun apice cerca un carattere che il tokenizer ha
> buttato. Il difetto morde i caratteri **in testa o in coda** (`C++`, `.NET`), che
> lasciano un solo token più corto; **in mezzo** (`node.js`) il quoting tiene i due
> token come frase e funziona.
>
> Il fix è su **due strati**, perché indice e query sono piani diversi:
> - **indice** — l'FTS si crea con `tokenize='unicode61 tokenchars ''+#'''`, così
>   `C++`/`C#`/`g++` sono token veri e distinti. Vale sui DB **costruiti da qui in
>   poi**; i DB già caricati vanno ricostruiti (re-ingest): il `tokenize` è
>   fissato alla creazione, un `rebuild` non lo cambia. Il `.` resta separatore di
>   proposito (romperebbe `node.js`, `github.com`, `0.7.9`).
> - **query** — `count` e `check_term` fanno da **canary**: confrontano
>   `count(term)` con `count(prefisso)`; se coincidono, il termine è collassato e
>   lo **dicono** (campo `warnings`). Vale **subito** sui DB già vivi senza
>   re-ingest, e si auto-tara: su un DB ricostruito i conteggi divergono e
>   l'avviso non scatta. Chiedi `check_term("C++")` quando un conteggio ti sembra
>   assurdo.

## Sessioni e stirpi — `get_session` e `get_stirpe`

Dal contratto `recupero/` R1 l'archivio ha un'entità «sessione». Due tool la
leggono, in **sola lettura**, dalle tabelle `sessioni` e `archi` e dalle schede.

### Come si chiede una sessione

`sessionId` è l'**uuid intero** oppure un **prefisso di almeno 8 caratteri** — la
forma breve in uso (`0f1e2d3c`) — purché univoco. La sessione si cerca fra le righe
di `sessioni` **e** fra gli estremi degli `archi` (una sessione può essere nota solo
come estremo di un arco: la madre non consegnata di un clone). `%` e `_` nell'input
restano caratteri, non diventano jolly.

- **Prefisso ambiguo** → errore che elenca i candidati coi loro DB:
  `il prefisso '0f1e2d3c' è ambiguo: 2 sessioni. Candidati: 0f1e2d3c-4b5a-… (primario); 0f1e2d3c-ffff-… (primario). Passa più caratteri o l'id intero.`
- **Meno di 8 caratteri** → errore: serve l'id intero o un prefisso di almeno 8.
- **Più DB conoscono la stessa sessione** (un primario e una fotografia, per
  esempio) → risponde il DB col **`last_ts` più recente** per quella sessione (a
  parità, il primo per nome); gli altri sono elencati in **`anche_in`**, come per il
  dedup di `search`. Con `db_name` si sceglie un DB solo.

### `get_session(sessionId, db_name="", limit=200, max_chars=0)`

Risponde con un oggetto:

| campo | cosa contiene |
|---|---|
| `sessionId` | l'uuid intero (risolto dal prefisso) |
| `db` · `snapshot` | il DB che ha risposto e la data dell'ultima modifica del suo file |
| `sessione` | la riga di `sessioni` (tutte le colonne); `null` se la sessione è nota solo come estremo di un arco. Se la sessione ha più **filoni**, è la riga del **principale**: il file senza `__fN` (`sessions/<sid>.jsonl`), o, se manca, quello col N più basso |
| `filoni` | **tutte** le righe di `sessioni` per quel `sessionId`, il principale per primo: una sola per una sessione senza collisioni, `[]` se non c'è riga. Con più filoni lo dice anche `note` |
| `scheda` | il testo della scheda di sessione del principale (`recupero/sessioni/<sid>.md`, o `<sid>__fN.md` se il principale è un filone) (stato, ultime parole, fili aperti, commit, memorie scritte, stirpe), ricomposto dai suoi pezzi; `null` se non c'è. ⚠️ Le «ultime parole» sono **citazioni**: chi parla lo dice la scheda, non il fatto che siano lì |
| `conversazione` | `{messaggi, per_sender, primo_ts, ultimo_ts, fonti}`: le righe dell'archivio avvistate in `sessions/<sessionId>…` (tutti i filoni; titolo e allegati compresi, distinti in `per_sender`), il primo e l'ultimo ts, i file d'origine |
| `archi` · `archi_totali` | gli archi che toccano la sessione (da o a), fino a `limit`, e quanti sono in tutto |
| `stirpe` | `{id, posizione, scheda}` della stirpe dichiarata nella riga; `null` se la sessione è sola |
| `note` | ciò che manca, detto: archi troncati, scheda assente, conversazione non in questo DB… |
| `anche_in` | (solo se serve) gli altri DB che conoscono la sessione |

`max_chars` (0 = intero) tronca il testo delle schede **dichiarandolo nel testo**,
come in `get_context`. Per **leggere** la conversazione: `get_conversation` con
`sessione.last_uuid`.

Un esempio di risposta (dati inventati, testo accorciato):

```json
{
  "sessionId": "0f1e2d3c-4b5a-4968-8776-a5b4c3d2e1f0",
  "db": "recupero-bundle",
  "snapshot": "2026-09-24T19:42:50Z",
  "sessione": {"sessionId": "0f1e2d3c-…", "titolo": "sessione di prova",
               "last_ts": "2026-09-10T10:05:00.000Z", "last_uuid": "…",
               "file": "sessions/0f1e2d3c-….jsonl",
               "stato": "turno-chiuso", "stirpe": "9a8b7c6d-…", "stirpe_pos": 1,
               "n_commit": 2, "n_fili": 1, "…": "…"},
  "filoni": [{"sessionId": "0f1e2d3c-…", "file": "sessions/0f1e2d3c-….jsonl", "…": "…"}],
  "scheda": "[recupero/sessioni/0f1e2d3c-….md]\n# sessione di prova\n\n## Stato\n…",
  "conversazione": {"messaggi": 3, "per_sender": {"user": 1, "assistant": 1, "title": 1},
                    "primo_ts": "2026-09-10T10:00:00.000Z",
                    "ultimo_ts": "2026-09-10T10:05:00.000Z",
                    "fonti": ["sessions/0f1e2d3c-….jsonl"]},
  "archi": [{"da": "0f1e2d3c-…", "a": "1a2b3c4d-…", "relazione": "clone",
             "via": "uuid-condivisi", "chiusura": 1, "…": "…"}],
  "archi_totali": 1,
  "stirpe": {"id": "9a8b7c6d-…", "posizione": 1, "scheda": "…"},
  "note": []
}
```

### `get_stirpe(sessionId, db_name="", limit=200, max_chars=0)`

La stirpe è la **chiusura sugli archi con `chiusura=1`**, presi senza verso (da↔a),
a partire dalla sessione chiesta: tutte le sessioni che si continuano l'una
nell'altra.

| campo | cosa contiene |
|---|---|
| `sessionId` · `db` · `snapshot` · `anche_in` | come in `get_session` |
| `membri` | ogni sessione della stirpe coi suoi dati da `sessioni`, in ordine di `first_ts` (chi non ha una riga in `sessioni` viene in fondo); ognuna con `in_sessioni: true/false` e `filoni` (le sue righe di `sessioni`, il principale per primo — i dati del membro sono i suoi; `[]` per un membro senza riga) |
| `senza_riga` | i membri **senza** riga in `sessioni` (noti solo come estremi di un arco): restano nell'elenco — incompleti, non spariti |
| `archi` | gli archi con `chiusura=1` fra i membri |
| `stirpi_dichiarate` · `schede_stirpe` | gli id di stirpe scritti nelle righe dei membri, e le loro schede |
| `note` | per esempio: stirpe troncata a `limit` membri, sessione sola (con quanti archi senza chiusura la toccano), membri che dichiarano stirpi diverse |

Oltre `limit` membri la visita si ferma, lo dice in `note`, e gli archi verso i
membri rimasti fuori non vengono dati.

### I DB nati prima del contratto R1

Un DB indicizzato prima del 24/09/2026 (e mai re-ingerito da allora) **non ha** le
tabelle `sessioni` e `archi`. Lì i due tool non rispondono con una scheda vuota — che
direbbe «la sessione non ha niente» — ma con un **errore parlante**:

```
questo DB ('cc-vecchio') non ha la tabella sessioni: è stato indicizzato prima del
contratto R1 (recupero/, 24/09/2026): re-ingerisci il bundle con un indexer che legge
recupero/. La CONVERSAZIONE però c'è, avvistata in sessions/0f1e2d3c… di:
cc-vecchio (412 righe) — leggila con search / get_conversation.
```

Senza `db_name`, se la sessione non si trova da nessuna parte l'errore distingue i DB
in cui è stata **cercata**, quelli con la tabella **vuota** (nessun bundle con
`recupero/` è mai entrato) e quelli **senza tabella**, dove non si poteva cercare.
«Non c'è» e «non potevo guardare» restano due risposte diverse.

### Come si interrogano sessioni e stirpi, in pratica

1. **Trovare la sessione.** Dal sessionId (o i suoi primi 8 caratteri):
   `get_session("0f1e2d3c")`. Dal contenuto: `search("parola", project="recupero:sessioni")`
   cerca solo fra le schede; l'uuid di una scheda porta a `get_conversation`, che
   risale a tutta la chat.
2. **Sapere dove si era fermata.** `get_session(...)`: `sessione.stato`, la
   `scheda` (ultime parole, fili aperti, commit).
3. **Leggerla.** `get_conversation(sessione.last_uuid)` — la chat intera, con la
   scheda in coda. Se la chat supera `limit` (200) torna la finestra attorno a
   `last_uuid`, cioè la fine, e il campo `finestra` lo dice: per l'intera, alza `limit`
   (fino a 2000 righe: oltre, un valore più alto si riporta al tetto senza errore, e la chat
   si legge a finestre).
4. **Ricostruire la famiglia.** `get_stirpe(...)`: i membri in ordine, e per
   ciascuno di nuovo `get_session`.
5. **Le stirpi dal testo.** `search('"0f1e2d3c"', project="recupero:stirpi")`
   trova le schede di stirpe che nominano quella sessione.

Via SQL, sul file del DB (per esempio sulla VPS, o su una copia):

```sql
-- le sessioni di un bundle, dalla più recente
SELECT sessionId, titolo, stato, last_ts FROM sessioni ORDER BY last_ts DESC;

-- gli archi di una stirpe (chiusura = 1) che toccano una sessione
SELECT * FROM archi
 WHERE chiusura = 1 AND ('0f1e2d3c-4b5a-4968-8776-a5b4c3d2e1f0' IN (da, a));

-- quale sessione ha scritto una memoria
SELECT path, scritta_da, mtime FROM memorie WHERE path LIKE '%nota%';

-- i messaggi di una sessione, dagli avvistamenti
SELECT m.ts, m.sender, substr(m.content, 1, 80)
  FROM sightings s JOIN messages m ON m.uuid = s.uuid
 WHERE s.source LIKE 'sessions/0f1e2d3c%' ORDER BY m.ts;
```

La tabella `memorie` non ha ancora un tool MCP: le memorie si cercano con `search`
(`project="recupero:memorie"`) e la tabella si legge via SQL.

## Documenti e immagini (PDF-scansione, screenshot) — via NotebookLM

Un PDF **senza testo** (scansione, screenshot) non ha nulla da estrarre con
`pypdf`. Ma **NotebookLM lo legge** (OCR multimodale). Dall'host:

```bash
vps1777 archive-ingest <file> --db <nome> --verify
```

Cosa fa, su un file che non è testo: crea un notebook usa-e-getta, ci mette il file
(NotebookLM lo processa), ne prende il **testo indicizzato** (`source content`), con
`--verify` chiede a NotebookLM di **verificare la fedeltà** (doer + checker), poi
indicizza il testo nell'archivio e pulisce il notebook. Funziona con PDF-immagine,
scansioni, **audio** e qualunque file che NotebookLM sappia leggere. Un file già testuale
(`.md`, `.txt`, `.markdown`, `.rst`, `.log`, `.csv`, `.json`, `.jsonl`) va invece
**diretto** all'indexer, senza NotebookLM (#285), e dalla 0.98.15 anche uno `.zip`
(un bundle, un export: l'indexer lo riconosce dal contenuto); `--nlm` forza comunque il giro
NotebookLM. `--project` dà l'etichetta (default: il nome del DB).

Dalla 0.84 (P17) il testo è quello che NotebookLM ha indicizzato per la fonte, non la
risposta a una domanda di trascrizione: non passa da un modello che lo riformula, e costa
una chiamata in meno. Misurato su due audio dello Studio, la lunghezza è quasi la stessa
(2.306 parole contro 2.489 su 30 MB). Se il contenuto è vuoto si torna alla domanda, e
l'esito lo dice.

**Un podcast dello Studio in un gesto.** Scaricato l'audio con `studio_download`, sta già
nella cartella degli artefatti di nb1777; non serve copiarlo:

```bash
vps1777 archive-ingest --artefatto approfondimento-54fde107.m4a --db podcast-studio
```

L'artefatto resta dov'è. Il nome è solo il nome del file, senza cartelle.

> ⚠️ Il testo lo produce Google (OCR multimodale, trascrizione dell'audio), **non è
> OCR deterministico**: ottimo per ritrovare contenuti, non garantito fedele al 100%
> su layout complessi. La verifica (`--verify`) segnala parti incerte o mancanti.

Richiede l'auth NotebookLM configurata (profilo nlm — vedi `/admin/nlm`).

Le **immagini dentro un bundle** (`workfiles/`) seguono un'altra strada: le legge
il servizio interno `ocr` (tesseract), senza mandare niente fuori; se il servizio
non c'è, ogni immagine lascia una lapide `ocr-non-disponibile`.

## Costruire un DB da riga di comando (locale)

L'indexer è stdlib-only (tranne `pypdf` per i PDF; le immagini di un bundle passano dal
servizio OCR, e senza lasciano la lapide `ocr-non-disponibile`) e gira anche standalone
(utile per batch grossi sul PC, poi carichi il `.db` col drop-in):

```bash
python3 services/gateway/app/archive_indexer.py <input> out.db --project nome

# un bundle di Recupero Sessioni: stesso comando, lo zip si riconosce dal contenuto
python3 services/gateway/app/archive_indexer.py bundle.zip recupero-<ggmmaa>.db
```

L'indexer stampa **letti N → scritti M · deduplicati K** (la differenza è
deduplicazione per uuid, non perdita) e, se ci sono, quante lapidi ha lasciato. Le
righe delle tabelle `sessioni`/`archi`/`memorie` non entrano in quei numeri: si
contano con una query.

## Schema di un DB valido

Schema corrente:

```sql
messages(uuid PRIMARY KEY, project, ts, content,
         sender, tools, thinking, attachments, parent_uuid,
         ts_source,                                -- regime del ts (vedi sotto)
         speaker, voice, quoted_share, voice_conf, content_flags)  -- chi scrive / di chi è la voce
messages_fts USING fts5(uuid, project, ts, content, tools, attachments,
                        content='messages', ...,   -- external-content
                        tokenize="unicode61 tokenchars '+#'")  -- C++/C# non collassano
CREATE INDEX idx_parent ON messages(parent_uuid);   -- il thread-walking di get_conversation
CREATE INDEX idx_project ON messages(project);      -- filtri e navigazione per etichetta
CREATE INDEX idx_voce ON messages(speaker, voice, quoted_share);  -- i filtri su chi parla
CREATE INDEX idx_rev_uuid ON revisions(uuid);       -- la storia di un uuid
revisions(uuid, ts, content, sender, project, ts_source, content_sha, superseded_date,
          PRIMARY KEY(uuid, content_sha))           -- le versioni uscenti di una riga riscritta
skipped(uid PRIMARY KEY, source, reason, detail, ts, ingest_date)  -- libro-mastro degli scarti
sightings(uuid, source, ingest_date, PRIMARY KEY(uuid, source))    -- dove ogni uuid è stato visto
meta(key PRIMARY KEY, value)                        -- scheda: description, ruolo, bundle_*
-- dal bundle di Recupero Sessioni (contratto recupero/ R1, 24/09/2026); vuote altrove
sessioni(sessionId, titolo, cwd, first_ts, last_ts, last_uuid, file,
         stato, stato_fonte, stirpe, stirpe_pos INTEGER, n_commit INTEGER,
         n_fili INTEGER, ingest_date, PRIMARY KEY(sessionId, file))  -- una riga per filone
archi(da, a, relazione, via, livello, prova, voce, peso REAL, chiusura INTEGER,
      bundle_scan, ingest_date, PRIMARY KEY(da, a, relazione, via))
memorie(path PRIMARY KEY, sistema, livello, md5, mtime, scritta_da, membro, ingest_date)
```

Le tabelle `revisions`, `sightings`, `meta` e le tre del bundle sono `CREATE TABLE
IF NOT EXISTS`: un DB esistente le riceve al primo ingest, e resta leggibile dalle
versioni precedenti.

**La chiave di `sessioni` è cambiata (dal 25/09/2026).** Un DB creato dalla 0.51.x ha
`sessioni` con la chiave `sessionId`. Al primo ingest l'indexer la porta alla chiave
`(sessionId, file)` (`_ensure_sessioni_filoni`): SQLite non cambia la chiave di una
tabella con un `ALTER`, quindi la tabella viene ricreata e le righe ricopiate tutte,
in un `SAVEPOINT` (o tutto o niente). Se fallisce, la tabella resta com'era e l'errore
esce. Una seconda volta non fa niente. Nessuna riga si perde: la chiave vecchia era
unica su `sessionId`, quindi lo è anche su `(sessionId, file)`. Un `file` NULL diventa
`''`. I filoni che la chiave vecchia aveva già schiacciato **non** tornano da soli:
**re-ingerisci il bundle**, e ora entrano tutti. archive-mcp legge anche la tabella
vecchia: su un DB non ancora migrato `filoni` ha una riga sola.

È quello che producono `archive_indexer` e `archive-ingest`. In FTS finiscono
`content`, `tools` (le azioni: `tool_use` + `tool_result`) e `attachments`;
`thinking` e `parent_uuid` si **conservano** nella tabella (leggibili via SQL /
`get_context`) ma **non** si indicizzano — vedi la nota sullo schema in
`archive_indexer.py`.

**`ts_source` — il regime del `ts`.** Dice che cosa è la data di una riga:

| valore | vuol dire |
|---|---|
| `messaggio` | il ts di un evento reale (un messaggio detto non cambia più). È il default |
| `data-export` | un ts della **fotografia**, non del contenuto: oggi lo dichiarano le schede e le memorie di `recupero/` (righe-stato, riscritte fra un ingest e l'altro) |
| `ignoto` | righe migrate da un DB nato prima della colonna: il regime non si ricostruisce a posteriori, e non si indovina |

Chi calcola il «più recente» di un archivio filtra **in negativo**:
`MAX(ts) WHERE ts_source <> 'data-export'`. Un estrattore dichiara il regime
passando a `write_rows` una **decima colonna** facoltativa (`messaggio` o
`data-export`; senza, resta `messaggio`; un altro valore ferma l'ingest).

**`speaker` e `voice`** — due assi che non vanno fusi. `speaker` è **chi ha inviato**
la riga, preso dalla fonte (`human` · `assistant` · `tool` · `system` · `other` ·
`unknown`). `unknown` è tutto ciò che non dichiara un mittente noto: allegati, titoli,
memorie e schede, documenti, log dei server MCP.

Nei **gruppi Telegram** il nome del mittente sta nel testo (`[Nome] …`). Dalla 0.63.0 il
proprietario dell'archivio è `human`, come negli altri archivi, e gli altri membri
`other`, ma solo se l'installazione dichiara chi è il proprietario: `TELEGRAM_OWNER_ID`
(lo stesso della Mini App) basta per l'export JSON, che porta l'id del mittente; per
l'export HTML e per i DB già caricati servono i suoi nomi Telegram in
`ARCHIVE_TELEGRAM_PROPRIETARIO` nel `.env` (separati da virgola, senza badare alle
maiuscole). Senza nessuno dei due i messaggi restano `unknown`: marcare tutti `other`
metterebbe il proprietario fra gli altri. Un DB Telegram caricato prima si sistema con
`vps1777 archive-migra --db <nome> --telegram` (a secco, poi `--scrivi`): usa il nome in
testa al testo, e va lanciato solo sui DB che sono export Telegram. `system`
viene dal campo del record (`origin`, `isMeta`) quando c'è; sulle versioni che non lo
scrivevano lo decide la forma del testo, ed è una stima.
Un valore di `speaker` o di `voice` che non esiste è un **errore** (dalla 0.63.0), come
per `campi`: prima rispondeva 0 righe, e «speaker='neo'» si leggeva «non l'ha mai detto».
`voice` è **di chi è la voce** nel contenuto, una stima euristica (`own` ·
`pasted_transcript` · `pasted_ai` · `character` · `mixed` · `unknown`; il filtro accetta
anche tre alias: `direct` = `own` con poca citazione, `quoted_share` < 0,2; `quoted` =
soprattutto citato, `quoted_share` ≥ 0,5; `none` = mai classificata, che non è `unknown`), con la sua
confidenza e le bandiere che la spiegano. Escono **popolate** da ogni percorso
d'ingest.

**Gli output degli strumenti sono `tool`, non `human` (dalla 0.52.0).** In Claude Code
l'output di un comando (il `tool_result`) viaggia in un record di tipo `user`: fino alla
0.51.4 entrava come `sender='user'` → `speaker='human'`, e sul primario erano **74.818
delle 89.950** righe `human` (83%, misurato il 26/09/2026). Ora un record `user` fatto di
soli tool_result entra come `sender='strumento'` → `speaker='tool'`, e `speaker='human'`
torna a voler dire «parole di chi scrive». Due eccezioni restano `human`, perché sono
parole dell'utente consegnate dentro un tool_result: le **risposte alle domande a
opzioni** (il testo comincia con «Your questions have been answered» o «The user
answered»: la forma cambia con la versione di Claude Code) e i **rifiuti motivati**
(«The user doesn't want to proceed with this tool use… the user said:» seguito dalle sue
parole). Il riconoscimento è ancorato all'inizio del testo: la stessa frase dentro
l'output di un `grep` resta `tool`. Un tool_result dentro una sidechain resta
`sender='mandato'`, come prima, cioè `speaker='assistant'`: il filtro `speaker='tool'` non
prende gli output dei comandi dei sub-agenti.

I DB **già caricati** non vanno ri-ingeriti: la cura è una migrazione, perché il testo
non cambia (`sender` e `speaker` non stanno nell'FTS né nei vettori, e l'indice
semantico è legato ai rowid, che la migrazione non tocca). Parte da sola al primo
ingest in un DB vecchio; per i DB in cui non si scrive più c'è
[`vps1777 archive-migra`](CLI.md) (a secco di default, `--scrivi` per applicare), che
per ogni DB lancia, nel servizio compose `ingest` (dalla 0.84.0, col suo tetto di
memoria; prima girava con `exec` nel gateway):

```bash
docker compose --profile ingest run --rm -T ingest indexer /var/lib/archive/db/<nome>.db --migra [--scrivi]
```

(`indexer` passa gli argomenti ad `app.archive_indexer`; lo stesso vale per
`archive-retag`) e stampa `{"strumenti": N, "sistema": N, "indice_project": …, "speaker_prima": {…},
"speaker_dopo": {…}, "scritto": …}`. Sul
primario: 74.818 righe, `human` da 89.950 a 15.132, 6 secondi (e con i turni del
programma, sotto, a 3.967). ⚠️ Anche a secco il file
può cambiare **sha** senza cambiare dati: SQLite non mette nel journal le pagine libere
che riusa, e dopo il ROLLBACK quelle restano libere ma con byte diversi (misurato: 638
pagine libere, dati e `integrity_check` identici). Chi confronta un DB per sha, come uno
script che carica l'indice solo se il DB non è cambiato, lo faccia prima del `--migra`.

**I turni del programma sono `system` (dalla 0.53.0, #293).** Dopo gli strumenti, sul
primario restavano 14.878 righe `human`, e il 75% non l'aveva scritto nessuno: 9.643
`<task-notification>` (un sotto-agente o un comando in background che ha finito), 1.115
output di comandi locali, 151 riassunti di compattazione, i testi delle skill, i messaggi
di altre sessioni. Li inietta Claude Code in un record di tipo `user`. Ora entrano come
`sender='sistema'` → `speaker='system'`. Come si decide:

1. **il fatto del record**, dove c'è: le versioni recenti scrivono `origin.kind`
   (`human` = chi scrive; `task-notification`, `peer`, `coordinator`… = il programma),
   `isMeta` e `isCompactSummary`. `origin.kind='human'` vince su tutto il resto;
2. **la forma del testo**, solo se il record non dice niente: le forme che solo il
   programma scrive (`<task-notification`, `<local-command-…`, «This session is being
   continued…», «Base directory for this skill:», «Another Claude session sent a
   message», `<system-reminder>`…; l'elenco è `_FORME_DEL_PROGRAMMA` nell'indexer),
   ancorate all'inizio del testo. Un avviso `<system-reminder>` in testa (per esempio l'ora del
   messaggio) non conta se dopo c'è altro: decide ciò che segue.

Restano `human` gli **slash command** (`<command-name>`) e i comandi lanciati con `!`
(`<bash-input>`): sono gesti di chi scrive. Restano `human` anche i prompt che uno
script manda a una sessione senza testa (un cron che chiama `claude -p`): il record non
lo distingue da un prompt scritto a mano, e il testo è quello dello script.

Sui DB già caricati `origin` e `isMeta` non sono stati conservati: `vps1777
archive-migra` decide solo con la forma del testo. Un turno che il programma marcava
solo col campo, con un testo senza forma riconoscibile, resta `human` finché un
re-ingest non lo rilegge dalla fonte. Sul primario: 11.165 righe a `system`, `human` da
15.132 a 3.967.

**`revisions`** conserva la versione **uscente** quando lo stesso uuid ritorna con un
contenuto diverso (una memoria riscritta, una scheda aggiornata, un pezzo tolto):
`messages` resta l'ultima versione, la storia si interroga per uuid.

Cose in più che l'ingest produce:

- le **`summary`** delle conversazioni claude.ai diventano righe attribuite
  `sender='summary'`, cercabili come tutto il resto;
- dalle **sessioni Claude Code** (`.jsonl`) l'ingest cattura anche i **titoli**
  (`ai-title` → riga `sender='title'`: trovi una chat dal suo nome) e gli
  **allegati** (`attachment` → riga `sender='attachment'` coi nomi-file), a
  parità col percorso claude.ai. I record che **non sono messaggi** (`mode`,
  `system`, `last-prompt`, `queue-operation`, …) non vengono indicizzati ma
  **non spariscono**: lasciano una lapide `reason='non-message'` (vedi sotto);
- ogni record **scartato** (senza uuid, vuoto, non-messaggio) lascia una
  **lapide** in `skipped` — con motivo e il record grezzo — invece di sparire in
  un `continue` muto: il conteggio è in `db_info()["skipped"]` / `count_skipped()`,
  e i dati raw restano raggiungibili. *(Nota sul contare: la tabella `skipped`
  deduplica per contenuto — due record identici sono una lapide, come il dedup
  per `uuid` dei messaggi. Un collaudo che vuole quadrare col numero di **righe
  lette** deve trattare i doppioni come categoria, non come perdita: vedi
  `tools/collaudo-quadratura.py`.)*
- la **descrizione** dell'archivio vive in `meta['description']` (scritta
  all'upload, aggiornabile via `set_description`); il **ruolo** vive accanto in
  `meta['ruolo']` (scritto da `set_ruolo`, chiave assente = `non dichiarato`); dai
  bundle arrivano `bundle_generated`, `bundle_previsione_ingest` e `bundle_recupero`.
  Tutti viaggiano **dentro il file**: un `.db` spostato o ripristinato da un
  backup si porta dietro la propria scheda, senza un registro esterno da tenere
  in sincrono.

> **Righe-evento vs righe-stato.** Le chat sono **eventi** (un `ts`, immutabili);
> `memory:*`, `account:user` e le schede `recupero:*` sono **stati** (riscritti fra
> un ingest e l'altro). `oldest` in `describe_databases` usa `min(NULLIF(ts,''))`
> così gli stati senza data non fanno vincere la stringa vuota sul minimo —
> l'archivio non dice più «non so da quando» sapendolo.

Un `.db` drop-in è accettato se è un SQLite con la tabella `messages_fts`
(controllo in `admin.py`) e se quel nome non è già di un archivio: un `.db` lo sostituirebbe per
intero, quindi su un nome già usato viene rifiutato (elimina prima quello che c'è, o cambia nome). Anche un DB **v1** (le sole 4 colonne
`uuid, project, ts, content`) resta valido: `migrate_v1_to_v2()` gli aggiunge le
colonne nuove e ricostruisce l'FTS: le righe vecchie restano (con `tools`/`thinking`
vuoti finché non ri-esegui l'ingest sulla fonte, idempotente per `uuid`).

## Limiti noti

Dichiarati, non scoperti per caso:

- **Le tabelle si accumulano, non dimenticano.** Una sessione, un arco o una memoria
  che spariscono da un bundle nuovo **restano** in `sessioni`, `archi` e `memorie`:
  il contratto R1 non ha una semantica di rimozione. Allo stesso modo resta la
  scheda di una sessione che un bundle nuovo non consegna più (la potatura dei pezzi
  vale solo quando lo stesso membro ritorna).
- **`meta` dice l'ultimo bundle.** Se nello stesso DB entrano più bundle, le chiavi
  `bundle_*` descrivono solo l'ultimo; `bundle_generated` lo data.
- **La redazione in uscita guastava uuid e date — curato nella 0.51.1.** Fino alla 0.51.0
  il pattern dei telefoni prendeva i gruppi di sole cifre di un uuid
  (`12345678-1234-4123-8123-123456789012` usciva `[telefono redatto]-4123-8123-[telefono
  redatto]`) e le date con l'ora separata da uno spazio (`2026-09-05 13:10` usciva
  `[telefono redatto]:10`). Ora gli uuid canonici non si toccano e le date valide con l'ora
  restano; le esenzioni sono strette (un mese 13, un giorno 32, un'ora 24 restano telefono) e
  i telefoni veri continuano a sparire (test in `test_redazione.py`, nei due versi).
- **«MCP server connection lost» alla prima chiamata dopo una pausa — curato nella
  0.56.0.** Tre volte fra il 24 e il 26/09 la prima chiamata del connettore dopo un
  update, un ingest o il caricamento di un indice si interrompeva, e la seconda andava.
  Riprodotto il 26/09: dopo un riavvio di archive-mcp la prima `search_ibrida` rispondeva
  in **64,9 s**, oltre i 60 s di lettura del proxy del gateway (`httpx.ReadTimeout` nei
  log). La causa era la redazione in uscita: alla prima chiamata dopo un avvio o un
  cambio della dir raccoglie l'anagrafica (`project='account:user'`) da ogni DB, e senza
  un indice su `project` li leggeva per intero, **46,7 s** a cache fredda su 29 DB. Ora
  i DB hanno `idx_project`: lo crea l'ingest, e sui DB già caricati `vps1777
  archive-migra --scrivi` (4,6 s sul primario, +7 MB). Finché un DB non ce l'ha, la
  prima chiamata resta lenta.
- **Le righe vecchie del ponte non si tolgono da sole.** Un DB che aveva ingerito
  bundle col ponte `workfiles/_recupero-1777/` con un indexer **precedente**
  all'alias ha righe `workfile:_recupero-1777/…`; re-ingerire con questo indexer
  aggiunge le righe `recupero:*` ma non toglie quelle.
- **`memorie` senza tool.** Si legge via SQL o con `search`.
- **`documents/` non dice da dove viene un documento.** Se l'app scrive
  `documents/<famiglia>/…` l'etichetta è la famiglia (`document:testo`,
  `document:codice`…); se scrive la cartella piatta è `document` per tutti. Il nome del
  file è cercabile, perché è la prima riga del testo; la cartella d'origine sta solo in `MANIFEST.json`
  (`documenti.consegnati[].src`), di proposito: un percorso nell'etichetta porterebbe
  la struttura del disco in ogni risposta.
- **`last_ts` e l'ultimo messaggio.** Su un bundle reale il `last_ts` della scheda è
  risultato più recente del ts del messaggio `last_uuid` (l'ultimo record con quel
  timestamp non era un messaggio). L'ordine regge — la scheda esce dopo — ma
  `last_ts` e `conversazione.ultimo_ts` di `get_session` possono non coincidere.

## Come funziona sotto (confine no-docker.sock)

Il volume `archive-data` è montato `:rw` da chi scrive: il gateway (drop-in `.db`,
scheda `meta`), il servizio `ingest` (dalla 0.84.0 i lavori in coda di `/admin/archive`,
`archive-migra`, `archive-retag`; dopo la 0.87.0 anche `vps1777 archive-ingest`) e
`indice-notturno` (gli indici `<db>.vec.db`). Gli ultimi due non lavorano mai insieme: la
CLI li mette in fila col lucchetto dell'archivio, `var/archivio.lock`. I `.db` stanno in `/var/lib/archive/db/`; `archive-mcp` lo monta
**in sola lettura**, scansiona quella dir (**scan-mode**) e scopre i DB nuovi senza
riavvio. Le uniche due scritture che un
tool può chiedere — `set_description` e `set_ruolo`, che toccano solo la scheda
`meta` — passano dal gateway (`/internal/archive/description`,
`/internal/archive/ruolo`, sulla rete interna con un segreto condiviso). Per l'ingest
via NotebookLM, l'orchestrazione è sull'host (`vps1777 archive-ingest`): il gateway
non parla a Docker né a nlm — il CLI host copia il file in `nb1777-mcp` (che ha l'auth
nlm), ne ricava il testo, lo scrive nel volume dell'archivio (il gateway fa solo da
tramite) e lo fa indicizzare al servizio `ingest`. Vedi
[ARCHITECTURE.md](ARCHITECTURE.md).
