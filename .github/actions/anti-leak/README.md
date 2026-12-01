# Gate anti-leak, da un altro repository

Fa girare in un altro repo il controllo che vps1777 usa su ogni sua pull request
(`security/check_no_leaks.py`), senza copiarne il file: una copia invecchia, un riferimento a
una versione si aggiorna.

## Che cosa ferma, e che cosa no

**Ferma** (build rossa, e dice *dove*, mai *che cosa*):

- un export di sessione o un transcript di lavoro (`AAAA-MM-GG-HHMMSS-….txt`, `.jsonl`);
- un database (`.db`, `.sqlite`) e una fixture troppo grossa per essere un esempio;
- una credenziale vera: chiavi e gettoni dei fornitori comuni, chiavi private, una password
  scritta dopo la sua parola («password: …»);
- un indirizzo IP pubblico e un nome di tailnet, cioè l'ambiente di qualcuno;
- **per nome, senza aprirli**, i file `.env` e `.env.<qualcosa>` (non `.env.example`),
  `tools/age-recipients.txt`, e tutto ciò che sta in
  `secrets/`, `onboarding/`, `backups/`, `var/`, `releases/`: sono i posti dove vps1777 tiene
  i suoi segreti. `onboarding/` e `releases/` sono parole comuni: se nel tuo repo una delle
  due è un'altra cosa, la dichiari (qui sotto).

**Non cerca dati personali.** Un indirizzo email, un numero di telefono, un nome e cognome, il
testo di un annuncio passano: per questo gate un'email è un valore innocuo. In un repo che
riceve contributi da più persone quello è un controllo a parte, e in ogni caso resta la
rilettura di chi unisce.

## Come si usa

Nel repo ospite, un workflow così (i due `uses:` vanno fissati all'impronta del commit, non al
nome di un tag: un tag si può spostare):

```yaml
name: anti-leak
on:
  pull_request:          # MAI pull_request_target: farebbe girare il codice di chi contribuisce
  push:                  # con i permessi del repo
    branches: [main]
permissions:
  contents: read
jobs:
  anti-leak:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@<impronta>            # vX.Y.Z
        with:
          persist-credentials: false
      - uses: neo1777/vps1777/.github/actions/anti-leak@<impronta>   # vX.Y.Z di vps1777
```

Non servono segreti. Dependabot (ecosistema `github-actions`) propone da sé l'impronta nuova
quando esce una versione; vps1777 esce spesso, quindi conviene un intervallo mensile.

Un solo input, facoltativo: `eccezioni-da`, il commit da cui leggere `.anti-leak.json`. Di
norma si lascia vuoto: su una pull request è la sua base (così chi contribuisce non può
aggiungersi un'eccezione da sé), altrove il file si legge dal disco.

## Le eccezioni del repo ospite

Un falso allarme si dichiara in `.anti-leak.json`, alla radice del repo, una voce per volta e
col suo perché (senza, il file è rifiutato):

```json
{
  "ip_ammessi":      {"203.0.113.9": "l'indirizzo d'esempio del capitolo sulle reti"},
  "tailnet_ammessi": {"rete-finta": "segnaposto usato nel README"},
  "nomi_ammessi":    {"corso2024": "il nome della cartella del corso, non una password"},
  "cartelle_ammesse": {"onboarding/": "la guida per chi arriva: qui non è la cartella dei segreti"}
}
```

(L'indirizzo qui sopra è di quelli riservati agli esempi, che il gate ammette già da sé: sta
lì solo per mostrare la forma.)

`cartelle_ammesse` accetta solo `onboarding/` e `releases/`, scritte così. Dichiararne una
toglie il rifiuto per nome; i file che ci stanno dentro vengono letti come tutti gli altri.
`.env` e `secrets/` non si possono dichiarare: quei nomi vogliono dire la stessa cosa in ogni
repo. Nemmeno `backups/` e `var/`: lì dentro sta bene un archivio che il gate non sa leggere,
e il rifiuto per nome è l'unico presidio (se ti servono, apri una issue su vps1777).

Su una pull request il file si legge **dalla base**, non dalla pull request: chi contribuisce
non può aggiungersi l'eccezione che gli serve. Un'eccezione nuova vale dalla pull request
*dopo* quella che la introduce, cioè dopo che chi cura il repo l'ha letta e unita. Il gate
stampa sempre quali eccezioni sta applicando e da dove le ha lette.

## I limiti, detti in chiaro

- Con `pull_request` gira il workflow **com'è nella pull request**: chi contribuisce può
  modificarlo. Se lo toglie, il controllo obbligatorio non arriva e l'unione resta bloccata;
  se lo svuota tenendone il nome, passa. Una pull request che tocca `.github/` va letta.
- Guarda i file della pull request, non la sua storia: un segreto aggiunto e tolto in due
  commit della stessa pull request resta nei commit. Unire «a commit solo» (squash) lo lascia
  fuori dal ramo principale, non dalla pull request.
- Riconosce le forme che conosce. Una credenziale di un fornitore mai visto, scritta senza
  una parola che la annunci, passa.
