# Multitenancy: organizations (F14)

NetLoom can host several **organizations** (tenants) on one installation. Each one has its own
people, devices, LANs, groups, resources, policies, enrollment keys and logs. The WireGuard hub,
the default tunnel (`wg0`) and the system settings are shared and stay global.

An installation with only the **Default** organization looks and works exactly as before.
The organization selector, the organization column in Users and the Organizations page only
show up for superadmins, and the first two only when there is more than one organization.

## Data model

- `organizations`: `id`, `name` (unique), `slug` (unique), `description`, `created_at`, `updated_at`.
  Row **id 1 is "Default"** (slug `default`). It is created by the migration, and also by
  `create_all` through an `after_create` hook. It cannot be deleted.
- Every tenant table has `org_id INTEGER NOT NULL DEFAULT 1 REFERENCES organizations(id)`, indexed.
  Old code paths and inserts that don't set it keep landing in Default.
- `users.is_superadmin` (boolean, default false).

### Per-table decisions

| Table | Scope | Notes |
|---|---|---|
| `users` | `org_id` | Usernames and emails stay **globally unique**, because login doesn't ask for an organization. Superadmins can move them (see *Moving between organizations*). |
| `peers` | `org_id` | Taken from the owner, the creating admin's organization, or the enrollment key. Superadmins can move them. |
| `networks` (LANs) | `org_id` | **Subnets stay globally unique and non-overlapping**, because the hub has a single routing table. A conflict never names another organization's network. `name` stays globally unique (it is a SQLite table-rebuild risk); `is_default` is per organization. |
| `peer_groups` | `org_id` | **Name unique per organization** (`uq_peer_groups_org_name`). Every organization gets its own `All` group when it is created. |
| `policies` | `org_id` | Always the source group's organization. Destination group and resource must be in the same organization. |
| `ip_groups` (resources) | `org_id` | Taken from their network. Names stay globally unique (to avoid a table rebuild). |
| `ip_group_entries` | through parent | |
| `peer_group_members`, `user_groups`, `group_network_access`, `user_network_access`, `peer_network_access`, `peer_overrides` | through parents | Routers check that both ends belong to the same organization. The policy compiler ignores any cross-organization row anyway (defense in depth). |
| `enrollment_keys` | `org_id`, `overlay_id` | Machines enrolled with a key, and their peers, join the key's organization and, when set, the key's VPN network (overlay). |
| `devices` | `org_id` | Taken from the owner. |
| `router_targets` | `org_id` | Taken from the peer. |
| `overlays` (F12) | `org_id` | Created by superadmins for an organization (active one or `org_id` in the body). Organization admins can see theirs. Peers can only join overlays of their own organization, or the shared `wg0`. |
| `dns_records` | `org_id` | Published on `wg0` for Default, and on each extra network (overlay) for the overlay's organization (see below). |
| `api_tokens` | `org_id` | Taken from the owner. A token acts as its owner, in the owner's organization. |
| `alerts` | `org_id` | Device alerts belong to the device's organization. System alerts (wg down, TLS, disk, backup, apply errors) go to Default and only superadmins see them. |
| `audit_log` | `org_id` | Target's organization, else the actor's, else Default. |
| `connection_logs` | `org_id` | Device's organization. System events (no peer) are visible to superadmins only. |
| `ad_group_mappings` | global, optional `org_id` | AD/LDAP is a global setting; each mapping may name the organization its people are provisioned in (see *Sign-ins from AD and SSO*). |
| `organizations.email_domains` | per organization | SSO accounts created for a verified email of these domains land in that organization. |
| `server_config`, `refresh_tokens`, `config_revisions` | global / through parent | |

## Roles

- **Superadmin** (`is_superadmin`): sees and manages every organization and the global system
  settings. The role (`admin`/`operator`/`viewer`) still limits what they can change.
- **Organization admin** (role `admin`, not superadmin): full control inside their own organization.
  They have no access to global pages: `/api/system/*` (server, firewall switch, backup, TLS, AD,
  SSO, metrics), `/api/organizations`, `/api/routes`, `/api/policies/firewall-rules` and `/metrics`.
  They can read overlays, the DNS settings and the internet exit, but not change them.
  They cannot change or reset a superadmin's account.
- **operator / viewer**: same meaning as before, inside their organization.

`services/rbac.py` `allowed(role, method, path, superadmin=...)` blocks system paths for anyone
who isn't a superadmin. `dependencies.require_superadmin` guards the Organizations API.

