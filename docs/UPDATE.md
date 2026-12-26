# Aggiornamenti — vps1777

vps1777 si aggiorna **come un software qualunque**: versioni numerate
([SemVer](https://semver.org)), changelog, un comando (o un click) per
aggiornare, backup automatico prima, **rollback automatico** se la nuova
versione non torna in salute.

Modello: **registry-pull**. Le immagini vengono buildate e firmate dalla CI
a ogni release e pubblicate su GHCR; la tua VPS fa solo `docker compose pull`.
**Niente build in produzione** — su una VPS 4GB compilare le immagini durante un
update è il momento migliore per un OOM, quindi non succede mai.

## TL;DR

```bash
vps1777 status          # dove sono, c'è una versione nuova?
vps1777 update          # aggiorna (chiede conferma, mostra il changelog)
vps1777 rollback        # torna alla versione precedente
```

Oppure dal **pannello admin → tab Update**: stessa cosa, un click.
Quando esce una release il bot Telegram ti avvisa (una volta sola).
E se non fai niente, **fa da sola**: di default `vps1777-auto-update.timer`
applica l'update sicuro da sola: guarda ogni giorno e installa una release solo
quando ha **almeno 48 ore di vita** (feature `autoupdate`, attiva di default; come
spegnerla è in [OPS.md](OPS.md)).

## Cosa succede durante `vps1777 update`

```
lock → preflight → changelog+conferma → download bundle (sha256 + cosign)
  → controllo unit del bundle → self-update della CLI (re-exec se cambiata)
  → controllo segreti della release → backup age + snapshot locale volumi
  → compose config sui file del bundle → pull immagini → verifica digest
  ── punto di non ritorno ──
  → sync file gestiti + unit systemd → stop → migrazioni → start → health-gate (180s)
  → ✅ esito su Telegram        (oppure: AUTO-ROLLBACK alla versione di prima)
```

Garanzie:

- **Prima di toccare qualunque cosa**: backup cifrato age del livello **core**
  (`tools/backup.sh --senza-archivio`: volumi piccoli, secret, config; le description,
  i ruoli dei DB e i marchi dei temi li esporta solo il backup notturno, vedi
  [BACKUP-RESTORE.md](BACKUP-RESTORE.md)) + snapshot locale non cifrato di 2 volumi dati, `gateway-data` e
  `archive-data` (`var/snapshot/pre-update/`). Il terzo, `nlm-auth`, resta fuori di
  proposito (`H14`): sono i cookie di sessione Google, e uno snapshot in chiaro li
  copierebbe sul disco dell'host — stanno nel backup age, cifrati, e il profilo si
  ricarica da `/admin/nlm`.
  L'archivio cifrato ha il suo passo settimanale dal cron notturno — qui lo copre
  lo snapshot (vedi [BACKUP-RESTORE.md](BACKUP-RESTORE.md), «I due livelli»).
  Lo snapshot esiste perché l'auto-rollback **non può dipendere dalla age-key**
  (che spesso vive solo sul tuo PC); restano l'ultimo snapshot delle versioni n e n-1, il più
  recente (il punto di ritorno, protetto anche se fosse fuori da n e n-1) e,
  sempre, quello della versione in esercizio (l'unico che `rollback --with-data` usa),
  potati dall'update riuscito e dal check giornaliero (vedi la tabella in fondo).
- **Supply-chain**: il bundle di release porta `images.lock` con i digest
  immutabili delle immagini (una per servizio); dopo il pull, i digest locali DEVONO combaciare.
  Il lock contiene anche le immagini legate a una feature: `caddy-dns01` dal 01/10/2026
  ([INGRESS.md](INGRESS.md), DNS-01) e `backup` dal 22/12/2026. La verifica riguarda le immagini che
  lo stack attivo usa davvero (lo chiede a `docker compose config --images`), e una voce
  del lock che non usa la scrive nel log come «non attivo — non verificato» invece di
  pretenderla. Prima si pretendevano tutte, e a feature spenta ogni update sarebbe fallito.
  Poi la CLI scrive quei digest nel `.env` (`VPS1777_DIGEST_GATEWAY`, `…_ARCHIVE_MCP`,
  `…_NB1777_MCP`, `…_NB1777_BOT`, `…_OCR`, `…_BACKUP`, `…_CADDY_DNS01`) insieme a `VPS1777_TAG`, in
  una sola scrittura, e `compose.yaml` (o l'overlay della feature) li usa:
  `…/vps1777-gateway:${VPS1777_TAG:-dev}${VPS1777_DIGEST_GATEWAY:+@${VPS1777_DIGEST_GATEWAY}}`
  — il `@digest` si aggiunge solo se la variabile c'è.
  Così anche un `docker compose pull` o `up` lanciato **a mano** nella cartella gira il
  digest verificato, non quello che il registro serve per il tag in quel momento (`H22`).
  Non modificarli a mano: li scrivono update, rollback e bootstrap. Vuoti = pin spento
  (resta il tag): succede su un'installazione nuova fino al primo update.
  La firma keyless del bundle è verificata con `cosign` **di default e in
  fail-closed**: se la verifica non passa — o se `cosign` manca e non è
  auto-installabile — l'update si ferma. `cosign` viene auto-installato se
  assente (versione pinnata, binario della sua architettura, installato solo se la sua
  impronta SHA-256 coincide con quella scritta nel CLI: `H80`). Via d'emergenza consapevole:
  `VPS1777_REQUIRE_COSIGN=0` in `.env` oppure `--no-require-cosign`.
- **I tag `v*` sono immutabili** (H24, v0.32.0): un ruleset GitHub vieta di
  spostarli o cancellarli. È il pezzo che rende *fidato* tutto il resto: se un
  tag potesse essere ripuntato, il bundle firmato a cui l'update si àncora
  potrebbe essere sostituito sotto i piedi, e la verifica del digest starebbe
  confrontando la cosa sbagliata con sé stessa. (La regola `non_fast_forward`
  da sola non bastava: spostare un tag *in avanti* è un fast-forward.)
- **Rollback automatico**: se dopo l'update lo stack non torna healthy entro
  180s (healthcheck compose, probe `/health?deep=1` del gateway e porta raggiungibile
  dall'host, per due giri di fila; un container in restart-loop lo fa fallire subito),
  la VPS torna
  **da sola** alla versione precedente — le immagini vecchie sono ancora locali,
  nessun nuovo download. Se una migrazione ha toccato i dati, i volumi vengono
  ripristinati dallo snapshot (all-or-nothing, così registro e dati restano
  coerenti). Esito sempre su Telegram.

## Il pulsante nel pannello admin

Il gateway **non ha privilegi Docker** (per design — vedi
`docs/ARCHITECTURE.md`): il pulsante *Aggiorna* scrive solo un **intent file**
in `onboarding/`; una systemd path unit sull'host lo vede in <1s e lancia lo
stesso identico `vps1777 update`. L'intent è validato (schema, semver, TTL 10
minuti, nonce anti-replay) e **cancellato prima di agire**. La versione la decide
l'host: installa quella chiesta solo se è l'ultima che GitHub, o il canale firmato, dicono
a lui in quel momento. Una prerelease, una versione ritirata o una qualunque altra si
installano solo da terminale, con `vps1777 update --version`. Il progresso è mostrato nella card (la pagina tollera il riavvio
del gateway stesso a metà update); l'esito arriva comunque su Telegram.

## Notifiche e check

Sulla VPS girano **tre** timer systemd di serie, con cadenze diverse: due
**sorvegliano** cose che invecchiano a velocità diverse, il terzo **applica**. Un
quarto, facoltativo, non riguarda l'update e si accende a mano (sotto, al punto 4).

**1. Nuove release** — `vps1777-check-update.timer`, **una volta al giorno**. Fa
una GET **non autenticata** (autenticata solo se nell'ambiente c'è `VPS1777_GITHUB_TOKEN`, per
chi sbatte nel limite delle chiamate anonime) a `api.github.com/repos/neo1777/vps1777/releases/latest`
— **zero telemetria**: nessun dato lascia la tua VPS. Se c'è una versione
nuova: messaggio Telegram al owner (una sola volta per release) e badge nella
card admin. Se GitHub è irraggiungibile: nessun rumore, solo un badge
"check stantio". Sullo stesso giro, e prima di chiedere a GitHub, il check pota gli
snapshot pre-update, fa le sorveglianze (raggiungibilità, backup, copia fuori macchina, disco e, se
dichiarato, Portainer: avvisa al cambio di stato) e aggiorna `/admin/salute`: dettagli in [CLI.md](CLI.md#vps1777-check).

**2. Scadenze dei secret** — `vps1777-secrets-check.timer`, **giornaliero**
(era settimanale: i secret invecchiano lentamente, ma fra le voci controllate c'è la
via d'emergenza cosign, che scade in **un giorno** — e la cadenza di un controllo non
può essere più lenta della sua soglia più stretta; nel caso normale non cambia il
rumore, perché notifica solo ciò che è oltre soglia. `RandomizedDelaySec` distribuisce
il carico, `Persistent=true` recupera i check persi a VPS spenta).
Lancia `vps1777 secrets-status --notify`: legge l'mtime dei file in `secrets/`,
l'età della sessione NotebookLM (chiesta a nb1777-mcp) e se la via d'emergenza cosign è
aperta,
scrive `onboarding/secrets_status.json` (che alimenta `/admin/secrets`) e
notifica su Telegram i secret oltre soglia. Le soglie e il *perché* di ognuna
stanno in [SECRETS.md](SECRETS.md). Puoi lanciarlo a mano quando vuoi:

```bash
vps1777 secrets-status          # a schermo
vps1777 secrets-status --notify # + notifica Telegram se qualcosa è oltre soglia
```

**3. Auto-update sicuro** — `vps1777-auto-update.timer`, **giornaliero, con quarantena di 48 ore**.
Questo non sorveglia: **applica** `vps1777 update --yes`, con l'intera rete di
sicurezza del canale gestito (backup, verifica digest, migrazioni, health-gate,
rollback). Il timer lo accende l'installazione se la feature `autoupdate` è dichiarata
in `VPS1777_FEATURES` (default sì), e update e rollback lo riallineano alla stessa riga:
togli `autoupdate` e il primo update o rollback lo spegne, rimettila e lo riaccende. È il
motivo per cui il check quotidiano può limitarsi ad avvisare: l'applicazione ha già un
suo canale sicuro. Dettagli e spegnimento: [OPS.md](OPS.md).

**La quarantena di 48 ore** (dal 27/09/2026). La unit lancia
`vps1777 update --yes --eta-minima 48`: se l'ultima release è stata pubblicata da meno
di 48 ore, il giro non fa niente e lo scrive nel journal («in quarantena… riprovo al
prossimo giro»). Serve a dare a un rilascio sbagliato il tempo di essere **ritirato**
prima che una macchina lo installi da sola. Per ritirarlo servono **due** gesti: segnarlo
come *prerelease* su GitHub (l'update legge `/releases/latest`, che le prerelease le esclude)
**e rifirmare il canale** lanciando il workflow `canale.yml` (`gh workflow run canale.yml`, o
dalla pagina Actions), che riscrive il puntatore sull'ultima release stabile. Il solo primo
gesto non basta: il canale firmato viene rinfrescato subito dopo ogni rilascio e poi solo il
lunedì, e finché nomina la release ritirata il giro automatico **segue il canale** (vedi
sotto) e la chiede per nome. Dalla 0.98.39 lì c'è un presidio: se la release che il canale
nomina risulta ritirata (prerelease o bozza), o non c'è più, la macchina **non la installa**:
si ferma e avvisa su Telegram che il canale va rifirmato. Il primo gesto basta quindi a
proteggere le macchine; il secondo serve a farle **ripartire**, tutte: finché il canale nomina
la release ritirata l'aggiornamento automatico è fermo anche per chi era rimasto indietro e
aspettava la stabile buona. Vale **solo**
per il percorso automatico: `vps1777 update` a mano, `--version` e il pulsante admin
installano subito, e sono la via per una correzione urgente. Una data di pubblicazione
illeggibile vale come «troppo giovane»: in dubbio, da sola non installa.

**Una release già tornata indietro non si riprova da sola** (dalla 0.98.14). Se l'update
automatico a una versione fallisce e la macchina torna indietro da sola, il timer non
riprova quella versione ai giri dopo: lo scrive nel journal («è già tornata indietro su
questa macchina… l'aggiornamento automatico non la riprova») e aspetta la release
successiva. Prima la riprovava ogni giorno, e ogni giro fermava i servizi per qualche
minuto e mandava un nuovo «❌» su Telegram. A mano (`vps1777 update`, `--version`) si può
riprovarla quando si vuole; dal pulsante admin, un giorno dopo l'ultimo ritorno indietro.

**4. Indice notturno (facoltativo)** — `vps1777-indice-notturno.timer`, **ogni notte
alle 03:30** (con fino a 30 minuti di ritardo casuale). Non è acceso dall'installer: si
accende con `vps1777 indice-notturno --abilita` (e si spegne con `--disabilita`), perché
serve solo a chi ha già costruito l'indice della ricerca per senso. Aggiorna gli indici
**che esistono già**, e solo per i DB cambiati dopo la loro costruzione, nel servizio
compose `indice-notturno` (profilo `indice`: nessuna rete, una CPU, tetto di 1300 MB);
una prima costruzione non parte mai da sola: si chiede con `--accoda` (dalla 0.98.60). Vedi [RICERCA-IBRIDA.md](RICERCA-IBRIDA.md).

> Le unit non hanno utente né path hardcodati: la CLI sostituisce
> `@OPERATOR_USER@` / `@REPO@` coi valori reali a ogni update (H43). Era un bug
> vero: con un operatore diverso da `vps1777` il controllo delle scadenze
> smetteva di girare **in silenzio**.

## Rollback manuale

```bash
vps1777 rollback              # torna alla versione precedente (solo immagini+file)
vps1777 rollback --with-data  # anche i volumi dallo snapshot pre-update
```

Il default NON tocca i dati. `--with-data` ripristina dallo snapshot pre-update i 2
volumi che contiene (`gateway-data`, `archive-data`; il profilo NotebookLM non c'è, vedi
sopra): i dati scritti dopo quello snapshot vanno persi — è la scelta giusta
solo se l'update ha corrotto i dati.

Lo snapshot che usa è quello **dell'update che stai annullando**: fatto prima del passaggio
dalla versione precedente a quella in esercizio (lo dice il suo `meta.json`, con
`from_version` e `to_version`). Non «il più recente»: anche un update fallito, o tornato
indietro da solo, lascia il suo snapshot, e fino alla 0.98.29 il rollback prendeva quello,
cioè i dati di un attimo prima del tentativo. Prima di chiedere conferma il comando dice
quale snapshot rimetterà e di quando è. Se quello giusto non c'è (per esempio dopo un
rollback già fatto) **si ferma senza toccare niente** ed elenca gli snapshot presenti; il
ripristino di uno snapshot preciso è in [BACKUP-RESTORE.md](BACKUP-RESTORE.md).

Se un passo del rollback fallisce (il ripristino dei dati, le unit) il comando **non si ferma
a stack spento**: annota il passo, rialza lo stack alla versione di prima, registra quella
come versione corrente ed esce **2** dicendo quali passi sono falliti. Se a fallire sono i
dati, i volumi possono essere rimasti a metà (il ripristino svuota un volume prima di
riempirlo): il comando stampa la riga esatta per rimetterli da quello snapshot, che resta dov'è,
e avverte di **non** rilanciare `rollback --with-data` (a quel punto tornerebbe alla versione
nuova). Se a fallire è la scrittura della versione nel `.env`, lo dice con parole sue: lo stack
gira alla versione di prima ma al prossimo riavvio ripartirebbe quella nuova, e lo stato
registrato resta quello che il `.env` dice davvero. (Dalla 0.98.13 alla 0.98.46 il passo dei
dati falliva sempre: vedi il CHANGELOG.)

## Migrazioni

Se una release cambia lo schema dei dati, porta con sé una migrazione
(`migrations/NNNN-slug/`) che l'update applica **una volta sola**, in un
container one-off senza rete, prima di riavviare lo stack. I salti
multi-versione (N → N+3) applicano in ordine tutto ciò che manca. Il contratto
completo: [`migrations/README.md`](../migrations/README.md). Non esistono
downgrade-script: tornare indietro = restore da snapshot/backup.

## Ho un'installazione vecchia (pre-canale update)

Un'installazione "legacy" (immagini buildate in locale, nessun comando
`vps1777`) si converte **una volta sola** con il bootstrap:

```bash
# dalla shell della VPS, utente vps1777, dentro ~/vps1777
VER=X.Y.Z   # ultima release: https://github.com/neo1777/vps1777/releases
curl -fsSLO "https://github.com/neo1777/vps1777/releases/download/v${VER}/vps1777-runtime-v${VER}.tar.gz"
curl -fsSLO "https://github.com/neo1777/vps1777/releases/download/v${VER}/SHA256SUMS"
sha256sum -c SHA256SUMS                    # verifica esplicita — mai curl|bash
mkdir -p /tmp/vps1777-bundle && tar xzf "vps1777-runtime-v${VER}.tar.gz" -C /tmp/vps1777-bundle
bash /tmp/vps1777-bundle/tools/bootstrap.sh
```

Il bootstrap: backup completo → installa CLI + timer → converte i compose al
modello pull → pull + verifica digest → riavvia dai container ghcr → health-gate.
I volumi named **non vengono mai toccati** (`up` non li ricrea; nessun percorso
esegue mai `down -v`): zero perdita dati. Se qualcosa va storto, ripristina da
solo lo stack precedente (le vecchie immagini restano come paracadute fino al
primo `vps1777 update` riuscito). È idempotente: rieseguito, dice "già a regime".

## Canali

- **stable** (default): solo release stabili — `releases/latest` esclude le
  prerelease, quindi le `-rc.*` di test non ti raggiungono mai.
- **prerelease** (solo per test): `VPS1777_RELEASE_CHANNEL=prerelease` in
  `.env`, oppure update esplicito con `vps1777 update --version vX.Y.Z-rc.1`.

## Il canale firmato: perché l'aggiornamento automatico può fermarsi

Dalla `0.98.13`. «Qual è l'ultima release» è una domanda fatta a GitHub, e la risposta non è
firmata. I pacchetti sì: ma un pacchetto vecchio è autentico quanto uno nuovo. Chi stesse in mezzo,
o una cache rimasta ferma, potrebbe rispondere per mesi «l'ultima è quella che hai», e la macchina
smetterebbe di ricevere le correzioni senza che niente diventi rosso.

Per questo esiste `canale.json`: un file piccolo che dice «l'ultima stabile è la X, firmato il,
**scade il**». Lo scrive e lo firma ogni settimana un workflow del repository
(`.github/workflows/canale.yml`), con una vita di 45 giorni, e lo pubblica sul ramo
`canale-firmato` del repository (un file solo, con la firma dentro). La firma è la stessa dei pacchetti: senza chiavi, legata
all'identità di quel workflow.

**Che cosa fa la tua macchina.** Solo l'aggiornamento **automatico** (il timer giornaliero) lo
controlla, a ogni giro, anche quando non c'è niente da installare:

- canale firmato e non scaduto → prosegue come sempre. Se il canale nomina una release più nuova
  di quella che GitHub ha risposto, segue il canale.
- canale **scaduto**, assente o con una firma che non torna → **si ferma e ti avvisa su
  Telegram**. Non installa niente da solo finché il canale non torna valido.
- canale valido ma la release che nomina è **ritirata** (prerelease o bozza) o non c'è più →
  **si ferma e ti avvisa** allo stesso modo: va rifirmato il canale (dalla 0.98.39).

L'aggiornamento **a mano** (`vps1777 update`, o il pulsante del pannello) non guarda il canale: chi
decide di aggiornare ha già scelto, e i pacchetti restano verificati come prima. Con
`VPS1777_RELEASE_CHANNEL=prerelease` (solo per le prove) il canale firmato non viene guardato.

**Se ti arriva l'avviso.** Quasi sempre vuol dire che il workflow settimanale non gira da più di
un mese e mezzo: guarda la pagina delle release del progetto. Se lì c'è una versione nuova e ti
fidi, `vps1777 update` la installa. `vps1777 status` mostra lo stato del canale visto all'ultimo
giro; `vps1777 canale-verifica var/canale/canale.json` rifà il controllo sul file scaricato.

**Che cosa non copre.** Non sostituisce la verifica dei pacchetti e non ha rotazione o revoca di
chiavi (non ci sono chiavi). È l'idea del «timestamp» di TUF e di `Valid-Until` di apt ridotta a
un file: se un giorno servisse di più, la strada è TUF, non un secondo sistema fatto in casa.

## E Watchtower?

**Rimosso nella 0.67.0.** Il profilo `ops.autoupdate` (Watchtower) bypassava backup,
migrazioni, health-gate, changelog e rollback, e la sua immagine è archiviata a monte.
L'update alla 0.67.0 ferma e rimuove il container `vps1777-watchtower` se lo trova
(step 11, con una riga nel log). Se `VPS1777_FEATURES` nomina ancora `watchtower`, la
CLI lo dice nei comandi che parlano con lo stack (update, rollback e gli altri che
costruiscono un `docker compose`; non `status` senza `--probe`) e la ignora: toglila dal `.env`. L'aggiornamento automatico
è la feature `autoupdate` (il timer, con quarantena e rete di sicurezza).

## File e stato (dove vive cosa)

| Cosa | Dove |
|---|---|
| Versione deployata | `.env` → `VPS1777_TAG` (scritta SOLO da update/rollback/bootstrap/installer) |
| Stato del canale (previous, history, nonce…) | `var/state.json` (cartella `var/` in 0700) |
| Release staged (bundle + rollback-files) | `releases/vX.Y.Z/` (tenute: corrente + precedente) |
| Snapshot pre-update | `var/snapshot/pre-update/` (tenuti: l'ultimo delle ultime **2 versioni** — n e n-1 —, il più recente e sempre quello della versione in esercizio; il resto si pota subito. Decisione owner del 29/08: la vecchia regola 72h+3-versioni non guardava il PESO, e 7 release in 36h × volumi da 10 GB hanno riempito il disco) |
| Stato check / intent / progress (per la card admin) | `onboarding/update_{status,pending_update,progress}.json` |
| Storia degli step (una riga per step, anche degli update riusciti e di quelli notturni; ultime 2.000 righe) | `onboarding/update_journal.ndjson` — `tail -n 20 onboarding/update_journal.ndjson` |
| Registro migrazioni | volume `gateway-data` → `state/migrations.json` |
| Log dell'updater | `journalctl -u vps1777-auto-update -u vps1777-update -u vps1777-check-update` (il giro automatico del timer scrive nella prima) |

## Troubleshooting rapido

- **"update già in corso"** — c'è un lock (`var/update.lock`): un altro update,
  rollback o bootstrap sta lavorando. (Il controllo giornaliero `vps1777 check` usa lo
  stesso lock, ma non dà questo messaggio: l'update lo aspetta fino a due minuti (dieci se è
  il giro rieseguito dalla CLI appena aggiornata), e se
  non basta esce con 75 dicendo «il controllo giornaliero (vps1777 check) sta ancora
  girando»; il click del pulsante non si perde, l'update riparte da solo. Fa eccezione il
  giro rieseguito dalla CLI appena aggiornata: lì la richiesta del pulsante è già stata
  consumata, e se esce 75 dopo i dieci minuti resta la CLI nuova con lo stack di prima
  finché non rilanci `vps1777 update` (o ripremi il pulsante, o passa il timer). A sua
  volta il check aspetta un update in corso.) La CLI esce con **75** (`EX_TEMPFAIL`, «riprova
  più tardi»), che le unit di update contano come successo (`SuccessExitStatus=75`):
  un giro del timer che incontra un update in corso non manda un falso «fallito» su
  Telegram. Se è un residuo di un crash: `vps1777 status` mostra la riga `⚠ update in corso`
  (`update_in_progress` con `--json`);
  nessun processo attivo → rilancia `vps1777 update`: prima di ogni altra cosa chiude l'update
  rimasto a metà, e quel giro finisce lì. Se il tag è già quello nuovo e lo stack è sano lo
  registra come riuscito (esce 0); altrimenti torna alla versione precedente (esce 1; 2 se
  serve un intervento a mano), ripristinando i dati dallo snapshot solo se lo stack era fermo.
  Per installare, rilancia ancora. Il lock è per-processo.
- **Digest mismatch al pull** — qualcosa non torna tra registry e release
  (attacco o release corrotta): l'update abortisce PRIMA di toccare lo stack.
  Controlla la release su GitHub e riprova.
- **Rollback non healthy (exit 2)** — la CLI si ferma senza thrashing e ti
  scrive su Telegram. Hai: lo snapshot in `var/snapshot/pre-update/`, il backup age
  core in `backups/` (e l'archivio in `backups/archivio/`), e
  `docs/BACKUP-RESTORE.md` per il disaster recovery.
