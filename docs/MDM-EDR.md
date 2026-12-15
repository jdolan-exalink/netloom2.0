# MDM / EDR integration

Settings → Server → Device security → **MDM / EDR**. Superadmins only.

With the requirement **"Managed device: an MDM/EDR says it is compliant"** on, a person's
device passes only if at least one enabled integration has it as healthy. It works with the
same **warn** and **enforce** modes as the other posture checks. In enforce mode, a device that
fails is quarantined.

## Integrations

| Type | What NetLoom needs | Compliant when |
| --- | --- | --- |
| Microsoft Intune | Tenant ID, client ID and secret of an Entra ID app with the application permission `DeviceManagementManagedDevices.Read.All` | `complianceState` is `compliant` or `inGracePeriod` (as Conditional Access treats it) |
| CrowdStrike Falcon | API URL of your cloud (`https://api.crowdstrike.com`, `https://api.us-2.crowdstrike.com`, `https://api.eu-1.crowdstrike.com`…), client ID and secret with `Hosts: Read` | the host has a sensor and `status` is `normal` (not contained) |
| SentinelOne | Console URL and the API token of a read-only service user | the agent is active, not infected and not network-isolated (decommissioned agents are left out) |
| Webhook | Nothing: NetLoom gives you a token | whatever the tool posts |

Intune, CrowdStrike and SentinelOne are synced every 15 minutes by the hub (the HA leader, in a
loop of its own), and on **Sync now**. Each sync replaces that integration's list of devices.
Throttling (HTTP 429) is retried. If a sync fails, the previous list is kept, the error is
shown, and after an hour an **alert** opens.

How long a verdict is trusted without news: **3 days** for Intune, CrowdStrike and SentinelOne,
**7 days** for a webhook. After that the integration's devices stop counting as managed (fail
closed), which in enforce mode means quarantine: the alert is the warning. Results are
re-evaluated after every sync and every hour.

With **no enabled integration** the requirement is not applied: pausing or removing the last
one does not quarantine anyone. Changing an integration's URL requires entering its secret
again (it is only ever sent to the host it was given for). Secrets are stored encrypted and
never returned; **Edit** replaces one without re-creating the integration.

### Webhook

For Jamf, Kandji, Wazuh or a script. Post up to 1000 devices at a time:

```sh
curl -X POST https://vpn.example.com/api/v1/device-compliance \
  -H "Authorization: Bearer nlc_…" -H "Content-Type: application/json" \
  -d '{"devices": [{"id": "jamf-123", "hostname": "ANA-MAC", "serial_number": "C02XL0ABJGH5",
                    "compliant": true, "detail": "managed"}]}'
```

`id` is the device's id in your tool: posting it again updates it. A device not posted for 7
days stops counting. **New token** invalidates the old one.

## How a device is found

The app sends `hostname` and `serial_number` in its posture report (`docs/CLIENT_API.md`).
NetLoom looks up the **serial number** first (case-insensitive) in every integration. If any
integration knows it, only those answers count. Placeholder serials such as "To be filled by
O.E.M." or "Default string" never match. Only when no integration knows the serial does it look
up the **name**, comparing only the first label and ignoring case (`ana-nb.corp.local` matches
`ANA-NB`). A name match never counts against a record with a different serial, so renaming a
laptop after a compliant one does not pass. With duplicates (a re-enrolled device), the one the
tool heard from last wins.

The device detail shows what each integration says and whether it matched by serial or by name.
Failure messages:

- *No figura en ningún MDM/EDR*: no enabled integration knows the device.
- *Intune: no cumple (noncompliant)*: the integration knows it and says it is not compliant.
- *Sin nombre ni número de serie…*: the app did not send them (an older app).

## Limits

- The serial number and name come from the app. A modified client could claim to be another
  computer. What the MDM/EDR says about that computer is still outside the device's control,
  which is what this check adds over the device's own report.
- Integrations are global, like the rest of the posture settings: share them only between
  organizations that share a device fleet. Organization admins see each verdict as "MDM/EDR"
  without the integration's name or detail.
- NetLoom only reads from the MDM/EDR: it does not isolate devices there.
