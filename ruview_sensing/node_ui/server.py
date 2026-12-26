#!/usr/bin/env python3
"""Web UI & optional MQTT LED bridge for RuView ESP32 node settings.

Works in two modes:
1. Inside the Home Assistant add-on (via HA Ingress on 0.0.0.0:8099), reading
   RUVIEW_NODE_IP, RUVIEW_OTA_PSK and MQTT_* from environment variables.
2. Standalone on a Mac/PC (stdlib only unless MQTT is enabled), reading the
   OTA PSK from ~/.ruview-ota-psk (or RUVIEW_OTA_PSK_FILE / --psk-file).

Proxies authenticated requests to the ESP32 node's HTTP API on port 8032:
    GET  api/info     -> local server info (node_ip, psk_configured, mqtt)
    GET  api/status   -> node GET  /ota/status   (no auth)
    GET  api/config   -> node GET  /config       (Bearer <ota-psk>)
    POST api/config   -> node POST /config       (Bearer <ota-psk>)

The OTA PSK is never sent to the browser.

When MQTT_HOST is set (and paho-mqtt is installed) together with node_ip and
ota_psk, a background thread publishes Home Assistant MQTT auto-discovery
entities for the node's onboard WS2812 LED:
    - select: led_mode (off / steady / flicker)
    - number: led_brightness (0..100 %)
so LED brightness and mode can be controlled from HA dashboards & automations.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
NODE_HTTP_PORT = 8032

MODE_INT_TO_NAME = {0: "off", 1: "steady", 2: "flicker"}
MODE_NAME_TO_INT = {v: k for k, v in MODE_INT_TO_NAME.items()}


def is_valid_psk(value):
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(c in "0123456789abcdefABCDEF" for c in value)
    )


def load_psk(env_value, psk_file):
    """Return valid 64-hex PSK string, or None if not configured."""
    if env_value:
        val = env_value.strip()
        if is_valid_psk(val):
            return val
        sys.stderr.write("[node-ui] WARN: RUVIEW_OTA_PSK must be 64 hex chars; ignoring\n")
        return None
    if not psk_file:
        return None
    p = Path(psk_file).expanduser()
    try:
        val = p.read_text().strip()
    except OSError:
        return None
    if not is_valid_psk(val):
        sys.stderr.write(f"[node-ui] WARN: OTA PSK file {p} must contain 64 hex chars\n")
        return None
    return val


def node_request(node, psk, method, path, body=None, timeout=25):
    """Returns (http_status, body_bytes, error_text_or_None)."""
    if not node:
        return 400, b"", "node_ip is not configured"
    url = f"http://{node}:{NODE_HTTP_PORT}{path}"
    data = body if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if psk:
        req.add_header("Authorization", "Bearer " + psk)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), None
    except urllib.error.HTTPError as e:
        return e.code, e.read(), None
    except Exception as e:  # noqa: BLE001 - report to UI, never crash
        return 502, b"", str(e)


class MqttLedBridge:
    """Publishes HA MQTT auto-discovery for ESP32 LED mode and brightness."""

    def __init__(self, node, psk, host, port, username, password, prefix="homeassistant",
                 client_id_prefix="ruview-node"):
        self.node = node
        self.psk = psk
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.prefix = prefix.rstrip("/")
        safe_ip = re.sub(r"[^a-zA-Z0-9]+", "_", node).strip("_") or "node"
        self.dev_id = f"{client_id_prefix}_{safe_ip}"
        self.base = f"{self.prefix}/ruview_node/{self.dev_id}"
        self.avail_topic = f"{self.base}/availability"
        self.mode_state_topic = f"{self.base}/led_mode/state"
        self.mode_cmd_topic = f"{self.base}/led_mode/set"
        self.br_state_topic = f"{self.base}/led_brightness/state"
        self.br_cmd_topic = f"{self.base}/led_brightness/set"
        self.reboot_cmd_topic = f"{self.base}/reboot/press"
        self.client = None
        self.stop_event = threading.Event()
        self.poll_event = threading.Event()
        self.lock = threading.Lock()
        self.last_err = None
        self.enabled = False

    def start(self):
        if not (self.node and self.psk and self.host):
            return False
        try:
            import paho.mqtt.client as mqtt  # type: ignore
        except ImportError:
            sys.stderr.write("[node-ui] MQTT LED bridge disabled: paho-mqtt not installed\n")
            return False

        try:
            self.client = mqtt.Client(client_id=f"{self.dev_id}_ui", clean_session=True)
        except TypeError:
            # paho-mqtt v2 API
            self.client = mqtt.Client(
                mqtt.CallbackAPIVersion.VERSION1,
                client_id=f"{self.dev_id}_ui",
                clean_session=True,
            )

        if self.username:
            self.client.username_pw_set(self.username, self.password or "")
        self.client.will_set(self.avail_topic, "offline", qos=1, retain=True)
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message

        t = threading.Thread(target=self._run_loop, name="mqtt-led-bridge", daemon=True)
        t.start()
        self.enabled = True
        return True

    def stop(self):
        self.stop_event.set()
        self.poll_event.set()
        if self.client is not None:
            try:
                self.client.publish(self.avail_topic, "offline", qos=1, retain=True)
                self.client.loop_stop()
                self.client.disconnect()
            except Exception:  # noqa: BLE001
                pass

    def _run_loop(self):
        connected = False
        while not self.stop_event.is_set():
            if not connected:
                try:
                    self.client.connect(self.host, self.port, keepalive=60)
                    self.client.loop_start()
                    connected = True
                    sys.stderr.write(
                        f"[node-ui] MQTT LED bridge connected -> {self.host}:{self.port} ({self.node})\n"
                    )
                except Exception as e:  # noqa: BLE001
                    sys.stderr.write(f"[node-ui] MQTT LED bridge connect error: {e}\n")
                    self.stop_event.wait(10)
                    continue
            self.poll_and_publish()
            self.poll_event.wait(30)
            self.poll_event.clear()

    def _on_connect(self, client, userdata, flags, rc):
        if rc != 0:
            sys.stderr.write(f"[node-ui] MQTT LED bridge refused connection rc={rc}\n")
            return
        self._publish_discovery(client)
        client.subscribe([
            (self.mode_cmd_topic, 1),
            (self.br_cmd_topic, 1),
            (self.reboot_cmd_topic, 1),
        ])
        # Trigger an immediate poll from the worker thread (do not block Paho loop).
        self.poll_event.set()

    def _publish_discovery(self, client):
        device = {
            "identifiers": [self.dev_id],
            "name": f"RuView Node Settings ({self.node})",
            "manufacturer": "RuView",
            "model": "ESP32-S3 CSI Node",
        }
        select_cfg = {
            "name": "LED Mode",
            "unique_id": f"{self.dev_id}_led_mode",
            "object_id": f"{self.dev_id}_led_mode",
            "options": ["off", "steady", "flicker"],
            "state_topic": self.mode_state_topic,
            "command_topic": self.mode_cmd_topic,
            "availability_topic": self.avail_topic,
            "icon": "mdi:led-variant-on",
            "entity_category": "config",
            "device": device,
        }
        num_cfg = {
            "name": "LED Brightness",
            "unique_id": f"{self.dev_id}_led_brightness",
            "object_id": f"{self.dev_id}_led_brightness",
            "min": 0,
            "max": 100,
            "step": 1,
            "unit_of_measurement": "%",
            "mode": "slider",
            "state_topic": self.br_state_topic,
            "command_topic": self.br_cmd_topic,
            "availability_topic": self.avail_topic,
            "icon": "mdi:brightness-6",
            "entity_category": "config",
            "device": device,
        }
        client.publish(
            f"{self.prefix}/select/{self.dev_id}/led_mode/config",
            json.dumps(select_cfg),
            qos=1,
            retain=True,
        )
        reboot_cfg = {
            "name": "Reboot Node",
            "unique_id": f"{self.dev_id}_reboot",
            "object_id": f"{self.dev_id}_reboot",
            "command_topic": self.reboot_cmd_topic,
            "availability_topic": self.avail_topic,
            "device_class": "restart",
            "entity_category": "config",
            "icon": "mdi:restart",
            "device": device,
        }
        client.publish(
            f"{self.prefix}/number/{self.dev_id}/led_brightness/config",
            json.dumps(num_cfg),
            qos=1,
            retain=True,
        )
        client.publish(
            f"{self.prefix}/button/{self.dev_id}/reboot/config",
            json.dumps(reboot_cfg),
            qos=1,
            retain=True,
        )

    def _on_message(self, client, userdata, msg):
        payload = msg.payload.decode("utf-8", "replace").strip()
        if msg.topic == self.mode_cmd_topic:
            if payload not in MODE_NAME_TO_INT:
                sys.stderr.write(f"[node-ui] Ignoring unknown led_mode: {payload!r}\n")
                return
            st, _, err = node_request(
                self.node,
                self.psk,
                "POST",
                "/config",
                json.dumps({"led_mode": MODE_NAME_TO_INT[payload]}).encode("utf-8"),
                timeout=10,
            )
            if not err and st < 400:
                client.publish(self.mode_state_topic, payload, qos=1, retain=True)
            else:
                sys.stderr.write(f"[node-ui] Failed to set led_mode={payload}: status={st} err={err}\n")
        elif msg.topic == self.br_cmd_topic:
            try:
                val = int(round(float(payload)))
            except ValueError:
                return
            val = max(0, min(100, val))
            st, _, err = node_request(
                self.node,
                self.psk,
                "POST",
                "/config",
                json.dumps({"led_brightness": val}).encode("utf-8"),
                timeout=10,
            )
            if not err and st < 400:
                client.publish(self.br_state_topic, str(val), qos=1, retain=True)
            else:
                sys.stderr.write(f"[node-ui] Failed to set led_brightness={val}: status={st} err={err}\n")
        elif msg.topic == self.reboot_cmd_topic:
            st, _, err = node_request(
                self.node,
                self.psk,
                "POST",
                "/config",
                json.dumps({"reboot": True}).encode("utf-8"),
                timeout=10,
            )
            if not err and st < 400:
                sys.stderr.write(f"[node-ui] Reboot requested for node {self.node}\n")
            else:
                sys.stderr.write(f"[node-ui] Reboot request failed ({self.node}): status={st} err={err}\n")

    def notify_config_update(self, cfg_dict):
        """Immediately push LED state to MQTT after a Web UI change."""
        if not self.client or not isinstance(cfg_dict, dict):
            return
        try:
            if "led_mode" in cfg_dict and cfg_dict["led_mode"] is not None:
                name = MODE_INT_TO_NAME.get(int(cfg_dict["led_mode"]))
                if name:
                    self.client.publish(self.mode_state_topic, name, qos=1, retain=True)
            if "led_brightness" in cfg_dict and cfg_dict["led_brightness"] is not None:
                self.client.publish(
                    self.br_state_topic, str(int(cfg_dict["led_brightness"])), qos=1, retain=True
                )
        except Exception:  # noqa: BLE001
            pass

    def _log_poll_err(self, msg):
        if msg != self.last_err:
            self.last_err = msg
            sys.stderr.write(f"[node-ui] MQTT LED poll failed ({self.node}:{NODE_HTTP_PORT}): {msg}\n")

    def poll_and_publish(self):
        if not self.client:
            return
        with self.lock:
            st, body, err = node_request(self.node, self.psk, "GET", "/config", timeout=8)
            if err:
                self._log_poll_err(err)
                self.client.publish(self.avail_topic, "offline", qos=1, retain=True)
                return
            if st >= 400:
                snippet = body.decode("utf-8", "replace").strip()[:160]
                self._log_poll_err(f"HTTP {st} {snippet}")
                self.client.publish(self.avail_topic, "offline", qos=1, retain=True)
                return
            try:
                data = json.loads(body.decode("utf-8") or "{}")
                cfg = data.get("config", data)
            except Exception as e:  # noqa: BLE001
                self._log_poll_err(f"bad JSON: {e}")
                self.client.publish(self.avail_topic, "offline", qos=1, retain=True)
                return
            if self.last_err is not None:
                sys.stderr.write(f"[node-ui] MQTT LED poll recovered ({self.node}:{NODE_HTTP_PORT})\n")
                self.last_err = None
            self.client.publish(self.avail_topic, "online", qos=1, retain=True)
            mode_val = cfg.get("led_mode")
            mode_val = 2 if mode_val is None else int(mode_val)
            br_val = cfg.get("led_brightness")
            br_val = 100 if br_val is None else int(br_val)
            if mode_val in MODE_INT_TO_NAME:
                self.client.publish(self.mode_state_topic, MODE_INT_TO_NAME[mode_val], qos=1, retain=True)
            self.client.publish(self.br_state_topic, str(br_val), qos=1, retain=True)


class RoomCountBridge:
    """Architecture-independent MQTT publisher for honest room person count.

    Upstream unpatched sensing-server (used on x86_64/amd64) publishes
    `persons[].len()` to Home Assistant, which counts stale pose-tracker
    ghosts (4-6+ with one person). This bridge polls the local server's
    `/api/v1/sensing/latest` endpoint and publishes `estimated_persons`
    (clamped to 0..4, forced to 0 when presence is false) to Home Assistant.
    """

    MAX_PERSONS = 4

    def __init__(self, api_url, api_token, host, port, username, password,
                 prefix="homeassistant", dev_id="ruview_room_occupancy",
                 poll_interval=1.0):
        self.api_url = api_url
        self.api_token = api_token
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.prefix = prefix.rstrip("/")
        self.dev_id = dev_id
        self.poll_interval = poll_interval
        self.base = f"{self.prefix}/ruview_room/{self.dev_id}"
        self.avail_topic = f"{self.base}/availability"
        self.count_state_topic = f"{self.base}/estimated_persons/state"
        self.presence_state_topic = f"{self.base}/presence/state"
        self.client = None
        self.stop_event = threading.Event()
        self.last_err = None
        self.last_count = None
        self.last_presence = None
        self.last_publish_ts = 0.0
        self.enabled = False

    def start(self):
        if not self.host:
            return False
        try:
            import paho.mqtt.client as mqtt  # type: ignore
        except ImportError:
            sys.stderr.write("[node-ui] RoomCountBridge disabled: paho-mqtt not installed\n")
            return False

        try:
            self.client = mqtt.Client(client_id=f"{self.dev_id}_bridge", clean_session=True)
        except TypeError:
            self.client = mqtt.Client(
                mqtt.CallbackAPIVersion.VERSION1,
                client_id=f"{self.dev_id}_bridge",
                clean_session=True,
            )
        if self.username:
            self.client.username_pw_set(self.username, self.password or "")
        self.client.will_set(self.avail_topic, "offline", qos=1, retain=True)
        self.client.on_connect = self._on_connect

        t = threading.Thread(target=self._run_loop, name="room-count-bridge", daemon=True)
        t.start()
        self.enabled = True
        return True

    def stop(self):
        self.stop_event.set()
        if self.client is not None:
            try:
                self.client.publish(self.avail_topic, "offline", qos=1, retain=True)
                self.client.loop_stop()
                self.client.disconnect()
            except Exception:  # noqa: BLE001
                pass

    def _on_connect(self, client, userdata, flags, rc):
        if rc != 0:
            sys.stderr.write(f"[node-ui] RoomCountBridge MQTT refused rc={rc}\n")
            return
        device = {
            "identifiers": [self.dev_id],
            "name": "RuView Room Occupancy",
            "manufacturer": "RuView",
            "model": "Sensing Server (estimated_persons)",
        }
        count_cfg = {
            "name": "Estimated Persons",
            "unique_id": f"{self.dev_id}_estimated_persons",
            "object_id": f"{self.dev_id}_estimated_persons",
            "state_topic": self.count_state_topic,
            "availability_topic": self.avail_topic,
            "unit_of_measurement": "persons",
            "state_class": "measurement",
            "icon": "mdi:account-group",
            "device": device,
        }
        pres_cfg = {
            "name": "Room Presence",
            "unique_id": f"{self.dev_id}_presence",
            "object_id": f"{self.dev_id}_presence",
            "state_topic": self.presence_state_topic,
            "availability_topic": self.avail_topic,
            "device_class": "occupancy",
            "payload_on": "ON",
            "payload_off": "OFF",
            "device": device,
        }
        client.publish(
            f"{self.prefix}/sensor/{self.dev_id}/estimated_persons/config",
            json.dumps(count_cfg),
            qos=1,
            retain=True,
        )
        client.publish(
            f"{self.prefix}/binary_sensor/{self.dev_id}/presence/config",
            json.dumps(pres_cfg),
            qos=1,
            retain=True,
        )
        self.last_count = None
        self.last_presence = None

    def _log_err(self, msg):
        if msg != self.last_err:
            self.last_err = msg
            sys.stderr.write(f"[node-ui] RoomCountBridge poll failed: {msg}\n")

    def _extract_values(self, data):
        cls = data.get("classification") if isinstance(data.get("classification"), dict) else {}
        presence = cls.get("presence")
        if presence is False:
            return 0, False
        raw_est = data.get("estimated_persons")
        if raw_est is not None:
            try:
                count = int(raw_est)
            except (TypeError, ValueError):
                count = 0
        elif isinstance(data.get("persons"), list):
            count = len(data["persons"])
        else:
            count = 0
        count = max(0, min(self.MAX_PERSONS, count))
        is_present = bool(presence) if presence is not None else (count > 0)
        return count, is_present

    def _fetch_latest(self):
        req = urllib.request.Request(self.api_url, method="GET")
        if self.api_token:
            req.add_header("Authorization", "Bearer " + self.api_token)
        with urllib.request.urlopen(req, timeout=4) as r:
            return json.loads(r.read().decode("utf-8") or "{}")

    def _run_loop(self):
        connected = False
        while not self.stop_event.is_set():
            if not connected:
                try:
                    self.client.connect(self.host, self.port, keepalive=60)
                    self.client.loop_start()
                    connected = True
                    sys.stderr.write(
                        f"[node-ui] RoomCountBridge connected -> {self.host}:{self.port} ({self.api_url})\n"
                    )
                except Exception as e:  # noqa: BLE001
                    self._log_err(f"MQTT connect: {e}")
                    self.stop_event.wait(5)
                    continue
            try:
                data = self._fetch_latest()
                count, present = self._extract_values(data)
                if self.last_err is not None:
                    sys.stderr.write("[node-ui] RoomCountBridge recovered\n")
                    self.last_err = None
                now = time.monotonic()
                pres_str = "ON" if present else "OFF"
                if (
                    count != self.last_count
                    or pres_str != self.last_presence
                    or (now - self.last_publish_ts) >= 30.0
                ):
                    self.client.publish(self.avail_topic, "online", qos=1, retain=True)
                    self.client.publish(self.count_state_topic, str(count), qos=1, retain=True)
                    self.client.publish(self.presence_state_topic, pres_str, qos=1, retain=True)
                    self.last_count = count
                    self.last_presence = pres_str
                    self.last_publish_ts = now
            except Exception as e:  # noqa: BLE001
                self._log_err(str(e))
                if self.last_publish_ts > 0:
                    self.client.publish(self.avail_topic, "offline", qos=1, retain=True)
                    self.last_publish_ts = 0.0
                    self.last_count = None
                    self.last_presence = None
            self.stop_event.wait(self.poll_interval)


def server_request(base_url, api_token, method, path, body=None, timeout=8):
    """Call the local sensing-server HTTP API (default http://127.0.0.1:3000)."""
    url = base_url.rstrip("/") + path
    data = json.dumps(body).encode("utf-8") if body is not None else (b"{}" if method == "POST" else None)
    req = urllib.request.Request(url, data=data, method=method)
    if api_token:
        req.add_header("Authorization", "Bearer " + api_token)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), None
    except urllib.error.HTTPError as e:
        return e.code, e.read(), None
    except Exception as e:  # noqa: BLE001
        return 502, b"", str(e)


