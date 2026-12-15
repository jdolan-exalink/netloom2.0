# Terraform provider

`terraform/` holds a Terraform provider for NetLoom (Go, terraform-plugin-framework). It manages
the access model as code: networks, groups, what each group reaches, firewall policies, who is
in which group, and enrollment keys for servers. Devices are left out on purpose: they enroll
themselves, and a device's private key must not end up in Terraform state.

## Install

The provider is not on the Terraform Registry yet. Build it and point Terraform at it:

```bash
cd terraform && go build -o "$HOME/.terraform.d/netloom/terraform-provider-netloom" .
```

`~/.terraformrc`:

```hcl
provider_installation {
  dev_overrides {
    "jdolan-exalink/netloom" = "/home/<you>/.terraform.d/netloom"
  }
  direct {}
}
```

With `dev_overrides`, skip `terraform init` and run `plan` and `apply` directly.

## Configure

```hcl
provider "netloom" {
  url   = "https://vpn.example.com:7776" # or NETLOOM_URL
  token = var.netloom_token              # or NETLOOM_TOKEN: an API token, nlt_...
}
```

| Setting | Environment | |
| --- | --- | --- |
| `url` | `NETLOOM_URL` | Dashboard URL |
| `token` | `NETLOOM_TOKEN` | Personal API token ([docs/CLI.md](CLI.md)); it acts with its owner's permissions |
| `cert_sha256` | `NETLOOM_CERT_SHA256` | Pins a self-signed certificate by its SHA-256 fingerprint (colons allowed) |
| `insecure` | `NETLOOM_INSECURE=1` | Skips TLS verification. Tests only |
| `organization` | `NETLOOM_ORG` | Superadmins on a multitenant server: the organization ID to work in |

## Resources and data sources

| Resource | What it is | Import ID |
| --- | --- | --- |
| `netloom_network` | A network (zone): `name`, `subnet` (changing it creates a new network), `description`, `network_type` (`lan` or `vpn`), `remediation`, `nat_enabled`, `open_to_all`, `gateway_peer_id`, `gateway_ip`, `backup_peer_id` | `<id>` |
| `netloom_group` | A group: `name`, `description` | `<id>` |
| `netloom_group_network` | Group → network, `action` `allow` or `deny` | `<group_id>/<network_id>` |
| `netloom_policy` | Firewall policy: `source_group_id` → `dest_group_id` or `dest_ip_group_id`, `direction`, `action`, `enabled` | `<id>` |
| `netloom_user_group` | A person in a group; their other groups (SSO, SCIM, AD, dashboard) are kept | `<user_id>/<group_id>` |
| `netloom_enrollment_key` | Enrollment key for servers and routers: `name`, `reusable`, `max_uses`, `expires_in_hours` (0 = never), `group_ids`, `tunnel_mode`, `device_type`, `overlay_id`, `preapproved`; exports `key` (sensitive) | `<id>` |

Data sources: `netloom_network` and `netloom_group` (by name, ignoring case) and `netloom_user`
(by username or email). See [terraform/examples/basic/main.tf](../terraform/examples/basic/main.tf).

Notes:

- **Who reaches a new network:** like the dashboard, NetLoom opens every new network to the
  organization's "All" group. With `open_to_all = false` the provider removes that access, and
  only the groups you grant with `netloom_group_network` reach it. Don't manage the All group
  with `netloom_group_network`; use `open_to_all`.
- **Policies:** creating one whose source, destination and direction already exist (made in the
  dashboard, say) fails and gives its ID to `terraform import`, instead of silently taking it over.
- **Keys that run out** (expired, or every use spent) stay in the state with no diff; only a
  revoked key counts as deleted. Use `expires_in_hours = 0` and `reusable = true` for keys that
  must keep working.
- **Superadmins on a multitenant server:** set `organization`. Without it, lookups by name
  search every organization (and "All" exists in each one).

- **Enrollment keys can't be edited.** Any change creates a new key and revokes the old one.
  The key itself is only known when it is created. An imported key has no `key`, and
  `expires_in_hours` is assumed to be 24, or 0 if the key never expires.
- **Route failover:** while a network's backup site is in use, `gateway_peer_id` still reads as
  the primary, so a failover doesn't show up as drift. Changing `gateway_peer_id` by hand during
  a failover ends it.
- Something deleted in the dashboard is recreated on the next `apply`. Deleting a network or
  group also drops the access rules and policies that pointed at it.
- **Applying changes:** if NetLoom saves a change but can't apply it to WireGuard right away,
  Terraform records the change and shows a warning, "aplicación pendiente". NetLoom retries
  on its own.
- **The state holds** the enrollment keys, and a saved plan file holds the provider's token.
  Keep both in an encrypted backend.
- At startup the provider makes one call with the token and organization. A wrong URL,
  token or organization fails right there, instead of looking as if everything had been deleted.

## Development

```bash
cd terraform
go vet ./... && go test ./...                      # unit tests
TOKEN_FILE=/tmp/tok ./acc/run-server.sh &          # from the repo root: throwaway NetLoom on :7799
TF_ACC=1 NETLOOM_URL=http://127.0.0.1:7799 NETLOOM_TOKEN=$(cat /tmp/tok) go test ./internal/provider -run TestAcc -v
```

The acceptance tests create, update, import and destroy every resource against a real
server, and check that mistakes are refused at plan time. CI runs them with real WireGuard (the
server runs as root on the runner, interface `nltf0`) and with `NETLOOM_ACC_SERVER_LOG` set, so
a single "saved, apply pending" (503) fails the run.

The provider uses `PUT /api/v1/users/{id}/groups/{group_id}`, which adds one group and keeps the
rest (`POST /api/v1/users/{id}/groups` replaces them all).

Publishing to the Registry needs a public repository named `terraform-provider-netloom`, a
GPG key, and a goreleaser release. That is left for later.
