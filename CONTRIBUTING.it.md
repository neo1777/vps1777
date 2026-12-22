# Contributing to vps1777

Grazie per voler contribuire. Spiegazione veloce di come lavoriamo.

## Tipi di contributo

- **Bug fix**: apri una issue prima per discutere il fix. Per fix banali (typo, log), una PR diretta va bene.
- **Nuova feature**: prima discuti l'idea in una issue. Non vogliamo PR grandi inaspettate.
- **Plugin** (MCP o bot): non vanno nel core. Pubblica nel tuo repo e linkalo in [docs/PLUGINS.md](docs/PLUGINS.md) → "plugin community".
- **Documentazione**: sempre benvenuta, anche piccole correzioni.

## Setup dev

```bash
git clone https://github.com/neo1777/vps1777.git   # o il tuo fork, se contribuisci
cd vps1777
DEV_BUILD=1 ./setup.sh     # configura .env locale + secrets; a «Procedo ora?» rispondi NO
                           # (con «sì» avvia lo stack e installa unit, timer, auto-update e
                           # hardening sul TUO PC: vedi docs/PRIMI-15-MINUTI.md)
docker compose -f compose.yaml -f compose.build.yaml -f compose.dev.yaml up --watch
```

Compose Watch ricarica i container su modifica `services/*/app/*.py` (gateway, archive-mcp, nb1777-mcp, nb1777-bot; `ocr` no).
L'overlay `compose.build.yaml` serve perché `compose.yaml` è pull-only
(immagini da GHCR): il build locale esiste solo in dev/CI.

## Stile codice

- Python: `ruff` (versione pinnata nella CI, oggi `ruff==0.15.22`; `ruff check services/ tools/ security/ installer/ plugins/`). I tipi: `python3 tools/tipi.py` (mypy, pinnato dentro lo strumento) contro il censimento `tools/tipi.json`: nessun errore di tipo in un file nuovo, nessun file censito che ne abbia di più. È una semina fino al 30/04/2027 (QUA-03); quando correggi errori in un file, abbassa il suo numero nel censimento
- Complessità: nessuna funzione nuova oltre 10 (regola C901) e nessuna di quelle già censite che cresce: `python3 tools/complessita.py --ruff "uvx ruff@0.15.22"` (senza `--ruff` usa il `ruff` che trova nel PATH). Il censimento è a zero dal 30/11/2026 (la semina di QUA-04 scade formalmente il 31/01/2027), quindi ogni funzione oltre 10 è rossa subito, salvo una deroga scritta e riletta. Il censimento è `tools/complessita.json`; una riga si toglie spezzando la funzione, oppure diventa una deroga col motivo scritto e riletto da chi non ha scritto il codice
- Bash: `shellcheck` (pulito, soglia al minimo come in CI)
- Yaml: 2 spazi indent, no `version:` in compose (deprecato)
- Commit message: un prefisso che dice **cosa** tocca, poi la frase in italiano. Quelli
  in uso: `fix:`, `feat:`, `docs:`, `ci:`, `build:` (i bump di Dependabot), `test:`,
  `chore:`, `refactor:` (cambia la forma del codice e non il comportamento, come gli
  spezzamenti di QUA-04: le prove restano le stesse e restano verdi), `release:` (la PR che
  apre una versione: `release: X.Y.Z`), oppure l'area
  toccata (`installer:`, `gateway:`, `indexer:`…); uno scope fra parentesi è benvenuto
  (`docs(architettura):`), e un `!` dopo il prefisso segnala un cambio incompatibile
  (`feat(bot)!:`)

## Test e controlli in locale

### Prima di aprire una PR: `tools/check.sh`

```bash
bash tools/check.sh              # lint, guardiani, test e scanner: ciò che fanno i job lint e contract della CI e scanner.yml
bash tools/check.sh lint         # ruff, complessità, tipi e shellcheck, agli stessi pin della CI
bash tools/check.sh guardiani    # i controlli della CI che non sono test
bash tools/check.sh test         # le suite, una alla volta, e i test bash
bash tools/check.sh scanner      # Dockerfile, dipendenze dei lock, segreti nella storia (tools/scanner.sh)
```

Chiude con un riepilogo di cosa è verde e cosa è rosso, in circa sei minuti. Esce 0 se è
tutto verde, 1 se qualcosa è rosso, 2 se manca uno strumento (docker, uv, uvx): in quel
caso lo dice, e non è un verde. Non installa niente e non riscrive file tracciati. Non
copre il job `build` né la ratifica dei salti di lock, che vive nel corpo della PR.
La fonte di verità restano i workflow (`ci.yml`, `verify-features.yml`, `scanner.yml`): se la CI aggiunge un controllo e
`check.sh` no, `tools/tests/test_check_sh_segue_la_ci.py` va in rosso. E
`tools/tests/test_i_guardiani_mordono.py` prova che i guardiani senza un'autoprova propria
(anti-leak, registro dei rilievi, ledger delle feature, pre-commit, traduzioni) vanno
ancora in rosso su un guasto costruito, per la ragione giusta.

