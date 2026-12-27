---
avversario: A2
versione: 0.98.55
commit: 741bf34
superfici: [esposizione, segreti.runtime, dati.personali, llm.contenuto-non-fidato, aggiorna.se.stesso, distribuisce, container, host, ci, repo.pubblico, auth.propria, crittografia.propria, http.in, linguaggio.query, llm, mcp.server, processi, registro.rilievi, sql]
scritto_da: "la sessione Claude che scrive il codice di vps1777"
riletto_da: "la sessione Claude che cura lo standard 1777, diversa da quella che scrive il codice"
riletto_il: 2026-12-20
riletto_impronta: 7f86a0a8633a4839
---

# The vps1777 threat model

> English translation of [docs/THREAT-MODEL.md](../THREAT-MODEL.md). The Italian page is the
> source; the header fields keep their Italian names because programs read them.

This document says **who** vps1777 defends against, **what** it defends and **what it does not**.
It is short on purpose: the defences one by one, with their evidence, are in
[SECURITY.md](../../SECURITY.md), and the findings with their history are in the register
[`security/findings.yml`](../../security/findings.yml), which CI keeps aligned with the code. This
page is the frame you need to read them.

The header above is read by programs: `avversario` (adversary) is one of the four values of the
scale below, `versione` and `commit` say which code it was written against, `superfici` (surfaces)
lists the parts of the product the model covers (the same as in the declaration
[`applicabilita.yml`](../../applicabilita.yml)), `riletto_da` and `riletto_il` (reviewed by, on)
who reviewed it, someone other than the author, and when. If the code changes one of these, the document
must be reread.

## What we defend

- **The owner's conversation archive** (claude.ai, Claude Code, Telegram, voice notes): the most
  personal data the product holds. It lives in the `archive-data` volume, on the VPS.
- **Access to the notebooks**: the Google session nb1777 uses to talk to NotebookLM. Whoever takes
  it talks to NotebookLM as the owner.
- **The installation's secrets**: the gateway secret (it is part of the connectors' address), the
  key that signs the OAuth tokens, the admin panel password, the bot token.
- **The machine**: whoever gets into the gateway must not reach the host, nor the secrets the
  gateway does not mount. The other services it reaches by construction, because it is the one that
  routes (`H25`, `H117`).
- **The update channel**: the machine installs new versions on its own, so what it installs must be
  what was released here.

## Who we defend against

The scale has four values. **A0**: no adversary, only chance and mistakes, including those of the
person using the software. **A1**: the curious or the opportunist, who tries whatever is left open.
**A2**: the motivated criminal, or an insider, who picks this target and invests time in it.
**A3**: the targeted adversary with the resources of a state.

vps1777 declares **A2**. The gateway is on the Internet, speaks OAuth with external clients, holds a
personal archive, and the code is public: anyone who wants to read it looking for a weak spot can.
We do not declare A3: against an adversary with the resources of a state a product alone is not
enough (the operational side matters: who hosts the machine, how it is accessed, what is kept), and
writing it down would only promise too much.

## Where one gets in

In order of exposure:

1. **The gateway**, the only service reachable from the Internet (port 443 through the tunnel or
   proxy chosen at install time). In front, the secret in the address; behind it, OAuth 2.1 with
   PKCE for connectors, and the owner's panel with password, CSRF and lockout.
2. **The consent page.** Client registration is open (claude.ai registers one for every
   connector), so the owner's consent decides who gets in, with which service and which permission
   (read, questions, write).
3. **The notebooks' signed links**, `/scarica/<name>` and `/carica/<token>`: reachable from the
   Internet without OAuth, with a token instead of a login. They are defended by the token itself
   (signed with a key the gateway does not know, or random and single-use), the expiry (30 and 15
   minutes), a per-address brake and an audit line for every use. Whoever has the link, while it is
   valid, has that file or that upload: treat it as an attachment, not a page.
4. **The Telegram Mini App**, which does not go through OAuth: it verifies Telegram's signature and
   accepts only the owner.
5. **The first-run panel**, on the machine's loopback unless the installer explicitly chooses
   otherwise, as described in [SECURITY.md](../../SECURITY.md) ("Security model").
6. **The update channel**: signed releases, verified before installing, with a signed channel that
   expires so that an old release cannot pass for the latest.
7. **What comes in without passing through the gateway**: the dependencies and images downloaded
   when building or installing, and the content that archive and notebooks hand to an agent (see
   below, "What we do NOT protect").

## The main defences

The detail is in [SECURITY.md](../../SECURITY.md); here is the shape.

- **A single exposed service.** The others each sit on an internal network of their own, shared
  only with the gateway and with no published ports; nb1777 and the bot also have an outbound
  network of their own, through which one goes out but nobody comes in.
- **A contained gateway.** It sees neither the Docker socket nor the host filesystem (except the
  folder of requests to the CLI, which revalidates them), and only the secrets it needs.
