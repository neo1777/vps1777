# Collaudo su VPS vergine — il test definitivo

> Runbook del **test end-to-end su macchina formattata**: dall'host vuoto allo stack
> validato, con le verifiche mirate sulle cure entrate fino alla 0.43.x. L'ordine è
> quello deciso il 02/08: **prima** formattazione + reinstallazione, **poi** il campione
> cieco del voice-tagging (che si tara sui dati ricaricati, non su quelli vecchi).

## 0 · Prima di formattare — ciò che dopo non si recupera

| Cosa | Chi | Note |
|---|---|---|
| Backup dei dati veri (DB archivio, profilo NotebookLM, secrets) | proprietario | [BACKUP-RESTORE.md](BACKUP-RESTORE.md); i DB rigenerabili dal re-ingest possono anche non essere salvati |
| Fotografia dello stato della macchina viva | fatta | baseline raccolta il 17/08 in sola lettura (fuori repo, canale operativo) |
| Credenziali che ruotano col format (password root/utente, chiavi ssh) | proprietario | la rotazione al format è decisa: annotare le nuove fuori dalla macchina |
| **Decidere la cifratura del disco/volume** (H56) | proprietario | l'unica cura per lo snapshot pre-update in chiaro che non rompe il rollback si fa **sul disco, al format** (es. LUKS sul volume dati): dopo, il treno è passato fino al prossimo format. *Decisione presa al format del 23/08/2026: provato Debian 13 coi volumi cifrati, la VPS era instabile → Debian 12, dischi in chiaro, rischio accettato (voce `H56` del registro)* |
| **Fotografia `pre-format` delle 9 prove empiriche** — sulla VPS VIVA, via ssh | chiunque, PRIMA del format | ⚠️ un'installazione fatta con `deploy.sh`/installer **non ha `.git` né (se vecchia) le prove**: si portano dal PC. Dal PC: `scp -r tools/prove-empiriche <vps>:/root/pf/tools/` poi sulla VPS `cd /root/pf && VPS1777_REPO=/home/vps1777/vps1777 bash tools/prove-empiriche/lancia-tutte.sh --fase pre-format` → copiare fuori `onboarding/prove-empiriche-pre-format.json`. **È l'unico gesto che scade col format** |

## 1 · Installazione (host vuoto → stack su)

Due vie equivalenti, ed **entrambe devono funzionare** — il collaudo della vergine
collauda anche la via che si sceglie:

- **installer grafico** (dal PC, zero comandi): `installer/launch.sh` → form → Installa
  ([installer/README.md](../installer/README.md));
