#!/bin/sh
# RuView sensing-server + Node Settings UI (HA Ingress & MQTT LED) launcher.
# Reads add-on options from /data/options.json using jq (safe for special
# characters in passwords and tokens).
set -eu

OPTIONS="/data/options.json"

if [ ! -f "$OPTIONS" ]; then
    echo "[ruview] WARN: $OPTIONS not found, using defaults"
    OPTIONS="/dev/null"
fi

opt() {
    jq -r --arg k "$1" 'if has($k) and .[$k] != null then (.[$k] | tostring) else "" end' "$OPTIONS" 2>/dev/null || echo ""
}

API_TOKEN="$(opt api_token)"
UDP_ALLOW="$(opt udp_allow)"
UDP_PORT="$(opt udp_port)"
MQTT_HOST="$(opt mqtt_host)"
MQTT_PORT="$(opt mqtt_port)"
MQTT_USER="$(opt mqtt_username)"
MQTT_PASS="$(opt mqtt_password)"
MQTT_CLIENT_ID="$(opt mqtt_client_id)"
PRIVACY="$(opt privacy_mode)"
LOG_LEVEL="$(opt log_level)"
ALLOWED_HOSTS="$(opt allowed_hosts)"
NODE_IP="$(opt node_ip)"
OTA_PSK="$(opt ota_psk)"
NODE_MQTT_LED="$(opt node_mqtt_led)"
AUTO_CALIBRATE="$(opt auto_calibrate)"
AUTO_CALIBRATE_IDLE="$(opt auto_calibrate_idle_seconds)"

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
    echo "[ruview] WARN: api_token is empty — enabling RUVIEW_ALLOW_UNAUTHENTICATED=1 on port 3000"
    export RUVIEW_ALLOW_UNAUTHENTICATED=1
fi

# Start the embedded Node Settings UI (HA Ingress on port 8099) and optional
# MQTT LED mode/brightness entities.
NODE_UI_PID=""
cleanup() {
    if [ -n "$NODE_UI_PID" ] && kill -0 "$NODE_UI_PID" 2>/dev/null; then
        kill "$NODE_UI_PID" 2>/dev/null || true
        wait "$NODE_UI_PID" 2>/dev/null || true
    fi
}
trap cleanup INT TERM EXIT

if [ -f /app/node_ui/server.py ]; then
    export RUVIEW_NODE_IP="${NODE_IP:-192.168.0.53}"
    export RUVIEW_OTA_PSK="$OTA_PSK"
    export RUVIEW_NODE_UI_BIND="0.0.0.0"
    export RUVIEW_NODE_UI_PORT="8099"
    export MQTT_HOST="$MQTT_HOST"
    export MQTT_PORT="${MQTT_PORT:-1883}"
    export MQTT_USERNAME="$MQTT_USER"
    export MQTT_PREFIX="homeassistant"
    export RUVIEW_NODE_MQTT_LED="${NODE_MQTT_LED:-true}"
    export RUVIEW_AUTO_CALIBRATE="${AUTO_CALIBRATE:-true}"
    export RUVIEW_AUTO_CALIBRATE_IDLE_SECONDS="${AUTO_CALIBRATE_IDLE:-180}"
    python3 /app/node_ui/server.py \
        --node "${NODE_IP:-192.168.0.53}" \
        --bind 0.0.0.0 \
        --port 8099 &
    NODE_UI_PID=$!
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
"$@" &
SERVER_PID=$!
wait "$SERVER_PID"
