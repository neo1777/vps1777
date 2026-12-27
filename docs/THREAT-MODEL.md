---
avversario: A2
versione: 0.98.55
commit: 741bf34
superfici: [esposizione, segreti.runtime, dati.personali, llm.contenuto-non-fidato, aggiorna.se.stesso, distribuisce, container, host, ci, repo.pubblico, auth.propria, crittografia.propria, http.in, linguaggio.query, llm, mcp.server, processi, registro.rilievi, sql]
scritto_da: "la sessione Claude che scrive il codice di vps1777"
riletto_da: "la sessione Claude che cura lo standard 1777, diversa da quella che scrive il codice"
riletto_il: 2026-12-20
riletto_impronta: 7f86a0a8633a4839
---

# Il modello delle minacce di vps1777

Questo documento dice **da chi** vps1777 si difende, **che cosa** difende e **che cosa no**. È
corto apposta: le difese una per una, con le prove, stanno in [SECURITY.md](../SECURITY.md), e
i rilievi con la loro storia nel registro [`security/findings.yml`](../security/findings.yml),
che la CI tiene allineato al codice. Qui c'è la cornice che serve per leggerli.

La testata qui sopra la leggono dei programmi: `avversario` è uno dei quattro valori della scala
qui sotto, `versione` e `commit` dicono su quale codice è stato scritto, `superfici` le parti del
prodotto che il modello copre (le stesse della dichiarazione [`applicabilita.yml`](../applicabilita.yml)),
`riletto_da` e `riletto_il` chi l'ha riletto, diverso da chi l'ha scritto, e quando.
Se il codice cambia una di queste cose, il documento va riletto.

## Che cosa difendiamo

- **L'archivio delle conversazioni** del proprietario (claude.ai, Claude Code, Telegram, vocali):
  è il dato più personale che il prodotto tiene. Vive nel volume `archive-data`, sulla VPS.
- **L'accesso ai notebook**: la sessione Google che nb1777 usa per parlare con NotebookLM. Chi la
  prende parla con NotebookLM a nome del proprietario.
- **I segreti dell'installazione**: il segreto del gateway (sta nell'indirizzo dei connettori),
  la chiave che firma i gettoni OAuth, la password del pannello, il token del bot.
- **La macchina**: chi entra nel gateway non deve arrivare all'host, né ai segreti che il gateway non
  monta. Gli altri servizi invece li raggiunge per costruzione, perché è lui a instradare (`H25`, `H117`).
- **Il canale di aggiornamento**: la macchina installa da sola le versioni nuove, quindi ciò che
  installa deve essere ciò che è stato rilasciato da qui.

## Da chi ci difendiamo

La scala ha quattro valori. **A0**: nessun avversario, solo il caso e l'errore, compreso quello di
chi usa il software. **A1**: il curioso o l'opportunista, che prova ciò che trova aperto. **A2**:
il criminale motivato, o chi sta dentro, che sceglie questo bersaglio e ci mette tempo.
**A3**: l'avversario mirato con le risorse di uno Stato.

vps1777 dichiara **A2**. Il gateway è su Internet, parla OAuth con client esterni, custodisce un
archivio personale e il codice è pubblico: chi vuole leggerlo per cercare un punto debole può
farlo. Non dichiariamo A3: contro un avversario con le risorse di uno Stato un prodotto da solo
non basta (serve la parte operativa: chi ospita la macchina, come si accede, che cosa si tiene),
e scriverlo servirebbe solo a promettere troppo.

## Dove si entra

In ordine di esposizione:

1. **Il gateway**, l'unico servizio raggiungibile da Internet (porta 443 attraverso il tunnel o il
   proxy scelto all'installazione). Davanti ha il segreto nell'indirizzo; dietro, OAuth 2.1 con
   PKCE per i connettori e il pannello del proprietario con password, CSRF e blocco dei tentativi.
2. **La pagina di consenso.** La registrazione dei client è aperta (claude.ai ne registra uno a
   ogni connettore), quindi è il consenso del proprietario a decidere chi entra, con quale
   servizio e con quale permesso (lettura, domande, scrittura).
3. **I link firmati dei notebook**, `/scarica/<nome>` e `/carica/<gettone>`: raggiungibili da
   Internet senza OAuth, con un gettone al posto del login. Li difendono il gettone stesso (firmato
   con una chiave che il gateway non conosce, o casuale e monouso), la scadenza (30 e 15 minuti),
   un freno per indirizzo e una riga nell'audit per ogni uso. Chi ha il link, finché vale, ha quel
   file o quel caricamento: è un allegato, non una pagina.
