# Troubleshooting — vps1777

Casi reali, diagnosi, fix.

## `docker compose up` fallisce con "permission denied" sui secret

Sintomo: `gateway` e `nb1777-mcp` restano in `Restarting`, e nei log c'è
`PermissionError: [Errno 13] Permission denied: '/run/secrets/gateway_secret'`.

Causa: i container girano **non-root, come UID 1000** (`app`), mentre i
`secrets/*.txt` sono `600` e appartengono all'utente che ha lanciato `setup.sh`.
Se quell'utente non è 1000, l'UID 1000 dentro il container non può leggerli.

Fix:
```bash
chmod 600 secrets/*.txt
chown 1000:1000 secrets/*.txt        # 1000 = l'utente `app` DENTRO i container
```

> ⚠️ **`chown $(id -u):$(id -g)` non basta, ed è la trappola** — misurata il
> 07/09/2026 su Debian 12 nuda, percorso manuale (`git clone` + `./setup.sh`)
> eseguito **da root**, che è ciò che i doc mostrano. Da root
> `$(id -u):$(id -g)` vale `0:0`, cioè **esattamente lo stato che ha causato
> l'errore**: il comando esce 0, non cambia niente e lo stack resta in
> `Restarting`. Il numero da scrivere è quello dell'utente **dentro** il
> container, non di quello fuori. Con `chown 1000:1000` i 4 servizi che montano
> dei secret (gateway, archive-mcp, nb1777-mcp, nb1777-bot) sono passati `healthy`
> al primo tentativo; il quinto, `ocr`, non ne monta e questo errore non lo riguarda.
>
> Il percorso `deploy.sh` di norma non incontra il caso: crea l'utente operatore
> con `useradd -m -u 1000` e gli fa `chown -R` della dir remota, quindi l'UID
> combacia già. Se l'UID 1000 è già preso (capita sulle immagini cloud, che hanno
> un utente di default a 1000) l'operatore nasce con un altro UID. Fino alla `0.98.11`
> l'installazione si fermava qui, con questo errore. Dalla versione successiva `deploy.sh` e
> l'installer grafico mettono l'operatore nel gruppo 1000 (`setup.sh` non lo fa: se non ci sei si
> ferma prima dell'avvio e stampa il comando per entrarci) e, prima di ogni avvio, `tools/permessi-servizi.sh` dà a
> quel gruppo la lettura dei segreti (`640`) e la scrittura in `onboarding/`.
>
> **È un rimedio provvisorio e ha un prezzo** (`H102` in `security/findings.yml`): su quella
> macchina chi ha il gruppo 1000, di norma l'utente predefinito dell'immagine, può leggere i
> segreti di vps1777. Se non lo vuoi, installa su un'immagine che ha solo `root`: lì
> l'operatore prende l'UID 1000 e i permessi restano `600`. Se dopo aver riscritto un segreto
> a mano i servizi non partono, rilancia `bash tools/permessi-servizi.sh` come operatore.

## Gateway non risponde su `/health`

Diagnosi:
```bash
docker compose ps gateway
docker compose logs gateway --tail 50
```

Casi comuni:
- container giù o in crash-loop → la causa è nei log qui sopra (un secret illeggibile:
  vedi la voce precedente)
- Porta 8080 occupata sul host (dev) → `lsof -iTCP:8080` e killa il processo

Due guasti del gateway **non** si vedono su `/health`, che risponde `{"ok": true}` senza
guardare i secret:
- login admin sempre «Email o password errati» con la password giusta → l'hash in
  `admin_password_bcrypt.txt` è malformato: `./tools/rotate-secret.sh admin_password`
- `404` su ogni URL dei connettori, e nei log `GATEWAY_SECRET is EMPTY` →
  `./tools/rotate-secret.sh gateway_secret` (rigenera e riavvia gateway, nb1777-mcp e
  nb1777-bot; le URL dei connettori cambiano). `./setup.sh` rigenererebbe il file ma
  non riavvia i container, che resterebbero col valore vuoto.

## Login admin: password corretta, nessun errore, ma resta sulla pagina

Causa: il cookie di sessione admin è `Secure` e il browser **non lo salva su HTTP**
(lo accetta solo su HTTPS). Su un accesso via `http://<IP>:8080` il login validava
ma il cookie spariva → redirect di nuovo a `/admin/login`.

Fix: il gateway ora imposta `Secure` **solo se `PUBLIC_BASE` è https** → su HTTP
(setup locale) il login funziona, su HTTPS (produzione) il cookie resta sicuro.
Se ti ricapita, verifica che `PUBLIC_BASE` nel `.env` combaci con lo schema con cui
accedi davvero (http vs https) e ricrea il gateway (voce sotto: un `restart` non
rilegge il `.env`).

## Login admin: la conferma su Telegram non arriva

1. Apri il «Pannello» dal bot: la richiesta è lì anche se il messaggio non è partito.
2. «Telegram non ha firmato questa finestra»: la Mini App era già aperta. Chiudila e riaprila dal messaggio.
3. Sul server, `vps1777 login-codice` dà un codice da scrivere nella pagina della conferma, dopo la password.
4. Il bot non sente il gateway? `docker compose logs nb1777-bot --tail 200 | grep conferm`.

## Ricreare il gateway dopo un cambio del `.env`

Il gateway legge `PUBLIC_BASE`, `TELEGRAM_OWNER_ID`, `GATEWAY_FORWARDED_ALLOW_IPS` e le
altre variabili del `.env` quando il container **nasce**: un `docker compose restart` non
le rilegge, serve ricrearlo. Ma **non** con un `docker compose up -d gateway` nudo: in
`compose.yaml` il gateway non ha né la porta `127.0.0.1:8080` né la rete d'ingresso, che
gli aggiungono gli overlay (`compose.ingress.*.yaml`). Ricreato col solo `compose.yaml`
il gateway perde l'ingresso, e Funnel, Caddy o il Tunnel rispondono 502.

Il gateway non è il solo a leggerle. `PUBLIC_BASE` lo leggono anche `nb1777-mcp` (i link
firmati di `studio_download`) e `nb1777-bot` (l'URL della Mini App); `TELEGRAM_OWNER_ID`
anche il bot. Si ricreano tutti quelli che leggono la variabile cambiata, nello stesso
comando: ricreato il solo gateway, il bot resta con l'URL vecchio.

Si ricrea con gli stessi `-f`/`--profile` con cui gira lo stack, dalla radice del repo
sulla VPS. Per l'ingresso Tailscale con il backup (il default):

```bash
docker compose -f compose.yaml -f compose.ingress.tailscale.yaml -f compose.ops.backup.yaml \
  --profile ingress.tailscale --profile ops.backup up -d gateway
```

Dopo un cambio di `PUBLIC_BASE` la fine del comando è `up -d gateway nb1777-mcp nb1777-bot`;
dopo un cambio di `TELEGRAM_OWNER_ID`, `up -d nb1777-bot gateway`.

Adatta a casa tua: il file d'ingresso è `compose.<INGRESS_PROFILE>.yaml` e il profilo è
`INGRESS_PROFILE` del `.env`; per ogni feature in `VPS1777_FEATURES` che ha un overlay
aggiungi il suo `-f compose.ops.<feature>.yaml` e `--profile ops.<feature>` (`backup`,
`portainer`; `caddy-dns01` solo il `-f`). Sono gli stessi file che usa la CLI
(`compose_cmd` in `tools/vps1777.py`).

## Bot Telegram non risponde a `/start`

Diagnosi:
```bash
docker compose logs nb1777-bot --tail 30
```

Casi:
- `TELEGRAM_BOT_TOKEN` vuoto (nei log «TELEGRAM_BOT_TOKEN mancante — bot in standby») →
  `./tools/rotate-secret.sh telegram_bot_token`: ti chiede il token, lo scrive, deriva la
  chiave della Mini App e riavvia bot e gateway. Riempire solo il file e riavviare il bot
  fa rispondere il bot, ma la Mini App resta senza chiave (`503 bot_token_not_configured`:
  il pannello dice «Il gateway non ha la chiave della Mini App»)
- `TELEGRAM_OWNER_ID` sbagliato (il bot risponde «Bot privato.»; con `0` o vuoto nei log
  c'è «TELEGRAM_OWNER_ID=0 — il bot NEGA A TUTTI») → correggi `.env` col TUO id e ricrea
  bot e gateway insieme (un `restart` non rilegge il `.env`): lo stesso id lo legge il
  gateway per la Mini App. Il comando è quello di «Ricreare il gateway dopo un cambio del
  `.env`», con gli overlay dello stack e `up -d nb1777-bot gateway` in fondo
- TOKEN revocato su BotFather → genera uno nuovo e passalo a
  `./tools/rotate-secret.sh telegram_bot_token`, che **riallinea anche la chiave della
  Mini App** (sotto)

### Token del bot cambiato: il bot risponde, la Mini App no

Il token lo legge solo `nb1777-bot`. Il gateway monta un'altra cosa:
`secrets/telegram_webapp_secret.txt`, la chiave **derivata** dal token
(HMAC_SHA256 con chiave «WebAppData») con cui verifica l'`initData` della Mini App.
Se cambi il token e la chiave resta quella vecchia, il bot riparte giusto e la Mini
App **rifiuta tutti**: `/app/auth` risponde `401 invalid_init_data` (la firma non torna
con la chiave del gateway) e il pannello dice «Il gateway non riconosce la firma di
Telegram», col rimedio `tools/rotate-secret.sh telegram_bot_token`. La sessione scaduta
davvero è un'altra risposta, `401 init_data_expired` (firma giusta, `initData` oltre le
12 ore): il pannello dice «Sessione Telegram scaduta (12h)» e basta riaprirlo dal bot.

La chiave si riallinea da sola al token in cinque posti: `tools/rotate-secret.sh
telegram_bot_token` (dalla 0.63.0: scrive il token, **rideriva la chiave** e riavvia bot
e gateway), un `vps1777 update` che installa davvero una versione (allo step 13),
`vps1777 rollback` (dalla 0.63.0), l'auto-rollback e un nuovo giro di `./setup.sh` (che
però non riavvia il gateway: dopo serve `docker compose restart gateway`). **Non** la riallineano un
`docker compose restart` né un token riscritto a mano nel file: se hai fatto così, la
via è rilanciare `tools/rotate-secret.sh telegram_bot_token` col token nuovo. In
alternativa, dalla radice del repo sulla VPS, la stessa derivazione degli installer:

```bash
python3 -c "import hmac,hashlib;t=open('secrets/telegram_bot_token.txt').read().strip();open('secrets/telegram_webapp_secret.txt','w').write(hmac.new(b'WebAppData',t.encode(),hashlib.sha256).hexdigest())"
docker compose restart gateway
```

Il file viene riscritto sul posto (stesso file, stessi permessi), quindi il riavvio del
gateway basta.

## `nlm: command not found` (sul tuo PC)

`nlm` è il pacchetto PyPI **`notebooklm-mcp-cli`**, non un pacchetto apt/snap.
Installalo con [uv](https://astral.sh):
```bash
uv tool install notebooklm-mcp-cli==0.16.10 --python 3.12
nlm login
```
Se dopo l'install resta "not found": `uv` mette i binari in `~/.local/bin` →
`uv tool update-shell` e riapri il terminale (o aggiungi `~/.local/bin` al PATH).

## Bot risponde "Auth NotebookLM mancante"

È atteso al primo avvio. Carica il **profilo nlm** (tar.gz) da `<PUBLIC_BASE>/admin/nlm` (vedi sotto).

Se il profilo è caricato e il messaggio resta, guarda i registri del bot: con «nb1777-mcp
irraggiungibile» il bot non arriva a nb1777. Dalla 0.98.54 alla cura del 20/12/2026 succedeva a
tutti (il bot chiamava nb1777 per nome da una rete dove quel nome non c'è): basta l'aggiornamento.

## Un tool di nb1777 fallisce sul client, ma la VPS sembra sana

Il `200` nei log del gateway non dice niente: la risposta MCP viaggia in streaming, e
l'esito del tool sta dentro. nb1777-mcp scrive una riga per ogni chiamata (dalla 0.63.3
anche le riuscite e le interrotte), senza contenuti (H41) — per tutti i tool tranne i tre
della memoria (`canonico`, `memoria_check`, `memoria_ack`), che leggono file locali e non la
scrivono:

```bash
docker logs --since 2h vps1777-nb1777-mcp-1 2>&1 | grep -E "tool .* (ok in|fallito dopo|interrotto dopo)"
```

- `ok in Ns`: il server ha risposto. Se il client dice comunque errore, il guasto sta dopo
  (il client, la rete).
- `fallito dopo Ns: <errore>`: è l'errore del tool (NotebookLM, auth, notebook inesistente…).
- `interrotto dopo Ns: il client ha chiuso la richiesta`: il client ha smesso di aspettare.
  Da claude.ai succede verso i 30 s («MCP tool call failed»), ed è per questo che
  `notebook_query` dalla 0.63.3 non tiene il client oltre `attesa_max` (default 25 s):
  torna `in_corso` con un `query_id` da ritirare con `notebook_query_esito`. Se il client
  non vede `notebook_query_esito` (lo schema dei tool è quello di prima della 0.63.3, e
  claude.ai lo tiene finché il connettore non si riconnette), **rilancia la stessa domanda**
  sullo stesso notebook, con le stesse fonti, conversazione e `verbose`: dalla 0.63.4 si
  aggancia alla query in corso invece di farne partire un'altra.

## `/admin/nlm` — "il tar non contiene profiles/default/cookies.json"

Causa: hai caricato l'archivio sbagliato. La CLI `nlm` (dalla 0.7) salva l'auth come
**cartella** `~/.notebooklm-mcp-cli/profiles/default/` (con `cookies.json` +
`metadata.json`), non come `auth.json`. Crea il tar.gz dalla dir giusta:
```bash
cd ~/.notebooklm-mcp-cli
tar czf nlm-profile.tgz profiles/default     # NON da dentro profiles/default
```
Carica `nlm-profile.tgz` su `<PUBLIC_BASE>/admin/nlm`.

Verifica sul tuo PC che il profilo esista prima di taggarlo:
```bash
ls ~/.notebooklm-mcp-cli/profiles/default/   # → cookies.json  metadata.json
```

## Installer: «il comando remoto … non ha concluso entro N minuti»

Un comando sulla VPS è rimasto appeso oltre il tetto (due ore di default). L'installer smette di
aspettarlo e chiude il canale, ma senza terminale il processo remoto non riceve nessun segnale:
può essere ancora vivo. Entra sulla VPS, guarda che cosa sta facendo (rete, disco, un `apt`
bloccato) e, se serve, fermalo; poi rilancia l'installazione. Per una build davvero lunga alza
il tetto con `VPS1777_INSTALLER_CMD_TIMEOUT_S` (secondi) sul PC da cui lanci.

## Deploy: «La chiave SSH di <IP> è DIVERSA da quella vista l'ultima volta»

**Che cosa vedi.** `deploy.sh` (o l'installer grafico) si ferma al test di connessione e chiede conferma;
senza terminale esce con «chiave della macchina cambiata e non confermata».

**Perché.** Alla prima connessione la chiave della VPS viene ricordata. Se a una corsa successiva è diversa,
i casi sono due: hai riformattato o reinstallato la macchina (normale), oppure qualcuno si è messo fra te
e lei, proprio dove viaggia la password di root. Fino alla 0.98.2 la chiave ricordata veniva tolta a ogni
corsa e il secondo caso passava in silenzio.

**Che cosa fare.**
- L'hai riformattata tu: rispondi sì alla domanda. Senza terminale: `VPS1777_NUOVA_CHIAVE_HOST=1 ./deploy.sh …`.
  Nell'installer grafico c'è la casella corrispondente.
- Non l'hai toccata: fermati. Controlla dal pannello del fornitore che l'indirizzo sia ancora della tua
  macchina e confronta l'impronta della chiave dalla console del pannello (`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`)
  con quella che `ssh` ti mostra. Se non coincidono, non inserire la password.

## Tailscale Funnel non si attiva (URL resta HTTP su :8080)

È il caso più comune al primo deploy. Il nodo entra nel tailnet ma il **Funnel
HTTPS non parte** → l'installer lascia il fallback `http://<IP>:8080`.

Causa quasi sempre: mancano i **prerequisiti a livello di account** (la auth-key
NON li porta). Servono tutti e tre:

1. **MagicDNS** abilitato — [admin → DNS](https://login.tailscale.com/admin/dns)
2. **HTTPS Certificates** abilitato — stessa pagina DNS
3. Attributo **`funnel` nell'ACL** per `tag:vps1777` (l'installer lo scrive da sé se gli dai un **OAuth client** con scope `policy_file`; vedi [INGRESS.md](INGRESS.md))

> **Nota architettura**: Tailscale gira **sull'host** (servizio systemd), non in un
> container. (Storicamente era un sidecar Docker, abbandonato per i bug di
> containerboot e del netns condiviso.) Quindi i comandi qui sotto sono `tailscale ...`
> diretti sull'host, non `docker exec`.

Diagnosi (l'installer fallisce **subito**, allo STEP 3, se la provisioning OAuth non va):

- **`l'OAuth client NON è autorizzato al tag tag:vps1777`** / `requested tags [tag:vps1777] are invalid or not permitted` → l'OAuth client non ha quel tag assegnato. **FIX**: ricrea l'OAuth client e nello scope `auth_keys` **seleziona `tag:vps1777`** nei Tags (vedi [INGRESS.md](INGRESS.md)). È l'errore più comune.
- `token fallito` → Client ID/Secret errati.
- `ACL non aggiornata … policy_file` → all'OAuth client manca lo scope `policy_file` (write).

Se invece il nodo entra ma il Funnel non parte, sulla VPS (host):
```bash
tailscale funnel status     # cosa è pubblicato
tailscale serve status      # mapping serve → 127.0.0.1:8080
tailscale status            # login / DNSName del nodo
sudo journalctl -u tailscaled --no-pager | tail -40   # errori cert/funnel
```
Se serve, riattiva a mano con **un comando solo**, come fa l'installer:
```bash
sudo tailscale serve reset && sudo tailscale funnel --bg --https=443 http://127.0.0.1:8080
```
Non separare `serve` e `funnel`: `tailscale serve --https=443 …` seguito da
`tailscale funnel 443` fa leggere «443» come destinazione, sovrascrive il mapping e il
Funnel risponde 502.
- `Funnel not available; "funnel" node attribute not set` → manca il nodeAttr nell'ACL.
- errori su `cert`/`HTTPS` → manca il toggle **HTTPS Certificates** (admin → DNS).
- `tailscale status` dice `Logged out` e l'installer ha stampato «! Login Tailscale non
  completato» (o lo STEP 5 non ha stampato «✓ Nodo Tailscale») → la auth-key non è
  arrivata o non vale (provisioning OAuth fallita allo STEP 3): vedi «Tailscale: il nodo
  non è autenticato».

## Archive MCP non trova niente (`search` ritorna vuoto)

Causa: l'archivio nasce vuoto — nessun DB caricato, oppure nessuno nel posto dove
archive-mcp li cerca.

Diagnosi: i DB SQLite stanno in `/var/lib/archive/db/` (volume `archive-data`),
un `<nome>.db` per archivio; archive-mcp li scopre da solo lì dentro.
```bash
docker compose exec archive-mcp ls -l /var/lib/archive/db/
# vuoto = nessun DB caricato: i tool rispondono vuoto, ed è lo stato normale all'inizio
```

Soluzione: carica i dati dalla pagina `/admin/archive` del gateway (un `.db` entra
subito; gli altri formati passano in coda, e il DB compare quando il loro lavoro in
«Caricamenti» è «fatto») o con `vps1777 archive-ingest` ([CLI.md](CLI.md)). Formati e
percorsi: [ARCHIVE.md](ARCHIVE.md).

## Archivio: il caricamento resta «in coda» («nessuno l'ha preso»)

Dalla 0.84 `/admin/archive` non indicizza da sé: mette il file in coda
(`onboarding/ingest_coda/`) e lo lavora sull'host `vps1777-ingest.path`, che lancia
`vps1777 ingest-coda` (il servizio compose `ingest`). Se dopo tre minuti nessuno l'ha
preso, la pagina lo dice in «Caricamenti».

Un lavoro che la CLI ha visto ma che aspetta il lucchetto dell'archivio non è fermo, e la
pagina non lo segnala così: dice «aspetta il suo turno: indice-notturno sta lavorando
sull'archivio» (o un altro `archive-*`). Parte da solo appena l'archivio si libera; la
unit della coda ha un tetto di 12 ore, che copre l'attesa e un lavoro lungo.

Diagnosi, sull'host:
```bash
systemctl status vps1777-ingest.path
journalctl -u vps1777-ingest --no-pager | tail -30
```
Cura: `sudo systemctl enable --now vps1777-ingest.path`. Per svuotare a mano una coda
ferma, dalla radice del repo come utente operatore: `vps1777 ingest-coda`. L'esito di
ogni lavoro resta in «Caricamenti» (`onboarding/ingest_esiti/`).

## Archivio: «ucciso dal tetto di memoria del lavoro (2g)»

Il lavoro `ingest` ha un tetto di 2 GB (`mem_limit` in `compose.yaml`), e un export si
carica tutto in memoria (da 3,4 a 4 volte il file): oltre i ~500 MB muore il lavoro, non
il gateway. Cura: dividi l'export, oppure indicizzalo sul PC e carica il `.db` già pronto
da `/admin/archive` (drop-in, senza coda).

Il database su cui stava scrivendo **non perde niente**: un caricamento è una scrittura sola, e
se muore a metà torna a com'era prima. Però accanto resta il segno della scrittura interrotta,
e finché c'è l'archivio (che legge soltanto) salta quel database nelle ricerche. Dalla 0.98.6 lo
toglie da sé il servizio `ingest`, subito dopo il lavoro morto e all'inizio di ogni lavoro
successivo, e l'esito in «Caricamenti» lo dice. A mano:
`docker compose --profile ingest run --rm -T ingest risana` (stampa quali database ha rimesso a
posto; esce 1 se uno non è sano, e allora si passa al ripristino da backup).

## Un servizio si riavvia da solo (tetto di memoria)

I servizi hanno un tetto di memoria dove il picco è misurato (`mem_limit` in
`compose.yaml`, dalla 0.68; il gateway dalla 0.84): gateway 512m, archive-mcp 2g senza
swap, nb1777-mcp 512m, nb1777-bot 256m, ocr 1g, i lavori `indice-notturno` 1300m e `ingest` 2g.
Chi lo supera viene ucciso (exit 137) e `restart` lo rialza.

Diagnosi:
```bash
docker inspect -f '{{.State.OOMKilled}} {{.State.ExitCode}} {{.RestartCount}}' vps1777-<servizio>-1
```
`true 137` vuol dire ucciso dal tetto. I tetti vengono da picchi misurati: uno superato è
un dato nuovo, segnalalo con una issue.

## Connector claude.ai non si autentica (Tailscale)

Causa: `PUBLIC_BASE` è vuoto nel `.env` perché l'URL `*.ts.net` si conosce solo dopo il login Tailscale. L'issuer OAuth punta a loopback e claude.ai non completa il flow.

Fix (dopo che Tailscale è loggato e hai l'URL):
```bash
ssh <user>@<vps>
sudo -u vps1777 -i
cd vps1777
# Sostituisci con il tuo URL .ts.net reale
sed -i 's|^PUBLIC_BASE=.*|PUBLIC_BASE=https://vps1777.<tuo-tailnet>.ts.net|' .env
docker compose -f compose.yaml -f compose.ingress.tailscale.yaml -f compose.ops.backup.yaml \
  --profile ingress.tailscale --profile ops.backup up -d
# -f/--profile delle feature: quelli di VPS1777_FEATURES nel .env (backup è il default;
# se l'hai tolto, togli i suoi due) — vedi «Ricreare il gateway dopo un cambio del .env»
```

## Connector claude.ai dopo una reinstallazione: i vecchi sono doppiamente morti

Dopo un format/reinstallazione i connector esistenti su claude.ai **non torneranno
mai a funzionare da soli**, per due ragioni indipendenti: il `GATEWAY_SECRET` è
rigenerato (l'URL del connector lo contiene) e, se il device Tailscale è stato
ricreato, anche l'hostname può essere cambiato (es. da `vps1777-1.…` a
`vps1777.…`). Non basta «riconnettere»: su claude.ai vanno **ricreati** (o
aggiornati) con l'URL nuovo stampato dall'installazione. Visto al collaudo su
macchina vergine del 27/08/2026.

## «Autorizza» sulla consent OAuth non fa nulla (Chrome, fino alla 0.43.1)

Sintomo: login ok, la pagina di consenso appare, ma il click su **Autorizza** non
produce niente — nessun errore visibile (c'è, ma solo in console: *«Refused to
send form data … form-action 'self'»*). Causa: Chrome applica la direttiva CSP
`form-action` **anche al redirect che segue il submit**, e quella della pagina
bloccava il 302 verso il client OAuth. Curato nella **0.43.2** (voce `H69` del
registro): la consent allarga `form-action` all'origin del `redirect_uri`
validato. Su una versione precedente il workaround è completare l'autorizzazione
**da Firefox**, che non applica form-action ai redirect.

## L'URL `*.ts.net` appena creato non risolve dal browser

Sintomo: il Funnel è attivo e `/health` risponde da altri punti della rete, ma il
tuo browser dice «server non trovato» anche dopo 30+ minuti. Causa possibile
oltre alla normale propagazione (minuti): un resolver pubblico che ha **cachato
la risposta negativa** chiesta *prima* che il record nascesse — al collaudo del
24/08 era Cloudflare (1.1.1.1), che serviva ancora la zona vecchia mentre Google
(8.8.8.8) già risolveva. Diagnosi: `dig @1.1.1.1 <host>.ts.net` vs
`dig @8.8.8.8 <host>.ts.net`. Cura: il purge pubblico della cache di 1.1.1.1
(`https://one.one.one.one/purge-cache/`), poi svuota anche la cache locale
(`resolvectl flush-caches`).

## Tailscale: il nodo non è autenticato

Causa: `tailscale up` non è stato eseguito o la key era vuota/non valida.

Fix (sull'host):
```bash
ssh <user>@<vps>
sudo tailscale up --authkey=file:<file con la tskey-auth-…> --hostname=vps1777 --accept-dns=false
# Genera la key su https://login.tailscale.com/admin/machines/new-linux
# Poi, un comando solo (serve e funnel separati danno 502, vedi sopra):
sudo tailscale serve reset && sudo tailscale funnel --bg --https=443 http://127.0.0.1:8080
```

## Update: "update già in corso"

Causa: un altro update (o un rollback, o un bootstrap) sta girando **adesso**. Il lock su
`var/update.lock` è un `flock` del kernel: muore col processo che lo tiene, quindi
un crash non lo lascia indietro. Il file resta sul disco, ma non è lui il lock —
non va cancellato. Dentro c'è scritto l'ultimo che l'ha preso: `update` (anche per rollback
e bootstrap) o `check`, col pid e l'ora. Il controllo giornaliero (`vps1777 check`) prende lo
stesso lock mentre gira, e accanto tiene `var/check.lock`: un update che lo trova lì lo
aspetta fino a due minuti (dieci se è il giro rieseguito dalla CLI appena aggiornata), e se non basta esce con 75 e il messaggio «il controllo
giornaliero (vps1777 check) sta ancora girando» (non c'è nessun update in corso: basta riprovare).

Diagnosi:
```bash
vps1777 status                                                  # la riga «⚠ update in corso», se c'è
journalctl -u vps1777-auto-update --no-pager | tail -30         # l'auto-update del timer
journalctl -u vps1777-update --no-pager | tail -30              # quello del pulsante admin
tail -20 onboarding/update_journal.ndjson                       # una riga per step, di ogni update
```
La riga `⚠ update in corso` di `vps1777 status` (`update_in_progress` con `--json`) si
accende solo dallo step 10 (il punto di
non ritorno): un update ancora nei primi step tiene il lock ma lì non compare. E se
l'update è morto dopo lo step 10, resta scritta anche senza
lock: è il segno di un update interrotto a metà, non di uno in corso. Quando nessun
processo è attivo, riprova. Dettagli in [UPDATE.md](UPDATE.md).

Dalla 0.59.0 questo caso esce con **75** («riprova più tardi») e non con 1: le unit
`vps1777-auto-update.service` e `vps1777-update.service` lo contano come riuscito, e non
arriva l'avviso di fallimento su Telegram. Se lo vedi in uno script tuo, 75 vuol dire «il
lucchetto era occupato, riprova» (un update, un rollback o un bootstrap in corso, oppure il
controllo giornaliero che non aveva ancora finito: lo dice il messaggio), non «l'update è fallito».

## `docker cp` verso un container: "container rootfs is marked read-only"

Causa: i servizi di `compose.yaml` (gateway, archive-mcp, nb1777-mcp, nb1777-bot, ocr,
e i lavori `indice-notturno` e `ingest`) girano col rootfs in sola lettura. nb1777-mcp dalla
0.58.0 (`H43`), gli altri da prima. I container degli overlay — caddy, cloudflared,
backup, portainer — **no**: lì `docker cp` funziona. Verso un container in
sola lettura `docker cp` rifiuta di scrivere, anche in `/tmp`, che è una tmpfs. Scrive
solo dentro un volume montato (per esempio `/var/lib/archive/db` del gateway).

Cura: porta il file con un `exec` che scrive dall'interno, su stdin:
```bash
docker exec -i vps1777-nb1777-mcp-1 sh -c 'cat > /tmp/NOME' < file-locale
```
Il file nasce dell'utente del servizio (`app`), che è anche chi potrà toglierlo: con
`cap_drop: ALL` root, dentro il container, non ha `CAP_DAC_OVERRIDE`. Leggere fuori
(`docker cp <container>:<percorso> -`) funziona come sempre. `vps1777 archive-ingest` fa
già così dalla 0.58.0.

`/tmp` è una tmpfs da 64 MB: per un file più grande scrivi in un volume del servizio
(per nb1777-mcp `/var/lib/nlm-artifacts/`), come fa `vps1777 archive-ingest`: i file
testuali nel volume dell'archivio (`/var/lib/archive/coda/`, via gateway), quelli da
trascrivere in `/var/lib/nlm-artifacts/ingest/` di nb1777-mcp.

## Update: digest mismatch al pull

Causa: i digest delle immagini pullate non combaciano con `images.lock` del
bundle di release (release corrotta o manomissione registry).

L'update abortisce **prima** di toccare lo stack — non è un guasto, è la
verifica supply-chain che fa il suo lavoro. Controlla la release su GitHub e
riprova. Vedi [UPDATE.md](UPDATE.md).

## Update: verifica firma cosign fallita ("firma richiesta ma cosign assente")

Da **v0.23.0** la verifica **cosign** della firma di release è **obbligatoria
di default** (fail-closed): le release sono sempre firmate e la CLI prova a
installare cosign da sé se manca. L'update abortisce **prima** di toccare lo
stack se la firma non verifica o se cosign è assente e non installabile.

Cause:
- cosign mancante e non installabile (rete/permessi) → `verifica firma richiesta ma cosign è assente e non installabile`
- cosign scaricato ma con un'impronta diversa da quella attesa (download alterato, o un'architettura senza impronta) → prima `auto-install di cosign rifiutato: impronta …` (o `nessuna impronta per l'architettura …`), poi lo stesso errore
- firma `.sig`/`.pem` assente o non valida nel bundle → `cosign verify-blob fallita`

Fix: risolvi la causa (installa cosign da [github.com/sigstore/cosign](https://github.com/sigstore/cosign), o verifica la release su GitHub). Via d'emergenza **consapevole** — accetti una release non verificata, usala solo se sai cosa fai:
```bash
vps1777 update --no-require-cosign          # una tantum
# oppure, persistente, nel .env:  VPS1777_REQUIRE_COSIGN=0
```
Dettagli in [UPDATE.md](UPDATE.md).

## Update: rollback non healthy (exit 2)

Il caso peggiore: nemmeno il rollback torna in salute. La CLI si ferma senza
thrashing e ti avvisa su Telegram. Hai tre paracadute:

1. snapshot locale in `var/snapshot/pre-update/` (non cifrato)
2. backup age in `backups/`
3. [BACKUP-RESTORE.md](BACKUP-RESTORE.md) per il disaster recovery

## Card admin Update: "check stantio"

Causa: il timer giornaliero (`vps1777-check-update.timer`) non gira o GitHub
era irraggiungibile all'ultimo check (nessun rumore by design: solo il badge).

Diagnosi:
```bash
systemctl list-timers vps1777-check-update.timer
journalctl -u vps1777-check-update --no-pager | tail -20
vps1777 check     # forza il check subito
```

## Mini App: il bottone apre un URL vecchio ("Name or service not known")

Il client Telegram può avere in cache un **menu button legacy** o una **Main
Mini App** configurata a mano in BotFather con un host che non esiste più.
Il menu button corretto lo imposta il bot a ogni avvio (`set_chat_menu_button`
→ "Pannello" → `PUBLIC_BASE/app`).

1. Riavvia il client Telegram (o prova dal telefono): il bottone diventa
   "Pannello".
2. Se persiste: @BotFather → `/mybots` → il tuo bot → **Bot Settings →
   Configure Mini App** → correggi o **disabilita** la Main App legacy.
3. Verifica cosa c'è lato server:
   ```bash
   TOK=$(sudo cat /home/vps1777/vps1777/secrets/telegram_bot_token.txt)
   curl -s "https://api.telegram.org/bot$TOK/getChatMenuButton?chat_id=<TELEGRAM_OWNER_ID>"
   ```
   Il `chat_id` serve: il bot imposta il bottone solo nella chat dell'owner, e senza
   `chat_id` Telegram risponde col bottone di default di tutte le chat.

## Mini App: "Questo account Telegram non è l'owner del gateway"

`/app/auth` limita l'accesso a `TELEGRAM_OWNER_ID` (in `.env`) — verificato
**server-side**, non basta che il bot ti risponda. Controlla che l'id sia il
tuo (`@userinfobot`) e che il gateway lo veda:
```bash
docker exec vps1777-gateway-1 printenv TELEGRAM_OWNER_ID
```
Questo messaggio vuol dire che un id configurato c'è, ma non è il tuo (se fosse vuoto
vedresti «manca TELEGRAM_OWNER_ID nel .env del server», voce sotto): correggi
`TELEGRAM_OWNER_ID` nel `.env` e ricrea gateway e bot con gli overlay dello stack, come in
«Ricreare il gateway dopo un cambio del `.env`» (con `up -d nb1777-bot gateway` in fondo).

## Mini App: risponde `503 owner_not_configured`

Causa: manca `TELEGRAM_OWNER_ID` nel `.env`. Da **v0.22.0** gli endpoint
owner-only sono **fail-closed**: finché l'owner non è impostato la Mini App
nega TUTTI (503) e il bot risponde «Bot privato.» a chiunque. Lasciarlo vuoto
**non** è senza conseguenze.

Fix:
```bash
docker exec vps1777-gateway-1 printenv TELEGRAM_OWNER_ID   # vuoto = non configurato
```
Prendi il tuo id da @userinfobot, mettilo in `.env`, poi ricrea gateway e bot con gli
overlay dello stack («Ricreare il gateway dopo un cambio del `.env`», con
`up -d nb1777-bot gateway` in fondo).

Il 503 ha una seconda causa, e il pannello le distingue: con `owner_not_configured` dice
«manca TELEGRAM_OWNER_ID nel .env del server»; con `503 bot_token_not_configured` dice «Il
gateway non ha la chiave della Mini App». Manca la chiave `telegram_webapp_secret` (di
solito un token del bot messo a mano dopo l'installazione), e la cura è
`./tools/rotate-secret.sh telegram_bot_token`.

## `429` / `rate_limited` su connector o Mini App

Causa: da **v0.25.0** gli endpoint di auth pubblici hanno un **rate-limit
per-IP** (difesa anti-raffica). Le soglie:
- `/register` (DCR del connector): 10 ogni 5 min
- `/token` (OAuth del connector): 60 al minuto
- `/app/auth` (Mini App): 20 ogni 5 min

Con IPv6 il conto è per rete /64: più dispositivi della stessa casa o dello stesso ufficio
condividono la soglia.
- `/carica/<gettone>` (link di caricamento): 20 ogni 5 min
- `/scarica/<nome>` (link firmati): 30 ogni 5 min
- login `/admin/login`: 5 errori in 5 min → IP bloccato per 15 min («Troppi tentativi
  falliti»; con IPv6 si blocca la rete /64, dal 20/12/2026)

Non è un guasto: hai superato la soglia (retry a raffica, script, o più client
dietro lo stesso IP). Il contatore è **in-memory** e si azzera al **restart del
gateway**. Aspetta la finestra o riavvia:
```bash
docker compose restart gateway
```

## Nei log/audit l'IP client è sempre lo stesso (es. l'IP della bridge Docker)

Causa: da **v0.28.0** il gateway si fida degli header `X-Forwarded-*` solo dai
peer in `GATEWAY_FORWARDED_ALLOW_IPS` (default
`127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16` — loopback + bridge Docker
private). Dietro un ingress **custom** il cui IP non rientra in quei range l'XFF
viene ignorato, e in audit/rate-limit compare sempre l'IP del proxy invece di
quello reale del client.

Fix: aggiungi l'IP/subnet del tuo ingress a `GATEWAY_FORWARDED_ALLOW_IPS` nel
`.env` e ricrea il gateway con gli overlay dello stack («Ricreare il gateway dopo un
cambio del `.env`»: un `up -d gateway` nudo lo lascia senza ingresso). **NON** impostarlo a
`*`: riaprirebbe lo spoofing degli header (rate-limit/lockout/audit
falsificabili da un client pubblico).

## `/admin/nlm` dice "nb1777-mcp non raggiungibile"

Causa: dalla **v0.30.0** il gateway non monta più il volume del profilo
NotebookLM (i cookie Google li possiede solo `nb1777-mcp`, vedi
[SECURITY.md](../SECURITY.md)). Per mostrare lo stato — e per installare un
profilo caricato — il gateway **chiede a `nb1777-mcp`** sulla rete interna. Se
quel servizio è giù o non risponde, il gateway lo dice invece di mentire
sostenendo che il profilo non c'è.

Fix: guarda `nb1777-mcp`.
```bash
docker compose ps nb1777-mcp
docker compose logs --tail 50 nb1777-mcp
docker compose up -d nb1777-mcp
```
Se il servizio è su ma la risposta è comunque un errore, controlla che abbia il
segreto condiviso montato (`GATEWAY_SECRET_FILE`): senza, gli endpoint interni
negano tutti (fail-closed).
```bash
docker exec vps1777-nb1777-mcp-1 sh -c 'test -s /run/secrets/gateway_secret && echo secret ok || echo SECRET MANCANTE'
```

## Reset completo (perdi dati)

```bash
docker compose down -v --remove-orphans   # -v cancella i volumi; --remove-orphans
                                          # prende anche l'ingress, che sta in un
                                          # overlay e senza resterebbe acceso
# i volumi degli overlay, che `down` non conosce
docker volume ls -q --filter label=com.docker.compose.project=vps1777 | xargs -r docker volume rm
rm -f secrets/*.txt .env && rm -rf backups/   # secrets/README.md è del repo: resta
./setup.sh                   # ricominci da capo
```
