# Post-quantum protection

## The problem

WireGuard agrees on each session's keys with Curve25519. A large enough quantum computer could
break that exchange. Someone who records the encrypted traffic today could then decrypt it in the
future ("harvest now, decrypt later").

## What NetLoom does

WireGuard accepts a **preshared key** (PSK) per peer and mixes it into every handshake. To
decrypt a recording, an attacker needs that key as well as to break Curve25519. NetLoom:

1. **Generates a random PSK for each device** whose app declares it can apply one (`psk`, from
   app 2.1.1 onwards).
2. **Delivers it only over the client API's HTTPS** with the hybrid post-quantum exchange
   `X25519MLKEM768`: classical X25519 plus ML-KEM-768 (FIPS 203). The hub negotiates it by default
   (OpenSSL 3.5 in the image); apps from 2.1.1 prefer it.
3. **Uses it on the hub tunnel** (`PresharedKey` on both ends).
4. **Uses it on direct links (mesh)** between two devices whose app declares it in its latest
   heartbeat (an older app on the same device stops using it; the hub key stays, because 2.1
   apps apply it too). The key is the
   same on both ends, is derived from the server secret and both public keys, and changes if
   either device rotates its key.

The alternative was a Rosenpass-style ML-KEM exchange between every pair of devices. It needs
its own protocol and port and periodic rotation coordinated between both ends. The result is the
same: the hub already hands out the keys and routes, so it is already trusted.

## What it does not cover

- **Authentication**: certificates and signatures are still classical. Breaking them in the
  future does not decrypt what was already recorded; it only lets an attacker impersonate
  someone from that moment on.
- **Devices without app 2.1.1**: routers, sites, agents and older apps keep working without a PSK.
  The device detail shows **Post-quantum protection: Yes/No**.
- **Rotation**: when the device's key changes (rotation, admin regenerate, a new computer
  approved), the PSK is dropped and the next heartbeat of an app 2.1.1 or later gets a new one.
- **Server secret**: mesh keys derive from `NETLOOM_SECRET_KEY`. Anyone who gets it can derive
  the mesh keys of every pair, so guard it like the database. Changing it changes every mesh key;
  both ends pick up the new one at their next `/mesh` read.
- **Pending devices**: a device awaiting approval, or a session from a computer whose key is not
  approved, gets no key (neither for the hub nor for the mesh).

## Turning it on

Nothing to configure: a device moves over when its app updates to 2.1.1. On that first
heartbeat the hub applies the key straight away. The tunnel may pause for a few seconds while
the app downloads the new configuration (it is notified over the events WebSocket).

To check the TLS channel from a terminal:

```sh
openssl s_client -connect vpn.example.com:7772 -groups X25519MLKEM768 </dev/null 2>&1 | grep "Negotiated TLS1.3 group"
```
