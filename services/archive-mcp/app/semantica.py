"""
Ricerca semantica — embedding della query + knn su indice vettoriale sqlite-vec.

PERCHÉ ESISTE (issue #281, POC 06-07/09/2026)
─────────────────────────────────────────────
FTS5 risponde benissimo a chi sa già come si chiama ciò che cerca. Ma il caso
d'uso che ha fatto nascere l'archivio è l'inverso: **l'utente non ricorda il
lessico**, ricorda il senso («l'articolo dove raccontavo quanto ho speso…»).
Lì il full-text tace, e un archivio che tace su ciò che contiene è un archivio
che non serve.

Il POC ha misurato la differenza sul medesimo metro (9 bersagli fissati PRIMA,
banco con controllo): FTS5 da solo 5/9, vettori da soli 4/9, **ibrido 6/9** —
e i tre bersagli semantici che FTS5 non trova entrano solo grazie ai vettori.
Referto: `_chat/POC-semantica-esito.md` (fuori repo, è lavoro di sessione).

LE TRE SCELTE DI DESIGN, e perché
──────────────────────────────────
1. **ONNX, non torch.** Il modello serve per UNA cosa: embeddare la query (una
   frase). torch+sentence-transformers costano ~1 GB di immagine e ~1,5 GB di
   RAM: su una VPS con 3 GB e sei container è una tassa che non ripaga.
   L'export ONNX dello STESSO modello (multilingual-e5-small) dà vettori
   **identici** — misurato: cosine 1.000000 contro sentence-transformers, quindi
   il verdetto del banco resta valido senza asterischi — con 25 ms di latenza e
   ~35 MB di dipendenze. La quantizzazione int8 (113 MB invece di 449) è stata
   MISURATA e scartata: cosine 0.985-0.990, cioè vettori diversi da quelli con
   cui l'indice è stato costruito. Risparmiare 336 MB invalidando il metro non
   è un'ottimizzazione: è cambiare esperimento a metà.
2. **L'indice è un file separato** `<nome-db>.vec.db` accanto al DB, ATTACHato
   in sola lettura. Il DB dell'archivio NON viene toccato: la sua firma non
   cambia, i backup non si gonfiano, l'indice si rigenera senza rifare il DB, e
   un archivio senza indice continua a funzionare esattamente come prima.
3. **Il pesante si calcola altrove.** Indicizzare 276k messaggi costa ~60 h di
   CPU: si fa sul PC e l'indice viaggia come artefatto (come i DB). Qui gira
   solo l'embedding della query.

DEGRADAZIONE DICHIARATA: senza modello o senza indice questo modulo non ricade
in silenzio sul solo FTS5 — solleva un errore che dice cosa manca, dove va
messo e come si genera. Un risultato dimezzato che sembra intero è il difetto
che questo repo combatte da sempre.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import struct
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# Il modello con cui è stato costruito l'indice. Cambiarlo INVALIDA gli indici
# esistenti (vettori di un altro spazio): `altro_spazio` lo scopre prima di
# servire risultati insensati.
MODELLO_ATTESO = "intfloat/multilingual-e5-small"
# Due file DIVERSI che danno vettori dello STESSO spazio (22/12/2026). L'impronta è lo sha dei
# byte, e un modello esportato in due modi ha due impronte: confrontarle e basta spegnerebbe indici
# buoni, non confrontarle lascerebbe passare un modello diverso con la stessa dimensione, che dà
# vicini insensati senza errore. L'elenco è CHIUSO, e ogni voce porta la sua misura: un'impronta che
# non è qui è un altro spazio, anche se il nome del modello è lo stesso.
IMPRONTE_EQUIVALENTI = {
    "42238aaf8f6d8c9831773741f59b7a7f":
        "il file ufficiale, revisione 614241f6 (`vps1777 indice-modello`): è il metro",
    "12abb31156ffd84174466f4757f99f08":
        "export a mano con torch, fino alla 0.54.0: stessi pesi e vocabolario, il tokenizer tratta "
        "diversamente gli spazi. Misurato il 22/12/2026 contro il metro: 80 testi con gli stessi "
        "token, coseno minimo 0,9999996; 162 testi su 1.800 (9%) con token diversi, coseno minimo "
        "0,9938 e mediano 0,9998; 111 domande su 44.911 pezzi, 99,2% dei messaggi in comune nei "
        "primi 10. Sui due archivi di codice che hanno un indice del metro (stessa data, sulla VPS): 422 "
        "pezzi, coseno minimo 0,9986, uno solo sotto 0,9999; 156 pezzi, minimo 0,9995, tre sotto",
}
# Gli indici scritti prima che l'impronta esistesse (fino al 24/09/2026) sono nati tutti con l'export a
# mano di e5-small: si confrontano come gli altri, con la sua impronta. Il giorno in cui quella voce
# esce dall'elenco, escono anche loro.
IMPRONTA_PRIMA_DELLE_IMPRONTE = "12abb31156ffd84174466f4757f99f08"
_MODELLO_PRIMA_DELLE_IMPRONTE = "intfloat/multilingual-e5-small"
DIM = 384
PREFISSO_QUERY = "query: "          # e5 vuole il prefisso: senza, la qualità cala
# L'ALTRA METÀ DEL CONTRATTO e5: i testi indicizzati portano `passage: `, le
# domande `query: `. Le due costanti stanno qui, una accanto all'altra, perché
# il costruttore dell'indice (`tools/costruisci_indice.py` di questo servizio)
# le importa da QUI: un prefisso ricopiato altrove è un prefisso che un giorno
# diverge in silenzio.
PREFISSO_PASSAGGIO = "passage: "
MAX_TOKEN = 512
# La tabella vec0 dentro `<db>.vec.db`: la legge `knn_dedup`, la scrive il
# costruttore. Un nome solo, per la stessa ragione dei prefissi.
TABELLA = "vec_chunk_small"

# Il chunking del POC, misurato: 1400 caratteri ≈ 400-460 token e5 (dentro i 512),
# overlap 200, al più 12 pezzi per messaggio. Sta qui e non nel costruttore dal 05/10
# (P4): il server ricostruisce il pezzo che ha colpito, e due copie della regola
# potrebbero divergere in silenzio.
CHUNK_CAR = 1400
CHUNK_OVERLAP = 200
CHUNK_MAX = 12
TESTO_MIN = 40               # sotto, un messaggio non porta senso da cercare
# Un archivio può contenere un file intero incollato in un messaggio: visto un registro da 115 milioni di caratteri, che in
# Python sono fino a 460 MB. Sopra questa misura il server non lo carica per mostrarne il pezzo che ha colpito.
TESTO_ENORME = 1_000_000


# ── il testo di un messaggio (anche per il costruttore) ─────────────────────────────────────────────────

def spoglia(raw: str | None) -> str:
    """Da un campo JSON (tools, attachments) le sole STRINGHE, senza i payload
    binari (data-URI, PNG in base64). Il testo utile vive anche nei tool-call:
    un indice sul solo `content` è cieco proprio dove la scoperta serve (POC).
    Se il campo non è JSON, è già testo: passa com'è."""
    if not raw:
        return ""
    try:
        obj = json.loads(raw)
    except (ValueError, TypeError):
        return raw
    out: list[str] = []

    def cammina(o: Any) -> None:
        if isinstance(o, str):
            if len(o) > 3 and not o.startswith(("data:", "iVBOR")):
                out.append(o)
        elif isinstance(o, dict):
            for v in o.values():
                cammina(v)
        elif isinstance(o, list):
            for v in o:
                cammina(v)

    cammina(obj)
    return "\n".join(out)


