# Dati personali riconoscibili per forma, da un altro repository

Fa girare in un altro repo `security/check_dati_personali.py` di vps1777, senza copiarne il
file. È il compagno del [gate anti-leak](../anti-leak/README.md): quello cerca credenziali e
transcript, questo i dati di una persona. Si usano insieme.

## Che cosa vede, e che cosa no

**Vede** (build rossa):

- indirizzi email (non quelli sui domini riservati agli esempi, come `example.org`);
- numeri di telefono: col prefisso internazionale, o cellulari italiani comunque raggruppati;
- link al profilo di una persona (LinkedIn, WhatsApp, Facebook);
- codici fiscali e IBAN, solo se il carattere di controllo torna;
- i file che il repo dichiara «da non pubblicare mai»;
- tutto questo anche **dentro** i documenti che sono uno zip di testo (`.xlsx`, `.docx`,
  `.odt`…) e nei **nomi** dei file.

**Non vede** i nomi di persone, i testi, una storia che fa riconoscere qualcuno: non hanno una
forma, restano a chi unisce. Non legge dentro PDF e immagini, e lo dice a ogni corsa («non
letti»). Un telefono fisso italiano senza prefisso internazionale non lo vede: somiglia troppo
a un numero qualunque.

Il dato trovato non viene mai stampato intero, perché i log della CI di un repo pubblico sono
pubblici: file, riga, tipo, due lettere in testa e in coda, la lunghezza.

Esce 0 se non trova niente, 1 se trova, 2 se non ha potuto guardare.

## Come si usa

Nel workflow del repo ospite, accanto al gate anti-leak (i `uses:` fissati all'impronta del
commit):

```yaml
on:
  pull_request:          # MAI pull_request_target
permissions:
  contents: read
jobs:
  dati-personali:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@<impronta>            # vX.Y.Z
        with:
          persist-credentials: false
      - uses: neo1777/vps1777/.github/actions/dati-personali@<impronta>   # vX.Y.Z di vps1777
```

Su una pull request guarda **solo le righe che la pull request aggiunge**; su un push, o
lanciato a mano, tutto il repo. In locale, prima di aprire una pull request:

```
python3 security/check_dati_personali.py --base origin/main    # dentro un clone di vps1777
```

Un solo input, facoltativo: `base`, il commit rispetto a cui guardare solo ciò che è stato
aggiunto. Di norma si lascia vuoto: su una pull request è la sua base, altrove si guarda tutto
il repo.

## La configurazione del repo ospite

Facoltativa, in `.dati-personali.json` alla radice:

```json
{
  "ammessi": ["contatti@example.org"],
  "ammessi_regex": ["@users\\.noreply\\.github\\.com$"],
  "file_vietati": ["STATO.md", "Tracker_candidature*.xlsx", "token.txt"],
  "non_guardare": ["guida/guida.pdf"],
  "perche": {"guida/guida.pdf": "la guida impaginata: la controlla chi la pubblica"}
}
```

`perche` non cambia che cosa si guarda: è il posto dove scrivere la ragione di ogni eccezione,
per chi rilegge. Per un repo ospite è facoltativo: il controllo non lo pretende (vps1777 lo
pretende da sé stesso, con una sua prova). Una chiave che non è fra queste cinque ferma il controllo (esce 2): un refuso
spegnerebbe una regola in silenzio. `non_guardare` vince su `file_vietati`: così si può vietare
`*.pdf` e lasciare stare il PDF che c'è già.

I `file_vietati` non guardano le maiuscole: `*.pdf` ferma anche `CV.PDF`. Le eccezioni di
`non_guardare` invece sono esatte: `guida/guida.pdf` non ammette `Guida/GUIDA.PDF`.

Su una pull request la configurazione si legge **dalla base**, non dalla pull request: chi
contribuisce non può portarsi dietro la sua lista di «ammessi». Un'eccezione nuova vale dalla
pull request dopo quella che la introduce.

## I limiti, detti in chiaro

- Riconosce una forma, non una persona: un numero di dieci cifre che comincia come un cellulare
  scatta anche se è una misura in byte. Si dichiara fra gli `ammessi`.
- Un PDF o un'immagine nuovi passano con la sola riga «non letti». In un repo dove un PDF
  aggiunto è con buona probabilità un curriculum, conviene metterli fra i `file_vietati`.
- Su una pull request, quando il clone è corto e la storia comune non c'è, il confronto è
  diretto fra la base e la testa: se `main` è andato avanti dopo l'apertura della pull request
  può contare righe che non sono sue. Sparisce rilanciando il controllo (la base si aggiorna) o
  allineando il ramo.
- Come ogni controllo su `pull_request`, gira il workflow com'è nella pull request: una pull
  request che tocca `.github/` va letta.
