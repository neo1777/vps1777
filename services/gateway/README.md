# gateway

OAuth 2.1 + DCR + reverse proxy MCP + pannello `/admin/*` + Mini App `/app/*`.

## Variabili d'ambiente

| Var | Default (codice; compose se diverso) | Descrizione |
|---|---|---|
| `GATEWAY_HOST` | `0.0.0.0` | bind address |
| `GATEWAY_PORT` | `8080` | porta interna |
| `GATEWAY_LIMIT_CONCURRENCY` | `100` | connessioni contemporanee oltre le quali il gateway risponde 503; ogni upstream può tenerne al più il 40% |
| `LOG_LEVEL` | `INFO` | livello del log del container |
| `GATEWAY_PUBLIC_BASE` | (none; compose: `PUBLIC_BASE` dal `.env`) | URL pubblico (`https://...`). Lasciato vuoto → loopback dev |
| `GATEWAY_UPSTREAMS` | (none; compose: `archive=archive-mcp:8002,nb1777=nb1777-mcp:8003`) | CSV `name=host:port` per ogni MCP plugin |
| `GATEWAY_SECRET_FILE` | (none; compose: `/run/secrets/gateway_secret`) | path al file contenente il namespace URL |
| `OAUTH_SIGNING_SECRET_FILE` | (none; compose: `/run/secrets/oauth_signing_secret`) | JWT signing key file |
| `OAUTH_PWD_HASH_FILE` | (none; compose: `/run/secrets/admin_password_bcrypt`) | hash bcrypt admin |
| `OAUTH_ALLOWED_EMAILS` | (none) | CSV delle email del proprietario. Al pannello `/admin` entra **solo la prima**; il proxy dei connettori accetta un token il cui `sub` è una qualunque della lista. Vuota: non passa nessuno |
| `OAUTH_REQUIRED` | `true` | `false` spegne il Bearer sul proxy MCP: solo per sviluppo locale |
| `OAUTH_ACCESS_TOKEN_LIFETIME` | `900` | sec |
| `OAUTH_ADMIN_COOKIE_LIFETIME` | `28800` | sec: durata del cookie del pannello `/admin` |
| `OAUTH_MINIAPP_TOKEN_LIFETIME` | `3600` | sec: durata del token della Mini App |
| `OAUTH_REFRESH_TOKEN_LIFETIME` | `2592000` | sec |
| `OAUTH_CORS_ORIGINS` | `https://claude.ai` (compose: `+ https://web.telegram.org`) | CSV |
| `OAUTH_TRUSTED_REDIRECT_HOSTS` | `claude.ai,claude.com` | CSV degli host di redirect che la pagina di consenso dà per noti; verso gli altri (tranne il loopback) chiede una conferma in più (H84) |
| `TELEGRAM_WEBAPP_SECRET_FILE` | (none; compose: `/run/secrets/telegram_webapp_secret`) | chiave derivata dal token del bot, per verificare l'`initData` della Mini App (il token intero il gateway non lo monta: `TELEGRAM_BOT_TOKEN_FILE` resta solo come ricaduta, H54) |
| `TELEGRAM_OWNER_ID` | `0` | owner della Mini App; 0 o vuoto = non entra nessuno (fail-closed) |
| `ARCHIVE_INGEST_CODA` | `false` (compose: `true`) | `/admin/archive` mette i file in coda per il job `ingest` invece di indicizzarli nel gateway |
| `ARCHIVE_TELEGRAM_PROPRIETARIO` | (vuoto) | i nomi del proprietario negli export Telegram, separati da virgole: senza, l'ingest non sa dire chi è `human` e chi `other` |
| `OCR_URL` | (none; compose: `http://ocr:8004/ocr`) | servizio OCR per le immagini |
| `ARCHIVE_DESC_SECRET_FILE` | (none; compose: `/run/secrets/archive_desc_secret`) | segreto di `/internal/archive/*` |
| `AUDIT_LOG_PATH` | `/var/lib/gateway/audit.jsonl` | path scrittura audit |
| `AUDIT_RETENTION_DAYS` | `90` | potatura dell'audit oltre N giorni (0 = nessuna potatura per età; il tetto di 20 MB vale comunque) |
| `NLM_INTERNAL_BASE` | `http://nb1777-mcp:8003` | dove il gateway raggiunge nb1777-mcp sulla rete interna |
| `ONBOARDING_DIR` | `/var/lib/onboarding` | cartella condivisa col primo setup |
| `ARCHIVE_DB_DIR` | `/var/lib/archive/db` | la cartella dei DB dell'archivio (volume condiviso con archive-mcp): il gateway ci mette i `.db` caricati così come sono; quelli da indicizzare li scrive il job `ingest` |
| `GATEWAY_FORWARDED_ALLOW_IPS` | `127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16` | peer fidati per `X-Forwarded-For` |
| `TMPDIR` | (compose: `/var/lib/uploads`) | spool degli upload su disco |
| `VPS1777_TAG` | `dev` | versione deployata (mostrata nel footer + card Update) |
| `VPS1777_VERSION` | `0.0.0-dev` | versione dell'immagine (iniettata dalla CI di release) |