**Migration:** every existing dashboard account (`is_admin = true`) becomes a superadmin. That
covers the `admin` role and also existing operators and viewers, so nothing they could see
before disappears; their role still limits what they can change. Accounts created later are
not superadmins unless a superadmin says so. The bootstrap `admin` account is created as a
superadmin.

## Active organization (API)

- Dependency `dependencies.current_org` returns an `OrgScope` (`services/tenancy.py`).
- Superadmin: the `X-Netloom-Org: <id>` header narrows everything to that organization, and
  creates go there. Without the header, lists cover every organization (rows include `org_id`),
  and creates go to Default unless the body says otherwise (`org_id` on users and overlays).
  An unknown id returns 404.
- Everyone else: the header is ignored; they always work in their own organization.
- Helpers: `scoped(query, Model, scope)`, `get_scoped_or_404(db, Model, id, scope)` and
  `require_org_refs(db, Model, ids, org_id)`. An object of another organization always comes
  back as **404**, never 403.
- Safety net: a `before_flush` hook sets the organization of new child rows from their parent
  (peer from owner, policy from source group, resource from network, router/connection log from
  peer, device/token from user) when code doesn't set it.

The frontend keeps the superadmin's choice in `localStorage["netloom.org"]` and sends the header
from the axios client.

### Organizations API (superadmin)

`GET/POST /api/organizations`, `GET/PATCH/DELETE /api/organizations/{id}`.

`DELETE` returns 409 for Default, or when the organization still has users, devices or overlays.
Otherwise its remaining configuration (groups, LANs, resources, policies, keys, logs) is removed.

`GET /api/auth/me` includes `org_id`, `org_name` and `is_superadmin`.

## Sign-ins from AD and SSO

AD/LDAP and OpenID Connect stay global settings (superadmins), but the accounts they create
land in an organization:

* **AD/LDAP** (`ad_group_mappings.org_id`, nullable). On a sign-in (dashboard or client app) the
  person's AD groups are matched against the enabled mappings (by DN, else by group name).
  A **new** account is created in the organization of the matching mapping; when several
  matching mappings name an organization, **the one with the lowest mapping id wins**
  (the oldest mapping; deterministic, independent of priority or AD group order).
  No matching mapping names one → Default, exactly as before.
  A mapping's NetLoom group must belong to the mapping's organization (Default when it has
  none); the API answers 422 otherwise.
  **Existing** accounts keep their organization; the client-app group sync only grants the
  mapped groups of the account's own organization (memberships elsewhere would never apply).
  Use *Move to organization* to relocate an existing person.
* **OIDC** (`organizations.email_domains`). Comma separated, normalized to lowercase (a leading
  `@` and duplicates are dropped), validated as DNS names (max 50), and **unique across
  organizations** (409 on a clash). Matching is exact on the email's domain (no subdomains).
  Existing accounts are matched as before (by subject, else by verified email) and keep their
  organization. When nobody matches and the IdP says `email_verified: true` (strictly; a
  missing claim does not count) and an organization owns the email's domain, SSO creates a
  **read-only (`viewer`) dashboard account** in that organization (`auth_source = "oidc"`,
  never superadmin, no local password; audit `auth.sso_provisioned`). An administrator of the
  organization promotes it if needed. Without a matching domain the sign-in is refused, as before.
  Configuring domains therefore lets anyone with a verified address of that domain read that
  organization's dashboard: only add domains your IdP really owns.

## Enrollment keys and VPN networks

`enrollment_keys.overlay_id` (nullable; NULL = the default network, `wg0`). On creation the
overlay must belong to the key's organization and be enabled (422 otherwise). On every use it is
checked again: a disabled overlay or one of another organization refuses the enrollment (the use
is not spent). Machines enrolled with the key get their tunnel IP from the overlay subnet and its
server key/port. Deleting an overlay **revokes** the keys that pointed to it (so PostgreSQL's
`ON DELETE SET NULL` can never silently turn them into `wg0` keys). Client-app sign-ins
(username/password, AD) still auto-provision their device in `wg0`.

## Moving between organizations

Superadmins with the `admin` role only (`403` otherwise), audit-logged (`user.move_org`,
`peer.move_org`, in the target organization), followed by the usual WireGuard/firewall apply:

* `POST /api/v1/users/{id}/move-org {org_id}` moves the person and **every device they own**,
  their device records and API tokens. Group memberships and direct LAN grants of the old
  organization are deleted; the person gets the new organization's `All` group.
