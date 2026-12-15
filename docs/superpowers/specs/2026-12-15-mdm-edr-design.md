# MDM/EDR integration: design

Item 5 of the NetBird/Netmaker comparison. Approved by the user ("dale terminas todo"); the
calls below are mine.

## Why

Today posture is only the device's own word (its app's report). Companies already have a
system that knows whether a computer is managed and healthy: Intune (MDM), CrowdStrike or
SentinelOne (EDR). NetBird and Netmaker let you require "the device is compliant in X" before
it reaches the network. NetLoom should too, without a new agent on the device.

## What it does

- **Integrations** (Settings → Server → Device security → MDM / EDR), superadmin only, global
  like the rest of posture:
  - **Microsoft Intune**: tenant, client id, client secret (app with
    `DeviceManagementManagedDevices.Read.All`). Graph `deviceManagement/managedDevices`,
    paginated. Compliant = `complianceState == "compliant"`.
  - **CrowdStrike Falcon**: API base URL (by cloud), client id and secret (`Hosts: Read`).
    Compliant = sensor present and `status == "normal"` (not contained).
  - **SentinelOne**: console URL and API token. Compliant = `isActive`, not `infected` and not
    network-quarantined (`networkStatus` other than `disconnected`).
  - **Push (webhook)**: for any other tool (Jamf, Kandji, Wazuh, a script). NetLoom shows a
    token once; the tool posts `POST /api/v1/device-compliance` with up to 1000 devices
    `{id, hostname, serial_number, compliant, detail}`.
- Pull integrations sync every 15 minutes (on the HA leader) and with "Sync now". Each keeps a
  snapshot of the devices it saw (replaced on every successful sync), the last sync time, the
  last error and how many NetLoom devices matched. Secrets are encrypted (`secret_box`) and never
  returned. Push records are kept 7 days after the last time they were posted.
- **Matching**: the app's posture report gains `hostname` and `serial_number`. Serial first
  (case-insensitive, ignoring placeholder serials like "To be filled by O.E.M."), then
  hostname (case-insensitive, first label only: `ana-nb.corp.local` = `ANA-NB`).
- **Posture requirement** "Managed by MDM/EDR" (`posture_managed`): a device passes if at least
  one enabled integration has it as compliant. Failure messages: "No figura en ningún MDM/EDR",
  "Intune: no cumple (noncompliant)", "Sin nombre ni número de serie para buscarlo en el MDM/EDR".
  It uses the same warn/enforce modes and quarantine as the other checks. A sync that changes a
  result re-evaluates posture right away.
- Device detail shows what each integration says about the device.
- **Desktop client** (netloom2.0-client): starts reporting posture with the heartbeat: `os`,
  `os_version`, `hostname`, `serial_number`, and on Windows `disk_encrypted` (BitLocker on C:),
  antivirus (Security Center) and firewall (profiles). Read with PowerShell every 10 minutes;
  values it can't read are `null`.

## Non-goals

- Per-organization integrations (posture is global today).
- Pushing actions back to the MDM/EDR (isolating the device).
- Matching by an MDM device id written into the app (would need MDM-pushed configuration).

## Known limit

The serial or hostname comes from the app, so a modified client can claim to be another
computer. The MDM/EDR answer is still something the device can't fake about itself. The docs
say this plainly. (Flagging a serial claimed by two devices was considered and left out of this
version: my call, to keep the peer list at one query per row.)

## Approaches considered

1. **Pull connectors plus a generic push (chosen)**: works out of the box with the three most
   common tools and with anything else through the webhook.
2. Push only: less code, but everyone has to write a script against their MDM.
3. Device certificates issued by the MDM (mTLS): the strongest binding, but a large change to
   enrollment and to both apps, and it needs MDM-side configuration for each customer.
