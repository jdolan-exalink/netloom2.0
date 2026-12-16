# Event export (SIEM)

Manage → Integrations → **Event export (SIEM)** (`/system/siem`). Superadmins only.

NetLoom streams its audit log (every configuration change, sign-in and admin action) to one or
more destinations: an **HTTPS webhook** (Datadog, Elastic, Logstash, a SIEM's HTTP collector, a
script) or a **syslog** server (RFC 5424 over UDP, TCP or TCP+TLS, with a JSON or CEF payload).
Connection events (handshakes, disconnects, enrollment failures…) can be added per destination;
they are off by default because the hub logs one handshake per device on every pass.

## How it works

- Each audit entry is queued **in the same transaction** that writes it: one row per enabled
  destination whose filters accept it. Building the event never fails the request that caused it.
- Every 5 seconds the hub (the HA leader) sends up to **100 events per destination** in one
  delivery (one POST, or one syslog connection). A failed delivery is retried with exponential
  backoff (30 s, 1 min, 2 min… up to 1 h); after **12 attempts** (about 6 h) the events are marked
  failed.
- At most **100,000 pending events per destination**: beyond that the oldest are dropped and
  counted (shown as "dropped"). Delivered and failed events are deleted after **7 days**.
- A paused destination queues nothing new; what it had queued waits until it is resumed.
- Only events from after the destination was created are exported (no backfill).
- Delivery is **at least once**: a retry may resend an event that arrived. Deduplicate on `id`.

Filters per destination: organizations (all, or a list) and action prefixes (all, or e.g.
`device.` and `auth.`; connection events use `connection.<event_type>`).

## Event format (version 1)

```json
{
  "version": 1,
  "id": "audit:812",
  "type": "audit",
  "timestamp": "2026-12-16T13:05:09.123Z",
  "org_id": 1,
  "org_name": "Default",
  "actor": {"user_id": 3, "username": "ana", "ip": "203.0.113.7", "device_id": null},
  "action": "device.approve",
  "target": {"type": "device", "id": 41, "name": "ana-nb"},
  "details": {"name": "ana-nb"},
  "changes": null,
  "severity": "info"
}
```

| Field | Meaning |
| --- | --- |
| `version` | Always `1` for this format. New fields may be added; existing ones won't change meaning. |
| `id` | `audit:<n>` or `connection:<n>` (`test:<destination>:<unix>` for test events). Unique per event. |
| `type` | `audit`, `connection` or `test`. |
| `timestamp` | When the event was queued, ISO 8601 in UTC (`Z`), milliseconds. |
| `org_id`, `org_name` | The organization the event belongs to. |
| `actor` | Who did it: dashboard user (`user_id`, `username`), source `ip`, or the device (`device_id`) for actions made by an app. Connection events carry the peer's endpoint in `ip`. |
| `action` | The audit action (`peer.create`, `auth.login`, `policy.update`…) or `connection.<event_type>`. |
| `target` | What it was done to: `type`, `id` and `name` (when it still exists). |
| `details` | The audit details. Secrets are never written to the audit log; known secret keys are masked again (`••••`) before export. |
| `changes` | For updates: `{"field": {"old": …, "new": …}}`, secrets shown as `••••`. |
| `severity` | `info` for audit entries; `info`, `warning`, `error` or `critical` for connection events. |

## Webhook

`POST` to the configured `https://` URL with:

- **JSON** (default): `Content-Type: application/json`, body is an array of events.
- **NDJSON**: `Content-Type: application/x-ndjson`, one event per line.
- The optional authentication header, e.g. `Authorization: Bearer …` or `DD-API-KEY: …`.
- `X-NetLoom-Signature` when a signing secret is set (see below).

Any 2xx is success. Redirects are **not followed** (a 3xx is an error), the timeout is 10 s.

Example body (JSON):

```json
[{"version":1,"id":"audit:812","type":"audit","timestamp":"2026-12-16T13:05:09.123Z","org_id":1,"org_name":"Default","actor":{"user_id":3,"username":"ana","ip":"203.0.113.7","device_id":null},"action":"device.approve","target":{"type":"device","id":41,"name":"ana-nb"},"details":{"name":"ana-nb"},"changes":null,"severity":"info"}]
```