def testo_indicizzabile(content: str | None, attachments: str | None,
                        tools: str | None) -> str:
    """content + attachments + tools spogliati: lo stesso testo del POC, così
    un indice nuovo e uno del POC sono confrontabili vettore per vettore."""
    parti = (content or "", spoglia(attachments), spoglia(tools))
    return "\n".join(x for x in parti if x).strip()


def pezzi(testo: str) -> list[str]:
    """Finestre di CHUNK_CAR caratteri con CHUNK_OVERLAP di sovrapposizione, al
    più CHUNK_MAX. Un testo lungo almeno TESTO_MIN dà sempre almeno un pezzo."""
    passo = CHUNK_CAR - CHUNK_OVERLAP
    out: list[str] = []
    for k in range(CHUNK_MAX):
        pezzo = testo[k * passo: k * passo + CHUNK_CAR]
        if len(pezzo) < TESTO_MIN:
            break
        out.append(pezzo)
        if k * passo + CHUNK_CAR >= len(testo):
            break
    return out


def impronta_testo(testo: str) -> str:
    # a tratti: la codifica intera di un testo enorme ne sarebbe una seconda copia in memoria
    h, tratto = hashlib.sha256(), 1 << 20
    for i in range(0, len(testo), tratto):
        h.update(testo[i:i + tratto].encode("utf-8", "surrogatepass"))
    return h.hexdigest()[:32]


def finestra_del_pezzo(testo: str, k: int) -> str:
    """Il `k`-esimo pezzo di `testo`, con la regola di `pezzi`."""
    passo = CHUNK_CAR - CHUNK_OVERLAP
    return testo[k * passo: k * passo + CHUNK_CAR]


# Fusione RRF: i parametri VINCENTI del banco (plateau k=20-40, peso FTS 1.2-1.5:
# dentro quella finestra il risultato non cambia, quindi non è taratura fortunata).
RRF_K = 30
RRF_PESO_FTS = 1.5


class SemanticaNonPronta(RuntimeError):
    """Manca un pezzo (modello o indice) — con dentro cosa fare, non solo cosa manca."""


_LOCK = threading.Lock()
_SESSIONE: Any = None                # onnxruntime.InferenceSession (lazy, condivisa)
_TOKENIZER: Any = None
_IMPRONTA: str | None = None           # dei due file aperti qui sopra (`impronta_modello`)
# P2 (11/10/2026): com'è andato il caricamento, per /health e per il log. `da` dice chi l'ha
# chiesto: l'avvio (riscalda_modello) o la prima ricerca.
_STATO: dict[str, Any] = {"stato": "non_caricato"}


def apri_modello(model_dir: Path, *, thread: int = 2) -> tuple[Any, Any]:
    """Sessione ONNX + tokenizer, SENZA cache: la usano il server (tramite
    `_carica_modello`, che la tiene una volta per processo) e il costruttore
    dell'indice. Una funzione sola per i due lati è la garanzia che query e
    passaggi passino dallo STESSO tokenizer con la STESSA troncatura: due
    caricatori scritti due volte sono due metri.
    """
    onnx = model_dir / "model.onnx"
    tok = model_dir / "tokenizer.json"
    mancanti = [str(p) for p in (onnx, tok) if not p.is_file()]
    if mancanti:
        raise SemanticaNonPronta(
            f"Modello di embedding assente: mancano {', '.join(mancanti)}.\n"
            f"La ricerca ibrida ha bisogno di {MODELLO_ATTESO} esportato in ONNX "
            f"(model.onnx + tokenizer.json) in {model_dir}.\n"
            "Si scarica sulla VPS con `vps1777 indice-modello` "
            "(vedi docs/RICERCA-IBRIDA.md). Nel frattempo `search` (FTS5) "
            "funziona normalmente: nessun'altra capacità è compromessa."
        )
    # onnxruntime, almeno dalla 1.29, porta una telemetria che parte già all'`import`: la 1.32 contatta un server di
    # Microsoft anche se subito dopo si chiama `disable_telemetry_events` (visto il 27/12/2026 con strace). La ferma solo questa variabile, e
    # solo se c'è PRIMA. Nel contenitore non uscirebbe comunque niente, perché non ha Internet; ma questo codice
    # gira anche su un PC, quando l'indice si costruisce lì.
    os.environ["ORT_DISABLE_TELEMETRY"] = "1"
    try:
        import onnxruntime as ort
        from tokenizers import Tokenizer
    except ImportError as exc:                      # pragma: no cover — dipendenza d'immagine
        raise SemanticaNonPronta(
            f"Runtime di embedding non installato nell'immagine ({exc}). "
            "Attese: onnxruntime, tokenizers."
        ) from exc
    # e in più la strada ufficiale, se una versione futura cambiasse nome alla variabile
    spegni = getattr(ort, "disable_telemetry_events", None)
    if callable(spegni):
        spegni()
    opts = ort.SessionOptions()
    # Il server ne usa 2 (vedi `_carica_modello`); il costruttore, sul PC, tutti.
    opts.intra_op_num_threads = thread
    opts.inter_op_num_threads = 1
    sess = ort.InferenceSession(str(onnx), opts, providers=["CPUExecutionProvider"])
    tk = Tokenizer.from_file(str(tok))
    tk.enable_truncation(MAX_TOKEN)
    tk.enable_padding()
    log.info("modello di embedding caricato da %s", model_dir)
    return sess, tk


