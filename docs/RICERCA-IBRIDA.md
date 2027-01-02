# Ricerca ibrida — trovare per senso, non per lessico

> 🇬🇧 English: [docs/en/RICERCA-IBRIDA.md](en/RICERCA-IBRIDA.md)

`search` (FTS5) risponde benissimo a chi **sa come si chiama** ciò che cerca.
Ma il caso d'uso che ha fatto nascere l'archivio è l'opposto: *ricordo il senso
e non la parola*. «L'articolo dove raccontavo quanto avevo speso», «la dashboard
dove i file erano pianeti»: lì il full-text tace, perché la parola che useresti
tu non è quella scritta nel testo.

`search_ibrida` cerca **anche** per significato: fonde i risultati di FTS5 con
quelli di una ricerca vettoriale e restituisce una lista sola.

Sopra di lei c'è `precedenti(tema)` (dalla 0.80.0), «l'hai già detto?»: è
`search_ibrida` con `speaker='human'` e la finestra che finisce `giorni` fa (default
7), raggruppata per chat o progetto, con gli stessi `modo`, `modi`, `saltati`,
`fuori_perimetro` e `senza_indice`.

## Quanto vale — misurato, non promesso

Banco del POC (issue #281): 9 bersagli scelti **prima** di misurare, ciascuno
con la query in linguaggio naturale di chi non ricorda e la sua controparte FTS5
col lessico giusto. Posizione del bersaglio nei primi 10 risultati:

| | FTS5 | solo vettori | **ibrido** |
|---|---|---|---|
| bersagli trovati | 5/9 | 4/9 | **6/9** |

I due motori sbagliano in modi diversi: la fusione tiene il meglio di entrambi.

La fusione è la **Reciprocal Rank Fusion** (RRF) di Cormack, Clarke e Büttcher, *Reciprocal Rank
Fusion outperforms Condorcet and individual Rank Learning Methods*, SIGIR 2009: una riga riceve
`peso / (k + posizione)` da ogni lista in cui compare, e i punti si sommano. Si guardano le
posizioni e non i punteggi, perché bm25 e la distanza dei vettori non stanno sulla stessa scala.
Il lavoro originale usa `k = 60` e liste di peso uguale; qui `k = 30` e la lista full-text pesa
1.5 (`fondi_rrf_liste` in `services/archive-mcp/app/semantica.py`): sono i valori misurati sul
banco, dentro una finestra in cui il risultato non cambia (k da 20 a 40, peso da 1.2 a 1.5).
La fusione è **una sola su tutti i DB** (dalla 0.71.0): la lista full-text di tutti i DB
ordinata per bm25, quella per senso ordinata per distanza (il modello è lo stesso per
ogni indice, quindi le distanze si confrontano). Prima ogni DB si fondeva da sé e i DB si
accodavano in ordine alfabetico: su tutti i DB le prime righe erano del primo nome. Lo
stesso messaggio in più DB compare una volta, con gli altri in `anche_in`. Se qualcosa
si perde per strada, un DB sparito, un ramo full-text inutilizzabile o un indice che non
risponde, la risposta ha un campo `saltati` (`db`, `ramo`, `motivo`). Senza perdite il
campo non c'è. Un indice che non risponde non toglie più il DB: resta la sua metà
full-text. La ricerca ha anche un budget di tempo (dalla 0.81.0) di 45 s, perché il proxy chiude a 60. Fino alla 0.98.77 erano 30: la
ricerca dei vicini di sqlite-vec non si interrompe a metà; ora l'indice si legge a blocchi e
a tempo finito ci si ferma lì: i DB non guardati in tempo finiscono in `saltati` col ramo `budget` e la risposta
porta `parziale: true`. Su quei DB si rilancia con `db_name`. Un `saltati` di ramo
`decorazione` (dalla 0.98.43) dice un'altra cosa: le righe ci sono, ma di quel DB non si è potuto
leggere chi parla (`speaker`, `voice`) o la finestra di testo, di solito perché era occupato in
quel momento. Per quelle righe non dedurre chi parla: rilancia, o chiedi `get_context`.
Sulle query **esatte** l'ibrido non batte `search` — è tarato per non
peggiorarle, non per vincerle. Se cerchi un termine preciso, usa `search`.

**E un modello più grande?** Il 27/09/2026 il banco è stato ripetuto con due
modelli più recenti, EmbeddingGemma-300m e snowflake-arctic-embed-m-v2.0, contro
e5-small. Ricostruire l'indice intero con ciascuno voleva dire giorni di calcolo,
quindi il confronto è avvenuto su un insieme fisso, uguale per tutti: i bersagli,
i primi 50 risultati di FTS5 e di e5-small per ogni query, e 1.500 messaggi
casuali (5.546 pezzi). Il perimetro è diverso da quello della tabella sopra, e i
numeri vanno letti tra loro:

| | e5-small | EmbeddingGemma-300m | arctic-embed-m-v2.0 |
|---|---|---|---|
| solo vettori (primi 10) | **4/9** | 3/9 | 3/9 |
| ibrido (primi 10) | 5/9 | **6/9** | 5/9 |
| pezzi al secondo sul PC | **2,6** | 0,8 | 0,7 |

Nessuno batte e5-small sui soli vettori. Gemma guadagna una query nell'ibrido, in
un banco che la favorisce (l'insieme contiene i vicini di e5-small, non i suoi), al
prezzo di 3,4 volte il calcolo. **Resta e5-small**: il confronto si riapre per un
modello che vinca sui soli vettori.

## I parametri

| parametro | default | cosa fa |
|---|---|---|
| `query` | — | la domanda in linguaggio naturale, come la diresti a voce. È il segnale per i vettori |
| `query_fts` | `""` | un'espressione FTS5 (la sintassi di `search`) per il ramo full-text. Se manca, il ramo FTS ne ricava una dalle parole di `query` |
| `db_name` | `""` | un DB (qualunque ruolo abbia); vuoto = i DB del perimetro di `ruoli`. In quelli senza indice si cerca solo per parole, e `modi` lo dice |
| `ruoli` | `""` | dove cercare senza `db_name` (dalla 0.74.0): `""` = primari e non dichiarati; `tutti` = ogni DB tranne i riservati, che apre solo se `ARCHIVE_TUTTI_APRE_I_RISERVATI=1` nel `.env` (dalla 0.98.38, [ARCHIVE.md](ARCHIVE.md)); oppure ruoli separati da virgole (`primario`, `fotografia`, `riscontro`, `riservato`, `non dichiarato`). Il riservato si interroga nominandolo: con `db_name` o con `riservato` fra i ruoli. I DB lasciati fuori tornano in `fuori_perimetro`, raggruppati per ruolo |
| `limit` | 20 | righe restituite, da 1 a 200: oltre 200 si tiene 200, sotto 1 è un errore |
| `since` / `until` | `""` | finestra temporale (ISO, `ts >= since`, `ts <= until`), come in `search`. Vale per **tutte e due** le liste; le righe senza ts restano fuori |
| `campi` | `tutto` | `testo` tiene solo le righe che hanno parole, anche nel ramo vettoriale (un vettore non dice se ha colpito le parole o le azioni) |
| `speaker` | `""` | chi ha scritto la riga (`human`, `assistant`, `tool`, `system`, `other`, `unknown`), come in `search`. Filtra tutte e due le liste |
| `k_rrf`, `peso_fts` | 30, 1.5 | la fusione: i valori misurati. Cambiarli è un esperimento, non una regolazione |
| `snippet_tokens` | 64 | lunghezza dello snippet FTS (64 è anche il tetto di FTS5: oltre, tronca in silenzio). Era 32 fino alla 0.64.4 |
| `passaggio` | 120 (dalla 0.90.0; prima 0) | un numero di parole, fino a 400 (0 = lo snippet): sostituisce lo snippet con la finestra di quel numero di parole dove i termini della domanda sono più fitti, presa dal testo **intero** (sotto) |
| `riformulazioni` | nessuna | fino a 3 altri modi di dire la domanda. Ognuno porta le sue due liste, la fusione resta una e il `limit` lo stesso (sotto). Vuote e doppioni si scartano, più di 3 è un errore; `query_fts` vale solo per la domanda |

Con `speaker`, sui DB che hanno `idx_voce` (dalla 0.98.76) i vicini si cercano **solo fra i pezzi di
quella persona**: prima si prendevano i più vicini di tutti e si scartavano gli altri, e dove una
persona ha scritto poco le sue parole quasi non uscivano. I suoi vettori si leggono una volta e
restano in memoria (fino a 30.000 pezzi per DB, 128 MB in tutto); oltre, si cercano sulla `vec0`.

Con un filtro (`speaker`, `since`, `until`) il ramo vettoriale chiede al knn più
vicini (10 volte `max(limit, 40)` invece di 3, entro i 400 pezzi che il knn restituisce al
più), perché dopo gli scarti resti una lista vera
da fondere. Il filtro si applica **dopo** il knn: se nella finestra non c'è niente
di vicino alla domanda, il ramo vettoriale torna vuoto e la risposta è quella di FTS5.

### Leggere il punto, non l'inizio: snippet e passaggio (0.65.0)

Lo stesso banco, con un secondo conteggio, S: l'elemento **si legge** nello snippet, senza
aprire il file (almeno quattro parole di fila di una citazione della risposta attesa).

| prime 10 righe | vocali | gruppo Telegram | 21 verbali |
|---|---|---|---|
| snippet di 32 token (il default fino alla 0.64.4) | 9 su 30 | 12 | 9 |
| snippet di 64 token (il default ora) | 13 | 12 | 11 |
| `passaggio=120` | 14 | 12 | 12 |
| `passaggio=200` | 17 | 12 | 12 |
| `passaggio=200`, `limit=20` | 20 | 16 | 14 |

Il guadagno sta tutto sui testi lunghi: un messaggio di Telegram entra già intero nello
snippet. Il passaggio costa token, circa 270 per riga a 200 parole: si chiede quando
si leggono vocali, verbali o chat lunghe, non per ogni ricerca.

**Dalla 0.90.0 il default è 120.** Il banco grande della ricerca (167 domande scritte alla cieca su
sette DB, giudicate da un LLM sulla scala 0-3 di UMBRELA, 15/10/2026) ha misurato la lettura sulle
sessioni di claude.ai, Claude Code e Roo, dove i messaggi sono lunghi: con `passaggio=120` la risposta
si legge nel risultato in 24 domande in più e 5 in meno rispetto allo snippet da 64 token (test del
segno, p = 0,0005). A 200 parole il guadagno in più non è significativo (+10/−4, p = 0,18). Il prezzo:
su 10 righe ~1.600 token invece di ~1.100. `passaggio=0` torna allo snippet corto.

**Dalla 0.91.0 le copie di testo arrivano una volta, e i candidati non scendono sotto 40×3.** Il
banco grande (303 domande) ha trovato altre due cose. Il 5% dei posti fra le prime 10 righe ripeteva un
testo già mostrato (un prompt incollato più volte, una routine che si ripete): ora resta la prima riga,
con `copie` e `copie_uuid`. E ogni ramo portava candidati in proporzione a `limit` (×3): con 20 righe,
60 per ramo, e la RRF non vedeva le righe che stanno a metà di tutte e due le liste. Ora i candidati si
contano da `max(limit, 40)`. Insieme, misurati con la nDCG@10 «con novità» (una copia già mostrata
vale 0): +0,021, meglio in 94 domande e peggio in 42, p < 0,0001; da sole, le copie +0,006 senza
nessuna domanda peggiorata, il minimo di candidati +0,014. Nessun token in più nella risposta.

**Dalla 0.74.0 lo snippet delle righe trovate per senso viene dal pezzo che ha colpito**
(P4). Prima era l'inizio del messaggio, anche quando il pezzo vicino alla domanda stava
migliaia di caratteri più in là. L'indice sa quale pezzo ha vinto: il suo rowid meno il
`primo_chunk` del registro dà la finestra, e lo snippet (60 parole, attorno ai termini
della domanda se ci sono) si prende da lì. La riga lo dice in `pezzo` (0 = il primo). **Vale solo con
`passaggio=0`**: col default (`passaggio=120`, dalla 0.90.0) al posto dello snippet arriva
la finestra più fitta del testo intero, e il campo `pezzo` non c'è. E vale
solo se il testo è ancora quello indicizzato: se l'impronta non combacia resta l'inizio.
Il pezzo può cadere nelle azioni (l'indice legge anche `tools` e `attachments`), e allora
lo snippet è quello. Le righe trovate anche da FTS5 tengono lo snippet di FTS5.

### Le riformulazioni, e quanto valgono (0.64.0)

È la tecnica nota come *RAG-Fusion*, o *multi-query retrieval*: la stessa domanda detta in due
o tre modi diversi, le liste fuse con RRF. Una riga che torna in più formulazioni somma i punti
e sale.

L'idea arriva dai test di graphify sull'archivio (fine settembre 2026), dove «riformulare»
sembrava valere quanto il grafo. Rimisurata a parità di righe, vale meno. Il banco usa 10
domande con criterio cieco (6 elementi ciascuna, su due corpus: un gruppo Telegram e 21 verbali)
e conta un elemento quando un suo file-prova è fra le prime k righe:

| | prime 10 righe | prime 20 |
|---|---|---|
| la sola domanda | 22 e 21 su 30 | 27 e 29 |
| domanda + 2 riformulazioni, una fusione | **23 e 24** | 27 e 29 |

Il guadagno c'è solo quando si leggono pochi risultati. Il confronto di settembre sommava tre
top-10, cioè 30 righe contro 10. Con il `limit` di default la domanda da sola trova già quasi
tutto: dove manca qualcosa, di solito è lo snippet che non arriva al punto, non il file che
non si trova.

## I quattro pezzi

| pezzo | dove vive | perché lì |
|---|---|---|
| il **codice di ricerca** (embedding della query + knn + fusione) | immagine `archive-mcp` | ~35 MB di dipendenze: onnxruntime, tokenizers, sqlite-vec, numpy |
| il **modello** (`model.onnx` + `tokenizer.json`) | volume, `/var/lib/archive/models/e5-small/`; lo mette lì `vps1777 indice-modello` | ~490 MB (`model.onnx` 470 MB, cioè 449 MiB; `tokenizer.json` 17 MB): nell'immagine peserebbero su ogni pull, e si aggiornano senza rilasciare una versione |
| l'**indice** (`<nome-db>.vec.db`) | volume, accanto al suo DB | indicizzare il corpus costa decine di ore di CPU: si fa **fuori** e l'indice viaggia come artefatto |
| il **costruttore** dell'indice | repo, `services/archive-mcp/tools/costruisci_indice.py`, copiato anche nell'immagine `archive-mcp` | la prima costruzione gira sul PC, nell'ambiente del lock di archive-mcp, o sulla VPS a tratti; gli aggiornamenti notturni girano sulla VPS nella stessa immagine (servizio `indice-notturno`) |

Tre conseguenze volute:
- il **DB dell'archivio non viene toccato**: la sua firma non cambia, i backup
  non si gonfiano, e un archivio senza indice funziona come prima;
- l'indice si **rigenera senza rifare il DB** (e viceversa);
- la ricerca ibrida **degrada dichiarando**. Un DB senza indice si cerca per parole, e la
  risposta lo dice (vedi [Come ha cercato](#come-ha-cercato-modo-e-modi)). Se invece un
  indice c'è e manca il modello, è un guasto: solleva un errore che dice cosa manca e come
  rimediare. *Un risultato dimezzato che sembra intero è peggio di un errore.*

### Come ha cercato: `modo` e `modi`

Dalla 0.98.60 ogni risposta di `search_ibrida` e di `precedenti` dice come ha cercato.
`modi` raggruppa **tutti** i DB del perimetro per come ci ha cercato (`{modo, db: [nomi], perche?}`;
nella 0.98.60 era una voce per DB), `modo` li riassume:

| `modo` | che cosa è successo in quel DB |
|---|---|
| `ibrida` | per parole e per senso, fuse |
| `senso` | solo per senso: la domanda non ha parole utili (solo articoli, numeri, parole vuote), o il full-text non si è potuto usare |
| `parole` | solo per parole: il DB non ha un indice, o i suoi vettori non si sono potuti usare. Una riga che dice la stessa cosa con altre parole **non si trova** |
| `nessuno` | **non ha cercato**: il perché è in `saltati` |

In testa alla risposta `modo` può valere anche `mista`: non lo stesso in tutti i DB in cui ha
cercato. `nessuno` in testa vuol dire che non ha cercato da nessuna parte: per esempio una
domanda senza parole utili dove nessun DB ha un indice. Zero righe, lì, non è un «non c'è».

Fino alla 0.98.59 un DB senza indice non veniva guardato nemmeno per parole, e senza nessun
indice nel perimetro la ricerca era un errore.

## Perché ONNX e non torch

Il modello serve al server per una cosa sola: trasformare **la query** in un
vettore. Con torch + sentence-transformers sarebbero ~1 GB di immagine e ~1,5 GB
di RAM: su una VPS da 3,8 GB con sei container è una tassa che non ripaga.
L'export ONNX dello stesso modello dà vettori **identici** — misurato:
`cosine = 1.000000` contro sentence-transformers, quindi il verdetto del banco
resta valido — in ~25 ms per query.

Il costruttore usa lo **stesso** export ONNX anche per i testi indicizzati. Il
POC li aveva calcolati con sentence-transformers: confrontati col costruttore il
24/09/2026 (80 messaggi, 195 pezzi) danno ancora `cosine = 1.000000`. Un indice
del POC e uno del costruttore parlano lo stesso spazio.

La quantizzazione int8 (113 MB invece di 449) è stata misurata e **scartata**:
`cosine 0.985–0.990`, cioè vettori diversi da quelli con cui l'indice è stato
costruito. Risparmiare 336 MB cambiando il metro a metà esperimento non è
un'ottimizzazione.

## Il modello: scaricarlo (`vps1777 indice-modello`)

Il repo del modello su Hugging Face contiene un **ONNX ufficiale**
(`intfloat/multilingual-e5-small`, `onnx/model.onnx`, dal 08/09/2023, licenza MIT).
Dalla 0.55.0 il prodotto usa quello, **a revisione fissa** e verificato byte per
byte: revisione, dimensioni e sha256 dei due file stanno in `MODELLO_INDICE`
(`tools/vps1777.py`), e un file che non combacia non prende mai il posto di quello
buono.

```bash
# sulla VPS: nel volume, dove lo legge archive-mcp
vps1777 indice-modello
# sul PC, dal checkout del repo: in una cartella, per il costruttore
python3 tools/vps1777.py indice-modello --dest ~/e5-small
```

Il grafo ufficiale restituisce l'hidden state del modello, non il vettore: il
**mean-pooling** pesato con `attention_mask` e la **norma L2** li fa
`semantica.codifica`, lo stesso punto da cui passano la query del server e i testi
del costruttore (così i due lati non possono divergere). Il grafo chiede anche
`token_type_ids`, che vanno a zero.

**È lo stesso metro dell'export fatto a mano?** Lo stesso spazio, non gli stessi byte. I pesi e il
vocabolario sono uguali, ma i due tokenizer trattano gli spazi in modo diverso. Rimisurato il
22/12/2026: sui testi con gli stessi token il coseno minimo è 0,9999996; il 9% dei testi (162 su 1.800)
prende qualche token in più, e lì il minimo è 0,9938, il mediano 0,9998. Sulle 111 domande del banco, con
un file o con l'altro i primi 10 risultati hanno il 99,2% dei messaggi in comune. Sugli archivi di
codice la differenza è più piccola: 578 pezzi, minimo 0,9986, quattro sotto 0,9999. (La misura del 26/09, 40
righe a caso, diceva solo 0,9999996: il caso che differisce non l'aveva incontrato.)

**Due file diversi, e quando si possono confrontare.** L'impronta (`modello_impronta`, lo sha dei due file)
dice quali byte hanno prodotto un indice. I file che danno lo stesso spazio stanno in un elenco chiuso,
`IMPRONTE_EQUIVALENTI` in `services/archive-mcp/app/semantica.py`, ognuno con la sua misura. Lo stesso
confronto lo fanno la ricerca e il costruttore:
- impronte uguali, o tutte e due nell'elenco: l'indice si serve e si aggiorna;
- un'altra impronta, anche con lo stesso nome di modello: quel DB si cerca solo per parole, e la risposta lo
  dice in `saltati` (ramo `vettori`); il costruttore chiede `--ricostruisci`;
- nessuna impronta (gli indici di prima del 24/09/2026): valgono come l'export a mano, con cui sono nati.

Un aggiornamento con l'altro file mescola i vettori dei due: la chiave `impronte` della scheda dice tutti
i file che ci hanno scritto.

`vps1777 indice-modello` **non sostituisce** un modello diverso già presente senza `--sostituisci`, e lo dice.

Perché questo file e non un export nostro pubblicato: la qualità è identica (è lo
stesso modello), la **provenienza** è verificabile da chiunque contro il repo
dell'autore, e non c'è un file da 449 MB da ospitare e mantenere. È anche la strada
per il giorno in cui un modello migliore passerà il banco dei 9 bersagli.

### Com'era: l'export a mano (fino alla 0.54.0)

Fino alla 0.54.0 il modello si esportava sul PC con torch, con pooling e norma
**dentro** il grafo. L'installazione dell'autore gira ancora con quel file (e il suo
indice è legato a quell'impronta). Lo script, per chi deve rifarlo identico:

```bash
# export ONNX con pooling e normalizzazione DENTRO il grafo
# (così il runtime non li replica e non può sbagliarli in modo diverso)
python - <<'PY'
import torch, torch.nn as nn
from transformers import AutoTokenizer, AutoModel
NOME, OUT = "intfloat/multilingual-e5-small", "e5-small"
tok = AutoTokenizer.from_pretrained(NOME); base = AutoModel.from_pretrained(NOME).eval()
tok.save_pretrained(OUT)
class E5(nn.Module):
    def __init__(s, m): super().__init__(); s.m = m
    def forward(s, input_ids, attention_mask):
        h = s.m(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state
        w = attention_mask.unsqueeze(-1).float()
        e = (h * w).sum(1) / w.sum(1).clamp(min=1e-9)
        return e / e.norm(dim=1, keepdim=True).clamp(min=1e-12)
enc = tok(["query: x"], return_tensors="pt")
torch.onnx.export(E5(base).eval(), (enc["input_ids"], enc["attention_mask"]),
    f"{OUT}/model.onnx", input_names=["input_ids", "attention_mask"],
    output_names=["embedding"], opset_version=17, dynamo=False,
    dynamic_axes={"input_ids": {0:"b",1:"s"}, "attention_mask": {0:"b",1:"s"}, "embedding": {0:"b"}})
PY
```


## L'indice: il costruttore

### Dove gira e come si lancia

`services/archive-mcp/tools/costruisci_indice.py` sta nel repo, accanto al
server che legge ciò che scrive. Fino al 24/09/2026 l'indice lo scriveva un
prototipo del POC tenuto fuori dal repo: aveva il DB sorgente scritto nel
codice, selezionava solo per finestra di ts (le righe senza ts non entravano
mai, e nessuno lo diceva) e non scriveva `indice_meta`, che fu aggiunta a mano.

Gira **sul PC**, **nell'ambiente del lock di archive-mcp**: onnxruntime,
tokenizers e sqlite-vec hanno le stesse versioni del server, e non c'è nessuna
dipendenza in più. Dalla 0.57.0 il Dockerfile lo copia anche nell'immagine di
archive-mcp (`/app/tools/costruisci_indice.py`): lì lo usa il job notturno sulla VPS
(§ «L'aggiornamento notturno»), con le stesse versioni con cui il server legge l'indice.

```bash
cd services/archive-mcp
uv sync --frozen
uv run python tools/costruisci_indice.py \
    --db /percorso/copia-archivio.db --modello /percorso/e5-small \
    --dal 2026-05 --al 2026-07 --senza-ts escludi
```

Il DB si apre in **sola lettura** (`mode=ro`): il costruttore non può scriverci.
Lavoralo comunque su una **copia**: il costruttore legge il DB con più query in
sequenza, e un DB che un ingest sta scrivendo potrebbe mostrargli due stati
diversi. L'indice esce accanto al DB (`<nome-db>.vec.db`) o dove dice `--out`,
che deve finire in `.vec.db`: è così che il server lo trova, ed è così che lo
scan dei DB non lo scambia per un archivio.

### Cosa entra in un vettore

- **Il testo** di un messaggio è `content` + `attachments` + `tools`. Dai campi
  JSON si tengono solo le stringhe e si scartano i payload binari (data-URI, PNG
  in base64). ⚠️ Il testo utile vive anche nei tool-call: un indice sul solo
  `content` è cieco proprio dove la scoperta proattiva serve (misurato nel POC).
- **I pezzi**: finestre di 1400 caratteri con 200 di sovrapposizione, al più 12
  per messaggio. 1400 caratteri sono ~400-460 token e5, dentro il limite di 512.
  Sotto i 40 caratteri un messaggio non si indicizza, ma si conta («troppo
  corti»). È il chunking che nel POC ha raddoppiato il recall sui messaggi lunghi.
- **Il prefisso**: ogni pezzo va al modello come `passage: <testo>`, gemello del
  `query: <domanda>` del server. È il contratto di e5: senza, la qualità cala.

### Il metro è quello del server, importato e non ricopiato

Un indice costruito con un metro diverso da quello della query produce vicini
insensati **senza errori**. Per questo il costruttore non ricopia niente da
`services/archive-mcp/app/semantica.py`, lo importa:

| cosa | da dove |
|---|---|
| apertura del modello (tokenizer, troncatura a 512) | `semantica.apri_modello`, la stessa funzione del server |
| codifica di un lotto di testi | `semantica.codifica`, da cui passa anche `embed_query` |
| prefissi | `semantica.PREFISSO_PASSAGGIO` (`passage: `) accanto a `PREFISSO_QUERY` (`query: `) |
| tabella e dimensione | `semantica.TABELLA` (`vec_chunk_small`), `semantica.DIM` (384) |

Quando queste funzioni sono state estratte dal server (24/09/2026), i vettori
della query sono rimasti identici byte per byte a quelli di prima.

In più il costruttore controlla ogni lotto: ogni vettore deve avere 384
dimensioni, e il primo vettore di ogni lotto deve avere norma 1 dopo
`semantica.codifica` (che fa pooling e norma da sé quando il grafo restituisce
l'hidden state, come l'ONNX ufficiale). Un grafo che restituisce vettori già «finiti»
ma non normalizzati, o un altro modello, viene rifiutato.

### Il perimetro: si dichiara sempre

| parametro | cosa entra |
|---|---|
| `--tutto` | tutto il DB |
| `--dal X --al Y` | `ts >= X AND ts < Y` (stringhe ISO, `al` escluso; si può dare solo uno dei due) |
| `--project ETICHETTA` | etichetta esatta, o prefisso se finisce in `*` (`recupero:*`); ripetibile, le etichette vanno in OR |
| `--senza-ts includi` / `--senza-ts escludi` | solo con una finestra: le righe senza ts entrano o restano fuori |

- **Finestra ed etichette si combinano** in AND. `--tutto` non si combina.
- **Nel prefisso `_` e `%` sono lettere, non jolly**: `rec_x:*` non prende `recAx:1`.
- **Le righe senza ts.** Se la finestra lascerebbe fuori righe senza ts, il
  costruttore **si ferma**, dice quante sono e chiede di scegliere. La scelta
  finisce nel perimetro dichiarato («righe senza ts: escluse (1147)»). Senza
  finestra non c'è niente da scegliere: nessun filtro le esclude. Esempio
  reale: sulla copia del primario del 08/09/2026 le righe senza ts erano
  **1.147**, e il prototipo le escludeva tutte.
- **Senza parametri di perimetro**, un indice esistente si aggiorna col
  perimetro che dichiara lui (`perimetro_json`). Un indice nuovo senza perimetro
  viene rifiutato, con l'elenco delle scelte.
- **Un perimetro vuoto** (0 messaggi), o senza nessun messaggio indicizzabile,
  viene rifiutato senza scrivere niente: un indice vuoto sembrerebbe un indice.

### Cosa c'è nel file `<nome-db>.vec.db`

| tabella | cosa contiene | chi la legge |
|---|---|---|
| `vec_chunk_small` | `vec0(embedding float[384], +msg_rowid integer)`: un vettore per pezzo, col rowid del messaggio | il server (knn) |
| `indice_meta` | `(chiave, valore)`: la scheda dell'indice, sotto | il server (4 chiavi) e il costruttore |
| `indice_righe` | `(msg_rowid, uuid, impronta, primo_chunk, n_chunk)`: il **registro**, un messaggio per riga | il costruttore (l'incrementale) e il server (la verifica) |

I vettori di un messaggio hanno rowid contigui (`primo_chunk` … `primo_chunk +
n_chunk - 1`), assegnati dal costruttore: toglierli non richiede di scorrere la
tabella. `impronta` è lo sha256 (32 cifre esadecimali) del testo indicizzato.

### `indice_meta`: la scheda dell'indice

La scrive il costruttore, a ogni passaggio. Il server ne restituisce quattro chiavi a
ogni ricerca, in `indici[]`: `perimetro`, `messaggi` (come `messaggi_indicizzati`),
`modello` e `generato`. Senza il perimetro, un indice parziale produce zeri che
sembrano assenze.

| chiave | cosa dice |
|---|---|
| `perimetro` | il perimetro in chiaro, come lo mostra il server (`ts >= 2026-05 AND ts < 2026-07 · righe senza ts: escluse (1147)`) |
| `perimetro_json` | lo stesso, in forma ripetibile: lo rilegge l'incrementale |
| `modello` | il nome del modello (`intfloat/multilingual-e5-small`) |
| `modello_impronta` | sha256 di `model.onnx` + `tokenizer.json` (32 cifre): due export diversi dello «stesso» modello hanno impronte diverse |
| `dim`, `tabella`, `chunk`, `prefisso` | il metro: 384, `vec_chunk_small`, `1400/overlap 200/cap 12`, `passage: ` |
| `messaggi`, `vettori` | i messaggi con almeno un vettore e i vettori in tabella |
| `messaggi_perimetro`, `messaggi_corti`, `righe_senza_ts` | i messaggi nel perimetro, quelli sotto i 40 caratteri, le righe senza ts nel resto del filtro |
| `db_sorgente`, `db_righe`, `db_max_rowid` | il nome del DB (senza percorso), le sue righe e il suo rowid massimo alla generazione |
| `generato` | data e ora UTC della generazione |
| `costruttore` | `costruisci_indice 1.0` |
| `impronte` | JSON: ogni file del modello che può aver messo vettori nell'indice, dal più vecchio (`modello_impronta` dice solo l'ultimo) |
| `ultimo_passaggio` | JSON: modo e numeri dell'ultimo passaggio (invariati, nuovi, cambiati, riassegnati, orfani, usciti, vettori tolti e aggiunti) |
| `stato` | `completo`; `in costruzione` solo nel `.parziale` |

### Tutte le opzioni

| opzione | cosa fa |
|---|---|
| `--db PERCORSO` | il DB dell'archivio (obbligatorio; aperto in sola lettura) |
| `--modello CARTELLA` | `model.onnx` + `tokenizer.json`; obbligatorio per costruire, non per `--controlla` |
| `--out PERCORSO` | l'indice da scrivere (default: `<nome-db>.vec.db` accanto al DB) |
| `--tutto`, `--dal`, `--al`, `--project`, `--senza-ts` | il perimetro, sopra |
| `--ricostruisci` | riparte da zero invece di aggiornare; senza perimetro ricostruisce quello dichiarato dall'indice |
| `--controlla` | confronta indice e DB senza scrivere niente |
| `--lotto N` | pezzi per lotto e per transazione (default 96) |
| `--thread N` | thread di onnxruntime (default: tutti i core) |
| `--sotto-lotto N` | pezzi per chiamata al modello (default 16): più piccolo, meno RAM (~0,9 GB di picco a 1-4 pezzi, ~1,2 GB a 16, misurato il 26/09) |
| `--json` | l'esito in JSON su stdout, per le macchine |

### Cosa stampa, e come esce

Una costruzione su un DB sintetico di 6 messaggi (uno senza ts, uno troppo corto):

```
indice: sintetico.vec.db  (ricostruzione)
perimetro: ts >= 2026-05 AND ts < 2026-07 · righe senza ts: incluse (1)
messaggi nel perimetro: 6 · con testo indicizzabile: 5 · troppo corti: 1
righe senza ts nel resto del filtro: 1
registro prima: 0 messaggi
  invariati: 0
  nuovi: 5
  testo cambiato (stesso uuid): 0
  rowid riassegnato a un altro uuid: 0
  orfani (rowid sparito dal DB): 0
  usciti dal perimetro: 0
vettori tolti: 0 · aggiunti: 5
dopo: 5 messaggi · 5 vettori (registro e tabella vec0 quadrano)
```

L'avanzamento va su stderr (`1079/1203 messaggi · 3274 vettori · 2.3 vett/s`).

| esito | significato |
|---|---|
| 0 | indice scritto; con `--controlla`, indice in pari col DB |
| 1 | solo con `--controlla`: l'indice non è in pari (i numeri dicono perché) |
| 2 | rifiutato o non misurabile: il messaggio dice cosa manca e come rimediare |
| 130 | interrotto (Ctrl-C): il lavoro fatto resta nel `.parziale` |

## Aggiornare l'indice: l'incrementale e il rowid

L'indice lavora sul `rowid` di `messages`, e l'indexer fa `INSERT OR REPLACE`
sull'uuid: un re-ingest dà **rowid nuovi** alle righe rimpiazzate. Un indice
vecchio ha allora vettori appesi a rowid che non esistono più (il risultato
sparisce senza errori) o a rowid **riusati** da un altro messaggio (il messaggio
sbagliato, restituito per il senso di un altro).

Il registro `indice_righe` serve a vederlo. Rilanciare il costruttore su un
indice esistente lo confronta col DB e dice, coi numeri:

| categoria | cosa è successo | cosa fa |
|---|---|---|
| invariati | stesso rowid, uuid e testo | niente |
| nuovi | nel perimetro, non ancora indicizzati | li indicizza |
| testo cambiato | stesso rowid e uuid, testo diverso | toglie e ricalcola |
| rowid riassegnato | allo stesso rowid ora c'è un altro uuid | toglie e, se nel perimetro, ricalcola |
| orfani | il rowid non esiste più nel DB | toglie |
| usciti dal perimetro | ancora nel DB, ma fuori dal perimetro (o ora troppo corti) | toglie |

Lo stesso meccanismo fa crescere l'indice **a scaglioni**: allargare la finestra
aggiunge solo i messaggi nuovi, restringerla toglie quelli usciti.

Prima di pubblicare, il numero di vettori nella tabella vec0 deve essere uguale
alla somma di `n_chunk` nel registro. Se non lo è, l'indice non viene
pubblicato: un vettore che il registro non spiega è un orfano che il server
servirebbe.

- **`--controlla`** fa lo stesso confronto **senza scrivere niente** ed esce 1 se
  l'indice non è in pari. Serve dopo un re-ingest e prima di caricare un indice
  sulla VPS.
- **Un cambio di metro** (un altro export del modello, riconosciuto
  dall'impronta; un altro chunking o prefisso) rifiuta l'incrementale e chiede
  `--ricostruisci`: vettori di due metri nello stesso indice danno vicini
  insensati senza errori.
- **Un indice del POC** non ha registro: l'incrementale lo rifiuta e chiede una
  ricostruzione, una volta sola. `--controlla` su di lui dice solo gli orfani
  (rowid spariti dal DB), dichiara che il resto non è verificabile, ed esce 2 se
  non ne trova, 1 se ne trova.
- **Il lavoro passa da `<nome-db>.vec.db.parziale`**, un lotto per transazione:
  registro e vettori di un messaggio entrano insieme. Se si interrompe,
  rilanciando lo stesso comando si riprende senza rifare ciò che è fatto (modo
  «ripresa»). Per l'incrementale l'indice esistente si copia prima in un file a
  parte, rinominato in `.parziale` solo a copia finita. L'indice servito viene
  sostituito solo alla fine, a conti quadrati.

## L'aggiornamento notturno sulla VPS (`vps1777 indice-notturno`)

**Lo stato di ogni indice si vede in `/admin/archive`** (dalla 0.79.0, P13), colonna «per senso»:
*allineato*, *da aggiornare* (sono arrivate righe dopo l'ultima costruzione: quante, e il
comando `vps1777 indice-notturno --db <nome>`), *nessun indice* (si mette in coda, o si costruisce sul PC:
§ «Attivare la ricerca per senso»), *senza registro* (un indice vecchio da ricostruire sul PC, il
timer lo rifiuta), *illeggibile* (il file dell'indice non si apre: il motivo è nella cella). Le righe «arrivate dopo» sono quelle oltre l'ultimo `msg_rowid` del registro:
non tutte finiranno nell'indice, perché le troppo corte restano fuori. Un DB cambiato solo nei metadati
(ruolo, descrizione) resta *allineato*, con una nota: la data del file da sola non basta (0.79.1).

Dalla 0.57.0, dopo un ingest, l'indice si può aggiornare da solo, sulla VPS, di notte.
Il timer `vps1777-indice-notturno.timer` (03:30, con un ritardo casuale fino a 30')
lancia `vps1777 indice-notturno`, che:

- guarda nel volume gli indici che **esistono già** e, per ognuno, se il suo DB è
  **più recente** dell'indice. Conta la data del file: anche un cambio solo di ruolo o
  descrizione fa partire un giro, che non trova niente da aggiungere ma rilegge il
  perimetro (il modello non lo carica). Nelle notti in cui nessun DB è cambiato esce in
  un secondo;
- per quei DB fa girare il costruttore **in modo incrementale** (senza perimetro: vale
  quello dichiarato dall'indice) nel servizio compose `indice-notturno`: stessa immagine
  di archive-mcp, **limite di memoria 1300m**, una CPU, **nessuna rete**, 1 thread,
  sotto-lotti da 4. Se sfora la memoria, l'OOM killer del container uccide il job e non
  archive-mcp: l'indice servito resta quello di prima e il lavoro fatto sta nel
  `.parziale`;
- aggiorna ogni DB col **lucchetto dell'archivio** in mano (`var/archivio.lock`, lo stesso
  della coda d'indicizzazione e dei comandi `archive-*`): mai insieme a un ingest, così il
  costruttore non legge un DB mentre qualcuno ci scrive e i due tetti (1300m e 2g) non si
  sommano. Se un ingest lo tiene, aspetta; se l'archivio resta occupato più di 2 ore, i DB
  rimasti li prende la notte dopo (non è un errore);
- ha **5 ore in tutto**, attese comprese (dalla 0.98.60). Un DB che non finisce in tempo resta a
  metà: il costruttore si ferma a fine lotto (`--secondi`, esito 3), l'indice servito resta quello
  di prima e il giro dopo riprende dal `.parziale`, rileggendo il DB com'è in quel momento. Prima
  la unit lo uccideva a 6 ore; e se moriva a metà di una scrittura, i giri successivi non
  riuscivano più a riprendere;
- **non calcola due volte lo stesso testo** (dalla 0.98.70): i vettori di un testo che un altro indice dello
  stesso modello ha già si copiano, e un testo ripetuto nello stesso archivio si calcola una volta. L'indice che
  esce è identico. Prima di fidarsi di un indice il costruttore ricalcola otto dei testi che gli servono e
  confronta: se uno non torna, da quell'indice non copia, e lo dice. Per rifare un indice di cui non ti fidi:
  `vps1777 indice-notturno --accoda <db> --senza-riuso` riparte da zero una volta sola e calcola tutto, anche a
  tratti; fino ad allora resta servito quello vecchio. A indice pronto il comando dice quanti vettori sono copiati.
  Finché non è rifatto, gli altri indici possono ancora copiare da lui: se gli errori sono pochi, il confronto su otto
  testi può non vederli, e chi ha copiato va rifatto allo stesso modo. E se torni a una versione precedente alla
  0.98.73 con la richiesta ancora in coda, quella versione non la capisce: dopo, riaccodalo.
  Conta molto per le fotografie successive della stessa fonte: un archivio da 45.000 vettori,
  già tutti in un altro indice, è pronto in 8 secondi invece che in quasi 6 ore (misurato sul PC il 27/12/2026);
- **cede il posto** (dalla 0.98.70): se un caricamento o un aggiornamento aspetta l'archivio, il costruttore si
  ferma entro pochi secondi e riprende dopo di lui, da dov'era. Dalla
  0.98.71 vale anche per `vps1777 rollback`;
- **anche di giorno, se lo chiedi** (dalla 0.98.70): `vps1777 indice-notturno --di-giorno si` scrive
  `ARCHIVE_INDICE_DI_GIORNO=true` nel `.env`. Finché c'è una coda il giro dura fino a 21 ore invece di 5 (dalla 0.98.74 si ferma alle 01:00, a qualunque ora sia partito), sempre
  a una CPU su quelle della macchina. Finita la coda torna da sé alle 5 ore;
- **una prima costruzione la fa solo se gliela chiedi** (dalla 0.98.60): `--accoda <db>`, o dalla
  0.98.63 «Costruisci di notte» in `/admin/archive`, mette il DB in coda, e il giro lo costruisce a tratti, una notte dopo l'altra, dopo gli aggiornamenti.
  Prima i DB col ruolo `primario`, e fra pari il più piccolo. A una CPU si misurano ~2,2 pezzi
  al secondo: 100.000 vettori sono ~13 ore, cioè tre notti. Finché non è pronto il DB si cerca
  per parole. Chi ha fretta la fa sul PC («Attivare la ricerca per senso»);
- un indice che il costruttore rifiuta (del prototipo, senza registro, o costruito con un altro
  modello) resta com'è, e il comando lo dice. Per rifarlo si accoda: il lavoro riparte da zero una
  volta sola, e l'indice vecchio resta servito finché il nuovo non è pronto;
- scrive in `onboarding/indice_esiti/<db>.json` com'è andata l'ultima volta: `esito` (`pronto`,
  `a metà`, `da rifare`, `rifiutato`, `scaduto`, `ucciso`, `fallito`), quanti messaggi su quanti, e quante volte di fila è
  andata male.

Il timer **non lo accende l'installer**: ha senso solo quando un indice c'è già, o è in coda.

```bash
vps1777 indice-notturno --abilita       # accende il timer
vps1777 indice-notturno                 # un giro subito (quello che fa il timer)
vps1777 indice-notturno --disabilita    # lo spegne
```

**Quanto costa, e il compromesso.** La scelta di farlo sulla VPS è del 26/09/2026: tutto
automatico, niente PC. Il costo è la RAM. Il costruttore porta in memoria il modello,
circa 0,9 GB di picco con sotto-lotti piccoli, accanto ad archive-mcp, che ne tiene
~1,6 su 3,8. Il tempo: con una CPU ~1-1,5 vettori al secondo, quindi un ingest di
10.000 messaggi nuovi (~17.000 vettori) chiede ~3-5 ore di notte (stima dal banco del PC
a 1 thread, da rimisurare sulla VPS). La unit systemd gira a `Nice=15` e I/O `idle`,
ma il costruttore vive nel container, che non eredita quella priorità: lo contengono il
tetto di una CPU (`cpus: 1.0`) e quello di memoria (1300m) del servizio compose.

⚠️ Il costruttore legge il DB mentre esiste. Dalla 0.84.0 l'ingest di `/admin/archive`
gira come job a parte (servizio compose `ingest`, tetto 2g) quando arriva un file, anche
di notte; i due lavori si mettono in fila col lucchetto dell'archivio (`var/archivio.lock`),
quindi non leggono e scrivono lo stesso DB insieme e i due tetti non si sommano. Il giro
notturno non lancia `--controlla`: un disallineamento lo rivela un `--controlla` lanciato a
mano, e il giro della notte dopo, con l'incrementale, lo rimette in pari.

## La verifica nel server: `indici[].verifica`

Il costruttore rende l'indice coerente col DB **nel momento in cui lo
costruisce**. Ma il DB sulla VPS può essere re-ingerito dopo, e allora l'indice
caricato torna disallineato. Per questo anche `search_ibrida` verifica, a ogni
ricerca.

Se l'indice ha il registro, per ogni risultato vettoriale il server confronta
l'uuid registrato per quel rowid con l'uuid della riga in `messages`. Chi non
combacia **si scarta**: non viene mai restituito come se fosse giusto. La
risposta lo dichiara in un campo **in più** di ogni voce di `indici[]`; i campi
di prima non cambiano forma.

| campo | cosa dice |
|---|---|
| `registro` | `true` se l'indice ha il registro, `false` se è un indice vecchio non verificabile |
| `candidati` | quanti vicini del knn sono stati esaminati (non l'intero indice) |
| `scartati` | quanti sono stati tolti dai risultati: `rowid_assenti` + `uuid_diversi` |
| `rowid_assenti` | vicini il cui rowid non esiste più nel DB |
| `uuid_diversi` | vicini il cui rowid ora appartiene a un altro messaggio |
| `stato` | la frase per chi legge, con la cura |

I quattro stati possibili:

- `verificato: ogni risultato vettoriale combacia col DB (uuid per rowid)`;
- `niente da verificare: nessun risultato vettoriale in questa ricerca`: il ramo vettoriale
  non ha portato candidati (per esempio un filtro li ha tolti tutti);
- `indice disallineato col DB: N risultati vettoriali scartati (A rowid spariti,
  B rowid ora di un altro messaggio) — lancia …costruisci_indice.py --controlla
  su una copia del DB e aggiorna l'indice`;
- `indice senza registro: l'uuid dei risultati vettoriali non è verificabile …`:
  l'indice del POC. Si comporta come prima; i rowid spariti dal DB, che prima si
  scartavano in silenzio, ora si contano.

Il server scrive anche un avviso nel log quando scarta qualcosa.

⚠️ Cosa la verifica **non** vede:
- conta solo sui candidati di quella ricerca: zero scarti non certificano
  l'intero indice. Quello lo fa `--controlla`;
- un messaggio con lo **stesso** uuid e lo stesso rowid ma testo cambiato è il
  messaggio giusto con un vettore vecchio: il server non lo scarta, il
  costruttore lo vede («testo cambiato») e lo ricalcola.

## Quanto costa — misurato

Misurato il 24/09/2026 su un PC a 4 core e 8 thread (solo AVX2), sulla copia del primario, per una
finestra di due giorni (1.618 messaggi, 4.366 vettori):

| | |
|---|---|
| velocità | ~2,3 vettori al secondo (il prototipo con torch, 6 thread: ~3,0) |
| RAM | 1,9 GB al massimo |
| CPU | ~550% |
| risultato | gli stessi messaggi e lo stesso numero di vettori per messaggio del prototipo sulla stessa finestra |

Il costruttore manda al modello i testi di un lotto **ordinati per lunghezza, a
gruppi di 16** (`EmbedderOnnx`). La prima stesura li mandava tutti insieme, 96
alla volta: il padding portava ogni lotto alla lunghezza del più lungo, e l'arena
di onnxruntime era arrivata a **~12 GB** di RAM. Il risultato non cambia: il
pooling nel grafo pesa con `attention_mask`, quindi il padding non entra nel
vettore (riverificato: coseno 1.000000).

Stime, dalla velocità misurata (sono stime, non misure):

| perimetro | vettori | tempo a ~2,3 v/s |
|---|---|---|
| maggio–giugno 2026 (l'indice del prototipo) | ~139.000 | **~17 h** |
| luglio–settembre 2026 (pezzi contati dal prototipo sulla copia del 08/09) | ~282.000 | ~34 h |

**La corsa intera, misurata** (25-26/09/2026, stesso PC a 4 core / 8 thread, in uso normale, a
`nice` 15): il DB primario con `--tutto` — 266.219 messaggi, **452.311
vettori in 31 h 13'**, cioè **~4,0 vettori/s di media** (da ~2 all'avvio a 4,7 a
regime), 1,70 vettori per messaggio, indice di 735 MB. La finestra di due giorni qui
sopra sottostimava la velocità: era corta e comprendeva il riscaldamento.

Quanto pesa ciascuna famiglia di righe (dal registro `indice_righe`, stesso indice):

| righe | messaggi | vettori | vettori per messaggio |
|---|---|---|---|
| conversazioni | 213.259 | 306.317 | 1,4 |
| sotto-agenti (`subagent:*`) | 33.002 | 75.844 | 2,3 |
| log dei server MCP (`mcp-log:*`) | 18.250 | 66.536 | 3,6 |
| schede e memorie (`recupero:*`) | 1.708 | 3.614 | 2,1 |

I log MCP sono il 7% dei messaggi e il 15% dei vettori: righe lunghe (in media fino a
~21 KB per un server). Stanno in fondo al DB perché l'indexer li inserisce per ultimi,
e per questo l'ultimo tratto di una corsa `--tutto` va più piano dei primi: una stima
del tempo che resta fatta con la media dei vettori per messaggio sbaglia per difetto.

## Attivare la ricerca per senso (la prima volta)

Su un'installazione nuova `search_ibrida` cerca solo per parole, e lo dice (`modo: "parole"`).
Per attivare la ricerca per senso, su un DB `<nome-db>`:

1. **Il modello sulla VPS**, una volta: `vps1777 indice-modello` (vedi sopra).
   Da qui ci sono due strade. **Sulla VPS, senza un PC** (dalla 0.98.60): `vps1777 indice-notturno
   --accoda <nome-db>` e `vps1777 indice-notturno --abilita`; è lenta (~13 ore ogni 100.000
   vettori, 5 per notte) e non chiede altro. `--coda` dice a che punto è. **Sul PC**, più svelta:
2. **Il modello sul PC**, nella cartella che userai col costruttore:
   `python3 tools/vps1777.py indice-modello --dest ~/e5-small`.
**L'indice, in un gesto** (dalla 0.56.0), dal checkout del repo sul PC:

```bash
python3 tools/indice_semantico.py aggiorna --host <vps> --db <nome-db> \
    --modello ~/e5-small --tutto
```

Fa i passi 3-6 qui sotto con le loro guardie: copia il DB in streaming (senza file
temporanei sulla VPS) e ne controlla la coerenza (`PRAGMA quick_check`); parte
dall'indice che c'è già, nella cartella di lavoro (`--lavoro`, default
`~/archivio-indice`) o sulla VPS, così la costruzione è incrementale; costruisce,
controlla, e **non carica** se nel frattempo il DB sulla VPS è cambiato; carica su un
nome d'attesa e rinomina, così archive-mcp non legge mai un file a metà. Il perimetro
(`--tutto`, `--dal/--al`, `--project`) serve solo la prima volta. Una costruzione
interrotta si riprende rilanciando con `--senza-copia`; `--non-caricare` si ferma
prima del caricamento. Esce 0 a indice caricato, 1 se un passo fallisce, 2 se
rifiuta (DB cambiato, perimetro mancante).

Oppure a mano, un passo per volta:

3. **Una copia del DB sul PC**, presa mentre non c'è un ingest in corso:

   ```bash
   ssh <vps> 'docker cp vps1777-gateway-1:/var/lib/archive/db/<nome-db>.db /tmp/'
   scp <vps>:/tmp/<nome-db>.db ./ && ssh <vps> 'rm /tmp/<nome-db>.db'
   ```

4. **La costruzione**, sul PC, nell'ambiente del lock di archive-mcp. Si può
   interrompere e riprendere rilanciando lo stesso comando.

   ```bash
   cd services/archive-mcp
   uv run python tools/costruisci_indice.py --db /percorso/<nome-db>.db \
       --modello ~/e5-small --tutto
   ```

   **Quanto costa**: su un PC a 4 core / 8 thread ~4 vettori al secondo, cioè
   **~7 ore ogni 100.000 vettori** (in media 1,7 vettori per messaggio; vedi
   «Quanto costa»). `--dal/--al` o `--project` costruiscono un pezzo alla volta.

5. **Il controllo**: `--controlla` deve uscire 0 («in pari col DB»).

   ```bash
   uv run python tools/costruisci_indice.py --db /percorso/<nome-db>.db --controlla
   ```

6. **Il caricamento**, come sotto.
7. **La prova**: una `search_ibrida` qualunque deve rispondere con
   `indici[].verifica.registro: true` e `scartati: 0`.

**Dopo ogni re-ingest** di quel DB: una copia nuova sul PC, il costruttore
**senza parametri di perimetro** (aggiorna in modo incrementale col perimetro
che l'indice dichiara), `--controlla`, caricamento. Se `search_ibrida` dichiara
scarti, è questo il segnale che il giro va rifatto.

Un indice del prototipo (senza il registro `indice_righe`) funziona, ma
`indici[].verifica` dice `registro: false` e il primo aggiornamento chiede
`--ricostruisci`.

## Caricare gli artefatti sulla VPS

Il volume `archive-data` è montato **read-only** su `archive-mcp` (che legge) e
**read-write** sul gateway (che scrive): gli artefatti passano da lì.

```bash
scp <nome-db>.vec.db <vps>:/tmp/
ssh <vps> 'docker cp /tmp/<nome-db>.vec.db \
    vps1777-gateway-1:/var/lib/archive/db/ && rm /tmp/<nome-db>.vec.db'
```

Il modello non passa di qui: lo mette nel volume `vps1777 indice-modello`.

Nessun riavvio: la registry dei DB si ricarica da sola quando la dir cambia (un
`.vec.db` nuovo cambia la firma della dir, quindi anche le connessioni con
l'indice agganciato si riaprono), e il modello si carica alla prima ricerca
ibrida.

**Il modello caldo (dalla 0.81.0, P2).** Se all'avvio di archive-mcp c'è almeno un indice,
il modello si carica subito, in un thread, e il log dice quanto ci ha messo («modello di
embedding caricato in N s (avvio)»); la prima ricerca non lo paga più. Senza indici si carica
alla prima ricerca ibrida, come prima. `/health` di archive-mcp porta il campo `modello`:
`{stato, secondi, da}`, con `stato` fra `assente`, `non_caricato`, `in_caricamento`,
`caricato` ed `errore`. Il container non ha swap (`memswap_limit` uguale a `mem_limit`):
il 04/10, con 2 GB di swap concessi, il kernel aveva messo in swap 782 MB del modello invece
di liberare la cache dei DB, e il caricamento era durato 8 min 25 s.

⚠️ L'indice vale per il DB da cui è nato. Se sulla VPS il DB è stato
re-ingerito dopo, prima di caricarlo lancia `--controlla` su una copia di quel
DB: se non è in pari, aggiornalo lì e carica quello.

## Perimetro attuale

`[stato dell'installazione al 27/09/2026 — lo stato di oggi di ogni indice è nella colonna «per senso» di /admin/archive]`

- **Il primario per Claude Code** è un DB nuovo dal 24/09 (dal 24/09: il primo bundle
  col contratto `recupero/` R1, vedi [ARCHIVE.md](ARCHIVE.md)), e il suo indice copre
  **tutto il DB**: 266.219 messaggi con testo indicizzabile (16.826 troppo corti restano
  fuori), **452.311 vettori**, log e sotto-agenti compresi, col registro `indice_righe`.
  Costruito col costruttore del repo (`--tutto`), `--controlla` in pari, caricato il
  26/09/2026: `search_ibrida` risponde con `verifica.registro: true` e `scartati: 0`.
  Dopo un re-ingest di questo DB l'indice va aggiornato su una copia nuova (vedi
  «Attivare la ricerca per senso», il capoverso sul re-ingest): finché non lo si fa, i risultati vettoriali
  che non combaciano più vengono scartati e dichiarati.
- **Il DB delle memorie di claude.ai** ha un indice suo su **tutto
  il DB**: 61 messaggi, col registro, generato il 26/09/2026.
- **Il primario precedente** (fino al 24/09, ora riscontro) tiene l'indice del
  prototipo: **maggio–giugno 2026** (58.322 messaggi, 139.011 vettori, generato il
  07/09/2026), con `indice_meta` scritta a mano e **senza** registro — `verifica.registro:
  false`; per aggiornarlo serve una ricostruzione (`--ricostruisci`).
- **Il modello** sulla VPS dell'autore è ancora l'export fatto a mano (vedi «Com'era»):
  gli indici qui sopra sono legati a quell'impronta, e `vps1777 indice-modello` senza
  `--sostituisci` lo lascia dov'è.

Fuori dal perimetro la ricerca ibrida non ha vettori da fondere. Prima di concludere
«non c'è» leggi tre cose nella risposta: `modi` (dove ha cercato per senso, dove solo per
parole e dove non ha cercato), `indici[].perimetro` (cosa copre l'indice di ogni DB che ne ha
uno) e `fuori_perimetro` (i DB lasciati fuori dal filtro `ruoli`, per ruolo).

## Limiti noti

- **Lettura su copia.** Il costruttore legge il DB con più query in sequenza,
  senza una lettura unica: su un DB che un ingest sta scrivendo potrebbe vedere
  due stati. Si lavora su una copia.
- **La verifica del server guarda i candidati**, non l'intero indice; e non vede
  un testo cambiato con lo stesso uuid (vedi sopra). Il controllo completo è
  `--controlla`.
- **Velocità.** ~4,0 vettori/s di media sulla corsa intera (misurato il 25-26/09,
  vedi «Quanto costa»): un DB di 450.000 vettori chiede più di un giorno di PC.
  `--thread` e la dimensione dei gruppi non sono ancora stati tarati.
- **Etichette `recupero:*`.** Dalla v0.51.0 sono vere (1.708 righe nell'indice del
  primario); il filtro per prefisso era stato provato prima su dati sintetici.
