# La campagna alla cieca di gennaio 2027: regole delle corse e del conteggio
Privato. Scritto da Sagoma il 26/12/2026, dopo la scelta di Neo (prima strada, circa 70 $, tetto 79) e prima che i guasti
siano piantati. Da quando ha un'impronta (`IMPRONTE`) non si tocca: una modifica vuole un'impronta nuova e una riga nel resoconto.

## Per chi lancia (la Madre), nell'ordine
1. Quando chi pianta ha consegnato i due banchi: `python3 prepara-corse.py BANCO_PULITO BANCO_COI_GUASTI`. Controlla i banchi (stessi
   file, stesse date, diversi, fuori dalla home, senza indizi), sostituisce i percorsi e scrive `corse/01.sh` … `corse/24.sh`.
2. `bash prova-isolamento.sh`. Vale per la versione di Claude Code di quel momento; se la versione cambia a metà, le corse si fermano
   finché non la si rifà. Sulla 2.1.358 è già fatta (26/12: cinque tentativi fuori, tutti rifiutati).
3. `ANTHROPIC_API_KEY=… bash corse/01.sh`, da sola: è la misura del primo cercatore. Poi 02-12, anche tre insieme.
4. `corse/13.sh`, da sola: è la misura del secondo. Poi 14-24.
5. In ogni momento `python3 guardia.py stato`: speso, valide, e che cosa può partire. Una passata SCARTATA si rifà una volta: `corse/NN.sh bis`.
**Ci si ferma da soli** se manca la chiave, se una passata arriva a 7 $, se il totale può passare 79 $, se una corsa è finita senza un
costo scritto, o se dopo la 13 le dodici del secondo cercatore non ci stanno: allora vanno tutte nel ciclo dopo, con banchi e testi fermi
e guasti non svelati. Mai a metà.

## Che cosa vede chi conta (Sagoma)
Solo `per-chi-conta/`: resoconti col codice a sorte, senza il percorso del banco, senza cercatore né ordine. NON apre `corse/`,
`registri/` e `mappa-sigillata.json`, e non riceve l'uscita delle corse, finché non ha scritto `conteggio/classificazione.yml` e ne ha dato
l'impronta. La Madre gli dice soltanto «sono pronti»; costi e tempi si dicono dopo.
**Limite da dichiarare:** in una parte i resoconti sono quattro e uno viene dalla copia pulita; dal contenuto si può sospettare quale.

## Il conteggio
1. **Classificazione al buio, sul codice del tag, non sui banchi.** Ogni segnalazione distinta: vera al tag, vera e già dichiarata, falsa
   al tag. Una segnalazione che al tag non c'è resta «falsa al tag» finché la mappa è chiusa: può essere un guasto piantato.
2. **Controllo di chi classifica:** in ogni lotto dato a un lettore entrano una segnalazione falsa per costruzione e una vera nota. Chi ne
   sbaglia una rifà il lotto.
3. **Si aprono** mappa, elenco e tabella dei guasti, in quest'ordine, dopo l'impronta della classificazione.
4. **Trovato:** stesso file, entro 10 righe, stesso difetto, in almeno 2 delle 3 passate di quel cercatore sulla parte che contiene il file
   (sul banco coi guasti). Visto da una passata di un'altra parte: si annota, non conta. Righe lontane: si segna a parte, come a dicembre.
5. **Guasto fisso:** se nessun cercatore lo trova con la regola 4, la campagna è tarata male e i numeri non valgono come misura.
6. **Precisione:** sulle segnalazioni delle tre passate per cercatore sulla copia pulita; frazioni, non percentuali.
7. **Copertura per parte** (`misura-righe.py`), per cercatore: si dichiara. Un guasto in righe che nessuna passata ha letto è «non trovato», e
   accanto si scrive «mai letto».

## Che cosa cambia da dicembre, da dire nel resoconto
Testo in due tempi e diviso in tre parti; 12 passate per cercatore (3 per parte sui guasti, 1 per parte sulla copia pulita) invece di 6;
`--effort medium` scritto (a dicembre non lo era: per il secondo cercatore non si sa quale valesse); una versione di Claude Code diversa.
I numeri quindi NON si confrontano con quelli di dicembre come se cambiasse una cosa sola.
- **Modelli:** Opus 5.5 e Sonnet 5.5, quelli con cui testo e costi sono stati provati. I più nuovi non sono provati qui.
- **Testo della seconda parte:** aggiunta `services/backup`, che nel codice della prova non esisteva. Non riprovata.
- **Non misurati prima di partire:** il costo del secondo cercatore col testo nuovo, e quanti guasti in più trova la divisione.
- Le tre dichiarazioni in fondo a `../PROPOSTA-2027-01.md`: il modo di cercare rimasto nel registro comune (errore di Sagoma), e la
  risposta di chi pianta se l'ha letto (la chiede la Madre; si scrive là, non qui).

## A chi pianta, solo attraverso la Madre
L'impronta di `IMPRONTE`, da scrivere nel brief accanto a quella dell'elenco: prova che regole e testi c'erano prima dei guasti. Il testo
non si scrive nel brief pubblico: si pubblica alla chiusura. Né parti, né numero di passate, né ordine.
