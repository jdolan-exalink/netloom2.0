# NetLoom

Open-source WireGuard control plane with a web dashboard. Manage peers, branch networks, Linux routes, and group-based access policies from a web dashboard.

**Stack:** FastAPI · React · SQLite or PostgreSQL · Docker Compose

**Version:** 2.1.0 ([CHANGELOG.md](CHANGELOG.md)) · **Desktop client:** [netloom2.0-client](https://github.com/jdolan-exalink/netloom2.0-client) · **Client API:** [docs/CLIENT_API.md](docs/CLIENT_API.md) · **Roadmap:** [docs/ROADMAP.md](docs/ROADMAP.md)

---

## Features

- **Guided peer onboarding** — RoadWarrior (mobile/laptop) and Branch Office (site-to-site) wizards
- **Network/Group access model** — define destinations, assign peers and users to groups, and set access policies
- **Policy compiler** — compiles server-side access rules with deny-first precedence
- **Live config sync** — `wg syncconf` keeps WireGuard running while applying changes
- **QR codes** — scan from mobile to import peer config
- **Auto-init** — server keypair and VPN subnet provisioned automatically on first run
- **HTTPS support** — self-signed TLS certificates with auto-generation, configurable via API and environment variables
- **Client sync API** — `/api/v1/client/*` endpoints for managed peer configuration and delta sync ([docs/CLIENT_API.md](docs/CLIENT_API.md))
- **Port/protocol access rules** — allow whole networks or only some TCP/UDP/ICMP ports and ranges
- **Domain destinations** — resources by name (`intranet.example.com`, `*.example.local`), resolved by the hub ([docs/DESTINOS-DOMINIO.md](docs/DESTINOS-DOMINIO.md))
- **Enrollment keys** — join servers and other unattended machines without a user (`nlek_…`, single-use or reusable)
- **Device-generated keys** — clients and agents can keep their WireGuard private key; only the public key reaches the server, with key rotation
- **Router sync** — deploy and sync tunnels over SSH on MikroTik and OPNsense ([docs/SINCRONIZACION-ROUTERS.md](docs/SINCRONIZACION-ROUTERS.md))
- **Connection logging** — track peer connection events and status
- **Firewall management** — enable/disable iptables-based firewall with policy enforcement
- **User management** — multi-user support with role-based access control
- **Audit logging** — track all configuration changes and user actions
- **System metrics** — monitor CPU, RAM, and WireGuard interface status
- **Database backup/export** — create and download database backups; automatic daily, verified backups with rotation ([docs/BACKUPS.md](docs/BACKUPS.md))
- **NAT traversal** — STUN, peer-to-peer mesh by NAT type and WireGuard-over-TLS relay for networks without UDP
- **Internal DNS and internet gateway** — `<device>.<domain>` names and full-tunnel exit through a site
- **Multiple VPN networks** — extra isolated WireGuard interfaces (wg1, wg2…) ([docs/MULTI-NETWORK.md](docs/MULTI-NETWORK.md))
- **Organizations (multitenant)** — per-organization users, devices, networks and policies, with superadmins ([docs/MULTITENANT.md](docs/MULTITENANT.md))
- **Dashboard roles, MFA and SSO** — admin / operator / read-only, TOTP two-step verification, OpenID Connect
- **Email invitations** — invite people with a role and groups; they pick a password or use SSO ([docs/INVITACIONES.md](docs/INVITACIONES.md))
- **App downloads** — public `/descargas` page with the Android, Windows and Linux installers, fetched from GitHub releases or uploaded ([docs/DESCARGAS.md](docs/DESCARGAS.md))
- **API tokens and CLI** — `netloomctl` ([docs/CLI.md](docs/CLI.md))
- **Desktop agents** — Linux, Windows and macOS ([docs/AGENTS.md](docs/AGENTS.md))
- **PostgreSQL and active/passive HA** — ([docs/POSTGRES-HA.md](docs/POSTGRES-HA.md))
- **Prometheus metrics and alerts** — `/metrics`, in-app alerts and webhook
- **Event export (SIEM)** — audit log to HTTPS webhooks or syslog (JSON/CEF), with retries ([docs/SIEM.md](docs/SIEM.md))

---

## Quick Start (Docker)

```bash
# 1. Copy and edit the environment file
cp .env.example .env
# Set NETLOOM_SECRET_KEY, NETLOOM_ADMIN_PASSWORD, NETLOOM_SERVER_ENDPOINT

# 2. Start
docker compose up -d

# 3. Open the dashboard
# HTTP:  http://<your-server-ip>:7777
# HTTPS: https://<your-server-ip>:7776
# Login: admin / admin123  (you will be forced to change the password)
```

**Required ports:**
| Port | Protocol | Purpose |
|------|----------|---------|
| 51820 | UDP | WireGuard VPN |
| 7777 | TCP | Web dashboard (HTTP) |
| 7776 | TCP | Web dashboard (HTTPS) |
| 7772 | TCP | Client sync API (HTTPS, self-signed by default) |
| 7771 | TCP | Legacy client API (HTTP) — **disabled by default**, only for migrating 1.x clients |
| 3478, 3479 | UDP | STUN (NAT discovery for agents) |
| 7773 | TCP | WireGuard-over-TLS relay (for networks that block UDP) |
| 51821+ | UDP | One per extra VPN network (wg1, wg2…), only if you create them |

Internal DNS (UDP 53) only listens on the hub's tunnel addresses, never on public interfaces.

---

## Client API

Managed peers connect to a **dedicated API port**, separate from the admin dashboard:

| Protocol | Port | Base URL |
|----------|------|----------|
| HTTPS | 7772 | `https://<server>:7772/api/v1/client/` |
| HTTP (legacy, off by default) | 7771 | `http://<server>:7771/api/v1/client/` |

**Key endpoints** (full reference with request/response fields: [docs/CLIENT_API.md](docs/CLIENT_API.md)):
- `POST /api/v1/client/login` — Authenticate (local or Active Directory) and receive JWT tokens
- `POST /api/v1/client/refresh` — Renew the session without logging in again
- `POST /api/v1/client/enroll` — Join a machine with an enrollment key
- `GET /api/v1/client/config` — Get full WireGuard configuration
- `GET /api/v1/client/config/delta` — Get incremental config changes
- `POST /api/v1/client/status` — Heartbeat and applied revision
- `GET /api/v1/client/settings` — Server version, minimum client version, STUN/relay ports
- `/api/v1/client/mesh*` — Direct links between devices

The client API has no web UI, no docs endpoints, and no admin routes — it's a clean API surface for managed peers only.

Since NetLoom 2.0 the client API is served **only over HTTPS on 7772** by default. A self-signed certificate is auto-generated in `./certs` on first start; its SANs include `NETLOOM_SERVER_ENDPOINT` (plus `NETLOOM_TLS_EXTRA_SANS`), so clients can validate the hostname/IP. Clients should **pin the certificate fingerprint** (`openssl x509 -in certs/server.crt -noout -fingerprint -sha256`) rather than disable verification. Set `NETLOOM_CLIENT_API_HTTP_ENABLED=true` only temporarily to keep 1.x clients on HTTP 7771 while they migrate.

> Existing installs: a certificate already present in `./certs` is reused. Delete `certs/server.crt` and `certs/server.key` to regenerate it with the new SANs.

### Versions and compatibility

Server and clients share one product version: **MAJOR.MINOR** match (a 2.1.x client goes with a 2.1.x server) and the patch number is free in each repo. The desktop and Android clients live in [netloom2.0-client](https://github.com/jdolan-exalink/netloom2.0-client); each release carries the same tag in both repos.

| Server | Clients | Notes |
| --- | --- | --- |
| 2.1.x | 2.0.x, 2.1.x | 2.0 clients work; STUN, TCP relay and enrollment keys need 2.1 |
| 2.0.x | 2.0.x | HTTPS 7772, AD login, revisions, DNS, mesh |
| 1.x | 1.x | Legacy HTTP 7771 |

`GET /api/v1/client/settings` returns `server_version` and `min_client_version` (default in `backend/app/version.py`, override with `NETLOOM_MIN_CLIENT_VERSION`); clients below the minimum ask the user to update. Each heartbeat records the client version from its User-Agent (`NETLoom/x.y.z (...)`), shown in the device detail.

---

## Configuration

Key environment variables (see `.env` for the full list):

### Core Settings

| Variable | Default | Description |
|---|---|---|
| `NETLOOM_SECRET_KEY` | _(none)_ | JWT signing secret. **Required**: the server refuses to start with the example value or fewer than 32 characters (`openssl rand -hex 32`) |
| `NETLOOM_ADMIN_PASSWORD` | `admin123` | Initial admin password (first run only) |
| `NETLOOM_SERVER_ENDPOINT` | `vpn.example.com` | Public hostname/IP peers connect to |
| `NETLOOM_SERVER_PORT` | `51820` | WireGuard listen port |
| `NETLOOM_SUBNET` | `100.169.0.0/16` | VPN subnet (server takes first host IP) |
| `NETLOOM_HTTP_PORT` | `7777` | Dashboard HTTP port |
| `NETLOOM_CLIENT_API_TLS_PORT` | `7772` | Client sync API port (HTTPS) |
| `NETLOOM_MIN_CLIENT_VERSION` | `2.0.0` | Clients below this version are asked to update |
| `NETLOOM_CLIENT_API_HTTP_ENABLED` | `false` | Also serve the legacy HTTP client API |
| `NETLOOM_CLIENT_API_PORT` | `7771` | Legacy client API port (HTTP), if enabled |
| `NETLOOM_STUN_ENABLED` / `NETLOOM_STUN_PORT` | `true` / `3478` | STUN for NAT discovery (UDP, on the port and the port + 1) |
| `NETLOOM_RELAY_ENABLED` / `NETLOOM_RELAY_PORT` | `true` / `7773` | WireGuard-over-TLS relay (TCP, needs TLS) |
| `NETLOOM_WG_POST_UP` / `NETLOOM_WG_POST_DOWN` | _(empty)_ | wg-quick hooks for `wg0`, run as root. Host-only: the API refuses them since 2.0 and values stored by older versions are ignored (logged at startup) |

### TLS/HTTPS Settings

| Variable | Default | Description |
|---|---|---|
| `NETLOOM_TLS_ENABLED` | `true` | Enable HTTPS (client API 7772 + dashboard 7776) |
| `NETLOOM_TLS_EXTRA_SANS` | _(empty)_ | Extra comma-separated hostnames/IPs for the self-signed cert |
| `NETLOOM_TLS_PORT` | `7776` | HTTPS listen port |
| `NETLOOM_TLS_AUTO_GENERATE` | `true` | Auto-generate self-signed certificate |
| `NETLOOM_TLS_CERT_DAYS` | `3650` | Certificate validity (days) |
| `NETLOOM_TLS_COUNTRY` | `US` | Certificate country (C) |
| `NETLOOM_TLS_STATE` | `California` | Certificate state (ST) |
| `NETLOOM_TLS_LOCALITY` | `San Francisco` | Certificate locality (L) |
| `NETLOOM_TLS_ORGANIZATION` | `NetLoom` | Certificate organization (O) |
| `NETLOOM_TLS_COMMON_NAME` | `netloom.local` | Certificate common name (CN) |

---

## TLS/HTTPS Configuration

### Enable HTTPS

Set in `.env`:
```bash
NETLOOM_TLS_ENABLED=true
```

The system will auto-generate a self-signed certificate on first start. Certificates are stored in `./certs/` and persisted via Docker volume.

### Via API (Settings)

All TLS parameters can be viewed and updated through the system API:

- `GET /api/system/tls` — View current TLS configuration
- `PUT /api/system/tls` — Update TLS settings
- `POST /api/system/tls/regenerate-cert` — Regenerate self-signed certificate

**Note:** TLS changes require a container restart to take effect.

### Using Your Own Certificates

Place your certificates in the `./certs/` directory and disable auto-generation:
```bash
NETLOOM_TLS_AUTO_GENERATE=false
NETLOOM_TLS_CERT_PATH=/app/certs/my-cert.crt
NETLOOM_TLS_KEY_PATH=/app/certs/my-key.key
```

---

## First-Run Flow

1. Container starts → server keypair generated automatically, server config saved to DB
2. WireGuard interface `wg0` brought up with the auto-generated config
3. TLS certificates generated (if enabled)
4. Admin user created (forced password change on first login)
5. Open dashboard → create zones, groups, policies, then add peers

---

## Access Model

```
Zones    — logical destinations (e.g. "Office LAN" = 192.168.1.0/24)
Groups   — access profiles (e.g. "employees", "contractors")
Policies — group → zone = allow | deny
```

**Precedence:** `deny_manual > allow_manual > deny_group > allow_group > no access`

Peer `AllowedIPs` are compiled dynamically at config generation time — never stored statically.

---

## Manual / Development Setup

### Backend

```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m alembic upgrade head
python ../scripts/init-db.py       # create admin user + server config
uvicorn app.main:app --reload --port 7777
```

### Frontend

```bash
cd frontend
npm install
npm run dev      # proxies /api to localhost:7777
```

### Tests

```bash
cd backend && pytest
cd frontend && npx tsc -b && npx vitest run && npx vite build
```

CI (`.github/workflows/ci.yml`) runs the same on every PR, plus pytest on PostgreSQL and the Docker image build.

---

## Project Structure

```
NetLoom/
├── backend/
│   ├── app/
│   │   ├── models/        # SQLAlchemy: user, peer, server_config, network, group, policy, audit, device
│   │   ├── routers/       # auth, peers, networks, groups, policies, system, dashboard, client, devices, onboarding
│   │   ├── services/      # auth, wg, peer, config, policy_compiler, dashboard, audit, iptables
│   │   ├── schemas/       # Pydantic request/response models
│   │   ├── middleware/    # CSRF protection, rate limiting
│   │   └── utils/         # ip_utils, wg_keygen, qr, tls_cert_generator
│   └── tests/
├── agent/                 # Reference agent (Linux full, Windows/macOS hub only) and installers
├── cli/                   # netloomctl
├── docs/                  # Client API, agents, multi-network, multitenant, HA, backups, roadmap
├── frontend/
│   └── src/
│       ├── pages/         # Dashboard, Peers, Networks, Groups, Policies, System, Onboarding
│       ├── components/    # Layout, wizards, forms, charts
│       ├── api/           # Axios client + per-domain modules
│       └── contexts/      # React contexts (auth, theme)
├── scripts/
│   ├── entrypoint.sh      # Docker startup with TLS support
│   └── init-db.py         # Manual DB init
├── config/                # WireGuard configuration files
├── data/                  # SQLite database + backups
├── certs/                 # TLS certificates (auto-mounted)
├── docker-compose.yml
└── Dockerfile
```

---

## Monitoring: Prometheus metrics and alerts

### Scraping `/metrics`

The dashboard app serves Prometheus metrics (text format) at `GET /metrics` on the dashboard port. It is protected:

- with `NETLOOM_METRICS_TOKEN` set, send `Authorization: Bearer <token>` (wrong token → 401);
- otherwise (or without a header) only a logged-in admin session can read it; anyone else gets 404.

```yaml
# prometheus.yml
scrape_configs:
  - job_name: netloom
    scheme: https            # dashboard HTTPS port (7776); use http + 7777 on a trusted LAN
    tls_config:
      insecure_skip_verify: true   # self-signed certificate; prefer ca_file with your CA
    authorization:
      type: Bearer
      credentials_file: /etc/prometheus/netloom-token   # same value as NETLOOM_METRICS_TOKEN
    static_configs:
      - targets: ["netloom.example.lan:7776"]
```

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `netloom_build_info` | gauge | `version` | always 1 |
| `netloom_uptime_seconds` | gauge | | seconds since the process started |
| `netloom_peers_total` / `_enabled` / `_connected` | gauge | `type` | devices and sites; connected = handshake < 180 s |
| `netloom_peers_config_behind` | gauge | `type` | enabled peers whose applied revision is behind |
| `netloom_peer_receive_bytes_total` / `netloom_peer_transmit_bytes_total` | counter | `peer`, `id` | from `wg show` |
| `netloom_peer_last_handshake_timestamp_seconds` | gauge | `peer`, `id` | Unix time, 0 = never |
| `netloom_mesh_links` | gauge | `state` (`direct`/`relayed`) | live mesh links reported by agents |
| `netloom_config_revision` | gauge | | latest configuration revision |
| `netloom_users_total` | gauge | | user accounts |
| `netloom_enrollment_keys_active` | gauge | | enrollment keys still usable |
| `netloom_alerts_open` | gauge | `severity` | open in-app alerts |

### Per-device traffic history

The per-peer series above are the raw `wg show` counters: let Prometheus compute `rate()` and keep the history. NetLoom does not export its own stored history as extra series (it would duplicate that cardinality without adding anything).

Inside the dashboard, each device's detail has a **Traffic** card (1 h, 24 h, 7 days, 30 days): upload and download over time, the periods it was connected, totals and the last connection. The active node samples the hub's WireGuard counters every `NETLOOM_PEER_METRICS_INTERVAL` seconds (default 60, at least 10) and stores, per device, the bytes since the previous sample and whether it had a handshake in the last 180 s. Only samples with something in them are written (connected or with traffic), so offline devices cost nothing and their absence reads as "disconnected". Raw samples are kept 48 hours and hourly rollups 30 days.

- Counter resets: the first reading of a device after a restart, a new public key (regenerated or rotated) or a counter that went back (WireGuard or the container restarted) counts 0 and starts over: the traffic between the last reading and the reset is not counted.
- Ticks land on wall-clock multiples of the interval. 1 h and 24 h buckets are never shorter than the interval, and the current bucket stays `null` until its sample is in. 7-day and 30-day buckets (6 h, 1 day) follow the viewer's time zone (`tz`, an IANA name; UTC by default or when unknown).
- In HA only the leader samples, from its own WireGuard: see [docs/POSTGRES-HA.md](docs/POSTGRES-HA.md). A round where the local WireGuard reports no peers at all is skipped and logged.
- API: `GET /api/peers/{id}/metrics?range=1h|24h|7d|30d&tz=<zone>` returns `buckets` (`ts`, `rx`, `tx`, `connected_ratio`; `null` = no data yet) and `totals`. `rx` is what the hub received from the device (its upload), `tx` what it sent to it. `GET /api/peers` adds `rx_24h`/`tx_24h`.

### In-app alerts

NetLoom evaluates these rules every `NETLOOM_ALERT_INTERVAL` seconds (default 60). An alert opens when its condition appears and resolves by itself when it goes away; admins see open alerts under the bell in the header and can acknowledge them ("Entendido"). API: `GET /api/alerts?state=open|all`, `POST /api/alerts/{id}/ack`.

| Rule | Severity | Condition |
|---|---|---|
| `site_offline` | warning | an enabled site (branch office) that had a handshake has none for more than 5 minutes |
| `config_drift` | warning | an enabled peer applied an older revision than its current one (or downloaded but never confirmed) for more than 10 minutes; never-downloaded peers are just "pending" |
| `tls_expiring` | warning / critical | TLS certificate (`NETLOOM_TLS_CERT_PATH`) expires in less than 14 days / is expired |
| `disk_low` | warning / critical | less than 10% / 5% free disk on the data directory |
| `wg_down` | critical | the WireGuard interface is down |
| `apply_error` | critical | the last live application of the WireGuard config failed |
| `backup_stale` | warning | newest backup (server snapshot or downloaded export) is older than 7 days, or none was ever made on an install older than 7 days |

Set `NETLOOM_ALERT_WEBHOOK_URL` to receive a JSON `POST` (`{"event": "opened"|"resolved", "kind", "severity", "subject", "message", ...}`) on every change. Delivery is best-effort (5 s timeout, in the background, no retries).

---

## Security Notes

- Peers created from the dashboard have their private keys stored in the server DB. This enables config regeneration and QR codes but means DB access = key access. Restrict access to the `./data/` volume. Clients and agents that send their own `public_key` (device-generated keys) keep the private key on the device only.
- Dashboard is unauthenticated from a network perspective — restrict port 7777 to your LAN (firewall rule or `127.0.0.1:7777:7777` in docker-compose).
- Change `NETLOOM_SECRET_KEY` before deploying. A short random string is fine: `openssl rand -hex 32`.
- HTTPS with self-signed certificates is suitable for internal/LAN use. For public-facing deployments, use certificates from a trusted CA (Let's Encrypt, etc.).
- Auth uses JWT in httpOnly cookies with CSRF double-submit protection.

---

## License

NetLoom 2.0 is licensed under the **GNU Affero General Public License v3.0 only** (`AGPL-3.0-only`). See [LICENSE](LICENSE).

If you run a modified NetLoom as a network service, the AGPL requires you to offer the corresponding source code to its users.

Note: NetLoom 1.x (`wg-lan`) was published stating the MIT license; copies obtained under that statement keep it. Third-party components keep their own licenses (see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).

## Routes and permission updates

Open **Rutas** (`/routes`) to compare registered networks with Linux's IPv4 routing tables. The view shows the destination, next hop, interface, table, protocol, ownership, and missing/conflicting routes. Docker overlaps are reported explicitly.

When creating a network, select a branch-office gateway or enter the IP of a directly connected router. NetLoom updates the branch's server-side AllowedIPs and installs the Linux route without restarting WireGuard. Directly connected LANs retain their kernel routes. Networks without a usable gateway stay visibly pending; NetLoom never guesses where to send them.

NetLoom tags its routes with protocol **242**. Reconciliation runs after configuration changes, at startup, and periodically (`NETLOOM_CONFIG_SYNC_INTERVAL`, default 60 seconds). Disabling/deleting a branch removes its tagged routes. Existing exact wg-quick link routes for registered branch LANs are adopted; unrelated routes and the default gateway are preserved. `GET /api/routes` inspects routes; `POST /api/routes/reconcile` reapplies saved configuration. A failed application returns HTTP 503 with `saved: true, applied: false`, so a saved change cannot be mistaken for a successful live update.

Split-tunnel clients receive transport routes independently of permissions, excluding their own branch LANs. Authorization is enforced by the hub **when the firewall is enabled**. User group membership affects existing peers directly; editing a user’s groups removes the historical automatic All membership from that user’s roadwarrior peers; direct user/peer assignments and explicit denials are evaluated even for peers without groups. Denials win; a peer with no assignments has no access. Unowned networks require explicit grants rather than being included in every group automatically. The Policies page previews effective permissions from saved policies before activation.

Firewall changes replace only `NETLOOM-FWD` and `NETLOOM-POST` with `iptables-restore --noflush`, validated before application. Each table is committed atomically; filter and NAT commits are separate. Other services' chains are preserved. Revoking access deletes conntrack entries only for source/destination ranges that lost access, rather than disconnecting every peer. Initial migration removes only the exact legacy NAT rule shapes previously emitted for registered NetLoom networks.

Configuration revisions are scoped to each peer. Clients poll `/api/v1/client/config/version`, retrieve `/config/delta?client_revision=N`, and fetch `/config` when a delta has `refresh_required: true`. After updating both WireGuard AllowedIPs and OS routes, the client sends `applied_revision` in `POST /api/v1/client/status`. Clients must implement that acknowledgement; older clients remain pending rather than falsely appearing synchronized. Heartbeats update presence, not download/application timestamps.

For routers configured manually, click the configuration badge next to a peer. Download the current configuration or a MikroTik update script, enter the existing WireGuard interface name, apply it on the router, and explicitly confirm the revision. Update scripts preserve interfaces and keys and only replace routes bearing that peer's NetLoom comment. Earlier untagged manual routes must be reviewed separately. RouterOS needs its own routes in addition to allowed-address; see the [MikroTik WireGuard manual](https://manual.mikrotik.com/docs/virtual-private-networks/wireguard/).

Adding a new LAN also requires updating existing unmanaged clients/routers so they can route to it. Server-side route creation cannot install routes on remote equipment automatically without a compatible client or remote management connection.

Validation: run `pytest` in `backend/` and `npm run build` in `frontend/`. Routing/firewall regression tests mock OS mutations and cover network creation, gateway changes, disabled branches, foreign-route preservation, revocations, revisions, and application acknowledgements.
