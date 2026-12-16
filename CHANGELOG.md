# Changelog

NetLoom server. Server and clients share one product version: **MAJOR.MINOR** match and the
patch number is free in each repo; each release carries the same tag in both repos
([client changelog](https://github.com/jdolan-exalink/netloom2.0-client/blob/main/CHANGELOG.md)).
Newest first.

## Unreleased

- **App downloads from the server** (docs/DESCARGAS.md). A public page, `/descargas` (no
  sign-in, mobile-first, Spanish and English), offers the latest NetLoom installer for Android
  (`.apk`), Windows (`*-setup.exe` or `.msi`) and Linux (`.deb`): version, size, date, SHA-256 and
  a big Download button, with the visitor's platform first and the "unknown sources" note on
  Android. Management → Downloads (superadmins) fetches the newest release of the client repo
  from GitHub (pre-releases optional, on by default; one fetch at a time in the background; the
  asset's sha256 `digest` is verified; size cap and free-disk check; atomic replace, the old file
  stays on any error), uploads or deletes a file per platform, and shows the public link with
  copy and QR. The invitation email, the VPN user's invitation done screen and Devices →
  Enrollment keys say "Bajá la app desde <link>" when there is an app. Files live in
  `<data dir>/downloads`, local to each node (HA). New settings: `NETLOOM_CLIENT_RELEASES_REPO`,
  `NETLOOM_GITHUB_TOKEN`, `NETLOOM_DOWNLOADS_DIR`, `NETLOOM_DOWNLOADS_MAX_BYTES` (400 MB),
  `NETLOOM_DOWNLOADS_MIN_FREE_BYTES` (500 MB). New: `GET /api/downloads`,
  `GET /api/downloads/{platform}` (public), `/api/system/downloads` (admin). Audited:
  `downloads.fetch`, `downloads.fetched`, `downloads.upload`, `downloads.delete`. No migration.

- **Posture by location, network range and running process** (like NetBird's geolocation, peer
  network range and process checks). Per-rule posture checks get three optional requirements:
  allow only or block **countries** (from the device's public source IP, looked up in a country
  `.mmdb` the admin provides at `NETLOOM_GEOIP_DB_PATH`, by default `geoip-country.mmdb` next to
  the database; NetLoom bundles and downloads none), **CIDR ranges** for the public source IP
  and for the local networks the app reports (allow: inside a range; block: no overlap), and
  **processes** that must be running, per desktop platform. Unknown (no database, private/CGNAT
  address, an app that does not report the new fields) fails, and the failure says why. The hub
  keeps each device's public IP (WireGuard endpoint while online, otherwise the heartbeat's
  address; for relayed devices the relay's TCP peer) and re-evaluates only when it changes, goes
  stale (not seen for 30 minutes: then location and public-IP checks fail) or the database file
  changes. Access → Posture shows the GeoIP database status and the check form gets Location,
  Network and Processes sections; the device detail shows the public IP, its source, country and
  age. Process list changes reach the apps through `config_changed` and the heartbeat response.
  Client API: optional
  `local_networks` and `processes` in the heartbeat's `posture`, and `posture.processes` in
  `GET /config` (what to look for). Not part of the global requirements. New dependency:
  `maxminddb`. New: `GET /api/posture-checks/geoip`. Migration `6e0c0de00001`.

- **Domain destinations in resources** (like NetBird's domain resources). A resource destination
  can be a domain: an exact name (`intranet.example.com`) or a wildcard (`*.example.local`),
  with the same ports and protocol as an IP. On the leader, a background job resolves exact
  names (A and AAAA) with the hub's upstream resolvers, or with the servers of the organization's
  split DNS rule that covers the name; it honours the TTL within 1 minute–1 hour (5 minutes by
  default), keeps IPv4 seen within max(2×TTL, 10 min) so round-robin/CDN answers do not churn,
  keeps at most 32 addresses, records errors and keeps the last good addresses for up to 24 h.
  Answers never open loopback, link-local (cloud metadata), multicast, reserved or broadcast
  addresses, the hub, its endpoint or the VPN subnets; private addresses only when the
  organization's split DNS answered or a per-domain "trust private IPs from public DNS" option is
  on. Dropped addresses are listed with their reason. Allows by domain cover the addresses the hub
  saw; denies by domain are best-effort. When a domain's IPv4 set changes, permissions are
  re-applied: the hub firewall and the clients' AllowedIPs get `/32` entries (IPv6 addresses are shown but not applied: the hub
  firewall is IPv4 only). Resolution never runs in a request or in the policy compiler. Devices
  with access get the domains in `dns_routes` pointing at the hub's DNS (internal DNS on);
  wildcards are DNS only and open nothing by themselves. The resources editor shows the resolved
  addresses, the last resolution time and error, and a rate-limited "Resolve now"; "test an
  access" accepts a domain and answers from stored data. Up to 500 domains per organization. API:
  `POST/PATCH/DELETE /api/ip-groups/{id}/domains`, `POST /api/ip-groups/{id}/resolve`, `domains` in resources.
  See [docs/DESTINOS-DOMINIO.md](docs/DESTINOS-DOMINIO.md). The Terraform provider does not cover
  them yet. Migration `d0a1e5000001`.

- **Event export (SIEM).** Stream the audit log, and optionally connection events, to HTTPS
  webhooks (JSON array or NDJSON, optional auth header such as `Authorization` or `DD-API-KEY`,
  optional `X-NetLoom-Signature` HMAC-SHA256 signature) and syslog servers (RFC 5424 over UDP, TCP
  or TCP+TLS with an optional custom CA, JSON or CEF payload). Several destinations, each filtered
  by organization and action prefix. Events use a stable, documented format (`version: 1`) and
  are queued in an outbox in the same transaction as the audit entry; the HA leader delivers them
  in batches with per-event results and exponential-backoff retries (12 attempts, about 5 h), a
  per-destination breaker and a time budget per pass, caps each queue at 100,000 pending events
  (oldest dropped and counted) and prunes delivered ones after 7 days. Delivery is at least once:
  deduplicate on `id`. Webhooks must be https, redirects and proxy variables are ignored, the
  timeout is 10 s, connections go to the checked IP (no DNS rebinding) and loopback, link-local
  and cloud metadata addresses are refused; secrets are encrypted and never returned, and the URL
  is shown masked. Manage → Integrations → "Event export
  (SIEM)" (`/system/siem`, superadmins) lists destinations with their state, queue and last error,
  with test, pause and delete. API: `/api/system/event-export/destinations` (with `/test` and
  `/status`). See [docs/SIEM.md](docs/SIEM.md). Migration `51e400000001`.

- **Per-device metrics.** Each device's detail gets a **Traffic** card: upload and download
  over the last hour, 24 hours, 7 days or 30 days, the periods it was connected, totals and the
  last connection. The active node samples the hub's WireGuard counters every
  `NETLOOM_PEER_METRICS_INTERVAL` seconds (60 by default) and stores the bytes since the previous
  sample and whether the device had a recent handshake; only samples with something in them are
  written, in one batch per round. Counter resets (WireGuard or the container restarted, a new
  key) count 0 and start over. Raw samples are kept 48 hours and hourly rollups 30 days. API:
  `GET /api/peers/{id}/metrics?range=1h|24h|7d|30d` (buckets and totals) and `rx_24h`/`tx_24h`
  in `GET /api/peers`. `/metrics` already had per-device counters, so it does not change. See
  the README, "Per-device traffic history". Migration `3e7c1c5a0001`.

- **Posture checks per rule.** Named, reusable posture checks (same requirements as the global
  ones: minimum OS, disk encryption, antivirus, firewall, managed device) that allow rules can
  require: a group → group or group → resource rule, or a group → network cell of the access
  matrix, then applies only to devices that pass every one of its checks (hub firewall, routes
  and mesh links). Sites, servers and exempt devices are not evaluated; a stale or missing
  report fails. The global requirements and their quarantine work as before. Access → Posture
  lists the checks with the rules that use them and the devices that fail them; the rules
  editor and the access matrix get a "Required posture" picker; the device detail shows each
  check's result and "test an access" names the check that failed. API:
  `/api/posture-checks` (deleting a check in use is 409 unless `?force=true`) and
  `posture_check_ids` on policies, group → network access and `/api/access/changes`. The
  Terraform provider does not cover them yet. Migration `9057e0c40001`.

- **Email invitations.** Manage → People → "Invite by email": an admin picks the email, role
  (administrator, operator, read-only or VPN user), groups, expiry (1–30 days, 7 by default) and
  the email's language. The person opens `/invite/<token>` and either chooses a username and
  password or signs in with SSO (the provider's email must be the invited one); the account lands
  in the inviting organization with that role and groups. Dashboard roles are signed in right away
  (required MFA still applies). Pending invitations can be resent (new link and expiry) or revoked;
  the token is stored hashed, so the link is shown only when created or resent. Public endpoints
  have their own per-IP rate limit, and invite tokens are redacted from the logs. **Optional SMTP**
  and an optional public panel URL for the links in Settings → Server, with a test email: when set,
  invitations are emailed; send errors are shown and never block the invitation. See
  [docs/INVITACIONES.md](docs/INVITACIONES.md). Migration `1a71e0000001`.

- **Device session expiry** (like NetBird's login expiration). Off by default; Access → Posture
  turns it on with a period of 1–180 days. A person's device loses all access (no routes, not even
  remediation networks; the hub drops its traffic; no mesh links) that many days after the last
  sign-in from it (password/AD or SSO), until the person signs in again; refreshing tokens does
  not extend it. Sites, routers, machines joined with an enrollment key and exempt devices never
  expire. Device detail shows when the session ends, a per-device exemption and "Ask for a new
  sign-in" (both audited); the device list gets a "Session expired" filter. Client API:
  `session_expired`/`session_expires_at` in `/config`, `/config/version`, the heartbeat and the
  login responses, `401` from `/refresh` once expired and `session_revoked` with
  `reason: "session_expired"` on the events socket; apps that do not know the flag still land on
  their login screen. See [docs/CLIENT_API.md](docs/CLIENT_API.md#session-expiry). New:
  `GET/PUT /api/system/session-expiry`, `PUT /api/peers/{id}/session-expiry-exempt`,
  `POST /api/peers/{id}/require-login`. Migration `5e55100e0001`.

- **Dashboard navigation by task (NetLoom 3, phase 1).** The rail is now Map, Devices, Access,
  Networks, Manage and Settings (6 entries instead of 7):
  - **Devices → Enrollment keys**: a page of its own with uses, groups, VPN network, expiry and
    state of every key (the list used to live only inside the "Add device" dialog).
  - **Adding a device waits for it**: after a key is created, the panel checks every 3 s until a
    device uses it and shows its name, IP and a link (or that it waits for approval). It stops
    when closed and after 15 minutes.
  - **Access → Posture** (moved from Settings → Server) and **Networks → DNS** (moved from
    Gateways). The old pages link to the new place.
  - **Manage → Integrations**: SSO, SCIM, Active Directory, MDM/EDR, API and netloomctl,
    Terraform and Prometheus in one place, each with its state and a link to where it is set up.
  No backend changes.

- **Terraform provider** (`terraform/`): networks, groups, group → network access, firewall
  policies, people in groups and enrollment keys as code, with import and data sources to look
  up networks, groups and people by name. It authenticates with an API token. Acceptance tests
  run in CI against a real server. See [docs/TERRAFORM.md](docs/TERRAFORM.md). New in the API:
  `PUT /api/v1/users/{id}/groups/{group_id}` adds one group and keeps the others.
- **MDM/EDR integration**: a new posture requirement, "Managed device". A device passes if
  Microsoft Intune, CrowdStrike Falcon or SentinelOne (synced every 15 minutes), or any tool
  posting to the new webhook `POST /api/v1/device-compliance`, says it is compliant. Devices are
  matched by the serial number and hostname that apps now send in their posture report. The
  device detail shows each integration's verdict. A failing integration opens an alert after an
  hour; verdicts are trusted for 3 days (pulled) or 7 (webhook). With no enabled integration the
  requirement is not applied. See [docs/MDM-EDR.md](docs/MDM-EDR.md).
  Migration `c0d1e2f3a4b5`.

- Client heartbeats are audited only on changes (status other than connected, a newly applied revision, or the first report after 5 minutes of silence) instead of on every report (~8,600 rows per device a day).
- `/api/v1/client/config` metadata also carries `vpn_domain` (same value as `dns_domain`).

### Added
- **Post-quantum protection**: devices whose app declares `"capabilities": ["psk"]` in the
  heartbeat get a WireGuard preshared key. It is delivered only over the client API's HTTPS,
  which negotiates hybrid `X25519MLKEM768`, and used on the hub tunnel
  (`server.preshared_key` in `/config`) and on direct links between two such devices
  (`preshared_key` in `/mesh`, derived per pair). The device detail shows it. Routers and older
  apps are untouched. See [docs/POST-QUANTUM.md](docs/POST-QUANTUM.md). Migration `b9c0d1e2f3a4`.
- Flow logs: the hub records every connection a VPN device opens (protocol, destination and
  port, start/end, bytes each way) from conntrack events, on the leader only. Off by default.
  A superadmin turns them on and sets the retention (1–90 days) in System → Server. They show
  up in Activity → Flows, with filters and CSV export, scoped by organization.
  See [docs/FLOW-LOGS.md](docs/FLOW-LOGS.md).
- **SCIM 2.0 provisioning** (Settings → SSO → SCIM provisioning, `docs/SCIM.md`): Entra ID,
  Okta, JumpCloud, OneLogin and Authentik create, update and deprovision people and groups at
  `/api/scim/v2` with an `nls_` token per organization. `active=false` or DELETE disables the
  person, revokes sessions and switches devices off; only people SCIM disabled are re-enabled.
  Pushed groups are linked to NetLoom groups (automatically by name). Local, AD and superadmin
  accounts are never touched. Migration `7c8d9e0f1a23`.
- **Directory sync with Active Directory** (Settings → Active Directory → Directory sync): every
  N minutes (15–1440, default 60) the leader reads the members (nested too) of the mapped AD
  groups and creates the missing people with their groups, updates groups, and disables people
  who are disabled in AD or left every mapped group (with "require membership"): sessions revoked
  and devices off, like "Disable" in Users. Only people it disabled are re-enabled; local
  accounts, superadmins and `admin` are never touched. Brake: if AD returns nobody or more than
  half of the AD people would be disabled, nothing is applied and a `directory_sync_failed` alert
  opens. "Sync now" in the panel; API `GET/PUT /api/system/directory-sync`,
  `POST /api/system/directory-sync/run`. Migration `e61f0a1b2c3d`.
- **Split DNS** (Gateways → Internal DNS → Per-domain forwarding): the hub's internal DNS sends
  questions for a domain and its subdomains (`corp.local`) to other servers (1–3 IPs), for the
  devices of some groups (own or owner's groups) or the whole organization; the longest domain
  wins, and if those servers fail the answer is SERVFAIL (the rule's names are not sent to the
  public resolvers). Per organization and VPN network: the Default organization on wg0, each
  organization on its own VPN network; organization admins can only point at their own networks. `GET /api/v1/client/config` carries `dns_routes`
  for apps that want native split DNS ([docs/CLIENT_API.md](docs/CLIENT_API.md#split-dns)).
  Migration `6b7c8d9e0f12`.
- **Route failover between sites**: a network (Networks → its detail → Gateway) can have a
  **backup site**. When the primary site has no WireGuard handshake for 3 minutes and the backup
  does, the hub moves the network to the backup (hub AllowedIPs, routes, firewall and the apps'
  configs follow); it comes back once the primary is stable for 5 minutes, or at once if the
  backup drops. Both sites must reach the same LAN with the same addresses. Audited
  (`network.failover` / `network.failback`) with a `route_failover` alert while on the backup;
  the leader evaluates it every `alert_interval`. The backup must be a site of the same
  organization and VPN network, and only applies while the gateway is a site; deleting either
  site hands the network to the other instead of deleting it. Migration `5a6b7c8d9e01`.
- **Device posture** (Settings → Server → Device security): apps report OS version, disk
  encryption, antivirus and system firewall in the heartbeat; the hub checks them against the
  requirements (minimum OS per platform, encrypted disk, antivirus on and up to date, firewall
  on). "Warn only" (default) marks the device in Devices and opens a `device_posture` alert;
  "Enforce" quarantines it: only networks marked "Remediation" on the hub firewall (also with
  the firewall switch off), only those routes in the app (never the default route) and no mesh
  links. Devices can be exempted; reports older than 24 h count as unknown. Client API: `posture`
  in `POST /status` and `GET /config` ([docs/CLIENT_API.md](docs/CLIENT_API.md#device-posture)).
  Self-reported: it guards against carelessness, not a modified client. Migration `f71a2b3c4d5e`.
- **SSO in the apps**: "Sign in with SSO" opens the browser on the panel, which sends the person
  to the same OpenID Connect provider (and registered redirect URI) as the panel; the person
  then types the code the app shows, and the app collects its session with a one-time secret. Matches by linked SSO account or verified email;
  unknown people of an organization's email domain become VPN users with the default access
  (Settings → Sign-in, on by default). Device approval and one session per user still apply.
  Client API: `POST /sso/start`, `POST /sso/poll`, `sso` in `/settings`
  ([docs/CLIENT_API.md](docs/CLIENT_API.md#single-sign-on)). Admins save the SSO settings once
  so the hub learns the panel address. Migration `e61f2a3b4c5d`.
- **Device approval** (Settings → Server → "Require device approval", off by default): a new
  device, or a login from another computer with a new key, waits until an admin approves it in
  Devices (filter "To approve", Approve/Reject, alert `device_pending` with webhook). The old key
  keeps working meanwhile; key rotation never asks; enrollment keys are preapproved unless
  unchecked. With approval on, clients must send their own `public_key` and the session is
  bound to it: only the approved key's session gets routes or rotates the key. Client API:
  `approval_status` in login, enroll, refresh, `/config` and `/config/version`; `rotate-key`
  returns a new `access_token` ([docs/CLIENT_API.md](docs/CLIENT_API.md#device-approval-approval_status)).
  Migration `d51e2f3a4b5c`.
- **Real-time events for clients**: WebSocket `GET /api/v1/client/events` (bearer token or
  `?token=`, redacted from the logs) with `config_changed`, `mesh_changed`, `session_revoked`
  and a `ping` every 25 s, scoped to the caller's devices. Fan-out in-process and, with
  PostgreSQL, across nodes with `LISTEN/NOTIFY`. `GET /settings` advertises it in `events`;
  polling stays the fallback. See [docs/CLIENT_API.md](docs/CLIENT_API.md#real-time-events-get-events).
  At most 8 sockets per user and server (a new one closes the oldest with `4408`).
- Revoking a user's sessions (password change or reset) now also refuses client access tokens
  issued before it, not only refresh tokens (`users.sessions_revoked_at`, migration `c41d2e3f4a5b`).
- **QR enrollment** for the mobile app: Devices → Add → *Phone with the NetLoom app (QR)* creates a
  single-use enrollment key that expires (24 h by default, configurable) and shows it as a QR code
  drawn in the browser plus a copyable `netloom://enroll?v=1&server=…&fp=…&key=…&net=…` link.
  New `POST /api/enrollment-keys/qr` (organization admins and operators); the URI format is in
  [docs/CLIENT_API.md](docs/CLIENT_API.md#qr-enrollment). `install-info` now also honours the
  client API HTTPS port set in Settings.
- One product version: `GET /api/v1/client/settings` returns `server_version` and
  `min_client_version` (default `2.0.0` in `backend/app/version.py`, override with
  `NETLOOM_MIN_CLIENT_VERSION`); clients below the minimum ask the user to update (#41).
- Each heartbeat (`POST /api/v1/client/status`) stores the client version from the User-Agent
  (`NETLoom/x.y.z (...)`) in `peers.client_version`, shown in the device detail (#41).
- Docs: [docs/CLIENT_API.md](docs/CLIENT_API.md) (client API reference, replaces the outdated root
  `CLIENT_API.md`), this changelog,
  updated [docs/ROADMAP.md](docs/ROADMAP.md).

## 2.1.0 (2026-12-14)

Multiple networks, organizations, NAT traversal and high availability. Real-world test
checklist: [docs/PROBAR-2.1.md](docs/PROBAR-2.1.md).

### Added
- **Access rules by port and protocol** (TCP/UDP/ICMP, ports and ranges) and per-user device
  lifecycle (#12).
- **Enrollment keys** (`nlek_…`, single-use or reusable, with expiry, groups and target network)
  and the "Add server" flow for machines without a person: `POST /api/v1/client/enroll` (#22).
- **Device-generated WireGuard keys**: clients send only the public key (`public_key` in login
  and enroll) and rotate it with `POST /api/v1/client/rotate-key` (#23).
- `POST /api/v1/client/refresh`: clients renew their session without logging in again (#16).
- **Local firewall in the agent** for mesh links (`inbound` rules) and one Firewall section (#24).
- **NAT traversal**: STUN on UDP 3478/3479, mesh pairing by NAT type, WireGuard-over-TLS relay
  on TCP 7773 (#27).
- **Internal DNS** (`<device>.<domain>`) and **internet exit through a peer**; Gateways & DNS
  page (#28).
- **Observability**: Prometheus `/metrics`, in-app alerts with webhook, setup checklist, diffs in
  the audit log (#29).
- **Personal API tokens** and the `netloomctl` CLI ([docs/CLI.md](docs/CLI.md)) (#30).
- **Dashboard roles** (admin, operator, read-only), **TOTP** two-step verification and **OpenID
  Connect** sign-in (#31).
- **Windows and macOS agents** (hub only) with installers ([docs/AGENTS.md](docs/AGENTS.md)) (#32).
- **PostgreSQL**, leader election and active/passive HA groundwork
  ([docs/POSTGRES-HA.md](docs/POSTGRES-HA.md)) (#33).
- **Multiple VPN networks** (overlays wg1, wg2…) ([docs/MULTI-NETWORK.md](docs/MULTI-NETWORK.md)) (#34),
  with their own internal DNS, relay and alerts (#37).
- **Organizations (multitenant)** with superadmins ([docs/MULTITENANT.md](docs/MULTITENANT.md)) (#35);
  org-aware AD/SSO logins, enrollment into overlays, moving users and devices between
  organizations (#36).
- **Automatic daily backups** with verification and rotation, `scripts/verify_backup.py`,
  non-superuser PostgreSQL migration and an HA smoke test ([docs/BACKUPS.md](docs/BACKUPS.md)) (#38).
- CI on every PR: pytest (SQLite and PostgreSQL), tsc, vitest, build; Docker image on GHCR (#19).

### Changed
- UI: loading and error states, confirmations, toasts, AA contrast and one button style (#20);
  1.x pages, wizards and onboarding translated (es/en) (#21); Settings split into five routed
  sub-pages (#25); per-device URL (`/peers/:id`) and connection panel, Ctrl/⌘ K palette, bulk
  actions, paging and phone cards (#26).

### Security
- Dashboard API is admin-only (#13).
- `PostUp`/`PostDown` only from the host environment, never from the API; no line breaks in
  config text (#14).
- AD accounts can no longer sign in with an empty password (#15).
- Tokens scoped per API (audience `netloom-client` for the client API), Secure cookies, rate limit
  on the client login, no default secret key (#17).
- Derived key for the stored AD password (#18).

### Fixed
- `POST /api/v1/client/disconnect` clears the presence timestamp, so reconnecting right away is
  no longer refused with 409; the reference agent pins the certificate before sending
  credentials (#16).
- Consistent backups and validated restores (#18).
- Backups are self-contained snapshots: no `-wal`/`-shm` files are left next to them (#40).

### New ports
- UDP 3478 and 3479 (STUN), TCP 7773 (relay), UDP 51821+ (one per extra VPN network).

## 2.0.0 (2026-12-01)

First NetLoom 2 release, built on wg-lan 1.1.1 and published as `2.0.0-preview`. License:
AGPL-3.0-only.

### Added
- **Client API over HTTPS on 7772** with an auto-generated self-signed certificate (SANs include
  the server endpoint); clients pin its fingerprint. Plain HTTP 7771 only as an opt-in for 1.x
  clients (#1).
- **New UI**: Tailwind 4, Dracula (default) and Light themes, a 7-section rail, Spanish and English (#2, #3, #9).
- **Devices** list with filters and a detail view with three states (connected / tunnel /
  configuration) (#9).
- **Automatic map** from `/api/topology`, with group highlighting and mesh links (#9).
- **Access matrix** group × network with draft, plain-language review, atomic apply and
  "test an access" (#9).
- **Mesh (MVP)**: direct WireGuard links between devices with fallback through the hub,
  coordinated by the server (`/api/v1/client/mesh*`), Linux reference agent in `agent/` (#9).
- Per-peer configuration revisions with confirmation (`applied_revision` in `/status`).
- **Router sync**: tunnel deployment over SSH to MikroTik and OPNsense, missing/extra route
  detection, manual or automatic sync ([docs/SINCRONIZACION-ROUTERS.md](docs/SINCRONIZACION-ROUTERS.md)) (#10).

### Fixed
- Migrations run on a fresh install; missing AD column; connection stats without a 500 error.
