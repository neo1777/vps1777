> English translation of [docs/INGRESS.md](../INGRESS.md). The Italian page is the source.

# Ingress — vps1777

3 ways to expose the gateway on public HTTPS. Pick one.

> **The chosen profile is stored in `.env`: `INGRESS_PROFILE=ingress.<name>`** (`tailscale`,
> `caddy` or `cloudflared`). The installers write it, and it is from there that `vps1777 update` and
> `vps1777 rollback` (and the units that run them) work out which overlay to mount. **If it is missing, the value is
> `ingress.tailscale`.** So an ingress change made by hand only with the `-f` flags of
> `docker compose` lasts until the first update: if you do not also change
> `INGRESS_PROFILE` in `.env`, the update brings you back to Tailscale.

## 1. Tailscale Funnel (recommended)

**When**: you want a free HTTPS URL with an auto-renewed cert, a `*.ts.net` sub-domain, no domain of your own.

> **Tailscale runs ON THE HOST, not in a container.** The installer installs Tailscale
> on the host (systemd service) and runs `up` + `serve` + `funnel` towards the gateway on
> `127.0.0.1:8080`. This avoids the bugs of the sidecar container (containerboot crash,
> fragile netns) and is robust across reboots. The gateway stays in Docker.
>
> **Account prerequisites** (the auth-key alone does not provide them — they are still
> required): **MagicDNS**, **HTTPS Certificates** and the **`funnel` attribute in the ACL**.
> The two MagicDNS/HTTPS toggles are manual (Tailscale exposes no API: it is a human
> consent *by design*).

