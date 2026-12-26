# RuView WiFi Sensing — локальний add-on для Home Assistant OS

Цей add-on запускає модифікований сервер RuView (`ruvnet/wifi-densepose`, тег `latest`,
версія v0.9.6-beta.1) як контейнер Home Assistant OS і публікує дані в Home Assistant
через MQTT auto-discovery.

## Калібрування й присутність у версії 0.12.0

1. Залиште кімнату порожньою та натисніть **Старт**. Панель можна закрити.
2. Сервер завершить збір після мінімуму часу (600 с) та кадрів (1000), коли сітка CSI активна й усі вузли передали дані. Перевірте статус `fresh`.
3. Якщо під час ручного збору хтось увійшов, натисніть **Скасувати**. Автоматичний збір скасовується при виявленні людини або втраті підтвердження порожньої кімнати.

Якщо лічильник CSI стрибнув назад за межі вікна з 16 пакетів, незавершений збір скасовується. Новий збір для тих самих вузлів починається після підтвердженої відсутності людей. Для готової моделі сервер чекає три зростаючі номери на тій самій сітці та заново наповнює вікно поточних кадрів. Збережена модель лишається на місці.

У режимі сирих CSI (edge_tier=0) вхід і вихід підтверджуються приблизно за 5 с сигналу. Коротші події можуть не відображатися. Зміна між рухом і спокоєм зберігає швидку реакцію.

```
ESP32-S3 (CSI по UDP :5005) ──► цей add-on (sensing-server) ──► Mosquitto :1883 ──► Home Assistant (MQTT)
```

## Що робить add-on

- `host_network: true` — контейнер слухає UDP 5005, HTTP 3000 і WebSocket 3001
  безпосередньо на хості Home Assistant (192.168.0.50).
- `--source esp32` — приймає CSI-пакети від плати ESP32-S3 (IP 192.168.0.53).
- `--udp-allow 192.168.0.0/24` — приймає пакети лише з домашньої мережі.
- `--mqtt --mqtt-host 127.0.0.1 --mqtt-port 1883` — публікує HA discovery у
  Mosquitto add-on, який працює на цьому ж хості.
- `--data-dir /data` — зберігає `mqtt_client_id` між перезапусками (стабільні ID пристроїв у HA).

## Встановлення

### 1. Створіть MQTT-користувача в Home Assistant

1. **Налаштування → Add-ons → Mosquitto broker → вкладка Configuration**.
2. У розділі **Logins** натисніть **Add** і створіть користувача, наприклад
   `ruview` / `<пароль>`.
3. **Save** → перезапустіть add-on Mosquitto broker.

### 2. Скопіюйте теку `ruview_sensing` у `/addons` на хості HA OS

Будь-яким зручним способом:

- **Samba share add-on**: підключіться до `smb://192.168.0.50/addons` і покладіть
  теку `ruview_sensing` (файли: `config.yaml`, `Dockerfile`, `run.sh`, `sensing-server`).
- **Studio Code Server add-on**: відкрийте теку `/addons` і створіть у ній
  `ruview_sensing` з цими файлами.
- **Advanced SSH & Web Terminal add-on** (protection mode OFF): виконайте
  готовий скрипт `ha-addon/install-addon-on-ha.sh` (сам створює всі файли в
  `/addons/ruview_sensing`) або `scp -r ruview_sensing root@192.168.0.50:/addons/`.

### 3. Встановіть і налаштуйте add-on

1. **Налаштування → Add-ons → Add-on Store → ⋮ → Check for updates**
   (іноді достатньо перезайти в Add-on Store).
2. У розділі **Local add-ons** з'явиться **RuView WiFi Sensing** → **Install**.
3. Вкладка **Configuration** — вкажіть `mqtt_username`, `mqtt_password` (і за
   бажанням `api_token`); решту залиште як є
   (`udp_allow: 192.168.0.0/24`, `udp_port: 5005`, `mqtt_host: 127.0.0.1`,
   `mqtt_port: 1883`).
