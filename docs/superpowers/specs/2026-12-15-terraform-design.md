# Terraform provider: design

Item 6 of the NetBird/Netmaker comparison. Approved by the user ("dale terminas todo"); the
calls below are mine.

## Why

Teams that manage infrastructure as code want NetLoom's access model (networks, groups, what
each group reaches, firewall policies, enrollment keys for servers) in the same repository and
review flow as the rest. NetBird and Netmaker both ship a Terraform provider.

## What it does

A provider `netloom` (Go, terraform-plugin-framework) that talks to the dashboard API with a
personal API token (`nlt_…`, docs/CLI.md).

Provider settings (each also from the environment): `url` (`NETLOOM_URL`), `token`
(`NETLOOM_TOKEN`, sensitive), `cert_sha256` (`NETLOOM_CERT_SHA256`: pin a self-signed
certificate, as `netloomctl` does), `insecure` (`NETLOOM_INSECURE`), `organization`
(`NETLOOM_ORG`: superadmins on a multitenant server choose the organization, sent as
`X-Netloom-Org`).

Resources:

| Resource | API | Notes |
| --- | --- | --- |
| `netloom_network` | `/api/networks` | `subnet` forces a new network. `gateway_peer_id` is the primary gateway: during a failover the provider reads the primary, not the backup in use, so there is no false drift |
| `netloom_group` | `/api/groups` | name, description |
| `netloom_group_network` | `/api/groups/{id}/networks` | group → network, `allow` or `deny`. Any change replaces it. Import `group_id/network_id` |
| `netloom_policy` | `/api/policies` | firewall rule: source group → destination group or IP group, direction, action, enabled |
| `netloom_user_group` | `/api/v1/users/{id}/groups` | a person in a group (people come from SSO, SCIM or AD) |
| `netloom_enrollment_key` | `/api/enrollment-keys` | for servers and routers. `key` is sensitive and known only at creation. Any change replaces it; destroy revokes |

Data sources: `netloom_network` (by name), `netloom_group` (by name), `netloom_user` (by
username).

Every resource can be imported by ID. A resource deleted outside Terraform is removed from
state on the next read (404), so the next plan recreates it.

## Where it lives

`terraform/` in this repository (Go module), with its own CI job (vet, unit tests, and
acceptance tests against a real NetLoom server started in the job). Publishing to the
Terraform Registry needs a separate public repo named `terraform-provider-netloom` and a GPG
signing key. That is the user's call, so the docs explain local installation
(`dev_overrides`) and leave publishing as a step for later.

## Non-goals

- Peers and devices: they enroll themselves (an enrollment key is the IaC entry point), and a
  device's key pair must not live in Terraform state.
- Server-wide settings (posture, SSO, SCIM): rarely changed, with secrets that would land in state.

## Approaches considered

1. **terraform-plugin-framework in Go (chosen)**: HashiCorp's current SDK, the one the Registry
   expects.
2. The legacy SDKv2: still works, but deprecated for new providers.
3. A generic REST provider (`Mastercard/restapi`) with docs: no code, but no plan-time
   validation, no import and no sensible diffs.