def _carica_modello(model_dir: Path) -> tuple[Any, Any]:
    """Sessione ONNX + tokenizer, una volta sola per processo.

    Thread-safe con lock: i tool MCP girano sull'executor dei tool di `server.py` (tre
    thread, dal 05/10; prima FastMCP li eseguiva dentro l'event loop) e due
    richieste in parallelo caricherebbero il modello due volte (900 MB di RAM
    invece di 450, per pura sfortuna di timing).
    """
    global _SESSIONE, _TOKENIZER
    if _SESSIONE is not None:
        return _SESSIONE, _TOKENIZER
    return _carica_e_misura(model_dir, "prima ricerca")


def _carica_e_misura(model_dir: Path, da: str) -> tuple[Any, Any]:
    global _SESSIONE, _TOKENIZER, _IMPRONTA
    with _LOCK:
        if _SESSIONE is not None:                       # qualcuno l'ha caricato mentre aspettavo
            return _SESSIONE, _TOKENIZER
        _STATO.clear()
        _STATO.update(stato="in_caricamento", da=da)
        inizio = time.monotonic()
        try:
            # 2 thread: la VPS ha 4 core e sei container. Un embedding da 25 ms non
            # vale la fame di CPU degli altri servizi.
            # L'impronta prima della sessione: chi vede la sessione pronta la trova già.
            _IMPRONTA = impronta_modello(model_dir) if _ci_sono_i_file(model_dir) else None
            _SESSIONE, _TOKENIZER = apri_modello(model_dir, thread=2)
        except Exception as exc:
            _STATO.update(stato="errore", errore=str(exc)[:300])
            raise
        secondi = round(time.monotonic() - inizio, 1)
        _STATO.update(stato="caricato", secondi=float(secondi))
        log.info("modello di embedding caricato in %.1f s (%s)", secondi, da)
        return _SESSIONE, _TOKENIZER


def _ci_sono_i_file(model_dir: Path) -> bool:
    return all((model_dir / f).is_file() for f in ("model.onnx", "tokenizer.json"))


def stato_modello(model_dir: Path) -> dict[str, Any]:
    """{stato, secondi?, da?, errore?}: assente (mancano i file), non_caricato,
    in_caricamento, caricato, errore. Per /health: quanto ha impiegato il caricamento è
    la misura del tetto di memoria (P2)."""
    if _SESSIONE is None and _STATO.get("stato") == "non_caricato" and not all(
            (model_dir / f).is_file() for f in ("model.onnx", "tokenizer.json")):
        return {"stato": "assente"}
    return dict(_STATO)


def riscalda_modello(model_dir: Path, *, indici: int) -> None:
    """Carica il modello all'avvio, in un thread, se c'è almeno un indice che lo userà
    (P2, 11/10/2026). Prima lo pagava la prima search_ibrida, in faccia al client: il
    04/10, col modello finito in swap, 8 min 25 s. Un errore resta nello stato e nel log
    e non ferma niente: la prima ricerca riproverà e lo dirà."""
    if indici <= 0:
        log.info("nessun indice vettoriale: il modello si carica alla prima search_ibrida")
        return
    if not all((model_dir / f).is_file() for f in ("model.onnx", "tokenizer.json")):
        log.info("modello di embedding assente in %s: niente da riscaldare", model_dir)
        return
    try:
        _carica_e_misura(model_dir, "avvio")
    except Exception as exc:                            # noqa: BLE001 — thread di avvio
        log.warning("riscaldamento del modello fallito: %s", exc)


def embed_query(testo: str, model_dir: Path) -> bytes:
    """La query come vettore già impacchettato per sqlite-vec (float32 little-endian).

    Passa da `codifica`, lo stesso punto del costruttore dell'indice: pooling e
    normalizzazione (nel grafo, o qui se il grafo non li ha) non possono divergere
    fra chi costruisce e chi interroga.
    """
    sess, tk = _carica_modello(model_dir)   # PRIMA il controllo: se manca il modello,
    return codifica(sess, tk, [PREFISSO_QUERY + (testo or "").strip()])[0]