4. **Save** → **Start** → вкладка **Logs**.

У логах має бути:

```
[ruview] starting: /app/sensing-server --source esp32 ... --udp-bind 0.0.0.0 ... --mqtt ...
UDP data plane security: bind 0.0.0.0:5005 — ROUTABLE, source allowlist enforced
MQTT publisher started -> 127.0.0.1:1883
HTTP server listening on 0.0.0.0:3000
```

Після перших CSI-пакетів від плати (вона вже націлена на `192.168.0.50:5005`)
у логах з'являться повідомлення про вузол, а в HA —
**Налаштування → Пристрої та служби → MQTT**: пристрій `RuView node ...`.

### 4. Веб-інтерфейс

- **Кнопка в HA:** на сторінці add-on (Налаштування → Add-ons → RuView WiFi Sensing)
  є кнопка **OPEN WEB UI** (ключ `webui` у `config.yaml`). Вона відкриває
  `http://[HOST]:[PORT:3000]/ui/index.html` (локально в LAN).
- **Напряму в LAN:** `http://192.168.0.50:3000/ui/index.html`.
- **Токен:** вкладка **Configuration** add-on → поле `api_token`. У UI вставити
  його в **Settings → API Access** (або у спливаюче вікно «This server requires
  an API token. Paste RUVIEW_API_TOKEN and Save & Apply»).
- **У дашборд HA:** картка *Webpage* з URL `http://192.168.0.50:3000/ui/index.html`
  (працює, коли HA відкрито локально по HTTP; у HTTPS-сторінці браузер блокує
  HTTP-iframe як mixed content).

Чому не `ingress` HA, як в інших add-on: UI RuView використовує абсолютні шляхи
`/api/v1/...` від кореня хоста і WebSocket на окремому порту 3001, тому за
HA-префіксом `/api/hassio_ingress/<token>/` він не працює (upstream-обмеження).
- **Налаштування плати (Wi‑Fi, LED, NVS) прямо в Home Assistant:** пункт
  **RuView Node** у бічному меню HA (працює через HA Ingress на порту `8099`,
  тому відкривається як по HTTP, так і по HTTPS). Задайте `node_ip` (типово
  `192.168.0.53`) і `ota_psk` (64 hex-символи з `~/.ruview-ota-psk`) у вкладці
  **Configuration** add-on.
- **Керування LED в автоматизаціях HA:** за увімкненого `node_mqtt_led: true`
  (і заданих `node_ip` + `ota_psk`) у HA з'являється пристрій
  `RuView Node Settings (<node_ip>)` із сутностями `LED Mode` (`select`) і
  `LED Brightness` (`number`, 0–100%).
- **Резервний окремий запуск на Mac:** `node-ui/start.command` (або
  `/usr/bin/python3 node-ui/server.py --node 192.168.0.53 --port 8790`) →
  відкрити **`http://localhost:8790/`** (потрібен `~/.ruview-ota-psk` на Mac).

## Опції add-on

