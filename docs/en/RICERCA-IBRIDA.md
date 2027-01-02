# Hybrid search — finding by meaning, not by wording

> English translation of [`docs/RICERCA-IBRIDA.md`](../RICERCA-IBRIDA.md). Translations are freshness-checked in CI against the Italian source (see [`MANIFEST.json`](MANIFEST.json)): if this note is red in CI, the Italian moved first.

> The tool prints its messages in Italian: they are quoted here verbatim, with
> the English meaning next to them where it helps.

`search` (FTS5) works very well for whoever **knows what the thing is called**.
But the use case that gave birth to the archive is the opposite one: *I remember
the meaning, not the word*. "The article where I told how much I had spent",
"the dashboard where the files were planets": there full-text stays silent,
because the word you would use is not the one written in the text.

`search_ibrida` searches **also** by meaning: it fuses the FTS5 results with
those of a vector search and returns a single list.

On top of it sits `precedenti(tema)` (since 0.80.0), «have you already said it?»: it is
`search_ibrida` with `speaker='human'` and a window that ends `giorni` days ago (default
7), grouped by chat or project, with the same `modo`, `modi`, `saltati`,
`fuori_perimetro` and `senza_indice`.

## What it is worth — measured, not promised

The POC bench (issue #281): 9 targets chosen **before** measuring, each with the
natural-language query of someone who does not remember and its FTS5
counterpart with the right wording. Position of the target in the first 10
results:

| | FTS5 | vectors only | **hybrid** |
|---|---|---|---|
| targets found | 5/9 | 4/9 | **6/9** |

The two engines fail in different ways: fusion keeps the best of both.

The fusion is the **Reciprocal Rank Fusion** (RRF) of Cormack, Clarke and Büttcher, *Reciprocal Rank
Fusion outperforms Condorcet and individual Rank Learning Methods*, SIGIR 2009: a row gets
`weight / (k + position)` from every list it appears in, and the points add up. It looks at
positions and not at scores, because bm25 and the vector distance are not on the same scale.
The original paper uses `k = 60` and lists of equal weight; here `k = 30` and the full-text list
weighs 1.5 (`fondi_rrf_liste` in `services/archive-mcp/app/semantica.py`): they are the values
measured on the bench, inside a window where the result does not change (k from 20 to 40, weight
from 1.2 to 1.5).

The fusion is **a single one across all DBs** (since 0.71.0): the full-text list of every DB
sorted by bm25, the meaning list sorted by distance (the model is the same for every
index, so distances compare). Before, each DB fused on its own and the DBs were queued in
alphabetical order: across all DBs the first rows came from the first name. The same
message in several DBs appears once, with the others in `anche_in`. If something is lost
along the way, a DB gone, a full-text branch that can't be used or an index that doesn't
answer, the response has a `saltati` field (`db`, `ramo`, `motivo`). With no losses the
field isn't there. An index that doesn't answer no longer removes the DB: its full-text
half stays. The search also has a time budget (since 0.81.0) of 45 s, because the proxy closes at 60. Up to 0.98.77 it was 30:
sqlite-vec's neighbour search can't be interrupted halfway; now the index is read in blocks
and, when the time is up, it stops there: the DBs not looked at in time end up in `saltati` with the `budget` branch and the
response carries `parziale: true`. Run those DBs again with `db_name`. A `saltati` entry of
branch `decorazione` (since 0.98.43) says something else: the rows are there, but for that DB
the speaker (`speaker`, `voice`) or the text window could not be read, usually because it was
busy at that moment. For those rows do not infer who is speaking: run again, or ask `get_context`.

On **exact** queries hybrid search does not beat `search` — it is tuned not to make
them worse, not to win them. If you are looking for a precise term, use
`search`.

**And a bigger model?** On 27/09/2026 the bench was repeated with two newer
models, EmbeddingGemma-300m and snowflake-arctic-embed-m-v2.0, against e5-small.
Rebuilding the whole index with each would have taken days of computing, so the
comparison ran on a fixed set, the same for all: the targets, the first 50
results of FTS5 and of e5-small for each query, and 1,500 random messages (5,546
pieces). The perimeter differs from the table above, and the numbers are to be
read against each other:

| | e5-small | EmbeddingGemma-300m | arctic-embed-m-v2.0 |
|---|---|---|---|
| vectors only (first 10) | **4/9** | 3/9 | 3/9 |
| hybrid (first 10) | 5/9 | **6/9** | 5/9 |
| pieces per second on the PC | **2.6** | 0.8 | 0.7 |

None beats e5-small on vectors alone. Gemma gains one query in the hybrid, on a
bench that favours it (the set holds e5-small's neighbours, not its own), at 3.4
times the computing. **e5-small stays**: the comparison reopens for a model that
wins on vectors alone.

## The parameters

| parameter | default | what it does |
|---|---|---|
| `query` | — | the question in natural language, as you would say it. It is the signal for the vectors |
| `query_fts` | `""` | an FTS5 expression (the syntax of `search`) for the full-text branch. If missing, the FTS branch derives one from the words of `query` |
| `db_name` | `""` | one DB (whatever its role); empty = the DBs in the `ruoli` perimeter. Those without an index are searched by words only, and `modi` says so |
| `ruoli` | `""` | where to search without `db_name` (since 0.74.0): `""` = primaries and undeclared; `tutti` = every DB except the reserved ones, which it opens only if `ARCHIVE_TUTTI_APRE_I_RISERVATI=1` is in `.env` (since 0.98.38, [ARCHIVE.md](ARCHIVE.md)); or comma-separated roles (`primario`, `fotografia`, `riscontro`, `riservato`, `non dichiarato`). The reserved one is queried by naming it: with `db_name` or with `riservato` among the roles. The DBs left out come back in `fuori_perimetro`, grouped by role |
| `limit` | 20 | rows returned, from 1 to 200: above 200 it keeps 200, below 1 it is an error |
| `since` / `until` | `""` | time window (ISO, `ts >= since`, `ts <= until`), as in `search`. It applies to **both** lists; rows without a ts stay out |
| `campi` | `tutto` | `testo` keeps only the rows that have words, in the vector branch too (a vector does not say whether it hit the words or the actions) |
| `speaker` | `""` | who wrote the row (`human`, `assistant`, `tool`, `system`, `other`, `unknown`), as in `search`. It filters both lists |
| `k_rrf`, `peso_fts` | 30, 1.5 | the fusion: the measured values. Changing them is an experiment, not a tuning |
| `snippet_tokens` | 64 | length of the FTS snippet (64 is also the FTS5 ceiling: above it, it truncates silently). It was 32 up to 0.64.4 |
| `passaggio` | 120 (since 0.90.0; 0 before) | a number of words, up to 400 (0 = the snippet): replaces the snippet with the window of that many words where the question's terms are densest, taken from the **whole** text (below) |
| `riformulazioni` | none | up to 3 other ways of asking the question. Each one brings its own two lists, the fusion stays single and the `limit` the same (below). Empty ones and duplicates are dropped, more than 3 is an error; `query_fts` applies to the question only |

With `speaker`, on DBs that have `idx_voce` (since 0.98.76) neighbours are searched **only among that
person's chunks**: before, the nearest of everyone were taken and the others discarded, so where
someone wrote little their words hardly came out. Their vectors are read once and stay in memory
(up to 30,000 chunks per DB, 128 MB overall); beyond that, the search runs on the `vec0`.

With a filter (`speaker`, `since`, `until`) the vector branch asks the knn for more
neighbours (10 times `max(limit, 40)` instead of 3, within the 400 chunks the knn returns
at most), so that after the discards a real list
is left to fuse. The filter applies **after** the knn: if nothing in the window is
close to the question, the vector branch comes back empty and the answer is FTS5's.

### Reading the point, not the start: snippet and passage (0.65.0)

The same bench, with a second count, S: the element **can be read** in the snippet without
opening the file (at least four consecutive words of a quote from the expected answer).

| first 10 rows | voice notes | Telegram group | 21 meeting records |
|---|---|---|---|
| 32-token snippet (the default up to 0.64.4) | 9 of 30 | 12 | 9 |
| 64-token snippet (the default now) | 13 | 12 | 11 |
| `passaggio=120` | 14 | 12 | 12 |
| `passaggio=200` | 17 | 12 | 12 |
| `passaggio=200`, `limit=20` | 20 | 16 | 14 |

The gain is all on long texts: a Telegram message already fits whole in the snippet. The
passage costs tokens, about 270 per row at 200 words: ask for it when reading voice notes,
meeting records or long chats, not for every search.

**Since 0.90.0 the default is 120.** The large search bench (167 questions written blind over seven
DBs, judged by an LLM on UMBRELA's 0-3 scale, 15/10/2026) measured reading on claude.ai, Claude Code
and Roo sessions, where messages are long: with `passaggio=120` the answer can be read in the result
for 24 more questions and 5 fewer than with the 64-token snippet (sign test, p = 0.0005). At 200 words
the extra gain is not significant (+10/−4, p = 0.18). The price: ~1,600 tokens on 10 rows instead of
~1,100. `passaggio=0` goes back to the short snippet.

**Since 0.91.0 text copies arrive once, and candidates never drop below 40×3.** The large bench
(303 questions) found two more things. 5% of the slots in the first 10 rows repeated a text already
shown (a prompt pasted several times, a recurring routine): now the first row stays, with `copie` and
`copie_uuid`. And each branch brought candidates in proportion to `limit` (×3): with 20 rows, 60 per
branch, and RRF missed rows sitting mid-way in both lists. Now candidates are counted from
`max(limit, 40)`. Together, measured with nDCG@10 «with novelty» (a copy already shown counts 0):
+0.021, better on 94 questions and worse on 42, p < 0.0001; alone, copies +0.006 with no question
worse, the candidate floor +0.014. No extra tokens in the response.

**Since 0.74.0 the snippet of rows found by meaning comes from the chunk that matched**
(P4). Before, it was the start of the message, even when the chunk close to the question
was thousands of characters further on. The index knows which chunk won: its rowid minus
the register's `primo_chunk` gives the window, and the snippet (60 words, around the
question's terms when there are any) is taken from there. The row says so in `pezzo` (0 =
the first). **This holds only with `passaggio=0`**: with the default (`passaggio=120`,
since 0.90.0) the densest window of the whole text comes instead of the snippet, and the
`pezzo` field is not there. And it holds only if the text is still the indexed one: if the fingerprint does not
match, the start stays. The chunk can fall in the actions (the index also reads `tools` and
`attachments`), and then that is the snippet. Rows also found by FTS5 keep the FTS5 snippet.

### Reformulations, and what they are worth (0.64.0)

This is the technique known as *RAG-Fusion*, or *multi-query retrieval*: the same question
asked in two or three different ways, with the lists fused by RRF. A row that comes back for
more than one phrasing adds up its points and rises.

The idea comes from the graphify tests on the archive (late September 2026), where
"reformulating" seemed worth as much as the graph. Measured again with the same number of
rows, it is worth less. The bench uses 10 questions with a blind criterion (6 elements each,
on two corpora: a Telegram group and 21 meeting records) and counts an element when one of its
proof files is among the first k rows:

| | first 10 rows | first 20 |
|---|---|---|
| the question alone | 22 and 21 of 30 | 27 and 29 |
| question + 2 reformulations, one fusion | **23 and 24** | 27 and 29 |

The gain shows up only when few results are read. The September comparison added up three
top-10 lists, that is 30 rows against 10. With the default `limit` the question alone already
finds almost everything: where something is missing, it is usually the snippet that does not
reach the point, not the file that cannot be found.

## The four pieces

| piece | where it lives | why there |
|---|---|---|
| the **search code** (query embedding + knn + fusion) | the `archive-mcp` image | ~35 MB of dependencies: onnxruntime, tokenizers, sqlite-vec, numpy |
| the **model** (`model.onnx` + `tokenizer.json`) | volume, `/var/lib/archive/models/e5-small/`; `vps1777 indice-modello` puts it there | ~490 MB (`model.onnx` 470 MB, i.e. 449 MiB; `tokenizer.json` 17 MB): in the image they would weigh on every pull, and they get updated without releasing a version |
| the **index** (`<nome-db>.vec.db`) | volume, next to its DB | indexing the corpus costs tens of hours of CPU: it is done **elsewhere** and the index travels as an artifact |
| the index **builder** | repo, `services/archive-mcp/tools/costruisci_indice.py`, also copied into the `archive-mcp` image | the first build runs on the PC, in archive-mcp's lock environment, or on the VPS in stretches; the nightly updates run on the VPS in that same image (`indice-notturno` service) |

Three intended consequences:
- the **archive DB is not touched**: its signature does not change, backups do
  not grow, and an archive without an index works as before;
- the index is **regenerated without rebuilding the DB** (and vice versa);
- hybrid search **degrades by declaring it**. A DB without an index is searched by words, and
  the response says so (see [How it searched](#how-it-searched-modo-and-modi)). If instead an
  index is there and the model is missing, that is a fault: it raises an error that says what
  is missing and how to fix it. *A halved result that looks whole is worse than an error.*

### How it searched: `modo` and `modi`

Since 0.98.60 every response from `search_ibrida` and `precedenti` says how it searched.
`modi` groups **all** the DBs in the perimeter by how it searched them (`{modo, db: [names],
perche?}`, where `perche` is the reason; in 0.98.60 it was one entry per DB), and `modo` sums them up:

| `modo` | what happened in that DB |
|---|---|
| `ibrida` | by words and by meaning, fused |
| `senso` | by meaning only: the question has no useful words (only articles, numbers, empty words), or full-text could not be used |
| `parole` | by words only: the DB has no index, or its vectors could not be used. A row that says the same thing in other words is **not found** |
| `nessuno` | it **did not search**: the reason is in `saltati` |

At the top of the response `modo` can also be `mista`: not the same in all the DBs it searched.
`nessuno` at the top means it searched nowhere: for example a question with no useful words where
no DB has an index. Zero rows, there, is not "it's not there".

Up to 0.98.59 a DB without an index was not looked at even by words, and with no index at all
in the perimeter the search was an error.

## Why ONNX and not torch

The server needs the model for one thing only: turning **the query** into a
vector. With torch + sentence-transformers that would be ~1 GB of image and
~1.5 GB of RAM: on a 3.8 GB VPS with six containers it is a tax that does not pay
off. The ONNX export of the same model gives **identical** vectors — measured:
`cosine = 1.000000` against sentence-transformers, so the bench verdict stays
valid — in ~25 ms per query.

The builder uses the **same** ONNX export for the indexed texts as well. The POC
had computed them with sentence-transformers: compared with the builder on
24/09/2026 (80 messages, 195 chunks) they still give `cosine = 1.000000`. A POC
index and a builder index speak the same space.

int8 quantization (113 MB instead of 449) was measured and **discarded**:
`cosine 0.985–0.990`, i.e. vectors different from those the index was built
with. Saving 336 MB by changing the yardstick halfway through the experiment is
not an optimization.

## The model: downloading it (`vps1777 indice-modello`)

The model's repository on Hugging Face contains an **official ONNX**
(`intfloat/multilingual-e5-small`, `onnx/model.onnx`, since 08/09/2023, MIT license).
Since 0.55.0 the product uses that one, **at a pinned revision** and verified byte by
byte: revision, sizes and sha256 of the two files live in `MODELLO_INDICE`
(`tools/vps1777.py`), and a file that doesn't match never takes the place of the good
one.

```bash
# on the VPS: into the volume, where archive-mcp reads it
vps1777 indice-modello
# on the PC, from the repo checkout: into a folder, for the builder
python3 tools/vps1777.py indice-modello --dest ~/e5-small
```

The official graph returns the model's hidden state, not the vector: the
**mean pooling** weighted by `attention_mask` and the **L2 norm** are done by
`semantica.codifica`, the same point the server's query and the builder's texts go
through (so the two sides cannot diverge). The graph also asks for `token_type_ids`,
which are set to zero.

**Is it the same yardstick as the hand-made export?** The same space, not the same bytes. Weights and
vocabulary are identical, but the two tokenizers handle whitespace differently. Measured again on
22/12/2026: on texts with the same tokens the minimum cosine is 0.9999996; 9% of the texts (162 out of
1,800) get a few extra tokens, and there the minimum is 0.9938, the median 0.9998. On the bench's 111
questions, with one file or the other the first 10 results share 99.2% of the messages. On code archives the
difference is smaller: 578 chunks, minimum 0.9986, four below 0.9999. (The 26/09
measurement, 40 random rows, only said 0.9999996: it had not met the case that differs.)

**Two different files, and when they can be compared.** The fingerprint (`modello_impronta`, the sha of
the two files) says which bytes produced an index. The files that give the same space are in a closed
list, `IMPRONTE_EQUIVALENTI` in `services/archive-mcp/app/semantica.py`, each with its measurement. The
search and the builder make the same comparison:
- equal fingerprints, or both in the list: the index is served and updated;
- another fingerprint, even with the same model name: that DB is searched by words only, and the answer
  says so in `saltati` (branch `vettori`); the builder asks for `--ricostruisci`;
- no fingerprint (indexes from before 24/09/2026): they count as the hand-made export, which built them.

An update with the other file mixes the vectors of the two: the `impronte` key of the index card names
every file that wrote into it.

`vps1777 indice-modello` **does not replace** a different model already in place without
`--sostituisci`, and says so.

Why this file and not an export of ours, published: the quality is identical (it is
the same model), the **provenance** can be checked by anyone against the author's
repository, and there is no 449 MB file to host and maintain. It is also the road for
the day a better model passes the 9-target bench.

### How it was: the hand-made export (up to 0.54.0)

Up to 0.54.0 the model was exported on the PC with torch, with pooling and norm
**inside** the graph. The author's installation still runs with that file (and its
index is tied to that fingerprint). The script, for whoever needs to redo it
identically (its comment says: ONNX export with pooling and normalization INSIDE the
graph):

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


## The index: the builder

### Where it runs and how to launch it

`services/archive-mcp/tools/costruisci_indice.py` lives in the repo, next to the
server that reads what it writes. Until 24/09/2026 the index was written by a
POC prototype kept outside the repo: it had the source DB written into the
code, it selected only by ts window (rows without a ts never got in, and nobody
said so) and it did not write `indice_meta`, which was added by hand.

It runs **on the PC**, **in archive-mcp's lock environment**: onnxruntime,
tokenizers and sqlite-vec have the same versions as the server, and there is no
extra dependency. Since 0.57.0 the Dockerfile also copies it into the archive-mcp
image (`/app/tools/costruisci_indice.py`): the nightly job on the VPS uses it there
(§ «The nightly update»), with the same versions the server reads the index with.

```bash
cd services/archive-mcp
uv sync --frozen
uv run python tools/costruisci_indice.py \
    --db /percorso/copia-archivio.db --modello /percorso/e5-small \
    --dal 2026-05 --al 2026-07 --senza-ts escludi
```

The DB is opened **read-only** (`mode=ro`): the builder cannot write to it.
Work on a **copy** anyway: the builder reads the DB with several queries in
sequence, and a DB that an ingest is writing could show it two different
states. The index is written next to the DB (`<nome-db>.vec.db`) or where
`--out` says, which must end in `.vec.db`: that is how the server finds it, and
how the DB scan does not mistake it for an archive.

### What goes into a vector

- **The text** of a message is `content` + `attachments` + `tools`. From the
  JSON fields only the strings are kept and binary payloads (data URIs, base64
  PNGs) are dropped. ⚠️ Useful text also lives in tool calls: an index on
  `content` alone is blind exactly where proactive discovery is needed
  (measured in the POC).
- **The chunks**: windows of 1400 characters with 200 of overlap, at most 12 per
  message. 1400 characters are ~400-460 e5 tokens, within the 512 limit. Below
  40 characters a message is not indexed, but it is counted ("troppo corti",
  too short). This is the chunking that doubled recall on long messages in the
  POC.
- **The prefix**: every chunk goes to the model as `passage: <testo>`, the twin
  of the server's `query: <domanda>`. It is e5's contract: without it, quality
  drops.

### The yardstick is the server's, imported and not copied

An index built with a yardstick different from the query's produces
nonsensical neighbours **without errors**. That is why the builder copies
nothing from `services/archive-mcp/app/semantica.py`, it imports it:

| what | from where |
|---|---|
| opening the model (tokenizer, truncation at 512) | `semantica.apri_modello`, the same function as the server |
| encoding a batch of texts | `semantica.codifica`, which `embed_query` also goes through |
| prefixes | `semantica.PREFISSO_PASSAGGIO` (`passage: `) next to `PREFISSO_QUERY` (`query: `) |
| table and dimension | `semantica.TABELLA` (`vec_chunk_small`), `semantica.DIM` (384) |

When these functions were extracted from the server (24/09/2026), the query
vectors stayed byte-for-byte identical to those of before.

On top of that the builder checks every batch: every vector must have 384
dimensions, and the first vector of each batch must have norm 1 after
`semantica.codifica` (which does pooling and norm itself when the graph returns the
hidden state, like the official ONNX). A graph that returns «finished» vectors that
are not normalized, or another model, is rejected.

### The perimeter: always declared

| parameter | what gets in |
|---|---|
| `--tutto` | the whole DB |
| `--dal X --al Y` | `ts >= X AND ts < Y` (ISO strings, `al` excluded; either one may be given alone) |
| `--project ETICHETTA` | exact label, or prefix if it ends in `*` (`recupero:*`); repeatable, labels are OR-ed |
| `--senza-ts includi` / `--senza-ts escludi` | only with a window: rows without a ts get in (`includi`) or stay out (`escludi`) |

- **Window and labels combine** with AND. `--tutto` does not combine.
- **In a prefix `_` and `%` are letters, not wildcards**: `rec_x:*` does not
  match `recAx:1`.
- **Rows without a ts.** If the window would leave out rows without a ts, the
  builder **stops**, says how many there are and asks you to choose. The choice
  ends up in the declared perimeter ("righe senza ts: escluse (1147)", rows
  without ts: excluded). Without a window there is nothing to choose: no filter
  excludes them. A real example: on the copy of the primary DB of 08/09/2026
  there were **1,147** rows without a ts, and the prototype excluded all of
  them.
- **Without perimeter parameters**, an existing index is updated with the
  perimeter it declares itself (`perimetro_json`). A new index without a
  perimeter is rejected, with the list of choices.
- **An empty perimeter** (0 messages), or one with no indexable message, is
  rejected without writing anything: an empty index would look like an index.

### What is inside the `<nome-db>.vec.db` file

| table | what it contains | who reads it |
|---|---|---|
| `vec_chunk_small` | `vec0(embedding float[384], +msg_rowid integer)`: one vector per chunk, with the message's rowid | the server (knn) |
| `indice_meta` | `(chiave, valore)`: the index's record card, below | the server (4 keys) and the builder |
| `indice_righe` | `(msg_rowid, uuid, impronta, primo_chunk, n_chunk)`: the **ledger**, one message per row | the builder (incremental update) and the server (verification) |

A message's vectors have contiguous rowids (`primo_chunk` … `primo_chunk +
n_chunk - 1`), assigned by the builder: removing them does not require scanning
the table. `impronta` is the sha256 (32 hex digits) of the indexed text.

### `indice_meta`: the index's record card

The builder writes it, at every pass. The server returns four of its keys with
every search, in `indici[]`: `perimetro`, `messaggi` (as `messaggi_indicizzati`),
`modello` and `generato`. Without the perimeter, a partial index produces zeros that
look like absences.

| key | what it says |
|---|---|
| `perimetro` | the perimeter in plain words, as the server shows it (`ts >= 2026-05 AND ts < 2026-07 · righe senza ts: escluse (1147)`) |
| `perimetro_json` | the same, in repeatable form: the incremental update reads it back |
| `modello` | the model name (`intfloat/multilingual-e5-small`) |
| `modello_impronta` | sha256 of `model.onnx` + `tokenizer.json` (32 digits): two different exports of the "same" model have different fingerprints |
| `dim`, `tabella`, `chunk`, `prefisso` | the yardstick: 384, `vec_chunk_small`, `1400/overlap 200/cap 12`, `passage: ` |
| `messaggi`, `vettori` | the messages with at least one vector, and the vectors in the table |
| `messaggi_perimetro`, `messaggi_corti`, `righe_senza_ts` | the messages in the perimeter, those under 40 characters, the rows without a ts in the rest of the filter |
| `db_sorgente`, `db_righe`, `db_max_rowid` | the DB name (without path), its rows and its highest rowid at generation time |
| `generato` | UTC date and time of generation |
| `costruttore` | `costruisci_indice 1.0` |
| `impronte` | JSON: every model file that may have put vectors in the index, oldest first (`modello_impronta` only says the last one) |
| `ultimo_passaggio` | JSON: mode and numbers of the last pass (unchanged, new, changed, reassigned, orphans, out of perimeter, vectors removed and added) |
| `stato` | `completo` (complete); `in costruzione` (being built) only in the `.parziale` file |

### All the options

| option | what it does |
|---|---|
| `--db PERCORSO` | the archive DB (mandatory; opened read-only) |
| `--modello CARTELLA` | `model.onnx` + `tokenizer.json`; mandatory to build, not for `--controlla` |
| `--out PERCORSO` | the index to write (default: `<nome-db>.vec.db` next to the DB) |
| `--tutto`, `--dal`, `--al`, `--project`, `--senza-ts` | the perimeter, above |
| `--ricostruisci` | starts from scratch instead of updating; without a perimeter it rebuilds the one the index declares |
| `--controlla` | compares index and DB without writing anything |
| `--lotto N` | chunks per batch and per transaction (default 96) |
| `--thread N` | onnxruntime threads (default: all cores) |
| `--sotto-lotto N` | pieces per model call (default 16): smaller means less RAM (~0.9 GB peak at 1-4 pieces, ~1.2 GB at 16, measured on 26/09) |
| `--json` | the outcome as JSON on stdout, for machines |

### What it prints, and how it exits

A build on a synthetic DB of 6 messages (one without a ts, one too short):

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

In English: index and mode (rebuild); perimeter; messages in the perimeter,
with indexable text, too short; rows without a ts in the rest of the filter;
ledger before; unchanged, new, text changed (same uuid), rowid reassigned to
another uuid, orphans (rowid gone from the DB), out of the perimeter; vectors
removed and added; after: messages and vectors (ledger and vec0 table
reconcile).

Progress goes to stderr (`1079/1203 messaggi · 3274 vettori · 2.3 vett/s`).

| exit code | meaning |
|---|---|
| 0 | index written; with `--controlla`, index in step with the DB |
| 1 | only with `--controlla`: the index is not in step (the numbers say why) |
| 2 | rejected or not measurable: the message says what is missing and how to fix it |
| 130 | interrupted (Ctrl-C): the work done stays in the `.parziale` file |

## Updating the index: incremental updates and the rowid

The index works on the `rowid` of `messages`, and the indexer does `INSERT OR
REPLACE` on the uuid: a re-ingest gives **new rowids** to the replaced rows. An
old index then has vectors hanging on rowids that no longer exist (the result
disappears without errors) or on rowids **reused** by another message (the
wrong message, returned for the meaning of another one).

The `indice_righe` ledger is there to see it. Running the builder again on an
existing index compares it with the DB and says, with numbers:

| category | what happened | what it does |
|---|---|---|
| unchanged (`invariati`) | same rowid, uuid and text | nothing |
| new (`nuovi`) | in the perimeter, not yet indexed | indexes them |
| text changed (`testo cambiato`) | same rowid and uuid, different text | removes and recomputes |
| rowid reassigned (`rowid riassegnato`) | the same rowid now holds another uuid | removes and, if in the perimeter, recomputes |
| orphans (`orfani`) | the rowid no longer exists in the DB | removes |
| out of the perimeter (`usciti dal perimetro`) | still in the DB, but outside the perimeter (or now too short) | removes |

The same mechanism grows the index **in stages**: widening the window adds only
the new messages, narrowing it removes those that left.

Before publishing, the number of vectors in the vec0 table must equal the sum
of `n_chunk` in the ledger. If it does not, the index is not published: a vector
the ledger does not explain is an orphan the server would serve.

- **`--controlla`** makes the same comparison **without writing anything** and
  exits 1 if the index is not in step. Use it after a re-ingest and before
  uploading an index to the VPS.
- **A change of yardstick** (another export of the model, recognised by its
  fingerprint; another chunking or prefix) rejects the incremental update and
  asks for `--ricostruisci`: vectors from two yardsticks in the same index give
  nonsensical neighbours without errors.
- **A POC index** has no ledger: the incremental update rejects it and asks for
  a rebuild, once only. `--controlla` on it reports only the orphans (rowids
  gone from the DB), declares that the rest cannot be verified, and exits 2 if
  it finds none, 1 if it finds some.
- **The work goes through `<nome-db>.vec.db.parziale`**, one batch per
  transaction: a message's ledger row and vectors go in together. If it is
  interrupted, running the same command again resumes without redoing what is
  done ("ripresa" mode, resume). For an incremental update the existing index
  is first copied to a separate file, renamed to `.parziale` only once the copy
  is finished. The served index is replaced only at the end, once the counts
  reconcile.

## The nightly update on the VPS (`vps1777 indice-notturno`)

**The state of every index shows in `/admin/archive`** (since 0.79.0, P13), column «per senso»:
*allineato* (aligned), *da aggiornare* (rows arrived after the last build: how many, and the
command `vps1777 indice-notturno --db <name>`), *nessun indice* (queue it, or
build it on the PC: § «Turning on search by meaning»), *senza registro* (an old index to rebuild on
the PC; the timer refuses it), *illeggibile* (unreadable: the index file does not open, the reason
is in the cell). The rows «arrived after» are those beyond the last `msg_rowid` of the
registry: not all of them will end up in the index, since rows that are too short stay out. A DB
changed only in its metadata (role, description) stays *allineato*, with a note: the file date alone
is not enough (0.79.1).

Since 0.57.0, after an ingest, the index can update itself, on the VPS, at night. The
`vps1777-indice-notturno.timer` timer (03:30, with a random delay up to 30') runs
`vps1777 indice-notturno`, which:

- looks in the volume for the indexes that **already exist** and, for each one, whether
  its DB is **more recent** than the index. What counts is the file date: even a change
  of role or description alone starts a round, which finds nothing to add but rereads
  the perimeter (it does not load the model). On nights when no DB changed it exits in a
  second;
- for those DBs runs the builder **incrementally** (no perimeter: the one declared by the
  index holds) in the `indice-notturno` compose service: same image as archive-mcp,
  **memory limit 1300m**, one CPU, **no network**, 1 thread, sub-batches of 4. If it
  exceeds memory, the container's OOM killer kills the job and not archive-mcp: the
  served index stays the previous one and the work done is in the `.parziale`;
- updates each DB holding the **archive lock** (`var/archivio.lock`, the same one used by
  the indexing queue and the `archive-*` commands): never together with an ingest, so the
  builder does not read a DB while something writes to it and the two caps (1300m and 2g)
  do not add up. If an ingest holds it, it waits; if the archive stays busy for more than
  2 hours, the remaining DBs are taken by the next night (it is not an error);
- has **5 hours in all**, waits included (since 0.98.60). A DB that does not finish in time stays
  halfway: the builder stops at the end of a batch (`--secondi`, exit code 3), the served index
  stays the previous one and the next round resumes from the `.parziale`, reading the DB again as
  it is at that moment. Before, the unit killed it at 6 hours; and if it died in the middle of a
  write, the following rounds could no longer resume;
- **never computes the same text twice** (since 0.98.70): the vectors of a text that another index of the same
  model already has are copied, and a text repeated inside one archive is computed once. The resulting index is
  identical. Before trusting an index the builder recomputes eight of the texts it needs and compares: if one
  does not match, it copies nothing from that index, and says so. To rebuild an index you don't trust:
  `vps1777 indice-notturno --accoda <db> --senza-riuso` starts from scratch once and computes everything, in
  stretches too; until then the old one stays served. When the index is ready the command says how many vectors were
  copied. Until it is rebuilt, the other indexes can still copy from it: if the errors are few, the comparison on eight
  texts may miss them, and whoever copied must be rebuilt the same way. And if you go back to a version before 0.98.73
  with the request still queued, that version does not understand it: queue it again afterwards. It matters a lot for successive snapshots of the same source: an archive of 45,000 vectors, all
  already in another index, is ready in 8 seconds instead of almost 6 hours (measured on the PC on 27/12/2026);
- **gives way** (since 0.98.70): if an upload or an update is waiting for the archive, the builder stops within
  a few seconds and resumes after it, from where it was. Since
  0.98.71 this holds for `vps1777 rollback` too;
- **by day too, if you ask** (since 0.98.70): `vps1777 indice-notturno --di-giorno si` writes
  `ARCHIVE_INDICE_DI_GIORNO=true` in `.env`. While there is a queue the round lasts up to 21 hours instead of 5 (since 0.98.74 it stops at 01:00, whenever it started),
  always on one of the machine's CPUs. Once the queue is empty it goes back to 5 hours by itself;
- **does a first build only if you ask for it** (since 0.98.60): `--accoda <db>`, or since 0.98.63
  «Costruisci di notte» (build at night) in `/admin/archive`, queues the DB,
  and the round builds it in stretches, one night after another, after the updates. DBs with the
  `primario` role go first, and among equals the smallest. With one CPU we measure ~2.2 chunks per
  second: 100,000 vectors are ~13 hours, that is three nights. Until it is ready the DB is
  searched by words. If you are in a hurry, build it on the PC ("Turning on search by meaning");
- an index the builder refuses (the prototype's, without a ledger, or built with another model)
  stays as it is, and the command says so. To rebuild it, queue it: the work starts from scratch
  once, and the old index stays served until the new one is ready;
- writes in `onboarding/indice_esiti/<db>.json` how the last time went: `esito` (`pronto` ready,
  `a metà` halfway, `da rifare` to be rebuilt, `rifiutato` refused, `scaduto` out of time, `ucciso` killed, `fallito` failed), how many messages out
  of how many, and how many times in a row it went wrong.

The timer is **not turned on by the installer**: it only makes sense once an index exists.

```bash
vps1777 indice-notturno --abilita       # turns the timer on
vps1777 indice-notturno                 # one round now (what the timer does)
vps1777 indice-notturno --disabilita    # turns it off
```

**What it costs, and the trade-off.** Running it on the VPS was chosen on 26/09/2026:
fully automatic, no PC. The cost is RAM. The builder brings the model into memory, about
0.9 GB peak with small sub-batches, next to archive-mcp, which holds ~1.6 of 3.8. Time:
with one CPU ~1-1.5 vectors per second, so an ingest of 10,000 new messages (~17,000
vectors) takes ~3-5 hours of night (estimate from the PC bench at 1 thread, to be
measured again on the VPS). The systemd unit runs at `Nice=15` and `idle` I/O, but the
builder lives in the container, which does not inherit that priority: what holds it in is
the compose service's one-CPU cap (`cpus: 1.0`) and its memory cap (1300m).

⚠️ The builder reads the DB as it is. Since 0.84.0 the `/admin/archive` ingest runs as a
separate job (compose service `ingest`, 2g cap) when a file arrives, at night too; the two
jobs queue on the archive lock (`var/archivio.lock`), so they never read and write the same
DB together and the two caps do not add up. The nightly round does not run `--controlla`: a
misalignment is revealed by a `--controlla` run by hand, and the next night's round, with
the incremental run, brings it back in step.

## Verification in the server: `indici[].verifica`

The builder makes the index consistent with the DB **at the moment it builds
it**. But the DB on the VPS can be re-ingested later, and then the uploaded
index goes out of step again. That is why `search_ibrida` verifies too, at every
search.

If the index has the ledger, for every vector result the server compares the
uuid recorded for that rowid with the uuid of the row in `messages`. Whatever
does not match **is discarded**: it is never returned as if it were right. The
response declares it in an **extra** field of each `indici[]` entry; the
existing fields do not change shape.

| field | what it says |
|---|---|
| `registro` | `true` if the index has the ledger, `false` if it is an old index that cannot be verified |
| `candidati` | how many knn neighbours were examined (not the whole index) |
| `scartati` | how many were removed from the results: `rowid_assenti` + `uuid_diversi` |
| `rowid_assenti` | neighbours whose rowid no longer exists in the DB |
| `uuid_diversi` | neighbours whose rowid now belongs to another message |
| `stato` | the sentence for the reader, with the fix |

The four possible states:

- `verificato: ogni risultato vettoriale combacia col DB (uuid per rowid)` —
  verified: every vector result matches the DB (uuid per rowid);
- `niente da verificare: nessun risultato vettoriale in questa ricerca` — nothing to
  verify: the vector branch brought no candidates (for instance a filter removed them all);
- `indice disallineato col DB: N risultati vettoriali scartati (A rowid spariti,
  B rowid ora di un altro messaggio) — lancia …costruisci_indice.py --controlla
  su una copia del DB e aggiorna l'indice` — index out of step with the DB: N
  vector results discarded (A rowids gone, B rowids now belonging to another
  message); run `--controlla` on a copy of the DB and update the index;
- `indice senza registro: l'uuid dei risultati vettoriali non è verificabile …`
  — index without a ledger, the uuid of the vector results cannot be verified:
  the POC index. It behaves as before; rowids gone from the DB, which used to be
  discarded silently, are now counted.

The server also writes a warning to the log when it discards something.

⚠️ What the verification does **not** see:
- it counts only on the candidates of that search: zero discards do not certify
  the whole index. `--controlla` does that;
- a message with the **same** uuid and the same rowid but changed text is the
  right message with an old vector: the server does not discard it, the builder
  sees it ("testo cambiato", text changed) and recomputes it.

## What it costs — measured

Measured on 24/09/2026 on a PC with 4 cores and 8 threads (AVX2 only), on the copy of the primary DB, for a
two-day window (1,618 messages, 4,366 vectors):

| | |
|---|---|
| speed | ~2.3 vectors per second (the torch prototype, 6 threads: ~3.0) |
| RAM | 1.9 GB peak |
| CPU | ~550% |
| result | the same messages and the same number of vectors per message as the prototype on the same window |

The builder sends a batch's texts to the model **sorted by length, in groups of
16** (`EmbedderOnnx`). The first draft sent them all together, 96 at a time:
padding brought every batch to the length of its longest text, and
onnxruntime's arena had reached **~12 GB** of RAM. The result does not change:
the pooling in the graph weighs with `attention_mask`, so padding does not enter
the vector (verified again: cosine 1.000000).

Estimates, from the measured speed (they are estimates, not measurements):

| perimeter | vectors | time at ~2.3 v/s |
|---|---|---|
| May–June 2026 (the prototype's index) | ~139,000 | **~17 h** |
| July–September 2026 (chunks counted by the prototype on the 08/09 copy) | ~282,000 | ~34 h |

**The full run, measured** (25-26/09/2026, same 4-core / 8-thread PC, in normal use, at `nice`
15): the primary DB with `--tutto` — 266,219 messages, **452,311
vectors in 31 h 13'**, i.e. **~4.0 vectors/s on average** (from ~2 at start-up to 4.7
at cruise speed), 1.70 vectors per message, a 735 MB index. The two-day window above
underestimated the speed: it was short and included the warm-up.

How much each family of rows weighs (from the `indice_righe` ledger, same index):

| rows | messages | vectors | vectors per message |
|---|---|---|---|
| conversations | 213,259 | 306,317 | 1.4 |
| sub-agents (`subagent:*`) | 33,002 | 75,844 | 2.3 |
| MCP server logs (`mcp-log:*`) | 18,250 | 66,536 | 3.6 |
| cards and memories (`recupero:*`) | 1,708 | 3,614 | 2.1 |

MCP logs are 7% of the messages and 15% of the vectors: long rows (on average up to
~21 KB for one server). They sit at the end of the DB because the indexer inserts them
last, which is why the last stretch of a `--tutto` run is slower than the first ones:
an estimate of the remaining time based on the average vectors per message errs on the
low side.

## Turning on search by meaning (the first time)

On a new installation `search_ibrida` searches by words only, and says so (`modo: "parole"`).
To turn on search by meaning, for a DB `<nome-db>`:

1. **The model on the VPS**, once: `vps1777 indice-modello` (see above).
   From here there are two ways. **On the VPS, without a PC** (since 0.98.60): `vps1777
   indice-notturno --accoda <nome-db>` and `vps1777 indice-notturno --abilita`; it is slow (~13
   hours per 100,000 vectors, 5 per night) and asks for nothing else. `--coda` says how far it
   is. **On the PC**, faster:
2. **The model on the PC**, in the folder you will use with the builder:
   `python3 tools/vps1777.py indice-modello --dest ~/e5-small`.
**The index, in one gesture** (since 0.56.0), from the repo checkout on the PC:

```bash
python3 tools/indice_semantico.py aggiorna --host <vps> --db <nome-db> \
    --modello ~/e5-small --tutto
```

It does steps 3-6 below with their guards: it copies the DB in streaming (no temporary
files on the VPS) and checks its consistency (`PRAGMA quick_check`); it starts from the
index already there, in the working folder (`--lavoro`, default `~/archivio-indice`)
or on the VPS, so the build is incremental; it builds, checks, and **does not upload**
if the DB on the VPS has changed in the meantime; it uploads under a waiting name and
renames, so archive-mcp never reads a half-written file. The perimeter (`--tutto`,
`--dal/--al`, `--project`) is needed only the first time. An interrupted build is
resumed by running it again with `--senza-copia`; `--non-caricare` stops before the
upload. It exits 0 with the index uploaded, 1 if a step fails, 2 if it refuses (DB
changed, missing perimeter).

Or by hand, one step at a time:

3. **A copy of the DB on the PC**, taken while no ingest is running:

   ```bash
   ssh <vps> 'docker cp vps1777-gateway-1:/var/lib/archive/db/<nome-db>.db /tmp/'
   scp <vps>:/tmp/<nome-db>.db ./ && ssh <vps> 'rm /tmp/<nome-db>.db'
   ```

4. **The build**, on the PC, in archive-mcp's lock environment. It can be interrupted
   and resumed by running the same command again.

   ```bash
   cd services/archive-mcp
   uv run python tools/costruisci_indice.py --db /path/<nome-db>.db \
       --modello ~/e5-small --tutto
   ```

   **What it costs**: on a 4-core / 8-thread PC ~4 vectors per second, i.e. **~7
   hours per 100,000 vectors** (1.7 vectors per message on average; see "What it
   costs"). `--dal/--al` or `--project` build one piece at a time.

5. **The check**: `--controlla` must exit 0 ("in step with the DB").

   ```bash
   uv run python tools/costruisci_indice.py --db /path/<nome-db>.db --controlla
   ```

6. **The upload**, as below.
7. **The proof**: any `search_ibrida` must answer with
   `indici[].verifica.registro: true` and `scartati: 0`.

**After every re-ingest** of that DB: a fresh copy on the PC, the builder
**without perimeter parameters** (incremental update with the perimeter the
index declares), `--controlla`, upload. If `search_ibrida` declares discards,
that is the signal that the round has to be done again.

A prototype index (without the `indice_righe` ledger) works, but
`indici[].verifica` says `registro: false` and the first update asks for
`--ricostruisci`.

## Uploading the artifacts to the VPS

The `archive-data` volume is mounted **read-only** on `archive-mcp` (which
reads) and **read-write** on the gateway (which writes): the artifacts go
through there.

```bash
scp <nome-db>.vec.db <vps>:/tmp/
ssh <vps> 'docker cp /tmp/<nome-db>.vec.db \
    vps1777-gateway-1:/var/lib/archive/db/ && rm /tmp/<nome-db>.vec.db'
```

The model doesn't go through here: `vps1777 indice-modello` puts it into the volume.

No restart: the DB registry reloads by itself when the directory changes (a new
`.vec.db` changes the directory signature, so connections with the index
attached are reopened too), and the model is loaded at the first hybrid search.

**The warm model (since 0.81.0, P2).** If there is at least one index when archive-mcp
starts, the model is loaded right away, in a thread, and the log says how long it took
("modello di embedding caricato in N s (avvio)"); the first search no longer pays for it.
Without indexes it is loaded at the first hybrid search, as before. archive-mcp's `/health`
carries a `modello` field: `{stato, secondi, da}`, with `stato` among `assente`,
`non_caricato`, `in_caricamento`, `caricato` and `errore`. The container has no swap
(`memswap_limit` equal to `mem_limit`): on 04/10, with 2 GB of swap allowed, the kernel had
swapped out 782 MB of the model instead of dropping the DB cache, and loading took 8 min 25 s.

⚠️ The index is valid for the DB it was born from. If the DB on the VPS has been
re-ingested since, run `--controlla` on a copy of that DB before uploading: if
it is not in step, update it there and upload that one.

## Current perimeter

`[state of the installation on 27/09/2026 — today's state of each index is in the «per senso» column of /admin/archive]`

- **The primary for Claude Code** is a new DB since 24/09 (since 24/09: the first bundle
  with the `recupero/` R1 contract, see [ARCHIVE.md](ARCHIVE.md)), and its index covers
  **the whole DB**: 266,219 messages with indexable text (16,826 too short stay out),
  **452,311 vectors**, logs and sub-agents included, with the `indice_righe` ledger.
  Built with the repo's builder (`--tutto`), `--controlla` in step, uploaded on
  26/09/2026: `search_ibrida` answers with `verifica.registro: true` and `scartati: 0`.
  After a re-ingest of this DB the index has to be updated on a fresh copy (see "Turning
  on search by meaning", the paragraph on re-ingest): until then, vector results that no longer
  match are discarded and declared.
- **The claude.ai memories DB** has an index of its own on
  **the whole DB**: 61 messages, with the ledger, generated on 26/09/2026.
- **The previous primary** (until 24/09, now a cross-check) keeps the
  prototype's index: **May–June 2026** (58,322 messages, 139,011 vectors, generated on
  07/09/2026), with a hand-written `indice_meta` and **no** ledger — `verifica.registro:
  false`; updating it requires a rebuild (`--ricostruisci`).
- **The model** on the author's VPS is still the hand-made export (see "How it was"):
  the indexes above are tied to that fingerprint, and `vps1777 indice-modello` without
  `--sostituisci` leaves it where it is.

Outside the perimeter hybrid search has no vectors to fuse. Before concluding "it's
not there", read three things in the response: `modi` (where it searched by meaning, where by
words only and where it did not search), `indici[].perimetro` (what the index of each DB that
has one covers) and `fuori_perimetro` (the DBs left out by the `ruoli` filter, by role).

## Known limits

- **Read from a copy.** The builder reads the DB with several queries in
  sequence, without a single consistent read: on a DB that an ingest is writing
  it could see two states. Work on a copy.
- **The server's verification looks at the candidates**, not at the whole
  index; and it does not see a changed text with the same uuid (see above). The
  full check is `--controlla`.
- **Speed.** ~4.0 vectors/s on average over the full run (measured on 25-26/09,
  see "What it costs"): a 450,000-vector DB takes more than a day of PC time.
  `--thread` and the group size have not been tuned yet.
- **`recupero:*` labels.** Since v0.51.0 they are real (1,708 rows in the primary's
  index); the prefix filter had been tried on synthetic data before that.