def codifica(sess: Any, tk: Any, testi: list[str]) -> list[bytes]:
    """Testi GIÀ prefissati → vettori impacchettati per sqlite-vec, in un lotto.

    È il punto unico da cui passano la query (`embed_query`, un testo) e i
    passaggi dell'indice (il costruttore, lotti da decine): stessa tokenizzazione,
    stesso grafo, stesso impacchettamento. Il padding del lotto non entra nel
    vettore, perché il pooling pesa con `attention_mask` (misurato contro l'indice
    del POC: coseno 1.000000 anche a lotti misti).

    Due grafi accettati: il nostro export (pooling e norma dentro il grafo, esce il
    vettore) e l'ONNX ufficiale del repo del modello (esce l'hidden state 3D: il
    pooling lo fa questa funzione, e il grafo chiede anche `token_type_ids`).
    """
    import numpy as np                      # qui e non in testa: l'errore parlante sul
                                            # modello mancante non deve dipendere da un import
    enc = tk.encode_batch(testi)
    ids = np.array([e.ids for e in enc], dtype=np.int64)
    mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
    feed = {"input_ids": ids, "attention_mask": mask}
    if "token_type_ids" in {i.name for i in sess.get_inputs()}:
        feed["token_type_ids"] = np.zeros_like(ids)    # un solo segmento, come nel training
    out = sess.run(None, feed)[0]
    if out.ndim == 3:
        # L'ONNX UFFICIALE del modello (26/09/2026, `vps1777 indice-modello`) restituisce
        # l'hidden state: il mean-pooling pesato con `attention_mask` e la norma L2 si
        # fanno qui, come li fa il grafo del nostro export. Il padding resta fuori dalla
        # media. Misurato contro l'indice del primario: coseno ≥ 0,9997 (stesso spazio,
        # non stessi byte: l'impronta del modello nell'indice è diversa).
        peso = mask[..., None].astype(out.dtype)
        out = (out * peso).sum(axis=1) / np.clip(peso.sum(axis=1), 1e-9, None)
        out = out / np.clip(np.linalg.norm(out, axis=1, keepdims=True), 1e-12, None)
    return [struct.pack(f"{DIM}f", *vec.astype("float32")) for vec in out]


def percorso_indice(db_path: Path) -> Path:
    """`/…/archivio.db` → `/…/archivio.vec.db` (l'indice vive accanto al suo DB)."""
    return db_path.with_suffix(".vec.db")


def impronta_modello(model_dir: Path) -> str:
    """sha256 di model.onnx + tokenizer.json: due export diversi dello «stesso»
    modello (l'int8 scartato dal POC, per esempio) danno vettori diversi. Il nome
    non basta a dirlo; il contenuto sì."""
    h = hashlib.sha256()
    for nome in ("model.onnx", "tokenizer.json"):
        with open(model_dir / nome, "rb") as f:
            while blocco := f.read(1 << 20):
                h.update(blocco)
    return h.hexdigest()[:32]


def impronta_in_uso() -> str | None:
    """L'impronta del modello caricato in questo processo. None se nessuno l'ha caricato."""
    return _IMPRONTA


def equivalenti(a: str, b: str) -> bool:
    """Due impronte dello stesso spazio: gli stessi byte, o due voci dell'elenco chiuso."""
    return a == b or (a in IMPRONTE_EQUIVALENTI and b in IMPRONTE_EQUIVALENTI)


def altro_spazio(meta: dict[str, str], impronta: str | None) -> str | None:
    """Perché i vettori di questo indice NON si confrontano con quelli della domanda; None se si può.

    `meta` è la scheda dell'indice, `impronta` quella del modello che trasforma la domanda. Lo usano
    la ricerca e il costruttore: se una accettasse ciò che l'altro rifiuta, un indice resterebbe
    servito senza aggiornarsi più."""
    if impronta is None:
        # Non «passa»: un confronto che non sa con che cosa confrontare si spegnerebbe in silenzio
        return "non so con che modello è fatta la domanda: i vettori non si possono confrontare"
    sua = meta.get("modello_impronta")
    if not sua:
        nome = meta.get("modello") or _MODELLO_PRIMA_DELLE_IMPRONTE
        sua = IMPRONTA_PRIMA_DELLE_IMPRONTE if nome == _MODELLO_PRIMA_DELLE_IMPRONTE else "nessuna"
    if equivalenti(sua, impronta):
        return None
    return (f"l'indice è di un altro spazio (modello {meta.get('modello', '?')}, impronta {sua[:8]}; "
            f"la domanda usa {impronta[:8]}): va ricostruito")


def meta_indice(conn: Any, alias: str = "vec") -> dict[str, str]:
    """I metadati dell'indice ATTACHato: modello, perimetro, quando, quanto.

    Servono a rispondere alla domanda che un risultato semantico solleva sempre:
    *questo indice copre il periodo che sto cercando?* Un indice parziale che non
    dichiara il proprio perimetro produce zeri che sembrano assenze.
    """
    try:
        return {k: v for k, v in conn.execute(
            f"SELECT chiave, valore FROM {alias}.indice_meta")}
    except Exception:                                   # noqa: BLE001 — indice vecchio senza meta
        return {}


def knn_dedup(conn: Any, blob: bytes, *, topn: int, k_chunk: int = 400,
              alias: str = "vec", tabella: str = TABELLA) -> list[int]:
    """I `topn` MESSAGGI più vicini, dedotti dai chunk più vicini.

    L'indice è per CHUNK (un messaggio lungo produce più vettori: è la cura che
    ha raddoppiato il recall nel POC). Il rank di un messaggio è quello del suo
    chunk migliore — e la deduplica va fatta QUI, in Python: sqlite-vec vieta
    GROUP BY/ORDER BY diversi da `distance` nelle query knn (misurato: solleva
    «Only a single 'ORDER BY distance' clause is allowed»).
    """
    return [rid for rid, _ in knn_dedup_distanze(conn, blob, topn=topn, k_chunk=k_chunk,
                                                 alias=alias, tabella=tabella)]


def knn_dedup_distanze(conn: Any, blob: bytes, *, topn: int, k_chunk: int = 400,
                       alias: str = "vec", tabella: str = TABELLA) -> list[tuple[int, float]]:
    """Come `knn_dedup`, con la distanza del chunk migliore di ogni messaggio.

    La distanza serve alla fusione FRA DB (S2, 05/10): il modello è lo stesso per tutti
    gli indici, quindi le distanze si confrontano; il rank dentro un DB no, perché il
    primo di ogni DB sarebbe sempre pari al primo di un altro."""
    return [(rid, dist) for rid, dist, _ in knn_pezzi(
        conn, blob, topn=topn, k_chunk=k_chunk, alias=alias, tabella=tabella)]