| Опція | За замовчуванням | Опис |
|---|---|---|
| `api_token` | `""` (порожній) | Bearer-токен для `/api/v1/*` і веб-UI (якщо порожній — `RUVIEW_ALLOW_UNAUTHENTICATED=1`) |
| `udp_allow` | `192.168.0.0/24` | IP/CIDR-allowlist джерел CSI (через кому) |
| `udp_port` | `5005` | UDP-порт CSI (має збігатися з `target_port` плати) |
| `allowed_hosts` | `192.168.0.50,ruview-installation.local` | хости, з яких приймається веб-UI (Host allowlist; без них сервер відповідає `421 Misdirected Request` на `http://<IP>:3000/ui/`) |
| `mqtt_host` | `127.0.0.1` | адреса MQTT-брокера. Має бути `127.0.0.1` (не `core-mosquitto`): сервер відмовляється публікувати plaintext MQTT на не-localhost адресу, а завдяки `host_network: true` Mosquitto доступний саме на `127.0.0.1:1883` |
| `mqtt_port` | `1883` | порт MQTT-брокера |
| `mqtt_username` | — | логін MQTT (з Mosquitto add-on) |
| `mqtt_password` | — | пароль MQTT |
| `mqtt_client_id` | авто (`/data/mqtt_client_id`) | префікс ID пристроїв у HA; задайте, щоб зафіксувати |
| `node_ip` | `192.168.0.53` | IP-адреса плати ESP32 (порт `8032`) для панелі **RuView Node** |
| `ota_psk` | `""` (порожній) | 64 hex-ключ `Bearer` для `http://<node_ip>:8032/config` (той самий, що `~/.ruview-ota-psk`) |
| `node_mqtt_led` | `true` | публікувати в HA сутності `LED Mode` і `LED Brightness` через MQTT |
| `auto_calibrate` | `true` | Запускати відсутнє або прострочене калібрування. Автозавершення та повтор перерваного через CSI збору працюють також після ручного старту. |
| `auto_calibrate_idle_seconds` | `180` | Тривалість підтвердженої відсутності перед автозапуском або повтором у секундах. |
| `privacy_mode` | `false` | `true` — приховати HR/BR/позу (13 сутностей замість 15) |
| `log_level` | `info` | `trace/debug/info/notice/warning/error/fatal` |

## Сутності в Home Assistant

- Сирі сигнали: `presence`, `person_count`, `motion_level`, `presence_score`,
  `motion_energy`, `rssi`, `heart_rate`, `breathing_rate`, `fall`.
- `person_count` (0.9.10+): кількість людей у кімнаті з оцінки сервера
  (`estimated_persons`), 0 коли присутності немає, максимум 4. Це оцінка, а не
  лічильник: одна ESP32-S3 фізично не може надійно рахувати людей, тому на
  самотню людину значення може коливатись 1–3 (переважно 1) — це обмеження
  радарного оцінювання, а не «4–5 фантомів» як було раніше.
- Семантичні: `room_active`, `no_movement`, `elderly_inactivity_anomaly`,
  `someone_sleeping`, `possible_distress`, `fall_risk_elevated`
  (з'являються після 60 с прогріву).
- `heart_rate` / `breathing_rate` публікуються лише після калібрування з одним
  мешканцем; ворота віталів відкриваються, коли `person_count == 1`; `fall` —
  коли вузол надсилає `edge_vitals`.
- Пози (pose) і Matter-міст у поточному бінарнику не працюють (див.
  `docs/integrations/home-assistant.md` у репозиторії RuView).

## Примітки

- Якщо IP хоста HA зміниться — перепрошийте NVS плати:
  `provision.py --port /dev/cu.usbmodem2101 --target-ip <новий IP> --target-port 5005`
  (або перепідключіть плату).
- Якщо в логах `MQTT config invalid: plaintext MQTT on non-localhost broker core-mosquitto ... publisher not started` — змініть у Configuration `mqtt_host` на `127.0.0.1`, Save, Restart.
- Якщо `http://192.168.0.50:3000/ui/index.html` віддає `421 Misdirected Request` — оновіть add-on до 0.9.7+ (у `run.sh` додано `SENSING_ALLOWED_HOSTS` з опції `allowed_hosts`), або відкривайте UI з `localhost` на хості HA.
- **Веб-UI сервера:** `http://192.168.0.50:3000/ui/index.html`; токен — поле `api_token` у Configuration add-on, вставити в UI: **Settings → API Access**.
- Базовий образ: `ruvnet/wifi-densepose:latest` (linux/amd64, linux/arm64).
- Офіційного add-on від автора RuView немає; цей add-on — локальна обгортка над
  офіційним Docker-образом. HACS-інтеграція `ruvnet/hass-wifi-densepose` лише
  запланована.