- **One connector, one service, one permission.** Chosen by the owner on the consent page, checked
  again on every call and on every chunk of a streaming response; a limited connector only gets
  through closed lists of methods and tools. Revocation applies from the next request.
- **Unprivileged containers**: non-root user, no capabilities, read-only filesystem, with
  declared exceptions, in the overlays and listed in [ARCHITECTURE.md](ARCHITECTURE.md),
  "Baseline": the backup container, Caddy (root with one or two capabilities, if that ingress is
  chosen) and Portainer (Docker socket, optional profile on the loopback).
- **Secrets out of the logs**: a filter removes them from the gateway logs, and the audit log
  receives the shape of what arrives, not the text.
- **Verified updates**: release signatures, and an update that rolls back on its own if the new
  version does not start.
- **Backups encrypted with the public key only**: the private key is not needed on the machine and
  the product does not put it there; it is generated and kept on the installer's computer.

## The surfaces, one by one

The header lists nineteen. The first ten are the picture of the whole product, and the sections
above and below deal with them; these nine belong to single components, as
[`applicabilita.yml`](../../applicabilita.yml) declares them. For each: where it is, what defends
it, what stays outside. Written on 20/12/2026 on the code of main, with the facts taken from the
code and not from the documents. They look at the services; where the declaration also names the
repo's tools, the installer or the plugins, the entry says so: those parts have not yet been
looked at with this model (below, "Not yet analysed").

- **Our own authentication** (`auth.propria`, gateway). The gateway implements OAuth 2.1: PKCE
  with S256 only, a return address identical to the registered one, a single-use code valid for
  5 minutes, access tokens of 15 minutes, 30-day renewals that change at every use (reusing an
  old one revokes the whole chain). The panel: password stored with bcrypt, a CSRF token in every
  form, a per-address lock (per /64 network with IPv6), an 8-hour session that ends if the password
  changes. The Mini App: Telegram's signature, valid for 12 hours. **Stays outside:** a stolen
  access token is valid until it expires, unless the whole connector is revoked (there is no
  revocation of a single token); the panel lock lives in memory, and a restart resets it.
- **Our own cryptography** (`crittografia.propria`, gateway and nb1777). We do not invent
  primitives: HMAC-SHA256 and SHA-256 from the standard library, JWT with PyJWT and a single
  algorithm (HS256, a key of at least 32 bytes), bcrypt for the password, age for the backups.
  Ours is the composition: the confirmation tokens for deletions and the signed links of nb1777
  (HMAC truncated to 128 bits, with a key born with the process, so a restart invalidates them)
  and the constant-time comparisons, on bytes (`H116`). Also declared for the repo's tools and
  the installer. **Stays outside:** encryption of data at
  rest, which does not exist, and post-quantum cryptography (below, "What we do NOT protect").
- **Incoming HTTP** (`http.in`, gateway, archive, nb1777, OCR). Only the gateway is published.
  The others listen on the containers' internal network and **do not check who calls them**:
  they trust the network. The gateway's proxy never forwards an `/internal/*` path; the gateway
  forwards three of them to nb1777 for the bot, each with its own fixed destination. Since 0.98.54 each internal service sits on a network of its own,
  shared only with the gateway (the OCR also with `ingest`): a compromised container no longer
  reaches the other services. **Stays outside, and it is entry `H117` of the register
  (partial):** the boundary is only the network. An overlay or a plugin that put a service back
  on another one's network would reopen the gap, and only the network test would catch it. The
  second defence chosen is a secret per destination, which the called service checks and which
  the update creates if missing. Also declared for the installer and for the screenshots tool,
  only on 127.0.0.1 (below, "Not yet analysed").
- **Query language** (`linguaggio.query`, archive). Search passes an agent's query to SQLite's
  full-text engine (FTS5), including its complete syntax, always as a bound parameter: it never
  becomes SQL. At most 2,000 characters and 200 results, archives opened read-only; searches
  across several archives have a time limit (40 seconds, 30 for the hybrid one). Plain search,
  `search`, has no limit of its own: it is below, "Not yet analysed".
- **Language models** (`llm`, archive and nb1777). The archive does not call models: it computes
  locally the vectors of the search by meaning. nb1777 sends questions to NotebookLM, that is to
  Google. **Stays outside:** what is asked to the notebooks and the answers pass through Google,
  and the text that comes back is untrusted content (below).
- **MCP servers** (`mcp.server`, archive and nb1777). What passes is decided by the gateway:
  three levels (read, questions, write), each a closed list of tools; a tool the gateway does not
  know counts as a write; of the protocol methods only those that read pass. Also declared for the
  repo's tools and the plugins. **Stays outside:**
  at the write level everything passes, including deletions in the notebooks (which ask for a
  confirmation token, but a deceived agent can ask for it and use it).