4. **La Mini App di Telegram**, che non passa da OAuth: verifica la firma di Telegram e accetta
   solo il proprietario.
5. **Il pannello del primo avvio**, sul loopback della macchina salvo scelte esplicite di chi
   installa, descritte in [SECURITY.md](../SECURITY.md) («Security model»).
6. **Il canale di aggiornamento**: release firmate, verificate prima di installare, con un canale
   firmato che scade perché una release vecchia non si possa far passare per l'ultima.
7. **Ciò che arriva da fuori senza passare dal gateway**: le dipendenze e le immagini che si
   scaricano quando si costruisce o si installa, e i contenuti che archivio e notebook consegnano
   a un agente (vedi sotto, «Cosa NON proteggiamo»).

## Le difese principali

Il dettaglio sta in [SECURITY.md](../SECURITY.md); qui la forma.

- **Un solo servizio esposto.** Gli altri stanno ciascuno su una rete interna sua, condivisa col
  solo gateway e senza porte pubblicate; nb1777 e il bot hanno anche un'uscita propria verso
  Internet, da cui si esce ma non si entra.
- **Il gateway contenuto.** Non vede il socket Docker né il filesystem dell'host (salvo la cartella
  delle richieste verso la CLI, che le rivalida), e vede solo i segreti che gli servono.
- **Un connettore, un servizio, un permesso.** Scelti dal proprietario sulla pagina di consenso,
  ricontrollati a ogni chiamata e a ogni pezzo di una risposta in streaming; un connettore limitato
  passa solo per elenchi chiusi di metodi e strumenti. La revoca vale dalla richiesta successiva.
- **Contenitori senza privilegi**: utente non root, nessuna capability, file system in sola
  lettura. Le eccezioni stanno negli overlay e sono dichiarate in
  [ARCHITECTURE.md](ARCHITECTURE.md), «Baseline»: il contenitore dei backup, Caddy (root con una o
  due capability, se si sceglie quell'ingresso) e Portainer (socket Docker, profilo opzionale sul
  loopback).
- **Segreti fuori dai registri**: un filtro li toglie dai registri del gateway e il registro di
  audit riceve la forma di ciò che arriva, non il testo.
- **Aggiornamenti verificati**: firma delle release, aggiornamento che torna da solo alla versione
  di prima se la nuova non si avvia.
- **Backup cifrati con la sola chiave pubblica**: la chiave privata non serve sulla macchina e il
  prodotto non ce la mette; si genera e si conserva sul computer di chi installa.

## Le superfici, una per una

La testata ne elenca diciannove. Le prime dieci sono il quadro di tutto il prodotto, e le sezioni
qui sopra e qui sotto le trattano; queste nove sono dei singoli componenti, come le dichiara
[`applicabilita.yml`](../applicabilita.yml). Per ognuna: dove sta, che cosa la difende, che cosa
resta fuori. Scritte il 20/12/2026 sul codice di main, con i fatti presi dal codice e non dai
documenti. Guardano i servizi; dove la dichiarazione nomina anche gli strumenti del repo,
l'installatore o i plugin, la voce lo dice: quelle parti non sono ancora state guardate con
questo modello (sotto, «Non ancora analizzato»).

- **Autenticazione nostra** (`auth.propria`, gateway). OAuth 2.1 lo implementa il gateway: solo
  PKCE con S256, indirizzo di ritorno identico a quello registrato, codice monouso che vale 5
  minuti, gettoni di accesso di 15 minuti, rinnovi di 30 giorni che cambiano a ogni uso (riusarne
  uno vecchio revoca tutta la catena). Il pannello: password conservata con bcrypt, un gettone
  CSRF in ogni modulo, un blocco per indirizzo (per rete /64 con IPv6), sessione di 8 ore che cade se la
  password cambia. La Mini App: la firma di Telegram, valida 12 ore. **Resta fuori:** un gettone
  di accesso rubato vale fino alla sua scadenza, a meno di revocare tutto il connettore (non c'è
  la revoca del singolo gettone); il blocco del pannello sta in memoria, e un riavvio lo azzera.
- **Crittografia nostra** (`crittografia.propria`, gateway e nb1777). Non inventiamo primitive:
  HMAC-SHA256 e SHA-256 della libreria standard, JWT con PyJWT e un algoritmo solo (HS256, chiave
  di almeno 32 byte), bcrypt per la password, age per i backup. Nostra è la composizione: i
  gettoni di conferma delle cancellazioni e dei link firmati di nb1777 (HMAC troncato a 128 bit,
  con una chiave che nasce col processo, quindi un riavvio li invalida) e i confronti in tempo
  costante, sui byte (`H116`). Dichiarata anche per gli strumenti del repo e l'installatore.
  **Resta fuori:** la cifratura dei dati a riposo, che non c'è, e
  la crittografia post-quantum (sotto, «Cosa NON proteggiamo»).