Fuori da compose `GATEWAY_UPSTREAMS` e le variabili `*_FILE` vanno passate: nel codice
(`app/settings.py`) sono vuote, e senza segreti il gateway nega (fail-closed).

**Non tutte si cambiano dal `.env`.** Il servizio legge tutte le variabili della tabella, ma
`compose.yaml` gliene passa solo una parte. Queste otto oggi NON le passa, quindi scriverle
nel `.env` non ha effetto (vale il default del codice): `GATEWAY_LIMIT_CONCURRENCY`,
`LOG_LEVEL`, `OAUTH_ADMIN_COOKIE_LIFETIME`, `OAUTH_MINIAPP_TOKEN_LIFETIME`,
`OAUTH_TRUSTED_REDIRECT_HOSTS`, `NLM_INTERNAL_BASE`, `ONBOARDING_DIR`, `ARCHIVE_DB_DIR`. Per
cambiarne una serve aggiungerla all'`environment:` del gateway in un overlay di compose.

## Endpoint principali

- `GET /health` — healthcheck (`?deep=1`: proba anche gli upstream MCP, 503 se giù; solo per i chiamanti interni, da fuori 403)
- `GET /.well-known/oauth-{protected-resource,authorization-server}` — discovery OAuth
- `GET /.well-known/oauth-protected-resource/<SECRET>/<servizio>/mcp` — il documento di scoperta di un connettore (RFC 9728): dice che la risorsa è il suo indirizzo, così la pagina di consenso sa per quale servizio è la richiesta. Col segreto sbagliato o un servizio che non c'è: lo stesso 404 del proxy
- `POST /register` — Dynamic Client Registration OAuth
- `GET|POST /authorize` (pagina di consenso e decisione: dice a quale host va il permesso e, se non è noto, chiede una conferma; il proprietario sceglie con quale permesso: leggere, leggere e fare domande, o scrivere; se la richiesta nomina un servizio la pagina mostra solo i suoi permessi, altrimenti quelli di tutti i servizi, e il proprietario sceglie anche per quale vale, uno solo), `POST /token` — flow OAuth 2.1
- `/admin/{login,setup,nlm,archive,update,salute,secrets,connettori,temi,audit}` — pannello admin; in più `POST /admin/logout`, `POST /admin/archive/delete`, `POST /admin/connettori/revoca`, `POST /admin/update/check`, `GET /admin/nlm/artifact/{name}`
- `GET /internal/notifications` — la coda degli avvisi per il proprietario (un connettore OAuth appena autorizzato), che il bot preleva; solo rete interna + `X-Vps1777-Internal`, se no 404
- `POST /admin/nlm` — upload del profilo nlm (tar.gz di `profiles/default`)
- `POST /admin/update` — scrive l'intent di aggiornamento (consumato dalla CLI host)
- `GET /admin/update/state` — JSON stato/progress per il polling della card
- `/app`, `POST /app/auth`, `/app/api/*` — Mini App Telegram (vedi [docs/MINIAPP.md](../../docs/MINIAPP.md))
- `GET /scarica/{name}?t=`, `GET|PUT|POST /carica/{t}` e `PUT|POST /carica/{t}/{nome}` (la forma per `curl -T`, che porta il nome del file nel percorso) — link firmati di nb1777 (download di un artefatto, caricamento monouso): pubbliche, il gettone lo verifica nb1777-mcp
- `POST /internal/archive/{description,ruolo}` — solo dalla rete interna, col segreto `archive_desc_secret`
- `* /{secret}/{service}/{path}` — reverse proxy a `<host>:<port>/<path>` (`internal/` risponde sempre 404)

## Build/run locale

In produzione le immagini si **pullano** da ghcr (`compose.yaml` è pull-only).
Per buildare in locale in sviluppo, il tag corto `vps1777/gateway:dev` vive
solo nell'overlay `compose.build.yaml`:

```bash
# dalla RADICE del repo: è lì che sta `secrets/`, coi file creati da setup.sh
docker build -t vps1777/gateway:dev services/gateway
docker run --rm -p 127.0.0.1:8080:8080 \
  -e GATEWAY_PUBLIC_BASE=http://127.0.0.1:8080 \
  -e OAUTH_ALLOWED_EMAILS=tu@example.invalid \
  -e GATEWAY_UPSTREAMS=archive=archive-mcp:8002,nb1777=nb1777-mcp:8003 \
  -e GATEWAY_SECRET_FILE=/run/secrets/gateway_secret.txt \
  -e OAUTH_SIGNING_SECRET_FILE=/run/secrets/oauth_signing_secret.txt \
  -e OAUTH_PWD_HASH_FILE=/run/secrets/admin_password_bcrypt.txt \
  -v "$PWD/secrets:/run/secrets:ro" \
  vps1777/gateway:dev
```

Se un file dei segreti manca il gateway parte lo stesso e nega (fail-closed). Nel log c'è un
avviso per `GATEWAY_SECRET` e uno per `OAUTH_SIGNING_SECRET`; per l'hash della password admin
mancante NON c'è avviso (il login viene solo rifiutato): controlla i nomi prima di cercare un
guasto altrove.
