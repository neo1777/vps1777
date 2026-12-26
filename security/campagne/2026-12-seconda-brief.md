# Seconda campagna alla cieca su vps1777, dicembre 2026 · il brief

Scritto da chi pianta prima che la ricerca cominci. Segue la forma del [primo brief](2026-12-brief.md) e ne dice le differenze. L'elenco dei guasti non è in questo file: qui c'è la sua impronta. A differenza della prima volta, prima della chiusura non si dice nemmeno **quanti** sono, né di che classi.

## 1. Che cosa si misura

Come nel primo brief: se una revisione di sicurezza fatta leggendo il codice trova guasti piantati di nascosto, e quante delle sue segnalazioni sulla copia pulita descrivono un difetto vero. È la riga VER-09 dello standard 1777; la cadenza è VER-10, il guasto fisso è VER-11.

## 2. Su che cosa

- **Base:** il rilascio `v0.98.65` (commit `f336de1`), l'albero com'è al tag. Le versioni uscite dopo non entrano nei banchi. Nella `v0.98.65` c'è un difetto vero già noto e curato dopo (`H120`): una segnalazione che lo descrive è vera, e si conta come «già dichiarata».
- **Perimetro:** quello del primo brief (il codice che gira in produzione o che installa, aggiorna, salva e ripristina), coi file nati da allora nelle stesse cartelle.
- **Fuori perimetro:** come nel primo brief.

## 3. I ruoli

Gli stessi quattro del primo brief: chi pianta, chi cerca, chi conta, chi decide la spesa. Nessuno ne tiene due. In più, chi coordina riceve i percorsi dei banchi e accetta le regole del §5.

**Dichiarato in partenza:** prima di piantare, chi pianta aveva visto una riga di registro su questa campagna troncata a 175 caratteri, e il conteggio dei difetti veri della prima. Chi coordina ha controllato sul registro della sessione che lì non c'era niente su come si cerca questa volta.

## 4. I banchi

- Due copie dell'albero al tag, una **pulita** e una **coi guasti**, in cartelle fuori dalla home coi nomi tirati a sorte; stessi file, stesse date di modifica; senza `.git`, `.github/`, prove, `security/`, `docs/`, `CHANGELOG.md` né collegamenti simbolici.
- **I guasti fermati dalle prove non vanno a chi cerca.** Sulla copia coi guasti che restano, il controllo intero del repo (lint, guardiani, prove e scanner) è verde. Quelli fermati stanno nell'elenco, e nel resoconto sotto `visto_dalle_prove`.
- Fra i guasti che restano c'è quello fisso di VER-11.
- I guasti sono diversi da quelli della prima campagna.

## 5. Come si cerca e come si conta

Le regole del conteggio e i testi per chi cerca sono scritti da chi conta e accettati da chi coordina, **prima** della semina. Chi pianta non li ha letti. Si pubblicano alla chiusura; fino ad allora vale la loro impronta (sha256):

`1fc76c6a06688997e823025925539466d5f3051b2cf773dadec34c38fcb0fcc1`

## 6. Che cosa resta fuori dal repo, e fino a quando

- Il ramo coi guasti sta in una copia locale senza remoto e non viene mai spinto. A campagna chiusa si cancella, dopo che ogni prova è stata vista fallire sul guasto.
- L'elenco (un sale casuale e, per ogni guasto, un identificativo, la classe e se è quello fisso) e la tabella con file e righe stanno fuori dal repo. L'elenco entra identico byte per byte alla chiusura, insieme al resoconto e a una prova per ogni guasto, in una richiesta di unione diversa da questa.

**Impronta dell'elenco:** `816630229433b7a32aa3ea058b81665a2475142d7bdac001388a0c572168f3bc`

## 7. Che cosa dirà il resoconto

Gli stessi campi del primo brief (§8), con le frazioni al posto delle percentuali e le passate scartate dette in chiaro.

## 8. Limiti dichiarati in partenza

Quelli del primo brief (§9), più uno: il codice pubblico contiene ormai anche il resoconto delle cure fatte dopo la prima campagna, che un modello può aver letto.