Common to both modes: in [admin → DNS](https://login.tailscale.com/admin/dns)
enable **MagicDNS** and **HTTPS Certificates** (one time only).

### Mode A — Auth-key (simple, recommended to start)

1. Go to [admin → Machines → Add device → Linux server](https://login.tailscale.com/admin/machines/new-linux) (or [Settings → Keys](https://login.tailscale.com/admin/settings/keys)) and **Generate** an auth-key. If you tag it `tag:vps1777`, make sure the ACL grants funnel to that tag; if you leave it **untagged**, the node is yours (autogroup:member) and the ACL needs `{"target":["autogroup:member"],"attr":["funnel"]}`.
2. Paste the `tskey-auth-...` string into the installer (Ingress → Tailscale → auth-key field).

The installer uses it for `tailscale up` on the host. It **does not write the ACL** in this mode: the `nodeAttr funnel` must already be there (see below).

### Mode B — OAuth client (also automates the ACL)

1. In [admin → OAuth clients](https://login.tailscale.com/admin/settings/oauth) create an **OAuth client** with scope **`policy_file`** (write) + **`auth_keys`**. **⚠ Critical point**: in the `auth_keys` scope, **Tags** section, **assign `tag:vps1777`** (select it). If the client does not own that tag, the key fails with `requested tags [tag:vps1777] are invalid or not permitted`.
2. Paste the **Client ID** and **Client Secret** into the installer.

The installer, from your PC: obtains the token, **writes the `nodeAttr funnel` into the ACL** for `tag:vps1777` (idempotent merge), and generates a **tagged single-use auth-key**. The *Client Secret* never leaves your PC.

### nodeAttr funnel in the ACL (mode A, manual)

In [admin → Access Controls](https://login.tailscale.com/admin/acls), in `nodeAttrs`:
```hujson
"nodeAttrs": [ { "target": ["autogroup:member"], "attr": ["funnel"] } ]
```
(or for `tag:vps1777` if you use a tagged key). Mode B writes it by itself.

### Node hostname

Tailscale assigns `<TS_HOSTNAME>.<tailnet>.ts.net`. The installer works out this URL
by itself (`tailscale status`) and sets `PUBLIC_BASE`.

## 2. Caddy + Let's Encrypt

**When**: you have a domain of your own, you want full control, no Tailscale dependency.

**Basic setup (HTTP-01)**:

1. Point the `A`/`AAAA` DNS records of `<domain>` to the VPS IP
2. Open ports 80 and 443 in ufw/firewall
3. Add to `.env`:
   - `CADDY_DOMAIN=vps.example.invalid`
   - `CADDY_EMAIL=tu@example.invalid`
   - `INGRESS_PROFILE=ingress.caddy` (see the top: without it, the first update goes back to Tailscale)
4. Run: `docker compose -f compose.yaml -f compose.ingress.caddy.yaml --profile ingress.caddy up -d`
   (without the `-f` flags the overlay is not mounted and Caddy does not join the project)

Caddy obtains the cert via ACME HTTP-01 on first start.

**DNS-01 setup (certificate without port 80, or wildcard) — feature `caddy-dns01`**

With HTTP-01 Let's Encrypt calls your port 80. With DNS-01 Caddy proves ownership of the
domain by writing a TXT record in the zone, through the DNS provider's API: port 80 is no
longer needed for the certificate (and a wildcard certificate becomes possible). The supported provider is
**Cloudflare**: the zone's DNS must be hosted there.

It is a declared feature, off by default, and it applies **only with `INGRESS_PROFILE=ingress.caddy`**:
it is not a fourth ingress, it is another way of obtaining the certificate for the same Caddy.

1. Do the basic setup above (DNS records, `CADDY_DOMAIN`, `CADDY_EMAIL`,
   `INGRESS_PROFILE=ingress.caddy`).
2. Create a Cloudflare **API token** (dash.cloudflare.com → My Profile → API Tokens →
   Create Token) with the permissions **Zone · Zone · Read** and **Zone · DNS · Edit**, restricted
   to your domain's zone (*Zone Resources → Include → Specific zone*). The plugin
   requires both permissions (README of `caddy-dns/cloudflare` v0.2.4): `Read` to find the zone,
   `Edit` to write the TXT. You can give it an expiry (*TTL*) from the same page.
3. On the VPS, in the repo folder:
   ```bash
   install -m 600 /dev/null secrets/cf_api_token.txt   # file vuoto, già 600
   nano secrets/cf_api_token.txt                       # incolla il token, una riga
   ```
   The file belongs to the user running the stack (UID 1000, like the other secrets: see
   [SECRETS.md](SECRETS.md)).
4. Add `caddy-dns01` to `VPS1777_FEATURES` in `.env`, keeping the features you already have:
   ```
   VPS1777_FEATURES=backup,autoupdate,caddy-dns01
   ```
5. Apply it right away (as for the other overlays, [OPS.md](OPS.md): no command does it
   for you, and `vps1777 update` when the version is already current does not touch the stack):
   ```bash
   docker compose -f compose.yaml -f compose.ingress.caddy.yaml -f compose.ops.backup.yaml \
     -f compose.ops.caddy-dns01.yaml --profile ingress.caddy --profile ops.backup \
     up -d --force-recreate caddy
   ```
   From then on update and rollback mount the overlay by themselves, reading the line in `.env`.
   The `vps1777-caddy-dns01` image comes out of the release like the others (signed, in the lock):
   you need a version of vps1777 that contains it.

**What it does.** The `compose.ops.caddy-dns01.yaml` overlay redefines the `caddy` service: it uses
the `vps1777-caddy-dns01` image (Caddy 2.11 + Cloudflare plugin, `services/caddy-dns01/`),
mounts `ingress/Caddyfile.dns01` in place of `ingress/Caddyfile` — the same configuration
plus `acme_dns cloudflare {file./run/secrets/cf_api_token}` — and the token as a secret. Caddy
reads it **from the file**: it never goes through an environment variable, which `docker inspect`
would show. Ports, network and certificate volume stay those of the Caddy ingress.

**The proof.**
```bash
docker logs vps1777-caddy 2>&1 | grep -iE 'dns|certificate obtained|error'
```
On first start look for `certificate obtained successfully` for your domain. If the token
is missing or not readable, Caddy **does not start**: in the logs you find `placeholder: failed to read
file` followed by `API token '' appears invalid` — an explicit red, not a Caddy that is up
without a certificate.

**With another ingress the CLI refuses.** If `VPS1777_FEATURES` contains `caddy-dns01` and
`INGRESS_PROFILE` is not `ingress.caddy`, every `vps1777` command that builds the compose
(update, rollback, status…) stops and says why: a line in `.env` declaring a DNS-01
certificate that does not exist is the defect that declared features exist to
prevent. The installers, which work on a stack that is being born, instead **warn** and
proceed without the overlay; and in two other cases they start Caddy in HTTP-01 and say so: if the
token is not yet on the VPS, and in a local build (`compose.build.yaml` does not build
the `caddy-dns01` image).

**To go back to HTTP-01**: remove `caddy-dns01` from `.env` and recreate caddy with the command of the
basic setup plus `--force-recreate caddy`. The certificates already issued stay in the volume and Caddy
renews them with the HTTP-01 challenge (which needs port 80 open).

## 3. Cloudflare Tunnel

**When**: you want free CF anti-DDoS, no open ports on the VPS.

**Setup**:

1. On [one.dash.cloudflare.com → Networks → Tunnels](https://one.dash.cloudflare.com/) → Create Tunnel
2. Configure a **Public Hostname** pointing to `http://gateway:8080`
3. Have ready the **tunnel token** (long, base64) and the public hostname from step 2.
   `./setup.sh`, `deploy.sh` and the graphical installer all ask for both, write the token
   to `secrets/cloudflared_token.txt` with 600 permissions and put
   `PUBLIC_BASE=https://<hostname>` in `.env`. By hand: write the token to that file
   (`chmod 600`) and put `INGRESS_PROFILE=ingress.cloudflared` and `PUBLIC_BASE` in `.env`
   (see the top)
4. Run: `docker compose -f compose.yaml -f compose.ingress.cloudflared.yaml --profile ingress.cloudflared up -d`
   (without the `-f` flags the overlay is not mounted and the tunnel does not join the project)

CF handles HTTPS + DNS automatically.

## Note — client IP behind the proxy (`forwarded_allow_ips`)

Since **v0.28.0** the gateway trusts the `X-Forwarded-For` header **only** from
peers in the private ranges + loopback (uvicorn `forwarded_allow_ips`), never from a public
IP → the client IP cannot be spoofed (rate-limit, lockout and audit
remain reliable). The default is
`127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16`.

For the **in-container** ingresses (Caddy, Cloudflared) the proxy comes from a private
Docker bridge (e.g. `172.x.0.1`): the default **already covers it**, so
normally **you do not need to configure anything**. Only exotic topologies (proxy on
another host, subnet outside the private blocks) require an override via the env
**`GATEWAY_FORWARDED_ALLOW_IPS`** (uvicorn — the gateway requires `>=0.52.3` — also accepts
CIDR notation).

### With Caddy, IPv6 clients

If your domain has an `AAAA` record, IPv6 clients reach Caddy through a Docker process that hides their
address: to the gateway they are all `172.x`, that is, a single source. Everything works, but the lockout after
too many attempts and the access log cannot tell them apart. Two remedies:

- remove the `AAAA` record: clients come in over IPv4 and the address is the real one;
- with **Docker 27 or newer** and IPv6 enabled on the host, set `CADDY_IPV6=true` in `.env` and recreate Caddy
  with the basic setup command: Caddy's network has IPv6 and the address gets through. With IPv6 disabled
  on the host Caddy starts all the same, over IPv4 (tested with Docker 29). With a Docker older than 27 it is not
  tested: if the network is not created and Caddy doesn't start, remove the line and run it again.

## Quick comparison

| Aspect | Tailscale | Caddy | Cloudflared |
|---|---|---|---|
| **Who can reach the service** | **anyone on the Internet** (the profile enables Funnel) | **anyone on the Internet** | **anyone on the Internet** |
| Cost | free (free tier) | free | free |
| Own domain | no (*.ts.net) | yes, required | yes or sub-domain |
| Open ports | none | 80 + 443 (with `caddy-dns01` the certificate does not need 80) | none |
| Auto cert | yes | yes (LE) | yes (CF) |
| Anti-DDoS | no | no | yes |
| Setup minutes | ~5 | ~10 | ~10 |
| Constraints | Tailscale account | ACME account | Cloudflare account |

> ⚠️ **The first row is first on purpose** (issue #63). The others weigh cost and minutes of
> setup; this one says **who reaches the port** — and it is the only one where the three profiles **do not
> differ: all three are public.** [`SECURITY.md`](../../SECURITY.md#security-model)
> already states it in one line (“exposes **only** the gateway to the Internet, port 443 via
> Tailscale Funnel / Caddy / Cloudflared”), but it was not *here*, where the ingress is chosen.
>
> The point is **`tailscale`**, because the name evokes a private network and the profile is not one:
> `setup.sh` offers “1) Tailscale Funnel (consigliato)” **and it is the default**, and `deploy.sh`
> runs `tailscale serve reset` followed by `tailscale funnel --bg --https=443
> http://127.0.0.1:8080`. **Choosing `tailscale` enables Funnel**, and the service goes out on
> `*.ts.net` for anyone. A tailnet-only setup — `serve` without `funnel` — this repo does not
> install: on the VPS the gateway stays on loopback (`GATEWAY_BIND=127.0.0.1`) and the only
> way in is the Funnel.
>
> ⇒ **It is the condition that makes the `README`'s promise possible** (connecting your own
> MCPs to claude.ai, Claude Code and the desktop app): a third-party client only arrives over a public
> ingress. And **reaching is not getting in** — whoever reaches the port finds
> authentication, which is the other half of the question:
> [`SECURITY.md` § Security model](../../SECURITY.md#security-model).