def parse_json_or_error(status, body):
    text = body.decode("utf-8", "replace").strip()
    try:
        obj = json.loads(text or "{}")
        if isinstance(obj, dict):
            return obj
        return {"data": obj}
    except Exception:  # noqa: BLE001
        return {"success": False, "error": f"HTTP {status}: {text[:240]}"}


def build_calibration_start_body(base_url, api_token):
    st, body, err = server_request(base_url, api_token, "GET", "/api/v1/nodes")
    node_ids = []
    if not err and st < 400:
        data = parse_json_or_error(st, body)
        nodes = data.get("nodes") if isinstance(data.get("nodes"), list) else []
        for n in nodes:
            if isinstance(n, dict) and n.get("node_id") is not None:
                try:
                    node_ids.append(int(n["node_id"]))
                except (TypeError, ValueError):
                    pass
    node_ids = sorted(set(i for i in node_ids if 0 <= i <= 255))[:16]
    if not node_ids:
        node_ids = [1]
    digest = hashlib.sha256(
        f"ruview-ha-room-binding:{','.join(str(i) for i in node_ids)}".encode("utf-8")
    ).hexdigest()
    return {"binding_digest": digest, "source_node_ids": node_ids}


def build_calibration_identity_body(base_url, api_token, status=None):
    if status is None:
        st, body, err = server_request(base_url, api_token, "GET", "/api/v1/calibration/status")
        if err or st >= 400:
            return None, f"cannot read calibration status (HTTP {st}: {err or body.decode('utf-8', 'replace')[:120]})"
        status = parse_json_or_error(st, body)
    boot_epoch = status.get("boot_epoch")
    if not boot_epoch:
        return None, "calibration status missing boot_epoch"
    req = {"boot_epoch": boot_epoch}
    if status.get("session_id") is not None:
        req["session_id"] = status["session_id"]
    if status.get("binding_digest") is not None:
        req["binding_digest"] = status["binding_digest"]
    if isinstance(status.get("source_node_ids"), list) and status["source_node_ids"]:
        req["source_node_ids"] = status["source_node_ids"]
    return req, None


