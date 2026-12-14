# Client API (`/api/v1/client/*`)

The API that NetLoom clients and agents use: the desktop client
([netloom2.0-client](https://github.com/jdolan-exalink/netloom2.0-client)), the reference agent
(`agent/netloom_mesh_agent.py`, see [AGENTS.md](AGENTS.md)) and anything else that manages a
device. It reflects NetLoom **2.1.0**; the source of truth is `backend/app/routers/client.py`
and `backend/app/schemas/client.py`.

## Where it is served

| Listener | Default | Notes |
| --- | --- | --- |
| Client API, HTTPS | `https://<server>:7772/api/v1/client/` | Default endpoint for clients. A separate app (`app/client_app.py`): no dashboard, no admin routes, no OpenAPI docs |
| Client API, HTTP (legacy) | `http://<server>:7771/api/v1/client/` | Off by default (`NETLOOM_CLIENT_API_HTTP_ENABLED=true`), only to migrate 1.x clients |
| Dashboard | 7776 (HTTPS) / 7777 (HTTP) | The same router is also mounted on the dashboard app |
| STUN | UDP 3478 and 3479 | NAT discovery (see [NAT traversal](#nat-traversal-stun-and-relay)) |
| WireGuard relay | TCP 7773 (TLS) | WireGuard over TLS for networks without UDP |

The ports can be changed with `NETLOOM_CLIENT_API_TLS_PORT`, `NETLOOM_CLIENT_API_PORT`,
`NETLOOM_STUN_PORT` and `NETLOOM_RELAY_PORT` (the client API ports also from Settings in the dashboard).

## TLS and certificate pinning

HTTPS is on by default with a self-signed certificate generated in `./certs` on first start.
Its SANs include `NETLOOM_SERVER_ENDPOINT` plus `NETLOOM_TLS_EXTRA_SANS`. Clients should **pin**
the certificate instead of turning verification off:

- SHA-256 fingerprint of the certificate:
  `openssl x509 -in certs/server.crt -noout -fingerprint -sha256`.
  The desktop client stores it per server; the agent takes it in `NETLOOM_CERT_SHA256` and checks
  it right after the TLS handshake, before it sends anything.
- SPKI pin (`sha256//…`) for `curl --pinnedpubkey`, used by the install commands.

Admins get both values, plus the client API URL, from `GET /api/enrollment-keys/install-info`
(dashboard API, admin only): `client_api_url`, `cert_sha256`, `spki_pin`, `platforms`.
The relay on 7773 uses the same certificate.

## Authentication

- Every endpoint except `login`, `refresh`, `enroll`, `settings` and the agent downloads needs
  `Authorization: Bearer <access_token>`. Missing or bad token: `401` with
  `WWW-Authenticate: Bearer`.
- Tokens are JWTs with audience **`netloom-client`**. Dashboard tokens (another audience) are
  not accepted here, and client tokens are not accepted by the dashboard.
- Access tokens last `NETLOOM_ACCESS_TOKEN_EXPIRE_MINUTES` (default 60; `expires_in` is in
  seconds). Refresh tokens last `NETLOOM_REFRESH_TOKEN_EXPIRE_DAYS` (default 7), are stored on
  the server and are single-use: `/refresh` revokes the one it receives and returns a new one.
- The user must be active; a deactivated user gets `401` on the next request.
- Rate limit: `POST /login` and `POST /enroll` allow 10 attempts per IP per minute; after that
  the IP gets `429` for 10 minutes.

### User-Agent

Send `NETLoom/<version> (<os>)`, e.g. `NETLoom/2.1.0 (Windows NT 10.0)`. The server reads it
for two things:

- the **operating system** of the device (`windows`, `mac os`/`darwin`, `android`,
  `iphone`/`ipad`/`ios`, `linux`), stored on the peer;
- the **client version** (`NETLoom/x.y.z`), stored as `peers.client_version` on each
  `POST /status` and shown in the device detail.

### One active session per user (409)

A user has one road-warrior peer. `POST /login` returns **`409 User already has an active
connection`** when that peer sent a heartbeat (`POST /status`) less than **30 seconds** ago.
The event is logged as `login_blocked`. To avoid it:

- call `POST /disconnect` when the user disconnects: it clears the presence timestamp, so the
  next login goes through at once;
- renew with `POST /refresh` instead of logging in again: `/refresh` never applies this check.

### Device approval (`approval_status`)

When the admin turns on **Require device approval** (Settings → Server):

- `POST /login` and `POST /enroll` **must send `public_key`** (a key pair generated on the
  device). Without it: `400`. Clients that only use server-generated keys cannot sign in while
  approval is on.
- The session (access and refresh tokens) is **bound to the key it was opened with**. Only a
  session bound to the device's approved key gets routes and may call `POST /rotate-key`
  (otherwise `403`). Any other session gets `approval_status: "pending"`,
  `interface.allowed_ips: []` and no private key in `GET /config`.
- These wait for an admin to approve them in Devices:
  - the device created on a user's **first login** (or by an enrollment key that is not
    preapproved; keys are preapproved by default);
  - a login with a `public_key` different from the device's current key (another computer).
    The old key keeps working in WireGuard for the computer that has it.
- A new device that is still pending accepts no second computer: a login with another key gets
  `409` until the admin decides. A key already used by another device: `400`, and nothing is
  created.
- `POST /rotate-key` from the approved session never asks. It returns a new `access_token`
  bound to the new key; the session's refresh tokens follow the new key too.

`POST /login`, `POST /enroll`, `POST /refresh`, `GET /config` and `GET /config/version` return
`"approval_status": "approved" | "pending"` for **this session**. Login still succeeds (`200`)
while pending. What to do with `pending`:

- show "Waiting for administrator approval" and do not bring the tunnel up with the new key;
- keep polling `GET /config/version` (or listen for `config_changed` on the events socket);
  after approval it turns `approved` for the session holding the approved key;
- a rejected new device is deleted: the next login from that computer starts a new request.
  A rejected new key is discarded.

## Quick example

```bash
URL=https://vpn.example.com:7772/api/v1/client
UA='NETLoom/2.1.0 (X11; Linux)'
# --pinnedpubkey with the SPKI pin, or verify the SHA-256 fingerprint yourself; -k only in a lab.
TOKEN=$(curl -fsS -k -A "$UA" -H 'Content-Type: application/json' \
  -d '{"username":"jperez","password":"<password>","auth_method":"auto"}' \
  "$URL/login" | jq -r .access_token)
curl -fsS -k -A "$UA" -H "Authorization: Bearer $TOKEN" "$URL/config"
```

## Endpoints

| Method and path | Auth | Purpose |
| --- | --- | --- |
| `POST /login` | none | User and password (local or Active Directory) |
| `POST /sso/start` | none | Start a single sign-on in the browser |
| `POST /sso/poll` | login secret | Collect the SSO session (like `/login`) |
| `POST /refresh` | refresh token | New access + refresh token |
| `POST /enroll` | enrollment key | Join an unattended machine |
| `POST /rotate-key` | bearer | Replace the device's WireGuard public key |
| `GET /config` | bearer | Full WireGuard configuration |
| `GET /config/version` | bearer | Current revision |
| `GET /config/delta` | bearer | Changes since a revision |
| `POST /status` | bearer | Heartbeat, applied revision and device posture |
| `POST /disconnect` | bearer | Mark the device disconnected |
| `GET /settings` | none | Server version, minimum client version, NAT ports |
| `POST /mesh/candidates` | bearer | Report this device's direct endpoints |
| `GET /mesh` | bearer | Devices this one may link to directly |
| `POST /mesh/status` | bearer | Report live direct / relayed links |
| `GET /agent/{platform}` | none | Download the reference agent |
| `GET /agent/install/{platform}` | none | Download the Windows/macOS installer |

All paths are relative to `/api/v1/client`.

### `POST /login`

```json
{
  "username": "jperez",
  "password": "…",
  "auth_method": "auto",
  "os": "windows",
  "device_fingerprint": null,
  "public_key": "base64 WireGuard public key (optional)"
}
```

- `auth_method`: `auto` (default), `local` or `ad`.
  - With Active Directory disabled, only local users are checked.
  - `ad`: only AD; bad AD credentials give `401 Invalid AD credentials`.
  - `auto`: AD first, then the local user if AD rejects the credentials.
- `username` may come as `DOMAIN\user`: the domain part is dropped and the name lowercased.
- AD logins: if "require membership" is on and the user matches no mapped AD group, `401 User not
  member of any mapped AD group`. A new AD user is created on first login, in the organization
  of its group mapping; its NetLoom groups are synced from AD on every login.
- `public_key` (optional, max 64 chars; **required with device approval on**, see
  [Device approval](#device-approval-approval_status)): the device generated its own key pair and sends only
  the public half. The server switches the peer to `key_source = "client"` and forgets the
  private key. Invalid key or a key already used by another device: `400`.
- `os` and `device_fingerprint` are accepted but not used by this endpoint; the OS comes from the
  User-Agent.

On the first login the server creates the user's road-warrior peer (`<user>@local`, or
`<user>@<ad-domain>` for AD users, split tunnel). Later logins reuse it.

Response (`200`), also used by `/refresh` and `/enroll`:

```json
{
  "access_token": "eyJ…",
  "refresh_token": "…",
  "token_type": "bearer",
  "expires_in": 3600,
  "device_id": 12,
  "requires_registration": false
}
```

`device_id` is the **peer id** used by `/status` and the mesh endpoints. `requires_registration`
is always `false` in 2.x. The login also sets an httpOnly cookie `client_access_token`; clients
should use the bearer token.

Errors: `401 Invalid credentials` (also inactive users), `409` (active session, see above),
`400` (bad `public_key`), `429` (rate limit).

### Single sign-on

People sign in with the same OpenID Connect provider as the panel (Google, Entra, Okta…). The
hub brokers it, so nothing new is registered at the provider:

1. `POST /sso/start` with `{"public_key": "<device key>", "os": "windows"}` (both optional,
   `public_key` required when the hub requires device approval, as in `/login`):

   ```json
   {"login_id": "…", "secret": "…", "user_code": "K7P-3QX",
    "browser_url": "https://panel/api/auth/oidc/client/…", "poll_interval": 2, "expires_in": 600}
   ```

2. Show `user_code` prominently and open `browser_url` in the system browser. The person signs
   in at the provider, then types the code on the panel page (it shows the account, the OS, the
   IP that started the login and when, never the code). Without the code, signing in hands
   nothing over: whoever starts a login cannot send someone the link and collect their session.
   Five wrong codes fail the login. **Never put `secret` in a URL.**
3. Every `poll_interval` seconds, `POST /sso/poll` with `{"login_id", "secret"}`:

   | Status | Meaning |
   | --- | --- |
   | 202 `{"status": "pending"}` | Still in the browser: poll again. |
   | 200 | Same body as `POST /login`; keep the tokens as usual. Collected once. |
   | 400 | The session cannot be issued (e.g. the hub now requires device approval and no `public_key` was sent, or the key belongs to another device). Show `detail`; the login is over. |
   | 401 | Refused: no VPN access for that account, the provider refused, or too many wrong codes. Show `detail`. |
   | 404 | Unknown `login_id` or wrong `secret`. |
   | 409 | The user already has an active connection (as `/login`); polling again may succeed later. |
   | 410 | Expired (10 minutes) or already collected: start again. |

`/sso/start` shares the per-IP limit of `/login` (429).

People are matched by the SSO account linked to them or by email when the provider says it is
verified (`email_verified: true`; an account already linked to another SSO identity is not
relinked). Someone unknown whose
email domain an organization owns becomes a VPN user of that organization (default access, no
panel access) unless the admin turned that off. Device approval, one session per user and the
key-bound session work as with `/login`.

The browser must reach the panel address registered at the provider (Settings → Sign-in). SSO
is offered once an admin has saved those settings on a hub of this version.

### `POST /refresh`

```json
{ "refresh_token": "…" }
```

Returns a new `ClientLoginResponse` and revokes the token it received. `device_id` is the user's
active road-warrior peer, or `null` if there is none. Invalid, expired, revoked or
dashboard-audience token, or inactive user: `401 Invalid or expired refresh token`.

### `POST /enroll` (201)

For machines without a person (servers, routers). An admin creates an **enrollment key**
(`nlek_…`) in the dashboard; it can be single-use or reusable, with a use limit, expiry, groups,
tunnel mode, device type and target VPN network.

```json
{
  "key": "nlek_…",
  "hostname": "web-01",
  "os": "linux",
  "public_key": "base64 WireGuard public key (recommended)"
}
```

- `key`: 10–200 chars. `hostname`: 1–63 chars. `os`: optional, otherwise taken from the User-Agent.
- Creates a machine identity and its device and returns a `ClientLoginResponse` (`201`).
  The machine keeps the refresh token and renews with `/refresh`; the key is not needed again
  (a single-use key is spent here).
- Rejected key (invalid, expired, used up, revoked, or its VPN network is not available): `401`
  with the reason in `detail`, logged as `enroll_failed`. Bad `public_key`: `400`.

### `POST /rotate-key`

```json
{ "public_key": "44-char base64 WireGuard public key" }
```

Replaces the public key of the user's active road-warrior peer; the old key stops working at once.
Response: `{"peer_id", "public_key", "key_rotated_at"}`. No active device: `404`. Invalid or
duplicate key: `400`.

### `GET /config`

The full WireGuard configuration of the caller's peer (created on the fly if missing). Records a
download time; downloading is **not** an acknowledgement (see `/status`).

```json
{
  "revision": 42,
  "server": { "public_key": "…", "endpoint": "vpn.example.com", "listen_port": 51820 },
  "interface": {
    "tunnel_address": "100.169.0.12",
    "allowed_ips": ["100.169.0.0/16", "192.168.10.0/24"],
    "dns": "100.169.0.1, netloom.internal"
  },
  "peer": {
    "private_key": null,
    "address": "100.169.0.12",
    "dns": "100.169.0.1, netloom.internal",
    "persistent_keepalive": 25
  },
  "metadata": {
    "peer_id": 12,
    "peer_name": "jperez@local",
    "peer_type": "roadwarrior",
    "exit_node": false,
    "dns_domain": "netloom.internal",
    "generated_at": "2026-12-14T12:00:00+00:00"
  }
}
```

- `server`: the hub interface this peer belongs to. Peers of an extra VPN network (wg1, wg2…)
  get that network's key, endpoint and port ([MULTI-NETWORK.md](MULTI-NETWORK.md)).
- `allowed_ips`: compiled from the access policies when the config is requested.
- `peer.private_key`: `null` when the device keeps its own key (`key_source = "client"`);
  otherwise the server-generated key (legacy).
- `dns` (both places): the peer's own DNS override; else, with internal DNS on, the hub's tunnel
  IP plus the search domain; else the server's DNS setting. It may mix IPs and domains.
- `metadata.exit_node`: this device is the internet gateway (it must forward and masquerade
  full-tunnel traffic). `metadata.dns_domain`: the internal DNS domain, `null` if internal DNS is off.
- `503 Server not configured` before the server has its configuration.

### `GET /config/version`

```json
{ "current_revision": 42, "last_updated_at": "2026-12-14T11:59:00" }
```

Revisions are **per peer**: they go up only when that peer's rendered configuration changes.
`last_updated_at` is `null` if the peer has no revision yet.

### `GET /config/delta?client_revision=N`

`client_revision` defaults to `0`.

```json
{
  "current_revision": 42,
  "client_revision": 40,
  "has_changes": true,
  "changes": [
    {
      "revision": 42,
      "change_type": "config_updated",
      "data": { "allowed_ips": ["100.169.0.0/16"], "enabled": true, "refresh_required": true }
    }
  ]
}
```

If `client_revision >= current_revision`: `has_changes: false` and an empty list. Otherwise every
revision of this peer above `client_revision`, oldest first. Each change carries
`refresh_required: true` in `data`: the client fetches `GET /config` and applies it rather than
patching from the delta.

### `POST /status` (heartbeat)

```json
{
  "peer_id": 12,
  "tunnel_status": "connected",
  "applied_revision": 42,
  "last_handshake": "2026-12-14T12:00:00Z",
  "bytes_sent": 1024,
  "bytes_received": 2048
}
```

- `peer_id` must be one of the caller's peers, else `404 Peer not found`.
- `tunnel_status`: `connected`, `disconnected` or `connecting`.
- Updates presence (`last_seen_at`, used by the 409 rule) and `client_version` from the
  User-Agent.
- `applied_revision` (optional, ≥ 0): the revision the client **applied** (WireGuard AllowedIPs
  and OS routes). Send it only after applying. Rejected with `409` if it is above the peer's
  current revision, is not a revision of this peer, or goes backwards. A client that never sends
  it stays "pending" in the dashboard instead of looking synchronized.
- Each heartbeat writes a `client.status_report` audit entry.

Response: `{"status": "ok", "timestamp": "…"}`. The desktop client sends it every 10 s.

### `POST /disconnect`

No body. Clears the peer's presence timestamp (so the next login is not refused with 409) and
logs a `disconnect` event. Response: `{"status": "ok", "timestamp": "…"}`.

### `GET /settings` (no auth)

```json
{
  "client_retry_enabled": true,
  "stun_port": 3478,
  "relay_port": 7773,
  "relay_peer": true,
  "server_version": "2.1.0",
  "min_client_version": "2.0.0",
  "sso": {"enabled": true, "label": "Google"}
}
```

- `server_version`: `VERSION` in `backend/app/version.py`.
- `min_client_version`: `NETLOOM_MIN_CLIENT_VERSION` if set, else `MIN_CLIENT_VERSION` in
  `backend/app/version.py`. Clients below it should ask the user to update.
- `stun_port`: `null` if STUN is disabled. `relay_port` and `relay_peer`: `null`/`false` unless the
  relay **and** TLS are enabled. `relay_peer: true` means the relay accepts the peer id in its
  hello (see below). Hubs older than 2.1 return only `client_retry_enabled`.
- `sso`: show "Sign in with `label`" when `enabled` (see [Single sign-on](#single-sign-on)).
  Missing on older hubs: no SSO.

### Versions

Server and clients share **MAJOR.MINOR**; the patch number is free in each repo. See
[Versions and compatibility](../README.md#versions-and-compatibility).

## Device posture

People's devices report their security state; the hub compares it with the server's
requirements (Settings → Server → Device security). In **enforce** mode a device that fails, or
never reported, is in **quarantine**: it reaches only the networks marked "remediation" (update
or antivirus servers), on the hub's firewall and in its routes; it gets no mesh links. In
**warn** mode (the default) it is only marked and alerted. Sites, routers and devices an admin
exempts are not evaluated.

Send `posture` in every `POST /status` (heartbeat). Each value may be missing or `null`
("unknown"), which fails a requirement that is on:

```json
"posture": {"os": "windows", "os_version": "10.0.22631", "disk_encrypted": true,
            "antivirus_enabled": true, "antivirus_up_to_date": true, "firewall_enabled": true}
```

| Field | How to read it |
| --- | --- |
| `os` | `windows`, `macos`, `linux`, `android` or `ios` |
| `os_version` | Numbers and dots only: Windows `10.0.<build>`, macOS `14.4`, Android `14`, iOS `17.2`, Linux kernel `6.8.0` |
| `disk_encrypted` | The system disk: BitLocker on (Windows), FileVault (macOS), device encryption (Android/iOS), LUKS on `/` (Linux) |
| `antivirus_enabled`, `antivirus_up_to_date` | Windows Security Center (`root/SecurityCenter2`, `AntiVirusProduct`); `null` where the platform has none to ask |
| `firewall_enabled` | Windows Firewall profile in use, macOS application firewall, an active nftables/ufw ruleset on Linux |

A report older than 24 hours counts as unknown. The report is the device's own word: it guards
against carelessness, not against a modified client.

`GET /config` carries the result, to show the person what to fix:

```json
"posture": {"status": "failing", "quarantined": true,
            "failures": [{"check": "disk_encrypted", "message": "El disco no está cifrado"}]}
```

`status`: `ok`, `failing`, `unknown` or `null` (never evaluated). In quarantine `allowed_ips`
holds only the remediation networks, the device's DNS servers and the VPN subnet, never
`0.0.0.0/0`, so the device keeps its own internet and name resolution to fix itself. Entering or
leaving quarantine always gives the device a new configuration revision; other changes (a new
failure in warn mode) show at the next `GET /config`. With minimum OS versions set, a report
without `os` fails them. An unchanged report is evaluated once; send it with every heartbeat
anyway.

## Mesh

Direct WireGuard links between devices; the server only coordinates and never carries mesh
traffic. Design: [superpowers/specs/2026-12-01-mesh-design.md](superpowers/specs/2026-12-01-mesh-design.md).
When mesh is off in Settings, `GET /mesh` returns `enabled: false` and no peers.

### `POST /mesh/candidates` (204)

```json
{
  "peer_id": 12,
  "listen_port": 51821,
  "local_endpoints": ["192.168.1.20:51821"],
  "firewall": false,
  "nat_type": "unknown"
}
```

- `listen_port`: 1–65535. `local_endpoints`: up to 8 `ip:port` (invalid ones are dropped).
- `firewall`: the agent enforces `inbound` with a local firewall (nftables). Default `false`.
- `nat_type`: from the agent's STUN check: `cone`, `symmetric`, `blocked` or `unknown` (default).
- Candidates expire after 5 minutes: report them periodically.

### `GET /mesh?peer_id=N`

```json
{
  "enabled": true,
  "peers": [
    {
      "peer_id": 15,
      "name": "ana@local",
      "public_key": "…",
      "tunnel_ip": "100.169.0.15",
      "endpoints": ["203.0.113.7:40211", "192.168.1.30:51821"],
      "persistent_keepalive": 5,
      "inbound": { "all": true, "rules": [] }
    }
  ]
}
```

A device is offered only if it is enabled, not revoked, not a site, in the **same organization**
and the **same VPN network**, reported candidates in the last 5 minutes and has at least one
endpoint. The first endpoint is the one the hub sees (its WireGuard endpoint, unless the device is
relayed), then its LAN candidates. Pairs are skipped when either side has `nat_type: blocked` or
both are `symmetric`. With the hub firewall on:

- if both agents report `firewall: true`, the pair is offered when either side may reach the
  other on at least one port, and `inbound` lists what the other device may open on this one
  (`all`, or `rules` of `{protocol, port_start, port_end}`); the receiving agent drops the rest;
- otherwise the pair is offered only if both may reach each other on every port.

So the mesh never opens something the hub keeps closed.

### `POST /mesh/status` (204)

```json
{ "peer_id": 12, "direct": [15], "relayed": [18] }
```

Up to 500 ids per list. Live state only (in memory, expires after 2 minutes); shown on the map and
in the `netloom_mesh_links` metric. "Direct" from either side wins over "relayed".

## NAT traversal: STUN and relay

### STUN (UDP 3478 and 3479)

RFC 5389 Binding requests only (the reply has XOR-MAPPED-ADDRESS), over IPv4 and IPv6 when
available. Ask both ports **from one socket**: the same mapped port twice means the NAT keeps one
mapping per socket (`cone`, direct links can work); two different ports mean `symmetric`. The
reference agent reports `blocked` when the first port does not answer and `unknown` when only the
second one fails or the server runs no STUN. Report the result as `nat_type` in `/mesh/candidates`.
Settings: `NETLOOM_STUN_ENABLED`, `NETLOOM_STUN_PORT` (the second port is always `+1`).

### WireGuard relay over TLS (TCP 7773)

For networks that block UDP. Connect with TLS (same certificate as the API, pin it), then send one
line:

```
NLRELAY1 <access_token> [<peer_id>]\n
```

- `<access_token>`: a valid client API access token (audience `netloom-client`).
- `<peer_id>` (optional): the device's peer id. It must be an enabled, non-revoked device of the
  token's user; the relay then forwards to that device's own WireGuard interface (wg0 or its extra
  VPN network, refused while that network is disabled). Without it, the relay uses the extra
  network's port when all the user's active devices are in the same one, else wg0. Send it only
  when `/settings` says `relay_peer: true`.
- The server answers `OK\n`, or `ERR auth\n` and closes. The hello must arrive within 10 seconds.

After `OK`, each WireGuard datagram travels as a **2-byte big-endian length followed by the
datagram**, in both directions. The relay only ever talks to a local WireGuard port on
`127.0.0.1`, so it is not an open proxy. Settings: `NETLOOM_RELAY_ENABLED`, `NETLOOM_RELAY_PORT`
(needs `NETLOOM_TLS_ENABLED`).

## Agent downloads (no auth)

- `GET /agent/{platform}`, `platform` = `linux`, `windows` or `macos`: the reference agent, one
  Python file for every platform (full on Linux, hub only on Windows/macOS). Served as
  `netloom-agent` (Linux) or `netloom-agent.py`. It holds no secrets.
- `GET /agent/install/{platform}`, `platform` = `windows` (`install-windows.ps1`) or `macos`
  (`install-macos.sh`). The dashboard's enrollment dialog builds the full command with the key
  and the certificate pins.

Unknown platform, or file not bundled with the server: `404`. See [AGENTS.md](AGENTS.md).