- **HTTP in ingresso** (`http.in`, gateway, archivio, nb1777, OCR). Solo il gateway è
  pubblicato. Gli altri ascoltano sulla rete interna dei contenitori e **non controllano chi li
  chiama**: si fidano della rete. Il proxy del gateway non inoltra mai un percorso `/internal/*`;
  il gateway ne inoltra tre a nb1777 per il bot, ognuna con la sua destinazione fissa. Dalla 0.98.54 ogni servizio interno sta su una rete
  sua, condivisa col solo gateway (l'OCR anche con `ingest`): un contenitore compromesso non
  raggiunge più gli altri servizi. **Resta fuori, ed è la voce `H117` del registro (parziale):**
  il confine è solo la rete. Un overlay o un plugin che rimettesse un servizio sulla rete di un
  altro riaprirebbe il varco, e lo prenderebbe solo la prova delle reti. La seconda difesa scelta
  è un segreto per destinazione, che il servizio chiamato verifica e che l'aggiornamento crea se
  manca. Dichiarata anche per l'installatore e per lo strumento delle schermate, solo su
  127.0.0.1 (sotto, «Non ancora analizzato»).
- **Linguaggio di query** (`linguaggio.query`, archivio). La ricerca passa la query di un agente
  al motore di ricerca testuale di SQLite (FTS5), anche nella sua sintassi completa, sempre come
  parametro legato: non diventa mai SQL. Al più 2.000 caratteri e 200 risultati, archivi aperti
  in sola lettura; le ricerche su più archivi hanno un tetto di tempo (40 secondi, 30 per quella
  ibrida). La ricerca semplice, `search`, non ha un tetto suo: è sotto, «Non ancora analizzato».
- **Modelli linguistici** (`llm`, archivio e nb1777). L'archivio non chiama modelli: calcola in
  locale i vettori della ricerca per senso. nb1777 manda le domande a NotebookLM, cioè a Google.
  **Resta fuori:** ciò che si chiede ai notebook e le risposte passano da Google, e il testo che
  torna è contenuto non fidato (sotto).
- **Server MCP** (`mcp.server`, archivio e nb1777). Che cosa passa lo decide il gateway: tre
  livelli (lettura, domande, scrittura), ognuno un elenco chiuso di strumenti; uno strumento che
  il gateway non conosce conta come scrittura; dei metodi del protocollo passano solo quelli che
  leggono. Dichiarata anche per gli strumenti del repo e i plugin. **Resta fuori:** al livello scrittura passa tutto, comprese le cancellazioni nei
  notebook (che chiedono un gettone di conferma, ma un agente ingannato può chiederlo e usarlo).
- **Processi** (`processi`, nb1777 e OCR). nb1777 lancia la riga di comando di NotebookLM, l'OCR
  lancia tesseract: sempre con una lista di argomenti e mai attraverso una shell, con i valori
  scelti da chi chiama dopo `--`, e con un tempo massimo (al più 15 minuti per nb1777, 2 per
  l'OCR). Il gateway non lancia processi; la dichiarazione lo nomina perché una sua prova ne
  lancia uno. Dichiarata anche per gli strumenti del repo e l'installatore. **Resta fuori:** i difetti dei due programmi lanciati,
  che non sono nostri.
- **Registro dei rilievi** (`registro.rilievi`). Ogni difetto trovato ha una voce in
  [`security/findings.yml`](../security/findings.yml), con gravità, evidenza nel codice e prova;
  la CI fallisce se l'evidenza di una voce chiusa sparisce o se un numero dei documenti non
  torna. **Resta fuori:** il registro prova che la cura c'è ancora, non che sia giusta; e conta
  solo ciò che abbiamo trovato.
- **SQL** (`sql`, gateway e archivio). I valori sono sempre parametri legati. I nomi di tabelle e
  colonne composti nel codice vengono da elenchi scritti nel codice; il nome di un archivio scelto
  da chi chiama si cerca nell'elenco degli archivi, non diventa un percorso. Dichiarata anche per
  gli strumenti del repo. **Resta fuori:**
  niente che sappiamo; la prossima rilettura del codice lo rimette alla prova.

## Cosa NON proteggiamo

Questa sezione è la più importante da leggere prima di installare. Ogni voce ha il suo dettaglio
in [SECURITY.md](../SECURITY.md), nelle sezioni indicate.

- **Chi controlla la macchina.** Chi ha root sulla VPS, o il fornitore che la ospita, legge tutto:
  il disco e il volume dell'archivio non sono cifrati a riposo, e i segreti stanno in chiaro sul
  disco, protetti dai permessi («Dati a riposo»).
- **Un avversario A3.** Vedi sopra.
- **I contenuti che i servizi consegnano a un agente.** Archivio e notebook restituiscono testo
  scritto da altri (conversazioni, fonti, pagine): se quel testo contiene istruzioni rivolte a un
  modello, vps1777 non le riconosce né le toglie. Difendersi è compito del client che usa il
  connettore e di chi sceglie il permesso: un connettore di sola lettura limita che cosa un agente
  ingannato può fare attraverso il gateway, non che cosa legge.
- **Il transito, con l'ingresso Cloudflare.** Con quell'ingresso il TLS termina sul bordo di
  Cloudflare, che vede in chiaro il traffico del gateway; è un rischio accettato e detto
  all'installazione («Flussi di dati verso terzi»).
- **I servizi di terzi.** Ciò che esce verso Google (NotebookLM), Telegram e Cloudflare segue le
  loro regole; un account claude.ai o Google compromesso è fuori dal nostro perimetro
  («Out of scope»).
- **Le vulnerabilità a monte** delle immagini base, delle librerie e di Tailscale: si seguono con
  gli aggiornamenti, non si curano qui («Out of scope»).
- **Le scelte di chi installa** che riaprono ciò che il prodotto chiude: porte aperte a mano, il
  pannello esposto su tutte le interfacce, il firewall e la configurazione di SSH, che gli
  installatori non toccano («Security model», «Out of scope»).
- **La crittografia del futuro.** I backup usano una cifratura che un computer quantistico potrebbe
  aprire, e le firme del canale non sono post-quantum: sono scelte dichiarate. Quella sui backup ha
  una data di revisione; le firme si cambieranno quando ce ne sarà una post-quantum da usare
  («Limiti crittografici dichiarati»).
- **Ciò che il registro dice ancora aperto o parziale**: le voci non chiuse, ognuna col suo
  motivo («Residui noti»).

### In parole semplici, per chi usa vps1777

- Chi ha accesso alla tua VPS, o il fornitore che te la affitta, può leggere il tuo archivio.
  Scegli un fornitore di cui ti fidi, e se ti serve cifra il disco dal pannello del fornitore.
- Quello che leggi attraverso i connettori può contenere testo scritto per ingannare un'AI.
  vps1777 non lo filtra: dai ai connettori il permesso più basso che ti basta.
- Se scegli l'ingresso Cloudflare, Cloudflare vede passare in chiaro quello che il gateway
  risponde.
- Le domande ai notebook vanno a Google, e gli avvisi passano da Telegram.
- vps1777 non configura il firewall né SSH della tua macchina: quelli restano a te.
- Conserva bene la chiave privata dei backup, che sta sul tuo computer e non sulla VPS: senza,
  un backup non si apre, nemmeno da te.

### Non ancora analizzato

Le parti qui sotto non sono fuori per scelta: non sono ancora state guardate con questo modello.
Finché non lo sono, non promettiamo niente su di loro.

- **L'installatore grafico**, che gira sul computer di chi installa e tiene per un momento le
  credenziali della VPS.
- **Il bot Telegram come ingresso di contenuti**: i messaggi che riceve entrano nell'archivio, e
  da lì possono arrivare a un agente.
- **Le immagini e le dipendenze al momento della costruzione**: sono fissate per impronta e
  sorvegliate, ma il modello non dice ancora da chi ci si fida e perché.
- **La ricerca semplice dell'archivio senza un tetto di tempo** (`search`): misurata al più in 3,6
  secondi, ma una query costruita apposta per essere lenta non è stata misurata. Chi ha già un
  connettore potrebbe rallentare il servizio; la cura vista è lo stesso tetto delle ricerche su
  più archivi.
- **Gli strumenti del repo e i plugin** (la CLI sulla macchina, gli script di backup e di
  installazione, lo strumento delle schermate, i plugin MCP): la dichiarazione dice che hanno crittografia, processi, SQL o un
  server MCP, ma «Le superfici, una per una» guarda solo i servizi.

## Come si tiene vero

- Ogni difetto di sicurezza trovato entra nel registro con la sua gravità, l'evidenza nel codice e,
  quando è chiuso, la prova; la CI fallisce se un numero dichiarato nei documenti non torna.
- Questo documento si rilegge quando cambia l'avversario, una superficie della testata o un punto
  di «Cosa NON proteggiamo»; la testata dice su quale codice è stato scritto.
