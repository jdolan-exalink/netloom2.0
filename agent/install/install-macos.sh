#!/bin/bash
# Installs the NetLoom agent on macOS (hub-only mode) as a launchd daemon.
#
# Requirements: Homebrew's wireguard-tools and bash >= 4 (brew install wireguard-tools bash)
# and Python 3.9+ (Command Line Tools or brew). The dashboard gives the exact command, e.g.:
#
#   curl -fsS --pinnedpubkey 'sha256//...' -k 'https://vpn.example.com:7772/api/v1/client/agent/install/macos' \
#     | sudo bash -s -- --url 'https://vpn.example.com:7772' --enroll-key 'nlek_...' \
#                       --cert-sha256 '<64 hex>' --spki-pin 'sha256//...'
#
# What it does: checks the tools, downloads the agent to /Library/Application Support/NetLoom
# (root only, 700), writes agent.env (600) there and loads /Library/LaunchDaemons/ar.netloom.agent.plist
# (RunAtLoad + KeepAlive). Log: /var/log/netloom-agent.log. --uninstall removes everything.
# Written for macOS's /bin/bash 3.2.
set -euo pipefail

LABEL="ar.netloom.agent"
DIR="/Library/Application Support/NetLoom"
PLIST="/Library/LaunchDaemons/${LABEL}.plist"
LOG="/var/log/netloom-agent.log"

URL="" KEY="" CERT="" SPKI="" UNINSTALL=0
while [ $# -gt 0 ]; do
  case "$1" in
    --url) URL="${2:-}"; shift 2 ;;
    --enroll-key) KEY="${2:-}"; shift 2 ;;
    --cert-sha256) CERT="${2:-}"; shift 2 ;;
    --spki-pin) SPKI="${2:-}"; shift 2 ;;
    --uninstall) UNINSTALL=1; shift ;;
    *) echo "NetLoom: unknown option $1" >&2; exit 2 ;;
  esac
done

fail() { echo "NetLoom: $1" >&2; exit "${2:-1}"; }

if [ "$UNINSTALL" = 1 ]; then
  [ "$(id -u)" = 0 ] || fail "run as root (sudo)."
  launchctl bootout "system/${LABEL}" 2>/dev/null || true
  for wq in /opt/homebrew/bin/wg-quick /usr/local/bin/wg-quick; do
    for d in /opt/homebrew/etc/wireguard /usr/local/etc/wireguard; do
      [ -x "$wq" ] && [ -f "$d/netloom.conf" ] && PATH="$(dirname "$wq"):$PATH" "$wq" down "$d/netloom.conf" 2>/dev/null || true
      rm -f "$d/netloom.conf"
    done
  done
  rm -rf "$DIR" "$PLIST"
  echo "NetLoom agent removed."
  exit 0
fi

# Validate before anything else: these values end up in files and in a launchd job.
RE_URL='^https://([A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(:[0-9]{1,5})?$'
RE_KEY='^nlek_[A-Za-z0-9_-]{8,128}$'
RE_CERT='^[0-9A-Fa-f]{64}$'
RE_SPKI='^sha256//[A-Za-z0-9+/]+={0,2}$'
[[ "$URL" =~ $RE_URL ]] || fail "invalid --url (expected https://host:port)" 2
[[ "$KEY" =~ $RE_KEY ]] || fail "invalid --enroll-key (expected nlek_...)" 2
[ -z "$CERT" ] || [[ "$CERT" =~ $RE_CERT ]] || fail "invalid --cert-sha256 (expected 64 hex characters)" 2
[ -z "$SPKI" ] || [[ "$SPKI" =~ $RE_SPKI ]] || fail "invalid --spki-pin (expected sha256//...)" 2
CERT="$(printf '%s' "$CERT" | tr 'A-F' 'a-f')"

[ "$(uname -s)" = Darwin ] || fail "this installer is for macOS."
[ "$(id -u)" = 0 ] || fail "run as root (sudo)."

if [ -d /opt/homebrew ]; then PREFIX=/opt/homebrew; else PREFIX=/usr/local; fi
[ -x "$PREFIX/bin/wg" ] && [ -x "$PREFIX/bin/wg-quick" ] \
  || fail "wireguard-tools not found in $PREFIX/bin. Install it with: brew install wireguard-tools bash"
"$PREFIX/bin/bash" -c '[ "${BASH_VERSINFO[0]}" -ge 4 ]' 2>/dev/null \
  || fail "wg-quick needs bash 4 or newer from Homebrew: brew install bash"

PY=""
for p in "$PREFIX/bin/python3" /usr/local/bin/python3 /usr/bin/python3; do
  if [ -x "$p" ] && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then PY="$p"; break; fi
done
[ -n "$PY" ] || fail "Python 3.9+ not found. Install it with: xcode-select --install (or brew install python)"

install -d -m 700 "$DIR"
PIN_ARGS=()
[ -n "$SPKI" ] && PIN_ARGS=(--pinnedpubkey "$SPKI" -k)
curl -fsS ${PIN_ARGS[@]+"${PIN_ARGS[@]}"} "$URL/api/v1/client/agent/macos" -o "$DIR/netloom-agent.py"
grep -q NETLOOM_ENROLL_KEY "$DIR/netloom-agent.py" || fail "the download is not the NetLoom agent."
chmod 600 "$DIR/netloom-agent.py"

umask 077
{
  echo "NETLOOM_URL=$URL"
  echo "NETLOOM_ENROLL_KEY=$KEY"
  [ -z "$CERT" ] || echo "NETLOOM_CERT_SHA256=$CERT"
} > "$DIR/agent.env"
chmod 600 "$DIR/agent.env"

umask 022
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>${PY}</string>
    <string>${DIR}/netloom-agent.py</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>${PREFIX}/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>StandardOutPath</key><string>${LOG}</string>
  <key>StandardErrorPath</key><string>${LOG}</string>
</dict>
</plist>
EOF
chown root:wheel "$PLIST"
chmod 644 "$PLIST"

launchctl bootout "system/${LABEL}" 2>/dev/null || true
launchctl bootstrap system "$PLIST"
launchctl enable "system/${LABEL}"
echo "NetLoom agent installed. Log: $LOG"
