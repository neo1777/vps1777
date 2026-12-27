# Ops — vps1777

Hardening di base (automatico) e profili operativi **opzionali**.

## Hardening di base (lo fa l'installer)

Durante il deploy, `step_prepare` applica un hardening minimo **sicuro** sull'host:

- **`unattended-upgrades`** — patch di sicurezza automatiche (scrive `/etc/apt/apt.conf.d/20auto-upgrades`, abilita il servizio).
- **`fail2ban`** — blocca i brute-force SSH (banna gli IP con troppi login falliti; non tocca chi si autentica correttamente).

> **Perché NON disabilitiamo password/root login via SSH.** L'installer si connette
> via **password** e si riconnette dopo il reboot di test sempre via password:
> disabilitare `PasswordAuthentication` o `PermitRootLogin` *durante* il deploy
> ti chiuderebbe fuori. È un hardening da fare **a mano dopo**, una volta caricata
> la tua chiave SSH:
> ```bash
> ssh-copy-id <user>@<IP_VPS>            # carica la tua chiave
> # poi sulla VPS, in /etc/ssh/sshd_config.d/99-hardening.conf:
> #   PasswordAuthentication no
> #   PermitRootLogin prohibit-password
> sudo systemctl restart ssh
> ```
> Fallo solo dopo aver verificato che il login a chiave funziona.

## Le feature dichiarate — cosa il reinstall riproduce (e perché non si perde nulla)

Le funzioni operative di vps1777 (backup notturno, auto-update sicuro, Portainer, il
certificato DNS-01 di Caddy) sono
**dichiarate**, non attivate a mano una volta e poi dimenticate. La dichiarazione vive in
una riga del `.env` della VPS:

```
# il default: backup + auto-update sicuro
VPS1777_FEATURES=backup,autoupdate
```

L'installazione legge questa riga e accende le feature corrispondenti, su tutte le vie:
l'installer grafico, `deploy.sh`, il bootstrap e `setup.sh`, che dal 29/09 avvia anche gli
overlay delle feature (`compose.ops.backup.yaml` col profilo `ops.backup`) al primo giro.
Prima il backup partiva solo al primo update. Quindi un reinstall della VPS non riparte
"nudo": riproduce le feature dichiarate. Anche update e rollback la rileggono per intero:
ne ricavano i profili compose (`backup`, `portainer`) per lo `up` che fanno, e dal 29/09
accendono o spengono il timer dell'auto-update secondo la riga. Le altre unit le
reinstallano e ne lasciano l'abilitazione com'è (un operatore può averne spenta una di
proposito), tranne `vps1777-ingest.path`: dalla 0.84.0 è il modo in cui `/admin/archive`
indicizza i caricamenti, e update e rollback la riaccendono sempre. L'installer grafico chiude con un **referto** che
le elenca (e `deploy.sh` con un blocco equivalente):

```
✓ Feature attive: backup=ON · auto-update sicuro=ON · portainer=OFF
```

> **Perché questa riga esiste — ed è il cuore del "non perdere funzioni".** Prima di v0.38.0
> queste erano profili **opt-in**: attivati a mano, e un reformat della VPS li perdeva **in
> silenzio** — nessun documento mentiva, ma la funzione spariva. È successo davvero con
> l'auto-update: declassato il 4 luglio, il rimpiazzo costruito il 17, e per due settimane la VPS non si
> auto-aggiornava senza che nessuno se ne accorgesse.
>
> La cura non è "ricordarsi meglio" (la memoria di chi installa, o di una sessione di lavoro,
> muore). La cura è **lo stato dichiarato**: se una feature non c'è, o è **dichiarata** (e il
> referto lo mostra), o è un **bug che il reinstall non ha rispettato la dichiarazione** — mai
> "ci siamo dimenticati". `VPS1777_FEATURES` è alla VPS ciò che il **ledger delle feature**
> (`features.yaml`, verificato in CI) è al repo: la memoria che sopravvive a chi la scrive.

Per cambiare le feature, oggi, i gesti sono due e servono entrambi:

1. **Modifica `VPS1777_FEATURES`** nel `.env`: è ciò che il prossimo reinstall riprodurrà.
2. **Applica il cambio adesso**, se non vuoi aspettare il prossimo update:
   - `autoupdate` — `sudo systemctl enable --now vps1777-auto-update.timer` per
     accenderlo, `sudo systemctl disable --now vps1777-auto-update.timer` per spegnerlo
     (sono fra i comandi che l'operatore può lanciare con sudo, vedi «Che cosa può fare
     l'operatore con sudo» più sotto). Senza questo passo il timer resta
     com'era fino al primo update che installa davvero o al primo rollback, che lo
     riallineano alla riga del `.env`.
   - `backup`, `portainer` — sono profili compose: la CLI li aggiunge ai `docker compose`
     di update e rollback, quindi entrano al prossimo update **che installa davvero** (a
     versione già corrente `vps1777 update` risponde «già aggiornato» e non tocca lo
     stack). Per accenderli subito, il comando della sezione [Profili
     opzionali](#profili-opzionali); per spegnerne uno, `docker rm -f vps1777-backup` (o
     `vps1777-portainer`): togliere il file dal comando non ferma un container già acceso,
     lo lascia lì come orfano.
   - `caddy-dns01` — il certificato di Caddy via DNS-01 (Cloudflare), solo con
     `INGRESS_PROFILE=ingress.caddy`: con un altro ingresso la CLI **rifiuta** di
     costruire il compose finché la riga c'è. Non ha un profilo suo — ridefinisce il
     servizio `caddy` — e vuole il token in `secrets/cf_api_token.txt`. Per applicarla
     subito, il comando di [INGRESS.md](INGRESS.md) §DNS-01 (`up -d --force-recreate caddy`).

Il referto lo stampa solo l'installazione: dopo un cambio a mano, lo stato vero lo dicono
`systemctl list-unit-files 'vps1777-*' --state=enabled` e `docker ps` — **l'assenza parla**
anche lì.

> ⚠️ **Non è una feature dichiarata: `vps1777-indice-notturno.timer`.** L'aggiornamento
> notturno dell'indice della ricerca per senso si accende a mano
> (`vps1777 indice-notturno --abilita`, vedi [UPDATE.md](UPDATE.md)) e non sta in
> `VPS1777_FEATURES`: un reinstall **non** lo riaccende. Dopo un reinstall va riacceso.

## Aggiornamenti — auto-update sicuro (di default) + on-demand

Da **v0.38.0** l'aggiornamento è **automatico e sicuro di default**, e resta anche
manuale quando vuoi. Tre pezzi, un solo motore (`vps1777 update`, con backup + verifica
firma/digest + migrazioni + health-gate 180s + **rollback automatico**):

| quando | chi lo fa | cosa fa |
|---|---|---|
| **ogni giorno, da solo** | `vps1777-auto-update.timer` → `.service` | applica l'update sicuro **senza che tu faccia nulla**, ma solo una release pubblicata da **almeno 48 ore** (quarantena, vedi [UPDATE.md](UPDATE.md)); il timer lo accende l'installazione se la feature `autoupdate` è dichiarata (`VPS1777_FEATURES`, default sì) |
| **ogni giorno, avvisa** | `vps1777-check-update.timer` | **controlla e notifica** su Telegram («aggiornamento disponibile»), non applica |
| **quando vuoi tu** | CLI `vps1777 update` o pulsante admin → tab **Update** | applica **on-demand**, stessa rete di sicurezza |

> **Sicuro** vuol dire una cosa precisa: ogni applicazione fa **backup + snapshot** prima,
> verifica la **firma cosign** e il **digest**, applica le **migrazioni**, e se lo stack non
> torna in salute entro 180s fa **rollback automatico** alla versione di prima (immagini
> e file gestiti), e ripristina anche i dati dallo snapshot quando l'update aveva
> eseguito una migrazione che li modifica. È la differenza
> con Watchtower (rimosso nella 0.67.0, vedi sotto): l'auto-update sicuro NON è "pulla e
> riavvia e speriamo".

> **Default dichiarato, non ricordato.** L'auto-update sicuro è ON di default perché
> `autoupdate` è in `VPS1777_FEATURES` (`.env`). Un reinstall lo **riproduce** — non
> sparisce in silenzio. Per spegnerlo servono i due gesti di sopra: togli `autoupdate` da
> `VPS1777_FEATURES` (così il prossimo reinstall non lo riaccende) **e**
> `sudo systemctl disable --now vps1777-auto-update.timer` (così si spegne adesso, senza
> aspettare il prossimo update o rollback, che lo spegnerebbero comunque leggendo la riga). Verifica: `systemctl is-enabled vps1777-auto-update.timer` →
> `disabled`.

Log: `journalctl -u vps1777-auto-update -u vps1777-update -u vps1777-check-update`.

## Profili opzionali

Si attivano aggiungendo il file override + il `--profile`. Esempio con Tailscale:

```bash
docker compose -f compose.yaml -f compose.ingress.tailscale.yaml \
  -f compose.ops.portainer.yaml \
  --profile ingress.tailscale --profile ops.portainer up -d
```

> **Immagini di terzi — digest-pinnate.** Le immagini non-vps1777 usate nei compose
> (`caddy`, `cloudflared`, `portainer`)
> sono **pinnate al digest** (`tag@sha256:…`): non un `latest` che cambia sotto i piedi. Ogni
> lunedì `.github/workflows/immagini-di-terzi.yml` confronta ogni digest con quello che il
> registro dà quel giorno e, oltre i 30 giorni di ritardo, apre una issue; l'aggiornamento si fa
> a mano, in una PR, dopo aver provato l'immagine nuova. Dependabot non legge gli overlay
> `compose.ingress.*`/`compose.ops.*`, e Renovate è configurato ma non installato (vedi
> [SECURITY.md](../SECURITY.md), Supply-chain).

### `ops.portainer` — cruscotto visuale dei container

[Portainer CE](https://www.portainer.io/) dà una UI web per vedere/gestire
container, stack, log e volumi.

- **Non è esposto a internet**: è pubblicato **solo su `127.0.0.1`** della VPS.
  Ci accedi via **tunnel SSH** dal tuo PC:
  ```bash
  ssh -L 9443:127.0.0.1:9443 <user>@<IP_VPS>
  # poi apri https://localhost:9443 → al primo accesso crei l'utente admin
  ```
  > Per sicurezza Portainer **blocca la creazione dell'admin** se non la fai
  > entro pochi minuti dall'avvio del container. Se ti dice "timeout", riavvialo:
  > `docker restart vps1777-portainer` e riapri subito il tunnel.
- Monta il Docker socket (gli serve per gestire i container): è il motivo per
  cui **non si espone mai a internet**. Il gateway pubblico resta senza socket;
  Portainer è un tool admin separato e locale. Dalla 0.98.71 sta
  solo su `gestione`, dove non c'è nessun altro contenitore: una rete ponte col masquerade spento, che serve solo a pubblicare
  la porta sul loopback (da una rete interna Docker non pubblica niente). Da lì le connessioni
  verso Internet non tornano; i nomi esterni però si risolvono. Provato il 06/12/2026 su una
  macchina vera: dal tunnel risponde, da fuori senza tunnel la connessione è rifiutata.
- **Sorvegliato dall'host**: l'immagine contiene solo il binario, quindi non ha con che farsi
  un healthcheck. Con la feature `portainer` dichiarata, `vps1777 check` (il timer
  giornaliero) lancia `tools/portainer-vivo.sh`, che interroga
  `https://127.0.0.1:9443/api/system/status`: se non risponde lo scrive nel log e manda una
  notifica Telegram, e un'altra quando torna. A mano: `bash tools/portainer-vivo.sh` (esce 0
  se risponde, 1 se non risponde, 2 se non ha potuto guardare).

### Watchtower — **rimosso nella 0.67.0**

Watchtower (profilo `ops.autoupdate`, con un overlay suo) fu l'auto-update d'origine:
pullava e riavviava i container a ogni tag nuovo, **senza** backup, migrazioni, health-gate
né rollback. Declassato il 04/07/2026, è stato **tolto nella 0.67.0**: l'immagine
`containrrr/watchtower` è archiviata a monte (ultima release v1.7.1, novembre 2023) e
montava il Docker socket, cioè accesso root all'host, su un'immagine che nessuno patcha più.
Il suo posto è dell'**auto-update sicuro** (il timer sopra), acceso di default.

**Se l'avevi attivo:**

- `vps1777 update` alla 0.67.0 **ferma e rimuove** il container `vps1777-watchtower`
  (lo dice nel log, allo step 11). Non serve fare niente prima.
- Se in `.env` c'è ancora `watchtower` dentro `VPS1777_FEATURES`, i comandi della CLI che
  parlano con lo stack (update, rollback e gli altri che costruiscono un `docker compose`)
  te lo ricordano e la ignorano: **toglila** dalla riga. Se volevi l'aggiornamento automatico,
  lascia (o metti) `autoupdate`.
- Hai aggiornato senza la CLI e il container è ancora su? `docker ps -a --filter
  name=vps1777-watchtower`, poi `docker rm -f vps1777-watchtower`.

### `ops.backup` — backup volumi age-encrypted

Vedi [BACKUP-RESTORE.md](BACKUP-RESTORE.md).

Il container `backup` **non monta `docker.sock`** e **non installa `docker-cli`**
(finding H13): montare il socket darebbe a un container di servizio il controllo
root-equivalente dell'host. I volumi dati gli sono invece montati **direttamente
in sola lettura** sotto `/volumes/<nome>` e `backup.sh` li tara da lì
(`BACKUP_VOLUMES_DIR`). Lo stesso `backup.sh` resta *dual-context*: sull'**host**
dumpa via `docker run`, **dentro il container** usa i mount diretti. Col profilo
`ingress.caddy` esistono anche `caddy-data`/`caddy-config`: il container non li monta
(l'overlay vale per tutti gli ingressi), ma il backup dall'host — `./tools/backup.sh` a mano
e quello che fa `vps1777 update` — li prende, perché chiede a Docker i volumi con
l'etichetta del progetto e li unisce a quelli di `compose.yaml`. Se mancano, Caddy riottiene
i certificati da solo all'avvio.

L'immagine è del progetto (`vps1777-backup`, `services/backup`): `age`, `bash`, `zstd` e `sqlite` sono
già dentro, il container non ha rete e il suo rootfs è in sola lettura (H82). I dump, prima di essere
cifrati, stanno nel volume `backup-tmp`: si svuota a ogni avvio e a ogni giro, e nessun backup lo
salva. Un backup lanciato a mano nel container mentre ne gira un altro lo aspetta (al più un'ora).

## Combinare i profili

I profili sono indipendenti e cumulabili. Aggiungi più `-f compose.ops.*.yaml`
e più `--profile ops.*` allo stesso comando.

## Che cosa può fare l'operatore con sudo

L'utente operatore (di default `vps1777`) non ha una password e non è nel gruppo `sudo`. Con
`sudo` può lanciare solo ciò che la CLI usa per installarsi e aggiornarsi:

- `install` della CLI in `/usr/local/bin/vps1777`, di cosign in `/usr/local/bin/cosign`, e
  delle unit `vps1777-*` in `/etc/systemd/system/`;
- `systemctl daemon-reload`, e `systemctl enable|disable --now` dei timer e dei path `vps1777-*`;
- `chown -hR` a se stesso delle cartelle `onboarding`, `var`, `backups` e `releases` del prodotto.

Ogni altra cosa (`sudo systemctl stop ssh`, `sudo chown` su `/etc`, `sudo install` altrove) è
negata. Le regole stanno in `/etc/sudoers.d/90-<operatore>` e le scrive
`tools/sudoers-operatore.sh`.

**Non è un confine.** L'operatore resta equivalente a root: sta nel gruppo `docker` e può
installare una unit `vps1777-*` scritta da lui. Le regole tolgono l'errore e l'abuso semplice.

**Su una macchina installata prima della 0.98.8** le regole sono ancora quelle larghe (i tre
comandi, con qualunque argomento) e l'operatore è nel gruppo `sudo`. Per stringerle, da root,
dopo aver aggiornato almeno alla 0.98.8:

```bash
sudo bash /home/vps1777/vps1777/tools/sudoers-operatore.sh --installa vps1777 /home/vps1777/vps1777
sudo -u vps1777 /bin/bash /home/vps1777/vps1777/tools/sudoers-tabella.sh /home/vps1777/vps1777   # deve uscire 0
```

Il primo comando valida le regole prima di installarle e toglie l'operatore dal gruppo `sudo`;
il secondo prova, senza eseguire niente, che gli usi veri passino e gli abusi siano negati. Con
un `sudo` più vecchio della 1.9.10 il primo esce 3 e non tocca niente.