### I comandi uno per uno

Le suite girano **una alla volta**, come in CI:

La CI fissa le versioni di `pytest` e `pyyaml` (le stesse di `tools/check.sh`: si leggono lì); i comandi qui sotto prendono quella che `uvx` risolve, e per un giro veloce in locale va bene.

```bash
uvx --with bcrypt --with cryptography --with pyyaml pytest tools/tests/   # CLI, installer, presìdi del repo
uvx pytest services/archive-mcp/tests/                         # archive-mcp (stdlib)
uvx pytest services/gateway/tests/                             # gateway (stdlib)
uv run --locked --directory services/gateway --with pytest pytest tests_runtime/   # gateway gamba-2 XFF, uvicorn del lock
uvx pytest services/nb1777-bot/tests/                          # nb1777-bot (stdlib)
uv run --locked --directory services/nb1777-bot --with pytest pytest tests/test_comandi.py tests/test_notifiche_due_code.py   # bot, deps del lock
(cd services/nb1777-mcp && uv sync && uv run pytest tests/)    # nb1777-mcp, col nlm pinnato
bash tools/esegui-test-bash.sh                                 # i test .sh di tools/tests/
```

⚠️ **Non mettere `tools/tests/` e `services/archive-mcp/tests/` nella stessa invocazione
di pytest**: tutte e due importano un package che si chiama `app` (quello del gateway e
quello di archive-mcp), e la seconda trova il primo — misurato: `ModuleNotFoundError: No
module named 'app.miniapp_core'`. Alcuni test di archive-mcp e del gateway saltano senza
le dipendenze del lock: la CI li rilancia dopo `uv sync --frozen` (vedi
`.github/workflows/ci.yml`).

I controlli che la CI rifarà (`tools/check.sh` li esegue tutti):

- `python3 tools/gate-locale.py` — esegue gli step di `ci.yml` **leggendoli dal workflow**,
  non riscritti a mano (`--elenco` dice cosa farebbe, `--job lint` ne esegue uno). Salta e
  nomina gli step `uses:` e quelli con `${{ … }}`; vuole `pyyaml`
  (`uv run --with pyyaml python3 tools/gate-locale.py`), e qualche step tocca l'ambiente
  (quello di ruff fa `uv tool install`). Di questo la CI e `check.sh` lanciano solo
  `--autoprova`: il gate intero rieseguirebbe la CI dentro se stessa
- `python3 security/check_no_leaks.py` (niente segreti),
  `uv run --with pyyaml security/check_findings.py` (il registro di sicurezza regge sulle
  sue evidenze; con `--se-rilascio origin/main` ferma la PR che cambia `VERSION` se una voce
  alta o critica è aperta), `uv run --with-requirements .github/requirements-verify-features.txt
  python3 tools/verify-features.py` (il ledger delle feature; tutti e due vogliono PyYAML,
  e la CI lo porta così), `python3 tools/doc-riferimenti.py` (i file che i doc nominano
  esistono), `python3 tools/fatti-nei-doc.py` (i numeri che i doc ripetono — tool MCP,
  immagini, container, rilievi — sono quelli che il codice conta: se cambi uno di quei
  numeri nel codice, aggiorna le pagine che il presidio ti nomina),
  `python3 security/confronta-installer.py` (i tre installer concordano),
  `python3 tools/nomi-nei-doc.py` e `python3 tools/coordinate-nei-doc.py` (i nomi e le
  coordinate citati nei doc esistono), `python3 tools/marcatori-di-conflitto.py` (nessun
  marcatore di conflitto, nessun `.rej` o `.orig`), `python3 tools/changelog-rilasciato.py`
  (le sezioni già rilasciate del `CHANGELOG.md` non cambiano: una voce nuova sta sotto
  «Non rilasciato»; dopo aver portato `main` nel tuo ramo riguardala, perché git può
  lasciarla sotto la versione appena uscita senza segnalare un conflitto. Una correzione
  voluta a una sezione rilasciata si dichiara nel corpo della PR con una riga
  `CHANGELOG-rilasciato: <perché>`)
- se hai toccato un documento che ha una traduzione (`README.it.md`, `CONTRIBUTING.it.md`,
  le pagine con una copia in `docs/en/`): aggiorna **anche la traduzione**, poi
  `python3 tools/aggiorna-traduzioni.py` — mai il contrario: l'hash senza la traduzione è
  un timbro

