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

# Both architectures use the same server patches under patches/:
# mqtt-bridge-person-count.patch and csi-recovery-presence.patch.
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
