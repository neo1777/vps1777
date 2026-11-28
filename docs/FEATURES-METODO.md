# Il metodo del non-dimenticare — perché e come funziona il ledger delle feature

> **A chi legge:** questo file spiega il *perché* e il *come* del ledger (`features.yaml`).
> Non è il ledger — è la sua ragione d'essere e la disciplina che lo tiene vero.
> Scritto dopo aver perso una feature vera (l'auto-update) per due settimane senza che nessuno se ne
> accorgesse. Non è teoria: ogni riga qui è un errore già pagato.

## Il problema, in una frase

**Una feature si perde quando ciò che è DICHIARATO diverge da ciò che è REALE, e nessuna macchina
cattura il divario.** Non si perde per cattiveria né per pigrizia: si perde perché la memoria umana
(e quella di una sessione LLM) muore, e il divario resta invisibile finché qualcuno non inciampa.

Il caso che ha fatto nascere tutto questo — **l'auto-update**:

1. Il 04/07 fu deciso di **declassare Watchtower** (l'auto-update d'allora) a «opt-in, non supportato».
   Decisione **giusta e documentata**.
2. Il rimpiazzo — un timer sicuro — doveva sostituirlo. **All'epoca non fu mai costruito**
   *(oggi sì: vedi «L'epilogo — il cerchio si è chiuso» in fondo).*
3. Nessun documento mentiva: Watchtower *era* opt-in, come scritto. Ma **l'auto-update, come
   capacità, era svanito** — caduto nel buco fra «Watchtower via» e «timer mai fatto».
4. Un reformat della VPS (~luglio) non ri-accese i profili opt-in. Nessuno se ne accorse per due settimane.

**Una decisione tracciata + un lavoro non tracciato = una feature che sparisce senza che un documento
menta.** È il buco più insidioso, perché non c'è nulla di *sbagliato* da trovare: c'è solo qualcosa
che *manca*, e ciò che manca non grida.

## La regola di cattura — il cuore

> **Il ledger è la DEFINIZIONE-DI-FATTO di una decisione sulle feature.**
> *«Abbiamo declassato X»* non è vero finché il ledger non ha:
> `X · status: deferred · decisione: <perché + data> · follow_up: <cosa la sostituisce>`
> (i nomi dei campi sono quelli di `features.yaml`; `deferred` = rinviata).
> **Una decisione senza la sua voce non è presa: è chiacchiera.**

Dal 28/11/2026 la regola vale anche per il declassamento da cui tutto è nato: una voce `opt-in`
o `removed` deve dire **`al_posto_suo`**, cioè che cosa copre quel bisogno per chi non la attiva
(oppure «niente: è un di più», detto in chiaro). Senza, la CI è rossa. Fino a quel giorno a una
voce `opt-in` bastava la `decisione`: il declassamento di Watchtower, rifatto con quelle regole,
avrebbe dato verde.

**Due limiti, detti in chiaro.** `al_posto_suo` è testo libero: la macchina obbliga a scriverlo
e ferma un segnaposto (troppo corto, una parola sola, o le stesse due lettere ripetute), ma se la
frase sia vera lo guarda chi rilegge la PR: «da fare più avanti» passa. E il ledger guarda
il **repo**, non la macchina: una funzione che il repo dichiara e che una VPS ha perso (un
profilo non riacceso dopo una reinstallazione, com'è successo a luglio) da qui non si vede. Sulla
macchina la difesa è un'altra: lo stato delle funzioni opzionali sta scritto in `.env`
(`VPS1777_FEATURES`) e install, update e rollback lo riproducono; il controllo giornaliero
sorveglia ciò che conta di più (raggiungibilità, backup, disco) e avvisa su Telegram. Non c'è
un presidio generale «dichiarata ma non accesa su questa macchina».

Non è una regola nuova — è un pattern già validato altrove, voltato sulle feature:

- **Come un registro degli aperti**: una cosa aperta *non esiste* finché non è appesa. Il ledger:
  una decisione-su-feature non esiste finché non è scritta.
- **Come «"fatto" si dice con l'output della verifica»**: *«declassato»* si dice con la voce **e** il
  follow-up, non a parole.

Riscritto sotto questa regola, l'auto-update non si sarebbe perso: il 04/07 la voce sarebbe stata
`Watchtower · deferred · follow_up: {systemd_unit: vps1777-auto-update.timer}`. Senza follow_up la
CI è rossa (è la regola di cattura); con il follow_up la CI resta verde ma lo sorveglia, e il giorno
in cui il timer esiste lo segnala con `[PROMUOVI]` (vedi sotto). La voce aperta sarebbe rimasta
visibile nel ledger a ogni lettura, invece di sparire.

## L'enforcement — perché la regola regge (non è solo buona volontà)

Una regola che dipende dal ricordarsela muore col cambio di sessione o di LLM. Perciò **una macchina
la fa rispettare** — è il verificatore (`verify-features.py`, in CI, non un processo in produzione).
Il verificatore è **bidirezionale**:

| verso | cosa cattura |
|---|---|
| **ledger → realtà** | ogni feature `active-default` o `opt-in` deve avere il suo `verify` che passa. Feature dichiarata ma **sparita** → CI rossa. *Cattura la PERDITA.* |
| **realtà → ledger** | ogni tool MCP, unit systemd, profilo compose e comando della CLI **reale** deve avere una voce (gli endpoint HTTP no: il verificatore non li enumera). Feature reale **non dichiarata** → CI rossa. Gli script di `tools/` (`*.sh`, `*.py`, `prove-empiriche/*.sh`) sono enumerati anche loro, ma la categoria è in semina fino al 31/01/2027: fino a quel giorno se mancano dal ledger vengono segnalati, dal giorno dopo sono fallimenti. *Cattura ciò che poi si DIMENTICA.* |

Una feature **non può sparire in silenzio** (il suo verify fallirebbe) **né entrare senza traccia**
(il check inverso la pretende nel ledger). Servono entrambi i versi: uno solo lascia metà del buco.

Il verificatore esce 0 (quadra), 1 (ledger e realtà divergono) o 2 (non ha potuto misurare: ledger
illeggibile, che non è una mappa, senza voci, o PyYAML assente): un 2 non è un verde. `--oggi
AAAA-MM-GG` fa leggere scadenze e semine a una data scelta.

## I due tipi di follow-up — o il verificatore diventa rumore

Un follow-up dev'essere una **condizione**, non prosa — o la CI non sa quando la cosa è fatta. Ce ne sono due specie, e vanno trattate all'opposto:

1. **Verificabile** — es. *«esiste `systemd/vps1777-auto-update.timer`»*. La CI lo controlla da sé
   a ogni giro: finché è falso la deferred resta aperta (non fatale); quando diventa vero il
   verificatore la segnala con `[PROMUOVI]`, e una persona la passa ad `active-default` — lo status
   non cambia da solo. (L'auto-update era di questa specie: la CI avrebbe controllato «esiste il
   timer?» a ogni giro.) Dal 27/09/2026 una condizione verificabile porta anche la sua data di
   riserva, `follow_up.rivedi_dopo` (condizione O data): senza, la CI è rossa; passata la data, il
   verificatore la rimette davanti con `[RIVEDI]`.
2. **A giudizio umano** — es. *«quando il ritmo dei rilasci sarà regolare»* (H24 fino al 27/09;
   oggi è un rischio accettato con una data, `rivedi_dopo: 2026-12-27`). La CI **non può
   deciderlo**, quindi non lo chiude — ma **lo sorveglia**: passata la sua `rivedi_dopo` lo rimette
   davanti con una riga `[RIVEDI] <id>: rinvio-a-giudizio scaduto il <data>`. Non grida (non è un
   bug), ma **non sparisce**. Per questo la data è obbligatoria: un `follow_up.manuale` senza
   `rivedi_dopo` è rosso (dal 28/11/2026; prima dava verde, e non tornava più davanti a nessuno).

Un rinvio dice anche **che cosa** lo chiude, non solo quando torna: una condizione (`verify`) o un
giudizio scritto in una frase (`manuale.cosa`). Un `deferred` con la sola data, o un `manuale` con
`cosa` vuoto, è rosso: alla scadenza tornerebbe davanti a qualcuno senza dirgli che cosa guardare.
Una data **passata** invece non è un rosso, ed è voluto: è il caso normale del promemoria. Il
giorno dopo la scadenza la voce esce come `[RIVEDI]`; se fosse un rosso, ogni scadenza fermerebbe
la CI di chiunque stia lavorando ad altro.

Un `follow_up` scritto male (un testo al posto della mappa, una condizione scritta come frase,
una data che non è `AAAA-MM-GG`) è un rosso che dice che cosa correggere, non un errore del
verificatore. E ogni `deferred` ha una data in cui torna davanti a qualcuno, non oltre un anno:
un rinvio senza data, o con una data lontanissima, è rosso.

> **Perché la distinzione salva il sistema:** senza, o i follow-up-a-giudizio tengono la CI rossa
> per sempre (rumore → si ignora → il verificatore muore), o i verificabili restano prosa e nessuno
> sa quando sono fatti. La distinzione tiene il verificatore *utile*, e uno strumento utile è uno
> strumento che non viene ignorato.

## `rivedi_dopo` — la freschezza applicata ai rinvii

Un rinvio-a-giudizio senza scadenza è un fatto stale che nessuno ri-guarda. Perciò ogni rinviata-a-
giudizio porta la **sua** `rivedi_dopo`, stimata *quando* fu rinviata — non un timer globale uguale
per tutte. Chi rinvia sa quanto lontano sta rinviando meglio di un «N giorni» generico; **una stima
grezza vale più di nessuna**. La CI non chiede «rivedi tutte ogni N giorni», chiede «questa doveva
essere rivista entro *il suo* X, e siamo oltre».

## Il confine architetturale (non violarlo)

- Il ledger è **parte del prodotto vps1777** — protegge le feature *di* vps1777. Vive **nel repo**
  (`features.yaml` è il ledger, `docs/FEATURES-METODO.md` è questo metodo); il verificatore gira
  **in CI** (o sulla VPS).
- **Non è un servizio in esecuzione**, e **non gira sul PC di chi installa vps1777** — lì gira solo
  l'installer, temporaneo. Il ledger è **documentazione + un check**, nient'altro.

## L'epilogo — il cerchio si è chiuso (e ora una macchina lo sorveglia)

Questo doc è nato da una perdita. Oggi quella perdita è **chiusa e sorvegliata** — ed è la prova
migliore che il metodo tiene, non una postilla di comodo:

- Il **rimpiazzo sicuro esiste**: `systemd/vps1777-auto-update.timer` + `.service` lanciano
  `vps1777 update --yes` (backup + firma + migrazioni + health-gate + rollback; dalla 0.58.0
  con `--eta-minima 48`, la quarantena: installa solo una release uscita da 48 ore) — tutto ciò che
  Watchtower bypassava. Rilasciato in **v0.38.0**.
- **È nel ledger, non a voce**: `update.auto-timer · status: active-default · since 0.38.0`,
  dichiarato *«il RIMPIAZZO sicuro di Watchtower»*. Il vecchio meccanismo non è cancellato ma
  **tenuto visibile col suo divieto**: `ops.autoupdate · opt-in legacy NON supportato`, così
  l'avvertimento «non riaccenderlo» viaggia col profilo invece di sparire. *(Così fino alla
  0.66.0. Nella **0.67.0** Watchtower è stato tolto davvero, con le due mosse insieme che la
  voce stessa chiedeva — file cancellato **e** `status: removed` — perché l'immagine è
  archiviata a monte. Da lì, se il profilo `ops.autoupdate` ricomparisse in un compose, la
  CI sarebbe rossa per `[STATO≠REALTÀ]`: il divieto è passato da una scritta a un controllo.)*
- **Il verificatore ora sorveglia entrambe**: se domani il timer sparisse dal repo la CI
  diventerebbe rossa (ledger→realtà); se Watchtower rientrasse senza voce la CI lo pretenderebbe
  nel ledger (realtà→ledger). Il buco da cui questo doc è nato **non può più riaprirsi in silenzio.**

Il buco durò due settimane perché nessuna macchina guardava. Ora una macchina guarda. E questa sezione è
essa stessa un pezzo del metodo: **un doc che descrive un problema risolto deve dire che è risolto**,
o invecchia in una bugia — la stessa freschezza (separa *origine* da *impatto*) che il ledger impone
alle feature, applicata al doc che lo spiega.

## In una riga, per un LLM che arriva domani senza memoria di tutto questo

**Non devi *ricordare* le feature di vps1777: lancia il verificatore e le *scopri* — e scopri se la
realtà combacia col dichiarato.** Il ledger è la memoria che sopravvive a te.
