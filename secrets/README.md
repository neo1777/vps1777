# secrets/ — i valori non entrano MAI in git

Questa cartella contiene i segreti dell'installazione. **I `.txt` sono
gitignorati e nessun valore è mai entrato nella storia del repo** (verificato il 22/11/2026:
`git log --all --diff-filter=A --oneline -- 'secrets/*.txt'` non dà nessun commit; il gate
anti-leak della CI, `security/check_no_leaks.py`, lo controlla a ogni PR).
`setup.sh` li genera se mancano o sono vuoti ed è idempotente: non tocca quelli già
pieni (tranne `telegram_webapp_secret.txt`, che ricalcola sempre dal token), quindi
rilanciarlo non invalida un'installazione viva.

| file | a cosa serve | chi lo monta |
|---|---|---|
| `gateway_secret.txt` | il segmento segreto delle URL dei connettori (`/<SECRET>/<servizio>/mcp`) **e** il canale interno verso nb1777-mcp (`/internal/*`: stato **e installazione** dei profili NotebookLM, notifiche del bot) | gateway, nb1777-mcp, bot |
| `archive_desc_secret.txt` | **solo** il canale `set_description` (archive-mcp → gateway) | gateway, archive-mcp |
| `oauth_signing_secret.txt` | firma dei token OAuth | gateway |
| `admin_password_bcrypt.txt` | hash della password admin | gateway |
| `telegram_bot_token.txt` | token del bot | bot |
| `telegram_webapp_secret.txt` | chiave **derivata** dal token (HMAC_SHA256 con chiave «WebAppData») con cui si verifica la Mini App: non si scrive a mano | gateway |
| `cloudflared_token.txt` | token del tunnel (solo ingresso Cloudflare) | cloudflared |
| `cf_api_token.txt` | token API Cloudflare per la sfida DNS-01 (solo feature `caddy-dns01`) | caddy |

## Perché due segreti e non uno (D9, 20/07/2026)

`archive_desc_secret` è **deliberatamente separato** da `gateway_secret`.
Riusare quest'ultimo sarebbe stato più comodo — ed è ciò che la prima
implementazione aveva fatto — ma quel segreto apre anche il canale dei profili
NotebookLM: montarlo su `archive-mcp`, per una funzione che scrive un campo di
testo, significa che un `archive-mcp` compromesso eredita **anche quel potere**.
Privilegio minimo, anche fra servizi di casa: si riusa il *pattern*, non il
*segreto*.

Non c'è fallback dell'uno sull'altro: se `archive_desc_secret` manca, il canale
non scrive (fail-closed). Un fallback silenzioso rimetterebbe in piedi l'esatto
ampliamento di privilegio che questa separazione esiste per evitare.

## Se manca un file

`vps1777 update` **si ferma prima di toccare lo stack**, al controllo dei segreti: un file
assente o vuoto lo blocca, senza backup, senza scaricare immagini e senza rollback, e il
messaggio dice quale file e come rimediare. Il rimedio dipende dalla natura del segreto:

- i tre casuali (`gateway_secret`, `archive_desc_secret`, `oauth_signing_secret`) li rigenera
  `setup.sh`, senza toccare gli altri;
- la password dell'admin la CLI non la genera: si sceglie di nuovo con
  `./tools/rotate-secret.sh admin_password` (anche `setup.sh`, se il suo file manca, la
  richiede e offre di generarne una);
- i token li rilascia il fornitore: quello di Telegram si rimette con
  `./tools/rotate-secret.sh telegram_bot_token`; quelli di Cloudflare a mano (vedi sotto e
  [docs/SECRETS.md](../docs/SECRETS.md)): lo script non li gestisce.

Fa eccezione il token del bot lasciato vuoto di proposito (bot «in attesa»): è uno stato
ammesso, e l'update prosegue.

Con un `docker compose up` **a mano**, invece, nessuno controlla: senza il file lo stack non
parte, e con un file **vuoto** parte e il canale resta fail-closed, cioè un difetto di
provisioning travestito da bug del codice.

## Rotazione

Per `gateway_secret`, `oauth_signing_secret`, `admin_password` e `telegram_bot_token`
usa `./tools/rotate-secret.sh <nome>`: scrive il valore nuovo e riavvia chi lo monta. Per
il token del bot rideriva anche la chiave della Mini App: cambiare a mano solo il token
la rompe (il bot risponde, la Mini App rifiuta tutti). Ruotare `gateway_secret` cambia
le URL dei connettori, che vanno aggiornate in ogni client.

A mano restano `archive_desc_secret` — sostituisci il contenuto e riavvia gateway e
archive-mcp — e i token Cloudflare, i cui servizi stanno negli overlay (procedura in
[docs/SECRETS.md](../docs/SECRETS.md)). `archive_desc_secret` tocca solo gateway e
archive-mcp: ruotarlo non ha effetti sul resto — che è, in pratica, il vantaggio di
averlo separato.