class AutoCalibrator:
    """Automatically starts, cancels on occupancy, and finalizes empty-room calibration."""

    def __init__(self, base_url, api_token, idle_seconds=180, poll_interval=5.0):
        self.base_url = base_url
        self.api_token = api_token
        self.idle_seconds = max(30, int(idle_seconds))
        self.poll_interval = poll_interval
        self.stop_event = threading.Event()
        self._lock = threading.Lock()
        self.empty_since = None
        self.cooldown_until = 0.0
        self.phase = "starting"
        self.last_event = ""
        self.empty_for_s = 0
        self.enabled = False
        self.auto_started = False
        self.auto_session_id = None

    def mark_manual_start(self):
        with self._lock:
            self.auto_started = False
            self.auto_session_id = None
            self.empty_since = None
            self.empty_for_s = 0
            self.phase = "manual"
        self._log("manual calibration started; auto-cancel paused")

    def clear_session(self):
        with self._lock:
            self.auto_started = False
            self.auto_session_id = None
            self.empty_since = None
            self.empty_for_s = 0

    def snapshot(self):
        return {
            "enabled": self.enabled,
            "phase": self.phase,
            "empty_for_s": int(self.empty_for_s),
            "idle_target_s": self.idle_seconds,
            "last_event": self.last_event,
        }

    def start(self):
        t = threading.Thread(target=self._run_loop, name="auto-calibrator", daemon=True)
        t.start()
        self.enabled = True
        sys.stderr.write(
            f"[node-ui] AutoCalibrator enabled (idle_target={self.idle_seconds}s)\n"
        )
        return True

    def stop(self):
        self.stop_event.set()

    def _log(self, msg):
        if msg != self.last_event:
            self.last_event = msg
            sys.stderr.write(f"[node-ui] AutoCalibrator: {msg}\n")

    def _get_presence(self):
        st, body, err = server_request(self.base_url, self.api_token, "GET", "/api/v1/sensing/latest")
        if err or st >= 400:
            return None
        data = parse_json_or_error(st, body)
        cls = data.get("classification") if isinstance(data.get("classification"), dict) else {}
        pres = cls.get("presence")
        return pres if isinstance(pres, bool) else None

    def step(self, now=None):
        now = time.monotonic() if now is None else now
        if now < self.cooldown_until:
            return

        st, body, err = server_request(
            self.base_url, self.api_token, "GET", "/api/v1/calibration/status"
        )
        if err or st >= 400:
            self.phase = "server_unreachable"
            return
        cal = parse_json_or_error(st, body)
        status = str(cal.get("status") or "none").lower()
        gb = cal.get("grid_binding") if isinstance(cal.get("grid_binding"), dict) else {}
        grid_stale = gb.get("status") == "stale"
        seq_faults = (
            cal.get("sequence_fault_node_ids")
            if isinstance(cal.get("sequence_fault_node_ids"), list)
            else []
        )

        presence = self._get_presence()

        if status == "fresh":
            self.clear_session()
            self.phase = "fresh"
            return

        if status == "stale":
            # Between 12h and 24h the baseline is still usable; wait for 24h expiry
            # (or a manual reset) instead of wiping a working calibration.
            self.clear_session()
            self.phase = "stale"
            return

        if status == "collecting":
            session_id = cal.get("session_id")
            with self._lock:
                is_auto = self.auto_started and (
                    self.auto_session_id is None
                    or session_id is None
                    or session_id == self.auto_session_id
                )
                if is_auto and self.auto_session_id is None and session_id is not None:
                    self.auto_session_id = session_id
            if not is_auto:
                self.phase = "manual"
                self.empty_since = None
                self.empty_for_s = 0
                return
            self.phase = "collecting"
            if seq_faults:
                req, _ = build_calibration_identity_body(self.base_url, self.api_token, cal)
                if req:
                    server_request(self.base_url, self.api_token, "POST", "/api/v1/calibration/reset", req)
                self.clear_session()
                self.cooldown_until = now + 30
                self._log(f"reset faulted collecting session (sequence_fault_node_ids={seq_faults})")
                return
            if presence is True:
                req, _ = build_calibration_identity_body(self.base_url, self.api_token, cal)
                if req:
                    server_request(self.base_url, self.api_token, "POST", "/api/v1/calibration/cancel", req)
                self.clear_session()
                self.phase = "waiting_empty"
                self._log("cancelled collecting because presence detected")
                return
            fc = int(cal.get("frame_count") or 0)
            mf = int(cal.get("min_frames") or 0)
            el = float(cal.get("elapsed_s") or 0.0)
            md = float(cal.get("min_duration_s") or 0.0)
            if mf > 0 and md > 0 and fc >= mf and el >= md:
                req, _ = build_calibration_identity_body(self.base_url, self.api_token, cal)
                if req:
                    sst, sbody, serr = server_request(
                        self.base_url, self.api_token, "POST", "/api/v1/calibration/stop", req
                    )
                    res = parse_json_or_error(sst, sbody)
                    if not serr and sst < 400 and res.get("success") is not False:
                        self.clear_session()
                        self.phase = "fresh"
                        self._log(f"completed calibration ({fc} frames, {int(el)}s)")
                        return
                    self.cooldown_until = now + 30
                    self._log(f"stop failed: {serr or res.get('error') or sst}")
            return

        # Only start automatically when calibration is truly missing or expired.
        if status not in ("none", "uncalibrated", "expired"):
            self.clear_session()
            self.phase = status
            return

        with self._lock:
            self.auto_started = False
            self.auto_session_id = None
        if presence is False:
            if self.empty_since is None:
                self.empty_since = now
            self.empty_for_s = now - self.empty_since
            self.phase = "waiting_empty"
            if self.empty_for_s >= self.idle_seconds:
                if status == "expired":
                    req, _ = build_calibration_identity_body(self.base_url, self.api_token, cal)
                    if req:
                        server_request(self.base_url, self.api_token, "POST", "/api/v1/calibration/reset", req)
                start_body = build_calibration_start_body(self.base_url, self.api_token)
                sst, sbody, serr = server_request(
                    self.base_url, self.api_token, "POST", "/api/v1/calibration/start", start_body
                )
                res = parse_json_or_error(sst, sbody)
                if not serr and sst < 400 and res.get("success") is not False:
                    started_id = res.get("session_id")
                    if started_id is None and isinstance(res.get("data"), dict):
                        started_id = res["data"].get("session_id")
                    with self._lock:
                        self.auto_started = True
                        self.auto_session_id = started_id
                        self.empty_since = None
                        self.empty_for_s = 0
                    self.phase = "collecting"
                    self._log(f"started empty-room calibration (nodes={start_body['source_node_ids']})")
                else:
                    self.cooldown_until = now + 60
                    self._log(f"start deferred: {serr or res.get('error') or sst}")
        else:
            self.empty_since = None
            self.empty_for_s = 0
            self.phase = "room_occupied" if presence is True else "waiting_signal"

    def _run_loop(self):
        # Give sensing-server a few seconds to come up on container start.
        self.stop_event.wait(10)
        while not self.stop_event.is_set():
            try:
                self.step()
            except Exception as e:  # noqa: BLE001
                self._log(f"error: {e}")
                self.cooldown_until = time.monotonic() + 30
            self.stop_event.wait(self.poll_interval)