- **Processes** (`processi`, nb1777 and OCR). nb1777 launches NotebookLM's command line, the OCR
  launches tesseract: always with a list of arguments and never through a shell, with the values
  chosen by the caller after `--`, and with a maximum time (at most 15 minutes for nb1777, 2 for
  the OCR). The gateway launches no processes; the declaration names it because one of its tests
  launches one. Also declared for the repo's tools and the installer. **Stays
  outside:** the defects of the two programs
  launched, which are not ours.
- **Findings registry** (`registro.rilievi`). Every defect found has an entry in
  [`security/findings.yml`](../../security/findings.yml), with severity, evidence in the code and
  proof; CI fails if the evidence of a closed entry disappears or if a number in the documents
  does not match. **Stays outside:** the registry proves that the fix is still there, not that it
  is right; and it counts only what we found.
- **SQL** (`sql`, gateway and archive). Values are always bound parameters. The table and column
  names composed in the code come from lists written in the code; the name of an archive chosen
  by the caller is looked up in the list of archives, it does not become a path. Also declared for
  the repo's tools. **Stays outside:** nothing we know of; the next re-reading of the code puts it to the test again.

## What we do NOT protect

This is the section to read before installing. Each item has its detail in
[SECURITY.md](../../SECURITY.md), in the sections named.

- **Whoever controls the machine.** Root on the VPS, or the provider hosting it, reads everything:
  the disk and the archive volume are not encrypted at rest, and the secrets are in clear on disk,
  protected by permissions ("Dati a riposo").
- **An A3 adversary.** See above.
- **The content the services hand to an agent.** Archive and notebooks return text written by others
  (conversations, sources, pages): if that text contains instructions aimed at a model, vps1777
  neither recognises nor removes them. Defending against that is the job of the client using the
  connector and of whoever picks the permission: a read-only connector limits what a deceived agent
  can do through the gateway, not what it reads.
- **Transit, with the Cloudflare ingress.** With that ingress TLS ends at Cloudflare's edge, which
  sees the gateway's traffic in clear; it is an accepted risk, stated at install time ("Flussi di
  dati verso terzi").
- **Third-party services.** What goes to Google (NotebookLM), Telegram and Cloudflare follows their
  rules; a compromised claude.ai or Google account is outside our perimeter ("Out of scope").
- **Upstream vulnerabilities** in base images, libraries and Tailscale: they are followed through
  updates, not fixed here ("Out of scope").
- **Installer choices** that reopen what the product closes: ports opened by hand, the panel exposed
  on all interfaces, the firewall and the SSH configuration, which the installers do not touch
  ("Security model", "Out of scope").
- **Future cryptography.** Backups use an encryption a quantum computer could open, and the channel
  signatures are not post-quantum: these are declared choices. The one on
  backups has a review date; the signatures will change once there is a post-quantum one to use
  ("Limiti crittografici dichiarati").
- **What the register still lists as open or partial**: the items not closed, each with its reason
  ("Residui noti").

### In plain words, for people who use vps1777

- Whoever has access to your VPS, or the provider renting it to you, can read your archive. Pick a
  provider you trust, and if you need it, encrypt the disk from the provider's panel.
- What you read through the connectors can contain text written to deceive an AI. vps1777 does not
  filter it: give connectors the lowest permission that is enough for you.
- If you choose the Cloudflare ingress, Cloudflare sees in clear what the gateway answers.
- Questions to the notebooks go to Google, and notifications go through Telegram.
- vps1777 does not configure your machine's firewall or SSH: those stay with you.
- Keep the backup private key safe; it lives on your computer, not on the VPS: without it a backup
  cannot be opened, not even by you.

### Not yet analysed

The parts below are not out by choice: they have not yet been looked at with this model. Until they
are, we promise nothing about them.

- **The graphical installer**, which runs on the installer's computer and briefly holds the VPS
  credentials.
- **The Telegram bot as a way in for content**: the messages it receives go into the archive, and
  from there they can reach an agent.
- **Images and dependencies at build time**: they are pinned by digest and watched, but the model
  does not yet say whom we trust and why.
- **The archive's plain search without a time limit** (`search`): measured at 3.6 seconds at
  most, but a query built to be slow has not been measured. Whoever already has a connector could
  slow the service down; the cure in view is the same limit as the searches across archives.
- **The repo's tools and the plugins** (the CLI on the machine, the backup and installation
  scripts, the screenshots tool, the MCP plugins): the declaration says they have cryptography, processes, SQL or an MCP
  server, but "The surfaces, one by one" looks only at the services.

## How it stays true

- Every security defect found goes into the register with its severity, the evidence in the code
  and, once closed, the proof; CI fails if a number stated in the documents does not match.
- This document is reread when the adversary, a surface in the header or an item of "What we do NOT
  protect" changes; the header says which code it was written against.