def pezzi_di_chi(conn: Any, speaker: str, alias: str = "vec") -> str | None:
    """La tabella temporanea coi rowid dei pezzi scritti da `speaker`, da dare a `knn_pezzi` come `solo`; None se non si può
    fare (un DB senza `idx_voce`, un indice senza registro). Vive con la connessione: la si prepara una volta.

    Senza, i 400 pezzi più vicini si prendevano fra quelli di TUTTI e poi si scartavano gli altri. Su un archivio dove chi
    scrive è l'1% dei pezzi, dei suoi 20 messaggi più vicini se ne vedevano 5, 2, 0, 0, 0, 0 in sei prove; così tutti,
    e in metà tempo (02/01/2027)."""
    nome = f"pezzi_{speaker}"
    if conn.execute("SELECT 1 FROM temp.sqlite_master WHERE name = ?", (nome,)).fetchone():
        return f"temp.{nome}"
    quanti = ",".join(f"({k})" for k in range(CHUNK_MAX))
    try:
        conn.execute(f"CREATE TEMP TABLE {nome}(r INTEGER PRIMARY KEY)")
        # l'ordine è fissato: le righe di chi parla dall'indice, poi il loro posto nel registro. Il contrario aprirebbe ogni messaggio
        conn.execute(f"INSERT OR IGNORE INTO temp.{nome} WITH n(k) AS (VALUES {quanti}) "
                     "SELECT g.primo_chunk + n.k FROM main.messages m INDEXED BY idx_voce "
                     f"CROSS JOIN {alias}.indice_righe g ON g.msg_rowid = m.rowid CROSS JOIN n ON n.k < g.n_chunk "
                     "WHERE m.speaker = ?", (speaker,))
        conn.commit()           # una transazione lasciata aperta terrebbe il DB in lettura, e chi scrive aspetterebbe
    except sqlite3.DatabaseError as exc:
        log.info("elenco dei pezzi di %s non disponibile: %s", speaker, exc)
        conn.rollback()
        conn.execute(f"DROP TABLE IF EXISTS temp.{nome}")
        conn.commit()
        return None
    return f"temp.{nome}"


# Chi scrive ha pochi pezzi (32 MB su tutti gli archivi dove è stato misurato, contro 2,3 GB di indici): si leggono una volta e si
# confrontano in memoria. Ogni ricerca sulla vec0 li rileggeva dal disco, e una domanda con tre formulazioni tre volte.
PEZZI_IN_MEMORIA = 30_000
MEMORIA_MAX = 128 * 1024 * 1024
_VETTORI: dict[tuple, tuple[Any, Any, Any]] = {}
_VETTORI_LOCK = threading.Lock()


def vettori_ricordati(chiave: tuple) -> tuple[Any, Any, Any] | None:
    with _VETTORI_LOCK:
        if chiave in _VETTORI:
            _VETTORI[chiave] = _VETTORI.pop(chiave)          # usato adesso: in fondo alla fila di chi esce
        return _VETTORI.get(chiave)


def vettori_di_chi(conn: Any, solo: str, chiave: tuple, alias: str = "vec", tabella: str = TABELLA) -> tuple[Any, Any, Any] | None:
    """(rowid dei pezzi, rowid dei messaggi, vettori) della tabella `solo`; None se sono troppi per tenerli in memoria.

    `chiave` è (file, com'era sul disco, chi parla): a file cambiato i vettori di prima non si usano più e si tolgono."""
    if (pronti := vettori_ricordati(chiave)) is not None:
        return pronti
    if conn.execute(f"SELECT count(*) FROM (SELECT 1 FROM {solo} LIMIT {PEZZI_IN_MEMORIA + 1})").fetchone()[0] > PEZZI_IN_MEMORIA:
        return None
    import numpy as np                                   # arriva con onnxruntime: dove ci sono i vettori c'è
    righe = conn.execute(f"SELECT rowid, msg_rowid, embedding FROM {alias}.{tabella} "
                         f"WHERE rowid IN (SELECT r FROM {solo}) ORDER BY rowid").fetchall()
    v = (np.array([r[0] for r in righe], dtype=np.int64), np.array([r[1] for r in righe], dtype=np.int64),
         np.frombuffer(b"".join(r[2] for r in righe), dtype="<f4").reshape(len(righe), DIM))
    with _VETTORI_LOCK:
        for k in [k for k in _VETTORI if k[0] == chiave[0] and k[1] != chiave[1]]:
            del _VETTORI[k]
        _VETTORI[chiave] = v
        while sum(x[2].nbytes for x in _VETTORI.values()) > MEMORIA_MAX and len(_VETTORI) > 1:
            del _VETTORI[next(iter(_VETTORI))]
    return v


def knn_in_memoria(v: tuple[Any, Any, Any], blob: bytes, *, topn: int, k_chunk: int = 400) -> list[tuple[int, float, int]]:
    """Come `knn_pezzi`, sui vettori di `vettori_di_chi`: la stessa distanza della vec0 (euclidea), a parità il rowid minore."""
    import numpy as np
    pezzi_, messaggi, vettori = v
    distanze = np.sqrt(((vettori - np.frombuffer(blob, dtype="<f4")) ** 2).sum(axis=1))
    ordine: dict[int, tuple[int, float, int]] = {}
    for i in np.argsort(distanze, kind="stable")[:k_chunk]:
        ordine.setdefault(int(messaggi[i]), (int(messaggi[i]), float(distanze[i]), int(pezzi_[i])))
        if len(ordine) >= topn:
            break
    return list(ordine.values())


