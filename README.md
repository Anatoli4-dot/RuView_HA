# RuView Home Assistant Add-ons

Репозиторій add-on **RuView WiFi Sensing** для Home Assistant OS (версія `0.10.4`).

## Можливості

- Приймає CSI-потік від ESP32-S3 (UDP `5005`) і публікує присутність, рух, кількість людей, вітали та семантичні стани в Home Assistant через MQTT auto-discovery.
- **Чесна кількість людей на `x86_64` і `aarch64` (`RuView Room Occupancy`):**
  - автоматично читає `estimated_persons` із локального `/api/v1/sensing/latest` (обмеження `0–4`, `0` коли немає присутності) і публікує сутності **`Estimated Persons`** та **`Room Presence`** — без «4–6+ фантомів» трекера поз!
- **Вбудована панель налаштувань плати (HA Ingress — меню `RuView Node` у сайдбарі HA):**
  - режим і яскравість світлодіода WS2812 (0–100%, застосовується миттєво);
  - зміна **Wi‑Fi** (безпечний trial із авто-відкатом);
  - **калібрування сервера** (кнопки **Старт / Стоп / Статус / Скасувати / Скинути** — працює і по HTTPS!);
  - `target_ip`, `target_port`, `node_id`, `edge_tier`, `csi_channel` і перегляд усіх ключів NVS.
- **Сутності керування LED у Home Assistant (MQTT):**
  - `select` `LED Mode` (`off` / `steady` / `flicker`)
  - `number` `LED Brightness` (`0–100%`)
  — для дашбордів і автоматизацій (наприклад, вимикати світлодіод на ніч).
- **Офіційний веб-UI сервера RuView:** `http://192.168.0.50:3000/ui/index.html` (кнопка **OPEN WEB UI** на сторінці add-on).
- **Резервний локальний запуск на Mac:** `node-ui/start.command` → `http://localhost:8790/` (потрібен файл `~/.ruview-ota-psk`).

## Додавання в Home Assistant

1. **Налаштування → Add-ons → Add-on Store → ⋮ → Repositories**.
2. Додайте URL:
   ```
   https://github.com/Anatoli4-dot/RuView_HA
   ```
3. Знайдіть **RuView WiFi Sensing** і натисніть **Install** (або **Update**).
4. У вкладці **Configuration** задайте:
   - `mqtt_username` — логін користувача Mosquitto
   - `mqtt_password` — пароль користувача Mosquitto
   - `api_token` — токен для API/веб-UI (за бажанням; якщо порожній, увімкнеться режим без автентифікації)
   - `node_ip` — IP-адреса плати ESP32 (типово `192.168.0.53`)
   - `ota_psk` — 64 hex-символи (вміст `~/.ruview-ota-psk`) для панелі **RuView Node** і MQTT-сутностей LED
   - `node_mqtt_led` — `true` (за замовчуванням), щоб створити сутності `LED Mode` і `LED Brightness`
5. Натисніть **Save** → **Start**.

Детальніше: [ruview_sensing/README.md](ruview_sensing/README.md).
