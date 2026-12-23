#!/bin/sh
# RuView sensing-server launcher for Home Assistant OS (local add-on).
# Reads the flat add-on options JSON written by Home Assistant to
# /data/options.json (no jq/python needed in the image) and execs the
# official sensing-server binary.
set -eu

OPTIONS="/data/options.json"

# String option: "key": "value"  ->  value
opt() {
    sed -n 's/.*"'"$1"'"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$OPTIONS" | head -n 1
}

# Number / boolean option: "key": 5005  ->  5005
opt_raw() {
    sed -n 's/.*"'"$1"'"[[:space:]]*:[[:space:]]*\([^,}]*\).*/\1/p' "$OPTIONS" | head -n 1 | tr -d ' \t"'
}

API_TOKEN="$(opt api_token)"
UDP_ALLOW="$(opt udp_allow)"
UDP_PORT="$(opt_raw udp_port)"
MQTT_HOST="$(opt mqtt_host)"
MQTT_PORT="$(opt_raw mqtt_port)"
MQTT_USER="$(opt mqtt_username)"
MQTT_PASS="$(opt mqtt_password)"
MQTT_CLIENT_ID="$(opt mqtt_client_id)"
PRIVACY="$(opt_raw privacy_mode)"
LOG_LEVEL="$(opt log_level)"
ALLOWED_HOSTS="$(opt allowed_hosts)"

# The sensing-server refuses plaintext MQTT to any non-localhost host, and this
# add-on runs with host_network: true, so the Mosquitto add-on is reachable on
# 127.0.0.1. Map the HA-internal alias (or an empty value) to 127.0.0.1.
case "$MQTT_HOST" in
    ""|core-mosquitto|mosquitto|localhost) MQTT_HOST="127.0.0.1" ;;
esac

export RUST_LOG="${LOG_LEVEL:-info}"
export MQTT_PASSWORD="$MQTT_PASS"

# Host-header allowlist (SENSING_ALLOWED_HOSTS, comma-separated): without it the
# server answers 421 Misdirected Request to http://<HA-IP>:3000/ui/ because only
# loopback names are accepted by default.
if [ -n "$ALLOWED_HOSTS" ]; then
    export SENSING_ALLOWED_HOSTS="$ALLOWED_HOSTS"
fi

if [ -n "$API_TOKEN" ]; then
    export RUVIEW_API_TOKEN="$API_TOKEN"
else
    export RUVIEW_ALLOW_UNAUTHENTICATED=1
fi

set -- /app/sensing-server \
    --source esp32 \
    --tick-ms 100 \
    --ui-path /app/ui \
    --http-port 3000 \
    --ws-port 3001 \
    --bind-addr 0.0.0.0 \
    --udp-bind 0.0.0.0 \
    --udp-port "${UDP_PORT:-5005}" \
    --udp-allow "${UDP_ALLOW:-192.168.0.0/24}" \
    --data-dir /data \
    --mqtt \
    --mqtt-prefix homeassistant

if [ -n "$MQTT_HOST" ]; then set -- "$@" --mqtt-host "$MQTT_HOST"; fi
if [ -n "$MQTT_PORT" ]; then set -- "$@" --mqtt-port "$MQTT_PORT"; fi
if [ -n "$MQTT_USER" ]; then set -- "$@" --mqtt-username "$MQTT_USER"; fi
if [ -n "$MQTT_CLIENT_ID" ]; then set -- "$@" --mqtt-client-id "$MQTT_CLIENT_ID"; fi
if [ "$PRIVACY" = "true" ]; then set -- "$@" --privacy-mode; fi

echo "[ruview] starting: $*"
exec "$@"