def knn_pezzi(conn: Any, blob: bytes, *, topn: int, k_chunk: int = 400,
              alias: str = "vec", tabella: str = TABELLA, solo: str | None = None) -> list[tuple[int, float, int]]:
    """Come `knn_dedup_distanze`, con il rowid del PEZZO migliore di ogni messaggio (P4):
    con `primo_chunk` del registro dice quale finestra del testo ha colpito. `solo` è la
    tabella di `pezzi_di_chi`: i vicini si cercano solo lì dentro."""
    dentro = f"AND rowid IN (SELECT r FROM {solo}) " if solo else ""
    cur = conn.execute(
        f"SELECT msg_rowid, distance, rowid FROM {alias}.{tabella} "
        f"WHERE embedding MATCH ? AND k = ? {dentro}ORDER BY distance", (blob, int(k_chunk)))
    visti: set[int] = set()
    ordine: list[tuple[int, float, int]] = []
    for rid, dist, pezzo in cur:
        if rid in visti:
            continue
        visti.add(rid)
        ordine.append((rid, float(dist), int(pezzo)))
        if len(ordine) >= topn:
            break
    return ordine


def _distanze_dai_blocchi(conn: Any, domande: list[Any], alias: str, tabella: str,
                          basta: Callable[[], bool]) -> tuple[Any, list[Any]] | None:
    """(rowid di ogni pezzo, per ogni domanda le sue distanze) leggendo i blocchi della vec0 una volta; None se non sono
    fatti come li conosciamo: per ogni blocco i posti occupati (un bit l'uno), i rowid, e i vettori in fila."""
    import numpy as np
    rowid: list[Any] = [np.empty(0, dtype="<i8")]
    distanze: list[list[Any]] = [[np.empty(0, dtype="<f4")] for _ in domande]
    # ⚠️ niente ORDER BY: SQLite ordinerebbe i blocchi interi in un file temporaneo, grande come l'indice, e nel contenitore
    # non c'è posto («database or disk is full» su cinque archivi, alla prima prova sulla VPS). L'ordine lo fa chi chiama
    for validi, ids, vettori in conn.execute(
            f"SELECT c.validity, c.rowids, v.vectors FROM {alias}.{tabella}_chunks c "
            f"CROSS JOIN {alias}.{tabella}_vector_chunks00 v ON v.rowid = c.chunk_id"):
        if basta():             # come se l'avesse fermata SQLite: chi chiama sa già che cosa vuol dire
            raise sqlite3.OperationalError("interrupted")
        posti = len(ids) // 8
        if not posti or len(validi) * 8 != posti or len(vettori) != posti * DIM * 4:
            return None
        pieni = np.unpackbits(np.frombuffer(validi, dtype=np.uint8), bitorder="little").astype(bool)
        m = np.frombuffer(vettori, dtype="<f4").reshape(posti, DIM)[pieni]
        rowid.append(np.frombuffer(ids, dtype="<i8")[pieni])
        for q, sue in zip(domande, distanze, strict=True):
            sue.append(((m - q) ** 2).sum(axis=1))
    return np.concatenate(rowid), [np.sqrt(np.concatenate(sue)) for sue in distanze]


def _messaggi_dei_pezzi(conn: Any, pezzi_: list[int], alias: str, tabella: str) -> dict[int, int]:
    messaggio: dict[int, int] = {}
    for da in range(0, len(pezzi_), 500):
        gruppo = pezzi_[da:da + 500]
        messaggio.update(conn.execute(f"SELECT rowid, msg_rowid FROM {alias}.{tabella} "
                                      f"WHERE rowid IN ({','.join('?' * len(gruppo))})", gruppo).fetchall())
    return messaggio


def knn_insieme(conn: Any, blobs: list[bytes], *, topn: int, k_chunk: int = 400,
                alias: str = "vec", tabella: str = TABELLA,
                basta: Callable[[], bool] = lambda: False) -> list[list[tuple[int, float, int]]] | None:
    """`knn_pezzi` per una o più domande con UNA lettura dell'indice; None se i blocchi della vec0 non sono come li conosciamo.

    La vec0 risponde a una domanda per volta, e per ognuna rilegge tutti i vettori. Su un indice che non sta nella memoria
    della macchina vuol dire dal disco: con tre formulazioni, sui due archivi più grandi, 33 secondi; così 17, con gli
    stessi pezzi (02/01/2027).

    E si può fermare: `basta` si guarda a ogni blocco (1,5 MB). La ricerca della vec0 è codice C che non ascolta nessuno, e una
    sola su un indice grande vale 8 secondi oltre il limite."""
    try:
        import numpy as np
    except ImportError:                                 # senza, resta la vec0, che non lo vuole
        return None
    try:
        letti = _distanze_dai_blocchi(conn, [np.frombuffer(b, dtype="<f4") for b in blobs], alias, tabella, basta)
    except sqlite3.OperationalError as exc:
        if "no such" not in str(exc):
            raise
        letti = None
    if letti is None:
        log.warning("i blocchi dell'indice non sono come li conosco: cerco una domanda per volta")
        return None
    rowid, distanze = letti
    primi = [[(int(rowid[i]), float(d[i])) for i in np.lexsort((rowid, d))[:k_chunk]] for d in distanze]
    messaggio = _messaggi_dei_pezzi(conn, sorted({pezzo for lista in primi for pezzo, _ in lista}), alias, tabella)
    fuori = []
    for lista in primi:
        ordine: dict[int, tuple[int, float, int]] = {}
        for pezzo, distanza in lista:
            ordine.setdefault(messaggio[pezzo], (messaggio[pezzo], distanza, pezzo))
        fuori.append(list(ordine.values())[:topn])
    return fuori


def registro_pezzi(conn: Any, rowids: list[int], alias: str = "vec") -> dict[int, tuple[int, str]]:
    """{msg_rowid: (primo_chunk, impronta)} dal registro del costruttore; {} se manca."""
    if not rowids:
        return {}
    try:
        seg = ",".join("?" * len(rowids))
        return {r: (int(p), str(i)) for r, p, i in conn.execute(
            f"SELECT msg_rowid, primo_chunk, impronta FROM {alias}.indice_righe "
            f"WHERE msg_rowid IN ({seg})", rowids)}
    except Exception:                                   # noqa: BLE001 — indice senza registro
        return {}