- **CLI dal PC**: `./deploy.sh` (trasferisce il repo via tar-over-ssh: sulla VPS **non
  c'è `.git`** — è normale, non un difetto);
- (la terza, manuale sulla VPS con `git clone` + `setup.sh`, resta per chi fa a mano).

Il punto che il collaudo deve provare, per qualunque via: la versione risolta da
**releases/latest** e le **immagini firmate** da ghcr dichiarano **lo stesso numero**.

> **Intoppi visti al primo collaudo reale (23-27/08/2026)** — tutti dopo un'installazione
> riuscita, nessuno un difetto dell'installazione; i dettagli in
> [TROUBLESHOOTING.md](TROUBLESHOOTING.md):
> 0. il **recipient age** non rinasce col format: il primo `vps1777 update` si ferma
>    fail-safe sul backup finché non ricopi la chiave PUBBLICA dal PC in
>    `tools/age-recipients.txt` (mai generare la coppia sulla VPS —
>    [BACKUP-RESTORE.md](BACKUP-RESTORE.md));
> 1. l'URL `*.ts.net` può non risolvere per decine di minuti se un resolver pubblico ha
>    **cache negativa** (chiesta prima che il record nascesse) — diagnosi con `dig` su
>    resolver diversi, cura col purge di 1.1.1.1;
> 2. i **connector claude.ai** della macchina precedente sono doppiamente morti (secret
>    rigenerato + hostname eventualmente cambiato): si ricreano, non si «riconnettono»;
> 3. ricreandoli, il flusso passa dalla **consent OAuth** — che fino alla `0.43.1` su
>    Chrome moriva in silenzio al click su Autorizza (`H69`, curato in `0.43.2`): fu il
>    primo attraversamento reale di quel ramo dalla sua nascita (`0.33.0`).

A macchina formattata e **prima** dell'installer, la seconda fotografia. Le prove sulla
macchina vuota non ci sono ancora: si portano col clone (o con `scp` dal PC, come per la
fase pre-format):

```bash
git clone https://github.com/neo1777/vps1777.git && cd vps1777
bash tools/prove-empiriche/lancia-tutte.sh --fase macchina-nuda
```

poi l'installazione manuale e il controllo di versione. `setup.sh` **non installa Docker**
(si ferma con «Docker non installato»): su una macchina vuota va messo prima, oppure si
installa con `deploy.sh` o con l'installer grafico, che lo fanno da sé.

```bash
./setup.sh
vps1777 version && vps1777 check   # atteso: tag == container (version), nessuna release più nuova (check)
```

## 2 · Le verifiche mirate — una per cura, con l'esito atteso

Il criterio di tutte: **rileggere lo stato dell'oggetto**, mai fidarsi dell'exit 0 del
comando che lo attiva (è il filo della release 0.43.0).

| # | Cura da provare | Comando | Atteso |
|---|---|---|---|
| 1 | fail2ban vivo su Debian 12 (jail sshd `backend=systemd`, #200) | `systemctl is-active fail2ban && sudo fail2ban-client status sshd` | `active` + jail con `Currently banned` leggibile — **non** «Have not found any log file» |
| 2 | unit abilitate secondo `VPS1777_FEATURES` (setup = deploy = engine) | `systemctl list-unit-files 'vps1777-*' --state=enabled` | `check-update.timer`, `update.path`, `secrets-check.timer`, `ingest.path` (+ `auto-update.timer` se feature attiva) |
| 3 | auto-update ripara (catena #101 #104 #125 #155) | `sudo systemctl start vps1777-auto-update.service && journalctl -u vps1777-auto-update -n 30` | exit 0 (o 75, lock occupato); nessun `Failed … sudo -n install`. ⚠️ Prova il percorso solo se c'è una release più nuova uscita da almeno 48 ore: altrimenti esce «già aggiornato» senza arrivare a `sudo`. Qui c'era `vps1777-check-update.service`, che fa solo il check (`NoNewPrivileges=true`, niente sudo) e non esercitava affatto l'auto-update (audit della doc, 27/09) |
| 4 | self-update CLI | `vps1777 check && vps1777 status` | canale coerente, nessun errore di copia della CLI |
| 5 | reboot-survival | `sudo reboot` → attendere → `docker compose ps` | tutti i container `Up`, ingress raggiungibile |
| 6 | connector claude.ai end-to-end | dal client: `list_databases` via MCP | risponde (dopo il re-ingest: i DB nuovi) |

### 2b · La terza fotografia, e il confronto che è il vero verdetto

```bash
bash tools/prove-empiriche/lancia-tutte.sh --fase post-install
```

Le tre fasi scrivono **tre file distinti** (`onboarding/prove-empiriche-<fase>.json`) —
per costruzione: con un file solo la seconda foto cancellerebbe la prima. Il verdetto del
collaudo non è «post-install è verde»: è il **confronto** — ciò che era rosso sul vivo
(pre-format) e che l'installazione pulita doveva curare, ora è verde? Le 9 prove sono
l'unico strato che tocca il sistema reale (docker, rete, systemd veri): in CI non possono
girare per costruzione, e queste tre date sono la risposta a «da quanto non le lanciamo?».
Un esempio del confronto che conta: una `pre-format` su una versione vecchia può avere
**rosse attese** (es. prova-8 su 0.40.x: le cure sulle unit sono entrate dopo) — sulla
vergine quelle stesse prove **devono** diventare verdi: è la misura che il format ha
comprato le cure, non un dettaglio.

## 2c · La domanda dell'utente: `tools/collaudo-da-fuori.sh`

Le verifiche qui sopra si fanno **sulla macchina**, e provano cose che dalla macchina si
vedono. Ne resta una che dalla macchina **non** si può vedere: *da Internet, adesso,
questa installazione risponde?* Il gateway risponde a `127.0.0.1:8080` anche col Funnel
caduto o il certificato non emesso — cioè proprio nei casi in cui l'utente non entra.

```bash
./tools/collaudo-da-fuori.sh https://<url-pubblico>     # DAL TUO PC, non dalla VPS
./tools/collaudo-da-fuori.sh --help
```

Quattro controlli, e **tre stati** invece di due:

| esito | significa |
|---|---|
| `0` | risponde da Internet, TLS valido, il pannello è quello di vps1777, la 8080 di fallback è richiusa |
| `1` | non risponde — e dice **quale** dei quattro è caduto, non «errore» |
| `2` | **non eseguibile qui**: manca l'URL, manca `curl`, o il bersaglio è locale. «Non ho potuto guardare» non ha lo stesso colore di «non funziona» |

⚪ Alcuni controlli sanno dichiararsi **non applicabili** invece di dare un verde comodo:
se il servizio non risponde, «la 8080 è chiusa» non ha soggetto; se il bersaglio **è** la
8080, quella domanda la si sta facendo a se stessa; se il bersaglio è `127.0.0.1`, questa
sonda misura una promessa — *un URL HTTPS pubblico* — che in locale non è in gioco (per la
prova locale vale [PRIMI-15-MINUTI.md](PRIMI-15-MINUTI.md)).

🔑 **Perché è in `tools/` e perché lo stampano gli installer.** Fino al 07/09/2026 questo
script viveva in una cartella di lavoro **fuori dal repo**: sano, collaudato nei quattro
stati, e mai lanciato da nessuno — `git ls-files` non lo conteneva, nessun documento lo
nominava, la CI non poteva vederlo. *Uno strumento fuori dal perimetro dell'oggetto che
misura non viene agganciato: non c'è il posto da cui lanciarlo.* Ora `setup.sh` e
`deploy.sh` lo stampano come **ultima riga**, con l'URL dentro: la fine di
un'installazione è il solo istante in cui qualcuno ha in mano l'URL e la voglia di sapere
se ha funzionato.

## 3 · Re-ingest e quadratura dell'archivio

Upload da `/admin/archive` ([ARCHIVE.md](ARCHIVE.md)) annotando **il numero che l'upload
stampa** per ogni fonte, poi:

```bash
python3 tools/collaudo-quadratura.py <db> --sorgente N [--ingest-n N]
```

- La quadratura conta **messaggi E caratteri** (un ingest che leggesse solo `text`
  quadrerebbe sui messaggi e perderebbe il 63% dei caratteri senza dirlo).
- I numeri di riferimento noti valgono per l'export dell'08/07: **su un export nuovo si
  rimisura sull'export vero**, non si riusano i vecchi.

**Canary del tokenizer** — i DB ricostruiti da questo ingest nascono con
`tokenchars '+#'` (`archive_indexer.py`), quindi:

```
check_term("C++")   →  collapsed: false     (sui DB vecchi era true)
```

## 3b · Il ritorno — tre strade che si provano come l'andata

Fino al 06/12/2026 questo runbook provava come si arriva (installare, aggiornare, ripristinare
sullo stesso albero) e mai come si torna. Quel giorno, alla prima prova su una macchina vera,
`vps1777 rollback --with-data` è risultato rotto da dodici giorni con tutte le prove verdi.
Ogni strada che il prodotto offre per tornare va percorsa, con un dato-marcatore che dica se i
dati sono quelli giusti.

1. **Ritorno alla versione di prima, coi dati.** A backup armato: scrivi un marcatore
   (`docker exec vps1777-gateway-1 sh -c 'echo prima > /var/lib/gateway/MARCATORE.txt'`),
   `vps1777 update`, scrivi un secondo marcatore, poi `vps1777 rollback --with-data --yes`.
   Atteso: exit 0, sei servizi sani alla versione di prima, il primo marcatore c'è e il secondo
   no, `vps1777 status` con corrente e precedente scambiate.
2. **Ripristino dopo un disastro, su un albero NUOVO.** Metti da parte i backup dei due livelli
   e la chiave privata, smonta tutto (punto 3), poi segui «Disaster recovery» di
   [BACKUP-RESTORE.md](BACKUP-RESTORE.md) **alla lettera** in una cartella nuova. Atteso: i
   marcatori ci sono, il login funziona con la password di prima, `onboarding/` è tua e il
   gateway ci scrive (`docker exec vps1777-gateway-1 touch /var/lib/onboarding/prova`). Poi
   annota che cosa NON è tornato (CLI, unit, chiave pubblica): è l'elenco della guida, e se
   differisce la guida va corretta.
3. **Disinstallazione, e il conto di ciò che resta.** Segui «Disinstallazione» di
   [INSTALL.md](INSTALL.md) per intero, poi, prima di cancellare la cartella del repo:
   `bash tools/collaudo-resti.sh`. Atteso: exit 0. Se esce 1 dice che cosa resta e come si
   toglie: o la guida non lo nomina (va corretta) o un passo è stato saltato. Un resto di un
   tipo che lo script non conosce si trova con
   `sudo find / -xdev -iname '*vps1777*' -not -path '/var/lib/docker/*' -not -path '/var/lib/containerd/*'`,
   e va aggiunto allo script.

## 4 · Dopo il collaudo

1. **Campione cieco del voice-tagging** (50 messaggi classificati a mano) — ora, non
   prima: l'archivio su cui si tara è quello appena ricaricato.
2. Dichiarare l'esito del collaudo dove il lavoro è tracciato, con data e numeri.

## Se qualcosa non torna

[TROUBLESHOOTING.md](TROUBLESHOOTING.md) — e per i fallimenti delle unit di update il
journal è la fonte: `journalctl -u vps1777-auto-update -n 50`.

---

## Esito del primo collaudo (22-27/08/2026) — COMPLETO, con numeri

**La macchina**: VPS formattata due volte (Debian 13 + volumi LUKS provato e
scartato per instabilità → Debian 12, dischi in chiaro: decisione H56, rischio
accettato dall'owner il 23/08). Installazione con l'**installer grafico** dallo
zip di `main`, STEP 8/8 compreso il reboot test: v0.43.1 → poi **0.43.2 e
0.43.3 via canale update** (backup age + firma cosign a ogni salto).

**Le sei verifiche mirate: 6/6 verdi.** fail2ban attivo col backend journal
(643 ban reali al 27/08) · 4 unit enabled coi timer schedulati · canale update
esercitato due volte sul vivo · CLI coerente (corrente == latest) · reboot
survival (STEP 8) · connector claude.ai end-to-end col bottone vero.

**Le tre fotografie**: pre-format 5✅·1🔴·3⚪ (22/08, v0.40.x) · macchina-nuda
0/0/9 (23/08, primo format; il secondo format non ha la sua foto — dichiarato) ·
**post-install 7✅·0🔴·2⚪** (27/08, v0.43.2). Il confronto che è il verdetto:
la **prova-8 rossa sul vivo è verde sulla vergine**. La **prova-9** (fail-closed
+ rollback, col consenso dell'owner e il servizio giù per la durata del
rollback) è passata **alla prima esecuzione della sua storia**: gate sabotato →
rifiuto → rollback → versione di prima, 5 container su. La prova-6 resta
parziale by design (§③: aspetta la misura del dump su un backup reale).

**L'archivio**: profilo NotebookLM ripristinato da `/admin/nlm`; 10 DB
ricaricati (1 upload dal pannello + 9 tar-over-ssh, procedura del backup) e
**quadratura 10/10 per sha256** contro il MANIFEST del 22/08 — 365.763
messaggi · 936.749.829 caratteri, identici al byte. I DB drop-in conservano il
tokenizer vecchio (canary `check_term("C++") → collapsed: true`): il re-ingest
fresco, quando si farà, va su nomi diversi.

**Il raccolto — otto difetti veri trovati e curati DAL collaudo stesso**, tutti
mai visti prima perché i rami che li contenevano non erano mai stati attraversati
da un azzeramento vero: #208 (secret in una via su tre) · #209 (installer e
porta occupata) · `H69` (consent OAuth muta su Chrome, `form-action`) · `H70`
(la card update oscurata dal refresh fallito) · #214 (chiave age assente
dall'installer grafico) · prova-8 (falso rosso sulle unit template) · prova-9
(path di state.json sbagliato dalla nascita) · #218 (tabella archive che sfonda
il riquadro). Più gli intoppi d'ambiente documentati (cache DNS negativa,
connector doppiamente morti, recipient age da rimettere: #213).

**Il registro a fine collaudo**: 70 voci — 59 chiuse, 9 parziali, 2 accettate,
0 aperte. `H50` e `H54` chiuse con misure in produzione; `H56` accettata con
decisione datata.

**Fase 4 — il campione cieco del voice-tagging: FATTO (27/08/2026, sera).**
46 messaggi `speaker=human` (25 random + 21 stratificati sulle classi rare),
giudice l'owner in cieco, interattivo. Prerequisito scoperto strada facendo: i
DB drop-in erano di luglio, PRIMA del voice-tagging — `migrate_v2_to_v3` sui 10
DB (365.763 messaggi classificati, il grande in 118s). L'esito, che è la
ragione per cui il campione esisteva:
- **`own` regge: 17/20** — ed è il 93% dell'archivio: l'accuratezza pesata
  reale è alta;
- **`character` è rotta: 0/5 (+3 dubbi), a confidenza 0.85** — frasi normali
  dell'owner classificate «personaggio»: regola sistematicamente troppo larga;
- **`pasted_ai` non è MAI emessa** (0 su tutto l'archivio human) mentre il
  giudice l'ha usata 8 volte: il testo-AI incollato finisce in
  `pasted_transcript`/`mixed`/`own` — la distinzione che più serviva manca;
- `mixed` ↔ `pasted_transcript` si confondono fra loro (1/5 e 2/7): meno grave,
  l'informazione «c'è dell'incollato» resta giusta.
- accordo globale sui 37 giudizi confidenti: 20/37 (54%) — il numero grezzo è
  basso APPOSTA: il campione sovracampiona le classi dove l'euristica rischia.

**Il golden-set che la Fase 2 aspettava ora esiste**: 46 voci (uuid +
etichetta macchina + etichetta owner + dubbi dichiarati), SENZA testi — i
contenuti restano nei DB privati. Depositato in `data/` del volume archive
sulla macchina e nel backup locale (`golden-voice-2026-08-27.json`).

**La taratura sul gold: FATTA (27/08/2026, sera stessa).** Accordo sui 37
confidenti da 20/37 a **30/37**, falsi cari (own→pasted/character) da 4 a
**0**. Le due cure, entrambe dettate dalla misura e non dall'opinione:
- `character` ora vuole DUE segnali — il project GDR **e** la recitazione nel
  testo (azione fra asterischi singoli): il nome del progetto dice il dominio,
  non che quel messaggio è recitato. own passa a 21/21.
- `pasted_ai` ha imparato l'italiano: tick di automazione (`[… TICK …]`) e
  prompt-template («Sei un…», «Ruolo:», heading+elenchi+grassetti — anche con
  le newline collassate in doppi spazi, come fa uno degli ingest). 6/7 sui
  casi veri del gold; il settimo è un testo emotivo senza segnali formali,
  falso negativo accettabile per principio.
- `mixed` ↔ `pasted_transcript` restano com'erano: fuori dall'ordine di
  taratura, e ogni ritocco lì sposta equilibri misurati.

Il gold è ora il **test di accettazione**: `tools/tests/test_voice_golden.py`
(skippa dove gold e DB non ci sono — in CI — e si arma con
`VPS1777_GOLDEN_VOICE` + `VPS1777_GOLDEN_DB_DIR`). Impatto misurato a secco
su due DB reali: 432 righe su 13.797 e 1.339 su 61.100 cambiano classe, in
massima parte i CRON TICK ripetuti (1.201) e i prompt-template di ruolo —
campionati a mano, nessuna voce spontanea fra loro. Il retag degli archivi
vivi arriva con la release che porta questa taratura in produzione.

**Resta**: il completamento della prova-6 §③.

---

## Esito del secondo collaudo (23/11/2026)

Referto: [`docs/collaudi/2026-11-23.yml`](collaudi/2026-11-23.yml). Macchina a ore di un fornitore
diverso da quello di produzione, **Debian 13** (produzione: Debian 12), via a riga di comando.

Che cosa ha visto per la prima volta:
- **la prova 9**: l'update col controllo di salute forzato a fallire è tornato indietro davvero;
- **un update ucciso con `kill -9`** dopo il punto di non ritorno: l'update successivo ha riportato
  la macchina alla versione di prima, coi dati dello snapshot;
- **il ciclo completo di perdita e ripristino** con volumi, segreti e configurazione cancellati:
  79 secondi dall'inizio del restore a servizio sano e dato ritrovato (con dati minimi).

Che cosa ha trovato, e che questo runbook ora chiede di guardare:
- **installare senza bot e poi aggiornare.** Chi lasciava vuoto il token di Telegram non poteva
  più aggiornare (curato nella 0.98.7). Al prossimo collaudo il primo update si fa *prima* di
  mettere il token.
- **sulla macchina si usa `vps1777`, non `docker compose` a mano.** Un `docker compose up` senza i
  file dell'ingresso toglie la porta pubblicata, e da fuori si vede un 502.
- **serve un update alle spalle** perché le prove 4, 5 e 9 siano misurabili: su una macchina appena
  installata escono «non eseguite», ed è giusto così.

**Resta**: l'installatore grafico su Debian 13, il bot in uso reale, NotebookLM, e la prova 9 sulla
VPS di riferimento.

## Esito delle prove del ritorno (06/12/2026) — parziali, senza referto

Non è stato un collaudo completo (niente ingresso pubblico, niente riavvio: per quelli vale il
referto del 23/11), quindi non ha un file in `docs/collaudi/`. Macchina a ore, **Debian 13**,
utente normale, via a riga di comando; prima un lettore esterno ha installato da zero seguendo
solo le guide, poi sulla stessa macchina si sono provate le strade del ritorno.

Che cosa ha visto per la prima volta:
- **l'installazione seguita da chi non sa niente**: riuscita come scritto (il wizard in 49
  secondi contro i 47 della guida), con quattro rilievi, tutti nella disinstallazione;
- **`rollback --with-data`**: rotto dalla 0.98.13. Curato nella 0.98.47 e riprovato sulla
  stessa macchina: 85 secondi, i dati tornano quelli dello snapshot;
- **il ripristino dopo un disastro su un albero nuovo**: dati e login tornano; `onboarding/`
  nasceva di root (curato nella 0.98.47); CLI, unit e chiave pubblica dei backup non tornano
  da soli (scritto nella guida);
- **la disinstallazione**, due volte, coi comandi nuovi: non resta niente;
- **Portainer dal tunnel SSH**: risponde; da fuori senza tunnel la connessione è rifiutata.

Che cosa ha trovato, e che questo runbook ora chiede di guardare: il punto 3b, per intero.
Non provato quel giorno: le cure della 0.98.47 alle cartelle di lavoro e al rollback «fatto a
metà» (solo dalle prove automatiche), e `tools/collaudo-resti.sh`, nato dopo.

## Esito delle prove del 12/12/2026 — la cura di `H113` e ciò che il 06/12 era rimasto fuori

Nemmeno questo è un collaudo completo con referto: sono prove mirate, sulla stessa macchina a
ore (**Debian 13**, 2 vCPU, 4 GB), prima a mano con la 0.98.48 e poi, ripulita la macchina, con
l'installatore `deploy.sh` preso dal ramo della cura.

Che cosa ha visto per la prima volta su una macchina vera:
- **`tools/tailscale-installa.sh`** con l'invocazione esatta degli installatori: chiave dei
  pacchetti con l'impronta registrata, repository con `signed-by`, Tailscale 1.106.5 installato;
  al secondo giro «c'è già» e non tocca niente, da root e da un utente con sudo; nessun file
  temporaneo lasciato;
- **`deploy.sh` intero** dal PC, ingresso Tailscale con una chiave monouso: Tailscale dal
  repository firmato, Funnel acceso e confermato dal PC, chiave azzerata nel `.env`, riavvio
  superato, `tools/collaudo-da-fuori.sh` 4 su 4;
- **`tools/collaudo-resti.sh`** dopo una disinstallazione fatta coi comandi della guida: esce 1
  con un resto lasciato apposta (i segnatempo dei timer) e 0 dopo la pulizia intera;
- **le cartelle di lavoro nel ripristino dopo un disastro** (clone nuovo portato alla versione
  del backup, due restore): «Cartelle di lavoro pronte», `onboarding/` dell'utente, il gateway ci
  scrive; i marcatori tornano nei volumi del gateway e dell'archivio;
- **`unit-installa`**: rimette CLI, unit e timer; rilanciato non riaccende ciò che era stato
  spento; da una seconda cartella si ferma dicendo a chi appartengono le unit;
- **il rollback «fatto a metà»** (0.98.48 → 0.98.47 con un `restore.sh` rotto apposta fra i file
  del ritorno): exit 2, sei servizi sani alla versione di prima, stato coerente, e la riga per
  rimettere i soli dati con «NON rilanciare»; eseguita quella riga con lo script buono, i dati
  tornano quelli dello snapshot.

Nello stesso giorno, dopo il rilascio della cura (0.98.49), con una **seconda macchina a ore**
uguale alla prima:
- **l'installatore grafico** dal PC, ingresso Tailscale con una chiave monouso: 4 minuti e 8
  secondi, Tailscale dal repository firmato, Funnel acceso, chiave azzerata nel `.env`, riavvio
  superato, `tools/collaudo-da-fuori.sh` 4 su 4;
- **il ripristino su una macchina diversa da quella del backup**: backup core e archivio fatti
  sulla prima, portati sulla seconda; clone alla versione del backup, due restore, avvio: sei
  servizi sani a 102 secondi dal clone, i marcatori nei volumi del gateway e dell'archivio,
  `unit-installa`, e un backup nuovo riuscito dopo aver rimesso la chiave pubblica. Verificato da
  dentro la macchina: Tailscale non sta nel backup, e il `PUBLIC_BASE` ripristinato indica ancora
  l'indirizzo della macchina di prima;
- **l'aggiornamento 0.98.48 → 0.98.49** sulla prima macchina, prima che sulla VPS di riferimento:
  due minuti, sei servizi sani, dati intatti, collaudo da fuori 4 su 4;
- **dal vivo, con un connettore vero**: la pagina di consenso, un connettore di sola lettura (uno
  strumento di scrittura viene rifiutato dal gateway), la revoca da `/admin/connettori`, il cambio
  della password admin con `tools/rotate-secret.sh` (la sessione aperta si chiude, la password di
  prima è rifiutata), `deploy.sh --apply` dopo un salvataggio dal pannello.

Che cosa hanno trovato queste prove, non ancora curato: dopo `deploy.sh` con ingresso Tailscale
il pannello dice del Funnel «non applicabile» fino al controllo del giorno dopo (curato dopo la
0.98.50: ora è un avviso, non un verde; con
l'installatore grafico no); `deploy.sh --apply` riavvia senza gli overlay opzionali e prende il
nome del nodo Tailscale dal PC invece che dal `.env` della VPS (curato dopo la 0.98.51: vedi il
CHANGELOG); la pagina di consenso mostra i
permessi di tutti i servizi anche quando il connettore punta a uno solo (curato dopo la 0.98.51:
vedi il CHANGELOG); nel pannello il gestore
delle password del browser compila due campi che non sono credenziali.

Non provato nemmeno oggi: dati veri (marcatori e archivio vuoto), Ubuntu e Raspbian per lo
strumento di Tailscale, l'installatore grafico lanciato da Windows.

## Esito del terzo collaudo (20/12/2026) — le quattro cure del 12/12, dal vivo

Referto: [`docs/collaudi/2026-12-20.yml`](collaudi/2026-12-20.yml). Macchina a ore, **Debian 13**,
2 vCPU, 4 GB; installata la 0.98.53, aggiornata a una prerelease (main più le quattro PR in
bozza), poi riportata indietro. Ingresso Tailscale acceso dopo l'installazione.

Che cosa ha visto per la prima volta su una macchina vera:
- **le reti separate dei servizi interni** (#782): l'update da una versione che non le aveva non
  si ferma; da dentro i contenitori, 18 prove su 18 come atteso (l'OCR, il bot, l'archivio e i
  notebook non risolvono nemmeno il nome degli altri servizi; il gateway li raggiunge tutti;
  archivio e OCR non escono verso Internet); un connettore collegato prima dell'update risponde
  ancora; il rollback rimette le reti com'erano;
- **il consenso per servizio** (#760): la pagina offre solo i permessi del servizio a cui punta
  il connettore e lo dice; il secondo connettore, a un altro servizio, non cade nel «niente da
  autorizzare»; claude.ai manda in `resource` l'indirizzo intero del connettore;
- **`deploy.sh --apply` dopo un salvataggio dal pannello** (#768): il nodo tiene il nome senza
  passarlo, gli overlay restano, la sonda della raggiungibilità si rifà subito.

Che cosa ha trovato: una prerelease usciva senza allegati (curato nella #787); il gestore delle
password del browser propone ancora di salvare la chiave scritta nel pannello (la #761 non
basta: va curata prima del merge); `deploy.sh` rilanciato su una macchina già installata
indica una password admin che sulla macchina non scrive; il file degli indirizzi dei connettori
resta con l'indirizzo di ripiego se l'ingresso arriva dopo. Al prossimo collaudo: ripetere il
pannello col browser e il suo gestore delle password, e rilanciare `deploy.sh` una seconda volta.

Non provato: due connettori collegati insieme (l'account usato ne tiene uno), dati veri, il bot,
NotebookLM, il ramo stable della pubblicazione delle release.
