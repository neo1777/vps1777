# Cifratura dell'archivio — disegno

> **Stato: PROPOSTA, non implementata.** Serve l'approvazione di chi possiede la macchina
> prima di scrivere una riga di prodotto. Scritto il 2026-08-16 da `71d540e6`, dopo la
> decisione dell'owner («cifriamo se è possibile e se non deteriora l'utilizzo»).
>
> **Aggiornato il 27/09/2026** — la cifratura resta non implementata, ma due premesse di
> questo documento sono cambiate dopo la stesura, e il testo sotto le segna dove
> compaiono: ① la **cache delle connessioni** che qui si chiede come prerequisito esiste
> dal 17/08 (#197: `_open()` in `services/archive-mcp/app/db.py`, una connessione
> persistente per DB **e per thread**); ② il **recipient age** non è più «zero»: gli
> installer dal PC lo configurano da soli. I riferimenti al codice citano ora le
> funzioni, non i numeri di riga, che si spostano.

## Il problema, e da chi ci si difende

Il `.db` di `archive1777` sta **in chiaro** sul disco. La redazione esiste ma è in *uscita*
(`services/archive-mcp/app/redazione.py:1`), che è la scelta giusta e voluta: l'upload
carica tutto, il filtro sta nella ricerca. Quindi il contenuto è integralmente leggibile
da chiunque abbia il file.

**Il limite che va detto per primo, perché nessuna cifratura lo supera.** La macchina è una
VPS *affittata*: il provider controlla l'hypervisor e può leggere la RAM di una VM accesa.
Ogni cifratura, per funzionare, tiene la chiave in memoria mentre il servizio gira.

⇒ **L'obiettivo realistico non è «rendere impossibile», è «rendere costoso e coprire tutto
il resto»** — e «tutto il resto» è la maggioranza dei casi reali:

| scenario | coperto da questo disegno |
|---|---|
| snapshot del provider | ✅ |
| disco dismesso, riassegnato, rivenduto | ✅ |
| backup **di `vps1777`** che escono di casa | ⚠️ *`tools/backup.sh` cifra con `age` — **ma solo se il recipient è configurato**: al 16/08 non lo era; oggi lo configurano `deploy.sh` e l'installer grafico (vedi sotto)* |
| backup **del canale `_chat`** sul disco esterno | 🔴 **NO — 14 file su 14 in chiaro**, misurati il 16/08 22:4x |
| accesso al pannello del provider senza console | ✅ |
| VM spenta e disco copiato | ✅ |
| **provider ostile con VM accesa** | ❌ **no, e non c'è difesa tecnica** |

## Perché non la cifratura del disco

L'owner ha chiesto se può farla l'installer. **No**, e il motivo indica il momento giusto:
`setup.sh` e `deploy.sh` non toccano il disco (`cryptsetup`, `mkfs`, `parted`, `dm-crypt`:
zero occorrenze) — sono installer *applicativi*, e quando partono il filesystem è già
montato in chiaro. La cifratura del disco si fa **al partizionamento**, cioè
nell'installazione del sistema, e su una VPS affittata spesso non è nemmeno disponibile
(serve ISO custom o rescue mode).

E anche dove c'è, resta il nodo della chiave: se il disco si sblocca da solo al boot, la
chiave è sulla macchina.

## Le misure, e cosa è misurato davvero

Banco eseguito il 16/08 su un DB FTS5 di 60.000 righe, 61,6 MB, 15.040 pagine da 4 KB:

```
MISURATO ✅
  query FTS5, disco in chiaro              0,18 ms
  query FTS5, stesso DB in RAM (tmpfs)     0,17 ms      ⇒ dentro il rumore
  AES-256-GCM sul file intero              291 ms cifra · 330 ms decifra  (~190 MB/s)
  AES-256-GCM su UNA pagina da 4 KB        31,6 µs      (130 MB/s)

STIMATO ⚠️ — poi MISURATO, vedi sotto: la stima era alta e guardava la cosa sbagliata
  quante pagine tocca una query FTS5 reale → 3x / 10x / 36x
```

### 🔬 SQLCipher misurato davvero (16/08 22:4x) — e la stima sopra era sbagliata due volte

SQLCipher 4.5.6 installato, DB convertito con `sqlcipher_export`, **stesso motore
(`sqlcipher3`) per entrambi i lati** così l'unica variabile è la cifratura. Stesse 200
query, stessi 4.000 hit su entrambi:

