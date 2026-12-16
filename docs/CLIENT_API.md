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

The hub negotiates the hybrid post-quantum key exchange `X25519MLKEM768` (OpenSSL 3.5) when the
client offers it; apps should prefer it, because the [preshared keys](#post-quantum-preshared-keys)
travel over this channel.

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
| `GET /events` (WebSocket) | bearer or `?token=` | Real-time hints: config, mesh, session (see [Events](#real-time-events-get-events)) |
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
The device's session expired ([Session expiry](#session-expiry)): `401 Device session expired: sign
in again`. `/refresh` never extends that session; only `POST /login` or SSO does.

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

### QR enrollment

The dashboard (Devices → Add → *Phone with the NetLoom app (QR)*) creates a **single-use,
expiring** enrollment key and shows it as a QR code plus a copyable link. The mobile app scans
it, adds the server and calls `POST /enroll` with the key — nothing is typed.

Dashboard API (admin of the organization; roles `admin` and `operator`):
`POST /api/enrollment-keys/qr` with `{"name"?: str, "expires_in_hours": 1–720 (default 24),
"overlay_id"?: int, "group_ids"?: [int], "device_type"?: "laptop" (default) | "server" | "router"}`.
Returns the key (`201`, same fields as `POST /api/enrollment-keys` plus `uri`, `server`,
`fingerprint`, `net`). The key always has `reusable=false`, `max_uses=1` and an expiry; the use is
spent atomically in `/enroll`, so a second scan gets `401 La clave de alta ya se usó`.
`409` if the server has no public endpoint configured or the TLS certificate cannot be read
(no key is created then); `422` for a VPN network of another organization or a disabled one.

**URI format, version 1** (one line, no spaces):

```
netloom://enroll?v=1&server=<host:port>&fp=<sha256>&key=<key>&net=<network>
```

| Param | Always present | Value |
| --- | --- | --- |
| `v` | yes | Format version, `1`. A client must refuse a `v` it does not know. |
| `server` | yes | `host:port` of the client API over **HTTPS** (no scheme). `host` is a DNS name, an IPv4 address or a bracketed IPv6 address (`[2001:db8::1]`); `port` is the client API TLS port (default `7772`, or the one set in Settings). The base URL is `https://<server>/api/v1/client/`. |
| `fp` | yes | SHA-256 of the client API certificate (DER encoding), 64 lowercase hex characters, no colons — the same value as `cert_sha256` in `install-info` and `openssl x509 -in certs/server.crt -noout -fingerprint -sha256` (without colons, lowercased). |
| `key` | yes | The one-time enrollment key, `nlek_` followed by URL-safe base64 (`[A-Za-z0-9_-]`). |
| `net` | yes (may be empty) | Name of the VPN network the device joins, for display only; empty for the default network. The server decides the network from the key, not from this value. |

- Scheme `netloom`, host `enroll`, empty path. Parameters appear in the order above.
- Every value is **percent-encoded** (RFC 3986: only `A–Z a–z 0–9 - . _ ~` stay as they are), so
  `server` looks like `vpn.example.com%3A7772` and an IPv6 server like `%5B2001%3Adb8%3A%3A1%5D%3A7772`;
  `net` is UTF-8 then percent-encoded (`Planta Sur` → `Planta%20Sur`). Parse with a standard
  query parser and percent-decode every value; ignore unknown parameters (future additions).
- Example:
  `netloom://enroll?v=1&server=vpn.example.com%3A7772&fp=3f1c…9a0b&key=nlek_Xy3…&net=Planta%20Sur`

What the client does with it:

1. Validate: `v == 1`, `server` non-empty, `fp` is 64 hex chars, `key` starts with `nlek_`.
2. Connect to `https://<server>` and **pin** the certificate: compare the SHA-256 of the
   certificate the server presents (DER) with `fp` before sending anything; abort on mismatch.
   Store `fp` as that server's pin for later connections.
3. `POST /api/v1/client/enroll` with `{"key": <key>, "hostname": <device name>, "os": "android"|"ios",
   "public_key": <device-generated WireGuard public key>}` and keep the returned refresh token.
4. Forget the key: it is spent and will not work again. An expired key gets `401 La clave de alta venció`.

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
- `session_expired`, `session_expires_at`: see [Session expiry](#session-expiry). Expired: `allowed_ips` is `[]`.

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
  "bytes_received": 2048,
  "capabilities": ["psk"]
}
```

- `peer_id` must be one of the caller's peers, else `404 Peer not found`.
- `capabilities` (optional, up to 16 strings): what the app can do. `psk`: it applies WireGuard
  preshared keys (see [Post-quantum preshared keys](#post-quantum-preshared-keys)). Unknown values
  are ignored.
- `tunnel_status`: `connected`, `disconnected` or `connecting`.
- Updates presence (`last_seen_at`, used by the 409 rule) and `client_version` from the
  User-Agent.
- `applied_revision` (optional, ≥ 0): the revision the client **applied** (WireGuard AllowedIPs
  and OS routes). Send it only after applying. Rejected with `409` if it is above the peer's
  current revision, is not a revision of this peer, or goes backwards. A client that never sends
  it stays "pending" in the dashboard instead of looking synchronized.
- Each heartbeat writes a `client.status_report` audit entry.

Response: `{"status": "ok", "timestamp": "…", "session_expired": false}`. The desktop client sends it
every 10 s. `session_expired: true`: see [Session expiry](#session-expiry).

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
  "events": "/api/v1/client/events",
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
- `events`: path of the [events WebSocket](#real-time-events-get-events). Missing on hubs
  without it: keep polling only.

### Versions

Server and clients share **MAJOR.MINOR**; the patch number is free in each repo. See
[Versions and compatibility](../README.md#versions-and-compatibility).

## Split DNS

`GET /config` carries `dns_routes`: domains this device resolves with other DNS servers
(Gateways → Internal DNS → Per-domain forwarding), already filtered by the device's groups:

```json
"dns_routes": [{"domain": "corp.local", "servers": ["10.10.10.53", "10.10.10.54"]}]
```

When the internal DNS is on and the device uses the hub as DNS (no DNS of its own), the hub
already forwards those domains: nothing to do. An app may also set them natively (Windows NRPT, systemd-resolved per-link
domains) so only those names go to the tunnel. A rule whose servers do not answer gives SERVFAIL;
never fall back to public resolvers for them.

Entries may also come from **domain destinations** of resources the device may reach
([docs/DESTINOS-DOMINIO.md](DESTINOS-DOMINIO.md)), only while the internal DNS is on. Their server
is the one the hub resolved the name with: the servers of the organization's forwarding rule that
covers the name and applies to the device, else the hub's own DNS address (on the device's VPN
network). A wildcard resource `*.example.local` arrives as `example.local`. As for every entry,
`domain` covers that name and everything below it; a domain already covered by a listed entry is
not repeated:

```json
"dns_routes": [{"domain": "corp.local", "servers": ["10.10.10.53"]},
               {"domain": "intranet.example.com", "servers": ["100.64.0.1"]}]
```

The addresses an exact domain resolves to (on the hub) also reach `allowed_ips` as `/32` when they
lie outside the routed networks. Changing `dns_routes` alone does not bump the config revision.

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
| `hostname`, `serial_number` | The computer's name and the firmware serial (Windows `Win32_BIOS.SerialNumber`, macOS `IOPlatformSerialNumber`, Linux `/sys/class/dmi/id/product_serial`). Used to find the device in the [MDM/EDR integrations](MDM-EDR.md); at most 255 and 128 characters |
| `local_networks` | The device's local networks as CIDR (`["192.168.1.0/24", "fd00::/64"]`): the address and prefix of each active interface except the tunnel and loopback. `"192.168.1.23/24"` is kept as `192.168.1.0/24`; invalid entries and the VPN's own subnets are dropped, the rest de-duplicated, sorted and capped at 32. Never makes the heartbeat fail. Missing: unknown (network-range checks on local networks fail) |
| `processes` | `{"<name or path>": true}` (or `false`): whether each process `GET /config` lists in `posture.processes` is running. Report exactly those strings, nothing else; beyond 64 entries, or entries that are not text → boolean, are dropped (never a heartbeat error). Missing: unknown |

A report older than 24 hours counts as unknown. The report is the device's own word: it guards
against carelessness, not against a modified client.

`GET /config` carries the result, to show the person what to fix:

```json
"posture": {"status": "failing", "quarantined": true,
            "failures": [{"check": "disk_encrypted", "message": "El disco no está cifrado"}],
            "processes": ["C:\\Program Files\\EDR\\agent.exe"]}
```

`status`: `ok`, `failing`, `unknown` or `null` (never evaluated). `processes`: what the app must
report in the heartbeat's `posture.processes` (empty: nothing to look for; older servers do not
send it). In quarantine `allowed_ips`
holds only the remediation networks, the device's DNS servers and the VPN subnet, never
`0.0.0.0/0`, so the device keeps its own internet and name resolution to fix itself. Entering or
leaving quarantine always gives the device a new configuration revision; other changes (a new
failure in warn mode) show at the next `GET /config`. With minimum OS versions set, a report
without `os` fails them. An unchanged report is evaluated once; send it with every heartbeat
anyway.

### Posture checks per rule

Besides the global requirements (the baseline, with its quarantine), an admin can create named
**posture checks** (Access → Posture → Per-rule checks; `GET/POST /api/posture-checks`,
`PATCH/DELETE /api/posture-checks/{id}`) with the same fields: minimum OS version per platform,
disk encryption, antivirus, firewall, managed device. An **allow** rule (a group → group or
group → resource rule, or a group → network cell of the access matrix) can require some of them
(`posture_check_ids`); it then applies only to devices that pass **all** of them, on the hub's
firewall, in direct mesh links and in "test an access" (which names the failing check). Other
rules keep applying to the device. Deny rules never carry checks.

The same report is used: a report older than 24 hours or never sent fails every check. Sites,
servers and exempt devices are not evaluated. Per-rule checks apply whatever the global mode is
(warn or enforce). The result of each check is shown in the device's detail
(`posture_checks: [{id, name, status, failures}]`); `GET /config` does not carry it yet.

#### Location, network range and running process

A posture check can also ask for (none of them exist in the global requirements):

- **Location**: allow only, or block, a list of countries (ISO 3166-1 alpha-2, plus `XK` for Kosovo;
  anything else is a 422). The country is the one of the device's **public source IP** as the hub
  sees it, looked up in a country
  database (below). Without a database, with a private or CGNAT address, or with an address the
  database does not know, the country is unknown and the check **fails** (allow or block alike);
  the failure says why.
- **Network range**: two optional CIDR lists, each with its own action. *Public IP*: allow = the
  public source IP must be in a range; block = in none. *Local networks* (`local_networks` in the
  report): allow = some local network must be **inside** a range; block = none may **overlap** a
  range. Unknown (no public IP, or an app that does not send `local_networks`) fails.
- **Running processes**: per desktop platform (Windows, macOS, Linux; at most 16 each) names or
  full paths that must all be running. `GET /config` lists in `posture.processes` what the
  device must look for (the processes the checks of its organization ask on its platform, from
  the report's `os`; every platform while it is not known); the heartbeat answers in
  `posture.processes`. A process missing from the answer is unknown and fails. A check that asks
  nothing for the device's platform passes that part (phones are never asked).

The failures use `check` = `location`, `network_public`, `network_local` and `process`.

**Public source IP.** The hub keeps, per device, the last public address it saw it come from:

- the WireGuard endpoint in `wg show` (read every `NETLOOM_ALERT_INTERVAL` seconds while the
  device is online, only when some check needs it);
- the TCP peer of the WireGuard-over-TLS relay, for relayed devices (WireGuard only sees
  127.0.0.1 there), recorded when the session opens and every 5 minutes while it lasts;
- otherwise the address the heartbeat came from.

Private, CGNAT and loopback addresses and addresses inside the VPN's own subnets (a heartbeat sent
through the tunnel) are ignored. An address the hub saw itself (WireGuard or relay) in the last
15 alert intervals (15 min by default) wins over the heartbeat's, which the device controls; a
heartbeat never switches the IP family (IPv4/IPv6) while the stored address is fresh, so a
dual-stack device does not flip. An address not seen again for 30 minutes (or two of those
windows, if longer) is **stale**: location and public-IP checks fail ("sin dato") until the
device is seen again; the alert loop re-evaluates when it goes stale. When the address changes, or
is seen again after going stale, the device's checks are evaluated again (without a new report)
and permissions re-applied if a rule's check flipped. The device detail shows the address, where
it came from, its country and how long ago it was seen.

Behind a reverse proxy, let uvicorn trust **that proxy only** (`FORWARDED_ALLOW_IPS=<proxy IP>`),
or the heartbeat address is the proxy's (ignored if private). Never set `FORWARDED_ALLOW_IPS="*"`:
anyone could then send `X-Forwarded-For` and choose the address (and the country) the hub
records for a heartbeat. WireGuard and relay addresses do not depend on it.

**Country database.** NetLoom **does not bundle or download** one (license terms). Get a
*country* `.mmdb` and put it at `NETLOOM_GEOIP_DB_PATH` (default: `geoip-country.mmdb` next to
the NetLoom database, `/app/data/geoip-country.mmdb` in Docker):

- **MaxMind GeoLite2-Country**: create a free account at maxmind.com, accept the GeoLite2 EULA and
  download `GeoLite2-Country.mmdb` (or use `geoipupdate` with your license key).
- **DB-IP IP to Country Lite** (CC BY 4.0, attribution required): download the monthly
  `dbip-country-lite-YYYY-MM.mmdb.gz` from db-ip.com and decompress it.

Replace the file with an atomic `mv` (download next to it, then `mv new.mmdb geoip-country.mmdb`) so
no process reads a half-written copy; a copy that cannot be opened is reported and the last good
database stays in use. Every NetLoom process notices a new file within a minute (it is read whole
into memory) and location checks are re-evaluated; update it monthly. Access → Posture shows whether
a database is loaded, its type and build date. API: `GET /api/posture-checks/geoip`.

**When the process list changes.** Creating, editing or deleting a check that changes the
processes an organization asks for sends `config_changed` (with `reason: "posture_processes"`) on
the events socket to its devices, and every heartbeat response carries the current list too:
`{"status": "ok", ..., "posture": {"processes": [...]}}`. The checks of one organization may ask
for at most 64 different processes in all (creating or editing one beyond that is a 422), so the
list always fits in what a heartbeat may report.

**What the apps (netloom2.0-client) implement:** send `local_networks` with every heartbeat
(desktop and mobile); on Windows, macOS and Linux read `posture.processes` from `GET /config`
(or from the last heartbeat response) and answer `processes` for exactly those strings (a string
with a path separator is a full executable path, compared case-insensitively on Windows and macOS; otherwise a process name,
with or without `.exe` on Windows). Apps that do neither keep working: checks that need these
fields fail for them.

## Session expiry

When the admin turns on **Session expiry** (Access → Posture, 1–180 days; off by default), a
person's device loses **all** access that many days after the last interactive sign-in from it
(`POST /login` with password/AD, or SSO through `POST /sso/poll`), until the person signs in
again. `POST /refresh` does **not** extend it. Sites, routers, machines joined with an enrollment
key and devices an admin exempts never expire. An admin can also expire a device now ("Ask for a
new sign-in"). With device approval on, only a sign-in bound to the device's approved key (or the
first one of a new device) renews its session; another computer that knows the password does not.

While expired the device has no routes (`interface.allowed_ips: []`, not even remediation
networks), no DNS (`interface.dns`, `peer.dns`: `null`; `dns_routes: []`, so the system resolver
keeps working and the app can reach the hub to sign in again), the hub drops everything it sends and it gets no mesh links. Expiring and signing in
again each give the device a new configuration revision.

What the app sees:

| Where | What |
| --- | --- |
| `POST /login`, `POST /sso/poll`, `POST /refresh` | `session_expires_at`: ISO 8601 UTC, or `null` when the device does not expire |
| `GET /config` | `session_expired: bool`, `session_expires_at` |
| `GET /config/version` | `session_expired: bool` |
| `POST /status` (heartbeat) | `session_expired: bool` in the response |
| `POST /refresh` | `401 Device session expired: sign in again` |
| Events socket | `session_revoked` with `reason: "session_expired"`, then close `4401` |

What to do with `session_expired: true` (or the `401` above): bring the tunnel down, show "Your
session expired, sign in again" and go to the login screen. A new sign-in gives access back at
once, and the single-session rule (`409`) does not stop it even if the app is still sending
heartbeats. The refresh tokens of this device's session (opened with its device-generated `public_key`)
are revoked when it expires; the person's other devices are not touched; the current access
token keeps working until it expires so the app can read the flag. **An app that does not know
the flag** still ends up on its login screen: its next `/refresh` gets `401`. The expiry is checked
on every app contact and every minute or so on the hub. `session_expires_at` lets the app warn
the person before it happens.

## Post-quantum preshared keys

WireGuard's key exchange (Curve25519) could be broken by a future quantum computer, which would
decrypt traffic recorded today. WireGuard mixes an optional **preshared key** into the handshake;
NetLoom delivers it only over the client API's hybrid post-quantum TLS (`X25519MLKEM768`), so a
recording of the tunnel stays protected. See [POST-QUANTUM.md](POST-QUANTUM.md).

1. Send `"capabilities": ["psk"]` in every heartbeat, but only if the app applies preshared keys
   **and** its TLS offers `X25519MLKEM768`.
2. The first such heartbeat gives the device a key and a new configuration revision (a
   `config_changed` event). From then on `GET /config` carries it in `server.preshared_key`: write
   it as `PresharedKey` of the hub peer. The hub starts using it at once, so the tunnel may pause
   for a few seconds until the app applies the new revision.
3. Direct links: `GET /mesh` carries `preshared_key` for each peer whose app also declared `psk`
   in its latest heartbeat. When a device starts or stops declaring it, every device gets
   `mesh_changed`, so both ends switch together.
4. A device waiting for approval, or a session whose key is not the approved one, gets no key.
   A new device key (rotation, regenerate, approved new computer) drops the key; the next
   heartbeat with `psk` issues a fresh one.

Devices that never declare `psk` (routers, agents, older apps) keep working without a key.

## Real-time events (`GET /events`)

A WebSocket that tells a device **when** to re-read something, so it does not have to wait for
the next poll. Events are hints, not data: after one, call the usual endpoint
(`/config/delta`, `/mesh`, …). **Polling stays the fallback**: keep polling (it can be slower,
e.g. every 60 s, while the socket is up) because an event can be lost (reconnects, a full
queue, a hub failover).

Discover it with `GET /settings` (`"events": "/api/v1/client/events"`), then connect to
`wss://<server>:7772/api/v1/client/events`.

**Authentication**: the same client access token, either as `Authorization: Bearer <token>`
or, for browsers/WebViews that cannot set headers on a WebSocket, as `?token=<token>`. The
query string is redacted from the server logs. Optional `?peer_id=N` limits the stream to one
of your devices (recommended for agents: a user may have several devices).

Close codes:

| Code | Meaning |
| --- | --- |
| `4401` | Missing, invalid or expired token, inactive user, or the session was revoked. Refresh the token (or log in again) before reconnecting |
| `4403` | `peer_id` is not one of your devices |
| `4408` | Replaced: the same user opened more than 8 sockets on this server and this was the oldest. Do not reconnect it automatically |

The server closes with `4401` as soon as the access token expires, even on a busy socket:
reconnect with the refreshed token. Reconnect with a backoff (e.g. 1 s doubling up to 60 s) and poll once
after each reconnect.

Messages (JSON text frames, server to client; whatever the client sends is ignored):

```json
{"type": "hello", "peers": [{"peer_id": 7, "revision": 12}], "ping_interval": 25}
{"type": "config_changed", "peer_id": 7, "revision": 13}
{"type": "mesh_changed", "peer_id": 7}
{"type": "session_revoked", "peer_id": 7, "reason": "device_revoked"}
{"type": "ping", "ts": "2026-12-14T12:00:00+00:00"}
```

| Type | When | What to do |
| --- | --- | --- |
| `hello` | Right after connecting: your devices and their current revision | Compare with your revision; fetch `/config/delta` if behind |
| `config_changed` | The device's `config_revision` went up (routes, permissions, network, enable…) | `GET /config/delta?client_revision=N` |
| `mesh_changed` | Direct-link plan may have changed: a device you may link to reported new candidates, permissions changed, mesh or firewall was switched | `GET /mesh?peer_id=N` |
| `session_revoked` | Device revoked (`device_revoked`), disabled (`device_disabled`), deleted (`device_deleted`) or given to another user (`device_reassigned`), user deactivated (`user_disabled`), the device's session expired (`session_expired`, see [Session expiry](#session-expiry)) or all sessions revoked (`sessions_revoked`, `peer_id: null`: password change or reset) | The server closes with `4401` (a socket watching several devices stays open until all are gone). Stop and re-authenticate |
| `ping` | Every 25 s without other traffic | Nothing; no ping for ~60 s means the link is dead: reconnect |

`POST /disconnect` (the user turned the tunnel off) does not send `session_revoked`: the socket
stays open.

After `sessions_revoked`, access tokens issued before that moment are refused everywhere in the
client API (`401`) and by this socket (`4401`), not only refresh tokens: log in again.

Every message carries the `peer_id` of one of **your** devices; other users' changes never
reach your socket. Events are sent only after the change is committed.

**High availability**: with PostgreSQL every node LISTENs on the `netloom_client_events`
channel and changes made on any node (`pg_notify` in the same transaction) reach the sockets
of every node. With SQLite (one node) delivery is in-process. Design note: a WebSocket was
chosen over Server-Sent Events because every client platform (browsers/WebView, .NET, Python)
has it built in and it shares the client API TLS port; SSE (`text/event-stream`) would carry the
same JSON messages and could be added on the same bus if a client ever needs it.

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
      "inbound": { "all": true, "rules": [] },
      "preshared_key": "…"
    }
  ]
}
```

`preshared_key` is set only when both devices declared `psk`: apply it to that peer
(`wg set <if> peer <key> preshared-key <file>`). It is the same on both ends and changes when
either device's key is rotated.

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
