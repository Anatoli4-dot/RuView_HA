FROM ruvnet/wifi-densepose:latest

USER root

# jq for safe /data/options.json parsing (special chars in passwords/tokens),
# python3 + paho-mqtt for the embedded Node Settings UI (HA Ingress) and
# MQTT LED mode/brightness entities.
RUN apt-get update && apt-get install -y --no-install-recommends \
        jq \
        python3 \
        python3-paho-mqtt \
    && rm -rf /var/lib/apt/lists/*

# Patched sensing-server (same 0.3.5 build, one fix in the MQTT bridge):
# Home Assistant person_count comes from estimated_persons (clamped to 4)
# instead of the pose tracker's persons[] array length, which accumulated
# phantom tracks on a single ESP32 (showed 4-5 people with one occupant).
# Source patch: patches/mqtt-bridge-person-count.patch
#
# Guard by architecture so amd64 builds keep the upstream binary instead of
# crashing with "exec format error".
COPY sensing-server /tmp/sensing-server-aarch64
COPY sensing-server-amd64 /tmp/sensing-server-amd64
RUN ARCH="$(uname -m)" \
    && if [ "$ARCH" = "aarch64" ]; then \
        mv /tmp/sensing-server-aarch64 /app/sensing-server && chmod +x /app/sensing-server; \
        rm -f /tmp/sensing-server-amd64; \
        echo "[build] installed patched aarch64 sensing-server"; \
    elif [ "$ARCH" = "x86_64" ]; then \
        mv /tmp/sensing-server-amd64 /app/sensing-server && chmod +x /app/sensing-server; \
        rm -f /tmp/sensing-server-aarch64; \
        echo "[build] installed patched x86_64 (amd64) sensing-server"; \
    else \
        echo "[build] WARN: keeping upstream sensing-server for $ARCH"; \
        rm -f /tmp/sensing-server-aarch64 /tmp/sensing-server-amd64; \
    fi

COPY node_ui /app/node_ui
COPY run.sh /run.sh
RUN chmod +x /run.sh /app/node_ui/server.py

# Replace the image entrypoint: run.sh launches node_ui (Ingress + MQTT LED)
# and the sensing-server binary.
ENTRYPOINT []
CMD ["/run.sh"]