def uuid_registrati(conn: Any, rowids: list[int], alias: str = "vec") -> dict[int, str] | None:
    """Per i rowid dati, l'uuid che il costruttore ha REGISTRATO accanto al vettore.

    `None` = l'indice non ha il registro `indice_righe` (un indice del POC, o
    illeggibile): i risultati non sono verificabili, e chi chiama lo DICHIARA.
    Un rowid assente dal dizionario = un vettore che il registro non spiega.

    PERCHÉ ESISTE: l'indice lavora sul rowid, e l'indexer fa `INSERT OR REPLACE`
    sull'uuid. Dopo un re-ingest un rowid dell'indice può non esistere più, o
    appartenere a un ALTRO messaggio: senza questo confronto il server
    restituirebbe quel messaggio per il senso di un altro, con l'aria di un
    risultato giusto.
    """
    try:
        c = conn.execute(f"SELECT 1 FROM {alias}.sqlite_master "
                         "WHERE type = 'table' AND name = 'indice_righe'").fetchone()
    except Exception:                                   # noqa: BLE001 — dichiarato come non verificabile
        return None
    if c is None:
        return None
    if not rowids:
        return {}
    seg = ",".join("?" * len(rowids))
    return {r: u for r, u in conn.execute(
        f"SELECT msg_rowid, uuid FROM {alias}.indice_righe WHERE msg_rowid IN ({seg})",
        [int(x) for x in rowids])}


def verdetto_registro(verificabile: bool, *, candidati: int, assenti: int,
                      uuid_diversi: int) -> dict[str, Any]:
    """Il campo `verifica` di `indici[]`: quanti risultati vettoriali sono stati
    scartati perché l'indice non combacia più col DB, e cosa fare.

    Il conto è sui CANDIDATI esaminati (i vicini del knn, non l'intero indice):
    zero scarti qui non certifica tutto l'indice — lo fa `costruisci_indice.py
    --controlla`.
    """
    scartati = assenti + uuid_diversi
    cura = ("lancia `services/archive-mcp/tools/costruisci_indice.py --controlla` "
            "su una copia del DB e aggiorna l'indice (docs/RICERCA-IBRIDA.md)")
    if not verificabile:
        stato = ("indice senza registro: l'uuid dei risultati vettoriali non è "
                 "verificabile (indice costruito prima del costruttore; si cura con "
                 "`--ricostruisci`)")
        if assenti:
            stato += f"; {assenti} rowid assenti dal DB scartati — {cura}"
    elif scartati:
        stato = (f"indice disallineato col DB: {scartati} risultati vettoriali scartati "
                 f"({assenti} rowid spariti, {uuid_diversi} rowid ora di un altro "
                 f"messaggio) — {cura}")
    else:
        # «verificato» solo se qualcosa è stato guardato: con zero candidati non ho misurato
        stato = ("verificato: ogni risultato vettoriale combacia col DB (uuid per rowid)" if candidati
                 else "niente da verificare: nessun risultato vettoriale in questa ricerca")
    return {"registro": verificabile, "candidati": candidati, "scartati": scartati,
            "rowid_assenti": assenti, "uuid_diversi": uuid_diversi, "stato": stato}


# Parole che in una domanda parlata non portano segnale. Non è una lista di
# stopword «linguistica»: è la lista di ciò che rovina una query FTS5, misurata
# sul caso reale (sotto).
_VUOTE = {
    "a", "ad", "ai", "al", "alla", "alle", "allo", "anche", "che", "chi", "ci",
    "coi", "col", "come", "con", "cosa", "cui", "da", "dai", "dal", "dalla",
    "de", "dei", "del", "della", "delle", "dello", "di", "dove", "e", "ed",
    "era", "erano", "essere", "gia", "già", "gli", "ho", "i", "il", "in", "io",
    "la", "le", "lo", "ma", "mi", "mia", "mie", "miei", "mio", "ne", "nei",
    "nel", "nella", "nelle", "nello", "non", "o", "per", "piu", "più", "qual",
    "quale", "quando", "quanto", "quella", "quello", "questa", "questo", "sono",
    "su", "sul", "sulla", "te", "tu", "tuo", "un", "una", "uno", "and", "for",
    "from", "how", "of", "on", "or", "that", "the", "to", "was", "were", "what",
    "when", "where", "which", "with",
}


def query_fts_da_naturale(testo: str) -> str:
    """Da una domanda parlata a un'espressione FTS5 utile — o stringa vuota.

    🔴 PERCHÉ ESISTE, misurato in produzione il 07/09 al primo collaudo dal vivo.
    FTS5 fa **AND implicito** fra tutti i termini: passargli «la dashboard dove i
    file erano pianeti nello spazio» significa chiedere i documenti che
    contengono *anche* «la», «dove», «i», «erano» — cioè solo testi lunghissimi
    dove quelle parole capitano tutte insieme. Il risultato non era zero (che si
    sarebbe notato): erano **quattro risultati plausibili e inutili**, che la
    fusione poi promuoveva sopra i veri. *Il rumore che passa il controllo è più
    dannoso del silenzio.*

    La cura: tenere i termini che portano segnale e unirli con OR, così bm25
    premia chi ne contiene di più e di più rari. Senza nessun termine utile
    restituisce "" — e chi chiama salta il ramo full-text invece di inventarselo.

    Fino al 22/12/2026 ne servivano due, per prudenza e senza una misura. Misurato: 56 domande di
    una parola sola (la più rara di altrettante domande del banco, 44.911 pezzi), la risposta è
    nei primi 5 in 1 caso coi soli vettori e in 9 con anche il full-text; meglio in 9, peggio in 1.
    """
    parole = [p.strip(".,;:!?()[]{}«»\"'`").lower()
              for p in (testo or "").split()]
    utili = [p for p in parole if len(p) > 2 and p not in _VUOTE and not p.isdigit()]
    # de-duplica conservando l'ordine: «memoria … memoria» non pesa doppio
    viste, tenuti = set(), []
    for p in utili:
        if p not in viste:
            viste.add(p)
            tenuti.append(p)
    if not tenuti:
        return ""
    # le virgolette dentro una parola si raddoppiano (`27"curvo`): senza, FTS5 rifiutava
    # l'espressione e il ramo per parole di `search_ibrida` cadeva per ogni DB
    return " OR ".join('"' + p.replace('"', '""') + '"' for p in tenuti)