```
  COSTO PER QUERY — stimato 3x-36x, misurato **1,75x**
    cache 2 MB     chiaro 0,204 ms  ·  cifrato 0,350 ms     1,72x
    cache 200 MB   chiaro 0,169 ms  ·  cifrato 0,303 ms     1,80x
    ⇒ 0,15 ms in più per ricerca: impercettibile.

  🔴 COSTO PER CONNESSIONE — non l'avevo considerato, ed è quello che decide
    apertura       chiaro   **0,5 ms**  ·  cifrato  **299 ms**   ⇒ **600x**
    ⚠️ la prima misura diceva «56 → 367»: era gonfiata da un `SELECT count(*)`
       che avevo messo per «forzare l'apertura vera» e che scansiona 60.000
       righe. Il DELTA reggeva, la BASE no — e la base è ciò che dice quanto
       il costo è fuori scala. Separati: il count costa 124 ms in chiaro e
       285 in cifrato (2,3x, coerente col per-query); l'apertura pura è quella
       sopra. *Una sonda che «forza» un'operazione ne misura due.*
    perché: PBKDF2-HMAC-SHA512, **256.000 iterazioni**. È lento apposta (contro il
    brute-force sulla passphrase) e non va abbassato: è la difesa, non un difetto.
```

⚠️ **Al 16/08 `archive-mcp` apriva una connessione PER OGNI RICHIESTA** (dentro
`search()`; erano 10 i punti che chiamavano `_open()`). Con SQLCipher così com'era, una
ricerca sarebbe passata da 0,2 ms a **310 ms**: non 1,75x, **millecinquecento volte**.
*(Curato il 17/08, #197: vedi sotto.)*

🔴 **E il costo si moltiplica per il numero di DB — rilievo di b82df434, verificato.**
`_open()` sta **dentro il loop** `for name in _targets(db)` (in `search()` e negli altri
tool che attraversano i DB), e `_targets("")` restituisce **tutti** i database (ramo
`if not db`). Una ricerca senza filtro apre quindi **una connessione per DB**
*(così al 16/08; dal 05/10 `search` cicla su `_perimetro()`, che senza `db` prende solo i DB
primari e i non dichiarati: il moltiplicatore è «i DB nel perimetro», non più tutti)*:

```
  3 DB oggi   →  3 × 299 ms  ≈  **0,9 s per ricerca**, solo per derivare le chiavi
```

⚠️ *E il moltiplicatore non è fisso: il registro si popola con `glob("*.db")` in
auto-discovery, quindi **cresce quando qualcuno aggiunge un file**, senza che nessuno
decida niente.* Un costo che scala con un numero che nessuno controlla non è un costo: è
una perdita di controllo.

🔑 **Il prerequisito è architetturale, non crittografico: la connessione va tenuta
aperta** (una cache per-DB in `_open()`, che al 16/08 non esisteva perché non serviva).
Con una connessione persistente si paga 310 ms **una volta all'avvio** e poi 0,35 ms a
ricerca.
⇒ **Cifrare senza toccare questo trasformerebbe un costo trascurabile in uno insostenibile
— e sembrerebbe «colpa della cifratura».**

✅ **Fatto il 17/08 (#197).** `_open()` oggi restituisce una connessione **persistente**,
tenuta in una cache **per thread** (`threading.local`: i tool di `server.py` sono sincroni
e girano sul thread pool, e `sqlite3` rifiuta una connessione usata da un thread diverso
da quello che l'ha aperta) e invalidata quando cambia la cartella dei DB. Quindi
l'apertura si paga **una volta per DB e per thread**, non a ogni richiesta — non «una
volta all'avvio». Il `close()` dei chiamanti è reso innocuo (`_Persistente`). Presidio:
`services/archive-mcp/tests/test_db_conn.py`.

📌 *Anche la previsione «con una cache generosa paga poco sui cache-miss» è smentita dal
banco: 1,72x con 2 MB e 1,80x con 200 MB. La page-cache non c'entra — il costo per pagina
si paga comunque.*

## Le tre strade, e perché ne resta una

**(a) Cifratura per campo** — ❌ **esclusa, e va detto perché è la prima a cui si pensa.**
FTS5 indicizza le *parole*: su testo cifrato le parole non esistono. Non deteriora la
ricerca, la toglie.

**(b) File cifrato a riposo, aperto in RAM all'avvio** — costo per query **zero**
(misurato: 0,17 vs 0,18 ms), il pedaggio si paga una volta sola all'avvio (~5,4 s/GB).
🔴 **Ma richiede che il DB stia in RAM**, e l'owner stima «qualche GB»: su una VPS
affittata non regge.

**(c) SQLCipher — cifratura a pagine** — ✅ **la sola che regge con un archivio da
gigabyte**, perché decifra pagina per pagina su richiesta e non chiede che il DB stia in
RAM. **Costo per query misurato: 1,75x, cioè 0,15 ms in più a ricerca.**

⚠️ *La prima stesura di questa riga diceva «paga sui cache-miss: con una `cache_size`
generosa il costo si concentra all'inizio». **Il banco l'ha smentita**: 1,72x con 2 MB di
cache e 1,80x con 200 MB. La page-cache non sposta niente — il costo per pagina si paga
comunque.* La tengo scritta perché era il ragionamento che sembrava ovvio, e sapere che è
falso vale quanto il numero.

🔴 **Il vincolo di questa strada non è il costo per query: è il costo per CONNESSIONE**
(299 ms, §sopra). Andava risolto **prima** di cifrare, e non è un problema di crittografia.
✅ *(Aggiornamento)* Lo è dal 17/08 (#197): la connessione è persistente per DB e per thread
(§sopra), quindi l'apertura si paga una volta per thread, non a ogni richiesta.

## Il nodo vero: la chiave

> ## ✅ DECISO — 16/08 23:0x, e la decisione è **ENTRAMBE**
>
> *«andiamo con la 2 per ora, chiave sulla macchina per riavvio auto che va bene, ma
> l'utente può scegliere chiave da fuori se vuole essere più sicuro, quindi entrambe»*
>
> ```
>   DEFAULT   ② chiave sulla macchina  → la VPS riparte da sola, nessuna mano
>             copre: snapshot · disco dismesso · disco rubato · VM spenta
>   OPZIONE   ③ chiave da fuori        → la sceglie CHI INSTALLA, non noi
>             copre in più: chi accede alla macchina · costo: ogni riavvio
>             richiede una persona
> ```
> 🔑 **Il default è quello che non rompe niente, l'opzione è quella che costa** — ed è la
> forma giusta per un prodotto che avrà utenti diversi: *chi paga il costo è chi lo sceglie.*
> ⚠️ **E la domanda ha risolto un malinteso, non solo un dubbio**: l'owner intendeva
> «macchina» = *il suo PC*, mentre io leggevo «la VPS». Il suo *«non ci sono segreti
> importanti»* riguardava i backup del canale sul suo computer, **non l'archivio**. Le due
> risposte sembravano in contrasto e non lo erano: parlavano di due oggetti.
> 📌 *Chiedere è costato una riga; non chiedere avrebbe costruito lo strato ③ come unica
> strada, cioè una VPS che non riparte da sola, su una premessa mai verificata.*

Il livello massimo (③) resta disponibile come opzione: **la chiave non sta sulla macchina**,
arriva dall'esterno all'avvio e vive solo in RAM. Da qui discendono tre domande di progetto
che valgono **per il ramo ③** e restano aperte:

### 1. Cosa fa un servizio che parte senza chiave

Tre comportamenti possibili, e due sono sbagliati:

- ❌ **muore** — con `restart: unless-stopped` (che è la policy attuale: l'ancora
  `x-restart` in testa a `compose.yaml`)
  entra in un loop di riavvii che brucia CPU e riempie i log;
- ❌ **parte in chiaro** — fail-open: il difetto peggiore, perché la protezione sembra
  attiva e non lo è;
- ✅ **aspetta** — parte, dichiara «in attesa di chiave», e l'healthcheck deve
  **distinguere questo stato da un guasto**. Un servizio in attesa non è rotto, e un
  monitoraggio che li confonde insegna a ignorare gli allarmi.

### 2. Come arriva la chiave

Il gateway ha già un pannello admin autenticato. La strada che si innesta su ciò che esiste:
l'owner si collega, inserisce la passphrase, il gateway la tiene **in memoria** e la passa
ad `archive-mcp` sulla rete interna. Nessun file, nessun secret di compose — un secret di
compose *è un file*, e sarebbe il contrario di quel che si vuole ottenere.

⚠️ Da decidere: cosa succede se il gateway riparte e `archive-mcp` no (o viceversa).

### 3. Cosa succede se la chiave si perde

**L'archivio è perduto. Non c'è recupero: è il punto della faccenda.**

🔑 *Una cifratura fatta bene e una chiave persa producono lo stesso risultato di un disco
cancellato.* Prima di andare in produzione va deciso **dove la chiave viene custodita** e
**chi altro la conosce** — ed è una domanda di custodia, non di codice. Nessuna riga di
questo repo può rispondere al posto di chi possiede la macchina.

#### ⚠️ Al 16/08 le chiavi configurate erano ZERO — rilievo di abdd732a, verificato

`tools/backup.sh` legge il recipient da `tools/age-recipients.txt` (`RECIPIENTS_FILE`), e
**quel file non esisteva**: non sul disco, non in `git ls-files`, non in `origin/main` (tre
sonde). Quindi allora `backup.sh` **non produceva backup affatto** — ed era la cosa giusta:
nella sezione «recipients» c'è un `die` che si ferma e spiega come generare la coppia.

> **Oggi (27/09/2026)** il file resta fuori da git — è per installazione, non del repo —
> ma non è più un passo che nessuno esegue: `deploy.sh` e l'installer grafico generano la
> coppia **sul PC** (`~/.config/vps1777/age-key.txt`) e scrivono sulla VPS il solo
> recipient; `setup.sh` non genera niente e dice `Backup DICHIARATO ma NON ARMATO` finché
> il recipient manca. Il ragionamento qui sotto sulle due chiavi resta valido: la chiave
> age oggi di norma **c'è**, e quella dell'archivio sarebbe la seconda.

🔑 **E l'assenza è VOLUTA, sta scritta due righe sopra il `die`**: *«NIENTE auto-keygen
sulla VPS: generare la chiave qui metterebbe la PRIVATA sullo stesso disco dei backup → la
cifratura non proteggerebbe da furto/perdita del disco»*. Il file va creato
all'installazione, con la chiave **pubblica** del PC di chi installa.
⇒ Non era un difetto: era un prerequisito d'installazione che al 16/08 nessuno aveva ancora
eseguito.
📌 *(Al 16/08)* le chiavi configurate erano **zero**, e la prima del sistema sarebbe stata
quella dell'archivio: la domanda sembrava *«dove si custodisce la prima, e la seconda si
adegua?»*. Oggi la chiave age di norma c'è (riquadro sopra), quindi quella dell'archivio
sarebbe la **seconda**, e la domanda torna a essere *«dove si custodiscono le due»*, sotto.

#### 🔴 E le chiavi diventerebbero DUE — rilievo di abdd732a, verificato

Il repo ha già una cifratura, con una chiave **diversa**: `tools/backup.sh` usa
`tools/age-recipients.txt`, e i backup contengono il volume `archive-data` — cioè i `.db`
stessi. Dal `0.43.13` (29/08) lo contengono nel **livello archivio**: una copia ogni 7
giorni (o quando si lancia `backup.sh --archivio`), le ultime 2 tenute; il core notturno
porta solo le `description` dei DB ([BACKUP-RESTORE.md](BACKUP-RESTORE.md)). La rete
descritta qui sotto c'è ancora, ma con un passo di 7 giorni invece che di uno.

```
  OGGI   perdi la chiave age  → i backup sono illeggibili, MA il DB sulla macchina
                                è in chiaro: si ricomincia da lì
         perdi il DB          → il backup lo restituisce                    ✅ rete
  DOPO   perdi la chiave      → il DB è cifrato ANCHE DENTRO il backup:
         dell'archivio          non c'è nessun posto da cui ripartire       🔴 nessuna rete
```

🔑 **Cifrare l'archivio non aggiunge solo una chiave da custodire: toglie al backup la
funzione di rete di sicurezza *per quel dato*.** Oggi le due protezioni sono indipendenti e
una copre il buco dell'altra; dopo diventano in serie, e **basta perdere l'anello nuovo per
perdere tutto**.
⇒ Va deciso insieme al §3: *le due chiavi si custodiscono nello stesso posto o in due?*
Nello stesso posto, un solo incidente le porta via entrambe. In due posti, la procedura di
ripristino ne richiede due — e una procedura che nessuno ha mai eseguito non è una
procedura. **Questa domanda va risposta prima di cifrare, non dopo il primo guasto.**

## Cosa serve per passare da questo documento al codice

1. ✅ approvazione del disegno;
2. ✅ ~~la misura mancante: installare SQLCipher e contare le pagine per query~~ — fatta il
   16/08 (§«SQLCipher misurato davvero»: 1,75x per query, ~300 ms per apertura); il
   prerequisito che ne è uscito, la connessione persistente, c'è dal 17/08 (#197);
3. ⚠️ la decisione sulla custodia della chiave (§3);
4. ⚠️ la scelta del comportamento in attesa (§1) e del canale di consegna (§2).

I punti 3 e 4 restano aperti, sono indipendenti fra loro e si possono chiudere in qualunque ordine.