* `POST /api/peers/{id}/move-org {org_id}` moves one device. Its group memberships (the only
  way policies reference a device), direct LAN grants/overrides and LAN association of the old
  organization are deleted; an unowned device joins the new organization's `All` group. A device
  owned by a person answers 409 (move the person); a machine identity created by an enrollment
  key moves along with its only device. Router-sync targets follow the device.
* **Overlays: refused, not re-addressed.** A device in an extra VPN network the target
  organization cannot use (overlays are per organization) answers **409** with the device and
  network names. Switching it to `wg0` first (`PATCH /api/peers/{id}` `overlay_id: null`) is an
  explicit, visible step, because re-addressing breaks manually installed configs. A person's
  move is all-or-nothing: if any of their devices is refused, nothing moves.
* Also refused (409): the hub itself, the internet exit gateway, sites that publish LANs (their
  LANs, resources and policies belong to the old organization), the same organization, and the
  **last active superadmin of Default** (keeps a superadmin anchored in the organization that
  can't be deleted). A moved superadmin stays superadmin. Unknown organization: 404.
* History (audit log, connection logs, alerts) stays in the old organization.

## Network isolation

`wg0` and overlays are shared infrastructure. Isolation between tenants at the network level
works like this:

- **Firewall on (recommended for multi-org):** `policy_compiler.compile_access` only counts the
  peer's own organization's groups, networks and resources. It also removes ("carves out") the
  tunnel addresses and LANs of other organizations from every destination. So even a resource
  covering the whole `wg0` subnet never opens another tenant's device.
  `iptables_service.build_rules` uses these results.
- **Firewall off:** the hub forwards everything (that is what "off" means). Tenants on the same
  `wg0` can then reach each other. For hard isolation, keep the firewall on, or give each
  organization its own *isolated* overlay (F12, `docs/MULTI-NETWORK.md`).
- **Client routes** (`compile_client_allowed_ips`, `compile_peer_routes`) only include the
  organization's own LANs and branch offices.
- **Mesh** (`mesh_service.peers_for`) never pairs devices of two organizations, whether the
  firewall is on or off.
- **Internal DNS**: the resolver on `wg0` cannot tell which organization a query comes from, so
  it publishes only the **Default organization's** `wg0` device names and records. Each extra
  network (overlay) has its own listener on its hub address that publishes only that network's
  devices and its organization's records (`docs/MULTI-NETWORK.md`). An organization with an
  overlay manages its records in the UI; one without overlays gets an empty list and 409 on
  create. Every device can still use the hub to resolve outside names.
- **Access matrix / checker**: groups and networks are listed per organization. Changes that
  pair a group and a network of different organizations are rejected.

## Migration

Revision `a21b0c1d2e3f` (down revision `f14a0b1c2d3e`) adds three nullable columns with no
default, so every existing row keeps today's behavior: `ad_group_mappings.org_id`
(FK organizations, `ON DELETE SET NULL`), `organizations.email_domains` and
`enrollment_keys.overlay_id` (FK overlays, `ON DELETE SET NULL`). SQLite: plain `ADD COLUMN`
(no table rebuild); PostgreSQL: `add_column` + named FKs. Downgrade drops them.

Revision `f14a0b1c2d3e` (down revision `c7d8e9f0a1b2`). PostgreSQL and SQLite safe:

- SQLite: `ALTER TABLE … ADD COLUMN org_id INTEGER NOT NULL DEFAULT 1 REFERENCES organizations (id)`
  for each table, with no rebuild of large tables (peers, audit_log, connection_logs).
  The only rebuild is `peer_groups`, a small table: its unnamed `UNIQUE(name)` can only be
  replaced by `UNIQUE(org_id, name)` that way.
- PostgreSQL: `add_column` with `server_default '1'`, a named FK `fk_<table>_org_id`, the index,
  and a swap of the unique constraint on `peer_groups`.
- Downgrade drops everything again. It fails if two organizations have groups with the same
  name; rename them first.
- `scripts/sqlite_to_postgres.py` treats the migration-created Default organization as seed
  data, just like the `All` group.

## Known limitations

- Usernames/emails, network names/subnets, resource names, overlay names and DNS record names
  are unique across the whole installation.
- AD/LDAP sign-ins never move an existing account; SSO only creates read-only accounts.
- Internal DNS on `wg0` only serves Default; other organizations get names through their own overlays.
- Devices in an overlay, sites with LANs and the exit gateway must be prepared before a move.
- With the firewall off, peers of different organizations on `wg0` are not isolated.
