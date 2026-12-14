#!/usr/bin/env bash
# Two-node active/passive smoke test on PostgreSQL (docker-compose.ha-test.yml).
#
#   scripts/ha_smoke.sh                 # build, run, always tear down
#   HA_KEEP=1 scripts/ha_smoke.sh       # leave the stack running for inspection
#   HA_NO_BUILD=1 scripts/ha_smoke.sh   # reuse the netloom-ha-test image
#
# Checks: both nodes serve the API, exactly one is leader (PostgreSQL advisory lock),
# killing the leader hands the lock to the other within HA_TAKEOVER_TIMEOUT seconds,
# a session created on one node works on the other, and the killed node comes back passive.
set -euo pipefail

cd "$(dirname "$0")/.."
COMPOSE=(docker compose -f docker-compose.ha-test.yml)
PORT_A=${HA_PORT_A:-17901}
PORT_B=${HA_PORT_B:-17902}
TAKEOVER_TIMEOUT=${HA_TAKEOVER_TIMEOUT:-30}
START_TIMEOUT=${HA_START_TIMEOUT:-180}
ADMIN_PW=ha-smoke-Admin-pw-1
export HA_PORT_A=$PORT_A HA_PORT_B=$PORT_B

COOKIES=$(mktemp)
cleanup() {
  rc=$?
  rm -f "$COOKIES"
  if [ "$rc" -ne 0 ]; then
    echo "---- logs (last 40 lines per node) ----"
    "${COMPOSE[@]}" logs --tail 40 node-a node-b 2>/dev/null || true
  fi
  if [ -z "${HA_KEEP:-}" ]; then
    "${COMPOSE[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
  fi
  if [ "$rc" -eq 0 ]; then echo "HA SMOKE: PASS"; else echo "HA SMOKE: FAIL"; fi
  exit "$rc"
}
trap cleanup EXIT

fail() { echo "FAIL: $*" >&2; exit 1; }
url() { [ "$1" = a ] && echo "http://127.0.0.1:$PORT_A" || echo "http://127.0.0.1:$PORT_B"; }
# Prints true/false (leader), or nothing if the node does not answer.
leader_of() {
  curl -fsS -m 3 "$(url "$1")/api/system/health" 2>/dev/null \
    | python3 -c 'import json,sys; print(str(json.load(sys.stdin).get("leader")).lower())' 2>/dev/null || true
}
wait_for() {  # wait_for <seconds> <description> <command...>
  local secs=$1 what=$2; shift 2
  local deadline=$((SECONDS + secs))
  until "$@"; do
    [ $SECONDS -ge $deadline ] && fail "timeout after ${secs}s waiting for: $what"
    sleep 1
  done
}
answers() { [ -n "$(leader_of "$1")" ]; }
exactly_one_leader() {
  local a b; a=$(leader_of a); b=$(leader_of b)
  { [ "$a" = true ] && [ "$b" = false ]; } || { [ "$a" = false ] && [ "$b" = true ]; }
}

echo "==> Starting postgres + node-a + node-b"
"${COMPOSE[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
[ -n "${HA_NO_BUILD:-}" ] || "${COMPOSE[@]}" build node-a
# Both nodes start at the same moment on an empty database: migrations and first-start
# seeding must serialize (advisory locks), or one node crashes / two keypairs appear.
"${COMPOSE[@]}" up -d --no-build

wait_for "$START_TIMEOUT" "node-a answering" answers a
wait_for "$START_TIMEOUT" "node-b answering" answers b
echo "    both nodes answer /api/system/health"
seeded=$("${COMPOSE[@]}" exec -T postgres psql -U netloom -d netloom -tAc \
  "SELECT (SELECT count(*) FROM server_config) || ' ' || (SELECT count(*) FROM users WHERE username = 'admin')")
[ "$seeded" = "1 1" ] || fail "first-start seeding raced: server_config/admin rows = $seeded (expected 1 1)"
echo "    one server_config and one admin row (seeding serialized)"

wait_for 30 "exactly one leader" exactly_one_leader
if [ "$(leader_of a)" = true ]; then LEADER=a; OTHER=b; else LEADER=b; OTHER=a; fi
echo "    leader: node-$LEADER, passive: node-$OTHER"
# Stays that way (no flapping) for a few checks.
for _ in 1 2 3 4 5; do sleep 1; exactly_one_leader || fail "leadership flapped"; done

echo "==> API on both nodes (login on the leader, use the session on the passive node)"
code=$(curl -s -o /dev/null -w '%{http_code}' -c "$COOKIES" -H 'Content-Type: application/json' \
  -d "{\"username\":\"admin\",\"password\":\"$ADMIN_PW\"}" "$(url $LEADER)/api/auth/login")
[ "$code" = 200 ] || fail "login on node-$LEADER returned $code"
for n in a b; do
  code=$(curl -s -o /dev/null -w '%{http_code}' -b "$COOKIES" "$(url $n)/api/auth/me")
  [ "$code" = 200 ] || fail "/api/auth/me on node-$n returned $code"
done
echo "    login + /api/auth/me OK on both nodes"

echo "==> Killing the leader (node-$LEADER)"
"${COMPOSE[@]}" kill -s KILL "node-$LEADER" >/dev/null
start=$SECONDS
wait_for "$TAKEOVER_TIMEOUT" "node-$OTHER to take over" sh -c "[ \"\$(curl -fsS -m 3 $(url $OTHER)/api/system/health | python3 -c 'import json,sys; print(json.load(sys.stdin)[\"leader\"])')\" = True ]"
echo "    node-$OTHER is leader after $((SECONDS - start))s (limit ${TAKEOVER_TIMEOUT}s)"
code=$(curl -s -o /dev/null -w '%{http_code}' -b "$COOKIES" "$(url $OTHER)/api/auth/me")
[ "$code" = 200 ] || fail "/api/auth/me on the new leader returned $code"

echo "==> Restarting node-$LEADER: it must come back passive"
"${COMPOSE[@]}" start "node-$LEADER" >/dev/null
wait_for "$START_TIMEOUT" "node-$LEADER answering again" answers "$LEADER"
sleep 5
[ "$(leader_of "$LEADER")" = false ] || fail "restarted node-$LEADER should be passive"
[ "$(leader_of "$OTHER")" = true ] || fail "node-$OTHER should still be leader"
echo "    node-$LEADER passive, node-$OTHER still leader"