class Handler(BaseHTTPRequestHandler):
    node = "192.168.0.53"
    psk_env = ""
    psk_file = ""
    psk = None
    sensing_base = "http://127.0.0.1:3000"
    api_token = ""
    mqtt_bridge = None
    room_bridge = None
    auto_calibrator = None

    def log_message(self, fmt, *args):
        sys.stderr.write("[node-ui] " + (fmt % args) + "\n")

    def _current_psk(self):
        if self.psk is None:
            self.psk = load_psk(self.psk_env, self.psk_file)
        return self.psk

    def _send(self, status, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, obj):
        self._send(status, json.dumps(obj, ensure_ascii=False))

    def _normalize_path(self):
        path = self.path.split("?", 1)[0]
        # Strip leading slashes so relative and ingress-prefixed requests map cleanly.
        return "/" + path.lstrip("/")

    def do_GET(self):
        path = self._normalize_path()
        if path in ("/", "/index.html"):
            try:
                self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
            except OSError as e:
                self._json(500, {"error": f"index.html missing: {e}"})
            return
        if path == "/api/info":
            self._json(200, {
                "node_ip": self.node,
                "node_port": NODE_HTTP_PORT,
                "psk_configured": bool(self._current_psk()),
                "mqtt_led_bridge": bool(self.mqtt_bridge and self.mqtt_bridge.enabled),
                "room_count_bridge": bool(self.room_bridge and self.room_bridge.enabled),
                "auto_calibrate": self.auto_calibrator.snapshot() if self.auto_calibrator else {"enabled": False},
            })
            return
        if path == "/api/status":
            st, body, err = node_request(self.node, None, "GET", "/ota/status", timeout=5)
            if err:
                self._json(502, {"error": f"node {self.node}:{NODE_HTTP_PORT} unreachable: {err}"})
                return
            self._send(st, body)
            return
        if path == "/api/config":
            psk = self._current_psk()
            if not psk:
                self._json(400, {
                    "error": "OTA PSK не задано. Вкажіть поле ota_psk у налаштуваннях add-on (Configuration → ota_psk) або файл ~/.ruview-ota-psk."
                })
                return
            st, body, err = node_request(self.node, psk, "GET", "/config", timeout=8)
            if err:
                self._json(502, {"error": f"node {self.node}:{NODE_HTTP_PORT} unreachable: {err}"})
                return
            self._send(st, body)
            return
        if path == "/api/calibration/status":
            st, body, err = server_request(
                self.sensing_base, self.api_token, "GET", "/api/v1/calibration/status"
            )
            if err:
                self._json(502, {"error": f"sensing-server unreachable: {err}"})
                return
            self._json(st, parse_json_or_error(st, body))
            return
        self._json(404, {"error": "not found"})

    def _build_calibration_start_body(self):
        return build_calibration_start_body(self.sensing_base, self.api_token)

    def _build_calibration_identity_body(self):
        return build_calibration_identity_body(self.sensing_base, self.api_token)

    def do_POST(self):
        path = self._normalize_path()
        cal_actions = {
            "/api/calibration/start": "/api/v1/calibration/start",
            "/api/calibration/stop": "/api/v1/calibration/stop",
            "/api/calibration/cancel": "/api/v1/calibration/cancel",
            "/api/calibration/reset": "/api/v1/calibration/reset",
        }
        if path in cal_actions:
            if path == "/api/calibration/start":
                req_body = self._build_calibration_start_body()
            else:
                req_body, id_err = self._build_calibration_identity_body()
                if id_err:
                    self._json(502, {"success": False, "error": id_err})
                    return
            st, body, err = server_request(
                self.sensing_base, self.api_token, "POST", cal_actions[path], body=req_body
            )
            if err:
                self._json(502, {"success": False, "error": f"sensing-server unreachable: {err}"})
                return
            obj = parse_json_or_error(st, body)
            if st == 200 and obj.get("success") is False:
                self._json(400, obj)
                return
            if st < 400 and obj.get("success") is not False and self.auto_calibrator:
                if path == "/api/calibration/start":
                    self.auto_calibrator.mark_manual_start()
                else:
                    self.auto_calibrator.clear_session()
            self._json(st, obj)
            return
        if path != "/api/config":
            self._json(404, {"error": "not found"})
            return
        psk = self._current_psk()
        if not psk:
            self._json(400, {
                "error": "OTA PSK не задано. Вкажіть поле ota_psk у налаштуваннях add-on (Configuration → ota_psk)."
            })
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        raw = self.rfile.read(min(length, 8192))
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
            if not isinstance(payload, dict):
                raise ValueError("JSON object expected")
        except Exception as e:  # noqa: BLE001
            self._json(400, {"error": f"bad JSON body: {e}"})
            return

        st, body, err = node_request(
            self.node, psk, "POST", "/config", json.dumps(payload).encode("utf-8"), timeout=30
        )
        if err:
            self._json(502, {
                "error": f"no response from node {self.node}: {err}",
                "maybe_rebooting": True,
            })
            return
        try:
            obj = json.loads(body.decode("utf-8") or "{}")
        except Exception:  # noqa: BLE001
            obj = {"raw": body.decode("utf-8", "replace")}
        if st >= 400:
            obj.setdefault("error", obj.get("raw", f"HTTP {st}"))
        elif self.mqtt_bridge and ("led_mode" in payload or "led_brightness" in payload):
            self.mqtt_bridge.notify_config_update(payload)
        self._json(st, obj)


