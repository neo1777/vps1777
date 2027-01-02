# Changelog

Formato [Keep a Changelog](https://keepachangelog.com/it/1.1.0/), versioning [SemVer](https://semver.org/).

## [Non rilasciato]

## [0.98.78] — 2027-01-02

### Cambiato
- **Cercare per senso in tutto l'archivio guarda tutti gli archivi anche a memoria fredda.** L'indice si legge a blocchi e si può
  fermare fra uno e l'altro, quindi il limite di tempo di `search_ibrida` passa da 30 a 45 secondi senza rischiare la chiusura
  del gateway. Su 14 archivi e 2,2 GB di indici: 33 secondi con una domanda, 45 con tre formulazioni, nessuno saltato.

## [0.98.77] — 2027-01-02

### Sicurezza
- **Un segreto coperto una volta è coperto in tutta la risposta dell'archivio.** `export NOME=valore` era già mascherato; la
  riga stampata dopo un `echo $NOME` no, perché lì il valore è senza il suo nome accanto.

### Cambiato
- **Cercare per senso con più formulazioni legge ogni indice una volta sola**, e non una per formulazione. Sui due archivi più
  grandi, tre formulazioni insieme costano 17 secondi invece di 33, con gli stessi risultati. Vale per le ricerche senza
  `speaker`; con `speaker` i vettori di chi parla stavano già in memoria.

### Corretto
- **`precedenti`, e ogni ricerca delle parole di una persona con una data, non perde più archivi per strada.** La data si
  controllava prima di chi parla, e per farlo si apriva ogni messaggio trovato: un archivio senza una parola del proprietario
  costava 9 secondi a formulazione, e il tempo finiva. Su 14 archivi e tre formulazioni, a memoria fredda: prima 6 guardati
  in 30 secondi, ora tutti in 19.
- **La prima ricerca dopo un riavvio è più veloce**: i vettori delle parole del proprietario si caricano all'avvio. E gli
  archivi si guardano dal più grande: se il tempo finisce, non resta fuori il principale.
- **Fermare a mano il lavoro degli indici non manda più un falso avviso di guasto su Telegram.** Se il tempo scade o il lavoro
  finisce con un errore, l'avviso arriva come prima.
- **nb1777 dice «cancellato» e «rinominato» solo dopo aver riletto.** Per fonti, note e artefatti bastava che il comando uscisse
  bene (per i notebook la rilettura c'era già). Se l'elenco di NotebookLM è in ritardo rilegge fino a tre volte, in meno di cinque secondi.

## [0.98.76] — 2027-01-02

### Cambiato
- **Cercare per senso le parole di una persona ora le trova davvero.** `search_ibrida` con `speaker` prendeva i pezzi più
  vicini fra quelli di tutti, e solo dopo scartava gli altri: in un archivio dove una persona ha scritto l'1% dei pezzi, dei
  suoi 20 messaggi più vicini se ne vedevano da 0 a 5. Ora si cerca solo fra i suoi. Vale anche per `precedenti`.
- **E impiega molto meno**: i vettori di chi parla si leggono una volta e restano in memoria (128 MB al massimo). Su 14
  archivi e tre formulazioni, da 62 secondi a 26 la prima volta e a 5 le successive. Serve l'indice `idx_voce`: sui DB fermi
  lo crea `vps1777 archive-migra --scrivi`.

### Corretto
- **Una ricerca non cade più se l'archivio cambia mentre cerca.** Bastava che il lavoro notturno pubblicasse un indice, o che un
  caricamento finisse, durante una `search_ibrida` su più archivi: falliva intera con «Cannot operate on a closed database».
- **Un messaggio con davanti l'avviso dell'ora torna a chi l'ha scritto.** L'archivio lo dava al programma, e chi cercava
  solo le proprie parole non lo trovava. I DB già caricati si correggono con `vps1777 archive-migra --scrivi`.

## [0.98.75] — 2027-01-02

### Sicurezza
- **Il registro tiene meglio la sua storia quando la conferma su Telegram è accesa.** Anche i tentativi d'accesso ripetuti
  che si fermano alla conferma hanno ora un tetto.

### Cambiato
- **Cercare solo le parole di una persona è molto più veloce sugli archivi grandi**: su uno da 330.000 messaggi, a memoria
  vuota, da 13,6 secondi a 1, con gli stessi risultati. Così `search_ibrida` e `precedenti` saltano meno archivi per
  mancanza di tempo. I DB nuovi, e quelli in cui si carica ancora, lo prendono da soli. Per gli altri basta una volta
  `vps1777 archive-migra --scrivi`.

### Corretto
- **Un messaggio enorme non blocca più l'indice per senso del suo archivio.** Un file intero finito in un messaggio, per
  esempio un registro da cento milioni di caratteri, faceva superare al lavoro il suo tetto di memoria, ogni notte allo
  stesso punto. Anche il server non lo carica più intero per mostrarne un pezzo: nei risultati se ne vede l'inizio.
- **La disinstallazione toglie anche i volumi degli overlay.** Con i comandi della guida restavano sulla macchina le chiavi
  dei certificati di Caddy, gli utenti di Portainer e i file temporanei del backup. Se hai già disinstallato:
  `docker volume ls -q --filter label=com.docker.compose.project=vps1777 | xargs -r docker volume rm`.

## [0.98.74] — 2027-01-01

### Aggiunto
- **Se il backup di stanotte non è partito, il controllo giornaliero lo dice il giorno dopo.** Prima, col contenitore in
  piedi ma il lavoro mai lanciato, se ne accorgeva dopo due notti saltate: l'ultimo esito restava «riuscito».

### Corretto
- **Un giro degli indici avviato di giorno non fa più saltare quello della notte.** Durava ventuno ore da quando partiva,
  quindi alle 3:30 era ancora vivo, e poi la coda restava ferma fino alla notte dopo. Ora si ferma alle 01:00.

## [0.98.73] — 2026-12-27

### Sicurezza
- **Né un connettore né un anonimo possono più spingere fuori dal registro consensi, revoche e accessi.** Oltre i 20 MB
  il registro teneva le righe più nuove, qualunque fossero. Ora chiamate dei connettori, richieste anonime e tutto il
  resto hanno ognuno la sua parte dello spazio, e chi scrive tanto toglie posto solo alla sua.

### Aggiunto
- **`vps1777 indice-notturno --accoda <db> --senza-riuso`** rifà da zero un indice di cui non ti fidi, senza copiare
  vettori dagli altri. Prima si poteva solo lanciando il costruttore a mano. Riparte da zero una volta sola, anche se il
  lavoro dura più notti.

### Cambiato
- **La pagina audit del pannello e quella della Mini App mostrano consensi, revoche e accessi anche dopo una raffica**:
  prima li cercavano solo fra le ultime righe. Le chiamate dei connettori restano nascoste, e si vedono con «tutti».
- **A indice pronto il giro notturno dice quanti vettori ha copiato** da testi uguali: prima li contava tutti come nuovi.

### Corretto
- Un evento con un carattere che non si può scrivere non si perde più: al suo posto c'è un punto interrogativo.
- Un errore di lettura passeggero non fa più ripartire da zero la costruzione di un indice: si riprova al giro dopo.

## [0.98.72] — 2026-12-27

### Sicurezza
- **La telemetria di onnxruntime adesso è spenta davvero.** C'è almeno dalla sua 1.29 (qui dalla 0.48.0, e non dalla 1.32
  come diceva la nota della 0.95.3) e parte al caricamento: la spegnevamo dopo, e non bastava. Dalla VPS non è uscito
  niente, perché lì la libreria non ha Internet. Da un **PC** su cui hai costruito gli indici possono essere partiti dati tecnici sul
  computer. Ciò che la libreria ha lasciato sta in `~/.cache/Microsoft/DeveloperTools/.onnxruntime/`, e si può cancellare.
  Per spegnerla anche in altri programmi: `ORT_DISABLE_TELEMETRY=1` nell'ambiente.

## [0.98.71] — 2026-12-27

### Sicurezza
- **Portainer, se acceso, sta su una rete tutta sua**: prima la sua pagina la raggiungevano anche il gateway e i plugin.
- **Dopo un ripristino lo script ricorda che connettori e revoche sono quelli del giorno della copia**, e che cosa fare.
- **La pagina di consenso dice di guardare chi ha avviato il collegamento** anche quando la destinazione è nota.

### Cambiato
- **Gli aggiornamenti non copiano più gli indici della ricerca per senso.** Con molti archivi indicizzati ogni
  snapshot sarebbe cresciuto di gigabyte, fino a fermare gli aggiornamenti per mancanza di spazio. Un ritorno indietro
  coi dati tiene gli indici che ci sono, invece di rimettere quelli vecchi, e il giro notturno li riallinea.
- **Nemmeno il backup settimanale dell'archivio porta gli indici.** I messaggi ci sono tutti. Dopo un ripristino su una
  macchina nuova si cerca per parole finché gli indici non si rifanno (`vps1777 indice-notturno --accoda`).
- **`vps1777 rollback` ferma i lavori sull'archivio**, come già l'aggiornamento: il costruttore degli indici cede il
  posto, e non scrive nei dati mentre tornano indietro.

## [0.98.70] — 2026-12-27

### Sicurezza
- **Ingresso Caddy: i registri portano meno.** Il filtro vale per tutto ciò che Caddy scrive, errori compresi, e le
  intestazioni non ci sono più. L'aggiornamento ricrea Caddy da sé. Se i suoi registri sono usciti dalla macchina
  (una segnalazione, un servizio esterno), rota il segreto del gateway (`docs/SECRETS.md`).
- **L'installatore grafico chiede il codice stampato nel terminale**, otto caratteri, una volta. Su un PC con più
  utenti la pagina locale la poteva aprire chiunque.
- **Il pacchetto per la VPS passa da una cartella che nessun altro può preparare o cambiare**, in `deploy.sh` e
  nell'installatore grafico.
- **Chi arriva da un ingresso non è mai trattato come un servizio interno**, qualunque indirizzo mostri.
- **Il promemoria sulle credenziali si posticipa al più di 31 giorni**, anche se il file dice altro.

### Aggiunto
- **Gli indici della ricerca per senso si costruiscono molto più in fretta.** Un testo che un altro indice ha già non
  si ricalcola: si copiano i suoi vettori. E con `vps1777 indice-notturno --di-giorno si` la coda va avanti anche di
  giorno, a una CPU. Se arriva un caricamento, la costruzione gli cede il posto e riprende dopo.
- **`CADDY_IPV6=true`** nel `.env`: con l'ingresso Caddy arriva l'indirizzo vero di chi si collega in IPv6
  (Docker 27 o più nuovo). Perché e quando serve: `docs/INGRESS.md`.

### Documentazione
- Due limiti detti per intero: la maschera dell'archivio toglie un dato dalle risposte, non dalle ricerche
  (`docs/ARCHIVE.md`); chi ha già un utente sull'host raggiunge ogni servizio, anche sulle reti interne (`SECURITY.md`).

## [0.98.69] — 2026-12-27

### Sicurezza
- **Il login fa sempre lo stesso lavoro, e le richieste senza credenziali hanno misure più strette.** Gli accessi si
  guardano pochi alla volta; una sorgente bloccata riceve risposta subito; un browser che è già entrato ha posti suoi. Dove non si sa ancora chi è (login, OAuth,
  Mini App) il corpo può essere di 256 KB.
- **La richiesta di aggiornamento fatta dalla Mini App nasce 0640**, come quella del pannello.

### Corretto
- **Un aggiornamento senza migrazioni non legge più il loro registro**: rovinato, faceva fallire ogni aggiornamento a servizi
  fermi, anche quando non c'era niente da applicare.
- **Una raffica di connettori mai autorizzati non toglie quello che stai per autorizzare**: oltre il tetto se ne va uno di chi
  ne ha registrati di più, e mai quello di cui hai davanti la pagina di consenso. E l'OCR aspetta un'immagine al più un minuto.
- **Il token dei moduli del pannello vale nella sua sessione**, non in quella dopo. Una pagina del pannello aperta
  prima dell'aggiornamento va ricaricata una volta. `deploy.sh` non mette la password SSH fra
  gli argomenti dei comandi, e la versione da installare dev'essere una versione.
- **L'archivio non serve nomi in chiaro per un errore di lettura.** Se l'anagrafica non si legge restano i valori di prima,
  e si riprova alla chiamata dopo. Una risposta sola porta al più 4 milioni di caratteri, una domanda 8.000.
- **Troppe sorgenti insieme non chiudono fuori le altre**: oltre il tetto il limitatore le conta per rete più larga.
- **L'installatore grafico non carica sulla VPS il `.env` del PC**, come già faceva `deploy.sh`.
- **nb1777, più tetti.** Al più 40 lavori in attesa; lo spazio su disco si conta anche per i caricamenti in corso; un
  link per scaricare vale per quel file, non per uno arrivato dopo con lo stesso nome; tre avvisi al giorno sulla
  versione della memoria; un errore di nlm non riporta più il testo ricevuto.

## [0.98.68] — 2026-12-26

### Sicurezza
- **Dal pulsante *Aggiorna* si installa solo l'ultima release, e a dirlo è la VPS.** Una versione che qui è già
  tornata indietro si riprova dal pulsante un giorno dopo. Da terminale, con `--version`, non cambia niente. Anche un
  ritorno indietro che non riesce resta nella storia, e l'automatico non riprova quella versione.
- **La cartella che il pannello e la CLI si scambiano ha regole più strette.** Ciò che la CLI legge e scrive in
  `onboarding/` passa da poche funzioni, che accettano solo file e cartelle veri e di misura ragionevole; ciò che non lo
  è si toglie, si annota in `var/scambio-anomalie.ndjson` e parte un avviso. Vale anche per `deploy.sh --apply` e per
  i permessi dei servizi. Il giornale degli aggiornamenti non perde righe se due comandi scrivono insieme.

### Corretto
- **La maschera dei dati personali dell'archivio legge il testo una volta sola.** Maschera ciò che mascherava prima; sui
  testi lunghi ci mette il tempo di una lettura.
- **Il bot d'esempio dei plugin tiene i registri come il bot di serie**, e l'installatore grafico mostra come testo semplice
  ciò che riceve dalla VPS e da Telegram.

## [0.98.67] — 2026-12-26

### Sicurezza
- **Un backup prelevato resta quello prelevato.** `backup-pull.sh` non sovrascrive più ciò che è già sul tuo disco e
  annota l'impronta di ogni archivio quando arriva; `restore.sh` la confronta prima di spegnere i servizi, e prima di
  scrivere la configurazione mostra che cosa cambierebbe (i nomi, mai i valori) e chiede.
- **`deploy.sh --apply` mostra che cosa sta per cambiare, e chiede.** Prima controllava solo la forma di ciò che il
  pannello aveva salvato: un gateway compromesso poteva far installare un bot e un proprietario non tuoi. Ora si vedono
  il prima e il dopo, e serve un sì. Senza terminale si ferma; `--apply --yes` è per chi lo lancia da uno script.
- **Gli snapshot prima di un aggiornamento stanno in `var/snapshot/`, non più fra i backup.** Il contenitore dei backup
  scrive solo in `backups/`, e lì poteva cambiare anche ciò che un rollback avrebbe rimesso nei dati vivi. Quelli
  rimasti nel posto di prima si usano solo con la conferma di una persona, e si potano come gli altri. Uno snapshot
  rovinato si riconosce prima di spegnere i servizi.
- **La porta di ripiego si vede e si chiude.** Quando all'installazione l'indirizzo HTTPS non risponde, la 8080 si apre
  a tutti in HTTP; poi l'HTTPS parte, e nessuno la richiudeva né lo diceva. Ora `vps1777 check` la guarda ogni giorno,
  la pagina Salute la mostra, parte un avviso su Telegram, e **`vps1777 porta --chiudi`** la chiude, tornando indietro
  da sola se l'HTTPS non risponde. **Chi ha installato con Tailscale lanci `vps1777 porta` dopo l'aggiornamento.**
- **I particolari di ciò che la 0.98.66 ha curato** (voce `H120`, alta), ora che è installabile da tutti. Il gateway
  toglie i segreti da ogni riga di registro, e il proxy controlla ogni percorso prima di guardare il segreto: su un
  testo fatto apposta i due controlli lavoravano col quadrato della sua lunghezza. Una richiesta di 64.000 byte, senza
  credenziali, fermava tutto il gateway per circa tre secondi, e ripeterla lo teneva fermo. Nessun dato usciva.
  **Chi è a una versione precedente aggiorni.** Trovato rileggendo un'altra cura.
- **Un percorso con la barra codificata insieme ai punti si rifiuta come gli altri.** Il proxy toglieva le codifiche
  dopo aver tagliato il percorso: `..` e barra scritti insieme passavano. I servizi di vps1777 non li interpretano; un
  servizio aggiunto da chi installa avrebbe potuto. Serviva comunque un connettore autorizzato.

### Corretto
- **Un profilo NotebookLM arrivato a metà o rovinato si rifiuta, e lo dice.** Un caricamento interrotto dava un errore
  generico; un archivio con byte rovinati nel mezzo si installava come buono, perché il controllo di integrità sta in
  fondo al file e nessuno lo leggeva. Il profilo di prima resta al suo posto.
- **La sonda di NotebookLM regge un registro rovinato.** Un byte illeggibile la fermava a ogni giro.
- **Archivio, cinque risposte più oneste.** Una voce senza nome in `ARCHIVE_DB_PATHS` non crea più un archivio che per gli
  strumenti voleva dire «tutti»; `check_term` nomina i file che non riesce a leggere; una conversazione si legge anche
  in un archivio delle prime versioni; un passaggio che il testo non ha non sostituisce più lo snippet buono; un file
  del segreto illeggibile dà l'errore che spiega. L'elenco degli archivi regge uno che sparisce mentre lo si legge.
- Quindici file di prove nuove sull'archivio, fra cui la ricerca per senso con l'impronta vera del modello.
- Undici file di prove nuove su nb1777, per funzioni che nessuna prova eseguiva davvero: la serratura delle rotte
  interne, il profilo, gli artefatti, le fonti, le domande, la sonda, la trascrizione, il promemoria del canonico.

## [0.98.66] — 2026-12-26

### Corretto
- **I segreti si tolgono da ogni riga di registro, non solo da quelle dei gestori presenti all'avvio.** Nel gateway e
  nel bot la ripulitura ora avviene dove la riga nasce: un gestore aggiunto dopo, o appeso a un registro suo, non può
  più scrivere in chiaro un segreto o un gettone. Una riga coi segnaposti sbagliati, che faceva sollevare un errore a
  chi la scriveva, ora esce, ripulita. La ripulitura è anche più leggera.
- **Un'intestazione con una lettera accentata non fa più cadere il proxy.** Una richiesta di un connettore con un
  carattere fuori dall'ASCII in un'intestazione riceveva 500; ora passa com'è, e così la risposta.

## [0.98.65] — 2026-12-24

### Sicurezza
- **Il gateway non si spegne più con cento richieste lente** (voce `H119`, alta). Chi mandava, senza credenziali,
  richieste col corpo che non arriva mai occupava tutti i posti del gateway: bastava un indirizzo solo, e pannello,
  connettori e controllo di salute rispondevano 503 finché durava. Ora sul login, su OAuth e sulla Mini App il corpo
  ha quindici secondi per arrivare, chi lo aspetta occupa pochi posti contati per indirizzo, e i caricamenti possono
  durare quanto serve purché non restino fermi un minuto. Un link di caricamento che non vale si rifiuta prima di
  leggere il file. Trovato dalla prima campagna di ricerca alla cieca.

## [0.98.64] — 2026-12-23

### Aggiunto
- **La conferma su Telegram per entrare nel pannello.** Si accende da `/admin/accesso`: dopo la password il
  pannello mostra un numero, il bot manda un messaggio, e si entra solo toccando quel numero nella Mini App. Con
  la password da sola non si passa più. Nasce spenta: per accenderla la si prova subito, così un aggiornamento
  non chiude fuori nessuno, e chi non ha il bot resta com'è. Accenderla chiude le altre sessioni aperte.
- **La stessa conferma per un connettore nuovo.** Con la conferma accesa, «Autorizza» non basta più: il telefono
  mostra dove va il permesso, per quale servizio e che cosa potrà fare, e il sì vale solo per quello. L'avviso
  «Nuovo connettore autorizzato» dice prima la destinazione e per ultimo il nome, che lo sceglie chi chiede.
- **`vps1777 login-codice`**: un codice che vale dieci minuti e una volta, per entrare quando il telefono o il bot
  non funzionano.

### Sicurezza
- **I cookie del gateway si fermano al gateway.** Il proxy avrebbe inoltrato a un servizio anche la sessione del
  pannello. Non succedeva nell'uso (chi chiama un connettore presenta un gettone, e un browser senza gettone si
  ferma prima), ed è una difesa in più: ora non passano, né all'andata né al ritorno. Quelli del servizio sì.

### Cambiato
- Con la conferma accesa, `/admin/setup` non cambia il bot, il suo proprietario e l'indirizzo pubblico: prima si
  spegne la conferma, che chiede a sua volta una conferma.

## [0.98.63] — 2026-12-22

### Aggiunto
- **L'indice per senso si chiede dal pannello.** In `/admin/archive` un database senza indice ha «Costruisci di
  notte»: entra in coda e lo costruisce il giro notturno. La colonna «per senso» dice chi è in coda, a che punto
  è, e perché l'ultimo giro è andato male. Eliminare un database toglie anche la sua richiesta.

### Corretto
- **Un indice in costruzione non si butta più quando è buono.** In due casi il giro notturno ricominciava da zero:
  se il lavoro a metà era occupato da un altro processo, e se il costruttore veniva ucciso a indice finito, un
  attimo prima di pubblicarlo.
- **Non girano mai due costruttori insieme.** Allo scadere del tempo si fermava solo il comando e non il suo
  contenitore: ora ha un nome fisso, e chi resta da un giro finito male si ferma prima di cominciare.
- L'esito di un database eliminato non passa a uno nuovo con lo stesso nome.

## [0.98.62] — 2026-12-22

### Sicurezza
- **`pypdf` 7.4.2** (era 6.21.4): un PDF costruito apposta poteva far consumare molta memoria a chi ne estrae il
  testo (CVE-2026-150312, alta, uscita il 22/12/2026). Qui i PDF li carica solo il proprietario e li legge un
  lavoro a parte con un tetto di 2 GB: sarebbe morto quel lavoro, non il gateway.

## [0.98.61] — 2026-12-22

### Cambiato
- **`modi`, nelle risposte di `search_ibrida` e `precedenti`, raggruppa i database** per come ci ha cercato
  (`{modo, db: [nomi], perche?}`). Nella 0.98.60 era una voce per database, e la stessa spiegazione si ripeteva.

### Corretto
- **Un database delle prime versioni non fa più cadere la ricerca per senso.** Con la 0.98.60 un archivio senza
  la colonna `tools` dava un errore al posto di tutti i risultati, anche di quelli degli altri database. Ora si
  cerca come gli altri; e un database che si guasta a metà si dice in `saltati`, senza portarsi via la risposta.
- **Una domanda di una parola sola si cerca anche per parole.** Ne servivano due: «Graphiti» dava solo
  risultati per senso, quasi sempre fuori tema, e nei database senza indice «non ho cercato». Misurato su 56
  parole singole: la risposta nei primi cinque passa da 1 a 9.

## [0.98.60] — 2026-12-22

### Aggiunto
- **L'indice per senso si può costruire sulla VPS, senza un PC.** `vps1777 indice-notturno --accoda <db>` mette
  un database in coda e il giro notturno lo costruisce a tratti; `--coda` dice a che punto è, `--togli` lo
  toglie. Vale anche per rifare un indice che il costruttore rifiuta: quello vecchio resta servito fino alla
  fine. Com'è andata l'ultima volta sta in `onboarding/indice_esiti/`.

### Cambiato
- **La ricerca per senso guarda anche i database senza indice, e dice come ha cercato in ognuno.** Prima un
  database senza indice per senso non veniva guardato nemmeno per parole, e senza nessun indice la ricerca
  era un errore. Ora lì si cerca per parole, e ogni risposta di `search_ibrida` e `precedenti` porta `modo`
  (`ibrida`, `senso`, `parole`, `mista`, `nessuno`) e `modi`, uno per database. La Mini App lo scrive sopra i
  risultati. Una domanda troppo corta per la ricerca per parole ora dice «non ho cercato» invece di zero.
- **L'aggiornamento notturno dell'indice lavora a tratti.** Il giro ha 5 ore in tutto; un database che non
  finisce in tempo resta a metà e la notte dopo riprende da lì, invece di essere ucciso allo scadere delle 6
  ore. Il costruttore ha l'opzione `--secondi` (esito 3 = a metà, non pubblicato).

### Corretto
- **`deploy.sh` non può più dire «fallito» di un'installazione riuscita, per caso.** Leggeva la risposta della VPS
  con `echo … | grep -q`: se `grep` trova subito la riga ed esce, `echo` può morire mentre scrive ancora, e
  con `pipefail` il «trovato» diventava «non trovato». Visto in una prova col PC carico; tolto da ogni script.
- **Un indice interrotto male non resta più fermo per sempre.** Se il costruttore veniva ucciso a metà di una
  scrittura (il tetto di memoria, il tempo della unit), ogni giro successivo falliva invece di riprendere.
- **La ricerca per senso controlla che l'indice e la domanda siano dello stesso modello.** Prima non lo faceva
  nessuno: con un modello diverso della stessa dimensione i risultati sarebbero stati insensati, senza un
  errore. Ora quel database si cerca solo per parole, e la risposta dice perché.
- **Un indice costruito col file ufficiale del modello si aggiorna anche dove c'è l'export a mano, e
  viceversa.** Il lavoro notturno lo rifiutava ogni notte, benché la ricerca lo usasse. Riguarda chi ha
  attivato la ricerca per senso prima della 0.55.0.

## [0.98.59] — 2026-12-22

### Sicurezza
- **Il container dei backup non ha più rete e gira col rootfs in sola lettura** (H82, chiusa). La sua
  immagine ora è del progetto (`vps1777-backup`), firmata e nel lock come le altre, con `age`, `bash`,
  `zstd` e `sqlite` già dentro. Prima era un Alpine 3.20, fuori supporto dal 01/04/2026, che li scaricava
  da Internet a ogni avvio. Resta root, con le tre capability di prima. **Chi aggiorna non deve fare
  niente**; i backup vecchi si aprono con gli strumenti nuovi e viceversa (provato nei due versi).
- **I dump in chiaro non restano sul disco se un backup viene ucciso a metà.** Stavano nel container fino
  alla sua ricreazione; ora stanno in un volume loro, `backup-tmp`, svuotato a ogni avvio e a ogni giro.
- **Un rilascio non esce se una sua immagine non si scarica senza credenziali**: un pacchetto nuovo su
  GHCR nasce privato, e avrebbe fermato l'aggiornamento di tutti.
- **Una voce di sicurezza aperta, alta o critica, ferma il rilascio.** Prima il controllo del registro era
  verde con una voce aperta di qualunque gravità, e una versione poteva uscire con un difetto grave noto. Ora
  si ferma la pull request che cambia `VERSION`, e di nuovo il tag prima di costruire le immagini, finché la
  voce non è chiusa, parziale o accettata (da chi, dove, e con una data). Una media o una bassa lasciano
  uscire, e le alte che escono parziali o accettate il controllo le nomina. Oggi le voci aperte sono zero.

### Corretto
- **Dentro ogni backup finiva `.cp-err`**, il file con gli avvisi di `cp`. Non serviva a niente e non conteneva
  segreti.
- **Chi installa da un PC con `age` 1.4 non resta più senza aggiornamenti.** Da quella versione `age-keygen`
  crea di default una chiave ibrida, che l'`age` di Debian 12 e 13 e di Ubuntu 24.04 non conosce: il backup
  che precede ogni update si fermava, con un errore su un plugin mancante. Per ora gli installatori chiedono
  una chiave classica, e `backup.sh` prova la chiave prima di copiare i volumi e dice che cosa fare. Una
  chiave ibrida, che è la più robusta, funziona nel backup notturno, e dappertutto se sulla macchina c'è
  `age` 1.3 o più nuovo.
- **Eliminare un database toglie anche un indice per senso rimasto a metà.** Il file di lavoro di una
  costruzione interrotta (`.parziale`) restava sul disco coi vettori dei messaggi eliminati; e se il database
  si eliminava mentre l'indice si costruiva, alla fine l'indice nasceva lo stesso. **Riguarda chi elimina
  un archivio che ha la ricerca per senso**; i resti di eliminazioni già fatte si vedono con
  `ls` nella cartella `db/` del volume dell'archivio.

## [0.98.58] — 2026-12-21

### Sicurezza
- **Le immagini di terzi degli ingressi e di Portainer sono portate avanti a mano.** Erano ferme dal 1°
  ottobre (Caddy) o prima: le vulnerabilità con una correzione già uscita, contate con Trivy il 21/12,
  passano da 168 (una critica) a 59 per Caddy 2.11.4 → 2.11.9, da 92 a 0 per cloudflared 2026.9.3 →
  2026.12.2, da 93 a 8 per Portainer 2.39.4 → 2.45.6. Provate una per una: le unità di `max_size` di Caddy
  (identiche), la lettura del token da file di cloudflared, l'aggiornamento di Portainer su un volume creato
  dalla versione vecchia. **Riguarda chi usa uno di questi overlay**; l'ingresso di default è Tailscale.

### Cambiato
- **L'installatore grafico, rilanciato su una macchina già installata, tiene la password admin** che c'è, come
  `deploy.sh` dalla 0.98.57. Prima ne generava una nuova a ogni giro, anche a chi rilanciava per altro. La
  password arriva alla pagina appena è scritta sulla VPS, quindi si vede anche se un passo dopo si rompe; se è
  stata tenuta, la schermata dice di usare quella di prima. Per cambiarla, sulla VPS:
  `./tools/rotate-secret.sh admin_password`.
- **La password admin e il segreto degli indirizzi non compaiono più nel registro a video dell'installatore**,
  quello che si copia in una segnalazione quando qualcosa si rompe: stanno solo nei loro riquadri.

### Corretto
- **L'ingresso Caddy parte.** Non partiva dal 23/06/2026, il giorno in cui è nato: l'indirizzo del sito era
  `{env.CADDY_DOMAIN}`, che Caddy risolve a configurazione già caricata, e all'avvio usciva con «subject does
  not qualify for certificate» (anche con Caddy 2.8, e anche in DNS-01). Ora è `{$CADDY_DOMAIN}`. E il suo
  controllo di salute dice il vero: la richiesta su `127.0.0.1:80` veniva rimandata a un HTTPS senza
  certificato, quindi il servizio sarebbe rimasto «unhealthy» e ogni `vps1777 update` sarebbe tornato
  indietro. Provato fino in fondo con Pebble, il server ACME di prova di Let's Encrypt: certificato emesso
  via HTTP-01, sito in HTTPS, salute verde. NON provato con un dominio e un certificato veri. La prova nuova
  `test_ingresso_caddy_parte.py` non legge il file: accende Caddy con l'immagine, i limiti e il controllo di
  salute del compose.
- **La prova del rollback sabotato misura di nuovo** (`rollback.yml`, prova 9). Con la routine di ritorno
  ammutolita, la prova diceva lo stesso «il log nomina un rollback: sì», perché cercava la parola in tutto il
  log dell'update; il job sabotato era rosso anche su main (corsa del 21/12), e la corsa a calendario del 1°
  gennaio lo sarebbe stata. Ora la prova cerca la firma della routine («AUTO-ROLLBACK: »), e `rollback.yml`
  lancia la prova del checkout invece di quella installata con la release, così una correzione delle sue
  attese vale subito. La copia della prova tiene il percorso `tools/prove-empiriche/…` che il controllo
  STA-06 dello standard cerca nel workflow: con la copia in `/tmp/prova-9-…` il bollino era diventato rosso.
- **`tools/backup-pull.sh` non esce più con 1 a copia riuscita.** Se sul disco di destinazione non
  c'era ancora la cartella `archivio/` (una macchina senza backup d'archivio), il conteggio finale
  falliva e, con `pipefail`, lo script usciva in silenzio prima di registrare sulla macchina la data
  della copia: la sorveglianza avrebbe avvisato di una copia fuori macchina vecchia, appena fatta.
  L'ha trovato la prova nuova delle strade del ritorno qui sotto.
- **Il comando di sviluppo con `--watch` ricarica davvero il codice** (rilievo A4 della rilettura
  del 28/11). I servizi del file base hanno il filesystem in sola lettura, e la sincronia di Compose
  Watch copia i file dentro il contenitore: a ogni modifica falliva con «container rootfs is marked
  read-only». Provato il 21/12 su un banco minimo. `compose.dev.yaml` ora spegne `read_only` sui
  quattro servizi che sincronizza, solo in sviluppo; la produzione resta in sola lettura. Una prova
  nuova (`test_watch_di_sviluppo_scrive.py`) controlla le due cose.
- **La state card di NotebookLM non dice più «non aggiornata» quando lo è** (rilievo A11). La card si
  aggiunge senza aspettare l'indicizzazione, quindi subito dopo l'invio il suo id spesso non si vede
  ancora; `app.statecard` lo trattava come un errore, usciva con 1, e l'update avvisava «state card
  non aggiornata». Ora la card inviata conta come riuscita; il giro dopo toglie comunque le copie
  col suo titolo. Un errore vero resta un errore.
- **Le schermate del README escono già col nome giusto** (rilievo A10). `tools/schermate/scatta.py`
  scrive i nomi di `docs/img/schermate.json`, al posto di due nomi da cambiare a mano, e una prova li
  confronta col registro; tolta da `avvia.sh` la variabile `VETRINA_GATEWAY`, che nessuno leggeva.

### Aggiunto
- **Un controllo settimanale sulle immagini di terzi** degli overlay compose (Caddy, cloudflared, alpine,
  Portainer): `immagini-di-terzi.yml` confronta ogni lunedì il digest fissato con quello che il registro dà
  quel giorno, e oltre i 30 giorni di ritardo apre una issue. README, SECURITY e OPS dicevano che le
  aggiornava Renovate: l'app non è mai stata installata e in 80 giorni non ha aperto una PR. Un ramo
  di alpine fuori supporto conta come indietro anche se il digest è quello del registro. Alla prima prova, su
  main, il controllo ha trovato indietro tutte e quattro le immagini.
- **Tre strade del ritorno provate sullo stack vero**, nel job sano di `rollback.yml`: lo stato in
  `var/state.json` dopo un update riuscito; un `rollback --with-data` vero, che deve togliere dal volume un
  file scritto dopo lo snapshot e lasciare lo stato coerente; i comandi di disinstallazione della guida,
  dopo i quali `collaudo-resti.sh` non deve trovare niente (alla prima corsa: 8 resti prima, nessuno dopo).
- **Dodici prove nuove per le «strade del ritorno»**, cioè i punti che riportano indietro dati, segreti o
  stato e che nessuna prova eseguiva (lettura del 20/12): il restore di `.env`, compose, `ingress/` e
  segreti, byte per byte e coi permessi; `rollback --with-data` fino a `restore.sh`; `deploy.sh`, `setup.sh`
  e l'installatore grafico lanciati una seconda volta; `--volumes-only` che esclude e la cartella di snapshot
  senza filtro; il restore lanciato da root; il backup dal contesto host; `backup-pull.sh`; le rotazioni di
  `gateway_secret`, `oauth_signing_secret` e `admin_password`; `tools/bootstrap.sh`; i comandi di
  disinstallazione della guida contro `collaudo-resti.sh`. Eseguono gli script veri, con finti solo ai bordi
  (docker, ssh, rsync, sudo, systemctl), e controllano il dato. Ognuna è stata vista rossa su un sabotaggio
  del pezzo che prova (25 sabotaggi su 25, compreso il difetto del rollback del 06/12). Scritte da un modello
  con i crediti API, eseguite e verificate qui. Nella CI le tre che cifrano davvero girano anche dopo
  l'installazione di age, e lì un salto conta rosso.
- **Otto prove per le strade «sostituite»**, quelle che avevano una prova ma col pezzo che conta
  sostituito da un finto: `snapshot_create` → `snapshot_restore` → `restore.sh` in andata e ritorno (ciò
  che lo snapshot scrive è ciò che il ripristino legge), il ritorno automatico di `update` coi dati, la
  ripresa di un update interrotto, le unit rese verificate da `systemd-analyze verify`, `update
  --from-intent`, `backup.sh --senza-archivio`, i digest non verificati e il ripristino del bootstrap.
  Anche queste sono scritte da un modello ed eseguite qui: 14 sabotaggi su 14 visti rossi.

## [0.98.57] — 2026-12-20

### Documentazione
- **Rilettura completa dei documenti contro il codice (20/12/2026), la prima dal 28/11.** Ogni
  frase segnalata è stata riletta nel codice prima di cambiarla. Le principali: le pagine che
  descrivevano ancora una rete interna sola (SECURITY, i commenti di `compose.yaml`, PLUGINS,
  `features.yaml`) dicono le reti per servizio di `H117`, e PLUGINS dice che cosa vede oggi un plugin
  sulla rete `backend` (il gateway, ed eventualmente Portainer); la tabella delle reti ha `gestione`;
  SECURITY conta 12 voci parziali e non 11, con `H117` nell'elenco, e una regola nuova di
  `fatti-nei-doc.py` tiene quel numero; la potatura dell'audit si fa al primo evento dopo l'avvio e
  poi ogni 24 ore, non «al primo evento della giornata»; ARCHIVE dice che
  `ARCHIVE_TUTTI_APRE_I_RISERVATI` si applica con `vps1777 up`, e che `get_many` senza `db_name` non
  apre i riservati; tre descrizioni dei tool dell'archivio, che il modello legge, erano rimaste
  indietro (`set_ruolo`, `get_conversation`, `check_integrity`); CLI dice che `unit-installa` è stato
  provato su una macchina vera e che il rollback esce 2 anche quando un passo fallisce a stack sano;
  BACKUP-RESTORE dice che il restore controlla l'input prima di fermare lo stack, e che anche ruoli e
  marchi dei temi si esportano solo nel container (lo dice ora anche l'avviso di `backup.sh`);
  CONTRIBUTING dà la data giusta della semina di QUA-04; il piano storico del self-update dice che le
  sue note non sono esaustive.
- **Il modello delle minacce dice che cosa sa di ogni superficie dei componenti**
  ([docs/THREAT-MODEL.md](docs/THREAT-MODEL.md), «Le superfici, una per una»). La testata
  elencava le dieci superfici di tutto il prodotto; mancavano le nove dei singoli componenti
  (autenticazione e crittografia nostre, HTTP in ingresso, linguaggio di query, modelli
  linguistici, server MCP, processi, registro dei rilievi, SQL). Per ognuna, presa dal codice:
  dove sta, che cosa la difende, che cosa resta fuori. Fra ciò che resta fuori: i servizi interni
  non controllano ancora chi li chiama (`H117`, parziale: le reti separate ci sono, manca la prova
  d'identità fra il gateway e i servizi), e la ricerca testuale semplice non ha un tetto di tempo
  suo. Prepara il requisito SIC-10 dello standard 1777.

### Sicurezza
- **Il blocco del login del pannello conta per rete, e la verifica della password non ferma più il
  gateway.** Dopo cinque tentativi sbagliati il login blocca la sorgente per 15 minuti, ma contava
  l'indirizzo esatto: con IPv6, chi ha una rete /64 cambiava indirizzo a ogni tentativo e il blocco non
  scattava mai (i limiti degli altri endpoint contavano già per /64). E la verifica bcrypt (rounds 12)
  girava dentro il ciclo asincrono: con l'email giusta, una raffica di tentativi fermava tutto il
  gateway, connettori compresi. Ora il blocco conta come gli altri limiti (l'indirizzo per IPv4, la rete
  /64 per IPv6), e bcrypt gira in un thread, al più due verifiche alla volta. Siccome fuori dal ciclo
  i tentativi possono arrivare in parallelo, si contano anche quelli in corso (una sorgente non ne ha
  più di cinque, compresi quelli in volo), il blocco si riguarda dopo aver preso il posto, e la coda
  ha un tetto di dieci verifiche: oltre, il login risponde 503 «riprova fra qualche secondo» senza
  verificare. Trovato dalla prima campagna di ricerca alla cieca; la corsa dei tentativi paralleli
  l'ha vista la rilettura della cura. Le prove chiamano il gestore vero: cinque errori da cinque
  indirizzi della stessa /64 bloccano il sesto; venti tentativi paralleli da una rete fanno al più
  cinque verifiche; un tentativo in coda non verifica se intanto la sua sorgente è stata bloccata;
  durante una verifica lenta il ciclo continua a rispondere (prima restava fermo 0,42 s su 0,4 s di
  verifica). **Che cosa resta, dichiarato:** l'email sbagliata risponde subito e quella giusta dopo
  bcrypt, quindi dal tempo si capisce se l'email è giusta (pareggiarlo costerebbe un bcrypt a ogni
  anonimo); chi sta nella stessa /64 del proprietario, o dietro lo stesso IPv4, può bloccarlo per 15
  minuti, il prezzo di un blocco per rete; con la coda piena il 503 arriva a tutti, proprietario
  compreso, quindi chi ha molti indirizzi può tenere chiuso il login del pannello finché insiste
  (prima fermava tutto il gateway); e il blocco sta in memoria, come prima.

### Corretto
- **Le domande della CLI senza un terminale dicono il rimedio.** `vps1777 update` (e `rollback`,
  `bootstrap`) lanciato senza terminale e senza `--yes`, per esempio da `ssh … "vps1777 update"`,
  usciva con un traceback: non toccava niente, ma non diceva che bastava `--yes`. Visto aggiornando la
  VPS alla 0.98.56. Ora le quattro domande passano da una funzione sola, che senza terminale esce con
  «annullato: nessun terminale a cui chiedere la conferma, niente è stato toccato. Rilancia con --yes».
  Una prova tiene che ogni domanda nuova passi di lì.
- **nb1777: con NotebookLM lento, il resto del servizio risponde.** Le chiamate a NotebookLM (la
  riga di comando `nlm`, che aspetta Google) usavano l'esecutore di difetto di asyncio, lo stesso degli
  strumenti che con Google non parlano: il canonico, l'elenco degli artefatti, lo stato del profilo
  che chiedono il gateway e il bot. Sulla VPS, con 2 vCPU, quell'esecutore ha 6 thread: sei chiamate
  lente lo riempivano e tutto il resto aspettava (nella prova, 0,95 s per una chiamata locale). Ora le
  chiamate a `nlm` hanno 8 thread loro, i lavori lunghi e le domande compresi: oltre, fanno la coda fra
  loro e non davanti al resto. È anche la seconda dipendenza che la prova di STA-13 dello standard
  potrà rallentare. **Che cosa resta, dichiarato:** la coda davanti agli 8 thread non ha un tetto suo;
  il tetto è il freno per servizio del gateway, che a nb1777 lascia al più 40 richieste insieme (0,4
  del limite di 100).
- **`deploy.sh` rilanciato su una macchina già installata non annuncia più una password che non
  scrive.** Teneva, giustamente, la password admin già presente sulla VPS, ma sul PC ne aveva già
  generata una nuova e la consegnava come «PASSWORD ADMIN GENERATA»: l'operatore salvava una password
  che il pannello rifiutava. Trovato nel collaudo del 20/12/2026 sulla macchina a ore. Ora il PC chiede
  prima alla VPS se una password c'è: in quel caso non ne genera e non ne chiede una, lo dice, e indica
  come cambiarla (`tools/rotate-secret.sh admin_password`). Se è stata indicata una password, avvisa che
  non verrà applicata. Il blocco che gira sulla VPS dice che cosa ha fatto (tenuta o scritta), e il PC
  consegna una password solo se è stata scritta; se il blocco dovrebbe scrivere e non ha niente da
  scrivere, si ferma invece di scrivere l'impronta di una password vuota. Le prove eseguono i due
  blocchi estratti dal `deploy.sh` vero.
- **`deploy.sh --apply` riscrive gli indirizzi dei connettori quando accende l'ingresso.** Chi
  installava senza ingresso e lo accendeva dopo, dal pannello, restava col file degli indirizzi scritto
  all'installazione, col ripiego `http://<IP>:8080` che claude.ai rifiuta. Trovato nel collaudo del
  20/12/2026. Ora, se l'URL pubblico è `https`, `--apply` scrive un file nuovo con gli indirizzi giusti
  (o li mostra, davanti a un terminale). Il segreto non viaggia dalla VPS: lo prende dal file
  dell'installazione su questo PC, e solo da uno che nomina questa VPS, perché con più installazioni il
  più recente potrebbe essere di un'altra macchina. E consegna solo se quel segreto è ancora quello
  della VPS: la VPS manda un'impronta corta (16 caratteri di SHA-256) e il PC la confronta, così dopo
  una rotazione del segreto non si consegnano indirizzi vecchi. Se non lo trova, o è cambiato, dice
  come sono fatti gli indirizzi e dove sta il segreto.

## [0.98.56] — 2026-12-20

### Corretto
- **Il bot Telegram raggiunge di nuovo nb1777, attraverso il gateway** (regressione della 0.98.54, voce
  `H117`). La separazione delle reti ha messo il bot sulla rete del solo gateway, ma il bot chiamava
  ancora nb1777 per nome, e quel nome dalla sua rete non si risolve. Da allora le notifiche di nb1777
  (sessione Google scaduta, canonico, promemoria) restavano in coda senza arrivare, `/start` rispondeva
  sempre «Auth NotebookLM mancante» anche col profilo caricato, e il bottone «✓ Fatto» dava errore.
  Visto in produzione il 20/12/2026 nei registri del bot. Il collaudo dello stesso giorno era senza
  bot, e nessuna prova guardava chi chiama chi. Ora il gateway ha tre rotte interne per il bot (lo
  stato del profilo, la coda degli avvisi, l'ack), con la stessa guardia di `/internal/notifications`
  (indirizzo interno, poi segreto, poi 404), e le inoltra a nb1777. Ognuna ha la sua destinazione
  fissa, quindi da questa strada non si raggiungono le altre rotte interne di nb1777 (il profilo
  Google, gli artefatti). Il bot non torna sulla rete di nb1777: legge messaggi da Telegram, ed è
  proprio la separazione che `H117` voleva. Una prova nuova legge ogni indirizzo di un servizio interno
  nel codice e nell'ambiente di compose e pretende che chi lo scrive abbia una rete in comune con lui:
  sul codice di prima era rossa proprio sul bot. **Per chi ha già installato:** basta l'aggiornamento.
  Il campo del bot `NLM_INTERNAL_BASE` diventa `NB1777_VIA_GATEWAY` (nessun file del prodotto lo
  impostava). **Limite dichiarato:** le tre rotte usano il segreto del gateway, che il bot aveva già:
  la cura non gli dà niente di nuovo, e anzi il bot raggiunge nb1777 solo per quei tre percorsi. Un
  segreto suo, valido solo per queste rotte e per la coda degli avvisi del gateway, arriverà con la
  seconda difesa di `H117`.

### Documentazione
- **Frasi dei documenti superate dal codice, trovate da una lettura esterna del repo.** Il
  README diceva ancora che i servizi interni stanno su una sola rete `internal: true`: dalla
  0.98.54 ne hanno una ciascuno, condivisa col solo gateway, e nb1777 e il bot hanno anche
  un'uscita (`H117`). Il collaudo su Debian 12 rimandava a `docs/collaudi/`, che non lo contiene:
  sta in `docs/COLLAUDO-VERGINE.md`; e mancava il collaudo del 20/12. Il README italiano elencava
  9 pagine inglesi su 18, e quello inglese mandava alla versione italiana di cinque pagine che
  hanno la traduzione. `docs/UPDATE.md` taceva lo snapshot più recente, che la potatura tiene
  sempre come punto di ritorno (lo diceva già `docs/BACKUP-RESTORE.md`). `SECURITY.md` diceva che
  la firma cosign protegge «chi installa»: protegge chi aggiorna, perché gli installer scaricano
  per tag e la catena verificata comincia dal primo update (`H22`, parziale).

## [0.98.55] — 2026-12-20

### Sicurezza
- **Immagine `caddy-dns01` (feature opzionale): `golang.org/x/net` alzato alla 0.64.0.** La
  scansione delle immagini pubblicate della 0.98.54 ha trovato nel binario di Caddy due
  vulnerabilità di `x/net` 0.62.0, corrette nella 0.64.0 (`CVE-2026-97044`, un DoS con nomi DNS
  troppo lunghi; `CVE-2026-97047`, un backend che manda moltissimi trailer). La voce era già
  nell'elenco `ALZATI`: cambia solo la versione. Misurato sul PC il 20/12/2026: il binario porta
  `x/net` 0.64.0 e `compress` 1.20.2, e Trivy sull'immagine costruita trova 0 vulnerabilità con
  una correzione disponibile.

## [0.98.54] — 2026-12-20

### Sicurezza
- **Ogni servizio interno sta su una rete sua, condivisa col solo gateway** (voce `H117`, media,
  parziale). Archivio, notebook, OCR, `ingest` e il bot stavano tutti sulla rete interna
  `backend`, e nb1777 e il bot condividevano anche l'uscita su Internet: siccome i servizi interni
  non controllano chi li chiama, un contenitore compromesso raggiungeva gli altri servizi, archivio
  compreso, senza OAuth. Ora ci sono quattro reti
  interne (archivio, notebook, OCR con `ingest`, bot), ciascuna col gateway, e due uscite, una per
  nb1777 e una per il bot. `backend` ed `egress` restano per i plugin. Una prova tiene la tabella
  di chi sta dove, anche con gli overlay di produzione. Resta da aggiungere la seconda difesa,
  scelta dal proprietario insieme a questa: un segreto per destinazione, che l'aggiornamento crea
  se manca. Registro: 118 voci, 12 parziali. **Per chi ha già installato:** l'aggiornamento crea
  le reti nuove e ci sposta i contenitori; la rete `backend` resta, per i plugin. Provato su una
  macchina a ore il 20/12/2026: update, chi raggiunge chi (18 prove su 18) e rollback.
- **Immagine `caddy-dns01` (feature opzionale): `klauspost/compress` alzato alla 1.20.2.** Il
  binario di Caddy 2.11.9 della base porta la 1.20.1, con una vulnerabilità che un input zstd
  costruito apposta usa per un denial of service (`CVE-2026-116591`, segnalata da Trivy il
  15/12/2026). Il modulo entra nell'elenco `ALZATI` della build, lo stesso meccanismo della
  #717: la build si ferma se la base lo porta già uguale o più nuovo, e se il binario costruito
  non porta la 1.20.2. Misurato sul PC il 20/12/2026: base 1.20.1, binario costruito 1.20.2.
- **Il registro di audit non si svuota più da fuori** (voce `H118`, media). Il login del pannello
  (fallito o bloccato), i rifiuti della Mini App, la registrazione aperta dei client e i link
  firmati scrivevano una riga a richiesta senza il tetto al minuto degli eventi che si provocano
  senza credenziali; il freno per indirizzo, con IPv6, non frena. Siccome il registro tiene la coda,
  chi scriveva abbastanza righe spingeva fuori la storia vecchia. Ora quegli eventi hanno il tetto
  (oltre, si contano in una riga), e ogni evento di audit del gateway è classificato in una prova:
  frenato, o con credenziali; uno nuovo non classificato è un rosso. Trovato dalla prima campagna
  di ricerca alla cieca. Una prova esistente sugli eventi anonimi passava solo nella suite intera
  (lanciata da sola, era rossa anche prima): ora non dipende dall'ordine.
- **L'indirizzo del connettore non viaggia verso il login.** Con il documento di scoperta per
  percorso, un client manda in `resource` l'indirizzo del connettore, che contiene il segreto del
  gateway. Il rimando al login portava l'URL della richiesta com'era: il segreto sarebbe finito
  nella query del login e nel campo nascosto della sua pagina. Ora il ritorno si ricostruisce
  coi sei parametri che il consenso legge e, al posto di `resource`, il solo nome del servizio
  (una parola di un elenco chiuso); `scope`, dove alcuni client ripetono lo stesso indirizzo,
  non viaggia. Lo stesso nome, e non `resource`, sta nel modulo della pagina di consenso.
  `/authorize`, `/token` e il documento di scoperta di un connettore rispondono con
  `Cache-Control: no-store`. **Che cosa resta, dichiarato:** la richiesta di consenso si apre nel
  browser del proprietario, quindi l'indirizzo del connettore (col segreto) passa dalla barra
  degli indirizzi e resta nella cronologia di quel browser; è lo stesso indirizzo che il
  proprietario ha incollato nel connettore.
### Aggiunto
- **`vps1777 up`**: riavvia lo stack che c'è con gli overlay di compose delle feature
  dichiarate, per la stessa strada di `update` e `rollback`. Non scarica immagini e non cambia
  versione; prende lo stesso lucchetto di `update`; il codice d'uscita è quello di compose
  ([docs/CLI.md](docs/CLI.md)).

### Cambiato
- **La pagina di consenso mostra i permessi del solo servizio a cui punta il connettore.**
  Collegando un connettore all'archivio, la pagina offriva anche i permessi dei notebook (visto
  il 12/12/2026 col primo connettore vero su una macchina di prova). La causa stava un passo
  prima: il gateway pubblicava un solo documento di scoperta, quello della radice, mentre un
  client chiede prima quello sotto il percorso del connettore
  (`/.well-known/oauth-protected-resource/<segreto>/<servizio>/mcp`, RFC 9728); riceveva un 404,
  ripiegava sulla radice, e la pagina, non sapendo per quale servizio, li offriva tutti. Ora quel
  documento esiste, per ogni servizio dietro il gateway (quanti ne dice `GATEWAY_UPSTREAMS`, non
  due), e risponde solo a chi manda il segreto giusto e un servizio vero: ogni altro caso riceve
  il 404 di prima, identico. Quando la richiesta nomina un servizio, la pagina mostra solo le sue
  righe; dice che il connettore «punta» a quel servizio solo se l'indirizzo arrivato è davvero
  quello di un connettore di questo gateway, segreto compreso, e altrimenti dice che è
  l'applicazione a nominarlo (un link di consenso scritto a mano non deve sembrare verificato).
  Per un altro servizio si collega un altro connettore, col suo indirizzo. Quando
  non ne nomina nessuno (un client che manda la radice), le mostra tutte, un gruppo per servizio.
  Niente è già segnato, come prima. Un connettore già legato a un servizio che ne nomina un
  altro non ha niente da autorizzare: la pagina lo dice e non offre «Autorizza» (autorizzando,
  il connettore non si collegherebbe comunque). Chi usa il documento di scoperta di un
  connettore lascia una riga nell'audit (`proxy_scoperta_servizio`, col nome del servizio), con
  il tetto di 60 righe al minuto degli eventi che si provocano senza un gettone. Le righe dei
  permessi prendono tutta la larghezza della scheda
  (stavano in una colonna di 160 pixel e andavano a capo ogni tre parole).
  **Che cosa non cambia:** restringere non concede niente. Il nome del servizio lo dichiara il
  client; decide il proprietario, e a far rispettare il legame restano la scheda del connettore
  e il proxy. **Per chi ha già installato:** i connettori già collegati continuano a funzionare
  senza rifare niente.
- **`/token` rifiuta una richiesta fatta per un altro servizio.** Se `resource` nomina un
  servizio diverso da quello per cui vale il connettore, la risposta è `invalid_target`
  (RFC 8707), allo scambio del codice e al rinnovo (dove il refresh non viene consumato). Chi
  manda la radice, o niente, passa come prima: è ciò che fanno i connettori collegati finora.

### Corretto
- **`deploy.sh --apply` riavvia con gli overlay delle feature dichiarate.** Dopo un salvataggio
  dal pannello `--apply` riavviava componendo a mano «compose.yaml + ingresso»: il contenitore
  dei backup restava fuori dal modello (compose lo segnalava come orfano), e con `caddy-dns01`
  Caddy sarebbe stato ricreato senza la sua configurazione (visto su una macchina di prova il
  12/12/2026; il caso di Caddy è letto, non provato dal vivo). Ora chiama `vps1777 up` sulla
  VPS, senza una copia sua della regola. Se la CLI sulla VPS è di una versione che non ha quel
  comando: senza overlay dichiarati riavvia col comando di prima e lo dice; con overlay
  dichiarati si ferma **prima di scrivere qualunque cosa** e chiede di aggiornare la VPS. Un
  `vps1777 up` che fallisce ferma `--apply` col motivo: nessun ripiego che nasconda il guasto.
  La chiave Tailscale, che è monouso, esce da `pending.json` appena è stata usata: un secondo
  `--apply` non la ripresenta. L'aiuto della CLI si legge dalla cartella del repo, come ogni
  altra chiamata: con un operatore che non si chiama `vps1777`, da fuori tornava vuoto.
  **La finestra da sapere:** `vps1777 up` arriva con questa release. Finché la VPS non l'ha
  installata (a mano con `vps1777 update`, o con l'aggiornamento automatico, che prende una
  release solo dopo 48 ore), un `--apply` lanciato da un `deploy.sh` più nuovo contro una VPS
  che ha `backup` fra le feature (è nei default) si ferma prima di scrivere e chiede di
  aggiornare la VPS: aggiornarla, poi rilanciare.
- **`deploy.sh --apply` tiene il nome del nodo Tailscale.** Usava il nome impostato sul PC o il
  default `vps1777`, non quello scritto nel `.env` della VPS: chi aveva installato con un altro
  nome e poi salvava una chiave dal pannello si ritrovava il nodo rinominato e l'indirizzo
  pubblico cambiato. Ora vale il nome della VPS; `TS_HOSTNAME` sul PC vince solo se impostato,
  e se è diverso `--apply` lo dice prima di rinominare e, quando il nodo ha preso il nome nuovo,
  lo scrive nel `.env` della VPS: un `--apply` successivo da un PC senza la variabile non lo
  riporta più al nome vecchio. I due valori letti dal `.env` della VPS
  (nome e feature) passano dal controllo di forma prima di entrare in un comando.
- **Il pannello mostra la sonda giusta subito dopo l'installazione.** `deploy.sh` rilancia il
  controllo quando l'ingresso è configurato (a fine installazione e dopo `--apply`): il primo
  controllo gira prima che Tailscale sia installato, e ciò che scriveva restava nel pannello
  fino al giorno dopo.
- **`/admin/setup` non salva un valore che non ha la forma del campo.** Su una macchina di prova
  il gestore delle password del browser ha compilato da sé «Tailscale auth-key» con la password
  dell'admin e «TELEGRAM_OWNER_ID» con l'email (12/12/2026): un «Salva» distratto avrebbe scritto
  la password in chiaro in `onboarding/pending.json`, dove resta fino a `deploy.sh --apply`. Ora
  i quattro campi dicono al browser che non sono credenziali (`autocomplete`, e sui due campi
  segreti `data-1p-ignore`, `data-lpignore`, `data-bwignore` per i gestori più diffusi), e il gateway
  rifiuta ciò che non ha la forma attesa, con le stesse forme che `deploy.sh` controlla prima di
  usare quei valori (una prova le tiene uguali). Se un campo è sbagliato non si salva niente, e
  ciò che era già in attesa resta com'era. Al salvataggio successivo, un valore già in attesa
  che non ha la sua forma (scritto prima di questo controllo) si scarta invece di essere
  ricopiato con una scadenza nuova; l'audit ne dice il solo nome (`onboarding_pending_scartati`).
  Il messaggio dice quale campo e che forma ci si
  aspetta; il valore rifiutato non compare né nel messaggio né nell'audit (evento
  `onboarding_pending_rifiutato`, coi soli nomi dei campi). I due campi segreti sono campi di
  testo per il browser, mascherati a schermo (`-webkit-text-security`): nel collaudo del
  20/12/2026, con `type="password"`, il gestore delle password di Chrome proponeva di salvare la
  chiave di Tailscale come password del sito, e gli attributi qui sopra non lo fermano. Una prova
  lega la maschera alla politica dei contenuti dell'admin, che deve ammettere lo stile in linea.
  **Il compromesso, detto:** un campo di testo può finire nella cronologia dei moduli del browser
  (`autocomplete="off"` di solito lo evita, non ovunque); le tastiere del telefono possono
  imparare ciò che ci si scrive (`autocapitalize` e `autocorrect` spenti frenano Safari, non
  Gboard); dove `-webkit-text-security` manca (Firefox prima della 114) il valore si vede, e un
  lettore di schermo lo legge. Nessuno dei tre è peggio della chiave salvata come password del
  sito.
  Il messaggio di conferma conta al singolare («1 valore salvato»). **Che cosa non è provato:** che
  ogni gestore di password lasci stare i campi; per questo il controllo vero resta il rifiuto.
  **Un limite del rifiuto:** `TELEGRAM_OWNER_ID` accetta da 1 a 20 cifre, quindi una password
  fatta di sole cifre passerebbe. Un errore di scrittura non mette più il suo testo
  nell'indirizzo del rimando: va nell'audit (`onboarding_pending_write_err`).
- **Una versione di prova esce con i suoi allegati** (`release.yml`). Il repo ha le release
  immutabili, e GitHub accetta allegati solo prima che una release sia pubblicata; dalla versione
  3.0.5 dell'azione che crea la release, una prerelease nasceva già pubblicata e il pacchetto con
  `SHA256SUMS` veniva rifiutato: `vps1777 update --version` non poteva installarla. Le stable non
  erano toccate. Ora ogni release nasce in bozza, i quattro allegati si rileggono, e solo dopo la
  release si pubblica (una stable come «latest», una prerelease mai). Trovato preparando un
  collaudo su una macchina a ore.
### Documentazione
- **La dichiarazione dello standard 1777 dice i due ascolti HTTP che mancavano**
  (`applicabilita.yml`): l'installer grafico serve la sua pagina su 127.0.0.1, e lo strumento
  delle schermate fa da finto nb1777 su 127.0.0.1 (componente suo, `schermate`, perché gli
  strumenti di `tools/` non ascoltano in rete). Li trova il rilevatore che arriva con lo standard 0.8.

### Documentazione
- **La dichiarazione dello standard 1777 dice due superfici che mancavano** (`applicabilita.yml`):
  l'OCR ascolta HTTP (con il server della libreria standard, sulla rete interna) e nb1777 manda
  le domande a un modello linguistico (NotebookLM, attraverso la sua riga di comando). Le ha
  trovate una lettura del codice, non i rilevatori; con lo standard che arriva, il rilevatore
  di HTTP vede anche quel server, e senza questa riga la dichiarazione sarebbe in contraddizione.

## [0.98.53] — 2026-12-20

### Sicurezza
- **La verifica della Mini App non risponde più 500 a un `hash` con un carattere non ASCII**
  (voce `H116`, bassa). Il confronto della firma usava `hmac.compare_digest` su due stringhe, che
  con un carattere non ASCII solleva un'eccezione; il campo `hash` lo sceglie chiunque, prima di
  ogni credenziale. Il confronto falliva comunque chiuso (nessun accesso), ma ogni richiesta così
  era un errore interno e una traccia nel registro, invece del 401 di una firma che non torna. Ora
  il confronto è sui byte. Era la stessa cura già fatta in sei posti, un posto alla volta: una
  prova nuova cerca ogni `compare_digest` nel codice dei servizi e li vuole tutti sui byte, con
  `surrogatepass` (il JSON ammette un surrogato solitario). Allo stesso modo il confronto
  dell'impronta della password nel pannello, il PKCE, il segreto del proxy e, in nb1777, la
  conferma delle cancellazioni e i link firmati: lì un surrogato negli argomenti di uno strumento
  faceva cadere la verifica con un errore invece del rifiuto. Registro: 116 voci, 101 chiuse.
  **Per chi ha già installato:** niente da rifare. I byte cambiano solo per un surrogato
  solitario, che prima faceva cadere tutto: i gettoni di conferma, i link firmati e gli scambi
  PKCE già in corso restano validi, e i refresh token salvati non sono toccati.

### Cambiato
- **Il rosso dei controlli del repo dice quale requisito prova e come si cura.** Lo standard 1777
  (LEG-02) chiede che un controllo che va rosso nomini l'id del requisito e abbia una riga che
  comincia con «cura:». Il riscontro del 19/12/2026 trovava sei comandi senza: il registro dei
  rilievi (`security/check_findings.py`, VER-05), la complessità (`tools/complessita.py`, QUA-04),
  il gate dei segreti (`security/check_no_leaks.py`), ruff e due classi di `tools/scanner.sh`
  (VER-08). Ora ognuno le ha; nella complessità ogni rosso ha la sua cura, perché ognuno chiede una
  strada diversa. Ruff, che non scriviamo noi, passa da `tools/analisi-codice.sh`, che aggiunge le
  due righe al suo rosso: lo lanciano la dichiarazione, `tools/check.sh` e la CI, così il rosso è
  lo stesso dappertutto. La voce H53 del registro, che provava i percorsi di ruff sulla riga della
  CI, ora li prova nello script (nota datata nella voce). Una prova fa diventare rosso ognuno dei
  sei e legge l'uscita con la stessa espressione dello standard.

### Aggiunto
- **Il registro dei tempi delle segnalazioni di sicurezza** (`security/tempi-segnalazioni.yml`).
  SECURITY.md promette di confermare una segnalazione privata entro 48 ore, ma nessuno lo
  registrava: una promessa sul tempo che non si può verificare. Ora ogni segnalazione ha una voce,
  con l'id dell'advisory, quando è arrivata e quando è stata confermata (niente del suo contenuto).
  Una prova va rossa se una conferma è oltre le 48 ore, se manca da più di 48 ore, o se il numero
  del registro e quello di SECURITY.md si separano. Al 20/12/2026 il registro è vuoto: nessuna
  segnalazione privata è mai arrivata. Prepara il requisito SIC-18 dello standard 1777.

### Documentazione
- **Otto pagine in più in inglese**: `docs/en/` ha ora anche PLUGINS, ONBOARDING, MINIAPP, INGRESS,
  OPS, SECRETS, NB1777 e TROUBLESHOOTING, che erano «in coda di traduzione». Come le altre, la CI le
  tiene allineate all'italiano (stessa struttura, impronte nel manifest). Le pagine inglesi che
  rimandavano all'italiano per queste otto ora rimandano alla traduzione, e la tabella dei documenti
  del README inglese ha i link. Restano solo in italiano, per scelta scritta nel manifest, il
  glossario, il metodo del registro delle funzioni e i tre documenti di lavoro.

### Documentazione
- **Il glossario dice che cos'è un codice come `H56`**: una voce del registro dei rilievi di
  sicurezza, `security/findings.yml`. I documenti citano queste voci, e chi legge da fuori non
  aveva un posto dove scoprirlo.

### Aggiunto
- **Il bollino dello standard 1777, scritto da un workflow e non a mano.** A ogni push su main e
  ogni lunedì `.github/workflows/standard-bollino.yml` misura vps1777 con lo strumento dello
  standard e pubblica lo SoA, cioè la tabella requisito per requisito, e il bollino sul ramo
  `1777-bollino`; il README punta lì. Lo standard è ancora privato: il workflow lo clona a un tag
  fissato con una chiave di sola lettura, solo da main e mai per una pull request. La
  dichiarazione `applicabilita.yml` passa dallo standard `1777-0.3` al `1777-0.7`; misurato prima
  con lo strumento della 0.7.3: gli unici rossi erano i due del bollino, che questo cambiamento cura.
- **Il bollino misura anche la complessità e il ciclo backup → restore.** Alla prima corsa
  (19/12/2026) il workflow non aveva `ruff` né `age`, e due righe uscivano «non misurate» invece
  che coperte; ora li installa, a versioni fissate (un aggiornamento di uno strumento non cambia
  il bollino senza un commit).

### Documentazione
- **Il modello delle minacce è un documento a sé** ([docs/THREAT-MODEL.md](docs/THREAT-MODEL.md),
  con la traduzione inglese). Dice da chi vps1777 si difende (A2: un criminale motivato o una
  persona interna, non un avversario con le risorse di uno Stato), che cosa difende, da dove si
  entra e, soprattutto, che cosa NON protegge, con una parte in parole semplici per chi lo usa.
  Fra le cose non protette c'è una che i documenti non dicevano: i contenuti che archivio e
  notebook consegnano a un agente possono portare istruzioni scritte per ingannarlo, e vps1777
  non le filtra. Il dettaglio delle difese resta in `SECURITY.md`. La dichiarazione
  `applicabilita.yml` nomina il documento e non porta più l'avversario sulla classe del repo.

### Manutenzione
- **Dependabot non prova più a portare `httpx` oltre ciò che il bot può usare.** L'esecuzione
  settimanale per le dipendenze Python era rossa: `python-telegram-bot` (la 22.8, l'ultima)
  ammette `httpx` fino alla 0.28, e la proposta di salire alla 0.29 anche nel bot non si
  risolveva. Il bot ha ora un blocco suo in `.github/dependabot.yml`, dove i minor di `httpx`
  non si inseguono (le patch sì); gli altri servizi, già alla 0.29, restano come prima. Una
  prova tiene l'eccezione nel solo blocco del bot.

## [0.98.52] — 2026-12-13

### Sicurezza
- **Il filtro dei registri del gateway toglie i segreti anche dalla traccia di un'eccezione
  (`H115`).** Il filtro riscriveva il messaggio di ogni riga; la traccia di un'eccezione la
  aggiunge dopo chi formatta la riga, e usciva com'era. Un'eccezione non gestita il cui testo
  portasse l'indirizzo della richiesta avrebbe lasciato nei registri del contenitore il segreto
  del gateway (sta nel percorso) o il gettone di un link firmato. Non abbiamo trovato un punto
  del gateway in cui oggi un'eccezione non gestita lo fa, e non l'abbiamo cercato a fondo: è la
  stessa regola applicata a tutta la riga, come il bot fa già col suo token. Ora la traccia, e
  la pila chiesta con `stack_info`, passano dalla stessa redazione del messaggio; una traccia
  che non si riesce a formattare non esce.
- **Un gettone di caricamento malformato non finisce più nei registri (`H115`).** Il gettone
  di `/carica/<gettone>` va al servizio dei notebook in un'intestazione. Con un «a capo»
  dentro, la libreria HTTP rifiuta l'intestazione e nel testo dell'errore ripete il valore; il
  gateway scriveva quel testo nei registri, e un gettone buono seguito da `%0A` ci restava,
  ancora valido. Per farlo bisogna già avere il gettone, che vale quindici minuti. Ora un
  gettone che non ha la forma di un gettone è rifiutato con 403 prima di partire, e il rifiuto
  si annota nell'audit senza il valore.

### Corretto
- **Una potatura dell'audit che fallisce non si ritenta più a ogni evento.** Potare vuol dire
  leggere il registro intero. Finché la potatura falliva (un file provvisorio che non si
  toglie, il disco pieno) la si ritentava a ogni riga scritta: ogni richiesta al gateway pagava
  una lettura completa di un file che intanto cresceva, e i registri del contenitore prendevano
  una riga d'avviso per evento. Ora fra due tentativi falliti passa almeno un minuto; il conto
  dei tentativi in `/admin/audit` conta i tentativi, non gli eventi. Alla prima potatura
  riuscita l'attesa si toglie. Gli eventi continuano a essere scritti come prima.

## [0.98.51] — 2026-12-13

### Corretto
- **Una potatura del registro di audit che fallisce si vede nel pannello.** Se il registro non si
  riesce a potare (un file provvisorio che non si toglie, il disco pieno), ogni evento riprova e
  fallisce: finora restava solo una riga nei registri del contenitore, e il registro cresceva
  senza che nessuno lo sapesse. Ora `/admin/audit` dice da quando non viene potato, quanti
  tentativi sono falliti e perché; il segno si toglie alla prima potatura riuscita. Gli eventi
  continuano a essere scritti: è una voce a parte dalle scritture fallite.
- **Il pannello non mostra più il verde quando la sorveglianza esterna non c'è.** Dopo
  `deploy.sh` con ingresso Tailscale, `/admin/setup` diceva del Funnel «non applicabile: questo
  ingresso non pubblica su Internet», col pallino verde, fino al controllo del giorno dopo
  (visto su una macchina di prova il 12/12/2026): il primo controllo gira prima che Tailscale
  sia installato, e la sonda non distingueva «niente da sondare» da «dovrei sondare e non so
  dove». Ora per l'ingresso Tailscale senza un nome pubblico né `PUBLIC_BASE` la sonda dice
  «NON SORVEGLIATO», come già faceva per i proxy in contenitore senza indirizzo; il file che il
  pannello legge porta un campo in più (`sorvegliato`), e il pannello lo mostra come avviso,
  non col verde. Un ingresso mai configurato resta un avviso nel pannello. Ma se un controllo
  precedente aveva un indirizzo sorvegliato e ora non c'è più (Tailscale si è scollegato,
  l'indirizzo è sparito dal `.env`), parte **un messaggio su Telegram, una volta**, e un altro
  quando la sorveglianza torna: il pannello sta dietro quell'ingresso e non potrebbe dirlo. Non è
  una caduta dichiarata e non ferma un aggiornamento: non si sa se il servizio sia giù, si sa che
  nessuno lo guarda più da fuori. **Che cosa
  resta:** subito dopo `deploy.sh` l'avviso c'è finché non gira il controllo successivo (il
  rilancio del controllo a fine installazione arriva con la cura di `deploy.sh --apply`).
- **Installatore grafico, due testi.** La pagina diceva di riaprire «127.0.0.1:8777» anche
  quando la porta era un'altra (`VPS1777_INSTALLER_PORT`): ora scrive l'indirizzo da cui è
  servita. A installazione finita il riquadro restava intitolato «Installazione in corso…».

- **I file provvisori del registro di audit nascono chiusi.** La potatura per età e il taglio per
  dimensione riscrivono il registro in un file provvisorio e poi lo rinominano: quel file nasceva
  coi permessi dell'umask, e dopo la rinomina l'audit restava con quei permessi invece dei suoi.
  Ora i tre punti in cui l'audit si riscrive (potatura, taglio, ripulitura dai segreti) usano la
  stessa apertura: il provvisorio nasce a 600 e prende permessi e proprietario dell'audit prima
  di sostituirlo. Nel prodotto com'è installato il registro sta in una cartella del solo
  gateway: la cura toglie la dipendenza dall'umask.
- Una prova lega il motivo `gettone_scaduto` dell'audit alla frase che la libreria dei gettoni
  installata dice davvero: se un aggiornamento la cambia, la prova cade invece di far finire in
  silenzio i gettoni scaduti fra i «non validi».

### Documentazione
- **Dopo la cura di `H114` (0.98.50): lo snapshot che l'aggiornamento stesso fa prima di partire
  contiene ancora le righe del registro com'erano**, perché è preso prima della ripulitura. È in
  chiaro sul disco della VPS e si cancella da sé dopo due versioni. Chi ha un motivo per ruotare
  il segreto del gateway (vedi la voce della 0.98.50) lo tenga presente: detto in `docs/SECRETS.md`.
### Aggiunto
- **Il brief della campagna alla cieca di dicembre 2026** (`security/campagne/2026-12-brief.md`):
  che cosa si misura (quanti guasti di sicurezza piantati di nascosto trova una revisione fatta
  leggendo il codice, e quante delle sue segnalazioni sulla copia pulita sono vere), su quale
  perimetro, con quali ruoli, e che cosa conta. Entra nel repo prima che la ricerca cominci, con
  l'impronta dell'elenco dei guasti: il metro non si sceglie dopo aver visto i risultati.
  L'elenco, il resoconto e una prova per ogni guasto entreranno alla chiusura.

## [0.98.50] — 2026-12-13

### Sicurezza
- **Il segreto del gateway non finisce più nel registro di audit** (`H114`). Un client che collega
  un connettore chiede il documento di scoperta sotto il percorso del connettore
  (`/.well-known/oauth-protected-resource/<segreto>/<servizio>/mcp`); quella richiesta cadeva nel
  proxy col segreto al posto del percorso, e il rifiuto veniva annotato col percorso com'era: il
  segreto, in chiaro, in un file che finisce nei backup. Valeva per ogni richiesta col segreto
  fuori posto. Ora, in tre strati: nei rifiuti del proxy, nel rinnovo con un client sconosciuto
  e nei link rifiutati l'audit riceve la forma di ciò che arriva (quanti pezzi, quanto è lungo),
  non il testo scelto da chi chiama; nel punto dove ogni evento si scrive, i segreti che il
  gateway conosce (segreto del gateway, segreto di archive-mcp, chiave di firma, token del bot,
  chiave della Mini App) si sostituiscono con `***`, con la stessa funzione del filtro dei
  registri, che ora li conosce tutti e cinque; e le righe già scritte si ripuliscono.
  **Per chi ha già installato:** al primo avvio dopo l'aggiornamento il gateway rilegge il
  registro e ripulisce le righe che contengono un segreto di oggi o la forma di un gettone; lo
  dice con l'evento
  `audit_segreto_tolto` (in `/admin/audit`) e con una riga nei registri del contenitore. **Che
  cosa resta:** i backup e gli snapshot pre-update fatti prima dell'aggiornamento contengono le
  righe com'erano (gli snapshot sono in chiaro sul disco della VPS, e si cancellano da sé dopo
  due versioni); un segreto già ruotato in passato resta nelle righe vecchie fino alla potatura
  per età. **Quando conviene ruotare:** se qualcun altro può aver letto il disco della VPS o un
  backup, o se usi il gateway con `OAUTH_REQUIRED=false`, dove il segreto è l'unica chiave:
  `./tools/rotate-secret.sh gateway_secret` (cambia gli indirizzi dei connettori, che vanno
  ricollegati). Con OAuth acceso, che è il default, il segreto da solo non apre niente.
  Visto su un'installazione vera: otto righe in sette settimane. Provato con le rotte e
  l'audit veri: la prova che manda il segreto in ogni posto di ogni rotta dell'applicazione era
  rossa sul codice di prima; venticinque mutazioni della cura, tutte viste. In `audit_health` c'è lo
  stato della redazione (quanti segreti toglie, quali sono troppo corti per essere tolti).

### Documentazione
- `docs/COLLAUDO-VERGINE.md`: le prove del 12/12/2026 fatte dopo il rilascio della 0.98.49 su due
  macchine vere: l'installatore grafico, il ripristino su una macchina diversa da quella del
  backup, l'aggiornamento dalla 0.98.48, e dal vivo la pagina di consenso, un connettore di sola
  lettura, la revoca e il cambio della password. Con l'elenco dei difetti trovati e non ancora
  curati.

## [0.98.49] — 2026-12-12

### Sicurezza
- **Tailscale si installa dal repository firmato del fornitore, con la chiave fissata**
  (`H113`). `deploy.sh` e l'installatore grafico lo mettevano sulla VPS eseguendo da root lo
  script che il fornitore serve in quel momento (`curl … | sh`): era l'unico pezzo
  dell'installazione non fissato, e non era scritto da nessuna parte. Ora
  `tools/tailscale-installa.sh` scarica la chiave dei pacchetti, la confronta con l'impronta
  registrata (misurata da noi), aggiunge il repository apt con `signed-by` e installa il
  pacchetto; una chiave diversa ferma tutto prima di aggiungere il repository. `setup.sh` e la
  guida indicano lo stesso strumento. Vale per le installazioni nuove: dove Tailscale c'è già
  non si tocca niente. La voce è stata nel registro come aperta prima della cura.
  Provato in un contenitore Debian contro il repository vero (installa la 1.106.4; con una
  chiave diversa rifiuta) e, il 12/12/2026, su una macchina vera Debian 13: lo strumento da
  solo e `deploy.sh` intero fino al Funnel (`docs/COLLAUDO-VERGINE.md`). Se lo strumento si ferma, l'installatore grafico lo dice e non
  prosegue col login: una prova nuova esercita questa fermata con la VPS finta
  (`test_installer_tailscale_fermata.py`). Resta: ci si fida della chiave registrata, e se il fornitore la
  ruota l'installazione di Tailscale si ferma finché l'impronta non viene aggiornata.

### Modificato
- Dipendenze: `notebooklm-mcp-cli` 0.16.9 → 0.16.10 in tutti i punti dove la versione è scritta (pin,
  lock, messaggi, documenti): a monte sono solo correzioni, fra cui l'accesso con Chrome che non resta
  più appeso all'avvio. `pydantic-settings` 2.16.3 → 2.16.4 nei quattro servizi (lettura dei segreti più
  stretta), `authlib` 1.9.10 → 1.9.11 in gateway e nb1777-mcp, `bcrypt` 5.0.0 → 5.1.0 nel gateway. La
  proposta automatica (#750) portava la versione di `notebooklm-mcp-cli` nel solo pin, e la prova che
  confronta il pin coi messaggi faceva rosso: è il suo mestiere.
- Prova nuova: un hash della password del pannello scritto da una versione precedente di `bcrypt`
  (e uno della famiglia `$2a$`) si verifica ancora con la versione installata. Le altre prove creano
  e verificano gli hash con la stessa versione, quindi un aggiornamento che non leggesse più quelli
  vecchi le lasciava verdi.

## [0.98.48] — 2026-12-06

### Aggiunto
- **`vps1777 unit-installa`**: il comando del dopo un ripristino. Su una macchina nuova, dopo
  clone, restore e avvio, rimette la CLI in `/usr/local/bin` e le unit systemd, che prima
  tornavano solo se un `update` installava davvero una versione (e tre restavano spente). Non
  tocca stack, `.env`, dati. Ripara e non reimposta: una unit che c'era resta accesa o spenta
  com'era. Si ferma prima di toccare qualcosa se le unit installate appartengono a un'altra
  cartella del prodotto, se la CLI o le unit della cartella hanno modifiche non committate, da
  root, o senza un terminale a cui chiedere la password di sudo. **Provato solo con sudo e
  systemd finti: su una macchina vera non è ancora stato eseguito.**
- **`tools/collaudo-resti.sh`**: dopo una disinstallazione conta che cosa è rimasto di vps1777
  sulla macchina (container, volumi e reti del progetto, immagini, unit systemd, CLI,
  segnatempo dei timer, file coi segreti in chiaro) e dice con quale comando si toglie. Tre
  esiti: niente, qualcosa, non ho potuto guardare. La chiave privata dei backup non la conta
  come resto. Provato con una macchina finta e un progetto compose di prova; su una macchina
  vera non ancora.

### Documentazione
- `docs/COLLAUDO-VERGINE.md`: un passo nuovo, «Il ritorno», con le tre strade che il collaudo
  non percorreva (ritorno alla versione di prima coi dati, ripristino dopo un disastro su un
  albero nuovo, disinstallazione col conto di ciò che resta), e l'esito delle prove del
  06/12/2026.

## [0.98.47] — 2026-12-06

### Sicurezza
- Gateway: nella riga d'audit di una chiamata a uno strumento (`proxy_tool`) il **nome non è
  più testo libero del client**. Si scriveva com'era, troncato a 80 caratteri: una frase messa
  al posto del nome finiva nel registro. Ora di `archive` e `nb1777` si scrive solo uno
  strumento vero del servizio, di un upstream aggiunto da chi installa solo ciò che ha la forma
  di un nome; il resto diventa `sconosciuto`. Per i rifiuti era già così dalla 0.98.45.
- Dipendenze: `filelock` da 4.2.12 a 4.3.3 nei lock di `archive-mcp` e `nb1777-mcp` (dipendenza
  indiretta). Il 06/12/2026 lo scanner ha cominciato a segnalare 26 avvisi sulla 4.2.12, tutti
  corretti dalla 4.3.0.

### Corretto
- **`vps1777 rollback --with-data` non funzionava dalla 0.98.13** (24/11/2026), e nessuna
  prova lo percorreva. `tools/restore.sh`, quando riceve una cartella di snapshot pre-update,
  leggeva un `MANIFEST.txt` che lì non c'è: lo script si chiudeva in silenzio subito dopo
  «Snapshot trovato», a stack fermo. Lo stesso passo serve al ritorno automatico dopo una
  migrazione che ha toccato i dati: lì lo stack tornava su, ma coi dati non ripristinati.
  L'ha trovato il 06/12/2026 il primo ritorno indietro coi dati fatto su una macchina vera.
  Ora `restore.sh` legge il manifest solo se c'è, e la prova del ciclo backup e ripristino
  percorre anche lo snapshot, con gli argomenti che usa la CLI.
- **Un passo fallito del rollback manuale non lascia più lo stack spento.** L'errore saliva
  fino in cima: stack giù, il `.env` già alla versione di prima e lo stato ancora a quella
  nuova, tanto che un secondo tentativo non trovava più lo snapshot. Ora ogni passo fra lo
  spegnimento e la riaccensione è protetto, come nel ritorno automatico dal 21/11: lo stack
  viene rialzato comunque e il comando esce 2 dicendo quale passo è fallito (nello storico:
  `passi_falliti`). Se sono falliti i dati stampa la riga esatta per ripristinarli da quello
  snapshot e avverte di non rilanciare il rollback; se non si è scritta la versione nel `.env`
  lo stato non viene scambiato e l'avviso dice che al prossimo riavvio ripartirebbe la
  versione nuova.
- Le due cure sono state provate su una macchina vera il 06/12/2026 (0.98.45 → 0.98.46 e
  ritorno, tre giri): coi dati che tornano quelli dello snapshot, e, rimettendo apposta il
  `restore.sh` di prima, con lo stack che torna su e il passo fallito detto per nome. Le parole
  nuove del rollback fatto a metà e il caso della versione non scritta nel `.env` sono provati
  solo dalle prove automatiche, non su una macchina.

- **Ripristino dopo un disastro: il gateway non poteva scrivere in `onboarding/`.** Seguendo la
  guida su una macchina nuova (clone, restore, avvio) le cartelle di lavoro non esistevano,
  Docker creava `onboarding/` come root e il gateway non ci poteva scrivere. Ora il restore
  del livello core le crea come fanno i tre installatori, e la prova del ciclo lo controlla.
  Misurato il 06/12/2026 su una macchina vera; la cura è provata dalla prova del ciclo, non
  ancora rieseguita su una macchina.

### Documentazione
- `docs/BACKUP-RESTORE.md`, «Disaster recovery», italiano e inglese: che cosa quel ripristino
  non rimette (la chiave pubblica dei backup, la CLI, le unit e i timer, `fail2ban`), perché
  non va rilanciato `setup.sh` sull'albero ripristinato, e il limite noto di chi ripristina un
  backup già dell'ultima versione. Tutto misurato su una macchina vera.
- **La «Disinstallazione» di `docs/INSTALL.md` ora nomina tutto ciò che resta.** Un lettore
  esterno (un altro modello, lanciato a mano su una macchina vuota) ha installato vps1777
  seguendo solo le due guide, e l'installazione è andata come scritto; poi l'ha smontato, e dopo
  i comandi della guida restavano due reti Docker, ~2 GB di immagini, la cartella del repo col
  `.env` e la password admin in chiaro in `~/.config/vps1777/`. Ora la sezione, in italiano e in
  inglese, dice come togliere ognuna di queste cose, avverte di non cancellare la chiave dei
  backup che sta nella stessa cartella, e spiega l'avviso che `systemctl` stampa per le unit di
  servizio. I comandi aggiunti sono stati eseguiti sulla stessa macchina dopo la prova: di
  vps1777 è rimasta la cartella del repo e una `~/.config/vps1777/` vuota.
- `docs/PRIMI-15-MINUTI.md`: dice dove si prende Docker se non c'è e che dopo averlo installato
  serve rientrare nella sessione; nello smontaggio nomina il file della password e il canale di
  aggiornamento.
- README, «Stato», italiano e inglese: la frase «validato end-to-end» ora dice che cosa la
  regge e quando. I collaudi datati sono fatti dalla riga di comando; l'installatore grafico da
  Windows nativo è stato provato a giugno 2026, senza referto, ed è una prova da rifare. L'ha
  notato un lettore esterno confrontando il README col referto del 23/11.
- `docs/OPS.md`: Portainer sta anche sulla rete `gestione` (la pagina diceva ancora «solo
  `backend`»); il tunnel SSH è stato provato su una macchina vera.
- Una prova nuova lega la sezione al codice: una rete aggiunta a un overlay o un file nuovo
  scritto in `~/.config/vps1777/` fanno rosso finché la disinstallazione non li nomina.

## [0.98.46] — 2026-12-04

Un revisore esterno (un altro modello, lanciato a mano su una copia pulita del repo pubblico) ha
confrontato README e SECURITY col codice: 46 affermazioni, 10 non sostenute per intero. Le ho
verificate una per una e sono tutte vere. Qui le cure.

### Sicurezza
- Gateway: una **registrazione OAuth mai autorizzata scade davvero dopo 24 ore** (`H111`). Veniva
  tolta solo all'arrivo di una registrazione nuova: senza, restava autorizzabile, e un link di
  consenso preparato mesi prima funzionava ancora. Ora la pagina di consenso la rifiuta e la toglie.
- Gateway: l'**audit non tiene righe oltre la retention** (`H112`). La potatura per età partiva
  solo quando il file superava i 5 MB: un registro piccolo teneva righe di qualunque età. Ora si
  fa una volta al giorno, al primo evento della giornata.

### Corretto
- **Portainer ora è raggiungibile dal tunnel SSH**, come la documentazione diceva. Stava solo
  sulla rete interna, da cui Docker non pubblica le porte (lo accetta e non lo fa, in silenzio):
  la porta 9443 sul loopback non esisteva. Ora ha anche una rete ponte da cui le connessioni verso
  Internet non tornano (i nomi esterni però si risolvono: misurato, e scritto dove serve). Il meccanismo è stato misurato con due contenitori minimi; non è stato riprovato con
  Portainer vero su una macchina.
- Sviluppo in locale (`compose.dev.yaml`): per lo stesso motivo le porte di gateway e
  archive-mcp non venivano pubblicate. L'ha trovato la prova nuova scritta per Portainer.
- README, italiano e inglese: il workflow mensile non ricostruisce le immagini, conta le
  vulnerabilità con una correzione e apre una issue; il ritorno automatico riguarda lo stack che
  non torna in salute dopo l'aggiornamento, non «qualsiasi cosa»; i segreti non passano in
  variabili d'ambiente nei file compose del prodotto, ma il codice le accetta; `X-Forwarded-For`
  è fidato dagli indirizzi privati e dal loopback, non «solo dal proxy»; detto il ripiego in
  HTTP degli installatori quando l'ingresso Tailscale non parte.
- Gateway: **un connettore revocato mentre il gateway aspetta il corpo di una richiesta non la
  fa più partire**. Il permesso si guardava all'arrivo delle intestazioni; l'attesa del corpo può
  durare due minuti, e la richiesta partiva verso il servizio a revoca già fatta. Ora si riguarda
  dopo l'attesa. Trovato dal secondo revisore esterno, sul login: l'unico rilievo di quella
  lettura, su sette promesse e nove piste.
- SECURITY: l'avviso su Telegram per un connettore nuovo viene messo in coda e arriva se il bot
  è raggiungibile; l'audit ha una riga per strumento fino a 20 per richiesta.

### Aggiunto
- Tre presìdi nati da questi rilievi: ogni grassetto della sezione «Sicurezza per design» del
  README ha un'àncora controllabile (`test_readme_grassetti_ancorati.py`); un servizio che
  dichiara `ports:` sta su una rete che può pubblicarla (`test_porte_pubblicate_davvero.py`); un
  difetto aperto scritto in un commento cita una voce del registro o una issue
  (`test_difetti_aperti_a_registro.py`).

## [0.98.45] — 2026-12-04

### Sicurezza
- Gateway: **un connettore può essere di sola lettura**. Sulla pagina di consenso, insieme al
  servizio, si sceglie che cosa il connettore può fare: solo leggere, leggere e scrivere e, per i
  notebook, un livello in mezzo, leggere e fare domande (una domanda resta nella cronologia del
  notebook e consuma quota). Niente è già segnato: finché non si sceglie una riga non si
  autorizza. Il permesso sta nella scheda del connettore e non cambia. Per un connettore
  limitato il proxy lascia passare solo l'endpoint MCP, solo i metodi del protocollo che conosce
  e solo gli strumenti di un elenco chiuso; il resto riceve un errore dello strumento. Al
  servizio arriva il corpo letto e riscritto dal gateway, non i byte ricevuti.
  **I connettori già collegati** restano com'erano, cioè in lettura e scrittura: è scritto nella
  loro scheda al primo avvio, e `/admin/connettori` lo mostra. Per averne uno di sola lettura se
  ne collega uno nuovo. Limiti dichiarati in SECURITY: l'elenco degli strumenti che il client
  vede non è filtrato, e il gateway guarda il nome dello strumento, non i suoi argomenti.
- Gateway: una **risposta già aperta si ferma quando il connettore viene revocato**. Il permesso
  si guardava solo all'ingresso della richiesta: una risposta in streaming aperta prima della
  revoca continuava a passare finché l'upstream mandava dati. Ora il proxy riguarda il
  connettore (c'è ancora? vale per questo servizio?) a ogni pezzo che passa, e se non vale più
  chiude il flusso, con esito `revocato` nell'audit. La scadenza del gettone non si guarda a
  flusso aperto: una chiamata partita con un gettone buono finisce.
- Gateway, rinnovo: per un connettore senza servizio un gettone di rinnovo già usato e
  ripresentato torna a essere trattato come riuso (la famiglia si chiude e arriva l'avviso). Nella
  0.98.44 quel caso usciva col solo invito a riautorizzare.

## [0.98.44] — 2026-12-04

### Sicurezza
- Gateway: **un connettore vale per un servizio solo**. Fino a oggi un connettore autorizzato
  per l'archivio apriva anche i notebook, e viceversa: il gettone diceva per quale client era
  stato emesso, non per quale servizio. Ora sulla pagina di consenso si sceglie il servizio, la
  scelta si scrive nella scheda del client quando il codice viene scambiato e non cambia più, e
  il proxy rifiuta con un 404 le chiamate verso gli altri servizi. Un client senza servizio non
  passa. `/admin/connettori` mostra per ogni connettore il servizio e come l'ha avuto.
  **Che cosa succede ai connettori già collegati:** al primo avvio ognuno viene legato, una
  volta sola, al servizio che ha chiamato fin lì (lo si legge dal registro di audit). Chi non ha
  mai chiamato niente, o ha chiamato più servizi, resta senza servizio: il pannello lo segnala,
  e al primo rinnovo del gettone il client viene rimandato alla pagina di consenso, dove si
  sceglie il servizio (non scatta l'allarme del gettone riusato). Se si torna alla versione precedente e si autorizza un
  connettore da lì, al nuovo aggiornamento quel connettore va ricollegato.
  Lettura e scrittura restano insieme: la distinzione è un lavoro a parte.

### Corretto
- Pannello, `/admin/connettori`: il testo diceva ancora che dopo una revoca l'accesso finisce
  entro 15 minuti. Dalla 0.98.42 finisce subito.

## [0.98.43] — 2026-12-04

### Corretto
- `docs/INSTALL.md`: chi installa con `setup.sh` deve armare il backup a mano (una chiave pubblica
  age in `tools/age-recipients.txt`); senza, il backup notturno fallisce e il primo
  `vps1777 update` si ferma al passo del backup. Prima lo diceva solo l'avviso di `setup.sh`.
- Archivio: tre letture che arricchiscono le righe già trovate (chi parla, cioè `speaker` e `voice`;
  le azioni delle righe senza testo; la finestra di testo nella ricerca per senso) trattavano ogni
  errore di SQLite come «questo archivio non ha le colonne». Con un archivio bloccato le righe
  arrivavano senza `speaker` e `voice`, e niente lo diceva. Ora `search`, `get_context`,
  `get_conversation` e `get_many` saltano quell'archivio e lo dichiarano; `search_ibrida` tiene le
  righe già scelte e aggiunge in `saltati` una voce di ramo `decorazione` che dice che cosa non
  ha letto.

## [0.98.42] — 2026-12-04

### Sicurezza
- Gateway: la **revoca di un connettore vale subito**. Dal pannello la revoca fermava i rinnovi,
  ma il gettone d'accesso già emesso restava buono fino alla scadenza (15 minuti): il pannello
  diceva «revocato» di un connettore che lavorava ancora. Ora il proxy controlla a ogni chiamata
  che il connettore per cui il gettone è stato emesso esista ancora (`client_revoked`).
  Se all'avvio l'elenco dei connettori non si riesce a leggere, nessun gettone viene accettato:
  tutti i connettori chiedono di essere riautorizzati (prima continuavano fino alla scadenza).
- Pannello: **cambiare la password chiude le sessioni già aperte**. Prima chi era dentro (anche
  con un cookie rubato, che è il motivo per cui la si cambia) restava dentro fino a 8 ore; le
  chiudeva solo la rotazione della chiave di firma, che stacca anche tutti i connettori. Ora ogni
  sessione porta un'impronta della password con cui è nata e vale finché quella è in uso; e al
  cambio il gateway chiude le sessioni di prima in modo che non tornino valide nemmeno se l'hash
  di prima viene rimesso (un rollback, un ripristino). Non chiude i connettori, che si revocano
  da `/admin/connettori`, né la Mini App, che entra con Telegram: lo script di rotazione ora lo
  dice. **Dopo questo aggiornamento il pannello chiede una volta di rientrare.**

### Cambiato
- Gateway, pagina di consenso: non mostra più «ambiti richiesti: mcp:read, mcp:write», due
  permessi che il gateway annuncia ma non scrive nel gettone e non controlla. Dice che cosa si
  concede oggi: tutti i connettori della macchina, in lettura e in scrittura. I permessi per
  servizio sono in progetto; quando esisteranno, la pagina li elencherà.
- Gateway, audit: annota che cosa un client OAuth dichiara oltre a ciò che il gateway legge (se
  indica il servizio, e quali permessi chiede), per misurarlo prima di progettare i permessi per
  servizio. Niente di ciò che il client scrive entra nel registro com'è, perché l'indirizzo di un
  connettore contiene il segreto del gateway: di `resource` si scrive la forma, di `scope` solo i
  nomi di un elenco chiuso e quante sono le altre parole. La riga si scrive solo quando chi chiede
  è riconosciuto (il proprietario sul consenso, un codice o un rinnovo validi).

### Aggiunto
- Documenti: `docs/BACKUP-RESTORE.md` dichiara gli **obiettivi di ripristino** (scelta di chi
  possiede il repo, 04/12/2026): al massimo 24 ore di dati non rigenerabili persi, al massimo 7
  giorni di archivio (rigenerabili dalle fonti), servizio di nuovo su entro 24 ore. Accanto a ogni
  numero c'è su che cosa poggia e che cosa è stato misurato: il tempo di ripristino coi dati veri
  non lo è ancora.

### Corretto
- Documenti, tre frasi che non tornavano col codice (dalla ricognizione del login del 04/12/2026):
  `SECURITY.md` diceva che la Mini App usa OAuth (verifica l'`initData` di Telegram e ha un suo
  gettone); `docs/ARCHITECTURE.md` diceva che il proxy «verifica l'audience» (lega il token al
  proprietario; l'audience non è verificata, come scrive la postilla di `SECURITY.md`); il README
  del gateway diceva che ogni email di `OAUTH_ALLOWED_EMAILS` è «admin» (al pannello entra solo
  la prima).

## [0.98.41] — 2026-12-03

### Sicurezza
- Archivio (H107): `get_session` e `get_stirpe`, senza il nome di un archivio, cercavano la
  sessione anche negli archivi riservati, e ne avrebbero dato la scheda. Dalla 0.98.38 un riservato
  si apre solo nominandolo: ora vale anche qui. Il «non trovata» nomina gli archivi non cercati e
  dice di aprirli con `db_name`. Trovato con una prova dal vivo; sulla macchina di riferimento i
  riservati non hanno schede di sessione.
- Archivio (H108): lo stesso per `get_context`, `get_conversation` e `get_many`. Senza un nome
  leggevano da ogni archivio, con la ragione che «un uuid si chiede perché lo si è già trovato»;
  ma molti uuid si calcolano da fuori (quello della scheda di una sessione dal suo id). Ora senza
  nome guardano negli archivi aperti, fotografie e riscontri compresi, e non nei riservati.
  **Cambia per chi usa i riservati:** un uuid trovato nominando un archivio riservato si rilegge
  ripassando quel nome (`db_name`; ogni risultato porta il suo `db`). Se ciò che si cerca non c'è
  e un archivio non è stato guardato, la risposta lo nomina invece di dire «non c'è».

## [0.98.40] — 2026-12-03

### Sicurezza
- Immagine `caddy-dns01` (feature opzionale): il binario di Caddy 2.11.9 portava moduli Go con una
  CVE già corretta a monte (`golang.org/x/net` 0.60.0, OpenTelemetry 1.46.0) e la base era in pari
  col suo digest, quindi ricostruire non bastava. La build ora alza solo quei moduli alla versione
  corretta; con la ricostruzione entrano anche `libssl3` e `libcrypto3` 3.5.10. Trivy sull'immagine:
  da 15 CVE con correzione a 0 (misurato il 03/12/2026, issue #717). La build si ferma se la base
  porta già un modulo uguale o più nuovo (una sostituzione rimasta indietro lo riporterebbe giù) e
  se il binario costruito non porta le versioni scritte. Non provati: il tracing a runtime e un
  certificato vero.

### Aggiunto
- `tools/changelog-rilasciato.py` (in CI e in `tools/check.sh`): le sezioni già rilasciate del
  CHANGELOG non cambiano. Una voce scritta in un ramo prima di un rilascio finiva, dopo il merge di
  `main`, sotto la versione appena uscita, senza un conflitto; ora la PR si ferma. Misurato sugli
  ultimi 150 commit di `main`: avrebbe detto di no una volta, alla correzione di quel difetto, che
  ora si dichiara nel corpo della PR (`CHANGELOG-rilasciato: <perché>`).

### Corretto
- Archivio: sette letture (`get_context`, `get_conversation`, `get_session`, `get_stirpe`, le
  statistiche per voce) trattavano ogni errore di SQLite come «questo archivio è nato prima di
  questa tabella». Un archivio bloccato da chi lo sta scrivendo, o un errore di disco, dava così
  una risposta che sembrava completa: un thread di un solo messaggio, oppure la nota «questo DB non
  ha la tabella `sightings`» su un archivio che l'aveva. Ora si perdona solo la tabella o la colonna
  che manca davvero; ogni altro errore risale, e l'archivio viene saltato e dichiarato.
- Archivio: `get_session` e `get_stirpe`, con l'unico archivio che conosce la sessione bloccato,
  rispondevano «nessuna sessione … cercata in: X» (misurato con un lucchetto vero). Ora il «non
  trovata» nomina gli archivi non letti e dice che non è un «non c'è». Dove l'errore di lettura
  arriva fino allo strumento (`get_context`, `get_conversation`, `get_session`, `get_stirpe`) chi
  chiama legge il nome dell'archivio e «riprova fra poco», non l'errore nudo di SQLite.
- Backup: `.env.example` offriva `TZ` come «fuso del cron del backup», ma l'immagine del
  contenitore non porta i fusi e un valore diverso da UTC veniva ignorato in silenzio (misurato
  con `TZ=Europe/Rome`: l'ora restava UTC). Il backup parte alle 03:00 UTC: ora lo dicono
  l'esempio e il compose, e il contenitore all'avvio avvisa se trova un fuso che non può onorare.

## [0.98.39] — 2026-12-01

### Corretto
- `setup.sh`: un commento in coda alla riga `VPS1777_FEATURES=…` (com'era scritto nell'esempio dei
  documenti) non veniva tolto, l'ultima feature non combaciava più con niente e il timer
  dell'aggiornamento automatico restava spento senza un avviso. Ora si toglie, come fa la CLI.
- `tools/check.sh` lancia anche il controllo dei dati personali, che la CI esegue dal 29/11.
- Documenti riletti contro il codice (01/12/2026), una sessantina di rilievi verificati uno per uno. I
  più rilevanti: per **ritirare** un rilascio non basta segnarlo prerelease, va anche rifirmato il
  canale (`canale.yml`), altrimenti l'aggiornamento automatico lo segue; quali variabili del gateway
  NON si cambiano dal `.env`; che cosa manca in `.env.example` (`INGRESS_PROFILE`,
  `VPS1777_RELEASE_CHANNEL`, `ARCHIVE_REDACT`) e che per un fork serve `VPS1777_GITHUB_REPO`
  nell'ambiente; i percorsi che aprono la 8080 sono cinque e non quattro; il backup prima di un update
  non contiene le descrizioni dei database; la semina di QUA-04 è finita.

### Sicurezza
- Aggiornamento automatico: se il canale firmato nomina una release che su GitHub risulta **ritirata**
  (segnata prerelease o bozza), la macchina non la installa: si ferma e avvisa su Telegram che il canale
  va rifirmato. Prima il ritiro di un rilascio sbagliato dipendeva da un secondo gesto a mano (rifirmare
  il canale): senza, passata la quarantena la macchina l'avrebbe installato, perché la release veniva
  chiesta per nome. Lo stesso se la release non c'è più (cancellata o riportata a bozza): prima usciva
  «GitHub irraggiungibile». Vale solo per l'automatico: chi chiede una versione a mano ha già scelto.
- Archivio (`H106`): un database **riservato** bloccato proprio mentre se ne leggeva il ruolo (un
  caricamento in corso, un errore del disco) veniva trattato come «non dichiarato», quindi dentro le
  ricerche di default, fino al cambio del file. La cura di `H100` (0.98.5) aveva messo il ramo che chiude
  un piano più su di dove l'errore veniva inghiottito, e la sua prova non poteva vederlo. Ora la lettura
  restituisce il default solo se la tabella non c'è; ogni altro errore dà ruolo «illeggibile», fuori dal
  perimetro. Trovato rileggendo i documenti contro il codice; mai osservato sulla macchina di riferimento.
- Archivio: nella scheda di `list_databases(schede=True)` un database che non si è potuto leggere porta
  `non_letto: true` e ruolo «illeggibile», invece di sembrare un archivio vuoto e non dichiarato; e quella
  scheda non resta più nel ricordo: al giro dopo si rilegge.

## [0.98.38] — 2026-12-01

### Aggiunto
- Archivio: `ARCHIVE_TUTTI_APRE_I_RISERVATI` nel `.env` decide che cosa vuol dire `ruoli='tutti'`. È una
  scelta di chi installa: «tutti» è la parola che un modello sceglie per scrupolo in un compito tecnico.

### Cambiato
- **Archivio, cambio di comportamento:** di fabbrica `ruoli='tutti'` non apre più i database riservati
  (né quelli dal ruolo illeggibile): si aprono solo nominandoli, col nome o con `'riservato'` fra i ruoli.
  Fino alla 0.98.37 «tutti» li apriva sempre. Chi vuole il comportamento di prima scrive
  `ARCHIVE_TUTTI_APRE_I_RISERVATI=1` nel `.env` e riavvia archive-mcp (o lancia `vps1777 update`).
- **Archivio, cambio di comportamento:** `list_projects` e `archive_stats` senza `db_name` non scorrono
  più i database riservati (né quelli dal ruolo illeggibile). Prima davano anche i nomi dei progetti di un
  archivio riservato a chi non l'aveva nominato. Nominandolo si aprono come prima; l'impostazione su
  «tutti» qui non c'entra.
- Archivio, mappa dei temi: se in `ARCHIVE_TEMI_DB` c'è un database riservato (o dal ruolo che non si
  legge), ogni tema che contiene anche un solo suo scambio nasce «da guardare» e non esce finché il
  proprietario non lo marca. Prima il costruttore non guardava il ruolo, e un tema lontano dalle ancore
  usciva libero con parole ed esempi. Vale dal prossimo ricalcolo della mappa. E il «Libero» dato dalla
  pagina admin ricorda quali archivi riservati il tema conteneva (quelli a schermo quando hai premuto): se
  un tema già liberato ne riceve uno nuovo, torna da guardare. Ricorda gli archivi, non i singoli scambi:
  ciò che quegli archivi aggiungono al tema nelle notti dopo esce senza un altro sguardo.

### Corretto
- CLI: `vps1777 update` e `vps1777 rollback` lanciati a mano avvisano su Telegram anche quando si fermano
  presto con un errore secco (manca un file, una verifica fallisce prima di cominciare) o con un errore
  non previsto (una traccia di Python). Prima l'avviso
  «è USCITO n» partiva solo per gli errori a fine comando, e un update fermato presto restava muto. Non
  avvisano un «no» a una conferma, un Ctrl-C, il lucchetto occupato, un comando scritto male, né gli
  altri comandi.

## [0.98.37] — 2026-11-30

### Cambiato
- `die()` della CLI è dichiarata come funzione che non ritorna (`NoReturn`): il controllo dei tipi ora sa
  che dopo «se manca, esci» il valore c'è. Nove errori di tipo in meno in `tools/vps1777.py` (da 28 a 19;
  QUA-03 da 131 a 122), e `_rollback_ripristina_i_file` torna a chiedere una versione precedente che c'è
  (`prev: str`). Nessun cambio a ciò che il programma fa.

### Corretto
- Archivio: un database in scrittura di cui non si è mai letto il ruolo ora è «illeggibile», non
  «riservato». Restava fuori dalle ricerche in tutti e due i casi, ma `count` i riservati li tace di
  proposito: quel database spariva dai non contati, e la sua scheda diceva «riservato» senza che nessuno
  l'avesse dichiarato. Ora `count` lo nomina col perché.
- Archivio, testi dei tool: `ruoli='tutti'` apre ogni database, riservati compresi. Era scritto nei
  documenti e provato, ma la descrizione che legge il modello diceva «ogni DB» accanto a «il riservato si
  interroga solo nominandolo», e si poteva leggere al contrario. Ora lo dice, e il suggerimento per
  riaprire fotografie e riscontri non passa più da «tutti».
- Gateway, tetto sul body: un solo inizio di risposta verso il client. Se un'app aveva già iniziato a
  rispondere e poi il corpo passava il tetto, il 413 usciva lo stesso, come secondo inizio di risposta
  (un errore di protocollo). Ora in quel caso la lettura si ferma col `disconnect` e il 413 non si manda;
  la risposta che l'app aveva iniziato resta sua. Comportamento vecchio, visto spezzando la funzione.
  Provato con uvicorn vero: prima un errore nel server e una risposta monca, ora una risposta intera.
- Gateway, tetto sul body: passato il tetto il corpo non si legge più (un'app che non smetteva al primo
  `disconnect` continuava a farlo arrivare, pezzo per pezzo), e il superamento si scrive nel log, una
  riga per richiesta: il tetto e se è quello degli upload, mai il percorso né il corpo.

## [0.98.36] — 2026-11-30

### Corretto
- Archivio: i NOMI dei database caricati non escono più storpiati dal filtro dei telefoni. Visto dal vivo
  il 30/11: due archivi col nome che finisce in «quattro cifre, trattino, data» uscivano da
  `list_databases` e da `senza_indice` come «…-[telefono redatto]», e non si potevano più richiamare.
  L'esenzione è stretta: solo i nomi che il solo pattern dei telefoni cambia per via di una data
  `AAAAMMGG`, solo dove compaiono interi fra due confini; il testo attorno resta redatto, un valore
  dell'anagrafica dentro il nome vince, e un archivio chiamato come un'email, un numero o un token
  resta mascherato.
- Archivio: `count` dice il PERCHÉ di ogni database fuori dal perimetro non contato
  (`anche_fuori_perche`: il tempo finito e come rilanciare, non si legge, in scrittura, ruolo
  illeggibile). Prima c'era il nome e basta.

### Cambiato
- Dipendenze: `notebooklm-mcp-cli` 0.16.6 → 0.16.9 in tutti i punti dove la versione è scritta (pin, lock,
  messaggi, documenti); `httpx` 0.28.1 → 0.29.0 in gateway, archive-mcp e nb1777-mcp. Il bot resta a httpx
  0.28.1: `python-telegram-bot` 22.8 vuole httpx sotto la 0.29, e la proposta automatica (#700) per salire
  di httpx lo faceva SCENDERE alla 22.1. Ora la libreria del bot ha un pavimento alla versione in uso
  (`>=22.8`), così una proposta del genere non si può più formare.
- `health_gate` (il controllo di salute che decide se un update resta o torna indietro) spezzata: l'aggancio
  di collaudo, il servizio non sano, il restart-loop, il gateway che non risponde da dentro o da fuori e il
  verde che dichiara la sua copertura hanno ciascuno la sua funzione; sotto 10 (QUA-04: non resta nessuna
  funzione oltre la soglia). Banco vecchio/nuovo su 516.096 casi con docker, gateway e orologio finti: stesso
  verdetto, stesse chiamate nello stesso ordine, stessi avvisi. Il gate aveva tre prove sull'aggancio di
  collaudo e due che ne leggevano il sorgente: ora ne ha ventisei che lo eseguono, e vedono 33 mutazioni su
  34 (la trentaquattresima non cambia il comportamento).
- Il tetto sul body del gateway (`BodyCapASGI`) spezzato: «il client dichiara più del tetto?» è una funzione
  (`dichiara_piu_del_tetto`), e lo stato di una richiesta (i byte contati, il 413 dato una volta sola) sta in
  una classe invece che in un dizionario chiuso dentro `__call__`; sotto 10 (QUA-04, resta 1 funzione). Banco
  vecchio/nuovo su 98.532 casi: stessa trascrizione, messaggio per messaggio. Sedici prove nuove sulle strade
  che mancavano (il tetto dichiarato giusto al limite, il primo `Content-Length` e non i successivi, un 413
  solo anche se l'app continua a leggere, ciò che non è http): le prove che c'erano vedevano 8 mutazioni su
  22, ora 28 su 28.

## [0.98.35] — 2026-11-30

### Cambiato
- `step_reboot` dell'installer grafico (riavviare la VPS e vedere che torna) spezzata: aspettare il ritorno e
  Tailscale a regime hanno la loro funzione; sotto 10 (QUA-04, restano 6 funzioni). Banco vecchio/nuovo su
  1.728 casi con una VPS simulata: stesse righe, stesse chiamate, stesso risultato. Il passo non aveva una
  prova: ora ne ha sette, che vedono tutte e undici le mutazioni piantate.
- `count` dell'archivio spezzata: il conto di un database e l'avviso «anche fuori» hanno la loro funzione;
  sotto 10 (QUA-04, restano 5 funzioni). Banco vecchio/nuovo su 6.912 casi coi pezzi sotto sostituiti: stessa
  risposta e stesse chiamate. Sei prove nuove (un database sparito dal registro si dichiara, la connessione si
  chiude sempre, un numero letto prima di un errore non resta nel totale): le prove di prima vedevano sette
  mutazioni su tredici, ora tutte.
- `precedenti` dell'archivio spezzata: fino a quando guardare, i gruppi per progetto e la nota hanno la loro
  funzione; sotto 10 (QUA-04, restano 4 funzioni). Banco vecchio/nuovo su 20.000 casi: stessa risposta, chiave
  per chiave. Tre prove nuove (di una riga escono solo i campi previsti, ciò che la ricerca non ha guardato
  viene riportato, uno zero dice che non prova un'assenza): con loro le tredici mutazioni piantate sono tutte
  viste, prima dieci.
- `search` dell'archivio spezzata: la ricerca in un database, l'ordine fra database e i doppioni hanno la loro
  funzione; sotto 10 (QUA-04, restano 3 funzioni, tutte di codice di sicurezza). Banco vecchio/nuovo su
  15.000 casi: stesse righe nello stesso ordine. Sei prove nuove (un database che non si legge viene annotato,
  la connessione si chiude sempre, il limite è globale, i doppioni si tolgono solo fra database): le prove di
  prima vedevano sei mutazioni su quattordici, ora tredici (l'ultima non cambia il comportamento).
- `righe_password_nuda` del gate anti-leak (la regola che riconosce una password dalla sola forma) spezzata
  davvero, non solo per il conto: ciò che è troppo debole, ciò che ha l'aspetto di un'altra cosa e ciò che ha
  la forma di una password sono tre domande separate, e le esclusioni sono una tabella con un nome per riga
  (QUA-04, sotto 10). Tolto un controllo che un altro copriva per costruzione (`://`, già preso da `/`).
  Banco vecchio/nuovo su tutti i file del repo e 60.000 righe generate: nessuna differenza. Ventitré prove
  nuove, una per riga della tabella e per soglia: le prove di prima vedevano una mutazione su ventitré, ora
  venti su ventidue (le due che restano sono dichiarate nella tabella: non si è trovato un valore che solo
  loro salvano).

### Corretto
- Gate anti-leak: un valore già redatto scritto come `[REDATTO:…]`, senza spazio dopo i due punti, era
  segnalato come password, perché la quadra iniziale veniva tolta prima di cercare il marcatore. Ora il
  marcatore in testa si guarda prima. Trovato misurando quali esclusioni della regola hanno un caso che le
  distingue. Una prova.

## [0.98.34] — 2026-11-30

### Cambiato
- `md_minimo` (il changelog reso in HTML sicuro nel pannello) spezzata: la resa di una riga e lo stato della
  lettura hanno il loro posto; sotto 10 (QUA-04, restano 10 funzioni). Banco vecchio/nuovo su 30.000 testi
  generati: stesso HTML, e in nessuna uscita un tag che non sia fra gli ammessi. Cinque prove nuove (un link
  è solo `https` e senza spazi, ciò che si apre si chiude): le prove di prima vedevano sei mutazioni su
  tredici, ora tutte.
- `stato_indice` (com'è l'indice per senso di ogni archivio, nel pannello) spezzata in lettura e verdetto;
  sotto 10 (QUA-04, restano 9 funzioni). Banco vecchio/nuovo su 2.700 combinazioni di archivio e indice:
  nessuna differenza. Tre prove nuove (gli otto caratteri dell'impronta, i messaggi dichiarati da un indice
  senza registro, le date uguali): con loro le undici mutazioni piantate sono tutte viste, prima otto.
- `autoprova` di `tools/gate-locale.py` (il gate sa dire di no?) spezzata nelle sue tre parti, con l'esito
  tenuto da un oggetto solo; sotto 10 (QUA-04, restano 8 funzioni). L'uscita è identica riga per riga a
  quella di prima, e nove casi sabotati apposta la fanno diventare rossa esattamente come prima.
- `main` di `tools/collaudo-quadratura.py` (un ingest dell'archivio chiude a zero?) spezzata in leggere,
  mostrare e verdetto; sotto 10 (QUA-04, restano 7 funzioni). Banco vecchio/nuovo su 703 combinazioni di
  archivio e argomenti: stessa uscita e stesso esito. Lo strumento non aveva una prova: ora ne ha sei, sui
  suoi tre verdetti.
- Tre valori finti nelle prove (due chiavi e un gettone d'esempio) sono composti per concatenazione come gli
  altri: uno scanner esterno ne scambiava uno per una chiave vera.
- `notebooklm-mcp-cli` da 0.16.5 a 0.16.6 (lo strumento che parla con NotebookLM), a mano e in tutti i punti
  dove la versione è scritta: il pin, il lock, le istruzioni del pannello e dei documenti. A monte la 0.16.6
  tocca solo la procedura guidata di installazione e un aiutante per WSL, che qui non si usano; le prove di
  contratto sui comandi che usiamo sono verdi.
- La voce H62 del registro di sicurezza (una voce parziale dice che cosa resta aperto) aveva come evidenza
  due righe dentro i file del controllo stesso: tolta una, il controllo non partiva o parlava d'altro, e
  nessun rosso nominava H62. Ora la regola ha quattro prove sue e l'evidenza sta su quelle. Segnalato da chi
  cura lo standard, misurando quali rossi nominano ciò che è stato tolto.

### Corretto
- **Caricare un file con `curl` e un link monouso non funzionava**, e sprecava il link. Trovato alla prima
  prova su una installazione vera: `curl -T file '<url>'`, com'era scritto nei documenti e nella risposta
  dello strumento, non manda il nome del file; arrivava come «file», NotebookLM (che riconosce un file dalla
  sua estensione) lo rifiutava, e il link era già speso. Dalla pagina nel browser funzionava. Ora: con la
  barra in fondo (`curl -T file '<url>/'`) curl aggiunge il nome al percorso e il gateway lo legge da lì; una
  richiesta il cui nome, dopo la pulizia, non ha un'estensione è rifiutata **prima** di consumare il link,
  e dice come fare (un nome lungo ora tiene la sua estensione: il taglio a 120 caratteri la perdeva); se
  NotebookLM non accetta il tipo di file, chi carica lo legge detto così. Documenti e testo dello strumento
  corretti.

### Sicurezza
- Il gettone di un link di caricamento passava dal gateway a nb1777-mcp nella query, e l'access-log di quel
  servizio scrive l'indirizzo intero: dopo un rifiuto che non consuma il link, nel log restava un gettone
  ancora buono per qualche minuto. Ora viaggia in un'intestazione, e nella query nb1777-mcp non lo guarda più. (Nel log del gateway era già mascherato.)

## [0.98.33] — 2026-11-29

### Corretto
- **I due controlli usabili da un altro repository, dopo la prima prova su un repo ospite.** Nel controllo dei
  dati personali un file vietato sfuggiva se scritto con altre maiuscole (`*.pdf` non fermava `CV.PDF`): ora
  i divieti non guardano le maiuscole (e non si restringono mai rispetto a prima), mentre le eccezioni
  restano esatte. Nel gate anti-leak le cartelle `onboarding/` e `releases/`, che in vps1777 tengono i
  segreti, erano rifiutate per nome anche in un repo dove sono tutt'altro, senza modo di dichiararle: ora
  l'ospite le dichiara in `.anti-leak.json` (`cartelle_ammesse`, col perché, letto dalla base come le altre
  eccezioni) e il contenuto dei loro file resta guardato. `.env`, `secrets/`, `backups/` e `var/` non si
  possono dichiarare. Trovati dalla sessione che prepara il repo ospite e stretti da chi rilegge la
  sicurezza. Nove prove.

## [0.98.32] — 2026-11-29

### Cambiato
- `_iter_bundle_zip` (l'indexer dell'archivio, il bundle di Claude Code) spezzata: i log MCP e i file che il
  bundle porta per nome hanno la loro funzione; da 11 a sotto 10 (QUA-04, restano 14 funzioni). Banco
  vecchio/nuovo su 142 bundle: nessuna differenza. Quattro prove nuove per le strade che nessuna guardava
  (nome del server nell'etichetta di un log, pezzi larghi per log e inventario, la lapide del membro
  sconosciuto).
- `extract_blocks` (come l'indexer scompone il contenuto di un messaggio) spezzata: la lista di blocchi ha la
  sua funzione; da 11 a sotto 10 (QUA-04, restano 13 funzioni). Banco vecchio/nuovo su 20.000 contenuti
  generati: nessuna differenza; le prove che c'erano vedono tutte e sette le mutazioni piantate.
- `internal_nlm_carica` (l'ingresso dei caricamenti col link monouso) spezzata: i rifiuti che non consumano il
  link e la scrittura con l'aggiunta della fonte hanno la loro funzione, nello stesso ordine di prima; sotto 10
  (QUA-04, restano 12 funzioni). Otto prove nuove per le strade che nessuna guardava (l'auth assente lascia
  buono il link, i tre guasti dopo il gettone col loro codice e senza file temporaneo, il lucchetto del
  notebook, e il file temporaneo cancellato anche su un errore imprevisto, chiesta da chi ha riletto): con
  loro le quindici mutazioni piantate sono tutte viste.
- `_sorveglia_copertura_backup` (il controllo giornaliero sulla finestra di ripristino) spezzata: «non
  misurata» e «scesa o tornata» hanno la loro funzione; sotto 10 (QUA-04, restano 11 funzioni). Banco
  vecchio/nuovo su 3.402 stati: nessuna differenza. Sette prove nuove su ciò che il controllo dice e a chi
  (la notifica parte una volta sola per transizione e mai quando non è chiesta, la marca del tempo non si
  riscrive): le prove di prima guardavano solo lo stato e vedevano cinque mutazioni su dodici, ora undici (la
  dodicesima non cambia il comportamento).

### Sicurezza
- **Chi carica un file con un link monouso non legge più gli errori interni.** Il gateway inoltra a chi ha il
  link la risposta di nb1777-mcp: quando il profilo Google mancava ci finiva il testo che spiega a chi cura
  la VPS come rifarlo (col nome del pannello), e quando NotebookLM rifiutava il file l'uscita dello strumento.
  Ora chi carica legge che cosa fare (riprovare più tardi, chiedere un link nuovo, far controllare il
  notebook) e il dettaglio va nel log, su una riga. E ogni rifiuto che arriva dopo che il link è stato
  speso lo dice («questo link è stato usato: chiedine uno nuovo»), così chi riprova non legge «link non
  valido» senza capire. Nessun segreto era esposto; trovato da chi rilegge la sicurezza di questo repo.
  Cinque prove.

## [0.98.31] — 2026-11-29

### Aggiunto
- **Il gate anti-leak si può usare da un altro repository**, senza copiarne il file: l'action
  `neo1777/vps1777/.github/actions/anti-leak`, richiamata a una versione fissata, fa girare
  `security/check_no_leaks.py` sui file del repo che la chiama. Il repo ospite dichiara i suoi falsi allarmi
  in `.anti-leak.json` (indirizzi, tailnet, nomi), uno per uno e col perché; su una pull request quel file
  si legge **dalla base**, così chi contribuisce non può aggiungersi l'eccezione che gli serve. Un file di
  eccezioni fatto male ferma il gate senza dire verde. Come si usa, che cosa copre e che cosa no (non cerca
  dati personali) è scritto in `.github/actions/anti-leak/README.md`. La CI di vps1777 esegue anche quella
  strada, su sé stessa. Diciotto prove nuove.
- **Un controllo dei dati personali riconoscibili per forma** (`security/check_dati_personali.py`): email,
  numeri di telefono, profili di persone, codici fiscali e IBAN (solo col carattere di controllo che torna),
  e i file che un repo dichiara «da non pubblicare mai»; anche dentro i documenti compressi (`.xlsx`, `.docx`,
  `.odt`) e nei nomi dei file. Non stampa mai il dato intero. Gira su ogni pull request di vps1777, sulle
  righe che la pull request aggiunge, e un altro repository lo può richiamare a una versione fissata con
  l'action `neo1777/vps1777/.github/actions/dati-personali`. La configurazione del repo (`.dati-personali.json`)
  su una pull request si legge dalla base, non dalla pull request. Non vede i nomi di persone né le storie:
  restano a chi unisce. Scritto da chi rilegge la sicurezza di questo repo e riletto qui prima di entrare
  (quattro buchi trovati e curati); ventitré prove.

### Cambiato
- I segnaposto di email nell'installer grafico e in `.env.example` usano un dominio riservato agli esempi
  (`tu@example.com` al posto di un indirizzo su un dominio vero), e così l'indirizzo di prova di una suite del
  gateway: li ha trovati il controllo nuovo. La schermata dell'installer non cambia (lì il campo è riempito).
- In `SECURITY.md` il paragrafo sul gate anti-leak usabile da un altro repository era finito sotto
  l'intestazione sbagliata («Contenimento dei container»): è tornato accanto al gate di cui parla.

## [0.98.30] — 2026-11-29

### Cambiato
- `context_conn` dell'archivio (`get_context`: i messaggi attorno a uno) è spezzata nelle sue tre strade: il
  file di sessione, il thread, la vicinanza nel progetto. Complessità da 11 a sotto 10 (QUA-04).
  Comportamento identico: 20.000 scenari a confronto, zero differenze, dieci mutazioni viste (anche una
  finestra vuota resta una risposta, e non fa cadere sulla strada dopo).

### Corretto
- **`vps1777 rollback --with-data` rimetteva i dati sbagliati dopo un update fallito.** Ogni update fa uno
  snapshot dei dati prima di toccarli, anche quello che poi muore al download o torna indietro da solo; il
  rollback prendeva «il più recente», cioè quello del tentativo fallito: i dati di un attimo prima, proprio
  quelli da cui si voleva tornare via. Ora prende lo snapshot dell'update che si annulla (lo dice il suo
  `meta.json`: dalla versione precedente a quella in esercizio), dice quale e di quando **prima** della
  conferma, e se non c'è si ferma **prima di toccare lo stack**, elencando gli snapshot presenti (prima lo
  scopriva a stack già spento e versione già cambiata).
- **La potatura degli snapshot poteva cancellare proprio quello utile.** Contava le «ultime due versioni»
  sul nome, cioè sulla versione verso cui si andava: dopo due update falliti verso due versioni diverse,
  lo snapshot della versione in esercizio usciva dalla protezione. Ora quello resta sempre, nel controllo
  giornaliero e nell'auto-rollback.
  Trovato rileggendo i documenti, col pezzo della potatura visto da chi rilegge l'update. Tredici prove
  nuove, nove delle quali cadono sul codice di prima. Provato su prove con docker finto e snapshot veri su
  disco; non ancora su una macchina vera.

## [0.98.29] — 2026-11-28

### Cambiato
- `censisci` del servizio nb1777 (il censimento dei notebook e l'export) cede la voce di una fonte
  (`_fonte_censita`). Complessità da 11 a sotto 10 (QUA-04). Comportamento identico: 3.000 scenari a
  confronto fra i due codici su ritorno, eccezioni e file scritto, zero differenze, sette mutazioni viste.

### Corretto
- Cinque difetti di codice trovati rileggendo tutti i documenti contro il codice (28/11):
  - `delta` dell'archivio girava fuori dal limite di due ricerche alla volta: spezzandola il 25/11 il
    limite era finito sulla classe dei conti invece che sulla funzione. Ora aspetta il suo turno come le
    altre, e una prova lo tiene.
  - Le variabili `NLM_ARTIFACTS_GIORNI` e `NLM_ARTIFACTS_MAX_MB` erano documentate e lette dal servizio
    nb1777, ma `compose.yaml` non le passava: metterle nel `.env` non cambiava niente. Ora arrivano, e
    stanno in `.env.example`.
  - Un update rieseguito dalla CLI nuova che si arrende davanti a un check lento diceva «dopo 120 secondi»
    avendone aspettati 600: ora dice i secondi veri.
  - Due messaggi d'errore dell'indice per senso indicavano la strada abbandonata dalla 0.55.0 (generare il
    modello sul PC, pooling e norma dentro il grafo): ora indicano `vps1777 indice-modello`.
  - L'installer grafico diceva «le credenziali non lasciano il tuo PC», che `installer/README.md` smentisce
    di proposito: vanno alla VPS, a Tailscale e a Telegram. Ora la pagina e il sorgente dicono la stessa cosa.

### Documentazione
- Tutti i documenti riletti contro il codice (28/11, sei lettori in sola lettura, ogni rilievo verificato
  prima della cura): 40 correzioni in 25 file, in italiano e in inglese. Le più utili per chi usa il sistema:
  - `rollback --with-data` ripristina lo snapshot **più recente**, che dopo un tentativo di update fallito
    non è quello dell'update da annullare: ora è scritto, con come guardare quale sarà.
  - Il click del pulsante «Aggiorna» può perdersi nel giro rieseguito dalla CLI nuova; `vps1777 status`
    scrive `⚠ update in corso`, non `update_in_progress`; la unit dell'auto-update la avvia root, non
    l'operatore.
  - `secrets/README.md` descriveva un rollback che non avviene più: l'update si ferma prima, al controllo
    dei segreti, e il rimedio dipende da quale segreto manca.
  - SECURITY.md: i parziali raccontati erano 7 su 8 (mancava `H82`), `H51` non diceva che cosa resta
    aperto, e i limiti del canale firmato sono tre.
  - ARCHITECTURE: il gateway perde l'uscita Internet solo col profilo Tailscale; Caddy gira come root;
    il volume del gateway contiene anche i connettori registrati e le revoche.
  - Archivio e ricerca per senso: gli alias di `voice`, dove sta `saltati`, i titoli sotto `titoli`,
    `mandato` è `speaker='assistant'`, `pezzo` c'è solo con `passaggio=0`.
  - nb1777: `studio_wait` al tetto non è un errore; un id che NotebookLM non conosce è `[nlm]`; il tetto
    di quattro domande insieme; un'aggiunta riuscita può tornare come errore «non riprovare»; il bot
    senza proprietario risponde «Bot privato.», è muto senza token. Corrette anche le istruzioni che il
    server dichiara ai client.
  - Installazione: Debian 12 e 13 entrambe provate; `curl` fra i prerequisiti; che cosa fa `setup.sh` sul
    PC di chi contribuisce; l'esempio `docker run` del gateway ora parte davvero.

## [0.98.28] — 2026-11-28

### Cambiato
- `cmd_rollback` (`vps1777 rollback`) cede la conferma (`_rollback_chiedi_conferma`) e il ritorno dei file di
  prima dell'update (`_rollback_ripristina_i_file`). Complessità da 11 a sotto 10 (QUA-04). L'ordine dei
  passi non cambia. Comportamento identico: 5.000 scenari a confronto su esito, passi nell'ordine, testo,
  stato salvato e file ricopiati, zero differenze, quattordici mutazioni viste. Dodici prove nuove di
  comportamento (prima il rollback aveva solo prove che ne leggono il sorgente), verdi anche sul codice di
  prima; tre tengono l'ordine dei passi: i file di prima tornano fra il `down` e il cambio di versione.
- `codice_errore` del server nb1777 cede la lettura di un errore della CLI nlm (`_codice_di_un_errore_nlm`:
  timeout, rete, quota). Complessità da 12 a sotto 10 (QUA-04). Comportamento identico: 6.696 eccezioni
  (24 tipi per 279 testi) a confronto fra i due codici, zero differenze, sette mutazioni viste.
- `analizza` di `tools/doc-riferimenti.py` (il presidio dei file citati nei documenti) cede la
  classificazione di un riferimento (`_classe_del_riferimento`). Complessità da 11 a sotto 10 (QUA-04).
  Comportamento identico: 251 esecuzioni sul repo vero con testi iniettati, zero differenze, dieci
  mutazioni viste. Sette prove nuove, una per classe di riferimento, verdi anche sul codice di prima.
- `cmd_status` (`vps1777 status`) è spezzata in tre: lo stato messo insieme, ciò che l'ultimo check ha
  scritto per la pagina (`_status_dell_ultimo_check`) e le righe per una persona (`_status_stampa`).
  Complessità da 11 a sotto 10 (QUA-04). Comportamento identico: 6.000 scenari a confronto su codice
  d'uscita, eccezioni e testo stampato, zero differenze, tredici mutazioni viste. Dieci prove nuove di
  ciò che il comando dice, verdi anche sul codice di prima.

## [0.98.27] — 2026-11-28

### Corretto
- La data del declassamento di Watchtower: i documenti e il ledger dicevano «10/06», ma il repo nasce il
  23/06 (con Watchtower scelto come auto-update) e il declassamento è del 04/07, come dicono i commit di
  quel giorno. Corretti `features.yaml`, `docs/FEATURES-METODO.md`, `docs/OPS.md` e un commento; e «per un
  mese» senza aggiornamenti diventa «per due settimane» (dal 4 al 17 luglio, quando nacque il timer). La
  voce della 0.67.0 qui sotto porta ancora la data vecchia: le voci rilasciate non si riscrivono.
- Terzo giro sui presìdi del ledger e del registro (Arianna, 28/11). Due numeri sbagliati ma d'accordo fra
  loro passavano il controllo della scomposizione per origine di SECURITY.md («43 dalla campagna» → «44»
  insieme a «7 (`H44`-`H50`)» → «6 (`H45`-`H50`)»): il confine della campagna originaria ora lo dice il
  registro (`meta.dossier_interventi`), non la prosa che si sta controllando. Nel ledger: `al_posto_suo`
  vuole una frase vera (dodici «x» passavano la sola lunghezza); un `deferred` dice che cosa lo chiude, una
  condizione o un giudizio scritto, e non solo quando torna; un `follow_up.manuale` con `cosa` vuoto è rosso.
  Una data di revisione già passata resta un promemoria `[RIVEDI]` e non un rosso: è voluto, ed è scritto.
  Dichiarato il limite che resta: a quale giro appartenga un rilievo nato dopo la campagna lo dice solo la
  prosa. Sedici prove nuove.

### Cambiato
- `conta` di `tools/fatti-nei-doc.py` (il presidio dei numeri scritti nei documenti) è spezzata in quattro: le
  immagini pubblicate e le tre fonti che devono dire lo stesso (`_immagini_pubblicate`), la tabella di
  REVIEW.md (`_tabella_di_review`), le famiglie dei tool in NB1777.md (`_famiglie_di_nb1777`). Complessità da
  12 a sotto 10 (QUA-04). Comportamento identico, a confronto su repo minimi variati.
- `servizi_compose` dello stesso strumento cede la lettura di una riga dentro un servizio
  (`_riga_di_un_servizio`) e i profili scritti in linea (`_profili_in_linea`). Complessità da 11 a sotto 10
  (QUA-04). Comportamento identico: 60.000 testi a confronto, zero differenze, nove mutazioni viste.

## [0.98.26] — 2026-11-28

### Corretto
- Secondo giro sui presìdi del ledger e del registro, dopo che Arianna ha provato a rompere le correzioni della
  0.98.25. Ora: `al_posto_suo` vuole una frase (un segnaposto come `x` è rosso); ogni `deferred` ha una data,
  anche senza condizione né giudizio, e non oltre un anno (`2999-01-01` passava); una condizione scritta come
  frase invece che come verifica è rossa; la scomposizione per origine di SECURITY.md controlla anche la somma
  (campagna più gruppi fa il totale), i gruppi che si sovrappongono e i numeri in lettere fino a venti. Tre
  testi del repo dicevano ancora che la regola sui `deferred` avrebbe preso Watchtower: non è vero (fu
  `opt-in`), e ora lo dicono. Nove prove nuove.

### Cambiato
- `cmd_archive_migra` (`vps1777 archive-migra`) è spezzata in tre: il giro sui DB, la migrazione di un DB
  (`_migra_un_db`, col lucchetto dell'archivio e nel servizio `ingest`) e il referto (`_migra_dici`). Complessità
  da 14 a sotto 10 (QUA-04). Comportamento identico: 4.000 scenari a confronto su codice d'uscita, messaggi,
  comandi lanciati e lucchetto, zero differenze, ogni ramo percorso, otto mutazioni viste. Nove prove nuove
  di comportamento; due prove che leggevano il sorgente ora guardano la funzione che tiene il lucchetto.

## [0.98.25] — 2026-11-28

### Corretto
- Il gate anti-leak riconosce i token dei fornitori comuni: gettoni GitHub e GitLab, chiavi di API Anthropic,
  OpenAI e Google, chiavi d'accesso AWS, gettoni Slack, segreti OAuth di Google, gettoni dei fornitori di
  macchine, di Hugging Face e dei registri di pacchetti, chiavi PEM cifrate. Conosceva solo le credenziali del
  prodotto, e un file con tre token finti passava verde (misura di Bottega, H105; modelli riletti e stretti da
  Sagoma). Contato sui file tracciati di quattro repo: i modelli nuovi non scattano mai. Quarantaquattro prove
  nuove.
- Quattro buchi nei presìdi, visti da Arianna rileggendo un articolo sul ledger. (1) Una voce `opt-in` o
  `removed` di `features.yaml` ora deve dire `al_posto_suo`: che cosa copre quel bisogno per chi non la attiva.
  Bastava la `decisione`, e il declassamento di Watchtower da cui il ledger è nato, rifatto oggi, avrebbe dato
  verde. Le undici voci esistenti lo dichiarano. (2) Un rinvio a giudizio (`follow_up.manuale`) senza
  `rivedi_dopo` è rosso: dava verde e non tornava più come `[RIVEDI]`. (3) Un `follow_up` scritto come testo, o
  una data scritta male, sono un rosso che dice che cosa correggere: prima il verificatore cadeva con un
  errore suo. (4) `check_findings.py` controlla anche la scomposizione per origine scritta in prosa in
  SECURITY.md (quanti rilievi dalla campagna originaria, quanti per ogni gruppo, scritto come intervallo o come
  elenco, in cifre o in lettere, e nessuno taciuto): guardava solo totale e severità, e «43 dalla campagna»
  cambiato in «44» passava. Riletti da Sagoma. Quindici prove nuove.

## [0.98.24] — 2026-11-28

### Corretto
- La unit del controllo giornaliero (`vps1777-check-update.service`) aveva un tetto di 120 secondi. Dalla
  0.98.21 il controllo aspetta un update in corso fino a 30 minuti: con quel tetto systemd lo avrebbe ucciso
  dopo due minuti di attesa, la unit sarebbe risultata fallita e sarebbe partito l'avviso, proprio nel caso che
  la fila fra controllo e update cura. Ora il tetto è 40 minuti, e una prova lo lega all'attesa scritta nel
  codice. Visto rileggendo i documenti contro il codice, non in esercizio (i controlli del 27 e del 28/11 sono
  girati regolari).
- CLI.md, TROUBLESHOOTING.md e UPDATE.md (it e en) dicono tutti i casi in cui un update esce con 75: anche il
  bootstrap in corso, e il controllo giornaliero che tiene il lucchetto oltre l'attesa (dieci minuti, non due,
  per il giro rieseguito dalla CLI appena aggiornata).

## [0.98.23] — 2026-11-26

### Corretto
- Il gate anti-leak, dopo la parola «password», scambiava «parola più una-tre cifre» per un nome di pacchetto
  (la regola di `python3` e `sha256` non guardava le maiuscole né la parola-spia) e la lasciava entrare: è la
  forma più comune di una password scelta da una persona. Ora i nomi di pacchetto sono solo minuscoli, e dopo
  «password», «pwd» e simili quella forma è un nome solo se sta in un elenco chiuso di nomi noti. Trovato
  rileggendo lo spezzamento con Sagoma (H104). Misurato prima e dopo su 5.367 file di tre repo: nessun falso
  allarme in più. Diciassette prove nuove.

### Cambiato
- `_valore_innocuo` (il gate anti-leak: che cosa NON è una password dopo una parola-spia) è spezzata per
  famiglie di regole: ciò che non ha la forma di un valore (`_non_e_un_valore`), indirizzi e percorsi
  (`_e_un_indirizzo_o_un_percorso`), nomi (`_e_un_nome`) e l'ultima domanda sulla forma
  (`_ha_la_forma_di_un_segreto`). Complessità da 13 a sotto 10 (QUA-04). Stesso verdetto su 120.000 candidati e
  su 6.000 righe di prosa passate dalla funzione che la chiama; ogni ramo percorso; tredici mutazioni viste e
  una equivalente (senza cifre né simboli forti la risposta è «innocuo» anche per l'ultima domanda). Trentuno
  prove nuove: sei regole non scattavano in nessuna prova.
- `_riempi_vettori` (archive-mcp, la mappa dei temi) è spezzata in quattro: il registro delle righe
  (`_registro_delle_righe`), i vettori dei pezzi (`_vettori_dei_pezzi`), la media pesata di uno scambio
  (`_vettore_dello_scambio`) e il giro. Complessità da 13 a sotto 10 (QUA-04). Comportamento identico: 3.000
  indici a confronto coi vettori byte per byte, zero differenze, ogni ramo percorso, dieci mutazioni tutte viste.
  Due prove nuove.

## [0.98.22] — 2026-11-26

### Cambiato
- `controlla` di `tools/nomi-nei-doc.py` (i comandi, i flag, le variabili, i tool e i comandi del bot che i
  documenti nominano) è spezzata in tre: gli errori della CLI in un pezzo (`_errori_della_cli`), quelli di un
  nome fra apici (`_errori_del_nome`) e il giro sulle righe. Complessità da 14 a sotto 10 (QUA-04). Comportamento
  identico: 6.000 documenti composti a caso, zero differenze, ogni ramo percorso, dieci mutazioni tutte viste.
  Otto prove nuove: prima la funzione non ne aveva di dirette.
- `confronta` di `tools/lock-salti.py` (quali dipendenze attraversano un confine di versione) è spezzata in
  quattro: la lettura dei due lock, i cambi per gravità, la stampa del quadro e il verdetto. Complessità da 14 a
  sotto 10 (QUA-04), e il file non ha più errori di tipo (QUA-03: 133 in 20 file). Comportamento identico: 4.000
  coppie di lock a confronto su codice d'uscita, stdout e stderr, zero differenze, ogni ramo percorso, dieci
  mutazioni tutte viste. Otto prove nuove.
- `fai_posto_agli_artefatti` (nb1777-mcp) è spezzata in quattro: l'elenco dal più vecchio
  (`_artefatti_dal_piu_vecchio`), gli scaduti (`_togli_gli_scaduti`), quelli in eccesso
  (`_togli_quelli_in_eccesso`) e il giro con lo spazio libero. Complessità da 13 a sotto 10 (QUA-04).
  Comportamento identico: 3.000 cartelle a confronto (file che non si lasciano guardare o cancellare, cartelle,
  link, tetti di ogni misura), zero differenze, ogni ramo percorso, undici mutazioni tutte viste. Quattro prove
  nuove.
- `_aggiungi` (il costruttore dell'indice semantico) cede il controllo dei vettori di un lotto a
  `_controlla_vettori`: uno per testo, della dimensione del modello, normalizzati. Complessità da 13 a 10
  (QUA-04). Comportamento identico: 800 storie di costruzione a confronto in due processi, anche con embedder che
  restituiscono vettori in meno, in più, corti, lunghi o non normalizzati, zero differenze, ogni ramo percorso,
  sette mutazioni tutte viste. Tre prove nuove.
- `stirpe_conn` (archive-mcp: la stirpe di una sessione) è spezzata in quattro: la visita degli archi con
  chiusura (`_stirpe_visita`), i membri coi loro filoni (`_stirpe_membri`), le stirpi dichiarate con le schede
  (`_stirpe_dichiarate`) e l'esito con le note. Complessità da 13 a sotto 10 (QUA-04). Comportamento identico:
  4.000 archivi a confronto, zero differenze, ogni ramo percorso; undici mutazioni viste e una equivalente (il
  `max(1, …)` sul limite: l'insieme ha sempre almeno un membro). Una prova nuova per il ramo delle stirpi diverse.
- `get_many` (archive-mcp: le righe intere di più uuid) è spezzata in quattro: gli uuid chiesti e i loro limiti
  (`_get_many_voluti`), l'ordine dei DB (`_get_many_ordine`), la lettura di un DB (`_get_many_leggi`) e il giro.
  Complessità da 13 a sotto 10 (QUA-04). Comportamento identico: 2.500 scenari a confronto in due processi (DB di
  ogni specie, rotti, in scrittura, spariti), zero differenze, ogni ramo percorso, dieci mutazioni tutte viste.
  Una prova nuova per l'unico ramo che non ne aveva.

## [0.98.21] — 2026-11-26

### Cambiato
- `_iter_zip_annidato` (l'archivio dentro i workfiles, aperto per un livello) è spezzata in tre: la lettura di un
  membro col suo tetto (`_leggi_membro_annidato`), lo smistamento per tipo (`_iter_membro_annidato`) e il giro sui
  membri. Complessità da 14 a sotto 10 (QUA-04). Comportamento identico: 1.205
  archivi a confronto fra il codice di prima e quello nuovo, zero differenze, con ogni ramo percorso e nove
  mutazioni tutte viste. Sedici prove nuove, una per strada.
- `_iter_memories` (la memoria persistente dell'export claude.ai) è spezzata in tre: le memorie dei Project
  (`_iter_memorie_dei_progetti`), i file di memoria (`_iter_file_di_memoria`) e il giro sugli account. Complessità
  da 13 a sotto 10 (QUA-04, 32 funzioni restano). Comportamento identico: 3.004 forme di `memories.json` a
  confronto, zero differenze, ogni ramo percorso; otto mutazioni viste e una equivalente (un contenuto di soli
  spazi non produce righe né col controllo né senza). Sette prove nuove.

### Corretto
- Il controllo giornaliero (`vps1777 check`) e l'update ora si mettono in fila sullo stesso lucchetto
  (`var/update.lock`). Il 26/11 il timer del controllo è scattato mentre un update stava scambiando i container:
  ha visto il gateway giù, ha mandato su Telegram «il servizio non risponde» e ha scritto la caduta in uno stato
  che l'update, un minuto dopo, ha riscritto col suo. L'allarme falso non ha mai avuto il suo «risponde di
  nuovo», la data dell'ultimo controllo è rimasta al giorno prima e il pannello ha detto «non raggiungibile» fino
  al controllo successivo. Ora il controllo aspetta l'update in corso (al più 30 minuti: oltre gira lo stesso, e
  lo dice) e tiene il lucchetto mentre legge e riscrive lo stato; un update, un rollback o un bootstrap che
  trovano il lucchetto in mano al controllo lo aspettano fino a due minuti invece di uscire con «riprova dopo».
  Che a tenerlo sia il controllo lo dice un secondo lucchetto (`var/check.lock`), non il testo del file. Se il
  controllo dura più di due minuti chi aspettava esce con 75 e il motivo vero («il controllo giornaliero sta
  ancora girando»), e l'intent del pulsante «Aggiorna» resta: l'update riparte da solo appena può, il click non
  si perde. Chi trova il lucchetto occupato non cancella più il nome di chi lo tiene.
  Se i file del lucchetto non si aprono (creati da un'altra utenza) il controllo gira lo stesso e lo dice,
  invece di morire con le sue sorveglianze; e il giro dell'update rieseguito dalla CLI nuova, che non ha più
  un intent a rilanciarlo, aspetta il controllo cinque volte più a lungo.

## [0.98.20] — 2026-11-26

### Corretto
- Una dozzina di commenti e messaggi del codice dicevano cose non più vere, viste rileggendo i documenti:
  l'aggiornamento automatico e il controllo delle scadenze sono giornalieri, non settimanali; il consiglio per
  creare l'operatore lo metteva ancora nel gruppo `sudo`; la nota di `archive_desc_secret` diceva di ricreare solo
  il gateway (lo monta anche archive-mcp). La nota di `delta` e la descrizione del suo tool non nominano più un
  DB vero di un'installazione, e così due prove.

### Cambiato
- `delta` di archive-mcp (il confronto fra due fotografie dello stesso account) è spezzata in tre: il conto
  (`_ContoDelta`, al posto di una funzione annidata che cambiava variabili di fuori), lo scorrimento dei due DB
  e le avvertenze. Complessità da 15 a 3 (QUA-04, restano 36 funzioni). Comportamento identico su 3.000 scenari
  confrontati col codice di prima in due processi separati; tre prove nuove.
- `costruisci` (il costruttore dell'indice per la ricerca per senso) è spezzata in sei passi: dove va l'indice,
  in che modo si lavora (ripresa, incrementale, ricostruzione), che cosa dichiara l'indice di partenza, che cosa
  c'è da indicizzare, il file di lavoro, la chiusura del conto. Complessità da 15 a sotto 10 (QUA-04, restano 35
  funzioni). Comportamento identico su 900 storie di più passi sullo stesso indice; quattro prove nuove.
- `_risolvi_sessione` di archive-mcp (da un id o un prefisso alla sessione, e al DB che ne ha la fotografia più
  recente) è spezzata in tre: che cosa sa un singolo DB, l'errore del prefisso ambiguo, la scelta del DB che
  risponde. Complessità da 14 a 8 (QUA-04, restano 34 funzioni). Comportamento identico su 3.000 casi; quattro
  prove nuove, fra cui l'archivio col journal caldo che si salta senza fermare gli altri.

## [0.98.19] — 2026-11-26

### Corretto
- **Tutti i documenti riletti contro il codice** (63 file, una riga alla volta): una settantina di affermazioni
  che non tornavano più. Le più pesanti: il timer dell'aggiornamento automatico era detto «settimanale» ed è
  giornaliero; il check giornaliero fa otto sorveglianze e i documenti ne contavano cinque; ingest e giro
  notturno dell'indice erano detti «non coordinati» mentre si mettono in fila col lucchetto dell'archivio; un
  update interrotto si chiude da solo al lancio successivo e nessuna pagina lo diceva; la versione di `nlm` da
  installare sul PC era ferma alla 0.16.1 (anche nella pagina `/admin/nlm`: ora 0.16.5, quella del server); una
  «0.62.3» mai esistita era citata in sei pagine (è la 0.63.0); `example-bot` non diceva che senza
  `EXAMPLE_BOT_OWNER_ID` non risponde a nessuno; SECURITY.md chiamava «rebuild» un controllo mensile che non
  ricostruisce e non contava `H102` e `H103` nella provenienza. Da una pagina di roadmap sono usciti nomi di
  persone e dettagli personali; dalle altre i percorsi di una macchina di sviluppo.
- **Il contatto per le segnalazioni di sicurezza è solo la segnalazione privata di GitHub** (attiva sul repo):
  dai documenti esce l'indirizzo email personale del manutentore. ARCHIVE e RICERCA-IBRIDA non nominano più i
  DB veri di un'installazione né il modello di un PC: le misure restano, con la loro data.
- **L'installatore non resta appeso né mente quando un comando remoto va storto** (tre difetti vecchi di
  `_stream`, visti da Sagoma rileggendo lo spezzamento). Al tetto di tempo diceva «l'ho fermato» di un processo
  che sulla VPS poteva essere ancora vivo: ora dice che ha smesso di aspettarlo e che cosa guardare. La consegna
  dello script per stdin non aveva tetto (se il remoto non leggeva, si restava fermi prima ancora del tetto del
  comando): ora ne ha uno di 120 secondi. E se il lancio o l'invio fallivano, il canale restava aperto: ora si chiude.
- **Lo scanner dei segreti guarda due volte prima di dire rosso.** trufflehog segnala anche ciò che non riesce a
  verificare: quando la verifica remota falliva per un momento storto della rete, stringhe innocue della storia
  uscivano come «non verificabili» e `check.sh` (e il workflow degli scanner) arrossiva da solo, per tornare verde
  al rilancio. Ora un risultato non verificato si riguarda una volta dopo una pausa; uno verificato è rosso
  subito, senza riguardare. Se dopo il secondo sguardo nessuno è verificato, lo scanner dice «non ho potuto
  verificare» col motivo ed esce da non misurato, che non è un verde ma nemmeno un segreto trovato.

### Cambiato
- `applicabilita.yml` dichiara lo standard `1777-0.3` e, per nb1777-mcp, la crittografia propria (gli HMAC dei
  gettoni di conferma e dei link firmati): la superficie c'era nel codice e la dichiarazione diceva di no.
- `cmd_bootstrap` (il passaggio di un'installazione vecchia al canale degli aggiornamenti) è spezzata in sette
  passi con un nome: pacchetto, controlli di partenza, cartelle di lavoro, paracadute dei compose, base delle
  immagini, ripristino, migrazioni di partenza. Complessità da 20 a sotto 10 (QUA-04, restano 40 funzioni).
  Comportamento identico su 3.000 casi confrontati col codice di prima; nessuna prova la chiamava, ora sono 24.
- `cmd_archive_ingest` (indicizzare un file nell'archivio, diretto o passando da NotebookLM) è spezzata in sette
  passi: sorgente, nome del DB, percorso diretto, trascrizione, errore della trascrizione, lettura del testo,
  resoconto. Complessità da 18 a 6 (QUA-04, restano 39 funzioni). Comportamento identico su 6.000 casi
  confrontati col codice di prima; tredici prove nuove per le strade che nessuna percorreva.
- La `main` di `archive_indexer` è spezzata in un passo per modo (argomenti, `--migra-telegram`, `--migra`,
  `--retag`, `--classify`, indicizzare). Complessità da 16 a 6 (QUA-04, restano 38 funzioni). Comportamento
  identico su 6.000 righe di comando confrontate col codice di prima; dodici prove nuove, un modo per volta.
- `_stream` dell'installatore (legge riga per riga l'uscita di un comando lanciato sulla VPS) è spezzata in
  apertura del canale, tetto di tempo e lettura della coda. Complessità da 15 a 9 (QUA-04, restano 37 funzioni).
  Comportamento identico su 8.000 copioni con un canale finto; dodici prove nuove, fra cui lo script che
  viaggia per stdin e mai nel comando.

## [0.98.18] — 2026-11-25

### Aggiunto
- **Portainer, se è acceso, viene interrogato ogni giorno.** Non può avere un healthcheck (la sua immagine
  contiene solo il binario, senza shell né client HTTP): `tools/portainer-vivo.sh` lo interroga dall'host, e
  `vps1777 check` avvisa se smette di rispondere e quando torna. In `applicabilita.yml` l'assenza
  dell'healthcheck è un'eccezione dichiarata, col motivo, il sostituto e la data in cui si riguarda.

### Cambiato
- **Lo scaricamento e la verifica del pacchetto di una release sono riordinati** (QUA-04): `fetch_bundle`
  (complessità 19) è spezzata in scarica, impronta, firma, estrai, senza cambiare comportamento (identica
  su 1.500 casi generati, pacchetti malevoli compresi). Prima nessuna prova la chiamava: ora ogni suo
  rifiuto ha la sua.

### Corretto
- **Scaricando di nuovo il pacchetto di una versione, firma e certificato di prima non restano.** Se la
  release non aveva più la firma, quella vecchia rimasta nella cartella di lavoro veniva provata sul file
  nuovo: l'aggiornamento si fermava comunque, ma col messaggio sbagliato. Ora si tolgono prima di scaricare.
- **L'estrazione del pacchetto sceglie la strada prima di cominciare.** La strada senza i filtri di Python
  serve solo ai Python che non li hanno; prima ci si finiva anche per un errore qualunque nato durante
  l'estrazione. Visti tutti e due da Sagoma rileggendo `fetch_bundle`.

## [0.98.17] — 2026-11-25

### Cambiato
- **La lettura delle sessioni di Claude Code è riordinata** (QUA-04): `_iter_claude_code` (complessità 21)
  è spezzata in un lettore con un passo per specie di record, senza cambiare comportamento: ogni riga resa,
  nell'ordine, identica su 1.502 sessioni generate.
- **Il controllo dei segreti prima di un aggiornamento è riordinato** (QUA-04): la funzione che legge la
  sezione `secrets:` dei compose (complessità 20) è spezzata in tre passi, identica su 1.200 casi generati.
- **La stima della voce di un messaggio è riordinata** (QUA-04): `classify_voice` (complessità 19) diventa una
  regola per funzione, nell'ordine di precedenza di prima; identica su 8.024 testi composti.
- **La lettura di un export claude.ai è riordinata** (QUA-04): `_iter_claude_zip` (complessità 19) è spezzata
  in un passo per specie di membro, identica su 1.500 export generati.
- **Il controllo delle scadenze dei segreti è riordinato** (QUA-04): `secrets-status` (complessità 19) è
  spezzato nei suoi passi; esito, messaggi e stato scritto identici su 2.000 casi generati.
- `applicabilita.yml` dichiara lo standard `1777-0.2` (prima `1777-0.1.0`, che non aveva ancora lo strumento
  che misura i repo).

### Corretto
- Il plugin d'esempio `example-bot` restava acceso senza dire se era vivo: ora scrive un battito su file e
  il suo compose ha l'healthcheck, come il bot di serie.
- Il CHANGELOG della 0.98.16 ripeteva otto voci due volte (un errore nell'unire i rami): tolte le copie.

## [0.98.16] — 2026-11-25

### Aggiunto
- **I marcatori di conflitto si cercano anche in CI.** `tools/marcatori-di-conflitto.py` (con la sua
  autoprova, nel job lint e in `tools/check.sh`) fallisce se un file tracciato ha una riga che comincia con
  `<<<<<<< ` o `>>>>>>> `, o se è tracciato un `.rej` o un `.orig`. Prima lo cercava solo l'hook di
  pre-commit, che si attiva a mano e non vede una PR aperta da un'altra macchina. Visto da Sagoma.
- **I tipi si controllano (QUA-03, in semina).** `tools/tipi.py` lancia mypy (pinnato, con `uvx`) su servizi,
  plugin, `tools/`, `security/` e `installer/`, e lo confronta col censimento `tools/tipi.json`: oggi 153
  errori di tipo in 22 file. Nessun file nuovo con errori, nessun file censito che ne abbia di più; fino al
  30/04/2027, poi ogni riga rimasta diventa rossa. Nel job lint della CI e in `tools/check.sh`, con la sua
  autoprova. Prima nessun type checker girava, e `applicabilita.yml` dichiarava la riga «non applicabile»
  come se valesse solo per TypeScript. Visto da Sagoma.

### Corretto
- **Le rotte interne dell'archivio rispondono 404 anche a un header non ASCII.** Il confronto del segreto
  sulle stringhe sollevava un errore se l'header conteneva, per esempio, una «è»: il chiamante riceveva
  un 500 invece del 404 che nasconde la rotta. Ora il gateway confronta le impronte sha256 del segreto e
  del valore ricevuto: lunghe sempre uguali, così nemmeno la lunghezza del segreto entra nel confronto.
- **Il controllo del ledger delle feature dice che cosa non va invece di crollare.** Un `features.yaml`
  vuoto, una lista al posto della mappa, una voce che non è una mappa o un YAML rotto lo facevano uscire
  con un errore Python; ora esce 2 («non ho potuto guardare») con il motivo. In un repo senza
  `tools/vps1777.py` le voci dei sottocomandi diventano fallimenti che lo nominano, invece di fermare il
  referto a metà. Visto da Sagoma.
- **Un backup notturno fallito si sa il giorno dopo, non due notti dopo.** Il cron del container scrive
  l'esito di `backup.sh` in `backups/ultimo-esito`, e `vps1777 check` (il timer giornaliero) avvisa una
  volta per ogni giro fallito, e una volta quando torna a riuscire. Prima un giro fallito si vedeva solo
  quando l'ultima copia superava i due giorni. L'esito comincia a scriversi dal primo avvio del container
  con la versione nuova. Visto da Sagoma.

### Cambiato
- **Il gate anti-leak è riordinato** (QUA-04): la sua funzione principale (complessità 30) è spezzata nei suoi
  passi, senza cambiare comportamento. Prima le prove di ogni sua strada (da 24 a 54 rami su 54), poi un
  confronto su 130 repo finti con l'uscita identica.
- `tools/check.sh` lancia anche gli scanner del sorgente (Dockerfile, dipendenze, segreti nella storia),
  come fa `scanner.yml` in CI; il test che tiene check.sh al passo coi workflow ora guarda anche quello.
- ruff accende B904: un `raise` dentro un `except` dice da dove viene (`from err` o `from None`).
- La ricerca ibrida cita la fonte della sua fusione (Reciprocal Rank Fusion, SIGIR 2009) e dice in che
  cosa se ne discosta; CONTRIBUTING elenca il prefisso `refactor:`.
- `tools/scanner.sh segreti` in un worktree di git legge la storia come nel repo principale: prima ripiegava
  sulla lettura del disco, che entra anche nelle `.venv` non tracciate, e dava un rosso falso.
- **La semina degli script di `tools/` nel ledger delle feature finisce il 31/01/2027.** Dal 02/08 gli script
  non dichiarati davano solo avvisi, senza una data: dal 01/02/2027 saranno errori (la data è la stessa del
  censimento della complessità). `verify-features.py --oggi AAAA-MM-GG` legge scadenze e semine a una data
  scelta.
- **SECURITY.md, «Limiti crittografici dichiarati», rimesso al presente.** Diceva che i metadati di una
  release non scadono: dalla 0.98.13 il canale firmato scade dopo 45 giorni e ferma l'aggiornamento
  automatico; ora lo dice, con i due limiti che restano. E diceva di rigenerare la chiave dei backup
  «quando `age` avrà recipient post-quantum»: li ha dalla 1.3.0 (dicembre 2025); ora dice che vps1777
  non li usa ancora, che cosa servirebbe e quando si rivede (31/03/2027). Visto da Sagoma.
- `CODEOWNERS` nomina anche i file che istruiscono gli agenti (REVIEW.md, le istruzioni dei due server
  MCP, la disciplina della memoria), e dice perché la review dei proprietari non è obbligatoria.
- **La scrittura dell'archivio è riordinata** (QUA-04): `write_rows` (complessità 30), che scrive ogni
  caricamento nei DB, è spezzata nei suoi passi senza cambiare comportamento: lo stesso flusso dà lo stesso
  DB, verificato su 664 scenari col contenuto completo del database.

## [0.98.15] — 2026-11-25

### Corretto
- **`vps1777 archive-ingest` carica i `.zip`.** Un export o un bundle di Recupero Sessioni finiva sul giro di
  NotebookLM, che lo rifiuta sempre, dopo aver provato a mandarlo a Google: un bundle non si poteva
  caricare dalla riga di comando. Ora va diretto all'indexer, che riconosce lo zip dal contenuto.
- `release.yml`, quando la CI del commit taggato non è verde, consigliava di «ri-taggare»: i tag di versione
  non si rifanno (sono protetti). Ora dice di portare la CI al verde e rilasciare il numero successivo.
- Il README citava «H45» senza dire che cos'è: è una voce del registro di sicurezza.
- Le sigle e i nomi delle sessioni di lavoro che compaiono nel codice e nei documenti sono spiegati in
  CONTRIBUTING; quelle scritte come `@sigla` hanno perso la `@`, che su GitHub notifica un utente.
- **Un journal di SQLite lasciato da un'interruzione nel momento sbagliato non è più segnalato come guasto.** Se
  il lavoro di caricamento veniva ucciso subito dopo che SQLite aveva creato il file della transazione e prima
  che lo scrivesse, il file restava lì: il database era intero e leggibile, ma la riparazione lo dava per
  «fallito» a ogni giro. Ora, se nessun altro processo sta scrivendo, il file si toglie. Visto da Sagoma: la
  prova di resistenza a un'uccisione (STA-04) era rossa una volta su tre col PC carico.
- **Il controllo del registro di sicurezza dice «voce senza `id`» invece di crollare.** Una voce senza
  `id` lo faceva uscire con un errore Python incomprensibile: il cancello teneva, ma non diceva che cosa
  non andava. Visto da Sagoma rileggendo la riorganizzazione del controllo.

## [0.98.14] — 2026-11-24

### Aggiunto
- **Il README mostra il prodotto.** Tre schermate vere con dati inventati (l'installatore grafico, il pannello,
  la Mini App di Telegram), più l'immagine di anteprima per i link condivisi. Gli script che le rifanno stanno
  in `tools/schermate/`, e un controllo le fa rifare o confermare quando l'installatore cambia o la versione
  sale di un gradino.
- **«Primi 15 minuti» in inglese** (`docs/en/PRIMI-15-MINUTI.md`), col rimando in cima ai due README: provare
  il prodotto sul proprio PC prima di affittare una macchina.

### Modificato
- **Il codice dell'aggiornamento e del controllo del registro di sicurezza è riordinato** (QUA-04): le due
  funzioni più intricate (`cmd_update`, complessità 54, e il controllo del registro, 40) sono spezzate nei
  loro passi, senza cambiare comportamento. Prima di toccarle sono state scritte le prove di ogni loro
  strada: per l'aggiornamento da 2 rami su 80 a 80 su 80. Un controllo nuovo impedisce che il codice
  diventi più intricato: nessuna funzione nuova oltre complessità 10, nessuna di quelle censite che cresce
  (`tools/complessita.py`).
- **I controlli fra la documentazione italiana e quella inglese sono più stretti.** Prima il registro diceva
  solo «l'italiano non è cambiato da quando hai tradotto», e lo strumento che lo aggiorna si fidava: bastava
  lanciarlo e ogni traduzione tornava «fresca», anche senza averla toccata. Ora registra anche l'impronta
  della pagina inglese e si rifiuta di riallineare se l'italiano è cambiato e l'inglese no. In più: le due
  lingue devono avere la stessa struttura (titoli, esempi di codice, righe di tabella), e ogni pagina di
  `docs/` è o tradotta o dichiarata «solo in italiano», col motivo.

### Corretto
- **L'aggiornamento automatico non riprova ogni giorno una release già tornata indietro.** Se l'update
  automatico a una versione falliva e la macchina tornava indietro da sola, il timer giornaliero la
  riprovava al giro dopo, e a quello dopo ancora, finché non usciva una release nuova: ogni volta backup,
  servizi fermi per qualche minuto, rollback e un «❌» su Telegram. Ora la salta, lo scrive nel journal e
  aspetta la prossima. A mano e dal pulsante si può riprovarla. Visto da Sagoma rileggendo STA-06.
- Il messaggio dello spazio disco insufficiente diceva quanto spazio serve senza l'unità («ne servono
  2.0»): ora dice «2.0 GiB».
- README: «Debian 12 consigliata, su Debian 13 instabile» era vero ad agosto. Il collaudo del 23/11/2026 è
  riuscito per intero su Debian 13: ora dice che vanno entrambe e che cosa era instabile (i volumi cifrati).
- «Primi 15 minuti» diceva che il pannello ha sette schede: sono nove.

## [0.98.13] — 2026-11-24

### Sicurezza
- **L'aggiornamento automatico pretende un «canale» firmato e con una scadenza (H103, requisito SIC-15).**
  «Qual è l'ultima release» era una domanda fatta a GitHub senza firma: chi stesse in mezzo, o una cache
  ferma, poteva rispondere per mesi «l'ultima è quella che hai» e la macchina smetteva di ricevere le
  correzioni in silenzio. Ora un file piccolo, `canale.json`, dice qual è l'ultima stabile e **fino a quando
  quell'affermazione vale**: lo firma ogni settimana un workflow del repository, con una vita di 45 giorni.
  Il timer settimanale lo controlla a ogni giro. **Se il canale è scaduto, assente o la firma non torna,
  l'aggiornamento automatico si ferma e avvisa su Telegram**; quello a mano (`vps1777 update`) resta sempre
  possibile. Che cosa cambia per te: niente finché il progetto continua a firmare; se smettesse per più di
  un mese e mezzo, la tua macchina te lo direbbe invece di restare indietro senza dirlo. `vps1777 status`
  mostra lo stato del canale. Dettagli in `docs/UPDATE.md`, «Il canale firmato».
- Comando nuovo `vps1777 canale-verifica <file>`: rifà quel controllo su un file già scaricato.

### Aggiunto
- `applicabilita.yml`: che cosa il progetto dichiara di sé allo standard di ingegneria 1777 (che cosa espone,
  che dati tratta, con quali comandi si provano alcuni requisiti). Lo standard è ancora privato e il file lo
  dice in testa: chi legge da fuori vede la dichiarazione ma non può ancora rilanciare i controlli. Un presidio
  verifica che ogni file, comando e stringa nominati lì esistano ancora nel repo.
- **Il ritorno indietro dopo un aggiornamento malato è provato in automatico, su un'installazione vera
  (STA-06).** Due volte al mese `.github/workflows/rollback.yml` installa una release su una macchina pulita,
  la aggiorna, poi lancia un aggiornamento col controllo di salute forzato a fallire. Sono due prove: nella
  prima il prodotto deve tornare alla versione di prima; nella seconda il ritorno indietro viene spento
  apposta, e la prova deve accorgersene. Una prova che resta verde col meccanismo spento non misura niente:
  alla prima corsa il caso «spento» era verde per la ragione sbagliata (l'aggiornamento cadeva prima), e ora
  si pretende di aver visto scattare il controllo.
- `VPS1777_GITHUB_TOKEN` (facoltativo): la CLI lo usa solo per le chiamate all'API di GitHub, dove
  l'indirizzo è condiviso e il limite delle chiamate anonime cade a caso. Senza, tutto come prima.

### Corretto
- Il ripristino di un backup del livello archivio non stampa più due avvisi «config e segreti NON
  ripristinati»: quel backup per costruzione non li contiene (stanno nel backup core), e ora lo dice come
  un fatto. Su un ripristino quegli avvisi si leggevano come un guasto. Il backup di un'installazione senza
  ancora nessun archivio non avvisa più che le descrizioni «non sono state esportate».

## [0.98.12] — 2026-11-24

### Sicurezza
- **L'installazione riesce anche dove il numero utente 1000 è già occupato, con un rimedio provvisorio
  dichiarato (H102).** Sulle immagini cloud che hanno un utente predefinito l'installazione moriva al primo
  avvio: i servizi girano col numero 1000 e non potevano leggere i segreti dell'operatore, nato con un altro
  numero. Ora l'installatore mette l'operatore nel gruppo 1000 e, prima di ogni avvio, dà a quel gruppo la
  lettura dei segreti (`tools/permessi-servizi.sh`). **Il prezzo:** su quelle macchine chi ha il gruppo 1000
  (di norma l'utente predefinito) può leggere i segreti di vps1777. Sulle macchine dove l'operatore ha il
  numero 1000, come una VPS vuota, non cambia niente. È provvisorio per scelta: la cura pulita è far girare i
  servizi col numero dell'operatore, e quel giorno questo rimedio si toglie. Provato in un contenitore
  (11 controlli) e dal vivo su una macchina con l'uid 1000 occupato: installazione, aggiornamento e ritorno
  indietro riusciti.

### Aggiunto
- `VPS1777_SALTA_RIAVVIO=1` per `deploy.sh`: salta il riavvio di prova a fine installazione, dove la macchina
  non può riavviarsi senza perdere chi installa. Il referto finale lo scrive: «NON ESEGUITO».

### Corretto
- Su un sistema con `sudo-rs` (Ubuntu recente) l'installatore diceva «sudo 0.0.0 è più vecchio della 1.9.10»:
  ora dice che non riconosce quel sudo e perché le regole ad argomenti non si applicano.

## [0.98.11] — 2026-11-24

### Sicurezza
- **Il limite di frequenza sugli accessi conta la rete, non il singolo indirizzo IPv6.** Chi ha una connessione
  IPv6 dispone di miliardi di indirizzi nella stessa rete: cambiandone uno a ogni richiesta il limite su
  `/token`, `/register` e `/app/auth` non scattava mai. Ora si conta la rete /64; per IPv4 non cambia niente.
- **Nel registro degli eventi un tipo di rifiuto non nasconde più gli altri.** Il freno «60 eventi anonimi al
  minuto» era uno solo per tutti i tipi: sessanta richieste a un indirizzo qualunque bastavano a far sparire
  dal registro, per quel minuto, i tentativi sul segreto. Ora ogni tipo ha il suo minuto.

### Corretto
- La coda degli avvisi e le potature del registro degli eventi vengono portate su disco prima di prendere il
  posto del file buono: dopo uno spegnimento brusco il file poteva risultare vuoto.
- Un avviso già consegnato al bot non viene rimandato a ogni giro quando il disco non permette di svuotare
  la coda.
- Dopo una potatura il registro degli eventi non può più superare il tetto dichiarato di 20 MB prima della
  potatura successiva.

### Aggiunto
- **Le basi delle immagini non restano più indietro senza che nessuno lo veda.** Sono fissate per impronta, e a
  spostare l'impronta dovrebbe pensarci Dependabot ogni settimana; per quella di Python non l'ha fatto per due
  mesi (27/09 → 21/11/2026) e l'ha mostrato una scansione. Ora il controllo mensile confronta l'impronta fissata
  con quella che il registro dà oggi (`tools/base-cadenza.py`) e apre una segnalazione se una base è ferma da
  più di 45 giorni; se non riesce a misurare è rosso, non verde.

### Corretto
- Stessa cura della 0.98.10 negli altri due punti in cui un servizio ne chiama un altro: il gateway verso
  NotebookLM (stato del profilo, elenco degli artefatti, caricamento del profilo) e il bot quando chiede se il
  profilo c'è. Una risposta valida ma della forma sbagliata dava un errore nudo sulla pagina di amministrazione
  o dentro un comando del bot; ora vale «non lo so», come per un guasto di rete. 45 prove nuove col servizio
  finto, 18 rosse sul codice di prima.

## [0.98.10] — 2026-11-23

### Corretto
- **Una risposta guasta di un servizio interno non diventa più un errore nudo nella Mini App.** Il client con cui
  il gateway chiama i tool degli altri servizi leggeva la risposta dando per scontata la forma: una lista, una
  stringa, un risultato che non è un oggetto davano un'eccezione che nessuno aspettava. Ora ogni forma sbagliata
  è un errore dichiarato, col messaggio. Trovato verificando una segnalazione che avevo giudicato «discutibile»:
  i test sostituivano il client intero, quindi i suoi rami di errore non li percorreva nessuno. Ora c'è un
  servizio finto che si guasta a comando (500, irraggiungibile, lento, malformato): 19 prove.

### Modificato
- `notebooklm-mcp-cli` 0.16.2 → 0.16.5 (salto a mano: il cuore della libreria, dove sta il formato del profilo,
  è identico byte per byte fra le due versioni; la prova di contratto sui comandi passa), con pydantic, numpy,
  authlib e python-multipart agli ultimi rilasci di correzione.

### Tolto
- `tools/branch-verdetto.sh` e `tools/diagnosi-h55.sh`: due strumenti a mano che non servivano più. Il primo
  censiva decine di rami rimasti dopo le unioni, e da quando il repository li cancella da sé non ce ne sono; il
  secondo diagnosticava installazioni coi servizi di sistema lanciati da root, che nessun installatore produce
  dal luglio 2026. Restano nella storia di git.

## [0.98.9] — 2026-11-23

### Sicurezza
- **I gettoni dei link per scaricare e caricare file non finiscono più nel log degli accessi (H101).** Il filtro
  toglieva solo il segreto del gateway; i link firmati portano il loro gettone nell'indirizzo, e la riga di
  richiesta veniva scritta intera. Ora `?t=…` e `/carica/<gettone>` diventano `***`. Il gettone di scarico vale
  30 minuti e quello di caricamento è monouso, ma un log copiato altrove portava con sé link ancora validi.

### Corretto
- La revoca di un connettore dal pannello dice se è stata salvata: prima rispondeva «revocato» anche quando la
  scrittura su disco era fallita, e al riavvio il connettore sarebbe tornato.
- `/health?deep=0` e `?deep=false` non accendono più la sonda profonda (prima bastava che il parametro ci fosse).
- Un `code_verifier` con caratteri non ASCII dà un rifiuto (`invalid_grant`) e non un errore 500.
- Due commenti dicevano cose che il codice non fa (l'audit «cresce senza limite» con ritenzione zero; un rimando
  a una riga vuota). Tutte e sei vengono da segnalazioni di revisori automatici sul codice, verificate.
- Il README diceva «oltre 1.400 test»: era vero ma fermo da mesi (sono più di 1.800). Ora il numero è
  aggiornato e un presidio lo confronta col conto vero a ogni PR (`tools/tests/test_readme_conta_i_test.py`).

## [0.98.8] — 2026-11-23

### Sicurezza
- **L'operatore può lanciare con sudo solo ciò che la CLI usa davvero (issue #283).** Prima poteva lanciare
  `install`, `systemctl` e `chown` con qualunque argomento: fermare un servizio di sistema o prendersi una cartella
  di sistema passava. Le installazioni nuove hanno regole che vincolano anche gli argomenti
  (`tools/sudoers-operatore.sh`), e l'operatore non viene più messo nel gruppo `sudo`. Provato su una macchina
  vera (collaudo del 23/11/2026: aggiornamento e ritorno indietro funzionano con le regole nuove) e in un
  contenitore a ogni PR: 13 usi veri consentiti, 19 abusi negati; con la regola di prima la stessa tabella è
  rossa. Non è un confine: l'operatore resta equivalente a root tramite docker. **Le macchine già installate
  tengono le regole di prima** finché root non lancia il comando in `docs/OPS.md`.
- La CLI cambia il proprietario delle sue cartelle con `chown -hR`: un collegamento simbolico non porta più il
  cambio su ciò a cui punta.

## [0.98.7] — 2026-11-23

### Corretto
- **Chi installa senza bot Telegram può di nuovo aggiornare.** Gli installatori permettono di lasciare vuoto il
  token («bot in attesa»), ma l'aggiornamento contava quel vuoto come un segreto mancante e si fermava prima di
  cominciare: una macchina così restava alla versione d'installazione, anche con l'aggiornamento automatico acceso.
  Ora il token vuoto è riconosciuto come bot in attesa, viene detto e non ferma niente; un file che manca o un
  altro segreto vuoto fermano come prima. Trovato dal collaudo su macchina vergine del 23/11/2026.
- **Dopo un ritorno automatico alla versione di prima, «precedente» non è più uguale a «corrente».** La versione
  a cui si poteva tornare prima dell'aggiornamento fallito viene rimessa al suo posto.
- La prova del rollback forzato (prova 9) faceva fallire anche il controllo di salute dopo il rollback:
  l'aggiornamento usciva con «serve intervento» su un ritorno riuscito. L'aggancio di collaudo ora scatta una volta.
- Le prove empiriche lanciate da root non lasciano più il loro referto di proprietà di root.

### Documenti
- **Referto del collaudo su macchina vergine del 23/11/2026** in `docs/collaudi/2026-11-23.yml`: installazione da
  zero su Debian 13, due aggiornamenti, il primo rollback forzato mai visto, perdita e ripristino di dati, segreti
  e configurazione (79 secondi), e un aggiornamento ucciso a metà da cui la macchina si è ripresa da sola.
  `docs/COLLAUDO-VERGINE.md` ne riporta l'esito e che cosa guardare al prossimo.

## [0.98.6] — 2026-11-22

### Cambiato
- **Il pacchetto di runtime della release si può ricostruire e viene sempre uguale.** La ricetta è uscita da
  `release.yml` ed è in `tools/assembla-pacchetto.sh`: ordine dei file, data (quella del commit), proprietario, permessi e
  intestazione della compressione sono fissati. Prima due build dello stesso commit davano due impronte diverse.
  La CI lo costruisce due volte e confronta (`tools/tests/test-pacchetto-riproducibile.sh`). Il contenuto non
  cambia: confrontato file per file e permesso per permesso col pacchetto della 0.98.5. Le immagini dei container
  restano fuori da questa promessa, per scelta: prendono gli aggiornamenti di sicurezza al momento della build.

### Corretto
- **Un caricamento nell'archivio ucciso a metà non lascia più il database fuori dalle ricerche.** Trovato
  uccidendo apposta l'indicizzatore mentre scriveva: il database restava intero (un caricamento è una scrittura
  sola, e torna a com'era prima), ma accanto restava il segno della scrittura interrotta e l'archivio, che ha i
  dati in sola lettura, da quel momento lo saltava finché qualcuno non ci caricava un altro file. Succede
  davvero quando un export sfora il tetto di memoria. Ora il servizio `ingest` lo rimette leggibile subito dopo
  il lavoro morto e all'inizio di ogni lavoro (`ingest risana`), controlla che sia sano e lo scrive nell'esito.
  La prova lancia l'ingest vero, lo uccide con `kill -9` e verifica dati, indice di ricerca e rifacimento del
  lavoro (`services/gateway/tests/test_ingest_ucciso.py`).

### Aggiunto
- **Tre scanner in più leggono il sorgente a ogni PR e ogni lunedì** (`tools/scanner.sh`, workflow «Scanner del
  sorgente»): hadolint e `trivy config` sui Dockerfile, osv-scanner sulle dipendenze dei lockfile, trufflehog sui
  segreti vivi in tutta la storia. Immagini fissate per impronta. Prima di ogni corsa lo strumento pianta un
  guasto per classe (un Dockerfile senza `USER`, una versione vulnerabile nel lockfile) e pretende il rosso. Alla
  prima corsa: nessuna vulnerabilità, nessun segreto; due eccezioni dichiarate col perché in `.hadolint.yaml` e
  `.trivyignore.yaml` (versioni apt non fissate; Caddy col modulo DNS che gira come root con le sole capacità
  necessarie).
- ruff controlla anche i comandi passati alla shell (S602, S604, S605): l'unico `shell=True` del repo, in
  `tools/verify-features.py`, porta accanto il perché.

### Documenti
- La guida ai guasti spiega che cosa fare quando il deploy si ferma perché la chiave SSH della macchina è
  cambiata (dalla 0.98.3). SECURITY.md dice che il pacchetto si può ricostruire. Tolta da `docs/NB1777.md` una
  sigla interna che non diceva niente a chi legge.

## [0.98.5] — 2026-11-22

### Sicurezza
- **Un database riservato non entra più nelle ricerche quando il suo ruolo non si riesce a leggere (H100).** Se la
  prima lettura del ruolo falliva (il file bloccato per un attimo), il database diventava «non dichiarato», cioè
  dentro il perimetro di default: la ricerca subito dopo poteva riuscire e restituirne il contenuto. Ora vale
  «illeggibile»: resta fuori, non viene contato nemmeno fra quelli fuori, ed è dichiarato fra i non contati.

### Corretto
- Archivio: un database che non si lascia leggere durante una ricerca va fra i saltati (prima solo nel log); una
  query oltre i 2000 caratteri è rifiutata dicendolo; il verdetto sull'indice non dice «verificato» con zero
  risultati guardati; una mappa dei temi rovinata non è più detta «non ancora calcolata». Log in UTC.

### Documenti
- **SECURITY.md dice che cosa si conserva, perché e fino a quando** (nove righe, con scritto dove una scadenza non
  c'è), e ha una sezione sui **limiti crittografici dichiarati**: backup cifrati con chiave classica, firma classica
  del canale di aggiornamento, metadati di release senza scadenza.
- Corrette tre frasi che il codice smentiva: i segreti non stanno «su tmpfs» (con compose è un bind-mount del file
  dell'host); «container non-root» ora nomina l'eccezione del job di backup. Tolti dal documento di sicurezza i nomi
  interni di sessione.

## [0.98.4] — 2026-11-22

### Corretto
- **Il controllo di salute di Cloudflare Tunnel poteva solo fallire.** Usava una shell (`CMD-SHELL … | grep`) che
  nell'immagine di cloudflared non esiste: il container restava «unhealthy» anche col tunnel su. Ora usa
  `cloudflared tunnel ready`, senza shell. Non provato con un tunnel vero.
- **nb1777 non restituisce più un id «probabile» come certo.** Quando l'id di una fonte, di un artefatto o di un
  notebook appena creato non si poteva stabilire, si ripiegava sull'ultimo della lista: su un id sbagliato poi si
  rinomina o si cancella la cosa sbagliata. Ora l'operazione è detta riuscita e l'id no, con cosa fare.
- **nb1777 rilegge dopo aver rinominato o cancellato un notebook**, invece di fidarsi del codice d'uscita.
- **L'ack della memoria non si perde più in silenzio.** Lo stato si scrive in modo atomico; se non si salva, il tool
  lo dice invece di rispondere «registrato»; uno stato rovinato lascia una riga nel log.
- **Il gate anti-leak non chiude verde su file che non ha potuto leggere** (esce 2 e li elenca), e dice quanti file
  ha saltato perché binari. Il confronto dei tre installatori esce 2 se un asse non trova più niente. Il registro
  dei rilievi non passa senza SECURITY.md e pretende `si_sfrutta_oggi` sulle voci accettate.
- **Il ciclo delle notifiche del bot non può più morire in silenzio.** Una risposta di forma inattesa da una coda
  sollevava un errore non catturato: il ciclo si chiudeva per sempre, col container ancora «healthy», e i promemoria
  non arrivavano più. Ora la forma si controlla e un giro fallito si logga e si riprova.
- Il bot: l'ack senza mittente non passa (stessa regola fail-closed dei comandi); all'utente va il tipo dell'errore,
  non il testo intero; un file del segreto indicato e illeggibile, o un `TELEGRAM_OWNER_ID` che non è un numero, lasciano
  una riga nel log. L'OCR lavora al più due immagini insieme e ha un tempo massimo sul socket. Log di bot e OCR in UTC.
- I plugin d'esempio: il bot risponde solo al proprietario (`OWNER_ID` era dichiarato e mai letto) e non ripiega in
  silenzio su un altro token; entrambi hanno il tetto ai log.

### Cambiato
- **CI**: ogni job ha un tempo massimo; pytest e pyyaml hanno una versione fissata, la stessa in CI e in
  `tools/check.sh`; la release pubblicata viene riletta (i quattro allegati); il nome del tag deve avere la forma
  vX.Y.Z; uno scan Trivy saltato perché l'immagine non si trova fallisce; il giro mensile fallisce se la cadenza di
  nlm non si è potuta misurare. Un test tiene uguali le liste dei servizi nei workflow.
- nb1777: al più 4 domande a NotebookLM in corso insieme; gettone di conferma delle cancellazioni a 128 bit;
  nel messaggio d'errore la versione di nlm è quella fissata.

## [0.98.3] — 2026-11-22

### Sicurezza
- **Gli installatori si fermano se la chiave SSH della macchina è cambiata (H99).** `deploy.sh` toglieva la voce
  da `known_hosts` a ogni corsa e l'installer web accettava qualunque chiave. Ora la prima si accetta e si ricorda;
  una chiave diversa chiede conferma («l'hai riformattata tu?»; senza terminale: `VPS1777_NUOVA_CHIAVE_HOST=1`;
  nell'installer web una casella).

### Aggiunto
- **Il controllo giornaliero avvisa se i backup non escono dalla macchina.** `tools/backup-pull.sh` lascia sulla
  VPS la data dell'ultima copia fuori macchina; se ha più di 3 giorni, o se ci sono backup e nessuna copia risulta
  mai uscita, arriva una notifica (una, e un'altra quando torna fresca). Portarli fuori è un gesto a mano: sulla
  macchina di riferimento l'ultima copia fuori aveva tre mesi e niente lo diceva.

## [0.98.2] — 2026-11-22

### Sicurezza
- **I valori del pannello non entrano più nel testo di uno script eseguito sulla macchina senza un controllo vero
  (H97, completa H9).** `deploy.sh --apply` ne controllava la forma con `echo | grep`, che giudica riga per riga:
  un valore con un a-capo passava. E l'URL pubblico ammetteva qualunque carattere dopo la prima «/». Ora la forma
  si controlla sull'intera stringa, con elenchi chiusi di caratteri; lo stesso vale per i campi digitati.
- **L'installer locale risponde solo alla propria pagina (H98).** Non guardava `Host` né `Origin`: un altro sito
  aperto nel browser poteva avviare o chiudere un'installazione e, con un nome che cambia indirizzo, leggerne il
  risultato. Il README dell'installer dice ora dove va ciascun dato, invece di «le credenziali non lasciano il PC».
- **Una chiave age esistente non viene mai sovrascritta.** Se il file c'era ma senza la riga della chiave pubblica,
  l'installer lo riscriveva: i backup fatti con quella chiave non si sarebbero più aperti.

### Corretto
- **`deploy.sh` conferma il Funnel da fuori anche nel percorso principale.** Stampava «Funnel HTTPS attivo» dopo
  tre comandi il cui errore era ignorato; il ramo `--apply` e l'installer lo verificavano già. Ora, se il Funnel
  non risponde, apre il fallback sulla 8080 e lo dice.
- L'installer ferma un comando remoto che non finisce (due ore), non inghiotte più gli errori del canale SSH,
  rilegge l'impronta del pacchetto arrivato prima di estrarlo, rilegge l'ACL di Tailscale dopo averla scritta, dice
  se non è riuscito ad aprire il fallback e chiude con un errore se la macchina non torna dopo il riavvio.
  Un'installazione che finisce senza dichiarare un esito non risulta più riuscita.
- Le righe di `.env` si scrivono in modo atomico (file provvisorio a 600 e rinomina) in tutti e tre gli installatori.

### Cambiato
- **Le nove prove empiriche e il loro lanciatore non danno più un verde senza una misura.** Riletti col catalogo di
  requisiti: la prova 1 usciva PASS anche quando nessuna misura aveva risposto; la 3 stampava la risposta data a un
  indirizzo pubblico e non la giudicava (ora pretende 403, misurato sulla macchina viva); la 8 passava con zero
  direttive controllate o senza controprova; la 5 chiudeva con una frase fissa di agosto. Il lanciatore dà a ogni
  prova un tempo massimo, guarda prima il codice d'uscita e poi il testo (un FAIL col testo «non eseguibile» veniva
  declassato), scrive il referto in modo atomico e lo rilegge, e non esce più 0 se mancano prove o non sa quante
  dovrebbero essere. Il gate di onestà non legge più il referto di un giro precedente.
- **`prove.elenco`**: l'elenco delle nove prove viaggia col pacchetto di rilascio. Sulla macchina installata git non
  c'è, quindi il lanciatore non poteva accorgersi di una prova mancante proprio dove il pacchetto si usa.
- **La prova 6 non copia più il volume intero**: per distinguere «dati» da «vuoto» basta il primo mebibyte. Sulla
  macchina viva copiava 14,7 GB in `/tmp`, due volte. Usa la stessa immagine con impronta del backup, non più
  `alpine` senza versione.
- Le prove datano in UTC, trovano il repo con la stessa riga, danno un tempo massimo alle chiamate a docker e a
  systemd, e passano indirizzi, porte e percorsi come argomenti invece che dentro il testo di un comando. La prova
  7 riconosce il proxy dal servizio dichiarato nello stack, non da un nome che gli somiglia. La prova 9 ha un tempo
  massimo sull'update provocato, non esce più in silenzio se lo stato non si legge e toglie il suo log a prova riuscita.
- Il README delle prove spiega le sigle interne e dice quali prove sono state viste rosse e quali no.

## [0.98.1] — 2026-11-22

**Gli strumenti attorno alla CLI riletti col catalogo di requisiti: backup, restore, rotazione dei segreti, hook.**

### Sicurezza
- **Un backup con una copia fallita non viene più scritto (completa H87).** Se la copia dei segreti, del `.env` o dei
  marchi della mappa dei temi falliva, lo script avvisava, stampava «Config + secrets archiviati» e usciva 0: un
  backup senza i segreti non si ripristina, e senza i marchi un tema riservato torna visibile dopo il restore. Ora
  una copia fallita di un file che c'è ferma il backup, come già un volume non salvato.
- **Il restore guarda che lo stack sia davvero fermo prima di svuotare i volumi.** Se `docker compose down` falliva,
  l'errore era zittito e si proseguiva.
- **La rotazione dei segreti scrive tutto o niente, e il token del bot incollato non resta sullo schermo.**
- **L'hook di commit non porta più un percorso personale**: un gate locale più severo si dichiara con
  `git config vps1777.gate-locale <percorso>`; senza, vale quello del repo. In più rifiuta i marcatori di conflitto.

### Cambiato
- **Tre controlli dei documenti non escono più verdi a vuoto**: con zero cose esaminate l'esito è «non misurato» (2).
- Caricare un indice per senso sulla VPS rilegge l'impronta del file arrivato; se non si riesce a sapere se l'indice
  remoto esiste ci si ferma, invece di ricostruirlo da zero.
- Il pull dei backup sul PC ha un tempo massimo e non lascia un archivio troncato col nome definitivo.
- I due README non usano più «sicuro» e «secure» senza una prova accanto; un test tiene la regola.

## [0.98.0] — 2026-11-22

**Pannello admin, indicizzatore, Mini App e CLI riletti col catalogo di requisiti: quattro fette, un'ottantina di correzioni.**

### Sicurezza
- **Uno snapshot interrotto non viene più usato per un rollback (H96).** Se il salvataggio dei volumi prima di un
  update si fermava a metà, la cartella restava e risultava «la più recente»: un `rollback --with-data` avrebbe
  ripristinato da un archivio troncato. Ora uno snapshot senza `meta.json` non conta, e quello nato a metà si toglie.
- **Un registro delle migrazioni che non si legge ferma l'update**, invece di valere «nessuna migrazione applicata»
  (le avrebbe rilanciate tutte). Il registro si scrive tutto o niente.
- **Uno stato dell'updater corrotto non si perde in silenzio**: il file viene messo da parte e il giro dopo guarda la
  salute dello stack prima di dire «già aggiornato».
- **Un elenco delle sessioni admin che non si legge chiude, invece di aprire (H95).** Se il file dei logout era
  rotto, un cookie già chiuso tornava valido fino a 8 ore. Ora valgono solo le sessioni aperte dopo, il file viene
  messo da parte e l'audit lo dice.
- **Il file del primo setup nasce già chiuso (0600) e si scrive tutto o niente.** Prima, per un istante, i segreti
  del modulo avevano i permessi di default; se non si riesce a cancellarlo alla scadenza, l'audit ora lo dice.
- **La richiesta di aggiornamento dalla Mini App si scrive tutta o niente**, come già quella del pannello: la CLI
  dell'host non può più leggerla a metà. Una versione che non si interpreta non è mai «più nuova».
- Un `initData` enorme o con troppi campi non viene nemmeno analizzato; domanda e ricerca della Mini App hanno un
  tetto di lunghezza.

### Cambiato
- **Un archivio che non si legge non sembra più vuoto**: la pagina dice «non leggibile adesso» invece di «0 messaggi».
- **Ciò che l'indicizzatore salta lascia una lapide**: righe JSONL rotte (una sola, col conto), membri JSON rotti di
  un export claude.ai o Telegram, pagine PDF illeggibili, PDF di un bundle troncato al tetto.
- «Check eseguito» non compare più se lo stato non si è potuto salvare; senza una versione nota la Mini App dice
  «non verificato» invece di «aggiornato».
- Il pannello non tiene più in memoria per sempre gli IP che hanno sbagliato la password.

### Corretto
- La CLI non dice più «notifica mandata» se Telegram non ha risposto, né «tutti i secret entro la soglia» se ne
  mancano di attesi; «modello verificato» si dice dopo aver riletto le impronte nel volume.
- L'avviso di un comando fallito a mano usa il repo giusto anche con `--home`, e non afferma più che la macchina
  «resta alla versione precedente» quando non può saperlo.
- I download della CLI hanno un tetto ai byte; la storia degli update tiene le ultime 200 righe.
- Un corpo JSON valido che non è un oggetto (`[1]`) faceva rispondere la Mini App con un errore interno: ora 400.
- Lo scarico di un artefatto (pannello e link firmati) chiude la connessione verso nb1777-mcp anche se chi scarica
  se ne va prima dell'inizio.
- `archive_view`, la funzione più intricata del pannello, è spezzata in quattro; `verify_init_data` in due.
- La risposta del servizio OCR si legge con un tetto; un posticipo scritto a mano senza fuso orario non rompe più
  la pagina dei secret.

## [0.97.0] — 2026-11-21

**Il gateway riletto riga per riga con un catalogo di requisiti: trentacinque correzioni fra OAuth, proxy e audit.**
Due modelli diversi hanno applicato lo stesso catalogo alla prima fetta del codice (OAuth, proxy, rotte); ogni loro
rilievo è stato riletto sul codice prima di toccare qualcosa.

### Sicurezza
- **Senza scrittura su disco niente rotazione del refresh (H94).** Se la revoca del refresh appena usato non si
  riusciva a salvare (disco pieno), il gateway emetteva lo stesso quello nuovo: dopo un riavvio il vecchio tornava
  valido. Ora risponde 503 e il client riprova; lo stesso per una registrazione di connettore non salvata.
- **Il freno dell'audit copre anche le rotte interne (completa H88).** I rifiuti di `/internal/*` raggiunti da fuori
  e i `/token` con un client sconosciuto scrivevano una riga a richiesta. E con `AUDIT_RETENTION_DAYS=0` il tetto di
  20 MB non veniva applicato.
- **Il segreto di firma dei token deve avere almeno 32 byte.** Quello generato dall'installer ne ha 48; un valore
  corto messo a mano ora viene rifiutato, con un avviso all'avvio.
- **Il confronto del segreto nell'URL usa `hmac.compare_digest`**: quello fatto in casa lasciava misurare la
  lunghezza.
- **L'indirizzo dell'admin non compare più nel log di avvio.**

### Cambiato
- **Un servizio lento non blocca più tutto il gateway.** Ogni upstream può tenere al più il 40% delle connessioni
  (`GATEWAY_LIMIT_CONCURRENCY`); oltre, la richiesta riceve subito 503 con `Retry-After`. Il corpo di una richiesta
  deve arrivare entro 120 secondi.
- **L'elenco dei refresh revocati non cresce più per sempre**: ogni revoca esce quando il suo token sarebbe scaduto
  comunque. Il file si allarga soltanto (chiavi nuove `scadenze`), quindi la 0.96.0 lo legge ancora.
- **La pagina dell'audit dice se ci sono righe illeggibili** o se il registro non si legge, invece di mostrare un
  elenco più corto; la Mini App riceve gli stessi due campi. La potatura conta le righe rotte che toglie.
- Un batch con centinaia di chiamate a tool lascia nell'audit le prime 20 righe e un conteggio.
- Il limitatore per IP ha un tetto alle chiavi in memoria (20.000).

### Corretto
- La connessione verso l'upstream si chiude anche quando il client se ne va prima che la risposta cominci.
- Uno stato OAuth o una coda degli avvisi che c'è ma non si legge viene messo da parte e detto nell'audit, in ogni
  caso (prima, su un errore di lettura, la scrittura successiva lo sovrascriveva).
- `/internal/archive/*` con un corpo JSON che non è un oggetto risponde 400 invece di un errore interno.
- I codici di autorizzazione mai scambiati escono dalla memoria alla scadenza.
- Otto variabili del gateway mancavano dalla tabella del suo README; un test ora confronta le due liste.

### Da sapere
- **Tornare a una versione precedente alla 0.95.0 fa perdere l'elenco dei refresh revocati**: dalla 0.95.0 il file
  ha una forma che le versioni più vecchie leggono come vuota. Dopo un ritorno così indietro conviene revocare i
  connettori da `/admin/connettori` e ricollegarli.

## [0.96.0] — 2026-11-21

**I sei rilievi di sicurezza rimasti aperti dal giro di revisione sono chiusi (H88-H93).**

### Sicurezza
- **Un update ucciso a metà non lascia più lo stack fermo (H93).** Se il processo moriva fra lo spegnimento e
  la riaccensione (connessione caduta, timeout, memoria), lo stack restava giù e ogni update successivo diceva «già
  aggiornato». Ora il giro dopo se ne accorge e lo chiude: registra l'update se era arrivato in fondo, altrimenti torna
  alla versione precedente.
- **L'audit del gateway ha un tetto (H88).** Non supera 20 MB (restano le righe più nuove, e una riga dice quante sono
  state tolte), e le richieste anonime sbagliate non possono più gonfiarlo: oltre 60 al minuto si contano soltanto.
- **Un refresh token già usato che viene ripresentato chiude tutta la sua catena (H89).** Prima veniva rifiutato solo
  quel token; chi lo aveva rubato e usato per primo restava dentro. Il connettore va ricollegato, e arriva l'avviso.
- **Gli argomenti passati a `nlm` non possono diventare opzioni (H90).** Un id o una domanda che cominciava per «-»
  veniva letto come opzione della CLI. Ora ogni valore che viene da fuori passa dopo `--`: anche un titolo come
  «-1 giorno» funziona.
- **Il plugin docker-compose si installa solo se l'impronta combacia (H91)**, nei due installer.
- **Gli artefatti scaricati da NotebookLM hanno una scadenza e un tetto (H92).** Prima di ogni download si tolgono
  quelli più vecchi di 30 giorni e, se serve, i più vecchi finché il totale sta sotto 5 GB (`NLM_ARTIFACTS_GIORNI`,
  `NLM_ARTIFACTS_MAX_MB`). Sono copie: si riscaricano da NotebookLM.

## [0.95.4] — 2026-11-21

**Ogni container ha i suoi tetti di risorse.**

### Cambiato
- **Ogni container ha i suoi tetti di memoria, CPU e processi**, anche quelli degli overlay: mancavano la memoria
  dell'OCR (ora 1 GB, picco misurato 216 MiB) e del backup (1 GB), e tutti e tre i tetti di Caddy, cloudflared,
  Portainer e dei due plugin d'esempio. I valori di Caddy, cloudflared e Portainer sono larghi e non misurati su
  un'installazione viva: se ti stanno stretti, dillo in una issue.
- Le quattro voci accettate del registro di sicurezza (H24, H28, H56, H83) dicono per iscritto se il rischio si
  sfrutta oggi.

## [0.95.3] — 2026-11-21

**Correzioni da una revisione esterna dell'archivio: la mappa dei temi si chiude se le scelte non si leggono.**

### Sicurezza
- **Un file dei marchi dei temi corrotto riapriva i temi riservati.** Se `marchi.json` c'era ma non si leggeva, il tool
  `temi` lo trattava come «nessuna scelta» e un tema marcato riservato tornava visibile. Ora la mappa non si mostra
  finché il file non torna leggibile, e un marchio che non si capisce vale «riservato».
- **Il ruolo di un DB non si perde se per un attimo non si legge.** Un DB riservato bloccato da una scrittura diventava
  «non dichiarato» ed entrava nel perimetro di default: ora vale l'ultimo ruolo letto.
- La telemetria di onnxruntime (comparsa con la 1.32) è spenta; il container dell'archivio non ha comunque uscita su
  Internet. L'immagine opzionale `caddy-dns01` applica gli aggiornamenti Alpine alla costruzione.

### Corretto
- **I parametri di lettura hanno un tetto**: `before`/`after` di `get_context`, `limit` di `get_conversation`,
  `get_session` e `get_stirpe`, `top` di `list_projects`, `snippet_tokens`, `k_rrf`. Con `before=-1` usciva un intero
  progetto col testo pieno; con `k_rrf=-1` una divisione per zero.
- Le descrizioni dei tool non nominano più una persona: dicono «il proprietario».
- `describe_databases` marca `non_letto` un DB che non si è potuto leggere (prima sembrava vuoto); `precedenti` riporta
  `parziale`; un DB sparito a metà di `count` o `check_term` finisce fra i non contati; la redazione spenta con
  `ARCHIVE_REDACT=0` lo scrive nel log.
- Il README di `archive-mcp` dice diciannove tool (mancava `temi`) ed elenca `ARCHIVE_REDACT`, `ARCHIVE_DESC_SECRET` e
  `LOG_LEVEL`.

## [0.95.2] — 2026-11-21

**Le immagini applicano gli aggiornamenti Debian alla costruzione.**

### Sicurezza
- **Le immagini applicano gli aggiornamenti Debian usciti dopo la base** (`apt-get upgrade` alla costruzione): dopo la
  0.95.1 la scansione trovava ancora `zlib1g` in tutte e cinque. L'immagine opzionale `caddy-dns01` passa alla base
  Caddy corrente (libreria standard di Go, `x/net`, `grpc` e altre).

## [0.95.1] — 2026-11-21

**Le immagini assorbono davvero le correzioni di sicurezza: base Debian e librerie aggiornate.**

### Sicurezza
- **Le immagini portavano CVE con correzione già pubblicata (#404), e ricostruirle non le toglieva.** La base
  `python:3.12-slim` è fissata per digest dal 27/09 e le librerie vengono dal lock: il giro mensile contava 216 CVE a
  ottobre e 368 a novembre. Ora il digest della base è quello corrente (openssl, pcre2, brotli) e nei lock sono
  aggiornate certifi, joserfc, filelock, dnspython, opentelemetry-api e fastmcp (3.4.4 → 3.4.11), oltre alle undici
  librerie delle PR automatiche (#523-#525: starlette, pydantic, onnxruntime, Caddy e altre).
- **Il controllo mensile dice cosa serve davvero.** Non promette più «basta ricostruire» e non crea più tag da solo:
  apre una issue con i pacchetti da aggiornare e i tre passi per farlo.

## [0.95.0] — 2026-11-21

**Un giro di revisione di tutto il codice: tre difetti di sicurezza chiusi e una ventina di correzioni.**

### Sicurezza
- **Il blocco degli endpoint interni nel proxy si aggirava con `..` (H85).** `…/x/../internal/…` superava il controllo
  sul prefisso e arrivava al servizio come `/internal/…`; il proxy inoltrava anche l'header interno mandato dal client.
  Ora un percorso con segmenti `.` o `..` riceve 404 e gli header `x-vps1777-*` del client non passano.
- **Le pagine admin scrivevano `?kind=` nell'HTML senza escape (H86).** Un link aperto da loggato poteva aprire un form
  che si portava via il campo csrf. Il tipo ora vale solo «ok» o «err».
- **Un backup usciva 0 anche se un volume non si era salvato (H87).** Il dump fallito era un avviso; ora il backup
  muore prima di cifrare, nomina il volume e non lascia archivi incompleti.
- **Lo stato OAuth su disco si scrive tutto o niente.** Un file troncato faceva ripartire vuoto l'elenco dei refresh
  già usati (che tornavano validi) o dei connettori. Un file che c'è ma non si legge ora viene messo da parte e detto
  nell'audit; se è l'elenco delle revoche, valgono solo i refresh emessi dopo.
- **Un refresh token già usato che viene ripresentato manda un avviso su Telegram**, oltre al rifiuto di prima.

### Corretto
- **`vps1777 rollback` fatto due volte metteva il tag di una versione coi digest dell'altra.** Ora i digest precedenti
  seguono lo scambio fra versione corrente e precedente.
- **Un rollback automatico poteva fermarsi a metà con lo stack giù** (un restore fallito, le unit systemd): ora ogni
  passo è protetto, lo stack viene rialzato comunque e l'avviso dice quali passi non sono riusciti. Un errore mentre
  l'update applica i file nuovi ora fa partire il rollback invece di lasciare i file a metà.
- **`rotate-secret.sh admin_password` leggeva la password nella variabile `PWD`** (in bash è la cartella corrente):
  senza terminale la password generata non scattava mai.
- **`restore.sh` fermava lo stack prima di sapere se il backup si poteva leggere** (chiave sbagliata, file troncato,
  snapshot vuoto), e copiava l'intero snapshot in `/tmp` prima di usarlo. Ora controlla prima e usa i tar dove sono;
  «Restore completato» non esce più se segreti o volumi non sono stati ripristinati.
- **`backup.sh` cercava i volumi col nome della cartella del repo** invece di `vps1777`: in un clone con un altro nome
  ogni update si fermava al backup.
- **Caricare un `.db` con il nome di un archivio esistente lo sostituiva in silenzio.** Ora viene rifiutato: si
  sceglie un altro nome o si elimina prima quello che c'è.
- **Eliminare un archivio lasciava sul disco il suo indice per senso** (dalla pagina e dalla Mini App), e «Elimina»
  cercava il nome normalizzato invece di quello della riga.
- **Una riga JSON valida ma non-oggetto faceva cadere un intero ingest** e il file caricato spariva senza esito. Ora la
  riga si salta e si conta, e un errore imprevisto dell'indicizzatore arriva comunque come esito leggibile.
- **Lo stato degli aggiornamenti e la richiesta di update si scrivono tutto o niente**: una lettura a metà poteva far
  perdere la richiesta o la versione nota. Il file dei marchi dei temi, se c'è ma non si legge, non viene riscritto.
- **Il profilo NotebookLM caricato da `/admin/nlm` veniva letto per intero in memoria** prima del controllo dei 5 MB.
- **Il limite di richieste per IP non dimenticava mai gli indirizzi visti**: ora le voci scadute si tolgono da sole.
- Un percorso non valido nel proxy (`a%00b`) riceve 400 invece di un errore interno.

### Corretto (archivio, NotebookLM, bot)
- **Durante un caricamento nell'archivio tutte le ricerche fallivano.** Il DB in scrittura ha accanto un journal, e i
  tool lo leggevano come «scrittura morta a metà» fermandosi per tutti i DB. Ora quel DB si salta e la risposta lo
  dice (`saltati`); chi cerca un `uuid` che sta lì riceve l'errore, non un falso «non c'è». Nello stesso momento la
  redazione dei valori dell'anagrafica si spegneva: ora tiene quelli dell'ultimo giro buono.
- **Un file `.db` che non è SQLite (o è corrotto) rompeva `get_context`, `get_many`, `list_projects` e le schede** per
  tutti i DB: ora viene saltato e dichiarato.
- **Un guasto del DB veniva detto «sintassi FTS5 non valida»** (la ricerca interrotta dal tetto di tempo, un DB
  bloccato): `count` perdeva il suo `parziale: true`. Ora solo gli errori di sintassi lo sono.
- **`get_context` rispondeva vuoto per una riga senza data**, e `temi(al="2026")` (solo l'anno) dava zero temi.
- **Una parola con le virgolette dentro (`27"curvo`) faceva cadere il ramo per parole della ricerca per senso.**
- **Le notifiche che Telegram non accettava andavano perse** (il bot svuota la coda quando le preleva): ora quelle non
  consegnate si riprovano ai giri dopo. **Il bot non va più in ciclo di riavvii** se all'avvio Telegram non risponde o
  rifiuta il token: resta su col battito acceso e riprova (prima un update in quel momento tornava indietro).
- **`studio_wait` poteva dormire oltre il suo tetto di 25 secondi** (con `poll_interval` alto la chiamata cadeva), e per
  un id che nel notebook non c'è rispondeva «in corso» per sempre: ora dice `trovato: false`.
- **Un link di scaricamento con caratteri non ASCII nel gettone dava errore 500** invece di «il link non vale».
- **Il servizio OCR con un `Content-Length` negativo leggeva oltre il suo tetto.**

### Cambiato (infrastruttura)
- **Caddy, cloudflared, backup e Portainer hanno un tetto ai log** (10 MB × 5), come gli altri container: prima il log
  di Caddy, una riga per richiesta, poteva riempire il disco.
- Il job notturno dell'indice non può più andare in swap oltre il suo tetto di memoria (`memswap_limit`).
- Due controlli della CI non danno più verde senza aver guardato niente: il ledger delle feature senza voci, e il
  confronto dei lock quando non legge nessun pacchetto.

## [0.94.2] — 2026-11-07

**La mappa dei temi mette i vocali nel mese dell'audio, non in quello del caricamento.**

### Corretto
- **La mappa dei temi metteva tutti i vocali a settembre 2026.** Il loro `ts` è l'ora del caricamento: la domanda «di cosa
  ho parlato a settembre?» riceveva audio di maggio. Ora la data viene dall'etichetta `voce:AAAAMMGG`, e una data messa
  dall'export non conta come data del contenuto.

## [0.94.1] — 2026-11-07

**La mappa dei temi si può calcolare davvero: l'immagine ha il suo costruttore.**

### Corretto
- **La 0.94.0 non conteneva il costruttore della mappa dei temi.** `vps1777 indice-notturno --temi` falliva con
  «can't open file». Il Dockerfile copia gli strumenti per nome, e un test ora controlla che ci siano tutti. Un file
  che manca ora conta come guasto: prima l'esito 2 di python si confondeva con «questo DB non ha un indice».

## [0.94.0] — 2026-11-07

**La mappa dei temi: di cosa si è parlato, quando non sai cosa cercare.**

### Aggiunto
- **La mappa dei temi: «di cosa si è parlato?», quando non sai cosa cercare.** Un tool nuovo, `temi(dal, al)`, e una
  pagina, `/admin/temi`. Raggruppa i vettori che l'indice per senso ha già, per scambio (un tuo messaggio più le risposte),
  e il job notturno la tiene aggiornata sui DB di `ARCHIVE_TEMI_DB`. È spenta finché non la accendi. Misure: un giudice
  alla cieca trova l'intruso nel 92% dei temi (a caso 17%), e ripartendo dai centri il 97,8% degli scambi resta nel suo tema.
- **I temi personali non escono da soli.** Un tema che somiglia a vita privata, salute, lavoro cercato o soldi nasce
  «da guardare», nascosto finché non decidi; qualunque tema si può marcare riservato. Il confronto usa frasi fisse e il
  modello dell'indice, senza LLM esterni. La mappa dichiara sempre quanti temi ha nascosto, e i marchi stanno nel backup core.

## [0.93.2] — 2026-11-07

**nlm passa alla 0.16.1.**

### Cambiato
- **nlm passa dalla 0.15.4 alla 0.16.1.** È la cadenza che ci siamo dati (P9): il pin non resta indietro più
  di un mese. Dentro: `source stale` e `source sync` senza id ora controllano davvero la freschezza delle fonti
  Drive (noi restiamo su `source list --drive`, che le elenca tutte, non solo quelle indietro); il login scaduto si riconosce anche
  quando Google risponde 200 con la pagina d'ingresso; niente più file di diagnostica con l'HTML autenticato
  (i file vecchi non si tolgono da soli); un'operazione di scrittura con una risposta ambigua non si ripete.
  Sul PC serve la stessa versione per il login: `uv tool install notebooklm-mcp-cli==0.16.1 --python 3.12`.

## [0.93.1] — 2026-11-07

**`notebook_query` riconosce le citazioni a intervalli, e `studio_list` dà un nome agli artefatti.**

### Corretto
- **`notebook_query` segnava come «generati dal modello» paragrafi che le citazioni le avevano.**
  `senza_citazioni` non riconosceva gli intervalli che NotebookLM scrive (`[32-34]`, `[7, 48-50]`): un
  blocco con 6 riferimenti risultava da trattare come ipotesi. Ora gli intervalli contano, e titoli,
  separatori e titoletti in grassetto non si contano più come paragrafi scoperti.
- **`studio_list` e `studio_status` non distinguevano gli artefatti creati dalla pagina di NotebookLM.**
  Il `label` veniva solo dal focus, che quegli artefatti non hanno: nove artefatti col `label` vuoto, anche
  con `verbose=True`. Ora il `label` è il titolo (la CLI lo dà con `--full`, a parità di tempo), e il focus
  resta il ripiego; `verbose=True` porta anche titolo, date, fonti e indirizzi.

## [0.93.0] — 2026-10-16

**A ogni connettore OAuth autorizzato arriva un avviso su Telegram, e `/admin/connettori` li elenca e li revoca.**

### Aggiunto
- **Un avviso su Telegram a ogni connettore OAuth autorizzato, e una pagina per revocarli.** Il consenso della
  0.92.0 rende più difficile autorizzare per sbaglio, ma non dice niente se succede. Ora, a ogni «Autorizza»,
  arriva un messaggio con il nome dichiarato dall'app, l'host che riceve il permesso e il link alla pagina
  nuova `/admin/connettori`. La pagina elenca i client registrati (nome, destinazione, quando registrato e
  autorizzato, mai autorizzato) e ha un bottone **Revoca**: il rinnovo del token si rifiuta subito, e
  l'accesso finisce entro 15 minuti, quando scade l'ultimo token d'accesso. Il gateway non parla con Telegram
  (il token del bot non lo monta): mette l'avviso in una coda, e il bot la preleva da
  `/internal/notifications` del gateway come già fa con quella di nb1777-mcp, con lo stesso segreto.

## [0.92.0] — 2026-10-16

**La pagina di consenso OAuth dice dove va il permesso, e la registrazione dei client accetta solo indirizzi sensati.**

### Sicurezza
- **La pagina di consenso OAuth dice dove va il permesso, e chiede una conferma se la destinazione non è
  nota (`H84`).** La registrazione dinamica dei client è aperta, perché claude.ai ne registra uno a ogni
  connettore: chiunque poteva quindi registrare un client chiamato «Claude» con un indirizzo suo e mandarti
  un link di consenso già pronto. Ora:
  - la registrazione accetta solo indirizzi di ritorno https, verso il loopback (un'app sul PC) o con uno
    schema privato da app (RFC 8252), al massimo 5, senza frammento né credenziali: niente `javascript:` o
    `data:`; il nome del client si ripulisce dai caratteri di controllo;
  - la pagina mostra in grassetto l'host che riceve il permesso e dice che il nome lo dichiara l'app;
  - verso un host che non è claude.ai, claude.com (`OAUTH_TRUSTED_REDIRECT_HOSTS`) o il loopback serve una
    casella «ho avviato io il collegamento», ricontrollata anche dal server;
  - le registrazioni mai autorizzate scadono dopo 24 ore e non superano le 50; quelle già in uso non si
    toccano;
  - l'audit scrive l'host di destinazione su registrazione, rifiuto e autorizzazione.

## [0.91.1] — 2026-10-16

**Con molte copie di testo `search_ibrida` torna comunque le righe chieste.**

### Corretto
- **Con molte copie di testo `search_ibrida` tornava meno righe di quelle chieste.** La 0.91.0 cercava le
  copie in una riserva fissa di 2×`limit`: con 7 copie della stessa routine tornavano 3 righe su 5, anche se
  più in basso c'erano testi diversi (visto alla prima ricerca dal vivo). Ora la fusione si scorre a blocchi
  finché ci sono `limit` testi diversi, e `copie` conta le copie in tutta la fusione. Sul banco grande la
  qualità resta identica (+0,021 sulla 0.90.1) e le domande con meno righe del dovuto restano una sola, su
  un DB piccolo.

## [0.91.0] — 2026-10-16

**`search_ibrida` dà più righe diverse fra le prime 10: niente copie di testo e un minimo di candidati, misurati sul banco grande (303 domande).**

### Cambiato
- **`search_ibrida` dà più righe diverse fra le prime 10.** Il banco grande della ricerca (303 domande) ha
  misurato due difetti dell'ordine:
  - il 5% dei posti ripeteva un testo già mostrato (un prompt incollato più volte, una routine che si
    ripete): ora la copia arriva una volta, con `copie` e `copie_uuid` (fino a 5);
  - ogni ramo portava candidati in proporzione a `limit` (×3): con 20 righe, 60 per ramo, e la fusione non
    vedeva le righe che stanno a metà di tutte e due le liste. Ora i candidati si contano da
    `max(limit, 40)`.

  Insieme: nDCG@10 con novità +0,021, meglio in 94 domande e peggio in 42, p < 0,0001. Nessun token in più
  nella risposta.

## [0.90.1] — 2026-10-15

**Col passaggio, che dalla 0.90.0 è il default, anche le righe di strumenti hanno lo snippet.**

### Corretto
- **Col passaggio le righe di strumenti restavano senza snippet.** Il passaggio prendeva il testo solo da
  `content`, e le righe che hanno tutto in `tools` (i comandi, e le risposte di Neo alle domande
  cliccabili) tornavano con lo snippet vuoto: il 21% delle righe del banco grande, appena la 0.90.0 ha
  messo `passaggio=120` come default. Ora il testo è `content` e, se è vuoto, `tools`. Sul banco: 0
  snippet vuoti su 1.670, e la risposta si legge in 89 domande su 167 (erano 87).

## [0.90.0] — 2026-10-15

**`search_ibrida` legge il punto per default: il passaggio da 120 parole, misurato sul banco grande della ricerca.**

### Cambiato
- **`search_ibrida` legge il punto anche senza chiederlo: `passaggio` passa da 0 a 120 parole.** Il banco
  grande della ricerca (167 domande scritte alla cieca su sette DB, giudicate sulla scala 0-3 di UMBRELA)
  ha misurato che con 120 parole la risposta si legge nel risultato in 24 domande in più e 5 in meno
  rispetto allo snippet da 64 token (p = 0,0005). Il prezzo è di ~500 token in più per chiamata (~1.600
  su 10 righe). `passaggio=0` torna allo snippet corto; 200 non dà un guadagno significativo in più.

## [0.89.0] — 2026-10-13

**Il container di backup stretto con capability misurate, Cloudflare detto a chi lo sceglie, e il canonico della memoria a v2.6.**

### Sicurezza
- **Il container di backup gira stretto** (`H82`, scelta di Neo del 13/10). Aveva tutte le
  capability di root e il repo montato in scrittura, `secrets/` e `.env` compresi. Ora ha
  `no-new-privileges`, `cap_drop: ALL` e tre sole capability: DAC_OVERRIDE per leggere i volumi e
  scrivere in `backups/`, SETUID e SETGID per crond. Il repo si monta `:ro`. Le capability sono
  misurate sulla VPS con un backup vero e un lavoro di cron vero: con la sola DAC_OVERRIDE il backup
  a mano riesce, ma quello delle 03:00 non parte, in silenzio. Un test tiene l'elenco. Resta root,
  con rootfs scrivibile e uscita su Internet, per l'`apk add` all'avvio.
- **Cloudflare e il TLS, detto a chi sceglie** (`H83`, accettato). Col profilo `cloudflared`
  Cloudflare termina il TLS e vede in chiaro token OAuth, URL col `gateway_secret` e contenuti MCP.
  Il pannello dell'installer, `setup.sh` e `deploy.sh` ora lo dicono quando si sceglie Cloudflare,
  e indicano Caddy o Tailscale Funnel a chi non lo vuole.

### Corretto
- **Il canonico della memoria 1777 passa a v2.6**: il blocco pieno citava `session_info`, un tool
  che in vps1777 non esiste e non è mai esistito. Al suo posto dice dove finisce l'archivio e cosa
  vale dopo; le regole non cambiano. Le superfici con il blocco (CLAUDE.md, preferenze di claude.ai)
  si riallineano a mano, come sempre: `canonico(full=true)` dà il testo.
- **`backup.sh` non cerca più la description negli indici `.vec.db`**: ogni notte dava un avviso
  «non leggibile» per indice e lasciava un file vuoto nel core.

## [0.88.0] — 2026-10-12

**Un lucchetto comune per chi scrive l'archivio, `archive-ingest` fuori dal gateway, l'installer che mostra l'URL vero con Caddy e Cloudflare, e gli errori che dicono di chi è la colpa.**

### Corretto
- **Un lucchetto comune per chi scrive l'archivio.** La coda d'indicizzazione e l'aggiornamento
  notturno dell'indice potevano girare insieme sullo stesso DB, sommando i tetti di memoria (2g +
  1300m). Ora `ingest-coda`, `indice-notturno`, `archive-ingest`, `archive-migra`,
  `archive-migra-telegram` e `archive-retag` prendono `var/archivio.lock`, un lavoro o un DB alla
  volta. Chi aspetta lo dice ed è in fila: chi ha appena lasciato il lucchetto non lo riprende
  prima di lui. La coda aspetta senza consumare l'intent, e `/admin/archive` scrive «aspetta il suo
  turno» invece di «nessuno l'ha preso». L'indice notturno aspetta al massimo 2 ore, poi lascia i DB
  rimasti alla notte dopo. La unit `vps1777-ingest.service` passa da 6 a 12 ore di tetto.
- **`vps1777 archive-ingest` non indicizza più dentro il gateway.** Il percorso testuale, gli
  artefatti (`--artefatto`) e le trascrizioni di PDF e immagini passavano dal `/tmp` del gateway
  (64 MB) e si indicizzavano lì, sotto il suo tetto di 512m. Ora il file va nel volume
  dell'archivio e lo indicizza il servizio `ingest` (2g), come per i caricamenti dalla pagina.
  `.markdown`, `.rst`, `.log` e `.csv` viaggiano come testo invece di essere rifiutati.
- **L'installer guidato mostra l'URL vero con Caddy e Cloudflare.** L'URL finale e quelli dei
  connettori erano `http://<IP>:8080`, chiuso con quei profili; ora sono `https://<dominio>`. Il
  pannello e `deploy.sh` chiedono anche l'hostname pubblico del tunnel Cloudflare.
- **`setup.sh` chiede il token del tunnel Cloudflare** senza mostrarlo e lo scrive in
  `secrets/cloudflared_token.txt` (600). Senza token, il primo `up` falliva. Con Tailscale stampa
  alla fine i comandi esatti per accendere il Funnel. Anche il token del bot si digita nascosto.
- **Al cambio di `PUBLIC_BASE` si ricreano tutti i servizi che lo leggono**: il gateway,
  nb1777-mcp e nb1777-bot. Prima si ricreava solo il gateway, e il bot apriva la Mini App
  all'indirizzo vecchio.
- **nb1777 distingue gli errori dell'utente da quelli di NotebookLM.** Un valore sbagliato che
  nb1777 controlla da sé esce come `[argomento]` invece di `[nlm]`. I casi: `research_start` con
  fonte o modo non validi, un report «Create Your Own» senza prompt, `studio_download` con un
  `kind` sconosciuto, `note_save` senza niente da cambiare, `source_replace` su una fonte che non
  c'è più. Il tetto di `studio_wait` esce come `[timeout]`, la cartella degli artefatti non
  scrivibile come `[interno]`.
- **La Mini App dice perché rifiuta.** La sessione scaduta (`init_data_expired`) e la firma che
  non torna (`invalid_init_data`, quasi sempre una chiave vecchia dopo un cambio di token) ora
  sono due errori diversi, con due rimedi diversi. Anche i due 503 hanno ciascuno il suo
  messaggio: proprietario non configurato e chiave della Mini App assente.
- **Messaggi che indicavano il rimedio sbagliato.**
  - Il bot, senza `TELEGRAM_OWNER_ID`, consigliava `restart`, che non rilegge il `.env`: ora dice
    di ricreare.
  - `setup.sh` col token vuoto diceva che il bot non sarebbe partito: parte, in attesa.
  - `rotate-secret.sh oauth_signing_secret` prometteva che claude.ai avrebbe rinnovato i token, ma
    anche i refresh token sono firmati con quella chiave: i connettori vanno riautorizzati.
- **`plugins/example-bot`**: il venv nasceva in `/build/.venv` e gli script puntavano lì. Ora segue
  lo schema di `example-mcp`.

## [0.87.0] — 2026-10-12

**La documentazione riletta tutta contro il codice, un presidio che fa diventare rosso un nome citato e inesistente, e tre difetti trovati per strada (il ruolo dei DB ora è nel backup).**

### Corretto
- **Il ruolo dei DB ora è nel backup.** `tools/backup.sh` esportava ogni notte la `description`
  dei DB ma non il `ruolo` (#278): dopo un restore-da-fonti un DB `riservato` tornava `non
  dichiarato` ed entrava nelle ricerche di default. Ora va in `ruoli/<db>.txt` nel core, e il
  test del ciclo backup/restore lo prova.
- **I 30 minuti dei lavori lunghi di nb1777 contano dalla fine.** Contati dalla partenza, un
  lavoro di più di 30 minuti (un censimento) perdeva il risultato appena un altro lavoro partiva.
- **`ARCHIVE_REDACT=0` nel `.env` non spegneva niente**: `compose.yaml` non lo passava ad
  archive-mcp. Ora lo passa.

### Documentazione
- **Tutta la documentazione riletta contro il codice (12/10/2026).** Quindici verifiche parallele
  hanno controllato ogni affermazione concreta: comandi e flag, tool e parametri, variabili, percorsi,
  servizi, comportamenti ed esempi. Le verifiche hanno coperto i 61 file markdown, le istruzioni e le
  docstring dei 73 tool MCP, i testi del pannello, della Mini App, della CLI e degli installer, il
  ledger e i commenti di configurazione. Ne sono usciti 332 difetti, quasi tutti corretti con le
  pagine inglesi allineate. I più gravi:
  - il Funnel indicato in TROUBLESHOOTING era il comando che il codice vieta (dava 502);
  - i rimedi `docker compose up -d gateway` senza overlay (gateway senza porta o rete);
  - il token del bot rifatto a mano lasciava la Mini App senza chiave (ora `rotate-secret.sh`);
  - i README promettevano la verifica dell'audience del token, che il proxy non fa;
  - SECURITY.md non diceva che col profilo Cloudflare il traffico è in chiaro per Cloudflare, né
    che il container di backup gira come root col repo in scrittura;
  - il percorso manuale con Tailscale non diceva di accendere il Funnel;
  - FEATURES-METODO descriveva male le voci rinviate;
  - la pagina Archive indicava la CLI per i file grandi, che non li regge.
  Sono stati corretti anche testi nel codice, senza cambiarne il comportamento: le docstring dei
  tool, i messaggi della CLI, del pannello e degli installer, e i commenti di compose e systemd. Il
  ledger ha una voce `removed` per i comandi del bot tolti nella 0.86.0, e `.env.example` non
  documenta più `BOT_RAG_COMMANDS`.

### Corretto
- **Il plugin d'esempio MCP non partiva.** Il Dockerfile preparava l'ambiente con Python 3.12 e lo
  eseguiva su un'immagine con la 3.11; ora usa `python:3.12-slim` come i servizi principali.
- **`compose.build.yaml` non ridefiniva `ingest`**: un build locale prendeva il gateway da ghcr.

### Cambiato
- **nb1777: anche i `source_add_*` e `lavoro_esito` rispondono con un oggetto.** I cinque
  `source_add_*` davano l'id nudo, oppure `{stato: in_corso, job_id}` se il lavoro durava: due forme
  a seconda del tempo. Ora danno `{source_id}` (o `in_corso`), e `lavoro_esito` restituisce lo stesso
  oggetto quando ritira il lavoro. Nessun tool di nb1777 ha più uscite che possono essere una stringa.

## [0.86.0] — 2026-10-12

**Il bot Telegram ha un comando solo, /start: tutto il resto sta nel pannello.**

### Rimosso
- **Il bot Telegram ha un comando solo: `/start`.** Per scelta di Neo dopo la prova dal telefono
  (12/10/2026: «col pannello mi pare sia meglio»), via `/aiuto`, `/pannello` (doppione del bottone
  «Pannello» del menu), `/lista` e `/chiedi`, con `formato.py` e la variabile `BOT_RAG_COMMANDS`.
  `/start` ora risponde col bottone del pannello. Le domande ai notebook passano dalla Mini App,
  che parla solo col gateway: titoli e risposte non transitano più dai server di Telegram (SECURITY.md,
  H19). Restano i promemoria e il bottone «✓ Fatto».

## [0.85.0] — 2026-10-11

**I tool di nb1777 non rispondono più con una stringa sola: ognuno dice cosa ha fatto e su cosa.**

### Cambiato
- **nb1777: nessun tool risponde più con una stringa sola.** Erano 17. `nb_create` dava l'id nudo;
  `nb_rename`, `source_rename` e `studio_rename` «ok»; i nove `studio_create_*` l'id
  dell'artefatto; gli export a Docs e Sheets l'URL; `source_get_content` e `nb_describe` il JSON di
  nlm come testo. Ora danno oggetti con i campi (`notebook_id`, `artifact_id`, `url`, `content`,
  `summary`…). È un cambio di contratto per chi leggeva il testo. Il bot e la Mini App non usano
  nessuno di questi tool.

## [0.84.0] — 2026-10-11

**L'indicizzazione dell'archivio ha un tetto di memoria suo, un podcast dello Studio entra nell'archivio in un gesto, e due fotografie dell'account si confrontano.**

### Aggiunto
- **nb1777: sostituire una fonte e riallineare quelle Drive (P20).** `source_replace` sostituisce
  una fonte di testo o URL: aggiunge la nuova e poi toglie la vecchia, così un errore non lascia il
  notebook senza; l'id cambia e l'esito lo dice. Va in due tempi come le cancellazioni.
  `source_drive_stato` dice quali fonti Drive sono indietro, `source_sync_drive` le riallinea con lo
  stesso id. La freschezza viene da `nlm source list --drive`: `source stale` e `source sync` senza
  id, in nlm 0.15.4, non la controllano e non trovano mai niente. I tool di nb1777 sono 55.
- **archive-mcp: `delta`, cosa è cambiato fra due fotografie (P19).** Fra due DB dello stesso
  account (due export claude.ai) confronta gli uuid: righe sparite (chat cancellate), nuove e col
  testo cambiato, contate per progetto, con gli esempi più recenti. Dice anche quanti uuid i due
  DB condividono: se sono pochi gli uuid non sono stabili fra le due fonti e il delta non vale.
  Budget di 40 s, poi `parziale`. Ora i tool di archive sono 18.
- **Un podcast dello Studio entra nell'archivio in un gesto (P17).** `vps1777 archive-ingest
  --artefatto <nome>` parte da un file già scaricato in nb1777 con `studio_download`: non lo copia
  e alla fine lo lascia dov'è. Il nome è solo un nome di file, mai un percorso.

### Cambiato
- **La trascrizione via NotebookLM prende il testo indicizzato della fonte (P17).**
  `transcribe_document` usava la risposta a una domanda di trascrizione, cioè un modello che
  riscrive il testo per rispondere. Ora usa `source content` (per un audio la trascrizione di
  Google, per una scansione il testo letto), con una chiamata in meno, e torna alla domanda solo
  se il contenuto è vuoto; l'esito dice quale dei due (`metodo`). Misurato su due audio dello
  Studio: la lunghezza è quasi la stessa (2.306 parole contro 2.489 su 30 MB), il guadagno non è
  quello.
- **L'indicizzazione della pagina Archive è un lavoro a parte, e il gateway ha un limite di
  memoria (P16).** Il gateway non indicizza più da sé: mette il file in coda nel volume
  dell'archivio e scrive un intent in `onboarding/ingest_coda/`. La path unit nuova
  `vps1777-ingest.path` lancia `vps1777 ingest-coda`, che fa girare il servizio compose `ingest`
  (profilo `ingest`, immagine del gateway, `mem_limit` 2g, una CPU, solo il volume dell'archivio,
  nessun secret). La pagina mostra lo stato in «Caricamenti» e si ricarica da sola finché un
  lavoro è aperto; un `.db` drop-in resta immediato. Il gateway ha ora `mem_limit` 512m (picco
  misurato senza ingest: 112 MB). Un export troppo grande uccide il lavoro, non OAuth e il proxy.
  Anche `archive-migra` e `archive-retag` girano nel servizio `ingest`. Gli installer e
  `vps1777 update` accendono la path unit.

### Corretto
- **Uno zip rotto caricato da Archive dava un errore 500.** `BadZipFile` non è un `OSError` e non
  veniva presa; ora è un rifiuto con il motivo, nel gateway e nel lavoro di indicizzazione.

## [0.83.0] — 2026-10-11

**Il promemoria dei secret apre la vista giusta e si può posticipare.**

### Aggiunto
- **Il promemoria dei secret si apre sulla vista giusta e si può posticipare (P18).** Il messaggio
  quotidiano di `secrets-status --notify` porta un bottone che apre la Mini App sulla scheda
  Sistema (`?vista=sistema`); lì «Posticipa il promemoria di 7 giorni» lo fa tacere fino a quella
  data (`POST /app/api/secrets/posticipa`, file `onboarding/secrets_posticipa.json`, che il CLI
  legge sull'host). Il bot non ha un canale di scrittura verso l'host, per questo passa dalla
  Mini App. Lo stato dei secret resta visibile.

### Documentazione
- **nb1777: la misura di nlm in sottoprocesso contro in-process (P21).** Sulla VPS, `nb_list` costa
  2,14 s lanciando la CLI e 0,48 s chiamando i servizi di nlm dentro il processo, che però tiene
  51 MB in più e perde la possibilità di uccidere una chiamata appesa. NB1777 §8.

## [0.82.0] — 2026-10-11

**nb1777 dichiara la forma di ogni risposta e il codice di ogni errore, e fa i lavori in blocco senza ssh.**

### Aggiunto
- **nb1777: i lavori in blocco senza ssh (P14).** `source_describe` dà il riassunto di Gemini di
  una fonte; `nb_export` scrive un notebook in un file JSON (fonti, testi, a scelta i riassunti) e
  `censimento` fa lo stesso su tutti i notebook. Sono lavori lunghi (`lavoro_esito`) e finiscono
  con un link firmato al file. Il censimento del 21/09 (2.662 fonti) era passato da `ssh +
  docker exec nlm`. Un errore su una fonte si conta e non ferma il resto. 52 tool.
- **nb1777: ogni tool dichiara la forma della sua risposta (P8).** 23 tool su 49 non avevano uno
  schema d'uscita e 4 liste davano oggetti generici; i modelli stanno in `app/esiti.py`. Sono
  `BaseModel` con `extra="allow"` e tipi larghi sui campi di nlm, perché un `TypedDict` in FastMCP
  1.30 butta le chiavi non dichiarate (provato). Il testo delle risposte non cambia.
- **nb1777: ogni errore porta un codice stabile (P8).** `[auth_assente]`, `[auth_scaduta]`, `[rete]`,
  `[timeout]`, `[quota]`, `[argomento]`, `[nlm]` o `[interno]`, in testa al messaggio, e
  l'elenco nelle `instructions` del server: il bot, la Mini App o un modello non devono più
  indovinare dal testo se è la sessione Google o un id sbagliato.

### Corretto
- **nb1777: il messaggio di «auth mancante» dice la versione di nlm** (`==0.15.4`) e di scegliere
  il login «in un file» quando `nlm login` chiede se cifrarlo.

## [0.81.1] — 2026-10-11

**Il token del bot non finisce più nel log; search_ibrida resta nel suo budget.**

### Corretto
- **archive1777: `search_ibrida` non supera più il budget con la ricerca dei vicini.** Dal vivo,
  dopo la 0.81.0, una `search_ibrida` ha impiegato 69 s (oltre i 60 del proxy) pur dicendo
  `parziale: true`. Il budget si controllava solo fra un DB e l'altro, e la ricerca dei vicini
  di sqlite-vec non si ferma a metà: 8 s per una ricerca sui 452.000 vettori di un indice, anche
  a cache calda. Ora il controllo c'è prima di ogni ricerca e di ogni riformulazione, e
  `search_ibrida` ha un budget suo di 30 s. I documenti dicevano che il `progress_handler`
  interrompe «anche una query sola»: vale per le query full-text, non per i vettori.

### Sicurezza
- **Il token del bot Telegram non finisce più nel log (H81).** python-telegram-bot parla con
  Telegram via httpx, e httpx scriveva a INFO l'URL di ogni richiesta, che contiene il token:
  una riga ogni 10 secondi nel log del container del bot (trovato dal vivo l'11/10). Ora httpx e
  httpcore sono a WARNING, e un filtro maschera `bot<id>:<token>` in ogni riga, traceback
  compresi. L'aggiornamento ricrea il container e il log vecchio sparisce con lui. Chi ha letto
  quei log può avere il token: ruotalo da BotFather (`/revoke`) e aggiorna
  `secrets/telegram_bot_token.txt`.

## [0.81.0] — 2026-10-11

**Il bot sceglie il notebook a bottoni; nlm alla 0.15.4; archive1777 carica il modello all'avvio, ha un budget di tempo e dice cosa non ha guardato.**

### Aggiunto
- **archive1777: le ricerche su più DB hanno un budget di 40 s (P3).** Il proxy chiude la lettura
  a 60 s, e `count` aveva impiegato 41 s a cache fredda. `count`, `check_term` e `search_ibrida`
  si fermano a 40 s (un `progress_handler` di SQLite interrompe anche una query sola): i DB non
  guardati vanno in `saltati` col ramo «budget» e il risultato porta `parziale: true`. In
  `count`, `anche_fuori_non_contati` dice i DB fuori dal perimetro non contati.
- **La cadenza di nlm si misura (P9).** Dependabot ignora i minor di nlm di proposito, e il pin
  era rimasto alla 0.12.0 mentre upstream arrivava alla 0.15.4. Ora `rebuild-mensile.yml`, una
  volta al mese, lancia `tools/nlm-cadenza.py` e apre una issue se il pin è indietro da più di 30
  giorni. Non aggiorna da sé.
- **Bot: si sceglie il notebook toccandolo (P12).** `/lista` mostra i notebook come bottoni, otto
  per pagina; il tocco sceglie quello su cui `/chiedi <domanda>` interroga. `/chiedi` senza un
  notebook scelto tiene la domanda, mostra i bottoni e la fa appena scegli. `/chiedi <id>
  <domanda>` funziona come prima.

### Cambiato
- **archive1777: il modello di embedding si carica all'avvio, e niente swap (P2).** Se c'è almeno
  un indice, archive-mcp carica il modello in un thread appena parte e scrive nel log quanto ci
  ha messo; `/health` porta lo stato (`modello`). Il container non ha più swap
  (`memswap_limit: 2g`, come `mem_limit`): il 04/10 il kernel aveva messo in swap il modello
  invece di liberare la cache dei DB, e la prima ricerca per senso aveva aspettato 8 min 25 s.
- **nb1777: nlm passa dalla 0.12.0 alla 0.15.4 (P9).** Cinque rilasci a monte, con correzioni sul
  login, sulle ricerche approfondite che sembravano fallite e sulla concorrenza. Il salto è fatto
  a mano col metodo di sempre (changelog, `--help` dei comandi, contract-test: 234 test verdi).
  Le istruzioni di installazione dicono di scegliere il login «in un file» quando `nlm login`
  chiede se cifrarlo: la VPS non può aprire quello cifrato.
- **Bot: la risposta di `/chiedi` è formattata.** Prima arrivava il JSON di `notebook_query`
  tagliato a 4000 caratteri. Ora c'è il testo, con il grassetto, e le fonti in fondo coi loro
  numeri di citazione e il titolo; una risposta lunga arriva in più messaggi. Se NotebookLM non
  ha finito in 270 s, il bot la ritira con `notebook_query_esito`.

### Corretto
- **archive1777: un file `.db` illeggibile non rompe più la ricerca per tutti.** SQLite solleva
  «file is not a database» come `DatabaseError`, non `OperationalError`: il perimetro di P1
  leggeva il ruolo di ogni DB e una ricerca senza `db_name` falliva per intero. Ora quel DB è
  «non dichiarato», si dice non letto in `saltati`, e gli altri rispondono. Allo stesso modo un
  DB fuori dal perimetro che non si legge non è più uno zero muto in `anche_fuori`.
- **archive1777: i DB senza indice per senso si dicono.** `search_ibrida` cercava solo nei DB
  del perimetro che hanno un indice, e la risposta non diceva quali erano rimasti fuori. Dal vivo,
  `precedenti` sui casi della #281 guardava 5 DB su 8, e fra quelli rimasti fuori c'era il
  primario di claude.ai: uno zero da lì sembrava un'assenza. Ora c'è `senza_indice`, e in
  `precedenti` anche una nota che dice di cercarli con `search`.
- **Bot: un errore non diventa più «Risposta vuota.».** Un errore JSON-RPC o un tool fallito
  (`isError`, per esempio la sessione Google scaduta) arrivava a Neo come «Risposta vuota.», e
  sembrava che NotebookLM non avesse niente da dire. Ora arriva il messaggio dell'errore, e così
  quelli di rete e HTTP.

## [0.80.0] — 2026-10-11

**archive1777 legge più messaggi in una chiamata, trova i precedenti e dice chi parla.**

### Aggiunto
- **archive1777: `get_many` legge più messaggi in una chiamata (P5).** Dopo una ricerca, leggere
  interi dieci risultati costava dieci `get_context`. `get_many(uuids)` restituisce le righe intere
  (fino a 50) nell'ordine chiesto, con `speaker`, `voice` e le azioni sulle righe senza testo, e
  dice in `mancanti` gli uuid che nessun DB ha. Come `get_context` guarda in ogni DB, prima i
  primari; `max_chars` vale 4000 di default.
- **archive1777: `precedenti(tema)`, «l'hai già detto?» (P5, #281).** Cerca per senso cosa ha
  scritto il proprietario su un tema fino a `giorni` fa (default 7) e lo raggruppa per chat o
  progetto. È `search_ibrida` con `speaker='human'`, quindi il riservato resta fuori dal
  perimetro di default. La descrizione avverte che chi ha inviato un messaggio non è sempre la
  voce che parla (`voice='pasted_ai'`).
- **archive1777: ogni riga dice chi parla.** `search`, `search_ibrida`, `get_context`,
  `get_conversation` e `get_many` portano `speaker` e `voice` su ogni riga. Prima, per sapere
  se un risultato era una parola del proprietario, si rifaceva la ricerca con `speaker='human'`.
  Un campo che la fonte non dice non compare.

### Corretto
- **La descrizione di `describe_databases` diceva ancora che il ruolo non cambia il perimetro.**
  È così fino alla 0.73; dalla 0.74.0 la ricerca senza `db_name` guarda i primari e i non
  dichiarati, e il riservato si interroga solo nominandolo. Il test che teneva la frase vecchia
  ora tiene quella giusta.

## [0.79.1] — 2026-10-11

**Lo stato dell'indice per senso guarda le righe nuove, non la data del file.**

### Corretto
- **Lo stato dell'indice per senso guarda le righe nuove, non la data del file.** Dal vivo, subito
  dopo la 0.79.0, tre DB risultavano «da aggiornare» con zero righe arrivate dopo l'indice: il
  file era cambiato per una scrittura di metadati (ruolo, descrizione). Ora «da aggiornare» vuol
  dire righe nuove; un DB toccato solo nei metadati resta «allineato», con una nota.

## [0.79.0] — 2026-10-11

**`/admin/archive` dice com'è l'indice per senso di ogni DB.**

### Aggiunto
- **`/admin/archive` dice com'è l'indice per senso di ogni DB (P13).** Colonna nuova «per
  senso»: allineato, da aggiornare (con le righe arrivate dopo l'ultima costruzione e il comando
  `vps1777 indice-notturno --db <nome>`), nessun indice (la prima costruzione si fa sul PC: il
  timer notturno aggiorna solo gli indici che esistono), senza registro (da ricostruire). Prima un
  DB fuori dall'indice spariva in silenzio dalla ricerca per senso. Si leggono solo le tabelle
  normali dell'indice, con una cache sulle date dei due file.

## [0.78.0] — 2026-10-10

**I lavori lunghi di nb1777 tornano «in corso» invece di cadere: `lavoro_esito`, 49 tool.**

### Cambiato
- **I lavori lunghi di nb1777 tornano «in corso» invece di cadere (P6).** `source_add_*` (con
  attesa), `studio_download` e `studio_create_all_9` possono durare minuti, e da claude.ai una
  chiamata cade verso i 30 s: il lavoro finiva sul server, ma il risultato si perdeva. Ora
  aspettano al massimo `attesa_max` (default 25 s) e rispondono `{stato: "in_corso", job_id}`; il
  tool nuovo `lavoro_esito(job_id)` lo ritira (49 tool), e rilanciare la stessa chiamata si
  aggancia invece di ripartire. Al più 3 lavori insieme e uno alla volta per notebook, perché
  `source_add_*` ricava l'id della fonte nuova per differenza fra due liste: due aggiunte
  parallele sullo stesso notebook potevano scambiarsi gli id. CAMBIO DI CONTRATTO: questi tool
  possono restituire l'oggetto «in_corso» al posto del risultato.

## [0.77.0] — 2026-10-10

**Caricare un file come fonte dal proprio dispositivo, con un link monouso.**

### Aggiunto
- **Caricare un file come fonte dal proprio dispositivo, con un link monouso (P15, seconda
  metà).** `source_add_file` legge un path sul server: da claude.ai o dal telefono un file non
  aveva strada, se non il pannello. Ora `source_upload_link(notebook_id, title)` (48 tool) dà un
  link `/carica/<gettone>` valido 15 minuti e una volta sola: si apre in un browser (una pagina
  per scegliere il file) o si usa con `curl -T`. Il gateway passa il file in streaming a
  nb1777-mcp, che consuma il gettone prima di leggere, scrive con un tetto di 200 MB (il limite
  di NotebookLM) e un margine di disco, aggiunge la fonte e cancella il file. La rotta ha un
  tetto per IP, CSP con nonce, audit `link_carica`; il gettone è redatto dal log di Caddy.

## [0.76.1] — 2026-10-10

**`research_import` dice quando entrano meno fonti di quelle chieste.**

### Corretto
- **`research_import` dice quando entrano meno fonti di quelle chieste.** Nella prova dal vivo
  della 0.76.0 erano state chieste due fonti e Google ne ha importata una sola, senza errore (una
  pagina GitHub è rimasta fuori). `imported_count` era giusto ma nessuno lo faceva notare: ora con
  `indices` la risposta porta `richieste` e, se ne mancano, una `nota`.

## [0.76.0] — 2026-10-10

**nb1777 cerca fonti nuove, scrive note e legge la cronologia della chat: 47 tool.**

### Aggiunto
- **Ricerca approfondita, note e cronologia della chat in nb1777 (P7): sette tool nuovi, 47 in
  tutto.** `research_start`, `research_status` e `research_import` sono la «Discover» di Gemini
  Notebook: trovano fonti nuove sul web o su Drive (fast ~30 s, deep ~5 min) e le aggiungono
  solo quando si sceglie. Separati perché da claude.ai una chiamata oltre ~30 s cade:
  `research_status` legge una volta e si richiama, e nei primi secondi dopo l'avvio spiega il
  `no_research` di Google (misurato dal vivo il 10/10). `nlm research` della 0.12 stampa solo
  testo: la ricerca passa dal livello `services.research` di nlm, in un sottoprocesso con
  timeout (`app/ricerca_nlm.py`). `note_list`, `note_save` (crea o modifica) e `note_delete` (in
  due tempi, come le altre cancellazioni) lavorano sulle note del notebook; `chat_cronologia`
  legge le sessioni di chat e le loro trascrizioni. Un contract-test fissa l'help di
  `nlm note`/`nlm chats` e le firme di `services.research` su cui si appoggiano. Una delle sette
  migliorie accettate da Neo il 05/10.

## [0.75.0] — 2026-10-10

**La Mini App cerca per senso e la domanda si ritrova; link firmati per scaricare gli artefatti da claude.ai.**

### Aggiunto
- **Link firmati per scaricare gli artefatti (P15).** `studio_download` diceva «scaricalo
  dal pannello»: da claude.ai o dal telefono serviva la password di /admin. Ora ritorna
  anche `link` = `{url, scade_il}`, un link pubblico del gateway (`/scarica/<nome>?t=`)
  riusabile per 30 minuti. La chiave della firma nasce col processo di nb1777-mcp e il
  gateway non la conosce: inoltra nome e gettone a `/internal/nlm/link`, che verifica prima
  di guardare il file. La rotta ha un tetto per IP, risponde `no-store`/`no-referrer`,
  scrive `link_scarica` nell'audit, e l'access-log di Caddy redige il gettone (provato con
  caddy:2.11). Una delle sette migliorie accettate da Neo il 05/10; il caricamento monouso
  da 15 minuti resta a parte (serve prima un endpoint di upload interno in streaming).

- **La Mini App cerca per senso, apre il contesto e copia il riferimento (P10).** Nella scheda
  Archivio si sceglie «per parole» (FTS5, come prima) o «per senso» (`search_ibrida`); senza
  un DB scelto la ricerca resta nel perimetro di default (mai i DB riservati). Ogni risultato
  ha «contesto» (i messaggi attorno, `get_context`) e «copia rif.» (`db·uuid·ts`). Una delle
  sette migliorie accettate da Neo il 05/10.
- **La domanda dalla Mini App si ritrova, e le fonti si vedono (P10).** Prima una domanda a
  NotebookLM teneva aperta una richiesta fino a 290 s: col telefono in tasca la webview si
  sospendeva e la risposta, arrivata al gateway, si perdeva. Ora ogni giro aspetta 20 s e la
  pagina rilancia la stessa domanda (nb1777 si aggancia alla query in corso); il gateway
  tiene la risposta pronta 30 minuti e la pagina ricorda domanda e risposta, quindi riaprendo
  si riprende. La risposta porta le fonti (numero, titolo, anteprima) e dice quanti paragrafi
  sono senza citazioni: `extract_answer` li buttava via.

## [0.74.1] — 2026-10-10

**Due falsi allarmi della pagina Salute, trovati dalle prove dal vivo della 0.74.0.**

### Corretto
- **La pagina Salute non scambia più la cache dei file per un pericolo.** Quattro minuti
  dopo l'update alla 0.74.0 segnava «attenzione» su archive-mcp: picco 2048 MB su 2048.
  Il picco del cgroup comprende la cache dei DB, che il kernel libera da sé; la memoria
  propria del processo era 70 MB e gli OOM kill zero. Ora la riga giudica la memoria propria
  (`anon` di `memory.stat`, oltre il 90% del tetto) e gli OOM kill, e mostra il picco solo
  come informazione.
- **La copertura dei backup non è più «scesa» quando sta sopra la promessa.** La pagina
  Salute (e lo stato del check) la davano scesa dal 22/09: 9 giorni distinti contro un
  massimo storico di 11. Ma la ritenzione tiene 7 giorni più 4 settimanali, e i settimanali
  delle due settimane più recenti cadono dentro i 7 giorni: i giorni distinti oscillano fra
  9 e 11 col giorno della settimana. Ora la discesa si misura fino ai 7 giorni promessi:
  da 11 a 3 resta un guasto, da 11 a 9 no.

## [0.74.0] — 2026-10-10

**Evoluzione degli MCP, ondata 1 chiusa: età vera della sessione, audit per tool, il ruolo decide dove si cerca, snippet dal pezzo, conferma sui delete, pagina Salute, quota.**

### Aggiunto
- **La quota di Gemini Notebook: `usage_get` e il campo `quota` di `doctor`.** Quando nb1777
  smette di rispondere le cause comuni sono due e si curano in modo opposto: la sessione
  scaduta (si ricarica il profilo) e la quota finita (si aspetta l'azzeramento). `nlm usage`,
  che c'è già nella 0.12, le distingue: ora è un tool di sola lettura (40 in tutto) e `doctor`
  lo porta con sé senza fallire se la quota non si legge. Anche la sonda registra a ogni giro
  la percentuale usata della finestra più piena (`quota_usata`). Una delle sette migliorie
  accettate da Neo il 05/10.

- **La pagina Salute (`/admin/salute`, P11).** Le sorveglianze del timer giornaliero
  (raggiungibilità, backup notturno e d'archivio, copertura, disco) vivevano in
  `var/state.json` e arrivavano solo come messaggi Telegram quando cambiavano. Ora `vps1777
  check` scrive `onboarding/salute.json` con una riga per voce, stato e data della misura,
  più la sessione Google (la sonda di nb1777) e la memoria di ogni container (picco e OOM
  kill dal cgroup). La pagina segna «vecchia» una misura oltre le 30 ore: un timer fermo non
  lascia un verde.

- **Audit per tool nel gateway (S11).** Ogni chiamata a un tool lascia una riga `proxy_tool`
  con nome, durata in millisecondi, esito e status, scritta a fine stream: `ok`,
  `errore_tool` (il tool ha risposto `isError`), `timeout`, `interrotto` (il client ha chiuso
  prima, come claude.ai verso i 30 s) o `502`. Prima `proxy_request` si scriveva alla
  partenza degli header e un tool morto a metà restava un 200. Gli argomenti non si
  registrano. Si vede in `/admin/audit`.

### Cambiato
- **Le tre cancellazioni di nb1777 chiedono conferma in due tempi.** `nb_delete`,
  `source_delete` e `studio_delete` alla prima chiamata non cancellano: dicono cosa
  sparirebbe (`anteprima`) e danno un gettone valido 5 minuti, legato a quell'azione e a
  quegli id; la seconda chiamata, col gettone, cancella. Restituiscono un dizionario
  (`cancellato`, …) invece della stringa `"deleted"`. Una delle sette migliorie prese dai
  gemelli (notebooklm-py).

- **Lo snippet di una riga trovata per senso viene dal pezzo che ha colpito (P4).** Era
  l'inizio del messaggio anche quando il pezzo vicino alla domanda stava migliaia di
  caratteri più in là. `search_ibrida` prende la finestra del pezzo vinto (dal registro
  dell'indice) e, se il testo è ancora quello indicizzato, ne mostra 60 parole attorno ai
  termini della domanda; la riga dice quale in `pezzo`. Le regole del testo e dei pezzi
  (`pezzi`, `testo_indicizzabile`, `impronta_testo`) passano dal costruttore a
  `app/semantica.py`, una copia sola.

- **Il ruolo di un archivio decide dove si cerca (P1, cura B della #278).** Senza `db_name`,
  `search`, `search_ibrida`, `count` e `check_term` guardano i DB primari e quelli non
  dichiarati: fotografie e riscontri si riaprono col parametro `ruoli` (anche `'tutti'`),
  il riservato si interroga solo nominandolo. Prima toccavano tutti i DB,
  `voce-1777-personale` compreso. È un cambio di contratto: «0 sui primari» non è «0
  ovunque», e `count` lo dice con `anche_fuori` (i match nelle fotografie e nei riscontri);
  `search_ibrida` elenca in `fuori_perimetro` i DB lasciati fuori. Su un'installazione
  senza ruoli dichiarati non cambia niente.

- **`secrets-status` dà l'età vera della sessione NotebookLM (S9).** Era la data del file dei
  cookie, che si azzerava ogni volta che `nlm` lo riscriveva, senza un caricamento. Ora la
  chiede a nb1777-mcp (`python -m app.stato_sessione`, solo date): la nascita della sessione
  è la scadenza del cookie SID meno 400 giorni, accanto all'ultimo refresh. «Da ricaricare»
  lo dice la sonda; la soglia di 14 giorni vale solo quando la sonda non ha un esito. Lo
  stato interno di nb1777 (`/internal/nlm/status`) ha il campo `sessione`.

### Corretto
- **Il gateway non tiene più un artefatto intero in RAM e non si ferma mentre indicizza
  (S13).** Il download da `/admin/nlm` diceva «in streaming» ma raccoglieva tutti i pezzi e
  poi li univa: un video intero in memoria per ogni download, nel servizio esposto a
  Internet. Ora passa a pezzi mentre il browser legge. E `index_file`, con la copia
  dell'upload, girava dentro l'event loop: un archivio grosso caricato da `/admin/archive`
  fermava per minuti tutto il gateway, OAuth e proxy MCP compresi. Ora gira in un thread,
  un'indicizzazione alla volta.

- **Un profilo nlm cifrato ha un rifiuto che dice cosa fare (S6).** Dalla 0.15 `nlm login`
  propone di cifrare il login nel portachiavi del PC (modalità «protected»): nella cartella
  resta `credentials.enc` senza `cookies.json`, e `/admin/nlm` rispondeva «hai taggato la
  cartella giusta?». Ora dice che quel profilo la VPS non lo può aprire e dà il comando per
  riaverlo in chiaro (`nlm auth storage set file`); la pagina lo avverte prima del login.

### Sicurezza
- **`source_add_file` non può più caricare i cookie in un notebook (S5).** `nlm` accetta un
  file da qualunque percorso del container se `NOTEBOOKLM_ALLOWED_FILE_DIRS` non è impostata,
  e non lo era: un `source_add_file` poteva mettere in un notebook anche la sessione Google in
  `/var/lib/nlm`. Ora sono consentite solo le cartelle dei flussi veri, gli artefatti
  (dove arrivano anche i file di ingest) e `/tmp` (il file temporaneo di `source_add_text`).
  Il test usa il controllo vero di `nlm`.

## [0.73.0] — 2026-10-05

**Annotazioni e titoli sui 54 tool; le guide di archive arrivano intere (#429).**

### Aggiunto
- **Ogni tool dei due MCP dichiara cosa fa al mondo (S10).** Titolo e annotazioni MCP
  (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`) sui 54 tool, in
  una tabella sola per server; un tool nuovo senza riga non si registra. In archive scrivono
  solo `set_description` e `set_ruolo`; in nb1777 i distruttivi sono le tre cancellazioni.
  Il client li usa per raggruppare i permessi: il primo collegamento dopo l'aggiornamento
  può chiederli di nuovo.
- **archive1777 ha le sue `instructions`**: cinque regole (lessico o senso, il protocollo
  dello zero, chi parla, `saltati` e perimetro, due ricerche alla volta).

### Corretto
- **Le guide di `search` e `search_ibrida` arrivano intere (S4).** Erano lunghe 4.974 e 5.527
  caratteri, e Claude Code tronca a 2048: si perdevano le spiegazioni di `speaker`, `voice`,
  `campi` e della finestra temporale. Ora le spiegazioni dei parametri stanno nello schema
  (`Field(description=…)`) e le descrizioni sono sotto i 1.300 caratteri, con le regole in
  testa. Un test fallisce se una descrizione supera il tetto.

## [0.72.0] — 2026-10-05

**nb1777 si accorge da solo che la sessione Google è morta, e l'errore dice la cura giusta (#426).**

### Aggiunto
- **nb1777 si accorge da solo che la sessione Google è morta (S8).** Ogni 4 ore
  (`NB1777_SONDA_ORE`, `0` la spegne) una chiamata vera e leggera prova la sessione, e se ne
  registra solo l'ora e l'esito sul volume. Al primo «auth scaduta» parte un messaggio
  Telegram, e un altro quando la sessione torna. Il 02/10 ce n'eravamo accorti 12,7 ore
  dopo. L'ultimo esito compare in `doctor` e in `/internal/nlm/status`.

### Cambiato
- **`studio_wait` aspetta al massimo 25 s** e restituisce lo stato con `in_corso: true`
  invece di fallire: da claude.ai una chiamata oltre ~30 s cade.

### Corretto
- **L'errore di sessione scaduta dice la cura giusta (S7).** Quattro forme dell'errore di
  `nlm` diventano «sessione scaduta sulla VPS: ricarica il profilo da /admin/nlm». Prima
  passava il testo di `nlm`, che invita a fare login «nel terminale»: il 21/07 ha portato a
  rifare il login sul PC, che non sblocca la VPS. «Could not reach NotebookLM» resta un
  errore di rete. `doctor` dice `auth: scaduta` invece di un errore qualunque.
- **Debiti di nb1777 (S14).** Tolti tre id di notebook personali dal codice pubblico (li
  usava solo una stampa di prova), un controllo dell'auth doppione mai chiamato, il conto
  sbagliato dei tool in un commento (38, sono 39).

## [0.71.0] — 2026-10-05

**archive1777 fuori dall'event loop, fusione su tutti i DB in `search_ibrida`, ciò che si perde dichiarato (#424).**

### Corretto
- **archive1777 non si ferma più dietro una ricerca lenta (S1).** FastMCP eseguiva i tool
  sincroni DENTRO l'event loop: una ricerca lenta bloccava tutto il server, `/health`
  compreso (il 04/10 la sonda è rimasta muta fino a 656 s). Dal 07/09 i client avevano
  visto 92 errori fra «timed out» e «connection lost». Ora ogni tool gira su un executor
  dedicato di tre thread persistenti, che tengono la cache delle connessioni.
- **`search_ibrida` su tutti i DB fonde una volta sola (S2).** Prima ogni DB si fondeva da
  sé e i DB si accodavano in ordine alfabetico: su tutti i DB le prime righe erano del primo
  nome (misurato: 20 su 20 da `codice-roo-cline-2025`). Ora le liste full-text si ordinano
  per bm25 e quelle per senso per distanza, su tutti i DB insieme. Con un DB solo l'ordine
  non cambia. Lo stesso messaggio in più DB compare una volta, con `anche_in`.
- **Quello che si perde si dice (S3).** `search_ibrida` e `count` hanno un campo `saltati`
  (`db`, `ramo`, `motivo`) quando un DB non si legge, un ramo full-text non si può usare o
  un indice non risponde. Prima finiva solo nel log. Un indice che non risponde non toglie
  più il DB dalla ricerca: resta la sua metà full-text.
- **Un DB senza tabella FTS non è più un «errore di sintassi».** La ricerca diceva di
  correggere la query a chi l'aveva scritta giusta. Ora il DB si salta e si dichiara.

## [0.70.1] — 2026-10-04

**Il log del backup notturno sopravvive agli update (#422).**

### Corretto
- **Il log del backup notturno sopravvive agli update.** Il cron del container backup lo
  scriveva in `/var/log/backup.log`, dentro il container, e ogni update, che ricrea il
  container, lo cancellava. Ora sta in `backups/backup.log`, sul volume, e tiene le ultime
  5000 righe. `backup-pull.sh` non lo porta via. Gli avvisi di `vps1777 check` indicano
  questo file.

## [0.70.0] — 2026-10-04

**Il controllo giornaliero sorveglia anche l'età del backup notturno e lo spazio su disco (W5, #420).**

### Aggiunto
- **Due sorveglianze in più nel controllo giornaliero (`vps1777 check`).** La prima riguarda
  l'età dell'ultimo backup core: oltre i 2 giorni arriva un avviso. Un backup notturno che
  si ferma non pota più le copie vecchie, quindi la copertura resta piena e l'allarme di H59
  non scattava mai. La seconda riguarda lo spazio libero sul disco dei backup: sotto il 10%
  arriva un avviso. Prima c'era solo la guardia sugli upload. Le notifiche Telegram partono
  una volta, quando lo stato cambia, e di nuovo quando rientra.

## [0.69.2] — 2026-10-04

**cosign si verifica prima di installarlo; immagini firmate per digest (H80, #418).**

### Sicurezza
- **cosign si verifica prima di installarlo (H80).** Quando sulla macchina manca cosign,
  `vps1777 update` lo scarica da sé. Lo faceva senza controllarne l'impronta, e sempre nella
  versione amd64. Ora scarica la v2.6.5 per la propria architettura (amd64 o arm64) e la
  installa solo se l'SHA-256 coincide con quello scritto nel CLI. Se non coincide, l'update
  si ferma come quando cosign manca. Un cosign già installato non si tocca. In CI le
  immagini si firmano per digest e non più per tag. Rilievo dal censimento interno di Sagoma.

## [0.69.1] — 2026-10-04

**Un init solo per container: tini PID 1 (#416).**

### Corretto
- **Un init solo per container.** I cinque servizi di base avevano due init: `init: true` nel
  compose metteva docker-init come PID 1, e tini, l'ENTRYPOINT delle immagini, partiva come
  suo figlio e lo segnalava a ogni avvio («Tini is not running as PID 1»). Ora tini è PID 1 e
  il compose non aggiunge niente. L'init resta solo a indice-notturno, che sovrascrive
  l'entrypoint e quindi salta tini. Un test impedisce di rimetterli doppi.

## [0.69.0] — 2026-10-04

**`vps1777 campanello`: il conto delle «cose da fare» a Neo su Telegram, uno per giro (#414).**

### Aggiunto
- **`vps1777 campanello`: il conto delle «cose da fare» arriva a Neo su Telegram, una volta
  per giro.** Lo chiama il PC dopo ogni cottura della pagina «Le cose da fare», via SSH:
  nessuna porta nuova. Viaggiano solo numeri (pagine e decisioni sulla frontiera, posti
  rossi) e un link `https://claude.ai/…`; le parole di Neo restano sul PC. Lo stesso conto
  non suona due volte. Passa da `telegram_notify`, quindi dalla redazione.

## [0.68.1] — 2026-10-04

**Il nome nuovo di NotebookLM, Gemini Notebook, dove si presenta il servizio (#412).**

### Cambiato
- **Il nome nuovo di NotebookLM nei punti dove si presenta il servizio.** Dal 16/07/2026 Google
  lo chiama «Gemini Notebook». Il nome nuovo compare nella tabella dei servizi dei due README e
  in testa a docs/NB1777.md, con il perché del resto: il CLI `nlm`, le variabili
  `NOTEBOOKLM_*` e il codice tengono il nome vecchio, perché cambiarli romperebbe le
  installazioni esistenti senza cambiare cosa fanno.

## [0.68.0] — 2026-10-04

**I container hanno tetti contro il DoS, e il gateway un limite di concorrenza (OWASP API4, #410).**

### Sicurezza
- **I container hanno tetti contro il DoS (OWASP API4).** Prima nessun servizio di base ne
  aveva: un processo impazzito poteva prendersi la VPS intera.
  - Tutti hanno un tetto di processi (`pids_limit`, 128-256) e di CPU (`cpus`, da 0,5 a 2 su
    4): la CPU rallenta, non uccide.
  - La memoria ha un tetto solo dove il picco è misurato (memory.stat del cgroup, 04/10):
    archive-mcp 2g (841 MB di processo col modello caricato; il resto è cache dei DB, che
    il kernel libera da sé), nb1777-mcp 512m (picco 64 MB), nb1777-bot 256m (44 MB).
  - Gateway e ocr restano senza tetto di memoria finché non si misura il loro picco vero:
    l'indicizzazione di un bundle grosso, e tesseract su una pagina grande. Il compose lo
    dichiara riga per riga, e un test chiede quella riga dove il tetto manca.
  - Il gateway passa a uvicorn `limit_concurrency` (100, `GATEWAY_LIMIT_CONCURRENCY`):
    oltre quel numero di connessioni contemporanee risponde 503 invece di accodare
    all'infinito.

## [0.67.3] — 2026-10-04

**archive1777 non scambia più l'id di un task di Cline per un numero di telefono (#408).**

### Corretto
- **archive1777 non scambia più l'id di un task di Cline per un numero di telefono.** Gli id dei
  task di Cline sono timestamp in millisecondi (13 cifre), e la redazione in uscita li
  restituiva come «[telefono redatto]». Così `get_session` nascondeva l'id proprio a chi lo
  aveva chiesto. Misurato dal vivo sul DB di prova delle conversazioni Roo/Cline.
  L'esenzione è stretta: 13 cifre di fila che cominciano per 1. Con separatori, con un'altra
  cifra in testa o col `+` davanti resta telefono, e un test lo verifica.

## [0.67.2] — 2026-10-04

**Il log di Caddy non scrive il gateway_secret nemmeno nell'autorizzazione OAuth (H79, #406),
e la prima riga del README dice cosa fa vps1777 a chi non lo conosce (#405).**

### Cambiato
- **La prima riga del README dice cosa fa vps1777 a chi non lo conosce.** «Un gateway
  self-hosted che mette i tuoi server MCP dietro un solo endpoint HTTPS, su un server che
  controlli tu: accesso OAuth 2.1, aggiornamenti firmati, installer grafico», in README.md e
  README.it.md. Ogni parola è verificata sul codice. La riga che era stata proposta per gli
  annunci («your data never leaves your box») non si poteva usare: nb1777 manda i contenuti
  a Gemini Notebook e i connettori portano i risultati a claude.ai.

### Sicurezza
- **Il log di Caddy non scrive il gateway_secret nemmeno nell'autorizzazione OAuth (H79).**
  Il filtro della 0.67.0 (H78) toglieva il segreto solo quando apriva il path. Ma i
  client OAuth lo rimandano al server in altre due forme:
  - nel parametro `resource` di `/oauth/authorize` (RFC 8707), in query e codificato;
  - nel path dei metadati chiesti con l'URI del server in coda (RFC 9728),
    `/.well-known/oauth-protected-resource/<segreto>/…`.

  Misurato con caddy:2.11, entrambe finivano nel log in chiaro. Il filtro ora redige ogni
  segmento lungo dopo `/` o `%2F`, senza consumare il separatore che segue. Costo: nel log
  di Caddy anche i nomi lunghi come `oauth-authorization-server` diventano `***`; il log
  del gateway, che redige solo il valore del segreto, li tiene leggibili. Riguarda solo
  l'ingresso Caddy: il gateway redigeva già il segreto in ogni punto della riga.

## [0.67.1] — 2026-10-01

**Un export di sessione resta fuori dal repo qualunque estensione abbia** (#402).

### Corretto
- **Un export di sessione resta fuori dal repo qualunque estensione abbia.** Il `.gitignore`
  e la regola R1 del gate anti-leak riconoscevano l'export di `/export` solo come
  `AAAA-MM-GG-HHMMSS-<slug>.txt`: lo stesso transcript salvato come `.md` o `.html` passava
  tutte e due le reti. Ora la forma si legge nel nome e l'estensione non conta. Un test
  controlla le due reti sugli stessi casi, compresi i nomi datati che NON sono export (una
  data senza l'ora a sei cifre, o non in testa al nome) e che devono passare.

## [0.67.0] — 2026-10-01

**La documentazione torna a dire il vero, e un guardiano la tiene lì**: 43 derive corrette
e `tools/fatti-nei-doc.py`, che conta i fatti dal codice. In più Renovate per le immagini
di terzi negli overlay (Dependabot non le ha mai viste), Watchtower tolto (immagine
archiviata a monte) e l'access-log di Caddy senza il gateway_secret (H78).

### Aggiunto
- **I numeri che i documenti ripetono li conta il codice: `tools/fatti-nei-doc.py`.** I tool
  MCP di nb1777 e di archive, le immagini pubblicate e quante sono dello stack, i servizi e i
  container di default, i rilievi del registro per stato: 50 numeri in 37 frasi di 17 file,
  ciascuno confrontato col conteggio del codice. Una pagina che dice un altro numero fa
  fallire il job `lint` con file e riga. In più: la matrice delle immagini deve essere la
  stessa in release, CI, Trivy e rebuild mensile; la tabella di REVIEW.md deve nominare
  esattamente le voci non chiuse; le famiglie di tool di docs/NB1777.md devono sommare al
  totale. Le righe con una versione o una data sono storiche e si saltano, il CHANGELOG non
  si legge, e una frase che non si trova più è rossa: così il presidio non si stacca in
  silenzio quando una pagina viene riscritta. Ha la sua autoprova (in CI prima del
  controllo), un test in `tools/tests/` e un passo in `tools/check.sh`. Non copre i check
  obbligatori su `main`: la fonte è un'impostazione di GitHub, non un file del repo. Lanciato
  sul `main` di partenza (0.66.0 più #397 e #398), segna 15 punti fuori posto.

### Cambiato
- **Le immagini di terzi negli overlay compose le aggiorna Renovate, non più Dependabot.**
  Il blocco `docker-compose` di Dependabot non ha mai lavorato: la sua regex dei file
  (letta sul codice di dependabot-core) ammette un solo segmento dopo «compose.», e le
  immagini di terzi stanno tutte in `compose.ingress.*.yaml` e `compose.ops.*.yaml`. Per
  questo Caddy era fermo a 2.8 e cloudflared a una versione che non leggeva il suo token.
  `.github/renovate.json` abilita il solo gestore `docker-compose`, solo sugli overlay, con
  i digest fissati e le immagini `vps1777-*` escluse: le PR passano dalla CI obbligatoria
  e si uniscono a mano. Validato con `renovate-config-validator --strict`.
  `test_renovate_vede_gli_overlay` fa diventare rossa la CI se un overlay nuovo con
  un'immagine di terzi resta fuori dal pattern. Il resto (Actions, basi dei Dockerfile,
  uv) resta a Dependabot. Serve l'app Renovate installata sul repo.

### Rimosso
- **La feature `watchtower` (profilo `ops.autoupdate`, `compose.ops.watchtower.yaml`).** Era
  l'auto-update d'origine, declassato dal 10/06 perché bypassava backup, migrazioni,
  health-gate e rollback. Ora l'immagine `containrrr/watchtower` è archiviata a monte (repo
  archiviato, ultima release v1.7.1 del novembre 2023, verificato il 01/10/2026): restava
  un container col Docker socket montato, cioè accesso root all'host, su un'immagine che
  nessuno patcha più. L'aggiornamento automatico sicuro (`autoupdate`, il timer con
  quarantena, firme e digest) non cambia.
  - Chi ha ancora `watchtower` in `VPS1777_FEATURES`: la CLI **non si ferma** (l'update di
    quella macchina deve poter girare), lo dice una volta per comando e la ignora. `setup.sh`
    avvisa allo stesso modo; `deploy.sh` avvisa e non la riscrive nel `.env` della VPS.
  - Il container `vps1777-watchtower` rimasto acceso lo **ferma e rimuove `vps1777 update`**,
    allo step 11, prima del `down`: togliere l'overlay non lo spegne (per compose diventa un
    orfano, e `restart: unless-stopped` lo riporta su). Lo si tocca per nome e solo se la
    label di compose dice `watchtower`. Non `--remove-orphans`: misurato, toglierebbe anche
    i container delle feature che hai spento di proposito.
  - Nel ledger la voce `ops.autoupdate` passa da `opt-in` a `removed`: se il profilo tornasse
    in un compose, `verify-features` sarebbe rosso. Tolti con lei l'eccezione per il socket
    in `test_docker_sock_perimetro.py` e le due alternative dell'asse «overlay delle
    feature» di `security/confronta-installer.py`.

### Corretto
- **Le derive della documentazione dopo la 0.63 (audit del 01/10/2026): 43 voci, tutte
  verificate sul codice di oggi e corrette.** In breve:
  - nb1777 espone **39** tool, non 38 (INSTALL IT/EN, installer/README, NB1777, il README del
    servizio, che ora nomina `notebook_query_esito` e `attesa_max`); NB1777 dice quale tool
    verifica l'auth NotebookLM e quale no, quando una domanda rilanciata si aggancia (stesse
    fonti, conversazione e `verbose`) e che i tre tool della memoria non scrivono la riga di
    log; TROUBLESHOOTING aggiunge la via del rilancio per i client con lo schema vecchio.
  - Redazione dell'archivio (ARCHIVE IT/EN e docstring): le regole senza prefisso sono della
    0.64.2 (la 0.64.1 non è mai uscita), l'URL del connettore si redige anche senza schema
    dalla 0.64.3, e le password assegnate a un nome da segreto sono coperte.
  - Sei immagini pubblicate, non cinque (Trivy in SECURITY e nel ledger); dieci check
    obbligatori su `main`, non nove; il token Cloudflare di DNS-01 vuole anche Zone·Zone·Read
    (CLI, overlay, ledger); `secrets-status` e `version` dicono cosa fanno con `caddy-dns01`;
    INGRESS nomina il terzo caso in cui gli installer avviano Caddy in HTTP-01.
  - Update e rollback riallineano il timer dell'auto-update alla riga `VPS1777_FEATURES`
    (UPDATE IT/EN, OPS); i volumi di Caddy entrano nel backup dall'host per etichetta, non
    decommentando righe (OPS, commento di `compose.ops.backup.yaml`); `setup.sh` avvia anche
    gli overlay delle feature (INSTALL IT/EN).
  - PRIMI-15-MINUTI: con il backup di default i container sono **sei**, e per smontare serve
    anche l'overlay del backup — senza, `down -v` lascia il container acceso come orfano e i
    suoi volumi (misurato su un progetto di prova).
  - Renovate, non Dependabot, aggiorna le immagini di terzi degli overlay (README IT/EN, OPS,
    commento di Portainer); SECURITY conta 77 rilievi; l'hardening dell'host dice cosa non fa
    (`sshd_config` e firewall); CONTRIBUTING dice che il `pre-commit` ferma un `git add -f`;
    `speaker` accetta `other`; ONBOARDING dice come arriva il `GATEWAY_SECRET` fuori da un
    terminale; via `tests/integration/` dal template delle PR; l'intestazione di CODEOWNERS
    dice che la CI è obbligatoria dal 27/09.
  - **`H50` torna `partial`** (registro, SECURITY, REVIEW, ARCHITECTURE IT/EN): con gli
    ingressi caddy e cloudflared il gateway sta sulla rete `ingress`, che esce su Internet.
    Il testo della voce, l'overlay Tailscale e SECURITY lo dicevano già; lo stato diceva
    `closed`. Il registro conta ora 65 chiusi e 9 parziali.

### Sicurezza
- **L'access-log di Caddy non scrive più il gateway_secret (H78).** Il segreto vive nel
  path del proxy MCP, e l'access-log JSON di Caddy scriveva `request.uri` intero: misurato
  con caddy:2.11, una richiesta, una riga col segreto in chiaro. SECRETS.md lo dava per
  redatto «anche a valle, in Caddy/Cloudflare» senza che nessun codice lo facesse (rilievo
  di Sagoma). Ora i due Caddyfile filtrano `request>uri`: il primo segmento lungo diventa
  `/***/`, `/health` resta leggibile. SECRETS dice cosa vale per Cloudflare, che termina il
  TLS e l'URI lo vede per costruzione. Tocca chi usa l'ingresso Caddy; col Funnel Caddy
  non è nel percorso.

## [0.66.0] — 2026-10-01

**DNS-01 per Caddy, davvero**: la feature `caddy-dns01` con un'immagine costruita e
firmata dal progetto. In più Caddy passa a 2.11.4, e l'ingresso Cloudflare Tunnel, che
dal 23/06 non poteva partire, legge finalmente il suo token.

### Aggiunto
- **DNS-01 per l'ingresso Caddy, come feature dichiarata `caddy-dns01`.** Certificati senza
  la porta 80 (o wildcard) con la sfida DNS di Cloudflare. Fino a ieri `docs/INGRESS.md`
  diceva che DNS-01 «NON è predisposto», e i commenti rimandavano a un override che non
  esisteva. Ora: `caddy-dns01` in `VPS1777_FEATURES` monta `compose.ops.caddy-dns01.yaml`,
  che ridefinisce il servizio `caddy` con l'immagine **`vps1777-caddy-dns01`** (Caddy 2.11
  + `caddy-dns/cloudflare@v0.2.4`, costruita, firmata, nel lock e scansionata da Trivy come
  le altre; opzionale) e con `ingress/Caddyfile.dns01`, identico al Caddyfile normale più
  la riga `acme_dns` (un test lo tiene identico). Il token arriva da un secret-file nuovo,
  `secrets/cf_api_token.txt` (permessi Zone·Zone·Read e Zone·DNS·Edit sulla zona), letto
  col segnaposto `{file.…}`: mai in una variabile d'ambiente.
  - Il container ha `DAC_OVERRIDE` in più, e solo con questo overlay: il secret è un bind
    mount 600 dell'UID 1000 e Caddy è root senza capability. Misurato: senza, Caddy legge
    un token vuoto e non parte.
  - Con un ingresso diverso da Caddy la CLI **rifiuta** di costruire il compose finché la
    feature è dichiarata; gli installer avvisano e proseguono senza overlay, e se il token
    sulla VPS non c'è avviano Caddy in HTTP-01 dicendolo.
  - `verify_digests` verifica le immagini che lo stack attivo usa davvero (da `docker
    compose config --images`) e dice «non attivo — non verificato» per le altre del lock:
    prima le pretendeva tutte, e con un'immagine opzionale nel lock ogni update a feature
    spenta sarebbe fallito. `vps1777 version` scrive «non attivo» per l'immagine spenta.
  - `secrets-status` conosce `cf_api_token` (soglia 180 giorni: con DNS·Edit si riscrive
    la zona), atteso solo con la feature accesa.
  INGRESS, SECRETS, OPS, UPDATE e ARCHITECTURE (IT/EN dove c'è) aggiornate.

### Cambiato
- **L'ingresso Caddy passa da 2.8 a 2.11.4** (`caddy:2.11-alpine`, fissata per digest). La
  linea 2.8 non riceveva più aggiornamenti: Dependabot avanza solo il digest dello stesso
  tag, e sulle immagini dei compose non ha mai aperto una PR (rilievo a parte). Verificato
  prima del salto: il Caddyfile del repo è valido su tutte e due le versioni, con gli stessi
  avvisi; e le unità di `max_size`, su cui `test_tetti_coerenti` ancora il margine
  dell'upload, sono rimisurate fianco a fianco (1000 byte → 200, 1001 → 413 su entrambe:
  1KB = 1000). È anche la linea su cui si costruisce il plugin DNS di Cloudflare, che su
  2.8 non compila.

### Corretto
- **Il ledger dichiarava «non rilasciate» cinque voci uscite il 24/09**: `get_session`,
  `get_stirpe` e il prefisso `recupero/` del bundle (0.51.0), i filoni della tabella
  `sessioni` e `documents/` del bundle (0.51.2). Il loro `since` era rimasto quello scritto
  il giorno della PR.
- **L'ingresso Cloudflare Tunnel non poteva partire, dal 23/06.** Due difetti misurati il
  01/10, mentre si preparava DNS-01: `cloudflared` 2024.12.0 ignorava `TUNNEL_TOKEN_FILE`
  (si fermava con «requires the ID or name of the tunnel»), e l'immagine gira come
  `nonroot` mentre il token è 600 dell'operatore («Failed to read token file: permission
  denied» anche con una versione che lo conosce). Ora `cloudflared` 2026.9.3, fissato per
  digest, gira come `1000:1000`, lo stesso UID degli altri servizi e dei segreti. Prova:
  con un token finto 600 risponde «token is not valid», cioè il file è stato letto. Un
  test tiene ferme le due condizioni. L'immagine era ferma perché Dependabot non legge gli
  overlay `compose.*.*.yaml` (rilievo a parte).

## [0.65.0] — 2026-10-01

**`search_ibrida` fa leggere il punto, non l'inizio**: snippet a 64 token e il parametro
`passaggio`. Sui vocali gli elementi che si leggono senza aprire il file passano da 9 a 17
su 30.

### Aggiunto
- **`search_ibrida` fa leggere il punto, non l'inizio.** Il banco delle lezioni di graphify
  aveva mostrato che il vuoto non è trovare il file (a 20 righe la ricerca porta già 27-29
  elementi su 30) ma leggerlo: lo snippet si fermava prima della risposta. Con un secondo
  conteggio (S: l'elemento si legge senza aprire il file) sulle 15 domande dei CRITERIO:
  - lo snippet passa da 32 a **64 token** di default (64 è anche il tetto di FTS5): vocali
    da 9 a 13 elementi su 30, verbali da 9 a 11, Telegram invariato;
  - il parametro nuovo **`passaggio`** (0 = spento, fino a 400 parole) sostituisce lo
    snippet con la finestra più fitta di termini della domanda, presa dal testo intero:
    vocali 17 con 200 parole (20 con `limit=20`). Costa token, circa 270 per riga a 200
    parole, ed è dichiarato.
  RICERCA-IBRIDA e ARCHIVE IT/EN aggiornate.

## [0.64.4] — 2026-10-01

**Il gateway_secret non si stampa più davanti a un agente (H77)**: la rotazione e
l'installazione lo consegnano in un file 600 quando l'output non va a un terminale.

### Sicurezza
- **Il gateway_secret si consegna come la password admin (H77).** `rotate-secret.sh
  gateway_secret` stampava `Nuovo gateway_secret: <valore>`, e `deploy.sh` stampava
  `RESULT_SECRET=<valore>` e l'URL del connettore col segreto dentro: davanti a un agente
  finivano nel transcript, e da lì nell'archivio (è la radice di H76). Ora una funzione
  `consegna_gateway_secret`, identica nei due script, stampa davanti a un terminale e
  altrimenti scrive segreto e URL dei connettori in `~/.config/vps1777/gateway-secret-<data>.txt`
  (600), stampando solo il percorso. Fuori da un terminale `deploy.sh` emette
  `RESULT_SECRET_FILE=` invece di `RESULT_SECRET=`: chi automatizza `deploy.sh` legge il file.
  Misurato sulla VPS: dei 5 segreti in uso solo il gateway_secret compare in chiaro
  nell'archivio (2 righe in 2 DB).

## [0.64.3] — 2026-09-30

**Due code della redazione di H76**: l'URL del connettore senza schema non esce più, e le
etichette dei Project non vengono più scambiate per un token.

### Corretto
- **Due code di H76 dalla raccolta della curatrice.**
  - Il segmento segreto dell'URL del connettore restava in chiaro quando l'URL era scritto
    senza `https://` (`host/<segreto>/archive/mcp`, un messaggio del 21/06). Ora la regola
    non chiede lo schema, e in cambio vuole un segmento con maiuscole, minuscole e cifre,
    come un `token_urlsafe`.
  - Un falso positivo di H74: nelle etichette `memory:legacy-20260926:<nome Project>` la
    coda `20260926:<nome>` ha la forma di un token Telegram tagliato, e 8 etichette su 15
    uscivano «[credenziale redatta]». Le cifre attaccate a un trattino o a due punti non
    aprono più un token.
  - Misurato sulla VPS: il caso del 21/06 è a 0 su 2 in chiaro, le etichette colpite sono
    0 su 15, e le URL di connettore trovate sono 46 (le 45 di prima più quella senza
    schema), tutte segreti veri.

## [0.64.2] — 2026-09-30

**Due segreti senza prefisso non escono più dall'archivio**: le righe `RESULT_SECRET=…`
dell'installer e l'URL del connettore portavano in chiaro il `gateway_secret` in uso.

> **Non esiste una 0.64.1.** Il tag `v0.64.1` è stato spinto per errore sul commit di #383,
> dove VERSION diceva ancora 0.64.0, mentre la PR di rilascio era ferma per un test
> instabile (curato qui sotto). La guardia del workflow Release l'ha rifiutato («VERSION non
> combacia col tag»), quindi nessuna release è uscita. I tag non si riscrivono: il numero si
> salta.

### Corretto
- **`test_i_guardiani_mordono` poteva cadere per una corsa, non per un guardiano.** In CI il
  30/09 la copia del repo di prova con `copytree` è fallita con «objects/0a: No such
  file»: le cartelle degli oggetti sparivano durante la copia, e il rosso ha fermato la PR
  di rilascio. Ora ogni copia è un `git clone --no-hardlinks`, che legge gli oggetti
  sciolti o impacchettati allo stesso modo, e il gc automatico è spento nelle copie.

### Sicurezza
- **La redazione di archive1777 copre due segreti senza prefisso di fornitore (H76).** La
  raccolta degli oggetti della curatrice ha trovato in messaggi di giugno le righe
  `RESULT_SECRET=…` che `deploy.sh` stampa a fine installazione, incollate in chat. Misurato
  sulla VPS con la redazione vera: uscivano in chiaro da 7 DB, e il confronto delle impronte
  (nessun valore stampato) dice che il valore era il `gateway_secret` in uso. Anche l'URL del
  connettore, `https://<host>/<segreto>/<servizio>/mcp`, che `deploy.sh` stampa per
  costruzione, compariva 45 volte su 283.045 righe. Due regole nuove, sul modello di
  gitleaks: il valore assegnato a un nome da segreto (almeno 16 caratteri con lettere e
  cifre; il nome resta) e il segmento segreto dell'URL (host e servizio restano). Sulla
  stessa misura colpiscono 15 assegnazioni, tutte segreti veri. Le chiavi Tailscale del
  rilievo erano già redatte. Ruotare il segreto trapelato spetta all'operatore
  (SECRETS, «Rota `gateway_secret`»): cambiano le URL dei connettori.

## [0.64.0] — 2026-09-30

**Una lezione di graphify misurata prima di portarla dentro**: `search_ibrida` accetta
riformulazioni fuse in una sola top-k, e il guadagno è dichiarato per quello che è (piccolo,
e solo nelle prime righe). In più il pre-flight dei segreti regge Python 3.14.

### Aggiunto
- **`search_ibrida` accetta `riformulazioni`**: fino a 3 altri modi di dire la domanda. Ogni
  testo porta la sua lista FTS e la sua lista vettoriale, e la fusione RRF resta **una**, con lo
  stesso `limit` (la tecnica è nota come RAG-Fusion). Nasce da una lezione dei test di graphify
  sull'archivio, «riformulare vale quanto il grafo», rimisurata su un banco a criterio cieco:
  a parità di righe vale +1 e +3 elementi su 30 nelle prime 10, e niente nelle prime 20. Il
  confronto di settembre sommava tre top-10 contro una. Serve a chi legge pochi risultati.
  `semantica.fondi_rrf_liste` generalizza la fusione a N liste (`fondi_rrf` ne è il caso a
  due, invariato); `parametri.testi` dice quanti testi sono entrati. RICERCA-IBRIDA e ARCHIVE
  IT/EN aggiornate.

### Corretto
- **Il pre-flight dei segreti con Python 3.14 scambiava una cartella `secrets/` illeggibile per
  segreti ASSENTI.** Da 3.14 `Path.is_file()` inghiotte il `PermissionError` e risponde
  `False`, quindi il ramo «DIRECTORY NON LEGGIBILE» non scattava più, e il rimedio suggerito
  era quello opposto (ricreare i file). Ora si usa `stat()`, che solleva allo stesso modo in
  ogni versione: «non c'è» è solo `FileNotFoundError`/`NotADirectoryError`. Trovato perché
  `tools/check.sh` in locale ha preso Python 3.14; la CI gira con 3.12, dove non si vede. Per
  questo un test nuovo simula il comportamento di 3.14 e presidia il caso su ogni versione.

## [0.63.5] — 2026-09-29

**I residui dell'audit, e i due guadagni del banco del template senza il template**: le feature
dichiarate valgono su tutte le vie (setup.sh, update, rollback); i volumi di Caddy e Portainer
entrano nel backup; l'indice notturno nel ledger; `tools/check.sh` rifà la CI in locale, i
guardiani provano di mordere, e in CI un presidio che saltava ora gira.

### Corretto
- **I volumi di Caddy e Portainer non entravano in nessun backup** (residuo dell'audit, misurato
  sulla VPS). Il backup dall'host chiedeva la lista a `docker compose config --volumes` senza
  `-f`, cioè al solo `compose.yaml`, mentre il suo commento prometteva «segue gli overlay
  attivi»; il container notturno monta una lista fissa. Ora `backup.sh` unisce ai volumi
  dichiarati quelli che Docker conosce per etichetta di progetto: con Caddy i certificati, con
  Portainer i suoi dati, entrano nel backup dall'host e in quello di ogni `vps1777 update`.
  Tolta anche una trappola: `compose.ops.backup.yaml` diceva di «decommentare» i volumi di
  Caddy, ma il file è gestito e il primo update cancella la modifica a mano. BACKUP-RESTORE
  IT/EN allineate.
- **Il ledger dichiara l'indice notturno e lo strumento dell'indice dal PC** (residuo dell'audit):
  `archive.indice-notturno` (timer, servizio compose del profilo `indice`, comando
  `indice-notturno`, opt-in dalla 0.57.0) e `archive.indice-dal-pc` (`tools/indice_semantico.py`)
  esistevano senza voce. La voce del costruttore diceva «non rilasciato» e «sulla VPS non si fa»:
  ora `since: 0.51.0`, e gli aggiornamenti incrementali li fa anche il job notturno.
- **Le feature dichiarate valgono su tutte le vie, fin dal primo giro** (residui dell'audit della
  doc). `setup.sh` avviava solo il profilo d'ingress: il backup, acceso di default, restava
  dichiarato e senza container fino al primo `vps1777 update`. Ora passa a `docker compose` gli
  overlay e i profili delle feature, come `deploy.sh` e l'installer grafico, e il
  confronta-installer ha un asse nuovo, «overlay delle feature (ops.*)», che diverge se una via
  li perde. E update, rollback e auto-rollback riallineano il timer dell'auto-update a
  `VPS1777_FEATURES` come fa l'install: togliere `autoupdate` e aggiornare lo lasciava acceso, e
  rimetterlo non lo riaccendeva. Le altre unit restano come l'operatore le ha lasciate. OPS.md
  e il referto di `deploy.sh` allineati.
- **CONTRIBUTING descriveva il gate anti-leak del pre-commit com'era prima del 27/09**
  («non è in questo repo: stampa NON MISURATO»). Da allora, su un clone qualunque, il
  pre-commit ripiega su `security/check_no_leaks.py` e ferma il commit: ora CONTRIBUTING
  lo dice, e il test dei guardiani lo prova con un commit vero.

- **In CI `test_checker_sa_rifiutare` saltava per intero**: al passo di `tools/tests` mancava
  PyYAML («check_findings.py stesso richiede PyYAML»), e con lui non giravano altri 6 test. Ora
  `ci.yml` e `tools/check.sh` lo passano: 493 test girano invece di 486.

### Aggiunto
- **`bash tools/check.sh` rifà in locale i job `lint` e `contract` della CI, con un
  comando** (29/09). Prima di una PR i controlli erano una dozzina di comandi da
  ricordare, ciascuno con le sue opzioni. Ora sono ruff e shellcheck agli stessi pin della
  CI, i guardiani che non sono test (con le loro autoprove), le suite una alla volta come
  nel job `contract`, e alla fine un riepilogo verde/rosso. Se manca uno strumento
  (docker, uv) esce 2 e lo dice: non finge un verde. Non installa niente e non riscrive
  file tracciati. Le fasi si lanciano anche da sole (`lint`, `guardiani`, `test`). La
  fonte di verità resta `ci.yml`: `test_check_sh_segue_la_ci.py` va in rosso se la CI
  esegue uno script di guardia, una suite o un pin che `check.sh` non ha.
- **I guardiani senza autoprova dimostrano di mordere ancora**
  (`tools/tests/test_i_guardiani_mordono.py`). Per l'anti-leak, il registro dei rilievi,
  il ledger delle feature, il pre-commit e le traduzioni, il test costruisce un guasto in
  una copia del repo e verifica tre cose: il guardiano è agganciato (lo esegue una riga di
  codice, non un commento), sul guasto esce ≠0 per la ragione attesa, sulla copia sana
  esce 0. I guasti sono sette: una credenziale finta in un doc e in un commit, un export
  di sessione aggiunto con `-f`, un'evidenza sparita dal codice, un tool MCP senza voce
  nel ledger, una voce il cui tool è sparito, una pagina italiana cambiata dopo la
  traduzione. Dove serve PyYAML lo chiede a `uv` invece di saltare: in CI
  `test_checker_sa_rifiutare.py` lo salta, e quindi non gira mai.

## [0.63.4] — 2026-09-28

**Una `notebook_query` in corso si ritira rilanciando la stessa domanda**: serve ai client
che non vedono ancora `notebook_query_esito`.

### Corretto
- **Una `notebook_query` in corso si ritira anche senza `notebook_query_esito`.** La
  chat su claude.ai che ha provato la 0.63.3 riceveva il `query_id` ma non vedeva il tool
  per ritirarlo (il client tiene lo schema dei tool finché il connettore non riconnette),
  e rilanciando la domanda ne faceva partire un'altra da zero. Ora la stessa domanda sullo
  stesso notebook (stesse fonti, stessa conversazione) si aggancia alla query in corso, o
  finita e non ritirata: funziona con qualunque schema.

## [0.63.3] — 2026-09-28

**`notebook_query` non fa più scadere il client di claude.ai**: oltre i 25 s torna un
`query_id` da ritirare con `notebook_query_esito`, e il log dice per ogni chiamata se è
andata, fallita o è stata chiusa dal client.

### Corretto
- **`notebook_query` non fa più scadere il client** (28/09). Da claude.ai la query dava
  «MCP tool call failed» a ~30 s, anche su un notebook da cinque fonti, mentre NotebookLM
  quel giorno rispondeva in 19-124 s; dal server la chiamata risultava chiusa dal client,
  senza errori. Ora si aspetta al massimo `attesa_max` (default 25 s, tetto 270): se la
  risposta non c'è ancora torna `{stato: "in_corso", query_id}` e la query continua sul
  server; il tool nuovo `notebook_query_esito(query_id)` la ritira. Il bot e la Mini App
  passano `attesa_max=270` e ricevono la risposta intera come prima. nb1777 ha 39 tool.
- **Il log di nb1777-mcp distingue tre esiti**: `ok`, `fallito` e `interrotto` (il client
  ha chiuso la richiesta). La 0.63.2 scriveva solo i fallimenti, e la chiusura dal client
  (un `CancelledError`, non un'eccezione del tool) non lasciava traccia: la chat che ha
  segnalato il guasto ha chiesto di contare a parte riuscite e fallimenti.

## [0.63.2] — 2026-09-28

**nb1777-mcp scrive nel log i tool che falliscono**: un guasto visto dal client lascia la
sua causa sulla VPS anche quando, un'ora dopo, tutto risponde di nuovo.

### Corretto
- **nb1777-mcp scrive nel suo log i tool che falliscono** (nome, durata, errore senza
  contenuti e troncato). Il 28/09 una chat su claude.ai ha visto `notebook_query` fallire
  per qualche minuto anche su un notebook da cinque fonti, mentre `nb_list` rispondeva;
  sulla VPS non restava traccia (il gateway vede solo il `200` dello streaming), e un'ora
  dopo, quando la query rispondeva di nuovo, anche in 2 minuti su 99 fonti, la causa non
  si leggeva più. TROUBLESHOOTING dice come cercarli.

## [0.63.1] — 2026-09-28

**Due residui dell'audit, curati il giorno stesso della 0.63.0**: la nota di `finestra`
che usciva «[telefono redatto]» (trovata dalla prova dal vivo), e la password admin
generata che gli script stampavano anche davanti a un agente (H75, trovata dalla misura
della redazione sugli snippet veri).

### Sicurezza
- **La password admin generata non si stampa più quando l'output non va a un terminale**
  (H75). `setup.sh`, `deploy.sh` e `tools/rotate-secret.sh` la mostravano sempre: lanciati
  da un agente, la password finiva nel transcript e da lì nell'archivio. La misura della
  redazione sugli snippet veri ne ha trovata una, e Neo ha ruotato quella del pannello.
  Ora `consegna_password` (identica nei tre script, un test lo controlla) stampa solo a un
  terminale; altrimenti scrive la password in `~/.config/vps1777/admin-password-<data>.txt`
  (600) e dice dove. Tolta la riga `RESULT_ADMIN_PWD` di `deploy.sh`, che l'installer
  grafico non legge più. Doc: ONBOARDING, PRIMI-15-MINUTI, SECRETS.

### Corretto
- **La nota di `finestra` in `get_conversation` usciva redatta.** «queste sono 27718-27722»
  ha la sagoma di un telefono (due gruppi di cifre col trattino), e la redazione in uscita
  la mascherava: dal vivo sulla 0.63.0, «queste sono [telefono redatto] più la scheda». Ora
  «queste vanno dalla 27718 alla 27722»; `da` e `a` restano campi numerici. Trovato dalla
  prova dal vivo della release, il giorno stesso.

## [0.63.0] — 2026-09-28

**L'audit della documentazione «con la stessa cura del codice»** (#351-#363): ogni doc
IT/EN riletta contro il codice, e i difetti che la rilettura ha fatto emergere curati nel
codice prima che nella prosa — la redazione ai bordi dello snippet (H74), `since/until`
anche sul ramo vettoriale di `search_ibrida`, i filtri scritti male che ora sono errori,
`restore.sh` che trova la chiave age degli installer, lo speaker dei gruppi Telegram.

### Aggiunto
- **Nei gruppi Telegram dell'archivio il proprietario è `human` e gli altri membri
  `other`** (scelta di Neo, 27/09, su rilievo della curatrice): prima lo speaker era
  sempre `unknown` e `speaker='human'` rispondeva 0 anche sui messaggi del proprietario.
  Chi è il proprietario lo dice la configurazione, mai una stima: `TELEGRAM_OWNER_ID`
  contro il `from_id` dell'export JSON, i nomi in `ARCHIVE_TELEGRAM_PROPRIETARIO` per
  l'export HTML e per i DB già caricati (`vps1777 archive-migra --db <nome> --telegram`,
  a secco di default). Senza configurazione resta tutto `unknown`. `other` è un valore
  nuovo di `speaker`, accettato da `search`, `count` e `search_ibrida`.

### Hook git
- **Il `pre-commit` versionato dice cosa fa, e usa gli strumenti della CI** (rilievi di
  Sagoma e dell'audit della documentazione, 27/09). L'intestazione diceva «Non blocca
  mai» e il corpo blocca su tre gate (anti-leak, shellcheck, ruff): ora lo dice. Su un
  clone qualunque il gate anti-leak era sempre «NON MISURATO» (cercava lo strumento in
  una cartella che esiste solo sulla macchina dell'autore): ora ripiega su
  `security/check_no_leaks.py`, il criterio della CI, e ferma il commit se trova
  materiale credenziale (provato su un clone pulito). ruff alla versione della CI
  (`0.15.22`) e shellcheck allo stesso digest della CI invece di `:stable`, tenuti da un
  test. `installa.sh` e il test riconoscono gli stessi nomi di hook (erano 6 contro 8), e
  `installa.sh --stato` nomina gli hook installati che non vengono dal repo.

### Corretto
- **Residui dell'audit della documentazione** (27/09): il commento di
  `TELEGRAM_OWNER_ID` nel gateway diceva «0 = nessuna restrizione», l'opposto del
  comportamento (senza owner la Mini App nega a tutti, H1); `NB1777_ALLOWED_ORIGINS` era
  dichiarata in settings, compose e README e nessun codice la leggeva (tolta: una CORS
  che sembra configurata e non lo è); il referto di `deploy.sh` prometteva le feature
  «riprodotte a ogni update», e il timer dell'auto-update un update non lo tocca; la
  verifica 3 del collaudo vergine lanciava il servizio del check, che non esercita
  l'auto-update; `admin.py` e `onboarding.py` parlavano ancora di `auth.json`.
- **archive1777: un filtro scritto male è un errore, non uno zero.** `campi` sbagliato
  lo era già; `speaker`, `voice` e `sort` sbagliati rispondevano 0 righe (o l'ordine di
  default) senza dirlo, e «speaker='neo'» si leggeva «non l'ha mai detto». Ora tutti si
  controllano all'ingresso di `search`, `count` e `search_ibrida`, anche quando non c'è
  nessun DB su cui la ricerca li avrebbe incontrati. ARCHIVE IT/EN allineata al codice
  anche su `check_integrity` (`non_misurato`, `-wal`, la forma della risposta), `voci` in
  `describe_databases`, gli indici dello schema, l'output di `--migra`, `check_term` sui
  caratteri in testa (`.NET`), l'ordine della stirpe, i `.json` che non sono Telegram, e
  lo `speaker` dei messaggi Telegram (oggi `unknown`: il mittente sta nel testo).

- **Il restore trova da solo la chiave age degli installer.** `deploy.sh` e l'installer
  grafico la creano in `~/.config/vps1777/age-key.txt`; `restore.sh` la cercava solo in
  `~/.config/age/keys.txt`, e con i default si fermava con «chiave age non trovata» — il
  giorno in cui serve. Ora cerca `AGE_KEY`, poi il posto degli installer, poi quello di
  `age-keygen`; `--chiave` dice quale userebbe. Il comando di riavvio che stampa comprende
  anche gli overlay delle feature (`VPS1777_FEATURES`): prima il backup notturno restava
  spento dopo un restore. Provato col ciclo vero backup → restore.
- **La chiave della Mini App segue il token anche fuori dall'update.** `rotate-secret.sh
  telegram_bot_token` e `vps1777 rollback` non la riderivavano: col token nuovo il bot
  rispondeva e la Mini App rifiutava tutti. La nota in `/admin/secrets` citava un comando
  `vps1777 up` che non esiste.
- **`secrets-status`** non mette più `cloudflared_token` fra i mancanti su chi non usa
  Cloudflare (un avviso che scatta sempre copre quello vero); il timer delle scadenze e i
  messaggi degli installer dicevano «settimanale», e gira ogni giorno dalla 0.41.1.
- **`busybox` pinnata a digest** (`1.37.0@sha256:…`) in snapshot, backup, restore e check
  delle scadenze: era `:latest`, fuori dal presidio H66 che tiene le immagini dei compose.
- **archive1777: tre promesse della documentazione che il codice non teneva** (audit
  della documentazione, 27/09):
  - `get_conversation` prendeva le **prime** `limit` righe: su una chat più lunga di 200
    l'uuid chiesto e la scheda della sessione restavano fuori, in silenzio. Ora torna una
    finestra che li contiene sempre, e la riga del match dichiara `finestra` (quante
    righe ha la chat, quali sono queste). Il ramo lineare ritaglia in SQL, senza leggere
    un project intero (61.211 righe: 0,4 s sul primario).
  - `describe_databases`: `newest` usava `max(ts)` senza la regola dello schema
    (`ts_source <> 'data-export'`), e le schede e le memorie di `recupero/` lo spostavano
    alla data della fotografia.
  - `search`: una `parola:` qualunque era presa per un filtro di colonna e la query
    passava intatta al parser — `errore:grave` o un URL morivano con «no such column».
    Ora resta un filtro solo `colonna:` di una colonna vera; il resto si quota.
- **Sicurezza — la redazione dell'archivio regge anche ai bordi dello snippet.** Lo
  snippet di FTS5 è una finestra che comincia e finisce dove capita, anche a metà di un
  token, e il ramo vettoriale di `search_ibrida` taglia il testo a 400 caratteri: il
  pattern completo non c'era più e il pezzo restava in chiaro (una finestra che comincia
  dopo `ghp_` lasciava uscire il corpo del token). Ora si maschera anche un segreto
  tagliato: prefisso noto in fondo al testo, corsa base62 in testa dopo `…`, blocco di
  chiave privata a metà. E i valori dell'anagrafica si cercano senza maiuscole e
  attraverso gli evidenziatori `«»` (`«Mario» Rossi` usciva). Trovato dall'audit della
  documentazione (27/09), che confrontava la promessa di ARCHIVE.md col codice.
- **Il ledger vuole «condizione O data»**: una voce `deferred` con `follow_up.verify` deve
  portare anche `follow_up.rivedi_dopo`. La macchina la promuove quando la condizione si
  avvera ([PROMUOVI]) e la rimette davanti quando la data passa ([RIVEDI]). Un rinvio che
  aspetta solo una condizione non scatta mai, se la condizione non arriva: è la lezione del
  gemello todo_or_die, portata dalla curatrice dei rimandi (27/09). Oggi nessuna voce era
  in questo caso: la regola è preventiva.
- **`search_ibrida`: `since` e `until` valgono anche per il ramo vettoriale.** Prima
  filtravano solo la lista FTS5, e i vettori restituivano righe fuori dalla finestra:
  chi chiedeva settembre si vedeva tornare maggio. Ora la finestra vale per tutte e due
  le liste, con la regola di `search` (`ts >= since`, `ts <= until`, righe senza ts
  fuori), e col filtro il knn chiede più vicini come già per `speaker`. Trovato
  dall'audit della documentazione (27/09).

### Documentazione
- **SECURITY.md allineata al codice** (audit della documentazione, 27/09): la Mini App si
  verifica con la chiave derivata e una finestra di 12 ore (non col token, non 24 ore);
  `archive-data` lo scrive anche il job `indice-notturno`; `RELEASE_PAT` riaprirebbe H24;
  Dependabot copre anche `uv`; il digest nel compose è facoltativo finché un'installazione
  nuova non fa il primo update; della fascia alta restano parziali H4, H5 e H51 (non «tutta
  chiusa»); H24 fuori dall'elenco dei parziali; la sintesi inglese dice come segnalare una
  vulnerabilità come la parte italiana (niente issue pubbliche, l'email).
- **README IT/EN, INSTALL IT/EN, UPDATE IT/EN, OPS, PRIMI-15-MINUTI, GLOSSARIO,
  CONTRIBUTING IT/EN allineati al codice** (audit della documentazione, 27/09): i cinque
  secret del gateway (non il token del bot); lo snapshot pre-update ha due volumi; la
  forma vera dell'immagine con il digest facoltativo; il controllo delle scadenze è
  giornaliero; il quarto timer, facoltativo (`indice-notturno`); l'esito 75 del lock
  occupato; update e rollback non accendono né spengono il timer dell'auto-update, e i
  gesti che servono per cambiare una feature; le immagini sono solo amd64; cosa fa davvero
  il `sudo` di `setup.sh` sul PC di chi prova (unit, unattended-upgrades, fail2ban); il
  client `notebooklm-mcp-cli==0.12.0`; le sei schede del pannello; il glossario con ruolo,
  speaker/voice e stirpe; CONTRIBUTING senza `mypy` (non gira da nessuna parte), con i
  test, gli hook (`tools/hooks/installa.sh`) e il rilascio.
- **Metodo, registro e intestazioni allineati al codice** (audit della documentazione,
  27/09): la coordinata `tools/vps1777.py:1021-1032` per `snapshot_prune` è rimasta in
  SECURITY.md dal 27/07 puntando a un'altra funzione, e il presidio delle coordinate la
  dava per curata dal 17/08 (era in range: il caso che dichiara di non vedere); corretta,
  con la potatura vera (versioni n e n-1 dal 29/08, non 72 ore). `features.yaml` senza
  coordinate `file:riga` (nessuno le verifica) e con lo schema di `dove` che lo dice;
  REVIEW.md coi conteggi di oggi e H24 accettato; FEATURES-METODO (cosa enumera il
  verificatore, la quarantena, H24); H24 e H56 nel registro con le note datate; le
  intestazioni ferme a quattro immagini (release, dependabot, gate, compose.yaml);
  `compose.build.yaml` senza `ocr`, che un build locale pullava invece di costruire.
- **CLI IT/EN, TROUBLESHOOTING, BACKUP-RESTORE IT/EN, SECRETS, CIFRATURA-ARCHIVIO,
  INGRESS allineate al codice** (audit della documentazione, 27/09): le opzioni che
  mancavano (`--home`, `--from-intent`, `--require-cosign`, `bootstrap --bundle`,
  `archive-ingest --project/--nlm`, `indice-notturno --disabilita`), cosa fanno davvero
  `check`, `status`, `rollback` (conferma sempre, esiti 75 e 2) e `archive-ingest` (i file
  di testo vanno diretti all'indexer); la quarantena scatta solo con `--eta-minima`; lo
  snapshot ha due volumi; il restore non riavvia e sovrascrive anche `.env` e i compose;
  l'inventario dei secret con la chiave derivata e `archive_desc_secret`; DNS-01 con
  Caddy dichiarato non predisposto; `INGRESS_PROFILE` nel `.env`.
- **NB1777, MINIAPP, PLUGINS, ONBOARDING e i docstring di nb1777-mcp allineati al
  codice** (audit della documentazione, 27/09): sei endpoint interni e non quattro;
  in compose nb1777-mcp ascolta su `0.0.0.0` della rete interna; il bot lo chiama
  direttamente; il container senza browser, col rootfs in sola lettura e il client
  0.12.0; `studio_download` restituisce un `download_url`; la Mini App verificata con
  la chiave derivata (H54), l'URL mascherato (H26) e l'owner ricontrollato a ogni
  richiesta (H27); il plugin d'esempio si configura con `PLUGIN_HOST`/`PLUGIN_PORT` in
  `__main__.py`, e il bot d'esempio sta anche su `egress` (senza, non raggiungeva
  Telegram: curato anche il file d'esempio); il pannello di setup si apre dal
  loopback (Funnel, dominio HTTPS o tunnel SSH), non da `http://<IP>:8080`; `--apply`
  scrive la chiave derivata e azzera `TS_AUTHKEY`. Docstring nuovi o corretti per
  `source_add_file` (il path è del container), `source_rename`, `studio_rename`,
  `studio_create_all_9`, `memoria_check`.
- **ARCHITECTURE IT/EN allineata al codice** (audit della documentazione, 27/09):
  il gateway non ha più il token del bot ma la chiave derivata (H54) e vede la cartella
  `onboarding/` dell'host; la rete `funnel` del profilo Tailscale e il gateway fuori da
  `ingress` in `compose.yaml` (H50); i volumi `nlm-artifacts`, `gateway-uploads`,
  `caddy-config`, `portainer-data` (`cf-data` non esisteva); il job `indice-notturno`;
  i sei endpoint interni di nb1777-mcp (mancavano i due degli artefatti); il flusso di
  installazione del profilo sta in nb1777-mcp, non nel gateway; `up -d` e non `restart`
  per un plugin; auto-update con quarantena e digest nel `.env`; i secret sono bind-mount,
  non tmpfs; gli overlay operativi senza `cap_drop` dichiarati. La tabella degli hardening
  della review diventa storia dichiarata, con una tabella «dopo il dossier» (v0.40 →
  v0.62) e i conteggi del registro di oggi (74: 63 chiusi, 8 parziali, 3 accettati, con H74 di questa stessa versione).
  Nel riquadro, le colonne allineate e la porta di ocr. In `compose.yaml` i commenti
  stantii: «FastMCP senza /health» sopra un healthcheck HTTP, `auth.json`,
  `gateway-uploads` «fuori dal backup», secret «tmpfs», l'intestazione delle reti fuori posto.
- **RICERCA-IBRIDA IT/EN**: la tabella dei parametri (`speaker`, `limit` da 1 a 200,
  la finestra temporale), l'esito del banco dei modelli del 27/09 (resta e5-small:
  nessun candidato lo batte sui soli vettori), l'indice di `memoria-claudeai-20260926`
  nel perimetro attuale, «l'indice di oggi» corretto in «l'indice del prototipo».
  Nel docstring di `search_ibrida`, «oggi copre mag-giu 2026» valeva solo per l'indice
  del prototipo: tolto.

## [0.62.2] — 2026-09-27

**La redazione delle credenziali regge anche sugli snippet evidenziati** (`«ghp»_…`): il
buco l'ha trovato la prova dal vivo della 0.62.1, un'ora dopo il rilascio.

### Sicurezza
- **La redazione non si fa più spezzare dall'evidenziatore dello snippet.** FTS5 evidenzia
  la parola cercata con «», e una ricerca `ghp*` restituiva `«ghp»_<resto del token>` in
  chiaro, perché i marcatori spezzavano il pattern appena aggiunto nella 0.62.1. Misurato
  dal vivo, sulla VPS alla 0.62.1, subito dopo il rilascio. Ora credenziali, email,
  telefoni e percorsi trycloudflare si riconoscono sul testo senza marcatori, e si
  sostituisce il tratto corrispondente dell'originale, marcatori compresi.

## [0.62.1] — 2026-09-27

**Quattro rilievi della curatrice dei rimandi, curati in giornata.** Le credenziali non
escono più in chiaro dall'archivio; i messaggi che Neo accoda mentre una sessione lavora
sono parole sue; `search_ibrida` filtra per chi ha scritto; `limit` ha un pavimento e un
tetto.

### Corretto
- **I messaggi che l'utente accoda mentre una sessione lavora entrano nell'archivio come
  sue parole.** Claude Code li scrive come allegati `queued_command` (testo in
  `attachment.prompt`), e l'indexer li scartava: sul primario due frasi accodate da Neo
  contavano 0 con `speaker=human`, mentre sui transcript di un PC ce ne sono 478. Ora
  entrano con `sender='user'` (`speaker='human'`) e il loro posto nella catena. Le notifiche e
  i messaggi di altre sessioni accodati restano fuori: quando il programma li consegna, li
  scrive come turni suoi. Vale per i nuovi ingest. Rilievo della curatrice dei rimandi (27/09).
- **`limit` ha un pavimento e un tetto** in `search` e `search_ibrida`: sotto 1 è un errore
  che lo dice, sopra 200 si taglia. Prima `limit=-1` perdeva in silenzio l'ultimo risultato
  (`[:-1]`), e un numero enorme non aveva misura (rimando aperto dal 12/07).

### Aggiunto
- **`search_ibrida` accetta `speaker`**, come `search`, e il filtro vale per tutte e due le
  liste: nella parte full-text lo fa la query, nella parte vettoriale si scartano le righe
  di un altro speaker (chiedendo più vicini, perché la fusione abbia ancora una lista
  vera). Per «cosa ha detto Neo» su 20 risultati le sue parole erano da 0 a 8 (rilievo della
  curatrice dei rimandi, 27/09).


### Sicurezza
- **La redazione in uscita di archive1777 copre le credenziali in formato riconoscibile**:
  token GitHub, chiavi Anthropic/OpenAI, AWS, Google, Slack, token di bot Telegram,
  auth-key Tailscale, chiavi age, JWT, blocchi di chiave privata («[credenziale
  redatta]»), e il percorso degli URL `*.trycloudflare.com`. Prima copriva solo email,
  telefoni e anagrafica: una ricerca su un DB claude.ai restituiva in chiaro un token
  GitHub e l'URL segreto di un tunnel (rilievo della curatrice dei rimandi, 27/09). I segreti
  senza un formato riconoscibile restano scoperti, e ARCHIVE lo dice.

## [0.62.0] — 2026-09-27

**La catena `parent_uuid` di Claude Code si riallaccia all'ingest** (A5: da 40,3% di
genitori mancanti a 5 righe su 132.912), e **main ha la CI obbligatoria**: questa è la
prima versione aperta con una PR invece che con un commit diretto. Più `anyio` 4.14.2 in
nb1777-mcp, che chiude tre avvisi Dependabot (uno critico).

### Corretto
- **La catena `parent_uuid` di Claude Code si riallaccia all'ingest** (A5). Il genitore di
  un messaggio è spesso un record che l'indexer non tiene (una riga di servizio, un
  allegato senza nomi, un messaggio vuoto). La riga restava appesa a un uuid che nel DB non
  esiste: sul primario il 32% delle righe, su 47 sessioni del PC il 40,3%. Ora risale fino
  al primo antenato tenuto, con una guardia sui cicli: sulle stesse 47 sessioni restano 5
  righe su 132.912. Vale per i nuovi ingest. I DB già scritti li cura solo un nuovo ingest
  del bundle, perché `skipped` non conserva i genitori. `get_context` e `get_conversation`
  leggevano già il file di sessione, quindi per chi cerca non cambia niente.

### Sicurezza
- **`anyio` 4.14.1 → 4.14.2 in nb1777-mcp**: chiude tre avvisi Dependabot aperti dal 18/09
  (GHSA-82r6-8w77-94w6 critico, GHSA-3w57-8xmc-8v26 alto, GHSA-5p39-cfhj-2xmp medio). Gli
  altri servizi erano già a 4.14.2. Nessuno li aveva nominati: li ha trovati la curatrice
  dei rimandi, leggendo gli avvisi aperti.
- **CI obbligatoria su `main`**: i 9 job della CI sono *required status checks*, con
  `enforce_admins`. Nessun commit entra in main senza CI verde, nemmeno quelli dell'owner;
  il commit che apre una versione passa da una PR. Rilievo della sessione template,
  decisione dell'owner (27/09).

## [0.61.1] — 2026-09-27

**La prima release pubblicata con le immutable releases accese**, più `pyjwt` 2.15.

### Sicurezza
- **Immutable releases accese sul repo** (impostazione di GitHub, 27/09): asset e tag di una
  release pubblicata non si cambiano più. Titolo, note e flag prerelease restano modificabili,
  quindi la quarantena dell'auto-update può ancora ritirare una release. I tag git non si
  firmano: basta la firma cosign del bundle (decisione dell'owner, 27/09).
- Dipendenze: `pyjwt` 2.14 → 2.15 (#335), `codeql-action/upload-sarif` 4.38.1 → 4.38.2 (#334).

## [0.61.0] — 2026-09-27

**nb1777-mcp senza browser (902 → 331 MB), immagini base fissate col digest, permessi dei
workflow nel job.** Più una riga di `doctor` e due voci di TROUBLESHOOTING nate dalla prova
dal vivo della 0.58.0.

### Sicurezza
- **Immagini base fissate col digest** nei cinque servizi (`python:3.12-slim@sha256:…`,
  `ghcr.io/astral-sh/uv:0.5.18@sha256:…`), e **permessi dei workflow dichiarati nel job**
  (`rebuild-mensile.yml`, `trivy.yml`: `permissions: {}` in cima). Sono due controlli dello
  Scorecard OpenSSF (Pinned-Dependencies, Token-Permissions), segnalati dalla sessione
  template che l'ha lanciato in sola lettura. La base fresca arriva con la PR settimanale di
  Dependabot (ecosistema `docker`, già attivo per ogni servizio). Un test nuovo tiene
  fermi tutti e due (`tools/tests/test_scorecard_permessi_e_digest.py`).

### Cambiato
- **L'immagine di nb1777-mcp non contiene più un browser: 331 MB invece di 902 MB.**
  Chromium e le librerie di Playwright erano lì «per nlm headless», ma il server non lancia
  mai il browser. nlm lo userebbe solo per il refresh headless, spento dalla 0.60.0, che
  comunque vuole un profilo di browser salvato: nel container non c'è, perché da
  `/admin/nlm` arrivano solo i cookie. Chromium da solo pesava 376 MB, ed era superficie
  d'attacco senza uso. Un test nuovo (`tools/tests/test_nb1777_senza_browser.py`) impedisce
  che rientri senza una ragione.
- **Commenti allineati**: in `compose.yaml` il commento dell'ancora `x-readonly` diceva
  ancora «NON applicato a nb1777-mcp». Era vero fino alla 0.58.0, ed è rimasto indietro
  quando H43 è stato chiuso. Aggiornati anche ARCHITECTURE (IT/EN), UPDATE (IT/EN),
  `dependabot.yml` e il prompt della roadmap di argus1777, che indicava nb1777-mcp come
  modello «con Chromium headless».

### Corretto
- **`doctor` riporta solo la versione di nlm**: dalla 0.9 `nlm --version` aggiunge una
  seconda riga («You are on the latest version.», da un controllo su PyPI con cache di 24
  ore che nlm fa solo per `--version`, non per ogni comando), e finiva nel campo `version`.

### Documentazione
- **TROUBLESHOOTING: `docker cp` verso un container rifiutato** («container rootfs is
  marked read-only»), con la cura `docker exec -i … sh -c 'cat > …'`. Dalla 0.58.0 vale
  anche per nb1777-mcp (`H43`): uno script operativo esterno al repo che faceva `docker cp`
  in `/tmp` di nb1777-mcp si è rotto così, e l'ha segnalato chi lo usava.
- **TROUBLESHOOTING: «update già in corso» esce con 75** dalla 0.59.0, e non è un fallimento.

## [0.60.0] — 2026-09-27

**Il client NotebookLM fa un salto di tre mesi, 0.7.7 → 0.12.0, dopo averlo misurato**:
changelog a monte, `--help` di ogni comando usato e JSON sull'account vero dicono tutti
«solo aggiunte». Il contract-test ora lo pretende per ogni flag.

### Cambiato
- **Il client NotebookLM passa da `notebooklm-mcp-cli` 0.7.7 a 0.12.0.** Il salto è fatto
  a mano, col metodo che il commento di dependabot chiedeva da agosto:
  - changelog a monte letto dalla 0.8.0 alla 0.12.0: il formato del profilo
    (`profiles/default/cookies.json`) **non cambia**, la 0.9.3 aggiunge solo chiavi in
    `metadata.json`;
  - `--help` di tutti i comandi che usiamo, confrontati fra le due versioni: solo aggiunte;
  - chiavi dei JSON (`notebook list/get`, `source list`, `status artifacts`, `query`) sull'account
    vero: solo aggiunte.

  Cosa ci guadagniamo: la 0.11.0 corregge le sessioni che morivano dopo circa 8 ore (il
  recupero dell'autenticazione azzerava il token CSRF), e arrivano le correzioni di
  sicurezza e di affidabilità di tre mesi.
- **Il contract-test copre ogni comando**: legge da `app/core.py` ogni flag di ogni comando
  `nlm <gruppo> <verbo>` e pretende che il `--help` vero lo esponga (25 comandi). Prima
  guardava solo `source`, `download report` e `studio`.
- **Il refresh «headless» di nlm è spento** (`NOTEBOOKLM_DISABLE_HEADLESS_REFRESH=1` su
  nb1777-mcp). Dalla 0.11 nlm prova da sé a rilanciare un profilo di browser salvato, che
  nel container non c'è; e a monte è documentato che su alcuni account il rilancio fa
  revocare la sessione. Il rinnovo resta quello dichiarato: un profilo nuovo da `/admin/nlm`.
- La state card e `doctor` dicono la versione di nlm **installata** invece di un «0.7.7» /
  «0.7.x» scritto a mano, che al primo salto sarebbe diventato falso.

## [0.59.0] — 2026-09-27

**L'ultimo rinvio scaduto, e due difetti che la prova dal vivo della 0.58.0 ha trovato
subito.** `H22` porta il digest verificato dentro il compose. Il timer diventato giornaliero
ha acceso un falso allarme al primo `daemon-reload`, e il primo ingest col rootfs in sola
lettura ha lasciato un file che root non poteva più cancellare.

### Sicurezza
- **Il digest verificato vive anche nel compose** (`H22`, l'ultimo dei rinvii scaduti).
  Dopo `verify_digests` la CLI scrive nel `.env`, insieme a `VPS1777_TAG` e in una sola
  sostituzione atomica, un digest per servizio (`VPS1777_DIGEST_GATEWAY`, …), e ogni
  immagine vps1777 in `compose.yaml` diventa
  `…:${VPS1777_TAG}${VPS1777_DIGEST_<SVC>:+@${VPS1777_DIGEST_<SVC>}}`. Un
  `docker compose pull && up` lanciato a mano nella cartella gira il digest verificato,
  non quello che il registro serve per il tag in quel momento. Due trappole misurate,
  ciascuna con un test: `docker pull nome:tag@digest` lascia l'immagine **senza tag**,
  quindi il pull della CLI resta per tag e il pin si accende dopo la verifica; e un
  `env=` col solo tag, in un rollback, farebbe girare il tag vecchio coi digest nuovi
  rimasti nel `.env`, quindi ogni env di versione nasce da `versione_env`. Rollback e
  bootstrap scrivono i digest della versione a cui tornano.

### Corretto
- **Un update che trova il lock di un altro update non è più un fallimento**: esce con 75
  (EX_TEMPFAIL, «riprova più tardi») e le unit `vps1777-auto-update.service` e
  `vps1777-update.service` lo contano come successo (`SuccessExitStatus=75`). Misurato
  il 27/09 alle 01:48, installando la 0.58.0: il timer passato da `weekly` a `daily`,
  con `Persistent=true`, è scattato al `daemon-reload` fatto dall'update stesso, ha
  trovato il lock ed è uscito con 1. `OnFailure` ha mandato su Telegram «auto-update
  fallito» mentre l'update stava riuscendo. Vale anche per rollback e bootstrap.
- **`archive-ingest` lasciava il file in ingresso dentro nb1777-mcp**: la pulizia finale
  faceva `exec -u root … rm`, ma con `cap_drop: ALL` root non ha `CAP_DAC_OVERRIDE`, e il
  file (e la cartella `ingest/`) sono dell'utente `app` che li crea dalla 0.58.0 (`H43`).
  Misurato sulla VPS alla 0.58.0 col primo ingest di un PDF: ingest riuscito, e poi
  «Permission denied» sul `rm`. Ora il file lo toglie `app`.

### Nota per chi aggiorna
- Dopo questo update il `.env` ha cinque righe `VPS1777_DIGEST_*`: non modificarle a mano.
  Su un'installazione nuova sono vuote (pin spento) fino al primo update.

## [0.58.0] — 2026-09-27

**Il blocco d'igiene: i cinque rinvii scaduti del ledger, chiusi uno per uno.** Uno era
una decisione di Neo (`H24`, rischio accettato), e la rivalutazione chiesta ha spostato la
cura dove stava il rischio: la quarantena dell'auto-update. Due sono stati chiusi con la
misura che aspettavano (`H43`, il journal). Uno era chiuso da tempo e segnalato per sbaglio.
L'ultimo, `H22`, arriva nella prossima release.

### Aggiunto
- **L'update lascia la storia degli step, non solo l'ultimo stato**
  (`ops.update-progress-journal`, rinvio scaduto il 31/08). Ogni step aggiunge una riga a
  `onboarding/update_journal.ndjson`, accanto a `update_progress.json` che resta lo stato
  per la barra dei pannelli. Prima un update riuscito non lasciava l'ordine in cui erano
  girati gli step, e un auto-update notturno non raccontava niente la mattina dopo. Il file
  tiene le ultime 2.000 righe (oltre cento update) e, come il resto della telemetria, non
  può far cadere l'update. Da leggere con `tail -n 20 onboarding/update_journal.ndjson`.

### Cambiato
- **L'auto-update ha una quarantena di 48 ore, e guarda ogni giorno invece che ogni
  settimana** (`H24`). `vps1777-auto-update.service` lancia
  `vps1777 update --yes --eta-minima 48`: una release pubblicata da meno di 48 ore non
  si installa da sola, e il giro lo scrive nel journal. Nelle 48 ore una release
  sbagliata si ritira segnandola *prerelease* su GitHub (`/releases/latest` la esclude).
  Vale solo per il percorso automatico: `vps1777 update` a mano, `--version` e il
  pulsante admin installano subito. Una data di pubblicazione illeggibile o nel futuro
  vale come «troppo giovane». Il timer diventa giornaliero, altrimenti una release ancora
  giovane al momento del giro avrebbe aspettato fino a 9 giorni. Gemelli: Renovate
  `minimumReleaseAge`, Dependabot `cooldown`.
- **`H24` passa a rischio accettato, da rivedere entro il 27/12/2026**. Il gate umano sulla
  creazione dei tag (GitHub environment con revisore) non si attiva: con un solo account
  il revisore è lo stesso token che crea il tag, e un token può approvare via API. Il
  rischio che copriva lo copre la quarantena. Il ragionamento completo è in `SECURITY.md`
  e nel registro.

### Sicurezza
- **Anche nb1777-mcp gira col rootfs in sola lettura** (`H43`, rinvio scaduto il 10/09).
  Il rinvio aspettava un giro NotebookLM reale, e la misura c'è: sulla VPS alla 0.57.1,
  dopo un giro vero, `docker diff` mostra solo `/run/secrets` e `/usr/sbin/docker-init`.
  nlm tiene tutto nel volume (`$HOME=/var/lib/nlm`) e il server non lancia Chromium.
  Adesso tutti i servizi di `compose.yaml` hanno `*readonly`, e un test nuovo lo
  pretende, senza eccezioni.
- **`vps1777 archive-ingest` non usa più `docker cp` verso nb1777-mcp**: su un rootfs in
  sola lettura `docker cp` rifiuta (come sul gateway, #285 bis). Il file viaggia su stdin
  di un `exec` e atterra nel volume degli artefatti (`ingest/`, che `artifact_list` non
  elenca), non in `/tmp`: la tmpfs ha un tetto di 64 MB, e un audio o un PDF lo superano.

### Corretto
- **Il CHANGELOG aveva perso l'intestazione `## [0.46.0]`**: il commit della 0.46.1
  l'aveva sostituita con la propria, e la sezione della 0.46.0 era finita dentro la
  0.46.1. Il tag `v0.46.0` c'era, la sezione no, quindi `check_findings.py` non poteva
  ancorare una voce alla 0.46.0. Rimessa: la sezione è identica a quella del tag.
- **`H71` dichiarava `since: unreleased`** da tre settimane: la cura è uscita nella
  0.46.0 (#276). Il checker lo contava fra i lavori in attesa di rilascio.
- **Il ledger segnalava da quasi un mese un rinvio scaduto su un lavoro già fatto**:
  `ops.secrets-assente-vs-illeggibile` è chiuso dalla 0.40.2 (tre stati, tre rimedi),
  ma il suo `follow_up` era rimasto e `verify-features.py` lo mostrava come
  `[RIVEDI]` a ogni giro. Tolto; il `verify` resta come presidio della cura.
- **La docstring del bot diceva «MVP con 4 comandi» ed «estendiamo a ~60»**: i
  comandi sono 5, e l'estensione è una decisione aperta della roadmap, non un lavoro in
  corso. Ora lo dice.
- **`docs/roadmap/strati-memoria.md`, parte B2**: il match semantico che chiedeva c'è
  (la ricerca ibrida di archive1777). La bozza resta, con una nota datata in testa
  che dice cosa è coperto e cosa resta aperto.

### Nota per chi aggiorna
- Il timer e la unit dell'auto-update si riscrivono da soli con questo update. Da qui in
  poi l'auto-update installa una release solo dopo 48 ore: se ne vuoi una subito, lancia
  `vps1777 update` a mano.

## [0.57.1] — 2026-09-26

### 🐛 Correzioni

- **Costruttore dell'indice: il modello si apre solo se c'è qualcosa da calcolare.** Il
  job notturno della 0.57.0, sul primario, ha un picco di 1.007 MiB contro un tetto di
  1.300 MB (misurato sulla VPS il 26/09, giro senza niente da ricalcolare): quasi tutto
  era il modello caricato per niente. Ora `EmbedderOnnx` lo apre alla prima chiamata,
  mentre l'errore parlante del modello mancante resta alla partenza. E il riassunto di
  `vps1777 indice-notturno` non riporta più l'avviso di telemetria di onnxruntime.

## [0.57.0] — 2026-09-26

### ✨ Nuovo

- **L'indice semantico si aggiorna da solo, di notte, sulla VPS: `vps1777
  indice-notturno`** (gradino 3; scelta di Neo del 26/09). Un timer opt-in (03:30,
  `--abilita`) aggiorna in modo incrementale gli indici che esistono già, solo per i DB
  più recenti del loro indice; non fa mai una prima costruzione. Il costruttore entra
  nell'immagine di archive-mcp e gira nel servizio compose `indice-notturno` (profilo
  `indice`, fuori da `up`), con le guardie per la RAM stretta della VPS: `mem_limit`
  1300m (se sfora muore il job, non archive-mcp), una CPU, nessuna rete, 1 thread,
  sotto-lotti da 4 (nuova opzione `--sotto-lotto` del costruttore: ~0,9 GB di picco
  contro ~1,2 a 16, misurato). Unit con `OnFailure=`, `Nice=15`, I/O idle. Doc:
  RICERCA-IBRIDA.md e CLI.md (IT/EN).

### Nota per chi aggiorna

Il job è spento: si accende con `vps1777 indice-notturno --abilita`, e ha senso solo se
un indice c'è già. L'immagine di archive-mcp porta ora anche il costruttore dell'indice.

## [0.56.0] — 2026-09-26

### ✨ Nuovo

- **`tools/indice_semantico.py aggiorna`: l'indice della ricerca per senso, dal PC alla
  VPS, in un gesto** (gradino 2). Prima erano sei passi a mano: copia del DB,
  costruzione, controllo, confronto col DB sulla VPS, caricamento, prova. Ora uno
  strumento solo stdlib li mette in fila con le loro guardie: copia in streaming via
  ssh (`docker cp … -`, niente file temporanei sulla VPS) con `PRAGMA quick_check`;
  indice di partenza preso dal lavoro precedente o dalla VPS (costruzione incrementale;
  il perimetro serve solo la prima volta); costruzione e `--controlla` col costruttore
  del repo; **nessun caricamento** se il DB sulla VPS è cambiato dopo la copia; carico
  su un nome d'attesa e rinomina atomica. Provato dal vivo su un DB dell'archivio: 13
  s, `search_ibrida` con `registro: true` e `scartati: 0`. Doc: RICERCA-IBRIDA.md
  (IT/EN).

### 🐛 Correzioni

- **archive: «MCP server connection lost» alla prima chiamata dopo una pausa — un indice
  su `project`.** Riprodotto il 26/09: dopo un riavvio di archive-mcp la prima chiamata
  rispondeva in 64,9 s, oltre i 60 s di lettura del proxy del gateway. La redazione in
  uscita, alla prima chiamata dopo un avvio o un cambio della dir, cerca l'anagrafica
  (`project='account:user'`) in ogni DB, e senza indice li leggeva interi: 46,7 s a cache
  fredda su 29 DB. Ora `idx_project` nasce dallo _SCHEMA a ogni ingest, e
  `vps1777 archive-migra --scrivi` lo crea sui DB già caricati (4,6 s e +7 MB sul
  primario). Serve anche a `list_projects` e ai filtri per etichetta. Doc: ARCHIVE.md
  (IT/EN), «Limiti noti».

### Nota per chi aggiorna

`vps1777 archive-migra --scrivi` crea l'indice per etichetta sui DB già caricati (pochi
secondi per DB): finché un DB non ce l'ha, la prima chiamata dopo un avvio resta lenta.

## [0.55.0] — 2026-09-26

### ✨ Nuovo

- **La ricerca per senso entra nel prodotto: `vps1777 indice-modello`.** Fino a qui il
  modello di `search_ibrida` si esportava a mano con torch, e nessuna guida
  d'installazione nominava la ricerca ibrida. Ora il comando scarica l'ONNX
  **ufficiale** di `intfloat/multilingual-e5-small` a revisione fissa, verifica byte e
  sha256 e lo mette nel volume (con `--dest`, in una cartella sul PC per il
  costruttore). Idempotente; un modello diverso già presente (un export a mano) non si
  sostituisce senza `--sostituisci`, perché l'indice costruito con quello è legato alla
  sua impronta. `semantica.codifica` accetta i due grafi: fa lei mean-pooling e norma L2
  quando il grafo restituisce l'hidden state, e passa `token_type_ids`. Misurato contro
  l'indice del primario, costruito col vecchio export: coseno minimo 0,9999996 su 40
  righe. Scelta del 26/09 (ricerca su modelli e metodi alternativi, strada «A ora, il
  salto di qualità si misura col banco»). Doc: RICERCA-IBRIDA.md (il modello, la prima
  attivazione scritta per qualunque DB e con il costo, «8 core» corretto in 4 core / 8
  thread), INSTALL.md e CLI.md, IT/EN.

### Nota per chi aggiorna

Niente da fare: il server legge il modello che c'è. Chi ha già un modello esportato a
mano lo tiene (l'indice è legato a quel file); `vps1777 indice-modello` lo lascia dov'è e
lo dice. Chi non ha ancora la ricerca per senso: `vps1777 indice-modello`, poi
RICERCA-IBRIDA.md, «Attivare la ricerca per senso».

## [0.54.0] — 2026-09-26

### ✨ Nuovo

- **archive-mcp: `campi='testo'` in `search`, `count` e `search_ibrida` — cercare solo
  nelle parole, senza le azioni (#273).** Il codice ingerito (un Edit che scrive una
  fixture, un Read che la legge) sta nella colonna `tools` e con `sort='newest'` si
  presentava come il dato più recente: il 05/09 una fixture di test in prima posizione;
  il 26/09 sul primario 12 righe su 14 con quella frase avevano il testo vuoto. Il nuovo
  parametro restringe la MATCH alla colonna `content`; il default resta `tutto` (scelta
  di Neo: opt-in, nessun comportamento cambia di nascosto). In `search_ibrida` il ramo
  vettoriale tiene solo le righe con parole. Un valore sconosciuto è un errore parlante.
  Doc: ARCHIVE.md (IT/EN), docstring dei tre tool.

## [0.53.0] — 2026-09-26

### 🐛 Correzioni

- **archive: i turni che inietta il programma non sono più parole dell'utente —
  `speaker='system'` (#293).** Dopo la cura degli strumenti (0.52.0) restavano sul
  primario 14.878 righe `human`, e il 75% le aveva scritte Claude Code: 9.643
  `<task-notification>`, 1.115 output di comandi locali, 151 riassunti di compattazione,
  testi delle skill, messaggi di altre sessioni. Ora entrano `sender='sistema'` →
  `speaker='system'` (quinto valore, additivo). All'ingest decide il fatto del record
  (`origin.kind`, `isMeta`, `isCompactSummary`); dove manca, le forme del testo ancorate
  all'inizio. Slash command e `!comandi` restano `human`. Retroattiva con lo stesso
  `vps1777 archive-migra`: sul primario `human` da 15.132 a 3.967. Doc: ARCHIVE.md e CLI.md
  (IT/EN), docstring di `search`.

### Nota per chi aggiorna

Come per la 0.52.0: i DB già caricati si curano con `vps1777 archive-migra` (a secco) e
poi `--scrivi`, che applica insieme le due migrazioni (strumenti → `tool`, turni del
programma → `system`). Nessun re-ingest, nessun indice da ricostruire.

## [0.52.0] — 2026-09-26

### 🐛 Correzioni

- **archive: gli output degli strumenti non sono più parole dell'utente —
  `speaker='tool'`.** In Claude Code l'output di un comando (`tool_result`) viaggia in un
  record di tipo `user`, e l'indexer lo scriveva `sender='user'` → `speaker='human'`: sul
  primario erano **74.818 delle 89.950** righe `human` (83%, misurato il 26/09), e il
  filtro «le parole di chi scrive» restituiva soprattutto `ls` e referti di script. Ora un
  record `user` di soli tool_result entra `sender='strumento'` → `speaker='tool'` (quarto
  valore dell'asse, additivo). Restano `human` le parole dell'utente consegnate in un
  tool_result: le risposte alle domande a opzioni e i rifiuti motivati (riconosciuti
  all'inizio del testo, non ovunque). **Retroattiva senza re-ingest**: migrazione
  idempotente in `write_rows` e il comando nuovo **`vps1777 archive-migra [--db X]
  [--scrivi]`** (sopra `archive_indexer <db> --migra`), a secco per default; FTS e
  indice semantico restano validi. Doc: ARCHIVE.md e CLI.md (IT/EN), docstring di `search`.
- **`vps1777 archive-retag` non fallisce più sugli indici semantici.** Elencava i DB con
  `*.db`, che prende anche i `.vec.db` (dalla 0.48.0): su quelli l'indexer non trova
  `messages` e il comando chiudeva con esito 1 anche a lavoro riuscito. Ora i due comandi
  condividono l'elenco dei DB, senza i `.vec.db`.
- **archive-mcp: `get_context` e `get_conversation` mostrano le azioni delle righe senza
  testo.** Un tool_use dell'assistente o l'output di un comando hanno `content=''` e tutto
  il contenuto in `tools`: le due funzioni restituivano solo `content`, e una sessione
  Claude Code letta dal connettore aveva buchi proprio dove lavorava (misurato il 26/09
  ricostruendo il 24/09). Ora quelle righe portano anche `tools`, troncato da `max_chars`
  come il testo e redatto come ogni campo; sulle righe col testo il payload non cambia.
  Doc: ARCHIVE.md (IT/EN), docstring dei due tool.
- Nota: questa release porta in produzione anche i bump dependabot #307 (azioni di build
  e di CodeQL) e #316 (`pyjwt` 2.14.0, `pypdf` 6.19.0, `starlette` 1.7.0).

### Nota per chi aggiorna

Dopo l'update i DB già caricati tengono i tool_result come `human` finché non ci entra
un ingest. Per curarli subito: `vps1777 archive-migra` (a secco, mostra il delta), poi
`vps1777 archive-migra --scrivi`. Nessun re-ingest, nessun indice da ricostruire.

## [0.51.4] — 2026-09-26

### 🐛 Correzioni

- **archive-mcp: la redazione in uscita non toglie più dai percorsi un valore pubblico
  dell'anagrafica, se l'operatore lo dichiara (`ARCHIVE_REDACT_ESENTI`).** Il `full_name`
  dell'account claude.ai era l'handle pubblico dell'autore, lo stesso nome dei suoi
  repository, e la redazione per valore noto lo mascherava in ogni percorso e in ogni
  etichetta (`corpus-<handle>/…` → «corpus-[dato personale redatto]/…», misurato il 26/09).
  Nuova variabile nel `.env` (CSV, senza maiuscole), **vuota per default**: la politica non
  cambia finché non la scrivi. Vale solo per i valori noti: email e telefoni in formato
  riconoscibile restano redatti anche se esentati. Doc: ARCHIVE.md (IT/EN), `.env.example`.
- **archive-mcp: le date-ora coi trattini dei nomi degli screenshot non escono più come
  telefoni.** «Schermata del 2026-09-24 18-41-38.png» usciva «Schermata del [telefono
  redatto]-38.png»: l'esenzione della data con l'ora (0.51.1) ora accetta minuti e secondi
  separati da trattini o punti, con valori 00-59 (stretta come prima: 18-60 resta telefono).

## [0.51.3] — 2026-09-26

### 🐛 Correzioni

- **archive-mcp: `get_context` e `get_conversation` sulle sessioni Claude Code leggono il
  file di sessione, non la catena `parent_uuid`.** La catena passa per record che l'indexer
  non tiene: sul primario del 24/09 il genitore mancava nel 32% delle righe, e
  `get_context` su un messaggio di Neo restituiva solo il messaggio (misurato il 26/09).
  Ora i vicini e la chat intera vengono dal file in cui l'ingest ha visto la riga
  (`sightings`), il file principale prima dei filoni; la scheda R1 in coda si prende per
  nome del membro (la scheda di un clone finiva in coda alla chat sbagliata), e
  dall'uuid di una scheda si arriva alla sua chat. Nessun re-ingest: vale subito su
  tutti i DB che hanno `sightings`. Doc: ARCHIVE.md (IT/EN).

### 📖 Documentazione

- **`docs/RICERCA-IBRIDA.md` (IT/EN): l'indice del primario è caricato (26/09/2026).**
  «Perimetro attuale» diceva «in costruzione»: l'indice di `recupero-20260924` copre
  tutto il DB (452.311 vettori, registro verificato, `scartati: 0`). «Quanto costa» ha
  la corsa intera misurata (~4,0 vettori/s di media, 31 h) e il peso di ciascuna
  famiglia di righe: i log MCP sono il 7% dei messaggi e il 15% dei vettori, e stanno
  in fondo al DB. «Limiti noti» aggiornati (velocità, etichette `recupero:*` vere).
- **`docs/RICERCA-IBRIDA.md` (IT/EN), «Perimetro attuale» al 25/09/2026.** Diceva che l'indice
  del primario copre maggio–giugno: dal 24/09 il primario è `recupero-20260924`, il cui indice
  si sta costruendo sull'intero DB col costruttore del repo; l'indice del prototipo resta su
  `recupero-20260905`, ora riscontro. La sezione dice entrambe le cose, con la data.

## [0.51.2] — 2026-09-25

### Corretto

- **La tabella `sessioni` tiene tutti i filoni di una sessione.** Misurato il 24/09/2026
  sul primo DB vero caricato con `recupero/`: 1.300 righe per 1.303 schede.
  `recupero/sessioni.tsv` ha una riga per FILE consegnato, e una sessione in collisione ha
  più filoni con lo stesso sessionId (`sessions/<sid>.jsonl`, `sessions/<sid>__f2.jsonl`…).
  La chiave primaria era il solo `sessionId`, quindi l'`INSERT OR REPLACE` ne teneva uno
  senza lasciare lapide. Ora la chiave è `(sessionId, file)`, e una riga con `file` vuoto
  lascia la lapide `recupero-tsv-fuori-contratto`. I DB che hanno già la tabella con la
  chiave vecchia vengono migrati al primo ingest (`_ensure_sessioni_filoni`, accanto a
  `_ensure_v2`/`_ensure_v3`): la tabella viene ricreata e le righe ricopiate tutte in un
  `SAVEPOINT`. È idempotente, e se fallisce la tabella resta com'era. I filoni già
  schiacciati tornano solo **re-ingerendo il bundle**. In archive-mcp `get_session`
  restituisce in `sessione` la riga del filone principale (il file senza `__fN`, o quello
  col N più basso) e la sua scheda. Prima era la riga che l'ingest aveva scritto per
  ultima. `get_stirpe` dà per ogni membro i dati del principale; il `last_ts` con cui si
  sceglie il DB è il più recente fra i filoni. La forma dei campi esistenti non cambia.
  Test: due filoni con lo stesso sid danno due righe; la migrazione di una tabella
  costruita a mano con la chiave vecchia conserva le righe, e se fallisce non lascia
  niente a metà.
- **`documents/` nel bundle non finisce più in `membro-sconosciuto`.** L'`export` dell'app
  di Recupero Sessioni scrive i documenti (non conversazioni) in `documents/`, accanto a
  `MANIFEST.json` e `sessions/`: uno zip di quella cartella viene riconosciuto come bundle,
  e ogni documento lasciava la lapide del membro ignoto. Ora `documents` è in
  `BUNDLE_PREFISSI_INDICIZZATI` e segue la trafila dei `workfiles/`: testo a chunk, sniff
  del contenuto, PDF, immagini via OCR, zip annidati. Il ramo è stato estratto in
  `_iter_documento_bundle`, che le due cartelle condividono, e non è copiato. L'etichetta è
  `document:<prima sottocartella>`, o `document` per i file sciolti (l'app oggi scrive la
  cartella piatta). Le lapidi hanno `source` `bundle-documents`. Il canary dei prefissi è
  aggiornato.

### Aggiunto

- **Il campo `filoni` in `get_session` e in ogni membro di `get_stirpe`**: tutte le righe
  di `sessioni` per quel sessionId, il principale per primo (`[]` se non c'è riga). Una
  sessione con più filoni lo dice anche in `note`. Nel ledger `features.yaml` entrano
  `archive.sessioni-filoni` e `archive.bundle-documents`. `docs/ARCHIVE.md` e la traduzione
  inglese sono aggiornati: bundle, tabelle, schema e migrazione, `get_session`/`get_stirpe`,
  lapidi e limiti noti.

## [0.51.1] — 2026-09-24

### Corretto

- **La redazione in uscita di archive-mcp non guasta più uuid e date.** Misurato il
  24/09/2026 dal vivo, sulle schede di Recupero Sessioni appena caricate: il pattern dei
  telefoni prendeva i gruppi di sole cifre di un uuid (`12345678-1234-4123-8123-…` usciva
  `[telefono redatto]-4123-8123-…`, e l'id non si poteva più riusare nella chiamata dopo) e
  le date con l'ora separata da uno spazio (`2026-09-05 13:10` usciva `[telefono
  redatto]:10`). Ora il pattern si applica FUORI dagli uuid canonici (8-4-4-4-12
  esadecimali, che un telefono non può essere) e lascia intatta una data ISO valida con
  l'ora 00-23. Esenzioni strette come quella del 28/08 sui nomi di bundle: un mese 13, un
  giorno 32, un'ora 24 restano telefono; i telefoni veri spariscono ancora anche accanto a
  un uuid o dopo una data (test nei due versi in `test_redazione.py`). `docs/ARCHIVE.md` e
  la traduzione inglese aggiornati: il difetto esce dai limiti noti.

## [0.51.0] — 2026-09-24

### Aggiunto

- **archive-mcp: i tool `get_session` e `get_stirpe`** (Livello 2 del contratto
  `recupero/` R1). `get_session(sessionId)` accetta l'uuid intero o un prefisso di almeno 8
  caratteri se univoco; se è ambiguo, l'errore elenca i candidati coi loro DB. Restituisce la
  riga di `sessioni`, la scheda, i messaggi della conversazione avvistati in
  `sessions/<sid>…` (per mittente, con primo e ultimo ts), gli archi che la toccano e la
  stirpe. `get_stirpe(sessionId)` restituisce la chiusura sugli archi con `chiusura=1`, coi
  dati dei membri; i nodi senza riga in `sessioni` sono dichiarati, non tolti. Se più DB
  conoscono la sessione risponde quello col `last_ts` più recente, e gli altri vanno in
  `anche_in`. Un DB indicizzato prima del contratto lo dice con un errore parlante («non ha
  la tabella sessioni…», più dove sta comunque la conversazione), mai con uno zero muto. Sola
  lettura, redazione in uscita ereditata dal decoratore, semaforo delle ricerche (#270). Le
  funzioni sono aggiunte in coda a `db.py` e `fts.py`, senza toccare quelle esistenti. I test
  usano un DB prodotto dall'indexer vero del gateway: il contratto fra le due parti è provato
  da un lato all'altro. I due tool, e la lettura di `recupero/` nell'indexer, hanno la loro
  voce nel ledger `features.yaml` (senza, `verify-features` era rosso: 2 fallimenti duri).
- **archive1777 legge `recupero/` nel bundle di Recupero Sessioni (contratto R1).**
  Stirpi, archi e memorie arrivavano sulla VPS solo dentro `inventario-sessioni.json`,
  scartato come «ridondante», e sparivano con lo zip cancellato dopo l'ingest; il
  sessionId non era una colonna. Ora: le schede `recupero/sessioni/*.md` entrano come
  righe `recupero:sessioni` con **`parent_uuid` = l'ultimo messaggio** della sessione (la
  scheda è una foglia del thread: `get_conversation` la trova senza cambiare archive-mcp);
  `recupero/stirpi/*.md` come `recupero:stirpi`; `recupero/memorie/*.md` come **una** riga
  `recupero:memorie` con uuid stabile sul percorso d'origine (una memoria cambiata lascia la
  versione vecchia in `revisions`); i tre `.tsv` riempiono le tabelle nuove `sessioni`,
  `archi` e `memorie` (`CREATE TABLE IF NOT EXISTS`, innocue sui DB esistenti) e non
  diventano testo. Un membro fuori contratto (front-matter assente, `contratto` diverso da
  R1, tipo incoerente, colonna mancante) lascia una lapide che dice cosa gli manca. Dati
  veri: un bundle reale piccolo entra con 3 schede e 1/15/1 righe nelle tabelle, zero
  speaker o voice vuoti. Doc: `docs/ARCHIVE.md`.
  - **La scheda viene dopo l'ultimo messaggio**: `ts` = ultimo della sessione + 1 ms (+1 ms
    per pezzo). `get_conversation` ordina per `(ts, uuid)`, e a ts uguale decideva lo sha1.
    Senza millesimi nella fonte si parte dal secondo dopo: `…00.001Z` ordinerebbe prima di
    `…00Z`.
  - **Il ponte `workfiles/_recupero-1777/` è un alias di `recupero/`**, tabelle comprese: l'app
    lo sceglie quando la sua copia dell'indexer è più vecchia di quella sul server, e senza
    alias quei bundle perdevano le tabelle. Le righe escono identiche (uuid e avvistamenti
    sulla forma canonica `recupero/…`): stesso bundle dalle due radici → stesso DB, misurato
    anche sul bundle reale.
  - **Una scheda (o memoria) riscritta con meno pezzi toglie quelli in più** da `messages`,
    FTS e avvistamenti; la loro ultima versione resta in `revisions`.
- **`MANIFEST.json` del bundle nella scheda `meta`.** `generated`, `previsione_ingest` e
  `recupero` vanno in `meta` (`bundle_generated`, `bundle_previsione_ingest`,
  `bundle_recupero`): il metro che l'app scrive per collaudare l'ingest non si perde più.
  Il membro non diventa testo e lascia la lapide `manifest-in-meta`; un manifest
  illeggibile lascia `manifest-illeggibile`.
- **`write_rows` accetta `ts_source` come decima colonna facoltativa.** Il valore
  `data-export` era nello schema dal 20/07 e nessun codice poteva scriverlo; senza la
  colonna il regime resta `messaggio` come prima, un valore fuori elenco ferma l'ingest.
- **Il costruttore dell'indice della ricerca ibrida entra nel repo**
  (`services/archive-mcp/tools/costruisci_indice.py`, #281). Fino a qui il server leggeva
  `<db>.vec.db` ma nessun codice del repo lo scriveva: c'era uno script del POC, fuori,
  con il DB sorgente scritto nel codice, il perimetro per sola finestra di ts (le righe
  senza ts non entravano mai, in silenzio) e `indice_meta` aggiunta a mano. Ora:
  - **perimetro dichiarato e parametrico**: finestra di ts, etichette `project` (anche
    per prefisso, `recupero:*`) o tutto; se la finestra lascerebbe fuori righe senza ts
    il costruttore si ferma, dice quante sono e chiede `--senza-ts includi|escludi`;
  - **`indice_meta` scritta dal costruttore**: perimetro (leggibile e JSON), modello e
    impronta del file, conteggi, data, versione del costruttore, esito dell'ultimo
    passaggio;
  - **incrementale sicuro rispetto al rowid**: un registro `indice_righe` (rowid, uuid,
    impronta del testo, vettori) accanto alla tabella vec0 fa vedere cosa un re-ingest
    ha cambiato — rowid spariti, rowid riusati da un altro messaggio, testi cambiati,
    righe uscite dal perimetro — e lo dice coi numeri. Prima di pubblicare, registro e
    tabella devono quadrare: nessun vettore orfano servito in silenzio;
  - `--controlla` confronta indice e DB senza scrivere (esce 1 se non sono in pari);
    il lavoro passa da un `.parziale` riprendibile e rinominato solo a fine lavoro.
  Il metro è quello del server, importato e non ricopiato: `semantica.apri_modello` e
  `semantica.codifica` servono ora sia `embed_query` sia il costruttore (vettori della
  query identici byte per byte a prima), il prefisso `passage: ` sta accanto a `query: `.
  Misurato contro l'indice del POC (60 messaggi, 127 pezzi): coseno 1.000000. Un indice
  del POC, senza registro, va ricostruito una volta (`--ricostruisci`). Il costruttore gira
  sul PC nell'ambiente del lock di archive-mcp: nessuna dipendenza nuova, immagine invariata.
- **`docs/en/RICERCA-IBRIDA.md`**: la ricerca ibrida in inglese, traduzione completa e
  registrata in `docs/en/MANIFEST.json` (la CI la tiene fresca). La pagina italiana ora
  racconta tutto il giro: costruttore, perimetro, `indice_meta`, incrementale,
  `--controlla`/`--ricostruisci`, la verifica nel server, i costi misurati e cosa fare
  sulla VPS la prima volta (~17 h di `--ricostruisci` per maggio–giugno). I due README
  la elencano e dicono che archive-mcp fa anche ricerca per senso.

### 📖 Documentazione

- **`docs/ARCHIVE.md` riscritto sul bundle e sulle sessioni, e tradotto per intero in
  inglese (`docs/en/ARCHIVE.md`, registrato in `docs/en/MANIFEST.json`, quindi sorvegliato
  dal test delle traduzioni fresche).** Il documento ora copre:
  - il bundle di Recupero Sessioni membro per membro: che cosa diventa ogni cartella, con
    quale etichetta, e chi lascia un avvistamento;
  - il contratto `recupero/` R1: front-matter con un esempio, i `.tsv`, le versioni, e il
    ponte `workfiles/_recupero-1777/` come alias;
  - come le schede diventano righe: uuid, ts a +1 ms, `parent_uuid`, `ts_source`,
    speaker/voice, pezzi vecchi tolti;
  - le tabelle `sessioni`/`archi`/`memorie` colonna per colonna, il manifest in `meta`, e la
    tabella di tutte le lapidi coi loro motivi;
  - i **15** tool (all'elenco mancavano `search_ibrida` e `check_integrity`);
  - `get_session` e `get_stirpe` in dettaglio: parametri, risposta con un esempio, prefisso di
    8 caratteri, `anche_in`, errori sui DB nati prima del contratto R1;
  - come si interrogano sessioni e stirpi, anche via SQL;
  - lo schema completo del DB, con `revisions`, `sightings`, `ts_source` e speaker/voice;
  - una sezione **Limiti noti**: le tabelle non dimenticano, `meta` descrive solo l'ultimo
    bundle, la redazione in uscita guasta gli uuid con gruppi di sole cifre (difetto
    preesistente, dichiarato), le righe vecchie del ponte, `memorie` senza tool, `last_ts`
    rispetto all'ultimo messaggio.

  La sezione privacy diceva «non c'è mascheramento in output». Era vero quando è stata
  scritta, ma dal 02/08/2026 la redazione di email, telefoni e anagrafica esiste: ora il
  documento la descrive con quello che copre e quello che non copre.
- **README (IT/EN), `docs/ARCHITECTURE.md` (IT/EN), `docs/en/INSTALL.md`,
  `installer/README.md` allineati:**
  - la riga di archive-mcp dice cosa fa oggi, e che espone 15 tool;
  - il README inglese rimanda alla traduzione inglese di ARCHIVE;
  - ARCHITECTURE descrive il volume `archive-data` (tabelle del bundle, montato in sola
    lettura da archive-mcp) e il contratto `archive-mcp → gateway /internal/archive/*`,
    che mancava;
  - l'installer diceva «`archive` espone 2 tool» e «`nb1777` ne espone 35»: ora 15 e 38,
    contati sui `@mcp.tool()`.

### Modificato

- **La lapide di `inventario-sessioni.json` dice se i suoi dati sono entrati.** Era
  «ridondante» senza condizioni, ed era falso. Ora `non-indicizzato-ridondante` solo se il
  bundle ha `recupero/` (o il ponte); `non-indicizzato-senza-recupero` altrimenti, col
  perché e la cura. `BUNDLE_FILE_RIDONDANTI` perde `MANIFEST.json` (ora `BUNDLE_FILE_IN_META`) e
  `BUNDLE_PREFISSI_INDICIZZATI` guadagna `recupero`: chi ne tiene una copia (il test
  speculare dell'app) va allineato.
- **`voice` delle schede di recupero: `unknown` con la bandiera `scheda_recupero`.** Una
  scheda cita parola per parola le ultime frasi dell'utente; con heading, elenco numerato e
  grassetti la regola dei prompt-template la marcava `pasted_ai` (controprovato nel test).

### Corretto

- **`search_ibrida` non restituisce più il messaggio sbagliato dopo un re-ingest.**
  L'indice lavora sul rowid e l'indexer fa `INSERT OR REPLACE` sull'uuid: un rowid
  dell'indice poteva non esistere più (il risultato spariva in silenzio) o essere stato
  riusato da un altro messaggio (restituito per il senso di un altro, come fosse giusto).
  Se l'indice ha il registro del costruttore, ogni risultato vettoriale si confronta ora
  con l'uuid registrato e chi non combacia si scarta. La risposta lo dichiara in un campo
  in più, `indici[].verifica` (`registro`, `candidati`, `scartati`, `rowid_assenti`,
  `uuid_diversi`, `stato` con la cura); i campi esistenti non cambiano forma. Un indice
  senza registro (quello del POC) si comporta come prima ma lo dice, e conta i rowid
  spariti che prima si scartavano senza dirlo.

## [0.50.0] — 2026-09-20

<!-- Sezione senza numero DI PROPOSITO: il numero di versione lo decide chi
     rilascia, insieme al bump di VERSION, ed è un commit suo (vedi 57a4c68 per
     la 0.48.1). Scrivere qui «0.49.0» sarebbe dichiarare una versione che non
     esiste ancora: un'affermazione vera solo se qualcun altro la ratifica. -->

### Modificato

- **`/admin/audit` — filtro per tipo di evento, rumore nascosto e dichiarato.** Misurato
  il 20/09/2026: 198 dei 200 eventi mostrati erano `proxy_request` (uno per chiamata MCP);
  login, `proxy_auth_fail`, `proxy_secret_mismatch` sparivano nel rumore. Ora si leggono
  gli ultimi 1000 eventi, `proxy_request` è nascosto di default con il conto e il link per
  mostrarlo, e ogni tipo ha la sua chip `?tipo=…` col conto. La selezione sta in
  `admin_core.filtra_audit` (stdlib-only, testata).
- **`/admin/update` — il changelog reso, e tagliato a fine paragrafo.** L'estratto arrivava
  come markdown grezzo in un `<pre>` e finiva a metà frase («…solo in parte / con»): il
  writer (host e gateway) tronca a N caratteri. Ora il cap è 1600, il lettore torna
  all'ultimo confine di paragrafo (`taglia_a_paragrafo`), dichiara «estratto» col link
  alla release, e rende titoli/liste/grassetto/codice/link https con `md_minimo` — tutto
  passa da `html.escape` prima dei tag, `javascript:` non diventa link (testato).
- **`/admin/setup` — la sonda dall'esterno arriva al pannello.** Il commento in
  `onboarding.py` lo chiamava «il passo successivo, dichiarato e NON fatto»: il dato vero
  (`funnel_ok`, che esce su Internet e rientra, ogni giorno dentro `vps1777 check`) non
  arrivava alla riga «URL Funnel configurato — non verificato da qui». Ora `check` scrive
  `onboarding/raggiungibilita.json` (telemetria H55: non può far cadere il check) e la
  pagina dice **di chi** è la misura e **di quando**: verde con l'età della sonda, rosso
  «NON risponde da Internet» col dettaglio, giallo «stantia» oltre `CHECK_STALE_H` (30h, la
  soglia del timer). Senza il file la riga resta quella onesta di prima. Il gateway resta
  senza uscita su Internet (H50). Test: i due lati del canale nominano lo stesso file.

### Corretto

- **P1 · `/admin/archive` «impallata», e con lei tutto il gateway.** La scheda di
  ogni DB (`db_info`: `count(*)`, `count(DISTINCT project)`, `GROUP BY project`) girava
  dentro l'handler `async`, nel loop, per tutti i DB a ogni apertura della pagina — e
  per la Mini App (`/app/api/archive/dbs`). Misurato il 20/09/2026 sulla VPS (23 DB,
  11,5 GB di SQLite, 4 GB di RAM): 17-38 s per ogni DB di recupero, **152 s il listato
  intero**. Nel log: i `/health` spariscono per 2-4 minuti e vengono serviti tutti insieme
  nell'istante in cui esce il `GET /admin/archive 200`; il container risulta
  `unhealthy`; ogni altra richiesta (MCP compresi) aspetta. Due cure, entrambe misurabili:
  la scheda si calcola **una volta per (dimensione, mtime) del file** (`_DB_INFO_CACHE`:
  re-index, upload e `set_description` scrivono il file e la invalidano da sé; niente
  TTL, che mentirebbe in entrambi i versi) e il listato gira in **`asyncio.to_thread`**,
  così il primo giro freddo costa ancora minuti ma **a quella richiesta sola**. Unica
  fonte per admin e Mini App: `archive_indexer.list_db_infos`. Test: cache che non
  rifà le query finché il file non cambia (sqlite «vietato» dal monkeypatch), copia
  che non sporca la cache, `cache=False`, invalidazione su mtime.
- **Il sidecar `*.vec.db` compariva come un archivio** — 0 messaggi, «non dichiarato»,
  col bottone *Elimina* accanto. È l'indice vettoriale a fianco di un DB, non un DB:
  `list_db_infos` lo salta (e dimentica dalla cache le schede dei DB cancellati).

- **`test_audit::test_OGNI_chiave_usata_nel_repo_e_dichiarata` rosso in locale, verde in
  CI.** Il test percorre il repo con `rglob("*.py")` ed entrava in
  `services/archive-mcp/.venv`, dove `filelock/_windows.py` chiama una funzione che si
  chiama `audit` con 4 argomenti non-dict → «4 chiamate ad audit() con un dict non
  letterale». In CI la `.venv` non esiste (`uvx`). Ora salta `.venv`, `site-packages`,
  `__pycache__`.

## [0.49.0] — 2026-09-16

### Corretto

- **P0 · Il restore diceva il falso** (PR #297). `tools/restore.sh` aveva tre `cp` con
  `2>/dev/null || true` — ogni fallimento silenziato **e** forzato a successo — seguiti
  da un `ok "Config ripristinata"` **incondizionato**: bastava che la cartella `config/`
  esistesse nel backup, *anche vuota*, perché il restore annunciasse di aver ripristinato.
  Su un restore quel messaggio è l'unica cosa che una persona guarda prima di ripartire.
  Il modo giusto era già dieci righe sotto, nel blocco `secrets`, che concatena con `&&`
  e quindi non può mentire. Ora si conta ciò che è arrivato davvero e lo si dice.
  Banco a quattro casi sul codice vero: completa → «3 elementi»; **vuota → «NON
  ripristinata»**; assente → lo dice; destinazione non scrivibile → «solo in parte»
  con i nomi dei file non copiati.
- **P0 · Il backup dichiarato e mai armato** (PR #297). La feature `backup` è **accesa
  di default** su tutte e tre le vie (`FEATURES` vale `backup,autoupdate` a chiave
  assente), ma il backup cifra con `age` e senza un recipient in
  `tools/age-recipients.txt` non cifra niente. Misurato: `deploy.sh` e `installer/engine.py`
  lo armano, **`setup.sh` zero volte** — chi installava di lì finiva con `backup=ON` e
  nessuna chiave, cioè con la protezione più importante *dichiarata e assente*.
  `setup.sh` ora lo verifica e, se manca, **lo dice** con le istruzioni per armarlo.
  Non genera la chiave al posto dell'operatore: la privata deve stare sul suo PC.

### Aggiunto

- **I sub-agenti del bundle entrano nell'archivio.** Il bundle di Recupero Sessioni 1777
  dal 16/09 consegna anche `subagents/<sid>/agent-*.jsonl` — i transcript dei sub-agenti
  (tool Agent), che portano lo **stesso** `sessionId` della sessione madre. L'indexer
  conosceva quattro cartelle e metteva tutto il resto in una lapide «ridondante»: 662
  transcript (356 MB) uscivano dichiarati nel MANIFEST e non entravano mai. Ora si
  indicizzano come conversazioni (stesso estrattore delle sessioni: uuid nativi, il
  mandato marcato `mandato`), con etichetta `subagent:<cwd>` — così una ricerca sul
  progetto della madre non pesca l'output degli agenti — e l'avvistamento col path (sid
  della madre + hash dell'agente) è il legame madre→agente in `sightings`. Nessuna
  collisione con la madre: gli uuid sono per messaggio, non per sessione (misurato su
  una coppia reale: 39.701 contro 101, intersezione 0), e il titolo di un agente si
  aggancia al file, non al sid. Un membro che nessun ramo conosce lascia ora la lapide
  `membro-sconosciuto` (non più «ridondante»: era un verdetto sbagliato), e un canary
  fissa l'insieme dei prefissi che l'indexer accetta (`BUNDLE_PREFISSI_INDICIZZATI`),
  perché il bundle lo produce un'altra app e la prossima cartella nuova si deve vedere.
- **Il ruolo di un archivio è un CAMPO, non una frase** (#278, cura A). Con 22 DB
  caricati la prima domanda di ogni ricerca è «quale archivio», e fino a oggi la
  risposta viveva solo dentro la `description`: prosa italiana con dentro
  «★ PRIMARIO del versante claude.ai» e «⚠️ SUPERATO COME PRIMARIO — usare
  quello». Un umano la legge; un client che deve *scegliere* no. *È la stessa
  classe del «Chiude #N» in italiano che non chiude una issue: una regola scritta
  per un lettore che non sa leggerla riesce a metà, e in silenzio.*
  - Nuovo campo `ruolo` nella scheda di ogni DB — `describe_databases`,
    `list_databases(schede=true)`, colonna sua nella pagina admin — a
    **vocabolario chiuso**: `primario` (la fonte corrente di quel versante) ·
    `fotografia` (versione più vecchia, tenuta per la storia) · `riscontro` (si
    interroga per verificare, non per trovare) · `riservato` (materiale
    personale: una dichiarazione, **non** un lucchetto). I quattro valori sono
    ricavati dai DB veri in essere, non da una tassonomia scritta a tavolino.
  - Nuovo tool MCP **`set_ruolo(db_name, ruolo)`**, che passa dal gateway come
    `set_description` (rotta `/internal/archive/ruolo`, stessa guardia). Prima
    di questa PR promuovere un primario voleva dire riscrivere a mano due
    `description` in italiano, e chi non le leggeva entrambe instradava sul DB
    sbagliato senza accorgersene.
  - **Il default è `non dichiarato`, ed è una scelta.** Le due scorciatoie erano
    `""` — che sparisce da un rendering e si legge come «trascurabile» — e
    dedurlo dal nome, cioè spacciare un'ipotesi per un dato: esattamente il
    difetto che la issue denuncia, riscritto in codice. `non dichiarato` non
    appartiene al vocabolario, quindi nessun filtro `ruolo in RUOLI` può
    scambiare l'assenza di dichiarazione per una dichiarazione. Passare `""` a
    `set_ruolo` **ritira** la dichiarazione: un ruolo sbagliato dev'essere
    disfacibile senza inventare un quinto valore.
  - **Additivo per costruzione, e va detto perché è la cosa che si assume da
    sé**: nessun tool cambia comportamento. `search`/`count` senza `db_name`
    toccano tutti i DB come prima, `riservato` compreso — far pescare il default
    dai soli primari è un cambio di *contratto* (cambierebbe il significato di
    uno zero: «0 sui primari» ≠ «0 ovunque») e resta nella #278 come cura B.
    Chi non legge `ruolo` funziona come prima.
  - La guardia di `/internal/archive/*` (IP interno → segreto dedicato
    constant-time, ogni rifiuto 404 e mai 403) è stata **estratta** invece che
    copiata nella rotta nuova, e il test la pretende come proprietà di classe:
    *due copie di un controllo di sicurezza divergono, e a divergere è quella che
    nessuno rilegge.* Il vocabolario è invece per forza duplicato — i due servizi
    hanno contesti di build separati e non possono importarsi — quindi un test
    legge entrambi i file e li confronta.
  - **Il campo chiuso non ha bisogno della D17**: `description` è testo libero
    che arriva nel contesto di un LLM con l'autorevolezza di un metadato di
    sistema, e per quello ha cap di lunghezza e filtro dei caratteri di
    controllo; qui non c'è un posto dove infilare un'istruzione. Cap e filtro
    non ci sono di proposito: metterli suggerirebbe che il campo sia libero.

- **Asse «backup armato» in `security/confronta-installer.py`** (PR #297): se una delle
  tre vie d'installazione smette di nominare il recipient age, la CI cade. Curata nello
  stesso giro anche l'autoprova, il cui primo caso («copia fedele → atteso 0») non
  misurava il presidio ma la *salute del repo*: appena l'asse nuovo ha trovato una
  divergenza vera, il banco ha iniziato a fallire pur funzionando, rendendo
  indistinguibile «presidio rotto» da «repo con un difetto». Ora l'atteso è *lo stesso
  verdetto del repo vero*.
- **Collaudo da fuori**: il presidio dentro il repo e la pagina della prova locale (#294).
- **Documentazione** delle tre trappole del percorso manuale, trovate dal collaudo da
  fuori (#292).

## [0.48.1] — 2026-09-07

### Corretto
- **`search_ibrida`: la query naturale non finisce cruda in FTS5** (#281).
  Trovato al PRIMO collaudo dal vivo di 0.48.0: FTS5 fa AND implicito fra tutti
  i termini, quindi «la dashboard dove i file erano pianeti nello spazio»
  chiedeva i documenti che contengono *anche* «la», «dove», «i», «erano» — cioè
  solo testi lunghissimi dove quelle parole capitano tutte insieme. Il risultato
  non era zero (uno zero si nota): erano quattro risultati **plausibili e
  inutili**, che la fusione promuoveva sopra i veri. *Il rumore che passa il
  controllo è più dannoso del silenzio.* Ora la frase diventa un'espressione con
  i soli termini che portano segnale, uniti con OR; sotto due termini utili il
  ramo full-text tace invece di inventarsi una query. Una `query_fts` esplicita
  continua a vincere su tutto.

## [0.48.0] — 2026-09-07

### Aggiunto
- **`search_ibrida`: l'archivio cerca per SENSO, non solo per lessico** (#281).
  `search` (FTS5) risponde bene a chi sa come si chiama ciò che cerca; il caso
  d'uso che ha fatto nascere l'archivio è l'opposto — *ricordo il senso e non la
  parola*. Il tool nuovo fonde FTS5 e ricerca vettoriale con RRF pesata.
  **Misurato** sul banco del POC (9 bersagli fissati prima di misurare): FTS5
  5/9, vettori 4/9, **ibrido 6/9**. Sulle query esatte non batte `search`: è
  tarato per non peggiorarle. Il contratto di `search` non cambia.
  - **ONNX invece di torch**: stesso modello (multilingual-e5-small), vettori
    IDENTICI (cosine 1.000000 contro sentence-transformers, misurato) con ~35 MB
    di dipendenze invece di ~1 GB — su una VPS da 3 GB con sei container non è
    estetica. L'int8 (113 MB invece di 449) è stato misurato e **scartato**:
    cosine 0.985-0.990, cioè vettori diversi da quelli dell'indice.
  - **L'indice è un artefatto di volume**, file separato `<db>.vec.db` accanto
    al suo DB: il DB dell'archivio non si tocca, i backup non si gonfiano,
    l'indice si rigenera senza rifare il DB. Indicizzare il corpus costa ~60 h
    di CPU e si fa fuori dalla VPS; nel container gira solo la query.
  - **Degradazione dichiarata**: senza modello o senza indice il tool non ricade
    in silenzio su FTS5 — solleva un errore che dice cosa manca e come
    rimediare, e ogni risposta porta il PERIMETRO dell'indice (un indice
    parziale che tace produce zeri che sembrano assenze).
  - Doc: `docs/RICERCA-IBRIDA.md`. Ledger: `archive.search_ibrida`.

### Corretto
- **Lo scan dei DB ignora i `.vec.db`**: sono indici, non archivi. Senza il
  filtro sarebbero comparsi come DB fantasma in `list_databases`, con un warning
  di schema a ogni ricerca su tutti i DB. Trovato caricando il primo indice sul
  volume, prima del merge — *il nome finisce in `.db`, il ruolo no.*

## [0.47.2] — 2026-09-06

### Corretto
- **Tre doc sotto lo stesso project: due sparivano nella dedup** (#285 ter):
  la key dell'uuid dei chunk testuali era il solo project — `sha1(project,
  indice)` identico fra file DIVERSI — e dal secondo file in poi ogni chunk
  risultava «duplicato» a zero scritture (misurato: doc2 e doc3 dello standard
  ingest-video, 5/5 chunk mangiati). La key ora include il nome file; il
  re-index dello stesso file resta idempotente. Test nei due versi.

## [0.47.1] — 2026-09-06

### Corretto
- **Il testo entrava nel gateway con `docker cp`, che il gateway stesso vieta**
  (#285 bis): il rootfs del gateway è read-only per hardening, e `docker cp`
  rifiuta con «container rootfs is marked read-only» — il percorso diretto
  della 0.47.0 moriva quindi al primo passo (misurato al primo ingest reale,
  3/3), e anche il ramo NotebookLM sarebbe morto a valle nello stesso punto.
  Ora il testo viaggia su stdin (`exec … sh -c 'cat > …'`): scrive il processo
  interno sulla tmpfs di /tmp, che è scrivibile. Il test comportamentale ora
  PRETENDE il non-uso di cp verso il gateway, collaudato nei due versi.

## [0.47.0] — 2026-09-06

### Aggiunto
- **`archive-ingest` ora porta il testo diretto all'indexer, senza NotebookLM**
  (#285): il comando era nato per scansioni e PDF-immagine e faceva passare
  TUTTO dal giro di trascrizione nlm — anche un markdown già testuale, con ore
  di attesa e un punto di rottura in più per contenuto già indicizzabile.
  Misurato il 06/09 sul primo collaudo dello standard ingest-video: 3 file md
  su 3 morti in «Could not add file source» dopo ~5 ore di giro a vuoto. Ora
  i file di testo (md/txt, autodetect) vengono spezzati e scritti nel DB con
  l'indexer, speaker/voice popolati come da contratto; il giro nlm resta per
  ciò che davvero va trascritto.

### Corretto
- **L'errore del canale nlm ora parla**: quando la trascrizione fallisce,
  l'errore riporta il notebook usato e la risposta di nlm, non il solo
  «Could not add file source» — era esattamente la classe di errore muto che
  questo repo dichiara di combattere, in casa propria.

## [0.46.1] — 2026-09-05

### Corretto
- **`studio_download` moriva in «Download failed» senza diagnosi**: il volume
  `nlm-artifacts` era nato `root:root` (la dir è stata aggiunta al Dockerfile
  il 24/08 senza `chown`, e il named volume ne ha copiato l'ownership) mentre
  il processo gira da `app` — ogni download falliva nel messaggio generico di
  nlm. Misurato in produzione il 05/09 col caso vivo (audio da 28 MB: KO via
  MCP, OK via CLI su `/tmp`); dentro il container il chown è impossibile anche
  da root (`cap_drop: ALL` toglie CAP_CHOWN), quindi l'heal in esercizio è un
  `chown 1000:1000` dal host sul mountpoint del volume — eseguito, e da lì il
  caso vivo passa (stesso file, byte identici al download CLI). Qui la cura
  preventiva: il Dockerfile crea la dir con l'owner giusto e `artifacts_dir()`
  fallisce PARLANDO (cosa non va + come si cura) invece di lasciare a nlm un
  errore muto. Due test nuovi, uno per verso (suite nb1777: 100).

## [0.46.0] — 2026-09-05

**Il collaudo da-utente: quattro agenti hanno usato il sistema come utenti, non
come sviluppatori — e hanno trovato quello che gli sviluppatori non vedono.**
Otto rilievi aperti come issue (#268-#275), sette curati qui; la fonte è nuova
e ha guadagnato il suo posto nell'enumerazione del registro (settima fonte).

### Corretto
- **La derivazione di `speaker` girava solo nella migrazione** (`H71`, #271):
  un DB nato già v3 non migra mai, quindi le righe nuove restavano con
  `speaker=''` e il filtro rispondeva 0 SENZA errore (misurato in produzione:
  6.606+6.630 righe mute su claude-ai-290826, mentre il DB migrato dalla v2 era
  popolato al 100%). Ora `popola_speaker` gira dopo il write, accanto a
  `popola_voice`; test controprovato mordace (rosso senza la chiamata). Il
  rollout include la derivazione una-tantum sui DB fermi in produzione.
- **`get_context`/`get_conversation` con `max_chars`** (#268): sui messaggi-hub
  giganti il payload pieno uccideva la connessione MCP proprio dove il contesto
  serve di più (2/2 cadute misurate). Il troncamento è per-riga e dichiarato
  nel testo stesso.
- **`archive_stats` memoizzata per snapshot** (#269): stesso patto di
  `describe_databases` (74,6s a freddo, misurati il 28/08) — la scansione si
  paga una volta per versione del file, e il costo è dichiarato in docstring.
- **La terza ricerca concorrente aspetta invece di morire** (#270): semaforo a
  2 sul livello dati (un batch da 4 `search` affossava le richieste in coda),
  limite dichiarato nelle docstring.
- **Dedup cross-DB per uuid con `anche_in`** (#272): lo stesso messaggio nei DB
  di riscontro v1/v2 consumava metà del limit in fotocopie; ora arriva una
  volta e dice dove altro vive. Nessuna informazione buttata.
- **`list_databases(schede=true)`** (#274): la scelta del DB è il primo bivio
  di ogni ricerca e si faceva alla cieca fra 17 sigle — ora ogni voce può
  portare la sua carta d'identità (righe, intervallo, descrizione), memoizzata.
- **`notebook_query` in proiezione compatta e col non-citato dichiarato**
  (#275, nb1777): le `references` portano anteprime (il testo integrale con
  `verbose=true` — stesso patto del fix #42 sugli studio, dopo una risposta da
  78k char); i paragrafi dell'answer SENZA marcatori `[n]` vengono contati e
  anteprimati in `senza_citazioni` con una `nota` esplicita — generazione del
  modello, non lettura delle fonti. Non si amputa niente: si dichiara.

### Rimandato con motivazione
- **#273** (le fixture di test inquinano `sort=newest`) resta aperta: marcare
  il contenuto-codice richiede euristiche da tarare con un golden-set — è
  territorio della Fase 2 del voice-tagging, non un fix da infilare in coda.

## [0.45.0] — 2026-09-03

**Il vaglio corso1777: un corso di studio ha auditato vps1777, e aveva ragione
quattro volte.** Neo ha costruito con un'altra sessione un corso tecnico
(MCP, OAuth/PKCE, Docker, Python) che usa vps1777 come progetto reale di
riferimento; dentro c'erano critiche puntuali all'architettura, su una
fotografia di main al 14/08. Rivagliate una per una sul repo di oggi: alcune
erano già state curate nel frattempo (images.lock, rotazione refresh, lock SDK
— vere alla nascita, non più oggi), una non si applicava (il gateway instrada
per path, non aggrega tool), e quattro erano ancora vere. Questa release le
chiude, più una scoperta fatta verificandole.

### 🔧 Corretto

- **Healthcheck semantici su archive-mcp e nb1777-mcp**: `GET /health` che
  prova il mestiere (registry dei DB / volume dati, mai NotebookLM), al posto
  del TCP-connect che dichiarava sano un processo con la porta aperta e l'app
  rotta — e su quel verde si appoggia il health-gate dell'updater. Il payload
  espone `mcp_sdk` e `mcp_protocol_max`: «quale revisione MCP parli?» ora ha
  una risposta osservabile, non dedotta dal lockfile.
- **Il bearer si ferma al gateway**: `Authorization` non attraversa più il
  proxy verso i backend (token passthrough: nessun backend lo legge, ma lo
  riceveva). Scoperta collaterale del vaglio, non presente nel corso.
- **L'audit `proxy_request` dice CHI e CON QUALE AGENTE**: `sub` e `client_id`
  sulla riga della chiamata proxata (prima solo all'emissione del token).
  Nota di classe del dato in SECURITY.md.
- **tmpfs con `noexec,nosuid,size=64m`**: un rootfs read-only con una tmpfs
  eseguibile è un caveau blindato con la cassaforte aperta. Misurato prima:
  nessun servizio esegue da /tmp.
- **Il log di avvio di nb1777-mcp dice il bind VERO**: stampava
  `settings.nb1777_host` (default 0.0.0.0) mentre il server bindava l'env
  `NB1777_HOST` (default 127.0.0.1) — due default per lo stesso fatto, e il log
  mentiva. Trovato al banco del /health.

### 📖 Dichiarato

- **Audience restriction (RFC 8707): non implementata, per scelta** — la
  critique del corso stesso la giudica difendibile nell'assetto attuale
  (single-owner, rete internal, container blindati) «purché dichiarata». Ora lo
  è: SECURITY.md §Postilla, con le due condizioni che riaprono la voce e la
  contromisura a gradi. Rinominata la voce storica «Audience del proxy
  verificata» (v0.25.0), che prometteva più di ciò che il codice fa: è un
  legame al proprietario (`sub`), non un confronto d'audience.

## [0.44.6] — 2026-09-03

**Il primo giro del rebuild mensile, e la cura che rende inutile il prossimo.**
Il 03/09 il workflow `rebuild-mensile` ha fatto il suo primo giro reale e ha
aperto la issue #263: 6 CVE di `pip` con fix disponibile, su tutte e 5 le
immagini. Verificando la cura è emerso che un rebuild nudo NON le avrebbe
assorbite: anche l'ultima `python:3.12-slim` (build 01/09) porta ancora
pip 25.0.1 — la issue sarebbe rispuntata identica ogni mese.

### 🔧 Corretto

- **`pip` rimosso dalle immagini runtime dei 5 servizi.** Era peso morto: le
  dipendenze le installa `uv` nel builder (`/opt/venv`), a runtime nessuno lo
  invoca (verificato su script, compose e healthcheck) e il venv non lo
  contiene. Un tool inutilizzato che accumula CVE non si aggiorna: si rimuove —
  chiude le 6 CVE della issue #263 e l'intera classe per i mesi a venire.
  Provato su build locale con controllo: immagine curata senza `pip`,
  `import app` verde, immagine base non modificata col `pip` vulnerabile.
- La release stessa è il **rebuild**: tutte le immagini ripartono da basi
  fresche e assorbono gli aggiornamenti Debian nel frattempo pubblicati.

## [0.44.5] — 2026-09-01

**Release tecnica: è la 0.44.4, pubblicata davvero.** La v0.44.4 non è mai
uscita: il guard di release.yml («niente release da un commit con CI rossa»)
l'ha fermata — la CI era rossa perché l'evidenza del rilievo H44 nel registro
cercava una frase italiana in un README diventato inglese, e chi rilasciava
(una sessione Claude) aveva mergiato leggendo la CI e mergiando **nella stessa
invocazione**, senza guardare il verdetto. Il tag v0.44.4 resta orfano (i tag
sono immutabili); qui dentro: tutto il contenuto della 0.44.4 + l'evidenza H44
ripuntata sulle due lingue. Il guard ha fatto esattamente il suo mestiere.

## [0.44.4] — 2026-09-01

**Il repo parla al mondo in inglese, senza smettere di pensare in italiano.**

### ✨ Nuovo

- **README.md in inglese** come pagina d'ingresso (l'italiano resta integrale in
  `README.it.md`), con la sezione nuova «Engineering culture» — presente in
  entrambe le lingue — e una **Language policy** dichiarata: la doc profonda è
  italiana per scelta, l'inglese copre le superfici che contano. CONTRIBUTING in
  inglese (`CONTRIBUTING.it.md` per l'originale), sommario inglese + policy di
  disclosure in testa a `SECURITY.md`.
- **`docs/en/`**: ARCHITECTURE, INSTALL, UPDATE, BACKUP-RESTORE, CLI,
  MEMORIA-1777 tradotte integralmente (parità di sezioni verificata).
- **Il presidio delle traduzioni** (`docs/en/MANIFEST.json` +
  `test_traduzioni_fresche.py`): ogni pagina inglese registra lo sha256 del suo
  sorgente italiano; se l'originale si muove dopo la traduzione la CI è rossa,
  con l'elenco e la cura (`tools/aggiorna-traduzioni.py`). Una doc bilingue
  muore per divergenza silenziosa: qui il silenzio non esiste.
- Nota: questa release ricostruisce le immagini e porta in produzione anche i
  bump dependabot #257 (action-gh-release) e #258 (pydantic).

## [0.44.3] — 2026-09-01

### 🛡️ Sicurezza

- **`cryptography` 49.0.0 → 50.0.1** nel lock di nb1777-mcp: chiude
  CVE-2026-69247 (HIGH) — l'unico alert rimasto in pagina Security dopo la
  0.44.2 (gateway e archive-mcp erano già a 50.x per conto loro: la stessa
  dipendenza, tre lock, tre età).
- ~~Dependabot impara le dipendenze Python~~ **RETTIFICA (01/09, stesso
  giorno)**: le sorvegliava GIÀ dalla #95 — il blocco `uv` esisteva in fondo al
  file, con un'esclusione che il mio duplicato non aveva (il pin intenzionale
  `notebooklm-mcp-cli==0.7.7`, formato auth cablato in 4 punti). Il duplicato
  faceva rifiutare l'intero dependabot.yml («overlapping directories»): rimosso,
  e ora un test impone l'unicità dei blocchi PRIMA del merge — GitHub lo dice
  solo dopo. Resta vero il bump di `cryptography` (transitiva: dependabot non
  la toccava comunque).

## [0.44.2] — 2026-09-01

**La pagina Security dice ciò su cui puoi agire, e le immagini si rinfrescano da sole.**

### 🛡️ Sicurezza

- **Trivy con `ignore-unfixed`** (+ `limit-severities-for-sarif`, che prima
  mancava: il filtro `severity` NON si applicava al SARIF, ed è così che 1.400
  alert — quasi tutti CVE Debian senza fix, low e note compresi — finivano in
  pagina). Ora in Security compare solo l'azionabile. E la matrice scandisce
  **tutte e 5** le immagini: `ocr` era fuori lista dalla 0.43.10 (l'insieme
  enumerato a mano, di nuovo — ora il commento in testa alla matrice lo dice).
- **`rebuild-mensile.yml`**: il 3 del mese riconta le CVE con fix sulle immagini
  pubblicate; se ce ne sono, tagga la patch successiva → release firmata con
  pacchetti Debian freschi → il check della VPS avvisa l'owner (il deploy resta
  suo). Senza secret `RELEASE_PAT` non tagga (anti-ricorsione GitHub) e apre
  una issue con l'elenco: fallback dichiarato.
- **Questa release è il primo rebuild**: assorbe le CVE con fix note al 01/09
  (openssl CVE-2026-14456 e minori, pip ×3).

## [0.44.1] — 2026-08-31

**La documentazione per chi arriva ora — e un test che non la lascia invecchiare.**

### ✨ Nuovo

- **`docs/CLI.md`**: tutti i comandi di `vps1777` con descrizione ed esempi, e
  **`docs/GLOSSARIO.md`**: le parole del prodotto (container, release, tool MCP,
  canonico…) in due righe l'una. Nate da una richiesta dell'owner che vale come
  criterio: «non lo capisco io, figurati un utente che arriva ora sul repo».
- **`vps1777 help [comando]`**: l'aiuto come comando; riusa il parser vero
  (`build_parser()`, estratto da `main()`), quindi stampa per costruzione ciò
  che il codice accetta.
- **Il presidio** (`tools/tests/test_cli_doc.py`): comando senza sezione in
  CLI.md, sezione su un comando rimosso, o sezione senza esempio → CI rossa.
  Una pagina di riferimento senza un test è il «35 tool» del README: giusta
  alla nascita, mai più guardata.
- **`docs/MEMORIA-1777.md`**: sezione «In parole semplici» in testa (cos'è un
  tool, chi chiama cosa) e il **pattern del puntatore** per le superfici cloud
  — le regole in UNA superficie (le preferenze account), nei Project un
  puntatore fisso senza versione: a ogni bump si aggiorna una superficie sola.

### 🐛 Fix

- La `note` del canonico è la voce di «Storia» **intera**: prima usciva solo la
  prima riga, troncata a metà frase, nel verdetto di ogni `memoria_check`.

## [0.44.0] — 2026-08-30

**Il canonico della memoria 1777 esce dal notebook ed entra nel prodotto.**

### ✨ Nuovo

- **`disciplina.md` è il canonico** (`services/nb1777-mcp/app/memoria_1777/`,
  spedito nell'immagine): la disciplina di memoria 1777 in tre tagli (PIENO /
  LITE / MICRO), **v2.5 · 2026-08-30**, NEUTRA per qualunque utente — «di Neo» →
  «di chi ti parla», via i riferimenti locali; le regole non cambiano. Versione e
  data stanno nella riga di titolo; lo storico v2.2 → v2.4 resta nel notebook
  NotebookLM `claudemd1777`, in sola lettura. Guida: `docs/MEMORIA-1777.md`.
- **`canonico(full=true, taglio=…)` è la cura, non solo il verdetto**: restituisce
  il testo della disciplina nel taglio chiesto più i due strati LOCALI
  dell'installazione, ognuno con la sua `origine` — una sessione stale si allinea
  in contesto, subito. Prima sapeva il numero e non il testo.
- **Gli strati locali `fatti.md` ed `errata.md`** vivono nel volume `nlm-auth`
  (`/var/lib/nlm/memoria-1777/`): fuori dal repo per costruzione, dentro il backup
  notturno cifrato, nessun git richiesto all'utente. Due esempi con le istruzioni
  dentro (`fatti.esempio.md`, `errata.esempio.md`). Cosa NON metterci — persone
  terze, il personale, lo stato dei progetti, il passato — è scritto nella guida.
- **`vps1777 memoria stato | importa <fatti|errata> <file> | mostra <…>`**: gli
  strati si caricano DA DENTRO il container (`compose exec`, non `docker cp`: il
  file nasce dell'utente `app`), scrittura atomica, esito = byte riletti dal volume
  confrontati col file; uno strato vuoto non si carica.
- **`memoria_ack(versione)`**: l'ack «superfici cloud aggiornate» da una sessione,
  stesso campo di stato del bottone «✓ Fatto» del bot. Solo su dichiarazione
  esplicita dell'owner.

### 🔧 Cambia

- L'ack ha **una sede sola** (lo stato in `nb1777-state/memoria.json`): la fonte
  `cloud-ack vX.Y` nel notebook non conta più. Il testo del promemoria Telegram
  dice dove prendere il testo nuovo (`canonico(full=true)`) e come chiudere.
- `canonical.py` non chiama più `nlm`: niente cache, fail-open sul file. I parser
  dei titoli del notebook restano (storico) con un test che vieta al prodotto di
  essere indietro rispetto a esso.
- nb1777-mcp: 38 tool (era 37). Doc allineate: NB1777.md §2/§6/§8/§10, README,
  ARCHITECTURE, SECURITY §Dati a riposo, BACKUP-RESTORE (il core porta gli strati).

### 📝 Perché adesso, e perché non prima

A luglio il notebook era la scelta giusta: con un format della VPS imminente, un
canonico su Google sopravviveva alla macchina e un file *sulla* VPS no. La terza
via — un file *nel repo*, servito dalla VPS — non era sul tavolo. Ricostruito in
una chat claude.ai del 29/08 con `archive1777`; decisione dell'owner: repo
pubblico, prodotto per tutti, «neutro per tutti gli utenti, sulla mia installazione
riempito con le mie cose».

## [0.43.16] — 2026-08-29

**L'export claude.ai non è più un file: è un manifest e cinque zip.**

### ✨ Nuovo

- **L'indexer riconosce l'export claude.ai spezzato in 5 zip per categoria**
  (`conversations-000`, `projects-000`, `design_chats-000`, `memories-000`,
  `light_metadata-000`, più un `manifest-*.json` coi link one-shot che non si
  carica). Misurato sul primo export di questo formato (29/08): i tre zip grandi
  entravano già, i due piccoli — proprio la **memoria persistente** dell'account
  e l'anagrafica — venivano rifiutati come «zip non riconosciuto», perché
  l'export lo si riconosceva da `conversations.json`/`design_chats/`/`projects/`
  e loro non ne hanno nessuno. Ora ogni zip è un export da solo
  (`_e_export_claude`), nel layout nuovo (`memories/<account>.json`) e in
  quello vecchio (`memories.json` alla radice), e il suffisso `-NNN` (le parti)
  non conta: si caricano tutti sullo stesso nome DB, in qualunque ordine,
  idempotenti per uuid. 13.920 record in 15 s, 1,2 GB di RAM di picco.
- **Due fonti nuove dentro l'export**: i `memory_files` (`/areas/*.md`, la forma
  nuova della memoria di claude.ai — etichetta `memory:file:<path>`, ts =
  `updated_at`) e `login_history.json` (gli accessi: una riga per evento,
  `account:login`, ts = timestamp; IP, metodo, user-agent, paese — verbatim,
  come `users.json`: l'ingestione non filtra, chi carica sa cosa carica).
- **`/admin/archive` accetta più file in un gesto** (`<input multiple>`): tutti
  sullo stesso nome DB, in ordine, ognuno con le sue guardie (spazio disco,
  tetto) e la sua pulizia del temporaneo; l'esito è per file, e un errore a
  metà dice cosa è già entrato (ogni file è la sua transazione). Prima erano
  cinque upload col nome DB ribattuto uguale — o, lasciandolo vuoto, cinque DB.

### 📝 Note

- `conversations.json` decompresso è al 58% del tetto per membro (297 MB su
  512): quando lo supererà l'ingest si fermerà **parlante** (`MAX_MEMBER_BYTES`),
  non tronca. Voce da riaprire al prossimo export che lo buca — o che arriva
  a parti (`conversations-001.zip`), che già passerebbe.

## [0.43.15] — 2026-08-29

### 🐛 Fix

- **Il container backup monta anche `gateway-uploads` e `nlm-artifacts`**
  (misurato aprendo sul PC il primo core notturno a due livelli: dentro c'erano
  `gateway-data` e `nlm-auth`, non gli altri due). È il difetto del 10/08 su
  `backup.sh` — la lista enumerata a mano che perdeva proprio questi due —
  riapparso un anello più in là: lo script li salva tutti, ma nel container vede
  solo ciò che il compose gli monta sotto `/volumes`, e quella lista non la
  governava nessuno. Ora la tiene un test: ogni volume del compose base deve
  essere montato `:ro` nel backup (`test_il_container_backup_monta_i_volumi_del_base`).

## [0.43.14] — 2026-08-29

**Il primo update verso la 0.43.13 si è fermato da solo, e aveva ragione.**

### 🐛 Fix

- **Il backup pre-update usa il `backup.sh` della release in arrivo** (misurato
  sul vivo: update 0.43.12 → 0.43.13 via unit, fail-closed, stack intatto). La
  CLI si auto-aggiorna dal bundle allo step 4 e chiama `backup.sh` allo step 7,
  ma lo script nel repo veniva sincronizzato dal bundle solo *dopo*, oltre il
  punto di non ritorno: la CLI nuova ha passato `--senza-archivio` allo script
  vecchio, che conosceva solo `--prune-only` — «uso:», exit 2. *Ogni flag nuovo
  a `backup.sh` rompeva l'update in cui nasceva.* Ora `backup_sh_della_release`
  copia nel repo lo script del bundle (già verificato cosign — lo stesso che il
  sync gestito copierebbe comunque) **prima** di lanciarlo; non si lancia dal
  bundle perché lo script deriva repo, `.env` e recipient dalla propria
  posizione. Test a risposta nota sui tre casi (bundle con script, senza
  bundle, bundle senza script).

## [0.43.13] — 2026-08-29

**Il backup impara cosa vale la pena cifrare.** Misurato sulla VPS: un backup
notturno pesava 9,7 GB, e 9,7 GB erano il solo `archive-data` — rigenerabile in
due ore dai bundle che l'owner tiene fuori dalla macchina. Tutto ciò che è
insostituibile pesava 250 KB. Si pagavano 9,7 GB a notte per 250 KB.

### ✨ Migliorato

- **Backup su due livelli** (`tools/backup.sh`, decisione owner del 29/08:
  *«basta n, n-1 per paranoia… dobbiamo farci stare quel che serve»*). Il
  **core** — tutti i volumi tranne l'archivio, secret, config, e le
  `description` dei DB (l'unica parte dell'archivio che il re-ingest non
  rigenera, esportate ogni notte con sqlite3 nel container) — ogni notte, con la
  ritenzione di sempre. L'**archivio** — i volumi dei DB — ogni 7 giorni, in
  `backups/archivio/`, **compresso zstd prima di cifrare** (2-3× su SQLite+FTS),
  ultime 2 copie. `--archivio` lo forza, `--senza-archivio` lo salta: `vps1777
  update` usa il secondo (ha già lo snapshot pre-update), il bootstrap il primo.
  Il nome resta `.tar.age` per contratto; il formato sta nel sidecar `.meta` e
  nei primi byte — `restore.sh` lo riconosce da lì, e un disaster recovery è
  due restore, uno per livello. Il ciclo backup→restore in CI ora prova i due
  livelli, la divisione dentro il tar, l'export delle description, il passo
  settimanale e il forzato; la ritenzione ha quattro casi nuovi (⑯-⑲).
- **La stima spazio di `vps1777 update` legge lo snapshot, non il backup**: col
  backup compresso «2 × backup» avrebbe sottostimato lo snapshot pre-update, che
  è il volume in chiaro. Ora chiede snapshot precedente + backup più grande
  (su entrambi i livelli) + 1 GiB.
- **`vps1777 check` sorveglia anche l'archivio**: avvisa (e notifica alla
  transizione) se l'ultima copia ha più di 14 giorni.
- **`tools/backup-pull.sh`**: il gesto «porta i backup su un disco tuo» scritto
  una volta — rsync dei due livelli dal PC, senza `pre-update/`, senza
  `--delete`; esce 2 se la destinazione non c'è (HD non montato).
- Il container backup installa `zstd` e `sqlite` (pinnati, come age/bash);
  `deploy.sh` e l'installer grafico aggiungono `zstd` ai pacchetti host.

## [0.43.12] — 2026-08-29

**«Dobbiamo farci stare quel che serve»: la retention impara il peso.**

### ✨ Migliorato

- **Snapshot pre-update: restano n e n-1, il resto si pota subito** (#245,
  decisione owner del 29/08). La regola precedente (72h + ultime 3 versioni,
  f9818614) era vera sul tempo e sulle versioni ma cieca sul PESO: 7 release
  in 36 ore × volumi da 10 GB = 48 GB di snapshot legittimi, disco 24→92 GB.
  L'ultimo snapshot delle ultime 2 versioni non è mai cancellabile da qui;
  una dir senza versione nel nome resta sulla vecchia regola a 72h (l'errore
  di parsing costa spazio, mai un rollback perduto).

## [0.43.11] — 2026-08-28

**La lapide al posto dell'abort: l'apriscatole incontra il mondo reale.**

### 🐛 Corretti

- **Un membro-zip oltre il tetto uccideva l'ingest intero** (#243): al primo
  re-ingest vero, `mcp_dash_bak040826.zip` (>512 MB decompressi) dentro i
  workfiles ha fatto propagare il ValueError di `_read_capped` e l'intero
  bundle è morto. Ora i rami occhi+apriscatole rispondono con la lapide
  `membro-oltre-tetto` e proseguono; il tetto globale del budget (anti
  zip-bomb) propaga sempre. Test col caso reale in miniatura.

## [0.43.10] — 2026-08-28

**Occhi e apriscatole — e l'occhio vive nella sua stanza.**

### ✨ Migliorato

- **OCR locale all'ingest, come servizio interno** (#237, #239): le immagini
  nei bundle (775 scartate come non-testo: molti sono screenshot) passano da
  tesseract nel nuovo container `ocr` — SOLO rete interna, nessuna porta,
  nessun volume né segreto. Il gateway lo chiama via HTTP e NON esegue
  processi: la prima stesura con subprocess nel gateway è stata bocciata dal
  presidio `test_gateway_non_tocca_docker`, e il rosso aveva ragione — un
  parser di immagini non vive nel servizio esposto. Servizio assente →
  lapide `ocr-non-disponibile`; immagine senza testo → `ocr-vuoto`; testo →
  righe marcate `[ocr]`. Il percorso NotebookLM (`archive-ingest`) resta per
  il file pregiato singolo. Smoke reale: uno screenshot vero letto fedele.
- **Zip annidati a profondità 1** (#237): gli archivi dentro i workfiles
  (71 zip + 52 `.skill`, che SONO zip — le skill ora sono cercabili) si
  aprono e i membri passano dalla stessa trafila (testo, jsonl, pdf,
  immagini→OCR, sniff). Zip dentro l'annidato → lapide anti-bomba; tetto
  2000 membri; il budget globale anti zip-bomb propaga sempre.

## [0.43.9] — 2026-08-28

**La cornice decide: il confine mixed↔transcript impara il criterio dell'owner.**

### ✨ Migliorato

- **Voice: gold da 30/37 a 35/37** (#235): i 5 disaccordi confidenti sul
  confine mixed↔pasted_transcript avevano la stessa struttura — con una
  cornice dell'owner prima del materiale («ottengo quanto segue:») è `mixed`;
  col materiale al carattere zero (prompt di shell, local-command-caveat) è
  `pasted_transcript`. Guardiani stretti («flutter:» non è una cornice),
  `own` mai toccata (21/21, falsi cari 0). I 2 disaccordi residui sono
  dichiarati e accettati: curarli creerebbe falsi cari. ACCORDO_MIN 30→35.

## [0.43.8] — 2026-08-28

**L'indexer impara i nomi, le date, e chi parla davvero.**

### ✨ Migliorato

- **Etichette-progetto vere** (#232): i path Windows non si spezzavano coi
  backslash (l'intero path diventava l'etichetta), le sessioni local-agent
  collassavano su «outputs», e tutta la Scrivania stava in un secchio unico da
  126k righe. Ora: `local-agent:<uuid8>`, workfile a due livelli
  (`workfile:<cwd>/<progetto>`), path Windows normalizzati. Vale dai prossimi
  ingest; i DB esistenti conservano le etichette di nascita.
- **I titoli hanno una data** (#232): `ai-title` non porta timestamp — il
  titolo ora eredita l'ultimo ts di sessione visto (1.147 titoli senza data
  nel bundle 20260811). Ordine di resa invariato: è un contratto.
- **Il mandato non è Neo — AN-11 modellata** (#232): la riga di tipo user
  scritta dalla macchina (isSidechain nei transcript, parent_tool_use_id
  negli audit) diventa `sender=mandato` → `speaker=assistant`.
  `speaker=human` torna a voler dire «parole del committente» — l'errore che
  il Laboratorio dell'11/07 ha scoperto, chiuso nello schema.
- **`check_integrity` multi-DB con budget** (#233): 20s, poi risponde con ciò
  che ha misurato e dichiara `non_misurato` il resto (con il come-ottenerlo).
  La chiamata mirata su un DB non ha budget. Prima: minuti di scansione in
  coda, proxy in timeout, server occupato per tutti.

## [0.43.7] — 2026-08-28

**Il describe che mollava la linea.**

### 🐛 Corretti

- **`describe_databases` rispondeva «connection lost»** (#230): le statistiche
  (count, min/max ts, etichette distinte) venivano ricalcolate su TUTTI i DB a
  ogni chiamata — 74,6 s a freddo e 53,9 s a caldo misurati nel container su
  12 DB (5,7 GB) — e il proxy MCP molla molto prima. Ora: memo per snapshot
  (la scansione si paga una volta per versione del file, si invalida da sola
  a ogni upload o set_description) + warmup in avvio (la prima scansione dopo
  un riavvio la paga il server, non il primo client). Test sull'effetto nei
  due versi: il memo morde a file fermo, e invalida il solo DB toccato.

## [0.43.6] — 2026-08-28

**I bug che si trovano solo usando: la fase USO ripaga al primo giorno.**

### 🐛 Corretti

- **`check_integrity` rispondeva `AttributeError` alla prima chiamata vera**
  (#228): `server.py` registrava il tool e chiamava `db.integrita_archivi`
  dal giorno della sua nascita, ma l'adattatore non era mai stato scritto —
  la logica pura aspettava in `integrita.py`, e i due test di presidio
  guardavano registrazione e chiamata, mai la definizione. Ora l'adattatore
  esiste (risolve i nomi con `_targets`, delega a `integrita.verifica`,
  smoke sui tre versi) e il presidio nuovo è DERIVATO: ogni `db.X` chiamata
  da un tool registrato deve avere `def X` in `db.py` — un tool futuro entra
  da solo nel controllo.
- **La redazione mangiava i nomi dei DB** (#228): la sagoma `YYYYMMDD-HHMMSS`
  (`20260811-190343`) ha 14 cifre e un separatore — il pattern telefono la
  ingoiava e le description degli archivi uscivano `[telefono redatto]`.
  Esenzione stretta (solo data-ora con secolo plausibile), provata nei due
  versi: il timestamp sopravvive, il telefono vero continua a sparire.

## [0.43.5] — 2026-08-27

**La stretta che la prova-6 ha reso possibile, e i documenti che non promettono
più nulla senza dire dove si rimisura.**

### 🔒 Sicurezza

- **La stretta filesystem sulle unit di update** (#225, `H43`):
  `ProtectSystem=strict` + `ReadWritePaths` sui quattro terreni che l'update
  tocca davvero (CLI, unit, `/tmp` del backup, home dell'operatore), su
  `vps1777-update.service` e `vps1777-auto-update.service`. Misurata PRIMA di
  essere scritta, con unit transitorie sulla macchina in esercizio — la storia
  di questa unit lo impone (03/08: il seccomp accese NNP e uccise sudo):
  `NoNewPrivs` resta 0 sotto strict+RWP (mount namespace, non seccomp), i
  `sudo` whitelisted funzionano, fuori dai RWP il kernel nega con EROFS, e il
  dump docker del backup era già misurato dalla prova-6 §③ (2,7 GB reali).
  Tre guardiani aggiornati nello stesso gesto, o la release si sarebbe
  rifiutata da sola: `SANDBOX_PROVATE_INNOCUE` nella CLI (elenco unico, con la
  misura accanto; il preflight-unit assolve `ProtectSystem` e becca ancora il
  seccomp), il test NNP che ora importa l'allowlist invece di copiarla, e la
  prova-6 §① che da «delta con la proposta» diventa il guardiano della stretta
  applicata. Il placeholder `@OPERATOR_HOME@` è reso da tutti e tre gli
  installer.

### 📖 Documentazione

- **Le garanzie dei 4 documenti misurati sono 107/107 con ancora** (#226,
  lavoro `a80025f1`): ogni frase che promette qualcosa cita ora il file, il
  test o la voce di registro che la rimisura — comprese due garanzie che un
  test non l'avevano e ora ce l'hanno
  (`services/gateway/tests/test_fail_closed_senza_config.py`,
  `tools/tests/test_nessun_build_in_place.py`). E i residui superati corretti
  nel merito: le prove empiriche VIAGGIANO col bundle dal 0.43.x (il doc
  diceva il contrario), la cifratura del disco porta la traiettoria datata
  fino alla decisione `H56`, il consiglio di piattaforma è Debian 12 ovunque.

## [0.43.4] — 2026-08-27

**La prima release il cui contenuto è stato giudicato da una misura, non da chi
l'ha scritto**: il campione cieco del collaudo (46 messaggi, giudice l'owner) ha
bocciato due regole del voice-tagging e la taratura che ne esce porta il gold
come test di accettazione. Con lei: le tabelle admin che non sfondano più il
riquadro, e la prova-6 che per la prima volta può dare un PASS pieno.

### 🐛 Fix

- **`classify_voice` tarata sul golden set** (#221). La prima misura vera —
  campione cieco, 37 giudizi confidenti — dava accordo 20/37 con due difetti
  strutturali: `character` decisa dal solo NOME del progetto (0/8, con 4 own
  veri marcati «personaggio»: i falsi che il principio vieta) e `pasted_ai`
  mai emessa contro 8 casi veri, perché la regola assumeva AI=inglese in un
  corpus dove le AI scrivono italiano. Ora `character` vuole il progetto **e**
  la recitazione nel testo; `pasted_ai` riconosce i tick di automazione e i
  prompt-template italiani («Sei un…», «Ruolo:», heading+elenchi — anche con
  le newline collassate in doppi spazi da uno degli ingest). Dopo: 30/37,
  falsi cari 0, own 21/21. Il gold è il test di accettazione
  (`tools/tests/test_voice_golden.py`, si arma dove l'archivio c'è). ⚠️ Le
  righe già classificate nei DB vivi restano col verdetto vecchio finché non
  si esegue `retag_voice` (Fase 4): il retag è un gesto esplicito, non un
  effetto della release.
- **Le tabelle larghe dell'admin scorrono nel proprio riquadro invece di
  sfondarlo** (#218) — il fix UI segnalato dall'owner al collaudo.

### 🧪 Prove

- **La prova-6 §③ misura invece di dichiarare** (#221, #222): dove il prodotto
  è in esercizio, il caso silenzioso del backup (mktemp + bind-mount sotto la
  sandbox proposta) viene ESEGUITO e giudicato in **dimensione del dump**, coi
  due versi — sotto la stretta proposta il dump ha contenuto, sotto
  `PrivateTmp=yes` esce il vuoto-con-rc-0 che la unit dichiara da mesi: quella
  riga ora è una misura. Due sonde corrette strada facendo, entrambe beccate
  da un banco: il mktemp fatto FUORI dalla sandbox rendeva la controprova
  cieca, e il glob sui volumi prendeva anche i volumi di prova del ciclo
  backup→restore in CI (la fase-b l'ha marcato «PASS senza il sistema sotto»);
  ora il volume si sceglie dai Mounts dei container in esecuzione.

### 📖 Documentazione

- Il **verbale del primo collaudo vergine** (#219, #220): quattro fasi con
  numeri — 6 verifiche/6 verdi, quadratura archivio 10/10 per sha256, campione
  cieco con esiti per classe — e il golden-set dichiarato fuori dal repo con
  la ragione (porta giudizi su messaggi privati).

## [0.43.3] — 2026-08-27

**Il resto del raccolto del collaudo vergine** — la 0.43.2 curava il bottone;
qui arrivano la card update che non si fa oscurare, l'installer che allestisce
da solo la chiave dei backup, e la doc che ha imparato gli intoppi veri.

### 🐛 Fix

- **La card Update non nasconde più un aggiornamento noto quando il «Ricontrolla
  adesso» fallisce** (#212, `H70`). Il refresh dal gateway fallisce *per
  progetto* (senza egress da `H50`), ma il suo ramo d'errore scriveva
  `error`+`checked_at=now` sopra il verdetto del check host: il bottone update
  spariva con un «0.43.1 → 0.43.2» fresco e valido nel file, e il check mai
  avvenuto ri-datava l'anti-stantio. Ora il fallimento scrive i SUOI campi
  (`refresh_error`/`_at`) e il verdetto resta del check host. Il ramo era nato
  in `v0.39.1` col gateway ancora connesso; `H50` ha reso il fallimento
  sistematico e nessuno ha riletto quel ramo — misurato dal vivo al collaudo.

### ✨ Installazione

- **L'installer grafico allestisce da solo la chiave `age` dei backup** (#214),
  come `deploy.sh` già faceva — la classe «la cura in una via» a parti
  invertite rispetto a `#208`, trovata dal primo `vps1777 update` fermo
  fail-safe sul backup. La coppia nasce **sul PC** (`age-keygen` se c'è,
  altrimenti fallback Python X25519+bech32 provato contro un golden vector di
  `age-keygen` vero), condivide il file di `deploy.sh`, sulla VPS va solo la
  pubblica — e prima di dichiararla buona la giudica `age` sulla VPS con un
  round-trip: se rifiutata viene rimossa, rumorosamente.

### 📖 Documentazione

- Gli **intoppi reali del primo collaudo su macchina vergine** (#213, #211,
  #212): cache DNS negativa sull'URL `ts.net` appena nato, connector claude.ai
  doppiamente morti dopo un format, «Autorizza» muto su Chrome fino alla
  0.43.1, recipient age da rimettere — in TROUBLESHOOTING, ONBOARDING e nel
  runbook `COLLAUDO-VERGINE`. Registro: `H69` chiusa col bottone vero
  (l'owner, da Chrome, sulla 0.43.2 in produzione), `H56` decisa (rischio
  accettato: dischi in chiaro, Debian 13+LUKS instabile), `H70` nuova.

## [0.43.2] — 2026-08-27

**Il primo fix nato dal collaudo su macchina vergine che serviva una release per
arrivare in produzione** (i primi due, #208 e #209, vivevano nei sorgenti che si
scaricano da `main`; questo vive nell'immagine del gateway).

### 🐛 Fix

- **La consent OAuth non blocca più il redirect post-«Autorizza» su Chrome** (#211,
  `H69`). `form-action 'self'` — la CSP di `_layout`, giusta per l'admin — viene
  applicata da Chrome **anche al 302 che segue il submit**: il POST `/authorize`
  rispondeva col redirect verso il client e Chrome lo uccideva in silenzio; il
  bottone «non faceva nulla», unico segno in console. La consent page ora allarga
  `form-action` all'**origin del `redirect_uri` già validato** contro i client
  registrati — mai un jolly, solo su quella pagina. Il ramo era in produzione dalla
  `0.33.0` senza che nessun client l'avesse mai attraversato: i connettori
  esistenti giravano su token emessi *prima* della consent, e solo l'azzeramento
  vero del format l'ha esercitato. Test con prova a contrario (rosso senza fix);
  voce `H69` nel registro con evidence verificate dal gate.

## [0.43.1] — 2026-08-22

**La release che allinea `latest` allo stato dell'arte prima del collaudo su macchina
vergine.** Nessuna feature nuova: performance, dipendenze e il runbook che mancava.

### ⚡ Performance

- **Connessioni SQLite persistenti per-thread in `_open()`** (#204). Ogni chiamata ai 13
  tool apriva e chiudeva la propria connessione; ora una cache per-thread la riusa, con
  due scelte che valgono più del risparmio: la cache si **invalida sulla firma della dir
  DB** (un DB rigenerato è un file nuovo — una connessione sul vecchio inode risponderebbe
  con i dati di prima, *senza errore*), e il `close()` dei nove chiamanti resta scritto ma
  è **no-op documentato** — toglierlo avrebbe funzionato oggi e si sarebbe rotto alla
  prima riscrittura di un chiamante. 216 righe di test, anche stdlib-only.

### 📦 Dipendenze

- Bump del gruppo python-runtime nei tre servizi (#203, dependabot): `pyproject` +
  `uv.lock` di gateway, archive-mcp, nb1777-mcp.

### 📖 Documentazione

- **`docs/COLLAUDO-VERGINE.md`**: il runbook del test definitivo su VPS formattata —
  l'ordine deciso il 02/08 (format → install → verifiche → re-ingest → campione cieco)
  con una verifica mirata **per cura** (fail2ban #200, unit da `VPS1777_FEATURES`,
  auto-update #101/#104/#125, self-update CLI, reboot-survival, connector) e l'esito
  atteso accanto a ogni comando. *Il criterio è quello della 0.43.0: rileggere lo stato
  dell'oggetto, mai fidarsi dell'exit 0 di chi lo attiva.*

## [0.43.0] — 2026-08-17

**Nove commit, e cinque toccano ciò che la macchina fa quando NASCE.** Non è una scelta
editoriale: `setup.sh` installa da `releases/latest`, quindi finché questa release non
esiste, **una VPS reinstallata riparte con i difetti che sono già curati in `main`** — il
più grave dei quali è stato misurato sulla macchina viva, non ipotizzato.

> **Il filo:** *un comando che attiva non è la prova che una cosa sia attiva.* `systemctl
> enable --now fail2ban` esce **0** anche se il servizio muore un istante dopo, e
> l'installer stampava «Hardening host attivo» mentre ssh era pubblico e senza
> anti-brute-force. **La prova è rileggere lo stato dell'oggetto** — ed è la stessa forma
> che in questa release ricompare su tre livelli diversi: un servizio, un preflight, una
> frase di documentazione.

### 🛡️ Sicurezza — quello che una macchina appena installata si porta dietro

- **`fail2ban` partiva e moriva subito su Debian 12** (#200). Misurato sulla VPS viva:
  `Have not found any log file for sshd jail`, `status=255`, **al boot di quattro settimane
  prima** — cioè mai ripartito, mentre `ss -ltn` mostrava `LISTEN 0.0.0.0:22`. La causa non
  è un guasto: su Debian 12 i log di sshd stanno **solo nel journal**, `/var/log/auth.log`
  non esiste, e la jail di default cerca un file. *La configurazione non è invecchiata: non
  è mai stata adatta alla distribuzione che installiamo.* Ora `jail.local` con
  `backend = systemd` **e** un `is-active --quiet` dopo l'enable, in **tutti e tre** gli
  installer — perché da sole le due cure non bastano.
- **Il gateway non monta più il token del bot, ma la chiave derivata** (#194; la issue #61 è stata chiusa dal suo merge il 16/08).
  Per verificare l'`initData` serve `HMAC_SHA256("WebAppData", token)`, non il token: la
  strada era nel codice dal 27/07, mancava solo che qualcuno gliela desse. Il bot il token
  ce l'ha ancora, e deve — *gli serve per parlare*. `assicura_webapp_secret()` deriva il
  secret prima di ogni `up`, così la migrazione non lascia un compose che non parte.

### 🧱 L'installazione — il verso in cui si muore conta

- **Il preflight verificava il nome `python3`, non la capacità di calcolare bcrypt** (#193).
  Su Debian/Ubuntu `python3` e `python3-pip` sono **due pacchetti distinti**, quindi
  `command -v python3` passava su macchine dove quel comando sarebbe morto — e moriva
  **dopo** aver scritto `.env` e tre secret, cioè **a metà installazione**. *Il requisito
  vero non era il nome del comando: era ciò che il comando deve saper fare.*

### 🔍 I presìdi che ora girano davvero

- **Il ciclo backup → restore viene ESEGUITO** (#196). Nessun test lo faceva: i tre che
  nominano `restore.sh` lo leggevano con `read_text()`. Ora il test fa il giro intero —
  backup, cifratura `age`, svuotamento, restore, **confronto sha256 dei byte ripristinati**
  — in un albero isolato, perché `restore.sh` fa un `docker compose down` incondizionato.
  *Una prova a mano non lascia un presidio.*
- **Le coordinate `file:riga` nei documenti devono puntare dentro il file** (#198). Nasce
  da un caso vero (`SECURITY.md` mandava a una riga dove c'era un'altra funzione) e su un
  difetto **già curato**: 27 coordinate, zero fuori. *Una coordinata sbagliata non rompe
  niente — manda solo la persona sbagliata nel posto sbagliato, e non se ne accorge nessuno.*

### ⚡ Prestazioni

- **Connessioni SQLite persistenti per-thread in `archive-mcp`** (#197). I nove chiamanti di
  `_open()` aprivano una connessione per chiamata e per DB. Misurato su 300 iterazioni:
  **0,305 → 0,039 ms** sul DB in chiaro (7,7×) e **229 → 0,071 ms** su quello cifrato
  (3227×). *Il 7,7× da solo non giustificherebbe il diff: lo giustifica la cifratura* —
  è il prerequisito, non l'ottimizzazione.

### 📝 Quando è la PROSA a mentire

- **«La cura non è stata presa» era falsa alla nascita** (#199). L'unit dell'auto-update
  elencava due opzioni «non prese»: **la (A) era stata presa il 03/08**, nello stesso file,
  dodici giorni prima che la frase venisse scritta. Costo misurato: **due sessioni di fila**
  hanno concluso «il format non ripara l'auto-update», e la conclusione sbagliata è arrivata
  a @Neo come decisione da prendere — *quando la decisione era già stata presa*. La frase
  ora è **datata col commit che l'ha prodotta**; la tabella della misura resta, perché
  quella non scade.
- **L'avviso di collasso di `archive-mcp` nominava i caratteri sbagliati** (#201). Su `.NET`
  diceva «il tokenizer non indicizza `+` e `#`», ma a sparire è **il punto**: *giusto nel
  verdetto, sbagliato nella causa — e un avviso così manda a cercare il difetto dove non è.*
  I caratteri ora si **derivano dal termine**, come già faceva il meccanismo sotto:
  l'elenco a mano era l'unica parte che ne sapeva meno del meccanismo, e stava esattamente
  nel punto in cui qualcuno si fida.

### 📐 Disegno (proposta, non prodotto)

- **Il disegno della cifratura dell'archivio** (#195): cosa è misurato, cosa è stimato, e le
  tre domande ancora aperte. Dice per primo il limite che nessuna cifratura supera — *la VPS
  è affittata, e il provider vede la RAM di una VM accesa.*

## [0.42.0] — 2026-08-16

**Sessantatré commit in una settimana, e quasi nessuno aggiunge una funzione: quasi tutti
rendono ESEGUIBILE una garanzia che era già scritta.** La `0.41.2` chiudeva un difetto di
dipendenze; questa chiude una classe intera, ed è la stessa in quattro travestimenti —
`H65` «ogni action pinnata a SHA», `H66` sulle immagini di terzi, `H67` «il gateway non
tocca mai Docker», `H68` «secrets sempre file-mounted, mai in env var». Tutte e quattro
erano **vere**. Nessuna delle quattro era **tenuta da un test**.

> **Il filo:** *una garanzia scritta e non presidiata non è una garanzia — è una promessa
> che nessuno ha smesso di mantenere per caso.* E il suo gemello, che è peggio perché
> somiglia al successo: **un presidio che nessuno esegue non fallisce mai.** Tre test `.py`
> erano in git e non giravano in CI; il pre-commit con l'anti-leak non era versionato; il
> gate `contract` era diventato fail-open in una PR precedente e taceva invece di bloccare.

### 🛡️ Sicurezza — le garanzie che ora qualcuno tiene

- **Il gate dei segreti non vedeva i token Telegram VERI** (#185). Il pattern usava una
  lunghezza **esatta** (`{35}`) su un formato di terze parti, e l'esempio ufficiale della
  documentazione ne ha 34: rispondeva «pulito» sui token veri e sporco solo su quelli
  inventati per la prova. *Su una credenziale altrui la lunghezza non si promette.*
- **`H67` — «il gateway non tocca mai Docker» era presidiata su UN path** (#147), e il
  socket ha **due nomi per lo stesso inode**. Il perimetro ora è verificato su tutti i
  compose, non su un file (#131).
- **`H68` — «secrets sempre file-mounted, mai in env var»** (#153): vera, e nessun test la
  teneva. Ora sì.
- **`H65` e `H66`** (#143, #144, #145): action pinnate a SHA e immagini di terzi
  digest-pinnate, con i test che lo mantengono vero nel tempo.
- **Tetto assoluto sul body in Caddy** (#122), col margine misurato — 672 MiB, non 1 GB
  (#123) — e i due tetti che non possono più scavalcarsi.
- **`H15`/`H38`: i `chmod` dichiaravano riuscito ciò che sopprimevano** (#138), su sette
  punti e non tre.
- **Il download da NotebookLM non sceglie più dove scrivere** (#129, #130): era una
  scrittura arbitraria, ora passa da un endpoint interno e da un ponte admin.

### 🔍 I presìdi che non giravano — e il gate della classe

- **Tre test `.py` erano in git e NON in CI** (#136), più il gate che impedisce alla
  classe di ripetersi.
- **Ogni autoprova dichiarata dev'essere eseguita da un workflow** (#188): quattro presìdi
  autoprovanti erano agganciati *perché qualcuno se n'era ricordato quattro volte*.
- **`setup.sh` viene ESEGUITO, non solo letto** (#191). Cinque test lo nominavano e tutti e
  cinque lo leggevano come sorgente: **lo script che installa il prodotto era l'unico pezzo
  del prodotto che nessuno eseguiva**, e il primo a trovarlo rotto sarebbe stato chi installa
  da zero — cioè chi ha meno modo di capire cos'è andato storto. *La #165 aveva reso `setup.sh`
  pilotabile da variabili e nessuno era entrato dalla porta che aveva aperto: fra «adesso si
  può fare» e «adesso è fatto» non c'è nessun automatismo, e la distanza non la segnala niente.*
- **Il gate `contract` non può più tacere quando non ha potuto guardare** (#184): la #182
  l'aveva reso fail-open. *«Non ho potuto controllare» e «ho controllato ed è a posto» non
  sono lo stesso fatto.*
- **Il pre-commit con l'anti-leak non era in git** (#150) — e il suo unico ramo d'errore
  moriva invece di parlare.
- **Le nove prove empiriche entrano in CI senza il sistema sotto** (#187): un runner *è*
  una macchina nuda, quindi la fase (b) del collaudo FORMAT — *nessuna prova deve dichiarare
  un PASS quando non ha guardato niente* — si esegue a ogni PR, gratis.
- **La whitelist sudoers deve coprire i comandi che la CLI eleva** (#135), che erano due
  liste in tre file e nessuno le teneva allineate.

### 🛠️ Strumenti che dicono PERCHÉ, invece di un verdetto secco

- **`branch-verdetto`**: dice perché (#161), distingue una riga fuori da `main` che è il suo
  **passato** (#181), e non dà più il verdetto HA-LAVORO ai branch di sola prosa (#175, #177).
- **«Questo branch si può cancellare?»** — quattro strumenti che mentivano, sostituiti da uno
  che non lo fa (#159).
- **Le prove empiriche dicono perché una prova non è eseguibile** invece di lasciarlo
  indovinare (#186), e `--fase` tiene separate le tre foto del collaudo del format (#167).
- **L'indicizzazione distingue letti / scritti / deduplicati** (#180, chiude #55): prima un
  totale solo, che rispondeva a una domanda diversa da quella che sembrava.
- **`doc-riferimenti`**: i file che i documenti nominano esistono ancora? (#162, in CI).

### 💾 Backup, restore, aggiornamento

- **La ritenzione ha l'asse VERSIONI accanto a quello a tempo** (#169, #178), via sidecar in
  chiaro accanto all'archivio cifrato.
- **I volumi si CHIEDONO a `docker compose`** (#146): due del compose base non erano salvati.
- **`restore.sh` non esce più 2 su un restore RIUSCITO** quando manca `.env` (#163) — e
  l'auto-rollback ci si fidava.
- **La regola polkit per `daemon-reload`** (#125), l'anello mancante della via B.
- **`setup.sh` ha un contratto non-interattivo, e il primo test che lo ESEGUE** (#165).

### 📄 Documentazione — quando il testo diceva un'altra cosa del codice

- **L'URL del clone in `INSTALL.md` e `BACKUP-RESTORE.md` era un placeholder mai riempito**
  (#190): chi lo seguiva alla lettera falliva al primo comando.
- **La premessa del «segreto in chiaro» non descrive più il sistema** (#189, rif #61): era
  «una macchina piccola», e oggi il compose orchestra quattro servizi. *A scadere è la
  premessa, non la scelta.*
- **`«chiude la #N» non chiude la #N`** (#137): GitHub legge solo l'inglese, e tre issue
  erano rimaste aperte annunciando di essere chiuse.
- I secret sono **cinque**, `INSTALL.md` ne elencava quattro (#166); «`nlm-auth` lo monta
  SOLO `nb1777-mcp`» — a montarlo sono in quattro (#140); «byte» scritto per «caratteri»,
  che sovrastimava l'entropia dichiarata (#168).
- **`SECURITY.md`: la garanzia «solo la 443 via tunnel» ora nomina il fallback che la
  sospende** (#133, chiude #70), e `INGRESS.md` dice anche **chi** può raggiungere il
  servizio (#134, chiude #63).

### ⚠️ Noto e dichiarato

- **`systemd`: la riga della #101 NON ripara il guasto** (#155) — il commento prometteva il
  contrario. Resta come dichiarazione d'intento, e la cura è una scelta di progetto non
  ancora presa: togliere le direttive seccomp dalle unit che elevano, oppure non usare
  `sudo` nel self-update.
- **La cifratura at-rest dell'archivio non esiste**: il `.db` sta in chiaro sul disco, e
  `redazione.py` lo dichiara di sé. La redazione è in **uscita** — l'upload carica tutto,
  come richiesto. Decisione presa il 16/08, implementazione da fare.

## [0.41.2] — 2026-08-09

**Una patch tagliata per un motivo solo: la `0.41.1` non si avvia.** `archive-mcp` muore
all'import — `from mcp.server.fastmcp import FastMCP`, un path che in `mcp==2.0.0` non
esiste più — e il processo non arriva a toccare un dato: restart-loop → health-gate →
auto-rollback. Il vincolo era **identico** nella `0.40.14` (`mcp>=1.2.0`, senza tetto):
non è cambiato il vincolo, è cambiato **quando viene risolto**. Prima si risolveva a
build-time e la `2.0.0` non era ancora uscita; dalla `0.41.0` c'è il lock, generato
quando la `2.0.0` era già fuori — e ora viene riprodotto fedele.

> **Il filo:** *un lock garantisce riproducibilità, non correttezza — riproduce
> fedelmente anche una major sbagliata.* Prima era una lotteria, e finora aveva vinto.
> Le voci qui sotto sono la cura, più i presìdi che d'ora in poi guardano l'artefatto
> invece del suo sostituto.

### 🔴 Corretto — la dipendenza che impediva l'avvio

- **Tetto alla major di `mcp`: `>=1.28,<2`** (#112). Nei due servizi che lo importano
  (`archive-mcp`, `nb1777-mcp`) e nei lock. `archive-mcp` risale da `2.0.0` a `1.29.0`,
  e con lui escono `httpx2`, `httpcore2`, `mcp-types`, `opentelemetry-api`, `truststore`.
- **Lo stesso tetto in `plugins/example-mcp`** (#113), che ne era rimasto fuori — cioè
  **il posto da cui si copia**. Non ha un lock, quindi risolve a build-time: oggi
  avrebbe preso la `2.0.0` e sarebbe stato rotto per chiunque lo usi come punto di
  partenza. Il primo censimento iterava una lista di nomi scritta a mano e aveva curato
  due su tre; *un insieme enumerato a mano non fallisce quando è incompleto — risponde,
  e sembra una risposta.*

- **Il tetto sul body conta i byte veri, non quelli dichiarati** (#119). `admin.py`
  guardava il `Content-Length` — che lo dichiara il client: chi vuole riempire il disco lo
  omette (chunked) o ci scrive un numero piccolo. Il taglio che contava i byte veri partiva
  quando `upload.file` era **già pieno**: proteggeva la destinazione, non l'arrivo.
- **Tetto a `httpx`: `>=0.28,<1`** (#118), su `gateway` e `nb1777-bot` — le sole due che lo
  dichiarano. Oggi non c'è deriva (lock `0.28.1`, che è l'ultima stabile), ma su PyPI ci
  sono già le `1.0.dev*`: senza tetto, la prima rigenerazione di lock dopo il rilascio se la
  porterebbe dentro senza che nessuno lo decida.

### 🛡️ Presìdi — la CI ora guarda l'artefatto, non un suo sostituto

- **La build avvia ciò che costruisce** (#114). Il job `build` costruiva l'immagine e
  non la eseguiva mai; i test giravano con `uvx pytest`, in un ambiente effimero che non
  è quello dell'immagine (che installa dal lock, con `--frozen`). CI e artefatto
  guardavano due mondi diversi, e il verde certificava il primo. Ora un container che non
  parte rompe la CI.
- **Il gate importa il punto di ingresso, non il luogo dell'ultimo incidente** (#115).
  La prima versione importava `app.server` — il modulo dove il difetto si era
  manifestato — ma l'entrypoint delle quattro immagini è `python -m app`: il modulo che
  il container **esegue** è `app.__main__`, e nessuno lo importava. Restava scoperto
  `import uvicorn`, che esiste in un solo posto in tutto il repo.
- **La garanzia «IP client non spoofabile» ora la misura la CI** (#117), non più solo la
  documentazione: sei test, incluso il caso in cui l'header arriva già riscritto a monte.
- **Il verificatore delle regole non installa più «l'ultima versione» di ciò che le
  legge** (#111). `verify-features.yml` ancorava `actions/checkout` a uno SHA e due righe
  sotto faceva `pip install pyyaml` senza versione né hash — cioè l'unica dipendenza del
  programma che valida il ledger delle feature. Ora `--require-hashes`.
- **Il gate locale esegue gli step della CI leggendoli dal workflow** (#93), invece di
  riscriverli: due copie di una procedura sono una cache, e una cache scade in silenzio.

- **Un tetto committato senza rigenerare il lock non è più verde** (#118). `uv sync
  --frozen` fa quel che promette — usa il lock com'è — e **non** verifica la coerenza col
  `pyproject`: si poteva committare un vincolo puramente cosmetico e vederlo passare. Ora
  `uv lock --check` gira su tutti i servizi, e la lista dei servizi **la dà `git ls-files`**,
  non un elenco scritto a mano (un quinto servizio, in quel caso, sarebbe stato silenzio).
  Il gate **dichiara il proprio limite**: verifica l'accordo lock↔pyproject *dentro* un
  servizio, quindi due gemelli con lo stesso `pyproject` e lock diversi restano entrambi
  verdi. *Un limite scritto è un limite che il prossimo non deve riscoprire.*

### 📚 Documentazione

- **Gli `-f` dell'overlay ingress non sono facoltativi** (#116). In nove punti la
  documentazione scriveva `docker compose --profile ingress.<x> up -d` senza `-f`: misurato
  col diff delle due config, senza gli `-f` il gateway resta **senza porte pubblicate** e
  fuori dalla rete `funnel`. Chi seguiva la riga alla lettera otteneva un ingress che non
  ingressa.

### ⚠️ Note per chi aggiorna

- Se sei sulla `0.41.0` o `0.41.1` e l'aggiornamento è tornato indietro da solo, **è
  questo il motivo**: l'auto-rollback ha funzionato: non hai perso dati, il servizio è
  rimasto sulla versione precedente.
- I lock dei due gemelli restano su versioni `mcp` diverse (`archive-mcp` 1.29.0,
  `nb1777-mcp` 1.28.1): **entrambe dentro il tetto**, nessuna delle due rotta. È il
  risultato meccanico della cura — `uv lock` non muove ciò che è già conforme — e
  l'allineamento è un atto separato, da fare guardando il diff.

## [0.41.1] — 2026-08-03

**Una patch tagliata per un motivo solo: la `0.41.0` non poteva installarsi da sola.**
Il canale di auto-update era rotto — le unit `update` e `auto-update` giravano con `User=`
non-root e sei direttive di sandboxing, e systemd in quella combinazione accende
`NoNewPrivileges` **implicitamente**: `sudo -n install` falliva, e l'aggiornamento moriva
prima di installarsi. La `0.41.0` conteneva il guasto; questa lo toglie e aggiunge il
controllo che impedisce a un bundle futuro di rimetterlo.

> **Il filo:** *un presidio che parla si elude — quello che blocca protegge.* Quasi ogni
> voce qui sotto è un controllo che diceva la cosa giusta con la scala sbagliata.

### 🔴 Corretto — il canale di aggiornamento

- **`update.service` e `auto-update.service` non portano più sandboxing** (#104). Con
  `User=` non-root basta **una** direttiva seccomp perché systemd accenda `NoNewPrivs`:
  misurato sulla macchina, non dedotto. Costo dichiarato nella voce `H43`
  (`systemd-analyze security` 8.0 → 9.2 su ciascuna) — la rinuncia è scritta, non taciuta.
- **Un bundle non può più annullare una cura già sul disco** (#109). Prima del
  self-update, `vps1777 update` confronta le unit in arrivo con quelle installate e si
  ferma se il pacchetto **rimetterebbe** il sandboxing su una unit che dichiara di elevare.
  *Serviva perché la cura è entrata in `main` dopo che la `0.41.0` era già tagliata: senza
  questo controllo, premere «aggiorna» avrebbe cancellato la riparazione in silenzio.*
- **Se una unit fallisce, ora si sa** (#100, #99): `OnFailure=` + `avvisa-fallimento`, e un
  comando che esce ≠ 0 lo dice invece di tacere. *L'auto-update era fallito alle 04:32 del
  03/08 e nessuno se n'era accorto fino a sera.*

### 🛡️ Presìdi che prima guardavano la riga sbagliata

- **Le unit che elevano non possono portare sandboxing** (#105) — il test precedente
  chiedeva che `NoNewPrivileges` fosse *dichiarato*, e dava verde sulla unit con cui la
  macchina è morta. Ora la regola è sulla **combinazione**, con allowlist vuota (fail-closed).
- **I tre installer abilitano le stesse unit** (#106) — la lista si **esegue** estraendola
  dai tre file, non si confronta come testo. Chiude la divergenza che nel fix #13 aveva
  lasciato `secrets-check.timer` scoperto su un percorso d'installazione su tre.
- **Tutti i test bash girano** (#91) — via l'elenco a mano, che dimenticava tre file su cinque.
- **Le dipendenze Python dei quattro servizi sono sorvegliate** (#95) e i lock entrano
  nella build (#96).

### 🧹 Altro

- Spazio disco verificato **prima** di scrivere l'upload (#88) e tetto controllato prima di
  leggere il body (#94); journal caldo visibile in `archive-mcp` (#89); cadenza dichiarata
  per `unattended-upgrades` (#90) e per `secrets-check` (#92); default vuoto dichiarato in
  `settings` (#98); il 404 dal proxy documentato come scelta (#83, già in 0.41.0).

### ⚠️ Se aggiorni una macchina installata con la `0.41.0` o precedente

L'auto-update **non può portarti qui da solo**: è il guasto che questa versione ripara. Serve
un aggiornamento manuale una volta sola — da terminale, non dal pulsante del pannello.

## [0.41.0] — 2026-08-03

**Tutto quello che è entrato dopo la `0.40.14` (27/07), e quasi tutto ha la stessa forma:
un controllo che non guardava, e un verde che lo copriva.** Non è un tema scelto — è quello che è emerso
auditando, ed è il motivo per cui questa è una `minor` e non una `patch`.

> **Il filo, in una riga:** *l'assenza di un segnale non è un segnale di assenza.* Un gate
> che esamina zero file e dice «tutto bene»; una prova che non trova l'oggetto da misurare
> ed esce `0`; un `if <dato> and <condizione>` dove il dato può mancare — e allora il ramo
> di rifiuto non viene mai preso. In tutti questi casi non c'è niente di rotto da vedere:
> il risultato è *pieno*, plausibile, e dice il contrario del vero.

### ⚠️ Se aggiorni una macchina già installata con `caddy` o `cloudflared`

**Il pannello smette di rispondere su `http://<IP>:8080`.** La porta si sposta sul loopback
(vedi sotto), e l'overlay di onboarding si riapplica a **ogni** deploy, non solo al primo:
quindi il cambio ti arriva col primo aggiornamento, non con una nuova installazione.

```
  la strada che resta, ed è quella giusta:   https://<il tuo dominio>/admin/setup
  se ti serve la porta com'era:              ONBOARDING_BIND=0.0.0.0  (col tradeoff sotto)
  se il pannello non risponde da nessuna
  delle due:                                 ssh -L 8080:127.0.0.1:8080 <utente>@<vps>
                                             poi http://127.0.0.1:8080/admin/setup
```

*Con il profilo `tailscale` non cambia niente: quell'overlay era già escluso, e la porta era
già sul loopback.*

🔑 **Lo scriviamo qui perché un fail-closed corretto può chiudere fuori chi stava entrando
dalla porta giusta di ieri.** Il difetto non è la cura: è scoprirla dal sintomo.

### Sicurezza — controlli che non scattavano

- **Il proxy MCP accettava qualunque token quando l'owner non era configurato.**
  `_check_bearer` era `if allowed and <sub> not in allowed`: con `OAUTH_ALLOWED_EMAILS`
  vuota la condizione è sempre falsa, il ramo di rifiuto non veniva mai preso e **ogni
  access token valido attraversava il proxy**. Ora è fail-closed, con `owner_not_configured`
  distinto da `subject_not_allowed` — due casi che si curano in modo opposto e nell'audit
  devono contarsi separatamente. Il precedente era già in casa: `miniapp_core.is_owner`
  ritorna `False` quando l'owner non c'è (*«se non sappiamo chi è l'owner, nessuno lo è»*).
- **L'anti-downgrade dell'update si spegneva se la nota di versione spariva.** `consume_intent`
  leggeva `update_status.json` e trattava «file assente», «illeggibile» e «campo vuoto» come
  un solo stato muto. Ora sono tre e ognuno rifiuta. E **c'era un percorso, dentro il
  gateway, che quel file se lo cancellava da solo**: `admin_update_check` scriveva
  `latest: ""` sopra la nota buona quando la risposta di GitHub non portava il `tag_name`.
- **Un intent senza nonce era riusabile all'infinito.** Non solo il replay non veniva
  rilevato: `if nonce:` saltava anche la registrazione, quindi non lasciava traccia.
- **La porta del pannello di setup restava aperta in chiaro, per sempre, su due profili
  d'ingresso su tre.** Il criterio che includeva l'override di onboarding non era «il setup
  è finito» ma «quale ingress hai scelto»: con `caddy` o `cloudflared` la `:8080` in HTTP
  restava su `0.0.0.0` a tempo indeterminato. Ora sta sul **loopback** (`ONBOARDING_BIND`
  per riaprirla, col tradeoff scritto) — e la porta non serviva ai due proxy, che
  raggiungono il gateway dalla rete Docker.
- **L'audit log accetta solo chiavi dichiarate** (allowlist, non rilevamento), e
  l'anagrafica non esce più verbatim verso un modello terzo (`H64`).
- **Chiusi**: `H53` (il perimetro del gate non è più un elenco scritto a mano) · `H55` (le
  unit systemd non si rendono più come root, su entrambi i percorsi) · `H58` · `H62` · `H63`
  · `H64`.
- **Avanzati, e restano `partial` — il registro lo dice e questa riga non lo contraddice**:
  `H5` (il push off-site resta all'owner: è una **scelta**, non un arretrato — ma «chiuso»
  direbbe che non c'è più niente da sapere) · `H52` (le garanzie di hardening sono
  certificate **per stringa e non per comportamento**: il gate cerca il testo nel file) ·
  `H54` (esiste lo **strumento** della migrazione alla chiave derivata; la migrazione no).
  🔑 *Questa distinzione è la stessa cosa di cui parla la release: `partial` scritto «chiuso»
  è un verde che non ha guardato — su un registro di sicurezza, e nel documento che qualcuno
  legge per decidere se fidarsi.*

### Presìdi che dicevano «verde» senza aver guardato

- Il **gate anti-leak** rispondeva «tutto bene» dopo aver esaminato **zero file**; e conosceva
  le credenziali altrui, non le nostre.
- **`/health?deep=1`** rispondeva `200` avendo sondato **zero** backend.
- **`trivy`**: uno scan *saltato* lasciava il workflow verde — e gira schedulato.
- **`secrets-status`**: verde su zero secret osservati.
- **Nove prove empiriche non eseguite** uscivano `0`, cioè «tutto a posto»: *il testo era
  onesto, il codice no*. Ora una corsa parziale non distrugge il quadro delle nove, e
  `prova-4` senza l'ancoraggio esterno esce `2` (non-eseguita) invece di `0`.
- **«Funnel HTTPS attivo»** veniva dichiarato senza aver toccato il Funnel — e la porta di
  fallback si chiudeva su quella dichiarazione.

### Contabilità dell'ingest e del registro

- **L'estrattore HTML di Telegram era l'unico a scartare in silenzio**: un messaggio senza
  id spariva col suo testo, e nessuno lo contava. Ora emette `_Skip` come gli altri, con
  gli scarti che non collassano fra loro.
- **Il ledger**: il matcher era una regex che passava su codice *commentato* (47 voci); il
  verso reale→dichiarato non guardava `tools/` (20 script su 24 invisibili); le verifiche
  `def X` ora leggono l'albero invece di cercare una stringa.
- **`SECURITY.md` dichiarava 56 voci e il registro ne aveva 63** — e il gate era verde.

### Aggiunto

- **voice-tagging**: separa *chi ha scritto* da *di chi è la voce*, e lo rende interrogabile.
  Quattro stati distinti (`''` non classificato · `unknown` · classificato · `ignoto`
  pre-migrazione), migrazioni idempotenti, FTS *external content* — nessun rebuild
  distruttivo sugli archivi vivi.
- **Presìdi nuovi**: il fail-closed dell'update (`prova-9`), un aggancio di collaudo che
  *può solo dire no* (health-gate), e i test sulla trust-list dell'`X-Forwarded-For`.

### Dichiarato, non risolto

- **La garanzia sull'`X-Forwarded-For` ha due gambe, e una non è nostra.** *«L'IP client non
  è più spoofabile»* poggia sul comportamento di `ProxyHeadersMiddleware` di uvicorn
  («cammina da destra»), che **è storicamente cambiato** — le versioni più vecchie leggevano
  da sinistra, cioè la parte che un client inietta. Il vincolo è `>=`, e uvicorn è `0.x`.
  La gamba nostra è presidiata da test; l'altra è **scritta in `docs/ARCHITECTURE.md`**, con
  la strada da cui ripartire se un giorno l'IP tornasse spoofabile senza che nessuno abbia
  toccato la configurazione.
- **L'installer non poteva distinguere «non c'è nessuna release» da «non ho potuto
  chiedere»**: ora sì, in tutti e tre gli installer, e un errore di rete **ferma**
  l'installazione invece di degradarla in silenzio a build locale — che non passa dalla
  verifica della firma.

## [0.40.14] — 2026-07-27

Il rilascio che chiude il **residuo dichiarato** del giro precedente: la copia di sicurezza
si scrive su un nome provvisorio e prende il nome definitivo solo quando è finita.

> **Perché non era stato fatto subito, ed è la parte che vale**: la modifica precedente
> toccava la *conservazione* delle copie, e volevo che andasse in produzione **da sola e
> misurabile**. Ci è andata, è stata misurata sulla macchina, e solo allora si è toccato
> il secondo pezzo. *Due cambiamenti insieme sullo stesso file avrebbero reso illeggibile
> quale dei due produceva quale effetto.*

### Corretto

- **Una copia interrotta non lascia più un file col nome giusto.** Prima si scriveva
  direttamente sul nome definitivo: un processo ucciso o uno spegnimento lasciavano un
  file **col nome buono e il contenuto a metà**, che la rotazione contava come la copia di
  quel giorno. Ora si scrive accanto, con un nome provvisorio, e si rinomina alla fine —
  la rinomina è **istantanea e indivisibile**, quindi il nome definitivo o non esiste o è
  un file completo. *Sparisce l'istante in cui poteva esistere una copia a metà.*
- **E i resti delle scritture morte vengono rimossi dicendolo.** Un resto pesa 2,5 GB, e
  non è spazzatura: è **la traccia di una copia mai completata**, cioè di una notte
  scoperta. Il messaggio lo dice invece di ripulire in silenzio.

*Residuo che resta, più stretto del precedente: i byte vengono spinti su disco prima della
rinomina, ma se lo strumento di sistema non accetta quel modo si prosegue senza — una copia
scritta vale più di una garanzia in più non ottenuta. In quel caso una mancanza di corrente
lascerebbe un file provvisorio, non una copia monca: il danno peggiora nel modo giusto.*

> ⚠️ **La 0.40.13 esiste come etichetta e non è mai stata pubblicata.** L'avevo marcata su
> un commit i cui controlli erano rossi — un controllo del registro che avevo lanciato in
> modo da non vederne l'esito. Il rilascio **si è fermato da solo**: il primo passo del
> processo verifica che i controlli del commit etichettato siano verdi, e ha rifiutato di
> pubblicare. Nessun pacchetto rotto è uscito. L'etichetta resta dov'è perché una regola
> del repository, giustamente, vieta di cancellarla — *questo contenuto è qui, sotto il
> numero successivo.*

## [0.40.12] — 2026-07-27

Il rilascio in cui **un controllo nato ieri impara a dire «non lo so»**. Una riga sola di
sostanza, e viene da una rilettura fatta lo stesso giorno in cui quel controllo è nato.

> **La cosa che vale più del fix**: il difetto colpiva esattamente il criterio che quel
> controllo si era dato da sé. *Un allarme che grida al lupo brucia la fiducia prima della
> volta in cui è vero* — e gridare «le tue copie di sicurezza sono sparite» per un
> problema di permessi fa quel danno per un'altra strada.

### Corretto

- **«Non riesco a leggere» non è «non c'è niente».** Il controllo sulla copertura delle
  copie, se la cartella non era leggibile, otteneva zero e lo trattava come una perdita:
  avrebbe mandato l'avviso più allarmante che sappia produrre — *«la finestra di
  ripristino si è accorciata: zero giorni»* — per un problema di permessi. *Su questa
  macchina non è un caso di scuola: la stessa forma, permessi fra utente e
  amministratore, ha fermato un aggiornamento vero la mattina del 27 luglio.*
  Ora distingue **tre** stati: non misurato, misurato e vuoto, N giorni. Sul non misurato
  non allarma e non tocca la memoria di quanto copriva prima — **dichiara di essere
  cieco**, che è un'altra cosa e va saputa lo stesso.

## [0.40.11] — 2026-07-27

Il rilascio in cui **due regole scritte diventano controlli**. Nessuna funzione nuova per
chi usa il servizio: due cose che il progetto prometteva a parole e che nessun controllo
faceva rispettare.

> **La cosa che vale più dei due fix**: entrambi i controlli, la prima volta che sono
> stati eseguiti, hanno trovato un difetto **in sé stessi**. Uno era verde per costruzione
> — non poteva diventare rosso nemmeno volendo. *Un controllo che non si è mai visto
> fallire non è un controllo: è una riga di log con la faccia seria.*

### Corretto

- **La finestra di ripristino si accorciava in silenzio.** Lo script dei backup chiudeva
  dicendo «copie totali mantenute: 7» — un **conteggio**, mentre la promessa che quello
  script mantiene è in **giorni**. Il 27 luglio ha detto «7» quando i giorni erano tre, e
  poi ancora «7» quando erano due: non ha mai mentito e non ha mai detto niente. Ora dice
  **quanti giorni distinti** copre e da quando a quando, e avvisa se sono meno di sette
  spiegando come leggerlo.
- **E quel numero adesso lo guarda qualcuno.** Anche scritta giusta, quella riga finisce
  in un file di log dentro un container che nessuno apre. Il controllo giornaliero — lo
  stesso che già ogni giorno verifica se il servizio risponde — ora guarda anche la
  copertura e **avvisa su Telegram**. 🔑 Avvisa di una **regressione**, non di una finestra
  non ancora piena: dopo un'installazione nuova la copertura è 1, poi 2, poi 3, ed è
  normale — *un allarme che suona quando va tutto bene viene messo a tacere prima di
  servire davvero*. Quello che non è mai normale è che scenda sotto il massimo già
  raggiunto, perché a regime le copie si sostituiscono, non si perdono.
- **Un indirizzo pubblico nel repo, e nessun controllo che lo impedisse.** La regola era
  scritta — nessun indirizzo o nome della macchina, in nessuna forma, nemmeno in un
  esempio — e la applicavamo a mano. Un indirizzo è entrato dentro una nota che
  documentava una misura ed è rimasto visibile per otto ore. *Non è la macchina né la sua
  rete privata: è un ingresso pubblico e condiviso, e non dà accesso a niente.* Ora
  indirizzi pubblici e nomi di rete reali **fanno fallire la build**, con le esclusioni
  giuste: reti private, indirizzi nati apposta per la documentazione, e i bersagli di test
  dichiarati **uno per uno col perché** — *un controllo che grida al lupo viene spento.*

### Aggiunto

- **Il controllo sui backup ora si può provare**: `bash tools/backup.sh --prune-only`
  applica la rotazione senza scrivere 2,5 GB. Nove casi a risposta nota, e i tre nuovi
  presidiano il rendiconto — compreso quello che inganna il conteggio: sette file di un
  solo giorno.
- **Undici casi per il controllo sugli indirizzi**, metà dei quali contro i *falsi* rossi:
  un numero di sezione di una specifica (`§4.1.2.1`) somiglia a un indirizzo, e la
  dimensione di un file scritta all'italiana pure.

### Verificato

- Il controllo sugli indirizzi ora guarda anche i file **nuovi**, non solo quelli già
  registrati: prima rispondeva sul repo com'è invece che su come sta per diventare.
- Le esenzioni sono **per regola** e non più per file: un file esentato perché parla dei
  segreti non è più esentato anche dal resto. *Era esattamente il motivo per cui
  l'indirizzo è potuto restare dov'era.*

## [0.40.10] — 2026-07-27

Il rilascio in cui **le copie di sicurezza smettono di perdere giorni**. Nessuna
funzione nuova per chi usa il servizio: la macchina teneva sette copie e copriva tre
giorni, e nessuno poteva accorgersene perché il conteggio tornava.

> **La cosa che vale più del fix**: la finestra di ripristino si accorciava proprio nel
> giorno in cui qualcosa si rompeva. Ogni aggiornamento fa la sua copia; il 27 luglio la
> macchina è stata aggiornata quattro volte in una mattina perché c'era un guasto, e
> quelle quattro copie hanno occupato quattro dei sette posti, cancellando le notti dal
> 20 al 24. *L'evento che consuma i posti è lo stesso che rende quelle copie necessarie.*

### Corretto

- **Sette copie non erano sette giorni.** La rotazione teneva gli ultimi sette *file* e
  la riga accanto prometteva «7 giornalieri»: due unità di misura con lo stesso nome, che
  coincidono finché arriva una copia per notte — cioè sempre, tranne nel giorno storto.
  Ora se ne tiene **una per giorno, la più recente, per sette giorni distinti**. Per il
  giorno in corso la più recente è quella fatta subito prima dell'ultimo aggiornamento,
  che è esattamente ciò che serve per tornare indietro. *Il secondo livello — una copia a
  settimana — non poteva rimediare: ha la stessa larghezza del primo, sette giorni,
  quindi non lo estende, lo ricopre.*
  **Il disco non cresce di un byte**: stessi sette posti, stessi ~18 GB. Tenerne di più
  non era la strada — su quella macchina le copie sono già il 69% del disco occupato.

- **Una copia interrotta restava lì e sembrava buona.** Se la scrittura si fermava a metà
  — disco pieno, processo ucciso — rimaneva un file col nome giusto e il contenuto
  troncato, e la rotazione lo contava come la copia di quel giorno. Ora viene rimosso se
  la scrittura non arriva in fondo. *Residuo dichiarato: contro uno spegnimento brutale
  servirebbe scrivere su un nome provvisorio e rinominare alla fine.*

- **Una guardia fissa a difesa di dati che crescono.** Prima di aggiornare si controllava
  di avere 5 GB liberi, e le due copie che quell'aggiornamento scrive ne occupano circa 5.
  Il difetto non era la cifra: era che fosse **una costante**. Il giorno in cui una copia
  peserà il doppio, quella soglia direbbe di sì a un'operazione che non ci sta — e
  sembrerebbe verde fino a quel giorno. Ora si calcola dalla copia più grande presente e
  cresce da sola. Il vecchio valore resta come minimo assoluto.

- **Il backup notturno non aveva nessuna guardia di spazio.** Ora la stima dalla copia
  precedente e, se non ci sta, **rifiuta di scrivere invece di fallire a metà**. Al primo
  giro non c'è nulla da cui stimare e lo dichiara, invece di inventare una soglia.

### Aggiunto

- **Il primo controllo automatico sulla rotazione**, su sei casi costruiti di cui la
  risposta si conosce prima di eseguirli — compresi quelli che deve *lasciar passare*.
  Due dei sei hanno trovato difetti che nessuno cercava: su cartella vuota lo script
  usciva con un codice d'errore *dopo* aver finito il lavoro, e un nome di file
  illeggibile rubava davvero un posto alle copie vere. La rotazione è l'unico pezzo di
  vps1777 che cancella dati non rigenerabili, e fino a oggi non aveva una sola prova.
- `bash tools/backup.sh --prune-only` — applica la rotazione senza fare una copia nuova.
  È ciò che rende la rotazione provabile senza cifrare 2,5 GB.

### Verificato

- Due controlli non guardavano dove serviva: l'analizzatore degli script di shell non
  copriva la cartella dei test, e il lanciatore dei test Python non vede i file di shell —
  il nuovo controllo sulla rotazione sarebbe rimasto fermo sul disco con la build verde.
  Entrambi estesi.

## [0.40.9] — 2026-07-27

Il rilascio in cui **i controlli hanno controllato sé stessi**. Nessuna funzione nuova
per chi usa il servizio: quattro difetti nei controlli, e uno dei quattro nascondeva un
errore vero nella conservazione dei backup.

> **La cosa che vale più dei fix**: lo stesso controllo, eseguito in due posti, dava due
> verdetti diversi sullo stesso identico codice — verde qui, rosso nella build — perché
> «lo strumento X» non identifica uno strumento: identifica *una copia* di quello
> strumento, in *quel* posto, a *quella* versione. Ora è fissato per impronta, come tutto
> il resto.

### Corretto

- **Un controllo che approvava senza sapere.** Il passo che impedisce di modificare le
  migrazioni già pubblicate catturava il confronto con un «va bene comunque» in coda: se
  il confronto fosse fallito per un motivo vero, il risultato sarebbe stato vuoto e il
  passo avrebbe **approvato la modifica**. Ora, se non riesce a confrontare, si ferma e
  lo dice: *«non so dire se le migrazioni siano intatte, e "non lo so" non è "vanno
  bene"»*.
- **La soglia dell'analisi degli script abbassata al minimo** invece che alzata. Prima
  ignorava una categoria di segnalazioni *senza dire quali*; ora non tollera niente in
  silenzio, e le sette eccezioni che restano sono scritte nel codice una per una **col
  perché accanto**. *Una soglia alzata nasconde N cose e non dice quali; un'eccezione
  dichiarata è una cosa sola, con un nome e una ragione che il prossimo può contestare.*
  Fra queste, una era un difetto vero: una forma che *sembra* un se-allora-altrimenti e
  non lo è, nell'installer.
- **Lo strumento di analisi fissato per impronta.** Nella build era una versione, in
  locale un'altra, e le due davano verdetti diversi. Nessuna delle due sbagliava: erano
  due strumenti diversi con lo stesso nome, e niente lo diceva.
- **Il registro non si fida più di un commento.** Le sue prove cercano un testo dentro i
  file: se quel testo sopravviveva *solo in un commento*, la prova restava verde mentre
  il codice che doveva sorvegliare non c'era più — guardava la spiegazione, non la cosa.
  Verificato sul caso peggiore: cancellando una riga che protegge i cookie di Google e
  lasciandone il commento, prima passava, ora si ferma. Le prove che devono *davvero*
  vivere in un commento — quelle che tengono in vita una **ragione** — ora si dichiarano
  come tali.
- **Il ledger delle funzioni si accorgeva di ciò che nasce, non di ciò che cambia.**
  Quattro funzioni entrate oggi vivono dentro comandi e timer che esistevano già: non
  creando nulla di nuovo, erano invisibili al controllo automatico — ed è esattamente ciò
  per cui quel ledger esiste. Aggiunte; il buco resta scritto accanto a loro.

## [0.40.8] — 2026-07-27

Il rilascio che **porta gli strumenti dove servono**. Tre correzioni nate tutte dallo
stesso gesto — aggiornare davvero la macchina e guardare cosa succede, invece di
leggere il codice.

> La più istruttiva non è un fix ma una **cosa data per impossibile e misurata lo
> stesso**: il controllo che esce su Internet e rientra sembrava non potersi fare dalla
> macchina, perché la richiesta avrebbe girato su sé stessa. Misurata, esce davvero.
> *Un limite dedotto invece che misurato è un numero senza misura travestito da
> vincolo tecnico.*

### Dichiarato

- **La seconda metà di un rilievo che risultava chiuso** (`H56`). Prima di ogni
  aggiornamento la macchina prende una copia di sicurezza locale per poter tornare
  indietro. Una voce chiusa raccontava che da quella copia erano stati esclusi i cookie
  di Google: vero, ma era **un archivio su due**, e quello che resta è dodicimila volte
  più grande — circa 2,58 GB **in chiaro**, mentre gli stessi dati per l'altra strada
  viaggiano cifrati. *Il chiaro non è il difetto: quella copia serve al ripristino
  automatico, e cifrarla la renderebbe illeggibile proprio a chi deve usarla.* **Il
  difetto è che chi leggeva il registro concludeva che il problema fosse chiuso.**
  Misurato sulla macchina viva, non dedotto. La cura possibile — cifrare il disco — si
  fa sul disco e non nel codice: è una decisione di chi possiede la macchina.

### Aggiunto

- **Il controllo giornaliero esce su Internet e rientra** (`H51` c). Fino a ieri
  guardava la porta *sulla macchina*: con la porta viva e il tunnel pubblico caduto,
  per chi apre l'indirizzo il servizio è giù e nessun controllo lo direbbe. Ora la
  richiesta parte, esce davvero verso l'esterno e rientra dall'indirizzo pubblico.
  *Era stata data per impossibile — sembrava che dalla macchina la richiesta girasse
  su sé stessa: misurata, esce; la stessa richiesta all'indirizzo interno non
  risponde.* Provata sui tre esiti sulla macchina in produzione. **Non** entra nel
  cancello dell'aggiornamento, di proposito: quel cancello giudica ciò che
  l'aggiornamento può rompere, e un singhiozzo del tunnel farebbe tornare indietro
  una versione sana.

- **Le prove empiriche viaggiano col pacchetto** (`H51` d). Sono l'unico strumento che
  misura sul **sistema vivo** ciò che gli altri controlli verificano leggendo file — e
  restavano nel repo di sviluppo: sulla macchina andavano copiate a mano, quindi non
  c'erano. *Un controllo che per essere usato richiede un gesto manuale, nel giorno del
  guasto non esiste.* Settantadue kilobyte di script, nessuna dipendenza: il costo non
  era l'argomento.

### Corretto

- **Un aggiornamento non viene più abortito dal file che serve a raccontarlo**
  (`H55`). Il comando `vps1777 update` — quello che la documentazione consiglia —
  moriva a metà strada con un errore di programma se non riusciva a scrivere il file
  che i pannelli leggono per **disegnare la barra di avanzamento**. Trovato
  aggiornando davvero la macchina, non leggendo il codice: l'aggiornamento automatico
  gira con privilegi diversi da chi lancia il comando a mano, e lascia dietro un file
  che l'altro non può più riscrivere. **Rifiutarsi di installare qualcosa la cui firma
  non torna è giusto; rifiutarsi di riparare perché non si riesce a scriverne il
  resoconto non lo è.** Ora avvisa e prosegue — una volta sola, non a ogni passo — e
  quando può rimette il file nella disponibilità di chi userà il comando dopo.

## [0.40.7] — 2026-07-27

Il rilascio dei **controlli che non controllavano**. La `0.40.6` ha rimesso in piedi
il servizio; questa guarda i presìdi stessi e trova che alcuni non potevano vedere
ciò per cui esistevano — uno era verde per costruzione e nascondeva un difetto vero
nella conservazione dei backup.

> **La cosa più utile della giornata non è un fix, è una misura**: uno dei difetti
> che l'analisi esterna ha segnalato era **già scritto nel registro dal 4 luglio**,
> esatto, dentro un file che una pipeline controlla a ogni commit — e non era
> diventato codice per ventitré giorni, perché *nulla falliva se restava prosa*.
> Un audit che ri-scopre una tua nota «da fare» non ti dice una cosa nuova: ti
> misura quanto è vecchia.

### Aggiunto

- **Il servizio è controllato anche quando non si sta aggiornando nulla** (`H51` b).
  Il controllo che guarda la porta *da fuori* del container esisteva dalla `0.40.6`,
  ma girava solo durante un aggiornamento: un guasto arrivato in altro modo restava
  invisibile finché non apriva l'indirizzo una persona — che è precisamente com'è
  andata il 27 luglio, per un'ora e mezza. Ora la stessa domanda si fa **una volta al
  giorno**, dentro il controllo che già gira, e arriva un avviso quando il servizio
  smette di rispondere e un altro quando torna, **con la durata misurata fra i due
  istanti** — il numero che quel giorno nessuno aveva. Notifica i cambi di stato, non
  lo stato: un avviso che si ripete ogni giorno uguale si impara a ignorare.
- **La via d'emergenza `cosign` non si dimentica più da sola** (`H49` ③). Mettere
  `VPS1777_REQUIRE_COSIGN=0` nel `.env` sblocca una crisi ed è giusto che si possa
  fare — ma finora restava lì per sempre, riletta a ogni aggiornamento compreso
  quello automatico settimanale, e nessuno lo diceva. Ora il promemoria settimanale
  che già segnala i segreti da rinnovare segnala anche questa, con da quanti giorni
  è aperta, e la voce sparisce da sola appena la si toglie. **Non forza il ripristino
  della verifica**: la crisi che ti ha fatto aprire la via d'emergenza può durare più
  di un giorno, e richiuderla da soli ti chiuderebbe fuori mentre stai riparando.
  Era dichiarato nel registro dal 4 luglio come «da fare, non ancora implementato»:
  ventitré giorni di prosa esatta che non diventava codice perché nulla falliva se
  restava prosa.

### Corretto

- **Un difetto vero nella conservazione dei backup** (`H53`). Un file di backup col
  nome fuori formato non veniva scartato come previsto: si prendeva uno dei quattro
  posti riservati ai backup settimanali, buttandone fuori uno buono. Presente da
  sempre, e **segnalato dal primo giorno** dallo strumento di analisi degli script —
  che però in build girava con un pezzo in coda che ne buttava via il risultato.
- **Due controlli che non potevano fallire** (`H53`). Il passo che analizza gli script
  di shell era verde per costruzione; ora può diventare rosso, verificato rimettendo
  il difetto apposta. Il controllo di stile del Python guardava due percorsi su
  quattro: esteso a tutti, e fuori non c'era nulla di rotto — che è il motivo per cui
  la lacuna poteva durare tanto.
- **Il registro non poteva più dire di venire da una versione che non esiste.** Il
  campo che dichiara da quale versione vale ogni voce era l'unico che nessun
  controllo leggeva, e conteneva una versione mai rilasciata. Ora è verificato contro
  questo file. E ogni residuo dev'essere **nominato** in `SECURITY.md`, non solo
  contato: la tabella diceva dieci, il testo ne raccontava nove, e i conti tornavano.
- **Il file di test della CLI eseguiva 32 test su 39 quando lo si lanciava a mano**,
  uscendo `0`. I sette invisibili erano i più recenti. Corretto, e chiuso con un
  controllo che rilegge il file: se qualcuno ne aggiunge uno nel punto sbagliato,
  la build lo dice invece di tacere.
- **Il contratto dell'indicizzatore d'archivio copre i messaggi con contenuto
  dichiarato e vuoto**, la classe da cui veniva un divario di quasi settemila record.
  Il codice era già giusto: mancava il controllo che lo tiene giusto — e la fixture
  di prima passava verde sulla stessa regressione.
- **Il documento di sicurezza diceva una cosa non più vera** su sé stesso: sosteneva
  che il controllo della raggiungibilità «qualcuno deve lanciarlo» e che «lo stesso
  guasto passerebbe di nuovo». Falso dalla `0.40.6`. Il registro lo sapeva, il
  documento no, e nessun controllo poteva accorgersene — verifica che un rilievo sia
  *nominato*, non che la frase dica il vero.

### Dichiarato

- **Un rischio che il registro copriva solo di sponda** (`H54`). Il gateway monta
  cinque credenziali, e c'era una voce **chiusa** su questo terreno — ma chiudeva una
  lacuna *nella documentazione*, non il rischio: chi cercava cosa resta scoperto non
  trovava nulla. Misurato, il numero giusto è **uno, non cinque**: quattro di quelle
  credenziali sono del gateway stesso, e chi prende il gateway le ha già. Il token del
  bot no — quello serve a **parlare come il bot**, anche fuori da qui. Non è risolto:
  è scritto con lo stato che lo dice, perché la difesa possibile costa un pezzo in più
  da mantenere ed è un baratto che decide chi possiede la macchina.

## [0.40.6] — 2026-07-27

Rilascio di riparazione, e la parte che conta non è la riparazione. La `0.40.5`
chiudeva un buco reale e **ha reso il servizio irraggiungibile da Internet per
un'ora e ventotto minuti** — mentre tre controlli indipendenti davano verde.

> **Rettifica interna al rilascio**: la prima stesura di questa voce diceva «un'ora
> e quaranta». Il numero era **dedotto**, non misurato — preso dall'ora di partenza
> dell'aggiornamento e dall'ora in cui stavamo scrivendo, che non sono gli estremi
> del guasto. Gli istanti reali (`05:56:13Z` → `07:24:03Z`) danno **1h27m50s**.
> Corretto perché un numero senza la sua misura è esattamente il difetto che questa
> versione documenta.

### Corretto

- **Il servizio torna raggiungibile, senza riaprire il buco che la `0.40.5`
  aveva chiuso.** Tolta al gateway l'ultima rete non-interna che aveva, era
  rimasto solo su una rete `internal: true` — e **da una rete interna una porta
  non si può pubblicare**: Docker accetta l'istruzione `ports:` e non la applica,
  senza dirlo. Il tunnel bussava a una porta dove non c'era nessun processo in
  ascolto. Ora il profilo Tailscale usa una rete propria in cui **il traffico in
  ingresso passa e quello in uscita no** (il `masquerade` è spento: i pacchetti
  verso Internet partono con un indirizzo privato e non tornano indietro).
  Misurato sui due esiti, su due versioni di Docker, e poi sul sistema vivo dopo
  l'applicazione: porta pubblicata, risposta dall'host, risposta da fuori
  attraverso il tunnel, uscita verso Internet in timeout — e la controprova che
  da un altro container la stessa uscita riesce, senza la quale un timeout non
  distingue un blocco mirato da una rete guasta.
- **Il controllo di salute dell'aggiornamento guarda anche da fuori.** È il
  motivo per cui il guasto è passato: tutte le sonde interrogavano il gateway
  **dall'interno del suo container**, dove la porta risponde sempre — anche
  quando dall'esterno non esiste. Il container risultava sano, il comando che
  mostra la configurazione mostrava la porta (dice cosa è *dichiarato*, non cosa
  Docker riesce ad applicare), e il cancello dell'aggiornamento ha dato via
  libera: **per questo non è scattata la marcia indietro automatica**. Ora c'è
  anche una sonda che guarda la porta dall'host. Fallisce solo con una prova
  positiva del guasto — «non ho misurato» non è «è rotto», perché qui un falso
  allarme provocherebbe un ritorno indietro non necessario — e con Caddy o
  Cloudflared, dove a ricevere il traffico è il proxy, si dichiara non
  applicabile invece di accusare.

### Aggiunto

- **Una prova che misura la porta dal lato da cui il guasto si vede**
  (`tools/prove-empiriche/prova-7`): verifica dall'host che la porta sia
  pubblicata **e** che risponda, e distingue «non applicabile» da «passata»
  uscendo con un codice diverso. È stata provata sui due esiti prima di essere
  dichiarata utile: verde sul servizio vero, **rossa su un container rotto
  apposta**. Delle sette prove è per ora l'unica di cui si sappia che sa
  diventare rossa.
- **Il registro dei rilievi ha una voce nuova, `H51`**, che non nasce da una
  lettura ma da un guasto: *i controlli di salute sondano dal lato in cui il
  problema non si vede*. Resta dichiarata parziale, con i tre residui scritti:
  nessun controllo periodico, la sonda non attraversa il tunnel, e le prove
  empiriche non entrano ancora nel pacchetto di aggiornamento.

### Nota per chi aggiorna

Nessuna migrazione, nessun segreto nuovo. Chi usa il profilo Tailscale ottiene
una rete Docker nuova (`funnel`) e il gateway ricreato una volta. Chi usa Caddy
o Cloudflared non cambia nulla — **e su quei due profili il gateway ha ancora
l'uscita verso Internet**: `H50` resta parziale per loro, ed è scritto invece che
taciuto, perché la rete che userebbe la stessa cura è quella su cui Cloudflared
deve poter uscire per funzionare.

### Rettifica alla nota della `0.40.5`

Quella voce diceva: «Verificato eseguendo `docker compose config` su tutti e tre
i profili». Era vero e **non bastava**: quel comando riporta ciò che è
dichiarato, non ciò che Docker riesce ad applicare, e infatti mostrava la porta
mentre il servizio era giù. Aver eseguito uno strumento non è aver misurato un
effetto.

## [0.40.5] — 2026-07-26

Chiude il secondo dei due difetti che il ciclo di audit aveva **misurato** sul
sistema vivo invece di dedurlo dai documenti: il gateway — il solo servizio
esposto su Internet, e quello che monta i cinque secret — aveva un'uscita
verso qualunque host. Ora non ce l'ha.

### Corretto

- **Il gateway non esce più su Internet.** Stava sulla rete `ingress`, che è un
  bridge non-`internal`: aveva quindi una via d'uscita NAT verso qualsiasi
  destinazione — verificato con un socket aperto dall'interno del container, non
  dedotto da una lettura. La rete non è più dichiarata nel compose di base: la
  ri-mette il profilo che ne ha bisogno (Caddy e Cloudflared lo facevano già da
  sé; col profilo Tailscale il gateway è raggiunto da una porta pubblicata su
  loopback e non le serve). Verificato eseguendo `docker compose config` su
  tutti e tre i profili: col profilo Tailscale la rete `ingress` non viene
  nemmeno creata, perché nessun servizio la usa.
- **Il pannello non chiama più «guasto» una cosa che è una scelta.** Il pulsante
  «Ricontrolla adesso» interrogava GitHub dal gateway e ora non può più: senza
  un rimedio, avrebbe mostrato un errore di rete indistinguibile da un
  malfunzionamento. Il messaggio dice che non è un guasto e che l'avviso di
  aggiornamento continua ad aggiornarsi da solo — senza affermare quale delle
  due cause sia, perché il gateway non può distinguere «non ho rete» da «GitHub
  non risponde», e sceglierne una sarebbe inventare una diagnosi.
- **Il verdetto sugli aggiornamenti porta la propria età.** Diceva «Sei alla
  versione più recente» al presente, con la data dell'ultimo controllo stampata
  sotto in grigio: le due righe insieme dicevano il vero, la prima da sola no —
  ed è quella che si legge. Il controllo gira una volta al giorno, quindi quel
  verdetto poteva avere fino a un giorno. Ora l'età è dentro la frase, e oltre
  le 26 ore cambia significato: non «dato vecchio» ma «il controllo automatico
  potrebbe non essere attivo», col comando per verificarlo. Sono due condizioni
  diverse e finora erano lo stesso verde.

### Aggiunto

- **La logica che decide cosa legge l'amministratore ora ha dei test.** Nessuno
  dei test del gateway importava `admin.py` — non può, tira dentro starlette e
  pydantic mentre la CI gira i test senza dipendenze pesanti: tutta quella
  logica viveva dove nessun controllo la guardava. La decisione è stata estratta
  nel modulo puro accanto (`admin_core`, che esiste per questo e lo dichiara),
  con dieci test nuovi e le rispettive controprove — mutando la soglia e il
  confronto di versione, i test falliscono.

### Nota per chi aggiorna

Nessuna migrazione, nessun segreto nuovo. **Dopo questo aggiornamento il
pulsante «Ricontrolla adesso» del pannello smette di funzionare**: è
intenzionale, ed è il prezzo di un gateway che non parla con Internet.
L'avviso di aggiornamento resta e si rinfresca da sé una volta al giorno dal
controllo che gira sull'host, che la rete ce l'ha; la pagina ora dice
esplicitamente quanto è vecchio quel controllo.

## [0.40.4] — 2026-07-26

Rilascio di allineamento: la `0.40.3` è stata taggata su uno stato la cui CI
non era mai passata al verde, e i tre commit che l'hanno riportata verde sono
finiti **dopo** il tag, fuori dalla release. Nessun servizio ne era toccato —
il bundle runtime non contiene nessuno dei file corretti, quindi l'artefatto
installabile della `0.40.3` è identico a quello che sarebbe uscito dallo stato
verde — ma il sorgente al tag `v0.40.3` fallisce il proprio controllo del
registro, e per un progetto il cui valore dichiarato è «il registro presidia
le garanzie» quella incoerenza vale un rilascio.

### Corretto

- **`SECURITY.md` combacia col registro** (50 rilievi, 41 chiusi, 2 accettati:
  i numeri erano fermi al dossier originario di 43 mentre il ciclo di audit ne
  ha aggiunti 7 legittimi). Il gate `check_findings.py` è verde di nuovo, e la
  sua àncora ora **dichiara la propria provenienza** invece di portare numeri
  nudi: chi la sposta deve nominare le voci che aggiunge.
- **`ruff` è pinnato** (`0.15.22`). Era l'unico strumento non pinnato di un
  repo che pinna le action per sha e le immagini per digest: si è aggiornato
  da solo a `0.16.0` e ha bocciato con 181 rilievi codice identico a quello
  verde di sei giorni prima. Un linter che cambia versione da sé è un gate che
  cambia contratto senza un commit.

### Aggiunto

- **La release non parte più da uno stato che non passa i propri controlli.**
  Il job `guard` di `release.yml` verifica che la CI del commit taggato sia
  conclusa in `success` prima di costruire e firmare: fallita → release
  fermata con un messaggio che dice cosa fare; ancora in corso → attende fino
  a 15 minuti (il caso legittimo di tag e branch pushati insieme). Chiude la
  seconda metà di `H24`: la firma cosign certifica **da quale workflow** viene
  un artefatto, non che quello stato fosse in regola — e finora niente lo
  verificava. Questo rilascio è la sua prima esecuzione reale.

### Nota per chi aggiorna

Nessuna migrazione, nessun segreto, nessun cambiamento di comportamento nei
servizi: chi è già sulla `0.40.3` non ha nulla di rotto da riparare. Restano
valide la nota sulla potatura degli snapshot e il residuo dichiarato in `H50`
(l'uscita Internet del gateway) della `0.40.3` qui sotto.

## [0.40.3] — 2026-07-26

Prima release nata da un ciclo di audit con misure sulla macchina viva (cinque
tornate: lettura del codice → verifica indipendente → prova empirica → fix →
gate incrociato, tre sessioni che si controllano a vicenda). I due difetti che
corregge non sono stati trovati leggendo: sono stati **misurati** su una
installazione di produzione, e uno dei due esisteva da sempre senza che nessun
documento mentisse.

### Corretto

- **La retention degli snapshot pre-update ora scatta davvero.** La potatura a
  72h viveva solo nello step finale di un update *riuscito*: con update più
  rari della finestra, non scattava mai — misurato sul vivo: 8 snapshot non
  cifrati, ~14,5 GB, fermi da 6 giorni. Ora `cmd_check` pota **a ogni giro del
  timer giornaliero**, prima del fetch da GitHub (funziona anche a rete rotta),
  e protegge **sempre** lo snapshot più recente (`keep=snapshot_latest`, non
  `keep=None`): il punto di ripristino della versione in esecuzione sopravvive
  a qualunque età. Senza quella protezione — trovato al quinto giro di audit,
  sul diff del fix stesso — il primo check dopo questo rilascio avrebbe potato
  *tutti* gli snapshot, incluso quello a cui tornare se la versione corrente
  si rivelasse rotta. Anche la rollback-routine ora passa `keep=snap`: il
  ripristino non cancella lo snapshot che gli serve.
- **Il fail-open della firma cosign non è più silenzioso.** Con
  `VPS1777_REQUIRE_COSIGN=0` e una release senza `.sig`/`.pem`, il bundle
  veniva installato senza verifica **e senza dirlo**. La scelta resta possibile
  (è l'ultima spiaggia dichiarata, non un bypass), ma ora produce un avviso
  esplicito nel log — e la nota va detta intera: quell'interruttore in `.env` è
  **persistente**, vale per tutti gli update futuri finché non lo si rimuove.
- **`setup.sh` allinea l'hardening host agli altri due installer.** Installava
  lo stack senza `unattended-upgrades` né `fail2ban`, che `deploy.sh` e
  l'installer web applicano da sempre: terza incarnazione dello stesso blocco,
  ora presente in tutti e tre i percorsi. E abilita `auto-update.timer` dalla
  feature dichiarata (`VPS1777_FEATURES`), come gli altri.

### Aggiunto

- **`tools/prove-empiriche/` — sei prove eseguibili sul sistema vivo**, con
  exit code a tre stati (0 regge · 1 non regge · 2 non misurabile, mai
  confuso con un verde). Nate dal ciclo di audit e già temprate sul campo: le
  prime tre hanno prodotto un falso PASS (script troncato via stdin di
  `docker exec`) e un falso FAIL (`expose` scambiato per `ports`), corretti
  misurando di nuovo. La prova-4 (snapshot) confronta ciò che il codice
  proteggerebbe con la **versione in esecuzione** letta da una fonte esterna
  ai dati giudicati: sa dire di no anche al codice che presidia.
- **`CODEOWNERS`**: le modifiche a `security/` chiedono la review del
  proprietario. Da solo non impone nulla — lo impone una branch protection, e
  il registro (`H24`) dichiara esattamente questo limite invece di tacerlo.

### Nota per chi aggiorna

Nessun segreto nuovo, nessuna migrazione. **Al primo check giornaliero dopo
questo aggiornamento, gli snapshot pre-update più vecchi di 72h vengono potati
— tranne il più recente, che resta come punto di ripristino.** Sulla macchina
di riferimento: 7 su 8 rimossi, ~12 GB liberati, **non recuperabili** (erano
copie di update riusciti del 20/07). Chi vuole conservarne uno come campione
lo copi fuori da `backups/pre-update/` prima del primo check.

Resta aperto, misurato e dichiarato nel registro (`H50`): il gateway ha
un'uscita reale verso Internet, che serve al solo «Ricontrolla adesso» del
pannello (l'avviso di aggiornamento vero lo scrive il timer dell'host, e
chiudere l'uscita non lo toccherebbe — il costo reale è un refresh manuale
che smette di funzionare e un avviso che può invecchiare fino a 24h). La
scelta del proprietario è tenerla aperta **per ora**; le tre soluzioni
candidate — rete, intent per il bottone col pattern collect→apply già in
casa, allowlist — sono documentate nella voce di registro, in attesa del
prossimo round di audit.

## [0.40.2] — 2026-07-21

Due difetti trovati **dopo** aver taggato la 0.40.1, entrambi da chi non aveva
scritto il codice, entrambi registrati prima di essere corretti.

### Corretto

- **«Manca» e «c'è ma non si legge» non sono più la stessa cosa.** Un segreto
  integro ma illeggibile (permessi, ACL, mount, symlink rotto) veniva segnalato
  come «manca o è VUOTO», e il rimedio suggerito — un comando con `>` — lo
  avrebbe **troncato**: la riparazione distruggeva il segreto che doveva
  salvare. Ora i casi sono tre (assente / vuoto / non leggibile) con tre rimedi
  distinti, e per l'illeggibile il messaggio indica `ls -l` e `chmod`, mai una
  ridirezione. La distinzione usa il dato che il codice aveva già, invece di
  enumerare le cause: una lista di cause sarebbe stata incompleta dal primo
  giorno.
- **Lo `stage-check` valida gli stessi file compose che lo stack monta.** Ne
  leggeva due (base + ingress) mentre il comando reale ne monta anche uno per
  ogni feature attiva, e `backup` lo è di default: un controllo verde su un
  sottoinsieme non dice nulla sull'insieme che verrà usato. Non è un refactor —
  **cambia cosa viene validato**: un overlay di feature con un errore di
  sintassi, che prima passava e faceva fallire l'avvio dopo il punto di non
  ritorno, adesso ferma l'aggiornamento mentre è ancora annullabile.

### Nota per chi aggiorna

Nessuna azione richiesta, nessun segreto nuovo, nessuna migrazione.

**Questo aggiornamento è stato la prima prova reale del pre-flight introdotto
nella 0.40.1 — ed è avvenuta: 21/07, verde.** Fallimento controllato su una
macchina viva, lanciando il servizio di aggiornamento automatico (non il comando
da terminale, che gira in un ambiente diverso da quello reale). Il registro di
sistema mostra la sequenza nell'ordine che il fix prometteva: l'avviso sulla
configurazione attuale *prima* del download, il blocco sulla release in arrivo
*dopo* — e la cartella degli snapshot rimasta a zero, cioè il backup non è mai
partito. Lo stack è rimasto in salute per tutta la prova e i dati non si sono
mossi di una riga.

Il testo qui sotto è come era stato scritto prima della prova, e si lascia:
prometteva una verifica e la verifica c'è stata.

**Questo aggiornamento è la prima prova reale del pre-flight introdotto nella
0.40.1.** Non lo era la 0.40.1: là a orchestrare era ancora la CLI precedente,
col controllo vecchio, che si ferma prima di arrivare al nuovo. È solo
aggiornando *da* una 0.40.1 già installata che il codice nuovo decide davvero —
e si vede la differenza di severità fra il controllo sulla configurazione
attuale (avviso) e quello sulla release in arrivo (fatale).

## [0.40.1] — 2026-07-20

Patch, e una sola cosa: **il pre-flight dei segreti guardava la configurazione
sbagliata**. Il primo aggiornamento alla 0.40.0 è fallito per questo — lo stack
non è partito, l'health-gate è andato rosso, il rollback automatico ha
funzionato e nessun dato è stato toccato.

### ⚠️ Rettifica di quanto dichiarato nella 0.40.0

Là sotto si legge: «*l'update ora ha un pre-flight che si ferma se manca*».
**Non era vero**, ed è il caso più istruttivo di questa release: il controllo
esisteva, girava, era verde — e leggeva il compose **installato**, mentre quello
della release arriva col bundle uno step dopo. Quando girava, il file che
avrebbe dovuto controllare non era ancora sul disco. Ogni parola di quella frase
era vera della riga di codice; la protezione promessa non esisteva. Il difetto
non era nella logica ma nella **posizione**, ed è per questo che, letta da sola,
la funzione sembrava corretta a tutti.

### Cambiato

- **Il controllo fatale ora sta dopo il fetch e dopo il self-update della CLI**
  (step 6-bis) e legge i compose **del bundle**, cercando i file in `secrets/`
  del repo. La posizione non è dopo il self-update per comodità: prima, sarebbe
  il parser della release *N* a leggere il compose della *N+1*, e un cambio di
  formato del blocco `secrets:` impedirebbe di installare proprio la release che
  contiene il parser capace di leggerlo. Fallendo dopo, invece, si resta con CLI
  nuova e stack vecchio — uno stato che si ripara **rilanciando l'update**, e
  che è comunque l'esito normale di ogni rollback riuscito.
- **Il controllo sulla configurazione attuale resta, come avviso**: dice che la
  rete di *rollback* è bucata, e non ferma l'aggiornamento. Se lo fermasse, una
  release che rimuove un segreto già cancellato sarebbe l'unica installabile.
- **Il rimedio suggerito non può più fabbricare un guasto peggiore.** Prima
  consigliava `bash setup.sh`, che su una macchina viva è l'installatore
  completo. Ma toglierlo non bastava: i segreti non hanno tutti la stessa natura,
  e un `openssl rand` applicato a un token Telegram o all'hash bcrypt della
  password admin produce un file **pieno e sbagliato** — il controllo tornerebbe
  verde, lo stack partirebbe, e il guasto si vedrebbe solo all'uso. Ora il
  comando compare **solo sotto il segreto a cui si applica**.
- **Guarda tutti i compose che lo stack monta**, non solo quello base: l'overlay
  di ingress (`cloudflared` dichiara un segreto) e quelli delle feature attive.
- **Un file con solo spazi o un a capo conta come vuoto** (prima `st_size == 0`
  lo lasciava passare: 1 byte è "pieno" per il codice e vuoto per chiunque).
- **Un bundle senza `compose.yaml` si ferma** invece di rispondere "tutto a
  posto": «non ho trovato il file» non è «non c'è niente da segnalare».
- **«Mancano tutti i segreti» viene riconosciuto per quello che quasi sempre è**:
  non un guasto, ma una radice sbagliata — e lo dice.

### Aggiunto

- La suite `tools/tests/` **gira in CI**. Era l'unica del repo che nessun
  workflow lanciava: dieci test verdi sul componente che esegue gli
  aggiornamenti in produzione, che non avevano mai protetto nulla.

### Nota per chi aggiorna

Nessuna azione richiesta, nessun segreto nuovo, nessuna migrazione. Se
l'aggiornamento alla 0.40.0 era stato completato a mano creando
`archive_desc_secret`, resta valido.

**Fin dove è stato verificato, e fin dove no.** Questo fix è provato sulla
funzione (banchi in directory temporanee, tre banchi indipendenti) e in CI —
**mai su una macchina vera**. Nessuno ha ancora osservato l'ordine reale degli
step durante un aggiornamento vero, né il fatto che al primo aggiornamento il
controllo nuovo può scattare solo dopo il riavvio della CLI. Quindi:
**l'aggiornamento a questa versione è anche la sua prima prova end-to-end.** Se
fallisce, la rete è il rollback automatico — la stessa che ha funzionato il
20/07 senza toccare un dato. Lo diciamo perché è precisamente la distanza — fra
«i test passano» e «la macchina si aggiorna» — in cui era caduta la 0.40.0: una
release che tace su cosa non ha provato si legge come se avesse provato tutto.

**Difetto noto e non corretto**: lo `stage-check` (step 8) legge due file
compose, mentre lo stack ne monta anche uno per ogni feature attiva (`backup`
lo è di default). Stessa forma del difetto riparato qui, superficie diversa;
sistemarlo avrebbe voluto dire due cose in una release. Registrato con data di
revisione nel ledger delle funzioni.

## [0.40.0] — 2026-07-20

Minor e non patch: l'indexer cambia *cosa* legge, i DB cambiano *schema*, e nasce
un canale di scrittura fra due servizi. Chi legge questa storia fra sei mesi deve
vederlo dal numero.

### ⚠️ Chi aggiorna deve sapere queste quattro cose

1. **Nuovo segreto `archive_desc_secret`.** Il canale `set_description` non riusa
   `gateway_secret` di proposito: quello apre anche `/internal/nlm/*` (stato e
   installazione dei profili NotebookLM), e una funzione che scrive un campo di
   testo non deve portarsi dietro quel potere. `setup.sh` lo genera; l'update ora
   ha un **pre-flight** che si ferma se manca, invece di lasciar fallire lo stack
   con un sintomo che sembra una release rotta. Un file **vuoto** conta come
   mancante: con un segreto vuoto lo stack parte e il canale resta muto, cioè un
   difetto di provisioning travestito da bug della feature.
2. **Migrazione di schema al primo ingest** su ogni DB esistente: colonna
   `ts_source` su `messages` e tabella `revisions`. Trasparente e verificata sul
   dato preesistente; `ts_source` non è indicizzata in FTS, quindi non comporta un
   rebuild dell'indice.
   I valori sono **tre**: `messaggio` (istante reale), `data-export` (data della
   *fotografia*, non del contenuto) e **`ignoto`** — che riceve tutto ciò che
   esisteva prima della 0.40.0, perché su un DB precedente **il regime non è
   ricostruibile a posteriori**. Dichiararlo `messaggio` sarebbe stata
   un'asserzione mai verificata: misurato sul bundle di riferimento, **140.476
   righe su 221.514 con `ts` pieno non sono conversazioni** — sono log e documenti,
   il cui `ts` è il timestamp del file. È anche il motivo del punto 3: gli
   `ignoto` devono passare il filtro.
3. **Il `newest` si calcola in NEGATIVO**: `MAX(ts) WHERE ts_source <> 'data-export'`,
   **non** `= 'messaggio'`. La forma positiva escluderebbe le righe migrate
   (marcate `ignoto`, perché il loro regime non è ricostruibile a posteriori) e
   restituirebbe una data troppo vecchia. Chi tocca `db_info` non riscriva la
   forma positiva: è dimostrata rotta, e c'è un test che lo prova.
4. **Lo sniff cambia i conteggi dei prossimi ingest** — 826 file promossi da
   "non-testo" a documenti sul bundle di riferimento. Chi confronta i numeri
   prima/dopo deve sapere perché ballano: non è una regressione, è che prima non
   li leggevamo.

### Aggiunto
- **Sniff del contenuto nell'ingest.** La classificazione dei file era per
  *estensione*: un'etichetta, non una misura. Sul bundle reale, 826 dei 2.633
  censiti «non-testo» sono testo pieno — appunti senza estensione, todo, script,
  Dockerfile, `.cjs/.proto/.service/.xsd/.ndjson`. Ora si guardano i primi 4 KB,
  con criterio conservativo (un byte NUL chiude la questione, serve UTF-8 valido e
  ≥90% di caratteri stampabili): meglio una lapide di troppo che spazzatura binaria
  nell'indice full-text. I promossi sono marcati `[testo-sniffato]`.
- **Tabella `revisions`.** `messages` ha chiave primaria su `uuid` e si scrive con
  `INSERT OR REPLACE`: se lo stesso identificatore tornava con contenuto diverso,
  l'ultimo vinceva e il primo spariva **senza traccia**. Non è teorico — le voci
  `memory:*` sono slot riscrivibili. Finora le versioni sopravvivevano solo perché
  stavano in DB separati: la comparabilità degli snapshot era un *accidente della
  topologia*, non una proprietà. Ora è struttura. La ricerca continua a vedere
  l'ultima versione: nessuna API cambia.
- **`POST /internal/archive/description`** — il tool MCP `set_description`
  inoltra qui invece di aprire il DB. Rete interna, segreto dedicato
  constant-time, nome del DB in whitelist col percorso composto dal gateway, cap
  di lunghezza, rifiuto dei caratteri di controllo, audit di ogni scrittura. Ogni
  rifiuto risponde **404 e mai 403**: un 403 confermerebbe l'esistenza della rotta.
- **Pre-flight dei segreti nell'update**, che legge l'elenco *dal compose* e non da
  una lista nel codice — una lista andrebbe aggiornata a ogni segreto nuovo, ed è
  esattamente la dimenticanza che il controllo previene.

### Corretto
- **`set_description` non falliva più silenziosamente.** Il tool si dichiarava
  «l'unica scrittura ammessa da questo layer» mentre il suo container monta il
  volume in sola lettura per scelta deliberata: due dichiarazioni entrambe vere,
  ognuna nel suo file, che insieme mentivano. Chi lo chiamava riceveva
  `attempt to write a readonly database`.
- **Le voci senza `ts` erano invisibili ai filtri temporali** — un intero namespace
  saltato in silenzio da `since=`. `ts_source` distingue un istante *reale* da una
  *data di fotografia*, così chiudere quel buco non ne apre uno opposto: una
  memoria di maggio fotografata a luglio non «è successa a luglio».

## [0.39.4] — 2026-07-20

### Il volume dello spool nasce con l'owner giusto

Terzo e ultimo anello del caso «upload 2,6 GB»: `TMPDIR=/var/lib/uploads` c'era
(v0.39.3) ma il volume nuovo, creato da Docker, era `root:root` — e `tempfile`
scarta IN SILENZIO una tempdir non scrivibile, ripiegando sulla tmpfs `/tmp`
(che l'upload saturava: stesso 500 di prima, altra causa). Un volume vuoto al
primo mount eredita owner/permessi dal path dell'IMMAGINE: ora il Dockerfile
crea `/var/lib/uploads` chown-ato ad `app`, come già `/var/lib/gateway`. Sulle
installazioni esistenti l'owner è già stato corretto a mano sul volume (persiste);
questa release rende giusto ogni deploy futuro.

## [0.39.3] — 2026-07-20

### La pagina Archive regge gli upload giganti

L'upload del bundle da 2,6 GB moriva con un 500: `/tmp` del gateway è una tmpfs
in RAM (rootfs immutabile, H43) e Starlette vi spoola i multipart — 92 MB
passavano, 2,6 GB la saturavano («No space left on device»). Nuovo volume
`gateway-uploads` montato su `/var/lib/uploads` + `TMPDIR` puntato lì: lo spool
va su disco, la tmpfs resta per il resto. Il volume è usa-e-getta e resta fuori
dal backup. Il tetto applicativo (4 GB, v0.39.0) ora è raggiungibile davvero.

## [0.39.2] — 2026-07-20

### Il container backup non dipende più da DOVE lanci l'update

`compose.ops.backup.yaml` montava `${PWD}:/vps1777` — un'espansione d'ambiente,
cioè la cwd del CHIAMANTE, non il repo. `vps1777 update` lanciato da `/root`
montava `/root` sul container: «backup-container-setup.sh: no such file», compose
up fallito, e l'auto-rollback rifalliva allo stesso modo (visto dal vivo, oggi).
`--project-directory` non salva le espansioni d'ambiente; salva i path RELATIVI:
il mount ora è `.:/vps1777` e si risolve sempre rispetto al repo.
Workaround per chi è su ≤0.39.1: `cd /home/vps1777/vps1777 && vps1777 update`.

## [0.39.1] — 2026-07-20

### La pagina Update sa ricontrollare

Caso vero: release v0.39.0 pubblicata alle 08:36Z, ultimo check del timer alle 05:43Z
→ la pagina diceva «sei alla versione più recente» per ore, senza modo di forzare il
refresh (il timer gira una volta al giorno). Nuovo bottone **«↻ Ricontrolla adesso»**
(`POST /admin/update/check`): il gateway fa il GET a GitHub e rinfresca
`update_status.json` — con la stessa guardia anti-regressione della CLI (la «latest
nota» non regredisce mai su una risposta stantia della cache). Il check è innocuo
(niente Docker, niente privilegi): l'update vero resta collect→apply della CLI host.
Suite gateway: **155 passed**.

## [0.39.0] — 2026-07-20

### Archive ingerisce il bundle di Recupero Sessioni — e i doppioni raccontano dove sono stati

Il difetto scoperto (upload reale di Neo, 2,6 GB): il bundle «scarica tutto» dell'app
locale di recupero sessioni moriva sul tetto upload da 1 GB — e anche sotto il tetto
NON era un formato riconosciuto: cadeva nel fallback zip-di-documenti che indicizza
solo i `.md/.txt`, ignorando **in silenzio** 1.476 sessioni e 17.851 log MCP.

**Estrattore dedicato** (`_iter_bundle_zip`, riconoscimento `MANIFEST.json`+`sessions/`):
sessioni → conversazioni; log MCP → documenti chunked (`mcp-log:<server>`); workfiles-testo
→ documenti col path cercabile; i `.jsonl` dentro workfiles → sniff sul contenuto
(sessione CC / log / dati). Whitelist `_DOC_ZIP_EXTS` allargata al **codice** (py/sh/js/
dart/… markup, config) — vale anche per il fallback zip generico.

**Tabella `sightings(uuid, source)`** — i doppioni collassano in `messages` (la ricerca
non deve restituire dieci copie) ma ogni copia registra DOVE è stata vista: «questo file
prima era in una cartella, poi in un'altra» diventa un `GROUP BY`, non un ricordo.
I **binari** dei workfiles (zip/db/dill/so/immagini) non entrano nell'FTS ma lasciano
una lapide ciascuno in `skipped` (reason=`non-testo`, detail=path): l'inventario del
materiale non-indicizzato resta interrogabile. Tetti: archivio decompresso 2→16 GB,
upload 1→4 GB.

Verificato (locale): suite **48 passed**; bundle 254 MB → 111.137 record in 31 s,
91.461 in tabella (73.612 = previsione esatta del MANIFEST); bundle 2,6 GB con
workfiles → **376.706 record in 79 s, 61.100 uuid avvistati in 2+ path, 2.633 binari
censiti, zero crash**; tokenizer sul DB nuovo: `count(C++)=769 ≠ count(C)=7.807`.

## [0.38.0] — 2026-07-17

### L'installer allestisce TUTTO — niente più feature perse in silenzio

Il difetto scoperto: un reinstall (o un update) lasciava cadere gli opt-in `ops.*`
**in silenzio** — l'auto-install (Watchtower) e persino il backup notturno sparivano
senza un errore, perché lo "stato voluto" viveva solo nei `--profile` digitati a mano,
effimeri, mai catturati. Radice: nessun posto che l'installer legge *dichiarava* cosa
deve girare; il divario fra dichiarato e reale non aveva un guardiano.

**Stato feature dichiarato** (`VPS1777_FEATURES` in `.env`, default `backup,autoupdate`),
letto dove si costruisce OGNI comando compose (`vps1777.py:compose_cmd`): install, update
e rollback riproducono SEMPRE le stesse feature. Un update non spegne più il backup; un
reinstall lo riaccende senza doverlo ricordare. Stato autoritativo: una feature tolta si
spegne.

**Auto-update SICURO** — le unit `systemd/vps1777-auto-update.{service,timer}` lanciano
`vps1777 update --yes` (backup + firma cosign + migrazioni + health-gate 180s + auto-rollback),
timer settimanale. È il rimpiazzo *automatico e gestito* che al declassamento di Watchtower
(giugno) non fu mai costruito — Watchtower (`ops.autoupdate`) resta opt-in e in conflitto,
mai il default.

**L'installer fa tutto** (`deploy.sh` + `installer/engine.py`): al primo install accende
backup + timer, imposta la chiave age del backup (genera la coppia SUL PC, manda alla VPS
solo il recipient pubblico; oppure `AGE_RECIPIENT=…`), e stampa un **referto post-install**
(`backup ON · auto-update ON · portainer OFF · age OK/manca`) — l'assenza *parla*, non si
scopre dopo mesi. Corretta anche una divergenza: `unattended-upgrades`+`fail2ban` erano solo
nel web-installer, ora anche in `deploy.sh`.

Fix di regressione (preso dai test): `watchtower` ha file (`compose.ops.watchtower.yaml`)
≠ profilo (`ops.autoupdate`) — derivare il file dal profilo referenziava un file inesistente.

Verificato: `test_vps1777` **10 passed** (+2: stato dichiarato, fix watchtower); `deploy.sh`
`bash -n` ok; `engine.py`/`vps1777.py` compilano.

## [0.37.4] — 2026-07-17

### Il tokenizer che collassava — `C++` cercava `C` (la causa dell'11/07)

`unicode61` tratta `+ #` da **separatori**: `C++`, `C#`, `g++` perdono il suffisso
e diventano il token `C`/`g`, comunissimo (coordinate SVG, copyright, gradi della
caldaia). `count("C++")` non tornava vuoto — tornava **migliaia di falsi positivi
silenziosi** (7.051 su 13.797, il 51% dell'archivio). È così che nacque il falso
ricordo «Neo programmatore C++»: la ricerca non ha mentito, **ha risposto a una
domanda diversa**. Gemello a verso opposto dell'FTS5 muto (PR #20): lì lista vuota,
qui lista piena della cosa sbagliata — entrambi silenziosi. Trovato dalle tre
sessioni durante una compattazione, misurato al singolo risultato (`C++`==`C#`==`C`).

Fix su **due strati**, perché l'indice e la query sono piani diversi:

- **indice** (`archive_indexer`) — l'FTS si crea con `tokenize='unicode61
  tokenchars ''+#'''`: `C++`/`C#`/`g++` diventano token veri e distinti. Vale sui DB
  costruiti **da qui in poi**; il `tokenize` è cotto nella CREATE (un `rebuild` non
  lo cambia) → i DB già vivi vanno **re-ingeriti**. Il `.` resta separatore di
  proposito (romperebbe `node.js`, `github.com`, `0.7.9`).
- **query** (`fts.collapse_warnings_conn`, `count` → `warnings`, tool `check_term`)
  — un **canary** che chiede all'INDICE: se `count(term)==count(prefisso)` il termine
  è collassato e lo **dice**. Vale **subito** sui DB già vivi senza re-ingest, e si
  auto-tara: su un DB ricostruito i conteggi divergono e l'avviso non scatta.

### Crash `n_riga` sui titoli Claude Code senza `sessionId`

Il ramo `ai-title` di `_iter_claude_code` referenziava `n_riga`, variabile rimossa
in 0.37.3: un titolo **senza** `sessionId` sollevava `NameError` → moriva l'ingest
dell'intero file. Invisibile ai test (il loro titolo il sessionId ce l'ha). L'uid
ora ripiega sul testo del titolo.

### Contratto dei bucket — legare l'indexer al preflight della app senza memoria

`classify_cc()` + CLI `--classify` danno il verdetto per riga (`keep:<sender>` /
`skip:<reason>`) **eseguendo** `_iter_claude_code`, non re-implementandolo. È
l'interfaccia con cui la corsia app (standalone) verifica che il suo `_preflight`
non si sia staccato in silenzio dalla mia logica: due classificatori vivi sulla
stessa fixture, i verdetti devono combaciare.

Verificato: gateway **48 passed**, archive-mcp **30 passed**; canary provato sul
`.db` reale (`C++`/`C#`/`g++`/`.NET`/`F#` collassati → catturati, `node.js`/`flutter`
zero falsi positivi).

## [0.37.3] — 2026-07-16

### Il contatore della perdita non perde più

Tre scarti gemelli (stesso tipo, senza timestamp) collassavano in **una** lapide
del libro-mastro `skipped`: l'uid è `sha1(source·reason·detail·ts)`, il detail
era il solo tipo e il ts è vuoto *per definizione* su quel bucket → l'`INSERT
OR IGNORE` li fondeva. Lo strumento nato per la #56 — trasformare i «271 persi»
da inferenza in aritmetica — **contava i tipi di scarto, non gli scarti**.
Trovato eseguendo `write_rows` su un db di prova (6 scarti → 4 registrati),
**prima** del re-ingest che l'avrebbe usato come metro di collaudo.

Il `detail` ora porta la **posizione** (riga nel file per claude-code; nome
conversazione + indice per claude.ai): unica per scarto, **stabile fra
re-ingest** — la proprietà da non perdere: dedup fra ingest sì, collasso dentro
l'ingest no. Una PK è un'opinione su cosa rende due cose «la stessa cosa»: se
quell'opinione è sbagliata, il conteggio mente e nessun test lo vede.

Verificato: +1 test (3 gemelli → 3 lapidi uniche + idempotenza al re-ingest);
suite gateway **45 passed**.

## [0.37.2] — 2026-07-16

### Release pulita post-bonifica (la v0.37.1 spediva ancora il file)

La v0.37.1 è stata taggata **prima** della bonifica del leak (5528267): il suo
albero sorgente — quindi i tarball che GitHub genera dal tag e il bundle runtime
allegato — contengono ancora l'export di sessione rimosso da main (verificato
scaricandolo, non presunto). I tag `v*` sono immutabili (ruleset H24): questa
release riparte dal main bonificato. **La release v0.37.1 è stata rimossa**
(asset compresi); il suo tag resta orfano, come lo 0.37.0 — la coppia racconta
la stessa lezione: ciò che un tag ha spedito non si disfa, si supera con una
release più nuova. Nessun'altra modifica al codice rispetto alla 0.37.1.

## [0.37.1] — 2026-07-16

> Il numero salta lo 0.37.0: quel tag è nato bruciato (puntava al merge senza il
> bump — la guard `VERSION == tag` l'ha respinto in 8s, e i tag `v*` sono
> immutabili per ruleset H24). Nessuna release pubblicata con quel numero:
> resta un tag orfano innocuo. La guard ha fatto esattamente il suo mestiere.

### archive: il thread, il browse, gli scarti, la scheda — le decisioni del tavolo a 4

L'archivio smette di essere un solo-grep: sa leggere una chat intera, dire cosa
contiene, contare ciò che scarta, e portare una scheda per ogni DB. Sono le
decisioni D1–D5 del tavolo a 4 (le 3 sessioni + Neo), implementate e mergiate.

- **Thread vero (D1, #57)** — nuovo tool **`get_conversation`**: il thread intero
  che contiene un uuid, camminando l'albero `parent_uuid` (antenati + discendenti,
  due CTE ricorsive; indice `idx_parent` creato all'ingest). E **`get_context`
  riparato**: i vicini vengono dallo *stesso thread* quando l'arco c'è — prima
  approssimava con `(project, ts)` e poteva mischiare conversazioni interlacciate
  («stesso thread» era un over-claim). Sulle fonti senza arco (documenti chunked,
  DB v1) entrambi ripiegano sul comportamento storico: nessuna regressione.
- **Browse (D2)** — **`list_projects`** (le etichette con i conteggi) e
  **`archive_stats`** (istogramma per anno): navigare l'archivio, non solo
  cercarlo. La ricostruzione fedele dell'ordine dei chunk sulla coda-documenti è
  dichiarata fuori scope: passo evolutivo.
- **Il libro-mastro degli scarti (D3, #55/#56)** — ogni record che l'ingest non
  indicizza (senza uuid, vuoto, malformato) lascia una lapide nella tabella
  **`skipped`** (motivo, dettaglio, data) invece di sparire in un `continue`
  muto. Conteggio in `db_info()["skipped"]` / `count_skipped()`; i dati raw
  restano raggiungibili; il re-ingest non duplica le lapidi.
- **Le summary non si perdono più (D4)** — l'estrattore legge il campo `summary`
  delle conversazioni claude.ai (mancava il codice, non lo schema): righe
  attribuite `sender='summary'`, cercabili (~396k char su un export reale).
- **La scheda dell'archivio (D5)** — campo **descrizione** all'upload
  (`/admin/archive`), colonna nella pagina, tabella `meta` nel DB; esposta da
  `describe_databases` e aggiornabile col nuovo tool **`set_description`** —
  l'unica scrittura ammessa via MCP (tocca la scheda, mai i messaggi).
- **Zip di documenti** — uno zip che non è un export riconosciuto ma contiene
  `.md`/`.txt` ora si indicizza doc-per-doc (budget anti-zip-bomb condiviso,
  idempotente, resource-fork macOS saltate) invece di essere rifiutato.
- **Doc allineata** — `ARCHIVE.md` riflette lo schema v2 reale, gli 8 tool e le
  tabelle nuove; primo giro dell'audit doc: **`NB1777.md` nuovo** (37 tool
  verificati dal codice, #30/#42 documentate) + fix di freschezza su
  ARCHITECTURE/README/INSTALL/SECRETS/ONBOARDING/OPS/UPDATE.

Verificato: suite gateway **151 passed** (nuovi: summary, idx_parent,
skip-ledger, meta/descrizione, zip-di-documenti) + archive-mcp **26 passed**
(thread-walk, fallback lineare, context-nel-thread, projects, stats, meta).

## [0.36.0] — 2026-07-14

### nb1777: il verdetto e la notifica — chiude la #30 (②③)

Completa la #30: dopo ① (nb1777 *dichiara* il canonico), ora c'è il verdetto e la rete che avvisa Neo.

- **② `memoria_check(versione_portata)`** — il *verdetto*: confronta la versione del blocco che una sessione porta col canonico e ritorna `{canonico, data, stale, delta}`. L'effetto collaterale è il punto: se la sessione è vecchia, mette in coda **un ping Telegram per Neo** — così anche se la sessione ignora il verdetto, Neo lo sa. `app/memoria.py`, stato persistito su `/var/lib/nlm` (il bot ha rootfs read-only → tutto lo stato sta nel server).
- **③.1 ping drift** — «una sessione gira con memoria v2.2, il canonico è v2.4». Rate-limit **1 per coppia versione/giorno** (persistito), niente spam.
- **③.2 promemoria cloud** — periodico: «il canonico è cambiato, aggiorna a mano le superfici cloud». L'ack è un **bottone Telegram «✓ Fatto»** *oppure* una fonte `cloud-ack vX.Y` nel notebook (l'automatismo file-simile). Il **poll del bot è il tick** — niente scheduler (sul VPS non c'è cron).
- **Trasporto** — il bot resta senza stato e senza token verso il server: preleva le notifiche da `/internal/notifications` (secret condiviso, come `/internal/nlm/status`) e le manda; rimanda l'ack del bottone a `/internal/canonico/ack`. Nessuna modifica al compose.

Verificato: `tests/test_memoria.py` (verdetto stale/allineato/assente, rate-limit drift, ack bottone+fonte col max, promemoria dovuto/spento/rate-limitato, drain) + `test_canonical.py` esteso (parser `cloud-ack`). Suite piena nb1777-mcp **70 passed**.

**Il buco resta dichiarato:** un Project claude.ai **senza connettore MCP** non è raggiungibile da nessun canale. La #30 fa il massimo ottenibile: dove l'MCP c'è, la sessione lo sa e Neo viene avvisato; dove non c'è, nessun meccanismo può arrivare.

## [0.35.0] — 2026-07-14

### nb1777 dichiara il canonico del blocco di memoria (#30, parte ①)

Prima, una sessione che partiva con un blocco di memoria vecchio **non aveva modo di accorgersene**: nessuno le diceva qual è il canonico. La regola client v2.4 («se nb1777 dichiara il canonico, confrontalo») presupponeva una dichiarazione che non esisteva. Questa è quella dichiarazione.

- **`canonical.py`** — nb1777 legge il canonico dal notebook `claudemd1777`: le fonti hanno titolo `canonico vX.Y — <data> — <cosa cambia>`, la versione corrente è la `vX.Y` più alta (confronto **numerico**, v2.10 > v2.9). **Cache** 15 min, **fail-open** (se il notebook non risponde, nb1777 funziona e non dichiara nulla — la sessione fa il fallback con `notebook_query`).
- **Veicolo A** — `FastMCP(instructions=…)`: la risposta di `initialize` dice alla sessione che nb1777 conosce il canonico e come confrontarsi. Testo statico (non dipende dall'auth nlm al boot).
- **Veicolo B** — nuovo tool **`canonico`**: dichiara la versione canonica viva (`{version, date, note}`), fail-open con `available:false`. Il campo `canonico` è aggiunto anche a **`doctor`** (la chiamata tipica d'avvio sessione), così atterra senza un tool dedicato. Il Veicolo C (campo su ogni risposta) è **scartato**: costoso su 35 tool.

Verificato: `tests/test_canonical.py` (9 casi: versione più alta dai titoli reali, ordinamento numerico, rumore ignorato, titolo senza data, malformati, cache, fail-open).

**Cosa resta (dichiarato, non nascosto):**
- **②** il tool `memoria_check(versione_portata)` che fa il *verdetto* (stale sì/no + delta) e **③** la notifica Telegram del bot quando una sessione gira vecchia (+ scheduler per il promemoria superfici cloud) — passi successivi.
- **Il buco che resta aperto:** una chat in un Project claude.ai **senza connettore MCP** non è raggiungibile da nessun canale (l'MCP non c'è). Nessun meccanismo può toccarla — es. il Project del libro col `CLAUDE.md` caricato come file. ③ non lo risolverà: glielo *dirà*. È il massimo ottenibile.

## [0.34.0] — 2026-07-14

### nb1777 studio — id corretto e lista compatta (#42)

Due bug emersi usando davvero il server (6 audio + 1 video in una mattina), che si moltiplicavano a vicenda:

- **`studio_create_*` ritornava l'id sbagliato.** L'id dell'artefatto appena creato veniva preso per posizione in lista (`[-1]`, «assume ordine cronologico») — falso: sei create consecutivi tornavano tutti l'id del *primo*. Ora si ricava per **differenza di snapshot** (id prima/dopo il create), la stessa cura già in repo per le fonti (`_add_and_resolve_id`). Limite di concorrenza dichiarato: se un'altra sessione crea sullo stesso account nella finestra fra i due snapshot, si disambigua col tipo atteso o si ripiega best-effort — senza indovinare in silenzio.
- **`studio_list` restituiva i focus interi** (`custom_instructions`, 4-6 KB per un podcast): ~85:1 di rumore, e il risultato di un tool MCP entra inline nel contesto, non paginabile. Ora il default è **compatto** (id/type/status/label a 80 char); `verbose=true` per il JSON pieno. Stesso trattamento per `studio_status`.

Regola che li lega: **la proiezione la sceglie chi consuma, non chi produce** — la lista dà poco per default e tutto a richiesta, e il default non è mai irreversibile. Verificato da `tests/test_studio_id.py` (6 casi: compatto/verbose, id per differenza non per ordine, ripiego a 0 id nuovi, disambiguazione col tipo su concorrenza). Chiude #42.

## [0.33.0] — 2026-07-14

### Chiusura del dossier — zero rilievi aperti (35 chiusi · 7 parziali · 1 accettato · 0 aperti)

L'ultima ondata sui residui, dopo le decisioni di Neo sui bivi. Nessun rilievo della review difensiva resta aperto: i 7 parziali sono scelte deliberate o rinvii dichiarati, l'unico accettato è il no-2FA (motivato). Tutto verificato dal gate in CI.

**Costruiti (decisioni di Neo):**
- **H8** — **pagina di consenso OAuth** vera: `/authorize` da loggato mostra "autorizzi <client>?" con [Autorizza]/[Rifiuta], POST dietro CSRF, valori client html-escaped, Rifiuta → `access_denied`. Chiude anche uno scostamento: `ARCHITECTURE.md` la disegnava già.
- **H25** — **rete `egress` separata**: `nb1777-mcp` e il bot escono su Internet da una rete dedicata, tolti da `ingress` (dove restano solo gateway + proxy). Bridge senza porte pubblicate → solo uscita. Verificato sul VPS: da `egress` NotebookLM/Telegram = 302, da una rete `internal` = 000.

**Chiusi:**
- **H9** — `deploy.sh --apply` **valida** la forma dei valori di `pending.json` prima di scriverli (rifiuta le injection: `$(rm)`, `; cat /etc/shadow`, `http://`).
- **H10** — banner "sessione NON cifrata" nel pannello quando il gateway non è dietro HTTPS + flag `insecure` nell'audit del login.
- **H31/H33/H34/H36** — CORS scoped ai soli OAuth+/app (non `/admin`); `/health` con body minimo `{"ok":true}` e `?deep` riservato ai chiamanti interni; CSP di default globale (`default-src 'none'`); `pending.json` con TTL 24h + auto-wipe, intent file a `0640` (non più world-readable — porta un nonce che autorizza l'apply).
- **H32** — confronto PKCE constant-time (`hmac.compare_digest`).
- **H40** — cleanup OCR con retry + `cleanup_ok` + sweep dei notebook `_ingest_*` + `ingest_orphans` in `doctor`.
- **H42** — `archive-data` montato `:ro` (verificato: DB in `journal_mode=delete`, non WAL).
- **H43** — rootfs `read_only` su gateway/archive-mcp/bot con tmpfs `/tmp` (nb1777-mcp escluso: Chromium).
- **H18** — sezione «Dati a riposo» in `SECURITY.md` (onestà su cosa non è cifrato). **H29** — token bot riclassificato fascia massima, soglia 365→90. **H37** — rotazione chiave age documentata. **H21** — riconciliazione doc↔codice completata (il codice ha raggiunto la doc) + il gate `check_findings.py` in CI.

**Stato `accepted` nel registro** (nuovo): un rischio *deciso di non chiudere* non è né `open` (dimenticato) né `closed` (fatto). Il gate pretende che ogni `accepted` porti la sua motivazione. Primo: **H28** (no 2FA).

**Postilla dichiarata** (`SECURITY.md`): l'approvazione manuale dei rilasci (`H24`), il rootfs read-only su `nb1777-mcp` (`H43`) e il pinning digest delle immagini nostre (`H22`) sono **rinviati di proposito** — li faremo al 100% quando il ritmo dei rilasci sarà più regolare.

## [0.32.0] — 2026-07-14

### Chiusura del dossier residuo — 12 interventi, con la disciplina che li verifica

Dopo il registro dei rilievi (v0.31.0), la campagna che lo svuota. Sei lotti in parallelo, ognuno con quattro regole nel prompt — verifica alla fonte, nessun claim senza coordinata, «un fix è finito quando hai cercato chi hai rotto», ri-verifica anche il già-fatto. Da **8 chiusi** a inizio giornata a **20 chiusi · 16 parziali · 7 aperti** su 43, ogni transizione con l'evidenza che il gate in CI verifica.

**Chiusi in questa release** (con il dettaglio in `security/findings.yml`):
- **H20** — revoca reale della sessione admin: `jti` su ogni token + revoke-list persistente; il logout ora passa da CSRF e revoca davvero (prima cancellava solo il cookie). *Bonus trovato*: i form di logout erano annidati nei form di upload → il logout era già rotto.
- **H14** — i cookie Google **fuori** dallo snapshot pre-update (erodeva H6), coi `.tar` in chiaro già scritti da CLI vecchie **cancellati**, non solo evitati d'ora in poi.
- **H39** — tetti sul **decompresso** anche lato archivio (nlm era già in v0.30.2): byte contati mentre si leggono, non la dimensione dichiarata. *«Un limite su un input compresso non è un limite.»*
- **H26/H27/H11** — Mini App: il `gateway_secret` non entra più nel DOM (mascherato, reveal esplicito); finestra `initData` 24h→12h + re-check dell'owner sul Bearer; l'IP negli eventi di fallimento.
- **H17** — audit: lettura dalla coda (non più tutto il file in RAM) e contatore dei fallimenti **mostrato a schermo** (un elenco vuoto per errore di scrittura non è più una bugia per omissione).
- **H41** — testo delle fonti fuori dall'`argv` (via file temporaneo) e command line troncata negli errori.
- **H42** — `archive-data` montato `:ro` (verificato che i DB sono `journal_mode=delete`, non WAL).
- **H38/H15** — `secrets/`·`backups/`·`onboarding/` a `700`; `TS_AUTHKEY` monouso azzerata da `.env` dopo l'uso, `.env` a `600`, file orfano rimosso.
- **H13** — versioni `apk` pinnate nel container di backup.

**Ri-verifica del già-fatto — la regola ha pagato:**
- **H30** (open-redirect, dato per chiuso in v0.21.0) aveva un **bypass reale**: `startswith(base)` è un match di *prefisso*, non di *origine* — `https://host.evil.com/` superava il gate. La logica è ora in un modulo puro con 12 test d'attacco.
- **H24** — i tag `v*` sono **immutabili** (ruleset GitHub `deletion + update`, in `security/rulesets/`). Provato sul campo: spostare o cancellare un tag è rifiutato, crearne uno nuovo no. *La regola `non_fast_forward` non bastava*: spostare un tag in avanti è un fast-forward.

**Portati avanti in parziale, onestamente** (H12 sudo whitelist ma docker resta root-equiv; H16 password nasce sul PC ma il chiaro passa se manca bcrypt; H37, H43, H35, H8, H9, H18, H22, H31, H32, H34): il *cosa manca* di ognuno è nel registro, che la CI verifica sia dichiarato.

Nessun claim senza coordinata: `security/check_findings.py` è verde e i conteggi in `SECURITY.md` combaciano col registro per costruzione.

## [0.31.0] — 2026-07-14

### Il registro dei rilievi — «dichiarato fatto ma assente» ora è una build rossa

La campagna di hardening ha prodotto, oltre ai fix, **tre patologie** che vale la pena nominare perché non sono di questo progetto soltanto: *dichiarato fatto ma assente*, *soluzione scritta ma non applicata*, *fix che introduce un bug altrove*. Sotto le tre c'è **una** causa sola, e viene dall'angolo della provenienza: **una dichiarazione di sicurezza non ha coordinate**. Quando `SECURITY.md` ha scritto «il dossier è applicato per intero», quella frase non puntava a *nulla* — nessun file, nessuna riga, nessun test. Un claim infalsificabile non può marcire rumorosamente: marcisce in silenzio.

- **`security/findings.yml`** — i 43 rilievi del dossier, ciascuno con stato (`closed`/`partial`/`open`) e, se chiuso, l'**evidenza puntuale**: i pattern che devono esistere (o non esistere più) nei file. L'evidenza è ancorata al *contenuto*, non al numero di riga, così regge mentre il codice si muove.
- **`security/check_findings.py`**, in CI a ogni PR. Fallisce se: una voce `closed` non porta evidenza o la sua evidenza **è sparita dal codice**; un residuo non dichiara **cosa manca**; oppure i conteggi in `SECURITY.md` **non combaciano col registro**. Quest'ultimo controllo chiude il cerchio: il documento di sicurezza non può più dichiarare più di quanto il codice faccia — è lo scostamento doc↔codice che il dossier stesso denuncia in `H21`.

Il gate ha ripagato **prima di entrare in CI**: alla prima esecuzione ha trovato un errore di conteggio introdotto venti minuti prima in `SECURITY.md` (8/17/18 invece di 8/16/19). Il numero corretto è ristabilito.

Stato reale, ora verificato dalla macchina: **8 chiusi · 16 parziali · 19 aperti** su 43. Chiusi entrambi i critici.

## [0.30.2] — 2026-07-14

### Correzione — il dossier NON era applicato per intero (e una tar-bomb che avevo lasciato aperta)

Una verifica voce-per-voce dei 43 interventi del dossier **contro il codice** (non contro il ricordo) ha smentito una dichiarazione fatta nella v0.30.0 e ripetuta in `SECURITY.md`.

- **`SECURITY.md` diceva il falso in pubblico**: *«Nessuno dei rilievi della review è rimasto aperto»*. Il conteggio vero è **8 chiusi, 16 parziali, 19 aperti** su 43. Chiusi sono **entrambi i critici** (owner-gating fail-closed, cosign obbligatorio) e la sostanza della fascia alta — il resto no. La sezione *Residui noti* ora elenca i residui che pesano davvero, con il loro codice: cookie Google in chiaro nello snapshot pre-update (`H14`), tag `v*` non protetti (`H24`), sessione admin non revocabile (`H20`), operator con `sudo NOPASSWD: ALL` (`H12`), nessun 2FA (`H28`). È lo stesso scostamento doc↔codice che il dossier denuncia in `H21`: dichiararlo è l'unico modo di non ripeterlo.
- **Tetti sul decompresso nell'upload del profilo NotebookLM** (`H39`): il cap di 5 MB imposto dal gateway è sul tar **compresso**, e non dice nulla su quanto quel tar si espande. `nlm_profile.py` estraeva senza guardare né la dimensione dichiarata dei membri né i byte cumulativi: **una tar-bomb da meno di 5 MB compressi poteva riempire il volume**. Ora c'è un tetto per-file (16 MB) e cumulativo (64 MB), la lettura è a blocchi, e il rifiuto non lascia residui né tocca il profilo buono (un profilo `nlm` vero pesa qualche decina di KB). Due test nuovi lo dimostrano.

## [0.30.1] — 2026-07-14

### Fix — ruotare `gateway_secret` non rompe più il canale interno

Regressione introdotta dalla v0.30.0 e trovata rileggendo i piani di lavoro futuri, prima che mordesse. Con H6 il `gateway_secret` ha smesso di essere *solo* il namespace dell'URL: è **anche** il segreto con cui gateway e bot si autenticano verso gli endpoint interni di `nb1777-mcp`. Ma `rotate-secret.sh` riavviava **solo il gateway** — lasciando `nb1777-mcp` e il bot col segreto **vecchio**: il canale interno avrebbe risposto **403**, `/admin/nlm` avrebbe detto "nb1777-mcp non raggiungibile" e il bot avrebbe creduto l'auth NotebookLM mancante.

- `tools/rotate-secret.sh`: la rotazione di `gateway_secret` riavvia **tutti i consumatori** (`gateway nb1777-mcp nb1777-bot`).
- `docs/SECRETS.md`: la tabella dei secret dice ora chi legge davvero il `gateway_secret` (tre servizi, non uno), e lo snippet di rotazione manuale riavvia tutti e tre, col perché.

Verificato sul campo che il riavvio basta: i Docker secret con sorgente `file:` sono **bind mount** (non copie), quindi il container vede subito il contenuto nuovo e il restart lo fa rileggere.

## [0.30.0] — 2026-07-14

### Hardening H6 — il gateway non tocca più i cookie Google (l'ultimo finding aperto)

Era l'unico rilievo del dossier rimasto non applicato. Il gateway — **l'unico servizio esposto su Internet** — montava in **scrittura** il volume `nlm-auth`, cioè i cookie di sessione Google di NotebookLM, perché `/admin/nlm` ci estraeva dentro il profilo caricato. Un gateway compromesso poteva leggerli **e** riscriverli. Finding: area 04 (H6, alto).

Ora vale un invariante semplice: **il volume dei cookie lo monta SOLO `nb1777-mcp`**, che è il servizio che quei cookie li usa davvero. Gateway e bot hanno **accesso zero** — né lettura né scrittura — e chiedono a lui su rete interna.

- **Endpoint interni su `nb1777-mcp`** (`/internal/nlm/status`, `/internal/nlm/profile`): il primo dice solo *se* c'è un profilo valido (`{ok, has_cookies, pending}`) senza esporne il contenuto; il secondo riceve il tar.gz, lo valida e lo installa. Protetti da un **segreto condiviso** (`X-Vps1777-Internal`, confronto constant-time) e **fail-closed**: senza segreto configurato negano tutti. Si riusa il `gateway_secret` — che esiste su ogni installazione — invece di introdurre un secret nuovo, che mancherebbe agli update esistenti (compose non parte se il file del secret non c'è).
- **Il proxy non attraversa `internal/`**: il reverse proxy MCP è un catch-all su `{path:path}`, quindi senza un blocco esplicito un client esterno avrebbe raggiunto quegli endpoint via `/<SECRET>/<service>/internal/…` — creando proprio la via di scrittura che H6 chiude. Ora ogni sotto-path `internal/` è rifiutato con 404 **prima di ogni altro controllo**, per **tutti** gli upstream: chi scrive un plugin ha un prefisso riservato di cui fidarsi.
- **Upload non distruttivo**: il profilo si estrae in una staging, si **valida**, e solo allora sostituisce quello buono (con rollback se lo swap fallisce). Un tar sbagliato non ti scollega più da NotebookLM. Restano le difese sull'archivio non fidato (solo file regolari → niente symlink; niente path assoluti né `..`; solo sotto `profiles/`; file a 600).
- Il **bot** non monta più il volume: per sapere se l'auth manca chiede lo stato (fail-safe: se `nb1777-mcp` non risponde, assume auth pendente e mostra la guida).

Verificato: 12 test nuovi sul modulo che possiede il profilo (traversal, symlink, tar corrotto, non-distruttività) e prova end-to-end del servizio — 403 senza segreto e col segreto sbagliato, upload valido → `{"files":2}`, upload invalido → 400 **col profilo buono intatto**, cookie a 600.

**Con questo sono chiusi entrambi i finding CRITICI e la sostanza della fascia alta.**

> **Correzione (v0.30.2).** Questa riga, in origine, diceva *«il dossier è applicato per intero»*. **Era falsa** e va corretta invece che nascosta: il dossier ha 43 interventi, e una verifica voce-per-voce contro il codice ne conta **8 chiusi, 16 parziali, 19 aperti**. Chiusi sono i due critici e il grosso della fascia alta; restano aperte voci reali (i cookie nello snapshot pre-update, la protezione dei tag, la revoca della sessione admin, i sudoers dell'operator). L'elenco onesto sta in [SECURITY.md](SECURITY.md#residui-noti--cosa-non-è-ancora-chiuso).

### `vps1777 update` — la proprietà degli artefatti non deriva più

`vps1777 update` è pensato per girare come **operator** (che ha sudo NOPASSWD), ma capita di lanciarlo da una shell root. In quel caso le cartelle create — `releases/vX.Y.Z/` — restavano di **root**, e l'update successivo, lanciato dall'operator com'è giusto, non riusciva più a creare la cartella di rollback lì dentro: moriva con un `PermissionError` grezzo a metà strada (dopo il pull, prima del punto di non ritorno).

- Nuova `reclaim_ownership()`: ciò che l'update crea sotto il repo resta dell'operator. Riallinea nei due versi — da root chowna a chi possiede il repo; da operator si riprende con `sudo` ciò che trova altrui. **Nessun intervento manuale.**
- Se nonostante tutto la scrittura fallisce, ora si muore con un messaggio che dice cosa fare, non con un traceback.

## [0.29.0] — 2026-07-14

### Hardening segreti/host — segreti fuori dall'argv (deploy) e docker.sock fuori dal backup

Due finding dell'area 04 chiusi; il terzo (H6) è documentato come residuo che richiede una sessione con l'owner (vedi sotto).

**H7 — segreti nell'argv dei comandi remoti (`deploy.sh`), alto.** Durante il deploy i segreti (tailscale authkey, bot token, password admin) finivano nell'argv di comandi remoti, visibili via `ps` a ogni utente locale della VPS:

- Lo script di setup, prima passato come argomento di `bash -lc` (l'intero testo coi segreti in argv), ora viaggia nello **STDIN di `bash -s`** (canale SSH cifrato) — sia nel deploy iniziale sia in `--apply`.
- `set_kv` riscritto con soli **builtin** (`printf`-redirect): il valore non finisce più nell'argv di `sed`/`echo`.
- L'hash bcrypt della password legge il valore da **stdin**, non da `sys.argv`.
- `tailscale up` usa **`--authkey=file:`** (chiave via stdin → file temporaneo 600 → letta dal file, poi rimossa) invece di `--authkey=<segreto>` in argv.
- Verificato: le tecniche (bash -s, set_kv builtin idempotente, bcrypt-da-stdin, authkey stdin→file 600) testate in isolamento sulla VPS. Il flusso completo `deploy.sh --apply` non è stato eseguito contro la produzione (riconfigura l'intero stack) — verificato per lettura + test delle tecniche.

**H13 — `docker.sock` nel container di backup, medio-alto.** Il container `ops.backup` montava `/var/run/docker.sock:rw` (controllo root-equivalente dell'host) per dumpare i volumi via `docker run`:

- Rimosso il mount di `docker.sock` **e** l'installazione di `docker-cli`. I volumi dati sono ora montati **direttamente in sola lettura** (`/volumes/<nome>`) e `backup.sh` li tara da lì (`BACKUP_VOLUMES_DIR`). `backup.sh` resta dual-context: sull'host usa `docker run` come prima; nel container usa i mount diretti.
- Verificato: un backup one-shot contro i volumi reali di produzione, **senza docker.sock**, ha prodotto un `.tar.age` valido (95,8 MB coi 3 volumi + config + secrets).

**H6 — il gateway monta rw i cookie Google (`nlm-auth`), alto — RESIDUO documentato.** `/admin/nlm` scrive il profilo NotebookLM caricato direttamente nel volume, quindi il gateway (l'unico servizio esposto) ha accesso in scrittura ai cookie di sessione Google. Il fix corretto — un endpoint interno su `nb1777-mcp` che riceve l'upload e possiede lui i cookie, con il gateway ad accesso-zero — è un cambio d'architettura su un flusso core (il login NotebookLM) che non è verificabile end-to-end senza la sessione Google dell'owner. Rinviato a una sessione con l'owner per non spedire non verificato. Nota: rendere il mount `:ro` non basterebbe (il gateway deve comunque *leggere* la dir per lo stato → la lettura già espone i cookie); serve l'accesso-zero.

## [0.28.0] — 2026-07-14

### Hardening rete — `forwarded_allow_ips` ristretto (IP client non più spoofabile)

Il gateway girava con `forwarded_allow_ips="*"`: uvicorn si fidava dell'header `X-Forwarded-For` da **qualunque** peer, quindi `request.client.host` era falsificabile via header. Conseguenza: il rate-limit e il lockout del login per-IP erano evadibili (un IP finto diverso a ogni richiesta → contatore sempre fresco) e l'audit avvelenabile. Finding: area 03 (H4, alto).

- **`GATEWAY_FORWARDED_ALLOW_IPS`** (nuovo, default `127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16`): ci si fida dell'XFF **solo** dai range privati + loopback, **mai** da un IP pubblico. Il reverse-proxy (tailscale sull'host, o caddy/cloudflared in container) arriva sempre dalla bridge Docker privata; un client pubblico che colpisse la porta direttamente non è fidato e il suo XFF è ignorato. Il default copre le subnet Docker dinamiche (172.16–172.31) senza configurazione.
- **Verificato sul path di produzione live** (Funnel): con la trust-list ≠ `*` uvicorn cammina l'XFF **da destra** e prende il primo host non fidato. `tailscale serve` sanifica l'XFF — un `X-Forwarded-For: 6.6.6.6` iniettato dal client viene **scartato** e resta il vero IP (195.x). Richiesta pulita e richiesta spoofata loggano entrambe l'IP client reale, non quello iniettato.
- **Contatore globale valutato e scartato**: una volta chiuso lo spoofing, il rate-limit per-IP torna a mordere sull'IP reale dell'attaccante; un limite globale sugli endpoint auth aggiungerebbe rischio di auto-lockout dell'owner per beneficio marginale su un sistema mono-utente. `semplificare è ok`.

## [0.27.0] — 2026-07-14

### Hardening CI/supply-chain — action pinnate a SHA, Dependabot, least-privilege

La catena di fornitura della CI non può più iniettare codice tramite un tag ripuntato a monte, e il token di release non concede più del necessario. Findings: area 05 (H22/H23/H24).

- **SHA-pin di tutte le GitHub Action** (H23): da tag major mobile a **commit SHA pieno**, con la versione umana nel commento. Caso peggiore risolto: `aquasecurity/trivy-action@master` (branch mobile) → tag rilasciato `v0.36.0` pinnato. Coperti `ci.yml`, `release.yml`, `trivy.yml` (10 riferimenti).
- **Dependabot** (`.github/dependabot.yml`): perché il pin non invecchi. Ecosystem `github-actions` settimanale (bumpa SHA + commento versione, raggruppato); `docker` (base image dei Dockerfile, un servizio a directory); `docker-compose` (immagini di terzi). Le immagini vps1777 su ghcr sono ignorate: le versiona il release-flow.
- **Permessi least-privilege per-job** in `release.yml` (H24): prima un blocco unico al workflow dava a `guard` — che legge soltanto — `packages:write` + `id-token:write` inutilizzati. Ora `guard` = `contents:read`; `release` = `packages:write` + `id-token:write` (push GHCR + firma keyless); `bundle` = `contents:write` + `packages:read` + `id-token:write`. `ci.yml` floored a `contents:read`.
- **Digest-pin immagini di terzi nei compose** (H22): `tag@sha256` (tag tenuto come commento) per `alpine:3.20`, `caddy:2.8-alpine`, `cloudflare/cloudflared:2024.12.0`, `portainer/portainer-ce` (era il tag mobile `:lts`), `containrrr/watchtower:1.7.1`. Le 4 immagini vps1777 restano parametrizzate `${VPS1777_TAG}` e verificate contro `images.lock` da `vps1777 update`.

## [0.26.0] — 2026-07-13

### Hardening lotto 5 — la chiave di backup fuori dalla VPS (`age`)

Il backup cifrato resta (scelta dell'owner: mantenerlo, semplificato), ma la chiave privata torna a proteggere davvero. Prima `backup.sh` generava la coppia **sulla VPS** se il recipient mancava, mettendo la chiave privata **sullo stesso disco dei backup**: chi ruba o perde il disco ha (o perde) entrambi, e la cifratura non protegge da nulla (finding 2.4).

- **Niente auto-keygen sulla VPS**: `backup.sh` senza recipient si ferma e istruisce a generare la coppia **sul PC**, dove resta la privata.
- **Container backup senza chiave privata**: rimosso il mount di `keys.txt` — il backup cifra con la sola chiave **pubblica** (recipient); la privata serve solo al restore, dal PC.
- **`docs/BACKUP-RESTORE.md` riscritta**: dove sta cosa (privata sul PC, recipient sulla VPS), perché conta, la **migrazione** per chi ha già una chiave sulla VPS (copiala sul PC, poi rimuovila), e il fatto che l'off-site dei `.tar.age` è una **scelta dell'owner** (la cartella `backups/` la porti tu su NAS/cloud) — vps1777 non trasferisce nulla in automatico.

Findings: area 04 (2.4 media-alta). Resta separato il container backup con `docker.sock` (2.8/H13).

## [0.25.0] — 2026-07-13

### Hardening lotto 4 — rate-limit sugli endpoint auth + audience del proxy

- **Rate-limit per-IP** sugli endpoint di autenticazione pubblici, che finora avevano solo il lockout del login admin: `/register` (10 ogni 5 min), `/token` (60 al minuto), `/app/auth` (20 ogni 5 min). Nuovo modulo `RateLimiter` (stdlib, 4 test). Ferma la raffica da singola sorgente; difesa best-effort in-memory (si azzera al restart).
- **Audience del proxy MCP**: il reverse-proxy accettava **qualunque** access token valido senza verificare a chi appartenesse. Ora il token è legato al **proprietario** — il `sub` dev'essere un'email ammessa (`oauth_allowed_emails`). vps1777 è single-owner: un token il cui soggetto non è l'owner non passa il proxy.

Findings: aree 03 (R5 media), 01 (R1 parte). Lotti sicuri in autonomia; restano rete e segreti (con l'owner).

## [0.24.0] — 2026-07-13

### Hardening lotto 3 — privacy & logging

- **`gateway_secret` fuori dai log**: il secret vive nel path del proxy MCP (`/<secret>/<service>/…`), quindi finiva nella request-line dell'access-log in chiaro — un leak continuo, una riga per ogni chiamata MCP. Nuovo filtro `RedactSecrets` (stdlib, testato) lo sostituisce con `***` in ogni record. Difesa a valle: non sostituisce la rotazione del secret, ma smette di produrne di nuovi in chiaro.
- **Comandi RAG del bot disattivabili** (`BOT_RAG_COMMANDS=0`): `/lista` e `/chiedi` fanno transitare titoli e risposte dai server **Telegram** (Bot API non è E2E). Chi vuole la massima privacy li spegne e usa la **Mini App**, che parla solo col gateway. Default: attivi.
- **Retention dell'audit** (`AUDIT_RETENTION_DAYS`, default **90**, personalizzabile): le righe più vecchie vengono potate quando il file supera 5 MB — niente più crescita illimitata di un log che contiene IP, email e user_id.
- **`SECURITY.md`**: corretto il claim "zero telemetria" (vero per vps1777, ma i dati **funzionali** escono verso Google/Telegram) + nuova tabella **"Flussi di dati verso terzi"** (cosa esce verso chi) + email di contatto reale per le segnalazioni (era `[da configurare]`).

Findings: aree 03 (R1 alta), 06 (2.3, 2.8), 02 (2.10), 05 (R6).

## [0.23.0] — 2026-07-13

### Hardening lotto 2b — verifica firma `cosign` obbligatoria (il 2° dei due CRITICI)

Le release sono sempre firmate (`cosign` keyless in `release.yml`) e il CLI aveva già la logica di verifica — ma era **saltata in silenzio** quando `cosign` non era installato (default `require_cosign=False`). Su un'installazione senza `cosign` il self-update faceva `sudo install` ed eseguiva codice dal bundle **senza verificarne la firma**.

- **Verifica `cosign` obbligatoria di default** (fail-closed): se la firma non è verificabile, l'update si ferma invece di procedere.
- **Auto-installazione di `cosign`**: se manca, il CLI lo installa da sé (binario pinnato `v2.4.1`) invece di dipendere dal deploy iniziale — copre anche le installazioni esistenti. Se l'installazione non riesce → fail-closed (non salta la verifica).
- **Via d'emergenza consapevole**: `VPS1777_REQUIRE_COSIGN=0` nel `.env` o `--no-require-cosign`, propagata anche al re-exec del self-update.
- **Prima di attivare il default**, verificato sul VPS che `cosign` valida la firma di una release reale (v0.22.0 → *Verified OK*), così il canale update non si blocca.

Findings: area 05 (R1 CRITICO). Con questo, **entrambi i critici della review sono chiusi**.

## [0.22.0] — 2026-07-13

### Hardening lotto 2 — owner-gating fail-closed (il 1° dei due CRITICI)

`is_owner` con `owner_id` non configurato (`0`, o coerzione silenziosa di un valore malformato nel `.env`) ritornava **True** ("nessun filtro"): un `TELEGRAM_OWNER_ID` vuoto o storto in produzione avrebbe aperto **bot e Mini App a QUALUNQUE utente Telegram** con `initData` valida — accesso al pannello completo (URL MCP col gateway secret, RAG, archivio, audit, trigger update).

- **`is_owner` ora fail-closed**: `owner_id==0` → nessuno è owner. Se non sappiamo chi è l'owner, non lo è nessuno.
- **Mini App `/app/auth`**: `503 owner_not_configured` quando l'owner manca — errore chiaro invece di aprirsi a tutti.
- **Bot `owner_only` fail-closed**: `if owner_id and …` corto-circuitava su `0` e rispondeva a chiunque; ora senza owner nega a tutti.
- **Menu button della Mini App per-chat** (`chat_id=owner`): era impostato globale → visibile a ogni utente del bot.
- **Warning all'avvio** del gateway se l'owner è assente; messaggio di `setup.sh` corretto (bot **e** Mini App negati finché non impostato).

Findings: area 02 (2.1 CRITICO, 2.2). Verificato che `TELEGRAM_OWNER_ID` è impostato in produzione → **zero impatto sull'accesso dell'owner**.

## [0.21.0] — 2026-07-13

### Hardening lotto 1 — quick-wins auth/gateway (dalla review difensiva)

Primo lotto dell'applicazione della review difensiva, ri-verificata sul codice attuale prima di agire (6 agenti paralleli, un'area ciascuno). Sei fix chirurgici, testabili, **zero rischio di lockout**:

- **Open redirect** sul parametro `next` del login: `//host` e `/\host` iniziano con `/` ma sono protocol-relative (redirect esterno) — ora rifiutati.
- **`state` OAuth url-encoded** nella redirect finale: un `&`/`#` nello `state` scelto dal client non spezza più la query di redirect.
- **`code_challenge` vuoto rifiutato** in `/authorize`: senza challenge la PKCE non protegge il code — meglio 400 che un code scambiabile.
- **CORS senza fallback wildcard**: origine non configurata → CORS **spento** (fail-closed), niente più `["*"]` accoppiato ai cookie con `allow_credentials`.
- **Header di sicurezza globali**: `Permissions-Policy` (nega camera/microfono/geolocalizzazione/usb) e `Cross-Origin-Opener-Policy: same-origin` su ogni risposta.
- **Login fallito non logga più l'email digitata**: chi sbaglia campo può averci scritto la password — ora l'audit registra solo se l'utente esiste (booleano), utile al triage senza conservare un segreto.

Findings: aree 01 (R3, R6, R8, R9), 03 (R6, R9), 06 (2.4). Primo di 7 lotti.

## [0.20.0] — 2026-07-13

### L'archivio indicizza il contenuto pieno — le azioni non sono rumore

L'indexer scartava **il 62% di quello che gli veniva dato**, e non era rumore: erano **le azioni**. Un archivio di sole dichiarazioni non può contraddire una frase con un fatto — una ricerca su un tratto identitario premia la dichiarazione più esplicita, chiunque l'abbia pronunciata, perché non esiste nessuna azione che la smentisca.

- **`extract_blocks()`** scompone il `content` in `(text, tools, thinking, attachments)` invece di buttarlo (`extract_text()` resta come wrapper retrocompatibile). Prima, per l'export claude.ai il campo `content` non veniva letto **nemmeno una volta** (il ramo `text or extract_text(content)` cadeva sempre a sinistra), e i messaggi di soli `tool_use` sparivano in silenzio.
- **Schema v2** (`+sender +tools +thinking +attachments +parent_uuid`). `tools` e `attachments` **vanno nell'FTS** (sono ciò che si cerca); `thinking` si **conserva ma non si indicizza** (~9.400 blocchi di ragionamento che inquinerebbero ogni `MATCH`/`bm25` — chi li vuole cercabili usa il column filter `col:` già supportato da `fts.py`). Migrazione `migrate_v1_to_v2()` idempotente, che non perde righe; le righe a 4 campi restano accettate (un estrattore esterno non si rompe).
- **L'upload non filtra più a monte**: anche `users.json` (che era scartato) viene indicizzato. Il filtro sta a valle, non all'ingest.
- Sull'export reale: da 42,4 M a **128,5 M** di caratteri indicizzati (**3,03×**); **1.440** messaggi con allegati che prima non c'erano. Chiude **#22**.

### Privacy — dichiarato cosa contiene l'archivio e come è protetto (#24)

Indicizzare il contenuto pieno rende **cercabili** anche i segreti incollati durante il lavoro (password, chiavi, IP). Scelta consapevole (opzione D): l'archivio è un contenitore di dati personali, la protezione è l'**accesso** (gateway OAuth 2.1 + path-secret, owner-only), non la redazione. Nuova sezione **"Dati sensibili e privacy"** in [docs/ARCHIVE.md](docs/ARCHIVE.md): cosa contiene, che chiunque abbia accesso lo trova con una query, e che una strategia di redazione/cifratura va decisa **prima** di condividere o esporre l'archivio. Chiude **#24**.

## [0.19.1] — 2026-07-13

### Fix — `studio_rename` ora funziona (nb1777-mcp)

Affrontando la issue #21 (che segnalava 4 comandi disallineati alla CLI `nlm`): verificando alla fonte, **tre erano già a posto** — la *source family* era stata allineata a `nlm` 0.7.x in un commit precedente, con i relativi contract test. L'unico ancora rotto era **`studio_rename`**, sfuggito perché il contract test copriva `source` ma non `studio`.

- **`studio_rename`** passava `notebook_id` come argomento posizionale, ma `nlm studio rename` vuole `ARTIFACT_ID NEW_TITLE` (l'artifact id è globale, niente notebook — a differenza di `studio delete`, che invece lo richiede). L'id di troppo faceva slittare gli argomenti → *"unexpected extra argument"*, comando **inutilizzabile**. Ora `nb_id` resta nella firma MCP ma **non** si inoltra alla CLI.
- **Contract test esteso a `studio`** (`rename`/`delete`): blocca proprio l'asimmetria che aveva ingannato il wrapper (rename senza notebook, delete con).
- Validato con `nlm` reale sul VPS: 3 posizionali → errore di parsing; 2 posizionali → comando ben formato.

Chiude #21.

## [0.19.0] — 2026-07-11

### archive-mcp: ricerca onesta, leggibile e potente

Emerso da un collaudo sperimentale della ricerca (paper con 4 subagent, ~130 chiamate): l'FTS5 era potente ma con un difetto capitale, e mancavano strumenti per leggere e misurare. Riscrittura della logica di ricerca, retrocompatibile.

- **Bug capitale — falsi negativi silenziosi (fix).** Un errore di sintassi FTS5 è un `sqlite3.OperationalError`: prima veniva **inghiottito** (`db.py`) e `search` restituiva lista vuota, indistinguibile da "nessun risultato" — lo strumento nato per non dimenticare produceva l'illusione opposta ("non ne abbiamo mai parlato" per un trattino non quotato). Ora una query malformata **solleva un errore parlante** che spiega come correggerla; i 0-risultati veri restano 0.
- **Auto-quoting difensivo (smart mode, default).** I termini con caratteri speciali (`flutter-elinux`, `0.7.9`, `github.com`) vengono quotati dal server prima della `MATCH` — la trappola numero uno sparisce senza che il chiamante debba saperlo. Conservativo sulle query avanzate (NEAR, parentesi, `col:term`): le lascia intatte, con fallback all'originale. `raw=true` per passare la query così com'è.
- **Docstring-cookbook.** La docstring di `search` — ciò che ogni Claude client legge *prima* di cercare — ora contiene le regole dure (operatori MAIUSCOLI, doppia lingua, prefissi, quoting, protocollo dello zero): previene l'errore a monte, lato client.
- **Nuovi tool.** `count(query)` (frequenze/prevalenze, prima impossibili); `get_context(uuid, before, after)` (i messaggi attorno a un risultato col **contenuto pieno**, supera il troncamento dello snippet); `describe_databases()` (righe, intervallo date, etichette, **snapshot** di freschezza per DB). `list_databases` invariato per compatibilità col connettore.
- **Ricerca più espressiva su `search`** (parametri opzionali, retrocompatibili): `sort` (`rank`/`newest`/`oldest`), `since`/`until`, `project`, `snippet_tokens`; su più DB il **`limit` è globale** e i risultati sono **fusi e ri-ordinati per rilevanza**, non più concatenati per DB. Ogni riga porta `snapshot` (freschezza del DB) — cura il "paradosso della memoria che invecchia".
- **Primi test del servizio.** `archive-mcp` non aveva alcun test: nuovo modulo `fts.py` (stdlib-only, come `archive_indexer`) con 20 test, in CI via `uvx pytest`.

Fuori da questa release, segnalati dal collaudo ma appartenenti ad altri strati: sync automatico del catalogo `masterIndex1777` (bibliotecario1777/NotebookLM, non vps1777) e le skill "Registro delle Promesse"/"Verificatore di Memorie" (pattern per `create1777`).

## [0.18.1] — 2026-07-10

### Fix — la pagina admin non propone più downgrade (e il checker non ci casca)

Caso reale: 2 minuti dopo la publish della v0.18.0, `/releases/latest` di GitHub ha servito dalla cache **v0.16.1** (più vecchia perfino della v0.17.0 di 4 ore prima) — l'endpoint non è monotono. La pagina `/admin/update` mostrava «Aggiornamento disponibile: v0.16.1 (sei alla 0.18.0)» col pulsante **"Aggiorna a v0.16.1"**. Il danno reale era già impossibile (la CLI host rifiuta i downgrade dal canale intent — la difesa in profondità ha retto), ma la UI mentiva. Tre livelli sistemati:

- **Checker host (`vps1777 check`)**: `latest` significa "la più nuova NOTA" — se GitHub risponde con una release più vecchia di quella già registrata, la risposta stantia si logga e si scarta (si aggiorna solo `checked_at`). La notifica Telegram parte solo per un **vero** upgrade (prima un downgrade stantio avrebbe notificato "v0.16.1 disponibile (sei alla 0.18.0)").
- **CLI (`vps1777 update`)**: una `latest` naturale più vecchia della versione in esecuzione è un **no-op** con messaggio chiaro, mai un prompt di downgrade. Il downgrade intenzionale resta possibile solo con `--version` esplicito.
- **Pagina `/admin/update`**: banner e pulsante ora usano `version_gt` (stesso gate della Mini App, che era già a posto), il confronto con la versione **in esecuzione** (env, non solo file di stato); check stantio → messaggio esplicativo, niente pulsante; il POST rifiuta comunque un non-upgrade (audit `admin_update_rejected`). Bonus: la conferma del pulsante era un `onsubmit` inline **silenziosamente bloccato dalla CSP** — ora è uno `<script>` con nonce e funziona davvero.

## [0.18.0] — 2026-07-10

### L'export HTML di Telegram si indicizza direttamente

Il formato **HTML è il default** di "Esporta cronologia chat" in Telegram Desktop, e il selettore JSON non è ovvio da trovare: chiedere all'utente di riesportare (come faceva la 0.16.1) era scaricare su di lui un problema del tool. Ora lo zip della cartella `ChatExport_*` si carica **così com'è**, in entrambi i formati.

- Nuovo estrattore `_iter_telegram_html_zip` + `_TgHtmlParser` (**stdlib**, `html.parser`): `div.message[id]` → data completa dal `title` (convertita in ISO ordinabile), `from_name`, `div.text` (entità decodificate, `<br>` → newline, testo dei link preservato); i messaggi **joined** ereditano il mittente precedente; service message e media senza testo saltati; `messages2.html`, `messages3.html`… letti in ordine numerico.
- Se lo zip contiene sia `result.json` sia `messages*.html` vince il **JSON** (più fedele). Avvertenza documentata: non mischiare HTML e JSON della stessa chat nello stesso DB (chiavi di dedup diverse → doppioni).
- Validato su **due export reali** (908 e 964 messaggi): estrazione 1:1 coi `div.text`, zero mittenti orfani, timestamp ISO col fuso, FTS ok.
- 5 test nuovi (50 totali gateway); aggiornati l'help di `/admin/archive` e [docs/ARCHIVE.md](docs/ARCHIVE.md).

## [0.17.0] — 2026-07-10

### Gestione dei DB archivio — lista completa ed eliminazione (admin + Mini App)

Prima i DB caricati erano solo un elenco nome+righe, e per toglierne uno serviva la shell. Ora:

- **Scheda per ogni DB** su `/admin/archive` e nella Mini App (tab Archivio): messaggi, **etichette distinte** e le principali (titoli chat, `project:*`, `design:*`…), dimensione su disco, ultimo aggiornamento. Il tutto da una nuova `db_info()` in `archive_indexer` (stdlib-only, testata).
- **Elimina con conferma** (bottone su entrambe le superfici): rimuove il `.db`, archive-mcp se ne accorge da solo (scan-mode), evento in audit (`admin_archive_delete` / `miniapp_archive_delete`). Irreversibile; il *reset* è elimina + ricarica la fonte con lo stesso nome (il dedup fa il resto).
- **Sicurezza**: il nome da eliminare è risolto **contro il listato reale** della dir (`find_db`, niente path costruiti dall'input → niente traversal); admin dietro CSRF (già centralizzato in `_require_admin`), Mini App dietro Bearer `typ=miniapp`; conferma via `showConfirm` Telegram (fallback `confirm`).
- `/app/api/archive/dbs` ora legge il volume condiviso direttamente (stessa fonte di `/admin/archive`) e ritorna la scheda completa, non più il semplice elenco nomi via MCP.
- CSS admin: stili tabella (prima erano i default del browser) e bottone `danger`.
- 3 test nuovi (47 totali gateway); aggiornati [docs/ARCHIVE.md](docs/ARCHIVE.md) e [docs/MINIAPP.md](docs/MINIAPP.md).

## [0.16.1] — 2026-07-10

### Fix — l'ingest archive non mente più sugli zip

Trovato collaudando `/admin/archive` con dati reali (export claude.ai da 325 MB + export Telegram):

- **Design chats indicizzate.** Nell'export claude.ai i messaggi delle design chats hanno il `content` **annidato** (`{"role", "content"}`), che `extract_text` non gestiva → 0 righe in silenzio. Ora si scende nel dict (ricorsivo) e le design chats entrano, etichettate **`design:<progetto>`** (il loro `title` è sempre il generico "Chat"; l'etichetta utile è il progetto di appartenenza).
- **Zip Telegram Desktop JSON supportato.** Prima ogni `.zip` era assunto export claude.ai; ora il dispatch guarda il **contenuto**: `result.json` (anche in sottocartella `ChatExport_*/`) → estrattore Telegram. Si carica direttamente lo zip della cartella esportata.
- **Mai più "ok, 0 record".** Uno zip **HTML** di Telegram (`messages.html`) viene rifiutato spiegando di riesportare in JSON; uno zip **non riconosciuto** viene rifiutato dicendo cosa ci si aspetta; uno zip riconosciuto ma **senza messaggi estraibili** è un errore (e non lascia un DB vuoto; un DB già popolato resta intatto). Stesso principio del rifiuto dei PDF-immagine.
- 7 test nuovi (44 totali gateway); aggiornati l'help di `/admin/archive` e [docs/ARCHIVE.md](docs/ARCHIVE.md).

## [0.16.0] — 2026-07-09

### Mini App Telegram completa — la plancia mobile di vps1777

Da placeholder a pannello production-ready, aperto dal bot (bottone **Pannello** / `/pannello`), **senza password**: l'identità arriva da Telegram e la verifica il server.

- **4 tab**: *Stato* (gateway, versione con badge release, connettori MCP con URL copiabile, riassunto secret) · *Notebook* (lista NotebookLM + **domanda RAG dal telefono**, con indicatore del tempo per le query lunghe) · *Archivio* (ricerca FTS5, tutti i DB o uno, snippet evidenziati) · *Sistema* (scadenze secret, **update a un tap** con conferma + progress in tempo reale — stesso meccanismo intent+CLI del pulsante admin — e ultimi eventi audit).
- **Backend `/app/api/*`** (10 endpoint JSON, tutti dietro Bearer `typ=miniapp`): il gateway chiama gli upstream MCP direttamente sulla rete backend (`mcp_client.py`); parsing SSE/JSON e initData in `miniapp_core.py` (stdlib-only, 21 test). Frontend *thin*: riusa gli stessi file di stato di `/admin`, zero logica duplicata.
- **Sicurezza**:
  - `initData` verificata **server-side** (HMAC col token bot, scadenza 24h) + **owner-only** (`TELEGRAM_OWNER_ID`, ora passato anche al gateway): un altro utente Telegram riceve 403 anche con initData valida — il bottone del bot non è il gate, il server sì.
  - **`/app/plugins` non è più pubblico**: era raggiungibile senza auth e restituiva gli URL MCP **col gateway secret** (leak). Ora è `/app/api/plugins`, dietro Bearer.
  - CSP con nonce per-risposta sulla pagina; `Cache-Control: no-store` su `/app/auth` e `/app/api/*` (middleware, path-based); niente CSRF necessario (Bearer header, mai cookie).
  - **Anti-downgrade alla fonte**: `available` usa un confronto di versione vero (`version_gt`), non `latest != running` — con un check giornaliero stantio la UI non propone più un downgrade, e il POST update lo rifiuta con 409 (trovato col collaudo E2E live).
- **Bot**: nuovo comando `/pannello` + **menu button** impostato automaticamente all'avvio (`set_chat_menu_button` → `PUBLIC_BASE/app`, solo se https).
- Validato **E2E sul VPS reale**: 29 check (auth positiva/negativa/manomessa, 401 su tutti gli endpoint senza Bearer, RAG reale su NotebookLM, anti-downgrade, CSP) — tutti verdi.
- Doc: nuovo **[docs/MINIAPP.md](docs/MINIAPP.md)**; aggiornati README, SECURITY.md, INSTALL.md, TROUBLESHOOTING.md (launcher BotFather stantio, not-owner), `.env.example`.

## [0.15.2] — 2026-07-09

### Fix/hardening — le pagine admin non vengono più servite dalla cache del browser

- **`Cache-Control: no-store` su tutte le risposte sotto `/admin`.** Le pagine di controllo devono dire *sempre* la verità: prima, una scheda admin già aperta poteva continuare a mostrare un render vecchio (es. la versione nel footer, ferma alla precedente dopo un update) finché non la si ricaricava a mano. Ora ogni navigazione rifetcha. Applicato **path-based nel middleware ASGI** → vale anche per ogni endpoint admin futuro, senza doverlo ricordare handler per handler (stessa logica "difesa a prescindere" del token CSRF). Le risposte non-admin (mini-app `/app`, `/health`, proxy MCP) restano invariate — nessun impatto sullo streaming.
- **Refactor testabile**: il middleware `SecurityHeadersASGI` è stato estratto in `app/asgi_security.py` (puro stdlib) e coperto da `tests/test_asgi_security.py` — la CI gira i test del gateway con `uvx pytest` senza deps pesanti, quindi il modulo dev'essere stdlib-only (come `archive_indexer`). Prima era inline in `__main__.py`, non testato.

## [0.15.1] — 2026-07-09

### Fix — l'installazione ora abilita il timer di check dei secret

- **`vps1777-secrets-check.timer` non veniva abilitato da nessun percorso d'installazione.** `deploy.sh` e `installer/engine.py` *copiavano* la unit in `/etc/systemd/system/` ma la riga `systemctl enable --now` elencava solo `vps1777-check-update.timer` + `vps1777-update.path`, dimenticando il timer dei secret. Risultato: su ogni **nuova installazione** il check settimanale delle scadenze secret (introdotto in 0.15.0) restava **spento** — la notifica Telegram di un secret scaduto non sarebbe mai partita. Scoperto col collaudo di una fresh install reale. Fix: aggiunto `vps1777-secrets-check.timer` alla riga di enable in entrambi i file. (`install_systemd_units` in `tools/vps1777.py` lo abilitava già; le installazioni esistenti vanno allineate a mano con `systemctl enable --now vps1777-secrets-check.timer`.)

## [0.15.0] — 2026-07-08

### Sicurezza — gestione secret (scadenze/notifiche) + oauth refresh rotation

- **oauth: rotazione del refresh token + revoca durevole** (OAuth 2.1 BCP). A ogni uso del refresh il vecchio è revocato e ne viene emesso uno nuovo; la revoca è **persistita su disco** (sopravvive ai restart) e il **riuso di un refresh revocato viene rilevato** (segnale di furto → rifiuto + audit). Prima il refresh non ruotava e la revoca era in-memory (persa al restart). Validato live.
- **Monitoraggio scadenze secret**: nuovo `vps1777 secrets-status [--notify]` — età di ogni secret (dall'mtime), confronto con soglia (signing 90g, admin_pw 90g, gateway 180g, bot 365g), scrive `onboarding/secrets_status.json` e **notifica su Telegram** i scaduti. Timer systemd **settimanale** `vps1777-secrets-check.timer` (installato/abilitato dall'installer).
- **`/admin/secrets`**: da placeholder a pagina vera — età, ultima rotazione e stato di ogni secret + istruzioni di rotazione.
- Roadmap dichiarata: l'auto-rotazione trasparente dei secret di sistema (signing/gateway) richiede un *key-ring con grazia* — rimandata. La gran parte dei secret resta a rotazione **manuale con notifica** (ruotarli a caso romperebbe i connettori attivi).
- Doc: [docs/SECRETS.md](docs/SECRETS.md) → "Scadenze e monitoraggio".

## [0.14.0] — 2026-07-08

### Sicurezza — token CSRF sui form admin (difesa in profondità)

- **Token CSRF** (synchronizer token firmato, legato alla sessione) su tutti i form admin autenticati, sopra a `samesite=lax`. Un form ostile cross-origin non può leggerlo né forgiarlo (non ha la chiave di firma) → la POST fallisce anche se il cookie arrivasse. La verifica è **centralizzata in `_require_admin`**: ogni POST admin — anche uno aggiunto in futuro — è protetto **d'ufficio**, senza doverselo ricordare handler per handler. Il token è iniettato automaticamente in ogni `<form>` da `_layout`.
  - Motivazione (principio): non ci si fida del fatto che "oggi le azioni sono solo POST" — un prodotto in evoluzione può introdurre GET/plugin/contenuto same-site; la difesa deve reggere **a prescindere** dai cambi futuri.
- `jwt_helpers`: nuovo `typ="csrf"`. Il login (pre-auth) resta senza CSRF (login-CSRF non applicabile a un singolo admin noto).

## [0.13.0] — 2026-07-08

### Sicurezza — hardening dell'autenticazione admin

Da audit dell'auth ("sicurezza al massimo"):
- **Password forti obbligatorie** (`rotate-secret.sh admin_password`): policy **min 16** caratteri, **≥3 classi** (minuscole/MAIUSCOLE/cifre/simboli), niente pattern comuni/prevedibili. Le deboli sono **rifiutate a monte**; la generata di default è forte (24 char).
- **`/admin/login`**: rimossa la **pre-compilazione dell'email** admin (non si espone l'utente valido); **rate-limit/lockout per-IP** (5 tentativi / 5 min → blocco 15 min) contro il brute-force da singola sorgente.
- **Content-Security-Policy** stretta sulle pagine admin: `script-src 'self' 'nonce-…'` (**niente `unsafe-inline`** per gli script), niente origini esterne, `frame-ancestors 'none'` (anti-clickjacking), `base-uri 'none'`, `form-action 'self'`, `object-src 'none'`. Gli script inline portano un **nonce** per-risposta.
- **Google Fonts (CDN esterno) rimossi** → font di sistema, nessuna richiesta esterna dal browser admin.
- **Header di sicurezza globali** (middleware **pure-ASGI**, non rompe lo streaming del proxy MCP): `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Strict-Transport-Security` (https). `X-Frame-Options: DENY` + CSP **solo** sulle pagine admin — la mini-app Telegram resta frameable.

La postura preesistente era già solida (bcrypt cost-12, cookie JWT httponly/secure/samesite=lax, errori login generici, secret 0600, anti-open-redirect). CSRF: difeso da `samesite=lax` (i POST cross-site non portano il cookie admin); token CSRF espliciti restano un rafforzamento futuro opzionale.

## [0.12.2] — 2026-07-08

### Sicurezza

- **`/admin/login`**: il delay anti-brute-force ora è **asincrono** (`await asyncio.sleep`, non `time.sleep`). Il `time.sleep` sincrono bloccava l'intero event loop del gateway per 0,5s a ogni login fallito → un attaccante che martellava l'endpoint pubblico poteva renderlo irraggiungibile (DoS). Da audit dell'autenticazione admin (il resto della postura — bcrypt cost-12, cookie JWT httponly/secure/samesite, errori generici, secret 0600, anti-open-redirect — è risultato solido).

## [0.12.1] — 2026-07-08

### Fix

- `vps1777 archive-ingest`: la pulizia dei file temporanei nei container ora usa `compose exec -u root` — i temp sono creati da `docker cp` (root) e l'utente app (uid 1000, con `cap_drop: ALL` → niente `DAC_OVERRIDE`) non poteva rimuoverli. Nessun residuo in `/tmp` dopo l'ingest.

## [0.12.0] — 2026-07-08

### Aggiunto — Archive: OCR/lettura documenti via NotebookLM (`vps1777 archive-ingest`)

- Nuovo comando host **`vps1777 archive-ingest <file> --db <nome> [--verify]`**: usa **NotebookLM come motore OCR/lettura multimodale** per estrarre il testo di file che `pypdf` non sa leggere (PDF-immagine, scansioni, screenshot) e indicizzarlo nell'archivio FTS. NotebookLM è **doer + checker**: trascrive il documento e, con `--verify`, verifica la fedeltà della propria trascrizione. Validato sul reale: PDF-immagine → ~13k caratteri estratti, cercabili in `archive1777`.
  - Orchestrazione che rispetta il confine no-docker.sock: il CLI host copia il file in `nb1777-mcp` (che ha l'auth nlm) → `app.ingest` trascrive su un notebook usa-e-getta (cleanup incluso) → il testo passa al gateway → `archive_indexer` lo indicizza → `archive-mcp` lo scopre (scan-mode).
- `nb1777-mcp`: nuova `core.transcribe_document()` + entrypoint `app.ingest`.
- Pagina `/admin/archive`: box informativo sulla via NotebookLM per documenti/immagini; il messaggio d'errore sui PDF-immagine ora rimanda a `vps1777 archive-ingest`.
- Doc: nuova guida [docs/ARCHIVE.md](docs/ARCHIVE.md) (pagina, formati, ingest via NotebookLM) + link dal README.
- Caveat dichiarato: la trascrizione è generata da LLM, non OCR deterministico → ottima per ritrovare contenuti, non garantita fedele al 100% su layout complessi (per questo il `--verify`).

## [0.11.0] — 2026-07-08

### Aggiunto — Archive: formati PDF e Telegram

- `/admin/archive` ora accetta anche:
  - **`.pdf`** (documenti con **testo**): estratto via `pypdf` e indicizzato. Uno screenshot-PDF (immagine, senza layer di testo) non è indicizzabile senza OCR → messaggio d'errore **chiaro** invece di un DB vuoto silenzioso ("serve OCR — carica il testo sorgente").
  - **`.json`** export **Telegram Desktop** (formato *Machine-readable JSON*): messaggi indicizzati con le *entities* del testo appiattite; i record `service` (pin, join, …) saltati. Il dispatch distingue Telegram (oggetto con `messages`/`chats`) da Claude Code (JSONL) per struttura.
- Nuova dipendenza del gateway: **`pypdf`** (solo per l'estrazione testo dai PDF; gli altri formati restano stdlib).

## [0.10.0] — 2026-07-08

### Aggiunto — Archivio di ricerca popolabile dall'admin (`/admin/archive`)

- Nuovo tab **Archive** nel pannello admin: carichi una fonte, viene indicizzata in un DB SQLite FTS5 cercabile da `archive1777` **subito**, senza restart. Formati (dispatch per estensione):
  - **`.jsonl`** — sessione Claude Code (record user/assistant)
  - **`.zip`** — export account claude.ai: `conversations.json` + `design_chats/` + `projects/docs` (un export reale ≈ 13k messaggi indicizzati in ~6s)
  - **`.md` / `.txt`** — testo/markdown generico, spezzato in chunk (ponte per l'output di altri tool: web2md, lettoremd, pulizia-transcript)
  - **`.db`** — drop-in di un archivio già indicizzato (validato: schema `messages_fts`)
- **Indexer condiviso** `services/gateway/app/archive_indexer.py` (stdlib-only, streaming, idempotente per id): usato server-side dalla pagina **e** runnabile standalone (`python3 archive_indexer.py <input> out.db --project nome`).
- **`archive-mcp` scan-mode**: scansiona `ARCHIVE_DB_DIR` (default `/var/lib/archive/db`) per `*.db` e li scopre **senza restart** (refresh su mtime). `ARCHIVE_DB_PATHS` resta come override per path espliciti fuori dalla dir.
- Il gateway monta `archive-data:rw` (come `nlm-auth`): scrive i `.db` che archive-mcp legge. Confine no-docker.sock rispettato — il gateway scrive un file, archive-mcp lo scopre.
- Fix doc: rimosso `get_conversation` (tool inesistente) dal README di `archive-mcp`; documentati scan-mode e pagina di upload.

## [0.9.3] — 2026-07-05

### Aggiunto — State card NotebookLM opzionale (hook post-update)

- Se `.env` definisce **`VPS1777_STATECARD_NB`** (id notebook), dopo ogni `vps1777 update`/rollback riuscito la VPS fa **upsert idempotente** di una "state card" (versione + contratto tool + rimando a `doctor`, datata) come fonte testuale del notebook — via il nuovo entrypoint `app.statecard` nel container nb1777-mcp. **Best-effort**: un fallimento (auth assente, MCP giù, notebook rimosso) non blocca mai l'update. **Vuoto di default** ⇒ feature spenta. Serve ai contesti che leggono un notebook *senza* l'MCP; la verità viva resta il tool `doctor`. Riusa (dogfooda) i fix `source` di 0.9.1 — list/delete/add.
- `.env.example`: documentati gli opzionali `VPS1777_STATECARD_NB` e `ARCHIVE_DB_PATHS` (come popolare l'archivio che dalla 0.9.1 nasce vuoto).

## [0.9.2] — 2026-07-05

### Aggiunto — `doctor` come verità viva (anti-memoria-stale)

- Il tool **`doctor`** (nb1777) ora riporta **`vps1777_version`** (da `VPS1777_VERSION`, iniettata a ogni release → si aggiorna **da sola** a ogni update del gateway) e un **`contract_note`** che invita a fidarsi degli schemi live dei tool e di `doctor`, non di quirk memorizzati. Una sessione che chiama `doctor` all'inizio vede *quale* build sta interrogando e che i contratti `source`/`studio` sono pinnati e verificati dal contract-test. Rompe la dipendenza dalla memoria per i fatti volatili dell'MCP: la verità del gateway si aggiorna a ogni release, la memoria no.

## [0.9.1] — 2026-07-05

### Fix — nb1777-mcp: famiglia `source` + `studio_download` allineate a nlm 0.7.7

La 0.9.0 aveva **pinnato** `notebooklm-mcp-cli==0.7.7` ma il wrapper (`services/nb1777-mcp/app/core.py`) costruiva ancora gli `argv` di alcuni sottocomandi all'interfaccia precedente. Cinque tool erano di fatto rotti (scoperti da un health-check MCP live, verificati contro l'`--help` del binario):

- **`source_get_content`**: passava `notebook_id` posizionale, ma `nlm source content` 0.7.7 vuole solo `SOURCE_ID` → *"Got unexpected extra argument(s)"*. Fix: `content SOURCE_ID`.
- **`source_rename`**: `nlm source rename` 0.7.7 richiede il notebook come opzione `-n/--notebook` → *"Missing option --notebook"*. Fix: `rename -n NOTEBOOK SOURCE_ID TITLE`.
- **`source_delete`**: passava `notebook_id` come primo `SOURCE_ID` → *"Failed to delete sources"* (failure-mode: cancellare l'oggetto sbagliato). Fix: `delete SOURCE_ID --confirm`.
- **`source_add_*` (return-id)**: ritornavano `sources[-1]`, assumendo che l'ultima fonte in lista fosse quella appena creata — falso con ≥2 fonti (`source_add_url` restituiva l'id della fonte testo). Fix: `_add_and_resolve_id` ricava l'id per **differenza** degli id prima/dopo l'add (fallback loggato in caso di concorrenza sullo stesso account).
- **`studio_download`**: passava `--no-progress`, opzione inesistente in `nlm download` 0.7.7 → download fallito (nell'health-check originale mascherato dal blocco-approvazione MCP a monte). Fix: rimosso.

Tutti e cinque validati **live** su un notebook usa-e-getta (ciclo reversibile, cleanup completo).

### Aggiunto — Contract-test anti-drift wrapper↔`nlm`

- **`services/nb1777-mcp/tests/test_source_cli_contract.py`** + job CI **`contract`**: installa il pin `nlm 0.7.7` e verifica, parsando `--help`, che le firme dei sottocomandi `source *` e `download report` siano quelle su cui `core.py` si appoggia. Un futuro bump di `nlm` che cambia una firma fallisce **in CI**, non in produzione — il pin da solo non basta (la 0.9.0 lo dimostra).

### Cambiato — `archive-mcp` nasce vuoto (first-class)

- `compose.yaml` non cabla più DB SQLite specifici: `ARCHIVE_DB_PATHS` ha default **vuoto**, overridabile da `.env`. Un archivio vuoto è lo **stato normale** di un'installazione nuova (log `INFO`, non più *"degraded mode / SENZA DB"*): ogni utente lo popola coi propri DB FTS5. Il warning resta solo per la misconfig reale (path dichiarato ma file assente). README di `archive-mcp` riscritto in chiave generica.

## [0.9.0] — 2026-07-04

### Aggiunto — Canale di self-update gestito

- **CLI host `vps1777`** (`check`, `update`, `rollback [--with-data]`, `status [--json --probe]`, `version`, `migrate`, `bootstrap`) — il motore unico degli aggiornamenti: backup age + snapshot locale pre-update (`backups/pre-update/`), pull con verifica digest contro `images.lock` del bundle di release, migrazioni, health-gate 180s, **auto-rollback** su fallimento, esito su Telegram. Installata in `/usr/local/bin` da installer/deploy.sh. Manuale utente: [docs/UPDATE.md](docs/UPDATE.md).
- **Pannello admin → tab Update**: card con versione corrente / ultima release / changelog + pulsante **Aggiorna** con progress. Il gateway resta senza privilegi: il pulsante scrive un **intent file** (`onboarding/update_pending_update.json`, validato: schema, semver, TTL, nonce anti-replay) che la systemd **path unit** `vps1777-update.{path,service}` raccoglie ed esegue sull'host. Il footer admin mostra la versione deployata.
- **Check giornaliero + notifica Telegram**: `vps1777-check-update.{service,timer}` — una GET a `api.github.com/releases/latest`, **zero telemetria**; messaggio al owner (una volta per release) + badge nella card admin.
- **Migrazioni idempotenti** (`migrations/`): applicate una volta sola durante l'update, registro nel volume `gateway-data`; contratto in [migrations/README.md](migrations/README.md).
- **Bootstrap one-shot** (`tools/bootstrap.sh` / `vps1777 bootstrap`): converte un'installazione legacy (immagini buildate in locale) al modello pull, senza mai toccare i volumi named.
- **Healthcheck `nb1777-bot`**: file heartbeat `/tmp/nb1777-bot.heartbeat` (unhealthy se mtime > 90s) — il bot long-poll non espone porte.
- **`/health?deep=1`** sul gateway: proba TCP gli upstream MCP (503 se giù); usato dal health-gate dell'update.
- **`tools/restore.sh`**: nuovi flag `--yes` (nessuna conferma) e `--volumes-only <csv>`; accetta anche una **directory snapshot non cifrata** (`backups/pre-update/<dir>`) oltre al `.tar.age`. Default resta interattivo.

### Cambiato — Distribuzione registry-pull

- **`compose.yaml` è PULL-ONLY**: immagini `${VPS1777_IMAGE_BASE:-ghcr.io/neo1777}/vps1777-<svc>:${VPS1777_TAG:-dev}` pubblicate dalla CI di release (firmate cosign, con SBOM). Nessun `build:` in compose.yaml: il build locale vive solo nel nuovo overlay **`compose.build.yaml`** (dev/CI: `docker compose -f compose.yaml -f compose.build.yaml -f compose.dev.yaml up --watch`). Sulla VPS non si builda **mai** (vincolo 4GB).
- **`release.yml`** ora crea anche la **GitHub Release** col runtime bundle (`vps1777-runtime-vX.Y.Z.tar.gz` + `SHA256SUMS` + firma cosign) e marca prerelease i tag `-rc.*`; `:latest` segue solo le stable. trivy scansiona le immagini ghcr `:latest` pubblicate.
- **File `VERSION`** nel repo (specchio del tag, guard in CI). `.env`: `VPS1777_TAG` = versione deployata (scritta **solo** da update/rollback/bootstrap/installer), nuova var `VPS1777_IMAGE_BASE`.
- **Installer (`engine.py`) e `deploy.sh`**: installano l'ultima release via pull (STEP "Immagini + avvio") e il canale di aggiornamento (CLI + unit systemd). Escape hatch build locale: `DEV_BUILD=1` (deploy.sh) / `VPS1777_DEV_BUILD=1` (installer); override versione per rc: `VPS1777_INSTALL_VERSION`. Fallback automatico a build locale se nessuna release esiste.
- **Watchtower (`ops.autoupdate`) declassato**: resta opt-in ma dichiarato **non supportato in concomitanza** col canale gestito (bypassa backup/migrazioni/health-gate/changelog/rollback). Il canale primario è `vps1777 update` / pulsante admin.
- **`tools/backup.sh`**: il MANIFEST registra anche `VPS1777_TAG` e `VERSION`.

### Fix — NotebookLM (nlm 0.7.x) + connector nb1777 (421)

- **Auth NotebookLM allineata a `notebooklm-mcp-cli` 0.7.x**: la CLI non crea più un singolo `auth.json` ma un **profilo** `profiles/default/{cookies.json,metadata.json}`. Aggiornati TUTTI i punti che controllavano `auth.json` (gate `nb1777-mcp/server.py` — il gate reale dei 35 tool — e `auth.py`, semaforo `gateway/onboarding.py`, `nb1777-bot`), il pannello **`/admin/nlm`** (ora accetta un **tar.gz** del profilo, estratto in sicurezza), e i doc (INSTALL, TROUBLESHOOTING, ONBOARDING, ARCHITECTURE, README servizi). Dipendenza **pinnata** a `notebooklm-mcp-cli==0.7.7` (riproducibilità). Trasferimento profilo: `cd ~/.notebooklm-mcp-cli && tar czf nlm-profile.tgz profiles/default` → upload su `/admin/nlm`.
- **Connector nb1777: 421 Misdirected Request** → `nb1777-mcp` aveva la DNS-rebinding protection di FastMCP attiva con `allowed_hosts` che non includevano l'`Host` inoltrato dal gateway (`nb1777-mcp:8003`). Disabilitata (coerente con `archive-mcp`: entrambi dietro il gateway su rete interna; la sicurezza è OAuth + path-secret al gateway). Connector nb1777 ora aggancia i 35 tool.
- **`nlm` non eseguibile nel container** (`No such file or directory: /opt/venv/bin/nlm`) → il venv era costruito in `/build/.venv` e copiato in `/opt/venv`, ma gli **shebang** dei console-script restavano `#!/build/.venv/bin/python` (inesistente nel runtime) → ENOENT all'exec di `nlm`. **Fix**: `UV_PROJECT_ENVIRONMENT=/opt/venv` in tutti i Dockerfile → venv costruito nel path finale, shebang corretti. (Manifesto solo su nb1777-mcp che esegue `nlm`; corretto su tutti per coerenza.)
- **Bot `/lista` muto (KeyError)** → `nb_list` serializza i notebook come N blocchi `content` (uno per notebook, ciascuno un dict); `cmd_lista` leggeva solo `content[0]` e faceva `dict[:30]` → `KeyError` non catturato → handler morto in silenzio. Fix: parsa TUTTI i blocchi (gestisce sia multi-dict che array). Aggiunto **error handler globale** al bot (niente più silenzi: ogni crash di un handler manda un messaggio).
- **Bot Telegram → nb1777-mcp: 406 Not Acceptable** → `_mcp_call` faceva POST senza header `Accept` (MCP streamable-http richiede `application/json, text/event-stream`) e non parsava la risposta SSE. Fix: header corretti + parsing della riga `data:` dell'SSE. Validato: `/lista` ritorna i notebook.
- **`nb1777-mcp` e `nb1777-bot` senza egress** → erano solo sulla rete `backend` (`internal: true`): `nlm` non raggiungeva NotebookLM e il bot non raggiungeva Telegram ("Temporary failure in name resolution"). **Fix**: aggiunti alla rete `ingress` (egress). `archive-mcp` resta solo `backend` (dati locali). Validato live: `nb_list` ritorna i notebook reali.

### Fix — Connector claude.ai end-to-end (OAuth + proxy MCP) — validato live

Catena di 5 bug che impedivano al connector di funzionare, tutti trovati e corretti su VPS reale, ciascuno verificato dal vivo prima del successivo:

1. **PKCE persa** (`"PKCE S256 required"`): il redirect `/authorize → /admin/login` interpolava `next` non-encodato → i parametri PKCE dell'authorize finivano come parametri di `/admin/login` e si perdevano. Fix: `quote(url, safe="")` + guard anti open-redirect.
2. **Loop di login**: il cookie admin era su `path=/admin`, ma dopo il login il flusso va a `/authorize` (fuori da `/admin`) → cookie non inviato → sessione non vista. Fix: cookie su `path=/`.
3. **Proxy MCP rotto** (`"archive1777 returned an error"`): `proxy.py` usava `client.request()` (bufferizza il body) e poi `aiter_raw()` → `httpx.StreamConsumed` su OGNI richiesta MCP. Fix: `build_request` + `send(stream=True)` → streaming corretto (SSE inclusa). Validato: `initialize` → 200 + risposta MCP reale.
4. **DCR in-memory**: le registrazioni connector (Dynamic Client Registration) erano in RAM → ogni restart/rebuild del gateway le perdeva, costringendo a ri-aggiungere il connector. Fix: persistite in `/var/lib/gateway/oauth_clients.json` (volume `gateway-data`). Validato: register → restart → sopravvive.
5. (Vedi sotto) il **502 del Funnel** col comando serve/funnel.

Nota: `archive-mcp` espone **2 tool** (`search`, `get_conversation`) by design; i **35 tool** sono di `nb1777-mcp`.

### Fix — Funnel 502: comando serve/funnel corretto (validato pubblico, HTTP 200)

Primo deploy host-mode riuscito (Funnel "on", cert ok), ma il pubblico dava **502 Bad Gateway**: il `serve status` mostrava `proxy http://127.0.0.1:443` invece di `:8080`. Causa: lanciare `tailscale serve --https=443 <t>` **e poi** `tailscale funnel --bg 443` fa interpretare "443" come *target* (proxy a :443) e sovrascrive il mapping. **Fix**: un solo comando combinato `tailscale funnel --bg --https=443 http://127.0.0.1:8080` (+ `tailscale serve reset` prima, per idempotenza). Validato dal vivo: `https://<host>.ts.net/health` → **HTTP 200** dal pubblico. Corretto in engine.py e deploy.sh.

### Cambiato — Tailscale spostato SULL'HOST (via il sidecar Docker)

Decisione architetturale dopo il debug: **Tailscale non gira più in un container sidecar, ma come servizio sull'host** (installato da installer/deploy.sh). Elimina alla radice i due bug peggiori incontrati: il crash-loop di `containerboot` (bug immagine) e il netns orfano (`network_mode: service:gateway`). `tailscaled` sull'host è robusto, sopravvive ai reboot nativamente, e la config serve/funnel persiste.

- **`engine.py`**: `step_tailscale_host` installa Tailscale sull'host (`install.sh`), fa `tailscale up` con la key, poi `tailscale serve --bg --https=443 http://127.0.0.1:8080` + `tailscale funnel --bg 443` + pre-provisiona il cert. Niente più sidecar, `_relink_tailscale` rimosso. Verifica HTTPS post-reboot via `curl` dall'host.
- **`compose.ingress.tailscale.yaml`**: niente più container tailscale; pubblica solo il gateway su `${GATEWAY_BIND:-127.0.0.1}:8080` (loopback in produzione → solo Funnel; `0.0.0.0` come fallback se il Funnel non parte). Rimosso `ingress/tailscale-serve.json`.
- **`deploy.sh`**: stesso flusso host-mode (main + `--apply`).
- **UI + INGRESS.md**: due metodi auth a pari livello — **auth-key** (semplice, dalla pagina "Add Linux server") e **OAuth client** (automatizza il nodeAttr nell'ACL). Prerequisiti account (MagicDNS/HTTPS/nodeAttr funnel) invariati.
- ⚠ Refactor non testato E2E su deploy pulito (validato a pezzi sul campo) — da verificare al primo deploy da VPS vergine.

### Fix — Funnel Tailscale: crash containerboot + netns + cert (debug su VPS reale)

Sessione di debug end-to-end su VPS reale (con accesso root). Trovati e corretti **tre** problemi che impedivano al Funnel HTTPS di servire (l'URL restava `http://IP:8080`):

1. **[BLOCCANTE] Crash-loop del sidecar Tailscale.** L'immagine `tailscale/tailscale:v1.78.1` ha un bug di `containerboot` (nil pointer in `kubeClient.storeHTTPSEndpoint`) quando `TS_SERVE_CONFIG` è impostato **fuori da Kubernetes** → panic → restart-loop infinito (visto: RestartCount 27). Il nodo lampeggiava in Machines ma non serviva mai il Funnel. **Fix: immagine pinnata a `v1.98.4`** (bug fixato da v1.78.3, PR tailscale/tailscale#14357). Validato dal vivo: dopo il bump il Funnel si attiva.
2. **[BLOCCANTE] netns orfano.** Il sidecar usa `network_mode: service:gateway` (condivide il netns del gateway). Ricreare il gateway (per `PUBLIC_BASE`, o per chiudere :8080) lascia tailscale agganciato al **netns vecchio/morto** → niente DNS, niente proxy verso il gateway. **Fix: `_relink_tailscale()`** — dopo ogni ricreazione del gateway l'engine ricrea anche il sidecar. Validato: il `/health` interno tornava raggiungibile solo dopo il relink.
3. **[MEDIO] Cert Funnel pigro + finestra URL troppo corta.** Il cert HTTPS del Funnel veniva emesso solo alla 1ª richiesta pubblica → timeout. E il polling dell'URL `.ts.net` (60s, prima del reboot) scadeva su VPS fresca. **Fix**: `_warm_ts_cert()` pre-provisiona il cert (`tailscale cert`); finestra di polling estesa a 150s; **l'URL viene ri-derivato e l'HTTPS verificato DOPO il reboot** (stato a regime, netns sano), non solo prima.

Diagnostica del Funnel migliorata (riconosce crash-loop/panic, nodeAttr, cert).

### Fix — Provisioning Tailscale robusta + login admin su HTTP

Dopo un deploy reale: la auth-key non veniva generata (Funnel mai attivo, URL HTTP) e il login admin non procedeva. Diagnosi via API: l'OAuth client falliva la creazione della key con `requested tags [tag:vps1777] are invalid or not permitted` (il client non aveva il tag assegnato), ma l'engine **proseguiva in silenzio** con key vuota → sidecar in standby → HTTP. E su HTTP il cookie admin `Secure` non veniva salvato dal browser → login a vuoto.

- **`step_ts_provision` ora fallisce FORTE e SUBITO** (STEP 3, prima della build): token OAuth e creazione key sono fatali (`DeployError`), con messaggio **azionabile**. Caso-tag riconosciuto esplicitamente: *"l'OAuth client NON è autorizzato al tag tag:vps1777 — assegnaglielo nello scope auth_keys"*. L'ACL resta warning non-fatale (l'attributo può già esserci). Niente più fallback HTTP silenzioso.
- **Cookie admin `Secure` condizionato a `PUBLIC_BASE` https** (`admin.py`): su HTTP (setup locale / onboarding su :8080) il login ora funziona; su HTTPS resta `Secure`. Risolve il "login che non procede senza errore".
- **Checklist UI + INGRESS.md**: reso esplicito il passo critico — nello scope `auth_keys` dell'OAuth client bisogna **selezionare il tag `tag:vps1777`** (la causa reale del fallimento). TROUBLESHOOTING: nuove voci per l'errore-tag e per il login su HTTP.

### Aggiunto — Hardening host + profilo Portainer opzionale

- **Hardening automatico** in `step_prepare`: l'installer ora installa e abilita **`unattended-upgrades`** (patch di sicurezza automatiche) e **`fail2ban`** (anti brute-force SSH). Scelta sicura: **non** tocca `sshd_config` (niente disabilitazione di password/root login), perché il deploy gira via password e si riconnette dopo il reboot — disabilitarli ti chiuderebbe fuori. La disabilitazione password/root è documentata in [OPS.md](docs/OPS.md) come passo manuale post-install (dopo aver caricato una chiave).
- **`compose.ops.portainer.yaml`** (profilo `ops.portainer`): Portainer CE come cruscotto visuale dei container, **mai esposto a internet** — pubblicato solo su `127.0.0.1`, accesso via **tunnel SSH** (`ssh -L 9443:127.0.0.1:9443 ...`). Sta su rete `backend` (internal). Monta il Docker socket (motivo per cui resta locale); il gateway pubblico resta senza socket.
- **`docs/OPS.md`** — nuovo doc che centralizza hardening + profili opzionali (Portainer, Watchtower, backup) e come combinarli. Linkato da README, INSTALL, SECURITY.

### Docs — Sync di coerenza pre-pubblicazione

Audit completo di tutta la documentazione contro il codice attuale. Corretti:

- **Refusi di sicurezza nel README e SECURITY.md** (importante prima del pubblico): UID dichiarato `65532` → in realtà **1000 `app`**; `read_only: true` dichiarato ma **non impostato** nel compose → rimosso, sostituito con i fatti reali (`cap_drop: ALL`, `no-new-privileges`, gateway senza Docker socket). Nome file password `admin_password.txt` → `admin_password_bcrypt.txt`.
- **INGRESS.md**: riscritta la sezione Tailscale — la vecchia "Modalità A" aveva scope errati (`devices:read/write`) e citava un `secrets/ts_oauth.txt` inesistente. Ora descrive il flusso reale: OAuth client con scope `policy_file`+`auth_keys`, tag `tag:vps1777`, i 3 prerequisiti account, e l'automazione ACL+key dell'installer.
- **TROUBLESHOOTING.md**: nuova diagnosi "Funnel non si attiva" coi 3 prerequisiti + comandi e messaggi d'errore reali.
- **SECRETS.md / secrets/README.md / .env.example**: `ts_authkey` non è un Docker secret → vive in `.env` come `TS_AUTHKEY`; rimossi i riferimenti al file inesistente.
- **README / deploy.sh refs**: utente `operator` → `vps1777`; deploy.sh marcato come via CLI per Linux/Mac/WSL (Windows nativo → installer grafico).
- **INSTALL.md**: premesso l'installer grafico come via principale; ONBOARDING/installer README allineati al flusso OAuth.
- Verificato che tutti gli script citati nei doc esistano (`setup.sh`, `deploy.sh`, `tools/rotate-secret.sh`, launcher).

### Aggiunto — Tailscale Funnel automatico via OAuth client

Il deploy Tailscale ora attiva il **Funnel HTTPS in automatico** partendo da un **OAuth client** (invece della sola auth-key, che non bastava: il Funnel richiede prerequisiti a livello di account che la key non porta — nodeAttr `funnel` nell'ACL, HTTPS Certificates, MagicDNS).

- **Form**: la sezione Tailscale chiede **OAuth Client ID + Secret** (la auth-key diretta resta come modalità avanzata, nascosta). Aggiunta una **checklist dei 4 passi una tantum** con link diretti: crea account → abilita MagicDNS + HTTPS in admin/dns → crea OAuth client (scope `policy_file` write + `auth_keys`, tag `tag:vps1777`) → incolla le credenziali.
- **engine**: nuovo `step_ts_provision` che gira **sul PC** (urllib, niente dipendenze): ottiene il token OAuth, **scrive il nodeAttr `funnel` nell'ACL** del tailnet (merge idempotente, preserva il resto), e **genera una auth-key taggata single-use** che finisce in `.env`. **Il client-secret non lascia il PC**: sulla VPS arriva solo la key usa-e-getta.
- **Diagnostica reale**: se il Funnel non parte, l'engine legge i log del sidecar e dice la causa esatta (nodeAttr mancante / HTTPS non abilitato / prerequisiti) con il link per risolvere, invece di un avviso generico.
- I 2 toggle MagicDNS e HTTPS Certificates restano manuali (Tailscale non espone API per quelli — è un consenso umano *by design*). Resta il fallback HTTP:8080 se i prerequisiti mancano.
- ⚠ La logica di merge ACL è verificata offline; le chiamate live all'API Tailscale (token, scrittura ACL, creazione key) vanno validate al primo deploy reale con un OAuth client vero.

### Fix — La password admin viene sempre mostrata alla fine

- La schermata finale mostrava "(già impostata)" al posto della password quando la VPS aveva già `secrets/admin_password_bcrypt.txt` da un deploy precedente: la generazione era dentro un `if [ ! -s ... ]`, quindi su VPS non del tutto vergine la password non veniva rigenerata né emessa (`RESULT_ADMIN_PWD` assente → fallback inutile in UI).
- **Ora la password admin è una credenziale per-installazione: viene (ri)generata sempre fresca a ogni deploy e mostrata sempre.** `gateway_secret`/`oauth_signing` restano stabili (il primo è negli URL connector). La pipeline garantisce coerenza: il bcrypt aggiornato in STEP 3 viene riletto dal gateway dopo il reboot di STEP 7, quindi la password mostrata è quella valida.
- UI: il fallback (raro) ora rimanda alla procedura di reset invece del confuso "(già impostata)".

### Fix — Il deploy sopravvive al refresh/chiusura della pagina

- **Disaccoppiato il deploy dalla connessione HTTP.** Prima `engine.run()` veniva iterato *dentro* la risposta HTTP di `/api/deploy`: aggiornare o chiudere la pagina chiudeva la connessione → `BrokenPipeError` → il generatore si fermava a metà e l'installazione moriva, tornando al form. Era il problema ricorrente del "refresh che riazzera tutto".
- **Ora il deploy gira in un thread lato server** che accumula le righe in un buffer in memoria (`installer.py`). La UI non *esegue* più il deploy: lo *guarda*.
  - `POST /api/deploy` avvia il thread e ritorna subito; un secondo POST mentre gira **non** lo duplica.
  - `GET /api/stream?from=N` fa replay del buffer da `N` e poi segue il live (tail) fino a `__EXIT__`.
  - `GET /api/status` dice se c'è un deploy in corso/finito + secondi trascorsi.
- **`ui.html`**: al caricamento interroga `/api/status` e, se trova un deploy vivo o appena concluso, si **riaggancia** al buffer (replay completo della console + seguito) invece di ripartire dal form. Il timer riprende dal tempo reale. Se la connessione cade a metà, riconnette da sola. Rimosso il guard `beforeunload` (non più necessario: il refresh è sicuro).

### Aggiunto — Deploy production-ready con Tailscale (one-shot)

- L'engine, quando ingress=Tailscale + auth-key nel form, ora porta la VPS a **production al reboot**:
  - attende login Tailscale + Funnel, ricava URL `.ts.net`, imposta `PUBLIC_BASE`
  - **verifica il Funnel** (`tailscale funnel status`); se attivo → `production=True`
  - **STEP finalize**: in production riavvia *senza* `compose.onboarding` → **chiude la porta 8080 in chiaro** (resta solo HTTPS via Funnel)
  - **STEP reboot**: dopo il riavvio verifica che `https://<host>.ts.net/health` risponda
  - se il Funnel non parte (es. non abilitato nell'account Tailscale) → lascia 8080 come fallback + avviso
- Step rinumerati 1/7…7/7. `RESULT_HTTPS_OK` per la UI.


### Aggiunto — Motore Python cross-OS (L2b)

- **`installer/engine.py`** — deploy engine in Python puro via **paramiko**: si connette alla VPS (password o key), carica il repo via **SFTP** (tar in memoria, esclude .git/secrets/venv), ed esegue gli step **direttamente via SSH** — prepara Docker+Compose+utente, genera `.env`/secret (random + bcrypt sulla VPS), `compose up --build`, ricava URL Tailscale, reboot test, raccoglie `RESULT_*`. Niente bash/sshpass sul PC.
- **Cross-OS vero**: l'installer grafico ora gira su **Windows nativo** (senza WSL), Mac e Linux — il PC esegue solo Python, la VPS (Linux) riceve i comandi shell. `installer.py` usa l'engine al posto di `deploy.sh`+sshpass.
- I launcher `launch.sh`/`launch.bat` installano **paramiko** automaticamente se manca (`pip install --user paramiko`). Fallback robusto se paramiko assente (la UI lo segnala).
- `deploy.sh` (bash) resta come opzione CLI per Linux/Mac/WSL.

### Aggiunto — Installer grafico locale (L2)

- **`installer/`** — installer web che gira sul PC dell'utente, esperienza "app": doppio-click su `launch.sh`/`launch.bat` → si apre una UI nel browser (`127.0.0.1:8777`) → form con validazione live + semafori → pulsante **Installa** attivo solo quando tutto è verde → avanzamento live → schermata finale con URL, password admin, connector claude.ai.
  - `installer.py` — mini-server Python stdlib (zero dipendenze). Endpoint: `/api/check` (test SSH live con sshpass), `/api/deploy` (lancia `deploy.sh` in streaming ndjson), `/api/env`. Bind solo 127.0.0.1; le credenziali non lasciano il PC.
  - `ui.html` — single-file, design 1777 (Fraunces + JetBrains mono + corallo). Wizard 4 sezioni (VPS / Admin / Ingress / Bot), semafori per sezione, gating del pulsante, console live colorata, schermata risultati con copy-to-clipboard.
  - `launch.sh` / `launch.bat` — doppio-click cross-OS.
- **`deploy.sh` reso pilotabile**: `NONINTERACTIVE=1` + variabili d'ambiente (`VPS_IP`, `VPS_PASS`, `ADMIN_EMAIL`, `INGRESS_NUM`, `TS_AUTHKEY`, `TG_TOKEN`, `GEN_PWD`...) → l'installer lo guida senza prompt. `ask`/`ask_secret` saltano se la variabile è già valorizzata.
- **Auto-URL Tailscale**: se l'auth-key è fornita al deploy, dopo l'avvio `deploy.sh` ricava l'URL `*.ts.net`, imposta `PUBLIC_BASE` e riavvia il gateway — deploy one-shot con URL HTTPS già attivo.
- **Righe `RESULT_*`** machine-readable in coda al deploy (URL, SECRET, admin email/password, setup URL) — l'installer le parsa per la schermata finale.

### Aggiunto — Onboarding panel (F10)

- **`/admin/setup`** — pannello web di onboarding in timbro 1777 (Fraunces display + JetBrains mono + accent corallo, dark profondo). Mostra lo stato dei componenti a semafori (Tailscale / URL / NotebookLM / Bot) e raccoglie i dati mancanti via form: Tailscale auth-key, token bot + owner id, PUBLIC_BASE opzionale, link all'upload `auth.json`. Salva in `onboarding/pending.json` (bind-mount), senza che il gateway abbia privilegi Docker o accesso ai secret host.
- **`deploy.sh --apply`** — modalità che dal PC legge `pending.json` via SSH e applica: scrive i Docker secret + `.env`, fa `tailscale up`, ricava l'URL `*.ts.net`, imposta `PUBLIC_BASE`, riavvia i servizi **chiudendo la porta 8080** di onboarding, cancella `pending.json`. Separazione netta "raccolta dati (web)" vs "applicazione (deploy.sh con SSH+sudo)".
- **`compose.onboarding.yaml`** — override che espone il gateway su `<IP>:8080` durante il primo setup (risolve il chicken-egg: pannello raggiungibile prima che Tailscale sia attivo). `deploy.sh` lo include all'avvio, `--apply` riavvia senza, chiudendo la porta.
- **CSS admin elevato a timbro 1777**: Fraunces per i titoli, glow sui semafori, gradiente corallo, cura spaziature. Nav tabs: Setup · NotebookLM · Secrets · Audit. `/admin` ora atterra su `/admin/setup`.
- **`docs/ONBOARDING.md`** — flusso completo in 4 passi + spiegazione del perché non è tutto-web (gateway non privilegiato per sicurezza).

### Fix pre-deploy (review statica completa)

Audit statico di tutto il path di deploy prima del primo test reale. 6 problemi trovati e risolti:

- **[BLOCCANTE] Python version mismatch**: builder `python:3.12-slim` → runtime `distroless/python3-debian12` (= Python 3.11). Il venv 3.12 non gira su runtime 3.11 → container crash-loop. **Fix: abbandonato distroless**, tutti e 4 i servizi ora usano `python:3.12-slim` non-root (builder = runtime). Costo ~30MB/img, beneficio: zero mismatch, shell per debug, permessi gestibili. Distroless rivalutabile in hardening futuro.
- **[BLOCCANTE] Healthcheck `/health` sui FastMCP**: archive-mcp e nb1777-mcp espongono solo `/mcp`, nessun `/health` → `urlopen` 404 → container `unhealthy` per sempre → `nb1777-bot` (depends_on service_healthy) non parte mai. **Fix: healthcheck su TCP socket** (`socket.create_connection`).
- **[MEDIO] Permessi volumi**: volumi named root-owned vs processi non-root → scritture fallite (audit log, upload /admin/nlm, auth.json). **Fix: tutti i servizi girano come UID 1000 "app"**, i mountpoint creati con `chown app:app` nel Dockerfile (il volume vuoto eredita i permessi al primo attach). UID condiviso → volume `nlm-auth` accessibile da gateway+nb1777-mcp+bot.
- **[MEDIO] Bot crash-loop**: `TELEGRAM_OWNER_ID=""` → `ValidationError` su int; token vuoto → `sys.exit(1)` → restart-loop infinito. **Fix: validator `IntOrZero`** (""→0) + bot in **standby** (sleep) se token manca, invece di crashare.
- **[MEDIO] Pacchetto MCP incoerente**: `nb1777-mcp` importava l'SDK ufficiale `mcp.server.fastmcp` ma il pyproject dichiarava `fastmcp` (pacchetto diverso) → ModuleNotFoundError. **Fix: uniformato tutto sull'SDK ufficiale `mcp>=1.2.0`** (archive-mcp, nb1777-mcp, example-mcp), `FastMCP(host,port,stateless_http)` nel costruttore + `mcp.run(transport)`.
- **[MEDIO] PUBLIC_BASE vuoto con Tailscale**: l'URL `*.ts.net` si conosce solo post-login → OAuth issuer a loopback → connector claude.ai fallisce. **Fix: documentato** in TROUBLESHOOTING (set PUBLIC_BASE + restart gateway dopo il login Tailscale).
- **compose.ingress.tailscale.yaml**: rimosso `hostname` (conflitto con `network_mode: service:gateway`), gateway resta su rete `ingress` (egress per Tailscale), tolto `--advertise-tags` (richiede OAuth tag).

### Aggiunto

- **`deploy.sh`** — deploy one-click dal PC locale via SSH. Chiede IP/user/password + config (email admin, OWNER_ID, ingress, token), poi: installa Docker+Compose v2, crea utente `operator`, trasferisce il repo (tar over SSH), genera `.env`+secrets (random + bcrypt) in batch, `docker compose up -d --build`, **riavvia la VPS e verifica che i container ripartano al boot**, stampa gli URL finali. Supporta auth password (sshpass) o SSH key. Pulisce known_hosts stale (VPS riformattata).
- `services/nb1777-mcp`: porting completo dei 35 tool MCP dal vecchio stack (`core.py` 653 righe + `server.py` 417 righe) — notebook/source/chat/studio (9 artefatti)/doctor.
- `plugins/example-mcp` + `plugins/example-bot`: scheletri per estendere lo stack con MCP/bot propri.
- `gateway`: endpoint `/app/plugins` (JSON dei servizi attivi per la Mini App tab "I miei plugin").
- Scaffold iniziale del progetto: README, LICENSE (MIT), CONTRIBUTING, CODE_OF_CONDUCT (Covenant 2.1), SECURITY, CHANGELOG
- Struttura cartelle Docker compose: `services/` (4 servizi core) + `plugins/` (estendibile) + `secrets/` + `tools/` + `docs/`
- `compose.yaml` base + override per dev (Watch hot-reload) e ingress modulare (Tailscale | Caddy | Cloudflared)
- `setup.sh` wizard interattivo per setup primo install
- `.github/` workflows scheletro: CI (lint + test + build), release-ghcr, trivy vuln scan

## Storia precedente

Le iterazioni precedenti (snapshot installer bash) vivono nel repo `notebookllm1777` che NON è incluso in questo progetto. Lezioni apprese in quella sessione:

- Bash multi-stage + Python heredoc + sudo + service user + systemd-user = troppe cose intrecciate, esplode in modo non riproducibile
- Cross-user permission gymnastics (operatore vs service) si risolve con container isolation
- Idempotenza fragile con `set -euo pipefail` → si risolve con container immutable
- L'install OAuth flow via browser per nlm auth è il design-win da preservare (`/admin/nlm`)