Datadog: URL `https://http-intake.logs.datadoghq.com/api/v2/logs` (or your site's), header
`DD-API-KEY`, format JSON. Splunk: use HEC's raw endpoint (`/services/collector/raw`) with
NDJSON and `Authorization: Splunk <token>`, or syslog.

### Verifying the signature

```
X-NetLoom-Signature: t=1797426309,v1=5f2b…
```

`v1` is the hex `HMAC-SHA256(secret, "<t>." + raw body)`. Recompute it over the **raw bytes**
of the body, compare in constant time and reject old timestamps (e.g. more than 5 minutes):

```python
import hashlib, hmac, time

def verify(secret: str, body: bytes, header: str, tolerance: int = 300) -> bool:
    parts = dict(p.split("=", 1) for p in header.split(","))
    ts = int(parts["t"])
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, parts["v1"]) and abs(time.time() - ts) <= tolerance
```

## Syslog

RFC 5424 messages, `APP-NAME` `netloom`, `MSGID` the action, hostname the server's
`NETLOOM_SERVER_ENDPOINT`. Facility is configurable (13, "log audit", by default); the severity
follows the event (`info` → 6, `warning` → 4, `error` → 3, `critical` → 2).

- **UDP**: one datagram per event.
- **TCP** and **TCP+TLS**: octet-counting framing (RFC 6587: `<length> <message>`), one
  connection per batch. TLS verifies the server certificate and name against the system CAs or
  the custom CA (PEM) you paste.

JSON payload:

```
<110>1 2026-12-16T13:05:09.123Z vpn.acme.com netloom - device.approve - {"version":1,"id":"audit:812","type":"audit","timestamp":"2026-12-16T13:05:09.123Z","org_id":1,"org_name":"Default","actor":{"user_id":3,"username":"ana","ip":"203.0.113.7","device_id":null},"action":"device.approve","target":{"type":"device","id":41,"name":"ana-nb"},"details":{"name":"ana-nb"},"changes":null,"severity":"info"}
```

CEF payload (severity: info 3, warning 6, error 8, critical 10):

```
<110>1 2026-12-16T13:05:09.123Z vpn.acme.com netloom - device.approve - CEF:0|NetLoom|NetLoom|2.1.0|device.approve|device.approve|3|rt=1797426309123 externalId=audit:812 act=device.approve suser=ana suid=3 src=203.0.113.7 cn1Label=orgId cn1=1 cs1Label=orgName cs1=Default cs2Label=targetType cs2=device cn2Label=targetId cn2=41 cs3Label=targetName cs3=ana-nb cs4Label=details cs4={"name":"ana-nb"}
```

## Security

- The header value and the signing secret are encrypted in the database (with a key derived from
  `NETLOOM_SECRET_KEY`) and never returned by the API. Changing the URL's host requires entering
  the header value again, so a stored credential only goes to the host it was entered for.
- Put credentials in the header, not in the URL: the URL is shown in the panel (the audit log
  keeps it without its query string).
- Webhooks must be `https://`. URLs with a user or password are rejected. On every delivery the
  host is resolved and loopback, link-local (including `169.254.169.254`), multicast, unspecified
  and reserved addresses are refused, for webhooks and syslog alike. Private addresses
  (`10.0.0.0/8`, `192.168.0.0/16`…) are allowed: SIEMs usually live on the internal network.
- Changes are audited as `siem.destination_created`, `siem.destination_updated`,
  `siem.destination_deleted` and `siem.destination_tested`, without secrets.

## API

Superadmin, under `/api/system/event-export`:

| Method | Path | |
| --- | --- | --- |
| GET | `/destinations` | List, each with its `status`. |
| POST | `/destinations` | Create: `name`, `kind` (`webhook`/`syslog`), `config`, optional `header_value`, `hmac_secret`, `org_ids`, `action_prefixes`, `connection_events`, `enabled`. |
| PUT | `/destinations/{id}` | Update. Secrets: omitted keeps them, `""` clears them. `kind` can't change. |
| DELETE | `/destinations/{id}` | Delete it and its queue. |
| POST | `/destinations/{id}/test` | Send a `siem.test` event now (not queued): `{"ok": true, "error": null}`. |
| GET | `/destinations/{id}/status` | `last_success_at`, `last_error`, `last_error_at`, `queued`, `failed`, `dropped`. |

Webhook `config`: `url`, `header_name` (optional), `format` (`json` or `ndjson`). Syslog
`config`: `host`, `port`, `transport` (`udp`, `tcp`, `tls`), `format` (`json` or `cef`),
`facility` (0–23, default 13), `ca_pem` (TLS only, optional).