def main():
    ap = argparse.ArgumentParser(description="RuView node settings web UI")
    ap.add_argument("--node", default=os.environ.get("RUVIEW_NODE_IP", "192.168.0.53"),
                    help="node IP (default 192.168.0.53 or RUVIEW_NODE_IP)")
    ap.add_argument("--port", type=int, default=int(os.environ.get("RUVIEW_NODE_UI_PORT", "8099")),
                    help="HTTP listen port (default 8099)")
    ap.add_argument("--bind", default=os.environ.get("RUVIEW_NODE_UI_BIND", "127.0.0.1"),
                    help="bind address (default 127.0.0.1)")
    ap.add_argument("--psk-file", default=os.environ.get("RUVIEW_OTA_PSK_FILE", ""),
                    help="OTA PSK file (optional; overrides default ~/.ruview-ota-psk)")
    args = ap.parse_args()

    Handler.node = (args.node or "").strip()
    Handler.psk_env = os.environ.get("RUVIEW_OTA_PSK", "")
    Handler.psk_file = args.psk_file or str(Path.home() / ".ruview-ota-psk")
    Handler.psk = load_psk(Handler.psk_env, Handler.psk_file)

    mqtt_host = os.environ.get("MQTT_HOST", "").strip()
    mqtt_port = int(os.environ.get("MQTT_PORT", "1883") or "1883")
    mqtt_user = os.environ.get("MQTT_USERNAME", "")
    mqtt_pass = os.environ.get("MQTT_PASSWORD", "")
    mqtt_prefix = os.environ.get("MQTT_PREFIX", "homeassistant")
    mqtt_enabled = os.environ.get("RUVIEW_NODE_MQTT_LED", "1").lower() not in ("0", "false", "no")

    bridge = None
    if mqtt_enabled and mqtt_host and Handler.node and Handler.psk:
        bridge = MqttLedBridge(
            node=Handler.node,
            psk=Handler.psk,
            host=mqtt_host,
            port=mqtt_port,
            username=mqtt_user,
            password=mqtt_pass,
            prefix=mqtt_prefix,
        )
        bridge.start()
        Handler.mqtt_bridge = bridge

    room_bridge = None
    room_enabled = os.environ.get("RUVIEW_ROOM_COUNT_MQTT", "1").lower() not in ("0", "false", "no")
    sensing_api_url = os.environ.get(
        "RUVIEW_SENSING_API_URL", "http://127.0.0.1:3000/api/v1/sensing/latest"
    )
    api_token = os.environ.get("RUVIEW_API_TOKEN", "")
    Handler.sensing_base = os.environ.get("RUVIEW_SENSING_BASE_URL", "http://127.0.0.1:3000")
    Handler.api_token = api_token
    if room_enabled and mqtt_host:
        room_bridge = RoomCountBridge(
            api_url=sensing_api_url,
            api_token=api_token,
            host=mqtt_host,
            port=mqtt_port,
            username=mqtt_user,
            password=mqtt_pass,
            prefix=mqtt_prefix,
        )
        room_bridge.start()
        Handler.room_bridge = room_bridge

    auto_cal = None
    auto_cal_enabled = os.environ.get("RUVIEW_AUTO_CALIBRATE", "1").lower() not in ("0", "false", "no")
    auto_cal_idle = int(os.environ.get("RUVIEW_AUTO_CALIBRATE_IDLE_SECONDS", "180") or "180")
    if auto_cal_enabled:
        auto_cal = AutoCalibrator(
            base_url=Handler.sensing_base,
            api_token=Handler.api_token,
            idle_seconds=auto_cal_idle,
        )
        auto_cal.start()
        Handler.auto_calibrator = auto_cal

    srv = ThreadingHTTPServer((args.bind, args.port), Handler)
    sys.stderr.write(
        f"[node-ui] listening on http://{args.bind}:{args.port}/ "
        f"(node={Handler.node}:{NODE_HTTP_PORT}, psk={'ok' if Handler.psk else 'missing'}, "
        f"mqtt_led={'on' if (bridge and bridge.enabled) else 'off'}, "
        f"room_count={'on' if (room_bridge and room_bridge.enabled) else 'off'}, "
        f"auto_calibrate={'on' if (auto_cal and auto_cal.enabled) else 'off'})\n"
    )
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if bridge:
            bridge.stop()
        if room_bridge:
            room_bridge.stop()
        if auto_cal:
            auto_cal.stop()


if __name__ == "__main__":
    main()
