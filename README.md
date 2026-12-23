# RuView Home Assistant Add-ons

Репозиторій локального add-on **RuView WiFi Sensing** для Home Assistant OS.

## Додавання в Home Assistant

1. **Налаштування → Add-ons → Add-on Store → ⋮ → Repositories**.
2. Додайте URL:
   ```
   https://github.com/Anatoli4-dot/RuView_HA
   ```
3. Знайдіть **RuView WiFi Sensing** у списку і натисніть **Install** (або **Update**).
4. У вкладці **Configuration** задайте:
   - `mqtt_username` — логін користувача Mosquitto
   - `mqtt_password` — пароль користувача Mosquitto
   - `api_token` — токен для API/веб-UI (за бажанням; якщо порожній, увімкнеться режим без автентифікації)
5. Натисніть **Save** → **Start**.

Детальніше: [ruview_sensing/README.md](ruview_sensing/README.md).
