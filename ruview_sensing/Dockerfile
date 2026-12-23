FROM ruvnet/wifi-densepose:latest

USER root

# Patched sensing-server (same 0.3.5 build, one fix in the MQTT bridge):
# Home Assistant person_count comes from estimated_persons (clamped to 4)
# instead of the pose tracker's persons[] array length, which accumulated
# phantom tracks on a single ESP32 (showed 4-5 people with one occupant).
# Source patch: ha-addon/patches/mqtt-bridge-person-count.patch
COPY sensing-server /app/sensing-server
RUN chmod +x /app/sensing-server

COPY run.sh /run.sh
RUN chmod +x /run.sh

# Replace the image entrypoint: run.sh builds the full argument list itself
ENTRYPOINT []
CMD ["/run.sh"]