**Gli hook git sono versionati** in `tools/hooks/`. Si installano con
`bash tools/hooks/installa.sh`, che li copia in `.git/hooks/` (il posto che vedono tutti i
worktree del repo); `bash tools/hooks/installa.sh --stato` dice se la copia installata è
identica a quella versionata. Il `pre-commit` avvisa se non stai committando sul ramo
principale (non blocca), passa `shellcheck` sui `.sh` e `ruff` sui `.py` che stai
committando (blocca se trovano problemi), ferma i marcatori di conflitto rimasti nelle righe in indice, e passa il gate anti-leak: su un clone qualunque è
`security/check_no_leaks.py`, lo stesso della CI, e ferma il commit se trova materiale
credenziale. Via d'uscita consapevole: `--no-verify`.

## Cosa non entra mai nel repo

Questo repo è **pubblico**. Quello che ci finisce è pubblico da subito, e toglierlo
dopo non lo disfa: resta nella storia di git, nel diff della PR e in ogni clone già
fatto. L'unico momento utile per fermarlo è **prima del commit**.

Non committare mai:

- **Export di sessione** — i `.txt` prodotti da `/export` di una chat di lavoro
  (`AAAA-MM-GG-HHMMSS-<slug>.txt`). Sono il caso insidioso: hanno un nome innocuo e
  non sembrano segreti, ma dentro c'è tutto il detto-e-fatto della sessione —
  credenziali incollate, indirizzi, path locali, roba personale. Il `.gitignore` li
  copre; se ti servono, tienili **fuori** dal repo.
- **Segreti veri**: `.env`, contenuto di `secrets/`, auth-key Tailscale, token del
  bot, chiavi `age` o PEM, cookie di sessione.
- **Dati**: database, backup, dump, archivi. Sono roba dell'installazione, non del
  progetto.

Nella doc i segnaposto si scrivono **riconoscibili** (`tskey-auth-...`,
`<il-tuo-token>`): mai un valore reale "tanto è di prova".

La rete di sicurezza è `security/check_no_leaks.py`, che gira in CI a ogni PR e fa
fallire la build. È una rete, non un permesso di distrazione: in locale ferma un
`git add -f` solo se hai installato gli hook (il `pre-commit` la passa su ciò che è
nell'indice, vedi sopra), e per un file **già** pushato arriva tardi. Vale anche per te la regola
che vale per il codice — **se un segreto è passato, non basta toglierlo: va
ruotato.** La storia di git non dimentica.

## Sigle e nomi nei commenti, nei test e nel CHANGELOG

vps1777 è sviluppato anche con sessioni di Claude Code. Ogni sessione ha una sigla, cioè
le prime otto cifre esadecimali del suo identificativo (per esempio `b82df434`), oppure un
nome (Soglia, Sagoma, Madre e altri). Quando compaiono in un commento, in un test, in un
documento o nel CHANGELOG dicono quale sessione ha trovato un difetto, scritto una cura o
riletto un cambiamento: servono a ritrovare la storia di una decisione. Non sono persone
né account GitHub, e non c'è niente da contattare. Una sigla nuova si scrive senza `@`
davanti, perché su GitHub `@nome` notifica l'utente che ha quel nome.

## Pull Request

1. Forka, branch da `main`
2. Lavora su un ramo col prefisso del tipo di modifica: `feat/<nome-corto>`,
   `fix/<nome-corto>`, `docs/<nome-corto>`
3. Apri PR con descrizione: cosa, perché, come testato
4. Aspetta review — di norma 48h
5. Squash merge

`main` è protetto: si entra **solo da PR**, con i controlli obbligatori della CI verdi —
per tutti, owner compreso.

## Rilascio (per chi mantiene)

1. La versione sta nel file `VERSION`. La si alza con una PR su `main` che porta anche la
   sezione `## [X.Y.Z]` di `CHANGELOG.md` (titolo e commit `release: X.Y.Z`; fino alla
   0.62.2 era `changelog: sezione X.Y.Z …`).
2. Il tag `vX.Y.Z` sul commit di `main` fa partire `.github/workflows/release.yml`, che
   prima controlla: `VERSION` uguale al tag, la sezione nel CHANGELOG (solo per le
   stable), la CI **verde** sul commit taggato. Poi builda le immagini (solo amd64), le
   firma con cosign keyless, le pubblica su GHCR e crea la release con il bundle runtime
   firmato che `vps1777 update` scarica.
3. **Tag e release sono immutabili**: i tag `v*` per un ruleset, gli asset delle release
   per l'impostazione *immutable releases*. Un errore non si ripara ritaggando: si esce
   con una versione nuova. Una release sbagliata si **ritira** segnandola *prerelease* su
   GitHub, entro le 48 ore di quarantena dell'auto-update
   ([docs/UPDATE.md](docs/UPDATE.md)).

## Codice di Condotta

Vedi [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md). Niente tolleranza per molestie.

## License

I contributi sono accettati sotto licenza MIT (vedi LICENSE).
