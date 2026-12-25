# ESP32-S3 CSI Node — фінальна стабільна збірка (`v0.8.18` + `ESP-IDF v5.5.7` + 15-хв soak PASS)

Ця прошивка **перевірена 15-хвилинним безперервним тестом по USB** на платі **`ESP32-S3 N16R8`** (16 MB flash, 8 MB PSRAM, `rev v0.2`, `MAC 80:b5:4e:c5:f4:0c`):
- **`resets=0`** за **927+ с (15.5+ хв)**
- **`yield=38–44 pps`** (`state=5`)
- **`sync-pkt #1980` (`tx_drops=0`)** — ~39 600 CSI-кадрів, 0 втрат
- **`c6_espnow tx#9251 (fail=0)`**
- розмір `979 KB` (**48% вільно** в `ota_0`)

## Що саме виправлено (патч [`patches/esp32-csi-node-static-frame-buf.patch`](../../patches/esp32-csi-node-static-frame-buf.patch))

1. **`static uint8_t frame_buf[CSI_MAX_FRAME_SIZE]`** — прибрано 2 068 байт зі стека драйвера Wi-Fi (`ppTask`, 6.6 KB), що спричиняло `LoadProhibited` (`EXCVADDR: 0xa5a5a5a9` — байт заповнення стека FreeRTOS).
2. **Виділена задача `csi_tx` на Core 1** (SPSC-кільце на 8 слотів) — із `wifi_csi_callback` (`ppTask`) повністю прибрано блокуючі виклики `lwip sendto()` і `ESP_LOG*`.
3. **Вимкнено promiscuous-сніфінг чужого трафіку (`esp_wifi_set_promiscuous(false)`)** — офіційний патерн Espressif `esp-csi`: плата отримує CSI на власних unicast OFDM-пакетах (`self-ping`, **38–44 pps**), без 100–500+ pkt/s шторму чужих DATA-кадрів, який викликав `wDev_ProcessFiq` / `RTCWDT_RTC_RST`.
4. **Безголовий `sdkconfig.defaults.s3-ha-fix` (`ESP-IDF v5.5.7`)**:
   - `CONFIG_DISPLAY_ENABLE=n` (-220 КБ, без ініціалізації неіснуючого AMOLED SH8601)
   - `CONFIG_ESP_DEFAULT_CPU_FREQ_MHZ_240=y`
   - `CONFIG_ESP_WIFI_EXTRA_IRAM_OPT=y`
   - `CONFIG_LWIP_UDP_RECVMBOX_SIZE=32`, `CONFIG_LWIP_TCPIP_RECVMBOX_SIZE=64`, `CONFIG_ESP_WIFI_DYNAMIC_TX_BUFFER_NUM=64`
   - `CONFIG_ESP_TASK_WDT_TIMEOUT_S=30` + `CONFIG_ESP_TASK_WDT_PANIC=y`

## Результати всіх тестів по USB

| Збірка | Результат |
|---|---|
| `v0.8.16` (офіційна, `tier=2`, IDF `v5.4.0`) | ❌ `TG0WDT_SYS_RST` через **113 с** |
| `v0.8.16` (офіційна, `tier=0`, IDF `v5.4.0`) | ❌ `TG0WDT_SYS_RST` через **173 с** |
| `v0.8.18` (офіційна beta, `tier=0`, IDF `v5.4.0`) | ❌ `LoadStoreAlignment` + `TG0WDT_SYS_RST` через **173 с** |
| `v0.8.8` (офіційна stable, `tier=0`, IDF `v5.4.0`) | ❌ `TG0WDT_SYS_RST` через **213 с** |
| Своя `v0.8.18` (IDF `v5.4.0`, 240 МГц, IRAM, LWIP 32/64, TX=64) | ❌ `TG0WDT_SYS_RST` через **229 с** |
| Своя `v0.8.18` (IDF `v5.5.7`, без фіксу `frame_buf`) | ❌ **5 ребутів за 6 хв** (`EXCVADDR: 0xa5a5a5a9`) |
| Своя `v0.8.18` (IDF `v5.5.7` + `static frame_buf`) | ⚠️ `RTCWDT_RTC_RST` через **64–360 с** |
| Своя `v0.8.18` (+ headless, без `ESP_LOG` у `ppTask`) | ⚠️ `RTCWDT_RTC_RST` через **249 с** |
| Своя `v0.8.18` (+ `csi_tx` offload на Core 1) | ⚠️ `RTCWDT_RTC_RST` через **454 с (7 хв 34 с)** |
| Своя `v0.8.18` (+ `MGMT-only`) | ✅ `resets=0` за 900 с, але **`yield=0pps`** |
| **Ця збірка (+ `promiscuous=false`, unicast STA CSI)** | ✅ **`resets=0` за 927+ с (15.5+ хв), `38–44 pps`, `tx_drops=0`!** |

## Прошивка НОВОЇ плати (повна заливка)

```bash
PORT=/dev/cu.usbmodemXXXXXXXX   # ls /dev/cu.usbmodem*
DIR=firmware-downloads/s3-4mb-idf557-stable

tools/venv/bin/python3 -m esptool --chip esp32s3 --port "$PORT" --baud 460800 \
  write-flash --flash-mode dio --flash-size 4MB --flash_freq 80m \
  0x0     "$DIR/bootloader.bin" \
  0x8000  "$DIR/partition-table-4mb.bin" \
  0xf000  "$DIR/ota_data_initial.bin" \
  0x20000 "$DIR/esp32-csi-node-4mb.bin"
```

## Оновлення ВЖЕ налаштованої плати (зі збереженням NVS / Wi-Fi / PSK)

```bash
PORT=/dev/cu.usbmodemXXXXXXXX
DIR=firmware-downloads/s3-4mb-idf557-stable

tools/venv/bin/python3 -m esptool --chip esp32s3 --port "$PORT" --baud 460800 \
  write-flash 0x020000 "$DIR/esp32-csi-node-4mb.bin"
```

## Важливо для 6 плат у квартирі
1. **Унікальний `node_id`** для кожної плати: `1`, `2`, `3`, `4`, `5`, `6`.
2. **`edge_tier = 0`** — весь DSP (присутність, пульс, дихання) стабільно виконується на `sensing-server` у Home Assistant.
3. Перевірка контрольних сум:
   ```bash
   cd firmware-downloads/s3-4mb-idf557-stable && shasum -a 256 -c SHA256SUMS.txt
   ```