# Il PASSAGGIO (banco del 01/10/2026). Lo snippet di FTS5 si ferma a 64 token e
# comincia dove capita: su un vocale o un verbale lungo la risposta sta spesso fuori, e
# chi legge deve aprire il file. Misurato sui CRITERIO di graphify (S = l'elemento si
# legge senza aprire niente, prime 10 righe): voce-1777 9 → 13 con 64 token, 14 con una
# finestra di 120 parole, 17 con 200; i messaggi brevi di Telegram non cambiano.
PASSAGGIO_MAX = 400
_OPERATORI_FTS = {"or", "and", "not", "near"}


def termini_della_query(espressione: str) -> set[str]:
    """Le parole di un'espressione FTS5 (o di una query naturale già convertita), senza
    operatori, virgolette e asterischi: servono a trovare il punto del testo."""
    return {w for w in re.findall(r"[^\W_]+", (espressione or "").lower())
            if w not in _OPERATORI_FTS and len(w) > 1}


def passaggio(testo: str, termini: set[str], parole: int) -> str:
    """La finestra di `parole` parole dove i `termini` sono più fitti, dal testo intero.
    Un taglio si dichiara con «…» ai bordi; senza termini, l'inizio del testo."""
    w = (testo or "").split()
    if len(w) <= parole:
        return " ".join(w)
    segni = [1 if termini and any(t in termini for t in re.findall(r"[^\W_]+", x.lower()))
             else 0 for x in w]
    somma = sum(segni[:parole])
    meglio, inizio = somma, 0
    for i in range(1, len(w) - parole + 1):
        somma += segni[i + parole - 1] - segni[i - 1]
        if somma > meglio:
            meglio, inizio = somma, i
    corpo = " ".join(w[inizio:inizio + parole])
    return ("…" if inizio > 0 else "") + corpo + ("…" if inizio + parole < len(w) else "")


def fondi_rrf(fts: list, vec: list, *, k: int = RRF_K,
              peso_fts: float = RRF_PESO_FTS) -> list:
    """Reciprocal Rank Fusion PESATA delle due liste (identità qualsiasi hashable).

    ⚠️ Il peso NON è cosmesi. Con RRF di default (k=60, pesi pari) il POC ha
    misurato una REGRESSIONE: un risultato esatto primo in FTS5 usciva dai
    top-10 perché due mediocri-in-entrambe-le-liste lo superavano. Cioè la
    fusione peggiorava proprio il caso che funzionava. Con questi parametri la
    regressione sparisce e restano i guadagni: è il motivo per cui i default
    stanno scritti qui e non nella firma di chi chiama.
    """
    return fondi_rrf_liste([(fts, peso_fts), (vec, 1.0)], k=k)


def fondi_rrf_liste(liste: list[tuple[list, float]], *, k: int = RRF_K) -> list:
    """RRF pesata di N liste `(lista, peso)`: la forma generale di `fondi_rrf`.

    Serve alle riformulazioni: ogni testo porta la sua lista FTS (peso
    `peso_fts`) e la sua vettoriale (peso 1). Una riga che torna in più liste
    somma, e sale: è l'accordo fra formulazioni diverse della stessa domanda.
    A parità di punti vince chi è comparso prima (l'ordine delle liste conta:
    la domanda viene per prima).
    """
    punti: dict[Any, float] = {}
    for lista, peso in liste:
        for i, ident in enumerate(lista, 1):
            punti[ident] = punti.get(ident, 0.0) + peso / (k + i)
    return [ident for ident, _ in sorted(punti.items(), key=lambda kv: -kv[1])]


# Quante riformulazioni si accettano oltre alla domanda. Ogni testo costa un
# embedding e due interrogazioni per DB; tre bastano a coprire i modi in cui una
# domanda si dice (il banco del 30/09 ne usa due).
RIFORMULAZIONI_MAX = 3
TESTO_RICERCA_MAX = 8000


def testi_della_ricerca(query: str, riformulazioni: list[str] | None) -> list[str]:
    """La domanda più le riformulazioni valide, senza doppioni, nell'ordine dato.

    Una riformulazione vuota o uguale alla domanda si scarta in silenzio (non
    aggiunge niente); una lista più lunga di `RIFORMULAZIONI_MAX` è un errore
    detto, non un taglio muto: chi chiama deve sapere che le ultime non
    sarebbero entrate.
    """
    extra = [t.strip() for t in (riformulazioni or []) if t and t.strip()]
    if len(extra) > RIFORMULAZIONI_MAX:
        raise ValueError(
            f"riformulazioni: al massimo {RIFORMULAZIONI_MAX}, ne sono arrivate "
            f"{len(extra)}. Tieni le più diverse fra loro: due modi davvero "
            "diversi di dire la domanda valgono più di cinque parafrasi.")
    # il modello legge al più 512 token: il resto costerebbe tempo e memoria senza cambiare la risposta
    lungo = max(len(t) for t in [query.strip(), *extra])
    if lungo > TESTO_RICERCA_MAX:
        raise ValueError(f"un testo della ricerca è di {lungo} caratteri, il massimo è {TESTO_RICERCA_MAX}: scrivi la "
                         "domanda, non il documento da cercare")
    testi, visti = [], set()
    for t in [query.strip(), *extra]:
        chiave = " ".join(t.lower().split())
        if chiave and chiave not in visti:
            visti.add(chiave)
            testi.append(t)
    return testi or [query]
