---
avversario: A2
versione: 0.98.52
commit: aaf9cb6
superfici: [esposizione, segreti.runtime, dati.personali, llm.contenuto-non-fidato, aggiorna.se.stesso, distribuisce, container, host, ci, repo.pubblico]
riletto_da: Sagoma
riletto_il: 2026-12-18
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
- **La macchina**: chi entra nel gateway non deve arrivare all'host, né agli altri servizi.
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

- **Un solo servizio esposto.** Gli altri stanno su una rete interna senza porte pubblicate.
- **Il gateway contenuto.** Non vede il socket Docker né il filesystem dell'host (salvo la cartella
  delle richieste verso la CLI, che le rivalida), e vede solo i segreti che gli servono.
- **Un connettore, un servizio, un permesso.** Scelti dal proprietario sulla pagina di consenso,
  ricontrollati a ogni chiamata e a ogni pezzo di una risposta in streaming; un connettore limitato
  passa solo per elenchi chiusi di metodi e strumenti. La revoca vale dalla richiesta successiva.
- **Contenitori senza privilegi**: utente non root, nessuna capability, file system in sola
  lettura, con un'eccezione dichiarata (il contenitore dei backup).
- **Segreti fuori dai registri**: un filtro li toglie dai registri del gateway e il registro di
  audit riceve la forma di ciò che arriva, non il testo.
- **Aggiornamenti verificati**: firma delle release, aggiornamento che torna da solo alla versione
  di prima se la nuova non si avvia.
- **Backup cifrati con la sola chiave pubblica**: la chiave privata non serve sulla macchina e il
  prodotto non ce la mette; si genera e si conserva sul computer di chi installa.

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
  aprire, e le firme del canale non sono post-quantum: sono scelte datate, con una data di
  revisione («Limiti crittografici dichiarati»).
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

## Come si tiene vero

- Ogni difetto di sicurezza trovato entra nel registro con la sua gravità, l'evidenza nel codice e,
  quando è chiuso, la prova; la CI fallisce se un numero dichiarato nei documenti non torna.
- Questo documento si rilegge quando cambia l'avversario, una superficie della testata o un punto
  di «Cosa NON proteggiamo»; la testata dice su quale codice è stato scritto.
